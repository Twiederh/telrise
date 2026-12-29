#!/usr/bin/env python3
"""Rand-Proxy: hält sich selbst auf der Version der Zentrale (Dienst update, Container telrise-rand-update).

Die Version der Zentrale (image_tag) und die Schalter aus ihrem Tab „Proxy“ bringt der Abruf mit: standort_abruf.py legt
sie in WG_DATA/rand/update.json ab ({"ziel", "auto", "jetzt"}). Läuft der Proxy mit einer anderen Version:
  1. warten: Abruf frisch (kein Notbetrieb), neue Version seit RUHE s unverändert, kein Gespräch in rtpengine
     („Jetzt aktualisieren“ wartet nur auf den Abruf)
  2. Stack-Datei und rand.yml dieser Version laden, die drei Images holen. Fehlt ein Image oder kennt die Version den Dienst update noch nicht, ändert sich nichts.
  3. neue Version starten (alle Dienste außer update) und prüfen: Dienste laufen, Abruf und Kamailio melden sich
  4. sonst zurück auf die vorige Version, nächster Versuch frühestens nach 1 h, höchstens 3 je Version
  5. sich selbst ersetzt der Dienst zuletzt über einen kurzlebigen Nachfolger-Container
Wird der Dienst mitten im Update beendet, steht das in stand.json; beim nächsten Start geht er zurück.

Zwei Arten (UPDATE_ART): „installation“ (install.sh --rand, Ordner als /ziel eingebunden) und „portainer“ (Volume
/data/update; die Stack-Datei der Version kommt von GitHub, die Variablen aus der Umgebung dieses Dienstes).
Der Dienst hat docker.sock, aber keinen offenen Port; er nimmt nur Images aus IMAGE_PREFIX mit einem Commit-SHA.
Nie im Protokoll: Werte der .env. Nur Standardbibliothek.
"""
import calendar
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ART = os.environ.get("UPDATE_ART", "installation")
PORTAINER = ART == "portainer"
ZIEL = Path("/ziel")
ORDNER = Path(os.environ.get("UPDATE_DIR", "/data/update" if PORTAINER else "/ziel/update"))
WG_DATA = Path(os.environ.get("WG_DATA", "/data/wg"))
PREFIX = os.environ.get("IMAGE_PREFIX", "").strip() or "ghcr.io/twiederh"
QUELLE = os.environ.get("UPDATE_QUELLE", "").strip()             # nur Tests: Ordner oder URL statt GitHub
GITHUB = "https://raw.githubusercontent.com/" + (os.environ.get("TELRISE_REPO", "").strip() or "Twiederh/telrise")
IMAGES = ("telrise-kamailio", "telrise-rtpengine", "telrise-push-relay")
# Signatur der Images (cosign, vom Workflow images.yml): warnen = fehlende Signatur nur melden, eine falsche bricht ab;
# pflicht = ohne gültige Signatur kein Update; aus = keine Prüfung
SIGNATUR = os.environ.get("UPDATE_SIGNATUR", "").strip().lower()
if SIGNATUR not in ("warnen", "pflicht", "aus"):
    SIGNATUR = "warnen"
SIGNATUR_REPO = os.environ.get("TELRISE_REPO", "").strip() or "Twiederh/telrise"
ICH = "telrise-rand-update"
HAUPT = "telrise-rand-kamailio"            # sein Image-Tag gilt als laufende Version
STACK = "installation/docker-compose.rand.portainer.yml"      # push_update.py setzt hier seine eigenen Werte ein
SKRIPT = "/usr/local/bin/rand_update.py"
# Variablen des Portainer-Stacks, aus denen der Dienst die .env schreibt (die Compose-Datei gibt sie ihm mit). Ohne
# KOPPEL_CODE und ZENTRALE: der Code gilt einmal, und ein Proxy, der hier ankommt, ist schon gekoppelt.
VARIABLEN = ("IMAGE_PREFIX", "RAND_HOST", "RAND_OEFFENTLICH", "F2B_IGNOREIP",
             "TRAEFIK_NETZ", "TRAEFIK_HTTP", "TRAEFIK_HTTPS", "TRAEFIK_RESOLVER", "UPDATE_QUELLE", "UPDATE_SIGNATUR")


def _zahl(name: str, standard: int) -> int:
    try:
        return int(os.environ.get(name, "") or standard)
    except ValueError:
        return standard


TAKT = _zahl("UPDATE_TAKT", 30)
RUHE = _zahl("UPDATE_RUHE", 600)       # die Zentrale geht nach einem kaputten Update binnen Minuten selbst zurück
PRUEFEN = _zahl("UPDATE_PRUEFEN", 240)
PAUSE = _zahl("UPDATE_PAUSE", 3600)
# Mehrere Proxys einer Zentrale nicht gleichzeitig: je Tunneladresse über .2 kommen VERSATZ s Wartezeit dazu
VERSATZ = _zahl("UPDATE_VERSATZ", 900)
VERSUCHE = 3
STABIL = 20
ABRUF_FRISCH = 180
NG = ("127.0.0.1", _zahl("RTPENGINE_NG_PORT", 2223))
RE_SHA = re.compile(r"[0-9a-f]{40}")


class Fehler(RuntimeError):
    """code: fester Kurzname für die Anzeige der Zentrale"""
    def __init__(self, code: str, text: str):
        super().__init__(text)
        self.code = code


def log(text: str) -> None:
    print(f"update: {text}", flush=True)


def schreiben(pfad: Path, inhalt, rechte: int = 0o600) -> None:
    pfad.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = pfad.with_name(f".{pfad.name}.tmp")
    tmp.unlink(missing_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(inhalt if isinstance(inhalt, bytes) else inhalt.encode())
        f.flush()
        os.fsync(f.fileno())
    os.chmod(tmp, rechte)
    tmp.replace(pfad)


def json_lesen(pfad: Path) -> dict:
    try:
        d = json.loads(pfad.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


# --- Docker

def docker(*args: str, zeit: int = 120) -> str:
    # eigene, leere Umgebung: Variablen dieses Containers gingen bei Compose sonst vor der .env
    umgebung = {"PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"), "HOME": "/tmp", "DOCKER_CONFIG": "/tmp/.docker"}
    try:
        p = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=zeit, env=umgebung)
    except subprocess.TimeoutExpired:
        raise Fehler("docker", f"docker {args[0]}: Zeitüberschreitung") from None
    except OSError as e:
        raise Fehler("docker", f"docker nicht ausführbar ({type(e).__name__})") from None
    if p.returncode:
        zeile = (p.stderr.strip().splitlines() or [""])[-1][:300]
        raise Fehler("docker", f"docker {args[0]}: {zeile}")
    return p.stdout


def signatur(bild: str) -> tuple[str, str]:
    """Signatur des geholten Images prüfen: ("ok" | "fehlt" | "ungueltig" | "unklar", Text). Geprüft wird der Digest
    des Images, das Docker geholt hat, nicht noch einmal der Tag. Aussteller muss der Workflow images.yml des Repos sein."""
    if not shutil.which("cosign"):
        return "unklar", "cosign ist in diesem Image nicht vorhanden"
    if QUELLE:
        return "unklar", "Testquelle statt GitHub"
    ort = bild.rsplit(":", 1)[0]
    try:
        liste = json.loads(docker("image", "inspect", "--format", "{{json .RepoDigests}}", bild) or "[]") or []
    except (Fehler, ValueError):
        liste = []
    ziel = next((d for d in liste if isinstance(d, str) and d.startswith(ort + "@sha256:")), None)
    if not ziel:
        return "unklar", "Digest des Images nicht feststellbar"
    wer = r"(?i)^https://github\.com/" + re.escape(SIGNATUR_REPO) + r"/\.github/workflows/images\.yml@refs/heads/(main|telefon)$"
    umgebung = {"PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"), "HOME": "/tmp", "DOCKER_CONFIG": "/tmp/.docker"}
    for k in ("HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "https_proxy", "http_proxy", "no_proxy"):
        if os.environ.get(k):
            umgebung[k] = os.environ[k]
    try:
        p = subprocess.run(["cosign", "verify", "--certificate-identity-regexp", wer,
                            "--certificate-oidc-issuer", "https://token.actions.githubusercontent.com", ziel],
                           capture_output=True, text=True, timeout=180, env=umgebung)
    except (subprocess.TimeoutExpired, OSError) as e:
        return "unklar", f"cosign nicht ausführbar ({type(e).__name__})"
    if p.returncode == 0:
        return "ok", ""
    text = (p.stderr or p.stdout or "").strip()
    zeile = (text.splitlines() or [""])[-1][:300]
    if "no signatures found" in text:
        return "fehlt", "keine Signatur"
    if "no matching signatures" in text or "none of the expected identities matched" in text:
        return "ungueltig", zeile
    return "unklar", zeile


def signatur_verlangen(name: str, bild: str, version: str) -> None:
    """Nach UPDATE_SIGNATUR: Fehler, wenn das Image nicht gestartet werden darf, sonst höchstens eine Warnung"""
    if SIGNATUR == "aus":
        return
    stand, text = signatur(bild)
    if stand == "ok":
        return log(f"Signatur von {name} {version[:7]} in Ordnung")
    if stand == "ungueltig":
        raise Fehler("image", f"Signatur von {name} der Version {version[:7]} ist ungültig, kein Update ({text})")
    if SIGNATUR == "pflicht":
        raise Fehler("image", f"Signatur von {name} der Version {version[:7]} nicht geprüft, kein Update ({text})")
    log(f"Warnung: Signatur von {name} {version[:7]} nicht geprüft ({text})")


def behaelter(name: str) -> dict | None:
    try:
        return json.loads(docker("inspect", "--type", "container", name))[0]
    except (Fehler, ValueError, IndexError):
        return None


def tag(c: dict | None) -> str | None:
    """Commit-SHA aus dem Image-Namen eines Containers; steht dort keiner (IMAGE_TAG=latest), aus dem Label des Images"""
    k = (c or {}).get("Config") or {}
    for t in (k.get("Image", "").rpartition(":")[2], (k.get("Labels") or {}).get("org.opencontainers.image.revision") or ""):
        if RE_SHA.fullmatch(t):
            return t
    return None


def projekt() -> tuple[str, str]:
    """Name des Compose-Projekts (Portainer nimmt den Namen des Stacks) und Projektordner auf dem Host: ./wg usw. löst
    Compose gegen ihn auf, nicht gegen /ziel in diesem Container"""
    if n := os.environ.get("UPDATE_PROJEKT"):      # der Nachfolger bekommt beides mit
        return n, os.environ["UPDATE_ORDNER"]
    ich = behaelter(ICH) or {}
    name = ((ich.get("Config") or {}).get("Labels") or {}).get("com.docker.compose.project") or "telrise-rand"
    if PORTAINER:
        return name, str(ORDNER)
    ordner = next((m["Source"] for m in ich.get("Mounts", []) if m.get("Destination") == str(ZIEL)), None)
    if not ordner:
        raise Fehler("docker", "Ordner der Installation nicht gefunden")
    return name, ordner


def compose(*args: str, zeit: int = 300) -> str:
    name, ordner = projekt()
    basis = ORDNER if PORTAINER else ZIEL
    return docker("compose", "-p", name, "-f", str(basis / "docker-compose.yml"), "--env-file", str(basis / ".env"),
                  "--project-directory", ordner, *args, zeit=zeit)


# --- Dateien einer Version (ORDNER/<sha>/docker-compose.yml, rand.yml)

def laden(sha: str, datei: str) -> bytes:
    quelle = f"{QUELLE.rstrip('/')}/{sha}/{Path(datei).name}" if QUELLE else f"{GITHUB}/{sha}/{datei}"
    try:
        if QUELLE and "://" not in QUELLE:
            return Path(quelle).read_bytes()
        anfrage = urllib.request.Request(quelle, headers={"User-Agent": "telrise-rand-update"})
        with urllib.request.urlopen(anfrage, timeout=30) as a:
            return a.read(1024 * 1024)
    except (OSError, ValueError) as e:
        raise Fehler("netz", f"{datei} der Version {sha[:7]} nicht erreichbar ({type(e).__name__})") from None


def version_holen(sha: str) -> None:
    d = ORDNER / sha
    inhalt = laden(sha, STACK if PORTAINER else "installation/docker-compose.rand.yml")
    if not re.search(rb"(?m)^services:", inhalt):
        raise Fehler("netz", f"unerwarteter Inhalt statt der Stack-Datei der Version {sha[:7]}")
    traefik = None
    if not PORTAINER:
        traefik = laden(sha, "installation/traefik/rand.yml")
        if not re.search(rb"(?m)^entryPoints:", traefik):
            raise Fehler("netz", f"unerwarteter Inhalt statt der Traefik-Datei der Version {sha[:7]}")
    schreiben(d / "docker-compose.yml", inhalt)
    if traefik is not None:
        schreiben(d / "rand.yml", traefik)


def kennt_update(sha: str) -> bool:
    return f"container_name: {ICH}".encode() in (ORDNER / sha / "docker-compose.yml").read_bytes()


def env_text(sha: str) -> str:
    if PORTAINER:
        zeilen = []
        for k in VARIABLEN:
            w = os.environ.get(k, "").strip()
            if not w:
                continue
            if re.search(r"['\r\n]|\\$", w):
                raise Fehler("docker", f"Variable {k} enthält ein nicht erlaubtes Zeichen")
            zeilen.append(f"{k}='{w}'")        # einfache Anführungszeichen: Compose ersetzt darin nichts
        return "\n".join([*zeilen, f"IMAGE_TAG={sha}"]) + "\n"
    zeilen = [z for z in (ZIEL / ".env").read_text(encoding="utf-8").splitlines() if not re.match(r"\s*IMAGE_TAG\s*=", z)]
    return "\n".join([*zeilen, f"IMAGE_TAG={sha}"]) + "\n"


def einsetzen(sha: str) -> bool:
    """Dateien der Version gelten ab jetzt; True, wenn sich die statische Datei von Traefik geändert hat"""
    d = ORDNER / sha
    if PORTAINER:
        schreiben(ORDNER / "docker-compose.yml", (d / "docker-compose.yml").read_bytes())
        schreiben(ORDNER / ".env", env_text(sha))
        return False
    schreiben(ZIEL / "docker-compose.yml", (d / "docker-compose.yml").read_bytes(), 0o644)
    schreiben(ZIEL / ".env", env_text(sha))
    neu, ort = (d / "rand.yml").read_bytes(), ZIEL / "traefik" / "rand.yml"
    if ort.is_file() and ort.read_bytes() == neu:
        return False
    schreiben(ort, neu, 0o644)
    return True


def alte_sichern(alt: str) -> None:
    """Dateien der laufenden Version für den Rückweg"""
    d = ORDNER / alt
    if PORTAINER:
        if not (d / "docker-compose.yml").is_file():
            version_holen(alt)
        return
    schreiben(d / "docker-compose.yml", (ZIEL / "docker-compose.yml").read_bytes())
    schreiben(d / "rand.yml", (ZIEL / "traefik" / "rand.yml").read_bytes())


# --- Zustand des Proxys

def alter(pfad: Path) -> float:
    try:
        return time.time() - pfad.stat().st_mtime
    except OSError:
        return float("inf")


def gespraeche() -> bool:
    """Hat rtpengine Gespräche? Antwortet es nicht, gibt es auch keinen Ton, auf den zu warten wäre."""
    for _ in range(3):
        kennung = os.urandom(4).hex().encode()
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(2)
            try:
                s.sendto(kennung + b" d7:command4:liste", NG)
                antwort = s.recv(65535)
            except OSError:
                continue
        if antwort.startswith(kennung) and b"5:calls" in antwort:
            return b"5:callsle" not in antwort
    return False


def dienste() -> list[str]:
    return [d for d in compose("config", "--services").split() if d != "update"]


def gesund(namen: list[str], seit: float) -> bool:
    """Alle Dienste laufen seit STABIL s, Abruf und Kamailio haben sich nach dem Start gemeldet"""
    for zeile in namen:
        try:
            cid = compose("ps", "-q", zeile).strip()
        except Fehler:
            return False
        z = (behaelter(cid) or {}).get("State") if cid else None
        if not z or z.get("Status") != "running":
            return False
        gestartet = calendar.timegm(time.strptime(z["StartedAt"][:19], "%Y-%m-%dT%H:%M:%S"))
        if time.time() - gestartet < STABIL:
            return False
    try:
        kamailio = float(json_lesen(WG_DATA / "zustand" / "zustand.json").get("zeit", 0))
    except (TypeError, ValueError):
        kamailio = 0
    return time.time() - alter(WG_DATA / "abruf.ok") > seit and kamailio > seit


def starten(sha: str) -> None:
    neu_traefik = einsetzen(sha)
    namen = dienste()
    seit = time.time()
    compose("up", "-d", *namen, zeit=600)
    if neu_traefik and "traefik" in namen:
        compose("up", "-d", "--no-deps", "--force-recreate", "traefik")
    ende = time.time() + PRUEFEN
    while not gesund(namen, seit):
        if time.time() > ende:
            raise Fehler("ungesund", f"Version {sha[:7]} läuft nach {PRUEFEN} s nicht richtig")
        time.sleep(3)


class Updater:
    def __init__(self):
        self.datei = ORDNER / "stand.json"
        self.s = json_lesen(self.datei)
        self.zuletzt = None            # letzter Stand im Protokoll
        self.ersetzt = 0.0
        self.version = None

    def merken(self) -> None:
        schreiben(self.datei, json.dumps(self.s, sort_keys=True))

    def melden(self, stand: str, text: str = "") -> None:
        """Stand für die Zentrale (der nächste Abruf schickt ihn mit) und, nur bei einem Wechsel, ins Protokoll"""
        try:
            schreiben(WG_DATA / "zustand" / "update.json",
                      json.dumps({"version": self.version, "stand": stand, "zeit": int(time.time())}))
        except OSError as e:
            log(f"Stand nicht schreibbar ({type(e).__name__})")
        if (stand, text) != self.zuletzt:
            self.zuletzt = (stand, text)
            log(text or stand)

    def zurueck(self) -> None:
        alt = self.s["laeuft"]["alt"]
        self.melden("laeuft", f"zurück auf Version {alt[:7]}")
        einsetzen(alt)
        compose("up", "-d", "--force-recreate", *dienste(), zeit=600)
        self.s.pop("laeuft")
        self.merken()

    def aktualisieren(self, alt: str, neu: str) -> None:
        version_holen(neu)
        if not kennt_update(neu):
            raise Fehler("zu_alt", f"Version {neu[:7]} der Zentrale kennt automatische Updates noch nicht, Proxy bleibt auf {alt[:7]}")
        self.melden("laeuft", f"Update {alt[:7]} → {neu[:7]}")
        # Images nur aus dem eigenen Namensraum: gibt es sie zu diesem Commit, stammt auch die Stack-Datei aus unserem Repo
        for i in IMAGES:
            try:
                docker("pull", "-q", f"{PREFIX}/{i}:{neu}", zeit=1200)
            except Fehler as e:
                raise Fehler("image", f"Image {i} der Version {neu[:7]} nicht zu holen ({e})") from None
            signatur_verlangen(i, f"{PREFIX}/{i}:{neu}", neu)
        alte_sichern(alt)
        self.s["laeuft"] = {"alt": alt, "neu": neu}
        self.merken()
        try:
            starten(neu)
        except Exception as e:         # auch Unerwartetes: nie mit halbem Stand stehen bleiben
            log(str(e) if isinstance(e, Fehler) else f"unerwarteter Fehler {type(e).__name__}")
            self.zurueck()
            raise Fehler("zurueck", f"Update auf {neu[:7]} gescheitert, Proxy läuft wieder mit {alt[:7]}") from None
        self.s.pop("laeuft")
        self.s.pop("fehler", None)
        # Aufräumen: nur Versionen, die dieser Dienst selbst geholt hat, außer der neuen und der vorigen
        geholt = [v for v in self.s.get("geholt", []) if RE_SHA.fullmatch(str(v)) and v not in (alt, neu)]
        self.s["geholt"] = [v for v in self.s.get("geholt", []) if v == alt] + [neu]
        self.merken()
        for v in geholt:
            for i in IMAGES:
                try:
                    docker("image", "rm", f"{PREFIX}/{i}:{v}")
                except Fehler:
                    pass               # schon weg oder ein anderer Stack benutzt es
            shutil.rmtree(ORDNER / v, ignore_errors=True)
        log(f"Update auf {neu[:7]} fertig")

    def selbst_ersetzen(self, sha: str) -> None:
        """Der Dienst update selbst kommt zuletzt: ein Nachfolger erzeugt ihn neu, denn er kann sich nicht selbst ersetzen"""
        if time.time() - self.ersetzt < 600:
            return
        self.ersetzt = time.time()
        name, ordner = projekt()
        log(f"eigener Dienst wird auf {sha[:7]} gebracht")
        docker("run", "-d", "--rm", "--name", ICH + "-nachfolger", "--volumes-from", ICH, "--network", "none",
               "--cap-drop", "ALL", "--security-opt", "no-new-privileges:true", "-e", f"UPDATE_ART={ART}",
               "-e", f"UPDATE_PROJEKT={name}", "-e", f"UPDATE_ORDNER={ordner}",
               "--label", "com.centurylinklabs.watchtower.enable=false", "--entrypoint", "python3",
               f"{PREFIX}/telrise-kamailio:{sha}", SKRIPT, "nachfolger")

    def runde(self) -> None:
        self.version = tag(behaelter(HAUPT))
        if self.s.get("laeuft"):       # beim letzten Mal unterbrochen oder der Rückweg scheiterte
            neu = self.s["laeuft"].get("neu")
            self.zurueck()
            self.gescheitert(neu)
        self.version = laufend = tag(behaelter(HAUPT))
        vorgabe = json_lesen(WG_DATA / "rand" / "update.json")
        ziel, jetzt = vorgabe.get("ziel"), vorgabe.get("jetzt") if isinstance(vorgabe.get("jetzt"), int) else 0
        if "jetzt" not in self.s:
            self.s["jetzt"] = jetzt    # Knopfdrücke von vor dem ersten Start gelten nicht
            self.merken()
        if not isinstance(ziel, str) or not RE_SHA.fullmatch(ziel):
            return self.melden("unbekannt", "Version der Zentrale noch unbekannt")
        if laufend is None:
            return self.melden("unbekannt", "laufende Version des Proxys unbekannt")
        if self.s.get("ziel") != ziel:
            self.s.update(ziel=ziel, seit=time.time())
            self.s.pop("fehler", None)
            self.merken()
        sofort = jetzt != self.s["jetzt"]
        if laufend == ziel:
            if sofort:
                self.s["jetzt"] = jetzt
                self.merken()
            self.melden("aktuell", f"Version {ziel[:7]} ist aktuell")
            bereit = (ORDNER if PORTAINER else ZIEL) / "docker-compose.yml"
            if tag(behaelter(ICH)) not in (None, ziel) and bereit.is_file():
                self.selbst_ersetzen(ziel)
            return
        if not sofort and vorgabe.get("auto") is False:
            return self.melden("aus", f"Version {ziel[:7]} steht bereit, automatische Updates sind aus")
        if alter(WG_DATA / "abruf.ok") > ABRUF_FRISCH:
            return self.melden("wartet_zentrale", "Update wartet, bis die Zentrale wieder erreichbar ist")
        if not sofort:
            f = self.s.get("fehler") or {}
            if f and (f.get("zahl", 0) >= VERSUCHE or time.time() - f.get("zeit", 0) < PAUSE):
                return self.melden(f.get("code", "zurueck"))
            if time.time() - self.s.get("seit", 0) < RUHE + versatz():
                return self.melden("wartet_ruhe", f"Version {ziel[:7]} kommt in Kürze")
            if gespraeche():
                return self.melden("wartet_gespraech", f"Update auf {ziel[:7]} wartet auf das Ende der Gespräche")
        else:
            self.s["jetzt"] = jetzt
            self.s.pop("fehler", None)
            self.merken()
        try:
            self.aktualisieren(laufend, ziel)
        except Fehler as e:
            self.gescheitert(ziel, e.code)
            self.version = tag(behaelter(HAUPT))
            self.melden(e.code, str(e))
            self.zuletzt = (e.code, "")
            return
        self.version = ziel
        self.melden("aktuell", f"Version {ziel[:7]} ist aktuell")

    def gescheitert(self, ziel: str | None, code: str = "zurueck") -> None:
        zahl = (self.s.get("fehler") or {}).get("zahl", 0)
        # ein fehlendes Image oder Netz kann später da sein: nur gescheiterte Starts zählen gegen die Höchstzahl
        self.s["fehler"] = {"ziel": ziel, "code": code, "zahl": zahl + (code == "zurueck"), "zeit": time.time()}
        self.merken()


def versatz() -> int:
    """Wartezeit zusätzlich zu RUHE nach der Tunneladresse (10.99.0.2 → 0, .3 → VERSATZ, …)"""
    try:
        ip = json.loads((WG_DATA / "standort.json").read_text(encoding="utf-8")).get("wg_ip", "")
        return max(0, int(str(ip).rsplit(".", 1)[1]) - 2) * VERSATZ
    except (OSError, ValueError, IndexError, AttributeError):
        return 0


def nachfolger() -> int:
    time.sleep(2)
    for _ in range(5):
        try:
            compose("up", "-d", "--no-deps", "update")
            return 0
        except Fehler as e:
            log(f"Nachfolger: {e}")
            time.sleep(10)
    return 1


def main() -> int:
    if sys.argv[1:] == ["nachfolger"]:
        return nachfolger()
    ORDNER.mkdir(mode=0o700, parents=True, exist_ok=True)
    u = Updater()
    while True:
        try:
            u.runde()
        except Fehler as e:
            u.melden(e.code, str(e))
        except Exception as e:         # nie aufhören; nur der Typ, der Text könnte Werte der .env enthalten
            log(f"unerwarteter Fehler {type(e).__name__}")
        time.sleep(TAKT)


if __name__ == "__main__":
    sys.exit(main())
