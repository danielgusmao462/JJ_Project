"""Smoke test HTTP real da aplicação NiceGUI, sem navegador ou LLM."""
import importlib.util
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from storage import Store
from test_core import pdf_bytes


@unittest.skipUnless(importlib.util.find_spec('nicegui'), 'NiceGUI não instalado neste interpretador')
class InterfaceSmokeTest(unittest.TestCase):
    def test_server_page_health_and_original_download(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Store(directory)
            original = pdf_bytes()
            doc, _ = store.import_pdf('teste.pdf', original)
            store.close()
            with socket.socket() as listener:
                listener.bind(('127.0.0.1', 0))
                port = listener.getsockname()[1]
            env = {**os.environ, 'DATA_DIR': directory, 'HOST': '127.0.0.1',
                   'PORT': str(port), 'LLM_API_KEY': '', 'LLM_MODEL': ''}
            with tempfile.TemporaryFile(mode='w+') as log:
                process = subprocess.Popen([sys.executable, 'main.py'],
                                           cwd=Path(__file__).resolve().parents[1],
                                           env=env, stdout=log, stderr=log)
                try:
                    base = f'http://127.0.0.1:{port}'
                    for _ in range(80):
                        try:
                            with urllib.request.urlopen(base + '/health', timeout=1) as response:
                                self.assertEqual(json.load(response), {'status': 'ok'})
                            break
                        except (urllib.error.URLError, TimeoutError):
                            if process.poll() is not None:
                                log.seek(0)
                                self.fail(log.read())
                            time.sleep(.25)
                    else:
                        self.fail('Servidor não iniciou em 20 segundos.')
                    with urllib.request.urlopen(base, timeout=10) as response:
                        self.assertEqual(response.status, 200)
                        self.assertIn('Acervo Municipal', response.read().decode())
                    with urllib.request.urlopen(f'{base}/documentos/{doc["id"]}/pdf?download=true') as response:
                        self.assertEqual(response.read(), original)
                        self.assertIn('attachment', response.headers['Content-Disposition'])
                    with self.assertRaises(urllib.error.HTTPError) as caught:
                        urllib.request.urlopen(base + '/documentos/inexistente/pdf')
                    self.assertEqual(caught.exception.code, 404)
                finally:
                    process.terminate()
                    try:
                        process.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=5)
