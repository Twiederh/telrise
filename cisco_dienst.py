#!/usr/bin/env python3
"""Dienst „cisco“: TFTP (69) und HTTP (6970) für Cisco-Telefone im LAN.

Liefert Dateien aus CISCO_DIR (Standard /cisco): Telefondateien, Töne, später Firmware.
Fragt ein Telefon eine unbekannte SEP<MAC>.cnf.xml / ATA<MAC>.cnf.xml an, legt der Dienst
gesehen/<MAC>.json ab (höchstens einmal je MAC und 60 s); telrise liest den Ordner. Den Typ (8845, 6901 …)
ergänzt der Dienst danach im Hintergrund: aus dem User-Agent der HTTP-Anfrage, sonst von der Weboberfläche des
Telefons (/DeviceInformationX, sonst Startseite; nur private Adressen, 3 s, höchstens 64 KB).

Gibt es ein Gerät „Cisco Jabber“ (telrise legt dann .uds/cert.pem und key.pem ab), nimmt der Dienst auf HTTPS 8443 auch
dessen Anmeldung an (/cucm-uds/…) und reicht sie an telrise weiter (jabber.py). Auf HTTPS 7443 meldet er Jabber neue
Nachrichten auf der Voicemail (Bayeux mit Long-Poll, jabber_voicemail.py). Für den Chat in Jabber (jabber_chat.py) nimmt er
/EPASSoap/… an und lauscht auf TCP 5222 (XMPP), solange telrise .jabberchat ablegt: Er macht nur STARTTLS und reicht den
Inhalt an telrise weiter.

Lauscht nur auf HOST_IP und antwortet nur Absendern aus privaten Netzen (10/8, 172.16/12,
192.168/16, 127/8), sonst gar nicht. Protokoll: Weg, Absender, Dateiname, Status, nie Inhalt.
Aufruf: python3 cisco_dienst.py
"""
from __future__ import annotations

import http.client
import http.server
import io
import ipaddress
import json
import os
import random
import re
import secrets
import select
import socket
import ssl
import struct
import sys
import threading
import time
from pathlib import Path
from urllib.parse import unquote, urlsplit

NETZE = tuple(ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8"))
MELDEPAUSE = 60          # Sekunden je MAC zwischen zwei Meldungen
GESEHEN_MAX = 200        # höchstens so viele Meldungen in gesehen/ (die ältesten fallen weg)
HTTP_TIMEOUT = 10        # Sekunden je HTTP-Verbindung ohne Daten (sonst hält ein stummer Client einen Faden)
GERAET = re.compile(r"^(?:SEP|ATA)([0-9A-Fa-f]{12})\.cnf\.xml$")
MAC_KLEIN = re.compile(r"^(SEP|ATA|CTLSEP|ITLSEP)([0-9A-Fa-f]{12})(\.cnf\.xml|\.tlv)$")
CHAT_ZIEL = ".jabberchat"          # schreibt telrise (jabber_chat.py): Adresse für den Chat in Jabber
CHAT_PORT = 5222
TFTP_ANTWORT = (61000, 61999)      # Ports der Antworten (über den freien des Kernels)
CHAT_MAX = 300                     # Verbindungen zugleich
XMPP_KOPF = ('<?xml version="1.0"?><stream:stream xmlns="jabber:client" xmlns:stream="http://etherx.jabber.org/streams" id="{}" from="{}" version="1.0">'
             '<stream:features><starttls xmlns="urn:ietf:params:xml:ns:xmpp-tls"><required/></starttls></stream:features>')
TELEFONDIENST = ".telefondienst"   # schreibt telrise (telefondienst.py): Adresse für /ipphone/…
TYP_MUSTER = re.compile(r"(?:CP-?|Cisco[- ]?(?:IP[- ]?Phone[- ]?)?)(\d{4})", re.I)
ATA_MUSTER = re.compile(r"ATA[- ]?19[12]", re.I)
# Typ ohne Webseite des Telefons erkennen (ab Werk oft aus): Ein unbekanntes Telefon fragt nach seiner Datei die
# XMLDefault.cnf.xml an und sucht sich darin über seine Gerätenummer (bei Cisco fest je Modell) die Firmware. Dort steht je
# Modell ein erfundener Name; welchen das Telefon dann anfragt, verrät den Typ. Es bekommt 404 und behält seine Firmware.
ERKENNEN = {"7942": 434, "7945": 435, "7962": 404, "7965": 436, "7975": 437, "8945": 585, "9951": 537, "9971": 493,
            "6901": 547, "6911": 548, "6921": 495, "6941": 496, "6945": 564, "6961": 497}
ERKANNT = re.compile(r"^TELRISE-(\d{4})(?:\.\w+)*$", re.I)
WEITER = ("Content-Type", "Location", "Set-Cookie", "Referrer-Policy", "Content-Security-Policy", "Refresh", "Cache-Control", "Expires", "WWW-Authenticate")
UDS_PORT = 8443          # fest: Jabber fragt UDS nur dort
VM_PORT = 7443           # fest: Meldungen der Voicemail (/vmevents/cometd)
VM_WARTEN, VM_TAKT = 25, 4   # Sekunden: so lange hält der Dienst eine Anfrage, so oft fragt er telrise nach dem Stand
VM_CLIENTS = 200
# Antwort der CME auf /ssosp/ws/public/singleSignOn. Mit 404 fragt Jabber nie nach dem Kennwort und sucht die Server endlos
KEIN_SSO = (b'<?xml version="1.0" encoding="UTF-8"?><SSOResult><ErrorCode>0</ErrorCode><Response><SingleSignOn><Status enabled="false">'
            b'</Status><Token reuse="false"></Token></SingleSignOn></Response></SSOResult>')
TEXT = {".xml": "text/xml"}


EPAS = re.compile(r"^/EPASSoap/service/(v[0-9]{2,3})/?$")


def stuecke(f, grenze: int = 65536) -> bytes | None:
    """Inhalt einer Anfrage in Stücken (Transfer-Encoding: chunked); None = kaputt oder zu groß"""
    aus = b""
    while True:
        try:
            n = int(f.readline(32).split(b";")[0].strip(), 16)
        except ValueError:
            return None
        if n < 0 or len(aus) + n > grenze:
            return None
        aus += f.read(n)
        f.readline(32)
        if n == 0:
            return aus


def erlaubt(adresse: str) -> bool:
    try:
        a = ipaddress.ip_address(adresse)
    except ValueError:
        return False
    return any(a in n for n in NETZE)


def typ_aus_text(text: str) -> str:
    """Telefontyp aus User-Agent, modelNumber oder Webseite: "8845", "6901", "ata" oder "" """
    if not text:
        return ""
    if ATA_MUSTER.search(text):
        return "ata"
    m = TYP_MUSTER.search(text)
    return m.group(1) if m else ""


def typ_fragen(adresse: str, timeout: float = 3, mac: str = "") -> tuple[str, str]:
    """Weboberfläche des Telefons fragen: (typ, Modellbezeichnung). 88xx/69xx/79xx liefern /DeviceInformationX
    mit <modelNumber>; sonst steht das Modell meist auf der Startseite. Nichts gefunden: ("", "").
    mac: Nennt das Telefon eine andere, hat inzwischen ein anderes Gerät diese Adresse, dann ebenso ("", "")."""
    if not erlaubt(adresse):
        return "", ""
    for pfad in ("/DeviceInformationX", "/"):
        try:
            c = http.client.HTTPConnection(adresse, 80, timeout=timeout)
            try:
                c.request("GET", pfad, headers={"User-Agent": "telrise"})
                r = c.getresponse()
                text = r.read(65536).decode("utf-8", "replace") if r.status == 200 else ""
            finally:
                c.close()
        except (OSError, http.client.HTTPException, ValueError):
            return "", ""           # Telefon antwortet nicht auf 80: zweiten Pfad nicht mehr versuchen
        m = re.search(r"<MACAddress>\s*([0-9A-Fa-f:.\-]{12,17})\s*</MACAddress>", text, re.I)
        if mac and m and re.sub(r"[^0-9A-F]", "", m.group(1).upper()) != mac:
            return "", ""
        m = re.search(r"<modelNumber>\s*([^<]{1,40}?)\s*</modelNumber>", text, re.I)
        modell = m.group(1) if m else ""
        typ = typ_aus_text(modell or text)
        if typ:
            return typ, _sauber(modell or ("ATA" if typ == "ata" else "CP-" + typ))
    return "", ""


def rechte_abgeben(system=os, uid: int = 10001, gid: int = 10001) -> bool:
    """Nach dem Binden der Ports (69 braucht root) auf den Benutzer cme (10001) wechseln.
    Nur als root; sonst nichts tun (Tests, Aufruf ohne root). Scheitert der Wechsel: Fehler."""
    if system.geteuid() != 0:
        return False
    system.setgroups([])
    system.setgid(gid)
    system.setuid(uid)
    return True


def _sauber(text: str) -> str:
    """Namen aus dem Netz für das Protokoll: keine Steuerzeichen, begrenzt"""
    return "".join(c if c.isprintable() else "?" for c in text)[:120]


class Dienst:
    def __init__(self, ordner: Path, host: str, tftp_port: int = 69, http_port: int = 6970, uhr=time.monotonic, abgeben: bool = True):
        self.ordner = Path(ordner)
        self.host = host
        self.tftp_port = tftp_port
        self.http_port = http_port
        self.uhr = uhr
        self.abgeben = abgeben
        self.typ_fragen = typ_fragen
        self.log = lambda zeile: print(zeile, flush=True)
        self._gemeldet: dict[str, float] = {}
        self._gefragt: dict[str, tuple[int, float]] = {}      # MAC -> (Versuche, nächster frühestens), nachfragen()
        self._sperre = threading.Lock()
        self._laeufe = threading.BoundedSemaphore(32)
        self._tftp = None
        self._http = None
        self._uds = self._uds_stand = None
        self.uds_port = UDS_PORT
        self._vm = None
        self.vm_port = VM_PORT
        self._vm_clients: dict[str, dict] = {}
        self._chat = None
        self.chat_port = CHAT_PORT
        self._weiter = False

    # ---------------- Dateien ----------------

    def datei(self, name: str) -> Path | None:
        """Reguläre Datei unter dem Ordner (nach resolve), sonst None; der Ordner gesehen/ wird nicht geliefert"""
        if not name or "\0" in name:
            return None
        wurzel = self.ordner.resolve()
        try:
            p = (wurzel / name.lstrip("/")).resolve()
            rel = p.relative_to(wurzel)
        except (ValueError, OSError, RuntimeError):
            return None
        if rel.parts and (rel.parts[0] == "gesehen" or rel.parts[0].startswith(".")):
            return None
        if not p.is_file():         # RoomOS (Webex Board) fragt die MAC klein geschrieben an, die Dateien sind groß
            m = MAC_KLEIN.match(p.name)
            if m and len(rel.parts) == 1:
                p = wurzel / f"{m.group(1)}{m.group(2).upper()}{m.group(3)}"
        return p if p.is_file() else None

    def telefondienst(self, pfad: str, adresse: str, host: str, anmeldung: str = "",
                      inhalt: bytes | None = None, kopf: dict | None = None) -> tuple[int, dict, bytes]:
        """/ipphone/… (Voicemail, Aufnahme, Telefonbuch am Display) an telrise weiterreichen; Adresse des Telefons in
        X-Telrise-Telefon. Wo telrise lauscht, steht in .telefondienst."""
        try:
            ziel, port = (self.ordner / TELEFONDIENST).read_text().strip().rsplit(":", 1)
            c = http.client.HTTPConnection(ziel, int(port), timeout=8)
            try:
                c.request("GET" if inhalt is None else "POST", pfad, body=inhalt,
                          headers={"Host": host or f"{self.host}:{self.http_port}", "X-Telrise-Telefon": adresse,
                                                 **({"Authorization": anmeldung} if anmeldung else {}),
                                                 **({"Content-Type": "application/xml"} if inhalt is not None else {}), **(kopf or {})})
                r = c.getresponse()
                body = r.read(1_000_000)
                return r.status, {k: r.headers[k] for k in WEITER if r.headers.get(k)}, body
            finally:
                c.close()
        except (OSError, ValueError, http.client.HTTPException):
            return 502, {"Content-Type": "text/plain"}, b"telrise nicht erreichbar\n"

    def melden(self, name: str, adresse: str, weg: str, agent: str = "") -> None:
        m = GERAET.match(name)
        if not m:
            return
        mac = m.group(1).upper()
        jetzt = self.uhr()
        with self._sperre:
            if jetzt - self._gemeldet.get(mac, -1e9) < MELDEPAUSE:
                return
            if len(self._gemeldet) >= GESEHEN_MAX:          # nur die letzte Minute zählt
                for k in [k for k, t in self._gemeldet.items() if jetzt - t >= MELDEPAUSE]:
                    del self._gemeldet[k]
                if len(self._gemeldet) >= 4 * GESEHEN_MAX:  # Flut mit erfundenen MACs: nichts mehr melden
                    return
            self._gemeldet[mac] = jetzt
        ziel = self.ordner / "gesehen"
        meldung = {"mac": mac, "datei": name, "adresse": adresse, "weg": weg,
                   "zeit": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
        typ = "ata" if name.upper().startswith("ATA") else typ_aus_text(agent)
        try:                        # Typ von einer früheren Meldung derselben Adresse übernehmen
            alt = json.loads((ziel / f"{mac}.json").read_text(encoding="utf-8"))
            if not typ and alt.get("adresse") == adresse and alt.get("typ"):
                typ, meldung["modell_text"] = alt["typ"], alt.get("modell_text", "")
        except (OSError, ValueError, AttributeError):
            pass
        if typ:
            meldung["typ"] = typ
            if agent and "modell_text" not in meldung:
                meldung["modell_text"] = _sauber(agent)[:60]
        if not self._schreiben(ziel, mac, meldung):
            return
        self._aufraeumen(ziel)
        if not typ:
            threading.Thread(target=self._typ_ergaenzen, args=(ziel, mac, meldung), daemon=True).start()

    def _schreiben(self, ziel: Path, mac: str, meldung: dict) -> bool:
        try:
            ziel.mkdir(parents=True, exist_ok=True)
            tmp = ziel / f".{mac}.tmp"
            tmp.write_text(json.dumps(meldung), encoding="utf-8")
            os.replace(tmp, ziel / f"{mac}.json")
            return True
        except OSError as e:
            self.log(f"cisco: Meldung für {mac} nicht geschrieben ({e.__class__.__name__})")
            return False

    def standarddatei(self, name: str, adresse: str) -> bytes | None:
        """XMLDefault.cnf.xml zum Erkennen, nur solange der Typ des Telefons an dieser Adresse unbekannt ist"""
        if name.lstrip("/") != "XMLDefault.cnf.xml" or not self._ohne_typ(adresse):
            return None
        zeilen = "".join(f'<loadInformation{nr} model="Cisco {t}">TELRISE-{t}</loadInformation{nr}>\n' for t, nr in ERKENNEN.items())
        return ("<Default>\n<callManagerGroup>\n<members>\n<member priority=\"0\">\n<callManager>\n<ports>\n"
                "<ethernetPhonePort>2000</ethernetPhonePort>\n</ports>\n"
                f"<processNodeName>{self.host}</processNodeName>\n</callManager>\n</member>\n</members>\n</callManagerGroup>\n"
                f"{zeilen}</Default>\n").encode()

    def _ohne_typ(self, adresse: str) -> list[tuple[str, dict]]:
        """Meldungen dieser Adresse ohne Typ: [(MAC, Meldung)]"""
        aus = []
        for p in (self.ordner / "gesehen").glob("*.json"):
            try:
                m = json.loads(p.read_text(encoding="utf-8"))
                if m.get("adresse") == adresse and not m.get("typ") and m.get("mac") == p.stem:
                    aus.append((m.get("zeit", ""), p.stem, m))
            except (OSError, ValueError, AttributeError):
                pass
        return [(mac, m) for _, mac, m in sorted(aus, key=lambda x: x[0], reverse=True)]

    def erkennen(self, name: str, adresse: str) -> None:
        """Fragt ein Telefon eine der erfundenen Firmwares an, steht sein Typ fest"""
        m = ERKANNT.match(name.lstrip("/"))
        if not m or m[1] not in ERKENNEN:
            return
        for mac, meldung in self._ohne_typ(adresse)[:1]:         # die neueste Meldung dieser Adresse
            with self._sperre:
                self._schreiben(self.ordner / "gesehen", mac, {**meldung, "typ": m[1], "modell_text": "CP-" + m[1]})
            self.log(f"cisco: {mac} ist Typ {m[1]}")

    def _typ_ergaenzen(self, ziel: Path, mac: str, meldung: dict) -> None:
        try:
            typ, text = self.typ_fragen(meldung["adresse"], mac=mac)
        except Exception:           # Fragen darf den Dienst nie stören
            return
        if not typ:
            return
        with self._sperre:
            if not (ziel / f"{mac}.json").exists():     # inzwischen aufgeräumt
                return
            self._schreiben(ziel, mac, {**meldung, "typ": typ, "modell_text": text})
        self.log(f"cisco: {mac} ist Typ {typ}")

    def nachfragen(self) -> None:
        """Meldungen ohne Typ noch einmal fragen, auch von eingetragenen Telefonen: Löscht jemand eins, steht es sofort
        wieder unter „Neues Gerät gesehen“, fragt seine Datei aber erst beim nächsten Neustart an. Ohne Antwort nach
        10, 20, 40 … min wieder, höchstens alle 24 h."""
        ziel = self.ordner / "gesehen"
        for p in sorted(ziel.glob("*.json")):
            mac, jetzt = p.stem, self.uhr()
            versuche, ab = self._gefragt.get(mac, (0, -1e9))
            if jetzt < ab:
                continue
            try:
                meldung = json.loads(p.read_text(encoding="utf-8"))
                if meldung.get("typ") or not meldung.get("adresse"):
                    continue
            except (OSError, ValueError, AttributeError):
                continue
            self._gefragt[mac] = (versuche + 1, jetzt + min(86400, 600 * 2 ** min(versuche, 8)))
            self._typ_ergaenzen(ziel, mac, meldung)
        if len(self._gefragt) > 4 * GESEHEN_MAX:
            self._gefragt.clear()

    def _aufraeumen(self, ziel: Path) -> None:
        """gesehen/ auf GESEHEN_MAX Meldungen begrenzen, die ältesten (Änderungszeit) zuerst löschen"""
        with self._sperre:
            dateien = []
            for p in ziel.glob("*.json"):
                try:
                    dateien.append((p.stat().st_mtime, p.name, p))
                except OSError:
                    pass
            dateien.sort()
            for _, _, p in dateien[:max(0, len(dateien) - GESEHEN_MAX)]:
                try:
                    p.unlink()
                except OSError:
                    pass

    def _protokoll(self, weg: str, adresse: str, name: str, status: int) -> None:
        self.log(f"cisco: {weg} {adresse} {_sauber(name)} {status}")

    # ---------------- TFTP ----------------

    def _tftp_schleife(self) -> None:
        s = self._tftp
        while self._weiter:
            try:
                data, addr = s.recvfrom(2048)
            except OSError:
                return
            if not erlaubt(addr[0]) or len(data) < 4 or struct.unpack("!H", data[:2])[0] != 1:
                continue
            teile = data[2:].split(b"\0")
            name = teile[0].decode(errors="replace")
            opts = {}
            for i in range(2, len(teile) - 1, 2):
                if teile[i]:
                    opts[teile[i].decode(errors="replace").lower()] = teile[i + 1].decode(errors="replace")
            if not self._laeufe.acquire(blocking=False):
                continue
            threading.Thread(target=self._tftp_senden, args=(name, opts, addr), daemon=True).start()

    def _tftp_port(self, t: socket.socket) -> None:
        """Aus TFTP_ANTWORT: Kam die Anfrage über die gemeinsame Adresse zweier Server, erkennt kamailio/adresse_tragen.py die
        Antwort daran und gibt ihr dieselbe Adresse"""
        for _ in range(20):
            try:
                return t.bind((self.host, random.randint(*TFTP_ANTWORT)))
            except OSError:
                pass
        t.bind((self.host, 0))

    def _tftp_senden(self, name: str, opts: dict, addr) -> None:
        try:
            t = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                self._tftp_port(t)              # Antwort von neuem Port
                t.settimeout(2)
                p = self.datei(name)
                daten = self.standarddatei(name, addr[0]) if p is None else None
                if p is None and daten is None:
                    self._protokoll("tftp", addr[0], name, 404)
                    self.melden(name, addr[0], "tftp")
                    self.erkennen(name, addr[0])
                    t.sendto(struct.pack("!HH", 5, 1) + b"File not found\0", addr)
                    return
                try:
                    f = p.open("rb") if p else io.BytesIO(daten)
                except OSError:
                    t.sendto(struct.pack("!HH", 5, 1) + b"File not found\0", addr)
                    self._protokoll("tftp", addr[0], name, 404)
                    return
                with f:
                    groesse = p.stat().st_size if p else len(daten)
                    blk = 512
                    oack = {}
                    if "blksize" in opts:
                        try:
                            blk = max(8, min(int(opts["blksize"]), 1428))
                            oack["blksize"] = str(blk)
                        except ValueError:
                            pass
                    if "tsize" in opts:
                        oack["tsize"] = str(groesse)
                    if oack:
                        pkt = struct.pack("!H", 6) + b"".join(
                            k.encode() + b"\0" + v.encode() + b"\0" for k, v in oack.items())
                        if not _senden_warten(t, pkt, addr, 0):
                            self._protokoll("tftp", addr[0], name, 408)
                            return
                    n = 1
                    while True:
                        chunk = f.read(blk)
                        if not _senden_warten(t, struct.pack("!HH", 3, n & 0xFFFF) + chunk, addr, n & 0xFFFF):
                            self._protokoll("tftp", addr[0], name, 408)
                            return
                        n += 1
                        if len(chunk) < blk:
                            break
                self._protokoll("tftp", addr[0], name, 200)
            finally:
                t.close()
        except Exception as e:      # ein kaputter Auftrag darf den Dienst nie anhalten
            self.log(f"cisco: tftp {addr[0]} Fehler {e.__class__.__name__}")
        finally:
            self._laeufe.release()

    # ---------------- HTTP ----------------

    def _handler(self):
        dienst = self

        class H(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            timeout = HTTP_TIMEOUT

            def log_message(self, *a):
                pass

            def handle(self):
                if not erlaubt(self.client_address[0]):
                    return              # keine Antwort
                super().handle()

            def _antwort(self, kopf: bool):
                roh = urlsplit(self.path).path
                name = unquote(roh)
                if roh.startswith("/ipphone/") and not name.startswith("/ipphone/uds"):      # uds nur verschlüsselt (8443)
                    status, kopfzeilen, body = dienst.telefondienst(self.path, self.client_address[0], self.headers.get("Host", ""))
                    self.send_response(status)
                    for k, v in kopfzeilen.items():
                        self.send_header(k, v)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    if not kopf:
                        self.wfile.write(body)
                    dienst._protokoll("http", self.client_address[0], name.lstrip("/"), status)
                    return
                p = dienst.datei(name)
                daten = dienst.standarddatei(name, self.client_address[0]) if p is None else None
                if p is None and daten is None:
                    body = b"Not found\n"
                    self.send_response(404)
                    self.send_header("Content-Type", "text/plain")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    if not kopf:
                        self.wfile.write(body)
                    dienst._protokoll("http", self.client_address[0], name.lstrip("/"), 404)
                    dienst.melden(name.lstrip("/"), self.client_address[0], "http", self.headers.get("User-Agent", "")[:200])
                    dienst.erkennen(name, self.client_address[0])
                    return
                try:
                    f = p.open("rb") if p else io.BytesIO(daten)
                except OSError:
                    self.send_error(404)
                    return
                with f:
                    groesse = p.stat().st_size if p else len(daten)
                    self.send_response(200)
                    self.send_header("Content-Type", TEXT.get(p.suffix.lower(), "application/octet-stream") if p else "text/xml")
                    self.send_header("Content-Length", str(groesse))
                    self.end_headers()
                    if not kopf:
                        while True:
                            b = f.read(65536)
                            if not b:
                                break
                            self.wfile.write(b)
                dienst._protokoll("http", self.client_address[0], name.lstrip("/"), 200)

            def do_GET(self):
                self._antwort(False)

            def do_HEAD(self):
                self._antwort(True)

        return H

    # ---------------- Jabber: UDS über HTTPS ----------------

    def _uds_handler(self):
        dienst = self

        class U(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            timeout = HTTP_TIMEOUT

            def log_message(self, *a):
                pass

            def handle(self):
                if not erlaubt(self.client_address[0]):
                    return
                try:
                    super().handle()        # hier auch der TLS-Handshake: ein stummer Client hält nur seinen Faden
                except OSError as e:
                    dienst._protokoll("uds", self.client_address[0], type(e).__name__, 0)

            def do_GET(self):
                pfad, inhalt = self.path, None
                # Sammelabfrage im Verzeichnis, Formular der Anmeldeseite (jabber_sso.py)
                if self.command == "POST" and urlsplit(pfad).path in ("/cucm-uds/private/users", "/ssosp/oauth/authorize", "/ssosp/token/access_token") \
                        or self.command == "POST" and EPAS.match(pfad):
                    laenge = self.headers.get("Content-Length", "")
                    if laenge.isdigit() and len(laenge) < 6 and int(laenge) <= 65536:
                        inhalt = self.rfile.read(int(laenge))
                    elif self.headers.get("Transfer-Encoding", "").lower() == "chunked":
                        inhalt = stuecke(self.rfile)
                        if inhalt is None:
                            self.close_connection = True
                            return
                if pfad.startswith("/cucm-uds/"):
                    status, kopf, body = dienst.telefondienst("/ipphone/uds/" + pfad[len("/cucm-uds/"):], self.client_address[0],
                                                              self.headers.get("Host", ""), self.headers.get("Authorization", ""), inhalt)
                elif inhalt is not None and (m := EPAS.match(pfad)):       # Chat: Anmeldung und Einstellungen
                    status, kopf, body = dienst.telefondienst("/ipphone/epas/" + m.group(1), self.client_address[0],
                                                              self.headers.get("Host", ""), self.headers.get("Authorization", ""), inhalt,
                                                              {"Content-Type": "text/xml; charset=utf-8"})
                elif pfad.startswith("/ssosp/"):
                    mit = {k: self.headers[k] for k in ("Accept-Language", "User-Agent", "Cookie") if self.headers.get(k)}
                    if inhalt is not None:
                        mit["Content-Type"] = "application/x-www-form-urlencoded"
                    status, kopf, body = dienst.telefondienst("/ipphone/uds-sso/" + pfad[len("/ssosp/"):], self.client_address[0],
                                                              self.headers.get("Host", ""), self.headers.get("Authorization", ""), inhalt, mit)
                    if status != 200 and urlsplit(pfad).path.rstrip("/") == "/ssosp/ws/public/singleSignOn":
                        status, kopf, body = 200, {"Content-Type": "text/xml; charset=UTF-8"}, KEIN_SSO
                else:                       # emservice, ccmcip: gibt es hier nicht
                    status, kopf, body = 404, {"Content-Type": "text/plain"}, b"Not found\n"
                self.send_response(status)
                for k, v in kopf.items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(body)))
                if self.command != "GET" and inhalt is None:   # den Inhalt der Anfrage liest niemand
                    self.send_header("Connection", "close")
                    self.close_connection = True
                self.end_headers()
                self.wfile.write(body)
                dienst._protokoll("uds", self.client_address[0], unquote(urlsplit(pfad).path).lstrip("/"), status)

            do_POST = do_PUT = do_GET

        return U

    # ---------------- Jabber: Chat (XMPP) ----------------

    def chat_abgleich(self) -> None:
        """TCP 5222 an, solange telrise ein Ziel nennt und es ein Zertifikat gibt"""
        soll = self._uds is not None and (self.ordner / CHAT_ZIEL).is_file()
        if soll and self._chat is None:
            self._chat = s = socket.create_server((self.host, self.chat_port), backlog=50)
            self.chat_port = s.getsockname()[1]
            threading.Thread(target=self._chat_schleife, args=(s,), daemon=True).start()
            self.log(f"cisco: Chat für Jabber auf {self.host}, TCP {self.chat_port}")
        elif not soll and self._chat is not None:
            s, self._chat = self._chat, None
            try:
                s.shutdown(socket.SHUT_RDWR)      # weckt accept()
            except OSError:
                pass
            s.close()
            self.log("cisco: Chat für Jabber aus")

    def _chat_schleife(self, server) -> None:
        platz = threading.BoundedSemaphore(CHAT_MAX)

        def einer(s, adresse):
            try:
                self._chat_verbindung(s, adresse)
            except (OSError, ValueError) as e:
                self._protokoll("chat", adresse, type(e).__name__, 0)
            finally:
                s.close()
                platz.release()

        while self._chat is server:
            try:
                s, adr = server.accept()
            except OSError:
                if self._chat is server:
                    time.sleep(1)
                continue
            if not erlaubt(adr[0]) or not platz.acquire(blocking=False):
                s.close()
                continue
            threading.Thread(target=einer, args=(s, adr[0]), daemon=True).start()

    def _chat_verbindung(self, s, adresse: str) -> None:
        def bis(muster, rest: bytes = b"") -> tuple:
            while not (m := muster.search(rest)):
                daten = s.recv(4096)
                if not daten or len(rest) > 8192:
                    raise ValueError("Strom")
                rest += daten
            return m, rest[m.end():]
        s.settimeout(15)
        s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        kopf, rest = bis(re.compile(rb"<stream:stream\b[^>]*>"))
        an = re.search(rb"\bto=[\"']([A-Za-z0-9.-]{1,253})[\"']", kopf.group(0))
        s.sendall(XMPP_KOPF.format(secrets.token_hex(8), an.group(1).decode() if an else self.host).encode())
        bis(re.compile(rb"<starttls\b[^>]*/>|<starttls\b[^>]*>\s*</starttls\s*>"), rest)
        s.sendall(b'<proceed xmlns="urn:ietf:params:xml:ns:xmpp-tls"/>')
        ziel, port = (self.ordner / CHAT_ZIEL).read_text().strip().rsplit(":", 1)
        with self._uds.ctx.wrap_socket(s, server_side=True) as tls, socket.create_connection((ziel, int(port)), timeout=5) as web:
            self._protokoll("chat", adresse, "verbunden", 200)
            tls.settimeout(30)
            web.settimeout(30)
            web.sendall(f"TELRISE {adresse}\n".encode())
            while True:                 # ein Faden für beide Richtungen: Eine TLS-Verbindung darf nur einer benutzen
                if not tls.pending():
                    bereit = select.select([tls, web], [], [], 60)[0]
                    if web in bereit:
                        daten = web.recv(16384)
                        if not daten:
                            return
                        tls.sendall(daten)
                    if tls not in bereit:
                        continue
                daten = tls.recv(16384)
                if not daten:
                    return
                web.sendall(daten)

    # ---------------- Jabber: Meldungen der Voicemail (Bayeux) ----------------

    def vm_stand(self, abo: str, adresse: str) -> tuple[int, dict]:
        """(Status, {Kennung: gelesen}) von telrise"""
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,120}", abo):
            return 401, {}
        status, _, body = self.telefondienst("/ipphone/uds-vm/stand/" + abo, adresse, "")
        try:
            return status, json.loads(body) if status == 200 else {}
        except ValueError:
            return 502, {}

    def vm_nachricht(self, n: dict, adresse: str) -> list[dict]:
        """Antwort auf eine Bayeux-Nachricht von Jabber"""
        kanal, jetzt = str(n.get("channel", "")), time.monotonic()
        rat = {"reconnect": "retry", "interval": 2000, "timeout": (VM_WARTEN + 15) * 1000}
        aus = {"channel": kanal, "id": n.get("id"), "successful": True, "advice": rat}
        with self._sperre:
            for k in [k for k, c in self._vm_clients.items() if jetzt - c["zeit"] > 600]:
                del self._vm_clients[k]
            if kanal == "/meta/handshake":
                if len(self._vm_clients) >= VM_CLIENTS:
                    return [{**aus, "successful": False, "error": "503::Too many clients"}]
                cid = secrets.token_hex(16)
                self._vm_clients[cid] = {"zeit": jetzt, "abo": "", "kanal": "", "stand": {}}
                return [{**aus, "clientId": cid, "version": "1.0", "minimumVersion": "0.9", "supportedConnectionTypes": ["long-polling"]}]
            cid = str(n.get("clientId", ""))
            c = self._vm_clients.get(cid)
            if c is None:
                return [{**aus, "successful": False, "error": "402::Unknown client", "advice": {**rat, "reconnect": "handshake"}}]
            c["zeit"] = jetzt
            if kanal == "/meta/disconnect":
                del self._vm_clients[cid]
        aus["clientId"] = cid
        if kanal == "/meta/subscribe":
            aus["subscription"] = ziel = str(n.get("subscription", ""))
            if ziel != c["kanal"]:          # dasselbe Abo erneuert Jabber laufend, dabei darf nichts verloren gehen
                status, stand = self.vm_stand(ziel.rpartition("/")[2], adresse)
                if status != 200:
                    return [{**aus, "successful": False, "error": "403::Forbidden"}]
                c.update(abo=ziel.rpartition("/")[2], kanal=ziel, stand=stand)
        elif kanal == "/meta/unsubscribe":
            aus["subscription"] = n.get("subscription")
            c.update(abo="", kanal="")
        elif kanal == "/meta/connect":
            return self._vm_warten(c, adresse) + [aus]
        return [aus]

    def _vm_warten(self, c: dict, adresse: str) -> list[dict]:
        """Hält die Anfrage, bis sich am Postfach etwas ändert, höchstens VM_WARTEN Sekunden"""
        ende = time.monotonic() + VM_WARTEN
        while c["abo"] and self._weiter:
            status, neu = self.vm_stand(c["abo"], adresse)
            alt, kanal = c["stand"], c["kanal"]
            if status == 200 and neu != alt:
                c["stand"] = neu
                arten = [(k, "SAVED_MESSAGE" if g else "UNREAD_MESSAGE") for k, g in neu.items() if k in alt and alt[k] != g]
                arten += [(k, "NEW_MESSAGE") for k in neu if k not in alt]
                arten += [(k, a) for k in alt if k not in neu for a in ("DELETED_MESSAGE", "DELETED_MESSAGE_DELETE")]
                return [{"channel": kanal, "id": secrets.token_hex(4), "data": {"EventType": a, "MessageInfo": [{"MsgId": k}]}} for k, a in arten]
            rest = ende - time.monotonic()
            if rest <= 0:
                break
            time.sleep(min(VM_TAKT, rest))
        c["zeit"] = time.monotonic()
        return []

    def _vm_handler(self):
        dienst = self

        class V(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            timeout = 60

            def log_message(self, *a):
                pass

            def handle(self):
                if not erlaubt(self.client_address[0]):
                    return
                try:
                    super().handle()
                except OSError:             # Jabber beendet, Netz gewechselt
                    pass

            def do_POST(self):
                laenge, status, aus = self.headers.get("Content-Length", ""), 200, []
                try:
                    if not (laenge.isdigit() and len(laenge) < 6 and int(laenge) <= 65536):
                        raise ValueError
                    d = json.loads(self.rfile.read(int(laenge)))
                    if not urlsplit(self.path).path.startswith("/vmevents/cometd"):
                        status = 404
                    else:
                        for n in (d if isinstance(d, list) else [d])[:10]:
                            aus += dienst.vm_nachricht(n, self.client_address[0])
                except (ValueError, AttributeError):
                    status = 400
                    self.close_connection = True
                body = json.dumps(aus, separators=(",", ":")).encode()      # eine Zeile: Jabber trennt an Zeilenumbrüchen
                self.send_response(status)
                self.send_header("Content-Type", "application/json;charset=UTF-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                was = [str(n.get("data", {}).get("EventType") or n.get("channel")) + ("" if n.get("successful", True) else " abgelehnt") for n in aus]
                if was != ["/meta/connect"]:
                    dienst._protokoll("voicemail", self.client_address[0], ", ".join(was)[:200], status)

        return V

    def uds_abgleich(self) -> None:
        """HTTPS 8443 an, solange telrise ein Zertifikat ablegt; ein neues gilt ohne Neustart"""
        cert, key = (self.ordner / ".uds" / n for n in ("cert.pem", "key.pem"))
        try:
            stand = (cert.stat().st_mtime_ns, key.stat().st_mtime_ns)
        except OSError:
            stand = None
        if stand == self._uds_stand:
            return
        if stand is None:
            self._uds.shutdown()
            self._uds.server_close()
            self._uds = self._uds_stand = None
            if self._vm:
                self._vm.shutdown()
                self._vm.server_close()
                self._vm = None
            self.log("cisco: Jabber-Anmeldung aus")
            return
        if self._uds is None:
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(cert, key)

            class S(http.server.ThreadingHTTPServer):
                daemon_threads = True

                def get_request(self):
                    s, a = super().get_request()
                    return ctx.wrap_socket(s, server_side=True, do_handshake_on_connect=False), a

            self._uds = S((self.host, self.uds_port), self._uds_handler())
            self._uds.ctx = ctx
            self.uds_port = self._uds.server_address[1]
            threading.Thread(target=self._uds.serve_forever, daemon=True).start()
            self.log(f"cisco: Jabber-Anmeldung auf {self.host}, HTTPS {self.uds_port}")
            try:                        # ist der Port belegt, geht nur die Meldung neuer Nachrichten nicht
                self._vm = S((self.host, self.vm_port), self._vm_handler())
                self.vm_port = self._vm.server_address[1]
                threading.Thread(target=self._vm.serve_forever, daemon=True).start()
                self.log(f"cisco: Voicemail-Meldungen für Jabber auf {self.host}, HTTPS {self.vm_port}")
            except OSError as e:
                self.log(f"cisco: Voicemail-Meldungen für Jabber nicht möglich, HTTPS {self.vm_port}: {e.__class__.__name__}")
        else:
            self._uds.ctx.load_cert_chain(cert, key)
        self._uds_stand = stand

    def _uds_schleife(self) -> None:
        fehler = ""
        while self._weiter:
            try:
                self.uds_abgleich()
                self.chat_abgleich()
                fehler = ""
            except (OSError, ValueError) as e:      # Port belegt, Zertifikat halb geschrieben: gleich noch einmal
                if type(e).__name__ != fehler:
                    fehler = type(e).__name__
                    self.log(f"cisco: Jabber-Anmeldung nicht bereit ({e})")
            time.sleep(5)

    # ---------------- Start und Stopp ----------------

    def start(self) -> None:
        self._weiter = True
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind((self.host, self.tftp_port))
        self.tftp_port = s.getsockname()[1]
        self._tftp = s
        http.server.ThreadingHTTPServer.allow_reuse_address = True
        http.server.ThreadingHTTPServer.daemon_threads = True
        self._http = http.server.ThreadingHTTPServer((self.host, self.http_port), self._handler())
        self.http_port = self._http.server_address[1]
        try:
            if self.abgeben and rechte_abgeben():
                self.log("cisco: Rechte auf Benutzer cme abgegeben")
        except OSError as e:
            self.log(f"cisco: Wechsel auf Benutzer cme gescheitert ({e.__class__.__name__}), Dienst beendet")
            sys.exit(1)
        threading.Thread(target=self._tftp_schleife, daemon=True).start()
        threading.Thread(target=self._http.serve_forever, daemon=True).start()
        threading.Thread(target=self._uds_schleife, daemon=True).start()
        self.log(f"cisco: gestartet auf {self.host}, TFTP {self.tftp_port}, HTTP {self.http_port}")

    def stop(self) -> None:
        self._weiter = False
        if self._http:
            self._http.shutdown()
            self._http.server_close()
        if self._tftp:
            self._tftp.close()
        if self._chat:
            s, self._chat = self._chat, None
            s.close()
        if self._uds:
            self._uds.shutdown()
            self._uds.server_close()
        if self._vm:
            self._vm.shutdown()
            self._vm.server_close()


def _senden_warten(t, pkt, addr, ack) -> bool:
    for _ in range(5):
        t.sendto(pkt, addr)
        try:
            while True:
                d, a = t.recvfrom(1024)
                if a[0] == addr[0] and len(d) >= 4 and struct.unpack("!HH", d[:4]) == (4, ack):
                    return True
        except socket.timeout:
            continue
    return False


def main() -> None:
    host = os.environ.get("HOST_IP", "").strip()
    if not host:
        print("cisco: HOST_IP fehlt, der Dienst lauscht nicht auf allen Adressen", file=sys.stderr, flush=True)
        sys.exit(1)
    d = Dienst(Path(os.environ.get("CISCO_DIR", "/cisco")), host)
    d.start()
    while True:
        try:
            d.nachfragen()
        except Exception as e:  # noqa: BLE001           Fragen darf den Dienst nie beenden
            print(f"cisco: Nachfragen gescheitert ({e.__class__.__name__})", file=sys.stderr, flush=True)
        time.sleep(60)


if __name__ == "__main__":
    main()
