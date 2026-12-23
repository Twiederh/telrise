#!/bin/sh
# Prüft chat_logik.h ohne Windows/MSVC (nur Standardbibliothek und json.cpp).
set -e
cd "$(dirname "$0")"
OUT="${TMPDIR:-/tmp}/chat_logik_test.$$"
trap 'rm -f "$OUT"' EXIT
${CXX:-clang++} -std=c++20 -Wall -Wextra -I../src chat_logik_test.cpp ../src/json.cpp ../src/sprache.cpp -o "$OUT"
"$OUT"
