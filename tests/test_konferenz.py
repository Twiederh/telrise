"""Gemeinsamer Kern der Konferenzräume (konferenz.py) und der unveränderte Wählplan mit CME"""
import difflib, json, os, re, sys
from pathlib import Path
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import features
import konferenz
from konferenz import KonferenzFehler, einstellungen, teilnehmer

DATEN = Path(__file__).parent / "daten"


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


def fehler(f, text):
    try:
        f()
    except KonferenzFehler as e:
        return text in str(e)
    return False


# --- Ausgabe mit CME gleich der aufgenommenen
d = json.loads((DATEN / "konferenz-cme-vorher.json").read_text())
soll = (DATEN / "konferenz-cme-vorher.conf").read_text()
dateien = features.cme_dateien(d)
ist = dateien["extensions_conf.conf"] + "; ---\n" + dateien["confbridge_cme.conf"]
if ist != soll:
    print("".join(difflib.unified_diff(soll.splitlines(True), ist.splitlines(True), "vorher", "jetzt")))
check(ist == soll, "Wählplan und Profile mit CME unverändert")
check(issubclass(KonferenzFehler, ValueError), "KonferenzFehler ist ValueError")

# --- einstellungen
check(fehler(lambda: einstellungen({"pin": "12"}, set()), "PIN: 3–8 Ziffern."), "PIN zu kurz")
check(fehler(lambda: einstellungen({"mpin": "12345678x"}, set()), "Moderator-PIN: 3–8 Ziffern."), "Moderator-PIN ungültig")
check(fehler(lambda: einstellungen({"pin": "123", "mpin": "123"}, set()), "verschieden"), "PINs gleich")
check(fehler(lambda: einstellungen({"max": "51"}, set()), "Höchstens 2–50 Teilnehmer (oder leer lassen)."), "max 51")
check(fehler(lambda: einstellungen({"max": "1"}, set()), "Höchstens"), "max 1")
check(fehler(lambda: einstellungen({"max": "x"}, set()), "Höchstens"), "max Text")
check(fehler(lambda: einstellungen({"music": "x"}, set()), "Unbekannte Wartemusik."), "Musik unbekannt")
check(einstellungen({"music": "x"}, {"x"})["music"] == "x", "Musik bekannt")
e = einstellungen({"pin": "0123"}, set())
check(e["pin"] == "0123" and isinstance(e["pin"], str), "PIN mit führender Null bleibt Text")
check(einstellungen({}, set()) == {"pin": "", "mpin": "", "max": 0, "music": "", "announce": True}, "Vorgaben")
e = einstellungen({"max": "50", "announce": False, "mpin": "999"}, set())
check(e["max"] == 50 and e["announce"] is False and e["mpin"] == "999", "Höchstzahl, Ansage aus")

# --- Profile und Kontext
r = {"id": 7, "name": "X", "music": "m", "announce": True, "max": 3, "mpin": "1234"}
p = konferenz.profile(r, lambda m: f"klasse-{m}")
check("music_on_hold_class=klasse-m" in p and "max_members=3" in p and "end_marked=yes" in p, "profile mit Klasse")
k = konferenz.kontext({"id": 7, "name": "X", "number": "70", "pin": "", "mpin": ""})
check(k[:3] == ["", "; X", "[conf-7]"], "kontext beginnt mit Leerzeile, Name, Kontext")

# --- Aufnahme (nur ohne CME): ohne Angabe bleibt alles gleich
check(konferenz.profile(r, lambda m: m) == konferenz.profile(r, lambda m: m, aufnahme=None) and "record_" not in p, "ohne aufnahme kein record_")
pa = konferenz.profile({**r, "number": "70"}, lambda m: m, aufnahme=("/eingang", "/bin/fertig"))
check(pa.index("record_conference=yes") < pa.index("[telrise-7-user]") and "record_file=/eingang/konf-7.wav" in pa
      and "record_command=/bin/fertig 'konf-7' 'conf' '' '70' '' '${MIXMONITOR_FILENAME}'" in pa, "aufnahme: Einträge in der Brücke")
raum_k = {"id": 7, "name": "X", "number": "70", "pin": "", "mpin": ""}
check(konferenz.kontext(raum_k) == konferenz.kontext(raum_k, hinweis=None) and "Playback" not in "".join(konferenz.kontext(raum_k)),
      "ohne hinweis keine Ansage")
check(konferenz.kontext(raum_k, hinweis="/a/b")[5] == " same => n,Playback(/a/b)", "hinweis nach dem Antworten")

# --- teilnehmer
check(teilnehmer("telrise-3   2 …\ntelrise-10  1 …") == {"telrise-3": 2, "telrise-10": 1}, "teilnehmer")
check(teilnehmer("Conference Bridge Name Users Marked Locked\n") == {}, "teilnehmer ohne Räume")
# --- Menüs ohne CME gleich denen mit CME
def abschnitt(pfad, name):
    text = (Path(__file__).parent / ".." / pfad).read_text()
    m = re.search(r"^\[" + name + r"\]\n(.*?)(?=^\[|^#include|\Z)", text, re.M | re.S)
    return [z for z in m.group(1).splitlines() if z.strip() and not z.startswith(";")] if m else None


for name in ("telrise-user-menu", "telrise-admin-menu"):
    a = abschnitt("asterisk/etc/confbridge.conf", name)
    # nur ohne CME: Taste 8 = KI-Protokoll
    check(a and a == [z for z in abschnitt("asterisk/etc-anlage/confbridge.conf", name) if not z.startswith("8=")], f"{name} mit und ohne CME gleich")
check("#include telrise/confbridge_anlage.conf" in (DATEN.parent.parent / "asterisk/etc-anlage/confbridge.conf").read_text(),
      "Anlage-confbridge.conf bindet confbridge_anlage.conf ein")
for modul in ("bridge_softmix.so", "app_confbridge.so", "app_read.so"):
    check(f"load => {modul}" in (DATEN.parent.parent / "asterisk/etc-anlage/modules.conf").read_text(), f"{modul} wird geladen")
print("alle ok")
