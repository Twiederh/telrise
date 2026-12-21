"""Leitungen vor der CME (trunk.py): Prüfen, Nummern umwandeln, Dateien für Kamailio.
Start: tests/run.sh test_trunk"""
import os, sys, tempfile
from pathlib import Path
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import trunk as T
from geheim import Geheim


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


def fehler(f, text):
    try:
        f()
    except T.TrunkFehler as e:
        check(text in str(e), f"Fehler: {e}")
        return
    raise SystemExit(f"kein Fehler, erwartet: {text}")


GEHEIM = Geheim(Path(tempfile.mkdtemp()) / "anlage.key")


def leitung(**k):
    d = {"id": 1, "name": "Giganetz", "aktiv": True, "server": "sip.giganetz.de", "port": 5060, "transport": "udp",
         "anmeldung": True, "benutzer": "konto1", "authname": "", "kennwort": "geh:eim \\x", "realm": "",
         "vorwahl": "3027", "nummern": ["+493027999"], "format": "plus", "gerufen": "fest",
         "absender": ["from", "pai", "ppi"]}
    d.update(k)
    return d


def doc(*ls, **k):
    d = {"leitungen": list(ls), "standard": ls[0]["id"] if ls else None, "ablehnen": False}
    d.update(k)
    return d


def test_normal():
    check(T.normal("+493027999", "3027") == "+493027999", "+ bleibt")
    check(T.normal("00493027999", "3027") == "+493027999", "00")
    check(T.normal("03027999", "3027") == "+493027999", "national")
    check(T.normal("999", "3027") == "+493027999", "Ortsnummer")
    check(T.normal("004315551", "3027") == "+4315551", "Ausland")
    check(T.normal("anonymous", "3027") == "anonymous", "anonymous bleibt")


def test_zum_anbieter():
    check(T.zum_anbieter("+493027999", "plus") == "+493027999", "plus")
    check(T.zum_anbieter("+493027999", "ohneplus") == "493027999", "ohneplus")
    check(T.zum_anbieter("+493027999", "nullnull") == "00493027999", "nullnull")
    check(T.zum_anbieter("+493027999", "national") == "03027999", "national")
    check(T.zum_anbieter("+4315551", "national") == "004315551", "national Ausland")
    check(T.zum_anbieter("110", "plus") == "110", "Notruf unverändert")


def test_pruefen():
    fehler(lambda: T.pruefen(doc(leitung(transport="tls")), geheim=GEHEIM), "Transport")
    fehler(lambda: T.pruefen(doc(leitung(vorwahl="03027")), geheim=GEHEIM), "Ortsvorwahl")
    fehler(lambda: T.pruefen(doc(leitung(nummern=["03027999"])), geheim=GEHEIM), "+49")
    fehler(lambda: T.pruefen(doc(leitung(), leitung(id=2, name="Easybell")), geheim=GEHEIM),
           "Nummer +493027999 gehört schon zu Giganetz")
    fehler(lambda: T.pruefen(doc(leitung(), standard=7), geheim=GEHEIM), "Standardleitung")
    fehler(lambda: T.pruefen(doc(leitung(anmeldung=True, kennwort="")), geheim=GEHEIM), "Kennwort")
    d = T.pruefen(doc(leitung()), geheim=GEHEIM)
    check(d["leitungen"][0]["kennwort"] != "geh:eim \\x", "Kennwort verschlüsselt")
    check(GEHEIM.auf(d["leitungen"][0]["kennwort"].encode()) == "geh:eim \\x", "Kennwort entschlüsselbar")
    d2 = T.pruefen(doc(leitung(kennwort="")), alt=d, geheim=GEHEIM)
    check(d2["leitungen"][0]["kennwort"] == d["leitungen"][0]["kennwort"], "leeres Kennwort behält das alte")
    fehler(lambda: T.pruefen(doc(leitung(nummern=["+493027999X"])), geheim=GEHEIM), "einzelne Nummer")
    d3 = T.pruefen(doc(leitung(nummern=["+493027999X", "+493027998"], gerufen="ruri")), geheim=GEHEIM)
    check(d3["leitungen"][0]["nummern"] == ["+493027999X", "+493027998"], "Block mit X")


def test_leitung_fuer():
    d = doc(leitung(nummern=["+493027999X"]), leitung(id=2, name="Easybell", nummern=["+4930279991X", "+493027999"]))
    check(T.leitung_fuer("+493027999", d) == 2, "Nummer vor Block")
    check(T.leitung_fuer("+4930279995", d) == 1, "Block")
    check(T.leitung_fuer("+49302799912", d) == 2, "längster Block")
    check(T.leitung_fuer("+4930123", d) is None, "unbekannt")


def test_kamailio_trunk():
    d = T.pruefen(doc(leitung(), leitung(id=2, name="Easybell", server="sip.easybell.de", anmeldung=False,
                                         kennwort="", nummern=["+4930279990X"], gerufen="ruri", format="ohneplus"),
                      leitung(id=3, name="Aus", aktiv=False, nummern=["+4930123"])), geheim=GEHEIM)
    t = T.kamailio_trunk(d, {2: ["217.10.68.150", "212.9.44.242"]}, "203.0.113.5")
    zeilen = t.splitlines()
    check("L1 sip.giganetz.de 5060 udp plus 3027 fest from,pai,ppi +493027999 +493027999 -" in zeilen, "Leitung 1")
    check("A217.10.68.150 2" in zeilen and "A212.9.44.242 2" in zeilen, "Adressen")
    check("N+493027999 1" in zeilen and "B+4930279990 2" in zeilen, "Nummer und Block")
    check("Kkonto1 1" in zeilen and "Ktk1 1" in zeilen, "Kontakt-Benutzer und l_uuid")
    check("U1 konto1 -" in zeilen, "Digest-Name")
    check("S 1" in zeilen and "P 203.0.113.5" in zeilen and "R 1" not in zeilen, "Standard, Adresse")
    check(not any(z.startswith("L3") for z in zeilen) and "N+4930123 3" not in zeilen, "inaktiv fehlt")
    check("geh:eim" not in t and d["leitungen"][0]["kennwort"] not in t, "kein Kennwort")


def test_kamailio_uacreg():
    d = T.pruefen(doc(leitung(), leitung(id=2, name="Easybell", server="sip.easybell.de", anmeldung=False, kennwort="",
                              nummern=["+4930279990"]),
                      leitung(id=3, name="Digest", server="sip.x.de", anmeldung=False, kennwort="x", benutzer="k3",
                              nummern=["+4930123"])),
                  geheim=GEHEIM)
    u = T.kamailio_uacreg(d, GEHEIM, "203.0.113.5")
    zeilen = u.splitlines()
    check(len(zeilen) == 2, "nur Leitungen mit Kennwort")
    f = zeilen[0].split("\t")
    check(f[0] == "tk1" and f[1] == "konto1" and f[2] == "sip.giganetz.de", "uuid, Benutzer, Domain")
    check(f[7] == "600" and zeilen[1].split("\t")[7] == "0", "expires 0 ohne Anmeldung")
    check(f[5] == "geh:eim \\x", "Kennwort im Klartext")
    check(f[6] == "sip:sip.giganetz.de:5060;transport=udp", "Proxy")
    check(f[11] == "203.0.113.5:5080", "Contact-Adresse")


def test_gleicher_server():
    """zwei Leitungen am selben Server: nur mit Anmeldung unterscheidbar (Contact-Benutzer tk<id>)"""
    zweite = leitung(id=2, name="Zweite", nummern=["+493027888"], benutzer="konto2")
    T.pruefen(doc(leitung(), zweite), geheim=GEHEIM)
    fehler(lambda: T.pruefen(doc(leitung(), {**zweite, "anmeldung": False, "kennwort": ""}), geheim=GEHEIM),
           "gleichen Server")
    fehler(lambda: T.pruefen(doc(leitung(), {**zweite, "server": "SIP.Giganetz.de"}, leitung(id=3, name="Dritte",
           server="sip.giganetz.de", anmeldung=False, kennwort="", nummern=["+493027777"])), geheim=GEHEIM),
           "gleichen Server")
    T.pruefen(doc(leitung(), {**zweite, "anmeldung": False, "kennwort": "", "aktiv": False}), geheim=GEHEIM)


def test_weitere_adressen():
    """Anbieter, die von anderen Adressen anrufen als der Server (SBC): Adressen von Hand"""
    d = T.pruefen(doc(leitung(adressen="217.10.79.9, 217.10.79.10")), geheim=GEHEIM)
    check(d["leitungen"][0]["adressen"] == ["217.10.79.9", "217.10.79.10"], "Adressen übernommen")
    check(T.pruefen(doc(leitung()), geheim=GEHEIM)["leitungen"][0]["adressen"] == [], "ohne Adressen: leer")
    for falsch in ("217.10.79", "300.1.1.1", "sip.example.de", "10.0.0.1/24"):
        fehler(lambda: T.pruefen(doc(leitung(adressen=[falsch])), geheim=GEHEIM), "Adresse")
    fehler(lambda: T.pruefen(doc(leitung(adressen=["192.0.2.9"]), leitung(id=2, name="Zweite", server="b.example",
           nummern=["+493027888"], adressen=["192.0.2.9"])), geheim=GEHEIM), "gehört schon zu")
    t = T.kamailio_trunk(d, {1: ["192.0.2.1", "217.10.79.9"]}, "203.0.113.5").splitlines()
    check(["A192.0.2.1 1", "A217.10.79.10 1", "A217.10.79.9 1"] == sorted(z for z in t if z.startswith("A")),
          "Adressen aus DNS und von Hand, ohne Doppel")


def test_notrufleitung():
    """110/112 brauchen immer eine Leitung: F = erste aktive, auch ohne oder mit inaktiver Standardleitung"""
    a = leitung(id=1, aktiv=False)
    b = leitung(id=2, name="Zwei", server="b.example", nummern=["+493027888"])
    c = leitung(id=3, name="Drei", server="c.example", nummern=["+493027777"])
    for standard, f in ((None, 2), (1, 2), (3, 3)):
        d = T.pruefen(doc(a, b, c, standard=standard), geheim=GEHEIM)
        z = T.kamailio_trunk(d, {}, "203.0.113.5").splitlines()
        check(f"F {f}" in z, f"Notrufleitung mit Standard {standard}: {[x for x in z if x[0] in 'SF']}")
    check(not any(x.startswith("F") for x in T.kamailio_trunk(T.pruefen(doc(a), geheim=GEHEIM), {}, "").splitlines()),
          "keine aktive Leitung: kein F")



def test_kennung_im_from():
    """Ohne „From“ im Absender trägt der From die Kennung (Benutzer) der Leitung, die Nummer nur PAI/PPI"""
    def l_zeile(**k):
        d = T.pruefen(doc(leitung(**k)), geheim=GEHEIM)
        return next(z for z in T.kamailio_trunk(d, {}, "").splitlines() if z.startswith("L1 "))
    check(l_zeile(absender=["pai"]).endswith(" +493027999 konto1"), f"Kennung am Ende: {l_zeile(absender=['pai'])}")
    check(l_zeile(absender=["from", "pai"]).endswith(" -"), "mit From: keine Kennung")
    # sipgate: ohne Anmeldung bei telrise gibt es auch eine Kennung (Benutzer)
    check(l_zeile(absender=["ppi"], anmeldung=False, kennwort="", benutzer="1234567e0").endswith(" 1234567e0"),
          "Kennung ohne Anmeldung")
    try:
        T.pruefen(doc(leitung(absender=["ppi"], anmeldung=False, kennwort="", benutzer="")), geheim=GEHEIM)
        check(False, "ohne From und ohne Benutzer: kein Fehler")
    except T.TrunkFehler as e:
        check("Kennung" in str(e), f"Fehlertext: {e}")


for name, f in list(globals().items()):
    if name.startswith("test_"):
        f()
print("alles gut")
