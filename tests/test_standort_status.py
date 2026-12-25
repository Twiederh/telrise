"""Zustand je Standort-Proxy (standort_status.py): Handshake, Abruf, Geräte, Mail bei Ausfall.
Start: tests/run.sh test_standort_status"""
import json, os, sys, tempfile, time
from pathlib import Path
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ.pop("VM_SMTP_HOST", None)
os.environ.pop("VM_SMTP_USER", None)
import standort_status as S
_zustand_echt = S.zustand


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


T = 1_800_000_000.0
d = Path(tempfile.mkdtemp())
(d / "wg").mkdir()


def status(zeit, peers):
    (d / "wg" / "status.json").write_text(json.dumps({"zeit": zeit, "peers": peers}))


check(S.wg_status(d, T) is None, "status.json fehlt -> None")
(d / "wg" / "status.json").write_text("{kaputt")
check(S.wg_status(d, T) is None, "kaputt -> None")
status(T - 61, {})
check(S.wg_status(d, T) is None, "61 s alt -> None")
status(T - 59, {"K=": T - 5})
check(S.wg_status(d, T)["peers"] == {"K=": T - 5}, "59 s alt -> Inhalt")
(d / "wg" / "status.json").write_text(json.dumps({"zeit": T, "peers": []}))
check(S.wg_status(d, T) is None, "peers kein Objekt -> None")

# ul.dump: zwei Kontakte über 10.99.0.2, einer direkt, einer über einen unbekannten Pfad
def kontakt(path):
    c = {"Address": "sip:x@192.168.10.5:5060", "Expires": 100}
    if path is not None:
        c["Path"] = path
    return {"Contact": c}
dump = {"Domains": [{"Domain": {"Info": {"Domain": "location"}, "AoRs": [
    {"Info": {"AoR": "21", "Contacts": [kontakt("<sip:10.99.0.2:5060;lr>"), kontakt("<sip:10.99.0.2;lr>, <sip:andere;lr>")]}},
    {"Info": {"AoR": "22", "Contacts": [kontakt(None), kontakt("<sip:10.99.0.3;lr>")]}}]}}]}
check(S.geraete_je_proxy(dump, {"10.99.0.2": 2}) == {2: 2}, "zwei Kontakte über 10.99.0.2")
check(S.geraete_je_proxy(dump, {"10.99.0.2": 2, "10.99.0.3": 3}) == {2: 2, 3: 1}, "zwei Proxys")
echt = json.loads((Path(__file__).parent / "daten" / "kamailio-ul-dump.json").read_text())["result"]   # echte Antwort von ul.dump (Testanlage, 17.12.)
check(S.geraete_je_proxy(echt, {"10.99.0.2": 2}) == {2: 2}, "echte ul.dump-Antwort: zwei Kontakte über 10.99.0.2")
check(S.geraete_je_proxy(echt, {"10.99.0.3": 3}) == {}, "echte ul.dump-Antwort: anderer Proxy -> keine")
check(S.geraete_je_proxy("quatsch", {"10.99.0.2": 2}) == {} and S.geraete_je_proxy(None, {"a": 1}) == {}, "unlesbar -> {}")
check(S.geraete_je_proxy({"Path": 5}, {"a": 1}) == {}, "Path kein Text -> übergangen")

# bewerten
def ort(**kw):
    o = {"id": 2, "name": "Lager", "proxy": 1, "wg_pub": "K=", "zuletzt": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(T - 30))}
    o.update(kw)
    return o
def bw(hs=None, wg=True, **kw):
    w = {"zeit": T, "peers": {"K=": (T - hs) if hs is not None else 0}} if wg else None
    return S.bewerten([ort(**kw), {"id": 1, "name": "Zentrale", "proxy": 0}], w, {2: 3}, {2: True}, T)
check(len(bw(5)) == 1, "nur Standorte mit Proxy")
check(bw(179)[0]["tunnel"] == "ok" and abs(bw(179)[0]["handshake"] - 179) < 1e-6, "Handshake 179 s -> ok")
check(bw(181)[0]["tunnel"] == "weg", "Handshake 181 s -> weg")
check(bw(None)[0]["tunnel"] == "weg" and bw(None)[0]["handshake"] is None, "nie Handshake -> weg")
check(bw(5, wg=False)[0]["tunnel"] == "unbekannt", "wg None -> unbekannt")
x = bw(5)[0]
check(x["abruf"] == "ok" and x["geraete"] == 3 and x["notruf"] is True and x["name"] == "Lager", "Abruf 30 s, Geräte, Notruf")
check(bw(5, zuletzt=time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(T - 200)))[0]["abruf"] == "alt", "Abruf 200 s -> alt")
check(bw(5, zuletzt=None)[0]["abruf"] == "nie" and bw(5, zuletzt=None)[0]["zuletzt"] is None, "kein Abruf -> nie")
check(S.bewerten([ort()], None, None, {}, T)[0]["geraete"] is None and S.bewerten([ort()], None, None, {}, T)[0]["notruf"] is False,
      "ohne Kamailio-Antwort Geräte None, Notruf False")
check(S.bewerten([ort()], {"zeit": T, "peers": {"K=": True}}, {}, {}, T)[0]["tunnel"] == "weg", "Handshake kein Zahl -> weg")


# Wache: Daten gestellt statt Netz
class Anlage:
    def daten(self, klartext=False):
        raise AssertionError("zustand ist ersetzt")
zeilen = []
S.zustand = lambda an, datadir, jetzt: [dict(z) for z in zeilen]
gesendet, fehler = [], []
def senden(an, betreff, text):
    if fehler:
        raise OSError("SMTP weg")
    gesendet.append((an, betreff, text))
class DB:
    def __init__(self, doc): self.doc = doc
    def get(self, n, default=None): return self.doc.get(n, default)
os.environ.update(VM_SMTP_HOST="m", VM_SMTP_USER="u")
db = DB({"telrise-acme": {"email": "a@example.de"}})
w = S.Wache(db, Anlage(), d, senden=senden)
def z(tunnel, notruf=True): return {"id": 2, "name": "Lager", "tunnel": tunnel, "notruf": notruf}
zeilen[:] = [z("weg")]
w.pruefen(T)
check(not gesendet and w.ausfall_seit(2) == T, "Ausfallbeginn gemerkt, keine Mail")
w.pruefen(T + 599)
check(not gesendet, "599 s: keine Mail")
w.pruefen(T + 600)
check(len(gesendet) == 1 and gesendet[0][1] == "Standort Lager: Tunnel unterbrochen" and gesendet[0][0] == ["a@example.de"], "600 s: genau eine Mail")
check("Notruf und Anrufe über die Leitungen vor Ort" in gesendet[0][2] and time.strftime("%d.%m.%Y %H:%M", time.localtime(T)) in gesendet[0][2], "Text: Folge und Beginn")
w.pruefen(T + 1200)
check(len(gesendet) == 1, "1200 s: keine zweite")
zeilen[:] = [z("ok")]
w.pruefen(T + 1300)
check(len(gesendet) == 1 and w.ausfall_seit(2) is None, "Rückkehr: keine Mail, Zustand zurück")
zeilen[:] = [z("weg")]
w.pruefen(T + 1400); w.pruefen(T + 2100)
check(len(gesendet) == 1, "neuer Ausfall in der Ruhezeit: keine zweite Mail")
zeilen[:] = [z("ok")]
w.pruefen(T + 2200); w.pruefen(T + 2200 + S.RUHE)
zeilen[:] = [z("unbekannt", notruf=False)]
R = T + S.RUHE
w.pruefen(R + 3000)
w.pruefen(R + 3600)
check(len(gesendet) == 2 and "kein Notruf." in gesendet[1][2] and "Notruf über" not in gesendet[1][2], "nach der Ruhezeit: wieder eine, ohne Notrufleitung")
# Neustart von telrise: Stand aus wache.json, keine zweite Mail zum selben Ausfall
(d / "wg").mkdir(exist_ok=True)
(d / "wg" / "wache.json").unlink(missing_ok=True)
gesendet.clear()
zeilen[:] = [z("weg")]
wa = S.Wache(db, Anlage(), d, senden=senden)
wa.pruefen(T); wa.pruefen(T + 600)
wb = S.Wache(db, Anlage(), d, senden=senden)
wb.pruefen(T + 700)
check(len(gesendet) == 1 and wb.ausfall_seit(2) == T, f"nach Neustart keine zweite Mail {gesendet}")
# kurze Lücke (unter STABIL) zählt zum selben Ausfall
zeilen[:] = [z("ok")]
wb.pruefen(T + 800)
zeilen[:] = [z("weg")]
wb.pruefen(T + 900)
check(wb.ausfall_seit(2) == T, "kurze Rückkehr: derselbe Ausfall")
# Abruf frisch: kein Ausfall, auch ohne Handshake/status.json
(d / "wg" / "wache.json").unlink()
gesendet.clear()
zeilen[:] = [{**z("unbekannt"), "abruf": "ok"}]
wc = S.Wache(db, Anlage(), d, senden=senden)
wc.pruefen(T); wc.pruefen(T + 900)
check(not gesendet and wc.ausfall_seit(2) is None, "Abruf frisch: keine Mail")
(d / "wg" / "wache.json").unlink(missing_ok=True)
gesendet[:] = [None, None]
# SMTP-Fehler: nächster Takt sendet
zeilen[:] = [z("weg")]
w2 = S.Wache(db, Anlage(), d, senden=senden)
fehler.append(1)
w2.pruefen(T); w2.pruefen(T + 700)
check(len(gesendet) == 2, "SMTP-Fehler: nichts gesendet")
fehler.clear()
w2.pruefen(T + 760)
check(len(gesendet) == 3, "nächster Takt sendet")
# ohne SMTP / Empfänger still
os.environ.pop("VM_SMTP_HOST")
w3 = S.Wache(db, Anlage(), d, senden=senden)
w3.pruefen(T); w3.pruefen(T + 700)
check(len(gesendet) == 3, "ohne SMTP still")
os.environ["VM_SMTP_HOST"] = "m"
w4 = S.Wache(DB({}), Anlage(), d, senden=senden)
w4.pruefen(T); w4.pruefen(T + 700)
check(len(gesendet) == 3, "ohne Empfänger still")
# Standort entkoppelt: Zustand verschwindet
zeilen[:] = []
w2.pruefen(T + 900)
check(w2.ausfall_seit(2) is None, "entkoppelt: Ausfall vergessen")
# --- Rand-Proxy (R1): Zeile mit art rand, Anmeldungen laut Rand, Notbetrieb, Ersatz; Mail mit eigenem Text
def test_status_rand_unbekannt_ohne_statusjson():
    import standort_proxy, waehlplan
    rand = {"id": 5, "name": "Rand", "art": "rand", "proxy": 1, "wg_pub": "R=", "wg_ip": "10.99.0.5", "notruf_leitung": None,
            "zuletzt": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(T - 30))}
    ln = [{"id": 7, "name": "Easybell", "standort": 5, "ersatz": 1, "mehrfach": 0, "reserve": 0},
          {"id": 8, "name": "Giganetz", "standort": 5, "ersatz": 0, "mehrfach": 1, "reserve": 1},
          {"id": 9, "name": "Fritz", "standort": 1}]
    zs = S.rand_zustand(rand, ln, None, set(), T)
    check([x["id"] for x in zs["leitungen"]] == [7, 8] and all(x["anbieter"] is None for x in zs["leitungen"])
          and zs["notbetrieb"] is None, "ohne Meldung des Rands: Anmeldung und Notbetrieb unbekannt")
    zs = S.rand_zustand(rand, ln, {"zeit": T - 10, "leitungen": {7: True, 8: False}, "notbetrieb": False}, {7}, T)
    check([(x["anbieter"], x["ersatz_aktiv"]) for x in zs["leitungen"]] == [(True, True), (False, False)] and zs["notbetrieb"] is False,
          f"frische Meldung und Ersatz {zs}")
    alt = S.rand_zustand(rand, ln, {"zeit": T - S.ABRUF_GESUND, "leitungen": {7: True}, "notbetrieb": True}, set(), T)
    check(alt["leitungen"][0]["anbieter"] is None and alt["notbetrieb"] is None, "alte Meldung zählt nicht")
    z = S.bewerten([rand], None, None, {}, T, {rand["id"]: zs})[0]
    check(z["art"] == "rand" and z["tunnel"] == "unbekannt" and z["rand"] is zs, "Rand ohne status.json: Tunnel unbekannt, Zusatz dabei")
    check("art" not in S.bewerten([ort()], None, None, {}, T)[0], "Standort-Proxy ohne art")
    check(S.bewerten([rand], None, None, {}, T)[0]["rand"]["leitungen"] == [], "ohne Zusatz leere Liste")
    # zustand() mit echten Anlagendaten: ohne wg/status.json unbekannt, Meldung aus dem Abruf
    class An:
        ersatz = type("E", (), {"angemeldet": lambda self: frozenset({7})})()
        def daten(self, klartext=False):
            return waehlplan.Daten([{"id": 1, "name": "Zentrale", "notruf_leitung": None}, rand], [], [], [],
                                   [{**l, "host": "h", "port": 5060, "transport": "udp", "anmelden": 1, "format": "e164",
                                     "benutzer": "b", "kennwort": "k", "gerufen": "to", "absender": "pai", "art": "provider", "ausland": 0, "minuten": 120, "gleichzeitig": 2} for l in ln[:2]])
    leer = Path(tempfile.mkdtemp())
    alt_dump, S.kamailio_ul_dump = S.kamailio_ul_dump, lambda url: None
    standort_proxy.meldung_merken(5, "7:0,8:1", "1", time.time())
    try:
        r = _zustand_echt(An(), leer, time.time())[0]
    finally:
        S.kamailio_ul_dump = alt_dump
    check(r["tunnel"] == "unbekannt" and r["art"] == "rand", "zustand: ohne status.json unbekannt, nie „steht“")
    check([(x["id"], x["anbieter"], x["ersatz_aktiv"]) for x in r["rand"]["leitungen"]] == [(7, False, True), (8, True, False)]
          and r["rand"]["notbetrieb"] is True and r["rand"]["adressen"] is False, f"zustand: Meldung, Ersatz, ohne WITH_EXT {r['rand']}")


test_status_rand_unbekannt_ohne_statusjson()
gesendet.clear()
zeilen[:] = [{"id": 5, "name": "Rand", "art": "rand", "tunnel": "weg", "notruf": False,
              "rand": {"leitungen": [{"id": 7, "name": "Easybell", "ersatz_aktiv": True}]}}]
w5 = S.Wache(db, Anlage(), d, senden=senden)
w5.pruefen(T); w5.pruefen(T + 600)
check(len(gesendet) == 1 and gesendet[0][1] == "Proxy Rand: Tunnel unterbrochen" and "Easybell" in gesendet[0][2]
      and "Notbetrieb über den Proxy" in gesendet[0][2], f"Rand: eigene Mail {gesendet}")
print("alles ok")
