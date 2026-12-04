"""Repositório ORM: PDFs em disco, metadados e revisão humana."""
import hashlib
import io
import logging
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path

from pypdf import PdfReader
from sqlalchemy import func, or_, select, update

from database import Database, normalized
from extract import FIELDS, field_warnings, validate_fields
from models import Document

MAX_PDF_BYTES = 12 * 1024 * 1024
BUSY = {'na_fila', 'extraindo'}
STATUS = {'importado': 'Importado', 'na_fila': 'Na fila', 'extraindo': 'Extraindo',
          'revisar': 'Revisar', 'revisado': 'Revisado', 'erro': 'Erro'}


class ConflictError(ValueError):
    pass


class Store:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.files = self.directory / 'pdfs'
        self.files.mkdir(parents=True, exist_ok=True)
        self.database = self.directory / 'documents.sqlite3'
        self.db = Database(self.database)
        try:
            self.db.migrate()
            with self.db.session(write=True) as session:
                session.execute(update(Document).where(Document.status.in_(BUSY)).values(
                    status='erro', error='Processamento interrompido. Tente extrair novamente.',
                    revision=Document.revision + 1))
        except Exception:
            self.db.close()
            raise

    def close(self):
        self.db.close()

    def get(self, document_id):
        with self.db.session() as session:
            document = session.get(Document, document_id)
            if document is None:
                raise ValueError('Documento não encontrado.')
            return document.to_dict()

    def list(self, query='', status='', start='', end=''):
        statement = select(Document).order_by(Document.created.desc())
        needle = normalized(query)
        compact = ''.join(c for c in needle if c.isalnum())
        if needle:
            match = func.instr(func.search_text(Document.filename, Document.fields), needle) > 0
            if compact:
                tax_id = func.compact_identifier(func.json_extract(Document.fields, '$.cnpj_cpf'))
                match = or_(match, func.instr(tax_id, compact) > 0)
            statement = statement.where(match)
        if status:
            statement = statement.where(Document.status == status)
        document_date = func.json_extract(Document.fields, '$.data_documento')
        if start:
            statement = statement.where(document_date >= start)
        if end:
            statement = statement.where(document_date.is_not(None), document_date != '', document_date <= end)
        with self.db.session() as session:
            return [document.to_dict() for document in session.scalars(statement)]

    def import_pdf(self, filename, content):
        filename = filename.replace('\\', '/').split('/')[-1].strip()
        if not filename.lower().endswith('.pdf'):
            raise ValueError('Selecione um arquivo PDF.')
        if not content or len(content) > MAX_PDF_BYTES:
            raise ValueError('O PDF deve ter entre 1 byte e 12 MB.')
        if not content.startswith(b'%PDF-'):
            raise ValueError('O arquivo não possui um cabeçalho PDF válido.')
        try:
            pdf = PdfReader(io.BytesIO(content))
            if pdf.is_encrypted:
                raise ValueError('PDF protegido por senha. Envie uma cópia desbloqueada.')
            pages = len(pdf.pages)
            if not 1 <= pages <= 1000:
                raise ValueError('O PDF deve conter entre 1 e 1000 páginas.')
        except ValueError:
            raise
        except Exception:
            raise ValueError('Não foi possível abrir o PDF. Verifique se ele está íntegro.') from None
        digest = hashlib.sha256(content).hexdigest()
        target = temporary = None
        try:
            # A transação de escrita serializa a verificação e a inserção de duplicados.
            with self.db.session(write=True) as session:
                old = session.scalar(select(Document).where(Document.sha256 == digest))
                if old is not None:
                    return old.to_dict(), False
                document_id = uuid.uuid4().hex
                target = self.files / f'{document_id}.pdf'
                temporary = self.files / f'{document_id}.tmp'
                timestamp = datetime.now(timezone.utc).isoformat()
                with temporary.open('xb') as stream:
                    stream.write(content)
                    stream.flush()
                    os.fsync(stream.fileno())
                temporary.replace(target)
                document = Document(
                    id=document_id, sha256=digest, filename=filename[:255], pages=pages,
                    size=len(content), status='importado', fields=dict.fromkeys(FIELDS),
                    revision=0, created=timestamp, updated=timestamp,
                )
                session.add(document)
                session.flush()
                result = document.to_dict()
            return result, True
        except Exception:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
            if target is not None:
                target.unlink(missing_ok=True)
            raise

    def path(self, document_id):
        self.get(document_id)
        if not all(c in '0123456789abcdef' for c in document_id) or len(document_id) != 32:
            raise ValueError('Identificador inválido.')
        return self.files / f'{document_id}.pdf'

    def save(self, document_id, fields, revision, reviewed=False):
        fields = validate_fields(fields)
        if reviewed and not all(fields.get(k) for k in ['prefeitura', 'tipo', 'credor']):
            raise ValueError('Preencha prefeitura, tipo e credor antes de marcar como revisado.')
        with self.db.session(write=True) as session:
            result = session.execute(update(Document).where(
                Document.id == document_id, Document.revision == revision,
                Document.status.not_in(BUSY),
            ).values(fields=fields, status='revisado' if reviewed else 'revisar', error=None,
                     revision=Document.revision + 1, updated=datetime.now(timezone.utc).isoformat()))
            if not result.rowcount:
                raise ConflictError('Documento alterado ou em processamento. Reabra a revisão.')
        return self.get(document_id)

    def delete_many(self, revisions):
        """Exclui o lote inteiro, conferindo as versões exibidas na confirmação."""
        if not revisions:
            raise ValueError('Selecione ao menos um documento.')
        moved = []
        try:
            with self.db.session(write=True) as session:
                documents = [session.get(Document, key) for key in revisions]
                if any(doc is None or doc.status in BUSY or
                       doc.revision != revisions[doc.id] for doc in documents):
                    raise ConflictError('Documento alterado, excluído ou em processamento. Atualize a seleção.')
                for doc in documents:
                    source = self.files / f'{doc.id}.pdf'
                    staged = self.files / f'{doc.id}.{uuid.uuid4().hex}.deleted'
                    if source.exists():
                        source.replace(staged)
                        moved.append((source, staged))
                    session.delete(doc)
        except Exception:
            for source, staged in reversed(moved):
                staged.replace(source)
            raise
        # O cadastro já foi removido. Uma falha de limpeza não deve ser
        # apresentada como falha da transação nem restaurar PDFs sem cadastro.
        for _, staged in moved:
            try:
                staged.unlink(missing_ok=True)
            except OSError:
                logging.getLogger(__name__).exception('Falha ao limpar PDF excluído: %s', staged)
        return len(revisions)

    def queue(self, document_id):
        with self.db.session(write=True) as session:
            result = session.execute(update(Document).where(
                Document.id == document_id, Document.status.in_({'importado', 'erro'}),
            ).values(status='na_fila', error=None, revision=Document.revision + 1))
            if not result.rowcount:
                raise ConflictError('Este documento já está em processamento ou possui dados para revisão.')

    def mark_running(self, document_id):
        with self.db.session(write=True) as session:
            session.execute(update(Document).where(
                Document.id == document_id, Document.status == 'na_fila',
            ).values(status='extraindo'))

    def complete(self, document_id, extraction):
        fields = validate_fields(extraction['campos'])
        with self.db.session(write=True) as session:
            session.execute(update(Document).where(
                Document.id == document_id, Document.status == 'extraindo',
            ).values(fields=fields, extraction=extraction, status='revisar', error=None,
                     revision=Document.revision + 1, updated=datetime.now(timezone.utc).isoformat()))

    def fail(self, document_id, message):
        with self.db.session(write=True) as session:
            session.execute(update(Document).where(Document.id == document_id).values(
                status='erro', error=message, revision=Document.revision + 1))

    def warnings(self, doc):
        return field_warnings(doc['fields'])
