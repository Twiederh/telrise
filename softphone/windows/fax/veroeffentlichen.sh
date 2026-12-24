#!/bin/zsh
# veroeffentlichen.sh – baut den Faxdrucker „Telrise Fax“ für Windows (per SSH auf dem Windows-Rechner, dort auch signiert) und für
# den Mac (beispiele/dr-scan mit FAX=1, von Apple beglaubigt) und legt auf GitHub die Vorabversion fax-<Build> mit beiden an, dazu
# Telrise-Fax.msi und .dmg auf TELRISE_APPS_URL.
# Text: NEUES.md und NEUES.en.md, vorher anpassen. UPLOAD=0: nur bauen. Einstellungen wie ../veroeffentlichen.sh (Lokal.xcconfig).
set -e -o pipefail
cd "${0:A:h}"
wert() { sed -n "s/^$1 *= *//p" ../../Lokal.xcconfig 2>/dev/null | tail -1; }
fehler() { echo "FEHLER: $*"; exit 1; }
WIN=$(wert TELRISE_WIN_SSH) ZERT=$(wert TELRISE_WIN_ZERT | tr -d ' ' | tr a-f A-F) MAC=../../../beispiele/dr-scan O=../build/fax
[ -n "$WIN" ] || fehler "TELRISE_WIN_SSH fehlt in Lokal.xcconfig"
[[ "$ZERT" =~ '^([0-9A-F]{40})?$' ]] || fehler "TELRISE_WIN_ZERT ist kein Fingerabdruck (40 Hex-Ziffern)"
[ -z "$(git status --porcelain -- . $MAC)" ] || fehler "erst committen, sonst passt die Build-Nummer nicht zum Stand"
if [ "${UPLOAD:-1}" = 1 ]; then
  git fetch -q origin main
  [ "$(git rev-parse HEAD)" = "$(git rev-parse origin/main)" ] || fehler "HEAD ist nicht origin/main (erst pushen bzw. pull)"
fi
HASH=$(git rev-parse HEAD) NR=$(git rev-list --count HEAD)
OPT=(-o BatchMode=yes -o ConnectTimeout=15 -o LogLevel=ERROR -o ServerAliveInterval=15
     -o ControlMaster=auto -o ControlPath=/tmp/telrise-win-%C -o ControlPersist=60)
rm -rf $O; mkdir -p $O
echo "=== Mac: bauen und beglaubigen"
(cd $MAC && FAX=1 WEITERGABE=1 UPLOAD=0 ./bauen.command) > $O/mac.log 2>&1 &
MACPID=$!
for i in {1..9}; do ssh $OPT "$WIN" exit 2>/dev/null && break; [ $i -lt 9 ] || fehler "keine Verbindung zu $WIN"; sleep 5; done
echo "=== $WIN: bauen und signieren (Build $NR)"
W=telrise-fax-bau        # eigener Ordner dort, das Repo auf dem Rechner bleibt unberührt
ssh $OPT "$WIN" "if not exist $W\\fax mkdir $W\\fax"
scp -q $OPT *.cs build.ps1 app.manifest fax.ico "$WIN:$W/fax/"; scp -q $OPT ../signieren.ps1 "$WIN:$W/"
ssh $OPT "$WIN" "powershell -NoProfile -ExecutionPolicy Bypass -File $W\\fax\\build.ps1 -Build $NR ${ZERT:+-Zert $ZERT}" || fehler "Windows: Bau gescheitert"
scp -q $OPT "$WIN:$W/build/fax/Telrise-Fax.msi" $O/Telrise-Fax-Windows-$NR.msi
scp -q $OPT "$WIN:$W/build/fax/Telrise-Softphone-Signatur.cer" $O/
wait $MACPID || { tail -20 $O/mac.log; fehler "Mac: Bau gescheitert"; }
grep -q '^Beglaubigt' $O/mac.log || { tail -20 $O/mac.log; fehler "Mac: nicht beglaubigt"; }
cp $MAC/build/Telrise-Fax.dmg $O/Telrise-Fax-Mac-$NR.dmg
if [ "${UPLOAD:-1}" = 1 ]; then
  { cat NEUES.md; echo; echo "---"; echo; cat NEUES.en.md; } | sed "s/@BUILD@/$NR/g; s/@COMMIT@/${HASH[1,7]}/g" > $O/text.md
  gh release create "fax-$NR" $O/Telrise-Fax-Windows-$NR.msi $O/Telrise-Fax-Mac-$NR.dmg $O/Telrise-Softphone-Signatur.cer --target "$HASH" --prerelease \
    --notes-file $O/text.md --title "Telrise Fax (Drucker für Mac und Windows) – Build $NR (Vorabversion)" || fehler "GitHub: Vorabversion fax-$NR nicht angelegt"
fi
APPS=$(wert TELRISE_APPS_URL)
if [ "${UPLOAD:-1}" = 1 ] && [ -n "$APPS" ]; then
  # ohne Build-Nummer im Namen, damit die nächste Fassung diese ersetzt
  cp $O/Telrise-Fax-Windows-$NR.msi $O/Telrise-Fax.msi; cp $O/Telrise-Fax-Mac-$NR.dmg $O/Telrise-Fax.dmg
  for f in Telrise-Fax.msi Telrise-Fax.dmg; do
    curl -sSf -o /dev/null -F "file=@$O/$f" "$APPS/upload"
    curl -sSf "$APPS/download/$f" | cmp - "$O/$f" || fehler "Upload nicht angekommen: $f"
    echo "hochgeladen: $APPS/download/$f"
  done
fi
echo "=== fertig: softphone/windows/build/fax (Build $NR)"
