#!/bin/zsh
# veroeffentlichen.sh – baut und signiert das Outlook-Add-in auf dem Windows-Rechner (build.ps1) und legt von hier aus auf GitHub die
# Vorabversion outlook-<Build> an; der Windows-Rechner braucht dafür keine Anmeldung bei GitHub.
# Text: NEUES.md und NEUES.en.md, vorher anpassen. UPLOAD=0: nur bauen. Einstellungen wie ../veroeffentlichen.sh (Lokal.xcconfig).
set -e -o pipefail
cd "${0:A:h}"
wert() { sed -n "s/^$1 *= *//p" ../../Lokal.xcconfig 2>/dev/null | tail -1; }
fehler() { echo "FEHLER: $*"; exit 1; }
REPO=$(wert TELRISE_WIN_REPO)
source ../rechner.zsh
[ -n "$REPO" ] || fehler "TELRISE_WIN_REPO fehlt in Lokal.xcconfig"
case "$REPO" in *[\'\"]*) fehler "TELRISE_WIN_REPO darf keine Anführungszeichen enthalten";; esac
[ -z "$(git status --porcelain -- ..)" ] || fehler "erst committen, sonst passt die Build-Nummer nicht zum Stand"
git fetch -q origin main
[ "$(git rev-parse HEAD)" = "$(git rev-parse origin/main)" ] || fehler "HEAD ist nicht origin/main (erst pushen bzw. pull)"
HASH=$(git rev-parse HEAD) NR=$(git rev-list --count HEAD) O=../build/outlook
verbinden
echo "=== $WIN: Stand holen"
ps1 "\$g='C:\\Program Files\\Git\\cmd\\git.exe'
if (& \$g status --porcelain -- softphone) { 'uncommittete Änderungen unter softphone'; exit 1 }
& \$g pull -q --ff-only origin main; if (\$LASTEXITCODE) { exit 1 }
if ((& \$g rev-parse HEAD) -ne '$HASH') { 'Stand ist nicht $HASH'; exit 1 }" "$REPO" || fehler "Repo auf $WIN lässt sich nicht aktualisieren"
signieren_pruefen softphone\\windows\\signieren.ps1 "$REPO"
echo "=== $WIN: bauen und signieren (Build $NR)"
ps1 "powershell -NoProfile -ExecutionPolicy Bypass -File softphone\\windows\\outlook\\build.ps1 ${ZERT:+-Zert $ZERT}; exit \$LASTEXITCODE" "$REPO" || fehler "Bau gescheitert"
mkdir -p $O
R="$HEIMP/${REPO//\\//}/softphone/windows/build/outlook"
scp -q $OPT "$WIN:$R/Telrise-Outlook.msi" $O/Telrise-Outlook-$NR.msi
cer_holen "$R" $O
[ "${UPLOAD:-1}" != 1 ] || text_pruefen NEUES.md NEUES.en.md
if [ "${UPLOAD:-1}" = 1 ]; then
  { cat NEUES.md; echo; echo "---"; echo; cat NEUES.en.md; } | sed "s/@BUILD@/$NR/g; s/@COMMIT@/${HASH[1,7]}/g" > $O/text.md
  gh release create "outlook-$NR" $O/Telrise-Outlook-$NR.msi ${CER:+$O/$CER} --target "$HASH" --prerelease \
    --notes-file $O/text.md --title "Telrise-Konferenz für Outlook – Build $NR (Vorabversion)" || fehler "GitHub: Vorabversion outlook-$NR nicht angelegt"
fi
echo "=== fertig: softphone/windows/build/outlook/Telrise-Outlook-$NR.msi"
