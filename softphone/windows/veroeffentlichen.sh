#!/bin/zsh
# veroeffentlichen.sh – baut Telrise.exe (build-docker.sh), signiert sie auf dem Windows-Rechner und lädt
# Telrise-Windows.zip nach TELRISE_APPS_URL (UPLOAD=0: nur bauen und signieren).
#   Lokal.xcconfig: TELRISE_WIN_SSH = benutzer@rechner     OpenSSH-Server, Anmeldung mit Schlüssel
#                   TELRISE_WIN_ZERT = <Fingerabdruck>     leer: das einzige gültige Code-Signing-Zertifikat
# Der private Schlüssel bleibt auf dem Windows-Rechner. Ohne gültige Signatur wird nichts hochgeladen.
set -e -o pipefail
cd "${0:A:h}/.."
wert() { sed -n "s/^$1 *= *//p" Lokal.xcconfig 2>/dev/null | tail -1; }
fehler() { echo "FEHLER: $*"; exit 1; }
WIN=$(wert TELRISE_WIN_SSH) ZERT=$(wert TELRISE_WIN_ZERT | tr -d ' ' | tr a-f A-F) APPS=$(wert TELRISE_APPS_URL)
[ -n "$WIN" ] || fehler "TELRISE_WIN_SSH fehlt in Lokal.xcconfig (benutzer@rechner)"
[[ "$ZERT" =~ '^([0-9A-F]{40})?$' ]] || fehler "TELRISE_WIN_ZERT ist kein Fingerabdruck (40 Hex-Ziffern)"
[ -z "$(git status --porcelain -- .)" ] || fehler "erst committen, sonst passt die Build-Nummer nicht zum Stand"
SSH=(-o BatchMode=yes -o ConnectTimeout=10)
ssh $SSH "$WIN" exit || fehler "keine Anmeldung mit Schlüssel an $WIN"

sh windows/build-docker.sh
O=windows/build/mingw NR=$(git rev-list --count HEAD)
scp -q $SSH $O/Telrise.exe "$WIN:telrise-signieren.exe"
PS=$(cat <<P
\$ErrorActionPreference = 'Stop'; \$ProgressPreference = 'SilentlyContinue'
\$f = Join-Path \$HOME 'telrise-signieren.exe'
\$z = @(Get-ChildItem Cert:\CurrentUser\My, Cert:\LocalMachine\My -CodeSigningCert | Where-Object { \$_.HasPrivateKey -and \$_.NotAfter -gt (Get-Date) -and ('$ZERT' -eq '' -or \$_.Thumbprint -eq '$ZERT') } | Sort-Object Thumbprint -Unique)
if (\$z.Count -ne 1) { "Zertifikate gefunden: \$(\$z.Count)"; \$z | ForEach-Object { "  \$(\$_.Thumbprint) \$(\$_.Subject) bis \$(\$_.NotAfter)" }; exit 1 }
\$s = Set-AuthenticodeSignature -FilePath \$f -Certificate \$z[0] -HashAlgorithm SHA256 -IncludeChain All -TimestampServer http://timestamp.digicert.com
"Signatur: \$(\$s.Status) – \$(\$z[0].Subject), Zeitstempel: \$([bool]\$s.TimeStamperCertificate)"
if (-not \$s.SignerCertificate -or -not \$s.TimeStamperCertificate -or \$s.Status -in 'NotSigned', 'HashMismatch') { \$s.StatusMessage; exit 1 }
P
)
ssh $SSH "$WIN" powershell -NoProfile -NonInteractive -EncodedCommand "$(print -rn -- "$PS" | iconv -t UTF-16LE | base64 | tr -d '\n')" \
  || fehler "Signieren gescheitert. Liegt der Schlüssel im Benutzerspeicher, gibt Windows ihn über SSH oft nicht frei: Zertifikat samt Schlüssel nach „Lokaler Computer\\Eigene Zertifikate“ übernehmen."
scp -q $SSH "$WIN:telrise-signieren.exe" $O/Telrise.exe
ssh $SSH "$WIN" powershell -NoProfile -Command "Remove-Item telrise-signieren.exe" || true
rm -f $O/Telrise-Windows.zip
(cd $O && zip -q Telrise-Windows.zip Telrise.exe cacert.pem)
if [ "${UPLOAD:-1}" = 1 ] && [ -n "$APPS" ]; then
  curl -sSf -o /dev/null -F "file=@$O/Telrise-Windows.zip" "$APPS/upload"
  # der Server leitet auch bei Fehlern um, deshalb zurückladen und vergleichen
  curl -sSf "$APPS/download/Telrise-Windows.zip" | cmp - $O/Telrise-Windows.zip || fehler "Upload nicht angekommen"
  echo "hochgeladen: $APPS/download/Telrise-Windows.zip"
fi
echo "=== fertig: $O/Telrise-Windows.zip (Build $NR)"
