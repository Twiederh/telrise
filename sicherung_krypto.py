"""Verschlüsselung der Sicherungen (Kopien auf die Freigabe, Downloads): AES-256-GCM, Schlüssel per scrypt aus dem
„Kennwort für Sicherungen“. Eigenständig, damit man ein Archiv auch ohne Anlage öffnen kann:

    python3 sicherung_krypto.py entschluesseln <datei.tar.gz.tse> <ziel.tar.gz>

Das Kennwort wird abgefragt oder aus der Umgebung TELRISE_SICHERUNG_KENNWORT genommen, nie von der Befehlszeile.
Gebraucht wird nur Python 3 und das Paket „cryptography“.

Aufbau der Datei:
  Kopf (35 Byte): Kennung „TELRISE-TSE“, Version (1), log2(N), r, p von scrypt, 16 Byte Salz, Blockgröße (4 Byte, BE)
  Blöcke: je Blockgröße Klartext → Chiffrat + 16 Byte Prüfwert; der letzte Block darf kürzer sein.
  Nonce je Block: 11 Byte Zähler (BE) + 1 Byte „letzter Block“ (0/1); der Kopf ist bei jedem Block mitgeprüft (AAD).
Der letzte Block ist damit gekennzeichnet: Eine abgeschnittene Datei fällt auf, ebenso vertauschte oder geänderte
Blöcke.
"""
from __future__ import annotations

import hashlib
import os
import struct
import sys

KENNUNG = b"TELRISE-TSE"
VERSION = 1
ENDUNG = ".tse"
BLOCK = 1 << 20
LOG_N, R, P = 15, 8, 1                 # scrypt: 32 MiB, auf dem Server gut eine Zehntelsekunde
SALZ = 16
TAG = 16
KOPF = struct.Struct(f">{len(KENNUNG)}sBBBB{SALZ}sI")
UMGEBUNG = "TELRISE_SICHERUNG_KENNWORT"


class Fehler(ValueError):
    """Text für die Oberfläche"""


def _aes(schluessel: bytes):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    return AESGCM(schluessel)


def _schluessel(kennwort: str, salz: bytes, log_n: int, r: int, p: int) -> bytes:
    if not kennwort:
        raise Fehler("Kennwort für Sicherungen fehlt.")
    return hashlib.scrypt(kennwort.encode("utf-8"), salt=salz, n=1 << log_n, r=r, p=p, dklen=32,
                          maxmem=128 * r * ((1 << log_n) + p + 2) * 2)


def _nonce(nr: int, letzter: bool) -> bytes:
    return nr.to_bytes(11, "big") + (b"\x01" if letzter else b"\x00")


def laenge(klartext: int, block: int = BLOCK) -> int:
    """Größe der verschlüsselten Datei zu einer Klartextgröße (für Content-Length)"""
    return KOPF.size + klartext + TAG * max(1, -(-klartext // block))


def ist_verschluesselt(anfang: bytes) -> bool:
    return anfang.startswith(KENNUNG)


def _stuecke(lesen, groesse: int):
    """(Stück, letzter) – liest eins voraus, damit das letzte bekannt ist; eine leere Quelle ergibt ein leeres Stück"""
    def voll():
        teile, rest = [], groesse
        while rest:
            t = lesen(rest)
            if not t:
                break
            teile.append(t)
            rest -= len(t)
        return b"".join(teile)
    jetzt = voll()
    while True:
        dann = voll() if len(jetzt) == groesse else b""
        yield jetzt, not dann
        if not dann:
            return
        jetzt = dann


def verschluesselt(lesen, kennwort: str, block: int = BLOCK):
    """Generator über die verschlüsselte Datei; lesen(n) liefert Klartext (wie datei.read)"""
    salz = os.urandom(SALZ)
    kopf = KOPF.pack(KENNUNG, VERSION, LOG_N, R, P, salz, block)
    aes = _aes(_schluessel(kennwort, salz, LOG_N, R, P))
    yield kopf
    for nr, (stueck, letzter) in enumerate(_stuecke(lesen, block)):
        yield aes.encrypt(_nonce(nr, letzter), stueck, kopf)


def entschluesselt(lesen, kennwort: str):
    """Generator über den Klartext; Fehler bei falschem Kennwort, beschädigter oder abgeschnittener Datei"""
    from cryptography.exceptions import InvalidTag
    kopf = lesen(KOPF.size)
    if len(kopf) != KOPF.size or not ist_verschluesselt(kopf):
        raise Fehler("Keine verschlüsselte Sicherung (Kennung fehlt).")
    _, version, log_n, r, p, salz, block = KOPF.unpack(kopf)
    if version != VERSION:
        raise Fehler(f"Verschlüsselte Sicherung in unbekannter Fassung ({version}).")
    if not (10 <= log_n <= 20 and 1 <= r <= 16 and 1 <= p <= 4 and 1024 <= block <= 1 << 24):
        raise Fehler("Verschlüsselte Sicherung beschädigt (Kopf).")
    aes = _aes(_schluessel(kennwort, salz, log_n, r, p))
    for nr, (stueck, letzter) in enumerate(_stuecke(lesen, block + TAG)):
        try:
            yield aes.decrypt(_nonce(nr, letzter), stueck, kopf)
        except InvalidTag:
            if nr == 0:
                raise Fehler("Kennwort für Sicherungen falsch oder Datei beschädigt.") from None
            raise Fehler("Verschlüsselte Sicherung beschädigt oder abgeschnitten.") from None


def _schreiben(quelle, ziel, stuecke):
    """Ziel nur für den Besitzer lesbar; scheitert es, bleibt nichts liegen"""
    ziel = os.fspath(ziel)
    try:
        with open(quelle, "rb") as q, open(os.open(ziel, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as z:
            for stueck in stuecke(q.read):
                z.write(stueck)
    except BaseException:
        try:
            os.unlink(ziel)
        except OSError:
            pass
        raise


def verschluesseln(quelle, ziel, kennwort: str) -> None:
    _schreiben(quelle, ziel, lambda lesen: verschluesselt(lesen, kennwort))


def entschluesseln(quelle, ziel, kennwort: str) -> None:
    _schreiben(quelle, ziel, lambda lesen: entschluesselt(lesen, kennwort))


def main(argv) -> int:
    if len(argv) != 4 or argv[1] not in ("entschluesseln", "verschluesseln"):
        print("Aufruf: python3 sicherung_krypto.py entschluesseln|verschluesseln <datei> <ziel>\n"
              f"Das Kennwort wird abgefragt oder kommt aus der Umgebung {UMGEBUNG}.", file=sys.stderr)
        return 2
    kennwort = os.environ.get(UMGEBUNG) or ""
    if not kennwort:
        import getpass
        kennwort = getpass.getpass("Kennwort für Sicherungen: ")
    try:
        (entschluesseln if argv[1] == "entschluesseln" else verschluesseln)(argv[2], argv[3], kennwort)
    except (Fehler, OSError) as e:
        print(f"Fehler: {e}", file=sys.stderr)
        return 1
    print(f"{argv[3]} geschrieben.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
