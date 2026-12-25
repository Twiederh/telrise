"""Rufumleitung aus den Apps (/client/v1/umleitung). Start: tests/run.sh test_umleitung_app"""
import contextlib, io, os, sys, tempfile
d = tempfile.mkdtemp()
os.environ.update(ANLAGE="asterisk", TELRISE_ANMELDUNG="offen", TELRISE_DEMO="", VM_CONFIG_DIR=d + "/cfg", PHONEAPP_DATA_DIR=d + "/push",
                  VM_SPOOL_DIR=d + "/spool", VM_HOST_IP="192.168.10.110", SIP_DOMAIN="anlage.test", VM_AMI_SECRET="probe",
                  SIP_GW_NAME="", CISCO_DIR=d + "/cisco", TZ="Europe/Berlin")
os.environ.pop("CME_HOST", None)
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import anlage_asterisk
import telrise


class Ami:
    def command(self, cmd):
        return ""


anlage_asterisk.ami_verbindung = lambda: Ami()
anlage_asterisk.Halten.start = lambda self: None
with contextlib.redirect_stdout(io.StringIO()):
    app = telrise.create_app(type("R", (anlage_asterisk.KeineCme,), {})())
c, db = app.test_client(), app.config["ANLAGE"].db


def api(methode, url, soll=200, **kw):
    r = getattr(c, methode)(url, **kw)
    assert r.status_code == soll, (methode, url, r.status_code, r.get_data(as_text=True)[:300])
    return r.get_json()


sid = api("get", "/api/anlage")["standorte"][0]["id"]
for n in ("21", "22"):
    api("put", f"/api/anlage/anschluss/{n}", json={"neu": True, "name": f"Name {n}", "standort": sid})
db.put("telrise-phoneapp-mobile", {"Handy": {"number": "21", "password": "x", "art": "app"}})
api("get", "/api/phoneapp")
token = db.get("telrise-phoneapp", {})["token"]
H = {"Authorization": "Bearer " + token}
U = "/client/v1/umleitung"


def setzen(ziel, soll=200, art="immer", **kw):
    return api("put", U, soll, headers=H, json={"ext": "21", "device": "Handy", art: ziel, **kw})


api("get", U + "?ext=21", 401)
j = api("get", U + "?ext=21", headers=H)
assert (j["immer"], j["ki"], j["voicemail"], j["assistenz"]) == ("", False, False, False), j
j = setzen("22")
assert j["immer"] == "22" and j["immer_name"] == "Name 22", j
api("put", "/api/umleitung/21", json={"besetzt": "22"})
assert setzen("")["immer"] == "" and db.get("rufumleitung", {})["21"]["besetzt"] == "22", "nur das Geschickte ändert sich"
assert "Notruf" in setzen("112", 400)["error"]
assert setzen("ki", 400, sprache="en")["error"] == "The AI assistant is switched off."
assert j["assistenten"] == [], j
api("put", "/api/assistenz/21", json={"personen": ["22"], "aus": ["22"]})
j = setzen("assistenz")
assert (j["immer"], j["assistenten"]) == ("assistenz", [{"nummer": "22", "name": "Name 22", "an": True}]), ("ohne KI gehen die Personen an", j)
setzen("22", 400, art="assistent_aus")          # sonst nähme niemand an
setzen("99", 400, art="assistent_an")
db.put("ki-empfang", {"an": True, "personen": []})
j = setzen("ki", art="assistent_an")
assert [a["an"] for a in j["assistenten"]] == [True, True], j
assert [a["an"] for a in setzen("22", art="assistent_aus")["assistenten"]] == [True, False]
api("put", "/api/assistenz/21", json={"ki": False, "aus": []})
setzen("")
j = setzen("ki")                                 # Apps bis Build 1366
assert j["immer"] == "assistenz" and j["assistenten"][0]["an"], j
setzen("")
db.put("ki-empfang", {})
assert "56" in setzen("56", 400, sprache="en")["error"]
print(setzen("56", 400, sprache="en")["error"])
setzen("22", 400, device="")
setzen("22", 400, ext="22")
api("put", U, 400, headers=H, json={"ext": "21", "device": "Handy"})
# nach Zeit, abgeglichen mit der Benutzerseite bzw. Verwaltung (derselbe Stand)
api("put", "/api/umleitung/21", json={"sekunden": 35, "besetzt": ""})
j = api("get", U + "?ext=21", headers=H)
assert j["sekunden"] == 35 and j["keine"] == "", ("die Zeit bleibt ohne Ziel", j)
j = setzen("22", art="keine")
assert (j["keine"], j["keine_name"], j["sekunden"]) == ("22", "Name 22", 35), j
assert setzen(45, art="sekunden")["sekunden"] == 45
a = next(a for a in api("get", "/api/umleitung")["anschluesse"] if a["nummer"] == "21")
assert (a["keine"], a["sekunden"]) == ("22", 45), a
setzen(300, 400, art="sekunden")
setzen("x", 400, art="sekunden")
print("ok")
