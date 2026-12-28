"""Automatisch einrichten aus einer AD-Gruppe (adprov.py) über die Routen: AD und Mailversand sind nachgebaut."""
import os
import re
import sys
import tempfile

d = tempfile.mkdtemp()
os.environ.update(ANLAGE="asterisk", TELRISE_DEMO="", VM_CONFIG_DIR=d + "/cfg", PHONEAPP_DATA_DIR=d + "/push", VM_SPOOL_DIR=d + "/spool",
                  VM_HOST_IP="192.168.10.110", SIP_DOMAIN="anlage.test", VM_AMI_SECRET="probe", SIP_GW_NAME="", TELRISE_SECRET_KEY="t",
                  TELRISE_PUBLIC_URL="", MENUE_SPRACHE_ERSATZ="1", SPRACHE_HOST="127.0.0.1", SPRACHE_PORT="9")
for k in ("CME_HOST", "TELRISE_WEB_PASS", "TELRISE_ANMELDUNG", "VM_SMTP_HOST", "VM_SMTP_USER"):
    os.environ.pop(k, None)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import adprov
import adsync
import anlage_asterisk
import auth
import telrise
from db import open_db


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


class Ami:
    def command(self, cmd):
        return ""


anlage_asterisk.ami_verbindung = lambda: Ami()
anlage_asterisk.Halten.start = lambda self: None

TEST, ALLE = "CN=Telrise-Test,OU=Gruppen,DC=x", "CN=Telrise\\, alle,DC=x"
# Name -> (Telefonnummer im AD, Gruppen)
LEUTE = {"anna": ("+49 3027 1345", {TEST}), "bernd": ("", {TEST}), "clara": ("031", set()), "dora": ("55", {TEST}),
         "emil": ("+4930279999", {TEST}), "gina": ("56", {TEST})}
gruppen = {TEST: 1101, ALLE: 1102, "CN=Domain Users,CN=Users,DC=x": 513}


class V:
    def unbind(self):
        pass

    def search(self, basis, filter, attributes=None, **_):
        if "objectClass=group" in filter:
            m = re.search(r"distinguishedName=([^)]*)\)", filter)
            ziel = m and m[1].replace("\\5c", "\\")
            aus = [{"dn": g, "raw_attributes": {"cn": [g[3:].split(",OU")[0].split(",DC")[0].encode()], "objectSid": [rid.to_bytes(4, "little")]}}
                   for g, rid in gruppen.items() if not ziel or g == ziel]
        else:
            m = re.search(r"1941:=([^)]*)\)", filter)
            ziel = m and m[1].replace("\\5c", "\\")
            aus = [{"dn": f"CN={n},DC=x", "raw_attributes": {"objectGUID": [n.encode().ljust(16, b"_")], "cn": [n.title().encode()],
                    "mail": [f"{n}@example.com".encode()], "telephoneNumber": [nr.encode()]}}
                   for n, (nr, g) in LEUTE.items() if not ziel or ziel in g]
        self.result, self.response = {"result": 0}, [{"type": "searchResEntry", **x} for x in aus]


adsync.verbinden = lambda w, ende: V()
adsync.lesen.__defaults__ = (adsync.verbinden,)
os.makedirs(d + "/cfg", exist_ok=True)
db = open_db(d + "/cfg")
db.put("anmeldung", {"hash": auth.passwort_hash("eigenes-passwort")})
app = telrise.create_app(anlage_asterisk.KeineCme())
mails, kaputt = [], False


def senden(to, name, number, link, png):
    if kaputt:
        raise OSError("Mailserver weg")
    mails.append((to, name, number, link))


app.config["PHONEAPP_ONBOARDING_MAIL"] = senden
c = app.test_client()
LAN = {"environ_base": {"REMOTE_ADDR": "192.168.10.5"}, "base_url": "http://192.168.10.110:8080"}
check(c.post("/auth/local", json={"username": "admin", "password": "eigenes-passwort"}, **LAN).status_code == 200, "angemeldet")


def ruf(methode, pfad, soll=200, **w):
    r = c.open(pfad, method=methode, json=w, **LAN)
    j = r.get_json()
    check(r.status_code == soll, f"{methode} {pfad} -> {r.status_code} {j.get('error', '')}")
    return j


ruf("PUT", "/api/anlage/leitung/neu", neu=True, name="Amt", art="siptrunk", host="sip.example.com", benutzer="u", kennwort="k", standort=1,
    rufnummern="+4930271345\n+4930279999")
ruf("PUT", "/api/anlage/anschluss/55", neu=True, name="Empfang", standort=1, rufnummer="+4930279999")
ruf("PUT", "/api/anlage/anschluss/56", neu=True, name="Gina", standort=1)
ruf("PUT", "/api/anlage/anschluss/200", neu=True, name="Belegt", standort=1)

F = {"an": True, "server": "dc1.example.com", "konto": "leser", "kennwort": "l", "basis": "DC=x"}
g = ruf("POST", "/api/anmeldung/ad/gruppen", **F)["gruppen"]
check([(x["dn"], x["ort"]) for x in g] == [(TEST, "Gruppen"), (ALLE, "")], f"Auswahl ohne Domänen-Benutzer {g}")
P = {**F, "prov_an": True, "prov_gruppe": TEST, "prov_von": "200", "prov_bis": "202"}
check("E-Mail-Versand" in ruf("PUT", "/api/anmeldung/ad", 400, **P)["error"], "ohne Mailserver nicht einschaltbar")
os.environ.update(VM_SMTP_HOST="mail", VM_SMTP_USER="u")
ruf("PUT", "/api/anmeldung/ad", 400, **{**P, "prov_bis": "99"})
ruf("PUT", "/api/anmeldung/ad", 400, **{**P, "prov_gruppe": ""})
ruf("PUT", "/api/anmeldung/ad", **P)

v = ruf("POST", "/api/anmeldung/ad/vorschau")
e = {x["key"].split("@")[0]: (x["art"], x["nummer"], x["rufnummer"]) for x in v["einrichten"]}
check(e == {"anna": ("neu", "345", "+4930271345"), "bernd": ("neu", "201", ""), "gina": ("app", "56", "")}, f"Vorschau {e} {v['hinweise']}")
check(all(any(h.startswith(n + ": nicht eingerichtet") for h in v["hinweise"]) for n in ("Dora", "Emil")), "vergebene Nummern: ausgelassen und genannt")
check(not mails, "Vorschau verschickt nichts")
s = ruf("POST", "/api/anmeldung/ad/abgleich", kennung=v["kennung"])["stand"]
u = db.get("telrise-users", {})["users"]
print(s, {k: x["numbers"] for k, x in u.items()})
check(s["zahlen"]["mails"] == len(e) == len(mails) and s["zahlen"]["ohne_anschluss"] == 3, "Mails verschickt")
check(u["anna@example.com"]["numbers"] == ["345"] and u["bernd@example.com"]["numbers"] == ["201"] and u["clara@example.com"]["numbers"] == [], "Nummern")
a = {x["nummer"]: x for x in ruf("GET", "/api/anlage")["anschluesse"]}
check(a["345"]["rufnummer"] == "+4930271345" and a["345"]["name"] == "Anna" and not a["201"]["rufnummer"], "Anschlüsse")
to, name, nummer, link = next(m for m in mails if m[0] == ["anna@example.com"])
check(name == "App345" and nummer == "345" and "192.168.10.110%3A8080" in link and "geheim=" in link, f"QR-Code {name} {link[:60]}")

# zweiter Lauf: nichts; Bernd behält seine Nummer ohne Eintrag im AD
mails.clear()
s = ruf("POST", "/api/anmeldung/ad/abgleich")["stand"]
check(not mails and db.get("telrise-users", {})["users"]["bernd@example.com"]["numbers"] == ["201"], "jeder nur einmal, Nummer bleibt")

# selbsttätiger Lauf ohne Anfrage: neues Mitglied, Mail scheitert, dann noch einmal
LEUTE["clara"] = ("", {TEST})
kaputt = True
ab = next(x for x in __import__("gc").get_objects() if isinstance(x, adsync.Abgleich))
s = ab.ausfuehren()["stand"]
check(any("Mail" in h and "Clara" in h for h in s["hinweise"]), f"gescheiterte Mail genannt {s['hinweise']}")
kaputt = False
ab.ausfuehren()
check([m[0] for m in mails] == [["clara@example.com"]] and "192.168.10.110%3A8080" in mails[0][3], "Mail nachgeholt, Adresse gemerkt")
mails.clear()
ab.ausfuehren()
check(not mails, "danach Ruhe")

# Rufnummer steht noch bei keiner Leitung: nur aus demselben Block wie eine eingetragene
LEUTE["hanna"], LEUTE["ivo"] = ("+49 3027 1346", {TEST}), ("+49 89 123456", {TEST})
ruf("PUT", "/api/anlage/leitung/neu", neu=True, name="Fest", art="provider", host="sip2.example.com", benutzer="v", kennwort="k", standort=1,
    gerufen="fest", rufnummern="+4989123400")
s = ab.ausfuehren()["stand"]
r = {x["e164"]: x for x in ruf("GET", "/api/anlage")["rufnummern"]}
amt = r["+4930271345"]["leitung"]
check(r.get("+4930271346", {}).get("ziel") == "346" and r["+4930271346"]["leitung"] == amt, f"Block: Nummer bei der Leitung eingetragen {s['hinweise']}")
check("+4989123456" not in r and db.get("telrise-users", {})["users"]["ivo@example.com"]["numbers"] == ["456"]
      and any(h.startswith("Ivo: Anschluss 456 ohne Rufnummer") for h in s["hinweise"]), "ohne passende Leitung: interne Nummer nach dem Muster")
LEUTE["jana"] = ("+49 40 777456", {TEST})
s = ab.ausfuehren()["stand"]
check(any(h.startswith("Jana: nicht eingerichtet. Die interne Nummer 456") for h in s["hinweise"]), f"Überschneidung: ausgelassen und genannt {s['hinweise']}")
del LEUTE["jana"]
mails.clear()

# größere Gruppe: wartet auf die Vorschau, dann sind auch bekannte Benutzer dabei
LEUTE["frida"] = ("", {ALLE})
LEUTE["anna"][1].add(ALLE)
ab.ausfuehren()
ruf("PUT", "/api/anmeldung/ad", **{**P, "prov_gruppe": ALLE, "prov_bis": "299"})
s = ab.ausfuehren()["stand"]
check(not mails and any("wartet" in h for h in s["hinweise"]), "neue Gruppe wartet")
v = ruf("POST", "/api/anmeldung/ad/vorschau")
check([x["key"] for x in v["einrichten"]] == ["frida@example.com"], "bekannter Benutzer ohne Anschluss, Anna nicht noch einmal")
ruf("POST", "/api/anmeldung/ad/abgleich", kennung=v["kennung"])
check([m[0] for m in mails] == [["frida@example.com"]], "eingerichtet")

# viele auf einmal, Gruppe gelöscht
for i in range(adprov.MASSE + 1):
    LEUTE[f"p{i}"] = ("", {ALLE})
mails.clear()
check(any("angehalten" in h for h in ab.ausfuehren()["stand"]["hinweise"]) and not mails, "viele auf einmal angehalten")
del gruppen[ALLE]
check(any("nicht mehr" in h for h in ab.ausfuehren()["stand"]["hinweise"]), "Gruppe fehlt")
print("ok")
os._exit(0)
