"""Automatisches Update des zentralen Push-Dienstes: Auswahl der Version, Zeitfenster, Schalter (push_update.py)."""
import json, os, sys, tempfile, time
from pathlib import Path

T = Path(tempfile.mkdtemp())
os.environ.update(UPDATE_DIR=str(T / "u"), UPDATE_WUNSCH=str(T / "w.json"), UPDATE_STAND=str(T / "s.json"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "kamailio"))
import push_update as p

A, B, C = "a" * 40, "b" * 40, "c" * 40
assert p.fenster("") == (120, 300) == p.fenster("Unsinn") and p.fenster("23:30-1:00") == (1410, 60)
um = lambda h, m=0: time.mktime((2026, 12, 23, h, m, 0, 0, 0, -1))
assert p.im_fenster((120, 300), um(2)) and not p.im_fenster((120, 300), um(5)) and not p.im_fenster((120, 300), um(20))
assert p.im_fenster((1410, 60), um(23, 45)) and p.im_fenster((1410, 60), um(0, 30)) and not p.im_fenster((1410, 60), um(12))
assert p.im_fenster((0, 0), um(12))

# neueste: C noch ohne Images, nie älter als die laufende
bilder = {A, B}
p.commits = lambda: [C, B, A]
p.image_da = lambda i, sha: sha in bilder
assert p.neueste(A) == B and p.neueste(B) == B and p.neueste(C) == C and p.neueste("d" * 40) == B
bilder = set()
assert p.neueste("d" * 40) == "d" * 40
bilder = {A, B}

lauf, getan = [A], []
p.ru.behaelter = lambda n: {"Config": {"Image": "x/y:" + lauf[0]}}
offen = [False]
p.im_fenster = lambda f: offen[0]


class U(p.Updater):
    def aktualisieren(self, alt, neu):
        getan.append((alt, neu))
        if kaputt[0]:
            raise p.Fehler("zurueck", "x")
        lauf[0] = neu


kaputt = [False]
u = U()
stand = lambda: json.loads((T / "s.json").read_text())
wunsch = lambda **d: (T / "w.json").write_text(json.dumps(d))
u.runde(); assert stand()["stand"] == "wartet_zeit" and stand()["ziel"] == B and not getan
assert (T / "s.json").stat().st_mode & 0o777 == 0o644
offen[0] = True; wunsch(auto=False)
u.runde(); assert stand()["stand"] == "aus" and not getan
kaputt[0] = True; wunsch(auto=True)
u.runde(); assert stand()["stand"] == "zurueck" and len(getan) == 1
u.runde(); assert len(getan) == 1, "Pause nach einem Fehler"
offen[0] = kaputt[0] = False; wunsch(auto=False, jetzt=5)
u.runde(); assert getan[-1] == (A, B) and stand()["stand"] == "aktuell" and stand()["version"] == B
u.runde(); assert len(getan) == 2 and stand()["stand"] == "aktuell"


# GitHub nicht erreichbar: kein Sturm von Anfragen, kein Update
def weg():
    fragen.append(1); raise OSError
fragen = []; p.commits = weg; lauf[0] = A; offen[0] = True; wunsch(auto=True, jetzt=5)
for _ in range(3):
    try: u.runde()
    except p.Fehler as e: assert e.code == "netz"
assert len(fragen) == 1 and len(getan) == 2
print("ok")
