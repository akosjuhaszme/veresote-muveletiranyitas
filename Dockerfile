FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app
COPY requirements.txt requirements-whisper.txt ./
RUN pip install -r requirements.txt
# Opcionális saját beszédfelismerő (magyar átírás a szerveren): docker compose build --build-arg WITH_WHISPER=true
ARG WITH_WHISPER=false
RUN if [ "$WITH_WHISPER" = "true" ]; then pip install -r requirements-whisper.txt; fi

COPY app ./app
COPY CHANGELOG.md ./
# a futó verzió pontos commitja (a felületen és a /healthz-ben látszik): GIT_COMMIT=$(git rev-parse --short HEAD)
ARG GIT_COMMIT=""
ENV APP_COMMIT=$GIT_COMMIT

RUN useradd --system --uid 10001 --home /app zsar && mkdir -p /data && chown zsar /data
USER zsar

ENV DATABASE_URL=sqlite:////data/zello_sar.db \
    AUDIO_DIR=/data/audio \
    LOG_DIR=/data/logs \
    HF_HOME=/data/models
VOLUME ["/data"]
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz').status==200 else 1)"

CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", \
     "--proxy-headers", "--forwarded-allow-ips", "172.16.0.0/12,10.0.0.0/8,192.168.0.0/16"]
