#!/bin/sh
# Alle Python-Tests in einem Container, ohne Netz.
#   tests/run.sh                  alle tests/test_*.py
#   tests/run.sh test_db          nur diese
cd "$(dirname "$0")/.." || exit 1
IMG=telrise-tests
docker build -q -t "$IMG" -f tests/Dockerfile . >/dev/null || { echo "Testimage lässt sich nicht bauen"; exit 1; }

[ $# -gt 0 ] || set -- $(ls tests/test_*.py)
fail=0
for t in "$@"; do
    t=$(basename "$t" .py)
    # jede Datei im eigenen Container: gemeinsame Ordner unter /tmp beeinflussen sich sonst
    if out=$(docker run --rm --network none -v "$PWD:/app:ro" \
            -e PYTHONPATH=/app -e TELRISE_DEMO=true -e PYTHONDONTWRITEBYTECODE=1 -e TELRISE_GERAETEPRUEFUNG=protokoll \
            "$IMG" python "tests/$t.py" 2>&1); then
        echo "ok      $t"
    else
        echo "FEHLER  $t"
        echo "$out" | tail -20 | sed 's/^/        /'
        fail=1
    fi
done
exit $fail
