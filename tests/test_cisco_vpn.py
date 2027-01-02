"""VPN für Cisco-Telefone (cisco_vpn.py): Adresse, Zugang je Telefon, Abschnitt der Telefondatei, vpn.json für den Dienst.
Start: tests/run.sh test_cisco_vpn"""
import base64, hashlib, json, os, ssl, stat, sys, tempfile
from pathlib import Path
d = tempfile.mkdtemp()
os.environ.update(ANLAGE="asterisk", TELRISE_ANMELDUNG="offen", TELRISE_DEMO="", VM_CONFIG_DIR=d + "/cfg", PHONEAPP_DATA_DIR=d + "/push",
                  VM_SPOOL_DIR=d + "/spool", VM_HOST_IP="192.168.10.110", SIP_DOMAIN="anlage.test", VM_AMI_SECRET="probe",
                  SIP_GW_NAME="", CISCO_DIR=d + "/cisco", TZ="Europe/Berlin")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import xml.etree.ElementTree as ET
import anlage_asterisk
import cisco_web
import telrise

cisco_web.ASYNC = False


class Ami:
    def command(self, cmd):
        return ""


anlage_asterisk.ami_verbindung = lambda: Ami()
anlage_asterisk.Halten.start = lambda self: None
app = telrise.create_app(anlage_asterisk.KeineCme())
neustarts = []
app.config["SHAREDLINE_AGENT"] = lambda: type("A", (), {"neustart": lambda self, n: neustarts.append(n) or True})()
c, db = app.test_client(), app.config["ANLAGE"].db
VPN, CD = Path(d) / "push/vpn/vpn.json", Path(d) / "cisco"


def api(methode, url, **kw):
    return c.open(url, method=methode, headers={"X-Telrise-Request": "1"}, **kw).get_json()


def ok(*a, **kw):
    r = api(*a, **kw)
    assert r and r.get("ok"), (a, r)
    return r


ok("PUT", "/api/anlage/anschluss/21", json={"neu": True, "name": "Anna", "standort": 1})
for name, modell, mac in (("Cisco21", "8845", "AABBCC000001"), ("Klein21", "6901", "AABBCC000002")):
    ok("POST", "/api/phoneapp/mobiles", json={"name": name, "dn": "21", "art": "telefon", "cisco": {"modell": modell, "mac": mac}})
datei = CD / "SEPAABBCC000001.cnf.xml"
assert "vpnGroup" not in datei.read_text()
assert not api("PUT", "/api/cisco/vpn/Cisco21", json={"an": True})["ok"]                    # erst die Adresse
for falsch in ("", "a b.de", "https://x.de", "x", "x.de/svc", 'x.de"'):
    assert not api("PUT", "/api/cisco/vpn", json={"adresse": falsch, "port": 4433})["ok"], falsch
assert not api("PUT", "/api/cisco/vpn", json={"adresse": "vpn.example.com", "port": 443})["ok"]
r = ok("PUT", "/api/cisco/vpn", json={"adresse": "VPN.example.com.", "port": 4433})
assert r["adresse"] == "vpn.example.com" and [t["name"] for t in r["telefone"]] == ["Cisco21"]
assert json.loads(VPN.read_text())["benutzer"] == [] and stat.S_IMODE(VPN.stat().st_mode) == 0o600
assert not api("PUT", "/api/cisco/vpn/Klein21", json={"an": True})["ok"]

neustarts.clear()
ok("PUT", "/api/cisco/vpn/Cisco21", json={"an": True})
assert neustarts == ["Cisco21"]
z = ok("POST", "/api/cisco/vpn/Cisco21/zugang", json={})
v = json.loads(VPN.read_text())
assert v["benutzer"] == [{"name": z["benutzer"], "kennwort": z["kennwort"]}] and z["kennwort"].isdigit() and len(z["kennwort"]) == 12
x = ET.fromstring(datei.read_text())
g = x.find("vpnGroup")
assert [e.tag for e in x].index("vpnGroup") == [e.tag for e in x].index("sipProfile") - 1
assert g.findtext("addresses/url1") == "https://vpn.example.com:4433/svc"
assert base64.b64decode(g.findtext("credentials/certHash1")) == hashlib.sha1(ssl.PEM_cert_to_DER_cert(v["cert"])).digest()
assert x.findtext(".//processNodeName") == "192.168.10.110" and z["kennwort"] not in datei.read_text()

# Über den Rand-Proxy: Port im Abruf und für den Filter am Tunnel, keine Sperre je Adresse im Gateway
assert app.config["CISCO_VPN_RAND"]() == {"port": 4433} and ok("GET", "/api/cisco/vpn")["proxys"] == [] and json.loads(VPN.read_text())["proxy"] is False
(Path(d) / "push/wg").mkdir(parents=True, exist_ok=True)
con = db.anlage()
con.execute("INSERT INTO standort (name, art, proxy, proxy_adresse) VALUES ('Extern', 'rand', 1, 'proxy.example.com')")
con.commit()
assert ok("PUT", "/api/cisco/vpn", json={"adresse": "vpn.example.com", "port": 4433})["proxys"] == ["Extern"]
assert json.loads(VPN.read_text())["proxy"] is True and (Path(d) / "push/wg/vpn-port").read_text() == "4433\n"
merk = db.get("module", {})
db.put("module", {**merk, "container_an": []})
if "cisco-vpn" in __import__("modul").aus(db):
    assert app.config["CISCO_VPN_RAND"]() == {}
db.put("module", merk)

# Gemeinsame Adresse zweier Server: Das Telefon nennt sie als Server, der Dienst bekommt sie für den Weg im Tunnel
db.put("gemeinsame-adresse", {"ip": "192.168.10.50"})
ok("PUT", "/api/cisco/vpn", json={"adresse": "vpn.example.com", "port": 4433})              # sonst der Abgleich alle 60 s
x = ET.fromstring(datei.read_text())
assert x.findtext(".//processNodeName") == "192.168.10.50" and json.loads(VPN.read_text())["adresse"] == "192.168.10.50"
assert "192.168.10.50" not in (CD / "SEPAABBCC000002.cnf.xml").read_text()           # ohne VPN weiter beide Server
db.put("gemeinsame-adresse", {})
app.config["CISCO_DATEIEN_NEU"]()
assert z["kennwort"] not in json.dumps(db.get("cisco-vpn", {})) and z["kennwort"] not in json.dumps(ok("GET", "/api/cisco/vpn"))
cert = v["cert"]
ok("PUT", "/api/cisco/vpn", json={"adresse": "neu.example.com", "port": 5000})               # Zertifikat und Zugang bleiben
v = json.loads(VPN.read_text())
assert v["cert"] == cert and v["port"] == 5000 and len(v["benutzer"]) == 1

ok("PUT", "/api/cisco/mac/Cisco21", json={"mac": "AABBCC000009", "typ": "8845"})              # getauschtes Telefon: kein Zugang
ok("PUT", "/api/cisco/vpn", json={"adresse": "neu.example.com", "port": 5000})
assert json.loads(VPN.read_text())["benutzer"] == [] and "vpnGroup" not in (CD / "SEPAABBCC000009.cnf.xml").read_text()
ok("PUT", "/api/cisco/vpn/Cisco21", json={"an": True})
ok("PUT", "/api/cisco/vpn/Cisco21", json={"an": False})
assert json.loads(VPN.read_text())["benutzer"] == [] and "vpnGroup" not in (CD / "SEPAABBCC000009.cnf.xml").read_text()
print("alle Prüfungen bestanden")
