"""Wählplan für Asterisk aus den Daten von telrise (waehlplan.py)"""
import dataclasses, os, re, sys
from pathlib import Path
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from waehlplan import Daten, aktion_anlage, confbridge, e164, erzeugt, extensions, leitungen_ohne_anmeldung, mailboxes, pjsip, ueber_kamailio


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


def daten(namen=("Thomas", "Küche")):
    return Daten(standorte=[{"id": 1, "name": "Zentrale", "vorwahl": "3027", "notruf_leitung": None}],
                 anschluesse=[{"nummer": "21", "name": namen[0], "standort": 1, "abgehend": None},
                              {"nummer": "22", "name": namen[1], "standort": 1, "abgehend": None}],
                 gruppen=[{"nummer": "30", "name": "Alle", "mitglieder": ["21", "22"], "sekunden": 25}],
                 rufnummern=[], leitungen=[])


def kontexte(text):
    out, name = {}, ""
    for z in text.splitlines():
        if m := re.match(r"\[([\w-]+)\]$", z):
            name = m.group(1)
            assert name not in out, "Kontext doppelt"
            out[name] = []
        elif z and not z.startswith(";"):
            out[name].append(z)
    return out


k = kontexte(extensions(daten()))
nummern = [m.group(1) for z in k["von-geraet"] if (m := re.match(r"exten => ([^,]+),1,", z))]
check(sorted(nummern) == sorted(["21", "22", "30", "000021", "000022", "000030", "**21", "**22", "*8", "*3", "uebernehmen", "adresse", "110", "112", "*98", "_*98X!", "*43", "*21", "#21#", "*61", "#61#", "*67", "#67#", "service-uri-cfwdall", "service-uri-cfwdall-*98", "_service-uri-cfwdall-.", "_*21*!", "_*61*!", "_*67*!", "_+X.", "_0X.", "_[1-9]XXXX!", "_11X"]), f"je Nummer ein Eintrag: {nummern}")
t = "\n".join(k["von-geraet"])
check("Dial(PJSIP/21@kamailio,60," in t, "Anschluss klingelt an allen Geräten über Kamailio")
check("Dial(PJSIP/21@kamailio&PJSIP/22@kamailio,25," in t, "Gruppe klingelt gemeinsam, eigene Dauer")
for z in k["von-geraet"]:
    if re.match(r"exten => (21|22|30),1,", z):
        check(z.endswith("Gosub(anrufer,s,1)"), "zuerst wird der Anrufer geprüft: " + z)
check("exten => **21,1,Gosub(anrufer,s,1)" in k["von-geraet"] and " same => n,Pickup(21@PICKUPMARK)" in k["von-geraet"], "**<Nummer> holt einen Anschluss heran")
check("**30" not in t, "keine Gruppe zum Heranholen")
for ctx, zeilen_ in k.items():
    if ctx != "von-geraet":
        check(not any("**" in z or "Pickup" in z for z in zeilen_), f"[{ctx}] erreicht **<n> nicht")
check(" same => n,UserEvent(AnlageNr,Nummer: 21)" in k["anschluss"], "Anschluss meldet seine Nummer")
a = k["anschluss"]
check("exten => _X!,1,Hangup(21)" in a, "unbekannter Anrufer wird abgelehnt")
check(any("CALLERID(name)=Küche" in z for z in a), "Anzeigename aus dem Anschluss")

# Namen können keine Zeilen und keine Ausdrücke einschleusen
gut = extensions(daten())
for boese in ("A\nexten => 99,1,System(x)", "A\r\n[neu]", "A;B", "A,B)", "A${SHELL(x)}", "A$[1+1]", 'A"B', "A\\", "#include x"):
    x = extensions(daten((boese, "Küche")))
    check(len(x.splitlines()) == len(gut.splitlines()), f"keine zusätzliche Zeile: {boese!r}")
    z = next(z for z in x.splitlines() if "CALLERID(name)=" in z)
    wert = z.split("CALLERID(name)=", 1)[1]
    check(wert.endswith(")") and not re.search(r"[$;,\[\]{}()\"\\#]", wert[:-1]), f"nur Text: {wert}")

check(kontexte(extensions(Daten([], [], [], [], []))).keys() >= {"von-geraet", "anschluss"}, "leere Anlage: Kontexte da")

# Kurznummern gibt es nicht mehr (Rufnummer am Anschluss): eine alte Spalte kurz erzeugt keine Zeile
kk = Daten(**{**daten().__dict__, "rufnummern": [{"e164": "+4930274191286", "leitung": 1, "ziel": "21", "kurz": "286"}]})
check("exten => 286," not in extensions(kk) and "Goto(eigene,+4930274191286" not in extensions(kk), "keine Kurznummer-Zeilen")

# --- Postfächer ---
def mit(*postfaecher, namen=("Thomas", "Küche")):
    d = daten(namen)
    return Daten(d.standorte, d.anschluesse, d.gruppen, [], [], [{"eingeschaltet": 1, "sekunden": 25, "email": "", **p} for p in postfaecher])


zeilen = lambda d: [z for z in mailboxes(d).splitlines() if not z.startswith(";")]
check(zeilen(daten()) == [], "ohne Postfach keine Zeile")
check(zeilen(mit({"nummer": "21", "pin": "0471", "email": "a@example.org"}, namen=('Müller, Büro; "Süd"|x', "Küche")))
      == ["21 => 0471,Müller Büro Süd x,a@example.org,,attach=yes|delete=no"], "Zeile mit E-Mail, Name ohne Trennzeichen")
check(zeilen(mit({"nummer": "30", "pin": "12345"})) == ["30 => 12345,Alle,"], "Gruppe ohne E-Mail")
check(zeilen(mit({"nummer": "21", "pin": "0471", "eingeschaltet": 0})) == [], "abgeschaltet: keine Zeile")


def schritte(d, nr):
    z = kontexte(extensions(d))["von-geraet"]
    i = z.index(f"exten => {nr},1,Gosub(anrufer,s,1)")
    return [x for x in z[i + 1:next((j for j in range(i + 1, len(z)) if z[j].startswith("exten")), len(z))]]


d = mit({"nummer": "21", "pin": "0471"}, {"nummer": "22", "pin": "0471", "eingeschaltet": 0}, {"nummer": "30", "pin": "1", "sekunden": 99})
check("Dial(PJSIP/21@kamailio,25," in schritte(d, "21")[0]
      and schritte(d, "21")[1:] == [" same => n,Set(POSTFACH=21)", " same => n,Goto(aufsprechen,s,1)"], "Anschluss: nach 25 s ins Postfach")
check("Dial(PJSIP/22@kamailio,60," in schritte(d, "22")[0] and schritte(d, "22")[1:] == [" same => n,Hangup()"], "ohne Postfach wie bisher")
check("Dial(PJSIP/21@kamailio&PJSIP/22@kamailio,25," in schritte(d, "30")[0]
      and schritte(d, "30")[1:] == [" same => n,Set(POSTFACH=30)", " same => n,Goto(aufsprechen,s,1)"], "Gruppe: eigene Klingelzeit, eigenes Postfach")
check(kontexte(extensions(d))["postfach"] == ["exten => 21,1,Return()", "exten => 30,1,Return()"], "eingeschaltete Postfächer")
check(kontexte(extensions(daten()))["postfach"] == [], "keine Postfächer")

# --- Rufnummern ---
for gewaehlt, vorwahl, erwartet in (
        ("+4930123", "3027", "+4930123"), ("004930123", "3027", "+4930123"), ("030123", "3027", "+4930123"),
        ("98765", "3027", "+49302798765"), ("0033123", "3027", "+33123"), ("98765", "", ""), ("+490123456", "3027", ""),
        ("+4911899", "3027", ""), ("01189999", "3027", ""), ("+0123456", "", ""), ("", "3027", ""), ("12a", "3027", "")):
    check(e164(gewaehlt, vorwahl) == erwartet, f"e164({gewaehlt!r}, {vorwahl!r}) = {e164(gewaehlt, vorwahl)!r}")

# --- Leitungen im Wählplan ---
def anlage(notruf=None):
    d = daten()
    d.standorte[0]["notruf_leitung"] = notruf
    d.standorte.append({"id": 2, "name": "Lager", "vorwahl": "", "notruf_leitung": None})
    d.anschluesse[0]["abgehend"] = "+4930271111"
    l = dict(format="e164", gerufen="to", ausland=0, minuten=120, gleichzeitig=2)
    d.leitungen.extend([{**l, "id": 1, "standort": 2}, {**l, "id": 2, "standort": 1, "format": "national", "gerufen": "fest"},
                        {**l, "id": 3, "standort": 1, "format": "ohneplus", "gerufen": "ruri", "ausland": 1}])
    d.rufnummern.extend([{"e164": "+4930271111", "leitung": 1, "ziel": "21"}, {"e164": "+4930272222", "leitung": 2, "ziel": "30"}])
    return kontexte(extensions(d))


k = anlage()
check("exten => 112,1,Goto(notruf,112,1)" in k["von-geraet"] and "exten => 110,1,Goto(notruf,110,1)" in k["von-geraet"],
      "110 und 112 sind feste Einträge")
def abgehend(k, nr):
    i = k["abgehend"].index(next(z for z in k["abgehend"] if z.startswith(f"exten => {nr},1,")))
    return k["abgehend"][i:i + 5]
check(any("ABGEHEND=+4930271111" in z for z in abgehend(k, "21")) and any("LEITUNG=1" in z for z in abgehend(k, "21")), "21 ruft über Leitung 1 an")
check(not any("ABGEHEND" in z for z in abgehend(k, "22")[:4]), "22 hat keine abgehende Nummer")
reihe = lambda k, nr: next(z for z in abgehend(k, nr) if "NOTRUF=" in z).split("NOTRUF=")[1].rstrip(")")
check((reihe(k, "21"), reihe(k, "22")) == ("1-2-3-", "2-3-1-"), f"Notruf ohne Notrufleitung: eigene, Standort, übrige {reihe(k, '21')} {reihe(k, '22')}")
k = anlage(3)
check((reihe(k, "21"), reihe(k, "22")) == ("3-1-2-", "3-2-1-"), "Notrufleitung des Standorts zuerst")
check({"von-leitung-1", "von-leitung-2", "von-leitung-3"} <= k.keys(), "je Leitung ein Kontext für Anrufe von draußen")
check("exten => +4930271111,1,Goto(von-geraet,21,klingeln)" in k["eigene"] and "exten => +4930272222,1,Goto(von-geraet,30,klingeln)" in k["eigene"],
      "eigene Nummern klingeln intern, ohne den Anrufer als Gerät zu prüfen")
check(any("GERUFEN=+4930272222" in z for z in k["von-leitung-2"]), "fest: die einzige Nummer der Leitung")
fest = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "../asterisk/etc-anlage/extensions.conf")).read()
n = fest.split("[notruf]")[1].split("\n[")[0]
check(not any(w in n for w in ("L_MINUTEN", "GROUP", "L_AUSLAND", "REST", "amt-kanal")), "Notruf ohne Prüfung von Minuten, Anzahl und Ausland")

# --- Leitungen (pjsip_anlage.conf) ---
def leitung(id, **w):
    return {"id": id, "name": f"L{id}", "art": "provider", "standort": 1, "host": f"sip{id}.example.net", "port": 5060,
            "transport": "udp", "benutzer": f"konto{id}", "kennwort": "geheim", "anmelden": 1, "format": "e164",
            "gerufen": "to", "absender": "pai", "ausland": 0, "minuten": 120, "gleichzeitig": 2, **w}


def abschnitte(text):
    """{(Name, type): {Schlüssel: Wert}}, gelesen wie Asterisk: ; beginnt einen Kommentar, \\; nicht"""
    out, name, d = {}, "", {}
    for z in text.splitlines():
        z = re.sub(r"(?<!\\);.*", "", z).replace("\\;", ";").strip()
        if m := re.match(r"\[([\w-]+)\]$", z):
            name, d = m.group(1), {}
        elif z:
            k, v = z.split("=", 1)
            d[k.strip()] = v.strip()
            if k.strip() == "type":
                assert (name, d["type"]) not in out, "Abschnitt doppelt"
                out[(name, d["type"])] = d
    return out


def mit(*leitungen):
    return abschnitte(pjsip(Daten([], [], [], [], list(leitungen)), "192.168.10.110"))


x = mit(leitung(1), leitung(2, art="fritzbox", transport="tcp", absender="konto", gerufen="fest"),
        leitung(3, art="sip", transport="tls", port=5061, absender="from"),
        leitung(4, art="trunk", anmelden=0, benutzer="", kennwort=None, host="10.0.0.5", gerufen="ruri", absender="from"))
check({n for n, t in x if t == "registration"} == {"leitung-1", "leitung-2", "leitung-3"}, "Anmeldung nur, wo verlangt")
check(__import__("waehlplan").pausen({"art": "trunk"}) == (10, 30) and __import__("waehlplan").pausen({"art": "sip"}) == (30, 300), "Pausen je Art")
for i in (1, 2, 3):
    r = x[(f"leitung-{i}", "registration")]
    check(r["line"] == "yes" and r["endpoint"] == r["outbound_auth"] == f"leitung-{i}", f"Anmeldung {i} gehört zu ihrer Leitung")
    pause, ohne = (30, 10) if i == 2 else (300, 30)        # 2 = Fritz!Box im eigenen Netz
    check(int(r["fatal_retry_interval"]) == int(r["forbidden_retry_interval"]) == pause and int(r["retry_interval"]) == ohne
          and r["auth_rejection_permanent"] == "yes" and int(r["max_retries"]) > 1000, f"gibt nach Ablehnung nicht auf, Pause {pause} s")
    check(r["max_random_initial_delay"] == "1", "meldet sich nach Start und Änderung sofort an")
for i in range(1, 5):
    e = x[(f"leitung-{i}", "endpoint")]
    check(e["context"] == f"von-leitung-{i}" and e["trust_id_inbound"] == "yes" and e["direct_media"] == "no" and e["send_connected_line"] == "no"
          and e["allow_transfer"] == "no", f"Endpunkt {i}")
check([x[(f"leitung-{i}", "endpoint")].get("media_encryption") for i in range(1, 5)] == [None, None, "sdes", None], "SRTP nur mit TLS")
check([x[(f"leitung-{i}", "endpoint")]["transport"] for i in range(1, 5)]
      == ["transport-leitung", "transport-leitung", "transport-tls", "transport-leitung"], "Transport")
check(x[("transport-tls", "transport")]["external_media_address"] == x[("transport-tls", "transport")]["external_signaling_address"]
      == "192.168.10.110", "transport-tls")
check(x[("transport-tls", "transport")]["verify_server"] == "yes", "TLS prüft das Zertifikat")
check(("transport-tcp", "transport") not in x, "TCP geht über Kamailio: kein transport-tcp")
# Leitungen über Kamailio (Task 6b): Asterisk nur im Docker-Netz, Contact/Via HOST_IP:5080 (Kamailio), SDP HOST_IP
tl = x[("transport-leitung", "transport")]
check(tl["protocol"] == "udp" and tl["bind"] == "0.0.0.0:5082" and "local_net" not in tl, "transport-leitung: UDP 5082, ohne local_net")
check(tl["external_signaling_address"] == tl["external_media_address"] == "192.168.10.110" and tl["external_signaling_port"] == "5080",
      "transport-leitung: Signalisierung HOST_IP:5080, Medien HOST_IP")
tm = abschnitte(pjsip(Daten([], [], [], [], [leitung(1)]), "192.168.10.110", "172.30.88.10"))[("transport-leitung", "transport")]
check(tm["external_media_address"] == "172.30.88.10" and tm["external_signaling_address"] == "192.168.10.110", "Medienadresse eigens (Testanlage)")
check({n for n, t in mit(leitung(1)) if t == "transport"} == {"transport-leitung", "transport-tls"},
      "nur UDP: transport-leitung und (immer) transport-tls")
for i, tp in ((1, ""), (2, "\\;telrise-tp=tcp"), (4, "")):
    e, roh1 = x[(f"leitung-{i}", "endpoint")], pjsip(Daten([], [], [], [], [leitung(1), leitung(2, transport="tcp"),
                                                                        leitung(4, art="trunk", anmelden=0, benutzer="", kennwort=None, host="10.0.0.5")]), "192.168.10.110")
    check(e["outbound_proxy"] == f"sip:192.168.10.110:5064;lr;telrise-ln={i}" + tp.replace("\\;", ";") and "telrise-st" not in e["outbound_proxy"],
          f"Leitung {i} über Kamailio (telrise-ln, ohne telrise-st)")
    check(e["deny"] == "0.0.0.0/0.0.0.0" and e["permit"] == "192.168.10.110/255.255.255.255", f"Leitung {i}: nur Kamailio (HOST_IP)")
    check(f"outbound_proxy = sip:192.168.10.110:5064\\;lr\\;telrise-ln={i}{tp}\n" in roh1, f"Leitung {i}: Route mit \\; maskiert")
for i in (1, 2):
    check(x[(f"leitung-{i}", "registration")]["outbound_proxy"] == x[(f"leitung-{i}", "endpoint")]["outbound_proxy"]
          and x[(f"leitung-{i}", "registration")]["transport"] == "transport-leitung", f"Anmeldung {i} über Kamailio")
    # Anfragen ohne line von der Adresse der Anmeldung: Kamailio nennt die Leitung in der Kopfzeile (wie vor 6b an der IP)
    check(x[(f"leitung-{i}", "identify")] == {"type": "identify", "endpoint": f"leitung-{i}",
                                              "match_header": f"X-Telrise-Amt-Leitung: {i}"}, f"Leitung {i}: Kopfzeile")
check(x[("leitung-2", "registration")]["server_uri"] == "sip:sip2.example.net:5060;transport=tcp"
      and x[("leitung-2", "aor")]["contact"] == "sip:sip2.example.net:5060;transport=tcp", "TCP: server_uri und Contact mit transport=tcp")
i4 = x[("leitung-4", "identify")]
check(i4 == {"type": "identify", "endpoint": "leitung-4", "match_header": "X-Telrise-Amt-Leitung: 4"}, f"ohne Anmeldung an der Kopfzeile erkannt: {i4}")
check("deny" not in x[("leitung-3", "endpoint")] and "outbound_proxy" not in x[("leitung-3", "endpoint")], "TLS direkt")
vorher = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "daten/pjsip-tls-vorher.conf")).read()
check(pjsip(Daten([], [], [], [], [leitung(3, art="sip", transport="tls", port=5061, absender="from")]), "192.168.10.110") == vorher,
      "TLS-Leitung Zeichen für Zeichen wie vorher")
tls_ohne = leitung(5, transport="tls", port=5061, anmelden=0, benutzer="", kennwort=None)
check(not erzeugt(Daten([], [], [], [], [tls_ohne]), tls_ohne) and "leitung-5" not in pjsip(Daten([], [], [], [], [tls_ohne]), "192.168.10.110"),
      "TLS ohne Anmeldung: nicht erzeugt")
check([ueber_kamailio(Daten([], [], [], [], []), l) for l in (leitung(1), leitung(2, transport="tcp"), leitung(3, transport="tls"))]
      == [True, True, False], "ueber_kamailio: UDP/TCP ja, TLS nein")
# Adressen der Leitungen ohne Anmeldung (Datei leitungen für Kamailio)
gefragt = []
def aufloesen(host):
    gefragt.append(host)
    return {"tk.example.net": ["10.0.0.7", "10.0.0.8", "10.0.0.7"]}[host]
lo = [leitung(1), leitung(4, anmelden=0, host="10.0.0.5"), leitung(6, anmelden=0, host="tk.example.net"),
      leitung(7, anmelden=0, transport="tls", host="tls.example.net"), leitung(8, anmelden=0, transport="tcp", host="10.0.0.9")]
check(leitungen_ohne_anmeldung(Daten([], [], [], [], lo), aufloesen) == [("10.0.0.5", 4), ("10.0.0.7", 6), ("10.0.0.8", 6), ("10.0.0.9", 8)],
      "Leitungen ohne Anmeldung: IP direkt, Namen aufgelöst, ohne TLS")
check(gefragt == ["tk.example.net"], f"IP-Literale nicht aufgelöst: {gefragt}")
# TLS immer, auch ohne Leitung (Resolver von Asterisk kennt nur Transporte vom Start, 777cbef); kein transport-tcp
leer = abschnitte(pjsip(Daten([], [], [], [], []), "192.168.10.110"))
check({n for n, t in leer if t == "transport"} == {"transport-tls"},
      "ohne Leitung nur TLS (TCP geht über Kamailio, transport-leitung nur mit Leitung über Kamailio)")
check(leer[("transport-tls", "transport")] == x[("transport-tls", "transport")], "TLS-Transport unabhängig von den Leitungen")
check(x[("leitung-3", "aor")]["contact"] == "sip:sip3.example.net:5061;transport=tls", "Contact mit Transport")
check(x[("leitung-1", "registration")]["client_uri"] == "sip:konto1@sip1.example.net", "Anmeldename")
e = [x[(f"leitung-{i}", "endpoint")] for i in range(1, 5)]
check((e[0]["from_user"], e[0]["send_pai"]) == ("konto1", "yes"), "Absender pai: Konto im From, Nummer im PAI")
check(e[1]["from_user"] == "konto2" and "send_pai" not in e[1], "Absender konto")
check("from_user" not in e[2] and "send_pai" not in e[2], "Absender from: Nummer im From")
check(("leitung-4", "auth") not in x and "outbound_auth" not in e[3], "feste IP ohne Kennwort")
check("qualify_frequency" in x[("leitung-4", "aor")] and "qualify_frequency" not in x[("leitung-1", "aor")],
      "nur ohne Anmeldung fragt Asterisk nach, ob die Gegenstelle da ist")
for pw in ("a;b", ";--x", ">abc", "a\\", "#x", "a=b", "${X}", "ab\\;c", "[x]", "Käse"):
    t = pjsip(Daten([], [], [], [], [leitung(1, kennwort=pw)]), "192.168.10.110")
    check(f"password = {pw.replace(';', chr(92) + ';')}\n" in t, f"Kennwort maskiert: {pw!r}")
check(mit(leitung(1, benutzer="a@b;c"))[("leitung-1", "registration")]["client_uri"] == "sip:a%40b%3Bc@sip1.example.net", "Benutzer in der Adresse kodiert")
gut = len(pjsip(Daten([], [], [], [], [leitung(1)]), "192.168.10.110").splitlines())
check(len(pjsip(Daten([], [], [], [], [leitung(1, name="A\n[neu]")]), "192.168.10.110").splitlines()) == gut, "Name schleust keine Zeile ein")

# --- Leitungen an einem Standort mit Proxy ---
ORTE = [{"id": 1, "name": "Zentrale", "vorwahl": "3027", "notruf_leitung": None, "proxy": 0},
        {"id": 2, "name": "Lager", "vorwahl": "", "notruf_leitung": 4, "proxy": 1}]
HOST = "172.30.78.20"
pr = [leitung(1), leitung(2, standort=2, art="fritzbox", transport="tcp", gerufen="fest", absender="konto"),
      leitung(3, standort=2, transport="tls", port=5061), leitung(4, standort=2, anmelden=0, benutzer="", kennwort=None)]
roh = pjsip(Daten(ORTE, [], [], [], list(pr)), HOST)
x = abschnitte(roh)
erwartet = f"sip:{HOST}:5064;lr;telrise-st=2;telrise-ln=2"
check(f"outbound_proxy = sip:{HOST}:5064\\;lr\\;telrise-st=2\\;telrise-ln=2\n" in roh, "Proxy-Adresse mit \\; maskiert")
check(x[("leitung-2", "endpoint")]["outbound_proxy"] == x[("leitung-2", "registration")]["outbound_proxy"] == erwartet,
      "Endpunkt und Anmeldung der Leitung am Proxy gehen über Kamailio")
check(x[("leitung-2", "endpoint")]["transport"] == x[("leitung-2", "registration")]["transport"] == "transport-udp",
      "TCP-Leitung am Proxy: Weg zu Kamailio über UDP")
check(x[("leitung-2", "registration")]["server_uri"].endswith(";transport=tcp") and x[("leitung-2", "aor")]["contact"].endswith(";transport=tcp"),
      "…ins LAN bleibt TCP")
check(not any(e.get("transport") == "transport-tls" for (_, t), e in x.items() if t in ("endpoint", "registration")),
      "Leitungen am Proxy nutzen den TLS-Transport nicht (alles über transport-udp zu Kamailio)")
check(("leitung-2", "identify") not in x, "am Proxy keine Erkennung an der Adresse")
check(x[("leitung-2", "registration")]["line"] == "yes", "am Proxy Zuordnung über line")
check(not any(n in ("leitung-3", "leitung-4") for n, _ in x), "TLS und ohne Anmeldung am Proxy: nicht erzeugt")
check(x[("leitung-1", "endpoint")]["outbound_proxy"] == f"sip:{HOST}:5064;lr;telrise-ln=1"
      and x[("leitung-1", "identify")].get("match_header") == "X-Telrise-Amt-Leitung: 1",
      "Standort ohne Proxy: über Kamailio, ohne telrise-st")
check(x[("leitung-2", "endpoint")].get("deny") == "0.0.0.0/0.0.0.0" and x[("leitung-2", "endpoint")].get("permit") == f"{HOST}/255.255.255.255",
      "Leitung am Proxy: nur Kamailio (HOST_IP) darf zum Endpunkt")
check(x[("leitung-1", "endpoint")]["permit"] == f"{HOST}/255.255.255.255", "Leitung ohne Proxy: ebenfalls nur Kamailio")
check(("transport-leitung", "transport") in x, "Leitung über Kamailio neben Leitungen am Proxy: transport-leitung")
ohne = [{**o, "proxy": 0} for o in ORTE]
nur_eine = [leitung(1), leitung(2, standort=2)]
check(pjsip(Daten(ohne, [], [], [], nur_eine), HOST) == pjsip(Daten([], [], [], [], nur_eine), HOST),
      "Standorte ohne Proxy: Ausgabe wie vorher")
check(pjsip(Daten([{k: v for k, v in o.items() if k != "proxy"} for o in ORTE], [], [], [], nur_eine), HOST)
      == pjsip(Daten(ohne, [], [], [], nur_eine), HOST), "ohne Spalte proxy wie proxy=0")
# Wählplan: nicht erzeugte Leitungen sind weder Notruf- noch Amtsweg
dd = Daten(ORTE, [{"nummer": "21", "name": "T", "standort": 2, "abgehend": "+4930273333"},
                  {"nummer": "22", "name": "U", "standort": 2, "abgehend": None}], [],
           [{"e164": "+4930273333", "leitung": 3, "ziel": "21"}], list(pr))
for l in dd.leitungen:
    l.update(format="e164", ausland=0, minuten=120, gleichzeitig=2)
ab = kontexte(extensions(dd))["abgehend"]
# Nummer auf eine Leitung, die es gar nicht gibt: Wählplan wie vorher
dx = Daten(ORTE, [{"nummer": "21", "name": "T", "standort": 1, "abgehend": "+4930279999"}], [], [{"e164": "+4930279999", "leitung": 9, "ziel": "21"}], [])
check(any("Set(_LEITUNG=9)" in z for z in kontexte(extensions(dx))["abgehend"]), "Nummer auf unbekannte Leitung: unverändert")
check("Set(NOTRUF=2-1-)" in " ".join(ab), "Notruf am Standort mit Proxy: nur erzeugte Leitungen (2 am Standort, dann 1)")
check(not any("ABGEHEND" in z or "_LEITUNG" in z for z in ab), "abgehende Nummer auf nicht erzeugter Leitung: kein Weg nach draußen")

# --- Ansagemenüs ---
def vorher_daten():
    """Daten, mit denen tests/daten/waehlplan-vorher.conf vor dem Einbau der Menüs erzeugt wurde"""
    d = Daten(standorte=[{"id": 1, "name": "Zentrale", "vorwahl": "3027", "notruf_leitung": 3},
                         {"id": 2, "name": "Lager", "vorwahl": "", "notruf_leitung": None}],
              anschluesse=[{"nummer": "21", "name": "Thomas", "standort": 1, "abgehend": "+4930271111"},
                           {"nummer": "22", "name": "Küche", "standort": 1, "abgehend": None}],
              gruppen=[{"nummer": "30", "name": "Alle", "mitglieder": ["21", "22"], "sekunden": 25}],
              rufnummern=[{"e164": "+4930271111", "leitung": 1, "ziel": "21"}, {"e164": "+4930272222", "leitung": 2, "ziel": "30"}],
              leitungen=[], postfaecher=[{"nummer": "21", "pin": "1", "eingeschaltet": 1, "sekunden": 25, "email": ""}])
    l = dict(format="e164", gerufen="to", ausland=0, minuten=120, gleichzeitig=2)
    d.leitungen.extend([{**l, "id": 1, "standort": 2}, {**l, "id": 2, "standort": 1, "format": "national", "gerufen": "fest"},
                        {**l, "id": 3, "standort": 1, "format": "ohneplus", "gerufen": "ruri", "ausland": 1}])
    return d


vorher = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "daten/waehlplan-vorher.conf")).read()
check(extensions(vorher_daten()) == vorher, "ohne Menüs Wählplan Zeichen für Zeichen wie vor dem Einbau")


def menue(id, nummer, keys, **w):
    return {"id": id, "number": nummer, "name": f"Menü {id}", "timeout": 5, "repeats": 2, "direct": True, "keys": keys,
            "on_timeout": {"action": "hangup"}, "on_invalid": {"action": "repeat"}, "ansage": False, **w}


def mit_menues(postfach_an=1, ansage=False):
    d = daten()
    return Daten(d.standorte, d.anschluesse, d.gruppen, [{"e164": "+4930271111", "leitung": 1, "ziel": "200"}], [],
                 [{"nummer": "21", "pin": "1", "eingeschaltet": postfach_an, "sekunden": 25, "email": ""}],
                 menues=[menue(1, "200", {"1": {"action": "dial", "target": "21"}, "2": {"action": "voicemail", "target": "21"},
                                          "3": {"action": "ivr", "target": "2"}, "4": {"action": "dial", "target": "99"}},
                               ansage=ansage),
                         menue(2, "201", {"1": {"action": "ivr", "target": "1"}, "9": {"action": "repeat"}}, direct=False)])


def taste(ctx, t):
    i = ctx.index(next(z for z in ctx if z.startswith(f"exten => {t},1,")))
    return [ctx[i].split(",", 2)[2]] + [z.split(",", 1)[1] for z in ctx[i + 1:next((j for j in range(i + 1, len(ctx)) if ctx[j].startswith("exten")), len(ctx))]]


text_m = extensions(mit_menues())
k = kontexte(text_m)   # prüft auch: kein Kontext doppelt, Menüs im Kreis (1 -> 2 -> 1) gehen
ivr = k["ivr-1"]
check(ivr[:2] == ["exten => s,1,Answer()", " same => n,Set(CHANNEL(language)=de)"], "Sprache Deutsch direkt nach Answer()")
check(" same => n,Set(TIMEOUT(digit)=2)" in ivr, "Durchwahl: 2 s zwischen den Ziffern")
check(" same => n(menu),Background(beep)" in ivr, "ohne Ansage ein Piepton")
check(" same => n(menu),Background(/etc/asterisk/telrise/sounds/menue-1)" in kontexte(extensions(mit_menues(ansage=True)))["ivr-1"],
      "mit Ansage die Datei des Menüs")
check(taste(ivr, "1") == ["Playback(transfer)", "Goto(von-geraet,21,1)"], f"Taste 1 -> Anschluss 21: {taste(ivr, '1')}")
check(taste(ivr, "2") == ["Set(DIALSTATUS=)", "Set(POSTFACH=21)", "Goto(aufsprechen,s,1)"], f"Taste 2 -> Postfach 21: {taste(ivr, '2')}")
check(taste(kontexte(extensions(mit_menues(postfach_an=0)))["ivr-1"], "2") == ["Playback(vm-goodbye)", "Hangup()"],
      "Postfach ausgeschaltet: auflegen")
check(taste(ivr, "3") == ["Goto(ivr-2,s,1)"], "Taste 3 -> Untermenü 2")
check(taste(ivr, "4") == ["Playback(vm-goodbye)", "Hangup()"], "Anschluss 99 gibt es nicht: auflegen")
check(taste(k["ivr-2"], "1") == ["Goto(ivr-1,s,1)"] and taste(k["ivr-2"], "9") == ["Goto(s,menu)"], "Kreis und wiederholen")
check(taste(ivr, "i")[-2:] == ["GotoIf($[${IVR_TRY} < 2]?s,menu)", "Goto(s,menu)"], "falsche Eingabe: wiederholen")
durch = sorted(z.split(",")[0][len("exten => "):] for z in ivr if z.startswith("exten => ") and z.split(",")[0][9:] not in "s t i 1 2 3 4".split())
check(durch == ["21", "22", "30"], f"Durchwahl genau für Anschlüsse und Gruppen: {durch}")
check(taste(ivr, "22") == ["Playback(transfer)", "Goto(von-geraet,22,1)"] and taste(ivr, "30") == ["Playback(transfer)", "Goto(von-geraet,30,1)"],
      "Durchwahl über von-geraet")
check(not any(z.startswith(("exten => 21,", "exten => 22,", "exten => 30,")) for z in k["ivr-2"]), "Menü 2 ohne Durchwahl")
for name in ("ivr-1", "ivr-2"):
    t = "\n".join(k[name])
    for w in ("raus", "notruf", "abfragen", "holen", "exten => _", "*98", "*8", "110", "112"):
        check(w not in t, f"{name}: kein {w!r}")
check("exten => 200,1,Goto(ivr-1,s,1)" in k["von-geraet"] and "exten => 201,1,Goto(ivr-2,s,1)" in k["von-geraet"], "Menü-Nummern intern wählbar")
check(k["eigene"] == ["exten => +4930271111,1,Goto(ivr-1,s,1)"], f"Rufnummer mit Ziel Menü: {k['eigene']}")
namen = [n for n in k]
check(namen.index("ivr-1") == namen.index("eigene") + 1, "Menü-Kontexte nach [eigene]")
dd = mit_menues()
check(aktion_anlage({"action": "ivr", "target": "7"}, dd) == ["Playback(vm-goodbye)", "Hangup()"], "Untermenü, das es nicht gibt: auflegen")
check(aktion_anlage({"action": "dial", "target": "110"}, dd) == ["Playback(vm-goodbye)", "Hangup()"], "kein Notruf aus dem Menü")
check(aktion_anlage({"action": "dial", "target": "_X."}, dd) == ["Playback(vm-goodbye)", "Hangup()"], "kein Muster aus dem Menü")
check(aktion_anlage({"action": "fax", "target": "21"}, dd) == ["Playback(vm-goodbye)", "Hangup()"], "unbekannte Aktion: auflegen")
check(aktion_anlage({}, dd) == ["Playback(vm-goodbye)", "Hangup()"], "keine Aktion: auflegen")
check(aktion_anlage({"action": "dial", "target": "200"}, dd) == ["Playback(vm-goodbye)", "Hangup()"], "dial nur auf Anschluss oder Gruppe")
# --- Spracherkennung: Namen aus Anschlüssen und Gruppen, Sätze nur, wo die Datei da ist ---
d = mit_menues()
sp = menue(3, "202", {"1": {"action": "dial", "target": "21", "stichworte": ["Chef"]}}, direct=False, sprache=True, namen=True,
           ansage=True, satz_dateien=["menue-3-v-1", "menue-3-f-n22"])
ivr3 = kontexte(extensions(Daten(d.standorte, d.anschluesse, d.gruppen, d.rufnummern, [], d.postfaecher, menues=[*d.menues, sp])))["ivr-3"]
t3 = "\n".join(ivr3)
check("Set(SPEECH_ENGINE(ziele)=alle:n30|chef:1|küche:n22|thomas:n21)" in t3, f"Wortliste mit Namen der Anschlüsse und Gruppen")
check("SpeechBackground(/etc/asterisk/telrise/sounds/menue-3,5)" in t3, "Ansage mit SpeechBackground")
check('Playback(/etc/asterisk/telrise/sounds/menue-3-v-1)' in t3 and "Set(IVR_FRAGE=/etc/asterisk/telrise/sounds/menue-3-f-n22)" in t3
      and "-f-1)" not in t3 and "-v-n22" not in t3 and "-n21)" not in t3, "Sätze nur, wo die Datei da ist")
check(taste(ivr3, "n21") == ["Playback(transfer)", "Goto(von-geraet,21,1)"] and taste(ivr3, "n30") == ["Playback(transfer)", "Goto(von-geraet,30,1)"],
      "Name führt über von-geraet zur Nummer")
def ivr3_mit(m):
    return kontexte(extensions(Daten(d.standorte, d.anschluesse, d.gruppen, d.rufnummern, [], d.postfaecher, menues=[*d.menues, m])))["ivr-3"]
check(ivr3_mit({**sp, "sprache": False}) == ivr3_mit(menue(3, "202", {"1": {"action": "dial", "target": "21"}}, direct=False, ansage=True)),
      "Erkennung aus: Zeilen wie ohne die neuen Felder")

# --- Konferenzräume ---
check(extensions(vorher_daten()) == vorher and "conf-" not in extensions(vorher_daten()), "ohne Räume unverändert")
raum = {"id": 4, "number": "300", "name": "Team;A\nB,C", "pin": "0123", "mpin": "", "max": 0, "music": "default", "announce": True}


def mit_raum(*raeume, menues=()):
    d = mit_menues()
    return Daten(d.standorte, d.anschluesse, d.gruppen, [{"e164": "+4930271111", "leitung": 1, "ziel": "300"}], [],
                 d.postfaecher, menues=list(menues), konferenzen=list(raeume))


dr = mit_raum(raum)
kr = kontexte(extensions(dr))
check("exten => 300,1,Goto(conf-4,s,1)" in kr["von-geraet"], "Raumnummer intern wählbar")
check(kr["eigene"] == ["exten => +4930271111,1,Goto(conf-4,s,1)"], f"Rufnummer mit Ziel Raum: {kr['eigene']}")
check(' same => n,GotoIf($["${CPIN}" = "0123"]?user)' in kr["conf-4"], "PIN mit führender Null als Text")
text_r = extensions(dr)
check("\nB" not in text_r and ";A" not in text_r and "Team A B C" in text_r, "Raumname im Wählplan bereinigt")
cb = confbridge(dr)
check("[telrise-4-bridge]" in cb and "music_on_hold_class=default" in cb and "\nB" not in cb and "; Team A B C\n" in cb,
      "confbridge: Profile, Wartemusik, Name bereinigt")
check(cb.startswith("; von telrise erzeugt"), "confbridge beginnt mit dem Kopf")
check(confbridge(vorher_daten()) == "; von telrise erzeugt, Änderungen gehen verloren\n", "ohne Räume nur der Kopf")
mr = mit_raum(raum, menues=[menue(1, "200", {"1": {"action": "conf", "target": "4"}, "2": {"action": "conf", "target": "99"}})])
ivr_r = kontexte(extensions(mr))["ivr-1"]
check(taste(ivr_r, "1") == ["Goto(conf-4,s,1)"], f"Taste -> Raum: {taste(ivr_r, '1')}")
check(taste(ivr_r, "2") == ["Playback(vm-goodbye)", "Hangup()"], "gelöschter Raum: auflegen")
check(aktion_anlage({"action": "conf", "target": "4"}, dr) == ["Goto(conf-4,s,1)"], "aktion_anlage conf")
check(aktion_anlage({"action": "conf", "target": "x"}, dr) == ["Playback(vm-goodbye)", "Hangup()"], "aktion_anlage conf unbekannt")

# --- Aufzeichnung ---
from dataclasses import replace
check(kontexte(extensions(vorher_daten()))["aufnahme"] == [], "ohne Einstellungen: Kontext aufnahme ohne Zeilen")
check(extensions(vorher_daten()) == vorher, "ohne Einstellungen: Wählplan wie die Fixture (nur der leere Kontext dazu)")
einst = {"enabled": True, "mode": "always", "notice": True, "leitungen": [3, 1, 9], "ansage": True}
da = replace(vorher_daten(), aufnahme=einst)
ka = kontexte(extensions(da))
check(ka["aufnahme"] == ["exten => 1,1,Return(always)", "exten => 3,1,Return(always)", "exten => hinweis,1,Return(1)"],
      f"[aufnahme]: zwei Leitungen, unbekannte ID fällt weg, Hinweis: {ka['aufnahme']}")
check(kontexte(extensions(replace(da, aufnahme={**einst, "mode": "demand", "ansage": False})))["aufnahme"]
      == ["exten => 1,1,Return(demand)", "exten => 3,1,Return(demand)"], "Modus demand, ohne Ansage keine hinweis-Zeile")
check(kontexte(extensions(replace(da, aufnahme={**einst, "notice": False})))["aufnahme"][-1] == "exten => 3,1,Return(always)",
      "Ansage aus: keine hinweis-Zeile")
check(kontexte(extensions(replace(da, aufnahme={**einst, "enabled": False})))["aufnahme"] == [], "ausgeschaltet: keine Zeilen")
check("; Aufzeichnung aus\n" in extensions(replace(da, aufnahme={**einst, "enabled": False})), "ausgeschaltet: Kommentar")
check(extensions(replace(da, aufnahme={})) == extensions(vorher_daten()), "leere Einstellungen = keine")

# Räume
raum_a = {**raum, "aufzeichnen": True}
dra = replace(mit_raum(raum_a), aufnahme=einst)
cba = confbridge(dra)
check("record_conference=yes" in cba and "record_file=/var/spool/asterisk/aufnahme/konf-4.wav" in cba
      and "record_command=/usr/local/bin/aufnahme-fertig 'konf-4' 'conf' '' '300' '' '${MIXMONITOR_FILENAME}'" in cba,
      "Profil mit aufzeichnen: Aufnahme in die Brücke")
check(cba.index("record_conference") < cba.index("[telrise-4-user]"), "Aufnahme steht im Bridge-Profil")
check("record_" not in confbridge(replace(mit_raum(raum), aufnahme=einst)), "Raum ohne aufzeichnen: keine Aufnahme")
check("record_" not in confbridge(replace(mit_raum(raum_a), aufnahme={**einst, "enabled": False})), "Aufzeichnung aus: keine Aufnahme")
check("record_" not in confbridge(replace(mit_raum(raum_a), aufnahme={**einst, "mode": "demand"})), "Modus demand: Räume nicht")
RAUM_STOPP = [" same => n,UserEvent(AufnahmeRaum,Kanal: ${CHANNEL(name)})", " same => n,StopMixMonitor()"]
k4 = kontexte(extensions(dra))["conf-4"]
check(k4[:5] == ["exten => s,1,Answer()", " same => n,Wait(0.5)", *RAUM_STOPP, " same => n,Playback(/etc/asterisk/telrise/sounds/rec-notice)"],
      f"Aufnahme der Leitung endet, dann Ansage vor dem Betreten: {k4[:5]}")
# Befund 1: Die Aufnahme der Leitung (MixMonitor am Kanal) endet vor jedem Raum, sonst zeichnete sie die Konferenz auf
for name, dx in (("ohne Häkchen", replace(mit_raum(raum), aufnahme=einst)),
                 ("demand", replace(mit_raum(raum_a), aufnahme={**einst, "mode": "demand"}))):
    kx = kontexte(extensions(dx))["conf-4"]
    check(kx[2:4] == RAUM_STOPP and all("ConfBridge" not in z for z in kx[:4]), f"{name}: StopMixMonitor vor ConfBridge {kx[:5]}")
check("StopMixMonitor" not in extensions(mit_raum(raum)) and "AufnahmeRaum" not in extensions(mit_raum(raum)),
      "Aufzeichnung aus: Raum wie bisher")
check("rec-notice" not in extensions(replace(dra, aufnahme={**einst, "ansage": False})), "ohne WAV keine Ansage im Raum")
check("rec-notice" not in extensions(replace(dra, aufnahme={**einst, "notice": False})), "Ansage aus: keine im Raum")
check("rec-notice" not in extensions(replace(mit_raum(raum), aufnahme=einst)), "Raum ohne aufzeichnen: keine Ansage")

# fester Teil
fest = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "../asterisk/etc-anlage/extensions.conf")).read()
def fester(name):
    m = re.search(r"^\[" + name + r"\]\n(.*?)(?=^\[|\Z)", fest, re.M | re.S)
    return m.group(1)
# Minuten je Tag: Asterisk zählt den Ortstag wie telrise (anlage_asterisk.verbraucht, time.strftime), nicht UTC
minuten_tage = re.findall(r"minuten/\$\{LEITUNG\}/\$\{STRFTIME\(\$\{(?:EPOCH|BEGINN)\},(.*?),%Y%m%d\)\}", fest)
check(minuten_tage == ["${ENV(TZ)}"] * 2, f"Minuten im Ortstag: {minuten_tage}")
check("aufzeichnen" not in fester("notruf") and "aufnahme" not in fester("notruf").lower(), "notruf zeichnet nie auf")
check("Gosub(aufzeichnen,s,1(out))" in fester("amt-kanal"), "amt-kanal ruft aufzeichnen mit out")
her = fester("herein")
check("Gosub(aufzeichnen,s,1(in))" in her and her.index("aufzeichnen") < her.index("?eigene,${NUMMER},1)"), "herein ruft aufzeichnen mit in, vor eigene")
az = fester("aufzeichnen")
import aufnahme
check(f"MixMonitor(,{aufnahme.optionen('${AUFNAHME_ID}')},{aufnahme.BEFEHL})" in az, "MixMonitor mit Optionen und BEFEHL aus aufnahme.py")
check(aufnahme.optionen("X") == "br(/var/spool/asterisk/aufnahme/X-r.sln16)t(/var/spool/asterisk/aufnahme/X-t.sln16)",
      "je Seite eine Datei: r = von der Leitung (extern), t = zur Leitung (intern); Asterisk 20.6 kennt Option D nicht")
check(aufnahme.EINGANG_ASTERISK == "/var/spool/asterisk/aufnahme", "Eingang wie in aufnahme.py")
check("UserEvent(AufnahmeBeginn,ID: ${AUFNAHME_ID},Kanal: ${CHANNEL(name)},Richtung: ${AUFNAHME_RICHTUNG},Leitung: ${LEITUNG},"
      "Intern: ${AUFNAHME_INTERN},Extern: ${AUFNAHME_EXTERN},Modus: ${MODUS})" in az, "UserEvent mit den Feldern, die aufnahme.py liest")
check("DIALPLAN_EXISTS(aufnahme,${LEITUNG},1)" in az and "FILTER(0-9a-f-," in az and az.count("FILTER(0-9+,") == 2, "Prüfung und Filter")
check(az.splitlines()[1] == " same => n,Set(LEITUNG=${FILTER(0-9,${LEITUNG})})", "LEITUNG wird gleich nach der Fax-Prüfung gefiltert")
check('"${MODUS}" != "always"]?aufnehmen' not in az and '"${AUFNAHME_RICHTUNG}" != "in"]?aufnehmen' in az
      and az.index("Playback(/etc/asterisk/telrise/sounds/rec-notice") < az.index("MixMonitor("), "Ansage unabhängig vom Modus, vor MixMonitor")
check(az.index('"${MODUS}" != "always"]?melden') < az.index("MixMonitor(") < az.index("(melden)"), "demand springt vor MixMonitor zur Meldung")
check("Progress()" in az and "Wait(0.3)" in az and "Playback(/etc/asterisk/telrise/sounds/rec-notice,noanswer)" in az, "Ansage als Early Media")
check("set(__AUFNAHME_INTERN=${ANLAGE_NR})".lower() in fester("raus").lower(), "raus gibt den Anschluss an den Kanal der Leitung weiter")
mods = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "../asterisk/etc-anlage/modules.conf")).read()
check("STRFTIME(${EPOCH},${ENV(TZ)},%Y%m%d-%H%M%S)" in az,
      "ID in Ortszeit (TZ des Containers) wie mit CME und bei Konferenzen; Asterisk selbst rechnet in UTC (/etc/localtime)")
for modul in ("app_mixmonitor.so", "app_userevent.so", "func_sha1.so", "func_env.so"):
    check(f"load => {modul}" in mods, f"{modul} wird geladen")

# Echotest *43: nur in [von-geraet], fester Kontext [echotest] mit Prüfung des Anrufers
from waehlplan import ECHOTEST
check(ECHOTEST == "*43", "Nummer des Echotests")
check(sum(z == "exten => *43,1,Goto(echotest,s,1)" for z in kontexte(extensions(daten()))["von-geraet"]) == 1, "*43 genau einmal in von-geraet")
vg = kontexte(extensions(daten()))["von-geraet"]
check(vg.index("exten => _*98X!,1,Goto(abfragen,${EXTEN:3},1)") + 1 == vg.index("exten => *43,1,Goto(echotest,s,1)"), "*43 direkt nach den *98-Zeilen")
for name, kk in (("anlage", anlage()), ("menues", kontexte(text_m)), ("raum", kr)):
    for ctx, zeilen in kk.items():
        if ctx != "von-geraet":
            check("*43" not in "\n".join(zeilen), f"{name}: kein *43 in [{ctx}]")
et = fest.split("[echotest]")[1].split("\n[")[0].splitlines()
et = [z for z in et if z and not z.startswith(";")]
check(et[0] == 'exten => s,1,GotoIf($["${CHANNEL(name):0:14}" = "PJSIP/leitung-"]?verboten)',
      f"Kanal einer Leitung legt sofort auf, ohne Ereignis (wie [pruefen]): {et[0]}")
check(et[1] == " same => n,Gosub(anrufer,s,1)" and et[2].startswith(' same => n,GotoIf($["${ANLAGE_NR}" = ""]?verboten)'), f"Anrufer prüfen: {et[1:3]}")
t = "\n".join(et)
check(t.index("Hangup(21)") > t.index("Echo()") and t.index("(verboten)") > t.index("Echo()"), "verboten steht hinter dem Echo")
check(t.index("Answer()") > t.index("GotoIf") and t.index("Set(TIMEOUT(absolute)=120)") > t.index("Answer()")
      and t.index("UserEvent(Echotest,Nummer: ${ANLAGE_NR},Geraet: ${GERAET})") > t.index("Answer()") and t.index("Echo()") > t.index("UserEvent"),
      "erst Prüfung, dann Answer, Zeitgrenze, Ereignis, Echo")
for modul in ("app_echo.so", "app_userevent.so", "func_timeout.so"):
    check(f"load => {modul}" in mods, f"{modul} wird geladen (Echotest)")

# --- Anrufe von draußen über Adressen (name@eigene-Domain): [von-adresse] kennt nur interne Ziele ---
ADRESSE_ZEILE = "exten => adresse,1,Goto(von-adresse,${FILTER(0-9,${PJSIP_HEADER(read,X-Telrise-Ziel)})},1)"
SET_ADRESSE = "Set(__ADRESSE=${FILTER(-a-z0-9._+@,${PJSIP_HEADER(read,X-Telrise-Adresse)})})"
check(sum(z == ADRESSE_ZEILE for z in kontexte(extensions(daten()))["von-geraet"]) == 1, "adresse in von-geraet springt nach von-adresse")
da_ = Daten(daten().standorte, daten().anschluesse, daten().gruppen, [], [],
            menues=[menue(7, "40", {"1": {"action": "dial", "target": "21"}})],
            konferenzen=[{**raum, "id": 8, "number": "50"}])
ka_ = kontexte(extensions(da_))
va = ka_["von-adresse"]
ziele = [m.group(1) for z in va if (m := re.match(r"exten => ([^,]+),1,", z))]
check(sorted(ziele) == sorted(["21", "22", "30", "40", "50", "000021", "000022", "000030", "adresse", "_X!", "s"]), f"genau die internen Ziele und die Auffänger: {ziele}")
check(taste(va, "21")[-1] == "Goto(von-geraet,21,klingeln)" and taste(va, "22")[-1] == "Goto(von-geraet,22,klingeln)",
      "Anschluss klingelt, ohne den Anrufer als Gerät zu prüfen")
check(taste(va, "30")[-1] == "Goto(von-geraet,30,klingeln)", "Gruppe klingelt")
check(taste(va, "40")[-1] == "Goto(ivr-7,s,1)" and taste(va, "50")[-1] == "Goto(conf-8,s,1)", "Menü und Raum")
for nr in ("21", "22", "30", "40", "50"):
    sc = taste(va, nr)
    check(sc[0] == SET_ADRESSE and sc[1] == "ExecIf($[\"${ADRESSE}\" = \"\"]?Hangup(1))" and sc[2] == "Set(CALLERID(num)=${ADRESSE})"
          and sc[3] == "Gosub(sperre-adresse,s,1)" and len(sc) == 5, f"{nr}: erst Adresse merken (ohne: auflegen) und als Anrufer setzen, dann springen: {sc}")
for nr in ("adresse", "_X!", "s"):
    check(taste(va, nr) == ["Hangup(1)"], f"{nr}: auflegen")
tva = "\n".join(va)
for verboten in ("110", "112", "*98", "*43", "*8", "_+X.", "_0X.", "_[1-9]", "_11X", "raus", "notruf", "abfragen", "echotest",
                 "holen", "anrufer", "Dial("):
    check(verboten not in tva, f"[von-adresse] ohne {verboten}")
# Klingeln über die Marke: Anschluss und Gruppe haben sie, Priorität 1 (Gosub anrufer) wird übersprungen
vg_ = ka_["von-geraet"]
for nr in ("21", "22", "30"):
    i = vg_.index(f"exten => {nr},1,Gosub(anrufer,s,1)")
    check(vg_[i + 1].startswith(" same => n(klingeln),Dial("), f"{nr}: Marke klingeln direkt hinter der Prüfung")
leer = kontexte(extensions(Daten([], [], [], [], [])))["von-adresse"]
check(leer == ["exten => adresse,1,Hangup(1)", "exten => _X!,1,Hangup(1)", "exten => s,1,Hangup(1)"], f"ohne Anschlüsse nur auflegen: {leer}")
# Module aus: Menüs und Räume fallen auch hier weg
import modul
ohne = kontexte(extensions(modul.fuer_waehlplan(da_, {"ansagemenue", "konferenzen"})))["von-adresse"]
check(not any("ivr-" in z or "conf-" in z for z in ohne) and any(z.startswith("exten => 21,1,") for z in ohne), f"Module aus: {ohne}")
# fester Teil: Anrufer über eine Adresse bekommt nie die Rechte eines Anschlusses, das Gerät sieht die Adresse
an_ = [z for z in fester("anrufer").splitlines() if z and not z.startswith(";")]
_i = an_.index(' same => n,GotoIf($["${ADRESSE}" != ""]?extern)')
check(_i < next(i for i, z in enumerate(an_) if "Gosub(anschluss" in z),
      f"anrufer: über eine Adresse nie als Anschluss erkannt (auch nach REFER oder Menü): {an_}")
zg = fester("zum-geraet")
check('ExecIf($["${ADRESSE}" != ""]?Set(PJSIP_HEADER(add,X-Telrise-Adresse)=${ADRESSE}))' in zg, "zum-geraet: X-Telrise-Adresse für Kamailio")
# --- Rand-Proxy (R1): Reserveleitung und Ersatz Zentrale ---
from dataclasses import replace as _ersetzen
import waehlplan as _wp


def test_reserve_waehlt_alle():
    dr = _ersetzen(daten(), leitungen=[leitung(1), leitung(2, reserve=1)],
                   rufnummern=[{"e164": "+4930271111", "leitung": 1, "ziel": "21"}, {"e164": "+4930272222", "leitung": 2, "ziel": "30"}])
    k = kontexte(extensions(dr))
    check(" same => n,Set(RESERVE=1)" in k["von-leitung-2"] and not any("RESERVE" in z for z in k["von-leitung-1"]),
          "nur die Reserveleitung setzt RESERVE")
    check(k["von-leitung-2"].index(" same => n,Set(RESERVE=1)") < next(i for i, z in enumerate(k["von-leitung-2"]) if "Goto(herein" in z),
          "RESERVE vor dem Sprung nach herein")
    r = k["reserve"]
    check(any(z.startswith(" same => n(klingeln),Dial(PJSIP/21@kamailio&PJSIP/22@kamailio,") for z in r) and r[-1] == " same => n,Hangup()",
          f"[reserve]: alle Anschlüsse, jedes Gerät über Kamailio {r}")
    check(not any("30@" in z for z in r), "keine Gruppen doppelt")
    ohne = _ersetzen(dr, leitungen=[leitung(1), leitung(2)])
    check("reserve" not in kontexte(extensions(ohne)), "ohne Reserveleitung kein Kontext reserve")
    check(extensions(_ersetzen(dr, anschluesse=[])).count("[reserve]") == 0, "ohne Anschlüsse kein Kontext reserve")
    h = fester("herein")
    check('GotoIf($["${NUMMER}" = "" & "${RESERVE}" != "1"]?unbekannt)' in h, "herein: Reserve auch ohne bekannte gerufene Nummer")
    i_res, i_eig = h.index("?reserve,s,1)"), h.index("?eigene,${NUMMER},1)")
    i_auf, i_opt = h.index("Gosub(aufzeichnen,s,1(in))"), h.index("Set(WAHLOPTION=I)")
    check(i_auf < i_res and i_opt < i_res < i_eig, "herein: Reserve nach Aufzeichnung und WAHLOPTION, vor eigene")
    check("${DIALPLAN_EXISTS(reserve,s,1)}" in h, "herein: nur wenn es den Kontext gibt")


def test_reserve_notruf_normal():
    a = _ersetzen(daten(), leitungen=[leitung(1), leitung(2)],
                  rufnummern=[{"e164": "+4930272222", "leitung": 2, "ziel": "21"}])
    b = _ersetzen(a, leitungen=[leitung(1), leitung(2, reserve=1)])
    ka, kb = kontexte(extensions(a)), kontexte(extensions(b))
    for name in ka:
        if name != "von-leitung-2":
            check(ka[name] == kb[name], f"Reserve ändert {name} nicht (abgehend, Notruf, Grenzen)")
    check([z for z in kb["von-leitung-2"] if "RESERVE" not in z] == ka["von-leitung-2"], "von-leitung: nur RESERVE dazu")
    check(pjsip(a, "192.168.10.110") == pjsip(b, "192.168.10.110"), "Leitung selbst unverändert")
    n = fester("notruf")
    check("RESERVE" not in n, "Notruf kennt keine Reserve (jede Leitung darf)")


def test_ersatz_pjsip():
    st = [{"id": 1, "name": "Zentrale", "vorwahl": "3027", "notruf_leitung": None},
          {"id": 5, "name": "Rand", "art": "rand", "proxy": 1, "notruf_leitung": None}]
    dr = Daten(st, [], [], [], [leitung(1, standort=5, ersatz=1), leitung(2, standort=5, mehrfach=1), leitung(3)])
    x = abschnitte(pjsip(dr, "192.168.10.110"))
    check(x[("leitung-1", "endpoint")]["outbound_proxy"] == "sip:192.168.10.110:5064;lr;telrise-st=5;telrise-ln=1"
          and ("leitung-1", "registration") not in x, "Rand ohne Ersatz: über den Rand, keine Anmeldung")
    r2 = x[("leitung-2", "registration")]
    check(x[("leitung-2", "endpoint")]["outbound_proxy"] == "sip:192.168.10.110:5064;lr;telrise-st=5;telrise-ln=2"
          and r2["outbound_proxy"] == "sip:192.168.10.110:5064;lr;telrise-ln=2" and r2["transport"] == "transport-leitung",
          "Mehrfach: abgehend über den Rand, Anmeldung direkt über Kamailio")
    xe = abschnitte(pjsip(_ersetzen(dr, ersatz=frozenset({1})), "192.168.10.110"))
    e1, r1 = xe[("leitung-1", "endpoint")], xe[("leitung-1", "registration")]
    check(e1["outbound_proxy"] == r1["outbound_proxy"] == "sip:192.168.10.110:5064;lr;telrise-ln=1"
          and e1["transport"] == r1["transport"] == "transport-leitung", "Ersatz: wie eine Leitung an der Zentrale über Kamailio")
    check(xe[("leitung-1", "identify")]["match_header"] == "X-Telrise-Amt-Leitung: 1", "Ersatz: erkannt an X-Telrise-Amt-Leitung")
    check(xe[("leitung-3", "endpoint")] == x[("leitung-3", "endpoint")], "andere Leitungen unverändert")
    check(_wp.ueber_rand(dr, dr.leitungen[0]) and not _wp.ueber_rand(_ersetzen(dr, ersatz=frozenset({1})), dr.leitungen[0]),
          "ueber_rand folgt dem Ersatz")
    # Tunnel stirbt im Gespräch: Asterisk legt ohne Ton von der Leitung auf (nur über den Rand)
    check(x[("leitung-1", "endpoint")].get("rtp_timeout") == x[("leitung-2", "endpoint")].get("rtp_timeout") == "60",
          "über den Rand: rtp_timeout 60")
    check("rtp_timeout" not in x[("leitung-3", "endpoint")] and "rtp_timeout" not in e1
          and "rtp_timeout" not in x[("leitung-2-direkt", "endpoint")], "sonst (Zentrale, Ersatz, direkt) kein rtp_timeout")
    # T.38 wie eingestellt, auch am Rand, auf dem direkten Weg und im Ersatz
    dt = _ersetzen(dr, leitungen=[{**l, "t38": 1} for l in dr.leitungen])
    for wie in (dt, _ersetzen(dt, ersatz=frozenset({1}))):
        xt = abschnitte(pjsip(wie, "192.168.10.110"))
        check({k[0] for k, v in xt.items() if "t38_udptl" in v} == {"leitung-1", "leitung-2", "leitung-2-direkt", "leitung-3"},
              "T.38 an jeder Leitung, auch am Rand, direkt und im Ersatz")


test_reserve_waehlt_alle()
test_reserve_notruf_normal()
test_ersatz_pjsip()

def test_mehrfach_direkt_ausweichen():
    """Mehrfachanmeldung am Rand: zweiter Endpunkt direkt über Kamailio, [raus] und [notruf] weichen dorthin aus"""
    st = [{"id": 1, "name": "Zentrale", "vorwahl": "3027", "notruf_leitung": 2},
          {"id": 5, "name": "Rand", "vorwahl": "3027", "art": "rand", "proxy": 1, "notruf_leitung": None}]
    dr = Daten(st, [], [], [], [leitung(1, standort=5, ersatz=1), leitung(2, standort=5, mehrfach=1), leitung(3)])
    x = abschnitte(pjsip(dr, "192.168.10.110"))
    e = x.get(("leitung-2-direkt", "endpoint"))
    check(e is not None and e["outbound_proxy"] == "sip:192.168.10.110:5064;lr;telrise-ln=2" and e["transport"] == "transport-leitung"
          and e["aors"] == "leitung-2" and e["outbound_auth"] == x[("leitung-2", "endpoint")]["outbound_auth"]
          and e["context"] == "von-leitung-2" and e["deny"] == "0.0.0.0/0.0.0.0" and e["permit"] == "192.168.10.110/255.255.255.255",
          f"Mehrfach am Rand: Endpunkt leitung-2-direkt {e}")
    check(("leitung-1-direkt", "endpoint") not in x and ("leitung-3-direkt", "endpoint") not in x, "nur Mehrfach am Rand")
    xe = abschnitte(pjsip(_ersetzen(dr, ersatz=frozenset({2})), "192.168.10.110"))
    check(("leitung-2-direkt", "endpoint") not in xe, "schon direkt (Tunnel weg erkannt): kein zweiter Endpunkt")
    ext = extensions(dr)
    leit = ext[ext.index("[leitung]"):ext.index("[eigene]")]
    check(" same => n,Set(L_DIREKT=2)" in leit and leit.count("L_DIREKT") == 1, "L_DIREKT nur an der Mehrfach-Leitung am Rand")
    conf = (Path(__file__).resolve().parent.parent / "asterisk" / "etc-anlage" / "extensions.conf").read_text()
    raus = conf[conf.index("[raus]"):conf.index("[amt-kanal]")]
    check('"${L_DIREKT}" = "${LEITUNG}" & "${DIALSTATUS}" != "ANSWER" & ${REGEX("^(CHANUNAVAIL|CONGESTION)$" ${DIALSTATUS})}]?direkt' in raus
          and "HANGUPCAUSE}\" = \"102" not in raus and "NOANSWER" not in raus
          and "(direkt),Dial(PJSIP/${ZIEL}@leitung-${LEITUNG}-direkt,120,${WAHLOPTION}b(amt-kanal^s^1(${CALLERID(num)}))U(amt-beginn))" in raus,
          "[raus]: bei totem Weg über den Rand direkt, mit denselben Grenzen")
    notruf = conf[conf.index("[notruf]"):]
    i = notruf.index("Dial(PJSIP/${EXTEN}@leitung-${LEITUNG}-direkt,,b(amt-kopf^s^1(${CALLERID(num)})))")
    check('GotoIf($["${L_DIREKT}" != "${LEITUNG}" | "${DIALSTATUS}" = "ANSWER"]?naechste)' in notruf[:i], "[notruf]: dieselbe Leitung direkt vor der nächsten")
    ohne = Daten([st[0]], [], [], [], [leitung(3)])
    check("L_DIREKT" not in extensions(ohne) and "-direkt" not in pjsip(ohne, "192.168.10.110"), "ohne Rand: nichts davon")


test_mehrfach_direkt_ausweichen()
# --- Fax (Faxnummern der Anlage) ---
def mit_fax(t38=0):
    d = daten()
    l = dict(format="e164", gerufen="to", ausland=0, minuten=120, gleichzeitig=2)
    d.standorte.append({"id": 2, "name": "Lager", "vorwahl": "6188", "notruf_leitung": None})
    d.leitungen.extend([{**leitung(1), "standort": 2, "t38": t38}])
    d.rufnummern.extend([{"e164": "+4930274191296", "leitung": 1, "ziel": "8100"}])
    return Daten(d.standorte, d.anschluesse, d.gruppen, d.rufnummern, d.leitungen,
                 faxe=[{"nummer": "8100", "name": 'Fax, (Büro) "x"', "mail": "fax@example.invalid", "abgehend": "+4930274191296"},
                       {"nummer": "8101", "name": "Ohne", "mail": "", "abgehend": None}])

ohne = extensions(daten())
check(extensions(Daten(daten().standorte, daten().anschluesse, daten().gruppen, [], [], faxe=())) == ohne, "ohne Faxnummern unverändert")
check("[faxziel]" not in ohne, "ohne Faxnummern kein Kontext faxziel")
kf = kontexte(extensions(mit_fax()))
vg = kf["von-geraet"]
i = vg.index("exten => 8100,1,Set(FAXNUM=8100)")
f8100 = vg[i:i + 4]
check(f8100[-1] == " same => n,Goto(fax-empfang,s,1)" and any("FAXMAIL=fax@example.invalid" in z for z in f8100), f"Fax intern erreichbar: {f8100}")
name = next(z for z in f8100 if "FAXNAME=" in z).split("FAXNAME=", 1)[1]
check(name.endswith(")") and not re.search(r"[,()\"]", name[:-1]), f"Faxname gefiltert: {name}")
check("exten => +4930274191296,1,Goto(von-geraet,8100,1)" in kf["eigene"], "Rufnummer mit Ziel Fax")
check(kf["faxziel"] == ["exten => +4930274191296,1,Return()"], f"faxziel: {kf['faxziel']}")
fa = abgehend(kf, "8100")
check(any("ABGEHEND=+4930274191296" in z for z in fa) and any("LEITUNG=1" in z for z in fa) and any("VORWAHL=6188" in z for z in fa),
      f"Fax sendet über die Leitung seiner Rufnummer, Vorwahl ihres Standorts: {fa}")
check(not any("ABGEHEND" in z for z in abgehend(kf, "8101")[:3]), "Fax ohne abgehend: keine Rechte nach draußen")
check("8100" not in "\n".join(kf["von-adresse"]), "Fax nicht über eine Adresse erreichbar")
bose = extensions(Daten(*[getattr(mit_fax(), f) for f in ("standorte", "anschluesse", "gruppen", "rufnummern", "leitungen")],
                        faxe=[{"nummer": "8100", "name": "A\nexten => 9,1,System(x)", "mail": "a,b)@x.de\n[neu]", "abgehend": None}]))
check(len(bose.splitlines()) == len(extensions(Daten(*[getattr(mit_fax(), f) for f in ("standorte", "anschluesse", "gruppen", "rufnummern", "leitungen")],
      faxe=[{"nummer": "8100", "name": "A", "mail": "", "abgehend": None}])).splitlines()), "Name und Mail schleusen keine Zeile ein")
z = next(z for z in bose.splitlines() if "FAXMAIL=" in z)
check(not re.search(r"[,()\[\]$]", z.split("FAXMAIL=", 1)[1][:-1]), f"Mail gefiltert: {z}")

def endpunkt(t38):
    return abschnitte(pjsip(mit_fax(t38), "192.168.10.110"))[("leitung-1", "endpoint")]
check("t38_udptl" not in str(endpunkt(0)), "ohne T.38 keine T.38-Zeilen")
e = endpunkt(1)
check(e.get("t38_udptl") == "yes" and e.get("t38_udptl_ec") == "redundancy" and e.get("t38_udptl_maxdatagram") == "400", f"T.38 an: {e}")

# feste Kontexte für Fax
def festz(name):
    return [z for z in fester(name).splitlines() if z and not z.startswith(";")]
fe = festz("fax-empfang")
check(fe[0].endswith("Set(KEINE_AUFNAHME=1)") and any("ReceiveFax" in z for z in fe) and any("fax-mail.py" in z for z in fe), f"fax-empfang: {fe}")
fr = festz("fax-raus")
check(any("Goto(raus,s,recht)" in z for z in fr) and any("__KEINE_AUFNAHME=1" in z for z in fr) and any("FAXNR" in z for z in fr), f"fax-raus: {fr}")
ra = festz("raus")
check(any(z.startswith(" same => n(recht),Gosub(abgehend,${ANLAGE_NR},1)") for z in ra), "raus: Marke recht vor den Rechten")
check(festz("aufzeichnen")[0] == 'exten => s,1,GotoIf($["${KEINE_AUFNAHME}" = "1"]?nein)', "aufzeichnen: Fax nie")
he = festz("herein")
i = next(i for i, z in enumerate(he) if "Gosub(aufzeichnen" in z)
check("faxziel" in he[i - 2] and "__KEINE_AUFNAHME=1" in he[i - 2], "herein: an eine Faxnummer keine Ansage und keine Aufnahme")
check(he[i - 1] == " same => n,ExecIf(${DIALPLAN_EXISTS(kiziel,${NUMMER},1)}?Set(__KEINE_AUFNAHME=1))",
      "herein: KI-Assistent ohne Ansage und Aufnahme")
fs = festz("fax-senden")
check(any("Wait(1)" in a and "SendFAX" in b for a, b in zip(fs, fs[1:])), "fax-senden wartet auf die Leitung, sonst nie T.38")
check(any("PJSIP_SEND_SESSION_REFRESH" in z for z in fe) and any("FAXRAUS" in z and "!all,alaw,ulaw" in z for z in festz("amt-kanal"))
      and any("__FAXRAUS=1" in z for z in festz("fax-raus")), "Fax als Ton nur mit G.711")
check(any(z.endswith(".tif,f)") for z in fe) and any(z.endswith(".tif,f)") for z in fs), "T.38 abgelehnt: Rückfall auf G.711 (Option f)")
check(any("SendFAX" in z for z in fs) and any(z.startswith("exten => failed,") for z in fs), "fax-senden wie telrise-faxout")
mods = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "../asterisk/etc-anlage/modules.conf")).read()
check("load => app_system.so" in mods and "load => res_pjsip_t38.so" in mods and "load => res_fax.so" in mods and "load => res_fax_spandsp.so" in mods, "Fax-Module geladen")

# --- Jitsi-Räume ---
from dataclasses import replace as ersetzen
check(extensions(Daten(daten().standorte, daten().anschluesse, daten().gruppen, [], [], jitsi=())) == ohne, "ohne Jitsi-Räume unverändert")
def mit_jitsi(**w):
    d = daten()
    return Daten(d.standorte, d.anschluesse, d.gruppen, [{"e164": "+4930274191297", "leitung": 1, "ziel": "8800"}], [],
                 menues=[menue(7, "40", {"5": {"action": "jitsi", "target": "8800"}, "6": {"action": "jitsi", "target": "8899"}})],
                 jitsi=[{"number": "8800", "jid": "team-a@conference.jitsi.example.de", "name": "Team", "room": "team-a"}], **w)
kj = kontexte(extensions(mit_jitsi()))
j8800 = taste(kj["von-geraet"], "8800")
check(j8800 == ["Set(__JITSI_RAUM=team-a@conference.jitsi.example.de)", "Goto(telrise-confwait,confwait,1)"], f"Raum intern: {j8800}")
check("exten => +4930274191297,1,Goto(von-geraet,8800,1)" in kj["eigene"], "Rufnummer mit Ziel Jitsi-Raum")
check("faxziel" not in kj, "Jitsi-Raum ist kein Faxziel (Ansage und Aufzeichnung bleiben)")
check(taste(kj["von-adresse"], "8800")[-1] == "Goto(von-geraet,8800,1)", "Jitsi-Raum über eine Adresse erreichbar")
check(aktion_anlage({"action": "jitsi", "target": "8800"}, mit_jitsi()) == ["Goto(von-geraet,8800,1)"], "Menüaktion jitsi")
check(aktion_anlage({"action": "jitsi", "target": "8899"}, mit_jitsi()) == ["Playback(vm-goodbye)", "Hangup()"], "unbekannter Raum: auflegen")
ja = taste(kontexte(extensions(mit_jitsi(aufnahme={"enabled": True, "mode": "always", "leitungen": [1]})))["von-geraet"], "8800")
check(ja[0].startswith("UserEvent(AufnahmeRaum") and ja[1] == "StopMixMonitor()" and ja[-1] == "Goto(telrise-confwait,confwait,1)",
      f"Aufzeichnung endet vor dem Jitsi-Raum: {ja}")
jb = extensions(ersetzen(mit_jitsi(), jitsi=[{"number": "8800", "jid": "a,b)\nexten => 9,1,System(x)", "name": "x", "room": "a"}]))
z = next(z for z in jb.splitlines() if "JITSI_RAUM=" in z)
check(not re.search(r"[,()\s$]", z.split("JITSI_RAUM=", 1)[1][:-1]) and "System(" not in jb, f"Raum gefiltert: {z}")
fe_ = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "../asterisk/etc-anlage/extensions.conf")).read()
check("#include telrise/extensions_confwait.conf" in fe_, "Warteraum eingebunden")

# --- Rückweg von Jigasi: nur Anschlüsse und Gruppen ---
def test_amtsholung():
    from waehlplan import ohne_amt
    for gewaehlt, soll in {"02345": "2345", "0991234": "991234", "006912345": "06912345", "000431234567": "00431234567",
                           "001711234567": "01711234567", "01711234567": "01711234567", "0115": "115",
                           "0110": "110", "06912345678": "06912345678", "00496912345678": "00496912345678",
                           "0004969123456": "004969123456", "+4969123": "+4969123", "23456": "23456"}.items():
        check(ohne_amt(gewaehlt, "3027") == soll, f"Amtsholung {gewaehlt} -> {ohne_amt(gewaehlt, '3027')}")
    aus, an = extensions(daten()), extensions(dataclasses.replace(daten(), amt=True))
    check("AMT" not in aus and "0112" not in aus, "ohne Amtsholung Wählplan wie bisher")
    check("exten => 0112,1,Goto(notruf,112,1)" in an and an.count("Set(AMT=1)") == 1, "mit Amtsholung 0112 und Kennzeichen")


test_amtsholung()


def test_von_jitsi_nur_anschluesse():
    d = daten()
    dj = Daten(d.standorte, d.anschluesse, d.gruppen, [], [], menues=[menue(7, "40", {"1": {"action": "dial", "target": "21"}})],
               konferenzen=[{**raum, "id": 8, "number": "300"}], faxe=[{"nummer": "8100", "name": "F", "mail": "", "abgehend": None}],
               jitsi=[{"number": "8888", "jid": "r@conference.x", "name": "R", "room": "r"}])
    k = kontexte(extensions(dj))
    vj = k["von-jitsi"]
    ziele = [m.group(1) for z in vj if (m := re.match(r"exten => ([^,]+),1,", z))]
    check(sorted(ziele) == sorted(["21", "22", "30", "_X!", "s", "jitsi"]), f"von-jitsi: nur Anschlüsse, Gruppen und Auffänger: {ziele}")
    check(vj[-3:] == ["exten => _X!,1,Hangup(1)", "exten => s,1,Hangup(1)", "exten => jitsi,1,Hangup(1)"], f"Auffänger am Ende: {vj[-3:]}")
    check(taste(vj, "21") == ["Set(__JITSI=1)", "Set(CALLERID(all)=\"Jitsi\" <jitsi>)", "Goto(von-geraet,21,klingeln)"],
          f"21: {taste(vj, '21')}")  # Nummer aus dem From von Jigasi nie übernehmen (Besetztanzeige ordnet nach CallerIDNum)
    check(taste(vj, "30")[-1] == "Goto(von-geraet,30,klingeln)", "Gruppe klingelt")
    zeile = "exten => jitsi,1,Goto(von-jitsi,${FILTER(0-9,${PJSIP_HEADER(read,X-Telrise-Ziel)})},1)"
    check(sum(z == zeile for z in k["von-geraet"]) == 1, "jitsi in von-geraet springt nach von-jitsi")
    check("von-jitsi" not in extensions(daten()) and "exten => jitsi," not in extensions(daten()), "ohne Jitsi-Räume kein Rückweg")
    an_ = festz("anrufer")
    check(an_[1] == ' same => n,GotoIf($["${JITSI}" != ""]?extern)', f"anrufer: Jigasi ohne Rechte eines Anschlusses: {an_}")
test_von_jitsi_nur_anschluesse()
# --- KI-Assistent (Ziel „ki“) ---
def ki_daten(ziel="ki", ki=True):
    d = Daten(standorte=[{"id": 1, "name": "Zentrale", "vorwahl": "3027", "notruf_leitung": None}],
              anschluesse=[{"nummer": "21", "name": "Thomas", "standort": 1, "abgehend": "+4930271111"},
                           {"nummer": "22", "name": "Petra", "standort": 1, "abgehend": None}],
              gruppen=[{"nummer": "30", "name": "Alle", "mitglieder": ["21", "22"], "sekunden": 25}],
              rufnummern=[{"e164": "+4930271111", "leitung": 1, "ziel": "21"}, {"e164": "+4930272222", "leitung": 1, "ziel": "30"}],
              leitungen=[dict(id=1, standort=1, format="e164", gerufen="to", ausland=0, minuten=120, gleichzeitig=2)],
              faxe=[{"nummer": "8100", "name": "F", "mail": "", "abgehend": None}], ki=ki)
    if ziel:
        d.rufnummern.append({"e164": "+4930274191280", "leitung": 1, "ziel": ziel})
    return d


def test_ohne_ki_gleich():
    vorher = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "daten", "waehlplan-ohne-ki.conf")).read()
    check(extensions(ki_daten(ziel=None, ki=False)) == vorher, "ohne KI-Ziel: Wählplan Zeichen für Zeichen wie vorher")
    check(extensions(ki_daten(ziel=None, ki=True)) == vorher, "KI an, aber keine Rufnummer: unverändert")


def test_ki_ziel():
    k = kontexte(extensions(ki_daten()))
    check("exten => +4930274191280,1,Goto(ki-empfang,s,1)" in k["eigene"], f"Rufnummer → ki-empfang: {k['eigene']}")
    check(k["kiziel"] == ["exten => +4930274191280,1,Return()"], f"[kiziel]: {k['kiziel']}")
    check("exten => +4930271111,1,Goto(von-geraet,21,klingeln)" in k["eigene"], "andere Rufnummern unverändert")


def test_ki_vorauswahl():
    e = kontexte(extensions(ki_daten("ki:21")))["eigene"]
    i = e.index("exten => +4930274191280,1,Set(__KI_PERSON=21)")
    check(e[i + 1] == " same => n,Goto(ki-empfang,s,1)", f"Vorauswahl: {e[i:i + 2]}")


def test_ki_aus_rueckfall():
    for ziel in ("ki", "ki:21"):
        k = kontexte(extensions(ki_daten(ziel, ki=False)))
        check("exten => +4930274191280,1,Goto(ki-empfang,s,rueckfall)" in k["eigene"], f"aus: {ziel} → rueckfall")
        check(k["kiziel"] == ["exten => +4930274191280,1,Return()"], "aus: trotzdem keine Aufnahme")


def test_ki_rueckfall_person():
    import dataclasses
    d = dataclasses.replace(ki_daten("ki:22"), ki_rueckfall="21")
    e = kontexte(extensions(d))["eigene"]
    i = e.index("exten => +4930274191280,1,Set(KI_RUECKFALL=21)")
    check(e[i + 1:i + 3] == [" same => n,Set(__KI_PERSON=22)", " same => n,Goto(ki-empfang,s,1)"], f"Rückfall-Person: {e[i:i + 3]}")
    d = dataclasses.replace(d, ki=False)
    e = kontexte(extensions(d))["eigene"]
    i = e.index("exten => +4930274191280,1,Set(KI_RUECKFALL=21)")
    check(e[i + 1] == " same => n,Goto(ki-empfang,s,rueckfall)", f"aus: Postfach der Rückfall-Person {e[i:i + 2]}")


def test_ki_feste_kontexte():
    ke = festz("ki-empfang")
    check(ke[2] == " same => n,Stasis(ki-empfang)", f"Stasis {ke[:3]}")
    for marke in ("rueckfall", "postfach", "weiter", "ende"):
        check(any(f"(n({marke})" in z or f",n({marke})," in z or f" n({marke})," in z for z in ke), f"Marke {marke}")
    dial = next(z for z in ke if "Dial(" in z)
    # nur Anschlüsse einer Person, nie nach draußen: genau ein Gerätekanal über Kamailio
    check("Dial(PJSIP/${KI_NR}@kamailio,30," in dial and "b(ki-geraet^s^1(${KI_NUR}))" in dial, dial)
    check(any("VoiceMail(${POSTFACH}@default,u)" in z for z in ke), "Postfach")
    check(not any("raus" in z or "Goto(von-geraet" in z for z in ke), "kein Weg nach draußen")
    kg = festz("ki-geraet")
    check("Set(PJSIP_HEADER(add,X-Telrise-Nur)=${ARG1})" in kg[0] and "Gosub(zum-geraet,s,1())" in kg[1], f"ki-geraet {kg}")
    ka = festz("ki-ansage")
    # keine Spracherkennung im Dial-Gosub (Asterisk 20.6: Anrufer bliebe im Autoservice), nur Taste 1
    check(not any("Speech" in z for z in ka) and any("Read(TASTE,${KI_ANSAGE},1,,1,10)" in z for z in ka)
          and any('"${TASTE}" != "1"' in z and "GOSUB_RESULT=BUSY" in z for z in ka), f"ki-ansage {ka}")
    check(any('Set(GOSUB_RESULT=BUSY)' in z and '"${TASTE}" != "1"' in z for z in ka), "abgelehnt → BUSY")


test_ki_feste_kontexte()
test_ohne_ki_gleich()
test_ki_rueckfall_person()
test_ki_ziel()
test_ki_vorauswahl()
test_ki_aus_rueckfall()
print("ok")

# Anruf auf eine fremde Rufnummer eines Anschlusses: Durchwahl vor dem Namen
d = vorher_daten()
d.rufnummern.append({"e164": "+496109508700", "leitung": 1, "ziel": "21", "notbetrieb_an": None})
x = extensions(d)
check("[fuer-nummer]\nexten => +496109508700,1," in x and "Set(CALLERID(name)=700: ${CALLERID(name)})" in x and "exten => +4930271111,1,ExecIf" not in x,
      "fremde Rufnummer: 700 vor dem Namen, die eigene nicht")
x = extensions(dataclasses.replace(d, fuer_nummer="ganz"))
check("Set(CALLERID(name)=+496109508700: ${CALLERID(name)})" in x, "ganze Rufnummer vor dem Namen")
check("[fuer-nummer]" not in extensions(dataclasses.replace(d, fuer_nummer="aus")), "aus: kein Zusatz")
