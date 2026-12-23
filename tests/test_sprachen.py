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

# ---- Mails, Telefone, Protokolle
import importlib.util
import os
import tempfile

T = Path(tempfile.mkdtemp())
os.environ["SPRACHDATEI"] = str(T / "sprache")
assert sprachen.mail("Testmail der Telefonanlage") == "Testmail der Telefonanlage"      # ohne Einstellung deutsch


class Db(dict):
    def put(self, k, v):
        self[k] = v


app, db = Flask("mails"), Db()
sprachen.einhaengen(app, db, T, demo=True)
c = app.test_client()
assert b"spracheKarte" in c.get("/static/sprache.js").data
assert c.get("/api/sprache").json["anlage"] == "de" and not (T / "sprache").exists()
assert c.put("/api/sprache", json={"anlage": "xx"}).status_code == 400
assert c.put("/api/sprache", json={"anlage": "en"}).json["gewaehlt"]
assert (T / "sprache").read_text() == "en\n"
assert sprachen.mail("Testmail der Telefonanlage") == "Test e-mail from the phone system"
assert sprachen.mail("Protokoll: Vertrieb am 23.12.2026 10:00") == "Minutes: Vertrieb on 23.12.2026 10:00"
assert sprachen.mail("Unbekannter Text\nüber zwei Zeilen") == "Unbekannter Text\nüber zwei Zeilen"
with app.test_request_context("/ipphone/x"):
    assert sprachen.am_telefon("{0} neu, {1} alt", 2, 3) == "2 new, 3 old"
app.config["TELEFON_SPRACHE"] = lambda ip: "de"          # das Telefon selbst steht auf Deutsch
with app.test_request_context("/ipphone/x"):
    assert sprachen.am_telefon("{0} neu, {1} alt", 2, 3) == "2 neu, 3 alt"

z = "telrise-kamailio  |  5(27) INFO: {2 1 INVITE a@b} <script>: "
assert sprachen.protokoll("en", z + "Leitung 4 bei 192.0.2.1 angemeldet für 600 s, gilt in Kamailio 3600 s") == \
    z + "Line 4 registered at 192.0.2.1 for 600 s, valid in Kamailio for 3600 s"
assert sprachen.protokoll("en", "web  | Chat: 21 -> 22 (5 Zeichen)\nTraceback") == "web  | Chat: 21 -> 22 (5 characters)\nTraceback"
assert sprachen.protokoll("en", "kamailio  | kamailio: App-Passwörter aktualisiert") == "kamailio  | kamailio: app passwords updated"
assert sprachen.protokoll("de", "Chat: 21 -> 22 (5 Zeichen)") == "Chat: 21 -> 22 (5 Zeichen)"


def platz(s):
    import re
    return sorted(re.findall(r"\{\d+\}", s))


for d in (WURZEL / "static/protokolle", WURZEL / "asterisk/sprachen", WURZEL / "recorder/sprachen"):
    for p in d.glob("*.json"):
        falsch = [k for k, v in json.loads(p.read_text(encoding="utf-8")).items() if platz(k) != platz(v)]
        assert not falsch, (p, falsch)


def laden(name, pfad):
    spec = importlib.util.spec_from_file_location(name, WURZEL / pfad)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


vm = laden("vm_mail", "asterisk/vm-mail.py")
vorlage = (WURZEL / "asterisk/etc-anlage/voicemail.conf").read_text(encoding="utf-8")
body = next(z for z in vorlage.splitlines() if z.startswith("emailbody=")).removeprefix("emailbody=").replace("\\n", "\n")
for a, b in (("${VM_NAME}", "Anna"), ("${VM_CALLERID}", "Bernd <21>"), ("${VM_DATE}", "23.12.2026 um 10:00"), ("${VM_DUR}", "0:12")):
    body = body.replace(a, b)
body = vm.video_hinweis(body.replace("${VM_MAILBOX}", "21").replace("${VM_MSGNUM}", "1"))
en = vm.uebersetzen(body)
assert "Hello Anna," in en and "Bernd <21> left a voicemail on 23.12.2026 at 10:00 (duration 0:12)." in en, en
assert "Transcript:" in en and "The recording is attached." in en
assert vm.uebersetzen("Neue Sprachnachricht von Bernd <21>") == "New voicemail from Bernd <21>"
(T / "sprache").write_text("de\n")
assert vm.uebersetzen(body) == body
fax = laden("fax_mail", "asterisk/fax-mail.py")
assert fax.L("Seiten: {0}", 2) == "Seiten: 2"
print("MAILS, TELEFONE, PROTOKOLLE OK")
