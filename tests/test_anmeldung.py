"""Einstellungen und Routen des Tabs Anmeldung (anmeldung.py), Tab Benutzer mit AD (portal.py). Ohne echtes AD."""
import io
import json
import os
import sys
import tempfile
import threading
from contextlib import redirect_stdout
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
d = tempfile.mkdtemp()
os.environ.update(ANLAGE="asterisk", TELRISE_DEMO="", VM_CONFIG_DIR=d + "/cfg", PHONEAPP_DATA_DIR=d + "/push", TELRISE_SECRET_KEY="t",
                  VM_SPOOL_DIR=d + "/spool", MENUE_SPRACHE_ERSATZ="1", TELRISE_PUBLIC_URL="https://anlage.example.com",
                  SIP_PUBLIC_DOMAIN="example.com")
for k in ("TELRISE_WEB_PASS", "TELRISE_ANMELDUNG", "ANLAGE_KEY_FILE"):
    os.environ.pop(k, None)
import adsync
import anlage_asterisk
import anmeldung
import auth
import telrise
import push_zentrale
from anmeldung import AnmeldungFehler, Einstellungen
from db import open_db

fehler = 0


def check(cond, msg):
    global fehler
    if not cond:
        fehler += 1
        print("FEHLER:", msg)


def wirft(f, teil):
    try:
        f()
    except AnmeldungFehler as e:
        check(teil in str(e), f"Meldung „{teil}“ erwartet: {e}")
        return
    check(False, f"kein Fehler: {teil}")


# ---------------------------------------------------------------- Einstellungen
cfg = Path(tempfile.mkdtemp())
e = Einstellungen(cfg)
check(e.oidc() == {"an": False, "issuer": "", "client_id": "", "label": "Pocket ID", "admin_gruppe": "telrise-admins", "verwalter_gruppe": "",
                   "gruppe": "",
                   "stand": "", "secret_gesetzt": False}, f"Standard Pocket ID {e.oidc()}")
check(e.ad()["feld"] == "telephoneNumber" and not e.ad()["an"] and not e.ad_aktiv(), "Standard AD")
O = {"an": True, "issuer": "https://id.example.com/", "client_id": "abc", "admin_gruppe": "telrise-admins", "gruppe": "", "label": "PID"}
e.oidc_schreiben({**O, "secret": "streng geheim"})
check(e.oidc()["issuer"] == "https://id.example.com" and e.oidc_secret() == "streng geheim" and e.oidc()["secret_gesetzt"], "gespeichert")
check("streng" not in json.dumps(open_db(cfg).get("anmeldung-oidc", {})) and "streng" not in str(e.oidc()), "Secret verschlüsselt")
s1 = e.oidc()["stand"]
e.oidc_schreiben({**O, "secret": " ", "label": "Andere"})
check(e.oidc_secret() == "streng geheim" and e.oidc()["stand"] == s1, "leeres Feld lässt das Secret, Beschriftung behält den Stand")
for feld, wert in (("client_id", "neu"), ("gruppe", "g"), ("admin_gruppe", "x"), ("an", False)):
    vor = e.oidc()["stand"]
    e.oidc_schreiben({**O, feld: wert})
    check(e.oidc()["stand"] != vor, f"{feld} ändert den Stand")
wirft(lambda: e.oidc_schreiben({**O, "issuer": "https://boese.example.com"}), "Client-Secret")
e.oidc_schreiben({**O, "secret_loeschen": True})
check(e.oidc_secret() == "" and not e.oidc()["secret_gesetzt"], "Secret gelöscht")
e.oidc_schreiben({**O, "issuer": "https://andere.example.com/.well-known/openid-configuration"})
check(e.oidc()["issuer"] == "https://andere.example.com", "ohne Secret neue Adresse; Discovery-Pfad entfernt")
for b, teil in (({**O, "issuer": "http://id.example.com"}, "https://"), ({**O, "issuer": "https://u:p@id.example.com"}, "https://"),
                ({**O, "label": " Lokal "}, "vergeben"), ({**O, "client_id": ""}, "Client-ID"), ({**O, "client_id": 5}, "Text")):
    wirft(lambda: e.oidc_schreiben(b), teil)

A = {"an": True, "server": "dc1.example.com, dc2.example.com:3269", "tls": "ldaps", "konto": "cn=lesen", "basis": "DC=example,DC=com",
     "gruppe": "", "feld": "ipPhone"}
wirft(lambda: e.ad_schreiben(A), "Kennwort")
e.ad_schreiben({**A, "kennwort": " mit Rand "})
check(e.ad()["server"] == ["dc1.example.com", "dc2.example.com:3269"] and e.ad_kennwort() == " mit Rand ", "AD gespeichert")
check("Rand" not in json.dumps(open_db(cfg).get("anmeldung-ad", {})), "Kennwort verschlüsselt")
e.ad_schreiben({**A, "server": ["dc2.example.com:3269"]})
check(e.ad_kennwort() == " mit Rand ", "Server weglassen braucht kein Kennwort")
wirft(lambda: e.ad_schreiben({**A, "server": "boese.example.com"}), "Kennwort")
wirft(lambda: e.ad_werte({**A, "server": "boese.example.com"}), "Kennwort")
for b, teil in (({**A, "ca": "Unsinn"}, "PEM"), ({**A, "ca": "-----BEGIN PRIVATE KEY-----"}, "PEM"), ({**A, "tls": "keine"}, "LDAPS"),
                ({**A, "feld": "mobile"}, "telephoneNumber"), ({**A, "server": "dc 1/x"}, "Server"), ({**A, "server": "dc1:99999"}, "Server"),
                ({**A, "basis": ""}, "Suchbasis")):
    wirft(lambda: e.ad_schreiben({**b, "kennwort": "x"}), teil)
check(not e.ad_aktiv(), "aktiv erst nach der ersten Übernahme")
e.ad_frei_setzen()
check(e.ad_aktiv() and e.ad_kennwort() == " mit Rand ", "frei")

# ---------------------------------------------------------------- Routen


class Ami:
    def command(self, cmd):
        return ""


anlage_asterisk.ami_verbindung = lambda: Ami()
anlage_asterisk.Halten.start = lambda self: None
push_zentrale.Wache.starten = lambda self: None
PW = "eigenes-passwort"
(Path(d) / "cfg").mkdir(parents=True, exist_ok=True)
db = open_db(Path(d) / "cfg")
db.put("anmeldung", {"hash": auth.passwort_hash(PW)})
personen = []
warten = None


def lesen(w, **_):
    if warten:
        warten[0].set()
        warten[1].wait(5)
    if isinstance(personen, Exception):
        raise personen
    return adsync.Gelesen([dict(p) for p in personen])


adsync.Abgleich.__init__.__defaults__ = (lesen,)
adsync.lesen = lesen
app = telrise.create_app(anlage_asterisk.KeineCme())
c = app.test_client()
c.environ_base["REMOTE_ADDR"] = "192.168.10.5"
check(c.get("/api/anmeldung/ad").status_code == 401, "ohne Anmeldung 401")
check(c.post("/auth/local", json={"username": "admin", "password": PW}).status_code == 200, "Anmeldung admin")


def ruf(art, pfad, soll=200, **b):
    r = getattr(c, art)(pfad, json=b)
    check(r.status_code == soll, f"{art} {pfad}: {r.status_code} {r.get_data(as_text=True)[:200]}")
    return r.get_json()


o = ruf("get", "/api/anmeldung/oidc")
check(o["callbacks"] == ["https://anlage.example.com/auth/callback/oidc"] and "stand" not in o,
      f"Callback-Adressen {o}")
os.environ.update(TELRISE_PUBLIC_URL="", SIP_GW_NAME="telefon.example.com")
app.config["REDUNDANZ"].z["partner_info"] = {"web": "https://telefon2.example.com"}
o = ruf("get", "/api/anmeldung/oidc")
check(o["callbacks"] == [f"https://{n}.example.com/auth/callback/oidc" for n in ("telefon", "telefon2")], f"Callback mit Namen, beide Server {o}")
check(o["ohne_zertifikat"] == [], "beide mit Zertifikat")
app.config["REDUNDANZ"].z["partner_info"] = {"web": "http://192.168.10.6:8080", "name": "telefon2.example.com"}
os.environ["SIP_GW_NAME"] = ""
db_ = open_db(Path(d) / "cfg")
db_.put("telrise-acme", {"domains": ["example.com", "telefon.example.com"]})
o = ruf("get", "/api/anmeldung/oidc")
check(o["callbacks"] == [f"https://{n}.example.com/auth/callback/oidc" for n in ("telefon", "telefon2")]
      and o["ohne_zertifikat"] == ["telefon.example.com", "telefon2.example.com"], f"ohne Zertifikat trotzdem Namen {o}")
db_.put("telrise-acme", {})
del app.config["REDUNDANZ"].z["partner_info"]
os.environ.update(TELRISE_PUBLIC_URL="https://anlage.example.com", SIP_GW_NAME="")
o = ruf("put", "/api/anmeldung/oidc", **O, secret="ganzgeheim")
check("ganzgeheim" not in json.dumps(o) and o["secret_gesetzt"], "Antwort ohne Secret")
ruf("put", "/api/anmeldung/oidc", 400, **{**O, "issuer": "x"})
check(c.put("/api/anmeldung/oidc", json=[1]).status_code == 400, "Liste statt Objekt")
ruf("post", "/api/anmeldung/oidc/pruefen", 400, issuer="https://127.0.0.1:9")

for nr, name in (("21", "Anna"), ("22", "Bert")):
    ruf("put", f"/api/anlage/anschluss/{nr}", neu=True, name=name, standort=1)
ruf("post", "/api/anmeldung/ad/abgleich", 400)
a = ruf("put", "/api/anmeldung/ad", **A, kennwort="adgeheim")
check("adgeheim" not in json.dumps(a) and a["kennwort_gesetzt"] and not a["frei"], "AD-Antwort ohne Kennwort")
check("Vorschau" in ruf("post", "/api/anmeldung/ad/abgleich", 400)["error"], "erst die Vorschau")


def person(g, nummer="", mail=None):
    return {"guid": g, "mail": mail or f"{g}@example.com", "name": g.upper(), "nummer": nummer}


personen = [person("a", "21"), person("b", "77")]
v = ruf("post", "/api/anmeldung/ad/vorschau")
check(v["zahlen"]["neu"] == 2 and v["zahlen"]["von_aussen"] == 1 and not db.get("telrise-users", {}).get("users"), f"Vorschau schreibt nicht {v}")
personen[1]["nummer"] = "22"
check("geändert" in ruf("post", "/api/anmeldung/ad/abgleich", 409, kennung=v["kennung"])["error"], "veraltete Vorschau")
check(not ruf("get", "/api/anmeldung/ad")["frei"], "409 gibt nicht frei")
v = ruf("post", "/api/anmeldung/ad/vorschau")
aus = io.StringIO()
with redirect_stdout(aus):
    ruf("post", "/api/anmeldung/ad/abgleich", kennung=v["kennung"])
check("2 neu" in aus.getvalue() and "example.com" not in aus.getvalue(), f"Protokoll nur Zahlen: {aus.getvalue()}")
a = ruf("get", "/api/anmeldung/ad")
check(a["frei"] and a["stand"]["ok"] and a["stand"]["zahlen"]["neu"] == 2, f"Stand {a}")
aliase = (Path(d) / "push" / "sip-aliases")
check(aliase.exists() and "a@example.com" in aliase.read_text() or "a 21" in aliase.read_text(), "SIP-Adressen geschrieben")


def benutzer():
    return {u["key"]: u for u in ruf("get", "/api/users")["users"]}


u = benutzer()
check(u["a@example.com"]["numbers"] == ["21"] and u["a@example.com"]["ad"] and not u["a@example.com"]["hand"]
      and u["a@example.com"]["name"] == "A", f"Tab Benutzer {u.get('a@example.com')}")
check("guid" not in json.dumps(u), "keine GUID in der Antwort")

# von Hand, wieder aus dem AD, Entfernen
ruf("put", "/api/users/a@example.com", numbers=["21"], sip_domain="")
check(not benutzer()["a@example.com"]["hand"], "Speichern ohne geänderte Nummern bleibt AD")
ruf("put", "/api/users/a@example.com", numbers=["22"])
ruf("post", "/api/anmeldung/ad/abgleich")
check(benutzer()["a@example.com"]["numbers"] == ["22"] and benutzer()["a@example.com"]["hand"], "Hand geht vor")
ruf("delete", "/api/users/a@example.com/zuordnung")
check(benutzer()["a@example.com"]["numbers"] == ["21"] and not benutzer()["a@example.com"]["hand"], "wieder aus dem AD")
ruf("put", "/api/users/a@example.com", numbers=[])
check("a@example.com" in db.get("telrise-users", {})["users"], "ohne Nummern bleibt der AD-Eintrag stehen")
ruf("delete", "/api/users/a@example.com/zuordnung")
ruf("delete", "/api/users/a@example.com", 400)
ruf("delete", "/api/users/fehlt@example.com/zuordnung", 400)
ruf("put", "/api/users/b@example.com", numbers=["21"])
ruf("put", "/api/users/a@example.com", numbers=[])
ruf("delete", "/api/users/a@example.com/zuordnung", 400)       # 21 gehört jetzt b
ruf("delete", "/api/users/b@example.com/zuordnung")
ruf("delete", "/api/users/a@example.com/zuordnung")

# gesperrt
personen = [person("b", "22")]
ruf("post", "/api/anmeldung/ad/abgleich")
u = benutzer()["a@example.com"]
check(u["gesperrt"] and u["numbers"] == [], f"gesperrt {u}")
ruf("put", "/api/users/a@example.com", 400, numbers=["21"])
ruf("delete", "/api/users/a@example.com/zuordnung", 400)
ruf("delete", "/api/users/a@example.com")
check("a@example.com" not in benutzer(), "gesperrter Benutzer entfernt")

# Fehler ändert nichts, steht in der Karte
vor = db.get("telrise-users", {})
personen = adsync.AdFehler("Das AD antwortet nicht rechtzeitig.")
ruf("post", "/api/anmeldung/ad/abgleich", 400)
s = ruf("get", "/api/anmeldung/ad")["stand"]
check(db.get("telrise-users", {}) == vor and not s["ok"] and "rechtzeitig" in s["fehler"], "Fehler")

# Massensperre
personen = [person(f"m{i}") for i in range(6)] + [person("b", "22")]
ruf("post", "/api/anmeldung/ad/abgleich")
personen = [person("b", "22")]
check("Angehalten" in ruf("post", "/api/anmeldung/ad/abgleich", 409)["error"], "Massensperre hält an")
check(not benutzer()["m1@example.com"]["gesperrt"] and "Angehalten" in ruf("get", "/api/anmeldung/ad")["stand"]["fehler"], "nichts geändert")
v = ruf("post", "/api/anmeldung/ad/vorschau")
check(v["massensperre"] and v["zahlen"]["gesperrt"] == 6, "Vorschau nennt sie")
ruf("post", "/api/anmeldung/ad/abgleich", kennung=v["kennung"])
check(benutzer()["m1@example.com"]["gesperrt"], "bestätigt")

# nie zwei gleichzeitig
warten = (threading.Event(), threading.Event())
abgleich = []
zweiter = app.test_client()
zweiter.environ_base["REMOTE_ADDR"] = "192.168.10.5"
zweiter.post("/auth/local", json={"username": "admin", "password": PW})
t = threading.Thread(target=lambda: abgleich.append(zweiter.post("/api/anmeldung/ad/vorschau", json={}).status_code))
t.start()
warten[0].wait(5)
check("läuft gerade" in ruf("post", "/api/anmeldung/ad/abgleich", 409)["error"], "zweiter Abgleich abgelehnt")
warten[1].set()
t.join()
warten = None
check(abgleich == [200], "der erste lief durch")

# Bindung lösen
x = db.get("telrise-users", {})
x["users"]["nur@example.com"] = {"numbers": [], "sub": {"issuer": "i", "sub": "s"}}
db.put("telrise-users", x)
check(benutzer()["nur@example.com"]["gebunden"], "Bindung angezeigt")
ruf("delete", "/api/users/nur@example.com/bindung")
check("nur@example.com" not in db.get("telrise-users", {})["users"], "leerer Eintrag weg")
check(c.get("/static/anmeldung.js").status_code == 200, "Skript")

# ---------------------------------------------------------------- mit CME und mit festem Passwort: nichts davon
from flask import Flask
leer = Flask("x")
leer.config["AUTH"] = {"einmal": False}
anmeldung.register(leer, None, cfg, False)
check([r.rule for r in leer.url_map.iter_rules()] == ["/static/<path:filename>"], "ohne Installation keine Routen")

print("FEHLER" if fehler else "ok", "test_anmeldung")
sys.exit(1 if fehler else 0)
