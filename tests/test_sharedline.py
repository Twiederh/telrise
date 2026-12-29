import re
import os
import socket
import threading
import time

import sharedline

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
