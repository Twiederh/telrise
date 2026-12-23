"""
halten.py - gehaltene Gespräche aus Asterisk, für alle Geräte gleich und ohne Zutun der App

Beim Halten steht sofort der haltende Kanal in held/<nummer> (AstDB), damit *8 das Gespräch holen kann. Erst wenn es
nach WARTEN Sekunden noch gehalten wird, bekommen die anderen Geräte der Nummer die Mitteilung „Übernehmen“. So bleibt
es beim Makeln und kurzen Rückfragen still.

Die Tischtelefone haben keine solche Mitteilung. Sie klingeln stattdessen kurz („Gehalten: …“ von *8), und wer abhebt,
hat das Gespräch (Kontext hinweis-ruf). Ist das abgeschaltet, bekommen sie nur eine SIP-Nachricht.
"""

from __future__ import annotations

import os
import re
import secrets
import threading
import time
from dataclasses import dataclass
from typing import Callable

import sprachen
from lampe import Lampe
from waehlplan import text

KANAL = "PJSIP/kamailio-"       # nur Geräte, nicht die Leitungen
WARTEN = 3.0
RUFDAUER = 10.0
STUMM_NACH = float(os.environ.get("STUMM_NACH", "300"))     # s, in denen niemand im Gespräch Ton schickt: auflegen
STUMM_GEHALTEN = max(3600.0, STUMM_NACH)                    # gehaltene Gespräche
FAX = {"ReceiveFAX", "SendFAX"}                             # T.38 läuft ohne RTP


@dataclass
class Gehalten:
    nummer: str
    kanal: str
    dlg: dict
    faellig: float
    gemeldet: bool = False


@dataclass
class Ruf:
    """Hinweis-Anruf an die Tischtelefone"""
    g: Gehalten
    beginn: float
    ende: bool = False


def bekannt(wert: str) -> str:
    return "" if wert == "<unknown>" else wert


class AmtSperre:
    """Sind zwei Leitungen allein miteinander verbunden, telefoniert niemand mehr von hier, aber es kostet weiter (Verbinden
    per REFER, Übernehmen oder *8). Dann werden beide aufgelegt."""
    LEITUNG = "PJSIP/leitung-"

    def __init__(self, ami):
        self.ami = ami
        self.bruecken: dict[str, set[str]] = {}
        self.umgeleitet: set[str] = set()       # Anrufer von draußen, die eine Rufumleitung wieder hinausschickt: gewollt

    def handle(self, event: dict) -> None:
        art, kanal, br = event.get("Event"), event.get("Channel", ""), event.get("BridgeUniqueid", "")
        if art == "UserEvent" and event.get("UserEvent") == "UmleitungExtern":
            self.umgeleitet.add(kanal)
            return
        if event.get("BridgeCreator") == "ConfBridge":      # Konferenz: Anrufer von draußen dürfen dort unter sich sein
            return
        if art == "BridgeEnter":
            self.bruecken.setdefault(br, set()).add(kanal)
            betroffen = [br]
        elif art in ("BridgeLeave", "Hangup"):
            betroffen = [b for b, wer in self.bruecken.items() if kanal in wer]
            for b in betroffen:
                self.bruecken[b].discard(kanal)
                if not self.bruecken[b]:
                    del self.bruecken[b]
            if art == "Hangup":
                self.umgeleitet.discard(kanal)
        else:
            return
        for b in betroffen:
            wer = self.bruecken.get(b, set())
            if len(wer) > 1 and all(k.startswith(self.LEITUNG) for k in wer) and not wer & self.umgeleitet:
                print(f"Anlage: zwei Leitungen ohne eigenen Teilnehmer getrennt ({', '.join(sorted(wer))})", flush=True)
                for k in sorted(wer):
                    self.ami.action("Hangup", Channel=k, Cause="16")


class Stumm:
    """Gespräche, in denen kein Gerät und keine Leitung mehr Ton schickt: Beide Telefone sind weg (Strom, Netz), ohne
    aufzulegen. Asterisk behielte sie für immer samt ihren Sprachports, nach 45 davon lehnt die Anlage jeden Anruf ab.
    Solange einer Ton schickt, bleibt das Gespräch: Stumm geschaltete Telefone und Jigasi schicken womöglich nichts,
    deshalb nicht rtp_timeout je Kanal."""

    def __init__(self, ami, gehalten: Callable[[], set[str]] = lambda: set(), uhr: Callable = time.monotonic):
        self.ami, self.gehalten, self.uhr = ami, gehalten, uhr
        self.pakete: dict[str, tuple[str, float]] = {}      # Kanal -> empfangene Pakete, seit wann unverändert

    def pruefen(self) -> None:
        """regelmäßig aufrufen"""
        ausgabe = self.ami.action("Command", Command="core show channels concise").get("Output")
        if ausgabe is None:
            return                                          # keine Verbindung: Stand behalten
        gruppen: list[tuple[set[str], list[tuple[str, str, str]]]] = []     # gemeinsame Kennungen, Kanäle
        for z in ausgabe.splitlines():
            f = z.strip().split("!")                        # Kanal!Kontext!Ext!Prio!Zustand!App!Daten!…!Brücke!Uniqueid
            if len(f) < 14:
                continue
            # verbunden über die Brücke (Konferenz) oder denselben Anruf (Local-Kanäle zwischen zwei Brücken)
            kennung = {x for x in (f[-2], self.ami.getvar(f[0], "CHANNEL(linkedid)")) if x and x != "(None)"} or {f[0]}
            dazu = [g for g in gruppen if g[0] & kennung]
            gruppen = [g for g in gruppen if not g[0] & kennung]
            gruppen.append((kennung.union(*(g[0] for g in dazu)), [k for g in dazu for k in g[1]] + [(f[0], f[4], f[5])]))
        jetzt, neu, haelt = self.uhr(), {}, self.gehalten()
        for _, kanaele in gruppen:
            sip = [k for k in kanaele if k[0].startswith("PJSIP/")]
            for name, _, _ in sip:
                n = self.ami.getvar(name, "CHANNEL(rtcp,rxcount)")
                alt = self.pakete.get(name)
                neu[name] = alt if alt and n and alt[0] == n else (n, jetzt)
            frist = STUMM_GEHALTEN if any(k[0] in haelt for k in sip) else STUMM_NACH
            if (not sip or any(zustand != "Up" for _, zustand, _ in sip) or any(app in FAX for _, _, app in kanaele)
                    or any(jetzt - neu[name][1] < frist for name, _, _ in sip)):
                continue
            print(f"Anlage: Gespräch ohne Ton seit {frist:.0f} s beendet ({', '.join(sorted(k[0] for k in sip))})", flush=True)
            for name, _, _ in sip:
                self.ami.action("Hangup", Channel=name, Cause="16")
        self.pakete = neu


class Halten:
    def __init__(self, ami, melden: Callable, domain: str, host: str, warten: float = WARTEN,
                 uhr: Callable = time.monotonic, klingeln: Callable[[], bool] = lambda: True, auch: Lampe | None = None,
                 ohne: Callable[[str], list[str]] = lambda nummer: []):
        self.ami, self.melden, self.domain, self.warten, self.uhr = ami, melden, domain, warten, uhr
        self.klingeln = klingeln                    # sollen die Tischtelefone klingeln? (Tab Anlage)
        self.ohne = ohne                            # Nummer -> Cisco-Telefone mit dialog-Abo, klingeln beim Hinweis nicht
        self.auch = auch                            # bekommt jedes Ereignis mit
        self.kamailio = f"{host}:5064"
        self.sperre = AmtSperre(ami)
        self.stumm = Stumm(ami, lambda: {g.kanal for g in list(self.liste)}, uhr)
        self.rufe: dict[str, Ruf] = {}              # Uniqueid des Kanals -> laufender Hinweis-Anruf
        self.lock = threading.RLock()
        self.liste: list[Gehalten] = []             # das zuletzt gehaltene am Ende
        self.geraet: dict[str, str] = {}            # Call-ID -> Gerät, das laut eigener Meldung hält

    # ---------- Ereignisse ----------

    def handle(self, event: dict) -> None:
        self.sperre.handle(event)
        if self.auch:
            self.auch.handle(event)
        art, kanal = event.get("Event"), event.get("Channel", "")
        if not kanal.startswith(KANAL):
            return
        if art == "UserEvent" and event.get("UserEvent") == "Konferenz":
            threading.Thread(target=self._konferenz, args=(kanal, event.get("Nummer", "")), daemon=True, name="konferenz").start()
            return
        if art == "Hold":
            self._hold(event, kanal)
        elif art in ("Unhold", "Hangup"):
            with self.lock:
                weg = [g for g in self.liste if g.kanal == kanal]
                self.liste = [g for g in self.liste if g.kanal != kanal]
            for g in weg:
                self._speichern(g.nummer)
                self._ruf_beenden(g.nummer)
                self._ende(g)

    def _hold(self, event: dict, kanal: str) -> None:
        if any(g.kanal == kanal for g in self.liste):
            return
        # nach einem Übernehmen mit Replaces lief kein Wählplan, dann steht die Nummer nur als Anrufer im Kanal
        nummer = self.ami.getvar(kanal, "ANLAGE_NR") or event.get("CallerIDNum", "")
        if not bekannt(nummer) or not self.ami.getvar(kanal, "BRIDGEPEER"):
            return
        # Für Replaces erwartet Asterisk im to-tag sein eigenes Tag. Die Apps setzen dort localTag ein.
        dlg = {"call_id": self.ami.getvar(kanal, "CHANNEL(pjsip,call-id)"),
               "local_tag": self.ami.getvar(kanal, "CHANNEL(pjsip,local_tag)"),
               "remote_tag": self.ami.getvar(kanal, "CHANNEL(pjsip,remote_tag)"),
               "remote_uri": f"sip:{bekannt(event.get('ConnectedLineNum', '')) or 'anonymous'}@{self.domain}",
               "remote_name": bekannt(event.get("ConnectedLineName", ""))}
        with self.lock:
            self.liste.append(Gehalten(nummer, kanal, dlg, self.uhr() + self.warten))
        self._speichern(nummer)
        self._ruf_beenden(nummer)                   # gilt dem älteren, holen lässt sich jetzt das neue

    def _konferenz(self, kanal: str, nummer: str) -> None:
        """*3: Gegenseiten aller gehaltenen Gespräche der Nummer in den Raum adhoc-<nummer> (Kontext konferenz-adhoc). Der
        Anrufer wartet auf KONFOK und kommt dann dazu. Seine alten Verbindungen enden von selbst, sobald die Gegenseite
        weg ist; hält er schon eine Konferenz, legt telrise diese alte Verbindung auf, wenn er mit der neuen darin ist."""
        with self.lock:
            dran = [g for g in self.liste if g.nummer == nummer and g.kanal != kanal]
        dabei, alte = 0, []
        for g in dran:
            if self.ami.getvar(g.kanal, "KONFRAUM") == nummer:
                alte.append(g.kanal)
                continue
            gegen = self.ami.getvar(g.kanal, "BRIDGEPEER")
            if not gegen or "," in gegen:
                continue
            r = self.ami.action("Redirect", Channel=gegen, Context="konferenz-adhoc", Exten=nummer, Priority="1")
            dabei += r.get("Response") == "Success"
        self.ami.action("Setvar", Channel=kanal, Variable="KONFOK", Value=str(dabei + len(alte)))
        print(f"Konferenz von {nummer}: {dabei} Gespräch(e) zusammengeschaltet", flush=True)
        if alte:
            time.sleep(1.5)
            for k in alte:
                self.ami.action("Hangup", Channel=k, Cause="16")

    def _speichern(self, nummer: str) -> None:
        kanal = next((g.kanal for g in reversed(self.liste) if g.nummer == nummer), "")
        if kanal:
            self.ami.dbput("held", nummer, kanal)
        else:
            self.ami.dbdel("held", nummer)

    def _ende(self, g: Gehalten) -> None:
        with self.lock:
            device = self.geraet.pop(g.dlg["call_id"], "")
            gemeldet = g.gemeldet
        if gemeldet:
            self.melden("end", g.nummer, {"call_id": g.dlg["call_id"]}, device, exclude=device)

    def verbunden(self) -> None:
        """Nach jeder Verbindung zu Asterisk: Was vorher gehalten wurde, ist unbekannt oder weg"""
        with self.lock:
            weg, self.liste = self.liste, []
            self.rufe.clear()
        self.sperre.bruecken.clear()
        self.ami.dbdeltree("held")
        for g in weg:
            self._ende(g)
        if self.auch:
            self.auch.alle()

    # ---------- Tischtelefone ----------

    def _hinweis(self, g: Gehalten) -> None:
        """Anruf oder SIP-Nachricht: Kamailio gibt beides an die Tischtelefone der Nummer weiter, nicht an die Apps und
        nicht an das Gerät, das laut X-Telrise-Call selbst hält. Ob ein Telefon die Nachricht anzeigt, entscheidet es."""
        nummer = g.dlg["remote_uri"].removeprefix("sip:").partition("@")[0]
        wer = g.dlg["remote_name"] or (nummer if nummer != "anonymous" else "Gespräch")
        if self.klingeln():
            return self._anrufen(g, wer)
        self.ami.action("MessageSend", Destination=f"pjsip:kamailio/sip:{g.nummer}@{self.kamailio}",
                        From=f"sip:*8@{self.domain}", Variable=f"X-Telrise-Call={g.dlg['call_id']}",
                        Body=f"{wer} wird gehalten. *8 zum Übernehmen")

    def _anrufen(self, g: Gehalten, wer: str) -> None:
        kennung = "hinweis-" + secrets.token_hex(8)
        with self.lock:
            if g not in self.liste:                 # inzwischen fortgesetzt
                return
            self.rufe[kennung] = Ruf(g, self.uhr())
        # Die Call-ID bestimmt das Gerät. Mit Zeichen, die hier eine Bedeutung haben, bleibt sie weg.
        call_id = g.dlg["call_id"] if re.fullmatch(r"[\w.@:+-]+", g.dlg["call_id"], re.A) else "unbekannt"
        variablen = f"ANLAGE_NR={g.nummer},HALTER={g.kanal},PJSIP_HEADER(add,X-Telrise-Call)={call_id}"
        # Cisco-Telefone mit Leitungsanzeige sehen das gehaltene Gespräch schon (Forts.): Kamailio lässt sie aus.
        # Namen nur aus Buchstaben und Ziffern, alles andere könnte Variablen oder Kopfzeilen einschleusen.
        try:
            ohne = [n for n in self.ohne(g.nummer) if re.fullmatch(r"[A-Za-z0-9]+", n or "", re.A)]
        except Exception as e:  # noqa: BLE001   dann klingeln sie eben wie bisher
            print(f"Halten: Leitungsanzeige unbekannt ({type(e).__name__})", flush=True)
            ohne = []
        if ohne:
            variablen += f",PJSIP_HEADER(add,X-Telrise-Ohne)={';'.join(ohne)}"
        # Der Timeout ist nur die Absicherung, faellig() beendet den Anruf vorher
        self.ami.action("Originate", Channel=f"PJSIP/{g.nummer}@kamailio", ChannelId=kennung, Async="true",
                        Context="hinweis-ruf", Exten="s", Priority="1", Timeout=str(int(RUFDAUER * 1000) + 5000),
                        CallerID=f'"{sprachen.text(sprachen.anlage(), "Gehalten: {0}", text(wer))}" <*8>',
                        Variable=variablen)

    def _ruf_beenden(self, nummer: str) -> None:
        with self.lock:
            for r in self.rufe.values():
                r.ende = r.ende or r.g.nummer == nummer
        self._rufe_pruefen()

    def _rufe_pruefen(self) -> None:
        """Fällige Hinweis-Anrufe beenden. Wer schon abgehoben hat, behält das Gespräch. Den Kanal gibt es erst kurz nach
        dem Originate, deshalb so lange wiederholen, bis er da ist."""
        with self.lock:
            dran = [(k, r) for k, r in self.rufe.items() if r.ende or self.uhr() - r.beginn >= RUFDAUER]
        for kennung, r in dran:
            zustand = self.ami.getvar(kennung, "CHANNEL(state)")
            if zustand and zustand != "Up":         # 26: woanders angenommen, dann gilt er nicht als verpasst
                self.ami.action("Hangup", Channel=kennung, Cause="26")
            if zustand or self.uhr() - r.beginn > RUFDAUER + 10:
                with self.lock:
                    self.rufe.pop(kennung, None)

    # ---------- von außen ----------

    def holder(self, call_id: str, device: str, held: bool) -> None:
        """Eine App sagt, dass sie selbst hält: Sie bekommt keine Mitteilung. Kann vor dem Ereignis kommen."""
        with self.lock:
            if held:
                self.geraet.pop(call_id, None)
                self.geraet[call_id] = device
                while len(self.geraet) > 200:       # Meldungen zu Gesprächen, die Asterisk nie gemeldet hat
                    self.geraet.pop(next(iter(self.geraet)))
            elif not any(g.dlg["call_id"] == call_id for g in self.liste):
                self.geraet.pop(call_id, None)

    def faellig(self) -> None:
        """regelmäßig aufrufen: Mitteilungen verschicken, deren Wartezeit um ist"""
        with self.lock:
            dran = [g for g in self.liste if not g.gemeldet and g.faellig <= self.uhr()]
            for g in dran:
                g.gemeldet = True
                device = self.geraet.get(g.dlg["call_id"], "")
                self.melden("held", g.nummer, g.dlg, device, exclude=device)
        for g in dran:
            self._hinweis(g)
        self._rufe_pruefen()

    def start(self) -> None:
        def takt():
            while True:
                time.sleep(0.25)
                try:
                    self.faellig()
                except Exception as e:  # noqa: BLE001
                    print(f"Halten: {type(e).__name__}: {e}", flush=True)
        def stumm():
            while True:
                time.sleep(min(30, STUMM_NACH / 5))
                try:
                    self.stumm.pruefen()
                except Exception as e:  # noqa: BLE001
                    print(f"Gespräche ohne Ton: {type(e).__name__}: {e}", flush=True)
        threading.Thread(target=takt, daemon=True, name="halten").start()
        threading.Thread(target=stumm, daemon=True, name="stumm").start()
        threading.Thread(target=self.ami.run, args=(self.handle, self.verbunden), daemon=True, name="ami-ereignisse").start()
