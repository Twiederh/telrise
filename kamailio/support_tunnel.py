#!/usr/bin/env python3
"""Dienst support: WireGuard-Tunnel zum Support-Server, solange in Telrise ein Support-Zugang offen ist (support.py).

Läuft im eigenen Netz des Containers (NET_ADMIN, ohne Weiterleitung von Paketen): Durch den Tunnel ist nur TCP <eigene
Tunneladresse>:8080 erreichbar, das geht an telrise (WEB_ZIEL), und telrise verlangt dort das Geheimnis des Zugangs. Das
Netz der Anlage und der Server selbst sind durch den Tunnel nicht erreichbar.

Ordner SUPPORT_DIR (Unterordner support/ im Volume softphone): sitzung.json schreibt telrise, status.json dieser Dienst
({"id", "zeit", "handshake"} oder {"id", "zeit", "fehler"}). Fehlt sitzung.json, ist sie abgelaufen oder gehört sie zu einem
neuen Zugang, endet der Dienst mit 0. Nur Standardbibliothek."""
import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ORDNER = Path(os.environ.get("SUPPORT_DIR", "/support"))
ZIEL, _, ZIEL_PORT = os.environ.get("WEB_ZIEL", "").partition(":")
SCHNITT, PORT, TAKT = "support0", 8080, 2


def log(*a) -> None:
    print("support:", *a, flush=True)


def lauf(*args, eingabe=None) -> str:
    r = subprocess.run(args, input=eingabe, capture_output=True, text=True, timeout=15)
    if r.returncode:
        raise RuntimeError(f"{args[0]} {args[1]}: {r.stderr.strip()[:200]}")
    return r.stdout.strip()


def sitzung():
    try:
        s = json.loads((ORDNER / "sitzung.json").read_text("utf-8"))
        return s if s["bis"] > time.time() else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def melden(s, **werte) -> None:
    tmp = ORDNER / ".status.tmp"
    tmp.write_text(json.dumps({"id": s["id"], "zeit": int(time.time()), **werte}))
    tmp.chmod(0o644)
    tmp.replace(ORDNER / "status.json")


def endpunkt_setzen(s) -> None:
    lauf("wg", "set", SCHNITT, "peer", s["server_pub"], "endpoint", s["endpunkt"])


def aufbauen(s) -> None:
    subprocess.run(["ip", "link", "del", SCHNITT], capture_output=True)
    lauf("ip", "link", "add", SCHNITT, "type", "wireguard")
    lauf("wg", "set", SCHNITT, "private-key", "/dev/stdin", "peer", s["server_pub"], "allowed-ips", s["server_ip"] + "/32",
         "persistent-keepalive", "25", eingabe=s["schluessel"])
    endpunkt_setzen(s)
    lauf("ip", "addr", "add", s["ip"] + "/32", "dev", SCHNITT)
    lauf("ip", "link", "set", SCHNITT, "mtu", "1280", "up")
    lauf("ip", "route", "add", s["server_ip"] + "/32", "dev", SCHNITT)


async def verbinden(lesen, schreiben) -> None:
    async def pumpen(von, nach):
        try:
            while daten := await von.read(65536):
                nach.write(daten)
                await nach.drain()
            nach.write_eof()
        except OSError:
            nach.close()
    try:
        l2, s2 = await asyncio.wait_for(asyncio.open_connection(ZIEL, int(ZIEL_PORT)), 10)
    except (OSError, asyncio.TimeoutError):
        schreiben.close()
        return
    try:
        await asyncio.gather(pumpen(lesen, s2), pumpen(l2, schreiben))
    finally:
        s2.close()
        schreiben.close()


async def betrieb(s) -> None:
    await asyncio.start_server(verbinden, s["ip"], PORT)
    log(f"Tunnel zu {s['endpunkt']} angelegt, eigene Adresse {s['ip']}")
    beginn, aufgeloest, steht = time.time(), time.time(), False
    while (jetzt := sitzung()) and jetzt["id"] == s["id"]:
        teile = lauf("wg", "show", SCHNITT, "latest-handshakes").split()
        hs = int(teile[1]) if len(teile) > 1 else 0
        if bool(hs) != steht:
            steht = bool(hs)
            log("Tunnel steht")
        melden(s, handshake=hs)
        if time.time() - max(hs, beginn) > 180 and time.time() - aufgeloest > 60:      # Adresse des Servers geändert?
            aufgeloest = time.time()
            try:
                endpunkt_setzen(s)
            except (RuntimeError, subprocess.SubprocessError) as f:
                log(f)
        await asyncio.sleep(TAKT)


def main() -> None:
    s = sitzung()
    if not s:
        log("kein Support-Zugang offen, Dienst ruht")
        return
    try:
        aufbauen(s)
    except (RuntimeError, OSError, subprocess.SubprocessError) as f:
        log("Tunnel nicht aufgebaut:", f)
        melden(s, fehler=str(f))
        return                              # kein Neustart in der Schleife, telrise zeigt den Grund
    asyncio.run(betrieb(s))
    log("Support-Zugang beendet")


if __name__ == "__main__":
    import signal
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    main()
