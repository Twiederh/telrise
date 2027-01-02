"""Gemeinsame Adresse zweier Server (Redundanz): Der aktive Server trägt sie, Geräte mit nur einer Adresse erreichen so
immer ihn. Läuft neben Kamailio (Host-Netz, NET_ADMIN, NET_RAW), gestartet von entrypoint.sh.

telrise (gemeinsame_adresse.py) schreibt alle 5 s "<ip> <1|0> <WEB_PORT> <Adresse von web>" nach /data/push/gemeinsam, 1 = hier tragen. Bleibt die
Datei länger als FRISCH stehen, gibt dieser Server die Adresse ab: Nach 90 s übernimmt der andere auch ohne telrise hier.

Die Adresse gilt im Kernel nur GILT Sekunden und wird jede Sekunde erneuert: Stirbt dieser Dienst, verschwindet sie von
selbst. Dienste lauschen weiter auf HOST_IP, nftables (Tabelle ip telrise-adresse) leitet dorthin um. TCP 80 und 443 stellt
Docker selbst an Traefik zu, der WEB_PORT geht gleich zum Container web.

Zustand für telrise: htable va=>stand in Kamailio (da, belegt, netz, fehler)."""
import json
import os
import re
import socket
import struct
import subprocess
import time
from pathlib import Path

DATEI = Path(os.environ.get("GEMEINSAM_FILE", "/data/push/gemeinsam"))
MERK = Path("/run/kamailio/gemeinsam")            # zuletzt getragene Adresse
CTL = "unix:/run/kamailio/kamailio_ctl"
HOST_IP = os.environ.get("HOST_IP", "").strip()
TABELLE = "telrise-adresse"
FRISCH, GILT, MELDEN = 75, 15, 10
IP = re.compile(r"(?:(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)(?:\.(?!$)|$)){4}")


def log(text: str) -> None:
    print(f"Gemeinsame Adresse: {text}", flush=True)


def lauf(*a: str, eingabe: str | None = None) -> str:
    r = subprocess.run(a, input=eingabe, capture_output=True, text=True, timeout=10)
    if r.returncode:
        raise RuntimeError(f"{a[0]}: {r.stderr.strip()[:200]}")
    return r.stdout


def soll() -> tuple:
    """(Adresse, Port, web), die dieser Server jetzt tragen soll, sonst leer"""
    try:
        ip, an, port, web = DATEI.read_text().split()
        return (ip, int(port), web) if an == "1" and time.time() - DATEI.stat().st_mtime < FRISCH and IP.fullmatch(ip) and IP.fullmatch(web) else ()
    except (OSError, ValueError):
        return ()


def schnittstelle(ip: str) -> tuple[str, bool]:
    """(Schnittstelle von HOST_IP, liegt ip in deren Netz)"""
    for s in json.loads(lauf("ip", "-j", "-4", "addr", "show")):
        for a in s.get("addr_info", []):
            if a.get("local") == HOST_IP:
                maske = 0xffffffff << (32 - a["prefixlen"]) & 0xffffffff
                zahl = [struct.unpack("!I", socket.inet_aton(x))[0] for x in (ip, HOST_IP)]
                return s["ifname"], zahl[0] & maske == zahl[1] & maske
    raise RuntimeError(f"{HOST_IP} an keiner Schnittstelle gefunden")


def getragen(ip: str) -> bool:
    return any(a.get("local") == ip for s in json.loads(lauf("ip", "-j", "-4", "addr", "show")) for a in s.get("addr_info", []))


def arp(s: socket.socket, mac: bytes, absender: str, ziel: str) -> None:
    s.send(b"\xff" * 6 + mac + b"\x08\x06" + struct.pack("!HHBBH", 1, 0x0800, 6, 4, 1)
           + mac + socket.inet_aton(absender) + b"\0" * 6 + socket.inet_aton(ziel))


def arp_socket(dev: str) -> tuple[socket.socket, bytes]:
    s = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(0x0806))
    s.bind((dev, 0x0806))
    return s, s.getsockname()[4]


def belegt(dev: str, ip: str) -> str:
    """MAC-Adresse eines anderen Geräts, das ip schon benutzt (RFC 5227), sonst leer"""
    s, mac = arp_socket(dev)
    with s:
        for _ in range(3):
            arp(s, mac, "0.0.0.0", ip)
            ende = time.monotonic() + 0.3
            while (rest := ende - time.monotonic()) > 0:
                s.settimeout(rest)
                try:
                    p = s.recv(128)
                except TimeoutError:
                    break
                if len(p) >= 42 and p[28:32] == socket.inet_aton(ip) and p[22:28] != mac:
                    return p[22:28].hex(":")
    return ""


def bekanntmachen(dev: str, ip: str, mal: int = 1) -> None:
    """Switch und Geräte lernen, dass ip jetzt hier ist"""
    s, mac = arp_socket(dev)
    with s:
        for i in range(mal):
            if i:
                time.sleep(0.1)
            arp(s, mac, ip, ip)


def regeln(ip: str, port: int, web: str) -> str:
    kette = f"""ip daddr {ip} tcp dport {{ 80, 443 }} return
    ip daddr {ip} tcp dport {port} dnat to {web}:8080
    ip daddr {ip} dnat to {HOST_IP}"""
    return f"""table ip {TABELLE}
delete table ip {TABELLE}
table ip {TABELLE} {{
  set tftp {{ type ipv4_addr; flags timeout; timeout 5m; }}
  chain vor {{
    type nat hook prerouting priority -110; policy accept;
    {kette}
  }}
  # TFTP antwortet von einem neuen Port (cisco_dienst.TFTP_ANTWORT): Wer über die gemeinsame Adresse fragt, bekommt sie auch
  # als Absender
  chain merken {{
    type filter hook prerouting priority -150; policy accept;
    ip daddr {ip} udp dport 69 update @tftp {{ ip saddr }}
  }}
  chain hinaus {{
    type nat hook postrouting priority 90; policy accept;
    ip saddr {HOST_IP} udp sport 61000-61999 ip daddr @tftp snat to {ip}
  }}
  chain aus {{
    type nat hook output priority -110; policy accept;
    {kette}
  }}
}}
"""


def nehmen(dev: str, ip: str, port: int, web: str) -> None:
    lauf("nft", "-f", "-", eingabe=regeln(ip, port, web))
    MERK.write_text(ip)
    halten(dev, ip)


def halten(dev: str, ip: str) -> None:
    # preferred_lft 0: nie Absender eigener Verbindungen
    lauf("ip", "addr", "replace", f"{ip}/32", "dev", dev, "valid_lft", str(GILT), "preferred_lft", "0")


def abgeben() -> None:
    try:
        ip = MERK.read_text().strip()
    except OSError:
        return
    for s in json.loads(lauf("ip", "-j", "-4", "addr", "show")):
        for a in s.get("addr_info", []):
            if a.get("local") == ip and a.get("prefixlen") == 32 and ip != HOST_IP:
                lauf("ip", "addr", "del", f"{ip}/32", "dev", s["ifname"])
    subprocess.run(["nft", "delete", "table", "ip", TABELLE], capture_output=True, timeout=10)
    MERK.unlink(missing_ok=True)
    log(f"{ip} abgegeben")


def main() -> None:
    hat, dev, gemeldet, stand = (), "", 0.0, ""

    def melden(neu: str, text: str = "") -> None:
        nonlocal stand
        if neu != stand and text:
            log(text)
        stand = neu
        subprocess.run(["kamcmd", "-s", CTL, "htable.sets", "va", "stand", neu or "aus"], capture_output=True, timeout=5)

    while True:
        try:
            ziel = soll()
            ip = ziel[0] if ziel else ""
            alt = MERK.read_text().strip() if MERK.exists() else ""
            if alt and alt != ip:
                abgeben()
                hat = ()
            if not ip:
                if stand:
                    melden("")
            elif hat == ziel and getragen(ip):
                halten(dev, ip)
                if time.monotonic() - gemeldet > MELDEN:
                    bekanntmachen(dev, ip)
                    gemeldet = time.monotonic()
                    melden("da")
            else:
                dev, im_netz = schnittstelle(ip)
                if ip == HOST_IP or not im_netz:
                    melden("netz", f"{ip} gehört nicht zum Netz dieses Servers")
                elif not getragen(ip) and (wer := belegt(dev, ip)):
                    melden("belegt", f"{ip} ist noch vergeben ({wer}), warte")
                else:
                    nehmen(dev, *ziel)
                    bekanntmachen(dev, ip, 3)
                    hat, gemeldet = ziel, time.monotonic()
                    melden("da", f"{ip} ist jetzt hier ({dev})")
        except Exception as f:  # noqa: BLE001 – Dauerläufer
            try:
                melden("fehler", f"{type(f).__name__}: {f}")
            except Exception:  # noqa: BLE001
                pass
        time.sleep(1)


if __name__ == "__main__":
    main()
