# CPU / Apple Silicon portable image.
# The NVIDIA GPU variant lives in Dockerfile.gpu and is selected by docker-compose.gpu.yml.
FROM node:22-slim AS node

FROM python:3.12-slim

COPY --from=node /usr/local/bin/node /usr/local/bin/node

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HF_HOME=/data/huggingface \
    XDG_CACHE_HOME=/data/cache \
    PATH=/opt/venv/bin:$PATH

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ffmpeg \
        curl \
        ca-certificates \
        libgomp1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

RUN python -m venv /opt/venv \
    && /opt/venv/bin/pip install --no-cache-dir --upgrade pip wheel

COPY requirements.txt /app/requirements.txt
RUN /opt/venv/bin/pip install --no-cache-dir -r /app/requirements.txt

# Modèles qui distinguent les voix : vérifiés ici, rien à télécharger à l'usage.
COPY app/services/voice_models.py /tmp/voice_models.py
RUN python /tmp/voice_models.py /opt/voice-models && rm /tmp/voice_models.py
ENV VOICE_MODELS_DIR=/opt/voice-models

COPY app /app/app

RUN mkdir -p /data/media /data/huggingface /data/cache

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8000/health || exit 1

# One worker is required: the job runner and WebSocket broker are in-process.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--proxy-headers", "--forwarded-allow-ips=*"]
