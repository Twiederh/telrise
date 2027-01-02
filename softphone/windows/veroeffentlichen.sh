#!/bin/zsh
# veroeffentlichen.sh – baut Telrise.exe auf dem Windows-Rechner (build.ps1, MSVC), signiert sie dort (signieren.ps1) und
# lädt sie von hier hoch: als Telrise-Windows.zip nach TELRISE_APPS_URL und als Vorabversion windows-<Build> auf GitHub
# (Text: NEUES.md und NEUES.en.md, vorher anpassen). UPLOAD=0: nur bauen und signieren.
# Danach installiert es das MSI auch auf dem Windows-Rechner beim angemeldeten Benutzer (installieren.ps1; INSTALL=0: nicht).
#   Lokal.xcconfig: Zugang siehe rechner.zsh
#                   TELRISE_WIN_REPO = Projekte\telrise      Kopie des Repos, ab dem Benutzerordner
# Der private Schlüssel bleibt auf dem Windows-Rechner (bei Certum: SimplySign Desktop dort angemeldet, siehe signieren.ps1). Ohne gültige Signatur wird nichts hochgeladen.
set -e -o pipefail
cd "${0:A:h}/.."
wert() { sed -n "s/^$1 *= *//p" Lokal.xcconfig 2>/dev/null | tail -1; }
fehler() { echo "FEHLER: $*"; exit 1; }
REPO=$(wert TELRISE_WIN_REPO) APPS=$(wert TELRISE_APPS_URL)
source windows/rechner.zsh
[ -n "$REPO" ] || fehler "TELRISE_WIN_REPO fehlt in Lokal.xcconfig"
case "$REPO" in *[\'\"]*) fehler "TELRISE_WIN_REPO darf keine Anführungszeichen enthalten";; esac
[ -z "$(git status --porcelain -- .)" ] || fehler "erst committen, sonst passt die Build-Nummer nicht zum Stand"
git fetch -q origin main
[ "$(git rev-parse HEAD)" = "$(git rev-parse origin/main)" ] || fehler "HEAD ist nicht origin/main (erst pushen bzw. pull)"
HASH=$(git rev-parse HEAD) NR=$(git rev-list --count HEAD) O=windows/build/signiert
verbinden
echo "=== $WIN: Stand holen"
ps1 "\$g='C:\\Program Files\\Git\\cmd\\git.exe'
if (& \$g status --porcelain -- softphone) { 'uncommittete Änderungen unter softphone'; exit 1 }
& \$g pull -q --ff-only origin main; if (\$LASTEXITCODE) { exit 1 }
if ((& \$g rev-parse HEAD) -ne '$HASH') { 'Stand ist nicht $HASH'; exit 1 }" "$REPO" || fehler "Repo auf $WIN lässt sich nicht aktualisieren"
signieren_pruefen softphone\\windows\\signieren.ps1 "$REPO"
echo "=== $WIN: bauen (Build $NR)"
ps1 "powershell -NoProfile -ExecutionPolicy Bypass -File softphone\\windows\\build.ps1; exit \$LASTEXITCODE" "$REPO" || fehler "Bau gescheitert"
echo "=== $WIN: signieren"
ps1 "powershell -NoProfile -ExecutionPolicy Bypass -File softphone\\windows\\signieren.ps1 -Exe softphone\\windows\\build\\app\\Telrise.exe ${ZERT:+-Zert $ZERT}; exit \$LASTEXITCODE" "$REPO" || fehler "Signieren gescheitert"
mkdir -p $O; rm -f $O/*(N)
R="$HEIMP/${REPO//\\//}/softphone/windows/build/app"
scp -q $OPT "$WIN:$R/Telrise.exe" "$WIN:$R/cacert.pem" $O/
cer_holen "$R" $O
[ "${UPLOAD:-1}" != 1 ] || text_pruefen windows/NEUES.md windows/NEUES.en.md
(cd $O && zip -q Telrise-Windows.zip Telrise.exe cacert.pem $CER)
if [ -n "$CER" ]; then ART=selbst; else ART=stelle; fi
text() { sed -e "/^@SIGNATUR@\$/{r windows/signatur/$2" -e "d;}" -e "s/@BUILD@/$NR/g; s/@COMMIT@/${HASH[1,7]}/g" "$1"; }
echo "=== MSI bauen und signieren"
sh windows/build-msi.sh $O "$NR" || fehler "MSI nicht gebaut"
scp -q $OPT $O/Telrise-Windows.msi "$WIN:$R/"
ps1 "powershell -NoProfile -ExecutionPolicy Bypass -File softphone\\windows\\signieren.ps1 -Exe softphone\\windows\\build\\app\\Telrise-Windows.msi ${ZERT:+-Zert $ZERT}; exit \$LASTEXITCODE" "$REPO" || fehler "MSI nicht signiert"
scp -q $OPT "$WIN:$R/Telrise-Windows.msi" $O/
if [ "${UPLOAD:-1}" = 1 ] && [ -n "$APPS" ]; then
  for f in Telrise-Windows.zip Telrise-Windows.msi; do
    curl -sSf -o /dev/null -F "file=@$O/$f" "$APPS/upload"
    # der Server leitet auch bei Fehlern um, deshalb zurückladen und vergleichen
    curl -sSf "$APPS/download/$f" | cmp - "$O/$f" || fehler "Upload nicht angekommen: $f"
    echo "hochgeladen: $APPS/download/$f"
  done
fi
if [ "${UPLOAD:-1}" = 1 ]; then
  for e in zip msi; do cp $O/Telrise-Windows.$e $O/Telrise-Windows-$NR.$e; done
  { text windows/VERSION-TEXT.md $ART.md; echo; cat windows/NEUES.md
    echo; echo "---"; echo
    text windows/VERSION-TEXT.en.md $ART.en.md; echo; cat windows/NEUES.en.md; } > $O/text.md
  gh release create "windows-$NR" $O/Telrise-Windows-$NR.{zip,msi} --target "$HASH" --prerelease --notes-file $O/text.md \
    --title "Telrise Softphone für Windows – Build $NR (Vorabversion)" || fehler "GitHub: Vorabversion windows-$NR nicht angelegt"
fi
if [ "${UPLOAD:-1}" = 1 ] && [ "${INSTALL:-1}" = 1 ]; then
  echo "=== $WIN: installieren"
  if [ -n "$ALSADMIN" ]; then echo "ACHTUNG: auf $WIN nicht installiert (niemand angemeldet)"; echo "=== fertig: Build $NR"; exit 0; fi
  # veröffentlicht ist schon alles, deshalb hier nur ein Hinweis
  ps1 "powershell -NoProfile -ExecutionPolicy Bypass -File softphone\\windows\\installieren.ps1 -Msi softphone\\windows\\build\\app\\Telrise-Windows.msi -Build $NR ${ZERT:+-Zert $ZERT}; exit \$LASTEXITCODE" "$REPO" \
    || echo "ACHTUNG: auf $WIN nicht installiert"
fi
echo "=== fertig: $O/Telrise-Windows.zip und .msi (Build $NR)"
