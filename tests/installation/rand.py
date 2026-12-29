"""Ablauf I17: Rand-Proxy (install.sh --rand … --zentrale-verbindet) im vierten „leeren Server“ telriseinst-rand (.14, im
äußeren Netz, siehe los.sh). Der Rand erreicht die Zentrale außerhalb des Tunnels nicht (iptables-Kette
TELRISEINST-SPERRE wie in I16), die Zentrale baut den Tunnel zu .14:51820 auf. Nur Standardbibliothek.

Im Rand-Server (Umgebung von los.sh: ALT, NEU, KAPUTT, REGISTRY, ZENTRALE_IP, TRAEFIK_BILD, DRAUSSEN; stdin JSON
{"code", "verbindet", "image_tag"}):
  rand.py installieren   install.sh --rand: gekoppelt, fünf Dienste laufen, Abruf durch den Tunnel, Zertifikat und
                         Router für Traefik, Leitung beim Amt angemeldet, kein Code/Token im Protokoll
  rand.py sperre         Zähler der Sperre unverändert: außer WireGuard (UDP 51820, zählt die Sperre bewusst nicht)
                         keine neue Verbindung des Rands zur Zentrale
  rand.py entkoppelt     nach dem Entkoppeln bekommt der Abruf des Rands HTTP 401

Im Telefon-Container telriseinst-telefon (.11, äußeres Netz = „draußen“; stdin JSON aus ablaeufe.py i17):
  rand.py telefone       /client/v1/ über Traefik am Rand; App RA61 über TLS am Rand angemeldet, ruft das Telefon
                         ZT62 der Zentrale und umgekehrt; App wählt das Amt (Leitung am Rand, Absender wie [raus]);
                         Amt ruft die Rufnummer (App klingelt über den Rand); Tunnel weg (TUNNELAUS an los.sh):
                         Notbetrieb hinaus und herein über das Amt; Tunnel wieder da: App erreicht 62 über die
                         Zentrale. Nur das simulierte Amt (tests/anlage/amt), nie eine echte Leitung, kein Notruf.
"""
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

os.environ["TELRISE_SPRACHE"] = "de"       # die Prüfungen vergleichen die deutschen Meldungen von install.sh
ZIEL = Path("/opt/telrise-rand")
QUELLE = Path("/srv/quelle-rand")
LOG = Path("/var/log/telrise-rand-install.log")
DIENSTE = ("telrise-rand-wg", "telrise-rand-kamailio", "telrise-rand-rtpengine", "telrise-rand-traefik", "telrise-rand-relay")
ZAEHLER = Path("/tmp/i17-sperre-zaehler")
ECHO = "03027999"                   # Amt: Echo (tests/anlage/amt/extensions.conf, _[+0-9]!)
ANRUFER = "+491701234567"
TELEFON_IP = "172.28.250.11"


class Gescheitert(Exception):
    pass


def pruefe(bedingung, text):
    if not bedingung:
        raise Gescheitert(f"I17: {text}")


def schritt(text):
    print(f"✓ I17 {text}", flush=True)


def befehl(args, umgebung=None, frist=900, eingabe=None):
    r = subprocess.run(args, capture_output=True, text=True, timeout=frist, input=eingabe,
                       env=None if umgebung is None else {**os.environ, **umgebung})
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def warten(bedingung, frist, takt=2):
    ende = time.monotonic() + frist
    while True:
        if bedingung():
            return True
        if time.monotonic() > ende:
            return False
        time.sleep(takt)


# -- im Rand-Server ------------------------------------------------------------------------------------------------

def eingabe():
    d = json.loads(sys.stdin.read())
    pruefe(len(d.get("code", "")) >= 16 and "@" in d.get("verbindet", "") and len(d.get("image_tag", "")) == 40,
           "Code, --zentrale-verbindet oder Version der Zentrale fehlt")
    return d


def vorbereiten(zentrale_tag):
    """Compose-Datei und Traefik-Konfiguration je Version, Versionsliste von „main“ (neueste ≠ Version der Zentrale:
    wg startet vor der Kopplung damit); .env vorab mit dem Traefik-Spiegel der Registry und dem Testnetz „draußen“
    (install.sh behält unbekannte Zeilen)"""
    for sha in (os.environ["ALT"], os.environ["NEU"], os.environ["KAPUTT"]):
        (QUELLE / sha).mkdir(parents=True, exist_ok=True)
        shutil.copy("/installation/docker-compose.rand.yml", QUELLE / sha / "docker-compose.rand.yml")
        shutil.copy("/installation/traefik/rand.yml", QUELLE / sha / "rand.yml")
    neueste = os.environ["ALT"] if zentrale_tag == os.environ["NEU"] else os.environ["NEU"]
    (QUELLE / "versionen.json").write_text(json.dumps([{"sha": neueste}, {"sha": zentrale_tag}]))
    ZIEL.mkdir(parents=True, exist_ok=True)
    env = ZIEL / ".env"
    fd = os.open(env, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(f"TRAEFIK_IMAGE={os.environ['TRAEFIK_BILD']}\nRAND_TEST_DRAUSSEN={os.environ['DRAUSSEN']}\n")
    return neueste


def sperre_zaehler():
    rc, out = befehl(["iptables", "-L", "TELRISEINST-SPERRE", "-v", "-n", "-x"])
    m = re.search(r"^\s*(\d+)\s+\d+\s+DROP\b(?!.*dpt:51820).*$", out, re.M)    # die Regel ohne UDP 51820
    pruefe(rc == 0 and m is not None, f"Sperre fehlt: {out}")
    return int(m.group(1))


def http(url, frist=8):
    r = subprocess.run(["curl", "-sS", "-o", "-", "-w", "\n%{http_code}", "--max-time", str(frist), url],
                       capture_output=True, text=True, timeout=frist + 5)
    koerper, _, code = r.stdout.rpartition("\n")
    return (int(code) if code.isdigit() else 0), koerper


def container():
    rc, out = befehl(["docker", "ps", "-a", "--format", "{{.Names}} {{.State}}"])
    pruefe(rc == 0, f"docker ps: {out}")
    return dict(z.split(" ", 1) for z in out.strip().splitlines() if " " in z)


def i17_installieren():
    d = eingabe()
    neueste = vorbereiten(d["image_tag"])
    zentrale = os.environ["ZENTRALE_IP"]
    vorher = sperre_zaehler()
    s, _ = http(f"http://{zentrale}:8080/healthz", frist=4)
    pruefe(s == 0 and sperre_zaehler() > vorher, f"telrise der Zentrale außerhalb des Tunnels erreichbar ({s})")
    ZAEHLER.write_text(str(sperre_zaehler()))
    schritt(f"Rand-Server erreicht die Zentrale ({zentrale}) außerhalb des Tunnels nicht (Sperre zählt); neueste "
            f"Version {neueste[:7]}, Zentrale {d['image_tag'][:7]}")
    beginn = time.monotonic()
    umgebung = {"TELRISE_QUELLE": str(QUELLE), "IMAGE_PREFIX": f"{os.environ['REGISTRY']}/example",
                "AGENT_REGISTRY_HTTP": "1", "TELRISE_PRUEFUNG_ARCH": "0"}
    rc, out = befehl(["bash", "/installation/install.sh", "--rand", d["code"], "--zentrale-verbindet", d["verbindet"]],
                     umgebung)
    pruefe(rc == 0 and "Der Proxy läuft, der Tunnel zur Zentrale steht." in out,
           f"install.sh --rand: Exit {rc}\n{out[-3000:]}")
    dauer = time.monotonic() - beginn
    c = container()
    pruefe(all(c.get(n) == "running" for n in DIENSTE), f"Dienste des Rands: {c}")
    pruefe(not any(n.startswith("telrise-standort") for n in c), f"Container eines Standort-Proxys am Rand: {c}")
    k = json.loads((ZIEL / "wg" / "standort.json").read_text())
    pruefe(k["zentrale_url"] == f"http://{k['zentrale_wg_ip']}:8091" and k["endpunkt"] == ""
           and k["wg_ip"] == d["verbindet"].split("@")[1], f"standort.json: { {x: k[x] for x in k if x != 'token'} }")
    env = (ZIEL / ".env").read_text()
    tag = (re.search(r"^IMAGE_TAG=(.*)$", env, re.M) or [None, ""])[1].strip("'\"")
    pruefe(tag == d["image_tag"], f".env IMAGE_TAG {tag[:7]} statt {d['image_tag'][:7]}")
    pruefe(f"RAND_TEST_DRAUSSEN={os.environ['DRAUSSEN']}" in env and "TRAEFIK_IMAGE=" in env,
           "install.sh hat die vorab gesetzten Zeilen der .env entfernt")
    protokoll = LOG.read_text(errors="replace")
    for geheim, was in ((k["token"], "Token"), (d["code"], "Kopplungscode")):
        pruefe(geheim not in protokoll and geheim not in out, f"{was} im Protokoll oder in der Ausgabe von install.sh")
    schritt(f"install.sh --rand … --zentrale-verbindet: Exit 0 nach {dauer:.0f} s, {', '.join(DIENSTE)} laufen, "
            f"Tunneladresse {k['wg_ip']}, Abruf über {k['zentrale_url']}, Version der Zentrale {tag[:7]}, Code und "
            f"Token nicht im Protokoll")

    # Daten des Rands aus dem Abruf: Zertifikat der Zentrale für TLS 5061 und Traefik, Router nur /client/v1/ und ACME
    dyn = ZIEL / "wg" / "rand" / "traefik" / "telrise.yml"
    pruefe(warten(lambda: dyn.exists() and "certificates" in dyn.read_text(), 120), f"{dyn} ohne Zertifikat")
    t = json.loads(dyn.read_text())
    pruefe(set(t["http"]["routers"]) == {"rand-app", "rand-acme", "rand-zeuge"}
           and t["http"]["services"]["rand-zentrale"]["loadBalancer"]["servers"] == [{"url": k["zentrale_url"]}],
           f"Router am Rand: {t['http']['routers']}")
    pruefe(oct(dyn.stat().st_mode & 0o777) == "0o600", f"{dyn}: Rechte {oct(dyn.stat().st_mode & 0o777)}")
    # Kamailio des Rands startet ohne Zertifikat ohne TLS und startet neu, sobald der Abruf es gebracht hat (≤ 20 s Takt)
    oeffentlich = os.environ["RAND_IP"]

    def offen(port):
        try:
            socket.create_connection((oeffentlich, port), 3).close()
            return True
        except OSError:
            return False
    for port in (5061, 443):
        pruefe(warten(lambda: offen(port), 90), f"Port {port} am Rand ({oeffentlich}) nicht offen")
    # Anmeldung der Leitung beim Amt (uac_reg, Zustand für die Zentrale)
    zustand = ZIEL / "wg" / "zustand" / "zustand.json"

    def angemeldet():
        try:
            z = json.loads(zustand.read_text())
        except (OSError, ValueError):
            return False
        return any(v == 1 for v in (z.get("leitungen") or {}).values())
    pruefe(warten(angemeldet, 120, takt=3), f"Leitung am Rand nicht beim Amt angemeldet: "
                                           f"{zustand.read_text() if zustand.exists() else 'kein zustand.json'}")
    schritt("Abruf: Zertifikat der Zentrale in der Traefik-Datei (0600), Router nur /client/v1/ und ACME zu telrise "
            "durch den Tunnel, TLS 5061 und 443 offen; Leitung am Rand beim Amt angemeldet")


def i17_sperre():
    vorher, jetzt = int(ZAEHLER.read_text()), sperre_zaehler()
    pruefe(jetzt == vorher, f"der Rand hat {jetzt - vorher} neue Verbindungen zur Zentrale außerhalb des Tunnels "
                            "versucht")
    schritt("der Rand-Server hat die Zentrale seit dem Start von install.sh außer über WireGuard nicht angefragt "
            "(Zähler der Sperre unverändert; eigene Handshakes auf UDP 51820 zählt sie bewusst nicht)")


def i17_entkoppelt():
    """Nach dem Entkoppeln kennt wg der Zentrale den Rand nicht mehr: kein Tunnel, kein erfolgreicher Abruf mehr
    (standort_abruf schreibt abruf.ok nur bei Erfolg und protokolliert nur Wechsel, deshalb die Datei statt des
    Protokolls; ein Fehlschlag im Notbetrieb davor hätte schon dieselbe Meldung)"""
    zwip = json.loads((ZIEL / "wg" / "standort.json").read_text())["zentrale_wg_ip"]
    rc, _ = befehl(["docker", "exec", "telrise-rand-wg", "ping", "-c", "3", "-W", "2", zwip])
    pruefe(rc != 0, f"Zentrale {zwip} nach dem Entkoppeln durch den Tunnel noch erreichbar")
    ok = ZIEL / "wg" / "abruf.ok"
    vorher = ok.read_text()
    time.sleep(75)                     # länger als ein Takt des Abrufs (60 s)
    pruefe(ok.read_text() == vorher, f"Abruf nach dem Entkoppeln noch erfolgreich ({ok.read_text().strip()})")
    schritt(f"nach dem Entkoppeln: kein Tunnel mehr (Ping {zwip} scheitert), 75 s kein erfolgreicher Abruf")


# -- im Telefon-Container ------------------------------------------------------------------------------------------

class Amt:
    """AMI des simulierten Amts (tests/anlage/amt, Benutzer amt)"""

    def __init__(self, host, kennwort):
        self.host, self.kennwort = host, kennwort

    def _sitzung(self, aktion):
        s = socket.create_connection((self.host, 5038), 10)
        s.settimeout(10)
        try:
            s.sendall(f"Action: Login\r\nUsername: amt\r\nSecret: {self.kennwort}\r\n\r\n{aktion}\r\n\r\n"
                      "Action: Logoff\r\n\r\n".encode())
            daten = b""
            while b"Goodbye" not in daten:
                teil = s.recv(65536)
                if not teil:
                    break
                daten += teil
            return daten.decode(errors="replace")
        finally:
            s.close()

    def befehl(self, cmd):
        return self._sitzung(f"Action: Command\r\nCommand: {cmd}")

    def gesehen(self):
        """[gerufene Nummer, From, PAI, Konto] je Anruf beim Amt"""
        aus = []
        for z in self.befehl("database show amt").splitlines():
            m = re.search(r"/amt/(\d+)\s*:\s*(.*?)\s*$", z)
            if m:
                aus.append((int(m.group(1)), m.group(2).split("|")))
        return [w for _, w in sorted(aus)]

    def gespraeche(self):
        return sum("PJSIP/" in z for z in self.befehl("core show channels concise").splitlines())

    def ruft(self, konto, von):
        self._sitzung(f"Action: Originate\r\nChannel: PJSIP/{konto}\r\nApplication: Echo\r\nAsync: true\r\n"
                      f"Timeout: 30000\r\nCallerID: <{von}>")


def hoeren_sich(a, b, text):
    ha, hb = a.hears(), b.hears()
    pruefe(ha == {b.phone.tone} and hb == {a.phone.tone},
           f"{text}: {a.phone.device} hört {sorted(ha)}, {b.phone.device} hört {sorted(hb)}")


def echo(d, text):
    got = d.hears()
    pruefe(got == {d.phone.tone}, f"{text}: {d.phone.device} hört {sorted(got)} statt sich selbst (Echo des Amts)")


def gespraech(anrufer, angerufen, nummer, frist, text):
    """wie telefone.gespraech: bis frist s erneut anrufen, bis angerufen klingelt; annehmen, Ton prüfen, auflegen"""
    ende = time.monotonic() + frist
    versuche = []
    while True:
        d = anrufer.call(nummer)
        r = angerufen.wait_incoming(6)
        if r is not None:
            r.answer()
            if d.wait_state("up", 10):
                break
            r.hangup()
        versuche.append(d.status or d.state)
        d.hangup()
        d.wait_state("ended", 10)
        pruefe(time.monotonic() < ende, f"{text}: {angerufen.device} klingelt nicht binnen {frist} s ({versuche})")
        time.sleep(2)
    try:
        hoeren_sich(d, r, text)
    finally:
        d.hangup()
        r.wait_state("ended", 10)
    return len(versuche)


def anmelden(p, frist, text):
    status = []
    ende = time.monotonic() + frist
    while True:
        try:
            status.append(p.register())
        except OSError as e:
            status.append(str(e))
        if status[-1] == 200:
            return len(status)
        pruefe(time.monotonic() < ende, f"{text}: {p.device} nicht angemeldet ({status[-6:]})")
        time.sleep(3)


def https_ueber_rand(t):
    """GET /client/v1/info über Traefik am Rand (Name der Zentrale per --resolve), Schlüssel per stdin an curl"""
    name, rand = t["name"], t["rand"]
    app, nr = next((n, v[0]) for n, v in t["geraete"].items() if n.startswith("RA"))
    r = subprocess.run(["curl", "-sS", "-k", "--max-time", "15", "--resolve", f"{name}:443:{rand}", "-H", "@-",
                        "-o", "-", "-w", "\n%{http_code}", f"https://{name}/client/v1/info?ext={nr}&device={app}"],
                       input=f"Authorization: Bearer {t['app_schluessel']}\nX-Telrise-Geheim: installationstest-{'g' * 26}\n", capture_output=True, text=True,
                       timeout=25)
    koerper, _, code = r.stdout.rpartition("\n")
    pruefe(code == "200" and (json.loads(koerper or "{}").get("mobile_auth") or {}).get("username") == app,
           f"/client/v1/info über den Rand: {code} {r.stderr[-300:]}")
    r = subprocess.run(["curl", "-sS", "-k", "--max-time", "10", "--resolve", f"{name}:443:{rand}", "-o", "/dev/null",
                        "-w", "%{http_code}", f"https://{name}/api/anlage"], capture_output=True, text=True, timeout=20)
    pruefe(r.stdout == "404", f"/api/anlage über den Rand: {r.stdout} statt 404")
    r = subprocess.run(["openssl", "s_client", "-connect", f"{rand}:5061", "-servername", name],
                       input="", capture_output=True, text=True, timeout=20)
    r2 = subprocess.run(["openssl", "x509", "-noout", "-ext", "subjectAltName"], input=r.stdout,
                        capture_output=True, text=True, timeout=10)
    pruefe(f"DNS:{name}" in r2.stdout, f"Zertifikat an TLS 5061 des Rands: {r2.stdout or r2.stderr}")
    schritt(f"über den Rand: https://{name}/client/v1/info 200 (durch den Tunnel zu telrise), /api/anlage 404; "
            f"TLS 5061 mit dem Zertifikat der Zentrale ({name})")


def i17_telefone():
    sys.path.insert(0, "/anlage")
    from sipclient import Phone  # noqa: E402

    t = json.loads(sys.stdin.read())
    amt = Amt(t["amt"], t["amt_kennwort"])
    https_ueber_rand(t)
    (app_name, (app_nr, app_pw)), = [(n, v) for n, v in t["geraete"].items() if n.startswith("RA")]
    (tel_name, (tel_nr, tel_pw)), = [(n, v) for n, v in t["geraete"].items() if n.startswith("ZT")]
    app = Phone(app_name, app_nr, app_pw, (t["rand"], 5061), t["domain"], TELEFON_IP, 0, 0x61, tls=True)
    tel = Phone(tel_name, tel_nr, tel_pw, (t["zentrale"], 5062), t["domain"], TELEFON_IP, 0, 0x62)
    try:
        n = anmelden(app, 150, "über den Rand")
        anmelden(tel, 45, "an der Zentrale")
        schritt(f"App {app_name} über TLS am Rand angemeldet ({n}. Versuch), Telefon {tel_name} an der Zentrale")
        gespraech(app, tel, tel_nr, 60, "App draußen → Telefon der Zentrale")
        gespraech(tel, app, app_nr, 60, "Telefon der Zentrale → App draußen")
        schritt(f"{app_name} (draußen, über den Rand) ↔ {tel_name} (Zentrale) in beiden Richtungen, Ton beidseitig")

        vorher = len(amt.gesehen())
        d = app.call(ECHO)
        pruefe(d.wait_state("up", 15), f"App wählt das Amt: {d.state} {d.status}")
        try:
            g = amt.gesehen()[vorher:]
            pruefe(len(g) == 1 and g[0][0] == "+493027999" and g[0][3] == "konto3" and f"sip:{t['nr']}@" in g[0][2],
                   f"Amt sieht {g} (erwartet +493027999, Konto konto3, PAI {t['nr']})")
            echo(d, "App → Amt über die Leitung am Rand")
        finally:
            d.hangup()
        pruefe(warten(lambda: amt.gespraeche() == 0, 10, 1), "Amt hat das Gespräch noch")
        amt.ruft("konto3", ANRUFER)
        r = app.wait_incoming(15)
        pruefe(r is not None, "Amt ruft die Rufnummer am Rand: App klingelt nicht")
        pruefe(ANRUFER in r.invite.header("from"), f"Anrufer an der App: {r.invite.header('from')}")
        r.answer()
        try:
            echo(r, "Amt → App über den Rand")
            pruefe(r.remote_rtp and r.remote_rtp[0] == t["rand"], f"Medien der App nicht vom Rand: {r.remote_rtp}")
        finally:
            r.hangup()
        pruefe(warten(lambda: amt.gespraeche() == 0, 10, 1), "Amt hat das Gespräch noch")
        schritt(f"App wählt das Amt über die Leitung am Rand (konto3, PAI {t['nr']}), Echo; Amt ruft {t['nr']}: "
                f"App klingelt über den Rand, Medien vom Rand, Echo")

        # Notbetrieb: Tunnel weg, der Rand meldet die App selbst an und telefoniert über seine Leitung
        print("TUNNELAUS", flush=True)
        beginn = time.monotonic()
        time.sleep(3)
        n = anmelden(app, 90, "im Notbetrieb am Rand")
        dauer = time.monotonic() - beginn
        d = app.call(tel_nr)
        pruefe(d.wait_state("ended", 15) and d.status != 200, f"Notbetrieb: 62 der Zentrale erreichbar ({d.status})")
        status_62 = d.status
        vorher = len(amt.gesehen())
        d = app.call(ECHO)
        pruefe(d.wait_state("up", 15), f"Notbetrieb: App wählt das Amt: {d.state} {d.status}")
        try:
            g = amt.gesehen()[vorher:]
            pruefe(len(g) == 1 and g[0][0] == "+493027999" and g[0][3] == "konto3"
                   and f"sip:{t['nr']}@" in (g[0][2] + g[0][1]), f"Notbetrieb: Amt sieht {g}")
            echo(d, "Notbetrieb App → Amt")
        finally:
            d.hangup()
        pruefe(warten(lambda: amt.gespraeche() == 0, 10, 1), "Amt hat das Gespräch noch")
        amt.ruft("konto3", ANRUFER)
        r = app.wait_incoming(15)
        pruefe(r is not None, "Notbetrieb: Amt ruft die Rufnummer, App klingelt nicht")
        r.answer()
        try:
            echo(r, "Notbetrieb Amt → App")
        finally:
            r.hangup()
        pruefe(warten(lambda: amt.gespraeche() == 0, 10, 1), "Amt hat das Gespräch noch")
        schritt(f"Tunnel weg: App nach {dauer:.0f} s im Notbetrieb am Rand angemeldet, 62 der Zentrale nicht "
                f"erreichbar ({status_62}), App wählt das Amt direkt am Rand (konto3, Absender {t['nr']}), Amt ruft "
                f"{t['nr']}: App klingelt (Ziel im Notbetrieb), Echo")

        print("TUNNELAN", flush=True)
        beginn = time.monotonic()
        n = gespraech(app, tel, tel_nr, 150, "nach dem Notbetrieb: App → Zentrale")
        schritt(f"Tunnel wieder da: App erreicht {tel_name} der Zentrale nach {time.monotonic() - beginn:.0f} s "
                f"({n} Fehlversuche)")
        anmelden(app, 30, "nach dem Notbetrieb")
    finally:
        print("TUNNELAN", flush=True)
        # Die App bleibt angemeldet (i17_nach zählt sie an der Zentrale als Gerät über den Rand): nur die Verbindung zu
        # Telefon-Attrappe und Steuerung schließen, ohne Abmeldung
        try:
            tel.close()
        except OSError:
            pass
        app.running = False
        app.sock.close()


def main():
    teil = sys.argv[1] if len(sys.argv) > 1 else ""
    ablaeufe = {"installieren": i17_installieren, "sperre": i17_sperre, "entkoppelt": i17_entkoppelt,
                "telefone": i17_telefone}
    if teil not in ablaeufe:
        print(f"Aufruf: rand.py {'|'.join(ablaeufe)}", file=sys.stderr)
        return 2
    try:
        ablaeufe[teil]()
    except Gescheitert as e:
        print(f"✗ {e}", flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
