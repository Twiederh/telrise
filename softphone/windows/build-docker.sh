#!/bin/sh
# build-docker.sh – baut Telrise.exe (x64) ohne Windows: MinGW-w64 (UCRT) in einem Debian-Container.
#   softphone/windows/build-docker.sh          Ergebnis: windows/build/mingw/Telrise.exe und cacert.pem
#   NEU=1 …                                    Abhängigkeiten (OpenSSL, opus, re, baresip) neu bauen
# Quellen wie auf dem Mac (third_party/fetch.sh, mit Patches). Für die Weitergabe bleibt build.ps1 (MSVC, Signatur) der
# übliche Weg; diese Fassung ist nicht signiert.
set -e
cd "$(dirname "$0")/.."
IMG=telrise-mingw VOL=telrise-mingw-deps
[ -d third_party/src/baresip ] || zsh third_party/fetch.sh
docker build -q -t $IMG - >/dev/null <<'D'
FROM debian:13
RUN apt-get update -qq && apt-get install -y -qq --no-install-recommends g++-mingw-w64-ucrt64 cmake ninja-build make perl git ca-certificates >/dev/null
# Die Bibliotheken des arm64-Pakets haben kein Inhaltsverzeichnis
RUN find /usr/lib/gcc/x86_64-w64-mingw32ucrt -name '*.a' -exec x86_64-w64-mingw32ucrt-ranlib {} +
D
[ -z "$NEU" ] || docker volume rm -f $VOL >/dev/null
NR=$(git rev-list --count HEAD) HASH=$(git rev-parse --short HEAD)
[ -z "$(git status --porcelain -- .)" ] || HASH="$HASH+"
mkdir -p windows/build/mingw
docker run --rm -v "$PWD:/s:ro" -v "$PWD/windows/build/mingw:/out" -v $VOL:/b -e NR="$NR" -e HASH="$HASH" $IMG sh /s/windows/build-docker-innen.sh
ls -l windows/build/mingw
