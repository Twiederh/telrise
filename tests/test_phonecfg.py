"""Telefon-Dateien (phonecfg.py): Anpassungen kommen wieder, wenn CME die Dateien an telrise vorbei neu erzeugt.
Start: tests/run.sh test_phonecfg"""
import os, sys, tempfile
d = tempfile.mkdtemp()
os.environ.update(TELRISE_DEMO="true", PHONEAPP_DATA_DIR=d + "/push", VM_REC_DIR=d + "/rec")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


import telrise, phonecfg

router = telrise.DemoRouter()
app = telrise.create_app(router, "", "")
c = app.test_client()
H = {"X-Telrise-Request": "1"}
f = c.get("/api/phonecfg").get_json()["files"][0]
name, path = f["name"], f["path"]
frisch = router.files[path]
text = c.get(f"/api/phonecfg/{name}").get_json()["text"]
neu = text.replace("<preferredCodec>g711alaw<", "<preferredCodec>g722<")
check(neu != text, "Vorgabe von CME steht in der Datei")
r = c.put(f"/api/phonecfg/{name}", json={"text": neu}, headers=H)
check(r.status_code == 200 and b">g722<" in router.files[path], f"Anpassung geschrieben {r.get_json()}")

reapply = app.config["PHONECFG_REAPPLY"]
check(reapply() == [], "unverändert: nichts zu tun")
router.files[path] = frisch     # "create profile" direkt auf der CME, an telrise vorbei
check(reapply() == [name] and b">g722<" in router.files[path], "Anpassung wieder eingesetzt")
check(reapply() == [], "danach wieder nichts zu tun")

# Schleife: meldet, was sie eingesetzt hat, und übersteht Fehler (CME nicht erreichbar)
folge, log, pausen = [OSError("CME weg"), [], [name]], [], []


class Ende(Exception):
    pass


def einmal():
    if not folge:
        raise Ende
    x = folge.pop(0)
    if isinstance(x, Exception):
        raise x
    return x


try:
    phonecfg.watch(einmal, pausen.append, log.append, fatal=Ende)
except Ende:
    pass
check(len(pausen) == 4 and len(log) == 2 and "CME weg" in log[0] and name in log[1], f"Schleife läuft weiter {log}")
print("alles ok")
