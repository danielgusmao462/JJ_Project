import io
import base64
from threading import Event
import json
import tempfile
import unittest
import httpx
from pathlib import Path
from unittest.mock import Mock, patch

from pypdf import PdfWriter, PdfReader

from extract import ExtractionError, FIELDS, extract_pdf, validate_fields, document_content, validate_config, create_agent
from agno.models.openrouter import OpenRouter
from schemas import DocumentExtraction, DocumentFields, Evidence
from pydantic import ValidationError
from service import ExtractionQueue
from storage import ConflictError, MAX_PDF_BYTES, Store


def pdf_bytes(page_count=1):
    writer = PdfWriter()
    for index in range(page_count):
        writer.add_blank_page(width=595 + index, height=842)
    data = io.BytesIO()
    writer.write(data)
    return data.getvalue()


def valid_fields():
    return {**dict.fromkeys(FIELDS), 'credor': 'EMPRESA EXEMPLO', 'tipo': 'Contrato',
            'prefeitura': 'Município de Exemplo', 'cnpj_cpf': '00.000.000/0001-91',
            'data_documento': '2025-03-27', 'tipo_data': 'Assinatura'}


def model_response(fields=None):
    return {'id': 'test', 'object': 'chat.completion', 'created': 0, 'model': 'test', 'choices': [{'index': 0, 'finish_reason': 'stop', 'message': {'role': 'assistant', 'content': json.dumps({
        'campos': fields or valid_fields(), 'evidencias': [
            {'campo': 'credor', 'pagina': 1, 'trecho': 'CONTRATADA: EMPRESA EXEMPLO'}],
        'alertas': [],
    })}}], 'usage': {'prompt_tokens': 80, 'completion_tokens': 20, 'total_tokens': 100}}


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(self.tmp.name)
        self.pdf = pdf_bytes()
        self.doc, _ = self.store.import_pdf('original.pdf', self.pdf)

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_original_preserved_and_persistent(self):
        self.assertEqual(self.store.path(self.doc['id']).read_bytes(), self.pdf)
        reopened = Store(self.tmp.name)
        self.assertEqual(reopened.get(self.doc['id'])['pages'], 1)
        reopened.close()

    def test_duplicate_content_different_name(self):
        doc, created = self.store.import_pdf('outro.pdf', self.pdf)
        self.assertFalse(created)
        self.assertEqual(doc['id'], self.doc['id'])
        self.assertEqual(len(self.store.list()), 1)

    def test_reject_fake_pdf(self):
        with self.assertRaises(ValueError):
            self.store.import_pdf('fake.pdf', b'not a PDF')

    def test_reject_empty_and_large(self):
        for value in [b'', b'%PDF-' + b'x' * MAX_PDF_BYTES]:
            with self.assertRaises(ValueError):
                self.store.import_pdf('invalid.pdf', value)

    def test_reject_encrypted(self):
        writer = PdfWriter()
        writer.add_blank_page(width=100, height=100)
        writer.encrypt('secret')
        data = io.BytesIO()
        writer.write(data)
        with self.assertRaisesRegex(ValueError, 'senha'):
            self.store.import_pdf('locked.pdf', data.getvalue())

    def test_filename_never_controls_storage_path(self):
        doc, _ = self.store.import_pdf('../../escape.pdf', self.pdf)
        self.assertEqual(self.store.path(doc['id']).parent, Path(self.tmp.name) / 'pdfs')
        with self.assertRaises(ValueError):
            self.store.path('../../escape')

    def test_review_requires_identity_fields(self):
        with self.assertRaises(ValueError):
            self.store.save(self.doc['id'], {}, 0, reviewed=True)

    def test_save_and_search_tax_id_without_punctuation(self):
        self.store.save(self.doc['id'], valid_fields(), 0, reviewed=True)
        self.assertEqual(len(self.store.list('00000000000191')), 1)
        self.assertEqual(len(self.store.list('municipio')), 1)
        self.assertEqual(len(self.store.list(status='revisado')), 1)
        self.assertEqual(len(self.store.list(start='2025-03-27', end='2025-03-27')), 1)
        self.assertEqual(len(self.store.list(start='2026-01-01')), 0)

    def test_stale_editor_cannot_overwrite_new_data(self):
        self.store.save(self.doc['id'], valid_fields(), 0)
        with self.assertRaises(ConflictError):
            self.store.save(self.doc['id'], {}, 0)

    def test_processing_blocks_editor_and_duplicate_jobs(self):
        self.store.queue(self.doc['id'])
        with self.assertRaises(ConflictError):
            self.store.queue(self.doc['id'])
        with self.assertRaises(ConflictError):
            self.store.save(self.doc['id'], {}, 1)

    def test_no_automatic_overwrite_of_reviewed_or_draft_fields(self):
        self.store.save(self.doc['id'], valid_fields(), 0)
        with self.assertRaises(ConflictError):
            self.store.queue(self.doc['id'])

    def test_restart_recovers_interrupted_jobs(self):
        self.store.queue(self.doc['id'])
        reopened = Store(self.tmp.name)
        recovered = reopened.get(self.doc['id'])
        reopened.close()
        self.assertEqual(recovered['status'], 'erro')
        self.assertIn('interrompido', recovered['error'])

    def test_queue_success_and_evidence_persistence(self):
        extraction = {'campos': valid_fields(), 'evidencias': [], 'alertas': [],
                      'paginas_analisadas': [1]}
        queue = ExtractionQueue(self.store, 'fake', 'model-a', extractor=lambda *args, **kwargs: extraction)
        try:
            with self.assertLogs('jj.extraction', level='INFO') as captured:
                queue.submit(self.doc['id']).result(timeout=5)
        finally:
            queue.close()
        doc = self.store.get(self.doc['id'])
        self.assertEqual(doc['status'], 'revisar')
        self.assertEqual(doc['extraction'], extraction)
        message = captured.output[0]
        self.assertIn('Extração concluída com sucesso', message)
        self.assertIn(self.doc['id'], message)
        self.assertIn('paginas=1', message)
        self.assertNotIn('EMPRESA EXEMPLO', message)

    def test_failed_persistence_does_not_log_success(self):
        queue = ExtractionQueue(self.store, 'fake', 'model-a', extractor=lambda *a, **kw: {})
        try:
            with patch.object(self.store, 'complete', side_effect=RuntimeError('falha')):
                with self.assertNoLogs('jj.extraction', level='INFO'):
                    queue.submit(self.doc['id']).result(timeout=5)
            self.assertEqual(self.store.get(self.doc['id'])['status'], 'erro')
        finally:
            queue.close()

    def test_missing_key_does_not_queue(self):
        queue = ExtractionQueue(self.store)
        try:
            with self.assertRaises(ValueError):
                queue.submit(self.doc['id'])
        finally:
            queue.close()
        self.assertEqual(self.store.get(self.doc['id'])['status'], 'importado')

    def test_queue_failure_preserves_pdf_and_allows_retry(self):
        def failed(*args, **kwargs):
            raise ExtractionError('Cota atingida.')
        queue = ExtractionQueue(self.store, 'fake', 'model-a', extractor=failed)
        try:
            queue.submit(self.doc['id']).result(timeout=5)
            self.assertEqual(self.store.get(self.doc['id'])['status'], 'erro')
            self.assertEqual(self.store.path(self.doc['id']).read_bytes(), self.pdf)
            queue.submit(self.doc['id']).result(timeout=5)
        finally:
            queue.close()


class ExtractionTests(unittest.TestCase):
    @patch('httpx.HTTPTransport.handle_request')
    def test_openrouter_endpoint_is_automatic_for_different_models(self, request_open):
        for model in ['vendor-a/model-one', 'vendor-b/model-two:free']:
            with self.subTest(model=model):
                request_open.return_value = httpx.Response(200, json=model_response())
                result = extract_pdf(pdf_bytes(), 'secret', model)
                request = request_open.call_args.args[0]
                payload = json.loads(request.content)
                self.assertEqual(str(request.url), 'https://openrouter.ai/api/v1/chat/completions')
                self.assertEqual(payload['model'], model)
                self.assertEqual(result['modelo'], model)
                self.assertTrue(payload['messages'][1]['content'][1]['file']['file_data'].startswith('data:application/pdf;base64,'))

    @patch('httpx.HTTPTransport.handle_request')
    def test_json_object_mode_does_not_require_schema_parameter(self, request_open):
        request_open.return_value = httpx.Response(200, json=model_response())
        extract_pdf(pdf_bytes(), 'secret', 'model-a', response_format='json_object')
        payload = json.loads(request_open.call_args.args[0].content)
        self.assertEqual(payload['response_format'], {'type': 'json_object'})
        self.assertIn('Esquema JSON obrigatório', payload['messages'][0]['content'])

    @patch('extract.PdfReader')
    def test_text_mode_preserves_page_numbers(self, reader):
        reader.return_value.pages = [Mock(extract_text=lambda: 'Capa'), Mock(extract_text=lambda: 'Fornecedor')]
        text = document_content(b'pdf', 'text')
        self.assertIn('PÁGINA 1 ---\nCapa', text)
        self.assertIn('PÁGINA 2 ---\nFornecedor', text)

    @patch('httpx.HTTPTransport.handle_request')
    def test_scan_in_text_mode_never_sends_incomplete_content(self, request_open):
        with self.assertRaisesRegex(ExtractionError, 'sem texto'):
            extract_pdf(pdf_bytes(), 'secret', 'model-a', input_mode='text')
        request_open.assert_not_called()

    @patch('extract.PdfReader')
    def test_text_limit_rejects_instead_of_truncating(self, reader):
        reader.return_value.pages = [Mock(extract_text=lambda: 'x' * 200_001)]
        with self.assertRaisesRegex(ExtractionError, 'limite'):
            document_content(b'pdf', 'text')

    def test_invalid_configuration(self):
        for key, model in [('', 'model'), ('key', ''), ('   ', 'model'), ('key', '   ')]:
            with self.subTest(key=key, model=model), self.assertRaises(ExtractionError):
                validate_config(key, model, 'pdf', 'json_schema')
        for input_mode, response_format in [('other', 'json_schema'), ('pdf', 'other')]:
            with self.assertRaises(ExtractionError):
                validate_config('key', 'model', input_mode, response_format)
        validate_config('key', 'model', 'pdf', 'json_schema')

    @patch('httpx.HTTPTransport.handle_request')
    def test_refused_response_does_not_become_extracted_data(self, request_open):
        response = model_response()
        response['choices'][0]['message']['refusal'] = 'Cannot extract'
        request_open.return_value = httpx.Response(200, json=response)
        with self.assertRaises(ExtractionError):
            extract_pdf(pdf_bytes(), 'key', 'model')

    @patch('httpx.HTTPTransport.handle_request')
    def test_missing_fields_rejected_even_in_json_object_mode(self, request_open):
        request_open.return_value = httpx.Response(200, json=model_response({'credor': 'A'}))
        with self.assertRaises(ExtractionError):
            extract_pdf(pdf_bytes(), 'key', 'model', response_format='json_object')

    def test_reject_invalid_dates_and_amounts(self):
        for fields in [{'data_documento': '2025-02-30'}, {'valor': 'NaN'},
                       {'valor': '1.000,00'}, {'valor': '-10'}, {'valor': '0.001'}]:
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                validate_fields(fields)

    def test_null_fields_and_decimal_preserved(self):
        self.assertIsNone(validate_fields({})['credor'])
        self.assertEqual(validate_fields({'valor': '26.16'})['valor'], '26.16')

    @patch('httpx.HTTPTransport.handle_request')
    def test_structured_success_and_secret_not_in_url(self, urlopen):
        urlopen.return_value = httpx.Response(200, json=model_response())
        result = extract_pdf(pdf_bytes(), 'fake-secret', 'model-a')
        self.assertEqual(result['campos']['credor'], 'EMPRESA EXEMPLO')
        self.assertEqual(result['evidencias'][0]['pagina'], 1)
        self.assertTrue(any('Sem evidência' in x for x in result['alertas']))
        request = urlopen.call_args.args[0]
        self.assertNotIn('fake-secret', str(request.url))
        self.assertEqual(json.loads(request.content)['response_format']['type'], 'json_schema')
        self.assertEqual(request.headers['Authorization'], 'Bearer fake-secret')

    @patch('httpx.HTTPTransport.handle_request')
    def test_quota_error_is_actionable_and_secret_free(self, urlopen):
        urlopen.return_value = httpx.Response(429, json={'error': {'message': 'Cota atingida'}})
        with self.assertRaisesRegex(ExtractionError, 'Cota') as caught:
            extract_pdf(pdf_bytes(), 'fake-secret', 'model-a')
        self.assertNotIn('fake-secret', str(caught.exception))
        self.assertEqual(urlopen.call_count, 4)

    @patch('httpx.HTTPTransport.handle_request')
    def test_reject_incomplete_or_missing_result(self, urlopen):
        for response in [{}, {'choices': []}, {'choices': [{'finish_reason': 'length'}]}]:
            urlopen.return_value = httpx.Response(200, json=response)
            with self.assertRaises(ExtractionError):
                extract_pdf(pdf_bytes(), 'fake', 'model-a')

    @patch('httpx.HTTPTransport.handle_request')
    def test_redirect_is_not_followed(self, transport):
        transport.return_value = httpx.Response(307, headers={'location': 'https://other.example/api'})
        with self.assertRaises(ExtractionError):
            extract_pdf(pdf_bytes(), 'secret', 'model')
        self.assertEqual(transport.call_count, 1)

    @patch('httpx.HTTPTransport.handle_request')
    def test_network_failure_is_actionable_after_three_retries(self, transport):
        transport.side_effect = httpx.ConnectError('connection failed')
        with self.assertRaisesRegex(ExtractionError, 'conexão'):
            extract_pdf(pdf_bytes(), 'secret', 'model')
        self.assertEqual(transport.call_count, 4)

    @patch('openai._base_client.time.sleep')
    @patch('httpx.HTTPTransport.handle_request')
    def test_rate_limit_recovers_on_last_retry(self, transport, sleep):
        transport.side_effect = [
            httpx.Response(429, headers={'Retry-After': '1'},
                           json={'error': {'message': 'Temporariamente indisponível'}})
            for _ in range(3)
        ] + [httpx.Response(200, json=model_response())]
        result = extract_pdf(pdf_bytes(), 'secret', 'model')
        self.assertEqual(result['campos']['credor'], 'EMPRESA EXEMPLO')
        self.assertEqual(transport.call_count, 4)
        self.assertEqual(sleep.call_count, 3)
        for call in sleep.call_args_list:
            self.assertEqual(call.args, (1.0,))

    @patch('httpx.HTTPTransport.handle_request')
    def test_invalid_api_key_is_not_retried(self, transport):
        transport.return_value = httpx.Response(401, json={'error': {'message': 'Invalid key'}})
        with self.assertRaisesRegex(ExtractionError, 'Chave'):
            extract_pdf(pdf_bytes(), 'secret', 'model')
        self.assertEqual(transport.call_count, 1)

    @patch('httpx.HTTPTransport.handle_request')
    @patch('extract.PdfReader')
    def test_agent_sends_text_and_retains_usage(self, reader, transport):
        reader.return_value.pages = [Mock(extract_text=lambda: 'Contrato municipal')]
        transport.return_value = httpx.Response(200, json=model_response())
        result = extract_pdf(pdf_bytes(), 'secret', 'model', input_mode='text')
        payload = json.loads(transport.call_args.args[0].content)
        self.assertIn('PÁGINA 1', payload['messages'][-1]['content'])
        self.assertNotIn('tools', payload)
        self.assertEqual(result['uso']['total_tokens'], 100)
        self.assertEqual(payload['response_format']['json_schema']['schema']['required'],
                         ['campos', 'evidencias', 'alertas'])

    @patch('httpx.HTTPTransport.handle_request')
    def test_missing_model_is_never_sent(self, urlopen):
        with self.assertRaises(ExtractionError):
            extract_pdf(b'test', 'fake', '')
        urlopen.assert_not_called()


class SchemaTests(unittest.TestCase):
    def test_required_nullable_fields(self):
        result = DocumentExtraction(campos=dict.fromkeys(FIELDS), evidencias=[], alertas=[])
        self.assertIsInstance(result.campos, DocumentFields)
        self.assertEqual(result.model_dump()['campos'], dict.fromkeys(FIELDS))
        with self.assertRaises(ValidationError):
            DocumentFields.model_validate({'credor': 'A'})

    def test_strict_evidence_types(self):
        for change in [{'campo': 'inexistente'}, {'pagina': True}, {'pagina': '1'},
                       {'pagina': 0}, {'trecho': 123}, {'extra': 'não permitido'}]:
            with self.subTest(change=change), self.assertRaises(ValidationError):
                Evidence.model_validate({'campo': 'credor', 'pagina': 1, 'trecho': 'A', **change})

    def test_agent_uses_pydantic_and_openrouter(self):
        agent = create_agent('fake', 'vendor/model', 'json_schema')
        self.assertIsInstance(agent.model, OpenRouter)
        self.assertIs(agent.output_schema, DocumentExtraction)
        self.assertTrue(agent.parse_response)
        self.assertFalse(agent.telemetry)

    @patch('httpx.HTTPTransport.handle_request')
    def test_invalid_schema_outputs_rejected_in_both_modes(self, transport):
        invalid = [
            {'campos': {'credor': 'A'}, 'evidencias': [], 'alertas': []},
            {'campos': dict(valid_fields(), credor=123), 'evidencias': [], 'alertas': []},
            {'campos': valid_fields(), 'evidencias': [{'campo': 'credor', 'pagina': True, 'trecho': 'A'}], 'alertas': []},
            {'campos': valid_fields(), 'evidencias': [], 'alertas': [123]},
            {'campos': valid_fields(), 'evidencias': [], 'alertas': [], 'extra': 'A'},
            {'campos': dict(valid_fields(), valor='NaN'), 'evidencias': [], 'alertas': []},
        ]
        for mode in ['json_schema', 'json_object']:
            for content in invalid:
                with self.subTest(mode=mode, content=content):
                    response = model_response()
                    response['choices'][0]['message']['content'] = json.dumps(content)
                    transport.return_value = httpx.Response(200, json=response)
                    with self.assertRaises(ExtractionError):
                        extract_pdf(pdf_bytes(), 'fake', 'vendor/model', response_format=mode)

    @patch('httpx.HTTPTransport.handle_request')
    def test_agent_returns_pydantic_instance(self, transport):
        transport.return_value = httpx.Response(200, json=model_response())
        with httpx.Client(follow_redirects=False) as client:
            agent = create_agent('fake', 'vendor/model', 'json_schema', client)
            with agent.model.get_client():
                result = agent.run('Extraia os dados.')
        self.assertIsInstance(result.content, DocumentExtraction)
        self.assertEqual(result.content.campos.credor, 'EMPRESA EXEMPLO')

    @patch('httpx.HTTPTransport.handle_request')
    def test_queue_persists_validated_extraction_without_url(self, transport):
        transport.return_value = httpx.Response(200, json=model_response())
        with tempfile.TemporaryDirectory() as directory:
            store = Store(directory)
            queue = ExtractionQueue(store, 'fake', 'vendor/model')
            try:
                self.assertTrue(queue.configured)
                doc, _ = store.import_pdf('original.pdf', pdf_bytes())
                queue.submit(doc['id']).result(timeout=5)
                saved = store.get(doc['id'])
                self.assertEqual(saved['status'], 'revisar')
                self.assertEqual(saved['extraction']['campos']['credor'], 'EMPRESA EXEMPLO')
                self.assertIsInstance(saved['extraction']['evidencias'][0], dict)
            finally:
                queue.close()
                store.close()


class AutomaticExtractionTests(unittest.TestCase):
    def test_pdf_payload_has_only_first_two_pages_and_no_original_metadata(self):
        for count in [1, 2, 5]:
            with self.subTest(count=count):
                original = pdf_bytes(count)
                content = document_content(original, 'pdf')
                payload = base64.b64decode(content[1]['file']['file_data'].split(',', 1)[1])
                selected = PdfReader(io.BytesIO(payload))
                self.assertEqual(len(selected.pages), min(count, 2))
                self.assertEqual([float(page.mediabox.width) for page in selected.pages],
                                 [595 + i for i in range(min(count, 2))])
                self.assertEqual(len(PdfReader(io.BytesIO(original)).pages), count)

    @patch('extract.PdfReader')
    def test_text_does_not_read_third_page_even_if_scanned(self, reader):
        third = Mock()
        third.extract_text.side_effect = AssertionError('Terceira página não deve ser lida')
        reader.return_value.pages = [Mock(extract_text=lambda: 'Capa'),
                                    Mock(extract_text=lambda: 'Contrato'), third]
        content = document_content(b'pdf', 'text')
        self.assertIn('PÁGINA 2', content)
        self.assertNotIn('PÁGINA 3', content)
        third.extract_text.assert_not_called()

    @patch('httpx.HTTPTransport.handle_request')
    def test_extraction_records_scope_and_rejects_unseen_evidence(self, transport):
        transport.return_value = httpx.Response(200, json=model_response())
        result = extract_pdf(pdf_bytes(5), 'fake', 'model')
        self.assertEqual(result['paginas_analisadas'], [1, 2])
        self.assertTrue(any('Análise limitada' in alert for alert in result['alertas']))
        for count, page in [(1, 2), (5, 3)]:
            response = model_response()
            content = json.loads(response['choices'][0]['message']['content'])
            content['evidencias'][0]['pagina'] = page
            response['choices'][0]['message']['content'] = json.dumps(content)
            transport.return_value = httpx.Response(200, json=response)
            with self.assertRaises(ExtractionError):
                extract_pdf(pdf_bytes(count), 'fake', 'model')

    def test_upload_queues_sequentially_preserves_original_and_skips_duplicates(self):
        started, release = Event(), Event()
        calls = []
        def extractor(content, *args, **kwargs):
            calls.append(content)
            started.set()
            if not release.wait(5):
                raise RuntimeError('Teste excedeu o tempo de espera')
            return {'campos': valid_fields(), 'evidencias': [], 'alertas': []}
        with tempfile.TemporaryDirectory() as directory:
            store = Store(directory)
            queue = ExtractionQueue(store, 'fake', 'model', extractor=extractor)
            try:
                original = pdf_bytes(5)
                first, created, task = queue.import_and_queue('primeiro.pdf', original)
                self.assertTrue(created)
                self.assertTrue(started.wait(5))
                second, _, other_task = queue.import_and_queue('segundo.pdf', pdf_bytes(3))
                self.assertEqual(store.get(second['id'])['status'], 'na_fila')
                _, duplicate, duplicate_task = queue.import_and_queue('duplicado.pdf', original)
                self.assertFalse(duplicate)
                self.assertIsNone(duplicate_task)
                self.assertEqual(len(calls), 1)
                release.set()
                task.result(timeout=5)
                other_task.result(timeout=5)
                self.assertEqual(len(calls), 2)
                self.assertEqual(store.path(first['id']).read_bytes(), original)
                self.assertEqual(store.get(first['id'])['status'], 'revisar')
            finally:
                release.set()
                queue.close()
                store.close()

    def test_upload_without_configuration_is_saved_for_later(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Store(directory)
            queue = ExtractionQueue(store)
            try:
                doc, created, task = queue.import_and_queue('original.pdf', pdf_bytes())
                self.assertTrue(created)
                self.assertIsNone(task)
                self.assertEqual(store.get(doc['id'])['status'], 'importado')
            finally:
                queue.close()
                store.close()


if __name__ == '__main__':
    unittest.main()
