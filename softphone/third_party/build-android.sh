#!/bin/zsh
# Baut libre (re), libg722, opus, OpenSSL und baresip statisch für Android (NDK) und die C-Schicht
# telrisesip/ als libtelrisesip.a. Gegenstück zu build.sh (Apple); Quellen kommen aus third_party/fetch.sh.
#
#   zsh third_party/build-android.sh                  arm64-v8a (Standard)
#   ABI=x86_64 zsh third_party/build-android.sh       Emulator
#
# Voraussetzung: Android-SDK mit NDK 27.2.12479018 und CMake 3.22.1 unter ~/Library/Android/sdk
#   (oder ANDROID_SDK_ROOT / ANDROID_NDK_HOME setzen).
# Ergebnis: third_party/build/android/<abi>/libtelrisesip.a (Video-Teil über telrisevideo_stub.c)
set -eu
cd "${0:A:h}"
TP=$PWD
SRC=$TP/src
ABI=${ABI:-arm64-v8a}
API=26
SDK=${ANDROID_SDK_ROOT:-$HOME/Library/Android/sdk}
NDK=${ANDROID_NDK_HOME:-$SDK/ndk/27.2.12479018}
CMAKE_BIN=$SDK/cmake/3.22.1/bin
[ -x $CMAKE_BIN/cmake ] || CMAKE_BIN=$(dirname $(command -v cmake))
TOOLCHAIN=$NDK/build/cmake/android.toolchain.cmake
TCBIN=$NDK/toolchains/llvm/prebuilt/darwin-x86_64/bin
JOBS=$(sysctl -n hw.ncpu)
OUT=$TP/build/android/$ABI
P=$OUT/prefix
B=$OUT
export PATH=$CMAKE_BIN:$TCBIN:$PATH

case $ABI in
  arm64-v8a)   OSSL=android-arm64;  TRIPLE=aarch64-linux-android ;;
  x86_64)      OSSL=android-x86_64; TRIPLE=x86_64-linux-android ;;
  *) echo "FEHLER: ABI $ABI nicht unterstützt"; exit 1 ;;
esac

for d in re baresip libg722 opus openssl; do
  [ -d "$SRC/$d" ] || { echo "FEHLER: $SRC/$d fehlt – erst third_party/fetch.sh"; exit 1; }
done
[ -f $TOOLCHAIN ] || { echo "FEHLER: NDK nicht gefunden ($NDK)"; exit 1; }

mkdir -p $P/lib $P/include $B
rm -rf $B/re $B/baresip $B/opus $B/telrisesip.o $B/telrisevideo_stub.o
echo "=== android $ABI (API $API, NDK $(basename $NDK))"

common=(-G "Unix Makefiles" -DCMAKE_BUILD_TYPE=Release
  -DCMAKE_TOOLCHAIN_FILE=$TOOLCHAIN -DANDROID_ABI=$ABI -DANDROID_PLATFORM=android-$API
  -DANDROID_STL=none -DCMAKE_INSTALL_PREFIX=$P -DCMAKE_PREFIX_PATH=$P -DCMAKE_FIND_ROOT_PATH=$P
  -DCMAKE_POSITION_INDEPENDENT_CODE=ON
  -DCMAKE_CXX_FLAGS="-isystem $NDK/toolchains/llvm/prebuilt/darwin-x86_64/sysroot/usr/include/c++/v1"
  -DCMAKE_HAVE_LIBC_PTHREAD=1 -DCMAKE_HAVE_PTHREAD_H=1 -DCMAKE_THREAD_LIBS_INIT=)  # Bionic: pthread in libc
CC=$TCBIN/${TRIPLE}${API}-clang

# libg722: zwei C-Dateien
mkdir -p $B/g722
for f in g722_encode g722_decode; do
  $CC -O2 -fPIC -I$SRC/libg722 -c $SRC/libg722/$f.c -o $B/g722/$f.o
done
$TCBIN/llvm-ar rcs $P/lib/libg722.a $B/g722/*.o
cp $SRC/libg722/g722*.h $P/include/

# libopus
cmake -S $SRC/opus -B $B/opus ${common[@]} -DOPUS_BUILD_PROGRAMS=OFF -DOPUS_BUILD_TESTING=OFF \
  -DOPUS_BUILD_SHARED_LIBRARY=OFF > $B/opus.log 2>&1 || { tail -30 $B/opus.log; exit 1; }
cmake --build $B/opus -j $JOBS >> $B/opus.log 2>&1 || { grep -E "error" $B/opus.log | head -20; exit 1; }
cmake --install $B/opus >> $B/opus.log 2>&1

# OpenSSL (statisch, nur Bibliotheken); bleibt bestehen, solange libcrypto.a da ist (OPENSSL_REBUILD=1 erzwingt)
if [ ! -f $P/lib/libcrypto.a ] || [ -n "${OPENSSL_REBUILD:-}" ]; then
OSSLDIR=$B/openssl-build
rm -rf $OSSLDIR && mkdir -p $OSSLDIR
( cd $OSSLDIR && \
  ANDROID_NDK_ROOT=$NDK PATH=$TCBIN:$PATH $SRC/openssl/Configure $OSSL -D__ANDROID_API__=$API \
    --prefix=$P --libdir=lib no-shared no-tests no-apps no-docs no-module no-legacy no-engine \
    no-dso no-ui-console no-quic > ../openssl.log 2>&1 && \
  make -j $JOBS build_libs >> ../openssl.log 2>&1 && make install_dev >> ../openssl.log 2>&1 ) \
  || { tail -30 $B/openssl.log; exit 1; }

fi

# libre mit OpenSSL
cmake -S $SRC/re -B $B/re ${common[@]} -DLIBRE_BUILD_SHARED=OFF -DLIBRE_BUILD_STATIC=ON \
  -DUSE_OPENSSL=ON -DUSE_MBEDTLS=OFF \
  -DOPENSSL_ROOT_DIR=$P -DOPENSSL_INCLUDE_DIR=$P/include -DOPENSSL_CRYPTO_LIBRARY=$P/lib/libcrypto.a \
  -DOPENSSL_SSL_LIBRARY=$P/lib/libssl.a -DOPENSSL_USE_STATIC_LIBS=ON \
  > $B/re.log 2>&1 || { tail -30 $B/re.log; exit 1; }
cmake --build $B/re -j $JOBS >> $B/re.log 2>&1 || { grep -E "error" $B/re.log | head -20; exit 1; }
cmake --install $B/re >> $B/re.log 2>&1

# baresip statisch; Audio über OpenSL ES (Android-Modul "opensles")
mods="g711;libg722;opus;srtp;opensles"
cmake -S $SRC/baresip -B $B/baresip ${common[@]} -DSTATIC=ON -DMODULES="$mods" -DUSE_OPENSSL=ON \
  -DLIBG722_INCLUDE_DIR=$P/include -DLIBG722_LIBRARY=$P/lib/libg722.a \
  -DRE_INCLUDE_DIR=$P/include/re -DRE_LIBRARY=$P/lib/libre.a \
  -DOPUS_INCLUDE_DIR=$P/include -DOPUS_LIBRARY=$P/lib/libopus.a \
  -DOPENSSL_ROOT_DIR=$P -DOPENSSL_INCLUDE_DIR=$P/include -DOPENSSL_CRYPTO_LIBRARY=$P/lib/libcrypto.a \
  -DOPENSSL_SSL_LIBRARY=$P/lib/libssl.a -DOPENSSL_USE_STATIC_LIBS=ON > $B/baresip.log 2>&1 \
  || { tail -30 $B/baresip.log; exit 1; }
grep -E "MODULES_DETECTED" $B/baresip.log || true
cmake --build $B/baresip -j $JOBS --target baresip >> $B/baresip.log 2>&1 \
  || { grep -E "error" $B/baresip.log | head -20; exit 1; }

# Definitionen von libre (wie build.sh): die C-Schicht muss dieselben Strukturen sehen
redefs=(${=$(sed -n 's/^C_DEFINES = //p' $B/re/CMakeFiles/re-objs.dir/flags.make | tr ' ' '\n' | grep -v '"')})

# C-Schicht; Android hat keine Videoschicht, daher der Stub (wie unter Windows)
$CC -O2 -fPIC -std=c11 -I$P/include/re -I$P/include -I$SRC/baresip/include ${redefs[@]} \
  -c $TP/telrisesip/telrisesip.c -o $B/telrisesip.o
$CC -O2 -fPIC -I$P/include/re -I$P/include -I$SRC/baresip/include -I$TP/telrisesip ${redefs[@]} \
  -c $TP/telrisesip/telrisevideo_stub.c -o $B/telrisevideo_stub.o

# alles in eine statische Bibliothek
libs=($B/baresip/libbaresip.a $P/lib/libre.a $P/lib/libg722.a \
  $P/lib/libopus.a $P/lib/libssl.a $P/lib/libcrypto.a)
libs+=($(find $B/baresip/modules -name '*.a'))
# MRI-Skript: Archive zusammenführen (ADDLIB), Objekte einzeln (ADDMOD)
{
  echo "CREATE $B/libtelrisesip.a"
  for o in $B/telrisesip.o $B/telrisevideo_stub.o; do echo "ADDMOD $o"; done
  for a in $libs; do echo "ADDLIB $a"; done
  echo "SAVE"
  echo "END"
} > $B/merge.mri
$TCBIN/llvm-ar -M < $B/merge.mri
echo "fertig: $B/libtelrisesip.a ($(du -h $B/libtelrisesip.a | cut -f1))"
