"""Sprachen der Weboberfläche: Wörterbücher lesbar, Platzhalter und Auszeichnungen passen, Auslieferung ohne Anmeldung"""
import json
import sys
from pathlib import Path

WURZEL = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(WURZEL), str(WURZEL / "tools" / "sprachen")]
from flask import Flask

import auslesen
import sprachen

namen, _ = sprachen.verfuegbar()
assert list(namen)[0] == "de" and namen["en"] == "English", namen
for p in sprachen.ORDNER.glob("*.json"):
    buch = json.loads(p.read_text(encoding="utf-8"))
    schlecht = [(k, f) for k, v in buch.items() if not k.startswith("@") and (f := auslesen.fehler(k, v))]
    assert not schlecht, (p.name, schlecht[:5])
    # Meldungen des Servers (ohne Node prüfbar)
    aus = set(json.loads(auslesen.AUSNAHMEN.read_text(encoding="utf-8")))
    fehlt = [k for k in auslesen.py_texte() if k not in buch and k not in aus]
    print(f"{p.stem}: {len(buch)} Texte, {len(fehlt)} Meldungen des Servers fehlen")

app = Flask(__name__)
sprachen.register(app)
c = app.test_client()
assert '"en": "English"' in c.get("/login/i18n.js").text
assert c.get("/login/sprachen/en.json").status_code == 200
for boese in ("../auth.json", "EN.json", "..%2fanlage.html", "en.json.bak"):
    assert c.get(f"/login/sprachen/{boese}").status_code == 404, boese
print("ALLE SPRACHEN-TESTS OK")
