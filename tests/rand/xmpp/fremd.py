"""Probelauf XMPP: fremder Server b.example.net (Standard-Prosody) mit Benutzer bob, der empfängt, quittiert und auf Auftrag sendet"""
import base64, json, re, socket, subprocess, time
from pathlib import Path
from xml.sax.saxutils import quoteattr, escape
A = Path("/austausch")
Path("/etc/prosody/prosody.cfg.lua").write_text('''
modules_enabled = { "roster", "saslauth", "tls", "dialback", "disco" }
c2s_require_encryption = false
allow_unencrypted_plain_auth = true
s2s_require_encryption = true
s2s_secure_auth = false
log = { { levels = { min = "info" }, to = "console" } }
certificates = "/etc/prosody/certs"
VirtualHost "b.example.net"
  ssl = { certificate = "/etc/prosody/certs/b.pem"; key = "/etc/prosody/certs/b.key" }
''')
subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", "/etc/prosody/certs/b.key", "-out",
                "/etc/prosody/certs/b.pem", "-days", "3", "-subj", "/CN=b.example.net", "-addext", "subjectAltName=DNS:b.example.net"], check=True, capture_output=True)
subprocess.run("chown -R prosody /etc/prosody /var/lib/prosody; mkdir -p /run/prosody; chown prosody /run/prosody", shell=True, check=True)
subprocess.Popen(["prosody", "-F"], user="prosody", group="prosody", cwd="/")
time.sleep(3)
subprocess.run(["prosodyctl", "register", "bob", "b.example.net", "geheim"], check=True)
s = socket.create_connection(("127.0.0.1", 5222))
log = open(A / "fremd.log", "a")


def raus(t):
    s.sendall(t.encode())


KOPF = "<stream:stream to='b.example.net' xmlns='jabber:client' xmlns:stream='http://etherx.jabber.org/streams' version='1.0'>"
raus(KOPF); time.sleep(1); s.recv(65536)
raus("<auth xmlns='urn:ietf:params:xml:ns:xmpp-sasl' mechanism='PLAIN'>" + base64.b64encode(b"\0bob\0geheim").decode() + "</auth>")
time.sleep(1); print(s.recv(65536), flush=True)
raus(KOPF); time.sleep(1)
raus("<iq type='set' id='b'><bind xmlns='urn:ietf:params:xml:ns:xmpp-bind'/></iq><presence/>")
time.sleep(1); s.recv(65536)
s.settimeout(0.3)
print("bereit", file=log, flush=True)
puffer, nr = "", 0
while True:
    for p in sorted(A.glob("*.auftrag")):
        an, text = json.loads(p.read_text()); p.unlink(); nr += 1
        enc = "<encrypted xmlns='eu.siacs.conversations.axolotl'/>" if text == "OMEMO" else ""
        raus(f"<message type='chat' id='f{nr}' to={quoteattr(an)}><body>{escape(text)}</body>{enc}<request xmlns='urn:xmpp:receipts'/></message>")
    try:
        puffer += s.recv(65536).decode()
    except TimeoutError:
        continue
    while (m := re.search(r"<message.*?</message>", puffer, re.S)):
        x, puffer = m.group(0), puffer[m.end():]
        von = re.search(r"from=['\"]([^'\"]+)", x).group(1)
        if "type='error'" in x or 'type="error"' in x:
            print("fehler", (re.findall(r"<([a-z-]+) xmlns=['\"]urn:ietf:params:xml:ns:xmpp-stanzas", x) or ["?"])[0], file=log, flush=True)
        elif "<received" in x:
            print("quittung", file=log, flush=True)
        elif (b := re.search(r"<body>(.*?)</body>", x)):
            print("von", von, b.group(1), file=log, flush=True)
            i = re.search(r" id=['\"]([^'\"]+)", x).group(1)
            raus(f"<message to='{von}'><received xmlns='urn:xmpp:receipts' id='{i}'/></message>")
            raus(f"<message to='{von}'><displayed xmlns='urn:xmpp:chat-markers:0' id='{i}'/></message>")
