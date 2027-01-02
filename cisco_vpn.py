"""VPN für Cisco-Telefone im Homeoffice (Reihe 8800): Zugänge, Abschnitt <vpnGroup> der Telefondatei, Karte im Tab Cisco-Telefone.

Die Telefone bringen einen AnyConnect-Client mit. Die Gegenstelle ist ocserv im Dienst cisco-vpn (Modul „cisco-vpn“,
kamailio/cisco_vpn.py), er liest vpn.json aus dem Ordner vpn/ unter PHONEAPP_DATA_DIR. Aufbau des Abschnitts und Einstellungen von
ocserv nach usecallmanager.nz (sepmac-cnf-xml.html, vpn-connection.html).

Dokument `cisco-vpn`: {"adresse", "port", "netz", "cert", "key" (verschlüsselt), "telefone": {MAC: {"benutzer", "kennwort"
(verschlüsselt)}}}. Das Zertifikat ist ein eigenes, lange gültiges: Das Telefon kennt nur dessen Prüfsumme, mit einem neuen
käme es von draußen nicht mehr herein. Zugänge hängen an der MAC-Adresse, ein getauschtes Telefon braucht einen neuen.
Benutzername und Kennwort sind nur Ziffern, man tippt sie am Telefon ein (einmal, es merkt sie sich)."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets
import time
from pathlib import Path
from xml.sax.saxutils import escape

from cryptography import x509
from cryptography.hazmat.primitives import serialization
from flask import jsonify, request, send_file

import acme
import cisco_geraete
import gemeinsame_adresse
import modul
import telefon_tls

DOKUMENT = "cisco-vpn"
ORDNER = "vpn"                    # unter PHONEAPP_DATA_DIR
PORT, NETZ = 4433, "10.96.0"      # Traefik belegt 443; 10.97 = Support, 10.99.0 = Standort-Proxys
FRISCH = 30                       # s, so alt darf status.json höchstens sein


def abschnitt(v: dict) -> str:
    """<vpnGroup> der Telefondatei. autoNetDetect: Das Telefon baut das VPN nur auf, wenn es den TFTP-Server nicht erreicht,
    im Büro bleibt es also ohne."""
    return f"""<vpnGroup>
<mtu>1290</mtu>
<failConnectTime>30</failConnectTime>
<authMethod>0</authMethod>
<pswdPersistent>1</pswdPersistent>
<autoNetDetect>1</autoNetDetect>
<enableHostIDCheck>0</enableHostIDCheck>
<addresses>
<url1>{escape(v['url'])}</url1>
</addresses>
<credentials>
<hashAlg>0</hashAlg>
<certHash1>{escape(v['hash'])}</certHash1>
</credentials>
</vpnGroup>
"""


def pruefsumme(cert: str) -> str:
    """Base64 des SHA-1 über das Zertifikat (DER)"""
    der = x509.load_pem_x509_certificate(cert.encode()).public_bytes(serialization.Encoding.DER)
    return base64.b64encode(hashlib.sha1(der).digest()).decode()


def umgebung(db) -> dict | None:
    """Für die Telefondatei: {"url", "hash", "macs"} oder None"""
    d = db.get(DOKUMENT, {})
    if not (d.get("adresse") and d.get("cert") and d.get("telefone")):
        return None
    return {"url": f"https://{d['adresse']}:{d['port']}/svc", "hash": pruefsumme(d["cert"]), "macs": set(d["telefone"]), "server": gemeinsame_adresse.ip(db)}


def register(app, an, k: dict):
    """k: db, sperre, dateien_neu, neustarten, mobil, fehler (AppError) aus cisco_web. Ergebnis: ablegen()"""
    from telrise import BASE
    db, sperre, AppError = k["db"], k["sperre"], k["fehler"]
    datadir, geheim = getattr(an, "datadir", None), getattr(an, "geheim", None)

    @app.get("/static/cisco_vpn.js")
    def cisco_vpn_js():
        return send_file(BASE / "static" / "cisco_vpn.js", mimetype="text/javascript", max_age=0)

    def telefone() -> dict[str, tuple[str, dict]]:
        """{MAC: (Name, Gerät)} der Telefone, die VPN können"""
        return {v["cisco"]["mac"]: (n, v) for n, v in k["mobil"]()["mobiles"]().items()
                if (v.get("cisco") or {}).get("modell") == "8845"}

    def proxys() -> list[str]:
        """Namen der gekoppelten Rand-Proxys: Sie reichen das VPN durch den Tunnel hierher (kamailio/rand_vpn.py)"""
        return [r[0] for r in db.anlage().execute("SELECT name FROM standort WHERE art = 'rand' AND proxy = 1 ORDER BY id")]

    def fuer_rand() -> dict:
        """Abschnitt vpn im Abruf des Proxys; leer = dort nicht lauschen"""
        d = db.get(DOKUMENT, {})
        return {"port": d["port"]} if d.get("adresse") and d.get("cert") and "cisco-vpn" not in modul.aus(db) else {}

    app.config["CISCO_VPN_RAND"] = fuer_rand

    def tunnel_oeffnen() -> None:
        """Port für den Filter am Tunnel (wg.sh)"""
        p = Path(datadir) / "wg" / "vpn-port"
        text = f"{fuer_rand()['port']}\n" if fuer_rand() and proxys() else ""
        if p.parent.is_dir() and (p.read_text() if p.is_file() else "") != text:
            p.write_text(text)

    def ablegen() -> None:
        """vpn.json für den Dienst; nur bei Änderung. Gelöschte und getauschte Telefone verlieren dabei ihren Zugang."""
        if not (datadir and geheim):
            return
        ziel = Path(datadir) / ORDNER
        ziel.mkdir(mode=0o700, parents=True, exist_ok=True)       # auch ohne Einrichtung: der Dienst bindet den Ordner ein
        d = db.get(DOKUMENT, {})
        tunnel_oeffnen()
        if not d.get("cert"):
            return
        gibt = telefone()
        if weg := [m for m in d["telefone"] if m not in gibt]:
            with sperre:
                d = db.get(DOKUMENT, {})
                for m in weg:
                    d["telefone"].pop(m, None)
                db.put(DOKUMENT, d)
        key = geheim.auf(d["key"].encode())
        if not key:
            print("Cisco-VPN: Schlüssel nicht lesbar", flush=True)
            return
        benutzer = [{"name": t["benutzer"], "kennwort": pw} for t in d["telefone"].values() if (pw := geheim.auf(t["kennwort"].encode()))]
        text = json.dumps({"port": d["port"], "netz": d["netz"], "cert": d["cert"], "key": key, "benutzer": benutzer,
                           "adresse": gemeinsame_adresse.ip(db), "proxy": bool(proxys())})
        p, tmp = ziel / "vpn.json", ziel / ".vpn.tmp"
        if p.is_file() and p.read_text() == text:
            return
        tmp.unlink(missing_ok=True)
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
            f.write(text)
        os.replace(tmp, p)

    def status() -> dict:
        try:
            s = json.loads((Path(datadir) / ORDNER / "status.json").read_text())
            return s if time.time() - s["zeit"] < FRISCH else {}
        except (OSError, ValueError, KeyError, TypeError):
            return {}

    def uebersicht() -> dict:
        d, s = db.get(DOKUMENT, {}), status()
        da = {v["benutzer"]: v for v in s.get("verbunden") or []}
        zugang = d.get("telefone") or {}
        return {"ok": True, "adresse": d.get("adresse", ""), "vorschlag": acme.gateway_name(db) or "", "port": d.get("port", PORT),
                "proxys": proxys(), "modul_an": "cisco-vpn" not in modul.aus(db), "laeuft": bool(s) and not s.get("fehler"), "fehler": s.get("fehler", ""),
                "server": gemeinsame_adresse.ip(db) or os.environ.get("VM_HOST_IP", "").strip(),
                "telefone": [{"name": n, "typ": cisco_geraete.typ(v["cisco"]), "nummer": v.get("number", ""), "an": m in zugang,
                              "ip": da.get((zugang.get(m) or {}).get("benutzer"), {}).get("ip", "")}
                             for m, (n, v) in sorted(telefone().items(), key=lambda x: x[1][0].lower())]}

    def finden(name: str) -> tuple[str, str]:
        for m, (n, _) in telefone().items():
            if n.lower() == name.lower():
                return m, n
        raise AppError("VPN gibt es nur für Telefone der Reihe 8800.")

    @app.get("/api/cisco/vpn")
    def cisco_vpn_get():
        return jsonify(uebersicht())

    @app.put("/api/cisco/vpn")
    def cisco_vpn_put():
        """{"adresse": Name oder IPv4 von außen, "port": 4433}"""
        b = request.get_json(force=True) or {}
        adresse, port = str(b.get("adresse") or "").strip().lower().rstrip("."), b.get("port", PORT)
        if not re.fullmatch(r"(?=.{1,200}$)[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+", adresse):
            raise AppError("Adresse: Name oder IPv4-Adresse, unter der dieser Server aus dem Internet erreichbar ist.")
        if not isinstance(port, int) or isinstance(port, bool) or not 1024 <= port <= 39999:
            raise AppError("Port: 1024 bis 39999.")
        if not (datadir and geheim):
            raise AppError("In dieser Installation nicht möglich.")
        with sperre:
            d = db.get(DOKUMENT, {})
            if not d.get("cert"):
                cert, key = telefon_tls._zertifikat(f"Telrise-VPN-{secrets.token_hex(3)}")
                d = {"netz": NETZ, "cert": cert.decode(), "key": geheim.zu(key).decode(), "telefone": {}}
            db.put(DOKUMENT, {**d, "adresse": adresse, "port": port})
        k["dateien_neu"]()
        ablegen()
        print(f"Cisco-VPN: Adresse {adresse}, Port {port}", flush=True)
        return jsonify(uebersicht())

    @app.put("/api/cisco/vpn/<name>")
    def cisco_vpn_telefon(name):
        """{"an": true|false}: Zugang für das Telefon anlegen oder löschen; es startet danach neu"""
        ein = (request.get_json(force=True) or {}).get("an")
        if not isinstance(ein, bool):
            raise AppError("Angabe fehlt.")
        mac, name = finden(name)
        with sperre:
            d = db.get(DOKUMENT, {})
            if not d.get("cert"):
                raise AppError("Zuerst die Adresse des VPN speichern.")
            if ein and mac not in d["telefone"]:
                belegt = {t["benutzer"] for t in d["telefone"].values()}
                benutzer = next(x for x in iter(lambda: str(1000 + secrets.randbelow(9000)), None) if x not in belegt)
                kennwort = "".join(secrets.choice("0123456789") for _ in range(12))
                d["telefone"][mac] = {"benutzer": benutzer, "kennwort": geheim.zu(kennwort).decode()}
            elif not ein:
                d["telefone"].pop(mac, None)
            db.put(DOKUMENT, d)
        k["dateien_neu"]()
        k["neustarten"]([name])            # vor ablegen(): über das VPN muss der Neustart noch ankommen
        ablegen()
        print(f"Cisco-VPN: {name} {'ein' if ein else 'aus'}", flush=True)
        return jsonify(uebersicht())

    @app.post("/api/cisco/vpn/<name>/zugang")
    def cisco_vpn_zugang(name):
        """Benutzername und Kennwort zum Eintippen am Telefon"""
        mac, name = finden(name)
        t = (db.get(DOKUMENT, {}).get("telefone") or {}).get(mac)
        pw = geheim.auf(t["kennwort"].encode()) if t else None
        if not pw:
            raise AppError("Für dieses Telefon ist das VPN nicht eingeschaltet.")
        return jsonify(ok=True, name=name, benutzer=t["benutzer"], kennwort=pw)

    return ablegen
