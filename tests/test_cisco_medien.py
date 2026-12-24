"""Tab „Cisco-Telefone“ ohne CME: Hintergründe, Klingeltöne, Firmware je Telefontyp, Sprache, Telefon-Konfiguration
(cisco_medien.py). Start: tests/run.sh test_cisco_medien"""
import contextlib, io, os, re, subprocess, sys, tarfile, tempfile
from pathlib import Path
d = tempfile.mkdtemp()
os.environ.update(ANLAGE="asterisk", TELRISE_ANMELDUNG="offen", TELRISE_DEMO="", VM_CONFIG_DIR=d + "/cfg", PHONEAPP_DATA_DIR=d + "/push",
                  VM_SPOOL_DIR=d + "/spool", VM_HOST_IP="192.168.10.110", SIP_DOMAIN="anlage.test", VM_AMI_SECRET="probe",
                  SIP_GW_NAME="", CISCO_DIR=d + "/cisco", TZ="Europe/Berlin")
os.environ.pop("CME_HOST", None)
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import anlage_asterisk
import cisco_medien
import cisco_web
import telrise

cisco_web.ASYNC = False


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


class Ami:
    def command(self, cmd):
        return ""


anlage_asterisk.ami_verbindung = lambda: Ami()
anlage_asterisk.Halten.start = lambda self: None


class Router(anlage_asterisk.KeineCme):
    pass


class Attrappe:
    def __init__(self):
        self.neustarts = []

    def neustart(self, geraet):
        self.neustarts.append(geraet)
        return True


att = Attrappe()
log = io.StringIO()
with contextlib.redirect_stdout(log):
    app = telrise.create_app(Router())
app.config["SHAREDLINE_AGENT"] = lambda: att
c = app.test_client()
CD = Path(d) / "cisco"


def api(methode, url, **kw):
    with contextlib.redirect_stdout(log):
        r = getattr(c, methode)(url, **kw)
    return r.status_code, (r.get_json() if r.is_json else r)


def hoch(url, felder):
    return api("post", url, data=felder, content_type="multipart/form-data")


for nr, name in (("21", "Thomas"), ("22", "Küche")):
    s, j = api("put", f"/api/anlage/anschluss/{nr}", json={"neu": True, "name": name, "standort": 1})
    check(s == 200, f"Anschluss {nr}")
s, j = api("post", "/api/phoneapp/mobiles", json={"name": "LAB8845", "dn": "21", "art": "telefon",
                                                    "cisco": {"modell": "8845", "mac": "00AABB112233"}})
check(s == 200, f"8845 angelegt {j}")
s, j = api("post", "/api/phoneapp/mobiles", json={"name": "LAB8851", "dn": "22", "art": "telefon",
                                                    "cisco": {"modell": "8845", "mac": "AABBCCDDEEFF", "typ": "8851"}})
check(s == 200, f"8851 angelegt {j}")
s, j = api("post", "/api/phoneapp/mobiles", json={"name": "LABfalsch", "dn": "22", "art": "telefon",
                                                    "cisco": {"modell": "8845", "mac": "AABBCCDDEE00", "typ": "7960"}})
check(s == 400, "unbekannter Typ abgelehnt")
s, j = api("get", "/api/phoneapp/mobiles")
check(next(g for g in j["devices"] if g["name"] == "LAB8851")["cisco"].get("typ") == "8851", "Typ gemerkt")
d45, d51 = CD / "SEP00AABB112233.cnf.xml", CD / "SEPAABBCCDDEEFF.cnf.xml"

# --- Sprache: Standard Deutsch in jeder Datei ---
check("<name>SIP_German_Germany</name>" in d45.read_text() and "<langCode>de_DE</langCode>" in d45.read_text(), "Deutsch voreingestellt")
s, j = api("get", "/api/cisco/sprache")
check(s == 200 and j["sprache"] == "de_DE" and any(a["code"] == "en_US" for a in j["auswahl"]), f"Sprache {j}")


def locale_tar(name):
    b = io.BytesIO()
    with tarfile.open(fileobj=b, mode="w") as t:
        for n, inhalt in (("td-sip.jar", b"J1"), ("rtl-sccp.jar", b"J2"), ("x/../../boese.jar", b"B"),
                          ("79xx.xml", b"x"), ("ld.tar.cfg", b"c")):
            ti = tarfile.TarInfo(n)
            ti.size = len(inhalt)
            t.addfile(ti, io.BytesIO(inhalt))
        ti = tarfile.TarInfo("link.jar")
        ti.type, ti.linkname = tarfile.SYMTYPE, "/etc/passwd"
        t.addfile(ti)
    return b.getvalue()


s, j = hoch("/api/cisco/sprache", {"file": (io.BytesIO(locale_tar("x")), "falsch.tar")})
check(s == 400, "falscher Paketname abgelehnt")
s, j = hoch("/api/cisco/sprache", {"file": (io.BytesIO(b"kein tar"), "CME-locale-fr_FR-French_France-14.1.tar")})
check(s == 400 and "Sprachpaket" in j["error"], f"kaputtes TAR {j}")
s, j = hoch("/api/cisco/sprache", {"file": (io.BytesIO(locale_tar("fr")), "CME-locale-fr_FR-French_France-14.1.14.1.tar"),
                                   "setzen": "1", "neustart": "1"})
check(s == 200 and j["dateien"] == 3 and j["sprache"] == "fr_FR", f"Sprachpaket installiert {j}")
ordner = CD / "SIP_French_France"
check(sorted(p.name for p in ordner.iterdir()) == ["boese.jar", "rtl-sccp.jar", "td-sip.jar"], "nur .jar, flach, ohne Link")
check(not (CD.parent / "boese.jar").exists() and (ordner / "td-sip.jar").read_bytes() == b"J1", "kein Ausbruch aus dem Ordner")
check("<name>SIP_French_France</name>" in d45.read_text() and "<langCode>fr_FR</langCode>" in d45.read_text(), "Telefondatei nennt Französisch")
check(re.search(r"</langCode>\n<version>1\.0\.\d+\.\d+-1</version>\n</userLocale>", d45.read_text()), "Telefondatei nennt den Stand der Sprachdateien")
check("<networkLocale>SIP_Germany</networkLocale>" in d45.read_text(), "Töne bleiben deutsch")
check(set(att.neustarts) == {"LAB8845", "LAB8851"}, f"Neustart aller Cisco-Telefone {att.neustarts}")
def locale_cop():
    b, aussen = io.BytesIO(), io.BytesIO()
    with tarfile.open(fileobj=b, mode="w") as t:
        for n in ("usr/local/cm/tftp/italy/ton.wav", "usr/local/cm/tftp/italian_italy/be-sip.jar", "usr/local/cm/tftp/italian_italy/7960-font.xml", "usr/local/cm/x/fremd.jar", "copstart.sh"):
            i = tarfile.TarInfo(n); i.size = 3; t.addfile(i, io.BytesIO(b"abc"))
    with tarfile.open(fileobj=aussen, mode="w:gz") as t:
        i = tarfile.TarInfo("po-locale-it_IT-14.3.1.5000-1.tar"); i.size = len(b.getvalue()); t.addfile(i, io.BytesIO(b.getvalue()))
    return b"SIGNATUR" * 40 + aussen.getvalue()
s, j = hoch("/api/cisco/sprache", {"file": (io.BytesIO(locale_cop()), "po-locale-it_IT-14.3.1.5000-1.cop.sha512")})
check(s == 200 and j["dateien"] == 1 and [p.name for p in (CD / "SIP_Italian_Italy").iterdir()] == ["be-sip.jar"], f"COP-Sprachpaket {j}")
s, j = hoch("/api/cisco/sprache", {"file": (io.BytesIO(b"nix" * 99), "po-locale-it_IT-14.3.1.5000-1.cop.sgn")})
check(s == 400 and (CD / "SIP_Italian_Italy" / "be-sip.jar").exists(), f"kaputtes COP abgelehnt {j}")
# Töne anderer Länder (combined_network)
def toene_cop(laender):
    b, aussen = io.BytesIO(), io.BytesIO()
    with tarfile.open(fileobj=b, mode="w") as t:
        for l in laender:
            for n in ("g3-tones.xml", "g4-tones.xml", "AnnRingBack.alaw.wav"):
                i = tarfile.TarInfo(f"usr/local/cm/tftp/{l}/{n}"); i.size = 8; t.addfile(i, io.BytesIO(b"<tones/>"))
    with tarfile.open(fileobj=aussen, mode="w:gz") as t:
        i = tarfile.TarInfo("x.tar"); i.size = len(b.getvalue()); t.addfile(i, io.BytesIO(b.getvalue()))
    return b"SIGNATUR" * 40 + aussen.getvalue()
COMB = "cm-locale-combined_network-15.0.1.3000-1.cop.sha512"
s, j = hoch("/api/cisco/sprache", {"file": (io.BytesIO(toene_cop(["austria", "italy"])), COMB)})
check(s == 200 and j["laender"] == 2 and j["toene"] == {"land": "", "laender": ["austria", "italy"], "paket": COMB}, f"Töne installiert {j}")
check(sorted(p.name for p in (CD / "Toene_austria").iterdir()) == ["g3-tones.xml", "g4-tones.xml"], "nur die Töne der Telefone")
s, j = api("put", "/api/cisco/sprache", json={"sprache": "fr_FR", "toene": "austria"})
check(s == 200 and re.search(r"<networkLocale>Toene_austria</networkLocale>\n<networkLocaleInfo>\n<name>Toene_austria</name>\n<version>1\.0\.\d+\.\d+-1</version>", d45.read_text()), "Telefondatei nennt Österreich")
s, j = api("put", "/api/cisco/sprache", json={"sprache": "fr_FR"})
check(j["toene"]["land"] == "austria", "Land bleibt beim Ändern der Sprache")
s, j = api("put", "/api/cisco/sprache", json={"sprache": "fr_FR", "toene": "../x"})
check(s == 400, "unbekanntes Land abgelehnt")
s, j = hoch("/api/cisco/sprache", {"file": (io.BytesIO(toene_cop(["italy"])), COMB)})
check(s == 200 and j["toene"]["land"] == "" and not (CD / "Toene_austria").exists() and "<networkLocale>SIP_Germany</networkLocale>" in d45.read_text(), "Land nicht mehr im Paket: deutsche Töne")
s, j = api("delete", "/api/cisco/sprache/it_IT")
check(s == 200, "COP-Sprachpaket gelöscht")
s, j = api("delete", "/api/cisco/sprache/fr_FR")
check(s == 400, "eingestellte Sprache nicht löschbar")
s, j = api("put", "/api/cisco/sprache", json={"sprache": "xx_XX"})
check(s == 400, "unbekannte Sprache abgelehnt")
s, j = api("put", "/api/cisco/sprache", json={"sprache": "de_DE"})
check(s == 200 and "<name>SIP_German_Germany</name>" in d45.read_text(), "zurück auf Deutsch")
s, j = api("delete", "/api/cisco/sprache/fr_FR")
check(s == 200 and not ordner.exists(), "Sprachpaket gelöscht")

# --- Firmware je Telefontyp ---
(CD / "sip8845_65.14-4-1-0401-1.loads").write_text("[PLATFORM_1]\nkern=kern8845_65.sbn rootfs=rootfs8845_65.sbn\n")
for n in ("kern8845_65.sbn", "rootfs8845_65.sbn", "gemeinsam.sbn"):
    (CD / n).write_text("x")
(CD / "sip88xx.14-4-1-0301-6.loads").write_bytes(b"\x00\x01sig\x00kern88xx.sbn\x00gemeinsam.sbn\xff")
(CD / "kern88xx.sbn").write_text("x")
s, j = api("get", "/api/cisco/firmware")
check([cisco_web.firmware_typen(x + ".loads") for x in ("SIP69xx.9-4-1-3SR3", "SIP6945.9-4-1-3SR2", "SIP6901.9-3-1-SR3-1", "sip894x.9-4-2SR2-2",
       "sip9951.9-4-2SR2-2", "sip9971.9-4-2SR2-2")] == [("6921", "6941", "6961"), ("6945",), ("6901",), ("8945",), ("9951",), ("9971",)], "Firmware 69xx, 8945, 99xx")
for n, (mo, ty) in enumerate((("6901", "6921"), ("6901", "6945"), ("8945", ""), ("9971", "9951"), ("9971", ""), ("7965", "7945"), ("7965", ""))):
    mac = f"AABBCC0000{n:02d}"
    st, jj = api("post", "/api/phoneapp/mobiles", json={"name": f"REIHE{n}", "dn": "21", "art": "telefon", "cisco": {"modell": mo, "mac": mac, "typ": ty}})
    ci = app.config["PHONEAPP_MOBILE"]["mobiles"]().get(f"REIHE{n}", {}).get("cisco", {})
    cnf = (CD / f"SEP{mac}.cnf.xml").read_text()
    check(st == 200 and ci.get("typ", "") == ty and "{{" not in cnf and "lineMode" not in cnf and "<name>21</name>" in cnf, f"{mo}/{ty} angelegt {jj}")
    check(f"<videoCapability>{int(mo != '7965')}</videoCapability>" in cnf and f"<ciscoCamera>{int(mo == '8945')}</ciscoCamera>" in cnf, f"{mo}: Video an, Kamera nur beim 8945")
mac4 = app.config["PHONEAPP_MOBILE"]["mobiles"]()["REIHE4"]["cisco"]["mac"]
st, jj = api("put", "/api/cisco/mac/REIHE4", json={"mac": mac4, "typ": "9951"})
check(st == 200, f"Typ 9971 -> 9951 {jj}")
for n in range(7):
    api("delete", f"/api/phoneapp/mobiles/REIHE{n}")
check([cisco_medien.firmware_fuer(x) for x in ("ATA190.1-2-2-003_SR2-1", "CP3905.9-4-1SR4-2", "ata192.11-2-4", "kern")]
      == [["Cisco ATA 190"], ["Cisco 3905"], ["ATA 191/192"], []], "Firmware ohne eigenen Typ: Name aus der Datei")
typen = {t["typ"]: t for t in j["typen"]}
check(s == 200 and set(typen) == {"8845", "8851"} and typen["8851"]["auswahl"] == ["sip88xx.14-4-1-0301-6"]
      and typen["8845"]["auswahl"] == ["sip8845_65.14-4-1-0401-1"], f"Typen mit passender Auswahl {typen}")
fw = {f["load"]: f for f in j["firmware"]}
check(fw["sip88xx.14-4-1-0301-6"]["dateien"] == 3 and fw["sip88xx.14-4-1-0301-6"]["typen"] == ["8811", "8841", "8851", "8861"],
      f"Dateien aus binärer .loads gelesen {fw}")
att.neustarts.clear()
s, j = api("put", "/api/cisco/firmware/8851", json={"load": "sip88xx.14-4-1-0301-6", "neustart": True})
check(s == 200 and "sip88xx.14-4-1-0301-6" in d51.read_text() and "sip88xx" not in d45.read_text(), "8851 bekommt sip88xx, 8845 nicht")
check(att.neustarts == ["LAB8851"], f"nur der Typ neu gestartet {att.neustarts}")
s, j = api("put", "/api/cisco/firmware/8845", json={"load": "gibtsnicht"})
check(s == 400, "unbekannte Firmware abgelehnt")
s, j = api("delete", "/api/cisco/firmware-datei/sip88xx.14-4-1-0301-6")
check(s == 400 and "zugewiesen" in j["error"], "zugewiesene Firmware nicht löschbar")
s, j = api("delete", "/api/cisco/firmware-datei/sip8845_65.14-4-1-0401-1")
check(s == 200 and not (CD / "kern8845_65.sbn").exists() and not (CD / "sip8845_65.14-4-1-0401-1.loads").exists()
      and (CD / "gemeinsam.sbn").exists(), "Löschen nimmt nur Dateien, die keine andere Firmware braucht")
# Typ umstellen
mac51 = app.config["PHONEAPP_MOBILE"]["mobiles"]()["LAB8851"]["cisco"]["mac"]
s, j = api("put", "/api/cisco/mac/LAB8851", json={"mac": mac51, "typ": "8845"})
check(s == 200 and "sip88xx" not in d51.read_text(), "Typ zurück auf 8845: keine Firmware")
s, j = api("put", "/api/cisco/mac/LAB8851", json={"mac": mac51, "typ": "8851"})
check(s == 200 and "sip88xx" in d51.read_text(), "wieder 8851")

# --- Telefon-Konfiguration ---
s, j = api("get", "/api/cisco/konfig")
check(s == 200 and {f["datei"] for f in j["dateien"]} == {d45.name, d51.name}, f"Liste der Telefondateien {j}")
s, j = api("get", f"/api/cisco/konfig/{d45.name}")
orig = j["original"]
check(j["text"] == orig and j["regeln"] == [], "ohne Anpassungen gleich")
neu = orig.replace("<preferredCodec>g722</preferredCodec>", "<preferredCodec>g711ulaw</preferredCodec>")
check(neu != orig, "Teständerung möglich")
stamp_vorher = d45.read_text().split("<versionStamp>")[1].split("<")[0]
att.neustarts.clear()
s, j = api("put", f"/api/cisco/konfig/{d45.name}", json={"text": neu, "neustart": True})
check(s == 200 and len(j["regeln"]) == 1 and "g711ulaw" in d45.read_text(), f"Anpassung gespeichert und angewandt {j.get('regeln')}")
stamp = d45.read_text().split("<versionStamp>")[1].split("<")[0]
check(stamp.isdigit() and stamp != stamp_vorher, "versionStamp neu berechnet")
check(att.neustarts == ["LAB8845"], "Telefon neu gestartet")
# Anpassung übersteht neues Erzeugen (Nummer ändern über Sprache wechseln)
api("put", "/api/cisco/sprache", json={"sprache": "en_US"})
check("g711ulaw" in d45.read_text() and "<langCode>en_US</langCode>" in d45.read_text(), "Anpassung bleibt beim Neuerzeugen")
api("put", "/api/cisco/sprache", json={"sprache": "de_DE"})
s, j = api("put", f"/api/cisco/konfig/{d45.name}", json={"text": "<device"})
check(s == 400, "kaputtes XML abgelehnt")
s, j = api("put", f"/api/cisco/konfig/{d45.name}", json={"text": neu.replace(f"<versionStamp>", "<versionStamp>1")})
check(s == 200 and not any("versionStamp" in r for r in j["regeln"]), "versionStamp ist keine Anpassung")
s, j = api("delete", f"/api/cisco/konfig/{d45.name}")
check(s == 200 and "g722" in d45.read_text() and j["regeln"] == [], "Anpassungen entfernt")
s, j = api("get", "/api/cisco/konfig/SEP000000000000.cnf.xml")
check(s == 400, "unbekannte Datei")

# --- Nummer eines Cisco-Telefons ändern ---
att.neustarts.clear()
s, j = api("post", "/api/phoneapp/mobiles/LAB8851/number", json={"dn": "21"})
check(s == 200 and j["number"] == "21", f"Nummer geändert {j}")
check("<name>21</name>" in d51.read_text() and "<name>22</name>" not in d51.read_text(), "Telefondatei nennt die neue Nummer")
check(att.neustarts == ["LAB8851"], f"Telefon neu gestartet {att.neustarts}")
s, j = api("get", "/api/phoneapp/mobiles")
g = next(x for x in j["devices"] if x["name"] == "LAB8851")
check(g["cisco"]["leitungen"] == [{"nummer": "21"}] and g["cisco"]["typ"] == "8851", f"Leitung angeglichen, Typ bleibt {g['cisco']}")
s, j = api("post", "/api/phoneapp/mobiles/LAB8851/number", json={"dn": "99"})
check(s == 400, "unbekannter Anschluss abgelehnt")
api("post", "/api/phoneapp/mobiles/LAB8851/number", json={"dn": "22"})

# --- Hintergrundbilder ---
from PIL import Image
b = io.BytesIO()
Image.new("RGB", (1600, 1200), (10, 80, 200)).save(b, "JPEG")
s, j = hoch("/api/cisco/hintergrund", {"file": (io.BytesIO(b.getvalue()), "blau.jpg"), "name": "Blaues Meer"})
check(s == 200 and j["name"] == "Blaues_Meer", f"Bild hochgeladen {j}")
wd = CD / "Desktops/800x480x24"
check(Image.open(wd / "Blaues_Meer.png").size == (800, 480) and Image.open(wd / "Blaues_Meer_thumb.png").size == (139, 109), "Größen")
check('URL="TFTP:Desktops/800x480x24/Blaues_Meer.png"' in (wd / "List.xml").read_text(), "List.xml ergänzt")
s, j = hoch("/api/cisco/hintergrund", {"file": (io.BytesIO(b.getvalue()), "blau.jpg"), "name": "Blaues Meer"})
check(s == 400, "doppelter Name abgelehnt")
s, j = hoch("/api/cisco/hintergrund", {"file": (io.BytesIO(b"kein bild"), "x.jpg")})
check(s == 400, "kein Bild abgelehnt")
s, j = api("get", "/api/cisco/medien")
check(s == 200 and [w["name"] for w in j["hintergruende"]] == ["Blaues_Meer"] and j["hintergruende"][0]["da"], f"Liste {j}")
s, r = api("get", "/api/cisco/medien/bild/Blaues_Meer_thumb.png")
check(s == 200 and r.mimetype == "image/png", "Vorschau ausgeliefert")
s, r = api("get", "/api/cisco/medien/bild/List.xml")
check(s == 400, "nur Bilder der Liste")
s, j = api("get", "/api/cisco")
check(j["hintergruende"] == 1, f"Zähler zählt Vorschaubilder nicht mit {j}")
s, j = api("delete", "/api/cisco/hintergrund/Blaues_Meer.png")
check(s == 200 and not (wd / "Blaues_Meer.png").exists() and not (wd / "Blaues_Meer_thumb.png").exists()
      and "Blaues_Meer" not in (wd / "List.xml").read_text(), "Bild gelöscht")

# --- Klingeltöne ---
wav = Path(d) / "ton.wav"
subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "sine=frequency=800:duration=4", str(wav)], check=True)
(CD / "Ringlist-wb.xml").write_text("<CiscoIPPhoneRingList>\n</CiscoIPPhoneRingList>\n")
s, j = hoch("/api/cisco/klingelton", {"file": (io.BytesIO(wav.read_bytes()), "ton.wav"), "name": "Mein Ton", "start": "1"})
check(s == 200 and j["file"] == "Mein_Ton.raw" and j["seconds"] <= 2.01, f"Klingelton umgerechnet {j}")
roh = (CD / "Mein_Ton.raw").read_bytes()
check(len(roh) <= 16080 and len(roh) % 240 == 0, f"Cisco-Format ({len(roh)} Byte)")
check("Mein_Ton.raw" in (CD / "RingList.xml").read_text() and "Mein_Ton.raw" in (CD / "Ringlist-wb.xml").read_text()
      and not (CD / "DistinctiveRingList.xml").exists(), "in die vorhandenen Listen eingetragen")
s, j = api("get", "/api/cisco/medien")
check([t["name"] for t in j["klingeltoene"]] == ["Mein Ton"], f"Liste {j['klingeltoene']}")
s, r = api("get", "/api/cisco/klingelton/Mein_Ton.raw")
check(s == 200 and r.data[:4] == b"RIFF", "als WAV anhörbar")
s, j = hoch("/api/cisco/klingelton", {"file": (io.BytesIO(wav.read_bytes()), "ton.wav"), "name": "Mein Ton"})
check(s == 400, "doppelt abgelehnt")
s, j = hoch("/api/cisco/klingelton", {"file": (io.BytesIO(wav.read_bytes()), "ton.wav"), "name": "<script>"})
check(s == 400, "Name mit Sonderzeichen abgelehnt")
s, j = api("delete", "/api/cisco/klingelton/Mein_Ton.raw")
check(s == 200 and not (CD / "Mein_Ton.raw").exists() and "Mein_Ton" not in (CD / "RingList.xml").read_text()
      and "Mein_Ton" not in (CD / "Ringlist-wb.xml").read_text(), "Klingelton gelöscht")
s, j = api("delete", "/api/cisco/klingelton/..%2Fx.raw")
check(s in (400, 404), "Pfad abgelehnt")

print("alle Prüfungen bestanden")
