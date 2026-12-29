"""Test der Softphone-Verwaltung in telrise (phoneapp.py) zusammen mit dem push-relay. Start: TELRISE_DEMO=true python3 tests/test_phoneapp.py"""
import os, sys, json, subprocess, tempfile, io, time
d = tempfile.mkdtemp()
os.environ.update(VM_CONFIG_DIR=d+"/cfg", PHONEAPP_DATA_DIR=d+"/push", VM_REC_DIR=d+"/rec", APNS_TEAM_ID="ABCDE12345",
                  CME_HOST="192.168.20.4", VM_HOST_IP="192.168.10.110", SIP_GW_NAME="sip.example.com")
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
import shutil
P = tempfile.gettempdir() + "/telrise-demo-push"
shutil.rmtree(P, ignore_errors=True)
shutil.rmtree(tempfile.gettempdir() + "/telrise-demo-vm", ignore_errors=True)
import telrise
from pathlib import Path
from db import open_db
DB = open_db(Path(tempfile.gettempdir() + "/telrise-demo-vm/config"))
app = telrise.create_app(telrise.DemoRouter())
c = app.test_client()
def check(cond, msg): print("✓" if cond else "✗", msg); assert cond, msg
pa = app.config.get("RECORDING")
check(pa and "active" in pa, "Aufzeichnung stellt active/set bereit")
j = c.get("/api/phoneapp").get_json()
check(j["ok"] and j["token"] and j["gateway_host"] == "sip.example.com", f"Status {j.get('gateway_host')}")
tok = j["token"]
check(c.get("/client/v1/info?ext=21").status_code == 401, "Client ohne Schlüssel -> 401")
check(c.get("/client/v1/info?ext=21", headers={"Authorization": "Bearer falsch"}).status_code == 401, "falscher Schlüssel -> 401")
H = {"Authorization": f"Bearer {tok}"}
i = c.get("/client/v1/info?ext=21", headers=H).get_json()
print(json.dumps(i, indent=1))
check(i["ok"] and i["device_name"] == "CSF21" and i["localpush"]["secret"], "Info für die App")
check(c.get("/client/v1/info?ext=abc", headers=H).status_code == 400, "ungültige Nebenstelle")
# Authentication URL der Tischtelefone
check(j["exec_password"].startswith("•") and j["secret"].startswith("•") and i["localpush"]["secret"] not in str(j), "Karte zeigt Geheimnisse nur verdeckt")
g = c.post("/api/phoneapp/geheimnisse", json={}).get_json()
check(g["ok"] and g["token"] == j["token"] and g["secret"] == i["localpush"]["secret"], "Klartext nur auf Anforderung")
pw = g["exec_password"]
check(j["exec_user"] == "telrise" and len(pw) == 15 and pw.isalnum(), "Steuerungs-Zugang erzeugt")
check(i["deskphone"]["password"] == pw, "App bekommt den Steuerungs-Zugang")
check(c.get(f"/ipphone/authenticate?UserID=telrise&Password={pw}&devicename=SEP001122334455").get_data(as_text=True) == "AUTHORIZED", "richtiges Passwort -> AUTHORIZED")
check(c.get("/ipphone/authenticate.asp?UserID=telrise&Password=falsch").get_data(as_text=True) == "UN-AUTHORIZED", "falsches Passwort -> UN-AUTHORIZED")
# APNs-Schluessel
gen = subprocess.run(["openssl", "ecparam", "-name", "prime256v1", "-genkey", "-noout"], capture_output=True, check=True).stdout
pk8 = subprocess.run(["openssl", "pkcs8", "-topk8", "-nocrypt"], input=gen, capture_output=True, check=True).stdout
rsa = subprocess.run(["openssl", "genrsa", "2048"], capture_output=True, check=True).stdout
rsa8 = subprocess.run(["openssl", "pkcs8", "-topk8", "-nocrypt"], input=rsa, capture_output=True, check=True).stdout
def up(data, name, **kw):
    form = {"team_id": "ABCDE12345", "env": "auto", **kw}
    if data is not None: form["keyfile"] = (io.BytesIO(data), name)
    return c.post("/api/phoneapp/apns", data=form, headers={"X-Telrise-Request": "1"}, content_type="multipart/form-data")
r = up(rsa8, "AuthKey_ABCDE12345.p8"); check(r.status_code == 400 and "P-256" in r.get_json()["error"], "RSA abgelehnt")
r = up(None, "x"); check(r.status_code == 400, "ohne Datei beim ersten Mal abgelehnt")
r = up(pk8, "AuthKey_ABCDE12345.p8"); check(r.get_json()["ok"], "Schlüssel gespeichert, Key-ID aus Dateiname")
check(oct(os.stat(P+"/apns/AuthKey.p8").st_mode)[-3:] == "600", "Datei 0600")
r = up(None, "", env="sandbox"); check(r.get_json()["ok"], "nur Umgebung geändert")
m = json.load(open(P+"/apns/apns.json")); check(m["key_id"] == "ABCDE12345" and m["env"] == "sandbox", "apns.json")
# Relay liest das
os.environ.update(RELAY_DATA_DIR=P, APNS_KEY_PATH="/nonexistent")
sys.path.insert(0, os.path.join(ROOT, "push-relay"))
import relay, jwt
cfg = relay.Config(); apns = relay.APNs(cfg)
check(apns.configured and apns.env == "sandbox", "Relay sieht den Schlüssel")
t1 = apns._token(); check(jwt.get_unverified_header(t1)["kid"] == "ABCDE12345", "JWT mit Key-ID")
time.sleep(0.02); up(pk8, "AuthKey_ZZZZZ99999.p8")
t2 = apns._token(); check(jwt.get_unverified_header(t2)["kid"] == "ZZZZZ99999", "Relay erneuert JWT nach Änderung durch telrise")
check(cfg.secret() == i["localpush"]["secret"], "Relay nutzt das Secret aus telrise")
old = cfg.secret(); c.post("/api/phoneapp/renew", json={"what": "secret"}); check(cfg.secret() != old, "neues Secret")
c.post("/api/phoneapp/renew", json={"what": "token"})
check(c.get("/client/v1/info?ext=21", headers=H).status_code == 401, "alter App-Schlüssel ungültig")
check(c.delete("/api/phoneapp/apns").get_json()["ok"] and not apns.configured, "Schlüssel gelöscht")
r = c.post("/api/phoneapp/settings", json={"gateway_host": "sip gw", "gateway_port": 5062}); check(r.status_code == 400, "ungültiger Host")
r = c.post("/api/phoneapp/settings", json={"gateway_host": "192.168.10.110", "gateway_port": 5062, "localpush_port": 5072, "ssids": "A, B"})
check(r.get_json()["ok"], "Einstellungen gespeichert")
# Aufzeichnung: Demo-Status
tok = c.get("/api/phoneapp").get_json()["token"]; H = {"Authorization": f"Bearer {tok}"}
st = {"time": time.time(), "active": [{"id": "20261122-160000-abcdef", "numbers": ["21", "+4971112345678"], "recording": False, "start": time.time() - 10}]}
os.makedirs(d+"/rec", exist_ok=True)
import recording
recdir = None
for p in [d+"/rec", tempfile.gettempdir() + "/telrise-demo-rec"]:
    os.makedirs(p, exist_ok=True); json.dump(st, open(p + "/.status.json", "w"))
calls = c.get("/client/v1/calls?ext=21", headers=H).get_json()
print(calls)
check(calls["ok"] and len(calls["calls"]) == 1 and calls["calls"][0]["other"] == "+4971112345678", "laufendes Gespräch der Nebenstelle")
check(c.get("/client/v1/calls?ext=22", headers=H).get_json()["calls"] == [], "fremde Nebenstelle sieht nichts")
r = c.post("/client/v1/calls/20261122-160000-abcdef", json={"ext": "21", "on": True}, headers=H)
check(r.get_json().get("ok"), "Aufnahme einschalten")
r = c.post("/client/v1/calls/20261122-160000-abcdef", json={"ext": "22", "on": True}, headers=H)
check(r.status_code == 400, "fremde Nebenstelle darf nicht schalten")
# Mitteilungen: Push-Token eines Mobilgeräts, gehaltenes Gespräch -> Auftrag im outbox-Ordner des Relays
import glob
DB.put("telrise-phoneapp-mobile", {"MOBIphone": {"number": "+4930274191283", "password": "x"}})
r = c.post("/client/v1/push", json={"device": "mobiphone", "token": "ab" * 32, "env": "prod"}, headers=H)
check(r.get_json().get("ok"), "Push-Token speichern")
check(c.post("/client/v1/push", json={"device": "Fremd", "token": "ab" * 32}, headers=H).status_code == 400,
      "unbekanntes Gerät -> 400")
app.config["PHONEAPP_MOBILE"]["notify_held"]("held", "+4930274191283", {
    "call_id": "3E11@192.168.20.4", "local_tag": "5006ab", "remote_tag": "13ED",
    "remote_uri": "sip:001796907106@192.168.20.4", "remote_name": "Thomas Handy"}, "sip:+49@192.168.20.46")
jobs = [json.load(open(f)) for p in (d + "/push", tempfile.gettempdir() + "/telrise-demo-push")
        for f in glob.glob(p + "/outbox/*.json")]
check(len(jobs) == 1 and jobs[0]["token"] == "ab" * 32 and jobs[0]["payload"]["aps"]["category"] == "HELD_CALL"
      and jobs[0]["payload"]["held"]["localTag"] == "5006ab", "Mitteilung „gehalten“ für den Relay")
# Sprache der App: Mitteilung übersetzt, ohne Angabe deutsch
import sprachen
check(jobs[0]["payload"]["aps"]["alert"]["body"] == "Gehalten – tippen zum Übernehmen", "ohne Sprache deutsch")
check(sprachen.text("en", "Gehalten – tippen zum Übernehmen") == "On hold – tap to take over"
      and sprachen.text("en", "{0} wartet – tippen zum Öffnen", "Tom") == "Tom is waiting – tap to open"
      and sprachen.text("xx", "Neue Nachricht") == "Neue Nachricht", "Mitteilungen auf Englisch")
r = c.post("/client/v1/push", json={"device": "mobiphone", "token": "ab" * 32, "env": "prod", "sprache": "en"}, headers=H)
check(DB.get("telrise-phoneapp-mobile", {})["MOBIphone"]["apns"].get("sprache") == "en", "Sprache der App gespeichert")
# Eine App hält selbst (alle Apps einer Nummer sind für die CME EIN Pool): Mitteilung an die ANDEREN Apps
mm = DB.get("telrise-phoneapp-mobile", {}); mm["MOBipad"] = {"number": "+4930274191283", "password": "y",
                                           "apns": {"token": "cd" * 32, "env": "sandbox"}}
DB.put("telrise-phoneapp-mobile", mm)
for p in (d + "/push", tempfile.gettempdir() + "/telrise-demo-push"):
    for f in glob.glob(p + "/outbox/*.json"): os.remove(f)
def outjobs():
    return [json.load(open(f)) for p in (d + "/push", tempfile.gettempdir() + "/telrise-demo-push")
            for f in sorted(glob.glob(p + "/outbox/*.json"))]
ev_last = c.get("/client/v1/events?ext=4930274191283&since=0", headers=H).get_json()["last"]
r = c.post("/client/v1/held", json={"device": "MOBIphone", "held": "1", "callId": "AF49@192.168.20.4",
           "localTag": "c1a0", "remoteTag": "1609", "remoteURI": "sip:admin@192.168.20.4", "remoteName": "Thomas"},
           headers=H)
j = outjobs()
check(r.get_json().get("sent") == 1 and len(j) == 1 and j[0]["token"] == "cd" * 32 and j[0]["env"] == "sandbox"
      and j[0]["payload"]["held"] == {"callId": "AF49@192.168.20.4", "localTag": "c1a0", "remoteTag": "1609",
                                      "remoteURI": "sip:admin@192.168.20.4", "remoteName": "Thomas", "holder": "MOBIphone"},
      "App hält: Mitteilung nur an die andere App derselben Nummer")
r = c.post("/client/v1/held", json={"device": "MOBIphone", "held": "0", "callId": "AF49@192.168.20.4"}, headers=H)
j = outjobs()
p = j[-1]["payload"]
check(r.get_json().get("sent") == 1 and p["heldEnd"] == {"callId": "AF49@192.168.20.4"} and p["held"] == p["heldEnd"]
      and p["aps"]["content-available"] == 1 and p["aps"]["interruption-level"] == "passive" and "sound" not in p["aps"]
      and "category" not in p["aps"] and j[-1]["type"] == "alert" and j[-1]["collapse"] == j[-2]["collapse"] != "",
      "App setzt fort: lautlose Mitteilung ersetzt die alte")
# Abgemeldete App („Nicht stören“) bekommt keine Mitteilung, nach dem Anmelden wieder
reg = app.config["PHONEAPP_MOBILE"]["app_registered"]
held = lambda: app.config["PHONEAPP_MOBILE"]["notify_held"]("held", "+4930274191283", {
    "call_id": "DND@x", "remote_uri": "sip:1@x"}, "MOBIphone", "MOBIphone")
reg("mobIPAD", False); n_off = held(); reg("MOBipad", False); n_off2 = held(); reg("MOBipad", True); n_on = held()
check((n_off, n_off2, n_on) == (0, 0, 1), "abgemeldete App: keine Mitteilung „gehalten“")
ev_last = c.get("/client/v1/events?ext=4930274191283&since=0", headers=H).get_json()["last"]
r = c.post("/client/v1/held", json={"device": "MOBIphone", "held": "1", "callId": "AF49@192.168.20.4",
           "localTag": "c1a0", "remoteTag": "1609", "remoteURI": "sip:admin@192.168.20.4", "remoteName": "Thomas"}, headers=H)
c.post("/client/v1/held", json={"device": "MOBIphone", "held": "0", "callId": "AF49@192.168.20.4"}, headers=H)
# Apps ohne APNs (Windows): dieselben Meldungen über den Long-Poll /client/v1/events
ev = c.get(f"/client/v1/events?ext=4930274191283&since={ev_last}&wait=0", headers=H).get_json()["events"]
check([e["type"] for e in ev] == ["held", "heldEnd"]
      and {k: ev[0][k] for k in ("callId", "localTag", "remoteTag", "remoteURI", "remoteName", "holder")}
      == {"callId": "AF49@192.168.20.4", "localTag": "c1a0", "remoteTag": "1609",
          "remoteURI": "sip:admin@192.168.20.4", "remoteName": "Thomas", "holder": "MOBIphone"}
      and ev[1]["callId"] == "AF49@192.168.20.4", "Long-Poll: held und heldEnd für die Windows-App")
check(c.get("/client/v1/events?ext=4930274191200&since=%d&wait=0" % ev_last, headers=H).get_json()["events"] == [],
      "Long-Poll: andere Nebenstelle sieht nichts")
check(c.post("/client/v1/held", json={"device": "MOBIphone", "held": "1", "callId": "x"}, headers=H).status_code == 400,
      "ohne Tags -> 400")
check(c.post("/client/v1/held", json={"device": "SIPMacMini", "held": "1", "callId": "x"}, headers=H).get_json()["sent"] == 0,
      "Gerät ohne Mobil-Eintrag (Mac an der CME): nichts")
# Android: FCM-Token speichern, Mitteilungen „gehalten“/„beendet“ als FCM-Auftrag
mm = DB.get("telrise-phoneapp-mobile", {}); mm["MOBAndroid"] = {"number": "+4930274191283", "password": "z"}; DB.put("telrise-phoneapp-mobile", mm)
fcm_tok = "dcEhfVepSsKt:APA91b" + "x" * 120
check(c.post("/client/v1/push", json={"device": "MOBAndroid", "fcm": fcm_tok}, headers=H).get_json().get("ok"),
      "FCM-Token speichern")
check(DB.get("telrise-phoneapp-mobile", {})["MOBAndroid"]["fcm"]["token"] == fcm_tok, "FCM-Token im Mobilgerät")
check(c.post("/client/v1/push", json={"device": "MOBAndroid", "fcm": "a b"}, headers=H).status_code == 400,
      "ungültiger FCM-Token -> 400")
for p in (d + "/push", tempfile.gettempdir() + "/telrise-demo-push"):
    for f in glob.glob(p + "/outbox/*.json"): os.remove(f)
r = c.post("/client/v1/held", json={"device": "MOBIphone", "held": "1", "callId": "B7@192.168.20.4",
           "localTag": "c1a0", "remoteTag": "1609", "remoteURI": "sip:admin@192.168.20.4", "remoteName": "Thomas"},
           headers=H)
fj = [x for x in outjobs() if x.get("provider") == "fcm"]
check(r.get_json().get("sent") == 2 and len(fj) == 1 and fj[0]["token"] == fcm_tok
      and fj[0]["data"] == {"type": "held", "callId": "B7@192.168.20.4", "localTag": "c1a0", "remoteTag": "1609",
                            "remoteURI": "sip:admin@192.168.20.4", "remoteName": "Thomas", "holder": "MOBIphone"},
      "App hält: FCM-Mitteilung an Android")
r = c.post("/client/v1/held", json={"device": "MOBAndroid", "held": "0", "callId": "B7@192.168.20.4"}, headers=H)
fj = [x for x in outjobs() if x.get("provider") == "fcm"]
check(len(fj) == 1, "haltendes Android-Gerät bekommt keine eigene Mitteilung")

# Voicemail in der App (Demo-Postfach 101) und Gesprächsaufnahmen der Nebenstelle
vmj = c.get("/client/v1/voicemail?ext=101", headers=H).get_json()
check(vmj["ok"] and vmj["box"] == "101" and len(vmj["messages"]) == 2 and vmj["messages"][0]["new"], "Voicemail-Liste der App")
m0 = vmj["messages"][0]
r = c.get(f"/client/v1/voicemail/101/{m0['folder']}/{m0['file']}/audio?ext=101", headers=H)
check(r.status_code == 200 and r.data[:4] == b"RIFF", "Voicemail abspielen (WAV)")
check(c.get(f"/client/v1/voicemail/101/{m0['folder']}/{m0['file']}/audio?ext=21", headers=H).status_code == 400,
      "fremde Nebenstelle: kein Zugriff aufs Postfach")
check(c.get("/client/v1/voicemail?ext=21", headers=H).get_json()["messages"] == [], "Nebenstelle ohne Postfach: leer")
for p in [d+"/rec", tempfile.gettempdir() + "/telrise-demo-rec"]:
    json.dump({"start": time.time() - 60, "duration": 12, "direction": "in", "internal": "21", "external": "+4971112345678",
               "file": "20261122-150000-abc123.mp3"}, open(p + "/20261122-150000-abc123.json", "w"))
    open(p + "/20261122-150000-abc123.mp3", "wb").write(b"ID3fake")
rl = c.get("/client/v1/recordings?ext=21", headers=H).get_json()
check(rl["ok"] and [x["id"] for x in rl["recordings"]] == ["20261122-150000-abc123"], "Aufnahmen der Nebenstelle")
check(c.get("/client/v1/recordings?ext=22", headers=H).get_json()["recordings"] == [], "fremde Nebenstelle: keine Aufnahmen")
r = c.get("/client/v1/recordings/20261122-150000-abc123/audio?ext=21", headers=H)
check(r.status_code == 200 and r.data == b"ID3fake" and r.mimetype == "audio/mpeg", "Aufnahme abspielen")
check(c.delete("/client/v1/recordings/20261122-150000-abc123?ext=22", headers=H).status_code == 400, "fremde Nebenstelle darf nicht löschen")
check(c.delete("/client/v1/recordings/20261122-150000-abc123?ext=21", headers=H).get_json()["ok"]
      and c.get("/client/v1/recordings?ext=21", headers=H).get_json()["recordings"] == [], "Aufnahme gelöscht")

# Passwortdatei für Flexisip (Digest der App-Anfragen): je Mobilgerät eine Zeile pro From-Domain
os.environ.update(SIP_DOMAIN="cme.local", CME_HOST="192.168.20.4", VM_HOST_IP="192.168.10.110", SIP_GW_NAME="sip-gw.example.de")
r = c.post("/api/phoneapp/mobiles/MOBIphone/password", json={})
check(r.get_json().get("ok"), "neues Passwort für MOBIphone")
pw = DB.get("telrise-phoneapp-mobile", {})["MOBIphone"]["password"]
pf = [open(p + "/flexisip-passwd").read() for p in (d + "/push", P) if os.path.exists(p + "/flexisip-passwd")]
check(len(pf) == 1, "flexisip-passwd geschrieben")
lines = pf[0].splitlines()
import hashlib
ha1 = hashlib.md5(f"MOBIphone:cme.local:{pw}".encode()).hexdigest()    # HA1 mit dem Anmeldenamen der App
check(lines[0] == "version:1" and f"+4930274191283@cme.local md5:{ha1} ; MOBIphone" in lines
      and f"+4930274191283@192.168.20.4 md5:{ha1} ; MOBIphone" in lines
      and f"+4930274191283@192.168.10.110 md5:{ha1} ; MOBIphone" in lines
      and f"+4930274191283@sip-gw.example.de md5:{ha1} ; MOBIphone" in lines, "Zeilen für SIP-Domain, CME-IP, Flexisip-IP, Apps-Domain")
check(pw not in pf[0], "kein Passwort im Klartext")
from phoneapp import tail
HX0 = {}
# Onboarding: QR-Code/Link mit telrise-Adresse, App-Schlüssel, Nummer und Gerätename
from urllib.parse import urlparse, parse_qs
sent_mails = []
app.config["PHONEAPP_ONBOARDING_MAIL"] = lambda to, name, number, link, png: sent_mails.append((to, name, link))
ob = c.post("/api/phoneapp/mobiles/mobiphone/onboarding", json={}).get_json()
q = parse_qs(urlparse(ob["link"]).query)
check(ob["ok"] and ob["link"].startswith("telrise://setup?") and q["key"] == [c.get("/api/phoneapp").get_json()["token"]]
      and q["ext"] == ["+4930274191283"] and q["device"] == ["MOBIphone"] and q["url"][0].startswith("http"),
      "Einrichtungs-Link mit Schlüssel, Nummer und Gerätename")
try:
    import segno  # noqa: F401
    check(ob["svg"].startswith("<svg"), "QR-Code als SVG")
except ImportError:
    print("Hinweis: segno fehlt, QR-Code nicht geprüft")
check(c.post("/api/phoneapp/mobiles/Fremd/onboarding", json={}).status_code == 400, "unbekanntes Gerät -> 400")
# Mail an die Benutzer der Rufnummer (Anna hat +4930274191283, Carl nicht)
check(c.put("/api/users/Anna.B@Example.de", json={"numbers": ["+4930274191283"]}, headers={"X-Telrise-Request": "1"}).get_json()["ok"]
      and c.put("/api/users/carl@anders.de", json={"numbers": ["+4930274191284"]}, headers={"X-Telrise-Request": "1"}).get_json()["ok"],
      "Benutzer für die Mail angelegt")
sent_mails.clear()
ob = c.post("/api/phoneapp/mobiles/mobiphone/onboarding", json={}).get_json()
try:
    import segno  # noqa: F401
    check(ob["mail"]["sent"] and len(sent_mails) == 1 and [a.lower() for a in sent_mails[0][0]] == ["anna.b@example.de"]
          and sent_mails[0][2] == ob["link"], f"QR-Code per Mail an den Benutzer der Nummer {ob['mail']}")
except ImportError:
    check(not ob["mail"]["sent"] and "segno" in ob["mail"]["error"], "ohne segno keine Mail")
del app.config["PHONEAPP_ONBOARDING_MAIL"]
# Nummer eines Mobilgeräts ändern: Passwort bleibt, Passwortdatei mit neuer Nummer, App übernimmt mit follow=1
nums = c.get("/api/phoneapp/devices").get_json().get("numbers", [])
other = next((n for n in nums if tail(n["number"]) != tail("+4930274191283")), None)
if other:
    r = c.post("/api/phoneapp/mobiles/MOBIphone/number", json={"dn": other["tag"]}, headers=HX0)
    check(r.get_json().get("ok") and r.get_json()["number"] == other["number"], f"Nummer geändert {r.get_json()}")
    mm = DB.get("telrise-phoneapp-mobile", {})["MOBIphone"]
    check(mm["number"] == other["number"] and mm["password"] == pw, "neue Nummer, Passwort unverändert")
    pf = [open(p + "/flexisip-passwd").read() for p in (d + "/push", P) if os.path.exists(p + "/flexisip-passwd")][0]
    check(f"{other['number']}@cme.local md5:{ha1} ; MOBIphone" in pf, "Passwortdatei mit neuer Nummer")
    check(c.get("/client/v1/info?ext=4930274191283&device=MOBIphone", headers=H).status_code == 400,
          "alte Nummer ohne follow: Fehler wie bisher")
    ji = c.get("/client/v1/info?ext=4930274191283&device=MOBIphone&follow=1", headers=H).get_json()
    check(ji["ok"] and ji["number"] == other["number"] and ji["mobile_auth"]["password"] == pw,
          "follow=1: App bekommt die neue Nummer")
    check(c.post("/api/phoneapp/mobiles/MOBIphone/number", json={"dn": "999"}, headers=HX0).status_code == 400,
          "unbekannte Rufnummer -> 400")
    # zurück, damit die folgenden Tests die alte Nummer sehen
    mm = DB.get("telrise-phoneapp-mobile", {}); mm["MOBIphone"]["number"] = "+4930274191283"; DB.put("telrise-phoneapp-mobile", mm)
else:
    print("Hinweis: Demo-Anlage hat keine zweite Rufnummer, Test „Nummer ändern“ übersprungen")
# Adressen für Anrufe von draußen aus den Benutzern (E-Mail -> erste Rufnummer), nur Domain SIP_PUBLIC_DOMAIN
os.environ["SIP_PUBLIC_DOMAIN"] = "example.de"
HX = {"X-Telrise-Request": "1"}
check(c.put("/api/users/Anna.B@Example.de", json={"numbers": ["+4930274191279", "+4930274191283"]}, headers=HX).get_json()["ok"], "Benutzer angelegt")
c.put("/api/users/carl@anders.de", json={"numbers": ["+4930274191284"]}, headers=HX)
al = [open(p + "/sip-aliases").read() for p in (d + "/push", P) if os.path.exists(p + "/sip-aliases")]
check(al and al[0] == "version:1\nanna.b +4930274191283\n", f"sip-aliases {al} (Nummer mit Telrise Softphone zuerst)")
# Anzeigename aus der letzten Anmeldung (seen) für P-Asserted-Identity nach draußen
ud = DB.get("telrise-users", {})
ud.setdefault("seen", {})["anna.b@example.de"] = {"name": "Anna <Bär>: \"B.\""}
DB.put("telrise-users", ud)
c.put("/api/users/carl@anders.de", json={"numbers": ["+4930274191285"]}, headers=HX)
al = [open(p + "/sip-aliases").read() for p in (d + "/push", P) if os.path.exists(p + "/sip-aliases")]
check(al and al[0] == "version:1\nanna.b +4930274191283 Anna Bär B.\n", f"sip-aliases mit Namen {al}")
import importlib.util as _iu
_s = _iu.spec_from_file_location("p2h", os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "kamailio", "passwd2htable.py"))
p2h = _iu.module_from_spec(_s); _s.loader.exec_module(p2h)
_db = tempfile.mkdtemp()
open(_db + "/al", "w").write(al[0])
p2h.aliases(__import__("pathlib").Path(_db + "/al"), __import__("pathlib").Path(_db))
tab = open(_db + "/sip_alias").read()
check("anna.b:0:0:+4930274191283:0" in tab and "n=anna.b:0:0:Anna Bär B.:0" in tab, f"htable mit Namen {tab}")
# Absender-Domain je Benutzer wählbar (nur bekannte Domains)
r = c.put("/api/users/anna.b@example.de", json={"numbers": ["+4930274191283"], "sip_domain": "fremd.de"}, headers=HX).get_json()
check(not r["ok"], "unbekannte Absender-Domain abgelehnt")
c.post("/api/phoneapp/settings", json={"sip_domains": "andere.de"}, headers=HX)
c.put("/api/users/anna.b@example.de", json={"numbers": ["+4930274191283"], "sip_domain": "andere.de"}, headers=HX)
al = [open(p + "/sip-aliases").read() for p in (d + "/push", P) if os.path.exists(p + "/sip-aliases")]
check("@e anna.b andere.de\n" in al[0], f"Absender-Domain gewählt {al}")
u = [x for x in c.get("/api/users", headers=HX).get_json()["users"] if x["key"] == "anna.b@example.de"][0]
check(u["sip_domain"] == "andere.de", "Absender-Domain in /api/users")
c.put("/api/users/anna.b@example.de", json={"numbers": ["+4930274191283"], "sip_domain": ""}, headers=HX)
al = [open(p + "/sip-aliases").read() for p in (d + "/push", P) if os.path.exists(p + "/sip-aliases")]
check("@e " not in al[0], "wie E-Mail-Adresse -> kein @e")
c.post("/api/phoneapp/settings", json={"sip_domains": ""}, headers=HX)
c.delete("/api/users/anna.b@example.de", headers=HX)
al = [open(p + "/sip-aliases").read() for p in (d + "/push", P) if os.path.exists(p + "/sip-aliases")]
check(al[0] == "version:1\n", "Benutzer gelöscht -> Adresse weg")
# Redundanz: Domain des anderen Servers nur in sip-aliases (samt seiner Benutzer), nicht in den eigenen Domains
c.put("/api/users/otto@partner.test", json={"numbers": ["+4930274191283"]}, headers=HX)
APP = c.application
APP.config["REDUNDANZ"] = __import__("types").SimpleNamespace(partner_domains=lambda: ["partner.test"], server=lambda: [], passiv=False)
APP.config["SIP_ALIASES"]()
al = [open(p + "/sip-aliases").read() for p in (d + "/push", P) if os.path.exists(p + "/sip-aliases")]
check(al[0] == "version:1\n@d partner.test\notto +4930274191283\n@e otto partner.test\n", f"Domain des anderen Servers {al}")
check("partner.test" not in APP.config["SIP_DOMAINS"]() and APP.config["SIP_ADRESSEN"]() == [], "sonst keine eigene Domain")
del APP.config["REDUNDANZ"]
c.delete("/api/users/otto@partner.test", headers=HX)
# Domain-Regel (Dokument domains) als @m/@x-Zeilen; ohne Dokument oder mit Modus alle keine
DB.put("domains", {"modus": "nur", "liste": ["fremd.test"]})
c.post("/api/phoneapp/settings", json={"sip_domains": ""}, headers=HX)
al = [open(p + "/sip-aliases").read() for p in (d + "/push", P) if os.path.exists(p + "/sip-aliases")]
check(al[0] == "version:1\n@m nur\n@x fremd.test\n", f"Domain-Regel in sip-aliases {al}")
DB.put("domains", {"modus": "alle", "liste": ["fremd.test"]})
c.post("/api/phoneapp/settings", json={"sip_domains": ""}, headers=HX)
al = [open(p + "/sip-aliases").read() for p in (d + "/push", P) if os.path.exists(p + "/sip-aliases")]
check(al[0] == "version:1\n", "Modus alle -> keine @m/@x-Zeilen")
check(c.get("/client/v1/info?ext=21&tls=1", headers=H).get_json()["gateway"]["transport"] == "tcp", "Gateway als IP -> TCP (Zertifikat passt nicht)")
os.environ["SIP_GW_NAME"] = "sip.example.com"
c.post("/api/phoneapp/settings", json={"gateway_host": "sip.example.com", "gateway_port": 5062, "localpush_port": 5072}, headers=HX)
check(c.get("/client/v1/info?ext=21", headers=H).get_json()["gateway"]["transport"] == "tcp", "alte App ohne tls=1 -> TCP")
g = c.get("/client/v1/info?ext=21&tls=1", headers=H).get_json()["gateway"]
check(g["transport"] == "tls" and g["port"] == 5061 and g["host"] == "sip.example.com", f"Apps über TLS: {g}")
os.environ["SIP_GW_TLS"] = "0"
check(c.get("/client/v1/info?ext=21&tls=1", headers=H).get_json()["gateway"]["transport"] == "tcp", "SIP_GW_TLS=0 -> TCP")

# FCM-Schlüssel (Android): Prüfung, Upload, Status, Löschen
import phoneapp
good = {"type": "service_account", "project_id": "softphone-3f8d8",
        "client_email": "dienst@softphone-3f8d8.iam.gserviceaccount.com",
        "private_key": "-----BEGIN PRIVATE KEY-----\nAAAA\n-----END PRIVATE KEY-----\n"}
check(phoneapp.validate_fcm_key(json.dumps(good).encode())["project_id"] == "softphone-3f8d8", "FCM-Schlüssel: Projekt erkannt")
for bad in [b"kein json", json.dumps({**good, "type": "user"}).encode(), json.dumps({**good, "private_key": "x"}).encode(),
            json.dumps({**good, "client_email": "a@example.de"}).encode()]:
    try:
        phoneapp.validate_fcm_key(bad)
        check(False, "FCM-Schlüssel: ungültige Datei wird abgelehnt")
    except phoneapp.AppError:
        check(True, "FCM-Schlüssel: ungültige Datei wird abgelehnt")
r = c.post("/api/phoneapp/fcm", data={"keyfile": (io.BytesIO(json.dumps(good).encode()), "sa.json")},
           headers={"X-Telrise-Request": "1"})
check(r.status_code == 200 and r.json["ok"], "FCM-Schlüssel hochgeladen")
st = c.get("/api/phoneapp").json
check(st["fcm"]["configured"] and st["fcm"]["project_id"] == "softphone-3f8d8", "Status zeigt FCM eingerichtet")
check(os.path.exists(os.path.join(P, "fcm", "firebase-sa.json")), "FCM-Schlüssel liegt im Volume")
c.delete("/api/phoneapp/fcm", headers={"X-Telrise-Request": "1"})
check(not c.get("/api/phoneapp").json["fcm"]["configured"], "FCM-Schlüssel gelöscht")
print("ALLE PHONEAPP-TESTS OK")
