"""Dienste-Agent (agent.py) mit Attrappen für docker, GitHub, Registry und Healthcheck.
Start: tests/run.sh test_agent"""
import io, json, os, sys, tarfile, tempfile, threading, time, urllib.parse
from pathlib import Path
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
os.environ.pop("TELRISE_QUELLE", None)
import agent

TOKEN = "test-token-123"
ALT = "a" * 40
NEU = "b" * 40
ENV = f"""# Anlage
HOST_IP=192.168.10.50
NETZ=172.30.5
AGENT_TOKEN={TOKEN}
IMAGE_PREFIX=ghcr.io/twiederh
IMAGE_TAG={ALT}

COMPOSE_PROFILES=
SIP_DOMAIN=192.168.10.50
WEB_PORT=8080
"""
COMPOSE_ALT = b"services:\n  web: {}\n  traefik: {}\n# alt\n"
COMPOSE_NEU = b"services:\n  web: {}\n  traefik: {}\n# neu\n"
TRAEFIK_ALT = b"entryPoints:\n  web: {}\n"
TRAEFIK_NEU = b"entryPoints:\n  web: {}\n# neu\n"


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


class Welt:
    """Anlagenordner und Attrappen; alle Aufrufe landen in self.log, docker-Aufrufe mit dem laufenden Auftrag."""

    def __init__(self, gesund=True, pull_rc=0):
        self.ziel = Path(tempfile.mkdtemp())
        (self.ziel / ".env").write_text(ENV)
        os.chmod(self.ziel / ".env", 0o600)
        (self.ziel / "docker-compose.yml").write_bytes(COMPOSE_ALT)
        (self.ziel / "traefik").mkdir()
        (self.ziel / "traefik" / "traefik.yml").write_bytes(TRAEFIK_ALT)
        self.log = []
        self.images, self.benutzt = [], set()      # docker image ls, davon in Benutzung
        self.gesund_ok = gesund
        self.pull_rc = pull_rc
        self.bild_fehlt = False        # docker image inspect: nicht da
        self.bild_pull_rc = 0          # docker pull <bild>
        self.fehlende = set()          # (bild, sha), die es nicht gibt
        self.tag_beim_pull = None
        self.tag_bei_sicherung = []
        self.vorige_beim_pull = None
        self.commits = [{"sha": NEU, "commit": {"message": "Neu", "committer": {"date": "2026-12-16T12:00:00Z"}}}]
        self.wurf = None               # docker-Aufruf, bei dem OSError fliegt (Prädikat auf args)
        self.nachfolger_rc = 0         # docker run -d (Nachfolger)
        self.einspielen_rc = 0         # docker run --rm … EINSPIELEN_SH
        self.registry_fehler = None    # Ausnahme, die registry() wirft
        self.alle_laufen = False       # docker compose ps: alle Dienste running (sonst asterisk exited)
        self.ps_folge = []             # docker compose ps: nacheinander diese Zustände je Dienst (dict), dann alle_laufen
        self.up_rc = []                # docker compose up: nacheinander diese Rückgabewerte, dann 0
        self.agent = agent.Agent(self.ziel, TOKEN, self.docker, self.github, self.registry,
                                 gesund=self.gesund, schlafen=lambda s: None)

    def _aktiv(self):
        a = getattr(self, "agent", None)
        return a.aktiv if a else None

    def env(self):
        return agent.env_lesen(self.ziel / ".env")

    def docker(self, args):
        self.log.append(("docker", list(args), self._aktiv()))
        time.sleep(0.002)              # damit verschränkte Aufträge auffallen würden
        if self.wurf and self.wurf(args):
            raise OSError("Platte voll")
        if args[:2] == ["run", "-d"]:
            return self.nachfolger_rc, "Nachfolger kaputt" if self.nachfolger_rc else "id"
        if args[:2] == ["run", "--rm"] and agent.EINSPIELEN_SH in args and self.einspielen_rc:
            return self.einspielen_rc, "einspielen kaputt"
        if args[:1] == ["run"] and agent.SICHERN_SH in args:
            self.tag_bei_sicherung.append(self.env()["IMAGE_TAG"])
            name = args[-1]
            with tarfile.open(self.ziel / "sicherungen" / name, "w:gz") as t:
                t.add(self.ziel / ".env", arcname="./.env")
                t.add(self.ziel / "docker-compose.yml", arcname="./docker-compose.yml")
                if (self.ziel / "traefik" / "traefik.yml").is_file():
                    t.add(self.ziel / "traefik" / "traefik.yml", arcname="./traefik.yml")
            return 0, ""
        if args[:2] == ["image", "ls"]:
            return 0, "\n".join(self.images) + "\n"
        if args[:2] == ["image", "rm"]:
            geht = [i for i in args[2:] if i not in self.benutzt]
            self.images = [i for i in self.images if i not in geht]
            return (1 if len(geht) < len(args) - 2 else 0), "".join(f"Untagged: {i}\nDeleted: sha256:{'0' * 64}\n" for i in geht)
        if args[:2] == ["image", "inspect"]:
            return (1, "No such image") if self.bild_fehlt else (0, "[]")
        if args[:1] == ["pull"]:
            return self.bild_pull_rc, "pull: nicht gefunden" if self.bild_pull_rc else ""
        if "pull" in args:
            self.tag_beim_pull = self.env()["IMAGE_TAG"]
            v = self.ziel / "agent" / "vorige.json"
            self.vorige_beim_pull = json.loads(v.read_text()) if v.exists() else None
            return self.pull_rc, "pull kaputt" if self.pull_rc else ""
        if "up" in args and self.up_rc:
            rc = self.up_rc.pop(0)
            return rc, "Error: bind: cannot assign requested address" if rc else ""
        if "ps" in args and (self.alle_laufen or self.ps_folge):
            zustaende = self.ps_folge.pop(0) if self.ps_folge else {}
            return 0, "\n".join(json.dumps({"ID": f"{i:012x}", "Service": d, "State": zustaende.get(d, "running"),
                                             "Status": "Up", "Health": ""})
                                 for i, d in enumerate(agent.DIENSTE, 1)) + "\n"
        if "ps" in args:
            return 0, ('{"ID":"0123456789ab","Service":"web","State":"running","Status":"Up 2 hours",'
                       '"Health":"healthy"}\n{"ID":"ba9876543210","Service":"asterisk","State":"exited",'
                       '"Status":"Exited (1)","Health":""}\n')
        if args[:1] == ["inspect"]:
            return 0, json.dumps([{"Id": "0123456789ab" + "0" * 52, "RestartCount": 2,
                                   "State": {"StartedAt": "2026-12-16T10:00:00Z"}}])
        if "logs" in args:
            return 0, "zeile 1\nzeile 2\n"
        return 0, ""

    def github(self, adresse):
        self.log.append(("github", adresse, self._aktiv()))
        if adresse.endswith("/installation/docker-compose.yml"):
            return COMPOSE_NEU
        if adresse.endswith("/installation/traefik/traefik.yml"):
            return TRAEFIK_NEU
        return json.dumps(self.commits).encode()

    def registry(self, bild, sha):
        self.log.append(("registry", (bild, sha), self._aktiv()))
        if self.registry_fehler:
            raise self.registry_fehler
        return (bild, sha) not in self.fehlende

    def gesund(self, url):
        self.log.append(("gesund", url, self._aktiv()))
        return self.gesund_ok

    def docker_aufrufe(self):
        """ohne das Auflegen vor einem Neustart (aufgelegt())"""
        return [e[1] for e in self.log if e[0] == "docker" and e[1][-1] != "channel request hangup all"]

    def aufgelegt(self):
        return [i for i, e in enumerate(self.log) if e[0] == "docker" and e[1][-1] == "channel request hangup all"]

    def liste_abrufe(self):
        return [e for e in self.log if e[0] == "github" and not e[1].endswith(".yml") and "/compare/" not in e[1]]

    def auffrischen_abwarten(self):
        f = self.agent._auffrischen
        if f:
            f.join(5)

    def anfrage(self, methode, pfad, body=None, token=TOKEN, roh=None):
        weg, _, qs = pfad.partition("?")
        daten = roh if roh is not None else (json.dumps(body).encode() if body is not None else b"")
        environ = {"REQUEST_METHOD": methode, "PATH_INFO": urllib.parse.unquote(weg), "QUERY_STRING": qs,
                   "wsgi.input": io.BytesIO(daten), "CONTENT_LENGTH": str(len(daten))}
        if token is not None:
            environ["HTTP_AUTHORIZATION"] = "Bearer " + token
        status = []
        antwort = b"".join(self.agent.app()(environ, lambda s, h: status.append(s)))
        return int(status[0].split()[0]), json.loads(antwort)

    def warten(self, aid, frist=10):
        ende = time.time() + frist
        while time.time() < ende:
            _, a = self.anfrage("GET", f"/auftrag/{aid}")
            if a.get("zustand") in ("fertig", "fehler"):
                return a
            time.sleep(0.01)
        raise AssertionError(f"Auftrag {aid} nicht fertig")


def compose(w, *args):
    return ["compose", "-p", "cme", "--project-directory", str(w.ziel), *args]


# --- feste Listen ---
check(agent.DIENSTE == ("web", "asterisk", "kamailio", "rtpengine", "relay", "wg", "sprache", "recorder", "whisper",
                        "cisco", "cisco-vpn", "ki-agent", "konferenz", "support", "traefik", "agent"), "DIENSTE")
check(agent.MODULE == {"sprache": "sprache", "aufzeichnung": "recorder", "abschrift": "whisper", "cisco": "cisco", "cisco-vpn": "cisco-vpn", "ki": "ki-agent", "videokonferenz": "konferenz"}, "MODULE")
check(agent.UMGEBUNG_ERLAUBT == ("SIP_DOMAIN", "TELRISE_PUBLIC_URL", "SMTP_HOST", "SMTP_PORT", "SMTP_USER",
                                 "SMTP_PASSWORD", "SMTP_FROM", "WHISPER_URL", "SIP_GW_NAME", "SIP_PUBLIC_DOMAIN",
                                 "VERWALTUNG_NETZE", "HOST_IP", "WEB_PORT", "SIP_PUBLIC_IP", "PUSH_ZENTRALE_URL",
                                 "KAMAILIO_LOG_LEVEL", "VM_WHISPER_MODEL", "STANDORTE", "WG_NETZ", "UPDATE_BRANCH",
                                 "APNS_BUNDLE_ID"),
      "UMGEBUNG_ERLAUBT (ab B2 mit Gateway und Netzen, seit Einstellungen-GUI alles aus der Oberfläche, Standort-Proxys)")
check(agent.UMGEBUNG_DIENSTE["STANDORTE"] == ("kamailio", "rtpengine", "wg")
      and agent.UMGEBUNG_DIENSTE["WG_NETZ"] == ("web", "kamailio", "rtpengine", "wg"), "UMGEBUNG_DIENSTE: Standort-Proxys")
check(set(agent.UMGEBUNG_DIENSTE) == set(agent.UMGEBUNG_ERLAUBT)
      and all(set(d) <= set(agent.DIENSTE) - {"agent"} for d in agent.UMGEBUNG_DIENSTE.values()),
      "UMGEBUNG_DIENSTE: jeder Schlüssel, nur bekannte Dienste")
check(agent.UMGEBUNG_DIENSTE["HOST_IP"] == ("web", "asterisk", "kamailio", "rtpengine", "cisco-vpn")
      and agent.UMGEBUNG_DIENSTE["SMTP_PASSWORD"] == ("web", "asterisk", "recorder")
      and agent.UMGEBUNG_DIENSTE["VM_WHISPER_MODEL"] == ("whisper",), "UMGEBUNG_DIENSTE wie in der Compose-Datei")
# Compose-Datei der Installation: jeder Schlüssel kommt dort vor, die Vorgaben stimmen
_compose = (Path(ROOT) / "installation" / "docker-compose.yml").read_text()
for k in agent.UMGEBUNG_ERLAUBT:
    check(k == "UPDATE_BRANCH" or "${" + k in _compose,   # UPDATE_BRANCH liest der Agent selbst aus der .env
          f"{k} kommt in installation/docker-compose.yml vor")
for k, v in agent.UMGEBUNG_STANDARD.items():
    check(k == "UPDATE_BRANCH" or "${" + k + ":-" + v + "}" in _compose, f"Vorgabe {k}={v} wie in der Compose-Datei")

# --- umgebung_pruefen ---
for k, v in (("HOST_IP", "0.0.0.0"), ("HOST_IP", "127.0.0.1"), ("HOST_IP", "abc"), ("HOST_IP", ""),
             ("HOST_IP", "224.0.0.1"), ("HOST_IP", "fe80::1"), ("SIP_PUBLIC_IP", "1.2.3"),
             ("WEB_PORT", "80"), ("WEB_PORT", "abc"), ("WEB_PORT", "70000"), ("WEB_PORT", "5060"),
             ("WEB_PORT", "40100"), ("WEB_PORT", "1000"), ("SMTP_PORT", "0"), ("SMTP_PORT", "x"),
             ("TELRISE_PUBLIC_URL", "ftp://x"), ("TELRISE_PUBLIC_URL", "https://"), ("TELRISE_PUBLIC_URL", "https://a b"),
             ("PUSH_ZENTRALE_URL", "push.beispiel.test"), ("APNS_BUNDLE_ID", "ohnepunkt"), ("APNS_BUNDLE_ID", "a.b c"), ("KAMAILIO_LOG_LEVEL", "9"),
             ("KAMAILIO_LOG_LEVEL", "x"), ("VM_WHISPER_MODEL", "huge"), ("SMTP_FROM", "ohne-at"),
             ("SIP_DOMAIN", ""), ("SIP_DOMAIN", "a b"), ("SIP_DOMAIN", "-x.test"), ("SMTP_HOST", "a_b c"),
             ("SIP_GW_NAME", "*.beispiel.test"), ("VERWALTUNG_NETZE", "10.0.0.0/33"), ("SMTP_PASSWORD", "it's"),
             ("SMTP_USER", "a\nb"), ("STANDORTE", "ja"), ("STANDORTE", "2"), ("WG_NETZ", "10.99"),
             ("WG_NETZ", "10.99.0.0"), ("WG_NETZ", "10.99.256"), ("WG_NETZ", "8.8.8"), ("WG_NETZ", "172.32.0"),
             ("WG_NETZ", "100.64.0"), ("WG_NETZ", "10.099.0"), ("WG_NETZ", "10.99.0/24")):
    try:
        agent.umgebung_pruefen(k, v)
        check(False, f"umgebung_pruefen {k}={v!r} abgelehnt")
    except ValueError as e:
        check(bool(str(e)), f"umgebung_pruefen {k}={v!r} abgelehnt ({e})")
for k, v, soll in (("HOST_IP", " 192.168.10.60 ", "192.168.10.60"), ("SIP_PUBLIC_IP", "", ""),
                   ("WEB_PORT", 8081, "8081"), ("SMTP_PORT", "465", "465"),
                   ("TELRISE_PUBLIC_URL", "https://anlage.beispiel.test/", "https://anlage.beispiel.test"),
                   ("TELRISE_PUBLIC_URL", "", ""), ("PUSH_ZENTRALE_URL", "https://push.beispiel.test:8443/x",
                                                "https://push.beispiel.test:8443/x"),
                   ("KAMAILIO_LOG_LEVEL", "-1", "-1"), ("VM_WHISPER_MODEL", "medium", "medium"),
                   ("SMTP_FROM", "Anlage <anlage@beispiel.test>", "Anlage <anlage@beispiel.test>"),
                   ("SIP_DOMAIN", "Anlage.Beispiel.test", "anlage.beispiel.test"),
                   ("SIP_DOMAIN", "192.168.10.50", "192.168.10.50"), ("SMTP_HOST", "", ""),
                   ("SMTP_PASSWORD", "a$b #c", "a$b #c"), ("VERWALTUNG_NETZE", " 10.0.0.0/8 , 192.168.10.0/24",
                                                            "10.0.0.0/8,192.168.10.0/24"),
                   ("STANDORTE", "1", "1"), ("STANDORTE", " 0 ", ""), ("STANDORTE", "", ""), ("STANDORTE", 1, "1"),
                   ("WG_NETZ", "", "10.99.0"), ("WG_NETZ", " 10.98.7 ", "10.98.7"), ("WG_NETZ", "172.31.255", "172.31.255"),
                   ("WG_NETZ", "192.168.200", "192.168.200")):
    check(agent.umgebung_pruefen(k, v) == soll, f"umgebung_pruefen {k}={v!r} → {soll!r}")
try:
    agent.umgebung_pruefen("FOO", "1")
    check(False, "umgebung_pruefen: unbekannter Schlüssel")
except ValueError:
    check(True, "umgebung_pruefen: unbekannter Schlüssel abgelehnt")

# --- wg ruht ohne Standorte gewollt (Exit 0), sonst muss er laufen ---
_g = agent.Agent._laeuft_wie_gewollt
check(_g({"dienst": "wg", "zustand": "exited", "status": "Exited (0) 3 seconds ago"}, {})
      and not _g({"dienst": "wg", "zustand": "exited", "status": "Exited (1) 3 seconds ago"}, {})
      and not _g({"dienst": "wg", "zustand": "running", "status": "Up"}, {"STANDORTE": ""})
      and _g({"dienst": "wg", "zustand": "running", "status": "Up"}, {"STANDORTE": "1"})
      and not _g({"dienst": "wg", "zustand": "exited", "status": "Exited (0) 3 seconds ago"}, {"STANDORTE": "1"})
      and not _g({"dienst": "kamailio", "zustand": "exited", "status": "Exited (0) 1 second ago"}, {}),
      "_laeuft_wie_gewollt: wg ohne Standorte Exit 0, mit Standorte running, andere immer running")

# --- env_lesen / env_setzen ---
w = Welt()
p = w.ziel / "probe.env"
p.write_text("# Kopf\nA=1\n\n  # eingerückt\nB='x y'\nC=\"q\"\nD=wert # Kommentar\nA=doppelt\n")
check(agent.env_lesen(p) == {"A": "doppelt", "B": "x y", "C": "q", "D": "wert"}, "env_lesen: Quotes, Kommentare")
agent.env_setzen(p, {"B": "neu", "E": "a$b #c"})
check(p.read_text() == "# Kopf\nA=1\n\n  # eingerückt\nB=neu\nC=\"q\"\nD=wert # Kommentar\nA=doppelt\nE='a$b #c'\n",
      "env_setzen: Reihenfolge und Kommentare bleiben, neuer Schlüssel am Ende, Sonderzeichen in Hochkommas")
check(agent.env_lesen(p)["E"] == "a$b #c", "env_setzen: Wert zurückgelesen")
check(oct(p.stat().st_mode & 0o777) == "0o600", "env_setzen: Rechte 0600")
for schlecht in ({"B": "a\nb"}, {"B": "a\rb"}, {"B": "it's"}, {"1X": "a"}):
    vorher = p.read_text()
    try:
        agent.env_setzen(p, schlecht)
        check(False, f"env_setzen lehnt {schlecht!r} ab")
    except ValueError:
        check(p.read_text() == vorher, f"env_setzen lehnt {schlecht!r} ab, Datei unverändert")

# --- Token ---
for token, was in ((None, "fehlt"), ("falsch", "falsch"), ("", "leer")):
    s, _ = w.anfrage("GET", "/status", token=token)
    check(s == 401, f"Token {was}: 401")
    s, _ = w.anfrage("POST", "/neustart/web", token=token)
    check(s == 401, f"Token {was}: Neustart 401")
check(w.docker_aufrufe() == [], "ohne Token kein docker-Aufruf")
leer = agent.Agent(w.ziel, "", w.docker, w.github, w.registry)
environ = {"REQUEST_METHOD": "GET", "PATH_INFO": "/status", "HTTP_AUTHORIZATION": "Bearer ",
           "wsgi.input": io.BytesIO(b"")}
st = []
leer.app()(environ, lambda s, h: st.append(s))
check(st[0].startswith("401"), "Agent ohne eigenes Token: alles 401")

# --- Protokoll ---
for pfad in ("/protokoll/unbekannt", "/protokoll/..%2Fx", "/protokoll/../x", "/protokoll/web/../agent",
             "/protokoll/", "/neustart/unbekannt", "/neustart/..%2Fweb"):
    s, _ = w.anfrage("POST" if pfad.startswith("/neustart") else "GET", pfad)
    check(s == 400, f"{pfad}: 400")
s, _ = w.anfrage("GET", "/protokoll/web?zeilen=abc")
check(s == 400, "zeilen keine Zahl: 400")
check(w.docker_aufrufe() == [], "unbekannte Dienste: kein docker-Aufruf")
s, r = w.anfrage("GET", "/protokoll/web?zeilen=5000")
check(s == 200 and r["zeilen"] == 2000 and r["text"] == "zeile 1\nzeile 2\n", "zeilen auf 2000 begrenzt")
check(w.docker_aufrufe()[-1] == ["compose", "-p", "cme", "--project-directory", str(w.ziel), "logs", "--no-color",
                                 "--tail", "2000", "web"], "logs-Aufruf als Argumentliste")
s, _ = w.anfrage("GET", "/protokoll/kamailio")
check(w.docker_aufrufe()[-1][-3:] == ["--tail", "200", "kamailio"], "ohne zeilen: 200")

# --- Neustart ---
s, _ = w.anfrage("POST", "/neustart/asterisk")
check(s == 200 and w.docker_aufrufe()[-1] == compose(w, "restart", "asterisk"), "Neustart: compose restart")
s, _ = w.anfrage("GET", "/neustart/asterisk")
check(s == 405, "Neustart per GET: 405")
s, _ = w.anfrage("GET", "/gibtsnicht")
check(s == 404, "unbekannter Aufruf: 404")

# --- Module ---
env_vorher = (w.ziel / ".env").read_text()
n = len(w.log)
for body in ({"an": ["sprache", "x"]}, {"an": "sprache"}, {"an": [1]}, {}):
    s, _ = w.anfrage("PUT", "/module", body)
    check(s == 400, f"Module {body}: 400")
s, _ = w.anfrage("PUT", "/module", roh=b"kein json")
check(s == 400, "Module mit kaputtem JSON: 400")
check(len(w.log) == n and (w.ziel / ".env").read_text() == env_vorher, "ungültige Module: nichts geändert")
s, r = w.anfrage("PUT", "/module", {"an": ["sprache", "abschrift", "sprache"]})
check(s == 200 and r["module"] == ["sprache", "abschrift"], "Module gesetzt")
check(w.env()["COMPOSE_PROFILES"] == "sprache,abschrift", ".env: COMPOSE_PROFILES=sprache,abschrift")
check((w.ziel / ".env").read_text() == env_vorher.replace("COMPOSE_PROFILES=\n", "COMPOSE_PROFILES=sprache,abschrift\n")
      + "WHISPER_URL=http://whisper:9000\n", ".env: übrige Zeilen unverändert, Abschrift an: WHISPER_URL gesetzt")
check(w.docker_aufrufe()[-1] == compose(w, "up", "-d", "--remove-orphans", "--no-deps", "asterisk", "sprache", "whisper"),
      "Module: up -d nur mit neuen Modulen und Lesern von WHISPER_URL (nicht web, recorder ist aus)")
KERN_OHNE_AGENT = ["web", "asterisk", "kamailio", "rtpengine", "relay", "traefik"]
# Dienst wg (Standort-Proxy) nur, wenn die geltende Compose-Datei ihn kennt
_alt = (w.ziel / "docker-compose.yml").read_bytes()
(w.ziel / "docker-compose.yml").write_bytes(_alt + b"  wg: {}\n")
check(w.agent._dienste_ohne_agent({}) == ["web", "asterisk", "kamailio", "rtpengine", "relay", "wg", "traefik"],
      "Compose mit wg: wg nach relay in der Dienstliste")
(w.ziel / "docker-compose.yml").write_bytes(_alt)
check(w.agent._dienste_ohne_agent({}) == KERN_OHNE_AGENT, "Compose ohne wg: Dienstliste wie bisher")
s, _ = w.anfrage("PUT", "/module", {"an": ["sprache"]})
check(w.docker_aufrufe()[-2:] == [compose(w, "up", "-d", "--remove-orphans", "--no-deps", "asterisk"),
                                  compose(w, "rm", "-f", "-s", "whisper")], "Modul aus: Dienst wird entfernt, Asterisk neu")
check(w.env()["WHISPER_URL"] == "", "Abschrift aus: WHISPER_URL leer")
vorher = (w.ziel / ".env").read_text()
s, _ = w.anfrage("PUT", "/module", {"an": []})
check(s == 200 and (w.ziel / ".env").read_text() == vorher.replace("COMPOSE_PROFILES=sprache\n", "COMPOSE_PROFILES=\n"),
      "WHISPER_URL nur bei Änderung geschrieben")
check(w.docker_aufrufe()[-1] == compose(w, "rm", "-f", "-s", "sprache")
      and not any(x[5:7] == ["up", "-d"] for x in w.docker_aufrufe()[-2:-1]), "nur ausschalten: kein up -d")
s, _ = w.anfrage("PUT", "/module", {"an": ["abschrift"]})
check(s == 200 and w.env()["WHISPER_URL"] == "http://whisper:9000", "{an: [abschrift]}: WHISPER_URL=http://whisper:9000")
s, _ = w.anfrage("PUT", "/module", {"an": []})
check(s == 200 and w.env()["WHISPER_URL"] == "" and "WHISPER_URL=\n" in (w.ziel / ".env").read_text(), "{an: []}: WHISPER_URL=")
s, _ = w.anfrage("PUT", "/module", {"an": ["sprache"]})

# --- Umgebung ---
env_vorher = (w.ziel / ".env").read_text()
n = len(w.log)
for body in ({"SMTP_HOST": "a\nb"}, {"FOO": "1"}, {"SMTP_HOST": "ok", "IMAGE_TAG": NEU}, {}, {"SMTP_PORT": True},
             {"SMTP_PASSWORD": "it's"}, {"SMTP_HOST": ["x"]}):
    s, _ = w.anfrage("PUT", "/umgebung", body)
    check(s == 400, f"Umgebung {body}: 400")
check(len(w.log) == n and (w.ziel / ".env").read_text() == env_vorher, "ungültige Umgebung: nichts geändert")
w.alle_laufen = True
m = len(w.docker_aufrufe())
s, r = w.anfrage("PUT", "/umgebung", {"SMTP_HOST": "smtp.beispiel.test", "SMTP_PORT": 587, "SIP_DOMAIN": "anlage.test"})
check(s == 202 and r.get("auftrag"), "Umgebung gültig: 202 mit Auftrag")
a = w.warten(r["auftrag"])
check(a["zustand"] == "fertig" and a["art"] == "umgebung"
      and a.get("schluessel") == ["SMTP_HOST", "SIP_DOMAIN"], f"Umgebung: Auftrag fertig, SMTP_PORT = Vorgabe zählt nicht ({a})")
check((w.ziel / ".env").read_text() == env_vorher.replace("SIP_DOMAIN=192.168.10.50", "SIP_DOMAIN=anlage.test")
      + "SMTP_HOST=smtp.beispiel.test\n", "Umgebung: Werte in .env, andere Zeilen unverändert")
check(compose(w, "up", "-d", "--no-deps", "web", "asterisk", "kamailio") in w.docker_aufrufe()
      and not any(x[5:7] == ["up", "-d"] and "relay" in x for x in w.docker_aufrufe()[m:]),
      "Umgebung: up -d --no-deps nur mit den betroffenen Diensten")
w.alle_laufen = False

# --- 409, solange ein Auftrag läuft ---
w.agent._sperre.acquire()
s, _ = w.anfrage("PUT", "/module", {"an": []})
s2, _ = w.anfrage("POST", "/neustart/web")
w.agent._sperre.release()
check(s == 409 and s2 == 409 and "COMPOSE_PROFILES=sprache\n" in (w.ziel / ".env").read_text(),
      "Auftrag läuft: Module und Neustart 409")

# --- Status ---
w.commits = [{"sha": NEU, "commit": {"message": "Neu\n\nText", "committer": {"date": "2026-12-16T12:00:00Z"}}}]
n_liste = len(w.liste_abrufe())
s, r = w.anfrage("GET", "/status")
check(r["neuer"] is None and r.get("versionen_laden") is True, "Status: ohne Versionsliste kein Warten, Abruf im Hintergrund")
w.auffrischen_abwarten()
check(len(w.liste_abrufe()) == n_liste + 1, "Status: Versionsliste einmal im Hintergrund geholt")
s, r = w.anfrage("GET", "/status")
check(len(w.liste_abrufe()) == n_liste + 1 and not r.get("versionen_laden"), "Status: danach aus dem Zwischenspeicher")
d = {x["dienst"]: x for x in r["dienste"]}
check(s == 200 and r["version"] == ALT and r["module"] == ["sprache"] and r["frei"] > 0, "Status: Version, Module, Platz")
check(d["web"]["zustand"] == "running" and d["web"]["neustarts"] == 2 and d["web"]["start"] == "2026-12-16T10:00:00Z",
      "Status: Dienst mit Start und Neustarts")
check(d["asterisk"]["zustand"] == "exited" and d["kamailio"]["zustand"] == "fehlt" and d["sprache"]["zustand"] == "fehlt"
      and "whisper" not in d, "Status: fehlende Dienste, ausgeschaltete Module nicht")
check(r["neuer"] == {"sha": NEU, "datum": "2026-12-16T12:00:00Z", "titel": "Neu"}, "Status: neuere Version")

# --- versionen ---
w.commits = [
    {"sha": "c" * 40, "commit": {"message": "drei", "committer": {"date": "3"}}},
    {"sha": "d" * 40, "commit": {"message": "zwei", "committer": {"date": "2"}}},
    {"sha": "kaputt", "commit": {"message": "x"}},
    {"sha": "e" * 40, "commit": {"message": "eins\nmehr", "author": {"date": "1"}}},
]
w.fehlende = {("telrise-recorder", "d" * 40)}
v = agent.versionen(w.github, w.registry, agent.BILDER)
check([x["sha"] for x in v] == ["c" * 40, "e" * 40], "versionen: Commit mit fehlendem Image übersprungen")
check(v[1] == {"sha": "e" * 40, "datum": "1", "titel": "eins"}, "versionen: Datum und Titel")
check(agent.versionen_adresse("telefon").endswith("commits?sha=telefon&per_page=30"), "versionen: Branch telefon")
check(agent.umgebung_pruefen("UPDATE_BRANCH", "telefon") == "telefon", "UPDATE_BRANCH: telefon erlaubt")
try:
    agent.umgebung_pruefen("UPDATE_BRANCH", "fremd")
    check(False, "UPDATE_BRANCH: fremder Branch abgelehnt")
except ValueError:
    check(True, "UPDATE_BRANCH: fremder Branch abgelehnt")
check(w.liste_abrufe()[-1][1] == "https://api.github.com/repos/Twiederh/telrise/commits?sha=main&per_page=30", "versionen: GitHub-API")
try:
    agent.umgebung_pruefen("SMTP_PASSWORD", "x\\")
    check(False, "Wert mit \\ am Ende abgelehnt (Compose läse die nächsten Zeilen mit)")
except ValueError:
    check(True, "Wert mit \\ am Ende abgelehnt (Compose läse die nächsten Zeilen mit)")
_vergleich, _orig = {}, w.agent.github
w.agent.github = lambda a: json.dumps(_vergleich).encode() if "/compare/" in a else _orig(a)
for _vergleich, soll in (({"status": "ahead", "behind_by": 0}, True), ({"status": "diverged", "behind_by": 2}, False)):
    check(w.agent._auf_branch("9" * 40, alte=True) is soll, f"Sicherung mit alter Version: {_vergleich['status']}")
check(w.agent._auf_branch("9" * 40) is False, "Update: nur die letzten Commits")
w.agent.github = _orig
w.commits = [{"sha": f"{i:040x}", "commit": {"message": str(i)}} for i in range(1, 31)]
check(len(agent.versionen(w.github, w.registry, agent.BILDER)) == 20, "versionen: höchstens 20")

# --- Sperren (fail2ban im Kamailio-Container) ----------------------------------------------------------------
s, r = w.anfrage("GET", "/sperren")
check(s == 502 and "fail2ban" in r["fehler"], "GET /sperren: Kamailio ohne f2b_stand.py")
echt, w.agent.docker = w.agent.docker, lambda args: (0, 'level=warning\n{"an": true, "sperren": []}\n') if "/usr/local/bin/f2b_stand.py" in args else (1, "")
check(w.anfrage("GET", "/sperren") == (200, {"an": True, "sperren": []}), "GET /sperren: Meldungen von Compose davor stören nicht")
w.agent.docker = echt

n_liste = len(w.liste_abrufe())
s, r = w.anfrage("GET", "/versionen")
check(s == 200 and r["aktuell"] == ALT and len(w.liste_abrufe()) == n_liste, "GET /versionen: aus dem Zwischenspeicher")
s, r = w.anfrage("GET", "/versionen?frisch=1")
check(s == 200 and len(r["versionen"]) == 20 and len(w.liste_abrufe()) == n_liste + 1, "GET /versionen?frisch=1: neu geholt")
zeit, liste = w.agent._versionen
w.agent._versionen = (zeit - agent.VERSIONEN_CACHE - 1, liste)
s, r = w.anfrage("GET", "/versionen")
check(s == 200 and len(w.liste_abrufe()) == n_liste + 2, "GET /versionen: nach 10 min neu geholt")
w.registry_fehler = agent.Fehler("Registry nicht erreichbar (HTTP 429)")
s, r = w.anfrage("GET", "/versionen?frisch=1")
check(s == 502 and "HTTP 429" in r["fehler"], "GET /versionen: Registry-Fehler gemeldet, keine kürzere Liste")
check(agent.VERSIONEN_CACHE == 600, "Zwischenspeicher 10 min")
w.registry_fehler = None
os.environ["TELRISE_QUELLE"] = "/quelle"
check(agent.versionen_adresse() == "/quelle/versionen.json"
      and agent.compose_adresse(NEU) == f"/quelle/{NEU}/docker-compose.yml", "TELRISE_QUELLE ersetzt GitHub")
del os.environ["TELRISE_QUELLE"]
check(agent.compose_adresse(NEU)
      == f"https://raw.githubusercontent.com/Twiederh/telrise/{NEU}/installation/docker-compose.yml", "Compose-Adresse")

# --- Update gelingt ---
w = Welt()
for body in ({"version": "abc"}, {"version": NEU.upper()}, {}):
    s, _ = w.anfrage("POST", "/update", body)
    check(s == 400, f"Update {body}: 400")
s, r = w.anfrage("POST", "/update", {"version": ALT})
check(s == 400 and r["fehler"] == "Diese Version läuft bereits.", "Update auf laufende Version: 400")
check(json.loads((w.ziel / "agent" / "auftraege.json").read_text()) == [] and not w.log,
      "abgelehnte Updates: kein Auftrag, kein Aufruf")
s, r = w.anfrage("POST", "/update", {"version": "f" * 40})
a = w.warten(r["auftrag"])
check(s == 202 and a["zustand"] == "fehler" and a["meldung"] == "Unbekannte Version (nicht auf main)",
      f"Update auf Commit außerhalb von main: Auftrag scheitert ({a['meldung']})")
check(w.docker_aufrufe() == [] and not any(e[0] == "registry" for e in w.log), "… ohne docker und Registry")
w.fehlende = {("telrise-kamailio", NEU)}
s, r = w.anfrage("POST", "/update", {"version": NEU})
a = w.warten(r["auftrag"])
check(a["zustand"] == "fehler" and a["meldung"] == "Für diese Version fehlen Images: telrise-kamailio" and not w.docker_aufrufe(),
      f"Update auf Commit mit fehlendem Image: Auftrag scheitert ohne docker ({a['meldung']})")
w.fehlende = set()
w.registry_fehler = agent.Fehler("Registry nicht erreichbar (HTTP 503)")
s, r = w.anfrage("POST", "/update", {"version": NEU})
a = w.warten(r["auftrag"])
check(a["zustand"] == "fehler" and "HTTP 503" in a["meldung"] and not w.docker_aufrufe(),
      f"Update: Registry gestört → Abbruch ohne Eingriff ({a['meldung']})")
w.registry_fehler = None
# Antwort sofort, Prüfungen im Auftrag; zweiter Klick → 409
w.log.clear()
w.agent._sperre.acquire()
s, r = w.anfrage("POST", "/update", {"version": NEU})
s2, r2 = w.anfrage("POST", "/update", {"version": NEU})
s3, r3 = w.anfrage("POST", "/zurueck")
ohne_abruf = not w.log
w.agent._sperre.release()
check(s == 202 and ohne_abruf, "Update antwortet sofort mit Auftrag, ohne GitHub und Registry in der Anfrage")
check(s2 == 409 and r2["fehler"] == "Ein Update, Zurück oder Einspielen läuft bereits." and s3 == 409, "zweiter Klick: 409, kein zweiter Auftrag")
a = w.warten(r["auftrag"])
check(len([x for x in w.agent._auftraege if x["art"] == "update" and x["zustand"] not in ("fehler",)]) == 1,
      "nur ein Update-Auftrag")
registry_shas = {e[1][1] for e in w.log if e[0] == "registry"}
check(registry_shas == {NEU} and len([e for e in w.log if e[0] == "registry"]) == len(agent.BILDER),
      "Update prüft Images nur für die gewählte Version")
check(len(w.liste_abrufe()) == 1, "Update: Liste ohne Zwischenspeicher einmal frisch geholt")
check(a["zustand"] == "fertig" and a["art"] == "update", f"Update fertig ({a['meldung']})")
reihe = []
for art, x, _ in w.log:
    if art == "docker" and x[:1] == ["compose"] and "exec" in x and "-c" in x:
        reihe.append("vacuum")
    elif art == "docker" and x[:1] == ["run"] and agent.SICHERN_SH in x:
        reihe.append("sicherung")
    elif art == "github" and x.endswith("/docker-compose.yml"):
        reihe.append("compose-datei")
    elif art == "docker" and "pull" in x:
        reihe.append("pull")
    elif art == "docker" and x[5:7] == ["up", "-d"]:
        reihe.append("up")
    elif art == "gesund":
        reihe.append("gesund")
    elif art == "docker" and x[:2] == ["run", "-d"]:
        reihe.append("nachfolger")
check(reihe == ["vacuum", "sicherung", "compose-datei", "pull", "up", "gesund", "up", "nachfolger"], f"Update-Reihenfolge {reihe}")
check(oct((w.ziel / "sicherungen").stat().st_mode & 0o777) == "0o700"
      and all(oct(p_.stat().st_mode & 0o777) == "0o600" for p_ in (w.ziel / "sicherungen").iterdir()),
      "Sicherungen: Ordner 0700, Archive 0600")
check(w.tag_bei_sicherung == [ALT] and w.tag_beim_pull == NEU, "Sicherung mit altem Tag, pull mit neuem IMAGE_TAG")
check(w.vorige_beim_pull and w.vorige_beim_pull["unterbrochen"] is True and w.vorige_beim_pull["tag"] == ALT
      and w.vorige_beim_pull["sicherung"].endswith("-aaaaaaa.tar.gz"), "Zwischenstand vor dem ersten Eingriff gemerkt")
check(not any("agent" in x for x in w.docker_aufrufe() if "up" in x), "agent steht in keiner up-Liste")
up = [x for x in w.docker_aufrufe() if x[5:7] == ["up", "-d"]][0]
check(up == compose(w, "up", "-d", "web", "asterisk", "kamailio", "rtpengine", "relay", "traefik"), "up -d ohne agent")
check([e[1] for e in w.log if e[0] == "gesund"] == ["http://172.30.5.11:8080/healthz"], "Healthcheck an .11:8080")
check([e[1] for e in w.log if e[0] == "github" and e[1].endswith(".yml")]
      == [f"https://raw.githubusercontent.com/Twiederh/telrise/{NEU}/installation/docker-compose.yml",
          f"https://raw.githubusercontent.com/Twiederh/telrise/{NEU}/installation/traefik/traefik.yml"],
      "Compose-Datei und Traefik-Konfiguration des SHA geladen")
check((w.ziel / "docker-compose.yml").read_bytes() == COMPOSE_NEU and w.env()["IMAGE_TAG"] == NEU
      and (w.ziel / "traefik" / "traefik.yml").read_bytes() == TRAEFIK_NEU,
      "neue Compose-Datei, Traefik-Konfiguration und IMAGE_TAG bleiben")
nach = [x for x in w.docker_aufrufe() if x[:2] == ["run", "-d"]][0]
check(nach[-4:] == [f"ghcr.io/twiederh/telrise:{NEU}", "python3", "agent.py", "--nachfolger"]
      and f"TELRISE_ZIEL={w.ziel}" in nach, "Nachfolger mit neuem Image")
sich = [x for x in w.docker_aufrufe() if x[:1] == ["run"] and agent.SICHERN_SH in x][0]
check(all(f"cme_{v}:/q/{v}:ro" in sich for v in ("config", "softphone", "kamailio", "asterisk", "spool"))
      and f"ghcr.io/twiederh/telrise:{ALT}" in sich and f"{w.ziel}/sicherungen:/z" in sich,
      "Sicherung: Volumes nur lesend, laufendes Image")
check(f"{w.ziel}/traefik/traefik.yml:/q/traefik.yml:ro" in sich, "Sicherung: Traefik-Konfiguration dabei")
check(agent.SICHERN_SH.startswith("umask 077") and "tar -czf" in agent.SICHERN_SH and agent.SICHERUNG_NAME.fullmatch(sich[-1]),
      "Sicherung: tar mit umask 077, Name als Argument")
vac = [x for x in w.docker_aufrufe() if "exec" in x][0]
check(vac[:9] == compose(w, "exec", "-T", "web", "python") and "VACUUM INTO" in vac[-1], "VACUUM INTO per compose exec")
check(compose(w, "exec", "-T", "web", "rm", "-f", "/data/asterisk/sicherung.db") in w.docker_aufrufe(),
      "Kopie der Datenbank danach gelöscht")
vorige = json.loads((w.ziel / "agent" / "vorige.json").read_text())
check(vorige["tag"] == ALT and vorige["unterbrochen"] is False and vorige["sicherung"] == a["schritte"][3].removeprefix("Sicherung "),
      "vorige Version gemerkt")
check(json.loads((w.ziel / "agent" / "auftraege.json").read_text())[-1]["zustand"] == "fertig", "auftraege.json")
s, r = w.anfrage("GET", "/status")
check(r["zurueck_moeglich"] is True, "Status: zurück möglich")

# --- Zurück nach gelungenem Update ---
n = len(w.docker_aufrufe())
s, r = w.anfrage("POST", "/zurueck")
a = w.warten(r["auftrag"])
check(a["zustand"] == "fertig", f"Zurück fertig ({a['meldung']})")
neu_aufrufe = w.docker_aufrufe()[n:]
check(neu_aufrufe[0] == ["image", "inspect", f"ghcr.io/twiederh/telrise:{ALT}"], "Zurück: zuerst Image der Zielversion geprüft")
neu_aufrufe = neu_aufrufe[1:]
check(any(w.log[j][0] == "docker" and "stop" in w.log[j][1] for j in range(w.aufgelegt()[-1] + 1, len(w.log))), "Zurück: vorher Gespräche aufgelegt")
check(neu_aufrufe[0] == compose(w, "stop", "web", "asterisk", "kamailio", "rtpengine", "relay", "traefik"), "Zurück: erst anhalten")
check(neu_aufrufe[1][:2] == ["run", "--rm"] and neu_aufrufe[1][-5:-1] == ["sh", "-c", agent.EINSPIELEN_SH, "sh"]
      and "cme_config:/q/config" in neu_aufrufe[1], "Zurück: Sicherung eingespielt")
check(f"ghcr.io/twiederh/telrise:{ALT}" in neu_aufrufe[1] and not any(NEU in x for x in neu_aufrufe[1]),
      "Zurück: Einspielen mit dem Image der Version aus der Sicherung (alt), nicht dem laufenden (neu)")
check((w.ziel / "docker-compose.yml").read_bytes() == COMPOSE_ALT and w.env()["IMAGE_TAG"] == ALT
      and oct((w.ziel / ".env").stat().st_mode & 0o777) == "0o600", "Zurück: alte Compose-Datei und alter Tag")
check((w.ziel / "traefik" / "traefik.yml").read_bytes() == TRAEFIK_ALT, "Zurück: alte Traefik-Konfiguration")
check(neu_aufrufe[2] == compose(w, "up", "-d", "web", "asterisk", "kamailio", "rtpengine", "relay", "traefik")
      and neu_aufrufe[-1][:2] == ["run", "-d"] and f"telrise:{ALT}" in neu_aufrufe[-1][-4],
      "Zurück: Start und Agent auf alter Version")
s, _ = w.anfrage("POST", "/zurueck")
check(s == 409, "zweites Zurück: 409")
check(oct((w.ziel / "agent").stat().st_mode & 0o777) == "0o700", "Ordner agent 0700")

# --- Zurück: Image der Zielversion vor dem Anhalten sicherstellen ---
def nach_update(**felder):
    w = Welt()
    s, r = w.anfrage("POST", "/update", {"version": NEU})
    check(w.warten(r["auftrag"])["zustand"] == "fertig", "Update vor dem Zurück")
    for k, v in felder.items():
        setattr(w, k, v)
    return w, len(w.docker_aufrufe())

w, n = nach_update(bild_fehlt=True, bild_pull_rc=1)
s, r = w.anfrage("POST", "/zurueck")
a = w.warten(r["auftrag"])
neu_aufrufe = w.docker_aufrufe()[n:]
check(a["zustand"] == "fehler" and f"Image der Version {ALT[:7]} nicht verfügbar, nichts angehalten" in a["meldung"],
      f"Zurück ohne Image: Fehler gemeldet ({a['meldung']})")
check(["pull", f"ghcr.io/twiederh/telrise:{ALT}"] in neu_aufrufe, "Zurück ohne Image: pull versucht")
check(not any("stop" in x for x in neu_aufrufe) and not any(agent.EINSPIELEN_SH in x for x in neu_aufrufe),
      "Zurück ohne Image: nichts angehalten, nichts eingespielt")
check(w.env()["IMAGE_TAG"] == NEU, "Zurück ohne Image: Version bleibt")

w, n = nach_update(bild_fehlt=True)
s, r = w.anfrage("POST", "/zurueck")
a = w.warten(r["auftrag"])
neu_aufrufe = w.docker_aufrufe()[n:]
i_pull = neu_aufrufe.index(["pull", f"ghcr.io/twiederh/telrise:{ALT}"])
i_stop = next(i for i, x in enumerate(neu_aufrufe) if "stop" in x)
check(a["zustand"] == "fertig" and i_pull < i_stop, "Zurück: fehlendes Image erst geladen, dann angehalten")

w, n = nach_update()
s, r = w.anfrage("POST", "/zurueck")
w.warten(r["auftrag"])
neu_aufrufe = w.docker_aufrufe()[n:]
check(neu_aufrufe[0] == ["image", "inspect", f"ghcr.io/twiederh/telrise:{ALT}"]
      and not any(x[:1] == ["pull"] for x in neu_aufrufe), "Zurück: vorhandenes Image nicht neu geladen")


def zurueck_mit_env(env_bytes):
    w = Welt()
    name = "20261216-120000-aaaaaaa.tar.gz"
    with tarfile.open(w.ziel / "sicherungen" / name, "w:gz") as t:
        for n_, daten in ((".env", env_bytes), ("docker-compose.yml", COMPOSE_ALT)):
            info = tarfile.TarInfo("./" + n_)
            info.size = len(daten)
            t.addfile(info, io.BytesIO(daten))
    (w.ziel / "agent" / "vorige.json").write_text(json.dumps(
        {"tag": ALT, "sicherung": name, "version": NEU, "unterbrochen": False}))
    s, r = w.anfrage("POST", "/zurueck")
    a = w.warten(r["auftrag"])
    return a, w.docker_aufrufe()

a, aufrufe = zurueck_mit_env(ENV.replace(f"IMAGE_TAG={ALT}", "IMAGE_TAG=latest").encode())
check(a["zustand"] == "fehler" and "IMAGE_TAG" in a["meldung"] and "kein Commit-SHA" in a["meldung"]
      and not any("stop" in x for x in aufrufe), f"Sicherung mit IMAGE_TAG latest: abgelehnt ({a['meldung']})")
a, aufrufe = zurueck_mit_env(b"IMAGE_TAG=\xff\xfe\n")
check(a["zustand"] == "fehler" and ".env nicht lesbar" in a["meldung"] and not any("stop" in x for x in aufrufe),
      f"Sicherung mit unlesbarer .env: eigene Meldung ({a['meldung']})")

# --- Update scheitert am Healthcheck → automatisch zurück ---
w = Welt(gesund=False)
s, r = w.anfrage("POST", "/update", {"version": NEU})
a = w.warten(r["auftrag"])
check(a["zustand"] == "fehler" and "zurück auf aaaaaaa" in a["meldung"].lower(), f"Update-Fehler gemeldet: {a['meldung']}")
check((w.ziel / "docker-compose.yml").read_bytes() == COMPOSE_ALT and w.env()["IMAGE_TAG"] == ALT,
      "nach Fehlschlag: alte Compose-Datei, alter Tag")
check(any(x[:2] == ["run", "--rm"] and agent.EINSPIELEN_SH in x for x in w.docker_aufrufe()), "Sicherung eingespielt")
einsp = [x for x in w.docker_aufrufe() if x[:2] == ["run", "--rm"] and agent.EINSPIELEN_SH in x][0]
check(f"ghcr.io/twiederh/telrise:{ALT}" in einsp and not any(NEU in x for x in einsp),
      "automatisch zurück: Einspielen mit dem Image der alten Version, nicht dem der gescheiterten")
check(len([e for e in w.log if e[0] == "gesund"]) == 2 * agent.GESUND_WARTEN // agent.GESUND_TAKT,
      "Healthcheck bis 300 s, nach dem Zurück erneut")
check(not any(x[:2] == ["run", "-d"] for x in w.docker_aufrufe()), "kein Nachfolger nach Fehlschlag")
check(not (w.ziel / "agent" / "vorige.json").exists(), "keine vorige Version nach Fehlschlag")
check(not any("agent" in x for x in w.docker_aufrufe() if "up" in x), "agent auch beim Zurück in keiner up-Liste")

# --- pull scheitert → nichts eingespielt, alte Dateien ---
w = Welt(pull_rc=1)
s, r = w.anfrage("POST", "/update", {"version": NEU})
a = w.warten(r["auftrag"])
check(a["zustand"] == "fehler" and "pull kaputt" in a["meldung"], "pull-Fehler gemeldet")
check((w.ziel / "docker-compose.yml").read_bytes() == COMPOSE_ALT and w.env()["IMAGE_TAG"] == ALT
      and not any(x[5:7] == ["up", "-d"] for x in w.docker_aufrufe()), "pull-Fehler: alte Dateien, kein Start")
check(not (w.ziel / "agent" / "vorige.json").exists(), "pull-Fehler: Zwischenstand wieder entfernt")

# --- unerwartete Ausnahme nach dem Eingriff: sofort zurück ---
w = Welt()
w.wurf = lambda a: a[:1] == ["compose"] and "pull" in a
s, r = w.anfrage("POST", "/update", {"version": NEU})
a = w.warten(r["auftrag"])
check(a["zustand"] == "fehler" and a["meldung"].startswith("Interner Fehler: Platte voll")
      and "zurückgespielt" in a["meldung"] and "nicht zurückgespielt" not in a["meldung"],
      f"OSError nach dem Eingriff: zurückgespielt ({a['meldung']})")
check(any(x[:2] == ["run", "--rm"] and agent.EINSPIELEN_SH in x for x in w.docker_aufrufe())
      and (w.ziel / "docker-compose.yml").read_bytes() == COMPOSE_ALT and w.env()["IMAGE_TAG"] == ALT,
      "OSError nach dem Eingriff: Sicherung eingespielt, alte Dateien")
check(not (w.ziel / "agent" / "vorige.json").exists(), "OSError nach dem Eingriff: kein Zwischenstand mehr")

w = Welt()
w.wurf = lambda a: a[:1] == ["compose"] and "pull" in a
w.einspielen_rc = 1
s, r = w.anfrage("POST", "/update", {"version": NEU})
a = w.warten(r["auftrag"])
vorige = json.loads((w.ziel / "agent" / "vorige.json").read_text())
check(a["zustand"] == "fehler" and "Interner Fehler" in a["meldung"] and "nicht zurückgespielt" in a["meldung"],
      f"OSError, Zurückspielen scheitert: gemeldet ({a['meldung']})")
check(vorige["unterbrochen"] is False and vorige["tag"] == ALT and (w.ziel / "sicherungen" / vorige["sicherung"]).is_file(),
      "… vorige.json nicht mehr unterbrochen (kein Zurück in Schleife), Zurück per Hand möglich")

w = Welt()
def kaputt(*args):
    vorige_jetzt.append(json.loads((w.ziel / "agent" / "vorige.json").read_text()))
    raise OSError("Datei weg")
vorige_jetzt = []
w.agent._update_ausfuehren = kaputt
s, r = w.anfrage("POST", "/update", {"version": NEU})
a = w.warten(r["auftrag"])
check(vorige_jetzt and vorige_jetzt[0]["unterbrochen"] is True, "OSError direkt nach der Sicherung (Zwischenstand stand schon)")
check(a["zustand"] == "fehler" and a["meldung"].startswith("Interner Fehler: Datei weg") and "nichts geändert" in a["meldung"]
      and not any(agent.EINSPIELEN_SH in x for x in w.docker_aufrufe()),
      f"OSError vor dem Eingriff: nichts eingespielt ({a['meldung']})")
check(not (w.ziel / "agent" / "vorige.json").exists(), "OSError vor dem Eingriff: Zwischenstand entfernt (nicht unterbrochen)")

# --- Nachfolger startet nicht: im Auftrag sichtbar ---
w = Welt()
w.nachfolger_rc = 1
s, r = w.anfrage("POST", "/update", {"version": NEU})
a = w.warten(r["auftrag"])
check(a["zustand"] == "fertig" and any("Nachfolger kaputt" in x for x in a["schritte"]) and "install.sh" in a["meldung"],
      f"Nachfolger nicht gestartet: Schritt und Hinweis ({a['schritte'][-1]} / {a['meldung']})")

# --- Rechte: Ordner der Sicherungen und des Agents 0700, Archive 0600, auch bestehende ---
ziel = Path(tempfile.mkdtemp())
(ziel / ".env").write_text(ENV)
(ziel / "sicherungen").mkdir(mode=0o755)
(ziel / "agent").mkdir(mode=0o755)
os.chmod(ziel / "sicherungen", 0o755)
os.chmod(ziel / "agent", 0o755)
(ziel / "sicherungen" / "20260101-120000-aaaaaaa.tar.gz").write_bytes(b"x")
os.chmod(ziel / "sicherungen" / "20260101-120000-aaaaaaa.tar.gz", 0o644)
agent.Agent(ziel, TOKEN, w.docker, w.github, w.registry)
check(oct((ziel / "sicherungen").stat().st_mode & 0o777) == "0o700" and oct((ziel / "agent").stat().st_mode & 0o777) == "0o700",
      "bestehende Ordner sicherungen und agent beim Start auf 0700")
check(oct((ziel / "sicherungen" / "20260101-120000-aaaaaaa.tar.gz").stat().st_mode & 0o777) == "0o600",
      "bestehende Sicherung beim Start auf 0600")

# --- Update und Sicherung gleichzeitig: nacheinander ---
w = Welt()
ids = []
faeden = [threading.Thread(target=lambda b=b: ids.append(w.anfrage("POST", *b)[1]["auftrag"]))
          for b in (("/update", {"version": NEU}), ("/sicherung", None))]
for f in faeden:
    f.start()
for f in faeden:
    f.join()
for aid in ids:
    check(w.warten(aid)["zustand"] == "fertig", f"Auftrag {aid} fertig")
folge = [e[2] for e in w.log if e[0] == "docker" and e[2] is not None]
wechsel = sum(1 for x, y in zip(folge, folge[1:]) if x != y)
check(set(folge) == set(ids) and wechsel == 1, "Update und Sicherung nicht verschränkt")
s, r = w.anfrage("GET", "/sicherungen")
check(s == 200 and len(r["sicherungen"]) == 2 and r["sicherungen"][0]["name"] > r["sicherungen"][1]["name"],
      "zwei Sicherungen, neueste zuerst")

# --- höchstens 5 Sicherungen ---
w = Welt()
alt = [f"2026010{i}-120000-aaaaaaa.tar.gz" for i in range(1, 7)]
for n_ in alt:
    (w.ziel / "sicherungen" / n_).write_bytes(b"x")
(w.ziel / "sicherungen" / "fremd.txt").write_text("bleibt")
s, r = w.anfrage("POST", "/sicherung")
a = w.warten(r["auftrag"])
namen = sorted(p.name for p in (w.ziel / "sicherungen").iterdir())
check(a["zustand"] == "fertig" and a["sicherung"] in namen, "Sicherung angelegt")
check([n_ for n_ in namen if n_.endswith(".tar.gz")] == alt[2:] + [a["sicherung"]] and "fremd.txt" in namen,
      "älteste Sicherungen gelöscht, 5 bleiben")
check(a["sicherung"].endswith(f"-{ALT[:7]}.tar.gz"), "Name <Zeit>-<sha7>.tar.gz")

w = Welt()
agent.env_setzen(w.ziel / ".env", {"IMAGE_TAG": "zz!"})
s, r = w.anfrage("POST", "/sicherung")
a = w.warten(r["auftrag"])
check(a["zustand"] == "fertig" and a["sicherung"].endswith("-unbekannt.tar.gz")
      and agent.SICHERUNG_NAME.fullmatch(a["sicherung"]), f"Sicherungsname ohne Hex-Tag: {a.get('sicherung')}")
check(agent.VACUUM_CODE.index("os.remove(z)") < agent.VACUUM_CODE.index("sys.exit(3)"),
      "alte sicherung.db wird vor der Prüfung gelöscht")

# --- Auftrag-Abfrage ---
s, _ = w.anfrage("GET", "/auftrag/000000000000")
s2, _ = w.anfrage("GET", "/auftrag/..%2F..%2Fetc")
check(s == 404 and s2 == 404, "unbekannter Auftrag: 404")

# --- Neustart des Agents mitten im Auftrag ---
w = Welt()
(w.ziel / "agent" / "auftraege.json").write_text(json.dumps([
    {"id": "111111111111", "art": "update", "zustand": "läuft", "schritte": [], "meldung": "", "version": NEU},
    {"id": "222222222222", "art": "sicherung", "zustand": "wartet", "schritte": [], "meldung": ""}]))
w2 = Welt.__new__(Welt)
w2.__dict__.update(w.__dict__)
w2.log = []
w2.agent = agent.Agent(w.ziel, TOKEN, w2.docker, w2.github, w2.registry, gesund=w2.gesund, schlafen=lambda s: None)
a1 = w2.warten("111111111111")
a2 = w2.warten("222222222222")
check(a1["zustand"] == "fehler" and "neu gestartet" in a1["meldung"], "laufender Auftrag nach Neustart: fehler")
check(a2["zustand"] == "fertig", "wartender Auftrag nach Neustart: ausgeführt")

# --- Agent-Neustart mitten im Update: automatisch zurück ---
w = Welt()
s, r = w.anfrage("POST", "/sicherung")
name = w.warten(r["auftrag"])["sicherung"]
(w.ziel / "docker-compose.yml").write_bytes(COMPOSE_NEU)           # Stand mitten im Update
agent.env_setzen(w.ziel / ".env", {"IMAGE_TAG": NEU})
(w.ziel / "agent" / "vorige.json").write_text(json.dumps({"tag": ALT, "sicherung": name, "version": NEU,
                                                          "unterbrochen": True}))
(w.ziel / "agent" / "auftraege.json").write_text(json.dumps([
    {"id": "333333333333", "art": "update", "zustand": "läuft", "schritte": [], "meldung": "", "version": NEU},
    {"id": "444444444444", "art": "sicherung", "zustand": "wartet", "schritte": [], "meldung": ""}]))
w3 = Welt.__new__(Welt)
w3.__dict__.update(w.__dict__)
w3.log = []
w3.agent = agent.Agent(w.ziel, TOKEN, w3.docker, w3.github, w3.registry, gesund=w3.gesund, schlafen=lambda s: None)
a3 = w3.warten("333333333333")
check(a3["zustand"] == "fehler" and a3["meldung"] == f"Update unterbrochen, spiele Sicherung {name} ein",
      f"unterbrochenes Update gemeldet: {a3['meldung']}")
auto = [x for x in w3.agent._auftraege if x["art"] == "zurueck"]
check(len(auto) == 1 and auto[0].get("automatisch") is True, "Zurück-Auftrag automatisch angelegt")
check(w3.warten(auto[0]["id"])["zustand"] == "fertig", "automatisches Zurück fertig")
check(w3.warten("444444444444")["zustand"] == "fertig", "wartende Sicherung danach ausgeführt")
reihen = [e[2] for e in w3.log if e[0] == "docker"]
check(reihen and reihen[0] == auto[0]["id"], "Zurück läuft vor den wartenden Aufträgen")
check((w.ziel / "docker-compose.yml").read_bytes() == COMPOSE_ALT and w3.env()["IMAGE_TAG"] == ALT
      and not (w.ziel / "agent" / "vorige.json").exists(), "nach dem Zurück: alte Version, kein Zwischenstand")

# --- Registry: Token wiederverwenden, Fehler kurz merken ---
import re, urllib.error, urllib.request


class Antwort:
    def __init__(self, daten=b""):
        self.daten = daten

    def read(self):
        return self.daten

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


abrufe = []
modus = {"fehler": False}


def urlopen(req, timeout=None):
    abrufe.append(req.full_url)
    if modus["fehler"]:
        raise urllib.error.URLError("Netz weg")
    if "/token?" in req.full_url:
        return Antwort(b'{"token": "t"}')
    if req.full_url.endswith("/fehlt"):
        raise urllib.error.HTTPError(req.full_url, 404, "nicht da", {}, None)
    m = re.search(r"/code(\d+)$", req.full_url)
    if m:
        raise urllib.error.HTTPError(req.full_url, int(m.group(1)), "nein", {}, None)
    return Antwort()


echt = urllib.request.urlopen
urllib.request.urlopen = urlopen
try:
    check(agent.registry_pruefen("ghcr.io/twiederh", "telrise", "x1") is True, "Registry: vorhanden")
    check(agent.registry_pruefen("ghcr.io/twiederh", "telrise", "fehlt") is False, "Registry: 404 → fehlt")
    check(sum("/token?" in u for u in abrufe) == 1, "Registry: Token je Repo wiederverwendet")
    for i, code in enumerate((401, 403, 429, 500, 503)):
        try:
            agent.registry_pruefen(f"reg{i}.test/cme", "telrise", f"code{code}")
            check(False, f"Registry: HTTP {code} ist ein Fehler")
        except agent.Fehler as e:
            check(str(e) == f"Registry nicht erreichbar (HTTP {code})", f"Registry: HTTP {code} → {e}")
    modus["fehler"] = True
    for _ in range(2):
        try:
            agent.registry_pruefen("registry.test:5000/cme", "telrise", "x2")
            check(False, "Registry-Fehler")
        except agent.Fehler as e:
            check(str(e).startswith("Registry nicht erreichbar"), f"Registry: Netzfehler → {e}")
    check(sum("registry.test" in u for u in abrufe) == 1, "Registry: Fehler 60 s gemerkt, kein zweiter Abruf")
    agent._REGISTRY_TOKEN.clear()
    try:
        agent.registry_pruefen("ghcr.io/anders", "telrise", "x3")
        check(False, "Registry: Token-Fehler")
    except agent.Fehler as e:
        check(str(e).startswith("Registry nicht erreichbar"), f"Registry: kein Token → {e}")
finally:
    urllib.request.urlopen = echt

# --- Auftragsliste im Speicher begrenzt ---
w = Welt()
for _ in range(agent.AUFTRAEGE_BEHALTEN + 5):
    s, r = w.anfrage("POST", "/sicherung")
w.warten(r["auftrag"], frist=30)
check(len(w.agent._auftraege) <= agent.AUFTRAEGE_BEHALTEN, "höchstens 50 Aufträge im Speicher")

# --- Wartezeit auf telrise aus der Umgebung (AGENT_GESUND_WARTEN, Ende-zu-Ende-Test), sonst 300 s ---
import subprocess
def gesund_warten_mit(wert):
    umg = {k: v for k, v in os.environ.items() if k != "AGENT_GESUND_WARTEN"}
    if wert is not None:
        umg["AGENT_GESUND_WARTEN"] = wert
    r = subprocess.run([sys.executable, "-c", "import agent; print(agent.GESUND_WARTEN)"], cwd=ROOT, env=umg,
                       capture_output=True, text=True)
    return r.stdout.strip() or r.stderr.strip()
check(gesund_warten_mit(None) == "300", "Wartezeit ohne AGENT_GESUND_WARTEN: 300 s")
check(gesund_warten_mit("") == "300", "Wartezeit mit leerem AGENT_GESUND_WARTEN: 300 s")
check(gesund_warten_mit("90") == "90", "Wartezeit mit AGENT_GESUND_WARTEN=90: 90 s")

# Fix-Runde: Zurück auf eine Version ohne Dienst traefik (B1): up ohne traefik
w = Welt()
alt_b1 = b"services:\n  web: {}\n  asterisk: {}\n"
(w.ziel / "docker-compose.yml").write_bytes(alt_b1)
name = "20261216-120000-aaaaaaa.tar.gz"
with tarfile.open(w.ziel / "sicherungen" / name, "w:gz") as t:
    for n_, daten in ((".env", ENV.encode()), ("docker-compose.yml", alt_b1)):
        info = tarfile.TarInfo("./" + n_)
        info.size = len(daten)
        t.addfile(info, io.BytesIO(daten))
(w.ziel / "agent" / "vorige.json").write_text(json.dumps({"tag": ALT, "sicherung": name, "version": NEU, "unterbrochen": False}))
s, r = w.anfrage("POST", "/zurueck")
a = w.warten(r["auftrag"])
ups = [x for x in w.docker_aufrufe() if x[5:7] == ["up", "-d"]]
check(a["zustand"] == "fertig" and ups and all("traefik" not in x for x in ups),
      f"Zurück auf Compose-Datei ohne traefik: up ohne traefik ({a['meldung']})")
check(["rm", "-f", "telrise-traefik"] in w.docker_aufrufe()
      and w.docker_aufrufe().index(["rm", "-f", "telrise-traefik"]) > w.docker_aufrufe().index(ups[-1]),
      "Zurück auf Compose-Datei ohne traefik: Container traefik danach entfernt (hielte sonst 80/443)")

# Update ändert traefik.yml: traefik danach neu erzeugt; unverändert: nicht
w = Welt()
(w.ziel / "docker-compose.yml").write_bytes(b"services:\n  web: {}\n  traefik: {}\n")
s, r = w.anfrage("POST", "/update", {"version": NEU})
a = w.warten(r["auftrag"])
check(a["zustand"] == "fertig" and compose(w, "up", "-d", "--force-recreate", "--no-deps", "traefik") in w.docker_aufrufe(),
      f"Update mit geänderter traefik.yml: traefik neu erzeugt ({a['meldung']})")
w = Welt()
(w.ziel / "traefik" / "traefik.yml").write_bytes(TRAEFIK_NEU)
s, r = w.anfrage("POST", "/update", {"version": NEU})
a = w.warten(r["auftrag"])
check(a["zustand"] == "fertig" and not any("--force-recreate" in x for x in w.docker_aufrufe()),
      "Update ohne Änderung an traefik.yml: kein Neuerzeugen")

# --- B2: Traefik-Konfiguration bei Update und Sicherung ---
# Stand vor B2 (keine traefik.yml): Sicherung ohne Mount, Update legt die Datei an, Zurück lässt sie liegen
w = Welt()
(w.ziel / "traefik" / "traefik.yml").unlink()
(w.ziel / "traefik").rmdir()
s, r = w.anfrage("POST", "/update", {"version": NEU})
a = w.warten(r["auftrag"])
sich = [x for x in w.docker_aufrufe() if x[:1] == ["run"] and agent.SICHERN_SH in x][0]
check(a["zustand"] == "fertig" and not any("traefik.yml" in x for x in sich),
      f"Update von einem Stand ohne traefik.yml: Sicherung ohne Mount (sonst legt Docker einen Ordner an) ({a['meldung']})")
check((w.ziel / "traefik" / "traefik.yml").read_bytes() == TRAEFIK_NEU, "Update legt traefik/traefik.yml an")
s, r = w.anfrage("POST", "/zurueck")
a = w.warten(r["auftrag"])
check(a["zustand"] == "fertig" and (w.ziel / "traefik" / "traefik.yml").read_bytes() == TRAEFIK_NEU,
      f"Zurück auf eine Sicherung ohne traefik.yml: vorhandene Datei bleibt ({a['meldung']})")

# Traefik-Konfiguration der Version nicht ladbar oder unbrauchbar: nichts geändert
for inhalt, text in ((None, "nicht geladen"), (b"<html>", "unbrauchbar")):
    w = Welt()
    orig = w.github
    def github(adresse, orig=orig, inhalt=inhalt):
        if adresse.endswith("/traefik.yml"):
            if inhalt is None:
                raise OSError("404")
            return inhalt
        return orig(adresse)
    w.agent.github = github
    s, r = w.anfrage("POST", "/update", {"version": NEU})
    a = w.warten(r["auftrag"])
    check(a["zustand"] == "fehler" and "Traefik" in a["meldung"] and text in a["meldung"]
          and (w.ziel / "docker-compose.yml").read_bytes() == COMPOSE_ALT
          and (w.ziel / "traefik" / "traefik.yml").read_bytes() == TRAEFIK_ALT and w.env()["IMAGE_TAG"] == ALT
          and not any(x[:1] == ["compose"] and "up" in x for x in w.docker_aufrufe()),
          f"Traefik-Konfiguration {text}: Update scheitert, nichts geändert ({a['meldung']})")

s, _ = Welt().anfrage("PUT", "/umgebung", {"SIP_GW_NAME": "gw.beispiel.test", "SIP_PUBLIC_DOMAIN": "gw.beispiel.test"})
check(s == 202, "Umgebung: SIP_GW_NAME und SIP_PUBLIC_DOMAIN erlaubt")
for netze, soll in (("10.0.0.0/8,192.168.10.0/24", 202), ("", 200), ("10.0.0.0/8,mist", 400), ("10.0.0.0/33", 400)):
    s, _ = Welt().anfrage("PUT", "/umgebung", {"VERWALTUNG_NETZE": netze})
    check(s == soll, f"Umgebung VERWALTUNG_NETZE={netze!r}: {soll}")
s, r = Welt().anfrage("POST", "/neustart/traefik")
check(s in (200, 202), f"Neustart traefik erlaubt ({s})")

# Zurück auf eine Version mit traefik: kein Entfernen
w = Welt()
s, r = w.anfrage("POST", "/update", {"version": NEU})
w.warten(r["auftrag"])
s, r = w.anfrage("POST", "/zurueck")
a = w.warten(r["auftrag"])
check(a["zustand"] == "fertig" and not any(x[:1] == ["rm"] for x in w.docker_aufrufe()),
      "Zurück auf Compose-Datei mit traefik: nichts entfernt")

# Traefik neu erzeugen scheitert: Update bleibt (neue Version gesund), Fehler steht im Auftrag
w = Welt()
orig = w.docker
w.agent.docker = lambda args: (1, "port is already allocated") if "--force-recreate" in args else orig(args)
s, r = w.anfrage("POST", "/update", {"version": NEU})
a = w.warten(r["auftrag"])
check(a["zustand"] == "fertig" and w.env()["IMAGE_TAG"] == NEU
      and any("Traefik nicht neu erzeugt" in x and "port is already allocated" in x for x in a["schritte"]),
      f"Traefik neu erzeugen scheitert: Schritt mit Fehler, Version bleibt ({a['schritte'][-3:]})")

# Start des Agents: traefik/traefik.yml fehlt (Update von B1 durch den Agent von B1) oder ist ein Ordner
check(agent.TRAEFIK_VORLAGE.read_bytes() == Path(ROOT, "installation", "traefik", "traefik.yml").read_bytes(),
      "Vorlage = installation/traefik/traefik.yml (im Image)")
w = Welt()
check(w.agent.traefik_heilen() is None and w.docker_aufrufe() == [], "traefik.yml da: nichts zu tun")
for wie in ("fehlt", "Ordner", "Ordner fehlt"):
    w = Welt()
    (w.ziel / "traefik" / "traefik.yml").unlink()
    if wie == "Ordner":
        (w.ziel / "traefik" / "traefik.yml").mkdir()
        (w.ziel / "traefik" / "traefik.yml" / "x").write_text("")
    elif wie == "Ordner fehlt":
        (w.ziel / "traefik").rmdir()
    m = w.agent.traefik_heilen()
    check((w.ziel / "traefik" / "traefik.yml").read_bytes() == agent.TRAEFIK_VORLAGE.read_bytes(),
          f"traefik.yml {wie}: aus dem Image angelegt ({m})")
    check(w.docker_aufrufe() == [compose(w, "up", "-d", "--force-recreate", "--no-deps", "traefik")],
          f"traefik.yml {wie}: traefik neu erzeugt")
w = Welt()
(w.ziel / "traefik" / "traefik.yml").unlink()
(w.ziel / "docker-compose.yml").write_bytes(b"services:\n  web: {}\n")
m = w.agent.traefik_heilen()
check((w.ziel / "traefik" / "traefik.yml").is_file() and w.docker_aufrufe() == [],
      f"Compose-Datei ohne traefik: Datei angelegt, nichts gestartet ({m})")
w = Welt()
(w.ziel / "traefik" / "traefik.yml").unlink()
w.agent.docker = lambda args: (1, "kaputt")
check("nicht neu erzeugt: kaputt" in w.agent.traefik_heilen(), "Neuerzeugen scheitert: in der Meldung")


# --- Umgebung: GET, Auftrag, Rücknahme ---
w = Welt()
w.alle_laufen = True
agent.env_setzen(w.ziel / ".env", {"SMTP_PASSWORD": "geheim-123", "SMTP_USER": "anlage"})
s, r = w.anfrage("GET", "/umgebung")
check(s == 200 and "SMTP_PASSWORD" not in r["werte"] and r["gesetzt"] == {"SMTP_PASSWORD": True}
      and "geheim-123" not in json.dumps(r), "GET /umgebung: Kennwort nur als gesetzt")
check(r["werte"]["HOST_IP"] == "192.168.10.50" and r["werte"]["SMTP_USER"] == "anlage"
      and r["werte"]["WEB_PORT"] == "8080" and r["werte"]["KAMAILIO_LOG_LEVEL"] == "2"
      and r["werte"]["VM_WHISPER_MODEL"] == "small" and r["werte"]["SMTP_PORT"] == "587",
      f"GET /umgebung: Werte aus .env, fehlende mit Vorgabe ({r['werte']})")
check("WHISPER_URL" not in r["werte"] and "AGENT_TOKEN" not in r["werte"], "GET /umgebung: keine Interna")

# unverändert → kein Auftrag, kein docker
n = len(w.log)
s, r = w.anfrage("PUT", "/umgebung", {"HOST_IP": "192.168.10.50", "WEB_PORT": "8080", "SMTP_PASSWORD": "geheim-123"})
check(s == 200 and r.get("geaendert") == [] and len(w.log) == n, "PUT /umgebung unverändert: 200, nichts gestartet")

# Kennwort nicht im Auftrag
s, r = w.anfrage("PUT", "/umgebung", {"SMTP_PASSWORD": "neu-geheim-456"})
a = w.warten(r["auftrag"])
check(a["zustand"] == "fertig" and w.env()["SMTP_PASSWORD"] == "neu-geheim-456", "Kennwort gesetzt")
check("neu-geheim-456" not in (w.ziel / "agent" / "auftraege.json").read_text()
      and "neu-geheim-456" not in json.dumps(a), "Kennwort weder in auftraege.json noch im Auftrag")

# up scheitert → alte .env zurück, erneut up
vorher = (w.ziel / ".env").read_bytes()
w.up_rc = [1]
n = len(w.docker_aufrufe())
s, r = w.anfrage("PUT", "/umgebung", {"HOST_IP": "192.168.10.99"})
a = w.warten(r["auftrag"])
ups = [x for x in w.docker_aufrufe()[n:] if "up" in x]
check(a["zustand"] == "fehler" and "zurückgenommen" in a["meldung"] and "cannot assign" in a["meldung"],
      f"up scheitert: Auftrag fehler, zurückgenommen ({a['meldung']})")
check((w.ziel / ".env").read_bytes() == vorher and len(ups) == 2, "up scheitert: .env byte-gleich, zweites up -d")

# telrise ungesund → zurück
w.gesund_ok = False
s, r = w.anfrage("PUT", "/umgebung", {"TELRISE_PUBLIC_URL": "https://anlage.beispiel.test"})
a = w.warten(r["auftrag"])
check(a["zustand"] == "fehler" and "zurückgenommen" in a["meldung"] and (w.ziel / ".env").read_bytes() == vorher,
      f"telrise ungesund: zurückgenommen ({a['meldung']})")
w.gesund_ok = True

# Kamailio startet nicht (restarting) → zurück; betrifft nur Dienste der geänderten Schlüssel
w.ps_folge = [{"kamailio": "restarting"}]
s, r = w.anfrage("PUT", "/umgebung", {"KAMAILIO_LOG_LEVEL": "3"})
a = w.warten(r["auftrag"])
check(a["zustand"] == "fehler" and "kamailio" in a["meldung"] and (w.ziel / ".env").read_bytes() == vorher,
      f"Kamailio restarting: zurückgenommen ({a['meldung']})")
w.ps_folge = [{"asterisk": "exited"}, {"asterisk": "exited"}]
s, r = w.anfrage("PUT", "/umgebung", {"KAMAILIO_LOG_LEVEL": "3"})
a = w.warten(r["auftrag"])
check(a["zustand"] == "fertig" and w.env()["KAMAILIO_LOG_LEVEL"] == "3",
      f"anderer Dienst aus: Änderung an Kamailio bleibt ({a['meldung']})")

# zwei Änderungen nacheinander, nicht verschränkt
n = len(w.log)
s1, r1 = w.anfrage("PUT", "/umgebung", {"SMTP_HOST": "smtp1.beispiel.test"})
s2, r2 = w.anfrage("PUT", "/umgebung", {"SIP_PUBLIC_IP": "203.0.113.5"})
a1, a2 = w.warten(r1["auftrag"]), w.warten(r2["auftrag"])
check(a1["zustand"] == a2["zustand"] == "fertig" and w.env()["SMTP_HOST"] == "smtp1.beispiel.test"
      and w.env()["SIP_PUBLIC_IP"] == "203.0.113.5", "zwei Änderungen nacheinander")
ids = [x[2] for x in w.log[n:] if x[0] == "docker"]
check(set(ids) == {a1["id"], a2["id"]} and ids == sorted(ids, key=lambda i: i != a1["id"]), "Aufträge laufen getrennt")

# --- Sicherung wählen: einspielen, herunterladen, hochladen, löschen ---
def archiv(env=None, zusatz=(), compose=COMPOSE_NEU):
    b = io.BytesIO()
    with tarfile.open(fileobj=b, mode="w:gz") as t:
        for n, inhalt in [("./.env", (env or ENV).encode()), ("./docker-compose.yml", compose),
                          ("./config/sicherung.db", b"db"), *zusatz]:
            i = tarfile.TarInfo(n); i.size = len(inhalt); t.addfile(i, io.BytesIO(inhalt))
    return b.getvalue()

w = Welt()
alt = w.warten(w.anfrage("POST", "/sicherung", {})[1]["auftrag"])["sicherung"]
agent.env_setzen(w.ziel / ".env", {"SIP_DOMAIN": "danach.test"})
a = w.warten(w.anfrage("POST", "/einspielen", {"name": alt})[1]["auftrag"])
check(a["zustand"] == "fertig" and w.env()["SIP_DOMAIN"] == "192.168.10.50", f"gewählte Sicherung eingespielt ({a['meldung']})")
v = w.agent._vorige()
check(v["unterbrochen"] is False and v["sicherung"] != alt, "Stand von vorher gesichert, Zurück führt dorthin")
a = w.warten(w.anfrage("POST", "/zurueck", {})[1]["auftrag"])
check(a["zustand"] == "fertig" and w.env()["SIP_DOMAIN"] == "danach.test", "Zurück nach dem Einspielen")
check(w.anfrage("POST", "/einspielen", {"name": "../../etc/passwd"})[0] == 404, "fremder Name abgelehnt")

kopf = []
roh = b"".join(w.agent.app()({"REQUEST_METHOD": "GET", "PATH_INFO": f"/sicherungen/{alt}", "QUERY_STRING": "",
                              "HTTP_AUTHORIZATION": "Bearer " + TOKEN}, lambda s, h: kopf.append(s)))
check(kopf == ["200 OK"] and roh == (w.ziel / "sicherungen" / alt).read_bytes(), "Herunterladen")
check(w.anfrage("GET", f"/sicherungen/{alt}", token="falsch")[0] == 401, "Herunterladen nur mit Token")

# Kennwort für Sicherungen: Downloads verschlüsselt, verschlüsselte Archive hochladen
import sicherung_krypto
def holen():
    kopf = []
    daten = b"".join(w.agent.app()({"REQUEST_METHOD": "GET", "PATH_INFO": f"/sicherungen/{alt}", "QUERY_STRING": "",
                                    "HTTP_AUTHORIZATION": "Bearer " + TOKEN}, lambda s, h: kopf.append(dict(h))))
    return kopf[0], daten
check(w.anfrage("GET", "/sicherungen")[1]["verschluesselt"] is False, "ohne Kennwort meldet der Agent „unverschlüsselt“")
offen_archiv = archiv()                  # einmal: gzip schreibt die Uhrzeit hinein
geheim_archiv = b"".join(sicherung_krypto.verschluesselt(io.BytesIO(offen_archiv).read, "archiv-probe-1"))
s1, r1 = w.anfrage("PUT", "/sicherungen/hochladen", roh=geheim_archiv)
check(s1 != 201 and "Kennwort für Sicherungen" in r1["fehler"], "verschlüsseltes Archiv ohne Kennwort abgelehnt")
s1, r1 = w.anfrage("PUT", "/wartung", {"sicherung": {"archiv_kennwort": "archiv-probe-1"}})
check(s1 == 200 and r1["sicherung"]["archiv_kennwort_gesetzt"] is True and "archiv-probe-1" not in json.dumps(r1),
      "Kennwort für Sicherungen gesetzt, Antwort nennt es nicht")
check(w.anfrage("GET", "/sicherungen")[1]["verschluesselt"] is True, "mit Kennwort meldet der Agent „verschlüsselt“")
kopf, daten = holen()
check(kopf.get("X-Telrise-Verschluesselt") == "1" and int(kopf["Content-Length"]) == len(daten)
      and b"".join(sicherung_krypto.entschluesselt(io.BytesIO(daten).read, "archiv-probe-1")) == roh,
      "Download verschlüsselt, Länge stimmt, mit dem Kennwort wieder das Archiv")
check((w.ziel / "sicherungen" / alt).read_bytes() == roh, "örtliche Sicherung bleibt unverschlüsselt")
vorher = sorted(p.name for p in (w.ziel / "sicherungen").iterdir())
s1, r1 = w.anfrage("PUT", "/sicherungen/hochladen", roh=geheim_archiv)
check(s1 == 201 and (w.ziel / "sicherungen" / r1["name"]).read_bytes() == offen_archiv, "verschlüsseltes Archiv hochgeladen und geöffnet")
(w.ziel / "sicherungen" / r1["name"]).unlink()
fremd_archiv = b"".join(sicherung_krypto.verschluesselt(io.BytesIO(archiv()).read, "anderes-kennwort"))
for was, daten in (("anderes Kennwort", fremd_archiv), ("abgeschnitten", geheim_archiv[:-40])):
    s1, r1 = w.anfrage("PUT", "/sicherungen/hochladen", roh=daten)
    check(s1 != 201 and "archiv-probe-1" not in r1["fehler"]
          and sorted(p.name for p in (w.ziel / "sicherungen").iterdir()) == vorher, f"verschlüsselt, {was}: abgelehnt, nichts abgelegt ({r1['fehler'][:60]})")
check("archiv-probe-1" not in (w.ziel / "agent" / "auftraege.json").read_text(), "Kennwort nicht in auftraege.json")
w.anfrage("PUT", "/wartung", {"sicherung": {"archiv_kennwort_loeschen": True}})
check(holen()[1] == roh, "Kennwort entfernt: Download wieder wie bisher")

fremd_env = ENV.replace("HOST_IP=192.168.10.50", "HOST_IP=10.9.9.9").replace("ghcr.io/twiederh", "boese.test/x") \
    .replace("COMPOSE_PROFILES=", "COMPOSE_PROFILES=sprache,fremd") + "SMTP_HOST=mail.test\n"
s1, r1 = w.anfrage("PUT", "/sicherungen/hochladen", roh=archiv(fremd_env))
check(s1 == 201 and r1["name"].endswith("-hochgeladen.tar.gz"), "Hochladen")
a = w.warten(w.anfrage("POST", "/einspielen", {"name": r1["name"]})[1]["auftrag"])
e = w.env()
check(a["zustand"] == "fertig" and e["HOST_IP"] == "192.168.10.50" and e["IMAGE_PREFIX"] == "ghcr.io/twiederh"
      and e["SMTP_HOST"] == "mail.test" and e["COMPOSE_PROFILES"] == "sprache", f"hochgeladen: Rechnerwerte bleiben ({a['meldung']})")
check((w.ziel / "docker-compose.yml").read_bytes() == COMPOSE_ALT, "Compose-Datei nie aus dem hochgeladenen Archiv")
link = tarfile.TarInfo("./config/x"); link.type = tarfile.SYMTYPE; link.linkname = "/etc"
b = io.BytesIO()
with tarfile.open(fileobj=b, mode="w:gz") as t: t.addfile(link)
for was, daten in (("kein Archiv", b"hallo"), ("Verweis", b.getvalue()), ("fremder Ordner", archiv(zusatz=[("./etc/x", b"1")])),
                   ("Ausbruch", archiv(zusatz=[("./config/../../x", b"1")]))):
    check(w.anfrage("PUT", "/sicherungen/hochladen", roh=daten)[0] == 400, f"Hochladen abgelehnt: {was}")
check(not list((w.ziel / "sicherungen").glob(".hochladen*")), "keine Reste nach abgelehntem Hochladen")
check(w.anfrage("DELETE", f"/sicherungen/{w.agent._vorige()['sicherung']}", {})[0] == 409, "Sicherung für Zurück bleibt")
check(w.anfrage("DELETE", f"/sicherungen/{r1['name']}", {})[0] == 200
      and r1["name"] not in w.agent.sicherungen_liste(), "Löschen")

w = Welt()                                      # scheitert das Einspielen, läuft der alte Stand wieder
alt = w.warten(w.anfrage("POST", "/sicherung", {})[1]["auftrag"])["sicherung"]
agent.env_setzen(w.ziel / ".env", {"SIP_DOMAIN": "danach.test"})
w.up_rc = [1]
a = w.warten(w.anfrage("POST", "/einspielen", {"name": alt})[1]["auftrag"])
check(a["zustand"] == "fehler" and w.env()["SIP_DOMAIN"] == "danach.test" and w.agent._vorige() is None,
      f"Start scheitert: Stand von vorher ({a['meldung']})")

import threading, time as _time                 # noqa: E401,E402
w = Welt()                                      # Karte und Hintergrund fragen zugleich
fehler, zahl, echt = [], [], agent.versionen
def _langsam(*a, **k):
    zahl.append(1); _time.sleep(0.2)
    return []
agent.versionen = _langsam
def _frage():
    try:
        w.agent.versionen_holen(frisch=True)
    except Exception as e:  # noqa: BLE001
        fehler.append(e)
def _schreibe():
    try:
        for _ in range(200):
            agent._atomar_schreiben(w.ziel / "agent" / "probe.json", b"{}")
    except Exception as e:  # noqa: BLE001
        fehler.append(e)
fs = [threading.Thread(target=f) for f in [_frage] * 4 + [_schreibe] * 4]
[f.start() for f in fs]; [f.join() for f in fs]
agent.versionen = echt
check(not fehler and len(zahl) == 1, f"gleichzeitige Abfragen: eine Anfrage, kein Fehler ({fehler[:1]}, {len(zahl)})")
check(not list((w.ziel / "agent").glob(".probe*")), "keine Zwischendateien übrig")

w = Welt()                                      # alte Images
P = "ghcr.io/twiederh/"
jetzt, vor = w.env()["IMAGE_TAG"], "b" * 40
w.agent._vorige_schreiben({"tag": vor, "sicherung": "x", "version": jetzt, "unterbrochen": False})
bleibt = [f"{P}telrise:{jetzt}", f"{P}telrise-kamailio:{vor}", f"{P}telrise:latest", f"{P}andere:{'c' * 40}", "traefik:v3.7.23",
          f"fremd/telrise:{'c' * 40}", "<none>:<none>", f"{P}cme-web:{'d' * 40}"]
w.benutzt = {bleibt[-1]}
w.images = bleibt + [f"{P}{n}:{i:040x}" for i in range(12) for n in ("cme-web", "telrise-push-relay")]
check(w.agent.images_aufraeumen() == 24 and w.images == bleibt, f"alte Images gelöscht, übrige bleiben ({w.images})")
check(not any("--force" in a or "-f" in a for a in w.docker_aufrufe() if a[:2] == ["image", "rm"]), "nie mit --force")
w.images = [f"{P}cme-web:{'e' * 40}"]
w.agent._vorige_schreiben({"tag": vor, "sicherung": "x", "version": jetzt, "unterbrochen": True})
check(w.agent.images_aufraeumen() == 0 and w.images, "unterbrochenes Update: nichts löschen")

print("alle Prüfungen bestanden")
