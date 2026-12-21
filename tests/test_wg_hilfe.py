"""Dienst wg: Hilfen für wg.sh (kamailio/wg_hilfe.py) – standort.json lesen, Endpoints der Peers auflösen"""
import json, os, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HILFE = ROOT / "kamailio" / "wg_hilfe.py"
d = Path(tempfile.mkdtemp())
ZPUB = "qF8Lgynbql4bnHg6hux2gS4Ux9bP0kEyoC7a/hie0ho="


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


def lauf(*args, eingabe=""):
    r = subprocess.run([sys.executable, str(HILFE), *args], input=eingabe, capture_output=True, text=True, timeout=60)
    return r.returncode, r.stdout, r.stderr


def standort(**werte):
    p = d / "standort.json"
    p.write_text(json.dumps(werte))
    return lauf("standort", str(p))


basis = {"wg_ip": "10.99.0.2", "zentrale_pub": ZPUB, "zentrale_wg_ip": "10.99.0.1", "token": "t" * 43}

# --- standort.json: wie T2 mit Endpunkt, ohne Endpunkt „-“ (Peer ohne Endpoint, fester ListenPort) ---
rc, aus, _ = standort(**basis, endpunkt="sip.example.de:51820")
check(rc == 0 and aus.split() == ["10.99.0.2", ZPUB, "10.99.0.1", "sip.example.de:51820"], f"mit Endpunkt wie T2 ({aus!r})")
for ohne in ({}, {"endpunkt": ""}, {"endpunkt": None}):
    rc, aus, _ = standort(**basis, **ohne)
    check(rc == 0 and aus.split() == ["10.99.0.2", ZPUB, "10.99.0.1", "-"], f"ohne Endpunkt {ohne}: „-“ ({aus!r})")
# vorläufig (Aufgabe 3): ohne Token reicht für den Tunnel
rc, aus, _ = standort(**{k: v for k, v in basis.items() if k != "token"}, endpunkt="")
check(rc == 0 and aus.split()[3] == "-", "vorläufige standort.json ohne Token")
for schlecht in ({"endpunkt": "a b:1"}, {"endpunkt": "x;y:1"}, {"endpunkt": 5}, {"wg_ip": "10.99.0.2 x"},
                 {"zentrale_pub": "abc"}, {"zentrale_wg_ip": None}, {"endpunkt": "host"}, {"endpunkt": "-"}):
    rc, aus, err = standort(**{**basis, "endpunkt": "", **schlecht})
    check(rc != 0 and not aus and "ungültig" in err, f"ungültig {schlecht} abgelehnt")
(d / "standort.json").write_text("{kaputt")
rc, aus, err = lauf("standort", str(d / "standort.json"))
check(rc != 0 and "kein gültiges JSON" in err, "kaputtes JSON")

# --- Endpoints auflösen: ein nicht auflösbarer Name darf die anderen Peers nicht mitreißen ---
peers = """[Peer]
# Standort 1
PublicKey = AAAA
AllowedIPs = 10.99.0.2/32

[Peer]
# Standort 2
PublicKey = BBBB
AllowedIPs = 10.99.0.3/32
Endpoint = 192.168.30.10:51820
PersistentKeepalive = 25

[Peer]
# Standort 3
PublicKey = CCCC
AllowedIPs = 10.99.0.4/32
Endpoint = gibtesnicht.invalid:51820
PersistentKeepalive = 25

[Peer]
# Standort 4
PublicKey = DDDD
AllowedIPs = 10.99.0.5/32
Endpoint = localhost:5182
PersistentKeepalive = 25
"""
rc, aus, err = lauf("aufloesen", eingabe=peers)
zeilen = aus.splitlines()
check(rc == 0, f"aufloesen endet mit 0 ({err})")
check("Endpoint = 192.168.30.10:51820" in zeilen, "IPv4 bleibt")
check("Endpoint = 127.0.0.1:5182" in zeilen, f"Name aufgelöst (localhost) ({zeilen})")
check(not any("gibtesnicht" in z for z in zeilen) and "gibtesnicht.invalid" in err,
      f"nicht auflösbar: Endpoint weg, Meldung ({err.strip()})")
check(aus.count("[Peer]") == 4 and all(k in aus for k in ("AAAA", "BBBB", "CCCC", "DDDD")), "alle Peers bleiben")
check(aus.replace("Endpoint = 127.0.0.1:5182", "Endpoint = localhost:5182") ==
      peers.replace("Endpoint = gibtesnicht.invalid:51820\n", ""), "sonst unverändert")
rc, aus, err = lauf("aufloesen", eingabe="")
check(rc == 0 and aus == "" and err == "", "keine Peers: leer")
for schlecht in ("Endpoint = [fe80::1]:51820", "Endpoint = host", "Endpoint = a b:1"):
    rc, aus, err = lauf("aufloesen", eingabe=f"[Peer]\nPublicKey = AAAA\n{schlecht}\n")
    check(rc == 0 and "Endpoint" not in aus and "PublicKey = AAAA" in aus, f"{schlecht!r}: Endpoint weg, Peer bleibt")

# --- Zeitlimit beim Auflösen: hängendes DNS verlängert den Takt höchstens um AUFLOESEN_FRIST je Name ---
import importlib.util, socket, time
spec = importlib.util.spec_from_file_location("wg_hilfe", HILFE)
wg_hilfe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wg_hilfe)
check(0 < wg_hilfe.AUFLOESEN_FRIST <= 3, f"Frist höchstens 3 s ({wg_hilfe.AUFLOESEN_FRIST})")
echt = socket.getaddrinfo
socket.getaddrinfo = lambda *a, **k: (time.sleep(30), [])[1]
wg_hilfe.AUFLOESEN_FRIST = 0.5
t0 = time.monotonic()
ip = wg_hilfe._ipv4("haengt.example", "51820")
dauer = time.monotonic() - t0
check(ip is None and dauer < 2, f"hängendes getaddrinfo: nach Frist aufgegeben ({dauer:.2f} s)")
socket.getaddrinfo = lambda *a, **k: [(socket.AF_INET, socket.SOCK_DGRAM, 17, "", ("192.0.2.7", 51820))]
check(wg_hilfe._ipv4("schnell.example", "51820") == "192.0.2.7", "schnelles getaddrinfo: Adresse")
socket.getaddrinfo = echt
