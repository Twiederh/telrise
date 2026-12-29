"""Betrieb ohne CME: Postfächer in den Apps und auf der Benutzerseite (postfach.py)"""
import os, re, sys, tempfile
from pathlib import Path
d = tempfile.mkdtemp()
os.environ.update(ANLAGE="asterisk", TELRISE_ANMELDUNG="offen", TELRISE_DEMO="", VM_CONFIG_DIR=d + "/cfg", PHONEAPP_DATA_DIR=d + "/push",
                  VM_SPOOL_DIR=d + "/spool", VM_HOST_IP="192.168.10.110", SIP_DOMAIN="anlage.test", VM_AMI_SECRET="probe", SIP_GW_NAME="")
os.environ.pop("CME_HOST", None)
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import anlage_asterisk
import telrise
from nachrichten import resequence

SPOOL = Path(d) / "spool" / "default"


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


class Ami:
    """Asterisk-Attrappe: löscht und verschiebt nach der Nachrichten-Kennung wie app_voicemail"""
    vorher = staticmethod(lambda: None)         # läuft vor der Aktion, für das Umnummerieren im falschen Augenblick

    kanaele = ""

    def command(self, cmd):
        return self.kanaele if cmd == "core show channels concise" else ""

    def run(self, a):
        if a["Action"] == "VoicemailRefresh":
            return [{"Response": "Success"}]
        self.vorher()
        ordner = SPOOL / a["Mailbox"] / a["Folder"]
        for txt in ordner.glob("msg*.txt"):
            if f"msg_id={a['ID']}\n" in txt.read_text():
                for f in ordner.glob(txt.stem + ".*"):
                    if a["Action"] == "VoicemailMove":
                        ziel = SPOOL / a["Mailbox"] / a["ToFolder"]
                        ziel.mkdir(exist_ok=True)
                        f.rename(ziel / ("msg0099" + f.suffix))
                    else:
                        f.unlink()
                resequence(ordner)
                if a["Action"] == "VoicemailMove":
                    resequence(ziel)
                return [{"Response": "Success"}]
        return [{"Response": "Error", "Message": "Message not found"}]


ami = Ami()
anlage_asterisk.ami_verbindung = lambda: ami
anlage_asterisk.Halten.start = lambda self: None
app = telrise.create_app(anlage_asterisk.KeineCme())
c = app.test_client()


def put(pfad, **w):
    r = c.put(pfad, json=w)
    assert r.status_code == 200, r.get_json()


n = 0


def nachricht(box, anrufer, zeit, ordner="INBOX"):
    """Legt eine Nachricht wie app_voicemail ab und gibt die Kennung für die Apps zurück"""
    global n
    n += 1
    o = SPOOL / box / ordner
    o.mkdir(parents=True, exist_ok=True)
    stamm = o / f"msg{len(list(o.glob('*.txt'))):04d}"
    mid = f"{1700000000 + zeit}-{n:08x}"
    stamm.with_suffix(".txt").write_text(f"[message]\norigmailbox={box}\ncallerid={anrufer}\norigtime={1700000000 + zeit}\n"
                                         f"msg_id={mid}\nduration=4\n")
    stamm.with_suffix(".wav").write_bytes(b"RIFF" + mid.encode())
    return "m" + mid


info = lambda: c.get("/client/v1/info?ext=21", headers=H).get_json()["voicemail"]
for nr in ("21", "22", "23"):
    put(f"/api/anlage/anschluss/{nr}", neu=True, name=f"Platz {nr}", standort=1)
put("/api/anlage/gruppe/30", neu=True, name="Alle", mitglieder=["21", "23"], sekunden=20)
H = {"Authorization": "Bearer " + c.post("/api/phoneapp/geheimnisse", json={}).get_json()["token"]}
# Die Apps holen ihre Einstellungen nur beim Start: Die Nummer für den Knopf „Voicemail“ muss es also auch schon geben,
# bevor ein Postfach angelegt ist. Sonst schickt die App „besetzt“, und die übrigen Geräte klingeln weiter.
check(info() == "*98", "ohne Postfach schon *98")
put("/api/anlage/postfach/21", eingeschaltet=True, pin="4711")
check(info() == "*98", "mit Postfach *98")
put("/api/anlage/postfach/21", eingeschaltet=False)
check(info() == "*98", "Postfach abgeschaltet: weiter *98")
for nr in ("21", "22", "30"):
    put(f"/api/anlage/postfach/{nr}", eingeschaltet=True, pin="4711")


def liste(ext):
    r = c.get(f"/client/v1/voicemail?ext={ext}", headers=H)
    assert r.status_code == 200, r.get_json()
    return r.get_json()["messages"]


def weg(ext, box, ordner, datei):
    r = c.delete(f"/client/v1/voicemail/{box}/{ordner}/{datei}?ext={ext}", headers=H)
    return r.status_code, r.get_json().get("error", "")


# --- welche Nachrichten sieht wer ---
a1 = nachricht("21", '"Platz 22" <22>', 10)
g1 = nachricht("30", '"Platz 22" <22>', 20)
a2 = nachricht("21", "<+491701234567>", 30)
g2 = nachricht("30", "<+491701234567>", 40)
k1 = nachricht("22", '"Platz 21" <21>', 50)
l = liste("21")
check([(m["file"], m["box"]) for m in l] == [(g2, "30"), (a2, "21"), (g1, "30"), (a1, "21")], "eigene und die der Gruppe, nach Zeit")
check([m["caller_name"] for m in l] == ["Alle: +491701234567", "", "Alle: Platz 22", "Platz 22"], "Name der Gruppe davor")
check([m["caller"] for m in l] == ["+491701234567", "+491701234567", "22", "22"], "Nummer zum Zurückrufen unverändert")
check(all(m["new"] and m["folder"] == "INBOX" and m["duration"] == 4 for m in l), "neu, Dauer")
check([m["file"] for m in liste("22")] == [k1], "22 ist nicht in der Gruppe")
check([m["file"] for m in liste("23")] == [g2, g1], "23: kein eigenes Postfach, nur das der Gruppe")

# --- fremde Postfächer ---
for r in (c.get(f"/client/v1/voicemail/30/INBOX/{g1}/audio?ext=22", headers=H),
          c.post(f"/client/v1/voicemail/30/INBOX/{g1}", json={"ext": "22", "heard": True}, headers=H),
          c.delete(f"/client/v1/voicemail/30/INBOX/{g1}?ext=22", headers=H),
          c.delete(f"/client/v1/voicemail/21/INBOX/{g1}?ext=21", headers=H)):        # Kennung aus einem anderen Postfach
    check(r.status_code == 400 and r.get_json()["error"] == "Nachricht nicht gefunden.", f"abgelehnt: {r.get_json()}")
for falsch in ("m..%2Fx", "m", "msg0000", "m1-", a1 + "x", a1.upper()):
    check(weg("21", "21", "INBOX", falsch)[0] in (400, 404), f"Kennung {falsch} abgelehnt")
check(len(liste("21")) == 4, "nichts gelöscht")

# --- anhören, gehört, löschen ---
r = c.get(f"/client/v1/voicemail/30/INBOX/{g1}/audio?ext=21", headers=H)
check(r.status_code == 200 and r.data == b"RIFF" + g1[1:].encode(), "richtige Aufnahme")
setzen = lambda datei, ordner, h: c.post(f"/client/v1/voicemail/21/{ordner}/{datei}", json={"ext": "21", "heard": h}, headers=H)
check(setzen(a1, "INBOX", True).status_code == 200, "gehört")
check([(m["file"], m["new"]) for m in liste("21") if m["box"] == "21"] == [(a2, True), (a1, False)], "liegt in Old, Kennung bleibt")
check(setzen(a1, "INBOX", True).status_code == 200, "schon gehört (zweites Gerät mit alter Liste): kein Fehler")
check(c.get(f"/client/v1/voicemail/21/INBOX/{a1}/audio?ext=21", headers=H).status_code == 200, "alter Ordner in der Adresse")
check(setzen(a1, "INBOX", False).status_code == 200 and all(m["new"] for m in liste("21")), "wieder neu, auch mit alter Liste")

# --- Umnummerieren trifft nie die falsche ---
a3 = nachricht("21", "<23>", 60)
check(weg("21", "21", "INBOX", a1) == (200, ""), "gelöscht")
check((SPOOL / "21/INBOX/msg0001.txt").exists() and not (SPOOL / "21/INBOX/msg0002.txt").exists(), "neu nummeriert")
check(weg("21", "21", "INBOX", a3) == (200, ""), "mit der alten Kennung gelöscht")
check([m["file"] for m in liste("21") if m["box"] == "21"] == [a2], "die andere ist noch da")
check(weg("21", "21", "INBOX", a3) == (400, "Nachricht nicht gefunden."), "zweimal löschen: Fehler")
a4, a5 = nachricht("21", "<23>", 70), nachricht("21", "<23>", 80)


def dazwischen():
    ami.vorher = lambda: None
    for f in (SPOOL / "21/INBOX").glob("msg0000.*"):        # ein anderes Gerät löscht a2
        f.unlink()
    resequence(SPOOL / "21/INBOX")


ami.vorher = dazwischen
check(weg("21", "21", "INBOX", a4) == (200, "") and [m["file"] for m in liste("21") if m["box"] == "21"] == [a5],
      "gleichzeitig gelöscht: nur die gemeinte")

# --- ohne Nummer ---
for cid in ("anonymous", '"" <anonymous>', "<anonymous>", "Unknown", "", '"Anonymous" <>', "Unknown <Unknown>"):
    nachricht("21", cid, 100)
    nachricht("30", cid, 100)
    m21, m30 = [next(m for m in liste("21") if m["box"] == b) for b in ("21", "30")]
    check((m21["caller"], m21["caller_name"]) == ("", ""), f"{cid!r}: leer")
    check((m30["caller"], m30["caller_name"]) == ("", "Alle"), f"{cid!r}: nur die Gruppe")
    weg("21", "21", "INBOX", m21["file"]), weg("21", "30", "INBOX", m30["file"])
halb = SPOOL / "21/INBOX/msg0007.txt"                  # wird gerade aufgesprochen
halb.write_text("[message]\norigtime=\n")
check([m["file"] for m in liste("21") if m["box"] == "21"] == [a5], "unfertige Nachricht erscheint nicht")
halb.unlink()

# --- Telefonbuch ---
assert c.post("/api/phonebook/entries", json={"number": "+491701234567", "name": "Erika"}).status_code == 200
check(next(m for m in liste("21") if m["file"] == g2)["caller_name"] == "Alle: Erika", "Name aus dem Telefonbuch")

# --- Benutzerseite ---
put("/api/users/eins", numbers=["21"])
put("/api/users/zwei", numbers=["21", "23"])
wer = {"key": "eins", "name": "Eins", "admin": False}
app.config["AUTH"] = {**(app.config.get("AUTH") or {}), "whoami": lambda: wer}
vm = c.get("/api/user").get_json()["voicemail"]
check([(v["number"], v["id"], v["name"], v["new"]) for v in vm] == [("21", "21", "Platz 21", 1), ("30", "30", "Alle", 2)], f"Benutzerseite: 21 und 30 {vm}")
check("4711" not in str(vm), "ohne PIN")
check(c.get(f"/api/voicemail/audio/30/INBOX/{g1}").data[:4] == b"RIFF", "anhören")
r = c.get(f"/api/voicemail/audio/30/INBOX/{g1}?download=1")
check("attachment" in r.headers["Content-Disposition"], "herunterladen")
check(c.post(f"/api/voicemail/messages/30/INBOX/{g1}/move").status_code == 200, "gehört")
check(c.get("/api/user").get_json()["voicemail"][1]["new"] == 1, "eine neue weniger")
check(c.post(f"/api/voicemail/messages/30/Old/{g1}/move").status_code == 200, "wieder neu")
check(c.delete(f"/api/voicemail/messages/30/INBOX/{g1}").status_code == 200, "gelöscht")
for r in (c.delete(f"/api/voicemail/messages/22/INBOX/{k1}"), c.get(f"/api/voicemail/audio/22/INBOX/{k1}"),
          c.post(f"/api/voicemail/messages/22/INBOX/{k1}/move")):
    check(r.status_code == 403, "Postfach 22 gehört jemand anderem")
wer = {"key": "zwei", "name": "Zwei", "admin": False}
check([v["number"] for v in c.get("/api/user").get_json()["voicemail"]] == ["21", "30"], "Gruppe nur einmal")
wer = {"admin": True, "key": "", "name": ""}
kanal = "PJSIP/kamailio-00000001!abfragen!30!5!Up!VoiceMailMain!{}!21!!!3!12!!1797277358.1"
ami.kanaele = kanal.format("30@default")
check(weg("21", "30", "INBOX", g2) == (400, "Das Postfach wird gerade am Telefon abgehört. Bitte danach noch einmal versuchen."),
      "am Telefon geöffnet: nicht löschen")
check(g2 in [m["file"] for m in liste("21")], "Nachricht ist noch da")
ami.kanaele = kanal.format("3@default,s") + "\n" + kanal.format("300@default")
check(c.post(f"/api/voicemail/messages/30/INBOX/{g2}/move").status_code == 200, "ein anderes Postfach stört nicht")
check(c.post(f"/api/voicemail/messages/30/Old/{g2}/move").status_code == 200, "und zurück")
ami.kanaele = ""
put("/api/anlage/postfach/30", eingeschaltet=False)
check({m["box"] for m in liste("21")} == {"21"}, "abgeschaltetes Postfach verschwindet")
check(weg("21", "30", "INBOX", g2) == (400, "Nachricht nicht gefunden."), "und ist gesperrt")
check(c.get(f"/api/voicemail/audio/30/INBOX/{g2}").status_code == 400, "auch für die Verwaltung")
print("ok")
