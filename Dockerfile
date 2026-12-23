# P V R G E v3 — forensic media cleanser
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8000 \
    MAX_UPLOAD_MB=150 \
    MAX_CONCURRENCY=2 \
    MAX_BATCH_FILES=12 \
    MAX_ZIP_FILES=50

# ffmpeg/ffprobe do the heavy lifting; curl powers the container healthcheck.
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Writable runtime directories + unprivileged account.
RUN mkdir -p uploads outputs static \
    && useradd --create-home --uid 10001 pvrge \
    && chown -R pvrge:pvrge /app

USER pvrge

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD curl -fsS "http://127.0.0.1:${PORT:-8000}/api/health" || exit 1

# Single worker keeps the concurrency semaphore and RAM budget predictable.
CMD ["sh", "-c", "uvicorn main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1 --proxy-headers --forwarded-allow-ips=*"]
