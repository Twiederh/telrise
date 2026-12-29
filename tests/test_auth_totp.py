"""Zweiter Faktor (totp.py), Herkunft der Anfrage und „Verwaltung von außen“ (auth.py, zugriff.py).
Start: tests/run.sh test_auth_totp"""
import os, sys, tempfile, time
from pathlib import Path
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
os.environ.setdefault("TELRISE_SESSION_HOURS", "1")
os.environ.setdefault("TELRISE_SECRET_KEY", "test")
os.environ.pop("VERWALTUNG_NETZE", None)
os.environ.pop("HOST_IP", None)
ZERT = tempfile.mkdtemp()                  # PHONEAPP_DATA_DIR: Zertifikat in tls/ erst ab „extern einschalten“
os.environ["PHONEAPP_DATA_DIR"] = ZERT
TRAEFIK = "172.31.0.14"
os.environ["TRAEFIK_IP"] = TRAEFIK
from flask import Flask, request
import auth, totp, zugriff
from db import open_db


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


# ---------- totp.py ----------
RFC = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"      # Base32 von 12345678901234567890
for t, soll in ((59, "287082"), (1111111109, "081804"), (1111111111, "050471"),
                (1234567890, "005924"), (2000000000, "279037")):
    check(totp.code(RFC, t) == soll, f"RFC 6238 Zeit {t}: {soll}")
g = totp.neues_geheimnis()
check(len(g) == 32 and "=" not in g and len(totp._schluessel(g)) == 20, "neues Geheimnis: 20 Byte, Base32 ohne =")
T = 1700000000
s = T // 30
check(totp.pruefen(RFC, totp.code(RFC, T), T, None) == s, "Code im eigenen Zeitschritt")
check(totp.pruefen(RFC, totp.code(RFC, T - 30), T, None) == s - 1, "Fenster -1")
check(totp.pruefen(RFC, totp.code(RFC, T + 30), T, None) == s + 1, "Fenster +1")
check(totp.pruefen(RFC, totp.code(RFC, T - 60), T, None) is None, "Fenster -2 abgelehnt")
check(totp.pruefen(RFC, totp.code(RFC, T + 60), T, None) is None, "Fenster +2 abgelehnt")
check(totp.pruefen(RFC, totp.code(RFC, T), T, s) is None, "gleicher Zeitschritt zweimal abgelehnt")
check(totp.pruefen(RFC, totp.code(RFC, T - 30), T, s) is None, "älterer Zeitschritt nach Benutzung abgelehnt")
check(totp.pruefen("", "123456", T, None) is None, "leeres Geheimnis abgelehnt")
check(totp.pruefen("!!kein-base32", "123456", T, None) is None, "Unsinn als Geheimnis abgelehnt")
check(totp.pruefen(RFC, "", T, None) is None and totp.pruefen(RFC, "12345", T, None) is None
      and totp.pruefen(RFC, "١٢٣٤٥٦", T, None) is None, "leerer, kurzer, nicht-ASCII-Code abgelehnt")
check(totp.pruefen(RFC, totp.code(RFC, T), T, "kaputt") is None and totp.pruefen(RFC, totp.code(RFC, T), T, [1]) is None,
      "kaputter letzter Zeitschritt: abgelehnt statt Absturz")

# ---------- öffentliche Adresse ----------
check(not zugriff.oeffentlich("192.168.10.5") and not zugriff.oeffentlich("10.1.2.3")
      and not zugriff.oeffentlich("127.0.0.1") and not zugriff.oeffentlich("fd00::1")
      and not zugriff.oeffentlich("::ffff:192.168.10.5"), "private Adressen")
check(zugriff.oeffentlich("203.0.113.5") and zugriff.oeffentlich("2001:db8::1") and zugriff.oeffentlich("")
      and zugriff.oeffentlich("kaputt"), "öffentliche und unlesbare Adressen")
os.environ["VERWALTUNG_NETZE"] = "192.168.40.0/24"
check(zugriff.oeffentlich("192.168.10.5") and not zugriff.oeffentlich("192.168.40.9"), "VERWALTUNG_NETZE gilt")
os.environ["VERWALTUNG_NETZE"] = "192.168.40.0/24,unsinn"
check(zugriff.oeffentlich("192.168.40.9"), "ungültige Netzliste: alles öffentlich")
for leer in ("", "  "):
    os.environ["VERWALTUNG_NETZE"] = leer
    check(not zugriff.oeffentlich("192.168.10.5") and zugriff.oeffentlich("203.0.113.5"), f"VERWALTUNG_NETZE={leer!r}: Standardnetze")
os.environ.pop("VERWALTUNG_NETZE")
check(zugriff.oeffentlich("172.31.0.1"), "Gateway des Docker-Netzes (aus TRAEFIK_IP) gilt als öffentlich")
check(not zugriff.oeffentlich("172.31.0.11") and not zugriff.oeffentlich("172.30.0.1"), "übrige Adressen im Docker-Netz privat")
os.environ["HOST_IP"] = "198.51.100.7"     # VPS: öffentliche Adresse des Servers (SSH-Tunnel kommt von ihr)
check(not zugriff.oeffentlich("198.51.100.7") and zugriff.oeffentlich("198.51.100.8"), "HOST_IP zählt als Verwaltungsnetz")
os.environ["VERWALTUNG_NETZE"] = "192.168.40.0/24"
check(not zugriff.oeffentlich("198.51.100.7"), "HOST_IP auch mit eigener VERWALTUNG_NETZE")
os.environ["VERWALTUNG_NETZE"] = "unsinn"
check(not zugriff.oeffentlich("198.51.100.7") and zugriff.oeffentlich("192.168.10.5"),
      "ungültige Netzliste: alles öffentlich außer HOST_IP")
os.environ.pop("VERWALTUNG_NETZE")
os.environ["HOST_IP"] = "172.31.0.1"
check(zugriff.oeffentlich("172.31.0.1"), "Gateway bleibt öffentlich")
os.environ.pop("HOST_IP")

# ---------- Pause nach Fehlversuchen ----------
t0 = time.time(); zugriff.pause(0.3)
check(time.time() - t0 >= 0.29, "pause: schläft")
for _ in range(4):
    check(zugriff.PAUSEN.acquire(blocking=False), "Platz in PAUSEN")
check(not zugriff.PAUSEN.acquire(blocking=False), "höchstens 4 Pausen gleichzeitig")
t0 = time.time(); zugriff.pause(5)
check(time.time() - t0 < 0.5, "pause: alle Plätze belegt → sofort zurück")
for _ in range(4):
    zugriff.PAUSEN.release()

# ---------- Anwendung ----------
LAN, AUSSEN = "192.168.10.5", "203.0.113.5"
PW = "eigenes-passwort"


def app_mit(cfg, web_pass="", einmal=True):
    app = Flask(__name__)
    app.testing = True
    auth.setup_auth(app, Path(ROOT), "admin" if web_pass else "", web_pass, einmal_dir=cfg if einmal else None)

    @app.get("/api/daten")
    def daten():
        return {"ok": True}

    @app.get("/hooks/ip")      # offener Pfad: zeigt, welche Adresse telrise sieht
    def ip():
        return {"ip": auth.client_ip(request), "schema": request.scheme}
    return app


def client(app, ip):
    c = app.test_client()
    c.environ_base["REMOTE_ADDR"] = ip
    return c


def aussen(app, proto="https"):
    """Client von außen, wie Traefik ihn weiterreicht (Absender TRAEFIK_IP, X-Forwarded-For/-Proto)"""
    c = client(app, TRAEFIK)
    c.environ_base.update(HTTP_X_FORWARDED_FOR=AUSSEN, HTTP_X_FORWARDED_PROTO=proto)
    return c


def login(c, pw=PW, code=None):
    d = {"username": "admin", "password": pw}
    if code is not None:
        d["code"] = code
    return c.post("/auth/local", json=d)


cfg = Path(tempfile.mkdtemp())
db = open_db(cfg)
db.put("anmeldung", {"hash": auth.passwort_hash(PW)})
app = app_mit(cfg)

# Herkunft
r = client(app, TRAEFIK).get("/hooks/ip", headers={"X-Forwarded-For": AUSSEN, "X-Forwarded-Proto": "https"})
check(r.get_json() == {"ip": AUSSEN, "schema": "https"}, "X-Forwarded-* von Traefik übernommen")
r = client(app, AUSSEN).get("/hooks/ip", headers={"X-Forwarded-For": LAN, "X-Forwarded-Proto": "https"})
check(r.get_json() == {"ip": AUSSEN, "schema": "http"}, "X-Forwarded-* von anderer Adresse ignoriert")
r = client(app, LAN).get("/hooks/ip", headers={"X-Forwarded-For": "8.8.8.8"})
check(r.get_json()["ip"] == LAN, "auch aus dem LAN kein XFF ohne Traefik")

# Echter Server (waitress wie in telrise.main): waitress 3 verwirft X-Forwarded-* von sich aus, ohne die Optionen aus
# auth.waitress_optionen sah telrise hinter Traefik nur Traefiks Adresse (alle Anfragen „privat“, Ende-zu-Ende I11).
import threading, urllib.error, urllib.request, waitress
os.environ["TRAEFIK_IP"] = "127.0.0.1"          # der Test verbindet sich von 127.0.0.1, wie Traefik von TRAEFIK_IP
ew = app_mit(cfg)
os.environ["TRAEFIK_IP"] = TRAEFIK


def waitress_starten(a, optionen, port):
    threading.Thread(target=lambda: waitress.serve(a, host="127.0.0.1", port=port, threads=2, **optionen),
                     daemon=True).start()


def anfrage(port, pfad="/hooks/ip", kopf=None, daten=None):
    """(Status, JSON) einer Anfrage von 127.0.0.1 an den waitress-Server; wartet, bis er lauscht"""
    import json
    for _ in range(50):
        r = urllib.request.Request(f"http://127.0.0.1:{port}{pfad}", headers={"Content-Type": "application/json",
                                   **(kopf or {})}, data=None if daten is None else json.dumps(daten).encode())
        try:
            with urllib.request.urlopen(r, timeout=5) as x:
                return x.status, json.loads(x.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")
        except OSError:
            time.sleep(0.1)


def ueber_waitress(a, optionen, port):
    waitress_starten(a, optionen, port)
    return anfrage(port, kopf={"X-Forwarded-For": AUSSEN, "X-Forwarded-Proto": "https"})[1]


check(auth.waitress_optionen({"einmal": True}) == {"clear_untrusted_proxy_headers": False},
      "Einmal-Modus: waitress reicht X-Forwarded-* durch (_NurVonTraefik entscheidet)")
check(auth.waitress_optionen({"einmal": False}) == {} and auth.waitress_optionen({}) == {},
      "CME-Stack: waitress wie bisher")
check(ueber_waitress(ew, auth.waitress_optionen({"einmal": True}), 18471) == {"ip": AUSSEN, "schema": "https"},
      "waitress + Einmal-Modus: Adresse und Schema von Traefik kommen an")
check(ueber_waitress(ew, {}, 18472) == {"ip": "127.0.0.1", "schema": "http"},
      "ohne die Optionen verwirft waitress X-Forwarded-* (Ursache des Fehlers)")

# Gefälschte X-Forwarded-* von einer Adresse, die nicht TRAEFIK_IP ist, kommen zwar durch waitress, aber
# _NurVonTraefik übernimmt sie nicht (würde es umgangen, sähe telrise hier die gefälschten Werte)
os.environ["TRAEFIK_IP"] = "10.9.9.9"
fremd = app_mit(cfg)


@fremd.get("/hooks/host")
def host_zeigen():
    return {"host": request.host}


os.environ["TRAEFIK_IP"] = TRAEFIK
waitress_starten(fremd, auth.waitress_optionen({"einmal": True}), 18473)
gefaelscht = {"X-Forwarded-For": AUSSEN, "X-Forwarded-Proto": "https", "X-Forwarded-Host": "boese.example.de"}
s, d = anfrage(18473, kopf=gefaelscht)
check(s == 200 and d == {"ip": "127.0.0.1", "schema": "http"},
      f"waitress, TRAEFIK_IP woanders: gefälschtes XFF/-Proto bleibt wirkungslos ({d})")
s, d = anfrage(18473, "/hooks/host", kopf=gefaelscht)
check(d == {"host": "127.0.0.1:18473"}, f"gefälschter X-Forwarded-Host bleibt wirkungslos ({d})")
# umgekehrt: 127.0.0.1 ist öffentlich (VERWALTUNG_NETZE ohne 127/8) und gibt sich als LAN-Adresse aus
os.environ["VERWALTUNG_NETZE"] = "192.168.0.0/16"
s, d = anfrage(18473, kopf={"X-Forwarded-For": LAN})
check(d.get("ip") == "127.0.0.1", f"gefälschte LAN-Adresse: telrise sieht die echte ({d})")
s, d = anfrage(18473, "/auth/local", kopf={"X-Forwarded-For": LAN}, daten={"username": "admin", "password": PW})
check(s == 403 and d.get("error") == zugriff.NUR_HTTPS, f"Anmeldung mit gefälschter LAN-Adresse: 403 ({s} {d})")
s, d = anfrage(18473, "/api/daten", kopf={"X-Forwarded-For": LAN})
check(s == 403, f"Verwaltung mit gefälschter LAN-Adresse: 403 ({s})")
os.environ.pop("VERWALTUNG_NETZE")
os.environ["TRAEFIK_IP"] = ""
a2 = app_mit(cfg)
os.environ["TRAEFIK_IP"] = TRAEFIK
r = client(a2, TRAEFIK).get("/hooks/ip", headers={"X-Forwarded-For": AUSSEN})
check(r.get_json()["ip"] == TRAEFIK, "ohne TRAEFIK_IP nie XFF")
r = client(app, TRAEFIK).get("/hooks/ip", headers={"X-Forwarded-For": "2001:db8::1"})
check(r.get_json()["ip"] == "2001:db8::1", "IPv6 über Traefik übernommen")
r = client(app, TRAEFIK).post("/auth/local", json={"username": "admin", "password": PW}, headers={"X-Forwarded-For": "2001:db8::1"})
check(r.status_code == 403, "IPv6 von außen über Traefik: öffentlich, 403")
r = client(app, "172.31.0.1").post("/auth/local", json={"username": "admin", "password": PW})
check(r.status_code == 403, "über das Docker-Gateway (docker-proxy): öffentlich, 403")

# extern aus (Standard)
c = aussen(app)
t0 = time.time()
r = login(c)
check(r.status_code == 403 and r.get_json()["error"] == "Anmeldung von außen ist ausgeschaltet."
      and "totp" not in r.get_json() and time.time() - t0 >= 0.9, "außen bei extern aus: 403 (auch mit richtigem Passwort)")
check(login(c, "falsch").status_code == 403, "außen bei extern aus, falsches Passwort: ebenfalls 403")
for d_, text in ((client(app, AUSSEN), "direkt an WEB_PORT"), (aussen(app, "http"), "über Traefik mit HTTP")):
    r = login(d_)
    check(r.status_code == 403 and r.get_json()["error"] == zugriff.NUR_HTTPS, f"außen {text}: Anmeldung 403 nur HTTPS")
    check(d_.get("/api/daten").get_json()["error"] == zugriff.NUR_HTTPS, f"außen {text}: API 403 nur HTTPS")
check(c.get("/api/daten").status_code == 403, "außen bei extern aus: API 403")
check(c.get("/").status_code == 403, "außen bei extern aus: Seiten 403")
check(c.get("/hooks/ip").status_code == 200 and c.get("/client/v1/x").status_code == 404, "offene Pfade unberührt")
cx = client(app, TRAEFIK)
r = cx.post("/auth/local", json={"username": "admin", "password": PW}, headers={"X-Forwarded-For": AUSSEN})
check(r.status_code == 403, "über Traefik von außen: 403")
r = cx.post("/auth/local", json={"username": "admin", "password": PW}, headers={"X-Forwarded-For": LAN})
check(r.status_code == 200, "über Traefik aus dem LAN: 200")
r = client(app, AUSSEN).post("/auth/local", json={"username": "admin", "password": PW}, headers={"X-Forwarded-For": LAN})
check(r.status_code == 403, "gefälschtes XFF von außen: 403")

# LAN: kein Code nötig
lan = client(app, LAN)
r = login(lan)
check(r.status_code == 200 and r.get_json()["ok"], "aus dem LAN ohne Code: 200")
check(lan.get("/api/daten").status_code == 200, "LAN-Sitzung frei")

# zugriff-API
z = lan.get("/api/zugriff").get_json()
check(z["ok"] and z["extern"] is False and z["totp"] is False and "192.168.0.0/16" in z["verwaltung_netze"],
      "GET /api/zugriff")
r = lan.put("/api/zugriff", json={"extern": True})
check(r.status_code == 400 and r.get_json()["error"] == "Erst den zweiten Faktor einrichten.", "extern ohne TOTP: 400")
check(lan.put("/api/zugriff", json={"extern": "ja"}).status_code == 400, "extern kein bool: 400")
check(lan.post("/api/zugriff/totp/bestaetigen", json={"code": "123456"}).status_code == 400, "bestätigen ohne Start: 400")
r = lan.post("/api/zugriff/totp/start", json={})
j = r.get_json()
geheim = j["geheimnis"]
check(r.status_code == 200 and j["otpauth"] == f"otpauth://totp/Telrise:admin?secret={geheim}&issuer=Telrise",
      "Start: otpauth-URL")
try:
    import segno  # noqa: F401
    check(j["qr"].startswith("<svg"), "Start: QR als SVG")
except ImportError:
    print("Hinweis: segno fehlt, QR nicht geprüft")
check(not db.get("anmeldung", {}).get("totp"), "vor dem Bestätigen nichts gespeichert")
with lan.session_transaction() as sess:
    check(geheim not in str(dict(sess)), "ausstehendes Geheimnis nicht im Sitzungscookie")
check(db.get("anmeldung", {}).get("totp_neu", {}).get("geheim") == geheim, "ausstehendes Geheimnis serverseitig")
check(lan.post("/api/zugriff/totp/bestaetigen", json={"code": "000000" if totp.code(geheim, time.time()) != "000000" else "111111"}).status_code == 400,
      "falscher Code: 400")
r = lan.post("/api/zugriff/totp/bestaetigen", json={"code": totp.code(geheim, time.time())})
check(r.status_code == 200, "richtiger Code: gespeichert")
doc = db.get("anmeldung", {})
check(doc.get("totp") == geheim and isinstance(doc.get("totp_letzter"), int) and doc.get("hash")
      and "totp_neu" not in doc and doc.get("totp_gen") == 1, "Dokument anmeldung")
check(lan.get("/api/zugriff").get_json()["totp"] is True, "totp: true")
check(lan.post("/api/zugriff/totp/bestaetigen", json={"code": totp.code(geheim, time.time() + 30)}).status_code == 400,
      "nach dem Bestätigen kein zweites Mal")
r = lan.put("/api/zugriff", json={"extern": True, "passwort": PW})
check(r.status_code == 400 and r.get_json()["error"] == "Erst ein Zertifikat ausstellen."
      and db.get("zugriff", {}).get("extern") is not True, "extern ohne Zertifikat: 400")
check(lan.get("/api/zugriff").get_json()["zertifikat"] is False, "GET /api/zugriff: zertifikat false")
os.makedirs(os.path.join(ZERT, "tls"))
for n in ("cert.pem", "key.pem"):
    Path(ZERT, "tls", n).write_text("x")
check(lan.get("/api/zugriff").get_json()["zertifikat"] is True, "GET /api/zugriff: zertifikat true")
r = lan.put("/api/zugriff", json={"extern": True})
check(r.status_code == 403 and db.get("zugriff", {}).get("extern") is not True, "extern einschalten ohne Passwort: 403")
r = lan.put("/api/zugriff", json={"extern": True, "passwort": "falsch"})
check(r.status_code == 403, "extern einschalten mit falschem Passwort: 403")
r = lan.put("/api/zugriff", json={"extern": True, "passwort": PW})
check(r.status_code == 200 and db.get("zugriff", {}) == {"extern": True}, "extern einschalten mit Passwort")
check(lan.put("/api/zugriff", json={"extern": False}).status_code == 200, "ausschalten geht immer")
os.remove(os.path.join(ZERT, "tls", "key.pem"))
check(lan.put("/api/zugriff", json={"extern": True, "passwort": PW}).status_code == 400, "ohne key.pem: kein Zertifikat")
Path(ZERT, "tls", "key.pem").write_text("x")
check(lan.put("/api/zugriff", json={"extern": True, "passwort": PW}).status_code == 200, "extern wieder an")

# extern an: außen mit Code
c = aussen(app)
r = login(c, "falsch")
check(r.status_code == 401 and "totp" not in r.get_json(), "außen, falsches Passwort: 401 ohne totp")
r = login(c)
check(r.status_code == 401 and r.get_json() == {"ok": False, "totp": True,
      "error": "Bitte den Code aus der Authenticator-App eingeben."}, "außen ohne Code: 401 totp")
check(c.get("/api/daten").status_code == 401, "ohne Code keine Sitzung")
r = login(c, code="000000" if totp.code(geheim, time.time() + 30) != "000000" else "111111")
check(r.status_code == 401 and r.get_json()["totp"] is True, "außen falscher Code: 401 totp")
r = login(c, "falsch", code=totp.code(geheim, time.time() + 30))
check(r.status_code == 401 and "totp" not in r.get_json(), "falsches Passwort mit Code: 401 ohne totp")
code = totp.code(geheim, time.time() + 30)          # nächster Zeitschritt; der jetzige ist schon benutzt
r = login(c, code=code)
check(r.status_code == 200 and r.get_json()["ok"], "außen mit Code: 200")
check(c.get("/api/daten").status_code == 200, "außen mit Code: Sitzung frei")
check(login(aussen(app), code=code).status_code == 401, "derselbe Code zweimal: 401")
check(login(aussen(app), code=totp.code(geheim, time.time() + 60)).status_code == 401, "Code +2 Schritte: 401")
# Sitzungs-Cookie: Secure über HTTPS (Traefik), ohne im LAN über HTTP
r = login(client(app, LAN))
check(r.status_code == 200 and "telrise_session=" in r.headers["Set-Cookie"] and "Secure" not in r.headers["Set-Cookie"],
      "LAN über HTTP: Cookie ohne Secure")
r = client(app, TRAEFIK).post("/auth/local", json={"username": "admin", "password": PW},
                              headers={"X-Forwarded-For": LAN, "X-Forwarded-Proto": "https"})
check(r.status_code == 200 and "; Secure" in r.headers["Set-Cookie"], "über Traefik mit HTTPS: Cookie mit Secure")
r = client(app, TRAEFIK).post("/auth/local", json={"username": "admin", "password": PW},
                              headers={"X-Forwarded-For": LAN, "X-Forwarded-Proto": "http"})
check(r.status_code == 200 and "Secure" not in r.headers["Set-Cookie"], "über Traefik mit HTTP (LAN): ohne Secure")
# Sitzung von außen nur über Traefik mit HTTPS, auch mit gültigem Cookie
for d_, text in ((client(app, AUSSEN), "direkt an WEB_PORT"), (aussen(app, "http"), "über Traefik mit HTTP")):
    d_.set_cookie("telrise_session", c.get_cookie("telrise_session").value)
    r = d_.get("/api/daten")
    check(r.status_code == 403 and r.get_json()["error"] == zugriff.NUR_HTTPS, f"Sitzung von außen {text}: 403")

# LAN-Sitzung darf nicht von außen benutzt werden
cookie = lan.get_cookie("telrise_session")
dieb = aussen(app)
dieb.set_cookie("telrise_session", cookie.value)
check(dieb.get("/api/daten").status_code == 401, "LAN-Sitzung von außen: 401")
check(dieb.get("/api/auth/info").get_json()["user"] is None, "LAN-Sitzung von außen: info ohne Benutzer")
check(lan.get("/api/daten").status_code == 200, "LAN-Sitzung im LAN weiter frei")

# extern wieder aus: auch die Sitzung von außen ist gesperrt
check(lan.put("/api/zugriff", json={"extern": False}).status_code == 200, "extern ausschalten")
check(c.get("/api/daten").status_code == 403, "Sitzung von außen bei extern aus: 403")
check(lan.put("/api/zugriff", json={"extern": True, "passwort": PW}).status_code == 200, "extern wieder an")

pausen = []
time.sleep = pausen.append      # ab hier ohne die Pausen nach Fehlversuchen, aber gezählt

# Neu einrichten: nur mit Passwort; die Sitzung von außen gilt danach nicht mehr
check(lan.post("/api/zugriff/totp/start", json={}).status_code == 403, "Neu einrichten ohne Passwort: 403")
check(lan.post("/api/zugriff/totp/start", json={"passwort": "falsch"}).status_code == 403, "Neu einrichten, falsches Passwort: 403")
r = lan.post("/api/zugriff/totp/start", json={"passwort": PW})
check(r.status_code == 200, "Neu einrichten mit Passwort: 200")
geheim2 = r.get_json()["geheimnis"]
check(db.get("anmeldung", {}).get("totp") == geheim, "bis zum Bestätigen gilt das alte Geheimnis")
a = db.get("anmeldung", {}); a["totp_neu"]["seit"] -= 601; db.put("anmeldung", a)
check(lan.post("/api/zugriff/totp/bestaetigen", json={"code": totp.code(geheim2, time.time())}).status_code == 400,
      "ausstehendes Geheimnis nach 10 min verfallen")
geheim2 = lan.post("/api/zugriff/totp/start", json={"passwort": PW}).get_json()["geheimnis"]
check(lan.post("/api/zugriff/totp/bestaetigen", json={"code": totp.code(geheim2, time.time())}).status_code == 200,
      "neues Geheimnis bestätigt")
check(db.get("anmeldung", {}).get("totp") == geheim2 and db.get("anmeldung", {}).get("totp_gen") == 2, "ersetzt, totp_gen 2")
check(c.get("/api/daten").status_code == 401, "Sitzung von außen mit altem Faktor: 401")
geheim = geheim2

# Bremse gegen Durchprobieren (nur von außen)
def frisch():
    return aussen(app)
check(db.get("anmeldung", {}).get("fehl_code") == 2, "Fehlversuche von oben gezählt (Code doppelt, +2 Schritte)")
a = db.get("anmeldung", {}); a["fehl_code"] = a["fehl_passwort"] = 0; db.put("anmeldung", a)
falsch_code = lambda: "000000" if totp.code(geheim, time.time()) != "000000" else "111111"
for _ in range(4):
    check(login(frisch(), code=falsch_code()).status_code == 401, "falscher Code")
r = login(c := frisch(), code=totp.code(geheim, time.time() + 30))
check(r.status_code == 200, "richtiger Code nach 4 Fehlversuchen: 200, Zähler zurück")
check(c.get("/api/daten").status_code == 200, "neue Sitzung von außen gilt")
for _ in range(4):
    login(frisch(), code=falsch_code())
check(db.get("anmeldung", {}).get("sperre_bis", 0) < time.time(), "4 falsche Codes nach Erfolg: noch keine Sperre")
r = login(frisch(), code=falsch_code())
check(r.status_code == 401, "5. falscher Code: 401")
del pausen[:]
r = login(frisch(), code=totp.code(geheim, time.time()))
check(pausen == [], "429 bei aktiver Sperre: sofort, ohne Pause")
check(login(frisch(), "falsch").status_code == 429 and pausen == [], "429 auch mit falschem Passwort ohne Pause")
check(r.status_code == 429 and r.get_json() == {"ok": False, "error": "Zu viele Fehlversuche, bitte in 15 Minuten erneut versuchen."},
      "danach gesperrt: 429 auch mit richtigen Daten")
check(login(client(app, LAN)).status_code == 200, "LAN nie gesperrt")
a = db.get("anmeldung", {}); a["sperre_bis"] = time.time() - 1; db.put("anmeldung", a)
for i in range(9):
    login(frisch(), "falsch-" + str(i))
check(pausen == [1.0] * 9, "falsches Passwort von außen: je eine Pause")
check(db.get("anmeldung", {}).get("sperre_bis", 0) < time.time(), "9 falsche Passwörter: noch keine Sperre")
check(login(frisch(), "falsch-x").status_code == 401, "10. falsches Passwort: 401")
check(login(frisch(), code=totp.code(geheim, time.time() + 30)).status_code == 429, "10 falsche Passwörter: 429")
for i in range(12):
    login(client(app, LAN), "falsch")
check(login(client(app, LAN)).status_code == 200, "Fehlversuche im LAN sperren nichts")
a = db.get("anmeldung", {}); a["sperre_bis"] = time.time() - 1; a["totp_letzter"] = 0; db.put("anmeldung", a)
r = login(frisch(), code=totp.code(geheim, time.time() + 30))
check(r.status_code == 200, "nach Ablauf der Sperre: 200")
a = db.get("anmeldung", {}); a["totp_letzter"] = "kaputt"; db.put("anmeldung", a)
check(login(frisch(), code=totp.code(geheim, time.time())).status_code == 401, "kaputter totp_letzter in der DB: 401, kein 500")

# Passwort ändern beendet Sitzungen von außen (totp_gen), die eigene bleibt
a = db.get("anmeldung", {}); a["totp_letzter"] = 0; a["sperre_bis"] = 0; a["fehl_code"] = a["fehl_passwort"] = 0
db.put("anmeldung", a)
s1, s2 = aussen(app), aussen(app)
check(login(s1, code=totp.code(geheim, time.time())).status_code == 200
      and login(s2, code=totp.code(geheim, time.time() + 30)).status_code == 200, "zwei Sitzungen von außen")
gen = db.get("anmeldung", {}).get("totp_gen")
PW2 = "anderes-passwort"
r = s1.post("/api/auth/passwort", json={"alt": PW, "neu": PW2})
check(r.status_code == 200 and db.get("anmeldung", {}).get("totp_gen") == gen + 1, "Passwort geändert: totp_gen + 1")
check(s1.get("/api/daten").status_code == 200, "eigene Sitzung von außen bleibt gültig")
check(s2.get("/api/daten").status_code == 401, "andere Sitzung von außen endet")
check(lan.get("/api/daten").status_code == 401, "Sitzung im LAN mit dem alten Passwort endet")
check(login(lan, PW2).status_code == 200, "LAN neu angemeldet")
check(lan.post("/api/auth/passwort", json={"alt": PW2, "neu": PW}).status_code == 200, "im LAN zurückgeändert")
check(s1.get("/api/daten").status_code == 401 and lan.get("/api/daten").status_code == 200,
      "danach auch die erste Sitzung von außen beendet, LAN-Sitzung bleibt")

# TOTP entfernen: nur mit Passwort, schaltet extern aus
r = lan.delete("/api/zugriff/totp", json={"passwort": "falsch"})
check(r.status_code == 403 and db.get("anmeldung", {}).get("totp") == geheim, "Entfernen mit falschem Passwort: 403")
r = lan.delete("/api/zugriff/totp", json={"passwort": PW})
check(r.status_code == 200, "Entfernen mit Passwort: 200")
check("totp" not in db.get("anmeldung", {}) and db.get("anmeldung", {}).get("hash")
      and db.get("zugriff", {}).get("extern") is False, "TOTP weg, extern aus, Passwort bleibt")
check(login(aussen(app)).status_code == 403, "danach außen wieder 403")

# Nur Administratoren
nicht = client(app, LAN)
with nicht.session_transaction() as sess:
    sess["user"] = {"name": "x", "email": "", "provider": "Pocket", "admin": False, "ts": int(time.time())}
check(nicht.put("/api/zugriff", json={"extern": False}).status_code == 403, "Nicht-Admin: PUT 403")
check(nicht.delete("/api/zugriff/totp", json={"passwort": PW}).status_code == 403, "Nicht-Admin: DELETE 403")
check(client(app, LAN).get("/api/zugriff").status_code == 401, "ohne Anmeldung: 401")

# ---------- mit TELRISE_WEB_PASS: wie bisher ----------
from werkzeug.middleware.proxy_fix import ProxyFix
cfg2 = Path(tempfile.mkdtemp())
for einmal in (True, False):
    a = app_mit(cfg2, web_pass="x", einmal=einmal)
    check(isinstance(a.wsgi_app, ProxyFix), f"TELRISE_WEB_PASS (einmal_dir={einmal}): ProxyFix wie bisher")
    c = client(a, AUSSEN)
    check(c.get("/hooks/ip", headers={"X-Forwarded-For": "8.8.8.8"}).get_json()["ip"] == "8.8.8.8",
          "TELRISE_WEB_PASS: XFF von jeder Adresse wie bisher")
    check(login(c, "x").status_code == 200, "TELRISE_WEB_PASS: Anmeldung von außen ohne Code")
    for m, p in (("get", "/api/zugriff"), ("put", "/api/zugriff"), ("post", "/api/zugriff/totp/start"),
                 ("post", "/api/zugriff/totp/bestaetigen"), ("delete", "/api/zugriff/totp")):
        check(getattr(c, m)(p, json={}).status_code == 404, f"TELRISE_WEB_PASS: {m.upper()} {p} 404")
print("alles ok")
