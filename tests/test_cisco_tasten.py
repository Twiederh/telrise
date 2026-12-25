"""Phone-Button-Templates: Prüfung, Belegung in der Telefondatei, BLF-Abos (cisco_tasten, cisco_geraete, cisco_blf)"""
import os
import sys
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import cisco_blf
import cisco_geraete
import cisco_tasten
from cisco_web import AppError

L = {"art": "leitung"}
assert cisco_tasten.pruefen([L, {"art": "blf", "number": "22", "label": " A  B "}, {"art": "leer"}]) == \
    [L, {"art": "blf"}]             # das Template legt nur die Art fest
for falsch in ([], [{"art": "leer"}], [L] * 6, [L] * 11, [L, {"art": "x"}]):
    try:
        cisco_tasten.pruefen(falsch)
    except AppError:
        continue
    raise AssertionError(falsch)

tasten = [L, {"art": "blf"}, {"art": "leer"}, L, {"art": "kurzwahl"}, {"art": "blf_holen"}, {"art": "kurzwahl"}, {"art": "kurzwahl"}]
belegung = [{"taste": 2, "art": "blf", "number": "22", "label": "Anna & Co"}, {"taste": 6, "art": "blf_holen", "number": "23", "label": "Bernd"},
            {"taste": 5, "number": "030123", "label": ""}, {"taste": 3, "number": "77", "label": "auf freier Taste"},
            {"number": "99", "label": "Eigene"}]
umg = {"host": "192.0.2.1", "tasten": tasten, "kurzwahl": belegung}
geraet = {"name": "T", "password": "p", "mac": "AABBCCDDEEFF", "port": 1}
x = ET.fromstring(cisco_geraete.telefondatei("8845", geraet, [{"nummer": "21", "anzeige": "21"}, {"nummer": "24", "anzeige": "24"}], umg))
zeilen = [(z.get("button"), z.get("lineIndex"), z.findtext("featureID"), z.findtext("featureLabel"), z.findtext("featureOptionMask"))
          for z in x.iter("line")]
assert zeilen == [("1", "1", "9", "21", None), ("4", "2", "9", "24", None), ("2", None, "21", "Anna & Co", "0"), ("5", None, "2", "030123", None),
                  ("6", None, "21", "Bernd", "1"), ("7", None, "2", "Eigene", None), ("9", None, "2", "auf freier Taste", None)], zeilen
assert x.findtext("vendorConfig/lineMode") == "1"
assert cisco_geraete.tastenplan(None, 2, [{"number": "99"}, {"number": "22", "art": "blf"}]) == \
    ([1, 2], [(3, {"number": "99", "art": "kurzwahl"}), (4, {"number": "22", "art": "blf"})])
# Kurzwahlen rücken mit den Leitungen, Lücken bleiben, und zurück ist alles wie vorher
kw = [{"number": "22", "label": "A", "art": "blf_holen"}, {"number": "+4917", "label": "H"}, {"number": "+4918", "label": "P"}]
def plan(tpl, k): return [(i, e["number"], e["art"]) for i, e in cisco_geraete.tastenplan(tpl, 1, k)[1]]
soll = [("22", "blf_holen"), ("+4917", "kurzwahl"), ("+4918", "kurzwahl")]
for tpl, ab in ((None, 2), ([L], 2), ([L, L], 3), ([L, {"art": "leer"}], 3)):
    assert plan(tpl, kw) == [(ab + i, *x) for i, x in enumerate(soll)], (tpl, plan(tpl, kw))
mit = [{**kw[0], "platz": 1}, {**kw[1], "platz": 3}]
B, K = {"art": "blf"}, {"art": "kurzwahl"}
assert plan([L], mit) == [(2, "22", "blf_holen"), (4, "+4917", "kurzwahl")] and plan([L, L], mit) == [(3, "22", "blf_holen"), (5, "+4917", "kurzwahl")]
assert plan([L, B, K, K], mit) == [(2, "22", "blf"), (4, "+4917", "kurzwahl")]
assert plan([L, B, B, B], mit) == [(2, "22", "blf"), (4, "+4917", "kurzwahl")]       # Rufnummer von draußen wird nie BLF
voll = [{"number": str(100 + i), "label": "", "platz": i} for i in range(1, 10)]
assert len(plan([L], voll)) == 9 and [k["number"] for k in cisco_geraete.kurzwahl_verteilen([L, L], voll)[1]] == ["109"]
ohne = cisco_geraete.telefondatei("8845", geraet, [{"nummer": "21", "anzeige": "21"}], {"host": "192.0.2.1"})
assert "<lineMode>1</lineMode>" in ohne and "<simplifiedNewCall>0<" in ohne and "<dateTemplate>D.M.Y<" in ohne and 'button="1" lineIndex="1"' in ohne


class Praesenz:
    z = {"22": "frei"}

    def abonnierbar(self, nr):
        return nr in self.z

    def zustand(self, nr):
        return self.z[nr], None


def abo(nr, cid="c1"):
    return (f"SUBSCRIBE sip:{nr}@x SIP/2.0\r\nVia: SIP/2.0/UDP 192.0.2.1:5062;branch=z9hG4bK1\r\nFrom: <sip:21@x>;tag=a\r\nTo: <sip:{nr}@x>\r\n"
            f"Call-ID: {cid}\r\nCSeq: 1 SUBSCRIBE\r\nEvent: presence\r\nContact: <sip:21@192.0.2.9:5060>\r\nX-Telrise-Geraet: T\r\n"
            "Expires: 3600\r\nContent-Length: 0\r\n\r\n")


b = cisco_blf.BlfAbos(lambda n: "21" if n == "T" else "", "192.0.2.1", 5074, "x")
von = ("192.0.2.1", 5062)
assert not b.subscribe(abo("22"), von)[0].startswith("SIP/2.0 200")       # ohne Besetztanzeige kein Abo
b.praesenz = Praesenz()
antwort, notifies = b.subscribe(abo("22", "c2"), von)
assert antwort.startswith("SIP/2.0 200"), antwort
erst = notifies[0]
assert "Event: presence\r\n" in erst and "Content-Type: application/pidf+xml" in erst and "<basic>Open</basic>" in erst and "e:activities" not in erst
assert b.geaendert() == []
for zustand, marke in (("klingelt", "<ce:alerting/>"), ("spricht", "<e:on-the-phone/>"), ("unbekannt", "<basic>Closed</basic>")):
    Praesenz.z["22"] = zustand
    (ziel, text), = b.geaendert()
    assert marke in text, text
    ET.fromstring(text.split("\r\n\r\n", 1)[1])
    assert b.geaendert() == []
assert not b.subscribe(abo("77", "c3"), von)[0].startswith("SIP/2.0 200")
print("ok")

# Beistellmodule: Tasten ab 11, unabhängig vom Template; ohne Modul bleiben ihre Einträge weg
c = {"modell": "8845", "typ": "8865", "modul": {"art": "BEKEM", "anzahl": 1}}
assert cisco_geraete.modultasten(c) == range(11, 47) and not cisco_geraete.modultasten({**c, "typ": "8841"})
kw = [{"number": "22", "label": "A", "art": "blf"}, {"taste": 11, "number": "23", "label": "B", "art": "blf_holen"}, {"taste": 46, "number": "030", "label": "C"},
      {"taste": 47, "number": "031", "label": "D"}]
for tpl, soll in ((None, ["1", "2", "11", "46"]), ([L, {"art": "leer"}], ["1", "3", "11", "46"])):
    x = ET.fromstring(cisco_geraete.telefondatei("8845", geraet, [{"nummer": "21", "anzeige": "21"}],
                                                 {"host": "192.0.2.1", "kurzwahl": kw, "tasten": tpl, "cisco": c}))
    assert [z.get("button") for z in x.iter("line")] == soll
    assert x.findtext("addOnModules/addOnModule/deviceType") == "BEKEM" and x.findtext("addOnModules/addOnModule/deviceLine") == "36"
assert x.findtext("vendorConfig/powerNegotiation") == "0"
assert "addOnModule" not in ohne and "powerNegotiation" not in ohne
print("ok Beistellmodule")
