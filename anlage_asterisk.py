"""
anlage_asterisk.py - Asterisk als eigene Telefonanlage (ANLAGE=asterisk), ohne Cisco CME

Standorte, Anschlüsse, Gruppen, Leitungen und Rufnummern liegen in den Tabellen von db.py. Daraus entstehen Wählplan und
Leitungen (waehlplan.py) als Dateien im gemeinsamen Volume mit Asterisk. Geräte verwaltet weiter phoneapp.py, Kamailio prüft ihre Anmeldung.
"""

from __future__ import annotations

import base64
import dataclasses
import json
import os
import re
import shutil
import socket
import sqlite3
import tempfile
import threading
import time
from pathlib import Path

from flask import abort, jsonify, redirect, request, send_file

import cisco_dialog
import db
import eigenbuch
import konferenz
import kurznummer
import kurznummer_web
import mail_tls
import menue
import modul
import praesenz_ami
import rand_paar
import traefik_dyn
import waehlplan
import anrufsperre
import video_ansage
import vm_ansagen
import mcp_web
import sprachen
import assistenz
import umleitung
import umnummerieren
import warteschlange
from cisco_geraete import zusatzleitungen
from db import open_db
from geheim import Geheim
from halten import Halten
from lampe import Lampe
from nachrichten import SPERRE as VM_SPERRE
from nachrichten import list_messages
from phoneapp import AppError

BASE = Path(__file__).resolve().parent
TABS = ("anlage", "softphone", "users", "phonebook", "recording", "fax", "jitsi")
NACHHOLEN = 10          # s, so oft wird ein gescheitertes Neuladen wiederholt
AUFLOESEN = 600         # s, so oft werden die Adressen der Leitungen ohne Anmeldung neu aufgelöst (Datei leitungen)
TLS_OHNE_ANMELDUNG = "Leitung über TLS nur mit Anmeldung: ohne Anmeldung erreicht der Anbieter die Anlage nicht."
STANDORT_ARTEN = ("standort", "rand")      # rand: Rand-Proxy (höchstens zwei, rand_paar.py; Kopplung nur „Zentrale verbindet“)
RAND_SCHON = "Es gibt schon zwei Proxys."
RAND_NUR_UDP_TCP = "Am Proxy gehen nur UDP- und TCP-Leitungen mit Anmeldung."
RAND_OHNE_ADRESSE = "Der Proxy braucht eine Adresse: die Zentrale verbindet sich dorthin."
ERSATZ_MIT_MEHRFACH = ("Ersatz Zentrale nur ohne Mehrfachanmeldung: Erlaubt der Anbieter mehrere Anmeldungen, "
                       "ist die Zentrale ohnehin dauernd mit angemeldet.")
RAND_ERSATZ_NACH = 300  # s Tunnel zum Rand weg, bis die Zentrale Leitungen „Ersatz Zentrale“ selbst anmeldet, und s stabiler
                        # Tunnel, bis sie sie wieder abgibt (Umgebung RAND_ERSATZ_NACH, standort_proxy._ersatz_nach: der
                        # Rand bekommt denselben Wert im Abruf und meldet die Leitung nach dieser Zeit ohne Zentrale ab)
ERSATZ_PUFFER = 30      # s zusätzlich vor dem Anmelden: Der Rand merkt den Ausfall nach 10–12 s (OPTIONS alle 5 s) und
                        # meldet im Takt von 5 s ab; die Zentrale merkt ihn frühestens am Handshake (TUNNEL_GESUND), das
                        # kann kurz nach dem Ausfall sein. Ohne Puffer wären beide kurz zugleich angemeldet.
ERSATZ_TAKT = 10        # s zwischen zwei Blicken auf den Tunnel
ERSATZ_DATEI = "rand-ersatz.json"  # Stand der Ersatz Zentrale im Konfigurationsordner (übersteht Neustarts)
ERSATZ_FREIGABE = 30    # s nach dem Abmelden an der Zentrale meldet der Abruf ersatz_aktiv noch (der Rand meldet erst an,
                        # wenn die Abmeldung sicher draußen ist)
RE_NUMMER = re.compile(r"[1-9][0-9]{1,4}")
RE_NOTRUF = re.compile(r"11[0-9]?")       # 110, 112 und die übrigen 11x müssen immer nach draußen gehen


RE_HOST = re.compile(r"[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?")
RE_E164 = re.compile(r"\+[1-9][0-9]{6,14}")
RE_ANMELDUNG = re.compile(r"^\s*leitung-(\d+)/.*\s(Registered|Unregistered|Rejected|Stopped)\b(?:\s*\(exp\. (\d+)s( ago)?\))?", re.M)
RE_CONTACT = re.compile(r"^\s*Contact:\s+leitung-(\d+)/.*\s(Avail|Unavail|NonQual|Unknown|Created|Removed)\b", re.M)
RE_PIN = re.compile(r"[0-9]{4,10}")
RE_EMAIL = re.compile(r"[A-Za-z0-9_+][A-Za-z0-9._%+-]{0,63}@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+")
RE_MINUTEN = re.compile(r"/minuten/(\d+)/(\d{8})\s*:\s*(\d+)")
# Postfächer vor dem Wählplan, der dorthin verweist
NEULADEN = {"musiconhold.conf": "moh reload", "queues.conf": "module reload app_queue.so", "mailboxes.conf": "module reload app_voicemail.so", "confbridge_anlage.conf": "module reload app_confbridge.so", "extensions_anlage.conf": "dialplan reload", "pjsip_anlage.conf": "module reload res_pjsip.so"}

_PROVIDER = {"port": 5060, "transport": "udp", "anmelden": 1, "format": "e164", "gerufen": "to", "absender": "pai",
             "ausland": 0, "minuten": 120, "gleichzeitig": 2, "benutzer": "", "mehrfach": 0, "ersatz": 0, "reserve": 0,
             "t38": 1, "proxy": "", "orte": []}
LEITUNG_ARTEN = {      # Vorgaben je Art, alles änderbar
    "provider": _PROVIDER,
    # Ein Konto mit vielen Rufnummern (z. B. sipgate): Kennung des Kontos im From, eigene Nummer in PPI, gerufene im To
    "siptrunk": {**_PROVIDER, "format": "ohneplus", "absender": "ppi", "minuten": 600, "gleichzeitig": 10},
    "sip": _PROVIDER,
    "fritzbox": {**_PROVIDER, "format": "national", "gerufen": "fest", "absender": "konto"},
    "trunk": {**_PROVIDER, "anmelden": 0, "gerufen": "ruri", "absender": "from"},
}
LEITUNG_WAHL = {       # Feld -> (erlaubte Werte, Meldung)
    "transport": (("udp", "tcp", "tls"), "Transport: udp, tcp oder tls."),
    "format": (("e164", "ohneplus", "national"), "Format: e164, ohneplus oder national."),
    "gerufen": (("ruri", "to", "fest"), "Gerufene Rufnummer: ruri, to oder fest."),
    "absender": (("from", "pai", "ppi", "konto"), "Absender: from, pai, ppi oder konto."),
}
LEITUNG_ZAHL = {       # Feld -> (kleinster, größter Wert, Name)
    "port": (1, 65535, "Port"), "minuten": (1, 1440, "Minuten je Tag"), "gleichzeitig": (1, 50, "Gleichzeitige Gespräche"),
}


ANSCHLUSS_MAIL = "anschluss-mail"    # Dokument {"<nummer>": "name@…"}: E-Mail am Anschluss, daraus auch seine Adresse (phoneapp.adressen)
LEITUNG_NUMMERN = "leitung-nummern"  # Dokument {"<id>": ["+49…", …]}: Rufnummern des Anbieters je Leitung (Auswahl bei den Anschlüssen)
LEITUNG_ORTE = "leitung-orte"        # Dokument {"<id>": [Standort, …]}: Standort-Proxys, die die Leitung ohne Zentrale selbst anmelden
LEITUNG_PROXY = "leitung-proxy"      # Dokument {"<id>": Host}: Outbound Proxy je Leitung, wenn er vom Server abweicht


class AnlageError(ValueError):
    pass


class Rueckfrage(AnlageError):
    """Geht erst nach Bestätigung: Die Oberfläche zeigt den Text und fragt noch einmal an (409, Feld bestaetigen)"""


class KeineCme:
    """Steht an der Stelle des Routers. Kein Modul darf ihn in diesem Betrieb fragen."""
    def show(self, *a, **k):
        raise RuntimeError("In diesem Betrieb gibt es keine CME.")

    configure = save = show


def ami_verbindung():
    """Verbindung zu Asterisk oder None, wenn kein Kennwort gesetzt ist"""
    from ami import AMIBefehl
    secret = os.environ.get("VM_AMI_SECRET", "")
    return AMIBefehl(os.environ.get("VM_AMI_HOST", "asterisk"), int(os.environ.get("VM_AMI_PORT", "5038")),
                     os.environ.get("VM_AMI_USER", "telrise"), secret) if secret else None


def ereignisse():
    """Ständige Verbindung zu Asterisk (gehaltene Gespräche)"""
    from ami import AMI
    return AMI(os.environ.get("VM_AMI_HOST", "asterisk"), int(os.environ.get("VM_AMI_PORT", "5038")),
               os.environ.get("VM_AMI_USER", "telrise"), os.environ.get("VM_AMI_SECRET", ""))


def _name(d: dict) -> str:
    name = re.sub(r"\s+", " ", str(d.get("name") or "")).strip()
    if not 1 <= len(name) <= 60:
        raise AnlageError("Name: 1 bis 60 Zeichen.")
    return name


def leitungen_kaputt(d: waehlplan.Daten, zustand: dict) -> dict:
    """Leitung -> warum sie nicht geht"""
    kaputt = {}
    rand = {s["id"] for s in getattr(d, "standorte", ()) if s.get("art") == "rand"}
    for l in d.leitungen:
        i = l["id"]
        if not l["kennwort_lesbar"]:
            kaputt[i] = "Das gespeicherte Kennwort ist nicht mehr lesbar. Bitte das Kennwort neu eingeben."
        elif zustand.get(i) == "abgelehnt":
            kaputt[i] = "abgelehnt. Die Gegenstelle nimmt die Anmeldung nicht an, bitte Benutzername und Kennwort prüfen."
        elif zustand.get(i) == "nicht erreichbar" and l.get("standort") in rand:
            kaputt[i] = ("nicht erreichbar. Der Tunnel zum Proxy steht nicht, der Proxy ist im Notbetrieb oder meldet die"
                         " Leitung nicht beim Anbieter angemeldet (Zustand im Tab Proxy).")
        elif zustand.get(i) == "nicht erreichbar":
            kaputt[i] = "nicht erreichbar. Bitte Server, Port und Transport prüfen." + (
                " Eine TK-Anlage muss diese Anlage außerdem als Gegenstelle eintragen (bei der Cisco CME: Dial-Peer mit"
                " session target auf diese Anlage, Port 5080, oder ip address trusted list), sonst antwortet sie nicht." if l.get("art") == "trunk" else
                " Steht diese Anlage nicht im Heimnetz der Fritz!Box, verwirft die Fritz!Box die Anmeldung ohne Antwort: Dann beim"
                " Telefoniegerät in der Fritz!Box „Anmeldung aus dem Internet erlauben“ einschalten (verlangt ein sicheres Kennwort)."
                if l.get("art") == "fritzbox" else "")
    return kaputt


def rand_leitung_zustand(l: dict, asterisk: str, tunnel: str, meldung: dict | None, ersatz_aktiv: bool,
                         jetzt: float) -> str:
    """Zustand einer Leitung am Rand-Proxy. Asterisk meldet sie dort nicht selbst an (außer Mehrfach und Ersatz), also
    zählen die Meldung des Rands (standort_proxy.meldung, gilt ABRUF_GESUND s) und der Tunnel (standort_status.tunnel).
    Ersatz aktiv: die Zentrale hält die Leitung selbst, nur Asterisk zählt. Asterisk angemeldet (Mehrfach): geht auch
    ohne Tunnel (direkt). Tunnel weg oder Rand im Notbetrieb: nicht erreichbar. Sonst unbekannt ("") wie bei Asterisk."""
    import standort_status
    if ersatz_aktiv or asterisk == "angemeldet":
        return asterisk
    if tunnel == "weg":
        return "nicht erreichbar"
    frisch = meldung if meldung and jetzt - float(meldung.get("zeit") or 0) < standort_status.ABRUF_GESUND else None
    if frisch is None:
        return asterisk
    if frisch.get("notbetrieb"):
        return "nicht erreichbar"
    an = (frisch.get("leitungen") or {}).get(l["id"])
    if an is None:
        return "ohne Anmeldung" if not l.get("anmelden", 1) else asterisk
    return "angemeldet" if an else "nicht erreichbar"


def notruf_pruefung(d: waehlplan.Daten, zustand: dict) -> list[tuple[str, str, str]]:
    """(Stufe bad|warn, Text, Ziel) je Standort, dessen Notrufleitung fehlt, nicht geht oder unbekannt ist.
    Ziel: wo man es einstellt (standort/<id> im Tab Einstellungen, rand im Tab Proxy). Der Proxy (art rand) braucht
    die Notrufleitung nur im Notbetrieb und nur, wenn Leitungen an ihm liegen; ein zweiter Proxy nimmt die des ersten."""
    kaputt, out = leitungen_kaputt(d, zustand), []
    rands = sorted(s["id"] for s in d.standorte if s.get("art") == "rand")
    for s in d.standorte:
        rand = s.get("art") == "rand"
        if rand and (s["id"] != rands[0] or not any(l.get("standort") == s["id"] for l in d.leitungen)):
            continue
        i = s["notruf_leitung"]
        name = next((l["name"] for l in d.leitungen if l["id"] == i), "")
        wo, ziel = (f"Proxy {s['name']}", "rand") if rand else (f"Standort {s['name']}", f"standort/{s['id']}")
        if i is None:
            out.append(("bad", f"{wo}: keine Notrufleitung gewählt. " + (
                "Im Notbetrieb des Proxys gehen 110 und 112 von unterwegs nicht." if rand else
                "110 und 112 gehen über irgendeine Leitung und können bei der falschen Leitstelle ankommen."), ziel))
        elif rand and not any(l["id"] == i and l.get("standort") == s["id"] for l in d.leitungen):
            out.append(("bad", f"{wo}: Die Notrufleitung {name} liegt nicht am Proxy. Im Notbetrieb gehen 110 und 112 "
                               "von unterwegs nicht.", ziel))
        elif i in kaputt:
            out.append(("bad", f"{wo}: Die Notrufleitung {name} geht nicht. 110 und 112 gehen über eine andere Leitung, "
                               "falls es eine gibt.", f"leitung/{i}"))
        elif not zustand.get(i):
            out.append(("warn", f"{wo}: Der Zustand der Notrufleitung {name} ist unbekannt.", f"leitung/{i}"))
    return out


def aufloesen(host: str) -> list[str]:
    """IPv4-Adressen eines Namens (A-Einträge); OSError, wenn es keine gibt"""
    adressen = sorted({a[4][0] for a in socket.getaddrinfo(host, None, socket.AF_INET, socket.SOCK_DGRAM)})
    if not adressen:
        raise OSError(f"{host}: keine IPv4-Adresse")
    return adressen


def zertifikat_hinweis(db) -> list[dict]:
    import acme
    fehlt = acme.fehlende_namen(db)
    return [{"stufe": "warn", "text": f"Das Zertifikat ist nicht vollständig, es fehlt: {', '.join(fehlt)}. Bitte im Tab Einstellungen neu ausstellen."}] if fehlt else []


def hinweise(d: waehlplan.Daten, zustand: dict, verbraucht: dict, unaufloesbar=frozenset(), intern=False) -> list[dict]:
    """Was an Leitungen und Notruf nicht stimmt (bad, warn) oder zu wissen ist (info), Wichtiges zuerst.
    unaufloesbar: Namen von Leitungen ohne Anmeldung, die sich zuletzt nicht auflösen ließen.
    intern: im Assistenten bewusst „Nur intern“ gewählt, keine Leitung ist dann kein Fehler."""
    out = []
    vorgabe = [""]                       # Ziel der Hinweise zur Leitung, die gerade dran ist
    def melde(stufe, text, ziel=""):
        ziel = ziel or (vorgabe[0] if stufe != "info" else "")
        out.append({"stufe": stufe, "text": text, **({"ziel": ziel} if ziel else {})})
    kaputt = leitungen_kaputt(d, zustand)
    for l in d.leitungen:
        i, name = l["id"], l["name"]
        vorgabe[0] = f"leitung/{i}"
        if i in kaputt:
            melde("bad", f"Leitung {name}: {kaputt[i]}")
        if verbraucht.get(i, 0) >= l["minuten"] * 60:
            melde("warn", f"Leitung {name}: Die {l['minuten']} Minuten für heute sind verbraucht. Anrufe nach draußen gehen erst "
                          "morgen wieder, Notrufe weiterhin.")
        if l["gerufen"] == "fest" and not any(r["leitung"] == i for r in d.rufnummern):
            melde("warn", f"Leitung {name}: noch keine Rufnummer angelegt, Anrufe von draußen kommen nicht an.")
        if not waehlplan.erzeugt(d, l):
            if waehlplan.am_proxy(d, l):
                melde("bad", f"Leitung {name}: am Standort mit Proxy nur mit Anmeldung über UDP/TCP.")
            else:
                melde("bad", f"Leitung {name}: über TLS nur mit Anmeldung, ohne Anmeldung erreicht der Anbieter die Anlage nicht.")
            continue
        if waehlplan.am_rand(d, l) and not any(x.get("art") == "rand" and x.get("proxy") for x in d.standorte):
            melde("bad", f"Leitung {name}: liegt am Proxy, der ist nicht gekoppelt. Über diese Leitung geht nichts, "
                         "bis er gekoppelt ist oder die Leitung an der Zentrale liegt.", "rand")
        if not l["anmelden"] and l.get("host") in unaufloesbar:
            melde("warn", f"Leitung {name}: {l['host']} lässt sich nicht auflösen. Anrufe von draußen kommen nur von den "
                          "zuletzt bekannten Adressen an.")
        if l["transport"] != "tls":
            melde("info", f"Leitung {name}: unverschlüsselt ({l['transport'].upper()}).")
        if l["ausland"]:
            melde("info", f"Leitung {name}: Ausland, 0900 und 118xx sind freigegeben.")
    vorgabe[0] = ""
    if not d.leitungen:
        melde("warn" if intern else "bad", "Es gibt keine Leitung nach draußen, auch 110 und 112 sind nicht erreichbar.")
    else:
        for stufe, text, ziel in notruf_pruefung(d, zustand):
            melde(stufe, text, ziel)
        ohne = [f"{a['nummer']} {a['name']}" for a in d.anschluesse if not a["abgehend"]]
        if ohne:
            melde("info", f"Ohne abgehende Nummer, nach draußen geht nur der Notruf: {', '.join(ohne)}.")
    return sorted(out, key=lambda h: ("bad", "warn", "info").index(h["stufe"]))


class ErsatzZentrale:
    """Ersatz Zentrale (R1): Leitungen am Rand mit „Ersatz Zentrale“ (ohne Mehrfachanmeldung) meldet die Zentrale selbst
    an, wenn der Tunnel zum Rand RAND_ERSATZ_NACH (+ ERSATZ_PUFFER) Sekunden weg ist; nach RAND_ERSATZ_NACH Sekunden
    stabilem Tunnel gibt sie sie wieder ab (erst abmelden, dann meldet der Abruf ersatz_aktiv = nein, dann übernimmt der
    Rand). Nur Zustand und Zeiten, Asterisk bedient AsteriskAnlage.ersatz_anwenden. Ein unbekannter Tunnelzustand
    (wg meldet nichts) ändert nichts: weder anmelden noch abgeben."""

    def __init__(self, nach: int = RAND_ERSATZ_NACH):
        self.nach = nach
        self.aktiv: set[int] = set()
        self.freigabe: dict[int, float] = {}       # Leitung -> abgegeben um
        self.stabil_seit: float | None = None
        self.lock = threading.Lock()

    def takt(self, jetzt: float, tunnel_seit: float | None, kandidaten: set[int]) -> set[int]:
        """tunnel_seit: seit wann der Tunnel weg ist (None = Tunnel steht). kandidaten: Leitungen, die überhaupt in
        Frage kommen (Leitung am gekoppelten Rand, Ersatz Zentrale, ohne Mehrfachanmeldung, mit Anmeldung)."""
        with self.lock:
            for l in self.aktiv - kandidaten:      # gelöscht, Schalter aus, Mehrfachanmeldung an: sofort abgeben
                self._abgeben(l, jetzt)
            if tunnel_seit is not None:
                self.stabil_seit = None
                if jetzt - tunnel_seit >= self.nach + ERSATZ_PUFFER:
                    for l in kandidaten - self.aktiv:
                        self.aktiv.add(l)
                        self.freigabe.pop(l, None)
            else:
                if self.stabil_seit is None:
                    self.stabil_seit = jetzt
                if self.aktiv and jetzt - self.stabil_seit >= self.nach:
                    for l in list(self.aktiv):
                        self._abgeben(l, jetzt)
            for l, t in list(self.freigabe.items()):
                if jetzt - t >= ERSATZ_FREIGABE:
                    del self.freigabe[l]
            return set(self.aktiv)

    def _abgeben(self, l: int, jetzt: float) -> None:
        self.aktiv.discard(l)
        self.freigabe[l] = jetzt

    def gemeldet(self) -> set[int]:
        """ersatz_aktiv im Abruf: angemeldet oder eben erst abgegeben"""
        with self.lock:
            return self.aktiv | set(self.freigabe)

    def angemeldet(self) -> frozenset:
        with self.lock:
            return frozenset(self.aktiv)

    def stand(self) -> dict:
        """Zum Speichern (AsteriskAnlage._ersatz_speichern): übersteht einen Neustart von telrise"""
        with self.lock:
            return {"aktiv": sorted(self.aktiv), "freigabe": {str(l): t for l, t in sorted(self.freigabe.items())},
                    "stabil_seit": self.stabil_seit}

    def laden(self, j: dict) -> None:
        """Gespeicherten Stand übernehmen; Unlesbares fällt still weg (dann wie ohne Datei)"""
        def zahl(x):
            return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) else None
        with self.lock:
            self.aktiv = {int(l) for l in j.get("aktiv") or [] if isinstance(l, int) and not isinstance(l, bool)}
            self.freigabe = {int(l): zahl(t) for l, t in (j.get("freigabe") or {}).items()
                             if str(l).isdigit() and zahl(t) is not None}
            self.stabil_seit = zahl(j.get("stabil_seit"))


ERSATZ = ErsatzZentrale()


def ersatz_takt(jetzt: float, tunnel_seit: float | None, kandidaten: set[int] | None = None,
                zustand: ErsatzZentrale | None = None) -> set[int]:
    """IDs der Leitungen, die die Zentrale gerade selbst anmeldet (ErsatzZentrale.takt; Standard: der Zustand von
    telrise, kandidaten = die bisherigen)"""
    z = zustand or ERSATZ
    return z.takt(jetzt, tunnel_seit, z.angemeldet() if kandidaten is None else set(kandidaten))


def ersatz_kandidaten(d: waehlplan.Daten) -> set[int]:
    """Leitungen am gekoppelten Rand mit „Ersatz Zentrale“, ohne Mehrfachanmeldung, mit Anmeldung (ohne Anmeldung ruft
    der Anbieter die Adresse des Rands an, die Zentrale kann nichts übernehmen)"""
    if not any(s.get("art") == "rand" and s.get("proxy") and s.get("wg_pub") for s in d.standorte):
        return set()
    rand = {s["id"] for s in d.standorte if s.get("art") == "rand"}
    return {l["id"] for l in d.leitungen if l["standort"] in rand and l.get("ersatz") and not l.get("mehrfach")
            and l["anmelden"] and l["transport"] in ("udp", "tcp")}


class AsteriskAnlage:
    """Treiber (anlage.Anlage). Das Ziel im Formular „Mobilgerät“ ist die Nummer des Anschlusses."""
    name = "asterisk"
    tabs = TABS

    def __init__(self, cfgdir: Path, demo: bool = False):
        self.db = open_db(cfgdir)
        self.dir = Path(cfgdir)
        self.geheim = Geheim(Path(os.environ.get("ANLAGE_KEY_FILE", "").strip() or self.dir / "anlage.key"))
        self.spool = Path(os.environ.get("VM_SPOOL_DIR", "").strip() or "/data/voicemail")
        self.host_ip = os.environ.get("VM_HOST_IP", "").strip()
        # SDP der Leitungen über Kamailio: Adresse der veröffentlichten RTP-Ports (Testanlage: Asterisk selbst)
        self.medien_ip = os.environ.get("LEITUNG_MEDIEN_IP", "").strip() or self.host_ip
        self.datadir = Path(os.environ.get("PHONEAPP_DATA_DIR", "").strip() or "/data/push")
        self.leitung_adressen: dict[str, list[str]] = {}   # Name -> zuletzt aufgelöste Adressen (Datei leitungen)
        self.unaufloesbar: set[str] = set()                 # Namen, die sich zuletzt nicht auflösen ließen
        self.aufgeloest = 0.0                               # time.monotonic() der letzten Auflösung
        self.leitungen_lock = threading.Lock()
        self.sounds = self.dir / "sounds"   # Ansagen der Menüs, für Asterisk /etc/asterisk/telrise/sounds
        self.sprache = menue.Sprache(self.dir / "tts-voices", self._gemini_schluessel)
        self.redundanz = None              # register(): redundanz.Redundanz
        self.plugins = None                # register(): plugins.Plugins
        self.ami = None if demo else ami_verbindung()
        self.demo = demo
        self.abgelehnt: dict[int, float] = {}   # Leitung -> zuletzt als abgelehnt erkannt (time.monotonic), für zustand()
        self.lock = threading.RLock()
        self.meldung = ""                  # warum Asterisk den Stand noch nicht hat
        self.halten: Halten | None = None  # register()
        self.lampe: Lampe | None = None    # register()
        self.aufnahmen = None              # register(): aufnahme.Aufnahmen
        # Dateien, die Asterisk noch laden muss. Nach dem Start alle: der letzte Versuch kann gescheitert sein
        self.offen = set() if demo else set(NEULADEN)
        self.ersatz = ErsatzZentrale(self._ersatz_nach())
        self._tunnel_weg: float | None = None     # Ersatz: seit wann der Tunnel zum Rand weg ist (ersatz_pruefen)
        self._direkt: frozenset = frozenset()     # Leitungen mit Mehrfachanmeldung, die bei totem Tunnel direkt hinausgehen
        self._ersatz_datei = self.dir / ERSATZ_DATEI
        self._ersatz_gespeichert: dict | None = None
        self._ersatz_laden()

    def _gemini_schluessel(self) -> str | None:
        """Schlüssel für die Stimmen von Google, derselbe wie für KI-Empfang und Protokoll"""
        import ki_einstellung
        blob = ki_einstellung.gemeinsamer_schluessel(self.db, "schluessel_gemini")
        return self.geheim.auf(base64.b64decode(blob)) if blob else None

    @property
    def passiv(self) -> bool:
        """Zweiter Server: Die Leitungen meldet gerade der andere an"""
        return bool(self.redundanz and self.redundanz.leitungen_aus)

    @staticmethod
    def _ersatz_nach() -> int:
        import standort_proxy
        return standort_proxy._ersatz_nach()

    # ---------- Daten ----------

    def daten(self, klartext: bool = False) -> waehlplan.Daten:
        """klartext: Leitungen mit Kennwort, nur für die Datei an Asterisk; unlesbare fehlen dann. Sonst steht statt des
        Kennworts nur da, ob es gesetzt und lesbar ist."""
        c = self.db.anlage()
        def alle(sql):
            return [dict(r) for r in c.execute(sql)]
        leitungen, proxys, orte = [], self.db.get(LEITUNG_PROXY, {}), self.db.get(LEITUNG_ORTE, {})
        for l in alle("SELECT * FROM leitung ORDER BY id"):
            l["proxy"], l["orte"] = proxys.get(str(l["id"]), ""), orte.get(str(l["id"]), [])
            blob = l.pop("kennwort")
            pw = self.geheim.auf(blob) if blob else None
            lesbar = not blob or pw is not None
            if not klartext:
                leitungen.append({**l, "kennwort_gesetzt": bool(blob), "kennwort_lesbar": lesbar})
            elif lesbar:
                leitungen.append({**l, "kennwort": pw})
        d = waehlplan.Daten(
            # token_hash und kopplung_hash bleiben in der Datenbank (standort_proxy.py)
            standorte=alle("SELECT id, name, vorwahl, notruf_leitung, proxy, wg_ip, wg_pub, gekoppelt, zuletzt, kopplung_bis, "
                           "proxy_adresse, art FROM standort ORDER BY id"),
            anschluesse=alle("SELECT * FROM anschluss ORDER BY nummer"),
            gruppen=[{**g, "mitglieder": json.loads(g["mitglieder"])} for g in alle("SELECT * FROM gruppe ORDER BY nummer")],
            rufnummern=alle("SELECT * FROM rufnummer ORDER BY e164"),
            leitungen=leitungen,
            postfaecher=alle("SELECT * FROM postfach ORDER BY nummer"),
            faxe=alle("SELECT * FROM fax ORDER BY nummer"),
            ki=(ki := self.db.get("ki-empfang", {})).get("an") is True,
            ki_nummer=str(ki.get("nummer") or ""),
            ki_rueckfall=next((str(p.get("anschluss")) for p in ki.get("personen") or []
                               if isinstance(p, dict) and p.get("name") == ki.get("rueckfall_person")), ""))
        namen = waehlplan.namen(d)
        ws = warteschlange.dokument(self.db)
        raeume = [{**json.loads(z["inhalt"]), "id": z["id"], "name": z["name"], "number": z["nummer"]}
                  for z in alle("SELECT * FROM konferenz ORDER BY id")]
        pb = self.db.get("phonebook", {})
        buch = [(e.get("number"), e.get("name")) for e in pb.get("entries") or [] if e.get("name")] \
            if (pb.get("settings") or {}).get("ring_names") else []
        return dataclasses.replace(d, passiv=self.passiv, amt=self.einstellungen()["amt"], fuer_nummer=self.einstellungen()["fuer_nummer"], konferenzen=raeume, telefonbuch=buch, bekannte=[(e.get("number"), e["name"]) for e in pb.get("entries") or [] if e.get("name") and e.get("source") != "lookup"], buecher=eigenbuch.buecher(self.db), aufnahme=self.aufnahme_daten(), ersatz=self.ersatz.angemeldet() | self._direkt,
                                   jitsi=self.jitsi_raeume(), video=self.video_raeume(), video_ziel=os.environ.get("KONFERENZ_SIP", "").strip(),
                                   warteschlangen=ws["queues"], musik=ws["music"], musik_halten=ws["halten"],
                                   assistenz=assistenz.eintraege(self.db), umleitungen=umleitung.dokument(self.db, umleitung.DOK), wahlrechte=umleitung.dokument(self.db, umleitung.RECHTE),
                                   tueren=self.plugins.beitrag("tueren") if self.plugins else [], vm_stimme=vm_ansagen.kanalsprache(self.db),
                                   sperre=anrufsperre.fuer_waehlplan(self.db, d.rufnummern),
                                   ki_vorher=anrufsperre.ki_vorher(self.db, d.rufnummern, next((s["vorwahl"] for s in d.standorte if s["vorwahl"]), ""),
                                                                   eigenbuch.buecher(self.db)),
                                   menues=[self._menue_zeile(m, namen) for m in alle("SELECT * FROM menue ORDER BY id")])

    def jitsi_raeume(self) -> list[dict]:
        """Jitsi-Räume mit Nummer aus dem Dokument telrise-jitsi (Tab Jitsi), jid = Raum@MUC"""
        import jitsi
        s = self.db.get("telrise-jitsi", {})
        s = s if isinstance(s, dict) else {}
        muc = str(s.get("muc") or "")
        return [{"number": str(x["number"]), "jid": jitsi.room_jid(str(x.get("room") or ""), muc), "name": str(x.get("name") or ""),
                 "room": str(x.get("room") or "")}
                for x in s.get("rooms") or [] if isinstance(x, dict) and x.get("number") and x.get("room")]

    def video_raeume(self) -> list[dict]:
        """Videokonferenz-Räume (Dokument videokonferenz, Tab Videokonferenz)"""
        s = self.db.get("videokonferenz", {})
        s = s if isinstance(s, dict) else {}
        return [{"number": str(x["number"]), "name": str(x.get("name") or "")}
                for x in s.get("raeume") or [] if isinstance(x, dict) and x.get("number")]

    def videoraeume_schreiben(self) -> None:
        """Datei videoraeume für Kamailio (htable vk): "@ziel ip:port", dann "<nummer> 1" je Raum. Modul aus oder ohne
        KONFERENZ_SIP: leer, Geräte gehen dann über Asterisk (nur Ton)."""
        import standort_proxy
        ziel = os.environ.get("KONFERENZ_SIP", "").strip()
        zeilen = ""
        if ziel and "videokonferenz" not in modul.aus(self.db):
            zeilen = f"@ziel {ziel}\n" + "".join(f"{v['number']} 1\n" for v in self.video_raeume())
        try:
            standort_proxy._schreiben(self.datadir / "videoraeume", zeilen, 0o644)
        except OSError as e:
            print(f"Anlage: videoraeume nicht geschrieben: {e}", flush=True)

    def aufnahme_daten(self) -> dict:
        """Einstellungen der Aufzeichnung für den Wählplan (Dokument telrise-recording, ohne CME standardmäßig aus)"""
        s = self.db.get("telrise-recording", {})
        s = s if isinstance(s, dict) else {}
        ids = []
        for x in s.get("leitungen") or []:
            try:
                ids.append(int(x))
            except (TypeError, ValueError):
                pass
        return {"enabled": bool(s.get("enabled", False)), "mode": "demand" if s.get("mode") == "demand" else "always",
                "notice": bool(s.get("notice", True)), "leitungen": ids, "ansage": (self.sounds / "rec-notice.wav").exists()}

    def ansage_fuer_raum(self) -> None:
        """Ein Raum soll aufzeichnen, die Ansage „wird aufgezeichnet“ ist an, ihre Datei fehlt aber: Standardtext vorlesen.
        Sonst gingen die Teilnehmer ohne Hinweis in den aufgezeichneten Raum. Geht das nicht, wird nicht gespeichert."""
        a = self.aufnahme_daten()
        if not (a["enabled"] and a["mode"] == "always" and a["notice"]) or a["ansage"] or not self.aufnahmen:
            return
        import recording
        tts = self.db.get("telrise-recording", {}).get("notice_tts")
        tts = tts if isinstance(tts, dict) else {}
        try:
            self.aufnahmen.notice(recording.DEFAULT_NOTICE, tts.get("voice"), tts.get("speed"))
        except Exception as e:  # noqa: BLE001 – Piper und ffmpeg
            raise AnlageError(f"Die Ansage „wird aufgezeichnet“ fehlt und lässt sich nicht erzeugen ({e}). "
                              "Ansage im Tab Aufzeichnung anlegen oder ausschalten.") from None

    def ansage_datei(self, mid: int) -> Path:
        """Mit CME heißen die Ansagen im selben Ordner ivr-<id>.wav (vmapps), deshalb ein eigener Name"""
        return self.sounds / f"menue-{mid}.wav"

    def satz_dateien(self, mid: int) -> list[str]:
        """Vorhandene Sätze der Spracherkennung eines Menüs (Dateinamen ohne Endung)"""
        return sorted(p.stem for p in self.sounds.glob(f"menue-{mid}-*.wav"))

    def _menue_zeile(self, z: dict, namen: dict[str, str]) -> dict:
        """Menü wie mit CME, dazu ansage (WAV vorhanden), ansage_veraltet (sie gehört zu einem anderen Text, oder ein Satz
        der Spracherkennung fehlt oder ist veraltet). Nur intern: erzeugt (tts, aus dem die WAV entstand), erzeugt_saetze
        (Datei -> menue.satz_stempel), satz_dateien (vorhandene Sätze)."""
        m = {**json.loads(z["inhalt"]), "id": z["id"], "name": z["name"], "number": z["nummer"]}
        m["ansage"] = self.ansage_datei(z["id"]).exists()
        m["satz_dateien"] = self.satz_dateien(z["id"])
        m["ansage_veraltet"] = bool(m["ansage"] and m.get("erzeugt") != m.get("tts")
                                    or menue.saetze_offen("menue", m, namen, set(m["satz_dateien"]).__contains__))
        return m

    @staticmethod
    def menue_nutzer(d: waehlplan.Daten, ziel: str, arten=("dial", "voicemail")) -> list[str]:
        """Menüs, die zu dieser Nummer durchstellen oder auf ihr Postfach zeigen"""
        return [f"Menü {m['name']}" for m in d.menues
                if any(a.get("action") in arten and a.get("target") == ziel
                       for a in [*m["keys"].values(), m.get("on_timeout") or {}, m.get("on_invalid") or {}])]

    def postfaecher(self, d: waehlplan.Daten) -> list[dict]:
        """Für die Oberfläche: ohne PIN, mit Zahl der Nachrichten"""
        out = []
        for p in d.postfaecher:
            neu, alt = self.nachrichtenstand([p["nummer"]])
            out.append({"nummer": p["nummer"], "eingeschaltet": bool(p["eingeschaltet"]), "sekunden": p["sekunden"],
                        "email": p["email"], "neu": neu, "alt": alt})
        return out

    def verbraucht(self) -> dict[int, int]:
        """Leitung -> heute abgehend vertelefonierte Sekunden, beendete Gespräche"""
        try:
            text = self.ami.command("database show minuten") if self.ami else ""
        except OSError:
            return {}
        return {int(m[1]): int(m[3]) for m in RE_MINUTEN.finditer(text) if m[2] == time.strftime("%Y%m%d")}

    def anzeige(self, leitungen: list) -> tuple[dict[int, str], dict[int, int]]:
        """(Zustand, heute verbrauchte Sekunden) je Leitung für die Oberfläche: in Bereitschaft die des aktiven Servers"""
        fremd = [self.redundanz.fremd(k) if self.redundanz else None for k in ("leitungen", "verbraucht")]
        if all(isinstance(f, dict) for f in fremd):
            return {int(k): str(v) for k, v in fremd[0].items()}, {int(k): int(v) for k, v in fremd[1].items()}
        return self.zustand(leitungen), self.verbraucht() if leitungen else {}

    def stand_melden(self) -> None:
        """Asterisk sagen, welche Leitungen nicht gehen: Der Notruf versucht sie zuletzt (Kontext notruf)"""
        if not self.halten or not (leitungen := self.daten().leitungen):
            return
        ami = self.halten.ami
        stand = self.zustand(leitungen, lambda b: ami.action("Command", Command=b).get("Output", ""))
        for i, z in stand.items():
            if z and z != "meldet sich an":
                ami.dbput("leitung-weg", str(i), "1" if z in ("nicht erreichbar", "abgelehnt") else "0")

    def zustand(self, leitungen: list, befehl=None) -> dict[int, str]:
        """Leitung -> angemeldet, meldet sich an, abgelehnt, nicht erreichbar, ohne Anmeldung oder "" (unbekannt)"""
        if not leitungen or not self.ami:
            return {}
        if self.passiv:
            return {l["id"]: "am anderen Server" if l["anmelden"] else "" for l in leitungen}
        befehl = befehl or self.ami.command
        try:
            an = {int(m[1]): m for m in RE_ANMELDUNG.finditer(befehl("pjsip show registrations"))}
            da = {int(m[1]): m[2] for m in RE_CONTACT.finditer(befehl("pjsip show contacts"))}
        except OSError:
            return {}
        out = {}
        for l in leitungen:
            i = l["id"]
            if not l["anmelden"]:
                out[i] = {"Avail": "ohne Anmeldung", "Unavail": "nicht erreichbar"}.get(da.get(i), "")      # sonst: noch nicht geprüft
            elif i in an:
                # „Rejected“ zeigt Asterisk auch, wenn niemand antwortet. Nur nach einer echten Ablehnung wartet es
                # länger als ohne Antwort (waehlplan.pausen); kurz vor dem nächsten Versuch bleibt es bei der letzten Ablehnung
                # (gemerkt bis zum Ergebnis des nächsten Versuchs; zustand() läuft alle 10 s).
                _, status, rest, vorbei = an[i].groups()
                warten = 0 if vorbei else int(rest or 0)
                if status == "Rejected" and warten > waehlplan.pausen(l)[0]:
                    self.abgelehnt[i] = time.monotonic()
                elif status != "Rejected":
                    self.abgelehnt.pop(i, None)
                out[i] = ("angemeldet" if status == "Registered" else
                          "abgelehnt" if status == "Stopped" or (status == "Rejected" and
                                                                 time.monotonic() - self.abgelehnt.get(i, -1e9) < waehlplan.pausen(l)[0] + 15)
                          # Nach Start und Änderung wartet Asterisk kurz mit dem ersten Versuch. Das ist kein Ausfall.
                          else "meldet sich an" if status == "Unregistered" and (not vorbei or int(rest) <= 4)
                          else "nicht erreichbar")
        self._rand_zustand(leitungen, out)
        return out

    def _rand_zustand(self, leitungen: list, out: dict) -> None:
        """Leitungen am Rand-Proxy: Zustand aus der Meldung des Rands und dem Tunnel (rand_leitung_zustand). Ohne Rand
        oder ohne Leitung dort bleibt out unverändert."""
        try:
            orte = self.daten().standorte
        except (sqlite3.Error, OSError):
            return
        # Zwei Rands: Die Leitungen hängen am ersten, es zählen Tunnel und Meldung des aktiven
        v = rand_paar.verteilung(orte)
        if v["primaer"] is None or not any(l.get("standort") == v["primaer"] for l in leitungen):
            return
        rand = next(s for s in orte if s["id"] == (v["aktiv"] or v["primaer"]))
        import standort_proxy
        import standort_status
        jetzt = time.time()
        tunnel = standort_status.tunnel(rand, standort_status.wg_status(self.datadir, jetzt), jetzt)
        meldung = standort_proxy.meldung(rand["id"])
        ersatz = getattr(self, "ersatz", None)
        im_ersatz = ersatz.angemeldet() if ersatz else set()
        for l in leitungen:
            if l.get("standort") == v["primaer"]:
                out[l["id"]] = rand_leitung_zustand(l, out.get(l["id"], ""), tunnel, meldung, l["id"] in im_ersatz, jetzt)

    def einstellungen(self) -> dict:
        e = self.db.get("telrise-anlage", {})
        return {"hinweis_ruf": e.get("hinweis_ruf", True) is not False, "amt": e.get("amt") is True,
                "fuer_nummer": e.get("fuer_nummer") if e.get("fuer_nummer") in ("durchwahl", "ganz", "aus") else "durchwahl"}

    def geraete(self, nummer: str) -> list[dict]:
        return [{"name": k, "art": v.get("art", "app"), **({"admin": True} if v.get("admin") is True else {}),
                 **({"cisco": {x: v["cisco"][x] for x in ("modell", "typ", "mac", "port", "template", "sicher", "modul")
                               if x in v["cisco"]},
                                  "leitungen": [{"nummer": l["nummer"], "name": l["name"]} for _, l in zusatzleitungen({k: v})]}
                    if v.get("cisco") else {})}
                for k, v in sorted(self.db.get("telrise-phoneapp-mobile", {}).items()) if v.get("number") == nummer]

    def telefone(self) -> dict[str, str]:
        """Tischtelefon -> Nummer; weitere Leitungen eines Cisco-Telefons unter ihrem eigenen Namen"""
        m = self.db.get("telrise-phoneapp-mobile", {})
        return {**{k: v.get("number", "") for k, v in m.items() if v.get("art") == "telefon"},
                **{l["name"]: l["nummer"] for _, l in zusatzleitungen(m)}}

    def leitungen_am_telefon(self, nummer: str) -> list[dict]:
        """Cisco-Telefone, an denen die Nummer eine weitere Leitung ist"""
        return [{"geraet": g, "name": l["name"]} for g, l in zusatzleitungen(self.db.get("telrise-phoneapp-mobile", {}))
                if l["nummer"] == nummer]

    def nachrichtenstand(self, nummern: list[str]) -> tuple[int, int]:
        """(neue, alte) in diesen Postfächern zusammen"""
        ordner = [m["folder"] for nr in nummern for m in list_messages(self.spool, nr)]
        return ordner.count("INBOX"), ordner.count("Old")

    def numbers(self) -> list[dict]:
        return [{"number": a["nummer"], "name": a["name"]} for a in self.daten().anschluesse]

    def device_number(self, ziel: str) -> str:
        if not any(a["nummer"] == ziel for a in self.daten().anschluesse):
            raise AppError(f"Einen Anschluss {ziel} gibt es nicht.")
        return ziel

    prepare_device = device_number         # in Asterisk ist je Gerät nichts einzurichten

    def app_held(self, number: str, call_id: str, device: str, held: bool, dlg: dict) -> int:  # noqa: ARG002
        # Die Mitteilung kommt aus halten.py, sie braucht die Tags von Asterisk. Hier zählt nur, welches Gerät hält.
        if self.halten:
            self.halten.holder(call_id, device, held)
        return 0

    # ---------- Asterisk ----------

    def schreiben(self) -> None:
        """Dateien für Asterisk schreiben. Es lädt nur neu, was sich geändert hat oder das letzte Mal scheiterte."""
        with self.lock:
            try:
                # ausgeschaltete Module: ihre Daten bleiben, gehen aber nicht in den Wählplan (Leitungen betrifft das nicht)
                d = modul.fuer_waehlplan(self.daten(), modul.aus(self.db))
                for name, text, rechte in (
                        ("pjsip_anlage.conf", waehlplan.pjsip(self.daten(klartext=True), self.host_ip, self.medien_ip), 0o640),
                        ("mailboxes.conf", waehlplan.mailboxes(d), 0o640),
                        ("musiconhold.conf", waehlplan.musiconhold(d), 0o644),
                        ("queues.conf", waehlplan.queues(d), 0o644),
                        ("confbridge_anlage.conf", waehlplan.confbridge(d), 0o644),
                        ("extensions_anlage.conf", waehlplan.extensions(d), 0o644)):
                    datei = self.dir / name
                    if datei.exists() and datei.read_text(encoding="utf-8") == text:
                        continue
                    tmp = self.dir / f".{name}.tmp"
                    tmp.unlink(missing_ok=True)
                    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, rechte), "w", encoding="utf-8") as f:
                        f.write(text)
                    self.offen.add(name)
                    tmp.replace(datei)
                if self.ami:
                    for name in NEULADEN:
                        if name in self.offen:
                            self.ami.command(NEULADEN[name])
                            self.offen.discard(name)
                self.meldung = "" if not self.offen or self.ami or self.demo else "VM_AMI_SECRET ist nicht gesetzt, Asterisk lädt Änderungen nicht."
            except OSError as e:
                self.offen = self.offen or {"extensions_anlage.conf"}      # damit nachholen() es wieder versucht
                self.meldung = f"Asterisk hat die Änderung noch nicht übernommen ({e}). telrise versucht es weiter."
                print(f"Anlage: {self.meldung}", flush=True)
        self.leitungen_schreiben()
        self.videoraeume_schreiben()

    def leitungen_schreiben(self) -> None:
        """Datei leitungen für Kamailio (htable lip): "<ip> <leitung>" je Adresse einer Leitung ohne Anmeldung.
        Kamailio nimmt Anrufe ohne line-Parameter nur von dort an. Lässt sich ein Name nicht auflösen, bleiben seine
        zuletzt bekannten Adressen (Hinweis „warn“). Außerhalb von self.lock: das Auflösen kann dauern."""
        if self.demo:
            return
        with self.leitungen_lock:
            self.aufgeloest = time.monotonic()
            fehlt, neu = set(), {}

            def adressen(host: str) -> list[str]:
                try:
                    a = [x for x in aufloesen(host) if re.fullmatch(r"[0-9]{1,3}(\.[0-9]{1,3}){3}", x)]
                    if not a:
                        raise OSError("keine IPv4-Adresse")
                except OSError as e:
                    if host not in self.unaufloesbar:
                        print(f"Anlage: Leitung {host} nicht auflösbar ({e}), alte Adressen bleiben", flush=True)
                    fehlt.add(host)
                    a = self.leitung_adressen.get(host, [])
                neu[host] = a
                return a
            try:
                zeilen = waehlplan.leitungen_ohne_anmeldung(self.daten(), adressen)
            except sqlite3.Error as e:
                print(f"Anlage: Leitungen nicht gelesen ({e})", flush=True)
                return
            self.leitung_adressen, self.unaufloesbar = neu, fehlt
            import standort_proxy
            try:
                standort_proxy._schreiben(self.datadir / "leitungen", "".join(f"{ip} {i}\n" for ip, i in zeilen), 0o644)
            except OSError as e:
                print(f"Anlage: Datei leitungen nicht beschreibbar ({e})", flush=True)

    def anmelden(self, key: str) -> None:
        """Leitung nach geändertem Zugang gleich neu anmelden; sie ist dabei kurz nicht erreichbar. Ein neues Kennwort benutzt Asterisk sonst erst beim nächsten Auffrischen,
        und ein falsches fiele bis dahin nicht auf."""
        d = self.daten()
        l = next((l for l in d.leitungen if str(l["id"]) == key), None)
        # Am Rand meldet der Rand an; die Zentrale nur im Ersatz oder mit Mehrfachanmeldung (dann gibt es registration)
        if not self.ami or self.offen or not l or not l["anmelden"] or not l["kennwort_lesbar"] \
                or (waehlplan.ueber_rand(d, l) and not waehlplan.direkt_anmelden(d, l)):
            return
        try:
            self.ami.command(f"pjsip send register leitung-{l['id']}")
        except OSError as e:
            print(f"Anlage: Leitung {key} nicht neu angemeldet ({e})", flush=True)

    # ---------- Ersatz Zentrale (Rand-Proxy) ----------

    def _ersatz_stand(self) -> dict:
        return {**self.ersatz.stand(), "tunnel_weg": self._tunnel_weg, "direkt": sorted(self._direkt)}

    def _ersatz_laden(self) -> None:
        """Stand vom letzten Lauf: Eine Leitung im Ersatz bleibt ab dem ersten schreiben() angemeldet (ohne die Datei
        fehlte die registration, Asterisk ließe sie fallen, und bis zum erneuten Ersatz wäre niemand beim Anbieter
        angemeldet); die Zeiten (Tunnel weg seit, stabil seit, abgegeben um) laufen weiter."""
        try:
            j = json.loads(self._ersatz_datei.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (OSError, ValueError) as e:
            print(f"Anlage: Ersatz Zentrale: Stand nicht lesbar ({type(e).__name__})", flush=True)
            return
        if not isinstance(j, dict):
            return
        try:            # gültiges JSON mit falschen Typen darf den Start nicht verhindern
            self.ersatz.laden(j)
        except Exception as e:  # noqa: BLE001
            print(f"Anlage: Ersatz Zentrale: Stand unbrauchbar ({type(e).__name__})", flush=True)
            self.ersatz.laden({})
        try:
            t = j.get("tunnel_weg")
            self._tunnel_weg = float(t) if isinstance(t, (int, float)) and not isinstance(t, bool) else None
            self._direkt = frozenset(l for l in j.get("direkt") or [] if isinstance(l, int) and not isinstance(l, bool))
        except Exception as e:  # noqa: BLE001
            print(f"Anlage: Ersatz Zentrale: Stand unbrauchbar ({type(e).__name__})", flush=True)
            self._tunnel_weg, self._direkt = None, frozenset()
        self._ersatz_gespeichert = self._ersatz_stand()
        if self.ersatz.angemeldet() or self._direkt:
            print(f"Anlage: Ersatz Zentrale vom letzten Lauf übernommen (Leitungen "
                  f"{', '.join(str(i) for i in sorted(self.ersatz.angemeldet() | self._direkt))})", flush=True)

    def _ersatz_speichern(self) -> None:
        """Nur bei Änderung; atomar, 0600 (keine Kennwörter, aber Betriebszustand)"""
        stand = self._ersatz_stand()
        if stand == self._ersatz_gespeichert:
            return
        tmp = self._ersatz_datei.with_name(self._ersatz_datei.name + ".neu")
        try:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(stand, f)
            os.chmod(tmp, 0o600)
            os.replace(tmp, self._ersatz_datei)
            self._ersatz_gespeichert = stand
        except OSError as e:
            print(f"Anlage: Ersatz Zentrale: Stand nicht gespeichert ({type(e).__name__})", flush=True)

    def ersatz_pruefen(self, jetzt: float, wg: dict | None) -> None:
        """Ein Takt: Tunnelzustand des Rands aus wg/status.json (standort_status.wg_status), Ersatz weiterschalten und
        Asterisk anpassen. wg None oder kein gekoppelter Rand: nichts ändern (unbekannt ist kein Ausfall).
        Zwei Rands: weg erst, wenn beide weg sind (sonst hält der andere die Leitungen, paar_pruefen)."""
        import standort_status
        d = self.daten()
        rands = [s for s in d.standorte if s.get("art") == "rand" and s.get("proxy") and s.get("wg_pub")]
        rand = min((s["id"] for s in d.standorte if s.get("art") == "rand"), default=None) if rands else None
        kandidaten = ersatz_kandidaten(d)
        if rand is None or wg is None:
            if rand is None:
                self._tunnel_weg = None
            if not (rand is None and self.ersatz.angemeldet()):
                return self._ersatz_speichern()
            tunnel = "ok"              # Rand entkoppelt oder gelöscht: alles abgeben (kandidaten ist dann leer)
        else:
            alle = {standort_status.tunnel(s, wg, jetzt) for s in rands}
            tunnel = "ok" if "ok" in alle else "unbekannt" if "unbekannt" in alle else "weg"
        if tunnel == "weg":
            if self._tunnel_weg is None:
                self._tunnel_weg = jetzt
        elif tunnel == "ok":
            self._tunnel_weg = None
        else:
            return
        # Mehrfachanmeldung: die Zentrale ist ohnehin angemeldet; abgehend direkt, solange der Tunnel weg ist
        direkt = frozenset(l["id"] for l in d.leitungen if rand and l["standort"] == rand and l.get("mehrfach")
                           and l["anmelden"]) if self._tunnel_weg is not None else frozenset()
        vorher = self.ersatz.angemeldet()
        jetzt_an = self.ersatz.takt(jetzt, self._tunnel_weg, kandidaten)
        if jetzt_an != vorher or direkt != self._direkt:
            if direkt != self._direkt:
                print(f"Anlage: Leitungen mit Mehrfachanmeldung am Proxy gehen {'direkt' if direkt else 'wieder über den Proxy'} "
                      f"hinaus ({', '.join(str(i) for i in sorted(direkt ^ self._direkt))})", flush=True)
            self._direkt = direkt
            self.ersatz_anwenden(vorher, frozenset(jetzt_an))
        # erst nach dem Abmelden: Stirbt telrise dazwischen, gilt die Leitung beim Start noch als im Ersatz und wird im
        # nächsten Takt sauber abgegeben (erst abmelden, dann ersatz_aktiv noch ERSATZ_FREIGABE s)
        self._ersatz_speichern()

    def ersatz_anwenden(self, vorher: frozenset, nachher: frozenset) -> None:
        """Abgegebene Leitungen erst abmelden (der Abschnitt registration muss dafür noch da sein), dann die Dateien neu
        schreiben und neue anmelden. Das Kürzel des Rands steht nie im Protokoll, nur die Nummer der Leitung."""
        weg, neu = vorher - nachher, nachher - vorher
        for l in sorted(weg):
            print(f"Anlage: Tunnel zum Proxy steht wieder, Leitung {l} an den Proxy zurückgegeben", flush=True)
            if self.ami:
                try:
                    self.ami.command(f"pjsip send unregister leitung-{l}")
                except OSError as e:
                    print(f"Anlage: Leitung {l} nicht abgemeldet ({e})", flush=True)
        self.schreiben()
        for l in sorted(neu):
            print(f"Anlage: Tunnel zum Proxy weg, die Zentrale meldet Leitung {l} selbst an (Ersatz Zentrale)", flush=True)
            if self.ami and not self.offen:
                try:
                    self.ami.command(f"pjsip send register leitung-{l}")
                except OSError as e:
                    print(f"Anlage: Leitung {l} nicht angemeldet ({e})", flush=True)

    def paar_pruefen(self, jetzt: float, wg: dict | None, paar, datadir: Path) -> None:
        """Zwei gekoppelte Rand-Proxys: wer hält die Leitungen (rand_paar.Paar)? Gesund = Tunnel steht und Kamailio des
        Proxys antwortet (wg.sh, erreichbar). Beim Wechsel bekommt Kamailio der Zentrale den neuen Weg, die Proxys
        erfahren es beim nächsten Abruf (höchstens 60 s)."""
        import standort_proxy
        import standort_status
        d = self.daten()
        gesund = {}
        for s in d.standorte:
            if s.get("art") == "rand" and s.get("proxy") and s.get("wg_pub"):
                t = standort_status.tunnel(s, wg, jetzt)
                gesund[s["id"]] = None if t == "unbekannt" else t == "ok" and (wg.get("erreichbar") or {}).get(s["wg_pub"], True)
        erster = min((s["id"] for s in d.standorte if s.get("art") == "rand"), default=None)
        soll = [l["id"] for l in d.leitungen if l["standort"] == erster and l["anmelden"]]

        def angemeldet(sid: int) -> bool:
            m = standort_proxy.meldung(sid)
            return bool(m) and jetzt - m["zeit"] < standort_status.ABRUF_GESUND and all(
                (m.get("leitungen") or {}).get(i) is True for i in soll)

        vorher = rand_paar.verteilung(d.standorte)
        text = paar.takt(jetzt, gesund, angemeldet)
        if text:
            print(f"Anlage: {text}", flush=True)
        if rand_paar.verteilung(d.standorte) != vorher:
            standort_proxy.dateien_schreiben(self.db.anlage(), datadir, standort_proxy.ruht(self))

    def ersatz_schleife(self, datadir: Path) -> None:
        import standort_status
        paar = rand_paar.Paar(self.dir / rand_paar.DATEI)
        while True:
            time.sleep(ERSATZ_TAKT)
            if self.passiv:         # zweiter Server in Bereitschaft: keine Tunnel, also auch kein Ausfall
                self._tunnel_weg = None
                continue
            try:
                jetzt = time.time()
                wg = standort_status.wg_status(datadir, jetzt)
                self.paar_pruefen(jetzt, wg, paar, datadir)
                self.ersatz_pruefen(jetzt, wg)
            except Exception as e:  # noqa: BLE001
                print(f"Anlage: Ersatz Zentrale: {type(e).__name__}: {e}", flush=True)

    def nachholen(self) -> None:
        while True:
            time.sleep(NACHHOLEN)
            try:
                if self.offen and self.ami:
                    self.schreiben()
                elif time.monotonic() - self.aufgeloest >= AUFLOESEN:
                    self.leitungen_schreiben()
                self.stand_melden()
            except Exception as e:  # noqa: BLE001
                print(f"Anlage: {type(e).__name__}: {e}", flush=True)

    # ---------- Ändern ----------

    def _frei(self, d: waehlplan.Daten, nummer: str) -> None:
        if not RE_NUMMER.fullmatch(nummer) or RE_NOTRUF.fullmatch(nummer):
            raise AnlageError("Nummer: 2 bis 5 Ziffern, nicht mit 0 am Anfang und keine Notrufnummer (11x).")
        for art, liste in (("Anschluss", d.anschluesse), ("Gruppe", d.gruppen),
                           ("Menü", [{"nummer": m["number"]} for m in d.menues]),
                           ("Konferenzraum", [{"nummer": r["number"]} for r in d.konferenzen]), ("Fax", d.faxe),
                           ("Jitsi-Raum", [{"nummer": j["number"]} for j in d.jitsi]),
                           ("Videokonferenz", [{"nummer": v["number"]} for v in d.video]),
                           ("Warteschlange", [{"nummer": q["number"]} for q in d.warteschlangen]),
                           ("KI-Empfang", [{"nummer": d.ki_nummer}] if d.ki_nummer else [])):
            if any(x["nummer"] == nummer for x in liste):
                raise AnlageError(f"Die Nummer {nummer} gibt es schon ({art}).")

    def _anschluss_mail(self, c, d: waehlplan.Daten, nummer: str, email) -> None:
        """E-Mail des Anschlusses in der Transaktion von c speichern. Das Postfach zieht mit, wenn es dieselbe benutzt."""
        email = str(email or "").strip()
        if email and (len(email) > 200 or not RE_EMAIL.fullmatch(email)):
            raise AnlageError("E-Mail: eine einzelne Adresse.")
        local = email.lower().rpartition("@")[0]
        if raum := next((v for v in d.video if local and v.get("adresse") == local), None):
            raise AnlageError(f"Die Adresse {local}@… gehört schon zur Videokonferenz {raum['name'] or raum['number']}.")
        alle = self.db.get(ANSCHLUSS_MAIL, {})
        pf = next((p["email"] for p in d.postfaecher if p["nummer"] == nummer), "")
        if pf and pf == alle.get(nummer, pf):
            c.execute("UPDATE postfach SET email = ? WHERE nummer = ?", (email, nummer))
        if alle.get(nummer, "") != email:
            self.db.put(ANSCHLUSS_MAIL, {**{k: v for k, v in alle.items() if k != nummer}, **({nummer: email} if email else {})})

    def _umnummerieren_pruefen(self, d: waehlplan.Daten, alt: str, neu: str) -> None:
        self._frei(d, neu)
        if any(m["folder"] for m in list_messages(self.spool, neu)):
            raise AnlageError(f"Unter {neu} liegen noch Voicemails eines früheren Anschlusses.")
        if self.ami:
            for zeile in self.ami.command("core show channels concise").splitlines():
                feld = zeile.split("!")
                if len(feld) > 6 and feld[5].startswith("VoiceMail") and alt in re.split(r"[^0-9]+", feld[6]):
                    raise AnlageError(f"Das Postfach {alt} wird gerade benutzt. Bitte danach noch einmal versuchen.")

    def _vorhanden(self, liste: list, feld: str, wert, was: str) -> dict:
        x = next((x for x in liste if x[feld] == wert), None)
        if x is None:
            raise AnlageError(f"{was} {wert} gibt es nicht.")
        return x

    @staticmethod
    def _id(key) -> int | str:
        return int(key) if re.fullmatch(r"[0-9]{1,9}", str(key)) else str(key)

    def _leitung(self, c, d: waehlplan.Daten, key: str, b: dict) -> dict:
        alt = {} if key == "neu" else self._vorhanden(d.leitungen, "id", self._id(key), "Die Leitung")
        art = b.get("art", alt.get("art"))
        if art not in LEITUNG_ARTEN:
            raise AnlageError("Art: provider, siptrunk, fritzbox, sip oder trunk.")
        # andere Art: deren Vorgaben statt der alten Werte (sonst bliebe z. B. „anmelden“ der Fritz!Box an einer TK-Anlage)
        roh = {**LEITUNG_ARTEN[art], **alt, **b} if alt.get("art", art) == art else {**alt, **LEITUNG_ARTEN[art], **b}
        w = {"art": art, "name": _name(roh),
             "standort": self._vorhanden(d.standorte, "id", self._id(roh.get("standort")), "Den Standort")["id"]}
        w["host"] = str(roh.get("host") or "").strip(" ").lower()
        if not RE_HOST.fullmatch(w["host"]) or w["host"] in (self.host_ip, "localhost", "127.0.0.1"):
            raise AnlageError("Server: Name oder IP-Adresse der Gegenstelle, nicht die der eigenen Anlage.")
        proxy = str(roh.get("proxy") or "").strip(" ").lower()
        if proxy == w["host"]:
            proxy = ""
        if proxy and (not RE_HOST.fullmatch(proxy) or proxy in (self.host_ip, "localhost", "127.0.0.1")):
            raise AnlageError("Outbound Proxy: Name oder IP-Adresse ohne Port, nicht die der eigenen Anlage.")
        if proxy and any(x["id"] == w["standort"] and (x.get("art") == "rand" or x.get("proxy")) for x in d.standorte):
            raise AnlageError("Ein Outbound Proxy geht nur an einer Leitung der Zentrale, nicht an einem Standort mit Proxy.")
        for feld, (erlaubt, meldung) in LEITUNG_WAHL.items():
            if roh[feld] not in erlaubt:
                raise AnlageError(meldung)
            w[feld] = roh[feld]
        for feld, (von, bis, was) in LEITUNG_ZAHL.items():
            if not re.fullmatch(r"[0-9]{1,5}", str(roh[feld])) or not von <= int(roh[feld]) <= bis:
                raise AnlageError(f"{was}: {von} bis {bis}.")
            w[feld] = int(roh[feld])
        for feld, was in (("anmelden", "Anmelden"), ("ausland", "Ausland"), ("mehrfach", "Mehrfachanmeldung erlaubt"),
                          ("ersatz", "Ersatz Zentrale"), ("reserve", "Reserve"), ("t38", "Fax mit T.38")):
            if roh.get(feld, 0) not in (0, 1):          # auch True und False
                raise AnlageError(f"{was}: ja oder nein.")
            w[feld] = int(roh.get(feld, 0))
        if w["ersatz"] and w["mehrfach"]:
            raise AnlageError(ERSATZ_MIT_MEHRFACH)
        w["benutzer"] = str(roh["benutzer"] or "").strip(" ")
        if not re.fullmatch(r"[!-~]{0,100}", w["benutzer"]):
            raise AnlageError("Benutzername: bis 100 Zeichen ohne Leerzeichen und Umlaute.")
        # fehlt oder leer: altes behalten, null: entfernen
        pw, gesetzt = b.get("kennwort", ""), alt.get("kennwort_gesetzt", False)
        if pw is None:
            gesetzt = False
        elif pw != "":
            if not isinstance(pw, str) or len(pw) > 128 or pw != pw.strip() or not pw.isprintable():
                raise AnlageError("Kennwort: bis 128 Zeichen, keine Leerzeichen am Anfang oder Ende.")
            gesetzt = True
        if not w["benutzer"] and (w["anmelden"] or w["absender"] == "konto"):
            raise AnlageError("Benutzername fehlt.")
        if w["anmelden"] and not gesetzt:
            raise AnlageError("Kennwort fehlt.")
        if w["transport"] == "tls" and not w["anmelden"]:
            raise AnlageError(TLS_OHNE_ANMELDUNG)
        # Leitungen am Rand hängen immer am ersten; welcher der beiden sie anmeldet, entscheidet rand_paar
        rands = [x["id"] for x in d.standorte if x.get("art") == "rand"]
        if w["standort"] in rands:
            w["standort"] = min(rands)
        # Am Rand meldet der Rand-Proxy die Leitung an; TLS und Leitungen ohne Anmeldung kann er nicht (Entscheidung R5)
        if any(x["id"] == w["standort"] and x.get("art") == "rand" for x in d.standorte) and (w["transport"] == "tls" or not w["anmelden"]):
            raise AnlageError(RAND_NUR_UDP_TCP)
        orte = self._leitung_orte_pruefen(d, w, roh.get("orte"), "orte" in b)
        if w["gerufen"] == "fest" and len([r for r in d.rufnummern if r["leitung"] == alt.get("id")]) > 1:
            raise AnlageError("„fest“ geht nur, wenn die Leitung höchstens eine Rufnummer hat.")
        if pw != "":
            try:
                w["kennwort"] = self.geheim.zu(pw) if pw else None
            except OSError as e:
                raise AnlageError(f"Das Kennwort lässt sich nicht speichern: {e}") from None
        if alt:
            c.execute(f"UPDATE leitung SET {', '.join(f'{k} = :{k}' for k in w)} WHERE id = :id", {**w, "id": alt["id"]})
            self._leitung_proxy(alt["id"], proxy)
            self._leitung_orte(alt["id"], orte)
            return {"zugang": pw != "" or proxy != alt["proxy"] or any(w[k] != alt[k] for k in ("host", "port", "transport", "benutzer", "anmelden"))}
        lid = c.execute(f"INSERT INTO leitung ({', '.join(w)}) VALUES ({', '.join(':' + k for k in w)})", w).lastrowid
        self._leitung_proxy(lid, proxy)
        self._leitung_orte(lid, orte)
        return {"id": lid}

    @staticmethod
    def nummern_liste(text, vorwahl: str = "") -> list[str]:
        """Rufnummern der Leitung: durch Komma, Semikolon oder Zeilenwechsel getrennt, als E.164"""
        if isinstance(text, list):
            text = ",".join(str(x) for x in text)
        aus = []
        for roh in re.split(r"[,;\n]+", str(text or "")):
            t = re.sub(r"[\s/()\-.]", "", roh)
            if not t:
                continue
            if re.fullmatch(r"49[1-9][0-9]{6,13}", t):      # sipgate und andere schreiben ohne +
                t = "+" + t
            nr = waehlplan.e164(t, vorwahl)
            if not RE_E164.fullmatch(nr):
                raise AnlageError(f"Rufnummern: {roh.strip()} ist keine Rufnummer (mit Vorwahl, z. B. +4930271111 oder 03027 1111).")
            if nr not in aus:
                aus.append(nr)
        if len(aus) > 1000:
            raise AnlageError("Rufnummern: höchstens 1000 je Leitung.")
        return aus

    def _leitung_proxy(self, lid: int, proxy: str) -> None:
        alle = self.db.get(LEITUNG_PROXY, {})
        if alle.get(str(lid), "") != proxy:
            alle.pop(str(lid), None)
            self.db.put(LEITUNG_PROXY, {**alle, **({str(lid): proxy} if proxy else {})})

    @staticmethod
    def _leitung_orte_pruefen(d: waehlplan.Daten, w: dict, roh, neu: bool) -> list[int]:
        """Standorte, deren Proxy die Leitung ohne Zentrale selbst beim Anbieter anmeldet (standort_notbetrieb). Ohne
        Mehrfachanmeldung keine; gespeicherte, die nicht mehr passen, fallen weg, neu gewählte werden abgelehnt."""
        try:
            ids = sorted({int(i) for i in roh or []})
        except (TypeError, ValueError):
            raise AnlageError("Standorte der Leitung: Liste der Standorte.") from None
        gibt = {s["id"] for s in d.standorte if s.get("art") != "rand"}
        if neu and set(ids) - gibt:
            raise AnlageError("Den Standort gibt es nicht.")
        ids = [i for i in ids if i in gibt and i != w["standort"]]
        if not ids:
            return []
        if not w["mehrfach"]:
            if neu:
                raise AnlageError("Eine Leitung an weiteren Standorten braucht „Mehrfachanmeldung erlaubt“.")
            return []
        if w["transport"] == "tls" or not w["anmelden"]:
            if neu:
                raise AnlageError("Standort-Proxys können nur Leitungen mit Anmeldung über UDP oder TCP anmelden.")
            return []
        if any(s["id"] == w["standort"] and s.get("art") != "rand" and s.get("proxy") for s in d.standorte):
            if neu:
                raise AnlageError("Eine Leitung an einem Standort mit Proxy (z. B. die Fritz!Box dort) gibt es nur an diesem Standort.")
            return []
        return ids

    def _leitung_orte(self, lid: int, orte: list[int]) -> None:
        alle = self.db.get(LEITUNG_ORTE, {})
        if alle.get(str(lid), []) != orte:
            alle.pop(str(lid), None)
            self.db.put(LEITUNG_ORTE, {**alle, **({str(lid): orte} if orte else {})})

    def leitung_nummern(self, d: waehlplan.Daten, lid: int) -> list[str]:
        """Rufnummern einer Leitung: die eingetragenen und die, die schon jemandem zugeordnet sind"""
        da = self.db.get(LEITUNG_NUMMERN, {}).get(str(lid), [])
        return da + [r["e164"] for r in d.rufnummern if r["leitung"] == lid and r["e164"] not in da]

    def _nummer_merken(self, r: dict | None) -> None:
        """Rufnummer, die ein Anschluss oder Fax abgibt: bleibt bei ihrer Leitung und steht wieder zur Auswahl"""
        alle = self.db.get(LEITUNG_NUMMERN, {})
        if r and r["e164"] not in alle.get(str(r["leitung"]), []):
            self.db.put(LEITUNG_NUMMERN, {**alle, str(r["leitung"]): alle.get(str(r["leitung"]), []) + [r["e164"]]})

    def _leitung_fuer(self, d: waehlplan.Daten, e164: str, b: dict, ausser: str | None = None) -> dict:
        """Leitung einer Rufnummer (Rufnummer- und Anschluss-Formular); ausser: Rufnummer, die dabei wegfällt"""
        l = self._vorhanden(d.leitungen, "id", self._id(b.get("leitung")), "Die Leitung")
        if l["gerufen"] == "fest" and any(r["leitung"] == l["id"] and r["e164"] not in (e164, ausser) for r in d.rufnummern):
            raise AnlageError(f"Die Leitung {l['name']} meldet die gerufene Nummer nicht, sie kann nur eine Rufnummer haben. "
                              "Bei einem SIP-Trunk in der Leitung „Rufnummer steht im To“ wählen.")
        return l

    @staticmethod
    def eigene_rufnummer(d: waehlplan.Daten, a: dict) -> dict | None:
        """Rufnummer des Anschlusses: abgehend, wenn diese Rufnummer auf ihn zeigt (sonst ist abgehend nur die Nummer nach draußen)"""
        return next((r for r in d.rufnummern if a["abgehend"] and r["e164"] == a["abgehend"] and r["ziel"] == a["nummer"]), None)

    @staticmethod
    def _abgehend_nutzer(d: waehlplan.Daten, e164: str, ohne: str) -> list[str]:
        """Wer e164 als Nummer nach draußen hat, außer dem Anschluss oder Fax ohne (die Zeile darf dann nicht wegfallen)"""
        return ([f"Anschluss {a['nummer']}" for a in d.anschluesse if a["abgehend"] == e164 and a["nummer"] != ohne]
                + [f"Fax {f['nummer']}" for f in d.faxe if f["abgehend"] == e164 and f["nummer"] != ohne])

    def _anschluss_rufnummer(self, c, d: waehlplan.Daten, key: str, b: dict, abgehend: str | None) -> str | None:
        """Feld rufnummer des Anschluss- und Fax-Formulars: Zeile in rufnummer mit Ziel = key, abgehend = diese Rufnummer.
        Fehlt das Feld, bleibt alles; leer nimmt die eigene Rufnummer weg. umziehen: auch, wenn sie bisher woanders
        klingelt (die Oberfläche hat gefragt). Rückgabe: abgehend"""
        alt = next((self.eigene_rufnummer(d, a) for a in d.anschluesse + list(d.faxe) if a["nummer"] == key), None)
        if "rufnummer" not in b:
            return alt["e164"] if alt else abgehend
        e164 = str(b.get("rufnummer") or "").strip()
        if e164:
            if not RE_E164.fullmatch(e164):
                raise AnlageError("Rufnummer: mit Landesvorwahl, zum Beispiel +4930271111.")
            r = next((r for r in d.rufnummern if r["e164"] == e164), None)
            if r and r["ziel"] != key and b.get("umziehen") is not True:
                raise AnlageError(f"Die Rufnummer {e164} gehört schon zu {r['ziel']}.")
            if not b.get("leitung"):         # die Oberfläche nennt sie, sonst gilt die, bei der die Nummer eingetragen ist
                lid = r["leitung"] if r else next((x["id"] for x in d.leitungen if e164 in self.leitung_nummern(d, x["id"])), None)
                if lid is None:
                    raise AnlageError(f"Die Rufnummer {e164} ist bei keiner Leitung eingetragen.")
                b = {**b, "leitung": lid}
            l = self._leitung_fuer(d, e164, b, alt and alt["e164"])
        if alt and alt["e164"] != e164:
            if stoert := self._abgehend_nutzer(d, alt["e164"], key):
                raise AnlageError("Wird noch benutzt: " + ", ".join(stoert) + f" (Nummer nach draußen {alt['e164']}).")
            c.execute("DELETE FROM rufnummer WHERE e164 = ? AND ziel = ?", (alt["e164"], key))
        if not e164:
            return None if alt and abgehend == alt["e164"] else abgehend
        c.execute("INSERT INTO rufnummer (e164, leitung, ziel) VALUES (?, ?, ?) ON CONFLICT (e164) DO UPDATE "
                  "SET leitung = excluded.leitung, ziel = excluded.ziel", (e164, l["id"], key))
        return e164

    def _rufnummer(self, c, d: waehlplan.Daten, key: str, b: dict, neu: bool) -> None:
        if not RE_E164.fullmatch(key):
            raise AnlageError("Rufnummer: mit Landesvorwahl, zum Beispiel +4930271111.")
        if not neu:
            self._vorhanden(d.rufnummern, "e164", key, "Die Rufnummer")
        elif any(r["e164"] == key for r in d.rufnummern):
            raise AnlageError(f"Die Rufnummer {key} gibt es schon.")
        # Feld nummer: neue Schreibweise einer vorhandenen Rufnummer (Tippfehler), fehlt es, bleibt sie
        neue = key if neu else str(b.get("nummer") or "").strip() or key
        if neue != key:
            if not RE_E164.fullmatch(neue):
                raise AnlageError("Rufnummer: mit Landesvorwahl, zum Beispiel +4930271111.")
            if any(r["e164"] == neue for r in d.rufnummern):
                raise AnlageError(f"Die Rufnummer {neue} gibt es schon.")
        l = self._leitung_fuer(d, neue, b, key)
        alt = next((r for r in d.rufnummern if r["e164"] == key), {})
        # Ersatzziel im Notbetrieb des Rands: nur ein Anschluss (der Rand kennt nur dessen Apps); fehlt das Feld, bleibt es
        nb = str(b.get("notbetrieb_an", alt.get("notbetrieb_an")) or "").strip() or None
        if nb is not None and not any(a["nummer"] == nb for a in d.anschluesse):
            raise AnlageError(f"Im Notbetrieb an: nur ein Anschluss, {nb} ist keiner.")
        ziel = str(b.get("ziel") or "")
        ki, person = waehlplan.ki_ziel(ziel)
        if ki:                      # KI-Empfang, ki:<anschluss> mit Vorauswahl der Person (kein Platz im Nummernraum)
            if person or ziel != "ki":
                self._vorhanden(d.anschluesse, "nummer", person, "Das Ziel")
        else:
            self._vorhanden(d.anschluesse + d.gruppen + list(d.faxe)
                            + [{"nummer": m["number"]} for m in d.menues + list(d.konferenzen) + list(d.jitsi) + list(d.video) + list(d.warteschlangen)],
                            "nummer", ziel, "Das Ziel")
        c.execute("INSERT INTO rufnummer (e164, leitung, ziel, notbetrieb_an) VALUES (?, ?, ?, ?) ON CONFLICT (e164) DO UPDATE "
                  "SET leitung = excluded.leitung, ziel = excluded.ziel, notbetrieb_an = excluded.notbetrieb_an",
                  (key, l["id"], ziel, nb))
        if neue != key:              # wer unter ihr nach draußen anruft, zieht mit
            c.execute("UPDATE rufnummer SET e164 = ? WHERE e164 = ?", (neue, key))
            c.execute("UPDATE anschluss SET abgehend = ? WHERE abgehend = ?", (neue, key))
            c.execute("UPDATE fax SET abgehend = ? WHERE abgehend = ?", (neue, key))

    def _postfach(self, c, d: waehlplan.Daten, key: str, b: dict) -> None:
        self._vorhanden(d.anschluesse + d.gruppen, "nummer", key, "Die Nummer")
        alt = next((p for p in d.postfaecher if p["nummer"] == key), {})
        an = b.get("eingeschaltet", bool(alt.get("eingeschaltet", True)))
        if not isinstance(an, bool):
            raise AnlageError("Postfach eingeschaltet: ja oder nein.")
        if not an and (stoert := self.menue_nutzer(d, key, ("voicemail",))):
            raise AnlageError("Wird noch benutzt: " + ", ".join(stoert) + ".")
        pin, neue_pin = alt.get("pin", ""), b.get("pin") or ""        # fehlt oder leer: alte behalten
        if neue_pin:
            if not isinstance(neue_pin, str) or not RE_PIN.fullmatch(neue_pin):
                raise AnlageError("PIN: 4 bis 10 Ziffern.")
            pin = neue_pin
        elif not pin:
            if not an:
                return                # nie eingeschaltet gewesen
            raise AnlageError("PIN fehlt, 4 bis 10 Ziffern.")
        sek = str(b.get("sekunden", alt.get("sekunden", 25)))
        if not re.fullmatch(r"[0-9]{1,3}", sek) or not 5 <= int(sek) <= 120:
            raise AnlageError("Klingelzeit: 5 bis 120 Sekunden.")
        email = b.get("email", alt.get("email", "")) or ""
        if "mail" in b:           # Tab Anlage: Schalter; die Adresse steht am Anschluss, eine eigene von der Benutzerseite bleibt
            email = (alt.get("email") or self.db.get(ANSCHLUSS_MAIL, {}).get(key) or "") if b["mail"] is True else ""
            if b["mail"] is True and not email:
                raise AnlageError("Erst am Anschluss eine E-Mail-Adresse eintragen.")
        if email and (not isinstance(email, str) or len(email) > 200 or not RE_EMAIL.fullmatch(email)):
            raise AnlageError("E-Mail: eine einzelne Adresse.")
        if neue_pin:
            # Eine am Telefon geänderte PIN steht im Spool und ginge vor. Asterisk liest sie nur neu, wenn sich
            # mailboxes.conf geändert hat, auch wenn dort dieselbe PIN steht.
            datei = self.dir / "mailboxes.conf"
            try:
                (self.spool / "default" / key / "secret.conf").unlink(missing_ok=True)
                if datei.exists():
                    os.utime(datei)
            except OSError as e:
                raise AnlageError(f"Die PIN lässt sich nicht ändern: {e}") from None
            self.offen.add(datei.name)
        c.execute("INSERT INTO postfach (nummer, eingeschaltet, pin, sekunden, email) VALUES (?, ?, ?, ?, ?) "
                  "ON CONFLICT (nummer) DO UPDATE SET eingeschaltet = excluded.eingeschaltet, pin = excluded.pin, "
                  "sekunden = excluded.sekunden, email = excluded.email", (key, int(an), pin, int(sek), email))

    def _menue(self, c, d: waehlplan.Daten, key: str, b: dict) -> dict:
        """Ergebnis: id, vorlesen = die Ansage muss (neu) entstehen"""
        alt = None if key == "neu" else self._vorhanden(d.menues, "id", self._id(key), "Das Menü")
        # Tasten und Aktionen kommen roh in den Wählplan: nur die bekannten, nur als Objekt
        tasten = b.get("keys") or {}
        if not isinstance(tasten, dict) or not all(isinstance(a, dict) or a is None for a in tasten.values()):
            raise menue.MenueFehler("Tasten: ungültige Angabe.")
        if fremd := [k for k in tasten if k not in menue.TASTEN]:
            raise menue.MenueFehler(f"Taste {fremd[0]!r} gibt es nicht, nur {''.join(menue.TASTEN)}.")
        if not all(isinstance(b.get(f), dict) or b.get(f) is None for f in ("on_timeout", "on_invalid")):
            raise menue.MenueFehler("Keine oder falsche Eingabe: ungültige Angabe.")
        ziele = {"dial": (lambda t: t in {x["nummer"] for x in [*d.anschluesse, *d.gruppen]},
                          "Durchstellen: Anschluss oder Gruppe auswählen."),
                 "voicemail": (lambda t: t in {p["nummer"] for p in d.postfaecher if p["eingeschaltet"]}, "Postfach auswählen."),
                 "conf": (lambda t: t in {str(r["id"]) for r in d.konferenzen}, "Konferenzraum auswählen."),
                 "jitsi": (lambda t: t in {j["number"] for j in d.jitsi}, "Jitsi-Raum auswählen."),
                 "queue": (lambda t: t in {q["id"] for q in d.warteschlangen}, "Warteschlange auswählen.")}

        def frei(nummer: str) -> None:
            if not alt or nummer != alt["number"]:
                self._frei(d, nummer)
        m = menue.pruefen(b, d.menues, alt, ziele, frei, nummer_pflicht=True, namen=waehlplan.namen(d))
        if alt and m["number"] != alt["number"] and (stoert := [f"Rufnummer {r['e164']}" for r in d.rufnummern if r["ziel"] == alt["number"]]):
            raise AnlageError("Wird noch benutzt: " + ", ".join(stoert) + ".")
        text, voice, speed = self.sprache.eingabe(b["tts"] if isinstance(b.get("tts"), dict) else {})
        tts = {"text": text, "voice": voice, "speed": speed}
        # gilt, bis vorlesen() eine neue WAV ablegt
        erzeugt = {k: alt[k] for k in ("erzeugt", "erzeugt_saetze") if alt and alt.get(k)}
        werte = {"nummer": m["number"], "name": m["name"], "inhalt": json.dumps(
            {**{k: m[k] for k in ("timeout", "repeats", "direct", "sprache", "namen", "keys", "on_timeout", "on_invalid")},
             "tts": tts, **erzeugt})}
        if not alt:
            return {"id": c.execute("INSERT INTO menue (nummer, name, inhalt) VALUES (:nummer, :name, :inhalt)", werte).lastrowid,
                    "vorlesen": True}
        c.execute("UPDATE menue SET nummer = :nummer, name = :name, inhalt = :inhalt WHERE id = :id", {**werte, "id": alt["id"]})
        # nicht alt["tts"]: Der steht nach gescheiterter Sprachausgabe schon auf dem neuen Text, die WAV nicht
        return {"id": alt["id"], "vorlesen": alt.get("erzeugt") != tts or not alt["ansage"]}

    def _konferenz(self, c, d: waehlplan.Daten, key: str, b: dict) -> dict:
        alt = None if key == "neu" else self._vorhanden(d.konferenzen, "id", self._id(key), "Der Konferenzraum")
        name, nummer = _name(b), str(b.get("number") or "")
        if not alt or nummer != alt["number"]:
            self._frei(d, nummer)
        # Menüs springen per ID (conf-<id>), die Nummer ist ihnen gleich; nur Rufnummern zeigen auf die Nummer
        if alt and nummer != alt["number"] and (stoert := [f"Rufnummer {x['e164']}" for x in d.rufnummern if x["ziel"] == alt["number"]]):
            raise AnlageError("Wird noch benutzt: " + ", ".join(stoert) + ".")
        try:
            inhalt = konferenz.einstellungen(b, warteschlange.klassen(d.musik))
        except konferenz.KonferenzFehler as e:
            raise AnlageError(str(e)) from None
        # nur ohne CME, dort gibt es das Feld nicht; fehlt es in der Eingabe, bleibt der Wert
        inhalt["aufzeichnen"] = bool(b["aufzeichnen"] if "aufzeichnen" in b else alt and alt.get("aufzeichnen"))
        werte = {"nummer": nummer, "name": name, "inhalt": json.dumps(inhalt)}
        if not alt:
            return {"id": c.execute("INSERT INTO konferenz (nummer, name, inhalt) VALUES (:nummer, :name, :inhalt)", werte).lastrowid}
        c.execute("UPDATE konferenz SET nummer = :nummer, name = :name, inhalt = :inhalt WHERE id = :id", {**werte, "id": alt["id"]})
        return {"id": alt["id"]}

    @classmethod
    def raum_nutzer(cls, d: waehlplan.Daten, r: dict) -> list[str]:
        """Rufnummern, die auf die Nummer des Raums zeigen, und Menüs mit Aktion conf auf ihn"""
        return ([f"Rufnummer {x['e164']}" for x in d.rufnummern if x["ziel"] == r["number"]]
                + cls.menue_nutzer(d, str(r["id"]), ("conf",)))

    def konferenzen_aussen(self, d: waehlplan.Daten) -> list[dict]:
        """Räume für die Oberfläche, dazu aktiv = Teilnehmer jetzt"""
        aktiv = self.konferenz_aktiv()
        return [{k: r[k] for k in ("id", "name", "number", "pin", "mpin", "max", "music", "announce")}
                | {"aufzeichnen": bool(r.get("aufzeichnen")), "aktiv": aktiv.get(f"telrise-{r['id']}", 0)} for r in d.konferenzen]

    def konferenz_aktiv(self) -> dict[str, int]:
        """Teilnehmer je Raum (telrise-<id>); ohne AMI oder bei Fehler leer"""
        if not self.ami:
            return {}
        try:
            return konferenz.teilnehmer(self.ami.command("confbridge list"))
        except OSError:
            return {}

    def ansage(self, mid: int) -> str:
        """Ansage erneut erzeugen (Knopf im Editor), dazu fehlende oder veraltete Sätze. Ergebnis: "" oder warum nicht"""
        return self.vorlesen(mid, True)[0]

    def vorlesen(self, mid: int, ansage: bool) -> tuple[str, bool]:
        """sounds/menue-<id>.wav aus dem Text des Menüs vorlesen (ansage: ja), dazu die fehlenden oder veralteten Sätze der
        Spracherkennung (menue-<id>-<v|f>-<ext>.wav); Sätze, die das Menü nicht mehr braucht, gehen. Ergebnis: Fehler ("" =
        keiner) und ob sich eine Datei geändert hat. Was nicht ging, bleibt beim Alten. Ohne die Sperre: Das erste Laden
        einer Stimme dauert lange. Hat inzwischen ein anderes Speichern den Text geändert, verfällt das Ergebnis; die
        Ansage zu dessen Text erzeugt dieses."""
        d = self.daten()
        m = next((m for m in d.menues if m["id"] == mid), None)
        if m is None:
            return f"Das Menü {mid} gibt es nicht.", False
        namen = waehlplan.namen(d)
        offen = menue.saetze_offen("menue", m, namen, set(m["satz_dateien"]).__contains__)
        soll = menue.satz_texte("menue", m, namen)
        if not ansage and not offen and set(m["satz_dateien"]) <= set(soll):
            return "", False
        tts, neu, fehler = m.get("tts"), {}, ""

        def tmp(name: str) -> Path:
            return self.sounds / f".{name}-{os.getpid()}-{threading.get_ident()}.tmp"
        try:
            if ansage:
                text, voice, speed = self.sprache.eingabe(tts or {})
                neu[f"menue-{mid}"] = self.sprache.fuer_telefon(self.sprache.vorlesen(text, voice, speed))
        except menue.MenueFehler as e:
            fehler = str(e)
        except Exception as e:  # noqa: BLE001 – Piper und ffmpeg: das Menü bleibt trotzdem gespeichert
            print(f"Anlage: Ansage für Menü {mid} nicht erzeugt ({type(e).__name__}: {e})", flush=True)
            fehler = f"Die Ansage ließ sich nicht erzeugen: {type(e).__name__}: {e}"
        if ansage and f"menue-{mid}" not in neu:
            return fehler, False        # ohne die Ansage auch keine Sätze: sie gehören zu ihrer Stimme
        gescheitert = []
        for datei, t in offen.items():          # einzeln: was gelang, bleibt
            try:
                neu.update(self.sprache.saetze({datei: t}, tts))
            except Exception as e:  # noqa: BLE001 – wie oben
                print(f"Anlage: Satz {datei} für Menü {mid} nicht erzeugt ({type(e).__name__}: {e})", flush=True)
                gescheitert.append(f"{datei} ({str(e) if isinstance(e, menue.MenueFehler) else type(e).__name__ + ': ' + str(e)})")
        if gescheitert:
            fehler = "Die Sätze ließen sich nicht erzeugen: " + "; ".join(gescheitert)
        try:
            self.sounds.mkdir(parents=True, exist_ok=True)
            for name, audio in neu.items():
                tmp(name).unlink(missing_ok=True)
                with os.fdopen(os.open(tmp(name), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644), "wb") as f:
                    f.write(audio)
            with self.lock:
                c = self.db.anlage()
                zeile = c.execute("SELECT inhalt FROM menue WHERE id = ?", (mid,)).fetchone()
                if zeile is None:
                    return "Das Menü wurde inzwischen gelöscht.", False
                inhalt = json.loads(zeile[0])
                if inhalt.get("tts") != tts:
                    return "", False
                d = self.daten()
                soll = menue.satz_texte("menue", next(x for x in d.menues if x["id"] == mid), waehlplan.namen(d))
                stempel = {k: v for k, v in (inhalt.get("erzeugt_saetze") or {}).items() if k in soll}
                for name in neu:
                    tmp(name).replace(self.sounds / f"{name}.wav")
                    if name != f"menue-{mid}":
                        stempel[name] = menue.satz_stempel(offen[name], tts)
                for name in set(self.satz_dateien(mid)) - set(soll):
                    (self.sounds / f"{name}.wav").unlink(missing_ok=True)
                    stempel.pop(name, None)
                inhalt = {**inhalt, **({"erzeugt": tts} if ansage else {}), "erzeugt_saetze": stempel}
                if not stempel:
                    inhalt.pop("erzeugt_saetze")
                c.execute("UPDATE menue SET inhalt = ? WHERE id = ?", (json.dumps(inhalt), mid))
        except OSError as e:
            print(f"Anlage: Ansage für Menü {mid} nicht abgelegt ({e})", flush=True)
            return f"Die Ansage ließ sich nicht ablegen: {e}", False
        finally:
            for name in neu:
                tmp(name).unlink(missing_ok=True)
        return fehler, True

    def speichern(self, art: str, key: str, b: dict) -> dict:
        with self.lock:
            d, c, neu = self.daten(), self.db.anlage(), b.get("neu") is True
            modul.pruefen(modul.aus(self.db), art, b, d)
            if art == "leitung":
                nummern = None
                if "rufnummern" in b:       # vorher prüfen, damit nichts halb gespeichert wird
                    st = next((x for x in d.standorte if str(x["id"]) == str(b.get("standort"))), {})
                    nummern = self.nummern_liste(b.get("rufnummern"), st.get("vorwahl") or "")
                    if not neu and (fest := [f"{r['e164']} ({r['ziel']})" for r in d.rufnummern if str(r["leitung"]) == key and r["e164"] not in nummern]):
                        raise AnlageError("Noch zugeordnet: " + ", ".join(fest) + ". Erst an der Leitung unter „Rufnummern“ auf „frei“ stellen.")
                mehr = self._leitung(c, d, key, b)
                if nummern is not None:
                    lid = str(mehr.get("id") or self._id(key))
                    alle = {k: v for k, v in self.db.get(LEITUNG_NUMMERN, {}).items() if k != lid}
                    self.db.put(LEITUNG_NUMMERN, {**alle, **({lid: nummern} if nummern else {})})
                return mehr
            if art == "menue":
                return self._menue(c, d, key, b)
            if art == "konferenz":
                return self._konferenz(c, d, key, b)
            if art == "rufnummer":
                self._rufnummer(c, d, key, b, neu)
            elif art == "postfach":
                self._postfach(c, d, key, b)
            elif art == "standort":
                werte = {"name": _name(b), "vorwahl": str(b.get("vorwahl") or "").strip().removeprefix("0")}
                if not re.fullmatch(r"([1-9][0-9]{1,4})?", werte["vorwahl"]):
                    raise AnlageError("Vorwahl: nur Ziffern, zum Beispiel 03027.")
                alt = {} if key == "neu" else self._vorhanden(d.standorte, "id", self._id(key), "Den Standort")
                # Art nur beim Anlegen: standort (Standort, ggf. mit Proxy) oder rand (Rand-Proxy, höchstens einer)
                st_art = b.get("art", alt.get("art", "standort"))
                if st_art not in STANDORT_ARTEN:
                    raise AnlageError("Art: standort oder rand.")
                if alt and st_art != alt["art"]:
                    raise AnlageError("Die Art eines Standorts lässt sich nicht ändern. Einen neuen anlegen.")
                rands = [x["id"] for x in d.standorte if x["art"] == "rand"]
                if not alt and st_art == "rand" and len(rands) >= 2:
                    raise AnlageError(RAND_SCHON)
                notruf = b.get("notruf_leitung", alt.get("notruf_leitung"))
                if notruf is not None:
                    notruf = self._vorhanden(d.leitungen, "id", self._id(notruf), "Die Leitung")["id"]
                # Adresse des Proxys (die Zentrale verbindet sich); fehlt das Feld, bleibt sie
                import standort_proxy
                try:
                    werte["adresse"] = standort_proxy.adresse_pruefen(b.get("proxy_adresse", alt.get("proxy_adresse")))
                except ValueError as e:
                    raise AnlageError(str(e)) from None
                if st_art == "rand" and not werte["adresse"]:
                    raise AnlageError(RAND_OHNE_ADRESSE)
                oeff = None
                if st_art == "rand" and ("oeffentlich" in b or not alt):
                    try:
                        oeff = standort_proxy.oeffentlich_pruefen(b.get("oeffentlich"))
                    except ValueError as e:
                        raise AnlageError(str(e)) from None
                if not alt:
                    sid = c.execute("INSERT INTO standort (name, vorwahl, notruf_leitung, proxy_adresse, art) "
                                            "VALUES (:name, :vorwahl, :notruf, :adresse, :art)",
                                            {**werte, "notruf": notruf, "art": st_art}).lastrowid
                    if oeff is not None:
                        standort_proxy.rand_oeffentlich_setzen(self.db, sid, oeff, not rands)
                    return {"id": sid}
                c.execute("UPDATE standort SET name = :name, vorwahl = :vorwahl, notruf_leitung = :notruf, proxy_adresse = :adresse "
                          "WHERE id = :id", {**werte, "notruf": notruf, "id": alt["id"]})
                if oeff is not None:
                    standort_proxy.rand_oeffentlich_setzen(self.db, alt["id"], oeff, alt["id"] == min(rands))
            elif art == "fax":
                if neu:
                    self._frei(d, key)
                else:
                    self._vorhanden(d.faxe, "nummer", key, "Die Faxnummer")
                abgehend = str(b.get("abgehend") or "").strip() or None
                if abgehend and not str(b.get("rufnummer") or "").strip() and not any(r["e164"] == abgehend for r in d.rufnummern):
                    raise AnlageError(f"Die Rufnummer {abgehend} gibt es nicht.")
                mail = str(b.get("mail") or "").strip()
                if mail and not RE_EMAIL.fullmatch(mail):
                    raise AnlageError("E-Mail-Adresse ungültig.")
                name = _name(b)
                c.execute("BEGIN IMMEDIATE")              # Rufnummer und Faxnummer zusammen, wie beim Anschluss
                try:
                    abgehend = self._anschluss_rufnummer(c, d, key, b, abgehend)
                    c.execute("INSERT INTO fax (nummer, name, mail, abgehend) VALUES (?, ?, ?, ?) "
                              "ON CONFLICT (nummer) DO UPDATE SET name = excluded.name, mail = excluded.mail, "
                              "abgehend = excluded.abgehend", (key, name, mail, abgehend))
                    c.execute("COMMIT")
                except BaseException:
                    if c.in_transaction:
                        c.execute("ROLLBACK")
                    raise
                alt = next((self.eigene_rufnummer(d, x) for x in d.faxe if x["nummer"] == key), None)
                if alt and alt["e164"] != abgehend:
                    self._nummer_merken(alt)
            elif art == "anschluss":
                if neu:
                    self._frei(d, key)
                else:
                    self._vorhanden(d.anschluesse, "nummer", key, "Den Anschluss")
                nummer = key if neu else str(b.get("nummer") or "").strip() or key      # andere: interne Nummer ändern
                if nummer != key:
                    self._umnummerieren_pruefen(d, key, nummer)
                abgehend = str(b.get("abgehend") or "").strip() or None
                if abgehend and not str(b.get("rufnummer") or "").strip() and not any(r["e164"] == abgehend for r in d.rufnummern):
                    raise AnlageError(f"Die Rufnummer {abgehend} gibt es nicht.")
                name = _name(b)
                ort = self._vorhanden(d.standorte, "id", self._id(b.get("standort")), "Den Standort")
                if ort["art"] == "rand":
                    raise AnlageError("Am Proxy gibt es keine Anschlüsse, nur Leitungen.")
                standort = ort["id"]
                c.execute("BEGIN IMMEDIATE")              # Rufnummer und Anschluss zusammen, sonst zeigt abgehend ins Leere
                try:
                    abgehend = self._anschluss_rufnummer(c, d, key, b, abgehend)
                    c.execute("INSERT INTO anschluss (nummer, name, standort, abgehend) VALUES (?, ?, ?, ?) "
                              "ON CONFLICT (nummer) DO UPDATE SET name = excluded.name, standort = excluded.standort, "
                              "abgehend = excluded.abgehend", (key, name, standort, abgehend))
                    if "email" in b:
                        self._anschluss_mail(c, d, key, b["email"])
                    if nummer != key:
                        umnummerieren.in_db(self.db, c, key, nummer)
                    c.execute("COMMIT")
                except BaseException:
                    if c.in_transaction:
                        c.execute("ROLLBACK")
                    raise
                alt = next((self.eigene_rufnummer(d, x) for x in d.anschluesse if x["nummer"] == key), None)
                if alt and alt["e164"] != abgehend:
                    self._nummer_merken(alt)
                if nummer != key:
                    return {"umnummeriert": (key, nummer, umnummerieren.dateien(self.spool, self.sounds, key, nummer))}
            else:
                if neu:
                    self._frei(d, key)
                else:
                    self._vorhanden(d.gruppen, "nummer", key, "Die Gruppe")
                wer = b.get("mitglieder")
                wer = [str(m) for m in wer] if isinstance(wer, list) else []
                if not wer:
                    raise AnlageError("Mindestens ein Mitglied auswählen.")
                if len(set(wer)) != len(wer):
                    raise AnlageError("Ein Mitglied ist doppelt.")
                for m in wer:
                    self._vorhanden(d.anschluesse, "nummer", m, "Den Anschluss")
                sek = str(b.get("sekunden", 30))
                if not re.fullmatch(r"[0-9]{1,3}", sek) or not 5 <= int(sek) <= 120:
                    raise AnlageError("Klingeldauer: 5 bis 120 Sekunden.")
                c.execute("INSERT INTO gruppe (nummer, name, mitglieder, sekunden) VALUES (?, ?, ?, ?) "
                          "ON CONFLICT (nummer) DO UPDATE SET name = excluded.name, mitglieder = excluded.mitglieder, "
                          "sekunden = excluded.sekunden", (key, _name(b), json.dumps(wer), int(sek)))
            return {}

    def loeschen(self, art: str, key: str, nachrichten: bool = False, rufnummern: bool = False) -> None:
        """nachrichten: auch, wenn im Postfach noch welche liegen; rufnummern: Rufnummern, die auf den Anschluss oder die
        Gruppe zeigen, mit entfernen (sonst Rueckfrage)"""
        with self.lock:
            d, c = self.daten(), self.db.anlage()
            if art == "standort":
                s = self._vorhanden(d.standorte, "id", self._id(key), "Den Standort")
                # Der erste von zwei Proxys: seine Leitungen und die Notrufleitung gehen an den anderen über
                erbe = next((x["id"] for x in d.standorte if x["art"] == s["art"] == "rand" and x["id"] > s["id"]), None)
                if erbe and not s["proxy"]:
                    c.execute("UPDATE leitung SET standort = ? WHERE standort = ?", (erbe, s["id"]))
                    c.execute("UPDATE standort SET notruf_leitung = ? WHERE id = ?", (s["notruf_leitung"], erbe))
                    d = self.daten()
                stoert = ([f"Anschluss {a['nummer']}" for a in d.anschluesse if a["standort"] == s["id"]]
                          + [f"Leitung {l['name']}" for l in d.leitungen if l["standort"] == s["id"]]
                          + (["Standort-Proxy"] if s["proxy"] else []))
                if not stoert and len(d.standorte) == 1:
                    raise AnlageError("Der letzte Standort bleibt.")
                sql, wert = "DELETE FROM standort WHERE id = ?", s["id"]
            elif art == "leitung":
                l = self._vorhanden(d.leitungen, "id", self._id(key), "Die Leitung")
                stoert = ([f"Rufnummer {r['e164']}" for r in d.rufnummern if r["leitung"] == l["id"]]
                          + [f"Notruf am Standort {s['name']}" for s in d.standorte if s["notruf_leitung"] == l["id"]])
                sql, wert = "DELETE FROM leitung WHERE id = ?", l["id"]
            elif art == "menue":
                m = self._vorhanden(d.menues, "id", self._id(key), "Das Menü")
                stoert = ([f"Rufnummer {r['e164']}" for r in d.rufnummern if r["ziel"] == m["number"]]
                          + [f"Menü {x['name']}" for x in d.menues if x["id"] != m["id"] and str(m["id"]) in menue.ivr_ziele(x)]
                          + [f"Warteschlange {q['name']}" for q in d.warteschlangen if q["fallback"] == {"action": "ivr", "target": str(m["id"])}])
                sql, wert = "DELETE FROM menue WHERE id = ?", m["id"]
            elif art == "konferenz":
                r = self._vorhanden(d.konferenzen, "id", self._id(key), "Der Konferenzraum")
                stoert = self.raum_nutzer(d, r)
                sql, wert = "DELETE FROM konferenz WHERE id = ?", r["id"]
            elif art == "rufnummer":
                self._vorhanden(d.rufnummern, "e164", key, "Die Rufnummer")
                stoert = ([f"Anschluss {a['nummer']}" for a in d.anschluesse if a["abgehend"] == key]
                          + [f"Fax {f['nummer']}" for f in d.faxe if f["abgehend"] == key])
                sql, wert = "DELETE FROM rufnummer WHERE e164 = ?", key
            elif art == "fax":
                eigene = self.eigene_rufnummer(d, self._vorhanden(d.faxe, "nummer", key, "Die Faxnummer"))
                stoert = ([f"Rufnummer {r['e164']}" for r in d.rufnummern if r["ziel"] == key and r is not eigene]
                          + (self._abgehend_nutzer(d, eigene["e164"], key) if eigene else []))
                sql, wert = "DELETE FROM fax WHERE nummer = ?", key
            else:
                liste, was = (d.anschluesse, "Den Anschluss") if art == "anschluss" else (d.gruppen, "Die Gruppe")
                self._vorhanden(liste, "nummer", key, was)
                eigene = next((self.eigene_rufnummer(d, a) for a in d.anschluesse if a["nummer"] == key), None) if art == "anschluss" else None
                zeigen = [r["e164"] for r in d.rufnummern if r["ziel"] == key and r is not eigene]
                stoert = ([f"{x} (Nummer nach draußen {e})" for e in zeigen for x in self._abgehend_nutzer(d, e, key)] + self.menue_nutzer(d, key)
                          + (self._abgehend_nutzer(d, eigene["e164"], key) if eigene else [])
                          + [f"Warteschlange {q['name']} (Ausweichziel)" for q in d.warteschlangen
                             if q["fallback"]["action"] in ("dial", "voicemail") and q["fallback"]["target"] == key])
                if art == "anschluss":       # auch als Ersatzziel im Notbetrieb des Rands
                    stoert += [f"Rufnummer {r['e164']} (im Notbetrieb)" for r in d.rufnummern
                               if r.get("notbetrieb_an") == key and r["ziel"] != key]
                    ki = self.db.get("ki-empfang", {})
                    stoert = ([f"Gerät {g['name']}" for g in self.geraete(key)]
                              + [f"Gerät {g['geraet']} (weitere Leitung)" for g in self.leitungen_am_telefon(key)]
                              + [f"Gruppe {g['nummer']}" for g in d.gruppen if key in g["mitglieder"]] + stoert
                              + [f"Warteschlange {q['name']}" for q in d.warteschlangen if key in q["members"]]
                              + [f"Rufnummer {r['e164']}" for r in d.rufnummern if r["ziel"] == f"ki:{key}"]
                              + [f"KI-Assistent ({p.get('name')})" for p in ki.get("personen") or []
                                 if isinstance(p, dict) and p.get("anschluss") == key])
                sql, wert = f"DELETE FROM {art} WHERE nummer = ?", key
            if stoert:
                raise AnlageError("Wird noch benutzt: " + ", ".join(stoert) + ".")
            if art not in ("anschluss", "gruppe"):
                c.execute(sql, (wert,))
                if art == "standort":
                    for l in d.leitungen:
                        self._leitung_orte(l["id"], [i for i in l["orte"] if i != wert])
                if art == "fax" and eigene:
                    c.execute("DELETE FROM rufnummer WHERE e164 = ? AND ziel = ?", (eigene["e164"], key))
                    self._nummer_merken(eigene)
                if art == "rufnummer":
                    self._nummer_merken(next(r for r in d.rufnummern if r["e164"] == key))
                if art == "leitung":
                    self._aus_aufzeichnung(wert)
                    self._leitung_proxy(wert, "")
                    self._leitung_orte(wert, [])
                if art == "menue":
                    self.ansage_datei(wert).unlink(missing_ok=True)
                    for name in self.satz_dateien(wert):
                        (self.sounds / f"{name}.wav").unlink(missing_ok=True)
                return
            n = len(list_messages(self.spool, key))
            if n and not nachrichten:
                raise AnlageError(f"Im Postfach {'liegt noch 1 Nachricht' if n == 1 else f'liegen noch {n} Nachrichten'}.")
            if zeigen and not rufnummern:
                nr, mehr = ", ".join(zeigen), len(zeigen) > 1
                raise Rueckfrage(f"Die Rufnummer{'n' if mehr else ''} {nr} {'führen' if mehr else 'führt'} noch zu {key} und "
                                 f"{'werden' if mehr else 'wird'} mit entfernt. Anrufe darauf kommen dann nicht mehr an.")
            c.execute("BEGIN IMMEDIATE")
            try:
                c.execute(sql, (wert,))
                for e164 in zeigen:
                    c.execute("DELETE FROM rufnummer WHERE e164 = ? AND ziel = ?", (e164, key))
                if eigene:
                    c.execute("DELETE FROM rufnummer WHERE e164 = ? AND ziel = ?", (eigene["e164"], key))
                c.execute("DELETE FROM postfach WHERE nummer = ?", (key,))
                c.execute("COMMIT")
            except BaseException:
                if c.in_transaction:
                    c.execute("ROLLBACK")
                raise
            for r in d.rufnummern:
                if r["e164"] in zeigen or r is eigene:
                    self._nummer_merken(r)

    def _aus_aufzeichnung(self, leitung: int) -> None:
        """Eine gelöschte Leitung verschwindet aus den aufgezeichneten, sonst wäre eine spätere mit derselben ID gleich dabei"""
        s = self.db.get("telrise-recording", {})
        if isinstance(s, dict) and leitung in [x for x in s.get("leitungen") or [] if isinstance(x, int)]:
            s["leitungen"] = [x for x in s["leitungen"] if x != leitung]
            self.db.put("telrise-recording", s)

    def postfach_leeren(self, nummer: str) -> str:
        """Nachrichten und Ansagen eines gelöschten Postfachs entfernen, sonst bekäme sie der Nächste mit dieser Nummer.
        Erst, wenn Asterisk das Postfach nicht mehr kennt. Ergebnis: Warnung"""
        try:
            video_ansage.loeschen(self.sounds, nummer)
            with VM_SPERRE:
                shutil.rmtree(self.spool / "default" / nummer)
        except FileNotFoundError:
            pass
        except OSError as e:
            return f"Die Nachrichten von {nummer} ließen sich nicht löschen: {e}"
        return ""


class Mithoerer:
    """Gibt die Ereignisse des gemeinsamen AMI-Stroms (halten.py) an Nachrichtenanzeige, Aufnahmen und den Echotest
    des Einrichtungsassistenten weiter"""

    def __init__(self, lampe: Lampe, aufnahmen, echo=None, praesenz=None, leitungsanzeige=None, umleitungen=None, anruf=None, protokoll=None, sperre=None, plugins=None):
        self.plugins = plugins                      # plugins.Plugins
        self.sperre = sperre                        # anrufsperre.Sperre
        self.protokoll = protokoll                  # protokoll.Protokolle.ereignis
        self.anruf = anruf                          # phonebook: Anruf von draussen
        self.umleitungen = umleitungen              # umleitung.Umleitungen (Stern-Codes)
        self.lampe, self.aufnahmen, self.echo, self.praesenz = lampe, aufnahmen, echo, praesenz
        self.leitungsanzeige = leitungsanzeige      # cisco_dialog.Quelle

    def handle(self, event: dict) -> None:
        try:
            self.aufnahmen.ereignis(event)
        except Exception as e:  # noqa: BLE001   die Nachrichtenanzeige und das Halten gehen weiter
            print(f"Aufnahmen: {type(e).__name__}: {e}", flush=True)
        if self.echo:
            try:
                self.echo.handle(event)
            except Exception as e:  # noqa: BLE001   wie oben
                print(f"Echotest: {type(e).__name__}: {e}", flush=True)
        if self.praesenz:
            try:
                self.praesenz.handle(event)
            except Exception as e:  # noqa: BLE001   wie oben
                print(f"Besetztanzeige: {type(e).__name__}: {e}", flush=True)
        if self.umleitungen:
            self.umleitungen.handle(event)
        if self.sperre:
            try:
                self.sperre.handle(event)
            except Exception as e:  # noqa: BLE001   wie oben
                print(f"Anrufsperre: {type(e).__name__}: {e}", flush=True)
        if self.protokoll:
            try:
                self.protokoll(event)
            except Exception as e:  # noqa: BLE001   wie oben
                print(f"KI-Protokoll: {type(e).__name__}: {e}", flush=True)
        if self.plugins:
            self.plugins.ereignis(event)            # fängt Fehler je Plugin ab
        if self.anruf and event.get("Event") == "UserEvent" and event.get("UserEvent") == "AnrufVonDraussen":
            self.anruf(str(event.get("Nummer") or ""))
        if self.leitungsanzeige:
            try:
                self.leitungsanzeige.handle(event)
            except Exception as e:  # noqa: BLE001   wie oben
                print(f"Leitungsanzeige: {type(e).__name__}: {e}", flush=True)
        self.lampe.handle(event)

    def alle(self) -> None:
        self.aufnahmen.verbunden_neu()
        if self.praesenz:
            try:
                self.praesenz.alle()
            except Exception as e:  # noqa: BLE001   die Nachrichtenanzeige geht weiter
                print(f"Besetztanzeige: {type(e).__name__}: {e}", flush=True)
        if self.leitungsanzeige:
            try:
                self.leitungsanzeige.alle()
            except Exception as e:  # noqa: BLE001   wie oben
                print(f"Leitungsanzeige: {type(e).__name__}: {e}", flush=True)
        self.lampe.alle()


def aufnahme_registrieren(app, an: AsteriskAnlage, demo: bool, cfgdir: Path, verbindung) -> None:
    """Aufzeichnung im Tab Aufzeichnung: derselbe Tab und dieselbe API wie mit CME, der Treiber ist aufnahme.Aufnahmen"""
    import aufnahme
    import recording
    recdir = Path(tempfile.gettempdir()) / "telrise-demo-rec" if demo else Path(os.environ.get("VM_REC_DIR", "/data/recordings"))
    an.aufnahmen = aufnahme.Aufnahmen(
        verbindung, an.db, cfgdir, an.sprache, aufnahme.eingang_pfad(), recdir,
        leitungen=lambda: an.daten().leitungen, namen=lambda: {a["nummer"]: a["name"] for a in an.daten().anschluesse},
        laden=an.schreiben)

    def postfach_adressen() -> dict[str, str]:
        return {p["nummer"]: p["email"] for p in an.daten().postfaecher if p.get("email")}
    recording.register_anlage(app, demo, {
        "cfgdir": cfgdir, "db": an.db, "treiber": an.aufnahmen,
        "numbers": lambda: [{"number": a["nummer"], "name": a["name"]} for a in an.daten().anschluesse],
        "own": lambda: [r["e164"] for r in an.daten().rufnummern],
        "vm_emails": postfach_adressen, "mail_ready": demo or bool(os.environ.get("VM_SMTP_USER")),
        "tts_info": an.sprache.info, "host_ip": an.host_ip,
        "raeume_aufzeichnen": lambda: any(r.get("aufzeichnen") for r in an.daten().konferenzen)})


def gateway_namen_setzen(cfgdir: Path, domains: list[str], client=None) -> bool:
    """Nach einem Zertifikat: SIP_PUBLIC_DOMAIN = Domain (acme.sip_domain), SIP_GW_NAME = Name, den die Apps benutzen (steht er
    nicht im Zertifikat: acme.eigener_name), über den Agent (er legt Kamailio neu an,
    dann startet es mit WITH_EXT). Nur bei Abweichung von der Umgebung von telrise (kommt aus .env), sonst würde jede Verlängerung Gespräche abbrechen
    (ein erneuertes Zertifikat übernimmt Kamailio selbst). True, wenn der Agent gerufen wurde."""
    if not domains:
        return False
    import acme
    name = acme.app_name(open_db(cfgdir), domains) or acme.eigener_name(domains, os.environ.get("SIP_GW_NAME", "").strip())
    if name.startswith("*."):               # Platzhalter taugt nicht als Name des Gateways
        return False
    import servername
    db = open_db(cfgdir)
    domain = servername.domain(db) or acme.sip_domain(domains, name)
    # Beim ersten Start stand dort die IP-Adresse: Apps bekommen ab jetzt den Namen, sobald er im eigenen Netz hierher zeigt
    app, host = db.get("telrise-phoneapp", {}) or {}, os.environ.get("VM_HOST_IP", "").strip()
    if host and app.get("gateway_host") == host and servername.zeigt_hierher(name, host):
        try:
            db.put("telrise-phoneapp", {**app, "gateway_host": name})
        except Exception:  # noqa: BLE001 – Server in Bereitschaft, der aktive ändert es
            pass
    if client is None:
        url = os.environ.get("AGENT_URL", "").strip()
        if not url:
            return False
        import dienste
        client = dienste.Client(url, os.environ.get("AGENT_TOKEN", ""))
    if name == os.environ.get("SIP_GW_NAME") and domain == os.environ.get("SIP_PUBLIC_DOMAIN"):
        return False        # web wird mit den Werten aus .env erzeugt: stimmen sie, ist alles gesetzt
    client.aufruf("PUT", "/umgebung", {"SIP_GW_NAME": name, "SIP_PUBLIC_DOMAIN": domain}, zeitlimit=180)
    return True


def acme_haken_setzen(cfgdir: Path) -> None:
    """Nach jedem Zertifikat (und beim Start): erst die Datei für Traefik, zuletzt das Gateway (der Agent erzeugt dabei
    auch telrise neu, alles davor muss also schon erledigt sein)"""
    import acme
    acme.nach_ausstellung[:] = [lambda _domains: traefik_dyn.aktualisieren(cfgdir),
                                lambda domains: gateway_namen_setzen(cfgdir, domains)]


class JitsiAnlage:
    """Was jitsi.register im Betrieb ohne CME von der Anlage braucht. Räume stehen im Dokument telrise-jitsi, ihre Nummern im
    gemeinsamen Nummernraum. Fehler als JitsiError (Fehlerbehandlung des Tabs Jitsi)."""

    def __init__(self, an: "AsteriskAnlage"):
        self.an, self.lock = an, an.lock

    def _ohne_jitsi(self) -> waehlplan.Daten:
        return dataclasses.replace(self.an.daten(), jitsi=())

    def nummer_frei(self, nummer: str) -> None:
        """Gegen alle anderen Nummern der Anlage; die Räume selbst ersetzt das Speichern als Ganzes"""
        import jitsi
        if "jitsi" in modul.aus(self.an.db):
            raise jitsi.JitsiError(str(modul._ausgeschaltet("jitsi")))
        try:
            self.an._frei(self._ohne_jitsi(), nummer)
        except AnlageError as e:
            raise jitsi.JitsiError(str(e)) from None

    def noch_benutzt(self, weg: set) -> None:
        """Weggefallene Nummern (gelöscht oder umnummeriert), auf die eine Rufnummer oder ein Menü zeigt"""
        import jitsi
        d = self.an.daten()
        stoert = [f"Rufnummer {r['e164']}" for r in d.rufnummern if r["ziel"] in weg]
        for nr in sorted(weg):
            stoert += [x for x in self.an.menue_nutzer(d, nr, ("jitsi",)) if x not in stoert]
        if stoert:
            raise jitsi.JitsiError("Wird noch benutzt: " + ", ".join(stoert) + ".")

    def wahlplan_neu(self) -> None:
        self.an.schreiben()


def register(app, router, demo: bool, cfgdir: Path) -> None:
    """Ersetzt im Betrieb ohne CME den größten Teil von telrise.create_app"""
    import acme
    import anlage
    import phoneapp
    import phonebook
    import portal
    import postfach
    import sharedline
    import standort_proxy

    an = app.config["ANLAGE"] = anlage.create(app, router, cfgdir, demo)
    import dienste
    import redundanz                     # zweiter Server; vor dem ersten an.schreiben(): in Bereitschaft keine Leitungen
    an.redundanz = redundanz.Redundanz(an, cfgdir, Path(os.environ.get("PHONEAPP_DATA_DIR", "/data/push")),
                                       Path(os.environ.get("CISCO_DIR", "").strip() or "/cisco"),
                                       agent=dienste.Client(url, os.environ.get("AGENT_TOKEN", "").strip())
                                       if (url := os.environ.get("AGENT_URL", "").strip()) else None, demo=demo)
    redundanz.register(app, an, an.redundanz)

    def nicht(*_a, **_k):
        raise RuntimeError("In diesem Betrieb gibt es keine CME.")
    phonebook.register(app, router, nicht, demo, cfgdir, os.environ.get("VM_HOST_IP", ""))
    postfach.register(app, an)
    portal.register(app, router, demo, cfgdir)
    eigenbuch.register(app, an, app.config["ANGEMELDET"])       # persönliches Telefonbuch je Benutzer
    phoneapp.register(app, router, demo, cfgdir)
    acme.register(app, demo, cfgdir, Path(os.environ.get("PHONEAPP_DATA_DIR", "/data/push")))
    import push_zentrale                 # B4: Schlüssel des zentralen Push-Dienstes, Überwachung, Ports von außen
    push_zentrale.register(app, cfgdir, Path(os.environ.get("PHONEAPP_DATA_DIR", "/data/push"))).starten()
    if not demo:
        import plattenplatz              # Mail an den Administrator ab 80 % belegter Platte
        plattenplatz.register(cfgdir)
        import cve_wache                 # Mail bei schwerwiegenden Lücken in Asterisk oder Kamailio (TELRISE_CVE_PRUEFUNG=aus)
        cve_wache.register(app, cfgdir, an)
    traefik_dyn.aktualisieren(cfgdir)    # Installation: Router und Zertifikat für Traefik (sonst nichts)
    acme_haken_setzen(cfgdir)
    mobil, postfaecher = app.config["PHONEAPP_MOBILE"], app.config["VOICEMAIL"]
    app_gemeldet = mobil["app_registered"]

    def gemeldet(geraet: str, da: bool) -> None:
        app_gemeldet(geraet, da)
        if da and an.lampe:                              # eigener Thread: hier kommen alle Meldungen von Kamailio an
            threading.Thread(target=an.lampe.angemeldet, args=(geraet,), daemon=True).start()
        if da and "CISCO" in app.config:                 # Rufumleitung am Display der 8845/88xx
            threading.Thread(target=app.config["CISCO"]["umleitung_zeigen"], kwargs={"geraet": geraet}, daemon=True).start()
    mobil["app_registered"] = gemeldet
    sharedline.register(app, router, demo, cfgdir)
    standort_proxy.register(app, an)
    import xmpp                          # Chat mit Adressen draußen über den Rand-Proxy (s2s)
    xmpp.register(app, an, open_db(cfgdir), demo)
    import standort_status               # T2: Zustand je Standort, Mail bei Tunnelausfall
    wache = standort_status.register(app, an, open_db(cfgdir), Path(os.environ.get("PHONEAPP_DATA_DIR", "/data/push")), demo)

    def zustand_melden() -> dict:            # für die Anzeige am anderen Server der Redundanz
        leitungen = an.daten().leitungen
        return {"leitungen": an.zustand(leitungen), "verbraucht": an.verbraucht() if leitungen else {},
                "standorte": standort_status.anzeige(an, wache.datadir, time.time(), wache)}
    an.redundanz.zustand = zustand_melden
    if not demo:                         # Rand-Proxy: Ersatz Zentrale (Leitungen selbst anmelden, wenn der Tunnel weg ist)
        threading.Thread(target=an.ersatz_schleife, args=(Path(os.environ.get("PHONEAPP_DATA_DIR", "/data/push")),),
                         name="ersatz-zentrale", daemon=True).start()
    import cisco_web                     # Cisco-Telefone: Gerätedaten, Telefondateien, Neustart
    cisco_web.register(app, an)["starten"]()
    import sip_trace_web                 # SIP-Trace je Gerät oder Leitung (Kamailio spiegelt per HEP, nur während eines Traces)
    sip_trace_web.register(app, an, cfgdir, demo)
    import telefondienst                 # Voicemail, Aufnahme und Telefonbuch am Display der Cisco-Telefone
    telefondienst.register(app, open_db(cfgdir), demo)

    @app.errorhandler(404)
    def nicht_da(_e):
        return jsonify(ok=False, error="Nicht gefunden."), 404

    @app.errorhandler(AnlageError)
    @app.errorhandler(menue.MenueFehler)
    @app.errorhandler(modul.ModulFehler)
    def on_err(e):
        return jsonify(ok=False, error=str(e)), 400

    @app.get("/static/anlage.js")
    def anlage_js():
        return send_file(BASE / "static" / "anlage.js", mimetype="text/javascript", max_age=0)

    @app.get("/static/suche.js")
    def suche_js():
        return send_file(BASE / "static" / "suche.js", mimetype="text/javascript", max_age=0)

    @app.get("/static/cisco_felder.js")
    def cisco_felder_js():
        return send_file(BASE / "static" / "cisco_felder.js", mimetype="text/javascript", max_age=0)

    @app.get("/static/cisco_tasten.js")
    def cisco_tasten_js():
        return send_file(BASE / "static" / "cisco_tasten.js", mimetype="text/javascript", max_age=0)

    @app.get("/static/cisco_softkeys.js")
    def cisco_softkeys_js():
        return send_file(BASE / "static" / "cisco_softkeys.js", mimetype="text/javascript", max_age=0)

    @app.get("/static/cisco_templates.js")
    def cisco_templates_js():
        return send_file(BASE / "static" / "cisco_templates.js", mimetype="text/javascript", max_age=0)

    @app.get("/static/cisco_dateien.js")
    def cisco_dateien_js():
        return send_file(BASE / "static" / "cisco_dateien.js", mimetype="text/javascript", max_age=0)

    import dienste
    agent_url = os.environ.get("AGENT_URL", "").strip()
    abgleichen = modul.register(app, an, dienste.Client(agent_url, os.environ.get("AGENT_TOKEN", "")) if agent_url else None)
    import anmeldung                     # Benutzer aus dem AD, Anmeldung über Pocket ID (nur mit Einmal-/eigenem Passwort)
    anmeldung.register(app, an, cfgdir, demo)
    import fax_anlage                    # Faxnummern: Ablage und Versand (Benutzerseite wie mit CME)
    fax_anlage.register(app, an, demo)
    import fax_api                       # Fax-API mit Schlüssel je Benutzer
    fax_api.register(app, an)
    umleitungen = umleitung.register(app, an)      # Rufumleitung und Wahlberechtigungen
    assistenzen = assistenz.register(app, an)      # Chef und Sekretariat, mit oder ohne KI
    sperre = anrufsperre.register(app, an)      # Anrufer sperren (Tab Sperren)
    warteschlange.register(app, an, demo)      # Wartemusik und Warteschlangen (/api/queues wie mit CME)
    import ki_einstellung                # KI-Empfang: Einstellung, Home Assistant, /api/ki
    ki_einstellung.register(app, an)
    video_ansage.register(app, an)
    an.vm_ansagen = vm_ansagen.register(app, an)         # Stimme der Voicemail, Begrüßung je Postfach
    sprachen.einhaengen(app, an.db, cfgdir, demo)      # Sprache der Mails und der Telefone
    mail_tls.einhaengen(app, an.db, cfgdir)            # Zertifikat des Mailservers
    mcp_web.register(app, an)            # MCP-Server für KI-Assistenten (Tab Einstellungen)
    import videokonferenz                # Videokonferenz-Brücke (Dienst konferenz): Räume, Status, Abschriften
    videokonferenz.register(app, an, demo)
    import aufnahme as aufnahme_modul    # KI-Protokoll für Audio- und Videokonferenzen
    import protokoll
    protokoll.register(app, an, cfgdir, aufnahme_modul.eingang_pfad(), demo)
    import reservierung                  # Konferenzen reservieren, Einwahl zum Beginn
    reservierungen = reservierung.register(app, an, demo)
    import outlook_web                   # Web-Add-in für Outlook: Räume und Jitsi im Termin
    outlook_web.register(app, an, reservierungen, demo)
    import jitsi                         # Jitsi-Räume: Nummern im Nummernraum, Warteraum liest JITSI_RAUM, keine Dial-Peers
    jitsi.register(app, router, nicht, demo, cfgdir, ami=an.ami, anlage=JitsiAnlage(an))
    import setupstatus
    setupstatus.register_anlage(app, an, cfgdir)    # Tab „Einrichtung“
    import einrichtung
    # Assistent: im Installationsstack leitet / dorthin um, bis er abgeschlossen ist (Testanlage: nie)
    assistent = einrichtung.register(app, an, cfgdir, installation=bool(agent_url))
    zeitplan = None
    if agent_url:                           # Zeitplan für Sicherung und Updates: gilt für beide Server der Redundanz
        import wartung_gemeinsam
        zeitplan = wartung_gemeinsam.Gemeinsam(an, dienste.Client(agent_url, os.environ.get("AGENT_TOKEN", "")))
        import zweitserver                  # Mailserver, Push-Dienst, Module und Zertifikat vom Hauptserver
        app.config["ZWEITSERVER"] = zweitserver.Zweitserver(app, an, dienste.Client(agent_url, os.environ.get("AGENT_TOKEN", "")))
    if agent_url and not demo:
        import support
        support.register(app, dienste.Client(agent_url, os.environ.get("AGENT_TOKEN", "").strip()),
                         lambda: os.environ.get("SIP_GW_NAME", "").strip() or os.environ.get("HOST_IP", "").strip())
        import support_tickets
        support_tickets.register(app, dienste.Client(agent_url, os.environ.get("AGENT_TOKEN", "").strip()), an.db, an.geheim)
    dienste.aus_umgebung(app, abgleichen, zeitplan)   # Karte „Dienste und Updates“ nur mit AGENT_URL (installation/)
    if agent_url:                           # Einstellungen der .env in der Oberfläche (umgebung.py)
        import umgebung
        umgebung.register(app, dienste.Client(agent_url, os.environ.get("AGENT_TOKEN", "")),
                          Path(os.environ.get("PHONEAPP_DATA_DIR", "/data/push")), gekoppelt=lambda: an.db.anlage().execute(
                              "SELECT COUNT(*) FROM standort WHERE proxy = 1 AND wg_ip IS NOT NULL").fetchone()[0], db=an.db)

    @app.get("/static/rand.js")
    def anlage_rand_js():               # Tab „Rand-Proxy“
        return send_file(BASE / "static" / "rand.js", mimetype="text/javascript", max_age=0)

    @app.get("/static/umgebung.js")
    def anlage_umgebung_js():           # ohne AGENT_URL gibt es die API nicht (404), die Karten bleiben verborgen
        return send_file(BASE / "static" / "umgebung.js", mimetype="text/javascript", max_age=0)

    @app.get("/static/dienste.js")
    def anlage_dienste_js():            # ohne AGENT_URL gibt es die API nicht, die Datei meldet das und bleibt still
        return send_file(BASE / "static" / "dienste.js", mimetype="text/javascript", max_age=0)

    @app.get("/static/wartung.js")
    def anlage_wartung_js():            # Karte „Automatische Sicherung und Updates“ im Tab Dienste und Updates
        return send_file(BASE / "static" / "wartung.js", mimetype="text/javascript", max_age=0)

    @app.get("/static/zugang.js")
    def anlage_zugang_js():             # Karte „Kommandozeile“ im Tab Dienste und Updates
        return send_file(BASE / "static" / "zugang.js", mimetype="text/javascript", max_age=0)

    @app.get("/static/support.js")
    def anlage_support_js():            # Karte „Support“ im Tab Dienste und Updates
        return send_file(BASE / "static" / "support.js", mimetype="text/javascript", max_age=0)

    @app.get("/static/tickets.js")
    def anlage_tickets_js():            # Tab „Support-Tickets“, erscheint nur mit Support-Server
        return send_file(BASE / "static" / "tickets.js", mimetype="text/javascript", max_age=0)

    @app.get("/static/module.js")
    def anlage_module_js():             # Tab „Module“ (Karte auch im Einrichtungsassistenten)
        return send_file(BASE / "static" / "module.js", mimetype="text/javascript", max_age=0)

    @app.get("/static/sperren.js")
    def anlage_sperren_js():            # Tab „Sperren“ (fail2ban, über den Dienste-Agenten)
        return send_file(BASE / "static" / "sperren.js", mimetype="text/javascript", max_age=0)

    @app.get("/static/redundanz.js")
    def anlage_redundanz_js():          # Tab „Redundanz“
        return send_file(BASE / "static" / "redundanz.js", mimetype="text/javascript", max_age=0)

    @app.get("/static/zugriff.js")
    def anlage_zugriff_js():            # Karte „Anmeldung und Zugriff“; ohne eigenes Passwort gibt es die API nicht (404)
        return send_file(BASE / "static" / "zugriff.js", mimetype="text/javascript", max_age=0)

    @app.get("/static/menue.js")
    def anlage_menue_js():      # Editor der Ansagemenüs; mit CME liefert ihn vmapps aus
        return send_file(BASE / "static" / "menue.js", mimetype="text/javascript", max_age=0)

    @app.get("/")
    def index():
        # Die Anmeldung (auth.require_login) kommt vorher: Erst mit eigenem Passwort geht es hier weiter
        # ?anlage=1: Links aus dem Assistenten in die Tabs führen nicht wieder in den Assistenten
        if agent_url and request.args.get("anlage") != "1" and not assistent.stand()["abgeschlossen"] and not an.redundanz.zweiter:
            return redirect("/einrichtung")
        # Kopf und Stile aller Seiten stehen in static/kopf.html (ohne </head>)
        kopf = (BASE / "static" / "kopf.html").read_text(encoding="utf-8")
        return (kopf.replace("<title>Telrise</title>", "<title>Telefonanlage</title>") + "</head>\n"
                + an.plugins.seite((BASE / "static" / "anlage.html").read_text(encoding="utf-8"))), 200, {
            "Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-cache"}

    @app.get("/api/anlage")
    def anlage_get():
        d, weg = an.daten(), modul.aus(an.db)
        verborgen = app.config["PRAESENZ"].verborgene() if app.config.get("PRAESENZ") else set()
        zustand, verbraucht = an.anzeige(d.leitungen)
        mit_sprache = any(m.get("sprache") for m in d.menues)      # sonst den Dienst gar nicht fragen
        erkennung = menue.erkennung() if mit_sprache else None
        unbekannt = menue.unbekannte(d.menues, waehlplan.namen(d)) if erkennung else {}
        mails, adr, doms = an.db.get(ANSCHLUSS_MAIL, {}), app.config["SIP_ADRESSEN"](), app.config["SIP_DOMAINS"]()

        def mail_aussen(nr: str) -> dict:
            """E-Mail, Adressen, unter denen der Anschluss erreichbar ist, und wem der Name sonst gehört"""
            local = str(mails.get(nr) or "").lower().rpartition("@")[0]
            return {"email": mails.get(nr, ""), "adressen": [f"{a['local']}@{x}" for a in adr if a["nummer"] == nr for x in doms],
                    "adresse_bei": next((a["nummer"] for a in adr if local and a["local"] == local and a["nummer"] != nr), "")}
        import servername
        import standort_proxy
        orte = [{**s, "oeffentlich": standort_proxy.rand_oeffentlich(an.db, s["id"])} if s["art"] == "rand" else s for s in d.standorte]
        return jsonify(ok=True, standorte=orte, gruppen=d.gruppen, rufnummern=d.rufnummern,
                       leitungen=[{**l, "zustand": zustand.get(l["id"], ""), "nummern": an.leitung_nummern(d, l["id"]),
                                   "verbraucht": verbraucht.get(l["id"], 0)} for l in d.leitungen],
                       hinweise=hinweise(d, zustand, verbraucht, an.unaufloesbar, (an.db.get("einrichtung", {}) or {}).get("anbindung") == "intern") + zertifikat_hinweis(an.db), vorgaben=LEITUNG_ARTEN, host_ip=an.host_ip, adresse=servername.adresse(an.db, an.host_ip),
                       einstellungen=an.einstellungen(), module={k: k not in weg for k in modul.MODULE}, aufzeichnung={"immer": waehlplan.aufnahme_modus(d) == "always"}, meldung=" ".join([an.meldung, *db.problems()]).strip(),
                       postfaecher=an.postfaecher(d), konferenzen=an.konferenzen_aussen(d), menues=[menue_aussen(m, unbekannt.get(m["id"], [])) for m in d.menues],
                       sprache={**an.sprache.info(), "erkennung": erkennung}, mail=all(os.environ.get(f"VM_SMTP_{x}", "").strip() for x in ("HOST", "USER")),
                       anschluesse=[{**a, **mail_aussen(a["nummer"]), "geraete": an.geraete(a["nummer"]), "kollegen": a["nummer"] not in verborgen,
                                     "leitungen": an.leitungen_am_telefon(a["nummer"]), **eigene(d, a)} for a in d.anschluesse], faxe=[{**f, **eigene(d, f)} for f in d.faxe],
                       warteschlangen=[{k: q[k] for k in ("id", "number", "name")} for q in d.warteschlangen],
                       musik=[{"id": f"telrise-{m['id']}", "name": m["name"]} for m in d.musik if m["files"]],
                       jitsi=[{k: j[k] for k in ("number", "room", "name")} for j in d.jitsi],
                       ki_personen=[{"name": p.get("name"), "anschluss": p.get("anschluss")}       # Zielauswahl „KI-Assistent (<Person>)“
                                    for p in an.db.get("ki-empfang", {}).get("personen") or [] if isinstance(p, dict)],
                       kurz_muster=kurznummer.standard(an.db))

    def eigene(d: waehlplan.Daten, a: dict) -> dict:
        r = an.eigene_rufnummer(d, a)
        return {"rufnummer": r["e164"] if r else "", "leitung": r["leitung"] if r else None}

    def menue_aussen(m: dict, unbekannt: list[str]) -> dict:
        """Menü für die Oberfläche: ohne die internen Felder, mit den Wörtern, die die Erkennung nicht kennt"""
        return {**{k: v for k, v in m.items() if k not in ("erzeugt", "erzeugt_saetze", "satz_dateien")}, "unbekannt": unbekannt,
                "unbekannt_namen": menue.unbekannte_namen(m, unbekannt)}

    def schreiben() -> None:
        an.schreiben()
        an.standort_proxy_schreiben()          # Peer-Liste und standorte bleiben mit der Datenbank im Einklang
        if an.lampe:
            an.lampe.alle()

    def nachziehen() -> None:
        schreiben()
        if vm_ansagen.stimme(an.db):
            an.vm_ansagen.anstossen()          # Name oder Postfach geändert: Begrüßung neu
    app.config["ANLAGE_GEAENDERT"] = nachziehen

    def geaendert(**mehr):
        nachziehen()
        return jsonify(ok=True, warnung=an.meldung, **mehr)

    ARTEN = ("standort", "anschluss", "gruppe", "leitung", "rufnummer", "menue", "konferenz", "fax")

    kurznummer_web.register(app, an.db)

    @app.put("/api/anlage/einstellungen")
    def anlage_einstellungen():
        b = request.get_json(force=True, silent=True)
        if not isinstance(b, dict) or not b or not all((k in ("hinweis_ruf", "amt") and isinstance(v, bool))
                                                       or (k == "fuer_nummer" and v in ("durchwahl", "ganz", "aus")) for k, v in b.items()):
            raise AnlageError("Ungültige Anfrage.")
        with an.lock:
            an.db.put("telrise-anlage", {**an.db.get("telrise-anlage", {}), **b})
            if "amt" in b or "fuer_nummer" in b:
                schreiben()
        return jsonify(ok=True)

    @app.post("/api/anlage/sipgate-nummern")
    def anlage_sipgate_nummern():
        """Rufnummern eines sipgate-Kontos (REST-API, Personal Access Token mit Scope numbers:read). Zugang wird nicht gespeichert."""
        import requests
        b = request.get_json(force=True, silent=True) or {}
        tid, tok = str(b.get("token_id") or "").strip(), str(b.get("token") or "").strip()
        if not tid or not tok or len(tid) > 200 or len(tok) > 500:
            raise AnlageError("Token-ID und Token des Personal Access Tokens fehlen.")
        nummern, offset = [], 0
        try:
            while True:
                r = requests.get("https://api.sipgate.com/v2/numbers", params={"offset": offset, "limit": 100},
                                 auth=(tid, tok), timeout=15, allow_redirects=False)
                if r.status_code in (401, 403):
                    raise AnlageError("sipgate lehnt den Zugang ab. Token-ID, Token und Scope numbers:read prüfen.")
                if r.status_code != 200:
                    raise AnlageError(f"sipgate antwortet mit {r.status_code}.")
                items = (r.json() or {}).get("items") or []
                nummern += [str(x.get("number") or "") for x in items if x.get("type") != "QUICKDIAL"]
                if len(items) < 100 or offset > 5000:
                    break
                offset += 100
        except requests.RequestException as e:
            raise AnlageError(f"sipgate nicht erreichbar: {e.__class__.__name__}") from None
        return jsonify(ok=True, nummern=an.nummern_liste([n for n in nummern if n]))

    @app.put("/api/anlage/<art>/<key>")
    def anlage_put(art, key):
        if art not in (*ARTEN, "postfach"):
            abort(404)
        b = request.get_json(force=True, silent=True)
        if not isinstance(b, dict):
            raise AnlageError("Ungültige Anfrage.")
        try:
            if art == "konferenz" and b.get("aufzeichnen") is True:
                an.ansage_fuer_raum()
            kollegen = b.pop("kollegen", None) if art == "anschluss" else None      # Haken „Verfügbarkeit anzeigen“
            if kollegen is not None and not isinstance(kollegen, bool):
                raise AnlageError("Ungültige Anfrage.")
            mehr = an.speichern(art, key, b)
            if kollegen is not None and app.config.get("PRAESENZ"):
                app.config["PRAESENZ"].setze_verborgen(mehr["umnummeriert"][1] if mehr.get("umnummeriert") else key, not kollegen)
            if art == "menue":
                # Erst Menü und Wählplan, dann die Ansage. Scheitert sie, bleibt das Menü mit der alten Ansage oder dem Piepton.
                vorlesen = mehr.pop("vorlesen")
                schreiben()
                fehler, geschrieben = an.vorlesen(mehr["id"], vorlesen)
                if geschrieben:
                    schreiben()                          # der Wählplan nennt jetzt die Dateien (statt beep)
                d = an.daten()
                m = next((m for m in d.menues if m["id"] == mehr["id"]), {})
                unbekannt = menue.unbekannte([m], waehlplan.namen(d)).get(m["id"], []) if m else []
                return jsonify(ok=True, warnung=an.meldung, ansage_fehler=fehler, ansage_veraltet=m.get("ansage_veraltet", False),
                               unbekannt=unbekannt, unbekannt_namen=menue.unbekannte_namen(m, unbekannt), **mehr)
            if um := mehr.pop("umnummeriert", None):
                alt, nummer, warnung = um
                hinweise = [warnung] if warnung else []
                schreiben()                              # erst der Wählplan, dann starten die Telefone neu
                try:
                    app.config["PHONEAPP_MOBILE"]["umnummerieren"](alt, nummer)
                    app.config["CHAT"].umnummerieren(alt, nummer)
                except Exception as e:  # noqa: BLE001 – die Nummer ist schon geändert, der Rest lässt sich nachholen
                    print(f"Anlage: {alt} -> {nummer}: Geräte oder Chat nicht umgestellt ({type(e).__name__}: {e})", flush=True)
                    hinweise.append("Geräte oder Chat nicht vollständig umgestellt, bitte die Geräte prüfen.")
                print(f"Anlage: Anschluss {alt} heißt jetzt {nummer}", flush=True)
                if hinweise:
                    mehr["hinweis"] = "\n".join(hinweise)
            if art == "anschluss":
                app.config["SIP_ALIASES"]()              # Adresse aus der E-Mail oder Name geändert
            zugang = mehr.pop("zugang", False)           # neue Leitungen melden sich von selbst an
            antwort = geaendert(**mehr)
            if zugang:
                an.anmelden(key)
            return antwort
        except sqlite3.IntegrityError:
            raise AnlageError("Die Angaben passen nicht zusammen, bitte die Seite neu laden.") from None

    def postfach_einstellungen(nummern) -> list[dict]:
        """Benutzerseite: Einstellungen der Postfächer der eigenen Anschlüsse, ohne PIN"""
        d = an.daten()
        pf = {p["nummer"]: p for p in d.postfaecher}
        if "voicemail" in modul.aus(an.db, False):
            return []
        return [{"nummer": a["nummer"], "name": a["name"], "pin": bool(pf.get(a["nummer"], {}).get("pin")),
                 "eingeschaltet": bool(pf.get(a["nummer"], {}).get("eingeschaltet")),
                 "video_ansage": video_ansage.dateien(an.sounds, a["nummer"])[0].exists(),
                 "email": pf.get(a["nummer"], {}).get("email", ""), "sekunden": pf.get(a["nummer"], {}).get("sekunden", 25)}
                for a in d.anschluesse if a["nummer"] in nummern]
    app.config["VOICEMAIL"]["einstellungen"] = postfach_einstellungen

    @app.put("/api/voicemail/mein/<nr>")
    def postfach_mein(nr):
        """Benutzerseite: eigenes Postfach (portal.py prüft, dass die Nummer dem Benutzer gehört)"""
        b = request.get_json(force=True, silent=True)
        if not isinstance(b, dict):
            raise AnlageError("Ungültige Anfrage.")
        if not any(a["nummer"] == nr for a in an.daten().anschluesse):
            raise AnlageError("Diesen Anschluss gibt es nicht.")
        return geaendert(**an.speichern("postfach", nr, {k: b[k] for k in ("eingeschaltet", "pin", "sekunden", "email") if k in b}))

    @app.delete("/api/anlage/<art>/<key>")
    def anlage_delete(art, key):
        if art not in ARTEN:
            abort(404)
        try:
            an.loeschen(art, key, request.args.get("nachrichten") == "1", request.args.get("rufnummern") == "1")
        except Rueckfrage as e:
            return jsonify(ok=False, error=str(e), bestaetigen=[str(e)]), 409
        if art in ("anschluss", "gruppe"):
            umleitungen.entfernen(key)
            assistenzen.entfernen(key)
        if art == "anschluss":
            if key in (mails := an.db.get(ANSCHLUSS_MAIL, {})):
                an.db.put(ANSCHLUSS_MAIL, {k: v for k, v in mails.items() if k != key})
            portal.nummer_entfernen(an.db, key)
            app.config["SIP_ALIASES"]()
        schreiben()
        warnung = an.postfach_leeren(key) if art in ("anschluss", "gruppe") else ""
        return jsonify(ok=True, warnung=" ".join(w for w in (an.meldung, warnung) if w))

    @app.post("/api/anlage/menue/<int:mid>/ansage")
    def menue_ansage_neu(mid):
        if fehler := an.ansage(mid):
            raise AnlageError(fehler)
        return geaendert()

    @app.get("/api/anlage/menue/<int:mid>/ansage")
    def menue_ansage(mid):
        datei = an.ansage_datei(mid)
        if not any(m["id"] == mid for m in an.daten().menues) or not datei.exists():
            abort(404)
        return send_file(datei, mimetype="audio/wav", max_age=0)

    @app.post("/api/anlage/sprache/probe")
    def sprache_probe():
        b = request.get_json(force=True, silent=True)
        text, voice, speed = an.sprache.eingabe(b if isinstance(b, dict) else {})
        try:
            audio = an.sprache.fuer_telefon(an.sprache.vorlesen(text, voice, speed))
        except menue.MenueFehler:
            raise
        except Exception as e:  # noqa: BLE001 – Piper und ffmpeg, wie ansage()
            print(f"Anlage: Probehören gescheitert ({type(e).__name__}: {e})", flush=True)
            raise AnlageError(f"Die Ansage ließ sich nicht erzeugen: {type(e).__name__}: {e}") from None
        return audio, 200, {"Content-Type": "audio/wav", "Cache-Control": "no-store"}

    def leitungsanzeige(verbindung):
        """Gespräche der Geräte an die dialog-Abos der Cisco-Telefone (gesendet vom SIP-Teil, sharedline.Agent)"""
        abos = app.config.get("CISCO_DIALOG")
        if abos is None:
            return None

        def senden(liste: list) -> None:
            agent = app.config["SHAREDLINE_AGENT"]()
            if agent:
                agent.senden(liste)
        return cisco_dialog.Quelle(abos, verbindung, senden, bereit=lambda: app.config["SHAREDLINE_AGENT"]() is not None)

    import plugins                       # nach allen eigenen Routen, vor dem Wählplan: Plugins (Türöffner) tragen dazu bei
    plugins.register(app, an, cfgdir, demo)
    an.schreiben()
    verbindung = an.plugins.ami = ereignisse() if an.ami else None
    aufnahme_registrieren(app, an, demo, cfgdir, verbindung)
    if an.ami:
        host = os.environ.get("VM_HOST_IP", "").strip()
        an.lampe = Lampe(verbindung, lambda nr: an.nachrichtenstand(postfaecher["boxes"](nr)), an.telefone,
                         lambda box: [a["nummer"] for a in an.daten().anschluesse if box in postfaecher["boxes"](a["nummer"])], host)

        def mit_abo(nummer: str) -> list[str]:
            """Tischtelefone der Nummer mit dialog-Abo (Leitungsanzeige): Der Hinweis-Anruf lässt sie aus"""
            abos = app.config.get("CISCO_DIALOG")
            if abos is None:
                return []
            return sorted(name for name, nr in an.telefone().items() if nr == nummer and abos.hat_abo(name))

        an.halten = Halten(verbindung, app.config["PHONEAPP_MOBILE"]["notify_held"], os.environ.get("SIP_DOMAIN", "").strip(),
                           host, klingeln=lambda: an.einstellungen()["hinweis_ruf"], ohne=mit_abo, auch=Mithoerer(an.lampe, an.aufnahmen, einrichtung.Echotest(assistent),
                                          praesenz_ami.PraesenzAmi(app.config["PRAESENZ"], verbindung) if app.config.get("PRAESENZ") else None,
                                          leitungsanzeige(verbindung), umleitungen,
                                          anruf=lambda nr: app.config["PHONEBOOK"]["anruf"](nr), protokoll=app.config["PROTOKOLL"].ereignis,
                                          sperre=sperre, plugins=an.plugins))
        an.halten.start()
        import ki_empfang                # KI-Empfang: ARI-App ki-empfang (nur mit ARI_URL und ARI_PASS)
        if not demo:
            ki_empfang.register(app, an)
    if not demo:
        threading.Thread(target=an.nachholen, daemon=True, name="anlage").start()
        redundanz.starten(an.redundanz)
        import voicemail_abgleich
        voicemail_abgleich.starten(an, an.redundanz)
        import ablage_abgleich
        import chat_abgleich
        chat_abgleich.starten(app, an.redundanz)
        ablage_abgleich.starten(app, an.redundanz)
        if zeitplan:
            wartung_gemeinsam.starten(zeitplan)
            app.config["ZWEITSERVER"].starten()
