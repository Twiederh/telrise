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

# ---- Webinar: eigene Links je Termin, Moderatoren per Mail
import os  # noqa: E402
import sys  # noqa: E402
import jitsi  # noqa: E402
os.environ.update(SIP_GW_NAME="sip.example.net", VM_SMTP_HOST="mail.example.net", VM_SMTP_USER="x")
post = []
jitsi.send_mail = lambda an_, betreff, text: post.append((an_[0], betreff, text))
an.db.put("videokonferenz", {"raeume": [{"number": "700", "name": "Bild", "adresse": "", "domain": "",
                                         "webinar": {"an": True, "aufnahme": True, "gast": "raumgast", "praesentatoren": []}}]})
an.db.put("telrise-users", {"users": {"anna": {"numbers": ["21"], "name": "Anna"}, "bernd": {"numbers": ["22"]}},
                            "seen": {"anna": {"email": "anna@example.net"}, "bernd": {"email": "Bernd@example.net"}}})
check([r["nummer"] for r in v.raeume() if r["webinar"]] == ["700"], "Webinar-Raum erkannt")
geschickt = []
v.bruecke = lambda: geschickt.append(1)
w = v.anlegen_offen("700", "anna", "21", {"titel": "Neues\nProdukt", "ich": {"name": "Falsch", "mail": "falsch@example.net"}})
text, ort = v.einladung(w)
ich = v.moderatoren(w)
check(len(ich) == 1 and ich[0]["name"] == "Anna" and ich[0]["mail"] == "anna@example.net" and ich[0]["ich"] and ich[0]["stand"] == "gesendet", f"wer einlädt, ist Moderator {ich}")
gast = w["webinar"]["gast"]
check(ort == f"https://sip.example.net/client/v1/webinar/#{gast}" and ort in text and f"telrise-konferenz:{w['id']}" in text, "Einladung mit Link für Teilnehmer")
check(ich[0]["link"].split("#")[1] not in text + ort, "Einladung ohne Moderator-Link")
check(len(post) == 1 and post[0][0] == "anna@example.net" and ich[0]["link"] in post[0][2] and gast not in post[0][2] and w["titel"] == "Neues Produkt", "Moderator bekommt seinen Link per Mail")
w = v.moderatoren_setzen(w["id"], [{"name": "Bernd", "mail": "bernd@example.net"}, {"mail": "extern@example.org"}, {"mail": "ANNA@example.net"}], "anna")
m = v.moderatoren(w)
check([x["name"] for x in m] == ["Anna", "Bernd", "extern"] and len({x["link"] for x in m}) == 3 and [p[0] for p in post[1:]] in (
    ["bernd@example.net", "extern@example.org"], ["extern@example.org", "bernd@example.net"]), "Co-Moderatoren: eigene Links, je eine Mail, der Einladende nicht doppelt")
check(all(next(x["link"] for x in m if x["mail"] == p[0]) in p[2] and sum(x["link"] in p[2] for x in m) == 1 for p in post), "jeder nur seinen Link")
check(v.einladung(w) == (text, ort), "Einladung für alle bleibt gleich")
w = v.moderatoren_setzen(w["id"], [{"mail": "bernd@example.net"}], "anna")
check(len(post) == 3 and v.moderatoren(w)[1]["link"] == m[1]["link"] and len(w["webinar"]["moderatoren"]) == 2, "wer bleibt, behält den Link ohne neue Mail; entfernt ist weg")
fehler(lambda: v.moderatoren_setzen(w["id"], [{"mail": "a@b.de\nBcc: x@y.de"}], "anna"), "keine gültige")
fehler(lambda: v.moderatoren_setzen(w["id"], [{"mail": f"a{i}@b.de"} for i in range(12)], "anna"), "Höchstens")
check(v.finden(w["id"], "bernd") is None and v.finden(w["id"], "") is None and v.finden(w["id"], "", nummer="21") and v.finden(w["id"], "x", admin=True), "nur der Einladende ändert")
w2 = v.anlegen_offen("700", "anna", "21")
t = v.webinar_termine()["700"]
check([x["id"] for x in t["termine"]][:1] == [w2["id"]] and t["telefon"]["22"] == w["id"], "Brücke: alle Termine, Telefon zum neuesten")
termine["21"] = [(jetzt[0] + 60, w["id"])]
check(v.webinar_termine()["700"]["telefon"]["21"] == w["id"], "Telefon: das nächste laut Kalender")
check(geschickt, "Brücke erfährt neue Links gleich")
jitsi.send_mail = lambda *a: 1 / 0
w3 = v.anlegen_offen("700", "anna", "21")
check(v.moderatoren(w3)[0]["stand"] == "fehler" and v.moderatoren(w3)[0]["link"], "Mail gescheitert: Link bleibt sichtbar")
del os.environ["VM_SMTP_HOST"]
check(v.moderatoren(v.anlegen_offen("700", "", "21"))[0]["name"] == "Anna", "App ohne Benutzer: Name des Anschlusses, keine Mail")
print("alle ok")
