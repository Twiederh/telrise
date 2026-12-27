"""Outlook-Add-in (outlook_web.py): Manifest, Schlüssel je Benutzer, Seite ohne Anmeldung, Räume und Reservierung nur mit Schlüssel"""
import os
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["SIP_GW_NAME"] = "sip.example.net"

from flask import Flask  # noqa: E402

import outlook_web as O  # noqa: E402
import reservierung as R  # noqa: E402


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


class Db:
    def __init__(self):
        self.d = {"telrise-users": {"users": {"anna": {"numbers": ["21"]}, "weg": {"numbers": [], "gesperrt": True}}},
                  "telrise-jitsi": {"domain": "jitsi.example.net"}}

    def get(self, k, s=None):
        return self.d.get(k, s)

    def put(self, k, v):
        self.d[k] = v


# ---- Manifest
x = O.manifest("sip.example.net")
w = ET.fromstring(x.encode())
M = "{http://schemas.microsoft.com/office/appforoffice/1.1}"
check([k.tag.removeprefix(M) for k in w][:-1] == ["Id", "Version", "ProviderName", "DefaultLocale", "DisplayName", "Description", "IconUrl",
      "HighResolutionIconUrl", "SupportUrl", "AppDomains", "Hosts", "Requirements", "FormSettings", "Permissions", "Rule",
      "DisableEntityHighlighting"], "Manifest: Reihenfolge der Elemente")
bt = "{http://schemas.microsoft.com/office/officeappbasictypes/1.0}"
for ns in ("http://schemas.microsoft.com/office/mailappversionoverrides", "http://schemas.microsoft.com/office/mailappversionoverrides/1.1"):
    v = next(e for e in w.iter(f"{{{ns}}}VersionOverrides"))
    da = {e.get("id") for e in v.find(f"{{{ns}}}Resources").iter() if e.get("id")}
    noetig = {e.get("resid") for e in v.find(f"{{{ns}}}Hosts").iter() if e.get("resid")}
    check(noetig and noetig <= da, f"Manifest: alle Verweise vorhanden ({ns[-4:]})")
check(all(len(e.get("DefaultValue")) <= 125 for e in w.iter(f"{bt}String")) and "http://sip" not in x, "Manifest: kurze Texte, nur HTTPS")
check(O.manifest("sip.example.net") == x and O.manifest("b.example.net").count("sip.example.net") == 0, "Manifest: Kennung bleibt je Name gleich")

# ---- Routen
db = Db()
an = SimpleNamespace(db=db, ami=None, daten=lambda: SimpleNamespace(anschluesse=[{"nummer": "21", "name": "Anna"}], rufnummern=[],
    konferenzen=[{"id": 1, "number": "300", "name": "Geheim", "pin": "4711"}, {"id": 2, "number": "301", "name": "Offen", "pin": ""}]))
app = Flask(__name__, static_folder=None)
ich = {"key": "anna", "admin": False}
app.config["AUTH"] = {"whoami": lambda: ich}
res = R.Reservierungen(an)
O.register(app, an, res, demo=True)
c = app.test_client()
P = O.PFAD

for name in O.DATEIEN:
    a = c.get(P + name)
    check(a.status_code == 200 and a.headers["Content-Security-Policy"].startswith("frame-ancestors ") and len(a.data) > 500, f"Seite: {name or '/'}")
check(c.get(P + "seite.html").status_code == 404 and c.get(P + "..%2foutlook.js").status_code == 404, "andere Dateien nicht")
check(c.get(P + "raeume").status_code == 401 and c.post(P + "reservierung", json={"raum": "301"}).status_code == 401, "ohne Schlüssel 401")

j = c.post("/api/outlook", json={}).get_json()
s = {"Authorization": f"Bearer {j['neu']}"}
check(j["name"] == "sip.example.net" and len(j["verbindungen"]) == 1 and j["neu"] not in str(db.d), "Schlüssel: nur sha256 gespeichert")
check("neu" not in c.get("/api/outlook").get_json(), "Schlüssel: nur einmal sichtbar")
r = c.get(P + "raeume", headers=s).get_json()
check(r["jitsi"] == "https://jitsi.example.net" and r["raeume"] == [{"art": "audio", "nummer": "301", "name": "Offen"}], "nur freigegebene Räume")
r = c.post(P + "reservierung", headers=s, json={"raum": "301"}).get_json()
check("telrise-konferenz:" in r["text"] and r["ort"] in r["text"].replace("Im Haus:", "Telefon"), f"Einladung {r}")
check(res.dok()["liste"][0]["von"] == "anna" and not res.dok()["liste"][0]["beginn"], "offene Reservierung des Benutzers")
for falsch in ({"raum": "300"}, {}, [1]):
    check(c.post(P + "reservierung", headers=s, json=falsch).status_code == 400, f"abgelehnt: {falsch}")
check(c.get(P + "raeume", headers={"Authorization": f"Basic {j['neu']}"}).status_code == 401, "nur Bearer")

db.d["videokonferenz"] = {"raeume": [{"number": "700", "name": "Bild", "adresse": "", "domain": "", "webinar": {"an": True, "gast": "g", "praesentatoren": []}}]}
check({"art": "video", "nummer": "700", "name": "Bild", "webinar": True} in c.get(P + "raeume", headers=s).get_json()["raeume"], "Webinar als eigener Typ")
r = c.post(P + "reservierung", headers=s, json={"raum": "700", "titel": "T", "ich": {"name": "Anna A.", "mail": "anna@example.net"}}).get_json()
check(r["moderatoren"][0]["mail"] == "anna@example.net" and r["moderatoren"][0]["link"] not in r["text"], "Webinar: Einladender ist Moderator")
q = f"{P}reservierung/{r['id']}/moderatoren"
check(c.get(q).status_code == 401 and c.get(q, headers=s).get_json()["moderatoren"] == r["moderatoren"], "Moderatoren nur mit Schlüssel")
check(len(c.put(q, headers=s, json={"moderatoren": [{"name": "B", "mail": "b@example.net"}]}).get_json()["moderatoren"]) == 2
      and c.put(q, headers=s, json={"moderatoren": [{"mail": "x"}]}).status_code == 400
      and c.put(f"{P}reservierung/{'0' * 16}/moderatoren", headers=s, json={"moderatoren": []}).status_code == 400, "Co-Moderator setzen")

kid = j["verbindungen"][0]["id"]
ich = {"key": "bernd", "admin": False}
check(c.post("/api/outlook", json={}).status_code == 400, "Benutzer ohne Nummer bekommt keinen Schlüssel")
check(c.delete(f"/api/outlook/{kid}").status_code == 404 and not c.get("/api/outlook").get_json()["verbindungen"], "fremde Schlüssel unsichtbar")
db.d["telrise-users"]["users"]["anna"]["gesperrt"] = True
check(c.get(P + "raeume", headers=s).status_code == 401, "gesperrter Benutzer: Schlüssel gilt nicht")
del db.d["telrise-users"]["users"]["anna"]
check(c.get(P + "raeume", headers=s).status_code == 401, "gelöschter Benutzer: Schlüssel gilt nicht")
ich = {"key": "admin", "admin": True}
for _ in range(O.HOECHSTENS):
    j = c.post("/api/outlook", json={}).get_json()
check(c.post("/api/outlook", json={}).status_code == 400, "Höchstzahl")
s = {"Authorization": f"Bearer {j['neu']}"}
check(c.get(P + "raeume", headers=s).status_code == 200, "Administrator ohne Eintrag")
check(len(c.delete(f"/api/outlook/{j['verbindungen'][-1]['id']}").get_json()["verbindungen"]) == O.HOECHSTENS - 1
      and c.get(P + "raeume", headers=s).status_code == 401, "Trennen")
a = c.get("/api/outlook/manifest.xml")
check(a.status_code == 200 and a.data.decode() == x and "telrise-outlook.xml" in a.headers["Content-Disposition"], "Manifest herunterladen")
os.environ["SIP_GW_NAME"] = ""
check(c.get("/api/outlook/manifest.xml").status_code == 400, "ohne Namen kein Manifest")
print("alle ok")
