#!/usr/bin/env python3
"""Importa uma árvore de PDFs no sistema aberto, usando apenas Python padrão."""
import argparse
import json
import os
from pathlib import Path
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

MAX_PDF_BYTES = 12 * 1024 * 1024


def send_pdf(url, path, timeout):
    # Leitura limitada mesmo se o arquivo crescer durante a importação.
    with path.open('rb') as stream:
        content = stream.read(MAX_PDF_BYTES + 1)
    if not content or len(content) > MAX_PDF_BYTES:
        raise ValueError('O PDF deve ter entre 1 byte e 12 MB.')
    request = Request(
        url.rstrip('/') + '/api/importar-pdf?' + urlencode({'filename': path.name}),
        data=content, headers={'Content-Type': 'application/pdf'}, method='POST',
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            return json.load(response)['created']
    except HTTPError as exc:
        detail = exc.read().decode('utf-8', errors='replace')
        raise ValueError(f'HTTP {exc.code}: {detail}') from None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('pasta', type=Path, help='Pasta de origem; inclui todas as subpastas.')
    parser.add_argument('--url', default='http://127.0.0.1:8080', help='Endereço do sistema.')
    parser.add_argument('--timeout', type=float, default=120, help='Tempo limite por envio, em segundos.')
    parser.add_argument('--simular', action='store_true', help='Lista os PDFs sem enviar arquivos.')
    args = parser.parse_args(argv)
    if not args.pasta.is_dir():
        parser.error('A pasta de origem não existe ou não é um diretório.')
    if args.timeout <= 0:
        parser.error('O timeout deve ser positivo.')
    counts = {'encontrados': 0, 'enfileirados': 0, 'duplicados': 0, 'erros': 0}

    def traversal_error(error):
        counts['erros'] += 1
        print(f'ERRO ao acessar pasta: {error}', file=sys.stderr, flush=True)

    for directory, subdirs, files in os.walk(args.pasta, onerror=traversal_error, followlinks=False):
        subdirs.sort()
        for name in sorted(files):
            path = Path(directory) / name
            if path.suffix.lower() != '.pdf' or path.is_symlink():
                continue
            counts['encontrados'] += 1
            if args.simular:
                print(f'PDF: {path}', flush=True)
                continue
            try:
                created = send_pdf(args.url, path, args.timeout)
            except (OSError, ValueError, URLError) as exc:
                counts['erros'] += 1
                print(f'ERRO: {path}: {exc}', file=sys.stderr, flush=True)
            else:
                counts['enfileirados' if created else 'duplicados'] += 1
                print(f'{"ENFILEIRADO" if created else "DUPLICADO"}: {path}', flush=True)
    print('Resumo: ' + ', '.join(f'{key}={value}' for key, value in counts.items()), flush=True)
    return 1 if counts['erros'] else 0


if __name__ == '__main__':
    sys.exit(main())
