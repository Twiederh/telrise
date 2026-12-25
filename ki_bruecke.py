"""KI-Assistent: Ton-Brücke zwischen Asterisks External Media (RTP μ-law über UDP) und dem Agenten (WebSocket im
Twilio-Format: connected, start, media, mark, clear, stop; dazu telrise.konfig, telrise.bereit, telrise.werkzeug, telrise.ergebnis).

Je Sitzung ein UDP-Socket aus KI_RTP_PORTS und eine asyncio-Schleife in einem eigenen Faden. Nichts wird gespeichert
oder protokolliert außer Ablaufschritten."""
import asyncio, base64, json, logging, os, random, secrets, socket, struct, threading, time
from typing import Callable

from websockets.asyncio.client import connect

log = logging.getLogger("ki")

STUECK = 160                 # 20 ms μ-law bei 8 kHz
TAKT = 0.02
PUFFER_MAX = 10 * 8000       # höchstens 10 s Ton vom Agent in der Warteschlange
STILLE = b"\xff"             # μ-law Stille
PT_PCMU = 0


def ports_aus_umgebung() -> range:
    """KI_RTP_PORTS, z. B. 41000-41019"""
    a, _, b = os.environ.get("KI_RTP_PORTS", "41000-41019").partition("-")
    return range(int(a), int(b or a) + 1)


class _Rtp(asyncio.DatagramProtocol):
    def __init__(self, bruecke):
        self.b = bruecke

    def datagram_received(self, data, addr):
        self.b._rtp_ein(data, addr)


class Bruecke:
    def __init__(self, rtp_host: str, ports: range, agent_url: str):
        self.rtp_host, self.ports, self.agent_url = rtp_host, ports, agent_url
        self.werkzeug: Callable[[dict], None] | None = None
        self.beendet: Callable[[str], None] | None = None
        self.bereit = threading.Event()
        self.port: int | None = None
        self.stream_sid = "MZ" + secrets.token_hex(16)
        self.call_sid = "CA" + secrets.token_hex(16)
        self._sock = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._faden = None
        self._ws = None
        self._ziel = None             # Adresse von Asterisk (ton_an, dann Absender des ersten Pakets)
        self._gelernt = False
        self._ton = False
        self._puffer = bytearray()
        self._gesendet = 0            # Bytes, die je in die Warteschlange kamen bzw. hinaus sind
        self._eingereiht = 0
        self._marken: list[tuple[int, str]] = []
        self._chunk = 0
        self._t0 = time.monotonic()
        self._seq = random.randint(0, 0xFFFF)
        self._ts = random.randint(0, 0xFFFFFFFF)
        self._ssrc = random.randint(1, 0xFFFFFFFF)
        self._gestoppt = False
        self._gemeldet = False

    @property
    def adresse(self) -> str:
        """host:port, an den Asterisk den Ton schickt (external_host)"""
        return f"{self.rtp_host}:{self.port}"

    # --- Start und Ende

    def starten(self, parameter: dict, konfig: dict) -> None:
        """Port belegen (OSError, wenn keiner frei), Faden starten; der Agent bekommt connected, start, telrise.konfig.
        Scheitert die Verbindung zum Agent, kommt beendet("agent")."""
        for p in self.ports:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                s.bind(("0.0.0.0", p))
            except OSError:
                s.close()
                continue
            self._sock, self.port = s, p
            break
        else:
            raise OSError("kein RTP-Port frei (KI_RTP_PORTS)")
        bereit = threading.Event()
        self._faden = threading.Thread(target=self._lauf, args=(parameter, konfig, bereit), name="ki-bruecke",
                                       daemon=True)
        self._faden.start()
        bereit.wait(2)

    def _lauf(self, parameter, konfig, bereit):
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_until_complete(self._sitzung(parameter, konfig, bereit))
        finally:
            try:
                self._loop.run_until_complete(self._loop.shutdown_asyncgens())
            finally:
                self._loop.close()

    async def _sitzung(self, parameter, konfig, bereit):
        loop = asyncio.get_running_loop()
        self._halt = asyncio.Event()
        transport, _ = await loop.create_datagram_endpoint(lambda: _Rtp(self), sock=self._sock)
        self._transport = transport
        bereit.set()
        sender = asyncio.create_task(self._senden_takt())
        grund = None
        try:
            async with connect(self.agent_url, open_timeout=3, max_size=2 ** 22) as ws:
                self._ws = ws
                await ws.send(json.dumps({"event": "connected", "protocol": "Call", "version": "1.0.0"}))
                await ws.send(json.dumps({
                    "event": "start", "sequenceNumber": "1", "streamSid": self.stream_sid,
                    "start": {"streamSid": self.stream_sid, "accountSid": "", "callSid": self.call_sid,
                              "tracks": ["inbound"], "customParameters": dict(parameter),
                              "mediaFormat": {"encoding": "audio/x-mulaw", "sampleRate": 8000, "channels": 1}}}))
                await ws.send(json.dumps({"event": "telrise.konfig", **konfig}))
                lesen = asyncio.create_task(self._lesen(ws))
                halt = asyncio.create_task(self._halt.wait())
                await asyncio.wait({lesen, halt}, return_when=asyncio.FIRST_COMPLETED)
                if halt.done():
                    lesen.cancel()
                    try:
                        await ws.send(json.dumps({"event": "stop", "streamSid": self.stream_sid,
                                                  "stop": {"callSid": self.call_sid}}))
                    except Exception:
                        pass
                else:
                    halt.cancel()
                    grund = "agent"
        except Exception as e:
            if not self._halt.is_set():
                log.warning("KI-Assistent: Agent nicht erreichbar (%s)", type(e).__name__)
                grund = "agent"
        finally:
            self._ws = None
            sender.cancel()
            transport.close()
        if grund and not self._gestoppt:
            self._melden(grund)
            await self._halt.wait()

    def _melden(self, grund):
        if self._gemeldet:
            return
        self._gemeldet = True
        if self.beendet:
            threading.Thread(target=self.beendet, args=(grund,), daemon=True).start()

    def stoppen(self) -> None:
        """stop an den Agent, WebSocket zu, Port frei. Meldet kein beendet."""
        self._gestoppt = True
        self._gemeldet = True
        loop = self._loop
        if loop is not None and not loop.is_closed():
            try:
                loop.call_soon_threadsafe(self._halt.set)
            except RuntimeError:
                pass
        if self._faden is not None:
            self._faden.join(3)
        if self._sock is not None:
            self._sock.close()

    # --- Agent → telrise

    async def _lesen(self, ws):
        async for roh in ws:
            try:
                d = json.loads(roh)
            except ValueError:
                continue
            self.bereit.set()
            art = d.get("event")
            if art == "media":
                try:
                    ton = base64.b64decode(d.get("media", {}).get("payload", ""))
                except ValueError:
                    continue
                self._einreihen(ton)
            elif art == "mark":
                name = str(d.get("mark", {}).get("name", ""))
                if self._eingereiht <= self._gesendet:
                    await self._mark_zurueck(name)
                else:
                    self._marken.append((self._eingereiht, name))
            elif art == "clear":
                self._puffer.clear()
                self._gesendet = self._eingereiht
                for _, name in self._marken:
                    await self._mark_zurueck(name)
                self._marken.clear()
            elif art == "telrise.werkzeug" and self.werkzeug:
                threading.Thread(target=self.werkzeug, args=(d,), daemon=True).start()

    def _einreihen(self, ton: bytes):
        self._puffer += ton
        self._eingereiht += len(ton)
        zuviel = len(self._puffer) - PUFFER_MAX
        if zuviel > 0:
            del self._puffer[:zuviel]
            self._gesendet += zuviel

    def gepuffert(self) -> int:
        return len(self._puffer)

    async def _mark_zurueck(self, name):
        ws = self._ws
        if ws is not None:
            try:
                await ws.send(json.dumps({"event": "mark", "streamSid": self.stream_sid, "mark": {"name": name}}))
            except Exception:
                pass

    async def _senden_takt(self):
        naechst = letzte = time.monotonic()
        while True:
            # fester Takt ohne Abdrift, aber nie dichter als 18 ms (Aufholen nach einem verspäteten Takt)
            naechst = max(naechst + TAKT, letzte + 0.018)
            await asyncio.sleep(max(0.0, naechst - time.monotonic()))
            letzte = time.monotonic()
            if letzte - naechst > 0.2:                # weit zurück (Faden hing): Takt neu ansetzen
                naechst = letzte
            if not self._puffer:
                continue
            stueck = bytes(self._puffer[:STUECK])
            del self._puffer[:STUECK]
            self._gesendet += len(stueck)
            if self._ton and self._ziel:
                stueck = stueck.ljust(STUECK, STILLE)
                kopf = struct.pack("!BBHII", 0x80, PT_PCMU, self._seq, self._ts, self._ssrc)
                try:
                    self._transport.sendto(kopf + stueck, self._ziel)
                except OSError:
                    pass
            self._seq = (self._seq + 1) & 0xFFFF
            self._ts = (self._ts + STUECK) & 0xFFFFFFFF
            while self._marken and self._marken[0][0] <= self._gesendet:
                await self._mark_zurueck(self._marken.pop(0)[1])

    # --- Asterisk → Agent

    def _rtp_ein(self, data: bytes, addr):
        if not self._ton or len(data) < 12 or data[0] >> 6 != 2:
            return
        cc, ext = data[0] & 0x0F, data[0] & 0x10
        kopf = 12 + 4 * cc
        if ext:
            if len(data) < kopf + 4:
                return
            kopf += 4 + 4 * struct.unpack("!H", data[kopf + 2:kopf + 4])[0]
        if data[1] & 0x7F != PT_PCMU or len(data) <= kopf:
            return
        nutzlast = data[kopf:]
        if data[0] & 0x20:                             # Auffüllung
            nutzlast = nutzlast[:-nutzlast[-1]] if nutzlast[-1] <= len(nutzlast) else b""
        if not nutzlast:
            return
        if not self._gelernt:
            self._ziel, self._gelernt = addr, True
        ws = self._ws
        if ws is None:
            return
        self._chunk += 1
        nachricht = json.dumps({"event": "media", "streamSid": self.stream_sid, "media": {
            "track": "inbound", "chunk": str(self._chunk), "timestamp": str(int((time.monotonic() - self._t0) * 1000)),
            "payload": base64.b64encode(nutzlast).decode()}})
        asyncio.ensure_future(self._still_senden(ws, nachricht))

    @staticmethod
    async def _still_senden(ws, nachricht):
        try:
            await ws.send(nachricht)
        except Exception:
            pass

    # --- Steuerung aus anderen Fäden

    def _im_faden(self, f, *args):
        loop = self._loop
        if loop is not None and not loop.is_closed():
            try:
                loop.call_soon_threadsafe(f, *args)
                return
            except RuntimeError:
                pass
        f(*args)

    def ton_an(self, host_port: str) -> None:
        """Ton zwischen Asterisk (host:port der External Media) und Agent einschalten. Der Absender des ersten
        eingehenden Pakets gilt danach als Ziel (Asterisk antwortet symmetrisch)."""
        host, _, port = host_port.rpartition(":")

        def an():
            self._ziel, self._gelernt, self._ton = (host, int(port)), False, True
        self._im_faden(an)

    def ton_aus(self) -> None:
        """Ton aus (External Media weg), WebSocket bleibt offen"""
        def aus():
            self._ton, self._ziel, self._gelernt = False, None, False
            self._puffer.clear()
            self._gesendet = self._eingereiht
        self._im_faden(aus)

    def senden(self, nachricht: dict) -> None:
        """Nachricht an den Agent (z. B. telrise.ergebnis); ohne Verbindung still verworfen"""
        loop, ws = self._loop, self._ws
        if loop is None or ws is None or loop.is_closed():
            return
        try:
            asyncio.run_coroutine_threadsafe(self._still_senden(ws, json.dumps(nachricht)), loop)
        except RuntimeError:
            pass
