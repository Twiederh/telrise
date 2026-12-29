"""Felder von GET /client/v1/info: Die Apps (auch ältere) lesen sie beim Start. Ein Feld darf dazukommen, aber keins
still verschwinden oder die Art wechseln; wer hier etwas ändert, ändert die Apps mit."""
import hashlib, os, sys, tempfile
d = tempfile.mkdtemp()
os.environ.update(VM_CONFIG_DIR=d + "/cfg", PHONEAPP_DATA_DIR=d + "/push", VM_REC_DIR=d + "/rec", TELRISE_DEMO="true", ANLAGE="asterisk",
                  TELRISE_GERAETEPRUEFUNG="streng")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import shutil
from pathlib import Path
shutil.rmtree(tempfile.gettempdir() + "/telrise-demo-anlage", ignore_errors=True)
import telrise
from db import open_db

app = telrise.create_app(telrise.DemoRouter())
c = app.test_client()


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


db = open_db(Path(tempfile.gettempdir() + "/telrise-demo-anlage"))
tok = c.post("/api/phoneapp/geheimnisse", json={}).get_json()["token"]
G = "a" * 43
db.put("telrise-phoneapp-mobile", {"MOBEins": {"number": "21", "password": "pw-eins-0000",
                                               "geheim": hashlib.sha256(G.encode()).hexdigest()}})
r = c.get("/client/v1/info?ext=21&device=MOBEins", headers={"Authorization": f"Bearer {tok}", "X-Telrise-Geheim": G})
check(r.status_code == 200, "Abruf")
j = r.get_json()
FEST = {"ok": bool, "ext": str, "device_name": str, "cme_host": str, "cme_ip": str, "auth": dict, "mobile_auth": dict,
        "chat": bool}
for feld, art in FEST.items():
    check(isinstance(j.get(feld), art), f"Feld {feld} ist da ({art.__name__})")
check(j["device_name"] == "MOBEins" and j["auth"] == {} and j["cme_ip"] == "", "Namen von früher: Gerät, leere Zugangsdaten der CME")
check(set(j["mobile_auth"]) == {"username", "password"} and j["mobile_auth"]["password"] == "pw-eins-0000", "Zugang des Geräts")
DATEI = os.path.join(os.path.dirname(__file__), "daten", "client-info-felder.txt")
if os.environ.get("FELDER_SCHREIBEN") == "1":
    open(DATEI, "w").write("\n".join(sorted(j)) + "\n")
ERWARTET = set(open(DATEI).read().split())
check(ERWARTET <= set(j), f"kein Feld fehlt: {sorted(ERWARTET - set(j))}")
check(set(j) <= ERWARTET, f"neues Feld in tests/daten/client-info-felder.txt eintragen: {sorted(set(j) - ERWARTET)}")
# Zwei Server: Der Abgleich im Hintergrund (app_stand) läuft ohne Anfrage und sieht dieselben Angaben wie eine App mit TLS
from types import SimpleNamespace
S = [{"host": f"192.168.10.{n}", "gw": f"telefon{n}.example.com", "port": 5062, "domain": "x", "public_url": "", "web": "w"} for n in (1, 2)]
app.config["REDUNDANZ"] = SimpleNamespace(server=lambda: S, passiv=False)
stand = app.config["PHONEAPP_MOBILE"]["stand"]
a = stand()
check(set(a) == {"MOBEins"}, "Stand der Apps ohne Anfrage")
with app.test_request_context("/api/phoneapp"):
    check(stand() == a, "gleicher Stand innerhalb einer Anfrage")
S[1]["gw"] = "telefon3.example.com"
check(stand() != a, "anderer Name des Zweitservers ändert ihn")
print("ok")
