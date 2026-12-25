"""Schlanker Client für Asterisks ARI (REST + Ereignis-WebSocket), nur ohne CME (KI-Empfang).

REST über requests mit Basic-Anmeldung; Ereignisse in einem Faden über websockets (sync), Wiederverbinden alle
WIEDER_S Sekunden. Ein Verbindungsverlust kommt als Pseudo-Ereignis {"type": "TelriseVerbindungVerloren"} (wie ami.py),
damit der Aufrufer laufende Sitzungen aufräumt. Kennwort nie in URL oder Protokoll."""
import base64, json, logging, threading, time
from typing import Callable
from urllib.parse import urlsplit

import requests
from websockets.sync.client import connect

log = logging.getLogger("ari")


class AriFehler(Exception):
    def __init__(self, status: int, text: str = ""):
        super().__init__(f"ARI {status}")
        self.status, self.text = status, text


class Ari:
    WIEDER_S = 5.0
    ZEIT_S = 5.0
    STASIS_S = 1.0

    def __init__(self, url: str, benutzer: str, kennwort: str, app: str):
        self.basis = url.rstrip("/") + "/ari"
        self.app = app
        self._auth = (benutzer, kennwort)
        self._kopf = {"Authorization": "Basic " + base64.b64encode(f"{benutzer}:{kennwort}".encode()).decode()}
        self._s = requests.Session()
        self._halt = threading.Event()
        self._ws = None

    # --- REST

    def _anfrage(self, art: str, pfad: str, params: dict, fehlt_ok: bool = False):
        r = self._s.request(art, self.basis + pfad, params=params or None, auth=self._auth, timeout=self.ZEIT_S)
        if r.status_code == 404 and fehlt_ok:
            return None
        if r.status_code >= 300:
            raise AriFehler(r.status_code, r.text[:200])
        if r.content:
            try:
                return r.json()
            except ValueError:
                return None
        return None

    def post(self, pfad: str, **params) -> dict:
        return self._anfrage("POST", pfad, params) or {}

    def delete(self, pfad: str, **params) -> None:
        """404 (schon weg) ist kein Fehler"""
        self._anfrage("DELETE", pfad, params, fehlt_ok=True)

    def answer(self, kanal: str) -> None:
        self.post(f"/channels/{kanal}/answer")

    def hangup(self, kanal: str) -> None:
        self.delete(f"/channels/{kanal}")

    def variable(self, kanal: str, name: str, wert: str) -> None:
        self.post(f"/channels/{kanal}/variable", variable=name, value=str(wert))

    def continue_(self, kanal: str, kontext: str, marke: str, variablen: dict | None = None) -> None:
        """Variablen setzen, dann den Kanal im Wählplan an <kontext>,s,<marke> weiterlaufen lassen"""
        for name, wert in (variablen or {}).items():
            self.variable(kanal, name, wert)
        self.post(f"/channels/{kanal}/continue", context=kontext, extension="s", label=marke)

    def bridge(self) -> str:
        return self.post("/bridges", type="mixing")["id"]

    def bridge_add(self, bridge: str, kanal: str) -> None:
        """Ein eben angelegter Kanal ist unter Last noch nicht in Stasis (422): bis STASIS_S erneut versuchen"""
        ende = time.monotonic() + self.STASIS_S
        while True:
            try:
                self.post(f"/bridges/{bridge}/addChannel", channel=kanal)
                return
            except AriFehler as x:
                if x.status != 422 or time.monotonic() >= ende:
                    raise
            time.sleep(0.02)

    def external_media(self, host_port: str) -> dict:
        return self.post("/channels/externalMedia", app=self.app, external_host=host_port, format="ulaw",
                         encapsulation="rtp", transport="udp", direction="both")

    def get(self, pfad: str, **params) -> dict | None:
        """None bei 404"""
        return self._anfrage("GET", pfad, params, fehlt_ok=True)

    def lesen(self, kanal: str, name: str) -> str:
        """Variable des Kanals, '' wenn nicht gesetzt"""
        d = self.get(f"/channels/{kanal}/variable", variable=name)
        return str((d or {}).get("value") or "")

    def abonnieren(self, kanal: str) -> None:
        """Ereignisse des Kanals auch außerhalb von Stasis (Auflegen beim Klingeln, Betreten einer Bridge)"""
        self.post(f"/applications/{self.app}/subscription", eventSource=f"channel:{kanal}")

    def play(self, kanal: str, medium: str, pid: str | None = None) -> str:
        """Wiedergabe; mit eigener ID ist sie bekannt, bevor PlaybackFinished kommen kann"""
        pfad = f"/channels/{kanal}/play/{pid}" if pid else f"/channels/{kanal}/play"
        return self.post(pfad, media=medium)["id"]

    def bridge_loeschen(self, bridge: str) -> None:
        self.delete(f"/bridges/{bridge}")

    def moh(self, kanal: str, an: bool) -> None:
        if an:
            self.post(f"/channels/{kanal}/moh")
        else:
            self.delete(f"/channels/{kanal}/moh")

    # --- Ereignisse

    def ereignisse(self, rueckruf: Callable[[dict], None]) -> None:
        threading.Thread(target=self._lauf, args=(rueckruf,), name="ari-ereignisse", daemon=True).start()

    def _ws_url(self) -> str:
        u = urlsplit(self.basis)
        art = "wss" if u.scheme == "https" else "ws"
        return f"{art}://{u.netloc}{u.path}/events?app={self.app}"

    def _lauf(self, rueckruf):
        verbunden = False
        while not self._halt.is_set():
            try:
                with connect(self._ws_url(), additional_headers=self._kopf, open_timeout=self.ZEIT_S) as ws:
                    self._ws = ws
                    if not verbunden:
                        log.info("ARI verbunden (%s)", self.app)
                    verbunden = True
                    for roh in ws:
                        try:
                            d = json.loads(roh)
                        except ValueError:
                            continue
                        try:
                            rueckruf(d)
                        except Exception:
                            log.exception("ARI: Fehler bei %s", d.get("type"))
            except Exception as e:
                if verbunden:
                    log.warning("ARI: Verbindung verloren (%s)", type(e).__name__)
            finally:
                self._ws = None
            if self._halt.is_set():
                break
            if verbunden:
                verbunden = False
                try:
                    rueckruf({"type": "TelriseVerbindungVerloren"})
                except Exception:
                    log.exception("ARI: Fehler bei TelriseVerbindungVerloren")
            self._halt.wait(self.WIEDER_S)

    def schliessen(self) -> None:
        self._halt.set()
        ws = self._ws
        if ws is not None:
            try:
                ws.close()
            except Exception:
                pass
