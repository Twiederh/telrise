#!/usr/bin/env python3
"""Rand-Proxy, Dienst xmpp: Föderation mit fremden XMPP-Servern (s2s, TCP 5269) für den Chat der Apps.

Startet Prosody (Debian) mit mod_telrise_rand.lua, solange die Zentrale XMPP eingeschaltet hat (rand/xmpp.json aus dem
Abruf) und ein Zertifikat da ist. Sonst lauscht hier nichts. Keine Konten, kein c2s, kein Speicher.
Läuft als root nur zum Lesen von WG_DATA (0600) und Schreiben der Konfiguration; Prosody läuft als Benutzer prosody."""
import grp
import ipaddress
import json
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

WG_DATA = Path(os.environ.get("WG_DATA", "/data/wg"))
LAUF = Path("/run/telrise-xmpp")
MODULE = "/usr/local/lib/prosody-telrise"
PORT = 8091                              # standort_proxy.TUNNEL_WEB_PORT
RE_DOMAIN = re.compile(r"^(?=.{4,200}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]$")
RE_TOKEN = re.compile(r"^[A-Za-z0-9_-]{16,200}$")


def log(text: str) -> None:
    print(f"XMPP: {text}", flush=True)


def konfiguration(domains: list[str], zentrale: str, token: str) -> str:
    """prosody.cfg.lua; alle Werte sind vorher geprüft (kein Anführungszeichen möglich)"""
    z = [f'''pidfile = "{LAUF}/daten/prosody.pid"
data_path = "{LAUF}/daten"
plugin_paths = {{ "{MODULE}" }}
modules_enabled = {{ "tls", "dialback", "saslauth", "disco", "ping", "limits", "telrise_rand" }}
modules_disabled = {{ "c2s", "presence", "message", "iq", "offline", "posix" }}
allow_registration = false
storage = "memory"
authentication = "internal_hashed"
s2s_ports = {{ 5269 }}
s2s_require_encryption = true
s2s_secure_auth = false
s2s_stanza_size_limit = 65536
limits = {{ s2sin = {{ rate = "20kb/s"; burst = "5s" }} }}
ssl = {{ certificate = "{LAUF}/cert.pem"; key = "{LAUF}/key.pem" }}
log = {{ {{ levels = {{ min = "info" }}, to = "console" }} }}
telrise_url = "http://{zentrale}:{PORT}"
telrise_token = "{token}"
''']
    z += [f'VirtualHost "{d}"\n' for d in domains]
    return "".join(z)


def lesen() -> tuple[str, bytes, bytes] | str:
    """(Konfiguration, Zertifikat, Schlüssel) oder der Grund, warum XMPP aus ist"""
    try:
        x = json.loads((WG_DATA / "rand" / "xmpp.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "aus (keine Einstellung der Zentrale)"
    if not isinstance(x, dict) or x.get("an") is not True:
        return "aus (in der Zentrale nicht eingeschaltet)"
    domains = [d for d in x.get("domains") or [] if isinstance(d, str) and RE_DOMAIN.match(d)]
    if not domains:
        return "aus (keine Domain)"
    try:
        k = json.loads((WG_DATA / "standort.json").read_text(encoding="utf-8"))
        zentrale, token = str(ipaddress.IPv4Address(k["zentrale_wg_ip"])), k["token"]
        if not RE_TOKEN.match(token):
            raise ValueError
    except (OSError, ValueError, KeyError, TypeError):
        return "aus (nicht gekoppelt)"
    try:
        cert, key = ((WG_DATA / "rand" / "tls" / n).read_bytes() for n in ("cert.pem", "key.pem"))
    except OSError:
        return "aus (noch kein Zertifikat)"
    return konfiguration(domains, zentrale, token), cert, key


def ablegen(name: str, inhalt: bytes, gid: int) -> None:
    p = LAUF / name
    tmp = p.with_name("." + name + ".neu")
    tmp.unlink(missing_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        os.fchown(f.fileno(), 0, gid)
        os.fchmod(f.fileno(), 0o640)
        f.write(inhalt)
    tmp.replace(p)


def starten(stand: tuple[str, bytes, bytes]) -> subprocess.Popen:
    gid = grp.getgrnam("prosody").gr_gid
    for name, inhalt in (("prosody.cfg.lua", stand[0].encode()), ("cert.pem", stand[1]), ("key.pem", stand[2])):
        ablegen(name, inhalt, gid)
    return subprocess.Popen(["prosody", "-F", "--config", str(LAUF / "prosody.cfg.lua")],
                            user="prosody", group="prosody", extra_groups=[], cwd="/")


def beenden(p: subprocess.Popen | None) -> None:
    if p is None or p.poll() is not None:
        return
    p.terminate()
    try:
        p.wait(15)
    except subprocess.TimeoutExpired:
        p.kill()
        p.wait()


def main() -> None:
    LAUF.mkdir(mode=0o755, exist_ok=True)
    (LAUF / "certs").mkdir(mode=0o755, exist_ok=True)     # leer, sonst meldet Prosody einen fehlenden Ordner
    daten = LAUF / "daten"
    daten.mkdir(mode=0o750, exist_ok=True)
    import pwd
    u = pwd.getpwnam("prosody")
    os.chown(daten, u.pw_uid, u.pw_gid)
    prozess, laeuft, grund, ab = None, None, "", 0.0

    def ende(*_a):
        beenden(prozess)
        sys.exit(0)
    signal.signal(signal.SIGTERM, ende)
    signal.signal(signal.SIGINT, ende)
    while True:
        soll = lesen()
        if isinstance(soll, str):
            if grund != soll:
                log(soll)
                grund = soll
            beenden(prozess)
            prozess = laeuft = None
        elif soll != laeuft or prozess is None or prozess.poll() is not None:
            if time.monotonic() >= ab:                 # nach einem Absturz nicht in einer Schleife
                beenden(prozess)
                log("starte Prosody" if laeuft is None else "starte Prosody neu")
                prozess, laeuft, grund, ab = starten(soll), soll, "", time.monotonic() + 10
        time.sleep(5)


if __name__ == "__main__":
    main()
