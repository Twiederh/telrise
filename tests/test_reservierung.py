"""Konferenzen reservieren (reservierung.py): Zeitfenster, Rechte, ICS, Einwahl aus Reservierung und Kalender"""
import json
import time
from types import SimpleNamespace

import kalender
import reservierung as R


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


def fehler(f, teil):
    try:
        f()
    except ValueError as e:
        check(teil in str(e), f"abgelehnt: {e}")
        return
    check(False, f"nicht abgelehnt: {teil}")


class Db:
    d = {"videokonferenz": {"raeume": [{"number": "700", "name": "Bild", "adresse": "besprechung", "domain": "example.net"}]}}

    def get(self, k, s=None):
        return json.loads(json.dumps(self.d.get(k, s)))

    def put(self, k, v):
        self.d[k] = json.loads(json.dumps(v))


rufe = []
an = SimpleNamespace(db=Db(), ami=SimpleNamespace(run=lambda a: rufe.append(a)), daten=lambda: SimpleNamespace(
    anschluesse=[{"nummer": "21", "name": "Anna"}, {"nummer": "22", "name": "Bernd"}], rufnummern=[{"e164": "+4930123456", "ziel": "300"}],
    konferenzen=[{"id": 1, "number": "300", "name": "Team, groß", "pin": "4711"}, {"id": 2, "number": "301", "name": "Offen", "pin": ""}]))
jetzt = [time.time()]
termine = {}
v = R.Reservierungen(an, lambda: termine, lambda: jetzt[0])
B = {"raum": "301", "titel": "Jour fixe;\nmit \"Kunde\"", "beginn": jetzt[0] + 600, "ende": jetzt[0] + 4200, "anwahl": ["21", "+49 171 1234567"], "absender": "21"}
check([r["nummer"] for r in v.raeume() if r["frei"]] == ["301", "700"], "Räume mit PIN nicht von selbst freigegeben")
fehler(lambda: v.anlegen({**B, "raum": "300"}, "u", {"21"}, False), "nicht reservieren")
fehler(lambda: v.anlegen({**B, "absender": "22"}, "u", {"21"}, False), "eigenen Anschluss")
fehler(lambda: v.anlegen({**B, "anwahl": ["0112"]}, "u", {"21"}, False), "Rufnummer")
fehler(lambda: v.anlegen({**B, "ende": B["beginn"]}, "u", {"21"}, False), "Ende")
fehler(lambda: v.anlegen({**B, "beginn": "2026-12-24T10:00"}, "u", {"21"}, False), "Zeitzone")
r = v.anlegen(B, "u", {"21"}, False)
fehler(lambda: v.anlegen({**B, "beginn": B["beginn"] + 60}, "x", {"21"}, True), "schon reserviert")
v.anlegen({**B, "beginn": B["ende"], "ende": B["ende"] + 60, "anwahl": []}, "u", {"21"}, False)
check(not v.loeschen(r["id"], "fremd", False), "fremde Reservierung bleibt")

t300 = v.anlegen({**B, "raum": "300", "anwahl": []}, "admin", set(), True)
text, ort = v.einladung(t300)
check("tel:+4930123456,,4711#" in text and ort == "+4930123456", f"Einladung mit Einwahl: {text!r}")
datei = R.ics({**t300, "titel": "Ä" * 90 + ", mit; Zeichen"}, text, ort)
check(all(len(z.encode()) <= 75 for z in datei.split("\r\n")), "ICS: Zeilenlänge")
gelesen = []
kalender.intervalle_sicher(datei, [], [], jetzt[0], jetzt[0] + 86400, gelesen)
check(len(gelesen) == 1 and gelesen[0][1] == t300["id"] and abs(gelesen[0][0] - t300["beginn"]) < 1, f"Kalender: Konferenz erkannt {gelesen}")

v.takt()
check(not rufe, "vor dem Beginn ruft niemand an")
termine["22"] = [(t300["beginn"], t300["id"])]
jetzt[0] = B["beginn"] + 1
v.takt()
check([(x["Channel"], x["Exten"]) for x in rufe] == [("Local/21@konferenz-wahl/n", "a2"), ("Local/00491711234567@konferenz-wahl/n", "a2")], f"Einwahl {rufe}")
v.takt()
check(len(rufe) == 2, "jeder nur einmal, ohne Schalter nicht aus dem Kalender")
an.db.put(R.DOK, {**v.dok(), "auto": ["22"]})
v.takt()
check(len(rufe) == 3 and rufe[2]["Exten"] == "a1" and "Local/22@" in rufe[2]["Channel"], "Einwahl aus dem Kalender")
fehler(lambda: v.anlegen_offen("300", "u"), "nicht reservieren")
o = v.anlegen_offen("301", "u")
v.takt()
check(len(rufe) == 3 and not o["beginn"], "offene Reservierung ohne Termin: kein Anruf")
v.anlegen({**B, "beginn": jetzt[0] + 9000, "ende": jetzt[0] + 9060, "anwahl": []}, "u", {"21"}, False)
check(any(r["id"] == o["id"] for r in v.dok()["liste"]), "offene Reservierung bleibt beim Aufräumen")
termine["22"] = [(jetzt[0], o["id"])]
v.takt()
check(len(rufe) == 4 and rufe[3]["Exten"] == "a2", "offene Reservierung: Zeit aus dem Kalender")
jetzt[0] += R.KARENZ
an.db.put(R.DOK, {**v.dok(), "auto": ["21", "22"]})
v.gerufen.clear()
v.takt()
check(len(rufe) == 4, "nach der Karenz kein Anruf mehr")
print("alle ok")
