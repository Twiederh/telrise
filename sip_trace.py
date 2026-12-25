"""SIP-Trace (Anlage ohne CME), Kern ohne Flask: HEPv3 lesen, Nachrichten einem Ziel (Gerät, Leitung) zuordnen,
speichern, Gespräche bilden, pcap erzeugen.

Kamailio spiegelt bei laufendem Trace jede gesendete und empfangene Nachricht per HEPv3 (Modul siptrace,
trace_mode 1) an telrise; sip_trace_web.py nimmt sie an und schaltet den Mitschnitt. Inhalte der Nachrichten
erscheinen nie im Protokoll. Entwurf: docs/superpowers/specs/2026-12-18-sip-trace-design.md
Start der Tests: tests/run.sh test_sip_trace
"""
import ipaddress
import json
import os
import re
import socket
import struct
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path


RPC_PORT = 5069                         # Kamailios JSON-RPC (HTTP): nie mitschneiden
TLS_PORT = 5061
KURZ = {"i": "call-id", "f": "from", "t": "to", "v": "via", "m": "contact", "l": "content-length",
        "k": "supported", "c": "content-type"}
RE_ANFRAGE = re.compile(r"^([A-Z]+) \S+ SIP/2\.0$")
RE_ANTWORT = re.compile(r"^SIP/2\.0 ([1-6][0-9]{2})(?: .*)?$")


@dataclass
class Nachricht:
    zeit: float                         # Epoch-Sekunden mit µs
    quelle: str                         # "ip:port"
    ziel: str
    transport: str                      # udp | tcp | tls
    text: str

    @property
    def erste_zeile(self) -> str:
        return self.text.split("\n", 1)[0].rstrip("\r")

    @property
    def status(self) -> int | None:
        m = RE_ANTWORT.match(self.erste_zeile)
        return int(m.group(1)) if m else None

    @property
    def methode(self) -> str:
        m = RE_ANFRAGE.match(self.erste_zeile)
        if m:
            return m.group(1)
        cseq = self.kopf("cseq")
        teile = cseq[0].split() if cseq else []
        return teile[1].upper() if len(teile) > 1 else ""

    @property
    def call_id(self) -> str:
        c = self.kopf("call-id")
        return c[0] if c else ""

    def koepfe(self) -> list[tuple[str, str]]:
        """Kopfzeilen bis zur ersten Leerzeile als (Name klein, ausgeschrieben; Wert), Fortsetzungen angehängt"""
        out: list[tuple[str, str]] = []
        for z in self.text.replace("\r\n", "\n").split("\n")[1:]:
            if not z.strip():
                break
            if z[:1] in (" ", "\t") and out:
                out[-1] = (out[-1][0], out[-1][1] + " " + z.strip())
                continue
            name, _, wert = z.partition(":")
            name = name.strip().lower()
            out.append((KURZ.get(name, name), wert.strip()))
        return out

    def kopf(self, name: str) -> list[str]:
        name = name.lower()
        name = KURZ.get(name, name)
        return [w for n, w in self.koepfe() if n == name]


def als_dict(n: Nachricht) -> dict:
    return {"z": n.zeit, "q": n.quelle, "d": n.ziel, "t": n.transport, "x": n.text}


def aus_dict(d: dict) -> Nachricht:
    return Nachricht(float(d["z"]), str(d["q"]), str(d["d"]), str(d["t"]), str(d["x"]))


def _adresse(ip: str, port: int) -> str:
    return f"[{ip}]:{port}" if ":" in ip else f"{ip}:{port}"


def hep_lesen(daten: bytes) -> Nachricht | None:
    """Ein HEPv3-Paket -> Nachricht; alles, was kein vollständiges SIP-Paket ist, ergibt None (nie eine Ausnahme)"""
    try:
        return _hep(daten)
    except (struct.error, ValueError, UnicodeDecodeError, OSError, IndexError):
        return None


_TOKEN = re.compile(r"(?im)^((?:Proxy-)?Authorization[ \t]*:[ \t]*Bearer\b[ \t]*)[^\r\n]*")


def _hep(daten: bytes) -> Nachricht | None:
    if len(daten) < 6 or daten[:4] != b"HEP3":
        return None
    laenge = struct.unpack("!H", daten[4:6])[0]
    if laenge > len(daten) or laenge < 6:
        return None
    felder: dict[int, bytes] = {}
    i = 6
    while i + 6 <= laenge:
        vendor, typ, clen = struct.unpack("!HHH", daten[i:i + 6])
        if clen < 6 or i + clen > laenge:
            return None
        if vendor == 0:
            felder[typ] = daten[i + 6:i + clen]
        i += clen
    if felder.get(11, b"\x01") != b"\x01":
        return None
    try:
        if 3 in felder and 4 in felder:
            src, dst = (socket.inet_ntop(socket.AF_INET, felder[k]) for k in (3, 4))
        else:
            src, dst = (socket.inet_ntop(socket.AF_INET6, felder[k]) for k in (5, 6))
        sport, dport = (struct.unpack("!H", felder[k])[0] for k in (7, 8))
        sek = struct.unpack("!I", felder[9])[0]
        usek = struct.unpack("!I", felder[10])[0] if 10 in felder else 0
        proto = felder[2][0]
        text = felder[15].decode("utf-8", errors="replace")
    except KeyError:
        return None
    ipaddress.ip_address(src), ipaddress.ip_address(dst)
    if RPC_PORT in (sport, dport):
        return None
    erste = text.split("\n", 1)[0].rstrip("\r")
    if not (RE_ANFRAGE.match(erste) or RE_ANTWORT.match(erste)):
        return None
    if proto == 17:
        transport = "udp"
    elif TLS_PORT in (sport, dport):
        transport = "tls"           # Kamailio meldet TLS als TCP
    else:
        transport = "tcp"
    # Jabber meldet sich mit einem Token an, das gilt wie ein Kennwort
    text = _TOKEN.sub(r"\1***", text)
    return Nachricht(sek + usek / 1e6, _adresse(src, sport), _adresse(dst, dport), transport, text)


# ---------------- Zuordnung zum Ziel ----------------

PUFFER_S = 10.0         # so lange hält telrise alle gespiegelten Nachrichten für verbundene Abschnitte im Speicher
VERBUND_S = 5.0         # Abstand der INVITEs zweier Abschnitte desselben Anrufs (Asterisk ist B2BUA)
RE_USERNAME = re.compile(r'\busername\s*=\s*"([^"]*)"', re.I)
RE_BENUTZER = re.compile(r"sips?:([^@;>\s]+)@", re.I)


@dataclass
class Ziel:
    art: str                                            # geraet | leitung
    id: str
    name: str
    geraet: str = ""                                    # Anmeldename klein
    adressen: set[str] = field(default_factory=set)     # IP:Port des Geräts
    quellen: set[str] = field(default_factory=set)      # X-Telrise-Quelle des Standort-Proxys: st<id>/ip:port
    leitung: str = ""
    anbieter: set[str] = field(default_factory=set)     # IPs des Anbieters
    kuerzel: set[str] = field(default_factory=set)      # line-Kürzel der Leitung
    proxys: dict[str, str] = field(default_factory=dict)    # Tunneladresse des Standort-Proxys -> Standort-ID: nie
                                                            # Treffer über diese Adresse, sie trägt alle Geräte dort


def _ip(adresse: str) -> str:
    ip = adresse.rsplit(":", 1)[0]
    return ip[1:-1] if ip.startswith("[") else ip


def _nummern(n: Nachricht) -> set[str]:
    out = set()
    for wert in [n.erste_zeile] + n.kopf("from") + n.kopf("to"):
        m = RE_BENUTZER.search(wert)
        if m and re.fullmatch(r"\+?[0-9]{2,}", m.group(1)):
            out.add(m.group(1).lstrip("+0") or "0")
    return out


def _gleiche_nummer(a: set[str], b: set[str]) -> bool:
    """Gleich ohne führende Nullen und +, oder (ab 6 Ziffern) die kürzere ist das Ende der längeren:
    03027999 und +493027999, 030274191283 und +4930274191283; 22 und +493027122 nicht"""
    for x in a:
        for y in b:
            k, l = sorted((x, y), key=len)
            if k == l or (len(k) >= 6 and l.endswith(k)):
                return True
    return False


def _cseq(n: Nachricht) -> tuple[int, str]:
    m = re.match(r"\s*([0-9]+)\s+(\S+)", (n.kopf("cseq") or [""])[0])
    return (int(m.group(1)), m.group(2).upper()) if m else (-1, "")


def _erstes_invite(n: Nachricht) -> bool:
    """INVITE, das einen Dialog beginnt (To ohne Tag)"""
    to = n.kopf("to")
    return n.status is None and n.methode == "INVITE" and not (to and re.search(r";\s*tag=", to[0], re.I))


class Zuordnung:
    """Entscheidet je gespiegelter Nachricht, ob sie zum Trace gehört. Ein Treffer nimmt die ganze Call-ID auf;
    verbundene Abschnitte desselben Anrufs bei Asterisk kommen über Zeit und gemeinsame Nummer dazu."""

    def __init__(self, ziel: Ziel, eigene: set[str]):
        self.ziel = ziel
        self.eigene = set(eigene)
        self.call_ids: dict[str, str | None] = {}           # Call-ID -> Bezug (Ausgangsgespräch) oder None
        self.anfaenge: dict[str, tuple[float, set[str]]] = {}   # Ausgangsgespräche: Zeit des INVITE, Nummern
        self.puffer: deque[Nachricht] = deque()
        self.gelernt: set[str] = set()

    def ziel_setzen(self, ziel: Ziel) -> None:
        self.ziel = ziel

    # --- Treffer ---
    def _adresse_trifft(self, adresse: str) -> bool:
        ip = _ip(adresse)
        if ip in self.ziel.proxys:
            return False
        if self.ziel.art == "geraet":
            return adresse in self.ziel.adressen or adresse in self.gelernt
        return ip in self.ziel.anbieter

    def trifft(self, n: Nachricht) -> bool:
        z = self.ziel
        if self._adresse_trifft(n.quelle) or self._adresse_trifft(n.ziel):
            return True
        if z.art == "geraet":
            if any(w.strip().lower() == z.geraet for w in n.kopf("x-telrise-geraet")):
                return True
            sid = z.proxys.get(_ip(n.quelle))
            if sid and any(f"st{sid}/{w.strip()}" in z.quellen for w in n.kopf("x-telrise-quelle")):
                return True
            for w in n.kopf("authorization") + n.kopf("proxy-authorization"):
                m = RE_USERNAME.search(w)
                if m and m.group(1).lower() == z.geraet and z.geraet:
                    if _ip(n.quelle) not in z.proxys:
                        self.gelernt.add(n.quelle)
                    return True
            return False
        ln = re.escape(z.leitung)
        if any(w.strip() == z.leitung for w in n.kopf("x-telrise-amt-leitung") + n.kopf("x-telrise-leitung")):
            return True
        for w in [n.erste_zeile] + n.kopf("route"):
            if re.search(rf";telrise-ln={ln}(?![0-9A-Za-z])", w):
                return True
        for w in [n.erste_zeile] + n.kopf("to"):
            m = re.search(r";line=([^;>\s]+)", w)
            if m and m.group(1) in z.kuerzel:
                return True
        return False

    # --- Ablauf ---
    def _intern(self, n: Nachricht) -> bool:
        return _ip(n.quelle) in self.eigene and _ip(n.ziel) in self.eigene

    def _verbunden(self, zeit: float, nummern: set[str], ausser: str) -> str | None:
        for ci, (t, nr) in self.anfaenge.items():
            if ci != ausser and abs(t - zeit) <= VERBUND_S and _gleiche_nummer(nr, nummern):
                return ci
        return None

    def _aufnehmen(self, call_id: str, bezug: str | None) -> list[tuple[Nachricht, str | None]]:
        self.call_ids[call_id] = bezug
        return [(x, bezug) for x in self.puffer if x.call_id == call_id]

    def pruefen(self, n: Nachricht) -> list[tuple[Nachricht, str | None]]:
        self.puffer.append(n)
        while self.puffer and self.puffer[0].zeit < n.zeit - PUFFER_S:
            self.puffer.popleft()
        for ci in [ci for ci, (t, _) in self.anfaenge.items() if t < n.zeit - PUFFER_S - VERBUND_S]:
            del self.anfaenge[ci]
        ci = n.call_id
        if not ci:
            return []
        if ci in self.call_ids:
            bezug = self.call_ids[ci]
            if bezug is None and _erstes_invite(n) and ci not in self.anfaenge:
                self.anfaenge[ci] = (n.zeit, _nummern(n))
            return [(n, bezug)]
        if self.trifft(n):
            out = self._aufnehmen(ci, None)
            invites = [x for x, _ in out if _erstes_invite(x)]
            if invites:
                self.anfaenge[ci] = (invites[0].zeit, set().union(*(_nummern(x) for x in invites)))
                out += self._nachtragen(ci)
            return sorted(out, key=lambda e: e[0].zeit)
        if _erstes_invite(n) and self._intern(n):
            bezug = self._verbunden(n.zeit, _nummern(n), ci)
            if bezug:
                return self._aufnehmen(ci, bezug)
        return []

    def _nachtragen(self, ursprung: str) -> list[tuple[Nachricht, str | None]]:
        """Abschnitte bei Asterisk, die vor dem Treffer begannen"""
        t, nummern = self.anfaenge[ursprung]
        out = []
        kandidaten = {}
        for x in self.puffer:
            if x.call_id not in self.call_ids and x.call_id not in kandidaten and _erstes_invite(x) and self._intern(x):
                kandidaten[x.call_id] = x
        for ci, x in kandidaten.items():
            if abs(x.zeit - t) <= VERBUND_S and _gleiche_nummer(_nummern(x), nummern):
                out += self._aufnehmen(ci, ursprung)
        return out


# ---------------- Speicher ----------------

MAX_TRACES = 10
MAX_BYTES = 20 * 1024 * 1024
MAX_MINUTEN = 60
RE_ID = re.compile(r"^[0-9]{8}-[0-9]{6}(-[0-9]+)?$")


class Belegt(Exception):
    """Es läuft schon ein Trace"""


def _schreiben(pfad: Path, inhalt: str) -> None:
    tmp = pfad.with_name(pfad.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(inhalt)
    os.chmod(tmp, 0o600)
    os.replace(tmp, pfad)


class Speicher:
    """Traces in <ordner>/<id>.json (Meta) und <id>.jsonl (Nachrichten), Ordner 0700, Dateien 0600"""

    def __init__(self, ordner: Path):
        self.ordner = Path(ordner)
        self.lock = threading.RLock()
        self._aktiv: dict | None = None

    def _ordner(self) -> None:
        self.ordner.mkdir(parents=True, exist_ok=True)
        os.chmod(self.ordner, 0o700)

    def _pfad(self, id: str, endung: str) -> Path:
        if not isinstance(id, str) or not RE_ID.match(id):
            raise KeyError(id)
        return self.ordner / f"{id}{endung}"

    def _meta_schreiben(self, m: dict) -> None:
        _schreiben(self._pfad(m["id"], ".json"), json.dumps(m, ensure_ascii=False))

    def starten(self, ziel: dict, minuten: int, jetzt: float) -> dict:
        with self.lock:
            if self.aktiv():
                raise Belegt()
            self._ordner()
            basis = time.strftime("%Y%m%d-%H%M%S", time.localtime(jetzt))
            id, i = basis, 1
            while self._pfad(id, ".json").exists():
                i += 1
                id = f"{basis}-{i}"
            m = {"id": id, "ziel": {k: ziel.get(k, "") for k in ("art", "id", "name")}, "start": jetzt,
                 "bis": jetzt + minuten * 60, "zustand": "laeuft", "grund": "", "anzahl": 0, "bytes": 0, "luecken": []}
            fd = os.open(self._pfad(id, ".jsonl"), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            os.close(fd)
            self._meta_schreiben(m)
            self._aktiv = m
            alle = self.liste()
            for alt in alle[MAX_TRACES:]:
                self.loeschen(alt["id"])
            return dict(m)

    def aktiv(self) -> dict | None:
        with self.lock:
            return dict(self._aktiv) if self._aktiv else None

    def anhaengen(self, eintraege: list) -> bool:
        with self.lock:
            m = self._aktiv
            if not m:
                return False
            zeilen = "".join(json.dumps(dict(als_dict(n), b=b), ensure_ascii=False) + "\n" for n, b in eintraege)
            daten = zeilen.encode("utf-8")
            if m["bytes"] + len(daten) > MAX_BYTES:
                self.beenden("groesse", time.time())
                return False
            if daten:
                with open(self._pfad(m["id"], ".jsonl"), "ab") as f:
                    f.write(daten)
                m["bytes"] += len(daten)
                m["anzahl"] += len(eintraege)
                self._meta_schreiben(m)
            return True

    def luecke(self, von: float | None, bis: float | None) -> None:
        with self.lock:
            m = self._aktiv
            if not m:
                return
            offen = m["luecken"] and m["luecken"][-1][1] is None
            if von is not None and not offen:
                m["luecken"].append([von, bis])
            elif offen and bis is not None:
                m["luecken"][-1][1] = bis
            self._meta_schreiben(m)

    def beenden(self, grund: str, jetzt: float) -> None:
        with self.lock:
            m = self._aktiv
            if not m:
                return
            if m["luecken"] and m["luecken"][-1][1] is None:
                m["luecken"][-1][1] = jetzt
            m.update(zustand="beendet", grund=grund, ende=jetzt)
            self._meta_schreiben(m)
            self._aktiv = None

    def beim_start(self, jetzt: float) -> None:
        with self.lock:
            for m in self.liste():
                if m.get("zustand") == "laeuft":
                    m.update(zustand="beendet", grund="unterbrochen", ende=jetzt)
                    if m["luecken"] and m["luecken"][-1][1] is None:
                        m["luecken"][-1][1] = jetzt
                    self._meta_schreiben(m)

    def liste(self) -> list[dict]:
        with self.lock:
            if not self.ordner.is_dir():
                return []
            out = []
            for p in self.ordner.glob("*.json"):
                if not RE_ID.match(p.stem):
                    continue
                try:
                    out.append(json.loads(p.read_text(encoding="utf-8")))
                except (OSError, ValueError):
                    continue
            if self._aktiv:
                out = [self._aktiv if m["id"] == self._aktiv["id"] else m for m in out]
            return sorted((dict(m) for m in out), key=lambda m: (m["start"], m["id"]), reverse=True)

    def meta(self, id: str) -> dict:
        with self.lock:
            p = self._pfad(id, ".json")
            if self._aktiv and self._aktiv["id"] == id:
                return dict(self._aktiv)
            try:
                return json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                raise KeyError(id) from None

    def lesen(self, id: str) -> list[dict]:
        with self.lock:                 # nur lesen unter der Sperre, auswerten danach (anhaengen wartet sonst)
            p = self._pfad(id, ".jsonl")
            if not p.exists():
                raise KeyError(id)
            zeilen = p.read_text(encoding="utf-8", errors="replace").splitlines()
        out = []
        for z in zeilen:
            try:
                out.append(json.loads(z))
            except ValueError:
                continue
        return out

    def loeschen(self, id: str) -> None:
        with self.lock:
            p, q = self._pfad(id, ".json"), self._pfad(id, ".jsonl")
            if not p.exists() and not q.exists():
                raise KeyError(id)
            if self._aktiv and self._aktiv["id"] == id:
                self.beenden("knopf", time.time())
            for x in (p, q):
                x.unlink(missing_ok=True)


# ---------------- Gespräche ----------------

def _benutzer(wert: str) -> str:
    m = RE_BENUTZER.search(wert or "")
    return m.group(1) if m else ""


def gespraeche(eintraege: list[dict], options: bool) -> list[dict]:
    gruppen: dict[str, list[tuple[Nachricht, str | None]]] = {}
    for e in eintraege:
        n = aus_dict(e)
        gruppen.setdefault(n.call_id, []).append((n, e.get("b")))
    out = []
    for ci, liste in gruppen.items():
        liste.sort(key=lambda x: x[0].zeit)
        anfragen = [n for n, _ in liste if n.status is None]
        erste = anfragen[0] if anfragen else liste[0][0]
        methode = erste.methode
        if methode == "OPTIONS" and not options:
            continue
        # Antworten auf die Anfragen, die das Gespräch beginnen (auch die Wiederholung nach 401/407): die mit der
        # höchsten CSeq zählt, darin die letzte endgültige
        anfaenge = {_cseq(n)[0] for n in anfragen if n.methode == methode
                    and not (methode == "INVITE" and not _erstes_invite(n))}
        bester, status, endstatus = -1, None, None
        for n, _ in liste:
            nr, m = _cseq(n)
            if n.status is None or m != methode or nr not in anfaenge or nr < bester:
                continue
            if nr > bester:
                bester, status, endstatus = nr, None, None
            if n.status >= 200:
                endstatus = n.status
            status = n.status
        out.append({"call_id": ci, "beginn": liste[0][0].zeit, "methode": methode,
                    "von": _benutzer((erste.kopf("from") or [""])[0]), "an": _benutzer((erste.kopf("to") or [""])[0]),
                    "status": endstatus if endstatus is not None else status, "anzahl": len(liste),
                    "bezug": next((b for _, b in liste if b), None)})
    haupt = sorted((g for g in out if not g["bezug"] or g["bezug"] not in gruppen), key=lambda g: g["beginn"])
    kinder: dict[str, list[dict]] = {}
    for g in out:
        if g["bezug"] and g["bezug"] in gruppen:
            kinder.setdefault(g["bezug"], []).append(g)
    sortiert = []
    for g in haupt:
        sortiert.append(g)
        sortiert += sorted(kinder.get(g["call_id"], []), key=lambda k: k["beginn"])
    return sortiert


def gespraech(eintraege: list[dict], call_id: str) -> list[dict]:
    treffer = [e for e in eintraege if aus_dict(e).call_id == call_id or e.get("b") == call_id]
    return sorted(treffer, key=lambda e: e["z"])


# ---------------- pcap ----------------

def _ip_port(adresse: str) -> tuple[bytes, int]:
    ip, _, port = adresse.rpartition(":")
    ip = ip.strip("[]")
    try:
        roh = socket.inet_aton(ip)
    except OSError:
        roh = b"\0\0\0\0"           # IPv6: pcap nur RAW IPv4
    return roh, int(port or 0)


def _pruefsumme(daten: bytes) -> int:
    if len(daten) % 2:
        daten += b"\0"
    s = sum(struct.unpack(f"!{len(daten) // 2}H", daten))
    while s >> 16:
        s = (s & 0xFFFF) + (s >> 16)
    return ~s & 0xFFFF


def pcap(eintraege: list[dict]) -> bytes:
    out = [struct.pack("<IHHiIII", 0xa1b2c3d4, 2, 4, 0, 0, 65535, 101)]
    folgen: dict[tuple, int] = {}
    for i, e in enumerate(sorted(eintraege, key=lambda e: e["z"])):
        n = aus_dict(e)
        nutz = n.text.encode("utf-8")
        sip_, sport = _ip_port(n.quelle)
        dip, dport = _ip_port(n.ziel)
        if n.transport == "tls":
            sport = 5060 if sport == TLS_PORT else sport
            dport = 5060 if dport == TLS_PORT else dport
        if n.transport == "udp":
            proto = 17
            l4 = struct.pack("!HHHH", sport, dport, 8 + len(nutz), 0) + nutz
        else:
            proto = 6
            strom = (sip_, sport, dip, dport)
            seq = folgen.get(strom, 1)
            folgen[strom] = (seq + len(nutz)) & 0xFFFFFFFF
            ack = folgen.get((dip, dport, sip_, sport), 1)
            l4 = struct.pack("!HHIIBBHHH", sport, dport, seq, ack, 5 << 4, 0x18, 65535, 0, 0) + nutz
        laenge = 20 + len(l4)
        if laenge > 65535:
            l4 = l4[:65535 - 20]
            laenge = 65535
        kopf = struct.pack("!BBHHHBBH4s4s", 0x45, 0, laenge, i & 0xFFFF, 0x4000, 64, proto, 0, sip_, dip)
        kopf = kopf[:10] + struct.pack("!H", _pruefsumme(kopf)) + kopf[12:]
        paket = kopf + l4
        sek = int(n.zeit)
        out.append(struct.pack("<IIII", sek, int(round((n.zeit - sek) * 1e6)) % 1000000, len(paket), len(paket)))
        out.append(paket)
    return b"".join(out)
