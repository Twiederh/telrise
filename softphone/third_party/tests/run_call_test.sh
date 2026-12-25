#!/bin/zsh
# Anruftest der C-Schicht: zwei Prozesse direkt über die LAN-Adresse (baresip nimmt kein Loopback).
# A ruft B mit SRTP (RTP/SAVP wie Kamailio zu iOS), hält mit Call-Info: remotecc, setzt fort, legt auf.
set -eu
cd "${0:A:h}"
IP=$(ipconfig getifaddr $(route -n get default | awk '/interface:/ {print $2}'))   # LAN oder WLAN, nicht fest en0
B=../build
T=$(mktemp -d)
sed "s|LAN_IP|$IP|g" test_call.c > $T/test_call.c
xcrun clang -I$B/headers $T/test_call.c $B/macos/libtelrisesip.a -framework CoreAudio -framework AudioToolbox \
  -framework CoreFoundation -framework SystemConfiguration -framework Security -framework Foundation \
  -framework AVFoundation -framework VideoToolbox -framework CoreMedia -framework CoreVideo -framework ScreenCaptureKit -lz -lresolv -o $T/test_call
($T/test_call B 15070 > $T/b.txt 2>&1 &)
sleep 1
RECFILE=$T/rec.wav $T/test_call A 15080 "sip:B@$IP:15070" > $T/a.txt 2>&1
sleep 1.5
pkill -f "$T/test_call" || true
ok=$(grep -c 'SIP/2.0 200' $T/a.txt); ci=$(grep -c 'Call-Info' $T/a.txt)
rec=$(stat -f %z $T/rec.wav 2>/dev/null || echo 0)
echo "200 OK: $ok (erwartet 4), Call-Info: $ci (erwartet 2), $(grep -o 'info: .*' $T/a.txt), Aufnahme: $rec Byte (erwartet > 50000), $(grep -o 'record -*[0-9]*' $T/a.txt)"
[ "$ok" -ge 4 ] && [ "$ci" -eq 2 ] && grep -q "menc=srtp" $T/a.txt && [ "$rec" -gt 50000 ] || exit 1

# Zweiter Lauf über TLS: B mit selbst signiertem Zertifikat (IP im SAN), A prüft es (sip_cafile)
openssl req -x509 -newkey rsa:2048 -nodes -keyout $T/key.pem -out $T/crt.pem -days 1 -subj "/CN=$IP" \
  -addext "subjectAltName=IP:$IP" >/dev/null 2>&1
cat $T/crt.pem $T/key.pem > $T/b.pem
(CERT=$T/b.pem $T/test_call B 15090 > $T/b2.txt 2>&1 &)
sleep 1
CAFILE=$T/crt.pem $T/test_call A 15100 "sip:B@$IP:15091;transport=tls" > $T/a2.txt 2>&1
sleep 1.5
pkill -f "$T/test_call" || true
ok=$(grep -c 'SIP/2.0 200' $T/a2.txt)
echo "TLS: 200 OK: $ok (erwartet 4), $(grep -o 'info: .*' $T/a2.txt)"
[ "$ok" -ge 4 ] && grep -q "menc=srtp" $T/a2.txt


# Video: H.264 und H.265 mit Testbild in beide Richtungen
for vc in H264 H265; do
  (VCODEC=$vc $T/test_call B 15130 > $T/bv.txt 2>&1 &)
  sleep 1
  LOGALL=1 VCODEC=$vc $T/test_call A 15140 "sip:B@$IP:15130" > $T/av.txt 2>&1
  sleep 1.5
  pkill -f "$T/test_call" || true
  ra=$(grep -o 'A video remote=[0-9]*' $T/av.txt | grep -o '[0-9]*$' || echo 0)
  rb=$(grep -o 'B video remote=[0-9]*' $T/bv.txt | grep -o '[0-9]*$' || echo 0)
  echo "Video $vc: Bilder bei A $ra, bei B $rb (erwartet je > 10), $(grep -ho 'Kodierer [^,]*' $T/av.txt | head -1)"
  [ "$ra" -gt 10 ] && [ "$rb" -gt 10 ] || { grep -h -i -E "telrisevideo|video" $T/av.txt $T/bv.txt | head -20; exit 1; }
  # Bildschirm statt Kamera: ohne Auswahl ENODEV (19), zurück zur Kamera geht
  echo "Bildschirm $vc: $(grep -o 'screen .*' $T/av.txt | tr '\n' ' ')"
  grep -q "screen on (ohne Auswahl) 19" $T/av.txt && grep -q "screen off 0" $T/av.txt || exit 1
done

# Anruf eines Cisco 8845: H.264 nur mit packetization-mode=0, die Antwort muss es annehmen (nicht nur H.265)
(LOGALL=1 VCODEC=H264,H265 $T/test_call B 15170 > $T/bz.txt 2>&1 &)
sleep 1
python3 cisco_angebot.py $IP 15170 || exit 1
pkill -f "$T/test_call" || true

# Umschalten (telrisecodec.h): beginnt mit H.264, zwischen zwei Telrise-Apps geht es mit H.265 weiter …
for paar in "H264,H265 H264,H265 ja" "H264,H265 H264 nein"; do
  p=(${=paar})
  (LOGALL=1 VCODEC=$p[2] $T/test_call B 15150 > $T/bc.txt 2>&1 &)
  sleep 1
  DAUER=4 LOGALL=1 VCODEC=$p[1] $T/test_call A 15160 "sip:B@$IP:15150" > $T/ac.txt 2>&1
  sleep 1.5
  pkill -f "$T/test_call" || true
  n=$(cat $T/ac.txt $T/bc.txt | grep -c 'Video jetzt mit H265' || true)
  echo "A $p[1], B $p[2]: $n mal auf H265 umgeschaltet, $(cat $T/ac.txt | grep -o 'A video remote=[0-9]*'), $(cat $T/bc.txt | grep -o 'B video remote=[0-9]*')"
  if [ $p[3] = ja ]; then [ $n -ge 2 ]; else [ $n -eq 0 ]; fi || { grep -h -iE "telrisevideo|jetzt|video enc" $T/ac.txt $T/bc.txt | head -30; exit 1; }
done
