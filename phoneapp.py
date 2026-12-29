"""
phoneapp.py - Telrise Softphone (eigenes Softphone, Ordner softphone/) in telrise

Verwaltung (Tab "Softphone", nur Administratoren):
  * APNs-Schluessel (.p8) hochladen, Key-ID/Team-ID/Umgebung - liegt im gemeinsamen Volume mit dem
    push-relay (PHONEAPP_DATA_DIR, im Relay RELAY_DATA_DIR); der Relay liest Aenderungen sofort
  * Secret fuer den Local-Push-Kanal (Heim-WLAN) und App-Schluessel fuer die Client-Schnittstelle
  * Status des Relays (status.json): verbundene Geraete, letzter Push, APNs-Ergebnis
  * Werte fuer die Einrichtung der Apps (Gateway, Ports)

Client-Schnittstelle fuer die Apps (/client/v1/..., Anmeldung mit "Authorization: Bearer <App-Schluessel>"):
  GET  /client/v1/info?ext=21            Einstellungen fuer die App (Gateway, CME, Local Push, Voicemail-Nummer,
                                         Aufzeichnung verfuegbar?) - die App braucht nur URL, Schluessel und Nebenstelle
  GET  /client/v1/calls?ext=21           laufende Gespraeche der Nebenstelle beim telrise-recorder (extern, SIPREC)
  POST /client/v1/calls/<id>             {"ext": "21", "on": true|false}  Aufnahme ein/aus
  GET  /client/v1/voicemail?ext=21       Nachrichten im Postfach der Nebenstelle; .../<box>/<folder>/<file>/audio (WAV),
                                         POST {"ext", "heard"} gehört/neu, DELETE löschen
  GET  /client/v1/recordings?ext=21      Gesprächsaufnahmen der Nebenstelle; .../<id>/audio (MP3/WAV), DELETE löschen
"""

from __future__ import annotations

from version import VERSION
import base64
import hashlib
import json
import os
import re
import secrets
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

from flask import Response, jsonify, request, send_file

import auth
import domains
import mail_tls
import sprachen
import chat_web
import praesenz_web
import jabber
from jabber_sso import token as jabber_token
from cisco_geraete import zusatzleitungen
import acme
from db import open_db

BASE = Path(__file__).resolve().parent
RE_KEYID = re.compile(r"^[A-Z0-9]{10}$")
RE_EXT = re.compile(r"^\+?[0-9]{1,32}$")
RE_HOST = re.compile(r"^[A-Za-z0-9.\-:\[\]]{1,253}$")
RE_REC_ID = re.compile(r"^[0-9]{8}-[0-9]{6}-[0-9a-f]{6}$")
# Passwörter/Namen in der Flexisip-Passwortdatei (Grammatik "token" ohne Leerzeichen und ";")
RE_PW_TOKEN = re.compile(r"^[A-Za-z0-9._!%*+~-]{1,64}$")
ENVS = ("auto", "sandbox", "production")
DEVICE_PREFIX = "CSF"          # Geraetename der App am Router (wie telrise.SOFTPHONE_PREFIX)
# Mobilgeraete (iPhone/iPad) einer Rufnummer: EIN Pool "MOB<Nummer>", den telrise (sharedline.py) mit Ziel
# Flexisip an CME anmeldet. Die Apps melden sich nur an Flexisip an; das Passwort dieses Pools prueft telrise.
MOBILE_PREFIX = "MOB"
# Codec-Liste 3 (G.722, G.711); ohne Angabe bietet CME G.729 an, das liblinphone nicht hat
MOBILE_CODEC = " voice-class codec 3"


def ha1(name: str, pw: str, realm: str) -> str | None:
    """MD5-HA1 (Anmeldename:Realm:Kennwort) wie in flexisip-passwd; None, wenn Name oder Kennwort dort nicht erlaubt wären"""
    if not (RE_PW_TOKEN.match(pw or "") and RE_PW_TOKEN.match(name or "")):
        return None
    return hashlib.md5(f"{name}:{realm}:{pw}".encode()).hexdigest()


class AppError(ValueError):
    pass


def validate_p8(pem: bytes) -> str:
    """Prueft, dass es ein EC-P-256-Schluessel im PEM-Format ist (wie Apple ihn als .p8 liefert)."""
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.serialization import load_pem_private_key
    try:
        text = pem.decode("utf-8").strip()
    except UnicodeDecodeError:
        raise AppError("Keine .p8-Datei (keine Textdatei).") from None
    if "BEGIN PRIVATE KEY" not in text:
        raise AppError("Keine .p8-Datei („BEGIN PRIVATE KEY“ fehlt).")
    try:
        key = load_pem_private_key(text.encode(), password=None)
    except Exception as e:  # noqa: BLE001
        raise AppError(f"Schlüssel nicht lesbar: {e}") from None
    if not isinstance(key, ec.EllipticCurvePrivateKey) or key.curve.name != "secp256r1":
        raise AppError("Kein APNs-Schlüssel (erwartet EC P-256).")
    return text + "\n"


def key_id_from_name(name: str) -> str:
    """AuthKey_ABCDE12345.p8 -> ABCDE12345"""
    m = re.search(r"([A-Z0-9]{10})\.P8$", (name or "").upper())
    return m.group(1) if m else ""


def harmless(line: str) -> bool:
    """"create profile" meldet "%Error deleting flash:/its/<Datei>", wenn es eine Datei (jabber-config.xml,
    <Geraet>.cnf.xml) noch nicht gibt - harmlos."""
    return "Error deleting flash:" in line or "jabber-config" in line


def new_pw() -> str:
    import string
    abc = string.ascii_letters + string.digits
    while True:
        pw = "".join(secrets.choice(abc) for _ in range(12))
        if re.search(r"\d", pw) and re.search(r"[A-Z]", pw) and re.search(r"[a-z]", pw):
            return pw


def tail(n: str) -> str:
    d = re.sub(r"\D", "", n or "")
    return d[-8:] if len(d) >= 8 else d


RE_ALIAS = re.compile(r"^[a-z0-9._+-]{1,64}$")
RE_ALIAS_NAME_BAD = re.compile(r"[^\w .'-]")      # Anzeigename für P-Asserted-Identity (ohne : " < > \\)


def alias_name(name) -> str:
    return re.sub(r"\s+", " ", RE_ALIAS_NAME_BAD.sub("", str(name or ""))).strip()[:60]
RE_ALIAS_NUM = re.compile(r"^\+?[0-9]{2,32}$")
RE_SIPDOM = re.compile(r"^(?=.{4,200}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")


def _write(path: Path, text: str, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name("." + path.name + ".tmp")
    tmp.write_text(text)
    os.chmod(tmp, mode)
    tmp.replace(path)


_RE_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def instanz_id(roh) -> str:
    """+sip.instance der App -> Kleinbuchstaben-UUID ('"<urn:uuid:ABC…>"' -> 'abc…'), sonst ''.
    Gleiche Regel wie pushenc.instanz_id im push-relay (dort sucht der Relay damit den Geräteschlüssel)."""
    s = str(roh or "").strip().strip('"').strip().lower()
    if s.startswith("<") and s.endswith(">"):
        s = s[1:-1]
    if s.startswith("urn:uuid:"):
        s = s[len("urn:uuid:"):]
    return s if _RE_UUID.fullmatch(s) else ""


def _write_privat(path: Path, text: str) -> None:
    """Atomar, Datei 0600 von Anfang an, Ordner 0700 (Schlüssel)"""
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    tmp = path.with_name("." + path.name + ".neu")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


RE_FCM_PROJECT = re.compile(r"^[a-z][a-z0-9-]{4,28}[a-z0-9]$")


def validate_fcm_key(raw: bytes) -> dict:
    """Prüft die Dienstkonto-JSON aus Firebase (Projekteinstellungen → Dienstkonten → Privaten Schlüssel erzeugen).
    Gibt Projekt-ID und Dienstkonto zurück, ohne den privaten Schlüssel zu zeigen."""
    try:
        d = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise AppError("Die Datei ist kein gültiges JSON.") from None
    if not isinstance(d, dict) or d.get("type") != "service_account":
        raise AppError("Das ist kein Dienstkonto-Schlüssel (type muss service_account sein). "
                       "Firebase → Projekteinstellungen → Dienstkonten → Neuen privaten Schlüssel generieren.")
    pk = str(d.get("private_key", ""))
    if "BEGIN PRIVATE KEY" not in pk:
        raise AppError("Im Schlüssel fehlt der private Schlüssel (private_key).")
    email = str(d.get("client_email", ""))
    if not email.endswith(".gserviceaccount.com"):
        raise AppError("client_email fehlt oder ist kein Dienstkonto (.gserviceaccount.com).")
    project = str(d.get("project_id", ""))
    if not RE_FCM_PROJECT.match(project):
        raise AppError("project_id fehlt oder ist ungültig.")
    return {"project_id": project, "client_email": email}


def register(app, router, demo: bool, cfgdir: Path) -> None:  # noqa: ARG001
    data = Path(os.environ.get("PHONEAPP_DATA_DIR", "/data/push"))
    if demo:
        import tempfile
        data = Path(tempfile.gettempdir()) / "telrise-demo-push"
    db = open_db(cfgdir)
    # SIP-Zugangsdaten der Telrise-Softphone-Pools: der Router speichert Passwoerter verschluesselt (password 6/7),
    # die App braucht sie aber im Klartext -> telrise merkt sie sich, wenn es sie setzt.
    apns_dir = data / "apns"
    key_path, meta_path = apns_dir / "AuthKey.p8", apns_dir / "apns.json"
    # Android: Dienstkonto-Schlüssel für FCM (der push-relay liest ihn aus demselben Volume)
    fcm_dir = data / "fcm"
    fcm_path, fcm_meta_path = fcm_dir / "firebase-sa.json", fcm_dir / "fcm.json"
    secret_path = data / "localpush-secret"
    lock = threading.Lock()
    team_default = os.environ.get("APNS_TEAM_ID", "").strip().upper()
    bundle_id = os.environ.get("APNS_BUNDLE_ID", "org.telrise.softphone")
    host_ip = os.environ.get("VM_HOST_IP", "").strip()
    ohne_cme = app.config["ANLAGE"].name != "cme"           # keine Pools, die Geräte kennt nur telrise
    cme_host = "" if ohne_cme else os.environ.get("CME_HOST", "").strip()

    # ---------------- Einstellungen ----------------

    def settings() -> dict:
        s = {"token": "", "gateway_host": os.environ.get("SIP_GW_NAME", "").strip() or host_ip,
             "gateway_port": int(os.environ.get("SIP_GW_PORT", "5062") or 5062),
             "localpush_port": int(os.environ.get("RELAY_LOCALPUSH_PORT", "5072") or 5072),
             "ssids": "", "sip_domains": [], "aufnahme": True,
             # Gerätebindung: "streng" (ab Werk) = jede Anfrage der Apps braucht das Geheimnis ihres Geräts und darf nur
             # dessen Nummer nennen; "protokoll" = wie früher, Verstöße stehen nur im Protokoll (Übergang für ältere Apps)
             "geraetepruefung": "streng"}
        s.update(db.get("telrise-phoneapp", {}))
        return s

    def save(s: dict) -> None:
        db.put("telrise-phoneapp", s)

    def exec_pw() -> str:
        """Passwort fuer die Telefon-Steuerung (CGI/Execute): nur Buchstaben/Ziffern, wie CME es verlangt."""
        import string
        while True:
            pw = "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(15))
            if any(c.isupper() for c in pw) and any(c.islower() for c in pw) and any(c.isdigit() for c in pw):
                return pw

    def ensure() -> dict:
        """App-Schluessel, Steuerungs-Zugang und Local-Push-Secret beim ersten Mal erzeugen."""
        with lock:
            s = settings()
            changed = False
            if not s.get("token"):
                s["token"] = secrets.token_urlsafe(24)
                changed = True
            if not s.get("exec_password"):
                s["exec_user"] = s.get("exec_user") or "telrise"
                s["exec_password"] = exec_pw()
                changed = True
            if changed:
                save(s)
            try:
                if not secret_path.exists():
                    _write(secret_path, (os.environ.get("RELAY_LOCALPUSH_SECRET", "").strip()
                                         or secrets.token_hex(24)) + "\n", 0o600)
            except OSError:
                pass
            return s

    def creds_all() -> dict:
        return db.get("telrise-phoneapp-creds", {})

    def creds_store(device: str, username: str, password: str) -> None:
        with lock:
            c = creds_all()
            c[device.upper()] = {"username": username, "password": password, "set": time.strftime("%Y-%m-%d %H:%M")}
            db.put("telrise-phoneapp-creds", c)

    # fuer telrise.py: Telefon anlegen/bearbeiten mit Passwort -> hier merken
    app.config["PHONEAPP_CREDS"] = creds_store

    # Mobilgeraete (iPhone, iPad, Vision Pro): melden sich nur an Flexisip an, jedes mit eigenem Namen
    # (z.B. MOBIphone) und Passwort, das telrise prueft. Fuer CME bilden alle Mobilgeraete einer Nummer
    # EINEN Pool MOB<Nummer> (Ziel Flexisip), den sharedline.py anmeldet.
    def mobiles() -> dict:
        return db.get("telrise-phoneapp-mobile", {})

    # Abgemeldete Apps („Nicht stören“): bekommen keine Mitteilung „Übernehmen“. Auf der Platte, weil eine App sich
    # nach einem Neustart von telrise nicht noch einmal abmeldet.
    signed_off_path = data / "app-abgemeldet.json"
    signed_off_lock = threading.Lock()

    def signed_off() -> set[str]:
        try:
            return {str(n).lower() for n in json.loads(signed_off_path.read_text())}
        except (FileNotFoundError, ValueError, TypeError):
            return set()

    def app_registered(device: str, on: bool) -> None:
        """sharedline: App hat sich bei Kamailio an- oder abgemeldet"""
        with signed_off_lock:
            off = signed_off()
            if (device.lower() in off) != on:
                return
            off ^= {device.lower()}
            _write(signed_off_path, json.dumps(sorted(off)), 0o600)

    def mobile_save(m: dict, neustart: tuple = ()) -> None:
        """neustart: Geräte, deren Nummer oder Kennwort sich geändert hat (nur für den Haken CISCO_NEU)"""
        neu = app.config.get("CISCO_NEU")      # ohne CME von cisco_web.register gesetzt; sonst nie
        danach = neu(m, neustart) if neu else None     # liefert, was erst nach dem Speichern laufen darf
        db.put("telrise-phoneapp-mobile", m)
        write_flexisip_passwd(m)
        write_sip_aliases()
        write_geraete(m)
        if danach:
            danach()

    # Push-Schlüssel der Apps für den Relay (nur ohne CME, B4): {instanz: schluessel_base64}. Der Relay verschlüsselt
    # damit Name und Nummer des Anrufers für Apps mit telrise-enc=1 (push-relay/pushenc.py, GeraeteSchluessel).
    geraete_path = data / "zentrale" / "geraete.json"

    def write_geraete(m: dict | None = None) -> None:
        if not ohne_cme:
            return
        m = mobiles() if m is None else m
        inhalt = {v["instanz"]: v["push_key"] for _, v in sorted(m.items())
                  if v.get("art") != "telefon" and v.get("instanz") and v.get("push_key")}
        try:
            _write_privat(geraete_path, json.dumps(inhalt, sort_keys=True))
        except OSError as e:
            print(f"Softphone: {geraete_path} nicht beschreibbar ({e})", flush=True)

    def push_key_info(name: str) -> dict:
        """/client/v1/info (ohne CME, nur Apps): push_key nur über TLS (Traefik, https) und mit gültiger Instanz –
        beim ersten Mal erzeugt; push_key_id (erste 8 Hex-Zeichen von SHA-256 des Schlüssels), wenn einer da ist.
        Die Instanz merkt sich telrise auch ohne TLS: Beim Löschen des Geräts gibt der Auftrag „abmelden“ damit das
        VoIP-Token bei der Zentrale frei (der Relay kennt es nur über die Instanz)."""
        inst = instanz_id(request.args.get("instance", ""))
        tls = bool(request.environ.get(auth.UEBER_TRAEFIK)) and request.scheme == "https"
        with lock:
            m = mobiles()
            key = next((k for k in m if k.lower() == name.lower()), None)
            if key is None or m[key].get("art") == "telefon":
                return {}
            v = m[key]
            if inst:
                changed = False
                if tls and not v.get("push_key"):
                    v["push_key"] = base64.b64encode(secrets.token_bytes(32)).decode("ascii")
                    changed = True
                if v.get("instanz") != inst:
                    # eine Instanz gehört nur einem Gerät (z. B. Gerät in telrise neu angelegt, App behalten)
                    for k, w in m.items():
                        if k != key and w.get("instanz") == inst:
                            del w["instanz"]
                    v["instanz"] = inst
                    changed = True
                if changed:
                    mobile_save(m)
                    if v.get("push_key"):
                        print(f"Softphone: Push-Schlüssel für {key} ({inst})", flush=True)
            schluessel = v.get("push_key", "")
        if not schluessel:
            return {}
        out = {"push_key_id": hashlib.sha256(base64.b64decode(schluessel)).hexdigest()[:8]}
        if tls and inst:
            out["push_key"] = schluessel
        return out

    # Passwortdatei für Flexisip (module::Authentication, db-implementation=file): Flexisip prüft damit die
    # Anfragen der Apps (INVITE, re-INVITE ...) per Digest. Gesucht wird nach User und Host des From und dem
    # Anmeldenamen der App; der From-Host ist je nach Gespräch die SIP-Domain (abgehend), die CME-IP
    # (Übernehmen) oder die IP von Flexisip (eingehend, To der CME). Volume softphone-data, in Flexisip nur lesbar.
    flexisip_passwd = data / "flexisip-passwd"

    def write_flexisip_passwd(m: dict | None = None) -> None:
        m = mobiles() if m is None else m
        # Apps-Domain des B2BUA (flexisip/entrypoint.sh: B2BUA_APP_DOMAIN, Standard SIP_GW_NAME): bei Anrufen an die
        # Apps steht sie im From der re-INVITEs (Halten, Video) der Apps
        app_domain = (os.environ.get("B2BUA_APP_DOMAIN", "").strip() or os.environ.get("SIP_GW_NAME", "").strip()
                      or "apps.invalid")
        domains = [d for d in dict.fromkeys([os.environ.get("SIP_DOMAIN", "").strip(), os.environ.get("CME_HOST", "").strip(),
                                             os.environ.get("VM_HOST_IP", "").strip(), app_domain]) if d]
        # Realm des Digest: immer die SIP-Domain (flexisip.conf.template: realm=${SIP_DOMAIN})
        realm = os.environ.get("SIP_DOMAIN", "").strip() or "telrise"
        # ohne Kommentarzeile: Flexisip bricht schon an "(" in einem Kommentar ab (Grammatik authdb-file)
        lines = ["version:1"]
        for name, v in sorted(m.items()):
            num, pw = v.get("number", ""), v.get("password", "")
            # Fertiger HA1 statt clrtxt: aus clrtxt rechnet Flexisip den Hash mit der Rufnummer (User des From),
            # die App aber mit ihrem Anmeldenamen -> "Passwords did not match", 403
            if num and (h := ha1(name, pw, realm)):
                lines += [f"{num}@{d} md5:{h} ; {name}" for d in domains]
        # weitere Leitungen eines Cisco-Telefons: Das 8845 benutzt für alle Leitungen dieselben Zugangsdaten (19.12.),
        # deshalb darf das Konto des Geräts auch diese Nummern anmelden
        lines += [f"@l {l['name']} {g} {l['nummer']}" for g, l in zusatzleitungen(m)]
        # Token von Cisco Jabber (Anmeldeseite): statt des HA1 sein MD5, Kamailio prüft es in route JABBER_TOKEN. Als
        # Anmeldename taugt der Eintrag nicht, seine Nummer „token“ hat niemand
        lines += [f"token@jabber md5:{hashlib.md5(jabber_token(n, v['password']).encode()).hexdigest()} ; jabber-token.{n}"
                  for n, v in sorted(m.items()) if (v.get("cisco") or {}).get("modell") == "jabber" and v.get("number") and v.get("password")]
        try:
            _write(flexisip_passwd, "\n".join(lines) + "\n", 0o600)
        except OSError as e:
            print(f"Softphone: {flexisip_passwd} nicht beschreibbar ({e})", flush=True)

    # Adressen für Anrufe von draußen (Kamailio: kamailio/passwd2htable.py --aliases): <name>@SIP_PUBLIC_DOMAIN aus den
    # Benutzern (Tab Benutzer, telrise-users: E-Mail-Adresse -> Rufnummern). Ziel ist die erste Rufnummer mit
    # Telrise Softphone (Mobilgerät), sonst die erste, die kein Fax ist. Volume softphone-data, in Kamailio nur lesbar.
    aliases_path = data / "sip-aliases"

    def sip_domains() -> list[str]:
        """SIP_PUBLIC_DOMAIN und die weiteren Domains (Tab Softphone): name@<jede davon> erreicht denselben Alias"""
        dom = os.environ.get("SIP_PUBLIC_DOMAIN", "").strip().lower()
        return [dom] + [d for d in settings().get("sip_domains", []) if d != dom] if dom else []

    def partner_domains() -> list[str]:
        """Redundanz: Domains des anderen Servers, nur für die Anrufvermittlung (sip-aliases)"""
        red = app.config.get("REDUNDANZ")
        return red.partner_domains() if red else []

    def nur_ein_server() -> list[str]:
        """Tischtelefone ohne Cisco: Sie kennen nur einen Server (Apps und Cisco-Telefone melden sich an beiden an)"""
        return [n for n, v in mobiles().items() if v.get("art") == "telefon" and not v.get("cisco")]

    app.config["NUR_EIN_SERVER"] = nur_ein_server

    def adressen(weitere: list[str] = []) -> list[dict]:
        """Adressen der Benutzer draußen: {local, nummer, name, domain} (domain = Absender nach draußen). Anrufe über
        Adressen (sip-aliases) und XMPP (xmpp.py) benutzen dieselbe Zuordnung."""
        doms = sip_domains()
        doms += [d for d in weitere if doms and d not in doms]
        if not doms:
            return []
        ud = db.get("telrise-users", {})
        users, seen_users = ud.get("users", {}), ud.get("seen", {})
        try:
            faxnums = {x["number"] for x in (app.config.get("FAX") or {}).get("numbers", list)()}
        except Exception:  # noqa: BLE001
            faxnums = set()
        apps = {v.get("number") for v in mobiles().values()}
        seen: set[str] = set()
        aus = []
        for key, u in sorted(users.items()):
            local, _, d = str(key).lower().rpartition("@")
            nums = [n for n in u.get("numbers", []) if n not in faxnums and RE_ALIAS_NUM.match(n)]
            nums = [n for n in nums if n in apps] + [n for n in nums if n not in apps]
            if d in doms and RE_ALIAS.match(local) and nums and local not in seen:
                seen.add(local)
                # Name für die Gegenstelle draußen: eingetragen oder aus der letzten Anmeldung (OIDC)
                # Identität nach draußen: gewählte Absender-Domain (Tab Benutzer), sonst wie die E-Mail-Adresse
                # (Kamailio: e=<name>). Beispiel: Webex führt name@<Hauptdomain> schon als eigenen Alias.
                aus.append({"local": local, "nummer": nums[0],
                            "name": alias_name(u.get("name") or (seen_users.get(key) or {}).get("name")),
                            "domain": u.get("sip_domain") if u.get("sip_domain") in doms else d})
        # E-Mail am Anschluss (nur ohne CME): <Teil vor dem @> an allen SIP-Domains, gleich bei welchem Anbieter die Adresse
        # liegt. Die Zuordnung im Tab Benutzer geht vor; steht der Name an mehreren Anschlüssen, gilt einer mit App
        if ohne_cme and (mails := db.get("anschluss-mail", {})):
            for a in sorted(app.config["ANLAGE"].numbers(), key=lambda a: (a["number"] not in apps, a["number"])):
                local, _, d = str(mails.get(a["number"]) or "").lower().rpartition("@")
                if RE_ALIAS.match(local) and local not in seen:
                    seen.add(local)
                    aus.append({"local": local, "nummer": a["number"], "name": alias_name(a["name"]), "domain": d if d in doms else doms[0]})
        return aus

    def write_sip_aliases() -> None:
        doms = sip_domains()
        dom = doms[0] if doms else ""
        fremd = [d for d in partner_domains() if doms and d not in doms]
        doms += fremd
        lines = ["version:1"] + [f"@d {d}" for d in doms[1:]]
        # Domain-Regel (Tab Softphone): @m <modus>, @x <eintrag>; bei Modus "alle" oder ohne Dokument nichts
        lines += domains.zeilen(db.get("domains", {"modus": "alle", "liste": []}))
        for a in adressen(fremd):
            lines.append(f"{a['local']} {a['nummer']} {a['name']}".rstrip())
            if a["domain"] != dom:
                lines.append(f"@e {a['local']} {a['domain']}")
        if ohne_cme:
            # Wahlberechtigung „Nur intern“ (umleitung.py, Dokument wahlrechte): Anrufe an Adressen draußen gehen an
            # Asterisk und damit an [recht] vorbei, Kamailio lehnt sie für diese Anschlüsse ab (route TO_EXT_OUT)
            lines += [f"@i {nr}" for nr, stufe in sorted((db.get("wahlrechte", {}) or {}).items())
                      if stufe == "intern" and str(nr).isdigit()]
        if ohne_cme and doms:
            # voicemail.<name>: ohne Klingeln ins Postfach (waehlplan.direkt_ins_postfach), auch zum Testen der Video-Voicemail
            from waehlplan import DIREKT_PREFIX
            alle = adressen(fremd)
            vergeben = {a["local"] for a in alle}
            for a in alle:
                direkt = f"voicemail.{a['local']}"
                if direkt not in vergeben and len(direkt) <= 64 and a["nummer"].isdigit():
                    lines.append(f"{direkt} {DIREKT_PREFIX}{a['nummer']} {a['name']}".rstrip())
            # Videokonferenz-Räume mit Adresse (nach den Benutzern: eine Benutzeradresse geht vor)
            import modul
            import videokonferenz
            if "videokonferenz" not in modul.aus(db):
                benutzt = {a["local"] for a in adressen(fremd)}
                for r in videokonferenz.raeume(db):
                    if r["adresse"] and r["adresse"] not in benutzt:
                        benutzt.add(r["adresse"])
                        lines.append(f"{r['adresse']} {r['number']} {alias_name(r['name'])}".rstrip())
        try:
            _write(aliases_path, "\n".join(lines) + "\n", 0o644)
        except OSError as e:
            print(f"Softphone: {aliases_path} nicht beschreibbar ({e})", flush=True)

    app.config["SIP_ALIASES"] = write_sip_aliases
    app.config["SIP_ADRESSEN"] = adressen
    app.config["SIP_DOMAINS"] = sip_domains
    domains.register(app, db)
    praesenz_web.register(app, db, cfgdir, demo)

    def mobile_account(name: str) -> dict:
        """{"number", "password"} des Mobilgeraets (Gross-/Kleinschreibung egal) oder {}"""
        return next((v for k, v in mobiles().items() if k.lower() == (name or "").lower()), {})

    # Eigenes Geheimnis je App-Gerät: Der App-Schlüssel ist für alle gleich, das SIP-Kennwort bekommt mit ihm allein nur
    # noch ein Gerät, das noch nicht gebunden ist (ältere Apps). Die App erzeugt das Geheimnis und schickt es als
    # X-Telrise-Geheim; der erste Abruf bindet das Gerät (gespeichert nur SHA-256). Ein neuer QR-Code bringt ein neues
    # Geheimnis mit (geheim_neu), es gilt ab seiner ersten Benutzung, bis dahin bleibt das alte.
    RE_GEHEIM = re.compile(r"[A-Za-z0-9_\-]{32,80}")

    def pruef_modus() -> str:
        """streng | protokoll; TELRISE_GERAETEPRUEFUNG überschreibt die Einstellung (nur für Tests gedacht)"""
        m = os.environ.get("TELRISE_GERAETEPRUEFUNG", "").strip() or settings().get("geraetepruefung", "streng")
        return m if m in ("streng", "protokoll") else "streng"

    _gemeldet: dict = {}

    def verstoss(text: str) -> bool:
        """Verstoß gegen die Gerätebindung: True = ablehnen (streng). Im Protokoll je Text höchstens einmal in 10 min."""
        jetzt = time.time()
        if jetzt - _gemeldet.get(text, 0) > 600:
            if len(_gemeldet) > 500:
                _gemeldet.clear()
            _gemeldet[text] = jetzt
            print(f"Softphone: Gerätebindung: {text}" + ("" if pruef_modus() == "streng" else " (nur protokolliert)"),
                  flush=True)
        return pruef_modus() == "streng"

    def geheim_hash() -> str:
        wert = request.headers.get("X-Telrise-Geheim", "")
        return hashlib.sha256(wert.encode()).hexdigest() if RE_GEHEIM.fullmatch(wert) else ""

    def geraet_erkennen() -> tuple[str, dict] | None:
        """Das App-Gerät, dessen Geheimnis die Anfrage trägt (auch das noch nicht benutzte aus einem neuen QR-Code)"""
        h = geheim_hash()
        if not h:
            return None
        for k, v in mobiles().items():
            if v.get("art") == "telefon":
                continue
            for feld in ("geheim", "geheim_neu"):
                if v.get(feld) and secrets.compare_digest(h, v[feld]):
                    return k, v
        return None

    def geraet_pruefen(name: str) -> None:
        h = geheim_hash()
        with lock:
            m = mobiles()
            key = next((k for k in m if k.lower() == name.lower()), None)
            if key is None or m[key].get("art") == "telefon":
                return
            v = m[key]
            alt, neu = v.get("geheim", ""), v.get("geheim_neu", "")
            if h and alt and secrets.compare_digest(h, alt):
                return
            # Binden: mit dem Geheimnis aus dem QR-Code; ein Gerät ganz ohne Geheimnis (vor der Gerätebindung angelegt)
            # bindet der erste Abruf, der eins mitschickt. Streng: Wartet eins aus einem QR-Code, gilt nur dieses.
            passt_neu = bool(h and neu and secrets.compare_digest(h, neu))
            if passt_neu or (h and not alt and (not neu or pruef_modus() != "streng")):
                v["geheim"] = h
                if passt_neu:
                    v.pop("geheim_neu", None)
                try:
                    db.put("telrise-phoneapp-mobile", m)
                    print(f"Softphone: {key} an seine App gebunden", flush=True)
                except Exception as e:  # noqa: BLE001 – Server in Bereitschaft nimmt keine Änderungen an
                    print(f"Softphone: {key} nicht gebunden ({type(e).__name__})", flush=True)
                return
            if alt:
                raise AppError(f"{key} ist an eine andere App-Installation gebunden. Bitte in Telrise einen neuen "
                               "QR-Code für das Gerät erzeugen und mit der aktuellen App scannen.")
            if not h:
                if verstoss(f"{key} fragt ohne Geheimnis nach seinen Zugangsdaten"):
                    raise AppError("Diese App ist zu alt für diese Anlage. Bitte die App aktualisieren und in Telrise "
                                   "einen neuen QR-Code für das Gerät erzeugen.")
            elif verstoss(f"{key} schickt nicht das Geheimnis aus seinem QR-Code"):
                raise AppError(f"{key} wartet auf seinen QR-Code. Bitte in Telrise einen neuen QR-Code für das Gerät "
                               "erzeugen und mit der App scannen.")

    def admin_pruefen(name: str) -> str:
        """Admin-Tab der App: nur ein freigeschaltetes Gerät, das sein eigenes Geheimnis mitschickt (der App-Schlüssel ist für
        alle gleich und reicht nicht). Gibt den Namen zurück."""
        wert = request.headers.get("X-Telrise-Geheim", "")
        h = hashlib.sha256(wert.encode()).hexdigest() if RE_GEHEIM.fullmatch(wert) else ""
        key = next((k for k in mobiles() if k.lower() == name.lower()), None)
        v = mobiles().get(key, {}) if key else {}
        if not (ohne_cme and v.get("admin") is True and v.get("art") != "telefon" and h and v.get("geheim")
                and secrets.compare_digest(h, v["geheim"])):
            raise AppError("Dieses Gerät ist nicht für den Admin-Tab freigeschaltet.")
        return key

    def app_pools() -> list[dict]:
        """Pools mit Geraetename CSF... aus der Router-Konfiguration."""
        if ohne_cme:
            return []
        try:
            out = router.show("show running-config | section voice register pool")
        except Exception:  # noqa: BLE001
            return []
        pools, cur = [], None
        for line in out.splitlines():
            m = re.match(r"^voice register pool\s+(\d+)", line)
            if m:
                cur = {"tag": m.group(1), "device": "", "name": "", "username": "", "plain": "", "dns": [], "type": ""}
                pools.append(cur)
                continue
            if cur is None:
                continue
            parts = line.split()
            if parts[:2] == ["id", "device-id-name"] and len(parts) == 3:
                cur["device"] = parts[2].upper()
                cur["name"] = parts[2]          # Schreibweise wie am Router (z.B. SIPMacMini)
            elif parts[:1] == ["username"] and len(parts) >= 4 and parts[2] == "password":
                cur["username"] = parts[1]
                cur["plain"] = parts[3] if len(parts) == 4 else ""
            elif parts[:1] == ["number"] and len(parts) >= 4:
                cur["dns"].append(parts[3])
            elif parts[:1] == ["type"] and len(parts) >= 2:
                cur["type"] = parts[1]
        # Telrise Softphone: Geraetename frei waehlbar (z.B. SIPMacMini), Typ Jabber-CSF-Client; aeltere Pools: CSF…/MOB…
        return [p for p in pools if p["device"] and (p["type"].lower() == "jabber-csf-client"
                                                      or p["device"].startswith((DEVICE_PREFIX, MOBILE_PREFIX)))]

    def lp_secret() -> str:
        try:
            return secret_path.read_text().strip()
        except OSError:
            return os.environ.get("RELAY_LOCALPUSH_SECRET", "").strip()

    def relay_status() -> dict:
        try:
            st = json.loads((data / "status.json").read_text())
        except (OSError, ValueError):
            return {"online": False}
        st["online"] = time.time() - st.get("time", 0) < 30
        return st

    def apns_meta() -> dict:
        try:
            m = json.loads(meta_path.read_text())
        except (OSError, ValueError):
            m = {}
        m["configured"] = key_path.exists() and bool(m.get("key_id"))
        return m

    def fcm_meta() -> dict:
        try:
            m = json.loads(fcm_meta_path.read_text())
        except (OSError, ValueError):
            m = {}
        m["configured"] = fcm_path.exists() and bool(m.get("project_id"))
        return m

    def server_url() -> str:
        url = os.environ.get("TELRISE_PUBLIC_URL", "").strip().rstrip("/") or request.host_url.rstrip("/")
        # Ohne Zertifikat (nur ohne CME): iOS und macOS lassen http nur zu IP-Adressen, .local und Namen ohne Punkt zu
        # (NSAllowsLocalNetworking). Ein Link mit http://telefon.example.com:8080 scheitert dort schon vor dem Abruf.
        u = urlsplit(url)
        name = u.hostname or ""
        if ohne_cme and host_ip and u.scheme == "http" and "." in name and not name.endswith(".local") \
                and not re.fullmatch(r"[0-9.]+", name):
            url = f"http://{host_ip}" + (f":{u.port}" if u.port else "") + u.path
        return url

    def auth_url() -> str:
        """Authentication URL fuer die Tischtelefone (Port, unter dem die Telefone telrise erreichen)."""
        port = int(os.environ.get("TELRISE_PHONE_URL_PORT") or os.environ.get("TELRISE_PHONE_PORT") or 8081)
        return f"http://{host_ip or '<docker-host>'}:{port}/ipphone/authenticate"

    def pilot() -> str:
        vm = app.config.get("VOICEMAIL") or {}
        try:
            on = vm.get("enabled")
            on = on() if callable(on) else on
            return str(vm["settings"]().get("pilot", "")) if vm and on else ""
        except Exception:  # noqa: BLE001
            return ""

    def rec() -> dict | None:
        r = app.config.get("RECORDING") or {}
        try:
            return r if r and r["enabled"]() and "active" in r else None
        except Exception:  # noqa: BLE001
            return None

    # ---------------- Verwaltung ----------------

    @app.errorhandler(AppError)
    def on_err(e):
        return jsonify(ok=False, error=str(e)), 400

    @app.get("/static/phoneapp.js")
    def phoneapp_js():
        return send_file(BASE / "static" / "phoneapp.js", mimetype="text/javascript", max_age=0)

    def maske(v: str) -> str:
        """Geheimnis für die Anzeige: nur dass es gesetzt ist, bei langen Werten dazu die letzten 4 Zeichen"""
        v = str(v or "")
        return "" if not v else "••••••••" + (v[-4:] if len(v) >= 24 else "")

    @app.post("/api/phoneapp/geheimnisse")
    def admin_geheimnisse():
        """App-Schlüssel, Local-Push-Secret und Kennwort der Tischtelefon-Steuerung im Klartext: nur auf ausdrücklichen
        Wunsch (Knöpfe „Anzeigen“ und „Kopieren“), nie mit der Karte selbst und nie über MCP"""
        s = ensure()
        r = jsonify(ok=True, token=s["token"], secret=lp_secret(), exec_password=s.get("exec_password", ""))
        r.headers["Cache-Control"] = "no-store"
        return r

    @app.get("/api/phoneapp")
    def admin_status():
        s = ensure()
        m = apns_meta()
        fm = fcm_meta()
        import push_zentrale
        zentrale = ohne_cme and push_zentrale.gesetzt(db) and bool(push_zentrale.url())
        return jsonify(ok=True, zentrale=zentrale, relay=relay_status(), fcm=fm, apns={
            "configured": m["configured"], "key_id": m.get("key_id", ""), "team_id": m.get("team_id", "") or team_default,
            "env": m.get("env", "auto"), "uploaded": m.get("uploaded", "")},
            # token bleibt hier im Klartext (Tests und Testanlagen lesen ihn so); die übrigen nur über /geheimnisse
            token=s["token"], secret=maske(lp_secret()), url=server_url(), bundle_id=bundle_id,
            gateway_host=s["gateway_host"], gateway_port=s["gateway_port"], localpush_port=s["localpush_port"],
            ssids=s.get("ssids", ""), sip_domains=s.get("sip_domains", []), aufnahme=s.get("aufnahme", True) is not False,
            geraetepruefung=pruef_modus(),
            public_domain=os.environ.get("SIP_PUBLIC_DOMAIN", "").strip().lower(), cme_host=os.environ.get("CME_HOST", ""), prefix=DEVICE_PREFIX,
            exec_user=s.get("exec_user", "telrise"), exec_password=maske(s.get("exec_password", "")), auth_url=auth_url())

    @app.post("/api/phoneapp/apns")
    def admin_apns():
        """multipart: keyfile (optional, wenn schon einer da ist), key_id, team_id, env"""
        f = request.files.get("keyfile")
        key_id = (request.form.get("key_id") or "").strip().upper()
        team_id = (request.form.get("team_id") or "").strip().upper()
        env = (request.form.get("env") or "auto").strip()
        if f and f.filename and not key_id:
            key_id = key_id_from_name(f.filename)
        if not key_id:
            key_id = apns_meta().get("key_id", "")
        if not RE_KEYID.match(key_id):
            raise AppError("Key-ID muss aus 10 Zeichen A–Z/0–9 bestehen (steht im Dateinamen AuthKey_<Key-ID>.p8).")
        if not RE_KEYID.match(team_id):
            raise AppError("Team-ID muss aus 10 Zeichen A–Z/0–9 bestehen (Apple Developer → Membership).")
        if env not in ENVS:
            raise AppError("Umgebung muss auto, sandbox oder production sein.")
        with lock:
            if f and f.filename:
                raw = f.read(16384)
                _write(key_path, validate_p8(raw), 0o600)
            elif not key_path.exists():
                raise AppError("Bitte die .p8-Datei auswählen.")
            _write(meta_path, json.dumps({"key_id": key_id, "team_id": team_id, "env": env,
                                          "uploaded": time.strftime("%Y-%m-%d %H:%M:%S")}), 0o600)
        return jsonify(ok=True)

    @app.delete("/api/phoneapp/apns")
    def admin_apns_delete():
        with lock:
            for p in (key_path, meta_path):
                try:
                    p.unlink()
                except FileNotFoundError:
                    pass
        return jsonify(ok=True)

    @app.post("/api/phoneapp/fcm")
    def admin_fcm():
        """multipart: keyfile – Dienstkonto-JSON aus Firebase (Android-Push)"""
        f = request.files.get("keyfile")
        if not (f and f.filename):
            raise AppError("Bitte die JSON-Datei des Dienstkontos auswählen.")
        raw = f.read(65536)
        info = validate_fcm_key(raw)
        with lock:
            _write(fcm_path, raw.decode("utf-8"), 0o600)
            _write(fcm_meta_path, json.dumps({**info, "uploaded": time.strftime("%Y-%m-%d %H:%M:%S")}), 0o600)
        return jsonify(ok=True, project_id=info["project_id"])

    @app.delete("/api/phoneapp/fcm")
    def admin_fcm_delete():
        with lock:
            for p in (fcm_path, fcm_meta_path):
                try:
                    p.unlink()
                except FileNotFoundError:
                    pass
        return jsonify(ok=True)

    @app.post("/api/phoneapp/settings")
    def admin_settings():
        d = request.get_json(force=True) or {}
        host = str(d.get("gateway_host", "")).strip()
        if host and not RE_HOST.match(host):
            raise AppError("Ungültiger Name/IP für das Push-Gateway.")
        try:
            port = int(d.get("gateway_port") or 5062)
            lport = int(d.get("localpush_port") or 5072)
        except (TypeError, ValueError):
            raise AppError("Ungültiger Port.") from None
        if not (1 <= port <= 65535 and 1 <= lport <= 65535):
            raise AppError("Ungültiger Port.")
        ssids = ",".join(x.strip() for x in str(d.get("ssids", "")).split(",") if x.strip())[:500]
        doms = []
        if "sip_domains" in d:
            for x in re.split(r"[,;\s]+", str(d.get("sip_domains") or "").lower()):
                x = x.strip().rstrip(".")
                if not x:
                    continue
                if not RE_SIPDOM.match(x):
                    raise AppError(f"„{x}“ ist kein gültiger Domainname.")
                if x not in doms and x != os.environ.get("SIP_PUBLIC_DOMAIN", "").strip().lower():
                    doms.append(x)
        with lock:
            s = settings()
            s.update(gateway_host=host, gateway_port=port, localpush_port=lport, ssids=ssids)
            if "sip_domains" in d:
                s["sip_domains"] = doms[:20]
            if isinstance(d.get("aufnahme"), bool):
                s["aufnahme"] = d["aufnahme"]
            if d.get("geraetepruefung") in ("streng", "protokoll"):
                s["geraetepruefung"] = d["geraetepruefung"]
            save(s)
        write_sip_aliases()
        apps_abgleichen()
        return jsonify(ok=True)

    def srv_ports() -> dict[str, int]:
        """Ports, unter denen Kamailio von draußen erreichbar ist"""
        return {"tcp": int(os.environ.get("EXT_SIP_PUBLIC_PORT", "5060") or 5060),
                "udp": int(os.environ.get("EXT_UDP_PUBLIC_PORT", "5060") or 5060),
                "tls": int(os.environ.get("EXT_TLS_PUBLIC_PORT", "5061") or 5061)}

    @app.get("/api/phoneapp/dnscheck")
    def admin_dnscheck():
        """SRV-Einträge der SIP-Domains und A-Eintrag des Gateways im öffentlichen DNS prüfen"""
        import dnscheck
        gw = os.environ.get("SIP_GW_NAME", "").strip()
        doms = sip_domains()
        if not gw or not doms:
            raise AppError("Zugang von außen ist aus (SIP_GW_NAME bzw. SIP_PUBLIC_DOMAIN fehlt).")
        ports = srv_ports()
        import dnsprovider
        kann, grund = dnsprovider.ready(db.get("telrise-acme", {}))
        return jsonify(ok=True, **dnscheck.check(doms, gw, ports, os.environ.get("DNS_CHECK_SERVER", "1.1.1.1").strip(),
                                                 reserve=srv_reserve()),
                       anbieter={"kann": kann, "name": grund if kann else "", "grund": "" if kann else grund})

    def srv_reserve() -> str:
        """Name des zweiten Proxys für die SRV-Einträge, leer = keiner (eine IP-Adresse geht als Ziel eines SRV nicht)"""
        namen = [n.lower().rstrip(".") for n in rand_namen()[1:]]
        gw = os.environ.get("SIP_GW_NAME", "").strip().lower()
        return next((n for n in namen if "." in n and not re.fullmatch(r"[\d.]+", n) and n != gw), "")

    @app.post("/api/phoneapp/dns-abgleich")
    def admin_dns_abgleich():
        """SRV-Einträge der SIP-Domains (und XMPP) beim DNS-Anbieter anlegen und korrigieren. Ohne kennung nur die Vorschau,
        mit der kennung aus der Vorschau wird genau sie ausgeführt. domains (Liste) schränkt ein, sonst alle."""
        import dnsprovider
        b = request.get_json(silent=True)
        b = b if isinstance(b, dict) else {}
        gw, eigene = os.environ.get("SIP_GW_NAME", "").strip().lower(), sip_domains()
        if not gw or not eigene:
            raise AppError("Zugang von außen ist aus (SIP_GW_NAME bzw. SIP_PUBLIC_DOMAIN fehlt).")
        doms = eigene
        if isinstance(b.get("domains"), list):
            doms = [d for d in eigene if d in b["domains"]]
            if not doms or len(doms) != len(set(map(str, b["domains"]))):
                raise AppError("Nur eigene SIP-Domains.")
        x = app.config.get("XMPP")
        wunsch = dnsprovider.soll(doms, x.domains() if x is not None and x.an() else [], gw, srv_reserve(), srv_ports())
        try:
            if b.get("kennung"):
                erg = dnsprovider.anwenden(db.get("telrise-acme", {}), wunsch, str(b["kennung"]))
                print(f"DNS: {erg['fertig']} SRV-Einträge beim Anbieter angelegt oder geändert", flush=True)
                return jsonify(ok=True, **erg)
            return jsonify(ok=True, **dnsprovider.plan(db.get("telrise-acme", {}), wunsch))
        except dnsprovider.DnsProviderError as e:
            raise AppError(str(e)) from None
        except (OSError, SyntaxError) as e:         # Netz bzw. unlesbare Antwort (ParseError)
            raise AppError(f"DNS-Anbieter nicht erreichbar ({type(e).__name__}).") from None

    @app.get("/api/phoneapp/devices")
    def admin_devices():
        saved = creds_all()
        out = []
        # Anmeldung an CME (Mac direkt, MOB-Pool über telrise): show voice register pool all brief
        try:
            from telrise import parse_pool_brief
            brief = {} if ohne_cme else parse_pool_brief(router.show("show voice register pool all brief"))
        except Exception:  # noqa: BLE001
            brief = {}
        for p in app_pools():
            sv = saved.get(p["device"])
            ok = bool(sv and (not p["username"] or sv["username"] == p["username"])) or bool(p["plain"])
            b = brief.get(p["tag"]) or {}
            out.append({"tag": p["tag"], "device": p["name"] or p["device"], "username": p["username"], "dns": p["dns"],
                        "creds": ok, "set": (sv or {}).get("set", ""), "state": b.get("state", ""), "ip": b.get("ip", ""),
                        "kind": "mobile" if p["device"].startswith(MOBILE_PREFIX) else "app"})
        # Rufnummern fuer "Mobilgeraete einrichten" (Pool MOB<Nummer>)
        numbers = []
        if ohne_cme:
            return jsonify(ok=True, devices=out, numbers=[{"tag": n["number"], "number": n["number"], "name": n["name"],
                                                           "shared": True, "mobile": True}
                                                          for n in app.config["ANLAGE"].numbers()])
        try:
            from telrise import parse_voice_register_config
            dns, _ = parse_voice_register_config(router.show("show running-config | section voice register"))
            have = {p["device"].upper() for p in out}
            numbers = [{"tag": t, "number": d["number"], "shared": d["shared"],
                        "mobile": (MOBILE_PREFIX + d["number"].lstrip("+")).upper() in have}
                       for t, d in sorted(dns.items(), key=lambda x: (not x[1].get("shared"), int(x[0]))) if d.get("number")]
        except Exception:  # noqa: BLE001
            pass
        return jsonify(ok=True, devices=out, numbers=numbers)

    @app.post("/api/phoneapp/devices/<tag>/credentials")
    def admin_set_credentials(tag):
        """Neues SIP-Passwort fuer einen Telrise-Softphone-Pool setzen und fuer die Apps merken."""
        pool = next((p for p in app_pools() if p["tag"] == tag), None)
        if not pool:
            raise AppError(f"Pool {tag} ist kein Telrise-Softphone-Pool.")
        username = pool["username"] or pool["device"]
        pw = new_pw()
        out = router.configure([f"voice register pool {tag}", f" username {username} password {pw}",
                                "voice register global", " create profile"])
        # "create profile" meldet "%Error deleting flash:/its/jabber-config.xml", wenn es die Datei noch
        # nicht gibt - harmlos
        bad = [l for l in str(out).splitlines() if not harmless(l)
               and (l.strip().startswith("%") or "is in use" in l or "Invalid" in l or "Error" in l)]
        if bad:
            raise AppError("Der Router hat das Passwort nicht übernommen:\n" + "\n".join(bad[:5]))
        try:
            router.save()
        except Exception:  # noqa: BLE001
            pass
        creds_store(pool["device"], username, pw)
        return jsonify(ok=True, username=username)

    RE_MOBNAME = re.compile(r"^[A-Za-z0-9]{3,20}$")

    @app.get("/api/phoneapp/mobiles")
    def admin_mobiles():
        return jsonify(ok=True, devices=[{"name": k, "number": v["number"], "set": v.get("set", ""),
                                          "art": v.get("art", "app"),
                                          "push": bool(v.get("apns", {}).get("token")),
                                          **({"cisco": {**v["cisco"], "leitungen": [
                                              {x: l[x] for x in ("nummer", "name") if x in l}      # nie das Kennwort
                                              for l in v["cisco"].get("leitungen") or []]}} if v.get("cisco") else {})}
                                         for k, v in sorted(mobiles().items())])

    @app.post("/api/phoneapp/mobiles")
    def admin_mobile_add():
        """{"name": "MOBIphone", "dn": "<tag>"} - Mobilgeraet anlegen (Passwort erzeugt telrise)."""
        d = request.get_json(force=True) or {}
        name = str(d.get("name", "")).strip()
        if not RE_MOBNAME.match(name):
            raise AppError("Name: 3–20 Buchstaben/Ziffern, z. B. MOBIphone.")
        if mobile_account(name) or any(p["device"].lower() == name.lower() for p in app_pools()) \
                or any(l["name"].lower() == name.lower() for _, l in zusatzleitungen(mobiles())):
            raise AppError(f"Den Namen {name} gibt es schon.")
        # telefon: Tischtelefon oder Basis, bekommt seine Zugangsdaten von Hand (nur ohne CME)
        art = str(d.get("art") or "app")
        if art not in (("app", "telefon") if ohne_cme else ("app",)):
            raise AppError("Unbekannte Art des Geräts.")
        cisco = d.get("cisco")
        if cisco is not None and (art != "telefon" or not app.config.get("CISCO_PRUEFEN")):
            raise AppError("Unbekannte Art des Geräts." if art != "telefon" and not ohne_cme
                           else "Cisco-Angaben gibt es nur bei Tischtelefonen.")
        ziel = str(d.get("dn", "")).strip()
        number = app.config["ANLAGE"].device_number(ziel)
        group = app.config["ANLAGE"].prepare_device(ziel)
        with lock:
            m = mobiles()
            if cisco is not None:
                cisco = app.config["CISCO_PRUEFEN"](m, name, number, cisco)
            m[name] = {"number": number, "password": new_pw(), "set": time.strftime("%Y-%m-%d %H:%M")}
            if art != "app":
                m[name]["art"] = art
            if cisco is not None:
                m[name]["cisco"] = cisco
            mobile_save(m, (name,) if cisco is not None else ())
        return jsonify(ok=True, name=name, pool=group)

    @app.delete("/api/phoneapp/mobiles/<name>")
    def admin_mobile_delete(name):
        with lock:
            m = mobiles()
            key = next((k for k in m if k.lower() == name.lower()), None)
            if key is None:
                raise AppError("Unbekanntes Gerät.")
            weg = m.pop(key)
            mobile_save(m)
        if ohne_cme and weg.get("art") != "telefon":
            # Tokens des Geräts beim zentralen Push-Dienst freigeben (der Relay erledigt das, auch verspätet)
            tokens = [t for t in (str(weg.get("apns", {}).get("token", "")).lower(),
                                  str(weg.get("fcm", {}).get("token", ""))) if t]
            if weg.get("instanz") or tokens:
                job = {"time": time.time(), "art": "abmelden", "instanz": weg.get("instanz", ""), "tokens": tokens}
                try:
                    _write(outbox / f"{time.time_ns()}-{secrets.token_hex(3)}.json", json.dumps(job), 0o600)
                except OSError as e:
                    print(f"Softphone: Abmelden von {key} beim Push-Dienst nicht beauftragt ({e})", flush=True)
        return jsonify(ok=True)

    @app.post("/api/phoneapp/mobiles/<name>/number")
    def admin_mobile_number(name):
        """{"dn": "<tag>"} - Rufnummer eines Mobilgeraets aendern. Passwort und Push-Tokens bleiben; den Pool
        MOB<neue Nummer> legt telrise an, falls er fehlt. Die App uebernimmt die Nummer beim naechsten Abruf
        (/client/v1/info mit follow=1), sonst muss sie in der App geaendert werden."""
        ziel = str((request.get_json(force=True) or {}).get("dn", "")).strip()
        number = app.config["ANLAGE"].device_number(ziel)
        if not mobile_account(name):
            raise AppError("Unbekanntes Gerät.")
        group = app.config["ANLAGE"].prepare_device(ziel)
        with lock:
            m = mobiles()
            key = next((k for k in m if k.lower() == name.lower()), None)
            if key is None:
                raise AppError("Unbekanntes Gerät.")
            if any(g == key and l["nummer"] == number for g, l in zusatzleitungen(m)):
                raise AppError(f"{number} ist schon eine weitere Leitung dieses Telefons.")
            old = m[key].get("number", "")
            m[key]["number"] = number
            m[key]["set"] = time.strftime("%Y-%m-%d %H:%M")
            mobile_save(m, (key,))
        print(f"Softphone: {key} von {old} auf {number} umgestellt (Pool {group})", flush=True)
        return jsonify(ok=True, name=key, number=number, pool=group)

    def onboarding_link(name: str, number: str, geheim: str = "", url: str = "") -> str:
        """Einrichtungs-Link fuer den QR-Code: telrise-Adresse, App-Schluessel, Nummer, Geraetename."""
        from urllib.parse import urlencode
        q = urlencode({"url": url or server_url(), "key": ensure()["token"], "ext": number, "device": name,
                       **({"geheim": geheim} if geheim else {})})
        return "telrise://setup?" + q

    def users_for_number(number: str) -> list[str]:
        """E-Mail-Adressen der Benutzer (Tab Benutzer), denen die Rufnummer zugeordnet ist."""
        users = db.get("telrise-users", {}).get("users", {})
        return sorted(k for k, u in users.items()
                      if "@" in k and any(tail(n) == tail(number) for n in u.get("numbers", [])))

    def send_onboarding_mail(to: list[str], name: str, number: str, link: str, png: bytes) -> None:
        """Mail mit QR-Code (eingebettetes PNG) und Link über den SMTP-Zugang des Stacks (VM_SMTP_*)."""
        import smtplib
        from email.message import EmailMessage
        from html import escape
        host = os.environ.get("VM_SMTP_HOST", "").strip()
        user = os.environ.get("VM_SMTP_USER", "").strip()
        sender = os.environ.get("VM_SMTP_FROM", "").strip() or user
        if not host or not user:
            raise AppError("E-Mail-Versand ist nicht eingerichtet (VM_SMTP_HOST, VM_SMTP_USER).")
        msg = EmailMessage()
        msg["From"], msg["To"], msg["Subject"] = sender, ", ".join(to), sprachen.mail(f"Telrise Softphone einrichten: {name}")
        msg.set_content(sprachen.mail(
            f"Telrise Softphone für {name} ({number}) einrichten:\n\n"
            "- iPhone/iPad: Kamera-App auf den QR-Code in dieser Mail richten und „In Telrise Softphone öffnen“ tippen.\n"
            "- Android: in der App Einstellungen → „QR-Code scannen“, dann „Speichern und anmelden“.\n"
            "- Mac, Windows oder Mail auf dem Gerät selbst: diesen Link öffnen:\n"
            f"  {link}\n\n"
            "Die App fragt vor dem Übernehmen nach.\n"
            "Der Code enthält den Zugang zur App. Mail bitte nicht weiterleiten und nach der Einrichtung löschen.\n"))
        html = [
            "<p>", f"Telrise Softphone für <b>{escape(name)}</b> ({escape(number)}) einrichten:", "</p>"
            '<p><img src="cid:qr" alt="QR-Code" width="240" height="240"></p>'
            "<ul><li>", "<b>iPhone/iPad:</b> Kamera-App auf den Code richten und „In Telrise Softphone öffnen“ tippen.", "</li><li>",
            "<b>Android:</b> in der App <b>Einstellungen → QR-Code scannen</b>, dann <b>Speichern und anmelden</b>.", "</li><li>",
            f'<b>Mac, Windows</b> oder Mail auf dem Gerät selbst: <a href="{escape(link)}">hier klicken</a>.', "</li></ul><p>",
            "Die App fragt vor dem Übernehmen nach. Der Code enthält den Zugang zur App. "
            "Mail bitte nicht weiterleiten und nach der Einrichtung löschen.", "</p>"]
        msg.add_alternative("".join(map(sprachen.mail, html)), subtype="html")
        msg.get_payload()[1].add_related(png, maintype="image", subtype="png", cid="<qr>", filename="telrise-qr.png")
        port = int(os.environ.get("VM_SMTP_PORT", "587") or 587)
        with (smtplib.SMTP_SSL(host, port, timeout=20, context=mail_tls.kontext()) if port == 465 else smtplib.SMTP(host, port, timeout=20)) as smtp:
            if port != 465:
                smtp.starttls(context=mail_tls.kontext())
            smtp.login(user, os.environ.get("VM_SMTP_PASSWORD", ""))
            smtp.send_message(msg)

    def onboarding(name: str, to: list[str] | None = None, url: str = "") -> dict:
        """QR-Code (SVG) mit dem Einrichtungs-Link: die App scannt ihn und ist eingerichtet. Geht zusätzlich per Mail
        an die Benutzer der Rufnummer. Enthaelt den App-Schluessel – nur auf Anfrage erzeugt, nicht gespeichert."""
        geheim = secrets.token_urlsafe(32)
        with lock:
            m = mobiles()
            key = next((k for k in m if k.lower() == name.lower()), None)
            if key is None:
                raise AppError("Unbekanntes Gerät.")
            if m[key].get("art", "app") != "app":
                raise AppError("Telefone werden mit Zugangsdaten eingerichtet, nicht mit einem QR-Code.")
            m[key]["geheim_neu"] = hashlib.sha256(geheim.encode()).hexdigest()
            db.put("telrise-phoneapp-mobile", m)
        number = m[key].get("number", "")
        link = onboarding_link(key, number, geheim, url)
        svg, png = "", b""
        try:
            import io as _io
            import segno
            qr = segno.make(link, error="m")
            buf = _io.BytesIO()
            qr.save(buf, kind="svg", scale=5, border=2, xmldecl=False, svgns=True)
            svg = buf.getvalue().decode()
            buf = _io.BytesIO()
            qr.save(buf, kind="png", scale=6, border=2)
            png = buf.getvalue()
        except ImportError:
            pass
        to = users_for_number(number) if to is None else to
        mail = {"to": to, "sent": False, "error": ""}
        if not to:
            mail["error"] = f"Kein Benutzer mit der Rufnummer {number} (Tab Benutzer)."
        elif not png:
            mail["error"] = "QR-Code nicht verfügbar (Paket segno fehlt)."
        else:
            sender = app.config.get("PHONEAPP_ONBOARDING_MAIL") or send_onboarding_mail
            try:
                sender(to, key, number, link, png)
                mail["sent"] = True
                print(f"Softphone: Einrichtungs-QR-Code für {key} per Mail an {len(to)} Benutzer", flush=True)
            except AppError as e:
                mail["error"] = str(e)
            except Exception as e:  # noqa: BLE001
                mail["error"] = f"Mail nicht verschickt: {e}"
        return {"name": key, "number": number, "link": link, "svg": svg, "mail": mail}

    @app.post("/api/phoneapp/mobiles/<name>/onboarding")
    def admin_mobile_onboarding(name):
        return jsonify(ok=True, **onboarding(name))

    def app_einrichten(number: str, to: str, url: str = "") -> dict:
        """Telrise Softphone für einen Anschluss anlegen, wenn er noch keins hat, und den QR-Code an to schicken
        (adprov.py, nur ohne CME). url: Adresse von Telrise, wenn es keine Anfrage dazu gibt. Ergebnis: {"sent", "error"}"""
        number = app.config["ANLAGE"].device_number(number)
        with lock:
            m = mobiles()
            name = next((k for k, v in sorted(m.items()) if v.get("number") == number and v.get("art", "app") == "app"), None)
            if name is None:
                da = {k.lower() for k in m} | {l["name"].lower() for _, l in zusatzleitungen(m)}
                name = next(n for n in (f"App{number}{x}" for x in ("", *"abcdefghijklmnopqrstuvwxyz")) if n.lower() not in da)
                m[name] = {"number": number, "password": new_pw(), "set": time.strftime("%Y-%m-%d %H:%M")}
                mobile_save(m)
        return onboarding(name, [to], url)["mail"]

    @app.post("/api/phoneapp/mobiles/<name>/password")
    def admin_mobile_password(name):
        with lock:
            m = mobiles()
            key = next((k for k in m if k.lower() == name.lower()), None)
            if key is None:
                raise AppError("Unbekanntes Gerät.")
            m[key]["password"] = new_pw()
            m[key]["set"] = time.strftime("%Y-%m-%d %H:%M")
            if ohne_cme and m[key].get("art") != "telefon":
                m[key]["gezeigt"] = False       # Fremdgerät, das als App angelegt ist: Zugangsdaten einmal abrufbar
            else:
                m[key].pop("gezeigt", None)
            mobile_save(m, (key,))
        return jsonify(ok=True)

    @app.post("/api/phoneapp/mobiles/<name>/art")
    def admin_mobile_art(name):
        """{"art": "app"|"telefon"} - falsch angelegtes Gerät umstellen (nur ohne CME)"""
        art = str((request.get_json(force=True) or {}).get("art") or "")
        with lock:
            m = mobiles()
            key = next((k for k in m if k.lower() == name.lower()), None)
            if key is None:
                raise AppError("Unbekanntes Gerät.")
            if not ohne_cme or art not in ("app", "telefon") or m[key].get("cisco"):
                raise AppError("Die Art dieses Geräts lässt sich nicht ändern.")
            if m[key].get("art", "app") != art:
                # Kennwort nur nach einem neuen Kennwort wieder zeigen, die Art allein gibt es nicht heraus
                offen = m[key].get("gezeigt") is False or (art == "app" and not m[key].get("gezeigt"))
                m[key]["gezeigt"] = not offen
                if art == "telefon":
                    m[key]["art"] = art
                else:
                    m[key].pop("art", None)
                mobile_save(m)
        return jsonify(ok=True)

    @app.post("/api/phoneapp/mobiles/<name>/admin")
    def admin_mobile_admin(name):
        """{"an": bool} - Admin-Tab in der App dieses Geräts freischalten (nur ohne CME)"""
        an = (request.get_json(force=True) or {}).get("an")
        if not ohne_cme or not isinstance(an, bool):
            raise AppError("Angabe fehlt.")
        with lock:
            m = mobiles()
            key = next((k for k in m if k.lower() == name.lower()), None)
            if key is None or m[key].get("art") == "telefon":
                raise AppError("Den Admin-Tab gibt es nur für Apps.")
            if an and not m[key].get("geheim"):
                # ungebunden könnte sich jeder mit dem App-Schlüssel als dieses Gerät ausgeben
                raise AppError(f"{key} ist noch an keine App gebunden. Bitte die aktuelle App auf dem Gerät öffnen und es dann noch einmal versuchen.")
            if an:
                m[key]["admin"] = True
            else:
                m[key].pop("admin", None)
            mobile_save(m)
        print(f"Softphone: Admin-Tab für {key} {'ein' if an else 'aus'}", flush=True)
        return jsonify(ok=True)

    @app.get("/api/phoneapp/mobiles/<name>/zugang")
    def admin_mobile_zugang(name):
        """Zugangsdaten zum Abtippen, nur einmal: bei Telefonen nach dem Anlegen oder nach einem neuen Kennwort, bei als App
        angelegten Geräten nur nach einem neuen Kennwort (gezeigt = False; Apps holen sich das Kennwort selbst)"""
        with lock:
            m = mobiles()
            key = next((k for k in m if k.lower() == name.lower()), None)
            if key is None or (m[key].get("art") != "telefon" and "gezeigt" not in m[key]):
                raise AppError("Zugangsdaten gibt es nur für Telefone und nach einem neuen Kennwort.")
            v = m[key]
            if v.get("gezeigt"):
                raise AppError("Das Kennwort wurde schon angezeigt. Bei Bedarf ein neues Kennwort erzeugen.")
            v["gezeigt"] = True
            db.put("telrise-phoneapp-mobile", m)
        r = jsonify(ok=True, server=host_ip, uds=os.environ.get("SIP_GW_NAME", "").strip() or host_ip,
                    benutzer=jabber.benutzer(db, v["number"]) if (v.get("cisco") or {}).get("modell") == "jabber" else [], port=settings()["gateway_port"], domain=os.environ.get("SIP_DOMAIN", "").strip(),
                    username=key, number=v["number"], password=v["password"])
        r.headers["Cache-Control"] = "no-store"
        return r

    @app.post("/api/phoneapp/renew")
    def admin_renew():
        """{"what": "token" | "secret"} - neuer App-Schluessel bzw. neues Local-Push-Secret"""
        what = (request.get_json(force=True) or {}).get("what")
        with lock:
            if what == "token":
                s = settings()
                s["token"] = secrets.token_urlsafe(24)
                save(s)
            elif what == "secret":
                _write(secret_path, secrets.token_hex(24) + "\n", 0o600)
            elif what == "exec":
                s = settings()
                s["exec_password"] = exec_pw()
                save(s)
            else:
                raise AppError("Unbekannt.")
        return jsonify(ok=True)

    # ---------------- Authentication URL der Tischtelefone ----------------
    # Ein Cisco-Telefon prueft bei jedem CGI/Execute die Basic-Auth-Daten, indem es diese URL mit
    # UserID/Password/devicename aufruft. CMEs eigenes authenticate.asp kennt nur SCCP-Telefone
    # (liefert fuer SIP-Telefone UN_AUTHORIZED) - deshalb beantwortet telrise die Abfrage selbst.

    @app.get("/ipphone/authenticate")
    @app.get("/ipphone/authenticate.asp")
    def phone_authenticate():
        s = ensure()
        user = request.args.get("UserID", "")
        pw = request.args.get("Password", "")
        want_u, want_p = s.get("exec_user", "telrise"), s.get("exec_password", "")
        ok = bool(want_p) and secrets.compare_digest(user.encode(), want_u.encode()) \
            and secrets.compare_digest(pw.encode(), want_p.encode())
        if not ok:
            time.sleep(0.5)
        return Response("AUTHORIZED" if ok else "UN-AUTHORIZED", mimetype="text/plain")

    # ---------------- Client-Schnittstelle fuer die Apps ----------------

    def client_auth() -> None:
        tok = settings().get("token", "")
        got = request.headers.get("Authorization", "")
        got = got[7:].strip() if got.lower().startswith("bearer ") else ""
        if not tok or not got or not secrets.compare_digest(got.encode(), tok.encode()):
            raise PermissionError

    def ext_arg(d: dict | None = None) -> str:
        ext = str((d or {}).get("ext") or request.args.get("ext") or "").strip()
        if not RE_EXT.match(ext):
            raise AppError("Nebenstelle fehlt oder ist ungültig.")
        return ext

    def my_calls(ext: str) -> list[dict]:
        r = rec()
        if not r:
            return []
        mine = tail(ext)
        out = []
        for a in r["active"]():
            nums = a.get("numbers", [])
            if mine in {tail(n) for n in nums}:
                other = next((n for n in nums if tail(n) != mine), "?")
                out.append({"id": a["id"], "other": other, "recording": bool(a.get("recording")),
                            "start": a.get("start", 0)})
        return sorted(out, key=lambda a: -a["start"])

    @app.before_request
    def client_guard():
        # /client/v1/standort/: eigener Token je Standort-Proxy (standort_proxy.py), redundanz/: versiegelt (redundanz.py),
        # outlook/: Seite des Outlook-Add-ins, eigener Schlüssel je Benutzer (outlook_web.py), fax/: ebenso (fax_api.py), webinar/: Seite für Gäste, Code im Link (videokonferenz.py); kein App-Schlüssel
        if not request.path.startswith("/client/") or request.path.startswith(("/client/v1/standort/", "/client/v1/redundanz/", "/client/v1/outlook/", "/client/v1/fax/", "/client/v1/webinar/")):
            return None
        # App-Schlüssel, Geheimnis und Kennwörter nie im Klartext über das Internet (wie /auth/local und der Abruf der
        # Standorte): von öffentlichen Adressen nur über HTTPS, im eigenen Netz und durch den Tunnel auch über HTTP
        import zugriff
        from standort_proxy import TUNNEL_MERKMAL
        if request.environ.get(TUNNEL_MERKMAL) is not True and request.scheme != "https" \
                and zugriff.oeffentlich(request.remote_addr):
            return jsonify(ok=False, error=zugriff.NUR_HTTPS), 403
        try:
            client_auth()
        except PermissionError:
            return jsonify(ok=False, error="App-Schlüssel fehlt oder ist falsch."), 401
        return geraet_guard()

    def geraet_guard():
        """Der App-Schlüssel ist für alle Apps gleich. Wer er ist, zeigt eine App mit dem Geheimnis ihres Geräts
        (X-Telrise-Geheim); Nummer (ext) und Gerät (device) der Anfrage müssen dazu passen. /client/v1/info prüft
        selbst (dort wird ein Gerät gebunden, und follow=1 darf eine geänderte Nummer übernehmen)."""
        nein = (jsonify(ok=False, error="Diese Anfrage passt nicht zum Gerät dieser App. Bitte die App aktualisieren "
                                        "oder in Telrise einen neuen QR-Code für das Gerät erzeugen."), 403)
        g = geraet_erkennen()
        d = request.get_json(silent=True) if request.method in ("POST", "PUT", "DELETE") else None
        d = d if isinstance(d, dict) else {}
        geraete = {str(x).strip().lower() for x in (request.args.get("device"), d.get("device")) if x}
        if g is None:
            if request.path == "/client/v1/info":
                return None
            return nein if verstoss(f"Anfrage {request.path} ohne gültiges Geheimnis eines Geräts") else None
        name, v = g
        request.environ["telrise.geraet"] = name
        if geraete - {name.lower()}:
            return nein if verstoss(f"{name} nennt ein fremdes Gerät ({request.path})") else None
        if request.path == "/client/v1/info":
            return None
        nummern = {tail(str(x)) for x in (request.args.get("ext"), d.get("ext")) if x}
        if nummern - {tail(v.get("number", ""))}:
            return nein if verstoss(f"{name} nennt eine fremde Nummer ({request.path})") else None
        return None

    def pool_device(ext: str, prefix: str = DEVICE_PREFIX, name: str = "") -> str:
        """Geraetename des Pools fuer diese Nummer: der Name aus der App (z.B. SIPMacMini), sonst CSF<ext> bzw.
        MOB<ext> - oder der Telrise-Softphone-Pool, an dem die Nummer haengt (Name passt nicht mehr zur Nummer)."""
        allp = app_pools()
        if name and any(p["device"] == name.upper() for p in allp):
            return name.upper()
        want = (prefix + ext.lstrip("+")).upper()
        pools = [p for p in allp if p["device"].startswith(prefix)
                 or (prefix == DEVICE_PREFIX and not p["device"].startswith(MOBILE_PREFIX))]
        if ohne_cme or any(p["device"] == want for p in pools):
            return want
        try:
            from telrise import parse_voice_register_config
            dns, _ = parse_voice_register_config(router.show("show running-config | section voice register"))
        except Exception:  # noqa: BLE001
            return want
        tags = {t for t, d in dns.items() if tail(d.get("number", "")) == tail(ext)}
        hit = next((p["device"] for p in pools if tags & set(p["dns"])), "")
        return hit or want

    def pool_credentials(ext: str, prefix: str = DEVICE_PREFIX) -> dict:
        """SIP-Zugangsdaten des Pools CSF<ext> (bzw. MOB<ext>): aus telrise (hier gesetzt) oder Klartext aus dem
        Router. Passt der gespeicherte Benutzer nicht mehr zum Pool, gilt er als veraltet."""
        return device_credentials(pool_device(ext, prefix))

    def device_credentials(want: str, pools: list[dict] | None = None) -> dict:
        pool = next((p for p in (pools if pools is not None else app_pools()) if p["device"] == want), None)
        saved = creds_all().get(want)
        if saved and (pool is None or not pool["username"] or pool["username"] == saved["username"]):
            return {"username": saved["username"], "password": saved["password"]}
        if pool and pool["username"] and pool["plain"]:
            return {"username": pool["username"], "password": pool["plain"]}
        return {}

    # ---------------- Tischtelefone einer Nummer (Telefonsteuerung der Apps) ----------------
    # Die Mac- und Windows-App steuern ein Cisco-Telefon per CGI/Execute. Zur Auswahl stehen die Telefone, an denen
    # die Nummer der App hängt; angezeigt wird ihr Name aus der Konfiguration. Adresse: ohne CME aus der Anmeldung bei
    # Kamailio (htable adr), mit CME aus „show voice register pool all brief“. Den Zugang (exec_user/exec_password)
    # prüft Telrise selbst (/ipphone/authenticate), die App fragt kein Passwort mehr ab.
    RE_STEUERBAR = re.compile(r"^(78|79|88|89|99)\d\d")    # Cisco-Telefone mit CGI/Execute (nicht 69xx, ATA)
    adr_cache = {"t": 0.0, "adr": {}}

    def kamailio_adr() -> dict[str, str]:
        if time.monotonic() - adr_cache["t"] > 20 or not adr_cache["t"]:
            adr_cache["t"] = time.monotonic()
            try:
                import sip_trace_web
                import standort_status
                rpc = sip_trace_web.kamailio_rpc(standort_status.rpc_url())
                adr_cache["adr"] = sip_trace_web._htable(rpc("htable.dump", "adr"))
            except Exception:  # noqa: BLE001
                adr_cache["adr"] = {}
        return adr_cache["adr"]

    def tischtelefone(ext: str) -> list[dict]:
        """[{name, modell, adresse, leitung}] – leitung = Index der Leitungstaste mit dieser Nummer (1 …)"""
        out = []
        if ohne_cme:
            adr = {k.lower(): v for k, v in kamailio_adr().items()}
            for name, g in mobiles().items():
                c = g.get("cisco") or {}
                if not c or c.get("modell") not in ("7965", "8845", "8945", "9971"):
                    continue
                nummern = [str(x.get("nummer") or "") for x in c.get("leitungen") or []] or [str(g.get("number") or "")]
                idx = next((i for i, n in enumerate(nummern, 1) if n and tail(n) == tail(ext)), 0)
                if not idx:
                    continue
                wert = adr.get(name.lower(), "")
                ip = wert.rpartition(":")[0] if wert and "/" not in wert else ""
                out.append({"name": name, "modell": str(c.get("typ") or c.get("modell") or ""), "adresse": ip,
                            "leitung": idx})
        else:
            telefone = app.config.get("CME_TELEFONE")
            try:
                pools = telefone() if telefone else []
            except Exception:  # noqa: BLE001
                pools = []
            for p in pools:
                if not RE_STEUERBAR.match(str(p.get("type") or "")):
                    continue
                lines = sorted(p.get("lines") or [], key=lambda x: int(x.get("ln") or 0))
                idx = next((int(x.get("ln") or i) for i, x in enumerate(lines, 1)
                            if x.get("number") and tail(x["number"]) == tail(ext)), 0)
                if not idx:
                    continue
                out.append({"name": p.get("description") or p.get("device_id") or f"Pool {p.get('tag')}",
                            "modell": str(p.get("type") or ""), "adresse": p.get("ip", ""), "leitung": idx})
        return sorted(out, key=lambda t: t["name"].lower())

    def tischtelefon_info(ext: str) -> dict:
        s = ensure()
        return {"user": s.get("exec_user", "telrise"), "password": s.get("exec_password", ""),
                "telefone": tischtelefone(ext)}

    @app.get("/client/v1/telefone")
    def client_telefone():
        return jsonify(ok=True, **tischtelefon_info(ext_arg()))

    def konferenz_code() -> str:
        """Code für „Konferenz“ (gehaltene Gespräche zusammenschalten), leer: gibt es nicht (mit CME, Modul aus)"""
        import modul
        import waehlplan
        return waehlplan.KONFERENZ if ohne_cme and "konferenzen" not in modul.aus(db) else ""

    def klingelton(ext: str) -> dict:
        """Klingelton dieser Nummer für die Apps ({name, id}); leer: die App nimmt ihren eigenen"""
        m = app.config.get("MEDIEN")
        return m["stand"](ext) if m else {}

    @app.get("/client/v1/klingelton")
    def client_klingelton():
        m = app.config.get("MEDIEN")
        ton = m["daten"](ext_arg()) if m else None
        if ton is None:
            return jsonify(ok=False, error="Kein eigener Klingelton."), 404
        return Response(ton, mimetype="audio/wav")

    @app.get("/client/v1/info")
    def client_info():
        ext = ext_arg()
        s = ensure()
        name = str(request.args.get("device", "")).strip()[:40]
        mob = mobile_account(name) if name else {}
        if mob and tail(mob["number"]) != tail(ext):
            # Nummer in telrise geaendert: Apps, die das koennen (follow=1, Android), uebernehmen sie
            if request.args.get("follow") != "1":
                raise AppError(f"Das Gerät {name} gehört nicht zu {ext}.")
            ext = mob["number"]
        if mob:
            geraet_pruefen(name)
        elif verstoss(f"Zugangsdaten für {ext} ohne angelegtes Gerät verlangt"):
            raise AppError("Dieses Gerät ist in Telrise nicht angelegt.")
        r = rec()
        # SIP-Domain der Apps: ein Name (Flexisip nimmt Anmeldungen mit fremder IP-Domain nicht an),
        # Flexisip leitet ihn per Route an CME_HOST weiter
        device = pool_device(ext, DEVICE_PREFIX, "" if mob else name)
        device_raw = next((p["name"] for p in app_pools() if p["device"] == device and p["name"]), device)
        return jsonify(ok=True, ext=ext, device_name=name if mob else device_raw,
                       version=VERSION,
                       number=mob.get("number", "") if mob else "",
                       cme_host=os.environ.get("SIP_DOMAIN", "").strip() or cme_host,
                       # direkte Anmeldung an CME (Mac, wie Jabber): Shared Line funktioniert nur ohne Flexisip
                       cme_ip=cme_host,
                       # TLS nur für Apps, die es können (ab Build 322: Parameter tls=1)
                       gateway=gateway_info(s, request.args.get("tls") == "1"),
                       **zweiter_server(),
                       localpush={"host": s["gateway_host"], "port": s["localpush_port"], "secret": lp_secret(),
                                  "ssids": [x for x in s.get("ssids", "").split(",") if x]},
                       voicemail=pilot(),
                       auth=device_credentials(device),
                       # iPhone/iPad/Vision Pro: Anmeldung nur an Flexisip mit eigenem Namen und Passwort (leer = Gerät
                       # in telrise nicht angelegt)
                       mobile_auth=({"username": next(k for k in mobiles() if k.lower() == name.lower()),
                                     "password": mob["password"]} if mob and mob.get("art") != "telefon" else {}),
                       deskphone=tischtelefon_info(ext),
                       recording={"available": bool(r), "mode": (r["settings"]().get("mode", "always") if r else ""),
                                  # vom Administrator erlaubt (Tab Softphone): sonst zeigen die Apps keinen Aufnahme-Knopf
                                  "erlaubt": s.get("aufnahme", True) is not False},
                       chat=app.config["CHAT_AN"](), konferenz=konferenz_code(),
                       **({"klingelton": klingelton(ext)} if ohne_cme else {}),
                       **({"admin": True} if ohne_cme and mob.get("admin") is True else {}),
                       **(push_key_info(name) if ohne_cme and mob else {}))

    # Rufumleitung der eigenen Nummer (Felder oben bei „Anrufe“ in den Apps), umleitung.py: immer, keine (niemand nimmt ab) und
    # sekunden, geschickt wird nur das Geänderte. Der App-Schlüssel ist für alle gleich: Umleiten darf deshalb nur ein Gerät
    # dieser Nummer. Ziele: "" (aus), "voicemail", "assistenz" oder Rufnummer; "ki" schicken Apps bis Build 1366. assistent_an und
    # assistent_aus: „ki“ oder Nummer einer Person der eigenen Assistenz (assistenten im Stand).

    def umleitung_stand(ext: str) -> dict:
        um = app.config["UMLEITUNG"]
        return {"ok": True, **um.app_stand(ext)}

    def umleitung_da() -> bool:
        return ohne_cme and "UMLEITUNG" in app.config

    @app.get("/client/v1/umleitung")
    def client_umleitung():
        if not umleitung_da():
            return jsonify(ok=False, error="Rufumleitung gibt es hier nicht."), 404
        return jsonify(umleitung_stand(ext_arg()))

    @app.put("/client/v1/umleitung")
    def client_umleitung_setzen():
        import sprachen
        if not umleitung_da():
            return jsonify(ok=False, error="Rufumleitung gibt es hier nicht."), 404
        d = request.get_json(silent=True)
        neu = {k: d[k] for k in ("immer", "keine", "sekunden", "assistent_an", "assistent_aus") if k in d} if isinstance(d, dict) else {}
        if not neu or not all(isinstance(v, int if k == "sekunden" else str) for k, v in neu.items()):
            raise AppError("Ungültige Anfrage.")
        ext, name = ext_arg(d), str(d.get("device") or "").strip()[:40]
        mob = mobile_account(name) if name else {}
        if not mob or mob.get("art") == "telefon" or tail(mob.get("number", "")) != tail(ext):
            raise AppError(f"Das Gerät {name} gehört nicht zu {ext}.")
        geraet_pruefen(name)
        try:
            app.config["UMLEITUNG"].app_setzen(ext, neu)
        except ValueError as e:     # die Meldung nennt oft Nummern, übersetzen kann sie deshalb nur der Server
            return jsonify(ok=False, error=sprachen.satz(str(d.get("sprache") or "de")[:5], str(e))), 400
        return jsonify(umleitung_stand(ext))

    @app.get("/client/v1/calls")
    def client_calls():
        return jsonify(ok=True, calls=my_calls(ext_arg()))

    @app.post("/client/v1/calls/<rid>")
    def client_call_set(rid):
        d = request.get_json(force=True) or {}
        ext = ext_arg(d)
        if not RE_REC_ID.match(rid):
            raise AppError("Ungültiges Gespräch.")
        if rid not in {a["id"] for a in my_calls(ext)}:
            raise AppError("Kein laufendes Gespräch dieser Nebenstelle.")
        on = bool(d.get("on"))
        if settings().get("aufnahme", True) is False:
            raise AppError("Aufnahmen in den Softphones hat der Administrator ausgeschaltet.")
        rec()["set"](rid, on)
        return jsonify(ok=True, on=on)

    def zweiter_server() -> dict:
        """Redundanz: die Adressen beider Server, erst der Hauptserver. Apps melden sich im eigenen Netz an beiden
        per TCP an und telefonieren über den ersten, der antwortet. Fehlt ohne zweiten Server."""
        red = app.config.get("REDUNDANZ")
        server = red.server() if red else []
        if not server:
            return {}
        # Steht als Gateway ein Name, bekommen die Apps auch beide Server als Namen, sonst als IP-Adressen
        namen = not re.fullmatch(r"[\d.]+", settings()["gateway_host"].strip())
        # TLS auch für das zweite Konto (Apps, die tls=1 schicken und die Felder kennen): Port und Name des Zertifikats
        # je Server, sobald er einen Namen hat; ältere Apps nehmen weiter host/port über TCP
        tls_an = (os.environ.get("SIP_GW_TLS", "").strip() or ("1" if os.environ.get("SIP_PUBLIC_DOMAIN", "").strip() else "0")) == "1"
        tls_port = int(os.environ.get("EXT_TLS_PORT", "5061") or 5061)

        def tls(x: dict) -> dict:
            if request.args.get("tls") == "1" and tls_an and x.get("gw"):
                return {"tls": True, "name": x["gw"], "tls_port": tls_port}
            return {"tls": False}
        return {"server": [{"host": namen and x.get("gw") or x["host"], "port": x["port"], "domain": x["domain"],
                            "web": x["public_url"] if namen and str(x.get("public_url", "")).startswith("https://")
                            else x["web"], **tls(x)} for x in server]}

    def rand_namen() -> list[str]:
        """Gekoppelte Rand-Proxys mit Namen: Darüber melden sich die Apps an, wenn das Gateway selbst nicht antwortet. Der
        Port ist derselbe, das Zertifikat lautet dort auf SIP_GW_NAME (die App prüft weiter diesen Namen)."""
        if not ohne_cme:
            return []
        try:
            zeilen = db.anlage().execute("SELECT proxy_adresse FROM standort WHERE art = 'rand' AND proxy = 1 "
                                         "AND proxy_adresse != '' ORDER BY id").fetchall()
        except Exception as e:      # noqa: BLE001 – ohne Ausweichweg geht die Antwort trotzdem hinaus
            print(f"Rand-Proxys nicht lesbar: {type(e).__name__}", flush=True)
            return []
        return [r[0].partition(":")[0] for r in zeilen]

    def gateway_info(s: dict, app_tls: bool = True) -> dict:
        """Gateway für die Apps: TLS (Kamailio, EXT_TLS_PORT), wenn der Zugang von außen an ist und die Apps den
        Namen des Zertifikats (SIP_GW_NAME) nutzen – sonst TCP auf SIP_GW_PORT."""
        name = acme.gateway_name(db) if ohne_cme else os.environ.get("SIP_GW_NAME", "").strip()
        # Adressen <name>@SIP_PUBLIC_DOMAIN (Konferenzräume, Aliasse): Apps, die direkt an der CME hängen (Mac),
        # schicken sie an Kamailio (TCP EXT_SIP_PORT) – intern zeigt der SRV-Eintrag der Domain auf CUCM/CME
        uri = {"domain": os.environ.get("SIP_PUBLIC_DOMAIN", "").strip().lower(),
               "ext_port": int(os.environ.get("EXT_SIP_PORT", "5060") or 5060), "domains": sip_domains()}
        tls = (os.environ.get("SIP_GW_TLS", "").strip() or ("1" if os.environ.get("SIP_PUBLIC_DOMAIN", "").strip() else "0")) == "1"
        host = s["gateway_host"]
        if ohne_cme and app_tls and tls and name:
            # Steht als Gateway die IP-Adresse eines Servers, bekommen Apps mit TLS trotzdem den Namen: Nur er geht auch
            # unterwegs. Mit zweitem Server immer der Name des Hauptservers, gleich welcher der beiden gefragt wird.
            red = app.config.get("REDUNDANZ")
            server = red.server() if red else []
            haupt = (server[0].get("gw") if server else "") or name
            if host.lower() in {x.lower() for x in (host_ip, *(x["host"] for x in server)) if x}:
                host = name = haupt
            elif host.lower() == haupt.lower():
                name = haupt
        if app_tls and tls and name and host.lower() == name.lower():
            return {"host": host, "port": int(os.environ.get("EXT_TLS_PORT", "5061") or 5061),
                    "transport": "tls", "tcp_port": s["gateway_port"], "ausweich": rand_namen(), **uri}
        return {"host": s["gateway_host"], "port": s["gateway_port"], "transport": "tcp", **uri}

    # ---------------- Voicemail und Gesprächsaufnahmen in den Apps ----------------
    # Wie Visual Voicemail am 8845 (vvm.py) und die Benutzerseite (portal.py), aber mit dem App-Schlüssel: nur
    # das Postfach bzw. die Aufnahmen der Nebenstelle der App.

    RE_VM_FOLDER = re.compile(r"^(INBOX|Old)$")
    RE_VM_FILE = re.compile(r"^msg\d{4}$")

    def vm() -> dict:
        v = app.config.get("VOICEMAIL") or {}
        return v if v.get("enabled") and "msg_path" in v else {}    # enabled ist hier ein Wert (voicemail.py)

    def my_boxes(ext: str) -> list[str]:
        """Postfächer (mbid) der Nebenstelle, ohne CME auch die ihrer Gruppen (postfach.py)"""
        v = vm()
        if not v:
            return []
        if "boxes" in v:
            return v["boxes"](ext)
        box = next((n for n in v["settings"]()["mailboxes"] if tail(n) == tail(ext)), None)
        return [v["mbid"](box)] if box else []

    def vm_check(ext: str, box: str, folder: str, file: str) -> dict:
        v = vm()
        if not (box in my_boxes(ext) and RE_VM_FOLDER.match(folder) and v.get("kennung", RE_VM_FILE).fullmatch(file)):
            raise AppError("Nachricht nicht gefunden.")
        return v

    @app.get("/client/v1/voicemail")
    def client_voicemail():
        ext = ext_arg()
        boxes, v, msgs = my_boxes(ext), vm(), []
        for box in boxes:
            gruppe = v["gruppe"](box) if "gruppe" in v else ""
            for m in v["messages"](box):
                if gruppe:
                    wer = m["caller_name"] or m["caller"]
                    m["caller_name"] = f"{gruppe}: {wer}" if wer else gruppe
                msgs.append({**m, "box": box, "new": m["folder"] == "INBOX"})
        if len(boxes) > 1:
            msgs.sort(key=lambda m: -m["time"])
        return jsonify(ok=True, box=boxes[0] if boxes else "", messages=msgs)

    @app.get("/client/v1/voicemail/<box>/<folder>/<file>/audio")
    def client_voicemail_audio(box, folder, file):
        p = vm_check(ext_arg(), box, folder, file)["msg_path"](box, folder, file).with_suffix(".wav")
        if not p.exists():
            return jsonify(ok=False, error="Aufnahme nicht gefunden"), 404
        return send_file(p, mimetype="audio/wav", max_age=0, conditional=True)

    @app.get("/client/v1/voicemail/<box>/<folder>/<file>/video")
    def client_voicemail_video(box, folder, file):
        """MP4, nur bei Nachrichten mit "video": true (nur ohne CME)"""
        v = vm_check(ext_arg(), box, folder, file)
        if "video" not in v:
            return jsonify(ok=False, error="Zu dieser Nachricht gibt es kein Video."), 404
        return send_file(v["video"](box, folder, file), mimetype="video/mp4", max_age=0, conditional=True)

    @app.post("/client/v1/voicemail/<box>/<folder>/<file>")
    def client_voicemail_set(box, folder, file):
        """{"ext": …, "heard": true|false} – gehört (Old) bzw. neu (INBOX)"""
        d = request.get_json(force=True) or {}
        v = vm_check(ext_arg(d), box, folder, file)
        to = "Old" if d.get("heard") else "INBOX"
        if to != folder or "kennung" in v:            # ohne CME zählt, wo die Nachricht wirklich liegt
            v["msg_action"](box, folder, file, {"Action": "VoicemailMove", "ToFolder": to})
        return jsonify(ok=True)

    @app.delete("/client/v1/voicemail/<box>/<folder>/<file>")
    def client_voicemail_delete(box, folder, file):
        vm_check(ext_arg(), box, folder, file)["msg_action"](box, folder, file, {"Action": "VoicemailRemove"})
        return jsonify(ok=True)

    def rec_files() -> dict:
        r = app.config.get("RECORDING") or {}
        try:
            return r if r and r["enabled"]() and "audio" in r else {}
        except Exception:  # noqa: BLE001
            return {}

    def rec_check(ext: str, rid: str) -> dict:
        r = rec_files()
        if not (r and RE_REC_ID.match(rid) and r["may"](rid, [ext])):
            raise AppError("Aufnahme nicht gefunden.")
        return r

    @app.get("/client/v1/recordings")
    def client_recordings():
        ext = ext_arg()
        r = rec_files()
        return jsonify(ok=True, enabled=bool(r), recordings=r["list"]([ext]) if r else [])

    @app.get("/client/v1/recordings/<rid>/audio")
    def client_recording_audio(rid):
        p = rec_check(ext_arg(), rid)["audio"](rid)
        if not p:
            return jsonify(ok=False, error="Aufnahme nicht gefunden"), 404
        return send_file(p, mimetype="audio/mpeg" if p.suffix == ".mp3" else "audio/wav", max_age=0, conditional=True)

    @app.delete("/client/v1/recordings/<rid>")
    def client_recording_delete(rid):
        rec_check(ext_arg(), rid)["delete"](rid)
        return jsonify(ok=True)

    # ---------------- Mitteilungen an die Mobilgeräte (gehaltene Gespräche) ----------------

    RE_APNS_TOKEN = re.compile(r"^[0-9a-fA-F]{32,200}$")
    RE_BUNDLE = re.compile(r"[A-Za-z0-9-]{1,60}(?:\.[A-Za-z0-9-]{1,60}){1,8}")
    RE_FCM_TOKEN = re.compile(r"^[A-Za-z0-9_:\-]{32,400}$")
    outbox = data / "outbox"

    @app.post("/client/v1/push")
    def client_push():
        """{"device": "MOBIphone", "token": "<APNs-Token hex>", "env": "prod|sandbox", "sprache": "en"} – normaler Push-Token der App
        (Mitteilungen; der VoIP-Token für Anrufe steckt in der Anmeldung bei Flexisip)."""
        d = request.get_json(force=True) or {}
        name = str(d.get("device", "")).strip()
        fcm = str(d.get("fcm", "")).strip()
        token = str(d.get("token", "")).strip()
        env = "sandbox" if d.get("env") == "sandbox" else "prod"
        if fcm:
            # Android: {"device", "fcm": "<FCM-Token>"} – Mitteilungen per FCM über den push-relay
            if not RE_FCM_TOKEN.match(fcm):
                raise AppError("Ungültiger FCM-Token.")
        elif not RE_APNS_TOKEN.match(token):
            raise AppError("Ungültiger Push-Token.")
        geraet_pruefen(name)
        with lock:
            m = mobiles()
            key = next((k for k in m if k.lower() == name.lower()), None)
            if key is None:
                raise AppError(f"{name or 'Das Gerät'} ist nicht als Mobilgerät angelegt.")
            if fcm:
                m[key]["fcm"] = {"token": fcm, "set": time.strftime("%Y-%m-%d %H:%M")}
            else:
                bundle = str(d.get("bundle", "")).strip()       # Kennung der App: entscheidet, wohin Apple den Push stellt
                sprache = str(d.get("sprache", ""))[:2].lower()         # Sprache der Mitteilungen; ältere Apps: deutsch
                m[key]["apns"] = {"token": token.lower(), "env": env, "set": time.strftime("%Y-%m-%d %H:%M"),
                                  **({"bundle": bundle} if RE_BUNDLE.fullmatch(bundle) else {}),
                                  **({"sprache": sprache} if re.fullmatch(r"[a-z]{2}", sprache) else {})}
            mobile_save(m)
        return jsonify(ok=True)

    @app.post("/client/v1/held")
    def client_held():
        """{"device": "MOBiPhone", "held": "1"|"0", "callId", "localTag", "remoteTag", "remoteURI", "remoteName"}:
        eine App hält ein Gespräch bzw. nicht mehr. Was daraus folgt, entscheidet die Anlage (anlage.py, app_held)."""
        d = request.get_json(force=True) or {}
        name = str(d.get("device", "")).strip()
        m = mobiles()
        key = next((k for k in m if k.lower() == name.lower()), None)
        print(f"Softphone: {key or f'unbekanntes Gerät {name[:40]!r}'} meldet "
              f"{'gehalten' if str(d.get('held', '')).lower() in ('1', 'true') else 'nicht mehr gehalten'}", flush=True)
        if key is None:
            return jsonify(ok=True, sent=0)          # z. B. Mac an der CME: sieht die Shared Line selbst
        call_id = str(d.get("callId", "")).strip()
        if not call_id or len(call_id) > 200:
            raise AppError("Call-ID fehlt.")
        held = str(d.get("held", "")).lower() in ("1", "true")
        dlg = {"remote_name": str(d.get("remoteName", ""))[:80]}
        if held:
            for k, f in (("local_tag", "localTag"), ("remote_tag", "remoteTag"), ("remote_uri", "remoteURI")):
                dlg[k] = str(d.get(f, "")).strip()[:200]
            if not (dlg["local_tag"] and dlg["remote_tag"] and dlg["remote_uri"].startswith("sip:")):
                raise AppError("Dialog-Daten fehlen.")
        number = m[key].get("number", "")
        n = app.config["ANLAGE"].app_held(number, call_id, key, held, dlg)
        return jsonify(ok=True, sent=n)

    def queue_push(token: str, env: str, payload: dict, collapse: str = "", alert: bool = True) -> None:
        """Auftrag für den push-relay (gemeinsames Volume): er verschickt ihn per APNs und löscht die Datei."""
        job = {"time": time.time(), "token": token, "env": env, "payload": payload, "collapse": collapse,
               "type": "alert" if alert else "background"}
        bundle = next((v["apns"]["bundle"] for v in mobiles().values()
                       if v.get("apns", {}).get("token") == token and v["apns"].get("bundle")), "")
        if bundle:
            job["bundle"] = bundle
        _write(outbox / f"{time.time_ns()}-{secrets.token_hex(3)}.json", json.dumps(job), 0o600)

    def queue_fcm(token: str, data: dict) -> None:
        """Auftrag für den push-relay: FCM-Datennachricht an ein Android-Gerät."""
        job = {"time": time.time(), "provider": "fcm", "token": token,
               "data": {k: str(v) for k, v in data.items()}}
        _write(outbox / f"{time.time_ns()}-{secrets.token_hex(3)}.json", json.dumps(job), 0o600)

    def notify_held(kind: str, number: str, d: dict, holder: str, exclude: str = "") -> int:
        """sharedline: auf einem anderen Gerät gehalten -> Mitteilung „Übernehmen“; fortgesetzt -> wieder entfernen.
        exclude: Mobilgerät, das selbst hält (/client/v1/held), bekommt keine Mitteilung."""
        # Apps ohne APNs (Windows): dieselbe Meldung über den Long-Poll /client/v1/events. Das haltende Gerät
        # erkennt sich selbst an "holder" bzw. an der eigenen Call-ID.
        if kind == "held":
            notify_event(number, {"type": "held", "callId": d.get("call_id", ""), "localTag": d.get("local_tag", ""),
                                  "remoteTag": d.get("remote_tag", ""), "remoteURI": d.get("remote_uri", ""),
                                  "remoteName": d.get("remote_name", ""), "holder": holder})
        else:
            notify_event(number, {"type": "heldEnd", "callId": d.get("call_id", "")})
        off = signed_off()
        same = [(k, v) for k, v in mobiles().items()
                if tail(v.get("number", "")) == tail(number) and k.lower() != exclude.lower() and k.lower() not in off]
        call_id = d.get("call_id", "")
        # Android: FCM-Datennachricht mit denselben Feldern wie das Long-Poll-Ereignis
        fcm_targets = [v["fcm"]["token"] for _, v in same if v.get("fcm", {}).get("token")]
        if kind == "held":
            fdata = {"type": "held", "callId": call_id, "localTag": d.get("local_tag", ""),
                     "remoteTag": d.get("remote_tag", ""), "remoteURI": d.get("remote_uri", ""),
                     "remoteName": d.get("remote_name", ""), "holder": holder}
        else:
            fdata = {"type": "heldEnd", "callId": call_id}
        for t in fcm_targets:
            queue_fcm(t, fdata)
        targets = [v["apns"] for _, v in same if v.get("apns", {}).get("token")]
        if not targets:
            return len(fcm_targets)
        collapse = "held-" + re.sub(r"[^\w-]", "", call_id)[:40]
        if kind == "held":
            other = d.get("remote_uri", "").removeprefix("sip:").split("@")[0]
            title = d.get("remote_name") or other
            payload = {
                "aps": {"alert": {},
                        "sound": "default", "category": "HELD_CALL", "thread-id": "held"},
                "held": {"callId": call_id, "localTag": d.get("local_tag", ""), "remoteTag": d.get("remote_tag", ""),
                         "remoteURI": d.get("remote_uri", ""), "remoteName": d.get("remote_name", ""),
                         "holder": holder},
            }
            for t in targets:
                s = t.get("sprache", "")
                payload["aps"]["alert"] = {"title": title or sprachen.text(s, "Gespräch"),
                                           "body": sprachen.text(s, "Gehalten – tippen zum Übernehmen")}
                queue_push(t["token"], t.get("env", "prod"), payload, collapse)
            print(f"Softphone: gehalten {title or 'Gespräch'} ({number}) -> Mitteilung an {len(targets)} Gerät(e)", flush=True)
        else:
            # Einen stillen Push stellt iOS verspaetet oder gar nicht zu, "Übernehmen" blieb dann stehen. Deshalb ersetzt
            # eine lautlose Mitteilung mit derselben Collapse-ID die alte; content-available weckt die App, die sie ganz
            # entfernt. "held" ohne remoteURI: Die App findet die Mitteilung ueber die Call-ID, bietet aber nichts an.
            payload = {"aps": {"alert": {}, "interruption-level": "passive",
                               "thread-id": "held", "content-available": 1},
                       "held": {"callId": call_id}, "heldEnd": {"callId": call_id}}
            for t in targets:
                payload["aps"]["alert"] = {"title": sprachen.text(t.get("sprache", ""), "Nicht mehr gehalten")}
                queue_push(t["token"], t.get("env", "prod"), payload, collapse)
        return len(targets) + len(fcm_targets)

    # Ereignisse für die Apps (z.B. „jemand wartet in der Lobby“): iOS per Push, Mac per Long-Poll auf /client/v1/events
    events: list[dict] = []
    events_cv = threading.Condition()
    event_seq = [int(time.time() * 1000)]       # wächst auch über Neustarts, die App merkt sich den letzten Stand

    def notify_event(ext: str, ev: dict) -> None:
        """Ereignis an alle Apps der Nebenstelle: Mac (Long-Poll) und iPhone/iPad (Alert-Push)"""
        with events_cv:
            event_seq[0] = max(event_seq[0] + 1, int(time.time() * 1000))
            events.append({"id": event_seq[0], "ext": ext if ext == "*" else tail(ext), "time": time.time(), **ev})
            del events[:-100]
            events_cv.notify_all()
        if ev.get("type") == "lobby":
            targets = [v["apns"] for v in mobiles().values()
                       if tail(v.get("number", "")) == tail(ext) and v.get("apns", {}).get("token")]
            payload = {"aps": {"alert": {},
                               "sound": "default", "category": "JITSI_LOBBY", "thread-id": "lobby"},
                       "lobby": {"room": ev.get("room", ""), "name": ev.get("name", ""), "url": ev.get("url", "")}}
            for t in targets:
                s = t.get("sprache", "")
                payload["aps"]["alert"] = {"title": f"Lobby {ev.get('room', '')}",
                                           "body": sprachen.text(s, "{0} wartet – tippen zum Öffnen",
                                                                 ev.get("name") or sprachen.text(s, "Jemand"))}
                queue_push(t["token"], t.get("env", "prod"), payload)
            android = [v["fcm"]["token"] for v in mobiles().values()
                       if tail(v.get("number", "")) == tail(ext) and v.get("fcm", {}).get("token")]
            for t in android:
                queue_fcm(t, {"type": "lobby", "room": str(ev.get("room", "")), "name": str(ev.get("name", "")),
                              "url": str(ev.get("url", ""))})
            print(f"Softphone: Lobby {ev.get('room')} -> {ext} ({len(targets) + len(android)} Mobilgerät(e))", flush=True)

    # Jede Änderung, die eine App betrifft, schiebt telrise an: Alle 10 s (und gleich nach dem Speichern) vergleicht es, was
    # die Apps mit /client/v1/info bekämen, mit dem zuletzt gemeldeten Stand (Datei, übersteht Neustarts und Updates) und
    # stößt genau die betroffenen Geräte an. Die Apps holen sich die Werte dann selbst (im Anstoß steht kein Inhalt).
    stand_path, stand_lock = data / "app-stand.json", threading.Lock()

    def app_stand() -> dict[str, dict]:
        s = settings()
        alle = [gateway_info(s, True), gateway_info(s, False), zweiter_server(), s["localpush_port"], s.get("ssids", ""),
                lp_secret(), pilot(), app.config["CHAT_AN"](), konferenz_code(), s.get("aufnahme", True) is not False,
                os.environ.get("SIP_DOMAIN", ""), s.get("exec_password", "")]
        r = rec()
        alle.append(r["settings"]().get("mode", "") if r else "")
        aus = {}
        for name, v in mobiles().items():
            if v.get("art") == "telefon":
                continue
            eigen = [name, v.get("number", ""), v.get("password", "")]
            if ohne_cme:                 # mit CME fragte das jedes Mal den Router
                eigen.append([(t["name"], t["leitung"]) for t in tischtelefone(v.get("number", ""))])
                if v.get("admin") is True:
                    eigen.append("admin")
                if ton := klingelton(v.get("number", "")):      # ohne eigenen Ton bleibt der Stand wie vor dem Update
                    eigen.append(ton)
            h = hashlib.sha256(json.dumps([alle, eigen], sort_keys=True, default=str).encode()).hexdigest()[:16]
            aus[name] = {"stand": h, "nummer": tail(v.get("number", ""))}
        return aus

    def apps_abgleichen() -> None:
        red = app.config.get("REDUNDANZ")
        if demo or (red and red.passiv):
            return
        with stand_lock:
            neu = app_stand()
            try:
                alt = json.loads(stand_path.read_text())
            except (OSError, ValueError):
                alt = None
            if alt == neu:
                return
            _write(stand_path, json.dumps(neu), 0o600)
        if alt is None:                  # erster Lauf: nichts zu vergleichen
            return
        namen = [n for n in neu if n in alt and alt[n].get("stand") != neu[n]["stand"]]
        # auch an die bisherige Nummer: dort hört die App noch zu
        nummern = {x for n in namen for x in (neu[n]["nummer"], alt[n].get("nummer")) if x}
        for x in (["*"] if len(nummern) > 10 else sorted(nummern)):
            notify_event(x, {"type": "server"})
        m = mobiles()
        for n in namen:
            v = m.get(n, {})
            if v.get("apns", {}).get("token"):
                queue_push(v["apns"]["token"], v["apns"].get("env", "prod"),
                           {"aps": {"content-available": 1}, "server": {"neu": 1}}, "server", alert=False)
            if v.get("fcm", {}).get("token"):
                queue_fcm(v["fcm"]["token"], {"type": "server"})
        if namen:
            print(f"Softphone: Einstellungen geändert, {len(namen)} App(s) angestoßen", flush=True)

    def apps_wache() -> None:
        while True:
            time.sleep(10)
            try:
                apps_abgleichen()
            except Exception as e:  # noqa: BLE001
                print(f"Softphone: Abgleich mit den Apps gescheitert ({type(e).__name__}: {e})", flush=True)

    def praesenz_geaendert() -> None:
        with events_cv:
            events_cv.notify_all()
    app.config["PRAESENZ"].beobachter.append(praesenz_geaendert)
    chat_web.register(app, db, cfgdir, data, notify_event, queue_push, mobiles, signed_off, demo, queue_fcm)

    # Wartende Long-Polls: Jeder hält bis zu 25 s einen der 128 waitress-Threads (telrise.WAITRESS_THREADS). Insgesamt
    # höchstens drei Viertel davon und je Nummer 6, sonst ließe sich die Oberfläche mit offenen Abfragen lahmlegen.
    # Wer darüber liegt, bekommt sofort eine leere Antwort (die Apps warten dann 2 s und fragen neu).
    warten_max, warten_je_nummer = 96, 6
    wartende: dict[str, int] = {}
    wartende_sperre = threading.Lock()

    @app.get("/client/v1/events")
    def client_events():
        """Long-Poll: neue Ereignisse der Nebenstelle seit `since`; wartet bis zu `wait` s (max. 25).
        Mit `praesenz=<Stand>` endet das Warten auch, wenn sich die Besetztanzeige geändert hat; die Antwort nennt
        immer den aktuellen Stand (`praesenz`). Präsenz läuft über einen eigenen Zähler, nicht über den Ereignispuffer."""
        ext = tail(ext_arg())
        pz = app.config["PRAESENZ"]
        try:
            since = int(request.args.get("since", "0"))
            pstand = int(request.args["praesenz"]) if "praesenz" in request.args else None
            wait = min(max(float(request.args.get("wait", "25")), 0), 25)
        except ValueError:
            raise AppError("since/wait ungültig.")

        def mine():
            return [e for e in events if e["id"] > since and e["ext"] in (ext, "*") and time.time() - e["time"] < 600]
        with events_cv:
            if since <= 0:                       # erster Aufruf: nur den Stand holen, nichts Altes melden
                return jsonify(ok=True, events=[], last=event_seq[0], praesenz=pz.stand)
            found = mine()
            if not found and wait:
                with wartende_sperre:
                    frei = sum(wartende.values()) < warten_max and wartende.get(ext, 0) < warten_je_nummer
                    if frei:
                        wartende[ext] = wartende.get(ext, 0) + 1
                if frei:
                    try:
                        events_cv.wait_for(lambda: bool(mine()) or (pstand is not None and pz.stand != pstand), timeout=wait)
                    finally:
                        with wartende_sperre:
                            wartende[ext] -= 1
                            if wartende[ext] <= 0:
                                del wartende[ext]
                    found = mine()
            return jsonify(ok=True, events=[{k: v for k, v in e.items() if k != "ext"} for e in found],
                           last=max([since, event_seq[0]]), praesenz=pz.stand)

    # fuer sharedline.py: Mobilgeraete-Pools anmelden, Passwoerter der Apps pruefen, gehaltene Gespräche melden
    def aendern(name: str, fn, neustart: bool = False) -> dict:
        """Eintrag eines Geräts unter der Sperre ändern: fn(eintrag, alle) darf AppError werfen. Gibt den Namen zurück."""
        with lock:
            m = mobiles()
            key = next((k for k in m if k.lower() == name.lower()), None)
            if key is None:
                raise AppError("Unbekanntes Gerät.")
            fn(m[key], m)
            mobile_save(m, (key,) if neustart else ())
            return key

    def umnummerieren(alt: str, neu: str) -> None:
        """Interne Nummer eines Anschlusses geändert (umnummerieren.py): seine Geräte und weitere Leitungen an Cisco-Telefonen.
        Kennwörter bleiben. Cisco-Telefone, die ihn als Leitung, Kurzwahl oder BLF haben, starten neu."""
        with lock:
            m, namen = mobiles(), []
            kurz = {mac for mac, e in (db.get("cisco", {}).get("kurzwahl") or {}).items() if any(k.get("number") == neu for k in e)}
            for k, v in m.items():
                c = v.get("cisco") or {}
                weitere = [l for l in c.get("leitungen") or [] if l.get("nummer") == alt]
                if v.get("number") == alt or weitere:
                    if v.get("number") == alt:
                        v["number"], v["set"] = neu, time.strftime("%Y-%m-%d %H:%M")
                    for l in weitere:
                        l["nummer"] = neu
                    namen.append(k)
                elif c.get("mac") in kurz:
                    namen.append(k)
            mobile_save(m, tuple(namen))

    app.config["PHONEAPP_MOBILE"] = {"mobiles": mobiles, "aendern": aendern, "umnummerieren": umnummerieren, "prefix": MOBILE_PREFIX, "pools": app_pools, "credentials": device_credentials,
                                     "account": mobile_account, "pruefen": geraet_pruefen, "admin_pruefen": admin_pruefen, "notify_held": notify_held, "app_registered": app_registered,
                                     "notify_event": notify_event, "tischtelefone": tischtelefon_info,
                                     "app_einrichten": app_einrichten, "server_url": server_url}

    if not demo:
        write_flexisip_passwd()
        write_geraete()                      # ohne CME: Datei für den Relay (z. B. nach geleertem Volume)
        # erst nach dem Start aller Teile (Faxnummern aus vmapps)
        threading.Timer(5, write_sip_aliases).start()
        threading.Thread(target=apps_wache, name="apps-wache", daemon=True).start()
        try:
            ensure()
        except OSError as e:
            print(f"Softphone: {data} nicht beschreibbar ({e})", flush=True)
