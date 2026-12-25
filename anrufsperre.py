"""
anrufsperre.py - Anrufer von draußen sperren (nur Anlage ohne CME, Tab Sperren)

Sperrliste von Hand und Sperre von selbst, wenn jemand ständig wieder anruft. fail2ban (kamailio/f2b.sh) sperrt IP-Adressen,
hier geht es um den Anrufer: Über eine Leitung kommen alle von derselben Adresse, der des Anbieters.

Dokument anrufsperre: {"auto", "anzahl", "minuten", "dauer" (Minuten), "anonym" (""|"sperren"|"ki"), "fern", "nah": ["+4969*", …], "liste", "frei": [{"wert", "name", "seit"}]}
wert: +49… | +49900* (Bereich) | name@domain | @domain. Dokument anrufsperre-auto: {wert: {"seit", "bis", "anzahl", "stufe"}},
bleibt auf seinem Server (redundanz.LOKAL). Den Wählplan erzeugt waehlplan.py, geprüft wird in [sperre] (extensions.conf).

Nie gesperrt: eigene Rufnummern und die Ausnahmen. Nie von selbst gesperrt: außerdem Anrufer, denen jemand im Telefonbuch
einen Namen gegeben hat (nicht die nachgeschlagenen), und Anrufe ohne Nummer.
"""

from __future__ import annotations

import collections
import re
import threading
import time

from flask import jsonify, request, send_file

import waehlplan
from queues import BASE

DOK, AUTO = "anrufsperre", "anrufsperre-auto"
STANDARD = {"auto": True, "anzahl": 10, "minuten": 10, "dauer": 60, "anonym": "", "fern": "", "nah": []}
MOBIL = ("+4915*", "+4916*", "+4917*")
FERN = ("", "ausland", "fern")          # an den KI-Assistenten: nichts | Ausland | alles außer Mobilfunk und den Vorwahlen in „nah“
GRENZEN = {"anzahl": (3, 100), "minuten": (1, 1440), "dauer": (1, 43200)}
MAX_DAUER, GEDAECHTNIS = 30 * 86400, 7 * 86400      # längste Sperre; so lange zählt die vorige Sperre für die nächste
RE_ADRESSE = re.compile(r"(?:[a-z0-9+][a-z0-9._+-]{0,63})?@(?=.{3,200}$)[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+")
MAX_LISTE = 1000


class SperreFehler(ValueError):
    pass


def dokument(db) -> dict:
    d = db.get(DOK, {})
    return {**STANDARD, "liste": [], "frei": [], **(d if isinstance(d, dict) else {})}


def auto_sperren(db) -> dict:
    d = db.get(AUTO, {})
    return d if isinstance(d, dict) else {}


def lesen(eingabe: str, vorwahl: str) -> str:
    """Eingabe → wert wie gespeichert oder SperreFehler"""
    z = str(eingabe or "").strip().lower()
    if "@" in z:
        z = z.removeprefix("sips:").removeprefix("sip:")
        if not RE_ADRESSE.fullmatch(z):
            raise SperreFehler(f"„{eingabe}“ ist keine Adresse (name@domain oder @domain).")
        return z
    nr = re.sub(r"[\s/().-]", "", z)
    if nr.endswith("*"):
        nr = nr[:-1]
        nr = nr if nr.startswith("+") else "+" + nr[2:] if nr.startswith("00") else "+49" + nr[1:] if nr.startswith("0") else ""
        if not re.fullmatch(r"\+[1-9][0-9]{0,15}", nr) or nr in ("+4", "+49"):
            raise SperreFehler("Ein Bereich beginnt mit der Vorwahl und endet mit *, zum Beispiel 0900* oder +44*.")
        return nr + "*"
    nr = waehlplan.e164(nr, vorwahl) if re.fullmatch(r"\+?[0-9]+", nr) else ""
    if not nr:
        raise SperreFehler(f"„{eingabe}“ ist keine Rufnummer.")
    return nr


def fuer_waehlplan(db, rufnummern: list[dict]) -> dict:
    """waehlplan.Daten.sperre; leer, wenn nichts gesperrt ist"""
    d, jetzt = dokument(db), int(time.time())
    liste = [e["wert"] for e in d["liste"]] + (["anonymous"] if d["anonym"] == "sperren" else [])
    zeit = {w: int(s["bis"]) for w, s in auto_sperren(db).items() if s["bis"] > jetzt}
    return {"liste": liste, "zeit": zeit, "frei": [e["wert"] for e in d["frei"]] + [r["e164"] for r in rufnummern]} if liste or zeit else {}


def bekannte(db, vorwahl: str, buecher: dict) -> set[str]:
    """Rufnummern, denen jemand im Telefonbuch einen Namen gegeben hat (nachgeschlagene zählen nicht)"""
    buch = [e.get("number") for e in db.get("phonebook", {}).get("entries") or [] if e.get("name") and e.get("source") != "lookup"]
    buch += [nr for eintraege in buecher.values() for nr, _ in eintraege]
    return {waehlplan.e164(re.sub(r"[^0-9+]", "", str(n)), vorwahl) for n in buch} - {""}


def ki_vorher(db, rufnummern: list[dict], vorwahl: str, buecher: dict) -> dict:
    """waehlplan.Daten.ki_vorher; leer = alles klingelt direkt"""
    d = dokument(db)
    if d["anonym"] != "ki" and not d["fern"]:
        return {}
    nah = ["+49*"] if d["fern"] == "ausland" else [*MOBIL, *d["nah"]]
    nah += [e["wert"] for e in d["frei"] if "@" not in e["wert"]] + [r["e164"] for r in rufnummern] + sorted(bekannte(db, vorwahl, buecher))
    return {"anonym": d["anonym"] == "ki", "fern": d["fern"], "nah": nah if d["fern"] else []}


class Sperre:
    def __init__(self, an):
        self.an, self.db = an, an.db
        self.lock = threading.Lock()                     # nur für die Zähler
        self.anrufe: dict[str, collections.deque] = {}
        self.letzte = collections.deque(maxlen=30)       # für die Oberfläche, seit dem Start

    # ---------- Ereignisse aus dem Wählplan (der AMI-Strom wartet nicht) ----------

    def handle(self, event: dict) -> None:
        if event.get("Event") != "UserEvent":
            return
        art = event.get("UserEvent")
        if art == "AnrufGesperrt":
            wert = str(event.get("Anrufer") or "")
            with self.lock:
                self.letzte.append({"zeit": int(time.time()), "wert": wert, "gesperrt": True})
            print(f"Anrufsperre: Anruf von {wert or 'unbekannt'} abgewiesen", flush=True)
        elif art in ("AnrufVonDraussen", "AnrufAdresse"):
            self.anruf(str(event.get("Nummer") or event.get("Adresse") or ""))

    def anruf(self, wert: str) -> None:
        d, jetzt = dokument(self.db), time.time()
        with self.lock:
            # Kein Name, keine Nummer: das erste Ereignis nennt sie leer
            self.letzte.append({"zeit": int(jetzt), "wert": wert if wert.startswith("+") or "@" in wert else "", "gesperrt": False})
            if not d["auto"] or not (wert.startswith("+") or "@" in wert):
                return
            ab = jetzt - d["minuten"] * 60
            if len(self.anrufe) > 5000:
                self.anrufe = {w: q for w, q in self.anrufe.items() if q[-1] >= ab}
            q = self.anrufe.setdefault(wert, collections.deque())
            q.append(jetzt)
            while q[0] < ab:
                q.popleft()
            if len(q) < d["anzahl"]:
                return
            anzahl = len(q)
            del self.anrufe[wert]
        threading.Thread(target=self.sperren, args=(wert, anzahl), daemon=True, name="anrufsperre").start()

    def geschuetzt(self, wert: str) -> str:
        """Warum dieser Anrufer nicht von selbst gesperrt wird; leer = er wird es"""
        if grund := self.ausnahme(wert):
            return grund
        if "@" in wert:
            return ""
        daten = self.an.daten()
        vorwahl = next((s["vorwahl"] for s in daten.standorte if s["vorwahl"]), "")
        return "steht im Telefonbuch" if wert in bekannte(self.db, vorwahl, daten.buecher) else ""

    def ausnahme(self, wert: str) -> str:
        if any(r["e164"] == wert for r in self.an.daten().rufnummern):
            return "ist eine eigene Rufnummer"
        if any(e["wert"] == wert or e["wert"].startswith("@") and wert.endswith(e["wert"])
               or e["wert"].endswith("*") and wert.startswith(e["wert"][:-1]) for e in dokument(self.db)["frei"]):
            return "steht in den Ausnahmen"
        return ""

    def sperren(self, wert: str, anzahl: int) -> None:
        try:
            if grund := self.geschuetzt(wert):
                print(f"Anrufsperre: {wert} hat {anzahl}-mal angerufen, bleibt frei ({grund})", flush=True)
                return
            with self.an.lock:
                d, jetzt = dokument(self.db), int(time.time())
                alle = {w: s for w, s in auto_sperren(self.db).items() if s["bis"] > jetzt - GEDAECHTNIS}
                alt = alle.get(wert)
                if alt and alt["bis"] > jetzt:
                    return
                stufe = alt["stufe"] + 1 if alt else 0
                sekunden = min(d["dauer"] * 60 * 2 ** min(stufe, 20), MAX_DAUER)
                alle[wert] = {"seit": jetzt, "bis": jetzt + sekunden, "anzahl": anzahl, "stufe": stufe}
                self.db.put(AUTO, alle)
                self.an.schreiben()
            print(f"Anrufsperre: {wert} nach {anzahl} Anrufen in {d['minuten']} min für {sekunden // 60} min gesperrt", flush=True)
        except Exception as e:  # noqa: BLE001   nur diese Sperre entfällt
            print(f"Anrufsperre: {type(e).__name__}: {e}", flush=True)

    # ---------- Oberfläche ----------

    def stand(self) -> dict:
        jetzt, daten = time.time(), self.an.daten()
        with self.lock:
            letzte = list(self.letzte)[::-1]
        return {"ok": True, **dokument(self.db), "letzte": letzte, "eigene": [r["e164"] for r in daten.rufnummern], "ki": daten.ki,
                "gesperrt": sorted(({"wert": w, **s} for w, s in auto_sperren(self.db).items() if s["bis"] > jetzt), key=lambda s: -s["seit"])}

    def aendern(self, neu: dict) -> None:
        with self.an.lock:
            self.db.put(DOK, {**dokument(self.db), **neu})
            self.an.schreiben()

    def einstellen(self, b: dict) -> None:
        for k, v in b.items():
            if k == "auto" and isinstance(v, bool) or k == "anonym" and v in ("", "sperren", "ki") or k == "fern" and v in FERN:
                continue
            if k == "nah" and isinstance(v, str):
                continue
            if k not in GRENZEN or isinstance(v, bool) or not isinstance(v, int) or not GRENZEN[k][0] <= v <= GRENZEN[k][1]:
                raise SperreFehler("Ungültiger Wert: 3 bis 100 Anrufe, 1 bis 1440 Minuten, Sperre 1 bis 43200 Minuten.")
        if "nah" in b:
            b = {**b, "nah": [lesen(x.rstrip("*") + "*", "") for x in re.split(r"[\s,;]+", b["nah"]) if x]}
        alt = dokument(self.db)
        neu = {**alt, **b}
        if neu["fern"] == "fern" and not neu["nah"]:
            raise SperreFehler("Bitte mindestens eine nahe Vorwahl angeben, zum Beispiel 069.")
        if not self.an.daten().ki and (neu["fern"] and not alt["fern"] or neu["anonym"] == "ki" != alt["anonym"]):
            raise SperreFehler("Der KI-Assistent ist ausgeschaltet (Tab Zusätzliche Leistungsmerkmale).")
        self.aendern(b)

    def eintragen(self, liste: str, eingabe: str, name: str) -> str:
        with self.an.lock:
            vorwahl = next((s["vorwahl"] for s in self.an.daten().standorte if s["vorwahl"]), "")
            wert, d = lesen(eingabe, vorwahl), dokument(self.db)
            if liste == "liste" and (grund := self.ausnahme(wert)):
                raise SperreFehler(f"{wert} {grund}.")
            if any(e["wert"] == wert for e in d[liste]):
                raise SperreFehler(f"{wert} steht schon in der Liste.")
            if liste == "frei" and any(e["wert"] == wert for e in d["liste"]):
                raise SperreFehler(f"{wert} steht in der Sperrliste, dort erst entfernen.")
            if len(d[liste]) >= MAX_LISTE:
                raise SperreFehler(f"Höchstens {MAX_LISTE} Einträge.")
            if liste == "frei":
                self._auto_weg(wert)
            self.aendern({liste: [*d[liste], {"wert": wert, "name": str(name or "").strip()[:80], "seit": int(time.time())}]})
        return wert

    def entfernen(self, liste: str, wert: str) -> None:
        with self.an.lock:
            self.aendern({liste: [e for e in dokument(self.db)[liste] if e["wert"] != wert]})

    def _auto_weg(self, wert: str) -> None:
        alle = auto_sperren(self.db)
        if alle.pop(wert, None):
            self.db.put(AUTO, alle)

    def entsperren(self, wert: str) -> None:
        with self.an.lock:
            self._auto_weg(wert)
            self.an.schreiben()


def register(app, an) -> Sperre:
    s = Sperre(an)
    app.config["ANRUFSPERRE"] = s

    def koerper() -> dict:
        b = request.get_json(force=True, silent=True)
        if not isinstance(b, dict):
            raise SperreFehler("Ungültige Anfrage.")
        return b

    @app.errorhandler(SperreFehler)
    def as_fehler(e):
        return jsonify(ok=False, error=str(e)), 400

    @app.get("/static/anrufsperre.js")
    def as_js():
        return send_file(BASE / "static" / "anrufsperre.js", mimetype="text/javascript", max_age=0)

    @app.get("/api/anrufsperre")
    def as_stand():
        return jsonify(s.stand())

    @app.put("/api/anrufsperre")
    def as_einstellen():
        s.einstellen(koerper())
        return jsonify(s.stand())

    @app.post("/api/anrufsperre/<any(liste, frei):liste>")
    def as_eintragen(liste):
        b = koerper()
        s.eintragen(liste, b.get("wert"), b.get("name"))
        return jsonify(s.stand())

    @app.post("/api/anrufsperre/<any(liste, frei, gesperrt):liste>/entfernen")
    def as_entfernen(liste):
        wert = str(koerper().get("wert") or "")
        s.entsperren(wert) if liste == "gesperrt" else s.entfernen(liste, wert)
        return jsonify(s.stand())

    return s
