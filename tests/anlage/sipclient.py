"""Test-Telefon für die Testanlage: SIP über UDP, Digest, G.711 A-law, Halten, Replaces.

Nur Standardbibliothek. Als Ton sendet jedes Telefon ein festes A-law-Byte; so ist an der Gegenstelle eindeutig zu
erkennen, wen sie hört (Asterisk reicht A-law unverändert durch). Ohne +sip.instance, sonst entfernt Kamailio
andere Anmeldungen von derselben Adresse.
"""
from __future__ import annotations

import hashlib
import queue
import math
import re
import secrets
import socket
import ssl
import struct
import threading
import time
import urllib.parse

COMPACT = {"v": "via", "f": "from", "t": "to", "i": "call-id", "m": "contact", "l": "content-length",
           "c": "content-type", "k": "supported"}
SILENCE = {0xD5, 0x55}


def _md5(s: str) -> str:
    return hashlib.md5(s.encode()).hexdigest()


def digest_response(user, realm, password, method, uri, nonce, qop=None, nc="00000001", cnonce="") -> str:
    ha1, ha2 = _md5(f"{user}:{realm}:{password}"), _md5(f"{method}:{uri}")
    return _md5(f"{ha1}:{nonce}:{nc}:{cnonce}:{qop}:{ha2}" if qop else f"{ha1}:{nonce}:{ha2}")


def alaw(x: int) -> int:
    """16-Bit-Wert nach G.711 A-law"""
    sign = 0x80 if x >= 0 else 0
    m = min(x if x >= 0 else -x - 1, 32767) >> 4
    exp = max(m.bit_length() - 4, 0) if m > 15 else 0
    man = (m >> (exp - 1)) & 15 if exp > 1 else m & 15
    return (sign | exp << 4 | man) ^ 0x55


def hoerbar(hz: int) -> bytes:
    """20 ms Ton; hz muss ein Vielfaches von 50 sein, dann schließt jedes Paket ohne Sprung an"""
    return bytes(alaw(int(6000 * math.sin(2 * math.pi * hz * i / 8000))) for i in range(160))


class TlsSock:
    """Ersatz für den UDP-Socket eines Telefons: eine TLS-Verbindung zu einem Server (Apps am Rand-Proxy). sendto
    schreibt in die Verbindung (Adresse egal), recvfrom liefert je SIP-Nachricht (Content-Length) mit der Adresse des
    Servers. Zertifikat ungeprüft (selbstsigniert in der Testanlage)."""

    def __init__(self, local_ip: str, server: tuple[str, int]):
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
        roh = socket.create_connection(server, 10, source_address=(local_ip, 0))
        self.s = ctx.wrap_socket(roh, server_hostname="sip.anlage.test")
        self.s.settimeout(0.1)        # Lesen und Schreiben teilen sich die Sperre (ein SSL-Objekt, zwei Fäden)
        self.server, self.puffer, self.sperre = server, b"", threading.Lock()
        self.zu = False

    def getsockname(self):
        return self.s.getsockname()

    def sendto(self, daten: bytes, _addr=None) -> int:
        if self.zu:
            raise OSError("TLS-Verbindung geschlossen")
        with self.sperre:
            self.s.sendall(daten)
        return len(daten)

    def recvfrom(self, _n: int = 65535):
        while True:
            self.puffer = self.puffer.lstrip(b"\r\n")         # Keepalive (CRLF)
            kopf, trenner, rest = self.puffer.partition(b"\r\n\r\n")
            if trenner:
                m = re.search(rb"(?im)^(?:content-length|l)\s*:\s*(\d+)", kopf)
                laenge = int(m.group(1)) if m else 0
                if len(rest) >= laenge:
                    self.puffer = rest[laenge:]
                    return kopf + trenner + rest[:laenge], self.server
            if self.zu:
                raise OSError("TLS-Verbindung geschlossen")
            with self.sperre:
                try:
                    teil = self.s.recv(65535)
                except (TimeoutError, ssl.SSLWantReadError):
                    teil = None
            if teil is None:
                time.sleep(0.01)
                continue
            if not teil:
                self.zu = True
                raise OSError("TLS-Verbindung zu")
            self.puffer += teil

    def close(self) -> None:
        # unter der Sperre: Sonst schloss close() den Deskriptor mitten im recv des Lesefadens, der nächste Socket
        # des Tests bekam dieselbe Nummer, und SSL las dessen ersten 5 Bytes als TLS-Kopf (urllib sah „1.1 200 OK“,
        # RP6 im vollen Lauf)
        self.zu = True
        with self.sperre:
            try:
                self.s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            self.s.close()


class Message:
    def __init__(self, start: str, headers: list[tuple[str, str]], body: str):
        self.start, self.headers, self.body = start, headers, body
        parts = start.split(" ", 2)
        self.status = int(parts[1]) if parts[0] == "SIP/2.0" else None
        self.method, self.uri = (None, None) if self.status else (parts[0], parts[1])

    def all(self, name: str) -> list[str]:
        return [v for k, v in self.headers if k == name.lower()]

    def header(self, name: str) -> str:
        return next(iter(self.all(name)), "")


def parse_message(raw: bytes) -> Message:
    head, _, body = raw.decode("utf-8", "replace").partition("\r\n\r\n")
    lines = re.sub(r"\r\n[ \t]+", " ", head).split("\r\n")
    headers = []
    for line in lines[1:]:
        k, _, v = line.partition(":")
        k = k.strip().lower()
        headers.append((COMPACT.get(k, k), v.strip()))
    return Message(lines[0], headers, body)


def build_sdp(ip: str, port: int, hold: bool = False, direction: str = "") -> str:
    return "\r\n".join(["v=0", f"o=- {port} {int(time.time() * 1000)} IN IP4 {ip}", "s=-", f"c=IN IP4 {ip}", "t=0 0",
                        f"m=audio {port} RTP/AVP 8 101", "a=rtpmap:8 PCMA/8000",
                        "a=rtpmap:101 telephone-event/8000", "a=fmtp:101 0-16", "a=ptime:20",
                        "a=" + (direction or ("sendonly" if hold else "sendrecv")), ""])


def parse_sdp(sdp: str) -> tuple[str, int, str]:
    ip = re.search(r"^c=IN IP4 (\S+)", sdp, re.M).group(1)
    port = int(re.search(r"^m=audio (\d+)", sdp, re.M).group(1))
    d = re.search(r"^a=(sendrecv|sendonly|recvonly|inactive)", sdp, re.M)
    return ip, port, d.group(1) if d else "sendrecv"


def _tag(value: str) -> str:
    m = re.search(r";tag=([^;>\s]+)", value)
    return m.group(1) if m else ""


def _uri(value: str) -> str:
    m = re.search(r"<([^>]+)>", value)
    return m.group(1) if m else value.split(";")[0].strip()


def _addr(uri: str) -> tuple[str, int]:
    m = re.match(r"sips?:(?:[^@]*@)?([^:;>]+)(?::(\d+))?", uri)
    return m.group(1), int(m.group(2) or 5060)


def replaces(d: "Dialog", order: str) -> str:
    """rfc: to-tag = Tag der angesprochenen Seite (Asterisk). cme: so schicken es die Apps heute an die CME."""
    to, frm = (d.remote_tag, d.local_tag) if order == "rfc" else (d.local_tag, d.remote_tag)
    return f"{d.call_id};to-tag={to};from-tag={frm}"


class Dialog:
    def __init__(self, phone: "Phone", call_id: str):
        self.phone, self.call_id = phone, call_id
        self.local_tag, self.remote_tag = secrets.token_hex(5), ""
        self.state, self.status = "ringing", 0
        self.antwort = ""                          # Statuszeile der endgültigen Antwort auf den eigenen Anruf
        self.grund = ""                            # Reason im CANCEL
        self.refer_status = 0                      # Ausgang des Weiterverbindens (NOTIFY)
        self.anfragen: list[str] = []              # Anfragen der Gegenseite im Gespräch (Methoden, außer ACK/BYE/INVITE)
        self.provisional: list[int] = []           # vorläufige Antworten auf den eigenen Anruf
        self.cseq = 1
        self.target, self.routes = "", []
        self.local_uri, self.remote_uri = "", ""
        self.invite: Message | None = None         # eingehendes INVITE
        self.bye: Message | None = None            # BYE der Gegenseite
        self.invite_addr = None
        self.last_ack: bytes | None = None
        self.acked = threading.Event()
        self.cond = threading.Condition()
        self.heard: list[tuple[float, int]] = []
        self.tasten: queue.Queue[tuple[int, int, int]] = queue.Queue()     # Pakete für gedrückte Tasten
        self.last_rtp = 0.0
        self.remote_rtp, self.remote_dir, self.remote_sdp = None, "sendrecv", ""
        self.rtp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.rtp.bind((phone.local_ip, 0))
        self.rtp.settimeout(0.2)
        threading.Thread(target=self._rtp_in, daemon=True).start()
        threading.Thread(target=self._rtp_out, daemon=True).start()

    # ---- Zustand ----
    def _set(self, state: str) -> None:
        with self.cond:
            if self.state != "ended":
                self.state = state
            self.cond.notify_all()

    def wait_state(self, state: str, timeout: float = 5) -> bool:
        with self.cond:
            return self.cond.wait_for(lambda: self.state == state, timeout)

    def sdp(self, hold: bool = False, direction: str = "") -> str:
        s = build_sdp(self.phone.local_ip, self.rtp.getsockname()[1], hold, direction)
        if not self.phone.srtp:
            return s
        # SRTP nur im SDP: das Test-Telefon ver- und entschlüsselt den Ton nicht (Ablauf Z9). In der Antwort muss die
        # Nummer aus dem Angebot stehen, sonst kennt rtpengine die Schlüssel nicht
        m = re.search(r"a=crypto:(\d+) AES_CM_128_HMAC_SHA1_80 ", self.remote_sdp)
        return s.replace("RTP/AVP", "RTP/SAVP").replace(
            "a=rtpmap:8 ", f"a=crypto:{m[1] if m else 1} AES_CM_128_HMAC_SHA1_80 inline:{'a2tr' * 10}\r\na=rtpmap:8 ", 1)

    def media(self, body: str) -> None:
        if "m=audio" in body:
            self.remote_sdp = body
            ip, port, self.remote_dir = parse_sdp(body)
            self.remote_rtp = (ip, port)

    # ---- Ton ----
    def _rtp_out(self) -> None:
        seq, ssrc = 0, secrets.randbits(32)
        # fester Wert für die automatischen Abläufe: leicht wiederzuerkennen, unhörbar
        payload = hoerbar(self.phone.hz) if self.phone.hz else bytes([self.phone.tone]) * 160
        naechstes = time.monotonic()
        while self.state != "ended":
            if self.state == "up" and self.remote_rtp and self.remote_dir in ("sendrecv", "recvonly"):
                kopf, zeit, daten = 8, seq * 160, payload
                if not self.tasten.empty():
                    ziffer, nr, ende = self.tasten.get()
                    if ziffer >= 0:                # RFC 4733: der Zeitstempel bleibt der vom Anfang der Taste
                        if nr == 0:
                            beginn = zeit
                        kopf, zeit = 101 | (0x80 if nr == 0 else 0), beginn
                        daten = struct.pack("!BBH", ziffer, 0x8A if ende else 0x0A, (min(nr, 8) + 1) * 160)
                fremd = seq == 0 and self.phone.erstes_fremd
                try:
                    self.rtp.sendto(struct.pack("!BBHII", 0x80, kopf, 17589 if fremd else seq & 0xFFFF, zeit,
                                                ssrc ^ 0x5A5A5A5A if fremd else ssrc) + daten, self.remote_rtp)
                except OSError:
                    pass
                seq += 1
            naechstes = max(naechstes + 0.02, time.monotonic() - 0.1)     # fester Takt, sonst Lücken (Knacken)
            time.sleep(max(0.0, naechstes - time.monotonic()))

    def _rtp_in(self) -> None:
        while self.state != "ended":
            try:
                data = self.rtp.recv(2048)
            except OSError:
                continue
            self.last_rtp = time.time()
            p = data[12:]
            if len(p) >= 80 and data[1] & 0x7F == 8 and len(set(p)) == 1 and p[0] not in SILENCE:
                self.heard.append((time.time(), p[0]))
                del self.heard[:-200]
        self.rtp.close()

    def packets_recent(self) -> bool:
        return time.time() - self.last_rtp < 1

    def hears(self, timeout: float = 3) -> set[int]:
        """Töne, die ab jetzt ankommen: Ergebnis der ersten halben Sekunde, in der etwas zu hören ist (sonst leer)"""
        end = time.time() + timeout
        while time.time() < end:
            start = time.time()
            time.sleep(0.5)
            got = {b for t, b in list(self.heard) if t >= start}
            if got:
                return got
        return set()

    # ---- Aktionen ----
    def answer(self) -> None:
        raw = self.phone.response(self.invite, 200, "OK", self.local_tag, self.sdp())
        self._set("up")

        def send():
            wait = 0.5
            for _ in range(7):
                self.phone.sock.sendto(raw, self.invite_addr)
                if self.acked.wait(wait):
                    return
                wait = min(wait * 2, 4)
        threading.Thread(target=send, daemon=True).start()
        self.acked.wait(3)

    def dtmf(self, ziffern: str) -> None:
        """Tasten drücken (RFC 4733), je 180 ms mit 120 ms Pause; kehrt zurück, wenn alle gesendet sind"""
        for z in ziffern:
            for nr in range(11):                   # die letzten drei Pakete melden das Ende
                self.tasten.put(("0123456789*#".index(z), nr, nr >= 8))
            for _ in range(6):
                self.tasten.put((-1, 0, 0))
        while not self.tasten.empty() and self.state != "ended":
            time.sleep(0.02)

    def reject(self, code: int, reason: str = "Abgelehnt", contact: str = "") -> None:
        """Klingelnden Anruf ablehnen"""
        raw = self.phone.response(self.invite, code, reason, self.local_tag)
        if contact:
            raw = raw.replace(f"Contact: {self.phone.contact}".encode(), f"Contact: {contact}".encode())
        self.phone.sock.sendto(raw, self.invite_addr)
        self._set("ended")

    def redirect(self, number: str) -> None:
        """Knopf „Voicemail“ der Apps: 302 mit der Nummer der Voicemail"""
        self.reject(302, "Moved Temporarily", f"<sip:{number}@{self.phone.domain}>")

    def _reinvite(self, hold: bool) -> int:
        r = self.phone.in_dialog(self, "INVITE", self.sdp(hold))
        if r.status == 200:
            self.media(r.body)
            self._set("held" if hold else "up")
        return r.status

    def hold(self) -> int:
        return self._reinvite(True)

    def resume(self) -> int:
        return self._reinvite(False)

    def refer(self, number: str, replaces: str = "", davor: str = "") -> int:
        """Weiterverbinden: Gegenstelle zu number schicken bzw. in das Gespräch aus replaces()"""
        ziel = f"sip:{number}@{self.phone.domain}"
        if replaces:
            ziel += f"?{davor}Replaces=" + urllib.parse.quote(replaces, safe="")
        return self.phone.in_dialog(self, "REFER", extra=(f"Refer-To: <{ziel}>",)).status

    def hangup(self) -> None:
        if self.state == "ended":
            return
        if self.state == "ringing":
            if self.invite:
                self.phone.sock.sendto(self.phone.response(self.invite, 486, "Busy Here", self.local_tag), self.invite_addr)
            else:
                self.phone.cancel(self)
        else:
            self.phone.in_dialog(self, "BYE")
        self._set("ended")


class Phone:
    def __init__(self, device: str, number: str, password: str, server: tuple[str, int], domain: str, local_ip: str,
                 port: int, tone: int, nur_von: str = "", teilen: bool = False, verbinden: tuple[str, int] | None = None,
                 ohne_klammern: bool = False, tls: bool = False):
        """nur_von: Anfragen und Antworten nur von dieser Adresse erwartet (Telefone hinter dem Standort-Proxy), andere
        landen in fremd. teilen/verbinden: Port mit einem zweiten Telefon teilen (SO_REUSEADDR), Pakete nur von
        verbinden annehmen (connect)."""
        self.device, self.number, self.password, self.server = device, number, password, server
        self.domain, self.local_ip, self.port, self.tone = domain, local_ip, port, tone
        self.app = ""                                 # Parameter im Contact, mit denen sich die Apps zu erkennen geben
        self.kontakt_extra = ""                       # Parameter hinter <…> im Contact, z. B. +sip.instance
        self.ohne_klammern = ohne_klammern            # Contact "sip:…;transport=udp" ohne <…> (Parameter der Kopfzeile)
        self.nur_von, self.fremd = nur_von, []        # Absender, die nicht nur_von sind
        self.letzte: Message | None = None            # letzte endgültige Antwort auf REGISTER
        self.texte: list[str] = []                    # empfangene SIP-Nachrichten (MESSAGE)
        self.notifies: list[Message] = []             # Nachrichtenanzeige (Event: message-summary)
        self.dialog_notifies: list[Message] = []      # Leitungsanzeige (Event: dialog, abonnieren())
        self.notify_q: queue.Queue[Message] = queue.Queue()   # NOTIFY außerhalb eines Gesprächs (wait_notify)
        self.hz = 0                                   # > 0: hörbarer Ton für Menschen statt des festen Werts
        self.erstes_fremd = False                     # erstes RTP-Paket mit anderer SSRC und Folgenummer (wie Asterisk vor
                                                      # seiner nativen Brücke, Ablauf D10)
        self.dialogs: dict[str, Dialog] = {}
        self.incoming: queue.Queue[Dialog] = queue.Queue()
        self.pending: dict[str, queue.Queue] = {}
        self.answered: dict[str, bytes] = {}       # Branch -> letzte Antwort (Wiederholungen)
        self.reg_call_id, self.reg_cseq = secrets.token_hex(8), 0
        self.tls, self.srtp = tls, False
        if tls:
            self.sock = TlsSock(local_ip, server)
        else:
            self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            if teilen:
                self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            self.sock.bind((local_ip, port))
            if verbinden:
                self.sock.connect(verbinden)
        self.port = self.sock.getsockname()[1]
        self.running = True
        threading.Thread(target=self._receive, daemon=True).start()

    # ---- Nachrichten bauen ----
    @property
    def contact(self) -> str:
        if self.ohne_klammern:
            return f"sip:{self.number}@{self.local_ip}:{self.port};transport=udp"
        tp = ";transport=tls" if self.tls else ""
        return f"<sip:{self.number}@{self.local_ip}:{self.port}{tp}{self.app}>{self.kontakt_extra}"

    def _build(self, method, uri, frm, to, call_id, cseq, extra=(), body="", branch=None,
               ctype: str = "application/sdp") -> tuple[bytes, str]:
        branch = branch or "z9hG4bK" + secrets.token_hex(8)
        h = [f"{method} {uri} SIP/2.0", f"Via: SIP/2.0/{'TLS' if self.tls else 'UDP'} {self.local_ip}:{self.port};branch={branch};rport",
             "Max-Forwards: 70", f"From: {frm}", f"To: {to}", f"Call-ID: {call_id}", f"CSeq: {cseq} {method}",
             f"Contact: {self.contact}", "User-Agent: versuch-telefon", *extra]
        if body:
            h.append(f"Content-Type: {ctype}")
        return ("\r\n".join(h + [f"Content-Length: {len(body.encode())}", "", ""]) + body).encode(), branch

    def response(self, req: Message, code: int, reason: str, tag: str = "", body: str = "") -> bytes:
        h = [f"SIP/2.0 {code} {reason}"]
        h += [f"Via: {v}" for v in req.all("via")] + [f"Record-Route: {v}" for v in req.all("record-route")]
        to = req.header("to")
        if tag and not _tag(to):
            to += f";tag={tag}"
        h += [f"From: {req.header('from')}", f"To: {to}", f"Call-ID: {req.header('call-id')}",
              f"CSeq: {req.header('cseq')}", f"Contact: {self.contact}"]
        if body:
            h.append("Content-Type: application/sdp")
        return ("\r\n".join(h + [f"Content-Length: {len(body.encode())}", "", ""]) + body).encode()

    def _auth(self, r: Message, method: str, uri: str) -> str:
        name = "www-authenticate" if r.status == 401 else "proxy-authenticate"
        p = dict(re.findall(r'(\w+)="?([^",]+)"?', r.header(name)))
        qop = "auth" if "auth" in p.get("qop", "") else None
        cnonce = secrets.token_hex(4)
        resp = digest_response(self.device, p["realm"], self.password, method, uri, p["nonce"], qop, "00000001", cnonce)
        out = (f'Digest username="{self.device}", realm="{p["realm"]}", nonce="{p["nonce"]}", uri="{uri}", '
               f'response="{resp}", algorithm=MD5')
        if qop:
            out += f', qop=auth, nc=00000001, cnonce="{cnonce}"'
        return ("Authorization: " if r.status == 401 else "Proxy-Authorization: ") + out

    # ---- Transaktionen ----
    def _transact(self, raw: bytes, branch: str, addr, on_provisional=None, timeout: float = 70) -> Message | None:
        """Anfrage schicken, bis zur ersten Antwort wiederholen, endgültige Antwort zurückgeben"""
        q = self.pending[branch] = queue.Queue()
        end, wait, quiet = time.time() + timeout, 0.5, False
        self.sock.sendto(raw, addr)
        start = time.time()
        while time.time() < end:
            try:
                r = q.get(timeout=1 if quiet else wait)
            except queue.Empty:
                if not quiet:
                    if time.time() - start > 10:
                        return None
                    self.sock.sendto(raw, addr)
                    wait = min(wait * 2, 4)
                continue
            if r.status >= 200:
                return r
            quiet = True
            if on_provisional:
                on_provisional(r)
        return None

    def register(self, expires: int = 600, zusatz: tuple[str, ...] = ()) -> int:
        """zusatz: weitere Kopfzeilen (z. B. ein gefälschter Path)"""
        uri, me = f"sip:{self.domain}", f"<sip:{self.number}@{self.domain}>"
        extra, r = [f"Expires: {expires}", *zusatz], None
        for _ in range(2):
            self.reg_cseq += 1
            raw, br = self._build("REGISTER", uri, f"{me};tag={self.reg_call_id[:8]}", me, self.reg_call_id, self.reg_cseq, extra)
            r = self._transact(raw, br, self.server)
            if r is None or r.status != 401:
                break
            extra = [f"Expires: {expires}", *zusatz, self._auth(r, "REGISTER", uri)]
        self.letzte = r
        return r.status if r else 408

    def _digest(self, method: str, ziel: str, frm: str, to: str, cid: str, cseq: int, extra: list[str],
                routen: list[str] = (), body: str = "", ctype: str = "", auth: bool = True) -> tuple[Message | None, int]:
        """Anfrage außerhalb eines Gesprächs, bei 401/407 einmal mit Digest wiederholt. (Antwort, letzte CSeq)"""
        zusatz, r = list(extra), None
        for _ in (1, 2):
            cseq += 1
            raw, br = self._build(method, ziel, frm, to, cid, cseq, [f"Route: {x}" for x in routen] + zusatz, body,
                                  ctype=ctype or "application/sdp")
            r = self._transact(raw, br, _addr(_uri(routen[0])) if routen else self.server, timeout=12)
            if r is None or r.status not in (401, 407) or not auth:
                break
            zusatz = list(extra) + [self._auth(r, method, ziel)]
        return r, cseq

    def anfrage(self, method: str, nummer: str, body: str = "", ctype: str = "", extra: tuple[str, ...] = ()) -> Message | None:
        """Anfrage außerhalb eines Gesprächs an nummer mit Digest (z. B. der Alarm-REFER des 8845); endgültige Antwort"""
        uri, me = f"sip:{nummer}@{self.domain}", f"<sip:{self.number}@{self.domain}>"
        return self._digest(method, uri, f"{me};tag={secrets.token_hex(4)}", f"<{uri}>", secrets.token_hex(10), 0,
                            list(extra), body=body, ctype=ctype)[0]

    def subscribe(self, event: str = "dialog", expires: int = 3600, nummer: str = "", auth: bool = True) -> Message | None:
        """SUBSCRIBE wie das 8845 (Event dialog auf die eigene Nummer, mit Digest); endgültige Antwort oder None.
        nummer: andere Nummer in R-URI und To (Fälschung), auth=False: ohne Digest. Ein angenommenes dialog-Abo auf
        die eigene Nummer wird gemerkt (self.abo); weitere Aufrufe laufen in dessen Dialog, expires=0 beendet es."""
        eigen = event == "dialog" and nummer in ("", self.number) and auth
        uri, me = f"sip:{nummer or self.number}@{self.domain}", f"<sip:{self.number}@{self.domain}>"
        alt = getattr(self, "abo", None) if eigen else None
        cid, tag, to, ziel, routen, cseq = alt if alt else (secrets.token_hex(10), secrets.token_hex(4), f"<{uri}>", uri, [], 0)
        extra = [f"Event: {event}", *(["Accept: application/dialog-info+xml"] if event == "dialog" else []),
                 f"Expires: {expires}"]
        r, cseq = self._digest("SUBSCRIBE", ziel, f"{me};tag={tag}", to, cid, cseq, extra, routen, auth=auth)
        if eigen:
            if r and r.status < 300 and expires:
                self.abo = (cid, tag, r.header("to"), _uri(r.header("contact")) or uri,
                            list(reversed(self._split(r.all("record-route")))), cseq)
            else:
                self.abo = None
        return r

    def abonnieren(self, expires: int = 3600) -> int:
        """dialog-Abo auf die eigene Nummer (subscribe), Ergebnis: Status. expires=0 beendet das Abo."""
        if getattr(self, "abo", None) is None and not expires:
            return 200
        r = self.subscribe("dialog", expires)
        return r.status if r else 408

    def wait_notify(self, timeout: float = 5, event: str = "") -> Message | None:
        """nächstes NOTIFY außerhalb eines Gesprächs (mit event: nur dieses, andere werden übergangen)"""
        ende = time.time() + timeout
        while (rest := ende - time.time()) > 0:
            try:
                m = self.notify_q.get(timeout=rest)
            except queue.Empty:
                return None
            if not event or m.header("event").split(";")[0].strip().lower() == event:
                return m
        return None

    def call(self, number: str, replaces: str | None = None, extra: tuple[str, ...] = (), call_id: str = "",
             von: str = "", an: str = "") -> Dialog:
        """von: andere Nummer im From (Fälschung), an: anderer To als die R-URI (sip:… ohne <>, Fälschung)"""
        d = Dialog(self, call_id or secrets.token_hex(12))
        ziel = number if "@" in number else f"{number}@{self.domain}"     # Adresse (name@domain) oder Nummer
        d.remote_uri = f"<{an}>" if an else f"<sip:{ziel}>"
        d.local_uri = f"<sip:{von or self.number}@{self.domain}>"
        d.target = f"sip:{ziel}"
        self.dialogs[d.call_id] = d
        threading.Thread(target=self._call, args=(d, [*extra, *([f"Replaces: {replaces}"] if replaces else [])]), daemon=True).start()
        return d

    def _call(self, d: Dialog, extra: list[str]) -> None:
        uri, auth = d.target, []
        frm = f"{d.local_uri};tag={d.local_tag}"
        r = None
        for _ in range(2):
            raw, br = self._build("INVITE", uri, frm, d.remote_uri, d.call_id, d.cseq, extra + auth, d.sdp())
            d.out = (br, d.cseq, uri)
            r = self._transact(raw, br, self.server, lambda p: d.provisional.append(p.status))
            if r is None:
                break
            if r.status >= 300:
                self.sock.sendto(self._build("ACK", uri, frm, r.header("to"), d.call_id, d.cseq, branch=br)[0], self.server)
            if r.status != 407 or auth:
                break
            auth = [self._auth(r, "INVITE", uri)]
            d.cseq += 1
        d.status = r.status if r else 408
        d.antwort = r.start if r else ""
        if not r or r.status >= 300:
            d._set("ended")
            return
        d.remote_tag = _tag(r.header("to"))
        d.target = _uri(r.header("contact"))
        d.routes = list(reversed(self._split(r.all("record-route"))))
        d.media(r.body)
        self._ack(d, d.cseq)
        if d.state == "ended":                       # inzwischen aufgelegt
            self.in_dialog(d, "BYE")
        d._set("up")

    def cancel(self, d: Dialog) -> None:
        br, cseq, uri = d.out
        raw, _ = self._build("CANCEL", uri, f"{d.local_uri};tag={d.local_tag}", d.remote_uri, d.call_id, cseq, branch=br)
        self.sock.sendto(raw, self.server)

    @staticmethod
    def _split(values: list[str]) -> list[str]:
        return [x.strip() for v in values for x in re.split(r",\s*(?=<)", v)]

    def _hop(self, d: Dialog):
        return _addr(_uri(d.routes[0]) if d.routes else d.target)

    def _ack(self, d: Dialog, cseq: int) -> None:
        raw, _ = self._build("ACK", d.target, f"{d.local_uri};tag={d.local_tag}", f"{d.remote_uri};tag={d.remote_tag}",
                             d.call_id, cseq, [f"Route: {x}" for x in d.routes])
        d.last_ack = raw
        self.sock.sendto(raw, self._hop(d))

    def in_dialog(self, d: Dialog, method: str, body: str = "", extra: tuple[str, ...] = ()) -> Message:
        d.cseq += 1
        raw, br = self._build(method, d.target, f"{d.local_uri};tag={d.local_tag}", f"{d.remote_uri};tag={d.remote_tag}",
                              d.call_id, d.cseq, [f"Route: {x}" for x in d.routes] + list(extra), body)
        r = self._transact(raw, br, self._hop(d), timeout=12) or Message("SIP/2.0 408 Keine Antwort", [], "")
        if method == "INVITE" and r.status != 408:
            if r.status < 300:
                self._ack(d, d.cseq)
            else:
                self.sock.sendto(self._build("ACK", d.target, f"{d.local_uri};tag={d.local_tag}", r.header("to"),
                                             d.call_id, d.cseq, branch=br)[0], self._hop(d))
        return r

    def wait_incoming(self, timeout: float = 5) -> Dialog | None:
        try:
            return self.incoming.get(timeout=timeout)
        except queue.Empty:
            return None

    def close(self) -> None:
        for d in list(self.dialogs.values()):
            d.hangup()
        try:
            self.abonnieren(0)
            self.register(0)
        except OSError:         # Ziel nicht erreichbar (ICMP von einem früheren Paket): nur noch schließen
            pass
        self.running = False
        self.sock.close()

    # ---- Empfang ----
    def _receive(self) -> None:
        while self.running:
            try:
                raw, addr = self.sock.recvfrom(65535)
            except OSError:
                return
            # auch RTP, das noch an einen wiederverwendeten Port geht (beginnt nie mit einem Buchstaben)
            if len(raw) < 10 or not raw[:1].isalpha():
                continue
            if self.nur_von and addr[0] != self.nur_von:
                self.fremd.append(addr)
            m = parse_message(raw)
            try:
                if m.status:
                    self._on_response(m)
                else:
                    self._on_request(m, addr)
            except OSError:
                if self.running:
                    raise
                return                  # während close(): Socket schon zu

    def _on_response(self, m: Message) -> None:
        if "CANCEL" in m.header("cseq"):              # gleiche Branch wie das INVITE, ist aber nicht dessen Antwort
            return
        br = re.search(r"branch=([^;,\s]+)", m.header("via"))
        q = self.pending.get(br.group(1) if br else "")
        d = self.dialogs.get(m.header("call-id"))
        if m.status >= 200 and m.status < 300 and "INVITE" in m.header("cseq") and d and d.last_ack \
                and d.last_ack.find(f"CSeq: {m.header('cseq').split()[0]} ACK".encode()) > 0:
            self.sock.sendto(d.last_ack, self._hop(d))     # 200 wiederholt: ACK ging verloren
            return
        if q:
            q.put(m)

    def _reply(self, m: Message, addr, code: int, reason: str, tag: str = "", body: str = "") -> None:
        raw = self.response(m, code, reason, tag, body)
        self.answered[m.header("via")] = raw
        self.sock.sendto(raw, addr)

    def _on_request(self, m: Message, addr) -> None:
        d = self.dialogs.get(m.header("call-id"))
        if m.method == "ACK":
            if d:
                d.acked.set()
            return
        if m.method != "CANCEL" and m.header("via") in self.answered:
            self.sock.sendto(self.answered[m.header("via")], addr)
            return
        if m.method == "INVITE" and not _tag(m.header("to")):
            if d:
                return self._reply(m, addr, 482, "Loop Detected", d.local_tag)
            d = Dialog(self, m.header("call-id"))
            d.invite, d.invite_addr = m, addr
            d.remote_tag = _tag(m.header("from"))
            d.remote_uri = f"<{_uri(m.header('from'))}>"
            d.local_uri = f"<{_uri(m.header('to'))}>"
            d.target = _uri(m.header("contact"))
            d.routes = self._split(m.all("record-route"))
            d.media(m.body)
            self.dialogs[d.call_id] = d
            self._reply(m, addr, 180, "Ringing", d.local_tag)
            self.incoming.put(d)
        elif m.method == "INVITE" and d:
            d.media(m.body)
            mirror = {"sendonly": "recvonly", "recvonly": "sendonly"}.get(d.remote_dir, d.remote_dir)
            if d.state == "held" and mirror == "sendrecv":
                mirror = "sendonly"
            self._reply(m, addr, 200, "OK", d.local_tag, d.sdp(direction=mirror))
        elif m.method == "CANCEL":
            self._reply(m, addr, 200, "OK")
            if d and d.state == "ringing" and d.invite:
                self.sock.sendto(self.response(d.invite, 487, "Request Terminated", d.local_tag), d.invite_addr)
                d.grund = m.header("reason")
                d._set("ended")
        elif m.method == "BYE":
            self._reply(m, addr, 200 if d else 481, "OK" if d else "Kein Gespräch")
            if d:
                d.bye = m
                d._set("ended")
        else:
            if d:
                d.anfragen.append(m.method)
            if m.method == "MESSAGE":
                self.texte.append(m.body)
            if m.method == "NOTIFY" and m.header("event").startswith("message-summary"):
                self.notifies.append(m)
            if m.method == "NOTIFY" and m.header("event").split(";")[0].strip() == "dialog":
                self.dialog_notifies.append(m)
            if m.method in ("NOTIFY", "REFER") and not d:
                self.notify_q.put(m)
            self._reply(m, addr, 200, "OK")
            if m.method == "NOTIFY" and d and (r := re.match(r"SIP/2.0 (\d+)", m.body)):
                d.refer_status = max(d.refer_status, int(r.group(1)))
