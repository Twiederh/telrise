"""Einrichtungsassistent (einrichtung.py): Stand, Echotest, Umleitung von /. Start: tests/run.sh test_einrichtung"""
import os, sqlite3, sys, tempfile
from pathlib import Path
d = tempfile.mkdtemp()
os.environ.update(ANLAGE="asterisk", TELRISE_ANMELDUNG="offen", TELRISE_DEMO="", VM_CONFIG_DIR=d + "/cfg", PHONEAPP_DATA_DIR=d + "/push",
                  VM_SPOOL_DIR=d + "/spool", VM_HOST_IP="192.168.10.110", SIP_DOMAIN="anlage.test", VM_AMI_SECRET="probe", SIP_GW_NAME="")
os.environ.pop("CME_HOST", None)
os.environ.pop("AGENT_URL", None)
os.environ["MENUE_SPRACHE_ERSATZ"] = "1"           # Sprachausgabe: 1 s Stille statt Piper
os.environ.update(SPRACHE_HOST="127.0.0.1", SPRACHE_PORT="9")   # Spracherkennung: niemand hört dort
os.environ.setdefault("TELRISE_SESSION_HOURS", "1")
os.environ.setdefault("TELRISE_SECRET_KEY", "test")
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
import anlage_asterisk
import auth
import telrise
import einrichtung
from db import open_db


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


def fehler(f, *a):
    try:
        f(*a)
    except einrichtung.EinrichtungFehler:
        return True
    return False


# ---------------------------------------------------------------- Stand
check([s for s, _ in einrichtung.SCHRITTE] == ["name", "anbindung", "ad", "nummern", "module", "push", "mail", "testanruf"], "Schritte in Reihenfolge")
cfg = Path(tempfile.mkdtemp())
e = einrichtung.Einrichtung(open_db(cfg))
s = e.stand()
check(set(s["schritte"].values()) == {"offen"} and len(s["schritte"]) == 8, "neu: alle offen")
check(s["abgeschlossen"] is False and s["anbindung"] is None and s["testanruf"] is None, "neu: nicht abgeschlossen, keine Wahl")
e.setzen("anbindung", "erledigt", "intern")
s = e.stand()
check(s["anbindung"] == "intern" and s["schritte"]["anbindung"] == "erledigt", "Anbindung intern")
check(open_db(cfg).get("einrichtung", {})["anbindung"] == "intern", "Dokument einrichtung: anbindung")
check(fehler(e.setzen, "x", "erledigt"), "unbekannter Schritt abgelehnt")
check(fehler(e.setzen, "name", "fertig"), "unbekannter Zustand abgelehnt")
check(fehler(e.setzen, "anbindung", "erledigt", "funk"), "unbekannte Wahl abgelehnt")
check(fehler(e.setzen, "name", "erledigt", "intern"), "Wahl nur bei der Anbindung")
check(e.stand()["schritte"]["name"] == "offen", "nach Fehler nichts geändert")
e.setzen("name", "uebersprungen")
e.abschliessen()
s = e.stand()
check(s["abgeschlossen"] is True and s["schritte"]["nummern"] == "uebersprungen" and s["schritte"]["anbindung"] == "erledigt",
      "abschliessen: offene übersprungen, erledigte bleiben")
check(open_db(cfg).get("einrichtung", {})["abgeschlossen"] is True, "Dokument einrichtung: abgeschlossen")
e.neu()
s = e.stand()
check(s["abgeschlossen"] is False and s["schritte"]["anbindung"] == "erledigt", "neu: nicht abgeschlossen, Schritte bleiben")
check(einrichtung.Einrichtung(open_db(cfg)).stand() == s, "Stand übersteht neues Objekt")

# Echotest
e.warten("EINtest", 100)
check(e.stand()["testanruf"] == {"geraet": "EINtest", "seit": 100, "echo": None}, "warten gemerkt")
check(e.echo("21", "eintest", 99) is False, "Ereignis vor dem Start zählt nicht")
check(e.echo("21", "Fremd", 101) is False, "falsches Gerät zählt nicht")
e2 = einrichtung.Einrichtung(open_db(cfg))          # telrise neu gestartet
check(e2.stand()["testanruf"]["geraet"] == "EINtest", "Warten übersteht Neustart")
check(e2.echo("21", "eintest", 101) is True, "Echo vom richtigen Gerät")
s = e2.stand()
check(s["testanruf"]["echo"] == 101 and s["schritte"]["testanruf"] == "erledigt" and s["abgeschlossen"] is True,
      "Testanruf erledigt, abgeschlossen")
e2.warten("EINtest", 200)                            # zweimal gestartet: das alte Echo gilt nicht mehr
check(e2.stand()["testanruf"]["echo"] is None, "neuer Start setzt Echo zurück")
check(e2.echo("21", "EINTEST", 150) is False, "Echo vor dem zweiten Start zählt nicht")

cfg3 = Path(tempfile.mkdtemp())
e3 = einrichtung.Einrichtung(open_db(cfg3))
check(e3.echo("21", "eintest", 5) is False and e3.stand()["schritte"]["testanruf"] == "offen", "ohne Warten zählt nichts")
et = einrichtung.Echotest(e3)
e3.warten("EINtest", 0)
et.handle({"Event": "UserEvent", "UserEvent": "AufnahmeBeginn", "Nummer": "21", "Geraet": "EINtest"})
check(e3.stand()["testanruf"]["echo"] is None, "anderes UserEvent wirkt nicht")
et.handle({"Event": "Hangup", "Nummer": "21", "Geraet": "EINtest"})
check(e3.stand()["testanruf"]["echo"] is None, "anderes Ereignis wirkt nicht")
et.handle({"Event": "UserEvent", "UserEvent": "Echotest", "Nummer": "21", "Geraet": "EINtest"})
check(e3.stand()["testanruf"]["echo"] is not None and e3.stand()["abgeschlossen"], "UserEvent Echotest wirkt")
check(set(e3.stand()["schritte"].values()) == {"erledigt", "uebersprungen"} and e3.stand()["schritte"]["testanruf"] == "erledigt"
      and e3.stand()["schritte"]["name"] == "uebersprungen", "Echo schließt ab: offene Schritte übersprungen")

# Erster Start: Dokument fehlt (Update einer Installation von vor dem Assistenten)
cfg4 = Path(tempfile.mkdtemp())
e4 = einrichtung.Einrichtung(open_db(cfg4))
check(e4.erster_start(True) is True and e4.stand()["abgeschlossen"] is True
      and set(e4.stand()["schritte"].values()) == {"offen"}, "erster Start mit Anschlüssen: abgeschlossen, Schritte offen")
e4.neu()
check(e4.erster_start(True) is False and e4.stand()["abgeschlossen"] is False, "zweiter Start: Dokument zählt, nichts geändert")
cfg5 = Path(tempfile.mkdtemp())
e5 = einrichtung.Einrichtung(open_db(cfg5))
check(e5.erster_start(False) is True and e5.stand()["abgeschlossen"] is False and open_db(cfg5).get("einrichtung", None),
      "erster Start ohne Anschlüsse: Dokument angelegt, Assistent offen")
check(e5.erster_start(True) is False and e5.stand()["abgeschlossen"] is False,
      "später Anschlüsse (im Assistenten angelegt), Neustart: Assistent bleibt offen")

# Kaputtes Dokument: Stand neu
open_db(cfg3).put("einrichtung", ["kaputt"])
check(set(e3.stand()["schritte"].values()) == {"offen"}, "kaputtes Dokument: alles offen")


# ---------------------------------------------------------------- Web
class Ami:
    def command(self, cmd):
        return ""

    def getvar(self, *a):
        return ""

    def action(self, *a, **k):
        return {}

    def dbput(self, *a):
        pass

    def dbdel(self, *a):
        pass


anlage_asterisk.ami_verbindung = lambda: Ami()
anlage_asterisk.Halten.start = lambda self: None        # keine Verbindung im Test


def neue_app(**umgebung):
    t = tempfile.mkdtemp()
    os.environ.update(VM_CONFIG_DIR=t + "/cfg", PHONEAPP_DATA_DIR=t + "/push", VM_SPOOL_DIR=t + "/spool", **umgebung)
    return telrise.create_app(anlage_asterisk.KeineCme()), Path(t)


# Installation (AGENT_URL gesetzt, Agent nicht erreichbar: niemand hört auf Port 9)
app, t = neue_app(AGENT_URL="http://127.0.0.1:9", AGENT_TOKEN="x")
c = app.test_client()
r = c.get("/")
check(r.status_code == 302 and r.headers["Location"].endswith("/einrichtung"), "Installation, offen: / → /einrichtung")
r = c.get("/?anlage=1")
check(r.status_code == 200 and b'id="tab-einstellungen"' in r.data and b'id="phoneapp-card"' in r.data,
      "Installation, offen: /?anlage=1 zeigt die Anlage (Links aus dem Assistenten in die Tabs)")
check(c.get("/?anlage=0").status_code == 302, "Installation, offen: /?anlage=0 leitet weiter um")
j = c.get("/api/einrichtung").get_json()
check(j["installation"] is True and [x["id"] for x in j["schritte"]] == [s for s, _ in einrichtung.SCHRITTE if s != "ad"], "GET /api/einrichtung")
check(j["host_ip"] == "192.168.10.110", "GET /api/einrichtung: host_ip aus VM_HOST_IP")
check(j["schritte"][0]["titel"] == "Domain, Name und Zertifikat" and not any(x["erfuellt"] for x in j["schritte"]), "nichts erfüllt")
check(j["stand"]["schritte"]["name"] == "offen", "Stand dabei")
check(c.put("/api/einrichtung/schritt/x", json={"zustand": "erledigt"}).status_code == 400, "PUT unbekannter Schritt 400")
check(c.put("/api/einrichtung/schritt/name", json={"zustand": "fertig"}).status_code == 400, "PUT unbekannter Zustand 400")
check(c.put("/api/einrichtung/schritt/name", json=["x"]).status_code == 400, "PUT kaputter Körper 400")
r = c.put("/api/einrichtung/schritt/anbindung", json={"zustand": "erledigt", "wahl": "intern"})
check(r.status_code == 200 and r.get_json()["stand"]["anbindung"] == "intern", "PUT Anbindung intern")
import acme     # noqa: E402
acme.aufloesen, _auf = (lambda n, z=4.0: (["192.168.10.110"], [])), acme.aufloesen
check(c.put("/api/einrichtung/namen", json={"name": "192.168.10.110", "domain": "example.de"}).status_code == 400, "IP-Adresse als Name 400")
r = c.put("/api/einrichtung/namen", json={"name": "telefon1", "domain": "example.de"}).get_json()
check(r["ok"] and r["name"] == "telefon1.example.de" and r["da"], f"Domain und Name gespeichert {r}")
j = c.get("/api/einrichtung").get_json()
check(j["adresse"] == "telefon1.example.de" and j["namen"]["domain"] == "example.de", "danach gilt der Name")
check(c.get("/api/acme").get_json()["settings"]["domains"][0] == "telefon1.example.de", "Name steht beim Zertifikat")
acme.aufloesen = _auf
c.put("/api/einrichtung/schritt/module", json={"zustand": "erledigt"})
(t / "push" / "tls").mkdir(parents=True)
(t / "push" / "tls" / "cert.pem").write_text("x")
(t / "push" / "apns").mkdir(parents=True)
(t / "push" / "apns" / "AuthKey.p8").write_text("x")


def push_beide():
    """(Statusseite ok, Assistent erfüllt) für Push – beide müssen dasselbe sagen"""
    zeile = next(x for x in c.get("/api/setup").get_json()["rows"] if x["id"] == "push")
    schritt = next(x for x in c.get("/api/einrichtung").get_json()["schritte"] if x["id"] == "push")
    return zeile["state"] == "ok", schritt["erfuellt"]


check(push_beide() == (False, False), f"nur AuthKey.p8 ohne Key-ID: Statusseite und Assistent einig, Push fehlt {push_beide()}")
(t / "push" / "apns" / "apns.json").write_text('{"key_id": "ABC"}')
check(push_beide() == (True, True), f"mit Key-ID: Statusseite und Assistent einig, Push da {push_beide()}")
an = app.config["ANLAGE"]
code = c.put("/api/anlage/anschluss/21", json={"neu": True, "name": "Test", "standort": 1}).status_code
erf = {x["id"]: x["erfuellt"] for x in c.get("/api/einrichtung").get_json()["schritte"]}
check(code == 200 and erf == {"name": True, "anbindung": True, "nummern": True, "module": True, "push": True, "mail": False, "testanruf": False},
      f"erfüllt: Zertifikat, intern, Anschluss, Module, APNs ({erf})")

# Active Directory: Schritt nur mit eigenem Passwort (anmeldung.py), erfüllt erst nach der übernommenen Vorschau
import anmeldung


def ad_schritt():
    return [x["erfuellt"] for x in c.get("/api/einrichtung").get_json()["schritte"] if x["id"] == "ad"]


check(ad_schritt() == [], "ohne eigenes Passwort kein Schritt AD")
app.config["ANMELDUNG"] = anmeldung.Einstellungen(t / "cfg")
check(ad_schritt() == [False], "AD offen")
app.config["ANMELDUNG"].db.put("anmeldung-ad", {"an": True})
check(ad_schritt() == [False], "AD gespeichert, wartet auf die Vorschau")
app.config["ANMELDUNG"].ad_frei_setzen()
check(ad_schritt() == [True], "AD nach der Übernahme erfüllt")

# Bewusst „Nur intern“: Warnung statt Fehler
h = [x["stufe"] for x in c.get("/api/anlage").get_json()["hinweise"] if "keine Leitung nach draußen" in x["text"]]
check(h == ["warn"], f"nur intern: Warnung statt Fehler ({h})")

# Notruf: Der Assistent trägt die erste Leitung mit der id aus der Antwort als Notrufleitung ein
j = c.put("/api/anlage/leitung/neu", json={"art": "provider", "name": "Provider", "host": "sip.example.com", "port": "5060",
                                           "transport": "udp", "benutzer": "u", "kennwort": "k", "standort": 1}).get_json()
ort = c.get("/api/anlage").get_json()["standorte"][0]
check(j["ok"] and ort["notruf_leitung"] is None, f"Leitung angelegt, noch keine Notrufleitung ({j})")
j2 = c.put("/api/anlage/standort/1", json={"name": ort["name"], "vorwahl": ort["vorwahl"] or "", "notruf_leitung": j["id"]}).get_json()
d = c.get("/api/anlage").get_json()
check(j2["ok"] and d["standorte"][0]["notruf_leitung"] == j["id"], f"Notrufleitung eingetragen ({j2})")
check("keine Notrufleitung" not in str(d.get("hinweise")), "Hinweis „keine Notrufleitung“ ist weg")

# DNS
check(c.get("/api/einrichtung/dns?name=a b").status_code == 400, "DNS: ungültiger Name 400")
check(c.get("/api/einrichtung/dns").status_code == 400, "DNS: ohne Name 400")
j = c.get("/api/einrichtung/dns?name=localhost").get_json()
check(j["ok"] and "127.0.0.1" in j["ips"] and "warnung" in j and "hinweis" in j, "DNS: localhost aufgelöst")

# Testanruf
check(c.post("/api/einrichtung/testanruf", json={"geraet": "Unbekannt"}).status_code == 400, "Testanruf: unbekanntes Gerät 400")
check(c.post("/api/einrichtung/testanruf", json={}).status_code == 400, "Testanruf: ohne Gerät 400")
open_db(t / "cfg").put("telrise-phoneapp-mobile", {"EINtest": {"number": "21"}, "OhneAn": {"number": "99"}})
r = c.post("/api/einrichtung/testanruf", json={"geraet": "ohnean"})
check(r.status_code == 400 and r.get_json()["error"] == "Die Nummer des Geräts hat keinen Anschluss."
      and c.get("/api/einrichtung/testanruf").get_json()["geraet"] is None, "Testanruf: Nummer ohne Anschluss 400, nichts gemerkt")
r = c.post("/api/einrichtung/testanruf", json={"geraet": "eintest"})
check(r.status_code == 200 and r.get_json()["nummer"] == "*43", "Testanruf gestartet: *43")
j = c.get("/api/einrichtung/testanruf").get_json()
check(j["geraet"] == "EINtest" and j["echo"] is None and j["seit"] > 0, "GET testanruf: wartet auf EINtest")
# Ereignis über den gemeinsamen AMI-Strom (Halten → Mithoerer → Echotest)
an.halten.handle({"Event": "UserEvent", "UserEvent": "Echotest", "Nummer": "21", "Geraet": "Fremd"})
check(c.get("/api/einrichtung/testanruf").get_json()["echo"] is None, "AMI: fremdes Gerät zählt nicht")
an.halten.handle({"Event": "UserEvent", "UserEvent": "Echotest", "Nummer": "21", "Geraet": "EINtest"})
j = c.get("/api/einrichtung").get_json()
check(j["stand"]["testanruf"]["echo"] and j["stand"]["abgeschlossen"] and j["schritte"][-1]["erfuellt"], "AMI: Echo erkannt, abgeschlossen")
check(c.get("/").status_code == 200, "abgeschlossen: / ohne Umleitung")
r = c.post("/api/einrichtung/neu", json={})
check(r.status_code == 200 and r.get_json()["stand"]["abgeschlossen"] is False, "POST neu")
check(c.get("/").status_code == 302, "neu: / leitet wieder um")
r = c.post("/api/einrichtung/abschliessen", json={})
check(r.status_code == 200 and r.get_json()["stand"]["abgeschlossen"] is True, "POST abschliessen")
check(c.get("/").status_code == 200, "nach abschliessen: / 200")
check(c.get("/static/einrichtung.js").status_code == 200, "einrichtung.js: 200")
r = c.get("/einrichtung")
check(r.status_code == 200 and b"einrichtung.js" in r.data and b"<title>Telefonanlage" in r.data, "GET /einrichtung: Seite mit Skript und Titel")

# Update von B2: Anlage mit Anschluss, aber ohne Dokument einrichtung → keine Umleitung; ohne Anschluss → Assistent
app, t = neue_app(AGENT_URL="http://127.0.0.1:9", AGENT_TOKEN="x")
c = app.test_client()
check(c.get("/").status_code == 302, "neue Installation ohne Anschluss: / → Assistent")
check(c.put("/api/anlage/anschluss/21", json={"neu": True, "name": "Test", "standort": 1}).status_code == 200, "Anschluss angelegt")
sqlite3.connect(t / "cfg" / "telrise.db").execute("DELETE FROM dokument WHERE name = 'einrichtung'").connection.commit()
c = telrise.create_app(anlage_asterisk.KeineCme()).test_client()      # Neustart mit dem Stand von B2
check(c.get("/").status_code == 200, "B2 → B3 mit Anschluss: / ohne Umleitung")
j = c.get("/api/einrichtung").get_json()
check(j["stand"]["abgeschlossen"] is True and j["stand"]["schritte"]["name"] == "offen", "B2 → B3: abgeschlossen, Schritte unverändert")

# Ohne AGENT_URL (Testanlage): keine Umleitung, Assistent erreichbar
os.environ.pop("AGENT_URL", None)
app, t = neue_app()
c = app.test_client()
check(c.get("/").status_code == 200, "ohne AGENT_URL: / ohne Umleitung")
j = c.get("/api/einrichtung").get_json()
check(j["installation"] is False and j["stand"]["abgeschlossen"] is False, "ohne AGENT_URL: API da, installation false")

# Push über den zentralen Push-Dienst: Schritt erfüllt mit Schlüssel (ohne APNs), Statusseite einig
check(push_beide() == (False, False), "ohne APNs und ohne Schlüssel: Push fehlt")
open_db(t / "cfg").put("push-zentrale", {"schluessel": "cpz1.0123abcd." + "A" * 43, "name": "Test", "meldung_an": ""})
check(push_beide() == (True, True), f"mit Schlüssel für die Zentrale: Push da {push_beide()}")
open_db(t / "cfg").put("push-zentrale", {"schluessel": "kaputt", "name": "", "meldung_an": ""})
check(push_beide() == (False, False), "ungültiger Schlüssel zählt nicht")

# Anmeldung mit Einmal-Passwort: Umleitung erst nach dem eigenen Passwort
os.environ.pop("TELRISE_ANMELDUNG", None)
t = Path(tempfile.mkdtemp())
(t / "cfg").mkdir()
EP = "Abcd2345Efgh"
(t / "cfg" / auth.EINMAL_DATEI).write_text(EP + "\n")
os.environ.update(VM_CONFIG_DIR=str(t / "cfg"), PHONEAPP_DATA_DIR=str(t / "push"), VM_SPOOL_DIR=str(t / "spool"),
                  AGENT_URL="http://127.0.0.1:9", AGENT_TOKEN="x")
c = telrise.create_app(anlage_asterisk.KeineCme()).test_client()
r = c.get("/")
check(r.status_code == 302 and "/login" in r.headers["Location"], "nicht angemeldet: / → Anmeldung")
check(c.get("/api/einrichtung").status_code == 401, "nicht angemeldet: API 401")
check(c.post("/auth/local", json={"username": "admin", "password": EP}).status_code == 200, "Einmal-Passwort angemeldet")
r = c.get("/")
check(r.status_code == 302 and r.headers["Location"].endswith("/login?passwort=1"), "Einmal-Sitzung: / → Passwort setzen")
check(c.get("/api/einrichtung").status_code == 403, "Einmal-Sitzung: API 403")
check(c.post("/api/auth/passwort", json={"alt": EP, "neu": "zehn-zeichen"}).status_code == 200, "eigenes Passwort gesetzt")
r = c.get("/")
check(r.status_code == 302 and r.headers["Location"].endswith("/einrichtung"), "eigenes Passwort: / → /einrichtung")
red = c.application.config["REDUNDANZ"]
check(c.get("/api/einrichtung").get_json()["frage_server"] is True, "frisch: Frage nach dem ersten Server")
schl = c.post("/api/redundanz/code", json={}).get_json()
check(schl.get("ok"), f"Schlüssel erzeugt ({schl})")
check(schl["schluessel"] == f"{schl['adresse']}/{schl['code']}", "Schlüssel = Adresse und Code")
check(c.get("/api/einrichtung").get_json()["frage_server"] is False, "Hauptserver mit Schlüssel: keine Frage mehr")
red.loeschen()
r = c.post("/api/redundanz/koppeln", json={"schluessel": "nur-ein-stück"})
check(r.status_code == 400 and "unvollständig" in r.get_json()["error"], "halber Schlüssel abgelehnt")
c.put("/api/einrichtung/schritt/name", json={"zustand": "uebersprungen"})
check(c.get("/api/einrichtung").get_json()["frage_server"] is False, "nach dem ersten Schritt: keine Frage mehr")
red.merken(rolle="zweit", gekoppelt=True)
check(c.get("/").status_code == 200 and c.get("/einrichtung").headers.get("Location", "").endswith("/?anlage=1#redundanz"),
      "gekoppelter Zweitserver: kein Assistent")
red.loeschen()
os.environ.pop("AGENT_URL", None)
os.environ["TELRISE_ANMELDUNG"] = "offen"

# Mit CME: keine Routen
os.environ["ANLAGE"] = "cme"
app = telrise.create_app(telrise.DemoRouter())
c = app.test_client()
# Mit CME macht der allgemeine Fehlerbehandler (telrise.on_error) aus jedem NotFound eine 500 – bewusst unverändert.
# Geprüft wird deshalb, dass es die Routen nicht gibt.
check(not [r.rule for r in app.url_map.iter_rules() if "einrichtung" in r.rule], "CME: keine Routen des Assistenten")
for url in ("/einrichtung", "/api/einrichtung", "/api/einrichtung/testanruf"):
    r = c.get(url)
    check(r.status_code != 200 and "Not Found" in r.get_data(as_text=True), f"CME: {url} nicht gefunden")
check(c.get("/").status_code == 200, "CME: / wie bisher")
print("alles ok")
