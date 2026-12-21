"""Weiterleitung an den zentralen Push-Dienst (örtlicher Relay ohne eigenen APNs- bzw. FCM-Schlüssel).

Aktiv nur, wenn PUSH_ZENTRALE_URL gesetzt ist und `<RELAY_DATA_DIR>/zentrale/zentrale.json` einen Schlüssel hat
(schreibt telrise). Local Push bleibt örtlich; das entscheidet relay.py.

Dateien in `ordner` (= <RELAY_DATA_DIR>/zentrale):
  zentrale.json   {"schluessel": "cpz1.…"}         schreibt telrise, wird bei geänderter mtime neu gelesen
  gesendet.json   {instanz: [VoIP-Token, …]}       schreibt der Relay: an welche Tokens einer App schon zugestellt
                                                    wurde (für die Abmeldung, wenn telrise das Gerät löscht)
"""
from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path

import httpx

log = logging.getLogger("weiterleitung")

TOKENS_JE_INSTANZ = 4


class Zentrale:
    def __init__(self, url: str, ordner: Path, zeitlimit: float = 5.0):
        self.url = (url or "").strip().rstrip("/")
        self.ordner = Path(ordner)
        self.zeitlimit = zeitlimit
        self.letztes = ""
        self._mtime: int | None = None
        self._schluessel = ""
        self._gewarnt = False
        self._client: httpx.AsyncClient | None = None

    # --- Schlüssel ---

    def _laden(self) -> str:
        pfad = self.ordner / "zentrale.json"
        try:
            mtime = pfad.stat().st_mtime_ns
        except OSError:
            self._mtime, self._schluessel = None, ""
            return ""
        if mtime != self._mtime:
            self._mtime = mtime
            try:
                roh = json.loads(pfad.read_text())
                s = roh.get("schluessel", "") if isinstance(roh, dict) else ""
                self._schluessel = s.strip() if isinstance(s, str) else ""
                self._gewarnt = False
            except (OSError, ValueError) as e:
                self._schluessel = ""
                if not self._gewarnt:
                    log.warning("%s unlesbar: %s", pfad, e)
                    self._gewarnt = True
        return self._schluessel

    @property
    def aktiv(self) -> bool:
        return bool(self.url) and bool(self._laden())

    # --- Anfragen ---

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=self.zeitlimit)
        return self._client

    async def schliessen(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def _post(self, pfad: str, inhalt: dict) -> tuple[int, str]:
        schluessel = self._laden()
        if not (self.url and schluessel):
            return 0, "nicht eingerichtet"
        try:
            r = await self._http().post(self.url + pfad, json=inhalt,
                                        headers={"Authorization": f"Bearer {schluessel}"})
            return r.status_code, r.text
        except Exception as e:  # noqa: BLE001 – Netz, Zeitlimit: der Aufrufer bekommt 0
            return 0, type(e).__name__

    def _merke_letztes(self, art: str, status: int, text: str) -> None:
        self.letztes = f"{time.strftime('%H:%M:%S')} {art}: {status}" + ("" if status == 200 else f" {text[:120]}")

    async def voip(self, token: str, call: dict, umgebung: str, wechseln: bool) -> tuple[int, str]:
        # nur die Felder, die die Zentrale annimmt (sie lehnt unbekannte ab)
        c = {"call-id": str(call["call-id"])[:200]}
        for k in ("uuid", "enc", "from-uri", "display-name"):
            if call.get(k):
                c[k] = str(call[k])
        for k, laenge in (("uuid", 80), ("from-uri", 200), ("display-name", 200)):
            if k in c:
                c[k] = c[k][:laenge]
        for k in ("video", "cancel"):
            if call.get(k):
                c[k] = True
        status, text = await self._post("/v1/push", {"art": "voip", "token": token, "umgebung": umgebung,
                                                     "wechseln": bool(wechseln), "call": c})
        self._merke_letztes("voip", status, text)
        return status, text

    async def app(self, token: str, payload: dict, umgebung: str, alert: bool, collapse: str) -> tuple[int, str]:
        art = "alert" if alert else "background"
        status, text = await self._post("/v1/push", {"art": art, "token": token, "umgebung": umgebung,
                                                     "wechseln": True, "payload": payload,
                                                     "collapse": (collapse or "")[:64]})
        self._merke_letztes(art, status, text)
        return status, text

    async def fcm(self, token: str, data: dict) -> tuple[int, str]:
        """Android: Datennachricht über den FCM-Schlüssel der Zentrale"""
        status, text = await self._post("/v1/push", {"art": "fcm", "token": token,
                                                     "data": {str(k): str(v)[:1000] for k, v in data.items()}})
        self._merke_letztes("fcm", status, text)
        return status, text

    async def abmelden(self, token: str) -> int:
        status, text = await self._post("/v1/abmelden", {"token": token})
        self._merke_letztes("abmelden", status, text)
        log.info("Zentrale: Token %s… abmelden -> %s", token[:8], status)
        return status

    # --- zugestellte Tokens je App-Instanz ---

    def _gesendet(self) -> dict[str, list[str]]:
        try:
            roh = json.loads((self.ordner / "gesendet.json").read_text())
        except (OSError, ValueError):
            return {}
        if not isinstance(roh, dict):
            return {}
        return {str(k): [t for t in v if isinstance(t, str)] for k, v in roh.items() if isinstance(v, list)}

    def _gesendet_schreiben(self, daten: dict) -> None:
        pfad = self.ordner / "gesendet.json"
        try:
            self.ordner.mkdir(parents=True, exist_ok=True)
            tmp = pfad.with_name(pfad.name + ".tmp")
            with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
                json.dump(daten, f)
            os.chmod(tmp, 0o600)
            tmp.replace(pfad)
        except OSError as e:
            log.warning("%s nicht schreibbar: %s", pfad, e)

    def merken(self, instanz: str, token: str) -> None:
        if not instanz or not token:
            return
        daten = self._gesendet()
        liste = [t for t in daten.get(instanz, []) if t != token] + [token]
        if daten.get(instanz) == liste[-TOKENS_JE_INSTANZ:]:
            return
        daten[instanz] = liste[-TOKENS_JE_INSTANZ:]
        self._gesendet_schreiben(daten)

    def tokens_von(self, instanz: str) -> list[str]:
        if not instanz:
            return []
        return list(self._gesendet().get(instanz, []))

    def vergessen(self, instanz: str) -> None:
        daten = self._gesendet()
        if daten.pop(instanz, None) is not None:
            self._gesendet_schreiben(daten)
