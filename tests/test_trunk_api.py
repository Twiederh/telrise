"""Leitungen vor der CME: API /api/trunk (trunk_web.py), Dateien für Kamailio, Status, Auflösen der Hosts.
Start: tests/run.sh test_trunk_api"""
import os, socket, stat, subprocess, sys, tempfile
from pathlib import Path
d = Path(tempfile.mkdtemp())
os.environ.pop("SIP_PUBLIC_IP", None)
os.environ.pop("SIP_GW_NAME", None)
os.environ.pop("SIP_PUBLIC_DOMAIN", None)
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from flask import Flask
import trunk_web


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


ADR = {"sip.example.de": ["192.0.2.10", "192.0.2.11"], "voip.anbieter.test": ["198.51.100.7"]}
echt_gai = socket.getaddrinfo


def gai(host, *a, **k):
    if host in ADR:
        return [(socket.AF_INET, socket.SOCK_DGRAM, 17, "", (ip, 0)) for ip in ADR[host]]
    raise socket.gaierror("unbekannt")


socket.getaddrinfo = gai

app = Flask(__name__)
CFG, DATA = d / "cfg", d / "push"
trunk_web.register(app, CFG, DATA, "http://127.0.0.1:9/RPC", hintergrund=False)
c = app.test_client()

L1 = {"name": "Giganetz", "server": "sip.example.de", "port": 5060, "transport": "udp", "anmeldung": True,
      "benutzer": "konto1", "kennwort": "ge:heim \\x", "vorwahl": "3027", "nummern": ["+4930279990"],
      "format": "plus", "gerufen": "fest", "absender": ["from", "pai", "ppi"], "aktiv": True}

# ohne öffentliche Adresse: keine aktive Leitung
r = c.put("/api/trunk", json={"leitungen": [L1]})
check(r.status_code == 400 and "Öffentliche IP fehlt" in r.get_json()["error"], f"ohne öffentliche IP 400: {r.get_json()}")
check(not (DATA / "trunk").exists(), "nichts geschrieben")
check(c.get("/static/trunk.js").status_code == 200, "trunk.js wird ausgeliefert")
# inaktiv geht ohne öffentliche Adresse
r = c.put("/api/trunk", json={"leitungen": [{**L1, "aktiv": False}]})
check(r.status_code == 200, f"inaktiv ohne öffentliche IP gespeichert: {r.get_json()}")

os.environ["SIP_PUBLIC_IP"] = "203.0.113.5"
r = c.put("/api/trunk", json={"leitungen": [L1], "standard": None})
j = r.get_json()
check(r.status_code == 200 and j["ok"], f"PUT gültig: {j}")
check(j["pub_ip"] == "203.0.113.5", "öffentliche Adresse in der Antwort")
check(j["neustart_noetig"] is True, "erste aktive Leitung: Kamailio startet neu")
lid = j["leitungen"][0]["id"]
check("kennwort" not in j["leitungen"][0] and j["leitungen"][0]["kennwort_gesetzt"] is True, "kein Kennwort in der Antwort")
roh = r.get_data(as_text=True)
check("ge:heim" not in roh and "gAAAA" not in roh, "Kennwort weder im Klartext noch verschlüsselt in der Antwort")
t = (DATA / "trunk").read_text()
check(f"L{lid} sip.example.de 5060 udp plus 3027 fest from,pai,ppi +4930279990 +4930279990" in t, f"Zeile L: {t}")
check(f"A192.0.2.10 {lid}" in t and f"A192.0.2.11 {lid}" in t, "zwei Adressen des Anbieters")
check("P 203.0.113.5" in t, "öffentliche Adresse in der Datei")
check("ge:heim" not in t, "kein Kennwort in trunk")
u = DATA / "trunk-uacreg"
check(stat.S_IMODE(u.stat().st_mode) == 0o600, "trunk-uacreg 0600")
check("ge:heim \\x" in u.read_text(), "Kennwort im Klartext nur in trunk-uacreg")
check("ge:heim" not in (CFG / "telrise.db").read_bytes().decode("latin-1"), "Kennwort in der DB verschlüsselt")

g = c.get("/api/trunk")
check("ge:heim" not in g.get_data(as_text=True) and "gAAAA" not in g.get_data(as_text=True), "GET ohne Kennwort")
check(g.get_json()["leitungen"][0]["kennwort_gesetzt"] is True and g.get_json()["neustart_noetig"] is False, "GET")

# leeres Kennwort behält das alte, Datei unverändert
vorher = u.read_bytes()
neu = {**g.get_json()["leitungen"][0], "kennwort": ""}
r = c.put("/api/trunk", json={"leitungen": [neu], "standard": lid})
check(r.status_code == 200 and r.get_json()["standard"] == lid, f"PUT ohne Kennwort: {r.get_json()}")
check(r.get_json()["neustart_noetig"] is False, "weiter aktiv: kein Neustart")
check(u.read_bytes() == vorher, "trunk-uacreg unverändert")
check(f"S {lid}" in (DATA / "trunk").read_text(), "Standardleitung in der Datei")

# ungültig: 400, Dateien unverändert
t_vorher = (DATA / "trunk").read_bytes()
for body in ({"leitungen": [{**neu, "vorwahl": "03027"}]},
             {"leitungen": [neu, {**L1, "name": "Zweite", "server": "voip.anbieter.test"}]},   # Nummer doppelt
             {"leitungen": "x"}, [1]):
    r = c.put("/api/trunk", json=body)
    check(r.status_code == 400 and r.get_json()["error"], f"400 bei {str(body)[:50]}: {r.get_json()}")
check((DATA / "trunk").read_bytes() == t_vorher and u.read_bytes() == vorher, "Fehler ändern keine Datei")

# Status: Kamailio nicht erreichbar -> unbekannt
s = c.get("/api/trunk/status").get_json()
check(s == {"ok": True, "status": {str(lid): "unbekannt"}}, f"Status ohne RPC: {s}")
# Status aus uac.reg_dump
trunk_web._rpc = lambda url, methode: [{"l_uuid": f"tk{lid}", "flags": 20}] if methode == "uac.reg_dump" else None
check(c.get("/api/trunk/status").get_json()["status"] == {str(lid): "angemeldet"}, "angemeldet (Flag 4)")
trunk_web._rpc = lambda url, methode: [{"l_uuid": f"tk{lid}", "flags": 2}]
check(c.get("/api/trunk/status").get_json()["status"][str(lid)].startswith("Fehler"), "nicht angemeldet = Fehler")

# Auflösen: neue Adresse -> Datei neu
ADR["sip.example.de"] = ["192.0.2.12"]
check(app.config["TRUNK_AUFLOESEN"]() is True, "neue Adresse erkannt")
t = (DATA / "trunk").read_text()
check(f"A192.0.2.12 {lid}" in t and "A192.0.2.10" not in t, "Datei mit neuer Adresse")
check(app.config["TRUNK_AUFLOESEN"]() is False, "unverändert: nichts neu")
# neue öffentliche Adresse (dynamische IP): beide Dateien sofort neu, auch ohne geänderte Anbieteradressen
os.environ["SIP_PUBLIC_IP"] = "203.0.113.6"
check(app.config["TRUNK_AUFLOESEN"]() is True, "neue öffentliche Adresse erkannt")
check("P 203.0.113.6" in (DATA / "trunk").read_text(), "trunk mit neuer öffentlicher Adresse")
check("203.0.113.6:5080" in u.read_text() and "203.0.113.5" not in u.read_text(), "Contact der Anmeldung neu")
check(app.config["TRUNK_AUFLOESEN"]() is False, "danach unverändert")
os.environ["SIP_PUBLIC_IP"] = "203.0.113.5"
app.config["TRUNK_AUFLOESEN"]()

# alle aus: Neustart nötig (Kamailio ohne Leitungen)
r = c.put("/api/trunk", json={"leitungen": [{**neu, "aktiv": False}], "standard": None})
check(r.status_code == 200 and r.get_json()["neustart_noetig"] is True, "letzte Leitung aus: Neustart")
check(not any(z.startswith("L") for z in (DATA / "trunk").read_text().splitlines()), "keine Zeile L")
check(c.get("/api/trunk/status").get_json()["status"] == {str(lid): "aus"}, "inaktive Leitung: aus")

socket.getaddrinfo = echt_gai

# telrise: Routen nur mit CME
prog = """
import os, sys, tempfile
d = tempfile.mkdtemp()
os.environ.update(ANLAGE=sys.argv[1], TELRISE_ANMELDUNG="offen", VM_CONFIG_DIR=d + "/cfg", PHONEAPP_DATA_DIR=d + "/push",
                  VM_SPOOL_DIR=d + "/spool", VM_HOST_IP="192.168.10.110", VM_AMI_SECRET="probe", CME_HOST="192.168.20.4",
                  MENUE_SPRACHE_ERSATZ="1", SPRACHE_HOST="127.0.0.1", SPRACHE_PORT="9")
sys.path.insert(0, sys.argv[2])
import telrise
if sys.argv[1] == "asterisk":
    import anlage_asterisk
    class Ami:
        def command(self, cmd): return ""
    anlage_asterisk.ami_verbindung = lambda: Ami()
    anlage_asterisk.Halten.start = lambda self: None
    app = telrise.create_app(anlage_asterisk.KeineCme())
else:
    app = telrise.create_app(telrise.DemoRouter())
c = app.test_client()
print(c.get("/api/trunk").status_code, "trunk" in app.config["ANLAGE"].tabs)
"""
wurzel = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
for art, erwartet in (("cme", "200 True"), ("asterisk", "404 False")):
    out = subprocess.run([sys.executable, "-c", prog, art, wurzel], capture_output=True, text=True)
    zeile = (out.stdout.strip().splitlines() or [""])[-1]
    check(zeile == erwartet, f"ANLAGE={art}: {zeile!r} {out.stderr[-400:]}")

print("ok")
