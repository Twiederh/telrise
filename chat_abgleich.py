"""
chat_abgleich.py - Chats auf beiden Servern gleich halten (redundanz.py, nur ohne CME)

Jeder Server holt alle paar Sekunden, was sich beim anderen seit dem letzten Mal geändert hat, und arbeitet es in seine
eigene Datei ein (chat.Chat.auszug und uebernehmen), egal welcher aktiv ist: Nachrichten, zugestellt, gelesen, gelöschte
Unterhaltungen und bis wohin jedes Jabber seine Nachrichten hat. Texte stehen auch hier nie im Protokoll.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time

TAKT = 5
PAUSE = 60               # s bis zum nächsten Versuch nach einem Fehler oder bei einem Partner ohne diesen Abgleich
SEITEN = 200             # höchstens so viele Seiten je Takt


class Abgleich:
    def __init__(self, app, red):
        self.app, self.red, self.c = app, red, app.config["CHAT"]
        self.zustand, self.zeit = "start", 0.0
        self._alt_bis = -1e9
        self._meldung = ""
        self._paritaet()
        red.chat = self
        red.aktionen["chat-liste"] = self.a_liste
        red.beim_aktivieren = self.c.sprung

    def _paritaet(self) -> None:
        self.c.paritaet = None if not self.red.gekoppelt else 0 if self.red.rolle == "haupt" else 1

    def a_liste(self, d: dict) -> dict:
        self._paritaet()
        passt = d.get("kennung") == self.c.datei_kennung() and 0 <= int(d.get("seit") or 0) <= self.c.stand
        seit = int(d.get("seit") or 0) if passt else 0
        return {"_roh": json.dumps(self.c.auszug(seit, bestaetigt=self.red.rolle == "zweit")).encode()}

    def takt(self) -> None:
        import redundanz
        self._paritaet()
        if not self.red.gekoppelt or not self.red.z.get("schluessel"):
            self.zustand = "start"
            return
        if time.monotonic() < self._alt_bis:
            return
        nummern, hinaus = set(), False
        try:
            for _ in range(SEITEN):
                kennung, seit = self.c.partner_stand()
                a = json.loads(self.red.rufen("chat-liste", {"kennung": kennung, "seit": seit}, 30)[1])
                wer, raus = self.c.uebernehmen(a, self.red.rolle == "haupt", self.app.config["CHAT_TAGE"]())
                nummern |= wer
                hinaus |= raus
                if not a["mehr"]:
                    self.zustand, self.zeit = "gleich", time.time()
                    self._melden("")
                    break
                self.zustand = "offen"
        except redundanz.NichtErreichbar:
            self.zustand = "weg"
        except redundanz.RedundanzFehler as e:
            self.zustand = "alt" if str(e) == "Unbekannt." else "fehler"
            self._alt_bis = time.monotonic() + PAUSE
            if self.zustand == "fehler":
                self._melden(str(e))
        finally:
            if nummern:
                self.app.config["CHAT_EREIGNIS"](sorted(nummern))
            if hinaus and (x := self.app.config.get("XMPP")):
                x.wecken()

    def _melden(self, text: str) -> None:
        if text != self._meldung:
            self._meldung = text
            if text:
                print(f"Chat-Abgleich: {text}", flush=True)

    def anzeige(self) -> dict:
        return {"zustand": self.zustand, "offen": 0, "voll": False, "zeit": self.zeit}

    def schleife(self) -> None:
        while True:
            try:
                self.takt()
            except (OSError, sqlite3.Error, ValueError, KeyError, TypeError, RuntimeError) as e:
                self.zustand = "fehler"
                self._melden(type(e).__name__)       # ohne Text: Er könnte aus einer Nachricht stammen
            time.sleep(TAKT)


def starten(app, red) -> Abgleich | None:
    if "CHAT" not in app.config:
        return None
    a = Abgleich(app, red)
    threading.Thread(target=a.schleife, name="chat-abgleich", daemon=True).start()
    return a
