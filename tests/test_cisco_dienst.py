"""Dienst cisco (cisco_dienst.py): TFTP und HTTP auf 127.0.0.1 mit freien Ports.
Start: tests/run.sh test_cisco_dienst"""
import json, os, socket, struct, sys, tempfile, time
from pathlib import Path
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
import cisco_dienst


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


ordner = Path(tempfile.mkdtemp()) / "cisco"
ordner.mkdir()
klein = b"<device>" + b"x" * 100 + b"</device>"
gross = os.urandom(1300)
(ordner / "SEPE840400D4BEE.cnf.xml").write_bytes(klein)
(ordner / "CTU24.raw").write_bytes(gross)
(ordner / "gesehen").mkdir()
(ordner / "gesehen" / "geheim.json").write_text("{}")
aussen = ordner.parent / "aussen.txt"
aussen.write_text("nicht lesen")
(ordner / "link").symlink_to(aussen)

zeit = [0.0]
d = cisco_dienst.Dienst(ordner, "127.0.0.1", 0, 0, uhr=lambda: zeit[0], abgeben=False)  # der Test läuft als root im Container
zeilen = []
d.log = zeilen.append
d.start()


def tftp(name, opts=None, blk=512):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(3)
    pkt = struct.pack("!H", 1) + name.encode() + b"\0octet\0"
    for k, v in (opts or {}).items():
        pkt += k.encode() + b"\0" + v.encode() + b"\0"
    s.sendto(pkt, ("127.0.0.1", d.tftp_port))
    daten, bloecke, ports, oack = b"", [], set(), None
    while True:
        p, a = s.recvfrom(4096)
        ports.add(a[1])
        op = struct.unpack("!H", p[:2])[0]
        if op == 5:
            return {"fehler": struct.unpack("!H", p[2:4])[0], "ports": ports}
        if op == 6:
            oack = p[2:].split(b"\0")
            s.sendto(struct.pack("!HH", 4, 0), a)
            continue
        n = struct.unpack("!H", p[2:4])[0]
        bloecke.append(len(p) - 4)
        daten += p[4:]
        s.sendto(struct.pack("!HH", 4, n), a)
        if len(p) - 4 < blk:
            return {"daten": daten, "bloecke": bloecke, "ports": ports, "oack": oack}


def http(pfad, methode="GET"):
    s = socket.create_connection(("127.0.0.1", d.http_port), timeout=3)
    s.sendall(f"{methode} {pfad} HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n".encode())
    roh = b""
    while True:
        b = s.recv(65536)
        if not b:
            break
        roh += b
    s.close()
    kopf, _, body = roh.partition(b"\r\n\r\n")
    zl = kopf.decode().split("\r\n")
    return zl[0], {k.lower(): v for k, v in (z.split(": ", 1) for z in zl[1:])}, body


# TFTP mit Optionen
r = tftp("SEPE840400D4BEE.cnf.xml", {"blksize": "1024", "tsize": "0"}, 1024)
check(r["daten"] == klein and r["oack"] == [b"blksize", b"1024", b"tsize", str(len(klein)).encode(), b""], "TFTP: OACK, Inhalt gleich")
check(d.tftp_port not in r["ports"], "TFTP: Antwort von neuem Port")
r = tftp("CTU24.raw")
check(r["daten"] == gross and r["bloecke"] == [512, 512, 276], "TFTP: Standardblockgröße, drei Blöcke bei 1300 Byte (letzter < 512)")
gleich = (ordner / "g512.bin")
gleich.write_bytes(b"a" * 1024)
r = tftp("g512.bin")
check(r["bloecke"] == [512, 512, 0], "TFTP: Vielfaches der Blockgröße endet mit leerem Block")
r = tftp("CTU24.raw", {"blksize": "1024"}, 1024)
check(r["daten"] == gross and r["bloecke"] == [1024, 276], "TFTP: blksize 1024, zwei Blöcke")

# HTTP
st, h, b = http("/SEPE840400D4BEE.cnf.xml")
check(st == "HTTP/1.1 200 OK" and h["content-type"] == "text/xml" and h["content-length"] == str(len(klein)) and b == klein,
      "HTTP: xml als text/xml, Länge stimmt")
st, h, b = http("/CTU24.raw")
check(st.startswith("HTTP/1.1 200") and h["content-type"] == "application/octet-stream" and b == gross, "HTTP: raw als octet-stream")
st, h, b = http("/CTU24.raw", "HEAD")
check(st.startswith("HTTP/1.1 200") and h["content-length"] == "1300" and b == b"", "HTTP: HEAD ohne Körper")

# Pfade
for pfad in ("/../etc/passwd", "/%2e%2e/x", "/%2e%2e/aussen.txt", "/..%2faussen.txt", "/link", "/gesehen/geheim.json", "/"):
    st, h, b = http(pfad)
    check(st.startswith("HTTP/1.1 404") and b"nicht lesen" not in b, f"HTTP {pfad}: 404")
for name in ("../aussen.txt", "/etc/passwd", "link", "gesehen/geheim.json", "a\0b"):
    check(tftp(name).get("fehler") == 1, f"TFTP {name!r}: Fehler 1")
check(not (ordner / "gesehen" / "ETC.json").exists() and sorted(p.name for p in (ordner / "gesehen").iterdir()) == ["geheim.json"],
      "Pfadversuche melden nichts")

# unbekanntes Gerät
st, h, b = http("/SEP108CCF75E087.cnf.xml")
j = ordner / "gesehen" / "108CCF75E087.json"
check(st.startswith("HTTP/1.1 404") and j.exists(), "fehlende Telefondatei: 404 und Meldung")
m = json.loads(j.read_text())
check(set(m) == {"mac", "datei", "adresse", "weg", "zeit"} and m["mac"] == "108CCF75E087" and m["datei"] == "SEP108CCF75E087.cnf.xml"
      and m["adresse"] == "127.0.0.1" and m["weg"] == "http", f"Meldung: Felder und Werte {m}")
t1 = os.stat(j).st_mtime_ns
os.utime(j, ns=(t1 - 5_000_000_000, t1 - 5_000_000_000))
t1 = os.stat(j).st_mtime_ns
zeit[0] = 30
tftp("SEP108CCF75E087.cnf.xml")
check(os.stat(j).st_mtime_ns == t1, "zweite Anfrage binnen 60 s schreibt nicht neu")
zeit[0] = 61
tftp("SEP108CCF75E087.cnf.xml")
check(os.stat(j).st_mtime_ns != t1 and json.loads(j.read_text())["weg"] == "tftp", "nach 60 s wieder gemeldet (jetzt per TFTP)")
http("/ATA00A1B2C3D4E5.cnf.xml")
check((ordner / "gesehen" / "00A1B2C3D4E5.json").exists(), "ATA wird gemeldet")
http("/irgendwas.xml")
http("/SEP12.cnf.xml")
check(len(list((ordner / "gesehen").glob("*.json"))) == 3, "andere fehlende Dateien melden nichts")

# Absender
check(cisco_dienst.erlaubt("192.168.20.40") and cisco_dienst.erlaubt("10.1.2.3") and cisco_dienst.erlaubt("172.31.0.5")
      and cisco_dienst.erlaubt("127.0.0.1"), "erlaubt: private Netze")
check(not cisco_dienst.erlaubt("8.8.8.8") and not cisco_dienst.erlaubt("100.64.0.1") and not cisco_dienst.erlaubt("172.32.0.1")
      and not cisco_dienst.erlaubt("x") and not cisco_dienst.erlaubt("::1"), "erlaubt: sonst nicht")

# Protokoll
check("cisco: tftp 127.0.0.1 SEPE840400D4BEE.cnf.xml 200" in zeilen, "Protokollzeile TFTP")
check("cisco: http 127.0.0.1 SEPE840400D4BEE.cnf.xml 200" in zeilen, "Protokollzeile HTTP")
check(not any(klein.decode() in z or "nicht lesen" in z for z in zeilen), "kein Inhalt im Protokoll")

# Rechte abgeben: nur als root
class Sys:
    def __init__(self, euid): self.euid, self.aufrufe = euid, []
    def geteuid(self): return self.euid
    def setgroups(self, g): self.aufrufe.append(("groups", g))
    def setgid(self, g): self.aufrufe.append(("gid", g))
    def setuid(self, u): self.aufrufe.append(("uid", u))
x = Sys(1000)
check(cisco_dienst.rechte_abgeben(x) is False and x.aufrufe == [], "nicht root: kein Wechsel")
x = Sys(0)
check(cisco_dienst.rechte_abgeben(x) is True and x.aufrufe == [("groups", []), ("gid", 10001), ("uid", 10001)],
      "root: Gruppen leer, gid vor uid, 10001")

# gesehen/ begrenzt (die ältesten fallen weg), _gemeldet wächst nicht ohne Ende, HTTP mit Zeitlimit
cisco_dienst.GESEHEN_MAX = 4
for i in range(8):
    zeit[0] = 1000 + i
    d.melden("SEP0000000000%02d.cnf.xml" % i, "127.0.0.1", "http")
    time.sleep(0.01)
namen = sorted(p.name for p in (ordner / "gesehen").glob("*.json"))
check(len(namen) == 4 and "000000000007.json" in namen and "000000000000.json" not in namen, f"gesehen/ begrenzt {namen}")
zeit[0] = 5000
d.melden("SEP0000000000AA.cnf.xml", "127.0.0.1", "http")
check(len(d._gemeldet) <= 4, f"_gemeldet aufgeräumt ({len(d._gemeldet)})")
check(d._handler().timeout == cisco_dienst.HTTP_TIMEOUT == 10, "HTTP-Zeitlimit 10 s")

d.stop()
print("alles in Ordnung")


# Typ des Telefons: aus Text, aus dem User-Agent, im Hintergrund von der Weboberfläche
import cisco_dienst as _cd
check(_cd.typ_aus_text("CP-8845") == "8845" and _cd.typ_aus_text("Cisco-CP8865/14.2.1") == "8865"
      and _cd.typ_aus_text("<title>Cisco IP Phone 6901</title>") == "6901" and _cd.typ_aus_text("ATA192-3PW-K9") == "ata"
      and _cd.typ_aus_text("Linux") == "", "typ_aus_text")
d2 = _cd.Dienst(ordner, "127.0.0.1", 0, 0, abgeben=False)
d2.log = lambda z: None
d2.melden("SEP0A0B0C0D0E01.cnf.xml", "127.0.0.1", "http", "Cisco-CP8851/14.2.1")
j = json.loads((ordner / "gesehen" / "0A0B0C0D0E01.json").read_text())
check(j.get("typ") == "8851", f"Typ aus User-Agent {j}")
d2.typ_fragen = lambda a, **k: ("6901", "CP-6901")
d2.melden("SEP0A0B0C0D0E02.cnf.xml", "127.0.0.1", "tftp")
for _ in range(50):
    j = json.loads((ordner / "gesehen" / "0A0B0C0D0E02.json").read_text())
    if j.get("typ"):
        break
    time.sleep(0.05)
check(j.get("typ") == "6901" and j.get("modell_text") == "CP-6901", f"Typ von der Weboberfläche {j}")

# Alte Meldung ohne Typ: der Dienst fragt von selbst nach, ohne Antwort erst nach einer Pause wieder
uhr3, gefragt = [1000.0], []
d3 = _cd.Dienst(ordner, "127.0.0.1", 0, 0, uhr=lambda: uhr3[0], abgeben=False)
d3.log = lambda z: None
f3 = ordner / "gesehen" / "0A0B0C0D0E03.json"
f3.write_text(json.dumps({"mac": "0A0B0C0D0E03", "datei": "SEP0A0B0C0D0E03.cnf.xml", "adresse": "127.0.0.1"}))
d3.typ_fragen = lambda a, mac="": (gefragt.append(mac), ("", ""))[1]
d3.nachfragen(); d3.nachfragen()
check(gefragt.count("0A0B0C0D0E03") == 1 and "0A0B0C0D0E01" not in gefragt, "ohne Antwort: Pause; mit Typ: keine Frage")
uhr3[0] += 601
d3.typ_fragen = lambda a, mac="": ("6901", "CP-6901")
d3.nachfragen()
check(json.loads(f3.read_text()).get("typ") == "6901", "Typ nachgetragen")

# Die Adresse gehört inzwischen einem anderen Telefon: nichts übernehmen
class _Antwort:
    status = 200
    def read(self, n): return b"<MACAddress>10:8C:CF:75:E0:87</MACAddress><ModelNumber>CP-6901</ModelNumber>"
class _Verb:
    def __init__(self, *a, **k): pass
    def request(self, *a, **k): pass
    def getresponse(self): return _Antwort()
    def close(self): pass
_echt, _cd.http.client.HTTPConnection = _cd.http.client.HTTPConnection, _Verb
check(_cd.typ_fragen("127.0.0.1", mac="108CCF75E087")[0] == "6901" and _cd.typ_fragen("127.0.0.1", mac="0A0B0C0D0E03") == ("", ""), "MAC wird verglichen")
_cd.http.client.HTTPConnection = _echt
print("Typ nachfragen in Ordnung")
