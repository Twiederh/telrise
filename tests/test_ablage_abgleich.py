"""Chats, Faxe und Aufnahmen auf beiden Servern gleich: zwei Server im selben Prozess, ohne Netz und Asterisk."""
import json
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import ablage_abgleich as ab  # noqa: E402
import chat  # noqa: E402
import chat_abgleich as ca  # noqa: E402
import redundanz  # noqa: E402

ab.FREI = 0
NETZ = True
UHR = [1766700000.0]


def uhr():
    UHR[0] += 1
    return UHR[0]


class Server:
    def __init__(self, rolle, gekoppelt=True):
        self.dir = Path(tempfile.mkdtemp())
        self.red = SimpleNamespace(z={"schluessel": "x"}, rolle=rolle, gekoppelt=gekoppelt, aktionen={}, rufen=self.rufen)
        self.gemeldet, self.geweckt, self.ergebnis = [], 0, []
        self.c = chat.Chat(self.dir / "chat.db", uhr)
        self.app = SimpleNamespace(config={
            "CHAT": self.c, "CHAT_TAGE": lambda: 90, "CHAT_EREIGNIS": self.gemeldet.append, "XMPP": SimpleNamespace(wecken=self.wecken),
            "FAX": {"auftrag": self.auftrag}})
        self.start()

    def start(self):
        self.ca = ca.Abgleich(self.app, self.red)
        self.rec, self.fax, self.out = self.dir / "rec", self.dir / "fax", self.dir / "fax" / "out"
        self.ab = ab.Abgleich(self.app, self.red, self.rec, self.fax, self.out)
        self.ab.laden()

    def wecken(self):
        self.geweckt += 1

    def auftrag(self, jid):
        p = self.out / f"{jid}.json"
        p.write_text(json.dumps({**json.loads(p.read_text()), "status": "SUCCESS"}))
        (self.out / f"{jid}.result").unlink()

    def rufen(self, aktion, d=None, zeitlimit=4):
        if not NETZ:
            raise redundanz.NichtErreichbar("weg")
        if aktion not in self.er.red.aktionen:
            raise redundanz.RedundanzFehler("Unbekannt.")
        x = dict(self.er.red.aktionen[aktion](d or {}))
        roh = x.pop("_roh", b"")
        return json.loads(json.dumps(x)), roh

    def bild(self):
        """Inhalt aller drei Ablagen"""
        return {str(p.relative_to(self.dir)): p.read_bytes() for o in (self.rec, self.fax, self.out) if o.is_dir()
                for p in o.iterdir() if p.is_file()}

    def aufnahme(self, k, status="ok", text=""):
        self.rec.mkdir(exist_ok=True)
        (self.rec / f"{k}.mp3").write_bytes(b"ton" + k.encode() * 1000)
        (self.rec / f"{k}.json").write_text(json.dumps({"start": 1, "transcript_status": status, "transcript": text}))

    def zeilen(self):
        return [tuple(r) for r in self.c._c.execute("SELECT id,von,an,text,zugestellt,gelesen,fehler FROM nachricht ORDER BY id")]


def paar(gekoppelt=True):
    global NETZ
    NETZ = True
    h, z = Server("haupt", gekoppelt), Server("zweit", gekoppelt)
    h.er, z.er = z, h
    return h, z


def laufen(h, z, was="ab", n=6):
    for _ in range(n):
        for s in (h, z):
            getattr(s, was).takt()


def gleich(h, z):
    laufen(h, z)
    assert h.bild() == z.bild(), (sorted(h.bild()), sorted(z.bild()))
    assert h.ab.zustand == z.ab.zustand == "gleich" and not list(h.dir.rglob("neu-*")) and not list(z.dir.rglob("neu-*"))
    return sorted(h.bild())


def test_ablage():
    h, z = paar()
    h.aufnahme("20261225-100000-aaaaaa")
    z.aufnahme("20261225-100001-bbbbbb")
    z.fax.mkdir(exist_ok=True)
    (z.fax / "20261225-100002-1.pdf").write_bytes(b"%PDF" * 9)
    (z.fax / "20261225-100002-1.json").write_text('{"status": "SUCCESS"}')
    assert len(gleich(h, z)) == 6
    # Abschrift noch in Arbeit: wartet; fertig: kommt
    h.aufnahme("20261225-100003-cccccc", "pending")
    laufen(h, z)
    assert not (z.rec / "20261225-100003-cccccc.json").exists()
    h.aufnahme("20261225-100003-cccccc", "ok", "Hallo")
    gleich(h, z)
    # am Server gelöscht, der sie bekam
    for p in z.rec.glob("*aaaaaa*"):
        p.unlink()
    assert not [f for f in gleich(h, z) if "aaaaaa" in f]


def test_ablage_ausfall():
    global NETZ
    h, z = paar()
    h.aufnahme("20261225-100000-aaaaaa")
    gleich(h, z)
    NETZ = False
    z.aufnahme("20261225-110000-dddddd")
    h.aufnahme("20261225-100000-aaaaaa", "ok", "später")
    laufen(h, z)
    assert h.ab.zustand == "weg"
    NETZ = True
    assert len(gleich(h, z)) == 4 and b"sp" in z.bild()["rec/20261225-100000-aaaaaa.json"]
    # Ordner samt Merkliste verloren: alles wird geholt, nichts beim anderen gelöscht
    import shutil
    shutil.rmtree(h.rec)
    h.start()
    assert len(gleich(h, z)) == 4
    # Neustart mit Merkliste: kein erneutes Übertragen, nichts gelöscht
    z.start()
    assert len(gleich(h, z)) == 4


def test_fax_senden():
    h, z = paar()
    h.out.mkdir(parents=True, exist_ok=True)
    k = "20261225100000abcdef"
    (h.out / f"{k}.pdf").write_bytes(b"%PDF")
    (h.out / f"{k}.tif").write_bytes(b"II")
    (h.out / f"{k}.json").write_text(json.dumps({"id": k, "status": "calling"}))
    laufen(h, z)
    assert not z.bild()                      # läuft noch
    (h.out / f"{k}.result").write_text("SUCCESS|1||")
    assert gleich(h, z) == [f"fax/out/{k}.{e}" for e in ("json", "pdf", "tif")]


def test_boese_liste():
    d = {x: {"n": {"../x": ["a" * 64, 1], ".status": ["a" * 64, 1], "ok": ["a" * 64, 1], "x": ["kurz", 1]}, "w": {"a/b": 1, "c": "1"}} for x in "rfo"}
    assert ab._pruefen(d)["r"] == {"n": {"ok": ["a" * 64, 1]}, "w": {}}


def chat_gleich(h, z):
    laufen(h, z, "ca", 3)
    assert h.zeilen() == z.zeilen(), (h.zeilen(), z.zeilen())
    assert h.ca.zustand == z.ca.zustand == "gleich"
    sh, sz = h.c.stand, z.c.stand
    laufen(h, z, "ca", 3)
    assert (h.c.stand, z.c.stand) == (max(sh, sz),) * 2      # schaukelt sich nicht auf
    return h.zeilen()


def test_chat():
    h, z = paar()
    a = h.c.senden("21", "22", "eins")
    b = z.c.senden("22", "21", "zwei")
    assert a["id"] % 2 == 0 and b["id"] % 2 == 1
    assert len(chat_gleich(h, z)) == 2
    assert {"21", "22"} <= set(z.gemeldet[-1])
    z.c.abholen("22", 0)
    h.c.gelesen("21", "22", 99)
    x = chat_gleich(h, z)
    assert all(r[4] for r in x) and [bool(r[5]) for r in x if r[1] == "22"] == [True]


def test_chat_vor_dem_koppeln():
    """Beide Server haben schon Nachrichten mit denselben ids"""
    h, z = paar(False)
    for i in range(3):
        h.c.senden("21", "22", f"h{i}")
        z.c.senden("21", "22", f"z{i}")
    for s in (h, z):
        s.red.gekoppelt = True
    x = chat_gleich(h, z)
    assert [r[3] for r in x[:3]] == ["h0", "h1", "h2"] and {r[3] for r in x} == {"h0", "h1", "h2", "z0", "z1", "z2"}
    neu = [h.c.senden("21", "22", "a")["id"], z.c.senden("21", "22", "b")["id"]]
    assert len(set(neu)) == 2 and min(neu) > x[-1][0]
    assert len(chat_gleich(h, z)) == 8


def test_chat_ausfall():
    """Eine App wechselt mit ihrem Stand zum anderen Server und zurück und verpasst nichts"""
    global NETZ
    h, z = paar()
    h.c.senden("21", "22", "vorher")
    chat_gleich(h, z)
    seit = h.c.abholen("22", 0)["stand"]
    NETZ = False
    z.red.beim_aktivieren()
    z.c.senden("21", "22", "im Ausfall")
    a = z.c.abholen("22", seit)
    assert "im Ausfall" in [m["text"] for m in a["nachrichten"]]
    NETZ = True
    chat_gleich(h, z)
    h.red.beim_aktivieren()
    h.c.senden("21", "22", "danach")
    assert "danach" in [m["text"] for m in h.c.abholen("22", a["stand"])["nachrichten"]]


def test_chat_loeschen_und_nummer():
    h, z = paar()
    m = h.c.senden("21", "22", "x")
    chat_gleich(h, z)
    z.c.loeschen("22", "21", "papierkorb", m["id"])
    chat_gleich(h, z)
    assert h.c.loeschungen("22")[0]["21"]["bis"] == m["id"]
    h.c.loeschen("22", "21", "zurueck")
    chat_gleich(h, z)
    assert not z.c.loeschungen("22")[0]
    for n, mit in (("22", "21"), ("21", "22")):
        h.c.loeschen(n, mit, "papierkorb", m["id"])
        h.c.loeschen(n, mit, "endgueltig")
    assert chat_gleich(h, z) == []
    h.c.senden("21", "22", "y")
    chat_gleich(h, z)
    h.c.umnummerieren("21", "31")
    assert chat_gleich(h, z)[0][1] == "31"


def test_chat_nach_draussen():
    """Nur der Hauptserver hat den Rand-Proxy: Was am Zweitserver wartet, stellt er zu, genau einmal"""
    h, z = paar()
    z.c.senden("21", "a@example.net", "hinaus", "b@example.org")
    chat_gleich(h, z)
    assert h.geweckt and [x["text"] for x in h.c.ausgang()] == ["hinaus"] and not z.c.ausgang()
    h.c.ausgang(bis=99)
    chat_gleich(h, z)
    assert not h.c.ausgang() and not z.c.ausgang()


def test_chat_datei_verloren():
    h, z = paar()
    for i in range(1200):
        h.c.senden("21", "22", str(i))
    chat_gleich(h, z)
    h.c = h.app.config["CHAT"] = chat.Chat(h.dir / "neu.db", uhr)
    h.start()
    assert len(chat_gleich(h, z)) == 1200


if __name__ == "__main__":
    for name, f in list(globals().items()):
        if name.startswith("test_"):
            f()
            print("ok", name)
