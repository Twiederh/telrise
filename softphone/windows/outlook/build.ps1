<#
  build.ps1 – baut und signiert das Outlook-Add-in (nur Bordmittel: csc.exe und Windows Installer, kein Visual Studio).

    powershell -ExecutionPolicy Bypass -File build.ps1 [-Zert <Fingerabdruck>] [-Veroeffentlichen]

  -Veroeffentlichen legt danach auf GitHub die Vorabversion outlook-<Build> an (Text: NEUES.md und NEUES.en.md, vorher anpassen),
  nur aus gepushtem Stand. Das MSI installiert ohne Administratorrechte nach %LOCALAPPDATA%\Programs\TelriseOutlook\<Build> (eigener
  Ordner je Version: Ein laufendes Outlook hält die alte DLL offen). Ergebnis: softphone\windows\build\outlook\Telrise-Outlook.msi
#>
param([string]$Zert, [switch]$Veroeffentlichen)
$ErrorActionPreference = 'Stop'
trap { Write-Host $_ -ForegroundColor Red; exit 1 }
$Win = Split-Path $PSScriptRoot
$Aus = Join-Path $Win 'build\outlook'
$msi = Join-Path $Aus 'Telrise-Outlook.msi'
$dll = Join-Path $Aus 'TelriseOutlook.dll'
$Build = [int](git -C $PSScriptRoot rev-list --count HEAD)
$hash = "$(git -C $PSScriptRoot rev-parse HEAD)"
$haupt = (Get-Content (Join-Path $Win '..\..\VERSION') -TotalCount 1).Trim() -replace '\.[^.]*$', ''
$version = "$haupt.$Build"
if ($Veroeffentlichen) {
  if (git -C $PSScriptRoot status --porcelain -- $Win) { throw 'Erst committen, sonst passt die Build-Nummer nicht zum Stand' }
  git -C $PSScriptRoot fetch -q origin main
  if ($hash -ne "$(git -C $PSScriptRoot rev-parse origin/main)") { throw 'HEAD ist nicht origin/main (erst pushen bzw. pull)' }
}

function Invoke-Signieren($datei) {
  $a = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', (Join-Path $Win 'signieren.ps1'), '-Exe', $datei)
  if ($Zert) { $a += '-Zert', $Zert }
  & powershell.exe @a | Out-Host
  if ($LASTEXITCODE) { throw "Signieren gescheitert: $datei" }
}

New-Item -ItemType Directory -Force $Aus | Out-Null
$vcs = Join-Path $Aus 'Version.cs'
"[assembly: System.Reflection.AssemblyFileVersion(`"$version.0`")]`n[assembly: System.Reflection.AssemblyTitle(`"Telrise-Konferenz`")]`n[assembly: System.Reflection.AssemblyProduct(`"Telrise-Konferenz`")]" |
  Set-Content $vcs -Encoding UTF8
& "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe" /nologo /codepage:65001 /target:library /platform:anycpu /optimize /warnaserror "/out:$dll" `
  "/resource:$Win\res\telrise.ico,telrise.ico" /r:Microsoft.CSharp.dll /r:System.Core.dll /r:System.Drawing.dll /r:System.Security.dll `
  /r:System.Web.Extensions.dll /r:System.Windows.Forms.dll "$PSScriptRoot\*.cs" $vcs
if ($LASTEXITCODE) { throw 'csc gescheitert' }
Invoke-Signieren $dll

# ---- MSI wie updater\build-msi.ps1
$ddf = Join-Path $Aus 'paket.ddf'
@('.Set Cabinet=on', '.Set Compress=on', '.Set MaxDiskSize=0', '.Set CabinetNameTemplate=daten.cab', ".Set DiskDirectoryTemplate=`"$Aus`"",
  '.Set RptFileName=nul', '.Set InfFileName=nul', "`"$dll`" Dll") | Set-Content $ddf -Encoding Default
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
    '`LaunchCondition` (`Condition` CHAR(255) NOT NULL, `Description` CHAR(255) NOT NULL LOCALIZABLE PRIMARY KEY `Condition`)'
  )) { Invoke-Sql "CREATE TABLE $s" }

$name = 'Telrise-Konferenz für Outlook'
$uc = '{E3B7A1F4-6C28-4D95-9A0E-52F1D7C4B386}'   # nie ändern, daran erkennt Windows das Produkt
$props = [ordered]@{
  ProductCode = "{$([guid]::NewGuid().ToString().ToUpper())}"; ProductName = $name; ProductVersion = $version
  ProductLanguage = '1031'; Manufacturer = 'Telrise'; UpgradeCode = $uc; SecureCustomProperties = 'ALT;NEUER'
  ARPNOMODIFY = '1'; REBOOT = 'ReallySuppress'   # hält Outlook die alte DLL offen, verschwindet sie beim nächsten Neustart
}
foreach ($p in $props.Keys) { Add-Zeile 'Property' ([ordered]@{ Property = $p; Value = $props[$p] }) }
Add-Zeile 'Directory' ([ordered]@{ Directory = 'TARGETDIR'; DefaultDir = 'SourceDir' })
Add-Zeile 'Directory' ([ordered]@{ Directory = 'LocalAppDataFolder'; Directory_Parent = 'TARGETDIR'; DefaultDir = '.' })
Add-Zeile 'Directory' ([ordered]@{ Directory = 'Programme'; Directory_Parent = 'LocalAppDataFolder'; DefaultDir = 'Programs' })
Add-Zeile 'Directory' ([ordered]@{ Directory = 'INSTALLDIR'; Directory_Parent = 'Programme'; DefaultDir = 'TELOUTL|TelriseOutlook' })
Add-Zeile 'Directory' ([ordered]@{ Directory = 'DLLDIR'; Directory_Parent = 'INSTALLDIR'; DefaultDir = "$Build" })
Add-Zeile 'Component' ([ordered]@{ Component = 'Dll'; ComponentId = '{58D2C9E6-1F7A-4B03-8E64-B90A3C5D7F12}'; Directory_ = 'DLLDIR'; Attributes = 256; KeyPath = 'Dll' })
Add-Zeile 'Feature' ([ordered]@{ Feature = 'Alles'; Title = $name; Level = 1; Attributes = 0 })
Add-Zeile 'FeatureComponents' ([ordered]@{ Feature_ = 'Alles'; Component_ = 'Dll' })
Add-Zeile 'File' ([ordered]@{ File = 'Dll'; Component_ = 'Dll'; FileName = 'TELOUTL.DLL|TelriseOutlook.dll'; FileSize = [int](Get-Item $dll).Length; Version = "$version.0"; Language = '0'; Attributes = 512; Sequence = 1 })
Add-Zeile 'Media' ([ordered]@{ DiskId = 1; LastSequence = 1; Cabinet = '#daten.cab' })
# Anmeldung bei COM und Outlook, nur für diesen Benutzer; Wow6432Node für 32-Bit-Outlook
$clsid = '{7D0F5B62-93C4-4E1B-A5D8-1C6E2F84B937}'
$reg = New-Object Collections.ArrayList
foreach ($k in "Software\Classes\CLSID\$clsid", "Software\Classes\Wow6432Node\CLSID\$clsid") {
  [void]$reg.Add(@($k, '', $name))
  [void]$reg.Add(@("$k\ProgId", '', 'Telrise.Outlook'))
  foreach ($w in @('', 'mscoree.dll'), @('ThreadingModel', 'Both'), @('Class', 'Telrise.Outlook.Addin'), @('RuntimeVersion', 'v4.0.30319'),
    @('Assembly', 'TelriseOutlook, Version=1.0.0.0, Culture=neutral, PublicKeyToken=null'), @('CodeBase', '[DLLDIR]TelriseOutlook.dll')) {
    [void]$reg.Add(@("$k\InprocServer32", $w[0], $w[1]))
  }
}
[void]$reg.Add(@('Software\Classes\Telrise.Outlook', '', $name))
[void]$reg.Add(@('Software\Classes\Telrise.Outlook\CLSID', '', $clsid))
$k = 'Software\Microsoft\Office\Outlook\Addins\Telrise.Outlook'
[void]$reg.Add(@($k, 'FriendlyName', $name))
[void]$reg.Add(@($k, 'Description', 'Konferenzräume von Telrise und Jitsi-Meetings im Termin'))
[void]$reg.Add(@($k, 'LoadBehavior', '#3'))
$nr = 0
foreach ($r in $reg) {
  $z = [ordered]@{ Registry = "R$((++$nr))"; Root = 1; Key = $r[0]; Value = $r[2]; Component_ = 'Dll' }
  if ($r[1]) { $z.Name = $r[1] }
  Add-Zeile 'Registry' $z
}
Add-Zeile 'Upgrade' ([ordered]@{ UpgradeCode = $uc; VersionMin = '0.0.0'; VersionMax = $version; Attributes = 257; ActionProperty = 'ALT' })
Add-Zeile 'Upgrade' ([ordered]@{ UpgradeCode = $uc; VersionMin = $version; Attributes = 2; ActionProperty = 'NEUER' })
Add-Zeile 'LaunchCondition' ([ordered]@{ Condition = 'Installed OR NOT NEUER'; Description = "Es ist schon eine neuere Version von $name installiert." })
$nr = 0
foreach ($a in 'FindRelatedProducts', 'LaunchConditions', 'CostInitialize', 'FileCost', 'CostFinalize', 'InstallValidate', 'InstallInitialize',
  'RemoveExistingProducts', 'ProcessComponents', 'UnpublishFeatures', 'RemoveRegistryValues', 'RemoveFiles', 'InstallFiles', 'WriteRegistryValues',
  'RegisterUser', 'RegisterProduct', 'PublishFeatures', 'PublishProduct', 'InstallFinalize') {
  $nr += 100
  Add-Zeile 'InstallExecuteSequence' ([ordered]@{ Action = $a; Sequence = $nr })
}
$satz = Invoke-Com $wi 'CreateRecord' 'InvokeMethod' @(1)
[void](Invoke-Com $satz 'SetStream' 'InvokeMethod' @(1, (Join-Path $Aus 'daten.cab')))
Invoke-Sql 'INSERT INTO `_Streams` (`Name`, `Data`) VALUES (''daten.cab'', ?)' $satz

$si = Invoke-Com $db 'SummaryInformation' 'GetProperty' @(20)
$kopf = [ordered]@{ 1 = 1252; 2 = $name; 3 = $name; 4 = 'Telrise'; 7 = 'x64;1031'
  9 = "{$([guid]::NewGuid().ToString().ToUpper())}"; 14 = 500; 15 = 10 }   # 15: 2 = gepackt, 8 = ohne Administratorrechte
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

if ($Veroeffentlichen) {
  $paket = Join-Path $Aus "Telrise-Outlook-$Build.msi"
  Copy-Item -Force $msi $paket
  $text = Join-Path $Aus 'text.md'
  $teile = foreach ($d in 'NEUES.md', 'NEUES.en.md') { [IO.File]::ReadAllText((Join-Path $PSScriptRoot $d)).Trim() }
  [IO.File]::WriteAllText($text, ($teile -join "`n`n---`n`n").Replace('@BUILD@', "$Build").Replace('@COMMIT@', $hash.Substring(0, 7)))
  Push-Location $PSScriptRoot
  # die .cer-Datei gibt es nur bei einem selbstsignierten Zertifikat (signieren.ps1)
  $dateien = @($paket) + @(Get-Item (Join-Path $Aus 'Telrise-Softphone-Signatur.cer') -ErrorAction SilentlyContinue | ForEach-Object { $_.FullName })
  gh release create "outlook-$Build" @dateien --target $hash --prerelease --notes-file $text `
    --title "Telrise-Konferenz für Outlook – Build $Build (Vorabversion)"
  $rc = $LASTEXITCODE
  Pop-Location
  if ($rc) { throw "GitHub: Vorabversion outlook-$Build nicht angelegt" }
}
