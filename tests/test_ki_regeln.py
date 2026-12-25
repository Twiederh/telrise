"""KI-Assistent, Entscheidungslogik (ki_regeln.py): Liste, Nacht, verfügbar, Prüfung der Einstellung.
Start: tests/run.sh test_ki_regeln"""
import copy, os, sys
from datetime import datetime
from zoneinfo import ZoneInfo
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ["TZ"] = "Europe/Berlin"
import ki_regeln
from ki_regeln import Entscheidung, NICHT_VERFUEGBAR, entscheiden, ist_nacht, person, pruefen, verfuegbar

B = ZoneInfo("Europe/Berlin")
E = {"an": True, "modell": "openai", "modell_id": "", "stimme": "",
     "personen": [{"name": "Thomas", "anschluss": "21", "entitaet": "person.thomas", "ankuendigen": True},
                  {"name": "Petra", "anschluss": "22", "entitaet": "person.petra", "ankuendigen": False}],
     "liste": [{"nummer": "+491701234567", "name": "Mutti", "person": "Thomas", "ziel": "handy", "nachts": False}],
     "nacht": {"an": True, "werktag": ["22:00", "07:00"], "wochenende": ["23:00", "08:00"]},
     "anweisung": "", "begruessung": "", "rueckfall_person": "Thomas", "gleichzeitig": 2}


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


def t(s):
    return datetime.fromisoformat(s).replace(tzinfo=B)


def fehler(b, text):
    try:
        pruefen(b, {"21", "22"})
    except ValueError as e:
        check(text in str(e), f"abgelehnt mit „{text}“: {e}")
        return
    check(False, f"nicht abgelehnt: erwartet „{text}“")


def test_nacht():
    n = E["nacht"]
    check(ist_nacht(n, t("2026-12-17 22:00")), "Do 22:00 Nacht")
    check(not ist_nacht(n, t("2026-12-17 21:59")), "Do 21:59 Tag")
    check(ist_nacht(n, t("2026-12-18 23:30")), "Fr 23:30 Nacht (Werktag)")
    check(ist_nacht(n, t("2026-12-19 07:30")), "Sa 07:30 Nacht (Wochenende bis 08:00)")
    check(not ist_nacht(n, t("2026-12-19 08:00")), "Sa 08:00 Tag")
    check(not ist_nacht(n, t("2026-12-19 22:30")), "Sa 22:30 Tag (Wochenende ab 23:00)")
    check(not ist_nacht(n, t("2026-12-21 07:30")), "Mo 07:30 Tag (Werktag bis 07:00)")
    check(ist_nacht(n, t("2026-12-21 06:59")), "Mo 06:59 Nacht")
    check(ist_nacht(n, t("2026-03-29 02:30")), "Zeitumstellung So 02:30 Nacht")
    check(ist_nacht(n, datetime(2026, 12, 17, 22, 30, tzinfo=ZoneInfo("UTC"))), "UTC 22:30 = 23:30 Berlin Nacht")
    check(not ist_nacht({**n, "an": False}, t("2026-12-17 23:00")), "Nacht aus")


def test_nacht_ohne_mitternacht():
    n = {"an": True, "werktag": ["00:00", "07:00"], "wochenende": ["13:00", "15:00"]}
    check(ist_nacht(n, t("2026-12-17 03:00")), "Do 03:00 Nacht (00:00–07:00)")
    check(not ist_nacht(n, t("2026-12-17 12:00")), "Do 12:00 Tag, nicht den ganzen Tag Nacht")
    check(not ist_nacht(n, t("2026-12-17 07:00")), "Do 07:00 Tag")
    check(ist_nacht(n, t("2026-12-19 14:00")) and not ist_nacht(n, t("2026-12-19 15:00")), "Sa 13–15 Uhr")
    check(not ist_nacht(n, t("2026-12-19 12:59")), "Sa 12:59 Tag")


def test_liste():
    check(entscheiden(E, "01701234567", t("2026-12-17 12:00")) == Entscheidung("liste", "Thomas", "handy"),
          "Listennummer national tags: liste")
    check(entscheiden(E, "+491701234567", t("2026-12-17 23:00")) == Entscheidung("nacht", None, None),
          "Listennummer nachts ohne Haken: nacht")
    e = {**E, "liste": [{**E["liste"][0], "nachts": True}]}
    check(entscheiden(e, "+491701234567", t("2026-12-17 23:00")).art == "liste", "nachts mit Haken: liste")
    check(entscheiden(E, "+493027999", t("2026-12-17 12:00")) == Entscheidung("normal", None, None), "fremd: normal")


def test_anrufer_regel():
    b = {**E, "nummer": "280", "anrufer": [{"nummer": "29", "name": "Tür", "begruessung": "Zu wem?", "personen": [E["personen"][0]["name"]], "alle": True}]}
    r = pruefen(b, {p["anschluss"] for p in E["personen"]})
    check(r["nummer"] == "280" and r["anrufer"][0]["alle"] is True, "Regel gespeichert")
    x = ki_regeln.anrufer_regel(r, "29")
    check(x and ki_regeln.anrufer_regel(r, "+493012345629") is None and ki_regeln.anrufer_regel(r, "") is None, "nur genau diese interne Nummer")
    e = ki_regeln.mit_regel(r, x)
    check(e["begruessung"] == "Zu wem?" and len(e["personen"]) == 1 and e["anweisung"] == r["anweisung"], "Begrüßung und Personen der Regel")
    for falsch in ("0", "1234567890123456"):
        try:
            pruefen({**b, "nummer": falsch}, {p["anschluss"] for p in E["personen"]})
            check(False, "falsche interne Nummer")
        except ValueError:
            pass


def test_anonym_nie_auf_liste():
    e = {**E, "liste": [{**E["liste"][0], "nummer": "anonymous"}]}
    for von in ("anonymous", "", "unknown", None, "12345"):
        check(entscheiden(e, von, t("2026-12-17 12:00")).art == "normal", f"{von!r}: normal")


def test_verfuegbar():
    check(verfuegbar("frei", True) and verfuegbar("unbekannt", True) and verfuegbar("frei", None), "frei/unbekannt/HA weg")
    check(not any(verfuegbar(z, True) for z in NICHT_VERFUEGBAR), "termin, spricht, klingelt, gehalten: nein")
    check(not verfuegbar("frei", False), "nicht zu Hause: nein")


def test_person_unscharf():
    check(person(E, " thomas ")["anschluss"] == "21", "Groß/Klein und Leerzeichen egal")
    check(person(E, "Thomas W.") is None and person(E, "Herr Muster") is None and person(E, None) is None,
          "andere Schreibweisen: keine Person")


def test_pruefen_ok():
    r = pruefen(copy.deepcopy(E), {"21", "22"})
    check(r["personen"][0]["name"] == "Thomas" and r["gleichzeitig"] == 2, "gültige Einstellung")
    r = pruefen({}, set())
    check(r["an"] is False and r["personen"] == [] and r["modell"] == "openai", "leer: Standardwerte")


def test_pruefen_fehler():
    fehler({**E, "personen": [{**E["personen"][0], "anschluss": "99"}]}, "Anschluss 99 gibt es nicht")
    fehler({**E, "liste": [{**E["liste"][0], "person": "Klaus"}]}, "Person Klaus")
    fehler({**E, "liste": [{**E["liste"][0], "ziel": "draussen"}]}, "Ziel")
    fehler({**E, "liste": [{**E["liste"][0], "nummer": "abc"}]}, "Nummer")
    fehler({**E, "nacht": {**E["nacht"], "werktag": ["25:00", "07:00"]}}, "Uhrzeit")
    fehler({**E, "nacht": {**E["nacht"], "werktag": ["07:00", "07:00"]}}, "gleich")
    fehler({**E, "gleichzeitig": 9}, "1 bis 5")
    fehler({**E, "personen": E["personen"] * 2}, "doppelt")
    fehler({**E, "modell": "llama"}, "Modell")
    fehler({**E, "rueckfall_person": "Klaus"}, "Rückfall")
    fehler({**E, "anweisung": "x" * 4001}, "4000")


if __name__ == "__main__":
    for n, f in list(globals().items()):
        if n.startswith("test_"):
            f()
    print("alle ok")
