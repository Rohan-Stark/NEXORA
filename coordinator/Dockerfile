FROM python:3.15-slim AS build
WORKDIR /build
COPY . .
RUN python -m venv /opt/venv && /opt/venv/bin/pip install --no-cache-dir .

FROM python:3.15-slim
ENV PATH="/opt/venv/bin:$PATH" PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY --from=build /opt/venv /opt/venv
COPY alembic.ini .
COPY migrations migrations
USER 65532:65532
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=5s --start-period=15s --retries=3 \
  CMD ["python", "-c", "import os, urllib.request; port = os.environ.get('NEXORA_HTTP_PORT', '8000'); urllib.request.urlopen('http://127.0.0.1:' + port + '/health', timeout=3).close()"]
CMD ["python", "-m", "nexora_coordinator"]
