#!/bin/sh
# Läuft im Container von build-docker.sh: /s = softphone (nur lesen), /b = Abhängigkeiten (Volume), /out = Ergebnis
set -e
H=x86_64-w64-mingw32ucrt P=/b/prefix TP=/s/third_party
log() { f=/b/$1.log; shift; "$@" >"$f" 2>&1 || { tail -40 "$f"; echo "FEHLER: $*"; exit 1; }; }
cat > /b/tc.cmake <<T
set(CMAKE_SYSTEM_NAME Windows)
set(CMAKE_SYSTEM_PROCESSOR x86_64)
set(CMAKE_C_COMPILER $H-gcc)
set(CMAKE_CXX_COMPILER $H-g++)
set(CMAKE_RC_COMPILER $H-windres)
set(CMAKE_RC_FLAGS_INIT "--codepage=65001")
set(CMAKE_FIND_ROOT_PATH /usr/$H $P)
set(CMAKE_FIND_ROOT_PATH_MODE_PROGRAM NEVER)
T
stand=$(cat $TP/patches/* $TP/fetch.sh /s/windows/build-docker-innen.sh | sha256sum)
if [ "$(cat /b/stand 2>/dev/null)" != "$stand" ]; then
  rm -rf /b/src /b/re /b/opus /b/baresip $P/lib/libre* /b/stand
  mkdir -p /b/src $P/lib $P/include
  C="-G Ninja -DCMAKE_TOOLCHAIN_FILE=/b/tc.cmake -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX=$P -DCMAKE_PREFIX_PATH=$P -DOPENSSL_ROOT_DIR=$P -DOPENSSL_USE_STATIC_LIBS=ON"
  git config --global --add safe.directory '*'
  if [ ! -f $P/lib/libssl.a ]; then
    echo "=== OpenSSL"
    mkdir /b/src/openssl; git -C $TP/src/openssl archive HEAD | tar x -C /b/src/openssl
    cd /b/src/openssl
    log openssl ./Configure mingw64 --cross-compile-prefix=$H- --prefix=$P --libdir=lib no-shared no-tests no-apps no-docs no-module
    log openssl make -j8 build_libs
    log openssl make install_dev
  fi
  for q in libg722 opus re baresip; do mkdir /b/src/$q; tar c -C $TP/src/$q --exclude=.git --exclude='./build*' . | tar x -C /b/src/$q; done
  echo "=== libg722"
  cd /b/src/libg722; for f in g722_encode g722_decode; do $H-gcc -O2 -I. -c $f.c -o $f.o; done
  rm -f $P/lib/libg722.a; $H-ar rcs $P/lib/libg722.a g722_encode.o g722_decode.o; cp g722*.h $P/include/
  echo "=== opus"
  log opus cmake -S /b/src/opus -B /b/opus $C -DOPUS_BUILD_PROGRAMS=OFF -DOPUS_BUILD_TESTING=OFF -DOPUS_BUILD_SHARED_LIBRARY=OFF
  log opus cmake --build /b/opus; log opus cmake --install /b/opus
  echo "=== re"          # FD_SETSIZE wie in build.ps1
  log re cmake -S /b/src/re -B /b/re $C -DCMAKE_C_FLAGS=-DFD_SETSIZE=1024 -DLIBRE_BUILD_SHARED=OFF -DLIBRE_BUILD_STATIC=ON -DUSE_OPENSSL=ON -DUSE_MBEDTLS=OFF
  log re cmake --build /b/re --target re; log re cmake --install /b/re
  echo "=== baresip"
  log baresip cmake -S /b/src/baresip -B /b/baresip $C -DSTATIC=ON "-DMODULES=g711;libg722;opus;srtp;wasapi" -DUSE_OPENSSL=ON \
    -DRE_INCLUDE_DIR=$P/include/re -DRE_LIBRARY=$P/lib/libre.a -DLIBG722_INCLUDE_DIR=$P/include -DLIBG722_LIBRARY=$P/lib/libg722.a \
    -DOPUS_INCLUDE_DIR=$P/include -DOPUS_LIBRARY=$P/lib/libopus.a
  log baresip cmake --build /b/baresip --target baresip
  echo "$stand" > /b/stand
fi
echo "=== Telrise Softphone (Build $NR, $HASH)"
rm -rf /b/app
log app cmake -S /s/windows -B /b/app -G Ninja -DCMAKE_TOOLCHAIN_FILE=/b/tc.cmake -DCMAKE_BUILD_TYPE=Release -DOPENSSL_ROOT_DIR=$P \
  -DTELRISE_DEPS=/b -Dre_DIR=/b/src/re/cmake -DTELRISE_BUILD_NUMBER="$NR" -DTELRISE_BUILD_HASH="$HASH"
log app2 cmake --build /b/app -- -k 0
$H-strip /b/app/Telrise.exe
cp /b/app/Telrise.exe /b/app/cacert.pem /out/
echo "--- DLLs"; $H-objdump -p /out/Telrise.exe | grep "DLL Name" | sort -u
