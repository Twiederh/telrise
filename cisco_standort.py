"""Cisco-Telefone an einem Standort mit Standort-Proxy: Seite der Zentrale.

Am Standort läuft der Dienst „cisco“ (cisco_spiegel.py) und liefert den Telefonen dort Dateien aus einer Kopie, auch ohne
Tunnel. Er holt sie hier ab, nur durch den Tunnel (TunnelWeg, Port 8091) und mit dem Token des Standorts:
  GET  /client/v1/standort/cisco/liste?lan=<IP>&stand=<sha>   Telefondateien und Verzeichnis der übrigen Dateien
  GET  /client/v1/standort/cisco/datei?name=<Pfad>            eine Datei aus dem Verzeichnis
  POST /client/v1/standort/cisco/gesehen                      unbekannte Telefone am Standort
  GET  /client/v1/standort/cisco/ipphone/…                    Seiten am Display (Telefonbuch, Voicemail)
Ein Standort bekommt nur die Telefondateien (mit Kennwort) der Anschlüsse, die zu ihm gehören. Als Server steht darin der
Proxy (Port 5060) statt der Zentrale, ohne Zweitserver und ohne TLS: Beides gibt es am Proxy nicht."""
from __future__ import annotations

import hashlib
import ipaddress
import json
import re
import threading
import time
import zlib
from datetime import datetime
from pathlib import Path

from flask import Response, abort, jsonify, request, send_file

import cisco_geraete
import cisco_medien
import modul
import standort_proxy

PROXY_PORT = 5060
GESEHEN_MAX = 200
MERKMAL = "telrise.standort"            # environ: Seite am Display für ein Telefon dieses Standorts (telefondienst.py)
RE_GESEHEN = re.compile(r"^(SEP|ATA)([0-9A-Fa-f]{12})\.cnf\.xml$")
RE_GERAETEDATEI = re.compile(r"^(SEP|ATA|CSF).*\.cnf\.xml$|\.(tlv|tmp|neu)$", re.I)     # nie aus dem gemeinsamen Ordner
RE_LOAD = re.compile(r"<loadInformation[^>]*>([^<]+)</loadInformation")


def nein(status: int):
    """Abbrechen mit genau diesem Status (abort(status) macht telrise zu einer 500)"""
    abort(Response("", status))


def fuer_proxy(text: str) -> str:
    """Telefondatei mit dem Port des Proxys, Stand (versionStamp) neu"""
    text = text.replace(f"<sipPort>{cisco_geraete.SIP_PORT}<", f"<sipPort>{PROXY_PORT}<")
    text = text.replace(f"<port>{cisco_geraete.SIP_PORT}<", f"<port>{PROXY_PORT}<")
    return re.sub(r"<versionStamp>\d*</versionStamp>", "<versionStamp>%d</versionStamp>" % zlib.crc32(text.encode("utf-8")), text, count=1)


class Summen:
    """sha256 je Datei, neu gerechnet nur bei anderer Größe oder Änderungszeit"""

    def __init__(self):
        self.da: dict[str, tuple[tuple[int, int], str]] = {}

    def von(self, p: Path) -> tuple[int, str]:
        s = p.stat()
        merkmal = (s.st_size, s.st_mtime_ns)
        alt = self.da.get(str(p))
        if not alt or alt[0] != merkmal:
            with p.open("rb") as f:
                alt = (merkmal, hashlib.file_digest(f, "sha256").hexdigest())
            self.da[str(p)] = alt
        return s.st_size, alt[1]


def verzeichnis(ordner: Path, texte: list[str], summen: Summen) -> list[dict]:
    """Gemeinsame Dateien für die Telefone eines Standorts: Wählplan, Softkeys, Töne, Sprache, Bilder und nur die Firmware,
    die eine seiner Telefondateien nennt (die übrige wäre schnell hunderte Megabyte)"""
    if not texte or not ordner.is_dir():
        return []
    gebraucht = {l.strip() for t in texte for l in RE_LOAD.findall(t)}
    behalten, weg = set(), set()
    for l in cisco_medien.loads(ordner):
        (behalten if l in gebraucht else weg).update(cisco_medien.load_dateien(ordner, l))
    weg -= behalten
    aus = []
    for p in sorted(ordner.rglob("*")):
        rel = p.relative_to(ordner)
        if any(t.startswith(".") for t in rel.parts) or rel.parts[0] in ("gesehen", "Klingeltoene-Apps") \
                or RE_GERAETEDATEI.search(p.name) or (len(rel.parts) == 1 and p.name in weg) or p.is_symlink() or not p.is_file():
            continue
        try:
            groesse, summe = summen.von(p)
        except OSError:                  # gerade ersetzt: beim nächsten Abruf wieder dabei
            continue
        aus.append({"name": rel.as_posix(), "groesse": groesse, "sha": summe})
    return aus


def register(app, an, ctx: dict) -> None:
    """ctx: umgebung, anzeige_fn, cisco_dir (cisco_web.py)"""
    db, summen, sperre = an.db, Summen(), threading.Lock()
    zuletzt: dict[int, dict] = {}        # Standort -> {"lan", "zeit", "namen"}, nur im Speicher
    standort_da = lambda: [s for s in an.daten().standorte if s.get("proxy") and s.get("art") != "rand"]

    def standort() -> int:
        """Standort der Anfrage; nur durch den Tunnel und nur mit gültigem Token"""
        if not request.environ.get(standort_proxy.TUNNEL_MERKMAL):
            nein(404)
        kopf = request.headers.get("Authorization", "")
        sid = standort_proxy.zu_token(db.anlage(), kopf[7:].strip()) if kopf[:7].lower() == "bearer " else None
        if sid is None or sid not in {s["id"] for s in standort_da()}:
            nein(401)
        if not standort_proxy.abruf_erlaubt(db.anlage(), sid, request.environ):    # „Zentrale verbindet“: nur von seiner Tunneladresse
            nein(403)
        return sid

    def geraete(sid: int) -> dict:
        """Cisco-Telefone, deren (erster) Anschluss zum Standort gehört"""
        hier = {a["nummer"] for a in an.daten().anschluesse if a["standort"] == sid}
        return {n: g for n, g in app.config["PHONEAPP_MOBILE"]["mobiles"]().items() if g.get("cisco") and str(g["number"]) in hier}

    def liste(sid: int, lan: str) -> dict:
        if "cisco" in modul.aus(db):
            return {"telefone": [], "dateien": []}
        umg = {**ctx["umgebung"](), "host": lan, "host2": "", "itl": None, "vpn": None}
        telefone = [{"name": d["datei"], "text": fuer_proxy(d["text"])}
                    for d in cisco_geraete.dateien(geraete(sid), ctx["anzeige_fn"](), umg)]
        return {"telefone": telefone, "dateien": verzeichnis(ctx["cisco_dir"](), [t["text"] for t in telefone], summen)}

    @app.get("/client/v1/standort/cisco/liste")
    def standort_cisco_liste():
        sid = standort()
        try:
            lan = str(ipaddress.IPv4Address(request.args.get("lan", "")))
        except ValueError:
            return jsonify(ok=False, error="Adresse des Proxys fehlt."), 400
        with sperre:
            aus = liste(sid, lan)
        stand = hashlib.sha256(json.dumps(aus, sort_keys=True).encode()).hexdigest()
        zuletzt[sid] = {"lan": lan, "zeit": time.time(), "namen": {d["name"] for d in aus["dateien"]}}
        if request.args.get("stand") == stand:
            return jsonify(ok=True, gleich=True)
        return jsonify(ok=True, stand=stand, **aus), 200, {"Cache-Control": "no-store"}

    @app.get("/client/v1/standort/cisco/datei")
    def standort_cisco_datei():
        name = request.args.get("name", "")
        if name not in zuletzt.get(standort(), {}).get("namen", ()):
            nein(404)
        return send_file(ctx["cisco_dir"]() / name, mimetype="application/octet-stream")

    @app.post("/client/v1/standort/cisco/gesehen")
    def standort_cisco_gesehen():
        sid = standort()
        ordner = ctx["cisco_dir"]() / "gesehen"
        b = request.get_json(silent=True)
        for m in (b if isinstance(b, list) else [])[:GESEHEN_MAX]:
            m = m if isinstance(m, dict) else {}
            name = RE_GESEHEN.match(str(m.get("datei") or ""))
            try:
                adresse = str(ipaddress.IPv4Address(str(m.get("adresse"))))
                zeit = str(m.get("zeit"))
                datetime.strptime(zeit, "%Y-%m-%dT%H:%M:%S%z")
            except ValueError:
                continue
            if not name:
                continue
            mac = name[2].upper()
            ordner.mkdir(parents=True, exist_ok=True)
            if not (ordner / f"{mac}.json").exists() and sum(1 for _ in ordner.glob("*.json")) >= GESEHEN_MAX:
                break
            # Adresse mit Standort davor: Dieselbe LAN-Adresse gibt es an der Zentrale vielleicht noch einmal. Der Dienst
            # dort fragt sie nicht nach ihrem Typ (keine IP-Adresse), das hat der am Standort schon getan
            neu = {"mac": mac, "datei": name[0], "adresse": f"st{sid}/{adresse}", "weg": "http" if m.get("weg") == "http" else "tftp", "zeit": zeit}
            if typ := re.sub(r"[^a-z0-9]", "", str(m.get("typ") or ""))[:12]:
                neu |= {"typ": typ, "modell_text": "".join(c for c in str(m.get("modell_text") or "") if c.isprintable())[:60]}
            cisco_geraete._atomar(ordner / f"{mac}.json", json.dumps(neu), 0o644)
        return jsonify(ok=True)

    @app.get("/client/v1/standort/cisco/ipphone/<path:pfad>")
    def standort_cisco_ipphone(pfad):
        sid = standort()
        try:
            telefon = str(ipaddress.IPv4Address(request.headers.get("X-Telrise-Telefon", "")))
        except ValueError:
            nein(403)
        if any(t in ("", ".", "..") for t in pfad.split("/")):
            nein(404)
        env = {k: v for k, v in request.environ.items() if not k.startswith("werkzeug.") and k not in (
            "HTTP_AUTHORIZATION", "HTTP_COOKIE", standort_proxy.TUNNEL_MERKMAL)}
        env |= {"PATH_INFO": "/ipphone/" + pfad, "REMOTE_ADDR": telefon, "SERVER_PORT": "8081", "cme.phone": "1", MERKMAL: sid}
        if re.fullmatch(r"[0-9.]+(:[0-9]+)?", host := request.headers.get("X-Telrise-Host", "")):
            env["HTTP_HOST"] = host      # Adressen in den Seiten zeigen wieder auf den Dienst am Standort
        return Response.from_app(app.wsgi_app, env)

    def stand() -> list[dict]:
        """Für den Tab Cisco-Telefone: Standorte mit Dienst „cisco“ und Telefone, die am falschen Standort anfragen"""
        namen = {s["id"]: s["name"] for s in an.daten().standorte}
        ort = {a["nummer"]: a["standort"] for a in an.daten().anschluesse}
        fremd: dict[int, list] = {}
        for n, g in app.config["PHONEAPP_MOBILE"]["mobiles"]().items():
            if not (c := g.get("cisco")):
                continue
            datei = cisco_geraete.dateiname(c["modell"], c["mac"], c.get("port") or 1)
            try:
                m = json.loads((ctx["cisco_dir"]() / "gesehen" / (datei[3:15] + ".json")).read_text(encoding="utf-8"))
                sid = standort_von(m.get("adresse"))
            except (OSError, ValueError, AttributeError):
                continue
            if sid is not None and ort.get(str(g["number"])) not in (None, sid):
                fremd.setdefault(sid, []).append({"geraet": n, "nummer": str(g["number"]), "standort": namen.get(ort[str(g["number"])], "")})
        return [{"id": s["id"], "name": s["name"], "adresse": z["lan"], "zeit": int(z["zeit"]), "aktuell": time.time() - z["zeit"] < 180,
                 "fremd": fremd.get(s["id"], [])} for s in standort_da() if (z := zuletzt.get(s["id"]))]

    app.config["CISCO_STANDORTE"] = stand


def standort_von(adresse) -> int | None:
    """Standort einer Meldung aus „gesehen“ (st<id>/<IP>), None = an der Zentrale"""
    m = re.match(r"^st([0-9]{1,9})/", str(adresse or ""))
    return int(m[1]) if m else None
