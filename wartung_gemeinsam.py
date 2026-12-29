"""Zeitplan für Sicherung (SMB) und automatische Updates, gemeinsam für beide Server der Redundanz.

Die Einstellungen stehen im DB-Dokument „wartung“ (Kennwort der Freigabe und Kennwort für Sicherungen verschlüsselt,
geheim.Geheim). Die Datenbank
spiegelt der Server in Bereitschaft ohnehin (redundanz.py); jeder Server gibt sie an seinen eigenen Dienste-Agenten
weiter (PUT /wartung), der danach arbeitet. Der Stand („Zuletzt“) bleibt je Server und wird beim anderen abgefragt.

Gibt es das Dokument noch nicht, übernimmt der aktive Server einmal die Einstellungen seines Agenten. Das Kennwort gibt
der Agent nie heraus: Es bleibt dann nur dort gespeichert, bis es neu eingegeben wird („kennwort_lokal“)."""
from __future__ import annotations

import threading
import time

import wartung

NAME = "wartung"
GEHEIME = ("kennwort", "archiv_kennwort")      # verschlüsselt im Dokument, im Klartext nur an den Agenten
ANLAUF, TAKT = 10, 60


class Gemeinsam:
    def __init__(self, an, agent):
        self.an, self.agent = an, agent
        self.lock = threading.Lock()
        self._fehler = ""
        if self.red:
            self.red.wartung_stand = lambda: self.agent.aufruf("GET", "/wartung", zeitlimit=2).get("stand", {})

    @property
    def red(self):
        return getattr(self.an, "redundanz", None)

    def _dokument(self) -> dict | None:
        d = self.an.db.get(NAME, None)
        return d if isinstance(d, dict) and isinstance(d.get("sicherung"), dict) else None

    def _senden(self, d: dict) -> dict:
        """An den Agenten; er ändert nur etwas, wenn es abweicht. Ohne bekanntes Kennwort bleibt seines."""
        s = dict(d["sicherung"])
        for feld in GEHEIME:
            geheim = s.pop(feld, None)
            if geheim == "":
                s[feld + "_loeschen"] = True
            elif geheim:
                klar = self.an.geheim.auf(geheim.encode())
                if klar:
                    s[feld] = klar
        return self.agent.aufruf("PUT", "/wartung", {"sicherung": s, "update": d.get("update") or {}})

    def _aus_agent(self, j: dict) -> dict:
        s = {k: v for k, v in j["sicherung"].items() if not k.endswith("kennwort_gesetzt")}
        for feld in GEHEIME:
            if not j["sicherung"].get(feld + "_gesetzt"):
                s[feld] = ""
        return {"sicherung": s, "update": j["update"]}

    def abgleichen(self) -> None:
        with self.lock:
            d = self._dokument()
            if d is not None:
                self._senden(d)
            elif not (self.red and self.red.gesperrt):
                self.an.db.put(NAME, self._aus_agent(self.agent.aufruf("GET", "/wartung")))

    def setzen(self, neu: dict) -> dict:
        """ValueError: Angaben ungültig"""
        if not isinstance(neu, dict):
            raise ValueError("Ungültige Angaben")
        with self.lock:
            alt = self._dokument() or self._aus_agent(self.agent.aufruf("GET", "/wartung"))
            geheim = {feld: alt["sicherung"].pop(feld, None) for feld in GEHEIME}
            d = wartung.pruefen(neu, alt)
            for feld in GEHEIME:
                klar = d["sicherung"].pop(feld, "")
                if klar:
                    geheim[feld] = self.an.geheim.zu(klar).decode()
                elif (neu.get("sicherung") or {}).get(feld + "_loeschen"):
                    geheim[feld] = ""
                if geheim[feld] is not None:
                    d["sicherung"][feld] = geheim[feld]
            j = self._senden(d)              # erst der Agent: Nimmt er es nicht an, wird nichts gespeichert
            self.an.db.put(NAME, d)
        return self._ansicht(j, d)

    def lesen(self) -> dict:
        return self._ansicht(self.agent.aufruf("GET", "/wartung"), self._dokument())

    def _ansicht(self, j: dict, d: dict | None) -> dict:
        aus = dict(j)
        if d:                                # der Agent bekommt eine Änderung evtl. erst beim nächsten Abgleich
            s = {k: v for k, v in d["sicherung"].items() if k not in GEHEIME}
            aus["sicherung"] = {**j["sicherung"], **s}
            for feld in GEHEIME:             # „gesetzt“ nach dem Dokument, auch wenn der Agent es noch nicht hat
                if feld in d["sicherung"]:
                    aus["sicherung"][feld + "_gesetzt"] = bool(d["sicherung"][feld])
            aus["update"] = {**j["update"], **(d.get("update") or {})}
        red = self.red
        if not red or not red.gekoppelt:
            return aus
        hier, dort = red.namen()
        aus["gemeinsam"] = {"hier": hier, "dort": dort, "stand": self._stand_dort(red),
                            "gesperrt": red.sperrtext() if red.gesperrt else "",
                            "kennwort_lokal": bool(aus["sicherung"].get("kennwort_gesetzt"))
                            and "kennwort" not in ((d or {}).get("sicherung") or {})}
        return aus

    @staticmethod
    def _stand_dort(red) -> dict | None:
        """None: antwortet nicht oder hat noch eine ältere Version"""
        if red.partner_fehler:
            return None
        try:
            return red.rufen("wartung", zeitlimit=3)[0].get("stand")
        except Exception:  # noqa: BLE001 – nur Anzeige
            return None

    def schleife(self) -> None:
        time.sleep(ANLAUF)
        while True:
            try:
                self.abgleichen()
                self._fehler = ""
            except Exception as e:  # noqa: BLE001 – Agent startet gerade, Datenbank gesperrt …
                if (text := f"{type(e).__name__}: {e}") != self._fehler:
                    self._fehler = text
                    print(f"Wartung: Zeitplan nicht an den Agenten übergeben ({text})", flush=True)
            time.sleep(TAKT)


def starten(g: Gemeinsam) -> None:
    threading.Thread(target=g.schleife, name="wartung-gemeinsam", daemon=True).start()
