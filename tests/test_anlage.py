"""Treiber-Schnittstelle (anlage.py), CME als erster Treiber. Start: tests/run.sh test_anlage

tests/daten/telrise-befehle.json hält fest, was telrise beim Anlegen und Umstellen von Mobilgeräten an den Router schickt.
Aufgezeichnet vor Einführung der Schnittstelle; der CME-Treiber muss genau dasselbe schicken.
Neu aufzeichnen (nur bei gewollter Änderung): python tests/test_anlage.py --aufzeichnen <Datei>"""
import json, os, re, sys, tempfile
from pathlib import Path
d = tempfile.mkdtemp()
os.environ.update(TELRISE_DEMO="true", PHONEAPP_DATA_DIR=d + "/push", VM_REC_DIR=d + "/rec", CME_HOST="192.168.20.4",
                  VM_HOST_IP="192.168.10.110", SIP_GW_NAME="sip-gw.example.de")
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


import telrise


class Mitschnitt(telrise.DemoRouter):
    """Demo-Router, der jeden Befehl aufschreibt (Passwörter ersetzt)"""
    def __init__(self):
        self.log = []
        super().__init__()

    def show(self, cmd):
        self.log.append(["show", cmd])
        return super().show(cmd)

    def configure(self, lines):
        self.log.append(["configure", [re.sub(r"( password )\S+", r"\1***", l) for l in lines]])
        return super().configure(lines)

    def save(self):
        self.log.append(["save"])
        return super().save()


router = Mitschnitt()
app = telrise.create_app(router)
c = app.test_client()


def ablauf() -> list:
    """Mobilgeräte anlegen und umstellen: [[Schritt, Status, Antwort, Befehle], …]"""
    out = []

    def schritt(name, url, body):
        router.log.clear()
        r = c.post(url, json=body)
        out.append([name, r.status_code, r.get_json(), list(router.log)])

    dns, _ = telrise.parse_voice_register_config(super(Mitschnitt, router).show("show running-config | section voice register"))
    solo = next(t for t, x in dns.items() if x.get("number") and not x.get("shared"))
    zwei = next(t for t, x in dns.items() if x.get("number") and t != solo)
    neu = "/api/phoneapp/mobiles"
    schritt("erstes Gerät einer Nummer ohne Shared Line", neu, {"name": "MOBeins", "dn": solo})
    schritt("zweites Gerät derselben Nummer", neu, {"name": "MOBzwei", "dn": solo})
    schritt("gleicher Name", neu, {"name": "mobEINS", "dn": solo})
    schritt("unbekannte Nummer", neu, {"name": "MOBdrei", "dn": "999"})
    schritt("ungültiger Name", neu, {"name": "x", "dn": solo})
    schritt("andere Nummer", neu + "/MOBzwei/number", {"dn": zwei})
    schritt("zurück", neu + "/MOBzwei/number", {"dn": solo})
    schritt("andere Nummer unbekannt", neu + "/MOBzwei/number", {"dn": "999"})
    schritt("unbekanntes Gerät", neu + "/Fremd/number", {"dn": solo})
    # Pool ohne Codec und ohne gemerkte Zugangsdaten: wird ergänzt
    _, pools = telrise.parse_voice_register_config(super(Mitschnitt, router).show("show running-config | section voice register"))
    tag = next(t for t, p in pools.items() if p["device_id"].upper().startswith("MOB"))
    super(Mitschnitt, router).configure([f"voice register pool {tag}", " no voice-class codec 3"])
    schritt("Pool ohne Codec", neu, {"name": "MOBvier", "dn": solo})
    # Meldung der App „halte ein Gespräch"
    tok = c.get("/api/phoneapp").get_json()["token"]
    number = next(x["number"] for x in c.get(neu).get_json()["devices"] if x["name"] == "MOBeins")
    router.log.clear()
    r = c.post("/client/v1/held", headers={"Authorization": f"Bearer {tok}"}, json={
        "device": "MOBeins", "held": "1", "callId": "a@192.168.20.4", "localTag": "1", "remoteTag": "2",
        "remoteURI": "sip:1@192.168.20.4", "remoteName": "x"})
    out.append(["App hält", r.status_code, r.get_json(), list(router.log)])
    ev = c.get(f"/client/v1/events?ext={number}&since=1&wait=0", headers={"Authorization": f"Bearer {tok}"}).get_json()
    out.append(["Ereignis", [{k: v for k, v in e.items() if k not in ("id", "ts", "time")} for e in ev.get("events", [])]])
    return out


DATEI = Path(__file__).parent / "daten" / "telrise-befehle.json"
jetzt = ablauf()
if sys.argv[1:2] == ["--aufzeichnen"]:
    Path(sys.argv[2]).write_text(json.dumps(jetzt, indent=1, ensure_ascii=False) + "\n")
    sys.exit(0)

import anlage

# Betrieb wählen
check(anlage.betrieb({}) == "cme" and anlage.betrieb({"ANLAGE": ""}) == "cme" and anlage.betrieb({"ANLAGE": " CME "}) == "cme",
      "ohne Angabe: CME")
check(anlage.betrieb({"ANLAGE": "asterisk"}) == "asterisk", "asterisk")
try:
    anlage.betrieb({"ANLAGE": "fritz"})
    check(False, "unbekannter Betrieb")
except SystemExit as e:
    check("fritz" in str(e) and "cme" in str(e), f"unbekannter Betrieb bricht ab: {e}")

# CME-Treiber schickt genau die alten Befehle
alt = json.loads(DATEI.read_text())
for a, j in zip(alt, json.loads(json.dumps(jetzt))):
    check(a == j, f"wie vor der Umstellung: {a[0]}" + ("" if a == j else f"\nalt {a}\nneu {j}"))
check(len(alt) == len(jetzt), "gleich viele Schritte")
check(alt[-1][1] and alt[-1][1][0]["type"] == "held", "Vergleich enthält das Ereignis „gehalten“")

an = app.config["ANLAGE"]
check(an.name == "cme" and an.tabs == anlage.TABS_CME, "CME ist der Standard")
m = c.get("/api/meta").get_json()
check(m["anlage"] == "cme" and m["tabs"] == list(anlage.TABS_CME) and m["demo"] is True, "/api/meta nennt Anlage und Tabs")
js = (Path(ROOT) / "static" / "tabs.js").read_text()
check(re.findall(r'^    \{ id: "(\w+)"', js, re.M) == list(anlage.TABS_CME), "Tabs in tabs.js = TABS_CME")
nums = an.numbers()
check(nums and all(set(n) == {"number", "name"} for n in nums)
      and nums == [{"number": n["number"], "name": n["name"]} for n in c.get("/api/users").get_json()["numbers"]
                   if n["kind"] == "phone"], "numbers() = Nummern im Tab Benutzer")
from phoneapp import AppError
dns, _ = telrise.parse_voice_register_config(router.show("show running-config | section voice register"))
t = next(iter(dns))
check(an.device_number(t) == dns[t]["number"], "device_number")
for f in (an.device_number, an.prepare_device):
    try:
        f("999")
        check(False, "unbekanntes Ziel")
    except AppError as e:
        check(str(e) == "Unbekannte Rufnummer.", f"{f.__name__}: unbekanntes Ziel")
for js in ("acme", "sharedline"):
    check(c.get(f"/static/{js}.js").status_code == 200, f"/static/{js}.js wird ausgeliefert")
check(c.post("/api/phoneapp/mobiles", json={"name": "MOBtel", "dn": t, "art": "telefon"}).status_code == 400,
      "mit CME nur Apps")
print("alles ok")
