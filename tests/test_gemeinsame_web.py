"""Gemeinsame Adresse über die Oberfläche: speichern, ablehnen, Zertifikat, Gateway der Windows-App. Mit --zeigen auf Port 8088"""
import datetime
import os
import sys
import tempfile
from pathlib import Path

d = tempfile.mkdtemp()
os.environ.update(ANLAGE="asterisk", TELRISE_ANMELDUNG="offen", TELRISE_DEMO="", VM_CONFIG_DIR=d + "/cfg", PHONEAPP_DATA_DIR=d + "/push",
                  VM_SPOOL_DIR=d + "/spool", VM_HOST_IP="192.168.10.110", HOST_IP="", SIP_DOMAIN="anlage.test", VM_AMI_SECRET="probe",
                  SIP_GW_NAME="telefon1.example.de", SIP_PUBLIC_DOMAIN="example.de", TZ="Europe/Berlin", KAMAILIO_RPC_URL="http://127.0.0.1:9/RPC")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

import anlage_asterisk
import gemeinsame_adresse
import servername
import telrise


class Ami:
    def command(self, cmd):
        return ""


anlage_asterisk.ami_verbindung = lambda: Ami()
anlage_asterisk.Halten.start = lambda self: None
app = telrise.create_app(anlage_asterisk.KeineCme())
an, c = app.config["ANLAGE"], app.test_client()
red, db = an.redundanz, an.db
DNS = {}
servername.zeigt_hierher = lambda n, ip: DNS.get(n) == ip


def check(ok, was):
    print(("ok      " if ok else "FEHLER  ") + was)
    if not ok:
        sys.exit(1)


def zert(*namen):
    k, n = ec.generate_private_key(ec.SECP256R1()), x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, namen[0])])
    t = datetime.datetime.now(datetime.timezone.utc)
    z = x509.CertificateBuilder().subject_name(n).issuer_name(n).public_key(k.public_key()).serial_number(1).not_valid_before(t).not_valid_after(
        t + datetime.timedelta(days=60)).add_extension(x509.SubjectAlternativeName([x509.DNSName(x) for x in namen]), False).sign(k, hashes.SHA256())
    (Path(d) / "push/tls").mkdir(parents=True, exist_ok=True)
    (Path(d) / "push/tls/cert.pem").write_bytes(z.public_bytes(serialization.Encoding.PEM))
    (Path(d) / "push/tls/key.pem").write_bytes(k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))


def put(**k):
    r = c.put("/api/redundanz/adresse", json=k, headers={"X-Telrise-Request": "1"})
    return r.status_code, r.get_json()


stand = lambda: c.get("/api/redundanz").get_json()["adresse"]
datei = Path(d) / "push/gemeinsam"
zert("telefon1.example.de")
check(stand() is None and put(ip="192.168.10.50")[0] == 409, "ohne zweiten Server nicht einstellbar")
red.merken(gekoppelt=True, rolle="haupt", aktiv=True, partner="192.168.10.111:8080",
           partner_info={"host": "192.168.10.111", "gw": "telefon2.example.de", "domain": "anlage.test", "name": "telefon2", "port": 5062, "web": "http://192.168.10.111:8080"})
check(stand()["aenderbar"] and not stand()["ip"] and not datei.exists(), "gekoppelt: einstellbar, noch aus")
for ip, name in (("192.168.10.111", ""), ("192.168.10.110", ""), ("192.168.10.50", "telefon2.example.de"), ("192.168.10.50", "telefon1.example.de"), ("x", "")):
    check(put(ip=ip, name=name)[0] == 400, f"abgelehnt: {ip} {name}")
gestartet = []
a = app.config["ACME"]
a["start"] = lambda *x: gestartet.append(x) or True
a["save"]({**a["settings"](), "domains": ["telefon1.example.de"], "email": "a@example.de", "methode": "dns", "provider": "allinkl"})
check(put(ip="192.168.10.50", name="telrise.example.de")[0] == 200, "gespeichert")
check(a["settings"]()["domains"] == ["telefon1.example.de", "telrise.example.de"] and len(gestartet) == 1, "Name im Zertifikat, wird ausgestellt")
check(datei.read_text().startswith("192.168.10.50 1 8080 "), "Kamailio soll sie tragen")
check("telrise.example.de" in red.partner_domains(), "gilt als eigene Domain")
s = stand()
check((s["hier"], s["stand"], s["dns"], s["zertifikat"]) == (True, "", False, False), "Kamailio antwortet nicht: unbekannt, nicht „aktiv“")

info = lambda ua: app.config["PHONEAPP_MOBILE"] and c.get("/client/v1/info?ext=21&device=PC&tls=1", headers={"User-Agent": ua, "Authorization": "Bearer " + token}).get_json()
token = c.post("/api/phoneapp/geheimnisse", headers={"X-Telrise-Request": "1"}).get_json().get("token", "")
os.environ["TELRISE_GERAETEPRUEFUNG"] = "protokoll"
WIN, MAC = "Telrise Softphone/1 (Windows)", "Telrise/1 CFNetwork"
i = info(WIN)
if i.get("ok"):
    check(i["gateway"]["host"] == "telefon1.example.de", "Windows-App: ohne DNS und Zertifikat weiter der Hauptserver")
    DNS["telrise.example.de"] = "192.168.10.50"
    zert("telefon1.example.de", "telrise.example.de")
    check(info(WIN)["gateway"]["host"] == "telrise.example.de" and info(WIN)["gateway"]["transport"] == "tls", "Windows-App: gemeinsame Adresse")
    check(info(MAC)["gateway"]["host"] == "telefon1.example.de", "andere Apps: weiter beide Server")
else:
    check(False, f"info: {i}")

red.merken(aktiv=False)
red.adresse_melden()
check(datei.read_text().startswith("192.168.10.50 0 ") and put(ip="")[0] in (403, 409, 423), "in Bereitschaft: nicht hier, nicht änderbar")
red.merken(gekoppelt=False, rolle="getrennt")
red.adresse_melden()
check(datei.read_text().startswith("192.168.10.50 0 "), "früherer Zweitserver trägt sie nicht")
red.merken(rolle="haupt")
red.adresse_melden()
check(datei.read_text().startswith("192.168.10.50 1 "), "entkoppelter Hauptserver behält sie")
check(put(ip="")[0] == 200 and not datei.exists() and a["settings"]()["domains"] == ["telefon1.example.de"], "ausgeschaltet, Name aus dem Zertifikat")
print("test_gemeinsame_web: ok")
if "--zeigen" in sys.argv:
    red.merken(gekoppelt=True, aktiv=True)
    put(ip="192.168.10.50", name="telrise.example.de")
    gemeinsame_adresse.stand = lambda: "da"
    DNS.clear()
    zert("telefon1.example.de")
    app.run("0.0.0.0", 8088)
