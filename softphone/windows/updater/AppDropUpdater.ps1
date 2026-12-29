<#
  AppDropUpdater.ps1 – hält Windows-Apps von einem App-Drop-Server (TELRISE_APPS_URL) aktuell, Gegenstück zum AppDropUpdater am Mac.

    powershell -ExecutionPolicy Bypass -File AppDropUpdater.ps1 -Einrichten -Server https://apps.example.com [-Zert <Fingerabdruck>]
    ... AppDropUpdater.ps1 -Entfernen        Aufgabe und Dateien wieder entfernen
    ... AppDropUpdater.ps1                   einmal nachsehen (so ruft ihn die Aufgabe auf)

  Als MSI: build-msi.ps1.

  Läuft als geplante Aufgabe des angemeldeten Benutzers (stündlich, ohne Fenster), nicht als Windows-Dienst: Die MSIs
  installieren je Benutzer, ein Dienst unter SYSTEM fände die Installation nicht. Braucht keine Administratorrechte.

  Aktualisiert wird jedes MSI auf der Startseite des Servers, dessen Produkt (UpgradeCode) schon installiert ist und dessen
  Version höher ist. Neue Programme installiert er nie. Hochladen kann auf dem Server jeder, der ihn erreicht, deshalb zählt
  nur eine gültige Signatur mit genau dem beim Einrichten gemerkten Zertifikat (ohne -Zert das der installierten Telrise.exe)
  oder von einem Herausgeber aus $Herausgeber (Zertifikat einer öffentlichen Stelle: Es wird jedes Jahr erneuert und hat dann
  einen anderen Fingerabdruck, Name und Aussteller bleiben).
  Während eines Gesprächs in Telrise Softphone wartet er bis zum nächsten Lauf.

  Ordner: %LOCALAPPDATA%\Programs\AppDropUpdater (Skript, einstellung.json, stand.json, updater.log)
#>
param([switch]$Einrichten, [switch]$Entfernen, [string]$Server, [string]$Zert)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$Aufgabe = 'AppDropUpdater'
$Ordner = Join-Path $env:LOCALAPPDATA 'Programs\AppDropUpdater'
$Herausgeber = @()   # build-msi.ps1 trägt sie hier ein

function Write-Log($text) {
  $datei = Join-Path $Ordner 'updater.log'
  if ((Test-Path $datei) -and (Get-Item $datei).Length -gt 500KB) { Move-Item -Force $datei "$datei.alt" }
  $zeile = "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')  $text"
  Add-Content -Path $datei -Value $zeile -Encoding UTF8
  Write-Host $zeile
}

# Name und Aussteller eines Zertifikats, '' bei einem selbstsignierten: Dessen Namen kann jeder wählen, dort zählt nur der Fingerabdruck
function Get-Herausgeber($c) {
  if ($c.Subject -eq $c.Issuer) { return '' }
  $teile = foreach ($n in @($c.SubjectName, 'CN'), @($c.SubjectName, 'O'), @($c.SubjectName, 'C'), @($c.IssuerName, 'O'), @($c.IssuerName, 'C')) {
    $w = @($n[0].Format($true) -split '\r?\n' | Where-Object { $_ -clike "$($n[1])=*" } | ForEach-Object { $_.Substring($n[1].Length + 1).Trim().Trim('"') })
    if ($n[1] -ne 'C' -and -not $w) { return '' }   # ohne Namen oder Aussteller nicht eindeutig
    "$($n[1])=$($w -join '+')"
  }
  return $teile -join ' | '
}

function Test-Signatur($sig, $cfg) {
  if ($sig.Status -ne 'Valid') { return $false }
  if ($sig.SignerCertificate.Thumbprint -eq $cfg.zert) { return $true }
  $h = Get-Herausgeber $sig.SignerCertificate
  return [bool]($h -and (@($Herausgeber) + @($cfg.herausgeber)) -ccontains $h)
}

# --- Windows Installer (COM ohne Typinformation, deshalb InvokeMember) ---
function Invoke-Com($objekt, [string]$name, [string]$art, [object[]]$werte) {
  # PowerShell verpackt Werte (z. B. aus Join-Path) in PSObject, COM lehnt das als Typkonflikt ab
  if ($werte) { for ($n = 0; $n -lt $werte.Count; $n++) { $werte[$n] = $werte[$n].PSObject.BaseObject } }
  return , $objekt.GetType().InvokeMember($name, $art, $null, $objekt, $werte)
}

function Get-MsiInfo($pfad) {
  $msi = New-Object -ComObject WindowsInstaller.Installer
  $db = $null; $info = @{}
  try {
    $db = Invoke-Com $msi 'OpenDatabase' 'InvokeMethod' @($pfad, 0)
    foreach ($p in 'ProductName', 'ProductVersion', 'UpgradeCode') {
      $sicht = Invoke-Com $db 'OpenView' 'InvokeMethod' @("SELECT ``Value`` FROM ``Property`` WHERE ``Property``='$p'")
      Invoke-Com $sicht 'Execute' 'InvokeMethod' $null | Out-Null
      $satz = Invoke-Com $sicht 'Fetch' 'InvokeMethod' $null
      if ($satz) { $info[$p] = [string](Invoke-Com $satz 'StringData' 'GetProperty' @(1)) }
      Invoke-Com $sicht 'Close' 'InvokeMethod' $null | Out-Null
      foreach ($o in $satz, $sicht) { if ($o) { [Runtime.InteropServices.Marshal]::ReleaseComObject($o) | Out-Null } }
    }
  } finally {   # sonst bleibt die Datei offen, und msiexec kommt nicht daran
    foreach ($o in $db, $msi) { if ($o) { [Runtime.InteropServices.Marshal]::ReleaseComObject($o) | Out-Null } }
  }
  return $info
}

# höchste installierte Version zu einem UpgradeCode, $null = nicht installiert
function Get-InstalledVersion($upgradeCode) {
  $msi = New-Object -ComObject WindowsInstaller.Installer
  $beste = $null
  foreach ($code in (Invoke-Com $msi 'RelatedProducts' 'GetProperty' @($upgradeCode))) {
    $v = [version](Invoke-Com $msi 'ProductInfo' 'GetProperty' @($code, 'VersionString'))
    if (-not $beste -or $v -gt $beste) { $beste = $v }
  }
  return $beste
}

# Telrise Softphone zeigt vom Klingeln bis zum Auflegen das Anruf- oder das Videofenster
function Test-Gespraech {
  if (-not (Get-Process -Name Telrise -ErrorAction SilentlyContinue)) { return $false }
  if (-not ('AppDrop.Fenster' -as [type])) {
    Add-Type -Namespace AppDrop -Name Fenster -MemberDefinition @"
[DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern IntPtr FindWindowW(string klasse, IntPtr titel);
[DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr fenster);
"@
  }
  foreach ($k in 'TelriseToast', 'TelriseVideo') {
    $f = [AppDrop.Fenster]::FindWindowW($k, [IntPtr]::Zero)
    if ($f -ne [IntPtr]::Zero -and [AppDrop.Fenster]::IsWindowVisible($f)) { return $true }
  }
  return $false
}

function Update-App($name, $cfg, $stand) {
  $url = "$($cfg.server)/download/$([Uri]::EscapeDataString($name))"
  $kopf = Invoke-WebRequest -UseBasicParsing -Method Head -Uri $url -TimeoutSec 30
  $kennung = "$($kopf.Headers['ETag'])|$($kopf.Headers['Last-Modified'])|$($kopf.Headers['Content-Length'])"
  # unveränderte Datei nicht jede Stunde neu laden
  $alt = $stand[$name]
  if ($alt -and $alt.kennung -eq $kennung) {
    $da = Get-InstalledVersion $alt.upgradeCode
    if (-not $da -or $da -ge [version]$alt.version) { return }
  }
  $temp = Join-Path ([IO.Path]::GetTempPath()) "AppDropUpdater-$([guid]::NewGuid())"
  New-Item -ItemType Directory $temp | Out-Null
  try {
    $msi = Join-Path $temp 'paket.msi'
    Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile $msi -TimeoutSec 300
    # vor allem anderen: Signatur
    $sig = Get-AuthenticodeSignature -LiteralPath $msi
    if (-not (Test-Signatur $sig $cfg)) {
      Write-Log "${name}: abgelehnt, Signatur $($sig.Status), Zertifikat $($sig.SignerCertificate.Thumbprint) $($sig.SignerCertificate.Subject)"; return
    }
    $info = Get-MsiInfo $msi
    $neu = [version]$info.ProductVersion
    $stand[$name] = @{ kennung = $kennung; upgradeCode = $info.UpgradeCode; version = "$neu" }
    $da = Get-InstalledVersion $info.UpgradeCode
    if (-not $da -or $da -ge $neu) { return }
    if (Test-Gespraech) { Write-Log "$($info.ProductName) ${neu}: Gespräch läuft, nächster Versuch beim nächsten Lauf"; return }

    Write-Log "$($info.ProductName): $da -> $neu wird installiert"
    $prot = Join-Path $Ordner 'msi.log'
    $p = Start-Process msiexec.exe -ArgumentList "/i `"$msi`" /qn /norestart /l*v `"$prot`"" -PassThru
    $null = $p.Handle   # sonst fehlt danach der ExitCode
    # nicht -Wait: das wartete auch auf die vom MSI gestartete App
    if (-not $p.WaitForExit(600000)) { Write-Log "$($info.ProductName): msiexec nach 10 min nicht fertig"; return }
    $da = Get-InstalledVersion $info.UpgradeCode
    if ($p.ExitCode -in 0, 3010 -and $da -eq $neu) { Write-Log "$($info.ProductName): $neu installiert" }
    else { Write-Log "$($info.ProductName): gescheitert (msiexec $($p.ExitCode), installiert ist $da), siehe $prot" }
  } finally { Remove-Item -Recurse -Force $temp -ErrorAction SilentlyContinue }
}

function Invoke-Lauf {
  [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
  $cfg = Get-Content -Raw -Encoding UTF8 (Join-Path $Ordner 'einstellung.json') | ConvertFrom-Json
  $standDatei = Join-Path $Ordner 'stand.json'
  $stand = @{}
  if (Test-Path $standDatei) {
    try { (Get-Content -Raw -Encoding UTF8 $standDatei | ConvertFrom-Json).PSObject.Properties | ForEach-Object { $stand[$_.Name] = $_.Value } }
    catch { $stand = @{} }
  }
  try { $seite = (Invoke-WebRequest -UseBasicParsing -Uri "$($cfg.server)/" -TimeoutSec 30).Content }
  catch { Write-Log "Server nicht erreichbar: $($_.Exception.Message)"; return }
  $namen = [regex]::Matches($seite, 'href="/download/([^"/?#]+\.msi)"') |
    ForEach-Object { [Uri]::UnescapeDataString([Net.WebUtility]::HtmlDecode($_.Groups[1].Value)) } | Sort-Object -Unique
  foreach ($n in $namen) {
    try { Update-App $n $cfg $stand } catch { Write-Log "${n}: $($_.Exception.Message)" }
  }
  $stand | ConvertTo-Json | Set-Content -Path $standDatei -Encoding UTF8
}

function Install-Updater {
  $s = $Server.TrimEnd('/')
  if ($s -notmatch '^https://[^/\s]+$') { throw 'Bitte -Server https://… angeben (nur HTTPS, ohne Pfad)' }
  $z = ($Zert -replace '\s', '').ToUpper()
  $h = ''
  if (-not $z) {
    $exe = Join-Path $env:LOCALAPPDATA 'Programs\Telrise Softphone\Telrise.exe'
    if (-not (Test-Path $exe)) { throw 'Telrise Softphone ist nicht installiert, bitte -Zert <Fingerabdruck> angeben' }
    $sig = Get-AuthenticodeSignature $exe
    if ($sig.Status -ne 'Valid') { throw "Signatur der installierten Telrise.exe: $($sig.Status)" }
    $z = $sig.SignerCertificate.Thumbprint
    $h = Get-Herausgeber $sig.SignerCertificate
  }
  if ($z -notmatch '^[0-9A-F]{40}$') { throw '-Zert ist kein Fingerabdruck (40 Hex-Ziffern)' }
  New-Item -ItemType Directory -Force $Ordner | Out-Null
  $ziel = Join-Path $Ordner 'AppDropUpdater.ps1'
  if ($PSCommandPath -ne $ziel) { Copy-Item -Force $PSCommandPath $ziel }
  @{ server = $s; zert = $z; herausgeber = $h } | ConvertTo-Json | Set-Content -Path (Join-Path $Ordner 'einstellung.json') -Encoding UTF8
  # conhost --headless: kein aufblitzendes Fenster (powershell -WindowStyle Hidden zeigt es kurz)
  $arg = "--headless powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File `"$ziel`""
  $ich = [Security.Principal.WindowsIdentity]::GetCurrent().Name
  # Nur ein Zeitauslöser: Ein Auslöser „bei Anmeldung“ kann Administratorrechte verlangen. Versäumtes holt Windows nach.
  # Priorität 5 = normal; mit dem Standard 7 könnte die neu gestartete App gedrosselt laufen
  Register-ScheduledTask -TaskName $Aufgabe -Force -Description "Aktualisiert Apps von $s" `
    -Action (New-ScheduledTaskAction -Execute "$env:SystemRoot\System32\conhost.exe" -Argument $arg) `
    -Trigger (New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(2) -RepetitionInterval (New-TimeSpan -Hours 1)) `
    -Principal (New-ScheduledTaskPrincipal -UserId $ich -LogonType Interactive -RunLevel Limited) `
    -Settings (New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
      -MultipleInstances IgnoreNew -Priority 5 -ExecutionTimeLimit (New-TimeSpan -Minutes 30)) | Out-Null
  Write-Log "eingerichtet: $s, Zertifikat $z, Herausgeber: $((@($Herausgeber) + $h | Where-Object { $_ } | Select-Object -Unique) -join '; '), stündlich"
}

function Uninstall-Updater {
  Unregister-ScheduledTask -TaskName $Aufgabe -Confirm:$false -ErrorAction SilentlyContinue
  foreach ($d in 'AppDropUpdater.ps1', 'einstellung.json', 'stand.json', 'updater.log', 'updater.log.alt', 'msi.log') {
    Remove-Item -Force (Join-Path $Ordner $d) -ErrorAction SilentlyContinue
  }
  Remove-Item $Ordner -ErrorAction SilentlyContinue
  Write-Host 'AppDropUpdater entfernt'
}

if ($MyInvocation.InvocationName -eq '.') { return }   # nur Funktionen laden (Test)
if ($Einrichten) { Install-Updater } elseif ($Entfernen) { Uninstall-Updater } else { Invoke-Lauf }