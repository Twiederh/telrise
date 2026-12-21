#!/bin/zsh
# Wählen über eine tote Verbindung (iPhone nach dem Ruhezustand): Der Anruf muss über eine neue hinausgehen.
set -eu
cd "${0:A:h}"
IP=$(ipconfig getifaddr $(route -n get default | awk '/interface:/ {print $2}'))
B=../build
T=$(mktemp -d)
xcrun clang -I$B/headers test_dead_conn.c $B/macos/libtelrisesip.a -framework CoreAudio -framework AudioToolbox \
  -framework CoreFoundation -framework SystemConfiguration -framework Security -framework Foundation \
  -framework AVFoundation -framework VideoToolbox -framework CoreMedia -framework CoreVideo -framework ScreenCaptureKit -lz -lresolv -o $T/test
python3 dead_conn_server.py $IP 15190 > $T/server.txt & S=$!
trap "kill $S" EXIT
sleep 1
$T/test $IP 15190 | tee $T/a.txt
cat $T/server.txt
grep -q "gekappt 1" $T/a.txt && grep -q "Wahl 0" $T/a.txt && grep -q "klingelt 1, beendet 0, Anmeldungen 2" $T/a.txt && echo ok
