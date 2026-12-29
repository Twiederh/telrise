"""
Die Telefonanlage, die telrise verwaltet (Umgebungsvariable ANLAGE): nur noch
  asterisk   Asterisk als eigene Anlage (Standard)
Den Betrieb vor einer Cisco CME (ANLAGE=cme) gibt es nicht mehr.

Die Module holen sich den Treiber aus app.config["ANLAGE"].
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Protocol

BETRIEBE = ("asterisk",)


def betrieb(env=os.environ) -> str:
    name = (env.get("ANLAGE") or "").strip().lower() or "asterisk"
    if name == "cme":
        raise SystemExit("ANLAGE=cme gibt es nicht mehr: Telrise läuft nur noch ohne CME (ANLAGE=asterisk oder leer).")
    if name not in BETRIEBE:
        raise SystemExit(f"ANLAGE={name} gibt es nicht. Möglich: {', '.join(BETRIEBE)}.")
    return name


class Anlage(Protocol):
    name: str
    tabs: tuple[str, ...]

    def numbers(self) -> list[dict]:
        """Interne Rufnummern: [{"number", "name"}]"""

    def device_number(self, ziel: str) -> str:
        """Ziel aus dem Formular „Mobilgerät“ -> Rufnummer, sonst AppError"""

    def prepare_device(self, ziel: str) -> str:
        """Legt an, was die Anlage für Geräte dieser Nummer braucht, und gibt dessen Namen zurück"""

    def app_held(self, number: str, call_id: str, device: str, held: bool, dlg: dict) -> int:
        """Eine App hält ein Gespräch bzw. nicht mehr (/client/v1/held). Anzahl der Mitteilungen"""


def create(app, router, cfgdir: Path | None = None, demo: bool = False) -> Anlage:  # noqa: ARG001
    betrieb()
    from anlage_asterisk import AsteriskAnlage
    return AsteriskAnlage(cfgdir, demo)
