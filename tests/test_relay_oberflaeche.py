"""Verwaltung des zentralen Push-Dienstes im Browser (oberflaeche.py) und Android (FCM) über die Zentrale.

Zum Ansehen im Browser (Port 8193 Dienst, 8194 nachgebautes Pocket ID):
  docker run --rm -p 127.0.0.1:8193:8193 -p 127.0.0.1:8194:8194 -v "$PWD:/app:ro" -e PYTHONPATH=/app \\
    telrise-tests python tests/test_relay_oberflaeche.py --zeigen
"""
import asyncio, base64, hashlib, json, os, sys, tempfile, time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, os.path.dirname(__file__))
import test_relay_zentral as z          # setzt die Umgebung und den Suchpfad
import httpx, jwt
from aiohttp import web
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
import oberflaeche, relay, zentrale

FCM = "cAbC1:" + "Xy_-" * 12
K = {"X-Telrise-Request": "1"}


def rsa_neu():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def pem(k) -> str:
    return k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                           serialization.NoEncryption()).decode()


def konto(**mehr) -> dict:
    return {"type": "service_account", "project_id": "demo-projekt", "private_key": pem(rsa_neu()),
            "client_email": "push@demo-projekt.iam.gserviceaccount.com",
            "token_uri": "https://oauth2.googleapis.com/token", **mehr}


class Anbieter:
    """Nachgebautes Pocket ID, dazu Google (Token und Versand)."""

    def __init__(self):
        self.key, self.fremd = rsa_neu(), rsa_neu()
        self.gruppen, self.codes, self.fcm, self.fcm_antwort = ["telrise-admins"], {}, [], (200, "{}")
        self.falsch = {}            # überschreibt Felder im ID-Token
        self.signieren = None

    async def start(self, port=0, host="127.0.0.1"):
        app = web.Application()
        r = app.router
        r.add_get("/.well-known/openid-configuration", self.meta)
        r.add_get("/jwks", self.jwks)
        r.add_get("/authorize", self.authorize)
        r.add_post("/token", self.token)
        r.add_post("/google", self.google)
        r.add_post("/v1/projects/{p}/messages:send", self.senden)
        self.runner = web.AppRunner(app, access_log=None)
        await self.runner.setup()
        site = web.TCPSite(self.runner, host, port)
        await site.start()
        self.url = "http://localhost:%d" % site._server.sockets[0].getsockname()[1]

    async def meta(self, _):
        return web.json_response({"issuer": self.url, "authorization_endpoint": self.url + "/authorize",
                                  "token_endpoint": self.url + "/token", "jwks_uri": self.url + "/jwks"})

    async def jwks(self, _):
        j = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(self.key.public_key()))
        return web.json_response({"keys": [{**j, "kid": "k1", "alg": "RS256", "use": "sig"}]})

    async def authorize(self, request):
        code = base64.urlsafe_b64encode(os.urandom(12)).decode()
        self.codes[code] = dict(request.query)
        return web.Response(status=302, headers={
            "Location": f"{request.query['redirect_uri']}?code={code}&state={request.query['state']}"})

    async def token(self, request):
        d = await request.post()
        q = self.codes.pop(d["code"], None)
        auth = base64.b64decode(request.headers["Authorization"].split()[1]).decode()
        ch = base64.urlsafe_b64encode(hashlib.sha256(d["code_verifier"].encode()).digest()).rstrip(b"=").decode()
        if not q or ch != q["code_challenge"] or auth != "push:geheim" or d["redirect_uri"] != q["redirect_uri"]:
            return web.json_response({"error": "invalid_grant"}, status=400)
        jetzt = int(time.time())
        t = {"iss": self.url, "aud": "push", "sub": "u1", "iat": jetzt, "exp": jetzt + 300, "nonce": q["nonce"],
             "name": "Test Person", "groups": self.gruppen, **self.falsch}
        return web.json_response({"access_token": "a", "id_token": jwt.encode(
            t, self.signieren or self.key, algorithm="RS256", headers={"kid": "k1"})})

    async def google(self, _):
        return web.json_response({"access_token": "g", "expires_in": 3600})

    async def senden(self, request):
        self.fcm.append((request.match_info["p"], await request.json()))
        return web.Response(status=self.fcm_antwort[0], text=self.fcm_antwort[1])


class Dienst:
    def __init__(self, port=0, host="127.0.0.1", apns_url=None):
        self.port, self.host, self.daten = port, host, Path(tempfile.mkdtemp())

    async def __aenter__(self):
        self.a = Anbieter()
        await self.a.start(self.port and self.port + 1, self.host)
        self.apple = z.Attrappe()
        await self.apple.start()
        cfg = relay.Config(data_dir=str(self.daten), rolle="zentral", apns_url=self.apple.url, fcm_url=self.a.url)
        self.apns, self.fcm = relay.APNs(cfg), relay.FCMSender(cfg)
        self.inst = zentrale.Installationen(self.daten / "installationen.json")
        self.besitz = zentrale.TokenBesitz(self.daten / "tokens.json", 90, self.inst)
        # freier Port zuerst, weil PUBLIC_URL ihn enthält
        import socket
        s = socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1); s.bind((self.host, self.port))
        self.url = "http://localhost:%d" % s.getsockname()[1]
        os.environ.update(PUBLIC_URL=self.url, OIDC_ISSUER=self.a.url, OIDC_CLIENT_ID="push",
                          OIDC_CLIENT_SECRET="geheim")
        app = zentrale.build_zentrale_app(cfg, self.apns, self.inst, zentrale.Mengenlimit(1000), self.besitz,
                                          fcm=self.fcm)
        self.runner = web.AppRunner(app, access_log=None)
        await self.runner.setup()
        await web.SockSite(self.runner, s).start()
        self.c = httpx.AsyncClient(base_url=self.url, timeout=10)
        return self

    async def __aexit__(self, *_):
        await self.c.aclose()
        await self.apns.client.aclose()
        for r in (self.runner, self.a.runner, self.apple.runner):
            await r.cleanup()

    async def anmelden(self, c=None) -> str:
        """→ Ziel der letzten Umleitung („/“ = angemeldet)"""
        c = c or self.c
        r = await c.get("/auth/start")
        r = await c.get(r.headers["location"])
        return (await c.get(r.headers["location"])).headers["location"]


async def test_anmeldung():
    async with Dienst() as d:
        r = await d.c.get("/")
        assert r.status_code == 200 and "Mit Pocket ID anmelden" in r.text and "{{" not in r.text
        assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
        for m, p in (("GET", "/verwaltung/stand"), ("PUT", "/verwaltung/apns"), ("DELETE", "/verwaltung/fcm"),
                     ("POST", "/verwaltung/installationen"), ("POST", "/verwaltung/pruefen")):
            assert (await d.c.request(m, p, headers=K, json={"name": "x"})).status_code == 401, p
        assert d.inst.liste() == []
        # alles, was am ID-Token falsch sein kann
        d.a.gruppen = ["andere"]
        assert await d.anmelden() == "/?fehler=gruppe"
        d.a.gruppen = ["telrise-admins"]
        for falsch in ({"aud": "fremd"}, {"iss": "http://fremd"}, {"nonce": "x"}, {"exp": 1}):
            d.a.falsch = falsch
            assert await d.anmelden() == "/?fehler=gescheitert", falsch
        d.a.falsch, d.a.signieren = {}, d.a.fremd
        assert await d.anmelden() == "/?fehler=gescheitert"
        d.a.signieren = None
        r = await d.c.get("/auth/start")
        rueck = (await d.c.get(r.headers["location"])).headers["location"]
        async with httpx.AsyncClient() as fremd:                  # state eines anderen Browsers
            assert (await fremd.get(rueck)).headers["location"] == "/?fehler=abgelaufen"
        assert (await d.c.get("/verwaltung/stand")).status_code == 401
        assert await d.anmelden() == "/"
        s = (await d.c.get("/verwaltung/stand")).json()
        assert s["name"] == "Test Person" and s["apns"] is None and s["fcm"] is None
        # ohne eigene Kopfzeile oder von fremder Seite: nichts
        for k in ({}, {**K, "Origin": "https://fremd.example"}):
            assert (await d.c.post("/verwaltung/installationen", json={"name": "x"}, headers=k)).status_code == 403
        assert d.inst.liste() == []
        assert (await d.c.post("/auth/abmelden", headers=K)).status_code == 200
        assert (await d.c.get("/verwaltung/stand")).status_code == 401


async def test_verwaltung_und_fcm():
    async with Dienst() as d:
        assert await d.anmelden() == "/"
        # Anlage: Schlüssel nur in dieser einen Antwort, gilt sofort, gesperrt sofort nicht mehr
        r = await d.c.post("/verwaltung/installationen", json={"name": "Büro"}, headers=K)
        j = r.json()
        auth = {"Authorization": "Bearer " + j["schluessel"]}
        assert (await d.c.get("/v1/ich", headers=auth)).json()["name"] == "Büro"
        assert j["schluessel"] not in (await d.c.get("/verwaltung/stand")).text
        assert (await d.c.post("/verwaltung/installationen", json={"name": ""}, headers=K)).status_code == 400

        # fail2ban: kein Stand, frischer Stand, veralteter Stand
        async def sperren():
            return (await d.c.get("/verwaltung/stand")).json()["sperren"]
        os.environ["RELAY_F2B_DATEI"] = str(d.daten / "f2b-web.log")
        assert await sperren() is None
        f = {"zeit": int(time.time()), "an": True, "jails": ["telrise"], "versuche": [],
             "sperren": [{"jail": "telrise", "ip": "203.0.113.5", "seit": 1, "bis": 2}]}
        (d.daten / "sperren.json").write_text(json.dumps(f))
        assert (await sperren())["sperren"][0]["ip"] == "203.0.113.5"
        (d.daten / "sperren.json").write_text(json.dumps({**f, "zeit": f["zeit"] - 90}))
        assert await sperren() is None
        del os.environ["RELAY_F2B_DATEI"]

        # APNs
        async def apns(**k):
            return await d.c.put("/verwaltung/apns", headers=K, json=k)
        assert (await apns(pem="kaputt", key_id="ABCDE12345", team_id="TEAM123456")).status_code == 400
        assert (await apns(key_id="ABCDE12345", team_id="TEAM123456")).status_code == 400
        r = await apns(pem=z.p8().decode(), key_id="ABCDE12345", team_id="TEAM123456")
        assert r.json()["apns"]["quelle"] == "upload" and "PRIVATE" not in r.text, r.text
        d.apple.antworten = [(400, '{"reason":"BadDeviceToken"}')] * 2
        r = (await d.c.post("/verwaltung/pruefen", json={"art": "apns"}, headers=K)).json()
        assert r["ok"] is True, r
        d.apple.antworten = [(403, '{"reason":"InvalidProviderToken"}')] * 2
        r = (await d.c.post("/verwaltung/pruefen", json={"art": "apns"}, headers=K)).json()
        assert r["ok"] is False and "InvalidProviderToken" in r["text"], r
        d.apple.antworten = []

        # FCM
        async def fcm(x):
            return await d.c.put("/verwaltung/fcm", headers=K, json={"json": x})
        for x in ("kein json", "{}", json.dumps(konto(private_key="x")),
                  json.dumps(konto(token_uri="https://fremd.example")), json.dumps(konto(project_id="../x"))):
            assert (await fcm(x)).status_code == 400, x[:20]
        push = {"art": "fcm", "token": FCM, "data": {"type": "call", "call-id": "c1"}}
        assert (await d.c.post("/v1/push", json=push, headers=auth)).status_code == 503
        r = await fcm(json.dumps(konto()))
        assert r.json()["fcm"]["projekt"] == "demo-projekt" and "PRIVATE" not in r.text, r.text
        pfad = Path(d.fcm.path)
        assert pfad.stat().st_mode & 0o777 == 0o600
        pfad.write_text(json.dumps(konto(token_uri=d.a.url + "/google")))     # statt Google die Attrappe
        os.utime(pfad, (1, 1))
        assert (await d.c.get("/health")).json() == {"ok": True, "apns": True, "fcm": True, "rolle": "zentral"}
        r = await d.c.post("/v1/push", json=push, headers=auth)
        assert r.json() == {"zugestellt": True}, r.text
        projekt, n = d.a.fcm[-1]
        assert projekt == "demo-projekt" and n["message"]["token"] == FCM and n["message"]["data"]["call-id"] == "c1", n
        s = (await d.c.get("/verwaltung/stand")).json()
        assert s["installationen"][0]["geraete"] == 1, s

        # Kette: Anlage ohne eigenen FCM-Schlüssel, Anruf und Mitteilung
        async with z.Oertlich(d.url, j["schluessel"]) as o:
            r = await o.c.get("/push", params={"pn-provider": "fcm", "pn-prid": FCM, "pn-param": "demo-projekt",
                                               "call-id": "c2", "from-uri": "sip:21@x", "uid": z.U_UID})
            assert r.status_code == 200, r.text
            assert d.a.fcm[-1][1]["message"]["data"]["call-id"] == "c2", d.a.fcm[-1]
            o.auftrag({"time": time.time(), "provider": "fcm", "token": FCM, "data": {"type": "held"}})
            await o.outbox_einmal()
            assert d.a.fcm[-1][1]["message"]["data"]["type"] == "held", d.a.fcm[-1]

        # fremde Anlage: Token gehört der ersten; nach „nicht mehr registriert“ ist es frei
        k2 = {"Authorization": "Bearer " + d.inst.neu("Zwei")[1]}
        assert (await d.c.post("/v1/push", json=push, headers=k2)).status_code == 403
        d.a.fcm_antwort = (404, '{"error":{"details":[{"errorCode":"UNREGISTERED"}]}}')
        assert (await d.c.post("/v1/push", json=push, headers=auth)).status_code == 502
        d.a.fcm_antwort = (200, "{}")
        assert (await d.c.post("/v1/push", json=push, headers=k2)).status_code == 200
        assert (await d.c.post("/v1/abmelden", json={"token": FCM}, headers=k2)).status_code == 200
        assert (await d.c.post("/v1/push", json=push, headers=auth)).status_code == 200

        assert (await d.c.post(f"/verwaltung/installationen/{j['id']}/sperren", headers=K)).status_code == 200
        assert (await d.c.get("/v1/ich", headers=auth)).status_code == 401
        assert (await d.c.post("/verwaltung/installationen/00000000/sperren", headers=K)).status_code == 404
        for art in ("apns", "fcm"):
            assert (await d.c.delete("/verwaltung/" + art, headers=K)).json()[art] is None
        # „push-request“ schreibt der örtliche Relay der Anlage, nicht die Zentrale
        text = "\n".join(x for x in z.MIT.zeilen if not x.startswith("push-request"))
        for geheim in (j["schluessel"], FCM, "PRIVATE"):
            assert geheim not in text, geheim[:8]


async def test_ohne_einrichtung():
    for n in ("PUBLIC_URL", "OIDC_ISSUER", "OIDC_CLIENT_ID"):
        w = {"public_url": "https://p.example", "issuer": "https://i.example", "client_id": "c"}
        assert oberflaeche.Einstellungen(**w).fehlt() == []
        for leer in ("", *(["http://p.example"] if n != "OIDC_CLIENT_ID" else [])):
            w2 = {**w, {"PUBLIC_URL": "public_url", "OIDC_ISSUER": "issuer", "OIDC_CLIENT_ID": "client_id"}[n]: leer}
            assert oberflaeche.Einstellungen(**w2).fehlt(), (n, leer)
    async with z.Umgebung() as u:                        # ohne Umgebung keine Wege
        assert (await u.c.get("/")).status_code == 404 and (await u.c.get("/verwaltung/stand")).status_code == 404


async def test_update():
    """Karte „Version und Updates“: Die Oberfläche schreibt nur den Wunsch, der Dienst update den Stand"""
    import json, os, tempfile, time
    o = Path(tempfile.mkdtemp())
    os.environ.update(RELAY_UPDATE_WUNSCH=str(o / "w.json"), RELAY_UPDATE_STAND=str(o / "s.json"))
    try:
        async with Dienst() as d:
            assert (await d.c.put("/verwaltung/update", json={"jetzt": True}, headers=K)).status_code == 401
            await d.anmelden()
            assert (await d.c.get("/verwaltung/stand")).json()["update"] is None        # Stack ohne Dienst update
            (o / "s.json").write_text(json.dumps({"zeit": time.time(), "version": "a" * 40, "ziel": "", "stand": "aktuell"}))
            u = (await d.c.get("/verwaltung/stand")).json()["update"]
            assert u["auto"] is True and u["alt"] is False and u["version"] == "a" * 40, u
            assert (await d.c.put("/verwaltung/update", json={"auto": False})).status_code == 403       # ohne X-Telrise-Request
            assert (await d.c.put("/verwaltung/update", json={"auto": False}, headers=K)).status_code == 200
            assert (await d.c.put("/verwaltung/update", json={"jetzt": True}, headers=K)).status_code == 200
            w = json.loads((o / "w.json").read_text())
            assert w["auto"] is False and len(w) == 2, w
            assert (await d.c.put("/verwaltung/update", json={"auto": "nein"}, headers=K)).status_code == 400
    finally:
        del os.environ["RELAY_UPDATE_WUNSCH"], os.environ["RELAY_UPDATE_STAND"]


async def zeigen():
    async with Dienst(8193, "0.0.0.0") as d:
        d.apple.antworten = [(400, '{"reason":"BadDeviceToken"}')] * 50
        d.inst.neu("telefon")
        print(d.url, flush=True)
        while True:
            await asyncio.sleep(3600)


async def alle():
    for f in (test_anmeldung, test_verwaltung_und_fcm, test_update, test_ohne_einrichtung):
        await f()
        print("ok", f.__name__)


if __name__ == "__main__":
    asyncio.run(zeigen() if "--zeigen" in sys.argv else alle())
