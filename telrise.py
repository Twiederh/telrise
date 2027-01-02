#!/usr/bin/env python3
"""
telrise.py - Weboberfläche der Telefonanlage Telrise

Startet die Flask-Anwendung der Anlage (Asterisk, Kamailio, rtpengine; anlage_asterisk.py hängt alles Weitere ein).
Einzige Betriebsart ist ANLAGE=asterisk; den Betrieb vor einer Cisco CME gibt es nicht mehr.

Start:
  python3 telrise.py                 -> http://127.0.0.1:8080
  python3 telrise.py --demo          Beispieldaten ohne Asterisk

Anmeldung an der Weboberfläche: Einmal-/eigenes Passwort, OIDC (Pocket ID) oder lokaler Benutzer
TELRISE_WEB_USER / TELRISE_WEB_PASS - siehe auth.py.
"""

from __future__ import annotations
from version import VERSION

import argparse
import os
import tempfile
import threading
from pathlib import Path

from flask import Flask, jsonify, request

import anlage
import anlage_asterisk

BASE = Path(__file__).resolve().parent


class DemoRouter(anlage_asterisk.KeineCme):
    """Kennzeichen für den Demo-Betrieb (--demo, TELRISE_DEMO): create_app(DemoRouter()) nimmt Beispieldaten und einen
    Ordner unter dem temporären Verzeichnis. Der Name stammt aus der Zeit mit CME, viele Tests rufen ihn so auf."""

# --------------------------------------------------------------------------
# Web-App
# --------------------------------------------------------------------------

def _einmal_dir(web_pass: str, demo: bool = False) -> Path | None:
    """Konfigurationsordner für die Anmeldung mit Einmal-/eigenem Passwort: ohne TELRISE_WEB_PASS
    immer (ohne Einmal-Passwort und Hash kommt niemand lokal hinein). Offen nur mit ausdrücklichem TELRISE_ANMELDUNG=offen."""
    if demo or web_pass:
        return None
    if os.environ.get("TELRISE_ANMELDUNG", "").strip().lower() == "offen":
        return None
    return Path(os.environ.get("VM_CONFIG_DIR", "/data/asterisk"))


# Threads je waitress-Server (WEB_PORT und Tunnelport gleich): Jeder Long-Poll /client/v1/events (Mac, Windows, iOS mit
# offener Liste) hält einen Thread bis zu 25 s fest. Mit 16 Threads hing telrise ab etwa 15 offenen Desktop-Apps. Ein
# wartender Thread schläft nur in events_cv.wait_for; 128 reichen für rund 100 Apps. connection_limit (Standard 100) muss
# darüber liegen, sonst nimmt waitress weitere Verbindungen gar nicht erst an.
WAITRESS_THREADS = 128
WAITRESS_VERBINDUNGEN = 1000


def listen_adressen(host: str, port: int) -> str:
    """listen für waitress: <host>:<port>, IPv6 in Klammern"""
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    return f"{host}:{port}"


def tunnel_server(app, host: str, port: int | None = None):
    """Eigener waitress-Server für den Tunnelport (ohne CME). X-Forwarded-* bleiben dort stehen
    (clear_untrusted_proxy_headers=False): standort_proxy.TunnelWeg entfernt sie selbst und glaubt sie nur von der
    Tunneladresse des Rand-Proxys. WEB_PORT läuft weiter mit den Optionen aus auth.waitress_optionen."""
    from waitress.server import create_server
    from standort_proxy import TUNNEL_WEB_PORT
    # über den Rand-Proxy auch /client/v1/ mit Long-Polls der Apps: so viele Threads wie WEB_PORT
    return create_server(app, listen=listen_adressen(host, port or TUNNEL_WEB_PORT), threads=WAITRESS_THREADS,
                         connection_limit=WAITRESS_VERBINDUNGEN, clear_untrusted_proxy_headers=False)


def create_app(router, web_user: str = "", web_pass: str = "") -> Flask:
    app = Flask(__name__, static_folder=None)
    anlage.betrieb()                     # ANLAGE=cme oder Unbekanntes: mit klarer Meldung beenden

    @app.get("/healthz")
    def healthz():
        return "ok"

    from auth import setup_auth
    einmal_dir = _einmal_dir(web_pass, demo=isinstance(router, DemoRouter))
    app.config["AUTH"] = setup_auth(app, BASE, web_user, web_pass, einmal_dir=einmal_dir)

    @app.errorhandler(Exception)
    def on_error(e):
        from werkzeug.exceptions import HTTPException
        if isinstance(e, HTTPException):         # 404, 405, 413 …: mit ihrem Code, nicht als 500
            return jsonify(ok=False, error=e.description or e.name), e.code or 500
        import secrets as _s
        kennung = _s.token_hex(4)
        app.logger.exception("Fehler %s", kennung)
        # Einzelheiten (Pfade, Adressen, Meldungen der Anlage) nur für angemeldete Administratoren, sonst stehen sie
        # allein im Protokoll: /client/, /hooks/ und Anfragen ohne Anmeldung bekommen nur die Kennung
        text = f"Interner Fehler (Kennung {kennung}). Einzelheiten stehen im Protokoll."
        try:
            wer = app.config["AUTH"]["whoami"]()
            if wer and wer.get("admin") and not request.path.startswith(("/client/", "/hooks/")):
                text = f"{type(e).__name__}: {e}"
        except Exception:  # noqa: BLE001 – die Fehlerseite darf nie selbst scheitern
            pass
        return jsonify(ok=False, error=text), 500


    demo = isinstance(router, DemoRouter)

    @app.get("/api/meta")
    def meta():
        return jsonify(anlage=app.config["ANLAGE"].name, tabs=list(app.config["ANLAGE"].tabs), demo=demo, version=VERSION)

    cfgdir = Path(tempfile.gettempdir()) / "telrise-demo-anlage" if demo \
        else Path(os.environ.get("VM_CONFIG_DIR", "/data/asterisk"))
    anlage_asterisk.register(app, router, demo, cfgdir)
    return app


def main():
    ap = argparse.ArgumentParser(description="Weboberfläche der Telefonanlage Telrise")
    ap.add_argument("--listen", default=os.environ.get("TELRISE_LISTEN", "127.0.0.1"),
                    help="Adresse fuer die Weboberflaeche (Standard 127.0.0.1)")
    ap.add_argument("--web-port", type=int, default=int(os.environ.get("TELRISE_WEB_PORT", "8080")))
    ap.add_argument("--demo", action="store_true",
                    default=os.environ.get("TELRISE_DEMO", "").lower() in ("1", "true", "yes"),
                    help="Mit Beispieldaten starten, ohne Asterisk")
    args = ap.parse_args()

    anlage.betrieb()                     # ANLAGE=cme oder Unbekanntes: mit klarer Meldung beenden
    web_user = os.environ.get("TELRISE_WEB_USER", "")
    web_pass = os.environ.get("TELRISE_WEB_PASS", "")
    router = DemoRouter() if args.demo else anlage_asterisk.KeineCme()

    app = create_app(router, web_user, web_pass)
    auth = app.config["AUTH"]
    if auth["enabled"]:
        print("Anmeldung: " + ", ".join(auth["methods"]), flush=True)
    elif args.listen not in ("127.0.0.1", "localhost", "::1"):
        print("Hinweis: Die Oberflaeche ist im Netz erreichbar, aber ohne Login. "
              "Setze OIDC_PROVIDERS oder TELRISE_WEB_USER/TELRISE_WEB_PASS.", flush=True)
    print(f"Oeffne http://{args.listen}:{args.web_port}", flush=True)
    try:
        from waitress import serve
        from auth import waitress_optionen
        # zusätzlich der Tunnelport (koppeln und daten der Standort-Proxys, /client/v1/ vom Rand-Proxy) mit eigenem
        # Server: dort bleiben X-Forwarded-* stehen, TunnelWeg prüft sie selbst
        if not args.demo:
            threading.Thread(target=tunnel_server(app, args.listen).run, name="tunnelport", daemon=True).start()
            if app.config.get("SUPPORT"):         # Support-Zugang durch den Tunnel (support.SupportWeg)
                import support
                threading.Thread(target=support.server(app, args.listen).run, name="supportport", daemon=True).start()
        serve(app, listen=listen_adressen(args.listen, args.web_port), threads=WAITRESS_THREADS,
              connection_limit=WAITRESS_VERBINDUNGEN, **waitress_optionen(auth))
    except ImportError:
        app.run(host=args.listen, port=args.web_port, threaded=True, debug=False)


if __name__ == "__main__":
    main()
