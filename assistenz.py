"""
assistenz.py - Assistenz eines Anschlusses, „Chef und Sekretariat“ (nur Anlage ohne CME)

Dokument assistenz: {"benutzer": bool, "anschluesse": {"<anschluss>": {"personen": [Anschlüsse], "ki": bool, "sekunden": Klingeldauer
bei den Personen, "durch": [{"nummer", "name"}]}}}. Eingeschaltet wird sie über die Rufumleitung mit dem Ziel „assistenz“
(umleitung.py): Es klingeln die Personen, nimmt niemand ab, geht der KI-Assistent des Anschlusses dran (ki), sonst sein Postfach.
Direkt zum Anschluss kommen die Nummern in „durch“ (auch bei einer Umleitung auf den KI-Assistenten), die Personen der Assistenz
selbst und Anrufe, die sie weitergeben. Den Wählplan erzeugt waehlplan.py.
"""

from __future__ import annotations

import re

from flask import jsonify, request, send_file

import ki_regeln
import waehlplan
from praesenz import normal
from queues import BASE

DOK = "assistenz"
SEKUNDEN = 20
MAX_PERSONEN, MAX_DURCH = 20, 200


class AssistenzFehler(ValueError):
    pass


def eintraege(db) -> dict[str, dict]:
    d = db.get(DOK, {})
    e = d.get("anschluesse") if isinstance(d, dict) else None
    return {n: a for n, a in e.items() if isinstance(a, dict)} if isinstance(e, dict) else {}


def benutzer_duerfen(db) -> bool:
    d = db.get(DOK, {})
    return not isinstance(d, dict) or d.get("benutzer") is not False


def ki_personen(db) -> set[str]:
    """Anschlüsse mit eigenem KI-Assistenten (Personen in ki_einstellung.py)"""
    d = db.get("ki-empfang", {})
    return {str(p.get("anschluss")) for p in (d.get("personen") or []) if isinstance(p, dict)} if isinstance(d, dict) else set()


def pruefen(d: waehlplan.Daten, ki: set[str], nr: str, b: dict) -> dict:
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
    if b.get("ki") and nr not in ki:
        raise AssistenzFehler(f"Anschluss {nr} hat keinen KI-Assistenten (als Person eintragen: Tab Zusätzliche Leistungsmerkmale).")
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
    return {"personen": personen, "ki": bool(b.get("ki")), "sekunden": sek, "durch": durch}


class Assistenz:
    def __init__(self, an):
        self.an, self.db = an, an.db

    def stand(self, nr: str) -> dict:
        return {"personen": [], "ki": False, "sekunden": SEKUNDEN, "durch": [], **eintraege(self.db).get(nr, {})}

    def _speichern(self, **felder) -> None:
        d = self.db.get(DOK, {})
        self.db.put(DOK, {**(d if isinstance(d, dict) else {}), **felder})

    def setzen(self, nr: str, b: dict) -> dict:
        """b: nur die Felder, die sich ändern"""
        with self.an.lock:
            d, alt = self.an.daten(), self.stand(nr)
            neu = {**alt, **{k: b[k] for k in alt if k in b}}
            if "ki" not in b and nr not in ki_personen(self.db):        # inzwischen keine Person mehr
                neu["ki"] = False
            if "personen" not in b:
                neu["personen"] = [n for n in alt["personen"] if any(a["nummer"] == n for a in d.anschluesse)]
            neu = pruefen(d, ki_personen(self.db), nr, neu)
            if not neu["personen"] and not neu["ki"] and "assistenz" in (d.umleitungen.get(nr) or {}).values():
                raise AssistenzFehler("Die Rufumleitung zeigt noch auf die Assistenz. Erst die Umleitung ändern.")
            alle = eintraege(self.db)
            alle.pop(nr, None)
            if neu["personen"] or neu["ki"] or neu["durch"]:
                alle[nr] = neu
            self._speichern(anschluesse=alle)
            self.an.schreiben()
        return self.stand(nr)

    def benutzer_setzen(self, an: bool) -> None:
        with self.an.lock:
            self._speichern(benutzer=an)

    def entfernen(self, nr: str) -> None:
        """Der Anschluss ist gelöscht"""
        self._speichern(anschluesse={n: {**a, "personen": [p for p in a.get("personen") or [] if p != nr],
                                         "durch": [x for x in a.get("durch") or [] if x.get("nummer") != nr]}
                                     for n, a in eintraege(self.db).items() if n != nr})


def register(app, an) -> Assistenz:
    s = Assistenz(an)

    def liste(d, nummern) -> list[dict]:
        ki = ki_personen(an.db) if d.ki else set()
        return [{"nummer": a["nummer"], "name": a["name"], **s.stand(a["nummer"]), "ki_da": a["nummer"] in ki,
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

    # Benutzerseite: nur eigene Nummern, das Recht im Pfad prüft portal.guard

    @app.get("/api/assistenz/mein")
    def a_mein():
        f = (app.config.get("AUTH") or {}).get("whoami")
        u = (f() if f else None) or {}
        users = (an.db.get("telrise-users", {}) or {}).get("users", {})
        mein = {normal(n) for n in (users.get(u.get("key", ""), {}) or {}).get("numbers", [])} - {""}
        d = an.daten()
        return jsonify(ok=True, anschluesse=liste(d, mein) if benutzer_duerfen(an.db) else [], alle=alle(d))

    @app.put("/api/assistenz/mein/<nr>")
    def a_mein_setzen(nr):
        if not benutzer_duerfen(an.db):
            raise AssistenzFehler("Die Assistenz stellt der Administrator ein.")
        return jsonify(ok=True, **s.setzen(nr, koerper()))

    return s
