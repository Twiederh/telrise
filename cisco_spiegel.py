#!/usr/bin/env python3
"""Dienst „cisco“ am Standort-Proxy: TFTP (69) und HTTP (6970) für die Cisco-Telefone im LAN des Standorts.

Liefert wie cisco_dienst.py an der Zentrale, aber aus einer Kopie (SPIEGEL_DIR, eigenes Volume), die er alle 30 s durch den
Tunnel mit der Zentrale abgleicht (cisco_standort.py). Ohne Zentrale liefert er den letzten Stand weiter. Unbekannte Telefone
meldet er der Zentrale, die Seiten am Display (/ipphone/…) reicht er dorthin durch.

Zwei Prozesse: Der Abgleich bleibt root (liest den Token aus standort.json, schreibt die Kopie), der Dienst, mit dem die
Telefone sprechen, wechselt nach dem Binden der Ports auf uid 10001 und liest nur. In DHCP-Option 150 steht am Standort die
LAN-Adresse des Proxys (LAN_IP oder die Adresse der Standardroute). Aufruf: python3 cisco_spiegel.py
"""
from __future__ import annotations

import hashlib
import http.client
import ipaddress
import json
import os
import signal
import socket
import sys
import time
from pathlib import Path
from urllib.parse import quote, urlencode

import cisco_dienst

TAKT = 30
TUNNEL_WEB_PORT = 8091                  # standort_proxy.TUNNEL_WEB_PORT
PFAD = "/client/v1/standort/cisco"
ZUGANG = ".zugang"                      # Adresse und Token für den Dienst (0644 im Volume des Dienstes, nie ausgeliefert)


def lan_adresse() -> str:
    """LAN_IP, sonst die Adresse der Standardroute (baut keine Verbindung auf); "" = noch kein Netz"""
    if fest := os.environ.get("LAN_IP", "").strip():
        return fest
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("1.1.1.1", 9))
            return s.getsockname()[0]
        except OSError:
            return ""


def kopplung(datei: Path) -> tuple[str, str] | None:
    """(Tunneladresse der Zentrale, Token) aus standort.json"""
    try:
        k = json.loads(datei.read_text(encoding="utf-8"))
        return str(ipaddress.IPv4Address(k["zentrale_wg_ip"])), str(k["token"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def name_gueltig(name: str) -> bool:
    teile = name.split("/")
    return bool(name) and "\0" not in name and "\\" not in name and not any(t in ("", "..") or t.startswith(".") for t in teile) \
        and teile[0] != "gesehen"


class Spiegel:
    """Abgleich der Kopie mit der Zentrale"""

    def __init__(self, ordner: Path, kopplungsdatei: Path, lan: str, port: int = TUNNEL_WEB_PORT):
        self.ordner, self.kopplungsdatei, self.lan, self.port = Path(ordner), kopplungsdatei, lan, port
        self.stand = ""
        self.summen: dict[str, str] = {}
        self.gemeldet: dict[str, float] = {}
        self.meldung = None
        (self.ordner / "gesehen").mkdir(parents=True, exist_ok=True)
        os.chmod(self.ordner / "gesehen", 0o777)        # schreibt der Dienst (uid 10001)

    def _anfrage(self, methode: str, pfad: str, koerper: bytes | None = None, zeit: float = 20):
        k = kopplung(self.kopplungsdatei)
        if k is None:
            raise RuntimeError("noch nicht gekoppelt")
        c = http.client.HTTPConnection(k[0], self.port, timeout=zeit)
        try:
            c.request(methode, PFAD + pfad, body=koerper, headers={"Authorization": f"Bearer {k[1]}", "Content-Type": "application/json"})
            r = c.getresponse()
            if r.status == 404 and pfad.startswith("/liste"):
                raise RuntimeError("Die Zentrale kennt den Dienst noch nicht, bitte aktualisieren")
            if r.status != 200:
                raise RuntimeError(f"Zentrale antwortet {r.status}")
            return c, r
        except BaseException:
            c.close()
            raise

    def _json(self, methode: str, pfad: str, koerper: bytes | None = None) -> dict:
        c, r = self._anfrage(methode, pfad, koerper)
        try:
            return json.loads(r.read())
        finally:
            c.close()

    def _ablegen(self, name: str, daten: bytes) -> None:
        ziel = self.ordner / name
        ziel.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.ordner / ".laden"
        tmp.write_bytes(daten)
        os.chmod(tmp, 0o644)
        tmp.replace(ziel)

    def _laden(self, e: dict) -> None:
        name, tmp, h = e["name"], self.ordner / ".laden", hashlib.sha256()
        c, r = self._anfrage("GET", "/datei?name=" + quote(name, safe=""), zeit=60)
        try:
            with tmp.open("wb") as f:
                while teil := r.read(1 << 18):
                    h.update(teil)
                    f.write(teil)
        finally:
            c.close()
        if h.hexdigest() != e["sha"]:
            raise RuntimeError(f"{name} unvollständig")
        os.chmod(tmp, 0o644)
        (self.ordner / name).parent.mkdir(parents=True, exist_ok=True)
        tmp.replace(self.ordner / name)
        self.summen[name] = e["sha"]

    def _summe(self, name: str) -> str:
        if name not in self.summen:
            try:
                with (self.ordner / name).open("rb") as f:
                    self.summen[name] = hashlib.file_digest(f, "sha256").hexdigest()
            except OSError:
                return ""
        return self.summen[name]

    def abgleichen(self) -> None:
        a = self._json("GET", "/liste?" + urlencode({"lan": self.lan, "stand": self.stand}))
        if a.get("gleich"):
            return
        dateien = [e for e in a["dateien"] if name_gueltig(e["name"])]
        telefone = [t for t in a["telefone"] if name_gueltig(t["name"]) and "/" not in t["name"]]
        # Erst Firmware und übrige Dateien, dann die Telefondateien: Ein Telefon soll nie nach einer Firmware fragen,
        # die hier noch nicht liegt
        neu = [e for e in dateien if self._summe(e["name"]) != e["sha"]]
        for e in neu:
            self._laden(e)
        for t in telefone:
            daten = t["text"].encode("utf-8")
            if self._summe(t["name"]) != (summe := hashlib.sha256(daten).hexdigest()):
                self._ablegen(t["name"], daten)
                self.summen[t["name"]] = summe
        soll = {e["name"] for e in dateien} | {t["name"] for t in telefone}
        for p in list(self.ordner.rglob("*")):
            rel = p.relative_to(self.ordner)
            if p.is_file() and rel.parts[0] != "gesehen" and not rel.parts[0].startswith(".") and rel.as_posix() not in soll:
                p.unlink()
                self.summen.pop(rel.as_posix(), None)
        self.stand = a["stand"]
        print(f"cisco: {len(telefone)} Telefon(e) und {len(dateien)} Datei(en) der Zentrale, {len(neu)} neu geladen", flush=True)

    def melden(self) -> None:
        """Neue Meldungen des Dienstes (gesehen/) an die Zentrale"""
        offen, zeiten = [], {}
        for p in (self.ordner / "gesehen").glob("*.json"):
            try:
                zeit = p.stat().st_mtime
                if self.gemeldet.get(p.name) != zeit:
                    offen.append(json.loads(p.read_text(encoding="utf-8")))
                    zeiten[p.name] = zeit
            except (OSError, ValueError):
                continue
        if offen:
            self._json("POST", "/gesehen", json.dumps(offen).encode())
            self.gemeldet.update(zeiten)

    def zugang(self) -> None:
        k = kopplung(self.kopplungsdatei)
        text = json.dumps({"host": k[0], "port": self.port, "token": k[1]}) if k else "{}"
        p = self.ordner / ZUGANG
        if not p.is_file() or p.read_text() != text:
            self._ablegen(ZUGANG, text.encode())

    def takt(self) -> None:
        try:
            self.zugang()
            self.abgleichen()
            self.melden()
            meldung = ""
        except (OSError, http.client.HTTPException, RuntimeError, ValueError, KeyError, TypeError) as e:
            meldung = str(e) if isinstance(e, RuntimeError) else type(e).__name__
        if meldung != self.meldung:              # nur Wechsel
            print(f"cisco: Abgleich mit der Zentrale {'gescheitert (' + meldung + ')' if meldung else 'in Ordnung'}", flush=True)
            self.meldung = meldung


class StandortDienst(cisco_dienst.Dienst):
    def telefondienst(self, pfad: str, adresse: str, host: str) -> tuple[int, dict, bytes]:
        """/ipphone/… an die Zentrale; im Notbetrieb gibt es diese Seiten nicht"""
        try:
            z = json.loads((self.ordner / ZUGANG).read_text())
            c = http.client.HTTPConnection(z["host"], z["port"], timeout=4)
            try:
                c.request("GET", PFAD + pfad, headers={"Authorization": f"Bearer {z['token']}", "X-Telrise-Telefon": adresse,
                                                       "X-Telrise-Host": host or f"{self.host}:{self.http_port}"})
                r = c.getresponse()
                body = r.read(1_000_000)
                return r.status, {k: r.headers[k] for k in cisco_dienst.WEITER if r.headers.get(k)}, body
            finally:
                c.close()
        except (OSError, ValueError, KeyError, http.client.HTTPException):
            return 502, {"Content-Type": "text/plain"}, b"Zentrale nicht erreichbar\n"


def dienst(ordner: Path, lan: str) -> None:
    d = StandortDienst(ordner, lan)
    try:
        d.start()
    except OSError as e:
        print(f"cisco: Port 69 (TFTP) oder 6970 auf {lan} nicht frei ({e.strerror}), Cisco-Telefone bekommen hier keine Einstellungen", flush=True)
        time.sleep(60)
        os._exit(1)
    while True:
        try:
            d.nachfragen()
        except Exception as e:  # noqa: BLE001
            print(f"cisco: Nachfragen gescheitert ({type(e).__name__})", flush=True)
        time.sleep(60)


def main() -> None:
    os.umask(0o022)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    ordner = Path(os.environ.get("SPIEGEL_DIR", "/spiegel"))
    while not (lan := lan_adresse()):
        time.sleep(5)
    s = Spiegel(ordner, Path(os.environ.get("WG_DATA", "/data/wg")) / "standort.json", lan)
    kind = os.fork()
    if kind == 0:
        signal.signal(signal.SIGTERM, signal.SIG_DFL)
        dienst(ordner, lan)
    try:
        while True:
            s.takt()
            for _ in range(TAKT):
                time.sleep(1)
                if os.waitpid(kind, os.WNOHANG)[0]:
                    kind = 0
                    print("cisco: Dienst beendet, Neustart", flush=True)
                    sys.exit(1)
            if (neu := lan_adresse()) and neu != lan:
                print(f"cisco: neue LAN-Adresse {neu}, Neustart", flush=True)
                sys.exit(1)
    finally:
        if kind:
            os.kill(kind, signal.SIGTERM)


if __name__ == "__main__":
    main()
