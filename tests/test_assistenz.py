"""Assistenz (assistenz.py): Personen, KI-Assistent oder beides nehmen Anrufe eines Anschlusses an, ausgewählte Nummern kommen durch.
Start: tests/run.sh test_assistenz"""
import contextlib, io, os, re, sys, tempfile
from pathlib import Path
d = tempfile.mkdtemp()
os.environ.update(ANLAGE="asterisk", TELRISE_ANMELDUNG="offen", TELRISE_DEMO="", VM_CONFIG_DIR=d + "/cfg", PHONEAPP_DATA_DIR=d + "/push",
                  VM_SPOOL_DIR=d + "/spool", VM_HOST_IP="192.168.10.110", SIP_DOMAIN="anlage.test", VM_AMI_SECRET="probe",
                  SIP_GW_NAME="", CISCO_DIR=d + "/cisco", TZ="Europe/Berlin")
os.environ.pop("CME_HOST", None)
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
with contextlib.redirect_stdout(io.StringIO()):
    app = telrise.create_app(type("R", (anlage_asterisk.KeineCme,), {})())
c, db = app.test_client(), app.config["ANLAGE"].db


def api(methode, url, soll=200, **kw):
    r = getattr(c, methode)(url, **kw)
    assert r.status_code == soll, (methode, url, r.status_code, r.get_data(as_text=True)[:300])
    return r.get_json()


def wp(kontext=None):
    t = (Path(d) / "cfg" / "extensions_anlage.conf").read_text()
    if kontext is None:
        return t
    m = re.search(rf"^\[{re.escape(kontext)}\]\n(.*?)(?=^\[|\Z)", t, re.M | re.S)
    return m.group(1) if m else ""


def ext(nr):
    m = re.search(rf"^exten => {nr},1,.*?(?=^exten|\Z)", wp("von-geraet"), re.M | re.S)
    return m.group(0)


sid = api("get", "/api/anlage")["standorte"][0]["id"]
api("put", f"/api/anlage/standort/{sid}", json={"name": "Zentrale", "vorwahl": "69"})
for n, name in (("21", "Chef"), ("22", "Petra"), ("23", "Eva")):
    api("put", f"/api/anlage/anschluss/{n}", json={"neu": True, "name": name, "standort": sid})
vorher = wp()

# --- ohne Auswahl: kein Umleitungsziel, Wählplan unverändert ---
api("put", "/api/umleitung/21", 400, json={"immer": "assistenz"})
check(api("get", "/api/umleitung")["assistenz"] == [] and wp() == vorher, "ohne Assistenz wie vorher")

# --- Prüfungen ---
for b in ({"personen": ["21"]}, {"personen": ["99"]}, {"ki": True}, {"personen": ["22"], "sekunden": 2},
          {"durch": [{"nummer": "110"}]}, {"durch": [{"nummer": "99"}]}, {"durch": [{"nummer": "0170 1234567"}, {"nummer": "+491701234567"}]}):
    api("put", "/api/assistenz/21", 400, json=b)

# --- nur Personen ---
j = api("put", "/api/assistenz/21", json={"personen": ["22", "23"], "sekunden": 15, "durch": [{"nummer": "0170 1234567", "name": "Oma"}]})
check(j["durch"] == [{"nummer": "+491701234567", "name": "Oma"}], "Nummer mit Landesvorwahl gespeichert")
check(wp() == vorher and api("get", "/api/umleitung")["assistenz"] == ["21"], "erst mit der Umleitung wirksam")
api("put", "/api/umleitung/21", json={"immer": "assistenz"})
e = ext("21")
check("Dial(PJSIP/22@kamailio&PJSIP/23@kamailio,15,${WAHLOPTION}rb(assistenz-geraet^21^1(${GERAET})))" in e, "Personen klingeln")
check("Goto(um-aus)" in e and "ki-empfang" not in e, "danach Postfach, keine KI")
check(e.index("DIALPLAN_EXISTS(assistenz-21,") < e.index("?um-immer)") and '"${ASSISTENZ}" = "21"]?ruf' in e, "Durchbruch und Weitergeben vor der Umleitung")
check(all(f"exten => x{n},1" in wp("assistenz-21") for n in ("+491701234567", "22", "23")) and "Chef: " in wp("assistenz-geraet"), "Liste und Anzeige")
check(api("get", "/api/assistenz")["anschluesse"][0]["umleitung"] == ["immer"], "Stand")
api("put", "/api/assistenz/21", 400, json={"personen": []})

# --- Personen und KI, nur KI ---
db.put("ki-empfang", {"an": True, "personen": [{"name": "Chef", "anschluss": "21"}], "rueckfall_person": "Chef"})
api("put", "/api/assistenz/21", json={"ki": True})
e = ext("21")
check(e.index("PJSIP/22@") < e.index("KI_UMGELEITET=21") and "Goto(um-aus)" not in e, "erst Personen, dann KI")
check(app.config["KI"].einstellung()["personen"][0]["durch"][0]["nummer"] == "+491701234567" and "durch" not in api("get", "/api/ki")["personen"][0], "KI kennt die Durchbruch-Liste")
api("put", "/api/assistenz/21", json={"personen": []})
check("KI_UMGELEITET=21" in ext("21") and "assistenz-geraet" not in wp(), "nur KI")
api("put", "/api/umleitung/21", json={"immer": "ki"})
check("exten => x+491701234567,1" in wp("assistenz-21") and '"${ASSISTENZ}"' not in ext("21"), "Durchbruch auch bei Umleitung auf den KI-Assistenten")

# --- besetzt und keine, KI aus ---
api("put", "/api/assistenz/21", json={"personen": ["22"]})
api("put", "/api/umleitung/21", json={"immer": "", "besetzt": "assistenz", "keine": "assistenz"})
check("um-besetzt),Set(ASSISTENZ=21)" in ext("21") and "um-keine),Set(ASSISTENZ=21)" in ext("21") and not wp("assistenz-21"), "besetzt und keine Antwort")
db.put("ki-empfang", {**db.get("ki-empfang", {}), "an": False}); app.config["ANLAGE"].schreiben()
check("ki-empfang" not in ext("21") and "PJSIP/22@" in ext("21"), "KI aus: nur Personen")

# --- Benutzer ---
api("put", "/api/assistenz", json={"benutzer": False})
check(api("get", "/api/assistenz/mein")["anschluesse"] == [], "ausgeblendet")
api("put", "/api/assistenz/mein/21", 400, json={"sekunden": 30})
api("put", "/api/assistenz", json={"benutzer": True})
api("put", "/api/assistenz/mein/21", json={"sekunden": 30})
check(api("get", "/api/assistenz")["anschluesse"][0]["sekunden"] == 30, "Benutzer ändert")

# --- umnummerieren und löschen ---
api("put", "/api/anlage/anschluss/22", json={"name": "Petra", "standort": sid, "nummer": "72"})
check(api("get", "/api/assistenz")["anschluesse"][0]["personen"] == ["72"] and "PJSIP/72@" in ext("21"), "neue Nummer der Assistenz")
api("delete", "/api/anlage/anschluss/72")
check(api("get", "/api/assistenz")["anschluesse"][0]["personen"] == [] and "PJSIP/72@" not in wp(), "gelöscht: Anschluss klingelt normal")
print("ok")
