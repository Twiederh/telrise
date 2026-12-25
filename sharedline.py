"""Shared Line für Geräte, die die Leitung nicht selbst abonnieren (z. B. Gigaset-DECT-Basis).

CME klingelt eine Shared Line (voice register dn … shared-line) nur an den Geräten an, die die Leitung per
SUBSCRIBE Event: dialog abonniert haben ("show shared-line details"). Den Teilnehmer führt CME unter dem
From-URI des Abos und sucht seinen Dial-Peer über den Host darin – das Abo muss also nicht vom Gerät selbst
kommen, es muss nur dessen IP im From tragen. Die INVITEs schickt CME dann direkt an das Gerät.

Cisco-Telefone und Telrise Softphone abonnieren selbst. Für jedes andere angemeldete Gerät auf einer Shared Line, das
CME nicht als Teilnehmer führt, hält dieser Dienst stellvertretend das Abo: SUBSCRIBE mit der Geräte-IP im
From, NOTIFYs bestätigen, rechtzeitig erneuern, beim Abmelden des Geräts beenden.

Mobilgeräte (iPhone/iPad, Telrise Softphone) einer Rufnummer: Die Apps melden sich nur an Flexisip an (Push-Gateway).
Flexisip reicht ihre REGISTER hierher weiter; dieser Dienst prüft das Passwort des Pools MOB<Nummer> und
antwortet. Für CME meldet er EINEN Pool MOB<Nummer> mit Flexisip als Ziel an und hält dafür das Shared-Line-
Abo (From = IP von Flexisip). Klingelt die Nummer, schickt CME das INVITE an Flexisip, und Flexisip weckt
und klingelt alle iPhones/iPads der Nummer parallel an. Unaufgeforderte Anfragen der CME an Flexisip
(NOTIFY service-control, REFER, OPTIONS) leitet Flexisip ebenfalls hierher; sie werden bestätigt.

Braucht einen UDP-Port, den CME und Flexisip erreichen: SHARED_LINE_PORT (Standard 5074) auf dem Docker-Host
(VM_HOST_IP). Oberfläche: static/sharedline.js (Tab Telefone).
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import random
import re
import socket
import string
import threading
import time
import xml.etree.ElementTree as ET
from pathlib import Path

from flask import jsonify, request, send_file

import cisco_blf
import cisco_dialog
from cisco_geraete import zusatzleitungen
from db import open_db

BASE = Path(__file__).resolve().parent

EXPIRES = 600
BLF_SAMMELN = 0.3               # Sekunden: Änderungen der Besetztanzeige sammeln, dann ein NOTIFY je BLF-Taste
DIALOG_NOTIFY_PAUSE = 0.2       # Sekunden zwischen 200 auf ein dialog-SUBSCRIBE und dem ersten NOTIFY (topos)
KAMAILIO_NETZ = ipaddress.ip_network("172.16.0.0/12")    # Docker-Netze (Kamailio, Testanlage); nicht 172.104/14 o. ä.
# Anmeldungen der Apps (iPhone/iPad) bei Flexisip: im Hintergrund erneuert iOS sie nicht – sie müssen bis zum
# nächsten Öffnen der App gelten, sonst antwortet Flexisip auf Anrufe mit 404 und es gibt keinen Push.
APP_MAX_EXPIRES = 7 * 24 * 3600
GESPRAECH_MAX = 8 * 3600     # Gespräche an Adressen ohne gemeldetes Ende werden danach vergessen
CHECK_EVERY = 60          # so oft wird die Router-Konfiguration verglichen
MISSING_ROUNDS = 2        # erst abonnieren, wenn das Gerät so oft hintereinander als Teilnehmer fehlt
# Diese Geräte abonnieren selbst (Cisco-Telefone; Jabber/Telrise Softphone haben Gerätenamen CSF…)
SELF_SUBSCRIBING = re.compile(r"^(\d{4}|CiscoMobile|CIPC)", re.I)
CISCO_SUPPORTED = ("replaces,join,sdp-anat,norefersub,resource-priority,extended-refer,X-cisco-callinfo,"
                   "X-cisco-serviceuri,X-cisco-escapecodes,X-cisco-service-control,X-cisco-srtp-fallback,"
                   "X-cisco-monrec,X-cisco-config,X-cisco-sis-7.0.0,X-cisco-xsi-8.5.1")


def _rnd(n: int = 10) -> str:
    return "".join(random.choice(string.ascii_letters + string.digits) for _ in range(n))


def _header(msg: str, name: str) -> str:
    m = re.search(rf"^{name}\s*:\s*(.*)$", msg, re.I | re.M)
    return m.group(1).strip() if m else ""


def parse_dialogs(body: str) -> tuple[str, list[dict]]:
    """dialog-info-XML der CME -> (entity, [{id, call_id, local_tag, remote_tag, state, held, remote_uri, remote_name}]).
    Gehalten: <local>…<param pname="+sip.rendering" pval="no"/> (Cisco schreibt "pval"); läuft das Gespräch
    wieder, fehlen <local>/<remote>."""
    entity = (re.search(r'\bentity="([^"]*)"', body) or [None, ""])[1]
    out = []
    for d in re.findall(r"<dialog\s.*?</dialog>", body, re.S):
        attr = dict(re.findall(r'([\w-]+)="([^"]*)"', d.split(">", 1)[0]))
        rend = re.findall(r'pname="\+sip\.rendering"\s+pval(?:ue)?="([^"]*)"', d)
        rem = re.search(r"<remote>.*?<identity([^>]*)>([^<]*)</identity>", d, re.S)
        out.append({
            "id": attr.get("id", ""), "call_id": attr.get("call-id", ""),
            "local_tag": attr.get("local-tag", ""), "remote_tag": attr.get("remote-tag", ""),
            "state": (re.search(r"<state[^>]*>([^<]*)</state>", d) or [None, ""])[1].strip(),
            "held": "no" in rend,
            "remote_uri": rem.group(2).strip() if rem else "",
            "remote_name": (re.search(r'display="([^"]*)"', rem.group(1)) or [None, ""])[1].strip() if rem else "",
        })
    return entity, out


PIDF_RPID = "urn:ietf:params:xml:ns:pidf:status:rpid"


def parse_presence(body: str) -> str | None:
    """presence-NOTIFY der CME (PIDF) -> "spricht" (on-the-phone) | "frei" (Open) | None (nicht lesbar oder Closed).

    Die CME liefert nur diese zwei Zustände (Klingeln und Halten sind nicht zu erkennen, Halten bleibt "spricht").
    Die Activities werden über den Namensraum gesucht, das Präfix wechselt.
    """
    try:
        root = ET.fromstring((body or "").strip())
    except ET.ParseError:
        return None
    if not root.tag.endswith("}presence"):
        return None
    basic = [(e.text or "").strip().lower() for e in root.iter() if e.tag.endswith("}basic")]
    if not basic or any(b != "open" for b in basic):
        return None                     # Closed: Telefon nicht angemeldet -> nichts bekannt
    if any(e.tag == f"{{{PIDF_RPID}}}on-the-phone" for e in root.iter()):
        return "spricht"
    return "frei"


def _headers(msg: str, name: str) -> list[str]:
    return [v.strip() for v in re.findall(rf"^{name}\s*:\s*(.*)$", msg, re.I | re.M)]


def _tail(n: str) -> str:
    d = re.sub(r"\D", "", n or "")
    return d[-8:] if len(d) >= 8 else d


def _md5(text: str) -> str:
    return hashlib.md5(text.encode()).hexdigest()


def digest_params(hdr: str) -> dict:
    return {k.lower(): (v1 if v1 else v2) for k, v1, v2 in re.findall(r'(\w+)=(?:"([^"]*)"|([^\s,]+))', hdr)}


def digest_response(p: dict, method: str, user: str, password: str, uri: str, cnonce: str = "", nc: str = "") -> str:
    ha1 = _md5(f"{user}:{p['realm']}:{password}")
    ha2 = _md5(f"{method}:{uri}")
    if "auth" in p.get("qop", ""):
        return _md5(f"{ha1}:{p['nonce']}:{nc}:{cnonce}:auth:{ha2}")
    return _md5(f"{ha1}:{p['nonce']}:{ha2}")


def authorization(challenge: str, method: str, uri: str, user: str, password: str) -> str:
    p = digest_params(challenge)
    if "auth" in p.get("qop", ""):
        cnonce, nc = _rnd(16), "00000001"
        resp = digest_response(p, method, user, password, uri, cnonce, nc)
        return (f'Digest username="{user}", realm="{p["realm"]}", nonce="{p["nonce"]}", uri="{uri}", '
                f'response="{resp}", algorithm=MD5, cnonce="{cnonce}", nc={nc}, qop=auth')
    resp = digest_response(p, method, user, password, uri)
    return f'Digest username="{user}", realm="{p["realm"]}", nonce="{p["nonce"]}", uri="{uri}", response="{resp}", algorithm=MD5'


def parse_shared_users(out: str) -> dict[str, set[str]]:
    """show shared-line details -> {"+4961…": {"192.168.20.46", …}}"""
    res: dict[str, set[str]] = {}
    cur = None
    for line in out.splitlines():
        m = re.match(r"^\s*Shared-Line:\s*'([^']+)'", line)
        if m:
            cur = res.setdefault(m.group(1), set())
            continue
        m = re.match(r"^\s*\d+\s+(\S+)@(\d+\.\d+\.\d+\.\d+)\s", line)
        if m and cur is not None:
            cur.add(m.group(2))
    return res


def wanted(dns: dict, pools: dict, brief: dict, users: dict[str, set[str]]) -> list[dict]:
    """Geräte auf Shared Lines, die nicht selbst abonnieren: [{number, ip, pool}]"""
    out = []
    for tag, p in pools.items():
        # Jabber/Telrise Softphone (CSF…) abonnieren selbst; Mobilgeräte-Pools (MOB…) übernimmt dieser Dienst
        if SELF_SUBSCRIBING.match(p.get("type", "")) or p.get("device_id", "").upper().startswith("CSF"):
            continue
        b = brief.get(tag) or {}
        if b.get("state") != "REGISTERED" or not b.get("ip"):
            continue
        for ln in p.get("numbers", []):
            dn = dns.get(ln["dn"]) or {}
            if dn.get("shared") and dn.get("number"):
                out.append({"number": dn["number"], "ip": b["ip"], "pool": tag})
    return out


def praesenz_cme_aktiv() -> bool:
    """Schalter PRAESENZ_CME (Standard an): 0/nein/aus = keine presence-Abos an die CME."""
    return os.environ.get("PRAESENZ_CME", "1").strip().lower() not in ("0", "nein", "aus", "false", "off")


def presence_nummern(anlage, dns: dict, aktiv: bool) -> set[str]:
    """DNs, deren Gesprächszustand per presence-Abo bei der CME beobachtet wird (leer = keine Abos)."""
    if not aktiv:
        return set()
    try:
        return {n["number"] for n in anlage.numbers() if n.get("number")}
    except Exception:  # noqa: BLE001
        return {d["number"] for d in dns.values() if d.get("number")}


class Sub:
    def __init__(self, number: str, ip: str, pool: str):
        self.number, self.ip, self.pool = number, ip, pool
        self.call_id, self.tag = _rnd(16), _rnd(9)
        self.to_tag, self.cseq, self.target = "", 20, ""
        self.state, self.error, self.since, self.next = "neu", "", 0.0, 0.0
        self.von = ""               # From-URI, sonst sip:<nummer>@<ip>
        self.event, self.accept = "dialog", "application/dialog-info+xml"
        self.contact = ""           # Contact-URI, sonst sip:<nummer>@<eigene Adresse>:<Port> (wie die Shared-Line-Geräte)
        self.zustand = None         # nur presence: letzter gelesener Zustand ("frei" | "spricht"), None = noch keiner

    @property
    def key(self) -> tuple[str, str]:
        return self.number, self.ip


class Reg:
    """Anmeldung eines Mobilgeräte-Pools an CME (Contact = Flexisip)."""

    def __init__(self, number: str, device: str, username: str, password: str):
        self.number, self.device, self.username, self.password = number, device, username, password
        # Call-ID je Pool fest, CSeq aus der Uhrzeit: Nach einem Neustart von telrise ist das REGISTER für die CME eine
        # Auffrischung. Mit neuer Call-ID galten zwei Anmeldungen, und die CME nahm den Pool bis zum Ablauf der alten
        # (bis 10 min) von der Shared Line – die Apps klingelten solange nicht.
        self.call_id = hashlib.md5(f"telrise-reg:{device}".encode()).hexdigest()[:16]
        self.tag, self.cseq = _rnd(9), int(time.time())
        self.state, self.error, self.since, self.next = "neu", "", 0.0, 0.0


class Agent:
    def __init__(self, cme: str, host: str, port: int, flexisip: str = "", credentials=None, realm: str = "telrise"):
        self.cme, self.host, self.port = cme, host, port
        self.flexisip = flexisip                      # "IP:Port" von Flexisip (Contact der Mobilgeräte-Pools)
        self.credentials = credentials or (lambda name: {})   # Mobilgerät: Name -> {number, password}
        self.realm = realm
        self.regs: dict[str, Reg] = {}
        self.nonces: dict[str, float] = {}
        self.app_regs: dict[str, float] = {}          # Nummer -> letzte erfolgreiche App-Anmeldung
        # Mobilgerät (Anmeldename, klein) -> {name, number, time, expires, ip, ua}; für die Anzeige in telrise
        self.app_devices: dict[str, dict] = {}
        self.subs: dict[tuple[str, str], Sub] = {}
        # presence-Abos je DN (Gesprächszustand für die Besetztanzeige); eigene Sperre, weil die NOTIFYs während
        # des Abonnierens im Empfangsthread ausgewertet werden
        self.pres: dict[str, Sub] = {}
        self.plock = threading.Lock()
        self.on_cme_gespraech = None   # (nummer, "spricht" | "frei" | "unbekannt" | None = Abo entfernt)
        self.on_cme_quelle = None      # (bool): mindestens ein Abo liefert einen Zustand
        self._cme_quelle = None
        self.missing: dict[tuple[str, str], int] = {}
        self.lock = threading.Lock()
        self.waiting: dict[tuple[str, int], tuple[threading.Event, list]] = {}
        # Gehaltene Gespräche (Nummer, Call-ID) -> Dialog; Rückrufe setzt register() (Push an die Mobilgeräte)
        self.held: dict[tuple[str, str], dict] = {}
        self.on_held = None
        self.on_held_end = None
        self.on_app_reg = None      # (gerät, angemeldet): App bei Kamailio an- oder abgemeldet
        # Gespräche der Apps an Adressen (Kamailio meldet Beginn und Ende): Call-ID -> (Nummer, Beginn)
        self.gespraeche: dict[str, tuple[str, float]] = {}
        self.on_gespraech = None    # (nummer, call_id, "spricht" | None)
        self.blf = None             # cisco_blf.BlfAbos: BLF-Tasten (teilt die Sperre mit self.cisco)
        self.cisco = None           # cisco_dialog.Abos: dialog-Abos der Tischtelefone (nur ohne CME)
        # Erstes NOTIFY eines neuen dialog-Abos geht erst nach DIALOG_NOTIFY_PAUSE (Timer, nicht im Empfangsthread);
        # bis dahin warten weitere NOTIFYs desselben Abos (Call-ID) dahinter. Kommt es mit 404 zurück, einmal neu.
        self._wartend: dict[str, list] = {}
        self._erst: dict[tuple[str, int], float] = {}     # (Call-ID, CSeq) des ersten NOTIFY -> Zeit
        self._wlock = threading.Lock()
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("0.0.0.0", port))
        threading.Thread(target=self._recv_loop, daemon=True, name="sharedline-recv").start()

    # ---------- SIP ----------

    def _send(self, text: str) -> None:
        self.sock.sendto(text.encode(), (self.cme, 5060))

    def _senden_jetzt(self, addr, text: str) -> None:
        try:
            self.sock.sendto(text.encode(), tuple(addr))
        except OSError as e:
            print(f"sharedline: NOTIFY nicht gesendet ({type(e).__name__})", flush=True)

    def senden(self, liste: list) -> None:
        """NOTIFYs der Leitungsanzeige (cisco_dialog): [(Adresse, Text), …]. Wartet das erste NOTIFY eines Abos noch,
        kommen spätere derselben Call-ID dahinter (Reihenfolge = Version/CSeq)."""
        with self._wlock:
            for addr, text in liste:
                w = self._wartend.get(_header(text, "Call-ID"))
                if w is not None:
                    w.append((addr, text))
                else:
                    self._senden_jetzt(addr, text)

    def _abo_voll(self, call_id: str) -> list:
        return self.cisco.voll(call_id) or (self.blf.voll(call_id) if self.blf else [])

    def _erst_senden(self, call_id: str) -> None:
        """Timer nach DIALOG_NOTIFY_PAUSE: das erste NOTIFY eines Abos und alles, was dahinter wartet. Wartet mehr als
        eins, geht stattdessen ein einziges volles NOTIFY mit dem jetzigen Stand hinaus: Kurz hintereinander gesendete
        NOTIFYs verarbeiten verschiedene Kamailio-Prozesse und überholen sich (Z5: gehalten kam vor confirmed an)."""
        with self.cisco.lock, self._wlock:      # Reihenfolge wie cisco_dialog: Abos.lock vor _wlock
            liste = self._wartend.pop(call_id, [])
            if len(liste) > 1:
                liste = self._abo_voll(call_id) or liste
            jetzt = time.time()
            for k in [k for k, t in self._erst.items() if t + 30 < jetzt]:
                del self._erst[k]
            for i, (addr, text) in enumerate(liste):
                if i == 0:
                    m = re.match(r"(\d+)", _header(text, "CSeq"))
                    if m:
                        self._erst[(call_id, int(m.group(1)))] = jetzt
                self._senden_jetzt(addr, text)

    def _erst_antwort(self, call_id: str, cseq: int, status: str) -> None:
        """Antwort auf ein NOTIFY: war es das erste eines Abos und kam 404 (Kamailio kannte den Abo-Dialog noch
        nicht), einmal ein neues volles NOTIFY nach der Pause"""
        with self._wlock:
            if self._erst.pop((call_id, cseq), None) is None or status != "404":
                return

        def nochmal() -> None:
            try:
                with self.cisco.lock:
                    self.senden(self._abo_voll(call_id))
            except Exception as e:  # noqa: BLE001
                print(f"sharedline: dialog-NOTIFY nicht wiederholt ({type(e).__name__})", flush=True)
        print("sharedline: erstes dialog-NOTIFY mit 404 zurück, noch einmal", flush=True)
        t = threading.Timer(DIALOG_NOTIFY_PAUSE, nochmal)
        t.daemon = True
        t.start()

    def _von_kamailio(self, addr) -> bool:
        """Absender ist Kamailio: HOST_IP, 127.0.0.1 oder ein Docker-Netz (172.16.0.0/12)"""
        if addr[0] in (self.host, "127.0.0.1"):
            return True
        try:
            return ipaddress.ip_address(addr[0]) in KAMAILIO_NETZ
        except ValueError:
            return False

    def _dialog_abo(self, msg: str, addr, abos=None) -> None:
        """SUBSCRIBE Event: dialog oder presence eines Tischtelefons, von Kamailio (X-Telrise-Geraet) -> cisco_dialog, cisco_blf"""
        if not self._von_kamailio(addr):
            self._reply(msg, addr, "403 Forbidden")
            return
        # unter der Sperre der Abos: NOTIFYs eines Abos gehen in der Reihenfolge ihrer Version/CSeq hinaus
        with self.cisco.lock:
            try:
                antwort, notifies = (abos or self.cisco).subscribe(msg, addr)
            except Exception as e:  # noqa: BLE001
                print(f"sharedline: dialog-Abo: {type(e).__name__}", flush=True)
                self._reply(msg, addr, "500 Server Internal Error")
                return
            self.sock.sendto(antwort.encode(), addr)
            ziel = cisco_dialog.ziel(msg, addr, (self.host,))
            if notifies and antwort.startswith("SIP/2.0 2") and not cisco_dialog._tag(_header(msg, "To")):
                # Neues Abo: Kamailio (topos) kennt den Abo-Dialog erst, wenn es die 200 verarbeitet hat; ein NOTIFY
                # im selben Augenblick beantwortete es mit 404 (Testanlage, Ablauf S28). Deshalb per Timer nach der
                # Pause; spätere NOTIFYs desselben Abos warten dahinter (senden). Auffrischen geht sofort.
                cid = _header(msg, "Call-ID")
                with self._wlock:
                    self._wartend.setdefault(cid, []).extend((ziel, n) for n in notifies)
                t = threading.Timer(DIALOG_NOTIFY_PAUSE, self._erst_senden, (cid,))
                t.daemon = True
                t.start()
            else:
                self.senden([(ziel, n) for n in notifies])

    def _angenommen(self, msg: str, addr) -> None:
        """Kamailio meldet, welches Gerät einen Anruf von Asterisk angenommen hat (Leitungsanzeige)"""
        self._reply_ok(msg, addr)
        if self.cisco is None or not self._von_kamailio(addr):
            return
        try:
            with self.cisco.lock:
                self.senden(self.cisco.angenommen(_header(msg, "X-Telrise-Call"), _header(msg, "X-Telrise-Geraet")))
        except Exception as e:  # noqa: BLE001
            print(f"sharedline: angenommen: {type(e).__name__}", flush=True)

    def _reply_ok(self, req: str, addr) -> None:
        keep = [l for l in req.split("\r\n") if re.match(r"(Via|From|To|Call-ID|CSeq)\s*:", l, re.I)]
        self.sock.sendto("\r\n".join(["SIP/2.0 200 OK"] + keep + ["Content-Length: 0", "", ""]).encode(), addr)

    def _recv_loop(self) -> None:
        while True:
            try:
                data, addr = self.sock.recvfrom(65535)
            except OSError:
                time.sleep(1)
                continue
            msg = data.decode(errors="replace")
            try:
                self._verarbeiten(msg, addr)
            except Exception as e:  # noqa: BLE001 – eine kaputte Nachricht darf den Empfang nicht beenden
                print(f"sharedline: Nachricht nicht verarbeitet: {type(e).__name__}", flush=True)

    def _verarbeiten(self, msg: str, addr) -> None:
        if msg.startswith("SIP/2.0"):
            m = re.match(r"(\d{1,10})\s+(\w+)", _header(msg, "CSeq"))
            if m:
                w = self.waiting.get((_header(msg, "Call-ID"), int(m.group(1))))
                code = msg.split()[1]
                if w and not code.startswith("1"):
                    w[1].append(msg)
                    w[0].set()
                elif self.cisco is not None and m.group(2).upper() == "NOTIFY" and not code.startswith("1") \
                        and self._von_kamailio(addr):
                    if code == "481":
                        for abos in filter(None, (self.cisco, self.blf)):
                            abos.weg(_header(msg, "Call-ID"))       # das Telefon kennt das Abo nicht mehr
                    if self.blf is not None:
                        self.blf.bestaetigt(_header(msg, "Call-ID"), int(m.group(1)), code)
                    self._erst_antwort(_header(msg, "Call-ID"), int(m.group(1)), code)
        elif msg.startswith("SUBSCRIBE") and self.cisco is not None \
                and _header(msg, "Event").split(";")[0].strip().lower() == "dialog":
            self._dialog_abo(msg, addr, self.cisco)
        elif msg.startswith("SUBSCRIBE") and self.blf is not None \
                and _header(msg, "Event").split(";")[0].strip().lower() == "presence":
            self._dialog_abo(msg, addr, self.blf)
        elif msg.startswith("REGISTER"):
            try:
                self._app_register(msg, addr)
            except Exception:  # noqa: BLE001
                self._reply(msg, addr, "500 Server Internal Error")
        elif msg.startswith("NOTIFY") and _header(msg, "Event").lower() == "x-telrise-app":
            # Kamailio meldet eine erfolgreiche Anmeldung einer App (Digest prüft Kamailio selbst)
            self._reply_ok(msg, addr)
            if self._von_kamailio(addr):
                self._app_registered(msg)
        elif msg.startswith("NOTIFY") and _header(msg, "Event").lower() == "x-telrise-angenommen":
            self._angenommen(msg, addr)
        elif msg.startswith("NOTIFY") and _header(msg, "Event").lower() == "x-telrise-gespraech":
            # Kamailio meldet Beginn/Ende eines Gesprächs einer App an eine Adresse (läuft an Asterisk/CME vorbei)
            self._reply_ok(msg, addr)
            if self._von_kamailio(addr):
                try:
                    self._gespraech(msg)
                except Exception as e:  # noqa: BLE001
                    print(f"sharedline: Gespräch melden: {type(e).__name__}", flush=True)
        elif msg.startswith("NOTIFY") and _header(msg, "Event").lower().startswith("presence"):
            # Antwort und NOTIFY kommen von einer anderen Adresse als der der CME (z. B. der des Routers):
            # zugeordnet wird über Call-ID und Tags, nicht über die Absenderadresse
            self._reply_ok(msg, addr)
            try:
                self._presence_notify(msg)
            except Exception as e:  # noqa: BLE001
                print(f"sharedline: presence auswerten: {type(e).__name__}", flush=True)
        elif msg.strip():
            # NOTIFY (Event: dialog, service-control), REFER, OPTIONS u. a. bestätigen – ohne die Bestätigung
            # des ersten NOTIFY nimmt CME das Gerät nicht in die Shared Line auf
            self._reply_ok(msg, addr)
            if msg.startswith("NOTIFY") and _header(msg, "Event").lower().startswith("dialog"):
                self._log_dialog(msg)
                try:
                    self._track_held(msg)
                except Exception as e:  # noqa: BLE001
                    print(f"sharedline: Halten auswerten: {e}", flush=True)

    _last_dialog: dict = {}

    def _log_dialog(self, msg: str) -> None:
        """Diagnose: Inhalt der dialog-NOTIFYs der CME knapp ins Log (Gehalten/Übernehmen auf der Shared Line)."""
        body = msg.split("\r\n\r\n", 1)[1] if "\r\n\r\n" in msg else ""
        to = _header(msg, "To")
        if self._last_dialog.get(to) == body:
            return
        if len(self._last_dialog) > 500:
            self._last_dialog.clear()
        self._last_dialog[to] = body
        _, dialogs = parse_dialogs(body)
        parts = [f"{d['id'] or '?'} {d['state'] or '?'} call-id={d['call_id']} local-tag={d['local_tag']} "
                 f"remote-tag={d['remote_tag']} {'GEHALTEN ' if d['held'] else ''}remote={d['remote_uri']}"
                 for d in dialogs]
        print(f"sharedline: dialog-NOTIFY an {to}: " + ("; ".join(parts) or "keine Dialoge"), flush=True)

    def _track_held(self, msg: str) -> None:
        """Nur Abos der Mobilgeräte-Pools (From/To = eigene Adresse): Gespräche, die ein anderes Gerät der Shared
        Line hält, an on_held(nummer, dialog, holder) melden; fortgesetzt/beendet -> on_held_end(nummer, call_id)."""
        m = re.search(r"sip:([^@;>]+)@([^;>:]+)", _header(msg, "To"))
        if not m or m.group(2) != self.host:
            return
        number = m.group(1)
        body = msg.split("\r\n\r\n", 1)[1] if "\r\n\r\n" in msg else ""
        entity, dialogs = parse_dialogs(body)
        holder_host = (re.search(r"@([^;>:]+)", entity) or [None, ""])[1]
        for d in dialogs:
            if not d["call_id"]:
                continue
            key = (number, d["call_id"])
            if d["held"] and d["state"] != "terminated" and d["remote_uri"]:
                # Hält ein Mobilgerät selbst (Contact = Flexisip/diese Adresse), braucht es keinen Hinweis
                if key not in self.held and holder_host != self.host:
                    self.held[key] = d
                    if self.on_held:
                        self.on_held(number, d, entity)
            elif self.held.pop(key, None) is not None and self.on_held_end:
                self.on_held_end(number, d["call_id"])

    def _reply(self, req: str, addr, status: str, extra: list[str] | None = None) -> None:
        keep = [l for l in req.split("\r\n") if re.match(r"(Via|From|Call-ID|CSeq)\s*:", l, re.I)]
        to = _header(req, "To")
        if ";tag=" not in to:
            to += f";tag={_rnd(8)}"
        lines = [f"SIP/2.0 {status}"] + keep + [f"To: {to}"] + (extra or []) + ["Content-Length: 0", "", ""]
        self.sock.sendto("\r\n".join(lines).encode(), addr)

    def _app_register(self, msg: str, addr) -> None:
        """REGISTER einer App über Flexisip: Name (Anmeldename) und Passwort des Mobilgeräts prüfen.
        Das Gerät muss zur Nummer im To gehören."""
        m = re.search(r"sip:([^@;>]+)@", _header(msg, "To"))
        number = m.group(1) if m else ""
        auth = _header(msg, "Authorization")
        now = time.time()
        for n, t in list(self.nonces.items()):
            if now - t > 600:
                del self.nonces[n]
        ok, known = False, True
        if auth:
            p = digest_params(auth)
            acc = self.credentials(p.get("username", "")) or {}
            known = bool(acc) and _tail(acc.get("number", "")) == _tail(number)
            if known and p.get("nonce") in self.nonces and p.get("realm") == self.realm:
                want = digest_response(p, "REGISTER", p["username"], acc["password"], p.get("uri", ""),
                                       p.get("cnonce", ""), p.get("nc", ""))
                ok = want == p.get("response")
        if not ok:
            if not known:
                self._reply(msg, addr, "403 Forbidden",
                            ["Warning: 399 telrise \"Gerät in telrise nicht angelegt oder andere Nummer\""])
                return
            nonce = _rnd(24)
            self.nonces[nonce] = now
            self._reply(msg, addr, "401 Unauthorized",
                        [f'WWW-Authenticate: Digest realm="{self.realm}", nonce="{nonce}", algorithm=MD5, qop="auth"'])
            return
        try:
            expires = min(int(_header(msg, "Expires") or 600), APP_MAX_EXPIRES)
        except ValueError:
            expires = 600
        contacts = _headers(msg, "Contact")
        extra = [f"Contact: {c}" + ("" if "expires=" in c.lower() or c == "*" else f";expires={expires}") for c in contacts]
        extra.append(f"Expires: {expires}")
        if expires:
            self.app_regs[number] = now
        name = p.get("username", "")
        m = re.search(r"<sip:[^@>]+@([^:;>]+)", contacts[0]) if contacts else None
        self.app_devices[name.lower()] = {"name": name, "number": number, "time": now, "expires": expires,
                                          "ip": m.group(1) if m else "", "ua": _header(msg, "User-Agent")[:60]}
        self._reply(msg, addr, "200 OK", extra)

    def _app_registered(self, msg: str) -> None:
        """Anmeldung einer App, gemeldet von Kamailio (X-Telrise-Device/-Number/-Expires/-Source/-UA)."""
        name = _header(msg, "X-Telrise-Device").strip()
        number = _header(msg, "X-Telrise-Number").strip()
        if not name or not number:
            return
        try:
            expires = min(int(_header(msg, "X-Telrise-Expires") or 600), APP_MAX_EXPIRES)
        except ValueError:
            expires = 600
        now = time.time()
        if expires:
            self.app_regs[number] = now
        self.app_devices[name.lower()] = {"name": name, "number": number, "time": now, "expires": expires,
                                          "ip": _header(msg, "X-Telrise-Source").strip(),
                                          "ua": _header(msg, "X-Telrise-UA")[:60]}
        if self.on_app_reg:
            self.on_app_reg(name, expires > 0)

    def neustart(self, geraet: str) -> bool:
        """Tischtelefon neu starten lassen (NOTIFY service-control über Kamailio, das ihn am Gerät zustellt).
        True bei 200, False bei 480, anderem Fehler oder Zeitablauf (2 s)."""
        # Ohne die Call-ID der laufenden Anmeldung antwortet ein 8865 (14.4.1) mit 400 und startet nicht neu.
        # Nur die Stempel, mit denen es am Gerät geprüft ist (20.12., ohne Headset).
        stamp = "{00000000-0000-0000-0000-000000000000}"
        body = f"action=restart\r\nRegisterCallId={{{self._anmelde_call_id(geraet)}}}\r\n" + "".join(
            f"{k}VersionStamp={stamp}\r\n" for k in ("Config", "Dialplan", "Softkey", "FeatureControl"))
        return self._an_geraet(geraet, "NOTIFY", ["Event: service-control", "Subscription-State: active",
                                                  "Content-Type: text/plain"], body)

    def _angemeldete_nummer(self, geraet: str) -> str:
        """Nummer, unter der Kamailio das Gerät kennt. Nach einer Nummernänderung ist das bis zum Neustart die alte,
        unter der neuen fände Kamailio es nicht und der Neustart käme nie an (25.12.)."""
        if not (konto := self.credentials(geraet)):
            return ""
        da = self.app_devices.get(geraet.lower()) or {}
        gilt = da.get("expires") and da.get("time", 0) + da["expires"] > time.time()
        return str((gilt and da.get("number")) or konto.get("number", "")).strip()

    def _anmelde_call_id(self, geraet: str) -> str:
        """Call-ID der laufenden Anmeldung eines Tischtelefons aus Kamailio (RPC), "" wenn nicht zu ermitteln"""
        import sip_trace_web
        import standort_status
        try:
            rpc = sip_trace_web.kamailio_rpc(standort_status.rpc_url())
            adr = str(rpc("htable.get", "adr", geraet.lower())["item"]["value"]).rpartition("/")[2]
            nummer = self._angemeldete_nummer(geraet)
            kontakte = [c["Contact"] for c in rpc("ul.lookup", "location", nummer)["Contacts"]]
            passend = [c for c in kontakte if re.search(rf"[:@]{re.escape(adr)}(;|$)", str(c["Address"]))
                       or re.search(rf"[:@]{re.escape(adr)}(;|$)", str(c.get("Received", "")))]
            return str(max(passend, key=lambda c: c.get("Last-Modified", 0))["Call-ID"])
        except Exception as e:  # noqa: BLE001  (nicht angemeldet, Kamailio nicht erreichbar, unerwartete Antwort)
            print(f"Neustart von {geraet}: Anmeldung nicht gefunden ({type(e).__name__})", flush=True)
            return ""

    def umleitung_zeigen(self, geraet: str, leitung: int, ziel: str, voicemail: bool) -> bool:
        """Stand der Rufumleitung einer Leitung (ab 1) ans Display eines 8845/88xx, leeres Ziel = aus. Format wie
        sip_send_callforward im Asterisk-Patch von usecallmanager.nz (REFER mit remotecc-Anweisung)."""
        ziel = re.sub(r"[^0-9+*#]", "", ziel)
        cid = _rnd(8)
        return self._an_geraet(geraet, "REFER", [
            f"Refer-To: cid:{cid}", f"Referred-By: <sip:telrise@{self.host}:{self.port}>", "Require: norefersub",
            f"Content-Id: {cid}", "Content-Type: application/x-cisco-remotecc-request+xml"],
            '<?xml version="1.0" encoding="UTF-8"?>\n<x-cisco-remotecc-request>\n<cfwdallupdate>\n'
            f"<linenumber>{int(leitung)}</linenumber>\n<fwdaddress>{ziel}</fwdaddress>\n"
            f"<tovoicemail>{'on' if voicemail else 'off'}</tovoicemail>\n</cfwdallupdate>\n</x-cisco-remotecc-request>\n")

    def _an_geraet(self, geraet: str, methode: str, kopf: list[str], inhalt: str) -> bool:
        """Anfrage ohne Dialog an genau ein Tischtelefon (Kamailio, route NEUSTART). True bei 2xx."""
        nummer = self._angemeldete_nummer(geraet)
        if not nummer or ":" not in self.flexisip:
            return False
        ziel, _, zport = self.flexisip.rpartition(":")
        call_id = f"{_rnd(16)}@telrise"
        msg = "\r\n".join([
            f"{methode} sip:{nummer}@{self.realm} SIP/2.0",
            f"Via: SIP/2.0/UDP {self.host}:{self.port};branch=z9hG4bK{_rnd()};rport",
            f"From: <sip:telrise@{self.realm}>;tag={_rnd(8)}",
            f"To: <sip:{nummer}@{self.realm}>",
            f"Call-ID: {call_id}", f"CSeq: 1 {methode}", "Max-Forwards: 70",
            f"Contact: <sip:telrise@{self.host}:{self.port}>",
            f"X-Telrise-Geraet: {geraet}", *kopf, f"Content-Length: {len(inhalt)}", "", inhalt])
        ev, box = threading.Event(), []
        self.waiting[(call_id, 1)] = (ev, box)
        try:
            self.sock.sendto(msg.encode(), (ziel, int(zport)))
            ev.wait(2)
        except (OSError, ValueError):
            return False
        finally:
            self.waiting.pop((call_id, 1), None)
        return bool(box) and box[0].split()[1].startswith("2")

    def _gespraech(self, msg: str) -> None:
        """Beginn oder Ende eines Gesprächs einer App an eine Adresse (X-Telrise-Number/-Call/-Zustand)."""
        number = _header(msg, "X-Telrise-Number").strip()
        call_id = _header(msg, "X-Telrise-Call").strip()
        zustand = _header(msg, "X-Telrise-Zustand").strip().lower()
        if not number or not call_id or zustand not in ("beginn", "ende"):
            return
        self.gespraeche_abraeumen()
        if zustand == "beginn":
            self.gespraeche[call_id] = (number, time.time())
        else:
            # Ende meldet die Nummer des Beginns, falls bekannt (sonst die gemeldete)
            number = (self.gespraeche.pop(call_id, None) or (number, 0.0))[0]
        if self.on_gespraech:
            self.on_gespraech(number, call_id, "spricht" if zustand == "beginn" else None)

    def gespraeche_abraeumen(self) -> None:
        """Gespräche ohne Ende (Kamailio neu gestartet, BYE verloren) nach 8 h vergessen."""
        grenze = time.time() - GESPRAECH_MAX
        for cid in [c for c, (_n, t) in list(self.gespraeche.items()) if t < grenze]:
            nummer = self.gespraeche.pop(cid)[0]
            if self.on_gespraech:
                self.on_gespraech(nummer, cid, None)

    def app_status(self) -> list[dict]:
        """Anmeldungen der Mobilgeräte bei Flexisip: angemeldet (gültig), abgelaufen oder abgemeldet."""
        now = time.time()
        out = []
        for d in self.app_devices.values():
            until = d["time"] + d["expires"]
            state = "abgemeldet" if not d["expires"] else ("angemeldet" if until > now else "abgelaufen")
            out.append({**d, "time": int(d["time"]), "until": int(until), "state": state})
        return sorted(out, key=lambda d: d["name"].lower())

    # ---------- Anmeldung der Mobilgeräte-Pools an CME ----------

    def _register(self, r: Reg, expires: int) -> str:
        auth = ""
        for _ in range(2):
            r.cseq += 1
            fhost, _, fport = self.flexisip.partition(":")
            lines = [
                f"REGISTER sip:{self.cme} SIP/2.0",
                f"Via: SIP/2.0/UDP {self.host}:{self.port};branch=z9hG4bK{_rnd()};rport",
                f"From: <sip:{r.number}@{self.cme}>;tag={r.tag}",
                f"To: <sip:{r.number}@{self.cme}>",
                f"Call-ID: {r.call_id}",
                f"CSeq: {r.cseq} REGISTER",
                "Max-Forwards: 70",
                f"Supported: {CISCO_SUPPORTED}",
                f'Contact: <sip:{r.number}@{fhost}:{fport or 5062};transport=udp>;'
                f'+u.sip!devicename.ccm.cisco.com="{r.device}";+u.sip!model.ccm.cisco.com="503"',
                f"Expires: {expires}",
                "User-Agent: Cisco-CSF",
            ]
            if auth:
                lines.append(f"Authorization: {auth}")
            ev, box = threading.Event(), []
            self.waiting[(r.call_id, r.cseq)] = (ev, box)
            try:
                for _ in range(3):
                    self._send("\r\n".join(lines + ["Content-Length: 0", "", ""]))
                    if ev.wait(2):
                        break
            finally:
                self.waiting.pop((r.call_id, r.cseq), None)
            if not box:
                return "Zeitüberschreitung"
            resp = box[0]
            code = resp.split()[1]
            if code in ("401", "407") and not auth and r.password:
                ch = _header(resp, "WWW-Authenticate") or _header(resp, "Proxy-Authenticate")
                auth = authorization(ch, "REGISTER", f"sip:{self.cme}", r.username, r.password)
                continue
            if code.startswith("2"):
                return ""
            if "another client" in resp:
                # alte Anmeldung mit anderer Call-ID gilt noch: beim nächsten Versuch neu beginnen
                r.call_id, r.tag = _rnd(16), _rnd(9)
            return resp.splitlines()[0][8:]
        return "Anmeldung abgelehnt"

    def sync_regs(self, mobile: list[dict]) -> None:
        """mobile: [{number, device, username, password}] - Pools MOB<Nummer> an CME anmelden."""
        if not self.flexisip:
            return
        now = time.time()
        want = {m["device"]: m for m in mobile}
        with self.lock:
            for dev, r in list(self.regs.items()):
                if dev not in want:
                    self._register(r, 0)
                    del self.regs[dev]
            for dev, m in want.items():
                r = self.regs.get(dev)
                if r is None or (r.username, r.password) != (m["username"], m["password"]):
                    r = self.regs[dev] = Reg(m["number"], dev, m["username"], m["password"])
                if now >= r.next:
                    err = self._register(r, EXPIRES)
                    r.error, r.state = err, ("angemeldet" if not err else "Fehler")
                    if not err and not r.since:
                        r.since = now
                    r.next = now + (EXPIRES * 0.8 if not err else 60)

    def reg_status(self) -> list[dict]:
        with self.lock:
            return [{"number": r.number, "device": r.device, "state": r.state, "error": r.error,
                     "since": int(r.since), "apps": int(self.app_regs.get(r.number, 0))} for r in self.regs.values()]

    def _subscribe(self, s: Sub, expires: int) -> str:
        s.cseq += 1
        to = f"<sip:{s.number}@{self.cme}>" + (f";tag={s.to_tag}" if s.to_tag else "")
        target = s.target or f"sip:{s.number}@{self.cme}"
        msg = "\r\n".join([
            f"SUBSCRIBE {target} SIP/2.0",
            f"Via: SIP/2.0/UDP {self.host}:{self.port};branch=z9hG4bK{_rnd()};rport",
            f"From: <{s.von or f'sip:{s.number}@{s.ip}'}>;tag={s.tag}",
            f"To: {to}",
            f"Call-ID: {s.call_id}",
            f"CSeq: {s.cseq} SUBSCRIBE",
            "Max-Forwards: 70",
            f"Event: {s.event}",
            f"Accept: {s.accept}",
            f"Expires: {expires}",
            f"Contact: <{s.contact or f'sip:{s.number}@{self.host}:{self.port}'};transport=udp>",
            "Allow: ACK,BYE,CANCEL,INVITE,NOTIFY,OPTIONS,REFER,REGISTER,UPDATE,SUBSCRIBE",
            "User-Agent: telrise-shared-line",
            "Content-Length: 0", "", ""])
        ev, box = threading.Event(), []
        self.waiting[(s.call_id, s.cseq)] = (ev, box)
        try:
            for _ in range(3):
                self._send(msg)
                if ev.wait(2):
                    break
        finally:
            self.waiting.pop((s.call_id, s.cseq), None)
        if not box:
            return "Zeitüberschreitung"
        resp = box[0]
        code = resp.split()[1]
        if code.startswith("2"):
            m = re.search(r";\s*tag=([^;>\s]+)", _header(resp, "To"))
            if m:
                s.to_tag = m.group(1)
            c = re.search(r"<([^>]+)>", _header(resp, "Contact"))
            if c:
                s.target = c.group(1)
            return ""
        return resp.splitlines()[0][8:]

    def start(self, s: Sub) -> None:
        err = self._subscribe(s, EXPIRES)
        if err and s.to_tag:
            # Dialog verloren (z. B. CME neu gestartet): neu beginnen
            s.call_id, s.tag, s.to_tag, s.target = _rnd(16), _rnd(9), "", ""
            err = self._subscribe(s, EXPIRES)
        s.error = err
        s.state = "aktiv" if not err else "Fehler"
        if not err and not s.since:
            s.since = time.time()
        s.next = time.time() + (EXPIRES * 0.8 if not err else 60)

    def stop(self, s: Sub) -> None:
        if s.to_tag:
            self._subscribe(s, 0)

    # ---------- presence (Gesprächszustand je DN) ----------

    def _presence_notify(self, msg: str) -> None:
        call_id = _header(msg, "Call-ID")
        body = msg.split("\r\n\r\n", 1)[1] if "\r\n\r\n" in msg else ""
        with self.plock:
            s = next((x for x in self.pres.values() if x.call_id == call_id), None)
            if s is None:
                return
            m = re.search(r";\s*tag=([^;>\s]+)", _header(msg, "From"))
            if m and s.to_tag and m.group(1) != s.to_tag:
                return                      # anderer Dialog
            nummer = s.number
            if re.match(r"\s*terminated", _header(msg, "Subscription-State"), re.I):
                # Abo von der CME beendet (z. B. Neustart): sofort beim nächsten check() neu abonnieren
                s.zustand, s.state, s.next = None, "beendet", 0.0
                s.call_id, s.tag, s.to_tag, s.target = _rnd(16), _rnd(9), "", ""
                z = "unbekannt"
            else:
                z = parse_presence(body)
                if z is None:
                    print(f"sharedline: presence-NOTIFY für {nummer} nicht lesbar oder Closed", flush=True)
                    z = "unbekannt"
                s.zustand = None if z == "unbekannt" else z
        if self.on_cme_gespraech:
            self.on_cme_gespraech(nummer, z)
        self._quelle_pruefen()

    def _quelle_pruefen(self) -> None:
        with self.plock:
            da = any(s.zustand is not None for s in self.pres.values())
        if da != self._cme_quelle:
            self._cme_quelle = da
            if self.on_cme_quelle:
                self.on_cme_quelle(da)

    def beobachten(self, nummern: set[str]) -> None:
        """Abonniert den Gesprächszustand (Event: presence) dieser DNs, beendet Abos übriger DNs und erneuert fällige."""
        now = time.time()
        with self.plock:
            weg = [n for n in self.pres if n not in nummern]
            alt = [self.pres.pop(n) for n in weg]
            neu = []
            for n in sorted(nummern):
                if n not in self.pres:
                    s = Sub(n, self.host, "presence")
                    neu.append(n)
                    # From und Contact wie in tools/cme_praesenz_probe.py (gegen die echte CME geprüft); der Contact
                    # darf nicht der eines Shared-Line-Teilnehmers (sip:<DN>@host:port) sein
                    s.von = f"sip:telrise@{self.host}"
                    s.contact = f"sip:telrise@{self.host}:{self.port}"
                    s.event, s.accept = "presence", "application/pidf+xml"
                    self.pres[n] = s
            faellig = [s for s in self.pres.values() if now >= s.next]
        for n in neu:                       # bis zur ersten NOTIFY nichts bekannt (nie frei)
            if self.on_cme_gespraech:
                self.on_cme_gespraech(n, "unbekannt")
        for s in alt:
            self.stop(s)
            if self.on_cme_gespraech:
                self.on_cme_gespraech(s.number, None)
        for s in faellig:
            self.start(s)
            if s.state != "aktiv":
                s.zustand = None
                if self.on_cme_gespraech:
                    self.on_cme_gespraech(s.number, "unbekannt")
        self._quelle_pruefen()

    def presence_status(self) -> list[dict]:
        with self.plock:
            return [{"number": s.number, "state": s.state, "error": s.error, "zustand": s.zustand}
                    for s in self.pres.values()]

    # ---------- Abgleich ----------

    def sync(self, want: list[dict], users: dict[str, set[str]]) -> None:
        now = time.time()
        want_keys = {}
        for w in want:
            k = (w["number"], w["ip"])
            ours = k in self.subs
            if not ours and w["ip"] in users.get(w["number"], set()):
                self.missing.pop(k, None)       # abonniert selbst
                continue
            if not ours:
                self.missing[k] = self.missing.get(k, 0) + 1
                if self.missing[k] < MISSING_ROUNDS:
                    continue
            want_keys[k] = w
        with self.lock:
            for k, s in list(self.subs.items()):
                if k not in want_keys:
                    self.stop(s)
                    del self.subs[k]
            for k, w in want_keys.items():
                s = self.subs.get(k)
                if s is None:
                    s = self.subs[k] = Sub(w["number"], w["ip"], w["pool"])
                if now >= s.next:
                    self.start(s)

    def status(self) -> list[dict]:
        with self.lock:
            return [{"number": s.number, "ip": s.ip, "pool": s.pool, "state": s.state, "error": s.error,
                     "since": int(s.since)} for s in self.subs.values()]

    def stop_all(self) -> None:
        with self.lock:
            for s in self.subs.values():
                self.stop(s)
            self.subs.clear()
        self.beobachten(set())
        with self.lock:
            for r in self.regs.values():
                self._register(r, 0)
            self.regs.clear()


def register(app, router, demo: bool, cfgdir: Path) -> None:
    from telrise import parse_pool_brief, parse_voice_register_config

    db = open_db(cfgdir)
    # Anmeldungen der Mobilgeräte: gelten bis zu 7 Tage, die App erneuert sie im Hintergrund nicht - nach einem
    # Neustart von telrise sonst bis zum nächsten Öffnen der App unbekannt (Dokument telrise-sharedline-apps)
    ohne_cme = app.config["ANLAGE"].name != "cme"          # dann nur die Anmeldungen der Apps (x-telrise-app)
    cme = "" if ohne_cme else os.environ.get("CME_HOST", "").strip()
    host = os.environ.get("SHARED_LINE_HOST", "").strip() or os.environ.get("VM_HOST_IP", "").strip()
    port = int(os.environ.get("SHARED_LINE_PORT", "5074") or 5074)
    # Ziel der Mobilgeraete-Pools (Contact beim REGISTER an CME): der B2BUA in Flexisip (B2BUA_PORT). CME ordnet
    # Anrufe ueber IP:Port im Contact dem Pool zu - der B2BUA fuehrt die Gespraeche der Apps mit genau dieser
    # Adresse. Ohne B2BUA_PORT (alter Aufbau): der Flexisip-Proxy (SIP_GW_PORT).
    mob_port = os.environ.get("B2BUA_PORT", "").strip() or os.environ.get("SIP_GW_PORT", "5062") or "5062"
    flexisip = f"{os.environ.get('VM_HOST_IP', '').strip()}:{mob_port}" if os.environ.get("VM_HOST_IP", "").strip() else ""
    realm = os.environ.get("SIP_DOMAIN", "").strip() or "telrise"
    info = {"agent": None, "error": "", "last": 0.0, "candidates": []}
    abos = blf = None
    if ohne_cme:
        app.config["SHAREDLINE_AGENT"] = lambda: info["agent"]   # cisco_web: Neustart der Tischtelefone
        # Leitungsanzeige der Cisco-Telefone: Abos hier, die Gespräche meldet anlage_asterisk (cisco_dialog.Quelle).
        # Die Abos gelten über einen Neustart von telrise hinaus (Datei im Konfigurationsordner, nicht in der Demo)
        abos = app.config["CISCO_DIALOG"] = cisco_dialog.Abos(
            lambda geraet: str((credentials(geraet) or {}).get("number", "")).strip(), host, port, realm,
            datei=None if demo else Path(cfgdir) / "cisco-dialog-abos.json")
        blf = cisco_blf.BlfAbos(abos.nummer_von, host, port, realm, datei=None if demo else Path(cfgdir) / "cisco-blf-abos.json")
        blf.lock = abos.lock        # eine Sperre für beide: der Versand (senden, _erst_senden) läuft unter ihr

        blf_timer = {"t": None}
        blf_tlock = threading.Lock()

        def blf_senden() -> None:
            with blf_tlock:
                blf_timer["t"] = None
            a = info["agent"]
            if a:
                with blf.lock:
                    a.senden(blf.geaendert())

        def blf_melden() -> None:
            """Beobachter der Besetztanzeige: geänderte Zustände an die BLF-Tasten. Gesammelt für BLF_SAMMELN s, dann
            nur der jetzige Stand: Zwei NOTIFYs direkt hintereinander verarbeiten verschiedene Kamailio-Prozesse,
            „klingelt“ konnte „frei“ überholen, die Taste blinkte danach weiter."""
            with blf_tlock:
                if blf_timer["t"] is not None:
                    return
                t = blf_timer["t"] = threading.Timer(BLF_SAMMELN, blf_senden)
                t.daemon = True
                t.start()

    def mobile_cfg() -> dict:
        return app.config.get("PHONEAPP_MOBILE") or {}

    def gespraech_melden(nummer: str, call_id: str, zustand) -> None:
        """Gespräch einer App an eine Adresse -> Besetztanzeige (Quelle kamailio, nur Ergänzung)."""
        pz = app.config.get("PRAESENZ")
        if pz:
            pz.gespraech("kamailio", nummer, call_id, zustand)

    def cme_gespraech(nummer: str, zustand) -> None:
        """Gesprächszustand einer DN von der CME (presence): spricht, unbekannt oder kein Kanal (= frei)."""
        pz = app.config.get("PRAESENZ")
        if pz:
            pz.gespraech("cme", nummer, nummer, zustand if zustand in ("spricht", "unbekannt") else None)

    def cme_quelle(da: bool) -> None:
        pz = app.config.get("PRAESENZ")
        if pz:
            pz.quelle_status("cme", da)

    def credentials(name: str) -> dict:
        """Mobilgerät (z.B. MOBIphone) -> {number, password}"""
        mc = mobile_cfg()
        if not mc or "account" not in mc:
            return {}
        return mc["account"](name) or next(           # weitere Leitung eines Cisco-Telefons
            ({"number": l["nummer"]} for _, l in zusatzleitungen(mc["mobiles"]()) if l["name"].lower() == name.lower()), {})

    def notify(kind: str, number: str, d: dict, holder: str) -> None:
        """Gehaltenes Gespräch an die Mobilgeräte dieser Nummer melden (phoneapp: Push über den Relay)."""
        fn = mobile_cfg().get("notify_held")
        if fn:
            threading.Thread(target=fn, args=(kind, number, d, holder), daemon=True).start()

    def mobile_pools(dns: dict, pools: dict) -> list[dict]:
        """Pools MOB<Nummer> mit Zugangsdaten -> an CME anzumelden"""
        mc = mobile_cfg()
        if not mc:
            return []
        known = mc["pools"]()
        out = []
        for p in pools.values():
            dev = p.get("device_id", "").upper()
            if not dev.startswith(mc["prefix"]) or not p.get("numbers"):
                continue
            dn = dns.get(p["numbers"][0]["dn"]) or {}
            c = mc["credentials"](dev, known)
            if dn.get("number") and c:
                out.append({"number": dn["number"], "device": dev, "username": c["username"], "password": c["password"]})
        return out

    def settings() -> dict:
        s = {"enabled": True}
        s.update(db.get("telrise-sharedline", {}))
        return s

    def check() -> None:
        if ohne_cme:
            return
        dns, pools = parse_voice_register_config(router.show("show running-config | section voice register"))
        brief = parse_pool_brief(router.show("show voice register pool all brief"))
        users = parse_shared_users(router.show("show shared-line details"))
        want = wanted(dns, pools, brief, users)
        info["candidates"] = want
        agent = info["agent"]
        if agent is None:
            return
        agent.sync_regs(mobile_pools(dns, pools))
        agent.sync(want if settings()["enabled"] else [], users)
        # Gesprächszustand je DN für die Besetztanzeige (Abos Event: presence, unabhängig von den dialog-Abos)
        # (Schalter PRAESENZ_CME; hängt wie die dialog-Abos am Schalter „enabled“ der Shared Line)
        if app.config.get("PRAESENZ") and settings()["enabled"]:
            agent.beobachten(presence_nummern(app.config["ANLAGE"], dns, praesenz_cme_aktiv()))
        else:
            agent.beobachten(set())

    def loop() -> None:
        while True:
            try:
                if info["agent"] is None and (cme or ohne_cme) and host:
                    a = Agent(cme, host, port, flexisip, credentials, realm)
                    a.app_devices = db.get("telrise-sharedline-apps", a.app_devices)
                    if not ohne_cme:
                        a.on_held = lambda number, d, holder: notify("held", number, d, holder)
                        a.on_held_end = lambda number, call_id: notify("held_end", number, {"call_id": call_id}, "")
                    a.on_app_reg = mobile_cfg().get("app_registered")
                    a.on_gespraech = gespraech_melden
                    a.on_cme_gespraech = cme_gespraech
                    a.on_cme_quelle = cme_quelle
                    a.cisco, a.blf = abos, blf
                    info["agent"] = a
                if blf and blf.praesenz is None and app.config.get("PRAESENZ"):
                    blf.praesenz = app.config["PRAESENZ"]
                    blf.praesenz.beobachter.append(blf_melden)
                check()
                a = info["agent"]
                if a:
                    a.gespraeche_abraeumen()
                if a and a.app_devices != info.get("apps_saved"):
                    info["apps_saved"] = json.loads(json.dumps(a.app_devices))
                    db.put("telrise-sharedline-apps", info["apps_saved"])
                info["error"] = ""
            except Exception as e:  # noqa: BLE001
                info["error"] = str(e)[:300]
            info["last"] = time.time()
            time.sleep(CHECK_EVERY)

    @app.get("/static/sharedline.js")
    def sharedline_js():
        return send_file(BASE / "static" / "sharedline.js", mimetype="text/javascript", max_age=0)

    @app.get("/api/sharedline")
    def sharedline_status():
        a = info["agent"]
        apps = a.app_status() if a else []
        red = app.config.get("REDUNDANZ")       # zweiter Server (nur ohne CME): Anmeldungen beider
        alle = red.apps_alle(apps) if red else None
        missing = "" if ((cme or ohne_cme) and host) else "CME_HOST und VM_HOST_IP (oder SHARED_LINE_HOST) müssen gesetzt sein."
        return jsonify(ok=True, enabled=settings()["enabled"], host=host, port=port, running=a is not None,
                       error=missing or info["error"], last=int(info["last"]),
                       subs=a.status() if a else [], candidates=info["candidates"],
                       mobile=a.reg_status() if a else [], apps=apps, gateway=flexisip,
                       **({"apps_alle": alle} if alle is not None else {}))

    @app.post("/api/sharedline")
    def sharedline_set():
        d = request.get_json(force=True) or {}
        s = settings()
        s["enabled"] = bool(d.get("enabled"))
        db.put("telrise-sharedline", s)
        if not s["enabled"] and info["agent"]:
            threading.Thread(target=info["agent"].stop_all, daemon=True).start()
        else:
            threading.Thread(target=check, daemon=True).start()
        return jsonify(ok=True)

    def abos_takt() -> None:
        """Abgelaufene dialog-Abos und Abos einer alten Nummer mit terminated beenden"""
        runde = 0
        while True:
            time.sleep(2)
            runde += 1
            try:
                a = info["agent"]
                if a:
                    with abos.lock:     # senden in der Reihenfolge von Version/CSeq
                        if blf.praesenz:
                            a.senden(blf.nachsenden())
                        if runde % 5:
                            continue
                        a.senden(abos.abgelaufen(time.time()))
                        if blf.praesenz:
                            a.senden(blf.abgelaufen(time.time()))
            except Exception as e:  # noqa: BLE001
                print(f"sharedline: dialog-Abos prüfen: {type(e).__name__}", flush=True)

    if not demo:
        threading.Thread(target=loop, daemon=True, name="sharedline").start()
        if abos is not None:
            threading.Thread(target=abos_takt, daemon=True, name="leitungsanzeige").start()
