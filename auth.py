"""
auth.py - Anmeldung fuer telrise

Unterstuetzt
  * OIDC / OAuth2 mit beliebig vielen Anbietern gleichzeitig (z.B. Authentik und Pocket-ID)
  * einen lokalen Benutzer (TELRISE_WEB_USER / TELRISE_WEB_PASS) als Notzugang

Konfiguration ueber Umgebungsvariablen:

  OIDC_PROVIDERS=authentik,pocketid            Liste der Anbieter (Namen frei waehlbar)
  OIDC_<NAME>_ISSUER=https://...               Issuer-URL (ohne /.well-known/...)
  OIDC_<NAME>_CLIENT_ID=...
  OIDC_<NAME>_CLIENT_SECRET=...                leer lassen bei "public client" (dann nur PKCE)
  OIDC_<NAME>_LABEL=Authentik                  Text auf dem Login-Knopf (optional)
  OIDC_<NAME>_SCOPES=openid email profile      Scopes (optional, z.B. "... groups" fuer Pocket-ID)

  OIDC_ALLOWED_GROUPS=telrise-admins               Nur Mitglieder dieser Gruppen (optional, kommagetrennt)
  OIDC_ALLOWED_USERS=admin@example.de         Nur diese Benutzer/E-Mails (optional, kommagetrennt)
  TELRISE_ADMIN_GROUPS=telrise-admins                  Mitglieder dieser Gruppen sind Administratoren (Standard telrise-admins,
                                               "*" = alle). Alle anderen sehen nur die Benutzerseite (/me).
                                               Der lokale Benutzer ist immer Administrator.

  TELRISE_PUBLIC_URL=https://telrise.example.de        Oeffentliche URL (fuer die Redirect-URI hinter Traefik)
  TELRISE_SECRET_KEY=...                           Schluessel fuer die Session-Cookies (sonst zufaellig)
  TELRISE_SESSION_HOURS=12                         Wie lange eine Anmeldung höchstens gilt (ab der Anmeldung, nicht ab der letzten Anfrage)
  TELRISE_SESSION_LEERLAUF=2                       Stunden ohne Anfrage, nach denen sie endet
  TELRISE_OIDC_SESSION_HOURS=8                     dasselbe für Anmeldungen über OIDC/Pocket ID (die Rolle kommt nur bei der Anmeldung)
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import re
import secrets
import time
from datetime import timedelta
from pathlib import Path
from urllib.parse import quote, urlsplit

from flask import Flask, jsonify, redirect, request, send_from_directory, session

import sprachen

# /ipphone/: XML-Dienste fuer die Telefone; nur ueber den eigenen Telefon-Port erreichbar (vvm.py prueft das)
# /client/: Schnittstelle fuer Telrise Softphone (eigene Anmeldung mit App-Schluessel, phoneapp.py)
OPEN_PATHS = ("/login", "/healthz", "/api/auth/info", "/auth/", "/ipphone/", "/client/", "/hooks/", "/mcp",
              "/vmrest/")   # /hooks/, /mcp: eigener Schlüssel; /vmrest/: Zugangsdaten von Jabber (jabber_voicemail.py)

MAX_OFFEN = 1024 * 1024     # Bytes je Anfrage an OPEN_PATHS


def https_adresse() -> str:
    """Adresse der Weboberfläche ohne CME, unter der Pocket ID zurückspringt: die eingestellte „Öffentliche Adresse“, sonst der
    Name aus dem Zertifikat (SIP_GW_NAME ist erst damit gesetzt). Pocket ID nimmt nur https mit einem Namen, keine IP-Adresse"""
    fest = os.environ.get("TELRISE_PUBLIC_URL", "").strip().rstrip("/")
    name = os.environ.get("SIP_GW_NAME", "").strip().lower()
    return fest or (f"https://{name}" if name else "")


def _b(w) -> bytes:
    """Für compare_digest: Umlaute gehen nur als Bytes (als Text gibt es einen TypeError)"""
    return str("" if w is None else w).encode("utf-8", "surrogatepass")


def _privat(ip) -> bool:
    try:
        return ipaddress.ip_address(ip or "").is_private
    except ValueError:
        return False


def _split(value: str) -> list[str]:
    return [v.strip() for v in (value or "").split(",") if v.strip()]


def load_providers() -> list[dict]:
    providers = []
    for name in _split(os.environ.get("OIDC_PROVIDERS", "")):
        key = name.upper().replace("-", "_")
        issuer = os.environ.get(f"OIDC_{key}_ISSUER", "").strip().rstrip("/")
        client_id = os.environ.get(f"OIDC_{key}_CLIENT_ID", "").strip()
        if not issuer or not client_id:
            print(f"Warnung: OIDC-Anbieter '{name}' unvollstaendig (ISSUER und CLIENT_ID noetig), "
                  "wird uebersprungen.", flush=True)
            continue
        metadata = issuer if "/.well-known/" in issuer else issuer + "/.well-known/openid-configuration"
        providers.append({
            "name": name.lower(),
            "label": os.environ.get(f"OIDC_{key}_LABEL", "").strip() or name.capitalize(),
            "metadata_url": metadata,
            "client_id": client_id,
            "client_secret": os.environ.get(f"OIDC_{key}_CLIENT_SECRET", "").strip(),
            "scopes": os.environ.get(f"OIDC_{key}_SCOPES", "").strip() or "openid email profile",
        })
    return providers


EINMAL_DATEI = "einmal-passwort"
LINK_DATEI = "einrichtungslink.json"       # Einrichtungslink: {"hash": sha256 des Codes, "bis": Zeit}
LINK_GILT = 24 * 3600                      # s
PASSWORT_MIN = 10
_SCRYPT = dict(n=2**14, r=8, p=1)


def passwort_hash(pw: str) -> str:
    """scrypt-Hash im Format scrypt$<Salz-hex>$<Hash-hex> (16 Byte Salz)"""
    salz = os.urandom(16)
    h = hashlib.scrypt(pw.encode("utf-8"), salt=salz, **_SCRYPT)
    return f"scrypt${salz.hex()}${h.hex()}"


def link_erzeugen(cfgdir: Path) -> str:
    """Neuer Code für den Einrichtungslink, ersetzt den vorigen. Leer, wenn es schon ein eigenes Passwort gibt.
    Der Code gilt wie das Einmal-Passwort, bis ein eigenes Passwort gesetzt ist, höchstens LINK_GILT."""
    from db import open_db
    if open_db(cfgdir).get("anmeldung", {}).get("hash"):
        return ""
    code = secrets.token_urlsafe(24)
    tmp = cfgdir / f".{LINK_DATEI}.neu"
    tmp.unlink(missing_ok=True)
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as f:
        json.dump({"hash": hashlib.sha256(code.encode()).hexdigest(), "bis": int(time.time()) + LINK_GILT}, f)
    tmp.replace(cfgdir / LINK_DATEI)
    return code


def link_pruefen(cfgdir: Path, code: str) -> bool:
    try:
        d = json.loads((cfgdir / LINK_DATEI).read_text(encoding="utf-8"))
        return time.time() < d["bis"] and secrets.compare_digest(hashlib.sha256(_b(code)).hexdigest(), str(d["hash"]))
    except (OSError, ValueError, KeyError, TypeError):
        return False


def link_adresse(code: str) -> str:
    """Bei einer öffentlichen Adresse geht die Verwaltung nur durch den SSH-Tunnel, den install.sh nennt"""
    host = os.environ.get("HOST_IP", "").strip()
    try:
        ip = ipaddress.ip_address(host)
        tunnel = not (ip.is_private or ip in ipaddress.ip_network("100.64.0.0/10"))
    except ValueError:
        tunnel = True
    port = os.environ.get("WEB_PORT", "").strip() or "8080"
    return f"http://{'localhost:8080' if tunnel else f'{host}:{port}'}/login#einrichten={code}"


def passwort_pruefen(pw: str, h: str) -> bool:
    try:
        art, salz, soll = h.split("$")
        if art != "scrypt":
            return False
        ist = hashlib.scrypt(pw.encode("utf-8"), salt=bytes.fromhex(salz), **_SCRYPT)
        return secrets.compare_digest(ist, bytes.fromhex(soll))
    except (ValueError, TypeError, AttributeError):
        return False


def client_ip(req) -> str:
    """Adresse des Aufrufers. Im Einmal-/Eigen-Modus ist X-Forwarded-For nur von Traefik übernommen (_NurVonTraefik)."""
    return str(req.remote_addr or "")


UEBER_TRAEFIK = "cme.ueber_traefik"
# Anfrage von draußen über Traefik am Rand-Proxy und den Tunnel: standort_proxy.TunnelWeg hat REMOTE_ADDR und Schema
# schon aus X-Forwarded-* gesetzt und UEBER_TRAEFIK gesetzt (nur die Hülle setzt dieses Merkmal)
UEBER_RAND = "cme.ueber_rand"
# Aufruf der Schnittstelle durch ein Werkzeug des MCP-Servers (mcp_web.py setzt es nach Prüfung des Schlüssels)
MCP = "telrise.mcp"
# Anfrage des Supports durch den Tunnel (support.SupportWeg setzt es nach Prüfung des Geheimnisses): Name des Supporters
SUPPORT = "telrise.support"
# … und zwar sein KI-Assistent über den MCP-Server des Support-Servers: nur /mcp, nur lesend (mcp_web.py)
SUPPORT_KI = "telrise.support_ki"


# Die Oberfläche hat Skripte und Handler in den Seiten (index.html, anlage.html, login.html, onclick in anlage.js und
# rand.js), deshalb 'unsafe-inline'. Bilder und Ton auch als data:/blob: (QR-Code, Hörproben, Aufnahmen). Der Tab Proxy lädt
# die Stack-Datei der eigenen Version bei GitHub.
SEITEN_CSP = ("default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
              "img-src 'self' data: blob:; media-src 'self' data: blob:; font-src 'self' data:; "
              "connect-src 'self' https://raw.githubusercontent.com; worker-src 'self' blob:; object-src 'none'; "
              "base-uri 'self'; frame-ancestors 'none'")
SITZUNG_LEERLAUF = 2.0        # Stunden ohne Anfrage, dann endet die Sitzung (TELRISE_SESSION_LEERLAUF)
SITZUNG_OIDC = 8.0            # Stunden: Anmeldung über OIDC/Pocket ID (TELRISE_OIDC_SESSION_HOURS); die Rolle stammt von dort
WIDERRUF_DATEI = "sitzungen-widerrufen.json"
BASIC_FEHLER, BASIC_FENSTER, BASIC_SPERRE = 10, 600, 900    # Basic-Auth: Fehlversuche je Adresse, in Sekunden, Sperre


class _Widerruf:
    """Abgemeldete Sitzungen (Kennung -> Ende ihrer Gültigkeit). Die Datei übersteht einen Neustart; ist sie nicht
    schreibbar, gilt die Liste nur im Speicher."""

    def __init__(self, datei: Path | None):
        import threading
        self.datei, self.sperre, self.liste = datei, threading.Lock(), {}
        try:
            roh = json.loads(datei.read_text(encoding="utf-8")) if datei else {}
            self.liste = {str(k): float(v) for k, v in roh.items()} if isinstance(roh, dict) else {}
        except (OSError, ValueError, TypeError):
            pass

    def eintragen(self, sid: str, bis: float) -> None:
        if not sid:
            return
        with self.sperre:
            jetzt = time.time()
            self.liste = {k: v for k, v in self.liste.items() if v > jetzt}
            self.liste[sid] = bis
            if self.datei:
                try:
                    tmp = self.datei.with_name(self.datei.name + ".neu")
                    tmp.write_text(json.dumps(self.liste), encoding="utf-8")
                    os.chmod(tmp, 0o600)
                    os.replace(tmp, self.datei)
                except OSError:
                    pass

    def drin(self, sid: str) -> bool:
        return bool(sid) and sid in self.liste


class _Bremse:
    """Fehlversuche je Adresse im Speicher: nach BASIC_FEHLER in BASIC_FENSTER Sekunden BASIC_SPERRE Sekunden gesperrt"""

    def __init__(self):
        import threading
        self.sperre, self.fehler, self.bis = threading.Lock(), {}, {}

    def gesperrt(self, ip: str) -> int:
        """Sekunden, die die Sperre noch dauert (0 = keine)"""
        with self.sperre:
            rest = self.bis.get(ip, 0) - time.time()
            if rest <= 0:
                self.bis.pop(ip, None)
            return max(0, int(rest) + 1) if rest > 0 else 0

    def fehlversuch(self, ip: str) -> None:
        with self.sperre:
            jetzt = time.time()
            if len(self.fehler) > 5000:          # viele Adressen: Abgelaufenes wegräumen
                self.fehler = {k: v for k, v in self.fehler.items() if v and jetzt - v[-1] < BASIC_FENSTER}
            zeiten = [t for t in self.fehler.get(ip, []) if jetzt - t < BASIC_FENSTER] + [jetzt]
            self.fehler[ip] = zeiten
            if len(zeiten) >= BASIC_FEHLER:
                self.bis[ip] = jetzt + BASIC_SPERRE
                self.fehler.pop(ip, None)
                print(f"Anmeldung: {BASIC_FEHLER} Fehlversuche von {ip}, {BASIC_SPERRE // 60} min gesperrt", flush=True)


def _sitzung_https():
    """Sitzungs-Cookie mit Secure, wenn die Anfrage über HTTPS kam (Traefik, X-Forwarded-Proto); im LAN über
    WEB_PORT (HTTP) ohne. Flask setzt das Cookie erst nach den after_request-Funktionen, deshalb hier."""
    from flask.sessions import SecureCookieSessionInterface

    class Sitzung(SecureCookieSessionInterface):
        def get_cookie_secure(self, app):
            return bool(app.config["SESSION_COOKIE_SECURE"]) or request.is_secure
    return Sitzung()


class _NurVonTraefik:
    """ProxyFix nur für Anfragen von TRAEFIK_IP; alle anderen behalten REMOTE_ADDR, X-Forwarded-* wirkt dann nicht.
    Anfragen von Traefik tragen im environ UEBER_TRAEFIK = True."""

    def __init__(self, wsgi_app, traefik_ip: str):
        from werkzeug.middleware.proxy_fix import ProxyFix
        self.roh = wsgi_app
        self.fix = ProxyFix(wsgi_app, x_for=1, x_proto=1, x_host=1, x_port=1)
        self.ip = traefik_ip

    def __call__(self, environ, start_response):
        if environ.get(UEBER_RAND) is True:
            environ[UEBER_TRAEFIK] = True
            return self.roh(environ, start_response)
        environ.pop(UEBER_TRAEFIK, None)
        if self.ip and environ.get("REMOTE_ADDR") == self.ip:
            environ[UEBER_TRAEFIK] = True
            return self.fix(environ, start_response)
        return self.roh(environ, start_response)


class _PocketId:
    """Anmeldung über Pocket ID mit den Einstellungen aus der Datenbank; Änderungen wirken ohne Neustart.
    Die Sitzung trägt oidc (Stand der Einstellungen) und sub, whoami() gibt beides nie weiter."""

    def __init__(self, app: Flask, cfgdir: Path):
        self.app, self.cfgdir = app, cfgdir
        self._client = self._fuer = None

    @property
    def e(self):
        import anmeldung
        return anmeldung.Einstellungen(self.cfgdir)

    def anbieter(self) -> list[dict]:
        o = self.e.oidc()
        return [{"name": "oidc", "label": o["label"]}] if o["an"] else []

    def client(self, o: dict):
        secret = self.e.oidc_secret()
        if o["secret_gesetzt"] and not secret:
            raise RuntimeError("Client-Secret nicht lesbar")
        fuer = (o["issuer"], o["client_id"], secret)
        if self._fuer != fuer:
            from authlib.integrations.flask_client import OAuth
            kwargs = {"scope": "openid profile email groups", "code_challenge_method": "S256", "default_timeout": 10}
            if not secret:
                kwargs["token_endpoint_auth_method"] = "none"
            self._client = OAuth(self.app).register(
                name="oidc", client_id=o["client_id"], client_secret=secret or None,
                server_metadata_url=f"{o['issuer']}/.well-known/openid-configuration", client_kwargs=kwargs)
            self._fuer = fuer
        return self._client

    def grund(self, u: dict) -> str:
        """Warum die laufende Sitzung nicht mehr gilt, sonst "" (bei jeder Anfrage)"""
        e = self.e
        o = e.oidc()
        if not o["an"] or not o["stand"] or u.get("oidc") != o["stand"]:
            return "Die Anmeldung ist abgelaufen."
        import portal
        return e.zulassung(portal.laden(e.db), u.get("email", ""), o["issuer"], u.get("sub", ""), laufend=True)

    def start(self, aussen: bool, weiter: str):
        if aussen:
            return redirect("/login?error=" + quote("Von außen geht die Anmeldung nur mit Passwort und Code."))
        # Mit einer öffentlichen HTTPS-Adresse läuft die Anmeldung nur dort: Pocket ID lehnt http als Rücksprung ab, und
        # das Sitzungs-Cookie gilt nur für den Namen, unter dem sie begann.
        fest = https_adresse()
        if fest.startswith("https://") and request.host.lower() != urlsplit(fest).netloc.lower():
            return redirect(f"{fest}/auth/login/oidc?next=" + quote(weiter))
        o = self.e.oidc()
        session["next"] = weiter
        try:
            # die Adresse, unter der der Browser hier ist: nur dort liegt nach der Rückkehr das Sitzungs-Cookie
            return self.client(o).authorize_redirect(request.host_url.rstrip("/") + "/auth/callback/oidc")
        except Exception as f:  # noqa: BLE001 – die Anmeldeseite mit admin bleibt nutzbar
            print(f"Pocket ID nicht erreichbar: {type(f).__name__}", flush=True)
            return redirect("/login?error=" + quote(f"{o['label']} ist nicht erreichbar."))

    def zurueck(self, aussen: bool) -> tuple[str, dict]:
        """(Fehler, Benutzer der Sitzung) nach der Rückkehr von Pocket ID"""
        import anmeldung
        import portal
        if aussen:
            return "Von außen geht die Anmeldung nur mit Passwort und Code.", {}
        e = self.e
        o = e.oidc()
        try:
            client = self.client(o)
            token = client.authorize_access_token()
            info = dict(token.get("userinfo") or {})
            if not info.get("sub"):
                raise ValueError("ohne ID-Token")
            if not info.get("email") or "groups" not in info:
                mehr = dict(client.userinfo(token=token))
                if mehr.get("sub") != info["sub"]:
                    raise ValueError("userinfo gehört zu einem anderen Konto")
                info = {**mehr, **info}
        except Exception as f:  # noqa: BLE001 – Antwort des Anbieters unbrauchbar, abgelaufen oder abgebrochen
            print(f"Anmeldung über Pocket ID gescheitert: {type(f).__name__}", flush=True)
            return f"Die Anmeldung über {o['label']} ist gescheitert. Bitte noch einmal versuchen.", {}

        mail, sub = str(info.get("email") or "").strip().lower(), str(info["sub"])
        if not anmeldung.RE_MAIL.fullmatch(mail):
            return f"{o['label']} liefert keine E-Mail-Adresse zu diesem Konto.", {}
        g = info.get("groups") or []
        gruppen = {str(x).lower() for x in ([g] if isinstance(g, str) else g)}
        if o["gruppe"] and not e.ad_aktiv() and o["gruppe"].lower() not in gruppen:
            return "Dieses Konto gehört nicht zur erlaubten Gruppe.", {}
        if info.get("email_verified") is False:
            print("Pocket ID: Anmeldung mit einer nicht bestätigten E-Mail-Adresse", flush=True)
        bindung = {"issuer": o["issuer"], "sub": sub}
        with portal.LOCK:
            d = portal.laden(e.db)
            fehler = e.zulassung(d, mail, o["issuer"], sub)
            if fehler:
                return fehler, {}
            u = d["users"].setdefault(mail, {"numbers": []})
            if u.get("sub") != bindung:
                if info.get("email_verified") is False:
                    # sonst übernähme jemand mit einer fremden, unbestätigten Adresse deren noch nie angemeldeten Benutzer
                    return f"Die E-Mail-Adresse ist in {o['label']} nicht bestätigt.", {}
                if any(v.get("sub") == bindung for v in d["users"].values()):
                    return ("Dieses Konto ist schon mit einem anderen Benutzer der Anlage verbunden. "
                            "Der Administrator kann die Bindung lösen."), {}
                u["sub"] = bindung
                e.db.put("telrise-users", d)
        return "", {"name": str(info.get("name") or info.get("preferred_username") or mail), "email": mail,
                    "provider": o["label"], "ts": int(time.time()), "oidc": o["stand"], "sub": sub,
                    "admin": bool(o["admin_gruppe"]) and o["admin_gruppe"].lower() in gruppen,
                    "verwalter": bool(o.get("verwalter_gruppe")) and o["verwalter_gruppe"].lower() in gruppen}


def waitress_optionen(auth: dict) -> dict:
    """Optionen für waitress.serve. waitress (ab 2.0) verwirft X-Forwarded-* von sich aus; im Einmal-/Eigen-Modus
    (Installation hinter Traefik) muss die Adresse des Aufrufers aber ankommen, über sie entscheidet _NurVonTraefik
    (nur von TRAEFIK_IP). Mit TELRISE_WEB_PASS oder OIDC bleibt alles wie bisher."""
    return {"clear_untrusted_proxy_headers": False} if auth.get("einmal") else {}


def setup_auth(app: Flask, base_dir: Path, web_user: str = "", web_pass: str = "",
               einmal_dir: Path | None = None) -> dict:
    """Richtet die Anmeldung ein. Gibt eine kurze Beschreibung der aktiven Verfahren zurueck.

    einmal_dir (Konfigurationsordner von telrise, nur ohne web_pass): Anmeldung mit Einmal-Passwort aus der Datei
    einmal-passwort, danach mit eigenem Passwort (Hash im Dokument "anmeldung"). Ohne beides kommt niemand lokal hinein."""
    from werkzeug.middleware.proxy_fix import ProxyFix

    einmal = einmal_dir is not None and not web_pass
    if einmal:
        einmal_dir = Path(einmal_dir)
        web_user = web_user or "admin"

    @app.after_request
    def schutz_kopfzeilen(antwort):
        """Schutz-Kopfzeilen von telrise selbst (nicht nur von Traefik: http://HOST_IP:8080 und der CME-Stack gehen daran
        vorbei). Als erste after_request-Funktion angemeldet, läuft sie zuletzt: Eine Antwort mit eigener CSP (Outlook-Seite,
        Webinar, Anmeldeseite für Jabber) behält sie. Telefone (/ipphone/, /vmrest/) bekommen nichts davon."""
        pfad = request.path
        if pfad.startswith(("/ipphone/", "/vmrest/")):
            return antwort
        k = antwort.headers
        k.setdefault("X-Content-Type-Options", "nosniff")
        k.setdefault("Referrer-Policy", "same-origin")
        eigene = k.get("Content-Security-Policy", "")
        # nur Seiten (HTML, SVG): Dort laufen Skripte. PDF, Ton und Dateien zum Herunterladen bleiben, wie sie sind
        if not eigene and antwort.mimetype in ("text/html", "image/svg+xml") and not pfad.startswith(("/client/", "/hooks/", "/mcp")):
            k["Content-Security-Policy"] = SEITEN_CSP
        if "frame-ancestors" not in eigene:
            k.setdefault("X-Frame-Options", "DENY")
        return antwort

    providers = load_providers()
    allowed_groups = {g.lower() for g in _split(os.environ.get("OIDC_ALLOWED_GROUPS", ""))}
    allowed_users = {u.lower() for u in _split(os.environ.get("OIDC_ALLOWED_USERS", ""))}
    admin_groups = {g.lower() for g in _split(os.environ.get("TELRISE_ADMIN_GROUPS") or os.environ.get("CME_ADMIN_GROUPS") or "telrise-admins,cme-admins")}
    public_url = os.environ.get("TELRISE_PUBLIC_URL", "").strip().rstrip("/")
    enabled = bool(providers or web_user)   # im Einmal-Modus ist web_user schon gesetzt

    secret_key = os.environ.get("TELRISE_SECRET_KEY", "").strip()
    if not secret_key:
        secret_key = secrets.token_hex(32)
        if enabled:
            print("Hinweis: TELRISE_SECRET_KEY nicht gesetzt - nach einem Neustart muss man sich "
                  "neu anmelden.", flush=True)
    app.secret_key = secret_key
    app.config.update(
        SESSION_COOKIE_NAME="telrise_session",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        # Installation (einmal): Secure je Anfrage (_sitzung_https); eine https-TELRISE_PUBLIC_URL darf den LAN-Weg
        # über http://HOST_IP:WEB_PORT nicht aussperren (der Browser verwirft ein Secure-Cookie über HTTP)
        SESSION_COOKIE_SECURE=(public_url.startswith("https://") and not einmal)
        or os.environ.get("TELRISE_COOKIE_SECURE", "").lower() in ("1", "true", "yes"),
        PERMANENT_SESSION_LIFETIME=timedelta(hours=float(os.environ.get("TELRISE_SESSION_HOURS", "12"))),
    )
    if einmal:
        # Installation: X-Forwarded-* nur von Traefik (TRAEFIK_IP), sonst gilt REMOTE_ADDR
        app.wsgi_app = _NurVonTraefik(app.wsgi_app, os.environ.get("TRAEFIK_IP", "").strip())
        app.session_interface = _sitzung_https()
    else:
        # Hinter Traefik: Schema und Host aus X-Forwarded-* uebernehmen
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_port=1)

    sitzung_s = float(os.environ.get("TELRISE_SESSION_HOURS", "12")) * 3600
    leerlauf_s = float(os.environ.get("TELRISE_SESSION_LEERLAUF", "") or SITZUNG_LEERLAUF) * 3600
    oidc_s = min(sitzung_s, float(os.environ.get("TELRISE_OIDC_SESSION_HOURS", "") or SITZUNG_OIDC) * 3600)
    widerruf = _Widerruf((einmal_dir if einmal else Path(os.environ.get("VM_CONFIG_DIR", "/data/asterisk"))) / WIDERRUF_DATEI)
    bremse = _Bremse()

    def sitzung_dauer(u: dict) -> float:
        """Absolutes Ende nach der Anmeldung: über OIDC kürzer, weil die Rolle (Gruppe) von dort nur bei der Anmeldung kommt"""
        return oidc_s if "oidc" in u or (u.get("provider") != "lokal" and "ad" not in u) else sitzung_s

    def sitzung_beginnen(u: dict) -> None:
        jetzt = int(time.time())
        session.clear()
        session.permanent = True
        session["user"] = {**u, "ts": jetzt, "zuletzt": jetzt, "sid": secrets.token_hex(8)}

    def sitzung_gilt(u: dict) -> bool:
        """Absolutes Ende, Leerlauf und Abmelden (Widerruf). Merkt die Benutzung höchstens einmal je Minute."""
        jetzt = time.time()
        try:
            ts, zuletzt = float(u.get("ts") or 0), float(u.get("zuletzt") or jetzt)
        except (TypeError, ValueError):
            return False
        if jetzt - ts > sitzung_dauer(u) or jetzt - zuletzt > leerlauf_s or widerruf.drin(str(u.get("sid") or "")):
            return False
        if jetzt - zuletzt > 60 or "zuletzt" not in u:
            u["zuletzt"] = int(jetzt)
            session.modified = True
        return True

    oauth = None
    if providers:
        from authlib.integrations.flask_client import OAuth
        oauth = OAuth(app)
        for p in providers:
            kwargs = {"scope": p["scopes"], "code_challenge_method": "S256"}
            if not p["client_secret"]:
                kwargs["token_endpoint_auth_method"] = "none"
            oauth.register(
                name=p["name"],
                client_id=p["client_id"],
                client_secret=p["client_secret"] or None,
                server_metadata_url=p["metadata_url"],
                client_kwargs=kwargs,
            )

    # Installation ohne CME: Pocket ID nach den Einstellungen im Tab Anmeldung (anmeldung.py)
    pocketid = _PocketId(app, einmal_dir) if einmal else None
    _ad: list = []

    def ad():
        """Anmeldung mit dem AD-Kennwort (ad_anmeldung.py), None ohne die Anmeldung der Installation"""
        if einmal and not _ad:
            import ad_anmeldung
            import anmeldung
            _ad.append(ad_anmeldung.AdAnmeldung(anmeldung.Einstellungen(einmal_dir)))
        return _ad[0] if _ad else None

    def windows():
        """Anmeldung mit der Windows-Sitzung (windows_anmeldung.py)"""
        import windows_anmeldung
        return windows_anmeldung.WindowsAnmeldung(ad().e, ad())

    def von_aussen() -> bool:
        import zugriff
        return einmal and not request.environ.get(SUPPORT) and zugriff.oeffentlich(client_ip(request))

    def ueber_https() -> bool:
        """Kam die Anfrage über Traefik mit HTTPS? Von außen gilt nur das (nie direkt an WEB_PORT, nie HTTP)."""
        return bool(request.environ.get(UEBER_TRAEFIK)) and request.scheme == "https"

    def pause() -> None:
        if einmal:
            import zugriff
            zugriff.pause()
        else:
            time.sleep(1.0)

    def current_user() -> dict | None:
        if m := request.environ.get(MCP):
            # ein Schlüssel hat die Stufe dessen, der ihn angelegt hat (mcp_web.py)
            return {"name": f"MCP {m['name']}", "email": "", "provider": "mcp", "admin": m.get("rolle") != "verwalter",
                    "verwalter": m.get("rolle") == "verwalter"}
        if name := request.environ.get(SUPPORT):
            return {"name": name, "email": "", "provider": "support", "admin": True}
        u = session.get("user")
        if u and not sitzung_gilt(u):
            return None
        if u and von_aussen():
            # von einer öffentlichen Adresse gilt nur eine Sitzung, die dort mit zweitem Faktor entstand
            import zugriff
            if not zugriff.extern_an(einmal_dir) or not u.get("zwei") \
                    or u.get("totp_gen") != zugriff.totp_gen(einmal_dir):
                return None
        if u and einmal and u.get("provider") == "lokal" and "oidc" not in u and "pw_gen" in u:
            import zugriff
            if u["pw_gen"] != zugriff.pw_gen(einmal_dir):
                return None             # das Passwort wurde seitdem geändert
        if u and "oidc" in u and (not pocketid or pocketid.grund(u)):
            return None
        if u and "ad" in u:
            return ad().aufloesen(u) if ad() and (not u.get("windows") or windows().an()) else None
        if u and "oidc" in u and ad().entscheidet():
            u = {**u, "admin": ad().rolle(u.get("email", ""))}      # AD-Gruppen gehen vor der Gruppe in Pocket ID
        if u and "oidc" in u and ad().verwalter_rolle(u.get("email", "")):
            u = {**u, "verwalter": True}
        return u

    def groups_of(info: dict) -> list[str]:
        groups = info.get("groups") or []
        if isinstance(groups, str):
            groups = [groups]
        return [str(g) for g in groups]

    def is_admin_info(info: dict) -> bool:
        return "*" in admin_groups or bool(admin_groups & {g.lower() for g in groups_of(info)})

    def whoami() -> dict | None:
        """Angemeldeter Benutzer mit Rolle; ohne Anmeldung (nicht eingerichtet) ist jeder Administrator.
        Drei Stufen in „rolle“: benutzer (nur die eigene Seite), verwalter (alles außer Updates und dem Vergeben von
        Rollen, portal.NUR_ADMIN), admin. „admin“ ist für Verwalter und Administratoren wahr: Alle Prüfungen darauf
        meinen „darf die Anlage verwalten“."""
        if not enabled:
            return {"name": "", "email": "", "provider": "", "admin": True, "rolle": "admin", "key": ""}
        u = current_user()
        if u:
            u = dict(u)
            voll = bool(u.get("admin")) or (u.get("provider") == "lokal" and "oidc" not in u)
            schluessel = "" if u.get("provider") in ("mcp", "support") else (u.get("email") or u.get("name") or "").lower()
            eingetragen = app.config.get("VERWALTER")           # im Tab Benutzer zum Verwalter gemacht (portal.py)
            u["rolle"] = "admin" if voll else "verwalter" if u.get("verwalter") or (
                eingetragen and schluessel and eingetragen(schluessel)) else "benutzer"
            u["admin"] = u["rolle"] != "benutzer"
            u.pop("verwalter", None)
            u.pop("oidc", None)
            u.pop("sub", None)
            u.pop("ad", None)
            u.pop("windows", None)
            u.pop("sid", None)
            u.pop("zuletzt", None)
            u["key"] = "" if u.get("provider") in ("mcp", "support") else (u.get("email") or u.get("name") or "").lower()
            return u
        if basic_ok():
            return {"name": web_user, "email": "", "provider": "lokal", "admin": True, "rolle": "admin", "key": web_user.lower()}
        return None

    def einmal_pfad() -> Path:
        return einmal_dir / EINMAL_DATEI

    def eigener_hash() -> str:
        from db import open_db
        try:
            return str(open_db(einmal_dir).get("anmeldung", {}).get("hash", "") or "")
        except Exception:      # Ordner fehlt, Datenbank unlesbar: kein eigenes Passwort bekannt
            return ""

    def einmal_pruefen(pw: str) -> bool | None:
        """True/False = Passwort stimmt (nicht); None = es gibt noch gar keins. Wirkt nur im Einmal-Modus."""
        h = eigener_hash()
        if h:
            return passwort_pruefen(pw, h)
        if link_pruefen(einmal_dir, pw):
            return True
        try:
            soll = einmal_pfad().read_text(encoding="utf-8").strip()
        except OSError:
            return None
        return bool(soll) and secrets.compare_digest(pw.encode("utf-8"), soll.encode("utf-8"))

    def basic_ok() -> bool:
        if einmal:
            return False
        a = request.authorization
        if not web_user or not a or a.type != "basic":
            return False
        if "telrise.basic" in request.environ:           # je Anfrage nur einmal prüfen und zählen
            return request.environ["telrise.basic"]
        ip = client_ip(request)
        ok = False
        if bremse.gesperrt(ip):
            request.environ["telrise.basic_gesperrt"] = bremse.gesperrt(ip) or 1
        else:
            ok = bool(secrets.compare_digest((a.username or "").encode(), web_user.encode())
                      and secrets.compare_digest((a.password or "").encode(), web_pass.encode()))
            if not ok:
                bremse.fehlversuch(ip)
        request.environ["telrise.basic"] = ok
        return ok

    def is_allowed(info: dict) -> bool:
        if not allowed_groups and not allowed_users:
            return True
        names = {str(info.get(k, "")).lower() for k in ("email", "preferred_username", "sub", "name")}
        return bool(allowed_groups & {g.lower() for g in groups_of(info)}) or bool(allowed_users & names)

    def safe_next(target: str | None) -> str:
        # nur relative Pfade innerhalb der App zulassen
        # (Browser lesen \ wie / und überspringen Tab und Zeilenumbruch: /\x.de wäre eine fremde Seite)
        if not target or not target.startswith("/") or target.startswith("//") or re.search(r"[\\\x00-\x1f]", target):
            return "/"
        return target

    @app.before_request
    def groesse_pruefen():
        # Ohne Anmeldung erreichbare Pfade: kleine Anfragen, sonst füllt eine einzige große (erlaubt sind wegen der
        # Firmware mehrere hundert MB) beim Lesen als JSON den Speicher. Redundanz: nur im eigenen Netz, große Stände.
        if request.path.startswith(OPEN_PATHS) and not (
                request.path.startswith("/client/v1/redundanz/") and _privat(request.remote_addr)) \
                and (request.content_length or 0) > MAX_OFFEN:
            return jsonify(ok=False, error="Anfrage zu groß"), 413
        return None

    @app.before_request
    def require_login():
        if not enabled:
            return None
        path = request.path
        if path.startswith(OPEN_PATHS):
            return None
        if von_aussen():
            import zugriff
            if not ueber_https():
                return jsonify(ok=False, error=zugriff.NUR_HTTPS), 403
            if not zugriff.extern_an(einmal_dir):     # zweite Sperre hinter Traefik
                return jsonify(ok=False, error="Verwaltung von außen ist ausgeschaltet."), 403
        if current_user() or basic_ok():
            u = current_user()
            if einmal and u and u.get("einmal") and not path.startswith("/api/auth/"):
                # Einmal-Passwort: erst ein eigenes setzen
                if path.startswith("/api/"):
                    return jsonify(ok=False, error="Bitte zuerst ein eigenes Passwort setzen."), 403
                return redirect("/login?passwort=1")
            # Schutz gegen CSRF: aendernde API-Aufrufe nur als JSON (Browser senden das
            # von fremden Seiten nicht ohne CORS-Freigabe).
            # Datei-Uploads (multipart) tragen stattdessen den Kopf X-Telrise-Request, den fremde
            # Seiten ebenfalls nicht ohne CORS-Freigabe setzen koennen.
            if request.method in ("POST", "PUT", "DELETE") and path.startswith("/api/") \
                    and not request.is_json and request.headers.get("X-Telrise-Request") != "1":
                return jsonify(ok=False, error="Anfrage muss JSON sein"), 415
            return None
        if rest := request.environ.get("telrise.basic_gesperrt"):
            return jsonify(ok=False, error="Zu viele Fehlversuche. Bitte später erneut versuchen."), 429, {"Retry-After": str(rest)}
        if path.startswith("/api/"):
            return jsonify(ok=False, error="Nicht angemeldet", login="/login"), 401
        return redirect("/login?next=" + quote(request.full_path.rstrip("?")))

    if einmal:
        from fehlversuche import DATEI, Fehlversuche
        fehl = app.extensions["fehlversuche"] = Fehlversuche(
            Path(os.environ.get("PHONEAPP_DATA_DIR", "").strip() or "/data/push") / DATEI)

        @app.after_request
        def fehlversuch_melden(antwort):
            """Falsche Zugangsdaten von öffentlichen Adressen an fail2ban. Ein 401 der Oberfläche (/api/) zählt nicht,
            das schickt auch ein offener Tab nach dem Ende der Sitzung."""
            pfad = request.path
            if antwort.status_code not in (401, 403, 429) or not ueber_https() or not von_aussen():
                return antwort
            if pfad.startswith("/client/v1/"):
                if antwort.status_code == 401 or (antwort.status_code == 403 and pfad == "/client/v1/standort/koppeln"):
                    b = request.get_json(force=True, silent=True) if pfad.endswith("/koppeln") else None
                    geheim = str(b.get("code", "")) if isinstance(b, dict) else request.headers.get("Authorization", "")
                    fehl.melden("falscher Schlüssel", client_ip(request), geheim,
                                rand=request.environ.get(UEBER_RAND) is True)
            elif (pfad == "/auth/local" and antwort.status_code in (401, 429)) or \
                    (pfad == "/api/auth/passwort" and antwort.status_code == 403):
                import zugriff
                if (antwort.get_json(silent=True) or {}).get("error") != zugriff.CODE_FRAGE:
                    fehl.melden("falsche Anmeldung", client_ip(request), request.get_data(as_text=True))
            return antwort

    @app.get("/login")
    def login_page():
        if not enabled:
            return redirect("/")
        return send_from_directory(base_dir / "static", "login.html")

    sprachen.register(app)       # /login/i18n.js und /login/sprachen/

    @app.get("/login/kennwort.js")
    def login_kennwort_js():     # unter /login, weil /static/ erst nach der Anmeldung geht
        return send_from_directory(base_dir / "static", "kennwort.js", mimetype="text/javascript", max_age=0)

    @app.get("/api/auth/info")
    def auth_info():
        ad_an = bool(einmal and not von_aussen() and ad().an())
        fest = https_adresse()
        win = windows() if ad_an and ueber_https() else None
        return jsonify(enabled=enabled, local=bool(web_user), ad=ad_an and ueber_https(),
                       windows=bool(win and win.an()), windows_auto=bool(win and win.an() and win.automatisch()),
                       ad_url=f"{fest}/login" if ad_an and not ueber_https() and fest.startswith("https://") else "",
                       providers=[{"name": p["name"], "label": p["label"]} for p in providers]
                       + (pocketid.anbieter() if pocketid and not von_aussen() else []),
                       user=whoami(), passwort_setzen=bool(einmal and (current_user() or {}).get("einmal")))

    @app.get("/api/me")
    def me():
        return jsonify(enabled=enabled, user=whoami())

    def ad_login(name: str, kennwort: str, weiter):
        from anmeldung import AnmeldungFehler
        if not ueber_https():       # das Kennwort der Domäne nie unverschlüsselt
            pause()
            return jsonify(ok=False, error="Mit dem AD-Kennwort geht die Anmeldung nur über HTTPS."), 403
        try:
            u = ad().anmelden(name, kennwort)
        except AnmeldungFehler as f:
            print(f"Anmeldung über das AD nicht möglich: {f}", flush=True)
            pause()
            return jsonify(ok=False, error=str(f)), getattr(f, "status", 503)
        if not u:
            pause()
            return jsonify(ok=False, error="Benutzername oder Passwort falsch"), 401
        sitzung_beginnen(u)
        return jsonify(ok=True, next=safe_next(weiter), passwort_setzen=False)

    @app.post("/auth/local")
    def local_login():
        data = request.get_json(silent=True) or {}
        if einmal:
            import zugriff
            aussen = von_aussen()
            name = str(data.get("username") or "").strip()
            if not aussen and name.lower() != web_user.lower() and ad().an():
                return ad_login(name, str(data.get("password") or ""), data.get("next"))
            if aussen and not ueber_https():
                # Passwort nie unverschlüsselt oder an Traefik vorbei aus dem Internet; vor der Prüfung ablehnen
                pause()
                return jsonify(ok=False, error=zugriff.NUR_HTTPS), 403
            if aussen and not zugriff.extern_an(einmal_dir):
                pause()    # vor der Passwortprüfung ablehnen: kein Orakel für das Passwort
                return jsonify(ok=False, error=zugriff.EXTERN_AUS), 403
            ok = secrets.compare_digest(_b(data.get("username")), _b(web_user)) \
                and einmal_pruefen(str(data.get("password", ""))) is True
            gen = None
            if aussen:
                status, gen = zugriff.aussen_pruefen(einmal_dir, ok, str(data.get("code", "") or "").strip())
                if status is not None:
                    # Raten erschweren; nicht bei der bloßen Frage nach dem Code und nicht bei aktiver Sperre (429)
                    if status != 429 and gen.get("error") != zugriff.CODE_FRAGE:
                        pause()
                    return jsonify(gen), status
            if ok:
                sitzung_beginnen({"name": web_user, "email": "", "provider": "lokal",
                                  "admin": True, "einmal": not eigener_hash(), "zwei": aussen,
                                  "pw_gen": zugriff.pw_gen(einmal_dir), **({"totp_gen": gen} if aussen else {})})
                return jsonify(ok=True, next=safe_next(data.get("next")), passwort_setzen=not eigener_hash())
        elif web_user and secrets.compare_digest(_b(data.get("username")), _b(web_user)) \
                and secrets.compare_digest(_b(data.get("password")), _b(web_pass)):
            sitzung_beginnen({"name": web_user, "email": "", "provider": "lokal", "admin": True})
            return jsonify(ok=True, next=safe_next(data.get("next")))
        pause()   # Raten erschweren
        return jsonify(ok=False, error="Benutzername oder Passwort falsch"), 401

    if einmal:
        @app.get("/auth/windows")
        def windows_login():
            """Kerberos: Der Browser wiederholt die Anfrage nach der 401 mit einem Ticket. Hat er keins, zeigt er den Text der 401,
            und der führt zurück zur Anmeldeseite."""
            from anmeldung import AnmeldungFehler
            weiter = safe_next(request.args.get("next"))
            if von_aussen() or not ueber_https() or not windows().an():
                return redirect("/login?error=" + quote("Die Windows-Anmeldung geht hier nicht."))
            if current_user():
                return redirect(weiter)
            art, _, token = request.headers.get("Authorization", "").partition(" ")
            if art.lower() != "negotiate" or not token.strip():
                # als Attribut in einfachen Anführungszeichen: quote() lässt weder ' noch < durch
                ziel = "/login?windows=nein&amp;next=" + quote(weiter)
                return f"<!DOCTYPE html><meta charset='utf-8'><meta http-equiv='refresh' content='0;url={ziel}'><title>Telrise</title>", \
                    401, {"WWW-Authenticate": "Negotiate", "Cache-Control": "no-store"}
            try:
                u = windows().anmelden(token.strip())
            except AnmeldungFehler as f:
                print(f"Windows-Anmeldung gescheitert: {f}", flush=True)
                return redirect("/login?error=" + quote("Die Windows-Anmeldung hat nicht geklappt. Bitte mit Benutzername und Passwort anmelden.")
                                + "&next=" + quote(weiter))
            sitzung_beginnen(u)
            return redirect(weiter)

        @app.post("/api/auth/passwort")
        def passwort_aendern():
            """Eigenes Passwort setzen (auch aendern); das Einmal-Passwort wird dabei ungueltig."""
            data = request.get_json(silent=True) or {}
            u = current_user()
            if not u or u.get("provider") != "lokal":
                return jsonify(ok=False, error="Nicht angemeldet", login="/login"), 401
            alt, neu = str(data.get("alt", "")), str(data.get("neu", ""))
            if einmal_pruefen(alt) is not True:
                pause()
                return jsonify(ok=False, error="Das bisherige Passwort stimmt nicht."), 403
            if len(neu) < PASSWORT_MIN:
                return jsonify(ok=False, error=f"Das neue Passwort braucht mindestens {PASSWORT_MIN} Zeichen."), 400
            if secrets.compare_digest(neu.encode("utf-8"), alt.encode("utf-8")):
                return jsonify(ok=False, error="Das neue Passwort muss sich vom bisherigen unterscheiden."), 400
            from db import open_db
            import zugriff
            neuer_hash = passwort_hash(neu)
            with zugriff.SPERRE:
                db = open_db(einmal_dir)
                doc = db.get("anmeldung", {})
                doc["hash"] = neuer_hash
                doc["totp_gen"] = gen = int(doc.get("totp_gen", 0) or 0) + 1     # Sitzungen von außen enden
                doc["pw_gen"] = pw_gen = int(doc.get("pw_gen", 0) or 0) + 1         # die übrigen auch
                db.put("anmeldung", doc)
            for datei in (EINMAL_DATEI, LINK_DATEI):
                (einmal_dir / datei).unlink(missing_ok=True)
            u = dict(u)
            u["einmal"] = False
            u["pw_gen"] = pw_gen
            if u.get("zwei"):
                u["totp_gen"] = gen     # die eigene Sitzung bleibt gültig
            session["user"] = u
            return jsonify(ok=True)

        import zugriff
        zugriff.register(app, einmal_dir, whoami, einmal_pruefen)

    def redirect_uri(name: str) -> str:
        if public_url:
            return f"{public_url}/auth/callback/{name}"
        return request.host_url.rstrip("/") + f"/auth/callback/{name}"

    @app.get("/auth/login/<name>")
    def oidc_login(name):
        if pocketid and name == "oidc" and (von_aussen() or pocketid.anbieter()):
            return pocketid.start(von_aussen(), safe_next(request.args.get("next")))
        if not oauth or not any(p["name"] == name for p in providers):
            return redirect("/login?error=" + quote("Unbekannter Anbieter"))
        session["next"] = safe_next(request.args.get("next"))
        try:
            return oauth.create_client(name).authorize_redirect(redirect_uri(name))
        except Exception as e:
            app.logger.exception("OIDC-Start fehlgeschlagen")
            return redirect("/login?error=" + quote(f"{name} nicht erreichbar: {type(e).__name__}"))

    @app.get("/auth/callback/<name>")
    def oidc_callback(name):
        if pocketid and name == "oidc" and (von_aussen() or pocketid.anbieter()):
            fehler, user = pocketid.zurueck(von_aussen())
            if fehler:
                return redirect("/login?error=" + quote(fehler))
            nxt = session.pop("next", "/")
            sitzung_beginnen(user)
            return redirect(safe_next(nxt))
        if not oauth or not any(p["name"] == name for p in providers):
            return redirect("/login?error=" + quote("Unbekannter Anbieter"))
        client = oauth.create_client(name)
        try:
            token = client.authorize_access_token()
            info = dict(token.get("userinfo") or {})
            # Gruppen stehen bei manchen Anbietern nur im Userinfo-Endpunkt
            if not info or ((allowed_groups or admin_groups) and "groups" not in info):
                try:
                    info.update(client.userinfo(token=token))
                except Exception:
                    pass
        except Exception as e:
            app.logger.exception("OIDC-Anmeldung fehlgeschlagen")
            msg = getattr(e, "description", None) or str(e) or type(e).__name__
            return redirect("/login?error=" + quote(f"Anmeldung bei {name} fehlgeschlagen: {msg}"))

        if not is_allowed(info):
            who = info.get("email") or info.get("preferred_username") or info.get("sub")
            return redirect("/login?error=" + quote(f"{who} hat keinen Zugriff auf diese Seite."))

        nxt = session.pop("next", "/")
        sitzung_beginnen({
            "name": info.get("name") or info.get("preferred_username") or info.get("email") or info.get("sub"),
            "email": info.get("email", ""),
            "provider": next(p["label"] for p in providers if p["name"] == name),
            "admin": is_admin_info(info),
        })
        return redirect(safe_next(nxt))

    @app.route("/logout", methods=["GET", "POST"])
    def logout():
        u = session.get("user") or {}
        if u.get("sid"):       # das Cookie allein zu löschen reicht nicht: eine Kopie davon gälte weiter
            try:
                widerruf.eintragen(str(u["sid"]), float(u.get("ts") or time.time()) + sitzung_dauer(u))
            except (TypeError, ValueError):
                pass
        session.clear()
        return redirect("/login?abgemeldet=1" if enabled else "/")     # dort dann keine Windows-Anmeldung von selbst

    parts = [p["label"] for p in providers] + (["lokaler Benutzer"] if web_user else [])
    if providers:
        base = public_url or "http(s)://<host>"
        print("OIDC Redirect-URIs: " + ", ".join(f"{base}/auth/callback/{p['name']}"
                                                  for p in providers), flush=True)
    return {"enabled": enabled, "methods": parts, "whoami": whoami, "einmal": einmal}


if __name__ == "__main__":       # python auth.py --einrichtungslink [de|en]: neuer Link (install.sh, von Hand als root)
    import sys
    if sys.argv[1:2] == ["--einrichtungslink"]:
        neu = link_erzeugen(Path(os.environ.get("VM_CONFIG_DIR", "/data/asterisk")))
        if neu:
            print(link_adresse(neu))
        else:
            print(sprachen.text((sys.argv[2:] or ["de"])[0], "Es ist schon ein eigenes Passwort gesetzt, der Einrichtungslink geht nur davor."),
                  file=sys.stderr)
            sys.exit(1)
