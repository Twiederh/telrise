"""Zustand je Standort-Proxy (T2): Tunnel (wg/status.json), Abruf, angemeldete Geräte, Notrufweg.
Für Statusseite, Karte „Standorte“ und die Mail bei Tunnelausfall. Reine Funktionen plus eine Wache."""
import json
import logging
import os
import re
import threading
import time
import urllib.request
from pathlib import Path

import push_zentrale
import rand_paar
from jitsi import send_mail

log = logging.getLogger("standort_status")

TUNNEL_GESUND = 180      # s seit dem letzten Handshake
ABRUF_GESUND = 180       # s seit dem letzten Abruf des Proxys
STATUS_ALT = 60          # s, danach gilt wg/status.json als veraltet (wg schreibt in jedem Takt)
AUSFALL_MELDEN = 600     # s Tunnelausfall bis zur Mail
TAKT = 60
RE_PFAD_HOST = re.compile(r"sip:(?:[^@>;,\s]*@)?([^:;>,\s]+)")


def wg_status(datadir: Path, jetzt: float) -> dict | None:
    """Inhalt von wg/status.json; None, wenn die Datei fehlt, kaputt oder veraltet ist (Dienst wg läuft nicht)"""
    try:
        j = json.loads((Path(datadir) / "wg" / "status.json").read_text())
        zeit = float(j["zeit"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not isinstance(j.get("peers"), dict) or jetzt - zeit > STATUS_ALT:
        return None
    return j


def _kontakte(x):
    """Alle Einträge mit einem Path im ul.dump, gleich wie tief sie stehen"""
    if isinstance(x, dict):
        if isinstance(x.get("Path"), str):
            yield x
        for v in x.values():
            yield from _kontakte(v)
    elif isinstance(x, list):
        for v in x:
            yield from _kontakte(v)


def geraete_je_proxy(ul_dump: object, wg_ips: dict[str, int]) -> dict[int, int]:
    """Anmeldungen je Standort: Kontakte, deren erster Path-Eintrag über die Tunneladresse des Proxys läuft.
    wg_ips: Tunneladresse -> Standort-ID."""
    zaehler: dict[int, int] = {}
    try:
        for k in _kontakte(ul_dump):
            m = RE_PFAD_HOST.search(k["Path"].split(",")[0])
            if m and m.group(1) in wg_ips:
                sid = wg_ips[m.group(1)]
                zaehler[sid] = zaehler.get(sid, 0) + 1
    except (TypeError, AttributeError, RecursionError):
        return {}
    return zaehler


def kamailio_ul_dump(url: str) -> object | None:
    """JSON-RPC ul.dump an Kamailio; jeder Fehler ergibt None (Geräte dann unbekannt)"""
    body = json.dumps({"jsonrpc": "2.0", "method": "ul.dump", "id": 1}).encode()
    try:
        req = urllib.request.Request(url, body, {"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=3) as r:     # nur das Docker-Netz, keine Umleitung nötig
            j = json.loads(r.read(20_000_000))
    except (OSError, ValueError):
        return None
    return j.get("result") if isinstance(j, dict) and "error" not in j else None


def rpc_url() -> str:
    return os.environ.get("KAMAILIO_RPC_URL", "").strip() or f"http://{os.environ.get('HOST_IP', '') or os.environ.get('VM_HOST_IP', '127.0.0.1')}:5069/RPC"


def alter(zuletzt: str | None, jetzt: float) -> float | None:
    """Sekunden seit dem Zeitstempel „JJJJ-MM-TT HH:MM:SS“ (Ortszeit, wie standort_proxy._jetzt)"""
    if not zuletzt:
        return None
    try:
        return jetzt - time.mktime(time.strptime(zuletzt, "%Y-%m-%d %H:%M:%S"))
    except (ValueError, OverflowError):
        return None


def handshake(ort: dict, wg: dict | None, jetzt: float) -> float | None:
    """Sekunden seit dem letzten Handshake des Proxys oder None (nie, unbekannt)"""
    if wg is None:
        return None
    roh = wg["peers"].get(ort.get("wg_pub") or "")
    return jetzt - roh if isinstance(roh, (int, float)) and not isinstance(roh, bool) and roh > 0 else None


def tunnel(ort: dict, wg: dict | None, jetzt: float) -> str:
    """ok, weg oder unbekannt (wg/status.json fehlt oder ist alt: dann nie „steht“ und nie „weg“)"""
    if wg is None:
        return "unbekannt"
    hs = handshake(ort, wg, jetzt)
    return "ok" if hs is not None and hs < TUNNEL_GESUND else "weg"


def rand_zustand(ort: dict, leitungen: list[dict], meldung: dict | None, ersatz: set, jetzt: float,
                 primaer: int | None = None) -> dict:
    """Zusatz für den Rand-Proxy (primaer: an ihm hängen die Leitungen, Standard: dieser): je Leitung am Rand, ob sie laut Rand beim Anbieter angemeldet ist (None = unbekannt:
    keine oder alte Meldung, ältere Fassung des Rands), ob die Zentrale sie gerade selbst hält (Ersatz), und ob der Rand
    im Notbetrieb ist. Die Meldung gilt ABRUF_GESUND Sekunden."""
    frisch = meldung if meldung and jetzt - meldung.get("zeit", 0) < ABRUF_GESUND else None
    gemeldet = (frisch or {}).get("leitungen") or {}
    return {"notbetrieb": (frisch or {}).get("notbetrieb"),
            "meldung": (frisch or meldung or {}).get("zeit"),
            "leitungen": [{"id": l["id"], "name": l.get("name", ""), "mehrfach": bool(l.get("mehrfach")),
                           "ersatz": bool(l.get("ersatz")), "reserve": bool(l.get("reserve")),
                           "anbieter": gemeldet.get(l["id"]) if frisch else None,
                           "ersatz_aktiv": l["id"] in ersatz}
                          for l in leitungen if l.get("standort") == (ort["id"] if primaer is None else primaer)]}


def bewerten(standorte: list[dict], wg: dict | None, geraete: dict[int, int] | None, notruf: dict[int, bool],
             jetzt: float, rand: dict | None = None) -> list[dict]:
    """Eine Zeile je Standort mit Proxy. geraete None = Kamailio nicht befragbar. rand: Zusatz je Rand-Proxy
    (ID -> rand_zustand), nur in dessen Zeile (Feld art = rand)."""
    aus = []
    for s in standorte:
        if not s.get("proxy"):
            continue
        sid = s["id"]
        hs = handshake(s, wg, jetzt)
        a = alter(s.get("zuletzt"), jetzt)
        abruf = "nie" if a is None else "ok" if a < ABRUF_GESUND else "alt"
        z = {"id": sid, "name": s.get("name", ""), "tunnel": tunnel(s, wg, jetzt), "handshake": hs, "abruf": abruf,
             "zuletzt": s.get("zuletzt") or None,
             "geraete": None if geraete is None else geraete.get(sid, 0),
             "notruf": bool(notruf.get(sid))}
        if s.get("art") == "rand":
            z["art"] = "rand"
            z["rand"] = (rand or {}).get(sid) or {"notbetrieb": None, "meldung": None, "leitungen": []}
        aus.append(z)
    return aus


def zustand(an, datadir: Path, jetzt: float) -> list[dict]:
    """Alle Daten holen und bewerten (cme-web: Karte, Statusseite, Wache)"""
    import standort_proxy
    d = an.daten(klartext=True)
    proxys = [s for s in d.standorte if s.get("proxy")]
    if not proxys:
        return []
    dump = kamailio_ul_dump(rpc_url())
    geraete = None if dump is None else geraete_je_proxy(
        dump, {s["wg_ip"]: s["id"] for s in proxys if s.get("wg_ip")})
    notruf = {s["id"]: standort_proxy.daten(s["id"], d)["notruf"] is not None for s in proxys}
    zusaetze = {}
    v = rand_paar.verteilung(d.standorte)
    for rand in (s for s in proxys if s.get("art") == "rand"):
        ersatz = getattr(an, "ersatz", None)
        zusatz = zusaetze[rand["id"]] = rand_zustand(rand, d.leitungen, standort_proxy.meldung(rand["id"]),
                                                     ersatz.angemeldet() if ersatz else set(), jetzt, v["primaer"])
        if v["paar"]:        # zwei Proxys: wer hält die Leitungen, antwortet er?
            zusatz.update(paar=True, erster=rand["id"] == v["primaer"], aktiv=rand["id"] == v["aktiv"], halter=rand["id"] in v["halter"], krank=rand["id"] in v["krank"])
        u = standort_proxy.update_meldung(rand["id"])
        frisch = u if u and jetzt - u["zeit"] < ABRUF_GESUND else None
        zusatz["update"] = {**standort_proxy.rand_update(getattr(an, "db", None)), "zentrale": os.environ.get("IMAGE_TAG", "").strip(),
                            "version": (frisch or {}).get("version"), "stand": (frisch or {}).get("stand")}
        # WITH_EXT der Zentrale (SIP_PUBLIC_DOMAIN mit Zertifikat): ohne gehen Adressen über den Rand nicht (404)
        zusatz["adressen"] = bool(os.environ.get("SIP_PUBLIC_DOMAIN", "").strip()) and (datadir / "tls" / "cert.pem").is_file()
    return bewerten(d.standorte, wg_status(datadir, jetzt), geraete, notruf, jetzt, zusaetze)


class Wache:
    """Eine Mail je Tunnelausfall, sobald er AUSFALL_MELDEN Sekunden dauert"""

    def __init__(self, db, an, datadir: Path, senden=send_mail):
        self.db, self.an, self.datadir, self.senden = db, an, Path(datadir), senden
        self._lock = threading.Lock()
        self._seit: dict[int, float] = {}
        self._gemeldet: set[int] = set()

    def ausfall_seit(self, sid: int) -> float | None:
        with self._lock:
            return self._seit.get(sid)

    def pruefen(self, jetzt: float) -> None:
        zeilen = zustand(self.an, self.datadir, jetzt)
        faellig = []
        with self._lock:
            da = {z["id"] for z in zeilen}
            for sid in [k for k in self._seit if k not in da]:     # entkoppelt
                self._seit.pop(sid), self._gemeldet.discard(sid)
            for z in zeilen:
                sid = z["id"]
                if z["tunnel"] == "ok":
                    self._seit.pop(sid, None)
                    self._gemeldet.discard(sid)
                    continue
                seit = self._seit.setdefault(sid, jetzt)
                if sid not in self._gemeldet and jetzt - seit >= AUSFALL_MELDEN:
                    faellig.append((z, seit))
        for z, seit in faellig:
            if self._melden(z, seit):
                with self._lock:
                    self._gemeldet.add(z["id"])

    def _melden(self, z: dict, seit: float) -> bool:
        """Wahr, wenn die Mail hinausging; ohne SMTP oder Empfänger still nichts (nächster Takt versucht es erneut)"""
        if not os.environ.get("VM_SMTP_HOST", "").strip() or not os.environ.get("VM_SMTP_USER", "").strip():
            return False
        an = push_zentrale.empfaenger(self.db)
        if not an:
            return False
        seit_text = time.strftime('%d.%m.%Y %H:%M', time.localtime(seit))
        if z.get("art") == "rand":
            ersatz = [l["name"] or str(l["id"]) for l in z.get("rand", {}).get("leitungen", []) if l.get("ersatz_aktiv")]
            folge = ("Apps von unterwegs telefonieren im Notbetrieb über den Proxy; Anrufe über die Leitungen am "
                     "Proxy erreichen die Zentrale nicht." + (f" Die Zentrale hat diese Leitungen selbst angemeldet: "
                                                             f"{', '.join(ersatz)}." if ersatz else ""))
            if z.get("rand", {}).get("paar") and not z["rand"].get("aktiv"):
                folge = "Der andere Proxy hält die Leitungen. Apps von unterwegs weichen auf ihn aus, wenn der Name des SIP-Gateways auf beide zeigt."
            text = f"Der Tunnel zum Proxy {z['name']} ist seit {seit_text} unterbrochen.\n\n{folge}\n"
            betreff = f"Proxy {z['name']}: Tunnel unterbrochen"
        else:
            folge = ("Telefone dort im Notbetrieb: nur interne Anrufe und Notruf über die Leitung vor Ort."
                     if z["notruf"] else "Telefone dort im Notbetrieb: nur interne Anrufe, kein Notruf.")
            text = f"Der Tunnel zum Standort {z['name']} ist seit {seit_text} unterbrochen.\n\n{folge}\n"
            betreff = f"Standort {z['name']}: Tunnel unterbrochen"
        try:
            self.senden([an], betreff, text)
        except Exception as e:      # SMTP weg: beim nächsten Takt noch einmal
            log.warning("Mail zum Tunnelausfall nicht gesendet: %s", e)
            return False
        log.info("Tunnelausfall von Standort %s per Mail gemeldet", z["id"])
        return True

    def starten(self) -> None:
        threading.Thread(target=self._schleife, name="standort-status", daemon=True).start()

    def _schleife(self) -> None:
        while True:
            try:
                self.pruefen(time.time())
            except Exception:
                log.exception("Überwachung der Standort-Proxys")
            time.sleep(TAKT)


def register(app, an, db, datadir: Path, demo: bool) -> Wache:
    """GET /api/anlage/standorte/status; Wache nur außerhalb der Demo"""
    from flask import jsonify
    wache = Wache(db, an, datadir)
    app.config["STANDORT_WACHE"] = wache

    @app.get("/api/anlage/standorte/status")
    def standorte_status():
        zeilen = zustand(an, datadir, time.time())
        for z in zeilen:
            z["seit"] = wache.ausfall_seit(z["id"])
        return jsonify(ok=True, standorte=zeilen)

    if not demo:
        wache.starten()
    return wache
