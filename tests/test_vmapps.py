"""Ansagemenüs mit CME (vmapps.py): Spracherkennung mit Namen der DNs, Sätze beim Speichern, Status des Dienstes.
Ganze Demo-App (DemoRouter, DemoAMI). Start: tests/run.sh test_vmapps"""
import http.server, io, json, os, sys, tempfile, threading
from pathlib import Path
d = tempfile.mkdtemp()
os.environ.update(TELRISE_DEMO="true", PHONEAPP_DATA_DIR=d + "/push", VM_REC_DIR=d + "/rec", CME_HOST="192.168.20.4",
                  VM_HOST_IP="192.168.10.110", MENUE_SPRACHE_ERSATZ="1", SPRACHE_HOST="127.0.0.1", SPRACHE_PORT="9")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import telrise
import menue
import sprache_dienst


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


app = telrise.create_app(telrise.DemoRouter())
c = app.test_client()
cfg = Path(tempfile.gettempdir()) / "telrise-demo-vm" / "config"
sounds, ext = cfg / "sounds", cfg / "extensions_cme.conf"
TTS = {"text": "Willkommen", "voice": "de_DE-thorsten-medium", "speed": 1.0}
F = "{}, richtig? Sagen Sie Ja oder drücken Sie die 1."

gelesen = []
echt = menue.Sprache.vorlesen
def zaehlen(self, *a):
    gelesen.append(a[0])
    return echt(self, *a)
menue.Sprache.vorlesen = zaehlen


def apps():
    return c.get("/api/vmapps").get_json()


def ivr(iid):
    return next(i for i in apps()["ivrs"] if i["id"] == iid)


def saetze_da(iid):
    return sorted(p.name for p in sounds.glob(f"ivr-{iid}-*.wav"))


def kontext(iid):
    return ext.read_text().split(f"[ivr-{iid}]")[1].split("\n[")[0]


# Menü ohne Spracherkennung: keine Sätze, Wählplan wie bisher
r = c.post("/api/vmapps/ivr", json={"name": "Alt", "number": "8301", "keys": {"1": {"action": "dial", "target": "101"}}})
j = r.get_json()
alt = j["id"]
check(r.status_code == 200 and j["ok"] and j["ansage_fehler"] == "" and not j["ansage_veraltet"] and j["unbekannt"] == [],
      f"Menü ohne Erkennung gespeichert {j.get('error')}")
check(saetze_da(alt) == [] and "Speech" not in ext.read_text() and gelesen == [], "ohne Erkennung keine Sätze, kein Speech")
a = apps()
check(a["tts"]["erkennung"] is None and ivr(alt)["unbekannt"] == [] and not ivr(alt)["ansage_veraltet"],
      "kein Menü mit Spracherkennung: der Dienst wird nicht gefragt")

# Stichwort gleich dem Namen einer DN: abgelehnt
SP = {"name": "Haupt", "number": "8302", "sprache": True, "namen": True,
      "keys": {"1": {"action": "dial", "target": "102", "stichworte": ["Essen"]}, "2": {"action": "hangup", "stichworte": "Tschüss"}}}
r = c.post("/api/vmapps/ivr", json={**SP, "keys": {**SP["keys"], "2": {"action": "hangup", "stichworte": ["Flur"]}}})
check(r.status_code == 400 and "schon der Name von Flur (103)" in r.get_json()["error"], f"Stichwort = Name einer DN {r.get_json()}")

# Menü mit Erkennung: Namen aus den DNs, Sätze beim Speichern
r = c.post("/api/vmapps/ivr", json=SP)
j = r.get_json()
mid = j["id"]
check(r.status_code == 200 and j["ok"] and j["ansage_fehler"] == "" and not j["ansage_veraltet"], f"Menü mit Erkennung gespeichert {j}")
namen = {n["number"]: n["name"] for n in apps()["numbers"]}
check(namen["101"] == "Max" and namen["102"] == "Kueche", f"Namen der DNs {namen}")
soll = menue.satz_texte("ivr", ivr(mid), namen)
check(saetze_da(mid) == sorted(f"{s}.wav" for s in soll) and f"ivr-{mid}-v-1" in soll and f"ivr-{mid}-f-n101" in soll,
      f"Sätze ivr-<id>-<v|f>-<ext>.wav {saetze_da(mid)}")
check("Ich verbinde mit Kueche." in gelesen and F.format("Max") in gelesen and F.format("Tschüss") in gelesen, "Texte der Sätze")
k = kontext(mid)
check("SPEECH_ENGINE(ziele)=" in k and "essen:1" in k and "max:n101" in k and "tschüss:2" in k and "SpeechBackground(beep,5)" in k,
      "Wählplan mit Wortliste (ohne Ansage: Piepton)")
check(f"Playback(/etc/asterisk/telrise/sounds/ivr-{mid}-v-1)" in k and f"Set(IVR_FRAGE=/etc/asterisk/telrise/sounds/ivr-{mid}-f-n101)" in k,
      "Wählplan nennt die Sätze")
check(not {"erzeugt_saetze"} & set(ivr(mid)) and ivr(mid)["keys"]["1"]["stichworte"] == ["Essen"] and ivr(mid)["sprache"],
      "GET: Stichworte und Schalter, ohne interne Felder")

# unverändert speichern: nichts neu; Ansage vorlesen mit anderer Stimme: Ansage und alle Sätze neu
n = len(gelesen)
r = c.put(f"/api/vmapps/ivr/{mid}", json=SP)
check(r.status_code == 200 and len(gelesen) == n and not r.get_json()["ansage_veraltet"], "unverändert: nichts vorgelesen")
r = c.post(f"/api/vmapps/ivr/{mid}/greeting/tts", json={**TTS, "voice": "de_DE-kerstin-low"})
j = r.get_json()
# + 1: mit Ansagetext kommt der Satz „ungültig“ dazu
check(r.status_code == 200 and j["ok"] and j["ansage_fehler"] == "" and len(gelesen) == n + 1 + len(soll) + 1,
      f"Ansage vorlesen: Ansage und Sätze mit der neuen Stimme {len(gelesen) - n}")
check(f"ivr-{mid}-u.wav" in saetze_da(mid) and menue.UNGUELTIG in gelesen
      and f"Playback(/etc/asterisk/telrise/sounds/ivr-{mid}-u)" in kontext(mid) and "Playback(invalid)" not in kontext(mid),
      "mit Ansagetext: eigener Satz „ungültig“ statt der Asterisk-Ansage")
check(f"SpeechBackground(/etc/asterisk/telrise/sounds/ivr-{mid},5)" in kontext(mid), "Wählplan nennt jetzt die Ansage")
# Sprachausgabe scheitert: gespeichert, Fehler, veraltet
def kaputt(self, *a):
    raise menue.MenueFehler("Die Sprachausgabe (piper-tts) ist auf dem Server nicht installiert.")
menue.Sprache.vorlesen = kaputt
r = c.put(f"/api/vmapps/ivr/{mid}", json={**SP, "keys": {**SP["keys"], "2": {"action": "hangup", "stichworte": ["Ende"]}}})
j = r.get_json()
check(r.status_code == 200 and j["ok"] and j["ansage_fehler"].startswith(f"Die Sätze ließen sich nicht erzeugen: ivr-{mid}-f-2 (Die Sprachausgabe (piper")
      and j["ansage_veraltet"] and ivr(mid)["ansage_veraltet"]
      and "ende:2" in kontext(mid), f"Satz nicht erzeugt: Menü gespeichert, Fehler, veraltet {j}")
menue.Sprache.vorlesen = zaehlen
r = c.put(f"/api/vmapps/ivr/{mid}", json=SP)
check(r.status_code == 200 and not r.get_json()["ansage_veraltet"] and f"ivr-{mid}-f-2.wav" in saetze_da(mid), "wieder aktuell")

# Dienst erreichbar: erkennung und unbekannte Wörter
sprache_dienst.kennt = lambda w: w != "tschüss"
pfade = []


class Dienst(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        pfade.append(self.path.split("?")[0])
        code, jj = sprache_dienst.http_antwort(self.path)
        roh = json.dumps(jj).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(roh)))
        self.end_headers()
        self.wfile.write(roh)
    def log_message(self, *a):
        pass
srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Dienst)
threading.Thread(target=srv.serve_forever, daemon=True).start()
os.environ["SPRACHE_PORT"] = str(srv.server_address[1])
a = apps()
check(a["tts"]["erkennung"] is True and ivr(mid)["unbekannt"] == ["tschüss"] and ivr(alt)["unbekannt"] == [],
      "Dienst erreichbar, unbekanntes Wort gemeldet")
check(sorted(pfade) == ["/", "/woerter"], f"Dienst einmal gefragt {pfade}")
a = apps()
check(sorted(pfade) == ["/", "/woerter"] and ivr(mid)["unbekannt"] == ["tschüss"], f"zweiter Abruf aus dem Zwischenspeicher {pfade}")
r = c.put(f"/api/vmapps/ivr/{mid}", json=SP)
check(r.get_json()["unbekannt"] == ["tschüss"], "unbekannte Wörter beim Speichern")
check(r.get_json()["unbekannt_namen"] == [] and ivr(mid)["unbekannt_namen"] == [], "„tschüss“ ist ein Stichwort, kein Name")
srv.shutdown()
srv.server_close()
os.environ["SPRACHE_PORT"] = "9"
menue._CACHE.clear()
check(apps()["tts"]["erkennung"] is False, "Dienst nicht erreichbar: erkennung falsch")

# Hochgeladene Ansage: Stimme der Vorgabe, Sätze neu
n = len(gelesen)
r = c.post(f"/api/vmapps/ivr/{mid}/greeting", data={"file": (io.BytesIO(sounds.joinpath(f"ivr-{mid}.wav").read_bytes()), "a.wav")},
           headers={"X-Telrise-Request": "1"}, content_type="multipart/form-data")
check(r.status_code == 200 and r.get_json()["ok"] and len(gelesen) == n + len(soll) and not ivr(mid)["ansage_veraltet"],
      f"hochgeladen: Sätze mit der Vorgabe-Stimme neu {len(gelesen) - n}")

# Erkennung aus: Sätze gehen
r = c.put(f"/api/vmapps/ivr/{mid}", json={**SP, "sprache": False})
check(r.status_code == 200 and saetze_da(mid) == [] and "Speech" not in ext.read_text(), "aus: keine Sätze, kein Speech")
c.put(f"/api/vmapps/ivr/{mid}", json=SP)
check(len(saetze_da(mid)) == len(soll), "wieder an: Sätze da")

# Änderung während der Sprachausgabe geht nicht verloren, gelöschtes Menü bleibt gelöscht
import db
D = db.open_db(cfg)
def aendern(f):
    def vorlesen(self, *a):
        if not getattr(vorlesen, "fertig", False):
            vorlesen.fertig = True
            apps_ = D.get("telrise-apps", {})
            f(apps_)
            D.put("telrise-apps", apps_)
        return echt(self, *a)
    return vorlesen
def stichwort_ende(apps_):
    next(i for i in apps_["ivrs"] if i["id"] == mid)["keys"]["2"]["stichworte"] = ["Ende"]
menue.Sprache.vorlesen = aendern(stichwort_ende)
r = c.put(f"/api/vmapps/ivr/{mid}", json={**SP, "keys": {**SP["keys"], "2": {"action": "hangup", "stichworte": ["Servus"]}}})
menue.Sprache.vorlesen = zaehlen
j = r.get_json()
check(r.status_code == 200 and ivr(mid)["keys"]["2"]["stichworte"] == ["Ende"] and j["ansage_veraltet"] and ivr(mid)["ansage_veraltet"],
      f"Änderung während der Sprachausgabe bleibt, Satz zum alten Stichwort verworfen {j}")
c.put(f"/api/vmapps/ivr/{mid}", json=SP)
check(not ivr(mid)["ansage_veraltet"], "danach wieder aktuell")
r = c.post("/api/vmapps/ivr", json={**SP, "name": "Weg", "number": "8303", "keys": {"1": {"action": "hangup", "stichworte": ["Weg"]}}})
weg_id = r.get_json()["id"]
def loeschen(apps_):
    apps_["ivrs"] = [i for i in apps_["ivrs"] if i["id"] != weg_id]
    for p in sounds.glob(f"ivr-{weg_id}*.wav"):
        p.unlink()
menue.Sprache.vorlesen = aendern(loeschen)
r = c.put(f"/api/vmapps/ivr/{weg_id}", json={**SP, "name": "Weg", "number": "8303", "keys": {"1": {"action": "hangup", "stichworte": ["Fort"]}}})
menue.Sprache.vorlesen = zaehlen
check(r.status_code == 200 and all(i["id"] != weg_id for i in apps()["ivrs"]) and saetze_da(weg_id) == [],
      f"während der Sprachausgabe gelöscht: bleibt gelöscht, keine Sätze {r.get_json()}")

# Löschen entfernt Ansage und Sätze
r = c.delete(f"/api/vmapps/ivr/{mid}")
check(r.status_code == 200 and r.get_json()["ok"] and saetze_da(mid) == [] and not (sounds / f"ivr-{mid}.wav").exists(),
      "Menü gelöscht samt Ansage und Sätzen")
print("ok")
