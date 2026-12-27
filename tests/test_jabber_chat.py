"""Chat und Anwesenheit in Jabber (jabber_chat.py) mit nachgebautem Jabber: SOAP über HTTPS und XMPP über TLS durch den
Dienst „cisco“, Nachrichten in beide Richtungen, Kontakte, Anwesenheit, Zugang, kaputte Eingaben."""
import base64
import contextlib
import http.client
import io
import os
import pathlib
import re
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import types
from xml.etree import ElementTree as ET

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from flask import Flask  # noqa: E402
from werkzeug.serving import make_server  # noqa: E402

import chat  # noqa: E402
import chat_web  # noqa: E402
import cisco_dienst  # noqa: E402
import jabber  # noqa: E402
import jabber_chat  # noqa: E402
import jabber_sso  # noqa: E402
import praesenz  # noqa: E402
import telefondienst  # noqa: E402

fehler = 0


def check(ok, text):
    global fehler
    print(("ok      " if ok else "FEHLER  ") + text, file=sys.__stdout__, flush=True)
    fehler += not ok


ordner = pathlib.Path(tempfile.mkdtemp())
cfg = pathlib.Path(tempfile.mkdtemp())
geraete = {n: {"number": nr, "password": f"Geraet{n}12345", "art": "telefon", "cisco": {"modell": "jabber", "mac": "CSF" + n.upper()}}
           for n, nr in (("Anna", "21"), ("Bea", "22"))}
geraete["iPhone"] = {"number": "23", "password": "x", "art": "ios"}
geraete["Tisch"] = {"number": "24", "password": "x", "art": "telefon"}
dok = {"telrise-users": {"users": {"anna@example.net": {"name": "Anna <A> & Söhne", "numbers": ["21"]}, "bea@example.net": {"name": "Bea B", "numbers": ["22"]},
                                   "carl@example.net": {"name": "Carl C", "numbers": ["23"]}, "weg@example.net": {"name": "Weg", "numbers": ["24"], "gesperrt": True}}},
       "jabber": {"chat": True}}


class DB:
    def get(self, k, d=None):
        import copy
        return copy.deepcopy(dok.get(k, d))

    def put(self, k, v):
        dok[k] = v


db = DB()
nummern = [{"number": "21", "name": "Anna"}, {"number": "22", "name": "Bea"}, {"number": "23", "name": "Carl"}, {"number": "24", "name": "Flur"}]
app = Flask("t")
app.secret_key = "nur-im-test"
an = types.SimpleNamespace(geheim=1, numbers=lambda: nummern, db=db)
pz = praesenz.Praesenz(db, lambda: nummern, None)
pz.quelle_status("ami", True)
red = types.SimpleNamespace(anderer_dient=False)
ereignisse = []
app.config.update(PHONEAPP_MOBILE={"mobiles": lambda: geraete}, VOICEMAIL={"boxes": lambda nr: [], "messages": lambda b: []}, ANLAGE=an, PRAESENZ=pz, REDUNDANZ=red)
ausgabe = io.StringIO()
with contextlib.redirect_stdout(ausgabe):
    chat_web.register(app, db, cfg, cfg, lambda n, e: ereignisse.append((n, e)), lambda *a: None, lambda: geraete, lambda: set(), demo=True)
jabber.register(app, an)
C, JC = app.config["CHAT"], app.config["JABBER_CHAT"]
sys.stdout = ausgabe               # Protokoll mitlesen: Texte und Adressen dürfen nicht darin stehen

# ---- Aufbau wie im Betrieb: Dienst cisco (TLS) -> telrise ----
subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes", "-keyout", ordner / "k.pem",
                "-out", ordner / "c.pem", "-days", "2", "-subj", "/CN=localhost"], check=True, capture_output=True)
jabber.ablegen(ordner, ((ordner / "c.pem").read_text(), (ordner / "k.pem").read_text()))
web = make_server("127.0.0.1", 0, telefondienst.NurTelefone(app.wsgi_app, {"127.0.0.1"}), threaded=True)
threading.Thread(target=web.serve_forever, daemon=True).start()
(ordner / ".telefondienst").write_text(f"127.0.0.1:{web.server_port}\n")
os.environ["HOST_IP"] = "127.0.0.1"
jabber_chat.dienst_starten(JC, 0, ordner, 0.2)
d = cisco_dienst.Dienst(ordner, "127.0.0.1", 0, 0, abgeben=False)
d.uds_port = d.vm_port = d.chat_port = 0
d.log = lambda z: print(z)
d.start()


def warten(f, s=8):
    ende = time.monotonic() + s
    while time.monotonic() < ende:
        if (w := f()):
            return w
        time.sleep(0.05)
    return f()


check(warten(lambda: d._chat is not None and d.chat_port, 12), "Dienst lauscht für den Chat")
ctx = ssl._create_unverified_context()
E, S = "{urn:cisco:epas:soap}", "{http://schemas.xmlsoap.org/soap/envelope/}"


def soap(inhalt, sitzung="", fassung="v80", kopf=None, stuecke=False):
    c = http.client.HTTPSConnection("127.0.0.1", d.uds_port, context=ctx, timeout=10)
    text = (f'<?xml version="1.0" encoding="UTF-8"?><SOAP-ENV:Envelope xmlns:SOAP-ENV="{S[1:-1]}" xmlns:ns1="{E[1:-1]}">'
            + (f"<SOAP-ENV:Header><ns1:session-key>{sitzung}</ns1:session-key></SOAP-ENV:Header>" if sitzung else "")
            + f"<SOAP-ENV:Body>{inhalt}</SOAP-ENV:Body></SOAP-ENV:Envelope>").encode()
    c.request("POST", f"/EPASSoap/service/{fassung}", iter([text[:50], text[50:]]) if stuecke else text,
              {"Host": "localhost:8443", "Content-Type": "text/xml", **(kopf or {})}, encode_chunked=stuecke)
    r = c.getresponse()
    body = r.read()
    return r.status, ET.fromstring(body).find(S + "Body") if body.startswith(b"<?xml") else body


def login(wer, wort, art="USERNAME_PASSWORD", **kw):
    st, b = soap(f'<ns1:login force="true" client-type="x" client-version="1" auth-type="{art}"><ns1:username>{wer}</ns1:username>'
                 f"<ns1:password>{wort}</ns1:password></ns1:login>", **kw)
    return b.findtext(f"{E}login-resp/{E}success/{E}session-key") if st == 200 else st


class Jabber:
    """So wenig Client wie nötig, liest wie gloox Element für Element"""

    def __init__(self, token, mech="CISCO-VTG-TOKEN", res="jabber_1", kontakte=True, zeigen=True, roh=False, mdm=""):
        s = socket.create_connection(("127.0.0.1", d.chat_port), timeout=8)
        self.s, self.puffer, self.id = s, "", 0
        self.raus(self.KOPF)
        assert "<starttls" in self.bis("</stream:features>")
        self.raus("<starttls xmlns='urn:ietf:params:xml:ns:xmpp-tls'/>")
        self.bis("/>")
        self.s = ctx.wrap_socket(s, server_hostname="localhost")
        self.raus(self.KOPF)
        self.angebot = self.bis("</stream:features>")
        self.raus(f"<auth xmlns='urn:ietf:params:xml:ns:xmpp-sasl' mechanism='{mech}'{" jid='x' primarynode='' secondarynode=''" if roh else ''}>{token.decode() if roh else base64.b64encode(token).decode()}</auth>")
        self.ok = "<success" in self.bis("(?:<success[^>]*/>|</failure>)")
        if not self.ok:
            return
        self.raus(self.KOPF)
        self.merkmale = self.bis("</stream:features>")
        if mdm:                                      # wie Jabber: gleich nach den Merkmalen, vor bind
            self.raus("<enable xmlns='http://protocols.cisco.com/mdm:1'/>")
            assert "<enabled" in self.bis("<enabled[^>]*/>")
        self.jid = self.iq("set", f"<bind xmlns='urn:ietf:params:xml:ns:xmpp-bind'><resource>{res}</resource></bind>").findtext(".//{*}jid")
        self.iq("set", "<session xmlns='urn:ietf:params:xml:ns:xmpp-session'/>")
        self.kontakte = {i.get("jid"): i for i in self.iq("get", "<query xmlns='jabber:iq:roster'/>").iter("{jabber:iq:roster}item")} if kontakte else {}
        if zeigen:
            self.raus(f"<presence><priority>5</priority><c xmlns='http://jabber.org/protocol/caps' node='http://protocols.cisco.com/jabber?v=15.3.1&amp;p={mdm or chr(120)}' ver='y'/></presence>")

    KOPF = "<?xml version='1.0' ?><stream:stream to='example.net' xmlns='jabber:client' xmlns:stream='http://etherx.jabber.org/streams' xml:lang='en' version='1.0'>"

    def raus(self, t):
        self.s.sendall(t.encode())

    def bis(self, muster, s=8):
        self.s.settimeout(s)
        while not (m := re.search(muster, self.puffer, re.S)):
            daten = self.s.recv(65536)
            if not daten:
                raise EOFError(self.puffer[-300:])
            self.puffer += daten.decode()
        aus, self.puffer = self.puffer[:m.end()], self.puffer[m.end():]
        return aus

    def holen(self, s=3):
        """nächstes Element; Pings beantwortet es selbst"""
        ende = time.monotonic() + s
        while True:
            p = self.puffer.lstrip()
            m = re.match(r"<([a-z:]+)[^>]*?(/)?>", p)
            z = m and (m.end() if m.group(2) else (p.find(f"</{m.group(1)}>") + len(m.group(1)) + 3 if f"</{m.group(1)}>" in p else 0))
            if z and not m.group(2):                 # <presence> im <presence>: bis zum passenden Ende
                while z and len(re.findall(f"<{m.group(1)}[ >]", p[:z])) > p[:z].count(f"</{m.group(1)}>"):
                    z = p.find(f"</{m.group(1)}>", z) + len(m.group(1)) + 3 if f"</{m.group(1)}>" in p[z:] else 0
            if z:
                self.puffer = p[z:]
                el = ET.fromstring(f"<r xmlns='jabber:client' xmlns:stream='http://etherx.jabber.org/streams'>{p[:z]}</r>")[0]
                if el.tag.endswith("}iq") and el.get("type") == "get" and el.find("{urn:xmpp:ping}ping") is not None:
                    self.raus(f"<iq type='result' id='{el.get('id')}'/>")
                    continue
                return el
            rest = ende - time.monotonic()
            if rest <= 0:
                return None
            self.s.settimeout(rest)
            try:
                daten = self.s.recv(65536)
            except (TimeoutError, OSError):
                return None
            if not daten:
                return None
            self.puffer += daten.decode()

    def suche(self, f, s=4):
        ende = time.monotonic() + s
        while (rest := ende - time.monotonic()) > 0:
            el = self.holen(rest)
            if el is None:
                return None
            if f(el):
                return el
        return None

    def iq(self, typ, inhalt, an=""):
        self.id += 1
        self.raus(f"<iq type='{typ}' id='q{self.id}'{f' to={chr(39)}{an}{chr(39)}' if an else ''}>{inhalt}</iq>")
        return self.suche(lambda e: e.get("id") == f"q{self.id}")

    def nachricht(self, s=4):
        return self.suche(lambda e: e.tag.endswith("}message") and e.find("{jabber:client}body") is not None, s)

    def zustand(self, jid, s=4):
        return self.suche(lambda e: e.tag.endswith("}presence") and (e.get("from") or "").split("/")[0] == jid, s)


def zeigt(e):
    return None if e is None else (e.get("type", ""), e.findtext("{jabber:client}show") or "", e.findtext("{jabber:client}status") or "")


def vtg(jid, wort):
    return f"userid={jid}\0token={wort}".encode()


def token_fuer(wer, wort):
    k = login(wer, wort)
    b = soap("<ns1:get-onetime-password/>", k)[1]
    return b.findtext(f"{E}get-onetime-password-resp/{E}success/{E}password")


# ---- SOAP ----
k = login("anna@example.net", "GeraetAnna12345")
check(isinstance(k, str) and k, "Anmeldung mit Kennwort")
check(login("anna@example.net", "falsch") is None, "falsches Kennwort abgelehnt")
check(login("anna@example.net", jabber_sso.token("Anna", "GeraetAnna12345"), "USERNAME_OAUTHTOKEN") == k, "Anmeldung mit Token der Anmeldeseite")
check(login("anna@example.net", "", "USERNAME_OAUTHTOKEN", kopf={"Authorization": "Bearer " + jabber_sso.token("Anna", "GeraetAnna12345")}) == k, "Token in der Kopfzeile")
check(login("anna@example.net", "GeraetAnna12345", stuecke=True) == k, "Anfrage in Stücken")
check(login("anna@example.net", "GeraetAnna12345", fassung="v99") == 404, "unbekannte Fassung")
st, b = soap("<ns1:get-all-config><ns1:system-config/><ns1:user-config/><ns1:im-domains/></ns1:get-all-config>", k, "v105")
r = b.find(E + "get-all-config-resp")
werte = {p.get("name"): p.text for p in r.iter(E + "property")}
check(werte["Presence.IMAddress"] == "anna@example.net" and werte["Presence.Domain"] == "example.net" and werte["Presence.Primary.Address"] == "localhost", "Einstellungen")
check([x.get("name") for x in r.iter(E + "domain")] == ["example.net"] and r.find(E + "get-contact-info-resp") is None, "nur das Gefragte, Domains")
check(soap("<ns1:get-system-config/>", k)[1].find(f"{E}get-system-config-resp/{E}property") is not None, "Einstellungen einzeln")
for schl in ("", "Anna." + "0" * 40, jabber_sso.token("Anna", "GeraetAnna12345")):
    st, b = soap("<ns1:get-onetime-password/>", schl)
    check(st == 500 and "Invalid session-key" in b.findtext(f"{S}Fault/faultstring"), "ohne gültige Sitzung kein Einmal-Kennwort")
check(soap("<!DOCTYPE a>")[0] == 500, "DTD abgelehnt")
S1, S = S, "{http://www.w3.org/2003/05/soap-envelope}"
check(login("anna@example.net", "GeraetAnna12345") == k and soap("<ns1:get-system-config/>", k)[1] is not None, "SOAP 1.2")
S = S1

# ---- XMPP ----
A = Jabber(vtg("anna@example.net", token_fuer("anna@example.net", "GeraetAnna12345")))
check(A.ok and A.jid == "anna@example.net/jabber_1" and "CISCO-VTG-TOKEN" in A.angebot, "Anmeldung mit Einmal-Kennwort")
check(set(A.kontakte) == {"bea@example.net", "carl@example.net", "24@example.net"}, "Kollegen als Kontakte")
check(A.kontakte["bea@example.net"].get("name") == "Bea B" and A.kontakte["24@example.net"].get("name") == "Flur", "Namen der Kontakte")
B = Jabber(b"n,a=bea@example.net,\x01auth=Bearer " + jabber_sso.token("Bea", "GeraetBea12345").encode() + b"\x01\x01", "OAUTHBEARER")
check(B.ok and B.jid.startswith("bea@example.net/"), "Anmeldung mit Token (OAUTHBEARER)")
check(B.kontakte["anna@example.net"].get("name") == "Anna <A> & Söhne", "Sonderzeichen im Namen")
b3 = Jabber(jabber_sso.token("Bea", "GeraetBea12345").encode(), "OAUTHBEARER", res="roh", zeigen=False, roh=True)
check(b3.ok, "Anmeldung mit unverpacktem Token, wie Jabber für den Mac es schickt")
b3.s.close()
check(not Jabber(b"Bea." + b"0" * 40, "OAUTHBEARER", roh=True).ok, "falsches unverpacktes Token abgelehnt")
for t in (vtg("anna@example.net", "x" * 43), b"Anna." + b"0" * 40, b"", b"\xff\x00"):
    check(not Jabber(t).ok, "falsches Token abgelehnt")

# Anwesenheit
check(zeigt(A.zustand("bea@example.net")) == ("", "", ""), "Bea ist da")
pz.gespraech("ami", "22", "k1", "spricht")
check(zeigt(A.zustand("bea@example.net")) == ("", "away", "Am Telefon"), "Bea telefoniert")
B.raus("<presence><show>dnd</show><status>Nicht &lt;jetzt&gt;</status></presence>")
pz.gespraech("ami", "22", "k1", None)
check(warten(lambda: zeigt(A.zustand("bea@example.net")) == ("", "dnd", "Nicht <jetzt>")), "eigener Zustand aus Beas Jabber")
pz.setze_unsichtbar("22", True)
check(zeigt(A.zustand("bea@example.net")) == ("unavailable", "", ""), "unsichtbar")
pz.setze_unsichtbar("22", False)

jetzt = time.time()
pz.kalender_intervalle("21", "t", [(jetzt - 60, jetzt + 600)])
JC.praesenz_neu()
eigen = lambda: A.suche(lambda e: e.tag.endswith("}presence") and e.get("from") == "anna@example.net/composed")  # noqa: E731
R = "{urn:cisco:params:xml:ns:pidf:rpid}"
taten = lambda e: [x.tag.replace(R, "") for x in e.find("{urn:ietf:params:xml:ns:pidf}presence/" + R + "person/" + R + "activities")]  # noqa: E731
e = eigen()
check(zeigt(e) == ("", "away", "In einem Termin") and taten(e) == ["away"]
      and e.findtext("{urn:ietf:params:xml:ns:pidf}presence/" + R + "person/" + R + "note") == "In einem Termin", "eigener Termin im eigenen Jabber")
pz.kalender_weg("21", "t")
JC.praesenz_neu()
e = eigen()
check(zeigt(e) == ("", "", "") and taten(e) == ["available"], "danach wieder der eigene Status")

# Nachrichten
A.raus("<message to='bea@example.net/telrise' type='chat' id='m1'><body>Grüße &lt;b&gt; &amp; 😀</body><html xmlns='http://jabber.org/protocol/xhtml-im'><body xmlns='http://www.w3.org/1999/xhtml'>x</body></html></message>")
m = B.nachricht()
check(m is not None and m.findtext("{jabber:client}body") == "Grüße <b> & 😀" and m.get("from") == "anna@example.net/telrise", "Jabber an Jabber")
B.holen(0.5)                       # beantwortet den Ping nach der Nachricht
check(warten(lambda: C.abholen("21", 0)["nachrichten"][0]["zugestellt"]), "zugestellt, sobald Beas Jabber sie hat")
B.raus("<message to='anna@example.net' type='chat'><composing xmlns='http://jabber.org/protocol/chatstates'/></message>")
check(warten(lambda: C.abholen("21", 0)["nachrichten"][0]["gelesen"]), "gelesen, sobald Bea tippt")
check(A.suche(lambda e: e.find("{http://jabber.org/protocol/chatstates}composing") is not None) is not None, "Anna sieht, dass Bea tippt")
A.raus("<message to='carl@example.net' type='chat' id='m2'><body>an die App</body></message>")
check(warten(lambda: any(x["text"] == "an die App" for x in C.abholen("23", 0)["nachrichten"])) and any(n == "23" for n, _ in ereignisse), "Jabber an die App")
c = app.test_client()
r = c.post("/client/v1/chat", json={"ext": "23", "an": "21", "text": "aus der App\nzweite Zeile", "device": "iPhone"})
m = A.nachricht()
check(r.json["ok"] and m is not None and m.findtext("{jabber:client}body") == "aus der App\nzweite Zeile" and m.get("from") == "carl@example.net/telrise", "App an Jabber")
check({z["nummer"] for z in c.get("/client/v1/chat/ziele?ext=23").json["ziele"]} == {"21", "22"}, "Jabber als Ziel in der App, Tischtelefon nicht")
for an_, grund in (("24@example.net", "keine App"), ("wer@fremd.example", "interne"), ("anna@example.net", "sich selbst"), ("bea@example.net", "zu lang")):
    A.raus(f"<message to='{an_}' type='chat' id='f'><body>{'x' * (2001 if grund == 'zu lang' else 1)}</body></message>")
    f = A.suche(lambda e: e.get("type") == "error" and e.tag.endswith("}message"))
    check(f is not None and grund in f.findtext(".//{urn:ietf:params:xml:ns:xmpp-stanzas}text"), f"abgelehnt mit Grund: {grund}")
A.raus("<message to='raum@example.net' type='groupchat'><body>x</body></message>")
check(A.suche(lambda e: e.get("type") == "error") is not None, "Gruppe abgelehnt")

# Neu verbinden: Verpasstes kommt, sonst nichts doppelt
A.s.close()
check(warten(lambda: not JC.geraete or all(s.nr != "21" for s in JC.sitzungen)), "Verbindung weg")
c.post("/client/v1/chat", json={"ext": "23", "an": "21", "text": "verpasst", "device": "iPhone"})
A = Jabber(vtg("x", token_fuer("Anna", "GeraetAnna12345")))
m = A.nachricht()
check(m is not None and m.findtext("{jabber:client}body") == "verpasst" and A.nachricht(1) is None, "nur die verpasste Nachricht")
A2 = Jabber(vtg("x", token_fuer("Anna", "GeraetAnna12345")))
check(A.suche(lambda e: e.tag.endswith("}error")) is not None and A2.nachricht(1) is None, "gleiche Ressource ersetzt die alte Verbindung")
A = A2

# Zweiter Rechner mit demselben Gerät: Verlauf, Kopien, gelesen (MDM)
def mdm(j, art, s=4):
    e = j.suche(lambda e: e.get("subtype") == "mdm:" + art, s)
    return None if e is None else (e, e.find("{jabber:client}message"))
c.post("/client/v1/chat/gelesen", json={"ext": "21", "mit": "23", "bis": C.stand})
W = Jabber(vtg("x", token_fuer("Anna", "GeraetAnna12345")), res="jabber_77", mdm="win")
check("<mdm xmlns=" in W.merkmale, "Abgleich angeboten")
alles = []
while (x := W.suche(lambda e: e.tag.endswith("}message"), 1.5)) is not None:
    alles.append(x)
texte = [x.findtext(".//{jabber:client}body") for x in alles if x.get("subtype") != "mdm:read"]
check(texte == ["Grüße <b> & 😀", "an die App", "aus der App\nzweite Zeile", "verpasst"], "neues Jabber bekommt den Verlauf in der richtigen Reihenfolge")
x = alles[0]; i = x.find("{jabber:client}message")
check(x.get("subtype") == "mdm:sent" and x.get("from") == "anna@example.net" and x.get("to") == W.jid and i.get("from") == "anna@example.net/telrise"
      and i.get("to") == "bea@example.net" and i.find("{urn:xmpp:delay}delay") is not None, "selbst Geschriebenes als Kopie")
check([x.find("{jabber:client}message").get("to") for x in alles if x.get("subtype") == "mdm:read"] == ["carl@example.net"], "schon Gelesenes gilt als gelesen")
A.raus("<message to='bea@example.net' type='chat'><body>vom Mac</body></message>")
e, i = mdm(W, "sent")
check(i.findtext("{jabber:client}body") == "vom Mac" and A.nachricht(1) is None, "am einen geschrieben, am anderen zu sehen")
W.raus("<message to='bea@example.net' type='chat'><body>von Windows</body></message>")
check(B.suche(lambda e: e.findtext("{jabber:client}body") == "von Windows") is not None and mdm(W, "sent", 1.5) is None, "nicht zurück an den, der schrieb")
c.post("/client/v1/chat", json={"ext": "21", "an": "22", "text": "aus Annas App", "device": "AnnaApp"})
check(mdm(W, "sent")[1].findtext("{jabber:client}body") == "aus Annas App", "in der App geschrieben, in Jabber zu sehen")
c.post("/client/v1/chat", json={"ext": "23", "an": "21", "text": "neu", "device": "iPhone"})
check(W.nachricht() is not None and A.nachricht() is not None, "beide bekommen Neues")
c.post("/client/v1/chat/gelesen", json={"ext": "21", "mit": "23", "bis": C.stand})
check(mdm(W, "read")[1].get("to") == "carl@example.net", "in der App gelesen")
c.post("/client/v1/chat", json={"ext": "23", "an": "21", "text": "neu 2", "device": "iPhone"})
W.nachricht()
W.raus("<message to='carl@example.net' from='x' type='chat' subtype='mdm:read' uuid='u'><delay xmlns='urn:xmpp:delay' stamp='2026-12-25T10:00:00.000Z'/></message>")
check(warten(lambda: C.abholen("21", 0)["nachrichten"][-1]["gelesen"]), "in Jabber gelesen")
W.holen(0.5)
W.s.close()
check(warten(lambda: all(s.ressource != "jabber_77" for s in JC.sitzungen)), "Windows weg")
W = Jabber(vtg("x", token_fuer("Anna", "GeraetAnna12345")), res="jabber_78", mdm="win")
check(W.suche(lambda e: e.tag.endswith("}message"), 1.5) is None, "nach dem Neustart nichts doppelt")

# Adressen draußen
class Xmpp:
    def an(self): return True
    def wecken(self): pass
    def ausgehend(self, nr, an_):
        if an_.endswith("gesperrt.example"):
            raise chat.ChatFehler("Diese Domain ist nicht erlaubt.")
        return an_, "anna@telrise.example"
app.config["XMPP"] = Xmpp()
W.raus("<message to='echo\\40fremd.example@example.net' type='chat'><body>hallo draußen</body></message>")
check(warten(lambda: C.abholen("21", 0)["nachrichten"][-1]["an"] == "echo@fremd.example"), "Adresse aus der Suche, eigene Domain angehängt")
check(mdm(A, "sent", 1) is None and W.suche(lambda e: e.get("type") == "set" and e.find(".//{jabber:iq:roster}item").get("jid") == "echo@fremd.example") is not None, "Partner draußen steht in der Kontaktliste")
C.senden("echo@fremd.example", "21", "zurück", "anna@telrise.example")
app.config["CHAT_EREIGNIS"](["21"])
check(W.nachricht().get("from") == "echo\\40fremd.example@example.net/telrise" and A.nachricht().get("from") == "echo@fremd.example/telrise", "Antwort in derselben Unterhaltung")
f = lambda w: [e["id"] for e in jabber.fremder(app, "21", {"name": w})]  # noqa: E731
check(f("Echo@Fremd.example") == ["echo@fremd.example"] and f("echo@fremd") == f("a@gesperrt.example") == f("echo") == f('"x"@a.example') == [], "Suche nach einer Adresse draußen")
A.iq("set", "<query xmlns='jabber:iq:roster'><item jid='echo@fremd.example' subscription='remove'/></query>")
W.s.close()
del app.config["XMPP"]

# Kontakte
A.raus("<iq type='set' id='k1'><query xmlns='jabber:iq:roster'><item jid='Neu@Fremd.example' name='Neu &amp; fremd'><group>A&lt;B</group></item></query></iq>")
p = A.suche(lambda e: e.get("type") == "set" and e.find(".//{jabber:iq:roster}item").get("jid") == "neu@fremd.example")
check(p is not None and p.find(".//{jabber:iq:roster}item").get("subscription") == "none", "fremder Kontakt ohne Anwesenheit")
A.iq("set", "<query xmlns='jabber:iq:roster'><item jid='24@example.net' subscription='remove'/></query>")
liste = {i.get("jid"): i for i in A.iq("get", "<query xmlns='jabber:iq:roster'/>").iter("{jabber:iq:roster}item")}
check(set(liste) == {"bea@example.net", "carl@example.net", "neu@fremd.example"} and liste["neu@fremd.example"].findtext("{jabber:iq:roster}group") == "A<B", "Kontakte gespeichert")
# Gruppen der Kontaktliste: derselbe Stand in Jabber und in den Apps
def gruppe(jid): return next(i for i in A.iq("get", "<query xmlns='jabber:iq:roster'/>").iter("{jabber:iq:roster}item") if i.get("jid") == jid).findtext("{jabber:iq:roster}group")
A.iq("set", "<query xmlns='jabber:iq:roster'><item jid='bea@example.net' name='Bea'><group>Kollegen</group><group>Vertrieb</group></item></query>")
check(pz.gruppen("21") == {"22": "Vertrieb"} and gruppe("bea@example.net") == "Vertrieb", "Gruppe aus Jabber gilt in den Apps")
pz.setze_gruppe("21", ["23"], "Lager")
check(A.suche(lambda e: e.get("type") == "set" and any(i.get("jid") == "carl@example.net" and i.findtext("{jabber:iq:roster}group") == "Lager" for i in e.iter("{jabber:iq:roster}item"))) is not None, "Gruppe aus der App kommt in Jabber an")
pz.gruppe_umbenennen("21", "Vertrieb", "")
A.iq("set", "<query xmlns='jabber:iq:roster'><item jid='carl@example.net' name='Carl'><group>Kollegen</group></item></query>")
check(pz.gruppen("21") == {} and gruppe("bea@example.net") == gruppe("carl@example.net") == "Kollegen", "Gruppen wieder weg")
dok["jabber-kontakte"]["21"].pop("gruppen_da"); dok["jabber-kontakte"]["21"]["kontakte"]["bea@example.net"]["gruppen"] = ["Alt"]
check(gruppe("bea@example.net") == "Alt" and pz.gruppen("21") == {"22": "Alt"}, "früher in Jabber angelegte Gruppen werden übernommen")
pz.gruppe_umbenennen("21", "Alt", "")
check(gruppe("bea@example.net") == "Kollegen", "aufgelöste kommt nicht wieder")
pz.setze_titel("Familie")
check(gruppe("bea@example.net") == "Familie", "eigener Name der Liste")
A.iq("set", "<query xmlns='jabber:iq:roster'><item jid='bea@example.net' name='Bea'><group>Familie</group></item></query>")
check(pz.gruppen("21") == {}, "er ist keine eigene Gruppe")
pz.setze_titel("")
# Haken „Verfügbarkeit anzeigen“ und neue Anschlüsse: ohne neue Anmeldung
def geaendert(jid, abo):
    return A.suche(lambda e: e.get("type") == "set" and any(i.get("jid") == jid and i.get("subscription") == abo for i in e.iter("{jabber:iq:roster}item"))) is not None
def namen(): return {i.get("jid") for i in A.iq("get", "<query xmlns='jabber:iq:roster'/>").iter("{jabber:iq:roster}item")}
pz.setze_verborgen("23", True)
check(geaendert("carl@example.net", "remove") and "carl@example.net" not in namen(), "ausgeblendet: aus der Kontaktliste")
pz.setze_verborgen("23", False)
check(geaendert("carl@example.net", "both") and "carl@example.net" in namen(), "eingeblendet: wieder da")
nummern.append({"number": "25", "name": "Neu"})
pz._nr_lesen(); pz.tick()
check(geaendert("25@example.net", "both"), "neuer Anschluss kommt dazu")
nummern.pop()
pz._nr_lesen(); pz.tick()
check(geaendert("25@example.net", "remove") and "24@example.net" not in namen(), "gelöschter Anschluss weg, selbst entfernter bleibt weg")
A.iq("set", "<query xmlns='jabber:iq:private'><x xmlns='a:b' n='1'><y>ä&lt;</y></x></query>")
x = A.iq("get", "<query xmlns='jabber:iq:private'><x xmlns='a:b'/></query>").find(".//{a:b}x")
check(x.get("n") == "1" and x.findtext("{a:b}y") == "ä<", "Ablage kommt zurück")
v = A.iq("get", "<vCard xmlns='vcard-temp'/>", "bea@example.net").find("{vcard-temp}vCard")
check(v.findtext("{vcard-temp}FN") == "Bea B" and v.findtext(".//{vcard-temp}NUMBER") == "22", "Visitenkarte")
check(A.iq("get", "<query xmlns='http://jabber.org/protocol/disco#info'/>", "example.net").find(".//{*}feature") is not None, "Fähigkeiten")
check(A.iq("get", "<x xmlns='gibt:es:nicht'/>").get("type") == "error", "Unbekanntes mit Fehler beantwortet")
check(A.iq("set", "<query xmlns='jabber:iq:privacy'><list name='a'><item type='jid' value='x@y' action='deny' order='1'/></list></query>").get("type") == "error", "Sperren wird abgelehnt")
check(JC.teilnehmer("bea") == JC.teilnehmer("bea\\40example.net@example.net") == JC.teilnehmer("+22@example.net") == "22" or JC.teilnehmer("bea\\40example.net@example.net") == "22", "Schreibweisen der Adresse")

# Kaputtes
for boese in ("<!DOCTYPE x [<!ENTITY a 'b'>]>", "<message><body>x</message>", "<message>" + "<a>" * 60, "<message><body>" + "x" * 300000):
    b2 = Jabber(vtg("x", token_fuer("Bea", "GeraetBea12345")), res="boese", kontakte=False, zeigen=False)
    try:
        b2.raus(boese)
        ende = b2.suche(lambda e: e.tag.endswith("}error"), 4)
        check(ende is not None or b2.holen(1) is None, f"beendet die Verbindung: {boese[:24]}")
    except OSError:
        check(True, f"beendet die Verbindung: {boese[:24]}")
check(A.iq("get", "<ping xmlns='urn:xmpp:ping'/>").get("type") == "result", "die anderen laufen weiter")
s = socket.create_connection(("127.0.0.1", d.chat_port), timeout=5)
s.sendall(b"GET / HTTP/1.1\r\n\r\n" + b"x" * 9000)
try:
    check(s.recv(10) == b"", "kein XMPP: Verbindung zu")
except OSError:
    check(True, "kein XMPP: Verbindung zu")

# Server geht während der Anmeldung in Bereitschaft: ohne <failure/> trennen, sonst gibt Jabber auf
class Halb(Jabber):
    def bis(self, muster, s=8):
        aus = super().bis(muster, s)
        if "<mechanism>" in aus:
            red.anderer_dient = True
        return aus
try:
    h = Halb(vtg("x", token_fuer("Anna", "GeraetAnna12345")), res="jabber_halb")
    check(False, "in Bereitschaft: keine Antwort auf die Anmeldung")
except (EOFError, OSError) as e:
    check("failure" not in str(e), "in Bereitschaft: getrennt ohne Ablehnung")
red.anderer_dient = False

# Server in Bereitschaft, ausgeschaltet
red.anderer_dient = True
JC.praesenz_neu()
check(warten(lambda: not JC.sitzungen) and login("anna@example.net", "GeraetAnna12345") == 503, "in Bereitschaft: getrennt und 503")
check(warten(lambda: d._chat is None, 12), "Dienst lauscht nicht mehr")
red.anderer_dient = False
dok["jabber"] = {"chat": False}
check(login("anna@example.net", "GeraetAnna12345") == 404 and JC.geraete("21") == [], "ausgeschaltet")
check(c.post("/client/v1/chat", json={"ext": "23", "an": "21", "text": "x"}).status_code == 400, "dann ist ein Jabber kein Ziel für die App")

datei = jabber.dateien("vm.example", "cup.example")
for n in datei:
    ET.fromstring(datei[n])
check("<PresenceServerAddress>cup.example<" in datei["jabber-config.xml"] and ET.fromstring(datei["SPDefault.cnf.xml"]).findtext("IMandPresence/Primary/Address") == "cup.example"
      and ET.fromstring(datei["SPDefault.cnf.xml"]).findtext("IMandPresence/Primary/ProductType") == "Unified CM (IM and Presence)", "Server in den Dateien")
check(ET.fromstring(datei["jabber-config.xml"]).findtext("Options/CalendarIntegrationType") == "0" and ET.fromstring(datei["jabber-config.xml"]).findtext("Policies/Meetings_Enabled") == "false", "kein Reiter Besprechungen")
kal = ET.fromstring(jabber.dateien("vm.example", "", True)["jabber-config.xml"])
check((kal.findtext("Options/CalendarIntegrationType"), kal.findtext("Policies/Meetings_Enabled")) == ("1", "true"), "Kalender eingeschaltet")
check("Presence" not in "".join(jabber.dateien("vm.example").values()), "ohne Chat bleiben sie wie bisher")
log = ausgabe.getvalue()
check(not any(t in log for t in ("Grüße", "aus der App", "verpasst", "@example.net", "GeraetAnna", k)), "keine Texte, Adressen und Kennwörter im Protokoll")
if fehler or "Traceback" in log:
    print(log, file=sys.__stdout__)
sys.__stdout__.flush()
os._exit(1 if fehler else 0)
