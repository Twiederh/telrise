"""Einstellungen der Installation (umgebung.py) gegen einen echten Agent (agent.py) mit docker-Attrappe.
Start: tests/run.sh test_umgebung"""
import json, os, sys, tempfile, threading, time
from pathlib import Path
from wsgiref.simple_server import WSGIRequestHandler, make_server
d = tempfile.mkdtemp()
os.environ.update(ANLAGE="asterisk", TELRISE_ANMELDUNG="offen", TELRISE_DEMO="", VM_CONFIG_DIR=d + "/cfg", PHONEAPP_DATA_DIR=d + "/push",
                  VM_SPOOL_DIR=d + "/spool", VM_HOST_IP="192.168.10.110", HOST_IP="192.168.10.110", SIP_DOMAIN="anlage.test",
                  VM_AMI_SECRET="probe", SIP_GW_NAME="", VERWALTUNG_NETZE="")
os.environ.pop("CME_HOST", None)
os.environ.update(MENUE_SPRACHE_ERSATZ="1", SPRACHE_HOST="127.0.0.1", SPRACHE_PORT="9")
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
import agent
import anlage_asterisk
import telrise
import umgebung

TOKEN = "t0ken-fuer-den-test"


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


ziel = Path(tempfile.mkdtemp())
(ziel / ".env").write_text("HOST_IP=192.168.10.110\nNETZ=172.30.5\nAGENT_TOKEN=x\nIMAGE_TAG=" + "a" * 40 +
                           "\nCOMPOSE_PROFILES=\nSIP_DOMAIN=anlage.test\nSMTP_HOST=smtp.beispiel.test\n"
                           "SMTP_USER=anlage\nSMTP_PASSWORD=altes-geheimnis\n")
docker_log = []


WG_KAPUTT = []     # wg startet nicht (Probe: Rücknahme)


def _zustand(s):
    """wg ruht ohne STANDORTE=1 (Exit 0), wie wg.sh zentrale"""
    if s == "wg" and (WG_KAPUTT or agent.env_lesen(ziel / ".env").get("STANDORTE") != "1"):
        return ("exited", "Exited (1) 1 second ago") if WG_KAPUTT else ("exited", "Exited (0) 1 second ago")
    return "running", "Up"


def docker(args):
    docker_log.append(list(args))
    if "ps" in args:
        return 0, "\n".join(json.dumps({"ID": f"{i:012x}", "Service": s, "State": _zustand(s)[0], "Status": _zustand(s)[1],
                                         "Health": ""}) for i, s in enumerate(agent.DIENSTE, 1))
    return 0, ""


ag = agent.Agent(ziel, TOKEN, docker, lambda a: b"[]", lambda b, s: True, gesund=lambda u: True, schlafen=lambda s: None)


class _Still(WSGIRequestHandler):
    def log_message(self, *a):
        pass


server = make_server("127.0.0.1", 0, ag.app(), handler_class=_Still)
threading.Thread(target=server.serve_forever, daemon=True).start()
os.environ.update(AGENT_URL=f"http://127.0.0.1:{server.server_port}", AGENT_TOKEN=TOKEN)
anlage_asterisk.ami_verbindung = lambda: type("A", (), {"command": lambda s, c: ""})()
anlage_asterisk.Halten.start = lambda self: None
app = telrise.create_app(anlage_asterisk.KeineCme())
app.config["MODULE_ABGLEICH"].join(5)
def client(ip):
    k = app.test_client()
    k.environ_base["REMOTE_ADDR"] = ip
    return k


c = client("192.168.10.20")


def env():
    return agent.env_lesen(ziel / ".env")


def warten(aid):
    for _ in range(500):
        a = ag._auftrag(aid)
        if a["zustand"] in ("fertig", "fehler"):
            return a
        time.sleep(0.01)
    raise AssertionError("Auftrag hängt")


check(c.get("/static/umgebung.js").status_code == 200, "umgebung.js wird ausgeliefert")
html = c.get("/?anlage=1").get_data(as_text=True)
check('id="server-card"' in html and 'id="mail-card"' in html and "/static/umgebung.js" in html,
      "Startseite hat die Karten Server und E-Mail und das Skript")

# --- GET ---
r = c.get("/api/umgebung")
j = r.get_json()
check(r.status_code == 200 and j["werte"]["HOST_IP"] == "192.168.10.110" and j["werte"]["WEB_PORT"] == "8080"
      and j["gesetzt"]["SMTP_PASSWORD"] is True, "GET /api/umgebung: Werte und Kennwort als gesetzt")
check("altes-geheimnis" not in r.get_data(as_text=True), "GET /api/umgebung: Kennwort nicht in der Antwort")
check("SIP_GW_NAME" in j["nur_anzeige"] and "SIP_GW_NAME" not in j["aenderbar"] and "WHISPER_URL" not in j["aenderbar"]
      and j["absender"] == "192.168.10.20", "GET: Gateway-Namen nur Anzeige, Absender")

# --- Prüfung ---
for werte, text in (({"FOO": "1"}, "Nicht änderbar"), ({"SIP_GW_NAME": "x.test"}, "Nicht änderbar"),
                    ({"WHISPER_URL": "http://x"}, "Nicht änderbar"), ({"WEB_PORT": "80"}, "Port der Oberfläche"),
                    ({"HOST_IP": "0.0.0.0"}, "Adresse des Servers")):
    r = c.put("/api/umgebung", json={"werte": werte})
    check(r.status_code == 400 and text in r.get_json()["error"], f"{werte}: 400 ({r.get_json()['error']})")
check(c.put("/api/umgebung", json={}).status_code == 400, "ohne Werte: 400")

# --- unverändert, leeres Kennwort ---
n = len(docker_log)
r = c.put("/api/umgebung", json={"werte": {"HOST_IP": "192.168.10.110", "SMTP_PASSWORD": "", "SMTP_HOST": "smtp.beispiel.test",
                                           "WEB_PORT": "8080"}})
check(r.status_code == 200 and r.get_json()["geaendert"] == [] and len(docker_log) == n,
      "unverändert (leeres Kennwort): nichts geändert, kein Neustart")
check(env()["SMTP_PASSWORD"] == "altes-geheimnis", "leeres Kennwortfeld lässt das Kennwort stehen")

# --- Mail ändert asterisk: Bestätigung ---
r = c.put("/api/umgebung", json={"werte": {"SMTP_HOST": "mail.beispiel.test", "SMTP_PASSWORD": "neu-123"}})
j = r.get_json()
check(r.status_code == 409 and any("Gespräche" in t and "asterisk" in t for t in j["bestaetigen"]),
      f"Mail ändern: 409, Gespräche brechen ab ({j.get('bestaetigen')})")
check(env()["SMTP_HOST"] == "smtp.beispiel.test", "ohne Bestätigung nichts geschrieben")
r = c.put("/api/umgebung", json={"werte": {"SMTP_HOST": "mail.beispiel.test", "SMTP_PASSWORD": "neu-123"}, "bestaetigt": True})
j = r.get_json()
check(r.status_code == 202 and j["auftrag"] and j["geaendert"] == ["SMTP_HOST", "SMTP_PASSWORD"], f"bestätigt: 202 ({j})")
check(warten(j["auftrag"])["zustand"] == "fertig" and env()["SMTP_HOST"] == "mail.beispiel.test"
      and env()["SMTP_PASSWORD"] == "neu-123", "Auftrag fertig, Werte in .env")
check("neu-123" not in json.dumps(c.get(f"/api/dienste/auftrag/{j['auftrag']}").get_json()), "Kennwort nicht im Auftrag")

# Kennwort löschen nur ausdrücklich
r = c.put("/api/umgebung", json={"werte": {"SMTP_PASSWORD_LOESCHEN": True}, "bestaetigt": True})
check(r.status_code == 202 and warten(r.get_json()["auftrag"])["zustand"] == "fertig" and env()["SMTP_PASSWORD"] == "",
      "SMTP_PASSWORD_LOESCHEN: Kennwort leer")
r = c.put("/api/umgebung", json={"werte": {"SMTP_PASSWORD_LOESCHEN": True}, "bestaetigt": True})
check(r.status_code == 200 and r.get_json()["geaendert"] == [], "Löschen ohne gesetztes Kennwort: nichts zu tun")

# --- TELRISE_PUBLIC_URL betrifft nur web: ohne Bestätigung ---
r = c.put("/api/umgebung", json={"werte": {"TELRISE_PUBLIC_URL": "https://anlage.beispiel.test/"}})
check(r.status_code == 202 and "neue_adresse" not in r.get_json(), "TELRISE_PUBLIC_URL: ohne Rückfrage, keine neue Adresse")
warten(r.get_json()["auftrag"])
check(env()["TELRISE_PUBLIC_URL"] == "https://anlage.beispiel.test", "TELRISE_PUBLIC_URL normalisiert in .env")

# --- WEB_PORT / HOST_IP: neue Adresse ---
r = c.put("/api/umgebung", json={"werte": {"WEB_PORT": "8443"}})
j = r.get_json()
check(r.status_code == 409 and any("http://192.168.10.110:8443/" in t for t in j["bestaetigen"]), "WEB_PORT: Rückfrage mit neuer Adresse")
r = c.put("/api/umgebung", json={"werte": {"WEB_PORT": "8443"}, "bestaetigt": True})
check(r.get_json()["neue_adresse"] == "http://192.168.10.110:8443/", "WEB_PORT: neue Adresse in der Antwort")
warten(r.get_json()["auftrag"])
r = c.put("/api/umgebung", json={"werte": {"HOST_IP": "192.168.10.111"}})
check(r.status_code == 409 and any("Tischtelefone" in t for t in r.get_json()["bestaetigen"])
      and any("kamailio" in t for t in r.get_json()["bestaetigen"]), "HOST_IP: Rückfrage (Telefone, Gespräche)")

# --- SIP_DOMAIN ---
r = c.put("/api/umgebung", json={"werte": {"SIP_DOMAIN": "neu.beispiel.test"}})
check(r.status_code == 409 and any("Realm" in t for t in r.get_json()["bestaetigen"]), "SIP_DOMAIN: Rückfrage Realm")
import servername
from db import open_db
db_ = open_db(Path(d) / "cfg")
db_.put("telrise-acme", {"domains": ["telefon.beispiel.test"]})
r = c.put("/api/umgebung", json={"werte": {"SIP_DOMAIN": "beispiel.test"}, "bestaetigt": True})
warten(r.get_json()["auftrag"])
check(servername.domain(db_) == "beispiel.test", "SIP-Domain passt zum Servernamen: gilt als Domain der Anlage")
r = c.put("/api/umgebung", json={"werte": {"SIP_DOMAIN": "anlage.test"}, "bestaetigt": True})
warten(r.get_json()["auftrag"])
check(servername.domain(db_) == "beispiel.test", "fremde Domain ändert daran nichts")
db_.put("telrise-acme", {}), db_.put(servername.DOKUMENT, {})

# --- VERWALTUNG_NETZE: eigene Adresse fiele heraus ---
r = c.put("/api/umgebung", json={"werte": {"VERWALTUNG_NETZE": "10.9.0.0/16"}})
check(r.status_code == 409 and any("192.168.10.20" in t for t in r.get_json()["bestaetigen"]), "Verwaltungsnetz ohne eigene Adresse: Rückfrage")
c2 = client("10.9.1.1")
r = c2.put("/api/umgebung", json={"werte": {"VERWALTUNG_NETZE": "10.9.0.0/16, 192.168.10.0/24"}})
check(r.status_code == 202, "eigene Adresse bleibt drin: ohne Rückfrage")
warten(r.get_json()["auftrag"])
check(env()["VERWALTUNG_NETZE"] == "10.9.0.0/16,192.168.10.0/24", "Netze normalisiert")
check(umgebung.verwaltung("192.168.10.20", "", "192.168.10.110", set())
      and umgebung.verwaltung("192.168.10.110", "10.9.0.0/16", "192.168.10.110", set())
      and not umgebung.verwaltung("172.30.5.1", "", "192.168.10.110", {"172.30.5.1"}),
      "verwaltung(): leer = private Netze, HOST_IP immer, Gateway nie")

# --- Push-Zentrale: Schlüssel geht an die neue Adresse ---
r = c.put("/api/umgebung", json={"werte": {"PUSH_ZENTRALE_URL": "https://push.beispiel.test"}})
check(r.status_code == 202, "PUSH_ZENTRALE_URL ohne Schlüssel: ohne Rückfrage (relay startet neu, keine Gespräche)")
warten(r.get_json()["auftrag"])
(Path(d) / "push" / "zentrale").mkdir(parents=True, exist_ok=True)
(Path(d) / "push" / "zentrale" / "zentrale.json").write_text("{}")
r = c.put("/api/umgebung", json={"werte": {"PUSH_ZENTRALE_URL": "https://andere.beispiel.test"}})
check(r.status_code == 409 and any("andere.beispiel.test" in t for t in r.get_json()["bestaetigen"]),
      "PUSH_ZENTRALE_URL mit Schlüssel: Rückfrage")

# --- Standort-Proxys (STANDORTE, WG_NETZ; Karte Standorte im Tab Einstellungen) ---
(ziel / "docker-compose.yml").write_text("services:\n  web: {}\n  kamailio: {}\n  rtpengine: {}\n  wg: {}\n")
j = c.get("/api/umgebung").get_json()
check(j["werte"]["STANDORTE"] == "" and j["werte"]["WG_NETZ"] == "10.99.0" and {"STANDORTE", "WG_NETZ"} <= set(j["aenderbar"])
      and j["dienste"]["STANDORTE"] == ["kamailio", "rtpengine", "wg"], "GET: STANDORTE aus, WG_NETZ mit Vorgabe, änderbar")
for werte, text in (({"STANDORTE": "ja"}, "Standort-Proxys"), ({"WG_NETZ": "8.8.8"}, "privates Netz"),
                    ({"WG_NETZ": "10.99"}, "drei Zahlen"), ({"WG_NETZ": "10.99.0.0"}, "drei Zahlen"),
                    ({"WG_NETZ": "100.64.0"}, "privates Netz"), ({"WG_NETZ": "192.168.10"}, "Adresse des Servers"),
                    ({"WG_NETZ": "172.32.0"}, "privates Netz")):
    r = c.put("/api/umgebung", json={"werte": werte, "bestaetigt": True})
    check(r.status_code == 400 and text in r.get_json()["error"], f"{werte}: 400 ({r.get_json()['error']})")
r = c.put("/api/umgebung", json={"werte": {"STANDORTE": "0", "WG_NETZ": ""}})
check(r.status_code == 200 and r.get_json()["geaendert"] == [], "STANDORTE 0 = aus, WG_NETZ leer = Vorgabe: nichts zu tun")
r = c.put("/api/umgebung", json={"werte": {"STANDORTE": "1"}})
check(r.status_code == 409 and any("kamailio" in t and "rtpengine" in t for t in r.get_json()["bestaetigen"]),
      "STANDORTE an: Rückfrage (Kamailio und rtpengine starten neu)")
n = len(docker_log)
r = c.put("/api/umgebung", json={"werte": {"STANDORTE": "1"}, "bestaetigt": True})
a = warten(r.get_json()["auftrag"])
check(a["zustand"] == "fertig" and env()["STANDORTE"] == "1", f"STANDORTE an: Auftrag fertig ({a.get('meldung')})")
check(any(x[-4:] == ["--no-deps", "kamailio", "rtpengine", "wg"] for x in docker_log[n:]),
      "STANDORTE: up -d --no-deps kamailio rtpengine wg")
# WG_NETZ ändern geht nur ohne gekoppelte Proxys
r = c.put("/api/umgebung", json={"werte": {"WG_NETZ": "10.98.7"}, "bestaetigt": True})
check(r.status_code == 202, "WG_NETZ ohne gekoppelten Proxy: Auftrag")
a = warten(r.get_json()["auftrag"])
check(a["zustand"] == "fertig" and env()["WG_NETZ"] == "10.98.7", "WG_NETZ in .env")
import base64
(Path(d) / "push" / "wg").mkdir(parents=True, exist_ok=True)
(Path(d) / "push" / "wg" / "zentrale.pub").write_text(base64.b64encode(bytes([42]) * 32).decode() + "\n")
r = c.post("/api/anlage/standort/1/proxy", json={"wg_pub": base64.b64encode(bytes([1]) * 32).decode()})
check(r.status_code == 200, f"Proxy für Standort 1 gekoppelt ({r.get_json()})")
r = c.put("/api/umgebung", json={"werte": {"WG_NETZ": "10.98.6"}, "bestaetigt": True})
check(r.status_code == 400 and "entkoppeln" in r.get_json()["error"] and r.get_json()["feld"] == "WG_NETZ",
      f"WG_NETZ mit gekoppeltem Proxy: 400 ({r.get_json()['error']})")
check(env()["WG_NETZ"] == "10.98.7", "WG_NETZ unverändert")
r = c.put("/api/umgebung", json={"werte": {"STANDORTE": ""}})
check(r.status_code == 409 and any("Notbetrieb" in t for t in r.get_json()["bestaetigen"]),
      "STANDORTE aus mit gekoppeltem Proxy: Rückfrage (Notbetrieb)")
check(umgebung.standort_fehler({"HOST_IP": "10.98.7.5"}, {"WG_NETZ": "10.98.7"}, 0).startswith("Adresse des Servers"),
      "standort_fehler: HOST_IP im Tunnelnetz abgelehnt")
check(umgebung.standort_fehler({"STANDORTE": ""}, {"WG_NETZ": "10.98.7"}, 1) == "", "standort_fehler: STANDORTE aus ist erlaubt")
r = c.put("/api/umgebung", json={"werte": {"STANDORTE": ""}, "bestaetigt": True})
a = warten(r.get_json()["auftrag"])
check(a["zustand"] == "fertig" and env()["STANDORTE"] == "", "STANDORTE aus: wg ruht mit Exit 0, Auftrag fertig")
check(c.delete("/api/anlage/standort/1/proxy").status_code == 200, "Proxy entkoppelt")
WG_KAPUTT.append(1)
r = c.put("/api/umgebung", json={"werte": {"STANDORTE": "1"}, "bestaetigt": True})
a = warten(r.get_json()["auftrag"])
check(a["zustand"] == "fehler" and "wg" in a["meldung"] and env()["STANDORTE"] == "", f"wg startet nicht: zurückgenommen ({a['meldung']})")
WG_KAPUTT.clear()
(ziel / "docker-compose.yml").unlink()
html = c.get("/static/anlage.js").get_data(as_text=True)
check('data-umgebung="STANDORTE,WG_NETZ"' in html and "umgebung-form" in html, "anlage.js: Felder in der Karte Standorte, Formulare von umgebung.js ausgenommen")

# --- Testmail ---
check(c.post("/api/umgebung/testmail", json={"an": "kein-adresse"}).status_code == 400, "Testmail: Adresse geprüft")
gesendet = []
umgebung.testmail_senden = lambda an: gesendet.append(an)
r = c.post("/api/umgebung/testmail", json={"an": "test@beispiel.test"})
check(r.status_code == 200 and gesendet == ["test@beispiel.test"], "Testmail: gesendet")


def kaputt(an):
    raise OSError("Verbindung abgelehnt")


umgebung.testmail_senden = kaputt
r = c.post("/api/umgebung/testmail", json={"an": "test@beispiel.test"})
check(r.status_code == 502 and "Verbindung abgelehnt" in r.get_json()["error"], "Testmail: Fehler des Servers gemeldet")

import smtplib, socket
os.environ.update(VM_SMTP_HOST="mail.example.com", VM_SMTP_USER="anna@example.com", VM_SMTP_FROM="anlage@example.com")
for e, soll in ((smtplib.SMTPRecipientsRefused({"b@example.com": (553, b"5.7.1 <anlage@example.com>: Sender address rejected: not owned by user anna@example.com")}),
                 "erlaubt dem Benutzer anna@example.com den Absender anlage@example.com nicht"),
                (smtplib.SMTPRecipientsRefused({"b@example.com": (550, b"User unknown")}), "nimmt den Empfänger b@example.com nicht an"),
                (smtplib.SMTPAuthenticationError(535, b"no"), "Benutzer oder Kennwort"), (socket.gaierror(8, "x"), "nicht gefunden"),
                (ConnectionRefusedError(), "antwortet auf Port")):
    check(soll in umgebung.mailfehler(e, "b@example.com"), "Testmail: " + soll)

print("alle Prüfungen bestanden")
