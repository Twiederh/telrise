"""Gemeinsame Einstellungen der Redundanz (zweitserver.py): Umgebung, Module und Zertifikat vom Hauptserver, Agent nachgebaut."""
import os
import sys
import tempfile
import threading
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import modul
import zweitserver as zs


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


class Agent:
    def __init__(self, werte, module):
        self.werte, self.module, self.puts, self.kaputt = dict(werte), list(module), [], False
        self.liste, self.pfade = [{"sha": "c" * 40, "nr": 12}, {"sha": "b" * 40}, {"sha": "a" * 40, "nr": 10}], []

    def aufruf(self, methode, pfad, daten=None, zeitlimit=0):
        if methode == "PUT":
            self.puts.append(dict(daten))
            if not self.kaputt:
                self.werte.update(daten)
            return {"auftrag": "a"}
        if pfad.startswith("/versionen"):
            self.pfade.append(pfad)
            return {"versionen": [dict(v) for v in self.liste]}
        return {"werte": {k: v for k, v in self.werte.items() if k != "SMTP_PASSWORD"}} if pfad == "/umgebung" else \
            {"module": list(self.module), "frei": 50 << 30}


def server(rolle, werte, module):
    ag = Agent(werte, module)
    red = SimpleNamespace(rolle=rolle, gekoppelt=True, partner={"aktiv": True}, anderer_dient=rolle == "zweit", laeuft="", aktionen={},
                          z={"schluessel": "k"}, _agent_frei=lambda: True)
    red.merken = lambda **n: red.z.update(n)
    app = SimpleNamespace(config={"MODUL_SCHALTEN": lambda k, ein: (ag.module.append(k) if ein else ag.module.remove(k))})
    dok, starts = {"domains": [], "env": {}, "email": "", "methode": "dns"}, []
    app.config["ACME"] = {"settings": lambda: dict(dok), "save": lambda s: (dok.clear(), dok.update(s)), "state": {"running": False},
                          "current": lambda: {"names": list(red.zert)} if red.zert else None, "start": lambda *a: starts.append(a)}
    red.zert, red.dok, red.starts = [], dok, starts
    return zs.Zweitserver(app, SimpleNamespace(redundanz=red, lock=threading.RLock(), db=SimpleNamespace(get=lambda k, d=None: {"gemeinsame-adresse": {"ip": "192.0.2.50", "name": "beide.example.com"}}.get(k, d))), ag)


modul._speicher_frei = lambda: 8000
MAIL = {"SMTP_HOST": "mail.example.com", "SMTP_PORT": "587", "SMTP_USER": "u", "SMTP_FROM": ""}
h = server("haupt", {**MAIL, "PUSH_ZENTRALE_URL": "https://push.example.com", "HOST_IP": "192.168.10.1", "SIP_DOMAIN": "anlage.example.com"}, ["cisco", "sprache"])
z = server("zweit", {"HOST_IP": "192.168.10.2", "SMTP_FROM": "alt", "VERWALTUNG_NETZE": "10.0.0.0/8"}, [])


def liefern(_aktion, zeitlimit=0):
    os.environ.update(VM_SMTP_HOST=h.agent.werte["SMTP_HOST"], VM_SMTP_PASSWORD="geheim")
    a = h.liefern({})
    os.environ["VM_SMTP_PASSWORD"] = z.agent.werte.get("SMTP_PASSWORD", "")
    return a, b""


z.red.rufen = liefern
z.takt()
check(z.agent.puts == [{**MAIL, "SMTP_PASSWORD": "geheim", "SIP_DOMAIN": "anlage.example.com",
                          "PUSH_ZENTRALE_URL": "https://push.example.com"}], f"Umgebung übernommen {z.agent.puts}")
check(z.agent.werte["HOST_IP"] == "192.168.10.2" and z.agent.werte["VERWALTUNG_NETZE"] == "10.0.0.0/8", "Eigenes bleibt")
for _ in range(4):
    z.takt()
check(len(z.agent.puts) == 1 and sorted(z.agent.module) == ["cisco", "sprache"], "danach die Module, eines je Takt")
h.agent.werte["PUSH_ZENTRALE_URL"] = ""
z.takt()
check(z.agent.puts[-1] == {"PUSH_ZENTRALE_URL": ""}, "am Hauptserver geleert: auch hier")

# hier von Hand geschaltet
z.agent.module.remove("cisco")
z.eigenes_modul("cisco", False)
z.takt()
check("cisco" not in z.agent.module, "von Hand ausgeschaltet bleibt aus")
z.eigenes_modul("cisco", True)
check(z.red.z["module_eigen"] == {}, "wieder wie am Hauptserver")
z.takt()
modul._speicher_frei = lambda: 100
h.agent.module.append("abschrift")
z.takt()
check("abschrift" not in z.agent.module and "Abschrift" in z.anzeige()["fehler"][0], f"zu wenig Speicher {z.anzeige()}")
h.agent.module.remove("abschrift")

# nachträglich am Hauptserver eingeschaltet: Anzeige nennt es, auch solange der Zweitserver aktiv ist und noch wartet
modul._speicher_frei = lambda: 8000
z.takt()
h.agent.module += ["aufzeichnung", "ki"]
z.red.anderer_dient = False
check(z.takt() is False and z.anzeige()["module_offen"] == [modul.MODULE[k]["name"] for k in ("aufzeichnung", "ki")], f"steht noch aus {z.anzeige()}")
z.red.anderer_dient = True
check([z.takt(), z.takt(), z.takt()] == [True, True, False] and {"aufzeichnung", "ki"} <= set(z.agent.module), "gleich nacheinander übernommen")
check(z.anzeige()["module_offen"] == [], "nichts mehr offen")
h.agent.module[:] = [k for k in h.agent.module if k not in ("aufzeichnung", "ki")]
check([z.takt(), z.takt(), z.takt()] == [True, True, False] and not {"aufzeichnung", "ki"} & set(z.agent.module), "ausgeschaltet ebenso")

# ein Fehlschlag wird nicht jede Minute wiederholt
z.agent.kaputt, n = True, len(z.agent.puts)
h.agent.werte["VM_WHISPER_MODEL"] = "tiny"
for _ in range(3):
    z.takt()
check(len(z.agent.puts) == n + 1 and any("Hauptservers" in f for f in z.anzeige()["fehler"]), "Fehlschlag: nur ein Versuch, Meldung")
z.agent.kaputt = False
z.agent.werte["VM_WHISPER_MODEL"] = "tiny"

# Zertifikat: erst mit eingetragenem Namen, dann einmal ausstellen
z.red.dok.update(domains=["eigener.example.com"])
z.takt()
check(z.anzeige()["zertifikat_offen"] == ["eigener.example.com"] and not z.anzeige()["fehler"], "Name ohne Zertifikat gilt als offen")
z.red.dok["vom_haupt"] = True
z.takt()
check(any("Am Hauptserver fehlen" in f for f in z.anzeige()["fehler"]), "Hauptserver ohne Angaben: Meldung")
z.red.dok.pop("vom_haupt")
z.takt()
check(z.red.dok["domains"] == ["eigener.example.com"] and not z.red.starts and not z.zertifikat_fest(), "ohne Namen bleibt das Zertifikat")
h.red.dok.update(email="a@example.com", env={"T": "x"})
z.takt()
check(z.zertifikat_fest() == "zugang" and z.zugang()["env"] == {"T": "x"} and not z.red.starts, "Zugang vom Hauptserver, Name von hier")
z.red.zert = ["eigener.example.com"]
check(not z.zertifikat_fest(), "eigenes Zertifikat mit eigenem Zugang bleibt")
z.red.dok.update(z.zugang())
h.red.dok["env"] = {"T": "y"}
z.takt()
check(z.red.dok["env"] == {"T": "y"} and z.red.dok["domains"] == ["eigener.example.com"], "neue Zugangsdaten kommen nach")
z.red.zert = []
h.red.dok.update(zweit=["telefon2.example.com"], domains=["telefon1.example.com"], email="a@example.com", env={"T": "x"})
z.takt()
z.takt()
check(z.red.dok["domains"] == ["telefon2.example.com"] and z.red.dok["env"] == {"T": "x"} and "zweit" not in z.red.dok, "Angaben übernommen")
check(len(z.red.starts) == 1 and z.zertifikat_fest(), "einmal ausgestellt")
z.red.zert = ["telefon2.example.com"]
h.red.dok["domains"] = ["telefon1.example.com", "example.com", "*.example.net"]
z.takt()
check(z.red.dok["domains"] == ["telefon2.example.com", "example.com"] and len(z.red.starts) == 2, "Domain des Hauptservers kommt dazu, neu ausgestellt")
z.takt()
check(z.red.dok["domains"] == ["telefon2.example.com", "example.com"] and len(z.red.starts) == 2, "nur einmal")
check(zs.gemeinsame_domains(["telefon1.ddns.net"]) == [] == zs.gemeinsame_domains(["example.com"]), "ohne Servernamen darin nichts Gemeinsames")
h.red.dok["domains"], z.red.starts[1:] = ["telefon1.example.com"], []
z.red.zert = ["telefon2.example.com", "example.com"]
z.takt()
check(len(z.red.starts) == 1 and not z.anzeige()["fehler"] and not z.anzeige()["zertifikat_offen"], "Zertifikat da")
h.red.dok["domains"] = ["telefon1.example.com", "beide.example.com"]
z.takt()
check(z.red.dok["domains"][-1] == "beide.example.com" and len(z.red.starts) == 2, "Name der gemeinsamen Adresse kommt ins Zertifikat des Zweitservers")

# Welcher Server hat die neuere Version?
def fragen(hier, dort):
    z.versionen(hier * 40, dort * 40)
    with z._holt:                              # die Liste kommt in einem Faden
        pass
    return z.versionen(hier * 40, dort * 40)


check(fragen("a", "c") == {"neuer": "dort", "aktuell": True, "hier": "Build 10", "dort": "Build 12"}, "der andere ist aktuell")
check(fragen("b", "a") == {"neuer": "hier", "aktuell": False, "hier": "bbbbbbb", "dort": "Build 10"}, "neuer, aber nicht aktuell; ohne Nummer der Commit")
z.agent.liste.insert(0, {"sha": "d" * 40, "nr": 13})
check(z.versionen("c" * 40, "d" * 40)["neuer"] == "", "unbekannte Version: erst nachfragen, nicht raten")
z._versionen = (z._versionen[0] - 61, z._versionen[1])
check(fragen("c", "d")["neuer"] == "dort" and z.agent.pfade[-1].endswith("frisch=1"), "frische Liste kennt sie")
z._versionen = (z._versionen[0] - 61, z._versionen[1])
check(fragen("d", "0")["neuer"] == "hier", "auch frisch nicht dabei: älter als die Liste")

# aktiv: nichts übernehmen; Hauptserver weg: hier selbst einstellbar
z.red.anderer_dient, n = False, len(z.agent.puts)
h.agent.werte["SMTP_PORT"] = "465"
z.takt()
check(len(z.agent.puts) == n and z.folgt(), "nur in Bereitschaft")
z.red.partner = {}
check(not z.folgt(), "ohne Hauptserver nicht gesperrt")
try:
    z.liefern({})
    check(False, "Zweitserver liefert nichts")
except Exception as e:  # noqa: BLE001
    check("Hauptserver" in str(e), "Zweitserver liefert nichts")

# --- Proxys: Tunnelschlüssel, Name und Zertifikat des Hauptservers ---
import base64
import json
import time
import sqlite3
import standort_proxy as sp
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
import datetime
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec


def zert(tage):
    k, n = ec.generate_private_key(ec.SECP256R1()), x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "haupt.example.com")])
    jetzt = datetime.datetime.now(datetime.timezone.utc)
    c = x509.CertificateBuilder().subject_name(n).issuer_name(n).public_key(k.public_key()).serial_number(1).not_valid_before(
        jetzt - datetime.timedelta(days=99)).not_valid_after(jetzt + datetime.timedelta(days=tage)).sign(k, hashes.SHA256())
    return c.public_bytes(serialization.Encoding.PEM).decode(), k.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()


hd, zd = Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp())
(hd / "wg").mkdir(), (hd / "tls").mkdir()
wgk = X25519PrivateKey.generate()
(hd / "wg" / "private.key").write_text(base64.b64encode(wgk.private_bytes_raw()).decode() + "\n")
c, k = zert(30)
(hd / "tls" / "cert.pem").write_text(c), (hd / "tls" / "key.pem").write_text(k)
os.environ.update(SIP_GW_NAME="haupt.example.com", SIP_PUBLIC_DOMAIN="haupt.test")
check(sp.haupt_geben(hd, False) == {}, "ohne Standorte kein Schlüssel")
paket = json.loads(json.dumps(sp.haupt_geben(hd, True)))
check(sp.haupt_name(zd) is None and not sp.haupt_bereit(zd), "Zweitserver noch ohne Paket")
check(sp.haupt_nehmen(zd, paket) and not sp.haupt_nehmen(zd, paket), "abgelegt, danach unverändert")
check((zd / "wg" / "haupt.key").stat().st_mode & 0o777 == 0o600 and (zd / "haupt-tls.json").stat().st_mode & 0o777 == 0o600, "nur für telrise lesbar")
check(not sp.haupt_nehmen(zd, {"wg": "kaputt\nPeer"}) and sp.haupt_nehmen(zd, {}) is False, "ungültiger Schlüssel wird nicht abgelegt")
check(not sp.haupt_bereit(zd), "Dienst wg läuft noch nicht")
(zd / "wg" / "zentrale.pub").write_text(base64.b64encode(wgk.public_key().public_bytes_raw()).decode() + "\n")
(zd / "wg" / "status.json").write_text(json.dumps({"zeit": int(time.time()), "peers": {}}))
check(sp.haupt_bereit(zd), "Dienst wg läuft mit dem Schlüssel des Hauptservers")
os.environ.update(SIP_GW_NAME="zweit.example.com", SIP_PUBLIC_DOMAIN="zweit.test")
rand = {"tls": {"cert": "z", "key": "z"}, "sip_gw_name": "zweit.example.com", "eigene_domains": ["zweit.test", "weitere.test"]}
sp.rand_wie_haupt(rand, sp.haupt_name(zd))
check(rand == {"tls": {"cert": c, "key": k}, "sip_gw_name": "haupt.example.com", "eigene_domains": ["haupt.test", "weitere.test"]}, "Proxy sieht Name und Zertifikat des Hauptservers")
c2, k2 = zert(-1)
sp.haupt_nehmen(zd, {**paket, "cert": c2, "key": k2})
check(sp.haupt_name(zd) is None, "abgelaufenes Zertifikat gilt nicht")

db = sqlite3.connect(":memory:")
db.row_factory = sqlite3.Row
db.execute("CREATE TABLE standort (id, name, art, proxy, wg_ip, wg_pub, proxy_adresse, kopplung_bis, kopplung_pub)")
db.execute("CREATE TABLE leitung (id, standort)")
pub = base64.b64encode(bytes(range(32))).decode()
db.execute("INSERT INTO standort VALUES (3, 'P', 'rand', 1, '10.99.0.2', ?, 'proxy.example.com', NULL, NULL)", (pub,))
sp.dateien_schreiben(db, zd, True)
check((zd / "wg" / "peers.conf").read_text() == "" and "3 10.99.0.2" in (zd / "standorte").read_text(), "in Bereitschaft: kein Tunnel, Kamailio kennt den Proxy trotzdem")
sp.dateien_schreiben(db, zd, False)
check("Endpoint = proxy.example.com:51820" in (zd / "wg" / "peers.conf").read_text(), "aktiv: Tunnel zum Proxy")
print("test_zweitserver: Proxys ok")
