<#
  build.ps1 – baut und signiert „Telrise Fax“ für Windows (nur Bordmittel: csc.exe und Windows Installer, kein Visual Studio).

    powershell -ExecutionPolicy Bypass -File build.ps1 [-Build <Nummer>] [-Zert <Fingerabdruck>] [-OhneSignatur]

  Das MSI installiert für alle Benutzer (braucht Administratorrechte, wie jeder Drucker), legt den Drucker „Telrise Fax“ an und
  entfernt ihn beim Deinstallieren. Eigener Ordner je Version, weil das laufende Programm die alte Datei offen hält.
  Ergebnis: ..\build\fax\Telrise-Fax.msi. Bauen, Mac-App und Veröffentlichen zusammen: veroeffentlichen.sh (auf dem Mac)
#>
param([int]$Build, [string]$Zert, [switch]$OhneSignatur)
$ErrorActionPreference = 'Stop'
trap { Write-Host $_ -ForegroundColor Red; exit 1 }
$Win = Split-Path $PSScriptRoot
$Aus = Join-Path $Win 'build\fax'
$msi = Join-Path $Aus 'Telrise-Fax.msi'
$exe = Join-Path $Aus 'TelriseFax.exe'
if (-not $Build) { $Build = [int](git -C $PSScriptRoot rev-list --count HEAD) }
$version = "1.0.$Build"

function Invoke-Signieren($datei) {
  if ($OhneSignatur) { return }
  $a = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', (Join-Path $Win 'signieren.ps1'), '-Exe', $datei)
  if ($Zert) { $a += '-Zert', $Zert }
  & powershell.exe @a | Out-Host
  if ($LASTEXITCODE) { throw "Signieren gescheitert: $datei" }
}

New-Item -ItemType Directory -Force $Aus | Out-Null
$vcs = Join-Path $Aus 'Version.cs'
"[assembly: System.Reflection.AssemblyVersion(`"$version.0`")]`n[assembly: System.Reflection.AssemblyTitle(`"Telrise Fax`")]`n[assembly: System.Reflection.AssemblyProduct(`"Telrise Fax`")]" |
  Set-Content $vcs -Encoding UTF8
& "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe" /nologo /codepage:65001 /target:winexe /platform:anycpu /optimize /warnaserror "/out:$exe" `
  "/win32icon:$PSScriptRoot\fax.ico" "/win32manifest:$PSScriptRoot\app.manifest" "/resource:$PSScriptRoot\fax.ico,fax.ico" `
  /r:System.Core.dll /r:System.Drawing.dll /r:System.Net.Http.dll /r:System.Security.dll /r:System.Web.Extensions.dll /r:System.Windows.Forms.dll "$PSScriptRoot\*.cs" $vcs
if ($LASTEXITCODE) { throw 'csc gescheitert' }
Invoke-Signieren $exe

# ---- MSI wie outlook\build.ps1
$ddf = Join-Path $Aus 'paket.ddf'
@('.Set Cabinet=on', '.Set Compress=on', '.Set MaxDiskSize=0', '.Set CabinetNameTemplate=daten.cab', ".Set DiskDirectoryTemplate=`"$Aus`"",
  '.Set RptFileName=nul', '.Set InfFileName=nul', "`"$exe`" Exe") | Set-Content $ddf -Encoding Default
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
    '`Registry` (`Registry` CHAR(72) NOT NULL, `Root` SHORT NOT NULL, `Key` CHAR(255) NOT NULL LOCALIZABLE, `Name` CHAR(255) LOCALIZABLE, `Value` LONGCHAR LOCALIZABLE, `Component_` CHAR(72) NOT NULL PRIMARY KEY `Registry`)'
    '`Media` (`DiskId` SHORT NOT NULL, `LastSequence` SHORT NOT NULL, `DiskPrompt` CHAR(64) LOCALIZABLE, `Cabinet` CHAR(255), `VolumeLabel` CHAR(32), `Source` CHAR(72) PRIMARY KEY `DiskId`)'
    '`InstallExecuteSequence` (`Action` CHAR(72) NOT NULL, `Condition` CHAR(255), `Sequence` SHORT PRIMARY KEY `Action`)'
    '`Upgrade` (`UpgradeCode` CHAR(38) NOT NULL, `VersionMin` CHAR(20), `VersionMax` CHAR(20), `Language` CHAR(255), `Attributes` LONG NOT NULL, `Remove` CHAR(255), `ActionProperty` CHAR(72) NOT NULL PRIMARY KEY `UpgradeCode`, `VersionMin`, `VersionMax`, `Language`, `Attributes`)'
    '`CustomAction` (`Action` CHAR(72) NOT NULL, `Type` SHORT NOT NULL, `Source` CHAR(72), `Target` CHAR(255) PRIMARY KEY `Action`)'
    '`Shortcut` (`Shortcut` CHAR(72) NOT NULL, `Directory_` CHAR(72) NOT NULL, `Name` CHAR(128) NOT NULL LOCALIZABLE, `Component_` CHAR(72) NOT NULL, `Target` CHAR(72) NOT NULL, `Arguments` CHAR(255), `Description` CHAR(255) LOCALIZABLE, `Hotkey` SHORT, `Icon_` CHAR(72), `IconIndex` SHORT, `ShowCmd` SHORT, `WkDir` CHAR(72) PRIMARY KEY `Shortcut`)'
    '`LaunchCondition` (`Condition` CHAR(255) NOT NULL, `Description` CHAR(255) NOT NULL LOCALIZABLE PRIMARY KEY `Condition`)'
  )) { Invoke-Sql "CREATE TABLE $s" }

$name = 'Telrise Fax'
$uc = '{9B1E6C52-7A34-4F0D-8C1B-3D5A62E8F407}'   # nie ändern, daran erkennt Windows das Produkt
$props = [ordered]@{
  ProductCode = "{$([guid]::NewGuid().ToString().ToUpper())}"; ProductName = $name; ProductVersion = $version
  ProductLanguage = '1031'; Manufacturer = 'Telrise'; UpgradeCode = $uc; SecureCustomProperties = 'ALT;NEUER'
  ALLUSERS = '1'; ARPNOMODIFY = '1'; REBOOT = 'ReallySuppress'
}
foreach ($p in $props.Keys) { Add-Zeile 'Property' ([ordered]@{ Property = $p; Value = $props[$p] }) }
Add-Zeile 'Directory' ([ordered]@{ Directory = 'TARGETDIR'; DefaultDir = 'SourceDir' })
Add-Zeile 'Directory' ([ordered]@{ Directory = 'ProgramMenuFolder'; Directory_Parent = 'TARGETDIR'; DefaultDir = '.' })
Add-Zeile 'Directory' ([ordered]@{ Directory = 'ProgramFiles64Folder'; Directory_Parent = 'TARGETDIR'; DefaultDir = '.' })
Add-Zeile 'Directory' ([ordered]@{ Directory = 'INSTALLDIR'; Directory_Parent = 'ProgramFiles64Folder'; DefaultDir = 'TELFAX|Telrise Fax' })
Add-Zeile 'Directory' ([ordered]@{ Directory = 'EXEDIR'; Directory_Parent = 'INSTALLDIR'; DefaultDir = "$Build" })
Add-Zeile 'Component' ([ordered]@{ Component = 'Exe'; ComponentId = '{C4F07D19-52AB-4E86-B3D7-61E9A0F8254C}'; Directory_ = 'EXEDIR'; Attributes = 256; KeyPath = 'Exe' })
Add-Zeile 'Feature' ([ordered]@{ Feature = 'Alles'; Title = $name; Level = 1; Attributes = 0 })
Add-Zeile 'FeatureComponents' ([ordered]@{ Feature_ = 'Alles'; Component_ = 'Exe' })
Add-Zeile 'File' ([ordered]@{ File = 'Exe'; Component_ = 'Exe'; FileName = 'TELFAX.EXE|TelriseFax.exe'; FileSize = [int](Get-Item $exe).Length; Version = "$version.0"; Language = '0'; Attributes = 512; Sequence = 1 })
Add-Zeile 'Media' ([ordered]@{ DiskId = 1; LastSequence = 1; Cabinet = '#daten.cab' })
# wartet nach jeder Anmeldung auf Druckaufträge
Add-Zeile 'Registry' ([ordered]@{ Registry = 'R1'; Root = 2; Key = 'Software\Microsoft\Windows\CurrentVersion\Run'; Name = $name; Value = '"[EXEDIR]TelriseFax.exe" --hintergrund'; Component_ = 'Exe' })
Add-Zeile 'Shortcut' ([ordered]@{ Shortcut = 'S1'; Directory_ = 'ProgramMenuFolder'; Name = 'TELFAX|Telrise Fax'; Component_ = 'Exe'; Target = '[EXEDIR]TelriseFax.exe'; ShowCmd = 1; WkDir = 'EXEDIR' })
# 18 = Programm aus der Tabelle File; 3072 = später mit Systemrechten; 64 = Fehler übergehen; 128 = nicht warten
Add-Zeile 'CustomAction' ([ordered]@{ Action = 'DruckerAn'; Type = 3090; Source = 'Exe'; Target = '--drucker-an' })
Add-Zeile 'CustomAction' ([ordered]@{ Action = 'DruckerAus'; Type = 3154; Source = 'Exe'; Target = '--drucker-aus' })
Add-Zeile 'CustomAction' ([ordered]@{ Action = 'Starten'; Type = 210; Source = 'Exe'; Target = '--neu' })
Add-Zeile 'Upgrade' ([ordered]@{ UpgradeCode = $uc; VersionMin = '0.0.0'; VersionMax = $version; Attributes = 257; ActionProperty = 'ALT' })
Add-Zeile 'Upgrade' ([ordered]@{ UpgradeCode = $uc; VersionMin = $version; Attributes = 2; ActionProperty = 'NEUER' })
Add-Zeile 'LaunchCondition' ([ordered]@{ Condition = 'Installed OR NOT NEUER'; Description = "Es ist schon eine neuere Version von $name installiert." })
$nr = 0
foreach ($a in 'FindRelatedProducts', 'LaunchConditions', 'CostInitialize', 'FileCost', 'CostFinalize', 'InstallValidate', 'InstallInitialize',
  'RemoveExistingProducts', 'ProcessComponents', 'UnpublishFeatures', @('DruckerAus', 'REMOVE="ALL" AND NOT UPGRADINGPRODUCTCODE'), 'RemoveRegistryValues',
  'RemoveShortcuts', 'RemoveFiles', 'InstallFiles', 'CreateShortcuts', 'WriteRegistryValues', @('DruckerAn', 'NOT Installed OR REINSTALL'),
  'RegisterUser', 'RegisterProduct', 'PublishFeatures', 'PublishProduct', 'InstallFinalize', @('Starten', 'NOT Installed AND UILevel > 2')) {
  $nr += 100
  $z = [ordered]@{ Action = @($a)[0]; Sequence = $nr }
  if (@($a).Count -gt 1) { $z.Condition = $a[1] }
  Add-Zeile 'InstallExecuteSequence' $z
}
$satz = Invoke-Com $wi 'CreateRecord' 'InvokeMethod' @(1)
[void](Invoke-Com $satz 'SetStream' 'InvokeMethod' @(1, (Join-Path $Aus 'daten.cab')))
Invoke-Sql 'INSERT INTO `_Streams` (`Name`, `Data`) VALUES (''daten.cab'', ?)' $satz

$si = Invoke-Com $db 'SummaryInformation' 'GetProperty' @(20)
$kopf = [ordered]@{ 1 = 1252; 2 = $name; 3 = $name; 4 = 'Telrise'; 7 = 'x64;1031'
  9 = "{$([guid]::NewGuid().ToString().ToUpper())}"; 14 = 500; 15 = 2 }   # 15: 2 = gepackt
foreach ($k in @($kopf.Keys)) { [void](Invoke-Com $si 'Property' 'SetProperty' @([int]$k, $kopf[[object]$k])) }
[void](Invoke-Com $si 'Persist' 'InvokeMethod' $null)
[void](Invoke-Com $db 'Commit' 'InvokeMethod' $null)
# alle Objekte freigeben, sonst bleibt das MSI gesperrt und lässt sich nicht signieren
for ($i = $offen.Count - 1; $i -ge 0; $i--) { try { [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($offen[$i]) } catch {} }
[void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($wi)
[GC]::Collect(); [GC]::WaitForPendingFinalizers()

Invoke-Signieren $msi
Remove-Item $ddf, $vcs, (Join-Path $Aus 'daten.cab')
Write-Host "fertig: $msi ($version)" -ForegroundColor Green
