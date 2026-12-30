# Werkzeuge für bauen.sh; läuft auf jedem Rechner mit Docker (auch Apple-Chip), nichts davon landet im ISO
FROM debian:13-slim
RUN apt-get update -q && apt-get install -y -q --no-install-recommends \
      apt-utils bash ca-certificates curl debian-keyring dpkg-dev gpg gpgv git python3 skopeo xorriso zstd
