"""Abläufe des Ende-zu-Ende-Tests der Installation, laufen im „Server“ (Container telriseinst-server, siehe los.sh) als
root, nur Standardbibliothek. Umgebung von los.sh: ALT, NEU, KAPUTT (Versionen = Image-Tags), REGISTRY (<ip>:<port>),
TRAEFIK_BILD (Traefik in der Registry), PEBBLE (ACME-Adresse der Test-CA), NAME (Name des Servers bei Pebble).

Reihenfolge: I1 Installation, I3 Passwort (vor I2: ohne eigenes Passwort lässt telrise keine API-Aufrufe zu, der
Anschluss für I2 braucht sie), I2 zweiter Lauf, I4 Modul, I5 Update, I6 kaputtes Update, I7 Zurück, I8 (Server-Seite;
die Netz-Seite prüft los.sh von einem anderen Container aus), I9 vorbereiten (VERWALTUNG_NETZE ohne das äußere Netz).
Dann prüft los.sh I9 von außen (tests/installation/pruefer.py) und ruft `ablaeufe.py i10` auf: I10 Zertifikat per
HTTP-01, I11 vorbereiten (zweiter Faktor, Verwaltung von außen an); zuletzt I11 von außen und `ablaeufe.py i12`:
I12 Einrichtungsassistent bis zum Echotest (Test-Telefon aus tests/anlage/sipclient.py, im Server unter /anlage).
Zuletzt I13 Push über den zentralen Push-Dienst: `ablaeufe.py i13` (stdin: Schlüssel, den los.sh von der Zentrale
holt), dann sperrt los.sh die Installation und ruft `ablaeufe.py i13_gesperrt` auf. Umgebung dafür: ZENTRALE (Adresse
des Dienstes), APNS_ATTRAPPE (tests/installation/apns_attrappe.py). Danach I14 Einstellungen der Installation über
/api/umgebung (`ablaeufe.py i14`).
I15 Standort-Proxy: `ablaeufe.py i15` (Standort, Anschlüsse, Telefone, Kopplungscode mit Rückfrage STANDORTE), dann
koppelt los.sh den zweiten Server (tests/installation/standort.py), `ablaeufe.py i15_status` (Tunnel, Abruf,
Statusseite), Telefone (tests/installation/telefone.py), `ablaeufe.py i15_nach` (Geräte über den Proxy), zweiter Lauf
von install.sh am Standort, `ablaeufe.py i15_entkoppeln` (Peer weg, neuer Code) und erneutes Koppeln.
I16 Standort-Proxy „Zentrale verbindet“: `ablaeufe.py i16` (Standort mit falscher Adresse des Proxys, Code verwerfen,
neuer Code), install.sh am dritten Server scheitert am Handshake (tests/installation/standort_verbindet.py),
`ablaeufe.py i16_adresse` (Adresse korrigieren), derselbe Befehl gelingt, `ablaeufe.py i16_status` (Peer, Tunnel,
Abruf, DNAT), Telefone, `ablaeufe.py i16_nach`.
Zwischen den Aufrufen liegt der Stand in ZUSTAND (eigenes Passwort, Geheimnis des zweiten Faktors; nur im Test).
"""
import base64
import hashlib
import http.client
import http.cookiejar
import json
import os
import re
import secrets
import shutil
import socket
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

os.environ["TELRISE_SPRACHE"] = "de"       # die Prüfungen vergleichen die deutschen Meldungen von install.sh
ZIEL = Path("/opt/telrise")
QUELLE = ZIEL / "quelle"          # unter TELRISE_ZIEL: der Agent sieht den Ordner unter demselben Pfad
ALT, NEU, KAPUTT = os.environ["ALT"], os.environ["NEU"], os.environ["KAPUTT"]
REGISTRY = os.environ["REGISTRY"]
INSTALL_UMGEBUNG = {
    "TELRISE_ZIEL": str(ZIEL),
    "TELRISE_QUELLE": str(QUELLE),
    "IMAGE_PREFIX": f"{REGISTRY}/example",
    "AGENT_REGISTRY_HTTP": "1",
    "TELRISE_PRUEFUNG_ARCH": "0",
    "AGENT_GESUND_WARTEN": "120",
    "TRAEFIK_IMAGE": os.environ["TRAEFIK_BILD"],
}
# Nur für den Test, landen in I1 in .env: lego fragt Pebble statt Let's Encrypt und traut dessen Test-CA. Die Datei
# legt I9 ins Volume config (telrise: /data/asterisk).
TEST_UMGEBUNG = {"TELRISE_ACME_SERVER": os.environ["PEBBLE"], "LEGO_CA_CERTIFICATES": "/data/asterisk/pebble-ca.pem"}
NAME = os.environ["NAME"]
ZUSTAND = Path("/tmp/telriseinst-zustand.json")
AUFTRAG_FRIST = 900


def schritt(name, text):
    print(f"✓ {name} {text}", flush=True)


class Gescheitert(Exception):
    pass


def pruefe(bedingung, name, text):
    if not bedingung:
        raise Gescheitert(f"{name}: {text}")


def befehl(args, umgebung=None, frist=1800):
    r = subprocess.run(args, capture_output=True, text=True, timeout=frist,
                       env=None if umgebung is None else {**os.environ, **umgebung})
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def installieren():
    return befehl(["bash", "/installation/install.sh"], INSTALL_UMGEBUNG)


def env():
    werte = {}
    for z in (ZIEL / ".env").read_text().splitlines():
        m = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$", z)
        if m:
            v = m.group(2)
            werte[m.group(1)] = v[1:-1] if len(v) >= 2 and v[0] == v[-1] == "'" else v
    return werte


def quelle(*shas):
    """Versionsliste wie die GitHub-API (neueste zuerst) und je Version die Compose-Datei."""
    liste = []
    for i, sha in enumerate(shas):
        (QUELLE / sha).mkdir(parents=True, exist_ok=True)
        shutil.copy("/installation/docker-compose.yml", QUELLE / sha / "docker-compose.yml")
        shutil.copy("/installation/traefik/traefik.yml", QUELLE / sha / "traefik.yml")
        liste.append({"sha": sha, "commit": {"message": f"Testversion {i}",
                                             "committer": {"date": f"2026-12-{16 - i:02d}T12:00:00Z"}}})
    QUELLE.mkdir(parents=True, exist_ok=True)
    (QUELLE / "versionen.json").write_text(json.dumps(liste))


def inspect(container, vorlage):
    rc, out = befehl(["docker", "inspect", "-f", vorlage, container])
    return out.strip() if rc == 0 else None


def warten(bedingung, frist, takt=3):
    ende = time.monotonic() + frist
    while True:
        try:
            if bedingung():
                return True
        except (OSError, urllib.error.URLError, ValueError):
            pass
        if time.monotonic() > ende:
            return False
        time.sleep(takt)


# -- telrise -----------------------------------------------------------------------------------------------------

class _OhneUmleitung(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None             # urllib meldet die Umleitung dann als HTTPError mit Code 30x


def _json(roh: bytes) -> dict:
    try:
        return json.loads(roh or b"{}")
    except ValueError:
        return {}               # z. B. eine HTML-Seite


class Web:
    def __init__(self):
        self.basis = f"http://{env()['HOST_IP']}:{env().get('WEB_PORT') or 8080}"
        self.neu()

    def neu(self):
        self.kekse = http.cookiejar.CookieJar()
        self.oeffner = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.kekse))
        self.direkt = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.kekse), _OhneUmleitung())

    def ruf(self, methode, pfad, daten=None, umleiten=True):
        """(Status, JSON oder {}); umleiten=False: einer Umleitung nicht folgen, dann {"location": …}"""
        r = urllib.request.Request(self.basis + pfad, method=methode,
                                   data=None if daten is None else json.dumps(daten).encode(),
                                   headers={"Content-Type": "application/json"})
        try:
            with (self.oeffner if umleiten else self.direkt).open(r, timeout=40) as a:
                return a.status, _json(a.read())
        except urllib.error.HTTPError as e:
            if 300 <= e.code < 400:
                return e.code, {"location": e.headers.get("Location", "")}
            return e.code, _json(e.read())

    def gesund(self):
        try:
            with urllib.request.urlopen(self.basis + "/healthz", timeout=4) as a:
                return a.status == 200
        except (OSError, urllib.error.URLError):
            return False

    def anmelden(self, passwort):
        self.neu()
        return self.ruf("POST", "/auth/local", {"username": "admin", "password": passwort})

    def anschluesse(self):
        s, d = self.ruf("GET", "/api/anlage")
        if s != 200:
            raise Gescheitert(f"GET /api/anlage: {s} {d}")
        return {a["nummer"] for a in d["anschluesse"]}

    def anschluss_anlegen(self, nr, name):
        s, d = self.ruf("PUT", f"/api/anlage/anschluss/{nr}", {"neu": True, "name": name, "standort": 1})
        if s != 200:
            raise Gescheitert(f"Anschluss {nr} anlegen: {s} {d}")


# -- Agent -------------------------------------------------------------------------------------------------------

def agent(methode, pfad, daten=None, frist=60):
    e = env()
    r = urllib.request.Request(f"http://{e['NETZ']}.13:9095{pfad}", method=methode,
                               data=None if daten is None else json.dumps(daten).encode(),
                               headers={"Authorization": f"Bearer {e['AGENT_TOKEN']}",
                                        "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=frist) as a:
            return a.status, json.loads(a.read() or b"{}")
    except urllib.error.HTTPError as x:
        return x.code, json.loads(x.read() or b"{}")


def agent_bereit():
    return warten(lambda: agent("GET", "/status")[0] == 200, 180)


def auftrag_abwarten(aid):
    """Endstand eines Auftrags; der Agent wird nach Update und Zurück ersetzt, kurze Ausfälle sind normal."""
    stand = {}

    def fertig():
        s, a = agent("GET", f"/auftrag/{aid}")
        if s == 200:
            stand.update(a)
        return stand.get("zustand") in ("fertig", "fehler")

    if not warten(fertig, AUFTRAG_FRIST, takt=5):
        raise Gescheitert(f"Auftrag {aid} nicht fertig: {stand}")
    return stand


def agent_auf(sha):
    """Der Nachfolger hat den Agent mit dem Image der Version neu erstellt, und er antwortet."""
    return warten(lambda: (inspect("telrise-agent", "{{.Config.Image}}") or "").endswith(":" + sha)
                  and agent("GET", "/status")[0] == 200, 180)


def anmeldung_zaehler():
    """Fehlversuche und Sperre aus dem DB-Dokument `anmeldung` (gelesen im laufenden telrise, ohne Geheimnisse)"""
    rc, out = befehl(["docker", "exec", "-e", "PYTHONPATH=/app", "telrise-web", "python3", "-c",
                      "import json, os; from db import open_db; "
                      "d = open_db(os.environ.get('VM_CONFIG_DIR', '/data/asterisk')).get('anmeldung', {}); "
                      "print(json.dumps({k: d.get(k) for k in ('fehl_passwort', 'fehl_code', 'sperre_bis')}))"])
    if rc != 0:
        raise Gescheitert(f"Dokument anmeldung nicht lesbar: {out}")
    return json.loads(out.strip().splitlines()[-1])


def i11_nach():
    """Nach dem Prüfer: die Proben von außen haben die Fehlversuchssperre nicht ausgelöst"""
    z = anmeldung_zaehler()
    pruefe(not z.get("sperre_bis") and (z.get("fehl_passwort") or 0) == 0 and (z.get("fehl_code") or 0) <= 1,
           "I11", f"Fehlversuche nach den Proben: {z} (erwartet: kein Passwortfehler, höchstens 1 Codefehler)")
    schritt("I11", f"Fehlversuchssperre nicht ausgelöst: {z}")


def volume_von(container, ziel):
    """Name des Volumes, das im Container unter ziel hängt (nicht raten: ein falscher Name legte ein leeres an)."""
    for m in json.loads(inspect(container, "{{json .Mounts}}") or "[]"):
        if m.get("Destination") == ziel and m.get("Type") == "volume":
            return m["Name"]
    raise Gescheitert(f"{container}: kein Volume unter {ziel}")


def im_volume(volume, *befehl_):
    """Befehl in einem kurzlebigen Container mit dem Volume unter /v (Image der Version alt, nur lesend)."""
    rc, out = befehl(["docker", "run", "--rm", "--network", "none", "-v", f"{volume}:/v:ro", "--entrypoint",
                      befehl_[0], f"{REGISTRY}/example/telrise:{ALT}", *befehl_[1:]])
    if rc != 0:
        raise Gescheitert(f"{befehl_} im Volume {volume}: {out}")
    return out


def web_version_label():
    return inspect("telrise-web", '{{index .Config.Labels "telriseinst.version"}}')


# -- Abläufe -----------------------------------------------------------------------------------------------------

def i1():
    quelle(ALT)
    rc, out = installieren()
    Path("/tmp/install-1.log").write_text(out)
    pruefe(rc == 0, "I1", f"install.sh Exit {rc}:\n{out[-3000:]}")
    m = re.search(r"Einmal-Passwort: (\S{12}) ", out)
    pruefe(m is not None, "I1", "Einmal-Passwort fehlt in der Ausgabe")
    web = Web()
    pruefe(web.gesund(), "I1", "/healthz antwortet nicht mit 200")
    e = env()
    pruefe(e.get("IMAGE_TAG") == ALT, "I1", f"IMAGE_TAG {e.get('IMAGE_TAG')} statt alt")
    pruefe(inspect("telrise-agent", "{{.State.Running}}") == "true", "I1", "Agent läuft nicht")
    # Testeinstellungen dauerhaft in .env: Der Agent wird nach Update und Zurück neu erstellt, dabei liest Compose sie
    # aus .env (der Nachfolger kennt die Umgebung von install.sh nicht). Danach ist .env für I2 fest.
    with open(ZIEL / ".env", "a") as f:
        for k in ("TELRISE_QUELLE", "AGENT_REGISTRY_HTTP", "AGENT_GESUND_WARTEN"):
            f.write(f"{k}={INSTALL_UMGEBUNG[k]}\n")
        for k, v in TEST_UMGEBUNG.items():
            f.write(f"{k}={v}\n")
    pruefe(e.get("TRAEFIK_IMAGE") == INSTALL_UMGEBUNG["TRAEFIK_IMAGE"], "I1", "TRAEFIK_IMAGE nicht in .env")
    pruefe(inspect("telrise-traefik", "{{.State.Running}}") == "true", "I1", "Traefik läuft nicht")
    schritt("I1", f"Installation Exit 0, /healthz 200, Einmal-Passwort in der Ausgabe, Version alt ({ALT[:7]})")
    return web, m.group(1)


def i1b(einmal):
    """Zweiter Lauf, bevor jemand sich anmeldet: dasselbe Einmal-Passwort, Datei unverändert."""
    config = volume_von("telrise-web", "/data/asterisk")
    vorher = im_volume(config, "cat", "/v/einmal-passwort")
    pruefe(vorher.strip() == einmal, "I1b", "Datei einmal-passwort passt nicht zur Ausgabe")
    rc, out = installieren()
    Path("/tmp/install-1b.log").write_text(out)
    pruefe(rc == 0, "I1b", f"zweiter Lauf Exit {rc}:\n{out[-3000:]}")
    m = re.search(r"Einmal-Passwort: (\S{12}) ", out)
    pruefe(m is not None and m.group(1) == einmal, "I1b", "Ausgabe nennt nicht dasselbe Einmal-Passwort")
    pruefe(im_volume(config, "cat", "/v/einmal-passwort") == vorher, "I1b", "Datei einmal-passwort verändert")
    schritt("I1b", "zweiter Lauf vor der Anmeldung: dasselbe Einmal-Passwort, Datei unverändert")


def i3(web, einmal):
    s, d = web.anmelden(einmal)
    pruefe(s == 200 and d.get("passwort_setzen") is True, "I3", f"Anmeldung mit Einmal-Passwort: {s} {d}")
    s, d = web.ruf("GET", "/api/anlage")
    pruefe(s == 403, "I3", f"API vor dem eigenen Passwort: {s} statt 403")
    eigen = secrets.token_urlsafe(15)      # zufällig, steht nirgends
    s, d = web.ruf("POST", "/api/auth/passwort", {"alt": einmal, "neu": eigen})
    pruefe(s == 200 and d.get("ok"), "I3", f"Passwort setzen: {s} {d}")
    s, d = web.anmelden(einmal)
    pruefe(s == 401, "I3", f"Einmal-Passwort nach dem eigenen: {s} statt 401")
    s, d = web.anmelden(eigen)
    pruefe(s == 200 and d.get("passwort_setzen") is False, "I3", f"Anmeldung mit eigenem Passwort: {s} {d}")
    dateien = im_volume(volume_von("telrise-web", "/data/asterisk"), "ls", "/v").split()
    pruefe("telrise.db" in dateien and "einmal-passwort" not in dateien, "I3",
           f"im Volume config: {dateien} (verlangt: telrise.db da, einmal-passwort weg)")
    schritt("I3", "Anmeldung mit Einmal-Passwort, eigenes gesetzt, Einmal-Passwort danach abgelehnt (401)")
    return eigen


def i2(web):
    web.anschluss_anlegen("21", "Thomas")
    pruefe("21" in web.anschluesse(), "I2", "Anschluss 21 nicht angelegt")
    env_vorher = (ZIEL / ".env").read_bytes()
    compose_vorher = (ZIEL / "docker-compose.yml").read_bytes()
    rc, out = installieren()
    Path("/tmp/install-2.log").write_text(out)
    pruefe(rc == 0, "I2", f"zweiter Lauf Exit {rc}:\n{out[-3000:]}")
    pruefe((ZIEL / ".env").read_bytes() == env_vorher, "I2", ".env verändert")
    pruefe((ZIEL / "docker-compose.yml").read_bytes() == compose_vorher, "I2", "docker-compose.yml verändert")
    pruefe("Einmal-Passwort:" not in out and "eigenen Passwort" in out, "I2",
           "Ausgabe nennt ein Einmal-Passwort statt des eigenen")
    pruefe(warten(web.gesund, 120), "I2", "/healthz nach dem zweiten Lauf")
    pruefe("21" in web.anschluesse(), "I2", "Anschluss 21 nach dem zweiten Lauf weg")
    schritt("I2", "zweiter Lauf Exit 0, .env und Compose-Datei byteweise gleich, Anschluss 21 noch da")


def i4():
    pruefe(agent_bereit(), "I4", "Agent antwortet nicht")
    s, d = agent("PUT", "/module", {"an": ["sprache"]}, frist=600)
    pruefe(s == 200, "I4", f"Modul sprache an: {s} {d}")
    pruefe(warten(lambda: inspect("telrise-sprache", "{{.State.Running}}") == "true", 60), "I4",
           "telrise-sprache läuft nicht")
    pruefe("COMPOSE_PROFILES=sprache" in (ZIEL / ".env").read_text().splitlines(), "I4", "COMPOSE_PROFILES nicht gesetzt")
    s, d = agent("PUT", "/module", {"an": []}, frist=600)
    pruefe(s == 200, "I4", f"Modul sprache aus: {s} {d}")
    pruefe(inspect("telrise-sprache", "{{.State.Status}}") is None, "I4", "telrise-sprache noch vorhanden")
    schritt("I4", "Modul sprache an → Container läuft, aus → Container weg")


def i5(web, eigen):
    quelle(NEU, ALT)
    s, d = agent("POST", "/update", {"version": NEU}, frist=120)
    pruefe(s == 202, "I5", f"Update auf neu: {s} {d}")
    a = auftrag_abwarten(d["auftrag"])
    pruefe(a.get("zustand") == "fertig", "I5", f"Auftrag: {a}")
    pruefe(agent_auf(NEU), "I5", "Agent nicht auf neu erneuert")
    s, st = agent("GET", "/status")
    pruefe(st.get("version") == NEU, "I5", f"Version {st.get('version')} statt neu")
    pruefe(web_version_label() == "neu", "I5", f"telrise nicht aus dem neuen Image (Label {web_version_label()!r})")
    pruefe(warten(web.gesund, 120), "I5", "/healthz nach dem Update")
    s, d = web.anmelden(eigen)
    pruefe(s == 200, "I5", f"Anmeldung nach dem Update: {s} {d}")
    pruefe("21" in web.anschluesse(), "I5", "Anschluss 21 nach dem Update weg")
    s, d = agent("GET", "/sicherungen")
    namen = [x["name"] for x in d.get("sicherungen", [])]
    pruefe(any(n.endswith(f"-{ALT[:7]}.tar.gz") for n in namen), "I5", f"keine Sicherung der alten Version: {namen}")
    pruefe((ZIEL / "version").read_text().split()[0] == NEU, "I5", "Datei version nicht neu")
    # Daten nach dem Update: dürfen nach „Zurück“ (I7) nicht mehr da sein
    web.anschluss_anlegen("22", "Küche")
    schritt("I5", f"Update auf neu ({NEU[:7]}) fertig, Agent erneuert, Anschluss 21 da, Sicherung {namen[-1]}")


def i6(web, eigen):
    config = volume_von("telrise-web", "/data/asterisk")
    aufnahmen = volume_von("telrise-web", "/data/aufnahme")
    pruefe({"21", "22"} <= web.anschluesse(), "I6", "vorher: Anschlüsse 21/22 fehlen")
    pruefe("kaputt-war-hier" not in im_volume(config, "ls", "/v").split(), "I6", "Markierung schon vorher da")
    quelle(KAPUTT, NEU, ALT)
    s, d = agent("POST", "/update", {"version": KAPUTT}, frist=120)
    pruefe(s == 202, "I6", f"Update auf kaputt: {s} {d}")
    a = auftrag_abwarten(d["auftrag"])
    pruefe(a.get("zustand") == "fehler" and f"Zurück auf {NEU[:7]}" in a.get("meldung", ""), "I6",
           f"kein automatisches Zurück: {a}")
    pruefe(not a.get("meldung", "").endswith("meldet sich aber auch dort nicht."), "I6", f"alte Version krank: {a}")
    s, st = agent("GET", "/status")
    pruefe(st.get("version") == NEU, "I6", f"Version {st.get('version')} statt neu")
    pruefe(env().get("IMAGE_TAG") == NEU, "I6", "IMAGE_TAG in .env nicht zurück")
    pruefe((inspect("telrise-web", "{{.Config.Image}}") or "").endswith(":" + NEU), "I6", "telrise nicht auf neu")
    pruefe(warten(web.gesund, 120), "I6", "/healthz nach dem Zurück")
    s, d = web.anmelden(eigen)
    pruefe(s == 200, "I6", f"Anmeldung nach dem Zurück: {s} {d}")
    # Die kaputte Version lief wirklich und hat Anschluss 22 gelöscht (Spur im Volume aufnahmen, nicht gesichert) …
    spur = im_volume(aufnahmen, "cat", "/v/kaputt-lief")
    pruefe("geloescht=1" in spur, "I6", f"kaputte Version hat die Daten nicht geändert: {spur!r}")
    # … und das Zurück hat den Stand der Sicherung wiederhergestellt. Das kaputte Image hat kein tar: Ein Einspielen
    # damit wäre gescheitert, gelungen ist es also mit dem Image der Version neu.
    pruefe({"21", "22"} <= web.anschluesse(), "I6", "Anschlüsse 21/22 nach dem Zurück nicht wieder da")
    pruefe("kaputt-war-hier" not in im_volume(config, "ls", "/v").split(), "I6", "Markierung der kaputten Version noch da")
    schritt("I6", "Update auf kaputt (löschte Anschluss 22) → automatisch zurück auf neu, gesund, 22 wieder da, "
            "Markierung weg, Einspielen ohne das kaputte Image")


def i7(web, eigen):
    s, d = agent("POST", "/zurueck", frist=120)
    pruefe(s == 202, "I7", f"Zurück: {s} {d}")
    a = auftrag_abwarten(d["auftrag"])
    pruefe(a.get("zustand") == "fertig", "I7", f"Auftrag: {a}")
    pruefe(agent_auf(ALT), "I7", "Agent nicht auf alt erneuert")
    s, st = agent("GET", "/status")
    pruefe(st.get("version") == ALT, "I7", f"Version {st.get('version')} statt alt")
    pruefe(not web_version_label(), "I7", "telrise noch aus dem neuen Image")
    pruefe(warten(web.gesund, 120), "I7", "/healthz nach dem Zurück")
    s, d = web.anmelden(eigen)
    pruefe(s == 200, "I7", f"Anmeldung nach dem Zurück: {s} {d}")
    da = web.anschluesse()
    pruefe("21" in da and "22" not in da, "I7", f"Daten nicht von vor dem Update: Anschlüsse {sorted(da)}")
    schritt("I7", f"Zurück auf alt ({ALT[:7]}), Anschluss 21 da, 22 (nach dem Update angelegt) weg")


def i8_server():
    host = env()["HOST_IP"]
    for adresse in (host, "127.0.0.1"):
        try:
            socket.create_connection((adresse, 9095), timeout=3).close()
            raise Gescheitert(f"I8: Agent unter {adresse}:9095 erreichbar")
        except OSError:
            pass
    schritt("I8", f"Agent auf dem Server unter {host}:9095 und 127.0.0.1:9095 nicht erreichbar")


# -- B2: Zugriff, Zertifikat, zweiter Faktor --------------------------------------------------------------------

def in_volume_schreiben(volume, pfad, inhalt):
    """Datei ins Volume (lesbar für alle, telrise läuft als uid 10001)"""
    r = subprocess.run(["docker", "run", "--rm", "-i", "--network", "none", "--user", "0", "-v", f"{volume}:/v",
                        "--entrypoint", "sh", f"{REGISTRY}/example/telrise:{ALT}", "-c",
                        f'cat >"/v/{pfad}" && chmod 0644 "/v/{pfad}"'], input=inhalt, capture_output=True, timeout=120)
    if r.returncode != 0:
        raise Gescheitert(f"{pfad} ins Volume {volume}: {r.stderr.decode(errors='replace')}")


def traefik_datei():
    """Dynamische Datei von Traefik (telrise.yml, JSON), wie telrise sie geschrieben hat"""
    return json.loads(im_volume(volume_von("telrise-traefik", "/data/traefik"), "cat", "/v/dyn/telrise.yml"))


def env_von(container):
    return dict(z.split("=", 1) for z in json.loads(inspect(container, "{{json .Config.Env}}") or "[]") if "=" in z)


def zert(port, sni=None):
    """Zertifikat, das unter HOST_IP:port ausgeliefert wird: {serial, issuer, san} oder None"""
    args = ["openssl", "s_client", "-connect", f"{env()['HOST_IP']}:{port}"] + (["-servername", sni] if sni else [])
    try:
        r = subprocess.run(args, input=b"", capture_output=True, timeout=15)
        x = subprocess.run(["openssl", "x509", "-noout", "-serial", "-issuer", "-ext", "subjectAltName"],
                           input=r.stdout, capture_output=True, timeout=15)
    except subprocess.TimeoutExpired:
        return None
    if x.returncode != 0:
        return None
    text = x.stdout.decode(errors="replace")
    serial = re.search(r"^serial=(\S+)", text, re.M)
    issuer = re.search(r"^issuer=(.*)$", text, re.M)
    return {"serial": serial.group(1) if serial else "", "issuer": issuer.group(1) if issuer else "",
            "san": re.findall(r"DNS:([^,\s]+)", text)}


def von_pebble(z):
    return bool(z) and "Pebble" in z["issuer"] and z["san"] == [NAME]


def i9_vorbereiten(web, eigen):
    """Nur das innere Netz des Servers und localhost gelten als Verwaltungsnetze: Das äußere Testnetz (Prüfer) ist
    öffentlich. Die eigene Adresse (Anfragen des Servers an HOST_IP:8080 kommen mit Absender HOST_IP an, wie über
    einen SSH-Tunnel) steht nicht in der Liste: telrise nimmt sie immer dazu (VPS, Finding 1 der Fix-Welle)."""
    e = env()
    netze = f"{e['NETZ']}.0/24,127.0.0.0/8"
    pruefe(agent_bereit(), "I9", "Agent antwortet nicht")
    s, d = agent("PUT", "/umgebung", {"VERWALTUNG_NETZE": netze}, frist=600)
    pruefe(s == 202 and d.get("auftrag"), "I9", f"VERWALTUNG_NETZE setzen: {s} {d}")
    a = auftrag_abwarten(d["auftrag"])
    pruefe(a["zustand"] == "fertig", "I9", f"Auftrag VERWALTUNG_NETZE: {a}")
    pruefe(env_von("telrise-web").get("VERWALTUNG_NETZE") == netze, "I9", "telrise nicht mit VERWALTUNG_NETZE neu erzeugt")
    pruefe(warten(web.gesund, 120), "I9", "/healthz nach dem Setzen")

    def liste_neu():
        lan = traefik_datei()["http"]["middlewares"]["telrise-lan"]["ipAllowList"]["sourceRange"]
        return f"{e['HOST_IP']}/32" in lan and not any(n.startswith("172.16.") for n in lan)
    pruefe(warten(liste_neu, 60), "I9", "Traefik-Datei ohne die neuen Netze")
    s, d = web.anmelden(eigen)
    pruefe(s == 200, "I9", f"Anmeldung aus dem Server (HOST_IP:8080): {s} {d}")
    with urllib.request.urlopen(web.basis + "/", timeout=20) as a:      # Umleitung auf /login, die Seite selbst
        pruefe(a.status == 200, "I9", f"http://HOST_IP:8080/ aus dem Server: {a.status}")
    # Test-CA für lego (Ablauf I10); telrise liest sie erst beim Ausstellen
    in_volume_schreiben(volume_von("telrise-web", "/data/asterisk"), "pebble-ca.pem",
                        Path("/pebble/ca.pem").read_bytes())
    time.sleep(3)       # Traefik beobachtet die Datei, liest sie aber nicht im selben Augenblick
    schritt("I9", f"vorbereitet: VERWALTUNG_NETZE={netze} (ohne HOST_IP), Traefik-Datei mit HOST_IP/32, aus dem "
            f"Server über HOST_IP:8080 erreichbar (200, Anmeldung)")


def i10(web, eigen):
    pruefe({k: env_von("telrise-web").get(k) for k in TEST_UMGEBUNG} == TEST_UMGEBUNG, "I10",
           f"telrise ohne die Testumgebung für lego: {env_von('telrise-web')}")
    traefik_start = inspect("telrise-traefik", "{{.State.StartedAt}}")
    s, d = web.anmelden(eigen)
    pruefe(s == 200, "I10", f"Anmeldung: {s} {d}")
    s, d = web.ruf("POST", "/api/acme", {"methode": "http", "domains": NAME, "email": "x@example.de", "auto": True})
    pruefe(s == 200 and d.get("ok"), "I10", f"Einstellungen speichern: {s} {d}")
    s, d = web.ruf("POST", "/api/acme/issue", {})
    pruefe(s == 200 and d.get("ok"), "I10", f"Ausstellen: {s} {d}")
    # Nach der Ausstellung setzt telrise über den Agent SIP_GW_NAME: Kamailio und telrise werden neu erzeugt
    if not warten(lambda: env_von("telrise-kamailio").get("SIP_GW_NAME") == NAME
                  and env_von("telrise-kamailio").get("SIP_PUBLIC_DOMAIN") == NAME
                  and env_von("telrise-web").get("SIP_GW_NAME") == NAME
                  and inspect("telrise-kamailio", "{{.State.Running}}") == "true", 400, takt=5):
        try:
            stand = web.ruf("GET", "/api/acme")
        except (OSError, urllib.error.URLError) as x:
            stand = x
        raise Gescheitert(f"I10: SIP_GW_NAME nicht gesetzt (Zertifikat: {stand})")
    pruefe(warten(web.gesund, 180), "I10", "/healthz nach dem Neuerzeugen")
    s, d = web.anmelden(eigen)
    pruefe(s == 200, "I10", f"Anmeldung nach dem Neuerzeugen: {s} {d}")
    s, d = web.ruf("GET", "/api/acme")
    c = d.get("cert") or {}
    pruefe(s == 200 and c.get("names") == [NAME] and "Pebble" in c.get("issuer", ""), "I10", f"Zertifikat in telrise: {d}")
    z443, z5061 = {}, {}
    pruefe(warten(lambda: von_pebble(z443.update(zert(443, NAME) or {}) or z443), 60, takt=2), "I10",
           f"443 liefert nicht das Zertifikat von Pebble: {z443}")
    pruefe(warten(lambda: von_pebble(z5061.update(zert(5061) or {}) or z5061), 90, takt=3), "I10",
           f"Kamailio (5061) liefert nicht das Zertifikat von Pebble: {z5061} (Protokoll: docker logs telrise-kamailio)")
    schritt("I10", f"ausgestellt per HTTP-01: 443 und 5061 mit {z443['issuer']}, Name {NAME}, Seriennummer "
            f"{z443['serial'][:12]}…; Kamailio mit SIP_GW_NAME neu erzeugt")

    # Zweite Ausstellung: kein Neustart, neue Seriennummer auf 443 binnen 30 s, Kamailio per tls.reload
    kamailio_start = inspect("telrise-kamailio", "{{.State.StartedAt}}")
    traefik_start2 = inspect("telrise-traefik", "{{.State.StartedAt}}")
    _, d = web.ruf("GET", "/api/acme")
    zeit_vorher = (d.get("state") or {}).get("time")
    s, d = web.ruf("POST", "/api/acme/issue", {})
    pruefe(s == 200 and d.get("ok"), "I10", f"zweites Ausstellen: {s} {d}")
    stand = {}
    gestartet = []

    def fertig():
        # erst werten, wenn der neue Auftrag zu sehen war (running) oder schon mit neuer Zeit fertig ist; sonst
        # zählte noch der Stand der ersten Ausstellung
        s, d = web.ruf("GET", "/api/acme")
        stand.clear()
        stand.update(d.get("state") or {})
        if stand.get("running") or (stand.get("time") and stand.get("time") != zeit_vorher):
            gestartet.append(1)
        return s == 200 and bool(gestartet) and not stand.get("running")
    pruefe(warten(fertig, 300, takt=2) and stand.get("ok") is True, "I10", f"zweites Ausstellen: {stand}")
    ende = time.monotonic()
    neu443 = {}
    pruefe(warten(lambda: von_pebble(neu443.update(zert(443, NAME) or {}) or neu443)
                  and neu443["serial"] != z443["serial"], 30, takt=1), "I10",
           f"443: keine neue Seriennummer binnen 30 s ({neu443})")
    dauer = time.monotonic() - ende
    neu5061 = {}
    pruefe(warten(lambda: von_pebble(neu5061.update(zert(5061) or {}) or neu5061)
                  and neu5061["serial"] == neu443["serial"], 90, takt=3), "I10",
           f"5061: neues Zertifikat nicht übernommen ({neu5061}, erwartet {neu443['serial']})")
    pruefe(inspect("telrise-traefik", "{{.State.StartedAt}}") == traefik_start2, "I10", "Traefik neu gestartet")
    pruefe(inspect("telrise-kamailio", "{{.State.StartedAt}}") == kamailio_start, "I10", "Kamailio neu gestartet")
    traefik_gleich = inspect("telrise-traefik", "{{.State.StartedAt}}") == traefik_start
    schritt("I10", f"zweite Ausstellung: neue Seriennummer auf 443 nach {dauer:.0f} s, auf 5061 ebenso, ohne Neustart "
            f"von Traefik und Kamailio (Traefik seit vor der ersten Ausstellung {'ohne' if traefik_gleich else 'mit'} Neustart)")


def i11_vorbereiten(web, eigen):
    s, d = web.anmelden(eigen)
    pruefe(s == 200, "I11", f"Anmeldung: {s} {d}")
    s, d = web.ruf("GET", "/api/zugriff")
    pruefe(s == 200 and d.get("zertifikat") is True, "I11", f"Zertifikat aus I10 nicht erkannt: {s} {d}")
    s, d = web.ruf("PUT", "/api/zugriff", {"extern": True, "passwort": eigen})
    pruefe(s == 400 and "zweiten Faktor" in d.get("error", ""), "I11", f"extern ohne Faktor: {s} {d} statt 400")
    s, d = web.ruf("POST", "/api/zugriff/totp/start", {})
    pruefe(s == 200 and d.get("geheimnis") and d.get("otpauth", "").startswith("otpauth://totp/"), "I11",
           f"Einrichten: {s} {d}")
    geheim = d["geheimnis"]
    sys.path.insert(0, "/test")
    from pruefer import totp
    schritt_ = int(time.time()) // 30
    s, d = web.ruf("POST", "/api/zugriff/totp/bestaetigen", {"code": totp(geheim, schritt_)})
    pruefe(s == 200 and d.get("ok"), "I11", f"Bestätigen: {s} {d}")
    s, d = web.ruf("PUT", "/api/zugriff", {"extern": True, "passwort": eigen})
    pruefe(s == 200 and d.get("extern") is True, "I11", f"extern an: {s} {d}")

    def offen():
        r = traefik_datei()["http"]["routers"]["telrise-tls"]["middlewares"]
        return "telrise-lan" not in r
    pruefe(warten(offen, 60), "I11", "Traefik-Datei sperrt die Verwaltung noch")
    time.sleep(3)
    ZUSTAND.write_text(json.dumps({"passwort": eigen, "totp": geheim, "schritt": schritt_}))
    schritt("I11", "vorbereitet: zweiter Faktor eingerichtet (Code im Test berechnet), Verwaltung von außen an, "
            "Traefik-Datei ohne Sperrliste")


# -- B3: Einrichtungsassistent ----------------------------------------------------------------------------------

SETUP_ZEILEN = ["einrichtung", "cert", "dns", "ports", "leitung", "notruf", "push", "smtp", "agent", "platz"]
# mit Schlüssel für den zentralen Push-Dienst (I13) kommt dessen Zeile nach "push" dazu
SETUP_ZEILEN_ZENTRALE = SETUP_ZEILEN[:SETUP_ZEILEN.index("push") + 1] + ["push_zentrale"] + \
    SETUP_ZEILEN[SETUP_ZEILEN.index("push") + 1:]


def i12(web, eigen):
    sys.path.insert(0, "/anlage")
    from sipclient import Phone

    s, d = web.anmelden(eigen)
    pruefe(s == 200, "I12", f"Anmeldung: {s} {d}")
    s, d = web.ruf("GET", "/", umleiten=False)
    pruefe(s == 302 and d.get("location", "").endswith("/einrichtung"), "I12", f"GET / vor der Einrichtung: {s} {d}")
    s, d = web.ruf("GET", "/api/einrichtung")
    pruefe(s == 200 and d.get("installation") is True and d["stand"]["abgeschlossen"] is False, "I12",
           f"Stand am Anfang: {s} {d}")
    erf = {x["id"]: x["erfuellt"] for x in d["schritte"]}
    pruefe(erf.get("name") is True, "I12", f"Schritt name nicht erfüllt trotz Zertifikat aus I10: {d['schritte']}")
    schritt("I12", "GET / → 302 auf /einrichtung, Assistent offen, Name erfüllt (Zertifikat aus I10)")

    s, d = web.ruf("GET", "/api/setup")
    zeilen = {z["id"]: z for z in d.get("rows", [])}
    pruefe(s == 200 and [z["id"] for z in d.get("rows", [])] == SETUP_ZEILEN, "I12", f"/api/setup: {s} {list(zeilen)}")
    pruefe(zeilen["agent"]["state"] == "ok", "I12", f"Zeile agent: {zeilen['agent']}")
    pruefe(zeilen["platz"]["state"] in ("ok", "warn"), "I12", f"Zeile platz: {zeilen['platz']}")
    pruefe(zeilen["ports"]["state"] == "off", "I12", f"Zeile ports: {zeilen['ports']}")
    schritt("I12", f"/api/setup: {len(zeilen)} Zeilen, Agent ok, Platz {zeilen['platz']['state']}, Ports aus")

    def setzen(schritt_, zustand, wahl=None):
        s, d = web.ruf("PUT", f"/api/einrichtung/schritt/{schritt_}",
                       {"zustand": zustand, **({"wahl": wahl} if wahl else {})})
        pruefe(s == 200 and d["stand"]["schritte"][schritt_] == zustand, "I12", f"Schritt {schritt_}: {s} {d}")
        return d["stand"]

    setzen("name", "erledigt")
    st = setzen("anbindung", "erledigt", "intern")
    pruefe(st["anbindung"] == "intern", "I12", f"Anbindung: {st}")
    pruefe("21" in web.anschluesse(), "I12", "Anschluss 21 (aus I2) fehlt")
    s, d = web.ruf("PUT", "/api/users/test@example.de", {"numbers": ["21"]})
    pruefe(s == 200 and d.get("ok"), "I12", f"Benutzer anlegen: {s} {d}")
    setzen("nummern", "erledigt")
    for an in (False, True):
        s, d = web.ruf("PUT", "/api/module/voicemail", {"an": an})
        pruefe(s == 200 and d.get("ok"), "I12", f"Modul voicemail {'an' if an else 'aus'}: {s} {d}")
    setzen("module", "erledigt")
    st = setzen("push", "uebersprungen")
    pruefe(not st["abgeschlossen"], "I12", "abgeschlossen vor dem Testanruf")
    schritt("I12", "Schritte name, anbindung (intern), nummern (Benutzer mit 21), module (voicemail aus und an), "
            "push übersprungen")

    s, d = web.ruf("POST", "/api/phoneapp/mobiles", {"name": "EINapp", "dn": "21", "art": "app"})
    pruefe(s == 200, "I12", f"App EINapp anlegen: {s} {d}")
    s, d = web.ruf("POST", "/api/phoneapp/mobiles/EINapp/onboarding", {})
    pruefe(s == 200 and "<svg" in (d.get("svg") or ""), "I12", f"QR-Code für EINapp: {s} {str(d)[:300]}")
    s, d = web.ruf("POST", "/api/phoneapp/mobiles", {"name": "EINtest", "dn": "21", "art": "telefon"})
    pruefe(s == 200, "I12", f"Telefon EINtest anlegen: {s} {d}")
    s, z = web.ruf("GET", "/api/phoneapp/mobiles/EINtest/zugang")
    pruefe(s == 200 and z.get("password") and z.get("number") == "21", "I12", f"Zugang EINtest: {s}")
    s, d = web.ruf("POST", "/api/einrichtung/testanruf", {"geraet": "EINtest"})
    pruefe(s == 200 and d.get("nummer") == "*43", "I12", f"Testanruf vorbereiten: {s} {d}")
    schritt("I12", "App EINapp mit QR-Code, Telefon EINtest mit Zugang, Testanruf vorbereitet (*43)")

    host = env()["HOST_IP"]
    tel = Phone("EINtest", "21", z["password"], (host, 5062), z.get("domain") or env().get("SIP_DOMAIN", ""), host, 0, 0x11)
    try:
        # Kamailio liest neue Kennwörter nur alle 20 s ein (kamailio/entrypoint.sh): bis dahin 401, wie ein Telefon
        # gleich nach dem Eintragen der Zugangsdaten
        status = []
        pruefe(warten(lambda: status.append(tel.register()) or status[-1] == 200, 45, takt=3), "I12",
               f"EINtest nicht angemeldet ({status})")

        def angemeldet():
            s, d = web.ruf("GET", "/api/sharedline")
            return s == 200 and any(a.get("name") == "EINtest" and a.get("state") == "angemeldet" for a in d.get("apps", []))
        pruefe(warten(angemeldet, 30, takt=1), "I12", f"EINtest in /api/sharedline nicht angemeldet: {web.ruf('GET', '/api/sharedline')}")
        gespraech = tel.call("*43")
        pruefe(gespraech.wait_state("up", 5), "I12", f"*43: {gespraech.state}, Status {gespraech.status}")
        gehoert = gespraech.hears()
        pruefe(gehoert == {0x11}, "I12", f"EINtest hört {sorted(gehoert)} statt sich selbst (Echo)")
        stand = {}

        def echo():
            s, d = web.ruf("GET", "/api/einrichtung/testanruf")
            stand.update(d)
            return s == 200 and d.get("geraet") == "EINtest" and d.get("echo") is not None
        pruefe(warten(echo, 5, takt=0.5), "I12", f"Echotest nicht erkannt: {stand}")
        gespraech.hangup()
    finally:
        tel.close()
    s, d = web.ruf("GET", "/api/einrichtung")
    pruefe(s == 200 and d["stand"]["abgeschlossen"] is True and d["stand"]["schritte"]["testanruf"] == "erledigt", "I12",
           f"nach dem Echotest: {s} {d.get('stand')}")
    s, d = web.ruf("GET", "/", umleiten=False)
    pruefe(s == 200, "I12", f"GET / nach der Einrichtung: {s} {d}")
    schritt("I12", "EINtest angemeldet, *43 verbunden, hört sich selbst, Echotest erkannt, Assistent abgeschlossen, "
            "GET / → 200")


# -- B4: zentraler Push-Dienst ----------------------------------------------------------------------------------

ZENTRALE = os.environ.get("ZENTRALE", "")
APNS_ATTRAPPE = os.environ.get("APNS_ATTRAPPE", "")
ANRUFER = "Jörg"
ANRUFER_URI = "sip:+4969123456789@anlage.test"


def env_setzen(schluessel, wert):
    """Eine Zeile in .env setzen (von Hand wie ein Betreiber)"""
    zeilen = [z for z in (ZIEL / ".env").read_text().splitlines() if not z.startswith(schluessel + "=")]
    (ZIEL / ".env").write_text("\n".join(zeilen + [f"{schluessel}={wert}"]) + "\n")


def compose(*args):
    return befehl(["docker", "compose", "-p", "telrise", "--project-directory", str(ZIEL), "-f",
                   str(ZIEL / "docker-compose.yml"), *args], frist=600)


def setup_zeilen(web):
    s, d = web.ruf("GET", "/api/setup")
    return s, [z["id"] for z in d.get("rows", [])], {z["id"]: z for z in d.get("rows", [])}


# Gerätebindung: Die Test-App schickt wie eine echte bei jedem Abruf ihr Geheimnis mit; der erste Abruf bindet das Gerät
APP_GEHEIM = "installationstest-" + "g" * 26


def https_client(pfad, app_schluessel):
    """GET über Traefik (443) mit dem Namen aus I10 (SNI und Host), wie die App von unterwegs: (Status, JSON)"""
    kontext = ssl.create_default_context()
    kontext.check_hostname = False
    kontext.verify_mode = ssl.CERT_NONE         # Zertifikat von Pebble, geprüft in I10
    verbindung = http.client.HTTPSConnection(NAME, 443, timeout=20, context=kontext)
    verbindung.sock = kontext.wrap_socket(socket.create_connection((env()["HOST_IP"], 443), timeout=20),
                                          server_hostname=NAME)
    try:
        verbindung.request("GET", pfad, headers={"Authorization": f"Bearer {app_schluessel}", "X-Telrise-Geheim": APP_GEHEIM})
        a = verbindung.getresponse()
        return a.status, _json(a.read())
    finally:
        verbindung.close()


def push_wie_kamailio(token, call_id, instanz):
    """GET 127.0.0.1:8092/push im Relay wie Kamailio (route PUSH mit WITH_ASTERISK, App mit telrise-enc=1):
    (Status, JSON)"""
    q = urllib.parse.urlencode({
        "pn-prid": f"{token}:voip", "app-id": "org.telrise.softphone.voip", "pn-provider": "apns",
        "call-id": call_id, "from-uri": ANRUFER_URI, "from-name-hex": f'"{ANRUFER}"'.encode().hex(),
        "uid": f"<urn:uuid:{instanz}>", "video": "0", "enc": "1"})
    skript = ("import sys, urllib.request, urllib.error\n"
              "try:\n"
              "    a = urllib.request.urlopen('http://127.0.0.1:8092/push?' + sys.argv[1], timeout=15)\n"
              "    print(a.status, a.read().decode())\n"
              "except urllib.error.HTTPError as e:\n"
              "    print(e.code, e.read().decode())\n")
    rc, out = befehl(["docker", "exec", "telrise-relay", "python3", "-c", skript, q], frist=60)
    if rc != 0:
        raise Gescheitert(f"I13: Push im Relay nicht abgesetzt: {out}")
    status, _, text = out.strip().splitlines()[-1].partition(" ")
    return int(status), _json(text.encode())


def attrappe():
    with urllib.request.urlopen(APNS_ATTRAPPE + "/empfangen", timeout=10) as a:
        return json.loads(a.read())


def entschluesseln(schluessel_b64, call_id, enc):
    """AES-256-GCM wie die App (CryptoKit SealedBox.combined), mit cryptography im Image des Relays, unabhängig von
    pushenc.py. Schlüssel, AAD und enc per stdin."""
    skript = ("import base64, json, sys\n"
              "from cryptography.hazmat.primitives.ciphers.aead import AESGCM\n"
              "e = json.load(sys.stdin)\n"
              "roh = base64.b64decode(e['enc'])\n"
              "klar = AESGCM(base64.b64decode(e['key'])).decrypt(roh[:12], roh[12:], e['aad'].encode())\n"
              "print(klar.decode())\n")
    r = subprocess.run(["docker", "exec", "-i", "telrise-relay", "python3", "-c", skript],
                       input=json.dumps({"key": schluessel_b64, "aad": call_id, "enc": enc}),
                       capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        raise Gescheitert(f"I13: enc lässt sich mit push_key nicht entschlüsseln: {r.stderr[-500:]}")
    return json.loads(r.stdout.strip().splitlines()[-1])


def i13(web, eigen, schluessel):
    pruefe(bool(ZENTRALE and APNS_ATTRAPPE), "I13", "ZENTRALE oder APNS_ATTRAPPE fehlt in der Umgebung")
    pruefe(re.fullmatch(r"cpz1\.[0-9a-f]{8}\.[A-Za-z0-9_-]{43}", schluessel) is not None, "I13",
           "kein Schlüssel der Zentrale auf stdin")
    env_setzen("PUSH_ZENTRALE_URL", ZENTRALE)
    rc, out = compose("up", "-d", "--no-deps", "relay", "web")
    pruefe(rc == 0, "I13", f"up -d relay web: {out[-2000:]}")
    for c in ("telrise-relay", "telrise-web"):
        pruefe(env_von(c).get("PUSH_ZENTRALE_URL") == ZENTRALE, "I13", f"{c} ohne PUSH_ZENTRALE_URL={ZENTRALE}")
    pruefe(warten(web.gesund, 180), "I13", "/healthz nach dem Neuerzeugen")
    s, d = web.anmelden(eigen)
    pruefe(s == 200, "I13", f"Anmeldung: {s} {d}")
    s, d = web.ruf("PUT", "/api/push-zentrale", {"schluessel": schluessel})
    pruefe(s == 200 and d.get("gesetzt") is True and d.get("name") == "I13" and schluessel not in json.dumps(d),
           "I13", f"Schlüssel eintragen: {s} {d}")
    stand = {}

    def zeilen_ok():
        s, ids, z = setup_zeilen(web)
        stand.update(status=s, ids=ids, push=z.get("push"), push_zentrale=z.get("push_zentrale"))
        return (s == 200 and ids == SETUP_ZEILEN_ZENTRALE and z["push"]["state"] == "ok"
                and z["push_zentrale"]["state"] == "ok")
    pruefe(warten(zeilen_ok, 10, takt=1), "I13", f"/api/setup mit Schlüssel: {stand}")
    schritt("I13", f"PUSH_ZENTRALE_URL={ZENTRALE} in .env, Schlüssel eingetragen (Name I13), /api/setup: "
            f"{len(stand['ids'])} Zeilen, push und push_zentrale ok")

    # Ports von außen: die Wache lässt sie beim nächsten Durchlauf (alle 30 s) von der Zentrale prüfen
    ports = {}

    def geprueft():
        ports.update(setup_zeilen(web)[2].get("ports") or {})
        return ports.get("state") in ("ok", "warn")
    pruefe(warten(geprueft, 45, takt=3), "I13", f"Zeile ports nicht geprüft: {ports}")
    pruefe(ports["state"] == "ok", "I13", f"Zeile ports: {ports}")
    schritt("I13", f"Ports von außen über die Zentrale: {ports['detail']}")

    # Push-Schlüssel der App: nur über TLS (Traefik, https) und mit Instanz
    s, d = web.ruf("POST", "/api/phoneapp/geheimnisse", {})
    pruefe(s == 200 and d.get("token"), "I13", f"App-Schlüssel: {s}")
    app_schluessel = d["token"]
    instanz = str(uuid.uuid4())
    s, info = https_client(f"/client/v1/info?ext=21&device=EINapp&instance={instanz}&tls=1", app_schluessel)
    pruefe(s == 200 and info.get("push_key"), "I13", f"/client/v1/info über {NAME}: {s} {sorted(info)}")
    push_key = info["push_key"]
    pruefe(len(base64.b64decode(push_key)) == 32
           and info.get("push_key_id") == hashlib.sha256(base64.b64decode(push_key)).hexdigest()[:8], "I13",
           f"push_key/push_key_id passen nicht: {info.get('push_key_id')}")
    r = urllib.request.Request(f"{web.basis}/client/v1/info?ext=21&device=EINapp&instance={instanz}&tls=1",
                               headers={"Authorization": f"Bearer {app_schluessel}", "X-Telrise-Geheim": APP_GEHEIM})
    with urllib.request.urlopen(r, timeout=20) as a:
        s, ohne = a.status, _json(a.read())
    pruefe(s == 200 and "push_key" not in ohne and ohne.get("push_key_id") == info["push_key_id"], "I13",
           f"über HTTP (WEB_PORT): {s} {sorted(ohne)} (erwartet: push_key_id, kein push_key)")
    schritt("I13", f"push_key über https://{NAME}/client/v1/info (32 Byte, ID {info['push_key_id']}), über HTTP nicht")

    # Anruf: Kamailio fragt den Relay, der verschlüsselt und an die Zentrale weiterreicht, die an „APNs“
    token = secrets.token_hex(32)
    call_id = f"i13-{secrets.token_hex(8)}@anlage.test"
    vorher = len(attrappe())
    stand = {}

    def push_zugestellt():
        # geraete.json schreibt telrise beim Abruf von /client/v1/info; der Relay liest sie bei neuer mtime
        stand["antwort"] = push_wie_kamailio(token, call_id, instanz)
        return stand["antwort"] == (200, {"delivered": "zentrale"})
    pruefe(warten(push_zugestellt, 15, takt=3), "I13", f"Push über die Zentrale: {stand.get('antwort')}")
    neu = [x for x in attrappe()[vorher:] if x["token"] == token]
    pruefe(len(neu) == 1, "I13", f"Attrappe: {len(neu)} Pushes an den Token statt 1")
    p = neu[0]
    pruefe(p["kopf"]["apns-push-type"] == "voip" and p["kopf"]["apns-topic"] == "org.telrise.softphone.voip"
           and p["jwt"], "I13", f"Kopfzeilen bei APNs: {p['kopf']}, JWT {p['jwt']}")
    roh = p["koerper"]
    for spur in (ANRUFER, json.dumps(ANRUFER)[1:-1], ANRUFER.encode().hex(), ANRUFER_URI, "4969123456789"):
        pruefe(spur not in roh, "I13", f"Klartext des Anrufers ({spur!r}) im Push an APNs: {roh[:400]}")
    k = json.loads(roh)
    pruefe(k.get("enc") and k.get("display-name") == "" and k.get("from-uri") == ""
           and k["aps"]["loc-args"] == [""] and k["aps"]["call-id"] == call_id
           and k["aps"]["uuid"] == f"<urn:uuid:{instanz}>", "I13", f"Push an APNs: {roh[:400]}")
    klar = entschluesseln(push_key, call_id, k["enc"])
    pruefe(klar == {"display-name": ANRUFER, "from-uri": ANRUFER_URI}, "I13", f"entschlüsselt: {klar}")
    ZUSTAND.write_text(json.dumps({**json.loads(ZUSTAND.read_text()),
                                   "i13": {"token": token, "instanz": instanz, "pushes": len(attrappe())}}))
    schritt("I13", f"Push wie Kamailio → Relay → Zentrale → Attrappe: delivered=zentrale, ein VoIP-Push, Name und "
            f"Nummer nur in enc, entschlüsselt mit push_key: {klar['display-name']}")


def i13_gesperrt(web, eigen):
    z = json.loads(ZUSTAND.read_text())["i13"]
    status, d = push_wie_kamailio(z["token"], f"i13-{secrets.token_hex(8)}@anlage.test", z["instanz"])
    pruefe(status == 502 and d.get("error") == "zentrale" and d.get("status") == 401, "I13",
           f"Push nach dem Sperren: {status} {d} statt 502 (Zentrale 401)")
    pruefe(len(attrappe()) == z["pushes"], "I13", "Attrappe hat nach dem Sperren noch einen Push bekommen")
    schritt("I13", f"Installation gesperrt: nächster Push {status} (Zentrale {d.get('status')}), nichts bei APNs")

    # Die Wache prüft nach /health auch den Schlüssel (GET /v1/ich): nach dem Neustart meldet sie ihn als gesperrt
    start = inspect("telrise-web", "{{.State.StartedAt}}")
    rc, out = befehl(["docker", "restart", "telrise-web"], frist=120)
    pruefe(rc == 0 and inspect("telrise-web", "{{.State.StartedAt}}") != start, "I13", f"Neustart telrise: {out}")
    pruefe(warten(web.gesund, 180), "I13", "/healthz nach dem Neustart")
    s, d = web.anmelden(eigen)
    pruefe(s == 200, "I13", f"Anmeldung nach dem Neustart: {s} {d}")
    stand = {}

    def geprueft():
        s, d = web.ruf("GET", "/api/push-zentrale")
        stand.update(d.get("zustand") or {})
        return s == 200 and d.get("gesetzt") is True and stand.get("ok") is not None
    pruefe(warten(geprueft, 60, takt=2), "I13", f"Wache prüft nach dem Neustart nicht: {stand}")
    pruefe(stand.get("ok") is False and stand.get("fehler") == "Schlüssel ungültig oder gesperrt", "I13",
           f"Wache meldet den gesperrten Schlüssel nicht: {stand}")
    s, ids, zeilen = setup_zeilen(web)
    pruefe(s == 200 and ids == SETUP_ZEILEN_ZENTRALE and zeilen["push_zentrale"]["state"] == "warn"
           and "Schlüssel ungültig oder gesperrt" in zeilen["push_zentrale"]["detail"]
           and zeilen["push"]["state"] == "ok", "I13",
           f"/api/setup nach dem Sperren: {ids} push={zeilen.get('push')} push_zentrale={zeilen.get('push_zentrale')}")
    schritt("I13", "nach dem Sperren meldet die Wache den Schlüssel als gesperrt (Zeile push_zentrale WARN, "
            "nach 600 s BAD)")


def i14(web, eigen):
    """Einstellungen der Installation über die Oberfläche (/api/umgebung → Agent PUT /umgebung)."""
    s, d = web.anmelden(eigen)
    pruefe(s == 200, "I14", f"Anmeldung: {s} {d}")
    s, d = web.ruf("GET", "/api/umgebung")
    pruefe(s == 200 and d["werte"].get("HOST_IP") == env()["HOST_IP"] and "SMTP_PASSWORD" not in d["werte"]
           and "SIP_GW_NAME" in d.get("nur_anzeige", []), "I14", f"GET /api/umgebung: {s} {d}")
    schritt("I14", "GET /api/umgebung: Werte aus .env, Kennwort nicht dabei, Gateway-Namen nur Anzeige")

    # Mail und öffentliche Adresse: Rückfrage (Asterisk startet neu), dann Auftrag; Werte in .env und Containern
    kennwort = "i14-" + secrets.token_hex(6)
    werte = {"SMTP_HOST": "mail.i14.test", "SMTP_PORT": "465", "SMTP_USER": "anlage", "SMTP_PASSWORD": kennwort,
             "TELRISE_PUBLIC_URL": "https://anlage.i14.test/"}
    s, d = web.ruf("PUT", "/api/umgebung", {"werte": werte})
    pruefe(s == 409 and any("Gespräche" in t for t in d.get("bestaetigen", [])), "I14", f"ohne Bestätigung: {s} {d}")
    s, d = web.ruf("PUT", "/api/umgebung", {"werte": werte, "bestaetigt": True})
    pruefe(s == 202 and d.get("auftrag"), "I14", f"mit Bestätigung: {s} {d}")
    a = auftrag_abwarten(d["auftrag"])
    pruefe(a["zustand"] == "fertig", "I14", f"Auftrag: {a}")
    e = env()
    pruefe(e.get("SMTP_HOST") == "mail.i14.test" and e.get("SMTP_PASSWORD") == kennwort
           and e.get("TELRISE_PUBLIC_URL") == "https://anlage.i14.test", "I14", "Werte nicht in .env")
    web_env = env_von("telrise-web")
    pruefe(web_env.get("VM_SMTP_HOST") == "mail.i14.test" and web_env.get("TELRISE_PUBLIC_URL") == "https://anlage.i14.test",
           "I14", f"telrise hat die Werte nicht: {web_env.get('VM_SMTP_HOST')} {web_env.get('TELRISE_PUBLIC_URL')}")
    pruefe(env_von("telrise-asterisk").get("SMTP_HOST") == "mail.i14.test", "I14", "Asterisk hat SMTP_HOST nicht")
    pruefe(kennwort not in (ZIEL / "agent" / "auftraege.json").read_text(), "I14", "Kennwort in auftraege.json")
    pruefe(warten(web.gesund, 120), "I14", "/healthz nach dem Auftrag")
    s, d = web.anmelden(eigen)
    s, d = web.ruf("GET", "/api/umgebung")
    pruefe(s == 200 and d["gesetzt"].get("SMTP_PASSWORD") is True and kennwort not in json.dumps(d), "I14",
           f"Kennwort nach dem Auftrag: {s} {d.get('gesetzt')}")
    s, d = web.ruf("PUT", "/api/umgebung", {"werte": {**werte, "SMTP_PASSWORD": ""}, "bestaetigt": True})
    pruefe(s == 200 and d.get("geaendert") == [], "I14", f"unverändert mit leerem Kennwortfeld: {s} {d}")
    pruefe(env().get("SMTP_PASSWORD") == kennwort, "I14", "leeres Kennwortfeld hat das Kennwort gelöscht")
    schritt("I14", "Mail und TELRISE_PUBLIC_URL über die Oberfläche gesetzt (Rückfrage, Auftrag, .env, Container), "
            "Kennwort nie in Antworten oder auftraege.json; leeres Feld ändert nichts")

    # Belegter Port: compose up scheitert, der Agent nimmt die Änderung zurück, telrise läuft unter dem alten Port
    belegt = subprocess.Popen(["python3", "-c", "import socket, time; s = socket.socket(); "
                               "s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1); "
                               f"s.bind(('{env()['HOST_IP']}', 8090)); s.listen(); time.sleep(600)"])
    try:
        time.sleep(1)
        vorher = (ZIEL / ".env").read_bytes()
        s, d = web.ruf("PUT", "/api/umgebung", {"werte": {"WEB_PORT": "8090"}, "bestaetigt": True})
        pruefe(s == 202 and d.get("neue_adresse", "").endswith(":8090/"), "I14", f"WEB_PORT 8090: {s} {d}")
        a = auftrag_abwarten(d["auftrag"])
        pruefe(a["zustand"] == "fehler" and "zurückgenommen" in (a.get("meldung") or ""), "I14",
               f"Auftrag mit belegtem Port: {a}")
        pruefe((ZIEL / ".env").read_bytes() == vorher, "I14", ".env nach dem Zurücknehmen nicht wie vorher")
        pruefe(warten(web.gesund, 180), "I14", "telrise unter dem alten Port nicht gesund")
    finally:
        belegt.kill()
    schritt("I14", f"WEB_PORT auf belegten Port 8090: Auftrag scheitert ({a.get('meldung')}), .env wie vorher, "
            "telrise unter dem alten Port gesund")


# -- T2: Standort-Proxy -----------------------------------------------------------------------------------------

STANDORT_NAME = "Außenstelle"
STANDORT_TELEFONE = {"ZT31": "31", "ST41": "41", "ST42": "42"}
STANDORT_LAN = "172.28.251.2"       # LAN-Adresse des Standort-Proxys (telriseinst-standort im Netz telriseinst-lan)


def zustand_i15(**neu):
    z = json.loads(ZUSTAND.read_text())
    z["i15"] = {**z.get("i15", {}), **neu}
    ZUSTAND.write_text(json.dumps(z))
    return z["i15"]


def standort_zeile(web, sid):
    s, d = web.ruf("GET", "/api/anlage/standorte/status")
    if s != 200:
        raise Gescheitert(f"I15: GET /api/anlage/standorte/status: {s} {d}")
    return next((x for x in d.get("standorte", []) if x.get("id") == sid), None)


def peers_conf():
    rc, out = befehl(["docker", "exec", "telrise-wg", "cat", "/data/push/wg/peers.conf"])
    return out if rc == 0 else ""


def i15(web, eigen):
    """Zentrale: Standort, Anschlüsse und Telefone anlegen, Kopplungscode holen (schaltet STANDORTE ein)"""
    s, d = web.anmelden(eigen)
    pruefe(s == 200, "I15", f"Anmeldung: {s} {d}")
    s, d = web.ruf("PUT", "/api/anlage/standort/neu", {"name": STANDORT_NAME, "vorwahl": "6181", "notruf_leitung": None})
    pruefe(s == 200 and d.get("id"), "I15", f"Standort anlegen: {s} {d}")
    sid = d["id"]
    web.anschluss_anlegen("31", "Zentrale")
    for nr in ("41", "42"):
        s, d = web.ruf("PUT", f"/api/anlage/anschluss/{nr}", {"neu": True, "name": f"Außen {nr}", "standort": sid})
        pruefe(s == 200, "I15", f"Anschluss {nr} anlegen: {s} {d}")
    geraete = {}
    for name, nr in STANDORT_TELEFONE.items():
        s, d = web.ruf("POST", "/api/phoneapp/mobiles", {"name": name, "dn": nr, "art": "telefon"})
        pruefe(s == 200, "I15", f"Telefon {name} anlegen: {s} {d}")
        s, z = web.ruf("GET", f"/api/phoneapp/mobiles/{name}/zugang")
        pruefe(s == 200 and z.get("password") and z.get("number") == nr, "I15", f"Zugang {name}: {s}")
        geraete[name] = [nr, z["password"]]
        domain = z.get("domain") or env().get("SIP_DOMAIN", "")
    schritt("I15", f"Standort {STANDORT_NAME} ({sid}) ohne Notrufleitung, Anschlüsse 31 (Zentrale), 41 und 42 "
            f"(Außenstelle), Telefone {', '.join(STANDORT_TELEFONE)} mit Zugang")

    pruefe(env().get("STANDORTE", "") != "1", "I15", "STANDORTE schon vor der ersten Kopplung an")
    s, d = web.ruf("POST", f"/api/anlage/standort/{sid}/kopplung", {})
    pruefe(s == 409 and d.get("bestaetigen"), "I15", f"Kopplung ohne Bestätigung: {s} {d} statt 409 bestaetigen")
    s, d = web.ruf("POST", f"/api/anlage/standort/{sid}/kopplung", {"bestaetigt": True})
    pruefe(s == 200 and d.get("code") and d.get("auftrag"), "I15", f"Kopplung mit Bestätigung: {s} {d}")
    code, befehl_ = d["code"], d["befehl"]
    pruefe(f"--standort {code} --zentrale https://{NAME}" in befehl_ and befehl_.startswith("curl -fsSL https://"),
           "I15", f"Befehl: {befehl_}")
    a = auftrag_abwarten(d["auftrag"])
    pruefe(a["zustand"] == "fertig", "I15", f"Auftrag STANDORTE=1: {a}")
    pruefe(env().get("STANDORTE") == "1", "I15", ".env ohne STANDORTE=1")
    pruefe(warten(lambda: inspect("telrise-wg", "{{.State.Running}}") == "true", 60), "I15",
           f"telrise-wg läuft nicht: {inspect('telrise-wg', '{{.State.Status}}')}")
    zustand_i15(sid=sid, code=code, telefone={"domain": domain, "zentrale": env()["HOST_IP"], "proxy": STANDORT_LAN,
                                              "geraete": geraete})
    schritt("I15", f"Kopplung: erst 409 (Rückfrage STANDORTE), dann Code und Befehl mit --zentrale https://{NAME}; "
            "Auftrag fertig, STANDORTE=1 in .env, telrise-wg läuft")


def i15_status(web, eigen):
    """Nach install.sh --standort: Tunnel und Abruf gesund, kein Notruf (Statusseite WARN)"""
    sid = json.loads(ZUSTAND.read_text())["i15"]["sid"]
    s, d = web.anmelden(eigen)
    pruefe(s == 200, "I15", f"Anmeldung: {s} {d}")
    stand = {}

    def gesund():
        stand.update(standort_zeile(web, sid) or {})
        return stand.get("tunnel") == "ok" and stand.get("abruf") == "ok"
    pruefe(warten(gesund, 180, takt=5), "I15", f"Standort nicht gesund binnen 180 s: {stand}")
    pruefe(stand.get("notruf") is False, "I15", f"notruf: {stand}")
    s, ids, zeilen = setup_zeilen(web)
    z = zeilen.get(f"standort_{sid}") or {}
    pruefe(s == 200 and z.get("state") == "warn" and "kein Notruf" in z.get("detail", ""), "I15",
           f"/api/setup Zeile standort_{sid}: {z} ({ids})")
    schritt("I15", f"Zentrale: Tunnel ok (Handshake vor {stand['handshake']:.0f} s), Abruf ok, kein Notruf; "
            f"/api/setup standort_{sid} WARN: {z['detail']}")


def i15_nach(web, eigen):
    """Nach den Telefonen: zwei Geräte über den Proxy angemeldet"""
    sid = json.loads(ZUSTAND.read_text())["i15"]["sid"]
    s, d = web.anmelden(eigen)
    pruefe(s == 200, "I15", f"Anmeldung: {s} {d}")
    stand = {}
    pruefe(warten(lambda: stand.update(standort_zeile(web, sid) or {}) or stand.get("geraete") == 2, 30), "I15",
           f"Geräte über den Proxy: {stand}")
    schritt("I15", f"Zentrale zählt {stand['geraete']} Geräte über den Proxy (ST41, ST42)")


def i15_entkoppeln(web, eigen):
    """Entkoppeln: Peer weg (peers.conf, wg der Zentrale); danach neuer Code für denselben Standort"""
    sid = json.loads(ZUSTAND.read_text())["i15"]["sid"]
    s, d = web.anmelden(eigen)
    pruefe(s == 200, "I15", f"Anmeldung: {s} {d}")
    m = re.search(rf"# Standort {sid}\nPublicKey = (\S+)", peers_conf())
    pruefe(m is not None, "I15", f"peers.conf ohne Standort {sid}: {peers_conf()!r}")
    pub = m.group(1)
    s, d = web.ruf("DELETE", f"/api/anlage/standort/{sid}/proxy")
    pruefe(s == 200 and d.get("ok"), "I15", f"Entkoppeln: {s} {d}")
    pruefe(warten(lambda: pub not in peers_conf(), 10, takt=1), "I15", "peers.conf enthält den Schlüssel noch")
    pruefe(warten(lambda: pub not in befehl(["docker", "exec", "telrise-wg", "wg", "show", "telrise-wg", "peers"])[1],
                  60), "I15", "wg der Zentrale kennt den Peer noch")
    schritt("I15", "entkoppelt: Schlüssel weder in peers.conf noch in wg der Zentrale")
    s, d = web.ruf("POST", f"/api/anlage/standort/{sid}/kopplung", {})
    pruefe(s == 200 and d.get("code") and not d.get("auftrag"), "I15",
           f"neuer Code (STANDORTE schon an, ohne Rückfrage): {s} {d}")
    zustand_i15(code2=d["code"])


# -- Standort-Proxy „Zentrale verbindet“ (I16) ------------------------------------------------------------------

STANDORT2_NAME = "Filiale"
STANDORT2_TELEFONE = {"ZT33": "33", "ST51": "51", "ST52": "52"}
STANDORT2_ADRESSE = "172.28.250.12"     # telriseinst-standort2 im äußeren Netz: hier erreicht die Zentrale den Proxy
STANDORT2_FALSCH = "172.28.250.99"      # dort antwortet niemand
STANDORT2_LAN = "172.28.252.2"


def zustand_i16(**neu):
    z = json.loads(ZUSTAND.read_text())
    z["i16"] = {**z.get("i16", {}), **neu}
    ZUSTAND.write_text(json.dumps(z))
    return z["i16"]


def vorlaeufig_pub(code):
    """Öffentlicher vorläufiger Schlüssel zum Code, so wie ihn install.sh am Proxy ableitet (unabhängig von telrise)"""
    ordner = Path("/tmp/i16-vorlaeufig")
    shutil.rmtree(ordner, ignore_errors=True)
    r = subprocess.run(["bash", "/installation/install.sh", "--nur", "vorlaeufiger_schluessel", str(ordner)],
                       input=code + "\n", capture_output=True, text=True, timeout=30)
    shutil.rmtree(ordner, ignore_errors=True)
    pruefe(r.returncode == 0 and len(r.stdout.strip()) == 44, "I16", f"vorläufiger Schlüssel: {r.stderr[-300:]}")
    return r.stdout.strip()


def peer_block(sid):
    """(Kopfzeile, Zeilen) des Peers von Standort <sid> in peers.conf, sonst (None, {})"""
    for block in peers_conf().split("[Peer]"):
        m = re.search(rf"^# Standort {sid}( \(vorläufig\))?$", block, re.M)
        if m:
            werte = dict(re.findall(r"^(\w+) = (.+)$", block, re.M))
            return m.group(0), werte
    return None, {}


def wg_peers_zentrale():
    return befehl(["docker", "exec", "telrise-wg", "wg", "show", "telrise-wg", "dump"])[1]


def i16(web, eigen):
    """Zentrale: zweiter Standort mit Adresse des Proxys (erst falsch), Telefone; Code verwerfen → vorläufiger Peer
    weg; neuer Code mit Befehl --zentrale-verbindet"""
    s, d = web.anmelden(eigen)
    pruefe(s == 200, "I16", f"Anmeldung: {s} {d}")
    s, d = web.ruf("PUT", "/api/anlage/standort/neu", {"name": STANDORT2_NAME, "vorwahl": "6182", "notruf_leitung": None,
                                                        "proxy_adresse": "proxy .test"})
    pruefe(s == 400, "I16", f"ungültige Adresse des Proxys: {s} {d} statt 400")
    s, d = web.ruf("PUT", "/api/anlage/standort/neu", {"name": STANDORT2_NAME, "vorwahl": "6182", "notruf_leitung": None,
                                                        "proxy_adresse": STANDORT2_FALSCH})
    pruefe(s == 200 and d.get("id"), "I16", f"Standort mit Adresse anlegen: {s} {d}")
    sid = d["id"]
    web.anschluss_anlegen("33", "Zentrale 33")
    for nr in ("51", "52"):
        s, d = web.ruf("PUT", f"/api/anlage/anschluss/{nr}", {"neu": True, "name": f"Filiale {nr}", "standort": sid})
        pruefe(s == 200, "I16", f"Anschluss {nr} anlegen: {s} {d}")
    geraete = {}
    domain = ""
    for name, nr in STANDORT2_TELEFONE.items():
        s, d = web.ruf("POST", "/api/phoneapp/mobiles", {"name": name, "dn": nr, "art": "telefon"})
        pruefe(s == 200, "I16", f"Telefon {name} anlegen: {s} {d}")
        s, z = web.ruf("GET", f"/api/phoneapp/mobiles/{name}/zugang")
        pruefe(s == 200 and z.get("password") and z.get("number") == nr, "I16", f"Zugang {name}: {s}")
        geraete[name] = [nr, z["password"]]
        domain = z.get("domain") or env().get("SIP_DOMAIN", "")
    schritt("I16", f"Standort {STANDORT2_NAME} ({sid}) mit Adresse des Proxys {STANDORT2_FALSCH} (ungültige Adresse "
            f"400), Anschlüsse 33 (Zentrale), 51 und 52, Telefone {', '.join(STANDORT2_TELEFONE)}")

    # Code A: vorläufiger Peer mit Endpoint und Keepalive; verwerfen → weg aus peers.conf und aus wg der Zentrale
    s, d = web.ruf("POST", f"/api/anlage/standort/{sid}/kopplung", {})
    pruefe(s == 200 and d.get("code"), "I16", f"Code A: {s} {d}")
    vpub_a = vorlaeufig_pub(d["code"])
    kopf, w = peer_block(sid)
    pruefe(kopf and kopf.endswith("(vorläufig)") and w.get("PublicKey") == vpub_a
           and w.get("Endpoint") == f"{STANDORT2_FALSCH}:51820" and w.get("PersistentKeepalive") == "25", "I16",
           f"vorläufiger Peer für Code A: {kopf} {w}")
    pruefe(warten(lambda: vpub_a in wg_peers_zentrale(), 40, takt=2), "I16", "wg der Zentrale ohne vorläufigen Peer A")
    s, d = web.ruf("DELETE", f"/api/anlage/standort/{sid}/kopplung")
    pruefe(s == 200, "I16", f"Code A verwerfen: {s} {d}")
    pruefe(vpub_a not in peers_conf(), "I16", "peers.conf enthält den vorläufigen Peer nach dem Verwerfen noch")
    pruefe(warten(lambda: vpub_a not in wg_peers_zentrale(), 40, takt=2), "I16",
           "wg der Zentrale kennt den vorläufigen Peer nach dem Verwerfen noch")
    schritt("I16", "Code A: vorläufiger Peer (Schlüssel aus dem Code, Endpoint, Keepalive 25) in peers.conf und wg; "
            "verworfen → aus beiden verschwunden")

    # Code B für die Installation
    s, d = web.ruf("POST", f"/api/anlage/standort/{sid}/kopplung", {})
    pruefe(s == 200 and d.get("code"), "I16", f"Code B: {s} {d}")
    code, befehl_ = d["code"], d["befehl"]
    m = re.search(rf"--standort {re.escape(code)} --zentrale-verbindet ([A-Za-z0-9+/]{{43}}=)@(10\.99\.0\.\d+)$",
                  befehl_)
    pruefe(m is not None and "--zentrale " not in befehl_ and befehl_.startswith("curl -fsSL https://"), "I16",
           f"Befehl: {befehl_}")
    zpub = befehl(["docker", "exec", "telrise-wg", "wg", "show", "telrise-wg", "public-key"])[1].strip()
    pruefe(m.group(1) == zpub, "I16", f"Schlüssel im Befehl {m.group(1)} ≠ Schlüssel der Zentrale {zpub}")
    zustand_i16(sid=sid, code=code, verbindet=f"{m.group(1)}@{m.group(2)}", wg_ip=m.group(2),
                vpub=vorlaeufig_pub(code), image_tag=env().get("IMAGE_TAG", ""),
                telefone={"ablauf": "I16", "domain": domain, "zentrale": env()["HOST_IP"], "proxy": STANDORT2_LAN,
                          "lan_ip": "172.28.252.20", "namen": list(STANDORT2_TELEFONE), "geraete": geraete})
    schritt("I16", f"Code B: Befehl mit --zentrale-verbindet <Schlüssel der Zentrale>@{m.group(2)}, ohne --zentrale")


def i16_adresse(web, eigen):
    """Nach dem gescheiterten Lauf (falsche Adresse): Adresse korrigieren, Peer bekommt den neuen Endpoint (kein neuer
    Code)"""
    z = json.loads(ZUSTAND.read_text())["i16"]
    s, d = web.anmelden(eigen)
    pruefe(s == 200, "I16", f"Anmeldung: {s} {d}")
    s, d = web.ruf("PUT", f"/api/anlage/standort/{z['sid']}", {"name": STANDORT2_NAME, "vorwahl": "6182",
                                                               "proxy_adresse": STANDORT2_ADRESSE})
    pruefe(s == 200, "I16", f"Adresse ändern: {s} {d}")
    kopf, w = peer_block(z["sid"])
    pruefe(kopf and kopf.endswith("(vorläufig)") and w.get("PublicKey") == z["vpub"]
           and w.get("Endpoint") == f"{STANDORT2_ADRESSE}:51820", "I16", f"Peer nach der Korrektur: {kopf} {w}")
    schritt("I16", f"Adresse korrigiert auf {STANDORT2_ADRESSE}: vorläufiger Peer mit neuem Endpoint, Code B gilt weiter")


def i16_status(web, eigen):
    """Nach der Kopplung: echter Peer (eigener Schlüssel des Proxys, Endpoint, Keepalive), kein vorläufiger mehr;
    Tunnel und Abruf gesund. stdin: öffentlicher Schlüssel des Proxys (wg/public.key am Standort)"""
    z = json.loads(ZUSTAND.read_text())["i16"]
    sid = z["sid"]
    proxy_pub = sys.stdin.readline().strip()
    pruefe(len(proxy_pub) == 44 and proxy_pub != z["vpub"], "I16", f"Schlüssel des Proxys auf stdin: {proxy_pub!r}")
    s, d = web.anmelden(eigen)
    pruefe(s == 200, "I16", f"Anmeldung: {s} {d}")
    stand = {}

    def gesund():
        stand.update(standort_zeile(web, sid) or {})
        return stand.get("tunnel") == "ok" and stand.get("abruf") == "ok"
    pruefe(warten(gesund, 180, takt=5), "I16", f"Standort nicht gesund binnen 180 s: {stand}")
    kopf, w = peer_block(sid)
    pruefe(kopf == f"# Standort {sid}" and w.get("PublicKey") == proxy_pub
           and w.get("Endpoint") == f"{STANDORT2_ADRESSE}:51820" and w.get("PersistentKeepalive") == "25"
           and w.get("AllowedIPs") == f"{z['wg_ip']}/32", "I16", f"Peer nach der Kopplung: {kopf} {w}")
    pruefe(z["vpub"] not in peers_conf(), "I16", "vorläufiger Schlüssel nach der Kopplung noch in peers.conf")
    pruefe(warten(lambda: z["vpub"] not in wg_peers_zentrale(), 30, takt=2), "I16",
           "vorläufiger Schlüssel nach der Kopplung noch in wg der Zentrale")
    # der echte Weiterleitungsweg in Docker: DNAT <WG_NETZ>.1:8091 → web (.11:8091), veröffentlicht an 127.0.0.1
    rc, regeln = befehl(["docker", "exec", "telrise-wg", "nft", "list", "table", "inet", "telrise-wg"])
    pruefe(rc == 0 and f"dnat ip to {env()['NETZ']}.11:8091" in regeln, "I16", f"DNAT zu web fehlt: {regeln[-800:]}")
    rc, ver = befehl(["docker", "version", "-f", "{{.Server.Version}}"])
    schritt("I16", f"Zentrale: Tunnel ok (Handshake vor {stand['handshake']:.0f} s), Abruf ok; Peer mit dem eigenen "
            f"Schlüssel des Proxys, Endpoint {STANDORT2_ADRESSE}:51820, Keepalive 25; vorläufiger Schlüssel weder in "
            f"peers.conf noch in wg; DNAT {z['wg_ip'].rsplit('.', 1)[0]}.1:8091 → {env()['NETZ']}.11:8091 "
            f"(Docker {ver.strip()})")


def i16_nach(web, eigen):
    sid = json.loads(ZUSTAND.read_text())["i16"]["sid"]
    s, d = web.anmelden(eigen)
    pruefe(s == 200, "I16", f"Anmeldung: {s} {d}")
    stand = {}
    pruefe(warten(lambda: stand.update(standort_zeile(web, sid) or {}) or stand.get("geraete") == 2, 30), "I16",
           f"Geräte über den Proxy: {stand}")
    schritt("I16", f"Zentrale zählt {stand['geraete']} Geräte über den Proxy (ST51, ST52)")


# -- Rand-Proxy (I17) --------------------------------------------------------------------------------------------

RAND_NAME = "Rand"
RAND_ADRESSE = "172.28.250.14"      # telriseinst-rand im äußeren Netz: hier erreicht die Zentrale den Rand
AMT_ADRESSE = "172.28.250.15"       # simuliertes Amt (tests/anlage/amt) im äußeren Netz, Konto konto3
RAND_NR = "+496183777"              # Rufnummer der Leitung am Rand, Ziel und Absender der 61
RAND_APP, RAND_TELEFON = ("RA61", "61"), ("ZT62", "62")


def zustand_i17(**neu):
    z = json.loads(ZUSTAND.read_text())
    z["i17"] = {**z.get("i17", {}), **neu}
    ZUSTAND.write_text(json.dumps(z))
    return z["i17"]


def i17(web, eigen):
    """Zentrale: Rand-Proxy mit Adresse, Leitung am Rand (Amt, konto3) mit Rufnummer, Anschlüsse 61 (App draußen) und
    62 (Telefon an der Zentrale), Code mit Befehl --rand … --zentrale-verbindet. stdin: Kennwort des Amts (konto3)"""
    kennwort = sys.stdin.readline().strip()
    pruefe(len(kennwort) >= 16, "I17", "Kennwort des Amts fehlt auf stdin")
    s, d = web.anmelden(eigen)
    pruefe(s == 200, "I17", f"Anmeldung: {s} {d}")
    s, d = web.ruf("PUT", "/api/anlage/standort/neu", {"name": RAND_NAME, "vorwahl": "6183", "notruf_leitung": None,
                                                        "art": "rand", "proxy_adresse": RAND_ADRESSE})
    pruefe(s == 200 and d.get("id"), "I17", f"Rand anlegen: {s} {d}")
    sid = d["id"]
    s, d = web.ruf("PUT", "/api/anlage/leitung/neu", {
        "name": "Amt am Rand", "art": "provider", "standort": sid, "host": AMT_ADRESSE, "benutzer": "konto3",
        "gerufen": "fest", "ausland": 0, "minuten": 120, "gleichzeitig": 2, "ersatz": 0, "mehrfach": 0,
        "kennwort": kennwort})
    pruefe(s == 200, "I17", f"Leitung am Rand anlegen: {s} {d}")
    s, a = web.ruf("GET", "/api/anlage")
    lid = next((x["id"] for x in a.get("leitungen", []) if x["name"] == "Amt am Rand"), None)
    pruefe(s == 200 and lid is not None, "I17", f"Leitung am Rand fehlt: {s}")
    for nr, name in (RAND_APP[1], "Unterwegs"), (RAND_TELEFON[1], "Zentrale 62"):
        web.anschluss_anlegen(nr, name)
    s, d = web.ruf("PUT", f"/api/anlage/rufnummer/{RAND_NR}", {"neu": True, "leitung": lid, "ziel": RAND_APP[1],
                                                                "notbetrieb_an": RAND_APP[1]})
    pruefe(s == 200, "I17", f"Rufnummer {RAND_NR}: {s} {d}")
    s, d = web.ruf("PUT", f"/api/anlage/anschluss/{RAND_APP[1]}", {"name": "Unterwegs", "standort": 1,
                                                                  "abgehend": RAND_NR})
    pruefe(s == 200, "I17", f"Absender der {RAND_APP[1]}: {s} {d}")
    s, d = web.ruf("PUT", f"/api/anlage/standort/{sid}", {"name": RAND_NAME, "vorwahl": "6183", "notruf_leitung": lid,
                                                         "art": "rand", "proxy_adresse": RAND_ADRESSE})
    pruefe(s == 200, "I17", f"Notrufleitung des Rands: {s} {d}")
    geraete = {}
    s, d = web.ruf("POST", "/api/phoneapp/mobiles", {"name": RAND_APP[0], "dn": RAND_APP[1], "art": "app"})
    pruefe(s == 200, "I17", f"App {RAND_APP[0]} anlegen: {s} {d}")
    s, d = web.ruf("POST", "/api/phoneapp/geheimnisse", {})
    pruefe(s == 200 and d.get("token"), "I17", f"App-Schlüssel: {s}")
    app_schluessel = d["token"]
    r = urllib.request.Request(f"{web.basis}/client/v1/info?ext={RAND_APP[1]}&device={RAND_APP[0]}",
                               headers={"Authorization": f"Bearer {app_schluessel}", "X-Telrise-Geheim": APP_GEHEIM})
    with urllib.request.urlopen(r, timeout=20) as a:
        info = _json(a.read())
    pw = (info.get("mobile_auth") or {}).get("password")
    pruefe(bool(pw), "I17", f"Zugang der App fehlt in /client/v1/info: {sorted(info)}")
    geraete[RAND_APP[0]] = [RAND_APP[1], pw]
    s, d = web.ruf("POST", "/api/phoneapp/mobiles", {"name": RAND_TELEFON[0], "dn": RAND_TELEFON[1], "art": "telefon"})
    pruefe(s == 200, "I17", f"Telefon {RAND_TELEFON[0]} anlegen: {s} {d}")
    s, z = web.ruf("GET", f"/api/phoneapp/mobiles/{RAND_TELEFON[0]}/zugang")
    pruefe(s == 200 and z.get("password"), "I17", f"Zugang {RAND_TELEFON[0]}: {s}")
    geraete[RAND_TELEFON[0]] = [RAND_TELEFON[1], z["password"]]
    domain = z.get("domain") or env().get("SIP_DOMAIN", "")
    schritt("I17", f"Rand-Proxy {RAND_NAME} ({sid}) mit Adresse {RAND_ADRESSE}, Leitung {lid} am Rand (Amt "
            f"{AMT_ADRESSE}, konto3, Notrufleitung), Rufnummer {RAND_NR} → {RAND_APP[1]} (auch im Notbetrieb), "
            f"App {RAND_APP[0]} und Telefon {RAND_TELEFON[0]}")

    # Code: ohne STANDORTE (I17 allein) erst die Rückfrage, sonst direkt
    s, d = web.ruf("POST", f"/api/anlage/standort/{sid}/kopplung", {})
    if s == 409 and d.get("bestaetigen"):
        s, d = web.ruf("POST", f"/api/anlage/standort/{sid}/kopplung", {"bestaetigt": True})
        # Beim „Zentrale verbindet“ braucht der Befehl den Schlüssel der Zentrale: solange wg erst startet, 503 mit
        # Auftrag; danach erneut koppeln (wie der Knopf in der Karte)
        pruefe(s in (200, 503) and d.get("auftrag"), "I17", f"Kopplung mit Bestätigung: {s} {d}")
        a = auftrag_abwarten(d["auftrag"])
        pruefe(a["zustand"] == "fertig", "I17", f"Auftrag STANDORTE=1: {a}")
        pruefe(warten(lambda: inspect("telrise-wg", "{{.State.Running}}") == "true", 60), "I17",
               "telrise-wg läuft nicht")
        if s == 503:
            erg = {}

            def gekoppelt():
                erg["s"], erg["d"] = web.ruf("POST", f"/api/anlage/standort/{sid}/kopplung", {})
                return erg["s"] != 503
            pruefe(warten(gekoppelt, 90), "I17", f"Kopplung nach dem Start von wg: {erg}")
            s, d = erg["s"], erg["d"]
    pruefe(s == 200 and d.get("code"), "I17", f"Code: {s} {d}")
    code, befehl_ = d["code"], d["befehl"]
    m = re.search(rf"--rand {re.escape(code)} --zentrale-verbindet ([A-Za-z0-9+/]{{43}}=)@(10\.99\.0\.\d+)$", befehl_)
    pruefe(m is not None and "--standort" not in befehl_, "I17", f"Befehl: {befehl_}")
    kopf, w = peer_block(sid)
    pruefe(kopf and kopf.endswith("(vorläufig)") and w.get("Endpoint") == f"{RAND_ADRESSE}:51820", "I17",
           f"vorläufiger Peer des Rands: {kopf} {w}")
    zustand_i17(sid=sid, lid=lid, code=code, verbindet=f"{m.group(1)}@{m.group(2)}", wg_ip=m.group(2),
                image_tag=env().get("IMAGE_TAG", ""),
                telefone={"domain": domain, "zentrale": env()["HOST_IP"], "rand": RAND_ADRESSE, "amt": AMT_ADRESSE,
                          "nr": RAND_NR, "name": NAME, "app_schluessel": app_schluessel, "geraete": geraete,
                          "amt_kennwort": kennwort})
    schritt("I17", f"Code: Befehl --rand <Code> --zentrale-verbindet <Schlüssel der Zentrale>@{m.group(2)}, "
            f"vorläufiger Peer mit Endpoint {RAND_ADRESSE}:51820")


def i17_status(web, eigen):
    """Nach install.sh --rand: Peer mit dem Schlüssel des Rands, Tunnel und Abruf gesund, Leitung laut Rand beim
    Anbieter angemeldet, kein Notbetrieb. stdin: öffentlicher Schlüssel des Rands"""
    z = json.loads(ZUSTAND.read_text())["i17"]
    sid = z["sid"]
    rand_pub = sys.stdin.readline().strip()
    pruefe(len(rand_pub) == 44, "I17", f"Schlüssel des Rands auf stdin: {rand_pub!r}")
    s, d = web.anmelden(eigen)
    pruefe(s == 200, "I17", f"Anmeldung: {s} {d}")
    stand = {}

    def gesund():
        stand.clear()
        stand.update(standort_zeile(web, sid) or {})
        l = next((x for x in (stand.get("rand") or {}).get("leitungen", []) if x["id"] == z["lid"]), {})
        return (stand.get("tunnel") == "ok" and stand.get("abruf") == "ok" and l.get("anbieter") is True
                and (stand.get("rand") or {}).get("notbetrieb") is False)
    pruefe(warten(gesund, 240, takt=5), "I17", f"Rand nicht gesund binnen 240 s: {stand}")
    kopf, w = peer_block(sid)
    pruefe(kopf == f"# Standort {sid}" and w.get("PublicKey") == rand_pub
           and w.get("Endpoint") == f"{RAND_ADRESSE}:51820" and w.get("AllowedIPs") == f"{z['wg_ip']}/32", "I17",
           f"Peer nach der Kopplung: {kopf} {w}")
    s, ids, zeilen = setup_zeilen(web)
    zeile = zeilen.get("rand") or {}        # der Rand bekommt die Zeile rand, nicht standort_<id>
    pruefe(s == 200 and zeile.get("state") in ("ok", "warn") and f"standort_{sid}" not in ids, "I17",
           f"/api/setup Zeile rand: {zeile} (Zeilen {ids})")
    schritt("I17", f"Zentrale: Tunnel ok (Handshake vor {stand['handshake']:.0f} s), Abruf ok, Leitung {z['lid']} "
            f"laut Rand beim Anbieter angemeldet, kein Notbetrieb; Peer mit dem Schlüssel des Rands, Endpoint "
            f"{RAND_ADRESSE}:51820; /api/setup Zeile rand {zeile.get('state')}")


def i17_nach(web, eigen):
    """Nach den Gesprächen: die App draußen zählt als Gerät über den Rand, kein Notbetrieb mehr"""
    sid = json.loads(ZUSTAND.read_text())["i17"]["sid"]
    s, d = web.anmelden(eigen)
    pruefe(s == 200, "I17", f"Anmeldung: {s} {d}")
    stand = {}
    # Meldung des Rands erst aus einem Abruf nach dem Tunnelausfall (der letzte davor sagte auch „kein Notbetrieb“)
    zuvor = (standort_zeile(web, sid) or {}).get("zuletzt")

    def da():
        stand.clear()
        stand.update(standort_zeile(web, sid) or {})
        return (stand.get("zuletzt") != zuvor and stand.get("geraete") == 1
                and (stand.get("rand") or {}).get("notbetrieb") is False)
    pruefe(warten(da, 150, takt=5), "I17", f"Gerät über den Rand / Notbetrieb nach neuem Abruf: {stand}")
    schritt("I17", f"Zentrale zählt {stand['geraete']} Gerät über den Rand ({RAND_APP[0]}), Notbetrieb beendet")


def i17_entkoppeln(web, eigen):
    """Entkoppeln: Peer weg aus peers.conf und wg der Zentrale, Zeile verschwindet aus dem Zustand"""
    sid = json.loads(ZUSTAND.read_text())["i17"]["sid"]
    s, d = web.anmelden(eigen)
    pruefe(s == 200, "I17", f"Anmeldung: {s} {d}")
    _, w = peer_block(sid)
    pub = w.get("PublicKey")
    pruefe(bool(pub), "I17", f"peers.conf ohne Rand {sid}")
    s, d = web.ruf("DELETE", f"/api/anlage/standort/{sid}/proxy")
    pruefe(s == 200 and d.get("ok"), "I17", f"Entkoppeln: {s} {d}")
    pruefe(warten(lambda: pub not in peers_conf(), 10, takt=1), "I17", "peers.conf enthält den Rand noch")
    pruefe(warten(lambda: pub not in wg_peers_zentrale(), 60), "I17", "wg der Zentrale kennt den Rand noch")
    pruefe(standort_zeile(web, sid) is None, "I17", f"Zustand zeigt den Rand noch: {standort_zeile(web, sid)}")
    schritt("I17", "entkoppelt: Schlüssel des Rands weder in peers.conf noch in wg der Zentrale, keine Zustandszeile")


def main():
    beginn = time.monotonic()
    teil = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        i15_teile = {"i15": i15, "i15_status": i15_status, "i15_nach": i15_nach, "i15_entkoppeln": i15_entkoppeln,
                     "i16": i16, "i16_adresse": i16_adresse, "i16_status": i16_status, "i16_nach": i16_nach,
                     "i17": i17, "i17_status": i17_status, "i17_nach": i17_nach, "i17_entkoppeln": i17_entkoppeln}
        if teil in i15_teile:
            i15_teile[teil](Web(), json.loads(ZUSTAND.read_text())["passwort"])
            print(f"Ablauf {teil.upper()} grün nach {time.monotonic() - beginn:.0f} s", flush=True)
            return 0
        if teil == "i11_nach":
            i11_nach()
            return 0
        if teil == "i13":
            schluessel = sys.stdin.readline().strip()
            i13(Web(), json.loads(ZUSTAND.read_text())["passwort"], schluessel)
            print(f"Ablauf I13 (bis zum Sperren) grün nach {time.monotonic() - beginn:.0f} s", flush=True)
            return 0
        if teil == "i14":
            i14(Web(), json.loads(ZUSTAND.read_text())["passwort"])
            print(f"Ablauf I14 grün nach {time.monotonic() - beginn:.0f} s", flush=True)
            return 0
        if teil == "i13_gesperrt":
            i13_gesperrt(Web(), json.loads(ZUSTAND.read_text())["passwort"])
            print(f"Ablauf I13 (gesperrt) grün nach {time.monotonic() - beginn:.0f} s", flush=True)
            return 0
        if teil == "i12":
            i12(Web(), json.loads(ZUSTAND.read_text())["passwort"])
            print(f"Ablauf I12 grün nach {time.monotonic() - beginn:.0f} s", flush=True)
            return 0
        if teil == "i10":
            eigen = json.loads(ZUSTAND.read_text())["passwort"]
            web = Web()
            i10(web, eigen)
            i11_vorbereiten(web, eigen)
            print(f"Abläufe I10 und I11 (Server) grün nach {time.monotonic() - beginn:.0f} s", flush=True)
            return 0
        web, einmal = i1()
        i1b(einmal)
        eigen = i3(web, einmal)
        i2(web)
        i4()
        i5(web, eigen)
        i6(web, eigen)
        i7(web, eigen)
        i8_server()
        i9_vorbereiten(web, eigen)
        ZUSTAND.write_text(json.dumps({"passwort": eigen}))
    except Gescheitert as e:
        print(f"✗ {e}", flush=True)
        return 1
    print(f"Abläufe I1–I7, I8 (Server) und I9 (vorbereitet) grün nach {time.monotonic() - beginn:.0f} s", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
