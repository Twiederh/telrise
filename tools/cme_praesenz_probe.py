#!/usr/bin/env python3
"""Probe: presence-Abo (SUBSCRIBE Event: presence) bei der Cisco CME.

Aufruf:  python3 tools/cme_praesenz_probe.py <CME-IP> <DN> <eigene-IP> [--port 5099] [--sekunden 600]
Selbsttest ohne CME:  python3 tools/cme_praesenz_probe.py --selbsttest

Sendet nur SUBSCRIBE (und beim Beenden Expires 0) sowie 200 OK auf NOTIFY. Ändert nichts an der CME.
Gibt jede Antwort und jede NOTIFY roh mit Zeitstempel aus. Reines Python 3, keine Abhängigkeiten.
Die eigene IP muss auf der CME als trusted gelten (wie bei sharedline.py).
"""
import argparse
import random
import re
import socket
import string
import sys
import threading
import time


def rnd(n=10):
    return "".join(random.choice(string.ascii_letters + string.digits) for _ in range(n))


def header(msg, name):
    m = re.search(rf"^{name}\s*:\s*(.*)$", msg, re.I | re.M)
    return m.group(1).strip() if m else ""


def zeit():
    return time.strftime("%H:%M:%S") + f".{int(time.time() * 1000) % 1000:03d}"


def ausgabe(richtung, text, addr):
    print(f"\n===== {zeit()} {richtung} {addr[0]}:{addr[1]} =====")
    print(text.replace("\r\n", "\n").rstrip())
    sys.stdout.flush()


class Abo:
    def __init__(self, cme, cme_port, dn, host, port, sock):
        self.cme, self.cme_port, self.dn, self.host, self.port, self.sock = cme, cme_port, dn, host, port, sock
        self.call_id = f"{rnd(16)}@{host}"
        self.tag = rnd(8)
        self.to_tag = ""
        self.target = f"sip:{dn}@{cme}"
        self.cseq = 0
        self.ablauf = 0.0

    def subscribe(self, expires):
        self.cseq += 1
        to = f"<sip:{self.dn}@{self.cme}>" + (f";tag={self.to_tag}" if self.to_tag else "")
        msg = "\r\n".join([
            f"SUBSCRIBE {self.target} SIP/2.0",
            f"Via: SIP/2.0/UDP {self.host}:{self.port};branch=z9hG4bK{rnd()};rport",
            f"From: <sip:telrise@{self.host}>;tag={self.tag}",
            f"To: {to}",
            f"Call-ID: {self.call_id}",
            f"CSeq: {self.cseq} SUBSCRIBE",
            "Max-Forwards: 70",
            "Event: presence",
            "Accept: application/pidf+xml",
            f"Expires: {expires}",
            f"Contact: <sip:telrise@{self.host}:{self.port};transport=udp>",
            "Allow: ACK,BYE,CANCEL,INVITE,NOTIFY,OPTIONS,REFER,REGISTER,UPDATE,SUBSCRIBE",
            "User-Agent: telrise-presence-probe",
            "Content-Length: 0", "", ""])
        addr = (self.cme, self.cme_port)
        self.sock.sendto(msg.encode(), addr)
        ausgabe("GESENDET", msg, addr)
        return self.cseq

    def antwort(self, msg):
        """Merkt sich To-Tag und Contact aus 2xx."""
        code = msg.split(None, 2)[1] if msg.startswith("SIP/2.0") else ""
        if code.startswith("2"):
            m = re.search(r";\s*tag=([^;>\s]+)", header(msg, "To"))
            if m:
                self.to_tag = m.group(1)
            c = re.search(r"<([^>]+)>", header(msg, "Contact"))
            if c:
                self.target = c.group(1)
            ex = re.search(r"expires=(\d+)", header(msg, "Expires") or msg, re.I)
            return int(ex.group(1)) if ex else None
        return None


def antworte_ok(sock, req, addr):
    keep = [l for l in req.split("\r\n") if re.match(r"(Via|From|To|Call-ID|CSeq)\s*:", l, re.I)]
    text = "\r\n".join(["SIP/2.0 200 OK"] + keep + ["Content-Length: 0", "", ""])
    sock.sendto(text.encode(), addr)
    ausgabe("GESENDET", text, addr)


def lauf(cme, cme_port, dn, host, port, sekunden):
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("0.0.0.0", port))
    sock.settimeout(1.0)
    abo = Abo(cme, cme_port, dn, host, port, sock)
    ende = time.time() + sekunden if sekunden else None
    abo.subscribe(600)
    abo.ablauf = time.time() + 480
    print(f"Abo für DN {dn} bei {cme}:{cme_port}, Ende mit Strg-C" + (f" oder nach {sekunden} s" if ende else ""))
    try:
        while ende is None or time.time() < ende:
            if time.time() >= abo.ablauf:
                abo.subscribe(600)
                abo.ablauf = time.time() + 480
            try:
                data, addr = sock.recvfrom(65535)
            except socket.timeout:
                continue
            msg = data.decode("utf-8", "replace")
            ausgabe("EMPFANGEN", msg, addr)
            if msg.startswith("SIP/2.0"):
                ex = abo.antwort(msg)
                if ex:
                    abo.ablauf = time.time() + 0.8 * ex
            elif msg.startswith("NOTIFY") or msg.startswith("OPTIONS"):
                antworte_ok(sock, msg.replace("\r\n", "\r\n"), addr)
            elif msg.split(None, 1)[0].isupper():
                antworte_ok(sock, msg, addr)
    except KeyboardInterrupt:
        print("\nAbbruch")
    finally:
        abo.subscribe(0)
        sock.settimeout(2.0)
        try:
            data, addr = sock.recvfrom(65535)
            ausgabe("EMPFANGEN", data.decode("utf-8", "replace"), addr)
        except OSError:
            pass
        sock.close()


PIDF = ('<?xml version="1.0"?><presence xmlns="urn:ietf:params:xml:ns:pidf" entity="sip:%s@127.0.0.1">'
        '<tuple id="1"><status><basic>%s</basic></status></tuple></presence>')


def fake_cme(sock, dn, fertig):
    """Mini-CME: 200 auf SUBSCRIBE, danach zwei NOTIFYs; erwartet 200 darauf."""
    sub = None
    while not fertig.is_set():
        try:
            data, addr = sock.recvfrom(65535)
        except socket.timeout:
            continue
        msg = data.decode()
        if msg.startswith("SUBSCRIBE"):
            keep = [l for l in msg.split("\r\n") if re.match(r"(Via|From|Call-ID|CSeq)\s*:", l, re.I)]
            to = header(msg, "To")
            if "tag=" not in to:
                to += ";tag=fake1"
            exp = header(msg, "Expires")
            ok = "\r\n".join(["SIP/2.0 200 OK"] + keep + [f"To: {to}", f"Expires: {exp}",
                                                          "Contact: <sip:%s@127.0.0.1:5060>" % dn,
                                                          "Content-Length: 0", "", ""])
            sock.sendto(ok.encode(), addr)
            if exp != "0":
                sub = (addr, header(msg, "Call-ID"), header(msg, "From"), to)
                for i, st in enumerate(("closed", "open")):
                    body = PIDF % (dn, st)
                    n = "\r\n".join([f"NOTIFY sip:telrise@{addr[0]}:{addr[1]} SIP/2.0",
                                     "Via: SIP/2.0/UDP 127.0.0.1:5060;branch=z9hG4bKfake%d" % i,
                                     f"From: {sub[3]}", f"To: {sub[2]}", f"Call-ID: {sub[1]}",
                                     f"CSeq: {i + 1} NOTIFY", "Event: presence",
                                     "Subscription-State: active;expires=600",
                                     "Content-Type: application/pidf+xml", f"Content-Length: {len(body)}", "", body])
                    time.sleep(0.2)
                    sock.sendto(n.encode(), addr)


def selbsttest():
    fake = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    fake.bind(("127.0.0.1", 0))
    fake.settimeout(0.5)
    fertig = threading.Event()
    t = threading.Thread(target=fake_cme, args=(fake, "4711", fertig), daemon=True)
    t.start()
    print("Selbsttest: lokale Fake-CME auf Port", fake.getsockname()[1])
    lauf("127.0.0.1", fake.getsockname()[1], "4711", "127.0.0.1", free_port(), 3)
    fertig.set()
    t.join(2)


def free_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cme", nargs="?")
    ap.add_argument("dn", nargs="?")
    ap.add_argument("eigene_ip", nargs="?")
    ap.add_argument("--port", type=int, default=5099, help="lokaler UDP-Port (Standard 5099)")
    ap.add_argument("--sekunden", type=int, default=600, help="Laufzeit, 0 = bis Strg-C (Standard 600)")
    ap.add_argument("--cme-port", type=int, default=5060, help=argparse.SUPPRESS)
    ap.add_argument("--selbsttest", action="store_true", help="Durchlauf gegen eine lokale Fake-CME")
    a = ap.parse_args()
    if a.selbsttest:
        selbsttest()
        return
    if not (a.cme and a.dn and a.eigene_ip):
        ap.error("CME-IP, DN und eigene IP sind nötig")
    lauf(a.cme, a.cme_port, a.dn, a.eigene_ip, a.port, a.sekunden)


if __name__ == "__main__":
    main()
