"""Persönliches Telefonbuch, Klingeltöne und Hintergründe je Benutzer (eigenbuch.py, cisco_medien.py).
Start: tests/run.sh test_eigenes; Seite ansehen: python tests/test_eigenes.py --zeigen (Port 8080, Benutzer anna)"""
import contextlib, io, math, os, struct, sys, tempfile, time, wave
from pathlib import Path
d = tempfile.mkdtemp()
os.environ.update(ANLAGE="asterisk", TELRISE_ANMELDUNG="offen", TELRISE_DEMO="", VM_CONFIG_DIR=d + "/cfg", PHONEAPP_DATA_DIR=d + "/push",
                  VM_SPOOL_DIR=d + "/spool", VM_HOST_IP="192.168.10.110", SIP_DOMAIN="anlage.test", VM_AMI_SECRET="probe",
                  SIP_GW_NAME="", CISCO_DIR=d + "/cisco", TZ="Europe/Berlin")
os.environ.pop("CME_HOST", None)
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import anlage_asterisk
import cisco_web
import telrise

cisco_web.ASYNC = False
geladen = []


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


class Ami:
    def command(self, cmd):
        geladen.append(cmd)
        return ""


anlage_asterisk.ami_verbindung = lambda: Ami()
anlage_asterisk.Halten.start = lambda self: None
log = io.StringIO()
with contextlib.redirect_stdout(log):
    app = telrise.create_app(type("R", (anlage_asterisk.KeineCme,), {})())
c = app.test_client()
wer = {"admin": True, "key": "chef", "name": "Chef"}
app.config["AUTH"] = {**(app.config.get("AUTH") or {}), "whoami": lambda: dict(wer)}
WP = Path(d) / "cfg" / "extensions_anlage.conf"


def api(methode, url, **kw):
    with contextlib.redirect_stdout(log):
        r = getattr(c, methode)(url, **kw)
    return r.status_code, (r.get_json() if r.is_json else r)


def als(name, admin=False):
    wer.update(admin=admin, key=name, name=name)


def warte(f):
    for _ in range(50):
        if f():
            return True
        time.sleep(0.1)
    return False


for nr, name in (("21", "Anna"), ("22", "Bernd"), ("23", "Küche")):
    check(api("put", f"/api/anlage/anschluss/{nr}", json={"neu": True, "name": name, "standort": 1})[0] == 200, f"Anschluss {nr}")
vorher = WP.read_text()
check("[buch-" not in vorher, "ohne persönliches Telefonbuch bleibt der Wählplan unverändert")
s, j = api("post", "/api/phoneapp/mobiles", json={"name": "LABapp", "dn": "21"})
check(s == 200, f"App an 21 {j}")
check(api("put", "/api/users/anna", json={"numbers": ["21"]})[0] == 200, "anna hat 21")
check(api("put", "/api/users/bernd", json={"numbers": ["22"]})[0] == 200, "bernd hat 22")

als("anna")
s, j = api("post", "/api/eigen/telefonbuch", json={"number": "+49 (0)171 2345678", "name": "Mama"})
check(s == 200, f"eintragen {j}")
t = WP.read_text()
check("[buch-21]\nexten => x+491712345678,1,Set(CONNECTEDLINE(name,i)=${FUERNR}Mama)" in t and "[buch-22]" not in t, "Wählplan nur für 21")
vcf = ("BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Dr. Zahn\\, Praxis\r\nTEL;TYPE=WORK:069 123456\r\nitem1.TEL:+49 171 2345678\r\nEND:VCARD\r\n"
       "BEGIN:VCARD\r\nVERSION:2.1\r\nFN;ENCODING=QUOTED-PRINTABLE;CHARSET=UTF-8:J=C3=BCrgen\r\nTEL;CELL:22\r\nEND:VCARD\r\n")
s, j = api("post", "/api/eigen/telefonbuch/import", data={"file": (io.BytesIO(vcf.encode()), "k.vcf")}, content_type="multipart/form-data")
check(s == 200 and (j["gelesen"], j["neu"]) == (3, 2), f"vCard: vorhandene Nummer bekommt den neuen Namen {j}")
s, j = api("get", "/api/eigen/telefonbuch")
check([e["name"] for e in j["eintraege"]] == ["Dr. Zahn, Praxis", "Dr. Zahn, Praxis", "Jürgen"], f"Einträge {j}")
check("exten => x22,1," in WP.read_text(), "interne Nummer im persönlichen Telefonbuch")
check(app.config["EIGENBUCH"]["name"]("21", "069123456").startswith("Dr. Zahn"), "Name für die Voicemail")
check(app.config["EIGENBUCH"]["name"]("22", "069123456") == "", "nicht für bernd")
eid = j["eintraege"][0]["id"]
als("bernd")
check(api("get", "/api/eigen/telefonbuch")[1]["eintraege"] == [], "bernd sieht nichts davon")
check(api("put", f"/api/eigen/telefonbuch/{eid}", json={"name": "x"})[0] == 400, "bernd ändert keinen fremden Eintrag")
check(api("get", "/api/user")[1]["eigenbuch"] == [], "auch nicht auf der Benutzerseite")

# Zuordnung wechselt: das Telefonbuch zieht mit
als("chef", True)
check(api("put", "/api/users/anna", json={"numbers": ["21", "23"]})[0] == 200 and warte(lambda: "[buch-23]" in WP.read_text()), "zweiter Anschluss")
# zentrales Telefonbuch sperren
als("bernd")
check(api("post", "/api/phonebook/entries", json={"number": "0301", "name": "A"})[0] == 200, "zentral: ab Werk erlaubt")
als("chef", True)
check(api("put", "/api/phonebook/settings", json={"benutzer": False})[0] == 200, "zentral nur Administrator")
als("bernd")
check(api("post", "/api/phonebook/entries", json={"number": "0302", "name": "B"})[0] == 403, "zentral: 403")
check(api("get", "/api/user")[1]["zentral_aendern"] is False, "Seite weiß es")


def wav(sek=1.0):
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
        w.writeframes(b"".join(struct.pack("<h", int(9000 * math.sin(i / 5))) for i in range(int(16000 * sek))))
    return b.getvalue()


def hoch(url, daten, dateiname, **felder):
    return api("post", url, data={"file": (io.BytesIO(daten), dateiname), **felder}, content_type="multipart/form-data",
               headers={"X-Telrise-Request": "1"})


als("anna")
s, j = hoch("/api/cisco/klingelton", wav(), "gong.wav", name="Gong")
check(s == 200, f"Klingelton hochladen {j}")
check((Path(d) / "cisco/Klingeltoene-Apps/Gong.wav").is_file(), "Fassung für die Apps")
s, j = hoch("/api/cisco/klingelton", b"#EXTM3U\n#EXT-X-TARGETDURATION:1\n#EXTINF:1,\n/etc/passwd\n#EXT-X-ENDLIST\n", "liste.m3u8", name="Liste")
check(s == 400, f"Wiedergabeliste abgelehnt {j}")
s, j = api("get", "/api/user")
check([x["eigen"] for x in j["medien"]["klingeltoene"]] == [True] and "von" not in j["medien"]["klingeltoene"][0] and j["medien"]["app"] == {"21": ""}, f"Medien {j['medien']}")
check(api("put", "/api/eigen/klingelton/22", json={"datei": "Gong.raw"})[0] == 403, "fremde Nummer")
check(api("put", "/api/eigen/klingelton/21", json={"datei": "../x.raw"})[0] == 400, "unbekannter Ton")
check(api("put", "/api/eigen/klingelton/21", json={"datei": "Gong.raw"})[0] == 200, "Ton der Apps von 21")
als("bernd")
check(api("delete", "/api/cisco/klingelton/Gong.raw")[0] == 403, "bernd löscht den Ton nicht")
check(api("get", "/api/cisco/klingelton/Gong.raw")[0] == 200, "bernd hört ihn an")
check(api("put", "/api/cisco/medien/benutzer", json={"an": False})[0] == 403, "Schalter nur Administrator")

als("chef", True)
token = api("post", "/api/phoneapp/geheimnisse", json={})[1].get("token") or ""
if not token:
    from db import open_db
    token = open_db(Path(d) / "cfg").get("telrise-phoneapp", {}).get("token", "")
H = {"Authorization": f"Bearer {token}"}
s, j = api("get", "/client/v1/info?ext=21", headers=H)
check(s == 200 and j["klingelton"]["name"] == "Gong" and len(j["klingelton"]["id"]) == 12, f"info {j.get('klingelton')}")
s, r = api("get", "/client/v1/klingelton?ext=21", headers=H)
w = wave.open(io.BytesIO(r.data))
check((w.getframerate(), w.getnchannels(), round(w.getnframes() / w.getframerate())) == (22050, 1, 3), "WAV mit Pause hinter dem kurzen Ton")
check(api("get", "/client/v1/info?ext=22", headers=H)[1]["klingelton"] == {} and api("get", "/client/v1/klingelton?ext=22", headers=H)[0] == 404, "22 ohne")
check(api("put", "/api/cisco/medien/benutzer", json={"an": False})[0] == 200, "Hochladen aus")
als("anna")
check(hoch("/api/cisco/klingelton", wav(), "b.wav", name="B")[0] == 403, "anna darf nicht mehr hochladen")
check(api("delete", "/api/cisco/klingelton/Gong.raw")[0] == 200, "eigenen Ton löschen")
als("chef", True)
check(api("get", "/client/v1/info?ext=21", headers=H)[1]["klingelton"] == {}, "danach wieder der Ton der App")

if "--zeigen" in sys.argv:
    api("put", "/api/cisco/medien/benutzer", json={"an": True}); api("put", "/api/phonebook/settings", json={"benutzer": True})
    api("post", "/api/phoneapp/mobiles", json={"name": "LAB8845", "dn": "21", "art": "telefon", "cisco": {"modell": "8845", "mac": "00AABB112233"}})
    als("anna"); hoch("/api/cisco/klingelton", wav(), "gong.wav", name="Gong")
    wer["admin"] = "--admin" in sys.argv
    app.run("0.0.0.0", 8080)
print("alle Prüfungen bestanden")
