"""BLF-Tasten der Cisco 8845/88xx ohne CME: Das Telefon abonniert je Taste die Nummer (SUBSCRIBE Event: presence, über
Kamailio route BLF_ABO mit X-Telrise-Geraet) und bekommt den Zustand aus der Besetztanzeige (praesenz.py) als NOTIFY.

Format wie bei der CME (tests/daten/cme-presence), Klingeln als <ce:alerting/> wie bei usecallmanager.nz. Unsichtbare und
unbekannte Anschlüsse erscheinen als nicht erreichbar (Closed), ein Termin zählt als frei: Die Taste kennt nur
frei, klingelt, belegt und unbekannt. Verwaltung der Abos, Datei und Versand: cisco_dialog.Abos, sharedline.Agent."""

from __future__ import annotations

from typing import Callable
from xml.sax.saxutils import escape

from cisco_dialog import Abo, Abos

KOPF = ('<?xml version="1.0" encoding="UTF-8"?>\n<presence xmlns="urn:ietf:params:xml:ns:pidf" entity="sip:%s" '
        'xmlns:e="urn:ietf:params:xml:ns:pidf:status:rpid" xmlns:ce="urn:cisco:params:xml:ns:pidf:rpid" '
        'xmlns:dm="urn:ietf:params:xml:ns:pidf:data-model">\n')
NACHSENDEN_NACH = 2.0     # Sekunden ohne 2xx auf ein NOTIFY: mit dem jetzigen Zustand neu senden
NACHSENDEN_HOECHSTENS = 3
AKTIV = {"spricht": "<e:on-the-phone/>", "gehalten": "<e:on-the-phone/>", "klingelt": "<ce:alerting/>"}


def zustand(wert: str) -> str:
    """Zustand der Besetztanzeige -> was die Taste zeigen kann"""
    return {"spricht": "spricht", "gehalten": "spricht", "klingelt": "klingelt", "frei": "frei", "termin": "frei"}.get(wert, "unbekannt")


def pidf(nummer: str, domain: str, z: str) -> str:
    basic = "Closed" if z == "unbekannt" else "Open"
    akt = f"<e:activities>{AKTIV[z]}</e:activities>" if z in AKTIV else ""
    return (KOPF % escape(f"{nummer}@{domain}", {'"': "&quot;"}) +
            f"<dm:person><status><basic>{basic}</basic></status>{akt}</dm:person>\n"
            f'<tuple id="cisco-cme"><status><basic>{basic}</basic>{akt}</status></tuple>\n</presence>\n')


class BlfAbos(Abos):
    EVENT, TYP = "presence", "application/pidf+xml"

    def __init__(self, nummer_von: Callable[[str], str], host: str, port: int, domain: str, datei=None, **mehr):
        self.praesenz = None                     # praesenz.Praesenz, setzt sharedline.register
        self.gemeldet: dict[tuple, str] = {}     # Abo -> zuletzt gesendeter Zustand
        self.offen: dict[tuple, tuple[int, float, int]] = {}   # Abo -> (CSeq, Zeit, Versuche) ohne Bestätigung
        super().__init__(nummer_von, host, port, domain, datei=datei, **mehr)

    def _darf(self, geraet: str, nummer: str) -> bool:
        """Jeder Anschluss der Anlage, der nicht verborgen ist"""
        pz = self.praesenz
        return pz is not None and bool(str(self.nummer_von(geraet) or "").strip()) and pz.abonnierbar(nummer)

    def _jetzt(self, abo: Abo) -> str:
        return zustand(self.praesenz.zustand(abo.nummer)[0]) if self.praesenz else "unbekannt"

    def _body(self, abo: Abo, gespraeche, ende, voll) -> str:
        z = self.gemeldet[abo.schluessel] = self._jetzt(abo)
        _, _, versuche = self.offen.get(abo.schluessel, (0, 0.0, 0))
        self.offen[abo.schluessel] = (abo.cseq + 1, self.uhr(), versuche + 1)    # _notify zählt CSeq danach hoch
        return pidf(abo.nummer, self.domain, z)

    def bestaetigt(self, call_id: str, cseq: int, code: str) -> None:
        """Antwort des Telefons auf ein NOTIFY: 2xx auf das letzte gesendete -> nichts mehr nachsenden"""
        if not code.startswith("2"):
            return
        with self.lock:
            for k in [k for k, (c, _, _) in self.offen.items() if k[0] == call_id and c == cseq]:
                del self.offen[k]

    def nachsenden(self) -> list[tuple[tuple[str, int], str]]:
        """NOTIFYs ohne Bestätigung (über UDP verloren, von Kamailio verworfen) mit dem jetzigen Zustand neu senden;
        so bleibt keine Taste auf „klingelt“ stehen, wenn die Meldung „frei“ nicht ankam"""
        raus = []
        with self.lock:
            jetzt = self.uhr()
            for k in [k for k in self.offen if k not in self.abos]:
                del self.offen[k]
            for k, (_, zeit, versuche) in list(self.offen.items()):
                if jetzt - zeit < NACHSENDEN_NACH:
                    continue
                abo = self.abos[k]
                if versuche >= NACHSENDEN_HOECHSTENS or abo.ablauf <= jetzt:
                    del self.offen[k]
                    continue
                raus.append((abo.ziel, self._voll(abo)))
            if raus:
                self._speichern()
        return raus

    def geaendert(self) -> list[tuple[tuple[str, int], str]]:
        """Besetztanzeige hat sich geändert: NOTIFYs an alle Abos, deren Zustand jetzt ein anderer ist"""
        raus = []
        with self.lock:
            jetzt = self.uhr()
            self.gemeldet = {k: z for k, z in self.gemeldet.items() if k in self.abos}
            for k, abo in self.abos.items():
                if abo.ablauf > jetzt and self.gemeldet.get(k) != self._jetzt(abo):
                    self.offen.pop(k, None)     # neuer Zustand: Versuche von vorn
                    raus.append((abo.ziel, self._voll(abo)))
            if raus:
                self._speichern()
        return raus
