"""Verwaltung des zentralen Push-Dienstes im Browser (nur RELAY_ROLLE=zentral), Anmeldung über Pocket ID (OIDC).

Aus der Umgebung:
  PUBLIC_URL          Adresse des Dienstes, z. B. https://push.example.com (daraus <PUBLIC_URL>/auth/callback)
  OIDC_ISSUER         Adresse von Pocket ID
  OIDC_CLIENT_ID      OIDC_CLIENT_SECRET (Secret leer = öffentlicher Client, nur PKCE)
  OIDC_GRUPPE         nur Mitglieder dieser Gruppe kommen hinein (Standard telrise-admins)
Fehlt PUBLIC_URL, OIDC_ISSUER oder OIDC_CLIENT_ID, gibt es keine Oberfläche (alle Wege 404).

Wege
  GET  /                                  Seite (ohne Daten)
  GET  /auth/start, /auth/callback        Anmeldung (Authorization Code, PKCE S256, state, nonce)
  POST /auth/abmelden
  GET  /verwaltung/stand
  PUT|DELETE /verwaltung/apns             {"pem"?, "key_id", "team_id", "env"}
  PUT|DELETE /verwaltung/fcm              {"json"}
  POST /verwaltung/pruefen                {"art": "apns"|"fcm"}: Schlüssel bei Apple/Google probieren
  POST /verwaltung/installationen         {"name"} → {"id", "schluessel"}; den Schlüssel gibt es nur hier
  POST /verwaltung/installationen/{id}/sperren
  PUT  /verwaltung/update                 {"auto": bool} oder {"jetzt": true}: Dienst update im Stack (push_update.py)

Sitzungen liegen nur im Speicher (Neustart = neu anmelden). Änderungen brauchen die Kopfzeile X-Telrise-Request und, wenn
der Browser Origin schickt, die eigene Adresse. Schlüssel stehen nie im Protokoll und in keiner anderen Antwort.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote, urlencode, urlsplit

import httpx
import jwt
from aiohttp import web
from cryptography.hazmat.primitives.serialization import load_pem_private_key

from oberflaeche_seite import SEITE

log = logging.getLogger("oberflaeche")

SITZUNG_S = 8 * 3600
ANMELDUNG_S = 600
METADATEN_S = 3600
ALGORITHMEN = ("RS256", "PS256", "ES256", "ES384")      # nie HS*: sonst gälte ein öffentlicher Schlüssel als Geheimnis
GOOGLE_TOKEN = "https://oauth2.googleapis.com/token"
RE_PROJEKT = re.compile(r"[a-z][a-z0-9-]{4,28}[a-z0-9]")


@dataclass
class Einstellungen:
    public_url: str = field(default_factory=lambda: os.getenv("PUBLIC_URL", "").strip().rstrip("/"))
    issuer: str = field(default_factory=lambda: os.getenv("OIDC_ISSUER", "").strip().rstrip("/"))
    client_id: str = field(default_factory=lambda: os.getenv("OIDC_CLIENT_ID", "").strip())
    client_secret: str = field(default_factory=lambda: os.getenv("OIDC_CLIENT_SECRET", "").strip())
    gruppe: str = field(default_factory=lambda: os.getenv("OIDC_GRUPPE", "").strip() or "telrise-admins,cme-admins")

    def fehlt(self) -> list[str]:
        f = [n for n, w in (("PUBLIC_URL", self.public_url), ("OIDC_ISSUER", self.issuer),
                            ("OIDC_CLIENT_ID", self.client_id)) if not w]
        for n, w in (("PUBLIC_URL", self.public_url), ("OIDC_ISSUER", self.issuer)):
            # http nur auf dem eigenen Rechner (Test)
            u = urlsplit(w)
            if w and not (u.scheme == "https" and u.hostname or
                          u.scheme == "http" and u.hostname in ("localhost", "127.0.0.1")):
                f.append(f"{n} (https://…)")
        return f


class Anmeldefehler(Exception):
    """Text für den Benutzer"""


class PocketId:
    def __init__(self, e: Einstellungen):
        self.e = e
        self._meta: tuple[float, dict] | None = None
        self._jwks: tuple[float, jwt.PyJWKSet] | None = None

    @property
    def callback(self) -> str:
        return self.e.public_url + "/auth/callback"

    async def _json(self, url: str, **kw) -> dict:
        async with httpx.AsyncClient(timeout=10) as c:
            r = await c.get(url, **kw)
            r.raise_for_status()
            return r.json()

    async def meta(self) -> dict:
        if not self._meta or time.time() - self._meta[0] > METADATEN_S:
            m = await self._json(self.e.issuer + "/.well-known/openid-configuration")
            if str(m.get("issuer", "")).rstrip("/") != self.e.issuer:
                raise ValueError("issuer passt nicht")
            self._meta = (time.time(), m)
        return self._meta[1]

    async def _schluessel(self, kid: str | None):
        for neu in (False, True):
            if neu or not self._jwks or time.time() - self._jwks[0] > METADATEN_S:
                self._jwks = (time.time(), jwt.PyJWKSet.from_dict(await self._json((await self.meta())["jwks_uri"])))
            for k in self._jwks[1].keys:
                if k.key_id == kid or (kid is None and len(self._jwks[1].keys) == 1):
                    return k.key
        raise ValueError("unbekannter Schlüssel im ID-Token")

    async def adresse(self, state: str, nonce: str, verifier: str) -> str:
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        return (await self.meta())["authorization_endpoint"] + "?" + urlencode({
            "response_type": "code", "client_id": self.e.client_id, "redirect_uri": self.callback,
            "scope": "openid profile groups", "state": state, "nonce": nonce,
            "code_challenge": challenge, "code_challenge_method": "S256"})

    async def einloesen(self, code: str, nonce: str, verifier: str) -> dict:
        """Code gegen ID-Token tauschen und prüfen → {"sub", "name"}"""
        m = await self.meta()
        daten = {"grant_type": "authorization_code", "code": code, "redirect_uri": self.callback,
                 "code_verifier": verifier}
        kw = {}
        if self.e.client_secret:
            kw["auth"] = (quote(self.e.client_id, safe=""), quote(self.e.client_secret, safe=""))
        else:
            daten["client_id"] = self.e.client_id
        async with httpx.AsyncClient(timeout=10) as c:
            r = await c.post(m["token_endpoint"], data=daten, **kw)
        if r.status_code != 200:
            raise ValueError(f"Token-Endpunkt antwortet {r.status_code}")
        t = r.json()
        kopf = jwt.get_unverified_header(t["id_token"])
        if kopf.get("alg") not in ALGORITHMEN:
            raise ValueError("Signaturverfahren nicht erlaubt")
        info = jwt.decode(t["id_token"], await self._schluessel(kopf.get("kid")), algorithms=[kopf["alg"]],
                          audience=self.e.client_id, issuer=m["issuer"], leeway=60,
                          options={"require": ["exp", "iat", "sub", "aud", "iss"]})
        if not hmac.compare_digest(str(info.get("nonce", "")).encode(), nonce.encode()):
            raise ValueError("nonce passt nicht")
        if "groups" not in info and m.get("userinfo_endpoint"):
            mehr = await self._json(m["userinfo_endpoint"], headers={"Authorization": f"Bearer {t['access_token']}"})
            if mehr.get("sub") != info["sub"]:
                raise ValueError("userinfo gehört zu einem anderen Konto")
            info = {**mehr, **info}
        g = info.get("groups") or []
        erlaubt = {x.strip().lower() for x in self.e.gruppe.split(",") if x.strip()}
        if not erlaubt & {str(x).lower() for x in ([g] if isinstance(g, str) else g)}:
            raise Anmeldefehler(f"Dieses Konto gehört nicht zur Gruppe „{self.e.gruppe}“.")
        return {"sub": str(info["sub"]), "name": str(info.get("name") or info.get("preferred_username") or "")}


def pruefe_fcm(text) -> dict:
    """Dienstkonto-JSON aus Firebase; gibt es geprüft zurück (ValueError mit Text für den Benutzer)"""
    try:
        d = json.loads(text)
    except (TypeError, ValueError):
        raise ValueError("Die Datei ist kein gültiges JSON.") from None
    if not isinstance(d, dict) or d.get("type") != "service_account":
        raise ValueError("Das ist kein Dienstkonto-Schlüssel. Firebase → Projekteinstellungen → Dienstkonten → "
                         "Neuen privaten Schlüssel generieren.")
    try:
        load_pem_private_key(str(d.get("private_key", "")).encode(), password=None)
    except Exception:  # noqa: BLE001
        raise ValueError("Der private Schlüssel (private_key) in der Datei ist nicht lesbar.") from None
    if not str(d.get("client_email", "")).endswith(".gserviceaccount.com"):
        raise ValueError("client_email fehlt oder ist kein Dienstkonto.")
    if not RE_PROJEKT.fullmatch(str(d.get("project_id", ""))):
        raise ValueError("project_id fehlt oder ist ungültig.")
    if d.get("token_uri", GOOGLE_TOKEN) != GOOGLE_TOKEN:
        raise ValueError("token_uri zeigt nicht auf Google.")
    return d


def _schreiben(pfad: Path, text: str, rechte: int = 0o600) -> None:
    pfad.parent.mkdir(parents=True, exist_ok=True)
    tmp = pfad.with_name(pfad.name + ".tmp")
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        f.write(text)
    os.chmod(tmp, rechte)
    tmp.replace(pfad)


def einbauen(app: web.Application, apns, fcm, inst, besitz, limit_minute: int,
             e: Einstellungen | None = None, fehlversuch=lambda request, grund, geheimnis="": None) -> bool:
    """Hängt die Wege an die App des zentralen Dienstes. False: nicht eingerichtet, keine Oberfläche."""
    e = e or Einstellungen()
    if fehlt := e.fehlt():
        log.info("Keine Oberfläche, es fehlt: %s", ", ".join(fehlt))
        return False
    pid = PocketId(e)
    sicher = e.public_url.startswith("https://")
    vor = "__Host-" if sicher else ""
    C_SITZUNG, C_ANMELDUNG = vor + "push-sitzung", vor + "push-anmeldung"
    sitzungen: dict[str, dict] = {}

    def keks(r: web.Response, name: str, wert: str, dauer: int) -> None:
        r.set_cookie(name, wert, max_age=dauer, path="/", secure=sicher, httponly=True, samesite="Lax")

    def weg(r: web.Response, name: str) -> None:
        r.set_cookie(name, "", max_age=0, path="/", secure=sicher, httponly=True, samesite="Lax")

    def _id(request: web.Request) -> str:
        return hashlib.sha256(request.cookies.get(C_SITZUNG, "").encode()).hexdigest()

    def sitzung(request: web.Request) -> dict | None:
        s = sitzungen.get(_id(request))
        return s if s and s["bis"] > time.time() else None

    def antwort(inhalt: dict, status: int = 200) -> web.Response:
        return web.json_response(inhalt, status=status, headers={
            "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})

    def eigene_anfrage(request: web.Request) -> bool:
        return request.headers.get("X-Telrise-Request") == "1" and \
            request.headers.get("Origin", e.public_url).rstrip("/").lower() == e.public_url.lower()

    def geschuetzt(fn):
        async def huelle(request: web.Request) -> web.Response:
            s = sitzung(request)
            if not s:
                return antwort({"fehler": "Bitte anmelden."}, 401)
            if request.method != "GET" and not eigene_anfrage(request):
                return antwort({"fehler": "Anfrage abgelehnt."}, 403)
            try:
                return await fn(request, s)
            except ValueError as f:
                return antwort({"fehler": str(f)}, 400)
            except OSError as f:
                log.error("Speichern gescheitert: %s", type(f).__name__)
                return antwort({"fehler": "Speichern gescheitert, der Datenordner ist nicht beschreibbar."}, 500)
        return huelle

    async def koerper(request: web.Request) -> dict:
        try:
            d = await request.json()
        except web.HTTPRequestEntityTooLarge:
            raise ValueError("Die Datei ist zu groß.") from None
        except ValueError:
            raise ValueError("Anfrage nicht lesbar.") from None
        if not isinstance(d, dict):
            raise ValueError("Anfrage nicht lesbar.")
        return d

    # --- Seite und Anmeldung ---

    async def seite(_: web.Request) -> web.Response:
        n = secrets.token_urlsafe(16)
        return web.Response(text=SEITE.replace("{{NONCE}}", n), content_type="text/html", headers={
            "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY",
            "Referrer-Policy": "no-referrer",
            "Content-Security-Policy": f"default-src 'none'; script-src 'nonce-{n}'; style-src 'nonce-{n}'; "
                                       "connect-src 'self'; img-src data:; base-uri 'none'; form-action 'none'; "
                                       "frame-ancestors 'none'"})

    def zur_seite(fehler: str = "") -> web.Response:
        r = web.Response(status=302, headers={"Location": "/" + ("?fehler=" + quote(fehler) if fehler else ""),
                                              "Cache-Control": "no-store"})
        weg(r, C_ANMELDUNG)
        return r

    async def start(_: web.Request) -> web.Response:
        state, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(3))
        try:
            ziel = await pid.adresse(state, nonce, verifier)
        except Exception as f:  # noqa: BLE001
            log.warning("Pocket ID nicht erreichbar: %s", type(f).__name__)
            return zur_seite("anbieter")
        r = web.Response(status=302, headers={"Location": ziel, "Cache-Control": "no-store"})
        keks(r, C_ANMELDUNG, ".".join((state, nonce, verifier)), ANMELDUNG_S)
        return r

    async def callback(request: web.Request) -> web.Response:
        teile = request.cookies.get(C_ANMELDUNG, "").split(".")
        q = request.query
        if len(teile) != 3 or not all(teile) or \
                not hmac.compare_digest(teile[0].encode(), q.get("state", "").encode()):
            return zur_seite("abgelaufen")
        if q.get("error") or not q.get("code") or q.get("iss", e.issuer).rstrip("/") != e.issuer:
            fehlversuch(request, "gescheiterte Anmeldung", request.query_string)
            return zur_seite("gescheitert")
        try:
            wer = await pid.einloesen(q["code"], teile[1], teile[2])
        except Anmeldefehler:
            log.warning("Anmeldung abgelehnt: nicht in der Gruppe")
            fehlversuch(request, "fremdes Konto", request.query_string)
            return zur_seite("gruppe")
        except Exception as f:  # noqa: BLE001 – Antwort des Anbieters unbrauchbar
            log.warning("Anmeldung gescheitert: %s", type(f).__name__)
            if not isinstance(f, httpx.HTTPError):      # Pocket ID nicht erreichbar ist kein Fehlversuch
                fehlversuch(request, "gescheiterte Anmeldung", request.query_string)
            return zur_seite("gescheitert")
        jetzt = time.time()
        for k in [k for k, s in sitzungen.items() if s["bis"] <= jetzt]:
            del sitzungen[k]
        sid = secrets.token_urlsafe(32)
        sitzungen[hashlib.sha256(sid.encode()).hexdigest()] = {**wer, "bis": jetzt + SITZUNG_S}
        log.info("Anmeldung an der Oberfläche")
        r = zur_seite()
        keks(r, C_SITZUNG, sid, SITZUNG_S)
        return r

    async def abmelden(request: web.Request) -> web.Response:
        if not eigene_anfrage(request):
            return antwort({"fehler": "Anfrage abgelehnt."}, 403)
        sitzungen.pop(_id(request), None)
        r = antwort({"ok": True})
        weg(r, C_SITZUNG)
        return r

    # --- Verwaltung ---

    def f2b_stand() -> dict | None:
        """Stand von fail2ban (Dienst fail2ban im Stack, f2b.sh dienst); None: kein fail2ban oder Stand veraltet"""
        datei = os.getenv("RELAY_F2B_DATEI", "")
        try:
            j = json.loads((Path(datei).parent / "sperren.json").read_text("utf-8")) if datei else {}
            return j if j.get("an") and time.time() - j["zeit"] < 60 else None
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return None

    wunsch_datei = Path(os.getenv("RELAY_UPDATE_WUNSCH", "/wunsch/update.json"))
    stand_datei = Path(os.getenv("RELAY_UPDATE_STAND", "/stand/update.json"))

    def lesen(pfad: Path) -> dict:
        try:
            d = json.loads(pfad.read_text("utf-8"))
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def update_stand() -> dict | None:
        """Zustand des Dienstes update; None: es gibt ihn im Stack nicht"""
        d = lesen(stand_datei)
        if not d:
            return None
        w = lesen(wunsch_datei)
        try:
            alt = time.time() - float(d.get("zeit", 0)) > 1800      # ein Update dauert höchstens Minuten
        except (TypeError, ValueError):
            alt = True
        return {"auto": w.get("auto") is not False, "alt": alt,
                **{k: str(d.get(k) or "") for k in ("version", "ziel", "stand")}}

    def stand_dict(s: dict) -> dict:
        k = apns.keys.current()
        geraete = besitz.anzahl()
        return {
            "name": s["name"], "adresse": e.public_url, "limit": limit_minute,
            "apns": {"quelle": k["source"], "key_id": k["key_id"], "team_id": k["team_id"], "env": k["env"],
                     "hochgeladen": int(apns.keys.key_path.stat().st_mtime) if k["source"] == "upload" else None} if k else None,
            "fcm": fcm.info(), "sperren": f2b_stand(), "update": update_stand(),
            "installationen": [{**i, "geraete": geraete.get(i["id"], 0)} for i in
                               sorted(inst.liste(), key=lambda i: (i["gesperrt"], i["name"].lower()))]}

    async def stand(_: web.Request, s: dict) -> web.Response:
        return antwort(stand_dict(s))

    async def apns_setzen(request: web.Request, s: dict) -> web.Response:
        d = await koerper(request)
        pem = d.get("pem")
        if pem is not None and not isinstance(pem, str):
            raise ValueError("Bitte die .p8-Datei auswählen")
        apns.keys.save(pem.encode() if pem else None, str(d.get("key_id", "")), str(d.get("team_id", "")),
                       str(d.get("env") or "auto"))
        return antwort(stand_dict(s))

    async def apns_loeschen(_: web.Request, s: dict) -> web.Response:
        apns.keys.delete()
        return antwort(stand_dict(s))

    async def fcm_setzen(request: web.Request, s: dict) -> web.Response:
        d = pruefe_fcm((await koerper(request)).get("json"))
        _schreiben(Path(fcm.path), json.dumps(d))
        log.info("FCM-Schlüssel gespeichert (Projekt %s)", d["project_id"])
        return antwort(stand_dict(s))

    async def fcm_loeschen(_: web.Request, s: dict) -> web.Response:
        Path(fcm.path).unlink(missing_ok=True)
        log.info("FCM-Schlüssel gelöscht")
        return antwort(stand_dict(s))

    async def pruefen(request: web.Request, _: dict) -> web.Response:
        """Schlüssel beim Anbieter probieren, ohne ein Gerät anzusprechen."""
        art = (await koerper(request)).get("art")
        try:
            if art == "apns":
                if not apns.configured:
                    raise ValueError("Es ist kein APNs-Schlüssel hinterlegt.")
                # erfundenes Token: BadDeviceToken heißt, dass Apple den Schlüssel angenommen hat
                status, text = await apns.send_app("0" * 64, {"aps": {"content-available": 1}}, False, False)
                if status == 400 and "BadDeviceToken" in text:
                    return antwort({"ok": True, "text": "Apple nimmt den Schlüssel an."})
                m = re.search(r'"reason"\s*:\s*"(\w+)"', text)
                return antwort({"ok": False, "text": f"Apple antwortet {status} {m.group(1) if m else ''}".strip()})
            if art == "fcm":
                if not fcm.configured:
                    raise ValueError("Es ist kein FCM-Schlüssel hinterlegt.")
                await fcm.anmelden()
                return antwort({"ok": True, "text": "Google nimmt den Schlüssel an."})
        except ValueError:
            raise
        except Exception as f:  # noqa: BLE001 – Netz oder Ablehnung
            log.warning("Prüfung %s gescheitert: %s", art, type(f).__name__)
            return antwort({"ok": False, "text": "Google lehnt den Schlüssel ab." if isinstance(f, RuntimeError)
                            and art == "fcm" else "Der Anbieter ist nicht erreichbar."})
        raise ValueError("art: apns oder fcm")

    async def neu(request: web.Request, s: dict) -> web.Response:
        id_, schluessel = inst.neu(str((await koerper(request)).get("name") or ""))
        log.info("Installation %s angelegt (Oberfläche)", id_)
        return antwort({"id": id_, "schluessel": schluessel, "stand": stand_dict(s)})

    async def sperren(request: web.Request, s: dict) -> web.Response:
        id_ = request.match_info["id"]
        if not inst.sperren(id_):
            return antwort({"fehler": "Diese Anlage gibt es nicht."}, 404)
        log.info("Installation %s gesperrt (Oberfläche)", id_)
        return antwort(stand_dict(s))

    async def update(request: web.Request, s: dict) -> web.Response:
        d = await koerper(request)
        w = lesen(wunsch_datei)
        if isinstance(d.get("auto"), bool):
            w["auto"] = d["auto"]
        elif d.get("jetzt") is True:
            w["jetzt"] = int(time.time())
        else:
            raise ValueError("Anfrage nicht lesbar.")
        _schreiben(wunsch_datei, json.dumps(w), 0o644)      # der Dienst update liest ohne Sonderrechte
        log.info("Update: %s", "jetzt" if "jetzt" in d else "automatisch " + ("an" if w["auto"] else "aus"))
        return antwort(stand_dict(s))

    r = app.router
    r.add_get("/", seite)
    r.add_get("/auth/start", start)
    r.add_get("/auth/callback", callback)
    r.add_post("/auth/abmelden", abmelden)
    r.add_get("/verwaltung/stand", geschuetzt(stand))
    r.add_put("/verwaltung/apns", geschuetzt(apns_setzen))
    r.add_delete("/verwaltung/apns", geschuetzt(apns_loeschen))
    r.add_put("/verwaltung/fcm", geschuetzt(fcm_setzen))
    r.add_delete("/verwaltung/fcm", geschuetzt(fcm_loeschen))
    r.add_post("/verwaltung/pruefen", geschuetzt(pruefen))
    r.add_post("/verwaltung/installationen", geschuetzt(neu))
    r.add_post("/verwaltung/installationen/{id:[0-9a-f]{8}}/sperren", geschuetzt(sperren))
    r.add_put("/verwaltung/update", geschuetzt(update))
    log.info("Oberfläche unter %s (Anmeldung über %s, Gruppe %s)", e.public_url, e.issuer, e.gruppe)
    return True
