"""Anmeldeseite für Cisco Jabber (jabber_sso.py): vom Dienst „cisco“ über HTTPS bis zum Token, Pocket ID über die Sitzung."""
import base64
import hashlib
import http.client
import json
import os
import pathlib
import re
import ssl
import subprocess
import sys
import tempfile
import threading
import types
from urllib.parse import parse_qs, unquote, urlencode, urlsplit

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
os.environ["TELRISE_PUBLIC_URL"] = "https://telrise.example"
from flask import Flask, session  # noqa: E402
from werkzeug.serving import make_server  # noqa: E402

import adsync  # noqa: E402
import cisco_dienst  # noqa: E402
import jabber  # noqa: E402
import jabber_sso  # noqa: E402
import telefondienst  # noqa: E402

fehler = 0


def check(ok, text):
    global fehler
    print(("ok      " if ok else "FEHLER  ") + text)
    fehler += not ok


def g(n, pw, mac, modell="jabber"):
    return {"number": n, "password": pw, "art": "telefon", "cisco": {"modell": modell, "mac": mac}}


geraete = {"Mac": g("21", "GeraetMac12345", "CSFMAC"), "Win": g("21", "GeraetWin12345", "CSFWIN"), "Bea": g("22", "GeraetBea12345", "CSFBEA"),
           "Tisch": g("21", "GeraetTisch123", "001122334455", "8845")}
daten = {"telrise-users": {"users": {
    "anna@example.net": {"numbers": ["21"], "name": "Anna A", "ad": {"guid": "g-anna"}},
    "bea@example.net": {"numbers": ["22"], "name": "Bea B", "ad": {"guid": "g-bea"}},
    "carl@example.net": {"numbers": ["21"], "name": "Carl C", "gesperrt": True, "ad": {"guid": "g-carl"}}}}}
db = types.SimpleNamespace(get=lambda k, d=None: daten.get(k, d), put=daten.__setitem__)
app = Flask("t")
app.secret_key = "nur-im-test"
app.config["PHONEAPP_MOBILE"] = {"mobiles": lambda: geraete}
oidc = {"an": True, "label": "Pocket ID"}
app.config["ANMELDUNG"] = types.SimpleNamespace(ad=lambda: {"an": True}, ad_werte=dict, oidc=lambda: oidc)
AD = {"g-anna": "ad-anna", "g-bea": "ad-bea", "g-carl": "ad-carl"}
adsync.kennwort_pruefen = lambda w, guid, kennwort, **k: AD[guid] == kennwort
jabber.register(app, types.SimpleNamespace(geheim=1, numbers=lambda: [{"number": "21", "name": "Anna"}], db=db))


@app.get("/test/sitzung/<mail>")
def sitzung(mail):
    session["user"] = {"email": mail}
    return "ok"


# ganzer Weg: HTTPS 8443 -> Dienst cisco -> telefondienst -> jabber_sso
ordner = pathlib.Path(tempfile.mkdtemp())
(ordner / ".uds").mkdir()
subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-subj", "/CN=x", "-keyout", str(ordner / ".uds/key.pem"),
                "-out", str(ordner / ".uds/cert.pem")], check=True, capture_output=True)
web = make_server("127.0.0.1", 0, telefondienst.NurTelefone(app, {"127.0.0.1"}))
threading.Thread(target=web.serve_forever, daemon=True).start()
(ordner / ".telefondienst").write_text(f"127.0.0.1:{web.server_port}")
Dienst = next(v for v in vars(cisco_dienst).values() if isinstance(v, type) and hasattr(v, "uds_abgleich"))
dienst = Dienst(ordner, "127.0.0.1")
dienst.uds_port = 0
dienst.uds_abgleich()


def ruf(methode, pfad, inhalt=None, **kopf):
    c = http.client.HTTPSConnection("127.0.0.1", dienst.uds_port, context=ssl._create_unverified_context(), timeout=5)
    try:
        c.request(methode, pfad, inhalt, {"Host": "telrise.example:8443", **{k.replace("_", "-"): v for k, v in kopf.items()}})
        r = c.getresponse()
        return r.status, dict(r.getheaders()), r.read().decode()
    finally:
        c.close()


SSO = "/ssosp/ws/public/singleSignOn"
SEITE = "/ssosp/oauth/authorize"
FRAGE = SEITE + "?" + urlencode({"scope": "UnifiedCommunications:readwrite", "response_type": "code", "client_id": "C1", "state": "0/x",
                                 "code_challenge": base64.urlsafe_b64encode(hashlib.sha256(b"pruefwort").digest()).decode().rstrip("="), "code_challenge_method": "S256"})


def siegel(text):
    return re.search(r'name="v" value="([^"]+)"', text)[1]


def senden(benutzer, kennwort, **kopf):
    v = siegel(ruf("GET", FRAGE, **kopf)[2])
    return ruf("POST", SEITE, urlencode({"v": v, "benutzer": benutzer, "kennwort": kennwort}), **kopf)


def tauschen(methode="GET", **werte):
    w = urlencode({"client_id": "C1", "code_verifier": "pruefwort", **werte})
    r = ruf("GET", "/ssosp/token/access_token?" + w) if methode == "GET" else ruf("POST", "/ssosp/token/access_token", w)
    return r[0], json.loads(r[2])


def code(antwort):
    u = urlsplit(antwort[1].get("Location", ""))
    return u._replace(fragment="").geturl(), {k: w[0] for k, w in parse_qs(u.fragment).items()}


def token(antwort):
    """Weg von Jabber: Code aus der Adresse, dann Token"""
    wo, t = code(antwort)
    return wo, {**t, **(tauschen(grant_type="authorization_code", code=t["code"])[1] if "code" in t else {})}


def TK(name):
    return jabber_sso.token(name, geraete[name]["password"])


# aus: Jabber fragt selbst nach dem Kennwort
r = ruf("GET", SSO)
check(r[0] == 200 and 'Status enabled="false"' in r[2] and "<Uri>" not in r[2], "ausgeschaltet: SSO aus")
check(ruf("GET", FRAGE)[0] == 404, "ausgeschaltet: keine Seite")
c = app.test_client()
check(c.put("/api/anmeldung/jabber", json={"sso": "ja"}).status_code == 400, "Schalter nur true/false")
j = c.put("/api/anmeldung/jabber", json={"sso": True}).get_json()
check(j["sso"] and j["geraete"] == 3 and j["pocket_id"] == "Pocket ID", "Schalter an")
check(j["kalender"] is False and c.put("/api/anmeldung/jabber", json={"kalender": True}).get_json()["kalender"] is True and daten["jabber"]["sso"] is True, "Schalter Kalender")

r = ruf("GET", SSO)
check('Status enabled="true"' in r[2] and "<Uri>https://telrise.example:8443/ssosp/oauth/authorize</Uri>" in r[2]
      and 'RefreshToken enabled="false"' in r[2] and 'Token reuse="true"' in r[2]
      and "<redirectUriSupported>true</redirectUriSupported>" in r[2], "eingeschaltet: SSO an mit Adresse der Seite")
check("Supported>false<" in ruf("GET", SSO, User_Agent="Jabber/15.3 (Windows; Win64)")[2], "Windows: Fenster in Jabber")
r = ruf("GET", FRAGE, Accept_Language="en-US,en;q=0.9")
check(r[0] == 200 and "Sign in to Jabber" in r[2] and "Sign in with Pocket ID" in r[2] and "frame-ancestors" in r[1]["Content-Security-Policy"], "Seite englisch")
check("Anmeldung für Jabber" in ruf("GET", FRAGE, Accept_Language="de-DE")[2], "Seite deutsch")

# Kennwort des Geräts, AD-Kennwort
wo, t = token(senden("anna@example.net", "GeraetWin12345"))
check(wo == "https://telrise.example:8443/ssosp/public/oauthcb" and t["access_token"] == TK("Win") and t["state"] == "0/x"
      and t["token_type"] == "Bearer" and int(t["expires_in"]) > 3600, "Kennwort des Geräts: Token zurück an Jabber")
wo, t = token(senden("Bea@example.net", "ad-bea"))
check(t.get("access_token") == TK("Bea"), "AD-Kennwort: Token des Geräts")
check("ad-bea" not in str(t), "AD-Kennwort steht nicht in der Adresse")
check(ruf("GET", urlsplit(wo).path)[0] == 200, "Schlussseite")
B = {"Authorization": "Bearer " + t["access_token"]}
r = ruf("GET", "/ssosp/user/whoami", **B)
check(r[0] == 200 and "USERID='bea@example.net'/>" in r[2], "whoami nennt den Benutzer")
check(__import__("json").loads(r[2])["user_id"] == "bea@example.net", "whoami als JSON (Verfahren mit Code)")
r = ruf("GET", "/cucm-uds/user/bea@example.net/devices", **B)
check(r[0] == 200 and "CSFBEA<" in r[2] and "CSFMAC" not in r[2], "Geräteliste mit Token")
check(ruf("GET", "/cucm-uds/users?name=anna", **B)[0] == 200, "Verzeichnis mit Token")
check(ruf("GET", "/cucm-uds/user/anna@example.net/devices", **B)[0] == 401, "Token gilt nicht für andere Benutzer")
check(ruf("GET", "/ssosp/user/whoami", Authorization="Bearer " + jabber_sso.token("Tisch", "GeraetTisch123"))[0] == 401, "Kennwort eines Tischtelefons ist kein Token")
check(ruf("GET", "/ssosp/user/whoami")[0] == 401, "whoami ohne Token 401")

check("Geraet" not in str(t), "Kennwort des Geräts kommt nirgends vor")
check(ruf("GET", "/ssosp/user/whoami", Authorization="Bearer GeraetBea12345")[0] == 401, "Kennwort des Geräts ist kein Token")

# Code: einmal, nur mit dem Prüfwort; Erneuern
C = {"grant_type": "authorization_code"}
k = code(senden("bea@example.net", "ad-bea"))[1]["code"]
check(tauschen(**C, code=k, code_verifier="falsch")[0] == 400 and tauschen(**C, code=k)[0] == 400, "falsches Prüfwort, Code danach verbraucht")
k = code(senden("bea@example.net", "ad-bea"))[1]["code"]
r = tauschen("POST", **C, code=k)
check(r[0] == 200 and r[1]["access_token"] == TK("Bea") and tauschen(**C, code=k)[0] == 400, "Code gilt einmal (POST)")
neu = r[1]["refresh_token"]
check(tauschen(grant_type="refresh_token", refresh_token=neu)[1].get("access_token") == TK("Bea"), "Token erneuern")
check(ruf("GET", "/ssosp/user/whoami", Authorization="Bearer " + neu)[0] == 401, "Token zum Erneuern gilt nicht als Token")
check([tauschen(**w)[0] for w in ({**C, "code": "x"}, {"grant_type": "refresh_token", "refresh_token": TK("Bea")},
                                  {"grant_type": "refresh_token", "refresh_token": ""}, {"grant_type": "password"})] == [400] * 4, "Unsinn abgelehnt")
geraete["Bea"]["password"] = "GeraetNeu12345"
check(tauschen(grant_type="refresh_token", refresh_token=neu)[0] == 400, "neues Kennwort des Geräts: Erneuern abgelehnt")
geraete["Bea"]["password"] = "GeraetBea12345"

# weitere Dienste: Token ohne neue Eingabe
r = senden("bea@example.net", "ad-bea")
k = r[1]["Set-Cookie"]
check("HttpOnly" in k and "Secure" in k and "Path=/ssosp/" in k and "GeraetBea" not in k, "Cookie geschützt und ohne Kennwort")
KEKS = k.split(";")[0]
check(token(ruf("GET", FRAGE, Cookie=KEKS))[1].get("access_token") == TK("Bea"), "zweites Token ohne Eingabe")
check(ruf("GET", FRAGE, Cookie=KEKS[:-3] + "abc")[0] == 200, "gefälschtes Cookie: Seite")
geraete["Bea"]["password"] = "GeraetNeu12345"
check(ruf("GET", FRAGE, Cookie=KEKS)[0] == 200, "neues Kennwort des Geräts: Seite")
geraete["Bea"]["password"] = "GeraetBea12345"
check([ruf("GET", FRAGE, Cookie=KEKS)[0] for _ in range(9)][-1] == 200, "Endlosschleife: wieder die Seite")

# Browser des Systems (Mac): zurück über ciscojabber://, die Sitzung der Weboberfläche bleibt
MAC = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko)"
SAFARI = MAC + " Version/18.0 Safari/605.1.15"
check("Passkeys gehen in diesem Fenster nicht" in ruf("GET", FRAGE, User_Agent=MAC)[2], "Fenster von Jabber: Hinweis zu Passkeys")
check("Passkeys" not in ruf("GET", FRAGE, User_Agent=SAFARI)[2], "Browser: kein Hinweis")
wo, t = token(senden("anna@example.net", "GeraetWin12345", User_Agent=SAFARI))
check(wo == "ciscojabber://oauthcb" and t["access_token"] == TK("Win"), "Browser: zurück über ciscojabber://")
check(token(senden("anna@example.net", "GeraetWin12345", User_Agent=MAC))[0].startswith("https://"), "Fenster von Jabber: zurück über https")
c.get("/test/sitzung/bea@example.net")
v = siegel(ruf("GET", FRAGE, User_Agent=SAFARI)[2])
for _ in range(2):
    u = urlsplit(c.get("/me/jabber?" + urlencode({"v": v})).headers.get("Location", ""))
    check(token(ruf("GET", f"{u.path}?{u.query}"))[0] == "ciscojabber://oauthcb", "Browser: Pocket ID, Sitzung bleibt")
c.delete_cookie("session")

senden("CSFMAC", "GeraetMac12345")
check("USERID='anna@example.net'/>" in ruf("GET", "/ssosp/user/whoami", Authorization="Bearer " + TK("Mac"))[2],
      "whoami nach Anmeldung mit Gerätename: E-Mail-Adresse")

# mehrere Geräte
r = senden("anna@example.net", "ad-anna")
links = [x.replace("&amp;", "&") for x in re.findall(r'href="([^"]+)"', r[2])]
check(r[0] == 200 and len(links) == 2 and "Tisch" not in r[2], "zwei Jabber: Auswahl")
check(token(ruf("GET", links[0]))[1]["access_token"] == TK("Mac"), "ausgewähltes Gerät")
v_anna, g_mac = (parse_qs(urlsplit(links[0]).query)[k][0] for k in "vg")
v_seite = siegel(ruf("GET", FRAGE)[2])
check(ruf("GET", "/ssosp/oauth/geraet?" + urlencode({"v": v_seite, "g": g_mac}))[0] == 400, "Auswahl ohne Anmeldung abgelehnt")
check(ruf("GET", "/ssosp/oauth/geraet?" + urlencode({"v": v_anna, "g": "Bea"}))[0] == 400, "fremdes Gerät abgelehnt")

# falsch
r = senden("anna@example.net", "falsch<x>")
check(r[0] == 403 and "stimmt nicht" in r[2] and "falsch" not in r[2] and "Location" not in r[1], "falsches Kennwort")
check(senden("carl@example.net", "ad-carl")[0] == 403, "gesperrter Benutzer")
check(ruf("POST", SEITE, urlencode({"v": "x.y.z", "benutzer": "anna@example.net", "kennwort": "ad-anna"}))[0] == 400, "gefälschte Seite")
r = senden('"><script>', "x")
check("<script>" not in r[2], "Eingabe entschärft")

# Pocket ID: über die Weboberfläche, dort zählt die Sitzung
v = siegel(ruf("GET", FRAGE)[2])
r = ruf("GET", "/ssosp/oauth/pocketid?" + urlencode({"v": v}))
u = urlsplit(r[1].get("Location", ""))
weiter = parse_qs(u.query)["next"][0]
check(r[0] == 302 and u.netloc == "telrise.example" and u.path == "/auth/login/oidc" and weiter.startswith("/me/jabber?v="), "Pocket ID: Weg zur Anmeldung")
check(c.get(weiter).status_code == 403, "Pocket ID: ohne Sitzung nichts")
c.get("/test/sitzung/bea@example.net")
r = c.get(weiter)
u = urlsplit(r.headers.get("Location", ""))
r2 = ruf("GET", f"{u.path}?{u.query}")
check(r.status_code == 302 and u.netloc == "telrise.example:8443" and token(r2)[1]["access_token"] == TK("Bea")
      and "Set-Cookie" in r2[1], "Pocket ID: Token zurück an Jabber")
check(c.get(weiter).status_code == 403, "Pocket ID: Sitzung ist danach beendet")
c.get("/test/sitzung/anna@example.net")
links = [unquote(x) for x in re.findall(r'href="([^"]+)"', c.get(weiter).get_data(as_text=True))]
check(len(links) == 2 and links[0].startswith("https://telrise.example:8443/ssosp/oauth/geraet?"), "Pocket ID: Auswahl bei zwei Geräten")
c.get("/test/sitzung/carl@example.net")
check(c.get(weiter).status_code == 403, "Pocket ID: gesperrter Benutzer")
check(c.get("/me/jabber?v=quatsch").status_code == 400, "Pocket ID: gefälschter Rückweg")
oidc["an"] = False
check("Pocket ID" not in ruf("GET", FRAGE)[2], "ohne Pocket ID kein Knopf")

# telrise nicht erreichbar: Jabber darf nicht endlos suchen
(ordner / ".telefondienst").write_text("127.0.0.1:1")
r = ruf("GET", SSO)
check(r[0] == 200 and 'enabled="false"' in r[2], "telrise weg: SSO aus")

print("FEHLER" if fehler else "alles ok")
sys.exit(1 if fehler else 0)
