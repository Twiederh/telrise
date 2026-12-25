"""KI-Empfang und KI-Assistent: Entscheidungen, die der Code trifft und nie das Sprachmodell (Liste, Nacht, verfügbar).
Ohne Netz und ohne Flask; Einstellung = DB-Dokument „ki-empfang“ (ki_einstellung.py)."""
import re
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

import praesenz

ZONE = ZoneInfo("Europe/Berlin")
NICHT_VERFUEGBAR = {"termin", "spricht", "klingelt", "gehalten"}
ZIELE = ("zu_hause", "handy")
MODELLE = ("openai", "gemini")
RE_ZEIT = re.compile(r"([01]\d|2[0-3]):[0-5]\d")
RE_NUMMER = re.compile(r"(\+[1-9]\d{5,14}|0\d{5,15})")
MAX_TEXT = 4000
MAX_LISTE = 200

STANDARD = {"an": False, "modell": "openai", "modell_id": "", "stimme": "", "personen": [], "liste": [],
            "nacht": {"an": False, "werktag": ["22:00", "07:00"], "wochenende": ["23:00", "08:00"]},
            "anweisung": "", "begruessung": "", "rueckfall_person": "", "gleichzeitig": 2,
            "nummer": "", "anrufer": [], "benutzer": True}


@dataclass(frozen=True)
class Entscheidung:
    art: str                # "liste" | "nacht" | "normal"
    person: str | None      # Name aus der Liste
    ziel: str | None        # "zu_hause" | "handy" | "alle" (Durchbruch: alle Geräte, nur beim KI-Assistenten)


def _minuten(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def ist_nacht(nacht: dict, jetzt: datetime) -> bool:
    """Nacht an Tag D: ab Beginn des Tagestyps von D oder vor dessen Ende (Sa/So = wochenende, sonst werktag)"""
    if not nacht.get("an"):
        return False
    t = jetzt.astimezone(ZONE)
    beginn, ende = nacht["wochenende" if t.weekday() >= 5 else "werktag"]
    jetzt_min, b, e = t.hour * 60 + t.minute, _minuten(beginn), _minuten(ende)
    if b < e:                                   # Fenster innerhalb des Tages (z. B. 00:00–07:00)
        return b <= jetzt_min < e
    return jetzt_min >= b or jetzt_min < e      # über Mitternacht


def _nummer(nr) -> str:
    """Letzte 8 Ziffern; Nummern mit weniger als 6 Ziffern (anonymous, intern) treffen nie"""
    ziffern = re.sub(r"\D", "", str(nr or ""))
    return praesenz.normal(ziffern) if len(ziffern) >= 6 else ""


def person(e: dict, name) -> dict | None:
    name = str(name or "").strip().casefold()
    return next((p for p in e.get("personen", ()) if p["name"].casefold() == name), None) if name else None


def _gleich(nummer: str, von) -> bool:
    """Interne Nummern exakt: Anrufer von draußen kommen immer mit Landesvorwahl an, eine kurze Nummer ist also ein Gerät der
    Anlage. Unterdrückte Nummern (ohne Ziffern) treffen nie."""
    nr, ziffern = re.sub(r"\D", "", nummer), re.sub(r"\D", "", str(von or ""))
    return bool(nr and ziffern) and (nr == ziffern if len(nr) < 6 or len(ziffern) < 6 else _nummer(nr) == _nummer(ziffern))


def entscheiden(e: dict, von, jetzt: datetime) -> Entscheidung:
    nacht = ist_nacht(e.get("nacht", {}), jetzt)
    for x in e.get("liste", ()):
        if _gleich(x["nummer"], von) and (x["nachts"] or not nacht):
            return Entscheidung("liste", x["person"], x["ziel"])
    return Entscheidung("nacht" if nacht else "normal", None, None)


def anrufer_regel(e: dict, von) -> dict | None:
    """Eigene Regel für diesen Anrufer (z. B. Türklingel)"""
    return next((x for x in e.get("anrufer", ()) if _gleich(x["nummer"], von)), None)


def mit_regel(e: dict, regel: dict | None) -> dict:
    """Einstellung für diesen Anruf: Begrüßung und Anweisung der Regel, nur ihre Personen"""
    if not regel:
        return e
    erlaubt = {n.casefold() for n in regel["personen"]}
    return {**e, "begruessung": regel["begruessung"] or e.get("begruessung", ""), "anweisung": regel["anweisung"] or e.get("anweisung", ""),
            "personen": [p for p in e["personen"] if not erlaubt or p["name"].casefold() in erlaubt]}


def mit_person(e: dict, anschluss: str) -> dict | None:
    """KI-Assistent einer Person: ihre Begrüßung und Anweisung (leer = eingebauter Text, nicht der des Empfangs), nur sie,
    die Personen, die bei ihm zusätzlich erreichbar sind (weitere, Anschlüsse; Chef und Sekretariat), und nur ihre direkt durchgestellten Nummern,
    davor die, die am Assistenten vorbei an allen ihren Geräten klingeln (durch). None: Der Anschluss ist keine Person, dann
    meldet sich der KI-Empfang."""
    p = next((p for p in e.get("personen", ()) if anschluss and p["anschluss"] == anschluss), None)
    return p and {**e, "begruessung": p.get("begruessung", ""), "anweisung": p.get("anweisung", ""),
                  "personen": [p, *(x for x in e["personen"] if x is not p and x["anschluss"] in p.get("weitere", ()))],
                  "liste": [*({**x, "person": p["name"], "ziel": "alle"} for x in p.get("durch", ())),
                            *(x for x in e.get("liste", ()) if x["person"] == p["name"])]}


def verfuegbar(zustand: str, zu_hause: bool | None) -> bool:
    """zu_hause None = Home Assistant nicht erreichbar: gilt als zu Hause"""
    return zustand not in NICHT_VERFUEGBAR and zu_hause is not False


def _text(b: dict, feld: str, was: str, laenge: int) -> str:
    v = b.get(feld, "")
    if not isinstance(v, str) or len(v) > laenge:
        raise ValueError(f"{was}: Text, höchstens {laenge} Zeichen.")
    return v.strip()


def weitere_pruefen(v, name: str = "") -> list[str]:
    """Anschlüsse der Personen, die beim KI-Assistenten zusätzlich erreichbar sind"""
    if v is not None and not (isinstance(v, list) and all(isinstance(n, str) for n in v)):
        raise ValueError(f"Zusätzlich erreichbar{f' bei {name}' if name else ''}: Liste von Anschlüssen erwartet.")
    return list(dict.fromkeys(v or []))


def durch_pruefen(v, name: str = "") -> list[dict]:
    """Nummern, die am KI-Assistenten vorbei durchkommen: [{"nummer", "name", "nachts"}]"""
    if v is not None and not (isinstance(v, list) and all(isinstance(x, dict) for x in v)):
        raise ValueError(f"Kommt direkt durch{f' bei {name}' if name else ''}: Liste von Nummern erwartet.")
    if len(v or []) > MAX_LISTE:
        raise ValueError(f"Liste: höchstens {MAX_LISTE} Nummern.")
    r = []
    for x in v or []:
        nummer = re.sub(r"[\s/-]", "", str(x.get("nummer") or ""))
        if not (RE_NUMMER.fullmatch(nummer) or re.fullmatch(r"[1-9][0-9]{1,4}", nummer)):
            raise ValueError(f"Kommt direkt durch: Nummer {x.get('nummer')!r} – interne Nummer oder mit Vorwahl, zum Beispiel +491701234567.")
        if any(y["nummer"] == nummer for y in r):
            raise ValueError(f"Kommt direkt durch: Nummer {nummer} doppelt.")
        r.append({"nummer": nummer, "name": _text(x, "name", "Name", 60), "nachts": bool(x.get("nachts", True))})
    return r


def pruefen(b: dict, anschluesse: set[str]) -> dict:
    """Normalisierte Einstellung; ValueError mit deutschem Text"""
    if not isinstance(b, dict):
        raise ValueError("Einstellung: JSON-Objekt erwartet.")
    r = {"an": bool(b.get("an", False)), "benutzer": bool(b.get("benutzer", True))}    # benutzer: Karte KI-Assistent auf der Benutzerseite
    r["modell"] = b.get("modell") or "openai"
    if r["modell"] not in MODELLE:
        raise ValueError("Modell: openai oder gemini.")
    r["modell_id"] = _text(b, "modell_id", "Modell-ID", 100)
    r["stimme"] = _text(b, "stimme", "Stimme", 50)
    r["anweisung"] = _text(b, "anweisung", "Anweisung", MAX_TEXT)
    r["begruessung"] = _text(b, "begruessung", "Begrüßung", MAX_TEXT)

    personen = []
    for p in b.get("personen") or []:
        name = str(p.get("name") or "").strip()
        if not name or len(name) > 30:
            raise ValueError("Person: Name mit 1 bis 30 Zeichen.")
        if any(x["name"].casefold() == name.casefold() for x in personen):
            raise ValueError(f"Person {name} doppelt.")
        nr = str(p.get("anschluss") or "")
        if nr not in anschluesse:
            raise ValueError(f"Person {name}: Anschluss {nr} gibt es nicht.")
        if any(x["anschluss"] == nr for x in personen):
            raise ValueError(f"Anschluss {nr} doppelt.")
        personen.append({"name": name, "anschluss": nr, "entitaet": _text(p, "entitaet", "Entität", 100),
                         "ankuendigen": bool(p.get("ankuendigen", True)),
                         "begruessung": _text(p, "begruessung", f"Begrüßung für {name}", MAX_TEXT),
                         "anweisung": _text(p, "anweisung", f"Anweisung für {name}", MAX_TEXT),
                         "weitere": weitere_pruefen(p.get("weitere"), name), "durch": durch_pruefen(p.get("durch"), name)})
    da = {p["anschluss"] for p in personen}
    for p in personen:                          # entfernte Personen fallen still heraus
        p["weitere"] = [n for n in p["weitere"] if n in da and n != p["anschluss"]]
    r["personen"] = personen

    liste = b.get("liste") or []
    if len(liste) > MAX_LISTE:
        raise ValueError(f"Liste: höchstens {MAX_LISTE} Nummern.")
    r["liste"] = []
    for x in liste:
        nummer = re.sub(r"[\s/-]", "", str(x.get("nummer") or ""))
        if not RE_NUMMER.fullmatch(nummer):
            raise ValueError(f"Liste: Nummer {x.get('nummer')!r} mit Vorwahl, zum Beispiel +491701234567.")
        if not person({"personen": personen}, x.get("person")):
            raise ValueError(f"Liste: Person {x.get('person')} gibt es nicht.")
        if x.get("ziel") not in ZIELE:
            raise ValueError("Liste: Ziel zu_hause oder handy.")
        r["liste"].append({"nummer": nummer, "name": _text(x, "name", "Name", 60),
                           "person": person({"personen": personen}, x["person"])["name"],
                           "ziel": x["ziel"], "nachts": bool(x.get("nachts", False))})

    r["nummer"] = str(b.get("nummer") or "").strip()
    if r["nummer"] and not re.fullmatch(r"[1-9][0-9]{1,4}", r["nummer"]):
        raise ValueError("Interne Nummer: 2 bis 5 Ziffern, nicht mit 0 beginnend.")
    anrufer = b.get("anrufer") or []
    if len(anrufer) > 50:
        raise ValueError("Anrufer mit eigener Regel: höchstens 50.")
    r["anrufer"] = []
    for x in anrufer:
        nummer = re.sub(r"[\s/-]", "", str(x.get("nummer") or ""))
        if not (RE_NUMMER.fullmatch(nummer) or re.fullmatch(r"[1-9][0-9]{1,4}", nummer)):
            raise ValueError(f"Anrufer: Nummer {x.get('nummer')!r} – interne Nummer oder mit Vorwahl, zum Beispiel +491701234567.")
        if any(y["nummer"] == nummer for y in r["anrufer"]):
            raise ValueError(f"Anrufer {nummer} doppelt.")
        namen = []
        for n_ in x.get("personen") or []:
            if not (p := person({"personen": personen}, n_)):
                raise ValueError(f"Anrufer {nummer}: Person {n_} gibt es nicht.")
            namen.append(p["name"])
        r["anrufer"].append({"nummer": nummer, "name": _text(x, "name", "Name", 60), "personen": namen,
                             "begruessung": _text(x, "begruessung", "Begrüßung", MAX_TEXT), "anweisung": _text(x, "anweisung", "Anweisung", MAX_TEXT),
                             "nachts": bool(x.get("nachts", False)), "alle": bool(x.get("alle", False))})

    n = b.get("nacht") or STANDARD["nacht"]
    nacht = {"an": bool(n.get("an", False))}
    for typ in ("werktag", "wochenende"):
        z = n.get(typ) or STANDARD["nacht"][typ]
        if not (isinstance(z, list) and len(z) == 2 and all(isinstance(s, str) and RE_ZEIT.fullmatch(s) for s in z)):
            raise ValueError(f"Nacht {typ}: Uhrzeit von und bis als HH:MM.")
        if z[0] == z[1]:
            raise ValueError(f"Nacht {typ}: Beginn und Ende sind gleich.")
        nacht[typ] = list(z)
    r["nacht"] = nacht

    rp = b.get("rueckfall_person") or (personen[0]["name"] if personen else "")
    if rp and not person({"personen": personen}, rp):
        raise ValueError(f"Rückfall: Person {rp} gibt es nicht.")
    r["rueckfall_person"] = person({"personen": personen}, rp)["name"] if rp else ""
    g = b.get("gleichzeitig", 2)
    if not isinstance(g, int) or isinstance(g, bool) or not 1 <= g <= 5:
        raise ValueError("Gleichzeitig: 1 bis 5 Gespräche.")
    r["gleichzeitig"] = g
    return r
