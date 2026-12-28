"""Anmeldung mit Einmal-Passwort und eigenem Passwort (auth.py). Start: tests/run.sh test_auth_einmal"""
import os, sys, tempfile
from pathlib import Path
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
os.environ.setdefault("TELRISE_SESSION_HOURS", "1")
os.environ.setdefault("TELRISE_SECRET_KEY", "test")
from flask import Flask
import auth
from db import open_db


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


def app_mit(cfg, web_pass="", einmal=True):
    app = Flask(__name__)
    app.testing = True
    auth.setup_auth(app, Path(ROOT), "", web_pass, einmal_dir=cfg if einmal else None)

    @app.get("/api/daten")
    def daten():
        return {"ok": True}
    return app


def login(c, pw, user="admin"):
    return c.post("/auth/local", json={"username": user, "password": pw})


# Hash
h = auth.passwort_hash("geheim-12345")
check(h.startswith("scrypt$") and len(h.split("$")) == 3 and len(bytes.fromhex(h.split("$")[1])) == 16, "Hash-Format")
check(auth.passwort_pruefen("geheim-12345", h) and not auth.passwort_pruefen("anders", h), "Hash prüft")
check(not auth.passwort_pruefen("x", "kaputt") and not auth.passwort_pruefen("x", "md5$00$00"), "kaputter Hash lehnt ab")

# Ohne Datei und ohne Hash: niemand kommt hinein
cfg = Path(tempfile.mkdtemp())
c = app_mit(cfg).test_client()
check(login(c, "").status_code == 401, "ohne Datei und Hash: leeres Passwort 401")
check(login(c, "admin").status_code == 401, "ohne Datei und Hash: 401")
check(c.get("/api/daten", headers={"Authorization": "Basic YWRtaW46"}).status_code == 401, "Basic mit leerem Passwort 401")
check(c.get("/api/daten").status_code == 401, "ohne Anmeldung 401")

# Einmal-Passwort
EP = "Abcd2345Efgh"
(cfg / auth.EINMAL_DATEI).write_text(EP + "\n")
c = app_mit(cfg).test_client()
check(login(c, "falsch").status_code == 401, "falsches Passwort 401")
check(login(c, EP, "root").status_code == 401, "falscher Benutzer 401")
import base64
basic = {"Authorization": "Basic " + base64.b64encode(f"admin:{EP}".encode()).decode()}
check(c.get("/api/daten", headers=basic).status_code == 401, "Basic mit dem Einmal-Passwort 401")
r = login(c, EP)
check(r.status_code == 200 and r.get_json()["ok"], "Einmal-Passwort 200")
check(c.get("/api/auth/info").get_json()["passwort_setzen"] is True, "info.passwort_setzen true")
r = c.get("/api/daten")
check(r.status_code == 403 and r.get_json()["error"] == "Bitte zuerst ein eigenes Passwort setzen.", "API gesperrt: 403")
r = c.get("/")
check(r.status_code == 302 and r.headers["Location"].endswith("/login?passwort=1"), "GET / mit Einmal-Sitzung: Weiterleitung")
check(c.post("/api/auth/passwort", json={"alt": EP, "neu": EP}).status_code == 400, "neu = Einmal-Passwort: 400")
check(c.post("/api/auth/passwort", json={"alt": EP, "neu": "kurz12345"}).status_code == 400, "9 Zeichen: 400")
check(c.post("/api/auth/passwort", json={"alt": "falsch", "neu": "langes-passwort"}).status_code == 403, "falsches altes Passwort: 403")
check((cfg / auth.EINMAL_DATEI).exists(), "Datei noch da")
r = c.post("/api/auth/passwort", json={"alt": EP, "neu": "zehn-zeichen"})
check(r.status_code == 200, "10 Zeichen: 200")
check(not (cfg / auth.EINMAL_DATEI).exists(), "Datei gelöscht")
doc = open_db(cfg).get("anmeldung", {})
check(auth.passwort_pruefen("zehn-zeichen", doc.get("hash", "")), "Hash im Dokument anmeldung")
check(c.get("/api/auth/info").get_json()["passwort_setzen"] is False, "passwort_setzen danach false")
check(c.get("/api/daten").status_code == 200, "Sitzung nach dem Setzen frei")

c2 = app_mit(cfg).test_client()
check(login(c2, EP).status_code == 401, "Einmal-Passwort danach 401")
(cfg / auth.EINMAL_DATEI).write_text(EP)       # alte Datei taucht wieder auf: der Hash gilt
check(login(c2, EP).status_code == 401, "Datei neben Hash wird ignoriert")
r = login(c2, "zehn-zeichen")
check(r.status_code == 200 and not r.get_json()["passwort_setzen"], "neues Passwort 200")
check(c2.get("/api/daten").status_code == 200, "danach volle Rechte")
r = c2.post("/api/auth/passwort", json={"alt": "zehn-zeichen", "neu": "noch-ein-neues"})
check(r.status_code == 200 and login(app_mit(cfg).test_client(), "noch-ein-neues").status_code == 200, "Passwort ändern")
r = c2.post("/api/auth/passwort", json={"alt": "noch-ein-neues", "neu": "noch-ein-neues"})
check(r.status_code == 400 and "unterscheiden" in r.get_json()["error"], "neu = bisheriges: 400")

# Mit TELRISE_WEB_PASS: wie bisher
cfg2 = Path(tempfile.mkdtemp())
app = Flask(__name__)
auth.setup_auth(app, Path(ROOT), "admin", "x", einmal_dir=cfg2)
c = app.test_client()
check(login(c, "x").status_code == 200, "TELRISE_WEB_PASS: Login")
check(c.get("/api/auth/info").get_json().get("passwort_setzen") in (None, False), "passwort_setzen fehlt oder false")
check(c.post("/api/auth/passwort", json={"alt": "x", "neu": "langes-passwort"}).status_code == 404, "Route 404")

# Ohne einmal_dir (CME-Stack): unverändert
app = Flask(__name__)
auth.setup_auth(app, Path(ROOT), "admin", "x")
check(login(app.test_client(), "x").status_code == 200, "ohne einmal_dir: Login")

# create_app: wann der Einmal-Modus gilt
# Einrichtungslink
import json, subprocess
cfg3 = Path(tempfile.mkdtemp())


def neuer_link(**umgebung):
    return subprocess.run([sys.executable, "auth.py", "--einrichtungslink"], cwd=ROOT, capture_output=True, text=True,
                          env={**os.environ, "VM_CONFIG_DIR": str(cfg3), "HOST_IP": "192.168.10.5", "WEB_PORT": "8180", **umgebung})


r = neuer_link()
check(r.returncode == 0 and r.stdout.startswith("http://192.168.10.5:8180/login#einrichten="), f"Link: Adresse ({r.stderr})")
alt_code = r.stdout.strip().split("=", 1)[1]
check(alt_code not in (cfg3 / auth.LINK_DATEI).read_text() and (cfg3 / auth.LINK_DATEI).stat().st_mode & 0o777 == 0o600,
      "Link: nur der Prüfwert liegt auf der Platte, 0600")
r = neuer_link(HOST_IP="9.9.9.9")
check(r.stdout.startswith("http://localhost:8080/login#"), "Link: öffentliche Adresse → SSH-Tunnel")
code = r.stdout.strip().split("=", 1)[1]
c = app_mit(cfg3).test_client()
check(login(c, alt_code).status_code == 401, "Link: ein neuer ersetzt den alten")
d = json.loads((cfg3 / auth.LINK_DATEI).read_text())
(cfg3 / auth.LINK_DATEI).write_text(json.dumps({**d, "bis": 1}))
check(login(c, code).status_code == 401, "Link: abgelaufen 401")
(cfg3 / auth.LINK_DATEI).write_text(json.dumps(d))
(cfg3 / auth.EINMAL_DATEI).write_text(EP)
r = login(c, code)
check(r.status_code == 200 and r.get_json()["passwort_setzen"] is True, "Link: meldet an und verlangt ein eigenes Passwort")
check(c.get("/api/daten").status_code == 403, "Link: bis dahin gesperrt")
check(c.post("/api/auth/passwort", json={"alt": code, "neu": "mein-passwort-1"}).status_code == 200, "Link: eigenes Passwort gesetzt")
check(not (cfg3 / auth.LINK_DATEI).exists() and not (cfg3 / auth.EINMAL_DATEI).exists(), "Link und Einmal-Passwort gelöscht")
(cfg3 / auth.LINK_DATEI).write_text(json.dumps(d))
check(login(app_mit(cfg3).test_client(), code).status_code == 401, "Link: nach dem eigenen Passwort wirkungslos")
r = neuer_link()
check(r.returncode == 1 and not r.stdout and "schon ein eigenes Passwort" in r.stderr, "Link: kein neuer nach dem eigenen Passwort")

import telrise
os.environ.pop("TELRISE_ANMELDUNG", None)
os.environ["VM_CONFIG_DIR"] = str(cfg2)
os.environ["ANLAGE"] = "asterisk"
check(telrise._einmal_dir("") == cfg2, "Asterisk ohne TELRISE_WEB_PASS: immer Einmal-Modus (auch ohne Datei und Hash)")
os.environ["TELRISE_ANMELDUNG"] = "offen"
check(telrise._einmal_dir("") is None, "TELRISE_ANMELDUNG=offen: ausdrücklich ohne")
os.environ["TELRISE_ANMELDUNG"] = "eigen"
check(telrise._einmal_dir("") == cfg2, "TELRISE_ANMELDUNG=eigen: Einmal-Modus")
check(telrise._einmal_dir("x") is None, "mit TELRISE_WEB_PASS: nie")
check(telrise._einmal_dir("", demo=True) is None, "Demo: nie")
os.environ["ANLAGE"] = "cme"
check(telrise._einmal_dir("") is None, "ANLAGE=cme: nie")

# Öffentliche Adresse mit https (Karte „Server und Netz“): Im LAN über HTTP bleibt das Cookie ohne Secure, sonst
# verwirft es der Browser und die Anmeldung über http://HOST_IP:WEB_PORT ginge nicht mehr; ohne Einmal-Modus wie bisher
os.environ["TELRISE_PUBLIC_URL"] = "https://anlage.example.test"
c = app_mit(cfg).test_client()
r = login(c, "noch-ein-neues")
kopf = r.headers.get("Set-Cookie", "")
check(r.status_code == 200 and "telrise_session=" in kopf and "Secure" not in kopf, f"Installation, https-URL, HTTP: ohne Secure ({kopf[:80]})")
check(c.get("/api/daten").status_code == 200, "Installation, https-URL: Sitzung über HTTP gültig")
a2 = app_mit(cfg, web_pass="x", einmal=False)
check(a2.config["SESSION_COOKIE_SECURE"] is True, "mit TELRISE_WEB_PASS: https-URL setzt Secure wie bisher")
del os.environ["TELRISE_PUBLIC_URL"]

# Ordner fehlt: kein Absturz, Login 401
c = app_mit(Path(tempfile.gettempdir()) / "gibt-es-nicht" / "x").test_client()
check(login(c, "irgendwas").status_code == 401, "Ordner fehlt: Login 401")
print("alles ok")
