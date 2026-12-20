"""Zwei Rand-Proxys: Umschalten (rand_paar) und die Tabelle für Kamailio (passwd2htable)"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import rand_paar  # noqa: E402

TMP = Path(tempfile.mkdtemp())
RANDS = [{"id": 2, "art": "rand", "proxy": 1}, {"id": 5, "art": "rand", "proxy": 1}, {"id": 1, "art": "normal", "proxy": 1}]
ja, nein = (lambda i: True), (lambda i: False)


def stand():
    v = rand_paar.verteilung(RANDS)
    return v["aktiv"], v["halter"], v["krank"]


# Ausfall: erst nach zwei Takten, dann sofort
datei = TMP / "rand-paar.json"
p = rand_paar.Paar(datei)
p.takt(0, {2: True, 5: True}, ja)
assert stand() == (2, {2}, set())
assert p.takt(10, {2: False, 5: True}, ja) == "" and stand()[0] == 2
assert "übernimmt" in p.takt(20, {2: False, 5: True}, ja)
assert stand() == (5, {5}, {2}) and rand_paar.verteilung(RANDS)["primaer"] == 2
assert json.loads(datei.read_text()) == {"aktiv": 5} and os.stat(datei).st_mode & 0o777 == 0o600
# Neustart von cme-web: der gemerkte bleibt aktiv, auch vor dem ersten Takt
rand_paar.stand_setzen(None, (), ())
p = rand_paar.Paar(datei)
assert stand()[:2] == (5, {5})
# Rückgabe: nach 300 s, erst beide angemeldet, dann nur der erste
p.takt(100, {2: True, 5: True}, nein)
p.takt(390, {2: True, 5: True}, nein)
assert stand()[:2] == (5, {5})
assert "wieder da" in p.takt(400, {2: True, 5: True}, nein) and stand()[:2] == (5, {2, 5})
assert p.takt(410, {2: True, 5: True}, nein) == "" and stand()[1] == {2, 5}
assert "zurück" in p.takt(420, {2: True, 5: True}, ja) and stand()[:2] == (2, {2})
# Unbekannt (Dienst wg liefert nichts): nichts ändern; beide weg: nichts umschalten
for t in range(430, 530, 10):
    p.takt(t, {2: None, 5: None}, ja)
assert stand() == (2, {2}, set())
for t in range(530, 560, 10):
    p.takt(t, {2: False, 5: False}, ja)
assert stand() == (2, {2}, {2, 5})
# Ein Rand: ohne Wirkung
p.takt(600, {2: True}, ja)
v = rand_paar.verteilung(RANDS[:1])
assert (v["paar"], v["aktiv"], v["halter"], v["krank"]) == (False, 2, {2}, set())


def tabelle(text):
    (TMP / "st").write_text(text)
    r = subprocess.run([sys.executable, "-I", str(ROOT / "kamailio/passwd2htable.py"), "--standorte", str(TMP / "st"),
                        str(TMP / "db")], capture_output=True, text=True)
    assert r.returncode == 0, r
    return {z.split(":")[0]: z.split(":")[3] for z in (TMP / "db/standort_wg").read_text().splitlines()[1:]}


kopf = "2 10.99.0.2\n5 10.99.0.5\nL7 2\n"
t = tabelle(kopf + "R 2 10.99.0.5 10.99.0.2 1\n")         # der zweite ist aktiv, der erste antwortet
assert (t["rid"], t["rand"], t["rand2"], t["ip=10.99.0.2"], t["ip=10.99.0.5"], t["2"], t["ln=7"]) == \
    ("2", "10.99.0.5", "10.99.0.2", "2", "2", "10.99.0.5", "2"), t
assert "rand2" not in tabelle(kopf + "R 2 10.99.0.5 10.99.0.2 0\n")      # toter zweiter: kein Versuch über ihn
assert "rand" not in tabelle(kopf + "R 2 10.99.0.9 10.99.0.2 1\n")       # fremde Adresse
print("ok")
