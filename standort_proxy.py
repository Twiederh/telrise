"""
standort_proxy.py - Proxy-Daten je Standort (Betrieb ohne CME, Standort-Proxy)

Ein Standort kann einen Kamailio-Proxy mit WireGuard-Tunnel zur Zentrale haben. Hier liegen die Daten dafür:
Tunneladresse, öffentlicher Schlüssel und Token des Proxys (nur der Hash), die Peer-Liste für den Dienst wg, die
Datei standorte für Kamailio und der Abruf, mit dem der Proxy alle 60 s Notruf-Zugang und Nummernformate holt.

Kopplung (T2): Die Karte „Standorte“ erzeugt einen Einmalcode (nur sha256 in der DB, 30 min gültig) und den Befehl
für install.sh --standort; das Skript vor Ort tauscht ihn über POST /client/v1/standort/koppeln gegen Tunneladresse und
Token. Beim ersten Proxy schaltet telrise STANDORTE=1 über den Dienste-Agenten ein (Auftrag umgebung).

„Zentrale verbindet“ (18.12.): Hat der Standort eine Adresse des Proxys (proxy_adresse, host[:port]), baut die Zentrale den
Tunnel auf. Schon beim Erzeugen des Codes reserviert sie die Tunneladresse und trägt einen vorläufigen Peer ein, dessen
Schlüssel beide Seiten aus dem Code ableiten (vorlaeufig_pub). Der Proxy koppelt dann durch den Tunnel
(http://<WG_NETZ>.1:TUNNEL_WEB_PORT) und tauscht dabei den vorläufigen gegen seinen eigenen Schlüssel. Der vorläufige Peer
steht nur, solange der Code gilt. Ohne Adresse bleibt alles wie in T2.

Nummernregeln gibt es nur in waehlplan.py (format_nummer, e164) und im Kontext format der extensions.conf; hier
wird nichts neu erfunden. 110 und 112 wählt der Wählplan so, wie sie ankommen (kein Format), nur der Absender wird
im Format der Notrufleitung geschrieben.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import ipaddress
import json
import math
import os
import re
import secrets
import threading
import time
from pathlib import Path

from flask import jsonify, request

import auth
import rand_paar
import waehlplan

ZENTRALE_ADRESSE = 1                       # Zentrale = <WG_NETZ>.1, Standorte ab .2
NOTRUFE = ("110", "112")
KOPPLUNG_GUELTIG = 1800                    # Sekunden, die ein Kopplungscode gilt
WG_PORT = 51820
TUNNEL_WEB_PORT = 8091                     # telrise für Proxys durch den Tunnel (nur koppeln und daten), an <WG_NETZ>.1
KEEPALIVE = 25                             # PersistentKeepalive der Peers, zu denen die Zentrale verbindet
ABGLEICH = 60                              # s: so spät verschwindet ein vorläufiger Peer nach Ablauf seines Codes
VORLAEUFIG_PRAEFIX = b"telrise-standort-vorlaeufig\0"
REPO = os.environ.get("TELRISE_REPO", "").strip() or "Twiederh/telrise"   # GitHub-Repository der Quellen
INSTALL_URL = "https://raw.githubusercontent.com/" + REPO + "/{tag}/installation/install.sh"
PORTAINER_URL = "https://raw.githubusercontent.com/" + REPO + "/{tag}/installation/docker-compose.rand.portainer.yml"
STANDORTE_EIN = ("Der Tunnel zu Standort-Proxys wird eingeschaltet: Kamailio und rtpengine starten neu, "
                 "laufende Gespräche brechen ab.")
CODE_UNGUELTIG = "Code falsch, abgelaufen oder schon benutzt."
TUNNEL_STARTET = "Tunnel der Zentrale startet noch, bitte gleich erneut versuchen."
TUNNEL_STARTET_KOPPLUNG = ("Tunnel der Zentrale startet noch. Sobald er läuft, „Proxy koppeln“ erneut wählen "
                           "(der Befehl braucht den Schlüssel der Zentrale).")
ADRESSE_UNGUELTIG = "Adresse des Proxys: IPv4-Adresse oder DNS-Name, optional mit :Port (1 bis 65535), zum Beispiel proxy.example.de:51820."
_uhr = time.time                           # Tests stellen die Uhr


def _netz() -> str:
    return os.environ.get("WG_NETZ", "").strip() or "10.99.0"


def _jetzt() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _schluessel_ok(wg_pub: object) -> bool:
    """WireGuard-Schlüssel: 32 Byte Base64 (44 Zeichen mit Füllzeichen)"""
    if not isinstance(wg_pub, str) or len(wg_pub) != 44 or not wg_pub.endswith("=") or wg_pub[-2] not in "AEIMQUYcgkosw048":
        return False
    try:
        return len(base64.b64decode(wg_pub, validate=True)) == 32
    except (binascii.Error, ValueError):
        return False


def vorlaeufig_priv(code: str) -> bytes:
    """Vorläufiger privater Schlüssel des Proxys aus dem Kopplungscode (32 Byte; WireGuard und X25519 klemmen selbst)"""
    return hashlib.sha256(VORLAEUFIG_PRAEFIX + code.encode()).digest()


def vorlaeufig_pub(code: str) -> str:
    """Öffentlicher Schlüssel dazu, Base64 wie wg pubkey (der Proxy rechnet dasselbe mit openssl)"""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
    roh = X25519PrivateKey.from_private_bytes(vorlaeufig_priv(code)).public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return base64.b64encode(roh).decode()


_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


DOK_RAND = "rand"                       # Dokument {"oeffentlich": IPv4 oder ""}: Adresse des Rand-Proxys hinter einem Router
_NICHT_OEFFENTLICH = [ipaddress.ip_network(n) for n in ("0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8",
                                                        "169.254.0.0/16", "172.16.0.0/12", "192.168.0.0/16", "224.0.0.0/3")]


def oeffentlich_pruefen(text: object) -> str:
    """Öffentliche IPv4 des Rand-Proxys (Portweiterleitung am Router); leer = der Rand hat selbst eine öffentliche Adresse"""
    text = str(text or "").strip()
    if not text:
        return ""
    try:
        ip = ipaddress.IPv4Address(text)
    except ValueError:
        raise ValueError("Öffentliche Adresse: eine IPv4-Adresse, zum Beispiel 203.0.113.5, oder leer.") from None
    if any(ip in n for n in _NICHT_OEFFENTLICH):
        raise ValueError(f"{ip} ist aus dem Internet nicht erreichbar. Die öffentliche Adresse des Internetanschlusses eintragen.")
    return str(ip)


def rand_oeffentlich(db, sid: int | None = None) -> str:
    """Öffentliche Adresse des Rands sid: je[<sid>], sonst (erster Rand) oeffentlich"""
    doc = (db.get(DOK_RAND, {}) if db is not None else {}) or {}
    try:
        je = doc.get("je") or {}
        return oeffentlich_pruefen(je[str(sid)] if str(sid) in je else doc.get("oeffentlich"))
    except (ValueError, AttributeError, TypeError):
        return ""


def rand_push(db) -> bool:
    """Schalter „Push-Schlüssel an den Proxy geben“ (Dokument rand, push; ab Werk an): aus = der Abruf nennt dem Rand
    weder APNs-/FCM- bzw. Zentralen-Schlüssel noch die Geräteschlüssel; im Notbetrieb weckt er dann keine Apps"""
    doc = (db.get(DOK_RAND, {}) if db is not None else {}) or {}
    return not (isinstance(doc, dict) and doc.get("push") is False)


def rand_oeffentlich_setzen(db, sid: int, adresse: str, primaer: bool) -> None:
    """Erster Rand wie bisher in oeffentlich, ein zweiter in je (auch leer, sonst gälte die Adresse des ersten)"""
    doc = dict((db.get(DOK_RAND, {}) or {}))
    je = {k: v for k, v in (doc.get("je") or {}).items() if k != str(sid)}
    if primaer:
        doc["oeffentlich"] = adresse
    else:
        je[str(sid)] = adresse
    doc.pop("je", None)
    db.put(DOK_RAND, {**doc, **({"je": je} if je else {})})


def adresse_pruefen(text: object) -> str | None:
    """Adresse des Proxys normalisieren: IPv4 oder DNS-Name (klein), optional :Port 1–65535; leer = None.
    Kein Schema, kein IPv6, keine Leerzeichen oder Zeilenumbrüche (der Wert landet in peers.conf)."""
    if text is None:
        return None
    if not isinstance(text, str):
        raise ValueError(ADRESSE_UNGUELTIG)
    text = text.strip(" ")
    if not text:
        return None
    if len(text) > 259 or not re.fullmatch(r"[A-Za-z0-9.-]+(?::[0-9]{1,5})?", text):
        raise ValueError(ADRESSE_UNGUELTIG)
    host, _, port = text.partition(":")
    host = host.lower()
    if port and not 1 <= int(port) <= 65535:
        raise ValueError(ADRESSE_UNGUELTIG)
    labels = host.split(".")
    if len(host) > 253 or not all(_LABEL.fullmatch(l) for l in labels):
        raise ValueError(ADRESSE_UNGUELTIG)
    if labels[-1].isdigit():                 # Ziffern am Ende: nur als vollständige IPv4-Adresse
        try:
            ipaddress.IPv4Address(host)
        except ValueError:
            raise ValueError(ADRESSE_UNGUELTIG) from None
    return f"{host}:{int(port)}" if port else host


def _endpoint(adresse: str) -> str:
    return adresse if ":" in adresse else f"{adresse}:{WG_PORT}"


class TunnelNichtBereit(RuntimeError):
    """Der Dienst wg der Zentrale hat seinen Schlüssel noch nicht geschrieben"""


def zentrale_pub() -> str:
    """Öffentlicher Schlüssel der Zentrale: schreibt der Dienst wg beim ersten Start (leer, solange es ihn nicht gibt)"""
    datei = Path(os.environ.get("WG_ZENTRALE_PUB", "").strip()
                 or Path(os.environ.get("PHONEAPP_DATA_DIR", "/data/push")) / "wg" / "zentrale.pub")
    try:
        return datei.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _einrichten(conn, standort_id: int, wg_pub: str, pub: str) -> dict:
    """Innerhalb einer offenen Transaktion: Adresse vergeben, neuen Token setzen"""
    wg_ip = _tunneladresse(conn, standort_id)
    token = secrets.token_hex(32)
    conn.execute("UPDATE standort SET proxy = 1, wg_ip = ?, wg_pub = ?, token_hash = ?, gekoppelt = ?, zuletzt = NULL WHERE id = ?",
                 (wg_ip, wg_pub, _hash(token), _jetzt(), standort_id))
    return {"wg_ip": wg_ip, "token": token, "zentrale_pub": pub,
            "zentrale_wg_ip": f"{_netz()}.{ZENTRALE_ADRESSE}", "sip_domain": os.environ.get("SIP_DOMAIN", "").strip()}


def _tunneladresse(conn, standort_id: int) -> str:
    """Tunneladresse des Standorts: die vorhandene (gekoppelt oder für einen Code mit Adresse reserviert) oder die
    erste freie; belegt sind auch die Reservierungen anderer Standorte"""
    zeile = conn.execute("SELECT id, proxy, wg_ip FROM standort WHERE id = ?", (standort_id,)).fetchone()
    if zeile is None:
        raise KeyError(f"Den Standort {standort_id} gibt es nicht.")
    # eine bloße Reservierung aus einem anderen WG_NETZ gilt nicht mehr (gekoppelte Proxys verhindern den Wechsel)
    if zeile["wg_ip"] and (zeile["proxy"] or zeile["wg_ip"].rsplit(".", 1)[0] == _netz()):
        return zeile["wg_ip"]
    belegt = {r["wg_ip"] for r in conn.execute("SELECT wg_ip FROM standort WHERE wg_ip IS NOT NULL AND id != ?", (standort_id,))}
    wg_ip = next((a for n in range(ZENTRALE_ADRESSE + 1, 255) if (a := f"{_netz()}.{n}") not in belegt), None)
    if wg_ip is None:
        raise ValueError("Keine Tunneladresse mehr frei.")
    return wg_ip


def _bereit(wg_pub: object) -> str:
    """Schlüssel prüfen (ValueError) und den Schlüssel der Zentrale liefern (TunnelNichtBereit)"""
    if not _schluessel_ok(wg_pub):
        raise ValueError("Ungültiger WireGuard-Schlüssel.")
    pub = zentrale_pub()
    if not pub:
        raise TunnelNichtBereit("Tunnel der Zentrale noch nicht bereit (Dienst wg läuft nicht oder startet noch).")
    return pub


def _transaktion(conn, arbeit):
    conn.execute("BEGIN IMMEDIATE")
    try:
        aus = arbeit()
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    return aus


def einrichten(conn, standort_id: int, wg_pub: str) -> dict:
    """Proxy für den Standort einrichten (oder neu koppeln: neuer Schlüssel und Token, gleiche Tunneladresse)"""
    pub = _bereit(wg_pub)
    return _transaktion(conn, lambda: _einrichten(conn, standort_id, wg_pub, pub))


# ---------------------------------------------------------------- Kopplung mit Einmalcode (T2)

class KopplungUngueltig(Exception):
    """Code unbekannt, abgelaufen oder schon benutzt"""


def kopplung_erzeugen(conn, standort_id: int, jetzt: float) -> tuple[str, float]:
    """Neuen Code für den Standort (ersetzt einen offenen); nur sein sha256 bleibt in der Datenbank. Mit Adresse des
    Proxys außerdem: Tunneladresse reservieren und den öffentlichen vorläufigen Schlüssel merken (vorläufiger Peer)."""
    bis = jetzt + KOPPLUNG_GUELTIG
    code = secrets.token_urlsafe(16)
    while code.startswith("-"):              # kein Code mit „-“ vorn: install.sh hielte ihn sonst für eine Option
        code = secrets.token_urlsafe(16)

    def arbeit():
        zeile = conn.execute("SELECT proxy_adresse FROM standort WHERE id = ?", (standort_id,)).fetchone()
        if zeile is None:
            raise KeyError(f"Den Standort {standort_id} gibt es nicht.")
        if zeile["proxy_adresse"]:
            conn.execute("UPDATE standort SET kopplung_hash = ?, kopplung_bis = ?, kopplung_pub = ?, wg_ip = ? WHERE id = ?",
                         (_hash(code), bis, vorlaeufig_pub(code), _tunneladresse(conn, standort_id), standort_id))
        else:
            conn.execute("UPDATE standort SET kopplung_hash = ?, kopplung_bis = ?, kopplung_pub = NULL WHERE id = ?",
                         (_hash(code), bis, standort_id))
    _transaktion(conn, arbeit)
    return code, bis


def kopplung_verwerfen(conn, standort_id: int) -> None:
    """Code ungültig, vorläufiger Peer weg (eine reservierte Tunneladresse bleibt dem Standort, bis er entkoppelt wird)"""
    conn.execute("UPDATE standort SET kopplung_hash = NULL, kopplung_bis = NULL, kopplung_pub = NULL WHERE id = ?", (standort_id,))


def _zu_code(conn, code: object, jetzt: float) -> int:
    """Standort-ID zum gültigen Code; verglichen werden die Hashes in gleichbleibender Zeit, über alle Standorte"""
    if not isinstance(code, str) or not code:
        raise KopplungUngueltig(CODE_UNGUELTIG)
    gesucht, gefunden = _hash(code), None
    for r in conn.execute("SELECT id, kopplung_hash, kopplung_bis FROM standort WHERE kopplung_hash IS NOT NULL"):
        if hmac.compare_digest(r["kopplung_hash"], gesucht) and r["kopplung_bis"] is not None and jetzt < r["kopplung_bis"]:
            gefunden = r["id"]
    if gefunden is None:
        raise KopplungUngueltig(CODE_UNGUELTIG)
    return gefunden


def koppeln(conn, code: str, wg_pub: str, jetzt: float) -> dict:
    """Code gegen Tunneladresse und Token tauschen. Fehler (Schlüssel, Tunnel nicht bereit) lassen den Code gültig;
    verbraucht wird er nur zusammen mit der Einrichtung in einer Transaktion (genau eine Kopplung je Code)."""
    _zu_code(conn, code, jetzt)
    pub = _bereit(wg_pub)

    def arbeit():
        sid = _zu_code(conn, code, jetzt)        # erneut in der Transaktion: ein zweiter Aufruf kann schneller gewesen sein
        adresse = conn.execute("SELECT proxy_adresse FROM standort WHERE id = ?", (sid,)).fetchone()["proxy_adresse"]
        kopplung_verwerfen(conn, sid)
        return {**_einrichten(conn, sid, wg_pub, pub), "standort": sid}, adresse
    aus, adresse = _transaktion(conn, arbeit)
    if adresse:                                  # Zentrale verbindet: alles weitere durch den Tunnel
        return {**aus, "endpunkt": "", "zentrale_url": tunnel_url(), "image_tag": os.environ.get("IMAGE_TAG", "").strip()}
    gw = os.environ.get("SIP_GW_NAME", "").strip()
    return {**aus, "endpunkt": f"{gw}:{WG_PORT}" if gw else "", "zentrale_url": zentrale_url(),
            "image_tag": os.environ.get("IMAGE_TAG", "").strip()}


def tunnel_url() -> str:
    """telrise der Zentrale durch den Tunnel (HTTP, der Tunnel verschlüsselt)"""
    return f"http://{_netz()}.{ZENTRALE_ADRESSE}:{TUNNEL_WEB_PORT}"


def zentrale_url() -> str:
    """Öffentliche Adresse der Zentrale für die Proxys (leer ohne SIP_GW_NAME)"""
    gw = os.environ.get("SIP_GW_NAME", "").strip()
    return f"https://{gw}" if gw else ""


def befehl(code: str, zentrale_url: str, image_tag: str, zentrale_verbindet: str = "", rand: bool = False) -> str:
    """Befehl für den Rechner am Standort. zentrale_verbindet = "<Schlüssel der Zentrale>@<Tunneladresse des Proxys>"
    (Standort mit Adresse des Proxys), sonst verbindet sich der Proxy mit zentrale_url wie in T2. rand: Rand-Proxy
    (--rand statt --standort; immer mit Adresse, die Zentrale verbindet)."""
    ziel = f"--zentrale-verbindet {zentrale_verbindet}" if zentrale_verbindet else f"--zentrale {zentrale_url}"
    return (f"curl -fsSL {INSTALL_URL.format(tag=image_tag or 'main')} | "
            f"sudo bash -s -- {'--rand' if rand else '--standort'} {code} {ziel}")


def portainer(code: str, image_tag: str, zentrale_verbindet: str) -> dict:
    """Rand-Proxy als Portainer-Stack hinter einem vorhandenen Traefik: Adresse der Stack-Datei und die Variablen
    (installation/docker-compose.rand.portainer.yml, gekoppelt wird dort mit kamailio/rand_koppeln.py)"""
    werte = {"IMAGE_TAG": image_tag, "RAND_HOST": os.environ.get("SIP_GW_NAME", "").strip(),
             "KOPPEL_CODE": code, "ZENTRALE": zentrale_verbindet}
    return {"stack": PORTAINER_URL.format(tag=image_tag or "main"),
            "variablen": "".join(f"{k}={v}\n" for k, v in werte.items())}


def voraussetzung(mit_adresse: bool = False) -> str:
    """Warum die Kopplung über die Oberfläche nicht geht (leer = geht). Mit Adresse des Proxys verbindet die Zentrale,
    ihr öffentlicher Name wird dann nicht gebraucht."""
    if not os.environ.get("AGENT_URL", "").strip():
        return "Kopplung braucht die Installation mit Dienste-Agent."
    if not mit_adresse and not os.environ.get("SIP_GW_NAME", "").strip():
        return "Erst ein Zertifikat ausstellen: Proxys erreichen die Zentrale über ihren öffentlichen Namen."
    return ""


class Sperre:
    """Fehlversuche je Adresse (nur im Speicher): mehr als grenze in fenster Sekunden sperren die Adresse für dauer"""

    def __init__(self, grenze: int = 10, fenster: float = 60, dauer: float = 300):
        self.grenze, self.fenster, self.dauer = grenze, fenster, dauer
        self._fehl: dict[str, list[float]] = {}
        self._bis: dict[str, float] = {}
        self._lock = threading.Lock()

    def gesperrt(self, ip: str, jetzt: float) -> bool:
        with self._lock:
            return self._bis.get(ip, 0) > jetzt

    def rest(self, ip: str, jetzt: float) -> int:
        """Sekunden bis zum Ende der Sperre (für Retry-After)"""
        with self._lock:
            return max(1, math.ceil(self._bis.get(ip, 0) - jetzt))

    def fehlschlag(self, ip: str, jetzt: float) -> None:
        with self._lock:
            # Aufräumen: abgelaufene Sperren und alte Fehlversuche anderer Adressen
            for a in [a for a, b in self._bis.items() if b <= jetzt]:
                del self._bis[a]
            for a in [a for a, l in self._fehl.items() if a != ip and (not l or l[-1] <= jetzt - self.fenster)]:
                del self._fehl[a]
            liste = [z for z in self._fehl.get(ip, []) if z > jetzt - self.fenster] + [jetzt]
            if len(liste) > self.grenze:
                self._bis[ip] = jetzt + self.dauer
                liste = []
            self._fehl[ip] = liste


def _agent():
    """Client des Dienste-Agenten (Tests ersetzen ihn)"""
    import dienste
    return dienste.Client(os.environ.get("AGENT_URL", "").strip(), os.environ.get("AGENT_TOKEN", ""))


def entkoppeln(conn, standort_id: int) -> None:
    """Proxy weg: Token, Schlüssel und Adresse leer, ein offener Kopplungscode verfällt"""
    conn.execute("UPDATE standort SET proxy = 0, wg_ip = NULL, wg_pub = NULL, token_hash = NULL, gekoppelt = NULL, zuletzt = NULL, "
                 "kopplung_hash = NULL, kopplung_bis = NULL, kopplung_pub = NULL WHERE id = ?", (standort_id,))


def zu_token(conn, token: str) -> int | None:
    """Standort-ID zum Token. Verglichen werden die Hashes in gleichbleibender Zeit, über alle Proxys."""
    if not isinstance(token, str) or not token:
        return None
    gesucht, gefunden = _hash(token), None
    for r in conn.execute("SELECT id, token_hash FROM standort WHERE proxy = 1 AND token_hash IS NOT NULL"):
        if hmac.compare_digest(r["token_hash"], gesucht):
            gefunden = r["id"]
    return gefunden


NUR_TUNNEL = "Abruf nur durch den Tunnel."


def nur_tunnel(conn, standort_id: int) -> bool:
    """Rand-Proxy und „Zentrale verbindet“ (Adresse des Proxys gesetzt): Der Proxy ruft durch den Tunnel ab, sein Token
    gilt deshalb nirgends sonst. Standorte ohne Adresse (T2) rufen über https://<SIP_GW_NAME> ab."""
    z = conn.execute("SELECT art, proxy_adresse FROM standort WHERE id = ?", (standort_id,)).fetchone()
    return z is None or z["art"] == "rand" or bool(z["proxy_adresse"])


def aus_tunnel(conn, standort_id: int, environ) -> bool:
    """Kam die Anfrage am Tunnelport an (Merkmal der Hülle TunnelWeg), und zwar von der Tunneladresse genau dieses
    Standorts? wg leitet nur per DNAT weiter, die Quelle bleibt also die Adresse des Proxys im Tunnel; der Tunnelport
    ist aber auch am Host (127.0.0.1) und mit älterem Docker aus dem LAN erreichbar, dort gilt das Token nicht."""
    if environ.get(TUNNEL_MERKMAL) is not True:
        return False
    z = conn.execute("SELECT wg_ip FROM standort WHERE id = ?", (standort_id,)).fetchone()
    return bool(z and z["wg_ip"]) and environ.get("REMOTE_ADDR") == z["wg_ip"]


def abruf_erlaubt(conn, standort_id: int, environ) -> bool:
    """Darf dieser Standort auf diesem Weg mit seinem Token abrufen?"""
    return not nur_tunnel(conn, standort_id) or aus_tunnel(conn, standort_id, environ)


def daten(standort_id: int, d, db=None, datadir=None, ersatz_aktiv=frozenset(), tunnel: bool = False) -> dict:
    """Antwort des Abrufs. d = Anlagendaten mit Klartext-Kennwörtern (AsteriskAnlage.daten(klartext=True)).
    tunnel: Die Anfrage kam durch den Tunnel von diesem Standort (aus_tunnel); nur dann gibt es den Abschnitt rand.
    Beim Rand-Proxy (art rand) dazu der Abschnitt rand (rand_block; braucht db und datadir). ersatz_aktiv: Leitungen,
    die die Zentrale gerade selbst hält (ErsatzZentrale.gemeldet); der Rand meldet sie dann nicht an."""
    ort = next((s for s in d.standorte if s["id"] == standort_id), None)
    if ort is None:
        raise KeyError(standort_id)
    ziele = [*NOTRUFE, *([t] if (t := os.environ.get("NOTRUF_TEST", "").strip()) and t not in NOTRUFE else [])]
    leitung = next((l for l in d.leitungen if l["id"] == ort["notruf_leitung"]), None)
    fern = [] if ort.get("art") == "rand" else leitungen_fern(standort_id, d)
    if leitung is None or (leitung["standort"] != standort_id and leitung not in fern):
        # keine Notrufleitung vor Ort: über eine Leitung, die der Proxy selbst anmelden darf, besser als gar nicht
        leitung = next((l for l in fern if any(r["leitung"] == l["id"] for r in d.rufnummern)), leitung)
    notruf, absender = None, {}
    # Nur eine Leitung vor Ort, die der Proxy über TCP/UDP ins LAN erreicht (kein TLS), und nur mit lesbarem Kennwort
    vor_ort = rand_paar.verteilung(d.standorte)["primaer"] if ort.get("art") == "rand" else standort_id
    if leitung and (leitung["standort"] == vor_ort or leitung in fern) and leitung["transport"] != "tls":
        notruf = {"host": leitung["host"], "port": leitung["port"], "transport": leitung["transport"],
                  "benutzer": leitung["benutzer"], "kennwort": leitung.get("kennwort") or "",
                  "ziele": {z: z for z in ziele}}                      # wie im Kontext notruf: EXTEN unverändert
        if leitung in fern:
            notruf |= {"fern": True, "ziel": leitung.get("proxy") or ""}
        nummern = {r["e164"]: r["leitung"] for r in d.rufnummern}
        erste = next((r["e164"] for r in d.rufnummern if r["leitung"] == leitung["id"]), "")
        # Absender für Geräte eines Anschlusses eines anderen Standorts, die hier stehen (wie der Kontext notruf
        # ohne eigene Nummer auf der Notrufleitung: L_NR der Leitung)
        notruf["standard"] = waehlplan.format_nummer(leitung["format"], erste) if erste else ""
        for a in d.anschluesse:
            if a["standort"] != standort_id:
                continue
            # wie der Kontext notruf: die eigene Nummer, wenn die Notrufleitung die des Anschlusses ist, sonst L_NR der Leitung
            nr = a["abgehend"] if a["abgehend"] and nummern.get(a["abgehend"]) == leitung["id"] else erste
            absender[a["nummer"]] = waehlplan.format_nummer(leitung["format"], nr) if nr else ""
    aus = {"notruf": notruf, "absender": absender, "sip_domain": os.environ.get("SIP_DOMAIN", "").strip(),
           "image_tag": os.environ.get("IMAGE_TAG", "").strip()}
    if ort.get("art") == "rand":
        # TLS-Schlüssel, HA1 der Apps, Push-Schlüssel, Zugänge der Leitungen: nie außerhalb des Tunnels (die Route lehnt
        # vorher ab; ohne tunnel bleibt nur, was standort_status braucht)
        if tunnel is True:
            aus["rand"] = rand_block(ort, d, db, datadir, ersatz_aktiv)
    else:
        aus["notbetrieb"] = standort_notbetrieb(ort, d, _token_hash(db, standort_id))
    return aus


def leitungen_fern(standort_id: int, d) -> list[dict]:
    """Leitungen mit Mehrfachanmeldung, die der Proxy dieses Standorts ohne Zentrale selbst beim Anbieter anmeldet"""
    return [l for l in d.leitungen if standort_id in (l.get("orte") or []) and l.get("mehrfach") and l["anmelden"]
            and l["benutzer"] and l["transport"] in ("udp", "tcp") and l["standort"] != standort_id]


def _token_hash(db, standort_id: int) -> str | None:
    if db is None:
        return None
    zeile = db.anlage().execute("SELECT token_hash FROM standort WHERE id = ?", (standort_id,)).fetchone()
    return zeile[0] if zeile else None


def standort_notbetrieb(ort: dict, d, token_hash: str | None = None) -> dict:
    """Was der Standort-Proxy ohne Zentrale für Anrufe hinaus und herein über die Leitungen vor Ort und über Leitungen mit
    Mehrfachanmeldung (fern: der Proxy meldet sie dann selbst beim Anbieter an) braucht (UDP/TCP mit Anmeldung). Alle Anschlüsse, nicht nur die des Standorts: Auch das Gerät eines anderen kann dort stehen."""
    vor_ort = [l for l in d.leitungen if l["standort"] == ort["id"] and l["transport"] != "tls" and l["anmelden"]
               and l["benutzer"]]
    # Ersatzleitung für Anschlüsse, deren eigene Rufnummer an einer Leitung anderswo hängt: die Notrufleitung, sonst die erste
    vor_ort.sort(key=lambda l: (l["id"] != ort.get("notruf_leitung"), l["id"]))
    fern = leitungen_fern(ort["id"], d)
    vor_ort += fern
    nummern = {l["id"]: [r["e164"] for r in d.rufnummern if r["leitung"] == l["id"]] for l in vor_ort}
    ln_von = {r["e164"]: r["leitung"] for r in d.rufnummern}
    ersatz = next((l for l in vor_ort if nummern[l["id"]]), None)
    leitungen = [{"id": l["id"], "host": l["host"], "port": l["port"], "transport": l["transport"], "benutzer": l["benutzer"],
                  "kennwort": l.get("kennwort") or "", "format": l["format"], "absender": l["absender"],
                  "gerufen": l["gerufen"], "nummern": nummern[l["id"]],
                  **({"fern": True, "ziel": l.get("proxy") or "", "kuerzel": rand_kuerzel(token_hash, l["id"])} if l in fern else {})}
                 for l in vor_ort]
    anschluesse = []
    for a in d.anschluesse:
        l, nr = None, a["abgehend"]              # ohne Nummer nach draußen nur Notruf, wie im Kontext raus
        if nr:
            l = next((x for x in vor_ort if x["id"] == ln_von.get(nr)), None)
            if l is None and ersatz:             # nie eine Nummer, die der Leitung nicht gehört
                l, nr = ersatz, nummern[ersatz["id"]][0]
        anschluesse.append({"nummer": a["nummer"], "leitung": l["id"] if l else None, "absender": nr if l else "",
                            "ausland": int(l["ausland"]) if l else 0, "recht": str(d.wahlrechte.get(a["nummer"]) or ""),
                            "vorwahl": next((str(o.get("vorwahl") or "") for o in d.standorte if o["id"] == a["standort"]), "")})
    da, gruppen = {a["nummer"] for a in d.anschluesse}, {g["nummer"]: list(g["mitglieder"]) for g in d.gruppen}

    def ziele(r) -> list[str]:
        ki, person = waehlplan.ki_ziel(r["ziel"])
        if r["ziel"] in da:
            return [r["ziel"]]
        if r.get("notbetrieb_an") in da:
            return [r["notbetrieb_an"]]
        return gruppen.get(r["ziel"]) or ([person] if ki and person in da else [])

    intern = da | set(gruppen) | {f["nummer"] for f in d.faxe} | {str(x["number"]) for x in [
        *d.menues, *d.konferenzen, *d.jitsi, *d.video, *d.warteschlangen]}
    return {"leitungen": leitungen, "anschluesse": anschluesse, "intern": sorted(intern), "amt": d.amt is True,
            "gruppen": [{"nummer": n, "ziele": m} for n, m in gruppen.items()],
            "rufnummern": [{"nummer": r["e164"], "ziele": z} for r in d.rufnummern if (z := ziele(r))]}


RAND_MELDUNG: dict[int, dict] = {}     # Standort -> {"zeit", "leitungen": {id: bool}, "notbetrieb": bool | None}
RAND_MELDUNG_LOCK = threading.Lock()
RE_MELDUNG = re.compile(r"([0-9]{1,9}):([01])")


def meldung_merken(sid: int, leitungen: str | None, notbetrieb: str | None, jetzt: float) -> None:
    """Was der Rand beim Abruf meldet (?leitungen=<id>:<0|1>,…&notbetrieb=<0|1>), nur im Speicher. Unbekannte oder
    kaputte Teile fallen still heraus (andere Fassung des Rands); ohne beide Angaben bleibt nichts stehen."""
    ln = {}
    for teil in (leitungen or "")[:4000].split(",")[:200]:
        if m := RE_MELDUNG.fullmatch(teil.strip()):
            ln[int(m.group(1))] = m.group(2) == "1"
    nb = {"0": False, "1": True}.get((notbetrieb or "").strip())
    with RAND_MELDUNG_LOCK:
        if leitungen is None and notbetrieb is None:
            RAND_MELDUNG.pop(sid, None)
        else:
            RAND_MELDUNG[sid] = {"zeit": jetzt, "leitungen": ln, "notbetrieb": nb}


def meldung(sid: int) -> dict | None:
    with RAND_MELDUNG_LOCK:
        m = RAND_MELDUNG.get(sid)
        return None if m is None else {**m, "leitungen": dict(m["leitungen"])}


RAND_UPDATE: dict[int, dict] = {}      # Standort -> {"zeit", "version", "stand"}: automatisches Update des Rands
UPDATE_STAENDE = ("aktuell", "aus", "laeuft", "wartet_ruhe", "wartet_gespraech", "wartet_zentrale", "unbekannt",
                  "zu_alt", "image", "netz", "docker", "zurueck")      # rand_update.py


def update_merken(sid: int, version: str | None, stand: str | None, jetzt: float) -> None:
    """?version=<sha>&update=<stand> aus dem Abruf des Rands, nur im Speicher; ohne die Angabe (Dienst update fehlt oder
    läuft nicht) bleibt nichts stehen"""
    with RAND_MELDUNG_LOCK:
        if stand is None:
            RAND_UPDATE.pop(sid, None)
        else:
            RAND_UPDATE[sid] = {"zeit": jetzt, "stand": stand if stand in UPDATE_STAENDE else "unbekannt",
                                "version": version if version and re.fullmatch(r"[0-9a-f]{40}", version) else None}


def update_meldung(sid: int) -> dict | None:
    with RAND_MELDUNG_LOCK:
        m = RAND_UPDATE.get(sid)
        return dict(m) if m else None


def rand_update(db) -> dict:
    """Schalter für das automatische Update des Rands (Tab „Proxy“); jetzt = Zeitpunkt des letzten Knopfdrucks"""
    doc = (db.get("rand-update", {}) if db is not None else {}) or {}
    return {"auto": doc.get("auto") is not False, "jetzt": doc["jetzt"] if isinstance(doc.get("jetzt"), int) else 0}


def rand_id(conn) -> int | None:
    """Der erste Rand-Proxy der Installation (an ihm hängen die Leitungen) oder None"""
    zeile = conn.execute("SELECT id FROM standort WHERE art = 'rand' ORDER BY id LIMIT 1").fetchone()
    return zeile[0] if zeile else None


def rand_ids(conn) -> list[int]:
    """Alle Rand-Proxys (höchstens zwei: der erste und die Reserve)"""
    return [z[0] for z in conn.execute("SELECT id FROM standort WHERE art = 'rand' ORDER BY id")]


def rand_verteilung(conn) -> dict:
    """rand_paar.verteilung aus der Datenbank"""
    return rand_paar.verteilung([{"id": z[0], "art": "rand", "proxy": z[1] and z[2]} for z in conn.execute(
        "SELECT id, proxy, wg_ip FROM standort WHERE art = 'rand' ORDER BY id")])


def rand_kuerzel(token_hash: str | None, leitung_id: int) -> str:
    """line-Kürzel einer Leitung am Rand: abgeleitet aus dem Token des Rands (nur sein sha256 liegt in der DB), je Leitung
    verschieden, gleichbleibend bis zum nächsten Koppeln. Nichts Neues zu speichern, und ein Kürzel verrät kein Token."""
    return hashlib.sha256(f"telrise-rand-kuerzel\0{token_hash or ''}\0{leitung_id}".encode()).hexdigest()[:16]


def _lesen(pfad: Path) -> str | None:
    try:
        return pfad.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def zeuge_adresse(db) -> str:
    """Adresse des Proxys, der dritte Stelle der Redundanz ist: der erste gekoppelte (ohne Port, der gilt für WireGuard)"""
    r = db.anlage().execute("SELECT proxy_adresse FROM standort WHERE art = 'rand' AND proxy = 1 AND proxy_adresse IS NOT NULL "
                            "AND proxy_adresse != '' ORDER BY id LIMIT 1").fetchone()
    return r[0].partition(":")[0] if r else ""


def rand_block(ort: dict, d, db, datadir, ersatz_aktiv=frozenset()) -> dict:
    """Was der Rand-Proxy braucht (Abschnitt rand des Abrufs). Von Geräten nie ein Kennwort, nur HA1 (wie flexisip-passwd,
    Realm SIP_DOMAIN); Zugänge der Leitungen am Rand im Klartext (der Rand meldet sie an). Nur Apps (keine Tischtelefone:
    die stehen im LAN der Zentrale oder eines Standorts, nie draußen)."""
    import phoneapp
    rid = ort["id"]
    realm = os.environ.get("SIP_DOMAIN", "").strip() or "telrise"
    mobil = (db.get("telrise-phoneapp-mobile", {}) if db is not None else {}) or {}
    apps = {n: m for n, m in mobil.items() if isinstance(m, dict) and m.get("art", "app") != "telefon"}
    ha1, nach_nummer = [], {}
    for name, m in sorted(apps.items()):
        nr, pw = str(m.get("number", "")), str(m.get("password", ""))
        if not nr or not (h := phoneapp.ha1(name, pw, realm)):
            continue
        ha1.append({"geraet": name, "nummer": nr, "ha1": h})
        nach_nummer.setdefault(nr, []).append(name)
    th = None
    if db is not None:
        zeile = db.anlage().execute("SELECT token_hash FROM standort WHERE id = ?", (rid,)).fetchone()
        th = zeile[0] if zeile else None
    # Zwei Rands: Beide kennen alle Leitungen (die des ersten); anmelden darf sie nur der Halter (rand_paar)
    v = rand_paar.verteilung(d.standorte)
    erster = v["primaer"] if v["primaer"] is not None else rid
    am_rand = [l for l in d.leitungen if l["standort"] == erster]
    # Mehrfachanmeldung: beide melden sie dauernd an, die Zentrale nimmt die erste Kopie eines Anrufs (route MEHRFACH)
    paar = lambda l: {"paar": True} if v["paar"] and not l.get("mehrfach") else {}
    ruht = v["paar"] and rid not in v["halter"]
    notruf_leitung = next((s.get("notruf_leitung") for s in d.standorte if s["id"] == erster), None) if rid != erster else ort.get("notruf_leitung")
    ids = {l["id"] for l in am_rand}
    leitungen = [{"id": l["id"], "kuerzel": rand_kuerzel(th, l["id"]), "server": l["host"], "port": l["port"],
                  "transport": l["transport"], "benutzer": l["benutzer"], "kennwort": l.get("kennwort") or "",
                  "format": l["format"], "gerufen": l["gerufen"], "mehrfach": l.get("mehrfach", 0),
                  "ersatz": l.get("ersatz", 0), "ersatz_aktiv": (ruht and not l.get("mehrfach")) or l["id"] in ersatz_aktiv, **paar(l),
                  "nummern": [r["e164"] for r in d.rufnummern if r["leitung"] == l["id"]]} for l in am_rand]
    ln_von = {r["e164"]: r["leitung"] for r in d.rufnummern}
    anschluesse = []
    for a in d.anschluesse:
        # Freigabe Ausland: die der Leitung, über die der Rand im Notbetrieb wählt (abgehend am Rand, sonst die erste)
        lid = ln_von.get(a["abgehend"]) if a["abgehend"] else None
        leitung = next((l for l in am_rand if l["id"] == lid), am_rand[0] if am_rand else None)
        # vorwahl: Ortsnetz des Standorts des Anschlusses (Notbetrieb am Rand wählt Ortsnummern wie [e164])
        vorwahl = next((str(o.get("vorwahl") or "") for o in d.standorte if o["id"] == a["standort"]), "")
        anschluesse.append({"nummer": a["nummer"], "abgehend": a["abgehend"],
                            "ausland": int(leitung["ausland"]) if leitung else 0, "apps": nach_nummer.get(a["nummer"], []),
                            "vorwahl": vorwahl})
    nummern = {a["nummer"] for a in d.anschluesse}
    rufnummern = [{"nummer": r["e164"], "anschluss": r["ziel"] if r["ziel"] in nummern else None,
                   "notbetrieb_an": r.get("notbetrieb_an")} for r in d.rufnummern if r["leitung"] in ids]
    push = None
    datadir = Path(datadir) if datadir is not None else None
    import einrichtung
    mit_push = rand_push(db)
    if not mit_push:
        pass
    elif datadir is not None and einrichtung.apns_da(datadir):
        try:
            meta = json.loads((datadir / "apns" / "apns.json").read_text())
        except (OSError, ValueError):
            meta = {}
        push = {"apns_key": _lesen(datadir / "apns" / "AuthKey.p8") or "", "key_id": str(meta.get("key_id", "")),
                "team_id": str(meta.get("team_id", "")), "env": str(meta.get("env", ""))}
    elif db is not None:
        import push_zentrale
        if (sl := push_zentrale.schluessel(db)) and push_zentrale.url():
            push = {"zentrale_url": push_zentrale.url(), "schluessel": sl}
    schluessel = {str(m["instanz"]): str(m["push_key"]) for m in apps.values()
                  if mit_push and m.get("instanz") and m.get("push_key")}
    tls = None
    if datadir is not None:
        cert, key = _lesen(datadir / "tls" / "cert.pem"), _lesen(datadir / "tls" / "key.pem")
        tls = {"cert": cert, "key": key} if cert and key else None
    domains = db.get("domains", {}) if db is not None else {}
    # Eigene Domains für Adressanrufe von draußen (name@<Domain>): SIP_PUBLIC_DOMAIN und die weiteren SIP-Domains
    # (Tab Softphone), wie phoneapp.sip_domains
    oeff = os.environ.get("SIP_PUBLIC_DOMAIN", "").strip().lower()
    weitere = ((db.get("telrise-phoneapp", {}) or {}).get("sip_domains", []) if db is not None else []) or []
    eigene = ([oeff] + [str(x).lower() for x in weitere if isinstance(x, str) and x.lower() != oeff]) if oeff else []
    return {"ha1": ha1, "leitungen": leitungen, "anschluesse": anschluesse, "rufnummern": rufnummern, "push": push,
            "geraete_schluessel": schluessel, "domains": domains if isinstance(domains, dict) and domains else {"modus": "alle", "liste": []},
            "sip_gw_name": os.environ.get("SIP_GW_NAME", "").strip(), "sip_domain": os.environ.get("SIP_DOMAIN", "").strip(),
            "eigene_domains": eigene, "tls": tls, "oeffentlich": rand_oeffentlich(db, rid),
            "update": rand_update(db),
            # Notbetrieb am Rand: Notrufleitung des Rands (nur wenn am Rand), Abmelden der Leitungen „Ersatz Zentrale“
            # nach so vielen Sekunden ohne Zentrale (RAND_ERSATZ_NACH, Standard 300)
            "notbetrieb": {"notruf_leitung": notruf_leitung if notruf_leitung in ids else None,
                           "ersatz_nach": _ersatz_nach(),
                           # Notrufziele wie im Abschnitt notruf (110, 112; NOTRUF_TEST nur in der Testanlage)
                           "notrufe": [*NOTRUFE, *([t] if (t := os.environ.get("NOTRUF_TEST", "").strip())
                                                   and t not in NOTRUFE else [])]}}


def _ersatz_nach() -> int:
    try:
        return max(5, min(int(os.environ.get("RAND_ERSATZ_NACH", "") or 300), 86400))
    except ValueError:
        return 300


def peers_conf(conn, wg_netz: str, jetzt: float | None = None) -> str:
    """[Peer]-Abschnitte für WireGuard: nur die Tunneladresse des Standorts, kein anderes Netz. Mit Adresse des Proxys
    dazu Endpoint und Keepalive (die Zentrale verbindet). Ein offener, gültiger Code mit Adresse ergibt einen vorläufigen
    Peer; er ersetzt solange den Peer eines schon gekoppelten Proxys derselben Adresse (ein Peer je Tunneladresse)."""
    jetzt = _uhr() if jetzt is None else jetzt
    out = []
    for r in conn.execute("SELECT id, proxy, wg_ip, wg_pub, proxy_adresse, kopplung_bis, kopplung_pub FROM standort "
                          "WHERE wg_ip IS NOT NULL ORDER BY id"):
        if not re.fullmatch(re.escape(wg_netz) + r"\.[0-9]{1,3}", r["wg_ip"]):
            continue
        adresse = None
        if r["proxy_adresse"]:
            try:
                adresse = adresse_pruefen(r["proxy_adresse"])    # nie ungeprüft in die Datei
            except ValueError:
                adresse = None
        vorlaeufig = adresse and r["kopplung_pub"] and r["kopplung_bis"] is not None and jetzt < r["kopplung_bis"]
        if vorlaeufig:
            name, pub = f"Standort {r['id']} (vorläufig)", r["kopplung_pub"]
        elif r["proxy"] and r["wg_pub"]:
            name, pub = f"Standort {r['id']}", r["wg_pub"]
        else:
            continue
        if not _schluessel_ok(pub):
            continue
        peer = f"[Peer]\n# {name}\nPublicKey = {pub}\nAllowedIPs = {r['wg_ip']}/32\n"
        if adresse:
            peer += f"Endpoint = {_endpoint(adresse)}\nPersistentKeepalive = {KEEPALIVE}\n"
        out.append(peer)
    return "\n".join(out)


def kamailio_standorte(conn) -> str:
    """Datei standorte neben sip-aliases: Zeilen "<id> <wg_ip>" je Standort mit Proxy, dann "L<leitung> <id>" je
    Leitung an einem dieser Standorte (Kamailio nimmt eine Leitung aus dem Tunnel nur von ihrem Standort an)"""
    mit_proxy = "SELECT id, wg_ip FROM standort WHERE proxy = 1 AND wg_ip IS NOT NULL ORDER BY id"
    v = rand_verteilung(conn)
    ip = {r["id"]: r["wg_ip"] for r in conn.execute(mit_proxy)}
    if v["ids"] and (v["paar"] or v["aktiv"] != v["primaer"]):
        # Reserve-Proxy: "R <erster> <Adresse des aktiven> [<Adresse des anderen> <1 = antwortet>]". Die Leitungen
        # stehen am ersten, auch wenn nur der zweite gekoppelt ist.
        andere = "".join(f" {ip[i]} {int(i not in v['krank'])}" for i in v["ids"] if i != v["aktiv"])
        return ("".join(f"{i} {a}\n" for i, a in ip.items())
                + "".join(f"L{r['id']} {r['standort']}\n" for r in conn.execute("SELECT id, standort FROM leitung ORDER BY id")
                          if r["standort"] in ip or r["standort"] == v["primaer"])
                + f"R {v['primaer']} {ip[v['aktiv']]}{andere}\n")
    return ("".join(f"{r['id']} {r['wg_ip']}\n" for r in conn.execute(mit_proxy))
            + "".join(f"L{r['id']} {r['standort']}\n" for r in conn.execute(
                "SELECT l.id, l.standort FROM leitung l JOIN standort s ON s.id = l.standort "
                "WHERE s.proxy = 1 AND s.wg_ip IS NOT NULL ORDER BY l.id"))
            # Rand-Proxy (gekoppelt): htable standort, Schlüssel rand = seine Tunneladresse (über die Zeile "<id> <wg_ip>")
            + "".join(f"R {r['id']}\n" for r in conn.execute(
                "SELECT id FROM standort WHERE art = 'rand' AND proxy = 1 AND wg_ip IS NOT NULL ORDER BY id")))


def _schreiben(pfad: Path, text: str, rechte: int) -> bool:
    """Atomar; False, wenn der Inhalt schon so dasteht"""
    try:
        if pfad.read_text(encoding="utf-8") == text and pfad.stat().st_mode & 0o777 == rechte:
            return False
    except OSError:
        pass
    pfad.parent.mkdir(parents=True, exist_ok=True)
    tmp = pfad.with_name(f".{pfad.name}.{os.getpid()}.tmp")
    tmp.unlink(missing_ok=True)
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, rechte), "w", encoding="utf-8") as f:
        f.write(text)
    tmp.replace(pfad)
    return True


def ruht(an) -> bool:
    """Zwei Server: Die Tunnel zu den Proxys baut nur der aktive auf"""
    red = getattr(an, "redundanz", None)
    return bool(red is not None and red.leitungen_aus)


# ---------- Zwei Server: Der Zweitserver ist für die Proxys dieselbe Zentrale (Schlüssel, Name, Zertifikat) ----------

def haupt_geben(datadir: Path, standorte: bool) -> dict:
    """Am Hauptserver: was der Zweitserver braucht, um die Proxys zu übernehmen. Leer ohne Tunnel (STANDORTE nicht 1)."""
    wg = datadir / "wg"
    key = _lesen(wg / "haupt.key") or _lesen(wg / "private.key")       # haupt.key: war selbst einmal Zweitserver
    if not standorte or not key:
        return {}
    tls = datadir / "tls"
    return {"wg": key.strip(), "cert": _lesen(tls / "cert.pem") or "", "key": _lesen(tls / "key.pem") or "",
            "gw": os.environ.get("SIP_GW_NAME", "").strip(), "domain": os.environ.get("SIP_PUBLIC_DOMAIN", "").strip().lower()}


def haupt_nehmen(datadir: Path, d: dict) -> bool:
    """Am Zweitserver ablegen (0600), True bei einer Änderung"""
    if not d or not _schluessel_ok(str(d.get("wg") or "")):
        return False
    neu = _schreiben(datadir / "wg" / "haupt.key", d["wg"] + "\n", 0o600)
    rest = {k: str(d.get(k) or "") for k in ("cert", "key", "gw", "domain")}
    return _schreiben(datadir / "haupt-tls.json", json.dumps(rest), 0o600) or neu


def haupt_bereit(datadir: Path) -> bool:
    """Läuft der Dienst wg hier mit dem Schlüssel des Hauptservers? Nur dann übernimmt dieser Server auch die Proxys."""
    import standort_status
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
    try:
        pub = X25519PrivateKey.from_private_bytes(base64.b64decode(_lesen(datadir / "wg" / "haupt.key") or "")).public_key()
    except ValueError:
        return False
    return standort_status.wg_status(datadir, time.time()) is not None and \
        (_lesen(datadir / "wg" / "zentrale.pub") or "").strip() == base64.b64encode(pub.public_bytes_raw()).decode()


def haupt_name(datadir: Path) -> dict | None:
    """Name und Zertifikat, unter denen die Proxys die Anlage zeigen, wenn dieser Server Zweitserver ist oder war: die des
    Hauptservers, sonst passte das Zertifikat draußen nicht zum Namen. None: die eigenen (auch wenn jenes abgelaufen ist)."""
    if not (datadir / "wg" / "haupt.key").is_file():
        return None
    try:
        from cryptography import x509
        d = json.loads((datadir / "haupt-tls.json").read_text(encoding="utf-8"))
        bis = x509.load_pem_x509_certificate(d["cert"].encode()).not_valid_after_utc.timestamp()
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    return d if d.get("key") and d.get("gw") and bis > time.time() else None


def rand_wie_haupt(rand: dict, d: dict | None) -> None:
    """Abschnitt rand des Abrufs am Zweitserver: Name, Domain und Zertifikat des Hauptservers"""
    if not d:
        return
    eigen = os.environ.get("SIP_PUBLIC_DOMAIN", "").strip().lower()
    rand["tls"] = {"cert": d["cert"], "key": d["key"]}
    rand["sip_gw_name"] = d["gw"]
    if d.get("domain"):
        rand["eigene_domains"] = list(dict.fromkeys([d["domain"], *(x for x in rand.get("eigene_domains") or [] if x != eigen)]))


def dateien_schreiben(conn, datadir: Path, ruht: bool = False) -> None:
    """standorte (für Kamailio) und wg/peers.conf (für den Dienst wg, 0600). ruht: Server in Bereitschaft, keine Peers"""
    _schreiben(datadir / "standorte", kamailio_standorte(conn), 0o644)
    _schreiben(datadir / "wg" / "peers.conf", "" if ruht else peers_conf(conn, _netz(), _uhr()), 0o600)
    # Zwei Rands: Der Dienst wg prüft sie in jedem Takt (TCP 5060 im Tunnel), Ergebnis "erreichbar" in status.json
    pruefen = conn.execute("SELECT wg_pub, wg_ip FROM standort WHERE art = 'rand' AND proxy = 1 AND wg_ip IS NOT NULL "
                           "AND wg_pub IS NOT NULL ORDER BY id").fetchall()
    datei = datadir / "wg" / "rand-pruefen"
    if len(pruefen) > 1 and not ruht:
        _schreiben(datei, "".join(f"{z[0]} {z[1]}\n" for z in pruefen), 0o644)
    else:
        datei.unlink(missing_ok=True)


TUNNEL_PFADE = ("/client/v1/standort/koppeln", "/client/v1/standort/daten",
                "/client/v1/standort/xmpp/ein", "/client/v1/standort/xmpp/aus", "/client/v1/standort/xmpp/status")
CISCO_PRAEFIX = "/client/v1/standort/cisco/"          # Cisco-Telefone am Standort (cisco_standort.py)
# environ-Merkmal: Anfrage kam am Tunnelport an (nur die Hülle setzt es; Kopfzeilen landen als HTTP_* im environ)
TUNNEL_MERKMAL = "telrise.tunnel"
# Rand-Proxy (R1): Von der Tunneladresse des Rands kommen zusätzlich die Anfragen von draußen, die Traefik am Rand
# weiterreicht (mit X-Forwarded-For/-Proto). Merkmal wie UEBER_TRAEFIK; _NurVonTraefik lässt es stehen.
RAND_MERKMAL = auth.UEBER_RAND
RAND_PRAEFIXE = ("/client/v1/", "/.well-known/acme-challenge/")
ACME_PRAEFIX = "/.well-known/acme-challenge/"
ACME_PORT = 8089                    # lego in telrise (acme.HTTP_PORT); Traefik der Zentrale nimmt denselben Weg
RAND_MERKEN = 20                    # s, so lange gilt die nachgeschlagene Tunneladresse des Rands


def _nicht_gefunden(start_response):
    koerper = b'{"ok": false, "error": "Nicht gefunden"}'
    start_response("404 NOT FOUND", [("Content-Type", "application/json"), ("Content-Length", str(len(koerper)))])
    return [koerper]


def _rand_pfad(pfad: str, praefixe=RAND_PRAEFIXE) -> bool:
    """/client/v1/… oder /.well-known/acme-challenge/…, ohne Umwege (//, /./, /../ – kein Weg aus dem Präfix heraus)"""
    if not isinstance(pfad, str) or not pfad.startswith(praefixe):
        return False
    teile = pfad.split("/")[1:]
    return all(t not in ("", ".", "..") for t in teile[:-1]) and teile[-1] not in (".", "..")


def _xff_adresse(wert: str) -> str | None:
    """Letzter Eintrag von X-Forwarded-For (den hat Traefik am Rand gesetzt), nur eine gültige IP-Adresse"""
    try:
        return str(ipaddress.ip_address(wert.split(",")[-1].strip()))
    except ValueError:
        return None


def _acme_weiter(environ, start_response, port: int):
    """HTTP-01 der CA (über Traefik am Rand und den Tunnel) an lego in telrise; Host-Kopf bleibt (lego prüft ihn).
    Nur GET/HEAD, kleine Antwort; läuft lego nicht, 404."""
    import http.client
    from urllib.parse import quote
    methode = environ.get("REQUEST_METHOD", "")
    if methode not in ("GET", "HEAD"):
        return _nicht_gefunden(start_response)
    try:
        v = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            v.request(methode, quote(environ["PATH_INFO"], safe="/"), headers={"Host": environ.get("HTTP_HOST", ""),
                                                             "User-Agent": environ.get("HTTP_USER_AGENT", "")})
            a = v.getresponse()
            koerper = a.read(65536)
            status, art = a.status, a.getheader("Content-Type", "text/plain")
        finally:
            v.close()
    except (OSError, ValueError, http.client.HTTPException):    # ValueError: z. B. InvalidURL
        return _nicht_gefunden(start_response)
    start_response(f"{status} {http.client.responses.get(status, 'Unbekannt')}",
                   [("Content-Type", art), ("Content-Length", str(len(koerper)))])
    return [] if methode == "HEAD" else [koerper]


class TunnelWeg:
    """WSGI-Hülle ganz außen: Anfragen an den Tunnelport (SERVER_PORT des Sockets, von waitress; davor DNAT im Dienst wg
    von <WG_NETZ>.1:TUNNEL_WEB_PORT) dürfen nur koppeln und daten, alles andere 404. X-Forwarded-* und Forwarded fallen
    dort weg, damit ProxyFix (ohne Traefik) keine andere Adresse oder ein anderes Schema einsetzt. Host-Kopf und
    X-Forwarded-Port ändern SERVER_PORT hier nicht (die Hülle sieht die rohe Umgebung vor ProxyFix).

    Rand-Proxy: Kommt die Anfrage von der Tunneladresse des Rands (rand_adresse(), None = kein Rand) und trägt sie
    X-Forwarded-For, ist sie eine Anfrage von draußen über Traefik am Rand: erlaubt sind dann /client/v1/… und
    /.well-known/acme-challenge/… (an lego, ACME_PORT). REMOTE_ADDR wird die echte Adresse (letzter Eintrag von
    X-Forwarded-For; Sperren gelten je echter Adresse), das Schema kommt aus X-Forwarded-Proto (nur http/https), und
    die Anfrage trägt UEBER_TRAEFIK und RAND_MERKMAL, nicht TUNNEL_MERKMAL (von draußen gilt HTTPS-Pflicht wie über
    Traefik der Zentrale; push_key nur bei https). Ohne X-Forwarded-For ist der Rand ein Standort (sein eigener
    Abruf)."""

    def __init__(self, wsgi_app, port: int = TUNNEL_WEB_PORT, rand_adresse=None, acme_port: int = ACME_PORT):
        self.app = wsgi_app
        self.port = str(port)
        self.rand_adresse = rand_adresse or (lambda: None)
        self.acme_port = acme_port

    def __call__(self, environ, start_response):
        environ.pop(TUNNEL_MERKMAL, None)
        environ.pop(RAND_MERKMAL, None)
        if str(environ.get("SERVER_PORT", "")) != self.port:
            return self.app(environ, start_response)
        xff = environ.get("HTTP_X_FORWARDED_FOR", "")
        proto = environ.get("HTTP_X_FORWARDED_PROTO", "").strip().lower()
        for k in [k for k in environ if k.startswith("HTTP_X_FORWARDED_") or k == "HTTP_FORWARDED"]:
            del environ[k]
        rand = self.rand_adresse() if xff else None
        if rand and environ.get("REMOTE_ADDR") in ((rand,) if isinstance(rand, str) else rand):
            echt = _xff_adresse(xff)
            pfad = environ.get("PATH_INFO")
            if not echt or environ.get("SCRIPT_NAME") or not _rand_pfad(pfad):
                return _nicht_gefunden(start_response)
            if pfad.startswith(ACME_PRAEFIX):
                return _acme_weiter(environ, start_response, self.acme_port)
            environ["REMOTE_ADDR"] = echt
            environ["wsgi.url_scheme"] = "https" if proto == "https" else "http"
            environ[auth.UEBER_TRAEFIK] = True
            environ[RAND_MERKMAL] = True
            return self.app(environ, start_response)
        if environ.get("SCRIPT_NAME") or not (environ.get("PATH_INFO") in TUNNEL_PFADE
                                              or _rand_pfad(environ.get("PATH_INFO"), CISCO_PRAEFIX)):
            return _nicht_gefunden(start_response)
        environ[TUNNEL_MERKMAL] = True
        return self.app(environ, start_response)


def _rand_adresse_merken(an):
    """Tunneladressen der gekoppelten Rands, bis RAND_MERKEN s gemerkt (je Anfrage keine Datenbankabfrage)"""
    stand = {"bis": 0.0, "ip": None}
    sperre = threading.Lock()

    def adresse():
        with sperre:
            jetzt = time.monotonic()
            if jetzt >= stand["bis"]:
                try:
                    stand["ip"] = {z[0] for z in an.db.anlage().execute(
                        "SELECT wg_ip FROM standort WHERE art = 'rand' AND proxy = 1 AND wg_ip IS NOT NULL")} or None
                except Exception as e:          # Datenbank nicht lesbar: wie ohne Rand (kein Weg von draußen)
                    print(f"Rand-Proxy: Tunneladresse nicht lesbar ({type(e).__name__})", flush=True)
                    stand["ip"] = None
                stand["bis"] = jetzt + RAND_MERKEN
            return stand["ip"]
    return adresse


def register(app, an) -> None:
    """Routen; nur im Betrieb ohne CME (anlage_asterisk.register)"""
    datadir = Path(os.environ.get("PHONEAPP_DATA_DIR", "/data/push"))
    # ganz außen (nach setup_auth): der Tunnelport sieht nur die zwei Standort-Pfade, vom Rand dazu /client/v1/
    app.wsgi_app = TunnelWeg(app.wsgi_app, rand_adresse=_rand_adresse_merken(an))

    def schreiben() -> None:
        try:
            dateien_schreiben(an.db.anlage(), datadir, ruht(an))
        except OSError as e:
            print(f"Standort-Proxy: Dateien nicht beschreibbar ({e})", flush=True)

    schreiben()
    an.standort_proxy_schreiben = schreiben

    def abgleich() -> None:
        """Vorläufige Peers abgelaufener Codes entfernen (schreibt nur, wenn sich etwas ändert)"""
        while True:
            time.sleep(ABGLEICH)
            try:
                schreiben()
            except Exception as e:       # Datenbank kurz gesperrt o. Ä.: im nächsten Takt erneut
                print(f"Standort-Proxy: Abgleich gescheitert ({e})", flush=True)

    if not getattr(an, "demo", False):
        threading.Thread(target=abgleich, name="standort-peers", daemon=True).start()

    @app.post("/api/anlage/standort/<int:sid>/proxy")
    def proxy_einrichten(sid):
        b = request.get_json(force=True, silent=True)
        if not isinstance(b, dict):
            return jsonify(ok=False, error="Ungültige Anfrage."), 400
        try:
            with an.lock:
                antwort = einrichten(an.db.anlage(), sid, b.get("wg_pub"))
        except KeyError as e:
            return jsonify(ok=False, error=str(e.args[0])), 404
        except ValueError as e:
            return jsonify(ok=False, error=str(e)), 400
        except TunnelNichtBereit as e:
            return jsonify(ok=False, error=str(e)), 503
        schreiben()
        return jsonify(ok=True, **antwort), 200, {"Cache-Control": "no-store"}

    @app.delete("/api/anlage/standort/<int:sid>/proxy")
    def proxy_entkoppeln(sid):
        with an.lock:
            entkoppeln(an.db.anlage(), sid)
        schreiben()
        return jsonify(ok=True)

    sperre = Sperre()            # Kopplung und Abruf: falsche Codes und Token je Adresse

    def gesperrt(ip: str):
        jetzt = _uhr()
        if sperre.gesperrt(ip, jetzt):
            return (jsonify(ok=False, error="Zu viele Fehlversuche, bitte später erneut versuchen."), 429,
                    {"Retry-After": str(sperre.rest(ip, jetzt))})
        return None

    def klartext(ip: str):
        """Code und Token nie im Klartext über das Internet: öffentliche Anfragen nur über HTTPS (wie /auth/local);
        im LAN (Testanlage, Zentrale ohne Traefik) auch über HTTP, ebenso durch den Tunnel (verschlüsselt per WireGuard;
        Merkmal der Hülle TunnelWeg, unabhängig von VERWALTUNG_NETZE)"""
        import zugriff
        if request.environ.get(TUNNEL_MERKMAL) is True:
            return None
        if zugriff.oeffentlich(ip) and request.scheme != "https":
            return jsonify(ok=False, error=zugriff.NUR_HTTPS), 403
        return None

    @app.post("/api/anlage/standort/<int:sid>/kopplung")
    def kopplung_neu(sid):
        b = request.get_json(force=True, silent=True)
        b = b if isinstance(b, dict) else {}
        zeile = an.db.anlage().execute("SELECT proxy_adresse, art FROM standort WHERE id = ?", (sid,)).fetchone()
        mit_adresse = bool(zeile and zeile["proxy_adresse"])
        ist_rand = bool(zeile and zeile["art"] == "rand")
        if grund := voraussetzung(mit_adresse):
            return jsonify(ok=False, error=grund), 409
        if zeile is None:
            return jsonify(ok=False, error=f"Den Standort {sid} gibt es nicht."), 404
        from dienste import AgentFehler
        auftrag = None
        try:
            ag = _agent()
            if ag.aufruf("GET", "/umgebung").get("werte", {}).get("STANDORTE") != "1":
                if b.get("bestaetigt") is not True:
                    return jsonify(ok=False, bestaetigen=STANDORTE_EIN), 409
                auftrag = ag.aufruf("PUT", "/umgebung", {"STANDORTE": "1"}).get("auftrag")
        except AgentFehler as e:
            return jsonify(ok=False, error=e.text), e.status
        pub = zentrale_pub()
        if mit_adresse and not pub:          # der Befehl braucht den Schlüssel der Zentrale; ihn schreibt erst der Dienst wg
            aus = {"ok": False, "error": TUNNEL_STARTET_KOPPLUNG}
            if auftrag:
                aus["auftrag"] = auftrag
            return jsonify(aus), 503
        try:
            with an.lock:
                c = an.db.anlage()
                code, bis = kopplung_erzeugen(c, sid, _uhr())
                # maßgeblich ist, was kopplung_erzeugen vorfand (die Adresse kann sich seit der Prüfung oben geändert haben)
                z = c.execute("SELECT wg_ip, kopplung_pub FROM standort WHERE id = ?", (sid,)).fetchone()
                verbindet = f"{pub}@{z['wg_ip']}" if z and z["kopplung_pub"] else ""
                if z and z["kopplung_pub"] and not pub:
                    kopplung_verwerfen(c, sid)
        except KeyError as e:
            return jsonify(ok=False, error=str(e.args[0])), 404
        except ValueError as e:              # keine Tunneladresse mehr frei
            return jsonify(ok=False, error=str(e)), 409
        if z and z["kopplung_pub"]:
            schreiben()                      # vorläufiger Peer
            if not pub:
                return jsonify(ok=False, error=TUNNEL_STARTET_KOPPLUNG), 503
        aus = {"ok": True, "code": code, "gueltig_bis": bis,
               "befehl": befehl(code, zentrale_url(), os.environ.get("IMAGE_TAG", "").strip(), zentrale_verbindet=verbindet,
                                rand=ist_rand)}
        if ist_rand and verbindet:
            aus["portainer"] = portainer(code, os.environ.get("IMAGE_TAG", "").strip(), verbindet)
        if auftrag:
            aus["auftrag"] = auftrag
        return jsonify(aus), 200, {"Cache-Control": "no-store"}

    @app.put("/api/anlage/standort/<int:sid>/update")
    def rand_update_schalten(sid):
        """Automatisches Update des Rand-Proxys: {"auto": bool} oder {"jetzt": true}; dazu {"push": bool} (Push-Schlüssel
        an den Proxy geben, gilt für alle Rand-Proxys). Wirkt mit dem nächsten Abruf (60 s)"""
        if sid not in rand_ids(an.db.anlage()):
            return jsonify(ok=False, error="Diesen Proxy gibt es nicht."), 404
        b = request.get_json(silent=True)
        b = b if isinstance(b, dict) else {}
        if isinstance(b.get("push"), bool):
            with an.lock:
                an.db.put(DOK_RAND, {**dict(an.db.get(DOK_RAND, {}) or {}), "push": b["push"]})
            return jsonify(ok=True, push=b["push"])
        if app.config.get("NUR_ADMIN") and (nein := app.config["NUR_ADMIN"]()):     # Updates des Proxys: nicht für Verwalter
            return nein
        s = rand_update(an.db)
        if isinstance(b.get("auto"), bool):
            s["auto"] = b["auto"]
        elif b.get("jetzt") is True:
            s["jetzt"] = max(int(time.time()), s["jetzt"] + 1)
        else:
            return jsonify(ok=False, error="Angabe fehlt."), 400
        an.db.put("rand-update", s)
        return jsonify(ok=True, update=s)

    @app.delete("/api/anlage/standort/<int:sid>/kopplung")
    def kopplung_weg(sid):
        with an.lock:
            kopplung_verwerfen(an.db.anlage(), sid)
        schreiben()                          # vorläufiger Peer weg
        return jsonify(ok=True)

    @app.post("/client/v1/standort/koppeln")
    def standort_koppeln():
        import auth
        ip = auth.client_ip(request)
        if (antwort := klartext(ip)) is not None:
            return antwort
        if (antwort := gesperrt(ip)) is not None:
            return antwort
        b = request.get_json(force=True, silent=True)
        b = b if isinstance(b, dict) else {}
        try:
            with an.lock:
                aus = koppeln(an.db.anlage(), b.get("code"), b.get("wg_pub"), _uhr())
        except KopplungUngueltig:
            sperre.fehlschlag(ip, _uhr())
            return jsonify(ok=False, error=CODE_UNGUELTIG), 403
        except ValueError as e:
            return jsonify(ok=False, error=str(e)), 400
        except TunnelNichtBereit:
            return jsonify(ok=False, error=TUNNEL_STARTET), 503
        except KeyError as e:            # Standort zwischen Code und Kopplung gelöscht
            return jsonify(ok=False, error=str(e.args[0])), 404
        schreiben()
        print(f"Standort-Proxy: Standort {aus['standort']} gekoppelt ({aus['wg_ip']})", flush=True)
        return jsonify(ok=True, **aus), 200, {"Cache-Control": "no-store"}

    @app.get("/client/v1/standort/daten")
    def standort_daten():
        import auth
        ip = auth.client_ip(request)
        if (antwort := klartext(ip)) is not None:
            return antwort
        if (antwort := gesperrt(ip)) is not None:
            return antwort
        kopf = request.headers.get("Authorization", "")
        c = an.db.anlage()
        sid = zu_token(c, kopf[7:].strip()) if kopf[:7].lower() == "bearer " else None
        if sid is None:
            sperre.fehlschlag(ip, _uhr())
            return jsonify(ok=False, error="Token fehlt oder ist falsch."), 401
        # Rand-Proxy und „Zentrale verbindet“: Token nur durch den Tunnel und nur von der Tunneladresse des Standorts
        durch_tunnel = aus_tunnel(c, sid, request.environ)
        if nur_tunnel(c, sid) and not durch_tunnel:
            sperre.fehlschlag(ip, _uhr())
            print(f"Standort-Proxy: Abruf für Standort {sid} nicht durch den Tunnel, abgelehnt ({ip})", flush=True)
            return jsonify(ok=False, error=NUR_TUNNEL), 403
        c.execute("UPDATE standort SET zuletzt = ? WHERE id = ?", (_jetzt(), sid))
        # Rand-Proxy: Zustand seiner Anmeldungen beim Anbieter und des Notbetriebs (fehlt bei älteren Fassungen)
        meldung_merken(sid, request.args.get("leitungen"), request.args.get("notbetrieb"), time.time())
        update_merken(sid, request.args.get("version"), request.args.get("update"), time.time())
        ersatz = getattr(an, "ersatz", None)
        aus = daten(sid, an.daten(klartext=True), db=an.db, datadir=datadir,
                    ersatz_aktiv=ersatz.gemeldet() if ersatz else frozenset(), tunnel=durch_tunnel)
        if "rand" in aus and getattr(an, "redundanz", None):
            aus["rand"]["zeuge"] = an.redundanz.zeuge_block()
            if an.redundanz.rolle != "haupt":
                rand_wie_haupt(aus["rand"], haupt_name(datadir))
        if isinstance(aus.get("rand"), dict) and (x := app.config.get("XMPP")) and x.an():
            aus["rand"]["xmpp"] = {"an": True, "domains": x.domains()}
        if isinstance(aus.get("rand"), dict) and (v := app.config.get("CISCO_VPN_RAND")) and (v := v()):
            aus["rand"]["vpn"] = v
        # falsche App-Schlüssel sieht nur telrise, sperren muss fail2ban am Rand
        if isinstance(aus.get("rand"), dict) and (fehl := app.extensions.get("fehlversuche")):
            aus["rand"]["fehlversuche"] = fehl.fuer_rand()
        return jsonify(ok=True, **aus), \
            200, {"Cache-Control": "no-store"}
