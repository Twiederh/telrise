#!/bin/sh
# build-msi.sh <Ordner> <Build> – baut <Ordner>/Telrise-Windows.msi aus Telrise.exe und cacert.pem in diesem Ordner (wixl im Container)
set -e
O=$(cd "$1" && pwd); NR=$2
cd "$(dirname "$0")/.."
docker build -q -t telrise-wixl - >/dev/null <<'D'
FROM debian:13
RUN apt-get update -qq && apt-get install -y -qq --no-install-recommends wixl msitools >/dev/null
D
V=$(sed 's/\.[^.]*$//' ../VERSION | tr -d '[:space:]')
docker run --rm -e DEBUG="$DEBUG" -v "$O:/o" -v "$PWD/windows:/w:ro" telrise-wixl sh -ec '
  mkdir /q; cp /o/Telrise.exe /o/cacert.pem /w/res/telrise.ico /q/
  wixl -a x64 -D VERSION='"$V.$NR"' -D QUELLE=/q -o /o/Telrise-Windows.msi /w/telrise.wxs
  msiinfo export /o/Telrise-Windows.msi Property | grep -E "^Product(Version|Code|Name)|REINSTALL|ALLUSERS|MSIINSTALL"
  [ -z "$DEBUG" ] || for t in Upgrade InstallExecuteSequence CustomAction File Component Directory Shortcut Media; do echo "== $t"; msiinfo export /o/Telrise-Windows.msi $t; done'
