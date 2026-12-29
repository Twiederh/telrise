"""SIP-Agent von telrise (UDP SHARED_LINE_PORT, Standard 5074), Gegenstelle ist nur Kamailio.

  - Anmeldungen der Apps: Kamailio meldet sie per NOTIFY (Event x-telrise-app), telrise merkt sich Gerät, Zeit, Adresse
  - Leitungsanzeige und BLF der Cisco-Telefone: SUBSCRIBE Event dialog bzw. presence (cisco_dialog.py, cisco_blf.py)
  - Gespräche der Apps an Adressen für die Besetztanzeige (Event x-telrise-gespraech), angenommene Gespräche
  - NOTIFY an Tischtelefone (Neustart, Anzeige der Umleitung)

Der Name stammt von der Shared Line der früheren CME; Abos dorthin gibt es nicht mehr.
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
from pathlib import Path

from flask import jsonify, request

import cisco_blf
import cisco_dialog
from cisco_geraete import zusatzleitungen
from db import open_db

BASE = Path(__file__).resolve().parent

BLF_SAMMELN = 0.3               # Sekunden: Änderungen der Besetztanzeige sammeln, dann ein NOTIFY je BLF-Taste
DIALOG_NOTIFY_PAUSE = 0.2       # Sekunden zwischen 200 auf ein dialog-SUBSCRIBE und dem ersten NOTIFY (topos)
KAMAILIO_NETZ = ipaddress.ip_network("172.16.0.0/12")    # Docker-Netze (Kamailio, Testanlage); nicht 172.104/14 o. ä.
# Anmeldungen der Apps (iPhone/iPad) bei Flexisip: im Hintergrund erneuert iOS sie nicht – sie müssen bis zum
# nächsten Öffnen der App gelten, sonst antwortet Flexisip auf Anrufe mit 404 und es gibt keinen Push.
APP_MAX_EXPIRES = 7 * 24 * 3600
GESPRAECH_MAX = 8 * 3600     # Gespräche an Adressen ohne gemeldetes Ende werden danach vergessen
CHECK_EVERY = 60          # so oft wird die Router-Konfiguration verglichen


def _rnd(n: int = 10) -> str:
    return "".join(random.choice(string.ascii_letters + string.digits) for _ in range(n))


def _header(msg: str, name: str) -> str:
    m = re.search(rf"^{name}\s*:\s*(.*)$", msg, re.I | re.M)
    return m.group(1).strip() if m else ""


def _headers(msg: str, name: str) -> list[str]:
    return [v.strip() for v in re.findall(rf"^{name}\s*:\s*(.*)$", msg, re.I | re.M)]


def _md5(text: str) -> str:
    return hashlib.md5(text.encode()).hexdigest()


class Agent:
    def __init__(self, cme: str, host: str, port: int, flexisip: str = "", credentials=None, realm: str = "telrise"):
        self.cme, self.host, self.port = cme, host, port
        self.flexisip = flexisip                      # "IP:Port" von Flexisip (Contact der Mobilgeräte-Pools)
        self.credentials = credentials or (lambda name: {})   # Mobilgerät: Name -> {number, password}
        self.realm = realm
        self.app_regs: dict[str, float] = {}          # Nummer -> letzte erfolgreiche App-Anmeldung
        # Mobilgerät (Anmeldename, klein) -> {name, number, time, expires, ip, ua}; für die Anzeige in telrise
        self.app_devices: dict[str, dict] = {}
        self.lock = threading.Lock()
        self.waiting: dict[tuple[str, int], tuple[threading.Event, list]] = {}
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
        elif msg.strip():
            self._reply_ok(msg, addr)       # OPTIONS u. a. bestätigen


    def _reply(self, req: str, addr, status: str, extra: list[str] | None = None) -> None:
        keep = [l for l in req.split("\r\n") if re.match(r"(Via|From|Call-ID|CSeq)\s*:", l, re.I)]
        to = _header(req, "To")
        if ";tag=" not in to:
            to += f";tag={_rnd(8)}"
        lines = [f"SIP/2.0 {status}"] + keep + [f"To: {to}"] + (extra or []) + ["Content-Length: 0", "", ""]
        self.sock.sendto("\r\n".join(lines).encode(), addr)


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


    # ---------- presence (Gesprächszustand je DN) ----------


    # ---------- Abgleich ----------


def register(app, router, demo: bool, cfgdir: Path) -> None:
    db = open_db(cfgdir)
    # Anmeldungen der Mobilgeräte: gelten bis zu 7 Tage, die App erneuert sie im Hintergrund nicht - nach einem
    # Neustart von telrise sonst bis zum nächsten Öffnen der App unbekannt (Dokument telrise-sharedline-apps)
    cme = ""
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

    def credentials(name: str) -> dict:
        """Mobilgerät (z.B. MOBIphone) -> {number, password}"""
        mc = mobile_cfg()
        if not mc or "account" not in mc:
            return {}
        return mc["account"](name) or next(           # weitere Leitung eines Cisco-Telefons
            ({"number": l["nummer"]} for _, l in zusatzleitungen(mc["mobiles"]()) if l["name"].lower() == name.lower()), {})

    def settings() -> dict:
        s = {"enabled": True}
        s.update(db.get("telrise-sharedline", {}))
        return s

    def loop() -> None:
        while True:
            try:
                if info["agent"] is None and host:
                    a = Agent(cme, host, port, flexisip, credentials, realm)
                    a.app_devices = db.get("telrise-sharedline-apps", a.app_devices)
                    weiter = mobile_cfg().get("app_registered")

                    def app_reg(name: str, an: bool, weiter=weiter) -> None:
                        if weiter:
                            weiter(name, an)
                        if app.config.get("PRAESENZ"):     # Besetztanzeige: ohne Gerät grau statt frei
                            app.config["PRAESENZ"].geraete_geaendert()
                    a.on_app_reg = app_reg
                    a.on_gespraech = gespraech_melden
                    a.cisco, a.blf = abos, blf
                    info["agent"] = a
                if blf and blf.praesenz is None and app.config.get("PRAESENZ"):
                    blf.praesenz = app.config["PRAESENZ"]
                    blf.praesenz.beobachter.append(blf_melden)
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

    @app.get("/api/sharedline")
    def sharedline_status():
        a = info["agent"]
        apps = a.app_status() if a else []
        red = app.config.get("REDUNDANZ")       # zweiter Server (nur ohne CME): Anmeldungen beider
        alle = red.apps_alle(apps) if red else None
        missing = "" if host else "VM_HOST_IP (oder SHARED_LINE_HOST) muss gesetzt sein."
        return jsonify(ok=True, enabled=settings()["enabled"], host=host, port=port, running=a is not None,
                       error=missing or info["error"], last=int(info["last"]),
                       subs=[], candidates=[],
                       mobile=[], apps=apps, gateway=flexisip,
                       **({"apps_alle": alle} if alle is not None else {}))

    @app.post("/api/sharedline")
    def sharedline_set():
        d = request.get_json(force=True) or {}
        s = settings()
        s["enabled"] = bool(d.get("enabled"))
        db.put("telrise-sharedline", s)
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
