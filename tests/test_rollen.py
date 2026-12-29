"""Drei Stufen: Benutzer, Verwalter (alles außer Updates und Rollen), Administrator. Start: tests/run.sh test_rollen"""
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
c = app.test_client()
offen = app.config["AUTH"]["whoami"]


def als(key=None, rolle="benutzer"):
    app.config["AUTH"]["whoami"] = offen if key is None else lambda: {
        "admin": rolle != "benutzer", "rolle": rolle, "key": key, "name": key, "email": key, "provider": "x"}


def api(methode, url, soll=200, **kw):
    r = getattr(c, methode)(url, **kw)
    assert r.status_code == soll, (methode, url, r.status_code, r.get_data(as_text=True)[:300])
    return r.get_json()


A, V = "a@example.de", "v@example.de"
assert offen()["rolle"] == "admin"
api("put", f"/api/users/{A}", json={"numbers": []})
assert not app.config["VERWALTER"](V)
api("put", f"/api/users/{V}/rolle", json={"rolle": "verwalter"})         # auch vorab, ohne Anmeldung
assert app.config["VERWALTER"](V) and not app.config["VERWALTER"](A)
u = {x["key"]: x for x in api("get", "/api/users")["users"]}
assert u[V]["rolle"] == "verwalter" and u[V]["verwalter"], u[V]
api("put", f"/api/users/{V}", json={"numbers": []})                       # Speichern der Nummern nimmt die Rolle nicht weg
assert app.config["VERWALTER"](V)
api("put", f"/api/users/{V}/rolle", 400, json={"rolle": "admin"})

als(V, "verwalter")                     # Verwalter: alles außer Updates und Rollen
assert api("get", "/api/user")["user"]["rolle"] == "verwalter"
api("get", "/api/users")
api("get", "/api/anlage")
for pfad in ("/api/dienste/update", "/api/dienste/zurueck", "/api/dienste/einspielen", "/api/dienste/partner/update"):
    assert "Verwalter" in api("post", pfad, 403, json={})["error"], pfad
api("put", f"/api/users/{A}/rolle", 403, json={"rolle": "verwalter"})
api("put", f"/api/users/{V}/rolle", 403, json={"rolle": "benutzer"})
with app.test_request_context("/"):
    assert app.config["NUR_ADMIN"]() is not None

als(A)                                  # Benutzer: nur die eigene Seite
api("get", "/api/users", 403)
api("post", "/api/dienste/update", 403, json={})
api("put", f"/api/users/{A}/rolle", 403, json={"rolle": "verwalter"})

als()
with app.test_request_context("/"):
    assert app.config["NUR_ADMIN"]() is None
api("put", f"/api/users/{V}/rolle", json={"rolle": "benutzer"})
assert not app.config["VERWALTER"](V)
print("ok")
