"""KI-Assistent, Ton-Brücke (ki_bruecke.py) und ARI-Client (ari.py): Fake-Agent per websockets.serve, Fake-Asterisk
als UDP-Socket, Fake-ARI als HTTP-Server. Start: tests/run.sh test_ki_bruecke"""
import asyncio, base64, json, os, socket, struct, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from websockets.asyncio.server import serve

from ki_bruecke import Bruecke

PORTS = range(41500, 41504)


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


def warte(bed, s=3.0):
    ende = time.monotonic() + s
    while time.monotonic() < ende:
        if bed():
            return True
        time.sleep(0.01)
    return bed()


class Agent:
    """Fake-Agent: sammelt Nachrichten, schickt auf Wunsch etwas zurück"""

    def __init__(self, bereit=True):
        self.empfangen, self.ws, self.bereit = [], None, bereit
        self.loop = asyncio.new_event_loop()
        self.offen = threading.Event()
        self.faden = threading.Thread(target=self._lauf, daemon=True)
        self.faden.start()
        self.offen.wait(3)

    def _lauf(self):
        asyncio.set_event_loop(self.loop)
        self.loop.run_until_complete(self._start())
        self.loop.run_forever()

    async def _start(self):
        self.server = await serve(self._handler, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]
        self.offen.set()

    async def _handler(self, ws):
        self.ws = ws
        try:
            async for m in ws:
                d = json.loads(m)
                self.empfangen.append(d)
                if d.get("event") == "start" and self.bereit:
                    await ws.send(json.dumps({"event": "telrise.bereit"}))
        except Exception:
            pass

    @property
    def url(self):
        return f"ws://127.0.0.1:{self.port}"

    def senden(self, d):
        asyncio.run_coroutine_threadsafe(self.ws.send(json.dumps(d)), self.loop).result(2)

    def schliessen(self):
        asyncio.run_coroutine_threadsafe(self.ws.close(), self.loop).result(2)

    def events(self, art):
        return [d for d in self.empfangen if d.get("event") == art]

    def ende(self):
        async def zu():
            self.server.close()
        asyncio.run_coroutine_threadsafe(zu(), self.loop).result(2)
        self.loop.call_soon_threadsafe(self.loop.stop)


def asterisk():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 0))
    s.settimeout(0.5)
    return s


def rtp(seq, nutzlast, pt=0):
    return struct.pack("!BBHII", 0x80, pt, seq, seq * 160, 0x1234) + nutzlast


def empfange(s, n, s_max=2.0):
    pakete, ende = [], time.monotonic() + s_max
    while len(pakete) < n and time.monotonic() < ende:
        try:
            d, _ = s.recvfrom(2048)
            pakete.append((time.monotonic(), d))
        except socket.timeout:
            pass
    return pakete


def sitzung(agent, konfig=None):
    b = Bruecke("127.0.0.1", PORTS, agent.url)
    b.beendet_mit = []
    b.beendet = b.beendet_mit.append
    b.starten({"anrufer": "+4917012345"}, konfig or {"modell": "openai", "schluessel": "geheim-1"})
    check(b.bereit.wait(3), "Agent meldet bereit")
    return b


def ton_ein(b):
    a = asterisk()
    b.ton_an("127.0.0.1:%d" % a.getsockname()[1])
    return a


def test_start_und_konfig():
    agent = Agent()
    b = sitzung(agent)
    check(warte(lambda: len(agent.empfangen) >= 3), "drei Nachrichten am Agent")
    arten = [d["event"] for d in agent.empfangen[:3]]
    check(arten == ["connected", "start", "telrise.konfig"], f"Reihenfolge {arten}")
    st = agent.empfangen[1]
    check(st["start"]["streamSid"] == st["streamSid"] and st["start"]["callSid"], "streamSid und callSid")
    check(st["start"]["customParameters"] == {"anrufer": "+4917012345"}, "customParameters")
    check(st["start"]["mediaFormat"]["encoding"] == "audio/x-mulaw", "μ-law")
    check(agent.empfangen[2]["schluessel"] == "geheim-1", "Schlüssel in telrise.konfig")
    check(all("geheim-1" not in json.dumps(d) for d in agent.empfangen[:2]), "Schlüssel nur in telrise.konfig")
    b.stoppen()
    agent.ende()


def test_rtp_zu_media():
    agent = Agent()
    b = sitzung(agent)
    a = ton_ein(b)
    ziel = ("127.0.0.1", b.port)
    for i in range(3):
        a.sendto(rtp(i + 1, bytes([i]) * 160), ziel)
    check(warte(lambda: len(agent.events("media")) == 3), "3 media")
    m = agent.events("media")
    check([base64.b64decode(x["media"]["payload"]) for x in m] == [bytes([i]) * 160 for i in range(3)], "Nutzlast ohne RTP-Kopf")
    check(all(x["media"]["track"] == "inbound" for x in m), "track inbound")
    check([x["media"]["chunk"] for x in m] == ["1", "2", "3"], "chunk fortlaufend")
    check(all("timestamp" in x["media"] for x in m), "timestamp")
    b.stoppen()
    agent.ende()


def test_media_zu_rtp_takt():
    agent = Agent()
    b = sitzung(agent)
    a = ton_ein(b)
    agent.senden({"event": "media", "streamSid": "x", "media": {"payload": base64.b64encode(b"\x11" * 480).decode()}})
    p = empfange(a, 3)
    check(len(p) == 3, f"3 RTP-Pakete ({len(p)})")
    check(all(len(d) == 12 + 160 and d[1] & 0x7F == 0 for _, d in p), "160 Byte μ-law, PT 0")
    seqs = [struct.unpack("!H", d[2:4])[0] for _, d in p]
    check(seqs == [seqs[0], (seqs[0] + 1) & 0xFFFF, (seqs[0] + 2) & 0xFFFF], f"Folgenummern {seqs}")
    ts = [struct.unpack("!I", d[4:8])[0] for _, d in p]
    check(ts[1] - ts[0] == 160 and ts[2] - ts[1] == 160, "Zeitstempel +160")
    # Empfangszeit schwankt unter Last: über zwei Abstände messen
    check(p[2][0] - p[0][0] >= 0.036, f"Abstand ≥ 18 ms ({(p[2][0] - p[0][0]) * 500:.1f} ms im Mittel)")
    b.stoppen()
    agent.ende()


def test_ziel_ist_absender():
    agent = Agent()
    b = sitzung(agent)
    falsch = asterisk()
    b.ton_an("127.0.0.1:%d" % falsch.getsockname()[1])
    a = asterisk()
    a.sendto(rtp(1, b"\x00" * 160), ("127.0.0.1", b.port))
    check(warte(lambda: len(agent.events("media")) == 1), "eingehend angekommen")
    agent.senden({"event": "media", "media": {"payload": base64.b64encode(b"\x22" * 160).decode()}})
    check(len(empfange(a, 1)) == 1, "Ton geht an den Absender des ersten Pakets")
    b.stoppen()
    agent.ende()


def test_clear():
    agent = Agent()
    b = sitzung(agent)
    a = ton_ein(b)
    agent.senden({"event": "media", "media": {"payload": base64.b64encode(b"\x33" * 8000).decode()}})
    check(len(empfange(a, 2)) == 2, "Ton läuft")
    agent.senden({"event": "clear", "streamSid": "x"})
    time.sleep(0.1)
    while empfange(a, 1, 0.05):
        pass
    check(empfange(a, 1, 0.3) == [], "nach clear kein Ton mehr")
    b.stoppen()
    agent.ende()


def test_mark_nach_ton():
    agent = Agent()
    b = sitzung(agent)
    a = ton_ein(b)
    agent.senden({"event": "media", "media": {"payload": base64.b64encode(b"\x44" * 800).decode()}})
    agent.senden({"event": "mark", "mark": {"name": "satz1"}})
    t0 = time.monotonic()
    check(warte(lambda: agent.events("mark")), "mark kommt zurück")
    check(time.monotonic() - t0 >= 0.07, "erst nach dem Ton davor (5 × 20 ms)")
    check(agent.events("mark")[0]["mark"]["name"] == "satz1", "Name der Marke")
    check(len(empfange(a, 5)) == 5, "alle 5 Stücke gesendet")
    b.stoppen()
    agent.ende()


def test_puffer_hoechstens_10s():
    agent = Agent()
    b = sitzung(agent)
    ton_ein(b)
    agent.senden({"event": "media", "media": {"payload": base64.b64encode(b"\x55" * 160000).decode()}})
    check(warte(lambda: 0 < b.gepuffert() <= 80000), f"Puffer ≤ 10 s ({b.gepuffert()})")
    b.stoppen()
    agent.ende()


def test_dtmf_und_fremde_pakete_egal():
    agent = Agent()
    b = sitzung(agent)
    a = ton_ein(b)
    ziel = ("127.0.0.1", b.port)
    a.sendto(rtp(1, b"\x01\x02\x03\x04", pt=101), ziel)
    a.sendto(b"Muell", ziel)
    a.sendto(b"\x00" * 30, ziel)
    a.sendto(rtp(2, b"\x07" * 160), ziel)
    check(warte(lambda: len(agent.events("media")) == 1), "nur das μ-law-Paket")
    check(base64.b64decode(agent.events("media")[0]["media"]["payload"]) == b"\x07" * 160, "richtige Nutzlast")
    check(empfange(a, 1, 0.2) == [], "nichts zurückgesendet")
    check(b.beendet_mit == [], "kein Abbruch")
    b.stoppen()
    agent.ende()


def test_ton_aus_ton_an():
    agent = Agent()
    b = sitzung(agent)
    a1 = ton_ein(b)
    b.ton_aus()
    a1.sendto(rtp(1, b"\x00" * 160), ("127.0.0.1", b.port))
    time.sleep(0.2)
    check(agent.events("media") == [], "ohne Ton nichts zum Agent")
    a2 = ton_ein(b)
    agent.senden({"event": "media", "media": {"payload": base64.b64encode(b"\x66" * 160).decode()}})
    check(len(empfange(a2, 1)) == 1, "neue Zieladresse gilt")
    check(empfange(a1, 1, 0.2) == [], "alte Adresse bekommt nichts")
    a2.sendto(rtp(5, b"\x09" * 160), ("127.0.0.1", b.port))
    check(warte(lambda: len(agent.events("media")) == 1), "WebSocket blieb offen")
    check(b.beendet_mit == [], "kein Abbruch")
    b.stoppen()
    agent.ende()


def test_port_frei_nach_stoppen():
    agent = Agent()
    b = sitzung(agent)
    port = b.port
    check(port in PORTS, f"Port aus dem Bereich ({port})")
    b2 = sitzung(agent)
    check(b2.port != port, "zweite Sitzung anderer Port")
    b.stoppen()
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("0.0.0.0", port))
    s.close()
    check(warte(lambda: agent.events("stop")), "stop an den Agent")
    check(b.beendet_mit == [], "stoppen meldet kein beendet")
    b2.stoppen()
    agent.ende()


def test_keine_ports_frei():
    agent = Agent()
    belegt = []
    for p in PORTS:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.bind(("0.0.0.0", p))
        belegt.append(s)
    b = Bruecke("127.0.0.1", PORTS, agent.url)
    try:
        b.starten({}, {})
        check(False, "ohne freien Port Fehler")
    except OSError as e:
        check("Port" in str(e), f"Fehler nennt Port: {e}")
    for s in belegt:
        s.close()
    agent.ende()


def test_agent_weg():
    agent = Agent()
    b = sitzung(agent)
    agent.schliessen()
    check(warte(lambda: b.beendet_mit == ["agent"]), f"beendet('agent') {b.beendet_mit}")
    b.stoppen()
    check(b.beendet_mit == ["agent"], "nur einmal gemeldet")
    agent.ende()


def test_agent_nicht_erreichbar():
    b = Bruecke("127.0.0.1", PORTS, "ws://127.0.0.1:1")
    b.beendet_mit = []
    b.beendet = b.beendet_mit.append
    b.starten({}, {})
    check(warte(lambda: b.beendet_mit == ["agent"]), "Agent nicht erreichbar → beendet('agent')")
    check(not b.bereit.is_set(), "nicht bereit")
    b.stoppen()


def test_werkzeug_und_ergebnis():
    agent = Agent()
    b = sitzung(agent)
    aufrufe = []
    b.werkzeug = aufrufe.append
    agent.senden({"event": "telrise.werkzeug", "id": "w1", "name": "verfuegbar", "argumente": {"person": "Thomas"}})
    check(warte(lambda: aufrufe), "Werkzeug kommt an")
    check(aufrufe[0]["name"] == "verfuegbar" and aufrufe[0]["id"] == "w1", "Inhalt des Werkzeugs")
    b.senden({"event": "telrise.ergebnis", "id": "w1", "ergebnis": {"ok": True}})
    check(warte(lambda: agent.events("telrise.ergebnis")), "Ergebnis beim Agent")
    b.stoppen()
    agent.ende()


# ARI-Client gegen einen Fake-HTTP-Server

class FakeAri(BaseHTTPRequestHandler):
    anfragen = []

    def log_message(self, *a):
        pass

    def _antwort(self, code, daten=None):
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        roh = json.dumps(daten).encode() if daten is not None else b""
        self.send_header("Content-Length", str(len(roh)))
        self.end_headers()
        self.wfile.write(roh)

    def do_POST(self):
        FakeAri.anfragen.append(("POST", self.path, self.headers.get("Authorization")))
        if self.path.startswith("/ari/bridges?"):
            return self._antwort(200, {"id": "b1"})
        if self.path.startswith("/ari/channels/externalMedia"):
            return self._antwort(200, {"id": "em1", "channelvars": {"UNICASTRTP_LOCAL_ADDRESS": "10.0.0.1",
                                                                     "UNICASTRTP_LOCAL_PORT": "40210"}})
        if "/play?" in self.path:
            return self._antwort(201, {"id": "pb1"})
        if "/play/" in self.path:
            return self._antwort(201, {"id": self.path.split("/play/")[1].split("?")[0]})
        if "/weg/" in self.path:
            return self._antwort(404, {"message": "Channel not found"})
        self._antwort(204)

    def do_GET(self):
        FakeAri.anfragen.append(("GET", self.path, self.headers.get("Authorization")))
        if "/weg/" in self.path:
            return self._antwort(404, {"message": "Provided variable was not found"})
        self._antwort(200, {"value": "Thomas"})

    def do_DELETE(self):
        FakeAri.anfragen.append(("DELETE", self.path, self.headers.get("Authorization")))
        self._antwort(404 if "weg" in self.path else 204)


def test_ari_rest():
    from urllib.parse import parse_qs, urlsplit
    from ari import Ari, AriFehler
    srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeAri)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    ari = Ari(f"http://127.0.0.1:{srv.server_address[1]}", "telrise", "pw", "ki-empfang")
    FakeAri.anfragen.clear()
    ari.continue_("k1", "ki-empfang", "weiter", {"KI_NR": "21", "KI_NUR": "telefone"})
    a = FakeAri.anfragen
    check([x[1].split("?")[0] for x in a] == ["/ari/channels/k1/variable"] * 2 + ["/ari/channels/k1/continue"], f"Variablen vor continue {a}")
    q = parse_qs(urlsplit(a[2][1]).query)
    check(q == {"context": ["ki-empfang"], "extension": ["s"], "label": ["weiter"]}, f"continue {q}")
    check({parse_qs(urlsplit(x[1]).query)["variable"][0] for x in a[:2]} == {"KI_NR", "KI_NUR"}, "Namen der Variablen")
    check(all(x[2] and x[2].startswith("Basic ") for x in a), "Basic-Anmeldung")
    check(ari.bridge() == "b1", "bridge() liefert die ID")
    check("type=mixing" in FakeAri.anfragen[-1][1], "Mischbrücke")
    em = ari.external_media("10.0.0.2:41000")
    q = parse_qs(urlsplit(FakeAri.anfragen[-1][1]).query)
    check(em["id"] == "em1" and q["format"] == ["ulaw"] and q["encapsulation"] == ["rtp"] and q["transport"] == ["udp"]
          and q["direction"] == ["both"] and q["external_host"] == ["10.0.0.2:41000"] and q["app"] == ["ki-empfang"], f"externalMedia {q}")
    ari.moh("k1", True)
    check(FakeAri.anfragen[-1][:2] == ("POST", "/ari/channels/k1/moh"), "Wartemusik an")
    ari.moh("k1", False)
    check(FakeAri.anfragen[-1][:2] == ("DELETE", "/ari/channels/k1/moh"), "Wartemusik aus")
    ari.abonnieren("k1")
    a = FakeAri.anfragen[-1]
    check(a[:2] == ("POST", "/ari/applications/ki-empfang/subscription?eventSource=channel%3Ak1"), f"abonnieren {a}")
    check(ari.play("k1", "sound:/x/ki-verbinde-21") == "pb1", "play liefert die ID")
    q = parse_qs(urlsplit(FakeAri.anfragen[-1][1]).query)
    check(FakeAri.anfragen[-1][1].startswith("/ari/channels/k1/play?") and q["media"] == ["sound:/x/ki-verbinde-21"], "play")
    check(ari.play("k1", "sound:/x/a", "ki-pb-1") == "ki-pb-1", "play mit eigener ID")
    check(FakeAri.anfragen[-1][1].startswith("/ari/channels/k1/play/ki-pb-1?"), f"eigene Playback-ID {FakeAri.anfragen[-1]}")
    check(ari.lesen("k1", "KI_PERSON") == "Thomas", "Variable lesen")
    check(FakeAri.anfragen[-1][:2] == ("GET", "/ari/channels/k1/variable?variable=KI_PERSON"), "GET variable")
    check(ari.lesen("weg", "KI_PERSON") == "", "fehlende Variable leer")
    ari.bridge_loeschen("b1")
    check(FakeAri.anfragen[-1][:2] == ("DELETE", "/ari/bridges/b1"), "Bridge löschen")
    ari.hangup("weg")    # 404 beim Auflegen ist kein Fehler (Kanal schon weg)
    try:
        ari.answer("weg")
        check(False, "404 bei answer → AriFehler")
    except AriFehler as e:
        check(e.status == 404, "AriFehler.status")
    srv.shutdown()


def test_ari_ereignisse_wiederverbinden():
    from websockets.sync.server import serve as sserve
    from ari import Ari
    verbindungen = []

    def handler(ws):
        verbindungen.append(ws.request.path)
        ws.send(json.dumps({"type": "StasisStart", "channel": {"id": "k%d" % len(verbindungen)}}))
        if len(verbindungen) == 1:
            ws.close()
            return
        time.sleep(2)

    srv = sserve(handler, "127.0.0.1", 0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.socket.getsockname()[1]
    ari = Ari(f"http://127.0.0.1:{port}", "telrise", "pw", "ki-empfang")
    ari.WIEDER_S = 0.2
    erhalten = []
    ari.ereignisse(erhalten.append)
    check(warte(lambda: len([e for e in erhalten if e["type"] == "StasisStart"]) == 2, 5), f"wieder verbunden {erhalten}")
    arten = [e["type"] for e in erhalten]
    check(arten[:3] == ["StasisStart", "TelriseVerbindungVerloren", "StasisStart"], f"Verlust gemeldet {arten}")
    check(verbindungen[0].startswith("/ari/events?") and "app=ki-empfang" in verbindungen[0], f"Pfad {verbindungen[0]}")
    check("pw" not in verbindungen[0], "Kennwort nicht in der URL")
    ari.schliessen()
    srv.shutdown()


if __name__ == "__main__":
    for n, f in list(globals().items()):
        if n.startswith("test_"):
            f()
    print("alle ok")
