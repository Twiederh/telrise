#!/usr/bin/env python3
"""Hilfen für wg.sh (Dienst wg), nur Standardbibliothek.

  wg_hilfe.py standort <standort.json>
      prüft die Kopplung und gibt „wg_ip zentrale_pub zentrale_wg_ip endpunkt“ aus; ohne Endpunkt (leer oder fehlt:
      „Zentrale verbindet“, die Zentrale baut den Tunnel auf) steht dort „-“. Der Token wird nicht gebraucht, die
      vorläufige standort.json vor der Kopplung durch den Tunnel hat noch keinen.
  wg_hilfe.py aufloesen  < peers.conf  > peers.conf
      ersetzt DNS-Namen in „Endpoint = host:port“ durch die IPv4-Adresse. Ist ein Name nicht auflösbar (oder der
      Endpoint ungültig), fällt nur diese Zeile weg (Meldung auf stderr); wg syncconf scheiterte sonst für alle Peers.
      Je Name höchstens AUFLOESEN_FRIST (3 s), danach gilt er als nicht auflösbar.
  wg_hilfe.py erreichbar  < „<Schlüssel> <Tunneladresse>“ je Zeile
      TCP-Verbindung zu Port 5060 jeder Adresse (höchstens 2 s, gleichzeitig), gibt {"<Schlüssel>": true|false} aus
"""
import ipaddress
import json
import re
import secrets
import socket
import sys
import threading

AUFLOESEN_FRIST = 3.0      # s je Name; hängendes DNS verlängert den Takt von wg.sh sonst unbegrenzt
IP = r"(?:[0-9]{1,3}\.){3}[0-9]{1,3}"
SCHLUESSEL = r"[A-Za-z0-9+/]{42}[AEIMQUYcgkosw048]="
ENDPUNKT = re.compile(r"([A-Za-z0-9.-]+):([0-9]{1,5})")
ENDPOINT_ZEILE = re.compile(r"\s*Endpoint\s*=\s*(.*?)\s*")


def standort(pfad: str) -> int:
    try:
        with open(pfad, encoding="utf-8") as f:
            d = json.load(f)
        assert isinstance(d, dict)
    except (OSError, ValueError, AssertionError):
        sys.exit("standort.json: kein gültiges JSON")
    werte = [d.get("wg_ip"), d.get("zentrale_pub"), d.get("zentrale_wg_ip")]
    muster = [IP, SCHLUESSEL, IP]
    ep = d.get("endpunkt")
    if ep in (None, ""):
        ep = "-"
    elif not (isinstance(ep, str) and ENDPUNKT.fullmatch(ep)):
        ep = None
    if ep is None or not all(isinstance(w, str) and re.fullmatch(m, w) for w, m in zip(werte, muster)):
        sys.exit("standort.json: Werte ungültig")
    print(*werte, ep)
    return 0


def _ipv4(host: str, port: str) -> str | None:
    try:
        return str(ipaddress.IPv4Address(host))
    except ValueError:
        pass
    ergebnis = []

    def fragen():
        try:
            for *_, adr in socket.getaddrinfo(host, int(port), socket.AF_INET, socket.SOCK_DGRAM):
                ergebnis.append(adr[0])
                return
        except (OSError, UnicodeError, ValueError):
            pass

    # eigener Faden mit Frist: getaddrinfo kennt kein Zeitlimit; ein hängender Faden endet mit dem Prozess (daemon)
    t = threading.Thread(target=fragen, daemon=True)
    t.start()
    t.join(AUFLOESEN_FRIST)
    return ergebnis[0] if ergebnis else None


def aufloesen() -> int:
    for zeile in sys.stdin.read().splitlines():
        m = ENDPOINT_ZEILE.fullmatch(zeile)
        if not m:
            print(zeile)
            continue
        e = ENDPUNKT.fullmatch(m.group(1))
        ip = _ipv4(e.group(1), e.group(2)) if e and 1 <= int(e.group(2)) <= 65535 else None
        if ip is None:
            print(f"Endpoint {m.group(1)!r} nicht auflösbar oder ungültig, Peer ohne Endpoint", file=sys.stderr)
            continue
        print(f"Endpoint = {ip}:{int(e.group(2))}")
    return 0


def erreichbar() -> int:
    ziele = [m.groups() for z in sys.stdin.read().splitlines()[:8] if (m := re.fullmatch(f"({SCHLUESSEL}) ({IP})", z.strip()))]
    aus = {pub: False for pub, _ in ziele}

    def fragen(pub, ip):
        try:
            # SIP-Antwort verlangen: ein hängender Kamailio nimmt die TCP-Verbindung noch an (Testanlage, 20.12.)
            with socket.create_connection((ip, 5060), 2) as s:
                s.settimeout(2)
                ich, port = s.getsockname()[:2]
                kennung = secrets.token_hex(8)
                s.sendall((f"OPTIONS sip:{ip}:5060 SIP/2.0\r\nVia: SIP/2.0/TCP {ich}:{port};branch=z9hG4bK{kennung}\r\n"
                           f"Max-Forwards: 10\r\nFrom: <sip:{ich}>;tag={kennung}\r\nTo: <sip:{ip}>\r\n"
                           f"Call-ID: {kennung}\r\nCSeq: 1 OPTIONS\r\nContent-Length: 0\r\n\r\n").encode())
                aus[pub] = s.recv(4096).startswith(b"SIP/2.0 ")
        except OSError:
            pass

    faeden = [threading.Thread(target=fragen, args=z, daemon=True) for z in ziele]
    for t in faeden:
        t.start()
    for t in faeden:
        t.join(4.5)
    print(json.dumps(dict(aus)))
    return 0


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "standort":
        sys.exit(standort(sys.argv[2]))
    if len(sys.argv) == 2 and sys.argv[1] == "aufloesen":
        sys.exit(aufloesen())
    if len(sys.argv) == 2 and sys.argv[1] == "erreichbar":
        sys.exit(erreichbar())
    sys.exit("Aufruf: wg_hilfe.py standort <datei> | aufloesen | erreichbar")
