"""Support-Zugang: Ein Administrator drückt „Support“ (Karte „Dienste und Updates“), nennt dem Support die angezeigte
Support-ID, und der bedient diese Anlage dann im Browser über den Support-Server (push-relay/support.py, SUPPORT_URL).

telrise erzeugt Support-ID (6 Ziffern), WireGuard-Schlüssel und Geheimnis, meldet sie über HTTPS an und lässt den Agenten den
Dienst support starten (kamailio/support_tunnel.py, Tunnel nach außen, kein offener Port). Anfragen daraus kommen am eigenen
Port SUPPORT_PORT an (Hülle SupportWeg) und gelten nur mit dem Geheimnis und solange der Zugang offen ist. Unbenutzt endet er
nach 30 min, sonst nach 4 h, jederzeit per Knopf. Das entscheidet die Anlage selbst, nicht der Support-Server.

Der Support hat die Rechte eines Administrators, außer: Kommandozeile des Servers öffnen und Plugins hochladen (gehen nur aus
dem eigenen Netz) sowie einen Support-Zugang öffnen. Seine Änderungen stehen mit Namen im Protokoll von web.

Schaltet er auf dem Support-Server seinen KI-Assistenten frei, liest der über /mcp mit (mcp_web.py, auth.SUPPORT_KI): nur lesend,
ohne Aufnahmen, Voicemails, Faxe und Chats, Geheimes geschwärzt. Der Banner zeigt es, jeder Aufruf steht im Protokoll von web."""
from __future__ import annotations

import base64
import hmac
import ipaddress
import json
import os
import re
import secrets
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import unquote

from flask import jsonify, request

import auth
from dienste import AgentFehler

SUPPORT_PORT = 8094
STANDARD_URL = "https://support.thowiecon.de"
UNBENUTZT_S, DAUER_S = 30 * 60, 4 * 3600          # wie im Support-Server
# eigene Anmeldungen (Apps, Telefone, Webhooks, anderer Server): dort hat der Support nichts zu suchen
NICHT = ("/client/", "/ipphone/", "/hooks/", "/vmrest/", "/mcp", "/auth/")
RE_PUB = re.compile(r"[A-Za-z0-9+/]{43}=")


class SupportFehler(Exception):
    pass


def adresse() -> str:
    """Adresse des Support-Servers; leer = Support ausgeschaltet (SUPPORT_URL=aus)"""
    u = os.environ.get("SUPPORT_URL", "").strip().rstrip("/") or STANDARD_URL
    return u if u.startswith("https://") or os.environ.get("SUPPORT_HTTP_ERLAUBT") == "1" and u.startswith("http://") else ""


class Support:
    def __init__(self, ordner: Path, agent, name=lambda: "", uhr=time.time):
        self.ordner, self.agent, self.name, self.uhr = ordner, agent, name, uhr
        self.datei = ordner / "sitzung.json"
        self.lock = threading.RLock()
        self.s: dict = {}
        try:
            ordner.mkdir(parents=True, exist_ok=True)
            self.s = json.loads(self.datei.read_text("utf-8"))
        except (OSError, ValueError):
            pass
        self.zuletzt = 0.0

    def _merken(self, s: dict) -> None:
        tmp = self.datei.with_suffix(".tmp")
        with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
            json.dump(s, f)
        tmp.replace(self.datei)
        self.s = s

    def offen(self) -> bool:
        s, jetzt = self.s, self.uhr()
        return bool(s) and jetzt < s["bis"] and (s.get("benutzt") or jetzt < s["seit"] + UNBENUTZT_S)

    def _rufen(self, pfad: str, daten: dict) -> dict:
        a = urllib.request.Request(adresse() + "/_support/v1/" + pfad, data=json.dumps(daten).encode(), method="POST",
                                   headers={"Content-Type": "application/json", "User-Agent": "telrise"})
        with urllib.request.urlopen(a, timeout=10) as r:
            d = json.loads(r.read(20000))
        if not isinstance(d, dict):
            raise ValueError("Antwort")
        return d

    def oeffnen(self) -> None:
        from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
        with self.lock:
            if self.offen():
                return
            if not adresse():
                raise SupportFehler("Der Support-Zugang ist auf diesem Server ausgeschaltet.")
            k = X25519PrivateKey.generate()
            pub = base64.b64encode(k.public_key().public_bytes_raw()).decode()
            geheim = secrets.token_urlsafe(32)
            for versuch in range(5):
                code = f"{secrets.randbelow(10 ** 6):06d}"
                try:
                    a = self._rufen("anmelden", {"code": code, "pub": pub, "geheim": geheim, "name": self.name(),
                                                 "version": os.environ.get("IMAGE_TAG", "")})
                    break
                except urllib.error.HTTPError as f:
                    if f.code == 409 and versuch < 4:       # Support-ID gerade vergeben: neu würfeln
                        continue
                    raise SupportFehler("Der Support-Server nimmt gerade keinen Zugang an. Bitte später noch einmal versuchen.") from None
                except (OSError, ValueError) as f:
                    print(f"Support: {adresse()} nicht erreichbar ({type(f).__name__})", flush=True)
                    raise SupportFehler("Der Support-Server ist nicht erreichbar.") from None
            try:
                ok = RE_PUB.fullmatch(a["server_pub"]) and re.fullmatch(r"[A-Za-z0-9.-]+:\d{1,5}", a["endpunkt"]) \
                    and ipaddress.IPv4Address(a["ip"]) and ipaddress.IPv4Address(a["server_ip"]) and re.fullmatch(r"[0-9a-f]{16}", a["id"])
            except (KeyError, TypeError, ValueError):
                ok = False
            if not ok:
                raise SupportFehler("Die Antwort des Support-Servers ist unbrauchbar.")
            jetzt = self.uhr()
            (self.ordner / "status.json").unlink(missing_ok=True)
            self._merken({"id": a["id"], "code": code, "geheim": geheim, "schluessel": base64.b64encode(k.private_bytes_raw()).decode(),
                          "ip": a["ip"], "server_ip": a["server_ip"], "server_pub": a["server_pub"], "endpunkt": a["endpunkt"],
                          "seit": jetzt, "bis": jetzt + DAUER_S, "benutzt": False})
            self.zuletzt = 0.0
            try:
                self.agent.aufruf("PUT", "/support", {"an": True}, zeitlimit=60)
            except AgentFehler:
                self.beenden("Dienst support startet nicht")
                raise
            print("Support: Zugang geöffnet", flush=True)

    def beenden(self, grund: str) -> None:
        """Der Zugang gilt sofort nicht mehr; Dienst und Support-Server räumt ein eigener Faden auf (die Anfrage kann selbst
        durch den Tunnel gekommen sein und soll ihre Antwort noch bekommen)."""
        with self.lock:
            s, self.s = self.s, {}
            self.datei.unlink(missing_ok=True)
        if not s:
            return
        print(f"Support: Zugang beendet ({grund})", flush=True)

        def aufraeumen():
            time.sleep(1)
            try:
                self._rufen("abmelden", {"id": s["id"], "geheim": s["geheim"]})
            except (OSError, ValueError):
                pass                        # dort endet er von selbst
            try:
                with self.lock:             # nicht einen inzwischen neu geöffneten Zugang treffen
                    if not self.s:
                        self.agent.aufruf("PUT", "/support", {"an": False}, zeitlimit=60)
            except AgentFehler as f:
                print(f"Support: Dienst support nicht entfernt ({f.text})", flush=True)
        threading.Thread(target=aufraeumen, name="support-ende", daemon=True).start()

    def takt(self) -> None:
        if self.s and not self.offen():
            self.beenden("Zeit abgelaufen")

    def anfrage(self, geheim: str, name: str, methode: str, pfad: str, ki: bool = False) -> bool:
        """Anfrage aus dem Tunnel: gilt das Geheimnis?"""
        s = self.s
        if not self.offen() or not hmac.compare_digest(str(s["geheim"]).encode(), geheim.encode("utf-8", "replace")):
            return False
        self.zuletzt = self.uhr()
        if not s.get("benutzt"):
            with self.lock:
                if self.s is s:
                    self._merken({**s, "benutzt": True, "wer": name})
            print(f"Support: {name} ist verbunden", flush=True)
        if ki:                              # was er liest, protokolliert mcp_web.py
            if not s.get("ki"):
                with self.lock:
                    if self.s.get("id") == s["id"]:
                        self._merken({**self.s, "ki": True})
        elif methode not in ("GET", "HEAD", "OPTIONS"):
            print(f"Support: {name}: {methode} {pfad}", flush=True)
        return True

    def stand(self) -> dict:
        s = self.s
        aus = {"moeglich": bool(adresse()), "offen": self.offen()}
        if not aus["offen"]:
            return aus
        try:
            t = json.loads((self.ordner / "status.json").read_text("utf-8"))
            t = t if t.get("id") == s["id"] else {}
        except (OSError, ValueError, AttributeError):
            t = {}
        frisch = self.uhr() - float(t.get("zeit") or 0) < 30
        return {**aus, "code": s["code"], "seit": s["seit"], "bis": s["bis"] if s.get("benutzt") else s["seit"] + UNBENUTZT_S,
                "tunnel": bool(frisch and self.uhr() - float(t.get("handshake") or 0) < 180), "fehler": str(t.get("fehler") or ""),
                "server": adresse().split("//")[-1], "endpunkt": s["endpunkt"], "wer": s.get("wer", ""), "ki": bool(s.get("ki")),
                "verbunden": self.uhr() - self.zuletzt < 60}


class SupportWeg:
    """WSGI-Hülle ganz außen: Anfragen an SUPPORT_PORT (Dienst support, aus dem Tunnel) nur mit gültigem Geheimnis, sonst 404.
    Sie zählen als Aufruf aus dem eigenen Netz (HOST_IP) und tragen auth.SUPPORT; Adresse und Name der Anlage kommen nicht aus
    dem Browser des Supports, damit erzeugte Links stimmen."""

    def __init__(self, wsgi_app, support: Support, port: int = SUPPORT_PORT):
        self.app, self.support, self.port = wsgi_app, support, str(port)

    def __call__(self, environ, start_response):
        environ.pop(auth.SUPPORT, None)
        environ.pop(auth.SUPPORT_KI, None)
        if str(environ.get("SERVER_PORT", "")) != self.port:
            return self.app(environ, start_response)
        pfad = environ.get("PATH_INFO", "")
        name = re.sub(r"[^\w .,-]", "", unquote(environ.pop("HTTP_X_TELRISE_SUPPORT_NAME", "")))[:80] or "Support"
        geheim = environ.pop("HTTP_X_TELRISE_SUPPORT", "")
        ki = environ.pop("HTTP_X_TELRISE_SUPPORT_KI", "") == "1" and pfad == "/mcp"
        if environ.get("SCRIPT_NAME") or pfad.startswith(NICHT) and not ki \
                or not self.support.anfrage(geheim, name, environ.get("REQUEST_METHOD", ""), pfad, ki):
            start_response("404 Not Found", [("Content-Type", "text/plain")])
            return [b"404"]
        for k in [k for k in environ if k.startswith("HTTP_X_FORWARDED_") or k in ("HTTP_FORWARDED", "HTTP_AUTHORIZATION")]:
            del environ[k]
        host, web = os.environ.get("HOST_IP", "").strip(), os.environ.get("WEB_PORT", "").strip() or "8080"
        environ.update({auth.SUPPORT: name, "SERVER_PORT": web})
        if ki:
            environ[auth.SUPPORT_KI] = "1"
        if host:
            environ.update({"REMOTE_ADDR": host, "HTTP_HOST": f"{host}:{web}"})
        return self.app(environ, start_response)


def server(app, host: str):
    from waitress.server import create_server
    return create_server(app, listen=f"{host}:{SUPPORT_PORT}", threads=16, clear_untrusted_proxy_headers=True)


def register(app, agent, name) -> None:
    """Routen; nur in der Installation (mit Agent). Unter /api/dienste/, damit es auch am Server in Bereitschaft geht."""
    sup = Support(Path(os.environ.get("PHONEAPP_DATA_DIR", "/data/push")) / "support", agent, name)
    app.config["SUPPORT"] = sup
    app.wsgi_app = SupportWeg(app.wsgi_app, sup)

    def takt():
        while True:
            time.sleep(20)
            try:
                sup.takt()
            except Exception as f:  # noqa: BLE001 – im nächsten Takt erneut
                print(f"Support: {type(f).__name__}: {f}", flush=True)
    threading.Thread(target=takt, name="support", daemon=True).start()

    def antwort():
        return jsonify(ok=True, support=sup.stand()), 200, {"Cache-Control": "no-store"}

    @app.get("/api/dienste/support")
    def support_stand():
        return antwort()

    @app.post("/api/dienste/support")
    def support_oeffnen():
        if request.environ.get(auth.SUPPORT) or request.environ.get(auth.MCP):
            return jsonify(ok=False, error="Einen Support-Zugang öffnet nur die Anlage selbst."), 403
        try:
            sup.oeffnen()
        except SupportFehler as f:
            return jsonify(ok=False, error=str(f)), 502
        except AgentFehler as f:
            return jsonify(ok=False, error=f.text), f.status
        return antwort()

    @app.delete("/api/dienste/support")
    def support_beenden():
        sup.beenden("vom Support" if request.environ.get(auth.SUPPORT) else "in der Anlage")
        return antwort()
