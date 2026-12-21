# Haarnadel am Rand: App (TLS) -> Rand -> Zentrale (Attrappe) -> derselbe Anruf zurück an den Rand -> Gegenstelle X (TLS)
import os, socket, ssl, threading, time, re, hashlib, uuid
# HN_MODUS: leer = Geheimnis für telrise-a fehlt; rr = Zentrale schickt die Haarnadel mit Record-Route
MODUS = os.environ.get("HN_MODUS", "")
OEFF, WG, Z, APP, DRITT, X = "203.0.113.5", "10.99.0.3", "10.99.0.1", "198.51.100.50", "198.51.100.51", "203.0.113.9"
NEU = "198.51.100.52"     # neue Adresse der App im Gespräch
CI = "hn-" + uuid.uuid4().hex[:10] + "@app"
SDP_S = "v=0\r\no=- 1 1 IN IP4 198.51.100.50\r\ns=-\r\nc=IN IP4 198.51.100.50\r\nt=0 0\r\nm=audio 4000 RTP/SAVP 0\r\na=crypto:1 AES_CM_128_HMAC_SHA1_80 inline:WVNfX19zZW1jdGwgKCkgewkyMjA7fQp9CnVubGVzcyAoc2VuZG1zZyhzb2Nr\r\n"
SDP = lambda ip: f"v=0\r\no=- 1 1 IN IP4 {ip}\r\ns=-\r\nc=IN IP4 {ip}\r\nt=0 0\r\nm=audio 5000 RTP/AVP 0\r\n"
log = []
def lesen(sock, ziel, wer):
    buf = b""
    while True:
        try: d = sock.recv(65535)
        except Exception: return
        if not d: return
        buf += d
        while b"\r\n\r\n" in buf:
            k, rest = buf.split(b"\r\n\r\n", 1)
            m = re.search(rb"(?i)\ncontent-length:\s*(\d+)", k); n = int(m.group(1)) if m else 0
            if len(rest) < n: break
            msg = (k + b"\r\n\r\n" + rest[:n]).decode(errors="replace"); buf = rest[n:]
            log.append((wer, msg)); ziel(sock, msg)
def hdr(msg, name):
    return [l.split(":", 1)[1].strip() for l in msg.split("\r\n\r\n")[0].split("\r\n")[1:] if l.split(":", 1)[0].strip().lower() == name.lower()]
def antwort(req, code, grund, totag="", extra="", body=""):
    kopf = req.split("\r\n\r\n")[0].split("\r\n")
    h = [l for l in kopf[1:] if re.match(r"(?i)(via|from|call-id|cseq|record-route):", l)]
    to = next(l for l in kopf if l.lower().startswith("to:"))
    if ";tag=" not in to and totag: to += ";tag=" + totag
    ct = "Content-Type: application/sdp\r\n" if body else ""
    return f"SIP/2.0 {code} {grund}\r\n" + "\r\n".join(h + [to]) + f"\r\n{extra}{ct}Content-Length: {len(body)}\r\n\r\n{body}"
tls_srv = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); tls_srv.load_cert_chain("/pki/x.pem", "/pki/x.key")
tls_cli = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT); tls_cli.check_hostname = False; tls_cli.verify_mode = ssl.CERT_NONE
def verbinden(src, ziel, tls=True):
    s = socket.socket(); s.bind((src, 0)); s.connect(ziel)
    return tls_cli.wrap_socket(s) if tls else s
def server(ip, port, tls, ziel, wer):
    s = socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1); s.bind((ip, port)); s.listen(5)
    while True:
        c, _ = s.accept()
        if tls:
            try: c = tls_srv.wrap_socket(c, server_side=True)
            except Exception as e: print("TLS X:", e); continue
        threading.Thread(target=lesen, args=(c, ziel, wer), daemon=True).start()
# --- Zentrale (Attrappe wie mit topos: eigene Contacts, Record-Route des Rands bleibt) ---
z = {"app_inv": None, "app_sock": None, "hn": None}
def zentrale(sock, msg):
    erste = msg.split("\r\n")[0]
    if erste.startswith("SIP/2.0"):
        if hdr(msg, "CSeq")[0].endswith("INVITE") and " 200 " in erste and z["app_inv"]:
            # Gegenstelle hat angenommen: ACK an den Rand (Route = Record-Route), dann 200 an die App
            rr = hdr(msg, "Record-Route"); route = "".join(f"Route: {r}\r\n" for r in reversed(", ".join(rr).split(", "))) if rr else ""
            ct = re.search(r"<([^>]+)>", hdr(msg, "Contact")[0]).group(1)
            ack = (f"ACK {ct} SIP/2.0\r\nVia: SIP/2.0/TCP {Z}:5060;branch=z9hG4bKza{uuid.uuid4().hex[:8]}\r\nMax-Forwards: 70\r\n"
                   f"From: {hdr(msg,'From')[0]}\r\nTo: {hdr(msg,'To')[0]}\r\nCall-ID: {CI}\r\nCSeq: 1 ACK\r\n{route}Content-Length: 0\r\n\r\n")
            z["hn_dlg"] = (ct, route, hdr(msg, "To")[0]); sock.sendall(ack.encode())
            z["app_sock"].sendall(antwort(z["app_inv"], 200, "OK", "zt", f"Contact: <sip:atpsh-2@{Z}:5060;transport=tcp>\r\n", SDP(Z)).encode())
        return
    m = erste.split(" ")[0]
    if m == "ACK": return
    if m == "INVITE" and ";tag=" not in hdr(msg, "To")[0] and "X-Telrise-Rand: app" in msg:
        z["app_inv"], z["app_sock"] = msg, sock
        sock.sendall(antwort(msg, 100, "Trying").encode())
        # Haarnadel: derselbe Anruf (Call-ID, From-Tag) an die Adresse über den Rand
        hn = socket.socket(); hn.bind((Z, 0)); hn.connect((WG, 5060))
        threading.Thread(target=lesen, args=(hn, zentrale, "Zentrale<-Rand(hn)"), daemon=True).start()
        inv = (f"INVITE sip:x@{X} SIP/2.0\r\nVia: SIP/2.0/TCP {Z}:5060;branch=z9hG4bKzh{uuid.uuid4().hex[:8]}\r\nMax-Forwards: 69\r\n"
               f"From: {hdr(msg,'From')[0]}\r\nTo: {hdr(msg,'To')[0]}\r\nCall-ID: {CI}\r\nCSeq: 1 INVITE\r\n"
               f"Contact: <sip:atpsh-1@{Z}:5060;transport=tcp>\r\nX-Telrise-Ziel-Uri: sip:x@{X}\r\n"
               + (f"Record-Route: <sip:{WG};transport=tcp;lr;telrise-a=0123456789abcdef>\r\n" if MODUS == "rr" else "") +
               f"Content-Type: application/sdp\r\nContent-Length: {len(SDP(Z))}\r\n\r\n{SDP(Z)}")
        z["hn"] = hn; hn.sendall(inv.encode())
        return
    sock.sendall(antwort(msg, 200, "OK").encode())
threading.Thread(target=server, args=(Z, 5060, False, zentrale, "Zentrale"), daemon=True).start()
# --- Gegenstelle X ---
xs = {}
def gegenstelle(sock, msg):
    erste = msg.split("\r\n")[0]
    if erste.startswith("SIP/2.0"): return
    m = erste.split(" ")[0]
    if m == "ACK": return
    if m == "INVITE" and ";tag=" not in hdr(msg, "To")[0]:
        xs["inv"] = msg
        sock.sendall(antwort(msg, 200, "OK", "xt", f"Contact: <sip:x@{X}:5061;transport=tls>\r\n", SDP(X)).encode())
        return
    sock.sendall(antwort(msg, 200, "OK").encode())
threading.Thread(target=server, args=(X, 5061, True, gegenstelle, "X"), daemon=True).start()
time.sleep(0.5)
# --- App ---
app = verbinden(APP, (OEFF, 5061)); rx = []
VIA = lambda ip, br: f"Via: SIP/2.0/TLS {ip}:5999;rport;branch=z9hG4bK{br}\r\n"
def inv(cseq, auth=""):
    return (f"INVITE sip:x@{X} SIP/2.0\r\n{VIA(APP, 'ai'+str(cseq))}Max-Forwards: 70\r\nFrom: <sip:21@example.test>;tag=apptag\r\n"
            f"To: <sip:x@{X}>\r\nCall-ID: {CI}\r\nCSeq: {cseq} INVITE\r\nContact: <sip:21@{APP}:5999;transport=tls>\r\n{auth}"
            f"Content-Type: application/sdp\r\nContent-Length: {len(SDP_S)}\r\n\r\n{SDP_S}")
def warte(pred, t=4):
    e = time.time() + t
    while time.time() < e:
        for m in list(rx):
            if pred(m): return m
        time.sleep(0.05)
app.sendall(inv(1).encode())
# Leser erst nach dem ersten Senden (SSL-Socket: Lesen und Schreiben aus zwei Fäden beim Handshake störten sich)
threading.Thread(target=lesen, args=(app, lambda s, m: rx.append(m), "App"), daemon=True).start()
r407 = warte(lambda m: m.startswith("SIP/2.0 407"))
pa = hdr(r407, "Proxy-Authenticate")[0]
realm = re.search(r'realm="([^"]+)"', pa).group(1); nonce = re.search(r'nonce="([^"]+)"', pa).group(1)
md5 = lambda s: hashlib.md5(s.encode()).hexdigest()
uri = f"sip:x@{X}"
resp = md5(f"{md5('mobanna:'+realm+':probe-kw')}:{nonce}:{md5('INVITE:'+uri)}")
app.sendall(f"ACK sip:x@{X} SIP/2.0\r\n{VIA(APP,'ai1')}Max-Forwards: 70\r\nFrom: <sip:21@example.test>;tag=apptag\r\n{'To: '+hdr(r407,'To')[0]}\r\nCall-ID: {CI}\r\nCSeq: 1 ACK\r\nContent-Length: 0\r\n\r\n".encode())
rx.clear()
app.sendall(inv(2, f'Proxy-Authorization: Digest username="mobanna", realm="{realm}", nonce="{nonce}", uri="{uri}", response="{resp}"\r\n').encode())
if MODUS == "rr":
    e = time.time() + 6; a400 = None
    while time.time() < e and not a400:
        a400 = next((m for w, m in log if w == "Zentrale<-Rand(hn)" and m.startswith("SIP/2.0 400")), None)
        time.sleep(0.05)
    time.sleep(0.5)
    gut = bool(a400) and "inv" not in xs
    print(("OK  " if a400 else "FEHL"), "Haarnadel mit Record-Route: 400 an die Zentrale", (a400 or "").split("\r\n")[0])
    print(("OK  " if "inv" not in xs else "FEHL"), "Gegenstelle bekam kein INVITE")
    print("ALLE OK" if gut else "FEHLER")
    raise SystemExit(0 if gut else 1)
ok = warte(lambda m: m.startswith("SIP/2.0 200") and "INVITE" in hdr(m, "CSeq")[0], 6)
print("1 App-INVITE angenommen:", bool(ok))
if not ok:
    for w, m in log: print("----", w, "\n" + m[:700])
    raise SystemExit
rr = hdr(ok, "Record-Route"); app_route = "".join(f"Route: {r}\r\n" for r in reversed(", ".join(rr).split(", ")))
app_ct = re.search(r"<([^>]+)>", hdr(ok, "Contact")[0]).group(1); app_to = hdr(ok, "To")[0]
print("  Route der App:", app_route.replace("\r\n", " | "))
print("  Gegenstelle bekam INVITE mit Record-Route:", hdr(xs.get("inv", ""), "Record-Route"))
def app_req(sock, ip, m, cseq, br, body="", route=None):
    ct = "Content-Type: application/sdp\r\n" if body else ""
    return (f"{m} {app_ct} SIP/2.0\r\n{VIA(ip, br)}Max-Forwards: 70\r\nFrom: <sip:21@example.test>;tag=apptag\r\nTo: {app_to}\r\n"
            f"Call-ID: {CI}\r\nCSeq: {cseq} {m}\r\nContact: <sip:21@{ip}:5999;transport=tls>\r\n{app_route if route is None else route}{ct}Content-Length: {len(body)}\r\n\r\n{body}")
app.sendall(app_req(app, APP, "ACK", 2, "aa2").encode()); time.sleep(0.5)
x_rr = hdr(xs["inv"], "Record-Route"); x_route = "".join(f"Route: {r}\r\n" for r in ", ".join(x_rr).split(", "))
x_ct = re.search(r"<([^>]+)>", hdr(xs["inv"], "Contact")[0]).group(1)
def x_req(ip, m, cseq, br, body="", route=None):
    ct = "Content-Type: application/sdp\r\n" if body else ""
    return (f"{m} {x_ct} SIP/2.0\r\n{VIA(ip, br)}Max-Forwards: 70\r\nFrom: {hdr(xs['inv'],'To')[0]};tag=xt\r\nTo: {hdr(xs['inv'],'From')[0]}\r\n"
            f"Call-ID: {CI}\r\nCSeq: {cseq} {m}\r\nContact: <sip:x@{ip}:5061;transport=tls>\r\n{x_route if route is None else route}{ct}Content-Length: {len(body)}\r\n\r\n{body}")
def senden_und_antwort(src, text, cseqm):
    s = verbinden(src, (OEFF, 5061)); r = []
    s.sendall(text.encode())   # erst senden, dann lesen (SSL-Socket nicht gleichzeitig aus zwei Fäden)
    threading.Thread(target=lesen, args=(s, lambda so, m: r.append(m), src), daemon=True).start()
    e = time.time() + 3
    while time.time() < e:
        for m in r:
            if m.startswith("SIP/2.0") and not m.startswith("SIP/2.0 100") and cseqm in hdr(m, "CSeq")[0]: return m.split("\r\n")[0], s
        time.sleep(0.05)
    return "(keine Antwort)", s
def zentrale_bekam(m, art, ab):
    return [w for w, msg in log[ab:] if w.startswith("Zentrale") and msg.startswith(m + " ") and f"X-Telrise-Rand: {art}" in msg]
ergebnis = True
def pruefe(name, cond, info=""):
    global ergebnis; ergebnis &= bool(cond); print(("OK  " if cond else "FEHL"), name, info)
if MODUS == "leer":
    pruefe("ohne Geheimnis: Route der App ohne telrise-a", ";telrise-a=" not in app_route, app_route.replace("\r\n", " | "))
    n = len(log)
    a, _ = senden_und_antwort(APP, app_req(None, APP, "INVITE", 3, "lr3", SDP_S), "INVITE")
    pruefe("ohne Geheimnis: re-INVITE der App abgelehnt", "404" in a and not zentrale_bekam("INVITE", "app", n), a)
    a, _ = senden_und_antwort(APP, app_req(None, APP, "INVITE", 4, "lr4", SDP_S,
                                           route=app_route.replace(">", ";telrise-a=>", 1)), "INVITE")
    pruefe("ohne Geheimnis: leeres telrise-a abgelehnt", "404" in a and not zentrale_bekam("INVITE", "app", n), a)
    print("ALLE OK" if ergebnis else "FEHLER")
    raise SystemExit(0 if ergebnis else 1)
# 2 re-INVITE (Halten) der App
n = len(log); rx.clear()
app.sendall(app_req(app, APP, "INVITE", 3, "ar3", SDP_S.replace("m=audio", "a=sendonly\r\nm=audio")).encode())
r = warte(lambda m: m.startswith("SIP/2.0 200") and "3 INVITE" in hdr(m, "CSeq")[0])
pruefe("re-INVITE der App", r and zentrale_bekam("INVITE", "app", n), (r or "").split("\r\n")[0])
# 3 re-INVITE und INFO der Gegenstelle
n = len(log); a, _ = senden_und_antwort(X, x_req(X, "INVITE", 2, "xr2", SDP(X)), "INVITE")
pruefe("re-INVITE der Gegenstelle", a.startswith("SIP/2.0 200") and zentrale_bekam("INVITE", "ziel", n), a)
# 4 Fälschungen von dritter Adresse (beide Teile)
n0 = len(log)
a, _ = senden_und_antwort(DRITT, x_req(DRITT, "INFO", 3, "d1"), "INFO"); pruefe("Dritter mit Route der Gegenstelle", "404" in a, a)
ohne_a = re.sub(r";telrise-a=[0-9a-f]+", "", app_route)
pruefe("Route der App trägt telrise-a", ohne_a != app_route)
a, _ = senden_und_antwort(DRITT, app_req(None, DRITT, "INFO", 4, "d2", route=ohne_a), "INFO"); pruefe("Dritter mit Route der App ohne telrise-a", "404" in a, a)
falsch = re.sub(r";telrise-a=[0-9a-f]+", ";telrise-a=0123456789abcdef", app_route)
a, _ = senden_und_antwort(X, app_req(None, X, "INFO", 5, "d3", route=falsch), "INFO"); pruefe("Gegenstelle mit erfundenem telrise-a", "404" in a, a)
ohne_z = re.sub(r";telrise-z=1", "", x_route)
a, _ = senden_und_antwort(X, x_req(X, "INFO", 6, "d5", route=ohne_z), "INFO"); pruefe("Gegenstelle ohne telrise-z (Teil der App)", "404" in a, a)
a, _ = senden_und_antwort(APP, x_req(APP, "INFO", 7, "d4"), "INFO"); pruefe("App über den Teil der Gegenstelle", "404" in a, a)
pruefe("Abgelehntes nicht im Tunnel", not [w for w, m in log[n0:] if w.startswith("Zentrale") and m.startswith("INFO ")])
# 5 App wechselt die Adresse (Mobilnetz -> WLAN): Halten und BYE gehen weiter
n = len(log); a, _ = senden_und_antwort(NEU, app_req(None, NEU, "INVITE", 8, "an8", SDP_S.replace("m=audio", "a=sendonly\r\nm=audio")), "INVITE")
pruefe("re-INVITE der App von neuer Adresse", a.startswith("SIP/2.0 200") and zentrale_bekam("INVITE", "app", n), a)
# 6 BYE der Gegenstelle, BYE der App von der neuen Adresse
n = len(log); a, _ = senden_und_antwort(X, x_req(X, "BYE", 9, "xb"), "BYE")
pruefe("BYE der Gegenstelle", a.startswith("SIP/2.0 200") and zentrale_bekam("BYE", "ziel", n), a)
n = len(log); a, _ = senden_und_antwort(NEU, app_req(None, NEU, "BYE", 10, "ab10"), "BYE")
pruefe("BYE der App von neuer Adresse", a.startswith("SIP/2.0 200") and zentrale_bekam("BYE", "app", n), a)
print("Call-ID:", CI)
print("ALLE OK" if ergebnis else "FEHLER")
raise SystemExit(0 if ergebnis else 1)
