"""Cisco-Telefone ohne CME: Geräte anlegen, übernehmen, Neustart, gesehene Geräte (cisco_web.py).
Start: tests/run.sh test_cisco_web"""
import contextlib, io, json, os, socket, sys, tempfile, threading, time
from pathlib import Path
d = tempfile.mkdtemp()
os.environ.update(ANLAGE="asterisk", TELRISE_ANMELDUNG="offen", TELRISE_DEMO="", VM_CONFIG_DIR=d + "/cfg", PHONEAPP_DATA_DIR=d + "/push",
                  VM_SPOOL_DIR=d + "/spool", VM_HOST_IP="192.168.10.110", SIP_DOMAIN="anlage.test", VM_AMI_SECRET="probe",
                  SIP_GW_NAME="", CISCO_DIR=d + "/cisco", TZ="Europe/Berlin")
os.environ.pop("CME_HOST", None)
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import anlage_asterisk
import cisco_web
import telrise
import sharedline

cisco_web.ASYNC = False


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


class Ami:
    def command(self, cmd):
        return ""


anlage_asterisk.ami_verbindung = lambda: Ami()
anlage_asterisk.Halten.start = lambda self: None


class Router(anlage_asterisk.KeineCme):
    pass


class Attrappe:
    """Agent-Attrappe: merkt sich die Neustarts"""
    def __init__(self):
        self.neustarts, self.antwort, self.nummern = [], True, []

    def neustart(self, geraet):
        # wie der echte Agent: Nummer aus dem gespeicherten Stand
        self.nummern.append(app.config["PHONEAPP_MOBILE"]["mobiles"]()[geraet]["number"])
        self.neustarts.append(geraet)
        return self.antwort


att = Attrappe()
log = io.StringIO()
with contextlib.redirect_stdout(log):
    app = telrise.create_app(Router())
app.config["SHAREDLINE_AGENT"] = lambda: att
c = app.test_client()
an = app.config["ANLAGE"]
CD = Path(d) / "cisco"
PW_TEXT = []


def api(methode, url, **kw):
    with contextlib.redirect_stdout(log):
        r = getattr(c, methode)(url, **kw)
    return r.status_code, r.get_json()


for nr, name in (("21", "Thomas"), ("22", "Küche")):
    s, j = api("put", f"/api/anlage/anschluss/{nr}", json={"neu": True, "name": name, "standort": 1})
    check(s == 200, f"Anschluss {nr}")

# --- Anlegen ---
s, j = api("post", "/api/phoneapp/mobiles", json={"name": "LAB6901", "dn": "21", "art": "telefon",
                                                    "cisco": {"modell": "6901", "mac": "e8:40:40:0d:4b:ee"}})
check(s == 200 and j["ok"], f"Cisco 6901 angelegt {j}")
datei = CD / "SEPE840400D4BEE.cnf.xml"
check(datei.exists(), "Telefondatei da")
check(oct(datei.stat().st_mode)[-3:] == "640", "Datei 0640")
s, j = api("put", "/api/cisco/verwalterkennwort", json={"kennwort": "äb<12"})
check(s == 400 and "Ziffern" in j["error"], "Verwalterkennwort: nur Buchstaben und Ziffern")
s, j = api("put", "/api/cisco/verwalterkennwort", json={"kennwort": "geheim7"})
check(s == 200 and j["telefone"] == 1 and "<phonePassword>geheim7</phonePassword>" in datei.read_text(), f"Verwalterkennwort in der Telefondatei {j}")
s, j = api("put", "/api/cisco/verwalterkennwort", json={"kennwort": ""})
check(s == 200 and "<phonePassword></phonePassword>" in datei.read_text(), "Verwalterkennwort entfernt")
s, j = api("get", "/api/phoneapp/mobiles")
g = next(x for x in j["devices"] if x["name"] == "LAB6901")
check(g["cisco"]["mac"] == "E840400D4BEE" and g["cisco"]["modell"] == "6901"
      and g["cisco"]["leitungen"] == [{"nummer": "21"}], f"Liste zeigt cisco {g['cisco']}")
check("password" not in json.dumps(j), "Liste ohne Kennwort")
pw = app.config["PHONEAPP_MOBILE"]["mobiles"]()["LAB6901"]["password"]
check(pw in datei.read_text(), "Kennwort steht in der Datei")
check(att.neustarts == ["LAB6901"], f"Neustart beim Anlegen {att.neustarts}")
att.neustarts.clear()

# --- Fehler ---
s, j = api("post", "/api/phoneapp/mobiles", json={"name": "LAB6901x", "dn": "21", "art": "telefon",
                                                    "cisco": {"modell": "6901", "mac": "E8-40-40-0D-4B-EE"}})
check(s == 400 and j["error"] == "Diese MAC gibt es schon.", f"gleiche MAC abgelehnt: {j}")
check("LAB6901x" not in app.config["PHONEAPP_MOBILE"]["mobiles"](), "Gerät nicht angelegt")
s, j = api("post", "/api/phoneapp/mobiles", json={"name": "LABkurz", "dn": "21", "art": "telefon",
                                                    "cisco": {"modell": "6901", "mac": "E840400D4BE"}})
check(s == 400 and j["error"] == "MAC: 12 Hex-Ziffern", f"11 Ziffern abgelehnt: {j}")
s, j = api("post", "/api/phoneapp/mobiles", json={"name": "LABapp", "dn": "21", "art": "app",
                                                    "cisco": {"modell": "6901", "mac": "E840400D4B01"}})
check(s == 400, f"cisco mit art=app abgelehnt: {j}")
s, j = api("post", "/api/phoneapp/mobiles", json={"name": "LABmod", "dn": "21", "art": "telefon",
                                                    "cisco": {"modell": "9999", "mac": "E840400D4B02"}})
check(s == 400, "unbekanntes Modell abgelehnt")

# --- ATA: gleiche MAC, anderer Port ---
for port, ok_ in ((1, 200), (2, 200), (2, 400)):
    s, j = api("post", "/api/phoneapp/mobiles", json={"name": f"ATA{port}{ok_}", "dn": "22", "art": "telefon",
                                                        "cisco": {"modell": "ata", "mac": "AABBCCDDEEFF", "port": port}})
    check(s == ok_, f"ATA Port {port} -> {s}")
check((CD / "ATAAABBCCDDEEFF.cnf.xml").exists() and (CD / "ATABBCCDDEEFF01.cnf.xml").exists(), "ATA-Dateien beider Ports")
att.neustarts.clear()

# --- Nummer und Kennwort ändern ---
att.nummern.clear()
s, j = api("post", "/api/phoneapp/mobiles/LAB6901/number", json={"dn": "22"})
check(s == 200, "Nummer geändert")
check(">22<" in datei.read_text() or "22" in datei.read_text(), "Datei mit neuer Nummer")
check(app.config["PHONEAPP_MOBILE"]["mobiles"]()["LAB6901"]["cisco"]["leitungen"][0]["nummer"] == "22",
      "leitungen[0] folgt number")
check(att.neustarts == ["LAB6901"], f"Neustart einmal nach Nummernänderung {att.neustarts}")
check(att.nummern == ["22"], f"Neustart sieht schon die neue Nummer {att.nummern}")
att.neustarts.clear()
alt = app.config["PHONEAPP_MOBILE"]["mobiles"]()["LAB6901"]["password"]
s, j = api("post", "/api/phoneapp/mobiles/LAB6901/password")
neu_pw = app.config["PHONEAPP_MOBILE"]["mobiles"]()["LAB6901"]["password"]
check(s == 200 and neu_pw != alt and neu_pw in datei.read_text() and alt not in datei.read_text(), "neues Kennwort in der Datei")
check(att.neustarts == ["LAB6901"], "Neustart einmal nach neuem Kennwort")
att.neustarts.clear()

# --- Neustart-Route ---
s, j = api("post", "/api/cisco/neustart/LAB6901")
check(s == 200 and j == {"ok": True, "gesendet": True} and att.neustarts == ["LAB6901"], f"neustart {j}")
att.antwort = False
s, j = api("post", "/api/cisco/neustart/LAB6901")
check(s == 200 and j["gesendet"] is False, "gesendet=false bei 480/Zeitablauf")
att.antwort = True
s, j = api("post", "/api/cisco/neustart/gibtsnicht")
check(s == 400, "unbekanntes Gerät")
api("post", "/api/phoneapp/mobiles", json={"name": "PLAIN", "dn": "22", "art": "telefon"})
s, j = api("post", "/api/cisco/neustart/PLAIN")
check(s == 400, "Telefon ohne cisco: kein Neustart")
att.neustarts.clear()

# --- Übernehmen ---
api("post", "/api/phoneapp/mobiles", json={"name": "LAB6901b", "dn": "21", "art": "telefon"})
vorher = app.config["PHONEAPP_MOBILE"]["mobiles"]()["LAB6901b"]["password"]
s, j = api("post", "/api/cisco/uebernehmen", json={"name": "LAB6901b", "modell": "8845", "mac": "00:11:22:33:44:55"})
check(s == 200, f"übernommen {j}")
e = app.config["PHONEAPP_MOBILE"]["mobiles"]()["LAB6901b"]
check(e["password"] == vorher and e["cisco"]["mac"] == "001122334455", "Kennwort bleibt, cisco da")
check((CD / "SEP001122334455.cnf.xml").exists(), "Datei für das 8845")
s, j = api("post", "/api/cisco/uebernehmen", json={"name": "LAB6901b", "modell": "8845", "mac": "E840400D4BEE"})
check(s == 400 and j["error"] == "Diese MAC gibt es schon.", "Übernehmen mit belegter MAC")
s, j = api("post", "/api/phoneapp/mobiles", json={"name": "MOBapp", "dn": "21"})
s, j = api("post", "/api/cisco/uebernehmen", json={"name": "MOBapp", "modell": "8845", "mac": "001122334466"})
check(s == 400, "Übernehmen nur bei Tischtelefonen")

# --- Gesehene Geräte ---
(CD / "gesehen").mkdir(exist_ok=True)
(CD / "gesehen" / "E840400D4BEE.json").write_text(json.dumps({"datei": "SEPE840400D4BEE.cnf.xml", "adresse": "192.168.10.5",
                                                               "weg": "tftp", "zeit": 1000}))
(CD / "gesehen" / "112233445566.json").write_text(json.dumps({"datei": "SEP112233445566.cnf.xml", "adresse": "192.168.10.6",
                                                              "weg": "http", "zeit": 2000}))
(CD / "gesehen" / "kaputt.json").write_text("{")
(CD / "gesehen" / "0A0000000009.json").write_text(json.dumps({"datei": "SEP0A0000000009.cnf.xml", "typ": "6901"}))
check(api("get", "/api/cisco")[1]["erkannt"] == {"0A0000000009": "6901"}, "erkannte Typen je MAC")
(CD / "gesehen" / "0A0000000009.json").unlink()
s, j = api("post", "/api/phoneapp/mobiles", json={"name": "LABohne", "dn": "21", "art": "telefon", "cisco": {"modell": "", "mac": "0A0000000009"}})
check(s == 400 and j["error"] == "Bitte das Modell wählen.", f"ohne Modell {j}")
s, j = api("get", "/api/cisco/gesehen")
check([x["mac"] for x in j] == ["112233445566"], f"gesehen ohne angelegte: {j}")
check(set(j[0]) == {"mac", "datei", "adresse", "weg", "zeit", "typ", "modell_text", "standort"}, "Felder")
s, _ = api("post", "/api/cisco/gesehen/11:22:33:44:55:66/ausblenden", json={})
check(s == 200, "ausgeblendet")
s, j = api("get", "/api/cisco/gesehen")
check(j == [], "nach Ausblenden weg")
check(app.config["ANLAGE"].db.get("cisco", {})["ausgeblendet"] == ["112233445566"], "im Dokument cisco")
(CD / "gesehen" / "665544332211.json").write_text(json.dumps({"datei": "x", "adresse": "a", "weg": "tftp", "zeit": 1}))
s, j = api("get", "/api/cisco/gesehen")
check([x["mac"] for x in j] == ["665544332211"], "neues Gerät erscheint")
api("post", "/api/phoneapp/mobiles", json={"name": "LABneu", "dn": "21", "art": "telefon",
                                              "cisco": {"modell": "8845", "mac": "665544332211"}})
s, j = api("get", "/api/cisco/gesehen")
check(j == [], "angelegte MAC nicht mehr in der Liste")

# --- Fehler im Cisco-Haken verhindert das Speichern nie ---
orig = cisco_web.cisco_geraete.schreiben
def kaputt(*a, **k):
    raise TypeError("kaputt")
cisco_web.cisco_geraete.schreiben = kaputt
s, j = api("post", "/api/phoneapp/mobiles/PLAIN/password")
check(s == 200, f"Speichern trotz TypeError im Haken {j}")
s, j = api("post", "/api/phoneapp/mobiles", json={"name": "PLAIN2", "dn": "22", "art": "telefon"})
check(s == 200 and "PLAIN2" in app.config["PHONEAPP_MOBILE"]["mobiles"](), "Anlegen trotz TypeError im Haken")
check("TypeError" in log.getvalue() and "kaputt" not in log.getvalue(), "Protokoll nennt nur die Klasse")
cisco_web.cisco_geraete.schreiben = orig

# --- MAC ändern (Tausch des Telefons) ---
api("post", "/api/phoneapp/mobiles", json={"name": "TAUSCH", "dn": "21", "art": "telefon", "cisco": {"modell": "8845", "mac": "0A0000000001"}})
api("put", "/api/cisco/leitungen/TAUSCH", json={"nummern": ["22"]})
db = app.config["ANLAGE"].db
doc = db.get("cisco", {})
doc.setdefault("kurzwahl", {})["0A0000000001"] = [{"number": "22", "label": "K"}]
doc.setdefault("tasten_geraete", {})["0A0000000001"] = "t1"
doc.setdefault("tasten_geraete", {})["0A0000000002"] = "alt"
db.put("cisco", doc)
vor_tausch = app.config["PHONEAPP_MOBILE"]["mobiles"]()["TAUSCH"]
att.neustarts.clear()
s, j = api("put", "/api/cisco/mac/TAUSCH", json={"mac": "0a:00:00:00:00:02", "typ": "8865"})
e, doc = app.config["PHONEAPP_MOBILE"]["mobiles"]()["TAUSCH"], db.get("cisco", {})
check(s == 200 and e["cisco"] == {**vor_tausch["cisco"], "mac": "0A0000000002", "typ": "8865"}, f"MAC und Typ geändert, Leitungen bleiben {j} {e['cisco']}")
check(e["password"] != vor_tausch["password"] and e["password"] in (CD / "SEP0A0000000002.cnf.xml").read_text(), "neues Kennwort in der neuen Datei")
check(not (CD / "SEP0A0000000001.cnf.xml").exists() and att.neustarts == ["TAUSCH"], "alte Datei weg, ein Neustart")
# --- Beistellmodul ---
s, j = api("put", "/api/cisco/modul/TAUSCH", json={"art": "CP-8800-Audio", "anzahl": 1})
check(s == 400, "Audio-Modul passt nicht zum 8865")
s, j = api("put", "/api/cisco/modul/TAUSCH", json={"art": "BEKEM", "anzahl": 1})
s2, j2 = api("put", "/api/cisco/belegung/TAUSCH", json={"modul": [{"taste": 11, "art": "blf_holen", "number": "22", "label": "A"}, {"taste": 46, "number": "030123", "label": "B"}]})
text = (CD / "SEP0A0000000002.cnf.xml").read_text()
check(s == s2 == 200 and "<deviceType>BEKEM<" in text and all(f'<line button="{n}">' in text for n in (11, 46)), f"Modul mit Tasten {j} {j2}")
check(any(k.get("label") == "K" for k in db.get("cisco", {})["kurzwahl"]["0A0000000002"]), "Kurzwahl am Telefon bleibt")
s, j = api("put", "/api/cisco/belegung/TAUSCH", json={"modul": [{"taste": 47, "number": "22", "label": ""}]})
check(s == 400, "Taste hinter dem Modul abgelehnt")
s, j = api("put", "/api/cisco/modul/TAUSCH", json={"art": ""})
text = (CD / "SEP0A0000000002.cnf.xml").read_text()
check(s == 200 and "addOnModule" not in text and 'button="11"' not in text, "Modul weg, Tasten weg")
check("0A0000000002" in doc["kurzwahl"] and "0A0000000001" not in doc["kurzwahl"] and doc["tasten_geraete"] == {"0A0000000002": "t1"},
      "Kurzwahlen und Tasten ziehen um")
s, j = api("put", "/api/cisco/mac/TAUSCH", json={"mac": "001122334455"})
check(s == 400 and j["error"] == "Diese MAC gibt es schon." and app.config["PHONEAPP_MOBILE"]["mobiles"]()["TAUSCH"] == e, "belegte MAC abgelehnt, nichts geändert")
s, j = api("put", "/api/cisco/mac/TAUSCH", json={"mac": "0A0000000002", "typ": "8845"})
check(s == 200 and app.config["PHONEAPP_MOBILE"]["mobiles"]()["TAUSCH"]["password"] == e["password"], "nur Typ: Kennwort bleibt")
# andere Baureihe: neue Telefondatei, was zum alten Modell gehört, fällt weg
s, j = api("put", "/api/cisco/mac/TAUSCH", json={"mac": "0A0000000002", "typ": "6901"})
e2, doc = app.config["PHONEAPP_MOBILE"]["mobiles"]()["TAUSCH"], db.get("cisco", {})
check(s == 200 and e2["cisco"]["modell"] == "6901" and len(e2["cisco"]["leitungen"]) == 1 and not {"typ", "sicher"} & set(e2["cisco"])
      and e2["number"] == e["number"], f"8845 -> 6901 {j} {e2['cisco']}")
check("0A0000000002" not in doc.get("kurzwahl", {}) and "0A0000000002" not in doc.get("tasten_geraete", {}), "Kurzwahlen und Tasten des alten Modells weg")
check("lineMode" not in (CD / "SEP0A0000000002.cnf.xml").read_text(), "Telefondatei des 6901")
s, j = api("put", "/api/cisco/mac/TAUSCH", json={"mac": "0A0000000002", "typ": "8865"})
check(s == 200 and app.config["PHONEAPP_MOBILE"]["mobiles"]()["TAUSCH"]["cisco"]["typ"] == "8865", "zurück auf 8865")
s, j = api("put", "/api/cisco/mac/TAUSCH", json={"mac": "0A0000000002", "typ": "ata"})
check(s == 400, "Telefon wird kein ATA")
s, j = api("put", "/api/cisco/mac/ATA1200", json={"mac": "AABBCCDDEE00"})
check(s == 200 and j["mit"] == ["ATA2200"] and (CD / "ATAAABBCCDDEE00.cnf.xml").exists() and (CD / "ATABBCCDDEE0001.cnf.xml").exists()
      and not (CD / "ATABBCCDDEEFF01.cnf.xml").exists(), f"ATA wechselt mit beiden Ports {j}")
api("put", "/api/cisco/mac/ATA1200", json={"mac": "AABBCCDDEEFF"})
s, j = api("put", "/api/cisco/mac/PLAIN", json={"mac": "AABBCCDDEE01"})
check(s == 400, "Telefon ohne cisco: keine MAC")
api("delete", "/api/phoneapp/mobiles/TAUSCH")
att.neustarts.clear()

# --- Admin-Tab der App: Freischaltung, gescannte MAC-Adressen ---
kopf = {"Authorization": "Bearer " + db.get("telrise-phoneapp", {})["token"]}
GEHEIM = "g" * 43
def info():
    return api("get", "/client/v1/info?ext=21&device=MOBapp", headers={**kopf, "X-Telrise-Geheim": GEHEIM})[1]
def scan(mac="0a:00:00:00:00:77", geheim=GEHEIM, device="MOBapp", typ="8865"):
    return api("post", "/client/v1/admin/mac", json={"device": device, "mac": mac, "typ": typ}, headers={**kopf, **({"X-Telrise-Geheim": geheim} if geheim else {})})
s, j = api("post", "/api/phoneapp/mobiles/MOBapp/admin", json={"an": True})
check(s == 400 and "gebunden" in j["error"], "ungebundene App: Admin-Tab abgelehnt")
check("admin" not in info(), "info ohne admin, bindet das Gerät")
check(scan()[0] == 400, "nicht freigeschaltet: abgelehnt")
s, j = api("post", "/api/phoneapp/mobiles/MOBapp/admin", json={"an": True})
check(s == 200 and info().get("admin") is True, f"freigeschaltet {j}")
check(next(g for g in an.geraete("21") if g["name"] == "MOBapp").get("admin") is True, "Webseite sieht die Freischaltung")
check(api("post", "/api/phoneapp/mobiles/PLAIN/admin", json={"an": True})[0] == 400, "nur für Apps")
for g, n in ((None, "ohne"), ("x" * 43, "mit falschem")):
    check(scan(geheim=g)[0] == 400, f"{n} Geheimnis abgelehnt")
check(scan(device="LABneu")[0] == 400 and scan(device="gibtsnicht")[0] == 400, "anderes Gerät abgelehnt")
check(c.post("/client/v1/admin/mac", json={"device": "MOBapp", "mac": "0A0000000077"}, headers={"X-Telrise-Geheim": GEHEIM}).status_code == 401, "ohne App-Schlüssel 401")
s, j = scan(mac="kaputt")
check(s == 400, "ungültige MAC")
s, j = scan()
check(s == 200 and j == {"ok": True, "mac": "0A0000000077", "geraet": "", "nummer": ""}, f"Scan angenommen {j}")
s, j = api("get", "/api/cisco/gescannt")
nr = j["liste"][0]["nr"]
check([(x["mac"], x["typ"], x["von"]) for x in j["liste"]] == [("0A0000000077", "8865", "MOBapp")], f"Webseite sieht den Scan {j}")
scan(typ="<b>")
j = api("get", "/api/cisco/gescannt")[1]
check(len(j["liste"]) == 1 and j["liste"][0]["nr"] > nr and j["liste"][0]["typ"] == "", "noch einmal gescannt: neue Nummer, unbekannter Typ leer")
api("post", "/api/phoneapp/mobiles", json={"name": "SCAN1", "dn": "22", "art": "telefon", "cisco": {"modell": "8845", "mac": "0A0000000077"}})
check(api("get", "/api/cisco/gescannt")[1]["liste"] == [], "eingetragen: nicht mehr in der Liste")
s, j = scan()
check(s == 200 and j["geraet"] == "SCAN1" and j["nummer"] == "22", f"schon eingetragen {j}")
api("delete", "/api/phoneapp/mobiles/SCAN1")
check("0A0000000077" not in log.getvalue().split("gescannt von")[-1][:40], "Protokoll ohne MAC")
s, j = api("post", "/api/phoneapp/mobiles/MOBapp/admin", json={"an": False})
check(s == 200 and "admin" not in info() and scan()[0] == 400, "ausgeschaltet: sofort abgelehnt")
att.neustarts.clear()

# --- Löschen ---
s, j = api("delete", "/api/phoneapp/mobiles/LAB6901")
check(s == 200 and not datei.exists(), "Löschen entfernt die Datei")

# --- Periodischer Abgleich: Umbenennen eines Anschlusses ---
s, j = api("put", "/api/anlage/anschluss/21", json={"name": "Chef", "standort": 1})
check(s == 200, f"umbenannt {j}")
app.config["CISCO"]["dateien_neu"]()
check("Chef" in (CD / "SEP001122334455.cnf.xml").read_text(), "dateien_neu übernimmt den neuen Namen")

# --- Protokoll ohne Kennwörter ---
alle = [v["password"] for v in app.config["PHONEAPP_MOBILE"]["mobiles"]().values()] + [pw, neu_pw, alt, vorher]
check(not any(p in log.getvalue() for p in alle), "Protokoll enthält nie ein Kennwort")

# --- ANLAGE=cme: Haken fehlen, cisco abgelehnt ---
check(app.config.get("CISCO_NEU") is not None, "Haken gesetzt (asterisk)")

# --- Agent.neustart gegen einen Kamailio-Ersatz ---
srv = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
srv.bind(("127.0.0.1", 0))
srv.settimeout(5)
empfangen, codes = [], ["200 OK", "480 Temporarily Unavailable"]


def kamailio():
    for code in codes:
        data, addr = srv.recvfrom(65535)
        msg = data.decode()
        empfangen.append(msg)
        keep = [l for l in msg.split("\r\n") if l.split(":")[0] in ("Via", "From", "To", "Call-ID", "CSeq")]
        srv.sendto("\r\n".join(["SIP/2.0 " + code] + keep + ["Content-Length: 0", "", ""]).encode(), addr)


t = threading.Thread(target=kamailio, daemon=True)
t.start()
ag = sharedline.Agent("", "127.0.0.1", 0, flexisip="127.0.0.1:%d" % srv.getsockname()[1],
                      credentials=lambda n: {"number": "21", "password": "x"} if n == "TEL" else {}, realm="anlage.test")
ag.sock.close()
ag.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
ag.sock.bind(("127.0.0.1", 0))
ag.port = ag.sock.getsockname()[1]
threading.Thread(target=ag._recv_loop, daemon=True).start()
check(ag.neustart("TEL") is True, "Agent.neustart: 200 -> True")
m = empfangen[0]
check(m.startswith("NOTIFY sip:21@anlage.test SIP/2.0") and "Event: service-control" in m
      and "X-Telrise-Geraet: TEL" in m and "Subscription-State: active" in m and "action=restart" in m
      and "ConfigVersionStamp={00000000-0000-0000-0000-000000000000}" in m, "NOTIFY im Format der CME")
check(ag.neustart("TEL") is False, "Agent.neustart: 480 -> False")
check(ag.neustart("unbekannt") is False, "Agent.neustart: unbekanntes Gerät -> False")
t.join(2)
# Nummer geändert, Gerät noch unter der alten angemeldet: dorthin; abgelaufene Anmeldung: neue Nummer
ag.app_devices["tel"] = {"name": "TEL", "number": "20", "time": time.time(), "expires": 3600}
check(ag._angemeldete_nummer("TEL") == "20", "Neustart geht an die angemeldete Nummer")
ag.app_devices["tel"]["time"] -= 4000
check(ag._angemeldete_nummer("TEL") == "21" and ag._angemeldete_nummer("unbekannt") == "", "sonst an die eingetragene")

# --- Hochladen (Task 6) ---
import struct
import zipfile
MB = 1024 * 1024


def zipbytes(eintraege, symlinks=()):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for n, inhalt in eintraege:
            z.writestr(n, inhalt)
        for n, ziel in symlinks:
            zi = zipfile.ZipInfo(n)
            zi.external_attr = (0o120777 << 16)
            z.writestr(zi, ziel)
    return b.getvalue()


def hoch(name, daten):
    with contextlib.redirect_stdout(log):
        r = c.post("/api/cisco/dateien", data={"datei": (io.BytesIO(daten), name)}, content_type="multipart/form-data")
    return r.status_code, r.get_json()


def alle_dateien():
    return sorted(str(p.relative_to(CD)) for p in CD.rglob("*") if p.is_file())


s, j = api("get", "/api/cisco")
def fw3(j):
    return {k: j["firmware"][k] for k in ("8845", "6901", "ata")}


check(s == 200 and j["modul_an"] is True and set(j["firmware"].values()) == {None} and "8851" in j["firmware"]
      and j["klingeltoene"] == 0 and j["hintergruende"] == 0, f"GET /api/cisco leer {j}")
api("post", "/api/phoneapp/mobiles", json={"name": "LAB8845", "dn": "22", "art": "telefon",
                                             "cisco": {"modell": "8845", "mac": "00AABB112233"}})
api("post", "/api/phoneapp/mobiles", json={"name": "LAB6901c", "dn": "21", "art": "telefon",
                                             "cisco": {"modell": "6901", "mac": "E840400D4BEE"}})
api("post", "/api/phoneapp/mobiles", json={"name": "LABata", "dn": "21", "art": "telefon",
                                             "cisco": {"modell": "ata", "mac": "112233445566"}})
d8845 = CD / "SEP00AABB112233.cnf.xml"
t0 = d8845.read_text()
check("sip8845" not in t0 and "sip88xx" not in t0, "ohne Firmware: loadInformation leer")

vorher = alle_dateien()
for bez, z in (("../x.raw", zipbytes([("../x.raw", "a")])), ("absolut", zipbytes([("/etc/x.raw", "a")])),
               ("Symlink", zipbytes([("ok.raw", "a")], symlinks=[("link.raw", "/etc/passwd")])),
               ("x.sh", zipbytes([("ok.raw", "a"), ("x.sh", "echo")])), ("gesehen/", zipbytes([("gesehen/AABBCCDDEEFF.json", "{}")])),
               ("Konfig", zipbytes([("SEPAABBCCDDEEFF.cnf.xml", "x")])), ("dialplan", zipbytes([("dialplan.xml", "x")]))):
    s, j = hoch("t.zip", z)
    check(s == 400 and j["error"].startswith("Unzulässige Datei im ZIP: "), f"ZIP {bez} abgelehnt: {j}")
    check(alle_dateien() == vorher, f"nichts geschrieben ({bez})")
s, j = hoch("../x.raw", b"a")
check(s == 400 and "Unzulässige Datei" in j["error"], f"Einzeldatei mit Pfad abgelehnt {j}")
s, j = hoch("x.sh", b"a")
check(s == 400, "Einzeldatei x.sh abgelehnt")
check(alle_dateien() == vorher, "nichts geschrieben (einzeln)")

# gemeldete Größe über 300 MB: ohne Entpacken abgelehnt
b = io.BytesIO()
with zipfile.ZipFile(b, "w") as z:
    for i in range(2):
        z.writestr(f"g{i}.raw", "a")
roh = bytearray(b.getvalue())
pos = 0
while True:
    pos = roh.find(b"PK\x01\x02", pos)
    if pos < 0:
        break
    roh[pos + 24:pos + 28] = struct.pack("<I", 200 * MB)
    pos += 4
s, j = hoch("gross.zip", bytes(roh))
check(s == 400 and "300 MB" in j["error"], f"ZIP über 300 MB abgelehnt: {j}")
check(alle_dateien() == vorher, "nichts geschrieben (zu groß)")
s, j = hoch("kaputt.zip", b"kein zip")
check(s == 400, "kaputtes ZIP abgelehnt")

# Firmware-Bündel
s, j = hoch("fw.zip", zipbytes([("sip8845_65.14-4-1-0401-1.loads", "L"), ("sip8845_65.14-4-1-0401-1.zz.sgn", "S")]))
check(s == 200 and j["firmware"]["8845"] == "sip8845_65.14-4-1-0401-1", f"Firmware erkannt {j}")
check((CD / "sip8845_65.14-4-1-0401-1.loads").exists() and (CD / "sip8845_65.14-4-1-0401-1.zz.sgn").exists(), "Firmware-Dateien da")
check("sip8845_65.14-4-1-0401-1" in d8845.read_text(), "Telefondatei des 8845 nennt sie")
check("sip8845" not in (CD / "SEPE840400D4BEE.cnf.xml").read_text(), "die des 6901 nicht")
s, j = api("get", "/api/cisco")
check(fw3(j) == {"8845": "sip8845_65.14-4-1-0401-1", "6901": None, "ata": None}
      and j["firmware"]["8865"] == "sip8845_65.14-4-1-0401-1" and j["firmware"]["8851"] is None, f"Liste zeigt Firmware {j}")
# Firmware 14.x besteht aus .sbn-Dateien (CME 18.12.: kern/rootfs/sb2/vc4/fbi …)
s, j = hoch("fw14.zip", zipbytes([("kern8845_65.14-4-1-0401-1.sbn", "K"), ("rootfs8845_65.14-4-1-0401-1.sbn", "R")]))
check(s == 200 and (CD / "kern8845_65.14-4-1-0401-1.sbn").exists(), f"Firmware 14.x (.sbn) angenommen {j}")
s, j = hoch("fw99.zip", zipbytes([("kern9971.9-4-2SR4-1.sebn", "K")]))
check(s == 200 and (CD / "kern9971.9-4-2SR4-1.sebn").exists(), f"Firmware 9951/9971 (.sebn) angenommen {j}")

# Manche Firmware liefert Cisco als TAR (8941/8945)
import tarfile


def tarbytes(eintraege, mode="w"):
    b = io.BytesIO()
    with tarfile.open(fileobj=b, mode=mode) as t:
        for n, inhalt in eintraege:
            i = tarfile.TarInfo(n)
            if inhalt is None:
                i.type, i.linkname = tarfile.SYMTYPE, "/etc/passwd"
            else:
                i.size = len(inhalt)
            t.addfile(i, io.BytesIO(inhalt or b""))
    return b.getvalue()


s, j = hoch("cmterm-894x-sip.9-2-2-0.tar", tarbytes([("./SIP894x.9-2-2-0.loads", b"L"), ("SIP894x.9-2-2-0.bin1.sgn", b"S")]))
check(s == 200 and j["firmware"]["8945"] == "SIP894x.9-2-2-0", f"Firmware aus TAR erkannt {j}")
check((CD / "SIP894x.9-2-2-0.bin1.sgn").read_bytes() == b"S" and not list(CD.glob("*.tar")), "TAR ausgepackt, nicht abgelegt")
s, j = hoch("x.tgz", tarbytes([("SIP894x.9-2-2-1.loads", b"L")], "w:gz"))
check(s == 200 and (CD / "SIP894x.9-2-2-1.loads").exists(), "TGZ ausgepackt")
for bez, roh_tar in (("Pfadflucht", tarbytes([("../a.loads", b"x")])), ("Link", tarbytes([("a.loads", None)])), ("kaputt", b"kein tar"),
                     ("abgeschnitten", tarbytes([("a.loads", b"x" * 5000)], "w:gz")[:60])):
    s, j = hoch("t.tar", roh_tar)
    check(s == 400 and not (CD / "a.loads").exists(), f"TAR {bez} abgelehnt: {j}")

# COP-Paket für den CUCM: Signatur, dahinter tar.gz; Firmware flach oder in einem TAR darin
KOPF = bytes.fromhex("01000201010200") + b"PT=cm" * 80
fw_cop = [("SIP894x.9-4-2SR3-1.loads", b"L"), ("SIP894x.9-4-2SR3-1.bin1.sgn", b"S")]
for bez, inhalt in (("flach", fw_cop + [("copstart.sh", b"#!")]), ("TAR darin", [("fw.tar", tarbytes(fw_cop)), ("copstart.sh", b"#!")])):
    for d in fw_cop:
        (CD / d[0]).unlink(missing_ok=True)
    s, j = hoch("cmterm-894x-sip.9-4-2SR3-1.cop.sgn", KOPF + tarbytes(inhalt, "w:gz"))
    check(s == 200 and j["dateien"] == 2 and all((CD / d).read_bytes() == b for d, b in fw_cop), f"COP {bez} ausgepackt {j}")
check(not list(CD.glob("*.cop*")) and not (CD / "copstart.sh").exists(), "nur Firmware aus dem COP")
for bez, roh_cop in (("ohne Firmware", KOPF + tarbytes([("copstart.sh", b"#!")], "w:gz")), ("Webseite", b"<!DOCTYPE html>"),
                     ("abgeschnitten", KOPF + tarbytes([("a.loads", os.urandom(9000))], "w:gz")[:3000])):
    s, j = hoch("x.cop.sgn", roh_cop)
    check(s == 400 and not (CD / "a.loads").exists(), f"COP {bez} abgelehnt: {j}")

# Töne und Hintergründe unter denselben Pfaden
s, j = hoch("ton.zip", zipbytes([("CTU24.raw", "r"), ("RingList.xml", "<x/>"), ("Desktops/800x480x24/List.xml", "<x/>"),
                                 ("Desktops/800x480x24/Blau.png", "p"), ("Desktops/800x480x24/Blau-tn.png", "p")]))
check(s == 200 and j["klingeltoene"] == 1 and j["hintergruende"] == 1, f"Zähler {j}")
check((CD / "CTU24.raw").read_bytes() == b"r" and (CD / "RingList.xml").exists()
      and (CD / "Desktops/800x480x24/List.xml").exists(), "Pfade unverändert")
check(oct((CD / "CTU24.raw").stat().st_mode)[-3:] == "644", "Datei 0644")
s, j = hoch("Zwei.raw", b"z")
check(s == 200 and j["klingeltoene"] == 2, "Einzeldatei, Zähler 2")
s, j = hoch("sip6901.12-1-1.loads", b"L")
check(s == 200 and j["firmware"]["6901"] == "sip6901.12-1-1" and "sip6901.12-1-1" in (CD / "SEPE840400D4BEE.cnf.xml").read_text(), "6901 aus Einzeldatei")
s, j = hoch("ata192.11-0-1.loads", b"L")
check(j["firmware"]["ata"] == "ata192.11-0-1", "ata aus Namen")

# Entfernen
s, j = api("delete", "/api/cisco/firmware/8845")
check(s == 200 and j["firmware"]["8845"] is None, f"Firmware entfernt {j}")
check("sip8845" not in d8845.read_text(), "loadInformation wieder leer")
check((CD / "sip8845_65.14-4-1-0401-1.loads").exists(), "Firmware-Datei bleibt, solange 8865 sie nutzt")
s, j = api("delete", "/api/cisco/firmware/8865")
check(not (CD / "sip8845_65.14-4-1-0401-1.loads").exists(), "Firmware-Datei weg")
LISTE = '\n<?xml version="1.0"?><ciscoheadsets><ciscoheadset model="md" version="{0}" filename="md-{0}.bin.ptc" /></ciscoheadsets>'
for v in ("1", "2"):
    s, j = hoch("cmterm-headset.k4.cop.sha512", KOPF + tarbytes([("ciscoheadsetfirmware.xml", LISTE.format(v).encode()), ("defaultheadsetconfig.json", b"{}"),
                (f"md-{v}.bin.ptc", b"fw"), ("HeadsetConfigTemplate.json", b"{}"), ("copstart.sh", b"x")], "w:gz"))
    check(s == 200 and j["dateien"] == 3, f"Headset-Paket {j}")
s, j = api("get", "/api/cisco/firmware")
check([(h["name"], h["version"], h["groesse"]) for h in j["headsets"]] == [("560 (561, 562)", "2", 2)], f"Headset-Liste {j['headsets']}")
check([p.name for p in CD.glob("*.ptc")] == ["md-2.bin.ptc"] and not (CD / "HeadsetConfigTemplate.json").exists(), "alte Headset-Firmware weg")
s, j = api("delete", "/api/cisco/headset-firmware")
check(s == 200 and not j["headsets"] and not list(CD.glob("*.ptc")) and not (CD / "defaultheadsetconfig.json").exists(), "Headset-Firmware gelöscht")
s, j = api("delete", "/api/cisco/firmware/9999")
check(s == 400, "unbekanntes Modell beim Entfernen")

# Liste der Anschlüsse nennt Cisco-Angaben, nie Kennwort
s, j = api("get", "/api/anlage")
gs = [g for a in j["anschluesse"] for g in a["geraete"]]
check(any(g.get("cisco", {}).get("modell") == "6901" for g in gs) and "password" not in json.dumps(gs) and pw not in json.dumps(gs), "geraete mit cisco-Angabe")

# Fix 2: Firmware entfernen vergleicht Namen genau (kein Muster)
s, j = hoch("sip8845*.loads", b"L")
check(s == 400, "Muster-Zeichen im Namen abgelehnt")
(CD / "sip*.loads").write_text("L")
(CD / "sipAndere.loads").write_text("L")
(CD / "sipAndere.zz.sgn").write_text("S")
doc = an.db.get("cisco", {})
doc["firmware"] = {"8845": "sip*"}
an.db.put("cisco", doc)
s, j = api("delete", "/api/cisco/firmware/8845")
check(s == 200 and not (CD / "sip*.loads").exists() and (CD / "sipAndere.loads").exists() and (CD / "sipAndere.zz.sgn").exists(),
      "Entfernen trifft nur die Datei mit genau diesem Namen")

# Fix 3: Konflikt in der Ordnerkette -> nichts abgelegt
(CD / "Desktops").mkdir(exist_ok=True)
(CD / "Desktops" / "Datei").write_text("x")
vorher = alle_dateien()
s, j = hoch("k.zip", zipbytes([("Neu1.raw", "a"), ("Desktops/Datei/List.xml", "<x/>")]))
check(s == 400 and "Unzulässige Datei" in j["error"] and alle_dateien() == vorher, f"Datei statt Ordner: nichts abgelegt {j}")
(CD / "Ordner.raw").mkdir()
s, j = hoch("k.zip", zipbytes([("Neu2.raw", "a"), ("Ordner.raw", "<x/>")]))
check(s == 400 and not (CD / "Neu2.raw").exists(), f"Ordner statt Datei: nichts abgelegt {j}")
(CD / "Ordner.raw").rmdir()
(CD / "Desktops" / "Datei").unlink()
# Befund 1: Wählplan der Telefone kennt alle internen Nummern (Gruppe 210 neben Leitung 21)
s, j = api("put", "/api/anlage/gruppe/210", json={"neu": True, "name": "Team", "mitglieder": ["21"], "sekunden": 20})
check(s == 200, f"Gruppe 210 angelegt {j}")
app.config["CISCO"]["dateien_neu"]()
import re as _re
r = dict(_re.findall(r'MATCH="([^"]*)" Timeout="(\d)"', (CD / "dialplan.xml").read_text()))
check(r.get("21") == "3" and r.get("210") == "0" and r.get("22") == "0", f"21 wartet, 210 sofort: {r}")

# Befund 3: Abgleich zwischen Haken und Speichern überschreibt nie mit dem alten Stand
m = json.loads(json.dumps(app.config["PHONEAPP_MOBILE"]["mobiles"]()))
alt_pw = m["LAB8845"]["password"]
m["LAB8845"]["password"] = "frischXYZ123"
danach = app.config["CISCO_NEU"](m, ())
check("frischXYZ123" not in d8845.read_text(), "Haken schreibt noch nicht (vor dem Speichern)")
app.config["CISCO"]["dateien_neu"]()             # Abgleich alle 60 s im falschen Augenblick
an.db.put("telrise-phoneapp-mobile", m)               # phoneapp.mobile_save speichert
check(danach is not None, "Haken liefert den Schritt nach dem Speichern")
danach()
check("frischXYZ123" in d8845.read_text() and alt_pw not in d8845.read_text(), "Datei hat den gespeicherten Stand")
m["LAB8845"]["password"] = alt_pw
an.db.put("telrise-phoneapp-mobile", m)
app.config["CISCO"]["dateien_neu"]()

# Befund 5: Entpacken ohne die Sperre, Ablegen mit ihr
sp = app.config["CISCO"]["sperre"]
beim_lesen = []


class Strom(io.BytesIO):
    def read(self, *a):
        beim_lesen.append(sp.locked())
        return super().read(*a)


unter = []
fertig = cisco_web.hochladen(CD, "Sperre.raw", Strom(b"x" * 10), sp, lambda f: unter.append((sp.locked(), f)))
check(fertig == ["Sperre.raw"] and beim_lesen and not any(beim_lesen), f"Lesen ohne Sperre {beim_lesen}")
check(unter == [(True, ["Sperre.raw"])], f"Ablegen und Firmware-Dokument unter der Sperre {unter}")
(CD / "Sperre.raw").unlink()
# Befund 10: ATA Port 2 erscheint als ATA<MAC[2:]>01; angelegt verschwindet die Meldung
(CD / "gesehen").mkdir(exist_ok=True)
(CD / "gesehen" / "BBCCDDEEFF01.json").write_text(json.dumps({"datei": "ATABBCCDDEEFF01.cnf.xml", "adresse": "a", "weg": "tftp", "zeit": 5}))
s, j = api("get", "/api/cisco/gesehen")
check("BBCCDDEEFF01" not in [x["mac"] for x in j], f"Port 2 des angelegten ATA AABBCCDDEEFF nicht als neu gemeldet {j}")
print("alle Prüfungen bestanden")
