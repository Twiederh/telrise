"""
praesenz_ami.py - Gesprächszustand je Anschluss aus den Ereignissen von Asterisk (Besetztanzeige ohne CME)

Hört wie lampe.py am gemeinsamen AMI-Strom mit. Der Wählplan meldet je Kanal eines Anschlusses `UserEvent AnlageNr`
(Kennung = Uniqueid). Kanäle ohne Wählplan (Übernehmen mit Replaces) gehören über CallerIDNum zu einem Anschluss.
Nach jeder Verbindung gilt die Quelle erst, wenn `CoreShowChannels` den Bestand geliefert hat; bei Verlust der
Verbindung fallen alle Gespräche dieser Quelle weg, die Anschlüsse zeigen `unbekannt`.
Protokoll und Speicher kennen nur Nummer, Kennung und Zustand, nie Namen der Gegenseite.
"""

from __future__ import annotations

import threading

from praesenz import normal

QUELLE = "ami"
VERLOREN = "TelriseVerbindungVerloren"      # schickt ami.AMI, wenn die Verbindung endet


class PraesenzAmi:
    def __init__(self, praesenz, ami):
        self.praesenz, self.ami = praesenz, ami
        self.lock = threading.RLock()
        self.nummer: dict[str, str] = {}        # Uniqueid -> Anschluss
        self.zustand: dict[str, str] = {}       # Uniqueid -> klingelt | spricht | gehalten
        self.bestand: list[dict] | None = None  # CoreShowChannel-Ereignisse seit alle(), None = kein Abruf offen
        self.weg: set[str] = set()              # seit alle() aufgelegt, bis der Übernahme-Faden fertig ist
        self.uebernahme = False                 # Übernahme-Faden läuft: Aufgelegtes weiter merken
        self.gen = 0
        self._faden: threading.Thread | None = None

    # ---------- Zuordnung ----------

    def _anschluss(self, nr: str) -> bool:
        try:
            return normal(nr) in self.praesenz.anschluss_nummern()
        except Exception:  # noqa: BLE001   ohne Liste lieber nichts zuordnen
            return False

    def _melden(self, uid: str) -> None:
        nr, z = self.nummer.get(uid), self.zustand.get(uid)
        if nr and z:
            self.praesenz.gespraech(QUELLE, nr, uid, z)

    def _setzen(self, uid: str, z: str, nr_aus_anruferkennung: str = "") -> None:
        with self.lock:
            if uid in self.weg:
                return
            self.zustand[uid] = z
            if uid not in self.nummer and nr_aus_anruferkennung and z != "klingelt" \
                    and nr_aus_anruferkennung not in ("", "<unknown>") and self._anschluss(nr_aus_anruferkennung):
                self.nummer[uid] = normal(nr_aus_anruferkennung)
            self._melden(uid)

    # ---------- Ereignisse ----------

    def handle(self, event: dict) -> None:
        art, uid = event.get("Event"), event.get("Uniqueid", "")
        if art == VERLOREN:
            self._verloren()
        elif art == "UserEvent" and event.get("UserEvent") == "AnlageNr":
            nr = normal(event.get("Nummer", ""))
            if uid and nr:
                with self.lock:
                    if uid not in self.weg:
                        self.nummer[uid] = nr
                        self._melden(uid)
        elif art == "Newchannel" and uid and event.get("ChannelState") == "4":
            # Anrufer von einem Gerät: der Kanal entsteht schon im Zustand Ring (4), ohne späteres Newstate; er
            # gilt, solange er wählt oder klingelt, als „spricht“. Die Nummer kommt aus CallerIDNum, später
            # bestätigt sie AnlageNr.
            self._setzen(uid, "spricht", event.get("CallerIDNum", ""))
        elif art == "Newstate" and uid:
            z = {"5": "klingelt", "4": "spricht", "6": "spricht"}.get(event.get("ChannelState", ""))
            if z:
                self._setzen(uid, z, event.get("CallerIDNum", ""))
        elif art == "Hold" and uid:
            self._setzen(uid, "gehalten", event.get("CallerIDNum", ""))
        elif art == "Unhold" and uid:
            self._setzen(uid, "spricht", event.get("CallerIDNum", ""))
        elif art == "Hangup" and uid:
            with self.lock:
                bekannt = uid in self.nummer or uid in self.zustand
                self.nummer.pop(uid, None)
                self.zustand.pop(uid, None)
                if self.bestand is not None or self.uebernahme:
                    self.weg.add(uid)
                if bekannt:     # unter dem Lock: der Übernahme-Faden meldet nie hinter dem Auflegen
                    self.praesenz.gespraech(QUELLE, "", uid, None)
        elif art == "CoreShowChannel":
            with self.lock:
                if self.bestand is not None:
                    self.bestand.append(dict(event))
        elif art == "CoreShowChannelsComplete":
            with self.lock:
                liste, gen, self.bestand = self.bestand, self.gen, None
                self.uebernahme = liste is not None
            if liste is not None:
                # getvar blockiert; der Ereignis-Thread darf dafür nicht warten
                self._faden = threading.Thread(target=self._bestand_uebernehmen, args=(liste, gen), daemon=True,
                                               name="praesenz-bestand")
                self._faden.start()

    def _verloren(self) -> None:
        with self.lock:
            self.gen += 1
            self.bestand = None
            self.uebernahme = False
            self.nummer.clear()
            self.zustand.clear()
        self.praesenz.quelle_status(QUELLE, False)

    # ---------- Bestand ----------

    def alle(self) -> None:
        """Nach jeder Verbindung zu Asterisk: erst vergessen, dann den Bestand holen. Die Quelle gilt erst danach."""
        with self.lock:
            self.gen += 1
            self.bestand, self.weg, self.uebernahme = [], set(), False
            self.nummer.clear()
            self.zustand.clear()
        self.praesenz.quelle_status(QUELLE, False)
        try:
            r = self.ami.action("CoreShowChannels")
        except Exception as e:  # noqa: BLE001   Anrufe und Halten gehen vor
            print(f"Besetztanzeige: Bestand nicht abrufbar ({type(e).__name__})", flush=True)
            r = {}
        if r.get("Response") != "Success":
            with self.lock:
                self.bestand = None             # keine Auskunft: Quelle bleibt aus, bis die nächste Verbindung kommt
            print("Besetztanzeige: CoreShowChannels ohne Antwort (Zeitlimit 3 s oder keine Verbindung), "
                  "Anschlüsse bleiben unbekannt", flush=True)

    def _bestand_uebernehmen(self, liste: list[dict], gen: int) -> None:
        try:
            self._bestand_schleife(liste, gen)
        finally:
            with self.lock:
                if gen == self.gen:
                    self.uebernahme = False
                    self.weg.clear()

    def _bestand_schleife(self, liste: list[dict], gen: int) -> None:
        try:
            for e in liste:
                uid, kanal = e.get("Uniqueid", ""), e.get("Channel", "")
                z = {"5": "klingelt", "6": "spricht", "4": "spricht"}.get(e.get("ChannelState", ""))
                if not uid or not z:
                    continue
                with self.lock:
                    if gen != self.gen:
                        return
                    bekannt = uid in self.nummer
                nr = "" if bekannt else normal(self.ami.getvar(kanal, "ANLAGE_NR"))
                with self.lock:
                    if gen != self.gen:
                        return
                    if uid in self.weg:
                        continue
                    if nr and uid not in self.nummer:
                        self.nummer[uid] = nr
                    self.zustand.setdefault(uid, z)     # ein Ereignis seit alle() ist neuer als der Bestand
                    cid = e.get("CallerIDNum", "")
                    if uid not in self.nummer and z != "klingelt" and cid not in ("", "<unknown>") and self._anschluss(cid):
                        self.nummer[uid] = normal(cid)
                    self._melden(uid)
        except Exception as ex:  # noqa: BLE001
            print(f"Besetztanzeige: Bestand nicht übernommen ({type(ex).__name__})", flush=True)
            return
        with self.lock:
            if gen != self.gen:
                return
            self.praesenz.quelle_status(QUELLE, True)

    def warten(self, sek: float = 5.0) -> None:
        """Für Tests: auf die Übernahme des Bestands warten"""
        f = self._faden
        if f:
            f.join(sek)
