"""Entrada local para importar PDFs na mesma fila utilizada pela interface."""
from fastapi import HTTPException, Request
from starlette.concurrency import run_in_threadpool

from storage import MAX_PDF_BYTES


def register_import_api(app, queue):
    @app.post('/api/importar-pdf', status_code=201)
    async def import_pdf(request: Request, filename: str):
        if not queue.configured:
            raise HTTPException(503, 'Configure a extração por IA antes de importar para a fila.')
        content = bytearray()
        async for chunk in request.stream():
            if len(content) + len(chunk) > MAX_PDF_BYTES:
                raise HTTPException(413, 'O PDF deve ter no máximo 12 MB.')
            content.extend(chunk)
        try:
            document, created, _ = await run_in_threadpool(
                queue.import_and_queue, filename, bytes(content),
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        return {'id': document['id'], 'created': created}
