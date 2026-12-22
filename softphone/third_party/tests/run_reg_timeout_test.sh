#!/bin/zsh
# Abmelden während einer unbeantworteten Anmeldung: darf nach dem Zeitablauf nicht abstürzen (etwa 40 s).
set -eu
cd "${0:A:h}/.."
P=build/macos/prefix
T=$(mktemp -d)
D=($(grep -ohE "\-D[A-Za-z0-9_=]+" build/macos/re/CMakeFiles/re-objs.dir/flags.make | sort -u))
xcrun clang -g -fsanitize=address $D -Isrc/re/include tests/test_reg_timeout.c src/re/src/sipreg/reg.c \
  $P/lib/libre.a $P/lib/libssl.a $P/lib/libcrypto.a -framework CoreFoundation \
  -framework SystemConfiguration -framework Security -lz -lresolv -o $T/test
$T/test
