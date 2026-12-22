"""
telrise-push-relay
==============

Kleiner Dienst neben Flexisip. Flexisip ruft für jeden Anruf an ein schlafendes iPhone/iPad
die `external-push-uri` auf (statt selbst mit APNs zu sprechen). Der Relay entscheidet dann:

  1. Ist das Gerät per Local-Push-Extension verbunden (= im Heim-WLAN)?
     -> Anruf direkt über die TCP-Verbindung melden (kein Internet / APNs nötig).
  2. Sonst -> VoIP-Push (PushKit) über APNs (HTTP/2, Token-Auth mit .p8-Schlüssel).

Endpunkte
---------
  HTTP  :8092  GET/POST /push   (von Flexisip, nur an 127.0.0.1 binden)
               GET      /health
               GET      /devices (Diagnose: verbundene Local-Push-Geräte)
  TCP   :5072  Local-Push-Kanal (zeilenbasiertes JSON, siehe softphone/Shared/SharedConfig.swift)
  Datei outbox/*.json  Mitteilungen an die App (schreibt telrise, z.B. „gehalten – übernehmen“)

Verwaltet wird der Relay in telrise (Tab "Softphone"). Beide teilen sich das Volume RELAY_DATA_DIR:
  apns/AuthKey.p8, apns/apns.json   APNs-Schlüssel (schreibt telrise, liest der Relay bei jeder Änderung neu)
  localpush-secret                  Secret für den Local-Push-Kanal (schreibt telrise; sonst RELAY_LOCALPUSH_SECRET)
  status.json                       Lebenszeichen, verbundene Geräte, letzter APNs-Versand (schreibt der Relay)
  zentrale/                         Weiterleitung an den zentralen Push-Dienst ohne eigenen APNs-Schlüssel
                                    (weiterleitung.py; zentrale.json und geraete.json schreibt telrise)

Konfiguration über Umgebungsvariablen (siehe docker-compose.yml).
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import secrets
import sys
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

import httpx
import jwt
from aiohttp import web
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import load_pem_private_key

import pushenc
import weiterleitung
import zentrale

log = logging.getLogger("relay")

# ---------------------------------------------------------------------------
# Konfiguration
# ---------------------------------------------------------------------------


@dataclass
class Config:
    http_host: str = os.getenv("RELAY_HTTP_HOST", "127.0.0.1")
    http_port: int = int(os.getenv("RELAY_HTTP_PORT", "8092"))
    lp_host: str = os.getenv("RELAY_LOCALPUSH_HOST", "0.0.0.0")
    lp_port: int = int(os.getenv("RELAY_LOCALPUSH_PORT", "5072"))
    lp_secret: str = os.getenv("RELAY_LOCALPUSH_SECRET", "")
    apns_key_path: str = os.getenv("APNS_KEY_PATH", "/run/secrets/apns.p8")
    apns_key_id: str = os.getenv("APNS_KEY_ID", "")
    apns_team_id: str = os.getenv("APNS_TEAM_ID", "")
    apns_bundle_id: str = os.getenv("APNS_BUNDLE_ID", "org.telrise.softphone")
    # "auto": Umgebung aus Flexisip-Parametern (apns.dev / apns) ableiten
    apns_env: str = os.getenv("APNS_ENV", "auto")
    # Wie lange auf ein ACK der Extension gewartet wird, bevor zusätzlich APNs probiert wird
    lp_ack_timeout: float = float(os.getenv("RELAY_LOCALPUSH_ACK_TIMEOUT", "2.0"))
    # Gemeinsames Volume mit telrise (Schlüssel, Secret, Status)
    data_dir: str = os.getenv("RELAY_DATA_DIR", "/data")
    # Android: FCM über die HTTP-v1-API mit einem Dienstkonto (Datei read-only eingebunden)
    # Leer = <RELAY_DATA_DIR>/fcm/firebase-sa.json (telrise legt die Datei dort ab, wie den APNs-Schlüssel)
    fcm_sa_path: str = os.getenv("FCM_SERVICE_ACCOUNT", "")
    fcm_project: str = os.getenv("FCM_PROJECT", "softphone-3f8d8")
    # Nur fuer Tests: FCM-Attrappe statt Google (leer = Google)
    fcm_url: str = os.getenv("FCM_URL", "")
    # Rolle: "oertlich" (wie bisher, neben Kamailio), "zentral" (zentraler Push-Dienst, zentrale.py) oder "rand"
    # (Rand-Proxy R1, Pushes im Notbetrieb: Zugang und Geräteschlüssel aus rand_dir, siehe RandPush)
    rolle: str = os.getenv("RELAY_ROLLE", "") or "oertlich"
    # Rolle rand: Dateien des Abrufs (push.json, geraete.json; nur lesen)
    rand_dir: str = os.getenv("RELAY_RAND_DIR", "/data/wg/rand")
    # Zentraler Push-Dienst, an den der oertliche Relay ohne eigenen APNs-Schluessel weiterreicht
    zentrale_url: str = os.getenv("PUSH_ZENTRALE_URL", "")
    # Nur fuer Tests: APNs-Attrappe statt der Apple-Hosts (leer = Apple)
    apns_url: str = os.getenv("APNS_URL", "")
    # Rolle zentral: Pushes je Installation und gleitender Minute, Tage bis ein Token ohne Push frei wird
    limit_minute: int = int(os.getenv("RELAY_LIMIT_MINUTE", "120"))
    token_tage: int = int(os.getenv("RELAY_TOKEN_TAGE", "90"))
    # Rolle zentral: Absender, deren X-Forwarded-For gilt (Reverse-Proxy davor)
    proxy_netze: list = field(default_factory=lambda: [n.strip() for n in os.getenv(
        "RELAY_PROXY_NETZE", "10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,127.0.0.0/8").split(",") if n.strip()])

    def secret(self) -> str:
        """Local-Push-Secret: aus telrise (Datei im Volume), sonst aus der Umgebung."""
        try:
            v = (Path(self.data_dir) / "localpush-secret").read_text().strip()
            if v:
                return v
        except OSError:
            pass
        return self.lp_secret


# ---------------------------------------------------------------------------
# APNs-Zugangsdaten: hochgeladen (Volume) oder aus Umgebungsvariablen
# ---------------------------------------------------------------------------

ID_RE = re.compile(r"^[A-Z0-9]{10}$")


class KeyError_(ValueError):
    pass


def validate_p8(pem: bytes) -> str:
    """Prüft, dass es ein EC-P-256-Schlüssel im PEM-Format ist (wie Apple ihn liefert)."""
    text = pem.decode("utf-8", errors="strict").strip()
    if "BEGIN PRIVATE KEY" not in text:
        raise KeyError_("Keine .p8-Datei (PEM 'BEGIN PRIVATE KEY' fehlt)")
    try:
        key = load_pem_private_key(text.encode(), password=None)
    except Exception as e:  # noqa: BLE001
        raise KeyError_(f"Schlüssel nicht lesbar: {e}") from e
    if not isinstance(key, ec.EllipticCurvePrivateKey) or key.curve.name != "secp256r1":
        raise KeyError_("Kein APNs-Schlüssel (erwartet EC P-256)")
    return text + "\n"


class KeyStore:
    """Liefert Key-ID, Team-ID, Umgebung und PEM. Hochgeladene Daten haben Vorrang vor ENV."""

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.dir = Path(cfg.data_dir) / "apns"
        self.meta_path = self.dir / "apns.json"
        self.key_path = self.dir / "AuthKey.p8"
        self._bump = 0

    @property
    def version(self) -> tuple:
        """Ändert sich mit jeder Änderung der Dateien (auch durch telrise) -> APNs-Client erneuert sein JWT."""
        def mt(p: Path) -> float:
            try:
                return p.stat().st_mtime_ns
            except OSError:
                return 0
        return (mt(self.key_path), mt(self.meta_path), self._bump)

    def _meta(self) -> dict:
        try:
            return json.loads(self.meta_path.read_text())
        except (OSError, ValueError):
            return {}

    @property
    def source(self) -> str:
        if self.key_path.exists() and self._meta().get("key_id"):
            return "upload"
        if self.cfg.apns_key_id and self.cfg.apns_team_id and os.path.exists(self.cfg.apns_key_path):
            return "env"
        return "none"

    def current(self) -> dict | None:
        src = self.source
        if src == "upload":
            m = self._meta()
            return {"key_id": m["key_id"], "team_id": m["team_id"], "env": m.get("env", "auto"),
                    "pem": self.key_path.read_text(), "source": src, "uploaded": m.get("uploaded")}
        if src == "env":
            with open(self.cfg.apns_key_path) as f:
                pem = f.read()
            return {"key_id": self.cfg.apns_key_id, "team_id": self.cfg.apns_team_id, "env": self.cfg.apns_env,
                    "pem": pem, "source": src, "uploaded": None}
        return None

    def save(self, pem: bytes | None, key_id: str, team_id: str, env: str) -> None:
        key_id, team_id = key_id.strip().upper(), team_id.strip().upper()
        if not ID_RE.match(key_id):
            raise KeyError_("Key-ID muss aus 10 Zeichen A–Z/0–9 bestehen")
        if not ID_RE.match(team_id):
            raise KeyError_("Team-ID muss aus 10 Zeichen A–Z/0–9 bestehen")
        if env not in ("auto", "sandbox", "production"):
            raise KeyError_("Umgebung muss auto, sandbox oder production sein")
        self.dir.mkdir(parents=True, exist_ok=True)
        if pem is not None:
            text = validate_p8(pem)
            tmp = self.key_path.with_suffix(".tmp")
            tmp.write_text(text)
            os.chmod(tmp, 0o600)
            tmp.replace(self.key_path)
        elif not self.key_path.exists():
            raise KeyError_("Bitte die .p8-Datei auswählen")
        meta = {"key_id": key_id, "team_id": team_id, "env": env,
                "uploaded": time.strftime("%Y-%m-%d %H:%M:%S")}
        tmp = self.meta_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(meta))
        tmp.replace(self.meta_path)
        self._bump += 1
        log.info("APNs-Schlüssel %s (Team %s, %s) gespeichert", key_id, team_id, env)

    def delete(self) -> None:
        for p in (self.key_path, self.meta_path):
            try:
                p.unlink()
            except FileNotFoundError:
                pass
        self._bump += 1
        log.info("Hochgeladener APNs-Schlüssel gelöscht")


# ---------------------------------------------------------------------------
# Rolle rand (Rand-Proxy R1): Zugang aus <rand_dir>/push.json, geschrieben vom Abruf (standort_abruf.py) aus dem Block
# "rand" von telrise: {"apns_key", "key_id", "team_id", "env"} (eigener APNs-Schlüssel der Anlage) oder
# {"zentrale_url", "schluessel"} (zentraler Push-Dienst) oder null (kein Push). Nur lesen, neu bei geänderter mtime.
# ---------------------------------------------------------------------------


class RandPush:
    def __init__(self, cfg: Config):
        self.pfad = Path(cfg.rand_dir) / "push.json"
        self._mtime: int | None = None
        self._daten: dict = {}
        self._gewarnt = False

    def mtime(self) -> int:
        try:
            return self.pfad.stat().st_mtime_ns
        except OSError:
            return 0

    def lesen(self) -> dict:
        mt = self.mtime()
        if mt != self._mtime:
            self._mtime = mt
            self._daten = {}
            if mt:
                try:
                    roh = json.loads(self.pfad.read_text())
                    self._daten = roh if isinstance(roh, dict) else {}
                    self._gewarnt = False
                except (OSError, ValueError) as e:
                    if not self._gewarnt:
                        log.warning("%s unlesbar: %s", self.pfad, type(e).__name__)
                        self._gewarnt = True
        return self._daten


class RandKeyStore(KeyStore):
    """APNs-Zugang aus push.json (nur lesen). Ungültige Werte gelten als „kein Zugang“."""

    def __init__(self, cfg: Config, quelle: RandPush | None = None):
        super().__init__(cfg)
        self.quelle = quelle or RandPush(cfg)

    @property
    def version(self) -> tuple:
        return (self.quelle.mtime(), self._bump)

    def current(self) -> dict | None:
        d = self.quelle.lesen()
        pem, kid, tid = d.get("apns_key"), d.get("key_id"), d.get("team_id")
        if not (isinstance(pem, str) and "BEGIN PRIVATE KEY" in pem and isinstance(kid, str) and ID_RE.match(kid)
                and isinstance(tid, str) and ID_RE.match(tid)):
            return None
        env = d.get("env") if d.get("env") in ("auto", "sandbox", "production") else "auto"
        return {"key_id": kid, "team_id": tid, "env": env, "pem": pem, "source": "rand", "uploaded": None}

    @property
    def source(self) -> str:
        return "rand" if self.current() else "none"

    def save(self, pem, key_id, team_id, env) -> None:
        raise KeyError_("Am Rand kommt der Schlüssel aus dem Abruf")

    def delete(self) -> None:
        raise KeyError_("Am Rand kommt der Schlüssel aus dem Abruf")


class RandZentrale(weiterleitung.Zentrale):
    """Zentraler Push-Dienst mit Adresse und Schlüssel aus push.json (statt PUSH_ZENTRALE_URL und zentrale.json)."""

    def __init__(self, cfg: Config, quelle: RandPush | None = None):
        super().__init__("", Path(cfg.data_dir) / "zentrale")
        self.quelle = quelle or RandPush(cfg)

    def _laden(self) -> str:
        d = self.quelle.lesen()
        url, sl = d.get("zentrale_url"), d.get("schluessel")
        if not (isinstance(url, str) and url.startswith(("https://", "http://")) and isinstance(sl, str) and sl.strip()):
            self.url = ""
            return ""
        self.url = url.strip().rstrip("/")
        return sl.strip()

    @property
    def aktiv(self) -> bool:
        return bool(self._laden()) and bool(self.url)


# ---------------------------------------------------------------------------
# Token-Normalisierung
# ---------------------------------------------------------------------------

HEX_RE = re.compile(r"[0-9a-fA-F]{32,}")


def voip_payload(call: dict) -> dict:
    """VoIP-Push genau wie Flexisip ihn baut (pushnotification/apple/apple-request.cc, PushType::VoIP): liblinphone
    liest "call-id" und "uuid" aus "aps". Liegt die Call-ID nur auf oberster Ebene, legt liblinphone einen Anruf
    ohne Call-ID an und das INVITE wird ein zweiter Anruf - CallKit zeigt dann einen Anruf, der beim Annehmen den
    echten beendet (603 Decline) bzw. nach der Annahme an einem anderen Gerät noch ~10 s weiterklingelt."""
    # Flexisip uebernimmt +sip.instance samt Anfuehrungszeichen ("<urn:uuid:...>") - im JSON ohne
    uid = call.get("uuid", "").strip().strip('"')
    return {
        "aps": {
            "sound": "",
            "loc-key": "IC_MSG",
            "loc-args": [call.get("display-name") or call.get("from-uri", "")],
            "call-id": call["call-id"],
            "uuid": uid,
            "send-time": time.strftime("%Y-%m-%d %H:%M:%S"),
            **({"cancel": True} if call.get("cancel") else {}),
        },
        "from-uri": call.get("from-uri", ""),
        "display-name": call.get("display-name", ""),
        "pn_ttl": 30,
        "customPayload": {},
        # verschluesselter Name und Nummer (pushenc); from-uri, display-name und loc-args sind dann leer
        **({"enc": call["enc"]} if call.get("enc") else {}),
        # zusaetzlich oben (aeltere Auswertungen)
        "call-id": call["call-id"],
        # Video angeboten: CallKit meldet einen Videoanruf (iOS holt die App nach dem Annehmen nach vorn)
        **({"video": True} if call.get("video") else {}),
        # Anruf ist woanders angenommen bzw. abgebrochen (CANCEL der CME): App beendet den CallKit-Anruf
        **({"cancel": True} if call.get("cancel") else {}),
    }


def anrufername(hexa: str) -> str:
    """Anzeigename aus dem From, von Kamailio hexadezimal übergeben: noch mit Anführungszeichen und \\ davor"""
    try:
        name = bytes.fromhex(hexa).decode("utf-8", "replace").strip()
    except ValueError:
        return ""
    if len(name) > 1 and name[0] == name[-1] == '"':
        name = re.sub(r"\\(.)", r"\1", name[1:-1])
    return name.strip()


def voip_token(raw: str) -> str | None:
    """Extrahiert den VoIP-Token (hex) aus den verschiedenen Formaten.

    Flexisip/liblinphone (RFC 8599):  pn-prid = "<remote>:remote&<voip>:voip" oder "<voip>:voip"
    App/Extension:                      "<hex>" oder "<hex>:voip"
    """
    if not raw:
        return None
    raw = raw.strip()
    parts = [p for p in re.split(r"[&]", raw) if p]
    for p in parts:
        if p.endswith(":voip"):
            m = HEX_RE.search(p)
            if m:
                return m.group(0).lower()
    m = HEX_RE.search(raw)
    return m.group(0).lower() if m else None


# ---------------------------------------------------------------------------
# Local Push
# ---------------------------------------------------------------------------


@dataclass
class LocalDevice:
    token: str
    writer: asyncio.StreamWriter
    peer: str
    since: float = field(default_factory=time.time)
    last_seen: float = field(default_factory=time.time)
    acks: dict[str, asyncio.Future] = field(default_factory=dict)


class LocalPushHub:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.devices: dict[str, LocalDevice] = {}
        self.last_push: dict = {}

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        peer = "%s:%s" % (writer.get_extra_info("peername") or ("?", 0))[:2]
        dev: LocalDevice | None = None
        log.info("local-push: Verbindung von %s", peer)
        try:
            while True:
                line = await asyncio.wait_for(reader.readline(), timeout=180)
                if not line:
                    break
                if len(line) > 16384:
                    break
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError:
                    continue
                t = msg.get("type")
                if t == "hello":
                    secret = self.cfg.secret()
                    if secret and not secrets.compare_digest(str(msg.get("secret", "")), secret):
                        await self._send(writer, {"type": "error", "reason": "bad secret"})
                        log.warning("local-push: falsches Secret von %s", peer)
                        break
                    tok = voip_token(str(msg.get("token", "")))
                    if not tok:
                        await self._send(writer, {"type": "error", "reason": "no token"})
                        break
                    old = self.devices.get(tok)
                    if old and old.writer is not writer:
                        old.writer.close()
                    dev = LocalDevice(token=tok, writer=writer, peer=peer)
                    self.devices[tok] = dev
                    await self._send(writer, {"type": "ok"})
                    log.info("local-push: Gerät %s… angemeldet (%s)", tok[:10], peer)
                elif t == "ping":
                    if dev:
                        dev.last_seen = time.time()
                    await self._send(writer, {"type": "pong"})
                elif t == "ack" and dev:
                    fut = dev.acks.pop(str(msg.get("call-id", "")), None)
                    if fut and not fut.done():
                        fut.set_result(True)
        except (asyncio.TimeoutError, ConnectionError, asyncio.IncompleteReadError):
            pass
        finally:
            if dev and self.devices.get(dev.token) is dev:
                del self.devices[dev.token]
                log.info("local-push: Gerät %s… getrennt", dev.token[:10])
            writer.close()

    @staticmethod
    async def _send(writer: asyncio.StreamWriter, obj: dict):
        writer.write((json.dumps(obj) + "\n").encode())
        await writer.drain()

    async def notify(self, token: str, call: dict) -> bool:
        """True, wenn die Extension den Anruf bestätigt hat."""
        dev = self.devices.get(token)
        if not dev:
            return False
        fut = asyncio.get_running_loop().create_future()
        dev.acks[call["call-id"]] = fut
        try:
            await self._send(dev.writer, {"type": "call", **call})
            await asyncio.wait_for(fut, timeout=self.cfg.lp_ack_timeout)
            return True
        except (asyncio.TimeoutError, ConnectionError) as e:
            log.warning("local-push: keine Bestätigung von %s… (%s)", token[:10], type(e).__name__)
            dev.acks.pop(call["call-id"], None)
            return False


# ---------------------------------------------------------------------------
# APNs
# ---------------------------------------------------------------------------


FCM_SCOPE = "https://www.googleapis.com/auth/firebase.messaging"


def fcm_body(token: str, data: dict[str, str]) -> dict:
    """Nachricht für FCM v1. Nur Datenfelder (Strings), hohe Priorität; die App zeigt Anruf bzw. Nachricht selbst.
    Anrufe gelten 30 s, Chat-Nachrichten einen Tag (Gerät gerade ohne Netz)."""
    return {
        "message": {
            "token": token,
            "data": {k: str(v) for k, v in data.items()},
            "android": {"priority": "high", "ttl": "86400s" if data.get("type") == "chat" else "30s"},
        }
    }


class FCMSender:
    """Sendet Anrufe an Android-Geräte (pn-provider=fcm). Zugangsdaten: Dienstkonto-JSON aus Firebase."""

    def __init__(self, cfg: Config):
        self.path = cfg.fcm_sa_path or str(Path(cfg.data_dir) / "fcm" / "firebase-sa.json")
        self.url = (cfg.fcm_url or "https://fcm.googleapis.com").rstrip("/")
        self._sa: dict | None = None
        self._mtime: float = 0.0
        self._access: str = ""
        self._exp: float = 0.0
        self.last_result = ""

    def _account(self) -> dict | None:
        """Dienstkonto laden; bei geänderter Datei neu einlesen (Upload in telrise wirkt ohne Neustart)."""
        try:
            mtime = os.path.getmtime(self.path)
        except OSError:
            self._sa, self._mtime, self._access = None, 0.0, ""
            return None
        if self._sa is None or mtime != self._mtime:
            with open(self.path) as f:
                sa = json.load(f)
            ok = sa.get("type") == "service_account" and sa.get("private_key") and sa.get("client_email")
            self._sa = sa if ok else None
            self._mtime = mtime
            self._access = ""
        return self._sa

    @property
    def configured(self) -> bool:
        return self._account() is not None

    def info(self) -> dict | None:
        sa = self._account()
        return {"projekt": str(sa.get("project_id", "")), "hochgeladen": int(self._mtime)} if sa else None

    async def anmelden(self) -> None:
        """Schlüssel bei Google probieren (RuntimeError: abgelehnt)"""
        self._access = ""
        async with httpx.AsyncClient(timeout=10) as client:
            await self._access_token(client)

    async def _access_token(self, client: httpx.AsyncClient) -> str:
        now = time.time()
        if self._access and now < self._exp - 300:
            return self._access
        sa = self._account()
        aud = sa.get("token_uri", "https://oauth2.googleapis.com/token")
        assertion = jwt.encode(
            {"iss": sa["client_email"], "scope": FCM_SCOPE, "aud": aud, "iat": int(now), "exp": int(now) + 3600},
            sa["private_key"], algorithm="RS256")
        r = await client.post(aud, data={"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                                          "assertion": assertion})
        if r.status_code != 200:
            raise RuntimeError(f"OAuth {r.status_code}: {r.text[:200]}")
        j = r.json()
        self._access = j["access_token"]
        self._exp = now + int(j.get("expires_in", 3600))
        return self._access

    async def send(self, token: str, project: str, data: dict[str, str]) -> tuple[int, str]:
        """project leer: das Projekt des Schlüssels"""
        project = project or str((self._account() or {}).get("project_id", ""))
        async with httpx.AsyncClient(timeout=10) as client:
            access = await self._access_token(client)
            r = await client.post(
                f"{self.url}/v1/projects/{project}/messages:send",
                headers={"Authorization": f"Bearer {access}"}, json=fcm_body(token, data))
            return r.status_code, r.text


class APNs:
    def __init__(self, cfg: Config, keys: "KeyStore | None" = None):
        self.cfg = cfg
        self.keys = keys or KeyStore(cfg)
        self._jwt: tuple[float, tuple, str] | None = None   # (Zeit, KeyStore-Version, Token)
        self.last_result: str = ""
        self.client = httpx.AsyncClient(http2=True, timeout=10)

    @property
    def configured(self) -> bool:
        try:
            return self.keys.current() is not None
        except OSError:
            return False

    @property
    def env(self) -> str:
        cur = self.keys.current()
        return cur["env"] if cur else self.cfg.apns_env

    def _token(self) -> str:
        now = time.time()
        if self._jwt and self._jwt[1] == self.keys.version and now - self._jwt[0] < 45 * 60:   # Apple: 20–60 min
            return self._jwt[2]
        cur = self.keys.current()
        if cur is None:
            raise RuntimeError("APNs nicht konfiguriert")
        tok = jwt.encode(
            {"iss": cur["team_id"], "iat": int(now)},
            cur["pem"],
            algorithm="ES256",
            headers={"kid": cur["key_id"]},
        )
        self._jwt = (now, self.keys.version, tok)
        return tok

    def _basis(self, sandbox: bool) -> str:
        if self.cfg.apns_url:
            return self.cfg.apns_url.rstrip("/")
        return "https://api.sandbox.push.apple.com" if sandbox else "https://api.push.apple.com"

    async def send_voip(self, token: str, call: dict, sandbox: bool, bundle: str = "") -> tuple[int, str]:
        payload = voip_payload(call)
        r = await self.client.post(
            f"{self._basis(sandbox)}/3/device/{token}",
            json=payload,
            headers={
                "authorization": f"bearer {self._token()}",
                "apns-topic": f"{bundle or self.cfg.apns_bundle_id}.voip",
                "apns-push-type": "voip",
                "apns-priority": "10",
                "apns-expiration": "0",
            },
        )
        return r.status_code, r.text

    async def send_app(self, token: str, payload: dict, sandbox: bool, alert: bool = True,
                       collapse: str = "", bundle: str = "") -> tuple[int, str]:
        """Normaler Push an die App (Topic = Bundle-ID): Mitteilung (alert) oder still (background)."""
        headers = {
            "authorization": f"bearer {self._token()}",
            "apns-topic": bundle or self.cfg.apns_bundle_id,
            "apns-push-type": "alert" if alert else "background",
            "apns-priority": "10" if alert else "5",
            "apns-expiration": str(int(time.time()) + 120),
        }
        if collapse:
            headers["apns-collapse-id"] = collapse[:64]
        r = await self.client.post(f"{self._basis(sandbox)}/3/device/{token}", json=payload, headers=headers)
        return r.status_code, r.text


RE_BUNDLE = re.compile(r"[A-Za-z0-9-]{1,60}(?:\.[A-Za-z0-9-]{1,60}){1,8}")


def bundle_aus(app_id: str) -> str:
    """Kennung der App aus pn-param "<Team>.<Bundle-ID>.voip" (steht in der Anmeldung jeder iOS-App); leer = APNS_BUNDLE_ID.
    So bekommen Apps mit verschiedenen Kennungen (Umstellung, eigener Build) beide ihren Push."""
    m = re.fullmatch(r"[A-Z0-9]{10}\.(.+)\.voip", app_id or "")
    return m.group(1) if m and RE_BUNDLE.fullmatch(m.group(1)) else ""


# ---------------------------------------------------------------------------
# Aufträge von telrise (Mitteilungen, z.B. gehaltene Gespräche): Dateien in RELAY_DATA_DIR/outbox
# ---------------------------------------------------------------------------


async def outbox_loop(cfg: Config, apns: APNs, every: float = 1.0, fcm: "FCMSender | None" = None,
                      weiter: "weiterleitung.Zentrale | None" = None) -> None:
    box = Path(cfg.data_dir) / "outbox"
    weiter = weiter or weiterleitung.Zentrale(cfg.zentrale_url, Path(cfg.data_dir) / "zentrale")
    abmeldungen: set[asyncio.Task] = set()   # laufen nebenher, Mitteilungen warten nicht darauf
    while True:
        await asyncio.sleep(every)
        try:
            files = sorted(box.glob("*.json"))
        except OSError:
            continue
        for f in files:
            try:
                job = json.loads(f.read_text())
            except (OSError, ValueError):
                job = None
            abmelden = isinstance(job, dict) and job.get("art") == "abmelden"
            if abmelden and _zahl(job.get("ab")) > time.time():
                continue                        # Wiederholung noch nicht fällig: liegen lassen
            try:
                f.unlink()
            except OSError:
                pass
            if abmelden:
                # Gerät in telrise gelöscht: Tokens bei der Zentrale freigeben (eilt nicht, gilt auch verspätet)
                t = asyncio.create_task(abmelden_auftrag(weiter, job, box))
                abmeldungen.add(t)
                t.add_done_callback(abmeldungen.discard)
                continue
            if not job or time.time() - float(job.get("time", 0)) > 60:
                continue
            if job.get("provider") == "fcm":
                # Android (gehaltene Gespraeche): Datennachricht per FCM
                if (fcm is None or not fcm.configured) and weiter.aktiv:
                    tok = str(job.get("token", ""))
                    status, _ = await weiter.fcm(tok, job.get("data", {}))
                    log.info("Mitteilung (FCM) über die Zentrale an %s… -> %s", tok[:10], status)
                    continue
                if fcm is None or not fcm.configured:
                    log.warning("Mitteilung per FCM nicht moeglich: kein FCM-Schluessel")
                    continue
                tok = str(job.get("token", ""))
                try:
                    status, text = await fcm.send(tok, cfg.fcm_project, job.get("data", {}))
                    log.info("Mitteilung (FCM, %s) an %s… -> %s %s", job.get("data", {}).get("type", ""),
                             tok[:10], status, text[:120])
                except Exception as e:  # noqa: BLE001
                    log.warning("Mitteilung per FCM an %s… fehlgeschlagen: %s", tok[:10], e)
                continue
            token = str(job.get("token", ""))
            alert = job.get("type") != "background"
            sandbox = job.get("env") == "sandbox"
            bundle = str(job.get("bundle") or "")
            if not RE_BUNDLE.fullmatch(bundle):
                bundle = ""
            if not apns.configured:
                if weiter.aktiv:
                    status, _ = await weiter.app(token, job.get("payload", {}), "sandbox" if sandbox else "prod",
                                                 alert, job.get("collapse", ""))
                    log.info("Mitteilung (%s) über die Zentrale an %s… -> %s", "alert" if alert else "still",
                             token[:10], status)
                continue
            try:
                status, text = await apns.send_app(token, job.get("payload", {}), sandbox, alert, job.get("collapse", ""),
                                                   bundle)
                if status == 400 and "BadDeviceToken" in text:
                    sandbox = not sandbox
                    status, text = await apns.send_app(token, job.get("payload", {}), sandbox, alert,
                                                       job.get("collapse", ""), bundle)
                log.info("Mitteilung (%s, %s) an %s… -> %s %s", "alert" if alert else "still",
                         "sandbox" if sandbox else "prod", token[:10], status, text[:120])
            except Exception as e:  # noqa: BLE001
                log.warning("Mitteilung an %s… fehlgeschlagen: %s", token[:10], e)


ENC_HOECHSTENS = 1024        # Grenze der Zentrale für "enc"
TEXT_HOECHSTENS = 200        # Grenze der Zentrale für call-id, display-name und from-uri


def verschluesselt(gkey: bytes, call: dict) -> dict:
    """Anruf mit Name und Nummer nur in "enc". Gekürzt, damit die Zentrale ihn annimmt: Call-ID (zugleich AAD)
    und Texte auf 200 Zeichen, bei vielen Mehrbyte-Zeichen weiter, bis "enc" höchstens 1024 Zeichen hat."""
    cid = call["call-id"][:TEXT_HOECHSTENS]
    name, uri = call["display-name"][:TEXT_HOECHSTENS], call["from-uri"][:TEXT_HOECHSTENS]
    while True:
        enc = pushenc.verschluesseln(gkey, cid, {"display-name": name, "from-uri": uri})
        if len(enc) <= ENC_HOECHSTENS or not (name or uri):
            break
        if len(name.encode()) >= len(uri.encode()):
            name = name[:len(name) * 4 // 5]
        else:
            uri = uri[:len(uri) * 4 // 5]
    return {**call, "call-id": cid, "from-uri": "", "display-name": "", "enc": enc}


ABMELDEN_PAUSEN = (60, 300, 1800, 1800)   # vor dem 2. bis 5. Versuch; danach aufgeben


def _zahl(wert) -> float:
    try:
        return float(wert or 0)
    except (TypeError, ValueError):
        return 0.0


def _auftrag_schreiben(box: Path, job: dict) -> None:
    box.mkdir(parents=True, exist_ok=True)
    ziel = box / f"abmelden-{time.time_ns()}-{secrets.token_hex(3)}.json"
    tmp = ziel.with_suffix(".tmp")
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        json.dump(job, f)
    tmp.replace(ziel)


async def abmelden_auftrag(weiter: "weiterleitung.Zentrale", job: dict, box: Path) -> None:
    """{"art": "abmelden", "instanz", "tokens"}: zugestellte VoIP-Tokens der Instanz und die übergebenen Tokens
    (Mitteilungen) bei der Zentrale abmelden. Erledigt ist ein Token mit 200 (abgemeldet) oder 403 (gehört einer
    anderen Installation); die übrigen kommen als neuer Auftrag mit "versuch" und "ab" zurück in die Outbox
    (höchstens 5 Versuche). Ohne Zentrale nichts zu tun."""
    instanz = pushenc.instanz_id(str(job.get("instanz", ""))) or str(job.get("instanz", ""))
    if not weiter.aktiv:
        weiter.vergessen(instanz)
        return
    tokens = weiter.tokens_von(instanz)
    for t in job.get("tokens") or []:
        if not isinstance(t, str) or not (t := t.strip()):
            continue
        if ":" not in t:
            t = t.lower()               # APNs; FCM-Tokens haben immer ":" und unterscheiden Groß/klein
        if t not in tokens and (zentrale.TOKEN_RE.fullmatch(t) or zentrale.FCM_TOKEN_RE.fullmatch(t)):
            tokens.append(t)
    offen = [t for t in tokens if await weiter.abmelden(t) not in (200, 403)]
    weiter.vergessen(instanz)
    if not offen:
        return
    versuch = int(_zahl(job.get("versuch"))) + 1
    if versuch >= 1 + len(ABMELDEN_PAUSEN):
        log.warning("Abmelden bei der Zentrale aufgegeben nach %d Versuchen: %d Token(s), z. B. %s…",
                    versuch, len(offen), offen[0][:8])
        return
    _auftrag_schreiben(box, {"time": time.time(), "art": "abmelden", "instanz": instanz, "tokens": offen,
                             "versuch": versuch, "ab": time.time() + ABMELDEN_PAUSEN[versuch - 1]})
    log.info("Abmelden bei der Zentrale: %d Token(s) offen, Versuch %d in %d s", len(offen), versuch + 1,
             ABMELDEN_PAUSEN[versuch - 1])


# ---------------------------------------------------------------------------
# HTTP (Flexisip external-push-uri)
# ---------------------------------------------------------------------------


def build_app(cfg: Config, hub: LocalPushHub, apns: APNs, fcm: "FCMSender | None" = None,
              weiter: "weiterleitung.Zentrale | None" = None) -> web.Application:
    app = web.Application()
    fcm = fcm or FCMSender(cfg)
    weiter = weiter or weiterleitung.Zentrale(cfg.zentrale_url, Path(cfg.data_dir) / "zentrale")
    laufend: set[asyncio.Task] = set()     # Weiterleitungen, die ein Abbruch des Aufrufers nicht stoppen darf
    rand = cfg.rolle == "rand"
    # Rolle rand: Geräteschlüssel aus dem Abruf; sonst schreibt sie telrise ins gemeinsame Volume
    geraete = pushenc.GeraeteSchluessel(Path(cfg.rand_dir) / "geraete.json" if rand
                                        else Path(cfg.data_dir) / "zentrale" / "geraete.json")

    async def push(request: web.Request) -> web.Response:
        q = dict(request.query)
        if request.method == "POST" and request.can_read_body:
            try:
                body = await request.post()
                q.update({k: str(v) for k, v in body.items()})
            except Exception:  # noqa: BLE001
                pass
        if hexa := q.pop("from-name-hex", ""):
            q["from-name"] = anrufername(hexa)
        # verschluesselt (App meldet telrise-enc=1 und telrise hat ihren Schluessel): Name und Nummer nicht ins Protokoll
        gkey = None
        if (rand or q.get("enc", "") == "1") and not q.get("cancel", ""):
            gkey = geraete.fuer(pushenc.instanz_id(q.get("uid", "")))
        if rand:
            # Rand: Name und Nummer nur verschlüsselt (Pflicht, egal was Kamailio schickt). Ohne Schlüssel des Geräts
            # (oder beim Abbruch) gehen sie gar nicht hinaus, auch nicht an Local Push oder FCM.
            if not gkey:
                for k in ("from-uri", "from-name", "display-name"):
                    q.pop(k, None)
        log.info("push-request: %s", {k: (v[:16] + "…" if k == "token" and len(v) > 16 else v)
                                      for k, v in q.items() if not ((gkey or rand) and k in ("from-uri", "from-name"))})

        if q.get("pn-provider", "") == "fcm":
            if rand:
                q = {k: v for k, v in q.items() if k not in ("from-uri", "from-name")}
            return await fcm_push(q)

        token = voip_token(q.get("token", "") or q.get("pn-prid", ""))
        if not token:
            return web.json_response({"error": "no voip token"}, status=400)

        call = {
            "call-id": q.get("call-id") or str(uuid.uuid4()),
            "from-uri": q.get("from-uri", ""),
            "display-name": q.get("from-name", "") or q.get("display-name", ""),
            "uuid": q.get("uid", ""),
            "video": q.get("video", "") == "1",
        }
        cancel = q.get("cancel", "") == "1"
        if cancel:
            call["cancel"] = True

        hub.last_push = {"time": int(time.time()), "via": "",
                         "from": "" if gkey else call["display-name"] or call["from-uri"]}

        # 1) Local Push (nur Anrufe; den Abbruch kennt die Extension nicht, er geht über APNs). Am Rand nie (kein LAN).
        if not cancel and not rand and await hub.notify(token, call):
            hub.last_push["via"] = "local-push"
            log.info("Anruf %s per Local Push zugestellt", call["call-id"][:12])
            return web.json_response({"delivered": "local-push"})

        # Ab hier nach aussen (APNs): mit Geraeteschluessel Name und Nummer nur verschluesselt
        call_aussen = call
        if gkey and not cancel:
            call_aussen = verschluesselt(gkey, call)

        env = apns.env
        if env == "auto":
            hint = (q.get("type", "") + q.get("app-id", "") + q.get("pn-provider", "")).lower()
            sandbox = ".dev" in hint or "dev" == q.get("env", "")
        else:
            sandbox = env == "sandbox"

        # 2) APNs; ohne eigenen Schlüssel über den zentralen Push-Dienst
        if not apns.configured:
            if weiter.aktiv:
                return await an_zentrale(token, call_aussen, sandbox, env == "auto")
            log.error("APNs nicht konfiguriert – Anruf %s nicht zustellbar", call["call-id"][:12])
            return web.json_response({"error": "apns not configured"}, status=503)

        bundle = bundle_aus(q.get("app-id", ""))
        wohin = (bundle,) if bundle else ()
        status, text = await apns.send_voip(token, call_aussen, sandbox, *wohin)
        log.info("APNs (%s) -> %s %s", "sandbox" if sandbox else "prod", status, text[:200])
        if status == 400 and "BadDeviceToken" in text and env == "auto":
            # Token gehört zur anderen Umgebung (Debug-Build vs. TestFlight/Ad-hoc)
            sandbox = not sandbox
            status, text = await apns.send_voip(token, call_aussen, sandbox, *wohin)
            log.info("APNs-Retry (%s) -> %s %s", "sandbox" if sandbox else "prod", status, text[:200])
        apns.last_result = f"{time.strftime('%H:%M:%S')} {'sandbox' if sandbox else 'production'}: {status} {text[:120]}"
        hub.last_push["via"] = f"apns {status}"
        if status == 200:
            return web.json_response({"delivered": "apns"})
        return web.json_response({"error": "apns", "status": status, "body": text}, status=502)

    async def an_zentrale(token: str, call: dict, sandbox: bool, wechseln: bool) -> web.Response:
        async def senden() -> tuple[int, str]:
            status, text = await weiter.voip(token, call, "sandbox" if sandbox else "prod", wechseln)
            if status == 200 and not call.get("cancel"):
                weiter.merken(pushenc.instanz_id(call.get("uuid", "")), token)
            hub.last_push["via"] = f"zentrale {status}"
            return status, text

        return await abwarten(senden(), "sandbox" if sandbox else "prod")

    async def abwarten(senden, wie: str) -> web.Response:
        # Kamailio wartet nur 2 s; bricht es ab, läuft die Weiterleitung trotzdem zu Ende (bis 5 s)
        auftrag = asyncio.ensure_future(senden)
        laufend.add(auftrag)
        auftrag.add_done_callback(laufend.discard)
        status, text = await asyncio.shield(auftrag)
        log.info("Zentrale (%s) -> %s %s", wie, status, text[:200])
        if status == 200:
            return web.json_response({"delivered": "zentrale"})
        return web.json_response({"error": "zentrale", "status": status, "body": text[:300]}, status=502)

    async def fcm_push(q: dict) -> web.Response:
        """Android: Datennachricht an das Gerät (pn-prid = FCM-Token, app-id = Firebase-Projekt)."""
        tok = (q.get("pn-prid") or q.get("token") or "").strip()
        if not tok:
            return web.json_response({"error": "no fcm token"}, status=400)
        if not fcm.configured and not weiter.aktiv:
            log.error("FCM nicht konfiguriert (%s fehlt) – Anruf nicht zustellbar", fcm.path)
            return web.json_response({"error": "fcm not configured"}, status=503)
        cancel = q.get("cancel", "") == "1"
        # Ohne Name und Nummer: Die App weckt der Push nur, die Anzeige kommt aus dem INVITE. Google bekommt so keine
        # Anruferdaten (die Felder bleiben für ältere Apps leer stehen).
        data = {
            "call-id": q.get("call-id", ""),
            "from-uri": "",
            "display-name": "",
            "video": "1" if q.get("video", "") == "1" else "0",
            "cancel": "1" if cancel else "0",
        }
        if not fcm.configured:
            async def senden() -> tuple[int, str]:
                status, text = await weiter.fcm(tok, data)
                if status == 200 and not cancel:
                    weiter.merken(pushenc.instanz_id(q.get("uid", "")), tok)
                return status, text
            return await abwarten(senden(), "FCM")
        project = q.get("app-id", "") or cfg.fcm_project
        try:
            status, text = await fcm.send(tok, project, data)
        except Exception as e:  # noqa: BLE001 – Netz oder Anmeldung; der Anrufer soll nicht hängen
            log.error("FCM-Fehler: %s", e)
            return web.json_response({"error": "fcm", "detail": str(e)[:200]}, status=502)
        log.info("FCM (%s) -> %s %s", project, status, text[:200])
        fcm.last_result = f"{time.strftime('%H:%M:%S')} {status} {text[:120]}"
        if status == 200:
            return web.json_response({"delivered": "fcm"})
        return web.json_response({"error": "fcm", "status": status, "body": text[:300]}, status=502)

    async def health(_: web.Request) -> web.Response:
        return web.json_response({"ok": True, "local_devices": len(hub.devices), "apns": apns.configured})

    async def devices(_: web.Request) -> web.Response:
        return web.json_response(
            [
                {"token": d.token[:10] + "…", "peer": d.peer, "since": int(d.since), "last_seen": int(d.last_seen)}
                for d in hub.devices.values()
            ]
        )

    app.router.add_route("GET", "/push", push)
    app.router.add_route("POST", "/push", push)
    app.router.add_get("/health", health)
    app.router.add_get("/devices", devices)
    return app


# ---------------------------------------------------------------------------
# Status für telrise (Datei im gemeinsamen Volume)
# ---------------------------------------------------------------------------


def status_dict(cfg: Config, hub: LocalPushHub, apns: APNs, weiter: "weiterleitung.Zentrale | None" = None) -> dict:
    cur = None
    try:
        cur = apns.keys.current()
    except OSError:
        pass
    return {
        "time": time.time(),
        "apns": {"configured": cur is not None, "source": apns.keys.source,
                 "key_id": cur["key_id"] if cur else "", "team_id": cur["team_id"] if cur else "",
                 "env": cur["env"] if cur else cfg.apns_env, "bundle_id": cfg.apns_bundle_id,
                 "last_result": apns.last_result},
        "localpush": {"port": cfg.lp_port, "secret_set": bool(cfg.secret()),
                      "devices": [{"token": d.token[:10] + "…", "peer": d.peer, "since": int(d.since),
                                   "last_seen": int(d.last_seen)} for d in hub.devices.values()]},
        "last_push": hub.last_push,
        "zentrale": {"aktiv": bool(weiter and weiter.aktiv), "url": weiter.url if weiter else "",
                     "letztes": weiter.letztes if weiter else ""},
    }


async def write_status(cfg: Config, hub: LocalPushHub, apns: APNs, every: float = 5.0,
                       weiter: "weiterleitung.Zentrale | None" = None) -> None:
    path = Path(cfg.data_dir) / "status.json"
    while True:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(status_dict(cfg, hub, apns, weiter)))
            tmp.replace(path)
        except OSError as e:
            log.warning("status.json nicht schreibbar: %s", e)
        await asyncio.sleep(every)


def app_runner(cfg: Config, app: web.Application) -> web.AppRunner:
    """Am Rand ohne Access-Log: die Anfrage-URL von Kamailio enthält Name und Nummer des Anrufers."""
    if cfg.rolle == "rand":
        return web.AppRunner(app, access_log=None)
    return web.AppRunner(app)


async def rand_dienst(cfg: Config) -> None:
    """Rolle rand: nur der HTTP-Teil für Kamailio (127.0.0.1), kein Local Push, keine Outbox (keine telrise am Rand)."""
    quelle = RandPush(cfg)
    apns = APNs(cfg, RandKeyStore(cfg, quelle))
    weiter = RandZentrale(cfg, quelle)
    hub = LocalPushHub(cfg)
    if not apns.configured and not weiter.aktiv:
        log.warning("Rand: kein Push-Zugang in %s – Apps werden im Notbetrieb nicht geweckt", quelle.pfad)
    runner = app_runner(cfg, build_app(cfg, hub, apns, weiter=weiter))
    await runner.setup()
    await web.TCPSite(runner, cfg.http_host, cfg.http_port).start()
    log.info("Rand: HTTP %s:%s (Push im Notbetrieb, Name und Nummer nur verschlüsselt)", cfg.http_host, cfg.http_port)
    asyncio.create_task(write_status(cfg, hub, apns, weiter=weiter))
    await asyncio.Event().wait()


async def main():
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    cfg = Config()
    if cfg.rolle == "rand":
        await rand_dienst(cfg)
        return
    apns = APNs(cfg)
    if cfg.rolle == "zentral":
        if not apns.configured:
            log.warning("APNs nicht konfiguriert – der zentrale Dienst antwortet bis dahin mit 503.")
        await zentrale.dienst(cfg, apns, FCMSender(cfg))
        return
    hub = LocalPushHub(cfg)

    if not cfg.secret():
        log.warning("Kein Local-Push-Secret – jeder im Netz kann sich als Gerät anmelden! (telrise, Tab Softphone)")
    weiter = weiterleitung.Zentrale(cfg.zentrale_url, Path(cfg.data_dir) / "zentrale")
    if not apns.configured:
        if weiter.aktiv:
            log.info("Kein eigener APNs-Schlüssel – Pushes gehen über den zentralen Push-Dienst %s", weiter.url)
        else:
            log.warning("APNs nicht konfiguriert – Schlüssel in telrise (Tab Softphone) hochladen. Bis dahin nur Local Push.")

    lp_server = await asyncio.start_server(hub.handle, cfg.lp_host, cfg.lp_port)
    fcm = FCMSender(cfg)
    runner = web.AppRunner(build_app(cfg, hub, apns, fcm, weiter))
    await runner.setup()
    await web.TCPSite(runner, cfg.http_host, cfg.http_port).start()
    log.info("HTTP %s:%s, Local Push %s:%s", cfg.http_host, cfg.http_port, cfg.lp_host, cfg.lp_port)
    asyncio.create_task(write_status(cfg, hub, apns, weiter=weiter))
    asyncio.create_task(outbox_loop(cfg, apns, fcm=fcm, weiter=weiter))
    async with lp_server:
        await lp_server.serve_forever()


if __name__ == "__main__":
    if sys.argv[1:2] == ["installation"]:
        sys.exit(zentrale.cli(sys.argv[1:], Config()))
    asyncio.run(main())
