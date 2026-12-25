"""Templates für Cisco-Telefone (cisco_templates.py). Start: tests/run.sh test_cisco_templates"""
import contextlib, io, os, re, sys, tempfile
from pathlib import Path
d = tempfile.mkdtemp()
os.environ.update(ANLAGE="asterisk", TELRISE_ANMELDUNG="offen", TELRISE_DEMO="", VM_CONFIG_DIR=d + "/cfg", PHONEAPP_DATA_DIR=d + "/push",
                  VM_SPOOL_DIR=d + "/spool", VM_HOST_IP="192.168.10.110", SIP_DOMAIN="anlage.test", VM_AMI_SECRET="probe",
                  SIP_GW_NAME="", CISCO_DIR=d + "/cisco", TZ="Europe/Berlin")
os.environ.pop("CME_HOST", None)
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import anlage_asterisk
import cisco_templates
import cisco_web
import telrise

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
    def __init__(self):
        self.neustarts = []

    def neustart(self, geraet):
        self.neustarts.append(geraet)
        return True


att = Attrappe()
log = io.StringIO()
with contextlib.redirect_stdout(log):
    app = telrise.create_app(Router())
app.config["SHAREDLINE_AGENT"] = lambda: att
c = app.test_client()
CD = Path(d) / "cisco"


def api(methode, url, **kw):
    with contextlib.redirect_stdout(log):
        r = getattr(c, methode)(url, **kw)
    return r.status_code, (r.get_json() if r.is_json else r)


def hoch(url, felder):
    return api("post", url, data=felder, content_type="multipart/form-data")


for nr, name in (("21", "Thomas"), ("22", "Küche"), ("23", "Büro")):
    check(api("put", f"/api/anlage/anschluss/{nr}", json={"neu": True, "name": name, "standort": 1})[0] == 200, f"Anschluss {nr}")


def geraet(name, dn, mac, modell="8845", **kw):
    s, j = api("post", "/api/phoneapp/mobiles", json={"name": name, "dn": dn, "art": "telefon",
                                                        "cisco": {"modell": modell, "mac": mac, **kw}})
    check(s == 200, f"{name} angelegt {j if s != 200 else ''}")


def xml(mac):
    return (CD / f"SEP{mac}.cnf.xml").read_text()


def ohne_stand(t):
    return re.sub(r"<versionStamp>.*?</versionStamp>", "", t)


A, B, C6 = "00AABB112233", "AABBCCDDEEFF", "001122334455"
geraet("LABa", "21", A)
geraet("LABb", "22", B, typ="8851")
geraet("LABc", "23", C6, modell="6901")
check(api("put", "/api/cisco/leitungen/LABb", json={"nummern": ["23"]})[0] == 200, "zweite Leitung an LABb")
leer = xml(A)

# Anpassungen an A: Wert, Leitungswert, entfernte Geschwister
dienste = re.findall(r"<phoneService.*?</phoneService>", leer, re.S)
check(len(dienste) >= 2, f"{len(dienste)} Dienste in der Vorlage")
alt_t1 = re.search(r"<timerT1>(.*?)</timerT1>", leer).group(1)
text = leer.replace(f"<timerT1>{alt_t1}</timerT1>", "<timerT1>777</timerT1>").replace("<callWaiting>1</callWaiting>", "<callWaiting>0</callWaiting>")
text = text.replace("<callWaiting>3</callWaiting>", "<callWaiting>0</callWaiting>").replace(dienste[-1], "").replace(dienste[-2], "")
label = re.search(r"<featureLabel>(.*?)</featureLabel>", leer).group(1)
text = text.replace(f"<featureLabel>{label}</featureLabel>", "<featureLabel>Chef</featureLabel>")
s, j = api("put", f"/api/cisco/konfig/SEP{A}.cnf.xml", json={"text": text})
check(s == 200, "Anpassung an LABa")
a1 = xml(A)
check(dienste[-1] not in a1 and dienste[-2] not in a1, "beide Dienste entfernt")
check(api("put", f"/api/cisco/konfig/SEP{B}.cnf.xml", json={"text": xml(B).replace(dienste[-2], "").replace(
    "<timerT2>", "<timerT2>1")})[0] == 200, "Anpassung an LABb (nur der vorletzte Dienst)")

# Template aus A
s, j = api("post", "/api/cisco/templates", json={"name": "Büro", "aus": "LABa"})
check(s == 200, f"Template aus Telefon {j if s != 200 else ''}")
tid = j["id"]
t = j["templates"][0]
check(t["telefone"] == ["LABa"] and any("timerT1" in r for r in t["regeln"]) and not any("Chef" in r for r in t["regeln"]),
      f"Werte im Template, Beschriftung nicht: {t['regeln']}")
check(ohne_stand(xml(A)) == ohne_stand(a1), "Datei von LABa unverändert")
s, j = api("get", "/api/cisco/konfig")
r = {f["geraet"]: f for f in j["dateien"]}
check(len(r["LABa"]["regeln"]) == 1 and "Chef" in r["LABa"]["regeln"][0], f"LABa: nur die Beschriftung bleibt {r['LABa']['regeln']}")
check(r["LABa"]["template"] == "Büro" and r["LABb"]["template"] == "", "Template je Datei")

# B zuordnen: eigene Abweichung bleibt, der doppelt entfernte Dienst reißt keinen dritten mit
s, j = api("put", "/api/cisco/template/LABb", json={"template": tid, "neustart": True})
check(s == 200 and att.neustarts[-1] == "LABb", "LABb zugeordnet und neu gestartet")
b = xml(B)
check(b.count("</phoneService>") == len(dienste) - 2, f"{b.count('</phoneService>')} Dienste an LABb")
check("<timerT1>777<" in b and "<timerT2>1" in b, "Wert vom Template und eigene Abweichung")
check(b.count("<callWaiting>0</callWaiting>") == 2, "Leitungswert an beiden Leitungen")
check("Chef" not in b, "Beschriftung von LABa nicht an LABb")
s, j = api("get", "/api/cisco/konfig")
r = {f["geraet"]: f for f in j["dateien"]}["LABb"]["regeln"]
check(len(r) == 1 and "timerT2" in r[0], f"LABb: nur die eigene Abweichung {r}")

# Editor: ohne Gerätedaten, gesperrte Werte abgelehnt
s, e = api("get", f"/api/cisco/templates/{tid}")
check(not re.search(r"<(authPassword|authName|name|proxy|processNodeName|loadInformation|userLocale|versionStamp)\b", re.sub(r"<(phoneServices|networkLocaleInfo)>.*?</\1>", "", e["text"], flags=re.S)),
      "Editor ohne Werte des einzelnen Geräts")
kennwort = re.search(r"<authPassword>(.+?)</authPassword>", xml(A)).group(1)
check(kennwort not in str(e) and kennwort not in str(api("get", "/api/cisco/templates")[1]), "kein Kennwort im Template")
s, j = api("put", f"/api/cisco/templates/{tid}", json={"text": e["text"]})
check(s == 200 and ohne_stand(xml(A)) == ohne_stand(a1) and ohne_stand(xml(B)) == ohne_stand(b), "unverändert speichern ändert nichts")
s, j = api("put", f"/api/cisco/templates/{tid}", json={"text": e["text"].replace("<callWaiting>", "<authPassword>x</authPassword><callWaiting>", 1)})
check(s == 400 and "einzelnen Gerät" in j["error"], f"Kennwort abgelehnt: {j.get('error')}")
s, j = api("put", f"/api/cisco/templates/{tid}", json={"text": e["original"].replace(re.findall(r"<phoneService .*?</phoneService>", e["original"], re.S)[-1], ""), "neustart": True})
check(s == 200 and set(att.neustarts[-2:]) == {"LABa", "LABb"}, "Template geändert, beide neu gestartet")
check("<timerT1>777<" not in xml(A) and "Chef" in xml(A) and xml(A).count("</phoneService>") == len(dienste) - 1,
      "Vorlage wirkt an LABa, Beschriftung bleibt")
check(xml(B).count("<timerT2>1") == 1, "Abweichung an LABb bleibt")

# Sprache und Firmware
CD.joinpath("sip88xx.14-1-1.loads").write_text("x")
CD.joinpath("sip8845_65.14-1-1.loads").write_text("x")
s, j = api("put", f"/api/cisco/templates/{tid}", json={"sprache": "en_US", "firmware": "sip88xx.14-1-1"})
check(s == 200, f"Sprache und Firmware {j if s != 200 else ''}")
check("<langCode>en_US" in xml(A) and "<langCode>de_DE" in xml(C6), "Sprache nur mit Template")
check("<loadInformation>sip88xx.14-1-1<" in xml(B) and "sip88xx" not in xml(A), "Firmware nur am passenden Typ")
s, j = api("delete", "/api/cisco/firmware-datei/sip88xx.14-1-1")
check(s == 400 and "Büro" in j["error"], "Firmware wird noch benutzt")
check(api("get", "/api/cisco/firmware")[1]["firmware"][-1].get("templates") is not None, "Firmware nennt Templates")

# Zuordnung, Standard, Löschen
check(api("put", "/api/cisco/template/LABc", json={"template": tid})[0] == 400, "falsches Modell abgelehnt")
check(api("delete", f"/api/cisco/templates/{tid}")[0] == 400, "Löschen abgelehnt, solange benutzt")
check(api("post", "/api/cisco/templates", json={"name": "büro", "modell": "6901"})[0] == 400, "Name doppelt")
s, j = api("post", "/api/cisco/templates", json={"name": "Flur", "modell": "6901"})
tid6 = j["id"]
s, j = api("put", f"/api/cisco/templates/{tid6}", json={"standard": True, "telefone": ["LABc"]})
check(s == 200 and next(t for t in j["templates"] if t["id"] == tid6)["telefone"] == ["LABc"], "Telefone am Template gewählt")
geraet("LABd", "23", "001122334466", modell="6901")
m = {g["name"]: g for g in api("get", "/api/cisco/templates")[1]["geraete"]}
check(m["LABd"]["template"] == tid6, "neues Telefon bekommt den Standard")
check(api("post", "/api/cisco/uebernehmen", json={"name": "LABd", "modell": "6901", "mac": "001122334477"})[0] == 200
      and api("get", "/api/cisco/templates")[1]["geraete"][3]["template"] == tid6, "andere MAC: Template bleibt")
s, j = api("put", f"/api/cisco/templates/{tid6}", json={"telefone": []})
check(s == 200 and api("delete", f"/api/cisco/templates/{tid6}")[0] == 200, "frei gemacht und gelöscht")
check(api("put", "/api/cisco/template/LABa", json={"template": ""})[0] == 200 and xml(A).count("</phoneService>") == len(dienste) and "Chef" in xml(A), "ohne Template: Vorlage plus eigene Abweichung")
check(api("get", "/api/cisco")[1]["templates"][0]["name"] == "Büro", "Übersicht nennt Templates")

# Phone-Button- und Softkey-Template im Template
bt1 = api("post", "/api/cisco/tasten", json={"name": "BT1"})[1]["id"]
bt2 = api("post", "/api/cisco/tasten", json={"name": "BT2"})[1]["id"]
sk1 = api("post", "/api/cisco/softkeys", json={"name": "SK1", "vorlage": "klassisch"})[1]["id"]
sets = {"tasten": [{"art": "leitung"}] + [{"art": "leer"}] * 3 + [{"art": "tuer"}]}
api("put", f"/api/cisco/tasten/{bt1}", json={"name": "BT1", **sets, "telefone": []})
api("put", f"/api/cisco/tasten/{bt2}", json={"name": "BT2", "tasten": [{"art": "leitung"}], "telefone": ["LABa"]})
def wirksam(feld, n):
    return next(g for g in api("get", f"/api/cisco/{feld}")[1]["geraete"] if g["name"] == n)
s, j = api("put", f"/api/cisco/templates/{tid}", json={"tasten": bt1, "softkeys": sk1, "telefone": ["LABa", "LABb"]})
check(s == 200 and next(t for t in j["templates"] if t["id"] == tid)["tasten"] == bt1, f"Tasten und Softkeys im Template {j.get('error')}")
check([y["name"] for y in j["tasten"]] == ["BT1", "BT2"] and j["softkeys"][0]["name"] == "SK1", "Auswahl")
for n, f in (("LABa", A), ("LABb", B)):
    check("ipphone/tuer/oeffnen" in xml(f) and f"softkey_{sk1}.xml" in xml(f), f"{n}: Tasten und Softkeys aus dem Template")
    check(wirksam("tasten", n)["wirksam"] == bt1 and wirksam("tasten", n)["tasten"] == "" and wirksam("tasten", n)["template"], f"{n}: einzelne Zuordnung ersetzt")
check("Chef" in xml(A), "Abweichung bleibt")
api("put", f"/api/cisco/tasten/{bt2}", json={"name": "BT2", "tasten": [{"art": "leitung"}], "telefone": ["LABb"]})
check("tuer/oeffnen" not in xml(B) and "tuer/oeffnen" in xml(A), "am Telefon zugeordnet geht vor")
s, j = api("put", f"/api/cisco/templates/{tid}", json={"name": "Büro", "tasten": bt1})
check(s == 200 and "tuer/oeffnen" not in xml(B), "gleiche Auswahl speichern lässt die Ausnahme am Telefon")
api("put", "/api/cisco/template/LABb", json={"template": ""})
api("put", "/api/cisco/template/LABb", json={"template": tid})
check("tuer/oeffnen" in xml(B), "neu zugeordnet: Tasten des Templates")
api("put", f"/api/cisco/templates/{tid}", json={"telefone": []})
s, j = api("delete", f"/api/cisco/tasten/{bt1}")
check(s == 400 and "Telefonvorlage Büro" in j["error"], f"Löschen abgelehnt: {j.get('error')}")
s, j = api("post", "/api/cisco/templates", json={"name": "Flur", "modell": "6901"})
check(api("put", f"/api/cisco/templates/{j['id']}", json={"softkeys": sk1})[0] == 400, "nur Cisco 88xx")
api("put", f"/api/cisco/softkeys/{sk1}", json={"name": "SK1", "sets": {}, "telefone": ["LABa"]})
vorher = xml(A)
s, j = api("post", "/api/cisco/templates", json={"name": "Kopie", "aus": "LABa"})
check(next(t for t in j["templates"] if t["id"] == j["id"])["softkeys"] == sk1 and ohne_stand(xml(A)) == ohne_stand(vorher), "aus Telefon: Zuordnung wandert ins Template, Datei gleich")
s, j = api("put", f"/api/cisco/templates/{j['id']}", json={"tasten": "", "softkeys": ""})
check(s == 200 and f"softkey_{sk1}" not in xml(A) and api("delete", f"/api/cisco/softkeys/{sk1}")[0] == 400, "leer: Standard; noch im Template Büro")

# Wechsel der Leitungsvorlage lässt die Kurzwahlen stehen
bel = lambda n: next(g for g in api("get", "/api/cisco/tasten")[1]["geraete"] if g["name"] == n)
liste = lambda n: [(b["taste"], b["number"]) for b in bel(n)["belegung"] if b["number"]]
eins_, zwei = (api("post", "/api/cisco/tasten", json={"name": x})[1]["id"] for x in ("Eine", "Zwei"))
api("put", f"/api/cisco/tasten/{zwei}", json={"name": "Zwei", "tasten": [{"art": "leitung"}] * 2, "telefone": []})
api("put", f"/api/cisco/templates/{tid}", json={"tasten": "", "telefone": ["LABb"]})
def leitungsvorlage(i): check(api("put", f"/api/cisco/templates/{tid}", json={"tasten": i})[0] == 200, "Leitungsvorlage gewählt")
leitungsvorlage(eins_)
s, j = api("put", "/api/cisco/belegung/LABb", json={"speed": [{"taste": 2, "art": "blf_holen", "number": "21", "label": "T"}, {"taste": 4, "number": "030123", "label": "Amt"}]})
check(s == 200 and liste("LABb") == [(2, "21"), (4, "030123")], f"belegt {liste('LABb')} {j.get('error')}")
leitungsvorlage(zwei)
check(liste("LABb") == [(3, "21"), (5, "030123")] and "<speedDialNumber>030123" in xml(B), f"zwei Leitungen: rücken runter {liste('LABb')}")
leitungsvorlage(eins_)
check(liste("LABb") == [(2, "21"), (4, "030123")], "eine Leitung: wieder hoch")
api("put", "/api/cisco/belegung/LABb", json={"speed": [{"taste": i, "number": f"0301{i}", "label": ""} for i in range(2, 11)]})
leitungsvorlage(zwei)
check(len(liste("LABb")) == 8 and bel("LABb")["ohne_platz"] == ["030110"], "neunte hat keinen Platz")
s, j = api("put", "/api/cisco/belegung/LABb", json={"speed": [{"taste": t, "number": n, "label": ""} for t, n in liste("LABb")]})
leitungsvorlage(eins_)
check(s == 200 and len(liste("LABb")) == 9, "und ist nach dem Speichern trotzdem noch da")
check("Kennwort" not in log.getvalue(), "nichts Geheimes im Protokoll")
print("alles ok")
