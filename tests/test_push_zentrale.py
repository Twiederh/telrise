"""Zentraler Push-Dienst in telrise (push_zentrale.py): Schlüssel, Überwachung mit Mail, Ports von außen.
Die Zentrale ist eine http.server-Attrappe, die Zeit wird gestellt. Start: tests/run.sh test_push_zentrale"""
import json, os, stat, subprocess, sys, tempfile, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
d = tempfile.mkdtemp()
os.environ.update(ANLAGE="asterisk", TELRISE_ANMELDUNG="offen", TELRISE_DEMO="", VM_CONFIG_DIR=d + "/cfg", PHONEAPP_DATA_DIR=d + "/push",
                  VM_SPOOL_DIR=d + "/spool", VM_HOST_IP="192.168.10.110", SIP_DOMAIN="anlage.test", VM_AMI_SECRET="probe", SIP_GW_NAME="")
for k in ("CME_HOST", "AGENT_URL", "VM_SMTP_HOST", "VM_SMTP_USER"):
    os.environ.pop(k, None)
os.environ["MENUE_SPRACHE_ERSATZ"] = "1"
os.environ.update(SPRACHE_HOST="127.0.0.1", SPRACHE_PORT="9")
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


SCHLUESSEL = "cpz1.0123abcd." + "A" * 21 + "_" + "b" * 20 + "-"
GESPERRT = "cpz1.89abcdef." + "Z" * 43
zentrale = {"health": (200, {"ok": True, "apns": True, "rolle": "zentral"}),
            "erreichbar": (200, {"ip": "203.0.113.7", "ports": {"80": True, "443": True, "5061": False}})}
gesehen = []        # (Methode, Pfad, Authorization)


class Attrappe(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def antwort(self, status, obj):
        roh = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(roh)))
        self.end_headers()
        self.wfile.write(roh)

    def behandeln(self, methode):
        laenge = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(laenge)
        auth = self.headers.get("Authorization", "")
        gesehen.append((methode, self.path, auth))
        if self.path.startswith("/umleitung/"):       # 302 auf die echte Adresse: telrise darf nicht folgen
            self.send_response(302)
            self.send_header("Location", URL + self.path[len("/umleitung"):])
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if self.path == "/health" and methode == "GET":
            return self.antwort(*zentrale["health"])
        if auth != f"Bearer {SCHLUESSEL}":
            return self.antwort(401, {"fehler": "Schlüssel ungültig"})
        if self.path == "/v1/ich" and methode == "GET":
            return self.antwort(200, {"id": "0123abcd", "name": "Testanlage"})
        if self.path == "/v1/erreichbar" and methode == "POST":
            return self.antwort(*zentrale["erreichbar"])
        self.antwort(404, {"fehler": "Unbekannt"})

    def do_GET(self):
        self.behandeln("GET")

    def do_POST(self):
        self.behandeln("POST")


server = ThreadingHTTPServer(("127.0.0.1", 0), Attrappe)
threading.Thread(target=server.serve_forever, daemon=True).start()
URL = f"http://127.0.0.1:{server.server_address[1]}"
os.environ["PUSH_ZENTRALE_URL"] = URL + "/"

import anlage_asterisk
import telrise
import push_zentrale
from db import open_db


class Ami:
    def command(self, cmd):
        return ""


anlage_asterisk.ami_verbindung = lambda: Ami()
anlage_asterisk.Halten.start = lambda self: None
push_zentrale.Wache.starten = lambda self: None      # kein Hintergrund-Thread: der Test stellt die Zeit selbst
app = telrise.create_app(anlage_asterisk.KeineCme())
c = app.test_client()
datei = Path(d) / "push" / "zentrale" / "zentrale.json"
db = open_db(Path(d) / "cfg")

# ---------------------------------------------------------------- Format und ich()
check(push_zentrale.RE_SCHLUESSEL.fullmatch(SCHLUESSEL) and push_zentrale.RE_SCHLUESSEL.fullmatch(GESPERRT), "Testschlüssel im Format")
for falsch in ("", "cpz1.0123ABCD." + "A" * 43, "cpz2.0123abcd." + "A" * 43, "cpz1.0123abcd." + "A" * 42, SCHLUESSEL + "\n",
               "cpz1.0123abcd." + "A" * 42 + "="):
    check(not push_zentrale.RE_SCHLUESSEL.fullmatch(falsch), f"falsches Format erkannt: {falsch!r}")
check(push_zentrale.ich(URL, SCHLUESSEL) == "Testanlage", "ich(): Name der Installation")
try:
    push_zentrale.ich(URL, GESPERRT)
    check(False, "ich() mit gesperrtem Schlüssel")
except push_zentrale.PushZentraleFehler as e:
    check(str(e) == "Der Schlüssel ist ungültig oder gesperrt.", f"ich(): 401 {e}")
try:
    push_zentrale.ich("http://127.0.0.1:9", SCHLUESSEL, zeitlimit=2)
    check(False, "ich() ohne Zentrale")
except push_zentrale.PushZentraleFehler as e:
    check(str(e).startswith("Zentraler Push-Dienst nicht erreichbar: "), f"ich(): nicht erreichbar {e}")

# Weiterleitungen: nie folgen, der Bearer-Header geht an kein anderes Ziel
gesehen.clear()
try:
    push_zentrale.ich(URL + "/umleitung", SCHLUESSEL)
    check(False, "ich() folgt einer Weiterleitung")
except push_zentrale.PushZentraleFehler as e:
    check("302" in str(e), f"ich(): 302 ist ein Fehler {e}")
check(gesehen == [("GET", "/umleitung/v1/ich", f"Bearer {SCHLUESSEL}")], f"keine zweite Anfrage nach dem 302 {gesehen}")

# ---------------------------------------------------------------- Routen
j = c.get("/api/push-zentrale").get_json()
check(j["url"] == URL and j["gesetzt"] is False and j["name"] == "" and j["meldung_an"] == "", f"GET leer {j}")
check(j["zustand"]["ok"] is None and j["zustand"]["erreichbar"] is None, "Zustand anfangs unbekannt")

r = c.put("/api/push-zentrale", json={"schluessel": "cpz1.zu-kurz"})
check(r.status_code == 400 and r.get_json()["error"] == "Ungültiger Schlüssel.", f"PUT falsches Format {r.get_json()}")
check(not datei.exists() and db.get("push-zentrale", None) is None, "falsches Format: nichts gespeichert")
r = c.put("/api/push-zentrale", json={"schluessel": 5})
check(r.status_code == 400, "PUT Schlüssel kein Text")

gesehen.clear()
r = c.put("/api/push-zentrale", json={"schluessel": GESPERRT})
check(r.status_code == 400 and "ungültig oder gesperrt" in r.get_json()["error"], f"PUT 401 der Zentrale {r.get_json()}")
check(not datei.exists() and db.get("push-zentrale", None) is None, "401: nichts gespeichert")
check(("GET", "/v1/ich", f"Bearer {GESPERRT}") in gesehen, "Schlüssel ging per Bearer an /v1/ich")

r = c.put("/api/push-zentrale", json={"schluessel": SCHLUESSEL, "meldung_an": "kein-mail"})
check(r.status_code == 400 and db.get("push-zentrale", None) is None and not datei.exists(),
      f"ungültige Adresse: 400, auch der Schlüssel nicht gespeichert {r.get_json()}")

gesehen.clear()
r = c.put("/api/push-zentrale", json={"schluessel": " " + SCHLUESSEL + " "})
check(r.status_code == 200 and r.get_json()["ok"], f"PUT gültig {r.get_json()}")
check(SCHLUESSEL not in r.get_data(as_text=True), "Antwort ohne Schlüssel")
check(json.loads(datei.read_text()) == {"schluessel": SCHLUESSEL}, "Datei für den Relay mit Schlüssel")
check(stat.S_IMODE(datei.stat().st_mode) == 0o600 and stat.S_IMODE(datei.parent.stat().st_mode) == 0o700,
      f"Datei 0600, Ordner 0700 {oct(datei.stat().st_mode)} {oct(datei.parent.stat().st_mode)}")
check(not list(datei.parent.glob(".*")), "keine Zwischendatei liegen geblieben")
check(db.get("push-zentrale", None) == {"schluessel": SCHLUESSEL, "name": "Testanlage", "meldung_an": ""}, "DB-Dokument")
check(("GET", "/health", "") in gesehen, "PUT prüft sofort (ohne Schlüssel an /health)")
r = c.get("/api/push-zentrale")
j = r.get_json()
check(SCHLUESSEL not in r.get_data(as_text=True) and "schluessel" not in j, "GET ohne Schlüssel im JSON")
check(j["gesetzt"] is True and j["name"] == "Testanlage" and j["zustand"]["ok"] is True, f"GET gesetzt, Dienst gesund {j}")

r = c.put("/api/push-zentrale", json={"meldung_an": "technik@example.de"})
check(r.status_code == 200 and db.get("push-zentrale", None)["meldung_an"] == "technik@example.de"
      and db.get("push-zentrale", None)["schluessel"] == SCHLUESSEL, "meldung_an allein geändert, Schlüssel bleibt")
check(c.get("/api/push-zentrale").get_json()["meldung_an"] == "technik@example.de", "GET: meldung_an")

os.environ.pop("PUSH_ZENTRALE_URL")
r = c.put("/api/push-zentrale", json={"meldung_an": ""})
check(r.status_code == 400 and r.get_json()["error"] == "Kein zentraler Push-Dienst eingetragen (PUSH_ZENTRALE_URL).",
      f"ohne PUSH_ZENTRALE_URL 400 {r.get_json()}")
os.environ["PUSH_ZENTRALE_URL"] = URL

app.config["PUSH_ZENTRALE"].ports_pruefen(100)
check(c.get("/api/push-zentrale").get_json()["zustand"]["erreichbar"]["ip"] == "203.0.113.7", "vor DELETE: Ports bekannt")

# Datei lässt sich nicht schreiben: 500, Dokument unverändert
vorher = db.get("push-zentrale", None)
echt = push_zentrale.datei_schreiben


def kaputt(*a):
    raise OSError("Datenträger voll")


push_zentrale.datei_schreiben = kaputt
db.put("push-zentrale", {"schluessel": GESPERRT[:-1] + "Y", "name": "Alt", "meldung_an": ""})
vorher = db.get("push-zentrale", None)
r = c.put("/api/push-zentrale", json={"schluessel": SCHLUESSEL})
push_zentrale.datei_schreiben = echt
check(r.status_code == 500 and "nicht geschrieben" in r.get_json()["error"] and SCHLUESSEL not in r.get_data(as_text=True),
      f"Schreiben gescheitert: 500 mit Text {r.get_json()}")
check(db.get("push-zentrale", None) == vorher, "Schreiben gescheitert: Dokument nicht gespeichert")
check(c.put("/api/push-zentrale", json={"schluessel": SCHLUESSEL}).status_code == 200, "wieder gesetzt")

r = c.delete("/api/push-zentrale")
check(c.get("/api/push-zentrale").get_json()["zustand"]["erreichbar"] is None, "nach DELETE: keine Ports mehr")
check(r.status_code == 200 and not datei.exists() and db.get("push-zentrale", None) is None, "DELETE: Datei und Dokument weg")
check(c.get("/api/push-zentrale").get_json()["gesetzt"] is False, "GET nach DELETE: nicht gesetzt")
check(c.delete("/api/push-zentrale").status_code == 200, "DELETE ohne Schlüssel: kein Fehler")

# Beim Start schreibt telrise die Datei aus dem Dokument neu (Volume geleert)
db.put("push-zentrale", {"schluessel": SCHLUESSEL, "name": "Testanlage", "meldung_an": ""})
push_zentrale.datei_abgleichen(db, Path(d) / "push")   # ruft register() beim Start auf
check(json.loads(datei.read_text()) == {"schluessel": SCHLUESSEL}, "Start: Datei aus dem Dokument wiederhergestellt")
db.put("push-zentrale", {})

# ---------------------------------------------------------------- Wache
post = []


def senden(an, betreff, text):
    post.append((an, betreff, text))


wdb = open_db(Path(tempfile.mkdtemp()))
wdb.put("push-zentrale", {"schluessel": SCHLUESSEL, "name": "Testanlage", "meldung_an": "technik@example.de"})
w = push_zentrale.Wache(wdb, URL, senden=senden)
os.environ.update(VM_SMTP_HOST="smtp.example.de", VM_SMTP_USER="anlage")
zentrale["health"] = (200, {"ok": True, "apns": True})
w.pruefen(0)
check(w.zustand()["ok"] is True and w.zustand()["fehler"] == "", "gesund")
zentrale["health"] = (503, {"ok": False})
w.pruefen(1000)
z = w.zustand()
check(z["ok"] is False and z["seit"] == 1000 and "503" in z["fehler"] and not post, f"Ausfall bei 0 s: keine Mail {z}")
w.pruefen(1300)
check(w.zustand()["ok"] is False and w.zustand()["seit"] == 1000 and not post, "300 s: keine Mail")
w.pruefen(1600)
check(len(post) == 1 and post[0][0] == ["technik@example.de"], f"600 s: genau eine Mail an meldung_an {post}")
check(post[0][1] == "Telefonanlage: zentraler Push-Dienst nicht erreichbar", "Betreff")
check("503" in post[0][2] and "klingeln nur bei laufender App oder im WLAN mit Local Push" in post[0][2] and SCHLUESSEL not in post[0][2],
      f"Text mit Fehler und Folge, ohne Schlüssel {post[0][2]}")
check(w.zustand()["gemeldet"] is True, "gemeldet")
w.pruefen(1900)
check(len(post) == 1, "900 s: keine zweite Mail")
zentrale["health"] = (200, {"ok": True, "apns": True})
w.pruefen(2200)
check(w.zustand()["ok"] is True and w.zustand()["gemeldet"] is False and w.zustand()["seit"] == 2200, "wieder gesund")
zentrale["health"] = (200, {"ok": True, "apns": False})
w.pruefen(2500)
check(w.zustand()["ok"] is False and "APNs" in w.zustand()["fehler"], f"apns false gilt als Ausfall {w.zustand()}")
w.pruefen(3100)
check(len(post) == 2, "neuer Ausfall: neue Mail")
zentrale["health"] = (200, {"ok": False, "apns": True})
w.pruefen(3200)
check(w.zustand()["ok"] is False and len(post) == 2, "ok false gilt als Ausfall (laufender, schon gemeldet)")

# gesperrter Schlüssel: /health gesund, /v1/ich 401 -> Ausfall „Schlüssel ungültig oder gesperrt“, eine Mail
zentrale["health"] = (200, {"ok": True, "apns": True})
post.clear()
gdb = open_db(Path(tempfile.mkdtemp()))
gdb.put("push-zentrale", {"schluessel": GESPERRT, "name": "Testanlage", "meldung_an": "technik@example.de"})
wg = push_zentrale.Wache(gdb, URL, senden=senden)
gesehen.clear()
wg.pruefen(0)
z = wg.zustand()
check(z["ok"] is False and z["fehler"] == "Schlüssel ungültig oder gesperrt" and not post, f"gesperrter Schlüssel: Ausfall {z}")
check(gesehen == [("GET", "/health", ""), ("GET", "/v1/ich", f"Bearer {GESPERRT}")], f"/health, dann /v1/ich mit Bearer {gesehen}")
wg.pruefen(600)
check(len(post) == 1 and post[0][1] == "Telefonanlage: Schlüssel für den zentralen Push-Dienst ungültig", f"600 s: eine Mail {post}")
check(GESPERRT not in post[0][2] and "neuen Schlüssel" in post[0][2], f"Mail ohne Schlüssel {post[0][2]}")
wg.pruefen(900)
check(len(post) == 1, "gesperrter Schlüssel: keine zweite Mail")
gdb.put("push-zentrale", {"schluessel": SCHLUESSEL, "name": "Testanlage", "meldung_an": "technik@example.de"})
wg.pruefen(1200)
check(wg.zustand()["ok"] is True and wg.zustand()["gemeldet"] is False, "neuer Schlüssel: wieder gesund")
# /v1/ich mit 302 (Umleitung): Fehler, Schlüssel geht nicht an das Ziel der Umleitung
gesehen.clear()
wgu = push_zentrale.Wache(gdb, URL, senden=senden)
alt_abruf = wgu.abruf
wgu.abruf = lambda m, a, s="", t=5: alt_abruf(m, a.replace("/v1/ich", "/umleitung/v1/ich"), s, t)
wgu.pruefen(0)
check(wgu.zustand()["ok"] is False and "302" in wgu.zustand()["fehler"], f"/v1/ich mit 302: Ausfall {wgu.zustand()}")
check([g for g in gesehen if g[1] == "/v1/ich"] == [], f"Umleitung nicht gefolgt {gesehen}")
post.clear()

# Zentrale ganz weg
w2 = push_zentrale.Wache(wdb, "http://127.0.0.1:9", senden=senden)
w2.pruefen(0)
check(w2.zustand()["ok"] is False and w2.zustand()["fehler"], f"nicht erreichbar: Ausfall {w2.zustand()}")
w2u = push_zentrale.Wache(wdb, URL + "/umleitung", senden=senden)
w2u.pruefen(0)
check(w2u.zustand()["ok"] is False and "302" in w2u.zustand()["fehler"], f"/health mit 302: Ausfall {w2u.zustand()}")

# ohne meldung_an: E-Mail aus telrise-acme
post.clear()
wdb.put("push-zentrale", {"schluessel": SCHLUESSEL, "name": "Testanlage", "meldung_an": ""})
wdb.put("telrise-acme", {"email": "zertifikat@example.de"})
w3 = push_zentrale.Wache(wdb, URL, senden=senden)
zentrale["health"] = (500, {})
w3.pruefen(0)
w3.pruefen(600)
check(len(post) == 1 and post[0][0] == ["zertifikat@example.de"], f"ohne meldung_an: an die E-Mail aus telrise-acme {post}")

# ohne SMTP: keine Mail, kein Fehler
post.clear()
os.environ.pop("VM_SMTP_HOST")
w4 = push_zentrale.Wache(wdb, URL, senden=lambda *a: (_ for _ in ()).throw(AssertionError("senden ohne SMTP")))
w4.pruefen(0)
w4.pruefen(700)
check(w4.zustand()["ok"] is False and not post, "ohne SMTP: keine Mail, kein Fehler")
os.environ["VM_SMTP_HOST"] = "smtp.example.de"

# Mail scheitert: kein Absturz, nächster Takt versucht es erneut
versuche = []


def scheitert(*a):
    versuche.append(a)
    raise OSError("SMTP weg")


w5 = push_zentrale.Wache(wdb, URL, senden=scheitert)
w5.pruefen(0)
w5.pruefen(600)
check(len(versuche) == 1 and w5.zustand()["gemeldet"] is False, "Mail gescheitert: nicht gemeldet")
w5.pruefen(900)
check(len(versuche) == 2, "nächster Takt: neuer Versuch")

# ohne Schlüssel: nichts prüfen
wleer = open_db(Path(tempfile.mkdtemp()))
gesehen.clear()
w6 = push_zentrale.Wache(wleer, URL, senden=senden)
w6.pruefen(0)
w6.ports_pruefen(0)
check(not gesehen and w6.zustand()["ok"] is None and not push_zentrale.gesetzt(wleer), "ohne Schlüssel: keine Anfrage")
check(push_zentrale.gesetzt(wdb), "gesetzt()")

# Ports von außen
zentrale["health"] = (200, {"ok": True, "apns": True})
gesehen.clear()
w.ports_pruefen(5000)
e = w.zustand()["erreichbar"]
check(e == {"ip": "203.0.113.7", "ports": {"80": True, "443": True, "5061": False}, "zeit": 5000}, f"erreichbar gespeichert {e}")
check(gesehen == [("POST", "/v1/erreichbar", f"Bearer {SCHLUESSEL}")], f"POST /v1/erreichbar mit Bearer {gesehen}")
zentrale["erreichbar"] = (429, {"fehler": "Zu oft"})
w.ports_pruefen(5030)
check(w.zustand()["erreichbar"] == e, "429: alter Stand bleibt")
zentrale["erreichbar"] = (200, {"ip": "203.0.113.7", "ports": {"80": False}})
w.ports_pruefen(8600)
check(w.zustand()["erreichbar"]["ports"] == {"80": False} and w.zustand()["erreichbar"]["zeit"] == 8600, "neuer Stand übernommen")
wweg = push_zentrale.Wache(wdb, "http://127.0.0.1:9", senden=senden)
wweg.ports_pruefen(0)
check(wweg.zustand()["erreichbar"] is None, "Zentrale weg: kein Stand, kein Fehler")

# ---------------------------------------------------------------- empfaenger(): auch für die Mail der Standort-Proxys
edb = open_db(Path(tempfile.mkdtemp()))
check(push_zentrale.empfaenger(edb) == "", "empfaenger: ohne alles leer")
edb.put("telrise-acme", {"email": "zertifikat@example.de"})
check(push_zentrale.empfaenger(edb) == "zertifikat@example.de", "empfaenger: ohne meldung_an die E-Mail aus telrise-acme")
edb.put("push-zentrale", {"meldung_an": " technik@example.de "})
check(push_zentrale.empfaenger(edb) == "technik@example.de", "empfaenger: meldung_an hat Vorrang")
edb.put("push-zentrale", {"meldung_an": ""})
check(push_zentrale.empfaenger(edb) == "zertifikat@example.de", "empfaenger: leeres meldung_an zählt nicht")

# ---------------------------------------------------------------- mit CME: keine Route
code = ("import os, sys; sys.path.insert(0, %r); os.environ.pop('ANLAGE', None); import telrise, push_zentrale;"
        "app = telrise.create_app(telrise.DemoRouter());"
        "print(any(r.rule.startswith('/api/push-zentrale') for r in app.url_map.iter_rules()));"
        "r = app.test_client().get('/api/push-zentrale'); print(r.status_code, r.get_data(as_text=True))") % ROOT
env = {k: v for k, v in os.environ.items() if k != "ANLAGE"}
env.update(VM_CONFIG_DIR=tempfile.mkdtemp(), PHONEAPP_DATA_DIR=tempfile.mkdtemp())
p = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, timeout=120)
zeilen = p.stdout.strip().splitlines()[-2:]     # davor Startmeldungen der CME-Seite
ok_ = p.returncode == 0 and zeilen[0] == "False"
check(ok_, "mit CME: keine Route /api/push-zentrale" + ("" if ok_ else f" {p.stdout} {p.stderr[-500:]}"))
# mit CME macht on_error aus jedem 404 eine 500 mit „404 Not Found“ im Text (bewusst unverändert, siehe CLAUDE.md)
check(zeilen[1].startswith("404") or "404 Not Found" in zeilen[1], f"mit CME: nicht gefunden ({zeilen[1][:30]}…)")
print("alle Prüfungen bestanden")
