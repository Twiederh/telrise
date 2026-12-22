"""plattenplatz.py - Mail an den Administrator, wenn die Platte des Servers voll wird (nur ohne CME)

Geprüft wird alle TAKT s das Dateisystem des Konfigurationsordners; das Docker-Volume liegt in der Installation auf
derselben Platte wie die Images. Je Stufe (STUFEN, Prozent belegt wie in df) eine Mail, wieder scharf unter ENTWARNUNG.
Der Stand liegt als Datei statt in der DB: Der Server in Bereitschaft (Redundanz) darf die DB nicht ändern und prüft
seine eigene Platte. Empfänger wie bei den übrigen Ausfällen (push_zentrale.empfaenger)."""
from __future__ import annotations

import json
import logging
import os
import shutil
import threading
import time
from pathlib import Path

import jitsi
import push_zentrale
from db import open_db

log = logging.getLogger("telrise.plattenplatz")

STUFEN = (80, 90, 95)
ENTWARNUNG = 75
TAKT = 300
GB = 1024 ** 3


class Wache:
    def __init__(self, db, ordner: Path, senden=jitsi.send_mail, belegung=shutil.disk_usage):
        self.db, self.ordner, self.senden, self.belegung = db, Path(ordner), senden, belegung
        self._datei = self.ordner / "plattenplatz.json"
        self._ohne_mail = False
        try:
            self.gemeldet = int(json.loads(self._datei.read_text())["gemeldet"])
        except (OSError, ValueError, KeyError, TypeError):
            self.gemeldet = 0

    def _merken(self, stufe: int) -> None:
        self.gemeldet = stufe                   # gilt auch, wenn die volle Platte das Schreiben verhindert
        tmp = self._datei.with_name(".plattenplatz.json.tmp")
        try:
            tmp.write_text(json.dumps({"gemeldet": stufe}))
            tmp.replace(self._datei)
        except OSError as e:
            log.warning("plattenplatz.json nicht geschrieben: %s", e)

    def pruefen(self) -> None:
        b = self.belegung(self.ordner)
        prozent = 100 * b.used / ((b.used + b.free) or 1)
        if prozent < ENTWARNUNG:
            if self.gemeldet:
                self._merken(0)
            return
        stufe = max((s for s in STUFEN if prozent >= s), default=0)
        if stufe > self.gemeldet and self._melden(prozent, b):
            self._merken(stufe)

    def _melden(self, prozent: float, b) -> bool:
        an = push_zentrale.empfaenger(self.db)
        if not an or not os.environ.get("VM_SMTP_HOST", "").strip() or not os.environ.get("VM_SMTP_USER", "").strip():
            if not self._ohne_mail:
                log.warning("Platte zu %d %% belegt, aber E-Mail-Versand oder Empfänger fehlt", prozent)
                self._ohne_mail = True
            return False
        server = os.environ.get("SIP_GW_NAME", "").strip() or "Telrise"
        ip = (os.environ.get("HOST_IP") or os.environ.get("VM_HOST_IP") or "").strip()
        server += f" ({ip})" if ip else ""
        text = (f"Die Platte des Servers {server} ist zu {int(prozent)} % belegt.\n\n"
                f"Frei: {b.free / GB:.0f} GB von {b.total / GB:.0f} GB.\n\n" +
                "Ist die Platte voll, scheitern Updates und Sicherungen, und Voicemails und Aufnahmen gehen verloren.\n"
                "Häufige Ursache sind alte Docker-Images früherer Versionen. Ansehen auf dem Server: docker system df\n")
        try:
            self.senden([an], f"Telefonanlage: Platte von {server} zu {int(prozent)} % belegt", text)
        except Exception as e:                  # noqa: BLE001 – SMTP weg: beim nächsten Takt noch einmal
            log.warning("Mail zur vollen Platte nicht gesendet: %s", e)
            return False
        log.info("Platte zu %d %% belegt, per Mail gemeldet", prozent)
        return True

    def starten(self) -> None:
        threading.Thread(target=self._schleife, name="plattenplatz", daemon=True).start()

    def _schleife(self) -> None:
        time.sleep(30)                          # erst starten lassen
        while True:
            try:
                self.pruefen()
            except Exception:                   # noqa: BLE001
                log.exception("Überwachung der Platte")
            time.sleep(TAKT)


def register(cfgdir: Path) -> None:
    Wache(open_db(cfgdir), cfgdir).starten()
