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

# --- nur Personen: reihum ---
j = api("put", "/api/assistenz/21", json={"personen": ["22", "23"], "sekunden": 15, "durch": [{"nummer": "0170 1234567", "name": "Oma"}]})
check(j["durch"] == [{"nummer": "+491701234567", "name": "Oma"}], "Nummer mit Landesvorwahl gespeichert")
check(wp() == vorher and api("get", "/api/umleitung")["assistenz"] == ["21"], "erst mit der Umleitung wirksam")
api("put", "/api/umleitung/21", json={"immer": "assistenz"})
e = ext("21")
check("Set(ASSISTENZ=21)" in e and "Gosub(assistenz-reihum,21,1)" in e and "Goto(um-aus)" in e and "ki-empfang" not in e, "reihum, danach Postfach, keine KI")
check("AS_PERSONEN=22&23)" in wp("assistenz-reihum") and "AS_SEK=15)" in wp("assistenz-reihum") and "> 3600]" in wp("assistenz-reihum"), "Personen, Klingeldauer, Merker")
check(e.index("DIALPLAN_EXISTS(assistenz-21,") < e.index("?um-immer)") and '"${ASSISTENZ}" = "21"]?ruf' in e, "Durchbruch und Weitergeben vor der Umleitung")
check(all(f"exten => x{n},1" in wp("assistenz-21") for n in ("+491701234567", "22", "23")) and "Chef: " in wp("assistenz-geraet"), "Liste und Anzeige")
check(api("get", "/api/assistenz")["anschluesse"][0]["umleitung"] == ["immer"], "Stand")
api("put", "/api/assistenz/21", 400, json={"personen": []})
api("put", "/api/assistenz/21", 400, json={"aus": ["22", "23"]})
api("put", "/api/assistenz/21", 400, json={"ki": True})
api("put", "/api/assistenz/21", json={"aus": ["22"]})
check("AS_PERSONEN=23)" in wp("assistenz-reihum") and "exten => x22,1" in wp("assistenz-21"), "ausgeschaltet: klingelt nicht, kommt aber durch")

# --- mit KI: Sie geht dran und bietet die eingeschalteten Personen an ---
ki = lambda: __import__("ki_regeln").mit_person(app.config["KI"].einstellung(), "21")
db.put("ki-empfang", {"an": True, "personen": [{"name": "C. Hef", "anschluss": "21", "begruessung": "Hallo"}], "rueckfall_person": "C. Hef"})
api("put", "/api/assistenz/21", json={"ki": True})
e = ext("21")
check("KI_UMGELEITET=21" in e and "Set(ASSISTENZ=21)" in e and "assistenz-reihum" not in wp() and "assistenz-geraet" not in wp(), "gleich KI")
check([(p["anschluss"], p.get("alle", False)) for p in ki()["personen"]] == [("21", False), ("23", True)] and ki()["begruessung"] == "Hallo", ki())
check(ki()["liste"][0]["nummer"] == "+491701234567" and "durch" not in api("get", "/api/ki")["personen"][0] and "assistenz" not in api("get", "/api/ki"), "KI kennt die Durchbruch-Liste")
db.put("ki-empfang", {"an": True, "personen": []})
check([p["name"] for p in ki()["personen"]][0] == "Chef" and ki()["liste"][0]["ziel"] == "alle", "auch ohne Eintrag als Person beim KI-Empfang")
api("put", "/api/assistenz/21", json={"ki": False})
check(ki() is None and "assistenz-reihum,21" in ext("21"), "KI aus: reihum")

# --- alte Einstellungen: Ziel ki, zusätzlich erreichbar ---
db.put("assistenz", {}); db.put("rufumleitung", {"21": {"immer": "", "besetzt": "voicemail", "keine": "ki", "sekunden": 25}})
db.put("ki-empfang", {"an": True, "personen": [{"name": "Chef", "anschluss": "21", "weitere": ["22"]}]})
__import__("assistenz").uebernehmen(db)
check(db.get("rufumleitung", {})["21"] == {"immer": "", "besetzt": "voicemail", "keine": "assistenz", "sekunden": 25}, "Ziel übernommen")
check(app.config["ANLAGE"].assistenz.stand("21")["ki"] and app.config["ANLAGE"].assistenz.stand("21")["personen"] == ["22"] and "weitere" not in db.get("ki-empfang", {})["personen"][0], "Personen übernommen")

# --- besetzt und keine, KI aus ---
api("put", "/api/assistenz/21", json={"personen": ["22"]})
api("put", "/api/umleitung/21", json={"immer": "", "besetzt": "assistenz", "keine": "assistenz"})
check("um-besetzt),Set(ASSISTENZ=21)" in ext("21") and "um-keine),Set(ASSISTENZ=21)" in ext("21") and not wp("assistenz-21"), "besetzt und keine Antwort")
db.put("ki-empfang", {**db.get("ki-empfang", {}), "an": False}); app.config["ANLAGE"].schreiben()
check("ki-empfang" not in ext("21") and "AS_PERSONEN=22)" in wp("assistenz-reihum"), "KI-Empfang ganz aus: die Personen")

# --- wann: Rufumleitung gleich mit umstellen ---
um = lambda: {k: v for k, v in next(a for a in api("get", "/api/umleitung")["anschluesse"] if a["nummer"] == "21").items() if k in ("immer", "besetzt", "keine")}
api("put", "/api/assistenz/21", json={"wann": ["keine"]})
check(um() == {"immer": "", "besetzt": "", "keine": "assistenz"}, um())
api("put", "/api/umleitung/21", json={"besetzt": "22"})
api("put", "/api/assistenz/21", json={"wann": ["immer", "keine"]})
check(um() == {"immer": "assistenz", "besetzt": "22", "keine": "assistenz"}, "andere Ziele bleiben")
api("put", "/api/assistenz/21", 400, json={"ki": False, "personen": [], "wann": ["immer"]})
api("put", "/api/assistenz/21", 400, json={"wann": ["nie"]})
api("put", "/api/assistenz/21", json={"ki": False, "aus": ["22", "23"], "wann": []})
check(um() == {"immer": "", "besetzt": "22", "keine": ""}, "alles auf einmal aus")
api("put", "/api/umleitung/21", json={"besetzt": ""})
api("put", "/api/assistenz/21", json={"aus": ["23"], "wann": ["immer"]})

# --- Telefonbuch kommt durch ---
api("post", "/api/phonebook/entries", json={"number": "0171 5550001", "name": "Tante"})
pb = db.get("phonebook", {}); pb["entries"].append({"id": "x1", "number": "+491715550009", "name": "Nachgeschlagen", "source": "lookup"}); db.put("phonebook", pb)
check("5550001" not in wp("assistenz-21"), "ohne Haken nicht")
api("put", "/api/assistenz/21", json={"buch": True, "durch": [{"nummer": "0170 1234567", "name": "Oma"}]})
k = wp("assistenz-21")
check("x+491715550001,1" in k and "5550009" not in k and "x+491701234567,1" in k, "Telefonbuch und eigene Nummern, nichts Nachgeschlagenes")
api("post", "/api/phonebook/entries", json={"number": "0171 5550002", "name": "Onkel"})
check("x+491715550002,1" in wp("assistenz-21"), "neuer Eintrag wirkt sofort")
check({"nummer": "+491715550001", "name": "Tante"} in api("get", "/api/assistenz/buch")["buch"], "Vorschläge")
api("put", "/api/assistenz/21", json={"buch": False})

# --- Benutzer ---
api("put", "/api/assistenz", json={"benutzer": False})
check(api("get", "/api/assistenz/mein")["anschluesse"] == [], "ausgeblendet")
api("put", "/api/assistenz/mein/21", 400, json={"sekunden": 30})
api("put", "/api/assistenz", json={"benutzer": True})
api("put", "/api/assistenz/mein/21", json={"sekunden": 30})
check(api("get", "/api/assistenz")["anschluesse"][0]["sekunden"] == 30, "Benutzer ändert")

# --- ein Assistent ändert die Assistenz des Chefs ---
db.put("telrise-users", {"users": {"petra": {"numbers": ["22"]}}})
petra, chef = {"key": "petra"}, {"key": "chef", "admin": True}
wer = petra
app.config["AUTH"] = {**(app.config.get("AUTH") or {}), "whoami": lambda: wer}
check([a["nummer"] for a in api("get", "/api/assistenz/mein")["anschluesse"]] == ["22"], "ohne Erlaubnis nur die eigene")
api("put", "/api/assistenz/chef/21", 403, json={"sekunden": 40})
api("put", "/api/assistenz/21", 403, json={"darf": ["22"]})
wer = chef
api("put", "/api/assistenz/21", json={"darf": ["22", "23"]})
wer = petra
check(app.config["ANLAGE"].assistenz.stand("21")["darf"] == ["22"], "nur Personen der Assistenz")
a = next(a for a in api("get", "/api/assistenz/mein")["anschluesse"] if a["nummer"] == "21")
check(a["chef"] and "darf" not in a, a)
api("put", "/api/assistenz/chef/21", json={"sekunden": 40, "personen": ["22", "23"], "darf": ["22", "23"]})
s = app.config["ANLAGE"].assistenz.stand("21")
check((s["sekunden"], s["personen"], s["darf"]) == (40, ["22", "23"], ["22"]), ("nicht, wer es darf", s))
api("put", "/api/assistenz/chef/23", 403, json={"sekunden": 40})
wer = chef
api("put", "/api/assistenz/21", json={"personen": ["22"]})

# --- umnummerieren und löschen ---
api("put", "/api/anlage/anschluss/22", json={"name": "Petra", "standort": sid, "nummer": "72"})
check(api("get", "/api/assistenz")["anschluesse"][0]["personen"] == ["72"] and "AS_PERSONEN=72)" in wp("assistenz-reihum"), "neue Nummer der Assistenz")
api("delete", "/api/anlage/anschluss/72")
check(api("get", "/api/assistenz")["anschluesse"][0]["personen"] == [] and "assistenz-reihum" not in wp(), "gelöscht: Anschluss klingelt normal")
print("ok")
