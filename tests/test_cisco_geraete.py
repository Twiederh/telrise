"""Telefondateien für Cisco-Telefone (cisco_geraete.py). Start: tests/run.sh test_cisco_geraete
Fixtures neu schreiben: CISCO_FIXTURES=1 python tests/test_cisco_geraete.py (nur nach Durchsicht)."""
import os, re, stat, sys, tempfile
from pathlib import Path
from xml.dom.minidom import parseString
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import cisco_geraete as cg

DATEN = Path(__file__).parent / "daten" / "cisco"
UMG = {"host": "192.0.2.10", "tz": "Europe/Berlin", "firmware": None}


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


def fall(modell, name, mac, port=1):
    g = {"name": name, "password": "geheim123", "mac": mac, "port": port}
    return cg.telefondatei(modell, g, [{"nummer": "22", "anzeige": "Küche"}], UMG)


FAELLE = {
    "8845": ("8845", "LAB8845a", "00AABB445566", 1),
    "6901": ("6901", "LAB6901b", "E840400D4BEE", 1),
    "ata1": ("ata", "LABata1", "34DBFD18A806", 1),
    "ata2": ("ata", "LABata2", "34DBFD18A806", 2),
}

# MAC, Dateinamen
check(cg.normal_mac("e8:40:40:0d:4b:ee") == "E840400D4BEE", "MAC normalisiert (:)")
check(cg.normal_mac("e840.400d.4bee") == "E840400D4BEE", "MAC normalisiert (.)")
check(cg.normal_mac(" E8-40-40-0D-4B-EE ") == "E840400D4BEE", "MAC normalisiert (-, Leerzeichen)")
for schlecht in ("E840400D4BE", "E840400D4BEEE", "G840400D4BEE", ""):
    try:
        cg.normal_mac(schlecht)
        check(False, "MAC %r abgelehnt" % schlecht)
    except ValueError as e:
        check(str(e) == "MAC: 12 Hex-Ziffern", "MAC %r abgelehnt" % schlecht)
check(cg.dateiname("ata", "34DBFD18A806", 2) == "ATADBFD18A80601.cnf.xml", "ATA Port 2")
check(cg.dateiname("ata", "34DBFD18A806") == "ATA34DBFD18A806.cnf.xml", "ATA Port 1")
check(cg.dateiname("8845", "00AABB445566") == "SEP00AABB445566.cnf.xml", "SEP-Name")

# Fixtures
for k, (m, n, mac, p) in FAELLE.items():
    text = fall(m, n, mac, p)
    f = DATEN / (k + ".cnf.xml")
    if os.environ.get("CISCO_FIXTURES"):
        f.write_text(text, encoding="utf-8")
    check(text == f.read_text(encoding="utf-8"), "Fixture " + k)
    parseString(text.encode("utf-8"))
    check("{{" not in text, "keine Platzhalter übrig " + k)

# Transport, Codec, kpml
for m in ("8845", "6901"):
    t = fall(m, "X", "00AABB445566")
    check("<transportLayerProtocol>1</transportLayerProtocol>" in t, m + " TCP")
    check("<preferredCodec>g722</preferredCodec>" in t, m + " g722")
t = fall("ata", "X", "34DBFD18A806")
check("<transportLayerProtocol>2</transportLayerProtocol>" in t, "ATA UDP")
check("<preferredCodec>g711ulaw</preferredCodec>" in t, "ATA g711")
check("<kpml>0</kpml>" in t, "ATA kpml 0")
check("<sipPort>5062</sipPort>" in t and "<processNodeName>192.0.2.10</processNodeName>" in t, "Server und Port")
check("<authPassword>geheim123</authPassword>" in t and "<authName>X</authName>" in t, "Zugang")

# <name> außerhalb von sipLines unverändert
def namen_aussen(x):
    a, b = x.index("<sipLines>"), x.index("</sipLines>")
    return re.findall(r"<name>(.*?)</name>", x[:a] + x[b:])
for m in cg.MODELLE:
    vor = cg._vorlage(m).replace("{{LOCALE}}", "SIP_German_Germany")
    t = fall(m, "X", "00AABB445566")
    check(namen_aussen(t) == namen_aussen(vor), "<name> außerhalb sipLines unverändert " + m)
    check(re.findall(r"<name>(.*?)</name>", t[t.index("<sipLines>"):t.index("</sipLines>")]) == ["22"],
          "Leitung eingesetzt " + m)

# Firmware
t = fall("8845", "X", "00AABB445566")
check("<loadInformation></loadInformation>" in t, "ohne Firmware leer")
u = dict(UMG, firmware="sip8845_65.14-4-1-0401-1")
t = cg.telefondatei("8845", {"name": "X", "password": "p", "mac": "00AABB445566", "port": 1},
                    [{"nummer": "22", "anzeige": "K"}], u)
check("<loadInformation>sip8845_65.14-4-1-0401-1</loadInformation>" in t, "mit Firmware")

# Sonderzeichen, mehrere Leitungen
t = cg.telefondatei("6901", {"name": "X", "password": "p<&>", "mac": "E840400D4BEE", "port": 1},
                    [{"nummer": "22", "anzeige": "A&B <x>"}, {"nummer": "23", "anzeige": "Zwei"}], UMG)
check("<displayName>A&amp;B &lt;x&gt;</displayName>" in t, "Anzeige escaped")
check("p&lt;&amp;&gt;" in t, "Kennwort escaped")
d = parseString(t.encode("utf-8"))
check(len(d.getElementsByTagName("line")) == 2, "zwei Leitungen, XML lesbar")
check('button="2" lineIndex="2"' in t, "Leitungsindex")

# Zeitzone
check(cg.zeitzone("Europe/Berlin") == "W. Europe Standard/Daylight Time", "Zone Berlin")
check(cg.zeitzone("Europe/London") == "GMT Standard/Daylight Time", "Zone London")
check(cg.zeitzone("Mars/Olympus") == "Greenwich Standard Time", "Zone unbekannt")
check(cg.zeitzone("") == "Greenwich Standard Time", "Zone leer")

# Platzhalter nur einmal eingesetzt: Name "{{KENNWORT}}" zeigt nie das Kennwort
t = cg.telefondatei("8845", {"name": "{{KENNWORT}}", "password": "geheimXYZ", "mac": "00AABB445566", "port": 1},
                    [{"nummer": "21", "anzeige": "{{KENNWORT}} {{HOST}}"}], UMG)
check(t.count("geheimXYZ") == 1 and "<displayName>{{KENNWORT}} {{HOST}}</displayName>" in t
      and "<authName>{{KENNWORT}}</authName>" in t, "eingesetzte Werte werden nicht erneut ersetzt")
check(re.search(r"<versionStamp>\d+</versionStamp>", t), "Stand eingesetzt")

# Wählplan
assert 'MATCH="0112" Timeout="0"' in cg.dialplan(["21"], amt=True) and "0112" not in cg.dialplan(["21"])
dp = cg.dialplan(["21", "210", "12", "123", "11"])
regeln = re.findall(r'MATCH="([^"]*)" Timeout="(\d)"', dp)
check(regeln[:2] == [("110", "0"), ("112", "0")], "110/112 zuerst, Timeout 0")
check(dict(regeln[2:-1]) == {"21": "3", "210": "0", "12": "3", "123": "0", "11": "3"}, "Timeouts nach Präfix")
check(not any("." in m for m, _ in regeln), "keine Platzhalterregeln")
check(regeln[-1] == ("*", "3"), "letzte Regel *")
check(len(regeln) == 8, "je Nummer eine Regel")
parseString(dp.encode("utf-8"))

# Softkeys
sk = cg.softkeys()
parseString(sk.encode("utf-8"))
for k in ("Barge", "cBarge", "iDivert", "Confrn", "Park"):
    check('"%s"' % k not in sk, "Softkey %s fehlt" % k)
check('"Hold"' in sk and '"Resume"' in sk, "Halten und Fortsetzen da")

# schreiben
with tempfile.TemporaryDirectory() as td:
    o = Path(td)
    (o / "SEPAAAAAAAAAAAA.cnf.xml").write_text("alt")
    (o / "RingList.xml").write_text("fremd")
    doc = {"x": {"number": "9", "password": "p"},
           "LAB8845a": {"number": "21", "password": "geheim123",
                        "cisco": {"modell": "8845", "mac": "00AABB445566", "leitungen": [{"nummer": "21"}]}},
           "LABata2": {"number": "23", "password": "geheim456",
                       "cisco": {"modell": "ata", "mac": "34DBFD18A806", "port": 2}}}
    um = {"host": "192.0.2.10", "tz": "Europe/Berlin", "firmware": {"8845": "sip8845_65.14-4-1-0401-1"}}
    erg = cg.schreiben(o, doc, lambda n: "Name" + n, um)
    check({"SEP00AABB445566.cnf.xml", "ATADBFD18A80601.cnf.xml", "dialplan.xml", "softkey_cme.xml",
           "SIP_Germany/g3-tones.xml"} == erg, "Rückgabe: " + ", ".join(sorted(erg)))
    check(stat.S_IMODE((o / "SEP00AABB445566.cnf.xml").stat().st_mode) == 0o640, "Modus 0640")
    check((o / "SIP_Germany" / "g3-tones.xml").read_bytes() == cg.TOENE.read_bytes(), "Töne byte-gleich")
    check(not (o / "SEPAAAAAAAAAAAA.cnf.xml").exists(), "verwaiste Datei gelöscht")
    check((o / "RingList.xml").exists(), "fremde Datei bleibt")
    t = (o / "SEP00AABB445566.cnf.xml").read_text(encoding="utf-8")
    check("sip8845_65.14-4-1-0401-1" in t and "NameN" not in t and "Name21" in t, "Firmware je Modell, Anzeige")
    a = (o / "ATADBFD18A80601.cnf.xml").read_text(encoding="utf-8")
    check("<loadInformation></loadInformation>" in a and "<name>23</name>" in a, "ATA ohne Firmware, Nummer")
    check('MATCH="21" Timeout="0"' in (o / "dialplan.xml").read_text(), "Wählplan aus Nummern")
    check(not [p for p in o.rglob("*") if p.name.endswith(".tmp")], "keine Reste")
    # interne Nummern der Anlage: Gruppe 210 neben der Leitung 21 (sonst wäre 210 am Telefon nicht wählbar)
    cg.schreiben(o, doc, lambda n: "Name" + n, um, intern=["21", "210", "30", "23"])
    r = dict(re.findall(r'MATCH="([^"]*)" Timeout="(\d)"', (o / "dialplan.xml").read_text()))
    check(r.get("21") == "3" and r.get("210") == "0" and r.get("30") == "0" and r.get("23") == "0",
          f"Leitung 21 wartet wegen Gruppe 210, 210 sofort: {r}")
    # zweiter Lauf: Gerät weg
    cg.schreiben(o, {}, lambda n: "", um)
    check(not (o / "SEP00AABB445566.cnf.xml").exists(), "Gerät gelöscht -> Datei weg")
print("ok")
