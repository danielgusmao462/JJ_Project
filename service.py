"""Fila sequencial de extração, independente da conexão do navegador."""
from concurrent.futures import ThreadPoolExecutor
import logging
from time import monotonic
from extract import ExtractionError, extract_pdf, validate_config

logger = logging.getLogger('jj.extraction')
logger.setLevel(logging.INFO)
logger.propagate = False
if not logger.handlers:
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(message)s'))
    logger.addHandler(handler)


class ExtractionQueue:
    def __init__(self, store, api_key='', model='', extractor=extract_pdf,
                 *, input_mode='pdf', response_format='json_schema'):
        self.store = store
        self.api_key = api_key
        self.model = model
        self.input_mode = input_mode
        self.response_format = response_format
        self.extractor = extractor
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='extraction')

    @property
    def configured(self):
        try:
            validate_config(self.api_key, self.model, self.input_mode, self.response_format)
            return True
        except ExtractionError:
            return False

    def import_and_queue(self, filename, content):
        """Importa e agenda apenas documentos novos; duplicados não geram chamadas."""
        document, created = self.store.import_pdf(filename, content)
        future = self.submit(document['id']) if created and self.configured else None
        return document, created, future

    def submit(self, document_id):
        try:
            validate_config(self.api_key, self.model, self.input_mode, self.response_format)
        except ExtractionError as exc:
            raise ValueError(str(exc)) from None
        self.store.queue(document_id)
        return self.pool.submit(self._process, document_id)

    def _process(self, document_id):
        started = monotonic()
        try:
            self.store.mark_running(document_id)
            result = self.extractor(
                self.store.path(document_id).read_bytes(), self.api_key, self.model,
                input_mode=self.input_mode, response_format=self.response_format,
            )
            self.store.complete(document_id, result)
        except ExtractionError as exc:
            self.store.fail(document_id, str(exc))
        except Exception:
            self.store.fail(document_id, 'Não foi possível concluir a extração. O PDF original foi preservado.')
        else:
            logger.info(
                'Extração concluída com sucesso: documento=%s paginas=%d duracao=%.2fs status=revisar',
                document_id, len(result.get('paginas_analisadas', [])), monotonic() - started,
            )

    def close(self):
        self.pool.shutdown(wait=True)
