"""Test der Jitsi-Anbindung (jitsi.py, kamailio/passwd2htable.py --conf). Start: python3 tests/test_jitsi.py"""
import os, sys, tempfile, subprocess
from pathlib import Path
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
import jitsi as J


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


A = "net.java.sip.communicator.impl.protocol.sip.acc1403273890647"
PROPS = f"""# Kommentar
org.jitsi.jigasi.DEFAULT_JVB_ROOM_NAME=siptest@conference.jitsi.example.de
org.jitsi.jigasi.MUC_SERVICE_ADDRESS=conference.jitsi.example.de
org.jitsi.jigasi.SIP_PORT=5060
{A}=acc1403273890647
{A}.ACCOUNT_UID=SIP\\:jitsi
{A}.USER_ID=jitsi
{A}.PROXY_ADDRESS=192.168.30.4
{A}.PROXY_PORT=5060
{A}.IS_PROXY_OVERRIDDEN=true
{A}.PREFERRED_TRANSPORT=UDP
{A}.Encodings.G722/8000=700
{A}.Encodings.PCMA/8000=600
{A}.Encodings.PCMU/8000=650
{A}.Encodings.opus/48000=1000
#org.jitsi.jigasi.xmpp.acc.USER_ID=SOME_USER@SOME_DOMAIN
net.java.sip.communicator.impl.protocol.jabber.acc-xmpp-1.USER_ID=jigasi@auth.jitsi.example.de
net.java.sip.communicator.impl.protocol.jabber.acc-xmpp-1.PASSWORD=geheim
net.java.sip.communicator.impl.protocol.jabber.acc-xmpp-1.DOMAIN_BASE=jitsi.example.de
#base64 AES keyLength:256 or 128
net.java.sip.communicator.impl.protocol.jabber.acc-xmpp-1.PASSWORD=
"""
p = J.parse_props(PROPS)
m = J.model(p, "192.168.10.110", 5068)
check(m["account"] == "acc1403273890647" and m["proxy"] == "192.168.30.4" and not m["via_kamailio"], "SIP-Konto erkannt")
check(m["domain"] == "jitsi.example.de" and m["muc"] == "conference.jitsi.example.de" and m["sip_port"] == 5060, "Domain, MUC, Port")
check(m["encodings"]["opus/48000"] == 1000 and not m["xmpp_login"], "Codecs, anonym")

ch = J.changes_for(p, {"kamailio": True}, "192.168.10.110", 5068)
new = J.set_props(PROPS, ch)
m2 = J.model(J.parse_props(new), "192.168.10.110", 5068)
check(m2["via_kamailio"] and m2["proxy_port"] == "5068", "Mit Kamailio verbinden")
check("#org.jitsi.jigasi.xmpp.acc.USER_ID=SOME_USER" in new and "ACCOUNT_UID=SIP\\:jitsi" in new, "Kommentare und Escapes bleiben")
check(new.count(f"{A}.PROXY_ADDRESS=") == 1, "Wert an seiner Stelle geändert, nicht doppelt")

ch = J.changes_for(p, {"xmpp_login": True, "default_room": "team", "trust_all": False,
                       "encodings": {"opus/48000": 0, "G722/8000": 900, "PCMA/8000": 800, "PCMU/8000": 0}}, "192.168.10.110", 5068)
new = J.set_props(PROPS, ch)
q = J.parse_props(new)
check(q["org.jitsi.jigasi.xmpp.acc.USER_ID"] == "jigasi@auth.jitsi.example.de" and q["org.jitsi.jigasi.xmpp.acc.PASS"] == "geheim"
      and q["org.jitsi.jigasi.xmpp.acc.ANONYMOUS_AUTH"] == "false", "Anmeldung mit dem Jigasi-Konto")
check(q[J.K_ROOM] == "team@conference.jitsi.example.de" and q[f"{A}.Encodings.opus/48000"] == "0", "Standard-Raum, Codecs")
check(J.K_TRUST not in q, "Zertifikatsprüfung bleibt an")
ch = J.changes_for(p, {"encodings": {"H264/90000": 500, "VP8/90000": 0}}, "192.168.10.110", 5068)
check(ch[f"{A}.Encodings.H264/90000"] == "500" and ch[f"{A}.Encodings.VP8/90000"] == "0", "Video-Codecs, Audio bleibt")
sc = J.g722_script()
import base64 as _b, io as _io, re as _re, tarfile as _tf
blob = _re.search(r"<<'TELRISE_G722'\n(.*?)TELRISE_G722\n", sc, _re.S).group(1)
names = _tf.open(fileobj=_io.BytesIO(_b.b64decode(blob)), mode="r:gz").getnames()
check("jng722.c" in names and "g722_encode.c" in names and "LICENSE" in names and J.G722_LIB in sc, "G.722-Skript mit Quellen")
for bad in ({"encodings": {c: 0 for c in J.AUDIO_CODECS}}, {"proxy": "a b"}, {"default_room": "Raum mit Leerzeichen"}, {"user_id": "a;b"}):
    try:
        J.changes_for(p, bad, "192.168.10.110", 5068)
        check(False, f"abgelehnt: {bad}")
    except J.JitsiError:
        check(True, f"abgelehnt: {list(bad)[0]}")

rooms = J.check_rooms([{"number": "8888", "room": "siptest", "name": ""}, {"number": "8801", "room": "Team", "name": "team"},
                       {"number": "", "room": "", "name": ""}])
check(len(rooms) == 2 and rooms[1]["room"] == "team", "Räume geprüft")
try:
    J.check_rooms([{"number": "8888", "room": "a"}, {"number": "8888", "room": "b"}])
    check(False, "doppelte Nummer")
except J.JitsiError:
    check(True, "doppelte Nummer abgelehnt")

conf = J.conf_file("192.168.30.111", 5060, rooms, "conference.jitsi.example.de")
check("@ip 192.168.30.111" in conf and "8801 team@conference.jitsi.example.de" in conf and "=team team@" in conf, "Datei für Kamailio")
d = Path(tempfile.mkdtemp())
(d / "conferences").write_text(conf + "kaputt:zeile x\n")
out = subprocess.run([sys.executable, f"{ROOT}/kamailio/passwd2htable.py", "--conf", str(d / "conferences"), str(d / "db")],
                     capture_output=True, text=True)
tab = (d / "db" / "conf_room").read_text()
check(out.returncode == 0 and out.stdout.strip() == "changed", "passwd2htable --conf")
check("8888:0:0:siptest@conference.jitsi.example.de:0" in tab and "=team:0:0:team@" in tab and "@port:0:0:5060:0" in tab
      and "kaputt" not in tab, "Tabelle conf_room")
check("~" not in conf, "mit CME keine Rückwärtseinträge (Datei unverändert)")
conf_a = J.conf_file("192.168.30.111", 5060, rooms, "conference.jitsi.example.de", rueck=True)
check("~team@conference.jitsi.example.de 1" in conf_a and conf_a.count("~siptest@conference.jitsi.example.de 1") == 1, "Anlage: Raum -> 1")
(d / "conferences").write_text(conf_a)
subprocess.run([sys.executable, f"{ROOT}/kamailio/passwd2htable.py", "--conf", str(d / "conferences"), str(d / "db")], check=True)
check("~team@conference.jitsi.example.de:0:0:1:0" in (d / "db" / "conf_room").read_text(), "Tabelle conf_room mit Rückwärtseintrag")

CFG = """dial-peer voice 1 voip
 description sipgate
 destination-pattern 0T
 session target ipv4:217.10.68.150
dial-peer voice 8888 voip
 description Jigasi Trunk
 destination-pattern 8888
 session protocol sipv2
 session target ipv4:192.168.30.111:5060
 voice-class codec 3
 voice-class sip bind control source-interface GigabitEthernet0/0/0
 voice-class sip bind media source-interface GigabitEthernet0/0/0
dial-peer voice 8800 voip
 description Jitsi-Konferenz alt
 destination-pattern 8700
 session target ipv4:192.168.10.110:5068
"""
lines = J.cme_lines(rooms, CFG, "192.168.10.110", 5068, "192.168.30.111", True)
txt = "\n".join(lines)
print(txt)
check("dial-peer voice 8888 voip" in lines and " session target ipv4:192.168.10.110:5068" in lines, "alter Dial-Peer 8888 übernommen")
check(" no voice-class sip bind control source-interface GigabitEthernet0/0/0" in lines, "Bindung an die Schnittstelle entfernt")
check("no dial-peer voice 8800 voip" in lines, "Raum ohne Nummer mehr: Dial-Peer weg")
check("dial-peer voice 8801 voip" in lines and " destination-pattern 8801" in lines, "neuer Dial-Peer mit freiem Tag")
check(" pattern 192\\.168\\.10\\.110:5068" in lines and " incoming uri via JITSI" in lines, "Dial-Peer für Jigasi -> CME")
check("dial-peer voice 1 voip" not in lines, "fremde Dial-Peers bleiben")
CFG2 = CFG + "dial-peer voice 8890 voip\n description " + J.OUT_DESC + "\n incoming uri via JITSI\n"
lines = J.cme_lines([], CFG2, "192.168.10.110", 5068, "192.168.30.111", False)
check("no dial-peer voice 8890 voip" in lines and "no voice class uri JITSI" in lines and "no dial-peer voice 8888 voip" in lines,
      "alles abbauen")
hook = J.prosody_hook("/etc/letsencrypt/live/jitsi.example.de", ["jitsi.example.de", "auth.jitsi.example.de"])
check("/etc/prosody/certs/auth.jitsi.example.de.key" in hook and "systemctl restart prosody" in hook, "Renewal-Hook")
r = subprocess.run(["sh", "-n"], input=hook, text=True, capture_output=True)
check(r.returncode == 0, f"Hook ist gültiges sh {r.stderr}")
# Jigasi in token_verification_allowlist (Prosody): mit Attrappen für systemctl/prosodyctl und eigener Datei
PCFG = """VirtualHost "jitsi.example.de"
    authentication = "token"
Component "conference.jitsi.example.de" "muc"
    modules_enabled = {
        "token_verification";
    }
    admins = { "focus@auth.jitsi.example.de" }
    muc_room_locking = false
Component "breakout.jitsi.example.de" "muc"
    admins = { "focus@auth.jitsi.example.de" }
"""
d2 = Path(tempfile.mkdtemp())
(d2 / "bin").mkdir()
for b in ("systemctl", "prosodyctl", "sleep", "chown", "chmod"):   # --reference gibt es nur unter Linux
    (d2 / "bin" / b).write_text("#!/bin/sh\nexit 0\n"); os.chmod(d2 / "bin" / b, 0o755)
cfgf = d2 / "jitsi.example.de.cfg.lua"
cfgf.write_text(PCFG)
scr = J.prosody_allow_script("jitsi.example.de", "jigasi@auth.jitsi.example.de").replace(
    "/etc/prosody/conf.d/jitsi.example.de.cfg.lua", str(cfgf))
env = dict(os.environ, PATH=f"{d2 / 'bin'}:{os.environ['PATH']}")
r1 = subprocess.run(["sh", "-s"], input=scr, text=True, capture_output=True, env=env)
new = cfgf.read_text()
check(r1.returncode == 0 and "ALLOW=neu" in r1.stdout, f"Allowlist eingetragen {r1.stdout}{r1.stderr}")
check(new.count('token_verification_allowlist = { "jigasi@auth.jitsi.example.de" }') == 1
      and new.index("token_verification_allowlist") < new.index("breakout"), "nur in der Konferenz-Komponente")
r2 = subprocess.run(["sh", "-s"], input=scr, text=True, capture_output=True, env=env)
check("ALLOW=schon" in r2.stdout and cfgf.read_text() == new, "zweiter Lauf ändert nichts")
cfgf.write_text(PCFG.replace('    muc_room_locking', '    token_verification_allowlist = { "other@x.de" }\n    muc_room_locking'))
r3 = subprocess.run(["sh", "-s"], input=scr, text=True, capture_output=True, env=env)
check("ALLOW=neu" in r3.stdout and '{ "jigasi@auth.jitsi.example.de", "other@x.de" }' in cfgf.read_text(),
      "vorhandene Liste ergänzt")
# Jicofo: trusted-domains
jf = d2 / "jicofo.conf"
jf.write_text('jicofo {\n  xmpp: {\n    client: {\n      username: "focus"\n    }\n    trusted-domains: [ "recorder.jitsi.example.de" ]\n  }\n}\n')
js = J.jicofo_trust_script("auth.jitsi.example.de").replace("/etc/jitsi/jicofo/jicofo.conf", str(jf))
r4 = subprocess.run(["sh", "-s"], input=js, text=True, capture_output=True, env=env)
check("TRUST=neu" in r4.stdout and 'trusted-domains: [ "auth.jitsi.example.de", "recorder.jitsi.example.de" ]' in jf.read_text(),
      f"Jicofo trusted-domains ergänzt {r4.stderr}")
r5 = subprocess.run(["sh", "-s"], input=js, text=True, capture_output=True, env=env)
check("TRUST=schon" in r5.stdout, "zweiter Lauf ändert Jicofo nicht")
# Lobby-Mitteilungen: Benachrichtigen-Liste und Modul auf der Lobby-Komponente
check(J.check_notify("201, a.b@example.de;201  +4930274191283") == ["201", "a.b@example.de", "+4930274191283"], "Benachrichtigen geprüft")
try:
    J.check_notify("201, kein mail")
    check(False, "Benachrichtigen: Unsinn")
except J.JitsiError:
    check(True, "Benachrichtigen: Unsinn abgelehnt")
r = J.check_rooms([{"number": "8801", "room": "team", "name": "", "notify": "201"}])
check(r[0]["notify"] == ["201"], "Raum mit Benachrichtigen")
LCFG = PCFG + """Component "lobby.jitsi.example.de" "muc"
    storage = "memory"
    modules_enabled = {
        "muc_rate_limit";
    }
    muc_room_locking = false
Component "metadata.jitsi.example.de" "room_metadata_component"
"""
lf = d2 / "jitsi.example.de.cfg.lua"
lf.write_text(LCFG)
mod = d2 / "mod.lua"
SEC = "A" * 24


def lscr(url, cfg=lf):
    return J.prosody_lobby_script("jitsi.example.de", url, SEC).replace(
        "/etc/prosody/conf.d/jitsi.example.de.cfg.lua", str(cfg)).replace(
        "/usr/share/jitsi-meet/prosody-plugins/mod_telrise_lobby_notify.lua", str(mod))


U = "https://telrise.example.de/hooks/jitsi/lobby"
r6 = subprocess.run(["sh", "-s"], input=lscr(U), text=True, capture_output=True, env=env)
new = lf.read_text()
lob = new[new.index('Component "lobby.'):new.index('Component "metadata')]
check(r6.returncode == 0 and "LOBBY=neu" in r6.stdout, f"Lobby-Modul eingerichtet {r6.stdout}{r6.stderr}")
check(f'telrise_lobby_notify_url = "{U}"' in lob and f'telrise_lobby_notify_secret = "{SEC}"' in lob
      and lob.count('"telrise_lobby_notify";') == 1 and '"muc_rate_limit";' in lob, "nur in der Lobby-Komponente")
check("muc-occupant-joined" in mod.read_text(), "Lua-Modul abgelegt")
r7 = subprocess.run(["sh", "-s"], input=lscr(U), text=True, capture_output=True, env=env)
check("LOBBY=schon" in r7.stdout and lf.read_text() == new, "zweiter Lauf ändert nichts")
r8 = subprocess.run(["sh", "-s"], input=lscr("https://neu.example.de/hooks/jitsi/lobby"), text=True, capture_output=True, env=env)
lob = lf.read_text()
check("LOBBY=neu" in r8.stdout and lob.count("telrise_lobby_notify_url") == 1 and "neu.example.de" in lob
      and lob.count('"telrise_lobby_notify";') == 1, "neue Adresse ersetzt die alte")
lf2 = d2 / "ohne.cfg.lua"
lf2.write_text(PCFG + 'Component "lobby.jitsi.example.de" "muc"\n    storage = "memory"\n')
subprocess.run(["sh", "-s"], input=lscr(U, lf2), text=True, capture_output=True, env=env)
subprocess.run(["sh", "-s"], input=lscr("https://x.example.de/h", lf2), text=True, capture_output=True, env=env)
o = lf2.read_text()
check(o.count("modules_enabled") == 2 and o.count('"telrise_lobby_notify";') == 1 and "x.example.de" in o,
      "Lobby ohne modules_enabled")
try:
    J.prosody_lobby_script("jitsi.example.de", "https://x/'; rm -rf /", SEC)
    check(False, "Adresse mit Sonderzeichen")
except J.JitsiError:
    check(True, "Adresse mit Sonderzeichen abgelehnt")
# Warteraum (Asterisk)
dp = J.confwait_dialplan("192.168.10.110", 5068, "telrise-abc", "/etc/asterisk/telrise/confwait.hdr", "http://telrise:8080/hooks/jitsi/confwait")
check("[telrise-confwait]" in dp and "PJSIP/kamailio/sip:conf@192.168.10.110:5068" in dp and "MusicOnHold(telrise-abc,15)" in dp
      and "PJSIP_HEADER(add,X-Telrise-Room)" in dp, "Dialplan Warteraum")
check("Wait(15)" in J.confwait_dialplan("192.168.10.110", 5068, "", "/x", "http://h/x"), "ohne Wartemusik: Stille")
for bad in (("1.2.3.4; rm", "m"), ("192.168.10.110", "a;b")):
    try:
        J.confwait_dialplan(bad[0], 5068, bad[1], "/x", "http://h/x")
        check(False, f"Warteraum abgelehnt {bad}")
    except J.JitsiError:
        check(True, f"Warteraum abgelehnt {bad}")
check(J.moh_classes("; Telefonmann\n[telrise-5c4f37]\nmode=files\n[telrise-x]\n") == [{"id": "telrise-5c4f37", "name": "Telefonmann"},
      {"id": "telrise-x", "name": "telrise-x"}], "Wartemusik-Klassen")

# --- Warteraum: mit CME unverändert, in der Anlage Raum aus der Variablen ---
vorher = Path(ROOT, "tests/daten/confwait-cme-vorher.conf").read_text()
check(J.confwait_dialplan("192.168.10.110", 5068, "telrise-abc", "/etc/asterisk/telrise/confwait.hdr",
                          "http://telrise:8080/hooks/jitsi/confwait") == vorher, "Warteraum mit CME Zeichen für Zeichen gleich")
da = J.confwait_dialplan("192.168.10.110", 5068, "default", "/etc/asterisk/telrise/confwait.hdr", "http://telrise:8080/hooks/jitsi/confwait", anlage=True)
check("${JITSI_RAUM}" in da.splitlines()[3] and "PJSIP_HEADER(read,X-Telrise-Room)" not in da, "Anlage: Raum aus JITSI_RAUM, nie aus der Kopfzeile")
check("FILTER(-a-z0-9._@," in da.splitlines()[3], "Anlage: Bindestrich im Raumnamen bleibt")
check(da.splitlines()[4:] == vorher.replace("telrise-abc", "default").splitlines()[4:], "Anlage: Rest wie mit CME")

# --- Räume in der Anlage: Nummernraum, keine Dial-Peers ---
from flask import Flask
os.environ["VM_HOST_IP"] = "192.168.10.110"
os.environ["PHONEAPP_DATA_DIR"] = tempfile.mkdtemp()


class Fehler(Exception):
    pass


class AnlageAttrappe:
    import threading
    lock = threading.RLock()

    def __init__(self):
        self.geprueft, self.neu, self.weg = [], 0, []

    def nummer_frei(self, nummer):
        self.geprueft.append(nummer)
        if nummer == "21":
            raise J.JitsiError("Die Nummer 21 gibt es schon (Anschluss).")

    def noch_benutzt(self, weg):
        self.weg.append(set(weg))
        if "8800" in weg:
            raise J.JitsiError("Wird noch benutzt: Rufnummer +4930274191299.")

    def wahlplan_neu(self):
        self.neu += 1


def nie(*a, **k):
    raise AssertionError("mit Anlage keine Dial-Peers")


J.cme_lines = nie
ja = Flask("t")
att = AnlageAttrappe()
J.register(ja, None, nie, True, Path(tempfile.mkdtemp()), anlage=att)
jc = ja.test_client()
r = jc.post("/api/jitsi/rooms", json={"rooms": [{"number": "21", "room": "team"}]})
check(r.status_code == 400 and r.get_json()["error"] == "Die Nummer 21 gibt es schon (Anschluss).", f"belegte Nummer: {r.get_json()}")
check(att.neu == 0, "abgelehnt: Wählplan nicht neu")
r = jc.post("/api/jitsi/rooms", json={"rooms": [{"number": "8800", "room": "team-a"}]})
check(r.status_code == 200 and r.get_json()["ok"] and att.neu == 1, f"Raum gespeichert {r.get_json()}")
check(r.get_json()["config"] == [], "keine Zeilen für die CME")
r = jc.post("/api/jitsi/rooms", json={"rooms": [{"number": "", "name": "nurname", "room": "x"}]})
check(r.status_code == 400 and "Nummer" in r.get_json()["error"], f"Anlage: Nummer Pflicht {r.get_json()}")
r = jc.post("/api/jitsi/rooms", json={"rooms": [{"number": "8801", "room": "team-a"}]})
check(r.status_code == 400 and "Wird noch benutzt" in r.get_json()["error"] and att.weg[-1] == {"8800"}, "umnummerieren mit Rufnummer darauf")
check(jc.get("/api/jitsi").get_json()["anlage"] is True, "GET /api/jitsi meldet anlage")
check(jc.get("/api/jitsi").get_json()["cme_peers"] == [], "keine Dial-Peers in der Anlage")
print("alles ok")
