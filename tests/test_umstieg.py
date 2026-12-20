"""Umstieg von den JSON-Dateien auf die Datenbank, mit der ganzen Demo-App. Start: tests/run.sh test_umstieg"""
import json, os, sys, tempfile
from pathlib import Path
d = tempfile.mkdtemp()
os.environ.update(CME_DEMO="true", PHONEAPP_DATA_DIR=d + "/push", VM_REC_DIR=d + "/rec", CME_HOST="192.168.11.4",
                  VM_HOST_IP="192.168.1.110", SIP_GW_NAME="sip-gw.example.de")
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
import db


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


# Kein Modul greift noch an der Datenbank vorbei auf die Dateien zu (nur der Recorder bekommt seine weiter)
src = sorted(p for p in Path(ROOT).glob("*.py") if p.name != "db.py")
hits = [f"{p.name}: {n}" for p in src for n in db.NAMEN if f'"{n}.json"' in p.read_text()]
check(hits == ["recording.py: cme-recording", "redundanz.py: cme-recording"], f"kein Modul liest die JSON-Dateien noch direkt: {hits}")

cfg = Path(tempfile.gettempdir()) / "cme-web-demo-vm" / "config"
cfg.mkdir(parents=True)
PHONE = "SEP5006AB818C20.cnf.xml"
alt = {
    "cme-acme": {"domains": ["gw.marke.example"], "provider": "allinkl", "env": {"ALL_INKL_LOGIN": "w-marke"}, "email": "",
                 "resolver": "1.1.1.1:53", "staging": False, "auto": False},
    "cme-apps": {"fax": [{"id": "f1", "number": "900", "name": "Fax-Marke", "email": ""}], "ivrs": []},
    "cme-conf": {"rooms": [{"id": 7, "number": "901", "name": "Konferenz-Marke"}]},
    "cme-jitsi": {"host": "jitsi.marke.example", "rooms": [{"number": "902", "room": "raummarke"}]},
    "cme-phoneapp": {"token": "token-marke", "exec_user": "cmephone", "exec_password": "Aa1marke"},
    "cme-phoneapp-creds": {"CSF21": {"username": "csf21", "password": "creds-marke", "set": ""}},
    "cme-phoneapp-mobile": {"MOBmarke": {"number": "21", "password": "x"}},
    "cme-queues": {"queues": [], "music": [{"id": "m1", "name": "Musik-Marke", "files": []}]},
    "cme-recording": {"retention_days": 77},
    "cme-sharedline": {"enabled": False},
    "cme-sharedline-apps": {},
    "cme-users": {"users": {"marke@example.de": {"numbers": ["21"]}}, "seen": {}},
    "cme-voicemail": {"pilot": "8123", "maxsecs": 99, "maxmsg": 50, "skip_pin": True, "mailboxes": {}},
    "phonebook": {"entries": [{"id": "e1", "number": "0691234567", "name": "Telefonbuch-Marke", "source": "manual"}]},
    "phonecfg": {PHONE: []},
}
check(set(alt) == set(db.NAMEN), "Test kennt alle Namen")
for n, v in alt.items():
    (cfg / f"{n}.json").write_text(json.dumps(v))
vorher = {n: (cfg / f"{n}.json").read_bytes() for n in alt}

import cme_web
app = cme_web.create_app(cme_web.DemoRouter())
c = app.test_client()
D = db.open_db(cfg)
check(D.import_errors == [], "alle Dateien übernommen")


def text(url):
    r = c.get(url)
    assert r.status_code == 200, (url, r.status_code, r.get_data(as_text=True)[:300])
    return r.get_data(as_text=True)


for url, marke in (("/api/phoneapp/mobiles", "MOBmarke"), ("/api/users", "marke@example.de"), ("/api/voicemail", "8123"),
                   ("/api/phonebook", "Telefonbuch-Marke"), ("/api/queues", "Musik-Marke"), ("/api/queues", "raummarke"),
                   ("/api/acme", "gw.marke.example"), ("/api/vmapps", "Fax-Marke"), ("/api/conf", "Konferenz-Marke"),
                   ("/api/jitsi", "jitsi.marke.example"), ("/api/phoneapp", "token-marke"), ("/api/recording", "77")):
    check(marke in text(url), f"{url} liefert den alten Wert")
check(c.get("/api/sharedline").get_json()["enabled"] is False, "/api/sharedline liefert den alten Wert")

# Ändern: landet in der Datenbank, die alte Datei bleibt, wie sie war
HX = {"X-CME-Request": "1"}
for name, r, ok in (
        ("cme-users", c.put("/api/users/neu@example.de", json={"numbers": ["22"]}, headers=HX),
         lambda v: "neu@example.de" in v["users"] and "marke@example.de" in v["users"]),
        ("cme-voicemail", c.put("/api/voicemail/settings", json={"pilot": "8123", "maxsecs": 120, "maxmsg": 50}, headers=HX),
         lambda v: v["maxsecs"] == 120 and v["pilot"] == "8123"),
        ("phonebook", c.put("/api/phonebook/settings", json={"collect": False}, headers=HX),
         lambda v: v["settings"]["collect"] is False and v["entries"][0]["name"] == "Telefonbuch-Marke"),
        ("cme-queues", c.put("/api/queues/music/m1", json={"name": "Neue Musik"}, headers=HX),
         lambda v: v["music"][0]["name"] == "Neue Musik"),
        ("cme-phoneapp-mobile", c.post("/api/phoneapp/mobiles/MOBmarke/password", json={}, headers=HX),
         lambda v: v["MOBmarke"]["password"] != "x" and v["MOBmarke"]["number"] == "21"),
        ("cme-sharedline", c.post("/api/sharedline", json={"enabled": True}, headers=HX), lambda v: v["enabled"] is True),
):
    check(r.status_code == 200 and ok(D.get(name, {})), f"{name}: Änderung in der Datenbank {r.get_json()}")
app.config["PHONEAPP_CREDS"]("CSF22", "csf22", "neu")
check(set(D.get("cme-phoneapp-creds", {})) == {"CSF21", "CSF22"}, "cme-phoneapp-creds: Änderung in der Datenbank")
check([n for n in alt if n != "cme-recording" and (cfg / f"{n}.json").read_bytes() != vorher[n]] == [],
      "alte JSON-Dateien byteweise unverändert")

# Der Recorder-Container liest seine Datei weiter
s = c.get("/api/recording").get_json()["settings"]
r = c.put("/api/recording/settings", json={**s, "retention_days": 55}, headers=HX)
check(r.status_code == 200 and D.get("cme-recording", {})["retention_days"] == 55
      and json.loads((cfg / "cme-recording.json").read_text()) == D.get("cme-recording", {}),
      f"cme-recording in Datenbank und Datei {r.get_json()}")
check((cfg / "extensions_rec.conf").exists() and (cfg / "queues.conf").exists() and (cfg / "mailboxes.conf").exists(),
      "Dateien für Asterisk werden weiter geschrieben")
print("alles ok")
