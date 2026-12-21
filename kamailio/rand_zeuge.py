#!/usr/bin/env python3
"""Dritte Stelle für die Redundanz der beiden Telefon-Server (redundanz.py), nur Standardbibliothek.

Merkt sich, welcher Server aktiv sein darf. Wer aktiv ist, erneuert die Vergabe alle paar Sekunden; der andere bekommt
sie erst, wenn sie abgelaufen oder zurückgegeben ist. So werden bei getrenntem Netz nicht beide aktiv.

  POST /client/v1/zeuge  {"t", "nonce", "wer": "haupt"|"zweit", "aktion": "halten"|"frei"|"stand"}
                      →  {"halter", "rest"}
  X-Telrise-Mac: HMAC-SHA256 über "anfrage"+Körper, in der Antwort über "antwort"+nonce+Körper. Der Schlüssel kommt mit dem
  Abruf (WG_DATA/rand/zeuge.json), abgeleitet aus der Kopplung der Server. Ohne Schlüssel 404.

Lauscht auf 127.0.0.1:8094 (Traefik im Host-Netz) oder auf dem Unix-Socket ZEUGE_SOCKET (rand_weg.py aussen).
"""
import base64
import hashlib
import hmac
import json
import os
import signal
import socket
import socketserver
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PFAD = "/client/v1/zeuge"
PORT = 8094
FRIST = 25               # s, die eine Vergabe ohne Erneuern gilt (redundanz.ZEUGE_HAELT muss kleiner sein)
UHR = 60                 # s, die die Uhren höchstens abweichen dürfen
SCHLUESSEL = Path(os.environ.get("WG_DATA", "/data/wg")) / "rand" / "zeuge.json"
STAND = Path(os.environ.get("ZEUGE_DATA", "/data/zeuge")) / "stand.json"


def schluessel() -> bytes:
    try:
        return base64.b64decode(json.loads(SCHLUESSEL.read_text(encoding="utf-8")).get("schluessel") or "")
    except (OSError, ValueError, AttributeError):
        return b""


def mac(key: bytes, *teile: bytes) -> str:
    return hmac.new(key, b"".join(teile), hashlib.sha256).hexdigest()


class Zeuge:
    def __init__(self, stand: Path = STAND, uhr=time.monotonic):
        self.stand, self.uhr, self.lock = stand, uhr, threading.Lock()
        self.halter, self.kennung, self.bis = "", "", 0.0
        self._nonces: dict[str, float] = {}
        try:                                  # nach einem Neustart gilt die alte Vergabe noch einmal die volle Frist
            d = json.loads(stand.read_text(encoding="utf-8"))
            self.halter, self.kennung = str(d["halter"]), str(d["kennung"])
            self.bis = uhr() + FRIST if self.halter else 0.0
        except (OSError, ValueError, KeyError, TypeError):
            pass

    def _merken(self, halter: str, kennung: str) -> None:
        if (halter, kennung) == (self.halter, self.kennung):
            return
        tmp = self.stand.with_suffix(".tmp")
        tmp.write_text(json.dumps({"halter": halter, "kennung": kennung}), encoding="utf-8")
        tmp.replace(self.stand)               # erst schreiben, dann gilt es
        self.halter, self.kennung = halter, kennung
        print(f"rand_zeuge: aktiv darf sein: {halter or 'noch keiner'}", flush=True)

    def bearbeiten(self, key: bytes, koerper: bytes, sign: str) -> tuple[bytes, str] | None:
        """Antwort und ihr MAC; None = abgelehnt"""
        if not key or not hmac.compare_digest(mac(key, b"anfrage", koerper).encode(), sign.encode("utf-8", "replace")):
            return None
        d = json.loads(koerper)
        wer, aktion, nonce = d.get("wer"), d.get("aktion"), str(d.get("nonce"))
        if wer not in ("haupt", "zweit") or aktion not in ("halten", "frei", "stand") or abs(time.time() - float(d["t"])) > UHR:
            return None
        kennung = hashlib.sha256(key).hexdigest()[:16]          # neue Kopplung: alte Vergabe zählt nicht
        with self.lock:
            jetzt = self.uhr()
            self._nonces = {n: t for n, t in self._nonces.items() if jetzt - t < 2 * UHR + 10}
            if nonce in self._nonces:
                return None
            self._nonces[nonce] = jetzt
            frei = not self.halter or self.kennung != kennung or jetzt >= self.bis
            if aktion == "halten" and (frei or self.halter == wer):
                self._merken(wer, kennung)
                self.bis = jetzt + FRIST
            elif aktion == "frei" and self.halter == wer and self.kennung == kennung:
                self._merken("", "")
            gilt = self.halter and self.kennung == kennung and jetzt < self.bis
            antwort = {"halter": self.halter if gilt else "", "rest": round(self.bis - jetzt) if gilt else 0}
        roh = json.dumps(antwort).encode()
        return roh, mac(key, b"antwort", nonce.encode(), roh)


class Anfrage(BaseHTTPRequestHandler):
    zeuge: Zeuge
    timeout = 10

    def do_POST(self):  # noqa: N802
        try:
            n = int(self.headers.get("Content-Length") or 0)
            a = self.zeuge.bearbeiten(schluessel(), self.rfile.read(n), self.headers.get("X-Telrise-Mac") or "") \
                if self.path == PFAD and 0 < n <= 2000 else None
        except (ValueError, KeyError, TypeError, AttributeError):
            a = None
        except OSError as e:                  # Stand nicht zu speichern: keine Vergabe zusagen
            print(f"rand_zeuge: {type(e).__name__}", flush=True)
            a = None
        roh = a[0] if a else b"{}"
        self.send_response(200 if a else 404)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(roh)))
        if a:
            self.send_header("X-Telrise-Mac", a[1])
        self.end_headers()
        self.wfile.write(roh)

    def log_message(self, *_a):
        pass


class UnixServer(ThreadingHTTPServer):
    address_family = socket.AF_UNIX

    def server_bind(self):                    # HTTPServer.server_bind erwartet (Adresse, Port)
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = "zeuge", 0


def main() -> None:
    Anfrage.zeuge = Zeuge()
    if pfad := os.environ.get("ZEUGE_SOCKET", ""):
        if os.path.exists(pfad):
            os.unlink(pfad)
        server = UnixServer(pfad, Anfrage)
        os.chmod(pfad, 0o600)
    else:
        server = ThreadingHTTPServer(("127.0.0.1", PORT), Anfrage)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))     # als PID 1 sonst ohne Wirkung
    print("rand_zeuge: bereit", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
