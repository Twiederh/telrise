"""Gehaltene Gespräche aus Asterisk (halten.py, ami.py). Start: tests/run.sh test_halten"""
import os, socket, sys, threading, time
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from ami import AMI
from halten import Halten


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


K = "PJSIP/kamailio-"


class Ami:
    def __init__(self):
        self.db, self.vars, self.gesendet = {}, {}, []

    def kanal(self, n, nr="21", peer="x"):
        self.vars[K + n] = {"ANLAGE_NR": nr, "BRIDGEPEER": peer, "CHANNEL(pjsip,call-id)": "call-" + n,
                            "CHANNEL(pjsip,local_tag)": "ast-" + n, "CHANNEL(pjsip,remote_tag)": "dev-" + n}

    def getvar(self, ch, name):
        return self.vars.get(ch, {}).get(name, "")

    def action(self, name, **f):
        self.gesendet.append((name, f))
        return {}

    def dbput(self, f, k, v):
        self.db[f"{f}/{k}"] = v

    def dbdel(self, f, k):
        self.db.pop(f"{f}/{k}", None)

    def dbdeltree(self, f):
        self.db = {k: v for k, v in self.db.items() if not k.startswith(f + "/")}


def neu(klingeln=False, ohne=None):
    class T:
        jetzt = 100.0
    t = T()
    t.ami, t.log = Ami(), []
    t.ami.kanal("1")
    t.h = Halten(t.ami, lambda kind, nr, dlg, holder, exclude="": t.log.append((kind, nr, dlg, holder, exclude)),
                 "anlage.test", "192.0.2.1", warten=3.0, uhr=lambda: t.jetzt, klingeln=lambda: klingeln,
                 **({"ohne": ohne} if ohne else {}))

    def ev(art, n, num="21", other="22", name="Carla", vor=0.0):
        t.h.handle({"Event": art, "Channel": K + n if "/" not in n else n, "CallerIDNum": num,
                    "ConnectedLineNum": other, "ConnectedLineName": name})
        t.jetzt += vor
        t.h.faellig()
    t.ev = ev
    return t


t = neu()
t.ev("Hold", "1")
check(t.ami.db == {"held/21": K + "1"}, "*8 geht sofort: held/21 = haltender Kanal")
check(t.log == [], "noch keine Meldung")
t.jetzt += 2.9; t.h.faellig()
check(t.log == [] and t.ami.gesendet == [], "nach 2,9 s noch nicht")
t.jetzt += 0.2; t.h.faellig(); t.h.faellig()
check(t.log == [("held", "21", {"call_id": "call-1", "local_tag": "ast-1", "remote_tag": "dev-1",
                                "remote_uri": "sip:22@anlage.test", "remote_name": "Carla"}, "", "")],
      f"nach 3 s genau eine Meldung: {t.log}")
check(t.ami.gesendet == [("MessageSend", {"Destination": "pjsip:kamailio/sip:21@192.0.2.1:5064", "From": "sip:*8@anlage.test",
                                          "Variable": "X-Telrise-Call=call-1",
                                          "Body": "Carla wird gehalten. *8 zum Übernehmen"})],
      f"ein Hinweis für die Tischtelefone: {t.ami.gesendet}")
t.ev("Hangup", "1")
check(t.log[1:] == [("end", "21", {"call_id": "call-1"}, "", "")] and t.ami.db == {}, "Auflegen: Ende gemeldet, Eintrag weg")

t = neu()
for _ in range(4):
    t.ev("Hold", "1", vor=1)
    check(t.ami.db == {"held/21": K + "1"}, "beim Makeln sofort holbar")
    t.ev("Unhold", "1", vor=1)
t.jetzt += 10; t.h.faellig()
check(t.log == [] and t.ami.db == {} and t.ami.gesendet == [], "Makeln: keine Meldung")

for zuerst in (True, False):
    t = neu()
    if zuerst:
        t.h.holder("call-1", "LABa", True)
    t.ev("Hold", "1", vor=1)
    if not zuerst:
        t.h.holder("call-1", "LABa", True)
    t.jetzt += 3; t.h.faellig()
    check([x[3:] for x in t.log] == [("LABa", "LABa")], f"haltendes Gerät ausgenommen (App {'vor' if zuerst else 'nach'} Asterisk)")
    t.h.holder("call-1", "LABa", False)
    t.ev("Unhold", "1")
    check(t.log[1][0] == "end", "Ende gemeldet")

t = neu()
t.ami.kanal("3")
t.ev("Hold", "1"); t.ev("Hold", "3", other="23")
check(t.ami.db["held/21"] == K + "3", "zwei gehaltene: das neuere")
t.ev("Hangup", "3")
check(t.ami.db["held/21"] == K + "1", "danach das ältere")
t.ev("Hold", "1")
t.jetzt += 4; t.h.faellig()
check(len(t.log) == 1, "doppeltes Hold zählt einmal")

t.h.verbunden()
check(t.log[-1][0] == "end" and t.ami.db == {}, "neue Verbindung: Ende gemeldet, Familie held leer")
t.ami.db["held/22"] = "alt"; t.h.verbunden()
check(t.ami.db == {} and len(t.log) == 2, "Reste eines früheren Laufs weg, keine zweite Meldung")

t = neu()
t.ami.kanal("5", nr="")
t.ev("Hold", "5", num="23", name="<unknown>", other="<unknown>", vor=4)
check(t.ami.db == {"held/23": K + "5"}, "nach dem Übernehmen zählt CallerIDNum")
check(t.log[0][2]["remote_name"] == "" and t.log[0][2]["remote_uri"] == "sip:anonymous@anlage.test", "unbekannter Anrufer")
check(t.ami.gesendet[0][1]["Body"] == "Gespräch wird gehalten. *8 zum Übernehmen", "Hinweis ohne Namen")
t = neu()
t.ami.kanal("6", peer="")
t.ev("Hold", "6", vor=4); t.ev("Hold", "PJSIP/leitung1-1", vor=4); t.ev("Hangup", "9")
check(t.log == [] and t.ami.db == {}, "ohne Gegenseite oder an einer Leitung gehalten: nichts")

# --- Hinweis-Anruf an die Tischtelefone ---
def namen(t):
    return [n for n, _ in t.ami.gesendet]


def ruf(t):
    return t.ami.gesendet[0][1]["ChannelId"]


t = neu(klingeln=True)
t.ev("Hold", "1", name='C"a,r\nla', vor=3)
f = t.ami.gesendet[0][1]
check(namen(t) == ["Originate"] and f["Channel"] == "PJSIP/21@kamailio" and f["Context"] == "hinweis-ruf", f"Anruf statt Nachricht: {f}")
check(f["CallerID"] == '"Gehalten: C a r la" <*8>', f"Name entschärft: {f['CallerID']}")
check(f["Variable"] == f"ANLAGE_NR=21,HALTER={K}1,PJSIP_HEADER(add,X-Telrise-Call)=call-1", f"Variablen: {f['Variable']}")
t.jetzt += 9.9; t.h.faellig()
check(namen(t) == ["Originate"], "klingelt knapp 10 s")
t.ami.vars[ruf(t)] = {"CHANNEL(state)": "Ringing"}
t.jetzt += 0.2; t.h.faellig(); t.h.faellig()
check(t.ami.gesendet[1:] == [("Hangup", {"Channel": ruf(t), "Cause": "26"})], f"danach einmal beendet: {t.ami.gesendet[1:]}")

t = neu(klingeln=True)
t.ev("Hold", "1", vor=3)
t.ev("Unhold", "1")
check(namen(t) == ["Originate"], "Kanal gibt es noch nicht")
t.ami.vars[ruf(t)] = {"CHANNEL(state)": "Ringing"}
t.h.faellig()
check(namen(t) == ["Originate", "Hangup"], "fortgesetzt: Klingeln endet, auch wenn der Kanal erst später da ist")

t = neu(klingeln=True)
t.ev("Hold", "1", vor=3)
t.ami.vars[ruf(t)] = {"CHANNEL(state)": "Up"}
t.ev("Hangup", "1"); t.jetzt += 11; t.h.faellig()
check(namen(t) == ["Originate"], "abgehoben: das übernommene Gespräch bleibt")

t = neu(klingeln=True)
t.ami.kanal("3")
t.ev("Hold", "1", vor=3)
t.ami.vars[ruf(t)] = {"CHANNEL(state)": "Ringing"}
t.ev("Hold", "3", other="23")
check(namen(t) == ["Originate", "Hangup"], "ein neueres gehaltenes Gespräch beendet den alten Hinweis")

t = neu(klingeln=True)
t.ami.vars[K + "1"]["CHANNEL(pjsip,call-id)"] = "x,HALTER=y"
t.ev("Hold", "1", vor=3)
check(t.ami.gesendet[0][1]["Variable"].endswith("=unbekannt"), "Call-ID kann keine Variablen einschleusen")

# Cisco-Telefone mit dialog-Abo zeigen das gehaltene Gespräch schon an: Kamailio lässt sie beim Hinweis-Anruf aus
gefragt = []
t = neu(klingeln=True, ohne=lambda nr: gefragt.append(nr) or ["LAB8845a"])
t.ev("Hold", "1", vor=3)
v = t.ami.gesendet[0][1]["Variable"]
check(gefragt == ["21"] and v == f"ANLAGE_NR=21,HALTER={K}1,PJSIP_HEADER(add,X-Telrise-Call)=call-1,PJSIP_HEADER(add,X-Telrise-Ohne)=LAB8845a",
      f"X-Telrise-Ohne: {v}")
t = neu(klingeln=True, ohne=lambda nr: ["LAB8845a", "a;b", "x,y=z", "", "ATA2"])
t.ev("Hold", "1", vor=3)
v = t.ami.gesendet[0][1]["Variable"]
check(v.endswith(",PJSIP_HEADER(add,X-Telrise-Ohne)=LAB8845a;ATA2"), f"nur Namen aus Buchstaben und Ziffern: {v}")
t = neu(klingeln=True, ohne=lambda nr: ["a;b"])
t.ev("Hold", "1", vor=3)
check("X-Telrise-Ohne" not in t.ami.gesendet[0][1]["Variable"], "kein gültiger Name: keine Kopfzeile")
t = neu(klingeln=True, ohne=lambda nr: [])
t.ev("Hold", "1", vor=3)
check("X-Telrise-Ohne" not in t.ami.gesendet[0][1]["Variable"], "ohne Abo: keine Kopfzeile")


def kaputt(nr):
    raise RuntimeError("weg")


t = neu(klingeln=True, ohne=kaputt)
t.ev("Hold", "1", vor=3)
check(namen(t) == ["Originate"] and "X-Telrise-Ohne" not in t.ami.gesendet[0][1]["Variable"], "Fehler beim Fragen: klingelt wie bisher")

# --- AMI-Verbindung gegen einen kleinen Server ---
srv = socket.create_server(("127.0.0.1", 0))
zaehler = []


def server():
    while True:
        s, _ = srv.accept()
        s.sendall(b"Asterisk Call Manager/9.0\r\n")
        buf = b""
        while True:
            while b"\r\n\r\n" not in buf:
                d = s.recv(4096)
                if not d:
                    break
                buf += d
            if b"\r\n\r\n" not in buf:
                break
            m, _, buf = buf.partition(b"\r\n\r\n")
            f = dict(l.split(": ", 1) for l in m.decode().split("\r\n"))
            zaehler.append(f["Action"])
            wert = "Value: a: b\r\n" if f["Action"] == "Getvar" else ""
            s.sendall(f"Response: Success\r\nActionID: {f['ActionID']}\r\n{wert}\r\n".encode())
            if f["Action"] == "Login":
                s.sendall("Event: Hold\r\nChannel: Küche\r\n\r\n".encode())
            if f["Action"] == "DBDel":
                s.close()
                break


threading.Thread(target=server, daemon=True).start()
a = AMI("127.0.0.1", srv.getsockname()[1], "u", "p", pause=0.05)
verbunden, werte = [], []


def handler(e):
    werte.append((e["Event"], e["Channel"], a.getvar("k", "X")))
    if len(werte) == 1:
        raise ValueError("Fehler im Empfänger")


threading.Thread(target=a.run, args=(handler, lambda: verbunden.append(1)), daemon=True).start()


def warten(f):
    for _ in range(100):
        if f():
            return True
        time.sleep(0.03)


check(warten(lambda: werte), "Ereignis kommt an")
check(werte[0] == ("Hold", "Küche", "a: b") and verbunden == [1], f"Getvar im Empfänger geht: {werte}")
a.dbdel("held", "21")
check(warten(lambda: len(verbunden) == 2 and len(werte) == 2), "nach einem Abbruch verbindet es sich neu, auch nach einem Fehler")
# --- AmtSperre: zwei Leitungen allein in einer Brücke ---
from halten import AmtSperre
def sperre(*schritte):
    a = Ami()
    sp = AmtSperre(a)
    for art, kanal, *br in schritte:
        sp.handle({"Event": art, "Channel": kanal, "BridgeUniqueid": br[0] if br else ""})
    return sorted(f["Channel"] for n, f in a.gesendet if n == "Hangup")
L1, L2, G = "PJSIP/leitung-1-a", "PJSIP/leitung-2-b", K + "1"
a = Ami()
for c_ in (L1, L2):
    AmtSperre.handle(sp := globals().get("sp") or AmtSperre(a), {"Event": "BridgeEnter", "Channel": c_, "BridgeUniqueid": "k", "BridgeCreator": "ConfBridge"})
check(a.gesendet == [], "zwei Anrufer von draußen in einer Konferenz bleiben")
check(sperre(("BridgeEnter", L1, "x"), ("BridgeEnter", L2, "x")) == [L1, L2], "zwei Leitungen: beide aufgelegt")
check(sperre(("BridgeEnter", L1, "x"), ("BridgeEnter", G, "x")) == [], "Leitung und Gerät: bleibt")
check(sperre(("BridgeEnter", L1, "x"), ("BridgeEnter", G, "x"), ("BridgeEnter", L2, "x"), ("BridgeLeave", G, "x")) == [L1, L2], "das Gerät geht")
check(sperre(("BridgeEnter", L1, "x"), ("BridgeEnter", G, "x"), ("BridgeEnter", L2, "x"), ("Hangup", G)) == [L1, L2], "das Gerät legt auf")
check(sperre(("BridgeEnter", L1, "x"), ("BridgeEnter", L2, "y")) == [], "verschiedene Brücken")
check(sperre(("BridgeEnter", L1, "x"), ("BridgeLeave", L1, "x"), ("BridgeEnter", L2, "x")) == [], "nacheinander")
check(sperre(("BridgeEnter", L1, "x"), ("Hangup", L1), ("BridgeEnter", L2, "x")) == [], "aufgelegt")
t = neu()
for c_ in (L1, L2):
    t.h.handle({"Event": "BridgeEnter", "Channel": c_, "BridgeUniqueid": "x"})
check([n for n, _ in t.ami.gesendet] == ["Hangup"] * 2, "Halten reicht die Ereignisse weiter")
# --- Stumm: Gespräche ohne Ton ---
from halten import Stumm
def stumm(kanaele, takte, gehalten=()):
    """kanaele: Name -> (Zustand, App, Brücke, linkedid); takte: je Prüfung (Uhr, {Kanal: Pakete}); aufgelegte Kanäle"""
    a, uhr = Ami(), [0]
    zeilen = "\n".join(f"{k}!ctx!1!1!{z}!{app}!da!ten!21!!!3!9!{br}!{k}-u" for k, (z, app, br, _) in kanaele.items())
    a.action = lambda name, **f: a.gesendet.append((name, f)) or ({"Output": zeilen} if name == "Command" else {})
    st = Stumm(a, lambda: set(gehalten), lambda: uhr[0])
    for t_, pakete in takte:
        uhr[0] = t_
        for k, (_, _, _, lid) in kanaele.items():
            a.vars[k] = {"CHANNEL(linkedid)": lid, "CHANNEL(rtcp,rxcount)": pakete.get(k, "")}
        st.pruefen()
    return sorted(f["Channel"] for n, f in a.gesendet if n == "Hangup")
G2 = K + "2"
zwei = {G: ("Up", "Dial", "b", "1"), G2: ("Up", "AppDial", "b", "1")}
tot = {G: "50", G2: "60"}
check(stumm(zwei, [(0, tot), (299, tot)]) == [], "ohne Ton, vor der Frist: bleibt")
check(stumm(zwei, [(0, tot), (300, tot)]) == [G, G2], "beide ohne Ton: aufgelegt")
check(stumm(zwei, [(0, tot), (300, {**tot, G2: "61"})]) == [], "einer schickt noch Ton: bleibt")
check(stumm(zwei, [(0, tot), (300, tot)], [G]) == [] and stumm(zwei, [(0, tot), (3600, tot)], [G]) == [G, G2], "gehalten: eine Stunde")
check(stumm(zwei, [(0, {}), (900, {})]) == [], "Zähler unbekannt: bleibt")
check(stumm({**zwei, G2: ("Ringing", "AppDial", "", "1")}, [(0, tot), (900, tot)]) == [], "klingelt noch: bleibt")
check(stumm({L1: ("Up", "AppDial", "x", "1"), "Local/1@fax-raus;2": ("Up", "SendFAX", "", "1")}, [(0, {L1: "5"}), (900, {L1: "5"})]) == [], "Fax: bleibt")
lokal = {G: ("Up", "Dial", "b", "1"), "Local/x;1": ("Up", "", "b", "1"), "Local/x;2": ("Up", "", "c", "1"), G2: ("Up", "", "c", "1")}
check(stumm(lokal, [(0, tot), (300, {**tot, G2: "61"})]) == [], "über Local-Kanäle verbunden zählt als ein Gespräch")
check(stumm({G: ("Up", "ConfBridge", "k", "1"), G2: ("Up", "ConfBridge", "k", "2")}, [(0, tot), (300, {**tot, G2: "61"})]) == [], "Konferenz: einer mit Ton reicht")
check(stumm({G: ("Up", "VoiceMailMain", "", "1")}, [(0, tot), (300, tot)]) == [G], "allein in einer Ansage ohne Ton: aufgelegt")
print("ok")
