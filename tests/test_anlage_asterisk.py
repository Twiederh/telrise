"""Betrieb ohne CME: Anschlüsse, Gruppen, Standorte und Geräte (anlage_asterisk.py)"""
import contextlib, io, os, sys, tempfile, threading, time
from pathlib import Path
d = tempfile.mkdtemp()
os.environ.update(ANLAGE="asterisk", TELRISE_ANMELDUNG="offen", TELRISE_DEMO="", VM_CONFIG_DIR=d + "/cfg", PHONEAPP_DATA_DIR=d + "/push",
                  VM_SPOOL_DIR=d + "/spool", VM_HOST_IP="192.168.10.110", SIP_DOMAIN="anlage.test", VM_AMI_SECRET="probe", SIP_GW_NAME="")
os.environ.pop("CME_HOST", None)
os.environ["MENUE_SPRACHE_ERSATZ"] = "1"           # Sprachausgabe: 1 s Stille statt Piper
os.environ.update(SPRACHE_HOST="127.0.0.1", SPRACHE_PORT="9")   # Spracherkennung: niemand hört dort
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
import anlage_asterisk
import telrise


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


class Ami:
    """Asterisk-Attrappe: zählt das Neuladen"""
    def __init__(self):
        self.befehle, self.kaputt, self.ausgabe = [], False, {}

    def command(self, cmd):
        if self.kaputt:
            raise ConnectionError("Asterisk startet noch")
        if " show " in cmd or cmd == "confbridge list":
            return self.ausgabe.get(cmd, "")
        self.befehle.append(cmd)
        return ""


ami = Ami()
anlage_asterisk.ami_verbindung = lambda: ami
anlage_asterisk.Halten.start = lambda self: None        # keine Verbindung im Test

gefragt = []
class Router(anlage_asterisk.KeineCme):
    def show(self, *a, **k):
        gefragt.append(a)
        return super().show(*a, **k)


app = telrise.create_app(Router())
c = app.test_client()
an = app.config["ANLAGE"]


def put(art, key, /, **w):
    r = c.put(f"/api/anlage/{art}/{key}", json=w)
    return r.status_code, r.get_json()


def ok(art, key, /, **w):
    s, j = put(art, key, **w)
    check(s == 200 and j["ok"], f"{art} {key} gespeichert {j.get('error', '')}")


def nein(art, key, teil, /, **w):
    s, j = put(art, key, **w)
    check(s == 400 and teil in j["error"], f"abgelehnt: {art} {key} {w} -> {j.get('error')}")


# --- Grundzustand ---
m = c.get("/api/meta").get_json()
check(m["anlage"] == "asterisk" and m["tabs"] == ["anlage", "softphone", "users", "phonebook", "recording", "fax", "jitsi"], "/api/meta")
j = c.get("/api/anlage").get_json()
check([s["name"] for s in j["standorte"]] == ["Zentrale"] and j["standorte"][0]["id"] == 1, "Standort 1 ist da")
check(j["anschluesse"] == j["gruppen"] == j["rufnummern"] == j["leitungen"] == [], "sonst leer")

# --- Anschlüsse ---
ok("anschluss", "21", neu=True, name="Thomas", standort=1)
ok("anschluss", "22", neu=True, name="Küche", standort=1)
ok("anschluss", "23", neu=True, name="Flur", standort=1)
nein("anschluss", "21", "schon", neu=True, name="Doppelt", standort=1)
for falsch in ("7", "123456", "021", "110", "112", "115", "11", "2a", "*8"):
    nein("anschluss", falsch, "Nummer", neu=True, name="x", standort=1)
nein("anschluss", "24", "Standort", neu=True, name="x", standort=9)
nein("anschluss", "24", "gibt es nicht", name="x", standort=1)
nein("anschluss", "24", "Name", neu=True, name="", standort=1)
nein("anschluss", "21", "Rufnummer", name="x", standort=1, abgehend="+4930271234")
ok("anschluss", "22", name="Küche unten", standort=1)

# --- Gruppen ---
ok("gruppe", "30", neu=True, name="Alle", mitglieder=["21", "22"], sekunden=25)
nein("gruppe", "21", "schon", neu=True, name="x", mitglieder=["22"])
nein("anschluss", "30", "schon", neu=True, name="x", standort=1)
nein("gruppe", "31", "Mitglied", neu=True, name="x", mitglieder=[])
nein("gruppe", "31", "99", neu=True, name="x", mitglieder=["99"])
nein("gruppe", "31", "doppelt", neu=True, name="x", mitglieder=["21", "21"])
nein("gruppe", "31", "Sekunden", neu=True, name="x", mitglieder=["21"], sekunden=1)
nein("gruppe", "31", "Sekunden", neu=True, name="x", mitglieder=["21"], sekunden="viel")

# --- Standorte ---
s, j = put("standort", "neu", name="Lager", vorwahl="03027")
check(s == 200 and j["id"] == 2, "zweiter Standort")
check([x["vorwahl"] for x in c.get("/api/anlage").get_json()["standorte"]] == ["", "3027"], "Vorwahl ohne führende Null")
nein("standort", "neu", "Vorwahl", name="x", vorwahl="abc")
nein("standort", "9", "gibt es nicht", name="x")
check(c.delete("/api/anlage/standort/1").status_code == 400, "Standort mit Anschlüssen bleibt")
check(c.delete("/api/anlage/standort/2").get_json()["ok"], "leerer Standort gelöscht")
check(c.delete("/api/anlage/standort/1").status_code == 400, "der letzte Standort bleibt")
check(c.put("/api/anlage/fremd/1", json={}).status_code == 404, "unbekannte Art")
check(c.get("/api/anlage").get_json()["einstellungen"] == {"hinweis_ruf": True, "amt": False, "fuer_nummer": "durchwahl"}, "Hinweis-Anruf ab Werk an")
st = c.get("/api/setup").get_json()
check(st["ok"] and [x["id"] for x in st["rows"]][-2:] == ["platz", "cve"] and st["rows"][0]["id"] == "einrichtung"
      and st["rows"][0]["link"] == "/einrichtung" and c.get("/static/setup.js").status_code == 200, "Statusseite ohne CME")
check(c.put("/api/anlage/einstellungen", json={"hinweis_ruf": "nein"}).status_code == 400, "nur Wahr oder Falsch")
check(c.put("/api/anlage/einstellungen", json={"hinweis_ruf": False}).get_json()["ok"]
      and c.get("/api/anlage").get_json()["einstellungen"] == {"hinweis_ruf": False, "amt": False, "fuer_nummer": "durchwahl"}, "Hinweis-Anruf abgeschaltet")
check(c.put("/api/anlage/anschluss/21", json=[1]).status_code == 400, "kein Objekt im Aufruf")

# Haken „Verfügbarkeit anzeigen“: Liste „Kollegen“
def kollegen(nr): return next(a["kollegen"] for a in c.get("/api/anlage").get_json()["anschluesse"] if a["nummer"] == nr)
_a21 = next(a for a in c.get("/api/anlage").get_json()["anschluesse"] if a["nummer"] == "21")
_b21 = {k: _a21[k] for k in ("name", "standort", "abgehend")}
check(kollegen("21") is True, "ab Werk in der Liste Kollegen")
check(c.put("/api/anlage/anschluss/21", json={**_b21, "kollegen": False}).get_json()["ok"] and kollegen("21") is False, "Haken aus")
check(c.put("/api/anlage/anschluss/21", json=_b21).get_json()["ok"] and kollegen("21") is False, "ohne das Feld bleibt es")
check(c.put("/api/anlage/anschluss/21", json={**_b21, "kollegen": "x"}).status_code == 400, "Haken nur wahr oder falsch")
check(c.put("/api/anlage/anschluss/21", json={**_b21, "kollegen": True}).get_json()["ok"] and kollegen("21") is True, "Haken an")

# --- Geräte ---
G = "/api/phoneapp/mobiles"
check(c.post(G, json={"name": "LABa", "dn": "21"}).get_json()["ok"], "App angelegt")
check(c.post(G, json={"name": "LABgig", "dn": "21", "art": "telefon"}).get_json()["ok"], "Telefon angelegt")
r = c.post(G, json={"name": "LABx", "dn": "99"})
check(r.status_code == 400 and "99" in r.get_json()["error"], "unbekannter Anschluss")
check(c.post(G, json={"name": "LABx", "dn": "30"}).status_code == 400, "Geräte gehören zu Anschlüssen, nicht zu Gruppen")
check(c.post(G, json={"name": "LABx", "dn": "21", "art": "fax"}).status_code == 400, "unbekannte Art")
liste = c.get(G)
check({x["name"]: x["art"] for x in liste.get_json()["devices"]} == {"LABa": "app", "LABgig": "telefon"}, "Art in der Liste")
check("password" not in liste.get_data(as_text=True), "Liste ohne Kennwort")
check("password" not in c.get("/api/anlage").get_data(as_text=True), "Anlage ohne Kennwort")
z = c.get(G + "/LABgig/zugang").get_json()
check(z["ok"] and z["server"] == "192.168.10.110" and z["port"] == 5062 and z["domain"] == "anlage.test"
      and z["username"] == "LABgig" and z["number"] == "21" and len(z["password"]) == 12, "Zugangsdaten zum Abtippen")
check(z["password"] not in c.get(G).get_data(as_text=True), "Kennwort nicht in der Liste")
r = c.get(G + "/LABgig/zugang")
check(r.status_code == 400 and "neues" in r.get_json()["error"], "nur einmal sichtbar")
c.post(G + "/LABgig/password", json={})
z2 = c.get(G + "/LABgig/zugang").get_json()
check(z2["ok"] and z2["password"] != z["password"], "nach neuem Kennwort wieder einmal")
check(c.get(G + "/LABa/zugang").status_code == 400, "Apps bekommen einen QR-Code statt Zugangsdaten")
check(c.post(G + "/LABgig/onboarding", json={}).status_code == 400, "Telefone bekommen keinen QR-Code")
# Fremdgerät, das als App angelegt ist (Gigaset auf „telefon“, 19.12.): Nach einem neuen Kennwort gibt es die Daten einmal
check(c.post(G + "/LABa/password", json={}).get_json()["ok"], "neues Kennwort für eine App")
z = c.get(G + "/LABa/zugang").get_json()
check(z["ok"] and z["username"] == "LABa" and len(z["password"]) == 12, "Zugangsdaten auch für als App angelegte Geräte")
check(c.get(G + "/LABa/zugang").status_code == 400, "auch dort nur einmal")
check(c.post(G + "/LABa/art", json={"art": "fax"}).status_code == 400, "unbekannte Art abgelehnt")
check(c.post(G + "/LABa/art", json={"art": "telefon"}).get_json()["ok"]
      and {x["name"]: x["art"] for x in c.get(G).get_json()["devices"]}["LABa"] == "telefon", "App als Telefon führen")
check(c.get(G + "/LABa/zugang").status_code == 400, "die Art zu ändern zeigt das Kennwort nicht noch einmal")
check(c.post(G + "/LABa/art", json={"art": "app"}).get_json()["ok"]
      and {x["name"]: x["art"] for x in c.get(G).get_json()["devices"]}["LABa"] == "app", "und zurück zur App")
check(c.post(G + "/gibtsnicht/art", json={"art": "app"}).status_code == 400, "Art: unbekanntes Gerät")
# Einrichtungs-Link: ohne Zertifikat mit der IP des Servers, http zu einem Namen lassen iOS und macOS nicht zu
from urllib.parse import urlparse, parse_qs
def link_url(basis):
    with contextlib.redirect_stdout(io.StringIO()):
        r = c.post(G + "/LABa/onboarding", json={}, base_url=basis).get_json()
    return parse_qs(urlparse(r["link"]).query)["url"][0]
check(link_url("http://telefon.example.com:8080") == "http://192.168.10.110:8080", "Link über http: IP statt Name")
check(link_url("http://192.168.10.50:8080") == "http://192.168.10.50:8080", "Link über http: IP bleibt")
check(link_url("https://telefon.example.com") == "https://telefon.example.com", "Link über https: Name bleibt")
os.environ["TELRISE_PUBLIC_URL"] = "https://telrise.example.com/"
check(link_url("http://telefon.example.com:8080") == "https://telrise.example.com", "TELRISE_PUBLIC_URL gilt vor allem")
os.environ["TELRISE_PUBLIC_URL"] = "http://telrise.example.com:8080"
check(link_url("http://telefon.example.com:8080") == "http://192.168.10.110:8080", "auch TELRISE_PUBLIC_URL mit http: IP")
del os.environ["TELRISE_PUBLIC_URL"]
import servername
_zeigt, _alt = servername.zeigt_hierher, {k: os.environ.get(k) for k in ("SIP_GW_NAME", "TRAEFIK_IP")}
os.environ.update(SIP_GW_NAME="telefon.example.com", TRAEFIK_IP="10.0.0.14")
servername.zeigt_hierher = lambda name, ip: True
check(link_url("http://192.168.10.110:8080") == "https://telefon.example.com", "mit Zertifikat: https auch beim Aufruf über die IP")
servername.zeigt_hierher = lambda name, ip: False
check(link_url("http://192.168.10.110:8080") == "http://192.168.10.110:8080", "Name im eigenen Netz nicht auflösbar: IP bleibt")
servername.zeigt_hierher = _zeigt
for _k, _v in _alt.items():
    os.environ.pop(_k)
    if _v is not None:
        os.environ[_k] = _v
check(c.post(G + "/LABa/number", json={"dn": "22"}).get_json()["number"] == "22", "Nummer ändern")
c.post(G + "/LABa/number", json={"dn": "21"})
pw = Path(d + "/push/flexisip-passwd").read_text()
check("21@anlage.test md5:" in pw and "; LABa" in pw and "; LABgig" in pw, "Kamailio bekommt beide Geräte")
check("jabber-token" not in pw, "Token-Eintrag nur für Jabber")
from db import open_db as _odb  # noqa: E402
import hashlib as _hl  # noqa: E402
from jabber_sso import token as _jt  # noqa: E402
_m = _odb(d + "/cfg").get("telrise-phoneapp-mobile", {})
_alt = dict(_m["LABa"])
_odb(d + "/cfg").put("telrise-phoneapp-mobile", {**_m, "LABa": {**_alt, "art": "telefon", "cisco": {"modell": "jabber", "mac": "CSFLABA", "port": 1, "leitungen": [{"nummer": "21"}]}}})
c.post(G + "/LABa/number", json={"dn": "22"})
pw = Path(d + "/push/flexisip-passwd").read_text()
check(f"token@jabber md5:{_hl.md5(_jt('LABa', _alt['password']).encode()).hexdigest()} ; jabber-token.LABa" in pw, "Jabber: MD5 des Tokens für Kamailio")
_odb(d + "/cfg").put("telrise-phoneapp-mobile", _m)
c.post(G + "/LABa/number", json={"dn": "22"})
c.post(G + "/LABa/number", json={"dn": "21"})
ger = {a["nummer"]: [g["name"] for g in a["geraete"]] for a in c.get("/api/anlage").get_json()["anschluesse"]}
check(ger == {"21": ["LABa", "LABgig"], "22": [], "23": []}, f"Geräte je Anschluss {ger}")

# --- Postfächer ---
def nachricht(box, ordner, n):
    o = Path(d + f"/spool/default/{box}/{ordner}")
    o.mkdir(parents=True, exist_ok=True)
    (o / f"msg{n:04d}.txt").write_text(f"[message]\ncallerid=<22>\norigtime=1\nmsg_id={box}{ordner}{n}\nduration=2\n")


def fach(nr):
    return next((p for p in c.get("/api/anlage").get_json()["postfaecher"] if p["nummer"] == nr), None)


AN = {"eingeschaltet": True}
nein("postfach", "21", "PIN", **AN)
for pin in ("123", "12345678901", "12a4", "١٢٣٤", 1234):
    nein("postfach", "21", "PIN", **AN, pin=pin)
for sek in (4, 121, "viel", True):
    nein("postfach", "21", "Klingelzeit", **AN, pin="0471", sekunden=sek)
for adr in ("a,b@example.org", "a@example.org\nx", "keine", "a|b@example.org"):
    nein("postfach", "21", "E-Mail", **AN, pin="0471", email=adr)
nein("postfach", "99", "gibt es nicht", **AN, pin="0471")
nein("postfach", "21", "ja oder nein", eingeschaltet="x", pin="0471")
check(c.get("/api/anlage").get_json()["postfaecher"] == [], "nichts davon gespeichert")
vorher = len(ami.befehle)
ok("postfach", "21", **AN, pin="0471", sekunden=15, email="a@example.org")
check(sorted(ami.befehle[vorher:]) == ["dialplan reload", "module reload app_voicemail.so"], f"nur Neuladen {ami.befehle[vorher:]}")
ok("postfach", "21", **AN, sekunden=15, email="a@example.org")
check(len(ami.befehle) == vorher + 2, "zweimal dasselbe lädt nichts neu")
mb = Path(d + "/cfg/mailboxes.conf")
check("21 => 0471,Thomas,a@example.org,," in mb.read_text() and mb.stat().st_mode & 0o777 == 0o640, "Datei für Asterisk, PIN behalten")
check(fach("21") == {"nummer": "21", "eingeschaltet": True, "sekunden": 15, "email": "a@example.org", "neu": 0, "alt": 0}, f"{fach('21')}")
check("0471" not in c.get("/api/anlage").get_data(as_text=True) and '"pin"' not in c.get("/api/anlage").get_data(as_text=True), "PIN nie in der Antwort")
check(c.get("/api/anlage").get_json()["mail"] is False, "kein Mailserver")

# am Telefon geänderte PIN: gilt weiter, bis hier eine neue gesetzt wird
geheim = Path(d + "/spool/default/21/secret.conf")
geheim.parent.mkdir(parents=True, exist_ok=True)
geheim.write_text("[general]\npassword=9999\n")
ok("postfach", "21", **AN, sekunden=20)
check(geheim.exists() and fach("21")["email"] == "a@example.org", "Änderung ohne PIN und E-Mail behält beides")
vorher = len(ami.befehle)
ok("postfach", "21", **AN, pin="0471")
check(not geheim.exists() and "module reload app_voicemail.so" in ami.befehle[vorher:], "neue PIN gilt, auch wenn sie hier schon stand")

for n in range(2):
    nachricht("21", "INBOX", n)
nachricht("21", "Old", 0)
nachricht("22", "INBOX", 0)
check((fach("21")["neu"], fach("21")["alt"]) == (2, 1), "Zahl der Nachrichten")
ok("postfach", "21", eingeschaltet=False)
check("21 =>" not in mb.read_text() and (fach("21")["eingeschaltet"], fach("21")["neu"]) == (False, 2), "abgeschaltet: Nachrichten bleiben")
ok("postfach", "21", **AN)
check("21 => 0471," in mb.read_text(), "wieder an: PIN von vorher")
ok("postfach", "30", **AN, pin="5555")
check("30 => 5555,Alle," in mb.read_text(), "Postfach einer Gruppe")
ok("anschluss", "23", name="Flur, neu", standort=1)
ok("postfach", "23", eingeschaltet=False)
check(fach("23") is None, "nie eingeschaltet: nichts gespeichert")

ok("postfach", "23", **AN, pin="1234")
for n in range(2):
    nachricht("23", "INBOX", n)
_db = app.config["ANLAGE"].db
_db.put("telrise-users", {"users": {"a@example.com": {"numbers": ["23"], "zuordnung": "hand", "ad": {"guid": "1"}},
                                    "b@example.com": {"numbers": ["23", "21"], "zuordnung": "hand", "ad": {"guid": "2"}}}})
r = c.delete("/api/anlage/anschluss/23")
check(r.status_code == 400 and "2 Nachrichten" in r.get_json()["error"] and fach("23")["neu"] == 2, "Löschen nennt die Nachrichten")
check(c.delete("/api/anlage/anschluss/23?nachrichten=1").get_json()["ok"] and fach("23") is None
      and not Path(d + "/spool/default/23").exists() and Path(d + "/spool/default/22").exists(), "gelöscht samt Nachrichten")
_u = _db.get("telrise-users", {})["users"]
check(_u["a@example.com"]["numbers"] == [] and _u["a@example.com"]["zuordnung"] == "ad"
      and _u["b@example.com"]["numbers"] == ["21"] and _u["b@example.com"]["zuordnung"] == "hand", "gelöschter Anschluss gehört niemandem mehr")
_db.put("telrise-users", {})
ok("anschluss", "23", neu=True, name="Flur", standort=1)
check(c.delete("/api/anlage/postfach/21").status_code == 404, "Postfächer werden abgeschaltet, nicht gelöscht")

# --- Löschen ---
r = c.delete("/api/anlage/anschluss/21").get_json()
check(not r["ok"] and all(t in r["error"] for t in ("LABa", "LABgig", "30")), f"Löschen nennt die Hindernisse: {r.get('error')}")
check(c.delete("/api/anlage/anschluss/23").get_json()["ok"], "freier Anschluss gelöscht")
check(c.delete("/api/anlage/anschluss/23").status_code == 400, "zweimal löschen geht nicht")

# --- Wählplan ---
f = Path(d + "/cfg/extensions_anlage.conf")
check("exten => 21,1," in f.read_text() and "exten => 23,1," not in f.read_text(), "Wählplan geschrieben")
check(ami.befehle.count("module reload res_pjsip.so") == 1 and set(ami.befehle) == {"dialplan reload", "module reload res_pjsip.so", "module reload app_voicemail.so", "module reload app_confbridge.so", "moh reload", "module reload app_queue.so"},
      "Leitungen nur beim Start geladen, danach nur der Wählplan")
n = len(ami.befehle)
ok("anschluss", "22", name="Küche", standort=1)
ok("anschluss", "22", name="Küche", standort=1)
check(len(ami.befehle) == n + 1, "gleiches Speichern lädt nicht noch einmal")
ami.kaputt = True
s, j = put("anschluss", "22", name="Keller", standort=1)
check(s == 200 and "Asterisk" in j["warnung"], f"gespeichert, obwohl Asterisk fehlt: {j['warnung']}")
check("Asterisk" in c.get("/api/anlage").get_json()["meldung"], "Meldung in der Oberfläche")
ami.kaputt = False
an.schreiben()
check(len(ami.befehle) == n + 2 and not c.get("/api/anlage").get_json()["meldung"], "Neuladen wird nachgeholt")

# --- Leitungen ---
PW = "Streng;Geheim-4711"
pj = Path(d + "/cfg/pjsip_anlage.conf")
def leitungen():
    return {x["id"]: x for x in c.get("/api/anlage").get_json()["leitungen"]}
protokoll = io.StringIO()
with contextlib.redirect_stdout(protokoll), contextlib.redirect_stderr(protokoll):
    s, j = put("leitung", "neu", name="Amt", art="provider", standort=1, host="sip.example.net", benutzer="konto1", kennwort=PW)
    antwort = c.get("/api/anlage").get_data(as_text=True)
check(s == 200 and j["id"] == 1, f"Leitung angelegt {j}")
l = leitungen()[1]
check({k: l[k] for k in ("port", "transport", "anmelden", "format", "gerufen", "absender", "ausland", "minuten", "gleichzeitig")}
      == {"port": 5060, "transport": "udp", "anmelden": 1, "format": "e164", "gerufen": "to", "absender": "pai", "ausland": 0,
          "minuten": 120, "gleichzeitig": 2}, "Vorgaben für Provider")
check(l["kennwort_gesetzt"] and l["kennwort_lesbar"] and "kennwort" not in l, "Kennwort nur als Zustand")
check(ami.befehle[-1] == "module reload res_pjsip.so", "Leitungen neu geladen")
s, j = put("leitung", "neu", name="Box", art="fritzbox", standort=1, host="192.168.10.1", benutzer="620", kennwort=PW + "2")
l = leitungen()[2]
check((l["format"], l["gerufen"], l["absender"]) == ("national", "fest", "konto"), "Vorgaben für Fritz!Box")
s, j = put("leitung", "neu", name="TK", art="trunk", standort=1, host="10.0.0.5")
check(s == 200 and leitungen()[3]["anmelden"] == 0 and not leitungen()[3]["kennwort_gesetzt"], "TK-Anlage ohne Anmeldung")
# Art wechseln (Assistent „Ändern“: Fritz!Box → TK-Anlage): Vorgaben der neuen Art statt der alten Werte
s, j = put("leitung", "neu", name="Wechsel", art="fritzbox", standort=1, host="192.168.10.2", benutzer="621", kennwort=PW)
wid = j["id"]
s, j = put("leitung", str(wid), art="trunk", name="Wechsel", host="192.168.10.3", benutzer="621", kennwort="")
l = leitungen()[wid]
check(s == 200 and (l["anmelden"], l["gerufen"], l["absender"], l["format"]) == (0, "ruri", "from", "e164"),
      f"Art gewechselt: Vorgaben der TK-Anlage ({s} {j} {l})")
s, j = put("leitung", str(wid), art="trunk", name="Wechsel", host="192.168.10.3", gerufen="to")
check(s == 200 and leitungen()[wid]["gerufen"] == "to" and leitungen()[wid]["anmelden"] == 0, "gleiche Art: eigene Werte bleiben")
check(c.delete(f"/api/anlage/leitung/{wid}").status_code == 200, "Wechsel-Leitung gelöscht")
# Rufnummern des Anbieters an der Leitung (Auswahl bei den Anschlüssen)
s, j = put("leitung", "3", rufnummern="+49 3027 1111, 4930271112;030271113")
check(s == 200 and leitungen()[3]["nummern"] == ["+4930271111", "+4930271112", "+4930271113"], f"Rufnummern der Leitung ({s} {j})")
s, j = put("leitung", "3", rufnummern="+4930271111, Unsinn")
check(s == 400 and "Unsinn" in j["error"] and len(leitungen()[3]["nummern"]) == 3, "ungültige Rufnummer abgelehnt, nichts geändert")
s, j = put("leitung", "3", rufnummern="")
check(s == 200 and leitungen()[3]["nummern"] == [], "Rufnummern geleert")
def klartext():
    for f in Path(d).rglob("*"):
        if f.is_file() and f != pj and "Geheim-4711".encode() in f.read_bytes():
            yield f.name
check(list(klartext()) == [] and "Geheim-4711" not in antwort + protokoll.getvalue(), "Klartext nirgends außer in der Datei für Asterisk")
check("password = Streng\\;Geheim-4711\n" in pj.read_text() and pj.stat().st_mode & 0o777 == 0o640, "Datei für Asterisk, 0640")
ok("leitung", "1", name="Amt 2", minuten=60)
l = leitungen()[1]
check(l["name"] == "Amt 2" and l["minuten"] == 60 and l["host"] == "sip.example.net" and "Geheim-4711\n" in pj.read_text(),
      "Speichern ohne Kennwort und andere Felder behält sie")
ok("leitung", "1", kennwort="")
check(leitungen()[1]["kennwort_gesetzt"], "leeres Feld ändert das Kennwort nicht")
basis = dict(name="x", art="sip", standort=1, host="h.example", benutzer="u", kennwort="p")
for feld, wert, teil in (("host", "", "Server"), ("host", "a b", "Server"), ("host", "192.168.10.110", "Server"), ("port", 0, "Port"), ("port", "x", "Port"),
                         ("transport", "ws", "Transport"), ("art", "isdn", "Art"), ("standort", 9, "Standort"), ("format", "x", "Format"),
                         ("gerufen", "x", "Rufnummer"), ("absender", "x", "Absender"), ("minuten", 0, "Minuten"), ("gleichzeitig", 0, "Gespräche"),
                         ("benutzer", "", "Benutzer"), ("kennwort", "", "Kennwort"), ("ausland", "ja", "Ausland"), ("anmelden", "ja", "Anmelden"),
                         ("name", "", "Name")):
    nein("leitung", "neu", teil, **{**basis, feld: wert})
for feld in ("host", "benutzer", "kennwort", "transport", "format", "port"):
    check(put("leitung", "neu", **{**basis, feld: "a\nb=c"})[0] == 400, f"Zeilenumbruch in {feld}")
s, j = put("leitung", "neu", **{**basis, "kennwort": "Sehr\nGeheim"})
check("Geheim" not in j["error"], "Fehlermeldung nennt das Kennwort nicht")
nein("leitung", "9", "gibt es nicht", name="x")
# Leitungen über Kamailio (Port 5080 nur im Docker-Netz): TLS ohne Anmeldung erreicht die Anlage nicht
TLS_OHNE = "Leitung über TLS nur mit Anmeldung: ohne Anmeldung erreicht der Anbieter die Anlage nicht."
nein("leitung", "neu", TLS_OHNE, **{**basis, "transport": "tls", "anmelden": 0})
nein("leitung", "1", TLS_OHNE, transport="tls", anmelden=0)
check(leitungen()[1]["transport"] == "udp", "abgelehnt: nichts geändert")
# Datei leitungen für Kamailio (htable lip): Adressen der Leitungen ohne Anmeldung
lt = Path(d + "/push/leitungen")
check(lt.read_text() == "10.0.0.5 3\n" and lt.stat().st_mode & 0o777 == 0o644, f"Datei leitungen: {lt.read_text()!r}")
dns = []
def dns_probe(host):
    dns.append(host)
    if host == "tk.example.net":
        return ["10.0.0.8", "10.0.0.7"]
    raise OSError("nicht auflösbar")
anlage_asterisk.aufloesen = dns_probe
s, j = put("leitung", "neu", name="TK2", art="trunk", standort=1, host="tk.example.net")
tk2 = j["id"]
check(s == 200 and lt.read_text() == f"10.0.0.5 3\n10.0.0.7 {tk2}\n10.0.0.8 {tk2}\n" and dns == ["tk.example.net"],
      f"Name aufgelöst, IP direkt: {lt.read_text()!r} {dns}")
def dns_weg(host):
    raise OSError("nicht auflösbar")
anlage_asterisk.aufloesen = dns_weg
an.leitungen_schreiben()
check(lt.read_text() == f"10.0.0.5 3\n10.0.0.7 {tk2}\n10.0.0.8 {tk2}\n", "Auflösung scheitert: alte Adressen bleiben")
hw = c.get("/api/anlage").get_json()["hinweise"]
check(any(h["stufe"] == "warn" and "TK2" in h["text"] and "tk.example.net" in h["text"] for h in hw), f"Hinweis warn: {hw}")
anlage_asterisk.aufloesen = dns_probe
an.leitungen_schreiben()
check(not any("tk.example.net" in h["text"] for h in c.get("/api/anlage").get_json()["hinweise"]), "wieder auflösbar: Hinweis weg")
check(c.delete(f"/api/anlage/leitung/{tk2}").status_code == 200 and lt.read_text() == "10.0.0.5 3\n", "gelöscht: Adressen weg")

# --- Rufnummern ---
ok("rufnummer", "+4930271111", neu=True, leitung=1, ziel="21")
ok("rufnummer", "+4930272222", neu=True, leitung=2, ziel="30")
nein("rufnummer", "+4930271111", "schon", neu=True, leitung=1, ziel="21")
nein("rufnummer", "030271111", "+49", neu=True, leitung=1, ziel="21")
nein("rufnummer", "+4930273333", "Leitung", neu=True, leitung=9, ziel="21")
nein("rufnummer", "+4930273333", "99", neu=True, leitung=1, ziel="99")
nein("rufnummer", "+4930273333", "gibt es nicht", leitung=1, ziel="21")
nein("rufnummer", "+4930273333", "eine Rufnummer", neu=True, leitung=2, ziel="21")
ok("rufnummer", "+4930273333", neu=True, leitung=1, ziel="22")
# Kurznummern gibt es nicht mehr: Feld kurz wird nicht gespeichert, 286 bleibt frei
ok("rufnummer", "+4930274191386", neu=True, leitung=1, ziel="22", kurz="286")
check("exten => 286," not in f.read_text(), "kurz im Body ohne Wirkung")
check(c.delete("/api/anlage/rufnummer/+4930274191386").get_json()["ok"], "Rufnummer weg")
# Rufnummer am Anschluss: die E.164 ist die Nummer des Anschlusses, die Anschlussnummer die interne Schattennummer
def anschl(nr):
    return next(a for a in c.get("/api/anlage").get_json()["anschluesse"] if a["nummer"] == nr)
def ruf(e164):
    return next((r for r in c.get("/api/anlage").get_json()["rufnummern"] if r["e164"] == e164), None)
ok("anschluss", "286", neu=True, name="Muster", standort=1, rufnummer="+4930274191286", leitung=1)
a = anschl("286")
check(a["rufnummer"] == "+4930274191286" and a["leitung"] == 1 and a["abgehend"] == "+4930274191286", f"Rufnummer am Anschluss {a}")
check(ruf("+4930274191286")["ziel"] == "286" and "exten => +4930274191286," in f.read_text(), "Rufnummer-Zeile ziel 286, im Wählplan")
nein("anschluss", "288", "gehört schon zu", neu=True, name="X", standort=1, rufnummer="+4930272222", leitung=1)
check(not any(a["nummer"] == "288" for a in c.get("/api/anlage").get_json()["anschluesse"]), "abgelehnt: Anschluss nicht angelegt")
ok("anschluss", "286", name="Muster", standort=1, rufnummer="+4930274191286")      # ohne leitung: bleibt, wo sie ist
nein("anschluss", "286", "eine Rufnummer", name="Muster", standort=1, rufnummer="+4930274191286", leitung=2)
nein("anschluss", "286", "+49", name="Muster", standort=1, rufnummer="030274191286", leitung=1)
ok("anschluss", "286", name="Muster", standort=1)
check(anschl("286")["rufnummer"] == "+4930274191286", "ohne Feld rufnummer bleibt sie")
ok("anschluss", "286", name="Muster", standort=1, rufnummer="+4930274191287", leitung=1)
check(ruf("+4930274191286") is None and anschl("286")["rufnummer"] == "+4930274191287", "Wechsel: alte Zeile weg")
ok("rufnummer", "+4930274191287", leitung=1, ziel="30")
check(anschl("286")["rufnummer"] == "", "zeigt die Rufnummer auf etwas anderes, ist sie nicht mehr die eigene")
ok("anschluss", "286", name="Muster", standort=1, rufnummer="+4930274191286", leitung=1)
check(ruf("+4930274191287")["ziel"] == "30", "Wechsel: Zeile, die auf die Gruppe zeigt, bleibt")
check(c.delete("/api/anlage/rufnummer/+4930274191287").get_json()["ok"], "Hilfsnummer weg")
# Rufnummer berichtigen (Feld nummer): die Anschlüsse darunter ziehen mit, im Wählplan steht nur die neue
nein("rufnummer", "+4930274191286", "schon", nummer="+4930272222", leitung=1, ziel="286")
nein("rufnummer", "+4930274191286", "+49", nummer="0618", leitung=1, ziel="286")
nein("rufnummer", "+4930274191286", "eine Rufnummer", nummer="+4930274191289", leitung=2, ziel="286")
check(ruf("+4930274191286") and ruf("+4930274191289") is None, "abgelehnt: nichts geändert")
ok("rufnummer", "+4930272222", nummer="+4930272223", leitung=2, ziel="30")
ok("rufnummer", "+4930272223", nummer="+4930272222", leitung=2, ziel="30")
ok("rufnummer", "+4930274191286", nummer="+4930274191289", leitung=1, ziel="286")
check(ruf("+4930274191286") is None and anschl("286")["rufnummer"] == anschl("286")["abgehend"] == "+4930274191289"
      and "+4930274191286" not in f.read_text() and "exten => +4930274191289," in f.read_text(), "Rufnummer berichtigt")
ok("rufnummer", "+4930274191289", nummer="+4930274191286", leitung=1, ziel="286")
ok("anschluss", "286", name="Muster", standort=1, rufnummer="", abgehend="")
check(ruf("+4930274191286") is None and anschl("286")["abgehend"] is None, "Rufnummer geleert: Zeile weg, abgehend leer")
ok("anschluss", "286", name="Muster", standort=1, abgehend="+4930272222")
check(anschl("286")["rufnummer"] == "" and anschl("286")["abgehend"] == "+4930272222", "Hauptnummer als Nummer nach draußen ist keine eigene")
ok("anschluss", "286", name="Muster", standort=1, rufnummer="+4930274191286", leitung=1, abgehend="+4930272222")
check(anschl("286")["abgehend"] == "+4930274191286", "mit eigener Rufnummer ist abgehend fest diese")
# Nutzt ein anderer Anschluss oder ein Fax die eigene Rufnummer als Nummer nach draußen, darf sie nicht still verschwinden
ok("anschluss", "22", name="Keller", standort=1, abgehend="+4930274191286")
for w in ({"rufnummer": "", "abgehend": ""}, {"rufnummer": "+4930274191289", "leitung": 1}):
    nein("anschluss", "286", "Wird noch benutzt: Anschluss 22", name="Muster", standort=1, **w)
    check(anschl("286")["rufnummer"] == "+4930274191286" and ruf("+4930274191286"), f"abgelehnt: eigene Rufnummer bleibt ({w})")
r = c.delete("/api/anlage/anschluss/286")
check(r.status_code == 400 and "Anschluss 22" in r.get_json()["error"] and ruf("+4930274191286"), f"Löschen abgelehnt: {r.get_json()}")
ok("anschluss", "22", name="Keller", standort=1, abgehend="")
# „fest“: Wechsel der eigenen Rufnummer auf derselben Leitung (die alte fällt weg, also bleibt es eine)
ok("leitung", "3", gerufen="fest")
ok("anschluss", "286", name="Muster", standort=1, rufnummer="+4930274191290", leitung=3)
ok("anschluss", "286", name="Muster", standort=1, rufnummer="+4930274191291", leitung=3)
check(ruf("+4930274191290") is None and anschl("286")["rufnummer"] == "+4930274191291", "fest: Wechsel auf derselben Leitung")
ok("anschluss", "286", name="Muster", standort=1, rufnummer="+4930274191286", leitung=1)
ok("leitung", "3", gerufen="ruri")
# Scheitert das Schreiben des Anschlusses, bleibt auch die Rufnummer (eine Transaktion)
import sqlite3 as _sq
_alt = an.db.anlage
class _Kaputt:
    def __init__(s, c): s.c = c
    def execute(s, sql, *a):
        if sql.startswith("INSERT INTO anschluss"):
            raise _sq.OperationalError("database is locked")
        return s.c.execute(sql, *a)
    def __getattr__(s, n): return getattr(s.c, n)
an.db.anlage = lambda: _Kaputt(_alt())
try:
    s_, j_ = put("anschluss", "286", name="Muster", standort=1, rufnummer="+4930274191292", leitung=1)
finally:
    an.db.anlage = _alt
check(s_ != 200 and ruf("+4930274191286") and ruf("+4930274191292") is None and anschl("286")["abgehend"] == "+4930274191286",
      f"Fehler beim Schreiben: nichts geändert ({s_} {j_})")
check(c.delete("/api/anlage/anschluss/286").get_json()["ok"] and ruf("+4930274191286") is None, "Löschen nimmt die eigene Rufnummer mit")
# Rufnummer zeigt noch auf den Anschluss, ist bei ihm aber nicht eingetragen: erst Rückfrage, dann beides weg
ok("anschluss", "287", neu=True, name="Keller", standort=1)
ok("rufnummer", "+4930274191287", neu=True, leitung=1, ziel="287")
r = c.delete("/api/anlage/anschluss/287")
check(r.status_code == 409 and "+4930274191287" in r.get_json()["bestaetigen"][0] and ruf("+4930274191287"), f"Rückfrage {r.get_json()}")
check(c.delete("/api/anlage/anschluss/287?rufnummern=1").get_json()["ok"] and ruf("+4930274191287") is None, "bestätigt: Anschluss und Rufnummer weg")
# Auswahl am Anschluss: ohne Feld leitung gilt die Leitung, bei der die Nummer eingetragen ist; abgegebene Nummern bleiben dort frei
check("+4930274191286" in leitungen()[1]["nummern"], "abgegebene Rufnummer steht weiter bei ihrer Leitung")
nein("anschluss", "287", "bei keiner Leitung", neu=True, name="Keller", standort=1, rufnummer="+4930274191299")
ok("anschluss", "287", neu=True, name="Keller", standort=1, rufnummer="+4930274191286", leitung="")
check(ruf("+4930274191286")["leitung"] == 1 and anschl("287")["leitung"] == 1, "Leitung aus der Rufnummer")
check(c.delete("/api/anlage/anschluss/287").get_json()["ok"] and "+4930274191286" in leitungen()[1]["nummern"], "nach dem Löschen wieder frei")
s, j = put("leitung", "1", **{**{k: v for k, v in leitungen()[1].items() if k in ("art", "name", "host", "benutzer", "standort", "gerufen")}, "rufnummern": ""})
check(s == 400 and "Noch zugeordnet" in j["error"], f"zugeordnete Rufnummer bleibt an der Leitung ({j})")
ok("rufnummer", "+4930274191286", neu=True, leitung=1, ziel="30")
check(c.delete("/api/anlage/rufnummer/+4930274191286").get_json()["ok"] and "+4930274191286" in leitungen()[1]["nummern"], "auf frei gestellt: bleibt an der Leitung")
nein("leitung", "1", "höchstens eine Rufnummer", gerufen="fest")
ok("rufnummer", "+4930271111", leitung=1, ziel="30")
ok("anschluss", "21", name="Thomas", standort=1, abgehend="+4930271111")
for pfad, teil in (("rufnummer/+4930271111", "21"), ("leitung/1", "+4930271111"), ("gruppe/30", "+4930271111")):
    r = c.delete("/api/anlage/" + pfad)
    check(r.status_code == 400 and teil in r.get_json()["error"], f"{pfad} wird noch benutzt: {r.get_json()['error']}")
ok("standort", "1", name="Zentrale", vorwahl="3027", notruf_leitung=3)
check(put("standort", "1", name="Zentrale", notruf_leitung=9)[0] == 400, "Notrufleitung muss es geben")
ok("standort", "1", name="Zentrale", vorwahl="3027")
check(c.get("/api/anlage").get_json()["standorte"][0]["notruf_leitung"] == 3, "Notrufleitung bleibt ohne Angabe")
check("Zentrale" in c.delete("/api/anlage/leitung/3").get_json()["error"], "Notrufleitung wird noch benutzt")
ok("standort", "1", name="Zentrale", vorwahl="3027", notruf_leitung=None)

# --- Leitung am Rand-Proxy: Asterisk meldet sich nicht selbst an, schickt über Kamailio mit telrise-st (der Rand meldet an) ---
s, j = put("standort", "neu", name="Rand", art="rand", proxy_adresse="rand.example.test")
rid = j["id"]
# Öffentliche IP-Adresse hinter einem Router: gespeichert, bleibt ohne Angabe, leer entfernt sie
_oeff = lambda: next(x for x in c.get("/api/anlage").get_json()["standorte"] if x["id"] == rid)["oeffentlich"]
check(_oeff() == "", "öffentliche Adresse: zuerst leer")
_r = dict(name="Rand", proxy_adresse="rand.example.test")
ok("standort", str(rid), **_r, oeffentlich="203.0.113.5")
ok("standort", str(rid), **_r)
check(_oeff() == "203.0.113.5", "öffentliche Adresse gespeichert, bleibt ohne Angabe")
nein("standort", str(rid), "nicht erreichbar", **_r, oeffentlich="192.168.30.112")
nein("standort", str(rid), "IPv4", **_r, oeffentlich="proxy.example.de")
check(_oeff() == "203.0.113.5", "abgelehnt: alter Wert bleibt")
ok("standort", str(rid), **_r, oeffentlich="")
check(_oeff() == "", "öffentliche Adresse entfernt")
s, j = put("leitung", "neu", name="Randamt", art="provider", standort=rid, host="sip.rand.test", benutzer="rk1", kennwort=PW, mehrfach=1)
check(s == 200, f"Leitung am Rand angelegt {j}")
rl = j["id"]
teil = pj.read_text().split(f"[leitung-{rl}]", 1)[1].split("\n; ", 1)[0]
check(f"outbound_proxy = sip:192.168.10.110:5064\;lr\;telrise-st={rid}\;telrise-ln={rl}\n" in teil and "transport = transport-udp\n" in teil,
      f"Rand: über Kamailio mit telrise-st und telrise-ln {teil}")
# Mehrfachanmeldung: die Zentrale meldet zusätzlich selbst an, direkt über Kamailio (ohne telrise-st); abgehend über den Rand
reg = pj.read_text().split("; Randamt", 1)[1].split("type = registration", 1)
check(len(reg) == 2 and f"outbound_proxy = sip:192.168.10.110:5064\;lr\;telrise-ln={rl}\n" in reg[1].split("\n; ", 1)[0]
      and "transport = transport-leitung\n" in reg[1].split("\n; ", 1)[0] and "telrise-st=" not in reg[1].split("\n; ", 1)[0],
      "Rand mit Mehrfachanmeldung: Zentrale meldet direkt über Kamailio an")
check("[transport-leitung]" in pj.read_text(), "transport-leitung für die direkte Anmeldung")
check(f"match_header = X-Telrise-Amt-Leitung: {rl}\n" in teil and "match = sip.rand.test" not in teil, "Rand: erkannt an X-Telrise-Amt-Leitung")
check("deny = 0.0.0.0/0.0.0.0\n" in teil and "permit = 192.168.10.110/255.255.255.255\n" in teil, "Rand: nur von Kamailio")
check("t38_udptl = yes\n" in teil and "qualify_frequency" not in teil, "Rand: T.38 ab Werk an, keine Nachfrage")
check(f"[leitung-{rl}]\ntype = aor\ncontact = sip:sip.rand.test:5060\n" in pj.read_text(), "Rand: aor mit dem Server")
l = leitungen()[rl]
check((l["mehrfach"], l["ersatz"], l["reserve"]) == (1, 0, 0), "Eigenschaften in der Liste")
# Entscheidung R5: am Rand nur UDP/TCP mit Anmeldung (auch nicht dorthin verschieben)
nein("leitung", str(rl), "nur UDP- und TCP-Leitungen mit Anmeldung", transport="tls", port=5061)
nein("leitung", str(rl), "nur UDP- und TCP-Leitungen mit Anmeldung", anmelden=0)
nein("leitung", "neu", "nur UDP- und TCP-Leitungen mit Anmeldung", name="Randtls", art="provider", standort=rid,
     host="sip.rand2.test", benutzer="rk2", kennwort=PW, transport="tls")
s, j = put("leitung", "neu", name="Ohne", art="trunk", standort=1, host="192.0.2.77")
check(s == 200, f"Leitung ohne Anmeldung an der Zentrale {j}")
nein("leitung", str(j["id"]), "nur UDP- und TCP-Leitungen mit Anmeldung", standort=rid)
check(c.delete(f"/api/anlage/leitung/{j['id']}").status_code == 200, "Leitung ohne Anmeldung wieder weg")
s, j = put("leitung", "neu", name="Tls", art="provider", standort=1, host="sip.tls.test", benutzer="t1", kennwort=PW, transport="tls", port=5061)
check(s == 200, f"TLS-Leitung an der Zentrale {j}")
nein("leitung", str(j["id"]), "nur UDP- und TCP-Leitungen mit Anmeldung", standort=rid)
check(c.delete(f"/api/anlage/leitung/{j['id']}").status_code == 200, "TLS-Leitung wieder weg")
nein("leitung", str(rl), "Mehrfachanmeldung", ersatz=1)
ok("leitung", str(rl), mehrfach=0, ersatz=1)
check(leitungen()[rl]["ersatz"] == 1, "Ersatz Zentrale ohne Mehrfachanmeldung")
teil = pj.read_text().split("; Randamt", 1)[1].split("\n; ", 1)[0]
check("type = registration" not in teil and "server_uri" not in teil, "Rand ohne Mehrfachanmeldung: keine Anmeldung von Asterisk")

# --- Ersatz Zentrale (R1): Tunnel RAND_ERSATZ_NACH + ERSATZ_PUFFER weg -> Zentrale meldet an, 300 s stabil -> abgeben
E = anlage_asterisk
check(E.RAND_ERSATZ_NACH == 300 and E.ERSATZ_PUFFER == 30, "Zeiten: 300 s plus 30 s Puffer")


def test_ersatz_nach_300s():
    z = E.ErsatzZentrale()
    check(E.ersatz_takt(1000, 1000, {7}, z) == set(), "Tunnel eben weg: Rand hält die Leitung")
    check(E.ersatz_takt(1000 + 300 + 29, 1000, {7}, z) == set(), "nach 329 s noch nicht (Rand meldet erst ab)")
    check(E.ersatz_takt(1000 + 330, 1000, {7}, z) == {7}, "nach 330 s meldet die Zentrale an")
    check(z.gemeldet() == {7}, "Abruf meldet ersatz_aktiv")


def test_ersatz_zurueck_nach_300s_stabil():
    z = E.ErsatzZentrale()
    E.ersatz_takt(0, 0, {7}, z)
    E.ersatz_takt(400, 0, {7}, z)
    check(E.ersatz_takt(500, None, {7}, z) == {7}, "Tunnel wieder da: Zentrale hält noch")
    check(E.ersatz_takt(700, 0, {7}, z) == {7}, "kurzer Aussetzer setzt die Stabilzeit zurück")
    check(E.ersatz_takt(710, None, {7}, z) == {7} and E.ersatz_takt(1009, None, {7}, z) == {7}, "299 s stabil: hält noch")
    check(E.ersatz_takt(1010, None, {7}, z) == set(), "300 s stabil: abgegeben")
    check(z.gemeldet() == {7}, "kurz nach dem Abgeben meldet der Abruf ersatz_aktiv noch (erst abmelden, dann Rand)")
    E.ersatz_takt(1010 + E.ERSATZ_FREIGABE, None, {7}, z)
    check(z.gemeldet() == set(), "danach ersatz_aktiv = nein, der Rand meldet an")


def test_ersatz_nicht_bei_mehrfach():
    st = [{"id": 5, "art": "rand", "proxy": 1, "wg_pub": "x"}]
    lt = [{"id": 1, "standort": 5, "ersatz": 1, "mehrfach": 1, "anmelden": 1, "transport": "udp"},
          {"id": 2, "standort": 5, "ersatz": 1, "mehrfach": 0, "anmelden": 1, "transport": "udp"},
          {"id": 3, "standort": 5, "ersatz": 0, "mehrfach": 0, "anmelden": 1, "transport": "udp"},
          {"id": 4, "standort": 1, "ersatz": 1, "mehrfach": 0, "anmelden": 1, "transport": "udp"}]
    dd = E.waehlplan.Daten(st, [], [], [], lt)
    check(E.ersatz_kandidaten(dd) == {2}, "nur Ersatz ohne Mehrfachanmeldung, nur am Rand")
    check(E.ersatz_kandidaten(E.waehlplan.Daten([{**st[0], "proxy": 0}], [], [], [], lt)) == set(), "ungekoppelt: kein Ersatz")
    z = E.ErsatzZentrale()
    check(E.ersatz_takt(400, 0, set(), z) == set(), "Mehrfachanmeldung: kein Ersatz (Zentrale ist ohnehin angemeldet)")
    E.ersatz_takt(400, 0, {2}, z)
    check(E.ersatz_takt(401, 0, set(), z) == set() and z.gemeldet() == {2}, "Schalter aus im Ersatz: sofort abgeben")


test_ersatz_nach_300s()
test_ersatz_zurueck_nach_300s_stabil()
test_ersatz_nicht_bei_mehrfach()

# Ganzer Ablauf mit Asterisk-Attrappe: gekoppelter Rand, Tunnel aus wg/status.json
with an.lock:
    an.db.anlage().execute("UPDATE standort SET proxy = 1, wg_pub = 'PUBRAND', wg_ip = '10.99.0.2' WHERE id = ?", (rid,))
ami.befehle.clear()
T0 = 1_800_000_000.0
an.ersatz_pruefen(T0, None)
check(an._tunnel_weg is None and not an.ersatz.angemeldet(), "wg unbekannt: nichts ändern")
an.ersatz_pruefen(T0, {"zeit": T0, "peers": {"PUBRAND": T0 - 200}})
check(an._tunnel_weg == T0 and not an.ersatz.angemeldet(), "Tunnel weg: erst merken")
an.ersatz_pruefen(T0 + 200, None)
check(an._tunnel_weg == T0, "unbekannt dazwischen setzt nichts zurück")
an.ersatz_pruefen(T0 + 330, {"zeit": T0 + 330, "peers": {"PUBRAND": T0 - 200}})
teil = pj.read_text().split("; Randamt", 1)[1].split("\n; ", 1)[0]
check(an.ersatz.angemeldet() == {rl} and f"pjsip send register leitung-{rl}" in ami.befehle, f"Ersatz: angemeldet {ami.befehle}")
check(f"outbound_proxy = sip:192.168.10.110:5064\;lr\;telrise-ln={rl}\n" in teil and "telrise-st=" not in teil
      and "type = registration" in teil and "transport = transport-leitung" in teil, "Ersatz: direkter Weg über Kamailio")
import standort_proxy as SP
dz = SP.daten(rid, an.daten(klartext=True), db=an.db, datadir=Path(d + "/push"), ersatz_aktiv=an.ersatz.gemeldet(), tunnel=True)
check(next(x for x in dz["rand"]["leitungen"] if x["id"] == rl)["ersatz_aktiv"] is True, "Abruf: ersatz_aktiv = ja")
# Neustart von telrise mitten im Ersatz: Stand aus rand-ersatz.json, Anmeldung schon im ersten schreiben()
import json, stat as _stat
sd = Path(d + "/cfg") / E.ERSATZ_DATEI
check(sd.is_file() and _stat.S_IMODE(sd.stat().st_mode) == 0o600 and json.loads(sd.read_text())["aktiv"] == [rl]
      and json.loads(sd.read_text())["tunnel_weg"] == T0, "Stand gespeichert (0600)")
def neustart():
    neu = E.AsteriskAnlage(Path(d + "/cfg"))
    neu.ami = ami
    neu.offen.clear()
    neu.schreiben()
    return neu
an_alt = an
an = neustart()
teil = pj.read_text().split("; Randamt", 1)[1].split("\n; ", 1)[0]
check(an.ersatz.angemeldet() == {rl} and an._tunnel_weg == T0 and "type = registration" in teil and "telrise-st=" not in teil,
      "Neustart im Ersatz: Leitung bleibt angemeldet, keine Lücke")
check(rl in an.ersatz.gemeldet(), "Neustart im Ersatz: Abruf meldet weiter ersatz_aktiv")
an.ersatz_pruefen(T0 + 340, None)
check(an.ersatz.angemeldet() == {rl}, "Neustart, wg noch unbekannt: nichts abgeben")
ami.befehle.clear()
an.ersatz_pruefen(T0 + 400, {"zeit": T0 + 400, "peers": {"PUBRAND": T0 + 390}})
check(an.ersatz.angemeldet() == {rl}, "Tunnel wieder da: noch nicht abgeben")
# Neustart im Rückgabefenster: stabil_seit läuft weiter, kein sofortiges Abgeben, keine Doppelanmeldung
an = neustart()
check(an.ersatz.angemeldet() == {rl} and an.ersatz.stabil_seit == T0 + 400 and rl in an.ersatz.gemeldet(),
      "Neustart im Rückgabefenster: weiter angemeldet, Fenster läuft weiter")
an.ersatz_pruefen(T0 + 650, {"zeit": T0 + 650, "peers": {"PUBRAND": T0 + 640}})
check(an.ersatz.angemeldet() == {rl} and not any("unregister" in b for b in ami.befehle), "vor 300 s stabil: nicht abgeben")
an.ersatz_pruefen(T0 + 700, {"zeit": T0 + 700, "peers": {"PUBRAND": T0 + 690}})
check(not an.ersatz.angemeldet() and ami.befehle and ami.befehle[0] == f"pjsip send unregister leitung-{rl}",
      f"nach 300 s stabil: erst abmelden {ami.befehle}")
teil = pj.read_text().split("; Randamt", 1)[1].split("\n; ", 1)[0]
check(f"telrise-st={rid}" in teil and "type = registration" not in teil, "danach wieder über den Rand")
check(an.ersatz.gemeldet() == {rl}, "Abruf meldet ersatz_aktiv bis zur Freigabe")
an = neustart()
check(not an.ersatz.angemeldet() and an.ersatz.gemeldet() == {rl} and "type = registration" not in
      pj.read_text().split("; Randamt", 1)[1].split("\n; ", 1)[0], "Neustart nach dem Abmelden: Freigabefrist läuft weiter (ersatz_aktiv)")
# weiter mit der Instanz der Web-Routen, im Stand nach dem Neustart
an_alt.ersatz, an_alt._tunnel_weg, an_alt._direkt, an_alt._ersatz_gespeichert = an.ersatz, an._tunnel_weg, an._direkt, an._ersatz_gespeichert
an = an_alt
an.ersatz.takt(T0 + 700 + E.ERSATZ_FREIGABE, None, E.ersatz_kandidaten(an.daten()))
check(an.ersatz.gemeldet() == set(), "Freigabe vorbei")
# Mehrfachanmeldung: bei totem Tunnel abgehend direkt, danach wieder über den Rand
ok("leitung", str(rl), ersatz=0, mehrfach=1)
an.ersatz_pruefen(T0 + 800, {"zeit": T0 + 800, "peers": {"PUBRAND": T0 + 500}})
teil = pj.read_text().split("; Randamt", 1)[1].split("\n; ", 1)[0]
check("telrise-st=" not in teil and not an.ersatz.angemeldet(), "Mehrfach, Tunnel weg: direkt hinaus, kein Ersatz")
an.ersatz_pruefen(T0 + 810, {"zeit": T0 + 810, "peers": {"PUBRAND": T0 + 805}})
teil = pj.read_text().split("; Randamt", 1)[1].split("\n; ", 1)[0]
check(f"telrise-st={rid}" in teil and "type = registration" in teil, "Mehrfach, Tunnel da: wieder über den Rand, Zentrale angemeldet")
ok("leitung", str(rl), mehrfach=0, ersatz=1)
# Meldung des Rands im Abruf (?leitungen=…&notbetrieb=…), andere Fassungen still toleriert
SP.meldung_merken(rid, f"{rl}:1,abc,99999999999:1,7:0,x:y", "1", T0)
m = SP.meldung(rid)
check(m["leitungen"] == {rl: True, 7: False} and m["notbetrieb"] is True, f"Meldung gelesen {m}")
SP.meldung_merken(rid, None, None, T0)
check(SP.meldung(rid) is None, "ältere Fassung ohne Angaben: keine Meldung")
# Zustand der Leitungen am Rand (Asterisk meldet sie nicht selbst an): Meldung des Rands und Tunnel
RZ = E.rand_leitung_zustand
_l = {"id": 9, "anmelden": 1}
_m = lambda an_, nb=False, alt=0: {"zeit": T0 - alt, "leitungen": {} if an_ is None else {9: an_}, "notbetrieb": nb}
check(RZ(_l, "", "ok", _m(True), False, T0) == "angemeldet", "Rand meldet angemeldet")
check(RZ(_l, "", "ok", _m(False), False, T0) == "nicht erreichbar", "Rand meldet nicht angemeldet")
check(RZ(_l, "", "weg", _m(True), False, T0) == "nicht erreichbar", "Tunnel weg: nicht erreichbar, auch mit alter Meldung")
check(RZ(_l, "", "unbekannt", _m(True), False, T0) == "angemeldet", "wg unbekannt: Meldung zählt")
check(RZ(_l, "", "ok", _m(True, nb=True), False, T0) == "nicht erreichbar", "Rand im Notbetrieb")
check(RZ(_l, "", "ok", _m(True, alt=200), False, T0) == "", "alte Meldung: unbekannt (nie tot nur wegen eines Neustarts)")
check(RZ(_l, "", "ok", None, False, T0) == "", "ohne Meldung: unbekannt")
check(RZ(_l, "", "ok", _m(None), False, T0) == "", "Leitung fehlt in der Meldung: unbekannt")
check(RZ(_l, "angemeldet", "weg", None, False, T0) == "angemeldet", "Mehrfach: Zentrale selbst angemeldet, geht direkt")
check(RZ(_l, "meldet sich an", "weg", _m(True), True, T0) == "meldet sich an", "Ersatz aktiv: nur Asterisk zählt")
(Path(d + "/push/wg")).mkdir(parents=True, exist_ok=True)
def _wg(hs):
    jetzt = time.time()
    (Path(d + "/push/wg/status.json")).write_text(json.dumps({"zeit": jetzt, "peers": {"PUBRAND": jetzt - hs}}))
def _rz():
    return an.zustand(an.daten().leitungen, lambda b: "").get(rl)
_wg(10)
check(_rz() == "", "Rand ohne Meldung: unbekannt")
SP.meldung_merken(rid, f"{rl}:1", "0", time.time())
check(_rz() == "angemeldet", "Rand meldet die Leitung angemeldet")
_np = E.notruf_pruefung(E.waehlplan.Daten([{"id": 1, "name": "Z", "notruf_leitung": rl}], [], [], [], an.daten().leitungen),
                        {rl: _rz()})
check(_np == [], f"Notrufleitung am Rand angemeldet: keine Warnung „unbekannt“ {_np}")
SP.meldung_merken(rid, f"{rl}:0", "0", time.time())
check(_rz() == "nicht erreichbar", "Rand meldet die Leitung nicht angemeldet")
SP.meldung_merken(rid, f"{rl}:1", "0", time.time())
_wg(500)
check(_rz() == "nicht erreichbar", "Tunnel weg: Leitung am Rand nicht erreichbar")
_gem = []
class _Melder:
    def action(self, name, Command): return {"Output": ""}
    def dbput(self, *x): _gem.append(x)
alt_ami, an.halten.ami = an.halten.ami, _Melder()
an.stand_melden()
an.halten.ami = alt_ami
check(("leitung-weg", str(rl), "1") in _gem, f"Tunnel weg: Notruf versucht die Leitung am Rand zuletzt {_gem}")
_kp = E.leitungen_kaputt(an.daten(), {rl: "nicht erreichbar"})
check("Tab Proxy" in _kp.get(rl, ""), f"Hinweis nennt den Rand {_kp}")
_wg(10)
_gem.clear()
an.halten.ami = _Melder()
an.stand_melden()
an.halten.ami = alt_ami
check(("leitung-weg", str(rl), "0") in _gem, f"Tunnel wieder da: Leitung am Rand wieder vorn {_gem}")
SP.meldung_merken(rid, None, None, T0)
# Automatisches Update des Rands
r = c.put(f"/api/anlage/standort/{rid}/update", json={"auto": False}, headers=H if "H" in globals() else {})
assert r.status_code == 200 and r.get_json()["update"] == {"auto": False, "jetzt": 0}, r.get_json()
r = c.put(f"/api/anlage/standort/{rid}/update", json={"jetzt": True}, headers=H if "H" in globals() else {})
assert r.get_json()["update"]["jetzt"] > 0 and r.get_json()["update"]["auto"] is False
assert c.put(f"/api/anlage/standort/{rid}/update", json={}).status_code == 400
assert c.put("/api/anlage/standort/999/update", json={"auto": True}).status_code == 404
SP.update_merken(rid, "b" * 40, "aktuell", T0)
assert SP.update_meldung(rid) == {"zeit": T0, "version": "b" * 40, "stand": "aktuell"}
SP.update_merken(rid, "<x>", "<y>", T0)
assert SP.update_meldung(rid) == {"zeit": T0, "version": None, "stand": "unbekannt"}
SP.update_merken(rid, None, None, T0)
assert SP.update_meldung(rid) is None
(Path(d + "/push/wg/status.json")).unlink()
with an.lock:
    an.db.anlage().execute("UPDATE standort SET proxy = 0, wg_pub = NULL, wg_ip = NULL WHERE id = ?", (rid,))
an.ersatz_pruefen(T0 + 900, None)
nein("rufnummer", "+4930279999", "Anschluss", neu=True, leitung=rl, ziel="21", notbetrieb_an="30")
ok("rufnummer", "+4930279999", neu=True, leitung=rl, ziel="30", notbetrieb_an="22")
check(next(x for x in c.get("/api/anlage").get_json()["rufnummern"] if x["e164"] == "+4930279999")["notbetrieb_an"] == "22", "notbetrieb_an")
r = c.delete("/api/anlage/anschluss/22")
check(r.status_code == 400 and "+4930279999 (im Notbetrieb)" in r.get_json()["error"], f"Anschluss als Ersatzziel: Löschen abgelehnt {r.get_json()}")
ok("rufnummer", "+4930279999", leitung=rl, ziel="30", notbetrieb_an="")
check(next(x for x in c.get("/api/anlage").get_json()["rufnummern"] if x["e164"] == "+4930279999")["notbetrieb_an"] is None, "leer = NULL")
# Leitung an die Zentrale holen: wieder mit eigener Anmeldung über Kamailio
ok("leitung", str(rl), standort=1)
teil = pj.read_text().split(f"[leitung-{rl}]", 1)[1]
check("telrise-st=" not in teil.split("[leitung-", 1)[0] and "type = registration" in pj.read_text().split(f"; Randamt", 1)[1], "an der Zentrale: Asterisk meldet an")
check(c.delete("/api/anlage/rufnummer/+4930279999").status_code == 200 and c.delete(f"/api/anlage/leitung/{rl}").status_code == 200
      and c.delete(f"/api/anlage/standort/{rid}").status_code == 200, "Rand wieder weg")
sd.write_text("{kaputt")
check(E.AsteriskAnlage(Path(d + "/cfg")).ersatz.angemeldet() == frozenset(), "kaputter Stand: wie ohne Datei")
for falsch in ({"aktiv": 5}, {"freigabe": [1]}, {"aktiv": [4], "direkt": 3}, {"freigabe": {"4": "x"}, "stabil_seit": "y"}, [1]):
    sd.write_text(json.dumps(falsch))
    try:
        x = E.AsteriskAnlage(Path(d + "/cfg"))
        gut = x.ersatz.angemeldet() in (frozenset(), frozenset({4})) and x._direkt == frozenset()
    except Exception as e:  # noqa: BLE001
        gut = f"{type(e).__name__}: {e}"
    check(gut is True, f"falsche Typen {falsch}: Start geht ({gut})")
sd.unlink()

# --- Ansagemenüs ---
import json, sqlite3
import menue
wav, ext = Path(d + "/cfg/sounds"), Path(d + "/cfg/extensions_anlage.conf")
TTS = {"text": "Willkommen. Für die Küche drücken Sie die 1.", "voice": "de_DE-thorsten-medium", "speed": 1.0}
def menues():
    return {m["id"]: m for m in c.get("/api/anlage").get_json()["menues"]}
def zeilen():
    return sqlite3.connect(d + "/cfg/telrise.db").execute("SELECT count(*) FROM menue").fetchone()[0]
def mput(key, /, **w):
    w = {"name": "Hauptmenü", "number": "200", "keys": {"1": {"action": "dial", "target": "22"}}, "tts": TTS, **w}
    return put("menue", key, **w)
def mnein(key, teil, /, **w):
    n, befehle, vorher = zeilen(), len(ami.befehle), ext.read_text()
    s, j = mput(key, **w)
    check(s == 400 and not j["ok"] and teil in j["error"] and zeilen() == n and len(ami.befehle) == befehle and ext.read_text() == vorher,
          f"Menü abgelehnt ({teil}): {j.get('error')}")

s, j = mput("neu")
check(s == 200 and j["ok"] and j["id"] == 1 and j["ansage_fehler"] == "", f"Menü angelegt {j}")
check((wav / "menue-1.wav").read_bytes()[:4] == b"RIFF", "Ansage vorgelesen")
check("[ivr-1]" in ext.read_text() and "Background(/etc/asterisk/telrise/sounds/menue-1)" in ext.read_text()
      and "exten => 200,1,Goto(ivr-1,s,1)" in ext.read_text(), "Menü im Wählplan, mit Ansage")
m1 = menues()[1]
check({k: m1[k] for k in ("name", "number", "timeout", "repeats", "direct", "ansage", "tts")}
      == {"name": "Hauptmenü", "number": "200", "timeout": 5, "repeats": 2, "direct": False, "ansage": True, "tts": TTS}
      and m1["keys"] == {"1": {"action": "dial", "target": "22"}} and m1["on_timeout"] == {"action": "hangup"}, f"Menü in /api/anlage {m1}")
sp = c.get("/api/anlage").get_json()["sprache"]
check(sp["available"] and any(v["id"] == "de_DE-thorsten-medium" for v in sp["voices"]), "Sprachausgabe in /api/anlage")
inhalt = json.loads(sqlite3.connect(d + "/cfg/telrise.db").execute("SELECT inhalt FROM menue").fetchone()[0])
check(set(inhalt) == {"timeout", "repeats", "direct", "sprache", "namen", "keys", "on_timeout", "on_invalid", "tts", "erzeugt",
                     "erzeugt_saetze"}
      and inhalt["erzeugt"] == TTS and inhalt["sprache"] is False and inhalt["namen"] is False,
      f"Inhalt als JSON {set(inhalt)}")
check(not m1["ansage_veraltet"] and "erzeugt" not in m1, "Ansage aktuell, erzeugt nur intern")
check(not list(wav.glob("ivr-*")), "Datei heißt menue-<id>.wav, nicht wie mit CME")
check(sorted(p.name for p in wav.iterdir()) == ["menue-1-u.wav", "menue-1.wav"], "ohne Spracherkennung nur der Satz ungültig")
check("Playback(/etc/asterisk/telrise/sounds/menue-1-u)" in ext.read_text() and "Playback(invalid)" not in ext.read_text(),
      "falsche Eingabe: eigener Satz statt Asterisk-Ansage invalid")
check("Speech" not in ext.read_text() and m1["sprache"] is False and m1["unbekannt"] == [], "ohne Spracherkennung Wählplan wie bisher")

# Nummer: Pflicht, Regeln wie für Anschlüsse, frei unter Anschlüssen, Gruppen, Menüs
mnein("neu", "schon", number="21")
mnein("neu", "schon", number="30")
mnein("neu", "schon", number="200")
for falsch in ("110", "112", "7", "021", "2a", "20\n0", "200,1", "_X."):
    mnein("neu", "Nummer", number=falsch)
mnein("neu", "fehlt", number="")
nein("anschluss", "200", "schon", neu=True, name="x", standort=1)
nein("gruppe", "200", "schon", neu=True, name="x", mitglieder=["21"])
# was roh in den Wählplan käme: Name, Tasten
mnein("neu", "Name", number="201", name="Haupt\n[von-geraet]")
mnein("neu", "Name", number="201", name="")
for taste in ("_X.", "1,2", "11", "a"):
    mnein("neu", "Taste", number="201", keys={taste: {"action": "dial", "target": "22"}})
# Ziele
for ziel in ("+4930271111", "99", "200", "*98", "110"):
    mnein("neu", "Durchstellen", number="201", keys={"1": {"action": "dial", "target": ziel}})
mnein("neu", "Warteschlange auswählen", number="201", keys={"1": {"action": "queue", "target": "1"}})
mnein("neu", "ungueltige Aktion", number="201", keys={"1": {"action": "zzz", "target": "1"}})
ok("postfach", "22", eingeschaltet=True, pin="1234")
ok("postfach", "22", eingeschaltet=False)
mnein("neu", "Postfach", number="201", keys={"1": {"action": "voicemail", "target": "22"}})
mnein("neu", "Postfach", number="201", keys={"1": {"action": "voicemail", "target": "99"}})
mnein("neu", "Untermenue", number="201", keys={"1": {"action": "ivr", "target": "9"}})
# Ansagetext Pflicht (MenueFehler aus Sprache.eingabe wird 400)
mnein("neu", "Text fehlt", number="201", tts={"text": "  "})
mnein("neu", "Text fehlt", number="201", tts=None)
mnein("neu", "1500", number="201", tts={"text": "x" * 1501})
mnein("neu", "Tempo", number="201", tts={**TTS, "speed": 2})
mnein("neu", "Stimme", number="201", tts={**TTS, "voice": "../x"})
mnein("1", "Wartezeit", timeout=31)
check(put("menue", "9", name="x", number="209", tts=TTS)[0] == 400, "Menü, das es nicht gibt")

# Rufnummer zeigt auf ein Menü
ok("rufnummer", "+4930274444", neu=True, leitung=1, ziel="200")
check("exten => +4930274444,1,Goto(ivr-1,s,1)" in ext.read_text(), "Rufnummer → Menü")
r = c.delete("/api/anlage/menue/1")
check(r.status_code == 400 and "Wird noch benutzt: Rufnummer +4930274444" in r.get_json()["error"], f"Menü mit Rufnummer bleibt {r.get_json()}")
mnein("1", "Wird noch benutzt: Rufnummer +4930274444", number="201")

# Untermenüs: Kreis erlaubt, auf sich selbst nicht
s, j = mput("neu", name="Service", number="201", keys={"1": {"action": "ivr", "target": "1"}, "9": {"action": "repeat"}})
check(s == 200 and j["id"] == 2, f"Untermenü angelegt {j}")
ok("menue", "1", name="Hauptmenü", number="200", tts=TTS,
   keys={"1": {"action": "dial", "target": "22"}, "2": {"action": "voicemail", "target": "21"}, "3": {"action": "dial", "target": "30"},
         "4": {"action": "ivr", "target": "2"}})
check("exten => 4,1,Goto(ivr-2,s,1)" in ext.read_text() and "exten => 1,1,Goto(ivr-1,s,1)" in ext.read_text(), "Kreis 1 → 2 → 1")
mnein("1", "wiederholen", keys={"5": {"action": "ivr", "target": "1"}})
r = c.delete("/api/anlage/menue/2")
check(r.status_code == 400 and "Wird noch benutzt: Menü Hauptmenü" in r.get_json()["error"], f"Untermenü bleibt {r.get_json()}")
# Untermenü als "02": gespeichert als 2, Wählplan und Löschprüfung passen
ok("menue", "1", name="Hauptmenü", number="200", tts=TTS,
   keys={"1": {"action": "dial", "target": "22"}, "2": {"action": "voicemail", "target": "21"}, "3": {"action": "dial", "target": "30"},
         "4": {"action": "ivr", "target": "02"}})
check(menues()[1]["keys"]["4"] == {"action": "ivr", "target": "2"} and "Goto(ivr-02" not in ext.read_text(), "Untermenü 02 als 2 gespeichert")
r = c.delete("/api/anlage/menue/2")
check(r.status_code == 400 and "Menü Hauptmenü" in r.get_json()["error"], "Untermenü 02 bleibt")
mnein("1", "Untermenue", keys={"4": {"action": "ivr", "target": "\u0662"}})

# Ziele eines Menüs bleiben, solange es darauf zeigt
for pfad in ("anschluss/22", "gruppe/30"):
    r = c.delete("/api/anlage/" + pfad)
    check(r.status_code == 400 and "Menü Hauptmenü" in r.get_json()["error"], f"{pfad} wird vom Menü benutzt: {r.get_json()['error']}")
nein("postfach", "21", "Wird noch benutzt: Menü Hauptmenü", eingeschaltet=False)
check(fach("21")["eingeschaltet"], "Postfach bleibt an")

# Ansage nur neu, wenn sich der Text ändert oder sie fehlt
gelesen, echt = [], an.sprache.vorlesen
def zaehlen(*a):
    gelesen.append(a)
    return echt(*a)
an.sprache.vorlesen = zaehlen
ok("menue", "2", name="Service", number="201", tts=TTS, keys={"1": {"action": "ivr", "target": "1"}}, timeout=7)
check(gelesen == [], "gleicher Text: nicht noch einmal vorgelesen")
(wav / "menue-2.wav").unlink()
ok("menue", "2", name="Service", number="201", tts=TTS, keys={"1": {"action": "ivr", "target": "1"}}, timeout=7)
check(len(gelesen) == 1 and (wav / "menue-2.wav").exists(), "fehlende Ansage neu vorgelesen")
ok("menue", "2", name="Service", number="201", tts={**TTS, "speed": 1.2}, keys={"1": {"action": "ivr", "target": "1"}})
check(len(gelesen) == 3 and gelesen[-2][2] == gelesen[-1][2] == 1.2, "anderes Tempo: Ansage und Satz ungültig neu vorgelesen")

# Sprachausgabe scheitert: Menü bleibt gespeichert, alte Ansage oder Piepton
def kaputt(*a):
    raise menue.MenueFehler("Die Sprachausgabe (piper-tts) ist auf dem Server nicht installiert.")
an.sprache.vorlesen = kaputt
vorher = (wav / "menue-1.wav").read_bytes()
s, j = mput("1", tts={**TTS, "text": "Neuer Text"},
            keys={"1": {"action": "dial", "target": "22"}, "2": {"action": "voicemail", "target": "21"},
                  "3": {"action": "dial", "target": "30"}, "4": {"action": "ivr", "target": "2"}})
check(s == 200 and j["ok"] and "piper" in j["ansage_fehler"], f"gespeichert trotz Fehler {j}")
check(menues()[1]["tts"]["text"] == "Neuer Text" and (wav / "menue-1.wav").read_bytes() == vorher
      and "Background(/etc/asterisk/telrise/sounds/menue-1)" in ext.read_text(), "alte Ansage bleibt")
check(j["ansage_veraltet"] and menues()[1]["ansage_veraltet"], "alte Ansage als veraltet gemeldet")
s, j = mput("neu", name="Ohne Ansage", number="202", keys={})
check(s == 200 and j["id"] == 3 and j["ansage_fehler"] and 3 in menues() and not menues()[3]["ansage"], f"neues Menü ohne Ansage {j}")
k3 = ext.read_text().split("[ivr-3]")[1]
check("Background(beep)" in k3 and not (wav / "menue-3.wav").exists(), "Wählplan: Piepton")
r = c.post("/api/anlage/menue/3/ansage")
check(r.status_code == 400 and "piper" in r.get_json()["error"], "erneut erzeugen scheitert ebenso")
an.sprache.vorlesen = echt
r = c.post("/api/anlage/menue/3/ansage")
check(r.status_code == 200 and r.get_json()["ok"] and (wav / "menue-3.wav").exists()
      and "Background(/etc/asterisk/telrise/sounds/menue-3)" in ext.read_text(), "erneut erzeugt, Wählplan nennt die Datei")
check(c.post("/api/anlage/menue/9/ansage").status_code == 400, "erneut erzeugen: Menü gibt es nicht")
# Nach gescheiterter Sprachausgabe: dasselbe noch einmal speichern erzeugt die Ansage
TASTEN1 = {"1": {"action": "dial", "target": "22"}, "2": {"action": "voicemail", "target": "21"},
           "3": {"action": "dial", "target": "30"}, "4": {"action": "ivr", "target": "2"}}
an.sprache.vorlesen, n = zaehlen, len(gelesen)
s, j = mput("1", tts={**TTS, "text": "Neuer Text"}, keys=TASTEN1)
check(s == 200 and j["ansage_fehler"] == "" and not j["ansage_veraltet"] and len(gelesen) == n + 1 and gelesen[-1][0] == "Neuer Text"
      and not menues()[1]["ansage_veraltet"], f"unveränderter Text nach Fehler: neu vorgelesen {j}")
# Zwei Speichern überlappen: Das ältere Ergebnis verfällt, die Ansage bleibt als veraltet gemeldet
def dazwischen(*a):
    an.speichern("menue", "1", {"name": "Hauptmenü", "number": "200", "keys": TASTEN1, "tts": {**TTS, "text": "Noch neuer"}})
    return echt(*a)
an.sprache.vorlesen, vorher = dazwischen, (wav / "menue-1.wav").read_bytes()
s, j = mput("1", tts={**TTS, "text": "Zwischendurch"}, keys=TASTEN1)
inhalt = json.loads(sqlite3.connect(d + "/cfg/telrise.db").execute("SELECT inhalt FROM menue WHERE id = 1").fetchone()[0])
check(s == 200 and j["ansage_fehler"] == "" and j["ansage_veraltet"] and (wav / "menue-1.wav").read_bytes() == vorher
      and inhalt["tts"]["text"] == "Noch neuer" and inhalt["erzeugt"]["text"] == "Neuer Text", f"überholtes Ergebnis verworfen {j}")
an.sprache.vorlesen = echt
s, j = mput("1", tts={**TTS, "text": "Neuer Text"}, keys=TASTEN1)
check(s == 200 and not j["ansage_veraltet"] and not menues()[1]["ansage_veraltet"], f"wieder aktuell {j}")

# Anhören und Probehören
r = c.get("/api/anlage/menue/3/ansage")
check(r.status_code == 200 and r.mimetype == "audio/wav" and r.data[:4] == b"RIFF", "Ansage anhören")
check(c.get("/api/anlage/menue/9/ansage").status_code == 404, "Ansage, die es nicht gibt")
r = c.post("/api/anlage/sprache/probe", json=TTS)
check(r.status_code == 200 and r.mimetype == "audio/wav" and r.data[:4] == b"RIFF", "Probehören")
r = c.post("/api/anlage/sprache/probe", json={"text": ""})
check(r.status_code == 400 and r.get_json()["error"] == "Text fehlt.", "Probehören ohne Text")
def platzt(*a):
    raise RuntimeError("ffmpeg kaputt")
an.sprache.vorlesen = platzt
r = c.post("/api/anlage/sprache/probe", json=TTS)
check(r.status_code == 400 and "ffmpeg kaputt" in r.get_json()["error"], f"Probehören: Fehler der Sprachausgabe als 400 {r.status_code}")
an.sprache.vorlesen = echt

# Löschen entfernt die Ansage
check(c.delete("/api/anlage/menue/3").get_json()["ok"] and not (wav / "menue-3.wav").exists() and "[ivr-3]" not in ext.read_text(),
      "Menü gelöscht samt Ansage")
check(c.delete("/api/anlage/rufnummer/+4930274444").get_json()["ok"], "Rufnummer zum Menü gelöscht")
ok("menue", "1", name="Hauptmenü", number="200", tts={**TTS, "text": "Neuer Text"}, keys={"1": {"action": "dial", "target": "22"}})
for i in (2, 1):
    check(c.delete(f"/api/anlage/menue/{i}").get_json()["ok"], f"Menü {i} gelöscht")
check(menues() == {} and list(wav.glob("*.wav")) == [] and "[ivr-" not in ext.read_text(), "keine Menüs mehr")
ok("postfach", "21", eingeschaltet=True)

# --- Spracherkennung: Namen aus Anschlüssen und Gruppen, Sätze beim Speichern ---
ok("anschluss", "24", neu=True, name="Anna", standort=1)
SP = {"number": "203", "sprache": True, "namen": True,
      "keys": {"1": {"action": "dial", "target": "22", "stichworte": ["Küche", "Kochen"]}, "2": {"action": "hangup", "stichworte": "Tschüss"}}}
mnein("neu", "schon der Name von Anna (24)", **{**SP, "keys": {**SP["keys"], "2": {"action": "hangup", "stichworte": ["anna"]}}})
mnein("neu", "doppelt", **{**SP, "keys": {**SP["keys"], "2": {"action": "hangup", "stichworte": ["kochen"]}}})
gelesen.clear()
an.sprache.vorlesen = zaehlen
s, j = mput("neu", **SP)
mid = j["id"]
def saetze_da():
    return sorted(p.name for p in wav.glob(f"menue-{mid}-*.wav"))
SOLL = sorted([*(f"menue-{mid}-{a}-{e}.wav" for a, e in [("v", "1"), ("f", "1"), ("f", "2"), *[(a, e) for e in ("n21", "n22", "n24", "n30") for a in "vf"]]),
               f"menue-{mid}-u.wav"])     # u: Satz „ungültig“ (Menü mit Ansagetext)
check(s == 200 and j["ansage_fehler"] == "" and not j["ansage_veraltet"] and j["unbekannt"] == [], f"Menü mit Spracherkennung gespeichert {j}")
check((wav / f"menue-{mid}.wav").exists() and saetze_da() == SOLL, f"Ansage und Sätze erzeugt {saetze_da()}")
check(sorted(g[0] for g in gelesen) == sorted([TTS["text"], menue.UNGUELTIG, "Ich verbinde mit Keller.", "Keller, richtig? Sagen Sie Ja oder drücken Sie die 1.",
      "Tschüss, richtig? Sagen Sie Ja oder drücken Sie die 1."] + [t.format(n) for n in ("Thomas", "Keller", "Anna", "Alle")
      for t in ("Ich verbinde mit {}.", "{}, richtig? Sagen Sie Ja oder drücken Sie die 1.")]), "Texte der Sätze")
inhalt = json.loads(sqlite3.connect(d + "/cfg/telrise.db").execute("SELECT inhalt FROM menue WHERE id = ?", (mid,)).fetchone()[0])
check(inhalt["sprache"] and inhalt["namen"] and inhalt["keys"]["1"]["stichworte"] == ["Küche", "Kochen"]
      and inhalt["keys"]["2"]["stichworte"] == ["Tschüss"] and len(inhalt["erzeugt_saetze"]) == len(SOLL), "Stichworte und Schalter im Inhalt")
mm, j = menues()[mid], c.get("/api/anlage").get_json()
check(mm["sprache"] and mm["namen"] and not mm["ansage_veraltet"] and mm["unbekannt"] == []
      and not {"satz_dateien", "erzeugt_saetze", "erzeugt"} & set(mm), f"Menü in /api/anlage {set(mm)}")
check(j["sprache"]["erkennung"] is False and j["sprache"]["available"], "Dienst nicht erreichbar: erkennung falsch")
k = ext.read_text().split(f"[ivr-{mid}]")[1].split("\n[")[0]
check("Set(SPEECH_ENGINE(ziele)=alle:n30|anna:n24|keller:n22|kochen:1|küche:1|thomas:n21|tschüss:2)" in k
      and f"SpeechBackground(/etc/asterisk/telrise/sounds/menue-{mid},5)" in k and f"Playback(/etc/asterisk/telrise/sounds/menue-{mid}-v-n24)" in k
      and f"Set(IVR_FRAGE=/etc/asterisk/telrise/sounds/menue-{mid}-f-2)" in k, "Wählplan mit Wortliste und Sätzen")
# gleich gespeichert: nichts neu
n = len(gelesen)
s, j = mput(str(mid), **SP)
check(s == 200 and len(gelesen) == n and not j["ansage_veraltet"], "unverändert: nichts vorgelesen")
# Umbenennen: Sätze veraltet, erneut speichern erzeugt nur sie
ok("anschluss", "24", name="Anja", standort=1)
check(menues()[mid]["ansage_veraltet"] and "anja:n24" in ext.read_text(), "Anschluss umbenannt: Sätze veraltet, Wortliste neu")
s, j = mput(str(mid), **SP)
check(s == 200 and not j["ansage_veraltet"] and sorted(g[0] for g in gelesen[n:]) == ["Anja, richtig? Sagen Sie Ja oder drücken Sie die 1.",
      "Ich verbinde mit Anja."] and saetze_da() == SOLL, f"nur die Sätze mit dem neuen Namen {gelesen[n:]}")
# Ansage erneut erzeugen: Ansage und fehlende Sätze
(wav / f"menue-{mid}-f-2.wav").unlink()
check(menues()[mid]["ansage_veraltet"], "fehlender Satz: veraltet")
n = len(gelesen)
r = c.post(f"/api/anlage/menue/{mid}/ansage")
check(r.status_code == 200 and [g[0] for g in gelesen[n:]] == [TTS["text"], "Tschüss, richtig? Sagen Sie Ja oder drücken Sie die 1."]
      and saetze_da() == SOLL and not menues()[mid]["ansage_veraltet"], f"erneut erzeugt: Ansage und fehlender Satz {gelesen[n:]}")
# Sätze einzeln: scheitert nur die Nachfrage, bleibt „Ich verbinde mit …“ und der Fehler nennt die gescheiterte Datei
ok("anschluss", "24", name="Berta", standort=1)
def nachfrage_kaputt(text, *a):
    if "richtig" in text:
        raise RuntimeError("Piper hängt")
    return zaehlen(text, *a)
an.sprache.vorlesen = nachfrage_kaputt
(wav / f"menue-{mid}-v-n24.wav").unlink()
n = len(gelesen)
s, j = mput(str(mid), **SP)
check(s == 200 and j["ansage_fehler"] == f"Die Sätze ließen sich nicht erzeugen: menue-{mid}-f-n24 (RuntimeError: Piper hängt)"
      and (wav / f"menue-{mid}-v-n24.wav").exists() and [g[0] for g in gelesen[n:]] == ["Ich verbinde mit Berta."]
      and menues()[mid]["ansage_veraltet"], f"ein Satz scheitert, der andere bleibt {j.get('ansage_fehler')} {gelesen[n:]}")
an.sprache.vorlesen = zaehlen
s, j = mput(str(mid), **SP)
check(s == 200 and j["ansage_fehler"] == "" and not j["ansage_veraltet"] and saetze_da() == SOLL, "danach alles wieder aktuell")
# Anschluss gelöscht: Name fällt heraus, alte Sätze gehen beim nächsten Speichern
check(c.delete("/api/anlage/anschluss/24").get_json()["ok"], "Anschluss mit erkanntem Namen löschbar")
check("anja" not in ext.read_text() and f"exten => n24," not in ext.read_text() and not menues()[mid]["ansage_veraltet"],
      "gelöschter Anschluss: kein Name, keine Zeile")
s, j = mput(str(mid), **SP)
check(saetze_da() == [x for x in SOLL if "n24" not in x], f"Sätze zum gelöschten Anschluss entfernt {saetze_da()}")
# Sprachausgabe scheitert: Menü gespeichert, Fehler gemeldet, veraltet
an.sprache.vorlesen = kaputt
s, j = mput(str(mid), **{**SP, "keys": {**SP["keys"], "2": {"action": "hangup", "stichworte": ["Ende"]}}})
check(s == 200 and j["ansage_fehler"].startswith("Die Sätze ließen sich nicht erzeugen: menue-4-f-2 (Die Sprachausgabe (piper") and j["ansage_veraltet"]
      and menues()[mid]["keys"]["2"]["stichworte"] == ["Ende"]
      and "ende:2" in ext.read_text(), f"Satz nicht erzeugt: gespeichert, Fehler, veraltet {j}")
an.sprache.vorlesen = echt
# Spracherkennung aus: Sätze gehen (bis auf „ungültig“), Stichworte bleiben
s, j = mput(str(mid), **{**SP, "sprache": False})
check(s == 200 and saetze_da() == [f"menue-{mid}-u.wav"] and menues()[mid]["keys"]["1"]["stichworte"] == ["Küche", "Kochen"]
      and "Speech" not in ext.read_text(), "aus: keine Sätze, Stichworte bleiben")
mput(str(mid), **SP)
check(len(saetze_da()) == 10, "wieder an: Sätze da (9 und ungültig)")
# Dienst erreichbar: erkennung und unbekannte Wörter
import http.server, sprache_dienst
sprache_dienst.kennt = lambda w: w != "kochen"
class Dienst(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        code, jj = sprache_dienst.http_antwort(self.path)
        roh = json.dumps(jj).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(roh)))
        self.end_headers()
        self.wfile.write(roh)
    def log_message(self, *a):
        pass
srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Dienst)
threading.Thread(target=srv.serve_forever, daemon=True).start()
os.environ["SPRACHE_PORT"] = str(srv.server_address[1])
j = c.get("/api/anlage").get_json()
check(j["sprache"]["erkennung"] is True and next(m for m in j["menues"] if m["id"] == mid)["unbekannt"] == ["kochen"],
      "Dienst erreichbar, unbekanntes Stichwort gemeldet")
s, j = mput(str(mid), **SP)
check(s == 200 and j["unbekannt"] == ["kochen"], f"unbekannte Wörter beim Speichern {j}")
srv.shutdown()
srv.server_close()
os.environ["SPRACHE_PORT"] = "9"
# Löschen entfernt Ansage und alle Sätze
check(c.delete(f"/api/anlage/menue/{mid}").get_json()["ok"] and list(wav.glob("*.wav")) == [], "Menü gelöscht samt Sätzen")

# --- Zustand ---
# Ausgabe von Asterisk 20 (14.12.); „Rejected“ steht dort auch, wenn niemand antwortet
def asterisk(an1, an2, tk):
    ami.ausgabe = {"pjsip show registrations": f"""
 <Registration/ServerURI..............................>  <Auth....................>  <Status.......>
==========================================================================================

 leitung-1/sip:sip.example.net:5060                      leitung-1                   {an1}
 leitung-2/sip:192.168.10.1:5060                          leitung-2                   {an2}

Objects found: 2
""", "pjsip show contacts": f"""
  Contact:  kamailio/sip:172.30.78.20:5064                 31a8900a00 NonQual         nan
  Contact:  leitung-1/sip:sip.example.net:5060             57a69b0910 NonQual         nan
  Contact:  leitung-3/sip:10.0.0.5:5060                    57a69b0910 {tk}
"""}
    return {i: x["zustand"] for i, x in leitungen().items()}
check(asterisk("Registered        (exp. 77s)", "Rejected          (exp. 264s)", "Avail         0.874")
      == {1: "angemeldet", 2: "abgelehnt", 3: "ohne Anmeldung"}, "Zustand aus Asterisk")
ami.ausgabe["database show minuten"] = f"/minuten/1/{time.strftime('%Y%m%d')}                : 95\n/minuten/1/20200101      : 7\n2 results found.\n"
check({i: x["verbraucht"] for i, x in leitungen().items()} == {1: 95, 2: 0, 3: 0}, "verbrauchte Sekunden von heute")
gemeldet = []
class Melder:
    def action(self, name, Command): return {"Output": ami.ausgabe.get(Command, "")}
    def dbput(self, *x): gemeldet.append(x)
    def dbdel(self, *x): gemeldet.append(x)
alt, an.halten.ami = an.halten.ami, Melder()
an.stand_melden()
an.halten.ami = alt
check(gemeldet == [("leitung-weg", "1", "0"), ("leitung-weg", "2", "1"), ("leitung-weg", "3", "0")], f"Notruf meidet tote Leitungen {gemeldet}")
an.abgelehnt.clear()       # sonst gälte Leitung 2 noch als abgelehnt (gerade eben „Rejected (exp. 264s)“)
check(asterisk("Unregistered      (exp. 30s ago)", "Rejected          (exp. 8s)", "Unavail         nan")   # 2 = Fritz!Box: ohne Antwort 10 s
      == {1: "nicht erreichbar", 2: "nicht erreichbar", 3: "nicht erreichbar"}, "nicht erreichbar")
# Fritz!Box: nach Ablehnung neuer Versuch nach 30 s, ohne Antwort nach 10 s; die Ablehnung bleibt bis zum nächsten Versuch stehen
_reg = lambda st: (lambda b: " leitung-7/sip:192.168.178.1:5060    leitung-7    " + st + "\n" if "registrations" in b else "")
_fb = [{"id": 7, "art": "fritzbox", "anmelden": 1}]
check(an.zustand(_fb, _reg("Rejected          (exp. 25s)")) == {7: "abgelehnt"}, "Fritz!Box abgelehnt (25 s Pause > 10 s)")
check(an.zustand(_fb, _reg("Rejected          (exp. 4s)")) == {7: "abgelehnt"}, "kurz vor dem nächsten Versuch bleibt es bei abgelehnt")
an.abgelehnt[7] -= 30
check(an.zustand(_fb, _reg("Rejected          (exp. 8s)")) == {7: "nicht erreichbar"}, "danach ohne Antwort: nicht erreichbar")
check(an.zustand(_fb, _reg("Registered        (exp. 100s)")) == {7: "angemeldet"} and 7 not in an.abgelehnt, "angemeldet vergisst die Ablehnung")
check(asterisk("Unregistered", "Stopped", "NonQual         nan")
      == {1: "meldet sich an", 2: "abgelehnt", 3: ""}, "noch nicht versucht")
check(asterisk("Unregistered      (exp. 9s)", "Unregistered      (exp. 3s ago)", "Unknown         nan")
      == {1: "meldet sich an", 2: "meldet sich an", 3: ""}, "kurz nach dem Start von Asterisk")
gemeldet.clear()
an.halten.ami = Melder()
an.stand_melden()
an.halten.ami = alt
check(gemeldet == [], f"noch nicht versucht heißt nicht tot {gemeldet}")
ami.kaputt = True
check({x["zustand"] for x in leitungen().values()} == {""}, "ohne Asterisk unbekannt")
ami.kaputt = False

# --- Hinweise ---
import waehlplan
def hinweise(zustand="angemeldet", verbraucht=0, ort=None, leitung=None, anschluss=None, leer=False):
    """Eine vollständig eingerichtete Anlage, davon abweichend nur das Angegebene"""
    l = {"id": 1, "name": "Amt", "standort": 1, "transport": "tls", "ausland": 0, "minuten": 120, "gerufen": "to",
         "anmelden": 1, "host": "sip.example.net", "kennwort_gesetzt": True, "kennwort_lesbar": True, **(leitung or {})}
    d_ = waehlplan.Daten([{"id": 1, "name": "Zentrale", "vorwahl": "3027", "notruf_leitung": 1, **(ort or {})}],
                         [{"nummer": "21", "name": "Thomas", "standort": 1, "abgehend": "+4930271111", **(anschluss or {})}], [],
                         [] if leer else [{"e164": "+4930271111", "leitung": 1, "ziel": "21"}], [] if leer else [l])
    return [(h["stufe"], h["text"]) for h in anlage_asterisk.hinweise(d_, {1: zustand}, {1: verbraucht})]
def meldet(liste, stufe, teil):
    check(any(s == stufe and teil in t for s, t in liste), f"{stufe}: {teil} {liste}")
check(hinweise() == [], "alles in Ordnung: keine Hinweise")
check(hinweise("ohne Anmeldung") == [], "Leitung ohne Anmeldung ist in Ordnung")
check(hinweise("meldet sich an") == [], "Anmeldung läuft noch")
meldet(hinweise(ort={"notruf_leitung": None}), "bad", "keine Notrufleitung")
for z in ("abgelehnt", "nicht erreichbar"):
    meldet(hinweise(z), "bad", "Zentrale: Die Notrufleitung")
    meldet(hinweise(z), "bad", f"Amt: {z}")
meldet(hinweise(""), "warn", "unbekannt")
h = hinweise(leer=True, ort={"notruf_leitung": None}, anschluss={"abgehend": None})
check(len(h) == 1 and h[0][0] == "bad" and "110 und 112" in h[0][1], f"ohne Leitung genau ein Hinweis {h}")
meldet(hinweise(leitung={"transport": "udp"}), "info", "unverschlüsselt")
meldet(hinweise("", leitung={"kennwort_lesbar": False}), "bad", "Kennwort neu eingeben")
check(not any("unbekannt" in t for _, t in hinweise("", leitung={"kennwort_lesbar": False})), "Ursache statt „unbekannt“")
meldet(hinweise(ort={"proxy": 1}), "bad", "Amt: am Standort mit Proxy nur mit Anmeldung über UDP/TCP")      # transport tls
check({st for st, _ in hinweise(ort={"proxy": 1}, leitung={"transport": "udp", "anmelden": 1})} == {"info"}, "Proxy-Standort, UDP mit Anmeldung: nur der Hinweis „unverschlüsselt“")
meldet(hinweise(leitung={"ausland": 1}), "info", "Ausland")
meldet(hinweise(leitung={"anmelden": 0}), "bad", "Amt: über TLS nur mit Anmeldung")
meldet(hinweise(verbraucht=7200), "warn", "Minuten")
check(hinweise(verbraucht=7199) == [], "Minuten noch nicht verbraucht")
meldet(hinweise(anschluss={"abgehend": None}), "info", "21 Thomas")
stufen = [s for s, _ in hinweise("abgelehnt", leitung={"transport": "udp"}, verbraucht=7200)]
check(stufen == sorted(stufen, key=["bad", "warn", "info"].index), f"Wichtiges zuerst {stufen}")
d_ = waehlplan.Daten([{"id": 1, "name": "Z", "vorwahl": "", "notruf_leitung": 1}], [], [], [],
                     [{"id": 1, "name": "Box", "transport": "tls", "anmelden": 1, "ausland": 0, "minuten": 1, "gerufen": "fest", "kennwort_lesbar": True}])
meldet([(h["stufe"], h["text"]) for h in anlage_asterisk.hinweise(d_, {1: "angemeldet"}, {})], "warn", "noch keine Rufnummer")
j = c.get("/api/anlage").get_json()
check(j["hinweise"] and all({"stufe", "text"} <= set(h) <= {"stufe", "text", "ziel"} for h in j["hinweise"]), "API liefert Hinweise")
check(j["vorgaben"]["fritzbox"]["format"] == "national", "API liefert die Vorgaben je Art")
s, j = put("standort", "neu", name="Notrufprobe", vorwahl="", notruf_leitung=3)
check(s == 200 and [x["notruf_leitung"] for x in c.get("/api/anlage").get_json()["standorte"] if x["id"] == j["id"]] == [3],
      "neuer Standort gleich mit Notrufleitung")
nein("standort", "neu", "gibt es nicht", name="x", vorwahl="", notruf_leitung=99)
check(c.delete(f"/api/anlage/standort/{j['id']}").get_json()["ok"], "wieder weg")

# Asterisk benutzt ein geändertes Kennwort sonst erst beim nächsten Auffrischen, so lange stünde dort „angemeldet“
ami.befehle.clear()
ok("leitung", "1", kennwort="neu")
check(ami.befehle[-1] == "pjsip send register leitung-1" and len(ami.befehle) == 2, f"erst neu laden, dann neu anmelden {ami.befehle}")
ami.befehle.clear()
ok("leitung", "1", name="Festnetz", minuten=61, gleichzeitig=3, ausland=1, host=leitungen()[1]["host"], kennwort="")
check(not any("register" in b for b in ami.befehle), f"sonst bleibt sie angemeldet, sie ist dabei kurz nicht erreichbar {ami.befehle}")
ok("leitung", "1", port=5070)
check(ami.befehle[-1] == "pjsip send register leitung-1", "anderer Port")
ami.befehle.clear()
ok("leitung", "3", minuten=60)
check(not any("register" in b for b in ami.befehle), "Leitung ohne Anmeldung")

# --- Schlüsseldatei weg (Umzug) und Neustart ---
Path(d + "/cfg/anlage.key").unlink()
an2 = anlage_asterisk.AsteriskAnlage(Path(d + "/cfg"))
an2.schreiben()
l = leitungen()
check([l[i]["kennwort_lesbar"] for i in (1, 2, 3)] == [False, False, True] and l[1]["kennwort_gesetzt"], "Kennwort neu eingeben")
t = pj.read_text()
check("leitung-1]" not in t and "leitung-2]" not in t and "[leitung-3]" in t, "nur die unlesbaren Leitungen fehlen")
ok("leitung", "1", kennwort=PW)
check(leitungen()[1]["kennwort_lesbar"] and "[leitung-1]" in pj.read_text(), "neu eingegeben, Leitung wieder da")

# --- Konferenzräume ---
cb = Path(d + "/cfg/confbridge_anlage.conf")
def raeume():
    return {r["id"]: r for r in c.get("/api/anlage").get_json()["konferenzen"]}
befehle0 = len(ami.befehle)
s, j = put("konferenz", "neu", name="Besprechung", number="300", pin="1234", mpin="0987", max=10, music="default", announce=True)
check(s == 200 and j["ok"] and isinstance(j["id"], int), f"Raum angelegt {j}")
rid = j["id"]
check("exten => 300,1,Goto(conf-%d,s,1)" % rid in ext.read_text() and f"telrise-{rid}-bridge" in cb.read_text(), "Wählplan und Profile geschrieben")
check(ami.befehle[befehle0:].index("module reload app_confbridge.so") < ami.befehle[befehle0:].index("dialplan reload"),
      "ConfBridge wird vor dem Wählplan geladen")
r = raeume()[rid]
check(r["number"] == "300" and r["pin"] == "1234" and r["mpin"] == "0987" and r["max"] == 10 and r["music"] == "default"
      and r["announce"] is True and r["aktiv"] == 0, f"Raum in /api/anlage {r}")
nein("konferenz", "neu", "gibt es schon (Konferenzraum)", name="Zweiter", number="300")
nein("anschluss", "300", "gibt es schon", neu=True, name="x", standort=1)
nein("konferenz", "neu", "gibt es schon (Anschluss)", name="x", number="21")
nein("konferenz", "neu", "Nummer", name="x", number="")
nein("konferenz", "neu", "PIN: 3–8 Ziffern.", name="x", number="301", pin="12")
nein("konferenz", "neu", "Name", name="", number="301")
nein("konferenz", str(rid + 5), "gibt es nicht", name="x", number="301")
ok("konferenz", str(rid), name="Besprechung", number="300", pin="1234", mpin="0987", max=10, music="default")
check(len(raeume()) == 1, "eigene Nummer beim Ändern erlaubt")
check(raeume()[rid]["aufzeichnen"] is False and "record_" not in cb.read_text(), "Raum standardmäßig ohne Aufzeichnung")
ok("konferenz", str(rid), name="Besprechung", number="300", pin="1234", mpin="0987", max=10, music="default", aufzeichnen=True)
check(raeume()[rid]["aufzeichnen"] is True, "aufzeichnen gespeichert und gelesen")
check("record_" not in cb.read_text(), "Aufzeichnung der Anlage aus: Raum zeichnet nicht auf")
an.db.put("telrise-recording", {"enabled": True, "mode": "always", "notice": True, "leitungen": []})
an.schreiben()
check("record_file=/var/spool/asterisk/aufnahme/konf-%d.wav" % rid in cb.read_text(), "Aufzeichnung an: Profil mit record_file")
check("Playback(/etc/asterisk/telrise/sounds/rec-notice)" not in ext.read_text(), "ohne Ansage-WAV keine Ansage im Raum")
# Befund 2: Raum mit Aufzeichnen, Ansage an, aber keine WAV -> Standardansage wird erzeugt
wav = an.sounds / "rec-notice.wav"
ok("konferenz", str(rid), name="Besprechung", number="300", pin="1234", mpin="0987", max=10, music="default", aufzeichnen=True)
check(wav.exists() and "Playback(/etc/asterisk/telrise/sounds/rec-notice)" in ext.read_text(), "Raum mit Aufzeichnen: Standardansage erzeugt und gespielt")
wav.unlink()
r = c.put("/api/recording/settings", json={"enabled": True, "mode": "always", "notice": True, "leitungen": [], "transcript": False,
                                           "mail": False, "retention_days": 90, "min_secs": 3, "emails": {}, "default_email": ""})
check(r.status_code == 200 and wav.exists(), f"Tab Aufzeichnung kennt die Räume mit Aufzeichnen {r.get_json()}")
wav.unlink()
an.db.put("telrise-recording", {"enabled": True, "mode": "always", "notice": True, "leitungen": []})
an.schreiben()
ok("konferenz", str(rid), name="Besprechung", number="300", pin="1234", mpin="0987", max=10, music="default")
check(raeume()[rid]["aufzeichnen"] is True, "ohne Angabe bleibt aufzeichnen")
ok("konferenz", str(rid), name="Besprechung", number="300", pin="1234", mpin="0987", max=10, music="default", aufzeichnen=False)
check(raeume()[rid]["aufzeichnen"] is False and "record_" not in cb.read_text(), "aufzeichnen wieder aus")
an.db.put("telrise-recording", {})
an.schreiben()
ok("rufnummer", "+4930275555", neu=True, leitung=1, ziel="300")
check("exten => +4930275555,1,Goto(conf-%d,s,1)" % rid in ext.read_text(), "Rufnummer → Raum")
nein("konferenz", str(rid), "Wird noch benutzt: Rufnummer +4930275555", name="Besprechung", number="301")
s, j = mput("neu", name="Konfmenü", number="201", keys={"1": {"action": "conf", "target": str(rid)}})
check(s == 200 and j["ok"], f"Menü mit Raum {j}")
mnein("neu", "Konferenzraum auswählen.", number="202", keys={"1": {"action": "conf", "target": "99"}})
r = c.delete(f"/api/anlage/konferenz/{rid}")
check(r.status_code == 400 and "Wird noch benutzt: Rufnummer +4930275555, Menü Konfmenü." in r.get_json()["error"], f"Raum bleibt {r.get_json()}")
check(c.delete("/api/anlage/rufnummer/+4930275555").get_json()["ok"], "Rufnummer weg")
ok("konferenz", str(rid), name="Besprechung", number="302", pin="1234", mpin="0987")
check("exten => 302,1,Goto(conf-%d,s,1)" % rid in ext.read_text() and "Goto(conf-%d,s,1)" % rid in ext.read_text().split("[ivr-")[-1],
      "Nummer ändern geht, wenn nur ein Menü per ID zeigt; das Menü springt weiter auf conf-<id>")
ok("konferenz", str(rid), name="Besprechung", number="300", pin="1234", mpin="0987")
check(c.delete("/api/anlage/menue/%d" % max(menues())).get_json()["ok"], "Menü weg")
ami.ausgabe["confbridge list"] = f"Conference Bridge Name  Users  Marked  Locked?\n=====  =====\ntelrise-{rid}  2  0  unlocked\n"
check(raeume()[rid]["aktiv"] == 2, "Teilnehmer aus confbridge list")
ami.ausgabe.clear()
ok("konferenz", str(rid), name="Besprechung", number="301", pin="1234", mpin="0987")
check("exten => 301,1,Goto(conf-%d,s,1)" % rid in ext.read_text(), "Nummer geändert, wenn nichts darauf zeigt")
check(c.delete(f"/api/anlage/konferenz/{rid}").get_json()["ok"] and raeume() == {} and f"telrise-{rid}" not in cb.read_text()
      and "conf-" not in ext.read_text(), "Raum gelöscht")
check(c.delete(f"/api/anlage/konferenz/{rid}").status_code == 400, "zweimal löschen geht nicht")

# --- Jitsi-Räume im Nummernraum ---
def jraeume(rooms):
    r = c.post("/api/jitsi/rooms", json={"rooms": rooms, "moh": "default"})
    return r.status_code, r.get_json()
an.db.put("telrise-jitsi", {**an.db.get("telrise-jitsi", {}), "muc": "conference.jitsi.example.de"})
s, j = jraeume([{"number": "21", "room": "team"}])
check(s == 400 and "gibt es schon (Anschluss)" in j["error"], f"Jitsi-Raum auf Anschlussnummer abgelehnt {j}")
s, j = jraeume([{"number": "", "name": "nurname", "room": "team"}])
check(s == 400 and "Nummer" in j["error"], f"Jitsi-Raum ohne Nummer abgelehnt {j}")
s, j = jraeume([{"number": "88000", "room": "team"}, {"number": "123456", "room": "zu-lang"}])
check(s == 400 and "2 bis 5 Ziffern" in j["error"], f"Jitsi-Raum mit 6 Ziffern abgelehnt {j}")
s, j = jraeume([{"number": "880", "room": "team-a", "name": "Team"}])
check(s == 200 and j["ok"] and not gefragt[-1:] == [("show running-config | section dial-peer voice",)], f"Jitsi-Raum gespeichert {j}")
check("exten => 880,1,Set(__JITSI_RAUM=team-a@conference.jitsi.example.de)" in ext.read_text(), "Jitsi-Raum im Wählplan")
wc = Path(d + "/cfg/extensions_confwait.conf").read_text()
check("${JITSI_RAUM}" in wc and "X-Telrise-Room)" not in wc.splitlines()[3], "Warteraum der Anlage liest JITSI_RAUM")
check(c.get("/api/jitsi").get_json()["anlage"] is True, "Tab Jitsi weiß von der Anlage")
jl = c.get("/api/anlage").get_json()["jitsi"]
check([(x["number"], x["room"]) for x in jl] == [("880", "team-a")], f"Jitsi-Räume in /api/anlage {jl}")
nein("anschluss", "880", "gibt es schon (Jitsi-Raum)", neu=True, name="x", standort=1)
nein("konferenz", "neu", "gibt es schon (Jitsi-Raum)", name="x", number="880")
ok("rufnummer", "+4930275556", neu=True, leitung=1, ziel="880")
check("exten => +4930275556,1,Goto(von-geraet,880,1)" in ext.read_text(), "Rufnummer → Jitsi-Raum")
s, j = mput("neu", name="Jitsimenü", number="203", keys={"1": {"action": "jitsi", "target": "880"}})
check(s == 200 and j["ok"], f"Menü mit Jitsi-Raum {j}")
mnein("neu", "Jitsi-Raum auswählen.", number="204", keys={"1": {"action": "jitsi", "target": "881"}})
s, j = jraeume([{"number": "881", "room": "team-a"}])
check(s == 400 and "Wird noch benutzt: Rufnummer +4930275556, Menü Jitsimenü." in j["error"], f"Jitsi-Raum umnummerieren abgelehnt {j}")
s, j = jraeume([])
check(s == 400 and "Wird noch benutzt" in j["error"], "Jitsi-Raum löschen abgelehnt")
r = c.put("/api/module/jitsi", json={"an": False})
check(r.status_code == 400 and "Rufnummer +4930275556" in r.get_json()["error"], f"Modul Jitsi lässt sich nicht ausschalten {r.get_json()}")
check(c.delete("/api/anlage/rufnummer/+4930275556").get_json()["ok"] and c.delete("/api/anlage/menue/%d" % max(menues())).get_json()["ok"], "Nutzer weg")
r = c.put("/api/module/jitsi", json={"an": False})
check(r.status_code == 200 and "880" not in ext.read_text().split("[von-adresse]")[0], f"Modul Jitsi aus: Raum nicht im Wählplan {r.get_json()}")
nein("rufnummer", "+4930275556", "ausgeschaltet", neu=True, leitung=1, ziel="880")
s, j = jraeume([{"number": "880", "room": "team-a"}])
check(s == 400 and "ausgeschaltet" in j["error"], f"Modul aus: Räume nicht änderbar {j}")
check(c.put("/api/module/jitsi", json={"an": True}).status_code == 200, "Modul Jitsi wieder an")
s, j = jraeume([])
check(s == 200 and "JITSI_RAUM" not in ext.read_text(), "Jitsi-Räume gelöscht")

# --- wegräumen ---
ok("anschluss", "21", name="Thomas", standort=1)
an.db.put("telrise-recording", {"enabled": True, "mode": "always", "leitungen": [1, 2, 3]})
an.schreiben()
check([z for z in ext.read_text().split("[aufnahme]\n")[1].splitlines() if z.startswith("exten")]
      == ["exten => 1,1,Return(always)", "exten => 2,1,Return(always)", "exten => 3,1,Return(always)"],
      "[aufnahme] nennt die gewählten Leitungen")
for x in ("rufnummer/+4930271111", "rufnummer/+4930272222", "rufnummer/+4930273333", "leitung/1", "leitung/2", "leitung/3"):
    check(c.delete("/api/anlage/" + x).get_json()["ok"], f"{x} gelöscht")
    if x.startswith("leitung/"):
        check(int(x[8:]) not in an.db.get("telrise-recording", {})["leitungen"], f"{x} nicht mehr in der Aufzeichnung")
check(an.db.get("telrise-recording", {})["leitungen"] == [] and an.db.get("telrise-recording", {})["enabled"] is True,
      "Einstellungen sonst unverändert, keine Leitung mehr aufgezeichnet")
an.schreiben()
check([z for z in ext.read_text().split("[aufnahme]\n")[1].splitlines() if z.startswith("exten")] == [], "[aufnahme] ohne Zeilen")
an.db.put("telrise-recording", {})
check("leitung-" not in pj.read_text(), "keine Leitung mehr in der Datei")

# --- übrige Teile ohne CME ---
check(an.numbers() == [{"number": "21", "name": "Thomas"}, {"number": "22", "name": "Keller"}], "Nummern für den Tab Benutzer")
tok = c.post("/api/phoneapp/geheimnisse", json={}).get_json()["token"]
i = c.get("/client/v1/info?ext=21&device=LABa", headers={"Authorization": f"Bearer {tok}"}).get_json()
check(i["ok"] and i["mobile_auth"]["username"] == "LABa" and i["cme_host"] == "anlage.test" and i["cme_ip"] == "", "Info für die App")
for pfad in ("/", "/api/users", "/api/phonebook", "/api/phonebook/speeddials", "/api/phoneapp", "/api/phoneapp/devices",
             "/api/sharedline", "/api/acme", "/healthz", "/api/auth/info", "/api/user", "/static/phoneapp.js",
             "/static/anlage.js", "/static/menue.js", "/static/users.js", "/static/phonebook.js", "/static/acme.js"):
    check(c.get(pfad).status_code == 200, f"{pfad} geht")
seite = c.get("/").get_data(as_text=True)
check('neuMethode: "PUT"' in (Path(__file__).resolve().parent.parent / "static" / "anlage.js").read_text(encoding="utf-8"), "Tab Anlage legt Menüs mit PUT an")
_ed = (Path(__file__).resolve().parent.parent / "static" / "menue.js").read_text(encoding="utf-8")
check(all(x in _ed for x in ("name=\"sprache\"", "name=\"namen\"", "name=\"stichworte\"", "body.keys", "stichworte", "Spracherkennung nicht erreichbar", "kennt die Erkennung nicht")), "Editor hat Felder für Spracherkennung")
check("anschluss-card" in seite and "menue-card" in seite and "/static/menue.js" in seite and "CME Telefonanlage" not in seite and "f-phone" not in seite, "eigene Startseite ohne CME-Teile")
check([x["tag"] for x in c.get("/api/phoneapp/devices").get_json()["numbers"]] == ["21", "22"], "Anschlüsse im Formular")
check(c.post("/api/phonebook/entries", json={"number": "030271234", "name": "Max"}).get_json()["ok"], "Telefonbuch")
check(c.get("/api/status").status_code == 404 and c.get("/api/voicemail").status_code == 404, "CME-Teile sind nicht da")
check(gefragt == [], f"der Router wird nie gefragt: {gefragt}")
try:
    anlage_asterisk.KeineCme().configure(["x"])
    check(False, "Router ohne CME")
except Exception as e:
    check("CME" in str(e), "ohne CME gibt es keinen Router")

# Kamailio meldet eine Anmeldung: Anzeige im Tab Softphone
import socket, time
so = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
so.settimeout(0.5)
for _ in range(20):
    so.sendto(("NOTIFY sip:telrise@127.0.0.1 SIP/2.0\r\nVia: SIP/2.0/UDP x;branch=z9hG4bK1\r\nFrom: <sip:k@x>;tag=1\r\n"
               "To: <sip:c@x>\r\nCall-ID: 1\r\nCSeq: 1 NOTIFY\r\nEvent: x-telrise-app\r\nX-Telrise-Device: LABa\r\n"
               "X-Telrise-Number: 21\r\nX-Telrise-Expires: 600\r\nContent-Length: 0\r\n\r\n").encode(), ("127.0.0.1", 5074))
    try:
        so.recv(2000)
        break
    except OSError:
        time.sleep(0.2)
for _ in range(20):                                 # die Bestätigung geht hinaus, bevor die Anmeldung eingetragen ist
    sl = c.get("/api/sharedline").get_json()
    if sl["apps"]:
        break
    time.sleep(0.1)
check([(a["name"], a["state"]) for a in sl["apps"]] == [("LABa", "angemeldet")] and not sl["error"], f"Anmeldung sichtbar {sl['error']}")

# gleichzeitiges Anlegen derselben Nummer: genau einer gewinnt
erg = []
ts = [threading.Thread(target=lambda: erg.append(put("anschluss", "40", neu=True, name="x", standort=1)[0])) for _ in range(6)]
[t.start() for t in ts]; [t.join() for t in ts]
check(sorted(erg) == [200] + [400] * 5, f"gleichzeitig angelegt: {erg}")
print("ok")

# gehaltene Gespräche: Meldung der App und Ereignis aus Asterisk treffen sich in halten.py
class Ereignisse:
    def getvar(self, ch, name):
        return {"ANLAGE_NR": "21", "BRIDGEPEER": "x", "CHANNEL(pjsip,call-id)": "c1", "CHANNEL(pjsip,local_tag)": "ast",
                "CHANNEL(pjsip,remote_tag)": "dev"}.get(name, "")

    def action(self, *a, **f): pass
    def dbput(self, *a): pass
    dbdel = dbdeltree = dbput


ami.kaputt = False
check(an.halten is not None, "Halten ist eingerichtet")
an.halten.ami, an.halten.warten = Ereignisse(), 0
H = {"Authorization": "Bearer " + c.post("/api/phoneapp/geheimnisse", json={}).get_json()["token"]}
last = c.get("/client/v1/events?ext=21&since=0", headers=H).get_json()["last"]
r = c.post("/client/v1/held", headers=H, json={"device": "LABgig", "held": "1", "callId": "c1", "localTag": "x",
                                               "remoteTag": "y", "remoteURI": "sip:22@z"}).get_json()
check(r["ok"] and r["sent"] == 0, "Meldung der App löst allein nichts aus")
an.halten.handle({"Event": "Hold", "Channel": "PJSIP/kamailio-1", "ConnectedLineNum": "22", "ConnectedLineName": "Keller"})
an.halten.faellig()
e = c.get(f"/client/v1/events?ext=21&since={last}&wait=0", headers=H).get_json()["events"]
check(len(e) == 1 and {k: v for k, v in e[0].items() if k not in ("id", "time")} == {
    "type": "held", "callId": "c1", "localTag": "ast", "remoteTag": "dev", "remoteURI": "sip:22@anlage.test",
    "remoteName": "Keller", "holder": "LABgig"}, f"Ereignis für die anderen Geräte {e}")

# --- Aufzeichnung: derselbe AMI-Strom, derselbe Tab wie mit CME
check(an.aufnahmen is not None, "Aufnahmen sind eingerichtet")
RID = "20261216-101500-a1b2c3"
an.halten.handle({"Event": "UserEvent", "UserEvent": "AufnahmeBeginn", "ID": RID, "Kanal": "PJSIP/leitung-1-0001", "Richtung": "out",
                  "Leitung": "1", "Intern": "21", "Extern": "+4930123456", "Modus": "demand"})
g = c.get("/api/recording").get_json()
check(g["ok"] and g["anlage"] is True and [a["id"] for a in g["active"]] == [RID] and g["active"][0]["numbers"] == ["21", "+4930123456"],
      f"/api/recording zeigt das laufende Gespräch {g.get('active')}")
check(g["settings"]["enabled"] is False and [n["number"] for n in g["numbers"]] == [a["nummer"] for a in an.daten().anschluesse],
      f"Standard: aus; Rufnummern = Anschlüsse {g['numbers']}")
an.halten.auch.alle()
check(c.get("/api/recording").get_json()["active"] == [], "neue Verbindung zu Asterisk leert die Buchführung")
# Befund 4: „Probehören“ im Tab Aufzeichnung ohne CME geht an die Sprachausgabe der Anlage (vmapps gibt es hier nicht)
js = open(os.path.join(ROOT, "static", "recording.js"), encoding="utf-8").read()
check('fetch("/api/anlage/sprache/probe"' in js, "recording.js: Probehören ohne CME über die Anlage")
check(c.post("/api/vmapps/tts/preview", json={"text": "x"}).status_code == 404, "vmapps gibt es ohne CME nicht")
r = c.post("/api/anlage/sprache/probe", json={"text": "Dieses Gespräch wird aufgezeichnet.", "voice": "de_DE-thorsten-medium", "speed": "1.0"})
check(r.status_code == 200 and r.data[:4] == b"RIFF", f"Probehören mit dem Formular des Tabs (Tempo als Text) {r.status_code}")
# „nicht erreichbar“: Fritz!Box und TK-Anlage bekommen je einen eigenen Hinweis, andere Arten nicht
_d = type("D", (), {"leitungen": [{"id": 1, "art": "fritzbox", "kennwort_lesbar": True},
                                  {"id": 2, "art": "trunk", "kennwort_lesbar": True},
                                  {"id": 3, "art": "provider", "kennwort_lesbar": True}]})()
_k = anlage_asterisk.leitungen_kaputt(_d, {1: "nicht erreichbar", 2: "nicht erreichbar", 3: "nicht erreichbar"})
check("Anmeldung aus dem Internet erlauben" in _k[1] and "Gegenstelle" not in _k[1], "Fritz!Box nicht erreichbar: Hinweis auf die Anmeldung von außerhalb")
check("Gegenstelle" in _k[2] and "Fritz!Box" not in _k[2], "TK-Anlage nicht erreichbar: Hinweis auf die Gegenstelle")
check(_k[3] == "nicht erreichbar. Bitte Server, Port und Transport prüfen.", "Provider nicht erreichbar: kein Zusatz")

# --- Interne Nummer ändern: 21 -> 71, alles zieht mit um ---
import shutil as _sh
import umnummerieren
_d, _cfg = an.daten(), Path(d + "/cfg")
_a21 = next(a for a in _d.anschluesse if a["nummer"] == "21")
_felder = dict(name=_a21["name"], standort=_a21["standort"], abgehend=_a21["abgehend"] or "")
nein("anschluss", "21", "gibt es schon", nummer="22", **_felder)
nein("anschluss", "21", "Notrufnummer", nummer="112", **_felder)
check(any(a["nummer"] == "21" for a in an.daten().anschluesse), "nach Ablehnung unverändert")
an.db.put("telrise-users", {"users": {"a@example.com": {"numbers": ["22", "21"]}}})
an.db.put("rufumleitung", {"21": {"immer": "", "besetzt": "", "keine": "", "sekunden": 20}, "22": {"immer": "21", "besetzt": "", "keine": "", "sekunden": 20}})
an.db.put("ki-empfang", {"personen": [{"name": "T", "anschluss": "21", "weitere": ["21"]}], "erzeugt": {"ki-verbinde-21": "x"}})
an.db.put("warteschlangen", {"queues": [{"id": "q1", "name": "Q", "number": "88", "strategy": "ringall", "members": ["21", "22"], "music": "", "ring": 15,
                                         "retry": 3, "maxwait": 60, "announce": False, "frei": True, "fallback": {"action": "ivr", "target": "21"}}], "music": []})
_c = an.db.anlage()
_c.execute("INSERT OR REPLACE INTO gruppe (nummer, name, mitglieder, sekunden) VALUES ('87', 'G', '[\"21\", \"22\"]', 30)")
_c.execute("INSERT OR REPLACE INTO postfach (nummer, pin) VALUES ('21', '1234')")
_c.execute("INSERT OR REPLACE INTO rufnummer (e164, leitung, ziel, notbetrieb_an) VALUES ('+4930999001', 1, '21', '21'), ('+4930999002', 1, 'ki:21', NULL)")
_sh.rmtree(d + "/spool/default/21", ignore_errors=True)
Path(d + "/spool/default/21/INBOX").mkdir(parents=True)
Path(d + "/spool/default/21/INBOX/msg0000.wav").write_bytes(b"x")
an.sounds.mkdir(parents=True, exist_ok=True)
(an.sounds / "menue-9-v-n21.wav").write_bytes(b"x")
(an.sounds / "ki-verbinde-21.wav").write_bytes(b"x")
_chat = app.config["CHAT"]
_chat.senden("21", "22", "Hallo")
_stand = _chat.stand
_mob = an.db.get("telrise-phoneapp-mobile", {})
_vorher = {k: v for k, v in _mob.items() if v.get("number") == "21"}
check(bool(_vorher), "21 hat Geräte")
_s, _j = put("anschluss", "21", nummer="71", **_felder)
check(_s == 200 and _j["ok"] and "hinweis" not in _j, f"umnummeriert {_j}")
_d = an.daten()
check({"71"} == {a["nummer"] for a in _d.anschluesse} & {"21", "71"}, "Anschluss heißt 71")
check(next(g for g in _d.gruppen if g["nummer"] == "87")["mitglieder"] == ["71", "22"], "Gruppe")
check([p["pin"] for p in _d.postfaecher if p["nummer"] == "71"] == ["1234"] and not any(p["nummer"] == "21" for p in _d.postfaecher), "Postfach samt PIN")
_r = {r["e164"]: r for r in _d.rufnummern}
check(_r["+4930999001"]["ziel"] == _r["+4930999001"]["notbetrieb_an"] == "71" and _r["+4930999002"]["ziel"] == "ki:71", "Rufnummern")
check(not any(r["ziel"] in ("21", "ki:21") for r in _d.rufnummern), "keine Rufnummer zeigt mehr auf 21")
check(an.db.get("telrise-users", {})["users"]["a@example.com"]["numbers"] == ["22", "71"], "Benutzer")
_u = an.db.get("rufumleitung", {})
check("71" in _u and "21" not in _u and _u["22"]["immer"] == "71", "Umleitungen")
_k = an.db.get("ki-empfang", {})
check(_k["personen"][0]["anschluss"] == "71" and _k["personen"][0]["weitere"] == ["71"] and _k["erzeugt"] == {"ki-verbinde-71": "x"}, "KI-Empfang")
_q = an.db.get("warteschlangen", {})["queues"][0]
check(_q["members"] == ["71", "22"] and _q["fallback"] == {"action": "ivr", "target": "21"}, "Warteschlange; ID eines Menüs bleibt")
check(Path(d + "/spool/default/71/INBOX/msg0000.wav").exists() and not Path(d + "/spool/default/21").exists(), "Voicemails")
check((an.sounds / "menue-9-v-n71.wav").exists() and (an.sounds / "ki-verbinde-71.wav").exists(), "Ansagen")
_m = [x for x in _chat.abholen("71", _stand)["nachrichten"] if x["text"] == "Hallo"]
check(_m and _m[0]["von"] == "71" and not _chat.abholen("21", 0)["nachrichten"], "Chat zieht mit um und kommt neu")
_nachher = an.db.get("telrise-phoneapp-mobile", {})
check(all(_nachher[k]["number"] == "71" and _nachher[k].get("password") == v.get("password") for k, v in _vorher.items()), "Geräte: neue Nummer, Kennwort bleibt")
check("exten => 71," in ext.read_text() and "exten => 21," not in ext.read_text(), "Wählplan")
check(umnummerieren._satz("menue-2-f-21", "21", "71") == "menue-2-f-71" and umnummerieren._satz("menue-21-v-1", "21", "71") == "menue-21-v-1", "Sätze: nicht die ID des Menüs")

# --- E-Mail am Anschluss, unabhängig vom Postfach; daraus die Adresse an allen SIP-Domains ---
_f = {**_felder, "abgehend": next(a for a in an.daten().anschluesse if a["nummer"] == "71")["abgehend"] or ""}
_dom = {"SIP_PUBLIC_DOMAIN": "anlage.test", "SIP_GW_NAME": "sip.anlage.test"}
os.environ.update(_dom)
an.db.put("telrise-users", {"users": {"kueche@anlage.test": {"numbers": ["22"]}}})
_doms = app.config["SIP_DOMAINS"]()
check(_doms and _doms[0] == "anlage.test", f"SIP-Domains {_doms}")
def _a(nr):
    return next(a for a in c.get("/api/anlage").get_json()["anschluesse"] if a["nummer"] == nr)
_c.execute("UPDATE postfach SET email = 'Thomas@example.com' WHERE nummer = '71'")
check(_a("71")["email"] == "" and _a("71")["adressen"] == [], "Adresse des Postfachs allein wird keine SIP-Adresse")
nein("anschluss", "71", "einzelne Adresse", email="a@b, c@d", **_f)
ok("anschluss", "71", email="Thomas@example.com", **_f)
check(_a("71")["adressen"] == [f"thomas@{x}" for x in _doms], f"erreichbar an allen Domains {_a('71')}")
_al = (Path(d) / "push" / "sip-aliases").read_text()
check("\nthomas 71 " in _al and "\nvoicemail.thomas 000071" in _al and "\nkueche 22" in _al, _al)
_pf = lambda: next(p["email"] for p in an.daten().postfaecher if p["nummer"] == "71")
ok("anschluss", "71", email="tw@example.com", **_f)
check(_pf() == "tw@example.com", "Postfach zieht mit")
ok("postfach", "71", eingeschaltet=True, mail=False)
check(_pf() == "" and _a("71")["email"] == "tw@example.com", "Benachrichtigung aus, E-Mail am Anschluss bleibt")
ok("anschluss", "71", email="tw2@example.com", **_f)
check(_pf() == "", "Benachrichtigung bleibt aus")
ok("postfach", "71", eingeschaltet=True, mail=True)
check(_pf() == "tw2@example.com", "Benachrichtigung an")
ok("postfach", "71", eingeschaltet=True, email="eigene@example.com")
ok("anschluss", "71", email="kueche@example.com", **_f)
check(_pf() == "eigene@example.com", "eigene Adresse von der Benutzerseite bleibt")
check(_a("71")["adresse_bei"] == "22" and _a("71")["adressen"] == [] and _a("22")["adressen"], "Tab Benutzer geht vor")
ok("anschluss", "71", nummer="72", email="tw@example.com", **_f)
check(_a("72")["email"] == "tw@example.com" and an.db.get("anschluss-mail", {}) == {"72": "tw@example.com"}, "umnummeriert samt E-Mail")
ok("anschluss", "72", **_f)
check(_a("72")["email"] == "tw@example.com", "Feld fehlt: bleibt")
ok("anschluss", "72", email="", **_f)
check(an.db.get("anschluss-mail", {}) == {} and "thomas" not in (Path(d) / "push" / "sip-aliases").read_text(), "leer: weg")
os._exit(0)
