"""Exclusão individual/em lote e proteção de dados em caso de falha."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from storage import ConflictError, Store
from test_core import pdf_bytes, valid_fields


class DeletionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(self.tmp.name)
        self.addCleanup(self.store.close)
        self.docs = [self.store.import_pdf(f'{n}.pdf', pdf_bytes(n))[0] for n in (1, 2)]

    def revisions(self):
        return {d['id']: d['revision'] for d in self.docs}

    def test_individual_removes_pdf_and_allows_reimport(self):
        doc = self.docs[0]
        path = self.store.path(doc['id'])
        self.assertEqual(self.store.delete_many({doc['id']: 0}), 1)
        self.assertFalse(path.exists())
        with self.assertRaises(ValueError):
            self.store.get(doc['id'])
        self.assertEqual(len(self.store.list()), 1)
        _, created = self.store.import_pdf('novo.pdf', pdf_bytes())
        self.assertTrue(created)

    def test_batch_removes_all_records_and_files(self):
        self.assertEqual(self.store.delete_many(self.revisions()), 2)
        self.assertEqual(self.store.list(), [])
        self.assertEqual(list(self.store.files.iterdir()), [])

    def test_busy_or_stale_document_prevents_entire_batch(self):
        doc = self.docs[1]
        self.store.save(doc['id'], valid_fields(), 0)
        with self.assertRaises(ConflictError):
            self.store.delete_many(self.revisions())
        self.store.queue(self.docs[0]['id'])
        for status in ('na_fila', 'extraindo'):
            with self.subTest(status=status):
                if status == 'extraindo':
                    self.store.mark_running(self.docs[0]['id'])
                current = {d['id']: d['revision'] for d in self.store.list()}
                with self.assertRaises(ConflictError):
                    self.store.delete_many(current)
        self.assertEqual(len(self.store.list()), 2)
        self.assertEqual(len(list(self.store.files.glob('*.pdf'))), 2)

    def test_missing_id_prevents_batch_and_empty_selection_is_rejected(self):
        with self.assertRaises(ConflictError):
            self.store.delete_many({**self.revisions(), 'missing': 0})
        with self.assertRaises(ValueError):
            self.store.delete_many({})
        self.assertEqual(len(self.store.list()), 2)

    def test_file_failure_restores_earlier_files_and_database(self):
        original = Path.replace
        def fail_second(source, target):
            if source.name == f'{self.docs[1]["id"]}.pdf':
                raise OSError('disco indisponível')
            return original(source, target)
        with patch.object(Path, 'replace', fail_second):
            with self.assertRaises(OSError):
                self.store.delete_many(self.revisions())
        self.assertEqual(len(self.store.list()), 2)
        for n, doc in enumerate(self.docs, 1):
            self.assertEqual(self.store.path(doc['id']).read_bytes(), pdf_bytes(n))
        self.assertEqual(len(list(self.store.files.iterdir())), 2)

    def test_database_failure_restores_files(self):
        from sqlalchemy.orm import Session
        with patch.object(Session, 'flush', side_effect=RuntimeError('falha de banco')):
            with self.assertRaises(RuntimeError):
                self.store.delete_many(self.revisions())
        self.assertEqual(len(self.store.list()), 2)
        self.assertEqual(len(list(self.store.files.glob('*.pdf'))), 2)
