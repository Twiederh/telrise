#!/bin/sh
# Lasttest gegen einen echten Server (dort vorher server.sh start), Aufruf auf dem Rechner des Generators:
#   HOST_IP=192.0.2.12 ICH_IP=192.0.2.50 [TELEFONE=100 APPS=0 BLF=5 STUFEN="20 40 46" …] sh fern.sh
# Neben dieser Datei liegen last.py und sipclient.py (tests/anlage). Variablen wie in los.sh, dazu APPS und START.
cd "$(dirname "$0")" || exit 1
export SIP_DOMAIN="${SIP_DOMAIN:-$HOST_IP}" TELEFONE="${TELEFONE:-100}" APPS="${APPS:-0}" BLF="${BLF:-5}" STUFEN="${STUFEN:-20 40 44 46}"
export RATE="${RATE:-3}" HALTEN="${HALTEN:-15}" EXTERN="${EXTERN:-0}" VIDEO="${VIDEO:-0}" PROZESSE="${PROZESSE:-1}" ABO_RATE="${ABO_RATE:-50}"
export RTPE_PORTS="${RTPE_PORTS:-42000-43999}" AMT="${AMT:-172.30.90.30}" AMT_KENNWORT="${AMT_KENNWORT:-}"
export ERGEBNIS="${ERGEBNIS:-.}" PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
exec python3 last.py
