# rechner.zsh – Zugang zum Windows-Rechner für veroeffentlichen.sh, fax/ und outlook/veroeffentlichen.sh (mit source einbinden, vorher wert() und fehler())
#   Lokal.xcconfig: TELRISE_WIN_SSH     = konto@rechner      OpenSSH-Server, Anmeldung mit Schlüssel
#                   TELRISE_WIN_SITZUNG = domäne\benutzer    nur wenn Repo und Zertifikat einem anderen Konto gehören: Befehle laufen dann in
#                                                            dessen angemeldeter Sitzung (gesperrt genügt), konto braucht Administratorrechte
#                   TELRISE_WIN_ZERT    = <Fingerabdruck>    leer: das einzige gültige Code-Signing-Zertifikat;
#                                                            nach jeder Erneuerung des Zertifikats den neuen eintragen
#                   TELRISE_WIN_MAC     = <MAC-Adresse>      nur wenn der Rechner per Wake-on-LAN geweckt werden soll
# Ist niemand angemeldet (oder OHNE_SITZUNG=1), läuft alles unter dem SSH-Konto im Ordner des Besitzers. Zum Signieren muss das
# Zertifikat dann im Speicher des Rechners liegen (LocalMachine\My, siehe README); installiert wird ohne Sitzung nicht.
# Windows lehnt bei Domänenkonten die Anmeldung mit Schlüssel seit Updates von Januar 2026 ab, wenn der Domänencontroller Samba ist
# (LsaLogonUser 0xC00000BB, PowerShell/Win32-OpenSSH#2422). Deshalb: SSH mit einem lokalen Konto, Arbeit in der Sitzung des Domänenkontos.
WIN=$(wert TELRISE_WIN_SSH) SITZUNG=$(wert TELRISE_WIN_SITZUNG) ZERT=$(wert TELRISE_WIN_ZERT | tr -d ' ' | tr a-f A-F)
WINMAC=$(wert TELRISE_WIN_MAC | tr -d ' :-' | tr a-f A-F)
[[ "$WINMAC" =~ '^([0-9A-F]{12})?$' ]] || fehler "TELRISE_WIN_MAC ist keine MAC-Adresse"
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
  if [ -n "$ALSADMIN" ]; then   # Repo gehört einem anderen Konto, git nähme es sonst nicht an
    ps_roh "\$env:GIT_CONFIG_COUNT='1'; \$env:GIT_CONFIG_KEY_0='safe.directory'; \$env:GIT_CONFIG_VALUE_0='*'
Set-Location (Join-Path '$HEIM' '${2:-.}')"$'\n'"$1"; return
  fi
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

signieren_pruefen() {   # vor dem Bau: signieren_pruefen <Pfad von signieren.ps1> [Ordner ab dem Benutzerordner]
  echo "=== $WIN: Signieren möglich?"
  ps1 "powershell -NoProfile -ExecutionPolicy Bypass -File $1 -Pruefen ${ZERT:+-Zert $ZERT}; exit \$LASTEXITCODE" "${2:-.}" || fehler "Signieren geht auf $WIN gerade nicht"
}

cer_holen() {   # cer_holen <Ordner auf dem Rechner> <Ziel>: setzt CER auf den Dateinamen; leer = Zertifikat einer öffentlichen Stelle, nichts zu importieren
  local da
  CER=Telrise-Softphone-Signatur.cer
  da=$(ps_roh "Test-Path -LiteralPath '$1/$CER'" | tr -d '\r' | head -1)
  case "$da" in
    True) scp -q $OPT "$WIN:$1/$CER" "$2/" ;;
    False) CER= ;;
    *) fehler "$WIN: nicht zu erkennen, ob es $CER gibt" ;;
  esac
}

text_pruefen() {   # ohne .cer darf kein Text mehr „selbstsigniert“ nennen
  [ -n "$CER" ] || ! grep -liE 'selbstsigniert|self-signed|Signatur\.cer' "$@" || fehler "Text nennt noch das selbstsignierte Zertifikat, erst anpassen"
}

name_suchen() {   # <rechner>.local (mDNS) gilt nur im eigenen Netz: sonst der Name ohne .local, geprüft wird weiter derselbe Hostschlüssel
  local h=${WIN#*@}
  [[ "$h" == *.local ]] || return 0
  python3 -c 'import socket,sys; socket.getaddrinfo(sys.argv[1],22)' "$h" 2>/dev/null && return 0
  python3 -c 'import socket,sys; socket.getaddrinfo(sys.argv[1],22)' "${h%.local}" 2>/dev/null || return 0
  OPT+=(-o HostName=${h%.local} -o HostKeyAlias=$h)
}

wecken() {   # Wake-on-LAN, wenn SSH nicht antwortet: ins eigene Netz, an die Broadcast-Adresse (/24) des Rechners und an ihn selbst.
  # In ein anderes Netz leiten Router den Broadcast meist nicht weiter; das Paket an ihn selbst kommt nur an, solange der Router seine MAC kennt.
  [ -n "$WINMAC" ] || return 0
  python3 - "$WINMAC" "${WIN#*@}" <<'PY' || fehler "$WIN antwortet auch nach dem Aufwecken nicht"
import socket, sys, time
mac, name = bytes.fromhex(sys.argv[1]), sys.argv[2]
def adresse():
    for n in (name, name.removesuffix(".local")):
        try:
            return socket.gethostbyname(n)
        except OSError:
            pass
def wach():
    ip = adresse()
    try:
        socket.create_connection((ip, 22), 3).close()
        return True
    except (OSError, TypeError):
        return False
if wach():
    sys.exit()
print(f"=== {name} schläft, wird geweckt", flush=True)
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
ende = time.time() + 120
while time.time() < ende:
    ip = adresse()
    for ziel in ["255.255.255.255"] + ([ip.rsplit(".", 1)[0] + ".255", ip] if ip else []):
        try:
            s.sendto(b"\xff" * 6 + mac * 16, (ziel, 9))
        except OSError:
            pass
    time.sleep(3)
    if wach():
        sys.exit()
sys.exit(1)
PY
}

verbinden() {   # setzt HEIM (Benutzerordner auf dem Rechner)
  wecken
  name_suchen
  # Nach einer Pause antwortet der Rechner manchmal erst nach einigen Versuchen
  local i
  for i in {1..9}; do ssh $OPT "$WIN" exit 2>/dev/null && break; [ $i -lt 9 ] || fehler "keine Verbindung zu $WIN"; sleep 5; done
  HEIM=$(ps_roh "if (-not '$SITZUNG') { \$HOME; exit }
\$s=([Security.Principal.NTAccount]'$SITZUNG').Translate([Security.Principal.SecurityIdentifier]).Value
(Get-ItemProperty \"HKLM:\\SOFTWARE\\Microsoft\\Windows NT\\CurrentVersion\\ProfileList\\\$s\").ProfileImagePath" | tr -d '\r' | head -1)
  [[ "$HEIM" == [A-Z]:\\* ]] || fehler "Benutzerordner auf $WIN nicht gefunden"
  ALSADMIN=
  if [ -n "$SITZUNG" ]; then
    local da
    da=$(ps_roh "[bool](Get-Process explorer -IncludeUserName -ErrorAction SilentlyContinue | Where-Object UserName -eq '$SITZUNG')" | tr -d '\r' | head -1)
    if [ "$da" != True ] || [ -n "$OHNE_SITZUNG" ]; then ALSADMIN=1; print -r -- "=== $WIN: ohne Sitzung von $SITZUNG, weiter unter ${WIN%%@*}"; fi
  fi
  HEIMP=${HEIM//\\//}      # für scp
}
