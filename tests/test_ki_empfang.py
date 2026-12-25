"""KI-Empfang, Ablauf je Anruf und Werkzeuge (ki_empfang.py) mit Fake-ARI, Fake-Brücke, fester Uhr und Präsenz-Attrappe.
Start: tests/run.sh test_ki_empfang"""
import contextlib, io, os, sys, tempfile, threading, time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ["TZ"] = "Europe/Berlin"

from ki_empfang import KiEmpfang

B = ZoneInfo("Europe/Berlin")
TAG = datetime(2026, 12, 16, 11, 0, tzinfo=B)       # Mittwoch, Tag
NACHT = datetime(2026, 12, 16, 23, 30, tzinfo=B)

E = {"an": True, "modell": "openai", "modell_id": "", "stimme": "alloy",
     "personen": [{"name": "Thomas", "anschluss": "21", "entitaet": "person.thomas", "ankuendigen": True},
                  {"name": "Petra", "anschluss": "22", "entitaet": "person.petra", "ankuendigen": False}],
     "liste": [{"nummer": "+491701234567", "name": "Mutti", "person": "Thomas", "ziel": "handy", "nachts": False},
               {"nummer": "+491709999999", "name": "Nachbar", "person": "Petra", "ziel": "zu_hause", "nachts": True}],
     "nacht": {"an": True, "werktag": ["22:00", "07:00"], "wochenende": ["23:00", "08:00"]},
     "anweisung": "Sei freundlich.", "begruessung": "Hallo bei Musters.", "rueckfall_person": "Thomas",
     "gleichzeitig": 2}
SCHLUESSEL = "sk-geheim-123"


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


def warte(bed, s=2.0):
    ende = time.monotonic() + s
    while time.monotonic() < ende:
        if bed():
            return True
        time.sleep(0.01)
    return bed()


class FakeAri:
    def __init__(self):
        self.aufrufe, self.n, self.vars = [], 0, {}
        self.bei_play, self.fehler = None, set()     # Haken nach play; Aufrufe ("continue:weiter", "bridge_add"), die scheitern

    def _neu(self, art):
        self.n += 1
        return f"{art}{self.n}"

    def answer(self, k): self.aufrufe.append(("answer", k))
    def hangup(self, k): self.aufrufe.append(("hangup", k))

    def continue_(self, k, kontext, marke, variablen=None):
        if f"continue:{marke}" in self.fehler:
            raise OSError("ARI weg")
        self.aufrufe.append(("continue", k, kontext, marke, dict(variablen or {})))

    def bridge(self):
        b = self._neu("br")
        self.aufrufe.append(("bridge", b))
        return b

    def bridge_add(self, b, k):
        if "bridge_add" in self.fehler:
            raise OSError("ARI weg")
        self.aufrufe.append(("bridge_add", b, k))
    def bridge_loeschen(self, b): self.aufrufe.append(("bridge_loeschen", b))

    def external_media(self, hp):
        em = self._neu("em")
        self.aufrufe.append(("external_media", em, hp))
        return {"id": em, "name": f"UnicastRTP/{em}", "channelvars": {"UNICASTRTP_LOCAL_ADDRESS": "172.30.80.10",
                                                                      "UNICASTRTP_LOCAL_PORT": str(40200 + self.n)}}

    def abonnieren(self, k): self.aufrufe.append(("abonnieren", k))

    def play(self, k, medium, pid=None):
        p = pid or self._neu("pb")
        self.aufrufe.append(("play", k, medium, p))
        if self.bei_play:
            self.bei_play(p)
        return p

    def lesen(self, k, name):
        return self.vars.get((k, name), "")

    def arten(self, *arten):
        return [a for a in self.aufrufe if a[0] in arten]

    def letztes(self, art):
        return next((a for a in reversed(self.aufrufe) if a[0] == art), None)


class FakeBruecke:
    def __init__(self, bereit=True):
        self.bereit = threading.Event()
        if bereit:
            self.bereit.set()
        self.gesendet, self.ton, self.gestoppt, self.start = [], [], False, None
        self.werkzeug = self.beendet = None
        self.adresse = "172.30.80.11:41000"

    def starten(self, parameter, konfig): self.start = (parameter, konfig)
    def ton_an(self, hp): self.ton.append(("an", hp))
    def ton_aus(self): self.ton.append(("aus",))
    def senden(self, d): self.gesendet.append(d)
    def stoppen(self): self.gestoppt = True


class Praesenz:
    def __init__(self, z=None):
        self.z = z or {}

    def zustand(self, nr):
        return self.z.get(nr, "frei"), None


class Einst:
    def __init__(self, e=None):
        self.e = e or E

    def einstellung(self): return self.e
    def schluessel(self, m): return SCHLUESSEL if m == "openai" else None


def bauen(e=None, uhr=TAG, praesenz=None, ha=None, bruecken=None, **kw):
    ari, made = FakeAri(), []
    sounds = Path(tempfile.mkdtemp())

    def bruecke():
        b = (bruecken.pop(0) if bruecken else FakeBruecke())
        made.append(b)
        return b

    texte = []

    def ansage(name, text):
        texte.append(text)
        (sounds / f"{name}.wav").write_bytes(b"RIFF")
        return f"/etc/asterisk/telrise/sounds/{name}"

    k = KiEmpfang(ari, Einst(e), praesenz or Praesenz(), {"21": "21", "22": "22"}.get, bruecke, lambda: uhr,
                  name=lambda nr: "Frau Müller" if nr == "+4930271111" else "", ha=ha or (lambda ent: True),
                  ansage=ansage, sounds=sounds, bereit_s=kw.pop("bereit_s", 0.2), **kw)
    k.texte, k.made, k.sounds_dir = texte, made, sounds
    for nr in ("21", "22"):                      # Ansagen ki-verbinde-<nr> wie nach dem Speichern
        (sounds / f"ki-verbinde-{nr}.wav").write_bytes(b"RIFF")
    return k, ari


def anruf(k, kanal="k1", von="+4930271111", args=None):
    k.ereignis({"type": "StasisStart", "args": args or [], "channel": {
        "id": kanal, "name": f"PJSIP/leitung-1-{kanal}", "caller": {"number": von, "name": ""}}})


def zurueck(k, kanal, status):
    k.ereignis({"type": "StasisStart", "args": ["zurueck", status], "channel": {
        "id": kanal, "name": f"PJSIP/leitung-1-{kanal}", "caller": {"number": "x", "name": ""}}})


def weg(k, kanal):
    k.ereignis({"type": "ChannelDestroyed", "channel": {"id": kanal, "name": f"PJSIP/x-{kanal}"}})


def wz(k, name, kanal="k1", **args):
    s = k.sitzung(kanal)
    return k.werkzeug(s, {"event": "telrise.werkzeug", "id": "w-" + name, "name": name, "args": args})


def test_liste_ohne_agent():
    k, ari = bauen()
    anruf(k, von="+491701234567")
    check(k.made == [], "kein Agent")
    check(ari.arten("answer") == [("answer", "k1")], "angenommen")
    pb = ari.letztes("play")
    check(pb and pb[2] == "sound:/etc/asterisk/telrise/sounds/ki-verbinde-21", f"Ansage verbinde {pb}")
    check(ari.arten("continue") == [], "erst nach der Ansage weiter")
    k.ereignis({"type": "PlaybackFinished", "playback": {"id": pb[3], "state": "done"}})
    c = ari.letztes("continue")
    check(c[2:4] == ("ki-empfang", "weiter"), f"weiter {c}")
    v = c[4]
    check(v["KI_NR"] == "21" and v["KI_NUR"] == "apps" and v["KI_OPT"] == "m" and v["POSTFACH"] == "21", f"Variablen {v}")
    check(k.aktiv() == 0, "zählt nicht als Sitzung")
    # Nachbar: zu Hause, auch nachts
    k2, ari2 = bauen(uhr=NACHT)
    anruf(k2, von="0170 9999999")
    k2.ereignis({"type": "PlaybackFinished", "playback": {"id": ari2.letztes("play")[3]}})
    v = ari2.letztes("continue")[4]
    check(v["KI_NR"] == "22" and v["KI_NUR"] == "telefone" and v["KI_OPT"] == "", f"zu Hause nachts {v}")
    # Liste, aber nicht erreicht: zurück ohne Sitzung → Postfach
    zurueck(k2, "k1", "NOANSWER")
    check(ari2.letztes("continue")[3] == "postfach", "nicht erreicht → Postfach")


def test_nacht_modus():
    k, ari = bauen(uhr=NACHT)
    anruf(k, von="+491701234567")      # Mutti gilt nachts nicht
    check(len(k.made) == 1, "Agent gestartet")
    par, konf = k.made[0].start
    check(par["modus"] == "nacht" and par["from"] == "+491701234567", f"Parameter {par}")
    check(par["personen"] == "Thomas,Petra", "Namen der Personen")
    k3, _ = bauen()
    anruf(k3)
    par, konf = k3.made[0].start
    check(par["modus"] == "normal" and par["fromName"] == "Frau Müller", f"normal {par}")
    check(konf == {"modell": "openai", "modell_id": "", "stimme": "alloy", "schluessel": SCHLUESSEL,
                   "anweisung": "Sei freundlich.", "begruessung": "Hallo bei Musters."}, f"Konfig {konf}")
    check(k3.aktiv() == 1, "eine Sitzung")
    b = k3.made[0]
    em = ari_em = None
    for a in k3.ari.aufrufe:
        if a[0] == "external_media":
            em = a
    check(em and em[2] == b.adresse, "External Media zur Brücke")
    check(b.ton == [("an", "172.30.80.10:40202")], f"Ton an {b.ton}")
    check(("abonnieren", "k1") in k3.ari.aufrufe, "Kanal abonniert (Auflegen sehen)")
    adds = k3.ari.arten("bridge_add")
    check({a[2] for a in adds} == {"k1", em[1]}, "Anrufer und External Media in der Bridge")


def test_nacht_nur_nachricht():
    k, ari = bauen(uhr=NACHT)
    anruf(k)
    for n in ("verfuegbar", "zu_hause", "handy"):
        r = wz(k, n, person="Thomas", ansage="Frau Müller")
        check(r["ok"] is False and r["grund"] == "nacht", f"{n} nachts abgelehnt")
    check(ari.arten("continue") == [], "nichts gewählt")
    r = wz(k, "nachricht", person="thomas")
    check(r["ok"] is True, "Nachricht nachts erlaubt")
    c = ari.letztes("continue")
    check(c[3] == "postfach" and c[4]["POSTFACH"] == "21", f"Postfach {c}")
    check(k.made[0].gestoppt and k.aktiv() == 0, "Sitzung zu")


def test_voll_rueckfall():
    k, ari = bauen()
    anruf(k, "k1")
    anruf(k, "k2")
    anruf(k, "k3")
    check(k.aktiv() == 2 and len(k.made) == 2, "nur 2 Agenten")
    c = ari.letztes("continue")
    check(c[1] == "k3" and c[3] == "rueckfall", f"3. Anruf Rückfall {c}")
    k2, ari2 = bauen(e={**E, "an": False})
    anruf(k2)
    check(ari2.letztes("continue")[3] == "rueckfall" and k2.made == [], "ausgeschaltet → Rückfall")


def test_agent_nicht_bereit_3s():
    k, ari = bauen(bruecken=[FakeBruecke(bereit=False)])
    t0 = time.monotonic()
    anruf(k)
    check(time.monotonic() - t0 >= 0.15, "wartet auf bereit")
    check(ari.letztes("continue")[3] == "rueckfall", "nicht bereit → Rückfall")
    check(k.made[0].gestoppt and k.aktiv() == 0, "Brücke gestoppt")
    check(ari.arten("answer") == [], "nicht angenommen (der Wählplan nimmt im Rückfall an)")


def test_zu_hause_nur_wenn_verfuegbar():
    pr = Praesenz({"21": "termin"})
    k, ari = bauen(praesenz=pr)
    anruf(k)
    r = wz(k, "verfuegbar", person="Thomas")
    check(r == {"event": "telrise.ergebnis", "id": "w-verfuegbar", "ok": True, "verfuegbar": False}, f"Termin {r}")
    r = wz(k, "zu_hause", person="Thomas")
    check(r["ok"] is False and r["grund"] == "nicht_verfuegbar", "zu_hause abgelehnt")
    check(ari.arten("continue") == [], "kein continue")
    r = wz(k, "verfuegbar", person="Petra")
    check(r["verfuegbar"] is True, "Petra frei")
    pr.z["22"] = "spricht"              # inzwischen besetzt
    r = wz(k, "zu_hause", person="Petra")
    check(r["ok"] is False and r["grund"] == "nicht_verfuegbar", "erneut geprüft")
    pr.z["22"] = "unbekannt"
    r = wz(k, "zu_hause", person="Petra")
    check(r is None, "Ergebnis erst bei Rückkehr")
    c = ari.letztes("continue")
    check(c[3] == "weiter" and c[4]["KI_NR"] == "22" and c[4]["KI_NUR"] == "telefone", f"Tischtelefone {c}")
    check(k.made[0].ton[-1] == ("aus",), "Ton aus während des Klingelns")
    check(("hangup", "em2") in ari.aufrufe, "External Media weg")


def test_handy_erst_nach_nein():
    k, ari = bauen(ha=lambda ent: ent != "person.thomas")
    anruf(k)
    r = wz(k, "handy", person="Thomas", ansage="Frau Müller")
    check(r["ok"] is False and r["grund"] == "erst_verfuegbar", "handy ohne vorheriges nein abgelehnt")
    r = wz(k, "verfuegbar", person="Thomas")
    check(r["verfuegbar"] is False, "nicht zu Hause")
    r = wz(k, "handy", person="Thomas", ansage="Frau Müller")
    check(r is None and ari.letztes("continue")[3] == "weiter", "jetzt Handy")


def test_handy_ankuendigung_variablen():
    k, ari = bauen(ha=lambda ent: False)
    anruf(k)
    wz(k, "verfuegbar", person="Thomas")
    wz(k, "handy", person="Thomas", ansage="Frau Müller wegen der Rechnung\x07" + "x" * 300)
    v = ari.letztes("continue")[4]
    check(v["KI_NUR"] == "apps" and v["KI_OPT"] == "mU(ki-ansage^s^1)", f"Ankündigung {v}")
    check(v["_KI_ANSAGE"] == "/etc/asterisk/telrise/sounds/ki-k1", f"Ansage-Datei {v['_KI_ANSAGE']}")
    t = k.texte[-1]
    check(t.startswith("Anruf von Frau Müller wegen der Rechnung") and t.endswith("Annehmen mit der Taste 1."), f"Text {t[:60]}")
    check("\x07" not in t and len(t) < 260, "Ansage gekürzt, ohne Steuerzeichen")
    check((k.sounds_dir / "ki-k1.wav").exists(), "WAV liegt")
    wz(k, "verfuegbar", person="Petra")
    k2, ari2 = bauen(ha=lambda ent: False)
    anruf(k2)
    wz(k2, "verfuegbar", person="Petra")
    wz(k2, "handy", person="Petra", ansage="egal")
    v = ari2.letztes("continue")[4]
    check(v["KI_OPT"] == "m" and v["_KI_ANSAGE"] == "", f"ohne Ankündigung {v}")


def test_zurueck_nicht_angenommen():
    k, ari = bauen(ha=lambda ent: ent == "person.petra")
    anruf(k)
    b = k.made[0]
    wz(k, "verfuegbar", person="Thomas")
    wz(k, "handy", person="Thomas", ansage="Frau Müller")
    zurueck(k, "k1", "BUSY")
    e = b.gesendet[-1]
    check(e == {"event": "telrise.ergebnis", "id": "w-handy", "ok": False, "grund": "abgelehnt"}, f"abgelehnt {e}")
    check(b.ton[-1] == ("an", "172.30.80.10:40203"), f"neue External Media {b.ton}")
    check(ari.letztes("bridge_add")[2] == "em3", "neue External Media in der Bridge")
    # Der Anrufer verließ die Bridge mit continue: zurück in Stasis muss er wieder hinein (Testanlage KE5)
    adds = [a for a in ari.aufrufe if a[0] == "bridge_add"]
    check(adds[-2][2] == "k1" and adds[-2][1] == adds[-1][1], f"Anrufer wieder in der Bridge {adds}")
    wz(k, "verfuegbar", person="Petra")
    pr_frei = wz(k, "zu_hause", person="Petra")
    check(pr_frei is None, "Petra zu Hause versucht")
    zurueck(k, "k1", "NOANSWER")
    check(b.gesendet[-1]["grund"] == "nicht_angenommen", "nicht angenommen")
    r = wz(k, "handy", person="Petra", ansage="x")
    check(r is None, "nach gescheitertem zu_hause ist handy erlaubt")
    zurueck(k, "k1", "CHANUNAVAIL")
    check(b.gesendet[-1]["grund"] == "nicht_angenommen", "CHANUNAVAIL = nicht angenommen")


def test_beschaeftigt_und_unbekannt():
    k, ari = bauen(ha=lambda ent: False)
    anruf(k)
    wz(k, "verfuegbar", person="Thomas")
    wz(k, "handy", person="Thomas", ansage="x")
    r = wz(k, "nachricht", person="Thomas")
    check(r["ok"] is False and r["grund"] == "beschaeftigt", "während handy: beschäftigt")
    r = wz(k, "loeschen", person="Thomas")
    check(r["grund"] == "unbekannt", "unbekanntes Werkzeug")


def test_person_unscharf():
    k, ari = bauen()
    anruf(k)
    check(wz(k, "verfuegbar", person=" thomas ")["ok"] is True, "Groß/Klein und Leerzeichen egal")
    for n in ("Herr Muster", "Petra W.", "Klaus", "", None):
        r = wz(k, "verfuegbar", person=n)
        check(r["ok"] is False and r["grund"] == "unbekannte_person", f"{n!r} unbekannt")
    r = wz(k, "nachricht", person="Max Muster")
    check(r["grund"] == "unbekannte_person", "nachricht nur für bekannte Personen")
    check(ari.arten("continue") == [], "nichts gewählt")


def test_ha_weg_gilt_zu_hause():
    k, ari = bauen(ha=lambda ent: None)
    anruf(k)
    check(wz(k, "verfuegbar", person="Thomas")["verfuegbar"] is True, "HA nicht erreichbar = zu Hause")
    k2, _ = bauen(ha=lambda ent: 1 / 0)
    anruf(k2)
    check(wz(k2, "verfuegbar", person="Thomas")["verfuegbar"] is True, "Fehler in HA = zu Hause")


def test_hoechstdauer():
    k, ari = bauen(hoechstdauer=0.2)
    anruf(k)
    wz(k, "verfuegbar", person="Petra")
    check(warte(lambda: ari.letztes("continue")), "Zeitgeber greift")
    c = ari.letztes("continue")
    check(c[3] == "postfach" and c[4]["POSTFACH"] == "22", f"Postfach der zuletzt genannten Person {c}")
    check(k.aktiv() == 0 and k.made[0].gestoppt, "Sitzung zu")
    k2, ari2 = bauen(hoechstdauer=0.2)
    anruf(k2)
    check(warte(lambda: ari2.letztes("continue")), "Zeitgeber ohne Person")
    check(ari2.letztes("continue")[3] == "rueckfall", "ohne Person Rückfall")
    # während des Klingelns läuft die Zeit ab: erst bei Rückkehr
    k3, ari3 = bauen(hoechstdauer=0.2)
    anruf(k3)
    wz(k3, "verfuegbar", person="Petra")
    wz(k3, "zu_hause", person="Petra")
    time.sleep(0.4)
    check(ari3.letztes("continue")[3] == "weiter", "Klingeln nicht unterbrochen")
    zurueck(k3, "k1", "NOANSWER")
    check(ari3.letztes("continue")[3] == "postfach", "nach Rückkehr Postfach")
    # Agent bricht ab
    k4, ari4 = bauen()
    anruf(k4)
    wz(k4, "verfuegbar", person="Thomas")
    k4.made[0].beendet("agent")
    check(ari4.letztes("continue")[3] == "postfach" and k4.aktiv() == 0, "Agent weg → Postfach")


def test_auflegen_raeumt_auf():
    k, ari = bauen(ha=lambda ent: False)
    anruf(k)
    b = k.made[0]
    wz(k, "verfuegbar", person="Thomas")
    wz(k, "handy", person="Thomas", ansage="Frau Müller")
    check((k.sounds_dir / "ki-k1.wav").exists() and k.aktiv() == 1, "Handy klingelt")
    k.ereignis({"type": "StasisEnd", "channel": {"id": "k1"}})       # continue: kein Auflegen
    check(k.aktiv() == 1, "StasisEnd nach continue räumt nicht auf")
    weg(k, "k1")
    check(k.aktiv() == 0, "Zähler frei")
    check(b.gestoppt, "Brücke gestoppt")
    check(not (k.sounds_dir / "ki-k1.wav").exists(), "WAV weg")
    check(ari.letztes("bridge_loeschen") == ("bridge_loeschen", "br1"), "Bridge gelöscht")
    check(("hangup", "em2") in ari.aufrufe, "External Media weg")
    check(("hangup", "k1") not in ari.aufrufe, "Anrufer nicht aufgelegt (ist schon weg)")
    # Auflegen während der Assistent spricht
    k2, ari2 = bauen()
    anruf(k2)
    k2.ereignis({"type": "StasisEnd", "channel": {"id": "k1"}})
    check(k2.aktiv() == 0 and k2.made[0].gestoppt, "StasisEnd ohne continue = aufgelegt")
    emh = [a for a in ari2.aufrufe if a[0] == "hangup"]
    check(emh == [("hangup", "em2")], f"External Media aufgelegt {emh}")
    # External Media betritt selbst Stasis: kein neuer Anruf
    k2.ereignis({"type": "StasisStart", "args": [], "channel": {"id": "em9", "name": "UnicastRTP/127.0.0.1:41000-x",
                                                                 "caller": {"number": ""}}})
    check(k2.aktiv() == 0 and len(k2.made) == 1, "UnicastRTP ignoriert")


def test_angenommen_stoppt_agent():
    k, ari = bauen(ha=lambda ent: False)
    anruf(k)
    b = k.made[0]
    wz(k, "verfuegbar", person="Thomas")
    wz(k, "handy", person="Thomas", ansage="Frau Müller")
    # Asterisk meldet ARI für den Kanal außerhalb von Stasis kein ChannelEnteredBridge der Dial-Bridge (Testanlage
    # KE3), wohl aber BRIDGEPEER; der Wert der eigenen Bridge (UnicastRTP) und leer zählen nicht
    for wert in ("", "UnicastRTP/127.0.0.1:41000-0000001"):
        k.ereignis({"type": "ChannelVarset", "variable": "BRIDGEPEER", "value": wert, "channel": {"id": "k1"}})
    check(not any(x.get("verbunden") for x in b.gesendet), "noch nicht verbunden")
    k.ereignis({"type": "ChannelVarset", "variable": "BRIDGEPEER", "value": "PJSIP/kamailio-00000012",
                "channel": {"id": "k1"}})
    check(b.gesendet[-1] == {"event": "telrise.ergebnis", "id": "w-handy", "ok": True, "verbunden": True}, "Ergebnis verbunden")
    check(b.gestoppt, "Agent bekommt stop")
    check(k.aktiv() == 0, "zählt nicht mehr")
    weg(k, "k1")
    check(not (k.sounds_dir / "ki-k1.wav").exists(), "WAV nach dem Gespräch weg")


def test_protokoll_ohne_inhalt():
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        k, ari = bauen(ha=lambda ent: False)
        anruf(k)
        wz(k, "verfuegbar", person="Thomas")
        wz(k, "handy", person="Thomas", ansage="Frau Geheimnis wegen Erbschaft")
        zurueck(k, "k1", "NOANSWER")
        wz(k, "nachricht", person="Thomas")
        weg(k, "k1")
        k2, a2 = bauen()
        anruf(k2, von="+491701234567")
    log = out.getvalue()
    for s in ("Geheimnis", "Erbschaft", "Frau Müller", SCHLUESSEL, "+4930271111", "+491701234567"):
        check(s not in log, f"{s!r} nicht im Protokoll")
    for s in ("KI-Empfang k1: normal", "verfuegbar Thomas nein", "handy Thomas nicht_angenommen", "nachricht Thomas",
              "KI-Empfang k1: liste Thomas handy"):
        check(s in log, f"Protokoll enthält {s!r}")


def test_register_nur_mit_ari():
    import ki_empfang

    class App:
        config = {"KI": Einst(), "VOICEMAIL": {"boxes": lambda nr: ["22", "50"] if nr == "22" else []}}

    class An:
        sounds = Path(tempfile.mkdtemp())

    for k in ("ARI_URL", "ARI_PASS"):
        os.environ.pop(k, None)
    check(ki_empfang.register(App(), An()) is None, "ohne ARI_URL kein Ablauf")
    os.environ["ARI_URL"] = "http://127.0.0.1:1"
    check(ki_empfang.register(App(), An()) is None, "ohne ARI_PASS kein Ablauf")
    os.environ["ARI_PASS"] = "pw"
    k = ki_empfang.register(App(), An())
    check(k is not None and App.config["KI_EMPFANG"] is k, "mit ARI gestartet")
    check(k.postfach("22") == "22" and k.postfach("21") is None, "Postfach der Person")
    k.ari.schliessen()


def test_assistent():
    """KI_PERSON: Assistent dieser Person mit eigenem Text und nur ihr; Nummern der Liste für andere gelten dort nicht"""
    pers = [{**E["personen"][0], "begruessung": "Büro Thomas.", "anweisung": "Kurz."}, E["personen"][1]]
    k, ari = bauen({**E, "personen": pers})
    ari.vars[("k1", "KI_PERSON")] = "21"
    anruf(k)
    par, konf = k.made[0].start
    check(par["art"] == "assistent" and par["personen"] == "Thomas" and par["umgeleitet"] == "", f"Assistent {par}")
    check(konf["begruessung"] == "Büro Thomas." and konf["anweisung"] == "Kurz.", f"eigene Texte {konf}")
    check(wz(k, "nachricht", person="Petra")["grund"] == "unbekannte_person", "nur die eigene Person")
    k, ari = bauen({**E, "personen": pers, "assistenz": {"21": {"ki": True, "personen": [{**pers[1], "alle": True}]}}})
    ari.vars[("k1", "KI_PERSON")] = ari.vars[("k1", "KI_UMGELEITET")] = "21"
    anruf(k)
    check(k.made[0].start[0]["personen"] == "Thomas,Petra" and k.made[0].start[0]["person"] == "Thomas", "zusätzlich erreichbar")
    check(wz(k, "zu_hause", person="Thomas")["grund"] == "nicht_verfuegbar", "umgeleitet: Thomas nicht")
    check(wz(k, "zu_hause", person="Petra") is None and (v := ari.letztes("continue")[4])["KI_NR"] == "22" and v["KI_NUR"] == "" and v["_KI_FUER"] == "Thomas", "Petra klingelt an allen Geräten")
    durch = {**E, "personen": [{**pers[0], "durch": [{"nummer": "+4969111222", "name": "", "nachts": True}, {"nummer": "22", "name": "", "nachts": True}]}, pers[1]]}
    for von in ("+4969111222", "22"):
        k, ari = bauen(durch)
        ari.vars[("k1", "KI_PERSON")] = ari.vars[("k1", "KI_UMGELEITET")] = "21"
        anruf(k, von=von)
        c = ari.letztes("continue")
        check(not k.made and c[3] == "weiter" and c[4]["KI_NR"] == "21" and c[4]["KI_NUR"] == "" and c[4]["KI_OPT"] == "", f"kommt direkt durch {von} {c}")
        check(not ari.letztes("answer") and not ari.letztes("play"), "ohne Annehmen und Ansage")
    k, ari = bauen(durch)
    anruf(k, von="+4969111222")
    check(len(k.made) == 1, "beim Empfang gilt die Liste nicht")
    k, ari = bauen()
    ari.vars[("k1", "KI_PERSON")] = "22"
    anruf(k, von="+491701234567")                  # steht in der Liste, aber für Thomas
    check(len(k.made) == 1 and k.made[0].start[1]["begruessung"] == "", "Liste einer anderen Person gilt nicht, Text des Empfangs auch nicht")
    k, ari = bauen()
    ari.vars[("k1", "KI_PERSON")] = ari.vars[("k1", "KI_UMGELEITET")] = "21"
    anruf(k)
    check(k.made[0].start[0]["umgeleitet"] == "1", "umgeleitet gemeldet")
    check(wz(k, "handy", person="Thomas", ansage="Frau Müller") is None, "umgeleitet: gleich ans Handy")
    k, ari = bauen()
    anruf(k)
    check(k.made[0].start[0]["art"] == "empfang" and k.made[0].start[0]["personen"] == "Thomas,Petra", "ohne Person: Empfang")


def test_vorwahl_als_name():
    """ki:<nr> setzt KI_PERSON auf den Anschluss: der Agent bekommt den Namen der Person, unbekannt leer"""
    k, ari = bauen()
    ari.vars[("k1", "KI_PERSON")] = "21"
    anruf(k)
    check(k.made[0].start[0]["person"] == "Thomas", f"Person aus Anschluss {k.made[0].start[0]}")
    k2, ari2 = bauen()
    ari2.vars[("k1", "KI_PERSON")] = "99"
    anruf(k2)
    check(k2.made[0].start[0]["person"] == "", f"unbekannter Anschluss leer {k2.made[0].start[0]}")


def test_liste_wiedergabe_schon_fertig():
    """PlaybackFinished kommt, bevor play zurückkehrt: der Anrufer läuft trotzdem weiter"""
    k, ari = bauen()
    (k.sounds_dir / "ki-verbinde-21.wav").write_bytes(b"RIFF")
    ari.bei_play = lambda pid: k.ereignis({"type": "PlaybackFinished", "playback": {"id": pid, "state": "done"}})
    anruf(k, von="+491701234567")
    c = ari.letztes("continue")
    check(c and c[3] == "weiter", f"weiter trotz frühem Ende {ari.aufrufe}")


def test_liste_ohne_ansage_datei():
    """Ansage ki-verbinde fehlt (Piper gescheitert): kein play, gleich weiter"""
    k, ari = bauen()
    (k.sounds_dir / "ki-verbinde-21.wav").unlink()
    anruf(k, von="+491701234567")
    check(ari.arten("play") == [], f"kein play ohne Datei {ari.aufrufe}")
    c = ari.letztes("continue")
    check(c and c[3] == "weiter", f"weiter {c}")


def test_liste_wiedergabe_haengt():
    """Kein PlaybackFinished (ARI weg): nach der Frist trotzdem weiter"""
    k, ari = bauen(liste_frist=0.1)
    (k.sounds_dir / "ki-verbinde-21.wav").write_bytes(b"RIFF")
    anruf(k, von="+491701234567")
    check(warte(lambda: ari.letztes("continue")), "Frist: weiter")
    check(ari.letztes("continue")[3] == "weiter", f"weiter {ari.letztes('continue')}")


def test_ari_weg_rueckfall():
    """ARI-Verbindung verloren: Anrufer beim Agenten bekommt den Rückfall, nicht Stille"""
    k, ari = bauen()
    anruf(k)
    k.ereignis({"type": "TelriseVerbindungVerloren"})
    c = ari.letztes("continue")
    check(c and c[1] == "k1" and c[3] in ("rueckfall", "postfach"), f"Rückfall {c}")
    check(k.aktiv() == 0 and k.sitzung("k1") is None, "Sitzung zu")


def test_waehlen_fehler():
    """continue nach weiter scheitert: Sitzung endet mit Rückfall, Werkzeug meldet fehler"""
    k, ari = bauen()
    anruf(k)
    ari.fehler.add("continue:weiter")
    r = wz(k, "zu_hause", person="Thomas")
    check(r and r["ok"] is False and r["grund"] == "fehler", f"Ergebnis {r}")
    c = ari.letztes("continue")
    check(c and c[3] in ("rueckfall", "postfach"), f"Rückfall {c}")
    check(k.sitzung("k1") is None, "Sitzung zu")


def test_zurueck_fehler():
    """Rückkehr, aber bridge_add scheitert: Postfach statt 300 s Stille"""
    k, ari = bauen()
    anruf(k)
    wz(k, "zu_hause", person="Thomas")
    ari.fehler.add("bridge_add")
    zurueck(k, "k1", "NOANSWER")
    c = ari.letztes("continue")
    check(c and c[3] == "postfach", f"Postfach {c}")
    check(k.sitzung("k1") is None, "Sitzung zu")


def test_auflegen_waehrend_start():
    """Anrufer legt auf, während der Agent startet: keine Bridge, kein External Media bleiben übrig"""
    class Spaet(FakeBruecke):
        def __init__(self):
            super().__init__(bereit=False)
            ev = self.bereit

            class E:
                def wait(_, t=None):
                    weg(k, "k1")
                    ev.set()
                    return True

                def set(_): ev.set()
                def is_set(_): return ev.is_set()
            self.bereit = E()
    k, ari = bauen(bruecken=[None])
    k.bruecke = lambda: (k.made.append(b := Spaet()), b)[1]
    anruf(k)
    gebaut = {a[1] for a in ari.arten("bridge")} | {a[1] for a in ari.arten("external_media")}
    weg_ = {a[1] for a in ari.arten("bridge_loeschen")} | {a[1] for a in ari.arten("hangup")}
    check(gebaut <= weg_, f"alles wieder weg: gebaut {gebaut}, entfernt {weg_}")
    check(k.aktiv() == 0, "zählt nicht")


if __name__ == "__main__":
    for n, f in list(globals().items()):
        if n.startswith("test_"):
            f()
    print("alle ok")
