# rechner.zsh – Zugang zum Windows-Rechner für veroeffentlichen.sh, fax/ und outlook/veroeffentlichen.sh (mit source einbinden, vorher wert() und fehler())
#   Lokal.xcconfig: TELRISE_WIN_SSH     = konto@rechner      OpenSSH-Server, Anmeldung mit Schlüssel
#                   TELRISE_WIN_SITZUNG = domäne\benutzer    nur wenn Repo und Zertifikat einem anderen Konto gehören: Befehle laufen dann in
#                                                            dessen angemeldeter Sitzung (gesperrt genügt), konto braucht Administratorrechte
#                   TELRISE_WIN_ZERT    = <Fingerabdruck>    leer: das einzige gültige Code-Signing-Zertifikat
# Windows lehnt bei Domänenkonten die Anmeldung mit Schlüssel seit Updates von Januar 2026 ab, wenn der Domänencontroller Samba ist
# (LsaLogonUser 0xC00000BB, PowerShell/Win32-OpenSSH#2422). Deshalb: SSH mit einem lokalen Konto, Arbeit in der Sitzung des Domänenkontos.
WIN=$(wert TELRISE_WIN_SSH) SITZUNG=$(wert TELRISE_WIN_SITZUNG) ZERT=$(wert TELRISE_WIN_ZERT | tr -d ' ' | tr a-f A-F)
[ -n "$WIN" ] || fehler "TELRISE_WIN_SSH fehlt in Lokal.xcconfig"
[[ "$ZERT" =~ '^([0-9A-F]{40})?$' ]] || fehler "TELRISE_WIN_ZERT ist kein Fingerabdruck (40 Hex-Ziffern)"
case "$WIN$SITZUNG" in *[\'\"]*) fehler "TELRISE_WIN_SSH und TELRISE_WIN_SITZUNG dürfen keine Anführungszeichen enthalten";; esac
# eine Verbindung für alle Schritte
OPT=(-o BatchMode=yes -o ConnectTimeout=15 -o LogLevel=ERROR -o ServerAliveInterval=15
     -o ControlMaster=auto -o ControlPath=/tmp/telrise-win-%C -o ControlPersist=60)

ps_roh() {   # PowerShell unter dem SSH-Konto
  local b
  b=$({ print -r -- "\$ProgressPreference='SilentlyContinue'; [Console]::OutputEncoding=[Text.Encoding]::UTF8"; print -r -- "$1"; } \
    | iconv -f UTF-8 -t UTF-16LE | base64 | tr -d '\n')
  ssh $OPT "$WIN" powershell -NoProfile -NonInteractive -OutputFormat Text -EncodedCommand "$b"
}

ps1() {      # PowerShell als Besitzer des Repos: ps1 <Befehle> [Ordner ab dem Benutzerordner]
  local vor="Set-Location (Join-Path \$HOME '${2:-.}')"
  if [ -z "$SITZUNG" ]; then ps_roh "$vor"$'\n'"$1"; return; fi
  local name="Telrise-Bau-$$-$RANDOM"
  # Eine einmalige Aufgabe in der angemeldeten Sitzung, Ausgabe über eine Datei im Temp-Ordner des Benutzers
  ps_roh "\$n='$name'; \$log='$HEIM\\AppData\\Local\\Temp\\$name.log'
\$c=@'
\$ProgressPreference='SilentlyContinue'; [Console]::OutputEncoding=[Text.Encoding]::UTF8; $vor
& {
$1
} *> LOGDATEI
exit \$LASTEXITCODE
'@.Replace('LOGDATEI', \"'\$log'\")
\$b=[Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes(\$c))
\$ErrorActionPreference='Stop'
Register-ScheduledTask -TaskName \$n -Force -Action (New-ScheduledTaskAction -Execute powershell.exe -Argument \"-NoProfile -NonInteractive -WindowStyle Hidden -EncodedCommand \$b\") \`
  -Principal (New-ScheduledTaskPrincipal -UserId '$SITZUNG' -LogonType Interactive -RunLevel Limited) \`
  -Settings (New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -Priority 5 -ExecutionTimeLimit (New-TimeSpan -Minutes 60)) | Out-Null
try {
  Start-ScheduledTask \$n
  # 267009 = läuft, 267011 = noch nie gelaufen
  for (\$i=0; ; \$i++) { Start-Sleep -Milliseconds 500; \$r=(Get-ScheduledTaskInfo \$n).LastTaskResult
    if (\$r -eq 267011 -and \$i -gt 40) { 'keine Sitzung: Ist $SITZUNG am Rechner angemeldet?'; \$r=1; break }
    if (\$r -notin 267009,267011 -and (Get-ScheduledTask \$n).State -ne 'Running') { break } }
} finally { Unregister-ScheduledTask \$n -Confirm:\$false }
if (Test-Path \$log) { Get-Content \$log; Remove-Item \$log }
exit [int](\$r -ne 0)"
}

verbinden() {   # setzt HEIM (Benutzerordner auf dem Rechner)
  # Nach einer Pause antwortet der Rechner manchmal erst nach einigen Versuchen
  local i
  for i in {1..9}; do ssh $OPT "$WIN" exit 2>/dev/null && break; [ $i -lt 9 ] || fehler "keine Verbindung zu $WIN"; sleep 5; done
  HEIM=$(ps_roh "if (-not '$SITZUNG') { \$HOME; exit }
\$s=([Security.Principal.NTAccount]'$SITZUNG').Translate([Security.Principal.SecurityIdentifier]).Value
(Get-ItemProperty \"HKLM:\\SOFTWARE\\Microsoft\\Windows NT\\CurrentVersion\\ProfileList\\\$s\").ProfileImagePath" | tr -d '\r' | head -1)
  [[ "$HEIM" == [A-Z]:\\* ]] || fehler "Benutzerordner auf $WIN nicht gefunden"
  HEIMP=${HEIM//\\//}      # für scp
}
