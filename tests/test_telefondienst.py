"""Telefondienste: Absenderprüfung, Gateway des Containers, Zuordnung Adresse -> Gerät (telefondienst.py)"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import telefondienst as t
import traefik_dyn
import umgebung
import zugriff

with tempfile.NamedTemporaryFile("w", suffix=".route") as f:
    f.write("Iface\tDestination\tGateway\tFlags\neth0\t00000000\t80001EAC\t0003\neth0\t00001EAC\t00000000\t0001\n")
    f.flush()
    assert traefik_dyn.route_gateways(f.name) == {"172.30.0.128"}
assert traefik_dyn.route_gateways("/gibt/es/nicht") == set()

# Gateway .128 (ip_range) gilt nie als Verwaltung, ein fremdes Gateway ändert nichts
import ipaddress
import json
echt = traefik_dyn.route_gateways
traefik_dyn.route_gateways = lambda: {"172.30.0.128", "10.9.9.1"}
os.environ.update(TRAEFIK_IP="172.30.0.14", HOST_IP="192.168.20.111")
os.environ.pop("VERWALTUNG_NETZE", None)
assert zugriff.oeffentlich("172.30.0.128") and zugriff.oeffentlich("172.30.0.1")
assert not zugriff.oeffentlich("172.30.0.129") and not zugriff.oeffentlich("192.168.20.111") and not zugriff.oeffentlich("10.9.9.1")
assert not umgebung.verwaltung("172.30.0.128", "", "192.168.20.111", zugriff._gateways())
liste = json.loads(traefik_dyn.erzeugen("172.30.0", traefik_dyn.verwaltung_netze(), False, False))["http"]["middlewares"]["telrise-lan"]["ipAllowList"]["sourceRange"]
drin = lambda ip: any(ipaddress.ip_address(ip) in ipaddress.ip_network(n) for n in liste)
assert not drin("172.30.0.128") and not drin("172.30.0.1") and drin("172.30.0.129") and drin("192.168.10.5")
traefik_dyn.route_gateways = echt


def app(environ, start):
    start("200 OK", [])
    return [environ["REMOTE_ADDR"].encode()]


def ruf(**e):
    aus = []
    body = t.NurTelefone(app, {"172.30.0.128"})(e, lambda s, h: aus.append(s))
    return aus[0][:3], b"".join(body)


gut = {"PATH_INFO": "/ipphone/dir", "REMOTE_ADDR": "172.30.0.128", "HTTP_X_TELRISE_TELEFON": "192.0.2.7"}
assert ruf(**gut) == ("200", b"192.0.2.7")
assert ruf(**{**gut, "REMOTE_ADDR": "172.30.0.14"})[0] == "403"
assert ruf(**{**gut, "HTTP_X_TELRISE_TELEFON": "x"})[0] == "403"
assert ruf(**{**gut, "PATH_INFO": "/api/anlage"})[0] == "404"
assert t.geraet_zu("192.0.2.7", {"A": "st2/192.0.2.7:5060", "B": "192.0.2.7:5060"}, {"A", "B"}) == "B"
assert t.geraet_zu("192.0.2.7", {"schreibtisch": "192.0.2.7:5060"}, {"Schreibtisch"}) == "Schreibtisch"   # adr führt Namen klein
print("ok")
