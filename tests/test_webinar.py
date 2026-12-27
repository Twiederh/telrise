"""Webinar (videokonferenz.py): Codes je Präsentator, Prüfung, Weg zur Brücke, Seite ohne Anmeldung"""
import dataclasses
import json
import os
import sys
import types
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
for w_, was in (({"an": True, "praesentatoren": [{"name": "", "nummer": "21"}]}, "ohne Namen"),
                ({"an": True, "praesentatoren": [{"name": "A"}, {"name": "A"}]}, "doppelter Name"),
                ({"an": True, "praesentatoren": [{"name": "A", "nummer": "+4930"}]}, "Rufnummer von draußen"),
                ({"an": True, "praesentatoren": [{"name": str(i)} for i in range(13)]}, "zu viele")):
    check(put(webinar=w_)[0] == 400, f"abgelehnt: {was}")
check("webinar" not in V.raeume(an.db)[0], "raeume(): Codes nicht für andere Teile von Telrise")
j = c.get("/api/videokonferenz").get_json()
check(j["webinar_link"] == "https://sip.example.net/client/v1/webinar/#" and j["raeume"][0]["webinar"]["gast"], "Verwaltung bekommt Link und Codes")
c.post("/api/videokonferenz/raum/800/rede", json={"teilnehmer": "3", "an": True})
check(rufe[-1] == ("POST", "/raum/800/rede", {"teilnehmer": "3", "an": True}), "Wort geben geht an die Brücke")

# ---- eigener Name in den Links
def name_setzen(n):
    r = c.put("/api/videokonferenz", json={"raeume": V.raeume(an.db), "link_name": n})
    return r.status_code, r.get_json(), c.get("/api/videokonferenz").get_json()


V.acme.aufloesen = lambda n, *_: ([], [])
s, j, k = name_setzen(" https://Meeting.Example.net/ ")
check(s == 200 and k["webinar_link"] == "https://meeting.example.net/client/v1/webinar/#" and k["link_name"] == "meeting.example.net", "eigener Name in den Links")
check("DNS" in j["warnung"] and "Zertifikat" in j["warnung"], "Warnung: DNS und Zertifikat fehlen")
c.put("/api/videokonferenz", json={"raeume": V.raeume(an.db)})
check(V.link_name(an) == "meeting.example.net", "ohne das Feld (ältere Seite) bleibt er")
check(all(name_setzen(n)[0] == 400 for n in ("meeting", "a b.de", "x.de:8443", "-a.de", "1.2.3.4")) and V.link_name(an) == "meeting.example.net", "Unsinn abgelehnt")
check(name_setzen("")[2]["webinar_link"].startswith("https://sip.example.net/"), "leer: wieder der Name der Anlage")

# ---- Seite
r = c.get("/client/v1/webinar/")
check(r.status_code == 200 and "frame-ancestors 'none'" in r.headers["Content-Security-Policy"] and r.headers["Referrer-Policy"] == "no-referrer", "Seite mit CSP")
check(all(c.get(f"/client/v1/webinar/{n}").status_code == 200 for n in ("seite.js", "ton.js"))
      and all(c.get(f"/client/v1/webinar/{n}").status_code == 404 for n in ("ws", "seite.html", "../seite.js", "x")), "nur die Dateien der Seite")
# ---- Aufnahme: Schalter und Abruf (stückweise, mit Range)
check(w["aufnahme"] is True, "Aufnahme ab Werk an")
check(put(webinar={"an": True, "aufnahme": False, "praesentatoren": [{"name": "A"}]})[1]["raeume"][0]["webinar"]["aufnahme"] is False
      and rufe[-1][2]["800"]["webinar"]["aufnahme"] is False, "Aufnahme aus: Brücke erfährt es")
import http.server  # noqa: E402
import threading  # noqa: E402
FILM, DATEI = bytes(range(256)) * 4000, "800-2026-12-27_10-00-00.mp4"


class Bruecke(http.server.BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        if self.headers.get("Range") == "bytes=9999999-":
            self.send_response(416)
            self.send_header("Content-Range", f"bytes */{len(FILM)}")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        teil = self.headers.get("Range") == "bytes=10-19"
        d = FILM[10:20] if teil else FILM
        self.send_response(206 if teil else 200)
        if teil:
            self.send_header("Content-Range", f"bytes 10-19/{len(FILM)}")
        self.send_header("Content-Length", str(len(d)))
        self.end_headers()
        self.wfile.write(d)


dienst = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Bruecke)
threading.Thread(target=dienst.serve_forever, daemon=True).start()
os.environ["KONFERENZ_URL"] = f"http://127.0.0.1:{dienst.server_port}"
r = c.get(f"/api/videokonferenz/aufnahmen/{DATEI}?laden=1")
check(r.status_code == 200 and r.data == FILM and "attachment" in r.headers["Content-Disposition"], "Aufnahme herunterladen")
r = c.get(f"/api/videokonferenz/aufnahmen/{DATEI}", headers={"Range": "bytes=10-19"})
check(r.status_code == 206 and r.data == FILM[10:20] and r.headers["Content-Range"].startswith("bytes 10-19/") and "Content-Disposition" not in r.headers,
      "Springen im Video (Range)")
check(c.get(f"/api/videokonferenz/aufnahmen/{DATEI}", headers={"Range": "bytes=9999999-"}).status_code == 416, "Range hinter dem Ende")
check(all(c.get(f"/api/videokonferenz/aufnahmen/{n}").status_code == 404 for n in ("x.mp4", DATEI + ".teil", "800-2026-12-27_10-00-00.txt")), "nur Aufnahmen")
c.delete(f"/api/videokonferenz/aufnahmen/{DATEI}")
check(rufe[-1][:2] == ("DELETE", f"/aufnahmen/{DATEI}"), "Löschen geht an die Brücke")
os.environ.pop("KONFERENZ_URL")

# ---- Zwei Server: Ziel für die Brücke
an.redundanz = type("R", (), {"webinar_ziel": lambda s: {"host": "192.0.2.2", "name": "sip2.example.net"}, "link_name": lambda s: "sip.example.net"})()
app.config["VK_EINSTELLUNGEN"]()
check(rufe[-1][1] == "/einstellungen" and rufe[-1][2]["weiter"]["host"] == "192.0.2.2" and "800" in rufe[-1][2], "anderer Server aktiv: Brücke bekommt das Ziel")
del an.redundanz

# ---- Chat: Zuhörer fragen, nur Präsentatoren antworten (ohne Netz)
sys.path.insert(0, str(ROOT / "konferenz"))
import webinar as W  # noqa: E402


class Zu:
    def __init__(self, rolle, name):
        self.rolle, self.name, self.nummer, self.post, self.termin = rolle, name, "800", [], ""
        self.fragen = W.collections.deque(maxlen=W.FRAGEN)

    def _ablegen(self, d):
        self.post.append(json.loads(d))


dienst = W.Dienst.__new__(W.Dienst)
p, z, z2 = Zu("praesentator", "Anna"), Zu("zuhoerer", "Gast"), Zu("zuhoerer", "Gast 2")
dienst.chat, dienst.chat_nr, dienst.verbindungen = {}, 0, {"800": {p, z, z2}}
dienst._chat(z, "Wann?", None)
f = p.post[-1]
check(f["frage"] and f["name"] == "Gast" and z2.post[-1] == f, "Frage eines Zuhörers sehen alle")
dienst._chat(p, "Morgen", f["id"])
check(z.post[-1]["zu"] == {"id": f["id"], "name": "Gast", "text": "Wann?"} and not z.post[-1]["frage"], "Präsentator antwortet auf die Frage")
dienst._chat(z2, "Ich weiß es", f["id"])
check("zu" not in p.post[-1] and p.post[-1]["frage"], "Zuhörer kann nicht antworten, es bleibt eine Frage")
dienst._chat(p, "Hinweis", 999)
check("zu" not in z.post[-1], "Antwort auf Unbekanntes: Nachricht an alle")
for i in range(3):
    dienst._chat(z, f"Frage {i}", None)
check(z.post[-1] == {"typ": "langsam", "text": "Frage 2"} and p.post[-1]["text"] == "Frage 1", "höchstens 3 Fragen in 30 s, der Text kommt zurück")

# ---- mehrere Webinare im selben Raum (Termine aus dem Kalender)
w = {"name": "Raum", "gast": "g0", "praesentatoren": [{"name": "A", "code": "p0"}], "termine": [
    {"id": "t1", "titel": "Eins", "gast": "g1", "praesentatoren": [{"name": "B", "nummern": ["22"], "code": "p1"}]}]}
dienst.bruecke = types.SimpleNamespace(einstellungen={"800": {"webinar": w}})
check(dienst.finden("g0") == ("800", "zuhoerer", "", "", "Raum") and dienst.finden("p1") == ("800", "praesentator", "B", "t1", "Eins")
      and dienst.finden("g1")[3] == "t1" and dienst.finden("x") is None, "Code führt zum richtigen Webinar")
z2.termin, n = "t1", len(z2.post)
dienst._chat(p, "nur für uns", None)
check(len(z2.post) == n and z.post[-1]["text"] == "nur für uns", "Chat bleibt im eigenen Webinar")
an.db.put("module", {"aus": [], "container_an": []})
print("ALLE WEBINAR-TESTS OK")
