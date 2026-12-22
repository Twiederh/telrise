<#
  signieren.ps1 – signiert eine Telrise.exe (SHA-256, Zeitstempel) mit einem Zertifikat aus CurrentUser\My.

    powershell -ExecutionPolicy Bypass -File signieren.ps1 -Exe <Datei> [-Zert <Fingerabdruck>]

  Über SSH gibt Windows den privaten Schlüssel nicht frei (er hängt an der Anmeldung). Deshalb läuft das Signieren als
  einmalige Aufgabe in der angemeldeten Sitzung des Benutzers, die danach wieder gelöscht wird. Der Benutzer muss dafür
  am Rechner angemeldet sein (gesperrt genügt).
#>
param([Parameter(Mandatory)][string]$Exe, [string]$Zert, [string]$Ergebnis)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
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

$z = @(Get-ChildItem Cert:\CurrentUser\My -CodeSigningCert | Where-Object {
  $_.HasPrivateKey -and $_.NotAfter -gt (Get-Date) -and (-not $Zert -or $_.Thumbprint -eq $Zert) })
if ($z.Count -ne 1) {
  Write-Host "FEHLER: $($z.Count) passende Zertifikate in CurrentUser\My"
  $z | ForEach-Object { Write-Host "  $($_.Thumbprint)  $($_.Subject)" }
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
  for ($i = 0; $i -lt 120 -and -not (Test-Path $datei); $i++) { Start-Sleep -Milliseconds 500 }
} finally { Unregister-ScheduledTask -TaskName $name -Confirm:$false }
if (-not (Test-Path $datei)) { Write-Host "FEHLER: keine Antwort aus der angemeldeten Sitzung (ist $ich am Rechner angemeldet?)"; exit 1 }
Write-Host "Signieren: $(Get-Content $datei -Encoding UTF8)"
Remove-Item $datei
$s = Get-AuthenticodeSignature $Exe
Write-Host "Signatur: $($s.Status), $($s.SignerCertificate.Subject), Zeitstempel: $([bool]$s.TimeStamperCertificate)"
if ($s.Status -ne 'Valid' -or $s.SignerCertificate.Thumbprint -ne $z[0].Thumbprint -or -not $s.TimeStamperCertificate) { exit 1 }
# öffentlicher Teil des Zertifikats, zum Importieren auf anderen PCs
Export-Certificate -Cert $z[0] -FilePath (Join-Path (Split-Path $Exe) 'Telrise-Softphone-Signatur.cer') | Out-Null
