#!/bin/zsh
# Tote Verbindung auf dem iPhone: „alt“ zeigt den Fehler, mit frischer Verbindung („neu“) muss es gehen.
set -eu
cd "${0:A:h}"
IP=$(ipconfig getifaddr $(route -n get default | awk '/interface:/ {print $2}'))
B=../build
T=$(mktemp -d)
xcrun clang -I$B/headers test_stale_conn.c $B/macos/libtelrisesip.a -framework CoreAudio -framework AudioToolbox \
  -framework CoreFoundation -framework SystemConfiguration -framework Security -framework Foundation \
  -framework AVFoundation -framework VideoToolbox -framework CoreMedia -framework CoreVideo -framework ScreenCaptureKit -lz -lresolv -o $T/test
P=15200
lauf() {   # was, alt|neu, erwartetes Ergebnis
  P=$((P + 1))
  python3 dead_conn_server.py $IP $P ${1/wahl/reset} > $T/server.txt & S=$!
  sleep 1
  $T/test $IP $P $1 $2 > $T/a.txt 2>&1 || true
  kill $S
  echo "$1 $2: $(grep -aE '^(Ergebnis|Anmeldung|beendet|.*Broken pipe)' $T/a.txt | tr '\n' ' ')"
  grep -aq "Ergebnis $3" $T/a.txt || { echo FEHLER; cat $T/server.txt; tail -20 $T/a.txt; exit 1; }
}
lauf anmelden alt "angemeldet 0"
lauf anmelden neu "angemeldet 1, Fehler 0"
lauf wahl alt "klingelt 0"
lauf wahl neu "klingelt 1, beendet 0"
echo ok
