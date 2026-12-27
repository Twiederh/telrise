"""Standort-Proxy: Abruf der Standortdaten (kamailio/standort_abruf.py) gegen einen örtlichen HTTP-Server"""
import importlib.util, io, contextlib, json, os, sys, tempfile, threading, time
SCHLAF = time.sleep
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
d = Path(tempfile.mkdtemp())
os.environ["WG_DATA"] = str(d)
os.environ.pop("STANDORT_HTTP_ERLAUBT", None)
os.environ.pop("CA_DATEI", None)
spec = importlib.util.spec_from_file_location("standort_abruf", ROOT / "kamailio" / "standort_abruf.py")
abruf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(abruf)

TOKEN = "a" * 64
GEHEIM = "Kennwort-der-Box"
antwort = {"status": 200, "koerper": json.dumps({"ok": True, "notruf": {"kennwort": GEHEIM}, "absender": {}}).encode()}
gesehen = []


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


class H(BaseHTTPRequestHandler):
    def do_GET(self):
        gesehen.append((self.path, self.headers.get("Authorization")))
        if self.path == "/weiter/client/v1/standort/daten":
            self.send_response(302)
            self.send_header("Location", f"http://127.0.0.1:{srv.server_port}/fremd")
            self.end_headers()
            return
        self.send_response(antwort["status"])
        self.end_headers()
        self.wfile.write(antwort["koerper"])

    def log_message(self, *a):
        pass


srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
basis = f"http://127.0.0.1:{srv.server_port}"


def kopplung(url):
    (d / "standort.json").write_text(json.dumps({"zentrale_url": url, "token": TOKEN}))


def fehler() -> str:
    try:
        abruf.abrufen()
    except RuntimeError as e:
        return str(e)
    return ""


(d / "standort.json").unlink(missing_ok=True)
check(fehler() == "standort.json fehlt oder ist unvollständig", "ohne Kopplung: Fehler, keine Datei")
check(not (d / "notruf.json").exists(), "ohne Kopplung: keine notruf.json")

# M6: ohne https:// kein Netzzugriff, außer mit der Ausnahme der Testanlage
kopplung(basis)
e = fehler()
check("nur HTTPS" in e and TOKEN not in e and not gesehen, f"http ohne Ausnahme abgelehnt, kein Netzzugriff ({e})")
check(not (d / "notruf.json").exists(), "http abgelehnt: keine notruf.json")

# „Zentrale verbindet“: http nur an die Tunneladresse der Zentrale (zentrale_wg_ip) auf Port 8091, der Tunnel verschlüsselt
srv_t = ThreadingHTTPServer(("127.0.0.1", 8091), H)
threading.Thread(target=srv_t.serve_forever, daemon=True).start()


def kopplung_t(url, zwip, wgip="127.0.0.5"):
    k = {"zentrale_url": url, "token": TOKEN}
    if zwip is not None:
        k["zentrale_wg_ip"] = zwip
    if wgip is not None:
        k["wg_ip"] = wgip
    (d / "standort.json").write_text(json.dumps(k))


for url, zwip in (("http://127.0.0.1:8091", "127.0.0.2"), ("http://127.0.0.1:8091", None), ("http://127.0.0.1:8091", ""),
                  ("http://127.0.0.1:8092", "127.0.0.1"), ("http://127.0.0.1", "127.0.0.1"),
                  ("http://tok@127.0.0.1:8091", "127.0.0.1"), ("http://127.0.0.1:8091/weiter", "127.0.0.1"),
                  ("http://127.0.0.1:8091?x=1", "127.0.0.1"), ("http://localhost:8091", "127.0.0.1"),
                  ("http://127.0.0.1:8091", "127.0.0.1/24"), ("http://127.0.0.1:8091", 5),
                  ("ftp://127.0.0.1:8091", "127.0.0.1"), ("http://127.0.0.1:08091", "127.0.0.1")):
    kopplung_t(url, zwip)
    anzahl = len(gesehen)
    e = fehler()
    check("nur HTTPS" in e and len(gesehen) == anzahl, f"http {url} (Tunnel {zwip!r}) abgelehnt, kein Netzzugriff ({e})")
# nur <WG_NETZ>.1: Zentrale im /24 der eigenen Tunneladresse und auf .1
for zwip, wgip in (("127.0.0.1", None), ("127.0.0.1", ""), ("127.0.0.1", "127.0.1.5"), ("127.0.0.1", "10.99.0.2"),
                   ("127.0.0.1", "kaputt"), ("127.0.0.2", "127.0.0.5"), ("127.0.0.1", "127.0.0.1")):
    kopplung_t(f"http://{zwip}:8091", zwip, wgip)
    anzahl = len(gesehen)
    e = fehler()
    check("nur HTTPS" in e and len(gesehen) == anzahl, f"http an {zwip} mit wg_ip {wgip!r} abgelehnt ({e})")
check(not (d / "notruf.json").exists(), "Tunnel-Fehlversuche: keine notruf.json")
for url in ("http://127.0.0.1:8091", "http://127.0.0.1:8091/"):
    kopplung_t(url, "127.0.0.1")
    abruf.abrufen()
    check(gesehen[-1] == ("/client/v1/standort/daten", f"Bearer {TOKEN}"), f"http an die Tunneladresse der Zentrale ({url})")
check((d / "notruf.json").exists(), "Tunnel: notruf.json geschrieben")
(d / "notruf.json").unlink()
srv_t.shutdown()
os.environ["STANDORT_HTTP_ERLAUBT"] = "1"

kopplung(basis + "/")
abruf.abrufen()
check(gesehen[-1] == ("/client/v1/standort/daten", f"Bearer {TOKEN}"), f"Pfad und Bearer-Token {gesehen[-1]}")
n = d / "notruf.json"
check(json.loads(n.read_text())["notruf"]["kennwort"] == GEHEIM and n.stat().st_mode & 0o777 == 0o600, "notruf.json 0600 mit Antwort")
check((d / "abruf.ok").read_text().strip()[:2] == "20", "abruf.ok mit Zeit")
vorher = n.read_bytes()

for status, koerper, text in ((401, b'{"ok": false}', "HTTP 401"), (200, b"kein json", "kein JSON"),
                              (200, b'{"ok": false}', "ohne ok")):
    antwort.update(status=status, koerper=koerper)
    e = fehler()
    check(text in e and TOKEN not in e, f"{text}: Fehler ohne Token ({e})")
    check(n.read_bytes() == vorher, f"{text}: alte notruf.json bleibt")

kopplung(basis + "/weiter")
anzahl = len(gesehen)
e = fehler()
check("HTTP 302" in e and len(gesehen) == anzahl + 1, f"Umleitung nicht befolgt ({e})")

# Kaputte Statuszeile: http.client.BadStatusLine (HTTPException, kein OSError, urllib reicht sie durch)
import socket
roh = socket.socket()
roh.bind(("127.0.0.1", 0))
roh.listen(1)


def kaputt():
    c, _ = roh.accept()
    c.recv(4096)
    c.sendall(b"HTTP/1.1 abc kaputt\r\n\r\n")
    c.close()


threading.Thread(target=kaputt, daemon=True).start()
kopplung(f"http://127.0.0.1:{roh.getsockname()[1]}")
e = fehler()
check("BadStatusLine" in e and TOKEN not in e, f"kaputte Antwort (HTTPException): RuntimeError ({e})")
check(n.read_bytes() == vorher, "kaputte Antwort: alte notruf.json bleibt")
roh.close()

kopplung("http://127.0.0.1:1")
e = fehler()
check(e.startswith("http://127.0.0.1:1:") and TOKEN not in e, f"nicht erreichbar ({e})")
check(n.read_bytes() == vorher and not list(d.glob(".*.tmp")), "keine Reste, alte Datei bleibt")

# Protokoll nennt nur Wechsel, nie Token oder Kennwort
antwort.update(status=200, koerper=json.dumps({"ok": True, "notruf": {"kennwort": GEHEIM}}).encode())
kopplung(basis)
abruf.TAKT = 0
aufrufe = iter(range(4))
echt = abruf.abrufen


def zaehlen():
    if next(aufrufe) == 3:
        raise KeyboardInterrupt
    echt()


abruf.abrufen = zaehlen
puffer = io.StringIO()
with contextlib.redirect_stdout(puffer):
    try:
        abruf.main()
    except KeyboardInterrupt:
        pass
check(puffer.getvalue().count("Abruf ok") == 1 and TOKEN not in puffer.getvalue() and GEHEIM not in puffer.getvalue(),
      f"Protokoll nur beim Wechsel, ohne Geheimnisse ({puffer.getvalue()!r})")

# Unerwarteter Fehler: main läuft weiter, Meldung nur mit Typ (kein Text, der Geheimnisse enthalten könnte)
folge = iter([ZeroDivisionError(GEHEIM), None, KeyboardInterrupt()])


def wirft():
    f = next(folge)
    if f is not None:
        raise f


abruf.abrufen = wirft
puffer = io.StringIO()
with contextlib.redirect_stdout(puffer):
    try:
        abruf.main()
    except KeyboardInterrupt:
        pass
check("unerwarteter Fehler ZeroDivisionError" in puffer.getvalue() and "Abruf ok" in puffer.getvalue()
      and GEHEIM not in puffer.getvalue(), f"unerwarteter Fehler: weiter, ohne Geheimnis ({puffer.getvalue()!r})")

# HTTP 429: nächster Versuch nach Retry-After, höchstens 300 s, ohne Angabe der normale Takt
class H429(BaseHTTPRequestHandler):
    wert = "120"

    def do_GET(self):
        self.send_response(429)
        if self.wert is not None:
            self.send_header("Retry-After", self.wert)
        self.end_headers()

    def log_message(self, *a):
        pass


srv429 = ThreadingHTTPServer(("127.0.0.1", 0), H429)
threading.Thread(target=srv429.serve_forever, daemon=True).start()
kopplung(f"http://127.0.0.1:{srv429.server_port}")
abruf.abrufen = echt
abruf.TAKT = 60
for wert, soll in (("120", 120), ("9999", 300), (None, 60), ("morgen", 60)):
    H429.wert = wert
    pausen = []
    abruf.time.sleep = lambda sek: (pausen.append(sek), (_ for _ in ()).throw(KeyboardInterrupt))[0]
    with contextlib.redirect_stdout(io.StringIO()) as aus:
        try:
            abruf.main()
        except KeyboardInterrupt:
            pass
    check(pausen == [soll] and "HTTP 429" in aus.getvalue() and TOKEN not in aus.getvalue(),
          f"429 mit Retry-After {wert}: Pause {pausen}")
srv429.shutdown()

# CA_DATEI: eigener Vertrauensanker für https (nur Installationstest)
import ssl
gegeben = []
echt_ctx = ssl.create_default_context
ssl.create_default_context = lambda *a, **k: gegeben.append(k) or echt_ctx()
os.environ["CA_DATEI"] = "/pfad/ca.pem"
abruf._oeffner()
os.environ.pop("CA_DATEI")
abruf._oeffner()
ssl.create_default_context = echt_ctx
check(gegeben == [{"cafile": "/pfad/ca.pem"}], f"CA_DATEI geht als cafile an den Kontext ({gegeben})")
check(abruf._oeffner() is abruf._OEFFNER, "ohne CA_DATEI: Standardprüfung")

# flush und fsync vor dem Umbenennen
aufrufe_fsync = []
echt_fsync = os.fsync
os.fsync = lambda fd: aufrufe_fsync.append(fd) or echt_fsync(fd)
abruf._schreiben(d / "probe", b"x", 0o600)
os.fsync = echt_fsync
check(len(aufrufe_fsync) == 1 and (d / "probe").read_bytes() == b"x", "_schreiben ruft fsync vor replace")
srv.shutdown()

# ================================================================ Rand-Proxy: Rand-Block → Dateien unter WG_DATA/rand
import stat as _stat
PROVIDER = "Provider-Kennwort-xyz"
APNS = "-----BEGIN PRIVATE KEY-----\nAPNSGEHEIM\n-----END PRIVATE KEY-----\n"
ZERT, SCHL = "-----BEGIN CERTIFICATE-----\nZERT\n-----END CERTIFICATE-----\n", "-----BEGIN PRIVATE KEY-----\nTLSSCHLUESSEL\n-----END PRIVATE KEY-----\n"
rand_block = {
    "ha1": [{"geraet": "MOBanna", "nummer": "21", "ha1": "0123456789abcdef0123456789abcdef"},
            {"geraet": "MOB bob", "nummer": "22", "ha1": "f" * 32},                      # Leerzeichen: fällt heraus
            {"geraet": "MOBcarl", "nummer": "23", "ha1": "e" * 32}],
    "leitungen": [{"id": 1, "kuerzel": "k" * 16, "server": "sip.example.test", "port": 5060, "transport": "udp",
                   "benutzer": "konto", "kennwort": PROVIDER, "format": "e164", "gerufen": "to", "mehrfach": 1,
                   "ersatz": 0, "nummern": ["+493027990"]}],
    "anschluesse": [{"nummer": "21", "abgehend": "+493027990", "ausland": 0, "apps": ["MOBanna"]}],
    "rufnummern": [{"nummer": "+493027990", "anschluss": "21", "notbetrieb_an": None}],
    "push": {"zentrale_url": "https://push.example.test", "schluessel": "cpz1.0123abcd." + "A" * 43},
    "geraete_schluessel": {"0f0e": "c2NobHVlc3NlbA=="},
    "domains": {"modus": "alle", "liste": []},
    "sip_gw_name": "sip.example.test", "sip_domain": "anlage.test", "eigene_domains": ["example.test", "zweite.test"],
    "tls": {"cert": ZERT, "key": SCHL},
    "notbetrieb": {"notruf_leitung": 1, "ersatz_nach": 300, "notrufe": ["110", "112"]},
}
r_srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=r_srv.serve_forever, daemon=True).start()
(d / "standort.json").write_text(json.dumps({"zentrale_url": f"http://127.0.0.1:{r_srv.server_port}", "token": TOKEN,
                                             "wg_ip": "10.99.0.7", "zentrale_wg_ip": "10.99.0.1"}))
abruf.abrufen = echt
abruf.time.sleep = SCHLAF
rd = d / "rand"
# normaler Standort (ohne Block): kein Ordner rand
antwort.update(status=200, koerper=json.dumps({"ok": True, "notruf": None, "absender": {}}).encode())
abruf.abrufen()
check(not rd.exists(), "ohne Rand-Block: kein Ordner rand")
antwort.update(status=200, koerper=json.dumps({"ok": True, "notruf": None, "absender": {}, "rand": rand_block}).encode())
with contextlib.redirect_stdout(io.StringIO()) as aus_r:
    abruf.abrufen()
check(_stat.S_IMODE(rd.stat().st_mode) == 0o700, "rand/ 0700")
namen = ("ha1", "leitungen.json", "anschluesse.json", "rufnummern.json", "push.json", "geraete.json", "domains.json",
         "name.json", "notbetrieb.json", "tls/cert.pem", "tls/key.pem")
for name in namen:
    check((rd / name).is_file() and _stat.S_IMODE((rd / name).stat().st_mode) == 0o600, f"rand/{name} 0600")
check((rd / "ha1").read_text() == "MOBanna 0123456789abcdef0123456789abcdef 21\nMOBcarl " + "e" * 32 + " 23\n",
      f"ha1: Zeilen geraet ha1 nummer, unbrauchbare fallen heraus ({(rd / 'ha1').read_text()!r})")
check(json.loads((rd / "leitungen.json").read_text()) == rand_block["leitungen"], "leitungen.json wie im Abruf")
check(json.loads((rd / "anschluesse.json").read_text()) == rand_block["anschluesse"], "anschluesse.json")
check(json.loads((rd / "rufnummern.json").read_text()) == rand_block["rufnummern"], "rufnummern.json")
check(json.loads((rd / "push.json").read_text()) == rand_block["push"], "push.json")
check(json.loads((rd / "geraete.json").read_text()) == rand_block["geraete_schluessel"], "geraete.json = Push-Schlüssel der Geräte")
check(json.loads((rd / "domains.json").read_text()) == rand_block["domains"], "domains.json")
check(json.loads((rd / "notbetrieb.json").read_text()) == rand_block["notbetrieb"], "notbetrieb.json wie im Abruf")
check(json.loads((rd / "name.json").read_text()) == {"sip_gw_name": "sip.example.test", "sip_domain": "anlage.test",
                                                     "eigene_domains": ["example.test", "zweite.test"]}, "name.json")
check((rd / "tls" / "cert.pem").read_text() == ZERT and (rd / "tls" / "key.pem").read_text() == SCHL, "Zertifikat und Schlüssel")
# Traefik: dynamische Datei mit dem Zertifikat als Inhalt, Ziel telrise der Zentrale durch den Tunnel
tdat = rd / "traefik" / "telrise.yml"
check(tdat.is_file() and _stat.S_IMODE(tdat.stat().st_mode) == 0o600 and _stat.S_IMODE(tdat.parent.stat().st_mode) == 0o700,
      "traefik/telrise.yml 0600, Ordner 0700")
check(tdat.stat().st_uid == os.geteuid() and tdat.parent.stat().st_uid == os.geteuid(),
      "traefik/: gehört dem Abruf (Traefik am Rand liest als root ohne weitere Rechte)")
tj = json.loads(tdat.read_text())
ziel = tj["http"]["services"]["rand-zentrale"]["loadBalancer"]["servers"]
check(ziel == [{"url": "http://10.99.0.1:8091"}], f"Traefik: Ziel http://<zentrale_wg_ip>:8091 ({ziel})")
ro = tj["http"]["routers"]
check(ro["rand-app"]["rule"] == "PathPrefix(`/client/v1/`)" and ro["rand-app"]["entryPoints"] == ["websecure"]
      and "tls" in ro["rand-app"], "Traefik: :443 /client/v1/ mit TLS")
check(ro["rand-acme"]["rule"] == "PathPrefix(`/.well-known/acme-challenge/`)" and ro["rand-acme"]["entryPoints"] == ["web"],
      "Traefik: :80 nur /.well-known/acme-challenge/")
check(ro["rand-zeuge"]["rule"] == "Path(`/client/v1/zeuge`)" and ro["rand-zeuge"]["priority"] > len(ro["rand-app"]["rule"]),
      "Traefik: dritte Stelle geht vor /client/v1/ an den Dienst am Rand")
check(ro["rand-webinar"]["rule"] == "Path(`/client/v1/webinar/ws`)" and ro["rand-webinar"]["priority"] > len(ro["rand-app"]["rule"])
      and tj["http"]["services"]["rand-webinar"]["loadBalancer"]["servers"] == [{"url": "http://10.99.0.1:8098"}],
      "Traefik: Webinar-WebSocket geht vor /client/v1/ zur Videobrücke der Zentrale")
check(all(ro[r]["middlewares"] == ["rand-rate-webinar"] for r in ("rand-webinar", "rand-webinar-seite")) and ro["rand-webinar-seite"]["service"] == "rand-zentrale"
      and len(ro["rand-app"]["rule"]) < ro["rand-webinar-seite"]["priority"] < ro["rand-webinar"]["priority"], "Webinar: eigene, großzügigere Ratenbegrenzung")
check(set(ro) == {"rand-app", "rand-zeuge", "rand-webinar", "rand-webinar-seite", "rand-acme"}, "Traefik: sonst keine Router (alles andere 404)")
check(tj["tls"]["certificates"] == [{"certFile": ZERT, "keyFile": SCHL}], "Traefik: Zertifikat als PEM-Inhalt")
alles = aus_r.getvalue()
for g, name in ((PROVIDER, "Provider-Kennwort"), (APNS, "APNs"), (SCHL, "TLS-Schlüssel"), ("0123456789abcdef0123456789abcdef", "HA1")):
    check(g not in alles, f"{name} nicht im Protokoll")
# nur bei Änderung schreiben
zeiten = {n: (rd / n).stat().st_mtime_ns for n in (*namen, "traefik/telrise.yml")}
SCHLAF(0.05)
abruf.abrufen()
check(all((rd / n).stat().st_mtime_ns == t for n, t in zeiten.items()), "unverändert: keine Datei neu geschrieben")
# ohne Zertifikat: tls/ weg, Traefik ohne Zertifikat
rb2 = dict(rand_block, tls=None, push=None)
antwort.update(status=200, koerper=json.dumps({"ok": True, "notruf": None, "absender": {}, "rand": rb2}).encode())
abruf.abrufen()
check(not (rd / "tls" / "cert.pem").exists() and not (rd / "tls" / "key.pem").exists(), "tls null: Zertifikat und Schlüssel entfernt")
check("tls" not in json.loads(tdat.read_text()), "tls null: Traefik ohne Zertifikat")
check(json.loads((rd / "push.json").read_text()) is None, "push null: push.json null")
check(not list(rd.rglob(".*.tmp")), "keine Zwischendateien")
# öffentliche Adresse aus der Oberfläche der Zentrale
for wert, soll in (("203.0.113.5", "203.0.113.5\n"), ("kaputt", "203.0.113.5\n"), (None, "")):
    antwort.update(status=200, koerper=json.dumps({"ok": True, "notruf": None, "absender": {}, "rand": dict(rb2, oeffentlich=wert)}).encode())
    abruf.abrufen()
    check((rd / "oeffentlich").read_text() == soll, f"öffentliche Adresse {wert!r} -> {soll!r}")
# kaputter Rand-Block: Fehler, nichts geschrieben
vorher_l = (rd / "leitungen.json").read_bytes()
antwort.update(status=200, koerper=json.dumps({"ok": True, "rand": {"ha1": "kaputt"}}).encode())
e = fehler()
check("Rand" in e and (rd / "leitungen.json").read_bytes() == vorher_l, f"kaputter Rand-Block: Fehler, alte Dateien bleiben ({e})")
r_srv.shutdown()
# Rand: Zustand der Leitungen und des Notbetriebs als Anhang der Anfrage (nur frisch, nur Nummern)
(d / "zustand").mkdir(exist_ok=True)
zj = d / "zustand" / "zustand.json"
check(abruf.zustand_anhang() == "" if not zj.exists() else True, "ohne zustand.json kein Anhang")
zj.write_text(json.dumps({"zeit": time.time(), "leitungen": {"7": 1, "12": 0, "x": 1}, "notbetrieb": 0}))
check(abruf.zustand_anhang() == "?leitungen=12:0,7:1&notbetrieb=0", f"Anhang {abruf.zustand_anhang()}")
check(abruf.zustand_anhang(time.time() + 91) == "", "älter als 90 s: kein Anhang")
zj.write_text("{kaputt")
check(abruf.zustand_anhang() == "", "kaputt: kein Anhang")
zj.write_text(json.dumps({"zeit": time.time(), "leitungen": None}))
check(abruf.zustand_anhang() == "?leitungen=", "ohne Leitungen: leer")
zj.unlink()
# Automatisches Update: Vorgabe der Zentrale und Meldung
uj, um = d / "rand" / "update.json", d / "zustand" / "update.json"
uj.parent.mkdir(exist_ok=True)
uj.unlink(missing_ok=True)
sha = "a" * 40
lies = lambda: json.loads(uj.read_text())
abruf.update_schreiben(sha, None)
check(lies() == {"ziel": sha, "auto": True, "jetzt": 0}, "ältere Zentrale ohne Schalter: an")
abruf.update_schreiben(sha, {"auto": False, "jetzt": 5})
abruf.update_schreiben("main; rm", None)
check(lies() == {"ziel": None, "auto": False, "jetzt": 5}, "Schalter bleibt, Version nur als SHA")
check(abruf.update_anhang() == "", "ohne Dienst update kein Anhang")
um.write_text(json.dumps({"version": sha, "stand": "aktuell", "zeit": time.time()}))
check(abruf.update_anhang() == f"version={sha}&update=aktuell", "Version und Stand")
check(abruf.update_anhang(time.time() + 301) == "", "alte Meldung zählt nicht")
um.write_text(json.dumps({"version": "x&y", "stand": "a&b=1", "zeit": time.time()}))
check(abruf.update_anhang() == "", "nur feste Zeichen")
um.unlink()
print("alle Prüfungen ok")
