"""Lastgenerator für die Anlage ohne CME (tests/last/los.sh): viele Tischtelefone über UDP mit Digest, BLF-Abos und
Gesprächen mit echtem RTP (G.711 A-law, 50 Pakete je s und Richtung). Nur Standardbibliothek, für Softphones (APPS)
zusätzlich python3-cryptography: Sie melden sich über TCP an, sprechen SRTP und halten eine Ereignisverbindung offen.
Läuft im Docker-Netz der Testanlage (los.sh) oder auf einem anderen Rechner (ICH_IP, server.sh auf dem Server).

Jeder Prozess bedient seine Telefone in einer Schleife (selectors), der Hauptprozess verteilt Anrufe und wertet aus.
Alle Prozesse laufen auf einem Rechner, ihre Uhren (time.time) sind deshalb vergleichbar.
"""
from __future__ import annotations

import base64
import hashlib
import heapq
import hmac
import itertools
import json
import multiprocessing as mp
import multiprocessing.connection
import os
import random
import re
import resource
import secrets
import selectors
import socket
import struct
import threading
import time
import urllib.error
import urllib.request

from sipclient import _addr, _tag, _uri, digest_response, parse_message

HOST_IP, DOMAIN = os.environ["HOST_IP"], os.environ["SIP_DOMAIN"]
ICH = os.environ.get("ICH_IP") or HOST_IP        # eigene Adresse des Generators
APPS = int(os.environ.get("APPS", "0"))          # so viele der Telefone sind Softphones
SERVER = (HOST_IP, 5062)
WEB = f"http://{HOST_IP}:8080"
TELEFONE, BLF = int(os.environ["TELEFONE"]), int(os.environ["BLF"])
STUFEN = [int(x) for x in os.environ["STUFEN"].split()]
RATE, HALTEN = float(os.environ["RATE"]), float(os.environ["HALTEN"])
EXTERN, VIDEO, PROZESSE = int(os.environ["EXTERN"]), os.environ["VIDEO"] == "1", int(os.environ["PROZESSE"])
RTPE_VON, RTPE_BIS = (int(x) for x in os.environ["RTPE_PORTS"].split("-"))
ABO_RATE = float(os.environ["ABO_RATE"])
START = int(os.environ.get("START", "1001"))   # erste Nummer (mehrere Läufe an derselben Anlage)
KLINGELN = 2.0             # s bis zum Annehmen
AMT_NR = "+49302799900"    # nimmt an und schickt den Ton zurück (tests/anlage/amt)
EIGENE_NR = "+4961821111"
TON = bytes([0x77]) * 160
ERGEBNIS = os.environ.get("ERGEBNIS", "/ergebnis")


# ---------------------------------------------------------------- Telefone (je Prozess)
PORTS = [10000, 20000, 1]  # nächster, Ende, Schritt: nie im Bereich von rtpengine (gleicher Netzwerkraum)


def binden() -> socket.socket:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    for _ in range(10000):
        p = PORTS[0]
        PORTS[0] = p + PORTS[2] if p + PORTS[2] < PORTS[1] else 10000 + p % PORTS[2]
        try:
            s.bind((ICH, p))
            s.setblocking(False)
            return s
        except OSError:
            pass
    raise RuntimeError("kein freier Port für den Lastgenerator")


class Tcp:
    """TCP-Verbindung eines Softphones zu Kamailio, benutzbar wie der UDP-Socket (sendto, recvfrom je Nachricht)"""
    def __init__(self):
        self.s = socket.create_connection(SERVER, 10, (ICH, 0))
        self.s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.s.setblocking(False)
        self.puffer = b""
        self.fileno, self.getsockname = self.s.fileno, self.s.getsockname

    def sendto(self, roh: bytes, addr) -> None:
        self.s.send(roh)

    def recvfrom(self, n: int):
        while True:
            self.puffer = self.puffer.lstrip(b"\r\n")
            kopf, trenner, rest = self.puffer.partition(b"\r\n\r\n")
            if trenner:
                l = re.search(rb"(?im)^(?:content-length|l)\s*:\s*(\d+)", kopf)
                laenge = int(l.group(1)) if l else 0
                if len(rest) >= laenge:
                    self.puffer = rest[laenge:]
                    return kopf + trenner + rest[:laenge], SERVER
            d = self.s.recv(65536)                         # BlockingIOError: nichts mehr da
            if not d:
                raise OSError("Verbindung beendet")
            self.puffer += d


class Srtp:
    """AES_CM_128_HMAC_SHA1_80 für eine Richtung (RFC 3711), Folgenummern ab 0, kurze Gespräche (ROC 0)"""
    def __init__(self, schluessel: bytes):
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
        self.neu = lambda k, iv: Cipher(algorithms.AES(k), modes.CTR(iv)).encryptor()
        k, salz = schluessel[:16], int.from_bytes(schluessel[16:30], "big")
        ab = lambda label, n: self.neu(k, ((salz ^ label << 48) << 16).to_bytes(16, "big")).update(bytes(n))
        self.k, self.a, self.salz = ab(0, 16), ab(1, 20), int.from_bytes(ab(2, 14), "big")

    def packen(self, kopf: bytes, ton: bytes, ssrc: int, seq: int) -> bytes:
        iv = (self.salz << 16) ^ (ssrc << 64) ^ (seq << 16)
        p = kopf + self.neu(self.k, iv.to_bytes(16, "big")).update(ton)
        return p + hmac.new(self.a, p + b"\0\0\0\0", hashlib.sha1).digest()[:10]

    def echt(self, p: bytes) -> bool:
        return hmac.compare_digest(hmac.new(self.a, p[:-10] + b"\0\0\0\0", hashlib.sha1).digest()[:10], p[-10:])


class Ruf:
    def __init__(self, tel: "Tel", cid: str):
        self.tel, self.cid, self.ltag, self.rtag = tel, cid, secrets.token_hex(4), ""
        self.cseq, self.ziel, self.routen, self.lokal, self.fern = 1, "", [], "", ""
        self.steht, self.ende = False, False
        self.nr, self.beginn, self.klingelt = 0, 0.0, 0.0
        self.inv = self.inv_addr = self.ok = self.ack = None
        self.rtp_ziel = None
        self.rtp = binden()
        self.seq, self.ssrc = 0, secrets.randbits(32)
        self.rein, self.letztes, self.luecke = 0, 0.0, 0.0
        self.geheim, self.zeile, self.raus, self.herein, self.falsch = secrets.token_bytes(30), "1", None, None, 0
        if tel.app:
            self.raus = Srtp(self.geheim)


class Tel:
    def __init__(self, name: str, nr: str, pw: str, app: bool = False):
        self.name, self.nr, self.pw, self.app = name, nr, pw, app
        self.sock = Tcp() if app else binden()
        self.port = self.sock.getsockname()[1]
        self.via = "TCP" if app else "UDP"
        self.kontakt = f"<sip:{nr}@{ICH}:{self.port}" + (";transport=tcp;telrise-srtp=1>" if app else ">")
        self.regcid, self.rufe = secrets.token_hex(8), {}


class Arbeiter:
    def __init__(self, rohr, telefone):
        self.rohr = rohr
        self.tel = {t[1]: Tel(*t) for t in telefone}
        self.sel = selectors.DefaultSelector()
        self.sel.register(rohr, selectors.EVENT_READ, ("rohr", None))
        for t in self.tel.values():
            self.sel.register(t.sock, selectors.EVENT_READ, ("sip", t))
        self.trans: dict[str, dict] = {}
        self.heap, self.zaehler = [], itertools.count()
        self.eimer: list[set[Ruf]] = [set() for _ in range(4)]
        self.rufe: dict[int, Ruf] = {}
        self.wiederholt, self.spaet, self.blf = 0, 0.0, []

    # ---- Zeit und Transaktionen
    def spaeter(self, s: float, f, *a) -> None:
        heapq.heappush(self.heap, (time.monotonic() + s, next(self.zaehler), f, a))

    def anfrage(self, t: Tel, methode, uri, frm, to, cid, cseq, cb, extra=(), body="", addr=SERVER, auth=True, frist=32.0):
        br = "z9hG4bK" + secrets.token_hex(8)
        kopf = [f"{methode} {uri} SIP/2.0", f"Via: SIP/2.0/{t.via} {ICH}:{t.port};branch={br};rport", "Max-Forwards: 70",
                f"From: {frm}", f"To: {to}", f"Call-ID: {cid}", f"CSeq: {cseq} {methode}",
                f"Contact: {t.kontakt}", "User-Agent: lasttest", *extra]
        if body:
            kopf.append("Content-Type: application/sdp")
        roh = ("\r\n".join(kopf + [f"Content-Length: {len(body)}", "", ""]) + body).encode()
        self.trans[br] = {"t": t, "roh": roh, "addr": addr, "cb": cb, "bis": time.monotonic() + frist, "warten": 0.5,
                          "ruhig": False, "neu": (methode, uri, frm, to, cid, cseq, extra, body, addr, auth, frist)}
        self.senden(t.sock, roh, addr)
        self.spaeter(0.5, self.nochmal, br)
        return br

    @staticmethod
    def senden(sock, roh, addr) -> None:
        try:
            sock.sendto(roh, addr)
        except OSError:
            pass

    def nochmal(self, br: str) -> None:
        x = self.trans.get(br)
        if not x:
            return
        if time.monotonic() > x["bis"]:
            del self.trans[br]
            return x["cb"](None)
        if not x["ruhig"] and not x["t"].app:
            self.wiederholt += 1
            self.senden(x["t"].sock, x["roh"], x["addr"])
            x["warten"] = min(x["warten"] * 2, 4)
        self.spaeter(x["warten"], self.nochmal, br)

    def antwort(self, t: Tel, m) -> None:
        br = re.search(r"branch=([^;,\s]+)", m.header("via"))
        x = self.trans.get(br.group(1) if br else "")
        if not x:
            r = t.rufe.get(m.header("call-id"))
            if r and r.ack and m.status == 200 and "INVITE" in m.header("cseq"):
                self.senden(t.sock, *r.ack)               # 200 wiederholt
            return
        if m.status < 200:
            x["ruhig"] = True
            if m.status == 180 and "INVITE" in m.header("cseq"):
                r = t.rufe.get(m.header("call-id"))
                if r and not r.klingelt:
                    r.klingelt = time.time()
            return
        del self.trans[br.group(1)]
        methode, uri, frm, to, cid, cseq, extra, body, addr, auth, frist = x["neu"]
        if methode == "INVITE" and m.status >= 300:
            ack = "\r\n".join([f"ACK {uri} SIP/2.0", f"Via: SIP/2.0/{t.via} {ICH}:{t.port};branch={br.group(1)};rport",
                               "Max-Forwards: 70", f"From: {frm}", f"To: {m.header('to')}", f"Call-ID: {cid}",
                               f"CSeq: {cseq} ACK", "Content-Length: 0", "", ""])
            self.senden(t.sock, ack.encode(), addr)
        if m.status in (401, 407) and auth:
            p = dict(re.findall(r'(\w+)="?([^",]+)"?', m.header("www-authenticate" if m.status == 401 else "proxy-authenticate")))
            qop, cn = ("auth" if "auth" in p.get("qop", "") else None), secrets.token_hex(4)
            a = (f'Digest username="{t.name}", realm="{p["realm"]}", nonce="{p["nonce"]}", uri="{uri}", algorithm=MD5, response="'
                 + digest_response(t.name, p["realm"], t.pw, methode, uri, p["nonce"], qop, "00000001", cn) + '"')
            if qop:
                a += f', qop=auth, nc=00000001, cnonce="{cn}"'
            if methode == "INVITE" and (r := t.rufe.get(cid)):
                r.cseq = cseq + 1
            self.anfrage(t, methode, uri, frm, to, cid, cseq + 1, x["cb"],
                         (*extra, ("Authorization: " if m.status == 401 else "Proxy-Authorization: ") + a), body, addr, False, frist)
            return
        x["cb"](m)

    # ---- Anmelden und Abonnieren
    def anmelden(self, t: Tel) -> None:
        ich, los = f"<sip:{t.nr}@{DOMAIN}>", time.time()
        self.anfrage(t, "REGISTER", f"sip:{DOMAIN}", f"{ich};tag={t.regcid[:8]}", ich, t.regcid, 1,
                     lambda m: self.rohr.send(("angemeldet", m.status if m else 408, time.time() - los)), ("Expires: 7200",))

    def abonnieren(self, t: Tel, ziel: str) -> None:
        uri, los = f"sip:{ziel}@{DOMAIN}", time.time()
        self.anfrage(t, "SUBSCRIBE", uri, f"<sip:{t.nr}@{DOMAIN}>;tag={secrets.token_hex(4)}", f"<{uri}>", secrets.token_hex(10), 1,
                     lambda m: self.rohr.send(("abonniert", m.status if m else 408, time.time() - los)),
                     ("Event: presence", "Accept: application/pidf+xml", "Expires: 7200"))

    # ---- Gespräche
    def sdp(self, r: Ruf) -> str:
        p = r.rtp.getsockname()[1]
        z = ["v=0", f"o=- {p} {p} IN IP4 {ICH}", "s=-", f"c=IN IP4 {ICH}", "t=0 0", f"m=audio {p} RTP/{'S' * r.tel.app}AVP 8 101",
             "a=rtpmap:8 PCMA/8000", "a=rtpmap:101 telephone-event/8000", "a=ptime:20", "a=sendrecv"]
        if r.tel.app:
            z.append(f"a=crypto:{r.zeile} AES_CM_128_HMAC_SHA1_80 inline:{base64.b64encode(r.geheim).decode()}")
        if VIDEO:          # nur ausgehandelt, es fließt kein Bild (belegt aber die Ports)
            z += ["m=video 9 RTP/AVP 97", "a=rtpmap:97 H264/90000", "a=fmtp:97 profile-level-id=42801F;packetization-mode=1", "a=sendrecv"]
        return "\r\n".join(z + [""])

    def medien(self, r: Ruf, body: str) -> None:
        c, p = re.search(r"^c=IN IP4 (\S+)", body, re.M), re.search(r"^m=audio (\d+)", body, re.M)
        if c and p:
            r.rtp_ziel = (c.group(1), int(p.group(1)))
        k = re.search(r"^a=crypto:(\d+) AES_CM_128_HMAC_SHA1_80 inline:([A-Za-z0-9+/=]+)", body, re.M)
        if r.tel.app and k:
            r.zeile, r.herein = k.group(1), Srtp(base64.b64decode(k.group(2)))

    def steht(self, r: Ruf) -> None:
        if r.steht or r.ende:
            return
        r.steht, r.letztes = True, time.monotonic()
        min(self.eimer, key=len).add(r)
        self.sel.register(r.rtp, selectors.EVENT_READ, ("rtp", r))

    def weg(self, r: Ruf) -> None:
        if r.ende:
            return
        r.ende = True
        for e in self.eimer:
            e.discard(r)
        if r.steht:
            self.sel.unregister(r.rtp)
        r.rtp.close()
        self.rufe.pop(r.nr, None)
        self.spaeter(5, r.tel.rufe.pop, r.cid, None)

    def anrufen(self, nr: int, von: str, an: str) -> None:
        t = self.tel[von]
        r = Ruf(t, secrets.token_hex(12))
        r.nr, r.beginn = nr, time.time()
        r.lokal, r.fern, r.ziel = f"<sip:{von}@{DOMAIN}>", f"<sip:{an}@{DOMAIN}>", f"sip:{an}@{DOMAIN}"
        t.rufe[r.cid], self.rufe[nr] = r, r

        def fertig(m) -> None:
            if not m or m.status >= 300:
                self.rohr.send(("ruf", nr, m.status if m else 408, 0.0, 0.0))
                return self.weg(r)
            r.rtag, r.ziel = _tag(m.header("to")), _uri(m.header("contact"))
            r.routen = list(reversed([x.strip() for v in m.all("record-route") for x in re.split(r",\s*(?=<)", v)]))
            self.medien(r, m.body)
            hop = _addr(_uri(r.routen[0]) if r.routen else r.ziel)
            ack = "\r\n".join([f"ACK {r.ziel} SIP/2.0", f"Via: SIP/2.0/{t.via} {ICH}:{t.port};branch=z9hG4bK{secrets.token_hex(8)};rport",
                               "Max-Forwards: 70", *[f"Route: {x}" for x in r.routen], f"From: {r.lokal};tag={r.ltag}",
                               f"To: {r.fern};tag={r.rtag}", f"Call-ID: {r.cid}", f"CSeq: {r.cseq} ACK", "Content-Length: 0", "", ""])
            r.ack = (ack.encode(), hop)
            self.senden(t.sock, *r.ack)
            self.steht(r)
            self.rohr.send(("ruf", nr, 200, (r.klingelt or time.time()) - r.beginn, time.time() - r.beginn))
        self.anfrage(t, "INVITE", r.ziel, f"{r.lokal};tag={r.ltag}", r.fern, r.cid, 1, fertig, body=self.sdp(r), frist=40)

    def auflegen(self, nr: int) -> None:
        r = self.rufe.get(nr)
        if not r or not r.steht:
            return
        self.anfrage(r.tel, "BYE", r.ziel, f"{r.lokal};tag={r.ltag}", f"{r.fern};tag={r.rtag}", r.cid, r.cseq + 1, lambda m: None,
                     tuple(f"Route: {x}" for x in r.routen), addr=_addr(_uri(r.routen[0]) if r.routen else r.ziel))
        self.weg(r)

    def bescheid(self, t: Tel, m, addr, code: int, text: str, tag: str = "", body: str = "") -> bytes:
        to = m.header("to")
        if tag and not _tag(to):
            to += f";tag={tag}"
        z = [f"SIP/2.0 {code} {text}", *[f"Via: {v}" for v in m.all("via")], *[f"Record-Route: {v}" for v in m.all("record-route")],
             f"From: {m.header('from')}", f"To: {to}", f"Call-ID: {m.header('call-id')}", f"CSeq: {m.header('cseq')}",
             f"Contact: {t.kontakt}"]
        if body:
            z.append("Content-Type: application/sdp")
        roh = ("\r\n".join(z + [f"Content-Length: {len(body)}", "", ""]) + body).encode()
        self.senden(t.sock, roh, addr)
        return roh

    def annehmen(self, r: Ruf) -> None:
        if r.ende:
            return
        r.ok = self.bescheid(r.tel, r.inv, r.inv_addr, 200, "OK", r.ltag, self.sdp(r))
        self.steht(r)
        self.spaeter(0.5, self.ok_nochmal, r, 0.5)

    def ok_nochmal(self, r: Ruf, warten: float) -> None:
        if r.ok and not r.ende and warten < 8 and not r.tel.app:
            self.wiederholt += 1
            self.senden(r.tel.sock, r.ok, r.inv_addr)
            self.spaeter(warten * 2, self.ok_nochmal, r, warten * 2)

    def eingang(self, t: Tel, m, addr) -> None:
        r = t.rufe.get(m.header("call-id"))
        if m.method == "ACK":
            if r:
                r.ok = None
        elif m.method == "NOTIFY":
            self.bescheid(t, m, addr, 200, "OK")
            if m.header("event").startswith("presence") and "alerting" in m.body:
                e = re.search(r'entity="sip:(\d+)@', m.body)
                if e:
                    self.blf.append((e.group(1), t.nr, time.time()))
        elif m.method == "INVITE" and not _tag(m.header("to")):
            if r:
                return                                     # Wiederholung, 180/200 folgt ohnehin
            r = Ruf(t, m.header("call-id"))
            r.inv, r.inv_addr = m, addr
            self.medien(r, m.body)
            t.rufe[r.cid] = r
            self.blf.append((t.nr, "", time.time()))       # ab hier klingelt es
            self.bescheid(t, m, addr, 180, "Ringing", r.ltag)
            self.spaeter(KLINGELN, self.annehmen, r)
        elif m.method == "INVITE":
            if r and not r.ende:
                self.medien(r, m.body)
                self.bescheid(t, m, addr, 200, "OK", r.ltag, self.sdp(r))
            else:
                self.bescheid(t, m, addr, 481, "Kein Gespraech")
        elif m.method in ("BYE", "CANCEL"):
            self.bescheid(t, m, addr, 200, "OK")
            if r and not r.ende:
                if r.nr:                                   # Anrufer: nicht wir haben aufgelegt
                    self.rohr.send(("abbruch", r.nr))
                if m.method == "CANCEL" and r.inv and not r.steht:
                    self.bescheid(t, r.inv, r.inv_addr, 487, "Request Terminated", r.ltag)
                self.weg(r)
        else:
            self.bescheid(t, m, addr, 200, "OK")

    # ---- Schleife
    def befehl(self, b) -> None:
        if b[0] == "anmelden":
            for t in self.tel.values():
                self.anmelden(t)
        elif b[0] == "abo":
            alle = [(nr, z) for nr, ziele in b[1].items() for z in ziele]
            random.shuffle(alle)
            for i, (nr, z) in enumerate(alle):             # ABO_RATE je s über alle Prozesse, 0 = alle zugleich
                self.spaeter(i * PROZESSE / ABO_RATE if ABO_RATE else 0, self.abonnieren, self.tel[nr], z)
        elif b[0] == "ruf":
            self.anrufen(*b[1:])
        elif b[0] == "auflegen":
            self.auflegen(b[1])
        elif b[0] == "messen":                             # Fenster beginnt
            for e in self.eimer:
                for r in e:
                    r.rein, r.falsch, r.luecke, r.letztes = 0, 0, 0.0, time.monotonic()
            self.spaet = 0.0
        elif b[0] == "stand":
            jetzt = time.monotonic()
            # Ziel des Tons nicht HOST_IP: rtpengine fehlte (Ports aus), das Telefon bekam die Adresse von Asterisk im
            # Docker-Netz. Hier erreichbar, im echten LAN nicht: zählt als stumm
            self.rohr.send(("stand", [(r.rein if r.rtp_ziel and r.rtp_ziel[0] == HOST_IP and r.falsch < 3 and (r.herein or not r.tel.app) else -1, max(r.luecke, jetzt - r.letztes)) for e in self.eimer for r in e],
                            self.wiederholt, self.spaet, self.blf))
            self.wiederholt, self.blf = 0, []

    def lauf(self) -> None:
        takt, i = time.monotonic(), 0
        while True:
            jetzt = time.monotonic()
            if jetzt >= takt:                              # alle 5 ms ein Viertel der Gespräche: 50 Pakete je s
                self.spaet = max(self.spaet, jetzt - takt)
                for r in self.eimer[i % 4]:
                    if r.rtp_ziel:
                        kopf = struct.pack("!BBHII", 0x80, 8, r.seq & 0xFFFF, r.seq * 160 & 0xFFFFFFFF, r.ssrc)
                        self.senden(r.rtp, r.raus.packen(kopf, TON, r.ssrc, r.seq) if r.raus else kopf + TON, r.rtp_ziel)
                        r.seq += 1
                i, takt = i + 1, takt + 0.005
                if jetzt - takt > 1:
                    takt = jetzt
            while self.heap and self.heap[0][0] <= jetzt:
                _, _, f, a = heapq.heappop(self.heap)
                f(*a)
            for k, _ in self.sel.select(max(0.0, min(takt, self.heap[0][0] if self.heap else takt) - time.monotonic())):
                art, x = k.data
                if art == "rohr":
                    b = self.rohr.recv()
                    if b[0] == "ende":
                        return
                    self.befehl(b)
                elif art == "rtp":
                    if x.ende:
                        continue
                    for _ in range(10):
                        try:
                            paket = x.rtp.recv(2048)
                        except OSError:
                            break
                        n = time.monotonic()
                        if x.herein and x.rein < 3 and not x.herein.echt(paket):   # Stichprobe; einzelne dürfen noch den alten Schlüssel haben
                            x.falsch += 1
                        x.rein += 1
                        x.luecke, x.letztes = max(x.luecke, n - x.letztes), n
                else:
                    for _ in range(20):
                        try:
                            roh, addr = x.sock.recvfrom(65535)
                        except OSError:
                            break
                        if len(roh) > 10 and b"SIP/2.0" in roh:
                            m = parse_message(roh)
                            if m.status:
                                self.antwort(x, m)
                            else:
                                self.eingang(x, m, addr)


def arbeiter(rohr, telefone, p: int) -> None:
    PORTS[0], PORTS[2] = 10000 + p, PROZESSE
    Arbeiter(rohr, telefone).lauf()


# ---------------------------------------------------------------- Einrichten über die Schnittstelle von telrise
def ruf(methode: str, pfad: str, daten=None) -> dict:
    r = urllib.request.Request(WEB + pfad, method=methode, data=None if daten is None else json.dumps(daten).encode(),
                               headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=120) as a:
            return json.loads(a.read())
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"{methode} {pfad}: {e.code} {e.read().decode()[:300]}") from None


SCHLUESSEL = [""]


def client(pfad: str, frist: float = 60) -> dict:
    """Aufruf wie eine App, mit dem App-Schlüssel"""
    r = urllib.request.Request(WEB + pfad, headers={"Authorization": "Bearer " + SCHLUESSEL[0]})
    with urllib.request.urlopen(r, timeout=frist) as a:
        return json.loads(a.read())


def ereignisse(nummern: list[str], schluessel: str, rohr) -> None:
    """Je Softphone eine dauernd offene Ereignisverbindung (Long-Poll mit Liste Kollegen), dazu je s ein /healthz"""
    SCHLUESSEL[0] = schluessel
    zahl, sperre = {"fehler": 0, "offen": 0, "runden": 0}, threading.Lock()

    def app(nr: str) -> None:
        seit, stand = 0, 0
        while True:
            los = time.time()
            try:
                with sperre:
                    zahl["offen"] += 1
                a = client(f"/client/v1/events?ext={nr}&device=LAST{nr}&since={seit}&praesenz={stand}&wait=25", 60)
                seit, neu = a["last"], a["praesenz"]
                if neu != stand:
                    client(f"/client/v1/praesenz?ext={nr}", 60)       # wie die App bei offener Liste
                stand = neu
            except (OSError, ValueError, KeyError):
                with sperre:
                    zahl["fehler"] += 1
                time.sleep(2)
            finally:
                with sperre:
                    zahl["offen"] -= 1
                    zahl["runden"] += 1
            time.sleep(max(0.0, 0.2 - (time.time() - los)))
    threading.stack_size(256 * 1024)
    for nr in nummern:
        threading.Thread(target=app, args=(nr,), daemon=True).start()
        time.sleep(0.02)
    zeiten = []
    while True:
        los = time.time()
        try:
            urllib.request.urlopen(WEB + "/healthz", timeout=30).read()
        except OSError:
            zahl["fehler"] += 1
        zeiten.append(time.time() - los)
        if rohr.poll(1):
            rohr.recv()
            rohr.send((dict(zahl), zeiten))
            zeiten = []
            zahl["fehler"] = zahl["runden"] = 0


def einrichten() -> list[tuple[str, str, str]]:
    for _ in range(90):
        try:
            urllib.request.urlopen(WEB + "/healthz", timeout=2).read()
            if not ruf("GET", "/api/anlage")["meldung"]:
                break
        except (OSError, RuntimeError):
            pass
        time.sleep(1)
    if EXTERN:
        ruf("PUT", "/api/anlage/leitung/neu", {"name": "Amt", "art": "provider", "standort": 1, "host": os.environ["AMT"],
                                               "ausland": 0, "minuten": 1440, "gleichzeitig": 50, "benutzer": "konto1",
                                               "kennwort": os.environ["AMT_KENNWORT"]})
        ruf("PUT", f"/api/anlage/anschluss/{START}", {"neu": True, "name": f"Last {START}", "standort": 1})
        ruf("PUT", f"/api/anlage/rufnummer/{EIGENE_NR}", {"neu": True, "leitung": 1, "ziel": str(START)})
    aus, los, zuletzt = [], time.time(), time.time()
    for i in range(TELEFONE):
        nr = str(START + i)
        ruf("PUT", f"/api/anlage/anschluss/{nr}", {"neu": not (EXTERN and i == 0), "name": f"Last {nr}", "standort": 1,
                                                   **({"abgehend": EIGENE_NR} if EXTERN else {})})
        ruf("POST", "/api/phoneapp/mobiles", {"name": f"LAST{nr}", "dn": nr, "art": "app" if i < APPS else "telefon"})
        if i < APPS:
            SCHLUESSEL[0] = SCHLUESSEL[0] or ruf("POST", "/api/phoneapp/geheimnisse", {})["token"]
            pw = client(f"/client/v1/info?ext={nr}&device=LAST{nr}")["mobile_auth"]["password"]
        else:
            pw = ruf("GET", f"/api/phoneapp/mobiles/LAST{nr}/zugang")["password"]
        aus.append((f"LAST{nr}", nr, pw, i < APPS))
        if (i + 1) % 50 == 0:
            print(f"  {i + 1} Telefone angelegt, die letzten 50 je {(time.time() - zuletzt) / 50 * 1000:.0f} ms", flush=True)
            zuletzt = time.time()
    print(f"{TELEFONE} Telefone angelegt in {time.time() - los:.0f} s", flush=True)
    return aus


# ---------------------------------------------------------------- Auswertung
def anteil(w: list[float], p: float) -> float:
    return sorted(w)[min(len(w) - 1, int(len(w) * p))] if w else 0.0


def rtpe_ports() -> int:
    """Von rtpengine belegte UDP-Ports (gleicher Netzwerkraum)"""
    n = 0
    with open("/proc/net/udp") as f:
        next(f)
        for z in f:
            n += RTPE_VON <= int(z.split()[1].split(":")[1], 16) <= RTPE_BIS
    return n


def kamailio_speicher() -> str:
    """belegter gemeinsamer Speicher von Kamailio, z. B. 41/64 MB (JSON-RPC wie standort_status.py)"""
    try:
        r = urllib.request.Request(f"http://{HOST_IP}:5069/RPC", headers={"Content-Type": "application/json"},
                                   data=b'{"jsonrpc": "2.0", "method": "core.shmmem", "id": 1}')
        with urllib.request.urlopen(r, timeout=5) as a:
            e = json.loads(a.read())["result"]
        return f"{(e['total'] - e['free']) / 2**20:.0f}/{e['total'] / 2**20:.0f} MB"
    except (OSError, KeyError, ValueError):
        return "-"          # von außen gesperrt (403)


def last_der_dienste(von: float, bis: float) -> dict[str, float]:
    """mittlere CPU je Dienst in Prozent eines Kerns (docker stats)"""
    werte: dict[str, list[float]] = {}
    try:
        for z in open(ERGEBNIS + "/stats.log"):
            t, name, cpu = z.split()[:3]
            if von <= int(t) <= bis + 1:
                "last-run" not in name and werte.setdefault(re.sub(r"^.*?-(anlage-)?|-\d+$", "", name), []).append(float(cpu.rstrip("%")))
    except (OSError, ValueError):
        pass
    return {k: round(sum(v) / len(v)) for k, v in werte.items()}


def sammeln(rohre, art: str, anzahl: int, frist: float) -> list:
    aus, bis = [], time.time() + frist
    while len(aus) < anzahl and time.time() < bis:
        for r in mp.connection.wait(rohre, 0.2):
            m = r.recv()
            if m[0] == art:
                aus.append(m)
    return aus


def main() -> int:
    weich, hart = resource.getrlimit(resource.RLIMIT_NOFILE)
    resource.setrlimit(resource.RLIMIT_NOFILE, (min(65536, hart), hart))
    telefone = einrichten()
    print("Warte 70 s: Kamailio lädt Kennwörter alle 20 s, die Besetztanzeige neue Anschlüsse nach bis zu 60 s", flush=True)
    time.sleep(70)
    nummern = [t[1] for t in telefone]
    rohre = []
    for p in range(PROZESSE):
        ich, sein = mp.Pipe()
        mp.Process(target=arbeiter, args=(sein, telefone[p::PROZESSE], p), daemon=True).start()
        rohre.append(ich)
    wo = {nr: rohre[i % PROZESSE] for i, nr in enumerate(nummern)}
    app_nr = {t[1] for t in telefone if t[3]}
    alle = lambda *b: [r.send(b) for r in rohre]
    ergebnis: dict = {"telefone": TELEFONE, "blf": BLF, "extern": EXTERN, "apps": APPS, "video": VIDEO, "rtpe_ports": RTPE_BIS - RTPE_VON + 1, "stufen": []}

    def schub(befehl, art, anzahl, was, frist=60.0):
        los = time.time()
        befehl()
        m = sammeln(rohre, art, anzahl, frist)
        ok = [x[2] for x in m if x[1] == 200]
        fehler = [x[1] for x in m if x[1] != 200]
        alle("stand")
        wdh = sum(x[2] for x in sammeln(rohre, "stand", PROZESSE, 10))
        ergebnis[was] = {"ok": len(ok), "von": anzahl, "dauer": round(time.time() - los, 1), "p95": round(anteil(ok, .95), 2),
                         "wiederholt": wdh, "fehler": sorted(set(fehler)), "kamailio_shm": kamailio_speicher(),
                         "cpu": last_der_dienste(los, time.time())}
        print(f"{was}: {len(ok)}/{anzahl} in {ergebnis[was]['dauer']} s, 95 % binnen {anteil(ok, .95):.2f} s, "
              f"{wdh} Wiederholungen, Fehler {sorted(set(fehler)) or '-'}, Kamailio-Speicher {ergebnis[was]['kamailio_shm']}, CPU {ergebnis[was]['cpu']}", flush=True)

    schub(lambda: alle("anmelden"), "angemeldet", TELEFONE, "Anmeldungen")
    offen_rohr = None
    if APPS:
        offen_rohr, sein = mp.Pipe()
        mp.Process(target=ereignisse, args=([t[1] for t in telefone if t[3]], SCHLUESSEL[0], sein), daemon=True).start()
        time.sleep(10)

    def web() -> str:
        """Ereignisverbindungen und Antwortzeit der Weboberfläche seit dem letzten Aufruf"""
        if not offen_rohr:
            return ""
        offen_rohr.send(1)
        z, zeiten = offen_rohr.recv()
        ergebnis.setdefault("web", []).append({**z, "healthz_p95": round(anteil(zeiten, .95), 3), "healthz_max": round(max(zeiten), 3)})
        return f"  Apps: {z['offen']} offen, {z['fehler']} Fehler, Web 95 % {anteil(zeiten, .95) * 1000:.0f} ms, längste {max(zeiten) * 1000:.0f} ms"
    if APPS:
        print(web(), flush=True)

    abos: dict[str, list[str]] = {}
    if BLF:
        rnd = random.Random(1)
        abos = {nr: rnd.sample([x for x in nummern if x != nr], min(BLF, TELEFONE - 1)) for nr in nummern if nr not in app_nr}

        def abonnieren():
            for i, r in enumerate(rohre):
                r.send(("abo", {nr: abos[nr] for nr in nummern[i::PROZESSE] if nr in abos}))
        schub(abonnieren, "abonniert", sum(map(len, abos.values())), "BLF-Abos",
              60 + (sum(map(len, abos.values())) / ABO_RATE if ABO_RATE else 0))
    beobachter: dict[str, set[str]] = {}
    for nr, ziele in abos.items():
        for z in ziele:
            beobachter.setdefault(z, set()).add(nr)
    time.sleep(3)

    frei, laufend, zaehler = list(nummern), {}, itertools.count(1)
    random.Random(2).shuffle(frei)
    print(f"\n{'Gespr.':>6} {'steht':>6} {'Fehler':>12} {'Klingeln p95':>12} {'Ton ok':>7} {'Lücke p95':>9} {'BLF p95':>8} {'BLF da':>7} "
          f"{'Wdh.':>5} {'Ports':>6} {'Gen.':>6} {'Kam.-Speicher':>14}  CPU % (ein Kern = 100)", flush=True)
    for soll in STUFEN:
        fehler: dict[int, int] = {}
        klingeln, abbruch = [], 0
        offen: dict[int, tuple] = {}

        def lesen(dauer: float) -> None:
            nonlocal abbruch
            bis = time.time() + dauer
            while (rest := bis - time.time()) > 0:
                for r in mp.connection.wait(rohre, rest):
                    m = r.recv()
                    if m[0] == "ruf":
                        wer = offen.pop(m[1], None)
                        if wer is None:
                            continue
                        if m[2] == 200:
                            laufend[m[1]] = wer
                            klingeln.append(m[3])
                        else:
                            fehler[m[2]] = fehler.get(m[2], 0) + 1
                            frei.extend(wer)
                    elif m[0] == "abbruch" and (wer := laufend.pop(m[1], None)):
                        abbruch += 1
                        frei.extend(wer)

        for _ in range(max(0, soll - len(laufend))):
            extern = random.random() * 100 < EXTERN
            if len(frei) < 2:
                print(f"Zu wenige Telefone für {soll} Gespräche", flush=True)
                break
            nr = next(zaehler)
            wer = (frei.pop(0),) if extern else (frei.pop(0), frei.pop(0))
            offen[nr] = wer
            wo[wer[0]].send(("ruf", nr, wer[0], AMT_NR if extern else wer[1]))
            lesen(1 / RATE)
        ende = time.time() + 45
        while offen and time.time() < ende:
            lesen(0.5)
        lesen(1)
        alle("messen")
        von = time.time()
        lesen(HALTEN)
        ports = rtpe_ports()
        bis = time.time()
        alle("stand")
        staende = sammeln(rohre, "stand", PROZESSE, 10)
        ton = [x for s in staende for x in s[1]]
        gut = sum(1 for rein, _ in ton if rein >= HALTEN * 50 * 0.98)
        stumm = sum(1 for rein, _ in ton if rein < 0)
        luecken = [l * 1000 for _, l in ton]
        # BLF: vom Klingeln beim Gerufenen bis zum NOTIFY „klingelt“ bei jedem Beobachter
        meld = [b for s in staende for b in s[4]]
        beginn = {n: t for n, wer, t in meld if not wer}
        erste: dict[tuple, float] = {}
        for n, wer, t in meld:
            if wer:
                erste[n, wer] = min(t, erste.get((n, wer), t))
        erwartet = sum(len(beobachter.get(n, ())) for n in beginn)
        verzug = [max(0.0, t - beginn[n]) for (n, _), t in erste.items() if n in beginn]
        s = {"soll": soll, "steht": len(laufend), "fehler": fehler, "abbruch": abbruch, "stumm": stumm, "klingeln_p95": round(anteil(klingeln, .95), 3),
             "ton_ok": f"{gut}/{len(ton)}", "luecke_p95_ms": round(anteil(luecken, .95)), "blf_p95": round(anteil(verzug, .95), 3),
             "blf_da": f"{len(verzug)}/{erwartet}", "wiederholt": sum(x[2] for x in staende), "rtpe_ports": ports,
             "generator_verzug_ms": round(max((x[3] for x in staende), default=0) * 1000), "kamailio_shm": kamailio_speicher(), "cpu": last_der_dienste(von, bis)}
        ergebnis["stufen"].append(s)
        ftext = " ".join(f"{k}x{v}" for k, v in fehler.items()) + (f" Abbr.x{abbruch}" if abbruch else "") + (f" stumm {stumm}" if stumm else "")
        print(f"{soll:>6} {len(laufend):>6} {ftext or '-':>12} {s['klingeln_p95']:>11.2f}s {s['ton_ok']:>7} {s['luecke_p95_ms']:>7}ms "
              f"{s['blf_p95']:>7.2f}s {s['blf_da']:>7} {s['wiederholt']:>5} {ports:>6} {s['generator_verzug_ms']:>4}ms {s['kamailio_shm']:>14}  "
              + " ".join(f"{k}={v}" for k, v in sorted(s["cpu"].items())) + web(), flush=True)
        s["von"], s["bis"] = von, bis
        with open(ERGEBNIS + "/ergebnis.json", "w") as f:
            json.dump(ergebnis, f, indent=1, ensure_ascii=False)
        if sum(fehler.values()) + abbruch > max(2, soll * 0.05) or gut < len(ton) * 0.9 or stumm:
            print(f"Grenze erreicht: bei {soll} Gesprächen scheitern Anrufe, bleiben Telefone stumm oder der Ton hat Lücken", flush=True)
            break
    for nr, wer in laufend.items():
        wo[wer[0]].send(("auflegen", nr))
    sammeln(rohre, "-", 1, 6)                              # BYE samt Digest abwarten, sonst bleiben die Gespräche stehen
    los = time.time()                                      # alle zugleich aufgelegt; rtpengine gibt nach 5 s frei
    while (ports := rtpe_ports()) > 4 and time.time() - los < 90:
        sammeln(rohre, "-", 1, 1)
    ergebnis["ports_danach"], ergebnis["frei_nach"] = ports, round(time.time() - los)
    print(f"\n{ergebnis['frei_nach']} s nach dem Auflegen aller Gespräche belegt rtpengine noch {ports} Ports", flush=True)
    with open(ERGEBNIS + "/ergebnis.json", "w") as f:
        json.dump(ergebnis, f, indent=1, ensure_ascii=False)
    alle("ende")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
