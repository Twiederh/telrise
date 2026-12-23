"""Ablauf I16 im dritten „leeren Server“ (Container telriseinst-standort2, siehe los.sh): Standort-Proxy „Zentrale
verbindet“. Der Server erreicht die Zentrale außerhalb des Tunnels nicht (iptables-Kette TELRISEINST-SPERRE von los.sh:
neue Verbindungen zur Zentrale verworfen und gezählt, Antworten erlaubt), die Zentrale erreicht ihn auf UDP 51820. Nur
Standardbibliothek. Umgebung von los.sh: ALT, NEU, KAPUTT, REGISTRY, ZENTRALE_IP. stdin: JSON {"code", "verbindet",
"image_tag"} (Version der Zentrale).

  standort_verbindet.py falsch      Befehl bei falscher Adresse in der Zentrale: kein Handshake, Abbruch mit Meldung
  standort_verbindet.py installieren  derselbe Befehl nach der Korrektur: gekoppelt, Stack läuft, Abruf durch den
                                    Tunnel über HTTP, Version der Zentrale; danach durch den Tunnel nur koppeln/daten
  standort_verbindet.py sperre      Zähler der Sperre: der Standort hat die Zentrale nie außerhalb des Tunnels angefragt
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

os.environ["TELRISE_SPRACHE"] = "de"       # die Prüfungen vergleichen die deutschen Meldungen von install.sh
ZIEL = Path("/opt/telrise-standort")
QUELLE = Path("/srv/quelle-standort")
LOG = Path("/var/log/telrise-standort-install.log")
DIENSTE = ("telrise-standort-wg", "telrise-standort-kamailio", "telrise-standort-rtpengine")
ZAEHLER = Path("/tmp/i16-sperre-zaehler")


class Gescheitert(Exception):
    pass


def pruefe(bedingung, text):
    if not bedingung:
        raise Gescheitert(f"I16: {text}")


def schritt(text):
    print(f"✓ I16 {text}", flush=True)


def befehl(args, umgebung=None, frist=900, eingabe=None):
    r = subprocess.run(args, capture_output=True, text=True, timeout=frist, input=eingabe,
                       env=None if umgebung is None else {**os.environ, **umgebung})
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def eingabe():
    d = json.loads(sys.stdin.read())
    pruefe(len(d.get("code", "")) >= 16 and "@" in d.get("verbindet", "") and len(d.get("image_tag", "")) == 40,
           "Code, --zentrale-verbindet oder Version der Zentrale fehlt")
    return d


def vorbereiten(zentrale_tag):
    """Compose-Datei je Version und die Versionsliste von „main“: neuester Stand ist eine andere Version als die der
    Zentrale (wg startet vor der Kopplung damit, danach wechselt der ganze Stack auf die Version der Zentrale)"""
    for sha in (os.environ["ALT"], os.environ["NEU"], os.environ["KAPUTT"]):
        (QUELLE / sha).mkdir(parents=True, exist_ok=True)
        shutil.copy("/installation/docker-compose.standort.yml", QUELLE / sha / "docker-compose.standort.yml")
    neueste = os.environ["ALT"] if zentrale_tag == os.environ["NEU"] else os.environ["NEU"]
    (QUELLE / "versionen.json").write_text(json.dumps([{"sha": neueste}, {"sha": zentrale_tag}]))
    return neueste


def sperre_zaehler():
    rc, out = befehl(["iptables", "-L", "TELRISEINST-SPERRE", "-v", "-n", "-x"])
    m = re.search(r"^\s*(\d+)\s+\d+\s+DROP\b(?!.*dpt:51820).*$", out, re.M)    # die Regel ohne UDP 51820
    pruefe(rc == 0 and m is not None, f"Sperre fehlt: {out}")
    return int(m.group(1))


def installieren(d, warten=None):
    umgebung = {"TELRISE_ZIEL": str(ZIEL), "TELRISE_QUELLE": str(QUELLE), "IMAGE_PREFIX": f"{os.environ['REGISTRY']}/example",
                "AGENT_REGISTRY_HTTP": "1", "TELRISE_PRUEFUNG_ARCH": "0"}
    if warten is not None:
        umgebung["TELRISE_HANDSHAKE_WARTEN"] = str(warten)
    return befehl(["bash", "/installation/install.sh", "--standort", d["code"], "--zentrale-verbindet", d["verbindet"]],
                  umgebung)


def container():
    rc, out = befehl(["docker", "ps", "-a", "--format", "{{.Names}} {{.State}}"])
    pruefe(rc == 0, f"docker ps: {out}")
    return dict(z.split(" ", 1) for z in out.strip().splitlines() if " " in z)


def http(url, daten=None, frist=8):
    """(HTTP-Status oder 0 bei Zeitüberschreitung/keiner Verbindung, Körper); Körper per stdin (Code nie in argv)"""
    args = ["curl", "-sS", "-o", "-", "-w", "\n%{http_code}", "--max-time", str(frist)]
    if daten is not None:
        args += ["-H", "Content-Type: application/json", "--data-binary", "@-"]
    r = subprocess.run(args + [url], capture_output=True, text=True, input=daten, timeout=frist + 5)
    koerper, _, code = r.stdout.rpartition("\n")
    return (int(code) if code.isdigit() else 0), koerper


def i16_falsch():
    d = eingabe()
    neueste = vorbereiten(d["image_tag"])
    zentrale = os.environ["ZENTRALE_IP"]
    vorher = sperre_zaehler()
    s, _ = http(f"http://{zentrale}:8080/healthz", frist=4)
    pruefe(s == 0 and sperre_zaehler() > vorher, f"telrise der Zentrale außerhalb des Tunnels erreichbar ({s}): "
                                                 "Sperre wirkt nicht")
    s, _ = http(f"http://{os.environ['REGISTRY']}/v2/", frist=4)
    pruefe(s == 200, f"Registry nicht erreichbar ({s})")
    ZAEHLER.write_text(str(sperre_zaehler()))
    schritt(f"Standort-Server erreicht die Zentrale ({zentrale}) außerhalb des Tunnels nicht (Sperre zählt), die "
            f"Registry schon; neueste Version {neueste[:7]}, Zentrale {d['image_tag'][:7]}")
    beginn = time.monotonic()
    rc, out = installieren(d, warten=40)
    pruefe(rc != 0 and "Die Zentrale hat den Tunnel nicht aufgebaut" in out, f"falsche Adresse: Exit {rc}\n{out[-2000:]}")
    pruefe(d["code"] not in out and d["code"] not in LOG.read_text(errors="replace"), "Code in Ausgabe oder Protokoll")
    pruefe(not (ZIEL / "wg" / "abruf.ok").exists(), "Abruf trotz fehlendem Tunnel")
    # wg läuft bis dahin mit dem vorläufigen Schlüssel aus dem Code, fester Port, Peer der Zentrale ohne Endpoint
    r = subprocess.run(["bash", "/installation/install.sh", "--nur", "vorlaeufiger_schluessel", "/tmp/i16-v"],
                       input=d["code"] + "\n", capture_output=True, text=True, timeout=30)
    shutil.rmtree("/tmp/i16-v", ignore_errors=True)
    vpub = r.stdout.strip()
    rc, out = befehl(["docker", "exec", "telrise-standort-wg", "wg", "show", "telrise-wg", "dump"])
    zeilen = [z.split("\t") for z in out.strip().splitlines()]
    pruefe(rc == 0 and len(vpub) == 44 and zeilen and zeilen[0][1] == vpub and zeilen[0][2] == "51820"
           and len(zeilen) == 2 and zeilen[1][0] == d["verbindet"].split("@")[0] and zeilen[1][2] == "(none)",
           f"wg am Proxy vor der Kopplung: {[z[1:] for z in zeilen]}")
    schritt(f"falsche Adresse in der Zentrale: install.sh bricht nach {time.monotonic() - beginn:.0f} s mit „Die Zentrale "
            "hat den Tunnel nicht aufgebaut …“ ab, keine Kopplung; wg läuft mit dem vorläufigen Schlüssel aus dem Code, "
            "ListenPort 51820, Peer der Zentrale ohne Endpoint")


def i16_installieren():
    d = eingabe()
    beginn = time.monotonic()
    rc, out = installieren(d)
    pruefe(rc == 0, f"install.sh --standort --zentrale-verbindet: Exit {rc}\n{out[-3000:]}")
    dauer = time.monotonic() - beginn
    c = container()
    pruefe(all(c.get(n) == "running" for n in DIENSTE), f"Dienste des Standorts: {c}")
    k = json.loads((ZIEL / "wg" / "standort.json").read_text())
    zwip = k["zentrale_wg_ip"]
    pruefe(k["zentrale_url"] == f"http://{zwip}:8091" and k["endpunkt"] == "" and f"{k['wg_ip']}" == d["verbindet"].split("@")[1],
           f"standort.json: { {x: k[x] for x in k if x != 'token'} }")
    pruefe(not (ZIEL / "wg" / "vorlaeufig.key").exists(), "vorlaeufig.key nach der Kopplung noch da")
    env = dict(re.findall(r"^([A-Z_]+)=(.*)$", (ZIEL / ".env").read_text(), re.M))
    tag = env.get("IMAGE_TAG", "").strip("'")
    pruefe(tag == d["image_tag"], f".env IMAGE_TAG {tag[:7]} statt der Version der Zentrale {d['image_tag'][:7]}")
    pruefe("STANDORT_HTTP_ERLAUBT" not in (ZIEL / ".env").read_text(), "STANDORT_HTTP_ERLAUBT am Standort gesetzt")
    protokoll = LOG.read_text(errors="replace")
    for geheim, was in ((k["token"], "Token"), (d["code"], "Kopplungscode")):
        pruefe(geheim not in protokoll and geheim not in out, f"{was} im Protokoll oder in der Ausgabe von install.sh")
    schritt(f"derselbe Befehl nach der Korrektur: Exit 0 nach {dauer:.0f} s, {', '.join(DIENSTE)} laufen, "
            f"Tunneladresse {k['wg_ip']}, zentrale_url http://{zwip}:8091, ohne Endpunkt, vorlaeufig.key weg, "
            f"Version der Zentrale {tag[:7]} (wg startete mit der neuesten aus main)")

    # WireGuard am Proxy: fester Port, eigener Schlüssel, Peer der Zentrale
    eigen = (ZIEL / "wg" / "public.key").read_text().strip()
    rc, out = befehl(["docker", "exec", "telrise-standort-wg", "wg", "show", "telrise-wg", "dump"])
    zeilen = [z.split("\t") for z in out.strip().splitlines()]
    pruefe(rc == 0 and zeilen and zeilen[0][1] == eigen and zeilen[0][2] == "51820" and len(zeilen) == 2
           and zeilen[1][0] == k["zentrale_pub"] and zeilen[1][3] == f"{zwip}/32", f"wg show telrise-wg dump am Proxy: {[z[1:] for z in zeilen]}")

    # Abruf frisch über HTTP durch den Tunnel (ohne STANDORT_HTTP_ERLAUBT)
    ok = ZIEL / "wg" / "abruf.ok"
    alter = time.time() - ok.stat().st_mtime if ok.exists() else None
    pruefe(alter is not None and alter < 120, f"abruf.ok fehlt oder ist alt ({alter})")
    schritt(f"WireGuard am Proxy: ListenPort 51820, eigener Schlüssel (nicht der vorläufige), Peer der Zentrale "
            f"{zwip}/32; Abruf über http://{zwip}:8091 frisch (vor {alter:.0f} s)")

    # Durch den Tunnel: nur koppeln und daten; der alte Code öffnet nichts mehr
    basis = f"http://{zwip}:8091"
    s, _ = http(f"{basis}/client/v1/standort/daten")
    pruefe(s == 401, f"daten ohne Token durch den Tunnel: {s} statt 401")
    s, _ = http(f"{basis}/api/anlage")
    pruefe(s == 404, f"/api/anlage durch den Tunnel: {s} statt 404")
    s, _ = http(f"{basis}/einrichtung")
    pruefe(s == 404, f"/einrichtung durch den Tunnel: {s} statt 404")
    s, _ = http(f"http://{zwip}:8080/healthz", frist=4)
    pruefe(s == 0, f"Port 8080 der Zentrale durch den Tunnel erreichbar ({s})")
    s, text = http(f"{basis}/client/v1/standort/koppeln", json.dumps({"code": d["code"], "wg_pub": eigen}))
    pruefe(s == 403 and "Code falsch" in text, f"koppeln mit dem benutzten Code: {s} {text[:200]}")
    schritt(f"durch den Tunnel: daten 401, /api/anlage und /einrichtung 404, {zwip}:8080 nicht erreichbar, "
            "koppeln mit dem benutzten Code 403")

    # Reparaturlauf ohne Code: keine Kopplung, standort.json bleibt, Stack läuft
    vorher = (ZIEL / "wg" / "standort.json").read_bytes()
    rc, out = befehl(["bash", "/installation/install.sh", "--standort"],
                     {"TELRISE_ZIEL": str(ZIEL), "TELRISE_QUELLE": str(QUELLE),
                      "IMAGE_PREFIX": f"{os.environ['REGISTRY']}/example", "AGENT_REGISTRY_HTTP": "1",
                      "TELRISE_PRUEFUNG_ARCH": "0"})
    pruefe(rc == 0, f"Reparaturlauf ohne Code: Exit {rc}\n{out[-2000:]}")
    pruefe((ZIEL / "wg" / "standort.json").read_bytes() == vorher, "Reparaturlauf hat standort.json geändert")
    c = container()
    pruefe(all(c.get(n) == "running" for n in DIENSTE), f"Dienste nach dem Reparaturlauf: {c}")
    schritt("Reparaturlauf ohne Code: Exit 0, standort.json unverändert, Dienste laufen")


def i16_sperre():
    vorher, jetzt = int(ZAEHLER.read_text()), sperre_zaehler()
    pruefe(jetzt == vorher, f"der Standort hat {jetzt - vorher} neue Verbindungen zur Zentrale außerhalb des Tunnels "
                            "versucht")
    schritt("der Standort-Server hat die Zentrale seit dem Start von install.sh nie außerhalb des Tunnels angefragt "
            "(Zähler der Sperre unverändert)")


def main():
    teil = sys.argv[1] if len(sys.argv) > 1 else ""
    ablaeufe = {"falsch": i16_falsch, "installieren": i16_installieren, "sperre": i16_sperre}
    if teil not in ablaeufe:
        print(f"Aufruf: standort_verbindet.py {'|'.join(ablaeufe)}", file=sys.stderr)
        return 2
    try:
        ablaeufe[teil]()
    except Gescheitert as e:
        print(f"✗ {e}", flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
