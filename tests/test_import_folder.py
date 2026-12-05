import contextlib
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from import_api import register_import_api
from scripts.importar_pdfs import main, send_pdf
from service import ExtractionQueue
from storage import Store
from test_core import pdf_bytes, valid_fields


class ImportApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(self.tmp.name)
        self.extractor = Mock(return_value={
            'campos': valid_fields(), 'evidencias': [], 'alertas': [],
            'paginas_analisadas': [1],
        })
        self.queue = ExtractionQueue(self.store, 'fake', 'model', extractor=self.extractor)
        app = FastAPI()
        register_import_api(app, self.queue)
        self.client = TestClient(app)

    def tearDown(self):
        self.client.close()
        self.queue.close()
        self.store.close()
        self.tmp.cleanup()

    def post(self, content, filename='original.pdf'):
        return self.client.post('/api/importar-pdf', params={'filename': filename}, content=content)

    def test_import_preserves_original_and_duplicate_does_not_extract_again(self):
        content = pdf_bytes()
        first = self.post(content)
        self.assertEqual(first.status_code, 201)
        self.assertTrue(first.json()['created'])
        second = self.post(content, 'outro.PDF')
        self.assertFalse(second.json()['created'])
        self.assertEqual(first.json()['id'], second.json()['id'])
        self.queue.close()
        self.assertEqual(self.extractor.call_count, 1)
        self.assertEqual(self.store.path(first.json()['id']).read_bytes(), content)
        self.assertEqual(self.store.get(first.json()['id'])['status'], 'revisar')

    def test_unconfigured_rejected_without_saving(self):
        self.queue.api_key = ''
        self.assertEqual(self.post(pdf_bytes()).status_code, 503)
        self.assertEqual(self.store.list(), [])

    def test_invalid_and_oversized_rejected(self):
        self.assertEqual(self.post(b'not pdf').status_code, 400)
        with patch('import_api.MAX_PDF_BYTES', 10):
            self.assertEqual(self.post(b'x' * 11).status_code, 413)
        self.assertEqual(self.store.list(), [])


class FolderScriptTests(unittest.TestCase):
    def test_recursive_case_insensitive_continues_errors_and_counts_duplicates(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'sub').mkdir()
            for name in ['a.pdf', 'b.PDF', 'sub/c.pdf', 'ignored.txt']:
                (root / name).write_bytes(b'content')
            with patch('scripts.importar_pdfs.send_pdf', side_effect=[True, ValueError('inválido'), False]) as send:
                with contextlib.redirect_stdout(io.StringIO()) as output, contextlib.redirect_stderr(io.StringIO()):
                    result = main([tmp])
            self.assertEqual(result, 1)
            self.assertEqual(send.call_count, 3)
            self.assertIn('enfileirados=1, duplicados=1, erros=1', output.getvalue())

    def test_simulation_does_not_send_and_ignores_symlinks(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'a.pdf').write_bytes(b'content')
            (root / 'link.pdf').symlink_to(root / 'a.pdf')
            (root / 'loop').symlink_to(root, target_is_directory=True)
            with patch('scripts.importar_pdfs.send_pdf') as send, contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(main([tmp, '--simular']), 0)
            send.assert_not_called()
            self.assertIn('encontrados=1', output.getvalue())

    def test_send_uses_encoded_name_and_returns_creation_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'ação & contrato.PDF'
            path.write_bytes(b'%PDF-example')
            with patch('scripts.importar_pdfs.urlopen') as open_url:
                open_url.return_value.__enter__.return_value = io.BytesIO(b'{"created": false}')
                self.assertFalse(send_pdf('http://127.0.0.1:8080/', path, 30))
            request = open_url.call_args.args[0]
            self.assertIn('filename=a%C3%A7%C3%A3o+%26+contrato.PDF', request.full_url)
            self.assertEqual(request.data, b'%PDF-example')
