# PhytoScan production image (CPU).
#
#   docker build -t phytoscan .
#   docker run -p 8000:8000 -e SECRET_KEY=change-me phytoscan
#
# Model weights: if models/weights/*.keras are in the build context they are
# baked into the image. Otherwise the container downloads them at start from
# WEIGHTS_BASE_URL and checks them against models/weights/manifest.json.

FROM python:3.10-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    APP_ENV=production \
    PORT=8000 \
    TF_CPP_MIN_LOG_LEVEL=2

WORKDIR /app

# TensorFlow 2.10 is the version every model was built with; the CPU build
# keeps the image smaller and needs no GPU on the host.
COPY requirements/deploy.txt requirements.txt
RUN pip install "tensorflow-cpu==2.10.1" -r requirements.txt

COPY . .

# The app runs as an unprivileged user (uid 1000). The entrypoint starts as
# root only to hand a mounted data volume to that user, then drops to it.
RUN useradd --create-home --uid 1000 app \
 && mkdir -p static/uploads database storage/photos \
 && chown -R app:app static/uploads database storage models/weights

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=180s --retries=3 \
  CMD python -c "import os,urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\",\"8000\")}/healthz', timeout=4)" || exit 1

ENTRYPOINT ["sh", "deploy/docker-entrypoint.sh"]
