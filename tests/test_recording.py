"""Gesprächsaufzeichnung (recording.py): Teil 1 hält die Ausgabe mit CME fest (Fixture tests/daten/recording-cme-vorher.json),
Teil 2 prüft den Betrieb ohne CME mit einem Fake-Treiber. Start: tests/run.sh test_recording
Fixture neu schreiben (nur mit Absicht): FIXTURE_NEU=1, Repo schreibbar eingehängt."""
import json, os, shutil, sys, tempfile, time
from pathlib import Path
d = tempfile.mkdtemp()
os.environ.update(TELRISE_DEMO="true", PHONEAPP_DATA_DIR=d + "/push", VM_REC_DIR=d + "/rec", CME_HOST="192.168.20.4",
                  VM_HOST_IP="192.168.10.110", SIP_GW_NAME="sip-gw.example.de")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
FIXTURE = ROOT / "tests" / "daten" / "recording-cme-vorher.json"


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


tmp = Path(tempfile.gettempdir())
cfg = tmp / "telrise-demo-vm" / "config"
recdir = tmp / "telrise-demo-rec"
for p in (tmp / "telrise-demo-vm", recdir):
    shutil.rmtree(p, ignore_errors=True)

import telrise
from db import open_db
import recording

# ---------------- Teil 1: mit CME, wie bisher ----------------

cfg.mkdir(parents=True)
DB = open_db(cfg)
DB.put("telrise-apps", {"fax": [{"id": "f1", "number": "+4930271234", "name": "Fax", "email": ""}], "ivrs": []})
DB.put("telrise-recording", {"internal": ["21", "+4930272024990", "+49301234"], "notice": True, "prefix": "8199"})
(cfg / "sounds").mkdir()
(cfg / "sounds" / "rec-notice.wav").write_bytes(b"RIFF")
app = telrise.create_app(telrise.DemoRouter())
c = app.test_client()
out = {"conf_mit_ansage": (cfg / "extensions_rec.conf").read_text()}
check("[telrise-recnotice]" in out["conf_mit_ansage"] and "Playback(" in out["conf_mit_ansage"], "Wählplan mit Ansage geschrieben")
c.delete("/api/recording/notice")
out["conf_ohne_ansage"] = (cfg / "extensions_rec.conf").read_text()
check("Playback(" not in out["conf_ohne_ansage"], "Wählplan ohne Ansage")


def normal(j):
    j = json.loads(json.dumps(j))
    j["recordings"] = [{k: v for k, v in r.items() if k not in ("id", "start", "file")} for r in j["recordings"]]
    return j


out["get"] = normal(c.get("/api/recording").get_json())
out["get_suche"] = normal(c.get("/api/recording?q=Anna").get_json())
S = c.get("/api/recording").get_json()["settings"]
OK = {"enabled": True, "transcript": True, "mail": True, "emails": {"21": "name@example.com"}, "default_email": "chef@example.com",
      "retention_days": 30, "min_secs": 5, "notice": False, "prefix": "8123", "mode": "demand"}
puts = []
for name, body in (("gueltig", OK),
                   ("tage", {**OK, "retention_days": 4000}),
                   ("tage_text", {**OK, "retention_days": "abc"}),
                   ("sekunden", {**OK, "min_secs": 61}),
                   ("nummer", {**OK, "emails": {"2x": "name@example.com"}}),
                   ("mail", {**OK, "emails": {"21": "kaputt"}}),
                   ("standardmail", {**OK, "default_email": "kaputt"}),
                   ("vorwahl", {**OK, "prefix": "1"}),
                   ("vorwahl_belegt", {**OK, "prefix": "10"}),
                   ("modus", {**OK, "mode": "manchmal"})):
    r = c.put("/api/recording/settings", json=body)
    puts.append([name, r.status_code, r.get_json()])
out["put"] = puts
out["nach_put_settings"] = c.get("/api/recording").get_json()["settings"]
out["nach_put_datei"] = json.loads((cfg / "telrise-recording.json").read_text())
out["nach_put_conf"] = (cfg / "extensions_rec.conf").read_text()

# laufendes Gespräch ein/aus
rid = "20261122-160000-abcdef"
(recdir / ".status.json").write_text(json.dumps({"time": time.time(), "active": [
    {"id": rid, "numbers": ["21", "+4971112345678"], "recording": False, "start": 1000}]}))
act = []
for name, ident, on in (("unbekannt", "20261122-160000-000000", True), ("ungueltig", "x", True), ("ein", rid, True), ("aus", rid, False)):
    r = c.post(f"/api/recording/active/{ident}", json={"on": on})
    st = json.loads((recdir / ".status.json").read_text())
    act.append([name, r.status_code, r.get_json(), [a["recording"] for a in st["active"]]])
out["active"] = act
out["control"] = json.loads((recdir / ".control.json").read_text())
r = c.post("/api/recording/router", json={"peers": []})
out["router_ohne_peers"] = [r.status_code, r.get_json()]

if os.environ.get("FIXTURE_NEU"):
    FIXTURE.write_text(json.dumps(out, indent=1, ensure_ascii=False, sort_keys=True) + "\n")
    print("Fixture geschrieben")
alt = json.loads(FIXTURE.read_text())
neu = json.loads(json.dumps(out, sort_keys=True))
for k in alt:
    check(alt[k] == neu[k], f"mit CME unverändert: {k}")
check(set(alt) == set(neu), "mit CME: gleiche Teile")

# ---------------- Teil 2: ohne CME, Fake-Treiber ----------------
from flask import Flask


class FakeTreiber:
    def __init__(self):
        self.gesetzt, self.angewandt, self.ansagen, self.laufend = [], [], [], []
        self.ansage_da, self.kaputt = False, False

    def status(self): return {"online": True, "time": time.time(), "active": self.laufend}
    def active(self): return self.laufend
    def set(self, rid, on): self.gesetzt.append((rid, on))
    def leitungen(self): return [{"id": 1, "name": "Amt", "aktiv": True}, {"id": 2, "name": "Zweit", "aktiv": False}]
    def notice(self, text, voice=None, speed=None):
        if self.kaputt:
            raise RuntimeError("Piper fehlt")
        self.ansagen.append((text, voice, speed)); self.ansage_da = True
    def notice_exists(self): return self.ansage_da
    def apply(self, s): self.angewandt.append(json.loads(json.dumps(s)))


cfg2 = Path(d) / "cfg-anlage"
cfg2.mkdir()
(cfg2 / "sounds").mkdir()
fake = FakeTreiber()
RAEUME = {"aufzeichnen": False}
app2 = Flask("anlage")
recording.register_anlage(app2, False, {
    "cfgdir": cfg2, "db": open_db(cfg2), "treiber": fake, "numbers": lambda: [{"number": "21", "name": "Eins"}, {"number": "22", "name": "Zwei"}],
    "mail_ready": True, "vm_emails": lambda: {"21": "name@example.com"}, "tts_info": lambda: {"available": True, "voices": []},
    "own": lambda: ["+4930271234"], "raeume_aufzeichnen": lambda: RAEUME["aufzeichnen"]})
c2 = app2.test_client()
Rdir = Path(d) / "rec"
Rdir.mkdir(exist_ok=True)

g = c2.get("/api/recording").get_json()
check(g["ok"] and g["anlage"] is True and g["router"] is None and g["leitungen"] == fake.leitungen(), "GET: anlage, router null, leitungen")
check(set(out["get"]) | {"anlage", "leitungen"} == set(g), f"GET: dieselben Schlüssel wie mit CME plus anlage und leitungen {set(g) ^ set(out['get'])}")
check(g["settings"]["enabled"] is False and g["settings"]["leitungen"] == [], "Standard: aus, keine Leitungen")
check(g["settings"]["transcript"] is False, "Standard ohne CME: keine Abschrift (kein whisper im Stack der Anlage)")
check(set(out["get"]["settings"]) | {"leitungen"} == set(g["settings"]), "settings: dieselben Schlüssel plus leitungen")
check(g["settings"]["internal"] == ["21", "22"] and g["settings"]["own"] == ["+4930271234"]
      and g["settings"]["vm_emails"] == {"21": "name@example.com"}, "Rufnummern an den Recorder weitergegeben")
check(g["notice"] == {"exists": False} and g["vm_emails"] == {"21": "name@example.com"} and g["mail_ready"] is True, "Ansage, Adressen")

OK2 = {"enabled": True, "transcript": True, "mail": True, "emails": {"21": "name@example.com"}, "default_email": "",
       "retention_days": 30, "min_secs": 5, "notice": True, "prefix": "5", "mode": "demand", "leitungen": [2, "1", 2]}
# Befund 2: Ansage an, aber keine Datei -> Standardtext vorlesen; geht das nicht, wird nicht gespeichert
fake.kaputt = True
r = c2.put("/api/recording/settings", json=OK2)
check(r.status_code == 400 and "Ansage" in r.get_json()["error"] and "Piper fehlt" in r.get_json()["error"] and fake.angewandt == []
      and open_db(cfg2).get("telrise-recording", {}).get("enabled") is not True, f"Ansage nicht erzeugbar: abgelehnt {r.get_json()}")
fake.kaputt = False
r = c2.put("/api/recording/settings", json={**OK2, "notice": False})
check(r.status_code == 200 and fake.ansagen == [], "Ansage aus: keine erzeugt")
r = c2.put("/api/recording/settings", json={**OK2, "enabled": False})
check(r.status_code == 200 and fake.ansagen == [], "Aufzeichnung aus: keine erzeugt")
r = c2.put("/api/recording/settings", json={**OK2, "leitungen": []})
check(r.status_code == 200 and fake.ansagen == [], "keine Leitung und kein Raum: keine erzeugt")
RAEUME["aufzeichnen"] = True
r = c2.put("/api/recording/settings", json={**OK2, "leitungen": []})
check(r.status_code == 200 and fake.ansagen == [(recording.DEFAULT_NOTICE, "de_DE-thorsten-medium", 1.0)],
      f"Raum mit Aufzeichnen: Standardansage erzeugt {fake.ansagen}")
check(c2.get("/api/recording").get_json()["settings"]["notice_tts"]["text"] == recording.DEFAULT_NOTICE, "Standardtext gemerkt")
RAEUME["aufzeichnen"] = False
fake.ansage_da, fake.angewandt = False, []
r = c2.put("/api/recording/settings", json=OK2)
check(r.status_code == 200 and len(fake.ansagen) == 2, "Leitung gewählt: Standardansage erzeugt")
r = c2.put("/api/recording/settings", json=OK2)
check(len(fake.ansagen) == 2, "Ansage da: nicht noch einmal")
fake.ansagen, fake.angewandt = [], []
r = c2.put("/api/recording/settings", json={**OK2, "leitungen": [1, 9]})
check(r.status_code == 400 and r.get_json()["error"] == "Unbekannte Leitung: 9" and fake.angewandt == [], f"unbekannte Leitung {r.get_json()}")
r = c2.put("/api/recording/settings", json={**OK2, "leitungen": ["x"]})
check(r.status_code == 400 and r.get_json()["error"] == "Ungültige Leitung: x", "Leitung keine Zahl")
r = c2.put("/api/recording/settings", json={**OK2, "retention_days": 4000})
check(r.status_code == 400 and "Aufbewahrung" in r.get_json()["error"], "gleiche Prüfung wie mit CME")
r = c2.put("/api/recording/settings", json={**OK2, "mode": "x"})
check(r.status_code == 400 and r.get_json()["error"] == "Modus: always oder demand.", "Modus geprüft")
r = c2.put("/api/recording/settings", json={**OK2, "prefix": "1"})     # ohne CME keine Vorwahl: kein Fehler, kein Eintrag
check(r.status_code == 200 and r.get_json()["ok"], f"Vorwahl wird nicht geprüft {r.get_json()}")
s2 = json.loads((cfg2 / "telrise-recording.json").read_text())
check(s2["leitungen"] == [2, 1] and s2["enabled"] and s2["mode"] == "demand" and s2["prefix"] == "8199",
      f"telrise-recording.json geschrieben, Leitungen ohne Doppelte, Vorwahl unberührt {s2}")
check(len(fake.angewandt) == 1 and fake.angewandt[-1]["leitungen"] == [2, 1], "apply nach dem Speichern")
check(not (cfg2 / "extensions_rec.conf").exists(), "keine Wählplandatei von telrise")
check(open_db(cfg2).get("telrise-recording", {})["leitungen"] == [2, 1], "Datenbankdokument")

rid = "20261122-160000-abcdef"
fake.laufend = [{"id": rid, "start": 1000, "recording": False, "mode": "demand", "numbers": ["21"], "events": []}]
r = c2.post(f"/api/recording/active/{rid}", json={"on": True})
check(r.get_json() == {"ok": True, "on": True} and fake.gesetzt == [(rid, True)], "active: ein geht an den Treiber")
r = c2.post("/api/recording/active/20261122-160000-000000", json={"on": True})
check(r.status_code == 400 and r.get_json()["error"] == "Das Gespräch ist schon beendet." and len(fake.gesetzt) == 1, "beendetes Gespräch")
check(c2.post("/api/recording/active/x", json={}).get_json()["error"] == "Ungültiges Gespräch.", "ungültige ID")
check(c2.get("/api/recording").get_json()["active"] == fake.laufend, "GET zeigt laufende Gespräche")
R = app2.config["RECORDING"]
R["set"](rid, False)
check(fake.gesetzt[-1] == (rid, False) and R["active"]() == fake.laufend and R["enabled"](), "RECORDING: set/active/enabled")
check(R["settings"]()["leitungen"] == [2, 1], "RECORDING: settings")
check(set(R) == set(app.config["RECORDING"]), "RECORDING: dieselben Schlüssel wie mit CME")

check(c2.post("/api/recording/router", json={"peers": ["1"]}).status_code == 404
      and c2.get("/api/recording/router").status_code == 404 and c2.delete("/api/recording/router").status_code == 404,
      "/api/recording/router gibt es ohne CME nicht")
check(c2.post("/api/recording/notice").status_code == 405 and c2.get("/ipphone/rec").status_code == 404, "kein Hochladen, kein Telefondienst")

# Ansage nur als Text
r = c2.post("/api/recording/notice/tts", json={"text": "  Dieses Gespräch  wird aufgezeichnet. ", "voice": "de_DE-thorsten-medium", "speed": 1.0})
check(r.get_json() == {"ok": True} and fake.ansagen == [("Dieses Gespräch wird aufgezeichnet.", "de_DE-thorsten-medium", 1.0)],
      f"Ansage mit Stimme und Tempo an den Treiber {fake.ansagen}")
check(c2.get("/api/recording").get_json()["settings"]["notice_tts"]["text"] == "Dieses Gespräch wird aufgezeichnet."
      and c2.get("/api/recording").get_json()["notice"]["exists"], "Ansagetext gemerkt")
check(c2.post("/api/recording/notice/tts", json={"text": " "}).status_code == 400, "Text fehlt")
check(c2.get("/api/recording/notice").status_code == 404, "keine Datei, 404")
(cfg2 / "sounds" / "rec-notice.wav").write_bytes(b"RIFFxxxx")
check(c2.get("/api/recording/notice").data == b"RIFFxxxx", "Ansage abspielen")
n = len(fake.angewandt)
check(c2.delete("/api/recording/notice").get_json()["ok"] and not (cfg2 / "sounds" / "rec-notice.wav").exists()
      and len(fake.angewandt) == n + 1, "Ansage löschen, Wählplan neu")

# Aufnahmen: Liste, Datei, Benutzerseite, Löschen mit den gemeinsamen Helfern
(Rdir / f"{rid}.json").write_text(json.dumps({"start": 1, "duration": 9, "direction": "in", "internal": "21", "external": "+4930270000",
                                              "parties": [], "channels": ["Eins", "Extern"], "transcript": "Hallo"}))
(Rdir / f"{rid}.mp3").write_bytes(b"ID3")
check([x["id"] for x in c2.get("/api/recording?q=hallo").get_json()["recordings"]] == [rid], "Aufnahmeliste, Suche")
check(c2.get(f"/api/recording/files/{rid}").data == b"ID3", "Audiodatei")
check([x["id"] for x in R["list"](["21"])] == [rid] and R["list"](["22"]) == [] and R["may"](rid, ["21"]) and not R["may"](rid, ["22"]),
      "Benutzerseite: nur eigene Nummern")
check(R["audio"](rid) == Rdir / f"{rid}.mp3", "RECORDING audio")
check(c2.delete(f"/api/recording/files/{rid}").get_json()["ok"] and not (Rdir / f"{rid}.json").exists(), "Aufnahme gelöscht")
check(c2.get("/api/recording/files/xyz").status_code == 400, "ungültige Aufnahme")
