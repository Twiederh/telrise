"""Push B4, Teil Relay: Name und Nummer verschlüsselt (AES-256-GCM, Schlüssel je Gerät)."""
import asyncio, base64, json, os, sys, tempfile
from pathlib import Path

DATA = tempfile.mkdtemp()
os.environ.update(RELAY_HTTP_PORT="18091", RELAY_LOCALPUSH_PORT="15071", RELAY_LOCALPUSH_SECRET="s3cret",
                  APNS_KEY_PATH="/nonexistent", RELAY_DATA_DIR=DATA)
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "push-relay"))
import httpx
from aiohttp import web
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import pushenc, relay

# --- Format und Rundweg ---
K = bytes(range(32))
KLAR = {"display-name": "Jörg Müller", "from-uri": "sip:0711@example.de"}
enc = pushenc.verschluesseln(K, "abc", KLAR)
roh = base64.b64decode(enc)
klartext = json.dumps(KLAR, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
assert len(roh) == 12 + len(klartext) + 16
assert pushenc.entschluesseln(K, "abc", enc) == KLAR
# unabhängige Gegenprobe des Formats (CryptoKit combined = nonce || Chiffrat || Tag)
fest = pushenc.verschluesseln(K, "abc", KLAR, nonce=bytes(12))
assert base64.b64decode(fest) == bytes(12) + AESGCM(K).encrypt(bytes(12), klartext, b"abc")
assert pushenc.entschluesseln(K, "abc", fest) == KLAR
for falsch in (lambda: pushenc.entschluesseln(K, "andere", enc),
               lambda: pushenc.entschluesseln(bytes(32), "abc", enc),
               lambda: pushenc.entschluesseln(K, "abc", "kein base64!"),
               lambda: pushenc.entschluesseln(K, "abc", base64.b64encode(b"kurz").decode())):
    try:
        falsch()
        raise AssertionError("ValueError erwartet")
    except ValueError:
        pass
assert pushenc.instanz_id('"<urn:uuid:0A1B2C3D-0000-4000-8000-ABCDEF012345>"') == "0a1b2c3d-0000-4000-8000-abcdef012345"
assert pushenc.instanz_id("<urn:uuid:0A1B2C3D-0000-4000-8000-ABCDEF012345>") == "0a1b2c3d-0000-4000-8000-abcdef012345"
assert pushenc.instanz_id("x") == "" and pushenc.instanz_id("") == ""

# --- GeraeteSchluessel ---
pfad = Path(DATA) / "zentrale" / "geraete.json"
gs = pushenc.GeraeteSchluessel(pfad)
assert gs.fuer("a") is None                      # Datei fehlt
pfad.parent.mkdir(parents=True)
pfad.write_text("{kaputt")
assert gs.fuer("a") is None and gs.fuer("a") is None   # kaputt: None
U = "0a1b2c3d-0000-4000-8000-abcdef012345"
pfad.write_text(json.dumps({U: base64.b64encode(K).decode()}))
os.utime(pfad, ns=(1, 2))                        # mtime sicher anders
assert gs.fuer(U) == K and gs.fuer("") is None and gs.fuer("fremd") is None

# --- Kennung der App je Gerät (apns-topic) ---
assert relay.bundle_aus("ABCDE12345.de.beispiel.app.voip") == "de.beispiel.app"
for x in ("", "ABCDE12345.voip", "ABCDE12345.a\r\nb.c.voip", "kurz.de.beispiel.app.voip", "ABCDE12345.de.beispiel.app"):
    assert relay.bundle_aus(x) == "", x


async def topic():
    import types
    apns, koepfe = relay.APNs(relay.Config()), []
    apns._token = lambda: "t"

    async def post(url, json, headers):
        koepfe.append(headers["apns-topic"])
        return types.SimpleNamespace(status_code=200, text="")
    apns.client = types.SimpleNamespace(post=post)
    call = {"call-id": "c", "from-uri": "", "display-name": "", "uuid": "", "video": False}
    await apns.send_voip("a" * 64, call, False, "de.beispiel.app")
    await apns.send_voip("a" * 64, call, False)
    await apns.send_app("a" * 64, {}, False, bundle="de.beispiel.app")
    await apns.send_app("a" * 64, {}, False)
    assert koepfe == ["de.beispiel.app.voip", "org.telrise.softphone.voip", "de.beispiel.app", "org.telrise.softphone"], koepfe
asyncio.run(topic())

# --- Relay in-process mit APNs-Attrappe ---
TOK = "a" * 64
gesendet = []


async def main():
    cfg = relay.Config(); hub = relay.LocalPushHub(cfg); apns = relay.APNs(cfg)
    apns.keys.current = lambda: {"env": "production"}      # "konfiguriert"

    async def attrappe(token, call, sandbox):
        gesendet.append(relay.voip_payload(call))
        return 200, ""
    apns.send_voip = attrappe
    srv = await asyncio.start_server(hub.handle, "127.0.0.1", 15071)
    runner = web.AppRunner(relay.build_app(cfg, hub, apns)); await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", 18091).start()
    base = "http://127.0.0.1:18091/push"
    p = {"type": "apple", "token": f"{TOK}:voip", "call-id": "cid1", "from-uri": "sip:0711@example.de",
         "from-name-hex": "Jörg Müller".encode().hex(), "uid": f'"<urn:uuid:{U.upper()}>"'}
    async with httpx.AsyncClient() as c:
        # verschlüsselt
        r = await c.get(base, params={**p, "enc": "1"})
        assert r.status_code == 200 and r.json() == {"delivered": "apns"}, r.text
        pl = gesendet.pop()
        assert "Jörg" not in json.dumps(pl, ensure_ascii=False) and "0711" not in json.dumps(pl)
        assert pl["display-name"] == "" and pl["from-uri"] == "" and pl["aps"]["loc-args"] == [""]
        assert pushenc.entschluesseln(K, "cid1", pl["enc"]) == {"display-name": "Jörg Müller",
                                                                  "from-uri": "sip:0711@example.de"}
        # enc=1, aber kein Schlüssel für die Instanz: Klartext wie ältere Apps, kein enc
        gesendet.clear()
        r = await c.get(base, params={**p, "enc": "1", "uid": '"<urn:uuid:11111111-1111-4111-8111-111111111111>"'})
        pl = gesendet.pop()
        assert pl["display-name"] == "Jörg Müller" and "enc" not in pl, pl   # test_enc_ohne_schluessel_klartext
        pfad.rename(pfad.with_name("weg.json"))
        r = await c.get(base, params={**p, "enc": "1"})
        pl = gesendet.pop()
        assert pl["display-name"] == "Jörg Müller" and "enc" not in pl, pl   # keine Datei
        pfad.with_name("weg.json").rename(pfad)
        # ohne enc-Parameter: Klartext
        r = await c.get(base, params=p)
        pl = gesendet.pop()
        assert pl["display-name"] == "Jörg Müller" and "enc" not in pl, pl
        # Abbruch-Push: nie verschlüsselt
        r = await c.get(base, params={**p, "enc": "1", "cancel": "1"})
        pl = gesendet.pop()
        assert pl["cancel"] is True and "enc" not in pl, pl

        # Local-Push-Gerät verbunden: Klartext
        rd, w = await asyncio.open_connection("127.0.0.1", 15071)
        w.write(json.dumps({"type": "hello", "token": TOK, "secret": "s3cret"}).encode() + b"\n"); await w.drain()
        await rd.readline()

        async def geraet():
            msg = json.loads(await rd.readline())
            got.append(msg)
            w.write(json.dumps({"type": "ack", "call-id": msg["call-id"]}).encode() + b"\n"); await w.drain()
        got = []
        t = asyncio.create_task(geraet())
        r = await c.get(base, params={**p, "enc": "1", "call-id": "cid2"})
        await t
        assert r.json() == {"delivered": "local-push"} and not gesendet, r.text
        assert got[0].get("display-name") == "Jörg Müller" and "enc" not in got[0], got
        w.close()
    await runner.cleanup(); srv.close()
asyncio.run(main())


# ================================================================ Teil telrise: Geräteschlüssel bei der Provisionierung
import hashlib, stat, subprocess
d = tempfile.mkdtemp()
os.environ.update(ANLAGE="asterisk", TELRISE_ANMELDUNG="offen", TELRISE_DEMO="", VM_CONFIG_DIR=d + "/cfg", PHONEAPP_DATA_DIR=d + "/push",
                  VM_SPOOL_DIR=d + "/spool", VM_HOST_IP="192.168.10.110", SIP_DOMAIN="anlage.test", VM_AMI_SECRET="probe",
                  SIP_GW_NAME="", MENUE_SPRACHE_ERSATZ="1", SPRACHE_HOST="127.0.0.1", SPRACHE_PORT="9")
for k in ("CME_HOST", "AGENT_URL", "VM_SMTP_HOST", "VM_SMTP_USER", "PUSH_ZENTRALE_URL"):
    os.environ.pop(k, None)
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
import anlage_asterisk, auth, telrise, phoneapp, push_zentrale
from db import open_db

# dieselbe Regel für die Instanz wie im Relay (telrise importiert den Relay nicht)
for roh in ('"<urn:uuid:0A1B2C3D-0000-4000-8000-ABCDEF012345>"', "<urn:uuid:0a1b2c3d-0000-4000-8000-abcdef012345>",
            "urn:uuid:0a1b2c3d-0000-4000-8000-abcdef012345", "0A1B2C3D-0000-4000-8000-ABCDEF012345", " x ", "", None,
            "0a1b2c3d-0000-4000-8000-abcdef01234", '"0a1b2c3d-0000-4000-8000-abcdef012345"', "<0a1b2c3d-0000-4000-8000-abcdef012345>"):
    assert phoneapp.instanz_id(roh) == pushenc.instanz_id(roh), roh


class Ami:
    def command(self, cmd):
        return ""


anlage_asterisk.ami_verbindung = lambda: Ami()
anlage_asterisk.Halten.start = lambda self: None
push_zentrale.Wache.starten = lambda self: None
app = telrise.create_app(anlage_asterisk.KeineCme())
c = app.test_client()
db = open_db(Path(d) / "cfg")
geraete = Path(d) / "push" / "zentrale" / "geraete.json"
outbox = Path(d) / "push" / "outbox"
db.put("telrise-phoneapp-mobile", {
    "EINapp": {"number": "21", "password": "Abc123def456ghi"},
    "ZWEIapp": {"number": "21", "password": "Abc123def456ghj"},
    "Tisch": {"number": "21", "password": "Abc123def456ghk", "art": "telefon"}})
tok = c.get("/api/phoneapp").get_json()["token"]
H = {"Authorization": f"Bearer {tok}"}
TLS = {auth.UEBER_TRAEFIK: True, "wsgi.url_scheme": "https"}
U1 = "0a1b2c3d-0000-4000-8000-abcdef012345"
U2 = "11111111-2222-4333-8444-555555555555"


def info(device, instance=None, tls=True):
    q = f"/client/v1/info?ext=21&device={device}&tls=1" + (f"&instance={instance}" if instance is not None else "")
    r = c.get(q, headers=H, environ_overrides=TLS if tls else {})
    assert r.status_code == 200, r.get_data(as_text=True)
    return r.get_json()


# ohne TLS: nie ein Schlüssel, auch keine ID (noch keiner erzeugt)
j = info("EINapp", U1, tls=False)
assert "push_key" not in j and "push_key_id" not in j, j
assert "push_key" not in db.get("telrise-phoneapp-mobile", {})["EINapp"]
# ohne gültiges instance: kein Schlüssel
for falsch in (None, "", "keine-uuid", "0a1b2c3d-0000-4000-8000-abcdef01234"):
    j = info("EINapp", falsch)
    assert "push_key" not in j and "push_key_id" not in j, (falsch, j)
assert json.loads(geraete.read_text()) == {}          # beim Start angelegt, noch ohne Schlüssel
# über TLS mit Instanz: Schlüssel erzeugt
j = info("EINapp", U1.upper())
k1 = j["push_key"]
assert len(k1) == 44 and len(base64.b64decode(k1, validate=True)) == 32, k1
assert j["push_key_id"] == hashlib.sha256(base64.b64decode(k1)).hexdigest()[:8], j
m = db.get("telrise-phoneapp-mobile", {})["EINapp"]
assert m["push_key"] == k1 and m["instanz"] == U1, m
assert json.loads(geraete.read_text()) == {U1: k1}
assert stat.S_IMODE(geraete.stat().st_mode) == 0o600 and stat.S_IMODE(geraete.parent.stat().st_mode) == 0o700
assert not list(geraete.parent.glob(".*")), "keine Zwischendatei"
# zweiter Aufruf: derselbe Schlüssel; der Relay liest ihn
assert info("EINapp", f'"<urn:uuid:{U1}>"')["push_key"] == k1
assert pushenc.GeraeteSchluessel(geraete).fuer(U1) == base64.b64decode(k1)
# test_info_push_key_id: ohne TLS kein push_key, aber die ID des vorhandenen Schlüssels
j = info("EINapp", U1, tls=False)
assert "push_key" not in j and j["push_key_id"] == hashlib.sha256(base64.b64decode(k1)).hexdigest()[:8], j
j = info("EINapp", None)
assert "push_key" not in j and j["push_key_id"], j
# nur TLS über Traefik zählt: https ohne Traefik oder Traefik ohne https reicht nicht
for env in ({"wsgi.url_scheme": "https"}, {auth.UEBER_TRAEFIK: True}):
    j = c.get(f"/client/v1/info?ext=21&device=ZWEIapp&instance={U2}", headers=H, environ_overrides=env).get_json()
    assert "push_key" not in j and "push_key_id" not in j, (env, j)
# Tischtelefon: nie
j = info("Tisch", U2)
assert "push_key" not in j and "push_key_id" not in j, j
assert "push_key" not in db.get("telrise-phoneapp-mobile", {})["Tisch"]
# unbekanntes Gerät: nie
j = info("Fremd", U2)
assert "push_key" not in j and "push_key_id" not in j, j
# zweites Gerät: eigener Schlüssel
k2 = info("ZWEIapp", U2)["push_key"]
assert k2 != k1 and json.loads(geraete.read_text()) == {U1: k1, U2: k2}
# Instanz wechselt (App neu installiert): Schlüssel bleibt, geraete.json nur noch mit der neuen Instanz
U3 = "99999999-8888-4777-8666-555555555555"
assert info("EINapp", U3)["push_key"] == k1
assert json.loads(geraete.read_text()) == {U3: k1, U2: k2}
# dieselbe Instanz an einem anderen Gerät (umbenannt): gehört dann nur diesem
assert info("ZWEIapp", U3)["push_key"] == k2
assert json.loads(geraete.read_text()) == {U3: k2}
assert "instanz" not in db.get("telrise-phoneapp-mobile", {})["EINapp"]
assert info("EINapp", U1)["push_key"] == k1 and json.loads(geraete.read_text()) == {U1: k1, U3: k2}

# Gerät löschen: Eintrag weg, Auftrag „abmelden“ für den Relay
c.post("/client/v1/push", headers=H, json={"device": "EINapp", "token": "AB" * 32, "env": "prod"})
vorher = set(outbox.glob("*.json")) if outbox.exists() else set()
r = c.delete("/api/phoneapp/mobiles/einapp", headers={"X-Telrise-Request": "1"})
assert r.status_code == 200, r.get_data(as_text=True)
assert json.loads(geraete.read_text()) == {U3: k2}
neu = [json.loads(f.read_text()) for f in set(outbox.glob("*.json")) - vorher]
assert len(neu) == 1, neu
job = neu[0]
assert job["art"] == "abmelden" and job["instanz"] == U1 and job["tokens"] == ["ab" * 32], job
assert abs(job["time"] - __import__("time").time()) < 10, job
assert pushenc.instanz_id(job["instanz"]) == job["instanz"]
# Tischtelefon löschen: kein Auftrag
vorher = set(outbox.glob("*.json"))
assert c.delete("/api/phoneapp/mobiles/Tisch", headers={"X-Telrise-Request": "1"}).status_code == 200
assert set(outbox.glob("*.json")) == vorher
# Instanz auch ohne TLS gemerkt (kein Schlüssel): Löschen gibt das VoIP-Token über die Instanz frei
U4 = "44444444-5555-4666-8777-888888888888"
m = db.get("telrise-phoneapp-mobile", {})
m["DREIapp"] = {"number": "21", "password": "Abc123def456ghl"}
db.put("telrise-phoneapp-mobile", m)
j = info("DREIapp", U4.upper(), tls=False)
assert "push_key" not in j and "push_key_id" not in j, j
m = db.get("telrise-phoneapp-mobile", {})["DREIapp"]
assert m["instanz"] == U4 and "push_key" not in m, m
assert json.loads(geraete.read_text()) == {U3: k2}    # ohne Schlüssel nicht in geraete.json
vorher = set(outbox.glob("*.json"))
assert c.delete("/api/phoneapp/mobiles/DREIapp", headers={"X-Telrise-Request": "1"}).status_code == 200
neu = [json.loads(f.read_text()) for f in set(outbox.glob("*.json")) - vorher]
assert len(neu) == 1 and neu[0]["art"] == "abmelden" and neu[0]["instanz"] == U4 and neu[0]["tokens"] == [], neu

# geleertes Volume: beim Start schreibt telrise die Datei neu
geraete.unlink()
telrise.create_app(anlage_asterisk.KeineCme())
assert json.loads(geraete.read_text()) == {U3: k2}

# ---------------------------------------------------------------- mit CME: /client/v1/info genau wie bisher
CME = r"""
import os, sys, json, tempfile, shutil
os.environ.update(VM_CONFIG_DIR=sys.argv[1] + "/cfg", PHONEAPP_DATA_DIR=sys.argv[1] + "/push", VM_REC_DIR=sys.argv[1] + "/rec",
                  CME_HOST="192.168.20.4", VM_HOST_IP="192.168.10.110", SIP_GW_NAME="sip-gw.example.de", TELRISE_DEMO="true")
for k in ("ANLAGE", "TELRISE_ANMELDUNG"):
    os.environ.pop(k, None)
sys.path.insert(0, sys.argv[2])
shutil.rmtree(tempfile.gettempdir() + "/telrise-demo-push", ignore_errors=True)
shutil.rmtree(tempfile.gettempdir() + "/telrise-demo-vm", ignore_errors=True)
import auth, telrise
from pathlib import Path
from db import open_db
app = telrise.create_app(telrise.DemoRouter())
c = app.test_client()
tok = c.get("/api/phoneapp").get_json()["token"]
db = open_db(Path(tempfile.gettempdir() + "/telrise-demo-vm/config"))
db.put("telrise-phoneapp-mobile", {"EINapp": {"number": "21", "password": "Abc123def456ghi"}})
r = c.get("/client/v1/info?ext=21&device=EINapp&tls=1&instance=0a1b2c3d-0000-4000-8000-abcdef012345",
          headers={"Authorization": "Bearer " + tok}, environ_overrides={auth.UEBER_TRAEFIK: True, "wsgi.url_scheme": "https"})
assert r.status_code == 200, r.get_data(as_text=True)
print(json.dumps(sorted(r.get_json())))
print(json.dumps(sorted(db.get("telrise-phoneapp-mobile", {})["EINapp"])))
print(os.path.exists(tempfile.gettempdir() + "/telrise-demo-push/zentrale"))
"""
aus = subprocess.run([sys.executable, "-c", CME, tempfile.mkdtemp(), ROOT], capture_output=True, text=True)
assert aus.returncode == 0, aus.stderr[-2000:]
zeilen = aus.stdout.strip().splitlines()
assert json.loads(zeilen[-3]) == ["auth", "chat", "cme_host", "cme_ip", "deskphone", "device_name", "ext", "gateway", "konferenz", "localpush",
                                  "mobile_auth", "number", "ok", "recording", "version", "voicemail"], zeilen[-3]
assert json.loads(zeilen[-2]) == ["number", "password"], zeilen[-2]
assert zeilen[-1] == "False", zeilen[-1]
print("ok")
