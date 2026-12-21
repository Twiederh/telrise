"""
aufnahme.py - laufende Aufnahmen im Betrieb ohne CME (Treiber für recording.register_anlage)

Asterisk zeichnet mit MixMonitor am Kanal der Leitung auf (Wählplan, Kontext aufnahme). Zu Beginn meldet er ein
UserEvent AufnahmeBeginn. Hier läuft die Buchführung dazu: welche Gespräche gerade aufgezeichnet werden, mit wem, und wann
die Aufnahme ein- und ausgeschaltet war. Nach dem Auflegen legt telrise <id>.info.json in den Eingang, dort liegt auch
<id>.fertig von Asterisk. Der Recorder wertet beides aus (recorder/README.md, „Betrieb ohne CME“). Ist telrise nicht
dabei, wertet er trotzdem aus, dann nur mit den Angaben aus .fertig.

Im Modus demand startet der Wählplan keine Aufnahme (UserEvent mit Modus demand, die Datei fehlt noch). Erst set(id, True)
startet sie über AMI. Im Modus always läuft sie ab dem Beginn und set(id, False) schaltet nur stumm.

Konferenzräume: Der Kontext [conf-<id>] meldet UserEvent AufnahmeRaum und beendet die Aufnahme der Leitung mit
StopMixMonitor, bevor der Anrufer den Raum betritt; sonst zeichnete MixMonitor am Kanal der Leitung die ganze Konferenz
auf, ohne Häkchen und ohne Ansage für die anderen. Räume mit „Aufzeichnen“ zeichnet die Brücke selbst auf. Hier wird die
Datei bis dahin abgeschlossen (info.json sofort), Ein/Aus ist danach abgelehnt. Kommt der Kanal ohne Wählplan in einen
Raum (ConfbridgeJoin, etwa nach einer Übergabe mit Rückfrage), beendet telrise die Aufnahme über AMI.

Befehl am Ende der Aufnahme: Der Wählplan nimmt BEFEHL als dritten Parameter von MixMonitor und setzt vorher die Variablen
AUFNAHME_ID, AUFNAHME_RICHTUNG, LEITUNG, AUFNAHME_INTERN und AUFNAHME_EXTERN (nur gefilterte Werte, ID aus [0-9a-f-],
Nummern aus [0-9+]). Asterisk setzt sie beim Start des Befehls ein; leere Werte bleiben durch die Anführungszeichen ein
Argument. befehl() setzt dieselben Werte für den Weg über AMI ein.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Callable

from recording import RE_ID, RecError

EINGANG_ASTERISK = "/var/spool/asterisk/aufnahme"      # so sieht Asterisk den Eingang
BEFEHL = ("/usr/local/bin/aufnahme-fertig '${AUFNAHME_ID}' '${AUFNAHME_RICHTUNG}' '${LEITUNG}' "
          "'${AUFNAHME_INTERN}' '${AUFNAHME_EXTERN}'")
RICHTUNGEN = ("in", "out", "conf")
KANAL_LEITUNG = "PJSIP/leitung-"
DATEI_ENDUNG = "sln16"


def optionen(rid: str) -> str:
    """Optionen von MixMonitor: nur verbunden (b), je Seite eine Datei. Asterisk 20.6 (Ubuntu 24.04) kennt die Option D
    (Stereo in einer Datei) nicht und schreibt ohne Meldung Mono. r = was von der Leitung kommt (extern), t = was zu ihr
    geht (intern). MixMonitor hält beide Dateien zeitgleich (füllt mit Stille auf). Ohne Dateinamen davor gibt es keine
    zusätzliche Mischung."""
    pfad = f"{EINGANG_ASTERISK}/{rid}"
    return f"br({pfad}-r.{DATEI_ENDUNG})t({pfad}-t.{DATEI_ENDUNG})"


def nummer(wert) -> str:
    return re.sub(r"[^0-9+]", "", str(wert or ""))[:40]


def befehl(rid: str, richtung: str, leitung, intern, extern) -> str:
    """BEFEHL mit konkreten Werten, für MixMonitor über AMI. Unzulässige Zeichen fallen weg."""
    rid = re.sub(r"[^0-9a-f-]", "", str(rid))
    richtung = richtung if richtung in RICHTUNGEN else ""
    werte = {"AUFNAHME_ID": rid, "AUFNAHME_RICHTUNG": richtung, "LEITUNG": nummer(leitung),
             "AUFNAHME_INTERN": nummer(intern), "AUFNAHME_EXTERN": nummer(extern)}
    return re.sub(r"\$\{(\w+)\}", lambda m: werte[m[1]], BEFEHL)


class Gespraech:
    def __init__(self, rid: str, kanal: str, richtung: str, leitung: str, intern: str, extern: str, modus: str, jetzt: float):
        self.id, self.kanal, self.richtung, self.leitung = rid, kanal, richtung, leitung
        self.intern, self.extern, self.modus = intern, extern, modus
        self.start = jetzt                      # Beginn des Gesprächs
        self.nullpunkt: float | None = jetzt if modus == "always" else None    # Beginn der Datei
        self.gestartet = modus == "always"      # läuft MixMonitor schon?
        self.recording = modus == "always"
        self.bruecke = ""                       # Brücke, in der der Kanal der Leitung gerade ist
        self.verbunden = False                  # war der Kanal schon in einer Brücke (Option b: Datei beginnt dort)
        self.raum = False                       # im Konferenzraum: Aufnahme beendet, info.json geschrieben
        self.events: list[list] = [[0.0, True]] if modus == "always" else []

    def numbers(self) -> list[str]:
        return [n for n in (self.intern, self.extern) if n]


class Aufnahmen:
    """Treiber für recording.register_anlage. ami: ami.AMI oder None (Demo, ohne Asterisk)."""

    def __init__(self, ami, db, cfgdir: Path, sprache, eingang: Path, recdir: Path,
                 leitungen: Callable[[], list], namen: Callable[[], dict] = lambda: {},
                 laden: Callable[[], None] = lambda: None, uhr: Callable[[], float] = time.time):
        self.ami, self.db, self.sprache, self.eingang, self.recdir = ami, db, sprache, Path(eingang), Path(recdir)
        self.ansage = Path(cfgdir) / "sounds" / "rec-notice.wav"
        self.leitungen_aus, self.namen, self.laden, self.uhr = leitungen, namen, laden, uhr
        self.lock = threading.RLock()
        self.gespraeche: dict[str, Gespraech] = {}
        self.bruecken: dict[str, dict[str, str]] = {}     # Brücke -> Kanal -> Rufnummer des Kanals

    # ---------- Treiber für recording.register_anlage ----------

    def status(self) -> dict:
        """Lebenszeichen des Recorders wie recording.Ablage.status, dazu die laufenden Gespräche von hier"""
        try:
            st = json.loads((self.recdir / ".status.json").read_text())
            st = st if isinstance(st, dict) else {}
        except (OSError, ValueError):
            st = {}
        st["online"] = bool(st) and time.time() - st.get("time", 0) < 90
        st["active"] = self.active()
        return st

    def active(self) -> list[dict]:
        with self.lock:
            return [{"id": g.id, "start": g.start, "streams": 2, "recording": g.recording, "mode": g.modus,
                     "numbers": g.numbers(), "events": [list(e) for e in g.events]} for g in self.gespraeche.values()]

    def set(self, rid: str, on: bool) -> None:
        with self.lock:
            g = self.gespraeche.get(rid)
            if g is None:
                raise RecError("Das Gespräch ist schon beendet.")
            if g.raum:
                raise RecError("Im Konferenzraum wird hier nicht aufgezeichnet (nur Räume mit „Aufzeichnen“).")
            if bool(on) == g.recording:
                return
            if not self.ami:
                raise RecError("Keine Verbindung zu Asterisk.")
            if on and not g.gestartet:
                r = self.ami.action("MixMonitor", Channel=g.kanal, File="", Options=optionen(g.id),
                                    Command=befehl(g.id, g.richtung, g.leitung, g.intern, g.extern))
                gestartet = True
            else:
                r = self.ami.action("MixMonitorMute", Channel=g.kanal, Direction="both", State="0" if on else "1")
                gestartet = g.gestartet
            if r.get("Response") != "Success":
                raise RecError("Asterisk hat den Befehl nicht ausgeführt" + (f" ({r['Message']})" if r.get("Message") else "") + ".")
            g.gestartet, g.recording = gestartet, bool(on)
            if g.nullpunkt is None and g.verbunden:
                g.nullpunkt = self.uhr()        # Datei beginnt mit dem Start, der Kanal ist schon verbunden
            if g.nullpunkt is None:
                return                          # sie beginnt erst mit dem Verbinden, dort steht der Zustand
            g.events.append([round(max(0.0, self.uhr() - g.nullpunkt), 1), g.recording])

    def leitungen(self) -> list[dict]:
        """Leitungen der Anlage; aktiv = wird aufgezeichnet"""
        gewaehlt = {int(x) for x in self.db.get("telrise-recording", {}).get("leitungen") or []}
        return [{"id": int(l["id"]), "name": l["name"], "aktiv": int(l["id"]) in gewaehlt} for l in self.leitungen_aus()]

    def notice(self, text: str, voice: str | None = None, speed: float | None = None) -> None:
        """Ansage vorlesen (wie die Ansagen der Menüs, mit Stimme und Tempo) nach sounds/rec-notice.wav"""
        t, voice, speed = self.sprache.eingabe({"text": text, "voice": voice, "speed": speed})
        wav = self.sprache.fuer_telefon(self.sprache.vorlesen(t, voice, speed))
        self.ansage.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.ansage.with_name(f".{self.ansage.name}.tmp")
        tmp.write_bytes(wav)
        tmp.chmod(0o644)
        tmp.replace(self.ansage)

    def notice_exists(self) -> bool:
        return self.ansage.exists()

    def apply(self, s: dict) -> None:
        """Nach dem Speichern der Einstellungen: Wählplan neu schreiben und laden (liest telrise-recording aus der Datenbank)"""
        self.laden()

    # ---------- Ereignisse aus Asterisk ----------

    def verbunden_neu(self) -> None:
        """Nach jeder Verbindung zu Asterisk: Was vorher lief, ist unbekannt. Der Recorder wertet es mit .fertig aus."""
        with self.lock:
            self.gespraeche.clear()
            self.bruecken.clear()

    def ereignis(self, e: dict) -> None:
        art = e.get("Event")
        if art == "UserEvent" and e.get("UserEvent") == "AufnahmeBeginn":
            self._beginn(e)
        elif art == "BridgeEnter":
            self._rein(e)
        elif art == "BridgeLeave":
            with self.lock:
                self._brueckenwechsel(e.get("BridgeUniqueid", ""), e.get("Channel", ""), weg=True)
        elif art == "Hangup":
            self._ende(e.get("Channel", ""))
        elif art == "UserEvent" and e.get("UserEvent") == "AufnahmeRaum":
            self._raum(e.get("Kanal", ""), stoppen=False)       # StopMixMonitor kommt aus dem Wählplan
        elif art == "ConfbridgeJoin":
            self._raum(e.get("Channel", ""), stoppen=True)

    def _raum(self, kanal: str, stoppen: bool) -> None:
        """Der Kanal der Leitung betritt einen Konferenzraum: Datei abschließen, danach nichts mehr aufzeichnen"""
        with self.lock:
            fertig = [g for g in self.gespraeche.values() if g.kanal == kanal and not g.raum]
            for g in fertig:
                g.raum = True
                g.recording = False         # kein Ereignis: Die Datei endet hier (sonst hieße sie „teilweise“)
        for g in fertig:
            if stoppen and g.gestartet and self.ami:
                r = self.ami.action("StopMixMonitor", Channel=g.kanal)
                if r.get("Response") != "Success":
                    print(f"Aufnahme {g.id}: StopMixMonitor im Raum gescheitert ({r.get('Message', '')})", flush=True)
            if g.gestartet and g.verbunden:
                self._info(g)

    def _beginn(self, e: dict) -> None:
        rid, kanal = e.get("ID", ""), e.get("Kanal", "")
        if not RE_ID.match(rid) or not kanal:
            return
        modus = "demand" if e.get("Modus") == "demand" else "always"
        richtung = e.get("Richtung") if e.get("Richtung") in RICHTUNGEN else ""
        g = Gespraech(rid, kanal, richtung, nummer(e.get("Leitung")), nummer(e.get("Intern")), nummer(e.get("Extern")),
                      modus, self.uhr())
        with self.lock:
            self.gespraeche[rid] = g
            bruecke = next((b for b, wer in self.bruecken.items() if kanal in wer), "")
        if bruecke:
            self._verbinden(g, bruecke)

    def _rein(self, e: dict) -> None:
        bruecke, kanal = e.get("BridgeUniqueid", ""), e.get("Channel", "")
        if not bruecke or not kanal:
            return
        with self.lock:
            self.bruecken.setdefault(bruecke, {})[kanal] = nummer(e.get("CallerIDNum"))
            eigene = [g for g in self.gespraeche.values() if g.kanal == kanal]
            andere = [g for g in self.gespraeche.values() if g.bruecke == bruecke and g.kanal != kanal]
        for g in eigene:
            self._verbinden(g, bruecke)
        for g in andere:
            self._gegenseite(g, [kanal])

    def _brueckenwechsel(self, bruecke: str, kanal: str, weg: bool) -> None:
        wer = self.bruecken.get(bruecke)
        if wer is not None and weg:
            wer.pop(kanal, None)
            if not wer:
                del self.bruecken[bruecke]
        for g in self.gespraeche.values():
            if g.kanal == kanal and g.bruecke == bruecke:
                g.bruecke = ""

    def _verbinden(self, g: Gespraech, bruecke: str) -> None:
        """Der Kanal der Leitung ist in einer Brücke: Dort beginnt die Datei (Option b), und bei eingehenden Gesprächen ist
        die Gegenseite der interne Teilnehmer."""
        with self.lock:
            g.bruecke, erster = bruecke, not g.verbunden
            g.verbunden = True
            if erster and g.gestartet:
                g.nullpunkt = self.uhr()
                g.events = [[0.0, g.recording]]
            anderen = [k for k in self.bruecken.get(bruecke, {}) if k != g.kanal]
        self._gegenseite(g, anderen)

    def _gegenseite(self, g: Gespraech, kanaele: list[str]) -> None:
        if g.richtung != "in" or g.raum:
            return
        for k in kanaele:
            if k.startswith(KANAL_LEITUNG):
                continue
            nr = nummer(self.ami.getvar(k, "ANLAGE_NR")) if self.ami else ""      # ohne Wählplan (Replaces): Anrufer
            with self.lock:
                nr = nr or self.bruecken.get(g.bruecke, {}).get(k, "")
                if nr:
                    g.intern = nr

    def _ende(self, kanal: str) -> None:
        with self.lock:
            for b in [b for b, wer in self.bruecken.items() if kanal in wer]:
                self._brueckenwechsel(b, kanal, weg=True)
            fertig = [g for g in self.gespraeche.values() if g.kanal == kanal]
            for g in fertig:
                del self.gespraeche[g.id]
        for g in fertig:
            # Datei nur, wenn MixMonitor lief und der Kanal verbunden war (Option b); nicht bei verpassten Anrufen,
            # Voicemail oder demand ohne Einschalten. Im Raum steht info.json schon da.
            if g.gestartet and g.verbunden and not g.raum:
                self._info(g)

    def _info(self, g: Gespraech) -> None:
        try:
            namen = self.namen()
            namen = namen if isinstance(namen, dict) else {}
        except Exception as ex:  # noqa: BLE001 – Datenbank; die Aufnahme soll trotzdem ausgewertet werden
            print(f"Aufnahme {g.id}: Namen nicht lesbar ({type(ex).__name__}: {ex})", flush=True)
            namen = {}
        parties = [{"number": n, "name": namen.get(n, "")} for n in g.numbers()]
        info = {"direction": g.richtung, "internal": g.intern, "external": g.extern, "parties": parties,
                "channels": [namen.get(g.intern) or g.intern or "Intern", g.extern or "Extern"],
                "events": g.events or [[0.0, True]], "start": round(g.nullpunkt or g.start, 1)}
        for k in ("direction", "internal", "external"):    # leer: der Recorder nimmt die Angaben aus .fertig
            if not info[k]:
                del info[k]
        try:
            self.eingang.mkdir(parents=True, exist_ok=True)
            tmp = self.eingang / f".{g.id}.info.json.tmp"
            tmp.write_text(json.dumps(info, ensure_ascii=False), encoding="utf-8")
            tmp.chmod(0o664)
            tmp.replace(self.eingang / f"{g.id}.info.json")
        except OSError as ex:
            print(f"Aufnahme {g.id}: info.json nicht geschrieben ({ex})", flush=True)


def eingang_pfad() -> Path:
    return Path(os.environ.get("AUFNAHME_EINGANG", "").strip() or "/data/aufnahme")
