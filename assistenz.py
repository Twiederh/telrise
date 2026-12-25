"""
assistenz.py - Assistenz eines Anschlusses, „Chef und Sekretariat“ (nur Anlage ohne CME)

Dokument assistenz: {"benutzer": bool, "anschluesse": {"<anschluss>": {"ki": bool, "personen": [Anschlüsse], "aus": [davon gerade
ausgeschaltet], "darf": [davon dürfen die Assistenz ändern], "sekunden": Klingeldauer je Person, "durch": [{"nummer", "name"}],
"buch": auch alle aus dem Telefonbuch kommen direkt durch}}}.
Eingeschaltet wird sie über die Rufumleitung mit dem Ziel „assistenz“ (umleitung.py). KI-Assistent an: Er geht dran und bietet die
eingeschalteten Personen mit an (ki_regeln.mit_person). Aus: Die Personen klingeln reihum, wer binnen einer Stunde wieder anruft,
kommt zur gleichen; danach das Postfach. Direkt zum Anschluss kommen die Nummern in „durch“, die Personen der Assistenz selbst und
Anrufe, die sie weitergeben. Den Wählplan erzeugt waehlplan.py.
"""

from __future__ import annotations

import re

from flask import jsonify, request, send_file

import ki_regeln
import modul
import waehlplan
from praesenz import normal
from queues import BASE

DOK = "assistenz"
SEKUNDEN = 20
MAX_PERSONEN, MAX_DURCH = 20, 200
LEER = {"ki": False, "personen": [], "aus": [], "darf": [], "sekunden": SEKUNDEN, "durch": [], "buch": False}


class AssistenzFehler(ValueError):
    pass


def eintraege(db) -> dict[str, dict]:
    d = db.get(DOK, {})
    e = d.get("anschluesse") if isinstance(d, dict) else None
    return {n: a for n, a in e.items() if isinstance(a, dict)} if isinstance(e, dict) else {}


def benutzer_duerfen(db) -> bool:
    d = db.get(DOK, {})
    return not isinstance(d, dict) or d.get("benutzer") is not False


def moeglich(d: waehlplan.Daten, nr: str) -> bool:
    """Lässt sich „Assistenz“ als Umleitung wählen?"""
    return bool(d.ki or waehlplan.assistenz_personen(d, nr, alle=True))


def einschalten(d: waehlplan.Daten, nr: str, ki: bool = False) -> dict | None:
    """Eintrag, wenn die Umleitung auf die Assistenz gewählt wird: ki = der KI-Assistent ist gemeint. Ist sonst alles aus, geht
    der KI-Assistent an, ohne ihn die Personen. None: bleibt, wie es ist."""
    a = d.assistenz.get(nr) or {}
    if ki and not a.get("ki") or not waehlplan.assistenz_schritte(d, nr) and d.ki:
        return {**LEER, **a, "ki": True}
    if not waehlplan.assistenz_schritte(d, nr) and a.get("personen"):
        return {**LEER, **a, "aus": []}
    return None


def uebernehmen(db) -> None:
    """Bis 25.12.2026 gab es das Umleitungsziel „ki“ und am KI-Assistenten einer Person „weitere“ (zusätzlich erreichbar)"""
    um, ki = db.get("rufumleitung", {}), db.get("ki-empfang", {})
    um, ki = um if isinstance(um, dict) else {}, ki if isinstance(ki, dict) else {}
    alle, neu_um = eintraege(db), {}
    for nr, u in um.items():
        if isinstance(u, dict) and "ki" in u.values():
            alle[nr] = {**LEER, **alle.get(nr, {}), "ki": True}
            neu_um[nr] = {k: "assistenz" if v == "ki" else v for k, v in u.items()}
    personen = [p for p in ki.get("personen") or [] if isinstance(p, dict)]
    alt = [p for p in personen if p.get("weitere")]
    for p in alt:
        a = {**LEER, **alle.get(p["anschluss"], {})}
        alle[p["anschluss"]] = {**a, "personen": list(dict.fromkeys([*a["personen"], *p["weitere"]]))}
    if not neu_um and not alt:
        return
    d = db.get(DOK, {})
    db.put(DOK, {**(d if isinstance(d, dict) else {}), "anschluesse": alle})
    if neu_um:
        db.put("rufumleitung", {**um, **neu_um})
    if alt:
        db.put("ki-empfang", {**ki, "personen": [{k: v for k, v in p.items() if k != "weitere"} for p in personen]})


def pruefen(d: waehlplan.Daten, nr: str, b: dict) -> dict:
    a = next((a for a in d.anschluesse if a["nummer"] == nr), None)
    if a is None:
        raise AssistenzFehler("Anschluss unbekannt.")
    da = {x["nummer"] for x in d.anschluesse}
    personen = b.get("personen") or []
    if not isinstance(personen, list) or len(personen) > MAX_PERSONEN:
        raise AssistenzFehler(f"Assistenz: höchstens {MAX_PERSONEN} Personen.")
    personen = list(dict.fromkeys(str(n) for n in personen))
    if fremd := next((n for n in personen if n not in da), ""):
        raise AssistenzFehler(f"Den Anschluss {fremd} gibt es nicht.")
    if nr in personen:
        raise AssistenzFehler("Ein Anschluss kann nicht seine eigene Assistenz sein.")
    teile = {}
    for feld in ("aus", "darf"):
        v = b.get(feld) or []
        if not isinstance(v, list):
            raise AssistenzFehler("Ungültige Anfrage.")
        teile[feld] = [n for n in personen if n in {str(x) for x in v}]
    try:
        sek = int(b.get("sekunden") or SEKUNDEN)
    except (TypeError, ValueError):
        sek = 0
    if not 5 <= sek <= 120:
        raise AssistenzFehler("Klingeln bei der Assistenz: 5 bis 120 Sekunden.")
    vorwahl = next((s["vorwahl"] for s in d.standorte if s["id"] == a["standort"]), "")
    durch, liste = [], b.get("durch") or []
    if not isinstance(liste, list) or len(liste) > MAX_DURCH or not all(isinstance(x, dict) for x in liste):
        raise AssistenzFehler(f"Kommt direkt durch: höchstens {MAX_DURCH} Nummern.")
    for x in liste:
        roh = str(x.get("nummer") or "").strip()
        n = re.sub(r"[\s/().-]", "", roh)
        n = n if n in da else waehlplan.e164(n, vorwahl) if re.fullmatch(r"(\+|0)[0-9]{5,20}", n) else ""
        if not n:
            raise AssistenzFehler(f"Kommt direkt durch: „{roh}“ ist weder ein Anschluss noch eine Rufnummer mit Vorwahl.")
        if any(y["nummer"] == n for y in durch):
            raise AssistenzFehler(f"Kommt direkt durch: Nummer {n} doppelt.")
        durch.append({"nummer": n, "name": str(x.get("name") or "").strip()[:60]})
    return {"ki": bool(b.get("ki")), "personen": personen, **teile, "sekunden": sek, "durch": durch, "buch": bool(b.get("buch"))}


class Assistenz:
    def __init__(self, an):
        self.an, self.db = an, an.db

    def stand(self, nr: str) -> dict:
        return {**LEER, **eintraege(self.db).get(nr, {})}

    def _speichern(self, **felder) -> None:
        d = self.db.get(DOK, {})
        self.db.put(DOK, {**(d if isinstance(d, dict) else {}), **felder})

    def setzen(self, nr: str, b: dict) -> dict:
        # b: nur die Felder, die sich ändern; wann: bei welchen Umleitungen (immer, besetzt, keine) die Assistenz gilt
        wann = b.get("wann")
        if wann is not None and (not isinstance(wann, list) or not set(map(str, wann)) <= {"immer", "besetzt", "keine"}):
            raise AssistenzFehler("Ungültige Anfrage.")
        with self.an.lock:
            d, alt = self.an.daten(), self.stand(nr)
            neu = {**alt, **{k: b[k] for k in alt if k in b}}
            if neu["ki"] and not alt["ki"] and not d.ki:
                raise AssistenzFehler("Der KI-Assistent ist ausgeschaltet.")
            if "personen" not in b:
                neu["personen"] = [n for n in alt["personen"] if any(a["nummer"] == n for a in d.anschluesse)]
            neu = pruefen(d, nr, neu)
            if set(neu["personen"]) == set(neu["aus"]) and not neu["ki"]:
                if wann:
                    raise AssistenzFehler("Erst den KI-Assistenten oder eine Person einschalten, sonst nimmt niemand an.")
                if wann is None and "assistenz" in (d.umleitungen.get(nr) or {}).values():
                    raise AssistenzFehler("Die Rufumleitung zeigt noch auf die Assistenz. Erst die Umleitung ändern, sonst nimmt niemand an.")
            alle = eintraege(self.db)
            alle.pop(nr, None)
            if neu["personen"] or neu["ki"] or neu["durch"] or neu["buch"]:
                alle[nr] = neu
            self._speichern(anschluesse=alle)
            if wann is None or not self._wann(d, nr, wann):
                self.an.schreiben()
        return self.stand(nr)

    def _wann(self, d: waehlplan.Daten, nr: str, wann: list) -> bool:
        """Rufumleitung mit ändern. Aus: „immer“ klingelt wieder am Anschluss, sonst übernimmt das Postfach, wenn es eins gibt"""
        alt = self.umleitungen.stand(nr)
        fach = "voicemail" if any(p["nummer"] == nr and p["eingeschaltet"] for p in d.postfaecher) else ""
        neu = {**{art: "assistenz" for art in wann if alt[art] != "assistenz"},
               **{art: "" if art == "immer" else fach for art in ("immer", "besetzt", "keine") if art not in wann and alt[art] == "assistenz"}}
        if neu:
            self.umleitungen.setzen(nr, neu)
        return bool(neu)

    def liste(self, d: waehlplan.Daten, nr: str) -> list[dict]:
        """Für die Apps: wer annehmen kann, je mit Schalter; nummer „ki“ = KI-Assistent"""
        a, namen = self.stand(nr), {x["nummer"]: x["name"] for x in d.anschluesse}
        return [*([{"nummer": "ki", "name": "KI-Assistent", "an": a["ki"]}] if d.ki else []),
                *({"nummer": n, "name": namen[n] or n, "an": n not in a["aus"]} for n in waehlplan.assistenz_personen(d, nr, alle=True))]

    def schalten(self, nr: str, wer: str, an: bool) -> None:
        if wer == "ki":
            self.setzen(nr, {"ki": an})
            return
        a = self.stand(nr)
        if wer not in a["personen"]:
            raise AssistenzFehler("Diese Person gehört nicht zur Assistenz.")
        self.setzen(nr, {"aus": [n for n in a["aus"] if n != wer] + ([] if an else [wer])})

    def eintrag_setzen(self, nr: str, e: dict) -> None:
        """Schon geprüfter Eintrag; der Aufrufer hält an.lock und schreibt den Wählplan"""
        self._speichern(anschluesse={**eintraege(self.db), nr: e})

    def benutzer_setzen(self, an: bool) -> None:
        with self.an.lock:
            self._speichern(benutzer=an)

    def entfernen(self, nr: str) -> None:
        """Der Anschluss ist gelöscht"""
        self._speichern(anschluesse={n: {**a, **{k: [p for p in a.get(k) or [] if p != nr] for k in ("personen", "aus", "darf")},
                                         "durch": [x for x in a.get("durch") or [] if x.get("nummer") != nr]}
                                     for n, a in eintraege(self.db).items() if n != nr})


def register(app, an) -> Assistenz:
    s = an.assistenz = Assistenz(an)
    s.umleitungen = app.config["UMLEITUNG"]
    if not an.passiv:         # in Bereitschaft kommt der Stand vom anderen Server; der Wählplan kennt „ki“ noch
        uebernehmen(an.db)

    def liste(d, nummern) -> list[dict]:
        return [{"nummer": a["nummer"], "name": a["name"], **s.stand(a["nummer"]), "ki_da": bool(d.ki),
                 "umleitung": [art for art, z in (d.umleitungen.get(a["nummer"]) or {}).items() if z == "assistenz"]}
                for a in d.anschluesse if nummern is None or normal(a["nummer"]) in nummern]

    def alle(d) -> list[dict]:
        return [{"nummer": a["nummer"], "name": a["name"]} for a in d.anschluesse]

    def koerper() -> dict:
        b = request.get_json(force=True, silent=True)
        if not isinstance(b, dict):
            raise AssistenzFehler("Ungültige Anfrage.")
        return b

    @app.errorhandler(AssistenzFehler)
    def a_fehler(e):
        return jsonify(ok=False, error=str(e)), 400

    @app.get("/static/assistenz.js")
    def a_js():
        return send_file(BASE / "static" / "assistenz.js", mimetype="text/javascript", max_age=0)

    @app.get("/api/assistenz")
    def a_liste():
        d = an.daten()
        return jsonify(ok=True, benutzer=benutzer_duerfen(an.db), anschluesse=liste(d, None), alle=alle(d))

    @app.put("/api/assistenz")
    def a_benutzer():
        s.benutzer_setzen(bool(koerper().get("benutzer")))
        return jsonify(ok=True)

    @app.put("/api/assistenz/<nr>")
    def a_setzen(nr):
        return jsonify(ok=True, **s.setzen(nr, koerper()), warnung=an.meldung)

    # Benutzerseite: eigene Nummern (das Recht im Pfad prüft portal.guard) und die Chefs, die es erlauben (darf)

    def ich() -> tuple[dict, set[str]]:
        f = (app.config.get("AUTH") or {}).get("whoami")
        u = (f() if f else None) or {}
        users = (an.db.get("telrise-users", {}) or {}).get("users", {})
        return u, {normal(n) for n in (users.get(u.get("key", ""), {}) or {}).get("numbers", [])} - {""}

    def darf(nr: str, mein: set[str]) -> bool:
        a = s.stand(nr)
        return any(n in a["personen"] and normal(n) in mein for n in a["darf"])

    @app.get("/api/assistenz/mein")
    def a_mein():
        d, mein = an.daten(), ich()[1]
        chefs = {normal(a["nummer"]) for a in d.anschluesse if darf(a["nummer"], mein)} - mein
        return jsonify(ok=True, alle=alle(d), anschluesse=[
            *liste(d, mein), *({**{k: v for k, v in a.items() if k != "darf"}, "chef": True} for a in liste(d, chefs))] if benutzer_duerfen(an.db) else [])

    @app.get("/api/assistenz/buch")
    def a_buch():
        """Vorschläge für „Kommt direkt durch“: zentrales und eigenes Telefonbuch"""
        d = an.daten()
        import portal
        weg = portal.ausgeblendet(portal.laden(an.db), ich()[0])        # Benutzervorlage: ausgeblendete Telefonbücher auch hier nicht
        eigen = [(e["number"], e["name"]) for e in app.config["EIGENBUCH"]["eintraege"]()] if "EIGENBUCH" in app.config and "eigenbuch" not in weg else []
        buch = {} if "telefonbuch" in modul.aus(an.db) else waehlplan.buch_eintraege(d, [*eigen, *(d.bekannte if "telefonbuch" not in weg else [])])
        return jsonify(ok=True, buch=[{"nummer": n, "name": x} for n, x in sorted(buch.items(), key=lambda e: e[1].lower())])

    @app.put("/api/assistenz/mein/<nr>")
    def a_mein_setzen(nr):
        if not benutzer_duerfen(an.db):
            raise AssistenzFehler("Die Assistenz stellt der Administrator ein.")
        return jsonify(ok=True, **s.setzen(nr, koerper()))

    @app.put("/api/assistenz/chef/<nr>")
    def a_chef_setzen(nr):
        """Ein Assistent ändert die Assistenz des Chefs, nur nicht, wer das darf"""
        if not benutzer_duerfen(an.db):
            raise AssistenzFehler("Die Assistenz stellt der Administrator ein.")
        if not darf(nr, ich()[1]):
            return jsonify(ok=False, error="Diese Assistenz darfst du nicht ändern."), 403
        b = {k: v for k, v in koerper().items() if k not in ("darf", "wann")}
        return jsonify(ok=True, **{k: v for k, v in s.setzen(nr, b).items() if k != "darf"})

    return s
