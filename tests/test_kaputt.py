"""Umstieg mit kaputten JSON-Dateien, ganze App außerhalb der Demo (Router und Asterisk als Attrappe):
nichts wird mit Vorgaben überschrieben, nach der Reparatur werden die Dateien übernommen. Start: tests/run.sh test_kaputt"""
import json, os, subprocess, sys, tempfile, time
from pathlib import Path
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


GUT = {
    "telrise-voicemail": {"pilot": "8123", "maxsecs": 99, "maxmsg": 50, "skip_pin": True,
                      "mailboxes": {"101": {"pin": "4711", "timeout": 20, "busy": True}}},
    "telrise-apps": {"fax": [{"id": "f1", "number": "900", "name": "Fax", "email": "x@example.de"}], "ivrs": []},
    "telrise-queues": {"queues": [], "music": [{"id": "m1", "name": "Musik", "files": []}]},
    "telrise-recording": {"enabled": False, "mode": "manual"},
    "telrise-phoneapp": {"token": "altes-token", "exec_user": "telrise", "exec_password": "Aa1"},
    "phonebook": {"entries": [{"id": "e1", "number": "0691234567", "name": "Anna", "source": "manual"}]},
    "telrise-users": {"users": {"a@example.de": {"numbers": ["101"]}}, "seen": {}},
    "telrise-conf": {"rooms": [{"id": 7, "number": "901", "name": "Raum"}]},
}

if len(sys.argv) > 1:       # ein Start von telrise im eigenen Prozess
    import telrise, voicemail

    class Ami:
        def __init__(self, *a): pass
        def command(self, *a): return "Asterisk 20 built"
        def __getattr__(self, n): return lambda *a, **k: ""
    voicemail.AMI = Ami

    class Router:           # kein DemoRouter: alle Startpfade wie in echt
        def __init__(self): self.r = telrise.DemoRouter()
        def __getattr__(self, n): return getattr(self.r, n)
    app = telrise.create_app(Router())
    time.sleep(3)
    c = app.test_client()
    import db
    D = db.open_db(Path(os.environ["VM_CONFIG_DIR"]))
    def ruf(m, url, **kw):
        r = getattr(c, m)(url, headers={"X-Telrise-Request": "1"}, **kw)
        return [r.status_code, r.get_json()]
    out = {"vm_speichern": ruf("put", "/api/voicemail/settings", json={"pilot": "8123", "maxsecs": 60, "maxmsg": 9}),
           "vm": ruf("get", "/api/voicemail"), "queues": ruf("get", "/api/queues"), "vmapps": ruf("get", "/api/vmapps"),
           "pb": ruf("put", "/api/phonebook/settings", json={"collect": False}),
           "user": ruf("put", "/api/users/b@example.de", json={"numbers": ["102"]}),
           "users": ruf("get", "/api/users"), "app": ruf("get", "/api/phoneapp"),
           "errors": ruf("get", "/api/status?force=1")[1]["errors"],
           "broken": sorted(D.import_errors), "docs": {n: D.connect().execute(
               "SELECT count(*) FROM dokument WHERE name=?", (n,)).fetchone()[0] for n in GUT}}
    Path(sys.argv[1]).write_text(json.dumps(out))
    os._exit(0)

d = Path(tempfile.mkdtemp())
cfg = d / "cfg"
cfg.mkdir()
env = {**os.environ, "TELRISE_DEMO": "", "VM_CONFIG_DIR": str(cfg), "VM_SPOOL_DIR": str(d / "spool"), "VM_REC_DIR": str(d / "rec"),
       "PHONEAPP_DATA_DIR": str(d / "push"), "CME_HOST": "127.0.0.1", "VM_HOST_IP": "127.0.0.1", "VM_AMI_SECRET": "x"}


def start() -> dict:
    r = subprocess.run([sys.executable, __file__, str(d / "out")], env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout[-1500:] + r.stderr[-3000:]
    return json.loads((d / "out").read_text())


for n, v in GUT.items():
    t = json.dumps(v)
    (cfg / f"{n}.json").write_text(t[:len(t) // 2])
(cfg / "mailboxes.conf").write_text("101 => 4711,Anna\n")
vorher = {p.name: p.read_bytes() for p in cfg.iterdir()}
o = start()
check(o["broken"] == sorted(f"{n}.json" for n in GUT), f"alle kaputten Dateien gemeldet {o['broken']}")
check([n for n, b in vorher.items() if (cfg / n).read_bytes() != b] == [], "kaputte Dateien und mailboxes.conf unverändert")
check(not any(o["docs"].values()), f"keine Vorgaben in der Datenbank {o['docs']}")
check(o["vm_speichern"][0] >= 400 and "telrise-voicemail.json" in o["vm_speichern"][1]["error"], f"Voicemail speichern abgelehnt {o['vm_speichern']}")
check(all(o[k][0] >= 400 for k in ("vm", "queues", "vmapps", "pb", "user", "app")), "kein Tab tut, als wäre er leer und speicherbar")
check(o["users"][0] == 500 and "telrise-apps.json" in o["users"][1]["error"], "Tab Benutzer (Faxnummern) nennt die Datei")
check(all(any(f"{n}.json" in e for e in o["errors"]) for n in GUT), f"Warnung in der Oberfläche {o['errors'][:1]}")

for n, v in GUT.items():
    (cfg / f"{n}.json").write_text(json.dumps(v))
o = start()
check(o["broken"] == [] and all(o["docs"].values()) and o["errors"] == [], f"nach der Reparatur übernommen {o['docs']} {o['errors']}")
check(o["app"][1]["token"] == "altes-token" and o["vm_speichern"][0] == 200
      and "4711" in (cfg / "mailboxes.conf").read_text(), "alter App-Schlüssel gilt, Postfächer da")
check("b@example.de" in json.dumps(o["users"]) and "a@example.de" in json.dumps(o["users"]), "Benutzer da, Speichern geht")
print("alles ok")
