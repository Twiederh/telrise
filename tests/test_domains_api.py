"""Domain-Regeln: API /api/domains (GET, PUT, POST pruefen). Start: tests/run.sh test_domains_api"""
import os, sys, tempfile
from pathlib import Path
d = tempfile.mkdtemp()
os.environ.update(ANLAGE="asterisk", TELRISE_ANMELDUNG="offen", TELRISE_DEMO="", VM_CONFIG_DIR=d + "/cfg", PHONEAPP_DATA_DIR=d + "/push",
                  VM_SPOOL_DIR=d + "/spool", VM_HOST_IP="192.168.10.110", SIP_DOMAIN="anlage.test", VM_AMI_SECRET="probe",
                  SIP_GW_NAME="gw.eigen.test", SIP_PUBLIC_DOMAIN="")
os.environ.pop("CME_HOST", None)
os.environ["MENUE_SPRACHE_ERSATZ"] = "1"
os.environ.update(SPRACHE_HOST="127.0.0.1", SPRACHE_PORT="9")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import anlage_asterisk
import telrise


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


class Ami:
    def command(self, cmd):
        return ""


anlage_asterisk.ami_verbindung = lambda: Ami()
anlage_asterisk.Halten.start = lambda self: None
app = telrise.create_app(anlage_asterisk.KeineCme())
c = app.test_client()

aufrufe = []
echt = app.config["SIP_ALIASES"]
app.config["SIP_ALIASES"] = lambda: (aufrufe.append(1), echt())[1]

j = c.get("/api/domains").get_json()
check(j["ok"] and j["modus"] == "alle" and j["liste"] == [], f"Standard alle: {j}")
check(j["aktiv"] is False, "aktiv false ohne SIP_PUBLIC_DOMAIN")
check("gw.eigen.test" in j["eigene"], f"SIP_GW_NAME ist eigene Domain: {j['eigene']}")

r = c.put("/api/domains", json={"modus": "nur", "liste": "Fremd.test"})
j = r.get_json()
check(r.status_code == 200 and j["liste"] == ["fremd.test"] and j["modus"] == "nur", f"PUT nur: {j}")
check(len(aufrufe) == 1, "sip-aliases neu geschrieben")
check(c.get("/api/domains").get_json()["liste"] == ["fremd.test"], "gespeichert")

for body in ({"modus": "egal"}, {"modus": "nur", "liste": [f"a{i}.de" for i in range(201)]}, {"liste": 5}, {"liste": [5]}, [1]):
    r = c.put("/api/domains", json=body)
    check(r.status_code == 400 and r.get_json()["error"], f"400 bei {str(body)[:40]}")
check(c.get("/api/domains").get_json()["liste"] == ["fremd.test"], "Fehler ändert nichts")

j = c.post("/api/domains/pruefen", json={"adresse": "x@fremd.test"}).get_json()
check(j["ok"] and j["erlaubt"] is True, f"erlaubt: {j}")
j = c.post("/api/domains/pruefen", json={"adresse": "x@andere.test"}).get_json()
check(j["erlaubt"] is False and j["grund"] == "nicht in der Liste", f"gesperrt: {j}")
j = c.post("/api/domains/pruefen", json={"adresse": "Fremd.TEST."}).get_json()
check(j["erlaubt"] is True, "nur Domain, Schreibweise egal")
j = c.post("/api/domains/pruefen", json={"adresse": "x@gw.eigen.test"}).get_json()
check(j["erlaubt"] is True, "eigene Domain immer erlaubt")
# Realm (SIP_DOMAIN) ist eigene Domain wie in Kamailio (DOMAIN_PRUEFEN)
check("anlage.test" in c.get("/api/domains").get_json()["eigene"], "SIP_DOMAIN unter eigene")
j = c.post("/api/domains/pruefen", json={"adresse": "x@Anlage.TEST"}).get_json()
check(j["erlaubt"] is True and j["grund"] == "eigene Domain", f"SIP_DOMAIN immer erlaubt: {j}")
r = c.post("/api/domains/pruefen", json={"adresse": "x@fremd.test.."})
check(r.status_code == 400, "zwei Punkte am Ende: 400")
r = c.post("/api/domains/pruefen", json={"adresse": ""})
check(r.status_code == 400, "leere Adresse 400")


# Fix 1: kein JSON-Objekt -> 400, Regel bleibt
for kw in ({}, {"data": "quatsch", "content_type": "text/plain"}, {"json": [1]}, {"json": "x"}):
    r = c.put("/api/domains", **kw)
    check(r.status_code == 400, f"PUT ohne JSON-Objekt 400 ({list(kw)})")
check(c.get("/api/domains").get_json()["modus"] == "nur", "Regel nach Fehl-PUT unverändert")
# Fix 2
for kw in ({"json": [1]}, {"json": "x"}, {}):
    r = c.post("/api/domains/pruefen", **kw)
    check(r.status_code == 400, f"pruefen ohne JSON-Objekt 400 ({list(kw)})")
# Fix 3: Skript wird ausgeliefert (Flask ohne static_folder)
r = c.get("/static/domains.js")
check(r.status_code == 200 and "javascript" in r.mimetype and b"domainKarte" in r.data, "domains.js ausgeliefert")
check(c.get("/static/anlage.js").status_code == 200, "anlage.js ausgeliefert")
# Fix 4: ohne Anmeldung
os.environ.pop("TELRISE_ANMELDUNG")
app2 = telrise.create_app(anlage_asterisk.KeineCme())
c2 = app2.test_client()
for m, pfad in (("get", "/api/domains"), ("put", "/api/domains"), ("post", "/api/domains/pruefen")):
    r = getattr(c2, m)(pfad, json={"modus": "alle"})
    check(r.status_code in (401, 403), f"{m.upper()} {pfad} ohne Anmeldung {r.status_code}")
print("ok")
