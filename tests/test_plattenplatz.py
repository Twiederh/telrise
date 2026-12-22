"""Mail bei voller Platte (plattenplatz.py)"""
import os, sys, tempfile
from collections import namedtuple
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import plattenplatz as P

B = namedtuple("B", "total used free")
T = Path(tempfile.mkdtemp())
stand, mails, kaputt = [0], [], [False]


class Db:
    def get(self, n, d): return {"meldung_an": "admin@example.com"} if n == "push-zentrale" else d
    def put(self, *_a): raise AssertionError("DB darf nicht geschrieben werden")


def senden(an, betreff, text):
    if kaputt[0]:
        raise OSError("SMTP weg")
    mails.append((an, betreff, text))


def lauf(w, p):
    stand[0] = p
    w.pruefen()
    return len(mails)


def check(ok, was):
    print("ok" if ok else "FEHLER", was)
    if not ok:
        sys.exit(1)


os.environ.update(VM_SMTP_HOST="", VM_SMTP_USER="", SIP_GW_NAME="sip.example.com", HOST_IP="192.0.2.1")
neu = lambda: P.Wache(Db(), T, senden, lambda _o: B(100 * P.GB, stand[0] * P.GB, (100 - stand[0]) * P.GB))
w = neu()
check(lauf(w, 85) == 0 and w.gemeldet == 0, "ohne SMTP keine Mail, bleibt fällig")
os.environ.update(VM_SMTP_HOST="mail", VM_SMTP_USER="u")
check(lauf(w, 79) == 0, "79 % still")
kaputt[0] = True
check(lauf(w, 80) == 0, "SMTP-Fehler")
kaputt[0] = False
check(lauf(w, 80) == 1 and mails[0][0] == ["admin@example.com"] and "80 %" in mails[0][1] and "20 GB von 100 GB" in mails[0][2], "80 % Mail")
check(lauf(w, 85) == 1 and lauf(neu(), 85) == 1, "nur einmal, auch nach Neustart")
check(lauf(w, 78) == 1 and lauf(w, 82) == 1, "Schwanken um 80 % still")
check(lauf(w, 91) == 2 and lauf(w, 96) == 3, "90 und 95 %")
check(lauf(w, 60) == 3 and lauf(w, 81) == 4, "nach Entwarnung wieder scharf")
