"""Dynamische Traefik-Datei (traefik_dyn.py).
Start: tests/run.sh test_traefik_dyn"""
import json, os, sys, tempfile
from pathlib import Path
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import traefik_dyn as t

NETZE = ["10.0.0.0/8", "192.168.0.0/16"]


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


def doc(**kw):
    a = dict(netz="172.31.0", verwaltung_netze=NETZE, extern=False, zertifikat=False)
    a.update(kw)
    return json.loads(t.erzeugen(**a))


# ohne Zertifikat
d = doc()
h = d["http"]
check("tls" not in d, "ohne Zertifikat keine tls.certificates")
check(h["services"]["telrise"]["loadBalancer"]["servers"][0]["url"] == "http://172.31.0.11:8080", "Dienst telrise")
check(h["services"]["telrise-acme"]["loadBalancer"]["servers"][0]["url"] == "http://172.31.0.11:8089", "Dienst telrise-acme")
check(h["routers"]["telrise-app"]["priority"] == 100 and "/client/v1/" in h["routers"]["telrise-app"]["rule"], "Router telrise-app")
check(h["routers"]["telrise-acme"]["priority"] == 200 and h["routers"]["telrise-acme"]["entryPoints"] == ["web"], "Router telrise-acme nur web")
check(h["routers"]["telrise"]["entryPoints"] == ["web"] and h["routers"]["telrise-tls"]["entryPoints"] == ["websecure"],
      "HTTP wird bedient, HTTPS mit eigenem Zertifikat")
check(h["routers"]["telrise-tls"]["tls"] == {}, "websecure mit tls")
check("tls" not in h["routers"]["telrise"], "web ohne tls")
check(not any("redirectScheme" in m for m in h["middlewares"].values()), "keine Umleitung auf HTTPS")
check("stsSeconds" not in h["middlewares"]["telrise-kopf"]["headers"], "kein stsSeconds")
check(h["middlewares"]["telrise-rate"]["rateLimit"] == {"average": 10, "burst": 40}, "Ratenbegrenzung")
check(h["middlewares"]["telrise-rate-web"]["rateLimit"] == {"average": 50, "burst": 200}, "Verwaltung: großzügigere Ratenbegrenzung")
check(h["routers"]["telrise-app"]["middlewares"][0] == "telrise-rate", "App-Schnittstelle: strenge Ratenbegrenzung")
check(h["middlewares"]["telrise-lan"]["ipAllowList"]["sourceRange"] == NETZE, "erlaubte Netze")
check(h["routers"]["telrise"]["middlewares"] == ["telrise-lan", "telrise-rate-web", "telrise-kopf"], "Verwaltung nur aus LAN, mit Ratenbegrenzung")
check(h["routers"]["telrise-tls"]["middlewares"] == ["telrise-lan", "telrise-rate-web", "telrise-kopf"], "HTTPS ebenso")
check("telrise-lan" not in h["routers"]["telrise-app"]["middlewares"], "telrise-app von überall")
wr = h["routers"]["telrise-webinar-tls"]
ws = h["routers"]["telrise-webinar-seite-tls"]
check(ws["middlewares"] == ["telrise-rate-web", "telrise-kopf"] and ws["service"] == "telrise"
      and h["routers"]["telrise-app-tls"]["priority"] < ws["priority"] < wr["priority"], "Webinar-Seite: großzügigere Ratenbegrenzung")
check(wr["priority"] > h["routers"]["telrise-app-tls"]["priority"] and wr["rule"] == "Path(`/client/v1/webinar/ws`)" and wr["middlewares"] == ["telrise-rate-web"]
      and h["services"][wr["service"]]["loadBalancer"]["servers"] == [{"url": "http://172.31.0.16:8098"}], "Webinar-WebSocket von überall zur Videobrücke")

# mit Zertifikat
PEM = ("-----BEGIN CERTIFICATE-----\nAAA\n-----END CERTIFICATE-----\n", "-----BEGIN PRIVATE KEY-----\nBBB\n-----END PRIVATE KEY-----\n")
d = doc(zertifikat=PEM)
h = d["http"]
check(d["tls"]["certificates"] == [{"certFile": PEM[0], "keyFile": PEM[1]}], "Zertifikat als Inhalt, nicht als Pfad")
check(d["tls"]["stores"]["default"]["defaultCertificate"] == {"certFile": PEM[0], "keyFile": PEM[1]}, "Zertifikat auch ohne Servernamen (SNI)")
check("telrise" not in h["routers"] and "telrise-app" not in h["routers"], "web bedient nichts außer ACME und Umleitung")
u = h["routers"]["telrise-umleitung"]
check(u["entryPoints"] == ["web"] and u["priority"] < h["routers"]["telrise-acme"]["priority"], "Umleitung hinter ACME")
check(h["middlewares"]["telrise-https"]["redirectScheme"]["scheme"] == "https", "Umleitung auf https")
check(h["middlewares"]["telrise-kopf"]["headers"]["stsSeconds"] == 31536000, "stsSeconds mit Zertifikat")
check(h["middlewares"]["telrise-kopf"]["headers"]["frameDeny"] is True, "Kopfzeilen")

# Verwaltung von außen
d = doc(extern=True)
h = d["http"]
check(h["routers"]["telrise-tls"]["middlewares"] == ["telrise-rate-web", "telrise-kopf"], "extern: HTTPS ohne Liste, mit Ratenbegrenzung")
check(h["routers"]["telrise"]["middlewares"] == ["telrise-lan", "telrise-rate-web", "telrise-kopf"],
      "extern: HTTP (Port 80) behält die Liste (nie Passwörter unverschlüsselt aus dem Internet)")
check(h["routers"]["telrise-app"] == doc()["http"]["routers"]["telrise-app"], "extern: telrise-app unverändert")
check(h["routers"]["telrise-anmeldung-tls"]["middlewares"] == ["telrise-rate", "telrise-kopf"]
      and h["routers"]["telrise-anmeldung"]["middlewares"] == ["telrise-lan", "telrise-rate", "telrise-kopf"],
      "extern: Anmeldung über HTTPS offen, über HTTP nur aus den Netzen, beide mit strenger Ratenbegrenzung")

# Anmeldung (/auth/): eigener Router vor telrise mit der strengen Ratenbegrenzung
h = doc()["http"]
a = h["routers"]["telrise-anmeldung-tls"]
check(a["rule"] == "PathPrefix(`/auth/`)" and h["routers"]["telrise-tls"]["priority"] < a["priority"]
      < h["routers"]["telrise-app-tls"]["priority"] and a["entryPoints"] == ["websecure"] and a["tls"] == {}
      and a["service"] == "telrise", "Router telrise-anmeldung: /auth/, Priorität zwischen telrise und telrise-app")
check(a["middlewares"] == ["telrise-lan", "telrise-rate", "telrise-kopf"] and h["routers"]["telrise-anmeldung"]["entryPoints"] == ["web"],
      "telrise-anmeldung: wie telrise, aber telrise-rate statt telrise-rate-web; auch auf web")
h = doc(zertifikat=("a", "b"))["http"]
check("telrise-anmeldung" not in h["routers"] and "telrise-anmeldung-tls" in h["routers"], "mit Zertifikat: Anmeldung nur über HTTPS")

# Gateway-Adresse des Docker-Netzes (docker-proxy, z. B. IPv6-Clients) nie in der Liste
import ipaddress
d = doc(verwaltung_netze=["172.16.0.0/12", "192.168.0.0/16"])
liste = [ipaddress.ip_network(n) for n in d["http"]["middlewares"]["telrise-lan"]["ipAllowList"]["sourceRange"]]
drin = lambda ip: any(ipaddress.ip_address(ip) in n for n in liste)
check(not drin("172.31.0.1"), "Gateway 172.31.0.1 ausgeschlossen")
check(drin("172.31.0.2") and drin("172.31.0.0") and drin("172.16.0.1") and drin("172.31.255.255") and drin("192.168.10.5"),
      "übrige Adressen der Netze bleiben erlaubt")
check(doc()["http"]["middlewares"]["telrise-lan"]["ipAllowList"]["sourceRange"] == NETZE, "Netz ohne Gateway: Liste unverändert")
try:
    t.erzeugen("172.31.0", ["172.31.0.1/32"], False, False); check(False, "nur das Gateway")
except ValueError:
    check(True, "nur das Gateway als Netz: ValueError statt leerer Liste")

# HOST_IP zählt immer als Verwaltungsnetz (VPS mit öffentlicher Adresse, SSH-Tunnel)
os.environ.pop("VERWALTUNG_NETZE", None)
os.environ.pop("HOST_IP", None)
check(t.host_netz() is None and t.verwaltung_netze() == t.netze_aus_env(), "ohne HOST_IP: nur die Netze")
for kaputt in ("", "abc", "1.2.3"):
    os.environ["HOST_IP"] = kaputt
    check(t.host_netz() is None, f"HOST_IP {kaputt!r}: kein Netz")
os.environ["HOST_IP"] = "203.0.113.7"
check(t.host_netz() == "203.0.113.7/32" and t.verwaltung_netze() == t.netze_aus_env() + ["203.0.113.7/32"],
      "öffentliche HOST_IP: /32 dazu")
os.environ["VERWALTUNG_NETZE"] = "10.0.0.0/8"
check(t.verwaltung_netze() == ["10.0.0.0/8", "203.0.113.7/32"], "auch mit eigener VERWALTUNG_NETZE")
os.environ["VERWALTUNG_NETZE"] = "10.0.0.0/8,203.0.113.7/32"
check(t.verwaltung_netze() == ["10.0.0.0/8", "203.0.113.7/32"], "schon enthalten: nicht doppelt")
os.environ.pop("VERWALTUNG_NETZE")
os.environ.pop("HOST_IP")

# Netze
for schlecht in (["gibtsnicht"], ["10.0.0.0/33"], []):
    try:
        t.erzeugen("172.31.0", schlecht, False, False)
        check(False, f"ungültig {schlecht}")
    except ValueError:
        check(True, f"ungültiges Netz {schlecht} -> ValueError")
os.environ.pop("VERWALTUNG_NETZE", None)
check("fc00::/7" in t.netze_aus_env(), "Standardnetze")
for leer in ("", "  ", " , "):
    os.environ["VERWALTUNG_NETZE"] = leer
    check(t.netze_aus_env() == t.STANDARD_NETZE.split(","), f"VERWALTUNG_NETZE={leer!r}: Standardnetze")
os.environ["VERWALTUNG_NETZE"] = "10.1.2.3/8, 192.168.10.0/24"
check(t.netze_aus_env() == ["10.1.2.3/8", "192.168.10.0/24"], "VERWALTUNG_NETZE aus Umgebung")
os.environ["VERWALTUNG_NETZE"] = "10.0.0.0/8,mist"
try:
    t.netze_aus_env(); check(False, "Umgebung ungültig")
except ValueError:
    check(True, "ungültige Umgebung -> ValueError")

# Schreiben
dd = tempfile.mkdtemp()
ziel = os.path.join(dd, "dyn", "telrise.yml")
kw = dict(netz="172.31.0", verwaltung_netze=NETZE, extern=False, zertifikat=False)
check(t.schreiben(ziel, **kw) is True, "erstes Schreiben: geändert")
check(t.schreiben(ziel, **kw) is False, "zweites Schreiben mit gleichen Werten: False")
check(os.listdir(os.path.dirname(ziel)) == ["telrise.yml"], "keine Reste der atomaren Datei")
check(t.schreiben(ziel, **dict(kw, zertifikat=PEM)) is True, "andere Werte: geändert")
check(oct(os.stat(ziel).st_mode)[-3:] == "600", "Datei nur für den Eigentümer lesbar (enthält den Schlüssel)")
PEM2 = (PEM[0].replace("AAA", "CCC"), PEM[1])
check(t.schreiben(ziel, **dict(kw, zertifikat=PEM2)) is True, "erneuertes Zertifikat: Text ändert sich, wird geschrieben")
check(t.schreiben(ziel, **dict(kw, zertifikat=PEM2)) is False, "gleiches Zertifikat: nicht erneut")
check(json.load(open(ziel))["tls"]["certificates"], "Datei enthält Zertifikat")
check(t.erzeugen(**kw) == t.erzeugen(**kw), "deterministisch")

# aktualisieren (Start von telrise in der Installation)
import db
cfg = tempfile.mkdtemp(); wurzel = Path(tempfile.mkdtemp()); daten = Path(tempfile.mkdtemp())
os.environ.pop("VERWALTUNG_NETZE", None); os.environ.pop("TRAEFIK_IP", None)
check(t.aktualisieren(cfg, wurzel, daten) is None and not (wurzel / "dyn").exists(), "ohne TRAEFIK_IP: nichts geschrieben")
os.environ["TRAEFIK_IP"] = "172.31.7.14"
check(t.aktualisieren(cfg, wurzel / "gibtsnicht", daten) is None, "ohne Ordner traefik: nichts geschrieben")
check(t.aktualisieren(cfg, wurzel, daten) is True, "Installation: Datei geschrieben")
d = json.loads((wurzel / "dyn" / "telrise.yml").read_text())
check(d["http"]["services"]["telrise"]["loadBalancer"]["servers"][0]["url"] == "http://172.31.7.11:8080", "Netz aus TRAEFIK_IP")
check("tls" not in d and "telrise-lan" in d["http"]["routers"]["telrise-tls"]["middlewares"], "ohne Zertifikat, Verwaltung nur aus Netzen")
check(t.aktualisieren(cfg, wurzel, daten) is False, "unverändert: False")
os.environ["HOST_IP"] = "203.0.113.7"
check(t.aktualisieren(cfg, wurzel, daten) is True and "203.0.113.7/32" in json.loads((wurzel / "dyn" / "telrise.yml").read_text())
      ["http"]["middlewares"]["telrise-lan"]["ipAllowList"]["sourceRange"], "HOST_IP/32 in der Liste von Traefik")
os.environ.pop("HOST_IP")
t.aktualisieren(cfg, wurzel, daten)
check(t.zertifikat_da(daten) is False, "zertifikat_da: ohne tls/")
(daten / "tls").mkdir(); (daten / "tls" / "cert.pem").write_text(PEM[0])
check(t.aktualisieren(cfg, wurzel, daten) is False and t.zertifikat_da(daten) is False, "nur cert.pem ohne key.pem: kein Zertifikat")
(daten / "tls" / "key.pem").write_text(PEM[1])
check(t.zertifikat_da(daten) is True, "zertifikat_da: cert.pem und key.pem")
check(t.aktualisieren(cfg, wurzel, daten) is True and "tls" in json.loads((wurzel / "dyn" / "telrise.yml").read_text()), "mit Zertifikat")
check(json.loads((wurzel / "dyn" / "telrise.yml").read_text())["tls"]["certificates"] == [{"certFile": PEM[0], "keyFile": PEM[1]}]
      and oct((wurzel / "dyn" / "telrise.yml").stat().st_mode)[-3:] == "600", "Inhalt aus den PEM-Dateien, Datei 0600")
(daten / "tls" / "cert.pem").write_text(PEM2[0])
check(t.aktualisieren(cfg, wurzel, daten) is True, "Erneuerung (neue cert.pem): Datei ändert sich")
os.chmod(daten / "tls" / "key.pem", 0)
if os.geteuid() != 0:
    check(t.aktualisieren(cfg, wurzel, daten) is True and "tls" not in json.loads((wurzel / "dyn" / "telrise.yml").read_text()),
          "key.pem nicht lesbar: wie kein Zertifikat")
os.chmod(daten / "tls" / "key.pem", 0o600)
t.aktualisieren(cfg, wurzel, daten)
db.open_db(cfg).put("zugriff", {"extern": True})
check(t.aktualisieren(cfg, wurzel, daten) is True
      and "telrise-lan" not in json.loads((wurzel / "dyn" / "telrise.yml").read_text())["http"]["routers"]["telrise-tls"]["middlewares"],
      "zugriff.extern aus der DB: ohne Netzliste")
os.environ["VERWALTUNG_NETZE"] = "10.0.0.0/8,mist"
vorher = (wurzel / "dyn" / "telrise.yml").read_text()
check(t.aktualisieren(cfg, wurzel, daten) is None and (wurzel / "dyn" / "telrise.yml").read_text() == vorher, "ungültige Netze: Datei bleibt")
# Fix-Runde: Ordner nicht beschreibbar / TRAEFIK_IP kein IPv4: kein Absturz
os.environ.pop("VERWALTUNG_NETZE", None)
ro = Path(tempfile.mkdtemp()); (ro / "dyn").mkdir(); os.chmod(ro / "dyn", 0o500)
if os.geteuid() != 0:
    check(t.aktualisieren(cfg, ro, daten) is None, "nicht beschreibbarer Ordner: None statt Absturz")
else:
    import unittest.mock as m
    with m.patch.object(t, "schreiben", side_effect=PermissionError("x")):
        check(t.aktualisieren(cfg, ro, daten) is None, "nicht beschreibbarer Ordner: None statt Absturz")
os.chmod(ro / "dyn", 0o700)
for schlecht in ("abc", "172.31.0", "172.31.0.300", "::1"):
    os.environ["TRAEFIK_IP"] = schlecht
    check(t.aktualisieren(cfg, ro, daten) is None and not (ro / "dyn" / "telrise.yml").exists(), f"TRAEFIK_IP {schlecht!r}: nichts geschrieben")
print("alles ok")
