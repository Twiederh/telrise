"""Telefondienste der Cisco-Telefone ohne CME (Voicemail, Aufnahme, Telefonbuch am Display, Pfade /ipphone/…).

Weg: Telefon -> Dienst „cisco“ (HTTP 6970, Host-Netz, cisco_dienst.py) -> telrise, Port TELRISE_PHONE_PORT (8081, nicht
veröffentlicht). Der Dienst nennt die Adresse des Telefons in X-Telrise-Telefon; die Kopfzeile gilt nur vom Docker-Gateway,
von HOST_IP oder vom eigenen Rechner, alle anderen Absender bekommen 403. Wohin der Dienst weiterreicht, schreibt
telrise in die Datei .telefondienst im Volume „cisco“ (der Dienst liefert sie nie aus).

Das Telefon erkennt telrise an der Adresse, unter der es bei Kamailio angemeldet ist (htable adr).
"""
from __future__ import annotations

import nebenlauf
import ipaddress
import os
import socket
import threading
import time
from pathlib import Path

from flask import has_request_context, request

import traefik_dyn

PORT = int(os.environ.get("TELRISE_PHONE_PORT") or "8081")
DATEI = ".telefondienst"
KOPF = "HTTP_X_TELRISE_TELEFON"


def eigene_adresse(ziel: str) -> str:
    """Adresse, unter der dieser Container zum Host hin spricht (baut keine Verbindung auf)"""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect((ziel or "192.0.2.1", 9))
            return s.getsockname()[0]
        except OSError:
            return ""


def vertraut(host_ip: str, eigene: str) -> set[str]:
    out = {"127.0.0.1", host_ip, eigene} - {""}
    if eigene.count(".") == 3:
        out.add(eigene.rsplit(".", 1)[0] + ".1")        # Docker-Gateway: der Dienst läuft im Netz des Hosts
    return out | traefik_dyn.route_gateways()


class NurTelefone:
    """WSGI: nur /ipphone/…, nur vom Dienst „cisco“; Absender der Anfrage ist danach das Telefon"""

    def __init__(self, app, erlaubt: set[str]):
        self.app, self.erlaubt = app, erlaubt

    def __call__(self, environ, start_response):
        telefon = environ.pop(KOPF, "")
        for k in [k for k in environ if k.startswith("HTTP_X_FORWARDED") or k == "HTTP_FORWARDED"]:
            del environ[k]
        try:
            ipaddress.IPv4Address(telefon)
        except ValueError:
            telefon = ""
        if not environ.get("PATH_INFO", "").startswith("/ipphone/"):
            status = "404 Not Found"
        elif environ.get("REMOTE_ADDR") not in self.erlaubt or not telefon:
            status = "403 Forbidden"
        else:
            environ["cme.phone"] = "1"
            environ["REMOTE_ADDR"] = telefon
            return self.app(environ, start_response)
        start_response(status, [("Content-Type", "text/plain")])
        return [b"Nicht gefunden"]


def geraet_zu(ip: str, adr: dict[str, str], cisco: set[str], standort: int | None = None) -> str | None:
    """Name des Cisco-Geräts, das Kamailio unter dieser Adresse kennt. Schlüssel mit @ zählen nicht, Geräte an einem Standort
    (st<id>/…) nur für Anfragen von dort (cisco_standort.py): Dieselbe LAN-Adresse kann es mehrmals geben."""
    vor = f"st{standort}/" if standort is not None else ""
    klein = {n.lower(): n for n in cisco}                   # Kamailio führt die Namen in adr klein geschrieben
    for name, wert in adr.items():
        if name.lower() in klein and wert.rpartition(":")[0] == vor + ip:
            return klein[name.lower()]
    return None


def register(app, db, demo: bool) -> None:
    import modul
    import sip_trace_web
    import standort_status
    import vvm
    import waehlplan

    host_ip = (os.environ.get("VM_HOST_IP") or os.environ.get("HOST_IP") or "").strip()
    cache = {"t": 0.0, "adr": {}}
    sperre = threading.Lock()

    def adressen() -> dict[str, str]:
        with sperre:
            if time.monotonic() - cache["t"] > 20 or not cache["t"]:
                rpc = sip_trace_web.kamailio_rpc(standort_status.rpc_url())
                cache["adr"] = sip_trace_web._htable(rpc("htable.dump", "adr"))
                cache["t"] = time.monotonic()
            return cache["adr"]

    def telefon(ip: str) -> tuple[str | None, list[str]]:
        """(Gerät, Rufnummern seiner Leitungen)"""
        geraete = {k: v for k, v in app.config["PHONEAPP_MOBILE"]["mobiles"]().items() if v.get("cisco")}
        if demo:
            name = next(iter(geraete), None)
        else:
            try:
                name = geraet_zu(ip, adressen(), set(geraete), request.environ.get("telrise.standort") if has_request_context() else None)
            except OSError:
                return None, []
        if name is None:
            return None, []
        g = geraete[name]
        nummern = [str(x.get("nummer") or "") for x in g["cisco"].get("leitungen") or []] or [str(g.get("number") or "")]
        return name, [n for n in dict.fromkeys(nummern) if n]

    V = app.config["VOICEMAIL"]

    def lookup(ip: str) -> tuple[str | None, list[str], list[str]]:
        name, nummern = telefon(ip)
        if name is None or "voicemail" in modul.aus(db):
            return name, nummern, []
        return name, nummern, list(dict.fromkeys(b for n in nummern for b in V["boxes"](n)))

    def waehlbar(nummer: str) -> str:
        nr = "".join(c for c in nummer if c.isdigit() or c == "+")
        return waehlplan.format_nummer("national", nr) if nr.startswith("+") else nr

    def telefonsprache(ip: str) -> str:
        """Menüsprache aus der Telefondatei (de_DE → de), leer = unbekannt"""
        name = telefon(ip)[0]
        return app.config["CISCO_SPRACHE"](name) if name and "CISCO_SPRACHE" in app.config else ""

    app.config["TELEFON_SPRACHE"] = telefonsprache
    app.config["TELEFON_NUMMERN"] = lambda ip: telefon(ip)[1]
    vvm.register(app, None, demo, {
        "spool": None, "list_messages": lambda _s, b: V["messages"](b), "msg_action": V["msg_action"],
        "settings": V["settings"], "mbid": lambda b: b, "host_ip": host_ip, "enabled": True,
        "lookup": lookup, "msg_path": V["msg_path"], "dial": waehlbar})

    if demo or os.environ.get("TELRISE_PHONE_PORT", "") == "0":
        return
    import cisco_web
    eigene = eigene_adresse(host_ip)

    def dienen():
        from waitress import serve
        try:
            serve(NurTelefone(app.wsgi_app, vertraut(host_ip, eigene)), host="0.0.0.0", port=PORT, threads=4,
                  ident="telrise-telefon")
        except OSError as e:
            print(f"Telefondienste: Port {PORT} nicht verfügbar ({e})", flush=True)

    def datei():
        """Ziel für den Dienst „cisco“; der Ordner kann später entstehen (erstes Cisco-Telefon) oder neu sein"""
        while True:
            ordner = Path(cisco_web.cisco_dir())
            ziel, inhalt = ordner / DATEI, f"{eigene}:{PORT}\n"
            try:
                if ordner.is_dir() and (not ziel.is_file() or ziel.read_text() != inhalt):
                    neu = ordner / (DATEI + ".neu")
                    neu.write_text(inhalt)
                    neu.chmod(0o644)
                    neu.replace(ziel)
            except Exception as e:  # noqa: BLE001 – der Faden läuft weiter
                nebenlauf.melden(f"Telefondienste: {DATEI} nicht geschrieben", type(e).__name__)
            time.sleep(60)

    threading.Thread(target=dienen, daemon=True, name="telefondienste").start()
    if eigene:
        threading.Thread(target=datei, daemon=True, name="telefondienste-datei").start()
    print(f"Telefondienste (Cisco): Port {PORT}, Weg über den Dienst cisco", flush=True)
