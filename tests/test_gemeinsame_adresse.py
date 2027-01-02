"""Gemeinsame Adresse zweier Server: Prüfung, Datei für Kamailio, Name im Zertifikat, Cisco-Telefone über VPN, Windows-App"""
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "kamailio")]
import adresse_tragen as at
import gemeinsame_adresse as g
from db import open_db


def check(ok, was):
    print(("ok      " if ok else "FEHLER  ") + was)
    if not ok:
        sys.exit(1)


SERVER, NAMEN = ["192.168.1.11", "192.168.1.12"], ["telefon1.example.de", "telefon2.example.de", ""]
check(g.pruefen({"ip": " 192.168.1.50 ", "name": "Telrise.Example.de."}, SERVER, NAMEN) == {"ip": "192.168.1.50", "name": "telrise.example.de"}, "Adresse und Name")
check(g.pruefen({"ip": "", "name": "x"}, SERVER, NAMEN) == {}, "leer = aus")
for ip, name in (("192.168.1.11", ""), ("192.168.1", ""), ("127.0.0.1", ""), ("224.0.0.1", ""), ("192.168.1.50; reboot", ""), ("192.168.1.50", "telefon2.example.de"),
                 ("192.168.1.50", "*.example.de"), ("192.168.1.50", "a b"), ("fd00::1", "")):
    try:
        g.pruefen({"ip": ip, "name": name}, SERVER, NAMEN)
        check(False, f"angenommen: {ip} {name}")
    except g.AdresseFehler:
        pass
check(True, "Ungültiges abgelehnt")

tmp = Path(tempfile.mkdtemp())
db, datei = open_db(tmp), tmp / "gemeinsam"
g.melden(db, datei, True)
check(not datei.exists() and g.ip(db) == g.name(db) == "", "ab Werk aus")
db.put(g.DOKUMENT, {"ip": "192.168.1.50", "name": "telrise.example.de"})
at.DATEI = datei
g.melden(db, datei, True)
ziel = at.soll()
check(ziel[:2] == ("192.168.1.50", 8080) and at.IP.fullmatch(ziel[2]), "aktiver Server trägt sie")
os.utime(datei, (time.time() - 80,) * 2)
check(at.soll() == (), "telrise schweigt: abgeben, bevor der andere nach 90 s übernimmt")
g.melden(db, datei, False)
check(at.soll() == (), "in Bereitschaft nicht")
for kaputt in ("", "192.168.1.50 1", "1.2.3.400 1 80 1.2.3.4", "1.2.3.4 1 x 1.2.3.4", "1.2.3.4. 1 80 1.2.3.4"):
    datei.write_text(kaputt)
    check(at.soll() == (), f"kaputte Datei {kaputt!r}")
db.put(g.DOKUMENT, {})
g.melden(db, datei, True)
check(not datei.exists(), "ausgeschaltet: Datei weg")

dns = {"methode": "dns", "domains": ["telefon1.example.de", "alt.example.de"]}
check(g.zertifikat_namen(dns, "alt.example.de", "neu.example.de")["domains"] == ["telefon1.example.de", "neu.example.de"], "Name getauscht")
check(g.zertifikat_namen(dns, "", "alt.example.de")["domains"] == dns["domains"], "schon da")
check(g.zertifikat_namen({"domains": ["*.example.de"]}, "", "neu.example.de")["domains"] == ["*.example.de"], "Platzhalter reicht")
check(g.zertifikat_namen({**dns, "methode": "http"}, "", "neu.example.de")["domains"] == dns["domains"], "nicht mit der Prüfung über HTTP")
check(g.zertifikat_namen({}, "", "neu.example.de")["domains"] == [], "ohne Zertifikat nichts")

os.environ["HOST_IP"] = "192.168.1.11"
import importlib.util
sp = importlib.util.spec_from_file_location("vpn_dienst", ROOT / "kamailio" / "cisco_vpn.py")
vpn = importlib.util.module_from_spec(sp)
sp.loader.exec_module(vpn)
basis = {"port": 4433, "netz": "10.96.0"}
check("route = 192.168.1.50/255.255.255.255" in vpn.konfig({**basis, "adresse": "192.168.1.50"}), "VPN: Weg zur gemeinsamen Adresse")
check(vpn.konfig(basis).count("route =") == 1, "VPN ohne gemeinsame Adresse unverändert")
print("test_gemeinsame_adresse: ok")
