"""Verschlüsselung zu den Tischtelefonen (nur Anlage ohne CME): Zertifikat des Servers und ITL-Datei.

Cisco-Telefone prüfen das Zertifikat des SIP-Servers nicht gegen öffentliche Aussteller, sondern gegen ihre ITL-Datei
(Initial Trust List): Dort steht genau das Zertifikat, dem sie vertrauen, unterschrieben von einem Schlüssel (SAST), den
sie sich beim ersten Mal merken. Beide Schlüssel dürfen sich deshalb nie von selbst ändern; mit einem neuen SAST-Schlüssel
nimmt ein Telefon erst nach „Sicherheitseinstellungen zurücksetzen“ am Gerät wieder eine ITL an. Darum ein eigenes, lange
gültiges Zertifikat statt des Let's-Encrypt-Zertifikats.

Dokument `cisco-tls` (Schlüssel mit geheim.Geheim verschlüsselt); der zweite Server (redundanz.py) bekommt es mit der
Datenbank und weist sich damit genauso aus."""
from __future__ import annotations

import datetime
import os
import secrets
import struct
import threading
import time
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

DOKUMENT = "cisco-tls"
PORT = int(os.environ.get("TEL_TLS_PORT", "5063") or 5063)
ORDNER = "telefon-tls"            # unter PHONEAPP_DATA_DIR, Kamailio liest cert.pem und key.pem
# Telefone ohne gestellte Uhr bauen die Verbindung schon beim Start auf; Ende vor dem Überlauf der 32-Bit-Zeit
_VON, _BIS = datetime.datetime(2015, 1, 1), datetime.datetime(2037, 12, 31)
_SAST, _CCM = 0, 1                # Rollen in der ITL


def _zertifikat(name: str) -> tuple[bytes, str]:
    """(Zertifikat PEM, Schlüssel PEM), selbst unterschrieben, RSA 2048. Aufbau wie `mkcert` von usecallmanager.nz:
    O und OU sind Pflicht, sonst verwirft das Telefon die ITL („Identity Verification Failed“)."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    wer = x509.Name([x509.NameAttribute(o, name) for o in (NameOID.COMMON_NAME, NameOID.ORGANIZATION_NAME,
                                                           NameOID.ORGANIZATIONAL_UNIT_NAME)])
    cert = (x509.CertificateBuilder().subject_name(wer).issuer_name(wer).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(_VON).not_valid_after(_BIS)
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .add_extension(x509.KeyUsage(True, False, True, True, False, True, True, False, False), critical=False)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH, ExtendedKeyUsageOID.CLIENT_AUTH,
                                                  x509.ObjectIdentifier("1.3.6.1.5.5.7.3.5")]), critical=False)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(name.lower())]), critical=False)
            .sign(key, hashes.SHA256()))
    return (cert.public_bytes(serialization.Encoding.PEM),
            key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                              serialization.NoEncryption()).decode())


_ERZEUGEN = threading.Lock()


def laden(db, geheim) -> dict | None:
    """{"cert", "key", "sast_cert", "sast_key", "zeit"}; beim ersten Mal erzeugt. None: Schlüssel nicht lesbar – dann nie
    neue erzeugen, die Telefone hängen an den alten."""
    with _ERZEUGEN:           # zwei Aufrufe zugleich erzeugten sonst zwei Zertifikate, die Telefone hingen am verlorenen
        doc = db.get(DOKUMENT, {})
        if not doc:
            marke = secrets.token_hex(3)
            cert, key = _zertifikat(f"Telrise-Server-{marke}")
            sast, skey = _zertifikat(f"CME-ITL-{marke}")
            doc = {"cert": cert.decode(), "key": geheim.zu(key).decode(), "sast_cert": sast.decode(),
                   "sast_key": geheim.zu(skey).decode(), "zeit": int(time.time())}
            db.put(DOKUMENT, doc)
            print("Cisco: Zertifikat für verschlüsselte Telefone erzeugt", flush=True)
    key, skey = (geheim.auf(doc[k].encode()) for k in ("key", "sast_key"))
    return {**doc, "key": key, "sast_key": skey} if key and skey else None


def schreiben(t: dict, datadir: Path) -> None:
    """Zertifikat und Schlüssel für Kamailio; nur bei Änderung, erst der Schlüssel"""
    ziel = Path(datadir) / ORDNER
    ziel.mkdir(mode=0o700, parents=True, exist_ok=True)
    for name, text, modus in (("key.pem", t["key"], 0o600), ("cert.pem", t["cert"], 0o644)):
        p = ziel / name
        if p.is_file() and p.read_text() == text:
            continue
        tmp = ziel / f".{name}.tmp"
        tmp.unlink(missing_ok=True)
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, modus), "w") as f:
            f.write(text)
        os.replace(tmp, p)


# --- ITL: Felder als Kennung (1 Byte), Länge (2 Byte), Wert ---
def _feld(art: int, wert: bytes) -> bytes:
    return struct.pack(">BH", art, len(wert)) + wert


def _name(n: x509.Name) -> bytes:
    return ",".join(a.rfc4514_string() for a in n).encode() + b"\0"


def _nummer(c: x509.Certificate) -> bytes:
    return c.serial_number.to_bytes((c.serial_number.bit_length() + 7) // 8, "big")


def _eintrag(c: x509.Certificate, rolle: int) -> bytes:
    pub = c.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.PKCS1)
    x = (_feld(3, _name(c.subject)) + _feld(5, _name(c.issuer)) + _feld(6, _nummer(c)) + _feld(4, struct.pack(">H", rolle))
         + _feld(7, pub) + _feld(8, c.signature) + _feld(9, c.public_bytes(serialization.Encoding.DER)))
    return _feld(1, struct.pack(">H", len(x) + 5)) + x


def itl(t: dict) -> bytes:
    """Inhalt von ITLSEP<MAC>.tlv; darin steht als Name immer ITLFile.tlv, sonst verwirft das Telefon sie.
    Ohne Rolle TFTP: Die Telefondateien bleiben ohne Unterschrift gültig."""
    server, sast = (x509.load_pem_x509_certificate(t[k].encode()) for k in ("cert", "sast_cert"))
    key = serialization.load_pem_private_key(t["sast_key"].encode(), None)
    laenge = key.key_size // 8
    # Felder 3, 7 und 9 enthalten die Felder darin
    unterschreiber = _feld(3, _feld(4, _name(sast.subject)) + _feld(5, _nummer(sast)) + _feld(6, _name(sast.issuer)))
    verfahren = _feld(7, _feld(8, b"\x01") + _feld(9, _feld(10, b"\0") + _feld(11, bytes([(64, 128, 256, 512).index(laenge)]))))
    rest = _feld(14, b"ITLFile.tlv\0") + _feld(15, struct.pack(">I", t["zeit"])) + _feld(28, b"\x01\x00")
    vorn = _feld(1, b"\x01\x02")
    n = len(vorn) + 5 + len(unterschreiber) + len(verfahren) + len(rest) + 3 + laenge
    fuell = -n % 4
    kopf = vorn + _feld(2, struct.pack(">H", n + fuell)) + unterschreiber + verfahren
    rest += b"\x0d" * fuell + _eintrag(sast, _SAST) + _eintrag(server, _CCM)
    return kopf + _feld(12, key.sign(kopf + rest, padding.PKCS1v15(), hashes.SHA1())) + rest
