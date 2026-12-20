#!/usr/bin/env python3
"""Rand-Proxy ohne install.sh koppeln (Portainer-Stack installation/docker-compose.rand.portainer.yml), nur
Standardbibliothek. wg.sh rand startet das Skript, wenn KOPPEL_CODE gesetzt ist:

  KOPPEL_CODE  Einmalcode aus dem Tab „Rand-Proxy“ der Zentrale (30 min gültig, gilt einmal)
  ZENTRALE     <öffentlicher Schlüssel der Zentrale>@<Tunneladresse des Rand-Proxys>

Wie install.sh --rand … --zentrale-verbindet: vorlaeufig.key aus dem Code ableiten und eine standort.json ohne Token
schreiben (wg.sh baut damit cme-wg, die Zentrale verbindet sich), durch den Tunnel koppeln, dann die endgültige
standort.json schreiben und vorlaeufig.key löschen. Ein erledigter Code (gekoppelt, abgelehnt oder abgelaufen) steht als
sha256 in .code-erledigt: Die Variablen dürfen im Stack stehen bleiben, ein Neustart koppelt nicht noch einmal.
War der Rand schon gekoppelt, kommt die alte Kopplung nach einem Fehlschlag zurück. Code und Token nie im Protokoll.
"""
import base64
import hashlib
import ipaddress
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

DATEN = Path(os.environ.get("WG_DATA", "/data/wg"))
PORT = 8091                                  # standort_proxy.TUNNEL_WEB_PORT
FRIST = float(os.environ.get("KOPPELN_FRIST", "1800"))       # so lange gilt ein Code
PAUSE = float(os.environ.get("KOPPELN_PAUSE", "5"))
PRAEFIX = b"cme-standort-vorlaeufig\0"       # standort_proxy.py und install.sh
CODE = r"[A-Za-z0-9_-]{16,64}"
SCHLUESSEL = r"[A-Za-z0-9+/]{42}[AEIMQUYcgkosw048]="
NEUER_CODE = "Bitte im Tab „Rand-Proxy“ der Zentrale einen neuen Code erzeugen und im Stack eintragen."


def log(text: str) -> None:
    print(f"Kopplung: {text}", flush=True)


def schreiben(name: str, inhalt: str) -> None:
    tmp = DATEN / f".{name}.koppeln"
    tmp.unlink(missing_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(inhalt)
    os.replace(tmp, DATEN / name)


def ziel(wert: str) -> tuple[str, str, str]:
    """„<Schlüssel>@<wg_ip>“ → Schlüssel, eigene Tunneladresse, Tunneladresse der Zentrale (.1)"""
    pub, _, ip = wert.partition("@")
    a = ipaddress.IPv4Address(ip)            # ValueError bei Unsinn
    teile = ip.split(".")
    if not re.fullmatch(SCHLUESSEL, pub) or not any(a in ipaddress.ip_network(n) for n in
                                                    ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")) \
            or not 2 <= int(teile[3]) <= 254:
        raise ValueError(wert)
    return pub, ip, ".".join(teile[:3] + ["1"])


def endgueltig(d, zentrale_ip: str) -> dict:
    """Antwort der Zentrale prüfen (die Werte gehen in Befehle und die WireGuard-Konfiguration) → standort.json"""
    aus = {"zentrale_url": f"http://{zentrale_ip}:{PORT}", "endpunkt": "", "token": d["token"],
           "zentrale_pub": d["zentrale_pub"], "zentrale_wg_ip": d["zentrale_wg_ip"], "wg_ip": d["wg_ip"],
           "sip_domain": d.get("sip_domain") or ""}
    muster = {"token": r"[A-Za-z0-9_-]{32,128}", "zentrale_pub": SCHLUESSEL, "sip_domain": r"[A-Za-z0-9.:\[\]-]{0,253}"}
    if not all(isinstance(aus[k], str) and re.fullmatch(m, aus[k]) for k, m in muster.items()):
        raise ValueError("Werte ungültig")
    if aus["zentrale_wg_ip"] != zentrale_ip or ziel(f"{aus['zentrale_pub']}@{aus['wg_ip']}")[2] != zentrale_ip:
        raise ValueError("Adressen passen nicht")
    return aus


def fragen(zentrale_ip: str, code: str, pub: str) -> tuple[int, dict]:
    """(HTTP-Status, Antwort); 0 = nicht erreichbar"""
    req = urllib.request.Request(f"http://{zentrale_ip}:{PORT}/client/v1/standort/koppeln", method="POST",
                                 data=json.dumps({"code": code, "wg_pub": pub}).encode(),
                                 headers={"Content-Type": "application/json", "User-Agent": "cme-rand"})
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=30) as r:
            status, roh = r.status, r.read(65536)
    except urllib.error.HTTPError as e:
        status, roh = e.code, e.read(65536)
    except (OSError, ValueError):
        return 0, {}
    try:
        d = json.loads(roh)
    except ValueError:
        d = {}
    return status, d if isinstance(d, dict) else {}


def main() -> int:
    code = os.environ.get("KOPPEL_CODE", "").strip()
    if not re.fullmatch(CODE, code):
        log("KOPPEL_CODE ungültig. " + NEUER_CODE)
        return 1
    try:
        zentrale_pub, wg_ip, zentrale_ip = ziel(os.environ.get("ZENTRALE", "").strip())
    except ValueError:
        log("ZENTRALE ungültig, erwartet <Schlüssel der Zentrale>@<Tunneladresse> aus dem Tab „Rand-Proxy“.")
        return 1
    merk = hashlib.sha256(code.encode()).hexdigest()
    datei, vorher, vorl = DATEN / "standort.json", DATEN / "standort.json.vorher", DATEN / "vorlaeufig.key"
    try:
        if (DATEN / ".code-erledigt").read_text().strip() == merk:
            vorl.unlink(missing_ok=True)     # falls genau nach dem Merken abgebrochen
            if not datei.exists():
                log("Der Code ist schon benutzt, der Rand-Proxy aber nicht gekoppelt. " + NEUER_CODE)
            return 0
    except OSError:
        pass

    # Nur eine fertige Kopplung (mit Token) sichern, nie die vorläufige eines abgebrochenen Laufs
    try:
        alt = datei.read_text(encoding="utf-8")
        if json.loads(alt).get("token"):
            schreiben(vorher.name, alt)
    except (OSError, ValueError, AttributeError):
        pass
    schreiben(vorl.name, base64.b64encode(hashlib.sha256(PRAEFIX + code.encode()).digest()).decode() + "\n")
    schreiben(datei.name, json.dumps({"wg_ip": wg_ip, "zentrale_pub": zentrale_pub, "zentrale_wg_ip": zentrale_ip}, indent=1) + "\n")
    log(f"warte auf den Tunnel der Zentrale ({zentrale_ip}); UDP 51820 muss von dort erreichbar sein")

    pub = (DATEN / "public.key").read_text().strip()
    start = gemeldet = time.monotonic()
    while True:
        status, d = fragen(zentrale_ip, code, pub)
        if status == 200:
            try:
                fertig = endgueltig(d, zentrale_ip)
            except (KeyError, TypeError, ValueError):
                grund = "unerwartete Antwort der Zentrale."
                break
            schreiben(datei.name, json.dumps(fertig, indent=1) + "\n")
            schreiben(".code-erledigt", merk + "\n")
            vorl.unlink(missing_ok=True)
            vorher.unlink(missing_ok=True)
            log(f"gekoppelt, Tunneladresse {fertig['wg_ip']}")
            return 0
        if status in (400, 403, 404, 409):
            grund = f"abgelehnt (HTTP {status}): {str(d.get('error') or 'keine Begründung')[:200].rstrip('.')}."
            break
        jetzt = time.monotonic()
        if jetzt - start > FRIST:
            grund = "die Zentrale hat den Tunnel nicht aufgebaut (Adresse im Tab „Rand-Proxy“ und UDP 51820 prüfen)."
            break
        if jetzt - gemeldet > 60:
            log("Zentrale noch nicht erreichbar" if not status else f"Zentrale antwortet mit HTTP {status}, neuer Versuch")
            gemeldet = jetzt
        time.sleep(PAUSE if status != 429 else max(PAUSE, 30))

    # gescheitert: alte Kopplung zurück, sonst ungekoppelt
    if vorher.exists():
        os.replace(vorher, datei)
        grund += " Die vorige Kopplung gilt weiter."
    else:
        datei.unlink(missing_ok=True)
    schreiben(".code-erledigt", merk + "\n")
    vorl.unlink(missing_ok=True)
    log(f"gescheitert: {grund} {NEUER_CODE}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
