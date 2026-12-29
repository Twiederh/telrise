"""
umleitung.py - Rufumleitung und Wahlberechtigungen je Anschluss (nur Anlage ohne CME)

Dokument rufumleitung: {"<anschluss>": {"immer", "besetzt", "keine": Ziel oder "", "sekunden": Klingeldauer vor „keine“}}.
Ziel: interne Nummer, "voicemail" (eigenes Postfach), "assistenz" (assistenz.py: KI-Assistent und Personen; die Eingabe "ki" schaltet dort den KI-Assistenten ein)
oder Rufnummer mit Landesvorwahl (+49…). Nach draußen geht es mit den
Rechten, der Leitung und der Absendernummer des umleitenden Anschlusses.
Dokument wahlrechte: {"<anschluss>": "intern" | "national" | "mobil" | "intl"}, fehlt = unbeschränkt. 110/112 gehen immer.
Beides steht in eigenen Dokumenten statt in Tabellen: Eine ältere Version startet damit weiter. Den Wählplan erzeugt
waehlplan.py. Am Telefon: *21*<Ziel> (immer), *61*<Ziel> (keine Antwort), *67*<Ziel> (besetzt), ohne Ziel aus.
"""

from __future__ import annotations

import dataclasses
import re
import threading

from flask import jsonify, request, send_file

import assistenz
import waehlplan
from praesenz import normal
from queues import BASE

DOK, RECHTE = "rufumleitung", "wahlrechte"
ARTEN = {"immer": "Immer", "besetzt": "Wenn besetzt", "keine": "Wenn niemand abnimmt"}
SEKUNDEN = 20
STUFEN = {"": "Alles", "intern": "Nur intern", "national": "Intern und Festnetz", "mobil": "Festnetz und Mobilfunk",
          "intl": "Auch Ausland, keine Sondernummern"}


class UmleitungFehler(ValueError):
    pass


def dokument(db, name: str) -> dict:
    d = db.get(name, {})
    return dict(d) if isinstance(d, dict) else {}


def interne_ziele(d: waehlplan.Daten) -> dict[str, str]:
    """Nummer -> Name aller internen Ziele; Faxnummern nicht"""
    return {**{x["nummer"]: x["name"] for x in [*d.anschluesse, *d.gruppen]},
            **{x["number"]: x["name"] for x in [*d.menues, *d.konferenzen, *d.warteschlangen]},
            **{j["number"]: j.get("name") or j.get("room") or j["number"] for j in d.jitsi}}


def ziel_pruefen(d: waehlplan.Daten, anschluss: dict, eingabe: str) -> str:
    """Ziel wie gespeichert oder UmleitungFehler"""
    z = str(eingabe or "").strip()
    if not z:
        return ""
    if z.lower() == "voicemail":
        if not any(p["nummer"] == anschluss["nummer"] and p["eingeschaltet"] for p in d.postfaecher):
            raise UmleitungFehler(f"Anschluss {anschluss['nummer']} hat kein eingeschaltetes Postfach.")
        return "voicemail"
    if z.lower() == "assistenz":
        if not waehlplan.assistenz_schritte(d, anschluss["nummer"]):
            raise UmleitungFehler(f"Für Anschluss {anschluss['nummer']} ist noch keine Assistenz ausgewählt.")
        return "assistenz"
    nr = re.sub(r"[\s/().-]", "", z)
    if not re.fullmatch(r"\+?[0-9]{2,20}", nr):
        raise UmleitungFehler(f"„{z}“ ist keine Rufnummer.")
    if nr in ("110", "112"):
        raise UmleitungFehler("Auf einen Notruf lässt sich nicht umleiten.")
    if nr == anschluss["nummer"]:
        raise UmleitungFehler("Ein Anschluss kann nicht auf sich selbst umleiten.")
    if nr in interne_ziele(d):
        return nr
    if len(nr) < 5 and not nr.startswith("0"):
        raise UmleitungFehler(f"Die interne Nummer {nr} gibt es nicht.")
    ort = next((s for s in d.standorte if s["id"] == anschluss["standort"]), {})
    e = waehlplan.e164(nr, ort.get("vorwahl", ""))
    if not e:
        raise UmleitungFehler(f"„{z}“ ist keine gültige Rufnummer.")
    if not anschluss["abgehend"]:
        raise UmleitungFehler(f"Anschluss {anschluss['nummer']} hat keine Rufnummer nach draußen, die Umleitung dorthin geht nicht.")
    if anschluss["abgehend"] == e:
        raise UmleitungFehler("Ein Anschluss kann nicht auf sich selbst umleiten.")
    return e


def pruefen(d: waehlplan.Daten, anschluss: dict, b: dict) -> dict:
    try:
        sek = int(b.get("sekunden") or SEKUNDEN)
    except (TypeError, ValueError):
        sek = 0
    if not 5 <= sek <= 120:
        raise UmleitungFehler("Klingeln vor der Umleitung: 5 bis 120 Sekunden.")
    return {**{art: ziel_pruefen(d, anschluss, b.get(art, "")) for art in ARTEN}, "sekunden": sek}


class Umleitungen:
    """Speichern für Oberfläche und Telefon, Mithörer am gemeinsamen AMI-Strom für die Stern-Codes"""

    def __init__(self, an):
        self.an, self.db = an, an.db
        self.geaendert = None           # (nummer): Stand an die Displays der Cisco-Telefone (register)

    def anschluss(self, d: waehlplan.Daten, nr: str) -> dict:
        a = next((a for a in d.anschluesse if a["nummer"] == nr), None)
        if a is None:
            raise UmleitungFehler("Anschluss unbekannt.")
        return a

    def stand(self, nr: str) -> dict:
        u = dokument(self.db, DOK).get(nr) or {}
        return {**{art: str(u.get(art) or "") for art in ARTEN}, "sekunden": int(u.get("sekunden") or SEKUNDEN)}

    def setzen(self, nr: str, neu: dict) -> dict:
        """neu: nur die Felder, die sich ändern"""
        with self.an.lock:
            d = self.an.daten()
            a = self.anschluss(d, nr)
            alle, alt = dokument(self.db, DOK), self.stand(nr)
            neu, eintrag = dict(neu), None
            for art in ARTEN:
                z = str(neu.get(art) or "").strip()
                ki = z.lower() == "ki" or bool(d.ki_nummer) and re.sub(r"[\s/().-]", "", z) == d.ki_nummer
                if ki and alt[art] != "ki":
                    if not d.ki:
                        raise UmleitungFehler("Der KI-Assistent ist ausgeschaltet.")
                    neu[art] = "assistenz"
                if (ki or z.lower() == "assistenz") and neu[art] != alt[art] and (e := assistenz.einschalten(d, nr, ki)):
                    eintrag, d = e, dataclasses.replace(d, assistenz={**d.assistenz, nr: e})
            # Unveränderte Ziele nicht erneut prüfen: Ein inzwischen ungültiges (wirkungslos) sperrte sonst die übrigen
            geprueft = pruefen(d, a, {k: v for k, v in {**alt, **neu}.items() if k == "sekunden" or v != alt[k]})
            u = {k: geprueft[k] if k == "sekunden" or str(neu.get(k, alt[k]) or "") != alt[k] else alt[k] for k in (*ARTEN, "sekunden")}
            if any(u[art] for art in ARTEN) or u["sekunden"] != SEKUNDEN:     # die Zeit bleibt, auch wenn alles aus ist
                alle[nr] = u
            else:
                alle.pop(nr, None)
            self.db.put(DOK, alle)
            if eintrag:
                self.an.assistenz.eintrag_setzen(nr, eintrag)
            self.an.schreiben()
        if self.geaendert and alt["immer"] != u["immer"]:
            threading.Thread(target=self.geaendert, args=(nr,), daemon=True, name="umleitung-anzeige").start()
        return self.stand(nr)

    # ---------- Apps (/client/v1/umleitung, phoneapp.py): immer und nach Zeit ----------

    def _app_anschluss(self, d: waehlplan.Daten, ext: str) -> dict:
        a = next((a for a in d.anschluesse if normal(a["nummer"]) == normal(ext)), None)
        if a is None:
            raise UmleitungFehler("Anschluss unbekannt.")
        return a

    def app_stand(self, ext: str) -> dict:
        """Ziele, Namen interner Ziele, Sekunden und was sich auswählen lässt"""
        d = self.an.daten()
        nr = self._app_anschluss(d, ext)["nummer"]
        u, namen = self.stand(nr), interne_ziele(d)
        return {"immer": u["immer"], "immer_name": namen.get(u["immer"], ""), "keine": u["keine"],
                "keine_name": namen.get(u["keine"], ""), "sekunden": u["sekunden"], "ki": bool(d.ki),
                "voicemail": any(p["nummer"] == nr and p["eingeschaltet"] for p in d.postfaecher),
                "assistenz": assistenz.moeglich(d, nr), "assistenten": self.an.assistenz.liste(d, nr)}

    def app_setzen(self, ext: str, neu: dict) -> None:
        nr = self._app_anschluss(self.an.daten(), ext)["nummer"]
        for feld, an in (("assistent_an", True), ("assistent_aus", False)):
            if feld in neu:
                self.an.assistenz.schalten(nr, neu[feld].strip(), an)
        if rest := {k: v if k == "sekunden" else v.strip()[:40] for k, v in neu.items() if not k.startswith("assistent_")}:
            self.setzen(nr, rest)

    def recht_setzen(self, nr: str, stufe: str) -> None:
        if stufe not in STUFEN:
            raise UmleitungFehler("Unbekannte Wahlberechtigung.")
        with self.an.lock:
            self.anschluss(self.an.daten(), nr)
            alle = dokument(self.db, RECHTE)
            alle.pop(nr, None)
            if stufe:
                alle[nr] = stufe
            self.db.put(RECHTE, alle)
            self.an.schreiben()

    def entfernen(self, nr: str) -> None:
        """Der Anschluss oder die Gruppe ist gelöscht: eigene Einträge und Umleitungen dorthin"""
        alle = {n: {k: "" if k in ARTEN and z == nr else z for k, z in u.items()}
                for n, u in dokument(self.db, DOK).items() if n != nr and isinstance(u, dict)}
        self.db.put(DOK, {n: u for n, u in alle.items() if any(u.get(art) for art in ARTEN) or (u.get("sekunden") or SEKUNDEN) != SEKUNDEN})
        self.db.put(RECHTE, {n: s for n, s in dokument(self.db, RECHTE).items() if n != nr})

    # ---------- Stern-Codes ----------

    def handle(self, event: dict) -> None:
        """UserEvent Umleitung aus [umleitung-setzen]; der Wählplan wartet auf UMOK. Eigener Faden: schreiben() spricht mit Asterisk."""
        if event.get("Event") == "UserEvent" and event.get("UserEvent") == "Umleitung" and event.get("Art") in ARTEN:
            threading.Thread(target=self._vom_telefon, args=(event,), daemon=True, name="umleitung").start()

    def _vom_telefon(self, e: dict) -> None:
        nr, art, ziel = e.get("Nummer", ""), e["Art"], e.get("Ziel", "")
        try:
            d = self.an.daten()
            if d.amt and ziel not in interne_ziele(d) and ziel != d.ki_nummer:      # am Telefon gewählt: mit Amtsholung wie jeder Anruf
                a = self.anschluss(d, nr)
                ort = next((s["vorwahl"] for s in d.standorte if s["id"] == a["standort"]), "")
                kurz = waehlplan.ohne_amt(ziel, ort)
                # kurze Ortsnummer (0 2345): gleich mit Vorwahl, sonst gälte sie als interne Nummer. 110/112 lehnt setzen ab
                ziel = kurz if kurz == ziel or kurz in ("110", "112") else waehlplan.e164(kurz, ort) or kurz
            self.setzen(nr, {art: ziel})
            ok = "1"
            print(f"Rufumleitung: {nr} am Telefon geändert ({ARTEN[art]}: {'an' if ziel else 'aus'})", flush=True)
        except Exception as x:  # noqa: BLE001   das Telefon hört die Fehleransage
            ok = "0"
            print(f"Rufumleitung: {nr} am Telefon abgelehnt ({x})", flush=True)
            if self.geaendert and art == "immer":       # das Display zeigt sonst evtl. ein Ziel, das nicht gilt
                threading.Thread(target=self.geaendert, args=(nr,), daemon=True, name="umleitung-anzeige").start()
        self.an.ami.run({"Action": "Setvar", "Channel": e.get("Channel", ""), "Variable": "UMOK", "Value": ok})


def register(app, an) -> Umleitungen:
    um = Umleitungen(an)
    app.config["UMLEITUNG"] = um
    um.geaendert = lambda nr: app.config["CISCO"]["umleitung_zeigen"](nummer=nr) if "CISCO" in app.config else None

    def eintrag(a: dict) -> dict:
        return {"nummer": a["nummer"], "name": a["name"], "abgehend": a["abgehend"], **um.stand(a["nummer"])}

    def ziele(d) -> list[dict]:
        return [{"nummer": n, "name": x} for n, x in interne_ziele(d).items()]

    def assistenzen(d) -> list[str]:
        return [a["nummer"] for a in d.anschluesse if assistenz.moeglich(d, a["nummer"])]

    def faecher(d) -> list[str]:
        return [p["nummer"] for p in d.postfaecher if p["eingeschaltet"]]

    def koerper() -> dict:
        b = request.get_json(force=True, silent=True)
        if not isinstance(b, dict):
            raise UmleitungFehler("Ungültige Anfrage.")
        return b

    @app.errorhandler(UmleitungFehler)
    def u_fehler(e):
        return jsonify(ok=False, error=str(e)), 400

    @app.get("/static/umleitung.js")
    def u_js():
        return send_file(BASE / "static" / "umleitung.js", mimetype="text/javascript", max_age=0)

    @app.get("/api/umleitung")
    def u_liste():
        d, rechte = an.daten(), dokument(an.db, RECHTE)
        return jsonify(ok=True, anschluesse=[{**eintrag(a), "recht": rechte.get(a["nummer"], "")} for a in d.anschluesse],
                       stufen=STUFEN, ziele=ziele(d), postfaecher=faecher(d), ki=d.ki, assistenz=assistenzen(d))

    @app.put("/api/umleitung/<nr>")
    def u_setzen(nr):
        b = koerper()
        stand = um.setzen(nr, {k: b[k] for k in (*ARTEN, "sekunden") if k in b})
        if "recht" in b:
            um.recht_setzen(nr, str(b["recht"] or ""))
            if app.config.get("SIP_ALIASES"):
                app.config["SIP_ALIASES"]()     # „Nur intern“ gilt auch für Adressen draußen (sip-aliases "@i", Kamailio)
        return jsonify(ok=True, warnung=an.meldung, **stand)

    # Benutzerseite: nur eigene Nummern, das Recht im Pfad prüft portal.guard

    @app.get("/api/umleitung/mein")
    def u_mein():
        f = (app.config.get("AUTH") or {}).get("whoami")
        u = (f() if f else None) or {}
        users = (an.db.get("telrise-users", {}) or {}).get("users", {})
        mein = {normal(n) for n in (users.get(u.get("key", ""), {}) or {}).get("numbers", [])} - {""}
        d = an.daten()
        return jsonify(ok=True, anschluesse=[eintrag(a) for a in d.anschluesse if normal(a["nummer"]) in mein],
                       ziele=ziele(d), postfaecher=faecher(d), ki=d.ki, assistenz=assistenzen(d))

    @app.put("/api/umleitung/mein/<nr>")
    def u_mein_setzen(nr):
        b = koerper()
        return jsonify(ok=True, **um.setzen(nr, {k: b[k] for k in (*ARTEN, "sekunden") if k in b}))

    return um
