"""Besetztanzeige, Kalender auswerten (kalender.py), ohne Netz.
Start: tests/run.sh test_kalender"""
import os, sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ["TZ"] = "Europe/Berlin"
import kalender as K

DIR = Path(__file__).parent / "daten" / "kalender"
BER = ZoneInfo("Europe/Berlin")


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


def ep(j, m, t, h=0, mi=0):
    return datetime(j, m, t, h, mi, tzinfo=BER).timestamp()


def lade(n):
    return (DIR / n).read_bytes()


def fenster(ics, schlag=(), eigene=frozenset(), von=ep(2026, 3, 1), bis=ep(2026, 4, 1)):
    return K.intervalle(lade(ics), list(schlag), set(eigene), von, bis)


# wöchentlich mit EXDATE und geändertem Einzeltermin
r = fenster("woechentlich.ics", bis=ep(2026, 3, 24))
check((ep(2026, 3, 2, 10), ep(2026, 3, 2, 11)) in r, "wöchentlich: 2.3. 10-11")
check(not any(a == ep(2026, 3, 9, 10) for a, b in r), "wöchentlich: EXDATE 9.3. fehlt")
check((ep(2026, 3, 16, 14), ep(2026, 3, 16, 15, 30)) in r, "wöchentlich: geänderter 16.3. 14:00-15:30")
check(not any(a == ep(2026, 3, 16, 10) for a, b in r), "wöchentlich: Original 16.3. 10:00 ersetzt")
check((ep(2026, 3, 23, 10), ep(2026, 3, 23, 11)) in r, "wöchentlich: 23.3. 10-11")
check(len(r) == 3, "wöchentlich: drei Intervalle")

# Zeitzonen
r = fenster("zonen.ics")
check((ep(2026, 3, 3, 15), ep(2026, 3, 3, 16)) in r, "New York 09:00 = 15:00 Berlin")
check((ep(2026, 3, 11, 9), ep(2026, 3, 11, 10)) in r, "UTC 08:00Z = 09:00 Berlin")
check((ep(2026, 3, 12, 12), ep(2026, 3, 12, 13)) in r, "floating 12:00 = Berlin")

# Sommerzeit
r = fenster("sommerzeit.ics")
check(len(r) == 5, "Sommerzeit: fünf Tage")
check(all((a, b) == (ep(2026, 3, 27 + i, 8), ep(2026, 3, 27 + i, 9)) for i, (a, b) in enumerate(r)),
      "Sommerzeit: immer 08:00 Ortszeit, auch am 29.3.")

# Mitternacht
r = fenster("mitternacht.ics")
check(K.termin_bis(r, ep(2026, 3, 10, 23, 30)) == ep(2026, 3, 11, 1), "Mitternacht: bis 01:00 Folgetag")
check(K.termin_bis(r, ep(2026, 3, 11, 1, 30)) is None, "Mitternacht: danach None")

# Dauer / nur Beginn
r = fenster("dauer.ics")
check(r == [(ep(2026, 3, 10, 9), ep(2026, 3, 10, 9, 45))], "DURATION 45 min, Termin ohne Ende nicht enthalten")

# Ausnahmen
check(fenster("ausnahmen.ics", eigene={"anna@example.org"}) == [], "ganztägig, transparent, abgesagt, abgelehnt zählen nicht")
r = fenster("ausnahmen.ics")
check(r == [(ep(2026, 3, 10, 13), ep(2026, 3, 10, 14))], "ohne eigene zählt nur die Einladung")
check(fenster("ausnahmen.ics", eigene={"ANNA@example.org".lower()}) == [], "eigene klein geschrieben")

# Ganztägig: „Beschäftigt“ (auch ohne Angabe) zählt, „Frei“ nur mit Schlagwort
tag = [(ep(2026, 3, 10, 0), ep(2026, 3, 11, 0))]
roh = lambda t, sw=(): K.intervalle(("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//test//DE\r\nBEGIN:VEVENT\r\nUID:g@test\r\n"  # noqa: E731
    "DTSTART;VALUE=DATE:20260310\r\nDTEND;VALUE=DATE:20260311\r\n" + t + "SUMMARY:Urlaub\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n").encode(),
    list(sw), set(), ep(2026, 3, 9, 0), ep(2026, 3, 12, 0))
check(roh("TRANSP:OPAQUE\r\n") == tag and roh("") == tag, "ganztägig beschäftigt zählt")
check(roh("TRANSP:TRANSPARENT\r\n") == [], "ganztägig frei zählt nicht")
check(roh("TRANSP:TRANSPARENT\r\n", ["urlaub"]) == tag, "ganztägig frei mit Schlagwort zählt")
check(roh("TRANSP:OPAQUE\r\n", ["kunde"]) == [], "ganztägig beschäftigt ohne passendes Schlagwort zählt nicht")

# Schlagworte
r = fenster("schlagworte.ics", ["kunde"])
check(r == [(ep(2026, 3, 10, 9), ep(2026, 3, 10, 10))], "Schlagwort kunde")
check(fenster("schlagworte.ics", ["KUNDE"]) == r, "Groß-/Kleinschreibung egal")
check(len(fenster("schlagworte.ics", [])) == 3, "leer: alle drei")
check(fenster("schlagworte.ics", ["zzz"]) == [], "kein Treffer")

# Überlappung
r = fenster("ueberlapp.ics")
check(r == [(ep(2026, 3, 10, 10), ep(2026, 3, 10, 12))], "zusammengefasst")
check(K.termin_bis(r, ep(2026, 3, 10, 10, 15)) == ep(2026, 3, 10, 12), "termin_bis 10:15 = 12:00")
check(K.termin_bis(r, ep(2026, 3, 10, 12)) is None, "Ende exklusiv")
check(K.termin_bis([], 5.0) is None, "leer: None")

# kaputt
try:
    fenster("kaputt.ics")
    check(False, "kaputt wirft")
except K.KalenderFehler as e:
    check(bool(str(e)), "kaputt: KalenderFehler mit Text")
try:
    K.intervalle(b"", [], set(), 0, 1)
    check(False, "leer wirft")
except K.KalenderFehler:
    check(True, "leere Datei: KalenderFehler")
print("alle ok")
