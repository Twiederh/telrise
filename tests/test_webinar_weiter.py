"""Webinar mit zwei Servern (konferenz/webinar.py): Browser am Server in Bereitschaft landen auf der Brücke des aktiven"""
import asyncio
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "konferenz"))
import webinar as W  # noqa: E402
from websockets.asyncio.client import connect  # noqa: E402

tmp = Path(tempfile.mkdtemp())
subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes", "-days", "2", "-subj", "/CN=sip2.example.net",
                "-addext", "subjectAltName=DNS:sip2.example.net", "-keyout", tmp / "k.pem", "-out", tmp / "c.pem"], check=True, capture_output=True)
os.environ["SSL_CERT_FILE"] = str(tmp / "c.pem")


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


def port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Bruecke:
    def __init__(self):
        self.einstellungen = {"800": {"webinar": {"name": "Probe", "gast": "gast", "praesentatoren": [{"name": "Anna", "code": "anna"}]}}}
        self.raeume, self.da, self.meldungen = {}, [], []
        self.port = port()
        self.web = W.Dienst(self, lambda fn: fn(), self.port, 50, self.meldungen.append)

    def web_kommt(self, v):
        self.da.append(v)

    def web_geht(self, v):
        self.da.remove(v)


haupt, zweit = Bruecke(), Bruecke()
tls_port = port()


async def tls():
    """steht für Traefik des Zweitservers"""
    import ssl
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(tmp / "c.pem", tmp / "k.pem")

    async def einer(lesen, schreiben):
        l2, s2 = await asyncio.open_connection("127.0.0.1", zweit.port)

        async def kopieren(a, b):
            try:
                while d := await a.read(65536):
                    b.write(d)
                    await b.drain()
            except OSError:
                pass
            b.close()
        await asyncio.gather(kopieren(lesen, s2), kopieren(l2, schreiben))
    return await asyncio.start_server(einer, "127.0.0.1", tls_port, ssl=ctx)


async def gast(code="gast"):
    ws = await connect(f"ws://127.0.0.1:{haupt.port}{W.PFAD_WS}", proxy=None)
    await ws.send(json.dumps({"code": code, "name": "Eva"}))
    return ws, json.loads(await asyncio.wait_for(ws.recv(), 8))


async def ruhe(bedingung):
    ende = time.monotonic() + 5
    while not bedingung() and time.monotonic() < ende:
        await asyncio.sleep(0.05)
    return bedingung()


async def lauf():
    server = await tls()
    ziel = {"host": "127.0.0.1", "name": "sip2.example.net", "port": tls_port}
    a, m = await gast()
    check(m["typ"] == "hallo" and len(haupt.da) == 1 and not zweit.da, "Hauptserver aktiv: Browser bleibt hier")
    await a.close()
    haupt.web.weiter = ziel
    b, m = await gast("anna")
    check(m["typ"] == "hallo" and m["rolle"] == "praesentator" and len(zweit.da) == 1 and not haupt.da, "Zweitserver aktiv: Browser dort im Raum")
    v = zweit.da[0]
    v.medien(W.SCHLUESSEL, b"x" * 200_000)
    d = await asyncio.wait_for(b.recv(), 5)
    check(isinstance(d, bytes) and d[0] == W.SCHLUESSEL and len(d) == 200_001, "Bild kommt unverändert zurück")
    empfangen = []
    v.t = SimpleNamespace(ton=empfangen.append, bild=lambda *x: None)
    await b.send(bytes([W.TON]) + b"ab" * 160)
    check(await ruhe(lambda: empfangen == [b"ab" * 160]), "Ton geht unverändert hinaus")
    haupt.web.weiter = None
    c, _ = await gast()
    check(len(zweit.da) == 2 and not haupt.da, "Hauptserver wieder aktiv: laufendes Webinar bleibt beim Zweitserver")
    await b.close()
    await c.close()
    check(await ruhe(lambda: not zweit.da and not haupt.web.gereicht), "nach dem Ende ist nichts mehr offen")
    e, _ = await gast()
    check(len(haupt.da) == 1, "danach wieder hier")
    await e.close()
    haupt.web.weiter, haupt.raeume["800"] = ziel, object()
    f, _ = await gast()
    check(len(haupt.da) == 1 and not zweit.da, "läuft das Webinar hier, bleiben auch neue Browser hier")
    await f.close()
    haupt.raeume.clear()
    zweit.web.weiter = {"host": "127.0.0.1", "name": "sip2.example.net", "port": 1}
    g, m = await gast()
    check(m["typ"] == "hallo" and len(zweit.da) == 1, "keine Schleife, wenn beide weiterreichen wollen")
    v = zweit.da[0]
    v.schliessen()
    check(await ruhe(lambda: g.close_code is not None), "schließt der andere, schließt sich auch der Browser")
    haupt.web.weiter = {**ziel, "name": "falsch.example.net"}
    h, m = await gast()
    check(m["typ"] == "hallo" and len(haupt.da) == 1 and any("nicht erreichbar" in x for x in haupt.meldungen), "falsches Zertifikat: Browser bleibt hier")
    await h.close()
    server.close()

time.sleep(0.5)
asyncio.run(lauf())
print("ok")
