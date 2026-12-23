#!/bin/zsh
# Prüft kamailio/kamailio.cfg.template (Arbeitskopie) im laufenden Container telrise-kamailio auf telrise-server,
# ohne ihn neu zu starten: Kopie von entrypoint.sh rendert nach /tmp/k.cfg (DB-Kopie in /tmp/kdb), dann kamailio -c.
# Aufruf: zsh .claude/skills/telrise-phone/scripts/kamailio-check.sh   (aus ~/Projekte/telrise)
set -eu
cd "${0:A:h}/../../../.."
HOST=admin@192.168.10.110
T=$(mktemp -d)
sed -e 's|^DBDIR="\$DATA/db"|DBDIR="/tmp/kdb"; mkdir -p /tmp/kdb; cp -a "$DATA/db/." /tmp/kdb/|' \
    -e 's|/usr/local/bin/passwd2htable.py|/tmp/p2h.py|g' \
    -e 's|/usr/local/share/kamailio/kamailio.cfg.template|/tmp/t.template|' \
    -e 's|/run/kamailio/kamailio.cfg|/tmp/k.cfg|g' kamailio/entrypoint.sh > $T/ep.sh
scp -q $T/ep.sh kamailio/kamailio.cfg.template kamailio/passwd2htable.py $HOST:/tmp/
rm -rf $T
ssh $HOST 'cd /tmp && docker cp ep.sh telrise-kamailio:/tmp/ep.sh && docker cp kamailio.cfg.template telrise-kamailio:/tmp/t.template \
  && docker cp passwd2htable.py telrise-kamailio:/tmp/p2h.py && docker exec telrise-kamailio sh /tmp/ep.sh check > /tmp/chk.txt 2>&1; rc=$?
  grep -iE "error|config file ok|\\$\\{" /tmp/chk.txt | head -20; echo rc=$rc
  docker exec -u 0 telrise-kamailio rm -rf /tmp/ep.sh /tmp/t.template /tmp/p2h.py /tmp/k.cfg /tmp/kdb
  rm -f /tmp/ep.sh /tmp/kamailio.cfg.template /tmp/passwd2htable.py /tmp/chk.txt'
