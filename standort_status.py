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
STABIL = 300             # s wieder da, bis ein Ausfall als beendet gilt (kürzere Lücken: derselbe Ausfall)
RUHE = 6 * 3600          # s ohne Ausfall nach einer Mail, bis eine neue kommen darf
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
        req = urllib.request.Request(url, body, rpc_kopf())
        with urllib.request.urlopen(req, timeout=3) as r:     # nur das Docker-Netz, keine Umleitung nötig
            j = json.loads(r.read(20_000_000))
    except (OSError, ValueError):
        return None
    return j.get("result") if isinstance(j, dict) and "error" not in j else None


_RPC_GEHEIM: dict = {}


def rpc_kopf() -> dict:
    """Kopfzeilen für JSON-RPC an Kamailio: Geheimnis aus <PHONEAPP_DATA_DIR>/rpc-geheim (hier beim ersten Mal erzeugt,
    Kamailio liest dieselbe Datei). Nicht schreibbar (Tests, Demo): ohne Geheimnis, Kamailio prüft dann nur die Quelle."""
    import secrets
    from pathlib import Path
    p = Path(os.environ.get("PHONEAPP_DATA_DIR", "/data/push")) / "rpc-geheim"
    if _RPC_GEHEIM.get("pfad") != str(p):
        wert = ""
        try:
            wert = p.read_text().strip()
        except OSError:
            pass
        if not wert:
            try:
                wert = secrets.token_urlsafe(32)
                tmp = p.with_name(".rpc-geheim.neu")
                fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                with os.fdopen(fd, "w") as f:
                    f.write(wert + "\n")
                tmp.replace(p)
            except OSError:
                wert = ""
        _RPC_GEHEIM.update(pfad=str(p), wert=wert)
    k = {"Content-Type": "application/json"}
    if _RPC_GEHEIM.get("wert"):
        k["X-Telrise-Rpc"] = _RPC_GEHEIM["wert"]
    return k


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
    """Alle Daten holen und bewerten (telrise: Karte, Statusseite, Wache)"""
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
                            "version": (frisch or {}).get("version"), "stand": (frisch or {}).get("stand"),
                            "push": standort_proxy.rand_push(getattr(an, "db", None))}
        # WITH_EXT der Zentrale (SIP_PUBLIC_DOMAIN mit Zertifikat): ohne gehen Adressen über den Rand nicht (404)
        zusatz["adressen"] = bool(os.environ.get("SIP_PUBLIC_DOMAIN", "").strip()) and (datadir / "tls" / "cert.pem").is_file()
    return bewerten(d.standorte, wg_status(datadir, jetzt), geraete, notruf, jetzt, zusaetze)


def anzeige(an, datadir: Path, jetzt: float, wache=None) -> list[dict]:
    """zustand() samt Beginn eines Ausfalls („seit“) für Oberfläche und Statusseite. Am Zweitserver der Stand des
    Hauptservers, an ihm hängen alle Tunnel. Antwortet der nicht mehr, sind sie auch wirklich weg."""
    red = getattr(an, "redundanz", None)
    fremd = red.fremd("standorte") if red is not None else None
    if isinstance(fremd, list):
        return [z for z in fremd if isinstance(z, dict) and "id" in z and "tunnel" in z]
    zeilen = zustand(an, datadir, jetzt)
    for z in zeilen:
        z["seit"] = wache.ausfall_seit(z["id"]) if wache else None
        if red is not None and red.gekoppelt and red.rolle == "zweit" and red.zustand_offen():
            z["tunnel"] = "unbekannt"           # Der Hauptserver ist da, hat den Zustand aber noch nicht gemeldet
    return zeilen


def ausgefallen(z: dict) -> bool:
    """Ausfall nur, wenn kein Weg zum Proxy geht: kein frischer Handshake UND kein frischer Abruf (der läuft durch
    den Tunnel). Ein knapp altes Handshake-Alter oder eine fehlende status.json (Dienst wg neu erzeugt) allein
    reichen nicht, solange der Proxy weiter abruft."""
    return z.get("tunnel") != "ok" and z.get("abruf") != "ok"


def _werte(z: dict) -> str:
    """Messwerte fürs Protokoll (Ursache eines Ausfalls nachvollziehen)"""
    hs = z.get("handshake")
    return (f"Tunnel {z.get('tunnel')}, Handshake vor {'-' if hs is None else int(hs)} s, "
            f"Abruf {z.get('abruf')} (zuletzt {z.get('zuletzt') or '-'})")


class Wache:
    """Eine Mail je Tunnelausfall, sobald er AUSFALL_MELDEN Sekunden dauert. Kurze Unterbrechungen (unter STABIL s
    wieder da) zählen zum selben Ausfall, nach einer Mail kommt die nächste erst nach RUHE s ohne Ausfall. Der Stand
    liegt in wache.json (übersteht Neustart und Update von telrise)."""

    def __init__(self, db, an, datadir: Path, senden=send_mail):
        self.db, self.an, self.datadir, self.senden = db, an, Path(datadir), senden
        self._lock = threading.Lock()
        self._datei = self.datadir / "wg" / "wache.json"
        self._z: dict[int, dict] = self._laden()     # sid -> {seit, ok_seit, gemeldet}

    def _laden(self) -> dict[int, dict]:
        try:
            roh = json.loads(self._datei.read_text())
            return {int(k): {"seit": v.get("seit"), "ok_seit": v.get("ok_seit"), "gemeldet": v.get("gemeldet")}
                    for k, v in roh.items() if isinstance(v, dict)}
        except (OSError, ValueError, AttributeError, TypeError):
            return {}

    def _speichern(self) -> None:
        try:
            tmp = self._datei.with_name(".wache.json.tmp")
            tmp.write_text(json.dumps({str(k): v for k, v in self._z.items()}))
            tmp.replace(self._datei)
        except OSError as e:
            log.debug("wache.json nicht geschrieben: %s", e)

    def ausfall_seit(self, sid: int) -> float | None:
        with self._lock:
            e = self._z.get(sid)
            return e["seit"] if e and e.get("seit") is not None and e.get("ok_seit") is None else None

    def pruefen(self, jetzt: float) -> None:
        # Gekoppelter Zweitserver: Die Proxys hängen nur am Hauptserver, hier gibt es nie einen Tunnel (die Standorte
        # kommen nur über den Abgleich). Sonst meldete er nach jedem Neustart beide Proxys als unterbrochen.
        red = getattr(self.an, "redundanz", None)
        if red is not None and red.gekoppelt and red.rolle == "zweit":
            with self._lock:
                if self._z:
                    self._z.clear()
                    self._speichern()
            return
        zeilen = zustand(self.an, self.datadir, jetzt)
        faellig = []
        with self._lock:
            vorher = json.dumps(self._z, sort_keys=True)
            da = {z["id"] for z in zeilen}
            for sid in [k for k in self._z if k not in da]:     # entkoppelt
                self._z.pop(sid)
            for z in zeilen:
                sid = z["id"]
                e = self._z.get(sid)
                if not ausgefallen(z):
                    if e is None:
                        continue
                    if e.get("seit") is not None and e.get("ok_seit") is None:
                        e["ok_seit"] = jetzt
                        log.warning("Proxy %s (%s): wieder erreichbar nach %d s (%s)", sid, z.get("name", ""),
                                    jetzt - e["seit"], _werte(z))
                    ok = jetzt - (e.get("ok_seit") or jetzt)
                    if e.get("seit") is not None and ok >= STABIL:
                        e["seit"] = None             # Ausfall vorbei
                    if e.get("seit") is None and (e.get("gemeldet") is None or ok >= RUHE):
                        self._z.pop(sid)
                    continue
                if e is None or e.get("seit") is None:
                    log.warning("Proxy %s (%s): nicht erreichbar (%s)", sid, z.get("name", ""), _werte(z))
                if e is None:
                    e = self._z[sid] = {"seit": jetzt, "ok_seit": None, "gemeldet": None}
                elif e.get("seit") is None:          # neuer Ausfall innerhalb der Ruhezeit nach einer Mail
                    e["seit"] = jetzt
                e["ok_seit"] = None
                if e.get("gemeldet") is None and jetzt - e["seit"] >= AUSFALL_MELDEN:
                    faellig.append((z, e["seit"]))
            if json.dumps(self._z, sort_keys=True) != vorher:
                self._speichern()
        for z, seit in faellig:
            if self._melden(z, seit):
                with self._lock:
                    if z["id"] in self._z:
                        self._z[z["id"]]["gemeldet"] = jetzt
                        self._speichern()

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
            folge = ("Telefone dort im Notbetrieb: interne Anrufe, Notruf und Anrufe über die Leitungen vor Ort; Voicemail und andere Leistungsmerkmale nicht."
                     if z["notruf"] else "Telefone dort im Notbetrieb: interne Anrufe und Anrufe über die Leitungen vor Ort, kein Notruf.")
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
        return jsonify(ok=True, standorte=anzeige(an, datadir, time.time(), wache))

    if not demo:
        wache.starten()
    return wache
