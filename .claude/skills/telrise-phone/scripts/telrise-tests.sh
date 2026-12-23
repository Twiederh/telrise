#!/bin/zsh
# Führt Python-Tests von telrise im Container telrise auf telrise-server aus (dort gibt es flask, cryptography …).
# Aufruf: zsh .claude/skills/telrise-phone/scripts/telrise-tests.sh tests/test_phoneapp.py [weitere Tests]
# test_phoneapp.py: Zeilen 54–65 (Relay-Teil, braucht aiohttp/httpx/jwt) werden vorher entfernt.
set -eu
cd "${0:A:h}/../../../.."
HOST=admin@192.168.10.110
TESTS=("${@:-tests/test_phoneapp.py}")
T=$(mktemp -d)
git ls-files -z '*.py' 'static/*' 'templates/*' 'tests/*' | tar --null -T - -czf $T/t.tgz
scp -q $T/t.tgz $HOST:/tmp/t.tgz; rm -rf $T
for t in $TESTS; do
  ssh $HOST "docker exec telrise sh -c 'rm -rf /tmp/tt; mkdir -p /tmp/tt' && docker cp /tmp/t.tgz telrise:/tmp/tt/t.tgz && \
    docker exec -w /tmp/tt telrise sh -c 'tar xzf t.tgz 2>/dev/null; [ $t = tests/test_phoneapp.py ] && sed -i \"54,65d\" $t; \
    env -i PATH=\$PATH HOME=/tmp/tt PYTHONPATH=/tmp/tt python3 $t > out.txt 2>&1; echo \"$t rc=\$?\"; grep -E \"✗|Traceback|Error\" out.txt | head; tail -2 out.txt'"
done
ssh $HOST 'docker exec -u 0 telrise rm -rf /tmp/tt; rm -f /tmp/t.tgz'
