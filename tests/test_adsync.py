"""Abgleich mit dem AD (adsync.py): Nummern, Regeln, Sperren, Massensperre, Lesen, Verschlüsselung. Ohne echtes AD."""
import copy
import os
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace as NS

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import adsync
from adsync import AdFehler, Gelesen, nummer_finden, planen

fehler = 0


def check(cond, msg):
    global fehler
    if not cond:
        fehler += 1
        print("FEHLER:", msg)


def wirft(f, teil, art=AdFehler):
    try:
        f()
    except art as e:
        check(teil in str(e), f"Meldung „{teil}“ erwartet: {e}")
        return
    check(False, f"kein Fehler: {teil}")


def an(nummer, abgehend=None):
    return {"nummer": nummer, "name": f"A{nummer}", "abgehend": abgehend}


daten = NS(anschluesse=[an("21", "+4930271111"), an("22"), an("23", "+4930279999"), an("286", "+493027419286")],
           rufnummern=[{"e164": "+4930271111", "ziel": "21"}, {"e164": "+4930272222", "ziel": "22"},
                       {"e164": "+4930279999", "ziel": "50"}, {"e164": "+493027419286", "ziel": "286"}])

# ---------------------------------------------------------------- Lesekonto
def konto(sam="leser", upn="", dn="CN=Leser,CN=Users,DC=firma,DC=lan"):
    return {"dn": dn, "raw_attributes": {"sAMAccountName": [sam.encode()], "userPrincipalName": [upn.encode()] if upn else []}}


for k, x, soll in (("leser@firma.lan", konto(), True), ("LESER@Firma.lan", konto(), True), ("l@firma.de", konto(upn="l@firma.de"), True),
                   ("FIRMA\\leser", konto(), True), ("cn=leser, cn=users, dc=firma, dc=lan", konto(), True),
                   ("anna@firma.lan", konto(), False), ("leser@andere.lan", konto(), False), ("", konto(), False),
                   ("FIRMA\\anna", konto(), False), ("cn=anna,cn=users,dc=firma,dc=lan", konto(), False)):
    check(adsync.ist_konto(x, k) is soll, f"Lesekonto {k!r}: {soll}")


def lese_plan(users, *personen):
    return planen({"users": users, "seen": {}}, Gelesen(list(personen), lesekonto="l"), daten, [])


L_ = {"guid": "l", "mail": "l@example.com", "name": "Leser", "nummer": ""}
N_ = {"guid": "n", "mail": "n@example.com", "name": "N", "nummer": "22"}
r = lese_plan({}, L_, N_)
check(set(r.neu["users"]) == {"n@example.com"} and r.zahlen["gelesen"] == 1, f"Lesekonto nicht übernommen {r.neu}")
schon = {"l@example.com": {"numbers": [], "zuordnung": "ad", "ad": {"guid": "l", "nummer": ""}}}
r = lese_plan(schon, L_, N_)
check(set(r.neu["users"]) == {"n@example.com"} and not r.zahlen["gesperrt"], "früher übernommenes Lesekonto verschwindet, nicht gesperrt")
r = lese_plan(schon, L_)
check(not r.neu["users"] and any("Außer dem Lesekonto" in h for h in r.hinweise), "nur das Lesekonto gefunden: Hinweis")
wirft(lambda: lese_plan({**schon, "n@example.com": {"numbers": ["22"], "ad": {"guid": "n", "nummer": "22"}}}, L_), "liefert keinen Benutzer")
check("l@example.com" in lese_plan({}, {**L_, "nummer": "21"}).neu["users"], "Lesekonto mit Telefonnummer ist ein Benutzer")
check(lese_plan({"l@example.com": {**schon["l@example.com"], "numbers": ["21"], "zuordnung": "hand"}}, L_).neu["users"]["l@example.com"]["numbers"] == ["21"],
      "Lesekonto mit Anschluss von Hand bleibt")
ohne = [{"guid": "l", "name": "Leser", "grund": "keine E-Mail-Adresse"}]
r = planen({"users": {"l@example.com": {**schon["l@example.com"], "numbers": ["21"]}}, "seen": {}}, Gelesen([N_], ohne, lesekonto="l"), daten, [])
check(r.neu["users"]["l@example.com"]["numbers"] == ["21"] and not r.zahlen["gesperrt"], "mit Anschluss, ohne E-Mail-Adresse: nicht gesperrt")
r = planen({"users": {}, "seen": {}}, Gelesen([N_], ohne, lesekonto="l"), daten, [])
check(not r.hinweise and not r.zahlen["uebersprungen"], f"Lesekonto ohne E-Mail-Adresse: kein Hinweis {r.hinweise}")

# ---------------------------------------------------------------- Nummern
for roh, soll in (("+49 3027 1111", "21"), ("+49 (0)3027 / 11-11", "21"), ("03027 1111", "21"), ("0049-3027-1111", "21"),
                  ("+49\u00a03027\u20131111", "21"), ("03027/2222", "22"), ("22", "22"), ("286", "286"),
                  ("3027 1111", ""), ("1111", ""),            # ohne + und ohne 0 nur interne Nummern
                  ("+49 3027 9999", ""),                       # zeigt auf die Gruppe 50
                  ("50", ""), ("", ""), (None, ""), ("110", ""), ("+49 3027 1111 App. 3", ""), ("abc", ""), ("+", "")):
    check(nummer_finden(roh, daten) == soll, f"{roh!r} -> {nummer_finden(roh, daten)!r}, erwartet {soll!r}")

# ---------------------------------------------------------------- Regeln
DOM = ["example.com"]


def p(guid, mail=None, nummer="", name=None):
    return {"guid": guid, "mail": mail or f"{guid}@example.com", "name": name or guid.upper(), "nummer": nummer}


def plan(d, *personen, ohne=()):
    d = {"users": d.get("users", {}), "seen": d.get("seen", {})}
    vorher = copy.deepcopy(d)
    r = planen(d, Gelesen(list(personen), [{"guid": g, "name": g, "grund": "keine E-Mail-Adresse"} for g in ohne]), daten, DOM)
    check(d == vorher, "planen() ändert das Dokument nicht")
    return r


r = plan({}, p("a", nummer="21"), p("b", nummer="999"))
A = r.neu
check(A["users"]["a@example.com"] == {"numbers": ["21"], "zuordnung": "ad", "name": "A", "ad": {"guid": "a", "nummer": "21"}},
      f"neu: {A}")
check(A["users"]["b@example.com"]["numbers"] == [] and r.zahlen["ohne_anschluss"] == 1 and r.zahlen["neu"] == 2
      and r.zahlen["von_aussen"] == 1, f"Zahlen {r.zahlen}")
check(plan(A, p("a", nummer="21"), p("b", nummer="999")).neu == A, "zweiter Lauf ändert nichts")
check(not plan(A, p("a", nummer="21"), p("b", nummer="999")).zeilen, "zweiter Lauf ohne Zeilen")
check(plan(A, p("a", nummer="22"), p("b")).neu["users"]["a@example.com"]["numbers"] == ["22"], "neue Nummer im AD")
check(r.kennung != plan(A, p("a", nummer="21")).kennung, "Kennung hängt am Ergebnis")

# von Hand geht vor
H = {"users": {"a@example.com": {"numbers": ["23"], "sip_domain": "x.example"}, "b@example.com": {"numbers": [], "sip_domain": "y.example"}}}
r = plan(H, p("a", nummer="21"), p("b", nummer="22"))
u = r.neu["users"]
check(u["a@example.com"]["numbers"] == ["23"] and u["a@example.com"]["zuordnung"] == "hand"
      and u["a@example.com"]["sip_domain"] == "x.example", f"Hand bleibt: {u}")
check(u["b@example.com"]["numbers"] == ["22"] and u["b@example.com"]["zuordnung"] == "ad", "ohne Nummern übernimmt das AD")
check(plan(r.neu, p("a", nummer="22"), p("b", nummer="22")).neu["users"]["a@example.com"]["numbers"] == ["23"], "Hand bleibt dauerhaft")

# fremder Anschluss: Seine Telefonnummer kann im AD jeder selbst ändern
r = plan(A, p("a", nummer="21"), p("b", nummer="21"))
u = r.neu["users"]
check(u["a@example.com"]["numbers"] == ["21"] and u["b@example.com"]["numbers"] == [] and "Anschluss 21" in r.hinweise[0], f"fremd: {u}")
check(plan(r.neu, p("a", nummer="21"), p("b", nummer="21")).neu == r.neu, "bleibt so")
check(plan(r.neu, p("a", nummer="22"), p("b", nummer="21")).neu["users"]["b@example.com"]["numbers"] == ["21"], "frei geworden")
r = plan({}, p("a", nummer="21"), p("b", nummer="21"))
check(all(not x["numbers"] for x in r.neu["users"].values()) and len(r.hinweise) == 2, "zwei zugleich: keiner")
r = plan({"users": {"h@example.com": {"numbers": ["21"]}}}, p("a", nummer="21"))
check(r.neu["users"]["a@example.com"]["numbers"] == [], "gehört einem von Hand Eingetragenen")
D = plan({}, p("a", nummer="21"), p("b", nummer="22")).neu
r = plan(D, p("a", nummer="22"), p("b", nummer="21"))
check(r.neu["users"]["a@example.com"]["numbers"] == ["22"] and r.neu["users"]["b@example.com"]["numbers"] == ["21"], "Tausch geht")
r = plan(D, p("a", "neu@example.com", "21"), p("b", nummer="21"))
check(r.neu["users"]["neu@example.com"]["numbers"] == ["21"] and r.neu["users"]["b@example.com"]["numbers"] == [], "Umzug behält")

# geänderte E-Mail-Adresse
B = copy.deepcopy(A)
B["users"]["a@example.com"].update(sub={"issuer": "i", "sub": "s"}, sip_domain="x.example")
B["seen"] = {"a@example.com": {"name": "A", "email": "a@example.com", "ts": 1}}
r = plan(B, p("a", "neu@example.com", "21"), p("b"))
u = r.neu["users"]
check("a@example.com" not in u and u["neu@example.com"]["sub"]["sub"] == "s" and u["neu@example.com"]["sip_domain"] == "x.example"
      and u["neu@example.com"]["numbers"] == ["21"], f"Umzug: {u}")
check(r.neu["seen"] == {"neu@example.com": {"name": "A", "email": "neu@example.com", "ts": 1}}, f"seen zieht um: {r.neu['seen']}")
check(r.zahlen["umgezogen"] == 1 and r.zeilen[0]["vorher"] == "a@example.com", "Umzug genannt")
r = plan(A, p("a", "b@example.com", "21"), p("b", "c@example.com"))
check(set(r.neu["users"]) == {"b@example.com", "c@example.com"} and r.neu["users"]["b@example.com"]["ad"]["guid"] == "a",
      "Kette von Umzügen")
r = plan(A, p("a", "b@example.com", "21"), p("b", "a@example.com"))
check(r.neu["users"] == A["users"] and len(r.hinweise) == 2, f"Ringtausch: nichts ändern, melden {r.hinweise}")
C = copy.deepcopy(A)
C["users"]["frei@example.com"] = {"numbers": ["23"], "sip_domain": ""}
r = plan(C, p("a", "frei@example.com", "21"), p("b"))
check(r.neu["users"]["a@example.com"] == C["users"]["a@example.com"]
      and r.neu["users"]["frei@example.com"] == C["users"]["frei@example.com"] and "gehört schon" in r.hinweise[0], "belegte Adresse")

# neues Konto mit derselben Adresse (Konto im AD gelöscht und neu angelegt)
r = plan(A, p("z", "a@example.com", "22"), p("b"))
check(r.neu["users"]["a@example.com"]["ad"]["guid"] == "a" and r.neu["users"]["a@example.com"]["gesperrt"]
      and any("anderen Konto" in h for h in r.hinweise), "anderes Konto erbt nichts")

# sperren und zurück
r = plan(B, p("b"))
u = r.neu["users"]["a@example.com"]
check(u["gesperrt"] is True and u["numbers"] == [] and u["numbers_gesperrt"] == ["21"] and r.zahlen["gesperrt"] == 1, f"gesperrt {u}")
check(plan(r.neu, p("b")).neu == r.neu, "bleibt gesperrt, zählt nicht erneut")
z = plan(r.neu, p("a", nummer="21"), p("b"))
check(z.neu["users"]["a@example.com"] == B["users"]["a@example.com"] and z.zahlen["zurueck"] == 1, "Rückkehr stellt her")
G = copy.deepcopy(A)
G["users"]["a@example.com"].update(zuordnung="hand", numbers=["23"])
z = plan(plan(G, p("b")).neu, p("a", nummer="21"), p("b"))
check(z.neu["users"]["a@example.com"]["numbers"] == ["23"], "Rückkehr mit Nummern von Hand")
check(plan(H, p("b")).neu["users"]["a@example.com"] == H["users"]["a@example.com"], "von Hand Eingetragene nie gesperrt")
check(plan(A, p("b"), ohne=("a",)).neu["users"]["a@example.com"] == A["users"]["a@example.com"],
      "im AD ohne/mit doppelter Adresse: übersprungen, nicht gesperrt")


def viele(n):
    return plan({}, *[p(f"u{i}") for i in range(n)]).neu


for n, bleiben, soll in ((5, 1, False), (10, 5, False), (9, 4, True), (5, 0, True)):
    ps = [p(f"u{i}") for i in range(bleiben)] + ([p("x")] if not bleiben else [])
    check(plan(viele(n), *ps).massensperre is soll, f"Massensperre {n - bleiben} von {n}: {soll}")


# ---------------------------------------------------------------- Lesen
def eintrag(guid, uac="512", **a):
    return {"type": "searchResEntry", "dn": f"CN={guid},DC=x", "raw_attributes": {
        "objectGUID": [guid.encode()], "userAccountControl": [uac.encode()], **{k: [v.encode()] for k, v in a.items()}}}


class Verb:
    """Verbindung wie ldap3: je search eine Seite, dann result und response"""

    def __init__(self, *seiten):
        self.seiten, self.filter, self.basis, self.zu, self.socket = list(seiten), [], [], False, None

    def search(self, basis, filter, attributes, paged_size, paged_cookie):
        self.filter.append(filter)
        self.basis.append(basis)
        s = self.seiten.pop(0)
        if isinstance(s, Exception):
            raise s
        code, self.response = s if isinstance(s, tuple) else (0, s)
        mehr = b"x" if self.seiten and code == 0 and not (self.seiten and self.seiten[0] == "ENDE") else b""
        if self.seiten and self.seiten[0] == "ENDE":
            self.seiten.pop(0)
        self.result = {"result": code, "description": "noSuchObject" if code == 32 else "busy" if code else "success",
                       "controls": {"1.2.840.113556.1.4.319": {"value": {"cookie": mehr}}}}

    def unbind(self):
        self.zu = True


W = {"an": True, "server": ["dc.example.com"], "tls": "ldaps", "ca": "", "konto": "k", "kennwort": "geheim", "basis": "DC=x",
     "gruppe": "", "feld": "telephoneNumber", "frei": True}


def lies(v, **w):
    return adsync.lesen({**W, **w}, verbinden=lambda w, ende: v)


v = Verb([eintrag("g1", mail="A@Example.com", displayName="Anna  A", telephoneNumber="+49 1"), eintrag("g2", uac="514", mail="weg@example.com"),
          {"type": "searchResRef", "uri": ["ldap://andere"]}],
         [eintrag("g3", cn="Ohne"), eintrag("g4", mail="d@example.com", cn="D1"), eintrag("g5", mail="D@example.com", cn="D2")])
g = lies(v)
check(g.personen == [{"guid": b"g1".hex(), "mail": "a@example.com", "name": "Anna A", "nummer": "+49 1"}], f"Personen {g.personen}")
check([(x["name"], x["grund"]) for x in g.uebersprungen] == [("D1", "E-Mail-Adresse mehrfach vergeben"),
      ("D2", "E-Mail-Adresse mehrfach vergeben"), ("Ohne", "keine E-Mail-Adresse")], f"übersprungen {g.uebersprungen}")
check(v.zu and len(v.filter) == 2 and "memberOf" not in v.filter[0], "zwei Seiten, Verbindung geschlossen")
wirft(lambda: lies(Verb([eintrag("g1", mail="a@example.com")], (51, []))), "abgebrochen")        # zweite Seite scheitert
wirft(lambda: lies(Verb([eintrag("g1", mail="a@example.com")], (4, []))), "abgebrochen")          # sizeLimitExceeded
wirft(lambda: lies(Verb((32, []))), "Suchbasis")
wirft(lambda: lies(Verb([])), "keinen Benutzer")
wirft(lambda: lies(Verb(OSError("weg"))), "abgebrochen")
wirft(lambda: adsync.lesen({**W, "kennwort": ""}), "Kennwort", adsync.AnmeldungFehler)
v = Verb([{"type": "searchResEntry", "dn": "CN=T (a)*,DC=x", "raw_attributes": {}}], "ENDE", [eintrag("g1", mail="a@example.com")])
lies(v, gruppe="T (a)*")
check(v.filter[0] == r"(&(objectClass=group)(|(cn=T \28a\29\2a)(sAMAccountName=T \28a\29\2a)))", f"maskiert {v.filter[0]}")
check(r"(memberOf:1.2.840.113556.1.4.1941:=CN=T \28a\29\2a,DC=x)" in v.filter[1], f"verschachtelt und maskiert {v.filter[1]}")
v = Verb([eintrag("g1", mail="a@example.com")])
lies(v, gruppe="CN=T)(cn=*,DC=x")
check(r":=CN=T\29\28cn=\2a,DC=x)" in v.filter[0], f"DN maskiert {v.filter[0]}")
wirft(lambda: lies(Verb([]), gruppe="fehlt"), "nicht")
v = Verb([{"type": "searchResEntry", "dn": "CN=T,CN=Users,DC=x,DC=y", "raw_attributes": {}}], "ENDE", [eintrag("g1", mail="a@example.com")])
lies(v, gruppe="T", basis="OU=Leute, ou=a\\,DC, dc=x,DC=y")
check(v.basis == ["dc=x,DC=y", "OU=Leute, ou=a\\,DC, dc=x,DC=y"], f"Gruppe in der ganzen Domäne, Personen unter der Suchbasis {v.basis}")
check(adsync.domaene("O=firma") == "O=firma", "Suchbasis ohne DC bleibt")

# Frist: ein Server, der nicht antwortet
alt, adsync.FRIST = adsync.FRIST, 1


class Haengt(Verb):
    def __init__(self):
        super().__init__()
        self.weg = threading.Event()
        self.socket = NS(shutdown=lambda _: self.weg.set())

    def search(self, *a, **k):
        check(self.weg.wait(5), "Frist bricht die Verbindung ab")
        raise OSError("zu")


wirft(lambda: lies(Haengt()), "rechtzeitig")
adsync.FRIST = alt

# ---------------------------------------------------------------- Verschlüsselung: nur mit geprüftem Zertifikat
d = Path(tempfile.mkdtemp())


def zert(name, san):
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", d / f"{name}.key", "-out", d / f"{name}.pem",
                    "-days", "2", "-subj", f"/CN={name}", "-addext", f"subjectAltName={san}"], check=True, capture_output=True)
    return (d / f"{name}.pem").read_text()


def server(name):
    import socket
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(d / f"{name}.pem", d / f"{name}.key")
    s = socket.create_server(("127.0.0.1", 0))
    angekommen = []

    def lauf():
        while True:
            c, _ = s.accept()
            try:
                t = ctx.wrap_socket(c, server_side=True)
                angekommen.append(t.recv(4096))
                t.close()
            except (ssl.SSLError, OSError):
                c.close()
    threading.Thread(target=lauf, daemon=True).start()
    return s.getsockname()[1], angekommen


gut, falsch = zert("gut", "IP:127.0.0.1"), zert("falsch", "DNS:andere.example.com")
for name, ca, teil in (("gut", "", "nicht vertraut"), ("falsch", falsch, "anderen Namen")):
    port, da = server(name)
    wirft(lambda: adsync.lesen({**W, "server": [f"127.0.0.1:{port}"], "ca": ca}), teil)
    check(not any(da), f"{name}: kein Kennwort an den Server")
port, da = server("gut")
wirft(lambda: adsync.lesen({**W, "server": [f"127.0.0.1:{port}"], "ca": gut}), "nicht erreichbar")
check(any(b"geheim" in x for x in da), "mit passender CA kommt die Anmeldung an")

print("FEHLER" if fehler else "ok", "test_adsync")
sys.exit(1 if fehler else 0)
