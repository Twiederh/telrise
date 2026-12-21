"""Gesprächszustand aus AMI-Ereignissen (praesenz_ami.py). Start: tests/run.sh test_praesenz_ami"""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from praesenz_ami import PraesenzAmi


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


class FakePraesenz:
    def __init__(self):
        self.kanaele, self.status, self.verlauf = {}, None, []
        self.liste = [{"number": "21"}, {"number": "22"}]

    def anschluss_nummern(self):
        return {e['number'] for e in self.liste}

    def gespraech(self, quelle, nummer, kennung, zustand):
        assert quelle == "ami"
        if zustand is None:
            self.kanaele.pop(kennung, None)
        else:
            self.kanaele[kennung] = (nummer, zustand)
        self.verlauf.append((nummer, kennung, zustand))

    def quelle_status(self, quelle, ok):
        assert quelle == "ami"
        self.status = ok
        if not ok:
            self.kanaele.clear()


class Ami:
    def __init__(self):
        self.vars, self.aktionen = {}, []

    def action(self, name, **f):
        self.aktionen.append(name)
        return {"Response": "Success"}

    def getvar(self, kanal, name):
        return self.vars.get((kanal, name), "")


def neu():
    p, a = FakePraesenz(), Ami()
    return p, a, PraesenzAmi(p, a)


def ev(art, uid, **f):
    return {"Event": art, "Uniqueid": uid, **f}


def nr(uid, n):
    return ev("UserEvent", uid, UserEvent="AnlageNr", Nummer=n)


# Klingeln -> Annehmen -> Halten -> Fortsetzen -> Auflegen
p, a, m = neu()
m.handle(nr("k1", "21")); m.handle(ev("Newstate", "k1", ChannelState="5"))
check(p.kanaele == {"k1": ("21", "klingelt")}, "klingelt")
m.handle(ev("Newstate", "k1", ChannelState="6")); check(p.kanaele["k1"] == ("21", "spricht"), "spricht")
m.handle(ev("Hold", "k1")); check(p.kanaele["k1"] == ("21", "gehalten"), "gehalten")
m.handle(ev("Unhold", "k1")); check(p.kanaele["k1"] == ("21", "spricht"), "wieder spricht")
m.handle(ev("Hangup", "k1")); check(p.kanaele == {}, "aufgelegt: weg")
check([z for _n, _k, z in p.verlauf] == ["klingelt", "spricht", "gehalten", "spricht", None], f"Folge {p.verlauf}")

# Zustand vor der Nummer: wird nachgetragen
p, a, m = neu()
m.handle(ev("Newstate", "k2", ChannelState="6", CallerIDNum="<unknown>")); check(p.kanaele == {}, "ohne Nummer nichts")
m.handle(nr("k2", "22")); check(p.kanaele == {"k2": ("22", "spricht")}, "Nummer kommt nach")

# Kanal ohne AnlageNr (Übernehmen mit Replaces): CallerIDNum, wenn es ein Anschluss ist
m.handle(ev("Hold", "k3", CallerIDNum="21")); check(p.kanaele["k3"] == ("21", "gehalten"), "CallerIDNum eines Anschlusses zählt")
m.handle(ev("Newstate", "k4", ChannelState="6", CallerIDNum="0049171")); check("k4" not in p.kanaele, "fremde Nummer ignoriert")
m.handle(ev("Newstate", "k5", ChannelState="5", CallerIDNum="21")); check("k5" not in p.kanaele, "Klingeln ohne Wählplan zählt nicht")
m.handle(ev("Newstate", "k6", ChannelState="1", CallerIDNum="21")); check("k6" not in p.kanaele, "anderer Zustand ignoriert")

# Anrufer von einem Gerät: Kanal entsteht schon im Zustand Ring (nur Newchannel, kein Newstate)
p, a, m = neu()
m.handle(ev("Newchannel", "k7", ChannelState="4", CallerIDNum="21")); check(p.kanaele == {"k7": ("21", "spricht")}, "Anrufer klingelnd: spricht")
m.handle(ev("Newchannel", "k8", ChannelState="0", CallerIDNum="22")); check("k8" not in p.kanaele, "Kanal Down zählt nicht")
m.handle(ev("Newchannel", "k9", ChannelState="4", CallerIDNum="0049171")); check("k9" not in p.kanaele, "fremder Anrufer zählt nicht")
m.handle(ev("Hangup", "k7")); check(p.kanaele == {}, "aufgelegt: weg")

# Verbindungsverlust, danach Bestand
p, a, m = neu()
m.handle(nr("k1", "21")); m.handle(ev("Newstate", "k1", ChannelState="6"))
m.handle({"Event": "TelriseVerbindungVerloren"})
check(p.status is False and p.kanaele == {}, "Verlust: Quelle aus, nichts steht")
m.handle(ev("Newstate", "k1", ChannelState="6")); check(p.kanaele == {}, "alte Zuordnung ist vergessen")
a.vars = {("PJSIP/21-1", "ANLAGE_NR"): "21", ("PJSIP/22-2", "ANLAGE_NR"): "22"}
m.alle()
check(a.aktionen == ["CoreShowChannels"] and p.status is False, "alle(): Bestand angefordert, Quelle noch nicht gültig")
m.handle(ev("CoreShowChannel", "b1", Channel="PJSIP/21-1", ChannelState="6", CallerIDNum="21"))
m.handle(ev("CoreShowChannel", "b2", Channel="PJSIP/22-2", ChannelState="5", CallerIDNum="21"))
m.handle(ev("CoreShowChannel", "b3", Channel="PJSIP/leitung-1-3", ChannelState="6", CallerIDNum="0049171"))
check(p.status is False, "vor dem Ende des Bestands noch nicht gültig")
m.handle({"Event": "CoreShowChannelsComplete"}); m.warten()
check(p.status is True, "nach dem Bestand gültig")
check(p.kanaele == {"b1": ("21", "spricht"), "b2": ("22", "klingelt")}, f"beide wieder da: {p.kanaele}")

# Auflegen während des Bestands: nicht wieder anlegen
p, a, m = neu()
a.vars = {("PJSIP/21-1", "ANLAGE_NR"): "21"}
m.alle(); m.handle(ev("CoreShowChannel", "b1", Channel="PJSIP/21-1", ChannelState="6"))
m.handle(ev("Hangup", "b1")); m.handle({"Event": "CoreShowChannelsComplete"}); m.warten()
check(p.status is True and p.kanaele == {}, "inzwischen aufgelegt: kein Gespräch")

# Auflegen NACH Complete, VOR dem Ende des Übernahme-Fadens: kein Geist
import threading
class Langsam(Ami):
    def __init__(self):
        super().__init__(); self.da, self.los = threading.Event(), threading.Event()
    def getvar(self, kanal, name):
        self.da.set(); self.los.wait(5)
        return super().getvar(kanal, name)
p = FakePraesenz(); a = Langsam(); m = PraesenzAmi(p, a)
a.vars = {("PJSIP/21-1", "ANLAGE_NR"): "21"}
m.alle(); m.handle(ev("CoreShowChannel", "b1", Channel="PJSIP/21-1", ChannelState="6"))
m.handle({"Event": "CoreShowChannelsComplete"})
a.da.wait(5); m.handle(ev("Hangup", "b1")); a.los.set(); m.warten()
check(p.status is True and p.kanaele == {}, "Hangup während der Übernahme: kein Geister-Gespräch")
check(not m.weg and not m.uebernahme, "Merkliste nach dem Faden leer")

# Hangup eines unbekannten Kanals geht nicht weiter
p, a, m = neu(); m.handle(ev("Hangup", "zz")); check(p.verlauf == [], "unbekannter Hangup ignoriert")

# Bestand scheitert: Quelle bleibt aus
class Tot(Ami):
    def action(self, name, **f):
        return {}
p = FakePraesenz(); m = PraesenzAmi(p, Tot()); m.alle()
check(p.status is False, "ohne Antwort bleibt die Quelle aus")
m.handle({"Event": "CoreShowChannelsComplete"}); m.warten()
check(p.status is False, "ein verirrtes Ende macht die Quelle nicht gültig")

# Unbekannte Ereignisse stören nicht
p, a, m = neu(); m.handle({"Event": "Irgendwas"}); m.handle({}); check(p.kanaele == {}, "Unbekanntes ignoriert")
