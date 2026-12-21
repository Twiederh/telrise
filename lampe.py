"""
lampe.py - Nachrichtenanzeige an den Tischtelefonen, Betrieb ohne CME

Asterisk meldet über AMI, wenn sich in einem Postfach etwas geändert hat (MessageWaiting). Dann bekommt jede Nummer mit
einem Tischtelefon, deren Anzeige dieses Postfach mitzählt, ein NOTIFY mit der Summe ihrer Postfächer. Kamailio gibt es
nur an Tischtelefone weiter, die Apps fragen telrise selbst.
"""

from __future__ import annotations

import threading
from typing import Callable, Iterable


class Lampe:
    def __init__(self, ami, stand: Callable[[str], tuple[int, int]], telefone: Callable[[], dict[str, str]],
                 empfaenger: Callable[[str], list[str]], host: str):
        self.ami, self.host = ami, host
        self.stand = stand                      # Nummer -> (neue, alte) aus allen ihren Postfächern
        self.telefone = telefone                # Tischtelefon -> Nummer
        self.empfaenger = empfaenger            # Postfach -> Nummern, deren Anzeige es mitzählt
        self.lock = threading.Lock()            # Zählen und Schicken gehören zusammen, sonst gewinnt ein älterer Stand
        self.gesendet: dict[str, tuple[int, int]] = {}

    def handle(self, event: dict) -> None:
        if event.get("Event") == "MessageWaiting":
            box = event.get("Mailbox", "").partition("@")[0]
            self._zeigen(lambda: set(self.empfaenger(box)) & set(self.telefone().values()))

    def alle(self) -> None:
        """Nach Änderungen an Postfächern und Gruppen und nach jeder Verbindung zu Asterisk"""
        self._zeigen(lambda: set(self.telefone().values()))

    def angemeldet(self, geraet: str) -> None:
        """Ein Telefon kann seine Anzeige beim Neustart vergessen haben, deshalb auch bei unverändertem Stand"""
        self._zeigen(lambda: {nr for name, nr in self.telefone().items() if name.lower() == geraet.lower()}, erneut=True)

    def _zeigen(self, wer: Callable[[], Iterable[str]], erneut: bool = False) -> None:
        try:
            with self.lock:
                for nummer in sorted(wer()):
                    neu, alt = self.stand(nummer)
                    if not erneut and self.gesendet.get(nummer) == (neu, alt):
                        continue
                    r = self.ami.action(
                        "PJSIPNotify", URI=f"sip:{nummer}@{self.host}:5064",
                        Variable="Event=message-summary,Content-type=application/simple-message-summary,"
                                 f"Content=Messages-Waiting: {'yes' if neu else 'no'},Content=Voice-Message: {neu}/{alt} (0/0)")
                    if r.get("Response") == "Success":
                        self.gesendet[nummer] = (neu, alt)
                    else:                       # ohne Verbindung: alle() holt es nach
                        self.gesendet.pop(nummer, None)
        except Exception as e:  # noqa: BLE001   Anrufe und Halten gehen vor
            print(f"Nachrichtenanzeige: {type(e).__name__}: {e}", flush=True)
