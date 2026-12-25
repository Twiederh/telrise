"""KI-Empfang: Einstellung, Geheimnisse, Home Assistant, Ansagen, /api/ki (ki_einstellung.py)
Start: tests/run.sh test_ki_einstellung"""
import json, os, sys, tempfile, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
d = tempfile.mkdtemp()
os.environ.update(ANLAGE="asterisk", TELRISE_ANMELDUNG="offen", TELRISE_DEMO="", VM_CONFIG_DIR=d + "/cfg", PHONEAPP_DATA_DIR=d + "/push",
                  VM_SPOOL_DIR=d + "/spool", VM_HOST_IP="192.168.10.110", SIP_DOMAIN="anlage.test", VM_AMI_SECRET="probe",
                  SIP_GW_NAME="", MENUE_SPRACHE_ERSATZ="0.2")
os.environ.pop("CME_HOST", None)
os.environ.pop("KI_AGENT_URL", None)
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import anlage_asterisk
import telrise
import ki_einstellung
import modul


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


class Ami:
    def command(self, cmd):
        return ""

    def run(self, aktion):
        return [{"Response": "Success"}]


anlage_asterisk.ami_verbindung = lambda: Ami()
anlage_asterisk.Halten.start = lambda self: None
app = telrise.create_app(anlage_asterisk.KeineCme())
c = app.test_client()
an = app.config["ANLAGE"]
for nr, name in (("21", "Thomas"), ("22", "Petra")):
    r = c.put(f"/api/anlage/anschluss/{nr}", json={"neu": True, "name": name, "standort": 1})
    check(r.status_code == 200, f"Anschluss {nr} angelegt")

E = {"an": True, "modell": "openai", "ha_url": "http://ha.invalid:8123",
     "personen": [{"name": "Thomas", "anschluss": "21", "entitaet": "person.thomas", "ankuendigen": True},
                  {"name": "Petra", "anschluss": "22", "entitaet": "person.petra", "ankuendigen": False}],
     "liste": [{"nummer": "+491701234567", "name": "Mutti", "person": "Thomas", "ziel": "handy", "nachts": False}],
     "nacht": {"an": True, "werktag": ["22:00", "07:00"], "wochenende": ["23:00", "08:00"]}}


def put(**w):
    r = c.put("/api/ki", json={**E, **w})
    return r.status_code, r.get_json()


# ---------- Geheimnisse ----------
def test_geheimnis_nie_im_get():
    s, j = put(schluessel_openai="sk-test-geheim", ha_token="ha-token-geheim")
    check(s == 200, f"gespeichert {j}")
    text = c.get("/api/ki").get_data(as_text=True)
    check("sk-test-geheim" not in text and "ha-token-geheim" not in text, "Schlüssel nicht im GET")
    g = c.get("/api/ki").get_json()
    check(g["schluessel_openai"] == {"gesetzt": True} and g["ha_token"] == {"gesetzt": True}
          and g["schluessel_gemini"] == {"gesetzt": False}, f"nur „gesetzt“: {g['schluessel_openai']}")
    roh = json.dumps(an.db.get("ki-empfang", {}))
    check("sk-test-geheim" not in roh, "im Dokument verschlüsselt")
    k = app.config["KI"]
    check(k.schluessel("openai") == "sk-test-geheim" and k.schluessel("gemini") is None, "schluessel() liest Klartext")
    check(k.ha() == ("http://ha.invalid:8123", "ha-token-geheim"), "ha() mit URL und Token")


def test_leer_unveraendert_null_loescht():
    put(schluessel_openai="sk-test-geheim")
    s, _ = put(schluessel_openai="")
    check(s == 200 and app.config["KI"].schluessel("openai") == "sk-test-geheim", "leer = unverändert")
    s, _ = put()
    check(app.config["KI"].schluessel("openai") == "sk-test-geheim", "fehlt = unverändert")
    s, _ = put(schluessel_openai=None)
    check(s == 200 and app.config["KI"].schluessel("openai") is None, "null = gelöscht")


def test_pruefen_400():
    s, j = put(personen=[{**E["personen"][0], "anschluss": "99"}])
    check(s == 400 and "Anschluss 99 gibt es nicht" in j["error"], f"400 mit deutschem Text: {j}")
    s, j = put(ha_url="ftp://ha")
    check(s == 400 and "Home Assistant" in j["error"], f"HA-Adresse geprüft: {j}")
    s, j = put(schluessel_openai="x" * 600)
    check(s == 400, "zu langer Schlüssel abgelehnt")


# ---------- Home Assistant ----------
class HA(BaseHTTPRequestHandler):
    zustaende = {"person.thomas": "home", "person.petra": "not_home", "person.weg": "unavailable"}

    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.headers.get("Authorization") != "Bearer tok":
            self.send_response(401); self.end_headers(); return
        ent = self.path.rsplit("/", 1)[-1]
        if ent == "person.kaputt":
            self.send_response(500); self.end_headers(); return
        if ent == "person.umleitung":
            self.send_response(302); self.send_header("Location", "/api/states/person.thomas"); self.end_headers(); return
        if ent == "person.langsam":
            threading.Event().wait(1.0)
        if ent not in self.zustaende and ent != "person.langsam":
            self.send_response(404); self.end_headers(); return
        b = json.dumps({"entity_id": ent, "state": self.zustaende.get(ent, "home")}).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers(); self.wfile.write(b)


def test_zu_hause():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), HA)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_port}"
    z = ki_einstellung.zu_hause
    check(z(url, "tok", "person.thomas") is True, "home → True")
    check(z(url, "tok", "person.petra") is False, "not_home → False")
    check(z(url, "tok", "person.weg") is None, "unavailable → None")
    check(z(url, "tok", "person.kaputt") is None, "500 → None")
    check(z(url, "tok", "person.umleitung") is None, "302 → None (keine Umleitung)")
    check(z(url, "tok", "person.langsam", timeout=0.3) is None, "Zeitlimit → None")
    check(z(url, "falsch", "person.thomas") is None, "falscher Token → None")
    check(z(url, "tok", "../config") is None, "ungültige Entität → None, keine Anfrage")
    check(z("http://127.0.0.1:1", "tok", "person.thomas") is None, "nicht erreichbar → None")
    srv.shutdown()


# ---------- Ansagen ----------
def test_ansagen_geschrieben():
    put()
    snd = Path(d) / "cfg" / "sounds"
    check((snd / "ki-rueckfall.wav").exists() and (snd / "ki-verbinde-21.wav").exists()
          and (snd / "ki-verbinde-22.wav").exists(), "Rückfall und Verbinden je Person")
    alt = (snd / "ki-verbinde-21.wav").stat().st_mtime_ns
    put()
    check((snd / "ki-verbinde-21.wav").stat().st_mtime_ns == alt, "unverändert: nicht neu vorgelesen")
    put(personen=E["personen"][:1])
    check(not (snd / "ki-verbinde-22.wav").exists(), "entfernte Person: Datei weg")
    s, j = put(personen=[{**E["personen"][0], "name": "Tom"}], liste=[])
    check(s == 200, f"umbenannt {j}")
    check((snd / "ki-verbinde-21.wav").stat().st_mtime_ns != alt, "neuer Name: neu vorgelesen")
    put()


def test_ansage_fehler_bleibt_gespeichert():
    alt = an.sprache.vorlesen
    def kaputt(*a):
        raise RuntimeError("piper weg")
    an.sprache.vorlesen = kaputt
    try:
        s, j = put(personen=[{**E["personen"][0], "name": "Thomas W"}], liste=[])
    finally:
        an.sprache.vorlesen = alt
    check(s == 200 and "piper weg" in j.get("ansage_fehler", ""), f"200 mit ansage_fehler: {j.get('ansage_fehler')}")
    check(c.get("/api/ki").get_json()["personen"][0]["name"] == "Thomas W", "Einstellung trotzdem gespeichert")
    put()


# ---------- Prüfen ----------
def test_pruefen_knopf():
    put(schluessel_openai="sk-x")
    j = c.post("/api/ki/pruefen").get_json()
    check(j["schluessel"] is True and j["agent"] is None, f"ohne KI_AGENT_URL: agent None {j}")
    check(set(j["ha"]) == {"Thomas", "Petra"} and j["ha"]["Thomas"] == "nicht erreichbar", f"HA je Person: {j['ha']}")


def test_modul_aus_404():
    alt = modul.aus
    modul.aus = lambda db, agent=None: {"ki"}
    try:
        check(c.get("/api/ki").status_code == 404 and c.put("/api/ki", json=E).status_code == 404
              and c.post("/api/ki/pruefen").status_code == 404, "Modul aus: 404")
    finally:
        modul.aus = alt


# ---------- Ziel „ki“ für Rufnummern ----------
def rput(e164, **w):
    r = c.put(f"/api/anlage/rufnummer/{e164}", json=w)
    return r.status_code, r.get_json()


def leitung() -> int:
    d = an.daten()
    if d.leitungen:
        return d.leitungen[0]["id"]
    r = c.put("/api/anlage/leitung/neu", json={"name": "Amt", "art": "trunk", "standort": 1, "host": "10.0.0.5"})
    return r.get_json()["id"]


def test_ki_ziel_pruefen():
    l = leitung()
    s, j = rput("+4930274191280", neu=True, leitung=l, ziel="ki")
    check(s == 200, f"Ziel ki gespeichert {j}")
    s, j = rput("+4930274191281", neu=True, leitung=l, ziel="ki:21")
    check(s == 200, f"Ziel ki:21 gespeichert {j}")
    s, j = rput("+4930274191282", neu=True, leitung=l, ziel="ki:99")
    check(s == 400 and "Das Ziel" in j["error"], f"ki:99 abgelehnt {j}")
    s, j = rput("+4930274191282", neu=True, leitung=l, ziel="ki:")
    check(s == 400, "ki: ohne Anschluss abgelehnt")
    alt = modul.aus
    modul.aus = lambda db, agent=None: {"ki"}
    try:
        s, j = rput("+4930274191282", neu=True, leitung=l, ziel="ki")
        check(s == 400 and "KI-Empfang" in j["error"] and "ausgeschaltet" in j["error"], f"Modul aus: {j}")
    finally:
        modul.aus = alt


def test_wählplan_daten_ki():
    put(an=True)
    check(an.daten().ki is True, "Daten.ki: KI-Empfang an")
    put(an=False)
    check(an.daten().ki is False, "Daten.ki: aus")
    put(an=True)
    check(modul.fuer_waehlplan(an.daten(), {"ki"}).ki is False, "Modul aus: Daten.ki falsch (Rückfall)")
    check(an.daten().ki_rueckfall == "21", f"Daten.ki_rueckfall: Anschluss der Rückfall-Person {an.daten().ki_rueckfall!r}")
    check(modul.nutzer("ki", an.daten()) == ["Rufnummer +4930274191280", "Rufnummer +4930274191281"],
          f"nutzer: {modul.nutzer('ki', an.daten())}")


def test_speichern_schreibt_waehlplan():
    """an/aus und Rückfall-Person stehen im Wählplan: Speichern schreibt ihn neu"""
    aufrufe = []
    alt = an.schreiben
    an.schreiben = lambda: aufrufe.append(1)
    try:
        s, _ = put(an=False)
        check(s == 200 and aufrufe, "PUT /api/ki schreibt den Wählplan neu")
        aufrufe.clear()
        r = c.put("/api/ki", json={**E, "personen": [{**E["personen"][0], "anschluss": "99"}]})
        check(r.status_code == 400 and not aufrufe, "abgelehnt: Wählplan unverändert")
    finally:
        an.schreiben = alt
        put(an=True)


def test_anschluss_loeschen_ki():
    r = c.delete("/api/anlage/anschluss/22")
    check(r.status_code == 400 and "KI-Assistent (Petra)" in r.get_json()["error"], f"Person: {r.get_json()}")
    r = c.delete("/api/anlage/anschluss/21")
    e = r.get_json()["error"]
    check(r.status_code == 400 and "KI-Assistent (Thomas)" in e and "Rufnummer +4930274191281" in e, f"Person und Vorauswahl: {e}")


def test_assistent_je_person():
    k = app.config["KI"]
    put()
    s, j = put(personen=[{**E["personen"][0], "begruessung": " Büro Thomas ", "anweisung": "Kurz."}, E["personen"][1]])
    check(s == 200 and j["personen"][0]["begruessung"] == "Büro Thomas" and j["personen"][1]["begruessung"] == "", f"Texte je Person {j}")
    s, j = put()
    check(j["personen"][0]["anweisung"] == "Kurz.", "nicht mitgeschickte Texte bleiben")
    k.db.put("ki-empfang", {**k.db.get("ki-empfang", {}), "an": True})
    check([a["nummer"] for a in k.assistenten({"22"})] == ["22"], "nur eigene Anschlüsse")
    r = c.put("/api/ki/mein/22", json={"begruessung": "Hier ist Petras Assistent.", "name": "X"})
    p = k.einstellung()["personen"][1]
    check(r.status_code == 200 and p["begruessung"] == "Hier ist Petras Assistent." and p["name"] == "Petra", f"Benutzer ändert nur die Texte {p}")
    check(c.put("/api/ki/mein/22", json={"weitere": ["21"]}).status_code == 200 and k.einstellung()["personen"][1]["weitere"] == ["21"], "zusätzlich erreichbar")
    check(k.einstellung()["personen"][1]["begruessung"] == "Hier ist Petras Assistent.", "Begrüßung bleibt")
    durch = [{"nummer": "+49 17", "name": "Oma", "nachts": False}, {"nummer": "21"}]
    check(c.put("/api/ki/mein/22", json={"durch": durch}).status_code == 400, "zu kurz")
    durch[0]["nummer"] = "+49 170 5551234"
    check(c.put("/api/ki/mein/22", json={"durch": durch}).status_code == 200, "durch")
    check(k.einstellung()["personen"][1]["durch"] == [{"nummer": "+491705551234", "name": "Oma", "nachts": False}, {"nummer": "21", "name": "", "nachts": True}], "durch gespeichert")
    check(k.einstellung()["personen"][1]["weitere"] == ["21"], "weitere bleibt")
    check(c.put("/api/ki/mein/22", json={"durch": [{"nummer": "21"}, {"nummer": "21"}]}).status_code == 400 and c.put("/api/ki/mein/22", json={"durch": ["21"]}).status_code == 400, "doppelt und falsche Form")
    check(c.put("/api/ki/mein/22", json={"weitere": ["99"]}).status_code == 400 and c.put("/api/ki/mein/22", json={"weitere": "21"}).status_code == 400, "unbekannt und falsche Form")
    s, j = put(personen=[{**E["personen"][0], "weitere": ["21", "22", "99"]}, E["personen"][1]])
    check(j["personen"][0]["weitere"] == ["22"] and j["personen"][1]["weitere"] == ["21"], f"ohne sich selbst und Unbekannte {j}")
    check(c.put("/api/ki/mein/99", json={"begruessung": "x"}).status_code == 400, "kein Assistent an 99")
    check(c.put("/api/ki/mein/22", json={"begruessung": "x" * 4001}).status_code == 400, "zu lang")
    k.db.put("ki-empfang", {**k.db.get("ki-empfang", {}), "benutzer": False})
    check(k.assistenten({"22"}) == [] and c.put("/api/ki/mein/22", json={"begruessung": "x"}).status_code == 400, "ausgeblendet: auch der Server lehnt ab")
    s, j = put()
    check(j["benutzer"] is False, "Schalter bleibt, wenn er nicht mitkommt")
    put(benutzer=True, an=False)


def test_tab_skript():
    r = c.get("/static/ki.js")
    check(r.status_code == 200 and "javascript" in r.mimetype, f"ki.js ausgeliefert {r.status_code}")
    t = r.get_data(as_text=True)
    check("Der Ton der Gespräche geht an OpenAI bzw. Google." in t, "fester Hinweistext")
    check("/api/ki/pruefen" in t and "gesetzt" in t, "Prüfknopf und „gesetzt“")
    html = Path(__file__).resolve().parent.parent.joinpath("static", "anlage.html").read_text()
    put()
    a = c.get("/api/anlage").get_json()
    check(a["ki_personen"] == [{"name": "Thomas", "anschluss": "21"}, {"name": "Petra", "anschluss": "22"}],
          f"Personen für die Zielauswahl {a.get('ki_personen')}")
    check('id="ki-card" data-modul="ki"' in html and 'id="tab-merkmale"' in html and "/static/ki.js" in html, "KI-Empfang im Tab Zusätzliche Leistungsmerkmale")


if __name__ == "__main__":
    for n, f in list(globals().items()):
        if n.startswith("test_"):
            f()
    print("alle ok")
