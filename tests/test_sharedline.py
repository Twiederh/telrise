import re
import os
import socket
import threading
import time

import sharedline

SHOW = """Shared-Line info details:

Shared-Line: '+4930274191283',  subscribed users: 2,  max calls limit: 2
Index        Users                  sub_id         peer_tag        Status
=====        =====                  ======         ========        ======
  1          +4930274191283@192.168.20.46        2            40001           IDLE
  2          +4930274191283@192.168.40.116        40           40006           IDLE
Free call queue size: 2,   Active call queue size: 0

Shared-Line: '+4930274191284',  subscribed users: 0,  max calls limit: 2
"""


def test_parse_shared_users():
    u = sharedline.parse_shared_users(SHOW)
    assert u["+4930274191283"] == {"192.168.20.46", "192.168.40.116"}
    assert u["+4930274191284"] == set()


def test_wanted_only_foreign_devices_on_shared_lines():
    dns = {"2": {"number": "+4930274191283", "shared": True}, "3": {"number": "+4930274170058", "shared": False}}
    pools = {
        "1": {"type": "", "device_id": "", "numbers": [{"ln": "1", "dn": "2"}, {"ln": "2", "dn": "3"}]},   # Gigaset
        "4": {"type": "8845", "device_id": "", "numbers": [{"ln": "1", "dn": "2"}]},                       # Cisco
        "6": {"type": "Jabber-CSF-Client", "device_id": "CSF4930274191283", "numbers": [{"ln": "1", "dn": "2"}]},
        "9": {"type": "", "device_id": "", "numbers": [{"ln": "1", "dn": "2"}]},                          # nicht angemeldet
    }
    brief = {"1": {"state": "REGISTERED", "ip": "192.168.40.213"}, "4": {"state": "REGISTERED", "ip": "192.168.20.46"},
             "6": {"state": "REGISTERED", "ip": "192.168.40.116"}, "9": {"state": "UNREGISTERED", "ip": ""}}
    assert sharedline.wanted(dns, pools, brief, {}) == [{"number": "+4930274191283", "ip": "192.168.40.213", "pool": "1"}]


def _fake_cme():
    """Antwortet 200 auf SUBSCRIBE und schickt danach ein NOTIFY; merkt sich die Antwort darauf."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 0))
    seen = {"subscribe": [], "notify_reply": []}

    def run():
        while True:
            try:
                data, addr = s.recvfrom(65535)
            except OSError:
                return
            msg = data.decode()
            if msg.startswith("SUBSCRIBE"):
                seen["subscribe"].append(msg)
                h = {k: v for k, v in re.findall(r"^(Via|From|To|Call-ID|CSeq):\s*(.*)$", msg, re.M)}
                s.sendto(("SIP/2.0 200 OK\r\n" + f"Via: {h['Via']}\r\nFrom: {h['From']}\r\nTo: {h['To']};tag=cme1\r\n"
                          f"Call-ID: {h['Call-ID']}\r\nCSeq: {h['CSeq']}\r\nContact: <sip:x@127.0.0.1:5060>\r\n"
                          "Expires: 600\r\nContent-Length: 0\r\n\r\n").encode(), addr)
                s.sendto(("NOTIFY sip:x@127.0.0.1 SIP/2.0\r\nVia: SIP/2.0/UDP 127.0.0.1;branch=z9hG4bKn1\r\n"
                          f"From: {h['To']};tag=cme1\r\nTo: {h['From']}\r\nCall-ID: {h['Call-ID']}\r\nCSeq: 101 NOTIFY\r\n"
                          "Event: dialog\r\nSubscription-State: active;expires=600\r\nContent-Length: 0\r\n\r\n").encode(), addr)
            elif msg.startswith("SIP/2.0 200"):
                seen["notify_reply"].append(msg)

    threading.Thread(target=run, daemon=True).start()
    return s, seen


def test_agent_subscribes_with_device_ip_and_acks_notify(monkeypatch):
    cme, seen = _fake_cme()
    port = cme.getsockname()[1]
    agent = sharedline.Agent("127.0.0.1", "127.0.0.1", 0)
    monkeypatch.setattr(agent, "_send", lambda text: agent.sock.sendto(text.encode(), ("127.0.0.1", port)))
    agent.port = agent.sock.getsockname()[1]
    want = [{"number": "+4930274191283", "ip": "192.168.40.213", "pool": "1"}]
    for _ in range(sharedline.MISSING_ROUNDS):
        agent.sync(want, {})
    st = agent.status()
    assert st and st[0]["state"] == "aktiv", st
    assert "From: <sip:+4930274191283@192.168.40.213>" in seen["subscribe"][0]
    time.sleep(0.3)
    assert seen["notify_reply"], "NOTIFY nicht bestätigt"
    # Gerät weg -> Abo wird beendet (Expires 0)
    agent.sync([], {})
    assert agent.status() == []
    assert "Expires: 0" in seen["subscribe"][-1]


def test_self_subscribed_device_is_left_alone(monkeypatch):
    agent = sharedline.Agent("127.0.0.1", "127.0.0.1", 0)
    monkeypatch.setattr(agent, "_send", lambda text: (_ for _ in ()).throw(AssertionError("darf nicht senden")))
    want = [{"number": "+49", "ip": "192.168.40.213", "pool": "1"}]
    for _ in range(3):
        agent.sync(want, {"+49": {"192.168.40.213"}})
    assert agent.status() == []


def test_app_register_checks_mobile_pool_password():
    accounts = {"MOBIphone": {"number": "+4930274191283", "password": "Geheim123"},
                "MOBIpad": {"number": "+4930274192090", "password": "Anders123"}}
    agent = sharedline.Agent("127.0.0.1", "127.0.0.1", 0, "127.0.0.1:5062", lambda n: accounts.get(n, {}), "cme.local")
    agent_port = agent.sock.getsockname()[1]
    app = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    app.bind(("127.0.0.1", 0))
    app.settimeout(2)

    def reg(auth=""):
        msg = ("REGISTER sip:cme.local SIP/2.0\r\nVia: SIP/2.0/UDP 127.0.0.1:5062;branch=z9hG4bK1\r\n"
               "From: <sip:+4930274191283@cme.local>;tag=a\r\nTo: <sip:+4930274191283@cme.local>\r\n"
               "Call-ID: c1\r\nCSeq: 1 REGISTER\r\nContact: <sip:+4930274191283@10.0.0.5:5062;transport=tcp>\r\n"
               "Expires: 3600\r\n" + (f"Authorization: {auth}\r\n" if auth else "") + "Content-Length: 0\r\n\r\n")
        app.sendto(msg.encode(), ("127.0.0.1", agent_port))
        return app.recvfrom(65535)[0].decode()

    r = reg()
    assert r.startswith("SIP/2.0 401"), r
    ch = sharedline._header(r, "WWW-Authenticate")
    bad = sharedline.authorization(ch, "REGISTER", "sip:cme.local", "MOBIphone", "falsch")
    assert reg(bad).startswith("SIP/2.0 401")
    ch = sharedline._header(reg(), "WWW-Authenticate")
    other = sharedline.authorization(ch, "REGISTER", "sip:cme.local", "MOBIpad", "Anders123")
    assert reg(other).startswith("SIP/2.0 403"), "Gerät einer anderen Nummer"
    ch = sharedline._header(reg(), "WWW-Authenticate")
    good = sharedline.authorization(ch, "REGISTER", "sip:cme.local", "MOBIphone", "Geheim123")
    ok = reg(good)
    assert ok.startswith("SIP/2.0 200"), ok
    assert "Expires: 3600" in ok and "expires=3600" in ok
    for _ in range(100):        # die Antwort geht vor der Auswertung hinaus
        st = agent.app_status()
        if st:
            break
        time.sleep(0.02)
    assert len(st) == 1 and st[0]["name"] == "MOBIphone" and st[0]["state"] == "angemeldet" \
        and st[0]["ip"] == "10.0.0.5" and st[0]["number"] == "+4930274191283", st


def test_app_register_unknown_device_is_forbidden():
    agent = sharedline.Agent("127.0.0.1", "127.0.0.1", 0, "127.0.0.1:5062", lambda n: {}, "cme.local")
    app = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    app.bind(("127.0.0.1", 0))
    app.settimeout(2)
    auth = 'Digest username="MOBGibtsNicht", realm="cme.local", nonce="x", uri="sip:cme.local", response="0"'
    app.sendto(("REGISTER sip:cme.local SIP/2.0\r\nVia: SIP/2.0/UDP 127.0.0.1;branch=z9hG4bK2\r\nFrom: <sip:+49@cme.local>;tag=a\r\n"
                f"To: <sip:+49@cme.local>\r\nCall-ID: c2\r\nCSeq: 1 REGISTER\r\nAuthorization: {auth}\r\n"
                "Content-Length: 0\r\n\r\n").encode(), ("127.0.0.1", agent.sock.getsockname()[1]))
    assert app.recvfrom(65535)[0].decode().startswith("SIP/2.0 403")


def test_mobile_pool_registers_at_cme_with_flexisip_contact(monkeypatch):
    cme = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    cme.bind(("127.0.0.1", 0))
    seen = []

    def run():
        while True:
            data, addr = cme.recvfrom(65535)
            msg = data.decode()
            seen.append(msg)
            h = {k: v for k, v in re.findall(r"^(Via|From|To|Call-ID|CSeq):\s*(.*)$", msg, re.M)}
            base = f"Via: {h['Via']}\r\nFrom: {h['From']}\r\nTo: {h['To']};tag=x\r\nCall-ID: {h['Call-ID']}\r\nCSeq: {h['CSeq']}\r\n"
            if "Authorization:" not in msg:
                cme.sendto(("SIP/2.0 401 Unauthorized\r\n" + base +
                            'WWW-Authenticate: Digest realm="example.com",nonce="N1",algorithm=MD5,qop="auth"\r\n'
                            "Content-Length: 0\r\n\r\n").encode(), addr)
            else:
                cme.sendto(("SIP/2.0 200 OK\r\n" + base + "Content-Length: 0\r\n\r\n").encode(), addr)

    threading.Thread(target=run, daemon=True).start()
    agent = sharedline.Agent("127.0.0.1", "127.0.0.1", 0, "192.168.10.110:5062")
    monkeypatch.setattr(agent, "_send", lambda text: agent.sock.sendto(text.encode(), cme.getsockname()))
    agent.sync_regs([{"number": "+4930274191283", "device": "MOB4930274191283", "username": "MOB4930274191283",
                      "password": "Geheim123"}])
    st = agent.reg_status()
    assert st[0]["state"] == "angemeldet", st
    last = seen[-1]
    assert '<sip:+4930274191283@192.168.10.110:5062;transport=udp>' in last
    assert 'devicename.ccm.cisco.com="MOB4930274191283"' in last
    assert 'username="MOB4930274191283"' in last


HELD_BODY = ('<?xml version="1.0"?><dialog-info xmlns="urn:ietf:params:xml:ns:dialog-info" version="20" '
             'notify-state="partial" entity="sip:+4930274191283@192.168.20.46"><dialog id="4255" '
             'call-id="3E11@192.168.20.4" local-tag="5006ab" remote-tag="13ED" direction="recipient">'
             '<state>confirmed</state><local><identity display="Testnummer">sip:+49@192.168.20.46:5060</identity>'
             '<target uri="sip:+49@192.168.20.46:5060"><param pname="+sip.rendering" pval="no"/></target></local>'
             '<remote><identity display="Thomas Handy ">sip:001796907106@192.168.20.4</identity></remote>'
             '</dialog></dialog-info>')
RESUMED_BODY = ('<dialog-info entity="sip:+4930274191283@192.168.20.46"><dialog id="4255" call-id="3E11@192.168.20.4" '
                'local-tag="5006ab" remote-tag="13ED" direction="recipient"><state>confirmed</state></dialog></dialog-info>')


def _notify(to_host: str, body: str) -> str:
    return (f"NOTIFY sip:x SIP/2.0\r\nTo: <sip:+4930274191283@{to_host}>;tag=1\r\nEvent: dialog\r\n\r\n" + body)


def test_parse_dialogs_held():
    entity, ds = sharedline.parse_dialogs(HELD_BODY)
    assert entity == "sip:+4930274191283@192.168.20.46"
    d = ds[0]
    assert d["held"] and d["call_id"] == "3E11@192.168.20.4" and d["local_tag"] == "5006ab"
    assert d["remote_tag"] == "13ED" and d["remote_uri"] == "sip:001796907106@192.168.20.4"
    assert d["remote_name"] == "Thomas Handy"
    assert not sharedline.parse_dialogs(RESUMED_BODY)[1][0]["held"]


def test_track_held_notifies_once_and_ends():
    a = object.__new__(sharedline.Agent)
    a.host, a.held = "192.168.10.110", {}
    events = []
    a.on_held = lambda n, d, h: events.append(("held", n, d["call_id"], h))
    a.on_held_end = lambda n, c: events.append(("end", n, c))
    a._track_held(_notify("192.168.20.6", HELD_BODY))      # Abo fürs Gigaset: kein Mobilgerät
    a._track_held(_notify("192.168.10.110", HELD_BODY))
    a._track_held(_notify("192.168.10.110", HELD_BODY))     # CME wiederholt: nur einmal melden
    a._track_held(_notify("192.168.10.110", RESUMED_BODY))
    assert events == [("held", "+4930274191283", "3E11@192.168.20.4", "sip:+4930274191283@192.168.20.46"),
                      ("end", "+4930274191283", "3E11@192.168.20.4")]


def test_app_registered_via_kamailio_notify():
    agent = sharedline.Agent("127.0.0.1", "127.0.0.1", 0, "127.0.0.1:5062", lambda n: {}, "cme.local")
    agent_port = agent.sock.getsockname()[1]
    kam = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    kam.bind(("127.0.0.1", 0))
    kam.settimeout(2)
    msg = ("NOTIFY sip:telrise@127.0.0.1 SIP/2.0\r\nVia: SIP/2.0/UDP 127.0.0.1:5062;branch=z9hG4bK9\r\n"
           "From: <sip:kamailio@127.0.0.1>;tag=k\r\nTo: <sip:telrise@127.0.0.1>\r\nCall-ID: k1\r\n"
           "CSeq: 1 NOTIFY\r\nEvent: x-telrise-app\r\nX-Telrise-Device: MOBIphone\r\nX-Telrise-Number: +4930274191283\r\n"
           "X-Telrise-Expires: 604800\r\nX-Telrise-Source: 10.0.0.5\r\nX-Telrise-UA: Telrise Softphone/297\r\nContent-Length: 0\r\n\r\n")
    kam.sendto(msg.encode(), ("127.0.0.1", agent_port))
    assert kam.recvfrom(65535)[0].decode().startswith("SIP/2.0 200")
    st = agent.app_status()
    assert len(st) == 1 and st[0]["name"] == "MOBIphone" and st[0]["state"] == "angemeldet" \
        and st[0]["ip"] == "10.0.0.5" and st[0]["expires"] == min(604800, sharedline.APP_MAX_EXPIRES), st


def _gespraech_notify(zustand: str, nummer: str = "21", cid: str = "g1@x") -> bytes:
    return ("NOTIFY sip:telrise@127.0.0.1 SIP/2.0\r\nVia: SIP/2.0/UDP 127.0.0.1:5062;branch=z9hG4bK9\r\n"
            "From: <sip:kamailio@127.0.0.1>;tag=k\r\nTo: <sip:telrise@127.0.0.1>\r\nCall-ID: k2\r\n"
            f"CSeq: 1 NOTIFY\r\nEvent: x-telrise-gespraech\r\nX-Telrise-Number: {nummer}\r\nX-Telrise-Call: {cid}\r\n"
            f"X-Telrise-Zustand: {zustand}\r\nContent-Length: 0\r\n\r\n").encode()


def _agent_und_kamailio(host: str = "127.0.0.1"):
    agent = sharedline.Agent("127.0.0.1", host, 0, "127.0.0.1:5062", lambda n: {}, "cme.local")
    kam = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    kam.bind(("127.0.0.1", 0))
    kam.settimeout(2)
    return agent, kam, ("127.0.0.1", agent.sock.getsockname()[1])


def test_gespraech_via_kamailio_notify():
    agent, kam, ziel = _agent_und_kamailio()
    ereignisse = []
    agent.on_gespraech = lambda n, c, z: ereignisse.append((n, c, z))
    kam.sendto(_gespraech_notify("beginn"), ziel)
    assert kam.recvfrom(65535)[0].decode().startswith("SIP/2.0 200")
    kam.sendto(_gespraech_notify("ende"), ziel)
    assert kam.recvfrom(65535)[0].decode().startswith("SIP/2.0 200")
    assert ereignisse == [("21", "g1@x", "spricht"), ("21", "g1@x", None)]
    assert agent.gespraeche == {}


def test_gespraech_von_fremder_adresse_wird_ignoriert():
    # Absender 127.0.0.2: weder Host noch 127.0.0.1 noch 172.x -> nur bestätigen, nichts melden
    agent, _kam, ziel = _agent_und_kamailio(host="10.9.9.9")
    fremd = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    fremd.bind(("127.0.0.2", 0))
    fremd.settimeout(2)
    ereignisse = []
    agent.on_gespraech = lambda n, c, z: ereignisse.append((n, c, z))
    fremd.sendto(_gespraech_notify("beginn"), ziel)
    assert fremd.recvfrom(65535)[0].decode().startswith("SIP/2.0 200")
    time.sleep(0.2)
    assert ereignisse == [] and agent.gespraeche == {}


def test_gespraech_ohne_ende_wird_nach_8_stunden_vergessen():
    agent, _kam, _ziel = _agent_und_kamailio()
    ereignisse = []
    agent.on_gespraech = lambda n, c, z: ereignisse.append((n, c, z))
    agent._gespraech(_gespraech_notify("beginn").decode())
    agent.gespraeche["g1@x"] = ("21", time.time() - sharedline.GESPRAECH_MAX - 1)
    agent.gespraeche_abraeumen()
    assert agent.gespraeche == {} and ereignisse[-1] == ("21", "g1@x", None)
    agent._gespraech(_gespraech_notify("unsinn").decode())    # unbekannter Zustand: ignorieren
    assert agent.gespraeche == {}



# ---------- presence (Gesprächszustand für die Besetztanzeige) ----------

from pathlib import Path as _P

_PRES = _P(__file__).parent / "daten" / "cme-presence"


def test_parse_presence_echte_bodies():
    assert sharedline.parse_presence((_PRES / "frei.xml").read_text()) == "frei"
    assert sharedline.parse_presence((_PRES / "spricht.xml").read_text()) == "spricht"


def test_parse_presence_namensraum_statt_praefix():
    xml = (_PRES / "spricht.xml").read_text().replace("e:", "x:").replace("xmlns:e=", "xmlns:x=")
    assert sharedline.parse_presence(xml) == "spricht"
    # gleicher Name in fremdem Namensraum zählt nicht
    fremd = (_PRES / "spricht.xml").read_text().replace("urn:ietf:params:xml:ns:pidf:status:rpid", "urn:andere")
    assert sharedline.parse_presence(fremd) == "frei"


def test_parse_presence_kaputt_oder_leer():
    for body in ("", "   ", "<presence", "kein xml", "<andere/>", '<presence xmlns="urn:ietf:params:xml:ns:pidf"/>'):
        assert sharedline.parse_presence(body) is None


class _PresCme:
    """Fake-CME für presence: antwortet mit `code` und schickt NOTIFYs, beides von einer ANDEREN Absenderadresse."""

    def __init__(self, code="202 Accepted", bodies=()):
        self.empfang = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.empfang.bind(("127.0.0.1", 0))
        self.absender = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.absender.bind(("127.0.0.2", 0))
        self.code, self.bodies = code, list(bodies)
        self.subscribe, self.ok = [], []
        threading.Thread(target=self.run, args=(self.empfang,), daemon=True).start()
        threading.Thread(target=self.run, args=(self.absender,), daemon=True).start()   # 200 OK geht an die Quelle

    def run(self, sock):
        while True:
            try:
                data, addr = sock.recvfrom(65535)
            except OSError:
                return
            msg = data.decode()
            if msg.startswith("SUBSCRIBE"):
                self.subscribe.append(msg)
                h = dict(re.findall(r"^(Via|From|To|Call-ID|CSeq):\s*(.*)$", msg, re.M))
                to = h["To"] if "tag=" in h["To"] else h["To"] + ";tag=cme1"
                self.absender.sendto((f"SIP/2.0 {self.code}\r\nVia: {h['Via']}\r\nFrom: {h['From']}\r\nTo: {to}\r\n"
                                      f"Call-ID: {h['Call-ID']}\r\nCSeq: {h['CSeq']}\r\nExpires: 600\r\n"
                                      "Content-Length: 0\r\n\r\n").encode(), addr)
                if self.code.startswith("2") and "Expires: 0" not in msg:
                    for i, (body, state) in enumerate(self.bodies):
                        time.sleep(0.05)
                        self.absender.sendto((
                            f"NOTIFY sip:telrise@127.0.0.1 SIP/2.0\r\nVia: SIP/2.0/UDP 192.168.30.4;branch=z9hG4bKn{i}\r\n"
                            f"From: {to}\r\nTo: {h['From']}\r\nCall-ID: {h['Call-ID']}\r\nCSeq: {101 + i} NOTIFY\r\n"
                            f"Event: presence\r\nSubscription-State: {state}\r\n"
                            f"Content-Type: application/pidf+xml\r\nContent-Length: {len(body)}\r\n\r\n{body}"
                        ).encode(), addr)
            elif msg.startswith("SIP/2.0 200"):
                self.ok.append(msg)


def _pres_agent(monkeypatch, cme):
    agent = sharedline.Agent("127.0.0.1", "127.0.0.1", 0)
    port = cme.empfang.getsockname()[1]
    monkeypatch.setattr(agent, "_send", lambda t: agent.sock.sendto(t.encode(), ("127.0.0.1", port)))
    agent.port = agent.sock.getsockname()[1]
    ereignisse, quelle = [], []
    agent.on_cme_gespraech = lambda n, z: ereignisse.append((n, z))
    agent.on_cme_quelle = quelle.append
    return agent, ereignisse, quelle


def _warte(bedingung, sek=3):
    ende = time.time() + sek
    while time.time() < ende and not bedingung():
        time.sleep(0.02)
    return bedingung()


def test_presence_abo_202_notify_gespraech_andere_absenderadresse(monkeypatch):
    frei, spricht = (_PRES / "frei.xml").read_text(), (_PRES / "spricht.xml").read_text()
    cme = _PresCme("202 Accepted", [(frei, "active;expires=600"), (spricht, "active;expires=590"),
                                    (frei, "active;expires=580")])
    agent, ereignisse, quelle = _pres_agent(monkeypatch, cme)
    agent.beobachten({"+4930274191283"})
    assert _warte(lambda: len(ereignisse) >= 4), ereignisse
    n = "+4930274191283"
    # erst unbekannt (noch keine NOTIFY), dann frei, spricht, frei
    assert ereignisse[:4] == [(n, "unbekannt"), (n, "frei"), (n, "spricht"), (n, "frei")]
    assert quelle in ([True], [False, True]), quelle
    st = agent.presence_status()
    assert st[0]["state"] == "aktiv" and st[0]["zustand"] == "frei"
    sub = cme.subscribe[0]
    assert sub.startswith("SUBSCRIBE sip:+4930274191283@127.0.0.1 SIP/2.0")
    assert "Event: presence" in sub and "Accept: application/pidf+xml" in sub and "Expires: 600" in sub
    assert "From: <sip:telrise@127.0.0.1>" in sub
    # Contact wie die Sonde (gegen die echte CME geprüft), nicht wie die Shared-Line-Teilnehmer (sip:<DN>@host:port)
    assert f"Contact: <sip:telrise@127.0.0.1:{agent.port};transport=udp>" in sub, sub
    assert "Contact: <sip:+4930274191283@" not in sub
    assert _warte(lambda: len(cme.ok) >= 3), "NOTIFYs nicht bestätigt"
    # nicht mehr gewünscht -> Expires 0, Kanal weg
    agent.beobachten(set())
    assert "Expires: 0" in cme.subscribe[-1]
    assert ereignisse[-1] == ("+4930274191283", None) and quelle[-1] is False


def test_presence_schalter_aus_kein_subscribe(monkeypatch):
    cme = _PresCme("202 Accepted", [])
    agent, ereignisse, _quelle = _pres_agent(monkeypatch, cme)

    class Anlage:
        def numbers(self):
            return [{"number": "21"}, {"number": "22"}]
    os.environ["PRAESENZ_CME"] = "0"
    assert sharedline.praesenz_cme_aktiv() is False
    agent.beobachten(sharedline.presence_nummern(Anlage(), {}, sharedline.praesenz_cme_aktiv()))
    time.sleep(0.3)
    assert cme.subscribe == [] and agent.presence_status() == []
    os.environ["PRAESENZ_CME"] = "1"
    assert sharedline.praesenz_cme_aktiv() is True
    assert sharedline.presence_nummern(Anlage(), {}, True) == {"21", "22"}
    os.environ.pop("PRAESENZ_CME")
    assert sharedline.praesenz_cme_aktiv() is True, "Standard an"


def test_presence_notify_fremder_dialog_wird_ignoriert(monkeypatch):
    cme = _PresCme("200 OK", [])
    agent, ereignisse, _quelle = _pres_agent(monkeypatch, cme)
    agent.beobachten({"+49"})
    sub = agent.pres["+49"]
    ereignisse.clear()          # das „unbekannt“ beim Anlegen zählt hier nicht
    body = (_PRES / "spricht.xml").read_text()
    for cid, tag in (("andere-call-id", sub.to_tag), (sub.call_id, "falsch")):
        agent._presence_notify(f"NOTIFY sip:x SIP/2.0\r\nFrom: <sip:x>;tag={tag}\r\nCall-ID: {cid}\r\n"
                               f"Event: presence\r\nSubscription-State: active\r\n\r\n{body}")
    assert ereignisse == []


def test_presence_403_ist_kein_zustand(monkeypatch):
    cme = _PresCme("403 Forbidden")
    agent, ereignisse, quelle = _pres_agent(monkeypatch, cme)
    agent.beobachten({"+4930274191283"})
    st = agent.presence_status()[0]
    assert st["state"] == "Fehler" and "403" in st["error"] and st["zustand"] is None
    assert ereignisse == [("+4930274191283", "unbekannt")] * 2   # beim Anlegen und nach dem Fehler, nie frei
    assert quelle in ([], [False]) and agent._cme_quelle is not True


def test_presence_keine_antwort_nach_drei_versuchen(monkeypatch):
    agent = sharedline.Agent("127.0.0.1", "127.0.0.1", 0)
    gesendet = []
    monkeypatch.setattr(agent, "_send", gesendet.append)

    class Nie:
        def __init__(self): pass
        def wait(self, _t): return False
        def set(self): pass
    monkeypatch.setattr(sharedline.threading, "Event", Nie)
    ereignisse = []
    agent.on_cme_gespraech = lambda n, z: ereignisse.append((n, z))
    agent.beobachten({"+49"})
    assert len(gesendet) == 3
    st = agent.presence_status()[0]
    assert st["state"] == "Fehler" and st["error"] == "Zeitüberschreitung" and st["zustand"] is None
    assert ereignisse == [("+49", "unbekannt")] * 2
    assert agent.pres["+49"].next > time.time()           # erst in einer Minute wieder


def test_presence_beendet_durch_cme_ist_unbekannt_und_wird_neu_abonniert(monkeypatch):
    spricht = (_PRES / "spricht.xml").read_text()
    cme = _PresCme("200 OK", [(spricht, "active;expires=600"), ("", "terminated;reason=timeout")])
    agent, ereignisse, quelle = _pres_agent(monkeypatch, cme)
    agent.beobachten({"+49"})
    assert _warte(lambda: len(ereignisse) >= 3), ereignisse
    assert ereignisse == [("+49", "unbekannt"), ("+49", "spricht"), ("+49", "unbekannt")]
    assert quelle[-1] is False
    s = agent.pres["+49"]
    assert s.next == 0.0 and s.to_tag == "", "sofort neu abonnieren, neuer Dialog"
    cme.bodies = []
    agent.beobachten({"+49"})                              # nächster check()
    assert len(cme.subscribe) == 2 and s.state == "aktiv"


def test_presence_closed_ist_unbekannt_nicht_frei(monkeypatch):
    frei = (_PRES / "frei.xml").read_text()
    closed = frei.replace("<basic>Open</basic>", "<basic>Closed</basic>")
    assert sharedline.parse_presence(closed) is None
    cme = _PresCme("200 OK", [(closed, "active;expires=600")])
    agent, ereignisse, _q = _pres_agent(monkeypatch, cme)
    agent.beobachten({"+49"})
    assert _warte(lambda: len(ereignisse) >= 2), ereignisse
    assert ereignisse == [("+49", "unbekannt"), ("+49", "unbekannt")]


class _Monkey:
    """Minimaler Ersatz für pytests monkeypatch (im Testimage ist pytest nicht da)."""

    def __init__(self):
        self.undo = []

    def setattr(self, obj, name, wert):
        self.undo.append((obj, name, getattr(obj, name)))
        setattr(obj, name, wert)

    def zurueck(self):
        for obj, name, alt in reversed(self.undo):
            setattr(obj, name, alt)


if __name__ == "__main__":
    import inspect
    for n, f in list(globals().items()):
        if n.startswith("test_"):
            par = list(inspect.signature(f).parameters)
            if par == []:
                f()
            elif par == ["monkeypatch"]:
                m = _Monkey()
                try:
                    f(m)
                finally:
                    m.zurueck()
            else:
                print(f"übersprungen: {n}")
    print("alle ok")
