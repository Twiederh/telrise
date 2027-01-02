"""Erzeuger der Telefondateien für Cisco-Telefone (88xx, 69xx, 79x2/79x5, 8945, 9951/9971, ATA19x) in der Anlage ohne CME.

Ohne Flask, ohne Netz. Die Vorlagen unter cisco/vorlagen/ enthalten nur Platzhalter; hier werden
Werte eingesetzt (immer escaped). Geschrieben wird atomar in das Volume `cisco`."""
import os
import re
import zlib
from pathlib import Path
from xml.sax.saxutils import escape

TYPEN_88XX = ("8811", "8841", "8845", "8851", "8861", "8865")
# Modell (= Telefondatei, Telefonvorlagen) -> Telefontypen (= Firmware). Der Typ, der wie das Modell heißt, steht nicht am Gerät.
REIHEN = {"8845": TYPEN_88XX, "6901": ("6901", "6911", "6921", "6941", "6945", "6961"), "8945": ("8945",),
          "7965": ("7942", "7945", "7962", "7965", "7975"), "9971": ("9951", "9971"), "ata": ("ata",), "webexboard": ("webexboard",),
          "jabber": ("jabber",)}         # Cisco Jabber für Windows und macOS (jabber.py), `mac` ist der Gerätename CSF…
MODELLE = tuple(REIHEN)
# Sprache der Menues: Code -> Name des Ordners (SIP_<Name>/); de_DE ist der Standard
SPRACHE_STANDARD = "de_DE"
SPRACHE_EINGEBAUT = {"en_US": "English_United_States"}
_HIER = Path(__file__).resolve().parent
VORLAGEN = _HIER / "cisco" / "vorlagen"
TOENE = _HIER / "tools" / "cisco" / "SIP_Germany" / "g3-tones.xml"

# Server und Port der Telefone (Kamailio, Tischtelefone)
SIP_PORT = 5062
# Transport laut Telefondatei: TCP (1) für die Telefone, UDP (2) für das ATA
_TRANSPORT = {m: "2" if m == "ata" else "1" for m in MODELLE}
_CODEC = {m: "g711ulaw" if m == "ata" else "g722" for m in MODELLE}

_ZONEN = {
    "W. Europe Standard/Daylight Time": (
        "Berlin", "Vienna", "Zurich", "Amsterdam", "Brussels", "Paris", "Rome", "Madrid",
        "Stockholm", "Oslo", "Copenhagen", "Prague", "Warsaw"),
    "GMT Standard/Daylight Time": ("London", "Dublin", "Lisbon"),
}


def normal_mac(text):
    """MAC ohne `:.-` und Leerzeichen, groß; sonst ValueError."""
    m = "".join(c for c in str(text or "") if c not in ":.- \t").upper()
    if len(m) != 12 or any(c not in "0123456789ABCDEF" for c in m):
        raise ValueError("MAC: 12 Hex-Ziffern")
    return m


def dateiname(modell, mac, port=1):
    """Name der Telefondatei: SEP<MAC>.cnf.xml; ATA Port 1 ATA<MAC>, Port 2 ATA<MAC[2:]>01."""
    if modell == "jabber":
        if not re.fullmatch(r"CSF[A-Z0-9]{1,12}", str(mac)):
            raise ValueError("Gerätename: CSF und bis zu 12 Zeichen")
        return "%s.cnf.xml" % mac
    mac = normal_mac(mac)
    if modell == "ata":
        return "ATA%s.cnf.xml" % (mac if int(port or 1) == 1 else mac[2:] + "01")
    if modell not in MODELLE:
        raise ValueError("Modell unbekannt")
    return "SEP%s.cnf.xml" % mac


def zeitzone(tz):
    """Windows-artiger Zonenname der Telefone aus TZ (Europe/Berlin ...); sonst UTC."""
    kont, _, ort = str(tz or "").partition("/")
    if kont == "Europe":
        for name, orte in _ZONEN.items():
            if ort in orte:
                return name
    return "Greenwich Standard Time"


def dialplan(nummern, amt=False):
    """dialplan.xml: 110/112 zuerst, je interne Nummer eine genaue Regel, zuletzt `*` (Ende nach 3 s).

    Eine Nummer, die Anfang einer anderen internen Nummer oder von 110/112 ist, wartet 3 s (sonst
    würde z. B. 21 vor 210 oder 11 vor 110 abgeschickt); alle anderen gehen sofort (Timeout 0)."""
    notruf = ["110", "112"]              # amt: Amtsholung, auch mit 0 davor
    intern = []
    for n in nummern:
        n = str(n)
        if n.isdigit() and n not in notruf and n not in intern:
            intern.append(n)
    z = ['  <TEMPLATE MATCH="%s" Timeout="0" User="Phone"/>' % n for n in notruf]
    if amt:
        z += ['  <TEMPLATE MATCH="0%s" Timeout="0" User="Phone"/>' % n for n in notruf]
    for n in intern:
        warten = any(m != n and m.startswith(n) for m in intern + notruf)
        z.append('  <TEMPLATE MATCH="%s" Timeout="%d" User="Phone"/>' % (n, 3 if warten else 0))
    z.append('  <TEMPLATE MATCH="*" Timeout="3" User="Phone"/>')
    return "<DIALTEMPLATE>\n" + "\n".join(z) + "\n</DIALTEMPLATE>\n"


# Softkeys: ohne Aufschalten (Barge, cBarge), Umleiten (iDivert), Konferenz (Confrn), Parken (Park)
_SOFTKEYS = [  # (keyID, tag, eventID, helpID)
    ("Redial", 1, 1, 301), ("NewCall", 2, 2, 302), ("Hold", 3, 3, 303), ("Transfer", 4, 4, 304),
    ("CFwdALL", 5, 5, 305), ("&lt;&lt;", 8, 8, 308), ("EndCall", 9, 9, 309), ("Resume", 10, 10, 310),
    ("Answer", 11, 11, 311), ("Join", 15, 15, 315), ("MeetMe", 16, 16, 316), ("PickUp", 17, 17, 317),
    ("GPickUp", 18, 18, 318), ("RmLstC", 57, 19, 319), ("DirTrfr", 77, 28, 328), ("Select", 78, 29, 329),
    ("Dial", 0, 100, 0), ("DND", 63, 69, 369), ("Mobility", 7723, 37, 337), ("HLog", 92, 35, 335),
    ("Recents", 7768, 81, 382), ("Favorites", 7769, 82, 383), ("Contacts", 7770, 83, 384),
    ("Messages", 7771, 84, 385), ("Settings", 7772, 85, 386), ("Apps", 7773, 86, 387),
]
_SETS = [
    ("Ring Out", ["EndCall"]),
    ("Connected", ["Hold", "EndCall", "Transfer", "Mobility"]),
    ("On Hold", ["Resume", "NewCall"]),
    ("On Hook", ["Redial", "NewCall", "CFwdALL", "PickUp", "DND", "Mobility"]),
    ("Off Hook", ["Redial", "EndCall", "CFwdALL", "PickUp", "GPickUp"]),
    ("Remote In Use", ["Resume", "NewCall"]),
    ("Ring In", ["Answer", "DND"]),
    ("Off Hook With Feature", ["Redial", "EndCall"]),
    ("Digits After First", ["&lt;&lt;", "EndCall"]),
    ("Connected Transfer", ["EndCall", "Transfer"]),
    ("Connected Conference", ["EndCall"]),
    ("Local Conferenced", ["Hold", "EndCall"]),
    ("Connected No Feature", ["EndCall"]),
]


# Nur in eigenen Bedienungsvorlagen wählbar (Kennungen aus der Datei der CME, softkey1_kpml.xml)
_SOFTKEYS_MEHR = [("Confrn", 13, 104, 313), ("Park", 14, 14, 314), ("iDivert", 80, 31, 331)]


def softkey_namen():
    """Alle Tasten, die eine Bedienungsvorlage benutzen darf"""
    return [k.replace("&lt;", "<") for k, *_ in _SOFTKEYS + _SOFTKEYS_MEHR]


def softkey_wahl(sk, cisco):
    """id der Bedienungsvorlage eines Telefons (cisco = sein Eintrag) oder "" (softkey_cme.xml): dem Telefon selbst
    zugeordnet, sonst aus seiner Telefonvorlage (cisco_templates.py), sonst der Standard. Ebenso für Leitungsvorlagen."""
    sk = sk or {}
    sets = sk.get("sets") or {}
    return next((t for t in ((sk.get("geraete") or {}).get(cisco["mac"]),
                             (sk.get("templates") or {}).get(cisco.get("template")), sk.get("standard")) if t in sets), "")


def tasten_wahl(umg, cisco):
    """Tasten der Leitungsvorlage eines Telefons (zugeordnet, sonst Standard) oder None"""
    return ((umg or {}).get("sets") or {}).get(softkey_wahl(umg, cisco))


def softkeys(sets=None):
    """softkey_cme.xml: Standardtasten ohne Aufschalten, Umleiten, Konferenz und Parken; mit `sets`
    ({Zustand: [keyID]}) die Datei einer Bedienungsvorlage (cisco_softkeys.py)."""
    if sets is None:
        return _softkeys(_SOFTKEYS, _SETS, 1)
    wahl = [(z, [escape(t) for t in sets.get(z, [])]) for z, _ in _SETS]
    text = _softkeys(_SOFTKEYS + _SOFTKEYS_MEHR, wahl, 0)
    return _softkeys(_SOFTKEYS + _SOFTKEYS_MEHR, wahl, zlib.crc32(text.encode("utf-8")))


def _softkeys(tasten_def, zustaende, stand):
    o = ["<softKeyCfg>", "<versionStamp>%d</versionStamp>" % stand, "<typeSoftKey>"]
    for k, tag, ev, hlp in tasten_def:
        o.append('<softKeyDef keyID="%s">\n<tag>%d</tag>\n<eventID>%d</eventID>\n<helpID>%d</helpID>\n</softKeyDef>'
                 % (k, tag, ev, hlp))
    o += ["</typeSoftKey>", "<softKeySets>"]
    for name, tasten in zustaende:
        o.append('<softKeySet id="%s">' % name)
        o += ['<softKey keyID="%s"></softKey>' % t for t in tasten]
        o.append("</softKeySet>")
    o += ["</softKeySets>", "</softKeyCfg>", ""]
    return "\n".join(o)


def typ(cisco):
    """Telefontyp eines Geräts (für die Firmware): der gewählte Typ der Reihe, sonst das Modell"""
    t = str(cisco.get("typ") or "")
    return t if t in REIHEN.get(cisco.get("modell"), ()) else cisco.get("modell")


def sprache(code, sprachen=None):
    """(Ordnername, langCode) der Menüsprache: installierte Sprachpakete {code: name}, eingebautes Englisch, sonst Deutsch"""
    namen = {SPRACHE_STANDARD: "German_Germany", **SPRACHE_EINGEBAUT, **(sprachen or {})}
    code = code if code in namen else SPRACHE_STANDARD
    return "SIP_" + namen[code], code


def _vorlage(modell):
    if modell not in MODELLE:
        raise ValueError("Modell unbekannt")
    if modell == "jabber":     # wie 88xx, Dateien und Seiten der Tischtelefone entfallen (Vorbild: Datei der CME für CSF)
        t = re.sub(r"<(lineMode|simplifiedNewCall|softKeyFile)>.*?</\1>\n", "", _vorlage("8845"))
        t = re.sub(r"<(dialTemplate|authenticationURL|directoryURL)>.*?</\1>", r"<\1></\1>", t)
        # Jabber verwirft die Datei, wenn loadInformation leer ist oder die CUCM-Felder für Zertifikate fehlen (capfAuthMode,
        # certHash, encrConfig, srstInfo). Letztere verlangt es nicht, wenn in servicesURL „CME“ steht.
        t = re.sub(r"<servicesURL>.*?</servicesURL>", "<servicesURL>http://{{HOST}}:6970/CMEserverForPhone/serviceurl</servicesURL>", t)
        t = t.replace("<loadInformation>{{LOAD}}</loadInformation>", "<loadInformation>CSF</loadInformation>")
        t = t.replace("<transportLayerProtocol>", "<deviceSecurityMode>1</deviceSecurityMode>\n<transportLayerProtocol>", 1)
        t = re.sub(r'<phoneService type="2" category="0">\n<name>Visual Voicemail</name>.*?</phoneService>\n', "", t, flags=re.S)
        return t.replace("</vendorConfig>", "<desktopClient>\n<ciscoSupportField>configurationfile=jabber-config.xml</ciscoSupportField>\n"
                                            "</desktopClient>\n</vendorConfig>", 1)
    if modell in ("7965", "8945", "9971", "webexboard"):   # wie 88xx, ohne deren eigene Optionen (Webex Board: RoomOS im CUCM-Modus)
        t = re.sub(r"<(lineMode|simplifiedNewCall)>.*?</\1>\n", "", _vorlage("8845"))
        if modell == "8945":        # so am Gerät geprüft; Video geht nur ohne RTCP (kamailio/rtcp_sperre.sh)
            t = t.replace("<ciscoCamera>0</ciscoCamera>", "<ciscoCamera>1</ciscoCamera>")
        if modell == "7965":        # ohne Video
            t = t.replace("<videoCapability>1</videoCapability>", "<videoCapability>0</videoCapability>")
        return t
    return (VORLAGEN / (modell + ".xml")).read_text(encoding="utf-8")


def zusatzleitungen(geraete):
    """Weitere Leitungen aller Cisco-Telefone: (Gerätename, {"nummer", "name"}). Die erste Leitung ist
    das Gerät selbst; jede weitere hat eine eigene Nummer und einen eigenen Namen, aber dasselbe Konto."""
    for name, g in sorted(geraete.items()):
        for l in ((g.get("cisco") or {}).get("leitungen") or [])[1:]:
            if l.get("name") and l.get("nummer"):
                yield name, l


def telefondatei(modell, geraet, leitungen, umgebung):
    """Telefondatei eines Geräts als Text.

    geraet = {"name", "password", "mac", "port"}; leitungen = [{"nummer", "anzeige"}], alle mit dem Konto
    des Geräts (das 8845 benutzt für alle Leitungen die Zugangsdaten der letzten);
    umgebung = {"host", "tz", "firmware", "sprache", "regeln"}: `firmware` ist hier der Name (str) der Firmware
    dieses Geräts oder None (dann bleibt loadInformation leer); `sprache` = (Ordnername, langCode) oder None
    (Deutsch); `template` = Regeln der Telefonvorlage, `regeln` = Anpassungen des Geräts (phonecfg-Regeln), in dieser
    Reihenfolge vor der Prüfsumme angewandt."""
    x = _vorlage(modell)
    a, b = x.index("<sipLines>") + len("<sipLines>"), x.index("</sipLines>")
    block = x[a:b].strip("\n")
    plan, tasten = tastenplan(umgebung.get("tasten"), len(leitungen), umgebung.get("kurzwahl"), modultasten(umgebung.get("cisco") or {}))
    leitungen = leitungen[:len(plan)]
    # Ein Durchgang je Teil: eingesetzte Werte werden nie erneut als Platzhalter gelesen (Name "{{KENNWORT}}")
    werte = {"HOST": umgebung["host"], "TRANSPORT": _TRANSPORT[modell], "CODEC": _CODEC[modell],
             "ZEITZONE": zeitzone(umgebung.get("tz")), "LOAD": umgebung.get("firmware") or "", "STAMP": _STAMP}
    # Kurzwahl- und BLF-Tasten stehen in der Datei nach allen Leitungen (line[n] der Anpassungen bleibt die n-te Leitung)
    zeilen_kw = [_einsetzen(TUER, {"INDEX": str(i), "HOST": umgebung["host"]}) if k["art"] == "tuer" else
                 _einsetzen(KURZWAHL if k["art"] == "kurzwahl" else BLF,
                            {"INDEX": str(i), "LABEL": k.get("label") or k["number"], "NUMMER": k["number"],
                             "MASKE": "1" if k["art"] == "blf_holen" else "0"}) for i, k in tasten]
    werte["LOCALE"], werte["LANGCODE"] = umgebung.get("sprache") or sprache(SPRACHE_STANDARD)
    # Stand des Sprachpakets: ohne ihn behalten die 88xx ihre alten Texte, auch nach dem Ausstecken (24.12.)
    stand = umgebung["sprachstand"](werte["LOCALE"]) if umgebung.get("sprachstand") and modell not in ("6901", "ata", "webexboard", "jabber") else ""
    zeilen = []
    for i, (taste, ln) in enumerate(zip(plan, leitungen), 1):
        zeilen.append(_einsetzen(block, {"TASTE": str(taste), "INDEX": str(i), "NAME": ln["nummer"], "LABEL": ln["nummer"],
                                         "ANZEIGE": ln.get("anzeige", ""),
                                         "AUTHNAME": geraet["name"], "KENNWORT": geraet["password"]}))
    kopf = _einsetzen(x[:a], werte)
    if umgebung.get("host2"):            # zweiter Server der Anlage (redundanz.py)
        m = re.search(r'<member priority="0">.*?</member>\n?', kopf, re.S)
        kopf = kopf[:m.end()] + m[0].replace('priority="0"', 'priority="1"').replace(
            f"<processNodeName>{umgebung['host']}<", f"<processNodeName>{umgebung['host2']}<") + kopf[m.end():]
    x = kopf + "\n" + "\n".join(zeilen + zeilen_kw) + "\n" + _einsetzen(x[b:], werte)
    if umgebung.get("toene"):            # Töne eines anderen Landes statt der eingebauten deutschen
        land, stand_t = umgebung["toene"]
        x = re.sub(r"<networkLocale>.*?</networkLocale>\n<networkLocaleInfo>.*?</networkLocaleInfo>",
                   "<networkLocale>%s</networkLocale>\n<networkLocaleInfo>\n<name>%s</name>\n<version>%s</version>\n</networkLocaleInfo>"
                   % (land, land, stand_t), x, count=1, flags=re.S)
    if stand:
        x = x.replace("</langCode>\n</userLocale>", "</langCode>\n<version>%s</version>\n</userLocale>" % stand, 1)
    if umgebung.get("sicher"):           # TLS und SRTP (telefon_tls.py); das Telefon holt vorher seine ITL-Datei
        x = re.sub(r"(<sipPort>\d+</sipPort>)", r"\1\n<securedSipPort>%d</securedSipPort>" % TLS_PORT, x)
        x = x.replace("<transportLayerProtocol>1</transportLayerProtocol>",
                      "<transportLayerProtocol>3</transportLayerProtocol>\n<deviceSecurityMode>3</deviceSecurityMode>", 1)
    if umgebung.get("vpn"):              # VPN-Client im Telefon (cisco_vpn.py)
        import cisco_vpn                 # erst hier: braucht Flask
        x = x.replace("<sipProfile>", cisco_vpn.abschnitt(umgebung["vpn"]) + "<sipProfile>", 1)
    if umgebung.get("verwalter") and modell not in ("ata", "jabber"):      # Kennwort der Verwaltereinstellungen, zentral für alle Telefone
        x = x.replace("<phonePassword></phonePassword>", "<phonePassword>%s</phonePassword>" % escape(umgebung["verwalter"]), 1)
    art, zahl = modul(umgebung.get("cisco") or {})
    if zahl:
        # Strom nicht per LLDP aushandeln: Antwortet der Switch nicht passend, bleibt das Modul dunkel ("power neg failed:
        # TIMEOUT", 8865 mit BEKEM, 22.12.). Der Port muss dafür PoE+ (802.3at) liefern
        x = x.replace("</vendorConfig>\n", "<powerNegotiation>0</powerNegotiation>\n</vendorConfig>\n<addOnModules>\n" + "".join(
            "<addOnModule idx=\"%d\">\n<deviceType>%s</deviceType>\n<deviceLine>%d</deviceLine>\n<loadInformation></loadInformation>\n</addOnModule>\n"
            % (i, art, MODULE[art][0]) for i in range(1, zahl + 1)) + "</addOnModules>\n", 1)
    if umgebung.get("softkeys"):         # eigene Bedienungsvorlage statt der Standardtasten
        x = x.replace("<softKeyFile>softkey_cme.xml<", "<softKeyFile>softkey_%s.xml<" % umgebung["softkeys"])
    teile = [t for t in (auf_leitungen(umgebung.get("template") or [], len(leitungen)),
                         umgebung.get("regeln")) if t]
    if teile:
        import phonecfg                  # erst hier: Flask und db nur, wenn es Anpassungen gibt
        x = x.replace(_STAMP, "0")
        for teil in teile:               # erst die Telefonvorlage, dann die Abweichungen des Geräts
            x, _ = phonecfg.patch(x, [r for r in teil if not ohne_stand(r)])
        x = x.replace("<versionStamp>0</versionStamp>", "<versionStamp>" + _STAMP + "</versionStamp>", 1)
    # Stand der Datei: ändert sich mit dem Inhalt
    return x.replace(_STAMP, str(zlib.crc32(x.replace(_STAMP, "{{STAMP}}").encode("utf-8"))))


TLS_PORT = int(os.environ.get("TEL_TLS_PORT", "5063") or 5063)   # Kamailio, nur Tischtelefone
TASTEN = 10                              # Leitungstasten am 8845 (fünf links, fünf rechts)
# Beistellmodule: Art (= deviceType der Telefondatei) -> (Tasten je Modul, {Telefontyp: höchstens so viele}). Ihre Tasten
# zählen nach denen des Telefons weiter, das erste Modul beginnt also bei 11.
MODULE = {"BEKEM": (36, {"8851": 2, "8861": 3, "8865": 3}), "CP-8800-Audio": (28, {"8851": 2, "8861": 3}),
          "CP-8800-Video": (28, {"8865": 3})}


def modul(cisco):
    """(Art, Anzahl) der Beistellmodule eines Telefons oder ("", 0); passt die Art nicht (mehr) zum Telefontyp, zählt sie nicht"""
    m = cisco.get("modul") or {}
    hoechstens = MODULE.get(m.get("art"), (0, {}))[1].get(typ(cisco), 0)
    n = min(int(m.get("anzahl") or 0), hoechstens)
    return (m["art"], n) if n > 0 else ("", 0)


def modultasten(cisco):
    """Nummern der Tasten auf den Beistellmodulen"""
    art, n = modul(cisco)
    return range(TASTEN + 1, TASTEN + 1 + (MODULE[art][0] * n if n else 0))


KURZWAHL = ("<line button=\"{{INDEX}}\">\n<featureID>2</featureID>\n<featureLabel>{{LABEL}}</featureLabel>\n"
            "<speedDialNumber>{{NUMMER}}</speedDialNumber>\n</line>")
BLF = ("<line button=\"{{INDEX}}\">\n<featureID>21</featureID>\n<featureLabel>{{LABEL}}</featureLabel>\n"
       "<featureOptionMask>{{MASKE}}</featureOptionMask>\n<speedDialNumber>{{NUMMER}}</speedDialNumber>\n"
       "<contact>{{NUMMER}}</contact>\n</line>")

TUER = ("<line button=\"{{INDEX}}\">\n<featureID>20</featureID>\n<featureLabel>Tür öffnen</featureLabel>\n"
        "<serviceURI>http://{{HOST}}:6970/ipphone/tuer/oeffnen</serviceURI>\n</line>")      # Dienst-Taste (plugins/tuer)


def freie_tasten(tasten):
    """{Taste: Art} der Tasten am Telefon, die BLF und Kurzwahlen aufnehmen: die in der Leitungsvorlage dafür vorgesehenen
    und alle hinter ihrer letzten Taste (Art "": bestimmt der Eintrag). „frei“ mitten in der Vorlage bleibt leer."""
    aus = {i: t["art"] for i, t in enumerate(tasten, 1) if t["art"] not in ("leitung", "leer", "tuer")}
    return {**aus, **dict.fromkeys(range(len(tasten) + 1, TASTEN + 1), "")}


def kurzwahl_verteilen(tasten, kurzwahl):
    """BLF und Kurzwahlen eines Telefons auf seine Tasten -> ({Taste: Eintrag}, [Einträge ohne Platz]).

    `platz` = die wievielte aufnehmende Taste (freie_tasten); so wandern die Einträge mit, wenn eine andere Leitungsvorlage
    mehr oder weniger Leitungen hat. `taste` ohne `platz` = feste Tastennummer (bis 25.12.). Einträge ohne beides füllen
    zuerst die Tasten ihrer Art, dann die hinter der Vorlage."""
    ziel = freie_tasten(tasten)
    folge, aus, offen = list(ziel), {}, []

    def setzen(i, k):
        art = k.get("art") or "kurzwahl"
        if ziel[i] and not (ziel[i] != "kurzwahl" and not re.fullmatch(r"[0-9]{1,5}", k["number"])):   # BLF nur auf interne Nummern
            art = ziel[i]
        aus[i] = {**k, "art": art}

    fest = [k for k in kurzwahl if k.get("platz") or k.get("taste")]
    for k in sorted(fest, key=lambda k: k.get("platz") or k["taste"]):
        p = k.get("platz")
        i = (folge[p - 1] if p <= len(folge) else None) if p else k["taste"]
        if i in ziel and i not in aus:
            setzen(i, k)
        else:
            offen.append(k)
    for k in (k for k in kurzwahl if not (k.get("platz") or k.get("taste"))):
        i = next((i for i in folge if i not in aus and ziel[i] == (k.get("art") or "kurzwahl")), None)
        if i is None:
            offen.append(k)
        else:
            setzen(i, k)
    rest = []
    for k in offen:
        i = next((i for i in folge if i not in aus and not ziel[i]), None)
        if i is None:
            rest.append(k)
        else:
            setzen(i, k)
    return aus, rest


def tastenplan(tasten, anzahl, kurzwahl, am_modul=()):
    """Belegung der Leitungstasten -> ([Taste der 1., 2. … Leitung], [(Taste, Eintrag)]).

    tasten = Leitungsvorlage (cisco_tasten.py) oder None: dann erst die Leitungen, danach die Kurzwahlen. Die n-te
    Leitungstaste bekommt die n-te Leitung des Telefons; hat es weniger, bleibt sie leer, hat es mehr, fehlen die
    übrigen am Gerät. BLF und Kurzwahlen verteilt kurzwahl_verteilen(). Tasten der Beistellmodule (am_modul = ihre Nummern)
    stehen nicht in der Leitungsvorlage, ihre Einträge tragen immer Tastennummer und Art; ohne Modul bleiben sie weg."""
    auf = sorted(((k["taste"], {**k, "art": k.get("art") or "kurzwahl"}) for k in kurzwahl or []
                  if (k.get("taste") or 0) in am_modul), key=lambda x: x[0])
    kurzwahl = am_telefon(kurzwahl)
    if not tasten:
        n = min(anzahl, TASTEN)
        return list(range(1, n + 1)), [(i, {**k, "art": k.get("art") or "kurzwahl"})
                                       for i, k in enumerate(kurzwahl[:TASTEN - n], n + 1)] + auf
    plan = [i for i, t in enumerate(tasten, 1) if t["art"] == "leitung"][:anzahl]
    tuer = [(i, {"art": "tuer"}) for i, t in enumerate(tasten, 1) if t["art"] == "tuer"]
    return plan, sorted([*kurzwahl_verteilen(tasten, kurzwahl)[0].items(), *tuer], key=lambda x: x[0]) + auf


def am_telefon(kurzwahl):
    """Einträge für die Tasten am Telefon selbst (nicht am Beistellmodul), in ihrer Reihenfolge"""
    return sorted((k for k in kurzwahl or [] if (k.get("taste") or 0) <= TASTEN),
                  key=lambda k: k.get("platz") or k.get("taste") or 0)


LEITUNG_1 = "device/sipProfile[1]/sipLines[1]/line[1]"


def auf_leitungen(regeln, anzahl):
    """Regeln einer Telefonvorlage beschreiben die erste Leitung und gelten für alle Leitungen des Telefons"""
    aus = []
    for r in regeln:
        aus.append(r)
        if str(r.get("path", "")).startswith(LEITUNG_1 + "/"):
            aus += [{**r, "path": LEITUNG_1[:-2] + f"{i}]" + r["path"][len(LEITUNG_1):]}
                    for i in range(2, anzahl + 1)]
    return aus


def ohne_stand(regel):
    """Regeln auf versionStamp gelten nie: die Prüfsumme setzt der Erzeuger"""
    return str(regel.get("path", "")).rstrip("]").split("/")[-1].split("[")[0] == "versionStamp"


_STAMP = "\0STAMP\0"        # Platzhalter bis zur Prüfsumme; NUL entfernt _einsetzen aus allen Werten
_PLATZ = re.compile(r"\{\{([A-Z]+)\}\}")


def _einsetzen(text, werte):
    """Platzhalter {{X}} in einem Durchgang ersetzen (escaped; _STAMP roh); unbekannte bleiben stehen."""
    def ersetzen(m):
        k = m.group(1)
        if k not in werte:
            return m.group(0)
        return werte[k] if werte[k] is _STAMP else escape(str(werte[k]).replace("\0", ""))
    return _PLATZ.sub(ersetzen, text)


def _atomar(pfad, text, modus):
    pfad.parent.mkdir(parents=True, exist_ok=True)
    tmp = pfad.with_name(pfad.name + ".tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, modus)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(text if isinstance(text, bytes) else text.encode("utf-8"))
        os.chmod(str(tmp), modus)
        os.replace(str(tmp), str(pfad))
    finally:
        if tmp.exists():
            tmp.unlink()


def dateien(geraete, anzeige, umgebung):
    """Telefondateien aller Cisco-Geräte: Liste von dict(datei, geraet, modell, typ, nummern, text).

    umgebung wie bei schreiben(), dazu `templates` {id: {"name", "modell", "regeln", "firmware", "typen",
    "sprache"}} (siehe cisco_templates.umgebung); `regeln` ist dort {datei: [Regeln]}. Mit umgebung["regeln"] = None entsteht die
    Fassung ohne Anpassungen (für den Editor)."""
    firm = umgebung.get("firmware") or {}
    regeln = umgebung.get("regeln") or {}
    aus = []
    for name, g in sorted(geraete.items()):
        c = g.get("cisco")
        if not c:
            continue
        modell = c["modell"]
        leit = [{"nummer": str(l["nummer"]), "anzeige": anzeige(str(l["nummer"]))}
                for l in (c.get("leitungen") or [{"nummer": g["number"]}])]
        datei = dateiname(modell, c["mac"], c.get("port") or 1)
        t = (umgebung.get("templates") or {}).get(c.get("template")) or {}
        if t.get("modell") != modell:
            t = {}
        eigene = t.get("firmware") if typ(c) in (t.get("typen") or ()) else None
        sicher = bool(c.get("sicher") and modell == "8845" and umgebung.get("itl"))
        vpn = umgebung.get("vpn") if modell == "8845" and c["mac"] in (umgebung.get("vpn") or {}).get("macs", ()) else None
        # Über das VPN ist nur ein Server erreichbar (mit gemeinsamer Adresse immer der aktive), und der DNS im Homeoffice kennt seinen Namen nicht
        nur_ip = (sicher or vpn) and umgebung.get("ip")
        text = telefondatei(modell, {"name": name, "password": g["password"], "mac": c["mac"],
                                     "port": c.get("port") or 1}, leit,
                            # Verschlüsselt: Die Vertrauensliste (ITL) ist am Telefon nur mit der IP-Adresse geprüft
                            {"host": vpn["server"] if vpn and vpn.get("server") else umgebung["ip"][0] if nur_ip else umgebung["host"], "vpn": vpn,
                             "host2": "" if vpn else umgebung["ip"][1] if sicher and len(umgebung.get("ip") or []) > 1 else umgebung.get("host2"), "tz": umgebung.get("tz"),
                             "cisco": c, "firmware": eigene or firm.get(typ(c)),
                             "sprache": t.get("sprache") or umgebung.get("sprache"), "sprachstand": umgebung.get("sprachstand"), "toene": umgebung.get("toene"),
                             "kurzwahl": (umgebung.get("kurzwahl") or {}).get(c["mac"]) if modell == "8845" else None,
                             "softkeys": softkey_wahl(umgebung.get("softkeys"), c) if modell == "8845" else "",
                             "tasten": tasten_wahl(umgebung.get("tasten"), c) if modell == "8845" else None,
                             "verwalter": umgebung.get("verwalter"), "sicher": sicher, "template": t.get("regeln"), "regeln": regeln.get(datei)})
        aus.append({"datei": datei, "geraet": name, "modell": modell, "typ": typ(c),
                    "mac": c["mac"], "sicher": sicher, "template": t.get("name", ""), "nummern": [l["nummer"] for l in leit], "text": text})
    return aus


def schreiben(ordner, geraete, anzeige, umgebung, intern=()):
    """Schreibt alle Telefondateien plus dialplan.xml, softkey_cme.xml und SIP_Germany/g3-tones.xml.

    geraete = Dokument telrise-phoneapp-mobile ({name: {"number", "password", "cisco": {...}}}, nur
    Einträge mit `cisco` zählen); anzeige(nummer) -> Name des Anschlusses;
    umgebung = {"host", "tz", "firmware": {telefontyp: Name oder None}, "sprache": (Ordner, langCode) oder None,
    "regeln": {datei: [Regeln]}}; intern = alle internen Nummern der Anlage
    (Anschlüsse, Gruppen, Menüs, Konferenzräume) für den Wählplan, zusätzlich zu den Leitungen der Geräte.
    Löscht SEP*/ATA*.cnf.xml ohne Gerät; fremde Dateien bleiben. Gibt die geschriebenen Namen zurück."""
    ordner = Path(ordner)
    fertig, nummern = set(), []
    for d in dateien(geraete, anzeige, umgebung):
        nummern += d["nummern"]
        if d["sicher"]:                  # nur für dieses Telefon: mit einer ITLFile.tlv bekämen alle eine Vertrauensliste
            itl = "ITLSEP%s.tlv" % d["mac"]
            _atomar(ordner / itl, umgebung["itl"](), 0o644)
            fertig.add(itl)
        _atomar(ordner / d["datei"], d["text"], 0o640)
        fertig.add(d["datei"])
    if any((g.get("cisco") or {}).get("modell") == "jabber" for g in geraete.values()):
        import jabber                    # erst hier: braucht Flask
        for datei, text in jabber.dateien(umgebung.get("jabber_voicemail", ""), umgebung.get("jabber_chat", ""), bool(umgebung.get("jabber_kalender"))).items():
            _atomar(ordner / datei, text, 0o644)
    _atomar(ordner / "dialplan.xml", dialplan(nummern + [str(n) for n in intern], umgebung.get("amt", False)), 0o644)
    _atomar(ordner / "softkey_cme.xml", softkeys(), 0o644)
    eigene = {"softkey_%s.xml" % i: s for i, s in ((umgebung.get("softkeys") or {}).get("sets") or {}).items()}
    for datei, sets in eigene.items():
        _atomar(ordner / datei, softkeys(sets), 0o644)
    fertig |= set(eigene)
    _atomar(ordner / "SIP_Germany" / "g3-tones.xml", TOENE.read_bytes(), 0o644)
    fertig |= {"dialplan.xml", "softkey_cme.xml", "SIP_Germany/g3-tones.xml"}
    for p in ordner.iterdir():
        if p.is_file() and p.name.endswith(".cnf.xml") and p.name.startswith(("SEP", "ATA", "CSF")) \
                and p.name not in fertig:
            p.unlink()
        elif re.fullmatch(r"softkey_[0-9a-f]{8}\.xml", p.name) and p.name not in fertig:
            p.unlink()                   # gelöschte Bedienungsvorlage
        elif re.fullmatch(r"ITLSEP[0-9A-F]{12}\.tlv", p.name) and p.name not in fertig:
            p.unlink()                   # Verschlüsselung ausgeschaltet oder Telefon gelöscht
    return fertig
