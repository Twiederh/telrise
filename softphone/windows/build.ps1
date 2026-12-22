<#
  build.ps1 – baut Telrise Softphone für Windows (x64, MSVC).

    powershell -ExecutionPolicy Bypass -File softphone\windows\build.ps1           Abhängigkeiten (falls nötig) + App
    ... build.ps1 -Deps                                                          Abhängigkeiten neu bauen
    ... build.ps1 -Debug                                                         App als Debug-Build
    ... build.ps1 -Signatur <Fingerabdruck>                                      App signieren (oder $env:TELRISE_SIGNATUR)

  Signieren: Code-Signing-Zertifikat mit privatem Schlüssel im Speicher CurrentUser\My (z. B. selbstsigniert per
  New-SelfSignedCertificate -Type CodeSigningCert). Bei einem selbstsignierten Zertifikat startet die App nur ohne
  Warnung, wenn die .cer-Datei auf dem Ziel-PC unter „Vertrauenswürdige Stammzertifizierungsstellen“ und
  „Vertrauenswürdige Herausgeber“ (Lokaler Computer) importiert ist.

  Braucht: Visual Studio 2022/2026 bzw. Build Tools mit „Desktopentwicklung mit C++“ (MSVC, Windows SDK,
  CMake und Ninja sind darin enthalten) und Git.

  Quellen: dieselben festen Versionen wie softphone/third_party/fetch.sh (die Liste wird aus fetch.sh gelesen),
  inkl. patches/. OpenSSL (statisch) kommt über vcpkg statt aus den Quellen (Perl/NASM-Build unter Windows).
  Ergebnis: softphone\windows\build\app\Telrise.exe
#>
param([switch]$Deps, [switch]$Debug, [string]$Signatur)
# 'Continue': Windows PowerShell 5.1 macht sonst jede stderr-Zeile eines Programms (git, cmake) zum Abbruch.
# Fehler werden über $LASTEXITCODE geprüft (Invoke-Native) und mit throw gemeldet.
$ErrorActionPreference = 'Continue'
trap { Write-Host $_ -ForegroundColor Red; exit 1 }

$Win  = $PSScriptRoot
$TP   = (Resolve-Path "$Win\..\third_party").Path
$Src  = "$TP\src"
$Out  = "$Win\build"
$DepB = "$Out\deps"
$Pre  = "$DepB\prefix"
$Mods = 'g711;libg722;opus;srtp;wasapi'

function Write-Step($t) { Write-Host "=== $t" -ForegroundColor Cyan }
# Invoke-Native [-Log datei] programm argumente… (ohne param-Block: Argumente wie -c gehen unverändert durch)
function Invoke-Native {
  $a = @($args)
  $Log = $null
  if ($a.Count -ge 2 -and $a[0] -eq '-Log') { $Log = $a[1]; $a = @($a | Select-Object -Skip 2) }
  $exe = $a[0]; $rest = @($a | Select-Object -Skip 1)
  # Ausgabe nur anzeigen, nie als Rückgabewert der aufrufenden Funktion durchreichen
  if ($Log) { & $exe @rest *>> $Log } else { & $exe @rest | Out-Host }
  if ($LASTEXITCODE -ne 0) {
    if ($Log) { Get-Content $Log -Tail 40 | Write-Host }
    throw "FEHLER: $exe $($rest -join ' ') (Exit $LASTEXITCODE)"
  }
}

# --- MSVC-Umgebung (vcvars64) übernehmen ---
function Import-VsEnv {
  if ($env:VSCMD_ARG_TGT_ARCH -eq 'x64' -and (Get-Command cl.exe -ErrorAction SilentlyContinue)) { return }
  $vswhere = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe"
  if (-not (Test-Path $vswhere)) { throw 'Visual Studio / Build Tools nicht gefunden (vswhere.exe fehlt).' }
  $vs = & $vswhere -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
  if (-not $vs) { throw 'Keine Installation mit C++-Compiler (Workload „Desktopentwicklung mit C++“) gefunden.' }
  $bat = "$vs\VC\Auxiliary\Build\vcvars64.bat"
  $env:Path = (Split-Path $vswhere) + ";" + $env:Path   # vcvars ruft vswhere.exe über PATH auf
  cmd /c "`"$bat`" >nul 2>&1 && set" | ForEach-Object {
    if ($_ -match '^([^=]+)=(.*)$') { Set-Item -Path "env:$($matches[1])" -Value $matches[2] }
  }
  foreach ($t in 'cl.exe', 'cmake.exe', 'ninja.exe', 'lib.exe') {
    if (-not (Get-Command $t -ErrorAction SilentlyContinue)) { throw "$t fehlt nach vcvars64 (C++-CMake-Tools installiert?)" }
  }
}

function Get-Git {
  $g = Get-Command git.exe -ErrorAction SilentlyContinue
  if ($g) { return $g.Source }
  if (Test-Path 'C:\Program Files\Git\cmd\git.exe') { return 'C:\Program Files\Git\cmd\git.exe' }
  throw 'Git fehlt (winget install --source winget Git.Git)'
}

# --- Quellen wie fetch.sh (Liste aus fetch.sh, ohne openssl) ---
function Get-Sources {
  $git = Get-Git
  New-Item -ItemType Directory -Force $Src | Out-Null
  $lines = Select-String -Path "$TP\fetch.sh" -Pattern '^get\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)'
  foreach ($l in $lines) {
    $name, $url, $tag, $commit = $l.Matches[0].Groups[1..4] | ForEach-Object { $_.Value }
    if ($name -eq 'openssl') { continue }
    if (-not (Test-Path "$Src\$name")) {
      Invoke-Native $git -c advice.detachedHead=false -c core.autocrlf=false clone -q --depth 1 --branch $tag $url "$Src\$name"
    }
    $have = (& $git -C "$Src\$name" rev-parse --short=7 HEAD).Trim()
    if ($have -ne $commit) { throw "FEHLER: src\$name steht auf $have, erwartet $commit ($tag)" }
    Write-Host "$name $tag ($have)"
  }
  foreach ($p in 're', 'baresip') {
    # Patch mit LF-Zeilenenden verwenden (bei core.autocrlf=true checkt Git ihn mit CRLF aus)
    $f = Join-Path $Src "$p-telrise.lf.patch"
    $txt = [IO.File]::ReadAllText("$TP\patches\$p-telrise.patch") -replace "`r`n", "`n"
    # geänderter Patch: zuerst den zuletzt eingespielten zurücknehmen
    if ((Test-Path $f) -and [IO.File]::ReadAllText($f) -cne $txt) {
      & $git -C "$Src\$p" apply --reverse --check $f 2>$null
      if ($LASTEXITCODE -eq 0) { Invoke-Native $git -C "$Src\$p" apply --reverse $f; Write-Host "${p}: alter Patch zurückgenommen" }
    }
    [IO.File]::WriteAllText($f, $txt, (New-Object Text.UTF8Encoding $false))
    & $git -C "$Src\$p" apply --check $f 2>$null
    if ($LASTEXITCODE -eq 0) { Invoke-Native $git -C "$Src\$p" apply $f; Write-Host "${p}: Patch eingespielt"; continue }
    & $git -C "$Src\$p" apply --reverse --check $f 2>$null
    if ($LASTEXITCODE -eq 0) { Write-Host "${p}: Patch schon drin"; continue }
    throw "FEHLER: $f passt nicht zu src\$p"
  }
}

# --- OpenSSL statisch über vcpkg ---
function Get-OpenSSL {
  $vcpkg = "$Src\vcpkg"
  if (-not (Test-Path "$vcpkg\vcpkg.exe")) {
    if (-not (Test-Path $vcpkg)) { Invoke-Native (Get-Git) clone -q https://github.com/microsoft/vcpkg.git $vcpkg }
    Invoke-Native "$vcpkg\bootstrap-vcpkg.bat" -disableMetrics
  }
  $root = "$vcpkg\installed\x64-windows-static"
  if (-not (Test-Path "$root\lib\libssl.lib")) {
    Write-Step 'OpenSSL (vcpkg, dauert beim ersten Mal einige Minuten)'
    Invoke-Native "$vcpkg\vcpkg.exe" install openssl:x64-windows-static --disable-metrics
  }
  return $root
}

function Build-Deps {
  Import-VsEnv
  Get-Sources
  $ssl = Get-OpenSSL
  Remove-Item -Recurse -Force $DepB -ErrorAction SilentlyContinue
  New-Item -ItemType Directory -Force "$Pre\lib", "$Pre\include" | Out-Null
  $common = @('-G', 'Ninja', '-DCMAKE_BUILD_TYPE=Release', "-DCMAKE_INSTALL_PREFIX=$Pre", "-DCMAKE_PREFIX_PATH=$Pre",
              '-DCMAKE_MSVC_RUNTIME_LIBRARY=MultiThreaded', '-DCMAKE_POLICY_DEFAULT_CMP0091=NEW',
              "-DOPENSSL_ROOT_DIR=$ssl", '-DOPENSSL_USE_STATIC_LIBS=ON', '-DOPENSSL_MSVC_STATIC_RT=ON')

  Write-Step 'libg722'
  New-Item -ItemType Directory -Force "$DepB\g722" | Out-Null
  Push-Location "$DepB\g722"
  Invoke-Native -Log "$DepB\g722.log" cl.exe /nologo /c /O2 /MT /I"$Src\libg722" "$Src\libg722\g722_encode.c" "$Src\libg722\g722_decode.c"
  Invoke-Native -Log "$DepB\g722.log" lib.exe /nologo /OUT:"$Pre\lib\g722.lib" g722_encode.obj g722_decode.obj
  Pop-Location
  Copy-Item "$Src\libg722\g722*.h" "$Pre\include\"

  Write-Step 'opus'
  Invoke-Native -Log "$DepB\opus.log" cmake -S "$Src\opus" -B "$DepB\opus" @common -DOPUS_BUILD_PROGRAMS=OFF -DOPUS_BUILD_TESTING=OFF -DOPUS_BUILD_SHARED_LIBRARY=OFF
  Invoke-Native -Log "$DepB\opus.log" cmake --build "$DepB\opus"
  Invoke-Native -Log "$DepB\opus.log" cmake --install "$DepB\opus"

  Write-Step 're'
  # libre nutzt unter Windows select(); FD_SETSIZE ist dort nur 64, baresip öffnet aber je lokaler Adresse und Transport
  # einen Socket (Rechner mit vielen IPv6-Adressen: „Too many open files“). Unter Windows darf man FD_SETSIZE erhöhen.
  Invoke-Native -Log "$DepB\re.log" cmake -S "$Src\re" -B "$DepB\re" @common "-DCMAKE_C_FLAGS_INIT=/DFD_SETSIZE=1024" -DLIBRE_BUILD_SHARED=OFF -DLIBRE_BUILD_STATIC=ON -DUSE_OPENSSL=ON -DUSE_MBEDTLS=OFF
  Invoke-Native -Log "$DepB\re.log" cmake --build "$DepB\re" --target re
  Invoke-Native -Log "$DepB\re.log" cmake --install "$DepB\re"

  Write-Step "baresip ($Mods)"
  $relib = Get-ChildItem "$Pre\lib" -Filter 're*.lib' | Select-Object -First 1
  if (-not $relib) { throw 'libre-Bibliothek fehlt nach dem Build' }
  Invoke-Native -Log "$DepB\baresip.log" cmake -S "$Src\baresip" -B "$DepB\baresip" @common -DSTATIC=ON "-DMODULES=$Mods" -DUSE_OPENSSL=ON `
    "-DRE_INCLUDE_DIR=$Pre\include\re" "-DRE_LIBRARY=$($relib.FullName)" `
    "-DLIBG722_INCLUDE_DIR=$Pre\include" "-DLIBG722_LIBRARY=$Pre\lib\g722.lib" `
    "-DOPUS_INCLUDE_DIR=$Pre\include" "-DOPUS_LIBRARY=$Pre\lib\opus.lib"
  Select-String -Path "$DepB\baresip.log" -Pattern 'MODULES_DETECTED' | ForEach-Object { Write-Host $_.Line }
  Invoke-Native -Log "$DepB\baresip.log" cmake --build "$DepB\baresip" --target baresip
  Write-Host 'Abhängigkeiten fertig.'
}

# --- Abhängigkeiten nötig? ---
$stamp = "$DepB\baresip\libbaresip.lib"
$need = $Deps -or -not (Test-Path $stamp)
if (-not $need) {
  $t = (Get-Item $stamp).LastWriteTime
  $need = @(Get-ChildItem "$TP\patches", "$TP\fetch.sh" -File | Where-Object { $_.LastWriteTime -gt $t }).Count -gt 0
}
if ($need) { Build-Deps } else { Import-VsEnv }

# --- App ---
$git = Get-Git
$build = (& $git -C $Win rev-list --count HEAD).Trim()
$hash = (& $git -C $Win rev-parse --short HEAD).Trim()
# „+“ bei uncommitteten Änderungen (auch neuen Dateien) unter softphone/
if (& $git -C $Win status --porcelain -- .. 2>$null) { $hash += '+' }
$cfg = if ($Debug) { 'Debug' } else { 'Release' }
Write-Step "Telrise Softphone (Build $build, $hash, $cfg)"
$ssl = "$Src\vcpkg\installed\x64-windows-static"
Invoke-Native cmake -S $Win -B "$Out\app" -G Ninja "-DCMAKE_BUILD_TYPE=$cfg" '-DCMAKE_MSVC_RUNTIME_LIBRARY=MultiThreaded' `
  "-DOPENSSL_ROOT_DIR=$ssl" '-DOPENSSL_USE_STATIC_LIBS=ON' '-DOPENSSL_MSVC_STATIC_RT=ON' `
  "-DTELRISE_DEPS=$DepB" "-DTELRISE_BUILD_NUMBER=$build" "-DTELRISE_BUILD_HASH=$hash"
Invoke-Native cmake --build "$Out\app"
$exe = "$Out\app\Telrise.exe"

# --- Signieren (Zertifikat im Speicher CurrentUser\My, Fingerabdruck aus -Signatur oder TELRISE_SIGNATUR) ---
$sig = if ($Signatur) { $Signatur } else { $env:TELRISE_SIGNATUR }
if ($sig) {
  Write-Step 'Signieren'
  $cert = Get-ChildItem "Cert:\CurrentUser\My\$sig" -ErrorAction SilentlyContinue
  if (-not $cert -or -not $cert.HasPrivateKey) { throw "Zertifikat $sig mit privatem Schlüssel fehlt in CurrentUser\My" }
  # Zeitstempel: Die Signatur bleibt gültig, wenn das Zertifikat später abläuft (geschickt wird nur der Hash)
  Invoke-Native signtool.exe sign /sha1 $sig /s My /fd SHA256 /tr http://timestamp.digicert.com /td SHA256 /d 'Telrise Softphone' $exe
}
Write-Host "fertig: $exe" -ForegroundColor Green
