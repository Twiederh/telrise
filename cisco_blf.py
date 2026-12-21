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
        super().__init__(nummer_von, host, port, domain, datei=datei, **mehr)

    def _darf(self, geraet: str, nummer: str) -> bool:
        """Jeder Anschluss der Anlage, der nicht verborgen ist"""
        pz = self.praesenz
        return pz is not None and bool(str(self.nummer_von(geraet) or "").strip()) and pz.abonnierbar(nummer)

    def _jetzt(self, abo: Abo) -> str:
        return zustand(self.praesenz.zustand(abo.nummer)[0]) if self.praesenz else "unbekannt"

    def _body(self, abo: Abo, gespraeche, ende, voll) -> str:
        z = self.gemeldet[abo.schluessel] = self._jetzt(abo)
        return pidf(abo.nummer, self.domain, z)

    def geaendert(self) -> list[tuple[tuple[str, int], str]]:
        """Besetztanzeige hat sich geändert: NOTIFYs an alle Abos, deren Zustand jetzt ein anderer ist"""
        raus = []
        with self.lock:
            jetzt = self.uhr()
            self.gemeldet = {k: z for k, z in self.gemeldet.items() if k in self.abos}
            for k, abo in self.abos.items():
                if abo.ablauf > jetzt and self.gemeldet.get(k) != self._jetzt(abo):
                    raus.append((abo.ziel, self._voll(abo)))
            if raus:
                self._speichern()
        return raus
