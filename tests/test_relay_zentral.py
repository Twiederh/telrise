"""Push B4: zentraler Push-Dienst (RELAY_ROLLE=zentral) – Schlüssel je Installation, Mengenlimit, Token-Besitz."""
import asyncio, io, json, logging, os, sys, tempfile
from contextlib import redirect_stdout
from pathlib import Path

os.environ.update(APNS_KEY_PATH="/nonexistent", RELAY_DATA_DIR=tempfile.mkdtemp())
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "push-relay"))
import httpx
from aiohttp import web
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
import relay, zentrale

TOK = "a" * 64
TOK2 = "b" * 64
TAG = 86400


# --- Protokoll mitlesen (Ersatz für caplog) ---
class Mitschrift(logging.Handler):
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.zeilen = []

    def emit(self, record):
        self.zeilen.append(record.getMessage())


MIT = Mitschrift()
logging.getLogger().addHandler(MIT)
logging.getLogger().setLevel(logging.INFO)
zentrale.leises_protokoll()          # wie im Dienst: alles, was dann noch ins Protokoll geht, wird geprüft


# --- APNs-Attrappe ---
class Attrappe:
    def __init__(self):
        self.anfragen = []
        self.antworten = []          # Liste (status, text); leer = 200
        self.verzoegerung = 0.0

    async def handler(self, request):
        if self.verzoegerung:
            await asyncio.sleep(self.verzoegerung)
        self.anfragen.append({"pfad": request.path, "kopf": {k.lower(): v for k, v in request.headers.items()}, "json": await request.json()})
        if self.antworten:
            status, text = self.antworten.pop(0)
            return web.Response(status=status, text=text)
        return web.Response(status=200, text="")

    async def start(self):
        app = web.Application()
        app.router.add_post("/3/device/{token}", self.handler)
        self.runner = web.AppRunner(app, access_log=None)   # Attrappe ist Apple, nicht der Dienst
        await self.runner.setup()
        site = web.TCPSite(self.runner, "127.0.0.1", 0)
        await site.start()
        self.url = "http://127.0.0.1:%d" % site._server.sockets[0].getsockname()[1]


def p8() -> bytes:
    k = ec.generate_private_key(ec.SECP256R1())
    return k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())


class Umgebung:
    """Zentrale in-process: eigener Datenordner, gestellte Uhr, APNs-Attrappe."""

    def __init__(self, apns_schluessel=True, ports=zentrale.ERREICHBAR_PORTS, proxy_netze=None, limit_minute=None):
        self.limit_minute = limit_minute
        self.ports = ports
        self.proxy_netze = proxy_netze
        self.daten = Path(tempfile.mkdtemp())
        self.jetzt = [1_800_000_000.0]
        self.apns_schluessel = apns_schluessel

    async def __aenter__(self):
        self.attrappe = Attrappe()
        await self.attrappe.start()
        self.cfg = relay.Config(data_dir=str(self.daten), rolle="zentral", apns_url=self.attrappe.url)
        if self.limit_minute is not None:
            self.cfg.limit_minute = self.limit_minute
        if self.proxy_netze is not None:
            self.cfg.proxy_netze = self.proxy_netze
        self.apns = relay.APNs(self.cfg)
        if self.apns_schluessel:
            self.apns.keys.save(p8(), "ABCDE12345", "TEAM123456", "production")
        self.inst = zentrale.Installationen(self.daten / "installationen.json")
        self.limit = zentrale.Mengenlimit(self.cfg.limit_minute)
        self.besitz = zentrale.TokenBesitz(self.daten / "tokens.json", self.cfg.token_tage, self.inst)
        app = zentrale.build_zentrale_app(self.cfg, self.apns, self.inst, self.limit, self.besitz,
                                          uhr=lambda: self.jetzt[0], ports=self.ports)
        self.runner = web.AppRunner(app)
        await self.runner.setup()
        site = web.TCPSite(self.runner, "127.0.0.1", 0)
        await site.start()
        self.url = "http://127.0.0.1:%d" % site._server.sockets[0].getsockname()[1]
        self.c = httpx.AsyncClient(base_url=self.url)
        return self

    async def __aexit__(self, *a):
        await self.c.aclose()
        await self.apns.client.aclose()
        await self.runner.cleanup()
        await self.attrappe.runner.cleanup()

    def neu(self, name="Test"):
        return self.inst.neu(name)

    async def push(self, schluessel, **body):
        body.setdefault("art", "voip")
        body.setdefault("token", TOK)
        body.setdefault("umgebung", "prod")
        if body["art"] == "voip":
            body.setdefault("call", {"call-id": "cid1"})
        kopf = {"Authorization": f"Bearer {schluessel}"} if schluessel is not None else {}
        return await self.c.post("/v1/push", json=body, headers=kopf)

    async def abmelden(self, schluessel, token=TOK):
        return await self.c.post("/v1/abmelden", json={"token": token},
                                 headers={"Authorization": f"Bearer {schluessel}"})


async def test_schluessel():
    async with Umgebung() as u:
        id_, s = u.neu("Haus Süd")
        assert len(id_) == 8 and int(id_, 16) >= 0
        teile = s.split(".")
        assert teile[0] == "cpz1" and teile[1] == id_ and len(teile[2]) == 43, s
        r = await u.push(None)
        assert r.status_code == 401 and r.json() == {"error": "schluessel"}, r.text
        r = await u.push(s[:-1] + ("A" if s[-1] != "A" else "B"))
        assert r.status_code == 401, r.text
        r = await u.push("Unsinn")
        assert r.status_code == 401, r.text
        r = await u.push(s)
        assert r.status_code == 200 and r.json() == {"zugestellt": True}, r.text
        r = await u.c.get("/v1/ich", headers={"Authorization": f"Bearer {s}"})
        assert r.json() == {"id": id_, "name": "Haus Süd"}, r.text
        assert (await u.c.get("/v1/ich")).status_code == 401
        assert u.inst.sperren(id_) is True and u.inst.sperren("ffffffff") is False
        r = await u.push(s)
        assert r.status_code == 401, r.text
        roh = (u.daten / "installationen.json").read_text()
        assert teile[2] not in roh and s not in roh, roh
        assert oct((u.daten / "installationen.json").stat().st_mode & 0o777) == "0o600"
        h = await u.c.get("/health")
        assert h.json() == {"ok": True, "apns": True, "fcm": False, "rolle": "zentral"}, h.text


async def test_voip_weitergabe():
    async with Umgebung() as u:
        _, s = u.neu()
        call = {"call-id": "92BB@192.168.20.4", "uuid": "<urn:uuid:5b007447>", "enc": "QUJD", "video": True,
                "from-uri": "", "display-name": ""}
        r = await u.push(s, call=call)
        assert r.status_code == 200, r.text
        a = u.attrappe.anfragen[-1]
        assert a["pfad"] == f"/3/device/{TOK}", a
        assert a["kopf"]["apns-push-type"] == "voip" and a["kopf"]["apns-topic"] == "org.telrise.softphone.voip", a
        assert a["kopf"]["authorization"].startswith("bearer "), a
        assert a["json"]["enc"] == "QUJD" and a["json"]["aps"]["call-id"] == "92BB@192.168.20.4", a
        assert a["json"]["video"] is True and a["json"]["display-name"] == "", a
        # Abbruch
        r = await u.push(s, call={"call-id": "X1", "cancel": True})
        assert r.status_code == 200 and u.attrappe.anfragen[-1]["json"]["cancel"] is True


async def test_alert():
    async with Umgebung() as u:
        _, s = u.neu()
        pl = {"aps": {"alert": {"title": "Gehalten"}, "category": "HELD_CALL"}}
        r = await u.push(s, art="alert", payload=pl, collapse="held-1")
        assert r.status_code == 200, r.text
        a = u.attrappe.anfragen[-1]
        assert a["kopf"]["apns-topic"] == "org.telrise.softphone" and a["kopf"]["apns-push-type"] == "alert", a
        assert a["kopf"]["apns-collapse-id"] == "held-1" and a["json"] == pl, a
        r = await u.push(s, art="background", payload={"aps": {"content-available": 1}})
        a = u.attrappe.anfragen[-1]
        assert r.status_code == 200 and a["kopf"]["apns-push-type"] == "background", a
        assert "apns-collapse-id" not in a["kopf"], a
        # Payload zu groß
        r = await u.push(s, art="alert", payload={"x": "y" * 5000})
        assert r.status_code == 400 and "payload" in r.json()["text"], r.text


async def test_limit():
    async with Umgebung() as u:
        _, a = u.neu("A")
        _, b = u.neu("B")
        for i in range(120):
            r = await u.push(a)
            assert r.status_code == 200, (i, r.text)
        r = await u.push(a)
        assert r.status_code == 429 and int(r.headers["Retry-After"]) >= 1, (r.status_code, r.headers)
        r = await u.abmelden(a)                      # zählt mit
        assert r.status_code == 429, r.text
        r = await u.push(b, token=TOK2)
        assert r.status_code == 200, r.text
        u.jetzt[0] += 60
        r = await u.push(a)
        assert r.status_code == 200, r.text
    # Mengenlimit direkt: gleitende Minute
    m = zentrale.Mengenlimit(2)
    assert m.erlaubt("x", 0)[0] and m.erlaubt("x", 30)[0]
    ok, warte = m.erlaubt("x", 40)
    assert not ok and warte == 20, warte
    assert m.erlaubt("x", 60.5)[0] and not m.erlaubt("x", 61)[0]


async def test_token_besitz():
    async with Umgebung() as u:
        _, a = u.neu("A")
        _, b = u.neu("B")
        assert (await u.push(a)).status_code == 200
        r = await u.push(b)
        assert r.status_code == 403 and r.json() == {"error": "token"}, r.text
        r = await u.abmelden(b)
        assert r.status_code == 403, r.text
        r = await u.abmelden(a)
        assert r.status_code == 200 and r.json() == {"abgemeldet": True}, r.text
        r = await u.abmelden(a)
        assert r.status_code == 200 and r.json() == {"abgemeldet": False}, r.text
        assert (await u.push(b)).status_code == 200
        assert (await u.push(a)).status_code == 403
        # 91 Tage ohne Push von B: A übernimmt
        u.jetzt[0] += 89 * TAG
        assert (await u.push(b)).status_code == 200          # B schickt noch: zuletzt neu
        u.jetzt[0] += 89 * TAG
        assert (await u.push(a)).status_code == 403
        u.jetzt[0] += 2 * TAG                                  # 91 Tage seit dem letzten Push von B
        assert (await u.push(a)).status_code == 200
        assert (await u.push(b)).status_code == 403
        # Speichern: nur Hashes, beim Beenden geschrieben
    roh = (u.daten / "tokens.json").read_text()
    assert TOK not in roh and len(json.loads(roh)) == 1, roh
    assert oct((u.daten / "tokens.json").stat().st_mode & 0o777) == "0o600"
    # neu geladen: Besitz bleibt
    inst = zentrale.Installationen(u.daten / "installationen.json")
    tb = zentrale.TokenBesitz(u.daten / "tokens.json", 90, inst)
    id_b = [i["id"] for i in inst.liste() if i["name"] == "B"][0]
    assert tb.pruefen(id_b, TOK, u.jetzt[0]) is False


async def test_sperren_gibt_tokens_frei():
    async with Umgebung() as u:
        id_a, a = u.neu("alt")
        _, b = u.neu("neu")
        assert (await u.push(a)).status_code == 200
        assert (await u.push(b)).status_code == 403     # Gerät zog um: neue Installation noch nicht Besitzer
        assert zentrale.cli(["installation", "sperren", id_a], u.cfg) == 0
        assert (await u.push(b)).status_code == 200     # sofort frei
        assert (await u.push(a)).status_code == 401


async def test_cli_waehrend_betrieb():
    async with Umgebung() as u:
        _, a = u.neu("A")
        assert (await u.push(a)).status_code == 200      # Dienst läuft und hat die Datei gelesen
        aus = io.StringIO()
        with redirect_stdout(aus):
            assert zentrale.cli(["installation", "neu", "X"], u.cfg) == 0
        text = aus.getvalue()
        assert "Schlüssel nur jetzt sichtbar" in text, text
        x = [w for w in text.split() if w.startswith("cpz1.")][0]
        id_x = x.split(".")[1]
        assert (await u.push(x, token=TOK2)).status_code == 200    # sofort gültig
        # Dienst schreibt zuletzt (beruehrt) – die neue Installation darf dabei nicht verloren gehen
        u.jetzt[0] += 120
        assert (await u.push(a)).status_code == 200
        assert zentrale.cli(["installation", "sperren", id_x], u.cfg) == 0
        assert (await u.push(x, token=TOK2)).status_code == 401
        aus = io.StringIO()
        with redirect_stdout(aus):
            assert zentrale.cli(["installation", "liste"], u.cfg) == 0
        assert "A" in aus.getvalue() and "X" in aus.getvalue() and id_x in aus.getvalue(), aus.getvalue()
        namen = {i["name"]: i for i in u.inst.liste()}
        assert set(namen) == {"A", "X"} and namen["X"]["gesperrt"] and not namen["A"]["gesperrt"], namen
        assert namen["A"]["zuletzt"], namen
        assert zentrale.cli(["installation", "sperren", "00000000"], u.cfg) != 0
        assert zentrale.cli(["installation"], u.cfg) != 0
        assert zentrale.cli(["installation", "neu", ""], u.cfg) != 0


async def test_anfragen():
    async with Umgebung() as u:
        _, s = u.neu()
        MIT.zeilen.clear()
        geheim = {"call-id": "cid9", "from-uri": "sip:0711999@example.de", "display-name": "Jörg Müller"}
        r = await u.push(s, call=geheim)
        assert r.status_code == 200, r.text
        r = await u.push(s, call={"call-id": "c", "display-name": "x" * 9000})
        assert r.status_code == 413, r.text
        r = await u.push(s, call={"call-id": "c", "fremd": "1"})
        assert r.status_code == 400 and r.json()["error"] == "anfrage" and r.json()["text"], r.text
        r = await u.push(s, call={"call-id": "c", "display-name": "x" * 201})
        assert r.status_code == 400, r.text
        r = await u.push(s, call={"uuid": "u"})
        assert r.status_code == 400, r.text
        for tok in ("z" * 64, "a" * 63, "a" * 201, 5, "a" * 64 + "\n", "a" * 64 + " "):
            r = await u.push(s, token=tok)
            assert r.status_code == 400, (tok, r.text)
        r = await u.push(s, art="sms")
        assert r.status_code == 400, r.text
        r = await u.push(s, umgebung="test")
        assert r.status_code == 400, r.text
        r = await u.c.post("/v1/push", content=b"{kaputt", headers={"Authorization": f"Bearer {s}"})
        assert r.status_code == 400, r.text
        r = await u.c.post("/v1/push", json=[1], headers={"Authorization": f"Bearer {s}"})
        assert r.status_code == 400, r.text
        alles = "\n".join(MIT.zeilen)
        assert "Jörg" not in alles and "0711999" not in alles and TOK not in alles, alles
        assert TOK[:8] in alles, alles
    # ohne APNs-Schlüssel: 503
    async with Umgebung(apns_schluessel=False) as u:
        _, s = u.neu()
        r = await u.push(s)
        assert r.status_code == 503, r.text
        assert (await u.c.get("/health")).json()["apns"] is False


async def test_bad_device_token():
    async with Umgebung() as u:
        _, s = u.neu()
        u.attrappe.antworten = [(400, '{"reason":"BadDeviceToken"}')]
        r = await u.push(s, wechseln=True)
        assert r.status_code == 200 and len(u.attrappe.anfragen) == 2, r.text
        # ohne wechseln: kein zweiter Versuch
        u.attrappe.anfragen.clear()
        u.attrappe.antworten = [(400, '{"reason":"BadDeviceToken"}')]
        r = await u.push(s)
        assert r.status_code == 502 and r.json()["error"] == "apns" and r.json()["status"] == 400, r.text
        assert len(u.attrappe.anfragen) == 1
        # APNs nicht erreichbar: 502
        u.cfg.apns_url = "http://127.0.0.1:9"
        r = await u.push(s)
        assert r.status_code == 502, r.text


async def test_besitz_erst_nach_zustellung():
    async with Umgebung() as u:
        _, a = u.neu("A")
        _, b = u.neu("B")
        # APNs lehnt ab: kein Besitz, nichts gemerkt (sonst wüchse tokens.json mit Zufalls-Tokens)
        u.attrappe.antworten = [(400, '{"reason":"BadDeviceToken"}')]
        assert (await u.push(a, token=TOK2)).status_code == 502
        assert u.besitz._daten == {}, u.besitz._daten
        assert (await u.push(b, token=TOK2)).status_code == 200      # B nicht blockiert
        # ohne APNs-Schlüssel (503) ebenso kein Besitz
        # 410 Unregistered: Eintrag des Besitzers fällt weg
        assert (await u.push(a)).status_code == 200
        assert (await u.push(b)).status_code == 403
        u.attrappe.antworten = [(410, '{"reason":"Unregistered"}')]
        assert (await u.push(a)).status_code == 502
        assert (await u.push(b)).status_code == 200
        # fremder Token bei 410 bleibt beim Besitzer
        assert len(u.besitz._daten) == 2, u.besitz._daten
    async with Umgebung(apns_schluessel=False) as u:
        _, a = u.neu("A")
        assert (await u.push(a)).status_code == 503
        assert u.besitz._daten == {}


async def test_haertung():
    # Schlüssel mit Zeilenumbruch am Ende: ungültig
    inst = zentrale.Installationen(Path(tempfile.mkdtemp()) / "installationen.json")
    id_, s = inst.neu("H")
    assert inst.pruefen(s) == id_ and inst.pruefen(s + "\n") is None
    # unbekannte Feldnamen weder im Protokoll noch in der Antwort
    async with Umgebung() as u:
        _, s = u.neu()
        MIT.zeilen.clear()
        r = await u.push(s, call={"call-id": "c", "Jörg Müller 0711": "x"})
        assert r.status_code == 400 and "Jörg" not in r.text, r.text
        r = await u.push(s, **{"Jörg Müller 0711": 1})
        assert r.status_code == 400 and "Jörg" not in r.text, r.text
        assert "Jörg" not in "\n".join(MIT.zeilen), MIT.zeilen
    # kaputte installationen.json: nur einmal ins Protokoll
    pfad = Path(tempfile.mkdtemp()) / "installationen.json"
    pfad.write_text("{kaputt")
    inst = zentrale.Installationen(pfad)
    MIT.zeilen.clear()
    for _ in range(3):
        assert inst.pruefen(s) is None
    assert sum("unlesbar" in z for z in MIT.zeilen) == 1, MIT.zeilen
    # beruehrt wartet nicht auf eine belegte Sperre (CLI hält sie), schreibt beim nächsten Mal
    import fcntl, time as _t
    pfad = Path(tempfile.mkdtemp()) / "installationen.json"
    inst = zentrale.Installationen(pfad)
    id_, _ = inst.neu("L")
    with open(pfad.with_name(pfad.name + ".lock"), "a") as sperre:
        fcntl.flock(sperre, fcntl.LOCK_EX)
        t0 = _t.monotonic()
        inst.beruehrt(id_, 1000.0)
        assert _t.monotonic() - t0 < 0.5
        assert json.loads(pfad.read_text())[id_]["zuletzt"] is None
    inst.beruehrt(id_, 1001.0)
    assert json.loads(pfad.read_text())[id_]["zuletzt"] == 1001


async def test_apns_url_nur_wenn_gesetzt():
    # Ohne APNS_URL bleiben die Apple-Hosts (Relay im CME-Stack unverändert)
    assert relay.Config().apns_url == "" and relay.Config().rolle == "oertlich"
    cfg = relay.Config()
    assert relay.APNs(cfg)._basis(False) == "https://api.push.apple.com"
    assert relay.APNs(cfg)._basis(True) == "https://api.sandbox.push.apple.com"
    cfg.apns_url = "http://127.0.0.1:1/"
    assert relay.APNs(cfg)._basis(True) == "http://127.0.0.1:1"
    assert relay.Config().limit_minute == 120 and relay.Config().token_tage == 90
    assert relay.Config().proxy_netze == ["10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8"]


async def test_erreichbar():
    import socket
    offen = socket.socket()
    offen.bind(("127.0.0.1", 0))
    offen.listen(5)
    zu = socket.socket()
    zu.bind(("127.0.0.1", 0))
    p_offen, p_zu = offen.getsockname()[1], zu.getsockname()[1]
    zu.close()
    try:
        kopf = lambda s, **extra: {"Authorization": f"Bearer {s}", **extra}
        async with Umgebung(ports=(p_offen, p_zu)) as u:
            _, s = u.neu()
            assert (await u.c.post("/v1/erreichbar")).status_code == 401
            r = await u.c.post("/v1/erreichbar", headers=kopf(s), json={"ip": "192.0.2.9", "ports": [1]})
            assert r.status_code == 200, r.text
            assert r.json() == {"ip": "127.0.0.1", "ports": {str(p_offen): True, str(p_zu): False}}, r.text
            r = await u.c.post("/v1/erreichbar", headers=kopf(s))
            assert r.status_code == 429 and int(r.headers["Retry-After"]) >= 1, r.text
        async with Umgebung(ports=(p_offen,), proxy_netze=[]) as u:
            _, s = u.neu()
            r = await u.c.post("/v1/erreichbar", headers=kopf(s, **{"X-Forwarded-For": "203.0.113.5"}))
            assert r.json() == {"ip": "127.0.0.1", "ports": {str(p_offen): True}}, r.text
        # Proxy-Eintrag ohne echte Verbindung (ports=())
        async with Umgebung(ports=()) as u:
            _, s = u.neu()
            for xff, soll in (("127.0.0.1", "127.0.0.1"), ("::ffff:127.0.0.1", "127.0.0.1"), ("169.254.1.1", "127.0.0.1"),
                              ("224.0.0.1", "127.0.0.1"), ("0.0.0.0", "127.0.0.1"), ("::1", "127.0.0.1"),
                              ("kein-ip", "127.0.0.1"), ("127.0.0.1, 203.0.113.5", "203.0.113.5"),
                              ("::ffff:203.0.113.6", "203.0.113.6")):
                u.jetzt[0] += 61
                r = await u.c.post("/v1/erreichbar", headers=kopf(s, **{"X-Forwarded-For": xff}))
                assert r.status_code == 200 and r.json() == {"ip": soll, "ports": {}}, (xff, r.text)
        # zählt nicht zum Push-Limit
        async with Umgebung(ports=(), limit_minute=1) as u:
            _, s = u.neu()
            assert (await u.c.post("/v1/erreichbar", headers=kopf(s))).status_code == 200
            codes = sorted([(await u.push(s)).status_code, (await u.push(s)).status_code])
            assert codes == [200, 429], codes
    finally:
        offen.close()
    # aufrufer_ip unmittelbar: ::ffff:-Verbindung zählt als IPv4 (Proxy-Netz), unvertrauter Absender
    class Anfrage:
        def __init__(self, remote, xff):
            self.remote, self.headers = remote, {"X-Forwarded-For": xff}
    netze = ["10.0.0.0/8"]
    assert zentrale.aufrufer_ip(Anfrage("::ffff:10.1.2.3", "203.0.113.5"), netze) == "203.0.113.5"
    assert zentrale.aufrufer_ip(Anfrage("10.1.2.3", "::ffff:127.0.0.1"), netze) == "10.1.2.3"
    assert zentrale.aufrufer_ip(Anfrage("198.51.100.7", "203.0.113.5"), netze) == "198.51.100.7"
    # zwei Proxys (NPM im LAN, dann Traefik): von rechts nach links alle Proxy-Adressen übersprungen
    netze = ["192.168.0.0/16", "172.16.0.0/12"]
    traefik = "172.20.0.2"
    assert zentrale.aufrufer_ip(Anfrage(traefik, "203.0.113.5, 192.168.10.2"), netze) == "203.0.113.5"
    # gefälschter Eintrag des Aufrufers links davon zählt nicht
    assert zentrale.aufrufer_ip(Anfrage(traefik, "198.51.100.9, 203.0.113.5, 192.168.10.2"), netze) == "203.0.113.5"
    # gefälschte interne Adresse wird übersprungen, nie geprüft: dann gilt die Verbindung
    assert zentrale.aufrufer_ip(Anfrage(traefik, "192.168.5.5, 192.168.10.2"), netze) == traefik
    # erster Eintrag außerhalb unbrauchbar: Verbindung, nicht der Eintrag weiter links
    for schlecht in ("kein-ip", "127.0.0.1", "169.254.1.1", "0.0.0.0", "240.0.0.1"):
        xff = f"203.0.113.5, {schlecht}, 192.168.10.2"
        assert zentrale.aufrufer_ip(Anfrage(traefik, xff), netze) == traefik, schlecht
    assert zentrale.aufrufer_ip(Anfrage(traefik, ""), netze) == traefik


# ---------------------------------------------------------------------------
# Weiterleitung im örtlichen Relay (Task 4): örtlicher Relay ohne APNs-Schlüssel -> Zentrale -> APNs-Attrappe
# ---------------------------------------------------------------------------
import base64, time as _zeit
import pushenc, weiterleitung

U_INST = "0a1b2c3d-0000-4000-8000-abcdef012345"
U_UID = f'"<urn:uuid:{U_INST.upper()}>"'
GKEY = bytes(range(32))


class Oertlich:
    """Örtlicher Relay in-process; zeigt auf die Zentrale der Umgebung u (oder eine andere URL)."""

    def __init__(self, zentrale_url, schluessel=None, apns_url=None, eigener_apns=False, geraete=None):
        self.daten = Path(tempfile.mkdtemp())
        self.cfg = relay.Config(data_dir=str(self.daten), zentrale_url=zentrale_url, apns_url=apns_url or "")
        if schluessel:
            (self.daten / "zentrale").mkdir(parents=True, exist_ok=True)
            (self.daten / "zentrale" / "zentrale.json").write_text(json.dumps({"schluessel": schluessel}))
        if geraete:
            (self.daten / "zentrale").mkdir(parents=True, exist_ok=True)
            (self.daten / "zentrale" / "geraete.json").write_text(
                json.dumps({k: base64.b64encode(v).decode() for k, v in geraete.items()}))
        self.eigener_apns = eigener_apns

    async def __aenter__(self):
        self.hub = relay.LocalPushHub(self.cfg)
        self.apns = relay.APNs(self.cfg)
        if self.eigener_apns:
            self.apns.keys.save(p8(), "ABCDE12345", "TEAM123456", "production")
        self.weiter = weiterleitung.Zentrale(self.cfg.zentrale_url, self.daten / "zentrale")
        self.runner = web.AppRunner(relay.build_app(self.cfg, self.hub, self.apns, weiter=self.weiter))
        await self.runner.setup()
        site = web.TCPSite(self.runner, "127.0.0.1", 0)
        await site.start()
        self.url = "http://127.0.0.1:%d" % site._server.sockets[0].getsockname()[1]
        self.c = httpx.AsyncClient(base_url=self.url, timeout=10)
        return self

    async def __aexit__(self, *a):
        await self.c.aclose()
        await self.apns.client.aclose()
        await self.weiter.schliessen()
        await self.runner.cleanup()

    def kamailio(self, **extra):
        """Parameter wie in kamailio.cfg.template (route PUSH, mit WITH_ASTERISK &enc=)."""
        p = {"pn-prid": f"{TOK}:voip", "app-id": "ABCDE12345.org.telrise.softphone.voip", "pn-provider": "apns",
             "call-id": "92BB@192.168.20.4", "from-uri": "sip:0711999@example.de",
             "from-name-hex": '"Jörg Müller"'.encode().hex(), "uid": U_UID, "video": "0", "enc": "1"}
        p.update(extra)
        return p

    def auftrag(self, job, name="a"):
        box = self.daten / "outbox"
        box.mkdir(exist_ok=True)
        (box / f"{name}.json").write_text(json.dumps(job))

    async def outbox_einmal(self, dauer=None):
        t = asyncio.create_task(relay.outbox_loop(self.cfg, self.apns, every=0.01, weiter=self.weiter))
        if dauer is not None:
            await asyncio.sleep(dauer)
        else:
            for _ in range(500):
                await asyncio.sleep(0.01)
                if not list((self.daten / "outbox").glob("*.json")):
                    break
            await asyncio.sleep(0.3)
        t.cancel()

    def auftraege(self):
        return [json.loads(f.read_text()) for f in sorted((self.daten / "outbox").glob("*.json"))]


async def test_kette_voip():
    async with Umgebung() as u:
        id_, s = u.neu("Haus")
        async with Oertlich(u.url, s, geraete={U_INST: GKEY}) as o:
            r = await o.c.get("/push", params=o.kamailio())
            assert r.status_code == 200 and r.json() == {"delivered": "zentrale"}, r.text
            a = u.attrappe.anfragen[-1]
            assert a["kopf"]["apns-push-type"] == "voip", a
            roh = json.dumps(a["json"], ensure_ascii=False)
            assert "Jörg" not in roh and "0711999" not in roh, roh
            assert a["json"]["display-name"] == "" and a["json"]["from-uri"] == "", a
            assert a["json"]["aps"]["uuid"] == f"<urn:uuid:{U_INST.upper()}>", a
            assert pushenc.entschluesseln(GKEY, "92BB@192.168.20.4", a["json"]["enc"]) == {
                "display-name": "Jörg Müller", "from-uri": "sip:0711999@example.de"}
            assert o.weiter.tokens_von(U_INST) == [TOK], o.weiter.tokens_von(U_INST)
            assert "voip" in o.weiter.letztes and "200" in o.weiter.letztes, o.weiter.letztes
            # Abbruch-Push geht ebenso über die Zentrale
            r = await o.c.get("/push", params={"cancel": "1", "pn-prid": f"{TOK}:voip", "call-id": "92BB@192.168.20.4",
                                                "uid": U_UID})
            assert r.status_code == 200 and u.attrappe.anfragen[-1]["json"]["cancel"] is True, r.text
            # status.json
            st = relay.status_dict(o.cfg, o.hub, o.apns, o.weiter)
            assert st["zentrale"]["aktiv"] is True and st["zentrale"]["url"] == u.url, st
            assert st["zentrale"]["letztes"] == o.weiter.letztes and st["apns"]["configured"] is False, st
            # Zentrale lehnt ab (fremde Installation besitzt das Token): 502 mit Status
            _, s2 = u.neu("Fremd")
            (o.daten / "zentrale" / "zentrale.json").write_text(json.dumps({"schluessel": s2}))
            r = await o.c.get("/push", params=o.kamailio(**{"call-id": "c2"}))
            assert r.status_code == 502 and r.json()["error"] == "zentrale" and r.json()["status"] == 403, r.text
    # ohne Zentrale: status.json zeigt aktiv = false
    o = Oertlich("")
    st = relay.status_dict(o.cfg, relay.LocalPushHub(o.cfg), relay.APNs(o.cfg))
    assert st["zentrale"] == {"aktiv": False, "url": "", "letztes": ""}, st


async def test_kette_alert():
    async with Umgebung() as u:
        _, s = u.neu()
        async with Oertlich(u.url, s) as o:
            pl = {"aps": {"alert": {"title": "Gehalten"}, "category": "HELD_CALL"}}
            o.auftrag({"time": _zeit.time(), "token": TOK, "env": "prod", "payload": pl, "collapse": "held-1",
                       "type": "alert"})
            await o.outbox_einmal()
            a = u.attrappe.anfragen[-1]
            assert a["kopf"]["apns-push-type"] == "alert" and a["kopf"]["apns-collapse-id"] == "held-1", a
            assert a["json"] == pl, a
            o.auftrag({"time": _zeit.time(), "token": TOK, "env": "sandbox", "payload": {"aps": {"content-available": 1}},
                       "collapse": "", "type": "background"})
            await o.outbox_einmal()
            a = u.attrappe.anfragen[-1]
            assert a["kopf"]["apns-push-type"] == "background", a
            # Android ohne eigenen FCM-Schlüssel geht auch an die Zentrale (Zustellung: test_relay_oberflaeche)
            n = len(u.attrappe.anfragen)
            r = await o.c.get("/push", params={"pn-provider": "fcm", "pn-prid": "c1:" + "F" * 40, "call-id": "x"})
            assert r.status_code == 502 and r.json()["body"] == '{"error": "fcm nicht konfiguriert"}', r.text
            assert len(u.attrappe.anfragen) == n


async def test_ohne_schluesseldatei():
    async with Umgebung() as u:
        async with Oertlich(u.url) as o:                 # URL gesetzt, aber keine zentrale.json
            assert o.weiter.aktiv is False
            r = await o.c.get("/push", params=o.kamailio())
            assert r.status_code == 503 and r.json() == {"error": "apns not configured"}, r.text
            o.auftrag({"time": _zeit.time(), "token": TOK, "env": "prod", "payload": {"aps": {}}, "type": "alert"})
            await o.outbox_einmal()
            # zentrale.json ohne Schlüssel bzw. kaputt
            (o.daten / "zentrale").mkdir(exist_ok=True)
            (o.daten / "zentrale" / "zentrale.json").write_text("{kaputt")
            assert o.weiter.aktiv is False
            (o.daten / "zentrale" / "zentrale.json").write_text(json.dumps({"schluessel": ""}))
            os.utime(o.daten / "zentrale" / "zentrale.json", ns=(1, 2))
            assert o.weiter.aktiv is False
            r = await o.c.get("/push", params=o.kamailio())
            assert r.status_code == 503, r.text
        assert u.attrappe.anfragen == []
        # Schlüssel da, aber keine URL (CME-Stack ohne PUSH_ZENTRALE_URL): wie bisher
        _, s = u.neu()
        async with Oertlich("", s) as o:
            assert o.weiter.aktiv is False
            r = await o.c.get("/push", params=o.kamailio())
            assert r.status_code == 503, r.text
        assert u.attrappe.anfragen == []


async def test_eigener_apns_geht_vor():
    lokal = Attrappe()
    await lokal.start()
    try:
        async with Umgebung() as u:
            _, s = u.neu()
            async with Oertlich(u.url, s, apns_url=lokal.url, eigener_apns=True, geraete={U_INST: GKEY}) as o:
                r = await o.c.get("/push", params=o.kamailio())
                assert r.status_code == 200 and r.json() == {"delivered": "apns"}, r.text
                assert "enc" in lokal.anfragen[-1]["json"]           # auch ohne Zentrale verschlüsselt
                o.auftrag({"time": _zeit.time(), "token": TOK, "env": "prod", "payload": {"aps": {}}, "type": "alert"})
                await o.outbox_einmal()
                assert len(lokal.anfragen) == 2 and lokal.anfragen[-1]["kopf"]["apns-push-type"] == "alert"
            assert u.attrappe.anfragen == [], u.attrappe.anfragen
    finally:
        await lokal.runner.cleanup()


async def test_weiterleitung_nach_abbruch_von_kamailio():
    async with Umgebung() as u:
        _, s = u.neu()
        u.attrappe.verzoegerung = 2.5
        async with Oertlich(u.url, s) as o:
            t0 = _zeit.monotonic()
            try:
                await o.c.get("/push", params=o.kamailio(), timeout=2.0)   # wie Kamailio connection_timeout
                raise AssertionError("Zeitlimit erwartet")
            except httpx.TimeoutException:
                pass
            assert u.attrappe.anfragen == []
            for _ in range(60):
                await asyncio.sleep(0.1)
                if u.attrappe.anfragen:
                    break
            assert len(u.attrappe.anfragen) == 1, "Push nach Abbruch nicht angekommen"
            assert _zeit.monotonic() - t0 < 4.5
            await asyncio.sleep(0.2)
            assert "200" in o.weiter.letztes, o.weiter.letztes


async def test_zentrale_weg():
    import socket
    zu = socket.socket()
    zu.bind(("127.0.0.1", 0))
    url = "http://127.0.0.1:%d" % zu.getsockname()[1]
    zu.close()
    async with Oertlich(url, "cpz1.00000000." + "A" * 43) as o:
        t0 = _zeit.monotonic()
        r = await o.c.get("/push", params=o.kamailio())
        assert r.status_code == 502 and r.json()["error"] == "zentrale" and r.json()["status"] == 0, r.text
        assert _zeit.monotonic() - t0 < 6
        assert o.weiter.tokens_von(U_INST) == []
    # Zentrale antwortet nicht (hängt): Zeitlimit 5 s
    async def haengt(request):
        await asyncio.sleep(30)
        return web.Response()
    app = web.Application()
    app.router.add_post("/v1/push", haengt)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    url = "http://127.0.0.1:%d" % site._server.sockets[0].getsockname()[1]
    try:
        z = weiterleitung.Zentrale(url, Path(tempfile.mkdtemp()), zeitlimit=0.5)
        (z.ordner).mkdir(parents=True, exist_ok=True)
        (z.ordner / "zentrale.json").write_text(json.dumps({"schluessel": "cpz1.00000000." + "A" * 43}))
        t0 = _zeit.monotonic()
        status, text = await z.voip(TOK, {"call-id": "c"}, "prod", True)
        assert status == 0 and text and _zeit.monotonic() - t0 < 2, (status, text)
        await z.schliessen()
    finally:
        await runner.cleanup()


async def test_abmelden_auftrag():
    async with Umgebung() as u:
        _, a = u.neu("Alt")
        _, b = u.neu("Neu")
        async with Oertlich(u.url, a) as o:
            r = await o.c.get("/push", params=o.kamailio())
            assert r.json() == {"delivered": "zentrale"}, r.text
            # Mitteilungs-Token (aus telrise) ebenfalls im Besitz der alten Installation
            o.auftrag({"time": _zeit.time(), "token": TOK2, "env": "prod", "payload": {"aps": {}}, "type": "alert"})
            await o.outbox_einmal()
            assert (await u.push(b)).status_code == 403
            assert (await u.push(b, token=TOK2, art="alert", payload={"aps": {}})).status_code == 403
            # Gerät in telrise gelöscht: Auftrag abmelden (auch ohne "time" bzw. mit altem "time")
            o.auftrag({"time": _zeit.time() - 3600, "art": "abmelden", "instanz": U_INST, "tokens": [TOK2]})
            await o.outbox_einmal()
            assert o.weiter.tokens_von(U_INST) == []
        assert (await u.push(b)).status_code == 200
        assert (await u.push(b, token=TOK2, art="alert", payload={"aps": {}})).status_code == 200
    # merken: je Instanz höchstens 4 Tokens, neueste zuletzt, Datei 0600
    z = weiterleitung.Zentrale("http://x", Path(tempfile.mkdtemp()) / "zentrale")
    for i in range(6):
        z.merken(U_INST, "%064x" % i)
    z.merken(U_INST, "%064x" % 3)
    assert z.tokens_von(U_INST) == ["%064x" % i for i in (2, 4, 5, 3)], z.tokens_von(U_INST)
    assert z.tokens_von("") == [] and z.tokens_von("fremd") == []
    z.merken("", TOK)                                    # ohne Instanz: nichts
    assert set(json.loads((z.ordner / "gesendet.json").read_text())) == {U_INST}
    assert oct((z.ordner / "gesendet.json").stat().st_mode & 0o777) == "0o600"
    await z.schliessen()


async def test_abmelden_wiederholen():
    import socket
    zu = socket.socket()
    zu.bind(("127.0.0.1", 0))
    tot = "http://127.0.0.1:%d" % zu.getsockname()[1]
    zu.close()
    async with Umgebung() as u:
        _, a = u.neu("Alt")
        _, b = u.neu("Neu")
        async with Oertlich(u.url, a) as o:
            assert (await o.c.get("/push", params=o.kamailio())).json() == {"delivered": "zentrale"}
            # Zentrale weg: Auftrag bleibt mit Versuchszähler und frühestem Zeitpunkt
            o.weiter.url = tot
            o.auftrag({"time": _zeit.time(), "art": "abmelden", "instanz": U_INST, "tokens": [TOK2, "kein-token"]})
            await o.outbox_einmal(dauer=0.5)
            jobs = o.auftraege()
            assert len(jobs) == 1, jobs
            j = jobs[0]
            assert j["art"] == "abmelden" and j["versuch"] == 1 and sorted(j["tokens"]) == sorted([TOK, TOK2]), j
            assert 50 < j["ab"] - _zeit.time() <= 60, j
            assert (await u.push(b)).status_code == 403
            # noch nicht fällig: bleibt liegen, auch mit Zentrale
            o.weiter.url = u.url
            await o.outbox_einmal(dauer=0.3)
            assert o.auftraege() == [j], o.auftraege()
            # fällig, Zentrale wieder da: abgemeldet (TOK2 gehörte niemandem: 200 abgemeldet=false), Auftrag weg
            j["ab"] = _zeit.time() - 1
            for f in (o.daten / "outbox").glob("*.json"):
                f.write_text(json.dumps(j))
            await o.outbox_einmal()
            assert o.auftraege() == [], o.auftraege()
        assert (await u.push(b)).status_code == 200
    # höchstens 5 Versuche, Abstände 1, 5, 30, 30 min; danach aufgeben mit Warnung
    z = weiterleitung.Zentrale(tot, Path(tempfile.mkdtemp()) / "zentrale")
    z.ordner.mkdir(parents=True)
    (z.ordner / "zentrale.json").write_text(json.dumps({"schluessel": "cpz1.00000000." + "A" * 43}))
    box = Path(tempfile.mkdtemp())
    job = {"art": "abmelden", "instanz": U_INST, "tokens": [TOK]}
    abstaende = []
    for versuch in range(1, 6):
        t0 = _zeit.time()
        await relay.abmelden_auftrag(z, job, box)
        neu = [json.loads(f.read_text()) for f in box.glob("*.json")]
        for f in box.glob("*.json"):
            f.unlink()
        if versuch < 5:
            assert len(neu) == 1 and neu[0]["versuch"] == versuch and neu[0]["tokens"] == [TOK], neu
            abstaende.append(round((neu[0]["ab"] - t0) / 60))
            job = neu[0]
        else:
            assert neu == [], neu
    assert abstaende == [1, 5, 30, 30], abstaende
    assert any("aufgegeben" in zl for zl in MIT.zeilen), MIT.zeilen[-5:]
    await z.schliessen()


async def test_enc_langer_name():
    async with Umgebung() as u:
        _, s = u.neu()
        async with Oertlich(u.url, s, geraete={U_INST: GKEY}) as o:
            for name, uri in (("N" * 300, "sip:" + "1" * 300 + "@example.de"),
                              ("Ä" * 300, "sip:" + "ü" * 300 + "@example.de"),
                              ("😀" * 300, "sip:" + "😀" * 300 + "@example.de")):
                cid = "c" * 250
                r = await o.c.get("/push", params=o.kamailio(**{"from-name-hex": name.encode().hex(),
                                                                 "from-uri": uri, "call-id": cid}))
                assert r.status_code == 200 and r.json() == {"delivered": "zentrale"}, (name[:3], r.text)
                a = u.attrappe.anfragen[-1]["json"]
                assert len(a["enc"]) <= 1024 and a["aps"]["call-id"] == cid[:200], len(a["enc"])
                # verschlüsselt mit der Call-ID, die bei der App ankommt
                klar = pushenc.entschluesseln(GKEY, cid[:200], a["enc"])
                assert name.startswith(klar["display-name"]) and uri.startswith(klar["from-uri"]), klar
                assert len(klar["display-name"]) <= 200 and len(klar["display-name"]) >= 50, klar


async def alle():
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    for name, f in tests:
        await f()
        print("ok", name)


if __name__ == "__main__":
    asyncio.run(alle())
    print("ok")
