"""Benutzervorlagen: welche Leistungsmerkmale die Benutzerseite zeigt. Start: tests/run.sh test_benutzervorlagen"""
import contextlib, io, os, re, sys, tempfile
d = tempfile.mkdtemp()
os.environ.update(ANLAGE="asterisk", TELRISE_ANMELDUNG="offen", TELRISE_DEMO="", VM_CONFIG_DIR=d + "/cfg", PHONEAPP_DATA_DIR=d + "/push",
                  VM_SPOOL_DIR=d + "/spool", VM_HOST_IP="192.168.10.110", SIP_DOMAIN="anlage.test", VM_AMI_SECRET="probe",
                  SIP_GW_NAME="", CISCO_DIR=d + "/cisco", TZ="Europe/Berlin")
os.environ.pop("CME_HOST", None)
WURZEL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, WURZEL)
import anlage_asterisk
import portal
import telrise


class Ami:
    def command(self, cmd):
        return ""


anlage_asterisk.ami_verbindung = lambda: Ami()
anlage_asterisk.Halten.start = lambda self: None
with contextlib.redirect_stdout(io.StringIO()):
    app = telrise.create_app(type("R", (anlage_asterisk.KeineCme,), {})())
c, db = app.test_client(), app.config["ANLAGE"].db
admin = app.config["AUTH"]["whoami"]


def als(key=None, admin_=False):
    app.config["AUTH"]["whoami"] = admin if key is None else lambda: {"admin": admin_, "key": key, "name": key, "email": key, "provider": "x"}


def api(methode, url, soll=200, **kw):
    r = getattr(c, methode)(url, **kw)
    assert r.status_code == soll, (methode, url, r.status_code, r.get_data(as_text=True)[:300])
    return r.get_json()


# jede Karte in user.html ist wählbar oder fest, jedes Merkmal hat seine Karte
html = open(os.path.join(WURZEL, "static", "user.html"), encoding="utf-8").read()
karten = set(re.findall(r'<section class="card" id="([^"]+)"', html))
assert karten - {m[1] for m in portal.MERKMALE.values()} == {"u-none", "u-vm", "u-um", "u-ve"}, karten
assert {m[1] for m in portal.MERKMALE.values()} <= karten

sid = api("get", "/api/anlage")["standorte"][0]["id"]
api("put", "/api/anlage/anschluss/21", json={"neu": True, "name": "Name 21", "standort": sid})
A, B = "a@example.de", "b@example.de"
for k in (A, B):
    api("put", f"/api/users/{k}", json={"numbers": ["21"]})
V = "/api/benutzervorlagen"
FREI = {"praesenz": "/api/praesenz/mein", "ki": "/api/ki/mein", "assistenz": "/api/assistenz/mein",
        "reservierung": "/api/reservierung", "buch": "/api/eigen/telefonbuch"}

als(A)                                  # ohne Vorlage: alles wie bisher
assert api("get", "/api/user")["ausgeblendet"] == []
assert "display:none!important" not in c.get("/me").get_data(as_text=True)
for u in FREI.values():
    api("get", u)
api("post", V, 403, json={"name": "x", "merkmale": []})

als()
api("post", V, 400, json={"name": "", "merkmale": []})
api("post", V, 400, json={"name": "x", "merkmale": ["gibtsnicht"]})
eng = api("post", V, json={"name": "Nur Präsenz", "merkmale": ["besetztanzeige"]})["id"]
api("post", V, 400, json={"name": "nur präsenz", "merkmale": []})
api("put", f"/api/users/{A}/vorlage", json={"vorlage": eng})
api("put", f"/api/users/{A}/vorlage", 400, json={"vorlage": "fehlt"})
api("put", f"/api/users/{A}", json={"numbers": ["21"]})         # Nummern ändern lässt die Vorlage stehen
u = {x["key"]: x for x in api("get", "/api/users")["users"]}
assert u[A]["vorlage"] == eng and u[B]["vorlage"] == ""

als(A)
j = api("get", "/api/user")
assert "besetztanzeige" not in j["ausgeblendet"] and len(j["ausgeblendet"]) == len(portal.MERKMALE) - 1
assert j["phonebook"] == [] and "eigenbuch" not in j and "medien" not in j and not j["fax"]["enabled"]
seite = c.get("/me").get_data(as_text=True)
stil = re.search(r"<style>([^<]*)\{display:none!important\}</style>", seite).group(1)
assert "#u-assistenz" in stil and "#u-bz" not in stil and "#u-vm" not in stil and "#u-um" not in stil
for k, url in FREI.items():
    api("get", url, 200 if k == "praesenz" else 403)
api("get", "/api/umleitung/mein")       # immer dabei

als(B)                                  # Standard gilt für alle ohne eigene Vorlage, außer für Administratoren
api("get", FREI["ki"])
als()
zu = api("post", V, json={"name": "Alles zu", "merkmale": [], "standard": True})["id"]
als(B)
api("get", FREI["ki"], 403)
api("get", FREI["praesenz"], 403)
als(B, True)
assert api("get", "/api/user")["ausgeblendet"] == []
als()
api("put", f"{V}/{eng}", json={"name": "Präsenz und KI", "merkmale": ["assistenz", "besetztanzeige"], "standard": True})
assert [v["name"] for v in api("get", "/api/users")["vorlagen"] if v["standard"]] == ["Präsenz und KI"]
als(B)
api("get", FREI["ki"])
db.put("phonebook", {**db.get("phonebook", {}), "entries": [{"id": "a", "number": "+491701234567", "name": "Kunde"}]})
assert api("get", "/api/assistenz/buch")["buch"] == []          # Telefonbuch ausgeblendet: auch keine Vorschläge
als()
assert api("get", "/api/assistenz/buch")["buch"]

als()
api("delete", f"{V}/{eng}", 400)        # A benutzt sie
api("put", f"/api/users/{A}/vorlage", json={"vorlage": ""})
api("delete", f"{V}/{eng}")
api("delete", f"{V}/{zu}")
api("post", V, json={"name": "Rest", "merkmale": []})
api("put", "/api/users/niemand@example.de/vorlage", 400, json={"vorlage": ""})
print("ok")
