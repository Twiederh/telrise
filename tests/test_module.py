"""Module ein/aus (modul.py): ohne Container im DB-Dokument module, mit Container über den Dienste-Agenten (Attrappe).
Start: tests/run.sh test_module"""
import json, os, sqlite3, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
d = tempfile.mkdtemp()
os.environ.update(ANLAGE="asterisk", TELRISE_ANMELDUNG="offen", TELRISE_DEMO="", VM_CONFIG_DIR=d + "/cfg", PHONEAPP_DATA_DIR=d + "/push",
                  VM_SPOOL_DIR=d + "/spool", VM_HOST_IP="192.168.10.110", SIP_DOMAIN="anlage.test", VM_AMI_SECRET="probe", SIP_GW_NAME="")
os.environ.pop("CME_HOST", None)
os.environ["MENUE_SPRACHE_ERSATZ"] = "1"           # Sprachausgabe: 1 s Stille statt Piper
os.environ.update(SPRACHE_HOST="127.0.0.1", SPRACHE_PORT="9")   # Spracherkennung: niemand hört dort
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
import anlage_asterisk
import telrise
import modul
import waehlplan
from flask import Flask


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


TOKEN = "t0ken-fuer-den-test"
gesehen = []                                      # (Methode, Pfad, Körper)
agent = {"module": ["aufzeichnung"], "put": 200}  # Stand der Attrappe; put: Status oder "langsam"


class Attrappe(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def antwort(self, status, obj):
        roh = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(roh)))
        self.end_headers()
        try:
            self.wfile.write(roh)
        except BrokenPipeError:     # Zeitablauf: telrise wartet nicht mehr
            pass

    def behandeln(self, methode):
        laenge = int(self.headers.get("Content-Length") or 0)
        koerper = json.loads(self.rfile.read(laenge) or b"{}") if laenge else {}
        gesehen.append((methode, self.path, koerper))
        if self.headers.get("Authorization") != f"Bearer {TOKEN}":
            return self.antwort(401, {"fehler": "Nicht angemeldet"})
        if self.path == "/status":
            return self.antwort(200, {"version": "a" * 40, "module": agent["module"], "frei": 7 * 1048576, "dienste": []})
        if self.path == "/module" and methode == "PUT":
            if agent["put"] == 409:
                return self.antwort(409, {"fehler": "Ein Auftrag läuft gerade, bitte später noch einmal."})
            if agent["put"] == 503:
                return self.antwort(503, {"fehler": "Docker antwortet nicht"})
            if agent["put"] == "langsam":
                time.sleep(2)           # länger als modul.ZEITLIMIT_AGENT im Test, der Agent schaltet trotzdem
            agent["module"] = koerper["an"]
            return self.antwort(200, {"module": koerper["an"]})
        self.antwort(404, {"fehler": "Unbekannter Aufruf"})

    def do_GET(self):
        self.behandeln("GET")

    def do_PUT(self):
        self.behandeln("PUT")


server = ThreadingHTTPServer(("127.0.0.1", 0), Attrappe)
threading.Thread(target=server.serve_forever, daemon=True).start()
os.environ.update(AGENT_URL=f"http://127.0.0.1:{server.server_address[1]}", AGENT_TOKEN=TOKEN)


class Ami:
    def __init__(self):
        self.befehle = []

    def command(self, cmd):
        if " show " not in cmd and cmd != "confbridge list":
            self.befehle.append(cmd)
        return ""


ami = Ami()
anlage_asterisk.ami_verbindung = lambda: ami
anlage_asterisk.Halten.start = lambda self: None
app = telrise.create_app(anlage_asterisk.KeineCme())
c = app.test_client()
an = app.config["ANLAGE"]
cfg = Path(d + "/cfg")
ext, mb = cfg / "extensions_anlage.conf", cfg / "mailboxes.conf"


def put(art, key, /, **w):
    r = c.put(f"/api/anlage/{art}/{key}", json=w)
    return r.status_code, r.get_json()


def ok(art, key, /, **w):
    s, j = put(art, key, **w)
    check(s == 200 and j["ok"], f"{art} {key} gespeichert {j.get('error', '')}")
    return j


def schalten(mid, wert, client=None):
    r = (client or c).put(f"/api/module/{mid}", json={"an": wert})
    return r.status_code, r.get_json()


def dokument():
    return an.db.get("module", None)


def liste(client=None):
    return {m["id"]: m for m in (client or c).get("/api/module").get_json()["module"]}


# --- Modulliste ---
check(set(modul.MODULE) == {"voicemail", "ansagemenue", "konferenzen", "telefonbuch", "chat", "fax", "jitsi", "sprache", "aufzeichnung", "abschrift", "cisco", "cisco-vpn", "ki", "warteschlangen", "videokonferenz"},
      "feste Kennungen")
check({k for k, m in modul.MODULE.items() if m["container"]} == {"sprache", "aufzeichnung", "abschrift", "cisco", "cisco-vpn", "ki", "videokonferenz"}, "Container-Module")
check(modul.MODULE["abschrift"]["bedarf"] == {"speicher_mb": 1500, "platz_mb": 3000, "ports": [], "hinweis": "2 Prozessorkerne"},
      "Bedarf der Abschrift")
check(all(m["bedarf"]["ports"] == [] for m in modul.MODULE.values()), "keine Ports von außen")
class OhneStand:
    def get(self, name, default):
        return default
check(modul.aus(OhneStand(), agent=False) == set(), "ohne Agent: alles an")
check(modul.aus(OhneStand(), agent=True) == {"sprache", "aufzeichnung", "abschrift", "cisco", "cisco-vpn", "ki", "videokonferenz"},
      "mit Agent, noch ohne gemerkten Stand: Container-Module aus (B1-Standard)")
app.config["MODULE_ABGLEICH"].join(5)
check(dokument()["container_an"] == ["aufzeichnung"] and modul.aus(an.db) == {"sprache", "abschrift", "cisco", "cisco-vpn", "ki", "videokonferenz"},
      "Start: Stand des Agenten im Hintergrund übernommen")

# --- Grunddaten ---
ok("anschluss", "21", neu=True, name="Thomas", standort=1)
ok("anschluss", "22", neu=True, name="Küche", standort=1)
ok("postfach", "21", eingeschaltet=True, pin="0471")
ok("leitung", "neu", name="Amt", art="trunk", standort=1, host="10.0.0.5")
TTS = {"text": "Willkommen.", "voice": "de_DE-thorsten-medium", "speed": 1.0}

# --- Voicemail aus und wieder an ---
vorher_ext, vorher_mb = ext.read_bytes(), mb.read_bytes()
check(b"exten => *98,1" in vorher_ext and b"21 => 0471" in vorher_mb and b"*43" in vorher_ext, "vorher: *98, *43 und Postfach")
j = c.get("/api/module").get_json()
an_ = {m["id"]: m["an"] for m in j["module"]}
check(j["agent"] is True and an_ == {**{k: True for k in modul.MODULE}, "sprache": False, "abschrift": False, "cisco": False, "cisco-vpn": False, "ki": False, "videokonferenz": False},
      f"GET: interne an, Container-Module wie der Agent meldet {an_}")
check(isinstance(j["frei"], int) and not isinstance(j["frei"], bool) and j["frei"] == 7, f"frei in MB aus dem Agenten {j['frei']}")
check(j["speicher_frei"] is None or isinstance(j["speicher_frei"], int), "speicher_frei: Zahl oder None")
check(dokument()["container_an"] == ["aufzeichnung"], "GET merkt sich die Container-Module aus /status")
check(modul.aus(an.db) == {"sprache", "abschrift", "cisco", "cisco-vpn", "ki", "videokonferenz"}, "aus: Container-Module laut Zwischenspeicher")
agent["module"] = ["sprache", "aufzeichnung", "abschrift"]
c.get("/api/module")
check(modul.aus(an.db) == {"cisco", "cisco-vpn", "ki", "videokonferenz"}, "alle Container-Module (außer cisco und ki, nie an) wieder an")

s, j = schalten("voicemail", False)
check(s == 200 and j["ok"], f"Voicemail aus {j}")
check(b"*98" not in ext.read_bytes() and b"exten => *43,1" in ext.read_bytes(), "ohne *98, *43 bleibt")
check(b"aufsprechen" not in ext.read_bytes() and b"21 =>" not in mb.read_bytes(), "kein Postfach im Wählplan und in mailboxes.conf")
zeile = sqlite3.connect(d + "/cfg/telrise.db").execute("SELECT nummer, eingeschaltet, pin FROM postfach").fetchall()
check(zeile == [("21", 1, "0471")], f"Tabelle postfach unverändert {zeile}")
check(dokument()["aus"] == ["voicemail"] and liste()["voicemail"]["an"] is False, "Dokument und Liste: voicemail aus")
check(c.get("/api/anlage").get_json()["module"]["voicemail"] is False, "/api/anlage: module")
r = c.put("/api/anlage/postfach/21", json={"eingeschaltet": True, "pin": "0471"})
check(r.status_code == 400 and r.get_json()["error"] == "Das Modul Voicemail ist ausgeschaltet.", f"Postfach bei Voicemail aus {r.get_json()}")
s, j = schalten("voicemail", True)
check(s == 200 and ext.read_bytes() == vorher_ext and mb.read_bytes() == vorher_mb, "wieder an: beide Dateien byteweise wie vorher")
check(dokument()["aus"] == [], "Dokument: nichts aus")

# --- Ansagemenü: benutzt von einer Rufnummer ---
j = ok("menue", "neu", name="Hauptmenü", number="200", tts=TTS,
       keys={"1": {"action": "dial", "target": "22"}, "2": {"action": "voicemail", "target": "21"}})
mid = j["id"]
ok("rufnummer", "+4930274444", neu=True, leitung=1, ziel="200")
doc = dokument()
s, j = schalten("ansagemenue", False)
check(s == 400 and j["error"] == "Wird noch benutzt: Rufnummer +4930274444.", f"Ansagemenü benutzt {j}")
check(dokument() == doc and b"[ivr-" in ext.read_bytes(), "Dokument und Wählplan unverändert")
check(liste()["ansagemenue"]["nutzer"] == ["Rufnummer +4930274444"], "Nutzer in der Liste")
s, j = schalten("voicemail", False)
check(s == 400 and j["error"] == "Wird noch benutzt: Menü Hauptmenü.", f"Voicemail benutzt vom Menü {j}")
ok("rufnummer", "+4930274444", leitung=1, ziel="21")
vorher_ext = ext.read_bytes()
s, j = schalten("ansagemenue", False)
check(s == 200 and b"[ivr-" not in ext.read_bytes() and b"Goto(ivr-" not in ext.read_bytes(), "Ansagemenü aus: keine Menüs im Wählplan")
def menue_zahl():
    return sqlite3.connect(d + "/cfg/telrise.db").execute("SELECT count(*) FROM menue").fetchone()[0]
check(menue_zahl() == 1, "Menü bleibt in der Tabelle")
s, j = put("menue", "neu", name="Zweites", number="201", tts=TTS, keys={})
check(s == 400 and j["error"] == "Das Modul Ansagemenü ist ausgeschaltet." and menue_zahl() == 1, f"neues Menü abgelehnt {j}")
s, j = put("rufnummer", "+4930274444", leitung=1, ziel="200")
check(s == 400 and "Ansagemenü ist ausgeschaltet" in j["error"], f"Rufnummer auf Menü abgelehnt {j}")
s, j = schalten("ansagemenue", True)
check(s == 200 and ext.read_bytes() == vorher_ext, "Ansagemenü wieder an: Wählplan byteweise wie vorher")
check(schalten("ansagemenue", False)[0] == 200, "Ansagemenü wieder aus")
check(c.delete(f"/api/anlage/menue/{mid}").status_code == 200, "Löschen bleibt erlaubt, auch wenn das Modul aus ist")
check(schalten("ansagemenue", True)[0] == 200, "Ansagemenü an")
mid = ok("menue", "neu", name="Hauptmenü", number="200", tts=TTS, keys={"1": {"action": "dial", "target": "22"}})["id"]

# --- Konferenzen: Menü-Taste zeigt auf einen Raum ---
rid = ok("konferenz", "neu", name="Besprechung", number="300", pin="1234")["id"]
ok("menue", str(mid), name="Hauptmenü", number="200", tts=TTS,
   keys={"1": {"action": "dial", "target": "22"}, "3": {"action": "conf", "target": str(rid)}})
s, j = schalten("konferenzen", False)
check(s == 400 and j["error"] == "Wird noch benutzt: Menü Hauptmenü.", f"Konferenzräume benutzt {j}")
ok("menue", str(mid), name="Hauptmenü", number="200", tts=TTS, keys={"1": {"action": "dial", "target": "22"}})
vorher_ext, cb = ext.read_bytes(), (cfg / "confbridge_anlage.conf").read_bytes()
s, j = schalten("konferenzen", False)
check(s == 200 and b"[conf-" not in ext.read_bytes() and b"exten => 300," not in ext.read_bytes(), "Konferenzräume aus")
s, j = put("konferenz", str(rid), name="Besprechung", number="300", pin="1234")
check(s == 400 and j["error"] == "Das Modul Konferenzräume ist ausgeschaltet.", f"Raum ändern abgelehnt {j}")
s, j = put("menue", str(mid), name="Hauptmenü", number="200", tts=TTS, keys={"3": {"action": "conf", "target": str(rid)}})
check(s == 400 and j["error"] == "Das Modul Konferenzräume ist ausgeschaltet.", f"Menü-Taste auf Raum abgelehnt {j}")
s, j = put("rufnummer", "+4930274444", leitung=1, ziel="300")
check(s == 400 and j["error"] == "Das Modul Konferenzräume ist ausgeschaltet.", f"Rufnummer auf Raum abgelehnt {j}")
check(schalten("konferenzen", True)[0] == 200 and ext.read_bytes() == vorher_ext
      and (cfg / "confbridge_anlage.conf").read_bytes() == cb, "Konferenzräume wieder an: Dateien byteweise wie vorher")

# --- Telefonbuch: kein Einfluss auf den Wählplan ---
vorher_ext = ext.read_bytes()
check(schalten("telefonbuch", False)[0] == 200 and ext.read_bytes() == vorher_ext, "Telefonbuch aus: Wählplan gleich")
check(schalten("telefonbuch", True)[0] == 200, "Telefonbuch wieder an")

# --- Chat: kein Einfluss auf den Wählplan, Schalter in /client/v1/info ---
vorher_ext = ext.read_bytes()
H_APP = {"Authorization": "Bearer " + c.post("/api/phoneapp/geheimnisse", json={}).get_json()["token"]}
check(c.get("/client/v1/info?ext=21", headers=H_APP).get_json()["chat"] is True, "Chat an: info chat true")
check(schalten("chat", False)[0] == 200 and ext.read_bytes() == vorher_ext, "Chat aus: Wählplan gleich")
check(c.get("/client/v1/info?ext=21", headers=H_APP).get_json()["chat"] is False, "Chat aus: info chat false")
check(c.get("/client/v1/chat?ext=21", headers=H_APP).status_code == 404, "Chat aus: 404")
check(schalten("chat", True)[0] == 200, "Chat wieder an")

# --- Spracherkennung (Container) ---
ok("menue", str(mid), name="Hauptmenü", number="200", tts=TTS, sprache=True, namen=True,
   keys={"1": {"action": "dial", "target": "22", "stichworte": ["küche"]}})
check(b"SpeechCreate" in ext.read_bytes(), "Menü mit Spracherkennung: SpeechCreate")
gesehen.clear()
s, j = schalten("sprache", False)
check(s == 200 and j["ok"], f"Spracherkennung aus {j}")
check([g[:2] for g in gesehen] == [("GET", "/status"), ("PUT", "/module")]
      and gesehen[-1][2] == {"an": ["aufzeichnung", "abschrift"]}, f"Agent bekam die Liste ohne sprache {gesehen}")
check(b"SpeechCreate" not in ext.read_bytes() and dokument()["container_an"] == ["aufzeichnung", "abschrift"],
      "Wählplan ohne SpeechCreate, container_an gespeichert")
d_ = modul.fuer_waehlplan(an.daten(), {"sprache"})
check(all(m["sprache"] is False and m["namen"] is False for m in d_.menues), "fuer_waehlplan: Menüs ohne Sprache und Namen")

for status in (409, 503):
    agent["put"] = status
    doc, vorher_ext = dokument(), ext.read_bytes()
    s, j = schalten("sprache", True)
    check(s == status and not j["ok"] and j["error"], f"Agent {status}: durchgereicht {j}")
    check(dokument() == doc and ext.read_bytes() == vorher_ext, f"Agent {status}: container_an und Wählplan unverändert")
agent["put"] = 200
gesehen.clear()
s, j = schalten("sprache", True)
check(s == 200 and gesehen[-1][2] == {"an": ["aufzeichnung", "abschrift", "sprache"]}, f"Erfolg: alte Liste plus Modul {gesehen}")
check(b"SpeechCreate" in ext.read_bytes() and dokument()["container_an"] == ["aufzeichnung", "abschrift", "sprache"],
      "Spracherkennung wieder an")

# Zeitablauf: der Agent arbeitet noch (Image-Pull) -> eigene Meldung, Stand unverändert
agent["put"], modul.ZEITLIMIT_AGENT = "langsam", 1
doc, vorher_ext = dokument(), ext.read_bytes()
s, j = schalten("sprache", False)
check(s == 504 and j["error"] == modul.ARBEITET_NOCH, f"Zeitablauf: 504 mit eigener Meldung {j}")
check(dokument() == doc and ext.read_bytes() == vorher_ext, "Zeitablauf: container_an und Wählplan unverändert")
time.sleep(1.5)                     # die Attrappe schaltet nach 2 s
agent["put"], modul.ZEITLIMIT_AGENT = 200, 600
c.get("/api/module")
check(dokument()["container_an"] == ["aufzeichnung", "abschrift"] and b"SpeechCreate" not in ext.read_bytes(),
      "nächstes Laden übernimmt den Stand des Agenten")

# Zwei Schaltvorgänge gleichzeitig: der zweite wartet nicht und überschreibt den ersten nicht (lokale Sperre)
agent["put"] = "langsam"
gesehen.clear()
erst = {}
t1 = threading.Thread(target=lambda: erst.update(r=schalten("sprache", True, app.test_client())))
t1.start()
time.sleep(0.5)                     # der erste hängt im PUT an die Attrappe (2 s)
s, j = schalten("abschrift", False, app.test_client())
check(s == 409 and j["error"] == modul.SCHALTET_SCHON, f"zweiter Schaltvorgang abgelehnt {j}")
t1.join(10)
agent["put"] = 200
check(erst["r"][0] == 200 and [g[:2] for g in gesehen] == [("GET", "/status"), ("PUT", "/module")]
      and agent["module"] == ["aufzeichnung", "abschrift", "sprache"], f"erster geschaltet, nur ein Auftrag {erst} {gesehen}")
check(schalten("abschrift", True)[0] == 200, "danach wieder frei")

# Karte „Dienste und Updates“ schaltet am Modul-Tab vorbei: Stand und Wählplan danach abgeglichen
r = c.put("/api/dienste/module", json={"an": ["aufzeichnung", "abschrift", "sprache"]})
check(r.status_code == 200 and dokument()["container_an"] == ["aufzeichnung", "abschrift", "sprache"]
      and b"SpeechCreate" in ext.read_bytes(), f"PUT /api/dienste/module: Stand und Wählplan abgeglichen {r.get_json()}")

# Stand fehlt (mit Agent): Container-Module zählen als aus
an.db.put("module", {k: v for k, v in dokument().items() if k != "container_an"})
an.schreiben()
check(b"SpeechCreate" not in ext.read_bytes(), "ohne gemerkten Stand: Spracherkennung gefiltert")
c.get("/api/module")
check(b"SpeechCreate" in ext.read_bytes(), "GET holt den Stand, Spracherkennung wieder im Wählplan")

# Aufzeichnung (Container): aus und wieder an, Wählplan byteweise gleich
an.db.put("telrise-recording", {"enabled": True, "mode": "always", "notice": False, "leitungen": [1]})
an.schreiben()
vorher_ext = ext.read_bytes()
check(b"exten => 1,1,Return(always)" in vorher_ext, "Aufzeichnung der Leitung im Wählplan")
s, j = schalten("aufzeichnung", False)
check(s == 200 and b"Return(always)" not in ext.read_bytes() and b"; Aufzeichnung aus" in ext.read_bytes(), "Aufzeichnung aus")
s, j = schalten("aufzeichnung", True)
check(s == 200 and ext.read_bytes() == vorher_ext, "Aufzeichnung wieder an: Wählplan byteweise wie vorher")

# ohne Dienste-Agent (Testanlage)
leer = Flask("ohne")
modul.register(leer, an, None)
oa = leer.test_client()
s, j = schalten("sprache", False, oa)
check(s == 400 and j["error"] == "Nur in der Installation mit Dienste-Agent.", f"ohne Agent: Container-Modul nicht schaltbar {j}")
j = oa.get("/api/module").get_json()
check(j["agent"] is False and isinstance(j["frei"], int), f"ohne Agent: agent false, frei von der Platte {j}")
check(schalten("voicemail", False, oa)[0] == 200 and schalten("voicemail", True, oa)[0] == 200, "ohne Agent: internes Modul schaltbar")

# Agent beim Start nicht erreichbar: der Abgleich wiederholt sich im Hintergrund bis zum ersten Erfolg
from dienste import AgentFehler


class Wackelt:
    def __init__(self, fehlschlaege):
        self.rest, self.aufrufe = fehlschlaege, 0

    def aufruf(self, methode, pfad, daten=None, zeitlimit=None):
        self.aufrufe += 1
        if self.rest:
            self.rest -= 1
            raise AgentFehler(503, "Dienste-Agent nicht erreichbar")
        return {"module": ["aufzeichnung"], "frei": 0}


modul.ABGLEICH_PAUSE, pause_vorher = 0.05, modul.ABGLEICH_PAUSE
w = Wackelt(3)
wa = Flask("wackelt")
modul.register(wa, an, w)
wa.config["MODULE_ABGLEICH"].join(5)
check(not wa.config["MODULE_ABGLEICH"].is_alive() and w.aufrufe == 4 and dokument()["container_an"] == ["aufzeichnung"],
      f"Abgleich: drei Fehlschläge, beim vierten übernommen, dann Ende ({w.aufrufe} Aufrufe)")
time.sleep(0.2)
check(w.aufrufe == 4, "nach dem Erfolg keine weiteren Abfragen")
modul.ABGLEICH_PAUSE = pause_vorher
check(pause_vorher == 60, "Pause zwischen den Versuchen: 60 s")
c.get("/api/module")                # Stand der Attrappe wieder übernehmen

# --- Eingaben ---
check(schalten("gibtsnicht", False)[0] == 404, "unbekanntes Modul: 404")
check(schalten("voicemail", "nein")[0] == 400, "an muss wahr oder falsch sein")
check(c.put("/api/module/voicemail", data="x").status_code == 400, "kein JSON: 400")

# --- fuer_waehlplan ohne Ausschalten: unverändert ---
dd = an.daten()
check(modul.fuer_waehlplan(dd, set()) == dd, "nichts aus: Daten unverändert")
check(waehlplan.extensions(modul.fuer_waehlplan(dd, {"aufzeichnung"})) == waehlplan.extensions(
    __import__("dataclasses").replace(dd, aufnahme={})), "aufzeichnung aus: aufnahme leer")

# --- Oberfläche ---
c.post("/api/einrichtung/abschliessen", json={})     # mit AGENT_URL leitet / sonst auf den Assistenten um
html = c.get("/").get_data(as_text=True)
check('id="tab-module"' in html and 'data-modul="telefonbuch"' in html, "Startseite: Tab Module, data-modul am Telefonbuch")
check(all(f'data-modul="{k}"' in html for k in ("ansagemenue", "konferenzen", "aufzeichnung")), "data-modul an Menü, Konferenz, Aufzeichnung")
check(c.get("/static/module.js").status_code == 200, "static/module.js wird ausgeliefert")
import subprocess
st = subprocess.run(["node", "--check", *[os.path.join(ROOT, "static", f) for f in ("module.js", "anlage.js")]], capture_output=True, text=True) \
    if __import__("shutil").which("node") else None
check(st is None or st.returncode == 0, f"node --check: {st and st.stderr}")
print("alles grün")
