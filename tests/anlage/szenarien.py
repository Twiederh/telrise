#!/usr/bin/env python3
"""Automatische Abläufe mit Test-Telefonen auf der Testanlage. Aufruf: tests/anlage/los.sh [S1 A1 …]

Exit 1, wenn ein Ablauf scheitert.
  python3 szenarien.py --anrufen 21 [s]  Gegenstelle 22 für Tests mit echten Geräten, legt s Sekunden nach dem
                                         Annehmen auf
  python3 szenarien.py --annehmen s      22 (400 Hz) und 23 (800 Hz) nehmen s Sekunden lang Anrufe an
"""
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import einrichten as einr
from einrichten import HOST_IP, WEB, einrichten, ruf
from sipclient import Dialog, Phone, replaces

DOMAIN = os.environ["SIP_DOMAIN"]
DEVICES: dict = {}
KEY = ""
AMT, FREMD = os.environ.get("AMT", ""), os.environ.get("FREMD", "")
TON_AMT = 0x77                  # Ansage des simulierten Amts (amt/start.sh)
TONES = {"LABa": 0x11, "LABb": 0x22, "LABc": 0x33, "LABd": 0x44, "LABgig": 0x66, "LABs1": 0x1A, "LABs2": 0x2A,
         "LABs3": 0x3A, "LABcis": 0x5A, "LABr": 0x1B, "LABr2": 0x2B}
# Telefone am zweiten Standort (LABs…): binden im LAN des Standorts und melden sich am Proxy an (.2:5060)
STANDORT_NETZ = os.environ.get("STANDORT_NETZ", "")
PROXY = (f"{STANDORT_NETZ}.2", 5060)
PROXY_DA: list = []             # schon einmal über den Proxy angemeldet
# Apps draußen am Rand-Proxy (LABr…): binden im Netz draussen (.21, .22 im Netzwerkraum netz) und melden sich über
# TLS am Rand an (.5:5061)
RAND_NETZ = os.environ.get("RAND_NETZ", "")
RAND = (f"{RAND_NETZ}.5", 5061)
RAND_IP = {"LABr": f"{RAND_NETZ}.21", "LABr2": f"{RAND_NETZ}.22"}
SCENARIOS = {}


class Fehler(Exception):
    pass


def check(ok, text: str) -> None:
    if not ok:
        raise Fehler(text)


def scenario(f):
    SCENARIOS[f.__name__.split("_")[0].upper()] = f
    return f


class Lab:
    def __init__(self):
        self.phones = []

    def phone(self, name: str, app: str = "", **w) -> Phone:
        number, password = DEVICES[name]
        kontakt_extra = w.pop("kontakt_extra", "")
        if name.startswith("LABs"):              # jede Anfrage an sie muss vom Proxy kommen
            p = Phone(name, number, password, PROXY, DOMAIN, f"{STANDORT_NETZ}.20", w.pop("port", 0), TONES[name],
                      nur_von=PROXY[0], **w)
        elif name.startswith("LABr"):            # App draußen: TLS zum Rand
            p = Phone(name, number, password, RAND, DOMAIN, w.pop("local_ip", RAND_IP[name]), 0, TONES[name], tls=True, **w)
        else:
            p = Phone(name, number, password, (HOST_IP, 5062), DOMAIN, w.pop("local_ip", HOST_IP), w.pop("port", 0),
                      TONES[name], **w)
        p.app, p.kontakt_extra = app, kontakt_extra
        self.phones.append(p)
        status = p.register()
        if name.startswith("LABs") and not PROXY_DA:
            ende = time.time() + 120             # der Proxy startet erst mit standort.json und Tunneladresse
            while status != 200 and time.time() < ende:
                time.sleep(2)
                status = p.register()
            PROXY_DA.append(status == 200)
        check(status == 200, f"{name} nicht angemeldet ({status})")
        return p

    def pruefen(self) -> None:
        """Telefone am Standort: alles kam vom Proxy"""
        for p in self.phones:
            check(not p.fremd, f"{p.device} bekam Pakete an dem Proxy vorbei: {sorted(set(p.fremd))}")

    def close(self):
        for p in self.phones:
            p.close()


def connect(caller: Phone, callee: Phone, number: str = "", pause: float = 0.3):
    """caller ruft an, callee nimmt an; Ergebnis: (Gespräch beim Anrufer, Gespräch beim Angerufenen)"""
    out = caller.call(number or callee.number)
    inc = callee.wait_incoming()
    check(inc, f"{callee.device} klingelt nicht (Status {out.status})")
    time.sleep(pause)
    inc.answer()
    check(out.wait_state("up"), f"{caller.device} nicht verbunden ({out.state}, {out.status})")
    return out, inc


def hoeren_sich(x, y, text: str = "") -> None:
    for d, other in ((x, y), (y, x)):
        got = d.hears()
        check(got == {other.phone.tone}, f"{text}{d.phone.device} hört {sorted(got)} statt {other.phone.device}")


def halten(d) -> None:
    status = d.hold()
    check(status == 200, f"Halten: {status}")
    time.sleep(0.8)


@scenario
def s1_interner_anruf(lab):
    a, c = lab.phone("LABa"), lab.phone("LABc")
    dc, da = connect(c, a)
    hoeren_sich(dc, da)
    dc.hangup()
    check(da.wait_state("ended"), "LABa klingelt oder spricht nach dem Auflegen weiter")


@scenario
def s2_gemeinsames_klingeln(lab):
    a, b, c = lab.phone("LABa"), lab.phone("LABb"), lab.phone("LABc")
    dc = c.call("21")
    da, db = a.wait_incoming(), b.wait_incoming()
    check(da and db, "nicht beide Geräte klingeln")
    db.answer()
    check(dc.wait_state("up"), "nicht verbunden")
    check(da.wait_state("ended", 2), "LABa klingelt nach dem Annehmen weiter")
    hoeren_sich(dc, db)


@scenario
def s3_halten(lab):
    a, c = lab.phone("LABa"), lab.phone("LABc")
    dc, da = connect(c, a)
    hoeren_sich(dc, da)
    halten(da)
    check(dc.hears(1) == set(), "LABc hört LABa trotz Halten")
    check(da.resume() == 200, "Fortsetzen abgelehnt")
    hoeren_sich(dc, da, "nach dem Fortsetzen: ")


def uebernommen(d, holder, peer) -> None:
    check(d.wait_state("up"), f"Übernehmen: {d.state}, Status {d.status}")
    check(holder.wait_state("ended"), "das haltende Gerät hat das Gespräch noch")
    hoeren_sich(d, peer, "nach dem Übernehmen: ")
    check(peer.state == "up" and peer.phone.incoming.empty(), "die Gegenstelle hat ein neues Gespräch bekommen")


def beide_richtungen(lab, holen) -> None:
    a, b, c = lab.phone("LABa"), lab.phone("LABb"), lab.phone("LABc")
    for ein in (True, False):
        if ein:
            dc, da = connect(c, a)
            ring = b.wait_incoming(1)
            check(ring, "LABb klingelt nicht")
            check(ring.wait_state("ended"), f"LABb klingelt weiter ({ring.state})")
        else:
            da, dc = connect(a, c)
        halten(da)
        try:
            uebernommen(holen(b, da), da, dc)
        except Fehler as e:
            raise Fehler(("eingehend: " if ein else "ausgehend: ") + str(e)) from None
        dc.hangup()


@scenario
def s4_uebernehmen(lab):
    beide_richtungen(lab, lambda b, da: b.call("22", replaces(da, "rfc")))


@scenario
def s6_fremde_nummer(lab):
    a, d, c = lab.phone("LABa"), lab.phone("LABd"), lab.phone("LABc")
    da, _ = connect(a, c)
    halten(da)
    dd = d.call("22", replaces(da, "rfc"))
    check(dd.wait_state("ended", 3), "23 hat das gehaltene Gespräch der 21 bekommen")
    check(dd.status == 403, f"Status {dd.status} statt 403")
    # Ein einzelnes CR ist für Asterisk ein Zeilenende, für Kamailio nicht: Replaces versteckt in einer anderen Kopfzeile
    for davor in ("x", "x\0"):
        dd = d.call("22", extra=(f"Subject: {davor}\rReplaces: {replaces(da, 'rfc')}",))
        check(not dd.wait_state("up", 2), f"23 hat das Gespräch der 21 mit verstecktem Replaces bekommen ({davor!r})")
        dd.hangup()
    check(da.state == "held", "abgelehnt, aber LABa hat das Gespräch verloren")


@scenario
def s7_anrufer_weg(lab):
    a, b, c = lab.phone("LABa"), lab.phone("LABb"), lab.phone("LABc")
    da, dc = connect(a, c)
    halten(da)
    dc.hangup()
    check(da.wait_state("ended"), "LABa hält ein totes Gespräch")
    db = b.call("22", replaces(da, "rfc"))
    check(db.wait_state("ended"), f"LABb hat ein totes Gespräch ({db.state})")
    check(db.status in (481, 486, 603), f"Status {db.status}")
    return f"ok, Status {db.status}"


@scenario
def s8_holen_mit_stern8(lab):
    beide_richtungen(lab, lambda b, da: b.call("*8"))


@scenario
def s9_mehrfach(lab):
    a, b, c = lab.phone("LABa"), lab.phone("LABb"), lab.phone("LABc")
    da, dc = connect(a, c)
    for runde in (1, 2):
        halten(da)
        db = b.call("22", replaces(da, "rfc"))
        uebernommen(db, da, dc)
        halten(db)
        da = a.call("*8")
        uebernommen(da, db, dc)


@scenario
def s10_zwei_gehaltene(lab):
    a, b, c, d = (lab.phone(x) for x in ("LABa", "LABb", "LABc", "LABd"))
    da1, dc = connect(a, c)
    halten(da1)
    da2, dd = connect(a, d)
    halten(da2)
    db = b.call("*8")
    uebernommen(db, da2, dd)
    db.hangup()
    time.sleep(0.5)
    uebernommen(b.call("*8"), da1, dc)


@scenario
def s11_eigene_nummer(lab):
    a, b = lab.phone("LABa"), lab.phone("LABb")
    da, db = connect(a, b, "21")
    hoeren_sich(da, db)
    check(not a.wait_incoming(0.1), "das anrufende Gerät klingelt selbst")
    halten(db)
    uebernommen(b.call("*8"), db, da)


def events(since: int, wait: int) -> dict:
    return ruf("GET", f"/client/v1/events?ext=21&since={since}&wait={wait}", schluessel=KEY)


@scenario
def s12_wie_die_apps(lab):
    """Übernehmen mit den Angaben aus telrise, zusammengesetzt wie in SIPManager.takeOver (App unverändert)"""
    last = events(0, 0)["last"]

    def holen(b, da):
        nonlocal last
        r = events(last, 5)
        last = r["last"]
        held = [e for e in r["events"] if e["type"] == "held"]
        check(len(held) == 1 and held[0]["callId"] == da.call_id, f"Ereignisse: {r['events']}")
        e = held[0]
        check(e["remoteName"] == "Küche", f"Name der Gegenstelle: {e['remoteName']!r}")
        d = b.call(e["remoteURI"][4:].split("@")[0], f"{e['callId']};to-tag={e['localTag']};from-tag={e['remoteTag']}")
        check(d.wait_state("up"), f"Status {d.status}")
        r = events(last, 5)
        last = r["last"]
        check([x["type"] for x in r["events"]] == ["heldEnd"], f"kein Ende gemeldet: {r['events']}")
        return d
    beide_richtungen(lab, holen)


@scenario
def s13_stern8_mit_falscher_nummer(lab):
    """23 gibt sich bei *8 per P-Asserted-Identity als 21 aus"""
    a, d, c = lab.phone("LABa"), lab.phone("LABd"), lab.phone("LABc")
    da, _ = connect(a, c)
    halten(da)
    ehrlich = d.call("*8")
    check(ehrlich.wait_state("ended"), "23 bekommt das Gespräch der 21 schon ohne Fälschung")
    for h in ("P-Asserted-Identity: <sip:21@anlage.test>", "Remote-Party-ID: <sip:21@anlage.test>;party=calling;screen=yes"):
        dd = d.call("*8", extra=(h,))
        check(dd.wait_state("ended", 3), f"23 hat mit {h.split(':')[0]} das gehaltene Gespräch der 21 bekommen")
    check(da.state == "held", "abgelehnt, aber LABa hat das Gespräch verloren")


@scenario
def s14_freizeichen(lab):
    """hört der Anrufer ein Freizeichen (180)?"""
    c, a = lab.phone("LABc"), lab.phone("LABa")
    erg = []
    for n in (1, 2):
        if n == 2:
            lab.phone("LABb")
        d = c.call("21")
        check(a.wait_incoming(), "LABa klingelt nicht")
        time.sleep(1)
        erg.append(180 in d.provisional or 183 in d.provisional)
        d.hangup()
        time.sleep(1)
    check(all(erg), f"Freizeichen bei einem Gerät {'ja' if erg[0] else 'nein'}, bei zwei {'ja' if erg[1] else 'nein'}")


@scenario
def s15_annehmen_ohne_pause(lab):
    """200 sofort nach dem INVITE: Das andere Gerät muss trotzdem aufhören zu klingeln"""
    a, b, c = lab.phone("LABa"), lab.phone("LABb"), lab.phone("LABc")
    for runde in range(5):
        dc, _ = connect(c, a, pause=0)
        ring = b.wait_incoming(1)
        check(ring is None or ring.wait_state("ended", 2), f"LABb klingelt weiter (Runde {runde + 1})")
        dc.hangup()


@scenario
def s16_weiterverbinden(lab):
    a, c, d = lab.phone("LABa"), lab.phone("LABc"), lab.phone("LABd")
    da, dc = connect(a, c)
    halten(da)
    # 23 will das gehaltene Gespräch der 21 über sein eigenes Gespräch holen
    b = lab.phone("LABb")
    dd, _ = connect(d, b, "21")
    status = dd.refer("22", replaces(da, "rfc"))
    check(status == 403, f"fremdes REFER: Status {status} statt 403")
    for davor in ("X=%01&", "X=%FF&", "X=%zz&"):      # lässt sich nicht entschlüsseln
        status = dd.refer("22", replaces(da, "rfc"), davor)
        check(status == 403, f"fremdes REFER mit {davor}: Status {status} statt 403")
    check(da.state == "held" and dc.state == "up", "das gehaltene Gespräch der 21 ist verloren")
    dd.hangup()
    # 21 verbindet ihre eigenen Gespräche
    da2, dd2 = connect(a, d)
    halten(da2)
    status = da2.refer("22", replaces(da, "rfc"))
    check(status == 202, f"eigenes REFER: Status {status} statt 202")
    check(da.wait_state("ended"), "LABa hält das verbundene Gespräch noch")
    ende = time.time() + 2
    while da2.refer_status < 200 and time.time() < ende:
        time.sleep(0.05)
    check(da2.refer_status == 200, f"Weiterverbinden gemeldet als {da2.refer_status}")
    da2.hangup()                     # macht nach RFC 5589 das weiterverbindende Gerät selbst
    hoeren_sich(dc, dd2, "nach dem Verbinden: ")


@scenario
def s17_gruppe(lab):
    a, c, d = lab.phone("LABa"), lab.phone("LABc"), lab.phone("LABd")
    dd = d.call("30")
    ra, rc = a.wait_incoming(), c.wait_incoming()
    check(ra and rc, "nicht beide Nummern der Gruppe klingeln")
    time.sleep(0.3)
    rc.answer()
    check(dd.wait_state("up"), f"nicht verbunden ({dd.status})")
    check(ra.wait_state("ended", 2), "21 klingelt nach dem Annehmen weiter")
    hoeren_sich(dd, rc)


@scenario
def s18_neustart_asterisk(lab):
    """Asterisk stürzt ab und startet neu, während gehalten wird: Mitteilung verschwindet, danach geht alles wieder"""
    a, b, c = lab.phone("LABa"), lab.phone("LABb"), lab.phone("LABc")
    last = events(0, 0)["last"]
    da, _ = connect(a, c)
    halten(da)
    r = events(last, 6)
    check([e["type"] for e in r["events"]] == ["held"], f"nicht gemeldet: {r['events']}")
    print("NEUSTART", flush=True)                 # los.sh beendet den Container hart und startet ihn neu
    start = time.time()
    while True:
        r = events(r["last"], 5)
        if r["events"]:
            break
        check(time.time() - start < 25, "kein Ende gemeldet")
    check([e["type"] for e in r["events"]] == ["heldEnd"], f"Ereignisse: {r['events']}")
    dauer = time.time() - start
    leer = b.call("*8")
    check(leer.wait_state("ended") and 400 <= leer.status < 500, f"*8 ohne gehaltenes Gespräch: {leer.state}, {leer.status}")
    while a.incoming.qsize():
        a.incoming.get()
    dc, da2 = connect(c, a)
    hoeren_sich(dc, da2, "nach dem Neustart: ")
    return f"ok, Ende gemeldet nach {dauer:.0f} s"


def neustart(lab, d, c, wie: str = "NEUSTART") -> None:
    """Asterisk hart neu starten und warten, bis Anrufe wieder gehen"""
    print(wie, flush=True)
    time.sleep(3)
    for _ in range(20):
        x = d.call("99")
        x.wait_state("ended", 3)
        if x.status == 404:
            return
        time.sleep(1)
    raise Fehler("Asterisk kommt nicht wieder")


@scenario
def s22_neustart_ohne_telrise(lab):
    """Asterisk stürzt ab, während telrise weg ist: *8 darf danach kein fremdes Gespräch holen. Die Kanalnamen beginnen
    nach dem Neustart wieder von vorn, ein alter Eintrag zeigte deshalb auf das nächste Gespräch."""
    a, b, c, d = (lab.phone(x) for x in ("LABa", "LABb", "LABc", "LABd"))
    neustart(lab, d, c)
    for _ in range(20):                           # telrise hat Asterisk wieder
        if not ruf("GET", "/api/anlage")["meldung"]:
            break
        time.sleep(1)
    time.sleep(3)
    da, _ = connect(a, c)
    halten(da)
    print("WEBAUS", flush=True)
    time.sleep(3)
    neustart(lab, d, c)
    while c.incoming.qsize():
        c.incoming.get()
    dd, dc = connect(d, c)
    db = b.call("*8")
    geholt = db.wait_state("up", 3)
    noch = dd.state == "up" and dc.state == "up"
    print("WEBAN", flush=True)
    for _ in range(40):
        try:
            ruf("GET", "/api/anlage")
            break
        except (OSError, RuntimeError):
            time.sleep(1)
    check(not geholt and noch, "21 hat mit *8 das Gespräch von 22 und 23 bekommen")


@scenario
def s23_kennwort_der_telefone(lab):
    """Der App-Schlüssel (steckt in jedem QR-Code) gibt keine Zugangsdaten von Tischtelefonen her"""
    i = ruf("GET", "/client/v1/info?ext=21&device=LABgig", schluessel=KEY)
    check(not i["mobile_auth"], "Kennwort von LABgig abrufbar")


@scenario
def s24_lange_klingeln(lab):
    """Interne Anrufe klingeln 60 s, Kamailio darf nicht vorher abbrechen"""
    c, d = lab.phone("LABc"), lab.phone("LABd")
    dd = d.call("22")
    dc = c.wait_incoming()
    check(dc, "LABc klingelt nicht")
    check(not dc.wait_state("ended", 35), f"klingelt nur kurz, Status beim Anrufer {dd.status}")
    dc.answer()
    check(dd.wait_state("up"), "nach 35 s nicht mehr annehmbar")
    hoeren_sich(dd, dc)


@scenario
def s25_hinweis_am_tischtelefon(lab):
    """Gehalten: Tischtelefone der Nummer bekommen den Hinweis auf *8, nicht das haltende Gerät und nicht die Apps"""
    ruf("PUT", "/api/anlage/einstellungen", {"hinweis_ruf": False})
    try:
        nachricht_statt_anruf(lab)
    finally:
        ruf("PUT", "/api/anlage/einstellungen", {"hinweis_ruf": True})


def nachricht_statt_anruf(lab) -> None:
    app = lab.phone("LABb", app=";telrise-srtp=1")
    a, b, c = lab.phone("LABa"), lab.phone("LABb"), lab.phone("LABc")
    for halter, anderer, anruf in ((a, b, lambda: connect(c, a)), (b, a, lambda: connect(b, c)[::-1])):
        dc, dh = anruf()
        for p in lab.phones:
            p.texte.clear()
        halten(dh)
        time.sleep(1)
        check(anderer.texte == [], "Hinweis zu früh")
        time.sleep(2.5)
        check(len(anderer.texte) == 1 and anderer.texte[0].endswith("wird gehalten. *8 zum Übernehmen"),
              f"{anderer.device}: {anderer.texte}")
        check(halter.texte == [] and app.texte == [] and c.texte == [],
              f"unerwartet: Halter {halter.texte}, App {app.texte}, Gegenseite {c.texte}")
        d = anderer.call("*8")
        check(d.wait_state("up"), f"*8: {d.status}")
        hoeren_sich(d, dc)
        d.hangup()
        time.sleep(0.5)


@scenario
def s27_hinweis_anruf(lab):
    """Gehalten: Tischtelefone klingeln kurz, Abheben übernimmt. Apps und das haltende Gerät klingeln nicht."""
    app = lab.phone("LABb", app=";telrise-srtp=1")
    a, b, c = lab.phone("LABa"), lab.phone("LABb"), lab.phone("LABc")

    def leeren():
        for p in lab.phones:
            while p.incoming.qsize():
                p.incoming.get()

    def still(*geraete):
        check(all(p.incoming.empty() for p in geraete), "es klingelt, wo es nicht soll")

    dc, dh = connect(c, a)
    leeren()
    halten(dh)
    check(not b.wait_incoming(1.5), "Hinweis zu früh")
    r = b.wait_incoming(4)
    check(r, "Tischtelefon klingelt nicht")
    von = r.invite.header("from")
    check("Gehalten: Küche" in von and "*8@" in von.replace("%2A", "*"), f"Anzeige: {von}")
    still(a, app, c)
    check(not r.wait_state("ended", 8), "klingelt zu kurz")
    check(r.wait_state("ended", 4), "klingelt zu lange")
    check("cause=200" in r.grund or "cause=26" in r.grund, f"gilt als verpasst: {r.grund!r}")

    # Fortsetzen beendet das Klingeln
    check(dh.resume() == 200, "Fortsetzen abgelehnt")
    halten(dh)
    r = b.wait_incoming(5)
    check(r and dh.resume() == 200 and r.wait_state("ended", 2), "klingelt nach dem Fortsetzen weiter")

    # Abheben übernimmt, in beide Richtungen hintereinander
    halten(dh)
    r = b.wait_incoming(5)
    check(r, "klingelt beim zweiten Halten nicht")
    r.answer()
    uebernommen(r, dh, dc)
    leeren()
    time.sleep(8)                                  # die Klingelzeit läuft ab, das Gespräch bleibt
    check(r.state == "up", "Gespräch endet mit der Klingelzeit")
    halten(r)
    r2 = a.wait_incoming(5)
    check(r2, "LABa klingelt nicht, nachdem LABb hält")
    check("Gehalten: Küche" in r2.invite.header("from"), f"Anzeige danach: {r2.invite.header('from')}")
    still(b, app)
    r2.answer()
    uebernommen(r2, r, dc)


def anzeige_von(p: Phone, call_id: str) -> list[str]:
    """Zustände des Gesprächs call_id in den dialog-NOTIFYs an p (confirmed, gehalten, terminated)"""
    out = []
    for m in p.dialog_notifies:
        for d in re.findall(r"<dialog [^>]*>.*?</dialog>", m.body, re.S):
            if f'call-id="{call_id}"' in d:
                z = re.search(r"<state>(\w+)</state>", d).group(1)
                out.append("gehalten" if z == "confirmed" and 'pval="no"' in d else z)
    return out


@scenario
def s28_leitungsanzeige(lab):
    """Anruf an 21, LABb nimmt an: LABa sieht das Gespräch, LABb nie sein eigenes (Kamailio meldet, wer angenommen hat)"""
    a, b, c = lab.phone("LABa"), lab.phone("LABb"), lab.phone("LABc")
    for p in (a, b):
        check(p.abonnieren() == 200, f"{p.device}: dialog-Abo nicht angenommen")
    ende = time.time() + 3
    while time.time() < ende and not (a.dialog_notifies and b.dialog_notifies):
        time.sleep(0.1)
    check(a.dialog_notifies and b.dialog_notifies, "kein erstes NOTIFY")
    dc = c.call("21")
    da, db = a.wait_incoming(), b.wait_incoming()
    check(da and db, "nicht beide Geräte klingeln")
    time.sleep(0.3)
    db.answer()
    check(dc.wait_state("up"), "nicht verbunden")
    check(da.wait_state("ended", 2), "LABa klingelt nach dem Annehmen weiter")
    time.sleep(1.5)
    cid = db.call_id            # Bein Asterisk -> LABb: dessen Call-ID meldet Kamailio, sie ist die Kennung im dialog-XML
    print(f"   LABa: {anzeige_von(a, cid)}, LABb: {anzeige_von(b, cid)}", flush=True)
    check(anzeige_von(a, cid) == ["confirmed"], f"LABa sieht das Gespräch nicht: {anzeige_von(a, cid)}")
    check(anzeige_von(b, cid) == [], f"LABb sieht sein eigenes Gespräch: {anzeige_von(b, cid)}")
    halten(db)
    time.sleep(1)
    check(anzeige_von(a, cid)[-1:] == ["gehalten"], f"LABa: Halten nicht angezeigt {anzeige_von(a, cid)}")
    check(anzeige_von(b, cid) == [], f"LABb: eigenes Halten gemeldet {anzeige_von(b, cid)}")
    dc.hangup()
    check(db.wait_state("ended"), "LABb spricht nach dem Auflegen weiter")
    time.sleep(1)
    check(anzeige_von(a, cid)[-1:] == ["terminated"], f"LABa: Ende nicht angezeigt {anzeige_von(a, cid)}")
    check(anzeige_von(b, cid) == [], f"LABb: eigenes Ende gemeldet {anzeige_von(b, cid)}")
    check(not any("<dialog " in m.body for m in b.dialog_notifies), "LABb bekam irgendein Gespräch gemeldet")


@scenario
def s29_hinweis_leitungsanzeige(lab):
    """Hinweis-Anruf: ein Tischtelefon mit dialog-Abo (zeigt das gehaltene Gespräch schon) klingelt nicht, eins ohne Abo
    schon; ohne Abo klingelt es wieder. Bleibt kein Gerät übrig, klingelt nichts, Fortsetzen geht weiter."""
    a, c, gig = lab.phone("LABa"), lab.phone("LABc"), lab.phone("LABgig")

    def leeren():
        for p in lab.phones:
            while p.incoming.qsize():
                p.incoming.get()

    check(gig.abonnieren() == 200, "LABgig: dialog-Abo nicht angenommen")
    dc, dh = connect(c, a)
    leeren()
    # nur das Gerät mit Abo neben dem haltenden: kein Zweig übrig, Kamailio 480, nichts klingelt
    halten(dh)
    check(not gig.wait_incoming(6), "LABgig klingelt trotz Leitungsanzeige")
    check(dh.resume() == 200, "Fortsetzen abgelehnt (ohne Zweig für den Hinweis)")
    # mit einem Gerät ohne Abo: nur das klingelt
    b = lab.phone("LABb")
    time.sleep(1)
    leeren()
    halten(dh)
    r = b.wait_incoming(5)
    check(r, "LABb (ohne Abo) klingelt nicht")
    check(gig.incoming.empty(), "LABgig klingelt trotz Leitungsanzeige")
    check(dh.resume() == 200 and r.wait_state("ended", 2), "klingelt nach dem Fortsetzen weiter")
    # Abo beendet: LABgig klingelt wie vorher
    check(gig.abonnieren(0) == 200, "Abo nicht beendet")
    time.sleep(0.5)
    leeren()
    halten(dh)
    rg, rb = gig.wait_incoming(5), b.wait_incoming(2)
    check(rg and rb, f"ohne Abo klingeln nicht beide (LABgig {bool(rg)}, LABb {bool(rb)})")
    rg.answer()
    uebernommen(rg, dh, dc)


@scenario
def s26_name_im_push(lab):
    """Der Anrufername kommt auch mit Umlauten im Push an"""
    lab.phone("LABa", app=f";telrise-srtp=1;pn-provider=apns;pn-prid={'ab' * 32}:voip;pn-param=TEAM.app.voip")
    c = lab.phone("LABc")
    d = c.call("21")
    ende, von = time.time() + 15, None            # das Relay schreibt seinen Stand alle 5 s
    while not von and time.time() < ende:
        time.sleep(0.5)
        von = (ruf("GET", "/api/phoneapp")["relay"].get("last_push") or {}).get("from")
    d.hangup()
    check(von == "Küche", f"Name im Push: {von!r}")


@scenario
def s21_makeln(lab):
    """zweimal hin und her: keine Mitteilung, obwohl *8 jederzeit ginge"""
    a, c, d = lab.phone("LABa"), lab.phone("LABc"), lab.phone("LABd")
    last = events(0, 0)["last"]
    da, _ = connect(a, c)
    halten(da)
    da2, _ = connect(a, d)
    for _ in range(2):
        halten(da2)
        check(da.resume() == 200, "Fortsetzen abgelehnt")
        time.sleep(1)
        halten(da)
        check(da2.resume() == 200, "Fortsetzen abgelehnt")
        time.sleep(1)
    r = events(last, 0)
    check(r["events"] == [], f"Mitteilung beim Makeln: {r['events']}")


@scenario
def s19_fremde_call_id(lab):
    """Wer die Call-ID eines fremden Gesprächs noch einmal benutzt, darf es sich damit nicht aneignen"""
    a, c, d = lab.phone("LABa"), lab.phone("LABc"), lab.phone("LABd")
    da, _ = connect(a, c)
    halten(da)
    x = d.call("22", call_id=da.call_id)
    check(x.wait_state("ended", 5) and x.status == 403, f"fremde Call-ID: {x.state}, Status {x.status}")
    y = d.call("22", replaces(da, "rfc"))
    check(y.wait_state("ended", 5) and y.status == 403, f"danach übernommen: {y.state}, Status {y.status}")
    check(da.resume() == 200, "LABa kann nicht fortsetzen")


@scenario
def s20_nicht_erreichbar(lab):
    """allein an der eigenen Nummer, abgemeldeter Anschluss, unbekannte Nummer: kein Klingeln ins Leere"""
    c = lab.phone("LABc")
    for ziel in ("22", "23", "99"):
        x = c.call(ziel)
        check(x.wait_state("ended", 8), f"{ziel}: kein Ende ({x.state})")
        check(400 <= x.status < 700 and x.status != 408, f"{ziel}: Status {x.status}")
    check(not c.wait_incoming(0.1), "LABc klingelt selbst")


# ---------- Leitungen nach draußen, gegen das simulierte Amt (amt/) ----------

NR1, NR2 = "+4930271111", "+4930272222"
def ami(aktion: str, **felder) -> dict:
    """Eine AMI-Aktion an die Anlage, Ergebnis: ihre Antwort"""
    zeilen = [f"Action: {aktion}", "ActionID: lab"] + [f"{k}: {v}" for k, v in felder.items()]
    with socket.create_connection((os.environ["ASTERISK"], 5038), 5) as s:
        s.sendall((f"Action: Login\r\nUsername: telrise\r\nSecret: {os.environ['AMT_KENNWORT']}\r\nEvents: off\r\n\r\n"
                   + "\r\n".join(zeilen) + "\r\n\r\nAction: Logoff\r\n\r\n").encode())
        out = b""
        while data := s.recv(65536):
            out += data
    block = next((b for b in out.decode("utf-8", "replace").split("\r\n\r\n") if "ActionID: lab" in b), "")
    return {k: v for k, _, v in (z.partition(": ") for z in block.split("\r\n"))}


@scenario
def v1_knopf_voicemail(lab):
    """302 eines Geräts (Knopf „Voicemail“) beendet das Klingeln überall, Besetzt nicht"""
    a, b, c = lab.phone("LABa"), lab.phone("LABb"), lab.phone("LABc")
    for knopf in (True, False):
        dc = c.call("21")
        da, db = a.wait_incoming(), b.wait_incoming()
        check(da and db, "nicht beide Geräte klingeln")
        time.sleep(0.3)
        if knopf:
            da.redirect("*98")
            check(db.wait_state("ended", 2), "LABb klingelt nach „Voicemail“ weiter")
            check(dc.wait_state("ended", 2), f"Anrufer wartet weiter ({dc.state})")
        else:
            da.reject(486)
            check(not db.wait_state("ended", 2), "LABb verstummt, obwohl LABa nur besetzt ist")
            dc.hangup()
            check(db.wait_state("ended", 2), "LABb klingelt nach dem Auflegen weiter")


@scenario
def v2_anzeige_nur_telefone(lab):
    """Nachrichtenanzeige: Tischtelefone bekommen sie, Apps nicht"""
    app, tel = lab.phone("LABa", app=";telrise-srtp=1"), lab.phone("LABgig")
    time.sleep(1.5)                                # nach der Anmeldung schickt telrise den Stand
    tel.notifies.clear()
    r = ami("PJSIPNotify", URI=f"sip:21@{HOST_IP}:5064", Variable="Event=message-summary,"
            "Content-type=application/simple-message-summary,Content=Messages-Waiting: yes,Content=Voice-Message: 2/5 (0/0)")
    check(r.get("Response") == "Success", f"Asterisk: {r}")
    time.sleep(1.5)
    check(len(tel.notifies) == 1, f"LABgig bekam {len(tel.notifies)} Meldungen")
    text = tel.notifies[0].body
    check("Messages-Waiting: yes" in text and "Voice-Message: 2/5 (0/0)" in text, f"Inhalt: {text!r}")
    check(app.notifies == [], "die App hat die Anzeige auch bekommen")


ECHO, ANSAGE = "03027999", "03027998"


def amt(*aktionen: str) -> str:
    """AMI-Aktionen an das simulierte Amt, Ergebnis: alles, was es antwortet"""
    with socket.create_connection((AMT, 5038), 5) as s:
        s.sendall("".join(a + "\r\n\r\n" for a in (
            f"Action: Login\r\nUsername: amt\r\nSecret: {os.environ['AMT_KENNWORT']}\r\nEvents: off", *aktionen,
            "Action: Logoff")).encode())
        out = b""
        while data := s.recv(65536):
            out += data
    return out.decode("utf-8", "replace")


def amt_befehl(b: str) -> str:
    return amt(f"Action: Command\r\nCommand: {b}")


def gesehen() -> list[list[str]]:
    """Anrufe, die beim Amt ankamen: [gerufene Nummer, From, PAI, Konto]"""
    zeilen = [z.partition(": /amt/")[2] or z.partition("/amt/")[2] for z in amt_befehl("database show amt").splitlines()]
    return [w.split("|") for _, w in sorted((int(k), w.strip()) for k, _, w in (z.partition(":") for z in zeilen if z))]


def amt_bindung() -> str:
    """Ablauf der Anmeldung von konto1 beim Amt (Registrar in der AstDB), "" ohne Bindung"""
    x = re.search(r'contact/konto1;.*"expiration_time":"(\d+)"', amt_befehl("database show registrar/contact"))
    return x[1] if x else ""


def amt_gespraeche() -> int:
    return sum("PJSIP/" in z for z in amt_befehl("core show channels concise").splitlines())


def amt_absender() -> str:
    """Wen die Anlage dem Amt in ihrer Antwort als Angerufenen nennt"""
    kanal = next(x.partition(": ")[2] for x in amt("Action: CoreShowChannels").splitlines() if x.startswith("Channel: "))
    return re.search(r"^Value: (.*?)\r?$", amt(
        f"Action: Getvar\r\nChannel: {kanal}\r\nVariable: PJSIP_RESPONSE_HEADER(read,P-Asserted-Identity)"), re.M)[1]


def amt_ruft(nummer: str = NR1, konto: str = "konto1", von: str = "+491701234567", app: str = "Echo") -> None:
    """app: was das Amt nach dem Annehmen tut, Echo oder "Playback\r\nData: …" """
    amt(f"Action: Originate\r\nChannel: PJSIP/{nummer}@{konto}\r\nApplication: {app}\r\nAsync: true\r\nTimeout: 20000\r\n"
        f"CallerID: <{von}>")


def leitung(nr: int, **w) -> None:
    ruf("PUT", f"/api/anlage/leitung/{nr}", w)


def standort(notruf) -> None:
    ruf("PUT", "/api/anlage/standort/1", {"name": "Zentrale", "vorwahl": "3027", "notruf_leitung": notruf})


def warten(f, text: str, sekunden: float = 20) -> None:
    ende = time.time() + sekunden
    while not f():
        check(time.time() < ende, text)
        time.sleep(0.2)


def zustand(nr: int) -> str:
    return next(x["zustand"] for x in ruf("GET", "/api/anlage")["leitungen"] if x["id"] == nr)


def abgehend_21(nr: str) -> None:
    """Nummer nach draußen von 21. Eine eigene Rufnummer (zeigt auf 21 und ist seine abgehende) geht vor, solange sie
    das ist: Ihre Zeile zeigt deshalb für den Wechsel kurz auf 22"""
    d = ruf("GET", "/api/anlage")
    eigene = next(a for a in d["anschluesse"] if a["nummer"] == "21")["rufnummer"]
    if eigene == nr:
        return
    zeile = next((r for r in d["rufnummern"] if r["e164"] == eigene), None)
    if zeile:
        ruf("PUT", f"/api/anlage/rufnummer/{eigene}", {"leitung": zeile["leitung"], "ziel": "22"})
    try:
        ruf("PUT", "/api/anlage/anschluss/21", {"name": "Thomas", "standort": 1, "abgehend": nr})
    finally:
        if zeile:
            ruf("PUT", f"/api/anlage/rufnummer/{eigene}", {"leitung": zeile["leitung"], "ziel": "21"})
    check(next(a for a in ruf("GET", "/api/anlage")["anschluesse"] if a["nummer"] == "21")["abgehend"] == nr, f"21 wählt nicht über {nr}")


def leitungen_anlegen() -> None:
    """Grundzustand vor jedem A-Ablauf: 21 ruft über Leitung 1 an, 22 hat keine abgehende Nummer"""
    da = ruf("GET", "/api/anlage")
    vorgabe = {"host": AMT, "ausland": 0, "minuten": 120, "gleichzeitig": 2}
    for nr in (1, 2):
        if nr in {x["id"] for x in da["leitungen"]}:
            leitung(nr, **vorgabe)
        else:
            ruf("PUT", "/api/anlage/leitung/neu", {"name": f"Amt {nr}", "art": "provider", "standort": 1, **vorgabe,
                                                   "benutzer": f"konto{nr}", "kennwort": os.environ["AMT_KENNWORT"]})
    for nummer, nr, ziel in ((NR1, 1, "21"), (NR2, 2, "30")):
        if nummer not in {x["e164"] for x in da["rufnummern"]}:
            ruf("PUT", f"/api/anlage/rufnummer/{nummer}", {"neu": True, "leitung": nr, "ziel": ziel})
    abgehend_21(NR1)
    standort(None)
    warten(lambda: zustand(1) == zustand(2) == "angemeldet", "Leitungen melden sich nicht an", 45)
    warten(lambda: amt_gespraeche() == 0, "beim Amt läuft noch ein Gespräch")
    amt_befehl("database deltree amt")


def amtslauf(f):
    def lauf(lab):
        leitungen_anlegen()
        return f(lab)
    lauf.__name__ = f.__name__
    return scenario(lauf)


def waehlen(p: Phone, nummer: str) -> "object":
    d = p.call(nummer)
    check(d.wait_state("up", 10), f"{p.device} wählt {nummer}: {d.state}, Status {d.status}")
    return d


def abgelehnt(p: Phone, nummer: str, status: int) -> None:
    vorher = len(gesehen())
    d = p.call(nummer)
    check(d.wait_state("ended", 8), f"{nummer} nicht abgelehnt ({d.state})")
    check(d.status == status, f"{nummer}: Status {d.status} statt {status}")
    check(len(gesehen()) == vorher, f"{nummer} kam beim Amt an")


def echo(d, text: str = "") -> None:
    """Das Amt schickt den Ton zurück: hört das Gerät sich selbst, geht der Ton in beide Richtungen"""
    got = d.hears()
    check(got == {d.phone.tone}, f"{text}{d.phone.device} hört {sorted(got)} statt sich selbst")


@amtslauf
def a1_hinaus(lab):
    a = lab.phone("LABa")
    for nummer, erwartet in ((ECHO, "+493027999"), ("999000", "+493027999000"), ("004930123456", "+4930123456"),
                             ("+4930123456", "+4930123456"), ("116117", "116117")):
        d = waehlen(a, nummer)
        g = gesehen()[-1]
        check(g[0] == erwartet, f"{nummer}: das Amt sieht {g[0]}")
        check(g[1] == "konto1" and f"sip:{NR1}@" in g[2] and g[3] == "konto1", f"Absender: {g}")
        echo(d)
        d.hangup()
    for unsinn in ("+490336123456", "+49+30123456", "0", "+0301234567", "11999", "0030&PJSIP/21", "03027999)"):
        abgelehnt(a, unsinn, 404)


@amtslauf
def a2_herein(lab):
    a, b, c = lab.phone("LABa"), lab.phone("LABb"), lab.phone("LABc")
    amt_ruft()
    ra, rb = a.wait_incoming(), b.wait_incoming()
    check(ra and rb, "nicht alle Geräte der 21 klingeln")
    check(c.incoming.empty(), "22 klingelt auch")
    check("sip:+491701234567@" in ra.invite.header("from"), f"Anrufer: {ra.invite.header('from')}")
    ra.answer()
    check(rb.wait_state("ended"), "LABb klingelt weiter")
    echo(ra)
    ra.hangup()
    warten(lambda: amt_gespraeche() == 0, "das Amt hat das Gespräch noch", 3)
    amt_ruft(NR2, "konto2", "01701234567")
    ra, rb, rc = a.wait_incoming(), b.wait_incoming(), c.wait_incoming()
    check(ra and rb and rc, "die Gruppe klingelt nicht")
    check("sip:+491701234567@" in rc.invite.header("from"), f"Anrufer national gemeldet: {rc.invite.header('from')}")
    for x in (ra, rb, rc):
        x.hangup()
    warten(lambda: amt_gespraeche() == 0, "nach dem Ablehnen klingelt es beim Amt weiter", 5)
    amt_ruft(von="21")                             # gibt sich als interne Nummer aus
    ra, rb = a.wait_incoming(), b.wait_incoming()
    check(ra and rb and "sip:21@" not in ra.invite.header("from"), "Anrufer von draußen erscheint als interne 21")
    ra.hangup()
    rb.hangup()
    warten(lambda: amt_gespraeche() == 0, "nach dem Ablehnen klingelt es beim Amt weiter", 5)
    leitung(1, gerufen="fest")                     # Provider meldet nur den Namen des Kontos
    try:
        amt_ruft("konto1")
        ra, rb = a.wait_incoming(), b.wait_incoming()
        check(ra and rb, "Anruf an den Kontonamen klingelt nicht bei der Rufnummer der Leitung")
        ra.hangup()
        rb.hangup()
        warten(lambda: amt_gespraeche() == 0, "nach dem Ablehnen klingelt es beim Amt weiter", 5)
    finally:
        leitung(1, gerufen="to")
    for fremd in ("konto1", "+4930279999", "22", "*8", "+4930123456"):        # nicht unsere Nummern
        amt_ruft(fremd)
        time.sleep(1)
        check(all(p.incoming.empty() for p in lab.phones), f"Anruf an {fremd} klingelt")
        check(amt_gespraeche() == 0, f"Anruf an {fremd} steht")


@amtslauf
def a3_herein_halten_uebernehmen(lab):
    a, b = lab.phone("LABa"), lab.phone("LABb")
    last = events(0, 0)["last"]
    amt_ruft()
    da, rb = a.wait_incoming(), b.wait_incoming()
    da.answer()
    echo(da)
    halten(da)
    e = [x for x in events(last, 5)["events"] if x["type"] == "held"]
    check(e and e[0]["remoteURI"].startswith("sip:+491701234567@"), f"Mitteilung: {e}")
    db = b.call(e[0]["remoteURI"][4:].split("@")[0], replaces(da, "rfc"))
    check(db.wait_state("up") and da.wait_state("ended"), f"Übernehmen: {db.state}, {db.status}")
    echo(db, "nach dem Übernehmen: ")
    halten(db)
    d2 = a.call("*8")
    check(d2.wait_state("up") and db.wait_state("ended"), f"*8: {d2.state}, {d2.status}")
    echo(d2, "nach *8: ")
    check(amt_gespraeche() == 1, "das Amt hat ein anderes Gespräch")


@amtslauf
def a4_ohne_abgehende_nummer(lab):
    abgelehnt(lab.phone("LABc"), ECHO, 403)


@amtslauf
def a23_amtsholung(lab):
    a = lab.phone("LABa")
    ruf("PUT", "/api/anlage/einstellungen", {"amt": True})
    try:
        time.sleep(2)
        for gewaehlt, soll in (("02345", "+4930272345"), ("0999", "+493027999"), ("003027999", "+493027999"),
                               ("030272345", "+4930272345")):
            waehlen(a, gewaehlt).hangup()
            check(gesehen()[-1][0] == soll, f"{gewaehlt}: das Amt sieht {gesehen()[-1]}")
        check(ruf("GET", "/api/anlage")["einstellungen"]["hinweis_ruf"] is True, "hinweis_ruf überschrieben")
    finally:
        ruf("PUT", "/api/anlage/einstellungen", {"amt": False})


@amtslauf
def a5_ausland(lab):
    a = lab.phone("LABa")
    for teuer in ("0033123456789", "+33123456789", "0900123456", "11833"):
        abgelehnt(a, teuer, 403)
    leitung(1, ausland=1)
    waehlen(a, "0033123456789").hangup()
    check(gesehen()[-1][0] == "+33123456789", f"das Amt sieht {gesehen()[-1]}")


@amtslauf
def a6_minuten(lab):
    a, b = lab.phone("LABa"), lab.phone("LABb")
    stand = next(x for x in ruf("GET", "/api/anlage")["leitungen"] if x["id"] == 1).get("verbraucht", 0)
    grenze = -(-stand // 60) + 1                   # die vorigen Abläufe haben schon telefoniert
    leitung(1, minuten=grenze)
    for uebernehmen in (False, True):
        if uebernehmen:
            grenze += 1
            leitung(1, minuten=grenze)
        stand = next(x for x in ruf("GET", "/api/anlage")["leitungen"] if x["id"] == 1).get("verbraucht", 0)
        soll = grenze * 60 - stand
        d = waehlen(a, ECHO)
        start = time.time()
        if uebernehmen:
            time.sleep(20)
            halten(d)
            d = b.call("*8")
            check(d.wait_state("up"), f"*8: {d.status}")
        check(d.wait_state("ended", soll + 10), "das Gespräch läuft über die Grenze hinaus")
        dauer = time.time() - start
        check(abs(dauer - soll) <= 5, f"Ende nach {dauer:.0f} s statt {soll} s (übernommen: {uebernehmen})")
        time.sleep(0.5)
        abgelehnt(a, ECHO, 403)
    neustart(lab, a, None, "NEUANLEGEN")
    abgelehnt(a, ECHO, 403)                        # ein Deployment hebt die Grenze nicht auf


@amtslauf
def a7_gleichzeitig(lab):
    a, b = lab.phone("LABa"), lab.phone("LABb")
    d1, d2 = waehlen(a, ECHO), waehlen(b, ECHO)
    abgelehnt(a, ECHO, 486)
    # auch nach einem Übernehmen zählt das Gespräch noch
    halten(d1)
    d3 = b.call("*8")
    check(d3.wait_state("up"), f"*8: {d3.status}")
    abgelehnt(a, ECHO, 486)
    d2.hangup()
    time.sleep(0.5)
    waehlen(a, ECHO)


@amtslauf
def a8_notruf(lab):
    a, b, c = lab.phone("LABa"), lab.phone("LABb"), lab.phone("LABc")
    standort(2)
    leitung(1, gleichzeitig=1)
    leitung(2, gleichzeitig=1)
    waehlen(a, ECHO)                               # Leitung 1 ist belegt
    amt_ruft(NR2, "konto2")                        # Leitung 2 auch
    c.wait_incoming().answer()
    leitung(2, minuten=1)
    for nr in ("112", "110"):
        d = waehlen(b, nr)
        g = gesehen()[-1]
        check(g[0] == nr and g[3] == "konto2", f"Notruf kam an als {g}")
        check(NR2 in g[2], f"Absender des Notrufs: {g[2]}")
        echo(d)
        d.hangup()


@amtslauf
def a9_notruf_ohne_notrufleitung(lab):
    a, c = lab.phone("LABa"), lab.phone("LABc")
    waehlen(a, "112").hangup()
    check(gesehen()[-1][0] == "112" and gesehen()[-1][3] == "konto1" and NR1 in gesehen()[-1][2], f"21: {gesehen()[-1]}")
    waehlen(c, "112").hangup()
    check(gesehen()[-1][0] == "112" and gesehen()[-1][3] == "konto1", f"22: {gesehen()[-1]}")
    # Nach einem Neustart meldet sich Asterisk erst nach bis zu 10 s an. Die eigene Leitung gilt deshalb nicht als tot.
    neustart(lab, a, c)
    ende = time.time() + 15
    while time.time() < ende:
        waehlen(a, "112").hangup()
        check(gesehen()[-1][3] == "konto1", f"21 nach dem Neustart: {gesehen()[-1]}")
        time.sleep(1)
    leitung(1, host=f"{AMT.rpartition('.')[0]}.99")                  # da ist niemand
    try:
        warten(lambda: zustand(1) == "nicht erreichbar", "Leitung 1 gilt noch als erreichbar", 60)
        time.sleep(11)                             # telrise sagt es Asterisk alle 10 s
        for p in (a, c):
            start = time.time()
            waehlen(p, "112").hangup()
            check(gesehen()[-1][3] == "konto2", f"{p.device}: {gesehen()[-1]}")
            check(time.time() - start < 4, f"Notruf brauchte {time.time() - start:.0f} s")
    finally:
        leitung(1, host=AMT)


@amtslauf
def a10_eigene_nummer_von_innen(lab):
    a, c = lab.phone("LABa"), lab.phone("LABc")
    for nummer in (NR1, "030271111", "00" + NR1[1:]):
        dc, da = connect(c, a, nummer)
        hoeren_sich(dc, da)
        check("sip:22@" in da.invite.header("from"), f"Anrufer: {da.invite.header('from')}")
        dc.hangup()
        check(da.wait_state("ended"), "LABa spricht weiter")
    check(gesehen() == [], f"beim Amt angekommen: {gesehen()}")


@amtslauf
def a11_fremdes_geraet(lab):
    """INVITE direkt an Asterisk, an Kamailio vorbei, als angebliche 21"""
    c = lab.phone("LABc")
    nummer, kennwort = DEVICES["LABa"]
    p = Phone("LABa", nummer, kennwort, (FREMD, 5099), DOMAIN, HOST_IP, 0, 0x55)
    try:
        for ziel in ("22", ECHO, "112", "*8"):
            d = p.call(ziel, extra=("X-Telrise-Geraet: LABa",))
            check(not d.wait_state("up", 2), f"{ziel} ging durch")
        check(c.incoming.empty(), "22 klingelt")
        check(gesehen() == [], f"beim Amt angekommen: {gesehen()}")
    finally:
        p.running = False
        p.sock.close()


@amtslauf
def a12_zwei_leitungen_verbinden(lab):
    a, b, c = lab.phone("LABa"), lab.phone("LABb"), lab.phone("LABc")
    for geholt in (False, True):
        d1 = waehlen(a, ECHO)
        halten(d1)
        wer = a
        if geholt:
            d1 = b.call("*8")
            check(d1.wait_state("up"), f"*8: {d1.status}")
            halten(d1)
            wer = b
        d2 = waehlen(wer, ECHO)
        check(amt_gespraeche() == 2, "keine zwei Gespräche")
        check(d2.refer(ECHO, replaces(d1, "rfc")) == 202, "REFER abgelehnt")
        warten(lambda: amt_gespraeche() == 0, f"zwei Leitungen bleiben verbunden (geholt: {geholt})", 2.5)
        d2.hangup()
    # eine Seite intern: bleibt
    d1 = waehlen(a, ECHO)
    halten(d1)
    d2, dc = connect(a, c)
    halten(d2)
    check(d2.refer(ECHO, replaces(d1, "rfc")) == 202, "REFER abgelehnt")
    check(d1.wait_state("ended"), "LABa hat die Leitung noch")
    d2.hangup()
    time.sleep(2.5)
    check(amt_gespraeche() == 1 and dc.state == "up", "Gespräch mit einer internen Seite wurde getrennt")
    echo(dc, "nach dem Verbinden: ")
    dc.hangup()
    # Anruf von draußen ohne Rückfrage weitergeben
    warten(lambda: amt_gespraeche() == 0, "Gespräch noch da", 3)
    amt_ruft()
    da = a.wait_incoming()
    da.answer()
    echo(da)                                       # erst wenn Asterisk beide verbunden hat, geht das Weitergeben
    check(da.refer("22") == 202, "REFER abgelehnt")
    dc = c.wait_incoming()
    check(dc, "22 klingelt nach dem Weitergeben nicht")
    dc.answer()
    echo(dc, "nach dem Weitergeben: ")
    check(dc.state == "up", "Gespräch nach dem Weitergeben weg")
    # von draußen nach draußen nicht
    check(dc.refer("030123456") in (202, 403), "REFER")
    warten(lambda: amt_gespraeche() == 0, "Anrufer von draußen hängt noch", 5)
    check(not any(g[0] == "+4930123456" for g in gesehen()), "Anrufer von draußen telefoniert über die Anlage nach draußen")


# ---------- Echotest *43 (Testanruf des Einrichtungsassistenten) ----------

@scenario
def e1_echotest(lab):
    a = lab.phone("LABa")
    d = a.call("*43")
    check(d.wait_state("up", 5), f"*43: {d.state}, Status {d.status}")
    got = d.hears()
    check(got == {a.tone}, f"LABa hört {sorted(got)} statt sich selbst")
    d.hangup()


@amtslauf
def e2_echotest_von_draussen(lab):
    """Ein Anrufer von draußen, den ein Gerät auf *43 weitergibt, bekommt kein Echo und kein Gespräch"""
    a = lab.phone("LABa")
    amt_ruft()
    da = a.wait_incoming()
    da.answer()
    echo(da)
    check(da.refer("*43") in (202, 403), "REFER")
    warten(lambda: amt_gespraeche() == 0, "Anrufer von draußen hängt noch am Echotest", 5)


# ---------- Voicemail (V1 und V2 stehen oben) ----------

PIN = {"21": "0471", "30": "5555"}


def postfach(nr: str, **w) -> None:
    ruf("PUT", f"/api/anlage/postfach/{nr}", {"eingeschaltet": True, "pin": PIN[nr], "sekunden": 5, "email": "", **w})


def stand(nr: str) -> tuple[int, int]:
    """(neue, gehörte Nachrichten)"""
    return next(((p["neu"], p["alt"]) for p in ruf("GET", "/api/anlage")["postfaecher"] if p["nummer"] == nr), (0, 0))


def mit_postfach(*nummern: str, amt: bool = False):
    """Ablauf mit leeren, eingeschalteten Postfächern; danach sind sie wieder aus und leer"""
    def huelle(f):
        def lauf(lab):
            if amt:
                leitungen_anlegen()
            leeren(*nummern)
            for nr in nummern:
                postfach(nr)
            try:
                return f(lab)
            finally:
                for nr in nummern:
                    postfach(nr, eingeschaltet=False)
                leeren(*nummern)
        lauf.__name__ = f.__name__
        return scenario(lauf)
    return huelle


def leeren(*nummern: str) -> None:
    if any(stand(nr) != (0, 0) for nr in nummern):
        print("SPOOLLEER", flush=True)
        warten(lambda: all(stand(nr) == (0, 0) for nr in nummern), "Nachrichten lassen sich nicht wegräumen")


def im_postfach(d, sekunden: float = 2) -> None:
    check(d.wait_state("up", sekunden), f"nicht im Postfach ({d.state}, Status {d.status})")


def aufsprechen(d, sekunden: float = 4) -> None:
    """Ansage und Ton abwarten (solange schickt Asterisk etwas), sprechen, auflegen"""
    time.sleep(1.5)
    check(d.packets_recent(), "keine Ansage zu hören")
    warten(lambda: not d.packets_recent(), "die Ansage hört nicht auf", 30)
    time.sleep(sekunden)
    d.hangup()


def stand_wird(nr: str, soll: tuple[int, int]) -> None:
    warten(lambda: stand(nr) == soll, f"Postfach {nr}: {stand(nr)} statt {soll}", 5)


def hoert_nachricht(d, ton: int, sekunden: float = 25) -> bool:
    """Die Ansagen dazwischen enthalten auch gleichförmige Pakete, deshalb zählt nur der gesuchte Ton"""
    ende = time.time() + sekunden
    while time.time() < ende and d.state == "up":
        if sum(b == ton for _, b in list(d.heard)) >= 25:
            return True
        time.sleep(0.2)
    return False


def abfragen(p: Phone, nummer: str, pin: str = "") -> "object":
    """Postfach öffnen und die erste neue Nachricht verlangen"""
    d = p.call(nummer)
    check(d.wait_state("up", 5), f"{nummer}: {d.state}, Status {d.status}")
    time.sleep(1.5)
    if pin:
        d.dtmf(pin + "#")
        time.sleep(1.5)
    d.dtmf("1")
    return d


@mit_postfach("21")
def v3_niemand_nimmt_an(lab):
    a, c = lab.phone("LABa"), lab.phone("LABc")
    dc = c.call("21")
    da, start = a.wait_incoming(), time.time()
    check(da, "LABa klingelt nicht")
    check(da.wait_state("ended", 9), "LABa klingelt weiter")
    dauer = time.time() - start
    check(4.5 < dauer < 7, f"geklingelt {dauer:.1f} s statt 5 s")
    im_postfach(dc)
    aufsprechen(dc)
    stand_wird("21", (1, 0))


@mit_postfach("21")
def e3_modul_voicemail(lab):
    """Modul Voicemail aus: niemand nimmt ab, der Anruf endet nach der Klingeldauer des Anschlusses (60 s, nicht die 5 s
    des Postfachs) ohne Postfach; wieder an: nach der Klingeldauer des Postfachs meldet es sich"""
    a, c = lab.phone("LABa"), lab.phone("LABc")
    ruf("PUT", "/api/module/voicemail", {"an": False})
    try:
        dc = c.call("21")
        da, start = a.wait_incoming(), time.time()
        check(da, "LABa klingelt nicht")
        check(not da.wait_state("ended", 8), "LABa hört nach der Postfach-Zeit auf, obwohl das Modul aus ist")
        check(dc.state != "up", "Anrufer im Postfach, obwohl das Modul aus ist")
        check(da.wait_state("ended", 60), "LABa klingelt endlos")
        dauer = time.time() - start
        check(55 < dauer < 66, f"geklingelt {dauer:.1f} s statt 60 s")
        check(dc.wait_state("ended", 3), f"Anrufer wartet weiter ({dc.state})")
        check(dc.state == "ended" and dc.status != 200, f"Anruf wurde angenommen ({dc.state}, Status {dc.status})")
        check(stand("21") == (0, 0), "Nachricht im Postfach")
    finally:
        ruf("PUT", "/api/module/voicemail", {"an": True})
    postfach("21")
    dc = c.call("21")
    da, start = a.wait_incoming(), time.time()
    check(da, "LABa klingelt nicht")
    check(da.wait_state("ended", 9), "LABa klingelt weiter")
    check(4.5 < time.time() - start < 7, "Klingeldauer nicht die des Postfachs")
    im_postfach(dc)
    aufsprechen(dc)
    stand_wird("21", (1, 0))


@mit_postfach("21")
def v4_besetzt_abgelehnt_knopf(lab):
    postfach("21", sekunden=60)
    a, c = lab.phone("LABa"), lab.phone("LABc")
    for code in (486, 603):
        dc = c.call("21")
        da = a.wait_incoming()
        time.sleep(0.3)
        da.reject(code)
        im_postfach(dc)
        dc.hangup()
    b = lab.phone("LABb")
    for code in (603, 302):
        dc = c.call("21")
        da, db = a.wait_incoming(), b.wait_incoming()
        check(da and db, "nicht beide Geräte klingeln")
        time.sleep(0.3)
        da.redirect("*98") if code == 302 else da.reject(code)
        check(db.wait_state("ended", 2), f"LABb klingelt nach {code} weiter")
        im_postfach(dc)
        dc.hangup()


@mit_postfach("21")
def v5_niemand_angemeldet(lab):
    dc = lab.phone("LABc").call("21")
    im_postfach(dc)


@scenario
def v6_ohne_postfach(lab):
    a, c = lab.phone("LABa"), lab.phone("LABc")
    dc = c.call("21")
    da = a.wait_incoming()
    time.sleep(0.3)
    da.reject(603)
    check(dc.wait_state("ended", 3) and dc.status >= 400, f"Anruf endet nicht ({dc.state}, {dc.status})")


@mit_postfach("21", "30")
def v7_gruppe(lab):
    gruppe = {"name": "Alle", "mitglieder": ["21", "22"]}
    ruf("PUT", "/api/anlage/gruppe/30", {**gruppe, "sekunden": 8})
    try:
        a, c, d = lab.phone("LABa"), lab.phone("LABc"), lab.phone("LABd")
        dd = d.call("30")
        da, dc = a.wait_incoming(), c.wait_incoming()
        check(da and dc, "nicht beide Mitglieder klingeln")
        time.sleep(0.3)
        da.reject(603)
        check(not dc.wait_state("ended", 5), "22 verstummt, weil 21 ablehnt")
        check(dc.wait_state("ended", 5), "22 klingelt nach der Klingelzeit weiter")
        im_postfach(dd)
        aufsprechen(dd)
        stand_wird("30", (1, 0))
        check(stand("21") == (0, 0), "Nachricht auch bei 21")
    finally:
        ruf("PUT", "/api/anlage/gruppe/30", {**gruppe, "sekunden": 20})


@mit_postfach("21")
def v8_gleich_aufgelegt(lab):
    """während der Ansage und gleich nach dem Ton: keine leere Nachricht"""
    c = lab.phone("LABc")
    dc = c.call("21")
    im_postfach(dc)
    time.sleep(1)
    dc.hangup()
    dc = c.call("21")
    im_postfach(dc)
    aufsprechen(dc, 0)
    time.sleep(2)
    check(stand("21") == (0, 0), f"Nachrichten {stand('21')}")


@mit_postfach("21", amt=True)
def v9_anruf_von_draussen(lab):
    falsch = []
    for _ in range(10):
        amt_ruft()
        warten(lambda: "!Up!" in amt_befehl("core show channels concise"), "nicht im Postfach", 5)
        falsch += [x for x in [amt_absender()] if x]
        amt_befehl("channel request hangup all")
        warten(lambda: amt_gespraeche() == 0, "das Amt hat das Gespräch noch", 5)
    check(not falsch, f"{len(falsch)} von 10 Antworten nennen den Anschluss: {falsch[:1]}")
    amt_ruft(app="Playback\r\nData: " + "&".join(["/tmp/ton"] * 7))        # 28 s, länger als die Ansage
    stand_warten = time.time() + 60
    while stand("21") == (0, 0) and time.time() < stand_warten:
        time.sleep(1)
    check(stand("21") == (1, 0), f"Nachrichten {stand('21')}")
    d = abfragen(lab.phone("LABa"), "*98")
    check(hoert_nachricht(d, TON_AMT), "Nachricht von draußen nicht zu hören")


@mit_postfach("21", "30", amt=True)
def v10_abfragen(lab):
    c, d = lab.phone("LABc"), lab.phone("LABd")
    for wer, nr in ((c, "21"), (d, "30")):
        if nr == "30":
            c.register(0)                          # sonst klingelt es dort
        x = wer.call(nr)
        im_postfach(x)
        aufsprechen(x)
        stand_wird(nr, (1, 0))
    c.register()
    a = lab.phone("LABa")
    x = abfragen(a, "*98")
    check(hoert_nachricht(x, TONES["LABc"]), "*98: Nachricht nicht zu hören")
    x.hangup()
    stand_wird("21", (0, 1))
    x = abfragen(c, "*9830", PIN["30"])
    check(hoert_nachricht(x, TONES["LABd"]), "*9830 mit PIN: Nachricht nicht zu hören")
    x.hangup()
    stand_wird("30", (0, 1))
    x = c.call("*9830")                            # nie ohne PIN
    check(x.wait_state("up", 5), f"*9830: {x.status}")
    for _ in range(3):
        time.sleep(3)
        check(x.state == "up", "vor dem dritten Versuch getrennt")
        x.dtmf("9999#")
    check(x.wait_state("ended", 10), "dreimal falsche PIN: nicht getrennt")
    for nr in ("*9822", "*9899", "*98x", "*98*"):
        x = c.call(nr)
        check(x.wait_state("ended", 5) and x.status >= 400, f"{nr}: {x.state}, Status {x.status}")
    x = c.call("*98")                              # 22 hat kein Postfach
    check(x.wait_state("ended", 5) and x.status >= 400, f"*98 ohne Postfach: {x.state}, Status {x.status}")
    for nr in ("*98", "*9821"):
        amt_ruft()
        da = a.wait_incoming()
        check(da, "LABa klingelt nicht")
        da.answer()
        echo(da)
        check(da.refer(nr) in (202, 403), "REFER")
        warten(lambda: amt_gespraeche() == 0, f"Anrufer von draußen bleibt an {nr}", 4)


@mit_postfach("21")
def v11_neustart(lab):
    """Nachrichten und am Telefon geänderte PIN überstehen den Neustart"""
    c = lab.phone("LABc")
    x = c.call("21")
    im_postfach(x)
    aufsprechen(x)
    stand_wird("21", (1, 0))
    a = lab.phone("LABa")
    x = a.call("*98")
    check(x.wait_state("up", 5), f"*98: {x.status}")
    for tasten in ("0", "5", "7777#", "7777#"):
        time.sleep(2)
        x.dtmf(tasten)
    time.sleep(3)
    x.hangup()
    neustart(lab, a, c)
    check(stand("21") == (1, 0), f"Nachrichten nach dem Neustart {stand('21')}")
    x = abfragen(c, "*9821", "7777")
    check(hoert_nachricht(x, TONES["LABc"]), "am Telefon geänderte PIN gilt nicht")
    x.hangup()
    postfach("21")                                 # neue PIN aus der Oberfläche gilt wieder
    x = c.call("*9821")
    for tasten in (PIN["21"] + "#", "2", "1", "1"):        # die Nachricht ist jetzt gehört: Ordner wechseln, Gehört, abspielen
        time.sleep(2.5)
        x.dtmf(tasten)
    check(hoert_nachricht(x, TONES["LABc"]), "PIN aus der Oberfläche gilt nicht")


@mit_postfach("21")
def v12_in_der_app(lab):
    c = lab.phone("LABc")
    for _ in range(2):
        x = c.call("21")
        im_postfach(x)
        aufsprechen(x)
        warten(lambda: not x.packets_recent(), "Postfach sendet weiter")
    stand_wird("21", (2, 0))
    nachrichten = ruf("GET", "/client/v1/voicemail?ext=21", schluessel=KEY)["messages"]
    neu, alt = nachrichten
    check(alt["caller"] == "22" and alt["caller_name"] == "Küche" and alt["duration"] >= 3, f"Nachricht {alt}")
    pfad = lambda m: f"/client/v1/voicemail/{m['box']}/{m['folder']}/{m['file']}"
    r = urllib.request.Request(f"{WEB}{pfad(alt)}/audio?ext=21", headers={"Authorization": f"Bearer {KEY}"})
    check(urllib.request.urlopen(r, timeout=5).read(4) == b"RIFF", "keine Aufnahme")
    ruf("DELETE", pfad(alt) + "?ext=21", schluessel=KEY)              # die andere rückt auf ihren Platz
    stand_wird("21", (1, 0))
    ruf("POST", pfad(neu), {"ext": "21", "heard": True}, schluessel=KEY)
    stand_wird("21", (0, 1))
    ruf("DELETE", pfad(neu) + "?ext=21", schluessel=KEY)              # mit dem alten Ordner aus der Liste
    stand_wird("21", (0, 0))


@mit_postfach("21")
def v13_anzeige(lab):
    """Nachrichtenanzeige am Tischtelefon: neue Nachricht, gelöscht, neu angemeldet, telrise war weg"""
    def zeigt(p, ja: str, zahl: str, sekunden: float = 8) -> None:
        warten(lambda: p.notifies, f"keine Anzeige ({ja}, {zahl})", sekunden)
        time.sleep(0.5)
        text = p.notifies[-1].body
        check(f"Messages-Waiting: {ja}" in text and f"Voice-Message: {zahl} " in text, f"{ja} {zahl} erwartet: {text!r}")
        p.notifies.clear()

    def nachricht() -> None:
        x = c.call("21")
        im_postfach(x, 8)
        aufsprechen(x)

    gig, c = lab.phone("LABgig"), lab.phone("LABc")
    zeigt(gig, "no", "0/0")
    nachricht()
    zeigt(gig, "yes", "1/0")
    check(gig.register() == 200, "Anmeldung")
    zeigt(gig, "yes", "1/0")
    m = ruf("GET", "/client/v1/voicemail?ext=21", schluessel=KEY)["messages"][0]
    ruf("DELETE", f"/client/v1/voicemail/{m['box']}/{m['folder']}/{m['file']}?ext=21", schluessel=KEY)
    zeigt(gig, "no", "0/0")
    print("WEBAUS", flush=True)
    time.sleep(3)
    try:
        nachricht()
    finally:
        print("WEBAN", flush=True)
        for _ in range(40):
            try:
                ruf("GET", "/api/anlage")
                break
            except (OSError, RuntimeError):
                time.sleep(1)
    zeigt(gig, "yes", "1/0", 20)
    postfach("21", eingeschaltet=False)
    zeigt(gig, "no", "0/0")


@mit_postfach("21")
def v15_telefon_und_app_zugleich(lab):
    """Löscht jemand anders, während am Telefon abgehört wird, verschwindet keine andere Nachricht: Asterisk merkt sich
    dort Plätze und nicht die Nachrichten. Deshalb immer nur einer."""
    a, b, c, d = (lab.phone(x) for x in ("LABa", "LABgig", "LABc", "LABd"))
    for n, p in enumerate((c, c, d), 1):
        x = p.call("21")
        im_postfach(x, 8)
        aufsprechen(x)
        stand_wird("21", (n, 0))
    liste = lambda: ruf("GET", "/client/v1/voicemail?ext=21", schluessel=KEY)["messages"]
    dritte, _, erste = liste()
    x = abfragen(a, "*98")
    check(hoert_nachricht(x, TONES["LABc"]), "erste Nachricht nicht zu hören")
    for taste in ("6", "7"):                       # die zweite: am Telefon zum Löschen vormerken
        x.dtmf(taste)
        time.sleep(3)
    weg = lambda: ruf("DELETE", f"/client/v1/voicemail/{erste['box']}/{erste['folder']}/{erste['file']}?ext=21", schluessel=KEY)
    try:
        weg()
        abgelehnt = ""
    except (OSError, RuntimeError) as e:
        abgelehnt = str(e)
    y = b.call("*98")                              # zweites Telefon: Ansage, dann Schluss
    zweites = y.wait_state("ended", 12)
    x.hangup()
    time.sleep(3)
    rest = [m["file"] for m in liste()]
    check(dritte["file"] in rest, f"die dritte Nachricht ist weg, niemand hat sie gelöscht; noch da: {len(rest)}")
    check(abgelehnt and erste["file"] in rest and len(rest) == 2, f"Löschen in der App: {abgelehnt!r}, noch da: {len(rest)}")
    check(zweites, "zweites Telefon kommt gleichzeitig ins Postfach")
    weg()
    check([m["file"] for m in liste()] == [dritte["file"]], "nach dem Auflegen geht das Löschen nicht")


@mit_postfach("21")
def v14_nach_dem_gespraech(lab):
    """Angenommene Gespräche enden nie im Postfach, auch nicht nach dem Übernehmen"""
    a, b, c = lab.phone("LABa"), lab.phone("LABb"), lab.phone("LABc")
    dc, da = connect(c, a)
    da.hangup()
    check(dc.wait_state("ended", 3), "Anrufer landet nach dem Gespräch im Postfach")
    for holen in (lambda da: b.call("22", replaces(da, "rfc")), lambda da: b.call("*8")):
        while b.incoming.qsize():
            b.incoming.get()
        dc, da = connect(c, a)
        halten(da)
        db = holen(da)
        uebernommen(db, da, dc)
        db.hangup()
        check(dc.wait_state("ended", 3), "Anrufer landet nach dem Übernehmen im Postfach")
    # weitergegeben: zählt wie ein neuer Anruf
    d = lab.phone("LABd")
    dc, dd = connect(c, d)
    hoeren_sich(dc, dd)
    while a.incoming.qsize():
        a.incoming.get()
    check(dd.refer("21") == 202, "REFER abgelehnt")
    da = a.wait_incoming()
    check(da, "21 klingelt nach dem Weitergeben nicht")
    time.sleep(0.3)
    da.reject(603)
    time.sleep(2)
    check(dc.state == "up" and dc.packets_recent(), f"weitergegebener Anrufer nicht im Postfach ({dc.state})")


@amtslauf
def a13_ansage_vor_dem_annehmen(lab):
    a = lab.phone("LABa")
    d = a.call(ANSAGE)
    got = d.hears(5)
    check(got == {TON_AMT}, f"Ansage nicht zu hören: {sorted(got)}")
    check(d.state == "ringing", f"gilt als {d.state}")
    check(d.wait_state("ended", 8) and d.status == 486, f"danach {d.state}, Status {d.status}")


@amtslauf
def a14_angerufener_bleibt_intern(lab):
    """Name und Nummer des Anschlusses gehen nicht nach draußen. Ob Asterisk sie mitschickte, war Zufall: viele Anrufe"""
    c = lab.phone("LABa")
    falsch = []
    for _ in range(25):
        amt_ruft()
        d = c.wait_incoming()
        d.answer()
        warten(lambda: "|Up|" in amt_befehl("core show channels concise").replace("!", "|"), "Amt nicht verbunden", 5)
        falsch += [x for x in [amt_absender()] if x]
        d.hangup()
        warten(lambda: amt_gespraeche() == 0, "das Amt hat das Gespräch noch", 5)
    check(not falsch, f"{len(falsch)} von 25 Antworten nennen den Anschluss: {falsch[:1]}")


@amtslauf
def a15_nummern_ohne_plus(lab):
    """49… statt +49…: hinaus nach Einstellung, herein immer, wenn es eine eigene Rufnummer ist"""
    a, b = lab.phone("LABa"), lab.phone("LABb")
    try:
        leitung(1, format="ohneplus")
        for nummer, erwartet in (("004930123456", "4930123456"), (ECHO, "493027999"), ("116117", "116117")):
            d = waehlen(a, nummer)
            g = gesehen()[-1]
            check(g[0] == erwartet, f"{nummer}: das Amt sieht {g[0]}")
            check(g[1] == "konto1" and f"sip:{NR1[1:]}@" in g[2], f"Absender: {g}")
            d.hangup()
        for schreibweise in ("ohneplus", "e164", "national"):
            leitung(1, format=schreibweise)
            warten(lambda: amt_gespraeche() == 0, "beim Amt läuft noch ein Gespräch", 5)
            amt_ruft(NR1[1:], von="491701234567")
            ra, rb = a.wait_incoming(), b.wait_incoming()
            check(ra and rb, f"{schreibweise}: Anruf an {NR1[1:]} klingelt nicht")
            check("sip:+491701234567@" in ra.invite.header("from"), f"{schreibweise}: Anrufer {ra.invite.header('from')}")
            ra.hangup()
            rb.hangup()
        warten(lambda: amt_gespraeche() == 0, "beim Amt läuft noch ein Gespräch", 5)
        amt_ruft(NR1, von="999000")                # mit + gerufen: der Anrufer ist eine Ortsnummer
        ra, rb = a.wait_incoming(), b.wait_incoming()
        check(ra and rb and "sip:+493027999000@" in ra.invite.header("from"), f"Ortsnummer: {ra and ra.invite.header('from')}")
        ra.hangup()
        rb.hangup()
    finally:
        leitung(1, format="e164")


def line_kuerzel(aor: str) -> str:
    """line-Wert aus „pjsip show aor <name>“ (Feld contact, ungekürzt; „pjsip show contacts“ kürzt die Spalte, der Wert
    dort passt zu keiner Registrierung)"""
    m = re.search(r"\bcontact\s*:\s*sip:\S*?;line=([A-Za-z0-9]+)", aor)
    return m[1] if m else ""


def leitungskanal(lid: int) -> str:
    """Kanal der Leitung lid in Asterisk (PJSIP/leitung-<lid>-…) oder """""
    return next((z.removeprefix("Output: ").split("!")[0] for z in anlage_befehl("core show channels concise").splitlines()
                 if z.removeprefix("Output: ").startswith(f"PJSIP/leitung-{lid}-")), "")


def line_im_to(p: Phone, nummer: str, an: str, lid: int, ziel: Phone, text: str) -> None:
    """p ruft nummer (R-URI ohne line), im To das Kürzel der Leitung lid: Kamailio lehnt mit 403 ab, Asterisk sieht den
    Anruf nicht. Sonst erkennt Asterisk die Leitung am To und der Anruf läuft im Kontext von-leitung-<lid> zu ziel
    (dessen Anschluss die Rufnummer gehört); der Kanal hieße dann PJSIP/leitung-<lid>-…, solange ziel klingelt."""
    d = p.call(nummer, an=an)
    r = ziel.wait_incoming(4)
    kanal = leitungskanal(lid)
    leitung = ami("Getvar", Channel=kanal, Variable="LEITUNG").get("Value", "") if kanal else ""
    if r:
        r.reject(486, "Besetzt")
    check(not kanal, f"{text}: Kanal {kanal} (LEITUNG={leitung!r}): Gerät im Kontext von-leitung-{lid}")
    check(not r, f"{text}: {ziel.device} klingelt")
    check(d.wait_state("ended", 8), f"{text}: nicht abgelehnt ({d.state})")
    check(d.status == 403, f"{text}: Status {d.status} statt 403 ({d.antwort})")


@amtslauf
def a16_line_im_to(lab):
    """Gerät (LABc) ruft die eigene Rufnummer NR1 mit dem line-Kürzel der Leitung 1 nur im To (R-URI ohne): 403 von
    Kamailio, kein Kanal der Leitung (sonst Anruf „von draußen“ mit frei gewählter Nummer). Auch Groß- und
    %-Schreibweise. Folgeanfrage mit erfundenem To-Tag: Asterisk kennt den Dialog nicht, kein Kanal der Leitung."""
    a, c = lab.phone("LABa"), lab.phone("LABc")
    warten(lambda: line_kuerzel(amt_befehl("pjsip show aor konto1")), "Amt kennt kein line-Kürzel von konto1", 30)
    k = line_kuerzel(amt_befehl("pjsip show aor konto1"))
    asterisk = os.environ["ASTERISK"]
    for param in ("line", "LINE", "%6cine"):
        line_im_to(c, NR1, f"sip:{NR1}@{asterisk}:5080;{param}={k}", 1, a, f"To mit ;{param}=")
    f = Dialog(c, f"line-dialog-{time.time_ns()}")
    f.remote_tag, f.target = "erfunden", f"sip:{NR1}@{asterisk}:5080"
    f.local_uri, f.remote_uri = f"<sip:22@{DOMAIN}>", f"<sip:{NR1}@{asterisk}:5080;line={k}>"
    f.routes = [f"<sip:{HOST_IP}:5062;lr>"]
    r = c.in_dialog(f, "INVITE", body=f.sdp())
    klingelt = a.wait_incoming(3)
    kanal = leitungskanal(1)
    if klingelt:
        klingelt.reject(486, "Besetzt")
    f._set("ended")
    check(not kanal and not klingelt and not r.start.startswith("SIP/2.0 2"),
          f"Folgeanfrage mit erfundenem To-Tag: {r.start}, Kanal {kanal!r}, LABa klingelt: {bool(klingelt)}")
    check(gesehen() == [], f"beim Amt angekommen: {gesehen()}")
    # Zweiter To-Kopf mit dem Kürzel (der erste ohne): Kamailio verwirft die Anfrage schon beim Parsen („duplicate To
    # header field“, keine Antwort, das Telefon meldet nach Zeitablauf 408); sie darf nie bei Asterisk ankommen
    d = c.call(NR1, extra=(f"To: <sip:{NR1}@{asterisk}:5080;line={k}>",))
    klingelt = a.wait_incoming(4)
    kanal = leitungskanal(1)
    if klingelt:
        klingelt.reject(486, "Besetzt")
    d.wait_state("ended", 10)
    check(not klingelt and not kanal and not 200 <= d.status < 300,
          f"zwei To-Köpfe: Status {d.status}, LABa klingelt: {bool(klingelt)}, Kanal {kanal!r}")
    return f"ok, Folgeanfrage: {r.start}"


def ruf_abgebrochen(ziel: Phone, lid: int, auflegen, text: str, log: bool = True) -> None:
    """Anrufer über die Leitung lid legt vor dem Annehmen auf: ziel hört binnen 3 s auf zu klingeln, Asterisk hält keinen
    Kanal der Leitung mehr (kein Postfach, kein Weiterklingeln), Kamailio lehnt das CANCEL nicht ab (log: Protokoll der
    Zentrale lesen, nur mit Standort)"""
    vorher = len(zentrale_log("Parameter line im To")) if log else 0
    r = ziel.wait_incoming(10)
    check(r, f"{text}: {ziel.device} klingelt nicht")
    check(leitungskanal(lid), f"{text}: kein Kanal der Leitung {lid}")
    time.sleep(1)
    auflegen()
    ende = r.wait_state("ended", 3)
    if not ende:
        r.reject(486, "Besetzt")
    time.sleep(2)
    kanal = leitungskanal(lid)
    neu = zentrale_log("Parameter line im To")[vorher:] if log else []
    check(ende and not kanal and not neu,
          f"{text}: {ziel.device} {'aufgehört' if ende else 'klingelt weiter'}, Kanal {kanal!r}, Kamailio: {neu}")


@amtslauf
def a17_amt_legt_auf(lab):
    """Amt ruft NR1 und legt vor dem Annehmen auf (Leitung ohne Standort, CANCEL direkt an Asterisk)"""
    a = lab.phone("LABa")
    amt_ruft(NR1)
    ruf_abgebrochen(a, 1, lambda: amt_befehl("channel request hangup all"), "Amt legt auf", log=False)


# ---------- Ansagemenüs (Rufnummer NR1 → Menü 200) ----------

def menue_anlegen(**w) -> int:
    """Menü über die Schnittstelle anlegen wie im Tab Anlage, Ergebnis: seine ID"""
    r = ruf("PUT", "/api/anlage/menue/neu", {
        "name": "Hauptmenü", "number": "200", "timeout": 5, "repeats": 2, "direct": False, "keys": {},
        "on_timeout": None, "on_invalid": None,
        "tts": {"text": "Willkommen. Für Thomas die 1.", "voice": "de_DE-thorsten-medium", "speed": 1.0}, **w})
    check(not r.get("ansage_fehler"), f"Ansage: {r.get('ansage_fehler')}")
    return r["id"]


def menues_weg() -> None:
    """NR1 wieder auf 21, alle Menüs löschen (Hauptmenü zuerst, es zeigt auf das Untermenü)"""
    ruf("PUT", f"/api/anlage/rufnummer/{NR1}", {"leitung": 1, "ziel": "21"})
    for m in sorted(ruf("GET", "/api/anlage")["menues"], key=lambda m: m["number"]):
        ruf("DELETE", f"/api/anlage/menue/{m['id']}")


def mit_menue(direct: bool = False, tasten: str = "123", sprache: bool = False, namen: bool = False,
              stichworte: dict | None = None, keys: dict | None = None):
    """Ablauf mit Leitungen, Postfach 21, Untermenü 201 (1 → Gruppe 30) und Menü 200 an NR1:
    1 → Anschluss 21, 2 → Postfach 21, 3 → Untermenü (oder keys). sprache/namen/stichworte (Taste → Liste):
    Spracherkennung im Menü 200. Danach ist alles wieder weg."""
    def huelle(f):
        def lauf(lab):
            leitungen_anlegen()
            menues_weg()
            leeren("21")
            postfach("21")
            try:
                unter = menue_anlegen(name="Untermenü", number="201", keys={"1": {"action": "dial", "target": "30"}})
                alle = {"1": {"action": "dial", "target": "21"}, "2": {"action": "voicemail", "target": "21"},
                        "3": {"action": "ivr", "target": str(unter)}}
                k = keys or {k: dict(v) for k, v in alle.items() if k in tasten}
                for taste, worte in (stichworte or {}).items():
                    k[taste]["stichworte"] = worte
                menue_anlegen(direct=direct, keys=k, sprache=sprache, namen=namen)
                ruf("PUT", f"/api/anlage/rufnummer/{NR1}", {"leitung": 1, "ziel": "200"})
                return f(lab)
            finally:
                menues_weg()
                postfach("21", eingeschaltet=False)
                leeren("21")
        lauf.__name__ = f.__name__
        return scenario(lauf)
    return huelle


def amt_tippt(tasten: str, nummer: str = NR1, danach: str = "echo") -> None:
    """Amt ruft an, wartet nach dem Annehmen 2 s, tippt (RFC 4733, w = 0,5 s Pause) und bleibt dran:
    danach="echo" schickt den Ton zurück, "ton" spricht 28 s lang (Nachricht im Postfach)"""
    amt(f"Action: Originate\r\nChannel: PJSIP/{nummer}@konto1\r\nContext: tippen\r\nExten: s\r\nPriority: 1\r\n"
        f"Async: true\r\nTimeout: 20000\r\nCallerID: <+491701234567>\r\nVariable: TASTEN={tasten}\r\n"
        f"Variable: DANACH={danach}")


def niemand_klingelt(*geraete: Phone, sekunden: float = 0.1) -> None:
    for p in geraete:
        check(p.wait_incoming(sekunden) is None, f"{p.device} klingelt")
        sekunden = 0.1


def amt_legt_auf() -> None:
    amt_befehl("channel request hangup all")
    warten(lambda: amt_gespraeche() == 0, "das Amt hat das Gespräch noch", 5)


@mit_menue()
def m1_taste_anschluss(lab):
    a, b, c = lab.phone("LABa"), lab.phone("LABb"), lab.phone("LABc")
    amt_tippt("1")
    ra, rb = a.wait_incoming(15), b.wait_incoming(2)
    check(ra and rb, "nicht beide Geräte der 21 klingeln")
    niemand_klingelt(c)
    ra.answer()
    check(rb.wait_state("ended", 2), "LABb klingelt nach dem Annehmen weiter")
    echo(ra, "nach Taste 1: ")
    ra.hangup()
    warten(lambda: amt_gespraeche() == 0, "das Amt hat das Gespräch noch", 5)
    check(len(gesehen()) == 0, f"beim Amt kam ein Anruf an: {gesehen()}")


@mit_menue()
def m2_taste_postfach(lab):
    a, b, c = lab.phone("LABa"), lab.phone("LABb"), lab.phone("LABc")
    amt_tippt("2", danach="ton")
    ende = time.time() + 60
    while stand("21") == (0, 0) and time.time() < ende:
        niemand_klingelt(a, b, c, sekunden=1)
    check(stand("21") == (1, 0), f"Nachrichten {stand('21')}")
    niemand_klingelt(a, b, c)


@mit_menue()
def m3_untermenue(lab):
    a, b, c, d = (lab.phone(x) for x in ("LABa", "LABb", "LABc", "LABd"))
    amt_tippt("3wwww1")                            # 2 s Pause: das Untermenü beginnt
    ra, rc = a.wait_incoming(15), c.wait_incoming(2)
    check(ra and rc, "Gruppe 30 klingelt nicht")
    niemand_klingelt(d)
    rc.answer()
    check(ra.wait_state("ended", 2), "21 klingelt nach dem Annehmen weiter")
    echo(rc, "nach 3, 1: ")
    rc.hangup()
    warten(lambda: amt_gespraeche() == 0, "das Amt hat das Gespräch noch", 5)


@mit_menue()
def m4_keine_eingabe(lab):
    a, b, c = lab.phone("LABa"), lab.phone("LABb"), lab.phone("LABc")
    amt_tippt("")
    warten(lambda: amt_gespraeche() == 1, "das Amt ruft nicht an", 5)
    start = time.time()
    while amt_gespraeche() and time.time() < start + 40:
        niemand_klingelt(a, b, c, sekunden=0.5)
    dauer = time.time() - start
    check(amt_gespraeche() == 0, "Asterisk legt nicht auf")
    # 0,5 s + 2 × (6 s Ansage + 5 s Wartezeit) und „Auf Wiederhören“
    check(20 < dauer < 29, f"aufgelegt nach {dauer:.1f} s")
    check(len(gesehen()) == 0, f"beim Amt kam ein Anruf an: {gesehen()}")
    return f"ok, aufgelegt nach {dauer:.0f} s"


@mit_menue(direct=True)
def m5_durchwahl(lab):
    a, b, c, d = (lab.phone(x) for x in ("LABa", "LABb", "LABc", "LABd"))
    amt_tippt("22")                                # 2 ist eine Taste und Anfang von 21, 22, 23
    rc = c.wait_incoming(15)
    check(rc, "22 klingelt nicht")
    niemand_klingelt(a, b, d)
    rc.answer()
    echo(rc, "Durchwahl 22: ")
    rc.hangup()
    warten(lambda: amt_gespraeche() == 0, "das Amt hat das Gespräch noch", 5)
    amt_tippt("2", danach="ton")                   # nach 2 s gilt die Taste
    ende = time.time() + 60
    while stand("21") == (0, 0) and time.time() < ende:
        niemand_klingelt(a, b, c, d, sekunden=1)
    check(stand("21") == (1, 0), f"Taste 2: Nachrichten {stand('21')}")


@mit_menue(direct=True, tasten="23")
def m6_ungueltig(lab):
    """Notruf, Postfach, nach draußen, unbekannte Nummer: nichts davon aus dem Menü, das Amt sieht keinen Anruf.
    Ohne Taste 1: sonst wäre 110 die Taste 1 (Anschluss 21)."""
    a, b, c, d = (lab.phone(x) for x in ("LABa", "LABb", "LABc", "LABd"))
    amt_legt_auf()           # M5 endet, während das Amt noch ins Postfach spricht: sonst zählte dieses Gespräch mit
    warten(lambda: amt_gespraeche() == 0, "das Amt hat noch ein Gespräch aus dem vorigen Ablauf", 5)
    for tasten in ("110", "*98", "00491701234567", "99"):
        amt_tippt(tasten)
        warten(lambda: amt_gespraeche() == 1, f"{tasten}: das Amt ruft nicht an", 5)
        start = time.time()
        while amt_gespraeche() and time.time() < start + 40:
            check(amt_gespraeche() <= 1, f"{tasten}: zweiter Kanal am Amt")   # 0: gerade aufgelegt
            niemand_klingelt(a, b, c, d, sekunden=0.3)
        check(amt_gespraeche() == 0, f"{tasten}: Anruf endet nicht")
        check(len(gesehen()) == 0, f"{tasten}: beim Amt kam ein Anruf an: {gesehen()}")
        check(stand("21") == (0, 0), f"{tasten}: Nachricht im Postfach")


@mit_menue()
def m7_intern(lab):
    a, b = lab.phone("LABa"), lab.phone("LABb")
    da = waehlen(a, "200")
    time.sleep(2)
    da.dtmf("1")
    db = b.wait_incoming(10)
    check(db, "LABb klingelt nicht")
    niemand_klingelt(a)
    db.answer()
    check(da.wait_state("up"), "nicht verbunden")
    hoeren_sich(da, db, "nach Taste 1: ")


# ---------- Spracherkennung: Probelauf im Amt (amt/extensions.conf [sprachprobe], Dienst sprache) ----------

def sprachprobe(n: int, was: str, kontext: str = "sprachprobe-sprecher") -> tuple[str, int, str, int]:
    """Amt hört mit SpeechBackground zu und spielt 6 s Ansage, die Gegenseite spricht nach 1 s das Wort aus
    tests/anlage/worte (kontext sprachprobe-tasten: tippt). Ergebnis: (Text, Bewertung, Grammatik, ms bis
    SpeechBackground endet); ohne Ergebnis Text "-" und Bewertung -1"""
    amt(f"Action: Originate\r\nChannel: Local/{was}@{kontext}\r\nContext: sprachprobe\r\nExten: s\r\nPriority: 1\r\n"
        f"Async: true\r\nTimeout: 10000\r\nVariable: PROBE={n}")
    ende = time.time() + 25
    while time.time() < ende:
        if m := re.search(r"^(?:Output: )?Value: (.*?)\s*$", amt_befehl(f"database get probe {n}"), re.M):
            check(m[1] != "fehler", f"{was}: SpeechCreate scheitert (Dienst nicht erreichbar?)")
            text, punkte, grammatik, dauer = m[1].split("|")
            return text, int(punkte) if punkte != "-" else -1, grammatik, int(float(dauer))
        time.sleep(0.3)
    raise Fehler(f"{was}: kein Ergebnis der Probe")


def probe_setzen(nummern) -> list[int]:
    """ms für Set(SPEECH_ENGINE(ziele)) in den Proben (AstDB probeset/<n>)"""
    out = []
    for n in nummern:
        m = re.search(r"^(?:Output: )?Value: (\d+)\s*$", amt_befehl(f"database get probeset {n}"), re.M)
        check(m, f"Probe {n}: keine Zeit für Set(ziele)")
        out.append(int(m[1]))
    return out


def sprache_http(pfad: str) -> dict:
    import json
    with urllib.request.urlopen(f"http://{os.environ['SPRACHE']}{pfad}", timeout=5) as r:
        return json.loads(r.read())


SICHER = 700                    # wie menue.SICHER (Aufgabe 2)


@scenario
def m8_sprachprobe(lab):
    """Probe für die Spracherkennung: 10 Wörter sicher richtig, Ansage bricht ab, ähnliche Wörter unsicher,
    unbekanntes Wort ohne Treffer, Wortende ohne Stille, Tasten, HTTP"""
    check(sprache_http("/") == {"ok": True}, "Dienst antwortet nicht auf GET /")
    unbekannt = sprache_http("/woerter?w=thomas,k%C3%BCche,kueche,tomas")["unbekannt"]
    check(unbekannt == ["kueche", "tomas"], f"/woerter: {unbekannt}")
    amt_befehl("database deltree probe")
    soll = {"thomas": "21", "kueche": "22", "verkauf": "2", "tobias": "23"}
    worte = ["thomas", "kueche", "verkauf", "tobias", "verkauf", "kueche", "kueche", "thomas", "tobias", "thomas"]
    befund = []
    for n, wort in enumerate(worte, 1):
        text, punkte, grammatik, dauer = sprachprobe(n, wort)
        check((text, grammatik) == (soll[wort], "sprache"), f"{wort}: {text} ({grammatik}) statt {soll[wort]}")
        check(punkte >= SICHER, f"{wort}: Bewertung {punkte} unter {SICHER}")
        check(dauer < 5000, f"{wort}: Ansage läuft weiter, Ergebnis nach {dauer} ms")
        befund.append(f"{wort}={text}/{punkte}/{dauer}ms")
    # ähnlich klingend: "Tobi" (Ziel tobias), "Doris" (Grammatik macht thomas daraus): höchstens unsicher
    for n, wort in ((11, "tobi"), (12, "doris")):
        text, punkte, _, dauer = sprachprobe(n, wort)
        check(punkte < SICHER, f"{wort}: als {text} mit {punkte} sicher erkannt")
        befund.append(f"{wort}={text}/{punkte}/{dauer}ms")
    text, punkte, _, dauer = sprachprobe(13, "tomas")   # klingt wie Thomas
    befund.append(f"tomas={text}/{punkte}/{dauer}ms")
    text, _, _, dauer = sprachprobe(14, "bananenbrot")      # kein Wort der Liste: Ergebnis ohne Text (ungültig)
    check(text == "" and dauer < 8000, f"bananenbrot erkannt als {text!r} nach {dauer} ms")
    befund.append(f"bananenbrot=''/{dauer}ms")
    text, punkte, _, dauer = sprachprobe(15, "thomas", "sprachprobe-ohne-stille")
    check(text == "21" and dauer < 5000, f"ohne Stille nach dem Wort: {text} nach {dauer} ms")
    befund.append(f"thomas ohne Stille={text}/{punkte}/{dauer}ms")
    for n, tasten in ((16, "2"), (17, "21")):
        text, punkte, grammatik, dauer = sprachprobe(n, tasten, "sprachprobe-tasten")
        check((text, grammatik) == (tasten, "dtmf"), f"Tasten {tasten}: {text} ({grammatik})")
        befund.append(f"Taste {tasten}={text}/{grammatik}/{punkte}/{dauer}ms")
    setzen = probe_setzen(range(1, 18))
    check(max(setzen) < 1000, f"Set(SPEECH_ENGINE(ziele)) braucht {max(setzen)} ms (Asterisk wartet höchstens 1 s)")
    return "ok, " + ", ".join(befund) + f", Set(ziele) {min(setzen)}–{max(setzen)} ms"


# ---------- Spracherkennung im Ansagemenü (Menü 200 an NR1, Dienst sprache) ----------

ANSAGE_S = 6.0                    # s Stille statt Ansage (MENUE_SPRACHE_ERSATZ in docker-compose.test.yml)
RUF = [0]


def amt_sagt(wort, nummer: str = NR1, tasten: str = "", pause: float = 1, danach: str = "echo",
             vortasten: str = "", stille: bool = True) -> int:
    """Amt ruft an, tippt pause s nach dem Annehmen vortasten, spricht die Wörter aus tests/anlage/worte (mit stille je
    danach 3 s Stille), dann tippt es tasten. danach: echo, ton, still (siehe amt/extensions.conf [tippen]).
    Ergebnis: Nummer des Rufs für angenommen()"""
    worte = [wort] if isinstance(wort, str) else list(wort)
    pause_nach = "&/tmp/stille" if stille else ""
    RUF[0] += 1
    amt_befehl(f"database del tippen {RUF[0]}")
    amt(f"Action: Originate\r\nChannel: PJSIP/{nummer}@konto1\r\nContext: tippen\r\nExten: s\r\nPriority: 1\r\n"
        f"Async: true\r\nTimeout: 20000\r\nCallerID: <+491701234567>\r\n"
        f"Variable: WORTE={'&'.join(f'/worte/{w}{pause_nach}' for w in worte)}\r\nVariable: TASTEN={tasten}\r\n"
        f"Variable: VORTASTEN={vortasten}\r\n"
        f"Variable: PAUSE={pause}\r\nVariable: DANACH={danach}\r\nVariable: RUF={RUF[0]}")
    return RUF[0]


def angenommen(ruf: int) -> float:
    """Zeitpunkt, zu dem die Anlage den Ruf des Amts angenommen hat (Uhr des Amts = Uhr des Testrechners)"""
    ende = time.time() + 20
    while not (m := re.search(r"^(?:Output: )?Value: (\d+)\s*$", amt_befehl(f"database get tippen {ruf}"), re.M)):
        check(time.time() < ende, f"Ruf {ruf}: die Anlage nimmt nicht an")
        time.sleep(0.1)
    return int(m[1]) / 1000


def anlage_befehl(b: str) -> str:
    with socket.create_connection((os.environ["ASTERISK"], 5038), 5) as s:
        s.sendall((f"Action: Login\r\nUsername: telrise\r\nSecret: {os.environ['AMT_KENNWORT']}\r\nEvents: off\r\n\r\n"
                   f"Action: Command\r\nCommand: {b}\r\n\r\nAction: Logoff\r\n\r\n").encode())
        out = b""
        while data := s.recv(65536):
            out += data
    return out.decode("utf-8", "replace")


def menue_kanal() -> list[str]:
    """Kanal des Anrufs vom Amt in der Anlage: [Kanal, Kontext, Extension, Priorität, Zustand, App, Daten] oder []"""
    for z in anlage_befehl("core show channels concise").splitlines():
        z = z.removeprefix("Output: ")
        if z.startswith("PJSIP/leitung-"):
            return z.split("!")[:7]
    return []


def ivr_try() -> int:
    """IVR_TRY des Menü-Anrufs (wie oft keine/falsche Eingabe), -1 ohne Anruf"""
    k = menue_kanal()
    if not k:
        return -1
    v = ami("Getvar", Channel=k[0], Variable="IVR_TRY").get("Value", "")
    return int(v) if v.isdigit() else 0


def sprache_steuern(befehl: str, an: bool) -> None:
    """Dienst sprache über los.sh stoppen/starten (SPRACHEAUS, SPRACHEKILL, SPRACHEAN), warten bis es wirkt"""
    print(befehl, flush=True)

    def erreichbar() -> bool:
        try:
            return sprache_http("/") == {"ok": True}
        except OSError:
            return False
    warten(lambda: erreichbar() == an, f"{befehl}: Dienst {'nicht da' if an else 'noch da'}", 60)


def klingelt(ruf: int, *geraete: Phone, sekunden: float = 20) -> tuple[list, float]:
    """Alle geraete klingeln; Ergebnis: (Anrufe, s vom Annehmen beim Amt bis zum ersten Klingeln)"""
    t0 = angenommen(ruf)
    erster = geraete[0].wait_incoming(sekunden)
    t = time.time() - t0
    check(erster, f"{geraete[0].device} klingelt nicht")
    return [erster] + [p.wait_incoming(2) for p in geraete[1:]], t


def gespraech_mit(d, text: str) -> None:
    d.answer()
    echo(d, text)
    d.hangup()
    warten(lambda: amt_gespraeche() == 0, "das Amt hat das Gespräch noch", 5)
    check(len(gesehen()) == 0, f"beim Amt kam ein Anruf an: {gesehen()}")


@mit_menue(sprache=True, stichworte={"3": ["Verkauf"]})
def m9_stichwort(lab):
    """„Verkauf“ (Stichwort der Taste 3) führt ins Untermenü, dort Taste 1 → Gruppe 30"""
    a, b, c, d = (lab.phone(x) for x in ("LABa", "LABb", "LABc", "LABd"))
    anruf = amt_sagt("verkauf", tasten="1")         # Taste nach Wort und 3 s Stille: schon im Untermenü
    (ra, rc), t = klingelt(anruf, a, c)
    check(rc, "Gruppe 30 klingelt nicht bei LABc")
    niemand_klingelt(d)
    rc.answer()
    check(ra.wait_state("ended", 2), "21 klingelt nach dem Annehmen weiter")
    echo(rc, "nach Verkauf, 1: ")
    rc.hangup()
    warten(lambda: amt_gespraeche() == 0, "das Amt hat das Gespräch noch", 5)
    check(len(gesehen()) == 0, f"beim Amt kam ein Anruf an: {gesehen()}")
    return f"ok, Gruppe klingelt {t:.1f} s nach dem Annehmen"


@mit_menue(sprache=True, namen=True)
def m10_name(lab):
    """„Thomas“ (Name des Anschlusses 21) während der Ansage: 21 klingelt, bevor die Ansage zu Ende wäre"""
    a, b, c, d = (lab.phone(x) for x in ("LABa", "LABb", "LABc", "LABd"))
    anruf = amt_sagt("thomas")
    h = hoeren_ende(anruf)
    # Ansage beginnt 0,5 s nach dem Annehmen; ohne Abbruch endete SpeechBackground frühestens mit ihr
    check(h < ANSAGE_S, f"Erkennung erst {h:.1f} s nach dem Annehmen fertig (Ansage {ANSAGE_S:.0f} s)")
    (ra, rb), t = klingelt(anruf, a, b)
    check(rb, "LABb (auch 21) klingelt nicht")
    niemand_klingelt(c, d)
    gespraech_mit(ra, "nach Thomas: ")
    return (f"ok, Ansage nach {h:.1f} s abgebrochen (Wort ab 1 s, Ansage {ANSAGE_S:.0f} s), 21 klingelt nach {t:.1f} s "
            "(Satz 1 s und „transfer“)")


def hoeren_ende(ruf: int) -> float:
    """s vom Annehmen beim Amt, bis der Kanal SpeechBackground verlässt. Ohne Eingabe beginnt das Menü schneller
    von vorn, als die Abfrage nachsieht: dann zählt das Hochzählen von IVR_TRY"""
    t0 = angenommen(ruf)
    warten(lambda: (k := menue_kanal()) and k[5] == "SpeechBackground", "SpeechBackground läuft nicht", 5)
    vorher = ivr_try()
    warten(lambda: not ((k := menue_kanal()) and k[5] == "SpeechBackground") or ivr_try() != vorher,
           "SpeechBackground endet nicht", 20)
    return time.time() - t0


def kanal_var(name: str) -> str:
    k = menue_kanal()
    return ami("Getvar", Channel=k[0], Variable=name).get("Value", "") if k else ""


def ungueltig_gehoert(sekunden: float) -> float:
    """Wartet, bis die Anlage „ungültig“ spielt (Playback des Satzes menue-<id>-u, ohne ihn die Asterisk-Ansage invalid);
    Ergebnis: s bis dahin"""
    start = time.time()
    while time.time() < start + sekunden:
        k = menue_kanal()
        if k and k[5] == "Playback" and ("invalid" in k[6] or re.search(r"/menue-\d+-u$", k[6])):
            return time.time() - start
        time.sleep(0.1)
    raise Fehler(f"kein „ungültig“ binnen {sekunden:.0f} s (Kanal {menue_kanal()})")


@mit_menue(sprache=True, namen=True)
def m11_unbekanntes_wort(lab):
    """„Bananenbrot“: ungültig, Menü wiederholt, keiner klingelt, nichts nach draußen"""
    a, b, c, d = (lab.phone(x) for x in ("LABa", "LABb", "LABc", "LABd"))
    anruf = amt_sagt("bananenbrot", danach="still")
    t0 = angenommen(anruf)
    ungueltig_gehoert(10)
    t = time.time() - t0
    check(t < ANSAGE_S + 0.5, f"„ungültig“ erst nach {t:.1f} s: Ansage nicht abgebrochen")
    # „invalid“ dauert 5,6 s
    warten(lambda: (k := menue_kanal()) and k[5] == "SpeechBackground", "Menü wird nicht wiederholt", 10)
    while amt_gespraeche() and time.time() < t0 + 40:
        niemand_klingelt(a, b, c, d, sekunden=0.5)
    check(amt_gespraeche() == 0, "Asterisk legt nicht auf")
    check(len(gesehen()) == 0, f"beim Amt kam ein Anruf an: {gesehen()}")
    return f"ok, ungültig {t:.1f} s nach dem Annehmen, aufgelegt nach {time.time() - t0:.0f} s"


@mit_menue(sprache=True, namen=True)
def m12_nachfrage(lab):
    """„Doris“ klingt nach Thomas (Bewertung unter SICHER): Nachfrage „Thomas, richtig?“, „ja“ bzw. Taste 1 → 21;
    „nein“ → ungültig"""
    a, b, c, d = (lab.phone(x) for x in ("LABa", "LABb", "LABc", "LABd"))
    befund = []
    for antwort, tasten in ((["doris", "ja"], ""), (["doris"], "1")):
        anruf = amt_sagt(antwort, tasten=tasten)
        (ra, rb), t = klingelt(anruf, a, b)
        niemand_klingelt(c, d)
        frage = kanal_var("IVR_FRAGE")
        check(frage.endswith("-f-n21"), f"{antwort} {tasten}: ohne Nachfrage durchgestellt (IVR_FRAGE {frage!r})")
        gespraech_mit(ra, f"nach {antwort} {tasten}: ")
        befund.append(f"{'+'.join(antwort)}{'+' + tasten if tasten else ''} {t:.1f} s")
    anruf = amt_sagt(["doris", "nein"], danach="still")
    t0 = angenommen(anruf)
    ungueltig_gehoert(15)
    befund.append(f"doris+nein ungültig {time.time() - t0:.1f} s")
    niemand_klingelt(a, b, c, d)
    amt_legt_auf()
    check(len(gesehen()) == 0, f"beim Amt kam ein Anruf an: {gesehen()}")
    return "ok, " + ", ".join(befund)


@mit_menue(direct=True, sprache=True, namen=True)
def m13_tasten_mit_erkennung(lab):
    """Durchwahl 21 und 22# per Taste in einem Menü mit Erkennung"""
    a, b, c, d = (lab.phone(x) for x in ("LABa", "LABb", "LABc", "LABd"))
    befund = []
    for tasten, p, andere in (("21", a, (c, d)), ("22#", c, (a, d))):
        anruf = amt_sagt([], tasten=tasten, pause=2)
        (r,), t = klingelt(anruf, p)
        niemand_klingelt(*andere)
        gespraech_mit(r, f"Durchwahl {tasten}: ")
        befund.append(f"{tasten} {t:.1f} s")
    return "ok, " + ", ".join(befund)


@mit_menue(sprache=True, namen=True, keys={"*": {"action": "dial", "target": "22"},
                                           "#": {"action": "dial", "target": "23"}})
def m14_stern_raute(lab):
    """Tasten * und # in einem Menü mit Erkennung (# ist Taste: Ende der Eingabe ist dann A)"""
    a, c, d = lab.phone("LABa"), lab.phone("LABc"), lab.phone("LABd")
    befund = []
    for tasten, p, andere in (("*", c, (a, d)), ("#", d, (a, c))):
        anruf = amt_sagt([], tasten=tasten, pause=2)
        (r,), t = klingelt(anruf, p)
        niemand_klingelt(*andere)
        gespraech_mit(r, f"Taste {tasten}: ")
        befund.append(f"{tasten} {t:.1f} s")
    return "ok, " + ", ".join(befund)


@mit_menue(sprache=True, namen=True)
def m15_dienst_aus(lab):
    """Dienst gestoppt: Menü spielt wie ohne Erkennung, Taste 1 → 21; wieder an: Erkennung geht"""
    a, b, c = lab.phone("LABa"), lab.phone("LABb"), lab.phone("LABc")
    sprache_steuern("SPRACHEAUS", False)
    try:
        anruf = amt_sagt("thomas", tasten="1")          # Sprechen wirkt nicht, die Taste schon
        (ra,), t = klingelt(anruf, a)
        check(t > 1 + 3, f"21 klingelt schon nach {t:.1f} s: hat da jemand zugehört?")
        niemand_klingelt(c)
        gespraech_mit(ra, "ohne Dienst, Taste 1: ")
    finally:
        sprache_steuern("SPRACHEAN", True)
    anruf = amt_sagt("thomas")
    (ra,), t2 = klingelt(anruf, a)
    gespraech_mit(ra, "Dienst wieder an: ")
    return f"ok, ohne Dienst Taste 1 nach {t:.1f} s, danach Thomas nach {t2:.1f} s"


@mit_menue(sprache=True, namen=True)
def m16_dienst_weg_im_gespraech(lab):
    """Dienst fällt während der Ansage weg: der Anrufer hängt nicht, Taste 1 stellt durch"""
    a, c = lab.phone("LABa"), lab.phone("LABc")
    anruf = amt_sagt([], tasten="wwwwwwwwwwww1", pause=1)   # Taste 1 nach 7 s
    t0 = angenommen(anruf)
    warten(lambda: (k := menue_kanal()) and k[5] == "SpeechBackground", "keine Erkennung im Menü", 5)
    try:
        print("SPRACHEKILL", flush=True)
        warten(lambda: not sprache_erreichbar(), "Dienst läuft noch", 10)
        weg = time.time() - t0
        ra = a.wait_incoming(30)
        verlauf = f"Dienst weg nach {weg:.1f} s, Kanal danach {menue_kanal()[:7]}"
        check(ra, f"21 klingelt nicht nach Taste 1 ({verlauf})")
        t = time.time() - t0
        niemand_klingelt(c)
        gespraech_mit(ra, "Dienst weg, Taste 1: ")
    finally:
        sprache_steuern("SPRACHEAN", True)
    return f"ok, {verlauf}, 21 klingelt {t:.1f} s nach dem Annehmen"


@mit_menue(sprache=True, namen=True)
def m16b_dienst_weg_dann_wiederholung(lab):
    """Dienst fällt während der ersten Ansage weg, keine Taste bis nach der ersten Wiederholung: die Ansage wird
    wieder gespielt (nicht sofort durch alle Wiederholungen), Taste 1 stellt danach durch"""
    a, c = lab.phone("LABa"), lab.phone("LABc")
    anruf = amt_sagt([], tasten="w" * 26 + "1", pause=1)     # Taste 1 nach 14 s, in der Wiederholung (sie beginnt nach ~10 s, dauert ~11 s)
    t0 = angenommen(anruf)
    warten(lambda: (k := menue_kanal()) and k[5] == "SpeechBackground", "keine Erkennung im Menü", 5)
    try:
        print("SPRACHEKILL", flush=True)
        warten(lambda: not sprache_erreichbar(), "Dienst läuft noch", 10)
        warten(lambda: ivr_try() >= 1, "keine Wiederholung nach dem Wegfall", 25)
        t1 = time.time() - t0
        # in der Wiederholung läuft die Ansage wirklich (mindestens 3 s am Stück), sie ist nicht sofort vorbei
        start = time.time()
        while time.time() < start + 3:
            k = menue_kanal()
            check(k and k[5].lower() in ("speechbackground", "background", "waitexten"),
                  f"nach {time.time() - t0:.1f} s keine Ansage mehr: Kanal {k and k[:7]}")
            time.sleep(0.3)
        ra = a.wait_incoming(30)
        check(ra, f"21 klingelt nicht nach Taste 1 (Kanal {menue_kanal()})")
        t = time.time() - t0
        niemand_klingelt(c)
        gespraech_mit(ra, "Dienst weg, Wiederholung, Taste 1: ")
    finally:
        sprache_steuern("SPRACHEAN", True)
    return f"ok, erste Wiederholung nach {t1:.1f} s, 21 klingelt {t:.1f} s nach dem Annehmen"


def sprache_erreichbar() -> bool:
    try:
        return sprache_http("/") == {"ok": True}
    except OSError:
        return False


@scenario
def m17_geloeschter_anschluss(lab):
    """Anschluss 24 „Tobias“ steht in der Wortliste, wird gelöscht: „Tobias“ führt nirgendwohin (ungültig)"""
    leitungen_anlegen()
    menues_weg()
    a, b, c, d = (lab.phone(x) for x in ("LABa", "LABb", "LABc", "LABd"))
    ruf("PUT", "/api/anlage/anschluss/24", {"neu": True, "name": "Tobias", "standort": 1})
    try:
        menue_anlegen(sprache=True, namen=True, keys={"1": {"action": "dial", "target": "21"}})
        ruf("PUT", f"/api/anlage/rufnummer/{NR1}", {"leitung": 1, "ziel": "200"})
        da = anlage_befehl("dialplan show ivr-" + str(ruf("GET", "/api/anlage")["menues"][0]["id"]))
        check("tobias:n24" in da, "tobias fehlt in der Wortliste")
        ruf("DELETE", "/api/anlage/anschluss/24")
        warten(lambda: "tobias" not in anlage_befehl("dialplan show ivr-" +
                                                     str(ruf("GET", "/api/anlage")["menues"][0]["id"])),
               "Wählplan behält tobias", 10)
        anruf = amt_sagt("tobias", danach="still")
        t0 = angenommen(anruf)
        ungueltig_gehoert(15)
        t = time.time() - t0
        niemand_klingelt(a, b, c, d)
        amt_legt_auf()
        check(len(gesehen()) == 0, f"beim Amt kam ein Anruf an: {gesehen()}")
    finally:
        menues_weg()
        try:
            ruf("DELETE", "/api/anlage/anschluss/24")
        except RuntimeError:
            pass
    return f"ok, ungültig nach {t:.1f} s"


@scenario
def m18_last(lab):
    """Mehrere Anrufe zugleich (Probe im Amt): jede Erkennung richtig, Set(ziele) bleibt unter 1 s"""
    amt_befehl("database deltree probe")
    amt_befehl("database deltree probeset")
    worte = ["thomas", "kueche", "verkauf", "tobias", "thomas", "kueche"]
    soll = {"thomas": "21", "kueche": "22", "verkauf": "2", "tobias": "23"}
    for n, wort in enumerate(worte, 101):
        amt(f"Action: Originate\r\nChannel: Local/{wort}@sprachprobe-sprecher\r\nContext: sprachprobe\r\nExten: s\r\n"
            f"Priority: 1\r\nAsync: true\r\nTimeout: 10000\r\nVariable: PROBE={n}")
    befund, ende = [], time.time() + 30
    for n, wort in enumerate(worte, 101):
        while not (m := re.search(r"^(?:Output: )?Value: (.*?)\s*$", amt_befehl(f"database get probe {n}"), re.M)):
            check(time.time() < ende, f"{wort} ({n}): kein Ergebnis")
            time.sleep(0.3)
        check(m[1] != "fehler", f"{wort} ({n}): SpeechCreate scheitert")
        text, punkte, _, dauer = m[1].split("|")
        check(text == soll[wort], f"{wort} ({n}): {text!r} statt {soll[wort]}")
        befund.append(f"{wort}={text}/{punkte}/{int(float(dauer))}ms")
    setzen = probe_setzen(range(101, 101 + len(worte)))
    check(max(setzen) < 1000, f"Set(ziele) unter Last: {setzen} ms")
    return f"ok, {len(worte)} zugleich: " + ", ".join(befund) + f", Set(ziele) {setzen} ms"


@mit_menue(sprache=True, namen=True)
def m19_geraeusch(lab):
    """Rauschen (zweimal 0,4 s, wie Husten oder Rascheln) während der Ansage: sie läuft weiter, kein „ungültig“,
    keiner klingelt"""
    a, b, c, d = (lab.phone(x) for x in ("LABa", "LABb", "LABc", "LABd"))
    anruf = amt_sagt(["rauschen", "rauschen"], danach="still")
    h = hoeren_ende(anruf)
    # Ansage ab 0,5 s, 6 s lang, danach 5 s Warten auf Eingabe: ohne Abbruch endet SpeechBackground nach ~11,5 s
    check(h > ANSAGE_S + 3, f"Ansage nach {h:.1f} s abgebrochen (Geräusch ab 1 s)")
    # kein „ungültig“ (das hätte SpeechBackground früh beendet), sondern „keine Eingabe“: Menü beginnt von vorn
    warten(lambda: (k := menue_kanal()) and k[5] == "SpeechBackground" and ivr_try() == 1,
           f"Menü beginnt nicht wieder (IVR_TRY {ivr_try()}, Kanal {menue_kanal()})", 5)
    niemand_klingelt(a, b, c, d, sekunden=0.5)
    if k := menue_kanal():
        anlage_befehl(f"channel request hangup {k[0]}")
    warten(lambda: amt_gespraeche() == 0, "das Amt hat das Gespräch noch", 10)
    return f"ok, Ansage lief weiter, SpeechBackground endete nach {h:.1f} s (keine Eingabe)"


@mit_menue(direct=True, sprache=True, namen=True)
def m20_wort_zwischen_tasten(lab):
    """Durchwahl 2, „ja“, 1: es zählt 21 (Taste 2 allein wäre das Postfach)"""
    a, b, c, d = (lab.phone(x) for x in ("LABa", "LABb", "LABc", "LABd"))
    anruf = amt_sagt("ja", vortasten="2", tasten="1", pause=2, stille=False)
    (ra,), t = klingelt(anruf, a)
    niemand_klingelt(c, d)
    check(kanal_var("IVR_WAHL") in ("", "21"), f"IVR_WAHL {kanal_var('IVR_WAHL')}")
    gespraech_mit(ra, "2, ja, 1: ")
    return f"ok, 21 klingelt {t:.1f} s nach dem Annehmen"


@mit_menue(sprache=True, namen=True)
def m21_stille_ohne_dienst(lab):
    """Dienst gestoppt (Adresse tot): wie lange hört der Anrufer Stille, bis die Ansage ohne Erkennung beginnt"""
    sprache_steuern("SPRACHEAUS", False)
    try:
        anruf = amt_sagt([], danach="still")
        t0 = angenommen(anruf)
        warten(lambda: (k := menue_kanal()) and k[5].lower() in ("background", "backgrounddetect"),
               "Ansage ohne Erkennung beginnt nicht", 15)
        t = time.time() - t0
        k = menue_kanal()
        check(kanal_var("IVR_SPRACHE") == "0", f"IVR_SPRACHE {kanal_var('IVR_SPRACHE')!r} statt 0")
        anlage_befehl(f"channel request hangup {k[0]}")
        warten(lambda: amt_gespraeche() == 0, "das Amt hat das Gespräch noch", 10)
        check(t < 4, f"Stille bis zur Ansage {t:.1f} s")
    finally:
        sprache_steuern("SPRACHEAN", True)
    return f"ok, Ansage ohne Erkennung {t:.1f} s nach dem Annehmen (davon 0,5 s Wait)"


# ---------- Konferenzräume (Raum 300, ConfBridge) ----------

def raum_anlegen(**w) -> int:
    """Raum 300 über die Schnittstelle anlegen wie im Tab Anlage, Ergebnis: seine ID"""
    r = ruf("PUT", "/api/anlage/konferenz/neu", {"name": "Besprechung", "number": "300", "pin": "", "mpin": "", "max": "",
                                                 "music": "", "announce": False, **w})
    return r["id"]


def raeume_weg() -> None:
    menues_weg()                                   # Menüs und die Rufnummer zuerst: sie zeigen auf den Raum
    for r in ruf("GET", "/api/anlage").get("konferenzen", []):
        ruf("DELETE", f"/api/anlage/konferenz/{r['id']}")


def im_raum(raum: int) -> int:
    """Teilnehmer im Raum laut `confbridge list`"""
    for z in anlage_befehl("confbridge list").splitlines():
        m = re.match(rf"^(?:Output: )?telrise-{raum}\s+(\d+)", z.strip())
        if m:
            return int(m[1])
    return 0


def mit_raum(**w):
    """Ablauf mit Leitungen und Raum 300 (Einstellungen w); der Ablauf bekommt die ID des Raums. Danach ist alles weg."""
    def huelle(f):
        def lauf(lab):
            leitungen_anlegen()
            raeume_weg()
            raum = raum_anlegen(**w)
            try:
                return f(lab, raum)
            finally:
                raeume_weg()
        lauf.__name__ = f.__name__
        return scenario(lauf)
    return huelle


def pin_tippen(d, pin: str) -> None:
    time.sleep(2)                                  # Wait(0.5), Ansage conf-getpin läuft nicht, Read wartet auf Tasten
    d.dtmf(pin + "#")


@scenario
def s30_konferenz_aus_gespraechen(lab):
    """21 hält 22, ruft 23 an, hält und wählt *3: alle drei hören sich. Legt 21 auf, sprechen 22 und 23 weiter (aus dem Haus).
    Taste 0 holt jemanden dazu."""
    a, b, c, d = (lab.phone(x) for x in ("LABa", "LABb", "LABc", "LABd"))
    da, dc = connect(a, c)
    halten(da)
    da2, dd = connect(a, d, "23")
    halten(da2)
    dk = a.call("*3")
    check(dk.wait_state("up"), f"*3: {dk.state}, Status {dk.status}")
    check(da.wait_state("ended", 8) and da2.wait_state("ended", 8), f"alte Gespräche noch offen ({da.state}, {da2.state})")
    time.sleep(3)
    for wer, x in (("21", dk), ("22", dc), ("23", dd)):
        check(x.state == "up", f"{wer} ist nicht mehr dabei ({x.state})")
        check(x.hears(2), f"{wer} hört nichts")
    dd.hangup()
    time.sleep(1)
    hoeren_sich(dk, dc, "zu zweit in der Konferenz: ")
    dk.dtmf("0")
    time.sleep(4)
    dk.dtmf("23#")
    ring = d.wait_incoming(20)
    check(ring, "23 klingelt nach Taste 0 nicht")
    ring.answer()
    time.sleep(3)
    check(ring.state == "up" and ring.hears(2), "23 ist nach Taste 0 nicht in der Konferenz")
    dk.hangup()
    time.sleep(2)
    check(dc.state == "up", "22 fliegt mit dem Auflegen von 21 hinaus")
    dc.hangup()


@scenario
def s31_anhalten_legt_auf(lab):
    """Asterisk wird angehalten (Update), während 21 und 22 sprechen: beide Geräte bekommen ein Auflegen"""
    a, c = lab.phone("LABa"), lab.phone("LABc")
    da, dc = connect(a, c)
    print("ASTERISKSTOPP", flush=True)
    check(da.wait_state("ended", 15) and dc.wait_state("ended", 5), f"nach dem Anhalten noch offen ({da.state}, {dc.state})")
    time.sleep(12)
    bereit()


@scenario
def s32_ohne_ton(lab):
    """Schickt niemand im Gespräch mehr Ton (beide Telefone weg), beendet telrise es nach STUMM_NACH (90 s in der
    Testanlage). Schickt einer noch Ton (der andere ist stumm geschaltet), bleibt es bestehen"""
    a, c = lab.phone("LABa"), lab.phone("LABc")
    da, dc = connect(a, c)
    dc.remote_dir = "inactive"                     # 22 schickt nichts mehr
    time.sleep(130)
    check(da.state == dc.state == "up", f"nur 22 ohne Ton, trotzdem beendet ({da.state}, {dc.state})")
    da.remote_dir = "inactive"
    time.sleep(60)
    check(da.state == dc.state == "up", f"zu früh beendet ({da.state}, {dc.state})")
    check(da.wait_state("ended", 70) and dc.wait_state("ended", 5), f"beide ohne Ton, nicht beendet ({da.state}, {dc.state})")
    check("PJSIP/" not in anlage_befehl("core show channels concise"), "Asterisk hat das Gespräch noch")


@amtslauf
def vk1_warteraum(lab):
    """Videobrücke: 21 kommt gleich hinein, der Anrufer vom Amt wartet (21 hört ihn nicht), *2 lässt ihn herein. Aus
    telrise angerufene Teilnehmer (22) kommen ohne Warteraum hinein"""
    a, c = lab.phone("LABa"), lab.phone("LABc")
    def raum() -> list[dict]:
        b = ruf("GET", "/api/videokonferenz")["bruecke"]
        check(b, "Brücke nicht erreichbar")
        return next((r["teilnehmer"] for r in b["raeume"] if r["nummer"] == "700"), [])
    ruf("PUT", "/api/videokonferenz", {"raeume": [{"number": "700", "name": "Besprechung"}]})
    ruf("PUT", f"/api/anlage/rufnummer/{NR1}", {"leitung": 1, "ziel": "700"})
    try:
        time.sleep(21)                             # Kamailio übernimmt den Raum
        da = a.call("700")
        check(da.wait_state("up", 10), f"700: {da.state}, Status {da.status}")
        warten(lambda: len(raum()) == 1, "21 ist nicht im Raum", 10)
        check(raum()[0]["intern"] and not raum()[0]["wartet"], f"21 gilt nicht als intern: {raum()}")
        amt_tippt("", danach="ton")
        warten(lambda: len(raum()) == 2, "Anruf vom Amt kommt nicht zur Brücke", 20)
        check([t["wartet"] for t in raum()] == [False, True], f"Amt wartet nicht: {raum()}")
        time.sleep(1)
        vorher = da.hears(2)
        da.dtmf("*2")
        warten(lambda: not any(t["wartet"] for t in raum()), "*2 lässt niemanden herein", 10)
        time.sleep(1)
        check(da.hears(3) != vorher, f"21 hört nach dem Einlass nichts Neues ({sorted(vorher)[:5]})")
        ruf("POST", "/api/videokonferenz/raum/700/anrufen", {"nummer": "22", "absender": "21"})
        ring = c.wait_incoming(10)
        check(ring, "22 klingelt nicht")
        ring.answer()
        warten(lambda: len(raum()) == 3 and not any(t["wartet"] for t in raum()), f"22 ist nicht im Raum: {raum()}", 10)
        da.hangup()
    finally:
        amt_legt_auf()
        ruf("PUT", f"/api/anlage/rufnummer/{NR1}", {"leitung": 1, "ziel": "21"})
        ruf("PUT", "/api/videokonferenz", {"raeume": []})


@mit_raum()
def k1_zwei_im_raum(lab, raum):
    a, c = lab.phone("LABa"), lab.phone("LABc")
    da = waehlen(a, "300")
    dc = waehlen(c, "300")
    warten(lambda: im_raum(raum) == 2, f"nicht beide im Raum ({im_raum(raum)})", 10)
    hoeren_sich(da, dc, "im Raum: ")
    dc.hangup()
    warten(lambda: im_raum(raum) == 1, "LABc ist noch im Raum", 10)
    da.hangup()
    warten(lambda: im_raum(raum) == 0, "LABa ist noch im Raum", 10)


@mit_raum(pin="0123", announce=True)
def k2_pin(lab, raum):
    a, c = lab.phone("LABa"), lab.phone("LABc")
    da = waehlen(a, "300")
    pin_tippen(da, "0123")
    warten(lambda: im_raum(raum) == 1, "richtige PIN: nicht im Raum", 15)
    dc = waehlen(c, "300")
    for _ in range(3):
        pin_tippen(dc, "999")
        time.sleep(1)
    check(dc.wait_state("ended", 40), "nach dreimal falscher PIN legt Asterisk nicht auf")
    time.sleep(1)
    check(im_raum(raum) == 1, f"im Raum {im_raum(raum)} statt 1")
    dc = waehlen(c, "300")
    pin_tippen(dc, "0123")
    warten(lambda: im_raum(raum) == 2, "zweiter mit richtiger PIN: nicht im Raum", 15)
    time.sleep(6)                                  # Ansagen („Sie sind der zweite …“) sind kein Ton
    hoeren_sich(da, dc, "mit PIN: ")
    dc.hangup()
    da.hangup()
    warten(lambda: im_raum(raum) == 0, "Raum nicht leer", 10)
    # nur falsche PIN: niemand im Raum
    dc = waehlen(c, "300")
    for _ in range(3):
        pin_tippen(dc, "123")
        time.sleep(1)
    check(dc.wait_state("ended", 40), "falsche PIN: nicht aufgelegt")
    check(im_raum(raum) == 0, "falsche PIN: jemand im Raum")


@mit_raum(pin="1234", mpin="4321", music="default")
def k3_moderator(lab, raum):
    a, c = lab.phone("LABa"), lab.phone("LABc")
    dc = waehlen(c, "300")
    pin_tippen(dc, "1234")                         # Teilnehmer
    warten(lambda: im_raum(raum) == 1, "Teilnehmer nicht im Raum", 15)
    time.sleep(1)
    check(dc.hears(2) == set(), f"Teilnehmer hört allein einen Telefonton: {sorted(dc.hears(1))}")
    warten(dc.packets_recent, "Teilnehmer allein: keine Wartemusik (keine Pakete)", 5)
    da = waehlen(a, "300")
    pin_tippen(da, "4321")                         # Moderator
    warten(lambda: im_raum(raum) == 2, "Moderator nicht im Raum", 15)
    hoeren_sich(da, dc, "Moderator und Teilnehmer: ")
    da.hangup()
    check(dc.wait_state("ended", 10), "Moderator weg: Teilnehmer nicht entfernt")
    warten(lambda: im_raum(raum) == 0, "Raum nicht leer", 10)


@mit_raum(max=2)
def k4_hoechstzahl(lab, raum):
    a, c, d = lab.phone("LABa"), lab.phone("LABc"), lab.phone("LABd")
    da, dc = waehlen(a, "300"), waehlen(c, "300")
    warten(lambda: im_raum(raum) == 2, "nicht beide im Raum", 10)
    dd = d.call("300")
    check(dd.wait_state("ended", 15), "dritter Teilnehmer bleibt dran")
    check(im_raum(raum) == 2, f"im Raum {im_raum(raum)} statt 2")
    hoeren_sich(da, dc, "nach dem dritten Versuch: ")


@mit_raum()
def k5_amt_ruft(lab, raum):
    a = lab.phone("LABa")
    da = waehlen(a, "300")
    ruf("PUT", f"/api/anlage/rufnummer/{NR1}", {"leitung": 1, "ziel": "300"})
    try:
        amt_tippt("", danach="ton")
        warten(lambda: im_raum(raum) == 2, "Anruf vom Amt kommt nicht in den Raum", 15)
        check(da.hears(8) == {TON_AMT}, f"LABa hört {sorted(da.hears(1))} statt den Ton vom Amt")
    finally:
        amt_legt_auf()
        ruf("PUT", f"/api/anlage/rufnummer/{NR1}", {"leitung": 1, "ziel": "21"})
    warten(lambda: im_raum(raum) == 1, "Amt nach dem Auflegen noch im Raum", 10)


@mit_raum(pin="0123")
def k8_reservierung(lab, raum):
    """Reservierter Raum: Zum Beginn ruft die Anlage 21 und 22 an, mit Taste 1 sind sie ohne PIN in der Konferenz, ohne
    Taste nicht. Eine Tischtelefon-Umleitung oder Voicemail kommt nie hinein"""
    a, c = lab.phone("LABa"), lab.phone("LABc")
    jetzt = time.time()
    r = ruf("POST", "/api/reservierung", {"raum": "300", "titel": "Test", "beginn": jetzt + 4, "ende": jetzt + 600, "anwahl": ["21", "22"], "absender": "21"})
    try:
        ra, rc = a.wait_incoming(20), c.wait_incoming(5)
        check(ra and rc, f"nicht beide klingeln (21 {bool(ra)}, 22 {bool(rc)})")
        ra.answer()
        rc.answer()
        time.sleep(3)
        ra.dtmf("1")
        warten(lambda: im_raum(raum) == 1, f"21 ist nach Taste 1 nicht im Raum ({im_raum(raum)})", 10)
        check(rc.wait_state("ended", 30), "22 ohne Taste 1 bleibt dran")
        check(im_raum(raum) == 1, "22 ist ohne Taste 1 im Raum")
        ra.hangup()
    finally:
        ruf("DELETE", f"/api/reservierung/{r['id']}")


@mit_raum()
def k6_menue_taste(lab, raum):
    a = lab.phone("LABa")
    da = waehlen(a, "300")
    menue_anlegen(keys={"1": {"action": "conf", "target": str(raum)}})
    ruf("PUT", f"/api/anlage/rufnummer/{NR1}", {"leitung": 1, "ziel": "200"})
    amt_tippt("1", danach="ton")
    warten(lambda: im_raum(raum) == 2, "Taste 1 führt nicht in den Raum", 25)
    check(da.hears(8) == {TON_AMT}, f"LABa hört {sorted(da.hears(1))} statt den Ton vom Amt")
    amt_legt_auf()


@mit_raum()
def k7_kein_weg_nach_draussen(lab, raum):
    a, c = lab.phone("LABa"), lab.phone("LABc")
    da, dc = waehlen(a, "300"), waehlen(c, "300")
    warten(lambda: im_raum(raum) == 2, "nicht beide im Raum", 10)
    hoeren_sich(da, dc, "im Raum: ")
    vorher = len(gesehen())
    da.dtmf("110")
    da.dtmf("*98")
    time.sleep(2)
    check(len(gesehen()) == vorher, f"beim Amt kam ein Anruf an: {gesehen()}")
    check(amt_gespraeche() == 0, "das Amt hat ein Gespräch")
    check(da.state == "up" and im_raum(raum) == 2, f"LABa nicht mehr im Raum ({da.state}, {im_raum(raum)})")
    hoeren_sich(da, dc, "nach 110 und *98: ")
    da.dtmf("1")                                   # stumm schalten
    time.sleep(1)
    check(dc.hears(2) == set(), "LABc hört LABa trotz Stummschaltung")
    check(da.hears(2) == {dc.phone.tone}, "LABa hört LABc nicht mehr")
    da.dtmf("1")                                   # wieder laut
    time.sleep(1)
    hoeren_sich(da, dc, "nach dem Laut: ")


# ---------- Aufzeichnung (Abläufe R, gegen das simulierte Amt) ----------
# Das Gerät sendet einen Sinus mit HZ_GERAET, das Amt unter TON einen mit 400 Hz (amt/extensions.conf). So zeigt die
# Aufnahme, ob links intern und rechts extern liegt. Der Recorder schreibt nach /recordings (Volume recordings), sein
# Eingang ist /eingang (Volume aufnahmen); beide sind hier nur lesbar eingehängt. ffmpeg kommt aus dem Recorder-Image.

TON = "03027997"
HZ_GERAET, HZ_AMT, HZ_ZWEITES = 1000, 400, 600
AUFNAHMEN, EINGANG = Path("/recordings"), Path("/eingang")
RE_AUFNAHME = re.compile(r"^[0-9]{8}-[0-9]{6}-[0-9a-f]{6}$")
LAUT, LEISE = -45.0, -60.0          # dB im Band des Tons: zu hören bzw. Stille


def aufzeichnung(**w) -> None:
    """Einstellungen im Tab Aufzeichnung (ohne Abschrift und Mail: kein whisper in der Testanlage)"""
    b = {"enabled": True, "mode": "always", "leitungen": [1, 2], "notice": False, "transcript": False, "mail": False,
         "retention_days": 90, "min_secs": 1, "emails": {}, "default_email": "", **w}
    ruf("PUT", "/api/recording/settings", b)


def aufnahmen() -> set[str]:
    return {p.stem for p in AUFNAHMEN.glob("*.json") if RE_AUFNAHME.match(p.stem)}


def eingang_leer(sekunden: float = 10) -> None:
    warten(lambda: not [p.name for p in EINGANG.iterdir() if not p.name.startswith(".")],
           f"im Eingang liegt noch {sorted(p.name for p in EINGANG.iterdir())}", sekunden)


def neue_aufnahme(vorher: set[str], sekunden: float = 30) -> dict:
    """Die eine neue Aufnahme (JSON) seit vorher; danach ist der Eingang leer"""
    warten(lambda: aufnahmen() - vorher, f"keine Aufnahme nach {sekunden:.0f} s", sekunden)
    neu = aufnahmen() - vorher
    check(len(neu) == 1, f"{len(neu)} Aufnahmen statt einer: {sorted(neu)}")
    rid = neu.pop()
    m = json.loads((AUFNAHMEN / f"{rid}.json").read_text())
    check((AUFNAHMEN / m["file"]).is_file(), f"{m['file']} fehlt")
    eingang_leer()
    return m


def id_in_ortszeit(m: dict) -> None:
    """Die Zeit in der ID ist die Ortszeit des Beginns, wie mit CME (Asterisk selbst rechnet in UTC)"""
    import datetime
    import zoneinfo
    beginn = datetime.datetime.fromtimestamp(m["start"], zoneinfo.ZoneInfo("Europe/Berlin")).replace(tzinfo=None)
    in_id = datetime.datetime.strptime(m["id"][:15], "%Y%m%d-%H%M%S")
    check(abs((in_id - beginn).total_seconds()) < 30, f"ID {m['id']}, Beginn {beginn:%H:%M:%S} Ortszeit")


def keine_aufnahme(vorher: set[str], sekunden: float = 8) -> None:
    """Der Recorder wartet bis 5 s auf die Info von telrise: so lange und etwas länger entsteht nichts"""
    time.sleep(sekunden)
    check(aufnahmen() == vorher, f"Aufnahme entstanden: {sorted(aufnahmen() - vorher)}")
    eingang_leer(0.5)


def laufende() -> list[dict]:
    return ruf("GET", "/api/recording")["active"]


def kanaele(m: dict) -> int:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=channels", "-of", "csv=p=0",
                          str(AUFNAHMEN / m["file"])], capture_output=True, text=True, timeout=30).stdout
    return int(out.strip() or 0)


def pegel(m: dict, kanal: int, hz: int, von: float = 0.5, bis: float | None = None) -> float:
    """Mittlerer Pegel (dB) eines Kanals der MP3 im Band um hz, von … bis s"""
    bis = m["duration"] - 0.5 if bis is None else bis
    check(bis - von >= 0.5, f"Abschnitt {von:.1f}–{bis:.1f} s zu kurz (Dauer {m['duration']} s)")
    filt = (f"atrim=start={von:.2f}:end={bis:.2f},pan=mono|c0=c{kanal},"
            f"bandpass=f={hz}:width_type=h:w=80,bandpass=f={hz}:width_type=h:w=80,volumedetect")
    err = subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-i", str(AUFNAHMEN / m["file"]), "-af", filt,
                          "-f", "null", "-"], capture_output=True, text=True, timeout=60).stderr
    x = re.search(r"mean_volume: (-?[0-9.]+|-inf) dB", err)
    check(x, f"ffmpeg: {err[-300:]}")
    return -120.0 if x[1] == "-inf" else float(x[1])


def hoert(m: dict, kanal: int, laut: int, leise: tuple[int, ...] = (), von: float = 0.5, bis: float | None = None,
          text: str = "") -> None:
    """Im Kanal ist der Ton laut zu hören, die Töne leise kaum"""
    name = ("links", "rechts")[kanal] if kanal < 2 else str(kanal)
    p = pegel(m, kanal, laut, von, bis)
    check(p > LAUT, f"{text}{name} kein {laut} Hz ({p:.0f} dB)")
    for hz in leise:
        q = pegel(m, kanal, hz, von, bis)
        check(p - q > 20, f"{text}{name} auch {hz} Hz ({q:.0f} dB neben {p:.0f} dB für {laut} Hz)")


def still(m: dict, von: float, bis: float, *hz: int) -> None:
    for kanal in range(2):
        for f in hz:
            q = pegel(m, kanal, f, von, bis)
            check(q < LEISE, f"{('links', 'rechts')[kanal]} {von:.1f}–{bis:.1f} s nicht still: {f} Hz mit {q:.0f} dB")


def mit_aufzeichnung(**w):
    """Ablauf mit Leitungen und eingeschalteter Aufzeichnung (Einstellungen w); danach wieder aus wie ab Werk"""
    def huelle(f):
        def lauf(lab):
            leitungen_anlegen()
            aufzeichnung(**w)
            try:
                return f(lab)
            finally:
                ruf("DELETE", "/api/recording/notice")
                aufzeichnung(enabled=False, leitungen=[])
        lauf.__name__ = f.__name__
        return scenario(lauf)
    return huelle


def mit_ton(p: Phone, hz: int) -> Phone:
    p.hz = hz
    return p


def amt_spielt(nummer: str = NR1) -> None:
    """Amt ruft an und spielt nach dem Annehmen 400 Hz"""
    amt(f"Action: Originate\r\nChannel: PJSIP/{nummer}@konto1\r\nContext: ton\r\nExten: s\r\nPriority: 1\r\n"
        f"Async: true\r\nTimeout: 30000\r\nCallerID: <+491701234567>")


@mit_aufzeichnung()
def r1_hinaus(lab):
    """Abgehend: Stereo, links das Gerät, rechts das Amt, JSON mit Richtung und Nummern"""
    a = mit_ton(lab.phone("LABa"), HZ_GERAET)
    vorher = aufnahmen()
    d = waehlen(a, TON)
    warten(lambda: len(laufende()) == 1, "telrise kennt das Gespräch nicht", 5)
    g = laufende()[0]
    check(g["recording"] and g["mode"] == "always", f"laufend: {g}")
    time.sleep(6)
    d.hangup()
    m = neue_aufnahme(vorher)
    check(m["direction"] == "out" and m["internal"] == "21" and m["external"].endswith("3027997"),
          f"Richtung/Nummern: {m['direction']} {m['internal']} {m['external']}")
    check(not m["partial"] and m["channels"][1].endswith("3027997"), f"JSON: {m}")
    check(5 <= m["duration"] <= 8, f"Dauer {m['duration']} s statt etwa 6 s")
    id_in_ortszeit(m)
    check(kanaele(m) == 2, f"MP3 mit {kanaele(m)} Kanälen")
    hoert(m, 0, HZ_GERAET, (HZ_AMT,))
    hoert(m, 1, HZ_AMT, (HZ_GERAET,))
    return f"ok, {m['duration']} s"


def amt_rx() -> int:
    """RTP-Pakete, die beim Amt im laufenden Gespräch angekommen sind (pjsip show channelstats, Receive Count)"""
    for z in amt_befehl("pjsip show channelstats").splitlines():
        t = z.removeprefix("Output:").split()
        i = next((i for i, x in enumerate(t) if re.fullmatch(r"\d\d:\d\d:\d\d", x)), None)
        if i is not None and len(t) > i + 2 and t[i + 2].isdigit():
            return int(t[i + 2])
    return 0


@mit_aufzeichnung(notice=True)
def r2_herein_mit_ansage(lab):
    """Eingehend: Das Amt hört die Ansage vor dem Annehmen (183 mit Ton), die Aufnahme beginnt erst mit dem Gespräch"""
    ruf("POST", "/api/recording/notice/tts", {"text": "Dieses Gespräch wird aufgezeichnet.", "voice": "de_DE-thorsten-medium"})
    aufzeichnung(notice=True)                      # Wählplan mit Ansage neu
    a = mit_ton(lab.phone("LABa"), HZ_GERAET)
    vorher = aufnahmen()
    amt_spielt()
    warten(lambda: (k := menue_kanal()) and k[5] == "Playback" and "rec-notice" in k[6], "keine Ansage", 10)
    check(a.incoming.empty(), "21 klingelt schon während der Ansage")
    zustand_amt = amt_befehl("core show channels concise")
    check("!Up!" not in zustand_amt, f"Amt schon verbunden: {zustand_amt}")
    warten(lambda: amt_rx() > 0, "beim Amt kommt während der Ansage kein Ton an (183 ohne RTP)", 5)
    d = a.wait_incoming(15)
    check(d, "21 klingelt nach der Ansage nicht")
    d.answer()
    time.sleep(5)
    d.hangup()
    m = neue_aufnahme(vorher)
    check(m["direction"] == "in" and m["internal"] == "21" and m["external"] == "+491701234567",
          f"Richtung/Nummern: {m['direction']} {m['internal']} {m['external']}")
    check(4 <= m["duration"] <= 7, f"Dauer {m['duration']} s statt etwa 5 s (Ansage mit aufgezeichnet?)")
    hoert(m, 0, HZ_GERAET, (HZ_AMT,))
    hoert(m, 1, HZ_AMT, (HZ_GERAET,))
    return f"ok, {m['duration']} s"


@mit_aufzeichnung(leitungen=[2])
def r3_leitung_nicht_gewaehlt(lab):
    a = mit_ton(lab.phone("LABa"), HZ_GERAET)
    vorher = aufnahmen()
    d = waehlen(a, TON)                            # 21 geht über Leitung 1
    time.sleep(3)
    check(laufende() == [], f"laufend: {laufende()}")
    d.hangup()
    keine_aufnahme(vorher)


def schalten(rid: str, an: bool) -> None:
    check(ruf("POST", f"/api/recording/active/{rid}", {"on": an})["on"] == an, "Ein/Aus abgelehnt")


@mit_aufzeichnung()
def r4_aus_und_ein(lab):
    a = mit_ton(lab.phone("LABa"), HZ_GERAET)
    vorher = aufnahmen()
    d = waehlen(a, TON)
    warten(lambda: len(laufende()) == 1, "telrise kennt das Gespräch nicht", 5)
    rid = laufende()[0]["id"]
    time.sleep(3)
    schalten(rid, False)
    check(not laufende()[0]["recording"], "läuft nach Aus weiter")
    time.sleep(3)
    schalten(rid, True)
    time.sleep(3)
    d.hangup()
    m = neue_aufnahme(vorher)
    check(m["id"] == rid and m["partial"], f"partial {m['partial']}, ID {m['id']} statt {rid}")
    ev = m["events"]
    check([e[1] for e in ev] == [True, False, True], f"Ereignisse {ev}")
    aus, ein = ev[1][0], ev[2][0]
    check(2 <= aus <= 4.5 and 2 <= ein - aus <= 4, f"Ereignisse {ev}")
    check(8 <= m["duration"] <= 11, f"Dauer {m['duration']} s statt etwa 9 s (Pause zählt mit)")
    still(m, aus + 0.5, ein - 0.5, HZ_GERAET, HZ_AMT)
    hoert(m, 0, HZ_GERAET, (HZ_AMT,), 0.5, aus - 0.5, "vor der Pause: ")
    hoert(m, 1, HZ_AMT, (HZ_GERAET,), ein + 0.5, None, "nach der Pause: ")
    hoert(m, 0, HZ_GERAET, (HZ_AMT,), ein + 0.5, None, "nach der Pause: ")
    return f"ok, Ereignisse {ev}"


@mit_aufzeichnung(mode="demand")
def r5_nur_auf_wunsch(lab):
    a = mit_ton(lab.phone("LABa"), HZ_GERAET)
    vorher = aufnahmen()
    d = waehlen(a, TON)
    warten(lambda: len(laufende()) == 1, "telrise kennt das Gespräch nicht", 5)
    check(not laufende()[0]["recording"], f"läuft ohne Einschalten: {laufende()}")
    time.sleep(3)
    d.hangup()
    keine_aufnahme(vorher)
    d = waehlen(a, TON)
    warten(lambda: len(laufende()) == 1, "telrise kennt das zweite Gespräch nicht", 5)
    time.sleep(3)
    schalten(laufende()[0]["id"], True)
    time.sleep(4)
    d.hangup()
    m = neue_aufnahme(vorher)
    check(3 <= m["duration"] <= 5.5, f"Dauer {m['duration']} s statt etwa 4 s (ab dem Einschalten)")
    hoert(m, 0, HZ_GERAET, (HZ_AMT,))
    hoert(m, 1, HZ_AMT, (HZ_GERAET,))
    return f"ok, {m['duration']} s ab dem Einschalten"


@mit_aufzeichnung()
def r6_uebernehmen(lab):
    """*8 mitten im Gespräch: eine Aufnahme, durchgehend; danach spricht links das zweite Gerät"""
    a, b = mit_ton(lab.phone("LABa"), HZ_GERAET), mit_ton(lab.phone("LABb"), HZ_ZWEITES)
    vorher = aufnahmen()
    start = time.time()
    d = waehlen(a, TON)
    time.sleep(3)
    halten(d)
    d2 = b.call("*8")
    check(d2.wait_state("up") and d.wait_state("ended"), f"*8: {d2.state}, {d2.status}")
    geholt = time.time() - start
    time.sleep(4)
    d2.hangup()
    gesamt = time.time() - start
    m = neue_aufnahme(vorher)
    check(gesamt - 2.5 <= m["duration"] <= gesamt + 1, f"Dauer {m['duration']} s, das Gespräch lief {gesamt:.1f} s")
    check(m["direction"] == "out", f"Richtung {m['direction']}")
    hoert(m, 0, HZ_GERAET, (HZ_ZWEITES,), 0.5, 2.5, "vor dem Halten: ")
    hoert(m, 0, HZ_ZWEITES, (HZ_GERAET,), geholt + 1, None, "nach *8: ")
    hoert(m, 1, HZ_AMT, (), 0.5, None, "durchgehend: ")
    keine_aufnahme(aufnahmen(), 3)                 # keine zweite
    return f"ok, {m['duration']} s"


@mit_aufzeichnung()
def r7_konferenz(lab):
    """Raum mit „Aufzeichnen“: eine Mono-Datei, Richtung conf"""
    raeume_weg()
    raum = raum_anlegen(aufzeichnen=True)
    try:
        a, c = mit_ton(lab.phone("LABa"), HZ_GERAET), mit_ton(lab.phone("LABc"), HZ_ZWEITES)
        vorher = aufnahmen()
        da = waehlen(a, "300")
        dc = waehlen(c, "300")
        warten(lambda: im_raum(raum) == 2, "nicht beide im Raum", 10)
        time.sleep(5)
        dc.hangup()
        da.hangup()
        warten(lambda: im_raum(raum) == 0, "Raum nicht leer", 10)
        m = neue_aufnahme(vorher)
        check(m["direction"] == "conf" and m["internal"] == "300" and m["channels"] == ["Konferenz"], f"JSON: {m}")
        check(kanaele(m) == 1, f"MP3 mit {kanaele(m)} Kanälen")
        id_in_ortszeit(m)
        hoert(m, 0, HZ_GERAET)
        hoert(m, 0, HZ_ZWEITES)
        return f"ok, {m['duration']} s"
    finally:
        raeume_weg()


@mit_aufzeichnung()
def r8_notruf(lab):
    """110 und 112 werden nie aufgezeichnet, auch wenn ihre Leitung aufgezeichnet wird"""
    a = mit_ton(lab.phone("LABa"), HZ_GERAET)
    vorher = aufnahmen()
    for nr in ("110", "112"):
        d = waehlen(a, nr)
        check(gesehen()[-1][0] == nr, f"Notruf kam an als {gesehen()[-1]}")
        time.sleep(3)
        check(laufende() == [], f"{nr}: laufend {laufende()}")
        d.hangup()
    keine_aufnahme(vorher)


@mit_aufzeichnung()
def r9_raum_ueber_leitung(lab):
    """Amt über die aufgezeichnete Leitung 1 in Raum 300 ohne „Aufzeichnen“: Die Konferenz (LABa) kommt in keine
    Aufnahme. Die Aufnahme der Leitung endet vor dem Raum (StopMixMonitor); verbunden war die Leitung vorher nicht."""
    raeume_weg()
    raum = raum_anlegen()
    try:
        a = mit_ton(lab.phone("LABa"), HZ_GERAET)
        vorher = aufnahmen()
        da = waehlen(a, "300")
        ruf("PUT", f"/api/anlage/rufnummer/{NR1}", {"leitung": 1, "ziel": "300"})
        amt_spielt()
        warten(lambda: im_raum(raum) == 2, "Anruf vom Amt kommt nicht in den Raum", 15)
        warten(lambda: len(laufende()) == 1, "telrise kennt das Gespräch der Leitung nicht", 5)
        check(not laufende()[0]["recording"], f"im Raum läuft die Aufnahme der Leitung: {laufende()}")
        time.sleep(6)
        amt_legt_auf()
        da.hangup()
        warten(lambda: im_raum(raum) == 0, "Raum nicht leer", 10)
        time.sleep(8)                              # der Recorder wartet bis 5 s auf info.json
        neu = aufnahmen() - vorher
        for rid in neu:                            # vor dem Raum darf eine Aufnahme entstehen, ohne die Konferenz
            m = json.loads((AUFNAHMEN / f"{rid}.json").read_text())
            check(m["duration"] < 3, f"Aufnahme {rid} mit {m['duration']} s: die Konferenz ist drin")
            if m["duration"] >= 1.5:
                for k in range(kanaele(m)):
                    q = pegel(m, k, HZ_GERAET)
                    check(q < LEISE, f"Aufnahme {rid}: Kanal {k} mit dem Ton aus dem Raum ({q:.0f} dB)")
        eingang_leer()
        return f"ok, {len(neu)} Aufnahme(n), ohne die Konferenz"
    finally:
        ruf("PUT", f"/api/anlage/rufnummer/{NR1}", {"leitung": 1, "ziel": "21"})
        raeume_weg()


# ---------- Domain-Regeln und Adressen ohne CME, gegen die Gegenstelle draußen per TLS (gegenstelle/) ----------

GEGEN = os.environ.get("GEGENSTELLE", "")
BOESE = "boese@boese.test"                 # gefälschte X-Telrise-Adresse (Ablauf D6)


def gegen(*aktionen: str) -> str:
    """AMI-Aktionen an die Gegenstelle, Ergebnis: alles, was sie antwortet"""
    with socket.create_connection((GEGEN, 5038), 5) as s:
        s.sendall("".join(a + "\r\n\r\n" for a in (
            f"Action: Login\r\nUsername: gegen\r\nSecret: {os.environ['AMT_KENNWORT']}\r\nEvents: off", *aktionen,
            "Action: Logoff")).encode())
        out = b""
        while data := s.recv(65536):
            out += data
    return out.decode("utf-8", "replace")


def gegen_befehl(b: str) -> str:
    return "\n".join(z.removeprefix("Output: ") for z in gegen(f"Action: Command\r\nCommand: {b}").splitlines())


def gegen_gesehen() -> list[list[str]]:
    """Anrufe der Anlage bei der Gegenstelle: [Request-URI, To, From, PAI, X-Telrise-Geraet, X-Telrise-Ziel, X-Telrise-Adresse]"""
    zeilen = [z.partition("/gegen/")[2] for z in gegen_befehl("database show gegen").splitlines()]
    return [w.split("|") for _, w in sorted((int(k), w.strip()) for k, _, w in (z.partition(":") for z in zeilen if z))]


def gegen_wert(schluessel: str) -> str:
    """Wert aus der AstDB der Gegenstelle (Familie ruf), "" wenn nicht da"""
    m = re.search(r"^Value: (.*?)\r?$", gegen_befehl(f"database get ruf {schluessel}"), re.M)
    return m[1] if m else ""


def gegen_gespraeche() -> int:
    return sum("PJSIP/" in z for z in gegen_befehl("core show channels concise").splitlines())


def gegen_auflegen() -> None:
    gegen("Action: Hangup\r\nChannel: /^(Local|PJSIP)//")
    warten(lambda: gegen_gespraeche() == 0, "Gegenstelle hängt noch", 5)


def gegen_ruft(name: str, von: str = "anlage", ziel: str = "", adresse: str = "", dauer: int = 30,
               vorlauf: float = 0) -> None:
    """Gegenstelle ruft <name>@anlage.test als bob@fremd.test (von="gesperrt": bob@a.gesperrt.test) und spielt nach
    dem Annehmen Echo; ziel/adresse: gefälschte X-Telrise-Ziel/X-Telrise-Adresse; dauer: Klingeldauer in s; vorlauf: Wartezeit
    in s nach dem 200, bevor die Brücke steht (D10)"""
    variablen = ([f"VON={von}", f"DAUER={dauer}"] + [f"__ZIELKOPF={ziel}"] * bool(ziel)
                 + [f"__ADRKOPF={adresse}"] * bool(adresse) + [f"__VORLAUF={vorlauf}"] * bool(vorlauf))
    # Codecs alaw: Der Local-Kanal spräche sonst slin, Dial setzte am Kanal zur Anlage eine Umrechnung alaw → slin.
    # Kam das erste RTP-Paket der Anlage (eigene SSRC und Folgenummer, vor ihrer nativen Brücke) schon vor der
    # Brücke an, lieferte diese Umrechnung danach nur noch Null-Frames: Die Gegenstelle empfing, schickte aber
    # nichts zurück, D9 hörte kein Echo (17.12.). Ohne Umrechnung tritt das nicht auf.
    gegen(f"Action: Originate\r\nChannel: Local/ruf-{name}@raus\r\nApplication: Echo\r\nAsync: true\r\n"
          "Codecs: alaw\r\n"
          f"Timeout: {(dauer + 10) * 1000}\r\n"
          "CallerID: <bob>" + "".join(f"\r\nVariable: {v}" for v in variablen))


def kamailio_rpc(methode: str, *params) -> object:
    r = urllib.request.Request(f"http://{HOST_IP}:5069/RPC", method="POST", headers={"Content-Type": "application/json"},
                               data=json.dumps({"jsonrpc": "2.0", "method": methode, "params": list(params), "id": 1}).encode())
    with urllib.request.urlopen(r, timeout=5) as a:
        return json.loads(a.read()).get("result")


def alias_tabelle() -> dict[str, str]:
    """htable alias in Kamailio: Name -> Wert"""
    out: dict[str, str] = {}

    def lauf(x):
        if isinstance(x, dict):
            if "name" in x and "value" in x:
                out[str(x["name"])] = str(x["value"])
            for v in x.values():
                lauf(v)
        elif isinstance(x, list):
            for v in x:
                lauf(v)
    lauf(kamailio_rpc("htable.dump", "alias"))
    return out


def regel(modus: str = "alle", liste: list[str] | None = None) -> None:
    """Domain-Regel speichern (wie die Karte) und warten, bis Kamailio sie hat (lädt alle 20 s)"""
    liste = liste or []
    r = ruf("PUT", "/api/domains", {"modus": modus, "liste": liste})
    check(r.get("modus") == modus and r.get("liste") == liste, f"Regel nicht gespeichert: {r}")
    soll = {f"@x={e}" for e in liste} | ({"@m"} if modus != "alle" else set())

    def da() -> bool:
        t = alias_tabelle()
        return ({k for k in t if k == "@m" or k.startswith("@x=")} == soll and t.get("@m", "alle") == modus
                and t.get("anna") == "21" and t.get("notruf") == "110")
    warten(da, f"Kamailio übernimmt die Regel {modus} {liste} nicht", 45)


def anlage_anrufe() -> int:
    """Kanäle, die Asterisk der Anlage bisher angelegt hat ("… calls processed")"""
    r = ami("Command", Command="core show channels count")
    return int(re.search(r"(\d+) calls? processed", r.get("Output", "")).group(1))


def adresslauf(mit_amt: bool = False):
    """Abläufe D: Regel vorher und nachher „alle“, AstDB der Gegenstelle leer; mit_amt: Leitungen wie in den
    Abläufen A (110 und Nummern nach draußen gingen ans simulierte Amt)"""
    def deko(f):
        def lauf(lab):
            if mit_amt:
                leitungen_anlegen()
            warten(lambda: gegen_gespraeche() == 0, "bei der Gegenstelle läuft noch ein Gespräch")
            gegen_befehl("database deltree gegen")
            gegen_befehl("database deltree ruf")
            regel()
            try:
                return f(lab)
            finally:
                regel()
        lauf.__name__ = f.__name__
        return scenario(lauf)
    return deko


def nicht_erlaubt(p: Phone, adresse: str) -> None:
    """Wahl von adresse: 403 „Domain nicht erlaubt“, die Gegenstelle sieht nichts"""
    vorher = len(gegen_gesehen())
    d = p.call(adresse)
    check(d.wait_state("ended", 8), f"{adresse} nicht abgelehnt ({d.state})")
    check(d.status == 403 and "Domain nicht erlaubt" in d.antwort, f"{adresse}: {d.antwort or d.status}")
    check(len(gegen_gesehen()) == vorher, f"{adresse} kam bei der Gegenstelle an")


def hinaus(p: Phone, adresse: str, domain: str = "fremd.test") -> None:
    """Wahl von adresse kommt bei der Gegenstelle an (Echo), dann auflegen"""
    vorher = len(gegen_gesehen())
    d = waehlen(p, adresse)
    gesehen_jetzt = gegen_gesehen()
    check(len(gesehen_jetzt) == vorher + 1, f"{adresse}: die Gegenstelle sah {len(gesehen_jetzt) - vorher} Anrufe statt 1")
    g = gesehen_jetzt[-1]
    check(f"@{domain}" in g[1].lower(), f"{adresse}: die Gegenstelle sieht To {g[1]}")
    echo(d, f"{adresse}: ")
    d.hangup()
    warten(lambda: gegen_gespraeche() == 0, f"{adresse}: Gespräch bei der Gegenstelle bleibt", 5)


def eingehend(lab, *geraete: Phone, name: str = "anna", **w) -> list:
    """Gegenstelle ruft name@anlage.test: alle geraete klingeln, Absender bob@fremd.test, keine Kopfzeilen X-Telrise-*"""
    gegen_ruft(name, **w)
    rufe = [p.wait_incoming(8) for p in geraete]
    check(all(rufe), f"nicht alle Geräte klingeln ({[p.device for p, r in zip(geraete, rufe) if not r]})")
    for r in rufe:
        von = r.invite.header("from")
        check("<sip:bob@fremd.test>" in von, f"{r.phone.device}: Absender {von}")
        check(not [k for k, _ in r.invite.headers if k.startswith("x-telrise")], f"{r.phone.device}: Kopfzeilen X-Telrise-* "
              f"{[k for k, _ in r.invite.headers if k.startswith('x-telrise')]}")
    return rufe


@adresslauf()
def d1_adresse_hinaus(lab):
    """App 21 (Adresse anna@anlage.test) wählt bob@fremd.test, Modus „alle“: über TLS zur Gegenstelle, Ton in beide
    Richtungen, Absender anna@anlage.test, keine internen Kopfzeilen nach draußen"""
    a = lab.phone("LABa")
    hinaus(a, "bob@fremd.test")
    uri, to, von, pai, *intern = gegen_gesehen()[-1]
    check("bob@fremd.test" in uri, f"Request-URI {uri}")
    check("<sip:anna@anlage.test>" in von and "<sip:anna@anlage.test>" in pai, f"Absender: From {von}, PAI {pai}")
    check(intern == ["", "", ""], f"interne Kopfzeilen nach draußen: {intern}")


@adresslauf()
def d2_nur_andere_domain(lab):
    regel("nur", ["anderes.test"])
    nicht_erlaubt(lab.phone("LABa"), "bob@fremd.test")


@adresslauf()
def d3_ausser_unterdomains(lab):
    """„*.gesperrt.test“ sperrt nur Unterdomains (nicht gesperrt.test, nicht badgesperrt.test); Schreibweise
    (Groß/klein, Punkt am Ende) ändert nichts; „nur“ mit leerer Liste sperrt alles Fremde"""
    a = lab.phone("LABa")
    regel("ausser", ["*.gesperrt.test"])
    for adresse in ("x@a.gesperrt.test", "x@A.Gesperrt.TEST", "x@A.Gesperrt.TEST."):
        nicht_erlaubt(a, adresse)
    hinaus(a, "bob@fremd.test")
    hinaus(a, "x@gesperrt.test", "gesperrt.test")
    hinaus(a, "x@badgesperrt.test", "badgesperrt.test")
    regel("ausser", ["fremd.test"])
    for adresse in ("bob@fremd.test", "Bob@Fremd.TEST", "Bob@Fremd.TEST."):
        nicht_erlaubt(a, adresse)
    regel("nur", ["fremd.test"])
    hinaus(a, "Bob@Fremd.TEST")
    nicht_erlaubt(a, "x@gesperrt.test")
    for adresse, erlaubt in (("bob@Fremd.TEST.", True), ("x@a.gesperrt.test", False)):
        r = ruf("POST", "/api/domains/pruefen", {"adresse": adresse})
        check(r["erlaubt"] is erlaubt, f"Prüfen {adresse}: {r}")
    regel("nur", [])
    nicht_erlaubt(a, "bob@fremd.test")
    regel()
    b = lab.phone("LABb")
    for adresse in ("anna@anlage.test.", "Anna@Anlage.TEST.", "anna@sip.anlage.test."):   # eigene Domain mit Punkt
        vorher = len(gegen_gesehen())
        d = a.call(adresse)
        check(d.wait_state("ended", 8), f"{adresse} nicht abgelehnt ({d.state})")
        check(d.status == 404 and "Nicht gefunden" in d.antwort, f"{adresse}: {d.antwort or d.status}")
        check(len(gegen_gesehen()) == vorher, f"{adresse} kam bei der Gegenstelle an")
        niemand_klingelt(b, sekunden=0.5)


@adresslauf()
def d4_von_draussen(lab):
    """Gegenstelle ruft anna@anlage.test (Alias auf 21): beide Apps klingeln mit Absender bob@fremd.test, Ton in beide
    Richtungen. Nach draußen kein Name und keine Nummer des Anschlusses (Antwort, Folgeanfragen)"""
    a, b = lab.phone("LABa"), lab.phone("LABb")
    gegen_befehl("pjsip set history clear")
    gegen_befehl("pjsip set history on")
    ra, rb = eingehend(lab, a, b)
    ra.answer()
    check(rb.wait_state("ended"), "LABb klingelt weiter")
    echo(ra)
    time.sleep(2)                                  # Folgeanfragen der Anlage (Connected Line) abwarten
    kanal = next((z.partition(": ")[2] for z in gegen("Action: CoreShowChannels").splitlines()
                  if z.startswith("Channel: PJSIP/")), "")
    check(kanal, "die Gegenstelle hat kein Gespräch")
    verbunden = "|".join(re.search(r"^Value: (.*?)\r?$", gegen(f"Action: Getvar\r\nChannel: {kanal}\r\n"
                                                                f"Variable: CONNECTEDLINE({x})"), re.M)[1]
                         for x in ("name", "num"))
    ra.hangup()
    warten(lambda: gegen_wert("ende").startswith("ANSWER"), f"Gegenstelle: {gegen_wert('ende')}", 5)
    gegen_befehl("pjsip set history off")
    verlauf = [gegen_befehl(f"pjsip show history entry {n}") for n in
               re.findall(r"^\s*(\d+)\s", gegen_befehl("pjsip show history"), re.M)]
    check(verlauf, "kein SIP-Verlauf bei der Gegenstelle")
    check(any("SIP/2.0 200" in v for v in verlauf), "im SIP-Verlauf der Gegenstelle fehlt die 200-Antwort")
    for text in (gegen_wert("pai"), gegen_wert("rpid"), verbunden, *verlauf):
        for intern in ("Thomas", "sip:21@", "sip:22@", "X-Telrise", "<sip:21>"):
            check(intern not in text, f"nach draußen: {intern!r} in {text[:600]!r}")
    check("anna@anlage.test" in gegen_wert("pai"), f"PAI der Antwort: {gegen_wert('pai')!r}")
    return f"ok, verbunden mit {verbunden!r}"


@adresslauf()
def d5_von_gesperrter_domain(lab):
    a, b = lab.phone("LABa"), lab.phone("LABb")
    regel("ausser", ["*.gesperrt.test"])
    vorher = anlage_anrufe()
    gegen_ruft("anna", von="gesperrt")
    warten(lambda: gegen_wert("ende"), "die Gegenstelle bekommt keine Antwort", 10)
    check("403" in gegen_wert("ende") and "Domain nicht erlaubt" in gegen_wert("ende"),
          f"Gegenstelle: {gegen_wert('ende')}")
    niemand_klingelt(a, b, sekunden=2)
    check(anlage_anrufe() == vorher, "Asterisk hat einen Kanal angelegt")
    eingehend(lab, a, b)                           # Gegenprobe: aus fremd.test klingelt es
    gegen_auflegen()


@adresslauf(mit_amt=True)
def d6_gefaelschte_kopfzeilen(lab):
    """X-Telrise-Ziel/X-Telrise-Adresse von draußen oder von einem Gerät: zählen nie, nichts geht zum Notruf oder Amt"""
    a, b, c = lab.phone("LABa"), lab.phone("LABb"), lab.phone("LABc")
    for ziel, adresse in (("110", ""), ("110", BOESE), ("", BOESE)):
        rufe = eingehend(lab, a, b, ziel=ziel, adresse=adresse)
        gegen_auflegen()
        check(all(r.wait_state("ended") for r in rufe), "nach dem Auflegen klingelt es weiter")
    for extra in (("X-Telrise-Ziel: 110",), ("X-Telrise-Ziel: 110", f"X-Telrise-Adresse: {BOESE}")):
        dc = c.call("21", extra=extra)
        ra = a.wait_incoming()
        check(ra, f"21 klingelt nicht ({dc.status})")
        check("sip:22@" in ra.invite.header("from") and BOESE not in ra.invite.header("from"),
              f"Absender {ra.invite.header('from')}")
        dc.hangup()
        check(ra.wait_state("ended"), "21 klingelt nach dem Auflegen weiter")
        b.wait_incoming(1)
    for ziel in ("110", "21"):                     # Extension "adresse" vom Gerät aus: legt auf
        dc = c.call("adresse", extra=(f"X-Telrise-Ziel: {ziel}", f"X-Telrise-Adresse: {BOESE}"))
        check(dc.wait_state("ended", 5) and dc.status != 200, f"adresse mit Ziel {ziel}: {dc.state}, {dc.status}")
        niemand_klingelt(a, b, sekunden=1)
    check(gesehen() == [] and amt_gespraeche() == 0, f"beim Amt angekommen: {gesehen()}")


@adresslauf(mit_amt=True)
def d7_alias_auf_notruf(lab):
    """notruf@anlage.test zeigt per Alias auf 110: Asterisk nimmt den Anruf an [von-adresse] an und weist ihn dort
    mit 404 ab (kein 110 in [von-adresse]), nichts beim Amt"""
    a, c = lab.phone("LABa"), lab.phone("LABc")
    vorher = anlage_anrufe()
    gegen_ruft("notruf")
    warten(lambda: gegen_wert("ende"), "die Gegenstelle bekommt keine Antwort", 10)
    check(gegen_wert("ende") == "CHANUNAVAIL|SIP 404 Not Found", f"Gegenstelle: {gegen_wert('ende')!r}")
    check(anlage_anrufe() > vorher, "der Anruf kam nicht bis Asterisk (abgewiesen von Kamailio oder unterwegs)")
    niemand_klingelt(a, c, sekunden=2)
    check(gesehen() == [] and amt_gespraeche() == 0, f"beim Amt angekommen: {gesehen()}")
    return f"ok, Gegenstelle: {gegen_wert('ende')}"


def von_draussen_roh(nachricht: str, sekunden: float = 5) -> str:
    """Anfrage über TCP an den Zugang von außen (HOST_IP:5060), erste endgültige Antwort ("" = keine)"""
    with socket.create_connection((HOST_IP, 5060), 5) as s:
        s.settimeout(sekunden)
        ip, port = s.getsockname()
        s.sendall(nachricht.replace("{via}", f"SIP/2.0/TCP {ip}:{port};branch=z9hG4bK{time.time_ns()}").encode())
        puffer = b""
        try:
            while teil := s.recv(65536):
                puffer += teil
                if m := re.search(rb"^SIP/2\.0 [2-6][^\r]*", puffer, re.M):
                    return m[0].decode()
        except (socket.timeout, ConnectionError):
            pass
    return ""


@adresslauf()
def d12_erfundener_dialog(lab):
    """Von draußen mit erfundenem To-Tag und eigener Route: 481, nichts kommt bei telrise oder einem Telefon an"""
    a = lab.phone("LABa")
    for ziel, event in ((f"sip:telrise@{HOST_IP}:5074", "x-telrise-app"), (f"sip:21@{HOST_IP}:5062", "message-summary")):
        for route in (f"Route: <sip:sip.anlage.test:5060;transport=tcp;lr>\r\n", ""):
            r = von_draussen_roh(f"NOTIFY {ziel};transport=udp SIP/2.0\r\nVia: {{via}}\r\nMax-Forwards: 70\r\n{route}"
                                 f"From: <sip:boese@fremd.test>;tag=x\r\nTo: <sip:21@anlage.test>;tag=erfunden\r\n"
                                 f"Call-ID: erfunden-{time.time_ns()}\r\nCSeq: 1 NOTIFY\r\nEvent: {event}\r\n"
                                 f"X-Telrise-Number: 21\r\nX-Telrise-Device: LABa\r\nX-Telrise-Expires: 0\r\nContent-Length: 0\r\n\r\n")
            check(r.startswith("SIP/2.0 4") and (not route or r.startswith("SIP/2.0 481")), f"{event}, {'mit' if route else 'ohne'} Route: {r!r}")
    niemand_klingelt(a, sekunden=0.5)


@adresslauf(mit_amt=True)
def d8_verbinden_nach_draussen(lab):
    """App 21 wählt refer@fremd.test, die Gegenstelle verbindet im Gespräch weiter (REFER, Refer-To 110 der
    Anlage): Kamailio lehnt mit 403 ab, das Gerät bekommt kein REFER, nichts beim Amt, das Gespräch läuft weiter"""
    a = lab.phone("LABa")
    gegen_befehl("pjsip set history clear")
    gegen_befehl("pjsip set history on")
    d = waehlen(a, "refer@fremd.test")
    warten(lambda: gegen_wert("refer") or "REFER" in d.anfragen,
           "die Gegenstelle bekommt keine Antwort auf ihr REFER", 10)
    check("REFER" not in d.anfragen, f"das Gerät bekam das REFER ({d.anfragen})")
    gegen_befehl("pjsip set history off")
    verlauf = "\n".join(gegen_befehl(f"pjsip show history entry {n}") for n in
                         re.findall(r"^\s*(\d+)\s", gegen_befehl("pjsip show history"), re.M))
    check("REFER sip:" in verlauf, "die Gegenstelle hat kein REFER geschickt")
    check("SIP/2.0 403 Verbinden nicht erlaubt" in verlauf, f"REFER nicht mit 403 abgelehnt: {gegen_wert('refer')!r}")
    check(gegen_wert("refer").startswith("FAILURE"), f"Gegenstelle: {gegen_wert('refer')!r}")
    echo(d, "nach dem REFER: ")
    d.hangup()
    warten(lambda: gegen_gespraeche() == 0, "Gespräch bei der Gegenstelle bleibt", 5)
    time.sleep(1)
    check(gesehen() == [] and amt_gespraeche() == 0, f"beim Amt angekommen: {gesehen()}")
    return f"ok, Gegenstelle: {gegen_wert('refer')}"


@adresslauf()
def d9_klingelt_laenger(lab):
    """Gegenstelle ruft anna@anlage.test und lässt 50 s klingeln: nach 36 s klingeln beide Apps noch (Kamailio
    bricht nicht nach 30 s mit 408 ab), Annehmen geht"""
    a, b = lab.phone("LABa"), lab.phone("LABb")
    # SIP-Verlauf der Gegenstelle nur für die Fehlermeldung: D9 blieb im vollen Lauf zweimal stumm (Gegenstelle schickte
    # nach dem 200 kein RTP, rtpengine leitete den Ton des Geräts weiter), einzeln nie
    gegen_befehl("pjsip set history clear")
    gegen_befehl("pjsip set history on")
    start = time.time()
    ra, rb = eingehend(lab, a, b, dauer=50)
    time.sleep(max(0.0, start + 36 - time.time()))
    check(ra.state == "ringing" and rb.state == "ringing", f"nach 36 s: LABa {ra.state}, LABb {rb.state}")
    check(gegen_wert("ende") == "", f"Gegenstelle nach 36 s: {gegen_wert('ende')!r}")
    ra.answer()
    check(rb.wait_state("ended"), "LABb klingelt weiter")
    try:
        echo(ra)
    except Fehler as f:
        kanaele = gegen_befehl("core show channels concise")
        verlauf = "\n".join(gegen_befehl(f"pjsip show history entry {n}") for n in
                            re.findall(r"^\s*(\d+)\s", gegen_befehl("pjsip show history"), re.M))
        sdp = [z for z in verlauf.splitlines() if re.match(r"^(SIP/2.0|INVITE|ACK|BYE|CSeq|c=|m=|a=sendrecv|a=sendonly|"
                                                           r"a=inactive|a=recvonly)", z)]
        raise Fehler(f"{f}; Kanäle der Gegenstelle: {kanaele!r}; Verlauf: {sdp}") from None
    finally:
        gegen_befehl("pjsip set history off")
    ra.hangup()
    warten(lambda: gegen_wert("ende").startswith("ANSWER"), f"Gegenstelle: {gegen_wert('ende')}", 5)
    return f"ok, angenommen nach {time.time() - start:.0f} s"


@adresslauf()
def d11_adresse_gesperrt(lab):
    """Anrufsperre über Adressen: Adresse gesperrt, dann Domain gesperrt, dann Domain gesperrt mit der Adresse als Ausnahme"""
    a, b = lab.phone("LABa"), lab.phone("LABb")
    sperre = "/api/anrufsperre"
    try:
        for wert in ("bob@fremd.test", "@fremd.test"):
            ruf("POST", f"{sperre}/liste", {"wert": wert})
            gegen_ruft("anna")
            niemand_klingelt(a, b, sekunden=3)
            check(gegen_wert("ende").startswith("BUSY"), f"{wert}: Gegenstelle {gegen_wert('ende')!r}")
            check(ruf("GET", sperre)["letzte"][0] | {"zeit": 0} == {"zeit": 0, "wert": "bob@fremd.test", "gesperrt": True}, "nicht in den letzten Anrufen")
        ruf("POST", f"{sperre}/liste/entfernen", {"wert": "bob@fremd.test"})
        ruf("POST", f"{sperre}/frei", {"wert": "bob@fremd.test"})
        ra, rb = eingehend(lab, a, b)
        ra.reject(603)
        rb.reject(603)
        return "ok"
    finally:
        for liste, wert in (("liste", "bob@fremd.test"), ("liste", "@fremd.test"), ("frei", "bob@fremd.test")):
            ruf("POST", f"{sperre}/{liste}/entfernen", {"wert": wert})


@adresslauf()
def d10_erstes_paket(lab):
    """Wie D9 im ungünstigen Fall: Das erste RTP-Paket der Anlage (andere SSRC und Folgenummer, so schickt es Asterisk
    vor seiner nativen Brücke) kommt bei der Gegenstelle an, bevor deren Brücke steht. Das Echo muss trotzdem kommen
    (vorher lieferte die Umrechnung alaw → slin am Kanal der Gegenstelle danach nur Null-Frames, D9 sporadisch rot)"""
    a, b = lab.phone("LABa"), lab.phone("LABb")
    a.erstes_fremd = True
    try:
        ra, rb = eingehend(lab, a, b, vorlauf=0.3)
        ra.answer()
        check(rb.wait_state("ended"), "LABb klingelt weiter")
        echo(ra)
        ra.hangup()
    finally:
        a.erstes_fremd = False
    warten(lambda: gegen_wert("ende").startswith("ANSWER"), f"Gegenstelle: {gegen_wert('ende')}", 5)
    return "ok, Echo trotz frühem fremdem Paket"


# --- Standort-Proxy (Abläufe P): nur mit STANDORT (los.sh setzt es und koppelt den zweiten Standort) ---
STANDORT_WG = Path("/standort-wg")      # Volume von standort-wg (WG_DATA)


def tunnel() -> dict:
    """los.sh pingt aus dem Netzwerkraum des Standorts die Zentrale (10.99.0.1) und liest den letzten Handshake"""
    datei = STANDORT_WG / "pruefung"
    datei.unlink(missing_ok=True)
    print("TUNNELPRUEFEN", flush=True)
    warten(datei.exists, "los.sh beantwortet TUNNELPRUEFEN nicht", 15)
    return dict(z.split("=", 1) for z in datei.read_text().split() if "=" in z)


def tunnel_wird(ping: str, sekunden: float) -> dict:
    ende = time.time() + sekunden
    while (t := tunnel())["ping"] != ping:
        check(time.time() < ende, f"Tunnel: Ping {t['ping']} statt {ping} nach {sekunden:.0f} s ({t})")
        time.sleep(1)
    return t


@scenario
def p0_tunnel(lab):
    """Tunnel Zentrale <-> Standort steht, Abruf der Standortdaten läuft, Tunnel aus und wieder an"""
    t = tunnel_wird("ok", 30)
    check(t.get("handshake", "0").isdigit() and int(t["handshake"]) > 0, f"kein Handshake in wg show ({t})")
    # Port des Standorts bleibt über die Abgleiche (alle 10 s) gleich, sonst erreicht die Zentrale ihn bis zum
    # nächsten Paket des Standorts nicht
    time.sleep(11)
    t2 = tunnel()
    check(t2.get("port") == t.get("port") and t.get("port", "0") != "0", f"UDP-Port des Standorts wechselt: {t} -> {t2}")
    notruf = STANDORT_WG / "notruf.json"
    warten(notruf.exists, "notruf.json fehlt nach 70 s", 70)
    daten = json.loads(notruf.read_text())
    check(daten.get("ok") is True and "absender" in daten, f"notruf.json: {daten}")
    check(notruf.stat().st_mode & 0o777 == 0o600, f"notruf.json mit Rechten {notruf.stat().st_mode & 0o777:o}")
    try:
        print("TUNNELAUS", flush=True)
        tunnel_wird("fehler", 10)
    finally:
        print("TUNNELAN", flush=True)
    tunnel_wird("ok", 20)
    # telrise durch den Tunnel (wg leitet 10.99.0.1:8091 an telrise): koppeln und daten erreichbar, sonst 404;
    # die Verwaltung (8080) bleibt aus dem Tunnel gesperrt
    w = schluessel_werte(los_sh("TUNNELWEB", "tunnelweb", 60))
    # koppeln mit falschem Code: genau 403 „Code falsch …“ (Route erreicht, über HTTP angenommen, nicht 404/NUR_HTTPS)
    soll = {"client_v1_standort_daten": "401", "client_v1_standort_koppeln": "403",
            "client_v1_standort_koppeln_fehler": "Code_falsch,_abgelaufen_oder_schon_benutzt.", "api_anlage": "404",
            "wurzel": "404", "client_v1_info": "404", "st_tcp8091": "offen", "st_tcp8080": "zeit"}
    falsch = {k: w.get(k) for k, v in soll.items() if w.get(k) not in v.split("|")}
    check(not falsch, f"telrise durch den Tunnel: {falsch} (soll {soll}, alles {w})")
    return f"ok, Handshake {time.time() - int(t['handshake']):.0f} s alt, telrise durch den Tunnel nur koppeln/daten"


def zentrale_log(muster: str) -> list[str]:
    """Zeilen des Protokolls der Zentrale-Kamailio mit muster (los.sh legt sie im Volume von standort-wg ab)"""
    datei = STANDORT_WG / "zentrale.log"
    datei.unlink(missing_ok=True)
    print("KAMAILIOLOG", flush=True)
    warten(datei.exists, "los.sh beantwortet KAMAILIOLOG nicht", 15)
    return [z for z in datei.read_text(errors="replace").splitlines() if muster in z]


def proxy_von(d, text: str) -> None:
    """Medien eines Telefons am Standort laufen über den Proxy (rtpengine des Standorts)"""
    check(d.remote_rtp and d.remote_rtp[0] == PROXY[0], f"{text}: RTP von {d.remote_rtp}, nicht vom Proxy")


def zentrale_von(d, text: str) -> None:
    check(d.remote_rtp and d.remote_rtp[0] == HOST_IP, f"{text}: RTP von {d.remote_rtp}, nicht von der Zentrale")


@scenario
def p1_anmelden_ueber_proxy(lab):
    """Anmeldung über den Proxy: die Zentrale prüft das Kennwort, telrise sieht die echte Adresse"""
    lab.phone("LABs2")                           # wartet, bis der Proxy da ist
    nr, pw = DEVICES["LABs1"]
    falsch = Phone("LABs1", nr, "x" + pw, PROXY, DOMAIN, f"{STANDORT_NETZ}.20", 0, 0, nur_von=PROXY[0])
    lab.phones.append(falsch)
    status = falsch.register()
    check(status == 401, f"falsches Kennwort: {status} statt 401")
    check(falsch.letzte.header("server") == "Telrise-Server", f"401 nicht von der Zentrale ({falsch.letzte.header('server')!r})")
    falsch.close()
    lab.phones.remove(falsch)
    p = lab.phone("LABs1")
    check(p.letzte.header("server") == "Telrise-Server", f"200 nicht von der Zentrale ({p.letzte.header('server')!r})")
    check(any(f"@{p.local_ip}:{p.port}" in c for c in p.letzte.all("contact")), f"Contact fehlt: {p.letzte.all('contact')}")

    def gemeldet():
        return next((x for x in ruf("GET", "/api/sharedline")["apps"] if x["name"] == "LABs1" and x["expires"]), None)
    warten(gemeldet, "telrise kennt die Anmeldung von LABs1 nicht", 10)
    echt = f"{p.local_ip}:{p.port}"             # .20:<port>, nicht die Adresse des Proxys
    check(gemeldet()["ip"] == echt, f"telrise zeigt {gemeldet()['ip']!r} statt {echt}")


@scenario
def p2_gespraech_ueber_proxy(lab):
    """LABs1 <-> LABc in beiden Richtungen, Ton beidseitig, Medien über beide rtpengine"""
    s1, c = lab.phone("LABs1"), lab.phone("LABc")
    for anrufer, angerufener in ((c, s1), (s1, c)):
        d1, d2 = connect(anrufer, angerufener)
        ds, dc = (d2, d1) if anrufer is c else (d1, d2)
        hoeren_sich(dc, ds, f"{anrufer.device} ruft an: ")
        proxy_von(ds, "LABs1")
        zentrale_von(dc, "LABc")
        dc.hangup()
        check(ds.wait_state("ended"), "LABs1 spricht nach dem Auflegen weiter")


@scenario
def p3_halten_holen_uebernehmen(lab):
    """Halten an LABs3 (21), *8 an LABa holt es; Übernehmen per Replaces von LABa; zurück mit *8 an LABs3"""
    s3, a, c = lab.phone("LABs3"), lab.phone("LABa"), lab.phone("LABc")
    dc = c.call("21")
    ds, ra = s3.wait_incoming(), a.wait_incoming()
    check(ds and ra, "nicht beide Geräte der 21 klingeln")
    ds.answer()
    check(dc.wait_state("up"), f"nicht verbunden ({dc.state}, {dc.status})")
    check(ra.wait_state("ended", 2), "LABa klingelt nach dem Annehmen weiter")
    hoeren_sich(dc, ds)
    halten(ds)
    check(dc.hears(1) == set(), "LABc hört LABs3 trotz Halten")
    da = a.call("*8")
    uebernommen(da, ds, dc)
    halten(da)                                   # zurück an den Standort
    ds = s3.call("*8")
    uebernommen(ds, da, dc)
    proxy_von(ds, "LABs3 nach *8")
    dc.hangup()
    ds, dc = connect(s3, c)
    hoeren_sich(ds, dc)
    halten(ds)
    da = a.call("22", replaces(ds, "rfc"))
    uebernommen(da, ds, dc)
    dc.hangup()


@scenario
def p4_zwei_telefone_ein_anschluss(lab):
    """LABs1 und LABs2 (beide 41, gleiche Tunneladresse): beide klingeln, LABs2 nimmt an, LABs1 hört auf;
    Abmelden von LABs1 lässt LABs2 angemeldet"""
    s1, s2, c = lab.phone("LABs1"), lab.phone("LABs2"), lab.phone("LABc")
    dc = c.call("41")
    r1, r2 = s1.wait_incoming(), s2.wait_incoming()
    check(r1 and r2, f"nicht beide klingeln (LABs1 {bool(r1)}, LABs2 {bool(r2)})")
    r2.answer()
    check(dc.wait_state("up"), f"nicht verbunden ({dc.state}, {dc.status})")
    check(r1.wait_state("ended", 2), "LABs1 klingelt nach dem Annehmen weiter")
    hoeren_sich(dc, r2)
    dc.hangup()
    check(r2.wait_state("ended"), "LABs2 spricht nach dem Auflegen weiter")
    check(s1.register(0) == 200, "LABs1 lässt sich nicht abmelden")
    dc = c.call("41")
    r2 = s2.wait_incoming()
    check(r2, "LABs2 klingelt nach dem Abmelden von LABs1 nicht mehr")
    check(not s1.wait_incoming(1), "LABs1 klingelt trotz Abmeldung")
    dc.hangup()
    check(r2.wait_state("ended"), "LABs2 klingelt nach dem Auflegen weiter")


def fritz(*aktionen: str) -> str:
    """AMI-Aktionen an die Fritz!Box-Attrappe am Standort"""
    with socket.create_connection((os.environ["FRITZ"], 5038), 5) as s:
        s.sendall("".join(a + "\r\n\r\n" for a in (
            f"Action: Login\r\nUsername: fritz\r\nSecret: {os.environ['AMT_KENNWORT']}\r\nEvents: off", *aktionen,
            "Action: Logoff")).encode())
        out = b""
        while data := s.recv(65536):
            out += data
    return out.decode("utf-8", "replace")


def fritz_gesehen() -> list[list[str]]:
    """Anrufe, die bei der Attrappe ankamen: [gerufene Nummer, From, PAI, Konto]"""
    out = fritz("Action: Command\r\nCommand: database show fritz")
    zeilen = [z.partition("/fritz/")[2] for z in out.splitlines() if "/fritz/" in z]
    return [w.split("|") for _, w in sorted((int(k), w.strip()) for k, _, w in (z.partition(":") for z in zeilen if z))]


def fritz_leitung() -> int:
    """Fritz!Box-Leitung am Standort (einrichten.fritz_leitung) und warten, bis Kamailio der Zentrale sie dem Standort
    zuordnet (htable standort, ln=<id>; lädt alle 20 s): vorher lehnt es ihre Anrufe aus dem Tunnel mit 403 ab"""
    lid = einr.fritz_leitung(einr.STANDORT_ID)

    def bekannt() -> bool:
        try:
            r = kamailio_rpc("htable.get", "standort", f"ln={lid}") or {}
            return str(r.get("item", {}).get("value")) == str(einr.STANDORT_ID)
        except OSError:
            return False
    warten(bekannt, f"Kamailio der Zentrale ordnet Leitung {lid} nicht dem Standort zu", 45)
    return lid


@scenario
def p5_fritzbox(lab):
    """Fritz!Box-Leitung am Standort über den Proxy: Anmeldung, Anruf herein (Kontext von-leitung-<id>), hinaus,
    herein nach einem Neustart des Proxys (Leitungskürzel aus der Datei)"""
    leitungen_anlegen()                          # Leitungen 1 und 2 zuerst: die Abläufe A rechnen mit diesen IDs
    lid = fritz_leitung()
    warten(lambda: zustand(lid) == "angemeldet", f"Fritz!Box-Leitung: {zustand(lid)}", 60)
    s1 = lab.phone("LABs1")
    fritz(f"Action: Originate\r\nChannel: PJSIP/fritz1@fritz1\r\nApplication: Echo\r\nAsync: true\r\n"
          "Timeout: 20000\r\nCallerID: <01701234567>")
    r = s1.wait_incoming(10)
    check(r, "Anruf von der Fritz!Box klingelt nicht an 41")
    kanal = next((z.removeprefix("Output: ").split("!")[0] for z in anlage_befehl("core show channels concise").splitlines()
                  if z.removeprefix("Output: ").startswith(f"PJSIP/leitung-{lid}-")), "")
    check(kanal, f"kein Kanal der Leitung {lid} in Asterisk")
    # Asterisk ordnet den Anruf am line-Parameter dem Endpunkt leitung-<id> zu, dessen Kontext von-leitung-<id> ist;
    # LEITUNG und GERUFEN setzt nur dieser Kontext
    ep = anlage_befehl(f"pjsip show endpoint leitung-{lid}")
    check(re.search(rf"\bcontext\s*:\s*von-leitung-{lid}\b", ep), f"Endpunkt leitung-{lid} ohne Kontext von-leitung-{lid}")
    leitung = ami("Getvar", Channel=kanal, Variable="LEITUNG").get("Value", "")
    gerufen = ami("Getvar", Channel=kanal, Variable="GERUFEN").get("Value", "")
    check(leitung == str(lid) and gerufen == einr.FRITZ_NR,
          f"Kanal nicht über von-leitung-{lid} (LEITUNG={leitung!r}, GERUFEN={gerufen!r})")
    check("sip:+491701234567@" in r.invite.header("from"), f"Anrufer: {r.invite.header('from')}")   # E.164 wie A-Abläufe
    r.answer()
    echo(r, "herein: ")
    proxy_von(r, "herein")
    r.hangup()
    d = waehlen(s1, "0301234567")
    g = fritz_gesehen()[-1]
    check(g[0] == "0301234567" and g[3] == "fritz1", f"die Fritz!Box sieht {g}")
    echo(d, "hinaus: ")
    proxy_von(d, "hinaus")
    d.hangup()
    # Proxy startet neu: die Zuordnung Kürzel -> Leitung kommt aus der Datei, Anrufe der Fritz!Box gehen weiter
    print("PROXYNEU", flush=True)
    time.sleep(2)
    warten(lambda: s1.register() == 200, "LABs1 nach dem Neustart des Proxys nicht angemeldet", 60)
    fritz(f"Action: Originate\r\nChannel: PJSIP/fritz1@fritz1\r\nApplication: Echo\r\nAsync: true\r\n"
          "Timeout: 20000\r\nCallerID: <01701234567>")
    r = s1.wait_incoming(10)
    check(r, "nach dem Neustart des Proxys klingelt der Anruf von der Fritz!Box nicht")
    r.answer()
    echo(r, "herein nach dem Neustart: ")
    r.hangup()


# --- Notbetrieb am Standort (Abläufe P6–P10): Tunnel weg, der Proxy vermittelt intern und den Notruf selbst ---
NOTRUF_TEST = "9110"            # NOTRUF_TEST von anlage-web (docker-compose.test.yml); nie echte 110/112


def proxy_log(muster: str) -> list[str]:
    """Zeilen aus dem Protokoll von Proxy und rtpengine des Standorts mit muster (los.sh, mit Zeitstempel)"""
    datei = STANDORT_WG / "proxy.log"
    datei.unlink(missing_ok=True)
    print("PROXYLOG", flush=True)
    warten(datei.exists, "los.sh beantwortet PROXYLOG nicht", 15)
    return [z for z in datei.read_text(errors="replace").splitlines() if muster in z]


def proxy_zustand() -> str:
    """notbetrieb oder normal: letzter Wechsel im Protokoll des Proxys"""
    z = proxy_log("Standort: Zentrale")
    return "notbetrieb" if z and "Notbetrieb" in z[-1] else "normal"


class notbetrieb:
    """Tunnel weg (TUNNELAUS), bis der Proxy im Notbetrieb ist (höchstens 15 s); am Ende immer TUNNELAN und warten,
    bis die Zentrale wieder erreichbar ist"""
    def __enter__(self) -> float:
        print("TUNNELAUS", flush=True)
        start = time.time()
        try:
            warten(lambda: proxy_zustand() == "notbetrieb", "kein Notbetrieb 15 s nach dem Abschalten des Tunnels", 15)
        except BaseException:
            self.__exit__(None, None, None)
            raise
        return time.time() - start

    def __exit__(self, typ, wert, tb) -> bool:
        print("TUNNELAN", flush=True)
        try:
            warten(lambda: proxy_zustand() == "normal", "Zentrale 60 s nach dem Einschalten des Tunnels nicht erreichbar", 60)
        except Fehler:
            if typ is None:
                raise
        return False


def lokal() -> dict[str, tuple[str, int]]:
    """htable lokal des Proxys: "<Nummer>|<ip:port>" -> (Wert, Ablaufzeit in Unix-Sekunden)"""
    datei = STANDORT_WG / "lokal"
    datei.unlink(missing_ok=True)
    print("LOKAL", flush=True)
    warten(datei.exists, "los.sh beantwortet LOKAL nicht", 15)
    out = {}
    for z in datei.read_text().splitlines()[1:]:
        # db_text: Spalten mit ":" getrennt, ":" in Werten als "\:"
        teile = [t.replace("\\:", ":").replace("\\\\", "\\") for t in re.split(r"(?<!\\):", z)]
        if len(teile) == 5:
            out[teile[0]] = (teile[3], int(teile[4] or 0))
    return out


def gewaehrt(p: Phone) -> int:
    """Gültigkeit, die die letzte Antwort auf REGISTER dem eigenen Contact gab"""
    for c in ",".join(p.letzte.all("contact")).split(","):
        if f"@{p.local_ip}:{p.port}" in c and (m := re.search(r";expires=([0-9]+)", c)):
            return int(m[1])
    return 0


def lokal_passt(p: Phone, text: str) -> int:
    """Der Proxy hat die Anmeldung von p mit der gewährten Gültigkeit gemerkt; Ergebnis: die Gültigkeit"""
    soll = gewaehrt(p)
    check(soll > 0, f"{text}: kein expires am eigenen Contact ({p.letzte.all('contact')})")
    e = lokal().get(f"{p.number}|{p.local_ip}:{p.port}")
    check(e, f"{text}: {p.device} fehlt in lokal")
    wert, ablauf = e
    # nur die URI: ohne spitze Klammern gehören Parameter (transport, expires) zur Kopfzeile, nicht in die R-URI
    check(wert.lower().split("|")[0] == f"sip:{p.number}@{p.local_ip}:{p.port}", f"{text}: lokal {wert!r}")
    rest = ablauf - time.time()
    check(soll - 15 <= rest <= soll + 2, f"{text}: lokal läuft in {rest:.0f} s ab, gewährt {soll} s")
    return soll


def fritz_format(lid: int, nr: str) -> str:
    """Schreibweise der Leitung (waehlplan.format_nummer)"""
    f = next(x for x in ruf("GET", "/api/anlage")["leitungen"] if x["id"] == lid).get("format", "e164")
    if f == "ohneplus":
        return nr[1:]
    if f == "national":
        return "0" + nr[3:] if nr.startswith("+49") else "00" + nr[1:]
    return nr


@scenario
def p6_notbetrieb_intern(lab):
    """Tunnel weg: binnen 15 s Notbetrieb; LABs1 (41) ruft LABs3 (21) am Standort: klingelt, Ton direkt im LAN, LABa
    (21, an der Zentrale) klingelt nicht; Anmeldung im Notbetrieb lokal mit höchstens 60 s"""
    s1, s3, a = lab.phone("LABs1"), lab.phone("LABs3"), lab.phone("LABa")
    for p in (s1, s3):
        lokal_passt(p, f"{p.device} vor dem Notbetrieb")
    # Contact ohne spitze Klammern: die Zentrale antwortet mit <…>, der Proxy merkt ihn trotzdem
    s2 = lab.phone("LABs2", ohne_klammern=True)
    lokal_passt(s2, "LABs2 (Contact ohne Klammern)")
    with notbetrieb() as dauer:
        d1, d3 = connect(s1, s3)
        check(not a.wait_incoming(1), "LABa an der Zentrale klingelt im Notbetrieb")
        hoeren_sich(d1, d3, "Notbetrieb: ")
        check(d3.remote_rtp and d3.remote_rtp[0] == s1.local_ip, f"Medien nicht direkt im LAN: {d3.remote_rtp}")
        d1.hangup()
        check(d3.wait_state("ended"), "LABs3 spricht nach dem Auflegen weiter")
        # erneute Anmeldung im Notbetrieb: beantwortet der Proxy, höchstens 60 s
        for p in (s1, s2):
            check(p.register() == 200, f"{p.device} im Notbetrieb nicht angemeldet ({p.letzte.start if p.letzte else ''})")
            check(p.letzte.header("server") == "Telrise-Standort", f"200 nicht vom Proxy ({p.letzte.header('server')!r})")
            g = lokal_passt(p, f"{p.device} im Notbetrieb")
            check(g <= 60, f"{p.device}: im Notbetrieb {g} s gewährt")
        # angemeldet bleibt angemeldet: LABs3 ruft LABs1 (41), beide Geräte der 41 klingeln
        d3 = s3.call("41")
        r1, r2 = s1.wait_incoming(), s2.wait_incoming()
        check(r1 and r2, f"nicht beide Geräte der 41 klingeln (LABs1 {bool(r1)}, LABs2 {bool(r2)})")
        r2.answer()
        check(d3.wait_state("up"), f"nicht verbunden ({d3.state}, {d3.status})")
        check(r1.wait_state("ended", 2), "LABs1 klingelt nach dem Annehmen weiter")
        hoeren_sich(d3, r2, "LABs3 -> 41: ")
        d3.hangup()
        check(r2.wait_state("ended"), "LABs2 spricht nach dem Auflegen weiter")
    return f"ok, Notbetrieb nach {dauer:.0f} s"


@scenario
def p7_notruf_vor_ort(lab):
    """Notbetrieb: LABs3 (21) wählt NOTRUF_TEST, die Fritz!Box-Attrappe bekommt das INVITE mit Digest (Konto fritz1),
    From = Nummer der Notrufleitung im Format der Leitung, Ton beidseitig; ebenso ohne Anmeldung von Asterisk"""
    leitungen_anlegen()
    lid = fritz_leitung()
    ruf("PUT", f"/api/anlage/standort/{einr.STANDORT_ID}",
        {"name": einr.STANDORT_NAME, "vorwahl": "6181", "notruf_leitung": lid})

    def geladen():
        z = proxy_log("Notrufweg")
        return z and "Notrufweg über" in z[-1] and NOTRUF_TEST in z[-1]
    warten(geladen, "Proxy kennt den Notrufweg 100 s nach dem Setzen der Notrufleitung nicht", 100)
    s3 = lab.phone("LABs3")
    absender = fritz_format(lid, einr.FRITZ_NR)
    with notbetrieb():
        for runde in ("", "ohne Anmeldung von Asterisk: "):
            if runde:
                fritz("Action: Command\r\nCommand: database deltree registrar/contact")
                kontakte = fritz("Action: Command\r\nCommand: pjsip show contacts")
                check("fritz1/sip" not in kontakte, f"Attrappe hat noch eine Anmeldung: {kontakte[-300:]!r}")
            vorher = len(fritz_gesehen())
            digest = len(proxy_log("mit Digest wiederholt"))
            d = waehlen(s3, NOTRUF_TEST)
            g = fritz_gesehen()
            check(len(g) == vorher + 1, f"{runde}Attrappe sah {len(g) - vorher} Anrufe")
            # Die Attrappe nimmt nur mit Digest an: erst 401, dann der wiederholte INVITE (gleiche CSeq) angenommen
            check(len(proxy_log("mit Digest wiederholt")) == digest + 1, f"{runde}kein INVITE mit Digest")
            check(g[-1][0] == NOTRUF_TEST and g[-1][1] == absender and g[-1][3] == "fritz1",
                  f"{runde}Attrappe sieht {g[-1]} (erwartet {NOTRUF_TEST}, From {absender}, Konto fritz1)")
            echo(d, f"{runde}Notruf: ")
            check(d.remote_rtp and d.remote_rtp[0] == os.environ["FRITZ"], f"{runde}Medien nicht direkt: {d.remote_rtp}")
            if not runde:
                d.hangup()
            else:
                # die Fritz!Box legt auf: BYE mit From/To des Geräts (uac setzt den ersetzten From zurück)
                fritz("Action: Command\r\nCommand: channel request hangup all")
                check(d.wait_state("ended", 5), f"{runde}Auflegen der Fritz!Box kommt nicht an ({d.state})")
                to, frm = d.bye.header("to"), d.bye.header("from")
                check(f"sip:{s3.number}@{DOMAIN}" in to and f"tag={d.local_tag}" in to,
                      f"{runde}BYE der Fritz!Box an {to!r} (erwartet sip:{s3.number}@{DOMAIN}, Tag {d.local_tag})")
                check(f"tag={d.remote_tag}" in frm, f"{runde}BYE der Fritz!Box von {frm!r}")
            warten(lambda: "fritz1" not in fritz("Action: Command\r\nCommand: core show channels concise"),
                   f"{runde}Attrappe hält das Gespräch nach dem Auflegen", 5)
        # Notruf geht immer: Gerät ohne gemerkte Anmeldung (neuer Port wie nach einem Neustart), auch mit fremder
        # Nummer im From; Absender ist dann die Nummer der Notrufleitung. Andere Ziele bleiben 503.
        neu = Phone("LABs3", "21", "x", PROXY, DOMAIN, s3.local_ip, 0, TONES["LABs3"], nur_von=PROXY[0])
        lab.phones.append(neu)
        check(f"21|{neu.local_ip}:{neu.port}" not in lokal(), "neues Gerät steht schon in lokal")
        for von in ("", "41"):
            vorher = len(fritz_gesehen())
            d = neu.call(NOTRUF_TEST, von=von)
            check(d.wait_state("up", 10), f"Notruf ohne Eintrag (From {von or 21}): {d.state}, Status {d.status}")
            g = fritz_gesehen()
            check(len(g) == vorher + 1 and g[-1][0] == NOTRUF_TEST and g[-1][1] == absender,
                  f"Notruf ohne Eintrag (From {von or 21}): Attrappe sieht {g[vorher:]} (erwartet From {absender})")
            echo(d, f"Notruf ohne Eintrag (From {von or 21}): ")
            d.hangup()
            warten(lambda: "fritz1" not in fritz("Action: Command\r\nCommand: core show channels concise"),
                   "Attrappe hält den Notruf ohne Eintrag nach dem Auflegen", 5)
        d = neu.call("41")
        check(d.wait_state("ended", 8) and d.status == 503, f"Gerät ohne Eintrag ruft 41: {d.state} {d.status}")
    return f"ok, From {absender}"


@scenario
def p8_notbetrieb_grenzen(lab):
    """Notbetrieb: ins Ausland 403, an 22 (nur an der Zentrale) 503, unbekannte Quelle 503 (Anruf und Anmeldung),
    From einer fremden Nummer 403; Standardroute kurz weg: Proxy und rtpengine starten nicht neu"""
    s3, s1 = lab.phone("LABs3"), lab.phone("LABs1")
    unbekannt = Phone("LABs3", "21", "x", PROXY, DOMAIN, f"{STANDORT_NETZ}.20", 0, TONES["LABs3"], nur_von=PROXY[0])
    lab.phones.append(unbekannt)

    def abgelehnt_proxy(d, status: int, text: str) -> None:
        check(d.wait_state("ended", 8), f"{text}: nicht abgelehnt ({d.state})")
        check(d.status == status, f"{text}: Status {d.status} statt {status} ({d.antwort})")

    with notbetrieb():
        vorher = len(fritz_gesehen())
        abgelehnt_proxy(s1.call("0043123456789"), 403, "ins Ausland ohne Freigabe")
        abgelehnt_proxy(s3.call("*98"), 503, "*98 (nur an der Zentrale)")
        abgelehnt_proxy(s3.call("22"), 503, "an 22 (nur an der Zentrale)")
        abgelehnt_proxy(unbekannt.call("41"), 503, "unbekannte Quelle")
        abgelehnt_proxy(s3.call("41", von="41"), 403, "From einer fremden Nummer")
        check(not s1.wait_incoming(1), "LABs1 klingelt trotz Ablehnung")
        check(len(fritz_gesehen()) == vorher, "ein Anruf kam bei der Fritz!Box an")
        check(unbekannt.register() == 503, f"Anmeldung unbekannter Quelle: {unbekannt.letzte.start if unbekannt.letzte else ''}")
        check(f"21|{unbekannt.local_ip}:{unbekannt.port}" not in lokal(), "unbekannte Quelle steht in lokal")
    neustarts = len(proxy_log("Neustart"))
    datei = STANDORT_WG / "route"
    datei.unlink(missing_ok=True)
    print("ROUTEPAUSE", flush=True)
    warten(datei.exists, "los.sh beantwortet ROUTEPAUSE nicht", 60)
    time.sleep(1)
    check(len(proxy_log("Neustart")) == neustarts, f"Neustart ohne Standardroute: {proxy_log('Neustart')[-2:]}")
    check(proxy_log("Standardroute fehlt"), "keine Meldung über die fehlende Standardroute")
    check(s1.register() == 200 and s1.letzte.header("server") == "Telrise-Server", "LABs1 nach der Routenpause nicht angemeldet")


@scenario
def p20_notbetrieb_leitung_vor_ort(lab):
    """Notbetrieb: LABs1 (41) wählt hinaus und LABs3 (21, eigene Nummer an der Zentrale) über die Fritz!Box-Leitung,
    die Fritz!Box ruft herein und 41 klingelt, auch nachdem die Anmeldung von Asterisk (120 s) abgelaufen ist; danach
    klingelt ein Anruf wieder über die Zentrale, genau einmal"""
    leitungen_anlegen()
    lid = fritz_leitung()
    warten(lambda: zustand(lid) == "angemeldet", f"Fritz!Box-Leitung: {zustand(lid)}", 130)
    warten(lambda: (z := proxy_log("Leitung(en) vor Ort")) and "1 Leitung" in z[-1], "Proxy kennt die Leitung nicht", 100)
    s1, s3 = lab.phone("LABs1"), lab.phone("LABs3")
    # wie an der Zentrale: Bei „konto“ (Fritz!Box ab Werk) steht das Konto im From, die Box setzt ihre Nummer ein
    ln = next(x for x in ruf("GET", "/api/anlage")["leitungen"] if x["id"] == lid)
    absender = fritz_format(lid, einr.FRITZ_NR) if ln["absender"] == "from" else ln["benutzer"]

    def herein(text):
        fritz("Action: Originate\r\nChannel: PJSIP/fritz1@fritz1\r\nApplication: Echo\r\nAsync: true\r\n"
              "Timeout: 20000\r\nCallerID: <01701234567>")
        r = s1.wait_incoming(10)
        check(r, f"{text}: 41 klingelt nicht")
        check("01701234567" in r.invite.header("from") or "1701234567" in r.invite.header("from"),
              f"{text}: Anrufer {r.invite.header('from')}")
        check(not s1.wait_incoming(1), f"{text}: 41 klingelt zweimal")
        r.answer()
        echo(r, f"{text}: ")
        return r

    with notbetrieb():
        for p, was in ((s1, "0301234567"), (s3, "06111234567")):
            d = waehlen(p, was)
            g = fritz_gesehen()[-1]
            check(g[0] == was and g[1] == absender and g[3] == "fritz1", f"{p.device}: die Fritz!Box sieht {g}")
            echo(d, f"{p.device} hinaus: ")
            d.hangup()
        r = herein("herein")
        r.hangup()
        time.sleep(135)                 # länger als die Anmeldung von Asterisk
        for p in (s1, s3):
            check(p.register() == 200, f"{p.device} im Notbetrieb nicht angemeldet")
        r = herein("herein nach Ablauf der Anmeldung von Asterisk")
        fritz("Action: Command\r\nCommand: channel request hangup all")
        check(r.wait_state("ended", 5), "Auflegen der Fritz!Box kommt nicht an")
        check(proxy_log(f"Leitung {lid} vor Ort angemeldet"), "Proxy hat die Leitung nicht angemeldet")
    warten(lambda: s1.register() == 200 and s1.letzte.header("server") == "Telrise-Server", "LABs1 nicht zurück", 70)
    warten(lambda: zustand(lid) == "angemeldet", f"Leitung danach: {zustand(lid)}", 130)
    r = herein("wieder über die Zentrale")
    proxy_von(r, "wieder über die Zentrale")
    r.hangup()


@scenario
def p9_zurueck_aus_dem_notbetrieb(lab):
    """Tunnel wieder da: LABs1 (meldet sich nach der halben Gültigkeit neu an) ist binnen 70 s wieder über den Proxy
    an der Zentrale angemeldet, LABc -> LABs1 klingelt"""
    s1, c = lab.phone("LABs1"), lab.phone("LABc")
    print("TUNNELAUS", flush=True)
    try:
        warten(lambda: proxy_zustand() == "notbetrieb", "kein Notbetrieb 15 s nach dem Abschalten des Tunnels", 15)
        check(s1.register() == 200 and s1.letzte.header("server") == "Telrise-Standort", "Anmeldung im Notbetrieb")
        g = lokal_passt(s1, "im Notbetrieb")
        angemeldet = time.time()
    finally:
        print("TUNNELAN", flush=True)
    start = time.time()
    naechste = angemeldet + g / 2
    while True:
        time.sleep(max(0.0, naechste - time.time()))
        st = s1.register()
        if st == 200 and s1.letzte.header("server") == "Telrise-Server":
            break
        check(time.time() - start < 70, f"LABs1 70 s nach dem Tunnel nicht an der Zentrale ({st}, "
                                        f"{s1.letzte.header('server') if s1.letzte else ''})")
        naechste = time.time() + (gewaehrt(s1) / 2 if st == 200 else 5)
    dauer = time.time() - start
    kontakte = json.dumps(kamailio_rpc("ul.lookup", "location", "41"))
    check(f"@{s1.local_ip}:{s1.port}" in kontakte and "path" in kontakte.lower(),
          f"Zentrale kennt LABs1 nicht über den Proxy: {kontakte[:400]}")
    lokal_passt(s1, "nach dem Notbetrieb")
    d1, d2 = connect(c, s1)
    hoeren_sich(d1, d2, "nach dem Notbetrieb: ")
    proxy_von(d2, "LABs1")
    d1.hangup()
    check(d2.wait_state("ended"), "LABs1 spricht nach dem Auflegen weiter")
    return f"ok, nach {dauer:.0f} s wieder an der Zentrale"


@scenario
def p22_rueckkehr_nach_langem_ausfall(lab):
    """Tunnel 70 s weg: Der Proxy erkennt die Zentrale binnen 25 s wieder (vorher hing die Prüfung bis zu 2 min in der
    alten TCP-Verbindung), und ein Anruf der Zentrale erreicht LABs1 gleich danach"""
    s1, c = lab.phone("LABs1"), lab.phone("LABc")
    print("TUNNELAUS", flush=True)
    try:
        warten(lambda: proxy_zustand() == "notbetrieb", "kein Notbetrieb 15 s nach dem Abschalten des Tunnels", 15)
        time.sleep(60)
    finally:
        print("TUNNELAN", flush=True)
    start = time.time()
    warten(lambda: proxy_zustand() == "normal", "Zentrale 25 s nach dem Einschalten des Tunnels nicht erreichbar", 25)
    dauer = time.time() - start
    check(s1.register() == 200 and s1.letzte.header("server") == "Telrise-Server", "LABs1 nicht an der Zentrale")
    d1, d2 = connect(c, s1)
    hoeren_sich(d1, d2, "nach langem Ausfall: ")
    d1.hangup()
    check(d2.wait_state("ended"), "LABs1 spricht nach dem Auflegen weiter")
    return f"ok, nach {dauer:.0f} s"


NR_MEHR = "+4930275555"


@scenario
def p23_mehrfach_am_standort(lab):
    """Leitung der Zentrale mit Mehrfachanmeldung und Haken am Standort: Mit Zentrale ist nur sie angemeldet. Im Notbetrieb
    meldet der Proxy sie hinter NAT selbst beim Amt an (423 -> längere Dauer); 41 wählt hinaus, das Amt ruft herein,
    Halten und Auflegen von beiden Seiten, Notruf ohne Notrufleitung vor Ort. Danach meldet er sie wieder ab."""
    leitungen_anlegen()
    s1 = lab.phone("LABs1")
    da = ruf("GET", "/api/anlage")
    s41 = next(a for a in da["anschluesse"] if a["nummer"] == "41")
    ort = next(s for s in da["standorte"] if s["id"] == einr.STANDORT_ID)
    ruf("PUT", "/api/anlage/leitung/neu", {"name": "Mehrfach", "art": "provider", "standort": 1, "host": AMT, "benutzer": "konto5",
                                           "kennwort": os.environ["AMT_KENNWORT"], "mehrfach": 1, "orte": [einr.STANDORT_ID]})
    ln = next(x for x in ruf("GET", "/api/anlage")["leitungen"] if x["name"] == "Mehrfach")
    lid = ln["id"]
    a41 = {"name": s41["name"], "standort": s41["standort"]}
    check(ln["orte"] == [einr.STANDORT_ID], f"Orte der Leitung {ln['orte']}")

    def kontakte() -> list[str]:
        """Contacts von konto5 beim Amt, die der Standort (NAT, NETZ.40) angemeldet hat"""
        return re.findall(r"Contact:\s+konto5/(sip:\S+@" + re.escape(HOST_IP.rsplit(".", 1)[0]) + r"\.40:\S+)",
                          amt_befehl("pjsip show aor konto5"))

    def ort_setzen(notruf):
        ruf("PUT", f"/api/anlage/standort/{ort['id']}", {"name": ort["name"], "vorwahl": ort["vorwahl"], "notruf_leitung": notruf})
    try:
        ruf("PUT", "/api/anlage/anschluss/41", {**a41, "rufnummer": NR_MEHR, "leitung": lid})      # statt der eigenen, die P20 stehen lässt
        ort_setzen(None)
        warten(lambda: zustand(lid) == "angemeldet", f"Leitung: {zustand(lid)}", 60)
        warten(lambda: (z := proxy_log("Notrufweg")) and AMT in z[-1], "Proxy kennt die Leitung nicht", 100)
        check(not kontakte(), f"Standort schon mit Zentrale angemeldet: {kontakte()}")
        with notbetrieb():
            warten(kontakte, "Standort meldet die Leitung nicht beim Amt an", 45)
            k = kontakte()
            check(len(k) == 1 and ":5060" not in k[0], f"Anmeldung des Standorts (hinter NAT): {k}")
            check(s1.register() == 200, "LABs1 im Notbetrieb nicht angemeldet")
            vorher = len(gesehen())
            d = waehlen(s1, ECHO)
            g = gesehen()[vorher:]
            check(len(g) == 1 and g[0][0] == "+49" + ECHO[1:] and NR_MEHR in g[0][2] and g[0][3] == "konto5", f"hinaus: Amt sieht {g}")
            echo(d, "hinaus: ")
            st = (d.hold(), d.resume())
            check(st == (200, 200), f"Halten und Fortsetzen: {st} {d.routes} {d.target}")
            echo(d, "nach dem Halten: ")
            d.hangup()
            warten(lambda: amt_gespraeche() == 0, "Amt hat das Gespräch noch", 5)
            for wer in ("Amt", "Gerät"):
                ziel = re.sub(r"^sip:[^@]*@", f"sip:{NR_MEHR}@", kontakte()[0])
                amt(f"Action: Originate\r\nChannel: PJSIP/konto5/{ziel}\r\nApplication: Echo\r\nAsync: true\r\nTimeout: 20000\r\n"
                    "CallerID: <+491701234567>")
                r = s1.wait_incoming(10)
                check(r, "Anruf vom Amt klingelt nicht an 41")
                check("1701234567" in r.invite.header("from"), f"Anrufer {r.invite.header('from')}")
                r.answer()
                echo(r, "herein: ")
                if wer == "Amt":
                    amt_befehl("channel request hangup all")
                    check(r.wait_state("ended", 5), "Auflegen des Amts kommt nicht an")
                else:
                    r.hangup()
                warten(lambda: amt_gespraeche() == 0, "Amt hat das Gespräch noch", 5)
            vorher = len(gesehen())
            d = s1.call(NOTRUF_TEST)
            check(d.wait_state("up", 10), f"Notruf: {d.state} {d.status}")
            g = gesehen()[vorher:]
            check(len(g) == 1 and g[0][0] == NOTRUF_TEST and g[0][3] == "konto5", f"Notruf: Amt sieht {g}")
            d.hangup()
            warten(lambda: amt_gespraeche() == 0, "Amt hat den Notruf noch", 5)
        warten(lambda: not kontakte(), f"Standort bleibt angemeldet: {kontakte()}", 25)
        check(zustand(lid) == "angemeldet", f"Zentrale danach {zustand(lid)}")
    finally:
        ruf("PUT", "/api/anlage/anschluss/41", {**a41, "rufnummer": ""})       # samt NR_MEHR
        if s41["rufnummer"]:
            ruf("PUT", "/api/anlage/anschluss/41", {**a41, "rufnummer": s41["rufnummer"], "leitung": s41["leitung"]})
        elif s41["abgehend"]:
            ruf("PUT", "/api/anlage/anschluss/41", {**a41, "abgehend": s41["abgehend"]})
        ruf("DELETE", f"/api/anlage/leitung/{lid}")
        ort_setzen(ort["notruf_leitung"])
        warten(lambda: s1.register() == 200 and s1.letzte.header("server") == "Telrise-Server", "LABs1 nicht zurück", 70)


@scenario
def p10_faelschungen(lab):
    """Gerät an der Zentrale (LABc) fälscht Hinweise des Proxys: Path (403), X-Telrise-Quelle (wirkt nicht), line-Kürzel der
    Fritz!Box-Leitung mit Route-Parameter telrise-st/telrise-ln (nicht von-leitung, nicht zur Attrappe); line einer Leitung an
    der Zentrale (Amt) geht weiter"""
    leitungen_anlegen()
    lid = fritz_leitung()
    warten(lambda: zustand(lid) == "angemeldet", f"Fritz!Box-Leitung: {zustand(lid)}", 60)
    a, c = lab.phone("LABa"), lab.phone("LABc")
    pfad = f"Path: <sip:10.99.0.2;lr;received=sip:{STANDORT_NETZ}.20:5060>"
    st = c.register(zusatz=(pfad,))
    check(st == 403, f"REGISTER mit Path: {st} ({c.letzte.start if c.letzte else ''})")
    check(c.register() == 200, "LABc danach nicht angemeldet")
    # X-Telrise-Quelle mit der Adresse von LABa: die Zentrale nimmt trotzdem die echte (LABc ruft die Gruppe 30, LABa klingelt)
    d = c.call("30", extra=(f"X-Telrise-Quelle: {a.local_ip}:{a.port}",))
    ra = a.wait_incoming()
    check(ra, "LABa klingelt nicht: X-Telrise-Quelle hat gewirkt")
    check(not c.wait_incoming(1), "LABc klingelt beim eigenen Gruppenruf: X-Telrise-Quelle hat gewirkt")
    c.cancel(d)
    check(ra.wait_state("ended"), "LABa klingelt nach dem Abbruch weiter")
    # line-Kürzel der Fritz!Box (aus der Anmeldung bei der Attrappe) mit Route zum Standort
    # (nach P7 meldet sich Asterisk erst bei der nächsten Auffrischung wieder an)
    aor = "Action: Command\r\nCommand: pjsip show aor fritz1"
    warten(lambda: line_kuerzel(fritz(aor)), "Attrappe kennt kein line-Kürzel", 130)
    kuerzel = line_kuerzel(fritz(aor))
    vorher_f, vorher_log = len(fritz_gesehen()), len(zentrale_log("Parameter line"))
    for ziel in ("x", "0301234567"):
        d = c.call(f"{ziel}@{HOST_IP}:5080;line={kuerzel}",
                   extra=(f"Route: <sip:{HOST_IP}:5062;lr;telrise-st={einr.STANDORT_ID};telrise-ln={lid}>",))
        ende = time.time() + 8
        while d.state not in ("ended", "up") and time.time() < ende:
            kanaele = anlage_befehl("core show channels concise")
            check(f"PJSIP/leitung-{lid}-" not in kanaele, f"{ziel}: Kanal der Fritz!Box-Leitung in Asterisk")
            time.sleep(0.2)
        if d.state == "up":
            d.hangup()
        check(d.state in ("ended", "up") or d.wait_state("ended", 2), f"{ziel}: keine Antwort ({d.state})")
    check(len(fritz_gesehen()) == vorher_f, "gefälschter Anruf kam bei der Attrappe an")
    check(len(zentrale_log("Parameter line")) >= vorher_log + 2, "Zentrale hat den line-Parameter nicht entfernt")
    # Gerät am Standort fälscht außerhalb des Notbetriebs die Route eines Gesprächs im Notbetrieb (telrise-nb, ohne bzw.
    # mit falschem Prüfwert): der Proxy schickt die Anfrage nicht direkt an ein anderes Gerät im LAN
    s1, s3 = lab.phone("LABs1"), lab.phone("LABs3")
    for wert in ("1", "0123456789abcdef"):
        f = Dialog(s1, f"faelschung-{wert}-{time.time_ns()}")
        f.remote_tag, f.target = "faelschung", f"sip:21@{s3.local_ip}:{s3.port}"
        f.local_uri, f.remote_uri = f"<sip:41@{DOMAIN}>", f"<sip:21@{DOMAIN}>"
        f.routes = [f"<sip:{PROXY[0]};lr;telrise-nb={wert}>"]
        r = s1.in_dialog(f, "MESSAGE", body=f"telrise-nb={wert}")
        f._set("ended")
        time.sleep(0.5)
        check(f"telrise-nb={wert}" not in s3.texte, f"Route mit telrise-nb={wert} wirkt: LABs3 bekam die Nachricht ({r.start})")
    # Leitung an der Zentrale (Amt, ohne Proxy): ihr Anruf mit line landet weiter im Kontext von-leitung-1
    amt_ruft(NR1)
    r = a.wait_incoming(10)
    check(r, "Anruf vom Amt klingelt nicht an 21")
    kanal = next((z.removeprefix("Output: ").split("!")[0] for z in anlage_befehl("core show channels concise").splitlines()
                  if z.removeprefix("Output: ").startswith("PJSIP/leitung-1-")), "")
    check(kanal, "kein Kanal der Leitung 1 in Asterisk")
    check(ami("Getvar", Channel=kanal, Variable="LEITUNG").get("Value", "") == "1", "Amt nicht über von-leitung-1")
    r.answer()
    echo(r, "Amt: ")
    r.hangup()


@scenario
def p11_neustart_zentrale(lab):
    """Kamailio der Zentrale startet neu, die Anmeldungen über den Proxy (Path) bleiben: LABc -> LABs1 klingelt"""
    s1, c = lab.phone("LABs1"), lab.phone("LABc")
    vorher = kamailio_rpc("core.uptime")["uptime"]
    print("KAMAILIONEU", flush=True)

    def neu():
        try:
            return kamailio_rpc("core.uptime")["uptime"] < vorher
        except OSError:
            return False
    warten(neu, "Kamailio der Zentrale startet nicht neu", 60)
    time.sleep(1)
    d1, d2 = connect(c, s1)
    hoeren_sich(d1, d2, "nach dem Neustart: ")
    d1.hangup()


@scenario
def p12_gleiche_adresse_zwei_standorte(lab):
    """Gleiche ip:port an zwei Standorten (LABa direkt an der Zentrale, LABs3 über den Proxy, beide 21): keine
    Verwechslung bei Gruppenruf, Hinweis-Ruf, Abbruch-Push und Bereinigung"""
    prid = "cd" * 32
    port = 15060
    s3 = lab.phone("LABs3", port=port, teilen=True, verbinden=PROXY)
    a = lab.phone("LABa", app=f";telrise-srtp=1;pn-provider=apns;pn-prid={prid}:voip;pn-param=TEAM.app.voip",
                  local_ip=f"{STANDORT_NETZ}.20", port=port, teilen=True, verbinden=(HOST_IP, 5062))
    c = lab.phone("LABc")
    check(s3.register() == 200, "LABs3 nach der Anmeldung von LABa nicht mehr anmeldbar")
    # Gruppe 30 (21, 22) von LABa: LABs3 klingelt (SELBST trifft nur LABa)
    d = a.call("30")
    r = s3.wait_incoming()
    check(r, "LABs3 klingelt beim Gruppenruf von LABa nicht")
    check(not a.wait_incoming(0.5), "LABa klingelt beim eigenen Gruppenruf")
    d.hangup()
    check(r.wait_state("ended"), "LABs3 klingelt weiter")
    while not c.incoming.empty():           # LABc (22) gehört zur Gruppe 30 und hat mitgeklingelt
        c.incoming.get()
    # Bereinigung: neue Anmeldung je einer Seite löscht die andere nicht
    for wer in (a, s3, a):
        check(wer.register() == 200, f"{wer.device} nicht angemeldet")
    # LABc ruft 21: beide klingeln, LABs3 nimmt an -> Abbruch-Push an LABa
    dc = c.call("21")
    r, ra = s3.wait_incoming(), a.wait_incoming()
    check(r and ra, f"nach erneuter Anmeldung klingeln nicht beide (LABs3 {bool(r)}, LABa {bool(ra)})")
    r.answer()
    check(dc.wait_state("up"), f"nicht verbunden ({dc.state}, {dc.status})")
    check(ra.wait_state("ended", 2), "LABa klingelt weiter")
    hoeren_sich(dc, r)
    warten(lambda: zentrale_log(f"Abbruch-Push an {prid[:12]}"), "kein Abbruch-Push an LABa", 10)
    dc.hangup()
    # LABc ruft 21, LABa nimmt an und hält: LABs3 (Tischtelefon) bekommt den Hinweis-Ruf
    dc = c.call("21")
    r, ra = s3.wait_incoming(), a.wait_incoming()
    check(r and ra, "beim zweiten Anruf klingeln nicht beide")
    ra.answer()
    check(r.wait_state("ended", 2), "LABs3 klingelt nach dem Annehmen weiter")
    halten(ra)
    h = s3.wait_incoming(6)
    check(h and "Gehalten" in h.invite.header("from"), "LABs3 bekommt keinen Hinweis-Ruf")
    check(a.incoming.empty(), "LABa bekommt den Hinweis-Ruf selbst")
    h.answer()
    uebernommen(h, ra, dc)
    dc.hangup()


@scenario
def p13_tunnel_ohne_quelle(lab):
    """Neue Anfrage aus dem Tunnel ohne X-Telrise-Quelle: 403 von der Zentrale"""
    datei = STANDORT_WG / "anfrage"
    datei.unlink(missing_ok=True)
    print("TUNNELANFRAGE", flush=True)
    warten(datei.exists, "los.sh beantwortet TUNNELANFRAGE nicht", 20)
    antwort = datei.read_text().strip()
    check(antwort.startswith("SIP/2.0 403"), f"Antwort: {antwort!r}")
    return f"ok, {antwort}"


def rtp_standort() -> dict:
    """Sitzungen in rtpengine des Standorts: offen (ng list), angelegt/freigegeben laut Protokoll (los.sh)"""
    datei = STANDORT_WG / "rtp"
    datei.unlink(missing_ok=True)
    print("RTPZAEHLER", flush=True)
    warten(datei.exists, "los.sh beantwortet RTPZAEHLER nicht", 15)
    return dict(z.split("=", 1) for z in datei.read_text().split() if "=" in z)


@scenario
def p14_abgebrochene_anrufe(lab):
    """36 Anrufe über den Proxy ohne Annahme (abgebrochen an beide Geräte der 41, abgelehnt mit 486, vom Standort
    abgebrochen): rtpengine des Standorts gibt jede Sitzung frei, danach hat ein Gespräch am Standort noch Ton
    (Portbereich der Testanlage 41000-41099 wäre sonst nach etwa 25 Anrufen voll)"""
    s1, s2, c = lab.phone("LABs1"), lab.phone("LABs2"), lab.phone("LABc")
    vorher = rtp_standort()
    for i in range(12):
        start = time.time()
        # Zentrale ruft beide Geräte der 41 am Standort (zwei Zweige, eine Call-ID), LABc legt auf
        d = c.call("41")
        r1, r2 = s1.wait_incoming(), s2.wait_incoming()
        check(r1 and r2, f"Anruf {i}: nicht beide klingeln")
        c.cancel(d)
        check(r1.wait_state("ended") and r2.wait_state("ended"), f"Anruf {i}: klingelt nach CANCEL weiter")
        # LABs1 ruft LABc, LABc lehnt ab
        d = s1.call("22")
        r = c.wait_incoming()
        check(r, f"Anruf {i}: LABc klingelt nicht")
        r.reject(486, "Besetzt")
        check(d.wait_state("ended"), f"Anruf {i}: LABs1 bekommt die Ablehnung nicht ({d.state})")
        # LABs1 ruft LABc und legt vor dem Annehmen auf
        d = s1.call("22")
        r = c.wait_incoming()
        check(r, f"Anruf {i}: LABc klingelt nicht (zweiter)")
        s1.cancel(d)
        check(r.wait_state("ended"), f"Anruf {i}: LABc klingelt nach CANCEL weiter")
        time.sleep(max(0.0, start + 2.5 - time.time()))   # delete-delay 5 s: höchstens 6 Anrufe gleichzeitig belegt
    time.sleep(7)
    nachher = rtp_standort()
    check(nachher["offen"] == "0", f"rtpengine des Standorts hält noch {nachher['offen']} Sitzungen: {nachher.get('ids')}")
    # Freigegeben kann mehr sein: Sitzungen früherer Abläufe, die beim Start noch auf das Löschen warteten (5 s)
    angelegt = int(nachher["angelegt"]) - int(vorher["angelegt"])
    freigegeben = int(nachher["freigegeben"]) - int(vorher["freigegeben"])
    check(angelegt >= 36 and freigegeben >= angelegt, f"angelegt {angelegt}, freigegeben {freigegeben}")
    # Zwei Zweige einer Call-ID: LABs1 lehnt ab, LABs2 klingelt weiter und nimmt an - die Sitzung bleibt
    d = c.call("41")
    r1, r2 = s1.wait_incoming(), s2.wait_incoming()
    check(r1 and r2, "nicht beide klingeln")
    r1.reject(486, "Besetzt")
    time.sleep(1)
    check(r2.state == "ringing", f"LABs2 nach Ablehnung durch LABs1: {r2.state}")
    r2.answer()
    check(d.wait_state("up"), f"nicht verbunden ({d.state}, {d.status})")
    hoeren_sich(d, r2, "LABs2 nach Ablehnung durch LABs1: ")
    proxy_von(r2, "LABs2")
    d.hangup()
    check(r2.wait_state("ended"), "LABs2 spricht nach dem Auflegen weiter")
    d1, d2 = connect(c, s1)
    hoeren_sich(d1, d2, "nach 36 Abbrüchen: ")
    proxy_von(d2, "LABs1")
    d1.hangup()
    check(d2.wait_state("ended"), "LABs1 spricht nach dem Auflegen weiter")
    # vom Standort hinaus (erst 407 von der Zentrale, dann mit Kennwort), angenommen, aufgelegt
    d1, d2 = connect(s1, c)
    hoeren_sich(d1, d2, "LABs1 ruft an: ")
    d1.hangup()
    check(d2.wait_state("ended"), "LABc spricht nach dem Auflegen weiter")
    time.sleep(7)
    zuletzt = rtp_standort()
    check(zuletzt["offen"] == "0", f"nach den Gesprächen hält rtpengine des Standorts {zuletzt['offen']} Sitzungen")
    return f"ok, {angelegt} angelegt, {freigegeben} freigegeben, offen {zuletzt['offen']}"


@scenario
def p15_line_im_to(lab):
    """line-Kürzel der Fritz!Box-Leitung nur im To (R-URI ohne line, an FRITZ_NR): Kamailio der Zentrale lehnt mit 403
    ab, von einem Gerät an der Zentrale (LABc) und von einem Gerät am Standort über den Proxy (LABs3); kein Kanal der
    Leitung (sonst liefe der Anruf im Kontext von-leitung-<id> zu 41). Ein echter Anruf der Fritz!Box (To mit Kürzel)
    geht danach weiter."""
    leitungen_anlegen()
    lid = fritz_leitung()
    warten(lambda: zustand(lid) == "angemeldet", f"Fritz!Box-Leitung: {zustand(lid)}", 60)
    aor = "Action: Command\r\nCommand: pjsip show aor fritz1"
    warten(lambda: line_kuerzel(fritz(aor)), "Attrappe kennt kein line-Kürzel", 130)
    k = line_kuerzel(fritz(aor))
    s1, s3, c = lab.phone("LABs1"), lab.phone("LABs3"), lab.phone("LABc")
    vorher = len(zentrale_log("Parameter line im To"))
    for p in (c, s3):
        line_im_to(p, einr.FRITZ_NR, f"sip:fritz1@{PROXY[0]}:5060;line={k}", lid, s1, p.device)
    check(len(zentrale_log("Parameter line im To")) >= vorher + 2, "Zentrale meldet die Ablehnung nicht")
    fritz(f"Action: Originate\r\nChannel: PJSIP/fritz1@fritz1\r\nApplication: Echo\r\nAsync: true\r\n"
          "Timeout: 20000\r\nCallerID: <01701234567>")
    r = s1.wait_incoming(10)
    check(r, "Anruf von der Fritz!Box klingelt nicht an 41")
    check(leitungskanal(lid), f"Anruf der Fritz!Box ohne Kanal der Leitung {lid}")
    r.answer()
    echo(r, "Fritz!Box herein: ")
    r.hangup()


@scenario
def p16_fritz_legt_auf(lab):
    """Fritz!Box am Standort ruft an und legt vor dem Annehmen auf: Das CANCEL kommt über den Proxy (tm baut es ohne
    X-Telrise-Leitung, der To trägt das Kürzel) und muss an der Zentrale durchgehen, LABs1 hört auf zu klingeln"""
    leitungen_anlegen()
    lid = fritz_leitung()
    warten(lambda: zustand(lid) == "angemeldet", f"Fritz!Box-Leitung: {zustand(lid)}", 60)
    s1 = lab.phone("LABs1")
    fritz(f"Action: Originate\r\nChannel: PJSIP/fritz1@fritz1\r\nApplication: Echo\r\nAsync: true\r\n"
          "Timeout: 20000\r\nCallerID: <01701234567>")
    ruf_abgebrochen(s1, lid, lambda: fritz("Action: Command\r\nCommand: channel request hangup all"),
                    "Fritz!Box legt auf")


@scenario
def p17_leitung_vom_falschen_standort(lab):
    """Anfrage aus dem Tunnel (Quelle = Tunneladresse des Proxys) gibt sich mit X-Telrise-Leitung und line-Kürzel als
    Leitung an der Zentrale (Amt, Leitung 1) aus: 403 von der Zentrale, kein Kanal der Leitung, beim Amt kommt nichts
    an; das Protokoll nennt Standort und Leitung, nicht das Kürzel. Gegenprobe: P5 (Fritz!Box am Standort)"""
    leitungen_anlegen()
    warten(lambda: line_kuerzel(amt_befehl("pjsip show aor konto1")), "Amt kennt kein line-Kürzel von konto1", 30)
    k = line_kuerzel(amt_befehl("pjsip show aor konto1"))
    a = lab.phone("LABa")                        # 21: Ziel von NR1, klänge der Anruf im Kontext von-leitung-1
    vorher_amt, vorher_log = len(gesehen()), len(zentrale_log("gehört nicht zu Standort"))
    asterisk = os.environ["ASTERISK"]
    (STANDORT_WG / "anfrage.ein").write_text(json.dumps({
        "ruri": f"sip:{NR1}@{asterisk}:5080;line={k}", "to": f"<sip:{NR1}@{asterisk}:5080>",
        "kopf": [f"X-Telrise-Quelle: {STANDORT_NETZ}.20:5060", "X-Telrise-Leitung: 1"]}))
    antwort = los_sh("TUNNELANFRAGE", "anfrage", 30).strip()
    r = a.wait_incoming(2)
    kanal = leitungskanal(1)
    if r:
        r.reject(486, "Besetzt")
    check(antwort == "SIP/2.0 403 Leitung gehört nicht zu diesem Standort", f"Antwort: {antwort!r}")
    check(not kanal and not r, f"Kanal {kanal!r}, LABa klingelt: {bool(r)}")
    check(len(gesehen()) == vorher_amt, f"beim Amt angekommen: {gesehen()[vorher_amt:]}")
    zeilen = zentrale_log("gehört nicht zu Standort")
    check(len(zeilen) > vorher_log and f"Leitung 1 gehört nicht zu Standort {einr.STANDORT_ID}" in zeilen[-1],
          f"Protokoll der Zentrale: {zeilen[-1:]}")
    check(k not in zeilen[-1], "Kürzel im Protokoll")
    return f"ok, {antwort}"


@scenario
def a18_leitung_am_standort_nur_von_kamailio(lab):
    """Fremdes Gerät (Weiterleitung `fremd`, eigene Adresse) schickt ein INVITE direkt an Asterisk (ASTERISK:5080, nur
    im Docker-Netz; HOST_IP:5080 gehört seit Task 6b Kamailio) mit dem
    line-Kürzel der Fritz!Box-Leitung am Standort: Asterisk erkennt die Leitung, lehnt aber nach der acl ab (403 oder
    401), kein Kanal der Leitung, nichts bei der Attrappe, keine Antwort mit Ton. Gegenprobe: echter Anruf der Fritz!Box
    über Kamailio klingelt weiter (P5, P7, P15 laufen danach grün)"""
    leitungen_anlegen()
    lid = fritz_leitung()
    warten(lambda: zustand(lid) == "angemeldet", f"Fritz!Box-Leitung: {zustand(lid)}", 60)
    aor = "Action: Command\r\nCommand: pjsip show aor fritz1"
    warten(lambda: line_kuerzel(fritz(aor)), "Attrappe kennt kein line-Kürzel", 130)
    k = line_kuerzel(fritz(aor))
    s1 = lab.phone("LABs1")
    vorher = len(fritz_gesehen())
    nummer, kennwort = DEVICES["LABc"]
    p = Phone("LABc", nummer, kennwort, (FREMD, 5099), DOMAIN, HOST_IP, 0, 0x55)     # fremde Adresse, an Kamailio vorbei
    stati = []
    try:
        for ziel in (einr.FRITZ_NR, "0301234567"):
            d = p.call(f"{ziel}@{os.environ['ASTERISK']}:5080;line={k}")
            ende = time.time() + 8
            while d.state not in ("ended", "up") and time.time() < ende:
                check(not leitungskanal(lid), f"{ziel}: Kanal der Leitung {lid}")
                time.sleep(0.2)
            if d.state == "up":
                d.hangup()
            check(d.state == "ended" and d.status in (401, 403), f"{ziel}: Status {d.status} ({d.antwort}) statt 401/403")
            stati.append(d.status)
    finally:
        p.running = False
        p.sock.close()
    check(not s1.wait_incoming(1), "LABs1 klingelt beim direkten Anruf")
    check(len(fritz_gesehen()) == vorher, "direkter Anruf kam bei der Attrappe an")
    # Gegenprobe: Anruf der Fritz!Box über Kamailio klingelt
    fritz("Action: Originate\r\nChannel: PJSIP/fritz1@fritz1\r\nApplication: Echo\r\nAsync: true\r\n"
          "Timeout: 20000\r\nCallerID: <01701234567>")
    r = s1.wait_incoming(10)
    check(r, "Anruf der Fritz!Box über Kamailio klingelt nicht an 41")
    check(leitungskanal(lid), f"kein Kanal der Leitung {lid}")
    r.answer()
    echo(r, "Fritz!Box herein: ")
    r.hangup()
    return f"ok, direkt {stati}"


def fremd_ruft(port: int, uri: str, lid: int, extra: tuple = ()) -> int:
    """LABc über die Weiterleitung `fremd` (eigene Adresse): 5099 -> ASTERISK:5080, 5098 -> ASTERISK:5082,
    5097 -> HOST_IP:5080 (Kamailio). Nie ein Kanal der Leitung lid; Ergebnis: Status (408 = keine Antwort)"""
    nummer, kennwort = DEVICES["LABc"]
    p = Phone("LABc", nummer, kennwort, (FREMD, port), DOMAIN, HOST_IP, 0, 0x55)
    try:
        d = p.call(uri, extra=extra)
        ende = time.time() + 8
        while d.state not in ("ended", "up") and time.time() < ende:
            check(not leitungskanal(lid), f"{uri} über {port}: Kanal der Leitung {lid}")
            time.sleep(0.2)
        if d.state == "up":
            d.hangup()
        check(d.state != "up", f"{uri} über {port}: angenommen")
        return d.status or 408
    finally:
        p.running = False
        p.sock.close()


@amtslauf
def a19_leitung_nur_ueber_kamailio(lab):
    """Leitungen nach draußen gehen über Kamailio (HOST_IP:5080), Asterisk ist nur im Docker-Netz. Fremdes Gerät mit
    dem line-Kürzel von Leitung 1 direkt an Asterisk (5082 und 5080): kein Kanal, nichts klingelt. An Kamailio von
    falscher Adresse: 403 „Leitung unbekannt“, Kürzel nicht im Protokoll. Ohne line: 403. Gegenprobe: Anruf des Amts
    klingelt an 21, Leitung 1 ist beim Amt unter HOST_IP:5080 angemeldet"""
    a = lab.phone("LABa")
    aor = amt_befehl("pjsip show aor konto1")
    k = line_kuerzel(aor)
    check(k, "Amt kennt kein line-Kürzel von konto1")
    check(re.search(rf"\bcontact\s*:\s*sip:konto1@{re.escape(HOST_IP)}:5080;line=", aor),
          f"Leitung 1 nicht unter {HOST_IP}:5080 angemeldet: {aor!r}")
    asterisk, vorher_amt = os.environ["ASTERISK"], len(gesehen())
    stati = {}
    for port, host in ((5098, f"{asterisk}:5082"), (5099, f"{asterisk}:5080")):
        s = fremd_ruft(port, f"{NR1}@{host};line={k}", 1)
        check(s in (401, 403, 408), f"direkt an {host}: Status {s}")
        stati[host] = s
    vorher_log = len(zentrale_log("Leitung 1 angemeldet über"))
    s = fremd_ruft(5097, f"{NR1}@{HOST_IP}:5080;line={k}", 1)
    check(s == 403, f"an Kamailio mit Kürzel von fremder Adresse: Status {s} statt 403")
    zeilen = zentrale_log("Leitung 1 angemeldet über")
    check(len(zeilen) > vorher_log and f"von {FREMD}:" in zeilen[-1], f"Protokoll: {zeilen[-1:]}")
    check(all(k not in z for z in zentrale_log("")), "Kürzel im Protokoll von Kamailio")
    s = fremd_ruft(5097, f"{NR1}@{HOST_IP}:5080", 1)
    check(s == 403, f"an Kamailio ohne Kürzel: Status {s} statt 403")
    check(not a.wait_incoming(1), "LABa klingelt beim fremden Anruf")
    check(len(gesehen()) == vorher_amt, f"beim Amt angekommen: {gesehen()[vorher_amt:]}")
    amt_ruft()
    r = a.wait_incoming(10)
    check(r, "Anruf des Amts über Kamailio klingelt nicht an 21")
    check("sip:+491701234567@" in r.invite.header("from"), f"Anrufer: {r.invite.header('from')}")
    r.answer()
    echo(r, "Amt herein: ")
    r.hangup()
    return f"ok, direkt {stati}, Kamailio 403"


@amtslauf
def a21_leitung_anmeldung_dauer_und_ohne_kuerzel(lab):
    """Leitung 1 ist beim Amt für 900 s angemeldet (mehr als die alten 600 s in Kamailio). Kamailio startet neu: das
    Kürzel gilt weiter (htable auf der Platte), der Anruf des Amts klingelt an 21, ohne neue Anmeldung. Anruf ohne
    line von der Adresse der Anmeldung: Beide Leitungen sind am selben Amt angemeldet, also mehrdeutig -> 403 ohne
    fail2ban. Leitung 2 zieht weg (Markierung gelöscht wie nach Ablauf): derselbe Anruf ohne line klingelt an 21"""
    a = lab.phone("LABa")

    def ablauf_amt():
        """Ablauf der Anmeldung von konto1 beim Amt (Registrar in der AstDB)"""
        x = re.search(r'contact/konto1;.*"expiration_time":"(\d+)"', amt_befehl("database show registrar/contact"))
        return x[1] if x else ""

    def rest_amt():
        x = re.search(r"(\d+)", ablauf_amt())
        return x, (int(x[1]) - int(time.time()) if x else 0)

    ablauf, rest = rest_amt()
    frisch = ""
    if rest <= 600:
        # im vollen Lauf liegt die letzte Anmeldung oft schon Minuten zurück: frisch anmelden, damit sicher mehr als
        # die alten 600 s übrig sind (Asterisk frischt sonst erst kurz vor Ablauf der 900 s auf)
        alt = ablauf_amt()
        ami("Command", Command="pjsip send register leitung-1")
        warten(lambda: ablauf_amt() not in ("", alt), "Leitung 1 meldet sich beim Amt nicht neu an", 30)
        ablauf, rest = rest_amt()
        frisch = " (vorher frisch angemeldet)"
    check(rest > 600, f"Amt gewährt nicht mehr als 600 s (noch {rest} s)")
    vorher = kamailio_rpc("core.uptime")["uptime"]
    print("KAMAILIONEU", flush=True)

    def neu():
        try:
            return kamailio_rpc("core.uptime")["uptime"] < vorher
        except OSError:
            return False
    warten(neu, "Kamailio startet nicht neu", 60)
    time.sleep(1)
    amt_ruft()
    r = a.wait_incoming(10)
    check(r, "nach dem Neustart von Kamailio klingelt der Anruf des Amts nicht (Kürzel vergessen)")
    r.answer()
    echo(r, "nach Neustart: ")
    r.hangup()
    check(ablauf_amt() == ablauf[1], "Asterisk hat sich zwischendurch neu angemeldet, Test ohne Aussage")
    warten(lambda: amt_gespraeche() == 0, "beim Amt läuft noch ein Gespräch")
    # ohne line von der Adresse der Anmeldungen: zwei Leitungen dort -> mehrdeutig
    vorher_log = len(zentrale_log("mehreren Leitungen"))
    amt_ruft(konto="trunk")
    check(not a.wait_incoming(3), "LABa klingelt beim mehrdeutigen Anruf ohne line")
    zeilen = zentrale_log("mehreren Leitungen")
    check(len(zeilen) > vorher_log and f"von {AMT}:" in zeilen[-1], f"Protokoll: {zeilen[-1:]}")
    check(not any("F2B" in z and AMT in z for z in zentrale_log("")), "fail2ban zählt gegen das Amt")
    warten(lambda: amt_gespraeche() == 0, "beim Amt läuft noch ein Gespräch")
    try:
        leitung(2, host=FREMD)
        warten(lambda: zustand(2) != "angemeldet", "Leitung 2 bleibt angemeldet", 30)
        kamailio_rpc("htable.delete", "lr", f"m={AMT}")
        amt_ruft(konto="trunk")
        r = a.wait_incoming(10)
        check(r, "Anruf ohne line von der Adresse der Anmeldung klingelt nicht an 21")
        check("sip:+491701234567@" in r.invite.header("from"), f"Anrufer: {r.invite.header('from')}")
        r.answer()
        echo(r, "ohne line: ")
        r.hangup()
    finally:
        leitung(2, host=AMT)
    return f"ok, Amt gewährt noch {rest} s{frisch}, Neustart, ohne line"


@amtslauf
def a22_leitung_ablauf_aus_eigenem_contact(lab):
    """Leitung 2 meldet sich bei einem Anbieter an, der in der 200 mehrere Bindungen nennt (Attrappe in fremd.py,
    Port 5096): erste Contact-Kopfzeile fremd mit 60 s, zweite mit der eigenen Bindung (4000 s) und dahinter einer
    fremden (70 s). Kamailio nimmt die Ablaufzeit aus dem Contact mit dem eigenen Kürzel, nicht aus der ersten
    Kopfzeile und nicht die letzte Angabe einer Kopfzeile"""
    muster = f"Leitung 2 bei {FREMD} angemeldet"
    vorher = len(zentrale_log(muster))
    try:
        leitung(2, host=FREMD, port=5096)
        ende = time.time() + 45
        while len(zeilen := zentrale_log(muster)) <= vorher:
            check(time.time() < ende, "Leitung 2 meldet sich bei der Attrappe nicht an")
            time.sleep(2)
        check("für 4000 s, gilt in Kamailio 4600 s" in zeilen[-1], f"Ablaufzeit nicht aus dem eigenen Contact: {zeilen[-1]}")
    finally:
        leitung(2, host=AMT, port=5060)
    warten(lambda: zustand(2) == "angemeldet", "Leitung 2 meldet sich beim Amt nicht wieder an", 45)
    return "ok, 4000 s aus dem eigenen Contact (fremde 60/70 s übergangen)"


@amtslauf
def a20_leitung_ohne_anmeldung(lab):
    """Leitung 2 ohne Anmeldung: Kamailio erkennt sie an der Adresse des Amts (Datei leitungen von telrise, htable lip)
    und nennt sie Asterisk in X-Telrise-Amt-Leitung. Amt ruft über `trunk` (ohne line) NR2 an: Gruppe 30 klingelt,
    Anrufer richtig. 21 wählt über Leitung 2: das Amt sieht den Zugang trunk. Dieselbe Kopfzeile von einem fremden
    Gerät direkt an Asterisk: kein Kanal. Danach Leitung 2 wieder mit Anmeldung"""
    a, b, c = lab.phone("LABa"), lab.phone("LABb"), lab.phone("LABc")
    try:
        leitung(2, anmelden=0, benutzer="")
        warten(lambda: zustand(2) == "ohne Anmeldung", f"Leitung 2 ohne Anmeldung: {zustand(2)}", 90)
        time.sleep(22)                             # Kamailio liest die Datei leitungen alle 20 s
        s = fremd_ruft(5099, f"{NR2}@{os.environ['ASTERISK']}:5080", 2, extra=("X-Telrise-Amt-Leitung: 2",))
        check(s in (401, 403, 408), f"Kopfzeile direkt an Asterisk: Status {s}")
        check(not c.wait_incoming(1), "Gruppe klingelt beim fremden Anruf")
        amt_ruft(NR2, "trunk", "01701234567")
        ra, rb, rc = a.wait_incoming(10), b.wait_incoming(5), c.wait_incoming(5)
        check(ra and rb and rc, "die Gruppe klingelt nicht beim Anruf über die Leitung ohne Anmeldung")
        check("sip:+491701234567@" in rc.invite.header("from"), f"Anrufer: {rc.invite.header('from')}")
        check(leitungskanal(2), "kein Kanal der Leitung 2")
        rc.answer()
        echo(rc, "Amt herein ohne Anmeldung: ")
        rc.hangup()
        for x in (ra, rb):
            x.hangup()
        warten(lambda: amt_gespraeche() == 0, "das Amt hat das Gespräch noch", 5)
        abgehend_21(NR2)
        d = waehlen(a, ECHO)
        g = gesehen()[-1]
        check(g[3] == "trunk", f"Amt sieht {g}")
        echo(d, "hinaus ohne Anmeldung: ")
        d.hangup()
    finally:
        leitung(2, anmelden=1, benutzer="konto2", kennwort=os.environ["AMT_KENNWORT"])
        abgehend_21(NR1)
    warten(lambda: zustand(2) == "angemeldet", f"Leitung 2 meldet sich nicht wieder an: {zustand(2)}", 45)
    return "ok, herein und hinaus über trunk"


def los_sh(befehl: str, datei: str, sekunden: float = 60) -> str:
    """Befehl an los.sh, das nach getaner Arbeit datei im Volume von standort-wg ablegt; Ergebnis: ihr Inhalt"""
    pfad = STANDORT_WG / datei
    pfad.unlink(missing_ok=True)
    print(befehl, flush=True)
    warten(pfad.exists, f"los.sh beantwortet {befehl} nicht", sekunden)
    return pfad.read_text()


def schluessel_werte(text: str) -> dict:
    return dict(z.split("=", 1) for z in text.split() if "=" in z)


@scenario
def p18_wg_neu_erzeugt(lab):
    """Dienst wg der Zentrale wird neu erzeugt (Update, Einstellung, Agent): telrise-wg bleibt, kein Notbetrieb, das
    Gespräch hat weiter Ton, ein neuer Anruf klingelt. Danach ein telrise-wg ohne Schlüssel (Rest eines abgebrochenen
    Starts): wg räumt es weg und läuft, keine Neustartschleife, der Tunnel steht wieder"""
    s1, c = lab.phone("LABs1"), lab.phone("LABc")
    tunnel_wird("ok", 30)
    vorher = len(proxy_log("Zentrale nicht erreichbar"))
    d1, d2 = connect(s1, c)
    hoeren_sich(d1, d2, "vor dem Neuerzeugen: ")
    los_sh("WGNEU", "wgneu", 90)
    ende = time.time() + 30
    while time.time() < ende:
        check(len(proxy_log("Zentrale nicht erreichbar")) == vorher, "Proxy im Notbetrieb nach dem Neuerzeugen von wg")
        time.sleep(3)
    hoeren_sich(d1, d2, "nach dem Neuerzeugen: ")
    d1.hangup()
    check(d2.wait_state("ended"), "LABc spricht nach dem Auflegen weiter")
    d3, d4 = connect(c, s1)
    hoeren_sich(d3, d4, "neuer Anruf: ")
    d3.hangup()
    z = schluessel_werte(los_sh("WGREST", "wgrest", 90))
    check(z.get("rest") == "ok", f"telrise-wg ohne Schlüssel nicht angelegt ({z})")
    time.sleep(20)
    z = schluessel_werte(los_sh("WGZUSTAND", "wgzustand"))
    check(z.get("status") == "running" and z.get("neustarts") == "0", f"wg nach dem Rest: {z}")
    tunnel_wird("ok", 30)
    return "ok, kein Notbetrieb, Rest weggeräumt"


@scenario
def p19_nur_sip_und_rtp_im_tunnel(lab):
    """Im Tunnel nur SIP (TCP 5060) und RTP: aus dem Standort TCP 10.99.0.1:5060 offen, TCP 8080 und UDP 5080 ohne
    Antwort; kein Weg über 10.99.0.1 in das Docker-Netz der Zentrale (nichts weitergeleitet); von der Zentrale
    zum Proxy TCP 5060 offen, TCP 22 ohne Antwort"""
    tunnel_wird("ok", 30)
    z = schluessel_werte(los_sh("TUNNELPROBE", "probe", 90))
    soll = {"st_tcp5060": "offen", "st_tcp8080": "zeit", "st_udp5080": "zeit", "fw_ping": "fehler",
            "fw_weiter": "0", "ze_tcp5060": "offen", "ze_tcp22": "zeit"}
    falsch = {k: z.get(k) for k, v in soll.items() if z.get(k) != v}
    # sonst prüft fw_weiter nichts: die Pakete müssen an der Zentrale angekommen sein
    if z.get("fw_an", "0") in ("0", ""):
        falsch["fw_an"] = z.get("fw_an")
    check(not falsch, f"Tunnel: {falsch} (soll {soll}, alles {z})")
    return "ok, " + " ".join(f"{k}={v}" for k, v in sorted(z.items()))


# ---------- Besetztanzeige (Abläufe B): Zustand je Anschluss aus Asterisk, Kamailio und Kalender ----------

def pz(ext: str = "23") -> dict[str, dict]:
    """Liste der Kollegen, wie die Apps sie holen (/client/v1/praesenz), nach Nummer"""
    return {k["nummer"]: k for k in ruf("GET", f"/client/v1/praesenz?ext={ext}", schluessel=KEY)["kollegen"]}


def pz_ist(nr: str, soll: str, ext: str = "", sekunden: float = 10) -> None:
    ext = ext or ("22" if nr == "23" else "23")
    ende = time.time() + sekunden
    while True:
        z = pz(ext).get(nr, {}).get("zustand")
        if z == soll:
            return
        check(time.time() < ende, f"{nr} aus Sicht von {ext}: {z!r} statt {soll!r}")
        time.sleep(0.2)


def pz_alle_frei() -> None:
    """Frisch eingerichtete Anschlüsse erscheinen binnen 60 s (Zwischenspeicher der Anschlussliste)"""
    for n in ("21", "22", "23"):
        pz_ist(n, "frei", sekunden=75)


@scenario
def b1_anruf(lab):
    """21 ruft 22: 22 klingelt, 21 spricht; nach dem Annehmen sprechen beide; nach dem Auflegen frei. Der Long-Poll
    mit praesenz=<Stand> endet beim Klingeln vor Ablauf, einer ohne den Parameter nicht"""
    a, c = lab.phone("LABa"), lab.phone("LABc")
    pz_alle_frei()
    stand = ruf("GET", "/client/v1/praesenz?ext=23", schluessel=KEY)["stand"]
    ergebnis: dict = {}

    def poll(name: str, pfad: str) -> None:
        t0 = time.time()
        ergebnis[name] = (ruf("GET", pfad, schluessel=KEY), time.time() - t0)
    last = events(0, 0)["last"]
    ts = [threading.Thread(target=poll, args=("neu", f"/client/v1/events?ext=23&since={last}&wait=15&praesenz={stand}")),
          threading.Thread(target=poll, args=("alt", f"/client/v1/events?ext=23&since={last}&wait=4"))]
    for t in ts:
        t.start()
    time.sleep(0.7)
    out = a.call("22")
    inc = c.wait_incoming()
    check(inc, "LABc klingelt nicht")
    pz_ist("22", "klingelt")
    pz_ist("21", "spricht")
    for t in ts:
        t.join(20)
    r, dauer = ergebnis["neu"]
    check(dauer < 8 and r["praesenz"] != stand, f"Long-Poll mit praesenz: nach {dauer:.1f} s, Stand {r['praesenz']} (vorher {stand})")
    r, dauer = ergebnis["alt"]
    check(dauer >= 3.5 and r["events"] == [] and "praesenz" in r, f"Long-Poll ohne praesenz: nach {dauer:.1f} s, {r}")
    inc.answer()
    check(out.wait_state("up"), "nicht verbunden")
    pz_ist("22", "spricht")
    pz_ist("21", "spricht")
    out.hangup()
    check(inc.wait_state("ended"), "LABc spricht weiter")
    pz_alle_frei()


@scenario
def b2_halten(lab):
    """21 hält ein Gespräch mit 22: 21 gehalten, nach dem Fortsetzen spricht"""
    a, c = lab.phone("LABa"), lab.phone("LABc")
    pz_alle_frei()
    dc, da = connect(c, a)
    pz_ist("21", "spricht")
    halten(da)
    pz_ist("21", "gehalten")
    check(da.resume() == 200, "Fortsetzen abgelehnt")
    pz_ist("21", "spricht")
    dc.hangup()
    check(da.wait_state("ended"), "LABa spricht weiter")
    pz_alle_frei()


@scenario
def b3_zwei_geraete(lab):
    """23 ruft 21, LABa und LABb klingeln: 21 erscheint einmal als klingelt; LABa nimmt an: spricht"""
    a, b, d = lab.phone("LABa"), lab.phone("LABb"), lab.phone("LABd")
    pz_alle_frei()
    out = d.call("21")
    da, db = a.wait_incoming(), b.wait_incoming()
    check(da and db, "nicht beide Geräte klingeln")
    pz_ist("21", "klingelt", ext="22")
    check(sum(1 for k in ruf("GET", "/client/v1/praesenz?ext=22", schluessel=KEY)["kollegen"] if k["nummer"] == "21") == 1,
          "21 mehrfach in der Liste")
    da.answer()
    check(out.wait_state("up"), "nicht verbunden")
    check(db.wait_state("ended", 3), "LABb klingelt weiter")
    pz_ist("21", "spricht", ext="22")
    out.hangup()
    pz_alle_frei()


@scenario
def b4_unsichtbar(lab):
    """21 unsichtbar: 23 sieht 21 unbekannt, auch im Gespräch; vom Administrator fest unsichtbar: Ausschalten 409"""
    a, c = lab.phone("LABa"), lab.phone("LABc")
    try:
        ruf("PUT", "/client/v1/praesenz/unsichtbar", {"ext": "21", "an": True}, schluessel=KEY)
        pz_ist("21", "unbekannt")
        dc, da = connect(c, a)
        time.sleep(1)
        check(pz("23")["21"]["zustand"] == "unbekannt", f"unsichtbar im Gespräch: {pz('23')['21']}")
        dc.hangup()
        check(da.wait_state("ended"), "LABa spricht weiter")
        ruf("PUT", "/client/v1/praesenz/unsichtbar", {"ext": "21", "an": False}, schluessel=KEY)
        pz_ist("21", "frei")
        ruf("PUT", "/api/praesenz/admin/22", {"verborgen": False, "unsichtbar_fest": True})
        pz_ist("22", "unbekannt")
        for pfad, daten in (("/client/v1/praesenz/unsichtbar", {"ext": "22", "an": False}),
                            ("/api/praesenz/mein/22", {"unsichtbar": False})):
            try:
                ruf("PUT", pfad, daten, schluessel=KEY)
                raise Fehler(f"PUT {pfad} nicht abgelehnt")
            except RuntimeError as e:
                check(": 409 " in str(e), f"PUT {pfad}: {e}")
    finally:
        ruf("PUT", "/api/praesenz/admin/22", {"verborgen": False, "unsichtbar_fest": False})
        ruf("PUT", "/client/v1/praesenz/unsichtbar", {"ext": "21", "an": False}, schluessel=KEY)
    pz_alle_frei()


@scenario
def b5_heranholen(lab):
    """21 ruft 22; 23 wählt **22: 23 ist mit 21 verbunden, LABc klingelt nicht mehr. **99 (kein Anschluss): abgelehnt,
    nichts nach draußen"""
    a, c, d = lab.phone("LABa"), lab.phone("LABc"), lab.phone("LABd")
    vorher = len(gesehen()) if AMT else 0
    out = a.call("22")
    inc = c.wait_incoming()
    check(inc, "LABc klingelt nicht")
    pz_ist("22", "klingelt")
    hol = d.call("**22")
    check(hol.wait_state("up", 8), f"**22: {hol.state}, Status {hol.status}")
    check(out.wait_state("up", 5), f"LABa nicht verbunden ({out.state})")
    check(inc.wait_state("ended", 3), f"LABc klingelt weiter ({inc.state})")
    hoeren_sich(hol, out, "nach dem Heranholen: ")
    pz_ist("23", "spricht", ext="22")
    out.hangup()
    check(hol.wait_state("ended", 5), "LABd spricht weiter")
    pz_alle_frei()
    x = d.call("**99")
    check(x.wait_state("ended", 8), f"**99 nicht abgelehnt ({x.state})")
    if AMT:
        check(len(gesehen()) == vorher and amt_gespraeche() == 0, f"**99 kam beim Amt an: {gesehen()}")
    return f"ok, **99: Status {x.status}"


def kalender_server(ics: str):
    import http.server
    daten = ics.encode()

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/calendar")
            self.send_header("Content-Length", str(len(daten)))
            self.end_headers()
            self.wfile.write(daten)

        def log_message(self, *a):
            pass
    server = http.server.ThreadingHTTPServer(("0.0.0.0", 0), H)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://{HOST_IP}:{server.server_port}/kalender.ics"


@scenario
def b6_kalender(lab):
    """Termin jetzt für 30 min („Kunde Test“) im ICS-Kalender von 23: Schlagwort „kunde“ → termin mit bis, „xyz“ →
    frei; der Titel steht nirgends in der Antwort"""
    jetzt = time.time()

    def f(t):
        return time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(t))
    ics = ("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//test//\r\nBEGIN:VEVENT\r\nUID:p6@test\r\n"
           f"DTSTAMP:{f(jetzt)}\r\nDTSTART:{f(jetzt - 60)}\r\nDTEND:{f(jetzt + 1800)}\r\nSUMMARY:Kunde Test\r\n"
           "LOCATION:Raum Geheim\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")
    server, url = kalender_server(ics)
    q = None
    try:
        q = ruf("POST", "/api/praesenz/mein/23/quellen", {"art": "ics", "url": url})["quelle"]
        check(q["status"] == "ok", f"Kalender nicht abgerufen: {q}")
        ruf("PUT", "/api/praesenz/mein/23", {"schlagworte": ["kunde"]})
        pz_ist("23", "termin", ext="21")
        k = pz("21")["23"]
        check(re.fullmatch(r"\d\d:\d\d", k.get("bis", "")), f"bis fehlt: {k}")
        ruf("PUT", "/api/praesenz/mein/23", {"schlagworte": ["xyz"]})
        pz_ist("23", "frei", ext="21")
        ruf("PUT", "/api/praesenz/mein/23", {"schlagworte": []})
        pz_ist("23", "termin", ext="21")
        roh = json.dumps(ruf("GET", "/client/v1/praesenz?ext=21", schluessel=KEY), ensure_ascii=False)
        for geheim in ("Kunde", "Geheim", "kalender.ics", url):
            check(geheim not in roh, f"{geheim!r} steht in der Antwort der Apps")
        mein = json.dumps(ruf("GET", "/api/praesenz/mein"), ensure_ascii=False)
        check(url not in mein and "kalender.ics" not in mein and "Kunde" not in mein, "Link oder Titel in der Benutzerseite")
    finally:
        try:
            ruf("PUT", "/api/praesenz/mein/23", {"schlagworte": []})
            if q:
                ruf("DELETE", f"/api/praesenz/mein/23/quellen/{q['id']}")
        finally:
            server.shutdown()
    pz_ist("23", "frei", ext="21")


@adresslauf()
def b7_adresse(lab):
    """21 (App) ruft bob@fremd.test: der Anruf läuft an Asterisk vorbei, 21 spricht trotzdem (Meldung von Kamailio),
    nach dem Auflegen frei"""
    a = lab.phone("LABa")
    pz_ist("21", "frei")
    d = waehlen(a, "bob@fremd.test")
    pz_ist("21", "spricht")
    echo(d)
    d.hangup()
    warten(lambda: gegen_gespraeche() == 0, "Gespräch bei der Gegenstelle bleibt", 5)
    pz_ist("21", "frei")


# ---------- Chat intern (Abläufe C): Nachrichten zwischen Anschlüssen über /client/v1/chat ----------

CHAT_TEXT = "Kunde wartet auf Rückruf 😀"


def chat(methode: str, pfad: str, daten=None) -> dict:
    return ruf(methode, "/client/v1/chat" + pfad, daten, schluessel=KEY)


def chat_ereignis(ext: str, seit: int, wait: int = 15) -> tuple[bool, float]:
    """Long-Poll von ext: (kam ein Ereignis type chat, Dauer)"""
    t0 = time.time()
    r = ruf("GET", f"/client/v1/events?ext={ext}&since={seit}&wait={wait}", schluessel=KEY)
    return any(e.get("type") == "chat" for e in r["events"]), time.time() - t0


def chat_warten(ext: str, seit: int, ergebnis: dict, name: str) -> threading.Thread:
    t = threading.Thread(target=lambda: ergebnis.__setitem__(name, chat_ereignis(ext, seit)))
    t.start()
    time.sleep(0.7)
    return t


def chat_fehler(methode: str, pfad: str, daten, status: int, text: str = "") -> str:
    try:
        chat(methode, pfad, daten)
    except RuntimeError as e:
        check(f" {status} " in str(e) and text in str(e), f"statt {status} {text!r}: {e}")
        return str(e)
    raise Fehler(f"{pfad} {daten}: keine Ablehnung ({status} erwartet)")


@scenario
def c1_nachricht(lab):
    """21 schreibt an 22: der Long-Poll von 22 endet vor Ablauf mit type chat, 22 holt den Text (zugestellt), 21 sieht
    zugestellt"""
    last = events(0, 0)["last"]
    erg: dict = {}
    t = chat_warten("22", last, erg, "c")
    m = chat("POST", "", {"ext": "21", "an": "22", "text": CHAT_TEXT, "device": "LABa"})["nachricht"]
    t.join(20)
    ok, dauer = erg["c"]
    check(ok and dauer < 8, f"Long-Poll von 22: Ereignis {ok} nach {dauer:.1f} s")
    a = chat("GET", "?ext=22&seit=0")
    mm = [x for x in a["nachrichten"] if x["id"] == m["id"]]
    check(len(mm) == 1 and mm[0]["text"] == CHAT_TEXT, f"22 holt die Nachricht nicht: {a['nachrichten']}")
    check(mm[0]["von"] == "21" and mm[0]["an"] == "22", f"von/an falsch: {mm[0]}")
    warten(lambda: [x for x in chat("GET", "?ext=21&seit=0")["nachrichten"] if x["id"] == m["id"]][0]["zugestellt"],
           "21 sieht nicht zugestellt", 10)
    return "ok"


@scenario
def c2_gelesen(lab):
    """22 markiert gelesen: Ereignis bei 21, 21 sieht gelesen"""
    m = chat("POST", "", {"ext": "21", "an": "22", "text": "Zweite Nachricht", "device": "LABa"})["nachricht"]
    chat("GET", "?ext=22&seit=0")
    last = events(0, 0)["last"]
    erg: dict = {}
    t = chat_warten("21", last, erg, "a")
    chat("POST", "/gelesen", {"ext": "22", "mit": "21", "bis": m["id"]})
    t.join(20)
    ok, dauer = erg["a"]
    check(ok and dauer < 8, f"Long-Poll von 21: Ereignis {ok} nach {dauer:.1f} s")
    st = [x["gelesen"] for x in chat("GET", "?ext=21&seit=0")["nachrichten"] if x["id"] == m["id"]]
    check(len(st) == 1 and st[0], f"21 sieht {st} statt gelesen")


@scenario
def c3_grenzen(lab):
    """Anschluss ohne App, externe Nummer, 2001 Zeichen, 31. Nachricht je Minute und Gerät"""
    ruf("PUT", "/api/anlage/anschluss/29", {"neu": True, "name": "Ohne App", "standort": 1})
    try:
        warten(lambda: any(z["nummer"] == "29" for z in ruf("GET", "/api/anlage")["anschluesse"]), "29 fehlt", 10)
        chat_fehler("POST", "", {"ext": "21", "an": "29", "text": "x"}, 400, "Dieser Anschluss hat keine App")
    finally:
        ruf("DELETE", "/api/anlage/anschluss/29")
    chat_fehler("POST", "", {"ext": "21", "an": "+4930123456", "text": "x"}, 400)
    chat_fehler("POST", "", {"ext": "21", "an": "22", "text": "x" * 2001}, 400)
    ok = chat("POST", "", {"ext": "21", "an": "22", "text": "😀" * 2000, "device": "LABb"})
    check(len(ok["nachricht"]["text"]) == 2000, "2000 Zeichen nicht angenommen")
    # LABa hat noch nichts in dieser Minute verbraucht, wenn der Ablauf allein läuft; sonst zählen frühere mit
    n = 0
    try:
        for n in range(1, 40):
            chat("POST", "", {"ext": "21", "an": "22", "text": f"Flut {n}", "device": "LABa-limit"})
    except RuntimeError as e:
        check(" 429 " in str(e), f"statt 429: {e}")
    else:
        raise Fehler("keine Begrenzung nach 39 Nachrichten")
    check(n == 31, f"Begrenzung bei Nachricht {n} statt 31")
    return "ok, 429 bei der 31."


@scenario
def c4_modul_und_protokoll(lab):
    """Modul Chat aus: 404 und info chat false; wieder an: Nachricht aus C1 noch da; der Text steht nicht im Protokoll
    von telrise"""
    check(chat("GET", "?ext=22&seit=0")["nachrichten"], "keine Nachrichten (läuft C1 vor C4?)")
    texte = [x["text"] for x in chat("GET", "?ext=22&seit=0")["nachrichten"]]
    ruf("PUT", "/api/module/chat", {"an": False})
    try:
        chat_fehler("GET", "?ext=22&seit=0", None, 404, "Das Modul Chat ist ausgeschaltet.")
        i = ruf("GET", "/client/v1/info?ext=21&device=LABa", schluessel=KEY)
        check(i.get("chat") is False, f"info chat: {i.get('chat')!r}")
    finally:
        ruf("PUT", "/api/module/chat", {"an": True})
    check(ruf("GET", "/client/v1/info?ext=21&device=LABa", schluessel=KEY).get("chat") is True, "info chat nicht wieder true")
    check(texte == [x["text"] for x in chat("GET", "?ext=22&seit=0")["nachrichten"]], "Nachrichten nach dem Wiedereinschalten weg")
    datei = STANDORT_WG / "web.log"
    datei.unlink(missing_ok=True)
    print("WEBLOG", flush=True)
    warten(datei.exists, "los.sh beantwortet WEBLOG nicht", 15)
    log = datei.read_text(errors="replace")
    check("Chat: 21 -> 22" in log, "Protokoll hat keine Chat-Zeile")
    for t in ("Kunde wartet", "Zweite Nachricht", "Flut"):
        check(t not in log, f"{t!r} steht im Protokoll von telrise")


# ---- Abläufe Z: Cisco-Telefone (Dienst cisco, Leitungsanzeige, Alarm, Neustart) ----
# LABcis: Cisco 8845 der 21, erst in den Abläufen Z angelegt (andere Abläufe sehen es nicht). MACs nur ausgedacht
# (lokal verwaltet, 02:…), keine echten Geräte.
CISCO = ("LABcis", "21", "02CE00008845")
CISCO_UNBEKANNT = "02CE0000BEEF"
CISCO_NS = "urn:x-cisco:parmams:xml:ns:dialog-info:dialog:callinfo-dialog"


def cisco_telefon(lab) -> Phone:
    """LABcis per Schnittstelle als Cisco-Telefon anlegen (einmal je Lauf) und wie ein 8845 anmelden
    (+sip.instance mit der MAC). Kamailio liest neue Kennwörter erst nach bis zu 20 s."""
    name, nr, mac = CISCO
    if name not in DEVICES:
        haben = {g["name"] for g in ruf("GET", "/api/phoneapp/mobiles")["devices"]}
        if name in haben:                       # stehen gelassene Anlage (BLEIBT): Kennwort nur einmal zu sehen
            ruf("POST", f"/api/phoneapp/mobiles/{name}/password", {})
        else:
            ruf("POST", "/api/phoneapp/mobiles", {"name": name, "dn": nr, "art": "telefon",
                                                  "cisco": {"modell": "8845", "mac": mac}})
        DEVICES[name] = (nr, ruf("GET", f"/api/phoneapp/mobiles/{name}/zugang")["password"])
    instanz = f';+sip.instance="<urn:uuid:00000000-0000-0000-0000-{mac.lower()}>"'
    ende = time.time() + 45
    while True:
        try:
            return lab.phone(name, kontakt_extra=instanz)
        except Fehler:
            if time.time() > ende:
                raise
            time.sleep(1)


def tftp_holen(name: str, host: str = "") -> bytes:
    """Datei per TFTP (Port 69 an HOST_IP, octet, Blöcke zu 512) holen; die Antwort muss von einem neuen Port kommen"""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(3)
    try:
        s.sendto(b"\0\1" + name.encode() + b"\0octet\0", (host or HOST_IP, 69))
        daten, block = b"", 1
        while True:
            try:
                pkt, addr = s.recvfrom(4096)
            except socket.timeout:
                raise Fehler(f"TFTP {name}: keine Antwort") from None
            check(addr[1] != 69, "TFTP antwortet von Port 69 statt von einem neuen")
            op = int.from_bytes(pkt[:2], "big")
            if op == 5:
                raise Fehler(f"TFTP {name}: Fehler {int.from_bytes(pkt[2:4], 'big')}")
            check(op == 3, f"TFTP {name}: unerwartetes Paket {op}")
            s.sendto(b"\0\4" + pkt[2:4], addr)
            if int.from_bytes(pkt[2:4], "big") == block:
                daten += pkt[4:]
                block += 1
                if len(pkt) - 4 < 512:
                    return daten
    finally:
        s.close()


def http_holen(name: str, host: str = ""):
    """(Status, Content-Type, HTTP-Version, Inhalt) von HTTP 6970"""
    try:
        with urllib.request.urlopen(f"http://{host or HOST_IP}:6970/{name}", timeout=5) as a:
            return a.status, a.headers.get("Content-Type", ""), a.version, a.read()
    except urllib.error.HTTPError as e:
        return e.code, "", 0, b""


def dialoge(p: Phone, call_id: str) -> list[str]:
    """<dialog>-Elemente zum Gespräch call_id in den dialog-NOTIFYs an p, in der Reihenfolge des Eingangs"""
    return [x for m in p.dialog_notifies for x in re.findall(r"<dialog [^>]*>.*?</dialog>", m.body, re.S)
            if f'call-id="{call_id}"' in x]


@scenario
def z1_dateien(lab):
    """Cisco-Telefon anlegen: Telefondatei per TFTP und HTTP, mit Nummer, ohne fremdes Kennwort; unbekannte MAC wird
    als gesehen gemeldet"""
    b = cisco_telefon(lab)
    datei = f"SEP{CISCO[2]}.cnf.xml"
    warten(lambda: http_holen(datei)[0] == 200, f"{datei} nicht über HTTP 6970", 10)
    status, typ, version, inhalt = http_holen(datei)
    check(version == 11, f"HTTP-Version {version}")
    check(typ.startswith("text/xml"), f"Content-Type {typ!r}")
    check(tftp_holen(datei) == inhalt, "TFTP liefert einen anderen Inhalt als HTTP")
    text = inhalt.decode("utf-8")
    check(f"<name>{CISCO[1]}</name>" in text and f"<authName>{CISCO[0]}</authName>" in text,
          "Nummer oder Anmeldename fehlen in der Telefondatei")
    check(f"<authPassword>{b.password}</authPassword>" in text, "eigenes Kennwort fehlt in der Telefondatei")
    for name, (_, kennwort) in DEVICES.items():
        check(name == CISCO[0] or kennwort not in text, f"Kennwort von {name} steht in der Telefondatei")
    check(f"<processNodeName>{HOST_IP}</processNodeName>" in text and "<transportLayerProtocol>1<" in text,
          "Server oder Transport (TCP) falsch")
    check("<loadInformation></loadInformation>" in text, "loadInformation ohne hochgeladene Firmware nicht leer")
    check(http_holen("../etc/passwd")[0] == 404 and http_holen("gesehen/x.json")[0] == 404, "Pfad außerhalb geliefert")
    # unbekanntes Telefon fragt nach seiner Datei: binnen 15 s in der Liste „gesehen“, das angelegte nie
    unbekannt = f"SEP{CISCO_UNBEKANNT}.cnf.xml"
    try:
        tftp_holen(unbekannt)
        raise Fehler(f"{unbekannt} geliefert, obwohl es das Gerät nicht gibt")
    except Fehler as e:
        check("Fehler" in str(e), str(e))
    check(http_holen(unbekannt)[0] == 404, f"{unbekannt} über HTTP nicht 404")
    warten(lambda: CISCO_UNBEKANNT in {x["mac"] for x in ruf("GET", "/api/cisco/gesehen")},
           "unbekannte MAC nicht unter gesehen", 15)
    check(CISCO[2] not in {x["mac"] for x in ruf("GET", "/api/cisco/gesehen")}, "angelegtes Gerät unter gesehen")


@scenario
def p21_cisco_am_standort(lab):
    """Cisco-Telefon am Standort: Der Proxy liefert seine Datei per TFTP und HTTP mit sich selbst als Server, nur für
    Anschlüsse des Standorts, meldet unbekannte Telefone, reicht Telefonbuch und Neustart durch und liefert ohne Tunnel weiter"""
    proxy, name, mac, fremd = PROXY[0], "LABsc", "02CE00008841", "02CE00009941"
    cisco_telefon(lab)                           # 21, gehört zur Zentrale
    if name not in {g["name"] for g in ruf("GET", "/api/phoneapp/mobiles")["devices"]}:
        ruf("POST", "/api/phoneapp/mobiles", {"name": name, "dn": "41", "art": "telefon", "cisco": {"modell": "8845", "mac": mac}})
    DEVICES[name] = ("41", ruf("GET", f"/api/phoneapp/mobiles/{name}/zugang")["password"])
    datei = f"SEP{mac}.cnf.xml"
    warten(lambda: http_holen(datei, proxy)[0] == 200, f"{datei} nicht am Proxy", 100)
    inhalt = http_holen(datei, proxy)[3]
    check(tftp_holen(datei, proxy) == inhalt, "TFTP liefert einen anderen Inhalt als HTTP")
    text = inhalt.decode("utf-8")
    check(f"<processNodeName>{proxy}</processNodeName>" in text and "<sipPort>5060<" in text and "<port>5060<" in text
          and HOST_IP not in text, "Server am Standort ist nicht der Proxy")
    check(f"<authPassword>{DEVICES[name][1]}</authPassword>" in text, "Kennwort fehlt")
    check(b"DIALTEMPLATE" in http_holen("dialplan.xml", proxy)[3], "dialplan.xml fehlt am Proxy")
    check(http_holen("SIP_Germany/g3-tones.xml", proxy)[0] == 200, "Töne fehlen am Proxy")
    check(http_holen(f"SEP{CISCO[2]}.cnf.xml", proxy)[0] == 404, "Telefondatei eines Anschlusses der Zentrale am Standort")
    check(http_holen(".zugang", proxy)[0] == 404, "Token geliefert")
    # unbekanntes Telefon: mit Standort in der Liste
    http_holen(f"SEP{fremd}.cnf.xml", proxy)
    warten(lambda: any(x["mac"] == fremd and x["standort"] == einr.STANDORT_NAME and "/" not in x["adresse"]
                       for x in ruf("GET", "/api/cisco/gesehen")), "unbekanntes Telefon nicht gemeldet", 60)
    st = [s for s in ruf("GET", "/api/cisco")["standorte"] if s["adresse"] == proxy]
    check(st and st[0]["aktuell"] and CISCO[0] in {f["geraet"] for f in st[0]["fremd"]}, f"Standort in der Übersicht: {st}")
    # Anmeldung über den Proxy, Neustart und eine Seite am Display
    ende = time.time() + 45
    while True:
        try:
            p = Phone(name, *DEVICES[name], PROXY, DOMAIN, f"{STANDORT_NETZ}.20", 0, 0x4A, nur_von=proxy)
            p.app, p.kontakt_extra = "", ""
            lab.phones.append(p)
            check(p.register() == 200, f"{name} nicht angemeldet")
            break
        except Fehler:
            if time.time() > ende:
                raise
            time.sleep(2)
    r = ruf("POST", f"/api/cisco/neustart/{name}", {})
    check(r.get("gesendet") is True, f"Neustart nicht zugestellt: {r}")
    m = p.wait_notify(5, "service-control")
    check(m and m.body.startswith("action=restart"), "kein Neustart am Telefon")

    def seite():
        s = socket.create_connection((proxy, 6970), 5, (f"{STANDORT_NETZ}.20", 0))
        with s:
            s.sendall(f"GET /ipphone/vvm HTTP/1.1\r\nHost: {proxy}:6970\r\nConnection: close\r\n\r\n".encode())
            return b"".join(iter(lambda: s.recv(65536), b"")).decode("utf-8", "replace")
    warten(lambda: "200" in seite()[:15] and "Kein angemeldetes Telefon" not in seite(), "Seite am Display erkennt das Telefon nicht", 40)
    check(HOST_IP not in seite(), f"Seite zeigt auf die Zentrale: {seite()[:600]}")
    with notbetrieb():
        check(http_holen(datei, proxy)[3] == inhalt, "ohne Tunnel keine Telefondatei")
        check(http_holen("ipphone/vvm", proxy)[0] == 502, "Seite am Display ohne Zentrale")


@scenario
def z2_alarm(lab):
    """Alarm-REFER des 8845 (beim Start nach einem Fehler): 202, nicht weitergeleitet, kein F2B"""
    b = cisco_telefon(lab)
    vorher = len(zentrale_log("F2B"))
    alarm = ('<?xml version="1.0" encoding="UTF-8"?><x-cisco-alarm><Alarm Name="LastOutOfServiceInformation">'
             '<ProductID>Testgerät</ProductID><Reason>1</Reason></Alarm></x-cisco-alarm>')
    r = b.anfrage("REFER", b.number, alarm, "application/x-cisco-alarm+xml",
                  ("Refer-To: <cid:alarm@anlage.test>", "Content-Disposition: session;handling=required"))
    check(r and r.status == 202, f"Alarm-REFER: {r.start if r else 'keine Antwort'}")
    r = b.anfrage("REFER", b.number, extra=("Refer-To: <sip:22@anlage.test>",))
    check(r and r.status == 403, f"REFER ohne Gespräch: {r.start if r else 'keine Antwort'}")
    log = zentrale_log("")
    check(any(f"cisco-alarm von {CISCO[0].lower()} bestätigt" in z.lower() for z in log), "Kamailio meldet den Alarm nicht")
    check(len([z for z in log if "F2B" in z]) == vorher, "F2B im Protokoll von Kamailio")


@scenario
def z11_rueckwechsel(lab):
    """Cisco-Telefon bittet um den Rückwechsel zum Hauptserver (REFER token-registration): 202, in Bereitschaft 503,
    anderes REFER weiter 403, danach ist es erreichbar"""
    b, c = cisco_telefon(lab), lab.phone("LABc")
    vorher = len(zentrale_log("F2B"))
    bitte = ("Refer-To: <urn:X-cisco-remotecc:token-registration>", f"Referred-By: <sip:{b.number}@anlage.test>",
             "Require: norefersub")
    r = b.anfrage("REFER", b.number, extra=bitte)
    check(r and r.status == 202, f"Rückwechsel: {r.start if r else 'keine Antwort'}")
    kamailio_rpc("htable.sets", "partner", "b", "1")
    try:
        r = b.anfrage("REFER", b.number, extra=bitte)
        check(r and r.status == 503, f"in Bereitschaft: {r.start if r else 'keine Antwort'}")
    finally:
        kamailio_rpc("htable.delete", "partner", "b")
    r = b.anfrage("REFER", b.number, extra=bitte)
    check(r and r.status == 202, f"wieder aktiv: {r.start if r else 'keine Antwort'}")
    r = b.anfrage("REFER", b.number, extra=("Refer-To: <sip:22@anlage.test>",))
    check(r and r.status == 403, f"anderes REFER ohne Gespräch: {r.start if r else 'keine Antwort'}")
    check(len(zentrale_log("F2B")) == vorher, "F2B im Protokoll von Kamailio")
    connect(c, b)


@scenario
def z3_leitungsanzeige(lab):
    """B (Cisco, 21) abonniert dialog; A (21) ruft 22 an: B sieht confirmed, gehalten (pval="no"), terminated"""
    b = cisco_telefon(lab)
    a, c = lab.phone("LABa"), lab.phone("LABc")
    check(b.abonnieren() == 200, "dialog-Abo nicht angenommen")
    m = b.wait_notify(3, "dialog")
    check(m, "kein erstes NOTIFY")
    check('notify-state="full"' in m.body and CISCO_NS in m.body, f"erstes NOTIFY: {m.body[:300]}")
    check(m.header("content-type").startswith("application/dialog-info+xml"), f"Content-Type {m.header('content-type')}")
    da, dc = connect(a, c)
    time.sleep(1.5)
    cid = da.call_id
    check(anzeige_von(b, cid) == ["confirmed"], f"Gespräch nicht angezeigt: {anzeige_von(b, cid)}")
    x = dialoge(b, cid)[-1]
    check(f'local-tag="{da.remote_tag}"' in x and f'remote-tag="{da.local_tag}"' in x, f"Tags: {x[:300]}")
    check("<call:orientation>From</call:orientation>" in x and "sip:22@" in x, f"Gegenstelle: {x[:400]}")
    halten(da)
    time.sleep(1)
    check(anzeige_von(b, cid)[-1:] == ["gehalten"] and 'pval="no"' in dialoge(b, cid)[-1],
          f"Halten nicht angezeigt: {anzeige_von(b, cid)}")
    check(da.resume() == 200, "Fortsetzen abgelehnt")
    time.sleep(1)
    check(anzeige_von(b, cid)[-1:] == ["confirmed"], f"Fortsetzen nicht angezeigt: {anzeige_von(b, cid)}")
    da.hangup()
    check(dc.wait_state("ended"), "22 spricht nach dem Auflegen weiter")
    time.sleep(1)
    check(anzeige_von(b, cid)[-1:] == ["terminated"], f"Ende nicht angezeigt: {anzeige_von(b, cid)}")
    check("early" not in anzeige_von(b, cid), f"early gemeldet: {anzeige_von(b, cid)}")
    versionen = [int(re.search(r'version="(\d+)"', m.body).group(1)) for m in b.dialog_notifies]
    check(versionen == sorted(set(versionen)), f"version nicht steigend: {versionen}")


@scenario
def z4_abo_fremd(lab):
    """dialog-Abo auf eine fremde Nummer: 403; ohne Anmeldung: 407; telrise schickt in beiden Fällen nichts"""
    b = cisco_telefon(lab)
    r = b.subscribe("dialog", 3600, nummer="22")
    check(r and r.status == 403, f"Abo auf 22: {r.start if r else 'keine Antwort'}")
    r = b.subscribe("dialog", 3600, auth=False)
    check(r and r.status == 407, f"Abo ohne Anmeldung: {r.start if r else 'keine Antwort'}")
    check(b.wait_notify(2, "dialog") is None, "NOTIFY trotz abgelehntem Abo")


@amtslauf
def z5_fortsetzen(lab):
    """„Forts.“: B schickt mit den Angaben aus dem NOTIFY ein INVITE mit Replaces an die Nummer der Gegenstelle und hat
    das Gespräch; A bekommt BYE, beim Amt kommt kein neuer Anruf an"""
    b, a = cisco_telefon(lab), lab.phone("LABa")
    check(b.abonnieren() == 200, "dialog-Abo nicht angenommen")
    vorher = len(gesehen())
    da = waehlen(a, ECHO)
    check(len(gesehen()) == vorher + 1, "Anruf kam nicht beim Amt an")
    halten(da)
    time.sleep(1)
    check(anzeige_von(b, da.call_id)[-1:] == ["gehalten"], f"Halten nicht angezeigt: {anzeige_von(b, da.call_id)}")
    x = dialoge(b, da.call_id)[-1]
    lt, rt = re.search(r'local-tag="([^"]+)"', x).group(1), re.search(r'remote-tag="([^"]+)"', x).group(1)
    nummer = re.search(r"<remote><identity[^>]*>sip:([^@<]+)@", x).group(1)
    check(nummer == "+493027999", f"Gegenseite im NOTIFY ist die gewählte Nummer, nicht {nummer!r}")
    d = b.call(nummer, f"{da.call_id};to-tag={lt};from-tag={rt}")
    check(d.wait_state("up"), f"Forts.: {d.state}, Status {d.status}")
    check(da.wait_state("ended") and da.bye is not None, "LABa bekam kein BYE")
    echo(d, "nach Forts.: ")
    check(len(gesehen()) == vorher + 1, f"das Amt sah einen neuen Anruf ({nummer})")
    check(amt_gespraeche() == 1, "beim Amt läuft nicht genau ein Gespräch")
    time.sleep(1)
    check(anzeige_von(b, da.call_id)[-1:] == ["terminated"], f"altes Gespräch nicht beendet: {anzeige_von(b, da.call_id)}")
    d.hangup()
    return f"ok, Forts. an {nummer}"


@scenario
def z6_hinweis_cisco(lab):
    """Hinweis-Anruf: das Cisco-Telefon mit Abo zeigt das gehaltene Gespräch und klingelt nicht, das Gigaset (21, ohne
    Abo) klingelt"""
    b = cisco_telefon(lab)
    a, c, gig = lab.phone("LABa"), lab.phone("LABc"), lab.phone("LABgig")
    check(b.abonnieren() == 200, "dialog-Abo nicht angenommen")
    da, dc = connect(a, c)
    halten(da)
    r = gig.wait_incoming(6)
    check(r, "LABgig (ohne Abo) klingelt nicht")
    check("Gehalten:" in r.invite.header("from"), f"Anzeige: {r.invite.header('from')}")
    check(b.incoming.empty(), "Cisco-Telefon mit Abo klingelt beim Hinweis-Anruf")
    check(anzeige_von(b, da.call_id)[-1:] == ["gehalten"], f"gehalten nicht angezeigt: {anzeige_von(b, da.call_id)}")
    check(da.resume() == 200 and r.wait_state("ended", 2), "klingelt nach dem Fortsetzen weiter")
    check(b.incoming.empty(), "Cisco-Telefon klingelt")


@scenario
def z7_neustart(lab):
    """Neustart per Schnittstelle: NOTIFY service-control (action=restart) nur an dieses Gerät, nicht an das andere
    Telefon derselben Nummer"""
    b, gig = cisco_telefon(lab), lab.phone("LABgig")
    time.sleep(0.5)
    for p in (b, gig):
        while p.wait_notify(0.1):
            pass
    r = ruf("POST", f"/api/cisco/neustart/{CISCO[0]}", {})
    check(r.get("gesendet") is True, f"Neustart nicht zugestellt: {r}")
    m = b.wait_notify(5, "service-control")
    check(m and m.body.startswith("action=restart"), f"kein Neustart am Telefon: {m.body if m else None}")
    check("x-telrise-geraet" not in {k.lower() for k, _ in m.headers}, "X-Telrise-Geraet bis zum Telefon durchgereicht")
    check(gig.wait_notify(2, "service-control") is None, "LABgig (gleiche Nummer) bekam den Neustart auch")
    try:
        ruf("POST", "/api/cisco/neustart/LABgig", {})
        raise Fehler("Neustart eines Telefons ohne Cisco-Angaben angenommen")
    except RuntimeError as e:
        check(": 400 " in str(e), str(e))


@scenario
def z9_verschluesselt(lab):
    """Tischtelefon über TLS (Port 5063): Zertifikat von telrise, SRTP kommend und gehend"""
    nummer, kennwort = DEVICES["LABgig"]
    p = Phone("LABgig", nummer, kennwort, (HOST_IP, 5063), DOMAIN, HOST_IP, 0, TONES["LABgig"], tls=True)
    p.srtp = True
    lab.phones.append(p)
    check(b"Telrise-Server-" in p.sock.s.getpeercert(True), "nicht das Zertifikat von telrise")
    check(p.register() == 200, "Anmeldung über TLS abgelehnt")
    b = lab.phone("LABc")
    d = b.call(nummer)
    e = p.wait_incoming()
    check(e is not None, "Telefon über TLS klingelt nicht")
    check("RTP/SAVP " in e.remote_sdp and "a=crypto:" in e.remote_sdp, "Angebot ohne SRTP")
    e.answer()
    check(d.wait_state("up"), "nicht verbunden")
    check("RTP/AVP " in d.remote_sdp, "SRTP am unverschlüsselten Telefon")
    time.sleep(1)
    check(e.packets_recent() and not e.hears(1), "kein oder unverschlüsselter Ton am Telefon")
    d.hangup()
    check(e.wait_state("ended"), "kein BYE am Telefon")
    d = p.call("22")
    e = b.wait_incoming()
    check(e is not None, "Anruf vom Telefon kommt nicht an")
    e.answer()
    check(d.wait_state("up"), "abgehend nicht verbunden")
    check("RTP/SAVP " in d.remote_sdp and "a=crypto:" in d.remote_sdp, "Antwort ohne SRTP")
    d.hangup()


@scenario
def z10_beide_verschluesselt(lab):
    """Zwei Telefone über TLS rufen sich an: SRTP-Schlüssel vollständiges Base64 (Cisco legt sonst beim Annehmen auf).
    Daneben klingelt ein unverschlüsseltes Gerät der Nummer: der Ton zum verschlüsselten kommt trotzdem (verschlüsselt)"""
    def telefon(name):
        nummer, kennwort = DEVICES[name]
        p = Phone(name, nummer, kennwort, (HOST_IP, 5063), DOMAIN, HOST_IP, 0, TONES[name], tls=True)
        p.srtp = True
        lab.phones.append(p)
        check(p.register() == 200, f"{name}: Anmeldung über TLS abgelehnt")
        return p

    def gespraech(wer, zu, nummer, legt_auf):
        d = wer.call(nummer)
        e = zu.wait_incoming()
        check(e is not None, "klingelt nicht")
        time.sleep(0.5)
        e.answer()
        check(d.wait_state("up"), "nicht verbunden")
        for sdp in [x.remote_sdp for x, t in ((d, wer), (e, zu)) if t.srtp]:
            keys = re.findall(r"inline:([A-Za-z0-9+/=]+)", sdp)
            check(keys and all(len(k) % 4 == 0 for k in keys), "SRTP-Schlüssel fehlt oder ohne Auffüllung")
        time.sleep(1.5)
        if not wer.srtp:                  # das Test-Telefon verschlüsselt nicht selbst: Ton nur in dieser Richtung
            check(e.packets_recent() and not e.hears(1), "kein oder unverschlüsselter Ton am verschlüsselten Telefon")
        (e if legt_auf else d).hangup()
        check((d if legt_auf else e).wait_state("ended"), "Gegenseite spricht weiter")

    lab.phone("LABa")                                           # 21, vor und nach dem verschlüsselten angemeldet
    p = telefon("LABgig")
    lab.phone("LABb")
    q = telefon("LABc")
    gespraech(q, p, "21", False)
    gespraech(q, p, "21", True)
    gespraech(p, q, "22", True)
    d = lab.phone("LABd")
    gespraech(d, p, "21", False)
    gespraech(d, p, "21", True)


@scenario
def z8_blf(lab):
    """BLF-Taste: B (Cisco, 21) abonniert 22 (Event presence): frei, klingelt, spricht, frei; Druck auf die Taste holt den
    klingelnden Anruf heran. Unbekannter Anschluss 403, ohne Anmeldung 407"""
    b, c, d = cisco_telefon(lab), lab.phone("LABc"), lab.phone("LABd")
    r = b.subscribe("presence", 3600, nummer="99")
    check(r and r.status == 403, f"Abo auf 99: {r.start if r else 'keine Antwort'}")
    r = b.subscribe("presence", 3600, nummer="22", auth=False)
    check(r and r.status == 407, f"Abo ohne Anmeldung: {r.start if r else 'keine Antwort'}")
    pz_ist("22", "frei")
    r = b.subscribe("presence", 3600, nummer="22")
    check(r and r.status == 200, f"Abo auf 22: {r.start if r else 'keine Antwort'}")

    def zeigt(soll: str) -> None:
        ende, m = time.time() + 5, None
        while time.time() < ende:
            m = b.wait_notify(1, "presence") or m
            if m:
                ist = ("klingelt" if "<ce:alerting/>" in m.body else "spricht" if "on-the-phone" in m.body
                       else "frei" if "<basic>Open</basic>" in m.body else "unbekannt")
                if ist == soll:
                    check(m.header("content-type").startswith("application/pidf+xml"), m.header("content-type"))
                    return
        raise Fehler(f"BLF zeigt nicht {soll}: {m.body if m else 'kein NOTIFY'}")

    zeigt("frei")
    out = d.call("22")
    inc = c.wait_incoming()
    check(inc, "LABc klingelt nicht")
    zeigt("klingelt")
    inc.answer()
    check(out.wait_state("up"), "LABd nicht verbunden")
    zeigt("spricht")
    out.hangup()
    check(inc.wait_state("ended"), "LABc spricht weiter")
    zeigt("frei")
    out = d.call("22")
    inc = c.wait_incoming()
    check(inc, "LABc klingelt nicht")
    hol = b.call("x-cisco-serviceuri-blfpickup-22")
    check(hol.wait_state("up", 8) and out.wait_state("up", 5), f"BLF-Heranholen: {hol.state}, Status {hol.status}")
    check(inc.wait_state("ended", 3), "LABc klingelt weiter")
    hoeren_sich(hol, out, "nach BLF-Heranholen: ")
    hol.hangup()


@scenario
@mit_postfach("21")
def z9_rufumleitung_taste(lab):
    """Softkey „Rufumleitung“ am 8845 (INVITE an service-uri-cfwdall-<Ziel>): gespeichert, Anzeige per REFER, 22 klingelt
    statt 21; Voicemail *98, ohne Ziel aus; ungültiges Ziel abgelehnt"""
    b, c, d = cisco_telefon(lab), lab.phone("LABc"), lab.phone("LABd")

    def anzeige(ziel: str, vm: str) -> None:
        ende = time.time() + 6
        while time.time() < ende:
            m = b.wait_notify(1)
            if m and m.method == "REFER" and f"<fwdaddress>{ziel}</fwdaddress>" in m.body:
                check(f"<tovoicemail>{vm}</tovoicemail>" in m.body and "<linenumber>1</linenumber>" in m.body, m.body)
                return
        raise Fehler(f"keine Anzeige der Rufumleitung auf {ziel or 'aus'}")

    def taste(ziel: str, ok: bool = True) -> None:          # abgelehnt: 503, Kamailio macht daraus 500
        g = b.call("service-uri-cfwdall" + (f"-{ziel}" if ziel else ""))
        check(g.wait_state("ended", 10) and (g.status == 200) == ok, f"Softkey {ziel or 'aus'}: {g.state}, Status {g.status}")

    try:
        taste("22")
        anzeige("22", "off")
        out = d.call("21")
        inc = c.wait_incoming()
        check(inc, "22 klingelt nicht trotz Rufumleitung")
        inc.answer()
        check(out.wait_state("up"), "LABd nicht verbunden")
        out.hangup()
        check(inc.wait_state("ended"), "LABc spricht weiter")
        taste("21", ok=False)
        taste("*98")
        anzeige("*98", "on")
        taste("")
        anzeige("", "off")
    finally:
        b.call("service-uri-cfwdall").wait_state("ended", 10)


# --- Rand-Proxy (Abläufe RP): nur mit RAND_PUB (los.sh koppelt den Rand). Draußen im Netz RAND_NETZ: Amt (amt.test),
# Gegenstelle, Push-Attrappe und die Apps LABr (21) und LABr2 (22) über TLS am Rand. Die Zentrale erreicht draußen nur
# durch den Tunnel (los.sh). Leitungen am Rand: Rand 3 (konto3, nur eine Anmeldung, Ersatz Zentrale, Notrufleitung des
# Rands) mit NR3 -> 21, Rand 4 (konto4, Mehrfachanmeldung) mit NR4 -> Gruppe 30, im Notbetrieb an 22.
RAND_WG = Path("/rand-wg")
NR3, NR4 = "+4961823333", "+4961824444"
KLINGELT = "03027996"           # Amt: klingelt 40 s, nimmt dann an (Echo)
RAND_DA: list = []


def rand_sh(befehl: str, datei: str, sekunden: float = 60) -> str:
    """Befehl an los.sh, das das Ergebnis als datei im Volume von rand-wg ablegt"""
    pfad = RAND_WG / datei
    pfad.unlink(missing_ok=True)
    print(befehl, flush=True)
    warten(pfad.exists, f"los.sh beantwortet {befehl} nicht", sekunden)
    return pfad.read_text(errors="replace")


def rand_log(teil: str, muster: str) -> list[str]:
    """Zeilen mit muster aus dem Protokoll von teil (rand, zentrale, web, asterisk, amt, relay)"""
    abschnitte, aktuell = {}, None
    for z in rand_sh("RANDLOG", "randlog").splitlines():
        if z.startswith("== "):
            aktuell = z[3:].strip()
            abschnitte[aktuell] = []
        elif aktuell:
            abschnitte[aktuell].append(z)
    return [z for z in abschnitte.get(teil, []) if muster in z]


def app_draussen(lab, name: str, app: str = "") -> Phone:
    """App draußen am Rand anmelden; beim ersten Mal bis 120 s warten (Rand, TLS-Zertifikat und HA1 kommen per Abruf)"""
    ende = time.time() + (5 if RAND_DA else 120)
    while True:
        try:
            p = lab.phone(name, app)
            RAND_DA.append(True)
            return p
        except (Fehler, OSError) as e:
            if time.time() > ende:
                raise Fehler(f"{name} am Rand nicht angemeldet: {e}") from None
            for x in [x for x in lab.phones if x.device == name]:
                lab.phones.remove(x)
                x.running = False
                try:
                    x.sock.close()
                except OSError:
                    pass
            time.sleep(3)


def rand_id() -> int:
    return next(x["id"] for x in ruf("GET", "/api/anlage")["standorte"] if x["name"] == einr.RAND_NAME)


def rand_leitung(name: str) -> int | None:
    return next((x["id"] for x in ruf("GET", "/api/anlage")["leitungen"] if x["name"] == name), None)


def rand_tunnel(an: bool, warten_auf: bool = True) -> None:
    """Tunnel zum Rand an/aus; wartet, bis der Rand den Notbetrieb beginnt/beendet"""
    muster = "Notbetrieb beendet" if an else "Zentrale nicht erreichbar"
    vorher = len(rand_log("rand", muster))
    print("RANDTUNNELAN" if an else "RANDTUNNELAUS", flush=True)
    if warten_auf:
        warten(lambda: len(rand_log("rand", muster)) > vorher, f"Rand meldet nicht „{muster}“", 40)


def amt_aor(konto: str) -> list[str]:
    """Anmeldungen beim Amt: Adressen der Contacts von konto3/konto4"""
    return re.findall(r"Contact:\s+\S+/sip:[^@\s]*@([0-9.]+)", rand_sh("AMTAOR" + konto[-1], "amtaor" + konto[-1]))


def amt_ruft_rand(konto: str, von: str = "+491701234567") -> None:
    """Das Amt ruft die Anmeldung von konto (Request-URI = Contact, wie ein Anbieter mit „nur Kontoname“). Sind Rand
    und Zentrale angemeldet (Mehrfach), immer die des Rands: Dial(PJSIP/konto4) nimmt sonst irgendeinen Contact, im
    Notbetrieb landete der Anruf dann bei der Zentrale (RP6 klingelte je nach Reihenfolge nicht; Gabeln prüft RP11)"""
    kanal = f"PJSIP/{konto}"
    uris = re.findall(r"^\s*contact\s+:\s+(sip:\S+)", rand_sh("AMTAOR" + konto[-1], "amtaor" + konto[-1]), re.M)
    beim_rand = [u for u in uris if f"@{RAND[0]}:" in u]
    if len(uris) > 1 and beim_rand:
        kanal += "/" + beim_rand[0]
    amt(f"Action: Originate\r\nChannel: {kanal}\r\nApplication: Echo\r\nAsync: true\r\nTimeout: 30000\r\n"
        f"CallerID: <{von}>")


def rand_einrichten() -> int:
    """Leitungen und Rufnummern am Rand (mehrfach aufrufbar); 21 wählt über Rand 3. Rückgabe: ID des Rands"""
    rid = rand_id()
    kw = os.environ["AMT_KENNWORT"]
    for name, konto, nr, ziel, nb, w in (("Rand 3", "konto3", NR3, "21", None, {"ersatz": 1, "mehrfach": 0}),
                                         ("Rand 4", "konto4", NR4, "30", "22", {"ersatz": 0, "mehrfach": 1})):
        werte = {"name": name, "art": "provider", "standort": rid, "host": "amt.test", "benutzer": konto, "gerufen": "fest",
                 "ausland": 0, "minuten": 120, "gleichzeitig": 2, **w}
        lid = rand_leitung(name)
        if lid is None:
            ruf("PUT", "/api/anlage/leitung/neu", {**werte, "kennwort": kw})
            lid = rand_leitung(name)
        else:
            leitung(lid, **werte)
        ruf("PUT", f"/api/anlage/rufnummer/{nr}", {"neu": nr not in {x["e164"] for x in ruf("GET", "/api/anlage")["rufnummern"]},
                                                  "leitung": lid, "ziel": ziel, "notbetrieb_an": nb})
    l3 = rand_leitung("Rand 3")
    ruf("PUT", f"/api/anlage/standort/{rid}", {"name": einr.RAND_NAME, "vorwahl": "6182", "notruf_leitung": l3,
                                               "art": "rand", "proxy_adresse": os.environ["RAND_ADRESSE"]})
    abgehend_21(NR3)
    # Anmeldungen: konto3 nur über den Rand, konto4 über den Rand und direkt von der Zentrale
    # Nach einem Ersatz der Zentrale (RP9, RP10) gibt die Zentrale erst ab, dann meldet der Rand wieder an (bis ~4 min)
    ende = time.time() + 240
    while (stand := amt_aor("konto3")) != [f"{RAND_NETZ}.5"]:
        check(time.time() < ende, f"konto3 nicht (nur) vom Rand angemeldet: {stand}")
        time.sleep(2)
    warten(lambda: sorted(amt_aor("konto4")) == sorted([f"{RAND_NETZ}.5", HOST_IP]),
           f"konto4 nicht vom Rand und von der Zentrale angemeldet: {amt_aor('konto4')}", 120)
    # Der Rand ruft nur alle 60 s ab: Notbetrieb-Abläufe brauchen den Absender von 21 von eben (nicht den eines früheren
    # Ablaufs, z. B. NR4 aus RP2/RP13 oder NR1 aus leitungen_anlegen)
    def absender():
        m = re.search(r"name: as:21\s.*?value:\s*(\S+)", rand_sh("RANDNB", "randnb"), re.S)
        return m[1] if m else None
    warten(lambda: absender() == NR3, "Rand kennt den Absender NR3 von 21 nicht", 100)
    return rid


def randlauf(f):
    """Abläufe RP: Grundzustand wie A, dazu die Leitungen am Rand; Tunnel danach immer wieder an"""
    def lauf(lab):
        leitungen_anlegen()
        rand_einrichten()
        amt_befehl("database deltree amt")
        try:
            return f(lab)
        finally:
            print("RANDTUNNELAN", flush=True)
            # Notbetrieb erst beenden lassen: sonst meldet der Rand im nächsten Ablauf beim Trennen nichts Neues
            warten(rand_tunnel_steht, "Rand bleibt im Notbetrieb", 75)
    lauf.__name__ = f.__name__
    return scenario(lauf)


def amt_neu(vorher: int) -> list[list[str]]:
    return gesehen()[vorher:]


@randlauf
def rp1_amt_an_anschluss(lab):
    """Amt ruft NR3 über den Rand: Tischtelefon innen (LABa) und App draußen (LABr) klingeln, die App nimmt an, Ton in
    beide Richtungen (Echo des Amts); gerufen fest: Anbieter -> Nummer -> App über den Rand"""
    r, a = app_draussen(lab, "LABr"), lab.phone("LABa")
    amt_ruft_rand("konto3")
    rr, ra = r.wait_incoming(10), a.wait_incoming(10)
    check(rr and ra, f"es klingelt nicht überall: App draußen {bool(rr)}, Tischtelefon {bool(ra)}")
    check("+491701234567" in rr.invite.header("from"), f"Anrufer an der App: {rr.invite.header('from')}")
    rr.answer()
    check(ra.wait_state("ended", 5), "Tischtelefon klingelt nach dem Annehmen weiter")
    echo(rr, "App draußen: ")
    check(rr.remote_rtp and rr.remote_rtp[0] == RAND[0], f"Medien der App nicht vom Rand: {rr.remote_rtp}")
    rr.hangup()
    warten(lambda: amt_gespraeche() == 0, "Amt hat das Gespräch noch", 5)
    return "ok, App draußen und Tischtelefon klingeln, Echo über den Rand"


@randlauf
def rp2_app_draussen_hinaus(lab):
    """App draußen (21) wählt das Amt: über Zentrale und Leitung Rand 3, Absender wie [raus] (NR3); Echo. Dazu: 21 innen
    über Rand 4 (mehrfach) an eine Nummer, die 40 s klingelt: genau ein Anruf beim Anbieter, dann Echo (fr_inv des Rands
    bleibt bei 180 s trotz t_set_fr); nochmal mit Auflegen nach 40 s"""
    r, a = app_draussen(lab, "LABr"), lab.phone("LABa")
    vorher = len(gesehen())
    d = waehlen(r, ECHO)
    g = amt_neu(vorher)
    check(len(g) == 1 and g[0][0] == "+493027999" and g[0][3] == "konto3" and f"sip:{NR3}@" in g[0][2],
          f"Amt sieht {g} (erwartet +493027999, PAI {NR3}, Konto konto3)")
    echo(d, "App draußen hinaus: ")
    d.hangup()
    warten(lambda: amt_gespraeche() == 0, "Amt hat das Gespräch noch", 5)
    abgehend_21(NR4)
    for auflegen in (False, True):
        vorher = len(gesehen())
        t0 = time.time()
        d = a.call(KLINGELT)
        if auflegen:
            time.sleep(40)
            check(d.state == "ringing", f"nach 40 s Klingeln: {d.state} {d.status}")
            d.hangup()
            time.sleep(2)
        else:
            check(d.wait_state("up", 60), f"nach 60 s nicht verbunden: {d.state} {d.status}")
            check(time.time() - t0 > 35, f"schon nach {time.time() - t0:.0f} s verbunden")
            echo(d, "nach 40 s Klingeln: ")
            d.hangup()
        warten(lambda: amt_gespraeche() == 0, "Amt hat das Gespräch noch", 8)
        g = amt_neu(vorher)
        check(len(g) == 1 and g[0][3] == "konto4", f"{'Auflegen' if auflegen else 'Annehmen'} nach 40 s: Anbieter sah {g}")
    return "ok, Absender NR3, Echo; 40 s Klingeln: je genau ein Anruf beim Anbieter"


@randlauf
def rp3_adressen(lab):
    """Gegenstelle ruft anna@anlage.test über den Rand: App draußen und Tischtelefon klingeln, Echo; zurück: Tischtelefon
    innen und App draußen (Haarnadel über den Rand) wählen bob@fremd.test, Echo"""
    r, a = app_draussen(lab, "LABr"), lab.phone("LABa")
    warten(lambda: gegen_gespraeche() == 0, "bei der Gegenstelle läuft noch ein Gespräch")
    gegen_befehl("database deltree gegen")
    gegen_befehl("database deltree ruf")
    # sip.anlage.test für die Gegenstelle selbst = Rand (wie in Wirklichkeit), sonst gingen ACK und BYE an die Zentrale
    rand_sh("GEGENRAND", "gegenrand")
    try:
        return _rp3(r, a)
    finally:
        rand_sh("GEGENZENTRALE", "gegenzentrale")
        time.sleep(2)   # TTL 1 s: danach gelten wieder die Namen der Zentrale (D-Abläufe)


def _rp3(r, a) -> str:
    time.sleep(2)
    vorher = len(rand_log("rand", "an die Zentrale"))
    gegen_ruft("anna", von="rand")
    rr, ra = r.wait_incoming(10), a.wait_incoming(10)
    check(rr and ra, f"Adressanruf klingelt nicht überall: App {bool(rr)}, Tischtelefon {bool(ra)}")
    check("<sip:bob@fremd.test>" in rr.invite.header("from"), f"Absender: {rr.invite.header('from')}")
    rr.answer()
    echo(rr, "Adressanruf von draußen: ")
    rr.hangup()
    check(len(rand_log("rand", "an die Zentrale")) > vorher, "Adressanruf lief nicht über den Rand")
    warten(lambda: gegen_gespraeche() == 0, "Gegenstelle hängt noch", 8)
    for p in (a, r):
        vorher = len(rand_log("rand", "Wahl der Zentrale an"))
        hinaus(p, "bob@fremd.test")
        check(len(rand_log("rand", "Wahl der Zentrale an")) > vorher, f"{p.device}: Adressanruf nicht über den Rand")
    return "ok, beide Richtungen über den Rand, Haarnadel der App mit Echo"


def https_rand(pfad: str, kopf: dict | None = None, quelle: str = "") -> tuple[int, dict]:
    """GET https://<Rand>/<pfad> über Traefik des Rands, von der Adresse quelle (App draußen)"""
    import http.client
    import ssl
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
    c = http.client.HTTPSConnection(RAND[0], 443, timeout=10, context=ctx, source_address=(quelle or RAND_IP["LABr"], 0))
    c.request("GET", pfad, headers={"Host": "sip.anlage.test", **(kopf or {})})
    a = c.getresponse()
    text = a.read().decode(errors="replace")
    try:
        return a.status, json.loads(text)
    except ValueError:
        return a.status, {"text": text[:200]}


def rand_koppeln_versuch(quelle: str, xff: str = "") -> int:
    """POST /client/v1/standort/koppeln mit falschem Code über Traefik des Rands von quelle (draußen); Status"""
    import http.client
    import ssl
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
    c = http.client.HTTPSConnection(RAND[0], 443, timeout=10, context=ctx, source_address=(quelle, 0))
    c.request("POST", "/client/v1/standort/koppeln", body=json.dumps({"code": "falschFALSCHfalsch1234", "wg_pub": "A" * 43 + "="}),
              headers={"Host": "sip.anlage.test", "Content-Type": "application/json", **({"X-Forwarded-For": xff} if xff else {})})
    a = c.getresponse()
    text = a.read().decode(errors="replace")
    return a.status if a.status != 429 or "Fehlversuche" in text else -429      # -429: Traefik, nicht telrise


@randlauf
def rp4_client_ueber_traefik(lab):
    """/client/v1/… über Traefik des Rands: push_key nur über https; telrise sieht die Adresse der App (Sperre je
    Adresse nach 10 Fehlversuchen trifft nur sie), ein gefälschtes X-Forwarded-For ändert daran nichts"""
    q1, q2 = f"{RAND_NETZ}.23", f"{RAND_NETZ}.24"
    pfad = "/client/v1/info?device=LABr&ext=21&tls=1&instance=00000000-0000-4000-8000-000000000001"
    schl = {"Authorization": f"Bearer {KEY}"}
    ende = time.time() + 90
    while True:
        try:
            st, info = https_rand(pfad, schl, quelle=q1)
        except OSError as e:
            st, info = 0, {"fehler": str(e)}
        if st == 200:
            break
        check(time.time() < ende, f"/client/v1/info über den Rand: {st} {info}")
        time.sleep(3)
    check(info.get("push_key"), f"kein push_key über https: {sorted(info)}")
    # über http am Rand (Port 80): kein push_key
    try:
        import http.client
        c = http.client.HTTPConnection(RAND[0], 80, timeout=10, source_address=(q1, 0))
        c.request("GET", pfad, headers={"Host": "sip.anlage.test", **schl})
        a = c.getresponse()
        roh = a.read().decode(errors="replace")
        check(a.status != 200 or "push_key" not in roh, f"über http: {a.status} mit push_key")
        http_st = a.status
    except OSError as e:
        http_st = f"keine Verbindung ({type(e).__name__})"
    st = [rand_koppeln_versuch(q1, xff=f"{RAND_NETZ}.99") for _ in range(12)]
    check(-429 not in st, f"Traefik des Rands begrenzt: {st}")
    check(st[-1] == 429, f"nach 12 Fehlversuchen von {q1} keine Sperre: {st}")
    st2 = rand_koppeln_versuch(q2)
    check(st2 == 403, f"{q2} mit gesperrt: {st2}")
    st3 = rand_koppeln_versuch(q2, xff=q1)
    check(st3 == 403, f"{q2} mit X-Forwarded-For {q1}: {st3} (telrise hält die Anfrage für {q1})")
    return f"ok, push_key über https, http: {http_st}, Sperre nur für {q1}, XFF wirkungslos"


@randlauf
def rp5_notbetrieb_hinaus(lab):
    """Tunnel weg: App draußen (21) wählt das Amt über Leitung Rand 3 direkt am Rand (Absender NR3), Echo; Ausland ohne
    Freigabe 403"""
    r = app_draussen(lab, "LABr")
    rand_tunnel(False)
    t0 = time.time()
    r.register()                     # im Notbetrieb am Registrar des Rands
    vorher = len(gesehen())
    d = waehlen(r, ECHO)
    g = amt_neu(vorher)
    try:
        check(len(g) == 1 and g[0][0] == "+493027999" and g[0][3] == "konto3" and f"sip:{NR3}@" in (g[0][2] + g[0][1]),
              f"Amt sieht {g} im Notbetrieb")
        echo(d, "Notbetrieb hinaus: ")
    finally:
        d.hangup()                   # sonst hängt das Gespräch in den nächsten Ablauf
    warten(lambda: amt_gespraeche() == 0, "Amt hat das Gespräch noch", 5)
    vorher = len(gesehen())
    d = r.call("004330123456")
    check(d.wait_state("ended", 8) and d.status == 403, f"Ausland im Notbetrieb: {d.state} {d.status} {d.antwort}")
    check(len(gesehen()) == vorher, "Ausland kam beim Amt an")
    check(time.time() - t0 < RAND_ERSATZ, "zu langsam, Ersatz der Zentrale hätte schon greifen können")
    r.register(0)                    # Notbetrieb-Anmeldung am Rand abmelden: RP6 erwartet den Weg über Push
    return f"ok, Absender NR3, Echo, Ausland: {d.antwort}"


RAND_ERSATZ = 20                # RAND_ERSATZ_NACH der Testanlage (anlage-web)


def rand_nb_warten(lid: int, ziel: str | None) -> None:
    """bis der Rand im Abruf rf:<lid> = ziel (None: kein Eintrag) hat"""
    def da():
        m = re.search(rf"rf:{lid}\b.*?value:\s*(\S+)", rand_sh("RANDNB", "randnb"), re.S)
        return (m[1] if m else None) == ziel
    warten(da, f"Rand hat rf:{lid} = {ziel} nicht", 100)


def pushes() -> list:
    with urllib.request.urlopen(f"http://{os.environ['PUSH']}/pushes", timeout=5) as a:
        return json.loads(a.read())


def push_leeren() -> None:
    urllib.request.urlopen(urllib.request.Request(f"http://{os.environ['PUSH']}/pushes", method="DELETE"), timeout=5).read()


@randlauf
def rp6_notbetrieb_herein(lab):
    """Tunnel weg, Amt ruft über Rand 4: Ziel Anschluss 21 (App mit Push: Push über die Attrappe, die App klingelt),
    Ziel Gruppe 30 mit Ersatz 22 (LABr2 klingelt), ohne Ersatz 480"""
    l4 = rand_leitung("Rand 4")
    ergebnis = []
    for ziel, nb, geraet in (("21", "21", "LABr"), ("30", "22", "LABr2"), ("30", None, None)):
        ruf("PUT", f"/api/anlage/rufnummer/{NR4}", {"leitung": l4, "ziel": ziel, "notbetrieb_an": nb})
        rand_nb_warten(l4, nb)
        app = None
        if geraet:
            prid = secrets_hex(32)
            app = app_draussen(lab, geraet, f";telrise-srtp=1;pn-provider=apns;pn-prid={prid}:voip;pn-param=TEAM.app.voip")
        push_leeren()
        rand_tunnel(False)
        vorher = len(rand_log("rand", "keine App für"))
        amt_ruft_rand("konto4")
        if app:
            rr = app.wait_incoming(15)
            check(rr, f"Notbetrieb: {geraet} klingelt nicht (Ziel {ziel}, Ersatz {nb})")
            if geraet == "LABr":
                warten(lambda: any(prid in json.dumps(x) for x in pushes()), f"kein Push an {geraet}: {pushes()}", 10)
            rr.answer()
            echo(rr, f"Notbetrieb herein {geraet}: ")
            rr.hangup()
            ergebnis.append(f"{ziel}->{geraet}")
        else:
            warten(lambda: len(rand_log("rand", "ohne Ziel")) + len(rand_log("rand", "keine App für")) > vorher,
                   "Rand meldet keinen abgewiesenen Anruf", 20)
            ergebnis.append("480")
        warten(lambda: amt_gespraeche() == 0, "Amt hat das Gespräch noch", 30)
        rand_tunnel(True)
        for p in [x for x in lab.phones if x.device.startswith("LABr")]:
            lab.phones.remove(p)
            p.close()
    return "ok, " + ", ".join(ergebnis)


def secrets_hex(n: int) -> str:
    import secrets
    return secrets.token_hex(n)


@randlauf
def rp7_notbetrieb_notruf(lab):
    """Tunnel weg: App draußen wählt NOTRUF_TEST über die Notrufleitung des Rands (Rand 3); Absender NR3"""
    r = app_draussen(lab, "LABr")
    rand_tunnel(False)
    r.register()
    vorher = len(gesehen())
    d = waehlen(r, NOTRUF_TEST)
    g = amt_neu(vorher)
    check(len(g) == 1 and g[0][0] == NOTRUF_TEST and g[0][3] == "konto3", f"Notruf: Amt sieht {g}")
    echo(d, "Notruf im Notbetrieb: ")
    d.hangup()
    return f"ok, {g[0]}"


@randlauf
def rp15_notruf_tunnel_eben_tot(lab):
    """Notruf einer App draußen geht erst an die Zentrale. Tunnel steht: deren Antwort gilt (NOTRUF_TEST ist an der
    Zentrale kein Notruf, 404), kein Ausweichen auf die Leitung des Rands. Tunnel eben gestorben, der Rand hält die
    Zentrale noch für erreichbar (dispatcher erst nach 10-12 s): NOTRUF_TEST geht nach 3 s ohne Antwort der Zentrale
    über die Notrufleitung des Rands (Rand 3, konto3) hinaus, Ton, Auflegen am Rand zu Ende geführt"""
    r = app_draussen(lab, "LABr")
    r.register()
    vorher_z, vorher_n = len(rand_log("rand", f"Notruf {NOTRUF_TEST} von")), len(rand_log("rand", "Zentrale antwortet nicht"))
    vorher = len(gesehen())
    d = r.call(NOTRUF_TEST)
    check(d.wait_state("ended", 8) and d.status == 404, f"Notruf mit Tunnel: {d.state}, Status {d.status} statt 404")
    check(amt_neu(vorher) == [], f"Notruf mit Tunnel kam beim Amt an: {amt_neu(vorher)}")
    check(len(rand_log("rand", f"Notruf {NOTRUF_TEST} von")) > vorher_z, "Notruf ging nicht an die Zentrale")
    check(len(rand_log("rand", "Zentrale antwortet nicht")) == vorher_n, "Notruf mit Tunnel über die Leitung des Rands")
    rand_tunnel(False, warten_auf=False)
    t0 = time.time()
    vorher = len(gesehen())
    d = waehlen(r, NOTRUF_TEST)
    dauer = time.time() - t0
    nb = [x for x in rand_log("rand", "Notbetrieb") if "Zentrale nicht erreichbar" in x]
    g = amt_neu(vorher)
    check(len(g) == 1 and g[0][0] == NOTRUF_TEST and g[0][3] == "konto3", f"Notruf bei totem Tunnel: Amt sieht {g}")
    check(len(rand_log("rand", "Zentrale antwortet nicht")) > vorher_n, "Rand nahm die Notrufleitung nicht wegen der Zentrale")
    echo(d, "Notruf bei eben totem Tunnel: ")
    d.hangup()
    check(d.wait_state("ended", 5), "Auflegen bei totem Tunnel")
    warten(lambda: amt_gespraeche() == 0, "Amt hat nach dem Auflegen noch ein Gespräch", 10)
    # Notbetrieb erst beginnen lassen, sonst sieht der Abschluss (Tunnel wieder an) einen veralteten Zustand
    warten(lambda: not rand_tunnel_steht(), "Rand merkt den toten Tunnel nicht", 40)
    return f"ok, angenommen nach {dauer:.1f} s, Notbetrieb des Rands {'schon' if nb else 'noch nicht'} gemeldet"


@randlauf
def rp8_zentrale_zurueck(lab):
    """Zentrale wieder da: Rand beendet den Notbetrieb binnen 70 s, Amt -> NR3 -> 21 klingelt über die Zentrale bei App
    und Tischtelefon, je genau einmal"""
    r, a = app_draussen(lab, "LABr"), lab.phone("LABa")
    rand_tunnel(False)
    r.register()                       # Anmeldung im Notbetrieb (Registrar des Rands)
    t0 = time.time()
    rand_tunnel(True)
    dauer = time.time() - t0
    check(dauer < 70, f"Notbetrieb endet erst nach {dauer:.0f} s")
    r.register()
    vorher = len(rand_log("zentrale", "am Rand-Proxy an Asterisk"))
    amt_ruft_rand("konto3")
    rr, ra = r.wait_incoming(10), a.wait_incoming(10)
    check(rr and ra, f"nach dem Notbetrieb: App {bool(rr)}, Tischtelefon {bool(ra)}")
    check(r.wait_incoming(4) is None, "App klingelt doppelt")
    check(len(rand_log("zentrale", "am Rand-Proxy an Asterisk")) > vorher, "Anruf lief nicht über die Zentrale")
    ra.answer()
    echo(ra, "nach dem Notbetrieb: ")
    ra.hangup()
    return f"ok, Notbetrieb beendet nach {dauer:.0f} s, ein Klingeln"


@randlauf
def rp9_tunnel_stirbt_im_gespraech(lab):
    """Gespräch Amt -> NR3 -> Tischtelefon über den Rand; Tunnel weg: beide Seiten bekommen BYE (Amt und Gerät),
    rtpengine des Rands hat danach keine offene Sitzung"""
    a = lab.phone("LABa")
    amt_ruft_rand("konto3")
    ra = a.wait_incoming(10)
    check(ra, "Tischtelefon klingelt nicht")
    ra.answer()
    echo(ra, "vor dem Abbruch: ")
    print("RANDTUNNELAUS", flush=True)
    t0 = time.time()
    check(ra.wait_state("ended", 150), "Gerät bekommt kein BYE")
    t_geraet = time.time() - t0
    warten(lambda: amt_gespraeche() == 0, "Amt hat das Gespräch noch", 150)
    t_amt = time.time() - t0
    # Das BYE des Dialog-Moduls läuft nicht durch das Skript (kein rtpengine_delete): rtpengine räumt nach --timeout=60
    # ohne Pakete auf, also bis etwa 60 s nach dem BYE an das Amt
    warten(lambda: "offen=0" in rand_sh("RANDRTP", "randrtp"), "rtpengine des Rands hat noch Sitzungen", 240)
    return f"ok, BYE am Gerät nach {t_geraet:.0f} s, Amt nach {t_amt:.0f} s, rtpengine leer nach {time.time() - t0:.0f} s"


@randlauf
def rp10_ersatz_zentrale(lab):
    """Leitung Rand 3 (Ersatz, nur eine Anmeldung): Tunnel weg -> Rand meldet nach RAND_ERSATZ_NACH ab, erst danach
    meldet die Zentrale selbst an (nie beide); Anruf vom Amt kommt direkt an; Neustart von telrise im Ersatz lässt die
    Anmeldung stehen; Tunnel zurück -> Zentrale gibt ab, Rand meldet wieder an"""
    a = lab.phone("LABa")
    rand_tunnel(False)
    t0, folge = time.time(), []
    while time.time() - t0 < 420:
        jetzt = tuple(sorted(amt_aor("konto3")))
        if not folge or folge[-1] != jetzt:
            folge.append(jetzt)
        if jetzt == (HOST_IP,):
            break
        time.sleep(2)
    dauer = time.time() - t0
    check(folge[-1] == (HOST_IP,), f"Zentrale meldet nicht an: {folge}")
    check(() in folge and folge.index(()) < folge.index((HOST_IP,)), f"Reihenfolge der Anmeldungen: {folge}")
    check(all(len(x) <= 1 for x in folge), f"beide angemeldet: {folge}")
    check(rand_log("web", "Ersatz Zentrale"), "telrise meldet den Ersatz nicht")
    amt_ruft_rand("konto3")
    ra = a.wait_incoming(10)
    check(ra, "Ersatz: Tischtelefon klingelt nicht")
    ra.answer()
    echo(ra, "Ersatz herein: ")
    ra.hangup()
    vorher = len(gesehen())
    d = waehlen(a, ECHO)
    g = amt_neu(vorher)
    check(len(g) == 1 and g[0][3] == "konto3", f"Ersatz hinaus: {g}")
    echo(d, "Ersatz hinaus: ")
    d.hangup()
    print("WEBNEU", flush=True)
    time.sleep(5)
    warten(lambda: ruf_ok(), "telrise kommt nicht wieder", 90)
    time.sleep(30)
    check(amt_aor("konto3") == [HOST_IP], f"nach Neustart von telrise: {amt_aor('konto3')}")
    t1 = time.time()
    rand_tunnel(True)
    zurueck = []
    while time.time() - t1 < 240:
        jetzt = tuple(sorted(amt_aor("konto3")))
        if not zurueck or zurueck[-1] != jetzt:
            zurueck.append(jetzt)
        if jetzt == (f"{RAND_NETZ}.5",) and rand_log("rand", "wieder angemeldet"):
            break
        time.sleep(2)
    check(zurueck[-1] == (f"{RAND_NETZ}.5",), f"Rand meldet nicht wieder an: {zurueck}")
    check(all(len(x) <= 1 for x in zurueck), f"beim Zurückgeben beide angemeldet: {zurueck}")
    return (f"ok, Ersatz nach {dauer:.0f} s ({' -> '.join(map(str, folge))}), zurück nach {time.time() - t1:.0f} s "
            f"({' -> '.join(map(str, zurueck))})")


def ruf_ok() -> bool:
    try:
        ruf("GET", "/api/anlage")
        return True
    except Exception:
        return False


@randlauf
def rp11_mehrfach_gabel(lab):
    """Rand 4 (Mehrfachanmeldung): das Amt gabelt mit derselben Call-ID an Rand und Zentrale -> ein Klingeln am Gerät,
    die zweite Kopie bekommt 482; Ton in beide Richtungen"""
    a, b = lab.phone("LABa"), lab.phone("LABb")
    f2b = {t: len(rand_log(t, "F2B:")) for t in ("f2b-zentrale", "f2b-rand")}
    erg: list = []
    th = threading.Thread(target=lambda: erg.append(rand_sh("GABEL", "gabel", 90)), daemon=True)
    th.start()
    ra = a.wait_incoming(15)
    check(ra, "Gabel: Tischtelefon klingelt nicht")
    ra.answer()
    gehoert = ra.hears()
    check(a.wait_incoming(3) is None, "Tischtelefon klingelt doppelt")
    th.join(60)
    check(erg, "gabel.py liefert nichts")
    out = json.loads(erg[0].strip().splitlines()[-1])
    check(not out["fehler"], f"Gabel: {out}")
    codes = [c for x in out["antworten"].values() for c in x if c >= 200]
    check(sorted(codes) == [200, 482], f"Gabel: Antworten {out['antworten']}")
    check(gehoert == {0x5B} and out["gehoert"] == [a.tone], f"Ton: Gerät {sorted(gehoert)}, Amt {out['gehoert']}")
    # die zweite Kopie ist ein legitimer Anruf des Anbieters: 482 ohne F2B an der Zentrale
    for t, n in f2b.items():
        neu = rand_log(t, "F2B:")
        check(len(neu) == n, f"Gabel: {t} {n} -> {len(neu)}: {neu[n:]}")
    return f"ok, {out['antworten']}, kein neues F2B ({f2b})"


@randlauf
def rp14_lange_gespraeche(lab):
    """Gespräche über eine Leitung am Rand bei stehendem Tunnel dauern länger als die Keepalive-Fragen des Rands
    (ka_interval 30, ka_failed_limit 2: scheiterten die OPTIONS über Zentrale/topos/Asterisk, käme nach 60–75 s BYE):
    Amt -> Rand 3 -> Tischtelefon innen und App draußen -> Amt über Rand 3, je 95 s, kein BYE, Echo am Ende"""
    r, a = app_draussen(lab, "LABr"), lab.phone("LABa")

    def halten(d, text: str) -> None:
        t0 = time.time()
        echo(d, f"{text} am Anfang: ")
        while time.time() - t0 < 95:
            time.sleep(5)
            check(d.state == "up" and d.bye is None,
                  f"{text}: nach {time.time() - t0:.0f} s beendet ({d.state}, BYE {bool(d.bye)})")
            check(amt_gespraeche() == 1, f"{text}: Amt hat nach {time.time() - t0:.0f} s {amt_gespraeche()} Gespräche")
        echo(d, f"{text} nach 95 s: ")
        d.hangup()
        warten(lambda: amt_gespraeche() == 0, f"{text}: Amt hat das Gespräch noch", 5)

    amt_ruft_rand("konto3")
    ra, rr = a.wait_incoming(10), r.wait_incoming(10)
    check(ra and rr, f"es klingelt nicht überall: Tischtelefon {bool(ra)}, App draußen {bool(rr)}")
    ra.answer()
    check(rr.wait_state("ended", 5), "App klingelt nach dem Annehmen weiter")
    halten(ra, "herein")
    vorher = len(gesehen())
    d = waehlen(r, ECHO)
    g = amt_neu(vorher)
    check(len(g) == 1 and g[0][3] == "konto3", f"hinaus: Amt sieht {g} (erwartet Konto konto3)")
    halten(d, "hinaus")
    return "ok, herein und hinaus über Rand 3 je 95 s ohne BYE, Echo am Ende"


def kuerzel_rand(konto: str) -> str:
    m = re.search(rf"Contact:\s+\S+/sip:([^@\s]+)@{re.escape(RAND_NETZ)}\.5", rand_sh("AMTAOR" + konto[-1], "amtaor" + konto[-1]))
    check(m, f"keine Anmeldung von {konto} vom Rand")
    return m[1]


def sip_roh(quelle: str, ziel: tuple[str, int], text: str, warten_s: float = 5) -> str:
    """eine SIP-Anfrage per UDP von quelle; erste Antwort ab 180 (oder 4xx/5xx), sonst \"\" """
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind((quelle, 0))
    s.settimeout(0.5)
    text = text.replace("@PORT@", str(s.getsockname()[1]))
    s.sendto(text.encode(), ziel)
    ende, letzte = time.time() + warten_s, ""
    while time.time() < ende:
        try:
            a = s.recv(65535).decode(errors="replace").split("\r\n", 1)[0]
        except socket.timeout:
            continue
        letzte = a
        if not a.startswith("SIP/2.0 1"):
            break
    s.close()
    return letzte


@randlauf
def rp12_faelschungen(lab):
    """Fälschungen: INVITE mit Kürzel und X-Telrise-Quelle/X-Telrise-Amt-Leitung von einer fremden Adresse draußen (kein
    Anbieter) -> abgelehnt, nichts klingelt; App mit gefälschten Kopfzeilen -> wie ohne; aus dem Tunnel von einer
    Standortadresse mit X-Telrise-Rand -> 403"""
    a, r = lab.phone("LABa"), app_draussen(lab, "LABr")
    l3 = rand_leitung("Rand 3")
    k = kuerzel_rand("konto3")
    q = f"{RAND_NETZ}.25"
    sdp = f"v=0\r\no=x 1 1 IN IP4 {q}\r\ns=-\r\nc=IN IP4 {q}\r\nt=0 0\r\nm=audio 4000 RTP/AVP 8\r\n"
    inv = (f"INVITE sip:{k}@{RAND_NETZ}.5:5060 SIP/2.0\r\nVia: SIP/2.0/UDP {q}:@PORT@;branch=z9hG4bK{secrets_hex(6)};rport\r\n"
           f"Max-Forwards: 70\r\nFrom: <sip:+491701234567@amt.test>;tag=f1\r\nTo: <sip:{k}@amt.test>\r\n"
           f"Call-ID: {secrets_hex(8)}@x\r\nCSeq: 1 INVITE\r\nContact: <sip:x@{q}:@PORT@>\r\n"
           f"X-Telrise-Quelle: {RAND_NETZ}.30:5060\r\nX-Telrise-Amt-Leitung: {l3}\r\nX-Telrise-Rand: leitung\r\n"
           f"Content-Type: application/sdp\r\nContent-Length: {len(sdp)}\r\n\r\n{sdp}")
    st1 = sip_roh(q, (f"{RAND_NETZ}.5", 5060), inv)
    check(not st1 or re.match(r"SIP/2.0 4", st1), f"fremde Adresse mit Kürzel: {st1}")
    check(a.wait_incoming(4) is None, "fremde Adresse mit Kürzel: Tischtelefon klingelt")
    vorher = len(gesehen())
    d = r.call(ECHO, extra=(f"X-Telrise-Quelle: {RAND_NETZ}.30:5060", f"X-Telrise-Amt-Leitung: {rand_leitung('Rand 4')}",
                            "X-Telrise-Rand: leitung"))
    check(d.wait_state("up", 10), f"App mit gefälschten Kopfzeilen: {d.state} {d.status}")
    g = amt_neu(vorher)
    check(len(g) == 1 and g[0][3] == "konto3", f"App mit Fälschung: Amt sieht {g}")
    d.hangup()
    tunnel = "nicht geprüft (ohne Standort)"
    if os.environ.get("STANDORT"):
        aus = rand_sh(f"RANDFAELSCHUNG {l3}", "randfaelschung")
        # X-Telrise-Rand gilt nur von der Tunneladresse des Rands; von einem Standort entfernt die Zentrale die Kopfzeilen,
        # die Anfrage ist dann eine gewöhnliche des Standort-Proxys ohne Anmeldung (407) - wirkungslos wie 403
        check(re.search(r"SIP/2.0 40[37]", aus), f"aus dem Tunnel von einer Standortadresse: {aus.strip()}")
        check(a.wait_incoming(3) is None, "Fälschung aus dem Tunnel: Tischtelefon klingelt")
        tunnel = aus.strip().splitlines()[-1] if aus.strip() else ""
    return f"ok, draußen: {st1 or 'keine Antwort'}, Tunnel: {tunnel}"


@randlauf
def rp13_toter_tunnel_mehrfach(lab):
    """Rand 4 (mehrfach), Tunnel tot: Kamailio der Zentrale antwortet 503, Asterisk wählt direkt (konto4 von der
    Zentrale), auch 9110; CANCEL vor jeder Antwort des Rands: kein 503, kein Ausweichen; Tunnel stirbt nach dem Klingeln:
    kein Ausweichen"""
    a = lab.phone("LABa")
    abgehend_21(NR4)
    # erst wählen, wenn der Tunnel sicher weg ist (los.sh trennt asynchron; sonst erreicht das INVITE den Rand noch)
    rand_tunnel(False)
    vorher = len(gesehen())
    t0 = time.time()
    d = a.call(ECHO)
    check(d.wait_state("up", 30), f"toter Tunnel: {d.state} {d.status}")
    bis = time.time() - t0
    g = amt_neu(vorher)
    check(len(g) == 1 and g[0][3] == "konto4",
          f"toter Tunnel: Amt sieht {g}, Kanäle {amt_befehl('database show amtx').strip().splitlines()[-3:]}")
    echo(d, "Ausweichen direkt: ")
    d.hangup()
    z503 = rand_log("zentrale", "Rand antwortet nicht")
    check(z503, "Kamailio der Zentrale meldet kein „Rand antwortet nicht“")
    vorher = len(gesehen())
    # Notruf an der Zentrale: 110 an das simulierte Amt (wie A8/A9; NOTRUF_TEST gilt nur im Notbetrieb vor Ort).
    # Standort 1 hat keine Notrufleitung (leitungen_anlegen), also die eigene Leitung Rand 4
    d = waehlen(a, "110")
    g = amt_neu(vorher)
    check(len(g) == 1 and g[0][0] == "110" and g[0][3] == "konto4", f"Notruf bei totem Tunnel: {g}")
    d.hangup()
    # CANCEL vor der ersten Antwort des Rands
    n503 = len(rand_log("zentrale", "Rand antwortet nicht"))
    vorher = len(gesehen())
    d = a.call(ECHO)
    time.sleep(1)
    d.hangup()
    time.sleep(8)
    check(len(gesehen()) == vorher, f"CANCEL vor der Antwort: Amt sah {amt_neu(vorher)}")
    check(len(rand_log("zentrale", "Rand antwortet nicht")) == n503, "CANCEL vor der Antwort: trotzdem 503")
    print("RANDTUNNELAN", flush=True)
    warten(lambda: rand_tunnel_steht(), "Tunnel kommt nicht wieder", 60)
    # Tunnel stirbt nach dem Klingeln
    vorher = len(gesehen())
    d = a.call(KLINGELT)
    warten(lambda: 180 in d.provisional or 183 in d.provisional, f"kein Klingeln: {d.provisional} {d.state}", 15)
    print("RANDTUNNELAUS", flush=True)
    d.wait_state("ended", 60)
    nach = (d.state, d.status, d.antwort)
    if d.state != "ended":
        d.hangup()
    time.sleep(3)
    g = amt_neu(vorher)
    check(len(g) == 1, f"Tunnel stirbt nach dem Klingeln: Anbieter sah {g}")
    print("RANDTUNNELAN", flush=True)
    warten(lambda: rand_tunnel_steht(), "Tunnel kommt nicht wieder", 60)
    # Tunnel stirbt sofort nach dem Wählen (nach 100 Trying, vor jeder Antwort des Anbieters): nur festhalten
    vorher = len(gesehen())
    d = a.call(ECHO)
    print("RANDTUNNELAUS", flush=True)
    d.wait_state("up", 30)
    frueh = (d.state, d.status, len(amt_neu(vorher)))
    if d.state == "up":
        d.hangup()
    time.sleep(3)
    frueh = (*frueh, len(amt_neu(vorher)))
    print("RANDTUNNELAN", flush=True)
    return (f"ok, Ausweichen nach {bis:.1f} s (Kamailio: Rand antwortet nicht, 503; direkt über konto4, auch 110), "
            f"Tunnel stirbt nach Klingeln: {nach}, ein Anruf beim Anbieter; Tunnel stirbt nach 100: Zustand {frueh[0]} "
            f"{frueh[1]}, Anrufe beim Anbieter {frueh[3]}")


@randlauf
def rp16_fax(lab):
    """Fax über Leitungen am Rand: Rand 4 (Anbieter kann T.38) empfängt ein langes Fax über T.38 (über 60 s ohne RTP,
    rtp_timeout darf nicht auflegen) und sendet; Rand 3 (Anbieter lehnt T.38 ab und nimmt
    sonst G.722) empfängt und sendet als Ton mit G.711"""
    faxe_anlegen()
    amt_befehl("database deltree fax")
    texte = []
    try:
        for name, konto, nr, art, seite in (("Rand 4", "konto4", NR4, "T38", "/tmp/lang.tif"),
                                            ("Rand 3", "konto3", NR3, "audio", "/tmp/seite.tif")):
            if konto == "konto3":      # eine Rufnummer mit Ziel 8100 bleibt sonst die eigene des Fax, abgehend ohne Wirkung
                ruf("PUT", f"/api/anlage/rufnummer/{NR4}", {"leitung": rand_leitung("Rand 4"), "ziel": "30", "notbetrieb_an": "22"})
            ruf("PUT", f"/api/anlage/rufnummer/{nr}", {"leitung": rand_leitung(name), "ziel": "8100", "notbetrieb_an": None})
            ruf("PUT", "/api/anlage/fax/8100", {"name": "Fax 8100", "mail": "", "abgehend": nr})
            uri = next(u for u in re.findall(r"^\s*contact\s+:\s+(sip:\S+)", rand_sh("AMTAOR" + konto[-1], "amtaor" + konto[-1]), re.M)
                       if f"@{RAND[0]}:" in u)
            t0 = time.time()
            fx, a = amt_faxt(f"PJSIP/{konto}/{uri}", seite, 400)
            dauer = time.time() - t0
            fax_ok(fx, a, art)
            check(art == "T38" or a[3] == "(alaw)", f"{name}: Empfang nicht mit G.711: {a}")
            check(art != "T38" or dauer > 75, f"das lange Fax dauerte nur {dauer:.0f} s, rtp_timeout ist nicht geprüft")
            vorher = len(amt_faxe())
            status, r = fax_senden(FAX_AMT, "8100")
            check(status == 200, f"{name}, Senden: {status} {r}")
            job = auftrag_fertig(r["job"]["id"])
            check(job["status"] == "SUCCESS", f"{name}, Auftrag: {job['status']} {job.get('error')}")
            check(gesehen()[-1][3] == konto, f"{name}: Amt sieht {gesehen()[-1]}")
            warten(lambda: len(amt_faxe()) > vorher, "das Amt meldet kein Fax", 10)
            check(any(x[0] == "SUCCESS" and x[3:] == [art, "(alaw)"] for x in amt_faxe()), f"{name}: Amt {amt_faxe()} (erwartet {art}, alaw)")
            texte.append(f"{name} {art} (Empfang {dauer:.0f} s)")
    finally:
        for nr, name, ziel, nb in ((NR3, "Rand 3", "21", None), (NR4, "Rand 4", "30", "22")):
            ruf("PUT", f"/api/anlage/rufnummer/{nr}", {"leitung": rand_leitung(name), "ziel": ziel, "notbetrieb_an": nb})
    return "ok, " + ", ".join(texte)


def rand_tunnel_steht() -> bool:
    """Zentrale erreicht den Rand: OPTIONS des dispatchers am Rand beantwortet (kein Notbetrieb)"""
    z = [x for x in rand_log("rand", "Notbetrieb") if "Zentrale nicht erreichbar" in x or "Notbetrieb beendet" in x]
    return not z or "beendet" in z[-1]


def anrufen(number: str, dauer: float = 600) -> None:
    lab = Lab()
    try:
        p = lab.phone("LABc")
        p.hz = 400
        d = p.call(number)
        print(f"22 ruft {number} an (60 s) …", flush=True)
        if not d.wait_state("up", 60):
            return print(f"nicht angenommen, Status {d.status}")
        print("angenommen, Ende mit Strg-C oder Auflegen", flush=True)
        ende = time.time() + dauer
        while d.state == "up":
            if time.time() > ende:
                d.hangup()
                return print("Anrufer legt auf")
            time.sleep(2)
            print("RTP kommt an" if d.packets_recent() else "kein RTP", flush=True)
        print("beendet")
    except KeyboardInterrupt:
        pass
    finally:
        lab.close()


def annehmen(dauer: float) -> None:
    """22 (400 Hz) und 23 (800 Hz) nehmen dauer Sekunden lang jeden Anruf an"""
    lab, gespraeche, start = Lab(), [], time.time()
    try:
        phones = [lab.phone("LABc"), lab.phone("LABd")]
        phones[0].hz, phones[1].hz = 400, 800
        print("22 und 23 nehmen an", flush=True)
        while time.time() < start + dauer:
            for p in phones:
                if d := p.wait_incoming(0.2):
                    d.answer()
                    gespraeche.append([d, None])
            for g in gespraeche:
                zustand = (g[0].state, "RTP" if g[0].packets_recent() else "kein RTP")
                if zustand != g[1]:
                    g[1] = zustand
                    print(time.strftime("%T", time.gmtime()), g[0].phone.number, *zustand, flush=True)
    finally:
        lab.close()


def bereit() -> None:
    """Kamailio übernimmt neue Geräte binnen 20 s"""
    lab = Lab()
    try:
        for versuch in range(45):
            try:
                for name in DEVICES:
                    if not name.startswith(("LABs", "LABr")):
                        lab.phone(name)
                return
            except Fehler:
                if versuch == 44:
                    raise
                time.sleep(1)
    finally:
        lab.close()


# ---- Abläufe F: Fax ohne CME (Empfang, Senden über [raus], Grenzen) und J: Jitsi-Räume mit der Jigasi-Attrappe ----

FAX_AMT = "03027995"                      # Faxgerät beim Amt (amt/extensions.conf, ReceiveFAX), E.164 +493027995
JIGASI = os.environ.get("JIGASI", "")     # Jigasi-Attrappe (jigasi/jigasi.py): SIP 5060, Steuerung HTTP 8099
JIGASI_TON = 0x5B                         # Ton, den die Attrappe schickt
RAUM_JID = "testraum@conference.jitsi.test"


def faxe_anlegen() -> None:
    """Faxnummer 8100 mit abgehender Rufnummer NR1, 8101 ohne"""
    da = {f["nummer"] for f in ruf("GET", "/api/anlage").get("faxe", [])}
    for nr, abgehend in (("8100", NR1), ("8101", None)):
        ruf("PUT", f"/api/anlage/fax/{nr}", {"neu": nr not in da, "name": f"Fax {nr}", "mail": "", "abgehend": abgehend})


def faxlauf(f):
    """Abläufe F: Leitungen wie in den Abläufen A, Faxnummern 8100/8101, Aufzeichnung danach aus, NR1 wieder auf 21"""
    def lauf(lab):
        leitungen_anlegen()
        faxe_anlegen()
        amt_befehl("database deltree fax")
        try:
            return f(lab)
        finally:
            ruf("PUT", f"/api/anlage/rufnummer/{NR1}", {"leitung": 1, "ziel": "21"})
            ruf("DELETE", "/api/recording/notice")
            aufzeichnung(enabled=False, leitungen=[])
    lauf.__name__ = f.__name__
    return scenario(lauf)


def faxe() -> dict:
    return ruf("GET", "/api/fax")


def fax_senden(to: str, von: str) -> tuple[int, dict]:
    """POST /api/vmapps/fax/send mit einer einseitigen Test-PDF (multipart wie der Tab Fax), Ergebnis (Status, Antwort)"""
    pdf = minimal_pdf()
    grenze = "----telrisetest" + os.urandom(6).hex()
    teile = [f'--{grenze}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
             for k, v in (("to", to), ("from", von), ("header", "Testanlage"))]
    teile.append(f'--{grenze}\r\nContent-Disposition: form-data; name="file"; filename="test.pdf"\r\n'
                 f"Content-Type: application/pdf\r\n\r\n".encode() + pdf + b"\r\n")
    r = urllib.request.Request(WEB + "/api/vmapps/fax/send", method="POST", data=b"".join(teile) + f"--{grenze}--\r\n".encode(),
                               headers={"Content-Type": f"multipart/form-data; boundary={grenze}", "X-Telrise-Request": "1"})
    try:
        with urllib.request.urlopen(r, timeout=60) as a:
            return a.status, json.loads(a.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def minimal_pdf() -> bytes:
    """Eine Seite A4 mit einer Zeile Text"""
    inhalt = b"BT /F1 24 Tf 72 720 Td (Testfax der Testanlage) Tj ET"
    objekte = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
               b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R "
               b"/Resources << /Font << /F1 5 0 R >> >> >>",
               b"<< /Length %d >>\nstream\n" % len(inhalt) + inhalt + b"\nendstream",
               b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, stellen = b"%PDF-1.4\n", []
    for i, o in enumerate(objekte, 1):
        stellen.append(len(out))
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objekte) + 1) + b"".join(b"%010d 00000 n \n" % s for s in stellen)
    return out + b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objekte) + 1, xref)


def auftrag(jid: str) -> dict:
    return next((j for j in faxe()["sent"] if j["id"] == jid), {})


def auftrag_fertig(jid: str, sekunden: float = 120) -> dict:
    warten(lambda: auftrag(jid).get("status") not in (None, "calling"), f"Fax {jid} bleibt beim Senden", sekunden)
    return auftrag(jid)


def amt_faxe() -> list[list[str]]:
    """Faxe, die beim Amt ankamen: [Status, Seiten, Kennung, T38 oder audio, Codec]"""
    zeilen = [z.partition("/fax/")[2] for z in amt_befehl("database show fax").splitlines()]
    return [w.strip().split("|") for _, _, w in (z.partition(":") for z in zeilen if z)]


def ansage_spielt() -> bool:
    k = menue_kanal()
    return bool(k) and k[5] == "Playback" and "rec-notice" in k[6]


@faxlauf
def f1_fax_empfang(lab):
    """Amt faxt an die Rufnummer der Faxnummer 8100 über die aufgezeichnete Leitung (Ansage da): Fax kommt an, ohne
    Ansage, ohne MixMonitor, ohne Aufnahme"""
    ruf("POST", "/api/recording/notice/tts", {"text": "Dieses Gespräch wird aufgezeichnet.", "voice": "de_DE-thorsten-medium"})
    aufzeichnung(notice=True)
    ruf("PUT", f"/api/anlage/rufnummer/{NR1}", {"leitung": 1, "ziel": "8100"})
    vorher, alt = aufnahmen(), {f["id"] for f in faxe()["received"]}
    amt(f"Action: Originate\r\nChannel: PJSIP/{NR1}@konto1\r\nApplication: SendFAX\r\nData: /tmp/seite.tif\r\n"
        "Async: true\r\nTimeout: 30000\r\nCallerID: \"Amtsfax\" <+491701234567>")
    warten(menue_kanal, "der Faxanruf kommt nicht in der Anlage an", 15)
    ansage = False
    while menue_kanal():                           # solange der Anruf läuft: nie die Ansage, nie eine Aufnahme
        ansage |= ansage_spielt()
        check(laufende() == [], f"Fax wird aufgezeichnet: {laufende()}")
        time.sleep(0.3)
    check(not ansage, "die Ansage „wird aufgezeichnet“ lief vor dem Fax")
    warten(lambda: {f["id"] for f in faxe()["received"]} - alt, "kein Fax in der Ablage", 30)
    neu = [f for f in faxe()["received"] if f["id"] not in alt]
    check(len(neu) == 1, f"{len(neu)} Faxe statt einem")
    fx = neu[0]
    check(fx["status"] == "SUCCESS" and fx["pages"] >= 1 and fx["number"] == "8100" and fx["pdf"],
          f"Fax: {fx['status']}, {fx['pages']} Seiten, an {fx['number']}, PDF {fx['pdf']}")
    keine_aufnahme(vorher)
    return f"ok, {fx['pages']} Seite(n), Kennung {fx.get('station')!r}"


@faxlauf
def f2_fax_senden(lab):
    """8100 faxt an das Faxgerät des Amts über [raus] mit NR1: SUCCESS, das Amt hat die Seite, Minuten der Leitung
    gezählt, keine Aufnahme"""
    aufzeichnung()
    vorher, minuten = aufnahmen(), verbraucht(1)
    status, r = fax_senden(FAX_AMT, "8100")
    check(status == 200 and r.get("ok"), f"Senden: {status} {r}")
    job = auftrag_fertig(r["job"]["id"])
    check(job["status"] == "SUCCESS" and job["sent"] >= 1, f"Auftrag: {job['status']} {job.get('error')}, {job['sent']} Seiten")
    g = gesehen()
    check(len(g) == 1 and g[0][0] == "+493027995" and NR1 in g[0][2] and g[0][3] == "konto1", f"beim Amt: {g}")
    warten(lambda: amt_faxe(), "das Amt meldet kein Fax", 10)
    st, seiten, _, art, _ = amt_faxe()[0]
    check(st == "SUCCESS" and int(seiten or 0) >= 1 and art == "audio", f"Amt: {st}, {seiten} Seiten, {art}")
    warten(lambda: verbraucht(1) > minuten, "Minuten der Leitung nicht gezählt", 10)
    keine_aufnahme(vorher)
    return f"ok, {job['sent']} Seite(n), Leitung 1: {verbraucht(1)} s"


def amt_faxt(kanal: str, seite: str = "/tmp/seite.tif", sekunden: float = 120, codecs: str = "") -> tuple[dict, list[str]]:
    """Das Amt faxt über kanal an die Anlage: (Fax in der Ablage, [Status, Seiten, T38 oder audio, Codec] beim Amt)"""
    alt = {f["id"] for f in faxe()["received"]}
    amt_befehl("database deltree faxaus")
    amt(f"Action: Originate\r\nChannel: {kanal}\r\nContext: faxen\r\nExten: s\r\nPriority: 1\r\nVariable: SEITE={seite}\r\n"
        + (f"Codecs: {codecs}\r\n" if codecs else "") + "Async: true\r\nTimeout: 30000\r\nCallerID: \"Amtsfax\" <+491701234567>")
    def ergebnis():
        z = next((z for z in amt_befehl("database show faxaus").splitlines() if "/faxaus/" in z), "")
        return z.partition("/faxaus/")[2].partition(":")[2].strip().split("|") if z else None
    warten(ergebnis, "das Amt meldet kein Ergebnis", sekunden)
    warten(lambda: {f["id"] for f in faxe()["received"]} - alt, f"kein Fax in der Ablage, Amt: {ergebnis()}", 30)
    return next(f for f in faxe()["received"] if f["id"] not in alt), ergebnis()


def fax_ok(fx: dict, beim_amt: list[str], art: str) -> None:
    check(beim_amt[0] == "SUCCESS" and beim_amt[2] == art, f"Amt: {beim_amt} (erwartet {art})")
    check(fx["status"] == "SUCCESS" and fx["pages"] >= 1 and fx["pdf"], f"Anlage: {fx['status']}, {fx['pages']} Seiten")


@faxlauf
def f4_fax_t38(lab):
    """Leitung 2, deren Anbieter T.38 kann: empfangen und senden über T.38 (ab Werk an)"""
    l2 = next(x for x in ruf("GET", "/api/anlage")["leitungen"] if x["id"] == 2)
    check(l2["t38"] == 1, "T.38 ist ab Werk nicht an")
    ruf("PUT", f"/api/anlage/rufnummer/{NR2}", {"leitung": 2, "ziel": "8100"})
    ruf("PUT", "/api/anlage/fax/8100", {"name": "Fax 8100", "mail": "", "abgehend": NR2})
    try:
        fx, a = amt_faxt(f"PJSIP/{NR2}@konto2")
        fax_ok(fx, a, "T38")
        status, r = fax_senden(FAX_AMT, "8100")
        check(status == 200, f"Senden: {status} {r}")
        job = auftrag_fertig(r["job"]["id"])
        check(job["status"] == "SUCCESS", f"Auftrag: {job['status']} {job.get('error')}")
        warten(amt_faxe, "das Amt meldet kein Fax", 10)
        check(amt_faxe()[0][0] == "SUCCESS" and amt_faxe()[0][3] == "T38", f"Amt: {amt_faxe()}")
    finally:
        ruf("PUT", f"/api/anlage/rufnummer/{NR2}", {"leitung": 2, "ziel": "30"})
    return "ok, empfangen und gesendet über T.38"


@faxlauf
def f5_fax_g722(lab):
    """Anbieter ohne T.38, der G.722 zuerst anbietet: Das Fax geht als Ton mit G.711, nicht mit G.722"""
    ruf("PUT", f"/api/anlage/rufnummer/{NR1}", {"leitung": 1, "ziel": "8100"})
    fx, a = amt_faxt(f"PJSIP/{NR1}@konto1g722")
    fax_ok(fx, a, "audio")
    check(a[3] == "(alaw)", f"Empfang nicht mit G.711: {a}")
    return f"ok, {a[3]}"


def verbraucht(lid: int) -> int:
    return next(x["verbraucht"] for x in ruf("GET", "/api/anlage")["leitungen"] if x["id"] == lid)


@faxlauf
def f3_fax_grenzen(lab):
    """Ausland ohne Freigabe und 110 scheitern ohne Anruf beim Amt, 8101 ohne abgehende Rufnummer: 400"""
    for ziel in ("+15551234567", "110"):
        status, r = fax_senden(ziel, "8100")
        check(status == 200, f"{ziel}: {status} {r}")
        job = auftrag_fertig(r["job"]["id"], 30)
        check(job["status"] == "FAILED", f"{ziel}: {job['status']}")
    time.sleep(2)
    check(gesehen() == [] and amt_gespraeche() == 0, f"beim Amt angekommen: {gesehen()}")
    status, r = fax_senden(FAX_AMT, "8101")
    check(status == 400 and "keine Rufnummer nach draußen" in r.get("error", ""), f"8101: {status} {r}")
    check(gesehen() == [], f"beim Amt angekommen: {gesehen()}")
    return "ok"


def jigasi(methode: str, pfad: str):
    r = urllib.request.Request(f"http://{JIGASI}:8099{pfad}", method=methode, data=b"" if methode == "POST" else None)
    with urllib.request.urlopen(r, timeout=10) as a:
        return json.loads(a.read())


def jigasi_anrufe() -> list[dict]:
    return jigasi("GET", "/anrufe")


def jitsi_anlegen() -> None:
    """Jitsi-Server = Attrappe (jigasi_ip aus der IP), Raum 8888; warten, bis Kamailio die Attrappe kennt"""
    ruf("POST", "/api/jitsi/settings", {"host": JIGASI, "user": "jitsi", "port": 22})
    ruf("POST", "/api/jitsi/rooms", {"rooms": [{"number": "8888", "room": RAUM_JID}], "moh": ""})

    def bekannt() -> bool:
        try:
            ip = (kamailio_rpc("htable.get", "conf", "@ip") or {}).get("item", {}).get("value")
            raum = (kamailio_rpc("htable.get", "conf", "8888") or {}).get("item", {}).get("value")
            return ip == JIGASI and raum == RAUM_JID
        except OSError:
            return False
    warten(bekannt, "Kamailio kennt die Attrappe oder den Raum nicht", 45)


def jitsilauf(f):
    """Abläufe J: Leitungen wie in den Abläufen A, Raum 8888 bei der Attrappe, danach NR1 wieder auf 21"""
    def lauf(lab):
        leitungen_anlegen()
        jitsi_anlegen()
        jigasi("POST", "/auflegen")
        try:
            return f(lab)
        finally:
            jigasi("POST", "/auflegen")
            ruf("PUT", f"/api/anlage/rufnummer/{NR1}", {"leitung": 1, "ziel": "21"})
    lauf.__name__ = f.__name__
    return scenario(lauf)


def jigasi_angenommen(text: str, sekunden: float = 15) -> dict:
    warten(lambda: [a for a in jigasi_anrufe() if a["zustand"] == "angenommen"], f"{text}: kein Anruf bei Jigasi", sekunden)
    return [a for a in jigasi_anrufe() if a["zustand"] == "angenommen"][-1]


def jigasi_hoert(cid: str, ton: int, text: str) -> None:
    got = jigasi("GET", f"/hoeren/{cid}")
    check(got == [ton], f"{text}: Jigasi hört {got} statt {ton}")


@jitsilauf
def j1_raum_vom_amt(lab):
    """Amt ruft NR1 → Raum 8888: Jigasi bekommt den Raum in Jitsi-Conference-Room, Ton beidseitig (Echo des Amts)"""
    ruf("PUT", f"/api/anlage/rufnummer/{NR1}", {"leitung": 1, "ziel": "8888"})
    amt_ruft()
    a = jigasi_angenommen("Anruf vom Amt")
    check(a["raum"] == RAUM_JID, f"Raum {a['raum']!r} statt {RAUM_JID}")
    check(not a["kopf"], f"Kopfzeilen der Anlage bei Jigasi: {a['kopf']}")
    jigasi_hoert(a["cid"], JIGASI_TON, "Echo vom Amt")
    amt_legt_auf()
    return f"ok, {a['raum']}"


@jitsilauf
def j2_warteraum(lab):
    """Jigasi lehnt den ersten Versuch ab (kein Gastgeber): Asterisk nimmt an, meldet den Hook, spielt die Ansage und
    verbindet beim nächsten Versuch"""
    jigasi("POST", "/ablehnen/1")
    ruf("PUT", f"/api/anlage/rufnummer/{NR1}", {"leitung": 1, "ziel": "8888"})
    amt_ruft()
    warten(lambda: [a for a in jigasi_anrufe() if a["zustand"] == "abgelehnt"], "Jigasi bekommt keinen Versuch", 15)
    warten(lambda: (k := menue_kanal()) and k[5] == "Playback" and "conf-waitforleader" in k[6],
           "keine Ansage im Warteraum", 15)
    a = jigasi_angenommen("zweiter Versuch", 30)
    check(a["raum"] == RAUM_JID, f"Raum {a['raum']!r}")
    jigasi_hoert(a["cid"], JIGASI_TON, "nach dem Warteraum")
    amt_legt_auf()
    datei = STANDORT_WG / "web.log"
    datei.unlink(missing_ok=True)
    print("WEBLOG", flush=True)
    warten(datei.exists, "los.sh beantwortet WEBLOG nicht", 15)
    zeilen = [z for z in datei.read_text(errors="replace").splitlines() if "wartet am Telefon" in z]
    check(zeilen and RAUM_JID.split("@")[0] in zeilen[-1], f"Hook nicht im Protokoll: {zeilen[-1:]}")
    return "ok, zweiter Versuch verbunden"


def jigasi_ruft(nummer: str) -> str:
    return jigasi("POST", f"/ruf/{urllib.parse.quote(nummer, safe='')}")["cid"]


def jigasi_ruf(cid: str) -> dict:
    return jigasi("GET", f"/ruf/{cid}")


@jitsilauf
def j3_jigasi_ruft_anschluss(lab):
    """Jigasi lädt 21 ein: LABa klingelt mit „Jitsi“, Ton beidseitig"""
    a = lab.phone("LABa")
    cid = jigasi_ruft("21")
    d = a.wait_incoming(10)
    check(d, "LABa klingelt nicht")
    name = d.invite.header("from")
    check(name.startswith('"Jitsi"') or name.startswith("Jitsi"), f"From {name!r} statt Jitsi")
    d.answer()
    warten(lambda: jigasi_ruf(cid)["zustand"] == "up", "Jigasi nicht verbunden", 5)
    got = d.hears()
    check(got == {JIGASI_TON}, f"LABa hört {sorted(got)} statt Jigasi")
    jigasi_hoert(cid, a.tone, "von LABa")
    d.hangup()
    return f"ok, {name}"


@jitsilauf
def j4_jigasi_nur_intern(lab):
    """Jigasi wählt 110, *98, 0049…, ein Menü, Raum 300, die Faxnummer: alles abgelehnt, nichts beim Amt, kein Gerät
    klingelt; REFER im Gespräch mit 21 → 403"""
    a, b, c = lab.phone("LABa"), lab.phone("LABb"), lab.phone("LABc")
    menues_weg()
    raeume_weg()
    faxe_anlegen()
    menue = menue_anlegen(number="200")
    raum_anlegen()
    try:
        ergebnisse = {}
        for nummer in ("110", "112", "*98", "004930123456", "03027999", "200", "300", "8100", "8888"):
            cid = jigasi_ruft(nummer)
            warten(lambda: jigasi_ruf(cid)["zustand"] == "ended", f"{nummer}: nicht abgelehnt", 10)
            r = jigasi_ruf(cid)
            ergebnisse[nummer] = r["status"]
            check(r["status"] >= 400, f"{nummer}: Status {r['status']}")
        niemand_klingelt(a, b, c, sekunden=1)
        check(gesehen() == [] and amt_gespraeche() == 0, f"beim Amt angekommen: {gesehen()}")
        cid = jigasi_ruft("21")
        d = a.wait_incoming(10)
        check(d, "LABa klingelt nicht")
        d.answer()
        warten(lambda: jigasi_ruf(cid)["zustand"] == "up", "Jigasi nicht verbunden", 5)
        status = jigasi("POST", f"/refer/{cid}/03027999")["status"]
        check(status == 403, f"REFER: {status} statt 403")
        check("REFER" not in d.anfragen and d.state == "up", f"LABa: {d.state}, {d.anfragen}")
        check(gesehen() == [], f"beim Amt angekommen: {gesehen()}")
        d.hangup()
        return f"ok, {ergebnisse}"
    finally:
        menues_weg()
        raeume_weg()


@jitsilauf
def j5_gefaelschte_kopfzeilen(lab):
    """LABa wählt 8888 mit gefälschtem X-Telrise-Room und X-Telrise-Ziel: Jigasi bekommt den Raum von 8888; LABa wählt jitsi:
    kein Anruf bei Jigasi"""
    a = lab.phone("LABa")
    d = a.call("8888", extra=("X-Telrise-Room: anderer@conference.jitsi.test", "X-Telrise-Ziel: 110"))
    j = jigasi_angenommen("8888")
    check(j["raum"] == RAUM_JID, f"Raum {j['raum']!r} statt {RAUM_JID}")
    check(d.wait_state("up", 10), f"LABa nicht verbunden: {d.state} {d.status}")
    d.hangup()
    jigasi("POST", "/auflegen")
    d = a.call("jitsi")
    check(d.wait_state("ended", 10), f"jitsi nicht aufgelegt: {d.state}")
    check(d.status >= 400 or d.status == 0, f"jitsi: Status {d.status}")
    time.sleep(1)
    check(jigasi_anrufe() == [], f"Jigasi bekam {jigasi_anrufe()}")
    check(gesehen() == [], f"beim Amt angekommen: {gesehen()}")
    return f"ok, jitsi: {d.status}"


@jitsilauf
def j6_raum_ueber_aufgezeichnete_leitung(lab):
    """Wie R9 für einen Jitsi-Raum: Ansage spielt, die Aufnahme der Leitung endet vor dem Warteraum, keine Aufnahme mit
    dem Ton der Konferenz"""
    ruf("POST", "/api/recording/notice/tts", {"text": "Dieses Gespräch wird aufgezeichnet.", "voice": "de_DE-thorsten-medium"})
    aufzeichnung(notice=True)
    try:
        vorher = aufnahmen()
        ruf("PUT", f"/api/anlage/rufnummer/{NR1}", {"leitung": 1, "ziel": "8888"})
        amt_spielt()
        warten(ansage_spielt, "keine Ansage „wird aufgezeichnet“", 10)
        a = jigasi_angenommen("nach der Ansage", 30)
        check(a["raum"] == RAUM_JID, f"Raum {a['raum']!r}")
        warten(lambda: len(laufende()) == 1, "telrise kennt das Gespräch der Leitung nicht", 5)
        check(not laufende()[0]["recording"], f"im Raum läuft die Aufnahme der Leitung: {laufende()}")
        time.sleep(6)
        amt_legt_auf()
        time.sleep(8)                              # der Recorder wartet bis 5 s auf info.json
        for rid in aufnahmen() - vorher:
            m = json.loads((AUFNAHMEN / f"{rid}.json").read_text())
            check(m["duration"] < 3, f"Aufnahme {rid} mit {m['duration']} s: die Konferenz ist drin")
        eingang_leer()
        return f"ok, {len(aufnahmen() - vorher)} Aufnahme(n) vor dem Raum"
    finally:
        ruf("DELETE", "/api/recording/notice")
        aufzeichnung(enabled=False, leitungen=[])


@jitsilauf
def j7_adressen(lab):
    """konferenz@anlage.test zeigt auf 8888: die Gegenstelle landet bei Jigasi im Raum; faxnr@anlage.test auf 8100: kein
    Fax über Adressen (phoneapp lässt Faxnummern aus der Alias-Tabelle), abgewiesen, nichts beim Amt"""
    faxe_anlegen()
    for adresse, nr in (("konferenz@anlage.test", "8888"), ("faxnr@anlage.test", "8100")):
        ruf("PUT", f"/api/users/{adresse}", {"numbers": [nr]})
    warten(lambda: "konferenz" in alias_tabelle(), "Kamailio kennt konferenz@anlage.test nicht", 45)
    check("faxnr" not in alias_tabelle(), "Adresse auf eine Faxnummer steht in der Alias-Tabelle")
    warten(lambda: gegen_gespraeche() == 0, "bei der Gegenstelle läuft noch ein Gespräch")
    gegen_befehl("database deltree ruf")
    try:
        gegen_ruft("konferenz")
        j = jigasi_angenommen("Anruf über die Adresse", 20)
        check(j["raum"] == RAUM_JID, f"Raum {j['raum']!r}")
        jigasi("POST", "/auflegen")
        warten(lambda: gegen_gespraeche() == 0, "Gegenstelle legt nicht auf", 10)
        gegen_befehl("database deltree ruf")
        gegen_ruft("faxnr")
        warten(lambda: gegen_wert("ende"), "die Gegenstelle bekommt keine Antwort", 10)
        check("ANSWER" not in gegen_wert("ende"), f"Gegenstelle: {gegen_wert('ende')!r}")
        check(gesehen() == [] and amt_gespraeche() == 0, f"beim Amt angekommen: {gesehen()}")
        return f"ok, faxnr: {gegen_wert('ende')}"
    finally:
        for adresse in ("konferenz@anlage.test", "faxnr@anlage.test"):
            ruf("DELETE", f"/api/users/{adresse}")


# ---------- Rufnummer am Anschluss (N) ----------
NR22 = "+4930271122"


@amtslauf
def n1_rufnummer_am_anschluss(lab):
    """21 hat NR1 als eigene Rufnummer. 22 bekommt +4930271122 auf Leitung 1: das Amt ruft sie an, nur 22 klingelt;
    22 ruft hinaus mit ihr als Absender. Die Nummer der Gruppe 30 kann 22 nicht bekommen. Leer nimmt sie wieder weg."""
    a, c = lab.phone("LABa"), lab.phone("LABc")
    anschl = lambda nr: next(x for x in ruf("GET", "/api/anlage")["anschluesse"] if x["nummer"] == nr)
    check(anschl("21")["rufnummer"] == NR1 and anschl("21")["leitung"] == 1, f"21: {anschl('21')}")
    try:
        ruf("PUT", "/api/anlage/anschluss/22", {"name": "Küche", "standort": 1, "rufnummer": NR2, "leitung": 2})
        check(False, "Nummer der Gruppe 30 an 22 angenommen")
    except RuntimeError as e:
        check("schon zu 30" in str(e), f"Ablehnung: {e}")
    try:
        ruf("PUT", "/api/anlage/anschluss/22", {"name": "Küche", "standort": 1, "rufnummer": NR22, "leitung": 1})
        check(anschl("22")["rufnummer"] == NR22 and anschl("22")["abgehend"] == NR22, f"22: {anschl('22')}")
        amt_ruft(NR22)
        rc = c.wait_incoming()
        check(rc is not None, "22 klingelt nicht")
        niemand_klingelt(a, sekunden=1)
        rc.answer()
        echo(rc)
        rc.hangup()
        warten(lambda: amt_gespraeche() == 0, "das Amt hat das Gespräch noch", 5)
        d = waehlen(c, ECHO)
        g = gesehen()[-1]
        check(f"sip:{NR22}@" in g[2], f"Absender beim Amt: {g}")
        d.hangup()
        ruf("PUT", "/api/anlage/anschluss/22", {"name": "Küche", "standort": 1, "rufnummer": "", "leitung": 1})
        check(anschl("22")["rufnummer"] == "" and anschl("22")["abgehend"] is None, f"22 danach: {anschl('22')}")
        check(NR22 not in {x["e164"] for x in ruf("GET", "/api/anlage")["rufnummern"]}, "Rufnummer von 22 bleibt stehen")
        return "ok"
    finally:
        ruf("PUT", "/api/anlage/anschluss/22", {"name": "Küche", "standort": 1, "abgehend": "", "rufnummer": "", "leitung": 1})


@amtslauf
def n2_persoenliches_telefonbuch(lab):
    """Benutzer „admin“ hat 21. Sein persönliches Telefonbuch benennt den Anrufer vom Amt nur an 21: Bei der Gruppe 30
    (21 und 22) steht der Name im From von LABa, bei LABc nicht. Ebenso ein interner Anrufer (22) an 21"""
    a, c = lab.phone("LABa"), lab.phone("LABc")
    ruf("PUT", "/api/users/admin", {"numbers": ["21"]})
    try:
        for nr, name in (("0170 1234567", "Tante Erna"), ("22", "Koch")):
            ruf("POST", "/api/eigen/telefonbuch", {"number": nr, "name": name})
        time.sleep(1)
        amt_ruft(NR2)
        ra, rc = a.wait_incoming(), c.wait_incoming()
        check(ra and rc, "nicht beide klingeln")
        fa, fc = ra.invite.header("from"), rc.invite.header("from")
        check("Tante Erna" in fa and "+491701234567" in fa, f"LABa: {fa}")
        check("Tante Erna" not in fc, f"LABc: {fc}")
        ra.answer()
        echo(ra)
        ra.hangup()
        warten(lambda: amt_gespraeche() == 0, "das Amt hat das Gespräch noch", 5)
        d = c.call("21")
        ra = a.wait_incoming()
        check(ra and "Koch" in ra.invite.header("from"), f"intern: {ra and ra.invite.header('from')}")
        c.cancel(d)
        return f"ok, {fa.split('<')[0].strip()} / {fc.split('<')[0].strip() or 'ohne Namen'}"
    finally:
        for e in ruf("GET", "/api/eigen/telefonbuch")["eintraege"]:
            ruf("DELETE", f"/api/eigen/telefonbuch/{e['id']}")
        ruf("PUT", "/api/users/admin", {"numbers": []})


@amtslauf
def n3_anrufsperre(lab):
    """Sperrliste: Anrufer hört besetzt, nichts klingelt; Bereich mit Ausnahme; nach drei Anrufen von selbst gesperrt,
    Entsperren hilft sofort; unterdrückte Nummer abgewiesen"""
    a = lab.phone("LABa")
    von, sperre = "+491701234567", "/api/anrufsperre"

    def klingelt(ja: bool, text: str, wer: str = von) -> None:
        amt_ruft(von=wer)
        if ja:
            r = a.wait_incoming()
            check(r is not None, f"{text}: klingelt nicht")
            r.reject(486)
        else:
            niemand_klingelt(a, sekunden=2)
        warten(lambda: amt_gespraeche() == 0, f"{text}: das Amt hat das Gespräch noch", 5)

    try:
        ruf("POST", f"{sperre}/liste", {"wert": von})
        klingelt(False, "Sperrliste")
        ruf("POST", f"{sperre}/liste/entfernen", {"wert": von})
        klingelt(True, "nach dem Entfernen")
        ruf("POST", f"{sperre}/liste", {"wert": "+4930*"})
        ruf("POST", f"{sperre}/frei", {"wert": "+49301111111"})
        klingelt(False, "Bereich", "+49302222222")
        klingelt(True, "Ausnahme im Bereich", "+49301111111")
        ruf("PUT", sperre, {"auto": True, "anzahl": 3, "anonym": "sperren"})
        klingelt(False, "unterdrückt", "anonymous")
        for _ in range(3):
            klingelt(True, "vor der Sperre", "+491751111111")
        warten(lambda: ruf("GET", sperre)["gesperrt"], "nicht von selbst gesperrt", 5)
        klingelt(False, "von selbst gesperrt", "+491751111111")
        ruf("POST", f"{sperre}/gesperrt/entfernen", {"wert": "+491751111111"})
        klingelt(True, "entsperrt", "+491751111111")
        return "ok"
    finally:
        ruf("PUT", sperre, {"auto": False, "anonym": ""})
        for liste, wert in (("liste", von), ("liste", "+4930*"), ("frei", "+49301111111"), ("gesperrt", "+491751111111")):
            ruf("POST", f"{sperre}/{liste}/entfernen", {"wert": wert})


# ---------- SIP-Trace (T) ----------
def trace_start(art: str, ziel: str, minuten: int = 5) -> str:
    trace_aus()
    return ruf("POST", "/api/sip-trace", {"art": art, "id": ziel, "minuten": minuten})["trace"]["id"]


def trace_aus() -> None:
    a = ruf("GET", "/api/sip-trace")["aktiv"]
    if a:
        ruf("POST", f"/api/sip-trace/{a['id']}/stopp", {})


def trace_meta(tid: str) -> dict:
    return next(m for m in ruf("GET", "/api/sip-trace")["traces"] if m["id"] == tid)


def trace_gespraeche(tid: str, options: int = 0) -> list[dict]:
    return ruf("GET", f"/api/sip-trace/{tid}/gespraeche?options={options}")["gespraeche"]


def trace_nachrichten(tid: str, call_id: str) -> list[dict]:
    return ruf("GET", f"/api/sip-trace/{tid}/gespraech?callid={urllib.parse.quote(call_id)}")["nachrichten"]


def trace_kamailio() -> str:
    return str(kamailio_rpc("siptrace.status", "check"))


def warte_trace(tid: str, f, text: str, sekunden: float = 8) -> list[dict]:
    """HEP kommt per UDP und wird im Hintergrund gespeichert: bis f(gespraeche) passt"""
    ende = time.time() + sekunden
    while True:
        g = trace_gespraeche(tid)
        if f(g):
            return g
        check(time.time() < ende, f"{text}: {[(x['methode'], x['von'], x['an'], x['status']) for x in g]}")
        time.sleep(0.5)


@amtslauf
def t1_trace_geraet(lab):
    """Trace auf LABa, Anruf zum Amt: INVITE mit 200 und der Abschnitt zwischen Asterisk und Amt; OPTIONS ausgeblendet"""
    a = lab.phone("LABa")
    tid = trace_start("geraet", "laba")
    try:
        check("Enabled" in trace_kamailio(), f"Kamailio spiegelt nicht: {trace_kamailio()}")
        d = waehlen(a, ECHO)
        echo(d)
        d.hangup()
        g = warte_trace(tid, lambda g: any(x["methode"] == "INVITE" and x["status"] == 200 and not x["bezug"]
                                           and x["call_id"] == d.call_id for x in g)
                        and any(x["bezug"] == d.call_id for x in g), "INVITE von LABa samt Abschnitt zum Amt fehlt")
        abschnitte = [x for x in g if x["bezug"] == d.call_id]
        texte = [n for x in abschnitte for n in trace_nachrichten(tid, x["call_id"])]
        check(any(AMT in n["quelle"] or AMT in n["ziel"] for n in texte),
              f"Abschnitt erreicht das Amt nicht: {[(n['quelle'], n['ziel']) for n in texte][:6]}")
        eigene = trace_nachrichten(tid, d.call_id)
        check(any(n["erste"].startswith("BYE ") for n in eigene), "BYE fehlt im Gespräch")
        check(all(x["methode"] != "OPTIONS" for x in g), "OPTIONS trotz Filter")
        mit = trace_gespraeche(tid, 1)
        check(len(mit) >= len(g), f"mit OPTIONS weniger Gespräche: {len(mit)} < {len(g)}")
        fremd = [x for x in g if x["methode"] == "REGISTER" and x["von"] not in ("21", "")]
        check(not fremd, f"fremde Anmeldungen im Trace: {fremd}")
        return f"ok, {len(g)} Gespräche ({len(mit)} mit OPTIONS), {len(abschnitte)} Abschnitt(e) zum Amt"
    finally:
        trace_aus()


@amtslauf
def t2_trace_leitung(lab):
    """Trace auf Leitung 1: ihr REGISTER und ein Anruf vom Amt sind drin, ein gleichzeitiger interner Anruf nicht"""
    a, c, dd = lab.phone("LABa"), lab.phone("LABc"), lab.phone("LABd")
    tid = trace_start("leitung", "1")
    try:
        alt = amt_bindung()
        ami("Command", Command="pjsip send register leitung-1")
        # neu anmelden löscht beim Amt kurz die Bindung, ein Anruf in der Lücke scheitert
        warten(lambda: amt_bindung() not in ("", alt), "Leitung 1 meldet sich beim Amt nicht neu an", 30)
        x1, x2 = connect(c, dd)                 # 22 -> 23 intern, gleichzeitig
        amt_ruft()
        r = a.wait_incoming()
        check(r, "LABa klingelt nicht")
        r.answer()
        echo(r)
        r.hangup()
        x1.hangup()
        g = warte_trace(tid, lambda g: any(x["methode"] == "REGISTER" for x in g)
                        and any(x["methode"] == "INVITE" and x["status"] == 200 for x in g),
                        "REGISTER der Leitung oder Anruf vom Amt fehlt")
        check(all(x["call_id"] != x1.call_id and x["bezug"] != x1.call_id for x in g), "interner Anruf 22 -> 23 im Trace")
        mit = trace_gespraeche(tid, 1)
        return f"ok, {len(g)} Gespräche ({len(mit)} mit OPTIONS)"
    finally:
        trace_aus()


@scenario
def t3_trace_aus(lab):
    """Beenden schaltet Kamailio aus; Neustart von telrise während eines Trace: Trace unterbrochen, Kamailio aus"""
    lab.phone("LABa")
    tid = trace_start("geraet", "laba")
    check("Enabled" in trace_kamailio(), f"an: {trace_kamailio()}")
    ruf("POST", f"/api/sip-trace/{tid}/stopp", {})
    check("Disabled" in trace_kamailio(), f"nach Beenden: {trace_kamailio()}")
    check(trace_meta(tid)["grund"] == "knopf", f"Grund: {trace_meta(tid)}")
    tid = trace_start("geraet", "laba")
    print("WEBAUS", flush=True)
    time.sleep(3)
    print("WEBAN", flush=True)
    for _ in range(60):
        try:
            ruf("GET", "/api/sip-trace")
            break
        except (OSError, RuntimeError):
            time.sleep(1)
    m = trace_meta(tid)
    check(m["zustand"] != "laeuft" and m["grund"] == "unterbrochen", f"nach dem Neustart: {m}")
    check(ruf("GET", "/api/sip-trace")["aktiv"] is None, "noch ein Trace aktiv")
    check("Disabled" in trace_kamailio(), f"Kamailio nach dem Neustart von telrise: {trace_kamailio()}")


@scenario
def t4_trace_kamailio_neu(lab):
    """Kamailio startet während eines Trace neu: Lücke vermerkt, Spiegeln wieder an, REGISTER danach im Trace"""
    a = lab.phone("LABa")
    tid = trace_start("geraet", "laba")
    try:
        vorher = kamailio_rpc("core.uptime")["uptime"]
        print("KAMAILIONEU", flush=True)

        def neu():
            try:
                return kamailio_rpc("core.uptime")["uptime"] < vorher
            except OSError:
                return False
        warten(neu, "Kamailio startet nicht neu", 60)
        warten(lambda: trace_meta(tid)["luecken"] and "Enabled" in trace_kamailio(),
               "keine Lücke vermerkt oder Spiegeln nicht wieder an", 30)
        warten(lambda: a.register() == 200, "LABa meldet sich nach dem Neustart nicht an", 20)
        g = warte_trace(tid, lambda g: any(x["methode"] == "REGISTER" and x["beginn"] > trace_meta(tid)["luecken"][0][0]
                                           for x in g), "REGISTER nach dem Neustart fehlt")
        return f"ok, Lücke {trace_meta(tid)['luecken']}"
    finally:
        trace_aus()


@scenario
def t5_trace_gleiche_ip(lab):
    """LABa und LABb: gleiche IP, andere Ports, gleiche Nummer: Trace auf LABa sieht nur LABa"""
    a, b = lab.phone("LABa"), lab.phone("LABb")
    tid = trace_start("geraet", "laba")
    try:
        check(a.register() == 200 and b.register() == 200, "Anmeldung")
        time.sleep(1.5)
        g = trace_gespraeche(tid)
        regs = [x for x in g if x["methode"] == "REGISTER"]
        check(regs, "REGISTER von LABa fehlt")
        quellen = {n["quelle"] for x in regs for n in trace_nachrichten(tid, x["call_id"]) if n["erste"].startswith("REGISTER")}
        check(quellen and all(q.endswith(f":{a.port}") for q in quellen), f"Quellen {quellen}, LABa {a.port}, LABb {b.port}")
        return f"ok, {len(regs)} REGISTER von {sorted(quellen)}"
    finally:
        trace_aus()


# ---------- KI-Empfang (Abläufe KE): Agent und Home Assistant sind Attrappen (ki/attrappe.py) ----------

KI = os.environ.get("KI", "")             # Attrappe: Agent WS 9092, Home Assistant 8123, Steuerung 8097
KI_TON = 0x5B                             # μ-law, den die Attrappe als Agent schickt
FREMDE_NR = "+491709999999"               # Anrufer vom Amt, der nicht in der Liste steht
APP = ";telrise-srtp=1"                       # LABa und LABb melden sich als App (sonst gelten sie als Tischtelefone)


def ki(methode: str, pfad: str, daten=None):
    roh = None if daten is None else json.dumps(daten).encode()
    if methode == "POST" and roh is None:
        roh = b""
    r = urllib.request.Request(f"http://{KI}:8097{pfad}", method=methode, data=roh,
                               headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(r, timeout=10) as a:
        return json.loads(a.read())


def ulaw_lin(u: int) -> int:
    u = ~u & 0xFF
    x = (((u & 0x0F) << 3) + 0x84) << ((u >> 4) & 7)
    return -(x - 0x84) if u & 0x80 else x - 0x84


def alaw_lin(a: int) -> int:
    a ^= 0x55
    e, m = (a >> 4) & 7, a & 0x0F
    x = (m << 4) + 8 if e == 0 else ((m << 4) + 0x108) << (e - 1)
    return x if a & 0x80 else -x


def nahe(x: int, y: int) -> bool:
    """zwei Pegel nach G.711-Umrechnung (μ-law ↔ A-law, Rundung in Asterisk): höchstens 7 % auseinander"""
    return (x >= 0) == (y >= 0) and abs(x - y) <= max(abs(x), abs(y)) * 0.07 + 16


def hoert_agent(d, text: str = "") -> None:
    """Das Gerät hört den Ton der Attrappe (μ-law → A-law in Asterisk) und nur den"""
    got = d.hears()
    check(len(got) == 1 and nahe(alaw_lin(next(iter(got))), ulaw_lin(KI_TON)),
          f"{text}{d.phone.device} hört {sorted(got)} statt des Agenten")


def agent_hoert(lin: int, text: str = "") -> None:
    ende, got = time.time() + 3, []
    while time.time() < ende and not got:
        time.sleep(0.5)
        got = ki("GET", "/hoeren")
    check(len(got) == 1 and nahe(ulaw_lin(got[0]), lin), f"{text}der Agent hört {got}")


def ki_stand() -> dict:
    return ki("GET", "/stand")


def ki_sitzung(sekunden: float = 10) -> dict:
    warten(lambda: ki_stand()["sitzungen"], "keine Sitzung beim Agenten", sekunden)
    return ki_stand()["sitzungen"][-1]


def ki_ergebnis(nr: int, sekunden: float = 30) -> dict:
    """Ergebnis des nr-ten Werkzeugaufrufs (ab 1) der letzten Sitzung"""
    def da():
        s = ki_stand()["sitzungen"]
        e = s[-1]["ergebnisse"] if s else []
        return len(e) >= nr and e[nr - 1]["ergebnis"]
    warten(da, f"kein Ergebnis für Werkzeug {nr}: {ki_stand()['sitzungen'][-1:]}", sekunden)
    return ki_stand()["sitzungen"][-1]["ergebnisse"][nr - 1]["ergebnis"]


def ki_einrichten(**w) -> None:
    e = {"an": True, "modell": "openai", "schluessel_openai": "sk-test-anlage", "ha_url": f"http://{KI}:8123",
         "ha_token": "ha-test-token", "rueckfall_person": "Thomas", "gleichzeitig": 2,
         "personen": [{"name": "Thomas", "anschluss": "21", "entitaet": "person.thomas", "ankuendigen": True},
                      {"name": "Petra", "anschluss": "22", "entitaet": "person.petra", "ankuendigen": False}],
         "liste": [{"nummer": "+491701234567", "name": "Mutti", "person": "Thomas", "ziel": "zu_hause", "nachts": False}],
         "nacht": {"an": False, "werktag": ["22:00", "07:00"], "wochenende": ["23:00", "08:00"]}, **w}
    r = ruf("PUT", "/api/ki", e)
    check(r.get("ok"), f"KI-Empfang nicht gespeichert: {r}")


def kilauf(f):
    """Abläufe KE: Leitungen wie in A, NR1 → KI-Empfang, Postfach 21 leer, Attrappe frisch; danach NR1 wieder auf 21"""
    def lauf(lab):
        leitungen_anlegen()
        leeren("21")
        postfach("21")
        ki("POST", "/lebt")
        ki("POST", "/reset")
        ki("POST", "/ha", {"person.thomas": "home", "person.petra": "home"})
        ki_einrichten()
        ruf("PUT", f"/api/anlage/rufnummer/{NR1}", {"leitung": 1, "ziel": "ki"})
        try:
            return f(lab)
        finally:
            ruf("PUT", f"/api/anlage/rufnummer/{NR1}", {"leitung": 1, "ziel": "21"})
            ki_einrichten(an=False)
            ki("POST", "/lebt")
            postfach("21", eingeschaltet=False)
            leeren("21")
    lauf.__name__ = f.__name__
    return scenario(lauf)


def ki_anrufen(p: Phone, text: str = ""):
    """p wählt NR1 (eigene Rufnummer von innen → KI-Empfang): angenommen, sobald der Agent bereit ist"""
    d = p.call(NR1)
    check(d.wait_state("up", 10), f"{text}KI-Empfang nimmt nicht an ({d.state}, Status {d.status})")
    return d


def zu_hause_verbinden(lab):
    """LABc ruft den KI-Empfang, Agent: verfuegbar und zu_hause Thomas → nur das Tischtelefon klingelt, nimmt an"""
    a, b, c, g = lab.phone("LABa", app=APP), lab.phone("LABb", app=APP), lab.phone("LABc"), lab.phone("LABgig")
    ki("POST", "/skript", [{"name": "verfuegbar", "args": {"person": "thomas"}, "warten": 3},
                           {"name": "zu_hause", "args": {"person": "Thomas"}, "warten": 0.5}])
    dc = ki_anrufen(c)
    hoert_agent(dc, "vor dem Durchstellen: ")
    agent_hoert(alaw_lin(c.tone), "vor dem Durchstellen: ")
    check(ki_ergebnis(1) == {"ok": True, "verfuegbar": True}, f"verfuegbar: {ki_ergebnis(1)}")
    dg = g.wait_incoming(10)
    check(dg, "das Tischtelefon klingelt nicht")
    niemand_klingelt(a, b, sekunden=1)
    dg.answer()
    check(ki_ergebnis(2) == {"ok": True, "verbunden": True}, f"zu_hause: {ki_ergebnis(2)}")
    hoeren_sich(dc, dg, "durchgestellt: ")
    return dc, dg


@kilauf
def ke1_liste(lab):
    """Anrufer aus der Liste (Mutti → Thomas zu Hause): nur das Tischtelefon von 21 klingelt, kein Agent"""
    a, b, g = lab.phone("LABa", app=APP), lab.phone("LABb", app=APP), lab.phone("LABgig")
    amt_ruft(von="+491701234567")
    dg = g.wait_incoming(15)
    check(dg, "das Tischtelefon klingelt nicht")
    niemand_klingelt(a, b, sekunden=1)
    dg.answer()
    echo(dg, "Liste: ")
    check(ki_stand()["verbindungen"] == 0, f"der Agent wurde gefragt: {ki_stand()}")
    dg.hangup()
    warten(lambda: amt_gespraeche() == 0, "das Amt hat das Gespräch noch", 5)


@kilauf
def ke2_nacht(lab):
    """Nachts (Fenster um jetzt): Sitzung im Modus nacht, Agent nimmt nachricht Thomas → Postfach 21"""
    import datetime
    import zoneinfo
    jetzt = datetime.datetime.now(zoneinfo.ZoneInfo("Europe/Berlin"))
    fenster = [(jetzt - datetime.timedelta(hours=1)).strftime("%H:%M"), (jetzt + datetime.timedelta(hours=1)).strftime("%H:%M")]
    ki_einrichten(nacht={"an": True, "werktag": fenster, "wochenende": fenster})
    ki("POST", "/skript", [{"name": "zu_hause", "args": {"person": "Thomas"}, "warten": 1},
                           {"name": "nachricht", "args": {"person": "Thomas"}, "warten": 0.5}])
    c = lab.phone("LABc")
    dc = ki_anrufen(c)
    s = ki_sitzung()
    check(s["parameter"].get("modus") == "nacht", f"Modus {s['parameter']}")
    check(ki_ergebnis(1) == {"ok": False, "grund": "nacht"}, f"zu_hause nachts: {ki_ergebnis(1)}")
    check(ki_ergebnis(2) == {"ok": True}, f"nachricht: {ki_ergebnis(2)}")
    aufsprechen(dc)
    stand_wird("21", (1, 0))


@kilauf
def ke3_zu_hause(lab):
    """verfuegbar, zu_hause: nur das Tischtelefon klingelt, Ton beidseitig; ein normaler Anruf an 21 erreicht die App"""
    a, b, d = lab.phone("LABa", app=APP), lab.phone("LABb", app=APP), lab.phone("LABd")
    dc, dg = zu_hause_verbinden(lab)
    dd = d.call("21")
    da = a.wait_incoming(10)
    check(da, "ein normaler Anruf an 21 erreicht die App nicht")
    dd.hangup()
    check(da.wait_state("ended"), "LABa klingelt weiter")
    db = b.wait_incoming(1)
    if db:
        db.wait_state("ended")
    dc.hangup()
    check(dg.wait_state("ended"), "das Tischtelefon spricht weiter")
    s = ki_stand()["sitzungen"][-1]
    check(s["konfig"].get("schluessel") is True and s["parameter"].get("modus") == "normal", f"Sitzung {s}")


def handy_rufen(lab, taste: bool):
    """Thomas nicht zu Hause: verfuegbar (nein), handy mit Ankündigung → nur die Apps klingeln"""
    a, b, c, g = lab.phone("LABa", app=APP), lab.phone("LABb", app=APP), lab.phone("LABc"), lab.phone("LABgig")
    ki("POST", "/ha", {"person.thomas": "not_home"})
    schritte = [{"name": "verfuegbar", "args": {"person": "Thomas"}, "warten": 1},
                {"name": "handy", "args": {"person": "Thomas", "ansage": "Frau Test wegen der Rechnung"}, "warten": 0.5}]
    if not taste:
        schritte.append({"name": "nachricht", "args": {"person": "Thomas"}, "warten": 0.5})
    ki("POST", "/skript", schritte)
    dc = ki_anrufen(c)
    check(ki_ergebnis(1) == {"ok": True, "verfuegbar": False}, f"verfuegbar: {ki_ergebnis(1)}")
    da = a.wait_incoming(15)
    check(da, "die App klingelt nicht")
    da.answer()
    db = b.wait_incoming(2)
    if db:
        check(db.wait_state("ended"), "LABb klingelt weiter")
    niemand_klingelt(g)
    return dc, da


@kilauf
def ke4_handy_taste(lab):
    """Handy mit Ankündigung, Taste 1: verbunden, Ton beidseitig, Tischtelefon klingelte nie"""
    dc, da = handy_rufen(lab, taste=True)
    time.sleep(1)
    da.dtmf("1")
    check(ki_ergebnis(2, 20) == {"ok": True, "verbunden": True}, f"handy: {ki_ergebnis(2)}")
    hoeren_sich(dc, da, "angekündigt verbunden: ")
    niemand_klingelt(lab.phone("LABgig"))
    dc.hangup()
    check(da.wait_state("ended"), "die App spricht weiter")


@kilauf
def ke5_handy_ohne_taste(lab):
    """Handy, keine Taste: nach 10 s abgelehnt (App legt auf), Agent nimmt nachricht → Postfach 21"""
    dc, da = handy_rufen(lab, taste=False)
    check(da.wait_state("ended", 30), f"die App spricht nach der Ankündigung weiter ({da.state})")
    check(ki_ergebnis(2, 10) == {"ok": False, "grund": "abgelehnt"}, f"handy: {ki_ergebnis(2)}")
    hoert_agent(dc, "zurück beim Agenten: ")
    check(ki_ergebnis(3) == {"ok": True}, f"nachricht: {ki_ergebnis(3)}")
    aufsprechen(dc)
    stand_wird("21", (1, 0))


@kilauf
def ke6_agent_tot(lab):
    """Agent nimmt keine Verbindung an: Rückfall-Ansage und Postfach der Rückfall-Person (21), binnen 5 s"""
    ki("POST", "/tot")
    c = lab.phone("LABc")
    t = time.time()
    dc = c.call(NR1)
    check(dc.wait_state("up", 5), f"Rückfall nicht binnen 5 s ({dc.state}, Status {dc.status})")
    warten(dc.packets_recent, "keine Ansage zu hören", 5 - (time.time() - t) + 1)
    aufsprechen(dc)
    stand_wird("21", (1, 0))
    check(ki_stand()["verbindungen"] == 0, f"Verbindung zum toten Agenten: {ki_stand()}")


@kilauf
def ke7_keine_aufnahme(lab):
    """Aufgezeichnete Leitung mit Ansage: zum KI-Empfang und durchgestellt weder Ansage noch Aufnahme"""
    g = lab.phone("LABgig")
    ruf("POST", "/api/recording/notice/tts", {"text": "Dieses Gespräch wird aufgezeichnet.", "voice": "de_DE-thorsten-medium"})
    aufzeichnung(notice=True)
    try:
        ki("POST", "/skript", [{"name": "zu_hause", "args": {"person": "Thomas"}, "warten": 3}])
        vorher = aufnahmen()
        amt_ruft(von=FREMDE_NR)
        warten(menue_kanal, "der Anruf kommt nicht in der Anlage an", 15)
        ansage, dg = False, None
        ende = time.time() + 20
        while time.time() < ende and dg is None:
            ansage |= ansage_spielt()
            check(laufende() == [], f"wird aufgezeichnet: {laufende()}")
            dg = g.wait_incoming(0.3)
        check(dg, "das Tischtelefon klingelt nicht")
        dg.answer()
        for _ in range(10):
            ansage |= ansage_spielt()
            check(laufende() == [], f"durchgestellt wird aufgezeichnet: {laufende()}")
            time.sleep(0.3)
        check(not ansage, "die Ansage „wird aufgezeichnet“ lief")
        echo(dg, "durchgestellt: ")
        dg.hangup()
        warten(lambda: amt_gespraeche() == 0, "das Amt hat das Gespräch noch", 5)
        keine_aufnahme(vorher)
    finally:
        ruf("DELETE", "/api/recording/notice")
        aufzeichnung(enabled=False, leitungen=[])


@kilauf
def ke8_regeln(lab):
    """Thomas im Termin: zu_hause ohne verfuegbar → nicht_verfuegbar, handy für Klaus → unbekannte_person; nichts
    klingelt, nichts geht zum Amt"""
    a, b, g = lab.phone("LABa", app=APP), lab.phone("LABb", app=APP), lab.phone("LABgig")
    jetzt = time.time()

    def f(t):
        return time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(t))
    ics = ("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//test//\r\nBEGIN:VEVENT\r\nUID:ke8@test\r\n"
           f"DTSTAMP:{f(jetzt)}\r\nDTSTART:{f(jetzt - 60)}\r\nDTEND:{f(jetzt + 1800)}\r\nSUMMARY:Termin\r\n"
           "END:VEVENT\r\nEND:VCALENDAR\r\n")
    server, url = kalender_server(ics)
    q = None
    try:
        q = ruf("POST", "/api/praesenz/mein/21/quellen", {"art": "ics", "url": url})["quelle"]
        check(q["status"] == "ok", f"Kalender nicht abgerufen: {q}")
        pz_ist("21", "termin", ext="22")
        ki("POST", "/skript", [{"name": "zu_hause", "args": {"person": "Thomas"}, "warten": 1},
                               {"name": "handy", "args": {"person": "Klaus"}, "warten": 0.5}])
        vorher = len(gesehen())
        amt_ruft(von=FREMDE_NR)
        check(ki_ergebnis(1, 20) == {"ok": False, "grund": "nicht_verfuegbar"}, f"zu_hause: {ki_ergebnis(1)}")
        check(ki_ergebnis(2) == {"ok": False, "grund": "unbekannte_person"}, f"handy: {ki_ergebnis(2)}")
        niemand_klingelt(a, b, g, sekunden=2)
        check(len(gesehen()) == vorher, f"beim Amt angekommen: {gesehen()}")
        amt_legt_auf()
    finally:
        try:
            if q:
                ruf("DELETE", f"/api/praesenz/mein/21/quellen/{q['id']}")
        finally:
            server.shutdown()
    pz_ist("21", "frei", ext="22")


@kilauf
def ke9_nur_gefaelscht(lab):
    """Gerät schickt X-Telrise-Nur: telefone selbst mit: Kamailio entfernt es, die App von 21 klingelt trotzdem"""
    a, c = lab.phone("LABa", app=APP), lab.phone("LABc")
    dc = c.call("21", extra=("X-Telrise-Nur: telefone",))
    da = a.wait_incoming(10)
    check(da, "die App klingelt nicht")
    check(not da.invite.header("x-telrise-nur"), f"X-Telrise-Nur kam am Gerät an: {da.invite.header('x-telrise-nur')}")
    dc.hangup()
    check(da.wait_state("ended"), "LABa klingelt weiter")


@kilauf
def pr1_protokoll(lab):
    """KI-Protokoll in einer *3-Konferenz: Taste 8 holt den Bot, alle hören die Ansage, nach dem Auflegen stehen Abschrift mit
    Namen und Protokoll da, die Tonaufnahme ist weg"""
    a, c = lab.phone("LABa"), lab.phone("LABc")
    ruf("PUT", "/api/protokoll", {"anbieter": "openai", "modell_id": "test", "schluessel": "sk-test"})
    j = ruf("GET", "/api/protokoll")
    check(not j["fehlt"], f"nicht bereit: {j['fehlt']}")
    vorher = {x["id"] for x in j["protokolle"]}
    da, dc = connect(a, c)
    halten(da)
    dk = a.call("*3")
    check(dk.wait_state("up"), f"*3: {dk.state}")
    time.sleep(2)
    check([k["protokoll"] for k in ruf("GET", "/api/protokoll")["konferenzen"]] == [False], "Konferenz nicht gelistet")
    dk.dtmf("8")
    warten(lambda: any(k["protokoll"] for k in ruf("GET", "/api/protokoll")["konferenzen"]), "Taste 8 schaltet das Protokoll nicht ein", 10)
    time.sleep(8)
    hoeren_sich(dk, dc, "mit Protokoll: ")
    dk.hangup()
    dc.hangup()
    neu = lambda: [x for x in ruf("GET", "/api/protokoll")["protokolle"] if x["id"] not in vorher]
    warten(lambda: neu() and neu()[0]["zustand"] in ("fertig", "fehler"), "kein Protokoll", 30)
    p = ruf("GET", f"/api/protokoll/{neu()[0]['id']}")
    check(p["zustand"] == "fertig" and "Freitag" in p["protokoll"], f"Protokoll: {p['zustand']} {p['fehler']}")
    check(len(p["teilnehmer"]) == 2 and "Unbekannt" not in p["abschrift"], f"Teilnehmer {p['teilnehmer']}, Abschrift {p['abschrift']}")
    s = ki("GET", "/protokoll")
    check(s["asr"] > 100000, f"Aufnahme an whisper nur {s['asr']} Byte")
    check(ruf("DELETE", f"/api/protokoll/{p['id']}")["ok"], "Löschen")


@mit_raum()
def pr2_protokoll_im_raum(lab, raum):
    """KI-Protokoll in einem festen Konferenzraum: Taste 8 schaltet ein, der Bot kommt mit der Ansage in den Raum"""
    a, c = lab.phone("LABa"), lab.phone("LABc")
    ki("POST", "/reset")
    ruf("PUT", "/api/protokoll", {"anbieter": "openai", "modell_id": "test", "schluessel": "sk-test"})
    vorher = {x["id"] for x in ruf("GET", "/api/protokoll")["protokolle"]}
    da, dc = waehlen(a, "300"), waehlen(c, "300")
    warten(lambda: im_raum(raum) == 2, "nicht beide im Raum", 10)
    check([k["kennung"] for k in ruf("GET", "/api/protokoll")["konferenzen"]] == [f"a:telrise-{raum}"], "Raum nicht gelistet")
    da.dtmf("8")
    warten(lambda: any(k["protokoll"] for k in ruf("GET", "/api/protokoll")["konferenzen"]), "Taste 8 schaltet das Protokoll nicht ein", 10)
    warten(lambda: im_raum(raum) == 3, "der Bot kommt nicht mit der Ansage in den Raum", 8)
    time.sleep(8)
    hoeren_sich(da, dc, "mit Protokoll: ")
    da.hangup()
    dc.hangup()
    neu = lambda: [x for x in ruf("GET", "/api/protokoll")["protokolle"] if x["id"] not in vorher]
    warten(lambda: neu() and neu()[0]["zustand"] in ("fertig", "fehler"), "kein Protokoll", 30)
    p = ruf("GET", f"/api/protokoll/{neu()[0]['id']}")
    check(p["zustand"] == "fertig" and len(p["teilnehmer"]) == 2 and "Unbekannt" not in p["abschrift"],
          f"Protokoll: {p['zustand']} {p['fehler']}, Teilnehmer {p['teilnehmer']}, Abschrift {p['abschrift']}")
    ruf("DELETE", f"/api/protokoll/{p['id']}")


@kilauf
def ke10_halten_holen(lab):
    """Durchgestelltes Gespräch am Tischtelefon halten, die App holt es mit *8"""
    a = lab.phone("LABa", app=APP)
    dc, dg = zu_hause_verbinden(lab)
    halten(dg)
    uebernommen(a.call("*8"), dg, dc)
    dc.hangup()


@kilauf
def ke11_eigene_regel(lab):
    """Türklingel (22) ruft die interne Nummer 280 des KI-Empfangs: eigene Begrüßung und Personen, zu_hause lässt
    Tischtelefon und Apps von 21 zugleich klingeln, ohne vorher verfuegbar zu fragen"""
    a, c, g = lab.phone("LABa", app=APP), lab.phone("LABc"), lab.phone("LABgig")
    e = ruf("GET", "/api/ki")
    ruf("PUT", "/api/ki", {**{k: v for k, v in e.items() if not isinstance(v, dict) or k == "nacht"}, "nummer": "280", "anrufer": [
        {"nummer": "22", "name": "Haustür", "begruessung": "Zu wem?", "anweisung": "Türklingel", "personen": ["Thomas"], "alle": True, "nachts": True}]})
    try:
        ki("POST", "/skript", [{"name": "zu_hause", "args": {"person": "Thomas"}, "warten": 3}])
        dc = c.call("280")
        check(dc.wait_state("up", 10), f"280: {dc.state}, Status {dc.status}")
        k = ki_stand()["sitzungen"][-1]
        check(k["konfig"]["begruessung"] == "Zu wem?" and k["konfig"]["anweisung"] == "Türklingel", f"Konfiguration {k['konfig']}")
        check(k["parameter"]["personen"] == "Thomas", f"Personen {k['parameter']}")
        dg, da = g.wait_incoming(12), a.wait_incoming(3)
        check(dg and da, f"nicht alle Geräte klingeln (Telefon {bool(dg)}, App {bool(da)})")
        da.answer()
        hoeren_sich(dc, da, "Türklingel: ")
        dc.hangup()
    finally:
        ruf("PUT", "/api/ki", {**{k: v for k, v in e.items() if not isinstance(v, dict) or k == "nacht"}, "nummer": "", "anrufer": []})


@kilauf
def ke12_ferne_und_umleitung(lab):
    """Unterdrückt und Ausland gehen statt an 21 zum Assistenten, Inland klingelt. 21 leitet auf den KI-Empfang um: Thomas gilt
    als nicht verfügbar, handy erreicht seine Apps an der Umleitung vorbei, das Tischtelefon klingelt nicht"""
    a, c, g = lab.phone("LABa", app=APP), lab.phone("LABc"), lab.phone("LABgig")
    ruf("PUT", f"/api/anlage/rufnummer/{NR1}", {"leitung": 1, "ziel": "21"})
    try:
        ruf("PUT", "/api/anrufsperre", {"anonym": "ki", "fern": "ausland"})
        for i, von in enumerate(("anonymous", "+441632960001"), 1):
            amt_ruft(von=von)
            warten(lambda: len(ki_stand()["sitzungen"]) == i, f"{von}: kein Gespräch mit dem Assistenten", 10)
            check(ki_stand()["sitzungen"][-1]["parameter"]["person"] == "Thomas", f"Person {ki_stand()['sitzungen'][-1]['parameter']}")
            niemand_klingelt(a, g, sekunden=1)
            amt_befehl("channel request hangup all")
            warten(lambda: amt_gespraeche() == 0, "das Amt hat das Gespräch noch", 8)
        amt_ruft(von="+49301111111")
        r = g.wait_incoming(10)
        check(r, "Inland klingelt nicht")
        amt_befehl("channel request hangup all")
        warten(lambda: amt_gespraeche() == 0, "das Amt hat das Gespräch noch", 8)
        lab.reset() if hasattr(lab, "reset") else time.sleep(2)
        ki("POST", "/reset")
        ki("POST", "/skript", [{"name": "verfuegbar", "args": {"person": "Thomas"}, "warten": 1},
                               {"name": "handy", "args": {"person": "Thomas", "ansage": "Küche"}, "warten": 1}])
        ruf("PUT", "/api/umleitung/21", {"immer": "ki"})
        dc = waehlen(c, "21")
        check(ki_ergebnis(1) == {"ok": True, "verfuegbar": False}, f"verfuegbar: {ki_ergebnis(1)}")
        da = a.wait_incoming(20)
        check(da, "die App klingelt nicht, Umleitung nicht durchbrochen")
        niemand_klingelt(g, sekunden=1)
        dc.hangup()
        return "ok"
    finally:
        ruf("PUT", "/api/umleitung/21", {"immer": ""})
        ruf("PUT", "/api/anrufsperre", {"anonym": "", "fern": ""})


@kilauf
def ke13_assistenz(lab):
    """21 leitet auf die Assistenz um: 22 klingelt mit „Name von 21: …“ und gibt den Anruf an 21 weiter; eine Nummer aus der
    Liste und 22 selbst klingeln direkt an 21. Mit KI-Assistent geht der gleich dran und verbindet auf Wunsch mit 22"""
    a, c, g = lab.phone("LABa", app=APP), lab.phone("LABc"), lab.phone("LABgig")
    ruf("PUT", f"/api/anlage/rufnummer/{NR1}", {"leitung": 1, "ziel": "21"})
    chef = next(x["name"] for x in ruf("GET", "/api/anlage")["anschluesse"] if x["nummer"] == "21")

    def ende(*dialoge) -> None:
        amt_befehl("channel request hangup all")
        warten(lambda: amt_gespraeche() == 0, "das Amt hat das Gespräch noch", 8)
        for d in dialoge:
            check(d.wait_state("ended", 5), "klingelt nach dem Auflegen weiter")

    try:
        ruf("PUT", "/api/assistenz/21", {"personen": ["22"], "aus": [], "ki": False, "sekunden": 8, "durch": [{"nummer": "0175 1111111", "name": "Wichtig"}]})
        ruf("PUT", "/api/umleitung/21", {"immer": "assistenz"})
        amt_ruft(von="+49301111111")
        dc = c.wait_incoming(10)
        check(dc, "die Assistenz klingelt nicht")
        von = dc.invite.header("from")
        check(f"{chef}: " in von and "+49301111111" in von, f"Anzeige: {von}")
        niemand_klingelt(a, g, sekunden=1)
        dc.answer()
        echo(dc, "Assistenz: ")
        dc.refer("21")
        dg, da = g.wait_incoming(10), a.wait_incoming(10)
        check(dg and da, "weitergegebener Anruf klingelt nicht an 21")
        dg.answer()
        echo(dg, "weitergegeben: ")
        ende(dg)
        amt_ruft(von="+491751111111")
        dg, da = g.wait_incoming(10), a.wait_incoming(10)
        check(dg and da, "Nummer aus der Liste klingelt nicht an 21")
        niemand_klingelt(c, sekunden=1)
        ende(dg, da)
        d = c.call("21")
        dg, da = g.wait_incoming(10), a.wait_incoming(10)
        check(dg and da, "die Assistenz erreicht 21 nicht")
        c.cancel(d)
        check(dg.wait_state("ended", 5) and da.wait_state("ended", 5), "klingelt nach dem Abbruch weiter")
        check(not ki_stand()["sitzungen"], "der KI-Assistent war dran, obwohl er aus ist")
        petra = next((p["name"] for p in ruf("GET", "/api/ki")["personen"] if p["anschluss"] == "22"), "") or next(
            x["name"] for x in ruf("GET", "/api/anlage")["anschluesse"] if x["nummer"] == "22")
        ruf("PUT", "/api/assistenz/21", {"ki": True})
        ki("POST", "/skript", [{"name": "zu_hause", "args": {"person": petra}, "warten": 1}])
        amt_ruft(von="+49301111111")
        s = ki_sitzung(10)
        check(s["parameter"]["person"] == "Thomas" and s["parameter"]["personen"].split(",")[1:] == [petra], f"Person {s['parameter']}")
        dc = c.wait_incoming(10)
        check(dc, "der KI-Assistent verbindet nicht mit 22")
        check("Thomas: " in dc.invite.header("from"), f"Anzeige: {dc.invite.header('from')}")
        niemand_klingelt(a, g, sekunden=1)
        dc.answer()
        echo(dc, "über den KI-Assistenten: ")
        ende()
        return "ok"
    finally:
        ruf("PUT", "/api/umleitung/21", {"immer": ""})
        ruf("PUT", "/api/assistenz/21", {"personen": [], "ki": False, "durch": []})


def main(args: list[str]) -> int:
    global KEY
    KEY, geraete = einrichten()
    DEVICES.update(geraete)
    bereit()
    ruf("PUT", "/api/anrufsperre", {"auto": False})      # die Abläufe rufen ständig mit derselben Nummer an (Sperre: N3)
    if args[:1] == ["--anrufen"]:
        anrufen(args[1], *map(float, args[2:3]))
        return 0
    if args[:1] == ["--annehmen"]:
        annehmen(float(args[1]))
        return 0
    failed = 0
    for name in args or [n for n in SCENARIOS if AMT or n[0] == "S"]:
        if os.environ.get("OHNE_EXT") and name[0] == "D":
            print(f"{name} übersprungen (ohne Zugang von außen)", flush=True)
            continue
        if os.environ.get("OHNE_STANDORTE") and name[0] == "P":
            print(f"{name} übersprungen (ohne Standorte)", flush=True)
            continue
        if name.startswith("RP") and (os.environ.get("OHNE_RAND") or not os.environ.get("RAND_PUB")):
            print(f"{name} übersprungen (ohne Rand-Proxy)", flush=True)
            continue
        if not os.environ.get("STANDORT") and name[0] == "P":
            print(f"{name} übersprungen (ohne zweiten Standort, STANDORT nicht gesetzt)", flush=True)
            continue
        lab, f = Lab(), SCENARIOS[name]
        try:
            ergebnis = f(lab)
            lab.pruefen()
            print(f"{name} {ergebnis or 'ok'}", flush=True)
        except Fehler as e:
            failed += 1
            print(f"{name} FEHLER {e}", flush=True)
        finally:
            lab.close()
            time.sleep(0.5)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
