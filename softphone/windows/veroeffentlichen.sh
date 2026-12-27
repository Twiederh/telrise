#!/bin/zsh
# veroeffentlichen.sh – baut Telrise.exe auf dem Windows-Rechner (build.ps1, MSVC), signiert sie dort (signieren.ps1) und
# lädt sie von hier hoch: als Telrise-Windows.zip nach TELRISE_APPS_URL und als Vorabversion windows-<Build> auf GitHub
# (Text: NEUES.md und NEUES.en.md, vorher anpassen). UPLOAD=0: nur bauen und signieren.
#   Lokal.xcconfig: TELRISE_WIN_SSH  = benutzer@rechner     OpenSSH-Server, Anmeldung mit Schlüssel; Domänenkonto: domäne\benutzer@rechner
#                   TELRISE_WIN_REPO = Projekte\telrise      Kopie des Repos, ab dem Benutzerordner
#                   TELRISE_WIN_ZERT = <Fingerabdruck>       leer: das einzige gültige Code-Signing-Zertifikat
# Der private Schlüssel bleibt auf dem Windows-Rechner. Ohne gültige Signatur wird nichts hochgeladen.
set -e -o pipefail
cd "${0:A:h}/.."
wert() { sed -n "s/^$1 *= *//p" Lokal.xcconfig 2>/dev/null | tail -1; }
fehler() { echo "FEHLER: $*"; exit 1; }
WIN=$(wert TELRISE_WIN_SSH) REPO=$(wert TELRISE_WIN_REPO) ZERT=$(wert TELRISE_WIN_ZERT | tr -d ' ' | tr a-f A-F) APPS=$(wert TELRISE_APPS_URL)
[ -n "$WIN" ] && [ -n "$REPO" ] || fehler "TELRISE_WIN_SSH oder TELRISE_WIN_REPO fehlt in Lokal.xcconfig"
[[ "$ZERT" =~ '^([0-9A-F]{40})?$' ]] || fehler "TELRISE_WIN_ZERT ist kein Fingerabdruck (40 Hex-Ziffern)"
case "$REPO" in *[\'\"]*) fehler "TELRISE_WIN_REPO darf keine Anführungszeichen enthalten";; esac
[ -z "$(git status --porcelain -- .)" ] || fehler "erst committen, sonst passt die Build-Nummer nicht zum Stand"
git fetch -q origin main
[ "$(git rev-parse HEAD)" = "$(git rev-parse origin/main)" ] || fehler "HEAD ist nicht origin/main (erst pushen bzw. pull)"
HASH=$(git rev-parse HEAD) NR=$(git rev-list --count HEAD) O=windows/build/signiert
# eine Verbindung für alle Schritte
OPT=(-o BatchMode=yes -o ConnectTimeout=15 -o LogLevel=ERROR -o ServerAliveInterval=15
     -o ControlMaster=auto -o ControlPath=/tmp/telrise-win-%C -o ControlPersist=60)
# Einen Backslash im Benutzernamen (Domänenkonto) nimmt ssh nur aus einer Konfigurationsdatei an
if [[ "$WIN" == *\\*@* ]]; then
  SSHCONF=$(mktemp); trap 'rm -f "$SSHCONF"' EXIT
  print -r -- "User ${WIN%@*}"$'\n'"Include ~/.ssh/config" > "$SSHCONF"
  OPT+=(-F "$SSHCONF"); WIN=${WIN##*@}
fi
ps1() {   # PowerShell auf dem Windows-Rechner, im Ordner des Repos
  local b
  b=$({ print -r -- "\$ProgressPreference='SilentlyContinue'; [Console]::OutputEncoding=[Text.Encoding]::UTF8; Set-Location (Join-Path \$HOME '$REPO')"; print -r -- "$1"; } \
    | iconv -f UTF-8 -t UTF-16LE | base64 | tr -d '\n')
  ssh $OPT "$WIN" powershell -NoProfile -NonInteractive -OutputFormat Text -EncodedCommand "$b"
}
# Nach einer Pause antwortet der Rechner manchmal erst nach einigen Versuchen
for i in {1..9}; do ssh $OPT "$WIN" exit 2>/dev/null && break; [ $i -lt 9 ] || fehler "keine Verbindung zu $WIN"; sleep 5; done
echo "=== $WIN: Stand holen"
ps1 "\$g='C:\\Program Files\\Git\\cmd\\git.exe'
if (& \$g status --porcelain -- softphone) { 'uncommittete Änderungen unter softphone'; exit 1 }
& \$g pull -q --ff-only origin main; if (\$LASTEXITCODE) { exit 1 }
if ((& \$g rev-parse HEAD) -ne '$HASH') { 'Stand ist nicht $HASH'; exit 1 }" || fehler "Repo auf $WIN lässt sich nicht aktualisieren"
echo "=== $WIN: bauen (Build $NR)"
ps1 "powershell -NoProfile -ExecutionPolicy Bypass -File softphone\\windows\\build.ps1; exit \$LASTEXITCODE" || fehler "Bau gescheitert"
echo "=== $WIN: signieren"
ps1 "powershell -NoProfile -ExecutionPolicy Bypass -File softphone\\windows\\signieren.ps1 -Exe softphone\\windows\\build\\app\\Telrise.exe ${ZERT:+-Zert $ZERT}; exit \$LASTEXITCODE" || fehler "Signieren gescheitert"
mkdir -p $O; rm -f $O/*(N)
R="${REPO//\\//}/softphone/windows/build/app"
scp -q $OPT "$WIN:$R/Telrise.exe" "$WIN:$R/cacert.pem" "$WIN:$R/Telrise-Softphone-Signatur.cer" $O/
(cd $O && zip -q Telrise-Windows.zip Telrise.exe cacert.pem Telrise-Softphone-Signatur.cer)
echo "=== MSI bauen und signieren"
sh windows/build-msi.sh $O "$NR" || fehler "MSI nicht gebaut"
scp -q $OPT $O/Telrise-Windows.msi "$WIN:$R/"
ps1 "powershell -NoProfile -ExecutionPolicy Bypass -File softphone\\windows\\signieren.ps1 -Exe softphone\\windows\\build\\app\\Telrise-Windows.msi ${ZERT:+-Zert $ZERT}; exit \$LASTEXITCODE" || fehler "MSI nicht signiert"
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
  { sed "s/@BUILD@/$NR/g; s/@COMMIT@/${HASH[1,7]}/g" windows/VERSION-TEXT.md; echo; cat windows/NEUES.md
    echo; echo "---"; echo
    sed "s/@BUILD@/$NR/g; s/@COMMIT@/${HASH[1,7]}/g" windows/VERSION-TEXT.en.md; echo; cat windows/NEUES.en.md; } > $O/text.md
  gh release create "windows-$NR" $O/Telrise-Windows-$NR.{zip,msi} --target "$HASH" --prerelease --notes-file $O/text.md \
    --title "Telrise Softphone für Windows – Build $NR (Vorabversion)" || fehler "GitHub: Vorabversion windows-$NR nicht angelegt"
fi
echo "=== fertig: $O/Telrise-Windows.zip und .msi (Build $NR)"
