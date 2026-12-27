"""Dienst wg, Rolle standort (kamailio/wg.sh): Konfiguration von telrise-wg mit und ohne Endpunkt („Zentrale verbindet“).
wg, ip und nft sind Attrappen (Aufrufe ins Protokoll, syncconf kopiert die Konfiguration); wg_hilfe.py läuft echt."""
import json, os, signal, stat, subprocess, sys, tempfile, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WG_SH = ROOT / "kamailio" / "wg.sh"
HILFE = ROOT / "kamailio" / "wg_hilfe.py"
ZPUB = "qF8Lgynbql4bnHg6hux2gS4Ux9bP0kEyoC7a/hie0ho="
PRIV = "cHJpdmF0ZS1zY2hsdWVzc2VsLWRlcy1zdGFuZG9ydHM="
VORL = "dm9ybGFldWZpZ2VyLXNjaGx1ZXNzZWwtYXVzLWNvZGU="


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


ATTRAPPEN = {
    # wg: kein telrise-wg vorhanden (show scheitert), syncconf legt die Konfiguration ab, pubkey/genkey liefern feste Werte
    "wg": """#!/bin/sh
echo "wg $*" >>"$ATTRAPPE/aufrufe"
case "$1" in
  show) exit 1 ;;
  syncconf) cp "$3" "$ATTRAPPE/syncconf.$(date +%%s%%N)"; exit 0 ;;
  genkey) echo "%s" ;;
  pubkey) cat >/dev/null; echo "%s" ;;
esac
exit 0
""" % (PRIV, ZPUB),
    "ip": """#!/bin/sh
echo "ip $*" >>"$ATTRAPPE/aufrufe"
case "$*" in "link show"*) exit 1 ;; esac
exit 0
""",
    "nft": """#!/bin/sh
cat >"$ATTRAPPE/nft-eingabe"
echo "nft $*" >>"$ATTRAPPE/aufrufe"
exit 0
""",
}


def lauf(standort: dict, vorlaeufig: bool, sekunden=3.5, rolle="standort"):
    d = Path(tempfile.mkdtemp())
    bin_, data, att = d / "bin", d / "data" / "wg", d / "att"
    for p in (bin_, data, att):
        p.mkdir(parents=True)
    for name, text in ATTRAPPEN.items():
        (bin_ / name).write_text(text)
        (bin_ / name).chmod(0o755)
    (data / "private.key").write_text(PRIV + "\n")
    if vorlaeufig:
        (data / "vorlaeufig.key").write_text(VORL + "\n")
    (data / "standort.json").write_text(json.dumps(standort))
    (d / "abruf.py").write_text("import time\ntime.sleep(60)\n")
    env = {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}", "ATTRAPPE": str(att), "WG_DATA": str(data),
           "WG_CONF": str(d / "telrise-wg.conf"), "WG_HILFE": str(HILFE), "WG_ABRUF": str(d / "abruf.py"), "WG_TAKT": "1"}
    p = subprocess.Popen(["sh", str(WG_SH), rolle], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         text=True, start_new_session=True)
    time.sleep(sekunden)
    os.killpg(p.pid, signal.SIGTERM)
    aus, _ = p.communicate(timeout=10)
    confs = sorted(att.glob("syncconf.*"))
    global NFT
    NFT = (att / "nft-eingabe").read_text() if (att / "nft-eingabe").exists() else ""
    return (confs[-1].read_text() if confs else ""), aus, data


basis = {"wg_ip": "10.99.0.2", "zentrale_pub": ZPUB, "zentrale_wg_ip": "10.99.0.1"}

# --- ohne Endpunkt: fester ListenPort 51820, vorläufiger Schlüssel, Peer ohne Endpoint ---
conf, aus, data = lauf({**basis, "endpunkt": ""}, vorlaeufig=True)
zeilen = conf.splitlines()
check(f"PrivateKey = {VORL}" in zeilen, f"ohne Endpunkt: vorlaeufig.key aktiv ({conf!r} / {aus})")
check("ListenPort = 51820" in zeilen, "ohne Endpunkt: ListenPort 51820")
check(not any(z.startswith("Endpoint") for z in zeilen), "ohne Endpunkt: Peer ohne Endpoint")
check(f"PublicKey = {ZPUB}" in zeilen and "AllowedIPs = 10.99.0.1/32" in zeilen and "PersistentKeepalive = 25" in zeilen,
      "ohne Endpunkt: Peer der Zentrale mit /32")
check("verbindet sich an UDP 51820" in aus, "ohne Endpunkt: Meldung im Protokoll")
check(stat.S_IMODE(os.stat(data / "standort.json").st_mode) == 0o600, "standort.json 0600")

# endpunkt fehlt ganz, ohne vorläufigen Schlüssel: private.key, weiter fester Port
conf, aus, _ = lauf(dict(basis), vorlaeufig=False)
zeilen = conf.splitlines()
check(f"PrivateKey = {PRIV}" in zeilen and "ListenPort = 51820" in zeilen
      and not any(z.startswith("Endpoint") for z in zeilen), f"endpunkt fehlt: private.key, Port 51820, kein Endpoint ({conf!r})")

# --- mit Endpunkt wie T2: Endpoint, kein fester Port (Attrappe kennt keinen bisherigen), private.key ---
conf, aus, _ = lauf({**basis, "endpunkt": "192.0.2.10:51820", "token": "t" * 43}, vorlaeufig=False)
zeilen = conf.splitlines()
check("Endpoint = 192.0.2.10:51820" in zeilen, f"mit Endpunkt: Endpoint gesetzt ({conf!r} / {aus})")
check(not any(z.startswith("ListenPort") for z in zeilen), "mit Endpunkt: kein fester ListenPort")
check(f"PrivateKey = {PRIV}" in zeilen, "mit Endpunkt: private.key")

# --- Filter des Standorts: Zeichen für Zeichen wie vorher (nur Tunnel, außen nichts) ---
STANDORT_FILTER = """table inet telrise-wg
delete table inet telrise-wg
table inet telrise-wg {
  
  chain forward {
    type filter hook forward priority 0; policy accept;
    
    iifname "telrise-wg" drop
    oifname "telrise-wg" drop
  }
  chain input {
    type filter hook input priority 0; policy accept;
    iifname "telrise-wg" jump tunnel
  }
  chain tunnel {
    ct state established,related accept
    
    icmp type echo-request accept
    tcp dport 5060 accept
    udp dport 40000-40199 accept
    drop
  }
}
"""
check(NFT == STANDORT_FILTER, f"Standort: Filter unverändert ({NFT!r})")

# --- Rolle rand: wie der Standort (Zentrale verbindet, vorläufiger Schlüssel, Abruf), dazu UDP 51820 von außen ---
conf, aus, data = lauf({**basis, "endpunkt": ""}, vorlaeufig=True, rolle="rand")
zeilen = conf.splitlines()
check(f"PrivateKey = {VORL}" in zeilen and "ListenPort = 51820" in zeilen and not any(z.startswith("Endpoint") for z in zeilen),
      f"rand: vorläufiger Schlüssel, ListenPort 51820, Peer ohne Endpoint ({conf!r} / {aus})")
check("unbekannt" not in aus and "verbindet sich an UDP 51820" in aus, f"rand: Rolle bekannt ({aus})")
check('iifname != "telrise-wg" udp dport 51820 accept' in NFT, f"rand: UDP 51820 von außen erlaubt ({NFT!r})")
tunnel = NFT.split("chain tunnel {")[1].split("}")[0]
regeln = [z.strip() for z in tunnel.splitlines() if z.strip()]
check(regeln == ["ct state established,related accept", "icmp type echo-request accept", "tcp dport 5060 accept",
                 "udp dport 40000-40199 accept", "drop"], f"rand: aus dem Tunnel nur SIP, RTP, Ping, Antworten ({regeln})")
check("dnat" not in NFT and "8091" not in NFT, "rand: kein DNAT zu telrise")
check('iifname "telrise-wg" drop' in NFT and 'oifname "telrise-wg" drop' in NFT, "rand: nichts weiterleiten")

# --- Rolle zentrale: durch den Tunnel nur telrise (8091) und die Videobrücke (8098, Webinar) ---
for ziele, konf in (({"WG_WEB_ZIEL": "172.31.0.11:8091"}, False), ({"WG_WEB_ZIEL": "172.31.0.11:8091", "WG_KONFERENZ_ZIEL": "172.31.0.16:8098"}, True)):
    os.environ.update(STANDORTE="1", **ziele)
    lauf(basis, vorlaeufig=False, rolle="zentrale")
    check("tcp dport 8091 dnat ip to 172.31.0.11:8091" in NFT and ("tcp dport 8098 dnat ip to 172.31.0.16:8098" in NFT) == konf
          and NFT.count("proto-dst 8091 accept") == 2 and NFT.count("proto-dst 8098 accept") == (2 if konf else 0),
          f"zentrale: DNAT zu telrise{' und zur Videobrücke' if konf else ''} ({NFT!r})")
    if os.environ.get("NFT_ABLAGE"):
        Path(os.environ["NFT_ABLAGE"]).write_text(NFT)
print("alle Prüfungen bestanden")
