"""Redundanz: Nur der aktive Server nimmt Änderungen an; was am Zweitserver geändert wurde, kommt zum Hauptserver zurück.
Zwei Server im selben Prozess mit gestellter Uhr, ohne Netz, Asterisk und Agent."""
import sys
import tempfile
import threading
import time as _zeit
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import os  # noqa: E402

os.environ["REDUNDANZ_TEST"] = "1"
import db  # noqa: E402
import redundanz as r  # noqa: E402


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


def rufen(partner, key, aktion, daten, zeitlimit):
    s = SERVER[partner]
    if not s.an_ or not NETZ:
        raise r.NichtErreichbar("weg")
    pfad = (r.PFAD + aktion).encode()
    k = r.versiegeln(key, pfad, {"t": Uhr.time(), "d": daten or {}})
    kopf, roh = r.oeffnen(key, pfad + k[:12], s.r.annehmen(aktion, k))
    if kopf.get("fehler"):
        raise r.RedundanzFehler(kopf["fehler"])
    return kopf, roh


r._rufen = rufen
r.socket = SimpleNamespace(create_connection=lambda *a: (_ for _ in ()).throw(OSError()))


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
    assert h.setzen("wert", "neu") and not z.setzen("wert", "falsch") and z.setzen("cme-acme", {"a": 1})
    for pfad, zu in {"/api/anlage/anschluss": 1, "/api/auth/passwort": 1, "/api/module/fax": 1, "/api/vmapps/fax/send": 1,
                     "/api/vmapps/ivr": 1, "/client/v1/praesenz/auswahl": 1, "/client/v1/standort/koppeln": 1,
                     "/api/redundanz/umschalten": 0, "/api/dienste/update": 0, "/api/auth/login": 0, "/api/umgebung": 0,
                     "/api/acme": 0, "/api/module/sprache": 0, "/api/domains/pruefen": 0, "/client/v1/chat": 0, "/auth/local": 0,
                     "/client/v1/redundanz/status": 0}.items():
        assert z.r.sperre_anfrage("POST", pfad) == bool(zu), pfad
        assert not h.r.sperre_anfrage("POST", pfad) and not z.r.sperre_anfrage("GET", pfad)
    laufen(120)
    assert z.wert("wert") == "neu" and z.wert("cme-acme") == {"a": 1}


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


if __name__ == "__main__":
    for n, f in list(globals().items()):
        if n.startswith("test_"):
            f()
            print("ok", n)
