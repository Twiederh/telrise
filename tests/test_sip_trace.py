"""SIP-Trace, Kern (sip_trace.py): HEP, Zuordnung, Speicher, Gesprächsliste, pcap.
Start: tests/run.sh test_sip_trace"""
import os, random, socket, struct, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ["TZ"] = "Europe/Berlin"
import sip_trace as T


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


def chunk(typ: int, wert: bytes) -> bytes:
    return struct.pack("!HHH", 0, typ, 6 + len(wert)) + wert


def hep(src="192.168.10.50", sport=5062, dst="192.168.10.10", dport=5062, payload="", proto=17,
        sek=1_800_000_000, usek=123456, typ=1) -> bytes:
    body = (chunk(1, b"\x02") + chunk(2, bytes([proto])) + chunk(3, socket.inet_aton(src))
            + chunk(4, socket.inet_aton(dst)) + chunk(7, struct.pack("!H", sport)) + chunk(8, struct.pack("!H", dport))
            + chunk(9, struct.pack("!I", sek)) + chunk(10, struct.pack("!I", usek)) + chunk(11, bytes([typ]))
            + chunk(12, struct.pack("!I", 2001)) + chunk(15, payload.encode()))
    return b"HEP3" + struct.pack("!H", 6 + len(body)) + body


def sip(erste: str, call_id="abc@x", cseq="1 INVITE", extra: str = "") -> str:
    return (f"{erste}\r\nVia: SIP/2.0/UDP 192.168.10.50:5062;branch=z9hG4bK1\r\nFrom: <sip:21@anlage>;tag=a\r\n"
            f"To: <sip:22@anlage>\r\nCall-ID: {call_id}\r\nCSeq: {cseq}\r\n{extra}Content-Length: 0\r\n\r\n")


INVITE = sip("INVITE sip:22@anlage SIP/2.0")


# ---------------- Task 1: HEP und Nachricht ----------------

def test_invite():
    n = T.hep_lesen(hep(payload=INVITE))
    check(n is not None, "INVITE gelesen")
    check(n.quelle == "192.168.10.50:5062" and n.ziel == "192.168.10.10:5062", f"Adressen {n.quelle} {n.ziel}")
    check(n.transport == "udp", n.transport)
    check(n.methode == "INVITE" and n.status is None, f"{n.methode} {n.status}")
    check(n.call_id == "abc@x", n.call_id)
    check(abs(n.zeit - (1_800_000_000 + 0.123456)) < 1e-6, f"Zeit {n.zeit}")
    check(n.erste_zeile == "INVITE sip:22@anlage SIP/2.0", n.erste_zeile)


def test_antwort():
    n = T.hep_lesen(hep(payload=sip("SIP/2.0 180 Ringing")))
    check(n.status == 180 and n.methode == "INVITE", f"{n.status} {n.methode}")


def test_kurzformen():
    text = "BYE sip:22@anlage SIP/2.0\r\nf: <sip:21@anlage>;tag=a\r\ni: kurz\r\nCSeq: 2 BYE\r\n\r\n"
    n = T.hep_lesen(hep(payload=text))
    check(n.call_id == "kurz", n.call_id)
    check(n.kopf("from") == ["<sip:21@anlage>;tag=a"], str(n.kopf("from")))
    check(n.kopf("FROM") == n.kopf("f"), "Groß/Klein und Kurzform")


def test_tcp():
    check(T.hep_lesen(hep(payload=INVITE, proto=6)).transport == "tcp", "TCP")
    check(T.hep_lesen(hep(payload=INVITE, proto=6, dport=5061)).transport == "tls", "TLS an 5061")
    check(T.hep_lesen(hep(payload=INVITE, proto=6, sport=5061)).transport == "tls", "TLS von 5061")


def test_nicht_sip():
    check(T.hep_lesen(hep(payload="POST /RPC HTTP/1.1\r\nHost: x\r\n\r\n")) is None, "HTTP verworfen")
    check(T.hep_lesen(hep(payload=INVITE, typ=11)) is None, "HEP-Typ ≠ SIP verworfen")
    check(T.hep_lesen(hep(payload=INVITE, dport=5069)) is None, "Port 5069 verworfen")
    check(T.hep_lesen(hep(payload=INVITE, sport=5069)) is None, "Port 5069 (Quelle) verworfen")


def test_kaputt():
    gut = hep(payload=INVITE)
    faelle = [b"", b"HEP3", gut[:4] + struct.pack("!H", len(gut) + 50) + gut[6:], gut[:6] + struct.pack("!HHH", 0, 1, 0),
              gut[:20], b"HEP2" + gut[4:]]
    rnd = random.Random(1)
    faelle += [bytes(rnd.randrange(256) for _ in range(200)) for _ in range(20)]
    faelle += [b"HEP3" + bytes(rnd.randrange(256) for _ in range(200)) for _ in range(20)]
    for f in faelle:
        try:
            r = T.hep_lesen(f)
        except Exception as e:  # noqa: BLE001
            check(False, f"Ausnahme bei {f[:12]!r}: {e!r}")
        check(r is None, f"kaputt verworfen: {f[:12]!r}")


def test_jsonl():
    n = T.hep_lesen(hep(payload=INVITE, proto=6, dport=5061))
    check(T.aus_dict(T.als_dict(n)) == n, "JSONL hin und zurück")
    check(set(T.als_dict(n)) == {"z", "q", "d", "t", "x"}, str(T.als_dict(n).keys()))


# ---------------- Task 2: Zuordnung ----------------

KAM, AST, AMT = "172.30.77.1", "172.30.77.10", "172.30.77.40"
EIGENE = {KAM, AST}


def nachricht(quelle, ziel, text, zeit=1_800_000_000.0, transport="udp"):
    return T.Nachricht(zeit, quelle, ziel, transport, text)


def req(methode, ruri, call_id, von="21", an="22", extra="", to_tag=""):
    tt = f";tag={to_tag}" if to_tag else ""
    return (f"{methode} {ruri} SIP/2.0\r\nFrom: <sip:{von}@anlage>;tag=a\r\nTo: <sip:{an}@anlage>{tt}\r\n"
            f"Call-ID: {call_id}\r\nCSeq: 1 {methode}\r\n{extra}Content-Length: 0\r\n\r\n")


def resp(status, call_id, methode="INVITE"):
    return (f"SIP/2.0 {status} X\r\nFrom: <sip:21@anlage>;tag=a\r\nTo: <sip:22@anlage>;tag=b\r\n"
            f"Call-ID: {call_id}\r\nCSeq: 1 {methode}\r\nContent-Length: 0\r\n\r\n")


def geraet(**kw):
    d = dict(art="geraet", id="laba", name="LABa", geraet="laba", adressen={"192.168.10.50:5062"})
    d.update(kw)
    return T.Ziel(**d)


def gespeichert(z, n):
    return [(x.call_id, b) for x, b in z.pruefen(n)]


def test_geraet_adresse():
    z = T.Zuordnung(geraet(), EIGENE)
    r = gespeichert(z, nachricht("192.168.10.50:5062", f"{KAM}:5062", req("REGISTER", "sip:anlage", "reg1")))
    check(r == [("reg1", None)], f"REGISTER vom Gerät: {r}")
    r = gespeichert(z, nachricht(f"{KAM}:5062", "192.168.10.50:5062", resp(200, "reg1", "REGISTER")))
    check(r == [("reg1", None)], f"200 an das Gerät: {r}")
    r = gespeichert(z, nachricht("192.168.10.51:5062", f"{KAM}:5062", req("REGISTER", "sip:anlage", "reg2")))
    check(r == [], f"anderes Gerät: {r}")


def test_gleiche_ip():
    z = T.Zuordnung(geraet(), EIGENE)
    r = gespeichert(z, nachricht("192.168.10.50:5070", f"{KAM}:5062", req("REGISTER", "sip:anlage", "reg3", von="22")))
    check(r == [], f"gleiche IP, anderer Port: {r}")


def test_auth_lernt():
    z = T.Zuordnung(geraet(), EIGENE)
    auth = 'Authorization: Digest username="LABa", realm="anlage", response="x"\r\n'
    r = gespeichert(z, nachricht("1.2.3.4:40000", f"{KAM}:5061", req("REGISTER", "sip:anlage", "r4", extra=auth)))
    check(r == [("r4", None)], f"Anmeldename trifft: {r}")
    r = gespeichert(z, nachricht("1.2.3.4:40000", f"{KAM}:5061", req("INVITE", "sip:22@anlage", "i4")))
    check(r == [("i4", None)], f"gelernte Adresse trifft: {r}")


def test_call_id_folgt():
    z = T.Zuordnung(geraet(), EIGENE)
    gespeichert(z, nachricht("192.168.10.50:5062", f"{KAM}:5062", req("INVITE", "sip:22@anlage", "c5")))
    for t in (req("ACK", "sip:22@anlage", "c5"), req("BYE", "sip:22@anlage", "c5")):
        r = gespeichert(z, nachricht(f"{AST}:5080", f"{KAM}:5064", t))
        check(r == [("c5", None)], f"Folgenachricht ohne Merkmal: {r}")


def test_geraet_kopfzeile():
    z = T.Zuordnung(geraet(), EIGENE)
    r = gespeichert(z, nachricht(f"{KAM}:5064", f"{AST}:5080",
                                 req("INVITE", "sip:22@x", "c6", extra="X-Telrise-Geraet: LABa\r\n")))
    check(r == [("c6", None)], f"X-Telrise-Geraet: {r}")


def test_standort_proxy_trifft_nicht():
    z = T.Zuordnung(geraet(adressen=set(), proxys={"10.99.0.2": "1", "10.99.0.3": "2"},
                           quellen={"st1/172.30.83.21:5060"}), EIGENE)
    r = gespeichert(z, nachricht("10.99.0.2:5060", "10.99.0.1:5060", req("REGISTER", "sip:anlage", "s1")))
    check(r == [], f"Proxy ohne Merkmal: {r}")
    r = gespeichert(z, nachricht("10.99.0.2:5060", "10.99.0.1:5060",
                                 req("REGISTER", "sip:anlage", "s2", extra="X-Telrise-Quelle: 172.30.83.21:5060\r\n")))
    check(r == [("s2", None)], f"X-Telrise-Quelle: {r}")
    r = gespeichert(z, nachricht("10.99.0.3:5060", "10.99.0.1:5060",
                                 req("REGISTER", "sip:anlage", "s2b", extra="X-Telrise-Quelle: 172.30.83.21:5060\r\n")))
    check(r == [], f"gleiche LAN-Adresse an einem anderen Standort: {r}")
    auth = 'Authorization: Digest username="laba", response="x"\r\n'
    r = gespeichert(z, nachricht("10.99.0.2:5060", "10.99.0.1:5060", req("REGISTER", "sip:anlage", "s3", extra=auth)))
    check(r == [("s3", None)], f"Anmeldename über den Proxy: {r}")
    r = gespeichert(z, nachricht("10.99.0.2:5060", "10.99.0.1:5060", req("REGISTER", "sip:anlage", "s4")))
    check(r == [], f"Proxy-Adresse nicht gelernt: {r}")
    z2 = T.Zuordnung(geraet(adressen={"10.99.0.2:5060"}, proxys={"10.99.0.2": "1"}), EIGENE)
    r = gespeichert(z2, nachricht("10.99.0.2:5060", "10.99.0.1:5060", req("REGISTER", "sip:anlage", "s5")))
    check(r == [], f"Proxy-Adresse in adressen trifft trotzdem nicht: {r}")


def test_leitung():
    ziel = T.Ziel(art="leitung", id="2", name="Amt", leitung="2", anbieter={AMT}, kuerzel={"x7k"})
    z = T.Zuordnung(ziel, EIGENE)
    r = gespeichert(z, nachricht(f"{KAM}:5080", f"{AMT}:5060", req("REGISTER", f"sip:{AMT}", "l1")))
    check(r == [("l1", None)], f"REGISTER an den Anbieter: {r}")
    r = gespeichert(z, nachricht(f"{AST}:5082", f"{KAM}:5064",
                                 req("INVITE", "sip:+493027999@amt", "l2", extra=f"Route: <sip:{KAM}:5064;lr;telrise-ln=2>\r\n")))
    check(r == [("l2", None)], f"telrise-ln: {r}")
    r = gespeichert(z, nachricht(f"{KAM}:5080", f"{AST}:5082", req("INVITE", "sip:konto@x;line=x7k", "l3")))
    check(r == [("l3", None)], f"line-Kürzel: {r}")
    r = gespeichert(z, nachricht(f"{AST}:5082", f"{KAM}:5064",
                                 req("INVITE", "sip:+49@amt", "l4", von="23", an="+4930111", extra=f"Route: <sip:{KAM}:5064;lr;telrise-ln=23>\r\n")))
    check(r == [], f"telrise-ln=23 ist nicht 2: {r}")
    r = gespeichert(z, nachricht(f"{KAM}:5080", f"{AST}:5082", req("INVITE", "sip:x@y", "l5",
                                                                     extra="X-Telrise-Amt-Leitung: 2\r\n")))
    check(r == [("l5", None)], f"X-Telrise-Amt-Leitung: {r}")


def test_verbunden():
    z = T.Zuordnung(geraet(), EIGENE)
    t0 = 1_800_000_000.0
    gespeichert(z, nachricht("192.168.10.50:5062", f"{KAM}:5062",
                             req("INVITE", "sip:030274191283@anlage", "tel", an="030274191283"), t0))
    r = gespeichert(z, nachricht(f"{AST}:5082", f"{KAM}:5064",
                                 req("INVITE", "sip:+4930274191283@amt", "ast", von="+493027999", an="+4930274191283"),
                                 t0 + 1))
    check(r == [("ast", "tel")], f"Asterisk-Abschnitt verbunden: {r}")
    r = gespeichert(z, nachricht(f"{KAM}:5080", f"{AMT}:5060", resp(200, "ast"), t0 + 2))
    check(r == [("ast", "tel")], f"Folgenachricht des verbundenen Abschnitts: {r}")
    r = gespeichert(z, nachricht(f"{AST}:5082", f"{KAM}:5064",
                                 req("INVITE", "sip:+4930274191283@amt", "spaet", an="+4930274191283"), t0 + 7))
    check(r == [], f"7 s später nicht verbunden: {r}")
    r = gespeichert(z, nachricht(f"{AST}:5082", f"{KAM}:5064",
                                 req("INVITE", "sip:+4930123456@amt", "fremd", von="+4930999", an="+4930123456"),
                                 t0 + 1))
    check(r == [], f"ohne gemeinsame Nummer nicht verbunden: {r}")


def test_verbunden_kurze_nummer():
    """Gerät wählt 03027999, Asterisk schickt +493027999 (letzte 8 Ziffern verschieden): trotzdem verbunden;
    eine Nummer, die nur am Ende gleich ist, verbindet nicht"""
    z = T.Zuordnung(geraet(), EIGENE)
    t0 = 1_800_000_000.0
    gespeichert(z, nachricht("192.168.10.50:5062", f"{KAM}:5062",
                             req("INVITE", "sip:03027999@anlage", "tel", an="03027999"), t0))
    r = gespeichert(z, nachricht(f"{AST}:5082", f"{KAM}:5064",
                                 req("INVITE", "sip:+493027999@amt", "ast", von="+4930271111", an="+493027999"), t0 + 0.1))
    check(r == [("ast", "tel")], f"03027999 und +493027999: {r}")
    z = T.Zuordnung(geraet(), EIGENE)
    gespeichert(z, nachricht("192.168.10.50:5062", f"{KAM}:5062", req("INVITE", "sip:22@anlage", "kurz", an="22"), t0))
    r = gespeichert(z, nachricht(f"{AST}:5082", f"{KAM}:5064",
                                 req("INVITE", "sip:+493027122@amt", "x", von="+4930271111", an="+493027122"), t0 + 0.1))
    check(r == [], f"22 verbindet nicht mit +493027122: {r}")


def test_verbunden_rueckwaerts():
    z = T.Zuordnung(geraet(), EIGENE)
    t0 = 1_800_000_000.0
    r = gespeichert(z, nachricht(f"{AST}:5080", f"{KAM}:5064",
                                 req("INVITE", "sip:21@anlage", "vorher", von="+491701234567", an="21"), t0))
    check(r == [], f"noch kein Treffer: {r}")
    r = gespeichert(z, nachricht(f"{KAM}:5062", "192.168.10.50:5062",
                                 req("INVITE", "sip:21@192.168.10.50", "vorher", von="+491701234567", an="21"), t0 + 0.1))
    check(r == [("vorher", None), ("vorher", None)], f"Treffer holt den eigenen Anfang aus dem Puffer: {r}")
    z = T.Zuordnung(geraet(), EIGENE)
    gespeichert(z, nachricht(f"{KAM}:5080", f"{AST}:5082",
                             req("INVITE", "sip:+4930274191283@x", "amt-ein", von="+491701234567", an="+4930274191283"),
                             t0))
    r = gespeichert(z, nachricht(f"{KAM}:5062", "192.168.10.50:5062",
                                 req("INVITE", "sip:21@x", "zum-tel", von="+491701234567", an="21"), t0 + 0.5))
    check(("amt-ein", "zum-tel") in r and ("zum-tel", None) in r, f"Abschnitt davor nachgetragen: {r}")


def test_puffer_verfaellt():
    z = T.Zuordnung(geraet(), EIGENE)
    t0 = 1_800_000_000.0
    gespeichert(z, nachricht(f"{KAM}:5080", f"{AST}:5082",
                             req("INVITE", "sip:+49@x", "alt", von="+491701234567", an="+4930274191283"), t0))
    r = gespeichert(z, nachricht(f"{KAM}:5062", "192.168.10.50:5062",
                                 req("INVITE", "sip:21@x", "neu", von="+491701234567", an="21"), t0 + T.PUFFER_S + 1))
    check(r == [("neu", None)], f"alter Puffer nicht nachgetragen: {r}")


# ---------------- Task 3: Speicher, Gespräche, pcap ----------------

import stat, tempfile
from pathlib import Path

ZIEL = {"art": "geraet", "id": "laba", "name": "LABa"}


def speicher():
    return T.Speicher(Path(tempfile.mkdtemp()) / "sip-trace")


def modus(p):
    return stat.S_IMODE(os.stat(p).st_mode)


def test_start_belegt():
    sp = speicher()
    m = sp.starten(ZIEL, 10, T0)
    check(m["zustand"] == "laeuft" and m["bis"] == T0 + 600 and m["anzahl"] == 0, str(m))
    check(sp.aktiv()["id"] == m["id"], "aktiv")
    try:
        sp.starten(ZIEL, 10, T0 + 1)
        check(False, "zweiter Start müsste scheitern")
    except T.Belegt:
        check(True, "zweiter Start: Belegt")
    sp.beenden("knopf", T0 + 5)
    check(sp.aktiv() is None and sp.meta(m["id"])["grund"] == "knopf", "beendet")


def test_rechte():
    sp = speicher()
    m = sp.starten(ZIEL, 10, T0)
    sp.anhaengen([(nachricht("1.1.1.1:5060", "2.2.2.2:5060", req("INVITE", "sip:x@y", "r1")), None)])
    check(modus(sp.ordner) == 0o700, oct(modus(sp.ordner)))
    for f in sp.ordner.iterdir():
        check(modus(f) == 0o600, f"{f.name} {oct(modus(f))}")


def test_max_traces():
    sp = speicher()
    ids = []
    for i in range(T.MAX_TRACES + 1):
        ids.append(sp.starten(ZIEL, 10, T0 + i * 100)["id"])
        sp.beenden("knopf", T0 + i * 100 + 1)
    liste = [m["id"] for m in sp.liste()]
    check(len(liste) == T.MAX_TRACES, f"{len(liste)} Traces")
    check(ids[0] not in liste and liste[0] == ids[-1], f"ältester weg, neuester zuerst: {liste[:2]}")


def test_id_kollision():
    sp = speicher()
    a = sp.starten(ZIEL, 10, T0)["id"]
    sp.beenden("knopf", T0)
    b = sp.starten(ZIEL, 10, T0)["id"]
    check(b == a + "-2", f"{a} {b}")


def test_groesse():
    sp = speicher()
    alt = T.MAX_BYTES
    T.MAX_BYTES = 1500
    try:
        m = sp.starten(ZIEL, 10, T0)
        e = [(nachricht("1.1.1.1:5060", "2.2.2.2:5060", req("INVITE", "sip:x@y", "g1"), T0 + 1), None)]
        check(sp.anhaengen(e), "erste passt")
        ok = True
        for _ in range(10):
            ok = sp.anhaengen(e)
            if not ok:
                break
        check(not ok, "Grenze erreicht")
        mm = sp.meta(m["id"])
        check(mm["zustand"] == "beendet" and mm["grund"] == "groesse", str(mm))
        check(sp.aktiv() is None, "nicht mehr aktiv")
        check(not sp.anhaengen(e), "danach nichts mehr")
    finally:
        T.MAX_BYTES = alt


def test_beim_start():
    sp = speicher()
    m = sp.starten(ZIEL, 10, T0)
    sp2 = T.Speicher(sp.ordner)
    sp2.beim_start(T0 + 50)
    mm = sp2.meta(m["id"])
    check(mm["zustand"] == "beendet" and mm["grund"] == "unterbrochen", str(mm))


def test_luecke():
    sp = speicher()
    m = sp.starten(ZIEL, 10, T0)
    sp.luecke(T0 + 10, None)
    sp.luecke(None, T0 + 20)
    check(sp.meta(m["id"])["luecken"] == [[T0 + 10, T0 + 20]], str(sp.meta(m["id"])["luecken"]))


def test_id_pruefung():
    sp = speicher()
    for bad in ("../x", "", "20261218-120000/../../a", "abc"):
        for f in (sp.meta, sp.lesen, sp.loeschen):
            try:
                f(bad)
                check(False, f"{f.__name__}({bad!r}) müsste scheitern")
            except KeyError:
                pass
    check(True, "ungültige IDs abgelehnt")


def test_loeschen():
    sp = speicher()
    m = sp.starten(ZIEL, 10, T0)
    sp.loeschen(m["id"])
    check(sp.aktiv() is None and sp.liste() == [], "laufender gelöscht")
    check(list(sp.ordner.iterdir()) == [], "keine Dateien")


def test_lesen():
    sp = speicher()
    m = sp.starten(ZIEL, 10, T0)
    n = nachricht("1.1.1.1:5060", "2.2.2.2:5060", req("INVITE", "sip:x@y", "l1"), T0 + 1)
    sp.anhaengen([(n, None), (n, "bez")])
    e = sp.lesen(m["id"])
    check(len(e) == 2 and e[1]["b"] == "bez" and T.aus_dict(e[0]) == n, str(e))
    check(sp.meta(m["id"])["anzahl"] == 2, "anzahl")


def eintraege(*liste):
    return [dict(T.als_dict(n), b=b) for n, b in liste]


def test_gespraeche_options():
    a, b = "1.1.1.1:5060", "2.2.2.2:5060"
    e = eintraege(
        (nachricht(a, b, req("REGISTER", "sip:anlage", "reg"), T0), None),
        (nachricht(b, a, resp(200, "reg", "REGISTER"), T0 + 0.1), None),
        (nachricht(a, b, req("OPTIONS", "sip:anlage", "opt"), T0 + 1), None),
        (nachricht(b, a, resp(200, "opt", "OPTIONS"), T0 + 1.1), None),
        (nachricht(a, b, req("INVITE", "sip:22@anlage", "inv"), T0 + 2), None),
        (nachricht(b, a, resp(100, "inv"), T0 + 2.1), None),
        (nachricht(b, a, resp(180, "inv"), T0 + 2.2), None),
        (nachricht(b, a, resp(200, "inv"), T0 + 3), None),
        (nachricht(a, b, req("ACK", "sip:22@anlage", "inv"), T0 + 3.1), None),
        (nachricht(a, b, req("BYE", "sip:22@anlage", "inv"), T0 + 9), None),
        (nachricht(b, a, resp(481, "inv", "BYE"), T0 + 9.1), None),
        (nachricht(a, b, req("REGISTER", "sip:anlage", "reg2"), T0 + 2.5), None),
        (nachricht(a, b, req("INVITE", "sip:+49@amt", "ast"), T0 + 2.4), "inv"),
    )
    ohne = T.gespraeche(e, False)
    mit = T.gespraeche(e, True)
    check(len(mit) == len(ohne) + 1, f"OPTIONS ausgeblendet: {len(ohne)} {len(mit)}")
    check("opt" not in [g["call_id"] for g in ohne], "opt fehlt")
    inv = next(g for g in ohne if g["call_id"] == "inv")
    check(inv["status"] == 200 and inv["methode"] == "INVITE" and inv["anzahl"] == 7, str(inv))
    check(inv["von"] == "21" and inv["an"] == "22", str(inv))
    ids = [g["call_id"] for g in ohne]
    check(ids == ["reg", "inv", "ast", "reg2"], f"Reihenfolge {ids}")
    check(next(g for g in ohne if g["call_id"] == "ast")["bezug"] == "inv", "bezug")
    g = T.gespraech(e, "inv")
    check([x["x"].split(" ")[0] for x in g][:2] == ["INVITE", "SIP/2.0"], "nach Zeit")
    check(len(g) == 8 and any(x["b"] == "inv" for x in g), f"mit verbundenem Abschnitt: {len(g)}")


def test_gespraeche_nach_407():
    """INVITE, 407, INVITE mit Anmeldedaten, 200: das Gespräch zeigt 200, nicht die Rückfrage"""
    a, b = "1.1.1.1:5060", "2.2.2.2:5060"
    zweit = req("INVITE", "sip:22@anlage", "inv").replace("CSeq: 1 INVITE", "CSeq: 2 INVITE")
    ok = resp(200, "inv").replace("CSeq: 1 INVITE", "CSeq: 2 INVITE")
    e = eintraege(
        (nachricht(a, b, req("INVITE", "sip:22@anlage", "inv"), T0), None),
        (nachricht(b, a, resp(407, "inv"), T0 + 0.1), None),
        (nachricht(a, b, req("ACK", "sip:22@anlage", "inv"), T0 + 0.2), None),
        (nachricht(a, b, zweit, T0 + 0.3), None),
        (nachricht(b, a, ok, T0 + 1), None),
    )
    g = T.gespraeche(e, False)
    check(len(g) == 1 and g[0]["status"] == 200, f"Status nach 407: {g}")


def test_pcap():
    e = eintraege(
        (nachricht("1.1.1.1:5062", "2.2.2.2:5062", req("INVITE", "sip:x@y", "p1"), T0), None),
        (nachricht("3.3.3.3:40000", "2.2.2.2:5061", req("REGISTER", "sip:y", "p2"), T0 + 1, "tls"), None),
        (nachricht("3.3.3.3:40000", "2.2.2.2:5061", req("REGISTER", "sip:y", "p3"), T0 + 2, "tls"), None),
    )
    d = T.pcap(e)
    magic, _, _, _, _, _, link = struct.unpack("<IHHiIII", d[:24])
    check(magic == 0xa1b2c3d4 and link == 101, f"{magic:x} {link}")
    i, saetze = 24, []
    while i < len(d):
        sek, us, incl, orig = struct.unpack("<IIII", d[i:i + 16])
        saetze.append(d[i + 16:i + 16 + incl])
        i += 16 + incl
    check(len(saetze) == 3, f"{len(saetze)} Datensätze")
    ip = saetze[0]
    check(ip[9] == 17 and socket.inet_ntoa(ip[12:16]) == "1.1.1.1", "UDP, Quelle")
    ulen = struct.unpack("!H", ip[24:26])[0]
    check(ulen == 8 + len(e[0]["x"].encode()), f"UDP-Länge {ulen}")
    tcp = saetze[1]
    check(tcp[9] == 6, "TCP")
    dport = struct.unpack("!H", tcp[22:24])[0]
    check(dport == 5060, f"TLS-Port umgeschrieben: {dport}")
    seq1 = struct.unpack("!I", saetze[1][24:28])[0]
    seq2 = struct.unpack("!I", saetze[2][24:28])[0]
    check(seq2 == seq1 + len(e[1]["x"].encode()), "Folgenummern fortlaufend")
    check(saetze[2][20 + 13] == 0x18, "PSH|ACK")


def test_jabber_token_geschwaerzt():
    t = ("INVITE sip:21@a SIP/2.0\r\nCall-ID: x\r\nAuthorization: Bearer token=\"Geraet.geheim\"\r\n"
         "CSeq: 1 INVITE\r\n\r\n")
    n = T.hep_lesen(hep(payload=t, proto=6))
    check("geheim" not in n.text and "Authorization: Bearer ***\r\nCSeq: 1 INVITE" in n.text, n.text)
    d = 'REGISTER sip:a SIP/2.0\r\nAuthorization: Digest username="tom", nonce="1"\r\n\r\n'
    check(T.hep_lesen(hep(payload=d)).text == d, "Digest bleibt")


T0 = 1_800_000_000.0


if __name__ == "__main__":
    for name, f in list(globals().items()):
        if name.startswith("test_") and callable(f):
            print("--", name)
            f()
    print("alle ok")
