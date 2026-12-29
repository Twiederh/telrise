<#
  build-msi.ps1 – baut und signiert AppDropUpdater-Windows.msi (nur Bordmittel: makecab und Windows Installer).

    powershell -ExecutionPolicy Bypass -File build-msi.ps1 -Server https://apps.example.com [-Zert <Fingerabdruck>] [-Build <n>]
        [-Nachfolger <Fingerabdruck>]

  Das MSI installiert ohne Administratorrechte nach %LOCALAPPDATA%\Programs\AppDropUpdater und richtet die Aufgabe mit diesem
  Server und dem Zertifikat der Signatur ein; Deinstallieren entfernt beides. Liegt es auf dem Server, aktualisiert sich der
  Updater darüber selbst. Wechsel des Zertifikats: einmal mit dem alten signieren (-Zert) und das neue als -Nachfolger nennen;
  die installierten Updater nehmen dieses MSI noch an und danach auch Pakete mit dem neuen. Ergebnis: softphone\windows\build\updater\AppDropUpdater-Windows.msi
#>
param([Parameter(Mandatory)][string]$Server, [string]$Zert, [int]$Build, [string]$Nachfolger)
$ErrorActionPreference = 'Stop'
trap { Write-Host $_ -ForegroundColor Red; exit 1 }
if ($Server -notmatch '^https://[A-Za-z0-9.:-]+$') { throw 'Bitte -Server https://… angeben (ohne Pfad)' }
$Win = Split-Path $PSScriptRoot
$Aus = Join-Path $Win 'build\updater'
$msi = Join-Path $Aus 'AppDropUpdater-Windows.msi'
if (-not $Build) { $Build = [int](git -C $PSScriptRoot rev-list --count HEAD) }
$haupt = (Get-Content (Join-Path $Win '..\..\VERSION') -TotalCount 1).Trim() -replace '\.[^.]*$', ''
$version = "$haupt.$Build"

function Invoke-Signieren($datei) {
  $a = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', (Join-Path $Win 'signieren.ps1'), '-Exe', $datei)
  if ($Zert) { $a += '-Zert', $Zert }
  & powershell.exe @a | Out-Host
  if ($LASTEXITCODE) { throw "Signieren gescheitert: $datei" }
}

New-Item -ItemType Directory -Force $Aus | Out-Null
$skript = Join-Path $Aus 'AppDropUpdater.ps1'
$quelle = Join-Path $PSScriptRoot 'AppDropUpdater.ps1'
Copy-Item -Force $quelle $skript
Invoke-Signieren $skript
$signiert = (Get-AuthenticodeSignature $skript).SignerCertificate
$finger = $signiert.Thumbprint
# Herausgeber eintragen, denen der Updater auch nach einer Erneuerung des Zertifikats glaubt (eigener Bereich: das Skript hat gleichnamige Parameter)
$lies = { . $quelle; Get-Herausgeber $args[0] }
$namen = @(& $lies $signiert)
if ($Nachfolger) {
  $n = & $lies (Get-Item "Cert:\CurrentUser\My\$($Nachfolger -replace '\s', '')")
  if (-not $n) { throw '-Nachfolger ist selbstsigniert, das geht nur mit dem Zertifikat einer öffentlichen Stelle' }
  $namen += $n
}
$namen = @($namen | Where-Object { $_ } | Select-Object -Unique)
if ($namen) {
  $text = [IO.File]::ReadAllText($quelle)
  $leer = '$Herausgeber = @()'
  if (-not $text.Contains($leer)) { throw "Zeile '$leer' fehlt in AppDropUpdater.ps1" }
  $liste = ($namen | ForEach-Object { "'" + ($_ -replace "'", "''") + "'" }) -join ', '
  [IO.File]::WriteAllText($skript, $text.Replace($leer, "`$Herausgeber = @($liste)"), (New-Object Text.UTF8Encoding $true))
  Invoke-Signieren $skript
}
Write-Host "Herausgeber: $(if ($namen) { $namen -join '; ' } else { 'keiner (selbstsigniert), es zählt nur der Fingerabdruck' })"

# Der Name in der CAB-Datei ist der Schlüssel aus der Tabelle File
$ddf = Join-Path $Aus 'paket.ddf'
@('.Set Cabinet=on', '.Set Compress=on', '.Set MaxDiskSize=0', '.Set CabinetNameTemplate=daten.cab', ".Set DiskDirectoryTemplate=`"$Aus`"",
  '.Set RptFileName=nul', '.Set InfFileName=nul', "`"$skript`" Skript") | Set-Content $ddf -Encoding Default
makecab.exe /f $ddf | Out-Null
if ($LASTEXITCODE) { throw 'makecab gescheitert' }

$offen = New-Object Collections.ArrayList
function Invoke-Com($objekt, [string]$name, [string]$art, [object[]]$werte) {
  if ($werte) { for ($n = 0; $n -lt $werte.Count; $n++) { $werte[$n] = $werte[$n].PSObject.BaseObject } }
  $r = $objekt.GetType().InvokeMember($name, $art, $null, $objekt, $werte)
  if ($r -and [Runtime.InteropServices.Marshal]::IsComObject($r)) { [void]$offen.Add($r) }
  return , $r
}
function Invoke-Sql($sql, $satz) {
  $v = Invoke-Com $db 'OpenView' 'InvokeMethod' @($sql)
  if ($satz) { [void](Invoke-Com $v 'Execute' 'InvokeMethod' @($satz)) } else { [void](Invoke-Com $v 'Execute' 'InvokeMethod' $null) }
  [void](Invoke-Com $v 'Close' 'InvokeMethod' $null)
}
# Zeile einfügen; Texte über einen Datensatz, damit Anführungszeichen erlaubt sind
function Add-Zeile($tabelle, $felder) {
  $namen = @($felder.Keys)
  $satz = Invoke-Com $wi 'CreateRecord' 'InvokeMethod' @($namen.Count)
  for ($i = 0; $i -lt $namen.Count; $i++) {
    $w = $felder[$namen[$i]]
    $art = if ($w -is [int]) { 'IntegerData' } else { 'StringData' }
    [void](Invoke-Com $satz $art 'SetProperty' @(($i + 1), $w))
  }
  Invoke-Sql ("INSERT INTO ``$tabelle`` (" + (($namen | ForEach-Object { "``$_``" }) -join ',') + ') VALUES (' + ((@('?') * $namen.Count) -join ',') + ')') $satz
}

Remove-Item $msi -ErrorAction SilentlyContinue
$wi = New-Object -ComObject WindowsInstaller.Installer
$db = Invoke-Com $wi 'OpenDatabase' 'InvokeMethod' @($msi, 3)
foreach ($s in @(
    '`Property` (`Property` CHAR(72) NOT NULL, `Value` LONGCHAR NOT NULL LOCALIZABLE PRIMARY KEY `Property`)'
    '`Directory` (`Directory` CHAR(72) NOT NULL, `Directory_Parent` CHAR(72), `DefaultDir` CHAR(255) NOT NULL LOCALIZABLE PRIMARY KEY `Directory`)'
    '`Component` (`Component` CHAR(72) NOT NULL, `ComponentId` CHAR(38), `Directory_` CHAR(72) NOT NULL, `Attributes` SHORT NOT NULL, `Condition` CHAR(255), `KeyPath` CHAR(72) PRIMARY KEY `Component`)'
    '`Feature` (`Feature` CHAR(38) NOT NULL, `Feature_Parent` CHAR(38), `Title` CHAR(64) LOCALIZABLE, `Description` CHAR(255) LOCALIZABLE, `Display` SHORT, `Level` SHORT NOT NULL, `Directory_` CHAR(72), `Attributes` SHORT NOT NULL PRIMARY KEY `Feature`)'
    '`FeatureComponents` (`Feature_` CHAR(38) NOT NULL, `Component_` CHAR(72) NOT NULL PRIMARY KEY `Feature_`, `Component_`)'
    '`File` (`File` CHAR(72) NOT NULL, `Component_` CHAR(72) NOT NULL, `FileName` CHAR(255) NOT NULL LOCALIZABLE, `FileSize` LONG NOT NULL, `Version` CHAR(72), `Language` CHAR(20), `Attributes` SHORT, `Sequence` SHORT NOT NULL PRIMARY KEY `File`)'
    '`Media` (`DiskId` SHORT NOT NULL, `LastSequence` SHORT NOT NULL, `DiskPrompt` CHAR(64) LOCALIZABLE, `Cabinet` CHAR(255), `VolumeLabel` CHAR(32), `Source` CHAR(72) PRIMARY KEY `DiskId`)'
    '`CustomAction` (`Action` CHAR(72) NOT NULL, `Type` SHORT NOT NULL, `Source` CHAR(72), `Target` CHAR(255) PRIMARY KEY `Action`)'
    '`InstallExecuteSequence` (`Action` CHAR(72) NOT NULL, `Condition` CHAR(255), `Sequence` SHORT PRIMARY KEY `Action`)'
    '`Upgrade` (`UpgradeCode` CHAR(38) NOT NULL, `VersionMin` CHAR(20), `VersionMax` CHAR(20), `Language` CHAR(255), `Attributes` LONG NOT NULL, `Remove` CHAR(255), `ActionProperty` CHAR(72) NOT NULL PRIMARY KEY `UpgradeCode`, `VersionMin`, `VersionMax`, `Language`, `Attributes`)'
    '`LaunchCondition` (`Condition` CHAR(255) NOT NULL, `Description` CHAR(255) NOT NULL LOCALIZABLE PRIMARY KEY `Condition`)'
  )) { Invoke-Sql "CREATE TABLE $s" }

$uc = '{A4F1C6D2-58B7-4E0A-8C93-2D6E71B0F5A8}'   # nie ändern, daran erkennt der Updater das Produkt
$props = [ordered]@{
  ProductCode = "{$([guid]::NewGuid().ToString().ToUpper())}"; ProductName = 'AppDrop Updater'; ProductVersion = $version
  ProductLanguage = '1031'; Manufacturer = 'Telrise'; UpgradeCode = $uc; SecureCustomProperties = 'ALT;NEUER'
  ARPNOMODIFY = '1'; REINSTALLMODE = 'amus'   # a = Skript immer ersetzen, es trägt keine Dateiversion
}
foreach ($p in $props.Keys) { Add-Zeile 'Property' ([ordered]@{ Property = $p; Value = $props[$p] }) }
Add-Zeile 'Directory' ([ordered]@{ Directory = 'TARGETDIR'; DefaultDir = 'SourceDir' })
Add-Zeile 'Directory' ([ordered]@{ Directory = 'LocalAppDataFolder'; Directory_Parent = 'TARGETDIR'; DefaultDir = '.' })
Add-Zeile 'Directory' ([ordered]@{ Directory = 'Programme'; Directory_Parent = 'LocalAppDataFolder'; DefaultDir = 'Programs' })
Add-Zeile 'Directory' ([ordered]@{ Directory = 'INSTALLDIR'; Directory_Parent = 'Programme'; DefaultDir = 'APPDROP|AppDropUpdater' })
Add-Zeile 'Component' ([ordered]@{ Component = 'Skript'; ComponentId = '{C95E2B7A-0D3F-4A61-B8E4-73F19D5C2A06}'; Directory_ = 'INSTALLDIR'; Attributes = 256; KeyPath = 'Skript' })
Add-Zeile 'Feature' ([ordered]@{ Feature = 'Alles'; Title = 'AppDrop Updater'; Level = 1; Attributes = 0 })
Add-Zeile 'FeatureComponents' ([ordered]@{ Feature_ = 'Alles'; Component_ = 'Skript' })
Add-Zeile 'File' ([ordered]@{ File = 'Skript'; Component_ = 'Skript'; FileName = 'UPDATER.PS1|AppDropUpdater.ps1'; FileSize = [int](Get-Item $skript).Length; Attributes = 512; Sequence = 1 })
Add-Zeile 'Media' ([ordered]@{ DiskId = 1; LastSequence = 1; Cabinet = '#daten.cab' })
Add-Zeile 'Upgrade' ([ordered]@{ UpgradeCode = $uc; VersionMin = '0.0.0'; VersionMax = $version; Attributes = 257; ActionProperty = 'ALT' })
Add-Zeile 'Upgrade' ([ordered]@{ UpgradeCode = $uc; VersionMin = $version; Attributes = 2; ActionProperty = 'NEUER' })
Add-Zeile 'LaunchCondition' ([ordered]@{ Condition = 'Installed OR NOT NEUER'; Description = 'Es ist schon eine neuere Version von AppDrop Updater installiert.' })
# 1058 = Programm (34), verzögert (1024): scheitert das Einrichten, nimmt Windows die Installation zurück. +64 = Fehler egal
$ps = '-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File "[INSTALLDIR]AppDropUpdater.ps1"'
$exe = '"[System64Folder]WindowsPowerShell\v1.0\powershell.exe"'
Add-Zeile 'CustomAction' ([ordered]@{ Action = 'Einrichten'; Type = 1058; Source = 'INSTALLDIR'; Target = "$exe $ps -Einrichten -Server $Server -Zert $finger" })
Add-Zeile 'CustomAction' ([ordered]@{ Action = 'Entfernen'; Type = 1122; Source = 'INSTALLDIR'; Target = "$exe $ps -Entfernen" })
$nr = 0
foreach ($a in 'FindRelatedProducts', 'LaunchConditions', 'CostInitialize', 'FileCost', 'CostFinalize', 'InstallValidate', 'InstallInitialize',
  'RemoveExistingProducts', 'ProcessComponents', 'UnpublishFeatures', 'Entfernen', 'RemoveFiles', 'InstallFiles', 'Einrichten', 'RegisterUser',
  'RegisterProduct', 'PublishFeatures', 'PublishProduct', 'InstallFinalize') {
  $nr += 100
  $z = [ordered]@{ Action = $a; Sequence = $nr }
  if ($a -eq 'Einrichten') { $z.Condition = 'NOT REMOVE' }
  if ($a -eq 'Entfernen') { $z.Condition = 'REMOVE="ALL" AND NOT UPGRADINGPRODUCTCODE' }
  Add-Zeile 'InstallExecuteSequence' $z
}
$satz = Invoke-Com $wi 'CreateRecord' 'InvokeMethod' @(1)
[void](Invoke-Com $satz 'SetStream' 'InvokeMethod' @(1, (Join-Path $Aus 'daten.cab')))
Invoke-Sql 'INSERT INTO `_Streams` (`Name`, `Data`) VALUES (''daten.cab'', ?)' $satz

$si = Invoke-Com $db 'SummaryInformation' 'GetProperty' @(20)
$kopf = [ordered]@{ 1 = 1252; 2 = 'AppDrop Updater'; 3 = 'AppDrop Updater'; 4 = 'Telrise'; 7 = 'x64;1031'
  9 = "{$([guid]::NewGuid().ToString().ToUpper())}"; 14 = 500; 15 = 10 }   # 15: 2 = gepackt, 8 = ohne Administratorrechte
foreach ($k in @($kopf.Keys)) { [void](Invoke-Com $si 'Property' 'SetProperty' @([int]$k, $kopf[[object]$k])) }
[void](Invoke-Com $si 'Persist' 'InvokeMethod' $null)
[void](Invoke-Com $db 'Commit' 'InvokeMethod' $null)
# alle Objekte freigeben, sonst bleibt das MSI gesperrt und lässt sich nicht signieren
for ($i = $offen.Count - 1; $i -ge 0; $i--) { try { [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($offen[$i]) } catch {} }
[void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($wi)
[GC]::Collect(); [GC]::WaitForPendingFinalizers()

Invoke-Signieren $msi
Remove-Item $ddf, (Join-Path $Aus 'daten.cab')
Write-Host "fertig: $msi ($version)" -ForegroundColor Green