"""Domain und Servername (servername.py): Prüfung, Ablage, Name oder IP-Adresse für Telefone, Assistent"""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
for k in ("SIP_GW_NAME", "SIP_PUBLIC_DOMAIN", "AGENT_URL"):
    os.environ.pop(k, None)
import acme
import cisco_geraete
import redundanz
import servername as sn
from db import open_db


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


DNS = {"telefon1.example.de": ["192.168.10.5"], "telefon2.example.de": ["192.168.10.6"], "fremd.example.de": ["8.8.8.8"]}
acme.aufloesen = lambda n, z=4.0: (DNS.get(n, []), [])

check(sn.pruefen("Telefon1", "example.de") == ("telefon1.example.de", "example.de"), "Name ohne Punkt gehört zur Domain")
check(sn.pruefen("telefon1.example.de", "") == ("telefon1.example.de", "example.de"), "Domain aus dem Namen")
check(sn.pruefen("ich.duckdns.org", "") == ("ich.duckdns.org", "ich.duckdns.org"), "DynDNS: ganzer Name")
for n, d in (("192.168.10.5", "example.de"), ("telefon1.example.de", "192.168.10.5"), ("", "example.de"), ("a.example.de", "a.example.de"), ("*.example.de", "example.de")):
    try:
        sn.pruefen(n, d)
        check(False, f"{n} / {d}")
    except sn.NameFehler:
        check(True, f"abgelehnt: {n!r} / {d!r}")

db = open_db(Path(tempfile.mkdtemp()))
check(sn.adresse(db, "192.168.10.5") == "192.168.10.5", "ohne Domain wie bisher die IP-Adresse")
db.put("telrise-acme", {"domains": ["alt.example.de", "example.de"], "email": "x@example.de"})
sn.speichern(db, "telefon1.example.de", "example.de")
check(db.get("telrise-acme", {}) == {"domains": ["telefon1.example.de", "example.de"], "email": "x@example.de"}, "Name ersetzt den alten, der Rest bleibt")
check(sn.adresse(db, "192.168.10.5") == "telefon1.example.de", "Name zeigt hierher")
check(sn.adresse(db, "192.168.10.6", "telefon2.example.de") == "telefon2.example.de", "Name des anderen Servers")
check(sn.adresse(db, "192.168.10.6", "") == "192.168.10.6" and sn.adresse(db, "192.168.10.6", "fremd.example.de") == "192.168.10.6", "kein oder falscher Name: IP-Adresse")
DNS.clear()
sn._stand = {k: (-1e9, g) for k, (_z, g) in sn._stand.items()}
check(sn.adresse(db, "192.168.10.5") == "telefon1.example.de", "DNS antwortet nicht: letzte Antwort gilt")

DNS["telefon1.example.de"] = ["192.168.10.5"]
check(redundanz.adresse_pruefen("telefon1.example.de:8080") == "192.168.10.5:8080" and redundanz.adresse_pruefen("192.168.10.5") == "192.168.10.5:8080", "Koppeln mit Namen")
try:
    redundanz.adresse_pruefen("weg.example.de")
    check(False, "unbekannter Name")
except redundanz.RedundanzFehler as e:
    check("DNS" in str(e), "unbekannter Name abgelehnt")

g = {"T1": {"number": "21", "password": "x", "cisco": {"modell": "8845", "mac": "00AABB112233", "sicher": s}} for s in (False,)}
u = {"host": "telefon1.example.de", "host2": "telefon2.example.de", "ip": ["192.168.10.5", "192.168.10.6"], "firmware": {}, "itl": lambda *a: b""}
t = cisco_geraete.dateien(g, lambda n: n, u)[0]["text"] if hasattr(cisco_geraete, "dateien") else ""
check("<processNodeName>telefon1.example.de<" in t and "<processNodeName>telefon2.example.de<" in t and "192.168.10" not in t, "Telefondatei nennt nur Namen")
g["T1"]["cisco"]["sicher"] = True
t = cisco_geraete.dateien(g, lambda n: n, u)[0]["text"]
check("<processNodeName>192.168.10.5<" in t and "<processNodeName>192.168.10.6<" in t, "verschlüsselt: weiter die IP-Adressen")
print("alles ok")
