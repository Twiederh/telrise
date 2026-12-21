#!/bin/sh
# Zweites Asterisk aus demselben Image, mit eigener Konfiguration und demselben Satz Module
cp /opt/telrise/modules.conf /etc/asterisk/modules.conf
printf 'load => res_pjsip_registrar.so\nload => app_echo.so\nload => app_senddtmf.so\n' >> /etc/asterisk/modules.conf
# Probelauf Spracherkennung (Ablauf M8): Module für AEAP stehen schon in modules.conf der Anlage
# Die Probe läuft in Kanälen aus AMI-Originate, dort sperrt Asterisk Set(DB(…)) ("Dangerous function"). Nur im Amt.
sed -i 's/^\[options\]$/[options]\nlive_dangerously = yes/' /etc/asterisk/asterisk.conf
# codecs=slin16: Asterisk schickt immer 16 kHz (der Codec heißt bei 8 und 16 kHz "slin", der Dienst sieht die Rate nicht)
printf '[sprache]\ntype=client\nurl=ws://%s\nprotocol=speech_to_text\ncodecs=slin16\n' "$SPRACHE" > /etc/asterisk/aeap.conf
for f in pjsip extensions manager; do
  sed -e "s|@KENNWORT@|$AMI_SECRET|g" -e "s|@ANLAGE_IP@|$ANLAGE_IP|g" "/amt/$f.conf" > "/etc/asterisk/$f.conf"
done
# 4 s festes A-law-Byte, so erkennt das Test-Telefon die Ansage (TON_AMT in szenarien.py)
python3 -c 'open("/tmp/ton.alaw", "wb").write(bytes([0x77]) * 32000)'
# Ablauf M8: 6 s lange Ansage, 3 s Stille nach einem gesprochenen Wort (sonst sieht die Erkennung kein Wortende)
python3 -c 'open("/tmp/ansage6.alaw", "wb").write(bytes([0x77]) * 48000); open("/tmp/stille.alaw", "wb").write(bytes([0xd5]) * 24000)'
# Abläufe R (Aufzeichnung): 60 s Sinus 400 Hz, in der Aufnahme von der Seite des Geräts (1000 Hz) zu unterscheiden.
# A-law wie alaw() in sipclient.py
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
# Abläufe F (Fax): eine Testseite als Fax-TIFF (G4, 1728 Punkte breit, 204x196 dpi) mit Balken am linken Rand
python3 - <<'PY2'
w, h = 1728, 1100
seite = bytearray()
for y in range(h):
    zeile = bytearray(w // 8)
    if (y // 40) % 3 == 0:
        zeile[20:100] = b"\xff" * 80
    seite += zeile
open("/tmp/seite.pbm", "wb").write(b"P4\n%d %d\n" % (w, h) + bytes(seite))
PY2
ppm2tiff -c g4 -R 204,196 /tmp/seite.pbm /tmp/seite.tif && tiffset -s 283 196 /tmp/seite.tif
# Eine Seite Rauschen: über T.38 gut 2 min (Ablauf RP16: länger als RAND_RTP_TIMEOUT ohne RTP)
python3 - <<'PY3'
import random
w, h = 1728, 450
r = random.Random(1)
open("/tmp/lang.pbm", "wb").write(b"P4\n%d %d\n" % (w, h) + r.randbytes(w // 8 * h))
PY3
ppm2tiff -c g4 -R 204,196 /tmp/lang.pbm /tmp/lang.tif && tiffset -s 283 196 /tmp/lang.tif
exec asterisk -f -vv
