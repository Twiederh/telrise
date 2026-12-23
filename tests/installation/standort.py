"""Ablauf I15 im zweiten „leeren Server“ (Container telriseinst-standort, siehe los.sh): install.sh --standort als root,
nur Standardbibliothek. Umgebung von los.sh: ALT, NEU, KAPUTT (Versionen = Image-Tags), REGISTRY (<ip>:<port>),
PEBBLE_WURZEL (Management-Adresse von Pebble für die Wurzel der ausgestellten Zertifikate), NAME (Name der Zentrale).

  standort.py installieren   Code auf stdin: koppeln und starten; derselbe Code ein zweites Mal (anderer Ordner)
                             scheitert und installiert nichts
  standort.py reparieren     install.sh --standort ohne Code: Kopplung und Schlüssel bleiben
  standort.py entkoppelt     nach dem Entkoppeln an der Zentrale: Abruf meldet binnen 90 s HTTP 401
  standort.py neu_koppeln    neuer Code auf stdin: derselbe Standort koppelt erneut (gleicher Schlüssel)
"""
import json
import os
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path

os.environ["TELRISE_SPRACHE"] = "de"       # die Prüfungen vergleichen die deutschen Meldungen von install.sh
ZIEL = Path("/opt/telrise-standort")
QUELLE = Path("/srv/quelle-standort")
CA = Path("/tmp/pebble-wurzel.pem")
LOG = Path("/var/log/telrise-standort-install.log")
NAME = os.environ.get("NAME", "anlage.test")
ZENTRALE = f"https://{NAME}"
DIENSTE = ("telrise-standort-wg", "telrise-standort-kamailio", "telrise-standort-rtpengine")


class Gescheitert(Exception):
    pass


def pruefe(bedingung, text):
    if not bedingung:
        raise Gescheitert(f"I15: {text}")


def schritt(text):
    print(f"✓ I15 {text}", flush=True)


def befehl(args, umgebung=None, frist=900, eingabe=None):
    r = subprocess.run(args, capture_output=True, text=True, timeout=frist, input=eingabe,
                       env=None if umgebung is None else {**os.environ, **umgebung})
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def vorbereiten():
    """Compose-Datei des Standorts je Version (wie <TELRISE_QUELLE>/<sha>/ in ablaeufe.quelle) und die Wurzel von
    Pebble, die die Zertifikate der Zentrale ausstellt (nicht die CA der ACME-Schnittstelle)"""
    for sha in (os.environ["ALT"], os.environ["NEU"], os.environ["KAPUTT"]):
        (QUELLE / sha).mkdir(parents=True, exist_ok=True)
        shutil.copy("/installation/docker-compose.standort.yml", QUELLE / sha / "docker-compose.standort.yml")
    rc, out = befehl(["curl", "-ksSf", "--max-time", "20", "-o", str(CA), os.environ["PEBBLE_WURZEL"]])
    pruefe(rc == 0 and CA.read_text().startswith("-----BEGIN CERTIFICATE-----"), f"Wurzel von Pebble: {out}")


def installieren(code=None, ziel=ZIEL):
    """install.sh --standort [<Code>] --zentrale https://<NAME>: (Exit, Ausgabe)"""
    umgebung = {"TELRISE_ZIEL": str(ziel), "TELRISE_QUELLE": str(QUELLE), "IMAGE_PREFIX": f"{os.environ['REGISTRY']}/example",
                "AGENT_REGISTRY_HTTP": "1", "TELRISE_PRUEFUNG_ARCH": "0", "TELRISE_CA_DATEI": str(CA)}
    args = ["bash", "/installation/install.sh", "--standort"] + ([code] if code else []) + ["--zentrale", ZENTRALE]
    return befehl(args, umgebung)


def container():
    rc, out = befehl(["docker", "ps", "-a", "--format", "{{.Names}} {{.State}}"])
    pruefe(rc == 0, f"docker ps: {out}")
    return dict(z.split(" ", 1) for z in out.strip().splitlines() if " " in z)


def rechte(pfad):
    return stat.S_IMODE(pfad.stat().st_mode)


def oeffentlich():
    """Öffentlicher WireGuard-Schlüssel aus wg/private.key (wie install.sh)"""
    rc, out = befehl(["bash", "/installation/install.sh", "--nur", "wg_schluessel", str(ZIEL / "wg")])
    pruefe(rc == 0, f"wg_schluessel: {out}")
    return out.strip().splitlines()[-1]


def kopplung():
    return json.loads((ZIEL / "wg" / "standort.json").read_text())


def code_lesen():
    code = sys.stdin.readline().strip()
    pruefe(len(code) >= 16, "kein Kopplungscode auf stdin")
    return code


def i15_installieren():
    code = code_lesen()
    vorbereiten()
    beginn = time.monotonic()
    rc, out = installieren(code)
    pruefe(rc == 0, f"install.sh --standort: Exit {rc}\n{out[-3000:]}")
    c = container()
    pruefe(all(c.get(n) == "running" for n in DIENSTE), f"Dienste des Standorts: {c}")
    k = kopplung()
    pruefe(rechte(ZIEL / "wg") == 0o700 and rechte(ZIEL / "wg" / "standort.json") == 0o600
           and rechte(ZIEL / "wg" / "private.key") == 0o600,
           f"Rechte: wg {oct(rechte(ZIEL / 'wg'))}, standort.json {oct(rechte(ZIEL / 'wg' / 'standort.json'))}, "
           f"private.key {oct(rechte(ZIEL / 'wg' / 'private.key'))}")
    protokoll = LOG.read_text(errors="replace")
    for geheim, was in ((k["token"], "Token"), (code, "Kopplungscode")):
        pruefe(geheim not in protokoll and geheim not in out, f"{was} im Protokoll oder in der Ausgabe von install.sh")
    schritt(f"install.sh --standort nach {time.monotonic() - beginn:.0f} s: Exit 0, {', '.join(DIENSTE)} laufen, "
            f"Tunneladresse {k['wg_ip']}, standort.json und private.key 0600, Token und Code nicht im Protokoll")

    # derselbe Code noch einmal (kopierter Befehl auf einem zweiten Rechner): abgelehnt, nichts installiert
    zweit = Path("/opt/telrise-standort-2")
    rc, out = installieren(code, zweit)
    pruefe(rc != 0 and "HTTP 403" in out, f"zweiter Lauf mit demselben Code: Exit {rc}\n{out[-2000:]}")
    pruefe(not (zweit / ".env").exists() and not (zweit / "docker-compose.yml").exists(),
           f"zweiter Lauf hat {sorted(p.name for p in zweit.iterdir())} angelegt")
    c = container()
    pruefe(sorted(c) == sorted(DIENSTE), f"Container nach dem zweiten Lauf: {c}")
    pruefe(k == kopplung(), "standort.json des ersten Laufs verändert")
    schritt("derselbe Code ein zweites Mal (anderer Ordner): Exit ≠ 0 mit HTTP 403, ohne .env, keine weiteren Container")


def i15_reparieren():
    vorher, pub = kopplung(), oeffentlich()
    rc, out = installieren()
    pruefe(rc == 0, f"install.sh --standort ohne Code: Exit {rc}\n{out[-3000:]}")
    pruefe(kopplung() == vorher and oeffentlich() == pub, "Kopplung oder Schlüssel nach dem zweiten Lauf verändert")
    c = container()
    pruefe(all(c.get(n) == "running" for n in DIENSTE), f"Dienste nach dem zweiten Lauf: {c}")
    schritt(f"zweiter Lauf ohne Code: Exit 0, Tunneladresse {vorher['wg_ip']} und Schlüssel unverändert")


def i15_entkoppelt():
    ende = time.monotonic() + 90
    while True:
        rc, out = befehl(["docker", "logs", "--since", "3m", "telrise-standort-wg"])
        if rc == 0 and any("standort_abruf: Abruf fehlgeschlagen" in z and "HTTP 401" in z for z in out.splitlines()):
            break
        pruefe(time.monotonic() < ende, f"kein HTTP 401 im Abruf 90 s nach dem Entkoppeln:\n{out[-1500:]}")
        time.sleep(3)
    schritt("nach dem Entkoppeln: Abruf des Standorts bekommt HTTP 401")


def i15_neu_koppeln():
    code = code_lesen()
    pub = oeffentlich()
    rc, out = installieren(code)
    pruefe(rc == 0, f"erneutes Koppeln: Exit {rc}\n{out[-3000:]}")
    pruefe(oeffentlich() == pub, "Schlüssel beim erneuten Koppeln verändert")
    schritt(f"derselbe Standort erneut gekoppelt (gleicher Schlüssel): Exit 0, Tunnel und Abruf gehen, "
            f"Tunneladresse {kopplung()['wg_ip']}")


def main():
    teil = sys.argv[1] if len(sys.argv) > 1 else ""
    ablaeufe = {"installieren": i15_installieren, "reparieren": i15_reparieren, "entkoppelt": i15_entkoppelt,
                "neu_koppeln": i15_neu_koppeln}
    if teil not in ablaeufe:
        print(f"Aufruf: standort.py {'|'.join(ablaeufe)}", file=sys.stderr)
        return 2
    try:
        ablaeufe[teil]()
    except Gescheitert as e:
        print(f"✗ {e}", flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
