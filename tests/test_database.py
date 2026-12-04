"""Migração real do esquema legado, transações e concorrência."""
import hashlib
import json
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy import inspect, select, update

from models import Base, Document
from storage import ConflictError, Store
from test_core import pdf_bytes, valid_fields

LEGACY_DDL = '''CREATE TABLE documents (
    id TEXT PRIMARY KEY, sha256 TEXT NOT NULL UNIQUE,
    filename TEXT NOT NULL, pages INTEGER NOT NULL, size INTEGER NOT NULL,
    status TEXT NOT NULL, fields TEXT NOT NULL, extraction TEXT,
    error TEXT, revision INTEGER NOT NULL DEFAULT 0,
    created TEXT NOT NULL, updated TEXT NOT NULL)'''


class DatabaseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.stores = []

    def tearDown(self):
        for store in self.stores:
            store.close()
        self.tmp.cleanup()

    def store(self):
        store = Store(self.root)
        self.stores.append(store)
        return store

    def legacy(self):
        pdf = pdf_bytes()
        document_id = 'a' * 32
        fields = valid_fields()
        extraction = {'campos': fields, 'evidencias': [{'campo': 'credor', 'pagina': 1, 'trecho': 'Contratada'}], 'alertas': []}
        (self.root / 'pdfs').mkdir()
        (self.root / 'pdfs' / f'{document_id}.pdf').write_bytes(pdf)
        row = (document_id, hashlib.sha256(pdf).hexdigest(), 'Contrato antigo.pdf', 1, len(pdf),
               'revisado', json.dumps(fields, ensure_ascii=False), json.dumps(extraction), None,
               7, '2025-03-27T00:00:00+00:00', '2025-03-28T00:00:00+00:00')
        with sqlite3.connect(self.root / 'documents.sqlite3') as db:
            db.execute(LEGACY_DDL)
            db.execute('INSERT INTO documents VALUES (?,?,?,?,?,?,?,?,?,?,?,?)', row)
        return row, pdf, extraction

    def assert_schema_current(self, store):
        with store.db.engine.connect() as connection:
            context = MigrationContext.configure(connection)
            self.assertEqual(context.get_current_revision(), '0002_indexes')
            self.assertEqual(compare_metadata(context, Base.metadata), [])

    def test_fresh_database_is_versioned_and_matches_models(self):
        store = self.store()
        self.assert_schema_current(store)
        self.assertFalse((self.root / 'backups').exists())

    def test_legacy_migration_preserves_rows_files_evidence_and_backup(self):
        old_row, pdf, extraction = self.legacy()
        store = self.store()
        self.assert_schema_current(store)
        with sqlite3.connect(store.database) as db:
            self.assertEqual(db.execute('SELECT * FROM documents').fetchone(), old_row)
        doc = store.get(old_row[0])
        self.assertEqual(doc['extraction'], extraction)
        self.assertEqual(doc['revision'], 7)
        self.assertEqual(store.path(doc['id']).read_bytes(), pdf)
        backups = list((self.root / 'backups').glob('*.sqlite3'))
        self.assertEqual(len(backups), 1)
        with sqlite3.connect(backups[0]) as db:
            self.assertEqual(db.execute('SELECT * FROM documents').fetchone(), old_row)
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
        self.store()  # A segunda inicialização não repete migração nem backup.
        self.assertEqual(len(list((self.root / 'backups').glob('*.sqlite3'))), 1)
        changed = dict(doc['fields'], credor='Credor atualizado')
        self.assertEqual(store.save(doc['id'], changed, 7, reviewed=True)['revision'], 8)

    def test_unknown_legacy_schema_is_not_silently_stamped_or_changed(self):
        with sqlite3.connect(self.root / 'documents.sqlite3') as db:
            db.execute('CREATE TABLE documents (id TEXT PRIMARY KEY, custom TEXT)')
            db.execute("INSERT INTO documents VALUES ('id', 'preservar')")
        with self.assertRaisesRegex(RuntimeError, 'desconhecida'):
            Store(self.root)
        with sqlite3.connect(self.root / 'documents.sqlite3') as db:
            self.assertEqual(db.execute('SELECT * FROM documents').fetchone(), ('id', 'preservar'))
            self.assertEqual(db.execute("SELECT count(*) FROM sqlite_master WHERE name='alembic_version'").fetchone()[0], 0)

    def test_failed_transaction_rolls_back(self):
        store = self.store()
        doc, _ = store.import_pdf('original.pdf', pdf_bytes())
        with self.assertRaises(RuntimeError):
            with store.db.session(write=True) as session:
                session.execute(update(Document).where(Document.id == doc['id']).values(filename='alterado.pdf'))
                raise RuntimeError('rollback')
        self.assertEqual(store.get(doc['id'])['filename'], 'original.pdf')

    def test_failed_import_removes_only_new_files(self):
        store = self.store()
        with patch('storage.Document.to_dict', side_effect=RuntimeError('failure')):
            with self.assertRaises(RuntimeError):
                store.import_pdf('original.pdf', pdf_bytes())
        self.assertEqual(store.list(), [])
        self.assertEqual(list(store.files.iterdir()), [])

    def test_parallel_duplicate_uploads_create_one_record_and_file(self):
        store = self.store()
        pdf = pdf_bytes()
        with ThreadPoolExecutor(max_workers=4) as workers:
            results = list(workers.map(lambda n: store.import_pdf(f'{n}.pdf', pdf), range(4)))
        self.assertEqual(sum(created for _, created in results), 1)
        self.assertEqual(len({doc['id'] for doc, _ in results}), 1)
        self.assertEqual(len(store.list()), 1)
        self.assertEqual(len(list(store.files.glob('*.pdf'))), 1)

    def test_parallel_edits_allow_exactly_one_revision(self):
        store = self.store()
        doc, _ = store.import_pdf('original.pdf', pdf_bytes())

        def save(name):
            try:
                store.save(doc['id'], dict(valid_fields(), credor=name), 0)
                return True
            except ConflictError:
                return False

        with ThreadPoolExecutor(max_workers=2) as workers:
            results = list(workers.map(save, ['A', 'B']))
        self.assertEqual(sum(results), 1)
        self.assertEqual(store.get(doc['id'])['revision'], 1)

    def test_filters_run_in_sql_and_treat_wildcards_literally(self):
        store = self.store()
        doc, _ = store.import_pdf('Contrato 100%.pdf', pdf_bytes())
        fields = dict(valid_fields(), objeto='Serviço de alimentação')
        store.save(doc['id'], fields, 0, reviewed=True)
        self.assertEqual(len(store.list(query='alimentacao', status='revisado', start='2025-03-01', end='2025-03-31')), 1)
        self.assertEqual(len(store.list(query='%')), 1)
        self.assertEqual(store.list(query='_'), [])
        self.assertEqual(store.list(query="' OR 1=1 --"), [])
        self.assertEqual(store.list(status='importado'), [])
        self.assertEqual(store.list(end='2025-03-26'), [])

    def test_sessions_do_not_share_identity_maps(self):
        store = self.store()
        doc, _ = store.import_pdf('original.pdf', pdf_bytes())
        with store.db.session() as first, store.db.session() as second:
            one = first.scalar(select(Document).where(Document.id == doc['id']))
            two = second.get(Document, doc['id'])
            self.assertIsNot(one, two)
