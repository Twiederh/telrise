"""Gerätebindung der Apps (streng): Der gemeinsame App-Schlüssel allein reicht nicht, jede Anfrage braucht das Geheimnis
ihres Geräts und darf nur dessen Nummer nennen."""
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
H = {"Authorization": f"Bearer {tok}"}
G1, G2, QR = "a" * 43, "b" * 43, "c" * 43
sha = lambda x: hashlib.sha256(x.encode()).hexdigest()
db.put("telrise-phoneapp-mobile", {
    "MOBEins": {"number": "21", "password": "pw-eins-0000", "geheim": sha(G1)},
    "MOBZwei": {"number": "22", "password": "pw-zwei-0000", "geheim": sha(G2)},
    "MOBNeu": {"number": "23", "password": "pw-neu-00000", "geheim_neu": sha(QR)},
    "MOBAlt": {"number": "24", "password": "pw-alt-00000"}})
h1 = {**H, "X-Telrise-Geheim": G1}

r = c.get("/client/v1/info?ext=21&device=MOBEins", headers=h1)
check(r.status_code == 200 and r.get_json()["mobile_auth"]["password"] == "pw-eins-0000", "eigenes Gerät bekommt sein Kennwort")
check(c.get("/client/v1/info?ext=21&device=MOBEins", headers=H).status_code == 400, "ohne Geheimnis kein Kennwort")
check(c.get("/client/v1/info?ext=22&device=MOBZwei", headers=h1).status_code == 403, "fremdes Gerät mit eigenem Geheimnis: 403")
check(c.get("/client/v1/info?ext=22", headers=H).status_code == 400, "ohne angelegtes Gerät keine Zugangsdaten")
for pfad in ("/client/v1/voicemail?ext=22", "/client/v1/recordings?ext=22", "/client/v1/events?ext=22&wait=0",
             "/client/v1/calls?ext=22"):
    check(c.get(pfad, headers=h1).status_code == 403, f"fremde Nummer: 403 ({pfad})")
    check(c.get(pfad, headers=H).status_code == 403, f"ohne Geheimnis: 403 ({pfad})")
check(c.get("/client/v1/calls?ext=21", headers=h1).status_code == 200, "eigene Nummer geht")
check(c.post("/client/v1/held", json={"device": "MOBZwei", "held": "1", "callId": "x"}, headers=h1).status_code == 403,
      "fremdes Gerät im Rumpf: 403")
check(c.post("/client/v1/held", data='{"device": "MOBZwei", "held": "1", "callId": "x"}', content_type="text/plain",
              headers=h1).status_code == 403, "fremdes Gerät im Rumpf ohne Content-Type: 403")
check(c.post("/client/v1/calls/20260101-000000-abcdef", data='{"ext": "22", "recording": false}', content_type="text/plain",
              headers=h1).status_code == 403, "fremde Nummer im Rumpf ohne Content-Type: 403")
# Binden: mit wartendem QR-Code gilt nur dessen Geheimnis; Gerät von früher bindet der erste Abruf mit Geheimnis
check(c.get("/client/v1/info?ext=23&device=MOBNeu", headers={**H, "X-Telrise-Geheim": "x" * 43}).status_code == 400,
      "fremdes Geheimnis bindet kein Gerät, das auf seinen QR-Code wartet")
check(c.get("/client/v1/info?ext=23&device=MOBNeu", headers={**H, "X-Telrise-Geheim": QR}).status_code == 200, "QR-Code bindet")
m = db.get("telrise-phoneapp-mobile", {})
check(m["MOBNeu"].get("geheim") == sha(QR) and "geheim_neu" not in m["MOBNeu"], "gebunden, QR-Geheimnis verbraucht")
check(c.get("/client/v1/info?ext=24&device=MOBAlt", headers={**H, "X-Telrise-Geheim": "y" * 43}).status_code == 200,
      "Gerät von früher: erster Abruf mit Geheimnis bindet")
check(c.get("/client/v1/info?ext=24&device=MOBAlt", headers={**H, "X-Telrise-Geheim": "z" * 43}).status_code == 400,
      "danach kein anderes Geheimnis mehr")

# nur protokollieren: wie früher
os.environ["TELRISE_GERAETEPRUEFUNG"] = "protokoll"
check(c.get("/client/v1/calls?ext=22", headers=H).status_code == 200, "protokoll: ohne Geheimnis geht es weiter")
os.environ["TELRISE_GERAETEPRUEFUNG"] = "streng"

# Fehler: 404 bleibt 404, keine Einzelheiten ohne Anmeldung
check(c.get("/client/v1/gibt-es-nicht?ext=21", headers=h1).status_code == 404, "unbekannter Pfad: 404 statt 500")
print("ok")
