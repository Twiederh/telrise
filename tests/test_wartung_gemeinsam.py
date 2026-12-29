"""Zeitplan für Sicherung und Updates gilt für beide Server (wartung_gemeinsam.py), mit echtem wartung.Wartung als Agent.
Start: tests/run.sh test_wartung_gemeinsam"""
import json, sys, tempfile
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from flask import Flask
import db, dienste, redundanz, wartung
from geheim import Geheim
from wartung_gemeinsam import Gemeinsam


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


class Agent:
    def __init__(self):
        self.w = wartung.Wartung(SimpleNamespace(ordner=Path(tempfile.mkdtemp())))

    def aufruf(self, methode, pfad, daten=None, zeitlimit=5):
        assert pfad == "/wartung"
        try:
            return json.loads(json.dumps(self.w.fuer_oberflaeche() if methode == "GET" else self.w.setzen(daten)))
        except ValueError as e:
            raise dienste.AgentFehler(400, str(e))


def server(schluesseldatei):
    dbase = db.Db(Path(tempfile.mkdtemp()))
    dbase.anlage()
    red = SimpleNamespace(gekoppelt=True, gesperrt=False, partner_fehler="", namen=lambda: ["eins", "zwei"], sperrtext=lambda: "Bereitschaft")
    an = SimpleNamespace(db=dbase, geheim=Geheim(schluesseldatei), redundanz=red)
    return Gemeinsam(an, Agent())


key = Path(tempfile.mkdtemp()) / "anlage.key"
a, b = server(key), server(key)
a.red.rufen = lambda aktion, zeitlimit=4: ({"stand": b.red.wartung_stand()}, b"")
b.red.gesperrt = True

# Übernahme: nur der aktive Server legt das Dokument an
a.agent.w.setzen({"update": {"an": True, "von": "01:00", "bis": "02:30"}})
b.abgleichen()
check(b.an.db.get("wartung", None) is None, "Server in Bereitschaft legt nichts an")
a.abgleichen()
check(a.an.db.get("wartung", {})["update"]["von"] == "01:00", "aktiver Server übernimmt die Einstellungen seines Agenten")

# Speichern, Spiegeln, Weitergeben
j = a.setzen({"sicherung": {"an": True, "ziel": r"\\nas\backup", "benutzer": "u", "kennwort": "probe-kw"},
              "update": {"an": True, "von": "03:00", "bis": "05:00"}})
roh = json.dumps(a.an.db.get("wartung", {}))
check("probe-kw" not in roh and "probe-kw" not in json.dumps(j), "Kennwort weder im Klartext in der Datenbank noch in der Antwort")
check(j["gemeinsam"]["dort"] == "zwei" and not j["gemeinsam"]["kennwort_lokal"], "Antwort nennt beide Server")
b.an.db.put("wartung", a.an.db.get("wartung", {}))     # macht sonst redundanz.abgleichen
b.abgleichen()
check(b.agent.w.einstellungen() == a.agent.w.einstellungen() and b.agent.w.einstellungen()["sicherung"]["kennwort"] == "probe-kw",
      "der Agent des zweiten Servers bekommt alles, auch das Kennwort")
b.agent.w._versuch["sicherung"] = 1e12
b.abgleichen()
check(b.agent.w._versuch, "unveränderter Abgleich lässt die Pause nach einer gescheiterten Sicherung stehen")
a.setzen({"sicherung": {"behalten": 5}, "update": {}})
check(a.agent.w.einstellungen()["sicherung"]["kennwort"] == "probe-kw", "leeres Kennwortfeld ändert das Kennwort nicht")

# Kennwort für Sicherungen: derselbe Weg wie das Kennwort der Freigabe
j = a.setzen({"sicherung": {"archiv_kennwort": "archiv-probe-1"}, "update": {}})
roh = json.dumps(a.an.db.get("wartung", {}))
check("archiv-probe-1" not in roh and "archiv-probe-1" not in json.dumps(j) and j["sicherung"]["archiv_kennwort_gesetzt"] is True
      and "archiv_kennwort" not in j["sicherung"], "Kennwort für Sicherungen: verschlüsselt in der Datenbank, Antwort nur „gesetzt“")
b.an.db.put("wartung", a.an.db.get("wartung", {}))
b.abgleichen()
check(b.agent.w.archiv_kennwort() == "archiv-probe-1" and b.agent.w.einstellungen()["sicherung"]["kennwort"] == "probe-kw",
      "Kennwort für Sicherungen kommt auch beim Agenten des zweiten Servers an")
a.setzen({"sicherung": {"behalten": 6}, "update": {}})
check(a.agent.w.archiv_kennwort() == "archiv-probe-1", "leeres Feld ändert das Kennwort für Sicherungen nicht")
j = a.setzen({"sicherung": {"archiv_kennwort_loeschen": True}, "update": {}})
b.an.db.put("wartung", a.an.db.get("wartung", {}))
b.abgleichen()
check(j["sicherung"]["archiv_kennwort_gesetzt"] is False and a.agent.w.archiv_kennwort() == "" and b.agent.w.archiv_kennwort() == ""
      and a.agent.w.einstellungen()["sicherung"]["kennwort"] == "probe-kw", "Kennwort für Sicherungen entfernt, auf beiden Servern")

# Stand je Server
b.agent.w._stand("update", zeit="2026-12-23T03:01:00", ok=True, meldung="Kein neueres Update.")
j = a.lesen()
check(j["gemeinsam"]["stand"]["update"]["meldung"] == "Kein neueres Update." and not j["stand"].get("update"), "Stand des anderen Servers")
check(b.lesen()["gemeinsam"]["gesperrt"] == "Bereitschaft", "Bereitschaft wird gemeldet")

# Kennwort nur beim Agenten bekannt
c = server(key)
c.agent.w.setzen({"sicherung": {"ziel": r"\\nas\x", "kennwort": "nur-hier"}})
c.red.rufen = lambda *_a, **_k: 1 / 0
c.abgleichen(); c.abgleichen()
j = c.lesen()
check(j["gemeinsam"]["kennwort_lokal"] and c.agent.w.einstellungen()["sicherung"]["kennwort"] == "nur-hier", "altes Kennwort bleibt, Hinweis erscheint")
check(j["gemeinsam"]["stand"] is None, "anderer Server antwortet nicht: Stand unbekannt")

# Routen und Sperre
app = Flask("x")
dienste.register(app, "http://127.0.0.1:9", "x", gemeinsam=a)
t = app.test_client()
r = t.put("/api/dienste/wartung", json={"update": {"von": "25:00"}})
check(r.status_code == 400 and "HH:MM" in r.get_json()["error"], "ungültige Zeit: 400")
check(t.get("/api/dienste/wartung").get_json()["update"]["von"] == "03:00", "GET liefert den gemeinsamen Zeitplan")
s = SimpleNamespace(gesperrt=True)
sperre = lambda m, p: redundanz.Redundanz.sperre_anfrage(s, m, p)  # noqa: E731
check(sperre("PUT", "/api/dienste/wartung"), "in Bereitschaft nicht änderbar")
check(not sperre("POST", "/api/dienste/wartung/jetzt") and not sperre("POST", "/api/dienste/wartung/pruefen"), "… prüfen und sichern geht dort")
print("alles in Ordnung")
