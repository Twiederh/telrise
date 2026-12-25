"""Ruft die Test-App mit dem Videoangebot an, das von einem Cisco 8845 bei den Apps ankommt (H.264 nur mit
packetization-mode=0, dazu H.265 von Asterisk). Die Antwort muss H.264 in derselben Variante enthalten."""
import base64, os, re, socket, sys, time

ip, port = sys.argv[1], int(sys.argv[2])
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
s.bind((ip, 0))
s.settimeout(1)
ich, ci = s.getsockname()[1], os.urandom(8).hex()
key = base64.b64encode(os.urandom(30)).decode()
sdp = "\r\n".join([
    "v=0", f"o=- 1 1 IN IP4 {ip}", "s=-", f"c=IN IP4 {ip}", "t=0 0",
    "m=audio 43096 RTP/SAVP 9 0 8", f"a=crypto:1 AES_CM_128_HMAC_SHA1_80 inline:{key}", "a=sendrecv",
    "m=video 42658 RTP/SAVP 99 109", "a=rtpmap:99 H264/90000",
    "a=fmtp:99 max-mbps=108000;max-fs=3600;max-rcmd-nalu-size=256000;packetization-mode=0;"
    "level-asymmetry-allowed=1;profile-level-id=428016",
    "a=rtpmap:109 H265/90000", f"a=crypto:1 AES_CM_128_HMAC_SHA1_80 inline:{key}", "a=sendrecv", ""])


def sende(methode, to, cseq, text=""):
    s.sendto((f"{methode} sip:B@{ip}:{port} SIP/2.0\r\nVia: SIP/2.0/UDP {ip}:{ich};branch=z9hG4bK{methode}{ci};rport\r\n"
              f"Max-Forwards: 70\r\nFrom: <sip:8845@{ip}>;tag=1\r\nTo: {to}\r\nCall-ID: {ci}\r\nCSeq: {cseq} {methode}\r\n"
              f"Contact: <sip:8845@{ip}:{ich}>\r\n" + ("Content-Type: application/sdp\r\n" if text else "")
              + f"Content-Length: {len(text)}\r\n\r\n{text}").encode(), (ip, port))


ziel, ende, antwort = f"<sip:B@{ip}>", time.time() + 8, ""
sende("INVITE", ziel, 1, sdp)
while time.time() < ende and not antwort:
    try:
        d = s.recv(65535).decode(errors="replace")
    except socket.timeout:
        continue
    if re.match(r"SIP/2.0 [2-6]", d):
        antwort = d
to = re.search(r"(?mi)^To: *(.*?)\r$", antwort)
to = to.group(1) if to else ziel
sende("ACK", to, 1)
time.sleep(1)
sende("BYE", to, 2)
video = antwort[antwort.find("m=video"):] if "m=video" in antwort else ""
print("Antwort:", antwort.split("\r\n")[0], "|", " | ".join(re.findall(r"m=video.*|a=(?:rtpmap|fmtp).*", video)).replace("\r", ""))
sys.exit(0 if re.search(r"m=video [1-9]\d* \S+ 99\b", video) and re.search(r"a=fmtp:99 .*packetization-mode=0", video) else 1)
