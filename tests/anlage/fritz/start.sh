#!/bin/sh
# Fritz!Box-Attrappe am Standort: Asterisk aus dem Image der Anlage mit eigener Konfiguration (wie amt/start.sh)
cp /opt/telrise/modules.conf /etc/asterisk/modules.conf
printf 'load => res_pjsip_registrar.so\nload => app_echo.so\n' >> /etc/asterisk/modules.conf
for f in pjsip extensions manager; do sed "s|@KENNWORT@|$AMI_SECRET|g" "/fritz/$f.conf" > "/etc/asterisk/$f.conf"; done
: > /etc/asterisk/aeap.conf                    # keine Spracherkennung
# Set(DB(…)) in merken (wie im Amt)
sed -i 's/^\[options\]$/[options]\nlive_dangerously = yes/' /etc/asterisk/asterisk.conf
# 60 s Sinus 400 Hz in A-law (wie amt/start.sh, alaw() in sipclient.py)
python3 - <<'PY'
import math
def alaw(x):
    sign = 0x80 if x >= 0 else 0
    m = min(x if x >= 0 else -x - 1, 32767) >> 4
    exp = max(m.bit_length() - 4, 0) if m > 15 else 0
    man = (m >> (exp - 1)) & 15 if exp > 1 else m & 15
    return (sign | exp << 4 | man) ^ 0x55
open("/tmp/ton400.alaw", "wb").write(bytes(alaw(int(6000 * math.sin(2 * math.pi * 400 * i / 8000))) for i in range(480000)))
PY
exec asterisk -f -vv
