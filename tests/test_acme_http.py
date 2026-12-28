"""Zertifikat per HTTP-01, Haken nach der Ausstellung, A-Eintrag-Warnung (acme.py, anlage_asterisk.gateway_namen_setzen).
Start: python3 tests/test_acme_http.py"""
import datetime, os, sys, tempfile, time
from pathlib import Path
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
import acme as A


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


# lego_args
A.LEGO = "/usr/local/bin/lego"
dom = ["a.example.de"]
h = A.lego_args("/d", "x@example.de", "", dom, "1.1.1.1:53", False, False, 120, "http")
check(h == ["/usr/local/bin/lego", "--accept-tos", "--email", "x@example.de", "--path", "/d", "--http", "--http.port",
            ":8089", "--key-type", "ec256", "--domains", "a.example.de", "run"], f"HTTP-Argumente {h}")
check("--dns" not in h and "--dns.resolvers" not in h and "--dns.propagation-wait" not in h, "kein DNS bei HTTP")
check(A.lego_args("/d", "x@example.de", "", dom, "", False, True, methode="http")[-4:] ==
      ["renew", "--days", "30", "--no-random-sleep"], "renew bei HTTP")
try:
    A.lego_args("/d", "x@example.de", "", ["*.example.de"], "", False, False, methode="http")
    check(False, "Platzhalter bei HTTP")
except A.AcmeError:
    check(True, "Platzhalter bei HTTP abgelehnt")
try:
    A.lego_args("/d", "x@example.de", "allinkl", dom, "", False, False, methode="ftp")
    check(False, "unbekannte Methode")
except A.AcmeError:
    check(True, "unbekannte Methode abgelehnt")
# bisherige Argumentliste (CME-Stack) unverändert
heute = ["/usr/local/bin/lego", "--accept-tos", "--email", "x@example.de", "--path", "/d", "--dns", "allinkl", "--key-type",
         "ec256", "--dns.resolvers", "1.1.1.1:53", "--dns.propagation-wait", "120s",
         "--server", "https://acme-staging-v02.api.letsencrypt.org/directory", "--domains", "a.example.de",
         "--domains", "b.example.de", "run"]
check(A.lego_args("/d", "x@example.de", "allinkl", ["a.example.de", "b.example.de"], "1.1.1.1:53", True, False) == heute,
      "ohne methode identisch zu vorher")
# TELRISE_ACME_SERVER (Ende-zu-Ende-Test mit Pebble): eigene ACME-Adresse statt Let's Encrypt, nur wenn gesetzt
os.environ["TELRISE_ACME_SERVER"] = "https://172.28.250.4:14000/dir"
s = A.lego_args("/d", "x@example.de", "", dom, "", False, False, methode="http")
check(s[-5:] == ["--server", "https://172.28.250.4:14000/dir", "--domains", "a.example.de", "run"],
      f"TELRISE_ACME_SERVER: --server vor den Domains {s}")
s = A.lego_args("/d", "x@example.de", "allinkl", dom, "", True, False)
check(s.count("--server") == 1 and s[s.index("--server") + 1] == "https://172.28.250.4:14000/dir",
      "TELRISE_ACME_SERVER gilt auch vor staging (nur ein --server)")
os.environ["TELRISE_ACME_SERVER"] = "  "
check(A.lego_args("/d", "x@example.de", "allinkl", ["a.example.de", "b.example.de"], "1.1.1.1:53", True, False) == heute,
      "TELRISE_ACME_SERVER leer: wie vorher")
del os.environ["TELRISE_ACME_SERVER"]
check("ipv64" in A.PROVIDERS and A.PROVIDERS["ipv64"][1] == ["IPV64_API_KEY"], "ipv64 in der Anbieterliste")

# DNS-Prüfung
orig = A.aufloesen
TAB = {"ok.example.de": (["192.168.10.5"], []), "privat.example.de": (["192.168.9.9"], []),
       "oeff.example.de": (["8.8.8.8"], []), "v6.example.de": (["192.168.10.5"], ["2001:db8::1"])}
A.aufloesen = lambda d, zeitlimit=4.0: TAB.get(d, ([], []))
check(A.a_pruefung(["ok.example.de"], "192.168.10.5") == ("", ""), "HOST_IP: alles ok")
w, h = A.a_pruefung(["privat.example.de"], "192.168.10.5")
check("privat.example.de" in w and "192.168.10.5" in w and h == "", "private Adresse ungleich HOST_IP: Warnung")
w, h = A.a_pruefung(["weg.example.de"], "192.168.10.5")
check("nicht auflösbar" in w, "nicht auflösbar: Warnung")
w, h = A.a_pruefung(["oeff.example.de"], "192.168.10.5")
check(w == "" and "oeff.example.de" in h and "Port 80" in h and "Router" in h, "öffentliche Adresse: nur Hinweis")
w, h = A.a_pruefung(["v6.example.de"], "192.168.10.5")
check("AAAA" in w and "IPv6" in w, "AAAA-Eintrag: Warnung")

# Ablauf mit Attrappe
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
d = Path(tempfile.mkdtemp())
k = ec.generate_private_key(ec.SECP256R1())
n = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "ok.example.de")])
now = datetime.datetime.now(datetime.timezone.utc)
c = (x509.CertificateBuilder().subject_name(n).issuer_name(n).public_key(k.public_key()).serial_number(1)
     .not_valid_before(now).not_valid_after(now + datetime.timedelta(days=90))
     .add_extension(x509.SubjectAlternativeName([x509.DNSName("ok.example.de")]), False).sign(k, hashes.SHA256()))
(d / "src.crt").write_bytes(c.public_bytes(serialization.Encoding.PEM))
(d / "src.key").write_bytes(k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
lego = d / "lego"
lego.write_text(f"""#!/bin/sh
ALLE="$*"
while [ $# -gt 0 ]; do [ "$1" = --path ] && P=$2; shift; done
echo "$ALLE" > {d}/aufruf
echo "${{LEGO_CA_CERTIFICATES-ungesetzt}}" > {d}/ca
[ -f {d}/scheitern ] && {{ echo "Port 80 nicht erreichbar"; exit 1; }}
mkdir -p "$P/certificates" && cp {d}/src.crt "$P/certificates/ok.example.de.crt" && cp {d}/src.key "$P/certificates/ok.example.de.key"
""")
os.chmod(lego, 0o755)
A.LEGO = str(lego)
import flask
app = flask.Flask("test_acme_http")
cfg, data = d / "cfg", d / "data"
cfg.mkdir(); data.mkdir()
A.register(app, True, cfg, data)
web = app.test_client()
os.environ["HOST_IP"] = "192.168.10.5"
body = {"methode": "http", "domains": "ok.example.de", "email": "x@example.de"}
# HTTP-Prüfung nur mit eigenem Traefik (Installation, TRAEFIK_IP); im CME-Stack weder Auswahl noch Speichern
os.environ.pop("TRAEFIK_IP", None)
check(web.get("/api/acme").get_json()["http_moeglich"] is False, "ohne TRAEFIK_IP: http_moeglich false")
r = web.post("/api/acme", json=body)
check(r.status_code == 400 and "Traefik" in r.get_json()["error"], "ohne TRAEFIK_IP: HTTP abgelehnt")
os.environ["TRAEFIK_IP"] = "172.30.3.14"
check(web.get("/api/acme").get_json()["http_moeglich"] is True, "mit TRAEFIK_IP: http_moeglich true")
A.aufloesen = lambda d, zeitlimit=4.0: TAB.get(d, ([], [])) if d != "falsch.example.de" else (["192.168.40.7"], [])
r = web.post("/api/acme", json=body).get_json()
check(r["ok"] and "warnung" not in r, "HTTP speichern ohne Anbieter, A-Eintrag passt")
r = web.post("/api/acme", json={**body, "domains": "falsch.example.de"}).get_json()
check(r["ok"] and "falsch.example.de" in r["warnung"], "falscher A-Eintrag: Warnung, kein Fehler")
r = web.post("/api/acme", json={**body, "domains": "oeff.example.de"}).get_json()
check(r["ok"] and "warnung" not in r and "Router" in r["hinweis"], "öffentliche Adresse: Hinweis in der Antwort")
r = web.post("/api/acme", json={**body, "domains": "weg.example.de"}).get_json()
check(r["ok"] and r["warnung"], "nicht auflösbar: Warnung")
check(web.post("/api/acme", json={**body, "domains": "*.example.de"}).status_code == 400, "Platzhalter bei HTTP abgelehnt (Speichern)")
check(web.post("/api/acme", json={**body, "methode": "x"}).status_code == 400, "unbekannte Methode abgelehnt (Speichern)")
web.post("/api/acme", json=body)
A.aufloesen = lambda d, zeitlimit=4.0: TAB.get(d, ([], []))
check(web.get("/api/acme").get_json()["settings"]["methode"] == "http", "Methode gespeichert")

gerufen = []
A.nach_ausstellung[:] = [lambda dm: gerufen.append(("a", dm)), lambda dm: 1 / 0, lambda dm: gerufen.append(("c", dm))]


def warten():
    for _ in range(80):
        st = web.get("/api/acme").get_json()
        if not st["state"]["running"]:
            return st
        time.sleep(0.1)


(d / "scheitern").write_text("")
web.post("/api/acme/issue")
st = warten()
check(st["state"]["ok"] is False and gerufen == [] and not (data / "tls" / "cert.pem").exists(),
      "gescheitert: kein Haken, kein Zertifikat")
check("--http" in (d / "aufruf").read_text() and "--dns" not in (d / "aufruf").read_text(), "lego mit --http gerufen")
check((d / "ca").read_text().strip() == "ungesetzt", "ohne LEGO_CA_CERTIFICATES: nicht an lego")
os.environ["LEGO_CA_CERTIFICATES"] = "/data/asterisk/pebble-ca.pem"
web.post("/api/acme/issue")
warten()
check((d / "ca").read_text().strip() == "/data/asterisk/pebble-ca.pem", "LEGO_CA_CERTIFICATES geht an lego (Test-CA)")
del os.environ["LEGO_CA_CERTIFICATES"]
(d / "scheitern").unlink()
web.post("/api/acme/issue")
st = warten()
check(st["state"]["ok"] is True and (data / "tls" / "cert.pem").exists(), "ausgestellt")
check(gerufen == [("a", ["ok.example.de"]), ("c", ["ok.example.de"])], "alle Haken mit den Domains, Fehler im Haken stört nicht")
check("division by zero" in st["state"]["haken"], "Hakenfehler im Status (Ausstellung bleibt ok)")
gerufen.clear()
A.nach_ausstellung[:] = [lambda dm: gerufen.append(dm)]
os.environ["ACME_START_VERZOEGERUNG"] = "0"
app5 = flask.Flask("t5")
A.register(app5, False, cfg, data)         # Start im Betrieb: Haken laufen einmal nach, weil ein Zertifikat da ist
for _ in range(50):
    if gerufen:
        break
    time.sleep(0.1)
check(gerufen == [["ok.example.de"]], "beim Start laufen die Haken erneut (Zertifikat vorhanden)")

# Einstellungen von früher ohne methode: DNS
from db import open_db
cfg2, data2 = d / "cfg2", d / "data2"
cfg2.mkdir(); data2.mkdir()
open_db(cfg2).put("telrise-acme", {"domains": ["ok.example.de"], "provider": "allinkl", "email": "x@example.de", "env": {}})
app2 = flask.Flask("t2")
A.register(app2, True, cfg2, data2)
w2 = app2.test_client()
check(w2.get("/api/acme").get_json()["settings"]["methode"] == "dns", "ohne Feld methode = dns")
w2.post("/api/acme/issue")
for _ in range(50):
    if not w2.get("/api/acme").get_json()["state"]["running"]:
        break
    time.sleep(0.1)
check("--dns allinkl" in (d / "aufruf").read_text() and "--http" not in (d / "aufruf").read_text(), "altes Setup: DNS")
r = w2.post("/api/acme", json={"domains": "ok.example.de", "provider": "allinkl", "email": "x@example.de"}).get_json()
check(r == {"ok": True}, "DNS-Speichern wie vorher (keine Warnung)")

# Haken: Gateway-Name über den Agent
import anlage_asterisk as AA


class Agent:
    def __init__(self):
        self.calls = []

    def aufruf(self, m, p, daten=None, zeitlimit=5):
        self.calls.append((m, p, daten))
        return {}


for v in ("SIP_GW_NAME", "SIP_PUBLIC_DOMAIN"):
    os.environ.pop(v, None)
ag = Agent()
cfg3 = d / "cfg3"
check(AA.gateway_namen_setzen(cfg3, ["sip.example.de", "x.example.de"], ag) is True, "Name weicht von der Umgebung ab: Agent gerufen")
check(ag.calls == [("PUT", "/umgebung", {"SIP_GW_NAME": "sip.example.de", "SIP_PUBLIC_DOMAIN": "example.de"})],
      f"PUT /umgebung mit beiden Schlüsseln {ag.calls}")
os.environ.update(SIP_GW_NAME="sip.example.de", SIP_PUBLIC_DOMAIN="example.de")      # web neu erzeugt
check(AA.gateway_namen_setzen(cfg3, ["sip.example.de"], ag) is False and len(ag.calls) == 1, "Umgebung hat den Namen: kein Aufruf")
check(AA.gateway_namen_setzen(cfg3, ["neu.example.de"], ag) is True and len(ag.calls) == 2, "anderer Name: Aufruf")
os.environ["SIP_PUBLIC_DOMAIN"] = "anders.example.de"
check(AA.gateway_namen_setzen(cfg3, ["sip.example.de"], ag) is True, "nur ein Schlüssel stimmt: Aufruf")
for _d, _g, _soll in ((["telefon1.example.de", "example.de"], "telefon1.example.de", "example.de"), (["telefon.example.de"], "telefon.example.de", "example.de"),
                      (["example.org", "tk.example.de"], "tk.example.de", "example.org"), (["example.de"], "example.de", "example.de"),
                      (["tel.example.co.uk"], "tel.example.co.uk", "example.co.uk"), (["example.co.uk"], "example.co.uk", "example.co.uk"),
                      (["*.example.de", "a.example.de"], "a.example.de", "example.de")):
    check(A.sip_domain(_d, _g) == _soll, f"SIP-Domain zu {_g}: {_soll}")
import db as _db    # noqa: E402
_db.open_db(cfg3).put("telrise-phoneapp", {"gateway_host": "Telefon.example.de"})
_db.open_db(cfg3).put("telrise-acme", {"domains": ["example.de", "telefon.example.de"]})
_vor = dict(os.environ)
os.environ.update(SIP_GW_NAME="telefon.example.de", SIP_PUBLIC_DOMAIN="telefon.example.de")
AA.gateway_namen_setzen(cfg3, ["example.de", "telefon.example.de"], ag)
check(ag.calls[-1][-1] == {"SIP_GW_NAME": "telefon.example.de", "SIP_PUBLIC_DOMAIN": "example.de"} or
      {"SIP_GW_NAME": "telefon.example.de", "SIP_PUBLIC_DOMAIN": "example.de"} in ag.calls[-1],
      f"Domain vorn im Zertifikat: Gateway-Name der Apps bleibt {ag.calls[-1]}")
os.environ.update(SIP_GW_NAME="example.de", SIP_PUBLIC_DOMAIN="example.de")
check(A.gateway_name(_db.open_db(cfg3)) == "telefon.example.de", "Apps bekommen ihren Namen auch bei anderem SIP_GW_NAME")
_db.open_db(cfg3).put("telrise-phoneapp", {"gateway_host": "192.0.2.1"})
check(A.gateway_name(_db.open_db(cfg3)) == "example.de", "Name nicht im Zertifikat: SIP_GW_NAME")
os.environ.clear(); os.environ.update(_vor)
_alt, _dns = A.aufloesen, {"example.de": ["192.0.2.9"], "telefon2.example.de": ["192.168.10.12"]}
A.aufloesen = lambda n, z=4.0: (_dns.get(n, []), [])
os.environ["VM_HOST_IP"] = "192.168.10.12"
_n = ["example.de", "telefon2.example.de"]
check(A.eigener_name(_n, "example.de") == "telefon2.example.de", "Name, der auf den Server zeigt, nicht die Domain vorn")
_dns.clear()
check(A.eigener_name(_n, "telefon2.example.de") == "telefon2.example.de", "DNS antwortet nicht: Name bleibt")
_dns["example.de"] = ["192.0.2.9"]
check(A.eigener_name(_n, "telefon2.example.de") == "example.de", "kein Name zeigt hierher: der erste")
A.aufloesen = _alt
_info, _tls = A.cert_info, d / "push3" / "tls"
_tls.mkdir(parents=True)
os.environ["PHONEAPP_DATA_DIR"] = str(d / "push3")
_db.open_db(cfg3).put("telrise-acme", {"domains": ["example.de", "telefon2.example.de", "a.example.org"]})
check(A.fehlende_namen(_db.open_db(cfg3)) == [], "ohne Zertifikat fehlt kein Name")
(_tls / "cert.pem").write_bytes(b"x")
A.cert_info = lambda pem: {"names": ["Telefon2.example.de", "*.example.org"]}
check(A.fehlende_namen(_db.open_db(cfg3)) == ["example.de"], "nur der Name, den das Zertifikat nicht hat, auch mit Platzhalter")
A.cert_info = _info
check(A.parse_env("LEGO_DISABLE_CNAME_SUPPORT=true") == {"LEGO_DISABLE_CNAME_SUPPORT": "true"}, "CNAME-Schalter erlaubt")
for k in ("LEGO_PATH", "LEGO_DISABLE_CNAME_SUPPORTX", "PATH", "GOPROXY", "LD_PRELOAD"):
    check(bool(A.RE_KEY_GESPERRT.fullmatch(k)), f"{k} bleibt gesperrt")
os.environ.clear(); os.environ.update(_vor)
check(AA.gateway_namen_setzen(cfg3, ["*.example.de"], ag) is False, "Platzhalter nie als Gateway-Name")
os.environ.pop("AGENT_URL", None)
check(AA.gateway_namen_setzen(cfg3, ["a.example.de"], None) is False, "ohne AGENT_URL nichts")


class Kaputt:
    def aufruf(self, *a, **k):
        raise RuntimeError("Agent weg")


try:
    AA.gateway_namen_setzen(cfg3, ["b.example.de"], Kaputt())
    check(False, "Fehler wird durchgereicht")
except RuntimeError:
    check(True, "Agent-Fehler wird durchgereicht (Haken-Schleife meldet ihn)")

# Haken über die Registrierung: ruft wirklich traefik_dyn.aktualisieren, Reihenfolge Traefik, dann Gateway
import traefik_dyn
reihe = []
traefik_dyn.aktualisieren = lambda cfgdir, *a, **k: reihe.append(("traefik", cfgdir))
AA.gateway_namen_setzen = lambda cfgdir, domains, client=None: reihe.append(("gateway", domains))
AA.acme_haken_setzen(cfg3)
check(len(A.nach_ausstellung) == 2, "zwei Haken registriert")
for hk in A.nach_ausstellung:
    hk(["z.example.de"])
check(reihe == [("traefik", cfg3), ("gateway", ["z.example.de"])], f"Traefik-Datei zuerst, Gateway zuletzt {reihe}")
print("alles ok")

# Zweitserver der Redundanz: Name von hier, Zugangsdaten vom Hauptserver
from types import SimpleNamespace
fest = ["zugang"]
app2.config["ZWEITSERVER"] = SimpleNamespace(zertifikat_fest=lambda: fest[0], red=SimpleNamespace(gekoppelt=True, rolle="zweit", partner={}),
                                             zugang=lambda: {"env": {"ALL_INKL_PASSWORD": "geheim"}, "email": "haupt@example.de", "provider": "allinkl", "methode": "dns", "vom_haupt": True})
st = w2.get("/api/acme").get_json()
check(st["vom_haupt"] == "zugang" and "ALL_INKL_PASSWORD=****" in st["settings"]["env"] and "geheim" not in str(st), "Zugang vom Hauptserver, Kennwort verdeckt")
check(w2.post("/api/acme", json={"domains": "zwei.example.de"}).get_json()["ok"], "am Zweitserver genügt der Name")
s2 = open_db(cfg2).get("telrise-acme", {})
check(s2["domains"] == ["zwei.example.de"] and s2["env"] == {"ALL_INKL_PASSWORD": "geheim"} and s2["email"] == "haupt@example.de", "Angaben des Hauptservers gespeichert")
fest[0] = "alles"
check(w2.post("/api/acme", json={"domains": "x.example.de"}).status_code == 400, "auch der Name vom Hauptserver: gesperrt")
