"""Let's-Encrypt-Zertifikat für das SIP-Gateway (Kamailio: TLS 5061 unter SIP_GW_NAME und den SIP-Domains).

Ausgestellt per DNS-Challenge mit lego (im Image unter /usr/local/bin/lego), wie im Nginx Proxy Manager:
DNS-Anbieter wählen und die Zugangsdaten als KEY=Wert-Zeilen eintragen (Namen wie in der lego-Doku,
https://go-acme.github.io/lego/dns/). Ablage im Volume softphone-data:
  /data/push/acme/              Konto und Zertifikate von lego
  /data/push/tls/cert.pem       Zertifikat mit Kette  } liest Kamailio (TLS_CERT_DIR), übernimmt Änderungen
  /data/push/tls/key.pem        privater Schlüssel    } binnen 20 s ohne Neustart (tls.reload)
Einstellungen (mit den Zugangsdaten) in der Datenbank (db.py, telrise-acme). Verlängert wird automatisch 30 Tage vor Ablauf.
"""
from __future__ import annotations

import json
import os
import ipaddress
import re
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable

from flask import jsonify, request, send_file

from db import open_db

BASE = Path(__file__).resolve().parent

LEGO = os.environ.get("LEGO_BIN", "/usr/local/bin/lego")
MASK = "********"
RENEW_DAYS = 30
# Sekunden zwischen TXT-Eintrag und Prüfung. lego sieht den Eintrag bei den Nameservern schon nach wenigen Sekunden,
# Let's Encrypt fragt aber von mehreren Orten und bekam dort bei All-Inkl noch nichts oder den Wert des vorigen Versuchs.
WAIT, WAIT_MAX = 120, 900

# Häufige Anbieter: lego-Name -> (Anzeige, Variablen). Andere: Name aus der lego-Doku und eigene Variablen.
PROVIDERS = {
    "allinkl": ("All-Inkl (KAS)", ["ALL_INKL_LOGIN", "ALL_INKL_PASSWORD"]),
    "cloudflare": ("Cloudflare", ["CF_DNS_API_TOKEN"]),
    "hetzner": ("Hetzner", ["HETZNER_API_KEY"]),
    "ionos": ("IONOS", ["IONOS_API_KEY"]),
    "netcup": ("netcup", ["NETCUP_CUSTOMER_NUMBER", "NETCUP_API_KEY", "NETCUP_API_PASSWORD"]),
    "inwx": ("INWX", ["INWX_USERNAME", "INWX_PASSWORD"]),
    "ovh": ("OVH", ["OVH_ENDPOINT", "OVH_APPLICATION_KEY", "OVH_APPLICATION_SECRET", "OVH_CONSUMER_KEY"]),
    "gandiv5": ("Gandi", ["GANDIV5_PERSONAL_ACCESS_TOKEN"]),
    "desec": ("deSEC", ["DESEC_TOKEN"]),
    "duckdns": ("Duck DNS", ["DUCKDNS_TOKEN"]),
    "ipv64": ("IPv64", ["IPV64_API_KEY"]),
    "digitalocean": ("DigitalOcean", ["DO_AUTH_TOKEN"]),
    "route53": ("Amazon Route 53", ["AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_REGION"]),
    "godaddy": ("GoDaddy", ["GODADDY_API_KEY", "GODADDY_API_SECRET"]),
    "porkbun": ("Porkbun", ["PORKBUN_API_KEY", "PORKBUN_SECRET_API_KEY"]),
}

METHODEN = ("dns", "http")
HTTP_PORT = ":8089"       # Traefik leitet /.well-known/acme-challenge/ (Port 80) an diesen Port von telrise


def http_moeglich() -> bool:
    """HTTP-01 braucht den eigenen Traefik der Installation (leitet Port 80 an HTTP_PORT); im CME-Stack nur DNS."""
    return bool(os.environ.get("TRAEFIK_IP", "").strip())


# Haken nach erfolgreicher Ausstellung oder Verlängerung, je mit der Liste der Domains. Registriert anlage_asterisk
# (Installation); ein Fehler in einem Haken wird protokolliert und stört weder die Ausstellung noch die anderen.
nach_ausstellung: list[Callable[[list[str]], None]] = []

RE_PROVIDER = re.compile(r"^(?!exec$)[a-z0-9]{2,30}$")          # exec startete ein Programm im Container
OHNE_CNAME = "LEGO_DISABLE_CNAME_SUPPORT"
RE_KEY_GESPERRT = re.compile(rf"(?!{OHNE_CNAME}$)(PATH|HOME|SHELL|(LD|EXEC|LEGO|SSL|PYTHON|GO)_.*|GO[A-Z]+)")
RE_KEY = re.compile(r"^[A-Z][A-Z0-9_]{1,60}$")
RE_DOMAIN = re.compile(r"^(\*\.)?(?=.{4,200}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
RE_EMAIL = re.compile(r"^[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,190}\.[A-Za-z]{2,24}$")
RE_RESOLVER = re.compile(r"^[0-9a-fA-F.:\[\]]{3,60}(:[0-9]{1,5})?$")


# Let's Encrypt findet hin und wieder nicht, was es im Schritt davor selbst angelegt hat (vermutlich noch nicht
# abgeglichene Server, gesehen am 20.12.): 404 „Certificate not found“, 404 „No such authorization“, 403 beim Abschluss
# „authorizations for these identifiers not found“. Ein neuer Versuch hilft; schon geprüfte Namen überspringt lego.
# Bei „Certificate not found“ ist das Zertifikat schon ausgestellt und zählt (5 gleiche je Woche): nur 2 Wiederholungen.
VERSUCHE, VERSUCHE_AUSGESTELLT, VERSUCH_PAUSE = 6, 3, 30
RE_AUSGESTELLT = re.compile(r"acme: error: 404 :: .*Certificate not found", re.I)
RE_VORUEBERGEHEND = re.compile(r"acme: error: 40[34] :: .*(Certificate not found|No such authorization|No such order"
                               r"|No order for ID|authorizations for these identifiers not found)", re.I)
# All-Inkl lehnt Anfragen ab, die zu dicht aufeinander folgen. Die Pause zwischen den eigenen hält lego ein, von anderen
# Programmen am selben Konto (zweiter Server, weitere Zertifikate) weiß es nichts. Nur beim Eintragen, dort bricht lego ab.
RE_ZU_SCHNELL = re.compile(r"error presenting token: .*flood_protection", re.I)
ZU_SCHNELL_PAUSE = 60


def nochmal(ausgabe: str, versuch: int, ausgestellt: int) -> bool:
    """Nach dem gescheiterten Versuch Nr. versuch noch einmal? ausgestellt = so oft kam schon „Certificate not found“"""
    return versuch < VERSUCHE and ausgestellt < VERSUCHE_AUSGESTELLT and bool(RE_VORUEBERGEHEND.search(ausgabe) or RE_ZU_SCHNELL.search(ausgabe))


class AcmeError(Exception):
    pass


def parse_env(text: str) -> dict[str, str]:
    """KEY=Wert-Zeilen (Kommentare mit #); ungültige Namen -> Fehler"""
    out = {}
    for line in str(text or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        k, sep, v = line.partition("=")
        k = k.strip()
        if not sep or not RE_KEY.match(k) or RE_KEY_GESPERRT.fullmatch(k):
            raise AcmeError(f"Zugangsdaten: „{k[:40]}“ ist keine Zeile der Form NAME=Wert.")
        out[k] = v.strip()
    return out


def merge_env(new: dict[str, str], old: dict[str, str]) -> dict[str, str]:
    """Ausgeblendete Werte (********) aus der Oberfläche behalten den gespeicherten Wert"""
    return {k: (old.get(k, "") if v == MASK else v) for k, v in new.items()}


def app_name(db, domains: list[str]) -> str:
    """Name, unter dem die Apps das Gateway erreichen (Tab Einstellungen), wenn das Zertifikat ihn enthält; sonst leer"""
    host = str((db.get("telrise-phoneapp", {}) or {}).get("gateway_host") or "").strip().lower()
    return host if host and host in {str(x).lower() for x in domains} else ""


def eigener_name(domains: list[str], bisher: str = "") -> str:
    """Name im Zertifikat, der laut DNS auf diesen Server zeigt, sonst der erste. Der erste ist oft die Domain der Adressen
    (example.de), dahinter steht ein anderer Server. Am Zweitserver nennt das eingestellte Gateway den Hauptserver, also hilft
    app_name dort nicht. Antwortet der DNS nicht, bleibt es beim bisherigen Namen: Ein Wechsel startet Kamailio neu."""
    if len(domains) < 2:
        return domains[0]
    ich = {os.environ.get(k, "").strip() for k in ("VM_HOST_IP", "HOST_IP", "SIP_PUBLIC_IP")} - {""}
    adressen = {d: aufloesen(d)[0] for d in domains if not d.startswith("*.")}
    meine = [d for d, a in adressen.items() if ich & set(a)]
    if bisher in (meine or ([] if any(adressen.values()) else domains)):
        return bisher
    return meine[0] if meine else domains[0]


ZWEITE_EBENE = {"co", "com", "org", "net", "gov", "ac", "edu", "or", "ne"}      # example.co.uk ist schon die Domain
# Dynamische Namen: Die Domain dahinter gehört dem Anbieter, der ganze Name ist die eigene
DYNDNS = {"duckdns.org", "ipv64.net", "ipv64.de", "any64.de", "eth64.de", "home64.de", "iot64.de", "lan64.de", "nas64.de", "srv64.de", "tcp64.de",
          "udp64.de", "vpn64.de", "wan64.de", "myfritz.net", "dyndns.org", "ddns.net", "no-ip.org", "dedyn.io", "goip.de", "selfhost.eu",
          "spdns.de", "synology.me", "myds.me", "dynv6.net"}


def domaene(name: str) -> str:
    """Domain zu einem Servernamen: telefon.example.de -> example.de"""
    t = name.lower().split(".")
    return name.lower() if len(t) < 3 or ".".join(t[1:]) in DYNDNS or len(t) == 3 and t[1] in ZWEITE_EBENE and len(t[2]) == 2 else ".".join(t[1:])


def sip_domain(domains: list[str], gateway: str) -> str:
    """Öffentliche SIP-Domain (name@example.de): immer eine Domain, nie der Name eines Servers. Eine Domain im Zertifikat,
    zu der das Gateway gehört, sonst die erste Domain darin, sonst die Domain des Gateways."""
    namen = [d.lower() for d in domains if not d.startswith("*.")]
    return next((d for d in namen if gateway.lower().endswith("." + d)), "") \
        or next((d for d in namen if domaene(d) == d), "") or domaene(gateway)


def gateway_name(db) -> str:
    """Name des Gateways für die Apps: Ein Zertifikat mit mehreren Namen gilt für jeden davon, SIP_GW_NAME nennt nur einen.
    Weicht er vom eingestellten Namen ab, meldeten sich die Apps sonst ohne TLS am Port für das eigene Netz an."""
    name = os.environ.get("SIP_GW_NAME", "").strip()
    return (app_name(db, (db.get("telrise-acme", {}) or {}).get("domains") or []) or name) if name else ""


def check_domains(v) -> list[str]:
    items = v if isinstance(v, list) else re.split(r"[,;\s]+", str(v or ""))
    out = []
    for d in (str(x).strip().lower().rstrip(".") for x in items):
        if not d:
            continue
        if not RE_DOMAIN.match(d):
            raise AcmeError(f"„{d}“ ist kein gültiger Domainname.")
        if d not in out:
            out.append(d)
    if len(out) > 20:
        raise AcmeError("Höchstens 20 Namen in einem Zertifikat.")
    return out


def check_wait(v) -> int:
    if isinstance(v, (int, str)) and not isinstance(v, bool) and re.fullmatch(r"[0-9]{1,3}", str(v).strip()) \
            and int(v) <= WAIT_MAX:
        return int(v)
    raise AcmeError(f"Wartezeit: ganze Sekunden von 0 bis {WAIT_MAX}.")


def lego_args(path: str, email: str, provider: str, domains: list[str], resolver: str, staging: bool,
              renew: bool, wait: int = WAIT, methode: str = "dns") -> list[str]:
    if methode not in METHODEN:
        raise AcmeError("Prüfung: HTTP (Port 80) oder DNS-Anbieter.")
    if not domains or (methode == "dns" and not RE_PROVIDER.match(provider)) or not RE_EMAIL.match(email):
        raise AcmeError("Domains, DNS-Anbieter und E-Mail-Adresse für das Konto bei Let's Encrypt angeben." if methode == "dns"
                        else "Domains und E-Mail-Adresse für das Konto bei Let's Encrypt angeben.")
    if methode == "http":
        if any(d.startswith("*.") for d in domains):
            raise AcmeError("Platzhalter-Namen (*.) gehen nur mit der Prüfung über einen DNS-Anbieter.")
        a = [LEGO, "--accept-tos", "--email", email, "--path", path, "--http", "--http.port", HTTP_PORT,
             "--key-type", "ec256"]
    else:
        a = [LEGO, "--accept-tos", "--email", email, "--path", path, "--dns", provider, "--key-type", "ec256"]
        if resolver:
            if not RE_RESOLVER.match(resolver):
                raise AcmeError("DNS-Server für die Prüfung: IP oder IP:Port.")
            a += ["--dns.resolvers", resolver]
        if wait:        # ersetzt legos eigene Prüfung, ob der Eintrag schon da ist
            a += ["--dns.propagation-wait", f"{wait}s"]
    server = os.environ.get("TELRISE_ACME_SERVER", "").strip()     # nur Ende-zu-Ende-Test (Pebble), im Betrieb leer
    if server:
        a += ["--server", server]
    elif staging:
        a += ["--server", "https://acme-staging-v02.api.letsencrypt.org/directory"]
    for d in domains:
        a += ["--domains", d]
    return a + (["renew", "--days", str(RENEW_DAYS), "--no-random-sleep"] if renew else ["run"])


def aufloesen(domain: str, zeitlimit: float = 4.0) -> tuple[list[str], list[str]]:
    """(IPv4-, IPv6-Adressen) von domain über den System-Resolver; leer bei Fehler oder Zeitüberschreitung
    (getaddrinfo kennt kein Zeitlimit)"""
    v4: list[str] = []
    v6: list[str] = []

    def arbeit():
        try:
            for fam, _t, _p, _c, adr in socket.getaddrinfo(domain, None):
                if fam == socket.AF_INET:
                    v4.append(adr[0])
                elif fam == socket.AF_INET6:
                    v6.append(adr[0])
        except OSError:
            pass
    t = threading.Thread(target=arbeit, daemon=True)
    t.start()
    t.join(zeitlimit)
    return sorted(set(v4)), sorted(set(v6))


def a_pruefung(domains: list[str], host_ip: str) -> tuple[str, str]:
    """(Warnung, Hinweis) zu den DNS-Einträgen der Namen. host_ip ist die LAN-Adresse der Anlage. Kein Fehler:
    Let's Encrypt prüft erst bei der Ausstellung, der Hinweis soll nur früh auf die üblichen Fehler zeigen."""
    warn, hinweis = [], []
    for d in domains:
        v4, v6 = aufloesen(d)
        if not v4:
            warn.append(f"{d} ist nicht auflösbar (kein A-Eintrag).")
            continue
        if host_ip in v4:
            pass
        elif any(ipaddress.ip_address(a).is_private for a in v4):
            warn.append(f"{d} zeigt auf {', '.join(v4)}, die Anlage hat die Adresse {host_ip}.")
        else:
            hinweis.append(d)
        if v6:
            warn.append(f"{d} hat einen AAAA-Eintrag: Let's Encrypt prüft dann über IPv6, die Anlage ist über IPv6 "
                        "nicht erreichbar.")
    return " ".join(warn), (
        f"{', '.join(hinweis)}: öffentliche Adresse – sie muss die öffentliche Adresse des Routers sein, "
        "Port 80 dorthin weiterleiten." if hinweis else "")


def cert_info(pem: bytes) -> dict:
    """Namen, Aussteller und Ablauf des ersten Zertifikats in der PEM-Datei"""
    from cryptography import x509
    c = x509.load_pem_x509_certificate(pem)
    try:
        names = c.extensions.get_extension_for_class(x509.SubjectAlternativeName).value.get_values_for_type(x509.DNSName)
    except x509.ExtensionNotFound:
        names = []
    until = c.not_valid_after_utc.timestamp()
    org = c.issuer.get_attributes_for_oid(x509.NameOID.ORGANIZATION_NAME)
    cn = c.issuer.get_attributes_for_oid(x509.NameOID.COMMON_NAME)
    return {"names": list(names), "until": until, "days": int((until - time.time()) // 86400),
            "issuer": " ".join(x.value for x in org + cn)}


def fehlende_namen(db) -> list[str]:
    """Eingetragene Namen, für die das vorhandene Zertifikat nicht gilt (leer ohne Zertifikat)"""
    try:
        da = {n.lower() for n in cert_info((Path(os.environ.get("PHONEAPP_DATA_DIR", "/data/push")) / "tls" / "cert.pem").read_bytes())["names"]}
    except (OSError, ValueError):
        return []
    return [d for d in (db.get("telrise-acme", {}) or {}).get("domains") or [] if d not in da and "*." + d.partition(".")[2] not in da]


def lego_file(domain: str) -> str:
    """lego legt certificates/<erste Domain>.crt/.key ab ("*" wird zu "_")"""
    return domain.replace("*", "_")


def register(app, demo: bool, cfgdir: Path, data: Path) -> None:
    db = open_db(cfgdir)
    acme_dir = data / "acme"
    tls_dir = data / "tls"
    lock = threading.Lock()
    state = {"running": False, "log": "", "time": 0, "ok": None, "action": "", "haken": ""}
    letzter = acme_dir / "letzter.json"
    try:
        alt = json.loads(letzter.read_text())
        state.update({k: alt[k] for k in ("ok", "log", "time", "action")})
    except (OSError, ValueError, KeyError, TypeError):
        pass

    def default_domains() -> list[str]:
        names = [os.environ.get("SIP_GW_NAME", "").strip().lower()]
        return [n for n in names if n]

    def settings() -> dict:
        s = {"domains": default_domains(), "provider": "allinkl", "env": {}, "email": "", "resolver": "1.1.1.1:53",
             "staging": False, "auto": True, "wait": WAIT, "methode": "dns"}
        s.update(db.get("telrise-acme", {}))
        return s

    def save(s: dict) -> None:
        db.put("telrise-acme", s)

    def current() -> dict | None:
        try:
            return cert_info((tls_dir / "cert.pem").read_bytes())
        except Exception:  # noqa: BLE001
            return None

    def install(first: str) -> None:
        d, name = acme_dir / "certificates", lego_file(first)
        crt, key = (d / f"{name}.crt").read_bytes(), (d / f"{name}.key").read_bytes()
        tls_dir.mkdir(parents=True, exist_ok=True)
        for name, body, mode in (("key.pem", key, 0o600), ("cert.pem", crt, 0o644)):
            tmp = tls_dir / f".{name}.tmp"
            tmp.write_bytes(body)
            os.chmod(tmp, mode)
            tmp.replace(tls_dir / name)

    def nachlauf(domains: list[str]) -> str:
        """Haken ausführen (idempotent); Fehler stören weder die Ausstellung noch die anderen Haken. Gibt die Fehler
        als Text zurück, damit die Oberfläche sie zeigt."""
        fehler = []
        for haken in list(nach_ausstellung):
            try:
                haken(list(domains))
            except Exception as e:  # noqa: BLE001
                print(f"Zertifikat: Nachbearbeitung fehlgeschlagen ({e})", flush=True)
                fehler.append(str(e) or e.__class__.__name__)
        return "; ".join(fehler)

    def heilen() -> None:
        """Haken erneut, wenn ein Zertifikat da ist (Start von telrise, Schleife der Verlängerung): holt nach, was ein
        Abbruch oder ein Fehler beim Ausstellen liegen ließ"""
        if not nach_ausstellung or state.get("running"):      # läuft gerade eine Ausstellung, macht sie die Haken selbst
            return
        try:
            s = settings()
            if s.get("domains") and current():
                state.update(haken=nachlauf(list(s["domains"])))
        except Exception as e:      # Start und Verlängerungsschleife dürfen daran nie sterben
            print(f"Zertifikat: Nacharbeiten gescheitert: {e}", flush=True)

    def run(renew: bool) -> None:
        s = settings()
        try:
            if not shutil.which(LEGO) and not Path(LEGO).exists():
                raise AcmeError("lego fehlt im Image.")
            methode = s.get("methode", "dns")
            args = lego_args(str(acme_dir), s["email"], s["provider"], s["domains"], s.get("resolver", ""),
                             bool(s.get("staging")), renew, s["wait"], methode)
            have = (acme_dir / "certificates" / f"{lego_file(s['domains'][0])}.crt").exists()
            if renew and not have:
                args = lego_args(str(acme_dir), s["email"], s["provider"], s["domains"], s.get("resolver", ""),
                                 bool(s.get("staging")), False, s["wait"], methode)
            acme_dir.mkdir(parents=True, exist_ok=True)
            env = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "TZ", "SSL_CERT_FILE")}
            if os.environ.get("LEGO_CA_CERTIFICATES"):       # Test-CA (Pebble) für lego, im Betrieb nicht gesetzt
                env["LEGO_CA_CERTIFICATES"] = os.environ["LEGO_CA_CERTIFICATES"]
            env.update({k: v for k, v in s.get("env", {}).items() if not RE_KEY_GESPERRT.fullmatch(k)})
            if methode == "dns" and s["provider"] == "allinkl":
                # All-Inkl legt für neue Domains „*“ als CNAME auf den Webserver an. lego folgt ihm und sucht die Zone dann beim
                # falschen Namen (zone_not_found, 26.12. telrise.de). „=false“ in den Zugangsdaten schaltet es wieder ein.
                env.setdefault(OHNE_CNAME, "true")
            ausgestellt = 0
            for versuch in range(1, VERSUCHE + 1):
                p = subprocess.run(args, capture_output=True, text=True, env=env,
                                   timeout=300 if methode == "http" else 900 + s["wait"] * len(s["domains"]))   # DNS: reichlich, lego wartet nur einmal
                ausgestellt += bool(RE_AUSGESTELLT.search(p.stdout + p.stderr))
                if p.returncode == 0 or not nochmal(p.stdout + p.stderr, versuch, ausgestellt):
                    break
                if RE_ZU_SCHNELL.search(p.stdout + p.stderr):
                    print(f"Zertifikat: Der DNS-Anbieter nimmt gerade keine weiteren Anfragen an (Versuch {versuch}), "
                          f"neuer Versuch in {ZU_SCHNELL_PAUSE} s", flush=True)
                    time.sleep(ZU_SCHNELL_PAUSE)
                    continue
                print(f"Zertifikat: Let's Encrypt fand den eigenen Vorgang nicht (Versuch {versuch}), "
                      f"neuer Versuch in {VERSUCH_PAUSE} s", flush=True)
                time.sleep(VERSUCH_PAUSE)
            log = (p.stdout + p.stderr)[-6000:]
            for v in s.get("env", {}).values():      # Zugangsdaten nie im Protokoll
                if len(v) >= 4:
                    log = log.replace(v, MASK)
            if p.returncode != 0:
                raise AcmeError(log.strip().splitlines()[-1] if log.strip() else f"lego: Fehler {p.returncode}")
            install(s["domains"][0])
            state.update(ok=True, log=log)
            print(f"Zertifikat: {'verlängert' if renew else 'ausgestellt'} für {', '.join(s['domains'])}", flush=True)
            state.update(haken=nachlauf(list(s["domains"])))
        except (AcmeError, OSError, subprocess.TimeoutExpired) as e:
            state.update(ok=False, log=str(e))
            print(f"Zertifikat: {e}", flush=True)
        finally:
            state.update(running=False, time=time.time())
            try:                              # ein Fehlschlag soll auch nach einem Neustart zu sehen sein
                acme_dir.mkdir(parents=True, exist_ok=True)
                letzter.write_text(json.dumps({k: state[k] for k in ("ok", "log", "time", "action")}, ensure_ascii=False))
            except OSError:
                pass

    def start(renew: bool, action: str) -> bool:
        with lock:
            if state["running"]:
                return False
            state.update(running=True, action=action, log="", ok=None, haken="")
        threading.Thread(target=run, args=(renew,), daemon=True).start()
        return True

    app.config["ACME"] = {"settings": settings, "save": save, "start": start, "current": current, "state": state}    # zweitserver.py

    def zweit() -> object | None:
        return app.config.get("ZWEITSERVER")

    @app.errorhandler(AcmeError)
    def on_err(e):
        return jsonify(ok=False, error=str(e)), 400

    @app.get("/static/acme.js")
    def acme_js():
        return send_file(BASE / "static" / "acme.js", mimetype="text/javascript", max_age=0)

    @app.get("/api/acme")
    def acme_status():
        s, fest = settings(), zweit().zertifikat_fest() if zweit() else ""
        if fest == "zugang":
            s = {**s, **zweit().zugang()}
        return jsonify(ok=True, providers={k: {"name": v[0], "vars": v[1]} for k, v in PROVIDERS.items()},
                       settings={"domains": s["domains"], "provider": s["provider"], "email": s["email"],
                                 "resolver": s.get("resolver", ""), "staging": bool(s.get("staging")),
                                 "auto": bool(s.get("auto", True)), "wait": s["wait"],
                                 "methode": s.get("methode", "dns"), "zweit": s.get("zweit") or [],
                                 "env": "\n".join(f"{k}={MASK if v else ''}" for k, v in s.get("env", {}).items())},
                       suggest=sorted({*default_domains(), os.environ.get("SIP_PUBLIC_DOMAIN", "").strip().lower()} - {""}),
                       cert=current(), fehlt=fehlende_namen(db), state=state, lego=bool(shutil.which(LEGO) or Path(LEGO).exists()),
                       kamailio_dir=str(tls_dir), http_moeglich=http_moeglich(),
                       vom_haupt=fest, zweiter_da=bool(zweit() and zweit().red.gekoppelt and zweit().red.rolle == "haupt"),
                       zweiter_name=", ".join((zweit().red.partner.get("gemeinsam") or {}).get("namen") or []) if zweit() else "")

    @app.post("/api/acme")
    def acme_save():
        d = request.get_json(force=True) or {}
        fest = zweit().zertifikat_fest() if zweit() else ""
        if fest == "alles":
            raise AcmeError("Das wird am Hauptserver eingestellt und gilt für beide Server.")
        if fest:        # Zweitserver: nur der Name kommt von hier
            zugang = zweit().zugang()
            neu = {**settings(), **zugang, "domains": check_domains(d.get("domains", ""))}
            if zugang.get("methode") == "http" and any(x.startswith("*.") for x in neu["domains"]):
                raise AcmeError("Platzhalter-Namen (*.) gehen nur mit der Prüfung über einen DNS-Anbieter.")
            with lock:
                save(neu)
            return jsonify(ok=True)
        methode = str(d.get("methode", "dns")).strip().lower()
        if methode not in METHODEN:
            raise AcmeError("Prüfung: HTTP (Port 80) oder DNS-Anbieter.")
        if methode == "http" and not http_moeglich():
            raise AcmeError("Prüfung über HTTP geht nur in der Installation mit eigenem Traefik (Port 80).")
        provider = str(d.get("provider", "")).strip().lower()
        if methode == "dns" and not RE_PROVIDER.match(provider):
            raise AcmeError("DNS-Anbieter: Name wie in der lego-Doku (z. B. allinkl, cloudflare).")
        email = str(d.get("email", "")).strip()
        if email and not RE_EMAIL.match(email):
            raise AcmeError("E-Mail-Adresse ungültig.")
        resolver = str(d.get("resolver", "")).strip()
        if resolver and not RE_RESOLVER.match(resolver):
            raise AcmeError("DNS-Server für die Prüfung: IP oder IP:Port.")
        with lock:
            s = settings()
            s.pop("vom_haupt", None)
            neu = dict(domains=check_domains(d.get("domains", "")), email=email, resolver=resolver,
                       staging=bool(d.get("staging")), auto=bool(d.get("auto", True)),
                       wait=check_wait(d.get("wait", s["wait"])))
            if "zweit" in d:
                neu["zweit"] = check_domains(d["zweit"]) if str(d["zweit"] or "").strip() else []
                if neu["zweit"] and set(neu["zweit"]) <= set(neu["domains"]):      # eine gemeinsame Domain daneben ist erlaubt
                    raise AcmeError("Der Zweitserver braucht einen eigenen Namen, der beim Hauptserver nicht steht.")
            if methode == "dns":
                s.update(neu, methode=methode, provider=provider,
                         env=merge_env(parse_env(d.get("env", "")), s.get("env", {})))
            else:       # HTTP: Anbieter und Zugangsdaten bleiben für einen späteren Wechsel zurück
                if any(x.startswith("*.") for x in neu["domains"] + neu.get("zweit", [])):
                    raise AcmeError("Platzhalter-Namen (*.) gehen nur mit der Prüfung über einen DNS-Anbieter.")
                s.update(neu, methode=methode)
            save(s)
            domains = list(s["domains"])
        warnung, hinweis = a_pruefung(domains, os.environ.get("HOST_IP") or os.environ.get("VM_HOST_IP", "")) \
            if methode == "http" and (os.environ.get("HOST_IP") or os.environ.get("VM_HOST_IP")) else ("", "")
        extra = {k: v for k, v in (("warnung", warnung), ("hinweis", hinweis)) if v}
        if fehlt := fehlende_namen(db):
            extra["hinweis"] = " ".join(filter(None, (hinweis, f"Das Zertifikat gilt noch nicht für {', '.join(fehlt)}: bitte neu ausstellen.")))
        return jsonify(ok=True, **extra)

    @app.post("/api/acme/issue")
    def acme_issue():
        s = settings()
        lego_args(str(acme_dir), s["email"], s["provider"], s["domains"], s.get("resolver", ""), False, False,
                  methode=s.get("methode", "dns"))
        if not start(False, "ausstellen"):
            raise AcmeError("Läuft schon.")
        return jsonify(ok=True)

    def auto_renew() -> None:
        while True:
            time.sleep(6 * 3600)
            heilen()
            try:
                s = settings()
                c = current()
                if s.get("auto", True) and s.get("email") and s.get("domains") and c and c["days"] < RENEW_DAYS \
                        and (acme_dir / "certificates").exists():
                    start(True, "verlängern")
            except Exception as e:      # die Schleife läuft weiter, nächster Versuch in 6 h
                print(f"Zertifikat: Prüfung auf Verlängerung gescheitert: {e}", flush=True)

    def beim_start() -> None:
        time.sleep(float(os.environ.get("ACME_START_VERZOEGERUNG", "20")))     # Haken werden nach register() gesetzt
        heilen()

    if not demo:
        threading.Thread(target=auto_renew, daemon=True).start()
        threading.Thread(target=beim_start, daemon=True).start()
