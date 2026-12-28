# Umgebung für die Python-Tests (tests/run.sh). Nur lokal, wird nicht veröffentlicht.
FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
RUN apt-get update \
 && apt-get install -y --no-install-recommends openssl ffmpeg ghostscript libgssapi-krb5-2 \
 && rm -rf /var/lib/apt/lists/*
COPY requirements.lock /tmp/web.txt
COPY push-relay/requirements.lock /tmp/relay.txt
RUN pip install --require-hashes -r /tmp/web.txt && pip install --require-hashes -r /tmp/relay.txt
WORKDIR /app
