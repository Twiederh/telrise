#!/usr/bin/env python3
"""Dienste-Agent der Installation (Entwurf 2026-12-16-installation-design.md, §4.4).

Einziger Prozess mit Zugriff auf Docker. HTTP auf Port 9095 im internen Netz, jede Anfrage mit
`Authorization: Bearer <AGENT_TOKEN>`. Nur diese Aufrufe:

  GET  /status                  Version, neuere Version, Dienste, Module, freier Platz
  GET  /protokoll/<dienst>?zeilen=n   letzte n (≤ 2000) Zeilen
  POST /neustart/<dienst>       docker compose restart <dienst>
  PUT  /module {"an": [...]}    COMPOSE_PROFILES setzen, up -d --remove-orphans
  GET  /umgebung                Werte der Schlüssel aus UMGEBUNG_ERLAUBT (Kennwort nur als „gesetzt“)
  PUT  /umgebung {k: v}         geprüft (umgebung_pruefen); geändert: Auftrag (up -d, gesund, sonst zurück)
  PUT  /support {"an": bool}     Dienst support (Tunnel zum Support-Server) neu erzeugen bzw. entfernen
  GET  /versionen[?frisch=1]    Commits des Branches (UPDATE_BRANCH, Standard main) mit allen Images (≤ 20), 10 min zwischengespeichert
  POST /update {"version": sha} Auftrag (Antwort sofort): main und Images prüfen, Sicherung, Compose-Datei,
                                IMAGE_TAG, pull, up -d, /healthz; sonst zurück. Läuft schon Update/Zurück: 409
  POST /zurueck                 Auftrag: vorige Version samt Sicherung von vor dem Update einspielen
  GET  /sicherungen, POST /sicherung
  GET  /auftrag/<id>
  GET/PUT /wartung, POST /wartung/pruefen   Zeitfenster für Sicherung auf SMB und automatische Updates (wartung.py)

Dienste und Module stehen als feste Listen hier, alles andere ergibt 400. `docker` läuft nur mit Argumentlisten.
Lange Aufträge (Update, Zurück, Sicherung) laufen nacheinander in einem Arbeits-Thread; ihr Stand liegt in
<ziel>/agent/auftraege.json. Alle Außenwirkungen gehen über die Aufrufbaren `docker`, `github`, `registry`
(und `gesund`), damit die Tests ohne Docker und Netz auskommen (tests/test_agent.py).

Selbst-Update: Der Agent bringt erst alle anderen Dienste auf die neue Version und startet dann einen kurzlebigen
Container des neuen Images (`agent.py --nachfolger`), der nach 3 s `up -d agent` ausführt.
"""
import argparse
import hmac
import ipaddress
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import tarfile
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zlib
from datetime import datetime, timedelta

import sicherung_krypto
from http import HTTPStatus
from pathlib import Path
from socketserver import ThreadingMixIn
from wsgiref.util import FileWrapper
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer, make_server

DIENSTE = ("web", "asterisk", "kamailio", "rtpengine", "relay", "wg", "sprache", "recorder", "whisper", "cisco", "cisco-vpn", "ki-agent", "konferenz", "support", "traefik", "agent")
MODULE = {"sprache": "sprache", "aufzeichnung": "recorder", "abschrift": "whisper", "cisco": "cisco", "cisco-vpn": "cisco-vpn", "ki": "ki-agent", "videokonferenz": "konferenz"}
WHISPER_URL = "http://whisper:9000"      # in die .env, solange das Modul abschrift an ist
UMGEBUNG_ERLAUBT = ("SIP_DOMAIN", "TELRISE_PUBLIC_URL", "SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_PASSWORD",
                    "SMTP_FROM", "WHISPER_URL", "SIP_GW_NAME", "SIP_PUBLIC_DOMAIN", "VERWALTUNG_NETZE",
                    "HOST_IP", "WEB_PORT", "SIP_PUBLIC_IP", "PUSH_ZENTRALE_URL", "KAMAILIO_LOG_LEVEL",
                    "VM_WHISPER_MODEL", "STANDORTE", "WG_NETZ", "UPDATE_BRANCH", "APNS_BUNDLE_ID")
# Branches, aus denen Updates kommen dürfen: nur für sie baut GitHub Images (.github/workflows/images.yml)
UPDATE_BRANCHES = ("main", "telefon")
# Welche Dienste eine Änderung neu erzeugt (aus installation/docker-compose.yml; Compose erzeugt nur sie neu).
# Die Oberfläche warnt damit vor abgebrochenen Gesprächen, der Agent prüft danach, ob sie laufen.
UMGEBUNG_DIENSTE = {
    "HOST_IP": ("web", "asterisk", "kamailio", "rtpengine", "cisco-vpn"), "WEB_PORT": ("web",), "TELRISE_PUBLIC_URL": ("web",),
    "SIP_DOMAIN": ("web", "kamailio"), "SIP_PUBLIC_IP": ("rtpengine",), "KAMAILIO_LOG_LEVEL": ("kamailio",),
    "SIP_GW_NAME": ("web", "kamailio", "rtpengine"), "SIP_PUBLIC_DOMAIN": ("web", "kamailio", "rtpengine"),
    "SMTP_HOST": ("web", "asterisk", "recorder"), "SMTP_PORT": ("web", "asterisk", "recorder"),
    "SMTP_USER": ("web", "asterisk", "recorder"), "SMTP_PASSWORD": ("web", "asterisk", "recorder"),
    "SMTP_FROM": ("web", "asterisk", "recorder"), "VERWALTUNG_NETZE": ("web",),
    "PUSH_ZENTRALE_URL": ("web", "relay"), "APNS_BUNDLE_ID": ("web", "relay"), "VM_WHISPER_MODEL": ("whisper",), "WHISPER_URL": ("asterisk", "recorder", "konferenz"),
    # Standort-Proxys: wg baut den Tunnel, Kamailio und rtpengine hören darin, telrise vergibt die Tunneladressen
    "STANDORTE": ("kamailio", "rtpengine", "wg"), "WG_NETZ": ("web", "kamailio", "rtpengine", "wg"),
    "UPDATE_BRANCH": (),                           # liest nur der Agent, direkt aus der .env
}
# Vorgaben der Compose-Datei (${K:-wert}): Ein fehlender Schlüssel gilt mit diesem Wert
UMGEBUNG_STANDARD = {"WEB_PORT": "8080", "SMTP_PORT": "587", "SIP_DOMAIN": "anlage.local", "KAMAILIO_LOG_LEVEL": "2",
                     "VM_WHISPER_MODEL": "small", "PUSH_ZENTRALE_URL": "", "APNS_BUNDLE_ID": "org.telrise.softphone",
                     "WG_NETZ": "10.99.0", "UPDATE_BRANCH": "main"}
UMGEBUNG_GEHEIM = ("SMTP_PASSWORD",)               # nie in einer Antwort
WHISPER_MODELLE = ("tiny", "base", "small", "medium", "large-v3")
# Ports, die die Anlage auf dem Host selbst belegt (Compose, Kamailio und rtpengine im Host-Netz): nicht für WEB_PORT
FESTE_PORTE = ((80, 80), (443, 443), (5060, 5080), (9091, 9091), (9095, 9095), (40000, 40399))
UMGEBUNG_LAUFEN = 10            # s nach up -d: dann müssen die betroffenen Dienste laufen (zweimal geprüft)
KERN = ("web", "asterisk", "kamailio", "rtpengine", "relay", "traefik", "agent")   # ohne Profil, laufen immer
VOLUMES = ("config", "softphone", "kamailio", "asterisk", "spool")       # in die Sicherung, Aufnahmen nicht
BILDER = ("telrise", "telrise-voicemail", "telrise-kamailio", "telrise-rtpengine", "telrise-push-relay", "telrise-recorder")

# Compose-Projekt: neue Installationen „telrise“, ältere (vor der Umbenennung) „cme“, sonst verwaisten ihre Volumes.
# install.sh hält es in der .env fest (TELRISE_PROJEKT); fehlt der Schlüssel, ist es eine ältere Installation.
PROJEKT = "cme"


def projekt_aus_env(env_datei):
    return (env_lesen(env_datei).get("TELRISE_PROJEKT") or "").strip() or "cme"
PORT = int(os.environ.get("AGENT_PORT", "9095"))
STANDARD_PREFIX = "ghcr.io/twiederh"
# GitHub-Repository der Quellen (Versionen, Compose-Dateien), eigene Kopie: TELRISE_REPO in der .env
GITHUB_REPO = os.environ.get("TELRISE_REPO", "").strip() or "Twiederh/telrise"
DOCKER_SOCK = "/var/run/docker.sock"
SICHERUNGEN_BEHALTEN = 5
PROTOKOLL_MAX = 2000
PROTOKOLL_STANDARD = 200
# s bis telrise nach dem Update /healthz beantworten muss; AGENT_GESUND_WARTEN kürzer nur für den Ende-zu-Ende-Test
GESUND_WARTEN = int(os.environ.get("AGENT_GESUND_WARTEN") or 300)
GESUND_TAKT = 5
VERSIONEN_CACHE = 600
AUFTRAEGE_BEHALTEN = 50
IMAGES_ERST = 600             # s nach dem Start des Agents (also auch nach jedem Update), dann täglich
IMAGES_TAKT = 86400
IMAGES_STUECK = 10            # je Aufruf, dazwischen wird geprüft, ob ein Auftrag wartet
KOERPER_MAX = 64 * 1024
UA = "telrise-agent"

# Datenbank von telrise (VM_CONFIG_DIR im Volume config). VACUUM INTO gibt eine stimmige Kopie, auch wenn
# telrise gerade schreibt. Ohne Datenbank (Exit 3) entsteht keine leere Kopie.
DB_PFAD = "/data/asterisk/telrise.db"
SICHERUNG_DB = "/data/asterisk/sicherung.db"
VACUUM_CODE = ("import os, sqlite3, sys\n"
               f"q, z = {DB_PFAD!r}, {SICHERUNG_DB!r}\n"
               "if os.path.exists(z): os.remove(z)\n"
               "if not os.path.exists(q): sys.exit(3)\n"
               "c = sqlite3.connect(q)\n"
               "c.execute('VACUUM INTO ?', (z,))\n"
               "c.close()\n")
# Einspielen im kurzlebigen Container: Volumes leeren, Sicherung auspacken, die VACUUM-Kopie wird die Datenbank.
# $1 = Name der Sicherung (vorher gegen SICHERUNG_NAME geprüft).
EINSPIELEN_SH = ("set -e\n"
                 "for v in " + " ".join(VOLUMES) + "; do find \"/q/$v\" -mindepth 1 -delete; done\n"
                 "tar -xzf \"/z/$1\" -C /q\n"
                 "if [ -f /q/config/sicherung.db ]; then\n"
                 "  mv /q/config/sicherung.db /q/config/telrise.db\n"
                 "  rm -f /q/config/telrise.db-wal /q/config/telrise.db-shm\n"
                 "fi\n")

# Sicherung im kurzlebigen Container (root): Archiv nur für root lesbar, es enthält .env mit allen Geheimnissen.
# $1 = Name der Sicherung.
# tar endet mit 1, wenn sich beim Packen etwas geändert hat (telrise läuft weiter, z. B. "./config: file changed as we
# read it"): Das Archiv ist trotzdem vollständig, die Datenbank liegt als eigene Kopie darin. Erst ab 2 ist es ein Fehler.
SICHERN_SH = 'umask 077; tar -czf "/z/$1" -C /q . || [ $? -eq 1 ]'

# Statische Konfiguration von Traefik im eigenen Image (Dockerfile): legt der Agent beim Start an, wenn sie fehlt
# (Update von B1 auf B2 durch den Agent von B1, der die Datei nicht kennt)
TRAEFIK_VORLAGE = Path(__file__).resolve().parent / "installation" / "traefik" / "traefik.yml"
TRAEFIK_CONTAINER = "telrise-traefik"
# Kommandozeile des Servers sperren und befristet öffnen: läuft auf dem Server, nicht im Container (Agent.zugang)
ZUGANG = Path(__file__).resolve().parent / "installation" / "zugang" / "telrise-zugang"

HOCHGELADEN = "-hochgeladen.tar.gz"      # Endung hochgeladener Sicherungen: Compose-Datei und Rechnerwerte von hier
HOCHLADEN_MAX = 1024 * 1024 * 1024
# Werte aus der .env einer hochgeladenen Sicherung. Nicht dabei, was zu diesem Server gehört (Adresse, Netz, Namen,
# Schlüssel der Dienste) oder bestimmt, woher die Images kommen (IMAGE_PREFIX).
HOCHGELADEN_WERTE = ("SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_PASSWORD", "SMTP_FROM",
                     "VM_WHISPER_MODEL")
SICHERUNG_NAME = re.compile(r"\d{8}-\d{6}-[0-9a-z]{1,12}\.tar\.gz")
SHA = re.compile(r"[0-9a-f]{40}")
AUFTRAG_ID = re.compile(r"[0-9a-f]{12}")


class Fehler(Exception):
    """Auftrag oder Aufruf gescheitert; der Text geht an die Oberfläche."""


# ---------------------------------------------------------------------------------------------------------------
# .env

_ZEILE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$")
AUFLEGEN_WARTEN = 3          # s: Zeit für das Auflegen vor einem Neustart der Telefonie
_SCHLUESSEL = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_UNGEQUOTET = re.compile(r"[A-Za-z0-9_.,:/@+%=-]*")


def _wert_lesen(roh):
    w = roh.strip()
    if len(w) >= 2 and w[0] == w[-1] and w[0] in "'\"":
        return w[1:-1]
    return re.split(r"\s+#", w, maxsplit=1)[0]


def _wert_schreiben(w):
    if any(c in w for c in "\r\n\0"):
        raise ValueError("Zeilenumbruch im Wert nicht erlaubt")
    if _UNGEQUOTET.fullmatch(w):
        return w
    if "'" in w:
        raise ValueError("Hochkomma im Wert nicht erlaubt")
    if w.endswith("\\"):       # Compose liest \' als Hochkomma im Wert und nähme die folgenden Zeilen mit hinein
        raise ValueError("Rückwärtsschrägstrich am Ende des Werts nicht erlaubt")
    # In einfachen Hochkommas nimmt Compose den Wert wörtlich ($, #, Leerzeichen).
    return "'" + w + "'"


def env_lesen(p):
    """Schlüssel und Werte einer .env-Datei (Compose-Format); fehlt sie, leer."""
    try:
        text = Path(p).read_text()
    except FileNotFoundError:
        return {}
    return env_text(text)


def env_text(text):
    """Schlüssel und Werte aus dem Text einer .env-Datei."""
    werte = {}
    for z in text.splitlines():
        if z.lstrip().startswith("#"):
            continue
        m = _ZEILE.match(z)
        if m:
            werte[m.group(1)] = _wert_lesen(m.group(2))
    return werte


def _atomar_schreiben(p, daten, modus=0o644):
    p = Path(p)
    tmp = p.with_name(f".{p.name}.{threading.get_ident()}.neu")      # je Thread eine, sonst nimmt einer sie dem anderen weg
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, modus)
    with os.fdopen(fd, "wb") as f:
        f.write(daten)
    os.chmod(tmp, modus)
    os.replace(tmp, p)


def env_setzen(p, werte):
    """Setzt Schlüssel in der .env; Reihenfolge, Kommentare und übrige Zeilen bleiben, neue kommen ans Ende.
    Erst alles prüfen (ValueError), dann atomar schreiben, Rechte 0600."""
    neu = {}
    for k, v in werte.items():
        if not isinstance(k, str) or not _SCHLUESSEL.fullmatch(k):
            raise ValueError(f"Ungültiger Schlüssel: {k!r}")
        neu[k] = _wert_schreiben(str(v))
    p = Path(p)
    zeilen = p.read_text().splitlines() if p.exists() else []
    offen = dict(neu)
    aus = []
    for z in zeilen:
        m = None if z.lstrip().startswith("#") else _ZEILE.match(z)
        if m and m.group(1) in neu:
            k = m.group(1)
            if k in offen:
                aus.append(f"{k}={offen.pop(k)}")
            continue                       # doppelte Zeilen desselben Schlüssels fallen weg
        aus.append(z)
    aus += [f"{k}={w}" for k, w in offen.items()]
    _atomar_schreiben(p, ("\n".join(aus) + "\n").encode(), 0o600)


def env_uebergang(p):
    """Übergang von cme-web (bis 1.0): CME_<X> in der .env heißt jetzt TELRISE_<X> (nur Schlüssel, deren neuer Name
    fehlt; Bezeichnungen der Cisco-Anlage wie CME_IP bleiben). Gibt die umbenannten Schlüssel zurück."""
    p = Path(p)
    if not p.exists():
        return []
    werte = env_lesen(p)
    alt = [k for k in werte if k.startswith("CME_") and k[4:] in ENV_UEBERGANG and "TELRISE_" + k[4:] not in werte]
    if not alt:
        return []
    zeilen = []
    for z in p.read_text().splitlines():
        m = None if z.lstrip().startswith("#") else _ZEILE.match(z)
        if m and m.group(1) in alt:
            z = z.replace(m.group(1), "TELRISE_" + m.group(1)[4:], 1)
        zeilen.append(z)
    _atomar_schreiben(p, ("\n".join(zeilen) + "\n").encode(), 0o600)
    return alt


ENV_UEBERGANG = {"ZIEL", "PUBLIC_URL", "QUELLE", "WEB_PASS", "WEB_USER", "DEMO", "ANMELDUNG", "SECRET_KEY", "LOG",
                 "ACME_SERVER", "ADMIN_GROUPS", "DOMAIN", "WEB_PORT", "PHONE_PORT", "SESSION_HOURS", "COOKIE_SECURE",
                 "LISTEN", "WEB_IP", "WEB"}


_HOSTNAME = re.compile(r"(?=.{1,253}$)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*")


def _ipv4(w, leer_ok=False):
    import ipaddress
    if not w and leer_ok:
        return ""
    try:
        ip = ipaddress.IPv4Address(w)
    except ValueError:
        raise ValueError("keine IPv4-Adresse")
    if ip.is_unspecified or ip.is_loopback or ip.is_multicast or ip.is_reserved or ip.is_link_local:
        raise ValueError("Adresse nicht verwendbar")
    return str(ip)


def _hostname(w, leer_ok=True):
    w = w.lower()
    if not w and leer_ok:
        return ""
    if not _HOSTNAME.fullmatch(w):
        raise ValueError("kein gültiger Name")
    return w


def _port(w, unten=1):
    if not re.fullmatch(r"\d{1,5}", w) or not unten <= int(w) <= 65535:
        raise ValueError(f"Port muss eine Zahl von {unten} bis 65535 sein")
    return str(int(w))


def _url(w):
    if not w:
        return ""
    teile = urllib.parse.urlsplit(w)
    if teile.scheme not in ("http", "https") or not teile.hostname or " " in w or teile.query or teile.fragment:
        raise ValueError("Adresse muss mit http:// oder https:// beginnen")
    try:
        _ipv4(teile.hostname)
    except ValueError:
        _hostname(teile.hostname, leer_ok=False)
    try:
        teile.port
    except ValueError:
        raise ValueError("ungültiger Port")
    return w.rstrip("/")


def wg_netz_pruefen(w):
    """Tunnelnetz der Standort-Proxys: drei Oktette eines privaten Netzes (RFC 1918), z. B. 10.99.0. Die Zentrale ist .1,
    die Standorte bekommen .2 bis .254. Leer = Vorgabe."""
    if w == "":
        return UMGEBUNG_STANDARD["WG_NETZ"]
    if not re.fullmatch(r"(25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])(\.(25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])){2}", w):
        raise ValueError("genau drei Zahlen 0–255 mit Punkt, z. B. 10.99.0")
    netz = ipaddress.ip_network(w + ".0/24")
    if not any(netz.subnet_of(ipaddress.ip_network(p)) for p in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")):
        raise ValueError("kein privates Netz (10.x.x, 172.16–31.x, 192.168.x)")
    return w


def umgebung_pruefen(k, v):
    """Prüft und normalisiert einen Wert für die .env (ValueError mit deutschem Text). Für Agent und telrise."""
    if k not in UMGEBUNG_ERLAUBT:
        raise ValueError("Schlüssel nicht erlaubt")
    if isinstance(v, bool) or not isinstance(v, (str, int)):
        raise ValueError("ungültiger Wert")
    w = str(v)
    _wert_schreiben(w)                    # Zeilenumbruch, Hochkomma
    if k not in UMGEBUNG_GEHEIM:
        w = w.strip()
    if k == "HOST_IP":
        return _ipv4(w)
    if k == "SIP_PUBLIC_IP":
        return _ipv4(w, leer_ok=True)
    if k == "WEB_PORT":
        w = _port(w, 1024)
        if any(a <= int(w) <= b for a, b in FESTE_PORTE):
            raise ValueError("Port wird von der Anlage selbst benutzt")
        return w
    if k == "SMTP_PORT":
        return _port(w)
    if k in ("TELRISE_PUBLIC_URL", "PUSH_ZENTRALE_URL", "WHISPER_URL"):
        return _url(w)
    if k == "SIP_DOMAIN":
        if not w:
            raise ValueError("darf nicht leer sein")
        try:
            return _ipv4(w)
        except ValueError:
            return _hostname(w, leer_ok=False)
    if k in ("SIP_GW_NAME", "SIP_PUBLIC_DOMAIN", "SMTP_HOST"):
        return _hostname(w)
    if k == "SMTP_FROM":
        if w and "@" not in w:
            raise ValueError("keine E-Mail-Adresse")
        return w
    if k == "KAMAILIO_LOG_LEVEL":
        if not re.fullmatch(r"-?\d", w) or not -5 <= int(w) <= 3:
            raise ValueError("Stufe von -5 bis 3")
        return str(int(w))
    if k == "VM_WHISPER_MODEL":
        if w not in WHISPER_MODELLE:
            raise ValueError("Modell: " + ", ".join(WHISPER_MODELLE))
        return w
    if k == "STANDORTE":                   # 1 = Tunnel zu Standort-Proxys (Dienst wg), sonst aus
        if w not in ("", "0", "1"):
            raise ValueError("1 (an) oder leer (aus)")
        return "1" if w == "1" else ""
    if k == "APNS_BUNDLE_ID":
        if w and not re.fullmatch(r"[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+", w):
            raise ValueError("Kennung wie org.telrise.softphone")
        return w
    if k == "UPDATE_BRANCH":
        if w not in UPDATE_BRANCHES:
            raise ValueError("Branch: " + ", ".join(UPDATE_BRANCHES))
        return w
    if k == "WG_NETZ":
        return wg_netz_pruefen(w)
    if k == "VERWALTUNG_NETZE":
        netze = [n.strip() for n in w.split(",") if n.strip()]
        if netze:
            import traefik_dyn              # gleiche Prüfung wie für Traefik und telrise
            traefik_dyn._pruefen(netze)
            for n in netze:
                x = ipaddress.ip_network(n, strict=False)
                if x.prefixlen < (8 if x.version == 4 else 7):      # 0.0.0.0/0 hieße: Verwaltung ohne zweiten Faktor aus dem Internet
                    raise ValueError(f"{n} ist zu groß, höchstens /8 (IPv6 /7)")
        return ",".join(netze)
    return w                               # SMTP_USER, SMTP_PASSWORD: frei (ohne Zeilenumbruch und Hochkomma)


def umgebung_wirksam(env):
    """Werte der erlaubten Schlüssel, wie die Dienste sie sehen (fehlend = Vorgabe der Compose-Datei)"""
    return {k: env.get(k) if env.get(k) not in (None, "") or k not in UMGEBUNG_STANDARD else UMGEBUNG_STANDARD[k]
            for k in UMGEBUNG_ERLAUBT}


# ---------------------------------------------------------------------------------------------------------------
# Versionen (GitHub, Registry)

def versionen_adresse(branch="main"):
    q = os.environ.get("TELRISE_QUELLE")
    if q:
        return str(Path(q) / "versionen.json")
    return f"https://api.github.com/repos/{GITHUB_REPO}/commits?sha={branch}&per_page=30"


def compose_adresse(sha):
    q = os.environ.get("TELRISE_QUELLE")
    if q:
        return str(Path(q) / sha / "docker-compose.yml")
    return f"https://raw.githubusercontent.com/{GITHUB_REPO}/{sha}/installation/docker-compose.yml"


def traefik_adresse(sha):
    q = os.environ.get("TELRISE_QUELLE")
    if q:
        return str(Path(q) / sha / "traefik.yml")
    return f"https://raw.githubusercontent.com/{GITHUB_REPO}/{sha}/installation/traefik/traefik.yml"


# Build-Nummer = Anzahl der Commits bis dahin (git rev-list --count), wie bei den Apps. Gezählt wird ab einem
# bekannten Commit: GitHub nennt im Vergleich, wie viele Commits dazukommen bzw. fehlen.
BUILD_ANKER = ("382c11113950e9df79ab203d2697c1f29fac9ac5", 1005)


def build_nummer(github, sha):
    daten = json.loads(github(f"https://api.github.com/repos/{GITHUB_REPO}/compare/{BUILD_ANKER[0]}...{sha}?per_page=1&page=2"))
    return BUILD_ANKER[1] + int(daten["ahead_by"]) - int(daten["behind_by"])


def versionen(github, registry, bilder, hoechstens=20, branch="main"):
    """Commits auf dem Branch, für die alle Images existieren, neueste zuerst: [{"sha","datum","titel"}]."""
    daten = json.loads(github(versionen_adresse(branch)))
    if not isinstance(daten, list):
        raise Fehler("Unerwartete Antwort von GitHub")
    aus = []
    for c in daten:
        sha = c.get("sha", "") if isinstance(c, dict) else ""
        if not SHA.fullmatch(sha):
            continue
        if not all(registry(b, sha) for b in bilder):
            continue
        commit = c.get("commit") or {}
        datum = (commit.get("committer") or {}).get("date") or (commit.get("author") or {}).get("date") or ""
        titel = (commit.get("message") or "").split("\n", 1)[0]
        aus.append({"sha": sha, "datum": datum, "titel": titel})
        if len(aus) >= hoechstens:
            break
    return aus


def holen(adresse):
    """Inhalt einer https-Adresse oder (TELRISE_QUELLE, Tests) einer lokalen Datei."""
    if adresse.startswith(("https://", "http://")):
        req = urllib.request.Request(adresse, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.read()
    return Path(adresse).read_bytes()


_REGISTRY_TOKEN = {}          # Repo → (Token, Zeit); ghcr-Tokens gelten einige Minuten
_REGISTRY_FEHLER = {}         # Host → (Zeit, Ausnahme); Netzfehler nicht bei jedem Image neu abwarten
TOKEN_GILT = 240
FEHLER_GILT = 60


def registry_pruefen(prefix, name, tag):
    """Gibt es <prefix>/<name>:<tag>? ghcr.io anonym mit Token, andere Registries (Tests) ohne Anmeldung.
    Nur 404 heißt „fehlt“ (False). 401, 403, 429, 5xx und Netzfehler sind Fehler („Registry nicht erreichbar“):
    Sonst würde etwa eine Ratenbegrenzung still eine Version aus der Liste nehmen. Fehler gelten 60 s je Host."""
    host, _, pfad = prefix.partition("/")
    fehler = _REGISTRY_FEHLER.get(host)
    if fehler and time.monotonic() - fehler[0] < FEHLER_GILT:
        raise Fehler(fehler[1])
    try:
        return _registry_abfragen(host, pfad, name, tag)
    except urllib.error.HTTPError as e:
        grund = f"Registry nicht erreichbar (HTTP {e.code})"
    except (urllib.error.URLError, OSError, ValueError, KeyError) as e:
        grund = f"Registry nicht erreichbar ({getattr(e, 'reason', None) or e})"
    _REGISTRY_FEHLER[host] = (time.monotonic(), grund)
    raise Fehler(grund)


def _registry_abfragen(host, pfad, name, tag):
    repo = f"{pfad}/{name}" if pfad else name
    schema = "http" if os.environ.get("AGENT_REGISTRY_HTTP") == "1" else "https"
    kopf = {"User-Agent": UA,
            "Accept": ", ".join(("application/vnd.oci.image.index.v1+json",
                                 "application/vnd.docker.distribution.manifest.list.v2+json",
                                 "application/vnd.docker.distribution.manifest.v2+json",
                                 "application/vnd.oci.image.manifest.v1+json"))}
    if host == "ghcr.io":
        token, zeit = _REGISTRY_TOKEN.get(repo, ("", 0.0))
        if not token or time.monotonic() - zeit > TOKEN_GILT:
            req = urllib.request.Request(f"https://ghcr.io/token?scope=repository:{repo}:pull",
                                         headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=20) as r:
                token = json.loads(r.read())["token"]
            _REGISTRY_TOKEN[repo] = (token, time.monotonic())
        kopf["Authorization"] = "Bearer " + token
    req = urllib.request.Request(f"{schema}://{host}/v2/{repo}/manifests/{tag}", headers=kopf, method="HEAD")
    try:
        with urllib.request.urlopen(req, timeout=20):
            return True
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return False
        raise


def signatur_art():
    """UPDATE_SIGNATUR: warnen (Standard) = fehlende Signatur nur melden, eine falsche bricht ab; pflicht = ohne gültige
    Signatur kein Update; aus = keine Prüfung"""
    art = os.environ.get("UPDATE_SIGNATUR", "").strip().lower()
    return art if art in ("warnen", "pflicht", "aus") else "warnen"


def signatur_pruefen(bild):
    """Signatur eines geholten Images (cosign, keyless, vom Workflow images.yml des Repos): ("ok" | "fehlt" |
    "ungueltig" | "unklar" | "ohne", Text). Geprüft wird der Digest des Images, das Docker geholt hat, nicht noch einmal der Tag."""
    if not shutil.which("cosign"):
        return "unklar", "cosign ist in diesem Image nicht vorhanden"
    if os.environ.get("AGENT_REGISTRY_HTTP") == "1":
        return "unklar", "Registry ohne TLS (Test)"
    ort = bild.rsplit(":", 1)[0]
    rc, out = docker_ausfuehren(["image", "inspect", "--format", "{{json .RepoDigests}}", bild], timeout=60)
    if rc != 0:
        return "ohne", "Image nicht geholt (Modul aus)"
    try:
        liste = json.loads(out.strip().splitlines()[0])
    except (ValueError, IndexError):
        liste = []
    ziel = next((d for d in liste or [] if isinstance(d, str) and d.startswith(ort + "@sha256:")), None)
    if not ziel:
        return "unklar", "Digest des Images nicht feststellbar"
    wer = (r"(?i)^https://github\.com/" + re.escape(GITHUB_REPO) + r"/\.github/workflows/images\.yml@refs/heads/("
           + "|".join(UPDATE_BRANCHES) + ")$")
    try:
        p = subprocess.run(["cosign", "verify", "--certificate-identity-regexp", wer,
                            "--certificate-oidc-issuer", "https://token.actions.githubusercontent.com", ziel],
                           capture_output=True, text=True, timeout=180)
    except (subprocess.TimeoutExpired, OSError) as e:
        return "unklar", f"cosign nicht ausführbar ({type(e).__name__})"
    if p.returncode == 0:
        return "ok", ""
    text = (p.stderr or p.stdout or "").strip()
    if "no signatures found" in text:
        return "fehlt", "keine Signatur"
    if "no matching signatures" in text or "none of the expected identities matched" in text:
        return "ungueltig", _ende(text, 200)
    return "unklar", _ende(text, 200)


def gesund_pruefen(url):
    try:
        with urllib.request.urlopen(url, timeout=4) as r:
            return r.status == 200
    except Exception:
        return False


def docker_ausfuehren(args, timeout=1800):
    """Echter Aufruf: `docker <args>` als Argumentliste. COMPOSE_* aus der eigenen Umgebung zählen nicht,
    Compose liest sie aus <ziel>/.env."""
    umgebung = {k: v for k, v in os.environ.items() if not k.startswith("COMPOSE_")}
    try:
        r = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout, env=umgebung)
    except subprocess.TimeoutExpired:
        return 124, f"Zeitüberschreitung nach {timeout} s"
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def _jetzt():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _ende(text, n=400):
    text = (text or "").strip()
    return text if len(text) <= n else "…" + text[-n:]


# ---------------------------------------------------------------------------------------------------------------

class Agent:
    def __init__(self, ziel, token, docker, github, registry, *, gesund=None, schlafen=time.sleep):
        self.ziel = Path(ziel)
        self.token = token or ""
        self.docker = docker
        self.github = github
        self.registry = registry
        self.signatur = signatur_pruefen
        self.gesund = gesund or gesund_pruefen
        self.schlafen = schlafen
        self.env_datei = self.ziel / ".env"
        self.compose_datei = self.ziel / "docker-compose.yml"
        self.traefik_datei = self.ziel / "traefik" / "traefik.yml"
        self.sicherungen = self.ziel / "sicherungen"
        self.ordner = self.ziel / "agent"
        self.auftraege_datei = self.ordner / "auftraege.json"
        self.vorige_datei = self.ordner / "vorige.json"
        # Sicherungen und Auftragsdaten enthalten Geheimnisse (.env): nur für root, auch wenn es sie schon gibt.
        for ordner in (self.ordner, self.sicherungen):
            ordner.mkdir(mode=0o700, parents=True, exist_ok=True)
            os.chmod(ordner, 0o700)
        for p in self.sicherungen.iterdir():
            if p.is_file() and not p.is_symlink():
                os.chmod(p, 0o600)
        self._sperre = threading.Lock()        # alles, was Dienste oder Dateien der Anlage ändert
        self._zugang_sperre = threading.Lock()
        self._daten = threading.Lock()         # Auftragsliste
        self._schlange = queue.Queue()
        self._versionen, self._versionen_branch = (0.0, None), None
        self._auffrischen = None               # Thread, der die Versionsliste für /status holt
        self._auffrischen_sperre = threading.Lock()
        self._versionen_sperre = threading.Lock()     # nur eine Abfrage bei GitHub und Registry zugleich
        self._auffrischen_fehler = -1e9          # Zeitpunkt des letzten Fehlschlags (monotonic)
        self._anlegen = threading.Lock()       # Prüfen und Anlegen von Update/Zurück in einem Schritt
        self._eingegriffen = False             # Update hat Compose-Datei oder .env schon geändert
        self._umgebung_werte = {}              # Auftrags-ID → Werte (nur im Speicher: Kennwort nie in auftraege.json)
        self.aktiv = None                      # ID des laufenden Auftrags
        self._auftraege = self._auftraege_laden()
        import wartung
        self.wartung = wartung.Wartung(self)
        threading.Thread(target=self._arbeiter, name="auftraege", daemon=True).start()

    def wartung_starten(self):
        threading.Thread(target=self.wartung.schleife, name="wartung", daemon=True).start()

    def env_lesen_aktuell(self):
        return env_lesen(self.env_datei)

    def beschaeftigt(self):
        """Läuft oder wartet ein Auftrag?"""
        with self._daten:
            return self.aktiv is not None or any(a.get("zustand") in ("wartet", "läuft") for a in self._auftraege)

    def rolle(self):
        """Rolle bei zwei Servern (redundanz.json im Volume config): haupt, zweit oder leer"""
        rc, out = self.docker(self.compose("exec", "-T", "web", "python3", "-c",
                                           "import json;print(json.load(open('/data/asterisk/redundanz.json')).get('rolle',''))"))
        return (out or "").strip() if rc == 0 else ""

    # Versionen, die gescheitert sind oder zurückgenommen wurden: das automatische Update lässt sie aus (wartung.py),
    # von Hand gehen sie weiter
    def verworfen(self):
        try:
            d = json.loads((self.ordner / "verworfen.json").read_text())
            return [x for x in d if isinstance(x, str)] if isinstance(d, list) else []
        except (OSError, ValueError):
            return []

    def _verwerfen(self, sha, ja=True):
        alt = self.verworfen()
        neu = [x for x in alt if x != sha] + ([sha] if ja and sha else [])
        if neu != alt:
            try:
                _atomar_schreiben(self.ordner / "verworfen.json", json.dumps(neu[-20:]).encode())
            except OSError as e:
                print(f"Agent: verworfen.json nicht geschrieben: {e}", flush=True)

    def _bilder(self):
        """Images, die eine Version haben muss; das der Videobrücke nur, wenn das Modul an ist"""
        an = (env_lesen(self.env_datei).get("COMPOSE_PROFILES") or "").split(",")
        return BILDER + (("telrise-konferenz",) if "videokonferenz" in an else ())

    def gespraeche(self):
        """Anzahl Gespräche in Asterisk (0, wenn nicht feststellbar: dann läuft Asterisk ohnehin nicht)"""
        rc, out = self.docker(self.compose("exec", "-T", "asterisk", "asterisk", "-rx", "core show channels count"))
        m = re.search(r"(\d+) active call", out or "") if rc == 0 else None
        return int(m[1]) if m else 0

    # -- Docker ----------------------------------------------------------------------------------------------

    def compose(self, *args):
        return ["compose", "-p", PROJEKT, "--project-directory", str(self.ziel), *args]

    def _gespraeche_beenden(self, dienste):
        """Vor einem Eingriff an Asterisk, Kamailio oder rtpengine alle Gespräche auflegen, solange noch alles läuft:
        Danach kennt die Anlage sie nicht mehr, und die Telefone blieben ohne Ton offen. Scheitert das, geht es weiter."""
        if not {"asterisk", "kamailio", "rtpengine"} & set(dienste):
            return
        rc, out = self.docker(self.compose("exec", "-T", "asterisk", "asterisk", "-rx", "channel request hangup all"))
        if rc == 0 and "Requested Hangup" in out:
            time.sleep(AUFLEGEN_WARTEN)          # BYE an beide Seiten, über Kamailio

    def zugang(self, befehl, *werte):
        """telrise-zugang auf dem Server ausführen: ein kurzer Container wechselt in dessen Namensräume. Ergebnis als Objekt."""
        rc, out = self.docker(["run", "--rm", "--privileged", "--pid=host", "--network", "none", "--user", "0",
                               "--entrypoint", "nsenter", self._bild(env_lesen(self.env_datei)),
                               "-t", "1", "-m", "-u", "-i", "-n", "--", "/bin/bash", "-c", ZUGANG.read_text(encoding="utf-8"),
                               "telrise-zugang", befehl, *werte])
        for zeile in reversed((out or "").splitlines() if rc == 0 else []):
            if zeile.startswith("{"):
                try:
                    return json.loads(zeile)
                except ValueError:
                    break
        m = re.search(r"^FEHLER: (.*)$", out or "", re.M)
        raise Fehler(m[1] if m else f"Zugang zum Server nicht möglich: {_ende(out, 300)}")

    def _zugang_aendern(self, d):
        was, von = d.get("aktion"), re.sub(r"[^\w@. -]", "", str(d.get("von") or "Weboberfläche"))[:60]
        if was == "sperren":
            werte = ["en" if d.get("sprache") == "en" else "de"]
        elif was == "auf":
            minuten = d.get("minuten")
            if type(minuten) is not int or not 5 <= minuten <= 480:
                raise Fehler("Dauer: 5 bis 480 Minuten")
            werte = [str(minuten), von]
        elif was in ("entsperren", "zu", "schluessel"):
            werte = []
        else:
            raise Fehler("Unbekannte Aktion")
        with self._zugang_sperre:
            aus = self.zugang(was, *werte)
        print(f"Kommandozeile des Servers: {was}{' ' + werte[0] + ' min' if was == 'auf' else ''} ({von})", flush=True)
        return aus

    def _muss(self, args, was):
        rc, out = self.docker(args)
        if rc != 0:
            raise Fehler(f"{was} fehlgeschlagen: {_ende(out)}")
        return out

    def _bild(self, env):
        tag = env.get("IMAGE_TAG", "")
        if not tag:
            raise Fehler("IMAGE_TAG fehlt in .env")
        return f"{env.get('IMAGE_PREFIX') or STANDARD_PREFIX}/telrise:{tag}"

    @staticmethod
    def _module(env):
        return [m for m in (env.get("COMPOSE_PROFILES") or "").split(",") if m in MODULE]

    def _dienste_ohne_agent(self, env):
        """Dienste, die mit diesen Einstellungen laufen sollen, ohne den Agent selbst. Dienste aus Profilen nur,
        wenn das Modul an ist: Ein ausdrücklich genannter Dienst würde sein Profil sonst einschalten."""
        dienste = [d for d in KERN if d != "agent" and (d != "traefik" or self._hat_dienst("traefik"))]
        # wg (Tunnel zu Standort-Proxys) beendet sich ohne Standorte selbst; ältere Versionen kennen ihn nicht
        if self._hat_dienst("wg"):
            dienste.insert(dienste.index("relay") + 1, "wg")
        return dienste + [MODULE[m] for m in self._module(env)]

    def _hat_dienst(self, name):
        """Kennt die Compose-Datei, die gerade gilt, diesen Dienst? (Versionen vor B2 haben traefik nicht, vor dem
        Standort-Proxy wg nicht.)"""
        try:
            text = self.compose_datei.read_text(encoding="utf-8")
        except OSError:
            return False
        return re.search(rf"(?m)^  {re.escape(name)}:", text) is not None

    # -- Aufträge --------------------------------------------------------------------------------------------

    def _auftraege_laden(self):
        """Stand nach einem Neustart: Laufende Aufträge sind abgebrochen. Wurde ein Update oder Zurück nach der
        Sicherung unterbrochen (vorige.json mit "unterbrochen"), spielt ein neuer Auftrag die Sicherung ein, noch
        vor den wartenden Aufträgen."""
        try:
            liste = json.loads(self.auftraege_datei.read_text())
        except (FileNotFoundError, ValueError):
            liste = []
        vorige = self._vorige() or {}
        unterbrochen = bool(vorige.get("unterbrochen"))
        wartend = []
        for a in liste:
            if a.get("zustand") == "läuft":
                a["zustand"] = "fehler"
                if unterbrochen and a.get("art") in ("update", "zurueck"):
                    was = "Update" if a["art"] == "update" else "Zurück"
                    a["meldung"] = f"{was} unterbrochen, spiele Sicherung {vorige.get('sicherung')} ein"
                else:
                    a["meldung"] = "Der Agent wurde während des Auftrags neu gestartet."
            elif a.get("zustand") == "wartet":
                wartend.append(a["id"])
        self._auftraege = liste
        if unterbrochen:
            self.auftrag_anlegen("zurueck", automatisch=True)
        for aid in wartend:
            self._schlange.put(aid)
        self._speichern()
        return self._auftraege

    def _kuerzen(self):
        """Höchstens AUFTRAEGE_BEHALTEN Aufträge; entfernt werden nur abgeschlossene, die ältesten zuerst."""
        while len(self._auftraege) > AUFTRAEGE_BEHALTEN:
            alt = next((a for a in self._auftraege if a.get("zustand") in ("fertig", "fehler")), None)
            if alt is None:
                break
            self._auftraege.remove(alt)

    def _speichern(self):
        self._kuerzen()
        daten = json.dumps(self._auftraege, ensure_ascii=False, indent=1).encode()
        _atomar_schreiben(self.auftraege_datei, daten, 0o600)

    def _auftrag(self, aid):
        with self._daten:
            for a in self._auftraege:
                if a["id"] == aid:
                    return dict(a, schritte=list(a["schritte"]))
        return None

    def _aendern(self, aid, **felder):
        with self._daten:
            for a in self._auftraege:
                if a["id"] == aid:
                    a.update(felder)
            self._speichern()

    def _schritt(self, aid, text):
        with self._daten:
            for a in self._auftraege:
                if a["id"] == aid:
                    a["schritte"].append(text)
            self._speichern()

    def auftrag_anlegen(self, art, **felder):
        werte = felder.pop("_werte", None)       # nur im Speicher (Kennwort)
        a = {"id": uuid.uuid4().hex[:12], "art": art, "zustand": "wartet", "schritte": [], "meldung": "",
             "angelegt": _jetzt(), **felder}
        if werte is not None:
            self._umgebung_werte[a["id"]] = werte
        with self._daten:
            self._auftraege.append(a)
            self._speichern()
        self._schlange.put(a["id"])
        return a

    def _arbeiter(self):
        while True:
            aid = self._schlange.get()
            a = self._auftrag(aid)
            if a is None or a["zustand"] != "wartet":
                continue
            with self._sperre:
                self.aktiv = aid
                self._aendern(aid, zustand="läuft", begonnen=_jetzt())
                try:
                    getattr(self, "_auftrag_" + a["art"])(a)
                    self._aendern(aid, zustand="fertig", beendet=_jetzt())
                except Fehler as e:
                    self._aendern(aid, zustand="fehler", meldung=str(e), beendet=_jetzt())
                except Exception as e:  # noqa: BLE001 – Auftrag darf den Thread nicht beenden
                    traceback.print_exc()
                    self._aendern(aid, zustand="fehler", meldung=f"Interner Fehler: {e}", beendet=_jetzt())
                finally:
                    self.aktiv = None

    def _nachfolger_starten(self, aid):
        """Kurzlebiger Container des neuen Images ersetzt den Agent (`agent.py --nachfolger`). Er wartet 3 s,
        bis dahin ist der Auftrag abgeschlossen und gespeichert. Scheitert der Start, steht es im Auftrag."""
        env = env_lesen(self.env_datei)
        ziel = str(self.ziel)
        rc, out = self.docker(["run", "-d", "--rm", "--user", "0",
                               "-v", f"{DOCKER_SOCK}:{DOCKER_SOCK}", "-v", f"{ziel}:{ziel}",
                               "-e", f"TELRISE_ZIEL={ziel}", self._bild(env), "python3", "agent.py", "--nachfolger"])
        if rc != 0:
            print("Nachfolger des Agents nicht gestartet:", _ende(out), file=sys.stderr)
            self._schritt(aid, f"Agent nicht erneuert: {_ende(out, 200)}")
            self._aendern(aid, meldung="Die Dienste laufen mit der neuen Version, der Dienste-Agent noch mit der alten. "
                                       "Erneuern: install.sh erneut ausführen.")

    # -- Alte Images -----------------------------------------------------------------------------------------

    def images_aufraeumen(self):
        """Images früherer Versionen löschen, auch unter dem früheren Namen cme-…. Die laufende und die vorige Version
        bleiben; für ein Zurück auf ältere lädt _einspielen() sie neu. Nur eigene Images mit Commit-SHA als Tag, ohne
        --force: Was ein Container benutzt, löscht Docker nicht. Rückgabe: Anzahl gelöschter Images."""
        weg, versucht = 0, set()
        while not self.beschaeftigt():
            env = env_lesen(self.env_datei)
            tag, vorige = env.get("IMAGE_TAG", ""), self._vorige() or {}
            if not SHA.fullmatch(tag) or vorige.get("unterbrochen"):
                break
            behalten = {tag, vorige.get("tag")}
            eigene = re.compile(re.escape(env.get("IMAGE_PREFIX") or STANDARD_PREFIX) + r"/(?:telrise|cme)(?:-[a-z-]+)?:([0-9a-f]{40})")
            rc, out = self.docker(["image", "ls", "--format", "{{.Repository}}:{{.Tag}}"])
            if rc != 0:
                break
            alte = sorted({z for z in out.split() if (m := eigene.fullmatch(z)) and m[1] not in behalten} - versucht)[:IMAGES_STUECK]
            if not alte:
                break
            versucht.update(alte)
            _, out = self.docker(["image", "rm", *alte])
            weg += len(re.findall(r"(?m)^Untagged: \S+:[0-9a-f]{40}(?:@\S+)?\s*$", out or ""))
        if weg:
            print(f"{weg} Images früherer Versionen gelöscht", flush=True)
        return weg

    def images_schleife(self):
        time.sleep(IMAGES_ERST)
        while True:
            try:
                self.images_aufraeumen()
            except Exception:  # noqa: BLE001 – der Thread läuft weiter
                traceback.print_exc()
            time.sleep(IMAGES_TAKT)

    # -- Sicherung -------------------------------------------------------------------------------------------

    def sicherungen_liste(self):
        return sorted(p.name for p in self.sicherungen.iterdir() if SICHERUNG_NAME.fullmatch(p.name))

    def _vorige(self):
        try:
            return json.loads(self.vorige_datei.read_text())
        except (FileNotFoundError, ValueError):
            return None

    def _vorige_schreiben(self, daten):
        if daten is None:
            self.vorige_datei.unlink(missing_ok=True)
        else:
            _atomar_schreiben(self.vorige_datei, json.dumps(daten).encode(), 0o600)

    def _aufraeumen(self):
        namen = self.sicherungen_liste()
        geschuetzt = (self._vorige() or {}).get("sicherung")
        namen = [n for n in namen if not n.endswith(HOCHGELADEN)]      # hochgeladene löscht nur der Administrator
        for n in namen[:-SICHERUNGEN_BEHALTEN]:
            if n != geschuetzt:
                (self.sicherungen / n).unlink(missing_ok=True)

    def _sicherung_anlegen(self, aid):
        env = env_lesen(self.env_datei)
        bild = self._bild(env)
        kurz = re.sub(r"[^0-9a-f]", "", env["IMAGE_TAG"][:7].lower()) or "unbekannt"
        t = datetime.now()
        while True:
            name = f"{t:%Y%m%d-%H%M%S}-{kurz}.tar.gz"
            if not (self.sicherungen / name).exists():
                break
            t += timedelta(seconds=1)
        self._schritt(aid, "Datenbank kopieren")
        rc, _ = self.docker(self.compose("exec", "-T", "web", "python", "-c", VACUUM_CODE))
        if rc != 0:
            self._schritt(aid, "Datenbank nicht kopiert (telrise läuft nicht?), sie wird so gesichert")
        self._schritt(aid, f"Sicherung {name}")
        args = ["run", "--rm", "--user", "0"]
        for v in VOLUMES:
            args += ["-v", f"{PROJEKT}_{v}:/q/{v}:ro"]
        args += ["-v", f"{self.env_datei}:/q/.env:ro", "-v", f"{self.compose_datei}:/q/docker-compose.yml:ro"]
        if self.traefik_datei.is_file():      # fehlt sie (Stand vor B2), würde Docker daraus einen Ordner machen
            args += ["-v", f"{self.traefik_datei}:/q/traefik.yml:ro"]
        args += ["-v", f"{self.sicherungen}:/z", bild, "sh", "-c", SICHERN_SH, "sh", name]
        rc2, out = self.docker(args)
        if rc == 0:
            self.docker(self.compose("exec", "-T", "web", "rm", "-f", SICHERUNG_DB))
        if rc2 != 0:
            (self.sicherungen / name).unlink(missing_ok=True)
            raise Fehler(f"Sicherung fehlgeschlagen: {_ende(out)}")
        os.chmod(self.sicherungen / name, 0o600)
        self._aufraeumen()
        return name

    def _einspielen(self, aid, name):
        """Dienste (ohne Agent) anhalten, Volumes aus der Sicherung, .env und Compose-Datei von damals, starten."""
        datei = self.sicherungen / name
        if not SICHERUNG_NAME.fullmatch(name) or not datei.is_file():
            raise Fehler(f"Sicherung {name} fehlt")
        dateien = {}
        try:
            with tarfile.open(datei) as t:
                for m in t.getmembers():
                    n = m.name[2:] if m.name.startswith("./") else m.name
                    if n in (".env", "docker-compose.yml", "traefik.yml") and m.isfile():
                        dateien[n] = t.extractfile(m).read()
        except (tarfile.TarError, OSError) as e:
            raise Fehler(f"Sicherung {name} nicht lesbar: {e}")
        if not {".env", "docker-compose.yml"} <= set(dateien):
            raise Fehler(f"Sicherung {name} enthält .env oder docker-compose.yml nicht")
        if name.endswith(HOCHGELADEN):
            dateien = self._hochgeladen_anpassen(name, dateien)
        env = env_lesen(self.env_datei)
        dateien[".env"] = self._ort_behalten(dateien[".env"], env)
        # Einspielen mit dem telrise-Image der Version aus der Sicherung (wohin es zurückgeht, schon geladen), nicht
        # mit dem laufenden: Nach einem gescheiterten Update wäre das das kaputte Image.
        # Vor dem Anhalten sicherstellen, dass es da ist: Scheitert es, läuft die Anlage unverändert weiter.
        try:
            ziel_env = env_text(dateien[".env"].decode("utf-8"))
        except UnicodeDecodeError:
            raise Fehler(f"Sicherung {name}: .env nicht lesbar, nichts angehalten")
        tag = ziel_env.get("IMAGE_TAG", "")
        if not SHA.fullmatch(tag):
            raise Fehler(f"Sicherung {name}: IMAGE_TAG in .env ist kein Commit-SHA ({tag[:40]!r}), nichts angehalten")
        bild = self._bild(ziel_env)
        rc, _ = self.docker(["image", "inspect", bild])
        if rc != 0:
            self._schritt(aid, f"Image der Version {tag[:7]} laden")
            rc, out = self.docker(["pull", bild])
            if rc != 0:
                raise Fehler(f"Image der Version {tag[:7]} nicht verfügbar, nichts angehalten: {_ende(out)}")
        self._schritt(aid, "Dienste anhalten")
        self._gespraeche_beenden(self._dienste_ohne_agent(env))
        self._muss(self.compose("stop", *self._dienste_ohne_agent(env)), "Anhalten der Dienste")
        self._schritt(aid, f"Sicherung {name} einspielen")
        args = ["run", "--rm", "--user", "0"]
        for v in VOLUMES:
            args += ["-v", f"{PROJEKT}_{v}:/q/{v}"]
        args += ["-v", f"{self.sicherungen}:/z:ro", bild, "sh", "-c", EINSPIELEN_SH, "sh", name]
        self._muss(args, "Einspielen der Sicherung")
        _atomar_schreiben(self.compose_datei, dateien["docker-compose.yml"])
        if "traefik.yml" in dateien:          # Sicherungen von vor B2 haben sie nicht: die vorhandene bleibt
            self.traefik_datei.parent.mkdir(exist_ok=True)
            _atomar_schreiben(self.traefik_datei, dateien["traefik.yml"])
        _atomar_schreiben(self.env_datei, dateien[".env"], 0o600)
        self._schritt(aid, "Dienste starten")
        self._muss(self.compose("up", "-d", *self._dienste_ohne_agent(env_lesen(self.env_datei))),
                   "Start der Dienste")
        if not self._hat_dienst("traefik"):
            # Version ohne Traefik (vor B2): Compose kennt den Dienst nicht mehr und ließe ihn auf 80/443 weiterlaufen
            self._schritt(aid, "Traefik entfernen")
            rc, out = self.docker(["rm", "-f", TRAEFIK_CONTAINER])
            if rc != 0 and "No such container" not in out:
                self._schritt(aid, f"Traefik nicht entfernt: {_ende(out, 200)}")

    @staticmethod
    def _ort_behalten(text, hier):
        """Ordner und Compose-Projekt gelten immer von hier: Eine Sicherung von vor dem Umzug (cme -> telrise) startete
        sonst mit den alten, leeren Volumes."""
        orte = {"TELRISE_PROJEKT": hier.get("TELRISE_PROJEKT") or PROJEKT}
        if hier.get("TELRISE_ZIEL"):
            orte["TELRISE_ZIEL"] = hier["TELRISE_ZIEL"]
        namen = tuple(f"{k}=".encode() for k in orte)
        alt = env_text(text.decode("utf-8", "replace"))
        if all(alt.get(k) == v for k, v in orte.items()):
            return text
        zeilen = [z for z in text.splitlines() if not z.strip().startswith(namen)]
        return b"\n".join(zeilen + [f"{k}={v}".encode() for k, v in orte.items()]) + b"\n"

    def _hochgeladen_anpassen(self, name, dateien):
        """Hochgeladene Sicherung (auch von einem anderen Server): Von ihrer .env gelten nur die Einstellungen aus
        HOCHGELADEN_WERTE und die Version. Compose-Datei und Traefik-Konfiguration kommen nie aus dem Archiv, sondern
        von hier oder zu dieser Version von GitHub: Was darin steht, liefe sonst mit Rechten auf dem ganzen Host."""
        try:
            fremd = env_text(dateien[".env"].decode("utf-8"))
        except UnicodeDecodeError:
            raise Fehler(f"Sicherung {name}: .env nicht lesbar, nichts angehalten")
        hier = env_lesen(self.env_datei)
        tag = fremd.get("IMAGE_TAG", "")
        if not SHA.fullmatch(tag):
            raise Fehler(f"Sicherung {name}: IMAGE_TAG in .env ist kein Commit-SHA, nichts angehalten")
        if tag == hier.get("IMAGE_TAG"):
            compose = self.compose_datei.read_bytes()
            traefik = self.traefik_datei.read_bytes() if self.traefik_datei.is_file() else None
        else:
            if not self._auf_branch(tag, alte=True):
                raise Fehler(f"Version {tag[:7]} der Sicherung ist nicht auf {self._branch()}, nichts angehalten")
            try:
                compose, traefik = self.github(compose_adresse(tag)), self.github(traefik_adresse(tag))
            except Exception as e:  # noqa: BLE001
                raise Fehler(f"Dateien der Version {tag[:7]} nicht geladen, nichts angehalten: {e}")
        werte = {"IMAGE_TAG": tag}
        for k in HOCHGELADEN_WERTE:
            try:
                if k in fremd:
                    umgebung_pruefen(k, fremd[k])
                    werte[k] = fremd[k]
            except (Fehler, ValueError):
                pass                           # unbrauchbarer Wert: der hiesige bleibt
        module = self._module(fremd)
        werte["COMPOSE_PROFILES"] = ",".join(module)
        werte["WHISPER_URL"] = WHISPER_URL if "abschrift" in module else ""
        kopie = self.ordner / "env.hochgeladen"
        try:
            _atomar_schreiben(kopie, self.env_datei.read_bytes(), 0o600)
            env_setzen(kopie, werte)
            aus = {".env": kopie.read_bytes(), "docker-compose.yml": compose}
        finally:
            kopie.unlink(missing_ok=True)
        if traefik is not None:
            aus["traefik.yml"] = traefik
        return aus

    def _gesund_warten(self, aid):
        netz = env_lesen(self.env_datei).get("NETZ", "")
        if not netz:
            raise Fehler("NETZ fehlt in .env")
        url = f"http://{netz}.11:8080/healthz"
        self._schritt(aid, "Warten auf telrise")
        for _ in range(max(1, GESUND_WARTEN // GESUND_TAKT)):
            if self.gesund(url):
                return True
            self.schlafen(GESUND_TAKT)
        return False

    def _version_merken(self, sha):
        _atomar_schreiben(self.ziel / "version", f"{sha}\n{_jetzt()}\n".encode())

    # -- lange Aufträge --------------------------------------------------------------------------------------

    def _auftrag_sicherung(self, a):
        name = self._sicherung_anlegen(a["id"])
        self._aendern(a["id"], sicherung=name)

    def _auftrag_sicherung_smb(self, a):
        """Geplante Sicherung: anlegen wie „Jetzt sichern“, dann auf die SMB-Freigabe kopieren"""
        name = kopie = None
        try:
            name = self._sicherung_anlegen(a["id"])
            self._aendern(a["id"], sicherung=name)
            if self.wartung.hochladen(a["id"], name).endswith(sicherung_krypto.ENDUNG):
                kopie = name + sicherung_krypto.ENDUNG
        except Exception as e:  # noqa: BLE001
            text = str(e) if isinstance(e, Fehler) else f"Kopie auf die Freigabe gescheitert: {type(e).__name__}: {e}"
            self.wartung.sicherung_fertig(a, name, None, fehler=text)
            raise Fehler(text)
        self.wartung.sicherung_fertig(a, kopie or name, None)

    def _auftrag_einspielen(self, a):
        """Gewählte Sicherung einspielen. Vorher wird der jetzige Stand gesichert; „Zurück“ führt dorthin, und stirbt
        der Agent mittendrin oder startet die Anlage nicht, kommt er von selbst wieder."""
        aid, name = a["id"], a["sicherung"]
        if not (self.sicherungen / name).is_file():
            raise Fehler(f"Sicherung {name} fehlt")
        alt_tag = env_lesen(self.env_datei).get("IMAGE_TAG", "")
        vorher = self._vorige()
        schutz = self.ordner / name                # das Aufräumen nach der neuen Sicherung darf sie nicht löschen
        schutz.unlink(missing_ok=True)
        os.link(self.sicherungen / name, schutz)
        try:
            jetzt = self._sicherung_anlegen(aid)
            if not (self.sicherungen / name).exists():
                os.link(schutz, self.sicherungen / name)
        finally:
            schutz.unlink(missing_ok=True)
        compose_alt = self.compose_datei.read_bytes()
        self._vorige_schreiben({"tag": alt_tag, "sicherung": jetzt, "version": alt_tag, "unterbrochen": True})
        try:
            self._einspielen(aid, name)
            grund = "" if self._gesund_warten(aid) else f"telrise meldete sich nicht binnen {GESUND_WARTEN} s"
        except Exception as e:  # noqa: BLE001 – wie beim Update: nie halb eingespielt stehen lassen
            if not isinstance(e, Fehler):
                traceback.print_exc()
            grund = str(e)
            if "nichts angehalten" in grund or not any(s.startswith("Dienste anhalten")
                                                       for s in self._auftrag(aid)["schritte"]):
                self._vorige_schreiben(vorher)
                raise Fehler(grund)
        if grund:
            self._schritt(aid, "Zurück auf den Stand von eben")
            try:
                self._einspielen(aid, jetzt)
                self._gesund_warten(aid)
            except Fehler as e:
                raise Fehler(f"{grund}. Zurück fehlgeschlagen: {e}")
            finally:
                self._vorige_schreiben(vorher)
            raise Fehler(f"{grund}. Der Stand von vorher läuft wieder.")
        tag = env_lesen(self.env_datei).get("IMAGE_TAG", "")
        self._vorige_schreiben({"tag": alt_tag, "sicherung": jetzt, "version": tag, "unterbrochen": False})
        self._version_merken(tag)
        if tag != alt_tag or self.compose_datei.read_bytes() != compose_alt:
            self._schritt(aid, "Agent erneuern")
            self._nachfolger_starten(aid)

    def _branch(self):
        """Branch der Updates aus der .env; Unbekanntes gilt als main"""
        b = env_lesen(self.env_datei).get("UPDATE_BRANCH")
        return b if b in UPDATE_BRANCHES else "main"

    def _auf_branch(self, sha, alte=False):
        """alte: auch ältere als die letzten 30 Commits (Sicherung einspielen), dann fragt er GitHub, ob der Branch den
        Commit enthält. Steht der Commit auf dem Branch der Updates? Erst in der zwischengespeicherten Versionsliste, sonst in einer frisch geholten
        Liste der Commits (nur GitHub, ohne Registry)."""
        zeit, liste = self._versionen
        if liste is not None and time.monotonic() - zeit <= VERSIONEN_CACHE and any(v["sha"] == sha for v in liste):
            return True
        try:
            daten = json.loads(self.github(versionen_adresse(self._branch())))
        except Exception as e:  # noqa: BLE001
            raise Fehler(f"Versionen nicht abrufbar: {e}")
        if isinstance(daten, list) and any(isinstance(c, dict) and c.get("sha") == sha for c in daten):
            return True
        if not alte or os.environ.get("TELRISE_QUELLE"):
            return False
        try:
            v = json.loads(self.github(f"https://api.github.com/repos/{GITHUB_REPO}/compare/{sha}...{self._branch()}?per_page=1&page=2"))
        except Exception as e:  # noqa: BLE001
            raise Fehler(f"Version {sha[:7]} bei GitHub nicht gefunden oder nicht abrufbar: {e}")
        return isinstance(v, dict) and v.get("behind_by") == 0 and v.get("status") in ("ahead", "identical")

    def _auftrag_update(self, a):
        aid, sha = a["id"], a["version"]
        alt_tag = env_lesen(self.env_datei).get("IMAGE_TAG", "")
        self._schritt(aid, "Version prüfen")
        if not self._auf_branch(sha):
            raise Fehler(f"Unbekannte Version (nicht auf {self._branch()})")
        self._schritt(aid, "Images prüfen")
        try:
            fehlt = [b for b in self._bilder() if not self.registry(b, sha)]
        except Fehler:
            raise
        except Exception as e:  # noqa: BLE001
            raise Fehler(f"Registry nicht erreichbar: {e}")
        if fehlt:
            raise Fehler("Für diese Version fehlen Images: " + ", ".join(fehlt))
        name = self._sicherung_anlegen(aid)
        vorher = self._vorige()
        self._eingegriffen = False
        try:
            # Zwischenstand vor dem ersten Eingriff: Stirbt der Agent ab hier, spielt er beim Start die Sicherung ein.
            self._vorige_schreiben({"tag": alt_tag, "sicherung": name, "version": sha, "unterbrochen": True})
            self._update_ausfuehren(aid, sha, alt_tag, name)
        except Fehler:
            self._vorige_schreiben(vorher)
            raise
        except Exception as e:  # noqa: BLE001 – unerwartet (OSError …): nicht halb umgestellt stehen lassen
            traceback.print_exc()
            raise Fehler(self._nach_ausnahme(aid, e, sha, alt_tag, name, vorher))

    def _nach_ausnahme(self, aid, e, sha, alt_tag, name, vorher):
        """Unerwartete Ausnahme im Update nach der Sicherung: Wurde schon eingegriffen, sofort zurückspielen wie bei
        einem Fehler. Der Zwischenstand bleibt nie auf „unterbrochen“ (sonst spielte der Agent bei jedem Start ein)."""
        if not self._eingegriffen:
            self._vorige_schreiben(vorher)
            return f"Interner Fehler: {e}. Es wurde nichts geändert, Version bleibt {alt_tag[:7]}."
        self._schritt(aid, f"Zurück auf {alt_tag[:7]}")
        try:
            self._einspielen(aid, name)
            wieder = self._gesund_warten(aid)
        except Exception as e2:  # noqa: BLE001
            self._vorige_schreiben({"tag": alt_tag, "sicherung": name, "version": sha, "unterbrochen": False})
            return (f"Interner Fehler: {e}. Sicherung {name} nicht zurückgespielt: {e2}. "
                    "„Zurück zur vorigen Version“ versucht es erneut.")
        self._vorige_schreiben(vorher)
        return (f"Interner Fehler: {e}. Sicherung {name} zurückgespielt, Version {alt_tag[:7]}"
                + ("." if wieder else ", telrise meldet sich aber nicht."))

    def _signaturen(self, aid, sha):
        """Signaturen der geholten Images prüfen (UPDATE_SIGNATUR). Gibt den Grund zurück, wenn das Update nicht
        weitergehen darf; Fehlendes und nicht Prüfbares steht sonst nur als Warnung im Auftrag."""
        art = signatur_art()
        if art == "aus":
            return None
        self._schritt(aid, "Signaturen prüfen")
        prefix = env_lesen(self.env_datei).get("IMAGE_PREFIX") or STANDARD_PREFIX
        offen = {}
        for b in self._bilder():
            try:
                stand, text = self.signatur(f"{prefix}/{b}:{sha}")
            except Exception as e:  # noqa: BLE001
                stand, text = "unklar", f"{type(e).__name__}"
            if stand == "ungueltig":
                return f"Signatur von {b} ist ungültig ({text})"
            if stand == "ohne":         # nicht geholt, wird also auch nicht gestartet
                continue
            if stand != "ok":
                if art == "pflicht":
                    return f"Signatur von {b} nicht geprüft ({text})"
                offen.setdefault(text, []).append(b)
        for text, namen in offen.items():
            print(f"Warnung: Signatur nicht geprüft ({text}): {', '.join(namen)}", flush=True)
            self._schritt(aid, f"Warnung: Signatur nicht geprüft ({text}): {', '.join(namen)}")
        return None

    def _update_ausfuehren(self, aid, sha, alt_tag, name):
        self._schritt(aid, "Compose-Datei laden")
        try:
            inhalt = self.github(compose_adresse(sha))
        except Exception as e:  # noqa: BLE001
            raise Fehler(f"Compose-Datei der Version nicht geladen: {e}")
        if b"services:" not in inhalt:
            raise Fehler("Compose-Datei der Version ist unbrauchbar")
        try:
            traefik = self.github(traefik_adresse(sha))
        except Exception as e:  # noqa: BLE001
            raise Fehler(f"Traefik-Konfiguration der Version nicht geladen: {e}")
        if b"entryPoints:" not in traefik:
            raise Fehler("Traefik-Konfiguration der Version ist unbrauchbar")
        alt_compose = self.compose_datei.read_bytes()
        alt_traefik = self.traefik_datei.read_bytes() if self.traefik_datei.is_file() else None
        self._eingegriffen = True
        _atomar_schreiben(self.compose_datei, inhalt)
        self.traefik_datei.parent.mkdir(exist_ok=True)
        _atomar_schreiben(self.traefik_datei, traefik)
        env_setzen(self.env_datei, {"IMAGE_TAG": sha})
        self._schritt(aid, "Images laden")
        rc, out = self.docker(self.compose("pull"))
        if rc != 0:
            _atomar_schreiben(self.compose_datei, alt_compose)
            if alt_traefik is not None:
                _atomar_schreiben(self.traefik_datei, alt_traefik)
            env_setzen(self.env_datei, {"IMAGE_TAG": alt_tag})
            raise Fehler(f"Laden der Images fehlgeschlagen, Version bleibt {alt_tag[:7]}: {_ende(out)}")
        grund = self._signaturen(aid, sha)
        if grund:
            _atomar_schreiben(self.compose_datei, alt_compose)
            if alt_traefik is not None:
                _atomar_schreiben(self.traefik_datei, alt_traefik)
            env_setzen(self.env_datei, {"IMAGE_TAG": alt_tag})
            raise Fehler(f"{grund}, Version bleibt {alt_tag[:7]}")
        self._schritt(aid, "Dienste starten")
        self._gespraeche_beenden(DIENSTE)
        rc, out = self.docker(self.compose("up", "-d", *self._dienste_ohne_agent(env_lesen(self.env_datei))))
        if rc != 0:
            grund = f"Start der neuen Version fehlgeschlagen: {_ende(out, 200)}"
        elif not self._gesund_warten(aid):
            grund = f"telrise meldete sich nach dem Update nicht binnen {GESUND_WARTEN} s"
        else:
            if traefik != alt_traefik and self._hat_dienst("traefik"):
                self._schritt(aid, "Traefik neu erzeugen")
                rc, out = self.docker(self.compose("up", "-d", "--force-recreate", "--no-deps", "traefik"))
                if rc != 0:      # die neue Version läuft gesund; nicht zurück, aber sichtbar im Auftrag
                    self._schritt(aid, f"Traefik nicht neu erzeugt: {_ende(out, 200)}")
                    self._aendern(aid, meldung="Die neue Version läuft, Traefik wurde aber nicht neu erzeugt "
                                               f"(Port 80/443): {_ende(out, 200)}. Neustart von traefik versuchen.")
            self._vorige_schreiben({"tag": alt_tag, "sicherung": name, "version": sha, "unterbrochen": False})
            # Neue Version läuft gesund: Ein Fehler in den letzten Schritten darf sie nicht mehr zurückspielen.
            self._eingegriffen = False
            self._verwerfen(sha, False)
            self._version_merken(sha)
            self._schritt(aid, "Agent erneuern")
            self._nachfolger_starten(aid)
            return
        self._verwerfen(sha)
        self._schritt(aid, f"Zurück auf {alt_tag[:7]}")
        try:
            self._einspielen(aid, name)
            wieder = self._gesund_warten(aid)
        except Fehler as e:
            raise Fehler(f"{grund}. Zurück fehlgeschlagen: {e}")
        raise Fehler(f"{grund}. Zurück auf {alt_tag[:7]} mit der Sicherung {name}"
                     + ("." if wieder else ", telrise meldet sich aber auch dort nicht."))

    def _auftrag_zurueck(self, a):
        aid = a["id"]
        vorige = self._vorige()
        if not vorige:
            raise Fehler("Keine vorige Version bekannt")
        self._vorige_schreiben(dict(vorige, unterbrochen=True))
        jetzt = env_lesen(self.env_datei).get("IMAGE_TAG", "")
        try:
            self._einspielen(aid, vorige["sicherung"])
        except Fehler:
            self._vorige_schreiben(dict(vorige, unterbrochen=False))   # kein Wiederholen in Schleife beim Start
            raise
        self.vorige_datei.unlink(missing_ok=True)
        self._version_merken(vorige.get("tag", ""))
        if jetzt != vorige.get("tag", ""):
            self._verwerfen(jetzt)
        gesund = self._gesund_warten(aid)
        self._schritt(aid, "Agent erneuern")
        self._nachfolger_starten(aid)
        if not gesund:
            raise Fehler("Vorige Version eingespielt, telrise meldet sich aber nicht")

    def traefik_heilen(self):
        """Beim Start: Fehlt <ziel>/traefik/traefik.yml oder ist dort ein Ordner (legt Docker an, wenn die Datei beim
        Start des Dienstes fehlt), die Datei aus dem eigenen Image anlegen und traefik neu erzeugen, wenn die
        Compose-Datei den Dienst hat. Gibt eine kurze Meldung zurück (None = nichts zu tun)."""
        with self._sperre:
            p = self.traefik_datei
            if p.is_file():
                return None
            if p.is_dir() and not p.is_symlink():
                shutil.rmtree(p)
            elif p.is_symlink():
                p.unlink()
            p.parent.mkdir(exist_ok=True)
            _atomar_schreiben(p, TRAEFIK_VORLAGE.read_bytes())
            text = "traefik/traefik.yml aus dem Image angelegt"
            if self._hat_dienst("traefik"):
                rc, out = self.docker(self.compose("up", "-d", "--force-recreate", "--no-deps", "traefik"))
                text += ", traefik neu erzeugt" if rc == 0 else f", traefik nicht neu erzeugt: {_ende(out, 200)}"
            return text

    # -- Abfragen --------------------------------------------------------------------------------------------

    def versionen_holen(self, frisch=False):
        """Versionsliste; 10 min aus dem Zwischenspeicher, frisch nur auf ausdrücklichen Wunsch (Knopf)."""
        beginn = time.monotonic()
        with self._versionen_sperre:
            zeit, liste = self._versionen
            if zeit > beginn and self._versionen_branch == self._branch():       # kam gerade, während wir warteten
                return liste
            if frisch or liste is None or time.monotonic() - zeit > VERSIONEN_CACHE:
                b = self._branch()
                liste = versionen(self.github, self.registry, self._bilder(), branch=b)
                self._nummern_ergaenzen(liste)
                self._versionen, self._versionen_branch = (time.monotonic(), liste), b
            return liste

    def _nummern(self):
        try:
            n = json.loads((self.ziel / "agent" / "build-nummern.json").read_text())
            return n if isinstance(n, dict) else {}
        except (OSError, ValueError):
            return {}

    def _nummern_ergaenzen(self, liste):
        """Build-Nummer je Version ("nr"); einmal gefragt, dann gemerkt (GitHub erlaubt 60 Abfragen je Stunde).
        Ohne Antwort fehlt nur die Nummer."""
        nummern = self._nummern()
        if not os.environ.get("TELRISE_QUELLE"):
            neu = False
            for sha in [env_lesen(self.env_datei).get("IMAGE_TAG", ""), *(v["sha"] for v in liste)]:
                if sha in nummern or not SHA.fullmatch(sha):
                    continue
                try:
                    nummern[sha] = build_nummer(self.github, sha)
                    neu = True
                except Exception as e:  # noqa: BLE001
                    print("Build-Nummer nicht abrufbar:", e, file=sys.stderr)
                    break
            if neu:
                _atomar_schreiben(self.ziel / "agent" / "build-nummern.json", json.dumps(nummern).encode())
        for v in liste:
            if v["sha"] in nummern:
                v["nr"] = nummern[v["sha"]]

    def _versionen_im_hintergrund(self):
        """Für /status: abgelaufene Liste in einem Thread holen, die Antwort wartet nicht darauf (GitHub und Registry
        können lange brauchen)."""
        with self._auffrischen_sperre:
            if self._auffrischen and self._auffrischen.is_alive():
                return
            # Nach einem Fehlschlag 2 min Pause, sonst fragt jedes /status (alle 30 s) GitHub erneut.
            if time.monotonic() - self._auffrischen_fehler < 120:
                return

            def holen_():
                try:
                    self.versionen_holen()
                except Exception as e:  # noqa: BLE001
                    self._auffrischen_fehler = time.monotonic()
                    print("Versionen nicht abrufbar:", e, file=sys.stderr)
            self._auffrischen = threading.Thread(target=holen_, name="versionen", daemon=True)
            self._auffrischen.start()

    def _dienste_status(self, env):
        rc, out = self.docker(self.compose("ps", "-a", "--format", "json"))
        if rc != 0:
            raise Fehler(f"docker compose ps fehlgeschlagen: {_ende(out)}")
        eintraege = []
        text = out.strip()
        if text.startswith("["):
            eintraege = json.loads(text)
        else:
            for z in text.splitlines():
                z = z.strip()
                if z.startswith("{"):
                    eintraege.append(json.loads(z))
        details = {}
        ids = [e.get("ID", "") for e in eintraege if re.fullmatch(r"[0-9a-f]{12,64}", e.get("ID", ""))]
        if ids:
            rc, out = self.docker(["inspect", *ids])
            if rc == 0:
                for c in json.loads(out or "[]"):
                    details[c.get("Id", "")[:12]] = c
        dienste = {}
        for e in eintraege:
            d = e.get("Service")
            if d not in DIENSTE:
                continue
            c = details.get(e.get("ID", "")[:12], {})
            dienste[d] = {"dienst": d, "zustand": e.get("State", ""), "status": e.get("Status", ""),
                          "gesundheit": e.get("Health", ""), "start": (c.get("State") or {}).get("StartedAt", ""),
                          "neustarts": c.get("RestartCount", 0)}
        for d in KERN + tuple(MODULE[m] for m in self._module(env)):
            dienste.setdefault(d, {"dienst": d, "zustand": "fehlt", "status": "", "gesundheit": "", "start": "",
                                   "neustarts": 0})
        return [dienste[d] for d in DIENSTE if d in dienste]

    def _status(self):
        env = env_lesen(self.env_datei)
        tag = env.get("IMAGE_TAG", "")
        aus = {"version": tag, "nr": self._nummern().get(tag), "module": self._module(env), "frei": shutil.disk_usage(self.ziel).free,
               "auftrag": self.aktiv, "zurueck_moeglich": self._vorige() is not None,
               "dienste": [], "neuer": None}
        try:
            aus["dienste"] = self._dienste_status(env)
        except (Fehler, ValueError) as e:
            aus["dienste_fehler"] = str(e)
        zeit, liste = self._versionen
        if liste is None or time.monotonic() - zeit > VERSIONEN_CACHE:
            aus["versionen_laden"] = True
            self._versionen_im_hintergrund()
        if liste and liste[0]["sha"] != tag:
            aus["neuer"] = liste[0]
        return aus

    # -- HTTP ------------------------------------------------------------------------------------------------

    def _hochladen(self, environ):
        """Archiv aus dem Anfragekörper in die Ablage, geprüft und unter eigenem Namen"""
        try:
            laenge = int(environ.get("CONTENT_LENGTH") or 0)
        except ValueError:
            laenge = 0
        if not 0 < laenge <= HOCHLADEN_MAX:
            raise Fehler("Datei leer oder größer als 1 GB")
        if shutil.disk_usage(self.sicherungen).free < laenge + 512 * 1024 * 1024:
            raise Fehler("Zu wenig freier Platz auf dem Server")
        tmp = self.sicherungen / f".hochladen-{uuid.uuid4().hex}"
        klar = tmp.with_name(tmp.name + "-klar")
        try:
            with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
                while laenge:
                    stueck = environ["wsgi.input"].read(min(laenge, 1 << 20))
                    if not stueck:
                        raise Fehler("Übertragung abgebrochen")
                    f.write(stueck)
                    laenge -= len(stueck)
            with open(tmp, "rb") as f:
                verschluesselt = sicherung_krypto.ist_verschluesselt(f.read(len(sicherung_krypto.KENNUNG)))
            if verschluesselt:                # Download oder Kopie von der Freigabe (.tar.gz.tse): erst öffnen
                geheim = self.wartung.archiv_kennwort()
                if not geheim:
                    raise Fehler("Die Sicherung ist verschlüsselt. Bitte erst das Kennwort für Sicherungen eintragen.")
                if shutil.disk_usage(self.sicherungen).free < tmp.stat().st_size + 512 * 1024 * 1024:
                    raise Fehler("Zu wenig freier Platz auf dem Server")
                try:
                    sicherung_krypto.entschluesseln(tmp, klar, geheim)
                except sicherung_krypto.Fehler as e:
                    raise Fehler(f"{e} Wurde die Sicherung mit einem früheren Kennwort verschlüsselt, "
                                 "dieses erst wieder eintragen.")
                os.replace(klar, tmp)
            namen = set()
            try:
                with tarfile.open(tmp, "r:gz") as t:
                    for m in t:
                        n = m.name[2:] if m.name.startswith("./") else m.name
                        if n.startswith("/") or ".." in n.split("/") or not (m.isfile() or m.isdir()):
                            raise Fehler(f"Keine Sicherung dieser Anlage (unerlaubter Eintrag {n[:80]})")
                        if n in (".env", "docker-compose.yml", "config/telrise.db", "config/sicherung.db"):
                            namen.add(n)
                        elif n not in (".", "", "traefik.yml") and n.split("/")[0] not in VOLUMES:
                            raise Fehler(f"Keine Sicherung dieser Anlage (unbekannter Eintrag {n[:80]})")
                        if n == ".env":
                            tag = env_text(t.extractfile(m).read(KOERPER_MAX).decode("utf-8", "replace")).get("IMAGE_TAG", "")
                            if not SHA.fullmatch(tag):
                                raise Fehler("Keine Sicherung dieser Anlage (Version fehlt)")
            except (tarfile.TarError, OSError, EOFError, zlib.error):
                raise Fehler("Die Datei ist keine lesbare Sicherung (tar.gz)")
            if not {".env", "docker-compose.yml"} <= namen or len(namen) < 3:
                raise Fehler("Keine Sicherung dieser Anlage (Einstellungen fehlen)")
            t0 = datetime.now()
            while (self.sicherungen / f"{t0:%Y%m%d-%H%M%S}{HOCHGELADEN}").exists():
                t0 += timedelta(seconds=1)
            name = f"{t0:%Y%m%d-%H%M%S}{HOCHGELADEN}"
            os.rename(tmp, self.sicherungen / name)
            return 201, {"name": name}
        finally:
            tmp.unlink(missing_ok=True)
            klar.unlink(missing_ok=True)

    def _herunterladen(self, environ, start_response):
        """GET /sicherungen/<name> als Datei; None, wenn es keine solche Anfrage ist"""
        pfad = environ.get("PATH_INFO", "")
        if environ.get("REQUEST_METHOD") != "GET" or not pfad.startswith("/sicherungen/") or not self._berechtigt(environ):
            return None
        datei = self.sicherungen / pfad[len("/sicherungen/"):]
        if not SICHERUNG_NAME.fullmatch(datei.name) or datei.parent != self.sicherungen or not datei.is_file():
            return None
        f = open(datei, "rb")
        geheim = self.wartung.archiv_kennwort()
        if geheim:                            # mit Kennwort für Sicherungen verlässt keine Datei den Server im Klartext
            def teile():
                with f:
                    yield from sicherung_krypto.verschluesselt(f.read, geheim)
            start_response("200 OK", [("Content-Type", "application/octet-stream"),
                                      ("X-Telrise-Verschluesselt", "1"),
                                      ("Content-Length", str(sicherung_krypto.laenge(os.fstat(f.fileno()).st_size)))])
            return teile()
        start_response("200 OK", [("Content-Type", "application/gzip"),
                                  ("Content-Length", str(os.fstat(f.fileno()).st_size))])
        return FileWrapper(f, 1 << 18)

    def app(self):
        def anwendung(environ, start_response):
            try:
                datei = self._herunterladen(environ, start_response)
                if datei is not None:
                    return datei
                status, inhalt = self._behandeln(environ)
            except Exception:  # noqa: BLE001
                traceback.print_exc()
                status, inhalt = 500, {"fehler": "Interner Fehler"}
            daten = json.dumps(inhalt, ensure_ascii=False).encode()
            start_response(f"{status} {HTTPStatus(status).phrase}",
                           [("Content-Type", "application/json; charset=utf-8"),
                            ("Content-Length", str(len(daten)))])
            return [daten]
        return anwendung

    def _berechtigt(self, environ):
        kopf = environ.get("HTTP_AUTHORIZATION", "")
        if not self.token or not kopf.startswith("Bearer "):
            return False
        return hmac.compare_digest(kopf[7:].encode(), self.token.encode())

    @staticmethod
    def _koerper(environ):
        try:
            laenge = int(environ.get("CONTENT_LENGTH") or 0)
        except ValueError:
            laenge = -1
        if laenge < 0 or laenge > KOERPER_MAX:
            raise Fehler("Anfrage zu groß")
        roh = environ["wsgi.input"].read(laenge) if laenge else b""
        try:
            daten = json.loads(roh or b"{}")
        except ValueError:
            raise Fehler("Kein gültiges JSON")
        if not isinstance(daten, dict):
            raise Fehler("JSON-Objekt erwartet")
        return daten

    def _behandeln(self, environ):
        if not self._berechtigt(environ):
            return 401, {"fehler": "Nicht angemeldet"}
        methode = environ.get("REQUEST_METHOD", "GET")
        pfad = environ.get("PATH_INFO", "") or "/"
        try:
            return self._route(methode, pfad, environ)
        except Fehler as e:
            return 400, {"fehler": str(e)}

    def _sperren(self):
        """fail2ban im Kamailio-Container (kamailio/f2b_stand.py): gesperrte Adressen und letzte Fehlversuche"""
        rc, aus = self.docker(self.compose("exec", "-T", "kamailio", "python3", "/usr/local/bin/f2b_stand.py",
                                           "sip=/run/kamailio/f2b.log", "web=/data/push/f2b-web.log"))
        for zeile in reversed((aus or "").splitlines() if rc == 0 else []):
            if zeile.startswith("{"):
                try:
                    return 200, json.loads(zeile)
                except ValueError:
                    break
        return 502, {"fehler": "Stand von fail2ban nicht abrufbar (läuft Kamailio in dieser Version?)"}

    def _exklusiv(self, arbeit):
        """Kurze Änderungen (Module, Umgebung, Neustart) nur, wenn gerade kein Auftrag läuft."""
        if not self._sperre.acquire(blocking=False):
            return 409, {"fehler": "Ein Auftrag läuft gerade, bitte später noch einmal."}
        try:
            return arbeit()
        finally:
            self._sperre.release()

    def _route(self, methode, pfad, environ):
        def nur(m):
            if methode != m:
                raise _Methode()
        try:
            if pfad == "/status":
                nur("GET")
                return 200, self._status()
            if pfad.startswith("/protokoll/"):
                nur("GET")
                return self._protokoll(pfad[len("/protokoll/"):], environ.get("QUERY_STRING", ""))
            if pfad.startswith("/neustart/"):
                nur("POST")
                dienst = pfad[len("/neustart/"):]
                if dienst not in DIENSTE:
                    return 400, {"fehler": "Unbekannter Dienst"}

                def neu():
                    self._gespraeche_beenden([dienst])
                    return self._ausfuehren(self.compose("restart", dienst), "Neustart")
                return self._exklusiv(neu)
            if pfad == "/module":
                nur("PUT")
                return self._module_setzen(self._koerper(environ))
            if pfad == "/umgebung":
                if methode == "GET":
                    return 200, self._umgebung_lesen()
                nur("PUT")
                return self._umgebung_setzen(self._koerper(environ))
            if pfad == "/support":
                nur("PUT")
                an = self._koerper(environ).get("an")
                if not isinstance(an, bool):
                    return 400, {"fehler": "an fehlt"}
                # eigenes Profil, damit ihn sonst niemand mitstartet; das Image hat Kamailio schon
                return self._exklusiv(lambda: self._ausfuehren(
                    self.compose("up", "-d", "--no-deps", "--force-recreate", "support") if an
                    else self.compose("rm", "-f", "-s", "support"), "Start" if an else "Anhalten"))
            if pfad == "/sperren":
                nur("GET")
                return self._sperren()
            if pfad == "/zugang":
                if methode == "GET":
                    return 200, self.zugang("stand")
                nur("POST")
                return 200, self._zugang_aendern(self._koerper(environ))
            if pfad == "/versionen":
                nur("GET")
                frisch = urllib.parse.parse_qs(environ.get("QUERY_STRING", "")).get("frisch") == ["1"]
                try:
                    liste = self.versionen_holen(frisch=frisch)
                except Exception as e:  # noqa: BLE001
                    return 502, {"fehler": f"Versionen nicht abrufbar: {e}"}
                return 200, {"versionen": liste, "aktuell": env_lesen(self.env_datei).get("IMAGE_TAG", "")}
            if pfad == "/update":
                nur("POST")
                sha = self._koerper(environ).get("version")
                if not isinstance(sha, str) or not SHA.fullmatch(sha):
                    return 400, {"fehler": "Version muss ein vollständiger Commit-SHA sein"}
                if sha == env_lesen(self.env_datei).get("IMAGE_TAG"):
                    return 400, {"fehler": "Diese Version läuft bereits."}
                # main und Images prüft der Auftrag: Die Antwort kommt sofort, ein Zeitlimit von telrise lässt
                # keinen Auftrag zurück, von dem die Oberfläche nichts weiß.
                return self._versionsauftrag("update", version=sha)
            if pfad == "/zurueck":
                nur("POST")
                vorige = self._vorige()
                if not vorige or not (self.sicherungen / vorige.get("sicherung", "")).is_file():
                    return 409, {"fehler": "Keine vorige Version mit Sicherung vorhanden"}
                return self._versionsauftrag("zurueck")
            if pfad == "/sicherungen":
                nur("GET")
                liste = []
                for n in reversed(self.sicherungen_liste()):
                    st = (self.sicherungen / n).stat()
                    liste.append({"name": n, "groesse": st.st_size,
                                  "zeit": datetime.fromtimestamp(st.st_mtime).astimezone().isoformat("T", "seconds")})
                return 200, {"sicherungen": liste, "verschluesselt": bool(self.wartung.archiv_kennwort())}
            if pfad.startswith("/sicherungen/"):
                name = pfad[len("/sicherungen/"):]
                if name == "hochladen":
                    nur("PUT")
                    return self._hochladen(environ)
                if not SICHERUNG_NAME.fullmatch(name) or not (self.sicherungen / name).is_file():
                    return 404, {"fehler": "Sicherung nicht gefunden"}
                nur("DELETE")
                if name == (self._vorige() or {}).get("sicherung"):
                    return 409, {"fehler": "Diese Sicherung braucht „Zurück zur vorigen Version“, sie bleibt."}
                return self._exklusiv(lambda: ((self.sicherungen / name).unlink(missing_ok=True), (200, {"ok": True}))[1])
            if pfad == "/einspielen":
                nur("POST")
                name = self._koerper(environ).get("name")
                if not isinstance(name, str) or not SICHERUNG_NAME.fullmatch(name) or not (self.sicherungen / name).is_file():
                    return 404, {"fehler": "Sicherung nicht gefunden"}
                return self._versionsauftrag("einspielen", sicherung=name)
            if pfad == "/sicherung":
                nur("POST")
                return 202, {"auftrag": self.auftrag_anlegen("sicherung")["id"]}
            if pfad == "/wartung":
                if methode == "GET":
                    return 200, self.wartung.fuer_oberflaeche()
                nur("PUT")
                try:
                    return 200, self.wartung.setzen(self._koerper(environ))
                except ValueError as e:
                    return 400, {"fehler": str(e)}
            if pfad == "/wartung/pruefen":
                nur("POST")
                try:
                    return 200, {"meldung": self.wartung.smb_pruefen(self._koerper(environ).get("sicherung"))}
                except ValueError as e:
                    return 400, {"fehler": str(e)}
                except Exception as e:  # noqa: BLE001 – Verbindung, Anmeldung, Rechte
                    return 502, {"fehler": f"Freigabe nicht erreichbar: {type(e).__name__}: {e}"}
            if pfad == "/wartung/jetzt":
                nur("POST")
                if not self.wartung.einstellungen()["sicherung"]["ziel"]:
                    return 400, {"fehler": "Erst ein Ziel eintragen."}
                return 202, {"auftrag": self.auftrag_anlegen("sicherung_smb")["id"]}
            if pfad.startswith("/auftrag/"):
                nur("GET")
                aid = pfad[len("/auftrag/"):]
                a = self._auftrag(aid) if AUFTRAG_ID.fullmatch(aid) else None
                return (200, a) if a else (404, {"fehler": "Auftrag unbekannt"})
        except _Methode:
            return 405, {"fehler": "Methode nicht erlaubt"}
        return 404, {"fehler": "Unbekannter Aufruf"}

    def _versionsauftrag(self, art, **felder):
        """Update oder Zurück anlegen, außer eines wartet oder läuft schon (zweiter Klick): dann 409."""
        with self._anlegen:
            with self._daten:
                offen = any(a.get("art") in ("update", "zurueck", "einspielen") and a.get("zustand") in ("wartet", "läuft")
                            for a in self._auftraege)
            if offen:
                return 409, {"fehler": "Ein Update, Zurück oder Einspielen läuft bereits."}
            return 202, {"auftrag": self.auftrag_anlegen(art, **felder)["id"]}

    def _ausfuehren(self, args, was):
        rc, out = self.docker(args)
        if rc != 0:
            return 502, {"fehler": f"{was} fehlgeschlagen", "ausgabe": _ende(out, 2000)}
        return 200, {"ok": True}

    def _protokoll(self, dienst, qs):
        if dienst not in DIENSTE:
            return 400, {"fehler": "Unbekannter Dienst"}
        werte = urllib.parse.parse_qs(qs).get("zeilen", [str(PROTOKOLL_STANDARD)])
        try:
            zeilen = int(werte[0])
        except ValueError:
            return 400, {"fehler": "zeilen muss eine Zahl sein"}
        zeilen = min(max(zeilen, 1), PROTOKOLL_MAX)
        rc, out = self.docker(self.compose("logs", "--no-color", "--tail", str(zeilen), dienst))
        if rc != 0:
            return 502, {"fehler": "Protokoll nicht lesbar", "ausgabe": _ende(out, 2000)}
        return 200, {"dienst": dienst, "zeilen": zeilen, "text": out}

    def _module_setzen(self, daten):
        an = daten.get("an")
        if not isinstance(an, list) or not all(isinstance(m, str) and m in MODULE for m in an):
            return 400, {"fehler": "Unbekanntes Modul"}
        an = list(dict.fromkeys(an))

        def arbeit():
            env = env_lesen(self.env_datei)
            vorher = self._module(env)
            werte = {"COMPOSE_PROFILES": ",".join(an)}
            # Recorder und telrise schreiben nur mit WHISPER_URL eine Abschrift; nur bei Änderung schreiben
            whisper = WHISPER_URL if "abschrift" in an else ""
            if (env.get("WHISPER_URL") or "") != whisper:
                werte["WHISPER_URL"] = whisper
            env_setzen(self.env_datei, werte)
            # Nur die neuen Module und wer eine geänderte Einstellung liest (WHISPER_URL: asterisk, recorder), nicht alle:
            # Compose der Installation und des Agenten rechnen verschiedene Hashes, „up“ mit allen Diensten erzeugte sonst
            # auch telrise neu (die Oberfläche wartete gerade auf diese Antwort: „nicht erreichbar“) und Asterisk grundlos.
            neu = {MODULE[m] for m in an if m not in vorher}
            neu |= {d for k in werte if k != "COMPOSE_PROFILES" for d in UMGEBUNG_DIENSTE.get(k, ())}
            dienste = [d for d in self._dienste_ohne_agent(env_lesen(self.env_datei)) if d in neu]
            self._gespraeche_beenden(dienste)
            status = (self._ausfuehren(self.compose("up", "-d", "--remove-orphans", "--no-deps", *dienste), "Start")
                      if dienste else (200, {"ok": True}))
            # Dienste ausgeschalteter Module: --remove-orphans entfernt sie je nach Compose-Version nicht.
            aus = [MODULE[m] for m in vorher if m not in an]
            if aus and status[0] == 200:
                status = self._ausfuehren(self.compose("rm", "-f", "-s", *aus), "Anhalten")
            return status[0], dict(status[1], module=an)
        return self._exklusiv(arbeit)

    def _umgebung_lesen(self):
        werte = umgebung_wirksam(env_lesen(self.env_datei))
        return {"werte": {k: (v or "") for k, v in werte.items() if k not in UMGEBUNG_GEHEIM and k != "WHISPER_URL"},
                "gesetzt": {k: bool(werte.get(k)) for k in UMGEBUNG_GEHEIM}}

    def _umgebung_setzen(self, daten):
        """Prüft alle Werte (400), lässt unveränderte weg (alles gleich: 200 ohne Neustart) und legt sonst einen
        Auftrag an (202): telrise wird dabei neu erzeugt, die Oberfläche verfolgt den Auftrag."""
        if not isinstance(daten, dict) or not daten:
            return 400, {"fehler": "Keine Werte"}
        werte = {}
        for k, v in daten.items():
            if k not in UMGEBUNG_ERLAUBT:
                return 400, {"fehler": f"Schlüssel nicht erlaubt: {k}"}
            try:
                werte[k] = umgebung_pruefen(k, v)
            except ValueError as e:
                return 400, {"fehler": f"{k}: {e}"}
        jetzt = umgebung_wirksam(env_lesen(self.env_datei))
        geaendert = {k: w for k, w in werte.items() if (jetzt.get(k) or "") != w}
        if not geaendert:
            return 200, {"ok": True, "geaendert": []}
        with self._anlegen:
            a = self.auftrag_anlegen("umgebung", schluessel=list(geaendert), _werte=geaendert)
        return 202, {"auftrag": a["id"]}

    def _auftrag_umgebung(self, a):
        """.env setzen, betroffene Dienste neu, telrise gesund und die betroffenen Dienste laufen; sonst alte .env
        zurück und erneut up -d (falsche HOST_IP, belegter WEB_PORT …)."""
        aid = a["id"]
        werte = self._umgebung_werte.pop(aid, None)
        if werte is None:
            raise Fehler("Werte verloren (Agent neu gestartet), bitte erneut speichern.")
        alt = self.env_datei.read_bytes()
        self._schritt(aid, "Einstellungen schreiben: " + ", ".join(werte))
        env_setzen(self.env_datei, werte)
        if "UPDATE_BRANCH" in werte:
            self._versionen = (0.0, None)      # Liste gehört zum bisherigen Branch
        env = env_lesen(self.env_datei)
        dienste = self._dienste_ohne_agent(env)
        betroffen = [d for d in dict.fromkeys(x for k in werte for x in UMGEBUNG_DIENSTE.get(k, ())) if d in dienste]
        self._schritt(aid, "Dienste neu: " + ", ".join(betroffen))
        # nur die betroffenen Dienste, ohne Abhängigkeiten: Ein volles up -d erzeugte direkt nach install.sh die ganze
        # Anlage neu (Compose des Hosts und des Agenten berechnen den Konfig-Hash verschieden), Asterisk eingeschlossen
        self._gespraeche_beenden(betroffen)
        rc, out = self.docker(self.compose("up", "-d", "--no-deps", *betroffen)) if betroffen else (0, "")
        grund = f"Start fehlgeschlagen: {_ende(out, 300)}" if rc != 0 else ""
        if not grund and not self._gesund_warten(aid):
            grund = "telrise meldet sich nicht"
        if not grund:
            grund = self._laufen_pruefen(aid, betroffen, env)
        if not grund:
            return
        self._schritt(aid, "Zurücknehmen")
        _atomar_schreiben(self.env_datei, alt, 0o600)
        rc2, out2 = self.docker(self.compose("up", "-d", "--no-deps", *betroffen)) if betroffen else (0, "")
        nach = "" if rc2 == 0 else f" Neustart mit den alten Werten fehlgeschlagen: {_ende(out2, 200)}"
        raise Fehler(f"{grund}. Änderung zurückgenommen.{nach}")

    @staticmethod
    def _laeuft_wie_gewollt(d, env):
        """running; wg ohne Standorte (STANDORTE nicht 1) endet dagegen gewollt mit Exit 0 und bleibt aus"""
        if d.get("dienst") == "wg" and env.get("STANDORTE") != "1":
            return d.get("zustand") == "exited" and bool(re.search(r"\(0\)", d.get("status") or ""))
        return d.get("zustand") == "running"

    def _laufen_pruefen(self, aid, dienste, env):
        """Zweimal im Abstand die betroffenen Dienste: laufen und starten nicht neu (Kamailio und rtpengine im Host-Netz
        scheitern an einer falschen HOST_IP erst beim Binden). Leer = in Ordnung, sonst Grund."""
        if not dienste:
            return ""
        self._schritt(aid, "Prüfen, ob die Dienste laufen")
        vorher = None
        for _ in range(2):
            self.schlafen(UMGEBUNG_LAUFEN / 2)
            try:
                stand = {d["dienst"]: d for d in self._dienste_status(env)}
            except (Fehler, ValueError) as e:
                return f"Zustand der Dienste nicht lesbar: {e}"
            schlecht = [d for d in dienste if not self._laeuft_wie_gewollt(stand.get(d) or {}, env)
                        or (vorher and stand[d].get("neustarts") != vorher[d].get("neustarts"))]
            if schlecht:
                return "Dienst startet nicht: " + ", ".join(schlecht)
            vorher = stand
        return ""


class _Methode(Exception):
    pass


class _Server(ThreadingMixIn, WSGIServer):
    daemon_threads = True


class _Protokoll(WSGIRequestHandler):
    def log_message(self, format, *args):  # noqa: A002 – Name aus der Basisklasse
        sys.stderr.write(f"{self.address_string()} {format % args}\n")


def main(argv=None):
    p = argparse.ArgumentParser(description="Dienste-Agent der Anlage")
    p.add_argument("--nachfolger", action="store_true", help="nach 3 s den Agent neu erstellen (Selbst-Update)")
    args = p.parse_args(argv)
    ziel = Path(os.environ.get("TELRISE_ZIEL") or os.environ.get("CME_ZIEL") or "/opt/telrise")   # CME_ZIEL: Übergang
    global PROJEKT
    PROJEKT = projekt_aus_env(ziel / ".env")
    if args.nachfolger:
        time.sleep(3)
        rc, out = docker_ausfuehren(["compose", "-p", PROJEKT, "--project-directory", str(ziel),
                                     "up", "-d", "--no-deps", "agent"])
        print(out, end="")
        return rc
    umbenannt = env_uebergang(ziel / ".env")
    if umbenannt:
        print("Übergang: in .env umbenannt: " + ", ".join(umbenannt), flush=True)
    token = env_lesen(ziel / ".env").get("AGENT_TOKEN") or os.environ.get("AGENT_TOKEN", "")
    if not token:
        print("AGENT_TOKEN fehlt in .env", file=sys.stderr)
        return 1

    def registry(name, tag):
        return registry_pruefen(env_lesen(ziel / ".env").get("IMAGE_PREFIX") or STANDARD_PREFIX, name, tag)

    agent = Agent(ziel, token, docker_ausfuehren, holen, registry)
    agent.wartung_starten()
    threading.Thread(target=agent.images_schleife, name="images", daemon=True).start()

    def heilen():
        try:
            meldung = agent.traefik_heilen()
        except Exception as e:  # noqa: BLE001 – der Agent läuft trotzdem
            meldung = f"traefik/traefik.yml nicht angelegt: {e}"
        if meldung:
            print(meldung, file=sys.stderr, flush=True)
    threading.Thread(target=heilen, name="traefik", daemon=True).start()

    def pflegen():               # gesperrter Server: Programm dieser Version ablegen, sonst ändert es nichts
        try:
            agent.zugang("pflegen")
        except Exception as e:  # noqa: BLE001 – die Sperre selbst bleibt
            print(f"Sperre der Kommandozeile nicht aufgefrischt: {e}", file=sys.stderr, flush=True)
    threading.Thread(target=pflegen, name="zugang", daemon=True).start()
    server = make_server("0.0.0.0", PORT, agent.app(), server_class=_Server, handler_class=_Protokoll)
    print(f"Agent hört auf Port {PORT}, Anlage in {ziel}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    sys.exit(main())
