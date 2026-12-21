"""Leitungsanzeige der Cisco-Telefone: dialog-Abos und NOTIFYs im Format der CME (cisco_dialog.py).
Start: tests/run.sh test_cisco_dialog"""
import os, re, socket, sys, time
from pathlib import Path
from xml.dom import minidom
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import cisco_dialog
from cisco_dialog import Abos, Gespraech, Quelle, notify_body

DATEN = Path(__file__).parent / "daten" / "cisco-dialog"
NS = "urn:x-cisco:parmams:xml:ns:dialog-info:dialog:callinfo-dialog"


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


def hdr(msg, name):
    m = re.search(rf"^{name}\s*:\s*(.*)$", msg, re.I | re.M)
    return m.group(1).strip() if m else ""


def body(msg):
    return msg.split("\r\n\r\n", 1)[1]


# ---------- Format ----------

g = Gespraech("21", "LABa", "c0ffee01-4711@anlage.test", "as-7f3e", "dev-91ab", "0612345678", "Test & Anrufer", False)
for name, version, args in (("gespraech", 5, ([g], [])),
                            ("gehalten", 6, ([Gespraech(**{**g.__dict__, "gehalten": True})], [])),
                            ("ende", 7, ([], [g]))):
    b = notify_body("21", "anlage.test", version, *args, voll=False)
    check(b == (DATEN / f"{name}.xml").read_text().strip(), f"notify_body = Fixture {name}")
    doc = minidom.parseString(b.encode())
    check(doc.documentElement.getAttribute("xmlns:call") == NS, f"{name}: Namensraum mit parmams")
    check(len(doc.getElementsByTagName("call:instance")) == 1, f"{name}: lesbar per minidom")
check(NS in cisco_dialog.CISCO_NS and cisco_dialog.CISCO_NS == NS, "Namensraum exakt")
leer = notify_body("21", "anlage.test", 1, [], [], voll=True)
check('notify-state="full"' in leer and "<dialog " not in leer, "voll ohne Gespräche: leere Liste")
anon = notify_body("21", "anlage.test", 1, [Gespraech("21", "", "x", "a", "b", "", "", False)], [], voll=True)
check("sip:anonymous@anlage.test" in anon, "ohne Gegennummer anonymous")


# ---------- Abos ----------

GERAETE = {"laba": "21", "labb": "21", "labc": "22"}


def abos(uhr=None):
    a = Abos(lambda g: GERAETE.get(g.lower(), ""), "192.0.2.10", 5074, "anlage.test")
    return a


def subscribe(nr, geraet, cid, expires=3600, to_tag="", from_tag="ft1", cseq=1, rr=True):
    zeilen = [f"SUBSCRIBE sip:{nr}@anlage.test SIP/2.0",
              "Via: SIP/2.0/UDP 192.0.2.10:5062;branch=z9hG4bKk1",
              "Via: SIP/2.0/TCP 10.0.0.5:51234;branch=z9hG4bKd1;received=10.0.0.5"]
    if rr:
        zeilen.append("Record-Route: <sip:192.0.2.10:5062;lr>")
    zeilen += [f"From: <sip:{nr}@anlage.test>;tag={from_tag}",
               f"To: <sip:{nr}@anlage.test>" + (f";tag={to_tag}" if to_tag else ""),
               f"Call-ID: {cid}", f"CSeq: {cseq} SUBSCRIBE", "Event: dialog",
               "Accept: application/dialog-info+xml", f"Expires: {expires}",
               "Contact: <sip:atpsh-11-1@192.0.2.10:5062>"]
    if geraet:
        zeilen.append(f"X-Telrise-Geraet: {geraet}")
    return "\r\n".join(zeilen + ["Content-Length: 0", "", ""])


def status(antwort):
    return antwort.split("\r\n", 1)[0]


a = abos()
antwort, notifies = a.subscribe(subscribe("21", "LABa", "abo-a"), ("192.0.2.10", 5062))
check(status(antwort) == "SIP/2.0 200 OK", "Abo angenommen")
check(";tag=" in hdr(antwort, "To") and hdr(antwort, "Contact").startswith("<sip:telrise@192.0.2.10:5074"),
      "Antwort mit To-Tag und Contact (topos)")
check(hdr(antwort, "Expires") == "3600", "Expires wie angefragt")
check(len(notifies) == 1 and 'notify-state="full"' in body(notifies[0]) and 'version="1"' in body(notifies[0]),
      "erstes NOTIFY voll, Version 1")
n = notifies[0]
check(n.startswith("NOTIFY sip:atpsh-11-1@192.0.2.10:5062 SIP/2.0"), "NOTIFY an den Contact des Abos")
check(hdr(n, "Route") == "<sip:192.0.2.10:5062;lr>", "Route-Satz aus Record-Route")
check(hdr(n, "Call-ID") == "abo-a" and hdr(n, "To") == "<sip:21@anlage.test>;tag=ft1", "im Abo-Dialog")
check(hdr(n, "From") == hdr(antwort, "To"), "From = To der Antwort (mit unserem Tag)")
check(hdr(n, "Event") == "dialog" and hdr(n, "Subscription-State").startswith("active;expires="), "Event/State")
check(hdr(n, "Content-Type") == "application/dialog-info+xml", "Content-Type")
check(int(hdr(n, "Content-Length")) == len(body(n).encode()), "Content-Length stimmt")
check(cisco_dialog.ziel(subscribe("21", "LABa", "x"), ("192.0.2.10", 9)) == ("192.0.2.10", 5062), "Ziel: oberste Record-Route")
check(cisco_dialog.ziel(subscribe("21", "LABa", "x", rr=False), ("192.0.2.10", 9)) == ("192.0.2.10", 5062), "Ziel: Contact")
check(cisco_dialog.ziel(subscribe("21", "LABa", "x"), ("1.2.3.4", 9), ("192.0.2.10",)) == ("192.0.2.10", 5062),
      "Ziel: Record-Route auf HOST_IP")
fremd_rr = subscribe("21", "LABa", "x").replace("Record-Route: <sip:192.0.2.10:5062;lr>", "Record-Route: <sip:203.0.113.7:5060;lr>")
check(cisco_dialog.ziel(fremd_rr, ("192.0.2.10", 5062), ("192.0.2.10",)) == ("192.0.2.10", 5062),
      "Ziel: Record-Route auf fremden Host gilt nicht (Contact von Kamailio)")
fremd_alle = fremd_rr.replace("atpsh-11-1@192.0.2.10:5062", "x@angreifer.example:5060")
check(cisco_dialog.ziel(fremd_alle, ("172.20.0.5", 5062), ("192.0.2.10",)) == ("172.20.0.5", 5062),
      "Ziel: fremde Record-Route und Contact -> Absender (Kamailio)")
_a = abos()
_a.subscribe(fremd_alle, ("192.0.2.10", 5062))
check(all(ab.ziel == ("192.0.2.10", 5062) for ab in _a.abos.values()), "Abo: NOTIFYs nie an den fremden Host")
check(a.hat_abo("LABa") and a.hat_abo("laba") and not a.hat_abo("LABb"), "hat_abo")
tag_a = re.search(r";tag=([^;>]+)", hdr(antwort, "To")).group(1)

antwort, notifies = a.subscribe(subscribe("21", "LABb", "abo-b", expires=99999), ("192.0.2.10", 5062))
check(hdr(antwort, "Expires") == "7200", "Expires höchstens 7200")
a.subscribe(subscribe("22", "LABc", "abo-c"), ("192.0.2.10", 5062))

# Gespräch von A: nur B bekommt es
g = Gespraech("21", "LABa", "call-1", "ast-1", "dev-1", "0612345678", "Anrufer", False)
raus = a.aendern(g, None)
check(len(raus) == 1 and hdr(raus[0][1], "Call-ID") == "abo-b", f"nur an B ({[hdr(t, 'Call-ID') for _, t in raus]})")
check(raus[0][0] == ("192.0.2.10", 5062), "Adresse = Kamailio")
b1 = body(raus[0][1])
check("<state>confirmed</state>" in b1 and 'pval="no"' not in b1 and 'notify-state="partial"' in b1, "confirmed, partial")
check('version="2"' in b1, "Version von B zählt hoch")
check('local-tag="ast-1" remote-tag="dev-1"' in b1, "local-tag = Asterisk, remote-tag = Gerät (für Forts.)")
cseq1 = int(hdr(raus[0][1], "CSeq").split()[0])
raus = a.aendern(Gespraech(**{**g.__dict__, "gehalten": True}), None)
check(len(raus) == 1 and 'pval="no"' in body(raus[0][1]) and 'version="3"' in body(raus[0][1]), "Halten: pval=no")
check(int(hdr(raus[0][1], "CSeq").split()[0]) == cseq1 + 1, "CSeq je Abo +1")
raus = a.aendern(None, g)
check(len(raus) == 1 and "<state>terminated</state>" in body(raus[0][1]) and 'version="4"' in body(raus[0][1]),
      "Auflegen: terminated")
check(a.aendern(None, g) == [], "Ende eines unbekannten Gesprächs: nichts")

# Gespräch auf 22: nichts an die Abos von 21
raus = a.aendern(Gespraech("22", "LABc", "call-2", "a", "b", "", "", False), None)
check(len(raus) == 0, "Gespräch von 22: kein NOTIFY (C selbst nicht, 21 nicht)")
raus = a.aendern(Gespraech("22", "LABz", "call-3", "a", "b", "", "", False), None)
check([hdr(t, "Call-ID") for _, t in raus] == ["abo-c"], "anderes Gerät von 22: nur an C")
raus = a.aendern(Gespraech("21", "", "call-4", "a", "b", "", "", False), None)
check(sorted(hdr(t, "Call-ID") for _, t in raus) == ["abo-a", "abo-b"], "Gerät unbekannt: an alle der Nummer")
a.aendern(None, Gespraech("21", "", "call-4", "a", "b", "", "", False))

# neues Abo, während auf 21 gehalten wird: erstes NOTIFY voll mit dem gehaltenen Gespräch
a.aendern(Gespraech(**{**g.__dict__, "gehalten": True}), None)
antwort, notifies = a.subscribe(subscribe("21", "LABb", "abo-b2"), ("192.0.2.10", 5062))
b2 = body(notifies[0])
check('notify-state="full"' in b2 and "call-1" in b2 and 'pval="no"' in b2, "neues Abo: voll mit gehaltenem Gespräch")
check(sum(1 for t in a.abos.values() if t.geraet.lower() == "labb") == 1, "neues Abo ersetzt das alte desselben Geräts")
a.aendern(None, g)

# Auffrischen und Beenden im Dialog
tag_b2 = re.search(r";tag=([^;>]+)", hdr(antwort, "To")).group(1)
antwort, notifies = a.subscribe(subscribe("21", "", "abo-b2", expires=600, to_tag=tag_b2, cseq=2), ("192.0.2.10", 5062))
check(status(antwort) == "SIP/2.0 200 OK" and hdr(antwort, "Expires") == "600" and len(notifies) == 1, "Auffrischen")
antwort, notifies = a.subscribe(subscribe("21", "", "abo-b2", expires=0, to_tag=tag_b2, cseq=3), ("192.0.2.10", 5062))
check(status(antwort) == "SIP/2.0 200 OK" and len(notifies) == 1
      and hdr(notifies[0], "Subscription-State").startswith("terminated"), "expires=0 -> terminated")
check(not a.hat_abo("LABb"), "danach kein Abo")
antwort, _ = a.subscribe(subscribe("21", "", "abo-b2", to_tag=tag_b2, cseq=4), ("192.0.2.10", 5062))
check(status(antwort).startswith("SIP/2.0 481"), "beendetes Abo: 481")
antwort, n = a.subscribe(subscribe("21", "", "erfunden", to_tag="xyz"), ("192.0.2.10", 5062))
check(status(antwort).startswith("SIP/2.0 481") and n == [], "unbekanntes Abo im Dialog: 481")
antwort, n = a.subscribe(subscribe("21", "LABb", "abo-a", to_tag=tag_a, from_tag="anders"), ("192.0.2.10", 5062))
check(status(antwort).startswith("SIP/2.0 481"), "falscher From-Tag: 481")

# zweite Sperre hinter Kamailio
antwort, n = a.subscribe(subscribe("22", "LABa", "fremd"), ("192.0.2.10", 5062))
check(status(antwort).startswith("SIP/2.0 403") and n == [] and "fremd" not in str(list(a.abos)), "fremde Nummer: 403")
antwort, n = a.subscribe(subscribe("21", "", "ohne"), ("192.0.2.10", 5062))
check(status(antwort).startswith("SIP/2.0 403") and n == [], "ohne X-Telrise-Geraet: 403")
antwort, n = a.subscribe(subscribe("21", "unbekannt", "ohne2"), ("192.0.2.10", 5062))
check(status(antwort).startswith("SIP/2.0 403"), "unbekanntes Gerät: 403")
antwort, n = a.subscribe(subscribe("21", "LABb", "gleich-weg", expires=0), ("192.0.2.10", 5062))
check(status(antwort) == "SIP/2.0 200 OK" and len(n) == 1 and "terminated" in hdr(n[0], "Subscription-State")
      and not a.hat_abo("LABb"), "erstes Abo mit expires=0: gleich terminated")

# Ablauf
jetzt = time.time()
check(a.abgelaufen(jetzt) == [], "noch nichts abgelaufen")
raus = a.abgelaufen(jetzt + 7300)
check(len(raus) == 2 and all("terminated" in hdr(t, "Subscription-State") for _, t in raus), "abgelaufen -> terminated")
check(not a.hat_abo("LABa") and a.abos == {}, "danach keine Abos")
a.subscribe(subscribe("21", "LABa", "abo-a3"), ("192.0.2.10", 5062))
check(a.hat_abo("LABa"), "wieder da")
check(not a.abos[next(iter(a.abos))].ablauf < time.time(), "Ablauf in der Zukunft")
a.abos[next(iter(a.abos))].ablauf = time.time() - 1
check(not a.hat_abo("LABa"), "hat_abo: abgelaufenes zählt nicht, auch vor dem Aufräumen")
# Nummer des Geräts geändert: Abo der alten Nummer endet
a = abos()
a.subscribe(subscribe("21", "LABa", "abo-n"), ("192.0.2.10", 5062))
GERAETE["laba"] = "23"
raus = a.abgelaufen(time.time())
check(len(raus) == 1 and "terminated" in hdr(raus[0][1], "Subscription-State") and not a.hat_abo("LABa"),
      "andere Nummer: Abo endet mit terminated")
GERAETE["laba"] = "21"
# 481 auf ein NOTIFY: Abo weg
a.subscribe(subscribe("21", "LABa", "abo-481"), ("192.0.2.10", 5062))
a.weg("abo-481")
check(not a.hat_abo("LABa"), "weg(): Abo entfernt")


# Wer hat angenommen (Kamailio, x-telrise-angenommen): das annehmende Gerät sieht sein eigenes Gespräch nicht
a = abos()
a.subscribe(subscribe("21", "LABa", "abo-a"), ("192.0.2.10", 5062))
a.subscribe(subscribe("21", "LABb", "abo-b"), ("192.0.2.10", 5062))
check(a.angenommen("call-9", "LABa") == [], "Meldung vor dem Gespräch: noch nichts zu senden")
raus = a.aendern(Gespraech("21", "", "call-9", "ast-9", "dev-9", "0612345678", "", False), None)
check([hdr(t, "Call-ID") for _, t in raus] == ["abo-b"], f"Meldung zuerst: nur an B {[hdr(t, 'Call-ID') for _, t in raus]}")
raus = a.aendern(None, Gespraech("21", "", "call-9", "ast-9", "dev-9", "0612345678", "", False))
check([hdr(t, "Call-ID") for _, t in raus] == ["abo-b"], "Ende: nur an B")
g10 = Gespraech("21", "", "call-10", "ast-10", "dev-10", "0612345678", "", False)
raus = a.aendern(g10, None)
check(sorted(hdr(t, "Call-ID") for _, t in raus) == ["abo-a", "abo-b"], "AMI zuerst: Gerät unbekannt, an alle")
raus = a.angenommen("call-10", "laba")
check([(hdr(t, "Call-ID"), "<state>terminated</state>" in body(t), "call-10" in body(t)) for _, t in raus]
      == [("abo-a", True, True)], "Meldung danach: A bekommt terminated für sein eigenes Gespräch, B nichts")
raus = a.aendern(Gespraech(**{**g10.__dict__, "gehalten": True}), None)
check([hdr(t, "Call-ID") for _, t in raus] == ["abo-b"], "Halten danach (Gerät leer von der Quelle): nur an B")
antwort, notifies = a.subscribe(subscribe("21", "LABa", "abo-a2"), ("192.0.2.10", 5062))
check("call-10" not in body(notifies[0]), "neues Abo von A: eigenes Gespräch nicht in der vollen Liste")
raus = a.aendern(None, g10)
check([hdr(t, "Call-ID") for _, t in raus] == ["abo-b"], "Auflegen: nur an B")
check(a.angenommen("call-11", "LABz") == [] and a.angenommen("", "LABa") == [], "unbekanntes Gerät/leere Call-ID: nichts")

# ---------- Quelle (AMI) ----------

K = "PJSIP/kamailio-"


class Ami:
    def __init__(self):
        self.vars, self.aktionen, self.bestand = {}, [], []
        self.ev = None

    def kanal(self, n, nr="21", geraet="LABa", uid=None):
        self.vars[K + n] = {"ANLAGE_NR": nr, "GERAET": geraet, "CHANNEL(pjsip,call-id)": "call-" + n,
                            "CHANNEL(pjsip,local_tag)": "ast-" + n, "CHANNEL(pjsip,remote_tag)": "dev-" + n}

    def getvar(self, ch, name):
        return self.vars.get(ch, {}).get(name, "")

    def action(self, name, **f):
        self.aktionen.append(name)
        if name == "CoreShowChannels" and self.ev:
            for e in self.bestand:
                self.ev({"Event": "CoreShowChannel", **e})
            self.ev({"Event": "CoreShowChannelsComplete"})
        return {"Response": "Success"}


def neu():
    a = abos()
    a.subscribe(subscribe("21", "LABa", "abo-a"), ("192.0.2.10", 5062))
    a.subscribe(subscribe("21", "LABb", "abo-b"), ("192.0.2.10", 5062))
    ami, gesendet = Ami(), []

    def senden(liste):
        # Reihenfolge = Nummerierung (Version/CSeq): gesendet wird unter der Sperre der Abos
        assert a.lock._is_owned(), "senden außerhalb der Sperre der Abos"
        gesendet.extend(liste)
    q = Quelle(a, ami, senden)
    ami.ev = q.handle
    return a, ami, q, gesendet


def ev(art, n, **f):
    return {"Event": art, "Channel": K + n, "Uniqueid": "u-" + n, **f}


def an(gesendet):
    return [(hdr(t, "Call-ID"), re.search(r"<state>(\w+)</state>", body(t)).group(1) if "<state>" in body(t) else "",
             'pval="no"' in body(t)) for _, t in gesendet]


a, ami, q, gesendet = neu()
ami.kanal("1")
q.handle(ev("Newchannel", "1", ChannelState="4", CallerIDNum="21"))
q.handle({"Event": "UserEvent", "UserEvent": "AnlageNr", "Nummer": "21", "Uniqueid": "u-1", "Channel": K + "1"})
q.handle(ev("Newstate", "1", ChannelState="5"))
check(gesendet == [], "Newchannel(4)/Klingeln: kein NOTIFY (early nie)")
q.handle(ev("Newstate", "1", ChannelState="6", ConnectedLineNum="0612345678", ConnectedLineName="Anrufer"))
check(an(gesendet) == [("abo-b", "confirmed", False)], f"Annehmen: confirmed nur an B {an(gesendet)}")
check("Anrufer" in body(gesendet[0][1]) and "0612345678" in body(gesendet[0][1]) and "call-1" in body(gesendet[0][1]),
      "Gegenseite und Call-ID")
gesendet.clear()
q.handle(ev("Hold", "1"))
check(an(gesendet) == [("abo-b", "confirmed", True)], "Hold: gehalten")
gesendet.clear()
q.handle(ev("Unhold", "1"))
check(an(gesendet) == [("abo-b", "confirmed", False)], "Unhold: wieder confirmed")
gesendet.clear()
q.handle(ev("Hangup", "1"))
check(an(gesendet) == [("abo-b", "terminated", False)], "Hangup: terminated")
gesendet.clear()
q.handle(ev("Hangup", "1"))
check(gesendet == [], "doppeltes Hangup: nichts")
# Leitung (kein Gerät) wird nicht gemeldet
q.handle({"Event": "Newstate", "Channel": "PJSIP/leitung-1-0001", "Uniqueid": "l1", "ChannelState": "6"})
check(gesendet == [], "Kanäle der Leitungen zählen nicht")
# Kanal ohne Wählplan (Forts. mit Replaces): Nummer aus CallerIDNum, Gerät aus der Kopfzeile
ami.vars[K + "2"] = {"PJSIP_HEADER(read,X-Telrise-Geraet)": "LABb", "CHANNEL(pjsip,call-id)": "call-2",
                     "CHANNEL(pjsip,local_tag)": "ast-2", "CHANNEL(pjsip,remote_tag)": "dev-2"}
q.handle(ev("Newstate", "2", ChannelState="6", CallerIDNum="21"))
check(an(gesendet) == [("abo-a", "confirmed", False)], f"Forts.-Kanal von B: nur an A {an(gesendet)}")
gesendet.clear()
q.handle(ev("Hangup", "2"))
gesendet.clear()
# Gespräch auf 22: nichts an 21
ami.kanal("3", nr="22", geraet="LABc")
q.handle({"Event": "UserEvent", "UserEvent": "AnlageNr", "Nummer": "22", "Uniqueid": "u-3", "Channel": K + "3"})
q.handle(ev("Newstate", "3", ChannelState="6"))
check(gesendet == [], "Gespräch auf 22: kein NOTIFY an die Abos von 21")

# Verbindung verloren: alles terminated; danach Bestand per CoreShowChannels -> confirmed (Review Focus 3)
a, ami, q, gesendet = neu()
ami.kanal("4", geraet="LABa")
q.handle({"Event": "UserEvent", "UserEvent": "AnlageNr", "Nummer": "21", "Uniqueid": "u-4", "Channel": K + "4"})
q.handle(ev("Newstate", "4", ChannelState="6"))
q.handle(ev("Hold", "4"))
gesendet.clear()
q.handle({"Event": "TelriseVerbindungVerloren"})
check(an(gesendet) == [("abo-b", "terminated", False)], f"Verbindung weg: terminated {an(gesendet)}")
check(a.gespraeche == {}, "keine Gespräche mehr")
gesendet.clear()
ami.bestand = [{"Channel": K + "4", "Uniqueid": "u-4", "ChannelState": "6", "CallerIDNum": "21",
                "ConnectedLineNum": "0612345678", "ConnectedLineName": "Anrufer"},
               {"Channel": K + "5", "Uniqueid": "u-5", "ChannelState": "5", "CallerIDNum": "21"},
               {"Channel": "PJSIP/leitung-x", "Uniqueid": "u-6", "ChannelState": "6"}]
q.alle()
q.warten()
check(an(gesendet) == [("abo-b", "confirmed", False)], f"Bestand: confirmed ohne pval, nie frei {an(gesendet)}")
check("call-4" in body(gesendet[0][1]), "Bestand mit Call-ID des Kanals")
gesendet.clear()
antwort, notifies = a.subscribe(subscribe("21", "LABb", "abo-b9"), ("192.0.2.10", 5062))
check("call-4" in body(notifies[0]), "Neu-Abo nach Neustart sieht das Gespräch")
q.handle(ev("Hold", "4"))
check(an(gesendet) == [("abo-b9", "confirmed", True)], f"erneutes Hold: gehalten {an(gesendet)}")
gesendet.clear()
q.handle(ev("Hangup", "4"))
check(an(gesendet) == [("abo-b9", "terminated", False)], "Hangup nach Bestand: terminated")

# Anruf nach draußen: ConnectedLineNum „s“ (Dial mit b(amt-kanal^s^1)) -> gewählte Nummer aus AUFNAHME_EXTERN
a, ami, q, gesendet = neu()
ami.kanal("8", geraet="LABa")
ami.vars[K + "8"]["AUFNAHME_EXTERN"] = "+493027999"
q.handle(ev("Newstate", "8", ChannelState="6", ConnectedLineNum="s", ConnectedLineName="s"))
t = body(gesendet[0][1])
check("sip:+493027999@" in t and "sip:s@" not in t and ">s<" not in t, f"nach draußen: gewählte Nummer statt s {t}")
gesendet.clear()
q.handle(ev("BridgeEnter", "8", ConnectedLineNum="s", ConnectedLineName=""))
check(gesendet == [], f"BridgeEnter mit s überschreibt die Nummer nicht {an(gesendet)}")
q.handle(ev("BridgeEnter", "8", ConnectedLineNum="+493027999", ConnectedLineName="Echo"))
check("Echo" in body(gesendet[0][1]) and "sip:+493027999@" in body(gesendet[0][1]), "BridgeEnter mit Nummer und Name gilt")
gesendet.clear()
q.handle(ev("Hold", "8"))
check("sip:+493027999@" in body(gesendet[0][1]), "Halten behält die Nummer")
# ohne Ersatz: „s“ wird nicht angezeigt (anonymous), eine echte Nummer bleibt unverändert
a, ami, q, gesendet = neu()
ami.kanal("9", geraet="LABa")
q.handle(ev("Newstate", "9", ChannelState="6", ConnectedLineNum="s"))
check("sip:s@" not in body(gesendet[0][1]) and "anonymous" in body(gesendet[0][1]), "s ohne Ersatz: anonymous")
a, ami, q, gesendet = neu()
ami.kanal("10", geraet="LABa")
ami.vars[K + "10"]["AUFNAHME_EXTERN"] = "+499999"
q.handle(ev("Newstate", "10", ChannelState="6", ConnectedLineNum="0612345678"))
check("sip:0612345678@" in body(gesendet[0][1]), "echte ConnectedLineNum geht vor")

# alle() ohne vorheriges VERLOREN: was noch bekannt ist, endet
a, ami, q, gesendet = neu()
ami.kanal("7", geraet="LABa")
q.handle(ev("Newstate", "7", ChannelState="6"))
gesendet.clear()
q.alle()
q.warten()
check(an(gesendet) == [("abo-b", "terminated", False)], f"alle(): Bekanntes endet {an(gesendet)}")


# ---------- Abos über einen Neustart von telrise (Datei im Konfigurationsordner) ----------

import json, stat, tempfile
ordner = Path(tempfile.mkdtemp())
datei = ordner / "cisco-dialog-abos.json"


def abos_datei(uhr=time.time):
    return Abos(lambda g: GERAETE.get(g.lower(), ""), "192.0.2.10", 5074, "anlage.test", uhr=uhr, datei=datei)


a = abos_datei()
antwort, notifies = a.subscribe(subscribe("21", "LABa", "abo-p"), ("192.0.2.10", 5062))
tag_p = re.search(r";tag=([^;>]+)", hdr(antwort, "To")).group(1)
a.aendern(Gespraech("21", "LABb", "call-p0", "a", "b", "", "", False), None)     # Version 2, CSeq 2
check(datei.exists() and stat.S_IMODE(datei.stat().st_mode) == 0o600, "Datei angelegt, 0600")
check([f.name for f in ordner.iterdir()] == [datei.name], "keine Reste vom atomaren Schreiben")
inhalt = json.loads(datei.read_text())
check(len(inhalt["abos"]) == 1 and inhalt["abos"][0]["call_id"] == "abo-p" and inhalt["abos"][0]["cseq"] == 2
      and inhalt["abos"][0]["version"] == 2 and inhalt["abos"][0]["geraet"] == "LABa", "Abo mit CSeq und Version gespeichert")
check(not any("call-p0" in json.dumps(x) for x in inhalt["abos"]), "Gespräche stehen nicht in der Datei")
b = abos_datei()
check(b.hat_abo("LABa"), "neue Instanz lädt das Abo")
antwort, notifies = b.subscribe(subscribe("21", "", "abo-p", expires=600, to_tag=tag_p, cseq=2), ("192.0.2.10", 5062))
check(status(antwort) == "SIP/2.0 200 OK", f"Auffrischen nach Neustart: 200, nicht 481 ({status(antwort)})")
check(int(hdr(notifies[0], "CSeq").split()[0]) == 3 and 'version="3"' in body(notifies[0]),
      "CSeq und Version zählen nach dem Laden weiter")
check(hdr(notifies[0], "Route") == "<sip:192.0.2.10:5062;lr>" and notifies[0].startswith("NOTIFY sip:atpsh-11-1@"),
      "Route und Ziel nach dem Laden")
c = abos_datei(uhr=lambda: time.time() + 10000)
check(not c.abos, "abgelaufene Abos werden beim Laden verworfen")
datei.write_text("kaputt")
check(not abos_datei().abos, "unlesbare Datei: ohne Abos weiter")

# nach dem Laden: sobald der Bestand von Asterisk da ist, ein volles NOTIFY mit dem aktuellen Stand
datei.unlink()
a = abos_datei()
a.subscribe(subscribe("21", "LABa", "abo-q"), ("192.0.2.10", 5062))
b = abos_datei()
ami, gesendet = Ami(), []


def senden_b(liste):
    assert b.lock._is_owned(), "senden außerhalb der Sperre der Abos"
    gesendet.extend(liste)


q = Quelle(b, ami, senden_b)
ami.ev = q.handle
ami.kanal("8", geraet="LABb")
ami.bestand = [{"Channel": K + "8", "Uniqueid": "u-8", "ChannelState": "6", "CallerIDNum": "21"}]
q.alle()
q.warten()
voll = [t for _, t in gesendet if 'notify-state="full"' in body(t)]
check(len(voll) == 1 and hdr(voll[0], "Call-ID") == "abo-q", f"nach dem Bestand: volles NOTIFY an das geladene Abo {an(gesendet)}")
check("call-8" in body(voll[0]) and "<state>confirmed</state>" in body(voll[0]) and gesendet[-1][1] == voll[0],
      "gehaltenes Gespräch nach dem Bestand: confirmed (nie frei), volles NOTIFY zuletzt")
gesendet.clear()
q.alle()
q.warten()
check(not [t for _, t in gesendet if 'notify-state="full"' in body(t)], "volles NOTIFY nur einmal nach dem Laden")

# Befund 8: ohne Abo keine getvar-Rundreisen; ein neues Abo holt den Stand nach
a = abos()
ami, gesendet = Ami(), []
q = Quelle(a, ami, lambda liste: gesendet.extend(liste))
ami.kanal("20", geraet="LABa")
ami.kanal("22", geraet="LABa")
aufrufe, _orig = [], ami.getvar
ami.getvar = lambda ch, n: (aufrufe.append(n), _orig(ch, n))[1]
q.handle({"Event": "UserEvent", "UserEvent": "AnlageNr", "Nummer": "21", "Uniqueid": "u-20", "Channel": K + "20"})
q.handle(ev("Newstate", "20", ChannelState="6", ConnectedLineNum="0612345678"))
q.handle(ev("BridgeEnter", "20", ConnectedLineNum="0699", ConnectedLineName="Neu"))
q.handle(ev("Hold", "20"))
q.handle(ev("Newstate", "22", ChannelState="6"))
q.handle(ev("Hangup", "22"))
check(aufrufe == [] and gesendet == [] and list(q.offen) == ["u-20"], "ohne Abo: keine getvar, nur gemerkt")
antwort, notifies = a.subscribe(subscribe("21", "LABb", "abo-n8"), ("192.0.2.10", 5062))
q._nach.join(2)
check(an(gesendet) == [("abo-n8", "confirmed", True)], f"neues Abo: Gespräch nachgeholt, gehalten {an(gesendet)}")
check("call-20" in body(gesendet[0][1]) and "0699" in body(gesendet[0][1]) and aufrufe and q.offen == {},
      "nachgeschlagen mit der Gegenseite aus BridgeEnter")
gesendet.clear()
q.handle(ev("Hangup", "20"))
check(an(gesendet) == [("abo-n8", "terminated", False)], "Hangup danach: terminated")

# ---------- sharedline.Agent: SUBSCRIBE über den Socket ----------

import sharedline

GERAETE = {"laba": "21", "labb": "21", "labc": "22"}
agent = sharedline.Agent("127.0.0.1", "127.0.0.1", 0, "127.0.0.1:5062", lambda n: {}, "anlage.test")
agent.cisco = Abos(lambda g: GERAETE.get(g.lower(), ""), "127.0.0.1", agent.sock.getsockname()[1], "anlage.test")
kam = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
kam.bind(("127.0.0.1", 0))
kam.settimeout(2)
kp = kam.getsockname()[1]
ziel = ("127.0.0.1", agent.sock.getsockname()[1])
msg = subscribe("21", "LABa", "sock-a").replace("192.0.2.10:5062", f"127.0.0.1:{kp}")
kam.sendto(msg.encode(), ziel)
antworten, zeiten = [], []
for _ in range(2):
    antworten.append(kam.recvfrom(65535)[0].decode())
    zeiten.append(time.monotonic())
check(any(t.startswith("SIP/2.0 200") for t in antworten), "Agent: 200 auf SUBSCRIBE")
check(antworten[0].startswith("SIP/2.0 200") and zeiten[1] - zeiten[0] >= 0.15,
      "Agent: erstes NOTIFY erst nach der 200 und einer Pause (topos)")
check(any(t.startswith("NOTIFY ") and 'notify-state="full"' in t for t in antworten), "Agent: erstes NOTIFY an Kamailio")
check(agent.cisco.hat_abo("LABa"), "Agent: Abo angelegt")
# x-telrise-angenommen von Kamailio: Gerät zur Call-ID
check(len(agent.cisco.aendern(Gespraech("21", "", "call-s1", "ast-s", "dev-s", "", "", False), None)) == 1,
      "Gespräch an 21, Gerät unbekannt (nicht gesendet)")
kam.sendto(("NOTIFY sip:telrise@127.0.0.1 SIP/2.0\r\nVia: SIP/2.0/UDP 127.0.0.1:%d;branch=z9hG4bKn1\r\n"
            "From: <sip:kamailio@127.0.0.1>;tag=k1\r\nTo: <sip:telrise@127.0.0.1>\r\nCall-ID: n1\r\nCSeq: 1 NOTIFY\r\n"
            "Event: x-telrise-angenommen\r\nX-Telrise-Call: call-s1\r\nX-Telrise-Geraet: LABa\r\nContent-Length: 0\r\n\r\n" % kp).encode(), ziel)
antworten = [kam.recvfrom(65535)[0].decode() for _ in range(2)]
check(any(t.startswith("SIP/2.0 200") for t in antworten), "x-telrise-angenommen: 200")
check(any(t.startswith("NOTIFY ") and "call-s1" in t and "<state>terminated</state>" in t for t in antworten),
      "x-telrise-angenommen: A bekommt terminated für sein eigenes Gespräch")
# fremde Quelle: 403, kein Abo
agent2 = sharedline.Agent("127.0.0.1", "10.9.9.9", 0, "127.0.0.1:5062", lambda n: {}, "anlage.test")
agent2.cisco = Abos(lambda g: GERAETE.get(g.lower(), ""), "10.9.9.9", 5074, "anlage.test")
fremd = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
fremd.bind(("127.0.0.2", 0))
fremd.settimeout(2)
fremd.sendto(msg.encode(), ("127.0.0.1", agent2.sock.getsockname()[1]))
check(fremd.recvfrom(65535)[0].decode().startswith("SIP/2.0 403"), "fremde Quelle: 403")
check(not agent2.cisco.hat_abo("LABa"), "fremde Quelle: kein Abo")
# senden(): Liste von (Adresse, Text)
agent.senden([(("127.0.0.1", kp), "NOTIFY sip:x SIP/2.0\r\n\r\n")])
check(kam.recvfrom(65535)[0].decode().startswith("NOTIFY sip:x"), "Agent.senden")
# Befund 2: Absender nur Kamailio (172.16.0.0/12, nicht 172.105.x), 481 nur von Kamailio
check(agent._von_kamailio(("172.20.0.5", 1)) and agent._von_kamailio(("127.0.0.1", 1))
      and not agent._von_kamailio(("172.105.1.1", 1)) and not agent._von_kamailio(("172.32.0.1", 1))
      and not agent._von_kamailio(("127.0.0.2", 1)) and not agent._von_kamailio(("x", 1)), "_von_kamailio")
antworten403 = []
agent2._reply = lambda req, addr, status, extra=None: antworten403.append((addr, status))
agent2._dialog_abo(subscribe("21", "LABa", "pub-a"), ("172.105.1.1", 5060))
check(antworten403 == [(("172.105.1.1", 5060), "403 Forbidden")] and not agent2.cisco.hat_abo("LABa"),
      "SUBSCRIBE von 172.105.1.1: 403, kein Abo")
ab481 = next(ab for ab in agent.cisco.abos.values() if ab.call_id == "sock-a")
antwort481 = ("SIP/2.0 481 Call/Transaction Does Not Exist\r\nVia: SIP/2.0/UDP 127.0.0.1;branch=z9hG4bKq\r\n"
              "From: x;tag=a\r\nTo: y;tag=b\r\nCall-ID: sock-a\r\nCSeq: %d NOTIFY\r\nContent-Length: 0\r\n\r\n" % ab481.cseq)
fremd.sendto(antwort481.encode(), ("127.0.0.1", agent.sock.getsockname()[1]))
time.sleep(0.3)
check(agent.cisco.hat_abo("LABa"), "481 von fremder Quelle: Abo bleibt")
kam.sendto(antwort481.encode(), ziel)
time.sleep(0.3)
check(not agent.cisco.hat_abo("LABa"), "481 von Kamailio: Abo weg")

# Befund 4: erstes NOTIFY per Timer (Empfang blockiert nicht), Reihenfolge, 404 -> einmal neu
kam.settimeout(0.5)
try:
    while True:
        kam.recvfrom(65535)
except socket.timeout:
    pass
kam.settimeout(2)
sharedline.DIALOG_NOTIFY_PAUSE = 0.4
kam.sendto(subscribe("21", "LABb", "sock-b").replace("192.0.2.10:5062", f"127.0.0.1:{kp}").encode(), ziel)
t0 = time.monotonic()
r = kam.recvfrom(65535)[0].decode()
check(r.startswith("SIP/2.0 200"), "neues Abo: 200 sofort")
# während der Pause: ein zweites Abo wird sofort beantwortet (Empfangsthread frei), ein Gespräch wartet hinter dem ersten
kam.sendto(subscribe("21", "LABc", "sock-c").replace("192.0.2.10:5062", f"127.0.0.1:{kp}").encode(), ziel)
r2 = kam.recvfrom(65535)[0].decode()
check(r2.startswith("SIP/2.0 403") and time.monotonic() - t0 < 0.3, "Empfang während der Pause nicht blockiert")
with agent.cisco.lock:
    agent.senden(agent.cisco.aendern(Gespraech("21", "LABa", "call-s2", "ast-2", "dev-2", "", "", False), None))
n1 = kam.recvfrom(65535)[0].decode()
check(time.monotonic() - t0 >= 0.35, "erstes NOTIFY nach der Pause")
# Gespräch während der Pause: ein einziges volles NOTIFY mit dem jetzigen Stand statt zweier, die sich in Kamailio
# überholen können (Z5)
check(n1.startswith("NOTIFY ") and 'notify-state="full"' in n1 and "call-s2" in n1,
      "nach der Pause ein volles NOTIFY mit dem wartenden Gespräch")
kam.settimeout(0.3)
try:
    kam.recvfrom(65535)
    check(False, "nur ein NOTIFY nach der Pause")
except socket.timeout:
    check(True, "nur ein NOTIFY nach der Pause")
kam.settimeout(2)
ab_b = next(ab for ab in agent.cisco.abos.values() if ab.call_id == "sock-b")
v = ab_b.version
kam.sendto(("SIP/2.0 404 Not here\r\nVia: SIP/2.0/UDP 127.0.0.1;branch=z9hG4bKr\r\nFrom: x;tag=a\r\nTo: y;tag=b\r\n"
            "Call-ID: sock-b\r\nCSeq: %s\r\nContent-Length: 0\r\n\r\n" % hdr(n1, "CSeq")).encode(), ziel)
n3 = kam.recvfrom(65535)[0].decode()
check(n3.startswith("NOTIFY ") and 'notify-state="full"' in n3 and "call-s2" in n3 and ab_b.version == v + 1,
      "404 auf das erste NOTIFY: neues volles NOTIFY")
kam.sendto(("SIP/2.0 404 Not here\r\nVia: SIP/2.0/UDP 127.0.0.1;branch=z9hG4bKr\r\nFrom: x;tag=a\r\nTo: y;tag=b\r\n"
            "Call-ID: sock-b\r\nCSeq: %s\r\nContent-Length: 0\r\n\r\n" % hdr(n1, "CSeq")).encode(), ziel)
kam.settimeout(0.8)
try:
    kam.recvfrom(65535)
    check(False, "zweites 404: kein weiteres NOTIFY")
except socket.timeout:
    check(True, "zweites 404: kein weiteres NOTIFY")
kam.settimeout(2)
# Auffrischen: ohne Pause
tag_sb = _tag_von = re.search(r";tag=([^;>\s]+)", hdr(r, "To")).group(1)
kam.sendto(subscribe("21", "", "sock-b", to_tag=tag_sb, cseq=2).replace("192.0.2.10:5062", f"127.0.0.1:{kp}").encode(), ziel)
t1 = time.monotonic()
r = kam.recvfrom(65535)[0].decode()
n4 = kam.recvfrom(65535)[0].decode()
check(r.startswith("SIP/2.0 200") and n4.startswith("NOTIFY ") and time.monotonic() - t1 < 0.3, "Auffrischen: NOTIFY ohne Pause")
print("alle ok")
