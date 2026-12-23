"""Laufende Aufnahmen über AMI (aufnahme.py). Start: tests/run.sh test_aufnahme"""
import json, os, sys, tempfile
from pathlib import Path
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ["MENUE_SPRACHE_ERSATZ"] = "1"
import aufnahme
from aufnahme import Aufnahmen, befehl
from db import open_db
from menue import Sprache
from recording import RecError


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


class Ami:
    def __init__(self):
        self.vars, self.gesendet, self.antwort = {}, [], {"Response": "Success"}

    def getvar(self, ch, name):
        return self.vars.get(ch, {}).get(name, "")

    def action(self, name, **f):
        self.gesendet.append((name, f))
        return dict(self.antwort)


L, G = "PJSIP/leitung-1-0001", "PJSIP/kamailio-0002"
ID = "20261216-101500-a1b2c3"
ID2 = "20261216-101600-d4e5f6"
tmp = Path(tempfile.mkdtemp())
cfg, eingang, rec = tmp / "cfg", tmp / "eingang", tmp / "rec"
for p in (cfg, rec):
    p.mkdir()
db = open_db(cfg)


class T:
    jetzt = 1000.0


def neu(**kw):
    ami = Ami()
    geladen = []
    a = Aufnahmen(ami, db, cfg, Sprache(cfg / "tts"), eingang, rec,
                  leitungen=lambda: [{"id": 1, "name": "Amt"}, {"id": 2, "name": "Zweit"}],
                  namen=lambda: {"22": "Carla"}, laden=lambda: geladen.append(1), uhr=lambda: T.jetzt, **kw)
    a.geladen = geladen
    return a, ami


def beginn(a, rid=ID, modus="always", richtung="in", intern="", extern="+4930123456"):
    a.ereignis({"Event": "UserEvent", "UserEvent": "AufnahmeBeginn", "ID": rid, "Kanal": L, "Richtung": richtung,
                "Leitung": "1", "Intern": intern, "Extern": extern, "Modus": modus})


def eintritt(a, kanal, bruecke="b1", nr=""):
    a.ereignis({"Event": "BridgeEnter", "Channel": kanal, "BridgeUniqueid": bruecke, "CallerIDNum": nr})


def auflegen(a, kanal=L):
    a.ereignis({"Event": "Hangup", "Channel": kanal})


# --- Befehl
check(befehl(ID, "in", "1", "22", "+49 30 123;rm") == "/usr/local/bin/aufnahme-fertig '20261216-101500-a1b2c3' 'in' '1' '22' '+4930123'",
      "befehl: konkrete, gefilterte Werte")
check(befehl("x';y", "quatsch", "", "", "") == "/usr/local/bin/aufnahme-fertig '' '' '' '' ''", "befehl: Unzulässiges fällt weg, leere Argumente bleiben")
check("${AUFNAHME_ID}" in aufnahme.BEFEHL and "${AUFNAHME_EXTERN}" in aufnahme.BEFEHL, "BEFEHL ist die Vorlage für den Wählplan")

# --- always: Beginn, Bridge, intern, Hangup
a, ami = neu()
beginn(a)
act = a.active()
check(len(act) == 1 and act[0]["id"] == ID and act[0]["recording"] is True and act[0]["mode"] == "always", f"Beginn always: eine Aufnahme, läuft {act}")
check(act[0]["numbers"] == ["+4930123456"], "Rufnummern: nur die bekannte")
ami.vars[G] = {"ANLAGE_NR": "22"}
T.jetzt = 1005.0
eintritt(a, L)
eintritt(a, G, nr="99")
check(a.active()[0]["numbers"] == ["22", "+4930123456"], f"BridgeEnter: intern 22 aus ANLAGE_NR {a.active()}")
check(a.active()[0]["events"] == [[0.0, True]], "Nullpunkt verschoben, Zustand läuft")
a2, ami2 = neu()
beginn(a2)
eintritt(a2, G, nr="23")
eintritt(a2, L)
check(a2.active()[0]["numbers"] == ["23", "+4930123456"], "BridgeEnter: ohne ANLAGE_NR die CallerID, Reihenfolge egal")
a2.ereignis({"Event": "Hangup", "Channel": L})

T.jetzt = 1010.0
a.set(ID, False)
check(ami.gesendet[-1] == ("MixMonitorMute", {"Channel": L, "Direction": "both", "State": "1"}), f"set(off): MixMonitorMute State 1 {ami.gesendet[-1]}")
check(a.active()[0]["recording"] is False and a.active()[0]["events"] == [[0.0, True], [5.0, False]], f"events {a.active()[0]['events']}")
T.jetzt = 1020.0
a.set(ID, True)
check(ami.gesendet[-1][1]["State"] == "0" and a.active()[0]["events"][-1] == [15.0, True], "set(on) im Modus always: State 0")
n = len(ami.gesendet)
a.set(ID, True)
check(len(ami.gesendet) == n, "unverändert: keine Aktion")
T.jetzt = 1030.0
a.set(ID, False)
auflegen(a)
f = eingang / f"{ID}.info.json"
info = json.loads(f.read_text())
check(info["internal"] == "22" and info["external"] == "+4930123456" and info["direction"] == "in", f"info.json: internal 22 {info}")
check(info["events"] == [[0.0, True], [5.0, False], [15.0, True], [25.0, False]] and info["start"] == 1005.0, "info.json: events, start = Nullpunkt")
check(info["parties"] == [{"number": "22", "name": "Carla"}, {"number": "+4930123456", "name": ""}] and info["channels"] == ["Carla", "+4930123456"], "parties, channels")
check(a.active() == [], "Hangup: nichts mehr aktiv")
check(not list(eingang.glob(".*")), "keine Reste (tmp-Datei)")

# --- fremde Hangups und Ereignisse stören nicht
auflegen(a, "PJSIP/kamailio-0099")
a.ereignis({"Event": "UserEvent", "UserEvent": "AufnahmeBeginn", "ID": "../x", "Kanal": L})
a.ereignis({"Event": "UserEvent", "UserEvent": "Anderes", "ID": ID2, "Kanal": L})
check(a.active() == [], "ungültige ID und fremde UserEvents werden übergangen")

# --- demand
a, ami = neu()
beginn(a, ID2, "demand", "out", "21", "06151123456")
act = a.active()[0]
check(act["recording"] is False and act["mode"] == "demand" and act["numbers"] == ["21", "06151123456"], f"Beginn demand: aus {act}")
eintritt(a, L)
T.jetzt = 2000.0
a.set(ID2, True)
n, f = ami.gesendet[-1]
check(n == "MixMonitor" and f["Channel"] == L and f["File"] == "" and f["Options"] ==
      f"br(/var/spool/asterisk/aufnahme/{ID2}-r.sln16)t(/var/spool/asterisk/aufnahme/{ID2}-t.sln16)", f"set(on) demand: MixMonitor {f}")
check(f["Command"] == "/usr/local/bin/aufnahme-fertig '20261216-101600-d4e5f6' 'out' '1' '21' '06151123456'", "Command wie im Wählplan")
check(a.active()[0]["recording"] is True and a.active()[0]["events"] == [[0.0, True]], "demand: läuft, Nullpunkt jetzt")
T.jetzt = 2004.0
a.set(ID2, False)
check(ami.gesendet[-1][0] == "MixMonitorMute" and ami.gesendet[-1][1]["State"] == "1", "danach Mute")
T.jetzt = 2006.0
a.set(ID2, True)
check(ami.gesendet[-1][0] == "MixMonitorMute" and ami.gesendet[-1][1]["State"] == "0", "wieder an: Mute State 0, kein zweites MixMonitor")
auflegen(a)
info = json.loads((eingang / f"{ID2}.info.json").read_text())
check(info["events"] == [[0.0, True], [4.0, False], [6.0, True]] and info["start"] == 2000.0 and info["direction"] == "out", f"demand: info.json {info}")

# --- demand ohne Einschalten: nichts im Eingang
ID3 = "20261216-102000-0a0b0c"
a, ami = neu()
beginn(a, ID3, "demand")
eintritt(a, L)
auflegen(a)
check(not (eingang / f"{ID3}.info.json").exists() and a.active() == [] and not ami.gesendet, "demand ohne Einschalten: keine Datei, keine AMI-Aktion")

# --- demand: Einschalten vor dem Verbinden, Datei beginnt beim Verbinden
ID4 = "20261216-102100-0d0e0f"
a, ami = neu()
beginn(a, ID4, "demand", "out", "21", "0615")
T.jetzt = 3000.0
a.set(ID4, True)
check(a.active()[0]["events"] == [], "vor dem Verbinden noch kein Nullpunkt")
T.jetzt = 3008.0
eintritt(a, L)
check(a.active()[0]["events"] == [[0.0, True]], "Verbinden setzt den Nullpunkt")
auflegen(a)
check(json.loads((eingang / f"{ID4}.info.json").read_text())["start"] == 3008.0, "start = Verbinden")

# --- Fehler
a, ami = neu()
try:
    a.set(ID, True)
    check(False, "unbekannte ID")
except RecError as e:
    check(str(e) == "Das Gespräch ist schon beendet.", f"unbekannte ID: {e}")
beginn(a)
ami.antwort = {}
try:
    a.set(ID, False)
    check(False, "AMI ohne Antwort")
except RecError as e:
    check("Asterisk" in str(e) and a.active()[0]["recording"] is True, f"AMI ohne Antwort: Zustand bleibt ({e})")
a.verbunden_neu()
check(a.active() == [], "neue Verbindung zu Asterisk: Buchführung leer")
b = Aufnahmen(None, db, cfg, Sprache(cfg / "tts"), eingang, rec, leitungen=lambda: [])
b.ereignis({"Event": "UserEvent", "UserEvent": "AufnahmeBeginn", "ID": ID, "Kanal": L, "Modus": "demand"})
try:
    b.set(ID, True)
    check(False, "ohne AMI")
except RecError as e:
    check("Verbindung" in str(e), f"ohne AMI: {e}")

# --- leitungen, status, notice, apply
a, ami = neu()
check(a.leitungen() == [{"id": 1, "name": "Amt", "aktiv": False}, {"id": 2, "name": "Zweit", "aktiv": False}], "leitungen: keine gewählt")
db.put("telrise-recording", {"leitungen": [2]})
check([l["aktiv"] for l in a.leitungen()] == [False, True], "leitungen: aktiv = gewählt")
check(a.status() == {"online": False, "active": []}, f"status ohne Recorder {a.status()}")
import time
(rec / ".status.json").write_text(json.dumps({"time": time.time(), "eingang": True, "active": [{"id": "x"}]}))
beginn(a)
st = a.status()
check(st["online"] is True and st["eingang"] is True and [x["id"] for x in st["active"]] == [ID], "status: Recorder online, Gespräche von hier")
(rec / ".status.json").write_text(json.dumps({"time": time.time() - 200}))
check(a.status()["online"] is False, "status: Lebenszeichen zu alt")
check(a.notice_exists() is False, "keine Ansage")
a.notice("Dieses Gespräch wird aufgezeichnet.")
wav = cfg / "sounds" / "rec-notice.wav"
check(a.notice_exists() and wav.read_bytes()[:4] == b"RIFF" and not list((cfg / "sounds").glob(".*")), "notice: sounds/rec-notice.wav")
try:
    a.notice("   ")
    check(False, "leerer Text")
except Exception as e:
    check("Text" in str(e), f"leerer Text: {e}")
a.apply({})
check(a.geladen == [1], "apply lädt den Wählplan")
# --- Konferenzraum über eine aufgezeichnete Leitung (Befund 1): Die Datei endet vor dem Raum, danach nichts mehr
ID5 = "20261216-103000-111111"
a, ami = neu()
T.jetzt = 4000.0
beginn(a, ID5, "always", "in", "", "+4930999")
eintritt(a, L)
eintritt(a, G, nr="22")
T.jetzt = 4005.0
a.ereignis({"Event": "BridgeLeave", "Channel": L, "BridgeUniqueid": "b1"})
a.ereignis({"Event": "UserEvent", "UserEvent": "AufnahmeRaum", "Kanal": L})
f5 = eingang / f"{ID5}.info.json"
check(f5.exists(), "Raum: info.json sofort (Asterisk beendet die Datei mit StopMixMonitor)")
info = json.loads(f5.read_text())
check(info["events"] == [[0.0, True]] and info["start"] == 4000.0 and info["internal"] == "22", f"Raum: info.json bis zum Raum {info}")
check(a.active()[0]["recording"] is False, "Raum: Gespräch läuft weiter, ohne Aufnahme")
n = len(ami.gesendet)
for an in (True, False):
    try:
        a.set(ID5, an)
        check(False, "Ein/Aus im Raum")
    except RecError as e:
        check("Konferenzraum" in str(e) and len(ami.gesendet) == n, f"Ein/Aus im Raum abgelehnt, keine AMI-Aktion: {e}")
f5.unlink()
ami.vars["PJSIP/kamailio-0005"] = {"ANLAGE_NR": "23"}
eintritt(a, L, "konf")
eintritt(a, "PJSIP/kamailio-0005", "konf", nr="23")
auflegen(a)
check(not f5.exists() and a.active() == [], "Raum: nach dem Auflegen keine zweite info.json")

# Raum ohne vorheriges Gespräch (Rufnummer → Raum): keine Datei, auch nicht nach dem Auflegen
ID6 = "20261216-103100-222222"
a, ami = neu()
beginn(a, ID6)
a.ereignis({"Event": "UserEvent", "UserEvent": "AufnahmeRaum", "Kanal": L})
eintritt(a, L, "konf")
auflegen(a)
check(not (eingang / f"{ID6}.info.json").exists(), "Raum direkt: keine info.json")

# demand: später einschalten geht im Raum nicht
ID7 = "20261216-103200-333333"
a, ami = neu()
beginn(a, ID7, "demand")
a.ereignis({"Event": "UserEvent", "UserEvent": "AufnahmeRaum", "Kanal": L})
eintritt(a, L, "konf")
try:
    a.set(ID7, True)
    check(False, "demand im Raum")
except RecError as e:
    check("Konferenzraum" in str(e) and not ami.gesendet, f"demand: Einschalten im Raum abgelehnt {e}")
auflegen(a)
check(not (eingang / f"{ID7}.info.json").exists(), "demand im Raum: keine info.json")

# ohne Wählplan in den Raum (ConfbridgeJoin, z. B. Übergabe mit Rückfrage): telrise beendet die Aufnahme selbst
ID8 = "20261216-103300-444444"
a, ami = neu()
T.jetzt = 5000.0
beginn(a, ID8)
eintritt(a, L)
eintritt(a, G, nr="22")
T.jetzt = 5004.0
a.ereignis({"Event": "ConfbridgeJoin", "Channel": L, "Conference": "telrise-4"})
check(ami.gesendet[-1] == ("StopMixMonitor", {"Channel": L}), f"ConfbridgeJoin: StopMixMonitor über AMI {ami.gesendet}")
check((eingang / f"{ID8}.info.json").exists() and a.active()[0]["recording"] is False, "ConfbridgeJoin: info.json, Aufnahme aus")
n = len(ami.gesendet)
a.ereignis({"Event": "ConfbridgeJoin", "Channel": L, "Conference": "telrise-4"})
check(len(ami.gesendet) == n, "zweites ConfbridgeJoin: nichts mehr")
a.ereignis({"Event": "ConfbridgeJoin", "Channel": "PJSIP/kamailio-0099", "Conference": "telrise-4"})
check(len(ami.gesendet) == n, "fremder Kanal im Raum: nichts")
auflegen(a)

# --- info.json nur, wenn es eine Datei gibt (Befund 7)
ID9 = "20261216-103400-555555"
a, ami = neu()
beginn(a, ID9)                                   # always, aber nie verbunden (verpasst, Voicemail)
auflegen(a)
check(not (eingang / f"{ID9}.info.json").exists(), "nie verbunden: keine info.json")
ID10 = "20261216-103500-666666"


def kaputt():
    raise RuntimeError("Datenbank weg")


a, ami = neu()
a.namen = kaputt
beginn(a, ID10, "always", "out", "", "")
eintritt(a, L)
auflegen(a)
info = json.loads((eingang / f"{ID10}.info.json").read_text())
check("internal" not in info and "external" not in info, f"leere Nummern stehen nicht in info.json (der Recorder nimmt .fertig) {info}")
check(info["parties"] == [] and info["channels"] == ["Intern", "Extern"], f"Namen nicht lesbar: trotzdem info.json {info}")

# --- Ansage mit Stimme und Tempo (Befund 5)
a, ami = neu()
try:
    a.notice("Hallo", "gibt-es-nicht", 1.0)
    check(False, "unbekannte Stimme")
except Exception as e:
    check("Stimme" in str(e), f"Stimme geht an die Sprachausgabe: {e}")
try:
    a.notice("Hallo", "de_DE-thorsten-medium", 3)
    check(False, "Tempo")
except Exception as e:
    check("Tempo" in str(e), f"Tempo geht an die Sprachausgabe: {e}")
a.notice("Hallo", "de_DE-thorsten-medium", 1.2)
check(a.notice_exists(), "Ansage mit Stimme und Tempo")
print("alle Tests ok")
