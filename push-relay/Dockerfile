FROM python:3.12-slim
ARG TELRISE_VERSION=1.0.0
LABEL org.opencontainers.image.version=$TELRISE_VERSION
ENV TELRISE_VERSION=$TELRISE_VERSION
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
# alle Module des Relays (relay, pushenc, zentrale, weiterleitung); im Ordner liegen keine Tests
COPY *.py ./
# Gemeinsames Volume mit telrise (APNs-Schluessel, Secret, Status): gleiche Benutzer-ID wie dort (10001)
RUN useradd --system --uid 10001 --no-create-home relay \
 && mkdir -p /data /fehlversuche && chown relay /data /fehlversuche
VOLUME /data
USER relay
EXPOSE 8092 5072
CMD ["python", "-u", "relay.py"]
