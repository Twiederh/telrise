"""Redundanz: zwei Server der Anlage ohne CME. Der Server in Bereitschaft spiegelt die Einstellungen und Telefondateien
des aktiven. Der Zweitserver übernimmt die Leitungen der Anbieter, wenn der Hauptserver ausfällt oder aktualisiert wird;
was dann an ihm geändert wurde, holt sich der Hauptserver, bevor er wieder übernimmt.

  * Zustand <cfgdir>/redundanz.json (0600), nicht in der Datenbank: Die wird ja gespiegelt.
  * „aktiv“ = dieser Server meldet die Leitungen an (waehlplan.pjsip, Daten.passiv). Immer nur einer.
  * Verbindung: POST https://<IP des Partners>:443/client/v1/redundanz/<aktion> über seinen Traefik (SNI und geprüftes
    Zertifikat: SIP_GW_NAME bzw. Name aus TELRISE_PUBLIC_URL des Partners); http://<partner> (WEB_PORT, 8080) nur beim
    Koppeln und als Rückfall, wenn HTTPS scheitert (dann 30 s, bei Wiederholung bis 10 min nur HTTP). Anfrage und Antwort mit AES-256-GCM versiegelt
    (gemeinsamer Schlüssel = Kopplungscode). Kein Weg über Traefik, also nur im eigenen Netz.
  * Nur der aktive Server nimmt Änderungen an (sperre_anfrage, sperre_db). Der andere holt sie, ersetzt seine
    Einstellungen und startet telrise neu.
  * „geändert“ = der aktive Server hat etwas, das der andere noch nicht hat: sein Stand weicht von „basis“ ab (dem Stand,
    den beide zuletzt hatten). „unverteilt“ = das galt noch, als er in Bereitschaft ging; vor dem Ersetzen wird dann gesichert.
  * Dritte Stelle ist der Proxy (kamailio/rand_zeuge.py), sobald er einmal geantwortet hat: Der aktive Server erneuert dort
    laufend seine Vergabe. Sehen sich beide Server nicht, übernimmt der andere nur mit dieser Vergabe, und der aktive gibt
    ab, wenn der Proxy sie dem anderen gegeben hat. Wer weder den Partner noch den Proxy erreicht, behält die Leitungen
    (interne und vorhandene Telefonie soll weitergehen), nimmt aber keine Änderungen mehr an.
  * Ohne Proxy sind in diesem Fall beide aktiv und nehmen Änderungen an. Danach gilt der Stand des Servers, an dem geändert
    wurde; haben beide geändert, gilt der Hauptserver und der Zweitserver sichert seinen vorher.

Die Telefondateien (cisco_web) und /client/v1/info (phoneapp) nennen beide Server, siehe Redundanz.server().
Jeder Server erzeugt Wählplan, Leitungen und Anmeldedaten der Geräte selbst aus den gespiegelten Einstellungen.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import http.client
import io
import ipaddress
import json
import os
import re
import secrets
import socket
import sqlite3
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from flask import Response, jsonify, request
from werkzeug.test import EnvironBuilder

import acme
import gemeinsame_adresse
import servername
TAKT = 5                 # s zwischen zwei Nachfragen beim Partner
SCHICKEN_NACH = 30       # s in Bereitschaft, bevor Geräte zum anderen geschickt werden: Sein Kamailio muss den Wechsel schon kennen
AUSFALL = 15             # s ohne gesunden aktiven Partner -> übernehmen
AUSFALL_WEB = 90         # dasselbe, wenn nur telrise des Partners fehlt, seine Telefonie (Kamailio) aber antwortet
STABIL = 60              # s gesund, bevor der Hauptserver die Leitungen zurücknimmt
ABGLEICH = 60            # s mindestens zwischen zwei Übernahmen der Einstellungen
RUHE = 15                # s unverändert, bevor der Server in Bereitschaft eine Änderung holt
WARTEN = 45              # s, die eine Übergabe auf den Abgleich wartet
CODE_GILT = 1800
ZEUGE_FRIST = 25         # s, so lange gilt die Vergabe am Proxy (rand_zeuge.FRIST)
ZEUGE_HAELT = 20         # s, die sich der aktive Server auf die letzte Bestätigung verlässt (kürzer als ZEUGE_FRIST)
ZEUGE_PFAD = "/client/v1/zeuge"
UHR = 60                 # s, um die die Uhren der beiden Server höchstens abweichen dürfen
STUECK = 4 << 20
PFAD = "/client/v1/redundanz/"
BEFEHL, BEFEHL_ANTWORT = "koppeln-befehl.json", "koppeln-antwort.json"      # im Konfigurationsordner (befehl_pruefen)
BEFEHL_WARTEN = 90       # s, die install.sh auf die Kopplung wartet; älter gilt ein Auftrag nicht mehr

# Bleibt je Server: Zertifikat und dessen Zugang, gemeldete Apps, Stand des AD-Abgleichs
LOKAL = ("telrise-acme", "telrise-sharedline-apps", "anmeldung-ad-stand", "anrufsperre-auto")
# Dürfen am Server in Bereitschaft trotzdem in die Datenbank: Fehlversuche und Codes der Anmeldung, Bindung an Pocket ID,
# laufende Module dieses Servers (alles ersetzt der nächste Abgleich)
DB_FREI = (*LOKAL, "anmeldung", "telrise-users", "module")
# Schreibende Anfragen, die nur diesen Server betreffen oder nichts ändern
FREI = re.compile(r"/api/(redundanz|dienste|tickets|umgebung|acme|sip-trace|auth|voicemail/messages|recording/(files|active)"
                  r"|vmapps/fax/(files|sent)|cisco/neustart|plugins/datei)(/.*)?|/api/.*/(pruefen|test)")
FREI_NICHT = ("/api/auth/passwort", "/api/dienste/wartung", "/api/tickets/anmelden")      # Zeitplan gilt für beide Server
APPS_GESPERRT = re.compile(r"/client/v1/(praesenz/.*|umleitung|standort/koppeln|fax/send)")
# Reservieren aus Apple-Kalender und Outlook: Beide kennen nur eine Adresse, meist die des Hauptservers. In Bereitschaft geht die Anfrage
# deshalb an den aktiven Server. Dort gelten dieselben Schlüssel, er prüft sie selbst.
WEITER = re.compile(r"/client/v1/(outlook/)?reservierung(/[0-9a-f]{16}/moderatoren)?")
WEITER_KOPF = ("Authorization", "X-Telrise-Geheim")
WEITER_MAX = 64 * 1024
FLUECHTIG = {"standort": ("zuletzt",)}       # Spalten, die sich von selbst ändern (nicht im Fingerabdruck)
# Ebenso in Dokumenten: Zeitstempel, die stündlich neu sind, ohne dass sich etwas ändert. Sonst übernähme der Server in
# Bereitschaft jedes Mal alles und startete telrise neu.
FLUECHTIG_DOK = {"anmeldung-ad-admins": lambda d: {k: v for k, v in d.items() if k not in ("ts", "fehler")},
                 "telrise-users": lambda d: {**d, "seen": {k: {**s, "ts": 0} for k, s in (d.get("seen") or {}).items()}}}
CISCO_EIGEN = re.compile(r"(gesehen/.*|(.*/)?\..*|SEP[0-9A-F]+\.cnf\.xml|ATA[0-9A-F]+\.cnf\.xml|CSF[0-9A-Z]+\.cnf\.xml|SPDefault\.cnf\.xml|jabber-config\.xml|ITLSEP[0-9A-F]+\.tlv|dialplan\.xml|softkey_.*\.xml|SIP_Germany/g3-tones\.xml)")


class RedundanzFehler(Exception):
    def __init__(self, text: str, status: int = 400):
        super().__init__(text)
        self.status = status


class NichtErreichbar(RedundanzFehler):
    pass


# ---------- Versiegeln ----------

def versiegeln(schluessel: bytes, aad: bytes, kopf: dict, roh: bytes = b"") -> bytes:
    nonce = os.urandom(12)
    return nonce + AESGCM(schluessel).encrypt(nonce, json.dumps(kopf).encode() + b"\n" + roh, aad)


def oeffnen(schluessel: bytes, aad: bytes, daten: bytes) -> tuple[dict, bytes]:
    if len(daten) < 28:
        raise InvalidTag
    kopf, _, roh = AESGCM(schluessel).decrypt(daten[:12], daten[12:], aad).partition(b"\n")
    return json.loads(kopf), roh


def schluessel_aus(code: str) -> bytes:
    try:
        roh = base64.urlsafe_b64decode(re.sub(r"\s", "", code) + "=")
    except ValueError:
        roh = b""
    if len(roh) != 32:
        raise RedundanzFehler("Der Schlüssel ist unvollständig. Bitte ganz kopieren.")
    return roh


def schluessel_teilen(text: str) -> tuple[str, str]:
    """Schlüssel für den zweiten Server, „<Adresse des Hauptservers>/<Code>“ -> (Adresse, Code)"""
    adresse, trenner, code = re.sub(r"\s", "", text).removeprefix("http://").rpartition("/")
    if not trenner:
        raise RedundanzFehler("Der Schlüssel ist unvollständig. Bitte ganz kopieren.")
    return adresse, code


def adresse_pruefen(text: str) -> str:
    """„192.168.10.5“, „192.168.10.5:8080“ oder ein Name -> Adresse mit Port; nur private Adressen"""
    host, _, port = str(text or "").strip().removeprefix("http://").rstrip("/").partition(":")
    if re.fullmatch(r"(?=.{4,200}$)[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z][A-Za-z0-9-]*", host):      # Name: gemerkt wird seine Adresse
        v4 = acme.aufloesen(host)[0]
        if not v4:
            raise RedundanzFehler(f"Der Name {host} ist im DNS nicht zu finden.")
        host = next((a for a in v4 if ipaddress.IPv4Address(a).is_private), v4[0])
    try:
        ip = ipaddress.IPv4Address(host)
        p = int(port or 8080)
        if not (ip.is_private and not ip.is_loopback and 0 < p < 65536) and not os.environ.get("REDUNDANZ_TEST"):
            raise ValueError
    except ValueError:
        raise RedundanzFehler("Adresse des Hauptservers: Name oder IP-Adresse im eigenen Netz, zum Beispiel telefon.example.de oder 192.168.10.5:8080.")
    return f"{ip}:{p}"


def _ablegen(datei: Path, inhalt: dict) -> None:
    tmp = datei.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as f:
        json.dump(inhalt, f)
    tmp.replace(datei)


def koppeln_befehl(cfgdir: Path, adresse: str, code: str, warten: float = BEFEHL_WARTEN) -> str:
    """Von install.sh im laufenden Container aufgerufen: Auftrag ablegen, auf telrise warten. Fehlertext, leer = gekoppelt"""
    auftrag, antwort, kennung = cfgdir / BEFEHL, cfgdir / BEFEHL_ANTWORT, secrets.token_hex(8)
    try:
        adresse_pruefen(adresse)
        schluessel_aus(code)
    except RedundanzFehler as e:
        return str(e)
    _ablegen(auftrag, {"adresse": adresse, "code": code, "id": kennung, "t": time.time()})
    ende = time.monotonic() + warten
    try:
        while time.monotonic() < ende:
            time.sleep(0.3)
            try:
                d = json.loads(antwort.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if d.get("id") == kennung:
                return "" if d.get("ok") else str(d.get("fehler") or "Fehler")
        return "Telrise hat auf die Kopplung nicht geantwortet."
    finally:
        auftrag.unlink(missing_ok=True)
        antwort.unlink(missing_ok=True)


# ---------- Datenbank ----------

def _tabellen(c: sqlite3.Connection) -> list[str]:
    t = [r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
    return t + (["sqlite_sequence"] if c.execute("SELECT 1 FROM sqlite_master WHERE name='sqlite_sequence'").fetchone() else [])


def _wert(v):
    return {"b": base64.b64encode(v).decode()} if isinstance(v, bytes) else v


def _zurueck(v):
    return base64.b64decode(v["b"]) if isinstance(v, dict) else v


def db_auszug(c: sqlite3.Connection) -> dict:
    """Alle Einstellungen: {"version", "tabellen": {name: {"spalten", "zeilen"}}} ohne die Dokumente aus LOKAL"""
    c.execute("BEGIN")
    try:
        out = {"version": c.execute("PRAGMA user_version").fetchone()[0], "tabellen": {}}
        for t in _tabellen(c):
            spalten = [r[1] for r in c.execute(f'PRAGMA table_info("{t}")')]
            zeilen = [[_wert(v) for v in z] for z in c.execute(f'SELECT * FROM "{t}"')]
            if t == "dokument":
                i = spalten.index("name")
                zeilen = [z for z in zeilen if z[i] not in LOKAL]
            out["tabellen"][t] = {"spalten": spalten, "zeilen": sorted(zeilen, key=lambda z: json.dumps(z))}
        return out
    finally:
        c.execute("COMMIT")


def _ohne_fluechtiges(name: str, inhalt):
    try:
        return json.dumps(FLUECHTIG_DOK[name](json.loads(inhalt)))
    except (KeyError, TypeError, ValueError, AttributeError):
        return inhalt


def db_abdruck(auszug: dict) -> str:
    h = hashlib.sha256(str(auszug["version"]).encode())
    for t, d in sorted(auszug["tabellen"].items()):
        weg = {i for i, s in enumerate(d["spalten"]) if s in FLUECHTIG.get(t, ()) or (t == "dokument" and s == "stand")}
        zeilen = d["zeilen"]
        if t == "dokument":
            n, k = d["spalten"].index("name"), d["spalten"].index("inhalt")
            zeilen = [[_ohne_fluechtiges(z[n], v) if i == k else v for i, v in enumerate(z)] for z in zeilen]
        h.update(json.dumps([t, sorted(([v for i, v in enumerate(z) if i not in weg] for z in zeilen), key=json.dumps)]).encode())
    return h.hexdigest()


def db_ersetzen(c: sqlite3.Connection, auszug: dict) -> None:
    """Alles außer den Dokumenten aus LOKAL durch den Auszug ersetzen, in einer Transaktion"""
    if c.execute("PRAGMA user_version").fetchone()[0] != auszug["version"]:
        raise RedundanzFehler("Beide Server brauchen dieselbe Version.")
    hier = _tabellen(c)
    if set(hier) - {"sqlite_sequence"} != set(auszug["tabellen"]) - {"sqlite_sequence"}:
        raise RedundanzFehler("Beide Server brauchen dieselbe Version.")
    c.execute("PRAGMA foreign_keys = OFF")
    c.execute("BEGIN IMMEDIATE")
    try:
        for t in hier:
            d = auszug["tabellen"].get(t, {"spalten": [], "zeilen": []})
            spalten = [r[1] for r in c.execute(f'PRAGMA table_info("{t}")')]
            if d["zeilen"] and sorted(d["spalten"]) != sorted(spalten):
                raise RedundanzFehler("Beide Server brauchen dieselbe Version.")
            if t == "dokument":
                c.execute(f"DELETE FROM dokument WHERE name NOT IN ({','.join('?' * len(LOKAL))})", LOKAL)
            else:
                c.execute(f'DELETE FROM "{t}"')
            if d["zeilen"]:
                c.executemany(f'INSERT INTO "{t}" ({",".join(chr(34) + s + chr(34) for s in d["spalten"])}) '
                              f'VALUES ({",".join("?" * len(d["spalten"]))})',
                              [[_zurueck(v) for v in z] for z in d["zeilen"]])
        c.execute("COMMIT")
    except BaseException:
        if c.in_transaction:
            c.execute("ROLLBACK")
        raise
    finally:
        c.execute("PRAGMA foreign_keys = ON")


# ---------- Dateien ----------

class Dateien:
    """Gespiegelte Dateien: {"<bereich>/<pfad>": [größe, sha256]}; die Prüfsummen bleiben gemerkt"""

    def __init__(self, cfgdir: Path, datadir: Path, cisco: Path, keyfile: Path):
        self.ordner = {"sounds": cfgdir / "sounds", "moh": cfgdir / "moh", "cisco": cisco,
                       "apns": datadir / "apns", "fcm": datadir / "fcm"}
        self.einzeln = {"jitsi-ssh": cfgdir / "telrise-jitsi-ssh", "jitsi-hosts": cfgdir / "telrise-jitsi-known_hosts",
                        "aufzeichnung": cfgdir / "telrise-recording.json", "konferenzen": datadir / "conferences",
                        "zentrale": datadir / "zentrale" / "zentrale.json", "schluessel": keyfile}
        self._summen: dict[str, tuple] = {}

    def pfad(self, name: str) -> Path:
        bereich, _, rest = name.partition("/")
        if bereich == "datei" and rest in self.einzeln:
            return self.einzeln[rest]
        if bereich not in self.ordner or not rest or rest.startswith("/") or "\\" in rest \
                or any(t in ("", ".", "..") for t in rest.split("/")) or (bereich == "cisco" and CISCO_EIGEN.fullmatch(rest)):
            raise RedundanzFehler("Unzulässige Datei.")
        return self.ordner[bereich] / rest

    def _summe(self, p: Path) -> list | None:
        try:
            s = p.stat()
            alt = self._summen.get(str(p))
            if not alt or alt[0] != (s.st_mtime_ns, s.st_size, s.st_ino):
                with p.open("rb") as f:
                    alt = ((s.st_mtime_ns, s.st_size, s.st_ino), hashlib.file_digest(f, "sha256").hexdigest())
                self._summen[str(p)] = alt
            return [s.st_size, alt[1]]
        except OSError:
            return None

    def liste(self) -> dict:
        out = {}
        for bereich, wurzel in self.ordner.items():
            for ort, _, namen in os.walk(wurzel):          # folgt keinen Links
                for n in namen:
                    p = Path(ort) / n
                    rest = p.relative_to(wurzel).as_posix()
                    if p.is_symlink() or n.endswith((".tmp", ".redundanz")) or (bereich == "cisco" and CISCO_EIGEN.fullmatch(rest)):
                        continue
                    if x := self._summe(p):
                        out[f"{bereich}/{rest}"] = x
        for k, p in self.einzeln.items():
            if p.is_file() and (x := self._summe(p)):
                out[f"datei/{k}"] = x
        return out


class Redundanz:
    def __init__(self, an, cfgdir: Path, datadir: Path, cisco: Path, agent=None, demo: bool = False):
        self.an, self.agent, self.demo = an, agent, demo
        self.datei = Path(cfgdir) / "redundanz.json"
        self.partner_datei = Path(datadir) / "partner"     # für Kamailio (partner_melden)
        self.adresse_datei = Path(datadir) / "gemeinsam"   # ebenso (adresse_melden)
        self.dateien = Dateien(Path(cfgdir), datadir, cisco, an.geheim.datei)
        self.lock = threading.RLock()
        self.umschaltsperre = threading.RLock()
        self.z: dict = {}
        try:
            self.z = json.loads(self.datei.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
        self.start = time.monotonic()
        self.gut = self.start                 # zuletzt: Partner gesund und aktiv
        self.gesund_seit: float | None = None
        self.partner: dict = {}               # letzte Antwort
        self.partner_zeit = 0.0
        self.partner_fehler = ""
        self._partner_stand = ""
        self.nur_ein_server = list            # Geräte, die nur einen Server kennen (phoneapp)
        self.adressen_neu = lambda: None      # liefert, was sip-aliases neu schreibt (phoneapp, erst nach dem Start da)
        self._domains: list[str] | None = None
        self._nonces: dict[bytes, float] = {}
        self._stand, self._stand_zeit, self._manifest = "", 0.0, None
        self._neu: tuple[str, float] = ("", 0.0)
        self._gesund = (0.0, False)
        self._abgleich_versuch = -1e9
        self._sicherung_versuch = -1e9
        self._uebergabe = False               # Übergabe läuft: keine Änderungen mehr annehmen
        self._sofort = False                  # nächster Takt gleicht ohne Wartezeit ab
        self._eingriff = -1e9                 # zuletzt: Update, Zurück oder Einspielen angestoßen
        self.bestaetigt = -1e9                # zuletzt: Partner in Bereitschaft gesehen oder Vergabe vom Proxy bekommen
        self.zeuge_adresse = ""               # Proxy, der dritte Stelle ist oder werden kann
        self.zeuge_stand: dict = {}           # letzte Antwort, für die Oberfläche
        self.zeuge_zeit, self._zeuge_gefragt = 0.0, -1e9
        self.laeuft = ""                      # was gerade geschieht (Oberfläche)
        self.apps = lambda: []                # Anmeldungen der Geräte an diesem Server (register)
        self.zustand = None                   # Leitungen, Minuten, Proxys für die Anzeige am anderen Server (anlage_asterisk)
        self._zustand, self._zustand_zeit, self._zustand_faden = {}, -1e9, None
        self.aktionen = {}                    # weitere Anfragen des Partners: Name -> Funktion (voicemail_abgleich.py)
        self.voicemail = None                 # voicemail_abgleich.Abgleich
        self.chat = self.ablage = None        # chat_abgleich.Abgleich, ablage_abgleich.Abgleich
        self.gemeinsam = None                 # zweitserver.Zweitserver (nur Installation)
        self.beschaeftigt = lambda: False     # läuft etwas, das ein Neustart von telrise abbräche (Zertifikat)?
        self.beim_aktivieren = lambda: None   # bevor dieser Server aktiv wird
        self.wartung_stand = lambda: {}       # letzte Sicherung und letztes Update hier (wartung_gemeinsam.py)
        self.neustart = lambda: os._exit(0)   # Container startet neu (restart: unless-stopped)
        if self.gekoppelt and not demo:
            self._start()

    # ---------- Zustand ----------

    @property
    def rolle(self) -> str:
        return self.z.get("rolle", "")

    @property
    def gekoppelt(self) -> bool:
        return bool(self.z.get("gekoppelt"))

    @property
    def passiv(self) -> bool:
        return self.gekoppelt and not self.z.get("aktiv")

    @property
    def anderer_dient(self) -> bool:
        """In Bereitschaft, und der andere hat sich eben als aktiv und gesund gemeldet: Geräte dürfen dorthin geschickt werden"""
        return self.passiv and time.time() - self.partner_zeit < 30 and not self.partner_fehler \
            and bool(self.partner.get("aktiv") and self.partner.get("gesund"))

    @property
    def gesperrt(self) -> bool:
        """Keine Änderungen an den Einstellungen annehmen"""
        return self.passiv or self._uebergabe or self.unbestaetigt

    @property
    def zeuge_da(self) -> bool:
        """Der Proxy hat schon als dritte Stelle geantwortet (ältere Proxys haben den Dienst nicht: dann wie ohne)"""
        return bool(self.zeuge_adresse) and self.z.get("zeuge") == self.zeuge_adresse

    @property
    def unbestaetigt(self) -> bool:
        """Aktiv, aber weder der andere Server noch der Proxy bestätigt es: Der andere könnte auch aktiv sein"""
        return (self.gekoppelt and not self.demo and bool(self.z.get("aktiv")) and self.zeuge_da
                and time.monotonic() - self.bestaetigt > ZEUGE_HAELT)

    def sperrtext(self) -> str:
        if self.unbestaetigt:
            return ("Weder der andere Server noch der Proxy ist erreichbar. Solange nicht sicher ist, dass nur dieser Server "
                    "aktiv ist, nimmt er keine Änderungen an. Telefonieren geht weiter.")
        return ("Dieser Server ist in Bereitschaft und nimmt keine Änderungen an. Bitte am aktiven Server ändern: "
                f"{self.partner_web()}/")

    def sperre_anfrage(self, methode: str, pfad: str) -> bool:
        """Schreibende Anfrage an den Server in Bereitschaft?"""
        if not self.gesperrt or methode in ("GET", "HEAD", "OPTIONS"):
            return False
        if pfad.startswith("/client/"):
            return bool(APPS_GESPERRT.fullmatch(pfad))
        if pfad.startswith("/api/module/"):   # Module mit eigenem Dienst schaltet jeder Server für sich
            import modul
            return pfad.rsplit("/", 1)[1] not in modul.CONTAINER
        return pfad.startswith("/api/") and (pfad in FREI_NICHT or not FREI.fullmatch(pfad))

    def sperre_db(self, name: str) -> None:
        """Auffangnetz für alles, was nicht über eine Anfrage kommt (Telefone, Hintergrund). Der Start selbst (Hauptfaden) darf."""
        if self.gesperrt and name not in DB_FREI and threading.current_thread() is not threading.main_thread():
            raise RedundanzFehler(self.sperrtext(), 409)

    def merken(self, **neu) -> None:
        with self.lock:
            z = {**self.z, **neu}
            tmp = self.datei.with_suffix(".tmp")
            tmp.unlink(missing_ok=True)
            with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as f:
                json.dump(z, f)
            tmp.replace(self.datei)
            self.z = z

    def loeschen(self) -> None:
        with self.lock:
            self.datei.unlink(missing_ok=True)
            self.z, self.partner, self.partner_fehler = {}, {}, ""

    def eigen(self) -> dict:
        """Was der andere Server für Telefone und Apps wissen muss"""
        return {"host": self.an.host_ip, "domain": os.environ.get("SIP_DOMAIN", "").strip() or self.an.host_ip,
                "web": web_adresse({"public_url": os.environ.get("TELRISE_PUBLIC_URL", ""),
                                    "gw": acme.gateway_name(self.an.db)}, self.z.get("eigene", "")),
                "public_url": os.environ.get("TELRISE_PUBLIC_URL", "").strip().rstrip("/"),
                "port": int(os.environ.get("SIP_GW_PORT", "5062") or 5062),
                "mail": bool(os.environ.get("VM_SMTP_HOST", "").strip()), "gw": acme.gateway_name(self.an.db),
                "name": servername.eigener(self.an.db),      # auch schon, bevor es ein Zertifikat gibt
                "sip_domain": os.environ.get("SIP_PUBLIC_DOMAIN", "").strip().lower(),
                "zert_fehlt": ", ".join(acme.fehlende_namen(self.an.db))[:200]}

    def partner_domains(self) -> list[str]:
        """Domains des anderen Servers: Geräte, die nach einem Ausfall hierher wechseln, wählen <nummer>@<seine Domain>"""
        p = self.z.get("partner_info") or {}
        namen = [str(p.get(k) or "").strip().lower() for k in ("sip_domain", "gw")] if self.gekoppelt else []
        namen.append(gemeinsame_adresse.name(self.an.db))      # gilt auf beiden als eigene
        return [n for n in dict.fromkeys(namen) if re.fullmatch(r"(?=.{4,200}$)[a-z0-9-]+(\.[a-z0-9-]+)+", n)
                and not re.fullmatch(r"[0-9.]+", n)]

    def server(self) -> list[dict]:
        """[Hauptserver, Zweitserver], auf beiden Servern gleich; leer ohne Kopplung"""
        p = self.z.get("partner_info") or {}
        if not self.gekoppelt or not p.get("host") or not self.an.host_ip:
            return []
        return [self.eigen(), p] if self.rolle == "haupt" else [p, self.eigen()]

    def link_name(self) -> str:
        """Name in den Links der Webinare: immer der des Hauptservers, egal welcher Server sie anlegt. Beide Server kennen die Codes, aber
        jeder hat eine eigene Konferenzbrücke: Der in Bereitschaft reicht an den aktiven weiter (webinar_ziel). Von außen geht oft nur der Hauptserver."""
        eigener = acme.gateway_name(self.an.db)
        if not self.gekoppelt or self.rolle != "zweit":
            return eigener
        return str((self.z.get("partner_info") or {}).get("gw") or "").strip() or eigener

    def webinar_ziel(self) -> dict | None:
        """In Bereitschaft: Brücke des aktiven Servers, an die die eigene neue Browser weiterreicht (konferenz/webinar.py)"""
        p = self.z.get("partner_info") or {}
        host, name = str(p.get("host") or ""), str(p.get("gw") or "").strip()
        return {"host": host, "name": name} if self.anderer_dient and host and name else None

    def gesund(self) -> bool:
        """Antwortet das eigene Asterisk?"""
        if self.demo:
            return True
        zeit, gut = self._gesund
        if time.monotonic() - zeit > 4:
            try:
                gut = bool(self.an.ami) and "uptime" in self.an.ami.command("core show uptime").lower()
            except Exception:  # noqa: BLE001
                gut = False
            self._gesund = (time.monotonic(), gut)
        return gut

    def stand(self, frisch: bool = False) -> tuple[str, dict]:
        """(Fingerabdruck von Einstellungen und Dateien, Dateiliste), höchstens alle 15 s neu"""
        with self.lock:
            if frisch or self._manifest is None or time.monotonic() - self._stand_zeit > 15:
                abdruck = db_abdruck(db_auszug(self.an.db.anlage()))
                self._manifest = self.dateien.liste()
                self._stand = hashlib.sha256((abdruck + json.dumps(self._manifest, sort_keys=True)).encode()).hexdigest()
                self._stand_zeit = time.monotonic()
            return self._stand, self._manifest

    def geaendert(self, frisch: bool = False) -> bool:
        """Gibt es hier etwas, das der andere Server noch nicht hat?"""
        basis = self.z.get("basis")
        return bool(basis) and self.stand(frisch)[0] != basis

    def _bereitschaft(self) -> dict:
        """Merker, wenn dieser Server in Bereitschaft geht: Was der andere nicht hat, ist „unverteilt“"""
        return {"unverteilt": True, "stand": ""} if self.geaendert(frisch=True) else {}

    def _uebernommen(self) -> dict:
        """Merker, wenn dieser Server aktiv wird: Ab jetzt zählt jede Änderung"""
        return {"basis": "?" if self.z.get("unverteilt") else self.stand(frisch=True)[0], "unverteilt": False}

    def status(self) -> dict:
        return {"rolle": self.rolle, "aktiv": bool(self.z.get("aktiv")), "gehalten": bool(self.z.get("gehalten")),
                "gesund": self.gesund(), "version": os.environ.get("IMAGE_TAG", "").strip(),
                "db": self.an.db.anlage().execute("PRAGMA user_version").fetchone()[0],
                "stand": self.stand()[0] if self.z.get("aktiv") or not self.gekoppelt else self.z.get("stand", ""),
                "geaendert": bool(self.z.get("aktiv")) and self.geaendert(), "info": self.eigen(),
                "gemeinsam": self.gemeinsam.anzeige() if self.gemeinsam and self.rolle == "zweit" else None}

    def namen(self) -> list[str]:
        """Kurze Namen für die Oberfläche: dieser Server, der andere"""
        infos = (self.eigen(), self.z.get("partner_info") or {})
        # „gw“ gibt es erst mit Zertifikat, „name“ ist der eingetragene Name des Servers
        name = [str(i.get("gw") or i.get("name") or "").split(".")[0] or str(i.get("host") or "") for i in infos]
        return [str(i.get("host") or "") for i in infos] if name[0] == name[1] else name

    def apps_alle(self, hier: list[dict]) -> list[dict] | None:
        """Anmeldungen der Geräte an beiden Servern, je Gerät der beste Stand. „server“: wo es angemeldet ist,
        „unbekannt“: Server, der gerade nicht antwortet oder die Anmeldungen noch nicht liefert. None ohne Kopplung."""
        if not self.gekoppelt:
            return None
        p = self.partner
        da = bool(p) and not self.partner_fehler and isinstance(p.get("apps"), list)
        name = self.namen()
        seiten = [(name[0], bool(self.z.get("aktiv")), hier), (name[1], bool(p.get("aktiv")), p["apps"] if da else [])]
        if self.rolle != "haupt":
            seiten.reverse()                  # auf beiden Servern gleich: erst der Hauptserver
        out: dict[str, dict] = {}
        for server, aktiv, apps in seiten:
            for a in apps:
                k, an = a["name"].lower(), a["state"] == "angemeldet"
                alt = out.get(k)
                orte = (alt["server"] if alt else []) + ([{"name": server, "aktiv": aktiv}] if an else [])
                if not alt or (an, a["time"]) > (alt["state"] == "angemeldet", alt["time"]):
                    alt = a
                out[k] = {**alt, "server": orte, "unbekannt": "" if da else name[1]}
        return sorted(out.values(), key=lambda a: a["name"].lower())

    def zustand_hier(self) -> dict:
        """Zustand dieses Servers für die Anzeige am anderen. Gesammelt wird nebenher: Asterisk und Kamailio können
        hängen, die Antwort auf „status“ (alle 5 s, entscheidet über das Umschalten) wartet nie darauf."""
        def sammeln():
            try:
                self._zustand, self._zustand_zeit = self.zustand(), time.monotonic()
            except Exception as e:  # noqa: BLE001
                print(f"Redundanz: Zustand für den anderen Server nicht lesbar ({type(e).__name__})", flush=True)
        jetzt = time.monotonic()
        with self.lock:
            if self.zustand and jetzt - self._zustand_zeit > 8 and not (self._zustand_faden and self._zustand_faden.is_alive()):
                self._zustand_faden = threading.Thread(target=sammeln, name="zustand", daemon=True)
                self._zustand_faden.start()
        return self._zustand if jetzt - self._zustand_zeit < ZUSTAND_GILT else {}

    def fremd(self, was: str):
        """Was der andere Server zuletzt gemeldet hat, sonst None: Leitungen, Minuten und die Tunnel der Proxys hat der
        aktive Server. Nur für die Anzeige, nie für Anrufwege."""
        if not self.gekoppelt or time.time() - self.partner_zeit > ZUSTAND_GILT:
            return None
        if not (self.passiv and self.partner.get("aktiv")):
            return None
        z = self.partner.get("zustand")
        return z.get(was) if isinstance(z, dict) else None

    def zustand_offen(self) -> bool:
        """Noch keine Antwort seit dem Start, oder der andere Server antwortet, aber (noch) ohne Zustand"""
        return not self.partner_zeit or time.time() - self.partner_zeit < ZUSTAND_GILT

    # ---------- Verbindung ----------

    def rufen(self, aktion: str, daten: dict | None = None, zeitlimit: float = 4) -> tuple[dict, bytes]:
        return _rufen(self.z["partner"], base64.b64decode(self.z["schluessel"]), aktion, daten, zeitlimit,
                      tls_namen(self.z.get("partner_info") or {}))

    def partner_web(self) -> str:
        """Adresse der Weboberfläche des anderen Servers für Links und das Banner: HTTPS, wenn er eine hat"""
        return web_adresse(self.z.get("partner_info") or {}, self.z.get("partner", ""))

    def zeuge_block(self) -> dict | None:
        """Für den Abruf des Proxys: abgeleiteter Schlüssel, nie der Kopplungsschlüssel selbst"""
        return {"schluessel": base64.b64encode(self._zeuge_key()).decode()} if self.gekoppelt and self.z.get("schluessel") else None

    def _zeuge_key(self) -> bytes:
        return hashlib.sha256(b"telrise-zeuge\0" + base64.b64decode(self.z["schluessel"])).digest()

    def zeuge_fragen(self, aktion: str) -> bool | None:
        """True: die Vergabe liegt bei diesem Server, False: beim anderen oder bei keinem, None: kein Proxy oder keine Antwort"""
        if self.demo or not self.z.get("schluessel"):
            return None
        try:
            import standort_proxy
            self.zeuge_adresse = standort_proxy.zeuge_adresse(self.an.db)
        except sqlite3.Error:
            pass                              # die Datenbank wird gerade ersetzt: letzte Adresse
        if not self.zeuge_adresse:
            return None
        vorher = time.monotonic()
        name = self.eigen()["gw"] or (self.z.get("partner_info") or {}).get("gw") or self.zeuge_adresse
        try:
            a = _zeuge_rufen(self.zeuge_adresse, name, self._zeuge_key(), self.rolle, aktion)
        except (OSError, ValueError, http.client.HTTPException):
            return None
        if not self.zeuge_da:
            self.merken(zeuge=self.zeuge_adresse)
            print(f"Redundanz: Proxy {self.zeuge_adresse} ist dritte Stelle", flush=True)
        self.zeuge_stand, self.zeuge_zeit = a, time.time()
        if a.get("halter") == self.rolle and aktion == "halten":
            self.bestaetigt = vorher
        return a.get("halter") == self.rolle

    def annehmen(self, aktion: str, koerper: bytes) -> bytes:
        """Anfrage des Partners prüfen und beantworten"""
        if not self.z.get("schluessel"):
            raise RedundanzFehler("Nicht gekoppelt.", 403)
        key, pfad = base64.b64decode(self.z["schluessel"]), (PFAD + aktion).encode()
        if not self.gekoppelt and (aktion != "koppeln" or time.time() > self.z.get("code_bis", 0)):
            raise RedundanzFehler("Nicht gekoppelt.", 403)
        try:
            kopf, _ = oeffnen(key, pfad, koerper)
        except (InvalidTag, ValueError):
            raise RedundanzFehler("Der Kopplungscode passt nicht.", 403)
        if abs(time.time() - kopf.get("t", 0)) > UHR:
            raise RedundanzFehler("Die Uhren der beiden Server gehen mehr als eine Minute auseinander.", 403)
        nonce, jetzt = koerper[:12], time.monotonic()
        with self.lock:
            self._nonces = {n: t for n, t in self._nonces.items() if jetzt - t < 2 * UHR + 10}
            if nonce in self._nonces:
                raise RedundanzFehler("Anfrage schon bearbeitet.", 403)
            self._nonces[nonce] = jetzt
        try:
            antwort = self._bearbeiten(aktion, kopf.get("d") or {})
        except RedundanzFehler as e:
            antwort = {"fehler": str(e)}
        roh = antwort.pop("_roh", b"")
        return versiegeln(key, pfad + nonce, antwort, roh)

    def _bearbeiten(self, aktion: str, d: dict) -> dict:
        if aktion == "koppeln":
            if self.rolle != "haupt" or self.gekoppelt:
                raise RedundanzFehler("Dieser Server wartet nicht auf eine Kopplung.")
            meins = self.status()
            if d.get("db") != meins["db"]:
                raise RedundanzFehler("Beide Server brauchen dieselbe Version. Erst aktualisieren: Tab Einstellungen, Dienste und Updates.")
            self.merken(gekoppelt=True, partner=adresse_pruefen(d.get("adresse")), partner_info=_info(d.get("info")),
                        aktiv=True, gehalten=False, code_bis=0, eigene=str(d.get("ziel") or "")[:60],
                        basis="?", unverteilt=False, stand="", zeuge="")
            self.start = self.gut = time.monotonic()
            print(f"Redundanz: Zweitserver {self.z['partner']} gekoppelt", flush=True)
            return {**self.status()}
        if aktion == "status":
            return {**self.status(), "apps": self.apps(), "zustand": self.zustand_hier(), "admin": self._admin()}
        if aktion == "wartung":
            try:
                return {"stand": self.wartung_stand()}
            except Exception:  # noqa: BLE001 – Agent nicht erreichbar
                raise RedundanzFehler("Der Dienste-Agent antwortet nicht.")
        if aktion == "db":
            stand, liste = self.stand(frisch=True)
            auszug = db_auszug(self.an.db.anlage())
            return {"stand": stand, "dateien": liste, "_roh": json.dumps(auszug).encode()}
        if aktion == "holen":                 # vor einer Übergabe: gleich abgleichen
            self._sofort = True
            return {}
        if aktion == "datei":
            p, ab = self.dateien.pfad(str(d.get("name"))), int(d.get("ab") or 0)
            try:
                with p.open("rb") as f:
                    f.seek(ab)
                    return {"_roh": f.read(STUECK)}
            except OSError:
                raise RedundanzFehler("Datei nicht gefunden.")
        if aktion == "uebernehmen":
            if not self.gesund():
                raise RedundanzFehler("Asterisk antwortet auf dem anderen Server nicht.")
            if d.get("geaendert") and d.get("stand") != self.z.get("stand") and d.get("db") == self.status()["db"]:
                self._sofort = True
                raise RedundanzFehler("Der andere Server hat die letzten Änderungen noch nicht. Bitte gleich noch einmal versuchen.")
            self.umschalten(True, "der andere Server gibt ab", gehalten=bool(d.get("gehalten")))
            return {"aktiv": True}
        if aktion == "abgeben":
            with self.umschaltsperre:
                if self.z.get("aktiv"):
                    self._uebergabe = True    # ab hier keine Änderung mehr, sonst ginge sie verloren
                    try:
                        # Ältere Fassungen schicken keinen Stand, bei verschiedenen Versionen geht kein Abgleich
                        gleich = d.get("stand") == self.stand(frisch=True)[0]
                        if "stand" in d and d.get("db") == self.status()["db"] and not gleich and self.geaendert():
                            raise RedundanzFehler("Auf dem anderen Server gibt es Änderungen, die erst übertragen werden.")
                        self.umschalten(False, "der andere Server übernimmt", gehalten=False, verteilt=gleich)
                    finally:
                        self._uebergabe = False
            return {"aktiv": False}
        if aktion == "entkoppeln":
            self._entkoppelt()
            return {}
        if aktion in self.aktionen:
            return self.aktionen[aktion](d)
        raise RedundanzFehler("Unbekannt.")

    # ---------- Kopplung ----------

    def code_erzeugen(self) -> str:
        if self.gekoppelt:
            raise RedundanzFehler("Es ist schon ein Server gekoppelt.", 409)
        if self.rolle == "getrennt":        # sonst meldete er die gespiegelten Leitungen neben dem alten Hauptserver an
            raise RedundanzFehler("Dieser Server ist getrennt. Erst „Allein weiter“ wählen.", 409)
        key = secrets.token_bytes(32)
        self.merken(rolle="haupt", gekoppelt=False, schluessel=base64.b64encode(key).decode(), code_bis=time.time() + CODE_GILT)
        return base64.urlsafe_b64encode(key).decode().rstrip("=")

    def koppeln(self, adresse: str, code: str, eigene: str) -> None:
        if self.gekoppelt:
            raise RedundanzFehler("Es ist schon ein Server gekoppelt.", 409)
        partner, key = adresse_pruefen(adresse), schluessel_aus(code)
        if partner == eigene or partner.split(":")[0] == self.an.host_ip and partner.split(":")[1] == eigene.split(":")[-1]:
            raise RedundanzFehler("Das ist die Adresse dieses Servers. Hier gehört die des Hauptservers hin.")
        sicherung = ""
        if self.agent:                        # vorher sichern: Gleich wird hier alles ersetzt
            try:
                sicherung = self.agent.aufruf("POST", "/sicherung", {}).get("auftrag", "")
            except Exception as e:  # noqa: BLE001
                raise RedundanzFehler(f"Die Sicherung vor dem Koppeln ist gescheitert: {e}")
        antwort, _ = _rufen(partner, key, "koppeln", {"adresse": eigene, "ziel": partner, "db": self.status()["db"], "info": {
            **self.eigen(), "web": f"http://{eigene}"}}, 15)
        self.merken(rolle="zweit", gekoppelt=True, partner=partner, schluessel=base64.b64encode(key).decode(), eigene=eigene,
                    partner_info=_info(antwort.get("info")), module_eigen={}, versuche={}, umgebung_da=[], aktiv=False, gehalten=False, stand="", abgleich=0, sicherung=sicherung,
                    basis="", unverteilt=False, zeuge="")
        self.start = self.gut = time.monotonic()
        self.partner, self.partner_zeit = antwort, time.time()
        self.anwenden(False)
        print(f"Redundanz: mit Hauptserver {partner} gekoppelt", flush=True)

    @property
    def zweiter(self) -> bool:
        """Gekoppelter Zweitserver: Eingerichtet wird nur am Hauptserver, hier gibt es keinen Assistenten"""
        return self.gekoppelt and self.rolle == "zweit"

    def eigene_adresse(self) -> str:
        return f"{self.an.host_ip}:{os.environ.get('WEB_PORT', '').strip() or 8080}"

    def befehl_pruefen(self) -> None:
        """Kopplung ohne Anmeldung: install.sh --hauptserver legt den Auftrag als root im Container ab (koppeln_befehl).
        Über das Netz geht das bewusst nicht, sonst könnte jeder im LAN einen frischen Server an sich ziehen."""
        datei = self.datei.with_name(BEFEHL)
        try:
            d = json.loads(datei.read_text(encoding="utf-8"))
            alt = time.time() - d["t"] > BEFEHL_WARTEN
        except FileNotFoundError:
            return
        except (OSError, ValueError, KeyError, TypeError):
            alt, d = True, {}
        datei.unlink(missing_ok=True)
        if alt:
            return
        try:
            self.koppeln(d.get("adresse"), str(d.get("code") or ""), self.eigene_adresse())
            antwort = {"ok": True}
        except Exception as e:  # noqa: BLE001 – der Grund gehört ins Terminal
            antwort = {"ok": False, "fehler": str(e) if isinstance(e, RedundanzFehler) else f"{type(e).__name__}: {e}"}
        antwort_datei = datei.with_name(BEFEHL_ANTWORT)
        _ablegen(antwort_datei, {**antwort, "id": d.get("id")})
        # Der erste Abgleich folgt sofort und startet telrise neu, das beendete auch koppeln_befehl im selben Container:
        # erst weiter, wenn das Ergebnis abgeholt ist
        ende = time.monotonic() + 5
        while antwort_datei.exists() and time.monotonic() < ende:
            time.sleep(0.2)
        time.sleep(1)

    def entkoppeln(self) -> str:
        """Beide Server behalten ihre Einstellungen. Der Zweitserver meldet die Leitungen danach nicht an."""
        warnung = ""
        try:
            self.rufen("entkoppeln")
        except RedundanzFehler as e:
            warnung = f"Der andere Server weiß davon noch nichts ({e}). Dort ebenfalls entkoppeln."
        self._entkoppelt()
        return warnung

    def _entkoppelt(self) -> None:
        rolle = self.rolle
        if rolle == "zweit":
            # Nicht löschen: Ohne Merker meldeten sich die gespiegelten Leitungen doppelt an
            self.merken(gekoppelt=False, rolle="getrennt", aktiv=False, schluessel="", partner="", partner_info={})
            self.partner, self.partner_fehler = {}, ""
        else:
            self.loeschen()
        print("Redundanz: Kopplung gelöst", flush=True)
        self.anwenden(rolle != "zweit")

    def allein(self) -> None:
        """Getrennter Zweitserver: Leitungen hier wieder selbst anmelden"""
        if self.rolle != "getrennt":
            raise RedundanzFehler("Dieser Server ist nicht getrennt.")
        self.loeschen()
        self.anwenden(True)

    @property
    def leitungen_aus(self) -> bool:
        return self.passiv or self.rolle == "getrennt"

    # ---------- Umschalten ----------

    def umschalten(self, aktiv: bool, grund: str, gehalten: bool | None = None, verteilt: bool = False,
                   sicher: bool = True) -> None:
        """verteilt: Der andere Server hat nachweislich alles von hier. sicher: Der andere ist nachweislich nicht aktiv."""
        with self.umschaltsperre:
            vorher = bool(self.z.get("aktiv"))
            if aktiv and not vorher:
                self.bestaetigt = time.monotonic() if sicher else -1e9
                self.beim_aktivieren()
            self.merken(aktiv=aktiv, seit=time.time(), **({} if gehalten is None else {"gehalten": gehalten}),
                        **(self._uebernommen() if aktiv and not vorher else {}))
            if vorher and not aktiv:          # erst jetzt: Änderungen sind schon gesperrt
                self.merken(**({"stand": self.stand()[0]} if verteilt else self._bereitschaft()))
            self.gut = time.monotonic()
            if vorher != aktiv:
                print(f"Redundanz: {'aktiv' if aktiv else 'in Bereitschaft'} ({grund})", flush=True)
                self.merken(grund=grund)
                # sofort, nicht erst im nächsten Takt: Sonst weist Kamailio hier noch Anmeldungen ab, und die gemeinsame
                # Adresse käme später
                for schritt in (self.partner_melden, self.adresse_melden) if aktiv else (self.adresse_melden,):
                    try:
                        schritt()
                    except OSError as e:
                        print(f"Redundanz: {type(e).__name__}: {e}", flush=True)
                self.anwenden(aktiv)
                if not aktiv:                 # Leitungen sind abgemeldet: Der andere muss die Frist nicht abwarten
                    self.zeuge_fragen("frei")

    def anwenden(self, aktiv: bool) -> None:
        """Leitungen an- oder abmelden; laufende Gespräche bleiben"""
        an = self.an
        try:
            ids = [l["id"] for l in an.daten().leitungen if l["anmelden"]]
        except (sqlite3.Error, OSError):
            ids = []
        def alle(befehl):
            for i in ids if an.ami else []:
                try:
                    an.ami.command(f"pjsip send {befehl} leitung-{i}")
                except OSError as e:
                    print(f"Redundanz: {befehl} Leitung {i}: {e}", flush=True)
        if not aktiv:
            alle("unregister")                # der Abschnitt registration muss dafür noch da sein
        an.schreiben()
        if f := getattr(an, "standort_proxy_schreiben", None):
            f()                               # Tunnel zu den Proxys aufbauen bzw. aufgeben (wg.sh, binnen 1 s)
        if aktiv:
            alle("register")

    def von_hand(self) -> None:
        """Jetzt umschalten; der Zustand bleibt, bis wieder von Hand umgeschaltet wird oder ein Server ausfällt"""
        zu_mir = not self.z.get("aktiv")
        zurueck = zu_mir == (self.rolle == "haupt")      # Ziel ist der Hauptserver: normaler Zustand
        if zu_mir:
            self.uebernehmen("von Hand", gehalten=not zurueck)
        else:
            self.abgeben("von Hand", gehalten=not zurueck)

    def abgeben(self, grund: str, gehalten: bool) -> None:
        self._partner_holen_lassen()
        with self.umschaltsperre:
            self.umschalten(False, grund, gehalten=gehalten)
            stand = self.stand()[0]
            try:
                a, _ = self.rufen("uebernehmen", {"gehalten": gehalten, "stand": stand, "geaendert": bool(self.z.get("unverteilt")),
                                                  "db": self.status()["db"]}, 20)
                if not a.get("aktiv"):
                    raise RedundanzFehler("Der andere Server hat nicht übernommen.")
                if self.z.get("unverteilt") and self._partner_stand == stand:
                    self.merken(unverteilt=False, stand=stand)
            except RedundanzFehler:
                self.umschalten(True, "der andere Server hat nicht übernommen", gehalten=False)
                raise

    def _partner_holen_lassen(self) -> None:
        """Vor einer Übergabe: Der andere Server holt die letzten Änderungen (startet dabei telrise neu), höchstens WARTEN s"""
        self._partner_stand = ""
        ende, gebeten = time.monotonic() + WARTEN, False
        while True:
            try:
                p, _ = self.rufen("status")
                self._partner_stand = p.get("stand") or ""
                if not self.geaendert(frisch=True) or self._partner_stand == self.stand()[0] or p.get("db") != self.status()["db"]:
                    return
                if not gebeten:
                    gebeten = True
                    try:
                        self.rufen("holen")
                    except NichtErreichbar:
                        raise
                    except RedundanzFehler:   # ältere Fassung: holt im eigenen Takt
                        pass
            except NichtErreichbar:
                pass                          # startet gerade neu
            if time.monotonic() > ende:
                raise RedundanzFehler("Der andere Server hat die letzten Änderungen noch nicht übernommen. Bitte gleich noch einmal versuchen.")
            time.sleep(1)

    def uebernehmen(self, grund: str, gehalten: bool = False) -> None:
        with self.umschaltsperre:
            if not self.gesund():
                raise RedundanzFehler("Asterisk antwortet auf diesem Server nicht.")
            try:
                self.rufen("abgeben", {"stand": self.z.get("stand", ""), "db": self.status()["db"]}, 20)
            except NichtErreichbar:
                raise
            except RedundanzFehler:
                self._sofort = True
                raise
            self.umschalten(True, grund, gehalten=gehalten)

    def vor_eingriff(self) -> None:
        """Vor Update, Zurück oder Einspielen auf diesem Server: Leitungen an den anderen geben, wenn er gesund ist"""
        self._eingriff = time.monotonic()     # jetzt keinen Abgleich beginnen, der telrise neu startet
        if self.gekoppelt and self.z.get("aktiv"):
            try:
                a, _ = self.rufen("status")
                if a.get("gesund"):
                    self.abgeben("Wartung", gehalten=False)
                    self.start = self._eingriff = time.monotonic()
            except RedundanzFehler as e:
                print(f"Redundanz: vor der Wartung nicht übergeben ({e})", flush=True)

    # ---------- Takt ----------

    def _start(self) -> None:
        """Beim Start den Partner kurz fragen: Ist er aktiv, bleibt dieser Server in Bereitschaft"""
        try:
            a, _ = self.rufen("status", zeitlimit=2)
        except RedundanzFehler:
            a = {}
        if a.get("aktiv") and a.get("gesund") and self.z.get("aktiv"):
            self.merken(aktiv=False, grund="nach dem Start: der andere Server ist aktiv", **self._bereitschaft())
        elif a and not a.get("aktiv"):
            self.bestaetigt = time.monotonic()
        elif not a and self.z.get("aktiv") and self.zeuge_fragen("halten") is False and self.zeuge_stand.get("halter"):
            self.merken(aktiv=False, grund="nach dem Start: Laut Proxy ist der andere Server aktiv", **self._bereitschaft())
        if a and not a.get("aktiv") and self.rolle == "haupt" and not self.z.get("aktiv"):
            self.merken(aktiv=True, gehalten=False, grund="nach dem Start: der andere Server ist nicht aktiv", **self._uebernommen())

    def _agent_frei(self) -> bool:
        if not self.agent:
            return True
        try:
            return not self.agent.aufruf("GET", "/status").get("auftrag")
        except Exception:  # noqa: BLE001
            return True

    def takt(self) -> None:
        if not self.gekoppelt:
            return
        jetzt = time.monotonic()
        try:
            p, _ = self.rufen("status")
            self.partner, self.partner_zeit, self.partner_fehler = p, time.time(), ""
            if p.get("info") and _info(p["info"]) != self.z.get("partner_info"):
                self.merken(partner_info=_info(p["info"]))
        except RedundanzFehler as e:
            p = {}
            self.partner_fehler = str(e)
            if not isinstance(e, NichtErreichbar):
                self.gut = jetzt              # er antwortet, versteht uns aber nicht: kein Ausfall
                if self.z.get("aktiv"):
                    self.zeuge_fragen("halten")
                return
        if not self.gekoppelt:
            return
        ich = self.gesund()
        self.gesund_seit = (self.gesund_seit or jetzt) if ich else None
        if p.get("aktiv") and p.get("gesund"):
            self.gut = jetzt
        if self.z.get("aktiv"):
            # Ohne eigenes Asterisk nicht erneuern: Dann soll der andere übernehmen
            vergabe = self.zeuge_fragen("halten" if ich else "stand")
            if p and not p.get("aktiv"):
                self.bestaetigt = jetzt
            if not p and vergabe is False and self.zeuge_stand.get("halter"):
                self.umschalten(False, "laut Proxy ist der andere Server aktiv", gehalten=False)
            elif p.get("aktiv") and p.get("gesund") and not ich:
                self.umschalten(False, "Asterisk antwortet hier nicht, der andere Server hat übernommen", gehalten=False)
            elif p.get("aktiv") and p.get("gesund"):
                # Beide aktiv (sie haben sich nicht gesehen): Es bleibt, wer Änderungen hat, sonst der Hauptserver
                ich_neu, er_neu = self.geaendert(frisch=True), bool(p.get("geaendert"))
                if ich_neu == er_neu and self.rolle == "zweit" or er_neu and not ich_neu:
                    self.umschalten(False, "beide Server waren aktiv", gehalten=False)
            elif p and p.get("stand") and self.z.get("basis") != p["stand"] == self.stand()[0]:
                self.merken(basis=p["stand"])
            return
        if ich and jetzt - self.gut > self._frist(p) and (self.rolle == "haupt" or self.z.get("abgleich")):
            sicher = True
            if not p and self.zeuge_da:       # ausgefallen oder nur von hier aus nicht zu sehen?
                vergabe = self.zeuge_fragen("halten")
                if vergabe is False or vergabe is None and jetzt - self.gut <= AUSFALL_WEB:
                    return
                sicher = bool(vergabe)
            self.umschalten(True, "der andere Server ist ausgefallen", gehalten=False, sicher=sicher)
            return
        if jetzt - self._zeuge_gefragt > 60:  # nur für die Oberfläche, und um einen neuen Proxy kennenzulernen
            self._zeuge_gefragt = jetzt
            self.zeuge_fragen("stand")
        if self.rolle == "haupt" and p.get("aktiv") and not self.z.get("gehalten") and ich \
                and jetzt - max(self.gesund_seit, self.start) > STABIL and self._aktuell(p) and self._agent_frei():
            self.uebernehmen("wieder bereit")
            return
        if p.get("aktiv"):
            self.admin_uebernehmen(p)
            self.abgleich_pruefen(p, jetzt)

    # ---------- Passwort des Administrators ----------
    # Kommt mit jeder Nachfrage mit, der volle Abgleich dauert eine Minute und geht nur bei gleicher Datenbankversion

    def _admin(self) -> dict:
        d = self.an.db.get("anmeldung", {})
        return {k: d[k] for k in ("hash", "pw_gen", "totp_gen") if d.get(k)} if d.get("hash") and self.z.get("aktiv") else {}

    def admin_uebernehmen(self, p: dict) -> None:
        """In Bereitschaft: Passwort des aktiven Servers. Der Hauptserver nimmt es wie den Abgleich nur, wenn drüben geändert wurde."""
        neu = p.pop("admin", None)
        if not isinstance(neu, dict) or not isinstance(neu.get("hash"), str) or not neu["hash"] \
                or self.rolle == "haupt" and not p.get("geaendert"):
            return
        if self.an.db.get("anmeldung", {}).get("hash") == neu["hash"] or not self._gesichert():
            return
        import auth
        import zugriff
        with zugriff.SPERRE:
            d = self.an.db.get("anmeldung", {})
            d["hash"] = neu["hash"]
            for k in ("pw_gen", "totp_gen"):      # beendet hier die Sitzungen mit dem alten Passwort
                d[k] = max(int(neu.get(k) or 0), int(d.get(k) or 0) + 1)
            self.an.db.put("anmeldung", d)
        for datei in (auth.EINMAL_DATEI, auth.LINK_DATEI):
            (self.datei.parent / datei).unlink(missing_ok=True)
        print("Redundanz: Passwort des Administrators vom aktiven Server übernommen", flush=True)

    def _aktuell(self, p: dict) -> bool:
        """Hauptserver: nichts mehr vom Zweitserver zu holen? Bei verschiedenen Versionen geht es nicht, dann gilt der Stand hier;
        der Zweitserver sichert seinen, bevor er ersetzt wird."""
        return not p.get("geaendert") or p.get("stand") == self.z.get("stand") or p.get("db") != self.status()["db"]

    def _frist(self, p: dict) -> float:
        if p:                                 # antwortet, ist aber nicht aktiv oder nicht gesund: der Hauptserver zuerst
            return AUSFALL + (0 if self.rolle == "haupt" or p.get("aktiv") else AUSFALL)
        try:
            host = self.z["partner"].split(":")[0]
            with socket.create_connection((host, int((self.z.get("partner_info") or {}).get("port") or 5062)), 1.5):
                return AUSFALL_WEB
        except OSError:
            return AUSFALL

    def partner_melden(self) -> None:
        """Adresse und Schlüssel des anderen Servers für Kamailio: Anrufe klingeln auch an Geräten, die nur dort
        angemeldet sind. Leer ohne Kopplung und wenn er 30 s nicht antwortet (sonst wartete jeder Anruf auf ihn).
        In Bereitschaft, solange der andere aktiv und gesund ist: "@b" (Cisco-Telefone noch nicht zurückwechseln lassen)
        und nach SCHICKEN_NACH "@z <gerät>" (dorthin zurückschicken). Ein Gigaset, das beide Server abweisen, gibt für Minuten auf."""
        text = ""
        if self.gekoppelt and self.z.get("schluessel") and time.time() - self.partner_zeit < 30:
            ip = socket.gethostbyname(self.z["partner"].split(":")[0])
            key = hashlib.sha256(b"telrise-partner-sip\0" + base64.b64decode(self.z["schluessel"])).hexdigest()
            text = f"{ip} {key}\n"
            if self.anderer_dient:
                text += "@b\n"
                if time.time() - (self.z.get("seit") or 0) >= SCHICKEN_NACH:
                    text += "".join(f"@z {n}\n" for n in sorted(self.nur_ein_server()))
        datei = self.partner_datei
        if (datei.read_text() if datei.exists() else "") == text:
            return
        tmp = datei.with_suffix(".tmp")
        tmp.unlink(missing_ok=True)
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
            f.write(text)
        tmp.replace(datei)

    def adresse_melden(self) -> None:
        """Gemeinsame Adresse: hier, solange dieser Server die Leitungen hat (auch entkoppelt, dann nur der frühere Hauptserver)"""
        gemeinsame_adresse.melden(self.an.db, self.adresse_datei, bool(self.z.get("aktiv")) if self.gekoppelt else self.rolle == "haupt")

    def domains_melden(self) -> None:
        """Andere Domains beim Partner: Kamailio kennt sie über sip-aliases"""
        neu = self.partner_domains()
        f = self.adressen_neu()
        if f and neu != self._domains:
            f()
            self._domains = neu

    def schleife(self) -> None:
        while True:
            for schritt in (self.befehl_pruefen, self.takt, self.partner_melden, self.adresse_melden, self.domains_melden):
                try:
                    schritt()
                except Exception as e:  # noqa: BLE001
                    print(f"Redundanz: {type(e).__name__}: {e}", flush=True)
            time.sleep(TAKT)

    # ---------- Abgleich (nur am Server in Bereitschaft) ----------

    def abgleich_pruefen(self, p: dict, jetzt: float) -> None:
        sofort = self._sofort
        stand = p.get("stand") or ""
        if p.get("db") != self.status()["db"]:
            self.merken_fehler("Die Server laufen mit verschiedenen Versionen. Bis beide gleich sind, wird nicht abgeglichen.")
            return
        # Der Hauptserver holt nur, was am Zweitserver geändert wurde; sonst behält er seinen Stand und übernimmt wieder
        if not stand or stand == self.z.get("stand") or (self.rolle == "haupt" and not p.get("geaendert") and not sofort):
            self._sofort = False
            self.merken_fehler("")
            return
        if stand != self._neu[0]:
            self._neu = (stand, jetzt)
        if not sofort and self.z.get("stand") and (jetzt - self._neu[1] < RUHE or jetzt - self._abgleich_versuch < ABGLEICH
                                                   or time.time() - self.z.get("abgleich", 0) < ABGLEICH):
            return
        if not sofort and not self.z.get("stand") and jetzt - self._abgleich_versuch < 20:
            return
        if jetzt - self._eingriff < 60 or self.beschaeftigt() or not self._gesichert() or not self._agent_frei():
            return
        self._sofort = False
        self._abgleich_versuch = jetzt
        self.abgleichen()

    def merken_fehler(self, text: str) -> None:
        if self.z.get("fehler", "") != text:
            self.merken(fehler=text)

    def _gesichert(self) -> bool:
        """Sicherung von vor dem Koppeln fertig? Erst danach wird etwas ersetzt. Ebenso, wenn es hier Änderungen gibt,
        die der andere Server nie bekommen hat."""
        if self.z.get("unverteilt") and self.agent:
            try:
                self.merken(sicherung=self.agent.aufruf("POST", "/sicherung", {})["auftrag"], unverteilt=False)
                print("Redundanz: Änderungen dieses Servers fehlen dem anderen, sie werden vor dem Abgleich gesichert", flush=True)
            except Exception as e:  # noqa: BLE001
                self.merken_fehler(f"Sicherung vor dem Abgleich: {e}")
                return False
        aid = self.z.get("sicherung")
        if not aid or not self.agent:
            return True
        try:
            a = self.agent.aufruf("GET", f"/auftrag/{aid}")
        except Exception as e:  # noqa: BLE001
            self.merken_fehler(f"Sicherung vor dem Abgleich: {e}")
            return False
        if a.get("zustand") == "fertig":
            self.merken(sicherung="")
            return True
        if a.get("zustand") == "fehler":
            self.merken_fehler(f"Die Sicherung vor dem Abgleich ist gescheitert: {a.get('meldung')}")
            if time.monotonic() - self._sicherung_versuch > 120:       # von selbst noch einmal
                self._sicherung_versuch = time.monotonic()
                try:
                    self.merken(sicherung=self.agent.aufruf("POST", "/sicherung", {})["auftrag"])
                except Exception as e:  # noqa: BLE001
                    print(f"Redundanz: neue Sicherung nicht angenommen: {e}", flush=True)
        else:
            self.laeuft = "Sicherung der bisherigen Einstellungen"
        return False

    def abgleichen(self) -> None:
        self.laeuft = "Einstellungen und Telefondateien werden geholt"
        try:
            kopf, roh = self.rufen("db", zeitlimit=60)
            auszug, soll = json.loads(roh), kopf["dateien"]
            ist = self.dateien.liste()
            holen = [n for n, x in soll.items() if ist.get(n) != x]
            fertig: list[tuple[Path, Path]] = []
            try:
                for i, n in enumerate(holen, 1):
                    self.laeuft = f"Datei {i} von {len(holen)} wird geholt"
                    ziel = self.dateien.pfad(n)
                    ziel.parent.mkdir(parents=True, exist_ok=True)
                    tmp = ziel.with_name(ziel.name + ".redundanz")
                    fertig.append((tmp, ziel))
                    self._holen(n, soll[n], tmp)
                c = self.an.db.anlage()
                with self.an.lock:
                    db_ersetzen(c, auszug)
                    for tmp, ziel in fertig:
                        tmp.replace(ziel)
                    fertig = []
                    for n in ist.keys() - soll.keys():
                        if n != "datei/schluessel":
                            self.dateien.pfad(n).unlink(missing_ok=True)
                    self.merken(stand=kopf["stand"], abgleich=time.time(), fehler="", unverteilt=False)
            finally:
                for tmp, _ in fertig:
                    tmp.unlink(missing_ok=True)
            print(f"Redundanz: Einstellungen übernommen ({len(holen)} Dateien), telrise startet neu", flush=True)
            self.neustart()
        except (RedundanzFehler, OSError, sqlite3.Error, ValueError, KeyError) as e:
            self.merken_fehler(f"Abgleich gescheitert: {e}")
            print(f"Redundanz: Abgleich gescheitert: {type(e).__name__}: {e}", flush=True)
        finally:
            self.laeuft = ""

    def _holen(self, name: str, soll: list, tmp: Path) -> None:
        tmp.unlink(missing_ok=True)
        geheim = name.startswith(("datei/", "apns/", "fcm/"))
        rechte = 0o600 if geheim and name not in ("datei/aufzeichnung", "datei/konferenzen") else 0o644
        h, ab = hashlib.sha256(), 0
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, rechte), "wb") as f:
            while ab < soll[0]:
                _, roh = self.rufen("datei", {"name": name, "ab": ab}, 60)
                if not roh:
                    break
                f.write(roh)
                h.update(roh)
                ab += len(roh)
        if [ab, h.hexdigest()] != list(soll):
            raise RedundanzFehler(f"{name} hat sich beim Übertragen geändert")


def _info(d) -> dict:
    d = d if isinstance(d, dict) else {}
    return {k: (d.get(k) if isinstance(d.get(k), (int, bool)) else str(d.get(k) or "")[:200])
            for k in ("host", "domain", "web", "public_url", "port", "mail", "gw", "name", "sip_domain", "zert_fehlt")}


_OHNE_PROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))
ZUSTAND_GILT = 90                  # s, so lange zählt der gemeldete Zustand (überbrückt einen Neustart von telrise)
HTTPS_PAUSE = (30, 600)            # nach gescheitertem HTTPS so lange nur HTTP, jedes Mal doppelt so lange bis zum Höchstwert
_https_aus: dict[str, float] = {}
_https_pause: dict[str, float] = {}


def _privat(adresse) -> bool:
    try:
        ip = ipaddress.ip_address(str(adresse or ""))
    except ValueError:
        return False
    return ip.is_private and not ip.is_loopback


def web_adresse(info: dict, adresse: str) -> str:
    """https://<Name aus TELRISE_PUBLIC_URL>, sonst https://<SIP_GW_NAME> (gesetzt erst mit Zertifikat),
    sonst http://<IP:WEB_PORT> (Ersteinrichtung, kein Zertifikat)"""
    url = str(info.get("public_url") or "").strip().rstrip("/")
    if url.startswith("https://"):
        return url
    if str(info.get("gw") or "").strip():
        return f"https://{str(info['gw']).strip()}"
    return f"http://{adresse}" if adresse else ""


def tls_namen(info: dict) -> list[str]:
    """Namen, unter denen Traefik des Partners ein Zertifikat hat (SNI), in dieser Reihenfolge"""
    namen = [str(info.get("gw") or "").strip()]
    url = str(info.get("public_url") or "").strip()
    if url.startswith("https://"):
        namen.append(urllib.parse.urlsplit(url).hostname or "")
    return [n for i, n in enumerate(namen) if n and n not in namen[:i]]


def _https_post(ip: str, name: str, pfad: str, koerper: bytes, zeitlimit: float) -> bytes:
    """POST an Traefik des Partners: verbinden mit der IP (der Name kann im eigenen Netz zum Proxy zeigen),
    Zertifikat auf den Namen geprüft"""
    ctx = ssl.create_default_context()
    c = http.client.HTTPSConnection(name, 443, timeout=zeitlimit, context=ctx)
    try:
        c.sock = ctx.wrap_socket(socket.create_connection((ip, 443), zeitlimit), server_hostname=name)
        c.request("POST", pfad, koerper, {"Content-Type": "application/octet-stream", "Host": name})
        r = c.getresponse()
        roh = r.read()
        if r.status != 200:
            raise urllib.error.HTTPError(f"https://{name}{pfad}", r.status, r.reason, r.headers, io.BytesIO(roh))
        return roh
    finally:
        c.close()


def _rufen(partner: str, key: bytes, aktion: str, daten: dict | None, zeitlimit: float,
           namen: list[str] | None = None) -> tuple[dict, bytes]:
    pfad = PFAD + aktion
    koerper = versiegeln(key, pfad.encode(), {"t": time.time(), "d": daten or {}})
    ip = partner.split(":")[0]
    roh = None
    if namen and time.monotonic() >= _https_aus.get(partner, 0):
        for name in namen:
            try:
                roh = _https_post(ip, name, pfad, koerper, zeitlimit)
                break
            except urllib.error.HTTPError as e:
                if e.code < 500 and e.code not in (403, 404, 429):   # Antwort von telrise: gilt
                    roh = e
                    break
            except (TimeoutError, socket.timeout):
                # Server antwortet gar nicht: kein zweiter Versuch über HTTP (sonst dauerte das Erkennen
                # eines Ausfalls doppelt so lange); Traefik weg ergäbe „Verbindung abgelehnt“
                raise NichtErreichbar("Der andere Server ist nicht erreichbar.")
            except (OSError, ssl.SSLError, http.client.HTTPException):
                pass
        if roh is None:
            if partner not in _https_aus:
                print(f"Redundanz: HTTPS zu {ip} ({', '.join(namen)}) gescheitert, vorerst über HTTP (Inhalt verschlüsselt)",
                      flush=True)
            pause = _https_pause.get(partner, HTTPS_PAUSE[0])
            _https_aus[partner], _https_pause[partner] = time.monotonic() + pause, min(pause * 2, HTTPS_PAUSE[1])
        elif _https_aus.pop(partner, None):
            _https_pause.pop(partner, None)
            print(f"Redundanz: Verbindung zu {ip} wieder über HTTPS", flush=True)
    req = urllib.request.Request(f"http://{partner}{pfad}", data=koerper, method="POST",
                                 headers={"Content-Type": "application/octet-stream"})
    try:
        if isinstance(roh, urllib.error.HTTPError):
            raise roh
        if roh is None:
            with _OHNE_PROXY.open(req, timeout=zeitlimit) as r:
                roh = r.read()
        kopf, roh = oeffnen(key, pfad.encode() + koerper[:12], roh)
    except urllib.error.HTTPError as e:
        try:
            text = json.loads(e.read()).get("error")
        except (ValueError, AttributeError, OSError):
            text = ""
        if e.code >= 500:                     # telrise startet gerade oder ist kaputt
            raise NichtErreichbar(f"Der andere Server antwortet mit einem Fehler (HTTP {e.code}).")
        raise RedundanzFehler(text or f"Der andere Server lehnt ab (HTTP {e.code}).")
    except (OSError, urllib.error.URLError):
        raise NichtErreichbar("Der andere Server ist nicht erreichbar.")
    except (InvalidTag, ValueError):
        raise RedundanzFehler("Die Antwort des anderen Servers ist unlesbar.")
    if kopf.get("fehler"):
        raise RedundanzFehler(str(kopf["fehler"]))
    return kopf, roh


def _zeuge_rufen(adresse: str, name: str, key: bytes, wer: str, aktion: str, port: int = 443, zeitlimit: float = 3) -> dict:
    """Dritte Stelle am Proxy fragen (rand_zeuge.py). Immer an die Adresse des Proxys: Der Name kann im eigenen Netz
    woandershin zeigen. Das Zertifikat wird nicht geprüft (ein abgelaufenes darf die Redundanz nicht lahmlegen):
    Echtheit und Frische sichern HMAC und Nonce in beiden Richtungen, vertraulich ist nichts daran."""
    nonce = secrets.token_hex(16)
    koerper = json.dumps({"t": time.time(), "nonce": nonce, "wer": wer, "aktion": aktion}).encode()
    ctx = ssl.create_default_context()
    ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
    c = http.client.HTTPSConnection(name, port, timeout=zeitlimit, context=ctx)
    try:
        c.sock = ctx.wrap_socket(socket.create_connection((adresse, port), zeitlimit), server_hostname=name)
        c.request("POST", ZEUGE_PFAD, koerper, {"Content-Type": "application/json",
                                              "X-Telrise-Mac": hmac.new(key, b"anfrage" + koerper, hashlib.sha256).hexdigest()})
        r = c.getresponse()
        roh = r.read(2000)
        soll = hmac.new(key, b"antwort" + nonce.encode() + roh, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(soll.encode(), (r.getheader("X-Telrise-Mac") or "").encode("utf-8", "replace")):
            raise ValueError("keine gültige Antwort")
        return json.loads(roh)
    finally:
        c.close()


EINGRIFFE = ("/api/dienste/update", "/api/dienste/zurueck", "/api/dienste/einspielen")


def register(app, an, red: Redundanz) -> None:
    import auth
    app.config["REDUNDANZ"] = red

    def apps() -> list[dict]:
        agent = app.config.get("SHAREDLINE_AGENT", lambda: None)()
        return agent.app_status() if agent else []

    red.apps = apps
    red.nur_ein_server = lambda: app.config.get("NUR_EIN_SERVER", list)()
    red.adressen_neu = lambda: app.config.get("SIP_ALIASES")

    @app.errorhandler(RedundanzFehler)
    def fehler(e):
        return jsonify(ok=False, error=str(e)), e.status

    @app.post(PFAD + "<aktion>")
    def redundanz_partner(aktion):
        # über Traefik (HTTPS) nur aus dem eigenen Netz, nie über den Rand-Proxy
        if request.environ.get(auth.UEBER_RAND) or (request.environ.get(auth.UEBER_TRAEFIK)
                                                    and not _privat(request.remote_addr)):
            return jsonify(ok=False, error="Nur im eigenen Netz."), 403
        return Response(red.annehmen(aktion, request.get_data(cache=False)), mimetype="application/octet-stream")

    @app.before_request
    def redundanz_wartung():
        if request.method == "POST" and request.path in EINGRIFFE and red.gekoppelt \
                and (request.get_json(silent=True) or request.path.endswith("zurueck")):
            red.vor_eingriff()

    def reservierung_annehmen(d: dict) -> dict:
        """Vom Server in Bereitschaft weitergereicht: wie eine eigene Anfrage behandeln"""
        methode, pfad = str(d.get("methode")), str(d.get("pfad"))
        if red.gesperrt:                      # auch gegen Hin und Her, wenn gerade keiner aktiv ist
            raise RedundanzFehler("Gerade wechselt der aktive Server. Bitte gleich noch einmal versuchen.")
        if methode not in ("GET", "POST", "PUT") or not WEITER.fullmatch(pfad):
            raise RedundanzFehler("Unbekannt.")
        kopf = d.get("kopf") if isinstance(d.get("kopf"), dict) else {}
        umgebung = EnvironBuilder(path=pfad, method=methode, query_string=str(d.get("frage") or ""), data=str(d.get("daten") or "").encode(),
                                  content_type="application/json", headers={k: str(kopf[k]) for k in WEITER_KOPF if kopf.get(k)}).get_environ()
        umgebung["REMOTE_ADDR"] = request.remote_addr or ""
        with app.request_context(umgebung):
            a = app.full_dispatch_request()
            return {"status": a.status_code, "_roh": a.get_data()}

    red.aktionen["reservierung"] = reservierung_annehmen

    @app.before_request
    def redundanz_reservierung():
        if not red.passiv or not WEITER.fullmatch(request.path) or request.method not in ("GET", "POST", "PUT") \
                or request.method == "GET" and not request.path.endswith("/moderatoren"):      # Räume kennt jeder Server selbst
            return None
        if (request.content_length or 0) > WEITER_MAX:
            return jsonify(ok=False, error="Die Anfrage ist zu groß."), 413
        try:
            kopf, roh = red.rufen("reservierung", {
                "methode": request.method, "pfad": request.path, "frage": request.query_string.decode("latin-1"),
                "daten": request.get_data(as_text=True), "kopf": {k: request.headers.get(k, "") for k in WEITER_KOPF}}, zeitlimit=9)
        except RedundanzFehler as e:
            text = "Der aktive Server braucht dieselbe Version wie dieser." if str(e) == "Unbekannt." else str(e)
            return jsonify(ok=False, error=text), 409
        return Response(roh, status=int(kopf.get("status") or 502), mimetype="application/json")

    @app.before_request
    def redundanz_sperre():
        if red.sperre_anfrage(request.method, request.path):
            return jsonify(ok=False, error=red.sperrtext()), 409

    an.db.sperre = red.sperre_db

    def eigene() -> str:
        host = request.host
        return host if an.host_ip and host.split(":")[0] == an.host_ip and ":" in host else \
            red.eigene_adresse()

    def adresse_stand() -> dict:
        a, n = gemeinsame_adresse.ip(an.db), gemeinsame_adresse.name(an.db)
        hier = a and not red.passiv
        return {"ip": a, "name": n, "hier": bool(hier), "stand": gemeinsame_adresse.stand() if hier else "",
                "aenderbar": red.rolle == "haupt" and not red.passiv,
                "dns": bool(n) and servername.zeigt_hierher(n, a), "zertifikat": bool(n) and gemeinsame_adresse.im_zertifikat(n)}

    @app.put("/api/redundanz/adresse")
    def redundanz_adresse():
        """{"ip": freie IPv4-Adresse im Netz beider Server, leer = aus; "name": eigener Name dafür, darf leer sein}"""
        if red.rolle != "haupt" or red.passiv:
            raise RedundanzFehler("Die gemeinsame Adresse stellt man am Hauptserver ein, solange er aktiv ist.", 409)
        d = request.get_json(silent=True) or {}
        info = red.z.get("partner_info") or {}
        if str(d.get("ip") or "").strip() and not red.gekoppelt:
            raise RedundanzFehler("Nicht gekoppelt.", 409)
        try:
            neu = gemeinsame_adresse.pruefen(d, [an.host_ip, str(info.get("host") or ""), red.z.get("partner", "").split(":")[0]],
                                             [red.eigen()["gw"], str(info.get("gw") or ""), servername.eigener(an.db)])
        except gemeinsame_adresse.AdresseFehler as e:
            raise RedundanzFehler(str(e), 400)
        alt = gemeinsame_adresse.name(an.db)
        an.db.put(gemeinsame_adresse.DOKUMENT, neu)
        red.adresse_melden()
        print(f"Gemeinsame Adresse: {neu.get('ip') or 'aus'}{' (' + neu['name'] + ')' if neu.get('name') else ''}", flush=True)
        # Name ins Zertifikat; das des Zweitservers folgt von selbst (zweitserver.py)
        a, n = app.config.get("ACME"), neu.get("name", "")
        if a and (n or alt):
            s = a["settings"]()
            z = gemeinsame_adresse.zertifikat_namen(s, alt, n)
            if z["domains"] != s.get("domains"):
                a["save"](z)
            if n and n in z["domains"] and z.get("email") and not gemeinsame_adresse.im_zertifikat(n):
                a["start"](False, "ausstellen")
        if (c := app.config.get("CISCO_DATEIEN_NEU")):      # Telefone mit VPN nennen sie als Server
            c()
        return jsonify(ok=True)

    @app.get("/api/redundanz")
    def redundanz_stand():
        p, hier = red.partner, os.environ.get("IMAGE_TAG", "").strip()
        dort = str(p.get("version") or "") if p else ""
        info, ich = red.z.get("partner_info") or {}, red.eigen()
        return jsonify(ok=True, name=ich["name"] or an.host_ip,
                       partner_name=str(info.get("name") or info.get("gw") or red.z.get("partner", "").split(":")[0]),
                       # None: der andere hat noch kein Zertifikat
                       https=red.z.get("partner") not in _https_aus if red.gekoppelt and tls_namen(info) else None,
                       rolle=red.rolle, gekoppelt=red.gekoppelt, eigene=eigene(), aktiv=bool(red.z.get("aktiv")),
                       gehalten=bool(red.z.get("gehalten")), gesund=red.gesund(), partner=red.z.get("partner", ""), partner_web=red.partner_web(),
                       partner_da=bool(p) and not red.partner_fehler, partner_fehler=red.partner_fehler,
                       partner_gesund=bool(p.get("gesund")), partner_aktiv=bool(p.get("aktiv")),
                       partner_zeit=red.partner_zeit, partner_mail=bool((p.get("info") or {}).get("mail")),
                       partner_zert_fehlt=str((p.get("info") or {}).get("zert_fehlt") or ""),
                       mail=red.eigen()["mail"], gleiche_version=not p or dort == hier,
                       versionen=red.gemeinsam.versionen(hier, dort) if red.gemeinsam and hier and dort and dort != hier else None,
                       code_bis=red.z.get("code_bis", 0) if not red.gekoppelt else 0, seit=red.z.get("seit", 0),
                       grund=red.z.get("grund", ""), fehler=red.z.get("fehler", ""), abgleich=red.z.get("abgleich", 0),
                       zeuge=red.zeuge_adresse if red.zeuge_da else "", zeuge_da=time.time() - red.zeuge_zeit < 130,
                       zeuge_halter=red.zeuge_stand.get("halter", ""), unbestaetigt=red.unbestaetigt, proxy=red.zeuge_adresse,
                       proxys=[{"name": z[0], "fest": not z[1]} for z in an.db.anlage().execute(      # fest: baut den Tunnel selbst zum Hauptserver auf
                           "SELECT name, proxy_adresse FROM standort WHERE proxy = 1 ORDER BY id")] if red.gekoppelt else [],
                       adresse=adresse_stand() if red.gekoppelt or gemeinsame_adresse.ip(an.db) else None,
                       gemeinsam=(p.get("gemeinsam") if red.rolle == "haupt" else red.gemeinsam and red.gemeinsam.anzeige()) or None,
                       zert_name_fehlt=red.rolle == "haupt" and bool(red.gemeinsam) and bool(p) and not (p.get("info") or {}).get("gw")
                       and not (p.get("gemeinsam") or {}).get("zertifikat_offen")      # Name steht dort schon, es wird noch ausgestellt
                       and bool(red.eigen()["gw"]) and not (an.db.get("telrise-acme", {}) or {}).get("zweit"),
                       laeuft=red.laeuft, **{k: x.anzeige() if (x := getattr(red, k)) else None for k in ("voicemail", "chat", "ablage")}, server=[s["host"] for s in red.server()],
                       abgeglichen=bool(p) and (not red.geaendert() if red.z.get("aktiv") else
                                                red.z.get("stand") == p.get("stand") or red.rolle == "haupt" and not p.get("geaendert")))

    @app.post("/api/redundanz/code")
    def redundanz_code():
        import standort_proxy
        code, adresse = red.code_erzeugen(), eigene()
        if adresse.startswith(f"{an.host_ip}:"):
            adresse = servername.adresse(an.db, an.host_ip) + adresse[len(an.host_ip):]
        url = standort_proxy.INSTALL_URL.format(tag=os.environ.get("IMAGE_TAG", "").strip() or "main")
        return jsonify(ok=True, code=code, adresse=adresse, schluessel=f"{adresse}/{code}", gilt=CODE_GILT,
                       befehl=f"curl -fsSL {url} | sudo bash -s -- --hauptserver {adresse} --code {code}")

    @app.post("/api/redundanz/koppeln")
    def redundanz_koppeln():
        d = request.get_json(silent=True) or {}
        adresse, code = d.get("adresse"), str(d.get("code") or "")
        if d.get("schluessel"):
            adresse, code = schluessel_teilen(str(d["schluessel"]))
        red.koppeln(adresse, code, eigene())
        return jsonify(ok=True)

    @app.post("/api/redundanz/entkoppeln")
    def redundanz_entkoppeln():
        if not red.gekoppelt:
            red.loeschen()                    # offener Code
            return jsonify(ok=True, warnung="")
        return jsonify(ok=True, warnung=red.entkoppeln())

    @app.post("/api/redundanz/allein")
    def redundanz_allein():
        red.allein()
        return jsonify(ok=True)

    @app.post("/api/redundanz/umschalten")
    def redundanz_umschalten():
        if not red.gekoppelt:
            raise RedundanzFehler("Nicht gekoppelt.", 409)
        red.von_hand()
        return jsonify(ok=True)

    @app.post("/api/redundanz/abgleichen")
    def redundanz_abgleichen():
        if not red.passiv:
            raise RedundanzFehler("Abgleichen geht nur am Server in Bereitschaft.", 409)
        red.merken(stand="")                  # der nächste Takt holt alles neu
        red._sofort = True
        return jsonify(ok=True)


def starten(red: Redundanz) -> None:
    if not red.demo:
        threading.Thread(target=red.schleife, name="redundanz", daemon=True).start()


if __name__ == "__main__":                    # install.sh: python redundanz.py --koppeln <sprache>, Adresse und Code auf stdin
    import sys
    if sys.argv[1:2] == ["--koppeln"]:
        import sprachen
        zeilen = [z.strip() for z in sys.stdin.read().splitlines()] + ["", ""]
        grund = koppeln_befehl(Path(os.environ.get("VM_CONFIG_DIR", "/data/asterisk")), zeilen[0], zeilen[1])
        print(sprachen.text((sys.argv[2:] or ["de"])[0], grund) if grund else "gekoppelt")
        sys.exit(1 if grund else 0)
