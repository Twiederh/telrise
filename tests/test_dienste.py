"""Karte „Dienste und Updates“ (dienste.py) gegen eine Agent-Attrappe.
Start: tests/run.sh test_dienste"""
import json, os, re, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
d = tempfile.mkdtemp()
os.environ.update(ANLAGE="asterisk", TELRISE_ANMELDUNG="offen", TELRISE_DEMO="", VM_CONFIG_DIR=d + "/cfg", PHONEAPP_DATA_DIR=d + "/push",
                  VM_SPOOL_DIR=d + "/spool", VM_HOST_IP="192.168.10.110", SIP_DOMAIN="anlage.test", VM_AMI_SECRET="probe", SIP_GW_NAME="")
os.environ.pop("CME_HOST", None)
os.environ["MENUE_SPRACHE_ERSATZ"] = "1"
os.environ.update(SPRACHE_HOST="127.0.0.1", SPRACHE_PORT="9")
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
import anlage_asterisk
import wartung_gemeinsam
import telrise
import dienste
from flask import Flask

TOKEN = "t0ken-fuer-den-test"
SHA = "b" * 40
AID = "0123456789ab"


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


gesehen = []          # (Methode, Pfad, Token, Körper)
verhalten = {"langsam": 0, "versionen": 200}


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
        koerper = json.loads(self.rfile.read(laenge) or b"{}") if laenge else {}
        gesehen.append((methode, self.path, self.headers.get("Authorization"), koerper))
        if self.headers.get("Authorization") != f"Bearer {TOKEN}":
            return self.antwort(401, {"fehler": "Nicht angemeldet"})
        if verhalten["langsam"]:
            time.sleep(verhalten["langsam"])
        if self.path == "/status":
            return self.antwort(200, {"version": "a" * 40, "module": [], "frei": 5 * 1048576, "auftrag": None,
                                      "zurueck_moeglich": True, "neuer": {"sha": SHA, "datum": "2026-12-16T10:00:00Z", "titel": "neu"},
                                      "dienste": [{"dienst": "web", "zustand": "running", "status": "Up", "gesundheit": "healthy",
                                                   "start": "2026-12-16T08:00:00Z", "neustarts": 0}]})
        if self.path.split("?")[0] == "/versionen":
            if verhalten["versionen"] != 200:
                return self.antwort(verhalten["versionen"], {"fehler": "Versionen nicht abrufbar: kein Netz"})
            return self.antwort(200, {"versionen": [{"sha": SHA, "datum": "2026-12-16T10:00:00Z", "titel": "neu"}], "aktuell": "a" * 40})
        if self.path == "/sperren":
            return self.antwort(200, {"zeit": 1, "an": True, "jails": ["telrise"], "versuche": [],
                                      "sperren": [{"jail": "telrise", "ip": "203.0.113.5", "seit": 1, "bis": 2}]})
        if self.path == "/sicherungen":
            return self.antwort(200, {"sicherungen": [{"name": "x.tar.gz", "groesse": 10, "zeit": "2026-12-16T09:00:00+01:00"}]})
        if self.path.startswith("/protokoll/"):
            return self.antwort(200, {"dienst": "web", "zeilen": 5, "text": "zeile\n"})
        if self.path == "/update":
            if koerper.get("version") == "c" * 40:
                return self.antwort(409, {"fehler": "Ein Auftrag läuft gerade, bitte später noch einmal."})
            return self.antwort(202, {"auftrag": AID})
        if self.path in ("/zurueck", "/sicherung"):
            return self.antwort(202, {"auftrag": AID})
        if self.path.startswith("/auftrag/"):
            return self.antwort(200, {"id": AID, "art": "sicherung", "zustand": "läuft", "schritte": ["Sichere …"]})
        if self.path.startswith("/neustart/") or self.path == "/module":
            return self.antwort(200, {"ok": True})
        self.antwort(404, {"fehler": "Unbekannter Aufruf"})

    def do_GET(self):
        self.behandeln("GET")

    def do_POST(self):
        self.behandeln("POST")

    def do_PUT(self):
        self.behandeln("PUT")


server = ThreadingHTTPServer(("127.0.0.1", 0), Attrappe)
threading.Thread(target=server.serve_forever, daemon=True).start()
URL = f"http://127.0.0.1:{server.server_address[1]}"

# --- ohne AGENT_URL: keine Routen --------------------------------------------------------------------------
os.environ.pop("AGENT_URL", None)
leer = Flask("leer")
check(dienste.aus_umgebung(leer) is False, "ohne AGENT_URL wird nichts registriert")
check(leer.test_client().get("/api/dienste").status_code == 404, "ohne AGENT_URL: /api/dienste gibt es nicht")

# --- im Betrieb ohne CME mit AGENT_URL ------------------------------------------------------------------------
os.environ.update(AGENT_URL=URL, AGENT_TOKEN=TOKEN)
anlage_asterisk.ami_verbindung = lambda: type("A", (), {"command": lambda s, c: ""})()
anlage_asterisk.Halten.start = lambda self: None
wartung_gemeinsam.starten = lambda g: None      # fragte sonst nebenher den Agenten
app = telrise.create_app(anlage_asterisk.KeineCme())
c = app.test_client()
app.config["MODULE_ABGLEICH"].join(5)     # modul.py fragt beim Start einmal /status
gesehen.clear()
check(c.get("/static/dienste.js").status_code == 200, "dienste.js wird ausgeliefert")
c.post("/api/einrichtung/abschliessen", json={})     # mit AGENT_URL leitet / sonst auf den Assistenten um
check('id="dienste-card"' in c.get("/").get_data(as_text=True) and "/static/dienste.js" in c.get("/").get_data(as_text=True),
      "Startseite hat Karte und Skript")

r = c.get("/api/dienste")
j = r.get_json()
check(r.status_code == 200 and j["ok"] and j["status"]["neuer"]["sha"] == SHA, "GET /api/dienste liefert Status")
check(j["sicherungen"]["sicherungen"][0]["name"] == "x.tar.gz" and "versionen" not in j, "… mit Sicherungen, ohne Versionen")
check([g[1] for g in gesehen] == ["/status", "/sicherungen"], "regelmäßiges Neuladen fragt die Versionen nicht ab")
j = c.get("/api/sperren").get_json()
check(j["ok"] and j["an"] and j["sperren"][0]["ip"] == "203.0.113.5", "GET /api/sperren")
check(leer.test_client().get("/api/sperren").status_code == 404, "Sperren nur mit Agent")
r = c.get("/api/dienste/versionen")
j = r.get_json()
check(r.status_code == 200 and j["versionen"][0]["sha"] == SHA and gesehen[-1][1] == "/versionen",
      "GET /api/dienste/versionen: Liste aus dem Zwischenspeicher des Agenten")
c.get("/api/dienste/versionen?frisch=1")
check(gesehen[-1][1] == "/versionen?frisch=1", "„Nach Updates suchen“: frisch=1 wird weitergereicht")
check(all(g[2] == f"Bearer {TOKEN}" for g in gesehen) and len(gesehen) == 5, "Token an jeden Aufruf des Agenten angehängt")

verhalten["versionen"] = 502
r = c.get("/api/dienste/versionen")
check(r.status_code == 502 and "kein Netz" in r.get_json()["error"], "Versionen nicht abrufbar: eigene Meldung")
check(c.get("/api/dienste").get_json()["ok"], "… Status und Sicherungen gehen weiter")
verhalten["versionen"] = 200

# Dienstnamen werden vor dem Weiterreichen geprüft
gesehen.clear()
for pfad, meth in (("/api/dienste/neustart/../../x", c.post), ("/api/dienste/neustart/nein", c.post), ("/api/dienste/protokoll/nein", c.get),
                   ("/api/dienste/protokoll/web%0Aweb", c.get)):
    r = meth(pfad, json={}) if meth == c.post else meth(pfad)
    check(r.status_code in (400, 404) and not gesehen, f"{pfad}: abgelehnt, nichts weitergereicht")
r = c.post("/api/dienste/neustart/kamailio", json={})
check(r.status_code == 200 and gesehen[-1][:2] == ("POST", "/neustart/kamailio"), "Neustart eines bekannten Dienstes wird weitergereicht")
r = c.get("/api/dienste/protokoll/web?zeilen=5")
check(r.get_json()["text"] == "zeile\n" and gesehen[-1][1] == "/protokoll/web?zeilen=5", "Protokoll mit Zeilenzahl")
check(c.get("/api/dienste/protokoll/web?zeilen=x").status_code == 400, "Zeilenzahl keine Zahl: 400")

# Update, Zurück, Sicherung, Auftrag, Module
gesehen.clear()
check(c.post("/api/dienste/update", json={"version": "main"}).status_code == 400 and not gesehen, "Update: nur vollständiger SHA")
r = c.post("/api/dienste/update", json={"version": SHA})
check(r.status_code == 200 and r.get_json()["auftrag"] == AID and gesehen[-1][3] == {"version": SHA}, "Update reicht Version weiter, Auftrag zurück")
r = c.post("/api/dienste/update", json={"version": "c" * 40})
check(r.status_code == 409 and "Auftrag läuft" in r.get_json()["error"], "Meldung des Agenten (409) kommt deutsch an")
check(c.post("/api/dienste/zurueck", json={}).get_json()["auftrag"] == AID, "Zurück")
check(c.post("/api/dienste/sicherung", json={}).get_json()["auftrag"] == AID, "Sicherung")
r = c.get(f"/api/dienste/auftrag/{AID}")
check(r.get_json()["auftrag"]["zustand"] == "läuft", "Auftrag abfragen")
gesehen.clear()
check(c.get("/api/dienste/auftrag/..%2Fstatus").status_code == 404 and c.get("/api/dienste/auftrag/xyz").status_code == 404 and not gesehen,
      "Auftragskennung wird geprüft")
check(c.put("/api/dienste/module", json={"an": ["gibtsnicht"]}).status_code == 400 and not gesehen, "Module: unbekanntes Modul abgelehnt")
r = c.put("/api/dienste/module", json={"an": ["sprache", "abschrift"]})
check(r.status_code == 200 and gesehen[-2][:2] == ("PUT", "/module") and gesehen[-2][3] == {"an": ["sprache", "abschrift"]}, "Module weitergereicht")
check(gesehen[-1][:2] == ("GET", "/status"), "danach gleicht modul.py seinen Stand ab")

# falsches Token: Meldung statt Durchreichen von 401 (sonst meldet die Seite „abgemeldet“)
dienste_falsch = Flask("falsch")
dienste.register(dienste_falsch, URL, "falsch")
r = dienste_falsch.test_client().get("/api/dienste")
check(r.status_code == 502 and "Token" in r.get_json()["error"], "Agent lehnt Token ab: 502 mit Hinweis, nicht 401")

# Zeitlimit 5 s und Agent nicht erreichbar
verhalten["langsam"] = 7
t0 = time.time()
r = c.post("/api/dienste/sicherung", json={})
check(r.status_code == 503 and r.get_json()["error"] == "Dienste-Agent nicht erreichbar" and 4 < time.time() - t0 < 7, "Zeitlimit 5 s -> 503")
t0 = time.time()
r = c.post("/api/dienste/update", json={"version": SHA})
check(r.status_code == 503 and 4 < time.time() - t0 < 7, "Update: Agent antwortet sofort, Zeitlimit 5 s wie überall")
verhalten["langsam"] = 0
tot = Flask("tot")
dienste.register(tot, "http://127.0.0.1:9", TOKEN)
r = tot.test_client().get("/api/dienste")
check(r.status_code == 503 and r.get_json() == {"ok": False, "error": "Dienste-Agent nicht erreichbar"}, "Agent nicht erreichbar: 503 mit Meldung")
print("alles in Ordnung")
check(c.get("/static/wartung.js").status_code == 200, "wartung.js wird ausgeliefert")
with open(os.path.join(ROOT, "static", "anlage.html"), encoding="utf-8") as f:
    skripte = set(re.findall(r'src="(/static/[^"]+\.js)"', f.read()))
import glob
quelltext = "".join(open(p, encoding="utf-8").read() for p in glob.glob(os.path.join(ROOT, "*.py")))
fehlt = sorted(x for x in skripte if f'"{x}"' not in quelltext)       # static/ liefert Flask nicht selbst aus
check("/static/zugang.js" in skripte and not fehlt, f"jedes Skript der Seite hat eine Route {fehlt}")
check(c.get("/static/zugang.js").status_code == 200, "zugang.js wird ausgeliefert")
