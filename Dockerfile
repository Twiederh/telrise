# lego (ACME-Client mit DNS-Challenge, Tab Softphone → Zertifikat): v4.21.0 aus den Quellen, fester Commit. Der Patch
# lässt lego nach dem DNS-Eintrag nur einmal warten statt vor jedem Namen neu; dafür hat es keine Einstellung.
FROM golang:1.24-bookworm AS lego
COPY lego/einmal_warten.patch /
RUN git init -q /lego && cd /lego \
 && git fetch -q --depth 1 https://github.com/go-acme/lego 258fb88ec9d716515180cb59247c1c8fdc49c970 \
 && git checkout -q FETCH_HEAD && git apply /einmal_warten.patch \
 && CGO_ENABLED=0 go build -trimpath -ldflags '-s -w -X main.version=4.21.0-telrise' -o /lego-bin ./cmd/lego

FROM python:3.12-slim

ARG TELRISE_VERSION=1.0.0
LABEL org.opencontainers.image.version=$TELRISE_VERSION
ENV PYTHONUNBUFFERED=1 \
    TELRISE_VERSION=$TELRISE_VERSION \
    PIP_NO_CACHE_DIR=1 \
    TELRISE_LISTEN=0.0.0.0 \
    TELRISE_WEB_PORT=8080

WORKDIR /app
# ffmpeg rechnet hochgeladene Klingeltoene ins Cisco-Format um, Ghostscript PDFs in Fax-TIFFs,
# libgssapi-krb5-2 prueft die Tickets der Windows-Anmeldung (windows_anmeldung.py)
RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg ghostscript libgssapi-krb5-2 \
 && rm -rf /var/lib/apt/lists/*
# Ordner unten: Ein neues Volume übernimmt sie samt Eigentümer. Ohne /data/traefik/dyn gibt Traefik auf, wenn es vor telrise
# startet (kein HTTPS bis zum Neustart), ohne /data/recordings gehört der Ordner root, solange der Recorder nie lief.
# requirements.lock: feste Versionen samt SHA-256, erzeugt mit tools/pakete_sperren.sh aus requirements.txt
COPY requirements.lock .
RUN pip install --require-hashes -r requirements.lock \
 && useradd --system --uid 10001 --create-home cme \
 && mkdir -p /data/push /data/traefik/dyn /data/recordings /cisco/gesehen && chown -R cme /data/push /data/traefik /data/recordings /cisco

# Spracherkennung (sprache_dienst.py, Ansagemenüs): kleines deutsches Vosk-Modell (Apache 2.0, 16 kHz, ~45 MB),
# beim Bau geladen und gegen die SHA-256 geprüft. Zur Laufzeit braucht der Dienst kein Internet.
ARG VOSK_MODELL=https://alphacephei.com/vosk/models/vosk-model-small-de-0.15.zip
ARG VOSK_SHA256=b7e53c90b1f0a38456f4cd62b366ecd58803cd97cd42b06438e2c131713d5e43
RUN python -c "import hashlib, io, sys, urllib.request, zipfile; \
d = urllib.request.urlopen(sys.argv[1], timeout=120).read(); \
h = hashlib.sha256(d).hexdigest(); \
assert h == sys.argv[2], 'Vosk-Modell: SHA-256 ' + h; \
zipfile.ZipFile(io.BytesIO(d)).extractall('/opt/vosk')" "$VOSK_MODELL" "$VOSK_SHA256" \
 && mv /opt/vosk/vosk-model-small-de-0.15 /opt/vosk/de

COPY --from=lego /lego-bin /usr/local/bin/lego
# Docker-CLI mit Compose-Plugin für den Dienste-Agent (agent.py, nur im Dienst agent der Installation benutzt)
COPY --from=docker:27.5.1-cli /usr/local/bin/docker /usr/local/bin/docker
COPY --from=docker:27.5.1-cli /usr/local/libexec/docker/cli-plugins/docker-compose /usr/local/libexec/docker/cli-plugins/docker-compose
RUN docker --version && docker compose version
# cosign prüft vor einem Update die Signatur der Images (agent.py, UPDATE_SIGNATUR): feste Version, gegen die SHA-256 aus
# cosign_checksums.txt des Releases geprüft
ARG COSIGN_VERSION=v3.1.7
ARG COSIGN_SHA256=51c91de4d1a42872db0067b48518175e8cb08f6c1d53c21bdc8cb1c552f53afe
RUN python -c "import hashlib, sys, urllib.request; \
d = urllib.request.urlopen('https://github.com/sigstore/cosign/releases/download/' + sys.argv[1] + '/cosign-linux-amd64', timeout=120).read(); \
h = hashlib.sha256(d).hexdigest(); \
assert h == sys.argv[2], 'cosign: SHA-256 ' + h; \
open('/usr/local/bin/cosign', 'wb').write(d)" "$COSIGN_VERSION" "$COSIGN_SHA256" \
 && chmod 755 /usr/local/bin/cosign && cosign version
COPY *.py ./
COPY static ./static
COPY plugins ./plugins
COPY jigasi_g722 ./jigasi_g722
# Cisco-Telefone: Vorlagen der Telefondateien und deutsche Töne (cisco_geraete.py)
COPY cisco ./cisco
COPY tools/cisco/SIP_Germany ./tools/cisco/SIP_Germany
# Vorlage für den Dienste-Agent: legt traefik/traefik.yml der Installation an, wenn sie fehlt (Update von B1)
COPY installation/traefik/traefik.yml ./installation/traefik/traefik.yml
# Sperre der Kommandozeile des Servers (agent.py führt es dort aus)
COPY installation/zugang ./installation/zugang

USER cme
EXPOSE 8080 8081

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=4)"

CMD ["python", "telrise.py"]
