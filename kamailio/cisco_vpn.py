#!/usr/bin/env python3
"""Dienst cisco-vpn: VPN-Gateway (ocserv, AnyConnect-Protokoll) für Cisco-Telefone der Reihe 8800 im Homeoffice.

Läuft im Host-Netz: Die Telefone kommen mit ihrer eigenen VPN-Adresse bei Kamailio, rtpengine und dem Dienst cisco an, ohne
NAT, also wie Telefone im LAN. Aus dem VPN ist nur das erreichbar, was ein Telefon braucht (Tabelle inet telrise-vpn),
weder das LAN noch die Weboberfläche noch ein anderes Telefon.

Ordner VPN_DIR (Unterordner vpn/ im Volume softphone): vpn.json schreibt telrise (cisco_vpn.py dort: Port, Netz, Zertifikat,
Benutzer mit Kennwort), status.json dieser Dienst ({"zeit", "verbunden": [{"benutzer", "ip", "seit"}]} oder {"zeit", "fehler"}).
Nur Standardbibliothek."""
import ipaddress
import json
import os
import signal
import stat
import subprocess
import sys
import time
from pathlib import Path

ORDNER = Path(os.environ.get("VPN_DIR", "/vpn"))
LAUF = Path("/run/ocserv")
TUN = Path("/dev/net/tun")
HOST_IP = os.environ.get("HOST_IP", "").strip()
WEB_IP = os.environ.get("WEB_IP", "").strip()          # telrise schickt den 88xx Seiten ans Display
TLS_PORT = int(os.environ.get("TEL_TLS_PORT") or 5063)
SCHNITT, TABELLE, TAKT = "telvpn", "telrise-vpn", 3


def log(*a) -> None:
    print("cisco-vpn:", *a, flush=True)


def lauf(*args, eingabe=None) -> str:
    r = subprocess.run(args, input=eingabe, capture_output=True, text=True, timeout=20)
    if r.returncode:
        raise RuntimeError(f"{args[0]}: {(r.stderr or r.stdout).strip()[:200]}")
    return r.stdout


def lesen():
    try:
        return json.loads((ORDNER / "vpn.json").read_text("utf-8"))
    except (OSError, ValueError):
        return None


def melden(**werte) -> None:
    tmp = ORDNER / ".status.tmp"
    tmp.write_text(json.dumps({"zeit": int(time.time()), **werte}))
    tmp.chmod(0o644)
    tmp.replace(ORDNER / "status.json")


def ablegen(name: str, text: str, modus: int = 0o600) -> None:
    tmp = LAUF / f".{name}.tmp"
    tmp.unlink(missing_ok=True)
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, modus), "w") as f:
        f.write(text)
    tmp.replace(LAUF / name)


def konfig(v: dict) -> str:
    """ocserv.conf: wie usecallmanager.nz/vpn-connection.html für die 88xx, ohne TLS 1.3.
    Über den Proxy haben alle Telefone dessen Tunneladresse, eine Sperre je Adresse träfe alle: dann aus (Kennwörter: 12 zufällige
    Ziffern), rand_vpn.py bremst je Absender. UDP ist immer 443: Mit cisco-svc-client-compat nimmt ocserv nichts anderes an, so erwarten es die Telefone. Traefik belegt nur TCP 443."""
    # Gemeinsame Adresse zweier Server: Telefone nennen sie als Server (nftables leitet sie zu HOST_IP, adresse_tragen.py)
    a = str(v.get("adresse") or "")
    adresse = f"route = {ipaddress.IPv4Address(a)}/255.255.255.255\n" if a else ""
    return f"""auth = "plain[passwd={LAUF}/passwd]"
tcp-port = {int(v['port'])}
udp-port = 443
run-as-user = ocserv
run-as-group = ocserv
socket-file = {LAUF}/socket
use-occtl = true
occtl-socket-file = {LAUF}/occtl
pid-file = {LAUF}/pid
server-cert = {LAUF}/cert.pem
server-key = {LAUF}/key.pem
isolate-workers = true
max-clients = 100
max-same-clients = 2
rate-limit-ms = 100
keepalive = 300
dpd = 60
mobile-dpd = 300
switch-to-tcp-timeout = 25
try-mtu-discovery = false
mtu = 1290
tls-priorities = "NORMAL:%SERVER_PRECEDENCE:%COMPAT:-VERS-ALL:+VERS-TLS1.2:+VERS-DTLS1.2:+VERS-DTLS1.0"
auth-timeout = 240
min-reauth-time = 30
max-ban-score = {0 if v.get('proxy') else 80}
ban-reset-time = 1200
cookie-timeout = 300
deny-roaming = false
rekey-time = 172800
rekey-method = ssl
log-level = 1
device = {SCHNITT}
predictable-ips = true
ipv4-network = {v['netz']}.0
ipv4-netmask = 255.255.255.0
ping-leases = false
route = {HOST_IP}/255.255.255.255
{adresse}cisco-client-compat = true
cisco-svc-client-compat = true
dtls-legacy = true
"""


def tun_da() -> bool:
    """/dev/net/tun im Container anlegen und öffnen; dabei lädt der Kernel das Modul tun. Fehlt es auf dem Server, geht nur das VPN nicht."""
    try:
        TUN.parent.mkdir(exist_ok=True)
        if not TUN.exists():
            os.mknod(TUN, 0o600 | stat.S_IFCHR, os.makedev(10, 200))
        os.close(os.open(TUN, os.O_RDWR))
        return True
    except OSError as f:
        log(f"{TUN}: {f}")
        return False


def filter_setzen() -> None:
    """Aus dem VPN nur Kamailio, Telefondateien und -seiten, RTP und Ping an HOST_IP; weitergeleitet wird nichts, außer was
    telrise selbst am Telefon aufruft. Die Antworten von TFTP kommen von einem neuen Port, dessen Pakete sind „established“."""
    web = f'oifname "{SCHNITT}*" ip saddr {WEB_IP} accept' if WEB_IP else ""
    lauf("nft", "-f", "-", eingabe=f"""table inet {TABELLE}
delete table inet {TABELLE}
table inet {TABELLE} {{
  chain forward {{
    type filter hook forward priority 0; policy accept;
    iifname "{SCHNITT}*" ct state established,related accept
    {web}
    iifname "{SCHNITT}*" drop
    oifname "{SCHNITT}*" drop
  }}
  chain input {{
    type filter hook input priority 0; policy accept;
    iifname "{SCHNITT}*" jump telefon
  }}
  chain telefon {{
    ct state established,related accept
    ip daddr != {HOST_IP} drop
    icmp type echo-request accept
    tcp dport {{ 5062, {TLS_PORT}, 6970 }} accept
    udp dport {{ 69, 5062, 40000-40199, 42000-43999 }} accept
    drop
  }}
}}
""")


def benutzer_setzen(alt: dict, neu: dict) -> None:
    datei = LAUF / "passwd"
    if not datei.exists():
        ablegen("passwd", "")
    for name in alt:
        if alt[name] != neu.get(name):
            lauf("ocpasswd", "-c", str(datei), "-d", name)
            subprocess.run(["occtl", "-s", str(LAUF / "occtl"), "disconnect", "user", name], capture_output=True, timeout=20)
    for name, kennwort in neu.items():
        if alt.get(name) != kennwort:
            lauf("ocpasswd", "-c", str(datei), name, eingabe=f"{kennwort}\n{kennwort}\n")
    datei.chmod(0o600)


def verbunden() -> list:
    r = subprocess.run(["occtl", "-s", str(LAUF / "occtl"), "-j", "show", "users"], capture_output=True, text=True, timeout=20)
    if r.returncode:
        return []
    try:
        liste = json.loads(r.stdout or "[]")
    except ValueError:
        return []
    return [{"benutzer": u.get("Username", ""), "ip": u.get("IPv4", ""), "seit": u.get("raw_connected_at", 0)} for u in liste]


def main() -> None:
    if not HOST_IP:
        sys.exit("cisco-vpn: HOST_IP fehlt")
    LAUF.mkdir(mode=0o755, exist_ok=True)
    prozess, fest, benutzer, gewartet = None, None, {}, False

    def ende(*_):
        if prozess and prozess.poll() is None:
            prozess.terminate()
            try:
                prozess.wait(8)
            except subprocess.TimeoutExpired:
                prozess.kill()
        subprocess.run(["nft", "delete", "table", "inet", TABELLE], capture_output=True)
        sys.exit(0)
    signal.signal(signal.SIGTERM, ende)
    signal.signal(signal.SIGINT, ende)
    filter_setzen()                       # vor dem ersten Telefon
    while True:
        v = lesen()
        if not v:
            if not gewartet:
                log("noch nicht eingerichtet, warte auf die Einstellungen aus Telrise")
                gewartet = True
            time.sleep(TAKT)
            continue
        if prozess is None and not tun_da():
            melden(fehler="Der Server kann keine VPN-Tunnel anlegen: Das Kernel-Modul tun fehlt.")
            time.sleep(15)                # status.json gilt nur 30 s
            continue
        try:
            neu = {b["name"]: b["kennwort"] for b in v["benutzer"]}
            if neu != benutzer:
                benutzer_setzen(benutzer, neu)
                benutzer = neu
                log(f"{len(neu)} Telefon(e) freigeschaltet")
            kern = {k: v.get(k) for k in ("port", "netz", "cert", "key", "adresse", "proxy")}
            if kern != fest or prozess is None or prozess.poll() is not None:
                if prozess and prozess.poll() is None:
                    prozess.terminate()
                    prozess.wait(10)
                elif prozess:
                    log(f"ocserv beendet ({prozess.returncode}), neuer Start")
                    time.sleep(5)
                ablegen("cert.pem", v["cert"], 0o644)
                ablegen("key.pem", v["key"])
                ablegen("ocserv.conf", konfig(v))
                prozess = subprocess.Popen(["ocserv", "-f", "-c", str(LAUF / "ocserv.conf")])
                fest = kern
                time.sleep(2)
                if prozess.poll() is None:
                    log(f"VPN-Gateway hört auf TCP {v['port']} und UDP 443")
            if prozess.poll() is None:
                melden(verbunden=verbunden(), port=v["port"])
            else:
                melden(fehler=f"Das Gateway startet nicht. Ist TCP {v['port']} oder UDP 443 schon belegt?")
        except (KeyError, TypeError, ValueError, RuntimeError, OSError, subprocess.SubprocessError) as f:
            log(f"{type(f).__name__}: {f}")
            try:
                melden(fehler=str(f)[:200])
            except OSError:
                pass
        time.sleep(TAKT)


if __name__ == "__main__":
    main()
