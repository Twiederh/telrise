"""Fax-API (fax_api.py): Schlüssel je Benutzer, nur eigene Nummern, Senden und Stand der Aufträge"""
import io
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["SIP_GW_NAME"] = "sip.example.net"

from flask import Flask  # noqa: E402

import fax_anlage  # noqa: E402
import fax_api as F  # noqa: E402


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


class Db:
    def __init__(self):
        self.d = {"telrise-users": {"users": {"anna": {"numbers": ["21", "8100", "8101"]}, "bernd": {"numbers": ["8200"]}}}}

    def get(self, k, s=None):
        return self.d.get(k, s)

    def put(self, k, v):
        self.d[k] = v


class Ami:
    aktionen: list = []

    def run(self, a):
        self.aktionen.append(a)
        return [{"Response": "Success"}]


d = Path(tempfile.mkdtemp())
daten = SimpleNamespace(anschluesse=[{"nummer": "21", "name": "Anna", "abgehend": "+4930121"}, {"nummer": "22", "name": "Bernd", "abgehend": "+4930122"}],
                        faxe=[{"nummer": "8100", "name": "Büro", "abgehend": "+49308100"}, {"nummer": "8101", "name": "Stumm", "abgehend": None},
                              {"nummer": "8200", "name": "Lager", "abgehend": "+49308200"}])
db, ami = Db(), Ami()
an = SimpleNamespace(db=db, ami=ami, spool=d, daten=lambda: daten)
app = Flask(__name__, static_folder=None)
ich = {"key": "anna", "admin": False}
app.config["AUTH"] = {"whoami": lambda: ich}
fax_anlage.register(app, an, False)
F.register(app, an)
c, P = app.test_client(), F.PFAD

for m, w in (("get", "senders"), ("post", "send"), ("get", "jobs"), ("get", "jobs/20260101000000abcdef")):
    check(getattr(c, m)(P + w).status_code == 401, f"ohne Schlüssel 401: {w}")
j = c.post("/api/fax-api", json={}).get_json()
adresse, klar = j["neu"].split("#")
check(adresse == "https://sip.example.net" and klar.startswith("tfax_") and klar not in str(db.d), "Schlüssel mit Adresse, gespeichert nur sha256")
check("neu" not in c.get("/api/fax-api").get_json() and "outlook" not in db.d, "nur einmal sichtbar, eigenes Dokument")
s = {"Authorization": f"Bearer {klar}"}
r = c.get(P + "senders", headers=s).get_json()["senders"]
check(r == [{"number": "8100", "name": "Büro", "kind": "fax", "caller_id": "+49308100"}, {"number": "21", "name": "Anna", "kind": "phone", "caller_id": "+4930121"}],
      f"eigene Absender, Fax zuerst, ohne Rufnummer nach draußen keine: {r}")

pdf = d / "probe.pdf"
subprocess.run(["gs", "-q", "-sDEVICE=pdfwrite", "-o", str(pdf), "-c", "showpage"], check=True)


def senden(von, an_="+49 30 / 123-45", inhalt=None):
    return c.post(P + "send", headers=s, data={"to": an_, "from": von, "header": "Büro", "file": (io.BytesIO(inhalt or pdf.read_bytes()), "brief.pdf")},
                  content_type="multipart/form-data")


for von in ("8200", "22", "8101", ""):
    check(senden(von).status_code == 403 and not ami.aktionen, f"fremder oder stummer Absender {von!r}: 403, kein Anruf")
check(senden("8100", "abc").status_code == 400 and senden("8100", inhalt=b"kein pdf").status_code == 400 and not ami.aktionen, "Ziel oder PDF ungültig: 400")
r = senden("8100").get_json()
job = r["job"]
check(job["status"] == "sending" and job["to"] == "+493012345" and job["pages"] == 1 and "Local/+493012345@fax-raus/n" == ami.aktionen[-1]["Channel"], f"gesendet: {r}")
check(c.get(P + f"jobs/{job['id']}", headers=s).get_json()["job"]["status"] == "sending", "Stand: sending")
(d / "fax/out" / f"{job['id']}.result").write_text("SUCCESS|1||GEGENSTELLE\n")
r = c.get(P + f"jobs/{job['id']}", headers=s).get_json()["job"]
check(r["status"] == "sent" and r["pages_sent"] == 1 and r["finished"] > 0, f"Stand: sent {r}")
job2 = senden("21").get_json()["job"]
(d / "fax/out" / f"{job2['id']}.result").write_text("REASON_5|||\n")
r = c.get(P + f"jobs/{job2['id']}", headers=s).get_json()["job"]
check(r["status"] == "failed" and r["error"] == "besetzt", "Stand: failed mit Grund")
check({x["id"] for x in c.get(P + "jobs", headers=s).get_json()["jobs"]} == {job["id"], job2["id"]}, "Liste der Aufträge")

ich = {"key": "bernd", "admin": False}
b = {"Authorization": "Bearer " + c.post("/api/fax-api", json={}).get_json()["neu"].split("#")[1]}
check(c.get(P + f"jobs/{job['id']}", headers=b).status_code == 404 and not c.get(P + "jobs", headers=b).get_json()["jobs"], "fremde Aufträge unsichtbar")
check(c.get(P + "jobs/x", headers=b).status_code == 404, "unbekannter Auftrag 404")
check(c.delete(f"/api/fax-api/{j['verbindungen'][0]['id']}").status_code == 404, "fremder Schlüssel nicht trennbar")
db.d["telrise-users"]["users"]["anna"]["numbers"] = ["21"]
check(senden("8100").status_code == 403, "entzogene Nummer wirkt sofort")
db.d["telrise-users"]["users"]["anna"]["gesperrt"] = True
check(c.get(P + "senders", headers=s).status_code == 401, "gesperrter Benutzer: 401")
db.d["module"] = {"aus": ["fax"]}
check(c.get(P + "senders", headers=b).status_code == 404, "Modul Fax aus: 404")
print("alle ok")
