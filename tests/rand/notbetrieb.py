# Notbetrieb am Rand: Zentrale (Attrappe) verstummt -> Rand übernimmt Anmeldung, Anrufe hinaus/herein, Notruf, Ersatz-
# Abmeldung der Leitung; Zentrale zurück -> wieder über die Zentrale, Leitung nach frischem Abruf wieder angemeldet.
import os, socket, ssl, threading, time, re, hashlib, uuid, subprocess, http.server, urllib.parse
OEFF, Z, APP, AMT, DRITT = "203.0.113.5", "10.99.0.1", "198.51.100.50", "198.51.100.60", "198.51.100.70"
APP2, SBC = "198.51.100.51", "198.51.100.61"   # App nach Adresswechsel; zweiter Host des Anbieters (nur im Contact)
K = "0123456789abcdef"
INST = "urn:uuid:" + str(uuid.uuid4())
SDP_S = "v=0\r\no=- 1 1 IN IP4 198.51.100.50\r\ns=-\r\nc=IN IP4 198.51.100.50\r\nt=0 0\r\nm=audio 4000 RTP/SAVP 0\r\na=crypto:1 AES_CM_128_HMAC_SHA1_80 inline:WVNfX19zZW1jdGwgKCkgewkyMjA7fQp9CnVubGVzcyAoc2VuZG1zZyhzb2Nr\r\n"
SDP = lambda ip: f"v=0\r\no=- 1 1 IN IP4 {ip}\r\ns=-\r\nc=IN IP4 {ip}\r\nt=0 0\r\nm=audio 5000 RTP/AVP 0\r\n"
md5 = lambda s: hashlib.md5(s.encode()).hexdigest()
log = []          # (wer, zeit, nachricht)
ergebnis = True
def pruefe(name, cond, info=""):
    global ergebnis; ergebnis &= bool(cond); print(("OK  " if cond else "FEHL"), name, info, flush=True)
def hdr(msg, name):
    return [l.split(":", 1)[1].strip() for l in msg.split("\r\n\r\n")[0].split("\r\n")[1:] if l.split(":", 1)[0].strip().lower() == name.lower()]
def erste(msg): return msg.split("\r\n")[0]
def antwort(req, code, grund, totag="", extra="", body=""):
    kopf = req.split("\r\n\r\n")[0].split("\r\n")
    h = [l for l in kopf[1:] if re.match(r"(?i)(via|from|call-id|cseq|record-route):", l)]
    to = next(l for l in kopf if l.lower().startswith("to:"))
    if ";tag=" not in to and totag: to += ";tag=" + totag
    ct = "Content-Type: application/sdp\r\n" if body else ""
    return f"SIP/2.0 {code} {grund}\r\n" + "\r\n".join(h + [to]) + f"\r\n{extra}{ct}Content-Length: {len(body)}\r\n\r\n{body}"
def zerlegen(buf):
    out = []
    while b"\r\n\r\n" in buf:
        k, rest = buf.split(b"\r\n\r\n", 1)
        m = re.search(rb"(?i)\ncontent-length:\s*(\d+)", k); n = int(m.group(1)) if m else 0
        if len(rest) < n: break
        out.append((k + b"\r\n\r\n" + rest[:n]).decode(errors="replace")); buf = rest[n:]
    return out, buf
def lesen(sock, ziel, wer):
    buf = b""
    while True:
        try: d = sock.recv(65535)
        except Exception: return
        if not d: return
        msgs, buf = zerlegen(buf + d)
        for msg in msgs:
            log.append((wer, time.time(), msg)); ziel(sock, msg)
def warte_log(pred, t=5, ab=0):
    e = time.time() + t
    while time.time() < e:
        for w, ts, m in log[ab:]:
            if pred(w, m): return m
        time.sleep(0.05)
    return None
# --- Push-Attrappe (Relay am Rand, 127.0.0.1:8092): merkt die Anfragen ---
pushes = []
class P(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        pushes.append(urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query))
        self.send_response(200); self.send_header("Content-Length", "2"); self.end_headers(); self.wfile.write(b"{}")
    def log_message(self, *a): pass
threading.Thread(target=http.server.ThreadingHTTPServer(("127.0.0.1", 8092), P).serve_forever, daemon=True).start()
# --- Zentrale (Attrappe): antwortet, solange z["an"]; aus = Socket zu, Verbindungen zu (Verbindungsaufbau scheitert) ---
z = {"an": True, "lsock": None, "conns": []}
def zentrale(sock, msg):
    if not z["an"] or erste(msg).startswith("SIP/2.0"): return
    m = erste(msg).split(" ")[0]
    if m == "ACK": return
    if m == "REGISTER":
        ct = hdr(msg, "Contact")[0]
        sock.sendall(antwort(msg, 200, "OK", "zr", f"Contact: {ct};expires=600\r\n").encode()); return
    if m == "INVITE":
        sock.sendall(antwort(msg, 486, "Busy Here", "zi").encode()); return
    sock.sendall(antwort(msg, 200, "OK", "zo").encode())
def zentrale_server():
    s = socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1); s.bind((Z, 5060)); s.listen(5)
    z["lsock"] = s
    while True:
        try: c, _ = s.accept()
        except Exception: return
        z["conns"].append(c)
        threading.Thread(target=lesen, args=(c, zentrale, "Zentrale"), daemon=True).start()
def zentrale_aus():
    z["an"] = False
    try: z["lsock"].close()
    except Exception: pass
    for c in z["conns"]:
        try: c.shutdown(socket.SHUT_RDWR); c.close()
        except Exception: pass
    z["conns"] = []
def zentrale_an():
    z["an"] = True; threading.Thread(target=zentrale_server, daemon=True).start()
zentrale_an()
# --- Anbieter (Attrappe, UDP): Anmeldung 200; INVITE an 110 -> 486, sonst 200 ---
amt = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); amt.bind((AMT, 5060))
sbc = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); sbc.bind((SBC, 5060))
amt_dlg = {}
amt_ct = [AMT]    # Host im Contact der 200 auf ein neues INVITE (SBC: anderer Host als der Server der Leitung)
def amt_lesen(amt=amt, wer="Amt"):
    while True:
        d, a = amt.recvfrom(65535)
        for msg in zerlegen(d)[0]:
            log.append((wer, time.time(), msg))
            if erste(msg).startswith("SIP/2.0"):
                if "INVITE" in hdr(msg, "CSeq")[0] and erste(msg).startswith("SIP/2.0 200"):
                    amt_dlg["200"] = msg
                continue
            m = erste(msg).split(" ")[0]
            if m == "ACK": continue
            if m == "REGISTER":
                ct = hdr(msg, "Contact")[0] if hdr(msg, "Contact") else ""
                amt.sendto(antwort(msg, 200, "OK", "ar", f"Contact: {ct}\r\n" if ct else "").encode(), a); continue
            if m == "INVITE" and ";tag=" not in hdr(msg, "To")[0]:
                if re.match(r"INVITE sip:11[02]@", erste(msg)):
                    amt.sendto(antwort(msg, 486, "Busy Here", "an").encode(), a)
                else:
                    amt_dlg["inv"] = msg
                    amt.sendto(antwort(msg, 200, "OK", "aa", f"Contact: <sip:amt@{amt_ct[0]}:5060>\r\n", SDP(AMT)).encode(), a)
                continue
            if m == "INVITE":
                amt_dlg["reinv"] = msg
                amt.sendto(antwort(msg, 200, "OK", "", f"Contact: <sip:amt@{AMT}:5060>\r\n", SDP(AMT)).encode(), a); continue
            amt.sendto(antwort(msg, 200, "OK").encode(), a)
threading.Thread(target=amt_lesen, daemon=True).start()
threading.Thread(target=amt_lesen, args=(sbc, "SBC"), daemon=True).start()
# --- Dritter (UDP): darf aus einem Gespräch des Notbetriebs nie etwas bekommen ---
dritt = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); dritt.bind((DRITT, 5060))
def dritt_lesen():
    while True:
        d, a = dritt.recvfrom(65535)
        for msg in zerlegen(d)[0]:
            log.append(("Dritter", time.time(), msg))
            if not erste(msg).startswith("SIP/2.0") and not msg.startswith("ACK"):
                dritt.sendto(antwort(msg, 401, "Unauthorized", "dr", 'WWW-Authenticate: Digest realm="x", nonce="abc"\r\n').encode(), a)
threading.Thread(target=dritt_lesen, daemon=True).start()
# --- App (TLS) ---
tls_cli = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT); tls_cli.check_hostname = False; tls_cli.verify_mode = ssl.CERT_NONE
rx = []
def app_rein(sock, msg):
    rx.append(msg)
    if erste(msg).startswith("SIP/2.0"): return
    m = erste(msg).split(" ")[0]
    if m == "ACK": return
    if m == "INVITE" and ";tag=" not in hdr(msg, "To")[0]:
        app_rein.inv = msg
        sock.sendall(antwort(msg, 200, "OK", "appt", f"Contact: <sip:21@{APP}:5999;transport=tls;pn-prid=prid1;telrise-srtp=1>;+sip.instance=\"<{INST}>\"\r\n", SDP_S).encode()); return
    sock.sendall(antwort(msg, 200, "OK").encode())
app_rein.inv = None
def app_verbinden():
    s = socket.socket(); s.bind((APP, 0)); s.connect((OEFF, 5061)); s = tls_cli.wrap_socket(s)
    return s
app = app_verbinden(); app_port = app.getsockname()[1]
gestartet = [False]
def senden(text):
    app.sendall(text.encode())
    if not gestartet[0]:
        # Leser erst nach dem ersten Senden (SSL-Socket: Handshake nicht aus zwei Fäden)
        gestartet[0] = True; threading.Thread(target=lesen, args=(app, app_rein, "App"), daemon=True).start()
def warte(pred, t=5):
    e = time.time() + t
    while time.time() < e:
        for m in list(rx):
            if pred(m): return m
        time.sleep(0.05)
VIA = lambda br: f"Via: SIP/2.0/TLS {APP}:{app_port};rport;branch=z9hG4bK{br}\r\n"
CONTACT = (f"Contact: <sip:21@{APP}:{app_port};transport=tls;pn-provider=apns;pn-prid=prid1;pn-param=TEAM.de.test.voip;"
           f"telrise-srtp=1;telrise-enc=1>;+sip.instance=\"<{INST}>\"\r\n")
def registrieren(tag, expires=3600):
    ci = f"reg-{tag}-{uuid.uuid4().hex[:6]}"
    def req(cseq, auth=""):
        return (f"REGISTER sip:example.test SIP/2.0\r\n{VIA('r'+tag+str(cseq))}Max-Forwards: 70\r\nFrom: <sip:21@example.test>;tag=rt{tag}\r\n"
                f"To: <sip:21@example.test>\r\nCall-ID: {ci}\r\nCSeq: {cseq} REGISTER\r\n{CONTACT}Expires: {expires}\r\n{auth}Content-Length: 0\r\n\r\n")
    rx.clear(); senden(req(1))
    r = warte(lambda m: m.startswith("SIP/2.0 401") and ci in m)
    if not r:
        print("  (keine 401; App bekam:", [erste(m) for m in rx], ")"); return None
    wa = hdr(r, "WWW-Authenticate")[0]
    realm = re.search(r'realm="([^"]+)"', wa).group(1); nonce = re.search(r'nonce="([^"]+)"', wa).group(1)
    resp = md5(f"{md5('mobanna:'+realm+':probe-kw')}:{nonce}:{md5('REGISTER:sip:example.test')}")
    rx.clear(); senden(req(2, f'Authorization: Digest username="mobanna", realm="{realm}", nonce="{nonce}", uri="sip:example.test", response="{resp}"\r\n'))
    return warte(lambda m: m.startswith("SIP/2.0") and not m.startswith("SIP/2.0 100") and ci in m and "2 REGISTER" in m, 6)
def anrufen(ziel, tag, sdp=True):
    """INVITE mit Digest; gibt (Endantwort, Call-ID) zurück"""
    ci = f"nb-{tag}-{uuid.uuid4().hex[:6]}@app"; uri = f"sip:{ziel}@example.test"
    def req(cseq, auth=""):
        return (f"INVITE {uri} SIP/2.0\r\n{VIA('i'+tag+str(cseq))}Max-Forwards: 70\r\nFrom: <sip:21@example.test>;tag=it{tag}\r\n"
                f"To: <{uri}>\r\nCall-ID: {ci}\r\nCSeq: {cseq} INVITE\r\n{CONTACT}{auth}"
                + (f"Content-Type: application/sdp\r\nContent-Length: {len(SDP_S)}\r\n\r\n{SDP_S}" if sdp else "Content-Length: 0\r\n\r\n"))
    rx.clear(); senden(req(1))
    r = warte(lambda m: m.startswith("SIP/2.0 407") and ci in m)
    if not r: return None, ci
    senden(f"ACK {uri} SIP/2.0\r\n{VIA('i'+tag+'1')}Max-Forwards: 70\r\nFrom: <sip:21@example.test>;tag=it{tag}\r\nTo: {hdr(r,'To')[0]}\r\nCall-ID: {ci}\r\nCSeq: 1 ACK\r\nContent-Length: 0\r\n\r\n")
    pa = hdr(r, "Proxy-Authenticate")[0]
    realm = re.search(r'realm="([^"]+)"', pa).group(1); nonce = re.search(r'nonce="([^"]+)"', pa).group(1)
    resp = md5(f"{md5('mobanna:'+realm+':probe-kw')}:{nonce}:{md5('INVITE:'+uri)}")
    rx.clear(); senden(req(2, f'Proxy-Authorization: Digest username="mobanna", realm="{realm}", nonce="{nonce}", uri="{uri}", response="{resp}"\r\n'))
    e = warte(lambda m: m.startswith("SIP/2.0") and not re.match(r"SIP/2.0 1\d\d", m) and ci in m and "2 INVITE" in m, 8)
    return e, ci
def dialog_ende(ok, ci, tag):
    """ACK und BYE der App über die Record-Route der 200"""
    rr = hdr(ok, "Record-Route"); route = "".join(f"Route: {r}\r\n" for r in reversed(", ".join(rr).split(", "))) if rr else ""
    ct = re.search(r"<([^>]+)>", hdr(ok, "Contact")[0]).group(1); to = hdr(ok, "To")[0]
    def req(m, cseq):
        return (f"{m} {ct} SIP/2.0\r\n{VIA(m[0]+tag+str(cseq))}Max-Forwards: 70\r\nFrom: <sip:21@example.test>;tag=it{tag}\r\nTo: {to}\r\n"
                f"Call-ID: {ci}\r\nCSeq: {cseq} {m}\r\n{route}Content-Length: 0\r\n\r\n")
    senden(req("ACK", 2)); time.sleep(0.3); rx.clear(); senden(req("BYE", 3))
    return warte(lambda m: m.startswith("SIP/2.0") and ci in m and "3 BYE" in m, 5), route
def amt_folge(m_, cs, ruri, ok, ci, route):
    """Folgeanfrage des Anbieters (ACK, BYE) über die Record-Route der 200"""
    amt.sendto((f"{m_} {ruri} SIP/2.0\r\nVia: SIP/2.0/UDP {AMT}:5060;branch=z9hG4bKam{m_}{ci[-6:]}\r\nMax-Forwards: 70\r\n"
                f"From: \"Anrufer\" <sip:+4930123456@{AMT}>;tag=amtf\r\nTo: {hdr(ok,'To')[0]}\r\nCall-ID: {ci}\r\nCSeq: {cs} {m_}\r\n"
                f"{route}Content-Length: 0\r\n\r\n").encode(), (OEFF, 5060))
    time.sleep(0.3)
def halten(inv0, ci, cs, senden_, liste):
    """re-INVITE (sendonly) der App im Gespräch vom Anbieter, Via und Contact privat (NAT); danach ACK"""
    rr = hdr(inv0, "Record-Route"); route = "".join(f"Route: {x}\r\n" for x in ", ".join(rr).split(", "))
    ruri = re.search(r"<([^>]+)>", hdr(inv0, "Contact")[0]).group(1)
    to = hdr(inv0, "From")[0]; fr = hdr(inv0, "To")[0] + ";tag=appt"
    sdp = SDP_S + "a=sendonly\r\n"
    kopf = lambda m, br: (f"{m} {ruri} SIP/2.0\r\nVia: SIP/2.0/TLS 192.168.10.5:5999;rport;branch=z9hG4bK{br}\r\nMax-Forwards: 70\r\n"
                          f"From: {fr}\r\nTo: {to}\r\nCall-ID: {ci}\r\nCSeq: {cs} {m}\r\n{route}")
    senden_(kopf("INVITE", "h" + ci[-6:]) + f"Contact: <sip:21@192.168.10.5:5999;transport=tls;pn-provider=apns;pn-prid=prid1;telrise-srtp=1>"
            f";+sip.instance=\"<{INST}>\"\r\nContent-Type: application/sdp\r\nContent-Length: {len(sdp)}\r\n\r\n{sdp}")
    e = time.time() + 5; r = None
    while time.time() < e and r is None:
        r = next((m for m in list(liste()) if m.startswith("SIP/2.0") and not m.startswith("SIP/2.0 100") and ci in m
                  and f"{cs} INVITE" in m), None)
        time.sleep(0.05)
    if r and r.startswith("SIP/2.0 2"):
        senden_(kopf("ACK", "ha" + ci[-6:]) + "Content-Length: 0\r\n\r\n"); time.sleep(0.3)
    return r
def ds_aktiv():
    out = subprocess.run(["kamcmd", "-s", "unix:/run/kamailio/kamailio_ctl", "dispatcher.list"], capture_output=True, text=True).stdout
    m = re.search(r"FLAGS:\s*(\S+)", out)
    return m.group(1) if m else ""
# ===================================================================== Ablauf
time.sleep(0.5)
t0 = time.time()
while not ds_aktiv().startswith("A") and time.time() - t0 < 20: time.sleep(0.5)
pruefe("Zentrale anfangs erreichbar (dispatcher)", ds_aktiv().startswith("A"))
pruefe("Leitung beim Anbieter angemeldet", warte_log(lambda w, m: w == "Amt" and m.startswith("REGISTER "), 25))
r = registrieren("a")
pruefe("Anmeldung über die Zentrale", r and r.startswith("SIP/2.0 200") and any(w == "Zentrale" and m.startswith("REGISTER") for w, _, m in log),
       erste(r or "(keine)"))
time.sleep(0.5)
# 1 Zentrale verstummt
zentrale_aus(); t_aus = time.time()
# T = erster Fehlschlag (noch aktiv), I = tot nach dem zweiten
while not ds_aktiv().startswith("I") and time.time() - t_aus < 30: time.sleep(0.25)
dauer = time.time() - t_aus
pruefe("Notbetrieb erkannt binnen etwa 12 s", ds_aktiv().startswith("I") and dauer <= 13, f"({dauer:.1f} s)")
# 2 Anmeldung im Notbetrieb: 200 vom Rand, höchstens 60 s
n = len(log); r = registrieren("b")
exp = re.search(r"expires=(\d+)", (hdr(r, "Contact") or [""])[0]) if r else None
pruefe("Anmeldung im Notbetrieb: 200 vom Rand", r and r.startswith("SIP/2.0 200") and not any(w == "Zentrale" for w, _, m in log[n:]), erste(r or "(keine)"))
pruefe("Anmeldung im Notbetrieb höchstens 60 s", exp and 0 < int(exp.group(1)) <= 60, exp.group(0) if exp else "")
# 3 Anruf vom Anbieter an die Rufnummer -> App, Push mit enc
rx.clear(); pushes.clear(); n = len(log)
ci_in = "amt-" + uuid.uuid4().hex[:8]
inv = (f"INVITE sip:{K}@{OEFF}:5060 SIP/2.0\r\nVia: SIP/2.0/UDP {AMT}:5060;branch=z9hG4bKam1\r\nMax-Forwards: 70\r\n"
       f"From: \"Anrufer\" <sip:+4930123456@{AMT}>;tag=amtf\r\nTo: <sip:+493027990@{AMT}>\r\nCall-ID: {ci_in}\r\nCSeq: 1 INVITE\r\n"
       f"Contact: <sip:+4930123456@{AMT}:5060>\r\nContent-Type: application/sdp\r\nContent-Length: {len(SDP(AMT))}\r\n\r\n{SDP(AMT)}")
amt.sendto(inv.encode(), (OEFF, 5060))
ok_in = warte_log(lambda w, m: w == "Amt" and m.startswith("SIP/2.0 200") and ci_in in m, 8, n)
pruefe("Anruf vom Anbieter erreicht die App", app_rein.inv is not None and ci_in in (app_rein.inv or ""), erste(app_rein.inv or "(nichts)"))
pruefe("Anbieter bekommt 200 der App", ok_in is not None)
ct_ok = (hdr(ok_in, "Contact") or [""])[0] if ok_in else ""
pruefe("200 der App beim Anbieter: Contact mit alias, ohne Push-Angaben",
       "alias=" in ct_ok and not re.search(r"(?i)pn-|cme-|sip\.instance", ct_ok), ct_ok)
pruefe("Push mit enc=1 an das Gerät", any(p.get("pn-prid") == ["prid1"] and p.get("enc") == ["1"] and p.get("uid") == [INST] for p in pushes),
       str([sorted(p) for p in pushes])[:200])
pruefe("Abbruch-Push nach der Annahme ohne das annehmende Gerät", not any(p.get("cancel") for p in pushes))
if ok_in:
    rr = hdr(ok_in, "Record-Route"); route = "".join(f"Route: {x}\r\n" for x in reversed(", ".join(rr).split(", ")))
    pruefe("Record-Route mit telrise-nb", ";telrise-nb=" in route)
    ct = re.search(r"<([^>]+)>", hdr(ok_in, "Contact")[0]).group(1)
    amt_folge("ACK", 1, ct, ok_in, ci_in, route)
    # App hält (re-INVITE) hinter NAT: Via und Contact privat, Contact mit Push-Angaben
    h = halten(app_rein.inv, ci_in, 10, senden, lambda: rx)
    pruefe("Halten der App beantwortet", h and h.startswith("SIP/2.0 200"), erste(h or "(keine)"))
    ct_h = re.search(r"<([^>]+)>", (hdr(amt_dlg.get("reinv", ""), "Contact") or ["<>"])[0]).group(1)
    pruefe("Halten beim Anbieter: Contact mit alias, ohne Push-Angaben",
           f"alias={APP}~{app_port}~3" in ct_h and not re.search(r"(?i)pn-|cme-|sip\.instance", ct_h), ct_h)
    amt_folge("BYE", 2, ct_h, ok_in, ci_in, route)
    pruefe("BYE des Anbieters erreicht die App (nach dem Halten)", warte(lambda m: m.startswith("BYE ") and ci_in in m, 4))
    pruefe("200 auf das BYE beim Anbieter", warte_log(lambda w, m: w == "Amt" and m.startswith("SIP/2.0 200") and "2 BYE" in m, 4, n))
# 3b Anruf vom Anbieter, App hält nach einem Adresswechsel (neue Verbindung von APP2): BYE erreicht die neue Verbindung
rx.clear(); n = len(log)
ci_in2 = "amt-" + uuid.uuid4().hex[:8]
amt.sendto(inv.replace(ci_in, ci_in2).replace("z9hG4bKam1", "z9hG4bKam2").encode(), (OEFF, 5060))
ok_in2 = warte_log(lambda w, m: w == "Amt" and m.startswith("SIP/2.0 200") and ci_in2 in m, 8, n)
pruefe("Zweiter Anruf vom Anbieter angenommen", ok_in2 is not None)
if ok_in2:
    rr = hdr(ok_in2, "Record-Route"); route2 = "".join(f"Route: {x}\r\n" for x in reversed(", ".join(rr).split(", ")))
    amt_folge("ACK", 1, re.search(r"<([^>]+)>", hdr(ok_in2, "Contact")[0]).group(1), ok_in2, ci_in2, route2)
    app2 = socket.socket(); app2.bind((APP2, 0)); app2.connect((OEFF, 5061)); app2 = tls_cli.wrap_socket(app2)
    app2_port = app2.getsockname()[1]; rx2 = []
    def app2_rein(sock, msg):
        rx2.append(msg)
        if not erste(msg).startswith("SIP/2.0") and not msg.startswith("ACK"): sock.sendall(antwort(msg, 200, "OK").encode())
    gestartet2 = [False]
    def senden2(text):
        app2.sendall(text.encode())
        if not gestartet2[0]:
            gestartet2[0] = True; threading.Thread(target=lesen, args=(app2, app2_rein, "App2"), daemon=True).start()
    amt_dlg.pop("reinv", None)
    h = halten(app_rein.inv, ci_in2, 10, senden2, lambda: rx2)
    pruefe("Halten nach Adresswechsel beantwortet", h and h.startswith("SIP/2.0 200"), erste(h or "(keine)"))
    ct_h = re.search(r"<([^>]+)>", (hdr(amt_dlg.get("reinv", ""), "Contact") or ["<>"])[0]).group(1)
    pruefe("Halten nach Adresswechsel: alias mit der neuen Adresse", f"alias={APP2}~{app2_port}~3" in ct_h, ct_h)
    amt_folge("BYE", 2, ct_h, ok_in2, ci_in2, route2)
    e2 = time.time() + 4
    while time.time() < e2 and not any(m.startswith("BYE ") and ci_in2 in m for m in rx2): time.sleep(0.05)
    pruefe("BYE des Anbieters erreicht die App an der neuen Adresse", any(m.startswith("BYE ") and ci_in2 in m for m in rx2))
    pruefe("200 auf das BYE beim Anbieter (neue Adresse)",
           warte_log(lambda w, m: w == "Amt" and m.startswith("SIP/2.0 200") and "2 BYE" in m and ci_in2 in m, 4, n))
    app2.close()
# 4 Anruf hinaus: Leitung des Anschlusses, Absender im Format der Leitung (national)
n = len(log); amt_dlg.clear(); amt_ct[0] = SBC
e, ci = anrufen("0711999", "r")
amt_ct[0] = AMT
inv = amt_dlg.get("inv", "")
pruefe("Anruf hinaus angenommen", e and e.startswith("SIP/2.0 200"), erste(e or "(keine)"))
pruefe("Anbieter: R-URI 0711999", erste(inv).startswith(f"INVITE sip:0711999@{AMT}"), erste(inv))
pruefe("Anbieter: Absender 03027990", "sip:03027990@" in (hdr(inv, "From") or [""])[0], (hdr(inv, "From") or [""])[0])
pruefe("Anbieter: keine X-Telrise-Kopfzeilen", "x-telrise" not in inv.lower())
pruefe("nicht zur Zentrale", not any(w == "Zentrale" for w, _, m in log[n:]))
ct_amt = (hdr(inv, "Contact") or [""])[0]
pruefe("Anbieter: Contact ohne Push-Angaben", ct_amt and not re.search(r"(?i)pn-|cme-|sip\.instance", ct_amt), ct_amt)
pruefe("Anbieter: P-Asserted-Identity im Format der Leitung", "sip:03027990@" in (hdr(inv, "P-Asserted-Identity") or [""])[0],
       (hdr(inv, "P-Asserted-Identity") or [""])[0])
if e and e.startswith("SIP/2.0 200"):
    # Angriffe der App mit gültigem telrise-nb: Ziel ein Dritter (Digest der Leitung?), Absender als Seite der Leitung
    rr = hdr(e, "Record-Route"); route = "".join(f"Route: {x}\r\n" for x in reversed(", ".join(rr).split(", ")))
    to = hdr(e, "To")[0]; n2 = len(log)
    def info(ruri, ftag, cs, extra=""):
        rx.clear()
        senden(f"INFO {ruri} SIP/2.0\r\n{VIA('f'+str(cs))}Max-Forwards: 70\r\nFrom: <sip:21@example.test>;tag={ftag}\r\nTo: {to}\r\n"
               f"Call-ID: {ci}\r\nCSeq: {cs} INFO\r\n{route}{extra}Content-Length: 0\r\n\r\n")
        return warte(lambda m: m.startswith("SIP/2.0") and not m.startswith("SIP/2.0 100") and f"{cs} INFO" in m, 4)
    a = info(f"sip:x@{DRITT}:5060", "itr", 10)
    pruefe("Gespräch des Notbetriebs: App an einen Dritten abgelehnt", a and a.startswith("SIP/2.0 403"), erste(a or "(keine)"))
    a = info(f"sip:amt@{AMT}:5060", "itr", 11, f"Route: <sip:{DRITT}:5060;lr>\r\n")
    pruefe("Gespräch des Notbetriebs: Route zu einem Dritten abgelehnt", a and a.startswith("SIP/2.0 403"), erste(a or "(keine)"))
    a = info(f"sip:21@{APP}:{app_port};transport=tls", "falsch", 12)
    pruefe("Gespräch des Notbetriebs: App als Seite der Leitung abgelehnt", a and a.startswith("SIP/2.0 404"), erste(a or "(keine)"))
    time.sleep(0.5)
    pruefe("Dritter bekam nichts", not any(w == "Dritter" for w, _, m in log[n2:]))
    b, _ = dialog_ende(e, ci, "r")
    pruefe("BYE der App erreicht den Host aus dem Contact des Anbieters (SBC)",
           b and b.startswith("SIP/2.0 200") and warte_log(lambda w, m: w == "SBC" and m.startswith("BYE ") and ci in m, 3, n),
           erste(b or "(keine)"))
# 5 Ausland ohne Freigabe, 0900, 118xx
for nr in ("0044201234567", "+33123456789", "09001234567", "11833"):
    e, _ = anrufen(nr, "x" + nr[-3:])
    pruefe(f"{nr} ohne Freigabe abgelehnt", e and e.startswith("SIP/2.0 403"), erste(e or "(keine)"))
# 6 Notruf: Notrufleitung, Absender standard, nur beim Anbieter (Attrappe)
n = len(log)
e, ci = anrufen("110", "n")
inv = warte_log(lambda w, m: w == "Amt" and m.startswith("INVITE sip:110@"), 3, n) or ""
pruefe("Notruf erreicht nur die Attrappe des Anbieters", inv and not any(w == "Zentrale" for w, _, m in log[n:]), erste(inv))
pruefe("Notruf: Absender standard", "sip:03027990@" in (hdr(inv, "From") or [""])[0], (hdr(inv, "From") or [""])[0])
n = len(log)
e, ci = anrufen("112", "o", sdp=False)
inv = warte_log(lambda w, m: w == "Amt" and m.startswith("INVITE sip:112@"), 3, n) or ""
pruefe("Notruf ohne SDP (Late Offer) erreicht den Anbieter", inv != "", erste(e or "(keine)"))
# „Nicht stören“ im Notbetrieb: 503 mit Retry-After, die App wiederholt bei der Zentrale
r = registrieren("c", 0)
pruefe("Abmelden im Notbetrieb: 503 mit Retry-After", r and r.startswith("SIP/2.0 503") and hdr(r, "Retry-After"), erste(r or "(keine)"))
# 7 Leitung „Ersatz Zentrale“: Abmeldung nach RAND_ERSATZ_NACH (20 s) ohne Zentrale
ab = warte_log(lambda w, m: w == "Amt" and m.startswith("REGISTER ") and (re.search(r"(?i)expires[=:]\s*0\b", m) is not None), 45)
pruefe("Leitung nach 20 s ohne Zentrale abgemeldet", ab is not None, f"({time.time() - t_aus:.0f} s nach dem Ausfall)")
# 8 Zentrale zurück
zentrale_an(); t_an = time.time()
while not ds_aktiv().startswith("A") and time.time() - t_an < 30: time.sleep(0.25)
pruefe("Zentrale wieder erreichbar (dispatcher)", ds_aktiv().startswith("A"), f"({time.time() - t_an:.1f} s)")
n = len(log); e, ci = anrufen("0711999", "z")
pruefe("Anruf wieder über die Zentrale", any(w == "Zentrale" and m.startswith("INVITE") and "X-Telrise-Rand: app" in m for w, _, m in log[n:]), erste(e or "(keine)"))
n = len(log); time.sleep(8)
pruefe("Leitung ohne frischen Abruf nicht wieder angemeldet",
       not any(w == "Amt" and m.startswith("REGISTER ") and not re.search(r"(?i)expires[=:]\s*0\b", m) for w, _, m in log[n:]))
# frischer Abruf (ersatz_aktiv = nein): abruf.ok neuer -> Tabelle nb neu (bis 20 s), Takt meldet an (bis 5 s)
time.sleep(1.1); open("/data/wg/abruf.ok", "w").close(); os.utime("/data/wg/abruf.ok"); t_abruf = time.time()
an = warte_log(lambda w, m: w == "Amt" and m.startswith("REGISTER ") and not re.search(r"(?i)expires[=:]\s*0\b", m), 75, n)
pruefe("Leitung nach frischem Abruf wieder angemeldet", an is not None, f"({time.time() - t_abruf:.0f} s nach dem Abruf)")
if an is None:
    for w, ts, m in log[n:]:
        if w == "Amt": print("  Amt", f"{ts - t_abruf:.1f}", erste(m), re.findall(r"(?i)expires[=:]\s*\d+", m))
print("ALLE OK" if ergebnis else "FEHLER")
raise SystemExit(0 if ergebnis else 1)
