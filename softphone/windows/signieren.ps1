<#
  signieren.ps1 – signiert eine Telrise.exe (SHA-256, Zeitstempel) mit einem Zertifikat aus CurrentUser\My.

    powershell -ExecutionPolicy Bypass -File signieren.ps1 -Exe <Datei> [-Zert <Fingerabdruck>]
    ... signieren.ps1 -Pruefen [-Zert <Fingerabdruck>]      nur nachsehen, ob das Signieren geht (vor einem langen Bau)

  Über SSH gibt Windows den privaten Schlüssel nicht frei (er hängt an der Anmeldung). Deshalb läuft das Signieren als
  einmalige Aufgabe in der angemeldeten Sitzung des Benutzers, die danach wieder gelöscht wird. Der Benutzer muss dafür
  am Rechner angemeldet sein (gesperrt genügt).

  Liegt das Zertifikat auch im Speicher des Rechners (LocalMachine\My, nur für Administratoren), signiert das Skript ohne
  angemeldete Sitzung direkt damit.

  Certum (Schlüssel in der Cloud): SimplySign Desktop muss in derselben Sitzung laufen und angemeldet sein (Code aus der
  Handy-App), nur dann steht das Zertifikat mit Schlüssel bereit. Die .cer-Datei gibt es nur bei einem selbstsignierten Zertifikat.
#>
param([string]$Exe, [string]$Zert, [string]$Ergebnis, [switch]$Pruefen)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
if ($Pruefen) {
  $Exe = Join-Path $env:TEMP 'telrise-signieren-probe.ps1'
  Set-Content $Exe '# Probe' -Encoding UTF8
}
if (-not $Exe) { Write-Host 'FEHLER: -Exe oder -Pruefen fehlt'; exit 1 }
$Exe = (Resolve-Path $Exe).Path

if ($Ergebnis) {   # in der angemeldeten Sitzung
  try {
    $c = Get-Item "Cert:\CurrentUser\My\$Zert"
    $s = Set-AuthenticodeSignature -FilePath $Exe -Certificate $c -HashAlgorithm SHA256 -IncludeChain All -TimestampServer 'http://timestamp.digicert.com'
    $text = "$($s.Status) $($s.StatusMessage)"
  } catch { $text = "Fehler: $_" }
  [IO.File]::WriteAllText("$Ergebnis.neu", $text)
  Move-Item -Force "$Ergebnis.neu" $Ergebnis
  exit
}

$r = @(Get-ChildItem Cert:\LocalMachine\My -CodeSigningCert | Where-Object {
  $_.HasPrivateKey -and $_.NotAfter -gt (Get-Date) -and (-not $Zert -or $_.Thumbprint -eq $Zert) })
$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if ($admin -and $r.Count -eq 1) {
  $s = Set-AuthenticodeSignature -FilePath $Exe -Certificate $r[0] -HashAlgorithm SHA256 -IncludeChain All -TimestampServer 'http://timestamp.digicert.com'
  Write-Host "Signatur: $($s.Status), $($s.SignerCertificate.Subject), Zeitstempel: $([bool]$s.TimeStamperCertificate) (Speicher des Rechners)"
  $ok = $s.Status -eq 'Valid' -and $s.TimeStamperCertificate
  if ($Pruefen) { Remove-Item $Exe -ErrorAction SilentlyContinue }
  elseif ($ok) { Remove-Item "$(Split-Path $Exe)\Telrise-Softphone-Signatur.cer" -ErrorAction SilentlyContinue
    if ($r[0].Subject -eq $r[0].Issuer) { Export-Certificate -Cert $r[0] -FilePath "$(Split-Path $Exe)\Telrise-Softphone-Signatur.cer" | Out-Null } }
  exit [int](-not $ok)
}

$z = @(Get-ChildItem Cert:\CurrentUser\My -CodeSigningCert | Where-Object {
  $_.HasPrivateKey -and $_.NotAfter -gt (Get-Date) -and (-not $Zert -or $_.Thumbprint -eq $Zert) })
if ($z.Count -ne 1) {
  Write-Host "FEHLER: $($z.Count) passende Zertifikate in CurrentUser\My"
  $z | ForEach-Object { Write-Host "  $($_.Thumbprint)  $($_.Subject)" }
  if (-not $z) { Write-Host 'Bei einem Zertifikat von Certum: Ist SimplySign Desktop angemeldet? Sonst Fingerabdruck und Ablauf prüfen.' }
  exit 1
}
$name = 'Telrise-Signieren'
$datei = Join-Path $env:TEMP 'telrise-signieren.txt'
Remove-Item $datei -ErrorAction SilentlyContinue
$arg = "-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$PSCommandPath`" -Exe `"$Exe`" -Zert $($z[0].Thumbprint) -Ergebnis `"$datei`""
$ich = [Security.Principal.WindowsIdentity]::GetCurrent().Name
Register-ScheduledTask -TaskName $name -Force `
  -Action (New-ScheduledTaskAction -Execute 'powershell.exe' -Argument $arg) `
  -Principal (New-ScheduledTaskPrincipal -UserId $ich -LogonType Interactive -RunLevel Limited) `
  -Settings (New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 3)) | Out-Null
try {
  Start-ScheduledTask -TaskName $name
  for ($i = 0; $i -lt 300 -and -not (Test-Path $datei); $i++) { Start-Sleep -Milliseconds 500 }
} finally { Unregister-ScheduledTask -TaskName $name -Confirm:$false }
if (-not (Test-Path $datei)) { Write-Host "FEHLER: keine Antwort aus der angemeldeten Sitzung (ist $ich am Rechner angemeldet? Wartet dort ein Fenster, z. B. von SimplySign Desktop?)"; exit 1 }
Write-Host "Signieren: $(Get-Content $datei -Encoding UTF8)"
Remove-Item $datei
$s = Get-AuthenticodeSignature $Exe
Write-Host "Signatur: $($s.Status), $($s.SignerCertificate.Subject), Zeitstempel: $([bool]$s.TimeStamperCertificate)"
if ($s.Status -ne 'Valid' -or $s.SignerCertificate.Thumbprint -ne $z[0].Thumbprint -or -not $s.TimeStamperCertificate) { exit 1 }
if ($Pruefen) { Remove-Item $Exe; exit 0 }
# öffentlicher Teil eines selbstsignierten Zertifikats, zum Importieren auf anderen PCs; einem gekauften vertraut Windows schon
$cer = Join-Path (Split-Path $Exe) 'Telrise-Softphone-Signatur.cer'
Remove-Item $cer -ErrorAction SilentlyContinue
if ($z[0].Subject -eq $z[0].Issuer) { Export-Certificate -Cert $z[0] -FilePath $cer | Out-Null }
