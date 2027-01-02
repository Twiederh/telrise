"""Dynamische Traefik-Konfiguration für die Installation (Datei telrise.yml im Ordner dyn).
Inhalt ist JSON (gültiges YAML); Traefiks File-Provider liest nur .yml/.yaml/.toml, eine .json-Datei ignoriert er still."""
import ipaddress
import json
import os
import socket
from pathlib import Path

STANDARD_NETZE = "10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,127.0.0.0/8,fc00::/7"
DATEI = "telrise.yml"


def _pruefen(netze):
    out = []
    for n in netze:
        n = str(n).strip()
        if not n:
            continue
        ipaddress.ip_network(n, strict=False)   # ValueError bei Unsinn
        out.append(n)
    if not out:
        raise ValueError("keine Netze")
    return out


def netze_aus_env():
    """VERWALTUNG_NETZE (Kommas); leer oder nicht gesetzt = Standardnetze; ungültige Einträge: ValueError."""
    wert = os.environ.get("VERWALTUNG_NETZE", "")
    if not wert.replace(",", "").strip():
        wert = STANDARD_NETZE
    return _pruefen(wert.split(","))


def host_netz():
    """HOST_IP als einzelnes Netz (HOST_IP/32), oder None, wenn nicht gesetzt oder keine Adresse. Absender HOST_IP
    kann nur vom Server selbst kommen (Linux verwirft Pakete mit lokaler Quelladresse von außen), z. B. über einen
    SSH-Tunnel `ssh -L 8080:<HOST_IP>:8080 server`; sie zählt deshalb immer als Verwaltungsnetz (VPS mit öffentlicher
    HOST_IP)."""
    try:
        a = ipaddress.ip_address(os.environ.get("HOST_IP", "").strip())
    except ValueError:
        return None
    return f"{a}/{a.max_prefixlen}"


def verwaltung_netze():
    """netze_aus_env() plus host_netz(); ungültige Einträge in VERWALTUNG_NETZE: ValueError."""
    netze = netze_aus_env()
    h = host_netz()
    if h and h not in netze:
        netze.append(h)
    return netze


def zertifikat_da(datadir=None):
    """Liegt ein Zertifikat (cert.pem und key.pem) in <datadir>/tls (PHONEAPP_DATA_DIR)?"""
    tls = Path(datadir or os.environ.get("PHONEAPP_DATA_DIR", "/data/push")) / "tls"
    return (tls / "cert.pem").is_file() and (tls / "key.pem").is_file()


def route_gateways(datei="/proc/net/route"):
    """Standard-Gateway dieses Containers aus der Routentabelle (leer, wenn nicht lesbar)."""
    try:
        felder = [z.split() for z in Path(datei).read_text().splitlines()[1:]]
    except OSError:
        return set()
    return {socket.inet_ntoa(bytes.fromhex(f[2])[::-1]) for f in felder if len(f) > 3 and f[1] == "00000000" and f[2] != "00000000"}


def gateways(netz):
    """Adressen des Docker-Gateways im Netz <netz>.0/24. Über sie kommen Verbindungen des docker-proxy an (z. B.
    IPv6-Clients auf veröffentlichten Ports); sie gelten nie als Verwaltungsnetz. Mit ip_range ohne gateway nimmt Docker
    die erste Adresse daraus (.128) statt .1; deshalb zählt das Gateway aus der Routentabelle, .1 immer mit."""
    return {f"{netz}.1"} | {g for g in route_gateways() if g.rsplit(".", 1)[0] == netz}


def _ohne(liste, ip):
    """Netze ohne die einzelne Adresse ip (address_exclude zerlegt das betroffene Netz)."""
    a = ipaddress.ip_address(ip)
    out = []
    for n in liste:
        net = ipaddress.ip_network(n, strict=False)
        if a.version == net.version and a in net:
            out += [str(x) for x in sorted(net.address_exclude(ipaddress.ip_network(f"{a}/{a.max_prefixlen}")))]
        else:
            out.append(n)
    if not out:                 # leere sourceRange darf nie entstehen
        raise ValueError("nach Ausschluss des Gateways keine Netze")
    return out


def erzeugen(netz, verwaltung_netze, extern, zertifikat, weitere=None):
    """netz = erste drei Oktette (z. B. 172.31.0). zertifikat = False oder (Zertifikat-PEM, Schlüssel-PEM) als Text.
    Traefik beobachtet PEM-Dateien nicht, nur die dynamische Datei; der Inhalt steht deshalb in ihr selbst, so ändert
    jede Erneuerung den Text. weitere: zweites Paar für andere Namen (Zweitserver: das des Hauptservers, über die gemeinsame
    Adresse kommen Anfragen an dessen Namen). Gibt den JSON-Text zurück."""
    liste = _pruefen(verwaltung_netze)
    for g in sorted(gateways(netz)):
        liste = _ohne(liste, g)
    web = f"http://{netz}.11:8080"
    acme = f"http://{netz}.11:8089"
    kopf = {"contentTypeNosniff": True, "frameDeny": True, "referrerPolicy": "same-origin"}
    if zertifikat:
        kopf["stsSeconds"] = 31536000
    mw = {
        "telrise-kopf": {"headers": kopf},
        "telrise-rate": {"rateLimit": {"average": 10, "burst": 40}},
        # Verwaltung lädt beim Seitenaufbau Dutzende Skripte und Abfragen: großzügiger. Anmeldungen (/auth/) haben
        # die strenge Begrenzung, dazu bremst telrise Fehlversuche von außen selbst (Fehlversuchssperre).
        "telrise-rate-web": {"rateLimit": {"average": 50, "burst": 200}},
        "telrise-lan": {"ipAllowList": {"sourceRange": liste}},
    }

    def kette(rate, offen):
        return ([] if offen else ["telrise-lan"]) + [rate, "telrise-kopf"]
    # (Regel, Priorität, Middlewares HTTPS, Middlewares HTTP). Über HTTP (Port 80) gilt die Liste der Netze immer, auch
    # mit „Verwaltung von außen“: Passwörter nie unverschlüsselt aus dem Internet (mit Zertifikat bedient Port 80 ohnehin
    # nur ACME und die Umleitung). /auth/ (Anmeldung) mit der strengen Ratenbegrenzung.
    basis = {
        "telrise-app": ("PathPrefix(`/client/v1/`)", 100, ["telrise-rate", "telrise-kopf"], ["telrise-rate", "telrise-kopf"]),
        # Webinar im Browser: WebSocket gleich zur Videobrücke (konferenz/webinar.py), telrise (waitress) kann keine
        "telrise-webinar": ("Path(`/client/v1/webinar/ws`)", 150, ["telrise-rate-web"], ["telrise-rate-web"]),
        # Seite dazu: Zum Beginn kommen viele auf einmal, hinter einem Proxy oder in einer Firma alle mit derselben Adresse
        "telrise-webinar-seite": ("PathPrefix(`/client/v1/webinar/`)", 120, ["telrise-rate-web", "telrise-kopf"], ["telrise-rate-web", "telrise-kopf"]),
        "telrise-anmeldung": ("PathPrefix(`/auth/`)", 50, kette("telrise-rate", extern), kette("telrise-rate", False)),
        "telrise": ("PathPrefix(`/`)", 1, kette("telrise-rate-web", extern), kette("telrise-rate-web", False)),
    }
    routers = {"telrise-acme": {"rule": "PathPrefix(`/.well-known/acme-challenge/`)", "priority": 200,
                            "entryPoints": ["web"], "service": "telrise-acme"}}
    for name, (regel, prio, mw_tls, mw_web) in basis.items():
        r = {"rule": regel, "priority": prio, "service": "telrise-webinar" if name == "telrise-webinar" else "telrise"}
        # HTTPS immer (Traefiks eigenes Zertifikat, solange keins da ist)
        routers[name + "-tls"] = dict(r, middlewares=mw_tls, entryPoints=["websecure"], tls={})
        if not zertifikat:
            routers[name] = dict(r, middlewares=mw_web, entryPoints=["web"])   # HTTP normal bedienen (LAN)
    if zertifikat:
        routers["telrise-umleitung"] = {"rule": "PathPrefix(`/`)", "priority": 1, "entryPoints": ["web"],
                                    "middlewares": ["telrise-https"], "service": "noop@internal"}
        mw["telrise-https"] = {"redirectScheme": {"scheme": "https", "permanent": True}}
    http = {
        "routers": routers,
        "middlewares": mw,
        "services": {
            "telrise": {"loadBalancer": {"servers": [{"url": web}]}},
            "telrise-webinar": {"loadBalancer": {"servers": [{"url": f"http://{netz}.16:8098"}]}},
            "telrise-acme": {"loadBalancer": {"servers": [{"url": acme}]}},
        },
    }
    doc = {"http": http}
    if zertifikat:
        paar = {"certFile": zertifikat[0], "keyFile": zertifikat[1]}
        # auch als Standard: Cisco Jabber verbindet sich zur Voicemail ohne Servernamen (SNI), sonst bekäme es Traefiks eigenes
        doc["tls"] = {"certificates": [paar] + ([{"certFile": weitere[0], "keyFile": weitere[1]}] if weitere else []), "stores": {"default": {"defaultCertificate": paar}}}
    return json.dumps(doc, sort_keys=True, indent=2) + "\n"


def schreiben(ziel, **kw):
    """Schreibt atomar nach ziel (Datei). True, wenn sich der Inhalt geändert hat."""
    ziel = Path(ziel)
    text = erzeugen(**kw)
    try:
        if ziel.read_text() == text:
            return False
    except FileNotFoundError:
        pass
    ziel.parent.mkdir(parents=True, exist_ok=True)
    tmp = ziel.with_name(ziel.name + ".neu")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)   # enthält den privaten Schlüssel
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.chmod(tmp, 0o600)
    os.replace(tmp, ziel)
    return True


def aktualisieren(cfgdir, wurzel=None, datadir=None):
    """Schreibt die dynamische Datei neu aus Umgebung und DB. Nur in der Installation (Ordner `wurzel`, Standard
    /data/traefik, ist das Volume traefik) und mit TRAEFIK_IP; sonst None, es ändert sich nichts (Testanlage, CME-Stack).
    Zertifikat = cert.pem und key.pem in <datadir>/tls (PHONEAPP_DATA_DIR). Gibt True zurück, wenn sich die Datei
    geändert hat. Ungültige Netze in VERWALTUNG_NETZE: Fehler im Protokoll, die Datei bleibt unverändert (None)."""
    wurzel = Path(wurzel or "/data/traefik")
    ip = os.environ.get("TRAEFIK_IP", "").strip()
    if not ip or not wurzel.is_dir():
        return None
    try:
        ipaddress.IPv4Address(ip)
    except ValueError:
        print(f"Traefik: TRAEFIK_IP ist keine IPv4-Adresse ({ip!r}), dynamische Datei nicht geschrieben", flush=True)
        return None
    netz = ".".join(ip.split(".")[:3])
    datadir = Path(datadir or os.environ.get("PHONEAPP_DATA_DIR", "/data/push"))
    from db import open_db
    extern = bool(open_db(cfgdir).get("zugriff", {}).get("extern", False))
    zertifikat = False
    if zertifikat_da(datadir):
        try:
            zertifikat = ((datadir / "tls" / "cert.pem").read_text(), (datadir / "tls" / "key.pem").read_text())
        except (OSError, ValueError) as e:
            print(f"Traefik: Zertifikat nicht lesbar ({e}), es gilt Traefiks eigenes", flush=True)
    import standort_proxy
    h = standort_proxy.haupt_name(datadir)
    try:
        return schreiben(wurzel / "dyn" / DATEI, netz=netz, verwaltung_netze=verwaltung_netze(), extern=extern, weitere=(h["cert"], h["key"]) if h else None,
                         zertifikat=zertifikat)
    except (ValueError, OSError) as e:      # telrise darf beim Start nie daran scheitern
        print(f"Traefik: dynamische Datei nicht geschrieben ({e})", flush=True)
        return None
