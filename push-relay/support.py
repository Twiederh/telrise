#!/usr/bin/env python3
"""Support-Server von Telrise: Browser-Zugang zu einer entfernten Anlage, wenn dort jemand „Support“ gedrückt hat.

Ablauf
  1. Die Anlage (support.py im Image telrise) erzeugt Support-ID (6 Ziffern), WireGuard-Schlüssel und Geheimnis und meldet
     beides hier an (POST /_support/v1/anmelden). Danach baut sie den Tunnel auf, immer von innen nach außen.
  2. Der Supporter meldet sich über Pocket ID an und gibt die Support-ID ein. Erst beides zusammen öffnet die Anlage.
  3. Alles außer /_support/ geht dann durch den Tunnel an die Weboberfläche der Anlage.

Warum 6 Ziffern reichen: Ohne Anmeldung über Pocket ID lässt sich keine Support-ID probieren. Je Konto sind 5, insgesamt
20 falsche in 15 min erlaubt; eine unbenutzte ID verfällt nach 30 min, eine benutzte gehört dem Konto, das sie zuerst
eingegeben hat. Die Anlage prüft zusätzlich bei jeder Anfrage das Geheimnis (256 Bit) und beendet den Zugang selbst.

Umgebung: PUBLIC_URL, OIDC_ISSUER, OIDC_CLIENT_ID, OIDC_CLIENT_SECRET, OIDC_GRUPPE (wie oberflaeche.py, alle Pflicht),
SUPPORT_ENDPUNKT (<Name>:<UDP-Port>, den die Anlagen ansprechen), SUPPORT_DATEN (Ordner, Standard /support),
RELAY_PROXY_NETZE. Läuft als root mit NET_ADMIN im eigenen Netz des Containers, das Netz des Hosts bleibt unberührt.

Alle Anlagen erscheinen unter derselben Adresse. Damit ein noch offener Tab der vorigen Anlage nicht in die nächste
schreibt, trägt jede Seite die Kennung ihres Zugangs; ändernde Anfragen ohne passende Kennung lehnt der Server ab.

Tickets der Kunden: tickets.py, auf derselben Seite; für KI-Assistenten tickets_mcp.py (/_support/mcp).
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import ipaddress
import json
import logging
import os
import re
import secrets
import sqlite3
import subprocess
import time
from collections import deque
from pathlib import Path
from urllib.parse import quote, urlsplit

import aiohttp
from aiohttp import web
from yarl import URL

from oberflaeche import ANMELDUNG_S, SITZUNG_S, Anmeldefehler, Einstellungen, PocketId
from support_seite import LEISTE, SEITE
from tickets import Post, TicketFehler, Tickets, routen as ticket_routen
from tickets_mcp import Mcp, routen as mcp_routen
from zentrale import aufrufer_ip

log = logging.getLogger("support")

SCHNITT = "support0"
WG_PORT = 51821
NETZ = ipaddress.ip_network("10.97.0.0/16")
SERVER_IP = "10.97.0.1"
ZIEL_PORT = 8080                       # Weiterleitung im Container support der Anlage (kamailio/support_tunnel.py)
UNBENUTZT_S = 30 * 60                  # so lange gilt eine noch nicht eingegebene Support-ID
DAUER_S = 4 * 3600                     # danach endet der Zugang (die Anlage beendet ihn auch von sich aus)
FENSTER_S, FALSCH_KONTO, FALSCH_ALLE = 900, 5, 20
ANMELDUNGEN_JE_IP, HOECHSTENS = 10, 300
RE_ID, RE_PUB, RE_GEHEIM = re.compile(r"[0-9]{6}"), re.compile(r"[A-Za-z0-9+/]{43}="), re.compile(r"[A-Za-z0-9_-]{43}")
HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailer", "trailers",
       "transfer-encoding", "upgrade", "proxy-connection"}
# nicht an die Anlage: eigene Cookies, Weiterleitungskopf, Bedingungen (der Zwischenspeicher des Browsers kennt nur die
# Adresse, er mischte sonst Seiten zweier Anlagen)
NICHT_HIN = HOP | {"host", "cookie", "accept-encoding", "forwarded", "if-none-match", "if-modified-since", "if-range",
                   "x-real-ip", "x-telrise-zugang"}
NICHT_ZURUECK = HOP | {"cache-control", "etag", "last-modified", "expires", "service-worker-allowed", "clear-site-data",
                       "strict-transport-security"}
SICHER = ("GET", "HEAD", "OPTIONS")


def wg(*args: str, eingabe: str | None = None) -> str:
    r = subprocess.run(args, input=eingabe, capture_output=True, text=True, timeout=10)
    if r.returncode:
        raise RuntimeError(f"{args[0]} {args[1]}: {r.stderr.strip()[:200]}")
    return r.stdout.strip()


class Falsch(ValueError):
    """Text für den Supporter"""


class Zugaenge:
    """Offene Zugänge. Die Datei übersteht einen Neustart des Servers, die Tunnel der Anlagen verbinden sich dann neu."""

    def __init__(self, datei: Path, peer=None, peer_weg=None, uhr=time.time):
        self.datei, self.uhr = datei, uhr
        self._peer, self._peer_weg = peer or (lambda z: None), peer_weg or (lambda z: None)
        self.liste: dict[str, dict] = {}
        self.falsch: deque = deque()                # (Zeit, Konto)
        try:
            self.liste = {z["id"]: z for z in json.loads(datei.read_text("utf-8"))}
        except (OSError, ValueError, KeyError, TypeError):
            pass

    def _schreiben(self) -> None:
        tmp = self.datei.with_suffix(".tmp")
        with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
            json.dump(list(self.liste.values()), f)
        tmp.replace(self.datei)

    def gilt(self, z: dict) -> bool:
        jetzt = self.uhr()
        return jetzt < z["seit"] + DAUER_S and (bool(z["konto"]) or jetzt < z["seit"] + UNBENUTZT_S)

    def aufraeumen(self) -> None:
        for z in [z for z in self.liste.values() if not self.gilt(z)]:
            self.beenden(z["id"])

    def neu(self, d: dict) -> dict:
        code, pub, geheim = (str(d.get(k) or "") for k in ("code", "pub", "geheim"))
        if not (RE_ID.fullmatch(code) and RE_PUB.fullmatch(pub) and RE_GEHEIM.fullmatch(geheim)):
            raise Falsch("Anfrage nicht lesbar.")
        self.aufraeumen()
        if len(self.liste) >= HOECHSTENS:
            raise Falsch("Gerade sind zu viele Zugänge offen.")
        if any(z["code"] == code or z["pub"] == pub for z in self.liste.values()):
            raise KeyError(code)                    # die Anlage würfelt neu
        belegt = {z["ip"] for z in self.liste.values()}
        while (ip := str(NETZ[secrets.randbelow(NETZ.num_addresses - 300) + 257])) in belegt:
            pass
        z = {"id": secrets.token_hex(8), "code": code, "pub": pub, "geheim": geheim, "ip": ip, "seit": self.uhr(), "konto": "", "ki": False,
             "name": re.sub(r"[^\w .,:()-]", "", str(d.get("name") or ""))[:80] or "Telrise",
             "version": re.sub(r"[^\w.-]", "", str(d.get("version") or ""))[:40]}
        self._peer(z)
        self.liste[z["id"]] = z
        self._schreiben()
        return z

    def oeffnen(self, code: str, konto: str) -> dict:
        jetzt = self.uhr()
        while self.falsch and self.falsch[0][0] < jetzt - FENSTER_S:
            self.falsch.popleft()
        if len(self.falsch) >= FALSCH_ALLE or sum(k == konto for _, k in self.falsch) >= FALSCH_KONTO:
            raise Falsch("Zu viele falsche Support-IDs. Bitte in 15 Minuten noch einmal versuchen.")
        code = re.sub(r"\s", "", code)
        z = next((z for z in self.liste.values() if hmac.compare_digest(z["code"].encode(), code.encode("utf-8", "replace"))), None)
        if not z or not self.gilt(z) or z["konto"] not in ("", konto):
            self.falsch.append((jetzt, konto))
            raise Falsch("Diese Support-ID gibt es nicht, oder sie ist abgelaufen.")
        return z

    def binden(self, z: dict, konto: str, wer: str = "") -> None:
        if z["konto"] != konto:
            z["konto"], z["wer"] = konto, wer[:80]
            self._schreiben()

    def ki_setzen(self, z: dict, an: bool) -> None:
        z["ki"] = an
        self._schreiben()

    def beenden(self, id_: str) -> None:
        if z := self.liste.pop(id_, None):
            self._schreiben()
            try:
                self._peer_weg(z)
            except (RuntimeError, OSError, subprocess.SubprocessError) as f:
                log.warning("Peer nicht entfernt: %s", f)
            log.info("Zugang %s beendet", id_)


class Tunnel:
    def __init__(self, ordner: Path):
        schluessel = ordner / "private.key"
        if not schluessel.exists():
            with open(os.open(schluessel, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
                f.write(wg("wg", "genkey"))
        self.pub = wg("wg", "pubkey", eingabe=schluessel.read_text())
        subprocess.run(["ip", "link", "del", SCHNITT], capture_output=True)
        wg("ip", "link", "add", SCHNITT, "type", "wireguard")
        wg("wg", "set", SCHNITT, "listen-port", str(WG_PORT), "private-key", str(schluessel))
        wg("ip", "addr", "add", f"{SERVER_IP}/{NETZ.prefixlen}", "dev", SCHNITT)
        wg("ip", "link", "set", SCHNITT, "mtu", "1280", "up")

    def peer(self, z: dict) -> None:
        wg("wg", "set", SCHNITT, "peer", z["pub"], "allowed-ips", f"{z['ip']}/32")

    def peer_weg(self, z: dict) -> None:
        wg("wg", "set", SCHNITT, "peer", z["pub"], "remove")

    def steht(self, z: dict) -> bool:
        try:
            for zeile in wg("wg", "show", SCHNITT, "latest-handshakes").splitlines():
                pub, _, zeit = zeile.partition("\t")
                if pub == z["pub"]:
                    return time.time() - int(zeit) < 180
        except (RuntimeError, ValueError, OSError, subprocess.SubprocessError):
            pass
        return False


class Pid(PocketId):
    @property
    def callback(self) -> str:                  # /auth/ gehört der Anlage
        return self.e.public_url + "/_support/auth/callback"


def app_bauen(e: Einstellungen, zug: Zugaenge, tunnel, endpunkt: str, proxy_netze: list[str], tk: Tickets) -> web.Application:
    pid = Pid(e)
    haupt = urlsplit(e.public_url).netloc.lower()
    sicher = e.public_url.startswith("https://")
    vor = "__Host-" if sicher else ""
    C_SITZUNG, C_ANMELDUNG = vor + "telrise-support", vor + "telrise-support-anmeldung"
    sitzungen: dict[str, dict] = {}             # sha256 des Cookies -> {"sub", "name", "bis", "zugang"}
    je_ip: dict[str, deque] = {}

    def keks(r, name: str, wert: str, dauer: int) -> None:
        r.set_cookie(name, wert, max_age=dauer, path="/", secure=sicher, httponly=True, samesite="Lax")

    def _id(request) -> str:
        return hashlib.sha256(request.cookies.get(C_SITZUNG, "").encode()).hexdigest()

    def sitzung(request) -> dict | None:
        s = sitzungen.get(_id(request))
        return s if s and s["bis"] > time.time() else None

    def zugang(s: dict | None) -> dict | None:
        z = zug.liste.get(s["zugang"]) if s else None
        return z if z and zug.gilt(z) and z["konto"] == s["sub"] else None

    def antwort(inhalt: dict, status: int = 200) -> web.Response:
        return web.json_response(inhalt, status=status, headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})

    def fremd(request) -> bool:
        return request.headers.get("Origin", e.public_url).rstrip("/").lower() != e.public_url.lower()

    async def koerper(request) -> dict:
        try:
            d = json.loads(await request.content.read(20000))
        except ValueError:
            d = None
        if not isinstance(d, dict):
            raise Falsch("Anfrage nicht lesbar.")
        return d

    def kopf(z: dict, s: dict) -> dict:
        return {"X-Telrise-Support": z["geheim"], "X-Telrise-Support-Name": quote(s["name"][:80])}

    # --- Anlagen (ohne Anmeldung) ---

    def bremse_ip(request) -> bool:
        ip, jetzt = aufrufer_ip(request, proxy_netze), time.time()
        for k in [k for k, v in je_ip.items() if not v or v[-1] < jetzt - FENSTER_S]:
            del je_ip[k]
        zeiten = je_ip.setdefault(ip, deque())
        while zeiten and zeiten[0] < jetzt - FENSTER_S:
            zeiten.popleft()
        if len(zeiten) >= ANMELDUNGEN_JE_IP:
            return False
        zeiten.append(jetzt)
        return True

    async def anmelden(request):
        if not bremse_ip(request):
            return antwort({"fehler": "Zu viele Anfragen, bitte später erneut versuchen."}, 429)
        try:
            z = zug.neu(await koerper(request))
        except KeyError:
            return antwort({"fehler": "Support-ID belegt."}, 409)
        except Falsch as f:
            return antwort({"fehler": str(f)}, 400)
        log.info("Zugang %s angemeldet (%s, Version %s, von %s)", z["id"], z["name"], z["version"][:12] or "-", aufrufer_ip(request, proxy_netze))
        return antwort({"id": z["id"], "ip": z["ip"], "server_ip": SERVER_IP, "server_pub": tunnel.pub, "endpunkt": endpunkt})

    async def abmelden_anlage(request):
        try:
            d = await koerper(request)
        except Falsch as f:
            return antwort({"fehler": str(f)}, 400)
        z = zug.liste.get(str(d.get("id") or ""))
        if not z or not hmac.compare_digest(z["geheim"].encode(), str(d.get("geheim") or "").encode("utf-8", "replace")):
            return antwort({"fehler": "Unbekannt."}, 404)
        zug.beenden(z["id"])
        return antwort({"ok": True})

    # --- Seite und Anmeldung des Supporters ---

    async def seite(request):
        """Seitenschlüssel nur für ein geöffnetes Fenster (warum, steht in tickets.py)"""
        n, s = secrets.token_urlsafe(16), sitzung(request)
        kopf_ = request.headers
        fenster = kopf_.get("Sec-Fetch-Dest") == "document" and kopf_.get("Sec-Fetch-Mode") == "navigate"
        text = SEITE.replace("{{NONCE}}", n).replace("{{SEITE}}", s["seite"] if s and fenster else "")
        return web.Response(text=text, content_type="text/html", headers={
            "Cross-Origin-Opener-Policy": "same-origin",
            "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer",
            "Content-Security-Policy": f"default-src 'none'; script-src 'nonce-{n}'; style-src 'nonce-{n}'; connect-src 'self'; img-src blob:; "
                                       "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"})

    def zur_seite(fehler: str = ""):
        r = web.Response(status=302, headers={"Location": "/_support/" + (f"?fehler={fehler}" if fehler else ""), "Cache-Control": "no-store"})
        keks(r, C_ANMELDUNG, "", 0)
        return r

    async def start(_):
        state, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(3))
        try:
            ziel = await pid.adresse(state, nonce, verifier)
        except Exception as f:  # noqa: BLE001
            log.warning("Pocket ID nicht erreichbar: %s", type(f).__name__)
            return zur_seite("anbieter")
        r = web.Response(status=302, headers={"Location": ziel, "Cache-Control": "no-store"})
        keks(r, C_ANMELDUNG, ".".join((state, nonce, verifier)), ANMELDUNG_S)
        return r

    async def callback(request):
        teile, q = request.cookies.get(C_ANMELDUNG, "").split("."), request.query
        if len(teile) != 3 or not all(teile) or not hmac.compare_digest(teile[0].encode(), q.get("state", "").encode()):
            return zur_seite("abgelaufen")
        if q.get("error") or not q.get("code") or q.get("iss", e.issuer).rstrip("/") != e.issuer:
            return zur_seite("gescheitert")
        try:
            wer = await pid.einloesen(q["code"], teile[1], teile[2])
        except Anmeldefehler:
            log.warning("Anmeldung abgelehnt: nicht in der Gruppe")
            return zur_seite("gruppe")
        except Exception as f:  # noqa: BLE001 – Antwort des Anbieters unbrauchbar
            log.warning("Anmeldung gescheitert: %s", type(f).__name__)
            return zur_seite("gescheitert")
        jetzt = time.time()
        for k in [k for k, s in sitzungen.items() if s["bis"] <= jetzt]:
            del sitzungen[k]
        sid = secrets.token_urlsafe(32)
        sitzungen[hashlib.sha256(sid.encode()).hexdigest()] = {**wer, "bis": jetzt + SITZUNG_S, "zugang": "", "seite": secrets.token_urlsafe(32)}
        log.info("Anmeldung: %s", wer["name"] or wer["sub"])
        r = zur_seite()
        keks(r, C_SITZUNG, sid, SITZUNG_S)
        return r

    async def stand(request):
        s = sitzung(request)
        if not s:
            return antwort({"fehler": "Bitte anmelden."}, 401)
        z = zugang(s)
        return antwort({"name": s["name"], "zugang": {"name": z["name"], "bis": z["seit"] + DAUER_S, "ki": bool(z.get("ki")),
                                                       "tunnel": await asyncio.to_thread(tunnel.steht, z)} if z else None})

    def geschuetzt(fn):
        async def huelle(request):
            s = sitzung(request)
            if not s:
                return antwort({"fehler": "Bitte anmelden."}, 401)
            if request.headers.get("X-Telrise-Request") != "1" or fremd(request):
                return antwort({"fehler": "Anfrage abgelehnt."}, 403)
            try:
                return await fn(request, s)
            except Falsch as f:
                return antwort({"fehler": str(f)}, 400)
        return huelle

    def nur_seite(fn):
        @geschuetzt
        async def huelle(request, s):
            if not hmac.compare_digest(request.headers.get("X-Telrise-Seite", "").encode(), s["seite"].encode()):
                return antwort({"fehler": "Bitte die Seite neu laden.", "neu_laden": True}, 403)
            return await fn(request, s)
        return huelle

    async def oeffnen(request, s):
        z = zug.oeffnen(str((await koerper(request)).get("code") or ""), s["sub"])
        try:                                    # antwortet die Anlage schon durch den Tunnel?
            async with app["http"].get(f"http://{z['ip']}:{ZIEL_PORT}/api/me", headers=kopf(z, s),
                                       timeout=aiohttp.ClientTimeout(total=8)) as r:
                if r.status != 200:
                    raise Falsch("Die Anlage lehnt den Zugang ab. Bitte dort einen neuen Support-Zugang öffnen.")
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError):
            raise Falsch("Die Support-ID stimmt, aber der Tunnel der Anlage steht noch nicht. Bitte gleich noch einmal versuchen. "
                         "Bleibt es dabei, sperrt dort vermutlich eine Firewall UDP nach außen.") from None
        zug.binden(z, s["sub"], s["name"])
        s["zugang"] = z["id"]
        log.info("Zugang %s (%s) geöffnet von %s", z["id"], z["name"], s["name"] or s["sub"])
        r = antwort({"ok": True})
        r.headers["Clear-Site-Data"] = '"cache", "storage"'        # nichts von der vorigen Anlage
        return r

    async def ki(request, s):
        """KI-Assistent darf auf dieser Anlage mitlesen (tickets_mcp.py)"""
        z = zugang(s)
        if not z:
            raise Falsch("Der Support-Zugang ist beendet.")
        zug.ki_setzen(z, (await koerper(request)).get("an") is True)
        log.info("Zugang %s: KI-Assistent %s von %s", z["id"], "freigeschaltet" if z["ki"] else "gesperrt", s["name"] or s["sub"])
        return antwort({"ok": True})

    def ki_anlagen() -> list[dict]:
        return [{**z, "bis": time.strftime("%H:%M", time.localtime(z["seit"] + DAUER_S))} for z in zug.liste.values()
                if z.get("ki") and z["konto"] and zug.gilt(z)]

    async def ki_rufen(z: dict, werkzeug: str, angaben: dict) -> dict:
        log.info("MCP: %s auf Anlage %s (%s)", werkzeug, z["id"], z["name"])
        kopf_ = {"X-Telrise-Support": z["geheim"], "X-Telrise-Support-KI": "1", "X-Telrise-Support-Name": quote(z.get("wer") or "Support")}
        try:
            async with app["http"].post(f"http://{z['ip']}:{ZIEL_PORT}/mcp", headers=kopf_, timeout=aiohttp.ClientTimeout(total=60), json={
                    "jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": werkzeug, "arguments": angaben}}) as r:
                roh = await r.read()                    # die Anlage kürzt selbst (MAX_ZEICHEN)
                if r.status != 200:
                    raise TicketFehler("Die Anlage lässt das Mitlesen nicht zu. Sie braucht dafür eine neuere Version von Telrise."
                                       if r.status == 404 else f"Die Anlage lehnt die Anfrage ab (HTTP {r.status}).")
                e = json.loads(roh)["result"]
                return {"content": [{"type": "text", "text": str(c.get("text", ""))} for c in e["content"]], "isError": bool(e.get("isError"))}
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError):
            raise TicketFehler("Die Anlage antwortet nicht durch den Tunnel.") from None
        except (ValueError, KeyError, TypeError, AttributeError):
            raise TicketFehler("Die Antwort der Anlage ist unbrauchbar.") from None

    async def ende(_, s):
        if z := zugang(s):
            try:
                async with app["http"].delete(f"http://{z['ip']}:{ZIEL_PORT}/api/dienste/support", json={}, headers=kopf(z, s),
                                              timeout=aiohttp.ClientTimeout(total=8)):
                    pass
            except (aiohttp.ClientError, asyncio.TimeoutError, OSError):
                pass                            # Anlage weg: der Zugang endet trotzdem, der Peer fehlt danach
            zug.beenden(z["id"])
        s["zugang"] = ""
        r = antwort({"ok": True})
        r.headers["Clear-Site-Data"] = '"cache", "storage"'
        return r

    async def abmelden(_, s):
        s["bis"] = 0
        r = antwort({"ok": True})
        keks(r, C_SITZUNG, "", 0)
        return r

    # --- Weiterleitung zur Anlage ---

    async def weiter(request):
        s = sitzung(request)
        z = zugang(s)
        seite_ = request.method == "GET" and "text/html" in request.headers.get("Accept", "")
        if not z or request.path == "/logout":
            if seite_ or request.path in ("/", "/logout"):
                return web.Response(status=302, headers={"Location": "/_support/", "Cache-Control": "no-store"})
            return antwort({"ok": False, "error": "Der Support-Zugang ist beendet.", "login": "/_support/"}, 401)
        if request.headers.get("Service-Worker"):       # überlebte den Zugang und sähe die nächste Anlage
            return antwort({"ok": False, "error": "Nicht erlaubt."}, 403)
        if request.method not in SICHER and (fremd(request) or request.headers.get("X-Telrise-Zugang") != z["id"]):
            return antwort({"ok": False, "error": "Diese Seite gehört zu einem anderen Support-Zugang. Bitte neu laden."}, 409)
        if not request.raw_path.startswith("/"):
            return antwort({"ok": False, "error": "Nicht erlaubt."}, 400)
        hin = [(k, v) for k, v in request.headers.items()
               if k.lower() not in NICHT_HIN and not k.lower().startswith(("x-forwarded-", "x-telrise-support"))]
        hin += list(kopf(z, s).items()) + [("Accept-Encoding", "identity")]
        kekse = "; ".join(f"{k}={v}" for k, v in request.cookies.items() if k not in (C_SITZUNG, C_ANMELDUNG))
        if kekse:
            hin.append(("Cookie", kekse))
        r = None
        try:
            async with app["http"].request(request.method, URL(f"http://{z['ip']}:{ZIEL_PORT}{request.raw_path}", encoded=True), headers=hin,
                                           data=request.content if request.can_read_body else None, allow_redirects=False) as a:
                zurueck = [(k, v) for k, v in a.headers.items() if k.lower() not in NICHT_ZURUECK
                           and not (k.lower() == "set-cookie" and "telrise-support" in v.split("=", 1)[0])]
                zurueck.append(("Cache-Control", "no-store"))
                if a.content_type == "text/html" and a.status == 200 and request.method == "GET" and "Content-Disposition" not in a.headers:
                    text = (await a.read()).decode("utf-8", "replace")
                    daten = json.dumps({"id": z["id"], "name": z["name"]}).replace("<", "\\u003c")
                    text, n = re.subn(r"(?i)<head[^>]*>", lambda m: m[0] + LEISTE.replace("{{DATEN}}", daten), text, count=1)
                    if not n:
                        text = LEISTE.replace("{{DATEN}}", daten) + text
                    r = web.Response(body=text.encode(), headers=[(k, v) for k, v in zurueck if k.lower() != "content-length"])
                    return r
                r = web.StreamResponse(status=a.status, headers=zurueck)
                await r.prepare(request)
                async for stueck in a.content.iter_chunked(65536):
                    await r.write(stueck)
                await r.write_eof()
                return r
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as f:
            if r is not None and r.prepared:
                raise
            log.warning("Anlage %s antwortet nicht: %s", z["id"], type(f).__name__)
            if seite_:
                return web.Response(status=302, headers={"Location": "/_support/?fehler=weg", "Cache-Control": "no-store"})
            return antwort({"ok": False, "error": "Die Anlage antwortet nicht durch den Tunnel."}, 502)

    @web.middleware
    async def nicht_aus_dem_tunnel(request, handler):
        try:                                    # Anlagen erreichen diesen Dienst nur von außen
            if ipaddress.ip_address(request.remote or "") in NETZ:
                return antwort({"fehler": "Nicht erlaubt."}, 403)
        except ValueError:
            pass
        # weitere Namen (Traefik) führen im Browser zum Hauptnamen: nur dort gelten Anmeldung und Cookie
        if request.host.lower() != haupt and not request.path.startswith(("/_support/v1/", "/_support/health")):
            return web.Response(status=302, headers={"Location": e.public_url + "/_support/", "Cache-Control": "no-store"})
        return await handler(request)

    app = web.Application(middlewares=[nicht_aus_dem_tunnel], client_max_size=1024 ** 3)

    async def leben(app):
        app["http"] = aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar(), auto_decompress=False,
                                            timeout=aiohttp.ClientTimeout(total=None, sock_connect=10, sock_read=300))

        async def takt():
            while True:
                await asyncio.sleep(30)
                try:
                    zug.aufraeumen()
                    tk.aufraeumen()
                except (OSError, sqlite3.Error) as f:
                    log.warning("Aufräumen gescheitert: %s", f)
        aufgabe = asyncio.create_task(takt())
        yield
        aufgabe.cancel()
        await app["http"].close()
    app.cleanup_ctx.append(leben)

    r = app.router
    r.add_get("/_support/health", lambda _: _ok())
    r.add_post("/_support/v1/anmelden", anmelden)
    r.add_post("/_support/v1/abmelden", abmelden_anlage)
    r.add_get("/_support/", seite)
    r.add_get("/_support/auth/start", start)
    r.add_get("/_support/auth/callback", callback)
    r.add_post("/_support/auth/abmelden", geschuetzt(abmelden))
    r.add_get("/_support/stand", stand)
    r.add_post("/_support/oeffnen", geschuetzt(oeffnen))
    r.add_post("/_support/ende", geschuetzt(ende))
    r.add_post("/_support/ki", nur_seite(ki))
    post = Post(e.public_url)
    ticket_routen(app, tk, post, antwort, nur_seite, bremse_ip)
    mcp_routen(app, Mcp(tk, post, ki_anlagen, ki_rufen), antwort, nur_seite)
    r.add_route("*", "/_support{rest:.*}", lambda _: _nichts())
    r.add_route("*", "/{rest:.*}", weiter)
    return app


async def _ok():
    return web.Response(text="ok")


async def _nichts():
    return web.Response(status=404, text="404")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    e = Einstellungen()
    endpunkt = os.getenv("SUPPORT_ENDPUNKT", "").strip()
    fehlt = e.fehlt() + ([] if re.fullmatch(r"[A-Za-z0-9.-]+:\d{1,5}", endpunkt) else ["SUPPORT_ENDPUNKT (<Name>:<Port>)"])
    if fehlt:                                   # ohne Anmeldung über Pocket ID gibt es keinen Zugang
        raise SystemExit("Support-Server: Es fehlt " + ", ".join(fehlt))
    ordner = Path(os.getenv("SUPPORT_DATEN", "/support"))
    tunnel = Tunnel(ordner)
    zug = Zugaenge(ordner / "zugaenge.json", tunnel.peer, tunnel.peer_weg)
    zug.aufraeumen()
    for z in list(zug.liste.values()):
        tunnel.peer(z)
    netze = os.getenv("RELAY_PROXY_NETZE", "10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,127.0.0.0/8").split(",")
    log.info("Support-Server unter %s, WireGuard %s, Anmeldung über %s (Gruppe %s)", e.public_url, endpunkt, e.issuer, e.gruppe)
    web.run_app(app_bauen(e, zug, tunnel, endpunkt, [n.strip() for n in netze if n.strip()], Tickets(ordner)), host="0.0.0.0",
                port=int(os.getenv("SUPPORT_HTTP_PORT", "8095")), access_log=None, print=None)


if __name__ == "__main__":
    main()
