#!/usr/bin/env python3
"""Attrappe aller Dienste des Rand-Proxys für tests/rand/update.sh: wg meldet Abrufe (abruf.ok, außer bei HALT), Kamailio
zustand.json, rtpengine beantwortet „list“ (Gespräch, solange CALLS da ist). Version c… ist kaputt: Kamailio endet."""
import json
import os
import signal
import socket
import sys
import threading
import time
from pathlib import Path

signal.signal(signal.SIGTERM, lambda *a: sys.exit(0))
wg, e = Path("/data/wg"), os.environ


def ng():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 2223))
    while True:
        d, a = s.recvfrom(65535)
        kopf = d.split(b" ")[0]
        s.sendto(kopf + (b" d5:callsl4:abcde6:result2:oke" if (wg / "CALLS").exists() else b" d5:callsle6:result2:oke"), a)


if e.get("RTPENGINE_ROLLE"):
    threading.Thread(target=ng, daemon=True).start()
while True:
    if "wg.sh" in sys.argv[0] and not (wg / "HALT").exists():
        (wg / "abruf.ok").touch()
    if e.get("KAMAILIO_ROLLE"):
        if e.get("VERSION", "").startswith("c"):
            sys.exit(1)
        p = Path("/data/zustand/zustand.json")
        p.with_suffix(".t").write_text(json.dumps({"zeit": int(time.time())}))
        p.with_suffix(".t").replace(p)
    time.sleep(1)
