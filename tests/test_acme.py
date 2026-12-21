"""Test des Zertifikatsmoduls (acme.py) mit einer lego-Attrappe. Start: python3 tests/test_acme.py"""
import datetime, json, os, sys, tempfile, time
from pathlib import Path
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
import acme as A


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


check(A.parse_env("# x\nALL_INKL_LOGIN=w123\nALL_INKL_PASSWORD = a=b \n") == {"ALL_INKL_LOGIN": "w123", "ALL_INKL_PASSWORD": "a=b"},
      "Zugangsdaten gelesen (= im Wert erlaubt)")
for bad in ("kaputt", "lower=1", "A B=1"):
    try:
        A.parse_env(bad)
        check(False, f"abgelehnt: {bad}")
    except A.AcmeError:
        check(True, f"abgelehnt: {bad}")
check(A.merge_env({"X_A": A.MASK, "X_B": "neu"}, {"X_A": "alt", "X_B": "alt"}) == {"X_A": "alt", "X_B": "neu"}, "ausgeblendete Werte bleiben")
check(A.check_domains("Sip-GW.example.de, *.example.net example.net, sip-gw.example.de.") == ["sip-gw.example.de", "*.example.net", "example.net"],
      "Domains geprüft")
try:
    A.check_domains("a;b")
    check(False, "Domain mit ;")
except A.AcmeError:
    check(True, "Domain mit ; abgelehnt")
a = A.lego_args("/d", "x@example.de", "allinkl", ["a.example.de", "b.example.de"], "1.1.1.1:53", True, False)
check(a[-1] == "run" and a.count("--domains") == 2 and "--dns.resolvers" in a and any("staging" in x for x in a), "Aufruf run")
check(A.lego_args("/d", "x@example.de", "allinkl", ["a.example.de"], "", False, True)[-4:] == ["renew", "--days", "30", "--no-random-sleep"],
      "Aufruf renew")

a = A.lego_args("/d", "x@example.de", "allinkl", ["a.example.de"], "", False, False, 90)
check(a[a.index("--dns.propagation-wait") + 1] == "90s" and a[-1] == "run", "Wartezeit vor der Prüfung")
check("--dns.propagation-wait" not in A.lego_args("/d", "x@example.de", "allinkl", ["a.example.de"], "", False, False, 0),
      "0 = lego prüft selbst")

# Ablauf mit Attrappe: lego schreibt Zertifikat und Schlüssel, telrise legt sie für Kamailio ab
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
d = Path(tempfile.mkdtemp())
k = ec.generate_private_key(ec.SECP256R1())
n = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "sip-gw.example.de")])
now = datetime.datetime.now(datetime.timezone.utc)
c = (x509.CertificateBuilder().subject_name(n).issuer_name(n).public_key(k.public_key()).serial_number(1)
     .not_valid_before(now).not_valid_after(now + datetime.timedelta(days=90))
     .add_extension(x509.SubjectAlternativeName([x509.DNSName("sip-gw.example.de"), x509.DNSName("example.net")]), False)
     .sign(k, hashes.SHA256()))
(d / "src.crt").write_bytes(c.public_bytes(serialization.Encoding.PEM))
(d / "src.key").write_bytes(k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
lego = d / "lego"
lego.write_text(f"""#!/bin/sh
ALLE="$*"
# Attrappe: Pfad aus --path, Geheimnis im Protokoll
while [ $# -gt 0 ]; do [ "$1" = --path ] && P=$2; shift; done
echo "$ALLE" > {d}/aufruf
echo "login $ALL_INKL_PASSWORD"
mkdir -p "$P/certificates" && cp {d}/src.crt "$P/certificates/sip-gw.example.de.crt" && cp {d}/src.key "$P/certificates/sip-gw.example.de.key"
""")
os.chmod(lego, 0o755)
A.LEGO = str(lego)
import flask
from db import open_db
app = flask.Flask("test_acme")
cfg, data = d / "cfg", d / "data"
cfg.mkdir(); data.mkdir()
A.register(app, True, cfg, data)
web = app.test_client()
body = {"domains": "sip-gw.example.de, example.net", "provider": "allinkl", "email": "x@example.de",
           "env": "ALL_INKL_LOGIN=w123\nALL_INKL_PASSWORD=geheim99", "resolver": "1.1.1.1:53"}
check(web.post("/api/acme", json=body).get_json()["ok"], "gespeichert")
check(oct((cfg / "telrise.db").stat().st_mode)[-3:] == "600", "Einstellungen nur für telrise lesbar")
st = web.get("/api/acme").get_json()
check("geheim99" not in json.dumps(st) and "ALL_INKL_PASSWORD=" + A.MASK in st["settings"]["env"], "Passwort nicht in der Oberfläche")
body = {**body, "env": "ALL_INKL_LOGIN=w123\nALL_INKL_PASSWORD=" + A.MASK}
web.post("/api/acme", json=body)
check(open_db(cfg).get("telrise-acme", {})["env"]["ALL_INKL_PASSWORD"] == "geheim99", "Passwort bleibt beim Speichern")
web.post("/api/acme/issue")
for _ in range(50):
    st = web.get("/api/acme").get_json()
    if not st["state"]["running"]:
        break
    time.sleep(0.1)
check(st["state"]["ok"] is True, f"ausgestellt {st['state']}")
check("geheim99" not in st["state"]["log"] and A.MASK in st["state"]["log"], "Passwort nicht im Protokoll")
check((data / "tls" / "cert.pem").read_bytes() == (d / "src.crt").read_bytes()
      and oct((data / "tls" / "key.pem").stat().st_mode)[-3:] == "600", "für Kamailio abgelegt")
check(st["cert"]["names"] == ["sip-gw.example.de", "example.net"] and 88 <= st["cert"]["days"] <= 90, "Zertifikat erkannt")
check(st["settings"]["wait"] == 120 and "--dns.propagation-wait 120s" in (d / "aufruf").read_text(),
      "ohne Angabe 120 s, auch bei Einstellungen von früher")
for falsch in ("x", -1, 901, 1.5, True):
    check(web.post("/api/acme", json={**body, "wait": falsch}).status_code == 400, f"Wartezeit abgelehnt: {falsch!r}")
web.post("/api/acme", json={**body, "wait": "300"})
check(web.get("/api/acme").get_json()["settings"]["wait"] == 300, "Wartezeit gespeichert")
web.post("/api/acme", json=body)
check(web.get("/api/acme").get_json()["settings"]["wait"] == 300, "ohne Angabe bleibt die Wartezeit")
print("alles ok")
