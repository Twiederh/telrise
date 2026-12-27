"""Webinar (videokonferenz.py): Codes je Präsentator, Prüfung, Weg zur Brücke, Seite ohne Anmeldung"""
import dataclasses
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["SIP_GW_NAME"] = "sip.example.net"
os.environ.pop("KONFERENZ_URL", None)

from flask import Flask  # noqa: E402

import videokonferenz as V  # noqa: E402


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


class Db:
    def __init__(self):
        self.d = {}

    def get(self, k, s=None):
        return json.loads(json.dumps(self.d.get(k, s)))

    def put(self, k, v):
        self.d[k] = json.loads(json.dumps(v))


@dataclasses.dataclass
class Daten:
    video: tuple = ()
    rufnummern: tuple = ()
    anschluesse: tuple = ()


class An:
    lock = __import__("threading").RLock()
    meldung = ""

    def __init__(self):
        self.db = Db()

    def daten(self):
        return Daten()

    def _frei(self, d, nr):
        pass

    def menue_nutzer(self, d, nr):
        return []

    def schreiben(self):
        pass


an, rufe = An(), []
V._bruecke = lambda m, p, d=None, zeit=5: (rufe.append((m, p, d)), (200, b'{"ok": true}', "application/json"))[1]
app = Flask(__name__, static_folder=None)
V.register(app, an)
c = app.test_client()


def put(**w):
    r = c.put("/api/videokonferenz", json={"raeume": [{"number": "800", "name": "Probe", "warteraum": True, **w}, {"number": "801", "name": "Normal"}]})
    return r.status_code, r.get_json()


# ---- Raum ohne Webinar wie bisher
s, j = put()
check(s == 200 and "webinar" not in j["raeume"][0] and rufe[-1] == ("POST", "/einstellungen", {"800": {"warteraum": True}, "801": {"warteraum": True}}),
      "ohne Webinar: Einstellungen der Brücke wie bisher")

# ---- Webinar
s, j = put(webinar={"an": True, "gast": "vorgegeben", "praesentatoren": [{"name": " Anna  B ", "nummer": "21", "code": "vorgegeben"}, {"name": "Bert"}]})
w = j["raeume"][0]["webinar"]
codes = [w["gast"], *(p["code"] for p in w["praesentatoren"])]
check(s == 200 and len(set(codes)) == 3 and all(len(x) >= 20 for x in codes), "Codes erzeugt der Server, nicht die Eingabe")
check([p["name"] for p in w["praesentatoren"]] == ["Anna B", "Bert"], "Namen bereinigt")
check(rufe[-1][2]["800"]["webinar"] == {"name": "Probe", **w} and "webinar" not in rufe[-1][2]["801"], "Brücke bekommt Raumname und Codes")
s, j = put(webinar={"an": True, "praesentatoren": [{"name": "Anna B", "nummer": "21"}, {"name": "Carl"}]})
w2 = j["raeume"][0]["webinar"]
check(w2["gast"] == w["gast"] and w2["praesentatoren"][0]["code"] == codes[1] and w2["praesentatoren"][1]["code"] not in codes,
      "gleicher Präsentator behält seinen Link, ein neuer bekommt einen neuen")
s, j = put(webinar={"an": True, "neu": True, "praesentatoren": w2["praesentatoren"]})
w3 = j["raeume"][0]["webinar"]
check(not {w3["gast"], *(p["code"] for p in w3["praesentatoren"])} & {w2["gast"], *(p["code"] for p in w2["praesentatoren"])} and "neu" not in w3,
      "Links erneuern: alle Codes neu")
s, j = put(webinar={"an": False, "praesentatoren": w3["praesentatoren"] + [{"name": ""}]})
check(s == 200 and "webinar" not in rufe[-1][2]["800"] and j["raeume"][0]["webinar"]["gast"] == w3["gast"], "ausgeschaltet: Brücke ohne Webinar, Links bleiben")
for w_, was in (({"an": True, "praesentatoren": []}, "ohne Präsentator"), ({"an": True, "praesentatoren": [{"name": ""}]}, "ohne Namen"),
                ({"an": True, "praesentatoren": [{"name": "A"}, {"name": "A"}]}, "doppelter Name"),
                ({"an": True, "praesentatoren": [{"name": "A", "nummer": "+4930"}]}, "Rufnummer von draußen"),
                ({"an": True, "praesentatoren": [{"name": str(i)} for i in range(13)]}, "zu viele")):
    check(put(webinar=w_)[0] == 400, f"abgelehnt: {was}")
check("webinar" not in V.raeume(an.db)[0], "raeume(): Codes nicht für andere Teile von Telrise")
j = c.get("/api/videokonferenz").get_json()
check(j["webinar_link"] == "https://sip.example.net/client/v1/webinar/#" and j["raeume"][0]["webinar"]["gast"], "Verwaltung bekommt Link und Codes")
c.post("/api/videokonferenz/raum/800/rede", json={"teilnehmer": "3", "an": True})
check(rufe[-1] == ("POST", "/raum/800/rede", {"teilnehmer": "3", "an": True}), "Wort geben geht an die Brücke")

# ---- Seite
r = c.get("/client/v1/webinar/")
check(r.status_code == 200 and "frame-ancestors 'none'" in r.headers["Content-Security-Policy"] and r.headers["Referrer-Policy"] == "no-referrer", "Seite mit CSP")
check(all(c.get(f"/client/v1/webinar/{n}").status_code == 200 for n in ("seite.js", "ton.js"))
      and all(c.get(f"/client/v1/webinar/{n}").status_code == 404 for n in ("ws", "seite.html", "../seite.js", "x")), "nur die Dateien der Seite")
an.db.put("module", {"aus": [], "container_an": []})
print("ALLE WEBINAR-TESTS OK")
