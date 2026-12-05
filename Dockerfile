FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DATA_DIR=/app/data \
    HOST=0.0.0.0 \
    PORT=8080

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && useradd --create-home --uid 10001 appuser \
    && mkdir -p /app/data \
    && chown -R appuser:appuser /app

COPY --chown=appuser:appuser main.py app.py import_api.py storage.py service.py extract.py schemas.py database.py models.py alembic.ini ./
COPY --chown=appuser:appuser extraction_refinements ./extraction_refinements
COPY --chown=appuser:appuser migrations ./migrations
COPY --chown=appuser:appuser assets ./assets
COPY --chown=appuser:appuser tests ./tests
COPY --chown=appuser:appuser scripts/importar_pdfs.py ./scripts/
USER appuser
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/health', timeout=3)"
CMD ["python", "main.py"]
