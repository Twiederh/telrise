"""Voicemails auf beiden Servern gleich: zwei Server im selben Prozess mit echten Ordnern, ohne Netz und Asterisk."""
import base64
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import nachrichten  # noqa: E402
import redundanz  # noqa: E402
import voicemail_abgleich as v  # noqa: E402

v.BESTAETIGT = v.RUHIG = 0
NETZ = True
KEY = [b"k" * 32]
NR = [0]


class Server:
    def __init__(self, rolle):
        self.dir = Path(tempfile.mkdtemp())
        self.spool = self.dir / "spool"
        self.box = self.spool / "default" / "21"
        self.box.mkdir(parents=True)
        self.hoert, self.neu_geladen, self.lampen = set(), 0, 0
        self.db = sqlite3.connect(":memory:")
        self.db.execute("CREATE TABLE postfach (nummer TEXT)")
        self.db.execute("INSERT INTO postfach VALUES ('21')")
        self.red = SimpleNamespace(z={"schluessel": base64.b64encode(KEY[0]).decode()}, rolle=rolle, gekoppelt=True, aktionen={},
                                   voicemail=None, neustart=lambda: None, rufen=self.rufen)
        ami = SimpleNamespace(run=lambda *a: [{}], command=lambda _c: "\n".join(
            f"PJSIP/x!c!e!1!Up!VoiceMailMain!{b}@default,s!1!!!3!0!x" for b in self.hoert))
        self.an = SimpleNamespace(spool=self.spool, dir=self.dir, lock=threading.RLock(), offen=set(), ami=ami, schreiben=self.schreiben,
                                  lampe=SimpleNamespace(alle=self.lampe), db=SimpleNamespace(anlage=lambda: self.db))
        self.start()

    def start(self):
        self.a = v.Abgleich(self.an, self.red)
        self.a.laden()

    def schreiben(self):
        self.neu_geladen += 1

    def lampe(self):
        self.lampen += 1

    def rufen(self, aktion, d=None, zeitlimit=4):
        if not NETZ:
            raise redundanz.NichtErreichbar("weg")
        if aktion not in self.er.red.aktionen:
            raise redundanz.RedundanzFehler("Unbekannt.")
        x = dict(self.er.red.aktionen[aktion](d or {}))
        return x, x.pop("_roh", b"")

    # was Asterisk tut
    def nachricht(self, ordner="INBOX", bild=False, box="21"):
        NR[0] += 1
        p = self.spool / "default" / box / ordner
        p.mkdir(parents=True, exist_ok=True)
        n = len(list(p.glob("msg*.txt")))
        i = f"{1766600000 + NR[0]}-{NR[0]:08x}"
        (p / f"msg{n:04d}.wav").write_bytes(b"ton" + i.encode() * 1000)
        if bild:
            (p / f"msg{n:04d}.h264").write_bytes(b"bild" + i.encode())
        (p / f"msg{n:04d}.txt").write_text(f"[message]\ncallerid=\"Anna\" <30>\norigtime={1766600000 + NR[0]}\nmsg_id={i}\nduration=5\n")
        return i

    def liste(self, box="21"):
        """{msg_id: Ordner}, prüft Nummern ohne Lücke und dass der Ton zur Nachricht gehört"""
        out = {}
        for o in v.ORDNER:
            p = self.spool / "default" / box / o
            if p.is_dir():
                st = sorted(f.stem for f in p.glob("msg*.txt"))
                assert st == [f"msg{i:04d}" for i in range(len(st))], st
                assert {f.stem for f in p.glob("msg*")} <= set(st) and not list(p.glob(".lock*"))
                for s in st:
                    i = nachrichten.read_msg(p / f"{s}.txt")["msg_id"]
                    assert (p / f"{s}.wav").read_bytes() == b"ton" + i.encode() * 1000
                    assert i not in out
                    out[i] = o
        return out

    def weg(self, i, nach=None, box="21"):
        for txt in (self.spool / "default" / box).glob("*/msg*.txt"):
            if nachrichten.read_msg(txt)["msg_id"] == i:
                if nach:
                    z = txt.parent.parent / nach
                    z.mkdir(exist_ok=True)
                    n = len(list(z.glob("msg*.txt")))
                    for f in txt.parent.glob(txt.stem + ".*"):
                        shutil.copy(f, z / f"msg{n:04d}{f.suffix}")
                for f in list(txt.parent.glob(txt.stem + ".*")):
                    f.unlink()
                nachrichten.resequence(txt.parent)
                return
        raise AssertionError(i)


def paar():
    global NETZ
    NETZ = True
    h, z = Server("haupt"), Server("zweit")
    h.er, z.er = z, h
    return h, z


def laufen(h, z, n=5):
    for _ in range(n):
        for s in (h, z):
            s.a.takt()


def gleich(h, z, soll):
    laufen(h, z)
    assert h.liste() == z.liste() == soll, (h.liste(), z.liste(), soll)
    assert h.a.zustand == z.a.zustand == "gleich" and not list(h.a.ablage.glob("*"))


def test_nachrichten():
    h, z = paar()
    a, b, c = h.nachricht(), z.nachricht("Old"), h.nachricht(bild=True)
    gleich(h, z, {a: "INBOX", b: "Old", c: "INBOX"})
    assert len(list(z.box.glob("INBOX/*.h264"))) == 1 and h.lampen and z.lampen
    h.weg(a, "Old")
    gleich(h, z, {a: "Old", b: "Old", c: "INBOX"})
    z.weg(a, "INBOX")                         # wieder neu
    z.weg(b, "Work")
    gleich(h, z, {a: "INBOX", b: "Work", c: "INBOX"})
    z.weg(c)
    d = h.nachricht()
    gleich(h, z, {a: "INBOX", b: "Work", d: "INBOX"})
    h.weg(a)
    h.weg(d)
    z.weg(b)
    gleich(h, z, {})


def test_ausfall_und_gleichzeitig():
    global NETZ
    h, z = paar()
    a, b, c, d = (h.nachricht() for _ in range(4))
    gleich(h, z, {x: "INBOX" for x in (a, b, c, d)})
    NETZ = False
    e = z.nachricht()
    h.weg(a, "Old"), z.weg(a, "Work")         # verschieden verschoben: gehört gilt
    h.weg(b), z.weg(b, "Old")                 # gelöscht gilt
    z.weg(c), h.weg(d)
    laufen(h, z)
    assert h.a.zustand == "weg"
    h.start()                                 # Neustart von telrise, Merkliste bleibt
    NETZ = True
    gleich(h, z, {a: "Old", e: "INBOX"})


def test_abhoeren():
    h, z = paar()
    a, b = h.nachricht(), h.nachricht()
    gleich(h, z, {a: "INBOX", b: "INBOX"})
    z.hoert = {"21"}
    h.weg(a)
    h.weg(b, "Old")
    c = h.nachricht()
    laufen(h, z)
    assert z.liste() == {a: "INBOX", b: "INBOX", c: "INBOX"} and z.a.zustand == "offen" and z.a.offen
    z.hoert = set()
    gleich(h, z, {b: "Old", c: "INBOX"})


def test_leerer_spool():
    for wer in (0, 1):
        for alles in (False, True):           # nur das Postfach oder das ganze Volume weg
            p = h, z = paar()
            a, b = h.nachricht(), h.nachricht("Old")
            (h.box / v.PIN).write_text("[general]\npassword=4711\n")
            (h.box / "unavail.wav").write_bytes(b"gruss")
            gleich(h, z, {a: "INBOX", b: "Old"})
            shutil.rmtree(p[wer].spool if alles else p[wer].box)
            p[wer].spool.mkdir(exist_ok=True)
            p[wer].start()
            gleich(h, z, {a: "INBOX", b: "Old"})
            for s in p:
                assert "4711" in (s.box / v.PIN).read_text() and (s.box / "unavail.wav").read_bytes() == b"gruss"


def test_zurueckgespielt():
    """Eine ältere Sicherung des Spools: Was danach geschah, kommt vom anderen Server"""
    h, z = paar()
    a, b = h.nachricht(), h.nachricht()
    gleich(h, z, {a: "INBOX", b: "INBOX"})
    shutil.copytree(h.spool, h.dir / "alt")
    h.weg(a), h.weg(b, "Old")
    c = h.nachricht()
    gleich(h, z, {b: "Old", c: "INBOX"})
    shutil.rmtree(h.spool)
    (h.dir / "alt").rename(h.spool)
    h.start()
    gleich(h, z, {b: "Old", c: "INBOX"})


def test_pin_und_begruessung():
    h, z = paar()
    (h.box / v.PIN).write_text("haupt")       # erstes Zusammentreffen: Hauptserver
    (z.box / v.PIN).write_text("zweit")
    (z.box / "busy.wav").write_bytes(b"nur hier")
    (h.box / "unavail.tmp.wav").write_bytes(b"unfertig")
    laufen(h, z)
    lies = lambda s, n: (s.box / n).read_text() if (s.box / n).exists() else None  # noqa: E731
    assert lies(h, v.PIN) == lies(z, v.PIN) == "haupt" and z.neu_geladen == 1 and not h.neu_geladen
    assert v.PIN and "mailboxes.conf" in z.an.offen
    assert lies(h, "busy.wav") == "nur hier" and not (z.box / "unavail.tmp.wav").exists()
    (z.box / v.PIN).write_text("am zweiten geändert")
    (z.box / "busy.wav").unlink()
    laufen(h, z)
    assert lies(h, v.PIN) == "am zweiten geändert" and lies(h, "busy.wav") is None and h.neu_geladen == 1
    (h.box / v.PIN).unlink()                  # neue PIN in telrise
    laufen(h, z)
    assert lies(z, v.PIN) is None and z.neu_geladen == 2

    h, z = paar()                             # nur der Zweitserver kennt eine PIN von früher: gilt nicht
    (z.box / v.PIN).write_text("alt")
    laufen(h, z)
    assert lies(h, v.PIN) is lies(z, v.PIN) is None


def test_neu_gekoppelt():
    h, z = paar()
    a, b = h.nachricht(), h.nachricht()
    for t in ("1", "2", "3"):
        (z.box / v.PIN).write_text(t)
        laufen(h, z)
    h.red.gekoppelt = z.red.gekoppelt = False
    laufen(h, z, 1)
    h.weg(a)
    (h.box / v.PIN).write_text("allein")
    for s in (h, z):
        s.red.z["schluessel"] = base64.b64encode(b"n" * 32).decode()
        s.red.gekoppelt = True
    gleich(h, z, {b: "INBOX"})
    assert (z.box / v.PIN).read_text() == "allein"


def test_nummer_geaendert_und_geloescht():
    h, z = paar()
    a = h.nachricht()
    gleich(h, z, {a: "INBOX"})
    h.box.rename(h.spool / "default" / "31")
    h.db.execute("UPDATE postfach SET nummer = '31'")
    laufen(h, z)
    assert z.liste() == {a: "INBOX"}          # Einstellungen noch nicht übertragen: hier noch nicht löschen
    z.db.execute("UPDATE postfach SET nummer = '31'")
    laufen(h, z)
    assert not z.liste() and z.liste("31") == h.liste("31") == {a: "INBOX"}
    (h.spool / "default" / "31").rename(h.box)                                    # und zurück
    for s in (h, z):
        s.db.execute("UPDATE postfach SET nummer = '21'")
    gleich(h, z, {a: "INBOX"})
    (h.box / "temp.wav").write_bytes(b"x")
    laufen(h, z)
    for s in (h, z):
        s.db.execute("DELETE FROM postfach")
    shutil.rmtree(h.box)
    laufen(h, z)
    assert not z.liste() and not (z.box / "temp.wav").exists() and not h.box.exists()


def test_voll_und_sperre():
    h, z = paar()
    alle = [h.nachricht() for _ in range(3)]
    v.VOLL = 2
    try:
        laufen(h, z)
        assert len(z.liste()) == 2 and z.a.voll and z.a.zustand == "offen"
        h.weg(alle[0])
        gleich(h, z, {x: "INBOX" for x in alle[1:]})
        assert not z.a.voll
    finally:
        v.VOLL = 100
    (z.box / "INBOX" / ".lock").write_bytes(b"")                                  # Asterisk arbeitet gerade
    h.weg(alle[1])
    h.a.takt(), h.a.takt(), z.a.takt()
    assert len([*z.box.glob("INBOX/msg*.txt")]) == 2 and (z.box / "INBOX" / ".lock").exists()
    (z.box / "INBOX" / ".lock").write_bytes(v.MARKE)                              # Rest von telrise
    z.start()
    gleich(h, z, {alle[2]: "INBOX"})


def test_kaputte_datei():
    """Nach einem Absturz leere .txt: nichts als gelöscht melden"""
    h, z = paar()
    a, b = h.nachricht(), h.nachricht()
    gleich(h, z, {a: "INBOX", b: "INBOX"})
    (h.box / "INBOX" / "msg0001.txt").write_text("")
    laufen(h, z)
    assert z.liste() == {a: "INBOX", b: "INBOX"}


def test_aeltere_fassung_und_pruefung():
    h, z = paar()
    a = h.nachricht()
    z.red.aktionen.clear()
    laufen(h, z)
    assert h.a.zustand == "alt" and h.liste() == {a: "INBOX"}
    for d in ({"box": "../21", "k": "1-00000000.00000000"}, {"box": "21", "name": "../x"}, {"box": "21", "k": "../../x"},
              {"box": "21", "name": "secret.conf.tmp"}, {}):
        for f in (h.a.a_info, h.a.a_datei):
            try:
                f(d)
            except redundanz.RedundanzFehler:
                continue
            raise AssertionError(d)
    x = v._pruefen({"kopplung": "x", "neu": False, "boxen": {"..": {}, "21": {
        "n": {"1-0000000a.0000000b": ["INBOX", 1], "2-0000000a.0000000b": ["../x", 1], "../3": ["Old", 1]}, "w": {"x": 1},
        "d": {"../y": ["", 1], v.PIN: ["", 1], "busy.wav": ["zz", 1]}}}})
    assert x["boxen"] == {"21": {"n": {"1-0000000a.0000000b": ["INBOX", 1]}, "w": {}, "d": {v.PIN: ["", 1]}}}


def test_viele_durcheinander():
    """Zufällige Änderungen an beiden Servern, auch getrennt: am Ende gleich, nichts Ungelöschtes verloren"""
    global NETZ
    import random
    r = random.Random(7)
    h, z = paar()
    da, geloescht = set(), set()
    for runde in range(40):
        NETZ = r.random() < 0.6
        for s in (h, z):
            for _ in range(r.randrange(3)):
                l = list(s.liste())
                was = r.random()
                if was < 0.45 or not l:
                    da.add(s.nachricht())
                elif was < 0.8:
                    i = r.choice(l)
                    nach = r.choice([o for o in ("INBOX", "Old", "Work") if o != s.liste()[i]])
                    s.weg(i, nach)
                else:
                    i = r.choice(l)
                    geloescht.add(i)
                    s.weg(i)
        laufen(h, z, r.randrange(3))
        if r.random() < 0.2:
            r.choice((h, z)).start()
    NETZ = True
    laufen(h, z, 8)
    assert h.liste() == z.liste() and da - geloescht <= set(h.liste()), (h.liste(), z.liste())


if __name__ == "__main__":
    for n, f in list(globals().items()):
        if n.startswith("test_"):
            t = time.time()
            f()
            print("ok", n, f"{time.time() - t:.1f} s")
