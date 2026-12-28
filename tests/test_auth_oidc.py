"""Anmeldung über Pocket ID in der Installation ohne CME (auth._PocketId) gegen einen nachgebauten Anbieter."""
import base64
import hashlib
import io
import json
import os
import sys
import tempfile
import threading
import time
from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
for k in list(os.environ):
    if k.startswith(("OIDC", "POCKET", "AUTH_", "ADMIN_", "TELRISE_WEB", "TELRISE_ANMELDUNG")):
        del os.environ[k]
os.environ.update(ANLAGE="asterisk", TELRISE_SECRET_KEY="t", TRAEFIK_IP="172.29.89.14", TELRISE_PUBLIC_URL="https://anlage.example.com")
from flask import Flask, jsonify
from joserfc import jwt
from joserfc.jwk import RSAKey

import anmeldung
import auth
import portal
from db import open_db

fehler = 0
PW = "eigenes-passwort"
SECRET = "ganz-geheimes-secret"


def check(cond, msg):
    global fehler
    if not cond:
        fehler += 1
        print("FEHLER:", msg, file=sys.__stdout__)


# ---------------------------------------------------------------- nachgebauter Anbieter
KEY = RSAKey.generate_key(2048, {"kid": "k1", "use": "sig", "alg": "RS256"})


class Idp(BaseHTTPRequestHandler):
    konto: dict = {}                     # was der Anbieter über den Benutzer sagt
    nur_userinfo: tuple = ()             # diese Angaben fehlen im ID-Token
    anders: dict = {}                    # überschreibt Angaben im ID-Token (iss, aud, nonce, exp)
    codes: dict = {}
    auth: list = []

    def log_message(self, *a):
        pass

    def antwort(self, d, code=200):
        b = json.dumps(d).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        pfad = urlsplit(self.path).path
        if pfad == "/.well-known/openid-configuration":
            self.antwort({"issuer": ISS, "authorization_endpoint": ISS + "/authorize", "token_endpoint": ISS + "/token",
                          "userinfo_endpoint": ISS + "/userinfo", "jwks_uri": ISS + "/jwks",
                          "id_token_signing_alg_values_supported": ["RS256"], "response_types_supported": ["code"]})
        elif pfad == "/jwks":
            self.antwort({"keys": [KEY.as_dict(private=False)]})
        elif pfad == "/userinfo":
            self.antwort(Idp.konto)
        else:
            self.antwort({}, 404)

    def do_POST(self):
        f = {k: v[0] for k, v in parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode()).items()}
        Idp.auth.append((self.headers.get("Authorization", ""), f))
        q = Idp.codes.pop(f.get("code"), None)
        pruefung = base64.urlsafe_b64encode(hashlib.sha256(f.get("code_verifier", "").encode()).digest()).rstrip(b"=").decode()
        if not q or q["code_challenge"] != pruefung or q["redirect_uri"] != f.get("redirect_uri"):
            return self.antwort({"error": "invalid_grant"}, 400)
        jetzt = int(time.time())
        c = {"iss": ISS, "aud": q["client_id"], "iat": jetzt, "exp": jetzt + 300, "nonce": q["nonce"],
             **{k: v for k, v in Idp.konto.items() if k not in Idp.nur_userinfo}, **Idp.anders}
        self.antwort({"access_token": "at", "token_type": "Bearer", "expires_in": 300,
                      "id_token": jwt.encode({"alg": "RS256", "kid": "k1"}, c, KEY)})


srv = ThreadingHTTPServer(("127.0.0.1", 0), Idp)
threading.Thread(target=srv.serve_forever, daemon=True).start()
ISS = f"http://127.0.0.1:{srv.server_address[1]}"


# ---------------------------------------------------------------- Anlage
def app_mit():
    cfg = Path(tempfile.mkdtemp())
    db = open_db(cfg)
    db.put("anmeldung", {"hash": auth.passwort_hash(PW)})
    app = Flask("t", static_folder=None)
    app.testing = True
    app.config["AUTH"] = auth.setup_auth(app, Path(ROOT), "", "", einmal_dir=cfg)

    @app.get("/api/x")
    def x():
        return jsonify(wer=app.config["AUTH"]["whoami"]())
    e = anmeldung.Einstellungen(cfg)
    return app, db, e


def einstellen(e, **w):
    """wie der Tab Anmeldung; https gilt nur für die Eingabe, der Anbieter hier spricht http"""
    alt = anmeldung.issuer_pruefen
    anmeldung.issuer_pruefen = lambda x: x
    try:
        e.oidc_schreiben({"an": True, "issuer": ISS, "client_id": "cme", "label": "Pocket ID", "admin_gruppe": "telrise-admins",
                          "gruppe": "", "secret": SECRET, **w})
    finally:
        anmeldung.issuer_pruefen = alt


def innen(app):
    c = app.test_client()
    c.environ_base["REMOTE_ADDR"] = "192.168.10.5"
    return c


def aussen(app):
    c = app.test_client()
    c.environ_base.update({"REMOTE_ADDR": "172.29.89.14", "HTTP_X_FORWARDED_FOR": "203.0.113.5", "HTTP_X_FORWARDED_PROTO": "https"})
    return c


def meldung(r):
    return unquote(r.headers["Location"].split("error=", 1)[1]) if "error=" in r.headers.get("Location", "") else ""


def anmelden(c, konto, nur_userinfo=(), anders=None, kaputt=None, weiter="/"):
    """Ganze Anmeldung; liefert die Meldung der Anmeldeseite oder "" """
    Idp.konto, Idp.nur_userinfo, Idp.anders = konto, nur_userinfo, anders or {}
    r = c.get("/auth/login/oidc?next=" + weiter)
    if meldung(r) or not r.headers["Location"].startswith(ISS):
        return meldung(r) or r.headers["Location"]
    q = {k: v[0] for k, v in parse_qs(urlsplit(r.headers["Location"]).query).items()}
    code = f"code{time.monotonic_ns()}"
    Idp.codes[code] = q
    c.frage = q
    r = c.get(f"/auth/callback/oidc?code={code}&state={kaputt or q['state']}")
    c.ziel = r.headers.get("Location", "")
    return meldung(r)


def wer(c):
    r = c.get("/api/x")
    return r.get_json()["wer"] if r.status_code == 200 else None


ANNA = {"sub": "s-anna", "email": "Anna@Example.com", "email_verified": True, "name": "Anna", "groups": ["users"]}
BERT = {"sub": "s-bert", "email": "bert@example.com", "email_verified": True, "name": "Bert", "groups": ["telrise-admins"]}
protokoll = io.StringIO()

with redirect_stdout(protokoll):
    app, db, e = app_mit()
    c = innen(app)
    check(c.get("/api/auth/info").get_json()["providers"] == [], "ab Werk kein Knopf")
    check("Unbekannter" in meldung(c.get("/auth/login/oidc")), "ab Werk keine Anmeldung")
    einstellen(e)
    info = c.get("/api/auth/info").get_json()
    check(info["providers"] == [{"name": "oidc", "label": "Pocket ID"}], f"Knopf ohne Neustart {info}")

    # öffentliche HTTPS-Adresse: von http://… aus erst dorthin, dort beginnt die Anmeldung ohne Schleife
    os.environ["TELRISE_PUBLIC_URL"] = "https://anlage.example.com"
    r = c.get("/auth/login/oidc?next=/me")
    check(r.status_code == 302 and r.headers["Location"] == "https://anlage.example.com/auth/login/oidc?next=/me", f"zur HTTPS-Adresse {r.headers}")
    r = c.get("/auth/login/oidc?next=/me", base_url="https://anlage.example.com")
    check(r.status_code == 302 and not r.headers["Location"].startswith("https://anlage.example.com"), f"dort zu Pocket ID {r.headers}")
    del os.environ["TELRISE_PUBLIC_URL"]
    # ohne eingestellte Adresse gilt der Name aus dem Zertifikat
    os.environ["SIP_GW_NAME"] = "telefon.example.com"
    r = c.get("/auth/login/oidc?next=/me")
    check(r.headers["Location"] == "https://telefon.example.com/auth/login/oidc?next=/me", f"Name aus dem Zertifikat {r.headers}")
    del os.environ["SIP_GW_NAME"]

    # ohne AD: jeder, den Pocket ID zulässt
    check(anmelden(c, ANNA, weiter="/me") == "" and c.ziel == "/me", "Anmeldung")
    check(c.frage["redirect_uri"] == "http://localhost/auth/callback/oidc" and c.frage["code_challenge_method"] == "S256", "PKCE, Adresse")
    w = wer(c)
    check(w and w["email"] == "anna@example.com" and w["key"] == "anna@example.com" and w["admin"] is False, f"Benutzer {w}")
    check(w and "sub" not in w and "oidc" not in w, "sub und Stand bleiben intern")
    check(db.get("telrise-users", {})["users"]["anna@example.com"] == {"numbers": [], "sub": {"issuer": ISS, "sub": "s-anna"}}, "gebunden")
    for boese in ("/%5Cevil.example", "/%09/evil.example", "//evil.example"):
        f = innen(app)
        anmelden(f, ANNA, weiter=boese)
        check(f.ziel == "/", f"keine fremde Seite: {f.ziel!r}")
    b = innen(app)
    check(anmelden(b, BERT) == "" and wer(b)["admin"] is True, "Admin über die Gruppe")
    check(anmelden(innen(app), {**ANNA, "sub": "fremd"}) != "", "gleiche Adresse, anderes Konto")
    check("andere" in anmelden(innen(app), {**ANNA, "email": "neu@example.com"}), "ein Konto nur an einem Benutzer")
    u = innen(app)
    check(anmelden(u, BERT, nur_userinfo=("groups", "email", "name")) == "" and wer(u)["admin"], "Angaben nur in userinfo")
    for art in ({k: v for k, v in ANNA.items() if k != "email"}, {**ANNA, "email": ""}, {**ANNA, "email": "kein Name"}):
        check("keine E-Mail" in anmelden(innen(app), art), "ohne E-Mail abgelehnt")
    check(anmelden(innen(app), {**ANNA, "email_verified": False}) == "", "nicht bestätigte Adresse geht")
    for k in ({"iss": "http://boese"}, {"aud": "andere"}, {"nonce": "falsch"}, {"exp": int(time.time()) - 900}):
        x = innen(app)
        check("gescheitert" in anmelden(x, ANNA, anders=k) and wer(x) is None, f"ID-Token abgelehnt: {k}")
    x = innen(app)
    check("gescheitert" in anmelden(x, ANNA, kaputt="fremd") and wer(x) is None, "fremder state")
    check("gescheitert" in meldung(innen(app).get("/auth/callback/oidc?error=access_denied")), "abgebrochen")
    check(anmelden(innen(app), ANNA, weiter="//boese.example") == "", "Ziel geprüft")
    y = innen(app)
    anmelden(y, ANNA, weiter="//boese.example")
    check(y.ziel == "/", f"nie auf fremde Seiten: {y.ziel}")

    # Passwort der Verwaltung nicht über Pocket ID
    check(b.post("/api/auth/passwort", json={"alt": PW, "neu": "neues-passwort-1"}).status_code == 401
          and b.post("/auth/local", json={"username": "admin", "password": PW}).status_code == 200, "kein Passwortwechsel")
    anmelden(b, BERT)

    # erlaubte Gruppe
    einstellen(e, gruppe="Telefon")
    check(wer(c) is None and wer(b) is None, "geänderte Gruppe beendet Sitzungen")
    check("Gruppe" in anmelden(innen(app), ANNA), "nicht in der Gruppe")
    check(anmelden(innen(app), {**ANNA, "groups": ["telefon"]}) == "", "Gruppe ohne Groß/Klein")
    check(anmelden(innen(app), {**ANNA, "groups": "telefon"}) == "", "Gruppe als Text")
    einstellen(e, admin_gruppe="")
    check(anmelden(b, BERT) == "" and wer(b)["admin"] is False, "ohne Admin-Gruppe niemand Administrator")

    # ausschalten
    einstellen(e)
    anmelden(c, ANNA)
    einstellen(e, an=False)
    check(wer(c) is None and "Unbekannter" in meldung(c.get("/auth/login/oidc")), "Aus beendet die Sitzung sofort")
    einstellen(e)
    check(wer(c) is None, "wieder an belebt keine alte Sitzung")

    # mit AD
    with portal.LOCK:
        d = db.get("telrise-users", {})
        d["users"] = {"anna@example.com": {"numbers": ["21"], "zuordnung": "ad", "ad": {"guid": "g1", "nummer": "21"}},
                      "hand@example.com": {"numbers": ["22"]}}
        db.put("telrise-users", d)
    db.put("anmeldung-ad", {"an": True, "frei": True})
    check(e.ad_aktiv(), "AD aktiv")
    einstellen(e, gruppe="Telefon")
    check(anmelden(c, ANNA) == "" and wer(c), "im AD; die Gruppe zählt dann nicht")
    h = innen(app)
    check(anmelden(h, {**ANNA, "sub": "s-hand", "email": "hand@example.com"}) != "", "mit AD nur Abgeglichene, auch wenn von Hand eingetragen")
    check(anmelden(innen(app), BERT) != "", "weder AD noch von Hand")
    check("bert@example.com" not in db.get("telrise-users", {})["users"], "Abgelehnte hinterlassen keinen Eintrag")

    def aendern(key, **w):
        with portal.LOCK:
            d = db.get("telrise-users", {})
            d["users"][key].update(w)
            db.put("telrise-users", d)
    aendern("anna@example.com", gesperrt=True)
    check(wer(c) is None, "Sperre wirkt in der laufenden Sitzung")
    check(anmelden(innen(app), ANNA) != "", "gesperrt")
    aendern("anna@example.com", gesperrt=False)
    check(anmelden(c, ANNA) == "", "wieder frei")
    aendern("anna@example.com", sub=None)
    check(wer(c) is None, "gelöste Bindung beendet die Sitzung")
    check(anmelden(c, {**ANNA, "sub": "s-neu"}) == "", "nach dem Lösen neues Konto")
    with portal.LOCK:
        d = db.get("telrise-users", {})
        del d["users"]["anna@example.com"]
        db.put("telrise-users", d)
    check(wer(c) is None, "entfernter Benutzer fliegt hinaus")

    # von außen
    a = aussen(app)
    check(a.get("/api/auth/info").get_json()["providers"] == [], "von außen kein Knopf")
    check("Von außen" in meldung(a.get("/auth/login/oidc")) and "Von außen" in meldung(a.get("/auth/callback/oidc?code=x&state=y")), "gesperrt")
    with portal.LOCK:
        d = db.get("telrise-users", {})
        d["users"]["hand@example.com"]["ad"] = {"guid": "g2", "nummer": ""}
        db.put("telrise-users", d)
    check(anmelden(h, {**ANNA, "sub": "s-hand", "email": "hand@example.com"}) == "", "abgeglichen")
    keks = h.get_cookie("session") or h.get_cookie("telrise_session")
    if keks:
        a.set_cookie(keks.key, keks.value)
    check(keks and a.get("/api/x").status_code != 200, "Sitzung von innen gilt außen nicht")

    # ohne Secret (öffentlicher Client), dann Pocket ID tot
    einstellen(e, secret="", secret_loeschen=True)
    check(anmelden(h, {**ANNA, "sub": "s-hand", "email": "hand@example.com"}) == "" and "client_secret" not in Idp.auth[-1][1]
          and not Idp.auth[-1][0], "öffentlicher Client mit PKCE")
    srv.shutdown()
    srv.server_close()
    app2, db2, e2 = app_mit()
    einstellen(e2)
    t = innen(app2)
    r = t.get("/auth/login/oidc")
    check("nicht erreichbar" in meldung(r), f"Pocket ID tot: {r.status_code}")
    check(t.post("/auth/local", json={"username": "admin", "password": PW}).status_code == 200 and wer(t)["admin"], "admin geht immer")

# Endet die Sitzung genau zwischen require_login und der Rollenprüfung (Sperre durch den Abgleich): nie durchlassen
app3 = Flask("t3", static_folder=None)
app3.config["AUTH"] = auth.setup_auth(app3, Path(ROOT), "admin", "x", einmal_dir=None)
app3.config["AUTH"]["whoami"] = lambda: None
portal.register(app3, None, True, Path(tempfile.mkdtemp()))
k = app3.test_client()
with k.session_transaction() as s:
    s["user"] = {"name": "Anna", "email": "anna@example.com", "provider": "x", "admin": False}
check(k.get("/api/users").status_code == 401 and k.get("/").status_code == 302, "Sitzung endet zwischen den Prüfungen")
check(k.get("/login").status_code == 200, "Anmeldeseite bleibt offen")
# Wechsel auf TELRISE_WEB_PASS mit altem Cookie von Pocket ID: abmelden statt Fehler 500
app4 = Flask("t4", static_folder=None)
app4.config["AUTH"] = auth.setup_auth(app4, Path(ROOT), "admin", "x", einmal_dir=None)
k = app4.test_client()
with k.session_transaction() as s:
    s["user"] = {"name": "Anna", "email": "anna@example.com", "provider": "Pocket ID", "oidc": "x"}
check(k.get("/api/users").status_code == 401, "altes Cookie")

alles = protokoll.getvalue()
check(SECRET not in alles and "@" not in alles and "s-anna" not in alles, f"Protokoll ohne Geheimnis und Adressen: {alles}")
check("nicht bestätigten" in alles, "nicht bestätigte Adresse gemeldet")
print("FEHLER" if fehler else "ok", "test_auth_oidc")
sys.exit(1 if fehler else 0)
