#!/usr/bin/env python3
"""Weg von einem vorhandenen Traefik (Docker-Netz) in den Tunnel des Rand-Proxys, nur Standardbibliothek
(Portainer-Stack installation/docker-compose.rand.portainer.yml).

Der Tunnel liegt im Host-Netz, und wg.sh leitet von Docker-Netzen nichts hinein weiter (soll so bleiben). Deshalb zwei
Prozesse mit einem Unix-Socket in einem gemeinsamen Volume:
  rand_weg.py aussen   im Netz von Traefik: TCP 8080 → Socket
                       und TCP 8081 → Socket des Dienstes zeuge (rand_zeuge.py)
                       und TCP 8082 → Socket zur Videobrücke (Webinar im Browser)
  rand_weg.py innen    im Host-Netz: Sockets → <zentrale_wg_ip>:8091 und :8098 (aus standort.json, Ziel sonst nirgends einstellbar)
Reicht nur Bytes durch. X-Forwarded-For/-Proto setzt Traefik, was erlaubt ist, entscheidet telrise (TunnelWeg).
"""
import asyncio
import ipaddress
import json
import os
import signal
import sys

SOCKET = os.environ.get("WEG_SOCKET", "/weg/rand.sock")
ZEUGE = os.path.join(os.path.dirname(SOCKET), "zeuge.sock")
WEBINAR = os.path.join(os.path.dirname(SOCKET), "webinar.sock")
STANDORT = os.path.join(os.environ.get("WG_DATA", "/data/wg"), "standort.json")
PORT = 8091                                  # standort_proxy.TUNNEL_WEB_PORT
KONFERENZ_PORT = 8098                        # wie wg.sh
AUSSEN_PORT = 8080
ZEUGE_PORT = 8081
WEBINAR_PORT = 8082


def zentrale() -> str:
    with open(STANDORT, encoding="utf-8") as f:
        d = json.load(f)
    if not d.get("token"):                   # Kopplung läuft noch
        raise ValueError("nicht gekoppelt")
    return str(ipaddress.IPv4Address(d["zentrale_wg_ip"]))


async def kopieren(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
    while daten := await r.read(65536):
        w.write(daten)
        await w.drain()
    if w.can_write_eof():
        w.write_eof()


def weiter(verbinden):
    async def bedienen(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        zw = None
        try:
            zr, zw = await asyncio.wait_for(verbinden(), 10)
            async with asyncio.TaskGroup() as g:
                g.create_task(kopieren(r, zw))
                g.create_task(kopieren(zr, w))
        except (OSError, ValueError, KeyError, AttributeError, TimeoutError, ExceptionGroup):
            pass                             # Traefik antwortet mit 502
        finally:
            for x in (w, zw):
                if x is not None:
                    x.close()
    return bedienen


async def main(rolle: str) -> None:
    weitere = []
    if rolle == "innen":
        for s in (SOCKET, WEBINAR):
            if os.path.exists(s):
                os.unlink(s)
        server = await asyncio.start_unix_server(weiter(lambda: asyncio.open_connection(zentrale(), PORT)), SOCKET)
        os.chmod(SOCKET, 0o600)
        weitere.append(await asyncio.start_unix_server(weiter(lambda: asyncio.open_connection(zentrale(), KONFERENZ_PORT)), WEBINAR))
        os.chmod(WEBINAR, 0o600)
    else:
        server = await asyncio.start_server(weiter(lambda: asyncio.open_unix_connection(SOCKET)), "0.0.0.0", AUSSEN_PORT)
        weitere.append(await asyncio.start_server(weiter(lambda: asyncio.open_unix_connection(ZEUGE)), "0.0.0.0", ZEUGE_PORT))
        weitere.append(await asyncio.start_server(weiter(lambda: asyncio.open_unix_connection(WEBINAR)), "0.0.0.0", WEBINAR_PORT))
    print(f"rand_weg: {rolle} bereit", flush=True)
    ende = asyncio.Event()
    for s in (signal.SIGTERM, signal.SIGINT):     # als PID 1 sonst ohne Wirkung
        asyncio.get_running_loop().add_signal_handler(s, ende.set)
    await ende.wait()
    server.close()
    for s in weitere:
        s.close()


if __name__ == "__main__":
    if sys.argv[1:] not in (["innen"], ["aussen"]):
        sys.exit("Aufruf: rand_weg.py innen|aussen")
    asyncio.run(main(sys.argv[1]))
