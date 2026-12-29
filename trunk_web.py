"""
trunk_web.py - Tab „Leitungen“ (nur ANLAGE=cme): Anbieter enden an Kamailio, die CME bekommt die Anrufe über einen
SIP-Trunk. API /api/trunk, Dateien für Kamailio im Volume softphone-data:
  trunk          Zeilen für die htable tk (passwd2htable.py --trunk), ohne Kennwort
  trunk-uacreg   Anmeldungen und Kennwörter (passwd2htable.py --uacreg), 0600, Kennwörter nur hier im Klartext
Kamailio liest beide alle 20 s. Die Adressen der Anbieter löst telrise beim Speichern und alle 600 s auf.
"""

from __future__ import annotations

import nebenlauf
import json
import os
import socket
import threading
import time
import urllib.request
from pathlib import Path

import trunk
from db import open_db
from geheim import Geheim

AUFLOESEN_S = 60          # öffentliche Adresse und Anbieter: eine neue dynamische IP soll schnell im Contact stehen
PUB_CACHE_S = 600
UAC_REG_ONLINE = 4          # Kamailio uac: Flag „angemeldet“ in uac.reg_dump


def _rpc(url: str, methode: str):
    """JSON-RPC an Kamailio (nur Docker-Netz bzw. HOST_IP); None bei Fehler"""
    body = json.dumps({"jsonrpc": "2.0", "method": methode, "id": 1}).encode()
    try:
        import standort_status
        req = urllib.request.Request(url, body, standort_status.rpc_kopf())
        with urllib.request.urlopen(req, timeout=3) as r:
            j = json.loads(r.read(5_000_000))
    except (OSError, ValueError):
        return None
    return j.get("result") if isinstance(j, dict) and "error" not in j else None


def oeffentliche_ip() -> str:
    """Wie rtpengine/entrypoint.sh public_ip(): SIP_PUBLIC_IP, sonst A-Eintrag von SIP_GW_NAME bei einem öffentlichen
    DNS-Server (intern zeigt der Name auf den Docker-Host)."""
    fest = os.environ.get("SIP_PUBLIC_IP", "").strip()
    if fest:
        return fest
    name = os.environ.get("SIP_GW_NAME", "").strip()
    if not name or not os.environ.get("SIP_PUBLIC_DOMAIN", "").strip():
        return ""
    import dnscheck
    try:
        ips = dnscheck.query(name, dnscheck.T_A, os.environ.get("PUBLIC_DNS", "").strip() or "1.1.1.1")
    except (OSError, dnscheck.DnsError):
        return ""
    return ips[0] if ips else ""


def aufloesen(server: str) -> list[str]:
    try:
        infos = socket.getaddrinfo(server, None, socket.AF_INET, socket.SOCK_DGRAM)
    except (OSError, UnicodeError):
        return []
    return sorted({i[4][0] for i in infos})


def _schreiben(pfad: Path, text: str, modus: int) -> bool:
    """atomar; False, wenn der Inhalt schon so war"""
    try:
        if pfad.read_text() == text:
            if pfad.stat().st_mode & 0o777 != modus:
                os.chmod(pfad, modus)
            return False
    except OSError:
        pass
    tmp = pfad.with_name(f".{pfad.name}.{os.getpid()}.tmp")
    tmp.unlink(missing_ok=True)
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, modus), "w") as f:
        f.write(text)
    tmp.replace(pfad)
    return True


def register(app, cfgdir: Path, data_dir: Path, rpc_url: str, hintergrund: bool = True) -> None:
    from flask import jsonify, request

    cfgdir, data_dir = Path(cfgdir), Path(data_dir)
    cfgdir.mkdir(parents=True, exist_ok=True)
    db = open_db(cfgdir)
    geheim = Geheim(Path(os.environ.get("ANLAGE_KEY_FILE", "").strip() or cfgdir / "anlage.key"))
    sperre = threading.Lock()
    st = {"adressen": {}, "pub": None, "pub_zeit": 0.0}

    def pub_ip(frisch: bool = False) -> str:
        if frisch or st["pub"] is None or time.time() - st["pub_zeit"] > PUB_CACHE_S:
            st["pub"], st["pub_zeit"] = oeffentliche_ip(), time.time()
        return st["pub"]

    def doc() -> dict:
        return db.get("trunk", {}) or {"leitungen": [], "standard": None, "ablehnen": False}

    def adressen(d: dict) -> dict:
        return {l["id"]: aufloesen(l["server"]) for l in d.get("leitungen", []) if l["aktiv"]}

    def dateien(d: dict, adr: dict) -> bool:
        """Beide Dateien schreiben; True, wenn sich etwas geändert hat"""
        data_dir.mkdir(parents=True, exist_ok=True)
        p = pub_ip()
        a = _schreiben(data_dir / "trunk", trunk.kamailio_trunk(d, adr, p), 0o644)
        b = _schreiben(data_dir / "trunk-uacreg", trunk.kamailio_uacreg(d, geheim, p), 0o600)
        return a or b

    def aktiv_in_datei() -> bool:
        try:
            return any(z.startswith("L") for z in (data_dir / "trunk").read_text().splitlines())
        except OSError:
            return False

    def ohne_kennwort(d: dict) -> dict:
        ls = []
        for l in d.get("leitungen", []):
            l = {k: v for k, v in l.items() if k != "kennwort"}
            l["kennwort_gesetzt"] = bool(next((x for x in d["leitungen"] if x["id"] == l["id"]), {}).get("kennwort"))
            ls.append(l)
        return {"leitungen": ls, "standard": d.get("standard"), "ablehnen": bool(d.get("ablehnen"))}

    def antwort(d: dict, neustart: bool = False):
        return jsonify(ok=True, **ohne_kennwort(d), pub_ip=pub_ip(), neustart_noetig=neustart,
                       leitung_port=trunk.LEITUNG_PORT)

    def neu_aufloesen() -> bool:
        """Hosts und öffentliche Adresse neu ermitteln, Dateien nur bei Änderung neu; True, wenn neu geschrieben.
        Die öffentliche Adresse steht im Contact der Anmeldungen (uacreg contact_addr): ändert sie sich (dynamische
        IP), startet Kamailio neu und muss die neue Datei schon vorfinden."""
        with sperre:
            d = doc()
            adr = adressen(d)
            alt_pub = st["pub"]
            pub_ip(frisch=True)
            if adr == st["adressen"] and st["pub"] == alt_pub:
                return False
            st["adressen"] = adr
            dateien(d, adr)
            return True

    app.config["TRUNK_AUFLOESEN"] = neu_aufloesen

    @app.get("/static/trunk.js")
    def trunk_js():
        from flask import send_file
        return send_file(Path(__file__).parent / "static" / "trunk.js", mimetype="text/javascript", max_age=0)

    @app.get("/api/trunk")
    def trunk_lesen():
        return antwort(doc())

    @app.put("/api/trunk")
    def trunk_speichern():
        daten = request.get_json(silent=True)
        with sperre:
            alt = doc()
            try:
                neu = trunk.pruefen(daten, alt, geheim)
            except trunk.TrunkFehler as e:
                return jsonify(ok=False, error=str(e)), 400
            except OSError as e:          # Schlüsseldatei unlesbar
                return jsonify(ok=False, error=str(e)), 400
            if any(l["aktiv"] for l in neu["leitungen"]) and not pub_ip(frisch=True):
                return jsonify(ok=False, error="Öffentliche IP fehlt: SIP_PUBLIC_IP setzen oder Zugang von außen "
                                               "(SIP_GW_NAME mit Zertifikat) einrichten."), 400
            vorher = aktiv_in_datei()
            db.put("trunk", neu)
            adr = adressen(neu)
            st["adressen"] = adr
            dateien(neu, adr)
            nachher = aktiv_in_datei()
        print(f"Leitungen: gespeichert ({sum(l['aktiv'] for l in neu['leitungen'])} aktiv)", flush=True)
        return antwort(neu, neustart=vorher != nachher)

    @app.get("/api/trunk/status")
    def trunk_status():
        d = doc()
        dump = _rpc(rpc_url, "uac.reg_dump")
        regs = {}
        if isinstance(dump, list):
            regs = {str(r.get("l_uuid")): r for r in dump if isinstance(r, dict)}
        out = {}
        for l in d.get("leitungen", []):
            if not l["aktiv"]:
                z = "aus"
            elif dump is None:
                z = "unbekannt"
            elif not l["anmeldung"]:
                z = "ohne Anmeldung"
            elif f"tk{l['id']}" not in regs:
                z = "unbekannt"
            else:
                flags = int(regs[f"tk{l['id']}"].get("flags") or 0)
                z = "angemeldet" if flags & UAC_REG_ONLINE else "Fehler: nicht angemeldet"
            out[str(l["id"])] = z
        return jsonify(ok=True, status=out)

    def schleife():
        # beim Start einmal schreiben (öffentliche Adresse oder Schlüssel können sich geändert haben)
        try:
            with sperre:
                d = doc()
                st["adressen"] = adressen(d)
                dateien(d, st["adressen"])
        except Exception as e:  # noqa: BLE001 – auch „database is locked“: der Faden läuft weiter
            nebenlauf.melden("Leitungen: Dateien nicht geschrieben", e)
        while True:
            time.sleep(AUFLOESEN_S)
            try:
                if neu_aufloesen():
                    print("Leitungen: Adressen der Anbieter oder öffentliche Adresse geändert", flush=True)
            except Exception as e:  # noqa: BLE001
                nebenlauf.melden("Leitungen: Dateien nicht geschrieben", e)

    if hintergrund:
        threading.Thread(target=schleife, daemon=True, name="trunk-aufloesen").start()
