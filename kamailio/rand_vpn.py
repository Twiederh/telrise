#!/usr/bin/env python3
"""VPN der Cisco-Telefone über den Proxy (Dienst vpn im Stack des Rand-Proxys): nimmt TCP <Port> und UDP 443 an und reicht
beides durch den Tunnel an das Gateway des aktiven Servers weiter (kamailio/cisco_vpn.py, <zentrale_wg_ip>, gleiche Ports).

Nur Bytes: Verschlüsselung und Anmeldung bleiben zwischen Telefon und Gateway, hier liegt kein Schlüssel. Lauscht nur, solange
die Zentrale das VPN eingerichtet hat (rand/vpn.json aus dem Abruf). Im Gateway haben alle Telefone die Tunneladresse des
Proxys, es kann Fehlversuche nicht je Adresse sperren; deshalb begrenzt dieser Dienst neue Verbindungen je Absender."""
import asyncio
import ipaddress
import json
import os
import signal
import socket
import time
from collections import deque
from pathlib import Path

DATEN = Path(os.environ.get("WG_DATA", "/data/wg"))
UDP_PORT = 443                    # fest: cisco_vpn.konfig
TAKT = 5
HOECHSTENS = 300                  # Verbindungen bzw. UDP-Wege zugleich
JE_ADRESSE = 40                   # davon je Absender (mehrere Telefone hinter einem Router)
NEU_JE_MINUTE = 30                # neue je Absender
UDP_STILL = 300                   # s ohne Paket, dann ist der Weg frei (das Telefon meldet sich alle 60 s)


def log(text: str) -> None:
    print(f"rand_vpn: {text}", flush=True)


def einstellung() -> tuple[int, str] | None:
    """(TCP-Port, Tunneladresse der Zentrale) oder None = nicht lauschen"""
    try:
        port = json.loads((DATEN / "rand" / "vpn.json").read_text())["port"]
        d = json.loads((DATEN / "standort.json").read_text())
        ziel = str(ipaddress.IPv4Address(d["zentrale_wg_ip"]))
        return (port, ziel) if type(port) is int and 1024 <= port <= 39999 and d.get("token") else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


class Bremse:
    """Neue Verbindungen je Absender und Minute, offene je Absender und gesamt"""

    def __init__(self):
        self.neu: dict[str, deque] = {}
        self.offen: dict[str, int] = {}

    def darf(self, ip: str) -> bool:
        jetzt = time.monotonic()
        if len(self.neu) > 5000:
            self.neu = {k: v for k, v in self.neu.items() if v and jetzt - v[-1] < 60}
        z = self.neu.setdefault(ip, deque(maxlen=NEU_JE_MINUTE))
        if len(z) == NEU_JE_MINUTE and jetzt - z[0] < 60 or self.offen.get(ip, 0) >= JE_ADRESSE or sum(self.offen.values()) >= HOECHSTENS:
            return False
        z.append(jetzt)
        self.offen[ip] = self.offen.get(ip, 0) + 1
        return True

    def weg(self, ip: str) -> None:
        self.offen[ip] = self.offen.get(ip, 1) - 1
        if self.offen[ip] <= 0:
            del self.offen[ip]


async def kopieren(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
    while daten := await r.read(65536):
        w.write(daten)
        await w.drain()


def lebenszeichen(w: asyncio.StreamWriter) -> None:
    """Ein Telefon ohne Strom oder Netz meldet sich nicht ab"""
    s = w.get_extra_info("socket")
    s.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
    for option, wert in (("TCP_KEEPIDLE", 60), ("TCP_KEEPINTVL", 20), ("TCP_KEEPCNT", 4)):
        if hasattr(socket, option):
            s.setsockopt(socket.IPPROTO_TCP, getattr(socket, option), wert)


class Tcp:
    def __init__(self, ziel: str, port: int):
        self.ziel, self.port, self.bremse = ziel, port, Bremse()
        self.laufend: set[asyncio.Task] = set()

    async def bedienen(self, r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        ip = (w.get_extra_info("peername") or ("?",))[0]
        if not self.bremse.darf(ip):
            w.close()
            return
        ich = asyncio.current_task()
        self.laufend.add(ich)
        zw = None
        try:
            lebenszeichen(w)
            zr, zw = await asyncio.wait_for(asyncio.open_connection(self.ziel, self.port), 10)
            lebenszeichen(zw)
            # Endet eine Seite, ist die Verbindung zu Ende: TLS kennt kein halbes Schließen
            a = [asyncio.create_task(kopieren(r, zw)), asyncio.create_task(kopieren(zr, w))]
            try:
                await asyncio.wait(a, return_when=asyncio.FIRST_COMPLETED)
            finally:
                for t in a:
                    t.cancel()
                await asyncio.gather(*a, return_exceptions=True)
        except (OSError, TimeoutError, asyncio.CancelledError):
            pass
        finally:
            self.laufend.discard(ich)
            self.bremse.weg(ip)
            for x in (w, zw):
                if x is not None:
                    x.close()


class Hin(asyncio.DatagramProtocol):
    """Ein eigener Socket zum Gateway je Telefon: Es unterscheidet sie am Port"""

    def __init__(self, udp: "Udp", adr):
        self.udp, self.adr = udp, adr
        self.zuletzt, self.transport, self.warten = time.monotonic(), None, deque(maxlen=20)

    def connection_made(self, transport) -> None:
        self.transport = transport
        while self.warten:
            transport.sendto(self.warten.popleft())

    def senden(self, daten: bytes) -> None:
        self.zuletzt = time.monotonic()
        if self.transport:
            self.transport.sendto(daten)
        else:
            self.warten.append(daten)

    def datagram_received(self, daten: bytes, _adr) -> None:
        self.udp.transport.sendto(daten, self.adr)

    def error_received(self, _fehler) -> None:      # Gateway gerade nicht da: Das Telefon versucht es wieder oder nimmt TCP
        pass


class Udp(asyncio.DatagramProtocol):
    def __init__(self, ziel: str):
        self.ziel, self.bremse, self.transport = ziel, Bremse(), None
        self.wege: dict[tuple, Hin] = {}
        self.laufend: set[asyncio.Task] = set()

    def connection_made(self, transport) -> None:
        self.transport = transport

    def datagram_received(self, daten: bytes, adr) -> None:
        w = self.wege.get(adr)
        if w is None:
            if not daten or not 20 <= daten[0] <= 63 or not self.bremse.darf(adr[0]):       # nur DTLS (RFC 7983)
                return
            w = self.wege[adr] = Hin(self, adr)
            t = asyncio.create_task(self.verbinden(w))
            self.laufend.add(t)
            t.add_done_callback(self.laufend.discard)
        w.senden(daten)

    async def verbinden(self, w: Hin) -> None:
        try:
            await asyncio.get_running_loop().create_datagram_endpoint(lambda: w, remote_addr=(self.ziel, UDP_PORT))
        except OSError:
            self.schliessen(w)

    def schliessen(self, w: Hin) -> None:
        if self.wege.pop(w.adr, None):
            self.bremse.weg(w.adr[0])
        if w.transport:
            w.transport.close()

    def aufraeumen(self, alle: bool = False) -> None:
        for w in [w for w in self.wege.values() if alle or time.monotonic() - w.zuletzt > UDP_STILL]:
            self.schliessen(w)


async def main() -> None:
    ende = asyncio.Event()
    for s in (signal.SIGTERM, signal.SIGINT):
        asyncio.get_running_loop().add_signal_handler(s, ende.set)
    jetzt, tcp, server, udp, gemeldet = None, None, None, None, {}

    def fehler(was: str, f: OSError | None) -> None:
        text = f"{was} lässt sich nicht öffnen: {f.strerror}" if f else ""
        if gemeldet.get(was) != text and text:
            log(text)
        gemeldet[was] = text

    while not ende.is_set():
        neu = einstellung()
        if neu != jetzt:
            if server:
                server.close()
            for t in list(tcp.laufend) if tcp else ():
                t.cancel()
            if udp:
                udp.aufraeumen(True)
                udp.transport.close()
                await asyncio.sleep(0.1)
            tcp = server = udp = None
            jetzt = neu
            log(f"TCP {neu[0]} und UDP {UDP_PORT} → {neu[1]}" if neu else "aus")
        if jetzt and server is None:
            try:
                tcp = Tcp(jetzt[1], jetzt[0])
                server = await asyncio.start_server(tcp.bedienen, "0.0.0.0", jetzt[0])
                fehler(f"TCP {jetzt[0]}", None)
            except OSError as f:
                server = None
                fehler(f"TCP {jetzt[0]}", f)
        if jetzt and udp is None:
            try:
                _, udp = await asyncio.get_running_loop().create_datagram_endpoint(lambda: Udp(jetzt[1]), local_addr=("0.0.0.0", UDP_PORT))
                fehler(f"UDP {UDP_PORT}", None)
            except OSError as f:
                fehler(f"UDP {UDP_PORT}", f)
        if udp:
            udp.aufraeumen()
        try:
            await asyncio.wait_for(ende.wait(), TAKT)
        except TimeoutError:
            pass


if __name__ == "__main__":
    asyncio.run(main())
