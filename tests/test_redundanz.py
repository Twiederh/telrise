"""Redundanz: Nur der aktive Server nimmt Änderungen an; was am Zweitserver geändert wurde, kommt zum Hauptserver zurück.
Zwei Server im selben Prozess mit gestellter Uhr, ohne Netz, Asterisk und Agent."""
import sys
import tempfile
import threading
import time as _zeit
from pathlib import Path
from types import SimpleNamespace

sys.path[:0] = [str(Path(__file__).resolve().parent.parent), str(Path(__file__).resolve().parent.parent / "kamailio")]
import json  # noqa: E402
import os  # noqa: E402

os.environ["REDUNDANZ_TEST"] = "1"
import db  # noqa: E402
import rand_zeuge  # noqa: E402
import redundanz as r  # noqa: E402
import standort_proxy  # noqa: E402


class Uhr:
    jetzt = 1000.0
    time = staticmethod(lambda: _zeit.time() + Uhr.jetzt)
    monotonic = staticmethod(lambda: Uhr.jetzt)

    @staticmethod
    def sleep(s):
        Uhr.jetzt += s
        WARTET()


WARTET = lambda: None  # noqa: E731
r.time = Uhr
SERVER = {}
NETZ = True


class Agent:
    def __init__(self):
        self.sicherungen = 0

    def aufruf(self, methode, pfad, daten=None):
        if pfad == "/sicherung":
            self.sicherungen += 1
            return {"auftrag": f"s{self.sicherungen}"}
        return {"zustand": "fertig"} if pfad.startswith("/auftrag/") else {"auftrag": None}


class Server:
    def __init__(self, adresse):
        self.adresse, self.an_, self.agent = adresse, True, Agent()
        self.dir = Path(tempfile.mkdtemp())
        self.db = db.Db(self.dir)
        self.db.anlage()
        SERVER[adresse] = self
        self.hoch()

    def hoch(self):
        self.an_ = True
        an = SimpleNamespace(db=self.db, host_ip=self.adresse.split(":")[0], ami=None, lock=threading.RLock(),
                             geheim=SimpleNamespace(datei=self.dir / "anlage.key"), schreiben=lambda: None,
                             daten=lambda: SimpleNamespace(leitungen=[]))
        self.r = r.Redundanz(an, self.dir, self.dir / "data", self.dir / "cisco", self.agent)
        self.r.gesund = lambda: True
        self.r.neustart = self.hoch
        self.db.sperre = self.r.sperre_db

    def setzen(self, name, wert):
        """wie eine Anfrage: nicht im Hauptfaden"""
        raus = []

        def f():
            try:
                self.db.put(name, wert)
            except r.RedundanzFehler as e:
                raus.append(e)
        t = threading.Thread(target=f)
        t.start()
        t.join()
        return not raus

    aktiv = property(lambda s: bool(s.r.z.get("aktiv")))

    def wert(self, name):
        return self.db.get(name, None)


def rufen(partner, key, aktion, daten, zeitlimit, namen=None):
    s = SERVER[partner]
    if not s.an_ or not NETZ:
        raise r.NichtErreichbar("weg")
    pfad = (r.PFAD + aktion).encode()
    k = r.versiegeln(key, pfad, {"t": Uhr.time(), "d": daten or {}})
    kopf, roh = r.oeffnen(key, pfad + k[:12], s.r.annehmen(aktion, k))
    if kopf.get("fehler"):
        raise r.RedundanzFehler(kopf["fehler"])
    return kopf, roh


_RUFEN = r._rufen
r._rufen = rufen
r.socket = SimpleNamespace(gethostbyname=lambda n: n, create_connection=lambda *a: (_ for _ in ()).throw(OSError()))


ZEUGE = None             # rand_zeuge.Zeuge: der Proxy ist dritte Stelle
OHNE_PROXY = set()       # Rollen, die den Proxy nicht erreichen


def zeuge_rufen(adresse, name, key, wer, aktion, **_):
    if wer in OHNE_PROXY or ZEUGE is None:
        raise OSError("weg")
    nonce = os.urandom(8).hex()
    k = json.dumps({"t": _zeit.time(), "nonce": nonce, "wer": wer, "aktion": aktion}).encode()
    roh, sign = ZEUGE.bearbeiten(key, k, rand_zeuge.mac(key, b"anfrage", k))
    assert sign == rand_zeuge.mac(key, b"antwort", nonce.encode(), roh)
    return json.loads(roh)


echt_rufen, r._zeuge_rufen = r._zeuge_rufen, zeuge_rufen
standort_proxy.zeuge_adresse = lambda _db: "proxy.test" if ZEUGE else ""


def laufen(sekunden):
    for _ in range(int(sekunden // 5)):
        Uhr.jetzt += 5
        for s in list(SERVER.values()):
            if s.an_:
                s.r.takt()


def paar():
    global NETZ
    NETZ = True
    SERVER.clear()
    h, z = Server("127.0.0.1:1"), Server("127.0.0.2:1")
    h.setzen("wert", "alt")
    z.r.koppeln(h.adresse, h.r.code_erzeugen(), z.adresse)
    laufen(120)
    assert h.aktiv and not z.aktiv and z.wert("wert") == "alt"
    return h, z


def test_sperre():
    h, z = paar()
    assert h.setzen("wert", "neu") and not z.setzen("wert", "falsch") and z.setzen("telrise-acme", {"a": 1})
    for pfad, zu in {"/api/anlage/anschluss": 1, "/api/auth/passwort": 1, "/api/module/fax": 1, "/api/vmapps/fax/send": 1,
                     "/api/vmapps/ivr": 1, "/client/v1/praesenz/auswahl": 1, "/client/v1/standort/koppeln": 1,
                     "/api/redundanz/umschalten": 0, "/api/dienste/update": 0, "/api/auth/login": 0, "/api/umgebung": 0,
                     "/api/acme": 0, "/api/module/sprache": 0, "/api/domains/pruefen": 0, "/client/v1/chat": 0, "/auth/local": 0,
                     "/client/v1/redundanz/status": 0}.items():
        assert z.r.sperre_anfrage("POST", pfad) == bool(zu), pfad
        assert not h.r.sperre_anfrage("POST", pfad) and not z.r.sperre_anfrage("GET", pfad)
    laufen(120)
    assert z.wert("wert") == "neu" and z.wert("telrise-acme") == {"a": 1}


def test_zeitstempel_kein_neustart():
    """Stündlich neue Zeitstempel allein starten den Server in Bereitschaft nicht neu, echte Änderungen kommen an"""
    h, z = paar()
    admins = {"ts": 1, "guids": ["a"], "verwalter": [], "fehler": ""}
    users = {"users": {}, "seen": {"x": {"name": "X", "ts": 1}}}
    h.setzen("anmeldung-ad-admins", admins)
    h.setzen("telrise-users", users)
    laufen(120)
    assert z.wert("anmeldung-ad-admins") == admins and z.wert("telrise-users") == users
    alt = z.r                                     # nach einem Neustart ist es ein neues Objekt
    h.setzen("anmeldung-ad-admins", {**admins, "ts": 3601})
    h.setzen("telrise-users", {**users, "seen": {"x": {"name": "X", "ts": 3601}}})
    laufen(300)
    assert z.r is alt and not h.r.geaendert(frisch=True)
    h.setzen("anmeldung-ad-admins", {**admins, "ts": 7201, "guids": ["a", "b"]})
    laufen(120)
    assert z.r is not alt and z.wert("anmeldung-ad-admins")["guids"] == ["a", "b"]
    alt = z.r
    h.setzen("telrise-users", {**users, "seen": {"x": {"name": "Y", "ts": 7201}}})
    laufen(120)
    assert z.r is not alt and z.wert("telrise-users")["seen"]["x"]["name"] == "Y"


def test_ausfall_und_zurueck():
    h, z = paar()
    h.an_ = False
    laufen(60)
    assert z.aktiv and z.setzen("wert", "vom zweiten")
    h.hoch()
    assert not h.aktiv and not h.setzen("wert", "x")
    laufen(300)
    assert h.aktiv and not z.aktiv
    assert h.wert("wert") == z.wert("wert") == "vom zweiten"
    n = h.setzen("wert", "wieder haupt")
    laufen(120)
    assert n and z.wert("wert") == "wieder haupt"


def test_ausfall_ohne_aenderung():
    h, z = paar()
    h.setzen("wert", "kurz vorher")               # kam nicht mehr hinüber
    h.an_ = False
    laufen(60)
    assert z.aktiv and z.wert("wert") == "alt"
    h.hoch()
    laufen(300)
    assert h.aktiv and h.wert("wert") == z.wert("wert") == "kurz vorher"


def test_beide_geaendert_sichert():
    h, z = paar()
    h.setzen("wert", "kurz vorher")
    h.an_ = False
    laufen(60)
    z.setzen("wert", "vom zweiten")
    vorher = h.agent.sicherungen
    h.hoch()
    laufen(300)
    assert h.aktiv and h.wert("wert") == z.wert("wert") == "vom zweiten" and h.agent.sicherungen == vorher + 1


def test_getrenntes_netz():
    global NETZ
    for wo in ("h", "z", "hz"):
        h, z = paar()
        NETZ = False
        laufen(60)
        assert h.aktiv and z.aktiv
        if "h" in wo:
            h.setzen("wert", "haupt")
        if "z" in wo:
            z.setzen("wert", "zweit")
        vorher = z.agent.sicherungen
        NETZ = True
        laufen(400)
        assert h.aktiv and not z.aktiv, wo
        assert h.wert("wert") == z.wert("wert") == ("zweit" if wo == "z" else "haupt"), (wo, h.wert("wert"), z.wert("wert"))
        assert z.agent.sicherungen == vorher + (wo == "hz"), wo


def mit_proxy():
    global ZEUGE
    OHNE_PROXY.clear()
    ZEUGE = rand_zeuge.Zeuge(Path(tempfile.mkdtemp()) / "stand.json", Uhr.monotonic)
    h, z = paar()
    assert h.r.zeuge_da and z.r.zeuge_da and ZEUGE.halter == "haupt" and not h.r.unbestaetigt
    return h, z


def test_proxy_getrenntes_netz():
    global NETZ, ZEUGE
    try:
        h, z = mit_proxy()
        NETZ = False                          # nur untereinander getrennt: alles bleibt, nur einer aktiv
        laufen(300)
        assert h.aktiv and not z.aktiv and h.setzen("wert", "a") and not z.setzen("wert", "b")
        OHNE_PROXY.add("haupt")               # Hauptserver ganz abgeschnitten
        laufen(25)
        assert not (h.setzen("wert", "c") and z.aktiv), "beide nehmen Änderungen an"
        laufen(60)
        assert h.aktiv and h.r.unbestaetigt and not h.setzen("wert", "c")
        assert z.aktiv and z.setzen("wert", "d")
        OHNE_PROXY.clear()                    # Proxy wieder da, der andere noch nicht
        laufen(20)
        assert not h.aktiv and z.aktiv
        h.hoch()                              # auch ein Neustart macht ihn nicht aktiv
        assert not h.aktiv
        NETZ = True
        laufen(400)
        assert h.aktiv and not z.aktiv and h.wert("wert") == z.wert("wert") == "d" and ZEUGE.halter == "haupt"
    finally:
        ZEUGE = None


def test_proxy_ausfall_server():
    global ZEUGE
    try:
        h, z = mit_proxy()
        h.an_ = False
        laufen(80)
        assert z.aktiv and z.setzen("wert", "zweit") and ZEUGE.halter == "zweit"
        h.hoch()
        laufen(300)
        assert h.aktiv and not z.aktiv and h.wert("wert") == "zweit"
        h.r.von_hand()                        # Umschalten von Hand gibt die Vergabe sofort weiter
        laufen(10)
        assert z.aktiv and ZEUGE.halter == "zweit"
    finally:
        ZEUGE = None


def test_proxy_weg():
    """Proxy und Hauptserver weg: Der Zweitserver übernimmt die Leitungen nach AUSFALL_WEB, aber ohne Änderungen"""
    global ZEUGE
    try:
        h, z = mit_proxy()
        OHNE_PROXY.update(("haupt", "zweit"))
        laufen(300)
        assert h.aktiv and not z.aktiv and h.setzen("wert", "ohne Proxy")        # Partner da: Proxy nicht nötig
        laufen(120)
        h.an_ = False
        laufen(60)
        assert not z.aktiv
        laufen(60)
        assert z.aktiv and not z.setzen("wert", "x")
        OHNE_PROXY.clear()
        laufen(60)
        assert z.aktiv and z.setzen("wert", "y")
    finally:
        ZEUGE = None


def test_zeuge_dienst():
    key, p = b"k" * 32, Path(tempfile.mkdtemp()) / "stand.json"
    uhr = [0.0]
    z = rand_zeuge.Zeuge(p, lambda: uhr[0])

    def frag(wer, aktion, n=[0], key=key, t=0, sign=None, nonce=None):
        n[0] += 1
        k = json.dumps({"t": _zeit.time() + t, "nonce": nonce or str(n[0]), "wer": wer, "aktion": aktion}).encode()
        a = z.bearbeiten(key, k, sign or rand_zeuge.mac(key, b"anfrage", k))
        return a and json.loads(a[0])["halter"]
    assert frag("zweit", "stand") == "" and frag("haupt", "halten") == "haupt" == frag("zweit", "halten")
    assert frag("zweit", "frei") == "haupt"
    assert frag("haupt", "frei", sign="ä") is None and frag("haupt", "frei", t=-100) is None and frag("x", "frei") is None
    assert frag("haupt", "stand", nonce="eins") == "haupt" and frag("haupt", "stand", nonce="eins") is None
    assert z.bearbeiten(b"", b"{}", rand_zeuge.mac(b"", b"anfrage", b"{}")) is None
    z = rand_zeuge.Zeuge(p, lambda: uhr[0])   # Neustart: Vergabe bleibt
    assert frag("zweit", "halten") == "haupt"
    uhr[0] = rand_zeuge.FRIST
    assert frag("zweit", "halten") == "zweit" and frag("zweit", "frei") == "" and frag("haupt", "halten") == "haupt"
    assert frag("zweit", "halten", key=b"n" * 32) == "zweit"                     # neu gekoppelt
    assert r.ZEUGE_HAELT < rand_zeuge.FRIST == r.ZEUGE_FRIST and r.ZEUGE_PFAD == rand_zeuge.PFAD


def test_koppeln_per_befehl():
    global WARTET
    SERVER.clear()
    h, z = Server("127.0.0.1:1"), Server("127.0.0.2:1")
    h.setzen("anmeldung", {"hash": "haupt", "pw_gen": 1})
    os.environ["WEB_PORT"] = "1"
    WARTET = lambda: [z.r.befehl_pruefen()]
    try:
        assert "unvollständig" in r.koppeln_befehl(z.dir, h.adresse, "zu-kurz")
        code = h.r.code_erzeugen()
        falsch = ("A" if code[0] != "A" else "B") + code[1:]
        assert "nicht geantwortet" not in (r.koppeln_befehl(z.dir, h.adresse, falsch) or "nicht geantwortet") and not z.r.gekoppelt
        assert "Adresse dieses Servers" in r.koppeln_befehl(z.dir, z.adresse, code)
        assert r.koppeln_befehl(z.dir, h.adresse, code) == "" and z.r.gekoppelt and h.r.gekoppelt
        assert "schon ein Server" in r.koppeln_befehl(z.dir, h.adresse, code)
        assert not list(z.dir.glob("koppeln-*"))
        WARTET = lambda: None                                   # telrise antwortet nicht: nichts bleibt liegen
        assert "nicht geantwortet" in r.koppeln_befehl(z.dir, h.adresse, code) and not list(z.dir.glob("koppeln-*"))
    finally:
        WARTET = lambda: None
        del os.environ["WEB_PORT"]
    laufen(120)
    assert z.wert("anmeldung")["hash"] == "haupt" and not z.aktiv


def test_schluessel():
    code = "A" * 43
    assert r.schluessel_teilen(f" 192.168.10.5:8080/{code[:20]}\n{code[20:]} ") == ("192.168.10.5:8080", code)
    assert r.schluessel_teilen(f"http://192.168.10.5:8080/{code}") == ("192.168.10.5:8080", code)
    for falsch in (code, "", "192.168.10.5"):
        try:
            r.schluessel_teilen(falsch)
        except r.RedundanzFehler as e:
            assert "unvollständig" in str(e)
        else:
            raise AssertionError(falsch)


def test_admin_passwort():
    h, z = paar()
    (z.dir / "einmal-passwort").write_text("x")
    assert h.setzen("anmeldung", {"hash": "neu", "pw_gen": 1})
    laufen(5)
    d = z.wert("anmeldung")
    assert d["hash"] == "neu" and d["pw_gen"] == 1 and not (z.dir / "einmal-passwort").exists()
    assert "admin" not in z.r.partner                          # nicht in der Antwort an die Oberfläche
    laufen(120)
    assert z.wert("anmeldung") == h.wert("anmeldung")          # der volle Abgleich danach stört nicht
    # verschiedene Datenbankversionen: kein Abgleich, das Passwort kommt trotzdem
    echt = h.r.status
    h.r.status = lambda: {**echt(), "db": 999}
    h.setzen("wert", "neuer")
    h.setzen("anmeldung", {"hash": "neu2", "pw_gen": 2})
    laufen(120)
    assert z.wert("anmeldung")["hash"] == "neu2" and z.wert("wert") == "alt"
    h.r.status = echt
    # Ohne Passwort am aktiven Server bleibt das hiesige; vom unveränderten Zweitserver nimmt der Hauptserver keins
    z.r.admin_uebernehmen({"aktiv": True, "admin": {}})
    h.r.admin_uebernehmen({"aktiv": True, "geaendert": False, "admin": {"hash": "alt"}})
    assert z.wert("anmeldung")["hash"] == h.wert("anmeldung")["hash"] == "neu2"
    # am Zweitserver geändert, während er aktiv ist
    h.an_ = False
    laufen(200)
    assert z.aktiv and z.setzen("anmeldung", {"hash": "neu3", "pw_gen": 3})
    h.hoch()
    laufen(10)
    assert h.wert("anmeldung")["hash"] == "neu3"


def test_von_hand():
    global WARTET
    h, z = paar()
    WARTET = lambda: [s.r.takt() for s in SERVER.values() if s.r.passiv]
    try:
        h.setzen("wert", "eben")
        h.r.von_hand()
        assert z.aktiv and not h.aktiv and z.wert("wert") == "eben"
        z.setzen("wert", "am zweiten")
        laufen(300)
        assert z.aktiv and h.wert("wert") == "am zweiten"          # gehalten, aber gespiegelt
        z.setzen("wert", "noch einmal")
        z.r.von_hand()
        assert h.aktiv and not z.aktiv and h.wert("wert") == "noch einmal"
    finally:
        WARTET = lambda: None



def test_zurueckschicken_und_domains():
    h, z = paar()
    r.socket.gethostbyname = lambda n: n
    z.dir.joinpath("data").mkdir(exist_ok=True)
    h.dir.joinpath("data").mkdir(exist_ok=True)
    z.r.nur_ein_server = h.r.nur_ein_server = lambda: ["Gigaset283", "Basis"]

    def geraete(s):
        s.r.partner_melden()
        return [x for x in s.r.partner_datei.read_text().splitlines() if x.startswith("@z ")]
    assert geraete(z) == ["@z Basis", "@z Gigaset283"] and geraete(h) == []      # nur in Bereitschaft
    assert "@b" in z.r.partner_datei.read_text().splitlines() and "@b" not in h.r.partner_datei.read_text().splitlines()
    h.an_ = False
    while not z.aktiv:
        laufen(5)
    assert "@" not in z.r.partner_datei.read_text()                               # schon beim Übernehmen, nicht erst im nächsten Takt
    h.r.umschalten(False, "Test")
    h.r.partner.update(aktiv=True, gesund=True)
    h.r.partner_zeit, h.r.partner_fehler = r.time.time(), ""
    assert geraete(h) == [] and "@b" in h.r.partner_datei.read_text()             # der andere kennt den Wechsel womöglich noch nicht
    laufen(120)
    assert z.aktiv and z.r.partner_datei and geraete(z) == []                     # selbst aktiv
    h.an_ = True
    laufen(300)
    assert h.aktiv and len(geraete(z)) == 2
    z.r.partner_fehler = "weg"
    assert geraete(z) == []                                                       # der andere antwortet nicht

    z.r.z["partner_info"] = r._info({"host": "127.0.0.1", "gw": "sip1.example.com", "sip_domain": "Example.com"})
    assert z.r.partner_domains() == ["example.com", "sip1.example.com"]
    rufe = []
    z.r.adressen_neu = lambda: None
    z.r.domains_melden()
    z.r.adressen_neu = lambda: lambda: rufe.append(1)
    z.r.domains_melden(), z.r.domains_melden()
    assert rufe == [1]                                                            # nur bei einer Änderung
    z.r.z["partner_info"] = r._info({"gw": "192.168.1.2", "sip_domain": "a b\n@m nur"})
    assert z.r.partner_domains() == []


def test_zustand_vom_anderen():
    """Bereitschaft zeigt Leitungen des aktiven, der Zweitserver die Tunnel des Hauptservers"""
    import standort_status as st
    echt, st.zustand = st.zustand, lambda *a: [{"id": 7, "tunnel": "weg"}]
    h, z = paar()
    try:
        def zeigen(s):
            for t in threading.enumerate():
                if t.name == "zustand":
                    t.join()
            s.r.an.redundanz = s.r
            return st.anzeige(s.r.an, s.dir, Uhr.time())[0]["tunnel"]
        assert zeigen(z) == "unbekannt"                       # Hauptserver da, meldet noch nichts
        for s, anmeldung in ((h, "angemeldet"), (z, "am anderen Server")):
            s.r.zustand = lambda s=s, a=anmeldung: {"leitungen": {3: a}, "verbraucht": {3: 60},
                                                   "standorte": [{"id": 7, "tunnel": "ok" if s is h else "weg"}]}
        for _ in range(4):
            laufen(10), zeigen(z)
        assert zeigen(z) == "ok" and zeigen(h) == "weg"        # der Hauptserver glaubt nur sich selbst
        assert z.r.fremd("leitungen") == {"3": "angemeldet"} and z.r.fremd("verbraucht") == {"3": 60}
        assert h.r.fremd("leitungen") is None
        h.r.zustand = lambda: 1 / 0                            # Sammeln scheitert: veraltet, nie ein Fehler beim Status
        laufen(100), zeigen(z)
        assert zeigen(z) == "unbekannt" and h.aktiv and not z.aktiv
        h.an_ = False
        laufen(120)
        assert z.aktiv and zeigen(z) == "weg" and z.r.fremd("leitungen") is None
    finally:
        st.zustand = echt


def test_https_namen():
    assert r.tls_namen({"gw": "sip.x.de", "public_url": "https://web.x.de"}) == ["sip.x.de", "web.x.de"]
    assert r.tls_namen({"gw": "", "public_url": "http://1.2.3.4:8080"}) == []
    assert r.web_adresse({"public_url": "https://web.x.de/"}, "192.168.10.5:8080") == "https://web.x.de"
    assert r.web_adresse({"public_url": "", "gw": "sip.x.de"}, "192.168.10.5:8080") == "https://sip.x.de"
    assert r.web_adresse({"public_url": ""}, "192.168.10.5:8080") == "http://192.168.10.5:8080"


def test_kurze_namen():
    from types import SimpleNamespace as N
    def namen(hier, dort):
        return r.Redundanz.namen(N(eigen=lambda: hier, z={"partner_info": dort}))
    haupt = {"host": "192.168.10.1", "gw": "telefon1.x.de", "name": "telefon1.x.de"}
    assert namen({"host": "192.168.10.2", "gw": "", "name": "telefon2.x.de"}, haupt) == ["telefon2", "telefon1"]      # noch ohne Zertifikat
    assert namen({"host": "192.168.10.2", "gw": "", "name": ""}, haupt) == ["192.168.10.2", "telefon1"]
    assert namen(haupt, {**haupt, "host": "192.168.10.2"}) == ["192.168.10.1", "192.168.10.2"]


def test_https_pause():
    import urllib.error
    import socket
    versuche, zeit, alt = [], [1000.0], (r._https_post, r.time.monotonic, r._OHNE_PROXY, r.socket)
    r.socket = socket                         # oben durch eine Attrappe ersetzt

    def scheitert(*a):
        versuche.append(zeit[0])
        raise ConnectionRefusedError()

    class Weg:
        def open(self, *a, **k):
            raise urllib.error.URLError("weg")
    try:
        r._https_post, r.time.monotonic, r._OHNE_PROXY = scheitert, lambda: zeit[0], Weg()
        for _ in range(140):
            try:
                _RUFEN("192.0.2.9:8080", b"k" * 32, "status", {}, 1, ["t.example.com"])
            except r.RedundanzFehler:
                pass
            zeit[0] += 10
        assert [b - a for a, b in zip(versuche, versuche[1:])] == [30, 60, 120, 240, 480], versuche
    finally:
        r._https_post, r.time.monotonic, r._OHNE_PROXY, r.socket = alt
        r._https_aus.clear(), r._https_pause.clear()


def test_reservierung_weiter():
    """Kalender und Outlook fragen den Hauptserver; ist der in Bereitschaft, legt der aktive Server an"""
    from flask import Flask, jsonify, request
    h, z = paar()
    rufe = []

    def app_fuer(s, name):
        app = Flask(name)
        r.register(app, s.r.an, s.r)

        @app.route("/client/v1/reservierung", methods=["GET", "POST"])
        @app.route("/client/v1/outlook/reservierung/<rid>/moderatoren", methods=["GET", "PUT"])
        def res(rid=""):
            rufe.append((name, request.method))
            if request.headers.get("Authorization") != "Bearer x":
                return jsonify(ok=False, error="Schlüssel"), 401
            return jsonify(ok=True, wo=name, rid=rid, geraet=request.args.get("device"), geheim=request.headers.get("X-Telrise-Geheim"),
                           daten=request.get_json(silent=True))
        return app.test_client()
    ch, cz = app_fuer(h, "haupt"), app_fuer(z, "zweit")
    k, p = {"Authorization": "Bearer x", "X-Telrise-Geheim": "g"}, "/client/v1/reservierung?device=Mac%20mini"
    assert ch.post(p, json={"raum": "808"}, headers=k).json["wo"] == "haupt"
    assert cz.post(p, json={"raum": "808"}, headers=k).json == {"ok": True, "wo": "haupt", "rid": "", "geraet": "Mac mini", "geheim": "g",
                                                                "daten": {"raum": "808"}}
    assert cz.get(p, headers=k).json["wo"] == "zweit"                       # Räume kennt jeder selbst
    m = "/client/v1/outlook/reservierung/0123456789abcdef/moderatoren"
    assert cz.get(m, headers=k).json["wo"] == "haupt" and cz.put(m, json={}, headers=k).json["rid"] == "0123456789abcdef"
    a = cz.post(p, json={}, headers={"Authorization": "Bearer falsch"})
    assert a.status_code == 401 and rufe[-1] == ("haupt", "POST")
    assert cz.post(p, data=b"x" * 70000, headers=k).status_code == 413
    n = len(rufe)
    h.r.merken(aktiv=False)                                                 # keiner aktiv: kein Hin und Her
    assert cz.post(p, json={}, headers=k).status_code == 409 and len(rufe) == n
    h.r.merken(aktiv=True)
    z.r.merken(partner_info={**(z.r.z.get("partner_info") or {}), "gw": "sip.haupt.example"})
    alt = z.r.partner, z.r.partner_zeit, z.r.partner_fehler
    z.r.partner, z.r.partner_zeit, z.r.partner_fehler = {"aktiv": True, "gesund": True}, Uhr.time(), ""
    assert z.r.webinar_ziel() == ({"host": z.r.z["partner_info"]["host"], "name": "sip.haupt.example"} if z.r.passiv else None)
    z.r.partner_fehler = "weg"
    assert z.r.webinar_ziel() is None
    z.r.partner, z.r.partner_zeit, z.r.partner_fehler = alt
    assert z.r.link_name() == "sip.haupt.example" and h.r.link_name() != "sip.haupt.example"


def test_dienste_am_anderen():
    """Auswahl des Servers in „Dienste und Updates“: Aufrufe gehen an den Agenten des anderen, vor einem Update übergibt er"""
    from flask import Flask
    import dienste
    h, z = paar()
    rufe, alt = [], dienste.Client.aufruf
    dienste.Client.aufruf = lambda self, methode, pfad, daten=None, zeitlimit=0: rufe.append((self.token, methode, pfad, daten)) or {"version": self.token}

    def app_fuer(s, name):
        app = Flask(name)
        r.register(app, s.r.an, s.r)
        dienste.register(app, "http://agent", name)
        return app.test_client()
    ch, cz = app_fuer(h, "haupt"), app_fuer(z, "zweit")
    try:
        assert cz.get("/api/dienste").json["status"]["version"] == "zweit" and cz.get("/api/dienste").json["server"]
        assert cz.get("/api/dienste/partner").json["status"]["version"] == "haupt"
        assert ch.get("/api/dienste/partner/versionen?frisch=1").json["ok"] and rufe[-1][:3] == ("zweit", "GET", "/versionen?frisch=1")
        n = len(rufe)
        for methode, pfad in (("GET", "wartung"), ("POST", "wartung/jetzt"), ("GET", "sicherungen/20261228-030000-abc.tar.gz"), ("POST", "../auth/passwort")):
            assert cz.open(f"/api/dienste/partner/{pfad}", method=methode, json={}).status_code in (404, 405), pfad
        assert cz.post("/api/dienste/partner/update", json={"version": "main"}).status_code == 400 and len(rufe) == n
        laufen(120)
        assert h.aktiv and not z.aktiv
        assert cz.post("/api/dienste/partner/update", json={"version": "b" * 40}).json["ok"]
        assert rufe[-1] == ("haupt", "POST", "/update", {"version": "b" * 40}) and z.aktiv and not h.aktiv
        aktion = h.r.aktionen.pop("dienste")                                # ältere Version drüben
        a = cz.get("/api/dienste/partner")
        assert a.status_code == 409 and a.json["veraltet"]
        h.r.aktionen["dienste"] = aktion
        h.an_ = False
        assert cz.get("/api/dienste/partner").status_code == 503
    finally:
        dienste.Client.aufruf = alt


if __name__ == "__main__":
    for n, f in list(globals().items()):
        if n.startswith("test_"):
            f()
            print("ok", n)

