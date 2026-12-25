"""Cisco-Telefone am Standort-Proxy: Zentrale (cisco_standort.py) und Dienst am Standort (cisco_spiegel.py) zusammen.
Start: tests/run.sh test_cisco_standort"""
import base64, http.client, json, os, sys, tempfile, threading, time
from pathlib import Path
d = tempfile.mkdtemp()
os.environ.update(ANLAGE="asterisk", TELRISE_ANMELDUNG="offen", TELRISE_DEMO="", VM_CONFIG_DIR=d + "/cfg", PHONEAPP_DATA_DIR=d + "/push",
                  VM_SPOOL_DIR=d + "/spool", VM_HOST_IP="192.168.10.110", SIP_DOMAIN="anlage.test", VM_AMI_SECRET="probe",
                  SIP_GW_NAME="", CISCO_DIR=d + "/cisco", TZ="Europe/Berlin", TELRISE_PHONE_PORT="0")
os.environ.pop("CME_HOST", None)
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import anlage_asterisk
import cisco_spiegel
import cisco_web
import standort_proxy
import telrise
from werkzeug.serving import make_server

cisco_web.ASYNC = False


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


class Ami:
    def command(self, cmd):
        return ""


anlage_asterisk.ami_verbindung = lambda: Ami()
anlage_asterisk.Halten.start = lambda self: None
app = telrise.create_app(anlage_asterisk.KeineCme())
c, an = app.test_client(), app.config["ANLAGE"]


def api(methode, url, erwartet=200, **j):
    r = c.open(url, method=methode, json=j or None)
    assert r.status_code == erwartet, (url, r.status_code, r.get_json())
    return r.get_json()


sid = api("PUT", "/api/anlage/standort/neu", name="Aussen", vorwahl="6181", notruf_leitung=None)["id"]
sid2 = api("PUT", "/api/anlage/standort/neu", name="Leer", vorwahl="6182", notruf_leitung=None)["id"]
api("PUT", "/api/anlage/anschluss/21", neu=True, name="Zentrale", standort=1)
api("PUT", "/api/anlage/anschluss/41", neu=True, name="Büro außen", standort=sid)
api("POST", "/api/phoneapp/mobiles", name="Innen1", dn="21", art="telefon", cisco={"modell": "8845", "mac": "02CE00000021"})
api("POST", "/api/phoneapp/mobiles", name="Aussen1", dn="41", art="telefon", cisco={"modell": "8845", "mac": "02CE00000041"})
pub = lambda n: base64.b64encode(bytes([n]) * 32).decode()
wgd = Path(d) / "push" / "wg"
wgd.mkdir(parents=True, exist_ok=True)
(wgd / "zentrale.pub").write_text(pub(9))
k, k2 = (standort_proxy.einrichten(an.db.anlage(), s, pub(n)) for s, n in ((sid, 1), (sid2, 2)))
CD = Path(d) / "cisco"
for n, inhalt in (("sip8845_65.alt.loads", b"x sip8845_65.alt.sbn"), ("sip8845_65.alt.sbn", b"alt" * 9),
                  ("sip8845_65.neu.loads", b"x rom.neu.sbn"), ("rom.neu.sbn", b"neu" * 9), ("Ton.raw", b"ton")):
    (CD / n).write_bytes(inhalt)
dok = an.db.get("cisco", {})
an.db.put("cisco", {**dok, "firmware": {**(dok.get("firmware") or {}), "8845": "sip8845_65.neu"}, "8845": "sip8845_65.neu"})

server = make_server("127.0.0.1", 8091, app, threaded=True)
threading.Thread(target=server.serve_forever, daemon=True).start()


def spiegel(name, token):
    datei = Path(d) / f"{name}.json"
    datei.write_text(json.dumps({"zentrale_wg_ip": "127.0.0.1", "token": token}))
    return cisco_spiegel.Spiegel(Path(d) / name, datei, "192.168.50.2")


s = spiegel("s1", k["token"])
s.takt()
check(s.meldung == "", f"Abgleich ({s.meldung})")
O = s.ordner
text = (O / "SEP02CE00000041.cnf.xml").read_text()
check("<processNodeName>192.168.50.2<" in text and "192.168.10.110" not in text, "Server und Adressen: der Proxy")
check("<sipPort>5060<" in text and "<port>5060<" in text and ">5062<" not in text, "Port des Proxys")
check("priority=\"1\"" not in text, "kein Zweitserver")
check(not (O / "SEP02CE00000021.cnf.xml").exists(), "Telefon der Zentrale nicht am Standort")
(CD / "CSFINNEN.cnf.xml").write_text("Kennwort")
import cisco_standort  # noqa: E402
check("CSFINNEN.cnf.xml" not in {d["name"] for d in cisco_standort.verzeichnis(CD, [text], cisco_standort.Summen())}, "Datei eines Jabber der Zentrale nicht am Standort")
(CD / "CSFINNEN.cnf.xml").unlink()
check("sip8845_65.neu" in text and (O / "rom.neu.sbn").read_bytes() == b"neu" * 9, "Firmware des Telefons da")
check(not (O / "sip8845_65.alt.sbn").exists() and not (O / "sip8845_65.alt.loads").exists(), "unbenutzte Firmware nicht")
check((O / "Ton.raw").exists() and (O / "dialplan.xml").exists() and (O / "SIP_Germany/g3-tones.xml").exists(), "übrige Dateien da")
zentral = (CD / "SEP02CE00000041.cnf.xml").read_text()
check("192.168.10.110" in zentral and "<sipPort>5062<" in zentral, "Datei der Zentrale unverändert")
stand = s.stand
s.takt()
check(s.stand == stand and s.meldung == "", "zweiter Abgleich: gleich")

# Änderung und Löschen kommen an
(CD / "Ton.raw").unlink()
(CD / "Neu.raw").write_bytes(b"n")
s.takt()
check(not (O / "Ton.raw").exists() and (O / "Neu.raw").exists(), "neue Datei da, gelöschte weg")

# Zugriff: nur Tunnel, nur mit Token, nur Dateien aus dem Verzeichnis
kopf = {"Authorization": "Bearer " + k["token"]}
check(c.get("/client/v1/standort/cisco/liste?lan=192.168.50.2", headers=kopf).status_code == 404, "ohne Tunnel 404")
t = lambda pfad, **h: c.get("/client/v1/standort/cisco/" + pfad, base_url="http://127.0.0.1:8091", headers=h or kopf).status_code
check(t("liste?lan=192.168.50.2", Authorization="Bearer falsch") == 401, "falscher Token 401")
check(t("liste?lan=x") == 400, "ohne Adresse 400")
for n in ("SEP02CE00000021.cnf.xml", "../cfg/telrise.db", ".telefondienst", "sip8845_65.alt.sbn"):
    check(t("datei?name=" + n) == 404, f"datei {n}: 404")
s2 = spiegel("s2", k2["token"])
s2.takt()
check(not list(s2.ordner.glob("*.xml")) and not s2.meldung, "Standort ohne Telefone bekommt nichts")

# gesehen: Meldung mit Standort, falscher Standort als Hinweis
dienst = cisco_spiegel.StandortDienst(O, "127.0.0.1", 0, 0, abgeben=False)
dienst.typ_fragen = lambda *a, **kw: ("", "")
dienst.start()


def holen(pfad):
    v = http.client.HTTPConnection("127.0.0.1", dienst.http_port, timeout=10)
    v.request("GET", "/" + pfad, headers={"Host": "192.168.50.2:6970"})
    r = v.getresponse()
    return r.status, r.read()


check(holen("SEP02CE00000041.cnf.xml")[0] == 200 and holen("SEP02CE000000AA.cnf.xml")[0] == 404, "Dienst liefert, unbekannt 404")
check(holen(".zugang")[0] == 404, "Zugang nie ausgeliefert")
holen("SEP02CE00000021.cnf.xml")
for _ in range(100):                     # der Dienst schreibt die Meldung erst nach der Antwort
    if len(list((O / "gesehen").glob("*.json"))) == 2:
        break
    time.sleep(0.05)
s.takt()
g = {x["mac"]: x for x in c.get("/api/cisco/gesehen").get_json()}
check(g["02CE000000AA"]["standort"] == "Aussen" and g["02CE000000AA"]["adresse"] == "127.0.0.1", "gesehen mit Standort")
st = {x["name"]: x for x in api("GET", "/api/cisco")["standorte"]}
check(st["Aussen"]["adresse"] == "192.168.50.2" and st["Aussen"]["aktuell"], "Übersicht nennt den Proxy")
check([f["geraet"] for f in st["Aussen"]["fremd"]] == ["Innen1"], f"Telefon am falschen Standort ({st['Aussen']['fremd']})")

# Seite am Display: Adresse aus der Anmeldung des Standorts, nicht die gleiche Adresse der Zentrale
import sip_trace_web
sip_trace_web.kamailio_rpc = lambda *a: (lambda *b: {})
sip_trace_web._htable = lambda x: {"innen1": "127.0.0.1:5000", "aussen1": f"st{sid}/127.0.0.1:5001"}
status, seite = holen("ipphone/vvm")
check(status == 200 and "Kein angemeldetes Telefon" not in seite.decode() and "Innen1" not in seite.decode() and "Aussen1" in seite.decode(),
      f"Seite am Display für das Telefon am Standort ({status}, {seite.decode()[:300]})")
check(holen("ipphone/../api/anlage")[0] in (403, 404), "kein Weg aus /ipphone/ heraus")
server.shutdown()
s.kopplungsdatei.write_text(json.dumps({"zentrale_wg_ip": "127.0.0.1", "token": "x"}))
server.server_close()
s.takt()
check(s.meldung and (O / "SEP02CE00000041.cnf.xml").exists() and holen("SEP02CE00000041.cnf.xml")[0] == 200, "ohne Zentrale: letzter Stand bleibt")
check(holen("ipphone/vvm")[0] == 502, "ohne Zentrale: Seiten 502")
print("ok")
