<#
  installieren.ps1 – installiert ein signiertes Telrise-Windows.msi beim angemeldeten Benutzer, ohne Fenster (von veroeffentlichen.sh aufgerufen).

    powershell -ExecutionPolicy Bypass -File installieren.ps1 -Msi <Datei> -Build <Nummer> [-Zert <Fingerabdruck>]

  Muss in der Sitzung des Benutzers laufen: Das MSI installiert je Benutzer und startet die App danach neu.
  Während eines Gesprächs installiert es nicht (Fensterklassen wie in updater\AppDropUpdater.ps1).
#>
param([Parameter(Mandatory)][string]$Msi, [Parameter(Mandatory)][string]$Build, [string]$Zert)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
trap { Write-Host "FEHLER: $_"; exit 1 }
$Msi = (Resolve-Path $Msi).Path
$exe = Join-Path $env:LOCALAPPDATA 'Programs\Telrise Softphone\Telrise.exe'

$sig = Get-AuthenticodeSignature -LiteralPath $Msi
if ($sig.Status -ne 'Valid' -or ($Zert -and $sig.SignerCertificate.Thumbprint -ne $Zert)) { throw "Signatur: $($sig.Status), $($sig.SignerCertificate.Thumbprint)" }

Add-Type -Namespace Telrise -Name Fenster -MemberDefinition @"
[DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern IntPtr FindWindowW(string klasse, IntPtr titel);
[DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr fenster);
"@
foreach ($k in 'TelriseToast', 'TelriseVideo') {
  $f = [Telrise.Fenster]::FindWindowW($k, [IntPtr]::Zero)
  if ($f -ne [IntPtr]::Zero -and [Telrise.Fenster]::IsWindowVisible($f)) { throw 'Gespräch läuft, nicht installiert' }
}

# ADDLOCAL: Nach einem Umzug des Profils in eine Domäne gilt die alte Fassung nur als angekündigt, ohne ihn kämen dann keine Dateien (Fehler 2753)
$prot = Join-Path $env:TEMP 'telrise-msi.log'
$p = Start-Process msiexec.exe -ArgumentList "/i `"$Msi`" ADDLOCAL=ALL /qn /norestart /l*v `"$prot`"" -PassThru
$null = $p.Handle   # sonst fehlt danach der ExitCode
# nicht -Wait: das wartete auch auf die vom MSI gestartete App
if (-not $p.WaitForExit(300000)) { throw "msiexec nach 5 min nicht fertig, siehe $prot" }
$da = Get-ItemProperty HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*, HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall\* -ErrorAction SilentlyContinue |
  Where-Object DisplayName -eq 'Telrise Softphone' | ForEach-Object { $_.DisplayVersion }
if ($p.ExitCode -notin 0, 3010 -or -not ($da -match "\.$Build$")) { throw "msiexec $($p.ExitCode), installiert ist '$da', siehe $prot" }
for ($i = 0; $i -lt 20 -and -not (Get-Process Telrise -ErrorAction SilentlyContinue); $i++) { Start-Sleep -Milliseconds 500 }
$s2 = Get-AuthenticodeSignature -LiteralPath $exe
if ($s2.SignerCertificate.Thumbprint -ne $sig.SignerCertificate.Thumbprint) { throw "$exe ist nicht die neue Fassung" }
$l = Get-Process Telrise -ErrorAction SilentlyContinue | Where-Object Path -eq $exe
Write-Host "installiert: Telrise Softphone Build $Build, App $(if ($l) { 'läuft' } else { 'läuft nicht' })"
