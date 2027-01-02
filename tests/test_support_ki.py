"""KI-Assistent des Supports liest auf einer Anlage mit: Support-Server (MCP) → Tunnel → support.SupportWeg → mcp_web.py"""
import asyncio, json, os, sys, tempfile, threading, time
from pathlib import Path

os.environ.update(ANLAGE="asterisk", TELRISE_DEMO="true", VERWALTUNG_NETZE="192.168.0.0/16,127.0.0.0/8", HOST_IP="192.168.7.7")
sys.path.insert(0, os.path.dirname(__file__))
sys.argv = sys.argv[:1]
import importlib.util

WURZEL = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(WURZEL))
import support, telrise                   # Telrise zuerst, danach der gleichnamige Support-Server
sys.path.append(str(WURZEL / "push-relay"))
spec = importlib.util.spec_from_file_location("support_server", WURZEL / "push-relay" / "support.py")
server = importlib.util.module_from_spec(spec)
spec.loader.exec_module(server)
import tickets, tickets_mcp
from werkzeug.serving import make_server

TMP = Path(tempfile.mkdtemp())
fehler = 0


def check(ok, was):
    global fehler
    print(("ok    " if ok else "FEHLT ") + was)
    fehler += not ok


# Anlage mit offenem Zugang
app = telrise.create_app(telrise.DemoRouter(), "admin", "geheim-12345")
anlage = support.Support(TMP / "support", None)
GEHEIM, jetzt = "g" * 43, time.time()
anlage._merken({"id": "0" * 16, "code": "123456", "geheim": GEHEIM, "seit": jetzt, "bis": jetzt + 3600, "benutzt": False, "endpunkt": "x:1"})
s = make_server("127.0.0.1", 0, app, threaded=True)
s.app = support.SupportWeg(app.wsgi_app, anlage, s.server_port)
threading.Thread(target=s.serve_forever, daemon=True).start()
server.ZIEL_PORT = s.server_port
mitlesen = []
import builtins
echt = builtins.print
builtins.print = lambda *a, **k: (mitlesen.append(" ".join(map(str, a))), echt(*a, **k))


async def pruefen():
    import aiohttp
    from aiohttp import web
    zug = server.Zugaenge(TMP / "z.json")
    z = {"id": "a" * 16, "code": "123456", "pub": "p", "geheim": GEHEIM, "ip": "127.0.0.1", "seit": time.time(), "konto": "u1", "wer": "Anna", "name": "Praxis", "version": "1"}
    zug.liste[z["id"]] = z
    tk = tickets.Tickets(TMP)
    e = server.Einstellungen(public_url="http://localhost:1", issuer="http://localhost:2", client_id="x", client_secret="")
    srv = server.app_bauen(e, zug, type("T", (), {"pub": "x", "steht": lambda *a: True})(), "x:1", ["127.0.0.0/8"], tk)
    runner = web.AppRunner(srv, access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    key = tickets_mcp.Mcp(tk, None).neu({"name": "x"}, "Anna")
    async with aiohttp.ClientSession() as c:
        async def werk(name, **a):
            async with c.post(f"http://127.0.0.1:{port}/_support/mcp", headers={"Authorization": f"Bearer {key}", "Host": "localhost:1"},
                              json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": a}}) as r:
                e = (await r.json())["result"]
                return bool(e.get("isError")), e["content"][0]["text"]
        lies = lambda w, **a: werk("anlage_lesen", werkzeug=w, angaben=a)
        check((await lies("uebersicht"))[0] and "Keine" in (await werk("anlagen"))[1], "nicht freigeschaltet: kein Zugriff")
        check(not anlage.stand()["ki"], "Banner ohne KI")
        zug.ki_setzen(z, True)
        check("Praxis" in (await werk("anlagen"))[1] and GEHEIM not in (await werk("anlagen"))[1], "freigeschaltet: Anlage in der Liste, ohne Geheimnis")
        f, t = await lies("uebersicht")
        check(not f and "anschluesse" in json.loads(t), "Übersicht der Anlage")
        check(anlage.stand()["ki"] and any("Anna (KI-Assistent) liest 'uebersicht'" in x for x in mitlesen), "Banner und Protokoll der Anlage nennen den KI-Assistenten")
        check(not (await lies("api_lesen", pfad="/api/umleitung"))[0], "api_lesen")
        for p in ("/api/voicemail/messages", "/api/recording", "/api/protokoll", "/api/chat", "/api/Vmapps/fax", "/api/recording/", "/api/voicemail%2Faudio/1/2/3"):
            f, t = await lies("api_lesen", pfad=p)
            check(f, f"gesperrt: {p}")
        check((await lies("api_lesen", pfad="/api/mcp"))[0] and (await lies("api_lesen", pfad="/api/dienste/support"))[0], "Schlüssel und Support-Zugang gesperrt")
        check((await lies("api_aendern", methode="DELETE", pfad="/api/anlage/anschluss/21"))[0], "api_aendern: schon der Support-Server lehnt ab")
        # auch wenn der Support-Server wollte: die Anlage lässt nichts ändern
        K = {"X-Telrise-Support": GEHEIM, "X-Telrise-Support-KI": "1"}
        url = f"http://127.0.0.1:{s.server_port}"
        async def roh(kopf, pfad="/mcp", **p):
            async with c.post(url + pfad, headers=kopf, json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": p}) as r:
                return r.status, await r.text()
        st, t = await roh(K, name="api_aendern", arguments={"methode": "PUT", "pfad": "/api/anlage/anschluss/78", "daten": {"neu": True, "name": "x", "standort": 1}})
        check(st == 200 and json.loads(t)["result"]["isError"], "die Anlage selbst lehnt Ändern ab")
        check((await roh({"X-Telrise-Support": GEHEIM}))[0] == 404 and (await roh({**K, "X-Telrise-Support": "f" * 43}))[0] == 404 and (await roh(K, "/client/v1/info"))[0] == 404,
              "ohne Merkmal, mit falschem Geheimnis und an anderen Pfaden 404")
        check(app.test_client().post("/mcp", json={}, headers=K, environ_base={"REMOTE_ADDR": "192.168.5.5"}).status_code == 401, "Kopfzeilen außerhalb des Tunnels wirkungslos")
        zug.ki_setzen(z, False)
        check((await lies("uebersicht"))[0], "wieder gesperrt")
        zug.ki_setzen(z, True)
        z["seit"] -= 5 * 3600
        check((await lies("uebersicht"))[0], "Zugang abgelaufen: kein Zugriff")


asyncio.run(pruefen())
import mcp_web, support_tickets
check("***" in support_tickets.schwaerzen('"password": "geheim123"'), "Protokolle werden geschwärzt")
echt("alles ok" if not fehler else f"{fehler} Fehler")
os._exit(bool(fehler))
