"""Anrufsperre (anrufsperre.py), KI-Empfang für unterdrückte und entfernte Nummern, Rufumleitung auf den KI-Empfang.
Start: tests/run.sh test_anrufsperre; Seite ansehen: python tests/test_anrufsperre.py --zeigen (Port 8080)"""
import contextlib, hashlib, io, os, re, sys, tempfile, time
from pathlib import Path
d = tempfile.mkdtemp()
os.environ.update(ANLAGE="asterisk", TELRISE_ANMELDUNG="offen", TELRISE_DEMO="", VM_CONFIG_DIR=d + "/cfg", PHONEAPP_DATA_DIR=d + "/push",
                  VM_SPOOL_DIR=d + "/spool", VM_HOST_IP="192.168.10.110", SIP_DOMAIN="anlage.test", VM_AMI_SECRET="probe",
                  SIP_GW_NAME="", CISCO_DIR=d + "/cisco", TZ="Europe/Berlin")
os.environ.pop("CME_HOST", None)
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import anlage_asterisk
import anrufsperre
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
c, db, S = app.test_client(), app.config["ANLAGE"].db, app.config["ANRUFSPERRE"]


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


sid = api("get", "/api/anlage")["standorte"][0]["id"]
api("put", f"/api/anlage/standort/{sid}", json={"name": "Zentrale", "vorwahl": "69"})
for n in ("21", "22"):
    api("put", f"/api/anlage/anschluss/{n}", json={"neu": True, "name": f"Tel {n}", "standort": sid})
api("put", "/api/anlage/leitung/neu", json={"name": "Amt", "art": "provider", "standort": sid, "host": "sip.example.net", "benutzer": "u", "kennwort": "k"})
lid = api("get", "/api/anlage")["leitungen"][0]["id"]
api("put", "/api/anlage/rufnummer/+4969123400", json={"neu": True, "leitung": lid, "ziel": "21"})

# --- leer: keine Kontexte, Oberfläche liefert die eigene Rufnummer als Ausnahme ---
check("gesperrt" not in wp() and "ki-vorher" not in wp(), "ohne Einträge keine Sperre im Wählplan")
j = api("get", "/api/anrufsperre")
check(j["eigene"] == ["+4969123400"] and j["auto"] is True and not j["liste"], "Stand")

# --- Eingaben ---
for ein, aus in (("0170 1234567", "+491701234567"), ("2345678", "+49692345678"), ("0900*", "+49900*"), ("+44*", "+44*"), ("0044 *", "+44*"),
                 ("sip:Anna@Example.com", "anna@example.com"), ("@spam.example.com", "@spam.example.com")):
    check(anrufsperre.lesen(ein, "69") == aus, f"{ein} -> {aus}")
for ein in ("", "abc", "*", "+49*", "0*", "a@b", "x y@example.com", "@", "+49\nexten"):
    try:
        anrufsperre.lesen(ein, "69")
        check(False, f"{ein!r} angenommen")
    except anrufsperre.SperreFehler:
        check(True, f"{ein!r} abgelehnt")

# --- Sperrliste und Ausnahmen ---
for w in ("0170 1234567", "0900*", "anna@example.com", "@spam.example.com"):
    api("post", "/api/anrufsperre/liste", json={"wert": w, "name": "x"})
g = wp("gesperrt")
check("exten => +491701234567,1,Return()" in g and "exten => _+49900.,1,Return()" in g, "Nummer und Bereich")
check(all(f"exten => a{hashlib.sha1(w.encode()).hexdigest()},1" in g for w in ("anna@example.com", "@spam.example.com")), "Adressen als sha1")
check("exten => +4969123400,1,Return()" in wp("gesperrt-frei"), "eigene Rufnummer ist Ausnahme")
check("eigene Rufnummer" in api("post", "/api/anrufsperre/liste", 400, json={"wert": "069123400"})["error"], "eigene Rufnummer nicht sperrbar")
api("post", "/api/anrufsperre/liste", 400, json={"wert": "01701234567"})
api("post", "/api/anrufsperre/frei", 400, json={"wert": "01701234567"})
api("post", "/api/anrufsperre/frei", json={"wert": "0171 1111111"})
api("post", "/api/anrufsperre/liste/entfernen", json={"wert": "+491701234567"})
check("+491701234567" not in wp("gesperrt"), "entfernt")

# --- Sperre von selbst ---
def anrufen(nr, n, art="AnrufVonDraussen", feld="Nummer"):
    for _ in range(n):
        S.handle({"Event": "UserEvent", "UserEvent": art, feld: nr})
    ende = time.time() + 1
    while time.time() < ende and nr not in anrufsperre.auto_sperren(db):
        time.sleep(0.02)
    return anrufsperre.auto_sperren(db).get(nr)


api("put", "/api/anrufsperre", json={"anzahl": 3, "minuten": 5, "dauer": 10})
api("put", "/api/anrufsperre", 400, json={"anzahl": 1})
api("put", "/api/anrufsperre", 400, json={"liste": []})
check(anrufen("+49301111111", 2) is None, "zwei Anrufe: frei")
s = anrufen("+49301111111", 1)
check(s and s["bis"] - s["seit"] == 600 and s["anzahl"] == 3, "dritter Anruf: 10 min gesperrt")
time.sleep(0.1)
check(f"exten => +49301111111,1,Return({s['bis']})" in wp("gesperrt-zeit"), "Sperre auf Zeit im Wählplan")
a = db.get(anrufsperre.AUTO, {}); a["+49301111111"]["bis"] = int(time.time()) - 1; db.put(anrufsperre.AUTO, a)
S.sperren("+49301111111", 3)
s = anrufsperre.auto_sperren(db)["+49301111111"]
check(s["bis"] - s["seit"] == 1200, "zweite Sperre doppelt so lang")
api("post", "/api/anrufsperre/gesperrt/entfernen", json={"wert": "+49301111111"})
check("exten" not in wp("gesperrt-zeit") and not api("get", "/api/anrufsperre")["gesperrt"], "entsperrt")
check(anrufen("bob@example.net", 3, "AnrufAdresse", "Adresse"), "Adresse wird gesperrt")
db.put("phonebook", {"entries": [{"id": "1", "number": "0301234567", "name": "Oma", "source": "manual"},
                                 {"id": "2", "number": "0307654321", "name": "Callcenter", "source": "lookup"}], "settings": {}})
check(anrufen("+49301234567", 4) is None, "Telefonbuch: bleibt frei")
check(anrufen("+49307654321", 3), "nur nachgeschlagener Name schützt nicht")
check(anrufen("+491711111111", 4) is None and anrufen("+4969123400", 4) is None, "Ausnahme und eigene Rufnummer bleiben frei")
check(anrufen("", 5) is None and "" not in anrufsperre.auto_sperren(db), "ohne Nummer keine Sperre")

# --- unterdrückt, KI-Empfang ---
api("put", "/api/anrufsperre", json={"anonym": "sperren"})
check("exten => anonymous,1" in wp("gesperrt"), "unterdrückte abweisen")
api("put", "/api/anrufsperre", 400, json={"anonym": "ki"})
api("put", "/api/umleitung/21", 400, json={"immer": "ki"})
db.put("ki-empfang", {"an": True, "nummer": "280", "personen": [{"name": "Thomas", "anschluss": "21"}], "rueckfall_person": "Thomas"})
api("put", "/api/anrufsperre", json={"anonym": "ki"})
v = wp("ki-vorher")
check('"anonymous"]?ja' in v and "ki-nah" not in v and "anonymous" not in wp("gesperrt"), "unterdrückte zum KI-Empfang")
check("Set(__KI_PERSON=21)" in wp("ki-statt") and "KI_UMGELEITET" not in wp("ki-statt"), "Person vorausgewählt")
api("put", "/api/anrufsperre", 400, json={"fern": "fern"})
api("put", "/api/anrufsperre", json={"fern": "fern", "nah": "069, 06109"})
n = wp("ki-nah")
check(all(f"exten => {x},1" in n for x in ("_+4969.", "_+496109.", "_+4915.", "_+4917.", "+49301234567", "+491711111111")), "nah: Vorwahlen, Mobilfunk, Telefonbuch, Ausnahmen")
check("+49307654321" not in n and "_+49.," not in n, "nachgeschlagene sind nicht nah")
api("put", "/api/anrufsperre", json={"fern": "ausland"})
check("exten => _+49.,1" in wp("ki-nah"), "Ausland")

# --- Rufumleitung auf den KI-Empfang ---
api("put", "/api/umleitung/21", json={"immer": "280"})
check(api("get", "/api/umleitung")["anschluesse"][0]["immer"] == "assistenz" and app.config["ANLAGE"].assistenz.stand("21")["ki"], "interne Nummer 280 = KI-Assistent der Assistenz")
g = wp("von-geraet")
check("Set(KI_UMGELEITET=21)" in g and "exten => 280,1" in g, "Umleitung im Wählplan, interne Nummer")
db.put("ki-empfang", {**db.get("ki-empfang", {}), "an": False}); app.config["ANLAGE"].schreiben()
check("KI_UMGELEITET" not in wp() and "ki-vorher" not in wp(), "KI-Empfang aus: Anrufe klingeln direkt")
db.put("ki-empfang", {**db.get("ki-empfang", {}), "an": True}); app.config["ANLAGE"].schreiben()

if "--zeigen" in sys.argv:
    S.handle({"Event": "UserEvent", "UserEvent": "AnrufGesperrt", "Anrufer": "+49900123456"})
    app.run("0.0.0.0", 8080)
print("ok")
