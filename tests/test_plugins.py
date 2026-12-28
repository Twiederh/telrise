"""Plugins und Sprachpakete (plugins.py), das mitgelieferte Plugin Türöffner und die Vorlage. Start: tests/run.sh test_plugins"""
import io, json, os, re, shutil, subprocess, sys, tempfile, time, zipfile
from pathlib import Path
d = tempfile.mkdtemp()
os.environ.update(ANLAGE="asterisk", TELRISE_ANMELDUNG="offen", TELRISE_DEMO="", VM_CONFIG_DIR=d + "/cfg", PHONEAPP_DATA_DIR=d + "/push",
                  VM_SPOOL_DIR=d + "/spool", VM_HOST_IP="192.168.10.110", SIP_DOMAIN="anlage.test", VM_AMI_SECRET="probe", SIP_GW_NAME="",
                  TELRISE_PHONE_PORT="0", CISCO_DIR=d + "/cisco", MENUE_SPRACHE_ERSATZ="1", SPRACHE_HOST="127.0.0.1", SPRACHE_PORT="9")
for k in ("CME_HOST", "AGENT_URL"):
    os.environ.pop(k, None)
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import plugins
import sprachen
import telrise


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


def zip_aus(dateien: dict) -> bytes:
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for n, t in dateien.items():
            z.writestr(n, t)
    return b.getvalue()


def ordner_zip(o: Path) -> bytes:
    return zip_aus({f"{o.name}/{p.relative_to(o).as_posix()}": p.read_bytes() for p in o.rglob("*") if p.is_file() and "__pycache__" not in p.parts})


def paket(kennung="probe", code="def start(p):\n    pass\n", **mehr) -> bytes:
    return zip_aus({"plugin.json": json.dumps({"id": kennung, "art": "plugin", "api": 1, "name": "Probe", "version": "1", **mehr}), "__init__.py": code})


app = telrise.create_app(None)
c, an, v = app.test_client(), app.config["ANLAGE"], app.config["PLUGINS"]
CFG = Path(d) / "cfg"


def hoch(roh, **kw):
    return c.post("/api/plugins/datei", data={"datei": (io.BytesIO(roh), "x.zip")}, headers={"X-Telrise-Request": "1"}, **kw)


def schalten(k, ein, **kw):
    return c.put(f"/api/plugins/{k}", json={"an": ein, **kw})


def stand(k):
    return next((p for p in c.get("/api/plugins").json["plugins"] if p["id"] == k), None)


def waehlplan():
    return "".join(p.read_text() for p in CFG.glob("extensions*.conf"))


# ---------- Türöffner, mitgeliefert ----------
for nr, name in (("21", "Anna"), ("22", "Tür")):
    r = c.put(f"/api/anlage/anschluss/{nr}", json={"neu": True, "name": name, "standort": an.daten().standorte[0]["id"]})
    assert r.status_code == 200, r.text
check(stand("tuer")["an"] is False and c.get("/api/plugin/tuer/").status_code == 404, "Türöffner ohne Einstellungen: aus")
check("tab-plugin-tuer" not in c.get("/?anlage=1").text, "kein Tab, solange er aus ist")
tuer = {"tueren": [{"nummer": "22", "name": "Haustür", "entitaet": "lock.haustuer", "code": True, "bild_url": "http://192.0.2.1/x.jpg", "bild_kennwort_neu": "geheim"}]}
r = schalten("tuer", True)
check(r.json["ok"] and stand("tuer")["laeuft"], "einschalten ohne Neustart, mitgeliefert ohne Rückfrage")
html = c.get("/?anlage=1").text
check('id="plugin-tuer-card"' in html and "/static/plugin/tuer/tuer.js" in html and "PLUGIN-" not in html, "Tab und Skript stehen in der Seite")
check(c.get("/static/plugin/tuer/tuer.js").status_code == 200 and c.get("/static/plugin/tuer/../__init__.py").status_code == 404, "Dateien nur aus static/")
r = c.put("/api/plugin/tuer/", json=tuer)
check(r.json["ok"] and r.json["tueren"][0]["bild_kennwort"] is True and "geheim" not in json.dumps(an.db.get("tuer", {})), "Tür gespeichert, Kennwort verschlüsselt")
check("DYNAMIC_FEATURES=tuer" in waehlplan(), "*5 steht im Wählplan")
r = c.put("/api/plugin/tuer/", json={"tueren": [{"nummer": "99", "name": "x"}]})
check(r.status_code == 400 and "Türklingel" in r.json["error"], "Fehler des Plugins als 400 mit Text")
o = next(f.__self__ for f in v.laeuft["tuer"]._ereignis)
gerufen = []
o.neu = lambda t, uid, kanal: gerufen.append((t["name"], uid))
for uid, nr in (("u1", "21"), ("u2", "22")):
    v.ereignis({"Event": "UserEvent", "UserEvent": "AnlageNr", "Uniqueid": uid, "Nummer": nr})
    v.ereignis({"Event": "BridgeEnter", "Uniqueid": uid, "BridgeUniqueid": "b", "Channel": f"PJSIP/kamailio-{uid}"})
time.sleep(0.2)
check(gerufen == [("Haustür", "u1")] and [(t["nummer"], n) for t, n, _ in o.laufend()] == [("22", "21")], "Gespräch mit der Türklingel erkannt")
app.config["TELEFON_NUMMERN"] = lambda ip: ["21"]
TEL = {"cme.phone": "1"}
check(c.get("/ipphone/tuer/oeffnen").status_code == 404, "Telefonseite nur über den Telefon-Port")
r = c.get("/ipphone/tuer/oeffnen", environ_overrides=TEL)
check("Home Assistant ist nicht eingerichtet" in r.text and "Haustür" in r.text, "Taste am Telefon: alte Adresse geht weiter, Fehler steht am Display")
with app.test_request_context("/"):
    check("ipphone/tuer/" in str(v.menue("192.168.10.9")), "Eintrag unter Dienste")
ami, an.ami = an.ami, None                   # Umnummerieren fragt sonst Asterisk nach laufenden Abfragen
r = c.put("/api/anlage/anschluss/22", json={"nummer": "25", "name": "Tür", "standort": an.daten().standorte[0]["id"]})
an.ami = ami
check(r.json["ok"] and an.db.get("tuer", {})["tueren"][0]["nummer"] == "25", "Anschluss umnummeriert, Einstellungen des Plugins ziehen mit")
schalten("tuer", False)
check("DYNAMIC_FEATURES=tuer" not in waehlplan() and an.db.get("tuer", {})["tueren"], "aus: Wählplan ohne *5, Einstellungen bleiben")
check("ausgeschaltet" in c.get("/ipphone/tuer/oeffnen", environ_overrides=TEL).text, "Taste am Telefon erklärt, dass es aus ist")
an.db.put("plugins", {})
v.abgleichen()
check(stand("tuer")["laeuft"], "Update: vorhandene Tür läuft ohne Zutun weiter")

# ---------- Hochladen: was nicht geht ----------
for name, roh in {"kein ZIP": b"abc", "Pfadflucht": zip_aus({"a/../../x": "1"}), "absolut": zip_aus({"/etc/x": "1"}), "ohne plugin.json": zip_aus({"x.py": ""}),
                  "id": paket("../x"), "eigene id": paket("tuer"), "id des Telefondienstes": paket("menu") if "menu" in v.gesperrt else paket("tuer"),
                  "Schnittstelle": paket(api=2), "Skript fehlt": paket(skripte=["x.js"]), "Dokument": paket(nummern=[3])}.items():
    r = hoch(roh)
    check(r.status_code == 400 and r.json["error"], f"abgelehnt: {name}")
check(not [p for p in (CFG / "plugins").iterdir()], "nichts bleibt liegen")
link = io.BytesIO()
with zipfile.ZipFile(link, "w") as z:
    i = zipfile.ZipInfo("static/x")
    i.external_attr = 0o120777 << 16
    z.writestr(i, "/etc/passwd")
check(hoch(link.getvalue()).status_code == 400, "abgelehnt: Link")
r = hoch(paket(), environ_overrides={"REMOTE_ADDR": "203.0.113.5"})
check(r.status_code in (400, 403) and stand("probe") is None, "abgelehnt: von außen")
import mcp_web
check(mcp_web.GESPERRT.fullmatch("/api/plugins/datei") and mcp_web.GESPERRT.fullmatch("/api/plugins/x"), "nicht über MCP")

# ---------- fremdes Programm ----------
EINS = ("def start(p):\n    @p.route('/<wer>')\n    def f(wer):\n        return {'ok': True, 'wer': wer, 'fassung': 1}\n"
        "    @p.route('/kaputt/x')\n    def g():\n        return 1 / 0\n"
        "    p.ereignis(lambda e: 1 / 0)\n    p.ende(lambda: p.schreiben({'ende': True}))\n")
check(hoch(paket(code=EINS)).json["ok"] and not stand("probe")["an"], "hochgeladen, aber aus")
r = schalten("probe", True)
check(r.status_code == 409 and r.json["bestaetigen"] and not stand("probe")["an"], "Einschalten fragt erst")
check(schalten("probe", True, bestaetigt=True).json["ok"] and c.get("/api/plugin/probe/anna").json["wer"] == "anna", "bestätigt: läuft sofort")
check(c.get("/api/plugin/probe/kaputt/x").status_code == 500 and c.get("/api/plugin/probe/a/b/c").status_code == 404 and c.put("/api/plugin/probe/anna", json={}).status_code == 405,
      "Fehler im Plugin 500, unbekannt 404, falsche Methode 405")
v.ereignis({"Event": "X"})
check(True, "Fehler im Ereignis hält die anderen nicht auf")
hoch(paket(code=EINS.replace("'fassung': 1", "'fassung': 2")))
s = stand("probe")
check(not s["an"] and "andere Fassung" in s["fehler"] and c.get("/api/plugin/probe/anna").status_code == 404 and an.db.get("plugin-probe", {}) == {"ende": True},
      "neue Fassung läuft nicht ungefragt, die alte ist beendet")
schalten("probe", True, bestaetigt=True)
check(c.get("/api/plugin/probe/anna").json["fassung"] == 2, "neue Fassung geladen, kein alter Rest")
c.delete("/api/plugins/datei/probe", json={})
check(stand("probe") is None and an.db.get("plugin-probe", {}) and c.delete("/api/plugins/datei/tuer", json={}).status_code == 404, "entfernt, Einstellungen bleiben, Mitgeliefertes nicht löschbar")
hoch(paket("platzt", "raise SystemExit(3)\n"))
r = schalten("platzt", True, bestaetigt=True)
check(r.json["ok"] and "SystemExit" in r.json["fehler"] and stand("tuer")["laeuft"], "Plugin, das beim Start scheitert: Meldung, der Rest läuft")
(CFG / "plugins" / plugins.MARKE).write_text("platzt")
neu = plugins.Plugins(app, an, CFG)
neu.suchen()
neu.abgleichen(start=True)
check("stehen geblieben" in neu.fehler["platzt"] and not (CFG / "plugins" / plugins.MARKE).exists(), "hat es telrise mitgerissen, bleibt es beim nächsten Start aus")
an.db.put("plugins", {"an": {"tuer": True, "woanders": "abc"}})
v.abgleichen()
check("hier hochladen" in stand("woanders")["fehler"], "Zweitserver: fehlendes Paket wird genannt")

# ---------- Vorlage und Werkzeug ----------
W = [sys.executable, str(ROOT / "tools/plugins/paket.py")]
T = Path(tempfile.mkdtemp())
for b in (["neu", "mein-plugin", "Mein Plugin", str(T)], ["packen", str(T / "mein-plugin")]):
    x = subprocess.run([*W, *b], capture_output=True, text=True)
    assert x.returncode == 0, x.stderr
check(hoch((T / "mein-plugin-1.0.zip").read_bytes()).json["id"] == "mein-plugin" and not schalten("mein-plugin", True, bestaetigt=True).json["fehler"], "Vorlage: anlegen, packen, hochladen, einschalten")
u = "/api/plugin/mein-plugin/"
check(c.put(u, json={"anschluesse": ["99"]}).status_code == 400 and c.put(u, json={"anschluesse": ["21"]}).json["gewaehlt"] == ["21"], "Vorlage: Einstellungen")
v.ereignis({"Event": "UserEvent", "UserEvent": "AnlageNr", "Uniqueid": "z", "Nummer": "21"})
check(c.get(u).json["zaehler"] == {"21": 1} and "21: 1" in c.get("/ipphone/mein-plugin/stand", environ_overrides=TEL).text, "Vorlage: Ereignis, Telefonseite")
check('"Calls"' in c.get("/login/sprachen/en.json").text and sprachen.text("en", "Anrufe") == "Calls", "Übersetzungen des Plugins gelten, solange es läuft")
check("vorlage" not in "".join(p.read_text() for p in (T / "mein-plugin").rglob("*") if p.suffix in (".js", ".json")), "Vorlage: kein alter Name übrig")

# ---------- Sprachpaket ----------
x = subprocess.run([*W, "sprache", "fr", "Français", "fr-FR", str(T)], capture_output=True, text=True)
assert x.returncode == 0, x.stderr
fr = T / "sprache-fr"
for datei, texte in {"oberflaeche": {"Speichern": "Enregistrer", "{0} neu, {1} alt": "{0} nouveaux, {1} anciens"}, "asterisk": {"Seiten: {0}": "Pages : {0}"},
                     "protokolle": {"Chat: {0} -> {1} ({2} Zeichen)": "Chat : {0} -> {1} ({2} caractères)"}}.items():
    b = json.loads((fr / f"{datei}.json").read_text())
    assert all(k in b for k in texte), (datei, [k for k in texte if k not in b])
    (fr / f"{datei}.json").write_text(json.dumps(b | texte))
check("fr" not in sprachen.verfuegbar()[0] and c.get("/login/sprachen/fr.json").status_code == 404, "ohne Paket kein Französisch")
r = hoch(ordner_zip(fr))
check(r.json["ok"] and schalten("sprache-fr", True).json["ok"] and stand("sprache-fr")["texte"] == 2, "Sprachpaket: hochladen, einschalten ohne Rückfrage")
j = c.get("/login/sprachen/fr.json").json
check(sprachen.verfuegbar()[0]["fr"] == "Français" and j["Speichern"] == "Enregistrer" and j["@locale"] == "fr-FR" and "" not in j.values(), "Browser bekommt das Wörterbuch, leere Texte fehlen")
check('"fr": "Français"' in c.get("/login/i18n.js").text, "Sprache steht in der Auswahl")
check(c.put("/api/sprache", json={"anlage": "fr"}).json["anlage"] == "fr" and sprachen.mail("Speichern") == "Enregistrer", "Mails auf Französisch")
check(sprachen.protokoll("fr", "web  | Chat: 21 -> 22 (5 Zeichen)") == "web  | Chat : 21 -> 22 (5 caractères)", "Protokolle auf Französisch")
import importlib.util
os.environ["SPRACHDATEI"] = str(CFG / "sprache")
spec = importlib.util.spec_from_file_location("fax_mail", ROOT / "asterisk/fax-mail.py")
fax = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fax)
check(fax.L("Seiten: {0}", 2) == "Pages : 2", "Mails von Asterisk lesen das Paket aus dem gemeinsamen Ordner")
for name, (datei, b) in {"Platzhalter": ("oberflaeche", {"{0} neu": "nouveaux"}), "fremde Auszeichnung": ("oberflaeche", {"Neu": "<script>x</script>"}),
                         "kein Text": ("asterisk", {"Neu": 3})}.items():
    o2 = T / "x" / "sprache-fr"
    shutil.copytree(fr, o2)
    (o2 / f"{datei}.json").write_text(json.dumps(b))
    check(hoch(ordner_zip(o2)).status_code == 400, f"Sprachpaket abgelehnt: {name}")
    shutil.rmtree(o2)
check(hoch(zip_aus({"plugin.json": json.dumps({"id": "x-en", "art": "sprache", "api": 1, "kuerzel": "en", "name": "x", "version": "1"}), "oberflaeche.json": "{}"})).status_code == 400, "Englisch gehört zu Telrise")
STIMMEN = lambda: [s["id"] for s in c.get("/api/voicemail-ansagen").json["stimmen"]]  # noqa: E731
check("paket-fr" not in STIMMEN(), "Paket ohne Ansagen: keine Stimme")
def mit_ansagen(ansagen=None, dateien=("vm-gruss.g722", "digits/1.g722"), art=None):  # noqa: E302
    m = json.loads((fr / "plugin.json").read_text()) | {"ansagen": ansagen or {"stimme": "June", "gruss": "Bonjour, ici {0}."}} | (art or {})
    return zip_aus({"plugin.json": json.dumps(m), "oberflaeche.json": "{}", **{f"ansagen/{d}": "\0" * 800 for d in dateien}})
for name, roh in {"ohne Begrüßung": mit_ansagen(dateien=("vm-no.g722",)), "Format": mit_ansagen(dateien=("vm-gruss.g722", "x.mp3")), "ohne Dateien": mit_ansagen(dateien=()),
                  "ohne Namen": mit_ansagen({"stimme": "June", "gruss": "Bonjour."}), "Gemini": mit_ansagen({"stimme": "June", "gruss": "{0}", "gemini": "x"})}.items():
    check(hoch(roh).status_code == 400, f"Ansagen abgelehnt: {name}")
check(hoch(mit_ansagen()).json["ok"] and "paket-fr" in STIMMEN() and stand("sprache-fr")["ansagen"], "Paket mit Ansagen: neue Stimme")
weg = CFG / "sprachen/ansagen/fr"
check((weg / "digits/1.g722").exists() and not weg.readlink().is_absolute(), "Asterisk findet die Dateien über einen relativen Verweis")
c.put("/api/voicemail-ansagen", json={"stimme": "paket-fr", "texte": {}})
check("CHANNEL(language)=fr)" in waehlplan(), "gewählt: Kanalsprache fr im Wählplan")
import vm_ansagen  # noqa: E402
check(vm_ansagen.standardtext("Anna", False, "fr") == "Bonjour, ici Anna." and vm_ansagen.sprache("paket-fr") == "fr", "Standardtext aus dem Paket")
r = c.get("/api/voicemail-ansagen/probe/paket-fr")
check(r.status_code == 200 and r.data[:4] == b"RIFF", "Hörprobe als WAV")
check(hoch(zip_aus({"plugin.json": (fr / "plugin.json").read_text(), "oberflaeche.json": "{}"})).json["ok"]
      and "CHANNEL(language)=fr)" not in waehlplan() and not weg.is_symlink(), "neue Fassung ohne Ansagen: Voicemail wieder wie vorher")
hoch(mit_ansagen())
check("CHANNEL(language)=fr)" in waehlplan(), "und wieder da")
schalten("sprache-fr", False)
check("CHANNEL(language)=fr)" not in waehlplan() and "paket-fr" not in STIMMEN() and not weg.is_symlink(), "ausgeschaltet: Stimme weg, Wählplan ohne fr")
check(sprachen.anlage() == "de" and "fr" not in sprachen.verfuegbar()[0] and not list((CFG / "sprachen/asterisk").glob("*")), "ausgeschaltet: zurück zu Deutsch, nichts bleibt liegen")
print("ALLE PLUGIN-TESTS OK")
