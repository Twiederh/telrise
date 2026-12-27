"""Webinar: Browser an der Videobrücke, eine WebSocket-Verbindung je Teilnehmer (WEB_PORT, kein weiterer Port, kein WebRTC).

Der Weg ist immer HTTPS über Traefik (Zentrale oder Proxy, /client/v1/webinar/ws). Die erste Nachricht nennt den Code aus
dem Link; Raum, Rolle und Name des Präsentators ergeben sich daraus (Einstellungen, die telrise schickt). Hier läuft nur
das Netz (asyncio, eigener Faden), Bild und Ton macht mcu.py im GLib-Hauptfaden.

Binär, erstes Byte = Art: 1 Ton (PCM 16 kHz mono, 16 bit), 2 Bild, 3 Bild mit Schlüsselbild (H.264, Annex B, ein ganzes Bild).
Text = JSON mit "typ". Vom Browser: start, chat, hand, kamera (an = es kommt Bild, schirm = es ist der geteilte Bildschirm), rede (Präsentator
gibt frei oder entzieht).
Ein Raum kann mehrere Webinare haben: "" = die Links des Raums, sonst ein Termin aus dem Kalender (webinar["termine"]). Es läuft
immer nur eines (Raum.termin), wer zu einem anderen gehört, wartet und sieht davon nichts.
Zum Browser: hallo, fehler, stand, chat, langsam, rede, schluesselbild.
Zwei Server: In Bereitschaft reicht dieser Server neue Browser an die Brücke des aktiven weiter (weiter = {"host", "name"} von telrise),
damit sie mit Telefonen und Apps in einem Raum sind. Ein laufendes Webinar bleibt, wo es ist, wer noch wartet, zieht um.
Chat: Zuhörer stellen Fragen (frage), nur Präsentatoren antworten darauf (zu = id der Frage) oder schreiben an alle."""
import asyncio
import collections
import hmac
import json
import re
import ssl
import threading
import time

from websockets.asyncio.client import connect
from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed, InvalidStatus, WebSocketException

TON, BILD, SCHLUESSEL = 1, 2, 3
STAU = 1_500_000            # Bytes, die eine langsame Verbindung höchstens warten lässt, dann Bild bis zum nächsten Schlüsselbild weg
CHAT_MERKEN = 200
PFAD_WS = "/client/v1/webinar/ws"
WEITER_KOPF = "X-Telrise-Weiter"          # kam schon vom anderen Server: nicht noch einmal weiterreichen
FRAGEN, FRAGEN_ZEIT = 3, 30  # so viele Fragen je Zuhörer in so vielen Sekunden


def sauber(text, laenge: int) -> str:
    return re.sub(r"[\x00-\x1f\x7f\u200e\u200f\u202a-\u202e\u2066-\u2069]+", " ", str(text or "")).strip()[:laenge]


class Verbindung:
    zaehler = 0

    def __init__(self, dienst: "Dienst", ws, nummer: str, code: str, rolle: str, name: str, termin: str = ""):
        Verbindung.zaehler += 1
        self.id = f"w{Verbindung.zaehler}"
        self.dienst, self.ws, self.nummer, self.code, self.rolle, self.name = dienst, ws, nummer, code, rolle, name
        self.termin = termin
        self.hand = False
        self.fragen: collections.deque = collections.deque(maxlen=FRAGEN)
        self.t = None                       # Teilnehmer in der Pipeline (Präsentator oder Zuhörer mit Rederecht)
        self.warte_schluessel = True
        self.stau = 0
        self.post: collections.deque = collections.deque()
        self.neu = asyncio.Event()
        self.zu = False

    # nur im Faden der Schleife
    def _ablegen(self, daten) -> None:
        if self.zu:
            return
        self.post.append(daten)
        self.stau += len(daten)
        self.neu.set()

    def _medien(self, art: int, daten: bytes) -> None:
        if self.stau > STAU:
            self.post = collections.deque(x for x in self.post if isinstance(x, str))
            self.stau = sum(len(x) for x in self.post)
            self.warte_schluessel = True
        if art == SCHLUESSEL:
            self.warte_schluessel = False
        elif art == BILD and self.warte_schluessel:
            return
        self._ablegen(bytes([art]) + daten)

    async def senden(self) -> None:
        while True:
            await self.neu.wait()
            while self.post:
                d = self.post.popleft()
                self.stau -= len(d)
                await self.ws.send(d)
            self.neu.clear()

    # aus jedem Faden
    def medien(self, art: int, daten: bytes) -> None:
        self.dienst.schleife.call_soon_threadsafe(self._medien, art, daten)

    def json(self, **d) -> None:
        self.dienst.schleife.call_soon_threadsafe(self._ablegen, json.dumps(d, ensure_ascii=False))

    def schliessen(self, grund: str = "") -> None:
        async def zu():
            try:
                if grund:
                    await asyncio.wait_for(self.ws.send(json.dumps({"typ": "fehler", "grund": grund})), 3)
            except (ConnectionClosed, TimeoutError):
                pass
            await self.ws.close()
        self.dienst.schleife.call_soon_threadsafe(lambda: self.dienst.schleife.create_task(zu()))


class Dienst:
    """`bruecke` liefert einstellungen und die Rückrufe web_kommt, web_geht, web_rede, web_kamera; `faden(fn)` führt fn im
    Hauptfaden aus, ohne zu warten"""

    def __init__(self, bruecke, faden, port: int, hoechstens: int, log):
        self.bruecke, self.faden, self.port, self.hoechstens, self.log = bruecke, faden, port, hoechstens, log
        self.verbindungen: dict[str, set[Verbindung]] = {}
        self.chat: dict[tuple[str, str], collections.deque] = {}       # (Raum, Termin)
        self.chat_nr = 0
        self.offen = 0
        self.weiter: dict | None = None      # Ziel, solange der andere Server aktiv ist
        self.gereicht: dict[str, list] = {}  # Raum -> [Ziel, Zahl der weitergereichten Browser]
        self.schleife = asyncio.new_event_loop()
        threading.Thread(target=self._lauf, daemon=True, name="webinar").start()

    def _lauf(self) -> None:
        asyncio.set_event_loop(self.schleife)

        async def an():
            await serve(self._bedienen, "0.0.0.0", self.port, max_size=1_000_000, max_queue=32, compression=None,
                        ping_interval=15, ping_timeout=20, server_header=None)
            self.log(f"Webinar: WebSocket auf Port {self.port}, höchstens {self.hoechstens} Browser")
        self.schleife.run_until_complete(an())
        self.schleife.run_forever()

    def finden(self, code: str):
        """(Raumnummer, Rolle, Name des Präsentators, Termin, Titel) zum Code oder None"""
        code = code.encode()
        treffer = None
        for nr, e in list(self.bruecke.einstellungen.items()):
            w = e.get("webinar")
            if not isinstance(w, dict):
                continue
            for s in [{**w, "id": "", "titel": w.get("name")}, *(w.get("termine") or [])]:
                for c, rolle, name in [(s.get("gast"), "zuhoerer", "")] + [
                        (p.get("code"), "praesentator", p.get("name")) for p in s.get("praesentatoren") or []]:
                    if c and hmac.compare_digest(str(c).encode(), code):
                        treffer = (nr, rolle, str(name or ""), str(s.get("id") or ""), str(s.get("titel") or ""))
        return treffer

    def ziel_fuer(self, nr: str) -> dict | None:
        """Wohin ein neuer Browser gehört: None = hierher. Ein Webinar bleibt auf dem Server, auf dem es läuft."""
        if nr in self.bruecke.raeume:
            return None
        g = self.gereicht.get(nr) if nr else None
        return g[0] if g else self.weiter

    async def _weiterreichen(self, ws, ziel: dict, nr: str, erste) -> bool:
        """Verbindung zur Brücke des anderen Servers durchreichen; False = er ist nicht zu erreichen"""
        try:
            fern = await connect(f"wss://{ziel['name']}{PFAD_WS}", host=ziel["host"], port=int(ziel.get("port") or 443), proxy=None,
                                 ssl=ssl.create_default_context(), server_hostname=ziel["name"], compression=None,
                                 additional_headers={WEITER_KOPF: "1"}, open_timeout=5, max_size=8_000_000, ping_interval=15, ping_timeout=20)
        except InvalidStatus as e:
            if e.response.status_code == 429:          # zu viele auf einmal: der Browser versucht es gleich noch einmal
                return True
            self.log(f"Webinar: der aktive Server nimmt Browser nicht an ({e.response.status_code})")
            return False
        except (OSError, ValueError, TimeoutError, WebSocketException) as e:
            self.log(f"Webinar: aktiver Server nicht erreichbar ({type(e).__name__})")
            return False
        g = self.gereicht.setdefault(nr, [ziel, 0])
        g[1] += 1

        async def pumpen(von, zu) -> None:
            try:
                async for m in von:
                    await zu.send(m)
            except ConnectionClosed:
                pass
        try:
            await fern.send(erste)
            _, rest = await asyncio.wait([asyncio.create_task(pumpen(ws, fern)), asyncio.create_task(pumpen(fern, ws))],
                                         return_when=asyncio.FIRST_COMPLETED)
            for a in rest:
                a.cancel()
        except ConnectionClosed:
            pass
        finally:
            g[1] -= 1
            if g[1] <= 0 and self.gereicht.get(nr) is g:
                del self.gereicht[nr]
            await fern.close()
        return True

    async def _bedienen(self, ws) -> None:
        if self.offen >= self.hoechstens:
            await ws.send(json.dumps({"typ": "fehler", "grund": "voll"}))
            return
        self.offen += 1
        v = sender = None
        try:
            try:
                erste = await asyncio.wait_for(ws.recv(), 10)
                d = json.loads(erste)
                code, name = str(d["code"]), sauber(d.get("name"), 40)
            except (ValueError, KeyError, TypeError, TimeoutError):
                return
            if not ws.request.headers.get(WEITER_KOPF):
                nr = (self.finden(code) or [""])[0]
                ziel = self.ziel_fuer(nr)
                if ziel and await self._weiterreichen(ws, ziel, nr, erste):
                    return
            if not self.bruecke.einstellungen:         # Brücke eben gestartet, telrise meldet sich alle 15 s
                await ws.send(json.dumps({"typ": "fehler", "grund": "start"}))
                return
            wer = self.finden(code)
            if wer is None:
                await ws.send(json.dumps({"typ": "fehler", "grund": "code"}))
                return
            nr, rolle, fest, termin, titel = wer
            v = Verbindung(self, ws, nr, code, rolle, fest or name or "Gast", termin)
            if rolle == "praesentator":                # derselbe Link noch einmal: die alte Verbindung ist meist schon tot
                for alt in list(self.verbindungen.get(nr, ())):
                    if alt.code == code:
                        alt.schliessen("ersetzt")
            self.verbindungen.setdefault(nr, set()).add(v)
            v._ablegen(json.dumps({"typ": "hallo", "rolle": rolle, "id": v.id, "name": v.name, "raum": titel},
                                  ensure_ascii=False))
            for z in self.chat.get((nr, termin), ()):
                v._ablegen(json.dumps(z, ensure_ascii=False))
            sender = asyncio.create_task(v.senden())
            self.faden(lambda: self.bruecke.web_kommt(v))
            await self._lesen(v)
        except ConnectionClosed:
            pass
        finally:
            self.offen -= 1
            if sender:
                sender.cancel()
            if v:
                v.zu = True
                self.verbindungen.get(v.nummer, set()).discard(v)
                self.faden(lambda: self.bruecke.web_geht(v))

    async def _lesen(self, v: Verbindung) -> None:
        fenster, anzahl = time.monotonic(), 0
        async for m in v.ws:
            if isinstance(m, bytes):
                t = v.t
                if t is not None and len(m) > 1:
                    if m[0] == TON and len(m) <= 32001:
                        t.ton(m[1:])
                    elif m[0] in (BILD, SCHLUESSEL) and v.rolle == "praesentator":
                        t.bild(m[1:], m[0] == SCHLUESSEL)
                continue
            jetzt = time.monotonic()
            if jetzt - fenster > 10:
                fenster, anzahl = jetzt, 0
            anzahl += 1
            if anzahl > 40:
                v.schliessen("zuviel")
                return
            try:
                d = json.loads(m)
                typ = d["typ"]
            except (ValueError, KeyError, TypeError):
                continue
            if typ == "hand" and v.rolle == "zuhoerer":
                v.hand = bool(d.get("an"))
            elif typ == "chat":
                self._chat(v, sauber(d.get("text"), 1000), d.get("zu"))
            elif v.rolle != "praesentator":
                continue                               # alles Weitere nur Präsentatoren
            elif typ == "kamera":
                an, schirm = bool(d.get("an")), bool(d.get("schirm"))
                self.faden(lambda an=an, schirm=schirm: self.bruecke.web_kamera(v, an, schirm))
            elif typ == "rede":
                wer, an = str(d.get("id")), bool(d.get("an"))
                self.faden(lambda wer=wer, an=an: self.bruecke.web_rede(v.nummer, wer, an))

    def _chat(self, v: Verbindung, text: str, zu) -> None:
        if not text:
            return
        verlauf = self.chat.setdefault((v.nummer, v.termin), collections.deque(maxlen=CHAT_MERKEN))
        z = {"typ": "chat", "name": v.name, "text": text, "zeit": time.time(), "frage": v.rolle != "praesentator"}
        if z["frage"]:                                 # zu gilt nur von Präsentatoren
            jetzt = time.monotonic()
            if len(v.fragen) == FRAGEN and jetzt - v.fragen[0] < FRAGEN_ZEIT:
                v._ablegen(json.dumps({"typ": "langsam", "text": text}, ensure_ascii=False))
                return
            v.fragen.append(jetzt)
        elif zu is not None:
            f = next((x for x in verlauf if x["id"] == zu and x["frage"]), None)
            if f:
                z["zu"] = {"id": f["id"], "name": f["name"], "text": f["text"]}
        self.chat_nr += 1
        z["id"] = self.chat_nr
        verlauf.append(z)
        d = json.dumps(z, ensure_ascii=False)
        for o in self.verbindungen.get(v.nummer, ()):
            if o.termin == v.termin:
                o._ablegen(d)

    # ---- aus dem Hauptfaden bzw. den Fäden der Pipeline
    def an_zuhoerer(self, nummer: str, termin: str, art: int, daten: bytes) -> None:
        def verteilen():
            for v in self.verbindungen.get(nummer, ()):
                if v.rolle == "zuhoerer" and v.termin == termin and not (art == TON and v.t is not None):
                    v._medien(art, daten)
        self.schleife.call_soon_threadsafe(verteilen)

    def alle(self, nummer: str) -> list[Verbindung]:
        return sorted(self.verbindungen.get(nummer, set()).copy(), key=lambda v: int(v.id[1:]))

    def chat_leeren(self, nummer: str, termin: str) -> None:
        self.schleife.call_soon_threadsafe(lambda: self.chat.pop((nummer, termin), None))
