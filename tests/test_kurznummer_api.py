"""Standardmuster der internen Nummer: API /api/kurznummern. Start: tests/run.sh test_kurznummer_api"""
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

PW = "Geheim-4711x"


def put(art, key, /, **w):
    r = c.put(f"/api/anlage/{art}/{key}", json=w)
    return r.status_code, r.get_json()


j = c.get("/api/kurznummern").get_json()
check(j == {"ok": True, "muster": ""}, f"Grundzustand {j}")
r = c.put("/api/kurznummern", json={"muster": "0XX"})
check(r.status_code == 400, "Muster mit 0 vorn: 400")
r = c.put("/api/kurznummern", json={"muster": "xxx"})
check(r.status_code == 200 and c.get("/api/kurznummern").get_json()["muster"] == "XXX", "Muster gespeichert")
check(c.get("/api/anlage").get_json()["kurz_muster"] == "XXX", "Oberfläche bekommt das Muster")
for pfad in ("vorschau", "anlegen"):
    check(c.post(f"/api/kurznummern/{pfad}", json={}).status_code in (404, 405), f"/api/kurznummern/{pfad} entfällt")
an = app.config["ANLAGE"]
check(not hasattr(an, "kurz_setzen") and not hasattr(an, "kurz_belegt"), "kurz_setzen/kurz_belegt entfallen")
