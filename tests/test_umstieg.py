"""Umstieg von den JSON-Dateien auf die Datenbank, mit der ganzen Demo-App. Start: tests/run.sh test_umstieg"""
import json, os, sys, tempfile
from pathlib import Path
d = tempfile.mkdtemp()
os.environ.update(TELRISE_DEMO="true", PHONEAPP_DATA_DIR=d + "/push", VM_REC_DIR=d + "/rec", CME_HOST="192.168.20.4",
                  VM_HOST_IP="192.168.10.110", SIP_GW_NAME="sip-gw.example.de")
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
import db


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


# Kein Modul greift noch an der Datenbank vorbei auf die Dateien zu (nur der Recorder bekommt seine weiter)
src = sorted(p for p in Path(ROOT).glob("*.py") if p.name != "db.py")
hits = [f"{p.name}: {n}" for p in src for n in db.NAMEN if f'"{n}.json"' in p.read_text()]
check(hits == ["recording.py: telrise-recording", "redundanz.py: telrise-recording"], f"kein Modul liest die JSON-Dateien noch direkt: {hits}")

cfg = Path(tempfile.gettempdir()) / "telrise-demo-vm" / "config"
cfg.mkdir(parents=True)
PHONE = "SEP00AABB445566.cnf.xml"
alt = {
    "telrise-acme": {"domains": ["gw.marke.example"], "provider": "allinkl", "env": {"ALL_INKL_LOGIN": "w-marke"}, "email": "",
                 "resolver": "1.1.1.1:53", "staging": False, "auto": False},
    "telrise-apps": {"fax": [{"id": "f1", "number": "900", "name": "Fax-Marke", "email": ""}], "ivrs": []},
    "telrise-conf": {"rooms": [{"id": 7, "number": "901", "name": "Konferenz-Marke"}]},
    "telrise-jitsi": {"host": "jitsi.marke.example", "rooms": [{"number": "902", "room": "raummarke"}]},
    "telrise-phoneapp": {"token": "token-marke", "exec_user": "telrise", "exec_password": "Aa1marke"},
    "telrise-phoneapp-creds": {"CSF21": {"username": "csf21", "password": "creds-marke", "set": ""}},
    "telrise-phoneapp-mobile": {"MOBmarke": {"number": "21", "password": "x"}},
    "telrise-queues": {"queues": [], "music": [{"id": "m1", "name": "Musik-Marke", "files": []}]},
    "telrise-recording": {"retention_days": 77},
    "telrise-sharedline": {"enabled": False},
    "telrise-sharedline-apps": {},
    "telrise-users": {"users": {"marke@example.de": {"numbers": ["21"]}}, "seen": {}},
    "telrise-voicemail": {"pilot": "8123", "maxsecs": 99, "maxmsg": 50, "skip_pin": True, "mailboxes": {}},
    "phonebook": {"entries": [{"id": "e1", "number": "0691234567", "name": "Telefonbuch-Marke", "source": "manual"}]},
    "phonecfg": {PHONE: []},
}
check(set(alt) == set(db.NAMEN), "Test kennt alle Namen")
for n, v in alt.items():
    (cfg / f"{n}.json").write_text(json.dumps(v))
vorher = {n: (cfg / f"{n}.json").read_bytes() for n in alt}

import telrise
app = telrise.create_app(telrise.DemoRouter())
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
HX = {"X-Telrise-Request": "1"}
for name, r, ok in (
        ("telrise-users", c.put("/api/users/neu@example.de", json={"numbers": ["22"]}, headers=HX),
         lambda v: "neu@example.de" in v["users"] and "marke@example.de" in v["users"]),
        ("telrise-voicemail", c.put("/api/voicemail/settings", json={"pilot": "8123", "maxsecs": 120, "maxmsg": 50}, headers=HX),
         lambda v: v["maxsecs"] == 120 and v["pilot"] == "8123"),
        ("phonebook", c.put("/api/phonebook/settings", json={"collect": False}, headers=HX),
         lambda v: v["settings"]["collect"] is False and v["entries"][0]["name"] == "Telefonbuch-Marke"),
        ("telrise-queues", c.put("/api/queues/music/m1", json={"name": "Neue Musik"}, headers=HX),
         lambda v: v["music"][0]["name"] == "Neue Musik"),
        ("telrise-phoneapp-mobile", c.post("/api/phoneapp/mobiles/MOBmarke/password", json={}, headers=HX),
         lambda v: v["MOBmarke"]["password"] != "x" and v["MOBmarke"]["number"] == "21"),
        ("telrise-sharedline", c.post("/api/sharedline", json={"enabled": True}, headers=HX), lambda v: v["enabled"] is True),
):
    check(r.status_code == 200 and ok(D.get(name, {})), f"{name}: Änderung in der Datenbank {r.get_json()}")
app.config["PHONEAPP_CREDS"]("CSF22", "csf22", "neu")
check(set(D.get("telrise-phoneapp-creds", {})) == {"CSF21", "CSF22"}, "telrise-phoneapp-creds: Änderung in der Datenbank")
check([n for n in alt if n != "telrise-recording" and (cfg / f"{n}.json").read_bytes() != vorher[n]] == [],
      "alte JSON-Dateien byteweise unverändert")

# Der Recorder-Container liest seine Datei weiter
s = c.get("/api/recording").get_json()["settings"]
r = c.put("/api/recording/settings", json={**s, "retention_days": 55}, headers=HX)
check(r.status_code == 200 and D.get("telrise-recording", {})["retention_days"] == 55
      and json.loads((cfg / "telrise-recording.json").read_text()) == D.get("telrise-recording", {}),
      f"telrise-recording in Datenbank und Datei {r.get_json()}")
check((cfg / "extensions_rec.conf").exists() and (cfg / "queues.conf").exists() and (cfg / "mailboxes.conf").exists(),
      "Dateien für Asterisk werden weiter geschrieben")
print("alles ok")
