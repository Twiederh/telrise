"""
Welche Telefonanlage telrise verwaltet (Umgebungsvariable ANLAGE):
  cme        Cisco CME über SSH (Standard)
  asterisk   Asterisk als eigene Anlage, ohne CME

Was sich je Anlage unterscheidet, läuft über einen Treiber: app.config["ANLAGE"].
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Protocol

from phoneapp import MOBILE_CODEC, MOBILE_PREFIX, AppError, harmless, new_pw

BETRIEBE = ("cme", "asterisk")
# Kennungen wie in static/tabs.js
TABS_CME = ("overview", "phones", "dialpeers", "trunk", "translation", "voicemail", "phonebook", "recording", "softphone",
            "jitsi", "user", "users", "backup", "setup")


def betrieb(env=os.environ) -> str:
    name = (env.get("ANLAGE") or "").strip().lower() or "cme"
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


class CmeAnlage:
    """Cisco CME. Das Ziel im Formular ist die Nummer der "voice register dn"."""
    name = "cme"
    tabs = TABS_CME

    def __init__(self, app, router):
        self.app, self.router = app, router

    def numbers(self) -> list[dict]:
        vm = self.app.config.get("VOICEMAIL")
        return [{"number": n["number"], "name": n["name"]} for n in (vm["numbers"]() if vm else [])]

    def _register(self) -> tuple[dict, dict]:
        from telrise import parse_voice_register_config
        return parse_voice_register_config(self.router.show("show running-config | section voice register"))

    def device_number(self, ziel: str) -> str:
        dn = self._register()[0].get(ziel)
        if not dn or not dn.get("number"):
            raise AppError("Unbekannte Rufnummer.")
        return dn["number"]

    def _configure(self, lines: list[str], what: str) -> None:
        out = self.router.configure(lines)
        bad = [l for l in str(out).splitlines() if not harmless(l)
               and (l.strip().startswith("%") or "is in use" in l or "Invalid" in l or "Error" in l)]
        if bad:
            raise AppError(f"Der Router hat {what} nicht übernommen:\n" + "\n".join(bad[:5]))
        try:
            self.router.save()
        except Exception:  # noqa: BLE001
            pass

    def prepare_device(self, ziel: str) -> str:
        """Pool MOB<Nummer> für die Mobilgeräte dieser Rufnummer anlegen (oder fehlende Zugangsdaten setzen)"""
        dns, pools = self._register()
        dn = dns.get(ziel)
        if not dn or not dn.get("number"):
            raise AppError("Unbekannte Rufnummer.")
        device = (MOBILE_PREFIX + dn["number"].lstrip("+")).upper()
        have = next((t for t, p in pools.items() if p["device_id"].upper() == device), None)
        if have:
            fix = []
            if not pools[have].get("codec") and not pools[have].get("codec_list"):
                # Ohne Codec-Angabe bietet CME G.729 an - das kann die App nicht (488 Not acceptable here)
                fix.append(MOBILE_CODEC)
            pw = None
            if not self.app.config["PHONEAPP_MOBILE"]["credentials"](device):
                pw = new_pw()
                fix.append(f" username {device} password {pw}")
            if fix:
                self._configure([f"voice register pool {have}", *fix, "voice register global", " create profile"],
                                "den Pool")
            if pw:
                self.app.config["PHONEAPP_CREDS"](device, device, pw)
            return device
        tag = str(max([int(t) for t in pools] + [0]) + 1)
        pw = new_pw()
        lines = []
        if not dn.get("shared"):
            lines += [f"voice register dn {ziel}", " shared-line max-calls 5"]
        lines += [f"voice register pool {tag}", f" id device-id-name {device}", " type Jabber-CSF-Client",
                  f" number 1 dn {ziel}", f" username {device} password {pw}", " dtmf-relay rtp-nte sip-notify",
                  MOBILE_CODEC, " description CME Mobil", "voice register global", " create profile"]
        self._configure(lines, "den Pool")
        self.app.config["PHONEAPP_CREDS"](device, device, pw)
        return device

    def app_held(self, number: str, call_id: str, device: str, held: bool, dlg: dict) -> int:
        # Für die CME sind alle Apps einer Nummer EIN Pool (MOB…), sie meldet deren Halten den übrigen Apps nicht.
        # Alle anderen Geräte der Nummer sehen es über die Shared Line.
        notify = self.app.config["PHONEAPP_MOBILE"]["notify_held"]
        return notify("held" if held else "end", number, {"call_id": call_id, **dlg}, device, exclude=device)


def create(app, router, cfgdir: Path | None = None, demo: bool = False) -> Anlage:
    if betrieb() == "asterisk":
        from anlage_asterisk import AsteriskAnlage
        return AsteriskAnlage(cfgdir, demo)
    return CmeAnlage(app, router)
