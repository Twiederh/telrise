"""Abläufe gegen den Testanbieter (test.sh)"""
import json
import re
import socket
import struct
import sys
import time

from sipclient import Phone

S, ICH, K = ("172.31.250.2", 5060), "172.31.250.3", json.load(open("/t/konten.json"))
KREIS, port = "+496990009", iter(range(6000, 6100))
gut = schlecht = 0


def pruefe(ok, text):
    global gut, schlecht
    gut, schlecht = gut + bool(ok), schlecht + (not ok)
    print("ok     " if ok else "FEHLER ", text, flush=True)


def telefon(konto, ton=0x5B, klasse=Phone, kennwort="", **mehr):
    ziel = (S[0], 5061) if mehr.get("tls") else S
    return klasse(konto, konto, kennwort or K.get(konto, "x"), ziel, "anbieter.test", ICH, next(port), ton, **mehr)


class HinterNat(Phone):
    @property
    def contact(self):
        return f"<sip:{self.number}@10.9.9.9:5060;line=abc>"


time.sleep(4)
a, a2, b = telefon("konto1", 0x11), telefon("konto1", 0x22), telefon("konto2", 0x33, HinterNat)
pruefe([x.register(120) for x in (a, a2, b)] == [200, 200, 200], "Anmeldung, konto1 zweimal")
pruefe(telefon("konto3", kennwort="falsch").register(120) == 401, "falsches Kennwort 401")

d = a.call(f"{KREIS}000")
pruefe(d.wait_state("up", 8) and d.hears() == {0x11}, f"Echo unter der Nummer, Ton zurück ({d.status})")
pruefe(d.hold() == 200 and d.resume() == 200 and d.hears() == {0x11}, "Halten und Fortsetzen")
d.hangup()

for form in ("06990009200", "004969" + "90009200", "4969" + "90009200", "90009200"):
    d = a.call(form)
    r = b.wait_incoming(5)
    ok = r is not None and f"sip:{KREIS}200@" in r.invite.header("to")
    d.hangup()
    pruefe(ok, f"{form} klingelt bei konto2, To +49…")
    time.sleep(0.3)

d = b.call(f"{KREIS}105", von=f"{KREIS}203")
x, y = a.wait_incoming(5), a2.wait_incoming(5)
pruefe(x and y and x.call_id == y.call_id == d.call_id, "Mehrfachanmeldung: beide klingeln, gleiche Call-ID")
pruefe(x and f"{KREIS}203@" in x.invite.header("from") and f"{KREIS}203@" in x.invite.header("p-asserted-identity"), "eigene Absendernummer bleibt")
y.answer()
pruefe(d.wait_state("up", 5) and d.hears() == {0x22} and y.hears() == {0x33}, "Gespräch zwischen Konten, Ton in beide Richtungen, eine Seite hinter NAT")
pruefe(x.wait_state("ended", 4), "das andere Gerät hört auf zu klingeln")
y.hangup()
pruefe(d.wait_state("ended", 4), "Auflegen kommt hinter NAT an")

d = b.call(f"{KREIS}100", von="+4915112345678")
x = a.wait_incoming(5); a2.wait_incoming(3)
pruefe(x and f"{KREIS}200@" in x.invite.header("from"), "fremde Absendernummer wird durch die Hauptnummer ersetzt")
d.hangup()
d = b.call(f"{KREIS}100", von="anonymous", extra=(f"P-Asserted-Identity: <sip:{KREIS}201@x>", "Privacy: id"))
x = a.wait_incoming(5); a2.wait_incoming(3)
pruefe(x and "anonymous@" in x.invite.header("from") and "id" in x.invite.header("privacy"), "unterdrückte Nummer")
d.hangup()

for nr, code in (("+4915112345678", 404), (f"{KREIS}003", 486), (f"{KREIS}300", 480)):
    d = a.call(nr)
    pruefe(d.wait_state("ended", 6) and d.status == code, f"{nr}: {code} ({d.status})")
d = a.call(f"{KREIS}001")
pruefe(d.wait_state("up", 6), f"Nummernansage nimmt an ({d.status})")
time.sleep(3)
pruefe(d.packets_recent(), "Nummernansage spricht")
d.hangup()
for nr in ("110", "115"):
    d = a.call(nr)
    pruefe(d.wait_state("up", 6), f"{nr} landet beim Testanbieter")
    d.hangup()

d = b.call(f"{KREIS}002", von=f"{KREIS}207")
d.wait_state("up", 6)
r = b.wait_incoming(14)
ok = r is not None and f"{KREIS}207@" in r.invite.header("to") and f"{KREIS}000@" in r.invite.header("from")
if r:
    r.answer()
pruefe(ok and r.hears() == {0x33}, "Rückruf auf die anrufende Nummer, danach Echo")
if r:
    r.hangup()

gast = telefon("thomas")
d = gast.call("echo@anbieter.test")
pruefe(d.wait_state("up", 6) and d.hears() == {0x5B}, f"Adresse echo@… ohne Konto ({d.status})")
d.hangup()
d = gast.call(f"{KREIS}100")
pruefe(d.wait_state("ended", 6) and d.status == 407, f"Rufnummer ohne Konto über UDP: 407 ({d.status})")
tls = telefon("thomas", 0x44, tls=True)
d = tls.call("echo@anbieter.test")
pruefe(d.wait_state("up", 6) and d.hears() == {0x44}, f"Adresse über TLS ({d.status})")
d.hangup()
d = tls.call("konto2@anbieter.test")
r = b.wait_incoming(5)
pruefe(r is not None and "thomas@" in r.invite.header("from"), "TLS: konto2@… klingelt mit der Adresse des Anrufers")
d.hangup()

c1, c2 = telefon("konto4"), telefon("konto4")
c1.register(120); c2.register(120)
d = a.call(f"{KREIS}400")
pruefe(c2.wait_incoming(5) and not c1.wait_incoming(1), "konto4: nur die letzte Anmeldung gilt")
d.hangup()

# Bild: SDP mit H.264, eigene RTP-Pakete müssen auf dem Videokanal zurückkommen
import sipclient  # noqa: E402
v = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
v.bind((ICH, 0)); v.settimeout(0.5)
alt = sipclient.build_sdp
sipclient.build_sdp = lambda *w, **k: alt(*w, **k) + (f"m=video {v.getsockname()[1]} RTP/AVP 97\r\na=rtpmap:97 H264/90000\r\n"
                                                    "a=fmtp:97 profile-level-id=42801F;packetization-mode=1\r\na=sendrecv\r\n")
g = telefon("gast")
d = g.call("echo@anbieter.test")
d.wait_state("up", 6)
m = re.search(r"m=video (\d+)", d.remote_sdp)
da, marke = 0, b"\x65BILD"
for n in range(100):
    v.sendto(struct.pack("!BBHII", 0x80, 0x80 | 97, n, n * 3000, 7) + marke + bytes([n]) * 200, (S[0], int(m[1]) if m else 9))
    time.sleep(0.02)
v.setblocking(False)
try:
    while True:
        da += marke in v.recv(2048)
except OSError:
    pass
pruefe(m and int(m[1]) and da > 60, f"Echo mit Bild (H.264): {da} von 100 Paketen zurück")
d.hangup()
for p in (a, a2, b, gast, tls, c1, c2, g):
    p.close()
print(f"{gut} ok, {schlecht} Fehler")
sys.exit(bool(schlecht))
