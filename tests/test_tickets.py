"""Support-Tickets: Telrise (support_tickets.py) gegen den Support-Server (push-relay/tickets.py), Pocket ID nachgebaut.

Zum Ansehen im Browser (8095 Support-Server, 8194 Pocket ID, 8096 Telrise ohne Asterisk; Anlage „Muster GmbH“ wartet auf Freigabe):
  docker run --rm -p 127.0.0.1:8095:8095 -p 127.0.0.1:8194:8194 -p 127.0.0.1:8096:8096 -v "$PWD:/app:ro" -e PYTHONPATH=/app \\
    telrise-tests python tests/test_tickets.py --zeigen
"""
import asyncio, io, json, os, re, subprocess, sys, tempfile, threading, time
from pathlib import Path

ZEIGEN = "--zeigen" in sys.argv
TMP = Path(tempfile.mkdtemp())
os.environ.update(SUPPORT_HTTP_ERLAUBT="1", TELRISE_VERSION="9.9.9", IMAGE_TAG="abcdef1234567890")
sys.path.insert(0, os.path.dirname(__file__))
import test_relay_oberflaeche as o      # setzt den Suchpfad auf push-relay
import httpx
from aiohttp import web
import importlib.util


def laden(name, pfad):                  # support.py gibt es zweimal: Telrise und Support-Server
    spec = importlib.util.spec_from_file_location(name, pfad)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


WURZEL = Path(__file__).resolve().parent.parent
server = laden("support_server", WURZEL / "push-relay" / "support.py")
sys.modules.pop("support", None)
sys.path.insert(0, str(WURZEL))
sys.modules["support"] = laden("support", WURZEL / "support.py")
import support_tickets
import tickets as tk_modul
from geheim import Geheim

fehler = 0
PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 2000


def check(ok, was):
    global fehler
    print(("ok    " if ok else "FEHLT ") + was)
    fehler += not ok


class Agent:
    def aufruf(self, methode, pfad, daten=None, zeitlimit=5):
        if pfad.startswith("/protokoll/"):
            return {"text": "web-1 | Anruf von 0301234567\nAuthorization: Bearer abcdefghijklmnop\npassword=supergeheim1\na=crypto:1 AES_CM_128_HMAC_SHA1_80 inline:QUJDREVG\n"}
        return {"version": "abcdef", "dienste": [], "token": "nichtzeigen"}


class Db(dict):
    def put(self, k, v):
        self[k] = json.loads(json.dumps(v))


def telrise(url):
    from flask import Flask
    os.environ["SUPPORT_URL"] = url
    app = Flask("t")
    app.config["ANGEMELDET"] = lambda: {"name": "Anna"}
    db = Db()
    support_tickets.register(app, Agent(), db, Geheim(TMP / f"k{time.time_ns()}"))
    return app.test_client(), db


async def start(port=0, host="127.0.0.1"):
    idp = o.Anbieter()
    await idp.start(8194 if ZEIGEN else 0, host)
    class T:
        pub = "x"
        def steht(self, z): return False
    zug = server.Zugaenge(TMP / "z.json")
    tk = tk_modul.Tickets(TMP)
    runner = None
    import socket
    if not port:
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]
    e = server.Einstellungen(public_url=f"http://localhost:{port}", issuer=idp.url, client_id="push", client_secret="geheim")
    app = server.app_bauen(e, zug, T(), "localhost:1", ["127.0.0.0/8"], tk)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    await web.TCPSite(runner, host, port).start()
    return idp, tk, e.public_url


FENSTER = {"Sec-Fetch-Dest": "document", "Sec-Fetch-Mode": "navigate"}


async def pruefen():
    idp, tk, url = await start()
    mails = []
    tk_modul.Post._los = lambda self, an, b, t: mails.append((an, b))
    c, db = telrise(url)
    ruf = lambda m, p, **k: asyncio.to_thread(lambda: getattr(c, m)(p, **k))
    an = lambda **d: dict(data={"daten": json.dumps(d.pop("daten")), **d}, content_type="multipart/form-data")

    r = (await ruf("get", "/api/tickets")).json
    check(r["moeglich"] and r["zustand"] == "" and not r["tickets"], "vor der Anmeldung: nichts, auch keine Anfrage nach draußen")
    r = await ruf("post", "/api/tickets/anmelden", json={"name": "Muster GmbH", "mail": "kaputt"})
    check(r.status_code == 400 and "E-Mail" in r.json["error"], "falsche E-Mail-Adresse abgelehnt")
    r = await ruf("post", "/api/tickets/anmelden", json={"name": "Muster GmbH", "mail": "a@example.com"})
    check(r.json.get("zustand") == "neu", "Anmeldung wartet auf Freigabe")
    check("cst1" not in json.dumps(db), "Schlüssel nur verschlüsselt in der Datenbank")
    r = await ruf("post", "/api/tickets", **an(daten={"betreff": "x", "text": "y"}))
    check(r.status_code == 403, "ohne Freigabe kein Ticket")

    async with httpx.AsyncClient(base_url=url, follow_redirects=True) as s:
        K = {"X-Telrise-Request": "1"}
        check((await s.get("/_support/tickets", headers=K)).status_code == 401, "Support ohne Anmeldung: 401")
        seite = await s.get("/_support/auth/start", headers=FENSTER)
        m = re.search(r'const SEITE = "([\w-]+)"', seite.text)
        check(bool(m), "Seitenschlüssel im geöffneten Fenster")
        check('const SEITE = ""' in (await s.get("/_support/", headers={"Sec-Fetch-Dest": "empty", "Sec-Fetch-Mode": "cors"})).text
              and 'const SEITE = ""' in (await s.get("/_support/")).text
              and 'const SEITE = ""' in (await s.get("/_support/", headers={**FENSTER, "Sec-Fetch-Dest": "iframe"})).text,
              "Skript und Rahmen bekommen keinen Seitenschlüssel")
        check(seite.headers["cross-origin-opener-policy"] == "same-origin", "Fenster ohne Verbindung zum öffnenden")
        check((await s.get("/_support/tickets", headers=K)).status_code == 403, "Sitzung allein reicht nicht für Tickets")
        K["X-Telrise-Seite"] = m[1]
        L = (await s.get("/_support/tickets", headers=K)).json()
        k = L["kunden"][0]
        check(k["name"] == "Muster GmbH" and k["zustand"] == "neu", "Support sieht die Anmeldung")
        await s.post(f"/_support/kunden/{k['id']}", json={"zustand": "frei"}, headers=K)
        check((await ruf("get", "/api/tickets?frisch=1")).json["zustand"] == "frei", "freigegeben")

        r = await ruf("post", "/api/tickets", **an(daten={"betreff": "Kein\nTon", "text": "<b>Hallo</b>", "art": "fehler", "protokolle": ["zustand", "web"]},
                                                   datei=[(io.BytesIO(PNG), "../bild.png"), (io.BytesIO(b"<script>"), "x.html")]))
        nr = r.json.get("nr")
        check(r.status_code == 200 and nr == 1, "Ticket angenommen")
        t = (await ruf("get", f"/api/tickets/{nr}")).json["ticket"]
        a = {x["name"]: x for x in t["beitraege"][0]["anhaenge"]}
        log = next(x for n, x in a.items() if n.startswith("telrise-protokolle"))
        check(t["betreff"] == "Kein Ton" and a["bild.png"]["typ"] == "image/png" and a["x.html"]["typ"] == "application/octet-stream", "Betreff, Dateinamen und Arten bereinigt")
        r = await s.get(f"/_support/anhang/{log['id']}", headers=K)
        check("0301234567" in r.text and not any(x in r.text for x in ("abcdefghijklmnop", "supergeheim1", "QUJDREVG", "nichtzeigen")), "Protokoll dabei, Geheimes geschwärzt")
        check(r.headers["content-disposition"] == "attachment", "Text wird nur heruntergeladen")
        r = await ruf("get", f"/api/tickets/anhang/{a['bild.png']['id']}")
        check(r.status_code == 200 and r.data == PNG and r.mimetype == "image/png", "Bild unverändert zurück")
        check((await s.get("/_support/tickets", headers=K)).json()["tickets"][0]["neu"] == 1, "beim Support als neu markiert")

        r = await s.post(f"/_support/tickets/{nr}", files=[("daten", (None, json.dumps({"text": "Bitte neu starten", "zustand": "wartet"})))], headers=K)
        check(r.status_code == 200, "Support antwortet")
        T = (await ruf("get", "/api/tickets?frisch=1")).json["tickets"][0]
        check(T["neu"] == 1 and T["zustand"] == "wartet", "Antwort in Telrise als neu")
        check(("a@example.com", "Antwort auf Ihr Telrise-Ticket #1") in mails and any("Kein Ton" in b for _, b in mails), "Mails an beide")
        # MCP: Schlüssel, Lesen ohne „gelesen“, Anhänge, Antworten nur mit Recht
        lese = (await s.post("/_support/schluessel", json={"name": "L"}, headers=K)).json()["neu"]
        voll = (await s.post("/_support/schluessel", json={"name": "A", "antworten": True}, headers=K)).json()["neu"]
        check((await s.get("/_support/schluessel", headers={"X-Telrise-Request": "1"})).status_code == 403 and lese not in (TMP / "tickets.db").read_bytes().decode("latin-1"),
              "MCP-Schlüssel: nur mit Seitenschlüssel, gespeichert nur der Prüfwert")
        async def mcp(schluessel, methode, **p):
            async with httpx.AsyncClient() as x:
                r = await x.post(url + "/_support/mcp", json={"jsonrpc": "2.0", "id": 1, "method": methode, "params": p}, headers={"Authorization": f"Bearer {schluessel}"})
            return r.json().get("result") if r.status_code == 200 else r.status_code
        werk = lambda sch, name, **a: mcp(sch, "tools/call", name=name, arguments=a)
        check(await mcp("tsup_" + "x" * 43, "tools/list") == 401 and await mcp("x", "ping") == 401, "MCP ohne gültigen Schlüssel: 401")
        check([w["name"] for w in (await mcp(lese, "tools/list"))["tools"]] == ["tickets", "ticket", "anhang", "anlagen", "anlage_lesen"] and len((await mcp(voll, "tools/list"))["tools"]) == 6, "MCP: Werkzeuge nach Recht")
        check("Kein Ton" in (await werk(lese, "tickets", zustand="alle"))["content"][0]["text"] and "Bitte neu starten" in (await werk(lese, "ticket", nr=nr))["content"][0]["text"], "MCP: Tickets lesen")
        x = (await werk(lese, "anhang", id=log["id"], suche="anruf"))["content"][0]["text"]
        check("0301234567" in x and "supergeheim" not in x and "password" not in x, "MCP: Protokoll mit Suche")
        check((await werk(lese, "anhang", id=a["bild.png"]["id"]))["content"][1]["type"] == "image", "MCP: Bild")
        check((await werk(lese, "anhang", id="../tickets.db"))["isError"] and (await werk(lese, "antworten", nr=nr, text="x"))["isError"], "MCP: fremder Pfad und Antworten ohne Recht abgelehnt")
        n = len(mails)
        await ruf("post", f"/api/tickets/{nr}", **an(daten={"text": "geht nicht"}))
        await werk(voll, "ticket", nr=nr)
        check(tk.liste()[0]["neu"] == 1, "MCP: Lesen lässt das Ticket ungelesen")
        await werk(voll, "antworten", nr=nr, text="Danke")
        b = tk.lesen(nr)["beitraege"][-1]
        check(b["text"] == "Danke" and b["name"] == "Test Person (KI-Assistent)" and tk.liste()[0]["zustand"] == "wartet" and len(mails) == n + 2, "MCP: antworten")
        check((await s.post("/_support/mcp", json={}, headers={"Origin": url, "Authorization": f"Bearer {voll}"})).status_code == 403, "MCP: nicht aus dem Browser")
        for x in (await s.get("/_support/schluessel", headers=K)).json()["schluessel"]:
            await s.delete(f"/_support/schluessel/{x['id']}", headers=K)
        check(await mcp(voll, "ping") == 401, "MCP: gelöschter Schlüssel gilt nicht mehr")

        await ruf("get", f"/api/tickets/{nr}")
        check(not (await ruf("get", "/api/tickets")).json["tickets"][0]["neu"], "nach dem Öffnen gelesen")

        fremd, _ = telrise(url)
        rf = lambda m, p, **k: asyncio.to_thread(lambda: getattr(fremd, m)(p, **k))
        await rf("post", "/api/tickets/anmelden", json={"name": "Andere", "mail": "b@example.com"})
        k2 = next(x for x in (await s.get("/_support/tickets", headers=K)).json()["kunden"] if x["name"] == "Andere")
        await s.post(f"/_support/kunden/{k2['id']}", json={"zustand": "frei"}, headers=K)
        check((await rf("get", f"/api/tickets/{nr}")).status_code == 404 and (await rf("get", f"/api/tickets/anhang/{log['id']}")).status_code == 404
              and (await rf("post", f"/api/tickets/{nr}", **an(daten={"text": "x"}))).status_code == 404, "fremde Tickets und Anhänge: 404")

        vorher = len(list(tk.ordner.iterdir()))
        r = await ruf("post", f"/api/tickets/{nr}", **an(daten={"text": "gross"}, datei=[(io.BytesIO(b"x" * (16 * 1024 * 1024)), "g.bin")]))
        check(r.status_code == 413 and len(list(tk.ordner.iterdir())) == vorher, "zu große Datei abgelehnt, nichts bleibt liegen")
        r = await ruf("post", f"/api/tickets/{nr}", **an(daten={"text": "", "zustand": "erledigt"}))
        check(r.status_code == 200 and tk.liste()[0]["zustand"] == "erledigt", "Kunde schließt das Ticket")
        tk.uhr = lambda: time.time() + 91 * 86400
        tk.aufraeumen()
        tk.uhr = time.time
        check(not list(tk.ordner.iterdir()) and len(tk.lesen(nr)["beitraege"]) == 4, "Anhänge nach 90 Tagen weg, Text bleibt")
        await s.delete(f"/_support/tickets/{nr}", headers=K)
        r = await ruf("get", f"/api/tickets/{nr}")
        check(r.status_code == 404 and r.json["weg"] and not (await ruf("get", "/api/tickets?frisch=1")).json["tickets"], "vom Support gelöscht: auch in Telrise weg")
        await s.delete(f"/_support/kunden/{k['id']}", headers=K)
        r = (await ruf("get", "/api/tickets?frisch=1")).json
        check(r["ok"] and r["zustand"] == "", "beim Support gelöscht: neu anmelden")

        import auth
        r = await ruf("post", "/api/tickets", environ_base={auth.SUPPORT: "Support"}, **an(daten={"betreff": "x", "text": "y"}))
        check(r.status_code == 403, "durch den Support-Zugang kein Ticket")


async def zeigen():
    await start(8095, "0.0.0.0")
    c, _ = telrise("http://localhost:8095")
    await asyncio.to_thread(lambda: c.post("/api/tickets/anmelden", json={"name": "Muster GmbH", "mail": "a@example.com"}))
    import http.server
    class A(http.server.BaseHTTPRequestHandler):         # Dienste-Agent
        def do_GET(self):
            b = json.dumps(Agent().aufruf("GET", self.path) | {"ok": True}).encode()
            self.send_response(200); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
        def log_message(self, *a): pass
    threading.Thread(target=http.server.ThreadingHTTPServer(("127.0.0.1", 9095), A).serve_forever, daemon=True).start()
    env = {**os.environ, "ANLAGE": "asterisk", "TELRISE_DEMO": "false", "TELRISE_WEB_PASS": "-", "TELRISE_ANMELDUNG": "offen", "AGENT_URL": "http://127.0.0.1:9095", "AGENT_TOKEN": "x",
           "VM_CONFIG_DIR": str(TMP / "cfg"), "PHONEAPP_DATA_DIR": str(TMP / "push"), "VM_SPOOL_DIR": str(TMP / "spool"), "HOST_IP": "127.0.0.1", "SUPPORT_URL": "http://localhost:8095"}
    for d in ("cfg", "push", "spool"):
        (TMP / d).mkdir()
    subprocess.Popen([sys.executable, str(WURZEL / "telrise.py"), "--listen", "0.0.0.0", "--web-port", "8096"], env=env, cwd=WURZEL)
    await asyncio.sleep(10 ** 6)


asyncio.run(zeigen() if ZEIGEN else pruefen())
print("alles ok" if not fehler else f"{fehler} Fehler")
sys.exit(bool(fehler))
