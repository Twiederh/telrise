"""SIP-Trace: Steuerung, Empfänger und Schnittstelle (sip_trace_web.py). Start: tests/run.sh test_sip_trace_api"""
import os, sys, tempfile
from pathlib import Path
d = tempfile.mkdtemp()
os.environ.update(VM_CONFIG_DIR=d + "/cfg", PHONEAPP_DATA_DIR=d + "/push", VM_REC_DIR=d + "/rec",
                  CME_HOST="192.168.20.4", VM_HOST_IP="192.168.10.110", SIP_GW_NAME="gw.eigen.test")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from flask import Flask
import sip_trace as T
import sip_trace_web as W
from test_sip_trace import hep, sip

HOST, AST = "172.30.77.1", "172.30.77.10"
T0 = 1_800_000_000.0


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


class Uhr:
    def __init__(self):
        self.t = T0

    def __call__(self):
        return self.t


class Rpc:
    """Kamailio-Attrappe: siptrace.status und htable.dump"""
    def __init__(self):
        self.aufrufe, self.an, self.kaputt, self.tabellen = [], False, False, {}

    def __call__(self, methode, *params):
        self.aufrufe.append((methode,) + params)
        if self.kaputt:
            raise OSError("Kamailio nicht erreichbar")
        if methode == "siptrace.status":
            if params[0] in ("on", "off"):
                self.an = params[0] == "on"
            return "Enabled" if self.an else "Disabled"
        if methode == "htable.dump":
            return [{"entry": 0, "size": 1, "slot": [{"name": k, "value": v, "type": "str"}]}
                    for k, v in self.tabellen.get(params[0], {}).items()]
        raise OSError(methode)

    def status(self):
        return [a[1] for a in self.aufrufe if a[0] == "siptrace.status"]


def ziele():
    return {"geraete": [{"id": "laba", "name": "LABa", "nummer": "21"}, {"id": "labb", "name": "LABb", "nummer": "22"}],
            "leitungen": [{"id": "1", "name": "Amt", "tls": False, "host": "172.30.77.40"},
                          {"id": "2", "name": "TLS-Amt", "tls": True, "host": ""}],
            "proxys": {}}


def neu():
    rpc, uhr = Rpc(), Uhr()
    rpc.tabellen["adr"] = {"laba": "192.168.10.50:5062", "@192.168.10.50:5062": "laba", "labb": "192.168.10.51:5062"}
    sp = T.Speicher(Path(tempfile.mkdtemp()) / "sip-trace")
    tr = W.SipTrace(sp, rpc, ziele, HOST, AST, uhr)
    app = Flask(__name__)
    W.routen(app, tr)
    return tr, rpc, uhr, app.test_client()


H = {"X-Telrise-Request": "1"}


def test_start_schaltet_ein():
    tr, rpc, uhr, c = neu()
    r = c.post("/api/sip-trace", json={"art": "geraet", "id": "laba", "minuten": 10}, headers=H)
    check(r.status_code == 200 and r.get_json()["ok"], f"Start {r.get_json()}")
    check(rpc.status() == ["on"], f"RPC on: {rpc.aufrufe}")
    j = c.get("/api/sip-trace").get_json()
    check(j["aktiv"]["ziel"]["name"] == "LABa", "aktiv")
    check(j["namen"] == {HOST: "Kamailio", AST: "Asterisk", f"{HOST}:5074": "telrise"}, f"Namen fürs Diagramm: {j.get('namen')}")
    # Geräte und telrise können dieselbe IP wie Kamailio haben: "Kamailio" heißt nur, was an seinen Ports liegt
    check(j["kamailio_ports"] == [5060, 5061, 5062, 5064, 5066, 5067, 5068, 5080], f"Ports: {j.get('kamailio_ports')}")
    r = c.post("/api/sip-trace", json={"art": "geraet", "id": "labb", "minuten": 10}, headers=H)
    check(r.status_code == 409, f"zweiter Start {r.status_code}")
    tr.stoppen()
    for falsch in ({"art": "geraet", "id": "laba", "minuten": 0}, {"art": "geraet", "id": "laba", "minuten": 61},
                   {"art": "geraet", "id": "laba", "minuten": "x"}, {"art": "geraet", "id": "nix", "minuten": 5},
                   {"art": "leitung", "id": "9", "minuten": 5}, {"art": "anderes", "id": "1", "minuten": 5}):
        r = c.post("/api/sip-trace", json=falsch, headers=H)
        check(r.status_code == 400 and r.get_json()["error"], f"{falsch} -> {r.status_code}")
    r = c.post("/api/sip-trace", json={"art": "leitung", "id": "1"}, headers=H)
    check(r.status_code == 200 and r.get_json()["trace"]["bis"] == T0 + 600, "Standard 10 min")


def test_rpc_fehler():
    tr, rpc, uhr, c = neu()
    rpc.kaputt = True
    r = c.post("/api/sip-trace", json={"art": "geraet", "id": "laba", "minuten": 5}, headers=H)
    check(r.status_code == 502, f"502: {r.status_code}")
    j = c.get("/api/sip-trace").get_json()
    check(j["aktiv"] is None and j["traces"] == [], f"kein Trace: {j}")


def test_ablauf():
    tr, rpc, uhr, c = neu()
    id = tr.starten("geraet", "laba", 1)["id"]
    uhr.t += 30
    tr.takt()
    check(tr.speicher.aktiv() is not None, "läuft noch")
    uhr.t += 31
    tr.takt()
    check(tr.speicher.aktiv() is None and tr.speicher.meta(id)["grund"] == "ablauf", "abgelaufen")
    check(rpc.status()[-1] == "off" and not rpc.an, f"aus: {rpc.status()}")


def test_stopp_api():
    tr, rpc, uhr, c = neu()
    id = tr.starten("geraet", "laba", 5)["id"]
    r = c.post(f"/api/sip-trace/{id}/stopp", headers=H)
    check(r.status_code == 200 and tr.speicher.meta(id)["grund"] == "knopf" and not rpc.an, "gestoppt")
    r = c.delete(f"/api/sip-trace/{id}", headers=H)
    check(r.status_code == 200 and c.get("/api/sip-trace").get_json()["traces"] == [], "gelöscht")
    check(c.delete("/api/sip-trace/..%2Fx", headers=H).status_code == 404, "ungültige ID 404")
    check(c.get("/api/sip-trace/20260101-000000/gespraeche").status_code == 404, "unbekannte ID 404")


def test_kamailio_neu():
    tr, rpc, uhr, c = neu()
    id = tr.starten("geraet", "laba", 10)["id"]
    rpc.an = False                      # Kamailio neu gestartet: trace_on 0
    uhr.t += 10
    tr.takt()
    check(rpc.an and rpc.status()[-1] == "on", f"wieder ein: {rpc.status()}")
    l = tr.speicher.meta(id)["luecken"]
    check(len(l) == 1 and l[0][0] <= T0 + 10, f"Lücke offen: {l}")
    uhr.t += 10
    tr.takt()
    l = tr.speicher.meta(id)["luecken"]
    check(l == [[l[0][0], T0 + 20]], f"Lücke geschlossen: {l}")
    rpc.kaputt = True                   # Kamailio gerade weg: Lücke auf, Trace läuft weiter
    uhr.t += 10
    tr.takt()
    rpc.kaputt = False
    uhr.t += 10
    tr.takt()
    l = tr.speicher.meta(id)["luecken"]
    check(len(l) == 2 and l[1][1] == T0 + 40 and tr.speicher.aktiv(), f"zweite Lücke: {l}")


def test_adresse_bleibt_nach_neustart():
    """Nach einem Neustart von Kamailio ist die htable adr leer, bis sich das Gerät wieder meldet: das Nachschlagen
    alle 30 s darf die bekannte Adresse nicht verwerfen (sonst fehlt gerade das REGISTER nach dem Neustart)"""
    tr, rpc, uhr, c = neu()
    tr.starten("geraet", "laba", 10)
    rpc.tabellen["adr"] = {}
    uhr.t += 40
    tr.takt()
    tr.empfangen(hep(src="192.168.10.50", sport=5062, dst=HOST, dport=5062, payload=INVITE_A), HOST)
    check(tr.speicher.aktiv()["anzahl"] == 1, f"Adresse vergessen: {tr.speicher.aktiv()}")
    rpc.tabellen["adr"] = {"laba": "192.168.10.60:5062"}   # neue Adresse: gilt ab dem nächsten Nachschlagen
    uhr.t += 40
    tr.takt()
    tr.empfangen(hep(src="192.168.10.60", sport=5062, dst=HOST, dport=5062, payload=INVITE_A), HOST)
    check(tr.speicher.aktiv()["anzahl"] == 2, f"neue Adresse: {tr.speicher.aktiv()}")


def test_nachschlagen_ohne_sperre():
    """Das Nachschlagen alle 30 s (RPC htable.dump, DNS) darf den Empfänger nicht anhalten: sonst gehen Pakete
    verloren, während Kamailio oder DNS langsam antworten"""
    import threading
    tr, rpc, uhr, c = neu()
    tr.starten("geraet", "laba", 10)
    drin, weiter = threading.Event(), threading.Event()
    alt = rpc.__call__

    def langsam(methode, *params):
        if methode == "htable.dump":
            drin.set()
            weiter.wait(5)
        return alt(methode, *params)
    tr.rpc = langsam
    uhr.t += 40
    t = threading.Thread(target=tr.takt)
    t.start()
    check(drin.wait(2), "Nachschlagen begonnen")
    e = threading.Thread(target=lambda: tr.empfangen(
        hep(src="192.168.10.50", sport=5062, dst=HOST, dport=5062, payload=INVITE_A), HOST))
    e.start()
    e.join(1)
    frei = not e.is_alive()
    weiter.set()
    t.join(5)
    e.join(5)
    check(frei, "Empfänger wartet nicht auf das Nachschlagen")
    check(tr.speicher.aktiv()["anzahl"] == 1, f"Paket angekommen: {tr.speicher.aktiv()}")


def test_lesen_ohne_sperre():
    """Die Ansicht liest bis zu 20 MB alle 2 s: JSON auswerten ohne die Sperre des Speichers, sonst wartet anhaengen"""
    import threading
    tr, rpc, uhr, c = neu()
    id = tr.starten("geraet", "laba", 10)["id"]
    tr.empfangen(hep(src="192.168.10.50", sport=5062, dst=HOST, dport=5062, payload=INVITE_A), HOST)
    gesperrt = []
    alt = T.json.loads

    def pruefen(*a, **k):
        r = []

        def versuch():
            ok = tr.speicher.lock.acquire(timeout=0.2)
            if ok:
                tr.speicher.lock.release()
            r.append(ok)
        t = threading.Thread(target=versuch)
        t.start()
        t.join()
        gesperrt.append(not r[0])
        return alt(*a, **k)
    T.json.loads = pruefen
    try:
        e = tr.speicher.lesen(id)
    finally:
        T.json.loads = alt
    check(len(e) == 1 and gesperrt and not any(gesperrt), f"Sperre beim Auswerten: {gesperrt}")


def test_luecke_ab_letztem_lebenszeichen():
    """Die Lücke beginnt beim letzten Lebenszeichen (Prüfung „an“ oder Paket), nicht erst beim Bemerken"""
    tr, rpc, uhr, c = neu()
    id = tr.starten("geraet", "laba", 10)["id"]
    uhr.t += 10
    tr.takt()                           # T0+10: an
    uhr.t += 5
    tr.empfangen(hep(src="192.168.10.50", sport=5062, dst=HOST, dport=5062, payload=INVITE_A), HOST)   # T0+15
    rpc.an = False                      # Neustart irgendwann danach
    uhr.t += 10
    tr.takt()                           # T0+25: bemerkt
    l = tr.speicher.meta(id)["luecken"]
    check(len(l) == 1 and l[0][0] == T0 + 15, f"Lücke ab letztem Paket: {l}")


def test_aus_ohne_trace():
    tr, rpc, uhr, c = neu()
    rpc.an = True
    tr.takt()
    check(not rpc.an and rpc.status()[-1] == "off", f"aus: {rpc.status()}")


def test_beim_start_aus():
    rpc = Rpc()
    rpc.an = True
    cfg = Path(tempfile.mkdtemp())
    sp = T.Speicher(cfg / "sip-trace")
    sp.starten({"art": "geraet", "id": "laba", "name": "LABa"}, 10, T0)
    app = Flask(__name__)
    tr = W.register(app, None, cfg, True, rpc=rpc, ziele=ziele)
    check(not rpc.an and rpc.status() == ["off"], f"off beim Start: {rpc.status()}")
    check(tr.speicher.liste()[0]["grund"] == "unterbrochen", "laufender Trace unterbrochen")
    check(any(r.rule == "/api/sip-trace" for r in app.url_map.iter_rules()), "Routen da")


INVITE_A = sip("INVITE sip:22@anlage SIP/2.0", call_id="inv1")


def test_fremder_absender():
    tr, rpc, uhr, c = neu()
    id = tr.starten("geraet", "laba", 10)["id"]
    paket = hep(src="192.168.10.50", sport=5062, dst=HOST, dport=5062, payload=INVITE_A)
    tr.empfangen(paket, "8.8.8.8")
    tr.empfangen(paket, "172.30.77.5")
    check(tr.speicher.meta(id)["anzahl"] == 0, "fremde Absender verworfen")
    tr.empfangen(b"kaputt", HOST)
    tr.empfangen(paket, HOST)
    check(tr.speicher.meta(id)["anzahl"] == 1, "von HOST_IP gespeichert")
    tr.empfangen(paket, "172.30.77.1")
    tr.empfangen(hep(src="192.168.10.51", sport=5062, dst=HOST, dport=5062, payload=sip("INVITE sip:x SIP/2.0", "b")),
                 HOST)
    check(tr.speicher.meta(id)["anzahl"] == 2, "anderes Gerät nicht")


def test_ohne_trace_verworfen():
    tr, rpc, uhr, c = neu()
    tr.empfangen(hep(src="192.168.10.50", sport=5062, dst=HOST, dport=5062, payload=INVITE_A), HOST)
    check(tr.speicher.liste() == [], "nichts gespeichert")


def test_groesse_schaltet_aus():
    tr, rpc, uhr, c = neu()
    id = tr.starten("geraet", "laba", 10)["id"]
    alt = T.MAX_BYTES
    T.MAX_BYTES = 400
    try:
        for _ in range(3):
            tr.empfangen(hep(src="192.168.10.50", sport=5062, dst=HOST, dport=5062, payload=INVITE_A), HOST)
    finally:
        T.MAX_BYTES = alt
    check(tr.speicher.meta(id)["grund"] == "groesse", "Größe erreicht")
    check(not rpc.an and rpc.status()[-1] == "off", f"Kamailio aus: {rpc.status()}")


def test_gespraeche_api():
    tr, rpc, uhr, c = neu()
    id = tr.starten("geraet", "laba", 10)["id"]
    for text in (sip("REGISTER sip:anlage SIP/2.0", "reg", "1 REGISTER"), sip("OPTIONS sip:anlage SIP/2.0", "opt", "1 OPTIONS"),
                 INVITE_A, sip("SIP/2.0 200 OK", "inv1")):
        tr.empfangen(hep(src="192.168.10.50", sport=5062, dst=HOST, dport=5062, payload=text), HOST)
    j = c.get(f"/api/sip-trace/{id}/gespraeche?options=0").get_json()
    check(len(j["gespraeche"]) == 2, f"ohne OPTIONS: {j}")
    check(len(c.get(f"/api/sip-trace/{id}/gespraeche?options=1").get_json()["gespraeche"]) == 3, "mit OPTIONS")
    j = c.get(f"/api/sip-trace/{id}/gespraech?callid=inv1").get_json()
    check([n["erste"] for n in j["nachrichten"]] == ["INVITE sip:22@anlage SIP/2.0", "SIP/2.0 200 OK"], f"Gespräch {j}")
    check(j["nachrichten"][0]["quelle"] == "192.168.10.50:5062" and "text" in j["nachrichten"][0], "Felder")
    r = c.get(f"/api/sip-trace/{id}.pcap")
    check(r.status_code == 200 and r.data[:4] == bytes.fromhex("d4c3b2a1"), "pcap")
    check(r.mimetype == "application/vnd.tcpdump.pcap" and f"sip-trace-{id}.pcap" in r.headers["Content-Disposition"],
          "Dateiname")


def test_leitung_ziel():
    tr, rpc, uhr, c = neu()
    rpc.tabellen["lr"] = {"k=x7k": "1", "q=1": "172.30.77.41", "k=zz9": "2"}
    rpc.tabellen["lip"] = {"ip=172.30.77.42": "1"}
    z = tr.ziel_aufloesen("leitung", "1")
    check(z.anbieter == {"172.30.77.40", "172.30.77.41", "172.30.77.42"} and z.kuerzel == {"x7k"}, f"{z}")


def test_geraet_standort():
    tr, rpc, uhr, c = neu()
    rpc.tabellen["adr"] = {"laba": "st3/192.168.178.20:5060"}
    tr.ziele = lambda: dict(ziele(), proxys={"10.99.0.3": "3"})
    z = tr.ziel_aufloesen("geraet", "laba")
    check(z.quellen == {"st3/192.168.178.20:5060"} and not z.adressen and z.proxys == {"10.99.0.3": "3"}, f"{z}")


def test_ohne_anlage():
    import telrise
    app = telrise.create_app(telrise.DemoRouter())
    check(not any(r.rule.startswith("/api/sip-trace") for r in app.url_map.iter_rules()), "keine Routen mit CME")


def test_mit_anlage():
    """Registrierung im Betrieb ohne CME (eigener Prozess: ANLAGE wird beim Import gelesen)"""
    import subprocess
    code = ("import os,sys,tempfile; d=tempfile.mkdtemp();"
            "os.environ.update(ANLAGE='asterisk', TELRISE_ANMELDUNG='offen', TELRISE_DEMO='', VM_CONFIG_DIR=d+'/cfg',"
            "PHONEAPP_DATA_DIR=d+'/push', VM_SPOOL_DIR=d+'/spool', VM_HOST_IP='192.168.10.110', SIP_DOMAIN='anlage.test',"
            "VM_AMI_SECRET='probe', SIP_GW_NAME='', KAMAILIO_RPC_URL='http://127.0.0.1:9/RPC', TRACE_PORT='0',"
            "SPRACHE_HOST='127.0.0.1', SPRACHE_PORT='9', MENUE_SPRACHE_ERSATZ='1');"
            "os.environ.pop('CME_HOST', None); sys.path.insert(0, '.'); import telrise;"
            "app = telrise.create_app(telrise.DemoRouter()); c = app.test_client();"
            "j = c.get('/api/sip-trace').get_json(); print('ZIELE', sorted(j['ziele']), j['aktiv'], j['traces']);"
            "r = c.get('/static/trace.js'); print('JS', r.status_code, r.mimetype, b'trace-card' in r.data)")
    r = subprocess.run([sys.executable, "-c", code], cwd=os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."),
                       capture_output=True, text=True, timeout=120)
    check("ZIELE ['geraete', 'leitungen'] None []" in r.stdout, f"Routen mit ANLAGE=asterisk: {r.stdout[-500:]} {r.stderr[-1500:]}")
    check("JS 200 text/javascript True" in r.stdout, f"Tab-Skript /static/trace.js: {r.stdout[-300:]}")


if __name__ == "__main__":
    for name, f in list(globals().items()):
        if name.startswith("test_") and callable(f):
            print("--", name)
            f()
    print("alle ok")
