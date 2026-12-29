"""Chat und Anwesenheit in Cisco Jabber (Betrieb ohne CME): telrise antwortet wie der Cisco-Server für „IM and Presence“.

Eingeschaltet im Tab Anmeldung (Dokument „jabber“, {"chat": bool}), dazu das Modul Chat und ein Jabber-Gerät.

1. Anmeldung per SOAP: Jabber -> Dienst „cisco“ HTTPS 8443 /EPASSoap/service/v80 … v105 -> telrise /ipphone/epas/…:
   login (Kennwort oder Token der Anmeldeseite) -> Sitzungsschlüssel, get-all-config -> Einstellungen (daraus nimmt Jabber
   seine eigene Adresse, Presence.IMAddress), get-onetime-password -> Einmal-Kennwort für XMPP.
2. XMPP: Jabber -> Dienst „cisco“ TCP 5222, der nur STARTTLS macht und danach alles an Port 8082 hier durchreicht. Erste Zeile
   dort: „TELRISE <Adresse des Jabber>“. Anmeldung mit CISCO-VTG-TOKEN (base64 „userid=…\\0token=<Einmal-Kennwort>“) oder
   OAUTHBEARER (Token der Anmeldeseite).

Es ist kein allgemeiner XMPP-Server: Nachrichten gehen in den Chat von Telrise (chat.py, Verlauf, Domain-Regel und Weg nach
draußen wie bei den Apps), die Anwesenheit kommt aus der Besetztanzeige (praesenz.py), ergänzt um das, was jemand in seinem
Jabber einstellt. Adresse eines Anschlusses ist die E-Mail-Adresse seines Benutzers, sonst <Nummer>@<Domain>.
Kontaktliste und Ablage (jabber:iq:private) liegen je Nummer im Dokument „jabber-kontakte“.
Mehrere Jabber einer Nummer (Mac und Windows) gleichen sich über „MDM“ von Cisco ab: Kopien selbst geschriebener Nachrichten
(subtype „mdm:sent“, auch aus der App) und „gelesen“ (mdm:read). Empfangenes kommt wie ohne MDM, ein neues Jabber bekommt den Verlauf.
Gruppen aus den Apps (chat.py) stehen als Kontakt in der Liste „Gruppen“; Nachrichten daraus beginnen mit dem Namen des
Absenders. Anlegen und Ändern geht nur in den Apps, Jabbers eigene Gruppenchats (MUC) gibt es hier nicht.
Text und Adressen stehen nie im Protokoll.
"""
from __future__ import annotations

import nebenlauf
import base64
import binascii
import hashlib
import hmac
import os
import re
import secrets
import socket
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from xml.etree import ElementTree
from xml.parsers import expat
from xml.sax.saxutils import escape, quoteattr

from flask import Response, request

import chat
import jabber_sso
import sprachen
from praesenz import normal

PORT = int(os.environ.get("TELRISE_JABBER_PORT") or "8082")
DATEI = ".jabberchat"          # im Volume „cisco“: wohin der Dienst 5222 durchreicht; fehlt sie, lauscht er dort nicht
KONTAKTE = "jabber-kontakte"
VERSIONEN = ("v80", "v90", "v100", "v105")
CUP_VERSION = "10.5.1.10000-9"
EINMAL_S = 300                 # so lange gilt ein Einmal-Kennwort (auch mehrmals: Jabber baut die Verbindung neu auf)
SITZUNGEN_MAX = 300
VOR_ANMELDUNG_S, VOR_ANMELDUNG_MAX = 20, 32768
ZEICHEN_MAX, TIEFE_MAX = 262144, 40        # eine Nachricht (stanza)
PING_S, TOT_S = 120, 400
KONTAKTE_MAX, ABLAGE_MAX = 500, 65536
GRUPPE, GRUPPE_FREMD, GRUPPE_CHAT = "Kollegen", "Extern", "Gruppen"

NS_SOAP, NS_EPAS = "http://schemas.xmlsoap.org/soap/envelope/", "urn:cisco:epas:soap"
NS_SOAP12 = "http://www.w3.org/2003/05/soap-envelope"
NS_C, NS_ST, NS_SASL = "jabber:client", "http://etherx.jabber.org/streams", "urn:ietf:params:xml:ns:xmpp-sasl"
NS_BIND, NS_SESSION = "urn:ietf:params:xml:ns:xmpp-bind", "urn:ietf:params:xml:ns:xmpp-session"
NS_ROSTER, NS_PRIVAT, NS_SPERRE = "jabber:iq:roster", "jabber:iq:private", "jabber:iq:privacy"
NS_INFO, NS_ITEMS = "http://jabber.org/protocol/disco#info", "http://jabber.org/protocol/disco#items"
NS_PING, NS_VCARD, NS_VERSION, NS_ZEIT = "urn:xmpp:ping", "vcard-temp", "jabber:iq:version", "urn:xmpp:time"
NS_TIPPT, NS_FEHLER = "http://jabber.org/protocol/chatstates", "urn:ietf:params:xml:ns:xmpp-stanzas"
NS_MDM = "http://protocols.cisco.com/mdm:1"
XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"

_TOKEN = re.compile(rb"[A-Za-z0-9_.-]{1,64}\.[0-9a-f]{40}")
_EINMAL = re.compile(rb"token=([A-Za-z0-9_-]{43})")
_UNGUELTIG = re.compile("[^\t\n\r\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")
BESETZT = {"klingelt": "Klingelt", "spricht": "Am Telefon", "gehalten": "Am Telefon", "termin": "In einem Termin"}
NS_PIDF, NS_RPID = "urn:ietf:params:xml:ns:pidf", "urn:cisco:params:xml:ns:pidf:rpid"


def rein(text: str) -> str:
    """Zeichen weg, die in XML nicht vorkommen dürfen (ein einziges beendete die Verbindung)"""
    return _UNGUELTIG.sub("", str(text or ""))


def bare(jid: str) -> str:
    return str(jid or "").split("/", 1)[0].strip().lower()


def als_text(el, um: str = NS_C, **attr) -> str:
    """Element ohne Namensraum-Kürzel, die versteht Jabber nur beim Rahmen (stream:…); attr ersetzt Attribute"""
    ns, _, name = el.tag[1:].partition("}") if el.tag[0] == "{" else (um, "", el.tag)
    a = {("xml:lang" if k == XML_LANG else k): v for k, v in el.attrib.items() if k[0] != "{" or k == XML_LANG} | attr
    return (f"<{name}" + (f" xmlns={quoteattr(ns)}" if ns != um else "") + "".join(f" {k}={quoteattr(rein(v))}" for k, v in a.items()) + ">"
            + escape(rein(el.text)) + "".join(als_text(k, ns) + escape(rein(k.tail)) for k in el) + f"</{name}>")


class Kaputt(Exception):
    pass


class Strom:
    """Liest den XMPP-Strom: erst den Rahmen <stream:stream>, dann jedes vollständige Element darin"""

    def __init__(self):
        self.neu()

    def neu(self) -> None:
        self.p = p = expat.ParserCreate("UTF-8", "}")
        p.buffer_text = True
        p.StartElementHandler, p.EndElementHandler, p.CharacterDataHandler = self._auf, self._zu, self._text
        p.StartDoctypeDeclHandler = p.EntityDeclHandler = p.ProcessingInstructionHandler = self._verboten
        self.tiefe, self.stapel, self.fertig, self.menge = 0, [], [], 0

    def _verboten(self, *_):
        raise Kaputt("restricted-xml")

    def _auf(self, name, attr):
        el = ElementTree.Element("{" + name if "}" in name else name, {("{" + k if "}" in k else k): v for k, v in attr.items()})
        self.tiefe += 1
        if self.tiefe > TIEFE_MAX:
            raise Kaputt("policy-violation")
        if self.tiefe == 1:
            if el.tag != "{" + NS_ST + "}stream":
                raise Kaputt("invalid-namespace")
            self.fertig.append(el)
            return
        if self.stapel:
            self.stapel[-1].append(el)
        self.stapel.append(el)

    def _zu(self, _name):
        self.tiefe -= 1
        if self.tiefe == 0:
            self.fertig.append(None)
            return
        el = self.stapel.pop()
        if not self.stapel:
            self.fertig.append(el)
            self.menge = 0

    def _text(self, t):
        if self.stapel:
            el = self.stapel[-1]
            if len(el):
                el[-1].tail = (el[-1].tail or "") + t
            else:
                el.text = (el.text or "") + t

    def lesen(self, daten: bytes) -> list:
        self.menge += len(daten)
        if self.menge > ZEICHEN_MAX:
            raise Kaputt("policy-violation")
        try:
            self.p.Parse(daten, False)
        except expat.ExpatError:
            raise Kaputt("not-well-formed") from None
        if not self.stapel:
            self.menge = 0
        aus, self.fertig = self.fertig, []
        return aus


class JabberChat:
    def __init__(self, app, an, alle, passend):
        self.app, self.an, self.db, self.alle, self.passend = app, an, an.db, alle, passend
        self.sperre = threading.RLock()
        self.sitzungen: set[Sitzung] = set()
        self.einmal: dict[str, tuple[str, float]] = {}       # sha256 -> (Gerät, bis)
        if (p := app.config.get("PRAESENZ")) is not None:
            p.beobachter.append(self.praesenz_neu)

    # ---- an oder aus ----
    def eingeschaltet(self) -> bool:
        return self.db.get(jabber_sso.DOK, {}).get("chat") is True and "CHAT" in self.app.config and bool(self.app.config["CHAT_AN"]())

    def an_sein(self) -> bool:
        return self.eingeschaltet() and bool(self.alle())

    def bereit(self) -> bool:
        """Nicht am Server in Bereitschaft, solange der andere dient: Der Chat liegt dort"""
        red = self.app.config.get("REDUNDANZ")
        return self.an_sein() and not (red is not None and red.anderer_dient)

    def geraete(self, nr: str) -> list[str]:
        return [n for n, g in self.alle() if normal(g["number"]) == normal(nr)] if self.eingeschaltet() else []

    # ---- Adresse <-> Nummer ----
    def benutzer(self) -> dict[str, list[str]]:
        """E-Mail-Adresse -> Nummern aller nicht gesperrten Benutzer"""
        return {k.lower(): [normal(n) for n in u.get("numbers", []) if normal(n)]
                for k, u in sorted(self.db.get("telrise-users", {}).get("users", {}).items())
                if "@" in k and not u.get("gesperrt") and u.get("numbers")}

    def domain(self, nr: str = "") -> str:
        """Domain der eigenen Adresse; die häufigste, wenn die Nummer keinen Benutzer hat"""
        b = self.benutzer()
        doms = [m.rpartition("@")[2] for m, n in b.items() if normal(nr) in n] or [m.rpartition("@")[2] for m in b]
        return max(sorted(set(doms)), key=doms.count) if doms else (os.environ.get("SIP_PUBLIC_DOMAIN") or "telrise.local").strip().lower()

    def adresse(self, kennung: str) -> str:
        """Jabber-Adresse zu einem Teilnehmer des Chats (Nummer oder schon eine Adresse draußen)"""
        if not chat.ist_nummer(kennung):
            return kennung
        b, n = self.benutzer(), normal(kennung)
        # zuerst, wessen Hauptnummer es ist
        return next((m for m, x in b.items() if x[0] == n), "") or next((m for m, x in b.items() if n in x), "") or f"{n}@{self.domain()}"

    def teilnehmer(self, jid: str) -> str:
        """Nummer oder Adresse draußen zu einer Jabber-Adresse. Jabber bildet Adressen selbst (Benutzername@Domain, dabei
        auch mail\\40domain@domain), deshalb gilt auch der Teil vor dem @."""
        b, j = self.benutzer(), bare(jid)
        local, _, dom = j.rpartition("@")
        local = local.replace("\\40", "@")
        nummern = b.get(j) or b.get(local)
        if not nummern and dom in {m.rpartition("@")[2] for m in b} | {self.domain()}:
            if re.fullmatch(r"\+?[0-9]{1,16}", local):
                return normal(local)
            nummern = next((x for m, x in b.items() if m.split("@")[0] == local), None)
            if not nummern and re.fullmatch(r"[^@\s]+@[^@\s]+", local):
                return local                             # Adresse draußen aus der Suche: Jabber hängt die eigene Domain an
        if nummern:
            g = self.app.config["CHAT_GERAETE"]
            return next((n for n in nummern if g(n)), nummern[0])
        return j

    def gruppen(self, nr: str) -> dict[str, str]:
        return {g["id"]: g["name"] for g in self.app.config["CHAT"].gruppen(nr)}

    def text(self, m: dict) -> str:
        """Text einer Nachricht, in Gruppen mit dem Namen davor"""
        return f"{self.name(m['autor'])}: {m['text']}" if m.get("autor") else m["text"]

    def name(self, kennung: str) -> str:
        if chat.ist_gruppe(kennung):
            return (self.app.config["CHAT"].gruppe(kennung) or {}).get("name") or GRUPPE_CHAT
        j = self.adresse(kennung)
        u = next((u for k, u in self.db.get("telrise-users", {}).get("users", {}).items() if k.lower() == j), {})
        return u.get("name") or self.app.config["CHAT_NAMEN"]().get(normal(kennung), "") or j.split("@")[0]

    # ---- Kontakte ----
    def kollegen(self) -> str:
        """Name der Gruppe für Kollegen ohne eigene, wählbar im Tab Benutzer"""
        p = self.app.config.get("PRAESENZ")
        return (p.titel() if p is not None else "") or GRUPPE

    def ablage(self, nr: str) -> dict:
        """{"kontakte": {jid: {"name", "gruppen"}}, "privat": {…}}. Beim ersten Mal die Kollegen der Besetztanzeige"""
        n = normal(nr)
        with self.sperre:
            d = self.db.get(KONTAKTE, {})
            if n in d:
                return d[n]
        kontakte = {}
        if (p := self.app.config.get("PRAESENZ")) is not None:
            for k in p.liste(n)["kollegen"]:
                if not k["ausgeblendet"]:
                    kontakte.setdefault(self.adresse(k["nummer"]), {"name": self.name(k["nummer"]), "gruppen": [GRUPPE]})
        kontakte.pop(self.adresse(n), None)
        neu = {"kontakte": dict(list(kontakte.items())[:KONTAKTE_MAX]), "privat": {}}
        self.ablegen(n, neu)
        return neu

    def ablegen(self, nr: str, wert: dict) -> None:
        with self.sperre:
            self.db.put(KONTAKTE, {**self.db.get(KONTAKTE, {}), normal(nr): wert})

    def eingeordnet(self, nr: str) -> dict[str, str]:
        """{jid: Gruppe} der Kollegen, derselbe Stand wie in den Apps (praesenz.py). Beim ersten Mal kommen die Gruppen
        dazu, die der Benutzer bisher nur in Jabber angelegt hat"""
        n, p = normal(nr), self.app.config["PRAESENZ"]
        a, z, nummern = self.ablage(nr), p.gruppen(nr), {}
        for k in p.liste(n)["kollegen"]:
            nummern.setdefault(self.adresse(k["nummer"]), []).append(normal(k["nummer"]))
        if not a.get("gruppen_da"):
            for jid, k in a["kontakte"].items():
                g = next((g for g in k["gruppen"] if g not in (GRUPPE, self.kollegen())), "")
                if g and jid in nummern and not any(x in z for x in nummern[jid]):
                    p.setze_gruppe(n, nummern[jid], g)
            self.ablegen(n, {**self.ablage(n), "gruppen_da": True})
            z = p.gruppen(nr)
        return {jid: next((z[x] for x in liste if x in z), "") for jid, liste in nummern.items()}

    def einordnen(self, nr: str, jid: str, gruppen: list[str]) -> bool:
        """Gruppe eines Kollegen aus Jabber übernehmen; bei mehreren die, die neu dazukam. False: kein Kollege"""
        p, jetzt = self.app.config.get("PRAESENZ"), {}
        if p is None or jid not in (jetzt := self.eingeordnet(nr)):
            return False
        eigene = [g for g in map(p.gruppenname, gruppen) if g and g not in (GRUPPE, self.kollegen())]
        neu = next((g for g in eigene if g != jetzt[jid]), eigene[0] if eigene else "")
        p.setze_gruppe(nr, [k["nummer"] for k in p.liste(normal(nr))["kollegen"] if self.adresse(k["nummer"]) == jid], neu)
        return True

    def kontakte(self, nr: str) -> dict:
        """Kontaktliste, wie Jabber sie sehen soll: die gespeicherte, ohne ausgeblendete und nicht mehr vorhandene Anschlüsse
        (gespeichert bleiben sie), dazu Kollegen, die seitdem neu sind. „weg“: hat der Benutzer in Jabber entfernt"""
        n, a, p = normal(nr), self.ablage(nr), self.app.config.get("PRAESENZ")
        if p is None or not p.anschluss_nummern():
            return a["kontakte"]
        b, aus, gruppen = self.benutzer(), {}, self.gruppen(n)
        for jid, k in a["kontakte"].items():
            t = self.teilnehmer(jid)
            if chat.ist_gruppe(t):                               # Name und Mitgliedschaft gelten aus dem Chat
                if t in gruppen:
                    aus[jid] = {**k, "name": gruppen[t]}
                continue
            if chat.ist_adresse(t) or any(p.abonnierbar(x) for x in b.get(jid) or [t]):
                aus[jid] = k
        da = {self.teilnehmer(j) for j in a["kontakte"]} | {n}
        for k in p.liste(n)["kollegen"]:
            jid = self.adresse(k["nummer"])
            if (not k["ausgeblendet"] and jid not in aus and jid not in a.get("weg", []) and self.teilnehmer(jid) not in da
                    and jid != self.adresse(n) and len(aus) < KONTAKTE_MAX):
                aus[jid] = {"name": self.name(k["nummer"]), "gruppen": [self.kollegen()]}
        for jid, name in gruppen.items():
            if jid not in da and jid not in a.get("weg", []) and len(aus) < KONTAKTE_MAX:
                aus[jid] = {"name": name, "gruppen": [GRUPPE_CHAT]}
        for jid, g in self.eingeordnet(n).items():
            if jid in aus:
                aus[jid] = {**aus[jid], "gruppen": [g or self.kollegen()]}
        for jid in self.app.config["CHAT"].draussen(n):          # mit wem draußen schon geschrieben wurde
            if jid not in aus and jid not in a.get("weg", []) and len(aus) < KONTAKTE_MAX:
                aus[jid] = {"name": jid, "gruppen": [GRUPPE_FREMD]}
        return aus

    # ---- Anwesenheit ----
    def zustand(self, jid: str, sprache: str) -> tuple[str, str, str]:
        """(type, show, Text) eines Kontakts: „unavailable“ oder leer = da"""
        t = self.teilnehmer(jid)
        if chat.ist_adresse(t):
            return "unavailable", "", ""             # Anwesenheit von draußen gibt es nicht
        if chat.ist_gruppe(t):
            return "", "", ""
        p = self.app.config.get("PRAESENZ")
        z = p.zustand(t)[0] if p is not None and p.abonnierbar(t) else "unbekannt"
        if z == "unbekannt":                         # auch: unsichtbar
            return "unavailable", "", ""
        if z != "frei":
            return "", "away", sprachen.text(sprache, BESETZT[z])
        with self.sperre:
            selbst = [s.gezeigt for s in self.sitzungen if s.nr == t and s.gezeigt is not None]
        # selbst eingestellt; bei mehreren Jabber zählt der, an dem am ehesten jemand sitzt
        return min(selbst, key=lambda x: (x[0] != "", ("", "chat", "dnd", "away", "xa").index(x[1]))) if selbst else ("", "", "")

    def praesenz_neu(self) -> None:
        with self.sperre:
            liste = list(self.sitzungen)
        for s in liste:
            s.wecken("praesenz")

    def neue_nachricht(self, nummern: set) -> None:
        n = {normal(x) for x in nummern if not chat.ist_adresse(x)}
        with self.sperre:
            liste = [s for s in self.sitzungen if s.nr in n]
        for s in liste:
            s.wecken("praesenz")                     # zuerst die Kontaktliste: vielleicht jemand Neues von draußen
            s.wecken("chat")

    # ---- Zugang ----
    def einmal_neu(self, name: str) -> str:
        wert, jetzt = secrets.token_urlsafe(32), time.monotonic()
        with self.sperre:
            self.einmal = {k: v for k, v in self.einmal.items() if v[1] > jetzt}
            self.einmal[hashlib.sha256(wert.encode()).hexdigest()] = (name, jetzt + EINMAL_S)
        return wert

    def geraet(self, name: str) -> tuple[str, dict] | None:
        return next(((n, g) for n, g in self.alle() if n == name), None)

    def aus_schluessel(self, wert: str) -> tuple[str, dict] | None:
        """Gerät zum Sitzungsschlüssel (aus dem Kennwort des Geräts abgeleitet, übersteht Neustarts)"""
        g = self.geraet(wert.rpartition(".")[0])
        return g if g and hmac.compare_digest(jabber_sso.token(g[0], g[1]["password"], "sitzung").encode(), wert.encode()) else None

    def aus_sasl(self, roh: bytes, ip: str) -> tuple[str, dict] | None:
        if (m := _EINMAL.search(roh)):
            with self.sperre:
                name, bis = self.einmal.get(hashlib.sha256(m.group(1)).hexdigest(), ("", 0))
            if name and bis > time.monotonic():
                return self.geraet(name)
        if (m := _TOKEN.search(roh)):
            t = self.passend(None, m.group(0).decode(), ip=ip)
            return t[0] if t else None
        return None


class Sitzung:
    """Eine Verbindung eines Jabber: ein Faden liest und antwortet, einer schickt Nachrichten und Anwesenheit"""

    def __init__(self, jc: JabberChat, s: socket.socket, ip: str):
        self.jc, self.s, self.ip = jc, s, ip
        self.name = self.nr = self.jid = self.ressource = ""
        self.gezeigt: tuple[str, str, str] | None = None       # was dieser Jabber zeigt; None = noch nichts
        self.sprache, self.da, self.zu = "de", False, False
        self.schreibt = threading.Lock()
        self.bed = threading.Condition()
        self.anlass: set[str] = set()
        self.liste: dict | None = None               # Kontakte, die dieses Jabber kennt (jid -> Eintrag)
        self.gemeldet: dict[str, tuple] = {}                   # Kontakt -> zuletzt geschickter Zustand
        self.offen: list[tuple[int, float]] = []               # geschickte, noch nicht bestätigte Nachrichten (id, wann)
        self.pings: dict[str, int] = {}                        # Ping -> letzte Nachricht davor
        self.mdm, self.marke, self.ab = False, "", -1          # Abgleich an; Name des Merkers; letzte geschickte Nachricht
        self.eigene: set[int] = set()                          # hier geschrieben: nicht noch einmal schicken
        self.sendet = threading.Lock()
        self.lesestand = jc.app.config["CHAT"].uhr()
        self.alias: dict[str, str] = {}                        # Adresse draußen -> wie dieses Jabber sie nennt
        self.empfangen = time.monotonic()

    # ---- senden ----
    def raus(self, text: str) -> None:
        try:
            with self.schreibt:
                self.s.sendall(text.encode("utf-8", "replace"))
        except OSError:
            self.beenden()

    def beenden(self, grund: str = "", still: bool = False) -> None:
        if self.zu:
            return
        self.zu = True
        try:
            if not still and self.schreibt.acquire(timeout=2):
                try:
                    self.s.settimeout(3)
                    self.s.sendall(((f'<stream:error><{grund} xmlns="urn:ietf:params:xml:ns:xmpp-streams"/></stream:error>' if grund else "")
                                    + "</stream:stream>").encode())
                finally:
                    self.schreibt.release()
        except OSError:
            pass
        try:
            self.s.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        with self.bed:
            self.bed.notify_all()

    def wecken(self, was: str) -> None:
        with self.bed:
            self.anlass.add(was)
            self.bed.notify_all()

    # ---- lesen ----
    def lauf(self) -> None:
        strom, beginn, menge, schritt, grund = Strom(), time.monotonic(), 0, "nichts empfangen", "aufgelegt"
        try:
            while not self.zu:
                self.s.settimeout(None if self.name else max(0.1, VOR_ANMELDUNG_S - (time.monotonic() - beginn)))
                daten = self.s.recv(16384)
                if not daten:
                    return
                self.empfangen = time.monotonic()
                menge += len(daten)
                if not self.name and not self.jc.bereit():
                    # In Bereitschaft (auch kurz nach einem Update) nur trennen: Jede <failure/> hält Jabber für ein
                    # ungültiges Token und versucht es nie wieder; nach einer abgebrochenen Verbindung schon
                    grund = "Server in Bereitschaft"
                    self.beenden(still=True)
                    return
                if not self.name and menge > VOR_ANMELDUNG_MAX:
                    raise Kaputt("policy-violation")
                self.bestaetigen()
                for el in strom.lesen(daten):
                    if el is None:
                        grund = "abgemeldet"
                        return
                    schritt = re.sub(r"[^a-z:/-]", "", el.tag.rpartition("}")[2])[:20] + "".join(
                        "/" + re.sub(r"[^a-z]", "", k.tag.rpartition("}")[2])[:20] for k in list(el)[:1]) + (
                        " " + re.sub(r"[^A-Z0-9-]", "", el.get("mechanism", ""))[:20] if el.get("mechanism") else "")
                    if el.tag == "{" + NS_ST + "}stream":
                        self.kopf(el)
                    elif not self.name:
                        if self.sasl(el):
                            strom.neu()
                            break
                    else:
                        self.stanza(el)
        except Kaputt as e:
            grund = str(e)
            self.beenden(grund)
        except OSError as e:
            grund = type(e).__name__
        except Exception as e:  # noqa: BLE001 - nur diese Verbindung endet, ohne Inhalt im Protokoll
            print(f"Jabber: Chat-Verbindung beendet ({type(e).__name__})", flush=True)
            self.beenden("internal-server-error")
        finally:
            self.beenden()
            with self.jc.sperre:
                self.jc.sitzungen.discard(self)
            if self.da:
                print(f"Jabber: {self.name} vom Chat abgemeldet", flush=True)
                self.jc.praesenz_neu()
            else:
                print(f"Jabber: Chat-Verbindung von {self.ip} ohne Anmeldung zu Ende ({grund}, zuletzt {schritt})", flush=True)

    def kopf(self, el) -> None:
        self.sprache = sprachen.anlage()            # nicht xml:lang: Dort nennt Jabber auch mit deutscher Oberfläche Englisch
        dom = self.jid.rpartition("@")[2] if self.jid else re.sub(r"[^a-z0-9.-]", "", el.get("to", "").lower())[:200]
        if self.name:
            f = f'<bind xmlns="{NS_BIND}"/><session xmlns="{NS_SESSION}"/><mdm xmlns="{NS_MDM}"/>'
        else:
            f = f'<mechanisms xmlns="{NS_SASL}"><mechanism>CISCO-VTG-TOKEN</mechanism><mechanism>OAUTHBEARER</mechanism></mechanisms>'
        self.raus(f'<?xml version="1.0" encoding="UTF-8"?><stream:stream xmlns="{NS_C}" xmlns:stream="{NS_ST}" id="{secrets.token_hex(8)}" '
                  f'from={quoteattr(dom)} version="1.0" xml:lang="{self.sprache}"><stream:features>{f}</stream:features>')

    def sasl(self, el) -> bool:
        def nein(grund: str) -> bool:
            self.raus(f'<failure xmlns="{NS_SASL}"><{grund}/></failure>')
            return False
        if el.tag != "{" + NS_SASL + "}auth":
            return nein("malformed-request")
        text = "".join((el.text or "").split())
        try:                                    # OAUTHBEARER: Jabber schickt das Token selbst, ohne Base64
            roh = text.encode() if _TOKEN.fullmatch(text.encode()) else base64.b64decode(text, validate=True)
        except (binascii.Error, ValueError):
            return nein("incorrect-encoding")
        g = self.jc.aus_sasl(roh, self.ip)
        if g is None:
            print(f"Jabber: Chat-Anmeldung von {self.ip} abgelehnt ({re.sub('[^A-Z0-9-]', '', el.get('mechanism', ''))[:30]})", flush=True)
            return nein("not-authorized")
        self.nr, self.jid = normal(g[1]["number"]), self.jc.adresse(g[1]["number"])
        self.name = g[0]
        self.raus(f'<success xmlns="{NS_SASL}"/>')
        return True

    def stanza(self, el) -> None:
        art = el.tag.rpartition("}")[2]
        if art == "iq":
            self.iq(el)
        elif el.tag == "{" + NS_MDM + "}enable":
            self.mdm = True
            self.raus(f'<enabled xmlns="{NS_MDM}"/>')
        elif not self.ressource:
            raise Kaputt("not-authorized")
        elif art == "message":
            self.message(el)
        elif art == "presence":
            self.presence(el)

    # ---- iq ----
    def iq(self, el) -> None:
        typ, kid, an = el.get("type"), el.get("id", ""), bare(el.get("to", ""))
        if typ not in ("get", "set"):
            if kid in self.pings:                    # Antwort auf unseren Ping: Alles davor ist angekommen
                self.bestaetigen(self.pings.pop(kid))
            return
        frage = next(iter(el), None)
        ns = frage.tag[1:].partition("}")[0] if frage is not None and frage.tag[0] == "{" else ""
        kopf = f"id={quoteattr(kid)}" + (f" from={quoteattr(el.get('to'))}" if el.get("to") else "") \
            + (f" to={quoteattr(self.jid + '/' + self.ressource)}" if self.ressource else "")

        def gut(inhalt: str = "") -> None:
            self.raus(f'<iq type="result" {kopf}>{inhalt}</iq>' if inhalt else f'<iq type="result" {kopf}/>')

        def nein(grund: str, art: str = "cancel") -> None:
            self.raus(f'<iq type="error" {kopf}><error type="{art}"><{grund} xmlns="{NS_FEHLER}"/></error></iq>')

        selbst = not an or an == self.jid or "@" not in an
        if frage is None:
            nein("bad-request", "modify")
        elif ns == NS_BIND and typ == "set" and not self.ressource:
            self.anbinden((frage.findtext("{" + NS_BIND + "}resource") or "").strip())
            gut(f'<bind xmlns="{NS_BIND}"><jid>{escape(self.jid + "/" + self.ressource)}</jid></bind>')
        elif not self.ressource:
            nein("not-allowed")
        elif ns in (NS_SESSION, NS_PING):
            gut() if selbst else nein("service-unavailable")
        elif ns == NS_ROSTER and selbst:
            self.kontaktliste(typ, frage, gut, nein)
        elif ns == NS_PRIVAT and selbst:
            self.privat(typ, frage, gut, nein)
        elif ns == NS_VCARD:
            gut(self.vcard(an or self.jid)) if typ == "get" else nein("feature-not-implemented")
        elif ns == NS_INFO and typ == "get":
            node = frage.get("node")
            if node:
                nein("item-not-found")
            elif "@" in an:
                gut(f'<query xmlns="{NS_INFO}"><identity category="account" type="registered"/></query>')
            else:
                gut(f'<query xmlns="{NS_INFO}"><identity category="server" type="im" name="Telrise"/>'
                    + "".join(f'<feature var="{f}"/>' for f in (NS_INFO, NS_ITEMS, NS_ROSTER, NS_PRIVAT, NS_PING, NS_VCARD, NS_VERSION, NS_ZEIT)) + "</query>")
        elif ns == NS_ITEMS and typ == "get":
            gut(f'<query xmlns="{NS_ITEMS}"/>')      # keine Räume, keine Dateiübertragung
        elif ns == NS_VERSION and typ == "get":
            gut(f'<query xmlns="{NS_VERSION}"><name>Telrise</name><version>1</version></query>')
        elif ns == NS_ZEIT and typ == "get":
            gut(f'<time xmlns="{NS_ZEIT}"><tzo>+00:00</tzo><utc>{datetime.now(timezone.utc):%Y-%m-%dT%H:%M:%SZ}</utc></time>')
        elif ns == NS_SPERRE:
            # Sperren einzelner Kontakte gibt es nicht: ablehnen, statt so zu tun
            if typ == "set" and any(i.get("action") == "deny" for i in frage.iter("{" + NS_SPERRE + "}item")):
                nein("feature-not-implemented")
            elif typ == "get" and len(frage):
                nein("item-not-found")
            else:
                gut(f'<query xmlns="{NS_SPERRE}"/>' if typ == "get" else "")
        else:
            nein("service-unavailable")

    def anbinden(self, wunsch: str) -> None:
        self.ressource = re.sub(r"[^A-Za-z0-9_.-]", "", wunsch)[:64] or "jabber-" + secrets.token_hex(4)
        with self.jc.sperre:
            alte = [s for s in self.jc.sitzungen if s is not self and s.name == self.name and s.ressource == self.ressource]
            self.jc.sitzungen.add(self)
        for s in alte:
            s.beenden("conflict")
        print(f"Jabber: {self.name} am Chat angemeldet", flush=True)
        self.da = True
        threading.Thread(target=self.melder, daemon=True, name="jabber-chat").start()

    def eintrag(self, jid: str, k: dict) -> str:
        abo = "none" if chat.ist_adresse(self.jc.teilnehmer(jid)) else "both"
        return f"<item jid={quoteattr(jid)} name={quoteattr(rein(k['name']))} subscription=\"{abo}\">" + "".join(
            f"<group>{escape(rein(g))}</group>" for g in k["gruppen"]) + "</item>"

    def kontaktliste(self, typ, frage, gut, nein) -> None:
        a = self.jc.ablage(self.nr)
        if typ == "get":
            self.liste = {j: self.eintrag(j, k) for j, k in self.jc.kontakte(self.nr).items()}
            gut(f'<query xmlns="{NS_ROSTER}">' + "".join(self.liste.values()) + "</query>")
            return
        posten = frage.findall("{" + NS_ROSTER + "}item")
        jid = bare(posten[0].get("jid", "")) if len(posten) == 1 else ""
        if "@" not in jid or len(jid) > 300:
            return nein("bad-request", "modify")
        kontakte, weg = dict(a["kontakte"]), [j for j in a.get("weg", []) if j != jid]
        if posten[0].get("subscription") == "remove":
            kontakte.pop(jid, None)
            weg = [*weg, jid][-KONTAKTE_MAX:]
            stueck = f"<item jid={quoteattr(jid)} subscription=\"remove\"/>"
        else:
            if jid not in kontakte and len(kontakte) >= KONTAKTE_MAX:
                return nein("resource-constraint", "wait")
            gruppen = [(g.text or "").strip()[:200] for g in posten[0].findall("{" + NS_ROSTER + "}group")][:20]
            kontakte[jid] = {"name": (posten[0].get("name") or kontakte.get(jid, {}).get("name") or self.jc.name(self.jc.teilnehmer(jid)))[:200],
                             "gruppen": [g for g in gruppen if g]}
            try:
                kollege = self.jc.einordnen(self.nr, jid, kontakte[jid]["gruppen"])
                a = self.jc.ablage(self.nr)
                if kollege:
                    kontakte[jid]["gruppen"] = [self.jc.eingeordnet(self.nr).get(jid) or self.jc.kollegen()]
            except ValueError:                       # zu viele Gruppen
                return nein("resource-constraint", "wait")
            stueck = self.eintrag(jid, kontakte[jid])
        self.jc.ablegen(self.nr, {**a, "kontakte": kontakte, "weg": weg})
        gut()
        self.verteilen(stueck, jid)

    def verteilen(self, stueck: str, jid: str) -> None:
        """Änderung der Kontaktliste an alle Jabber dieser Nummer"""
        with self.jc.sperre:
            liste = [s for s in self.jc.sitzungen if s.nr == self.nr]
        for s in liste:
            s.kontakt_melden(jid, stueck)
            s.wecken("praesenz")

    def kontakt_melden(self, jid: str, stueck: str) -> None:
        if self.liste is not None:
            self.liste = {**{j: x for j, x in self.liste.items() if j != jid}, **({} if ' subscription="remove"/>' in stueck else {jid: stueck})}
        self.gemeldet.pop(jid, None)
        self.raus(f'<iq type="set" id="k{secrets.token_hex(4)}" to={quoteattr(self.jid + "/" + self.ressource)}><query xmlns="{NS_ROSTER}">{stueck}</query></iq>')

    def privat(self, typ, frage, gut, nein) -> None:
        """Ablage für Jabber selbst (Reihenfolge der Gruppen und Ähnliches): so zurück, wie es kam"""
        kind = next(iter(frage), None)
        if kind is None:
            return nein("bad-request", "modify")
        a = self.jc.ablage(self.nr)
        if typ == "get":
            return gut(f'<query xmlns="{NS_PRIVAT}">{a["privat"].get(kind.tag) or als_text(ElementTree.Element(kind.tag), NS_PRIVAT)}</query>')
        neu = {**a["privat"], kind.tag[:300]: als_text(kind, NS_PRIVAT)}
        if sum(map(len, neu.values())) > ABLAGE_MAX:
            return nein("resource-constraint", "wait")
        self.jc.ablegen(self.nr, {**a, "privat": neu})
        gut()

    def vcard(self, jid: str) -> str:
        import jabber
        t = self.jc.teilnehmer(jid)
        if chat.ist_adresse(t):
            return f'<vCard xmlns="{NS_VCARD}"/>'
        if chat.ist_gruppe(t):
            return f'<vCard xmlns="{NS_VCARD}"><FN>{escape(rein(self.jc.name(t)))}</FN></vCard>'
        mail = self.jc.adresse(t)
        e = next((e for e in jabber.verzeichnis(self.jc.db) if e["id"].lower() == mail), {})
        def feld(name: str, wert: str) -> str:
            return f"<{name}>{escape(rein(wert))}</{name}>" if wert else ""
        return (f'<vCard xmlns="{NS_VCARD}">' + feld("FN", e.get("displayName") or self.jc.name(t))
                + f"<N>{feld('FAMILY', e.get('lastName', ''))}{feld('GIVEN', e.get('firstName', ''))}</N>"
                + feld("TITLE", e.get("title", "")) + (f"<ORG><ORGUNIT>{escape(rein(e['department']))}</ORGUNIT></ORG>" if e.get("department") else "")
                + f"<TEL><WORK/><VOICE/><NUMBER>{escape(e.get('phoneNumber') or t)}</NUMBER></TEL>"
                + (f"<TEL><CELL/><VOICE/><NUMBER>{escape(e['mobileNumber'])}</NUMBER></TEL>" if e.get("mobileNumber") else "")
                + (f"<EMAIL><INTERNET/><USERID>{escape(e['email'])}</USERID></EMAIL>" if e.get("email") else "") + "</vCard>")

    # ---- Nachrichten ----
    def message(self, el) -> None:
        if el.get("type") in ("error", "headline"):
            return
        mit, art = self.jc.teilnehmer(el.get("to", "")), el.get("subtype", "")
        if art.startswith("mdm:"):                               # Meldung an die anderen Jabber, keine Nachricht
            if art == "mdm:read" and mit != self.nr and (wer := self.jc.app.config["CHAT"].gelesen(self.nr, mit, 2 ** 62)):
                self.jc.app.config["CHAT_EREIGNIS"]([n for n in wer if not chat.ist_adresse(n)] + [self.nr])
            return
        if not chat.ist_nummer(mit):
            self.alias[mit] = bare(el.get("to", ""))
        text = el.findtext("{" + NS_C + "}body")
        tippt = next((k.tag.rpartition("}")[2] for k in el if k.tag.startswith("{" + NS_TIPPT + "}")), "")

        def nein(grund: str, hinweis: str) -> None:
            self.raus(f"<message type=\"error\" id={quoteattr(el.get('id', ''))} from={quoteattr(el.get('to', ''))} to={quoteattr(self.jid + '/' + self.ressource)}>"
                      f'<error type="cancel"><{grund} xmlns="{NS_FEHLER}"/><text xmlns="{NS_FEHLER}">{escape(sprachen.text(self.sprache, hinweis))}</text></error></message>')
        if el.get("type") == "groupchat":
            return nein("feature-not-implemented", "Gruppen legst du in der Telrise-App an, danach stehen sie hier in der Kontaktliste.")
        if not self.jc.bereit():
            return nein("service-unavailable", "Das Modul Chat ist ausgeschaltet.")
        if text or tippt in ("active", "composing"):             # wer antwortet oder das Fenster öffnet, hat gelesen
            c = self.jc.app.config["CHAT"]
            if (wer := c.gelesen(self.nr, mit, 2 ** 62)):
                self.jc.app.config["CHAT_EREIGNIS"]([n for n in wer if not chat.ist_adresse(n)] + [self.nr])
        if text:
            try:
                with self.sendet:                                # der andere Faden wartet, bis die id bekannt ist
                    self.eigene.add(self.jc.app.config["CHAT_SENDEN"](self.nr, mit, text, "jabber:" + self.name)["id"])
            except chat.ChatFehler as e:
                return nein("not-acceptable", str(e))
        elif tippt:
            with self.jc.sperre:
                ziele = [s for s in self.jc.sitzungen if s.nr == mit and s is not self]
            for s in ziele:
                s.raus(f"<message type=\"chat\" from={quoteattr(self.jid + '/' + self.ressource)} to={quoteattr(s.jid + '/' + s.ressource)}>"
                       f'<{tippt} xmlns="{NS_TIPPT}"/></message>')

    def nachrichten(self) -> None:
        """Neue Nachrichten an diese Nummer. Als bekommen gelten sie erst, wenn Jabber danach wieder etwas geschickt hat"""
        c = self.jc.app.config["CHAT"]
        ich, voll, gelesen = self.jid + "/telrise", self.jid + "/" + self.ressource, {}
        if self.ab < 0:                                          # bis zur Version mit Abgleich gab es einen Merker je Gerät
            self.ab = c.merker(self.marke, self.nr, self.name if self.marke.endswith("/mac") else "", self.mdm)

        def zeit(t: float) -> str:
            return f'<delay xmlns="urn:xmpp:delay" stamp="{datetime.fromtimestamp(t, timezone.utc):%Y-%m-%dT%H:%M:%S.000Z}"/>'

        while not self.zu:
            with self.sendet:
                liste = (c.verlauf if self.mdm else c.offen)(self.nr, self.ab)
                eigene = {m["id"] for m in liste} & self.eigene
                self.eigene -= eigene
            if not liste:
                break
            for m in liste:
                self.ab = m["id"]
                if m["von"] == self.nr:
                    if m["id"] not in eigene:
                        an = self.alias.get(m["an"]) or self.jc.adresse(m["an"])
                        self.raus(f'<message type="chat" subtype="mdm:sent" uuid="t{m["id"]}" from={quoteattr(self.jid)} to={quoteattr(voll)}>'
                                  f'<message type="chat" id="t{m["id"]}" from={quoteattr(ich)} to={quoteattr(an)}>'
                                  f"<body>{escape(rein(m['text']))}</body>{zeit(m['zeit'])}</message></message>")
                else:
                    if m["gelesen"]:
                        gelesen[m["von"]] = (m["id"], m["gelesen"])
                    von = self.alias.get(m["von"]) or self.jc.adresse(m["von"])
                    self.raus(f'<message type="chat" id="t{m["id"]}" from={quoteattr(von + "/telrise")} to={quoteattr(voll)}>'
                              f"<body>{escape(rein(self.jc.text(m)))}</body><active xmlns=\"{NS_TIPPT}\"/>"
                              + (zeit(m["zeit"]) if time.time() - m["zeit"] > 30 else "") + "</message>")
                with self.bed:
                    self.offen.append((m["id"], time.monotonic()))
            self.ping(liste[-1]["id"])
        if self.mdm:                                             # in der App oder an einem anderen Jabber gelesen
            for von, i, t in c.gelesen_seit(self.nr, self.lesestand):
                gelesen[von] = (i, t)
                self.lesestand = max(self.lesestand, t)
            for von, (i, t) in gelesen.items():
                von = self.alias.get(von) or self.jc.adresse(von)
                self.raus(f'<message type="chat" subtype="mdm:read" uuid="t{i}" from={quoteattr(self.jid)} to={quoteattr(voll)}>'
                          f'<message type="chat" id="r{i}" from={quoteattr(ich)} to={quoteattr(von)}>{zeit(t)}</message></message>')

    def bestaetigen(self, bis: int = 0) -> None:
        """Nachrichten bis zu dieser id sind angekommen, ebenso alle, nach denen Jabber 2 s später noch etwas schickt"""
        jetzt = time.monotonic()
        with self.bed:
            ids = [i for i, t in self.offen if i <= bis or jetzt - t > 2]
            self.offen = [x for x in self.offen if x[0] not in ids]
        if ids and self.ressource:
            wer = self.jc.app.config["CHAT"].bekommen(self.marke, self.nr, ids)
            if wer:
                self.jc.app.config["CHAT_EREIGNIS"]([n for n in wer if not chat.ist_adresse(n)] + [self.nr])

    def ping(self, bis: int = 0) -> None:
        dom, kid = self.jid.rpartition("@")[2], "p" + secrets.token_hex(4)
        if bis:
            self.pings[kid] = bis
        self.raus(f'<iq type="get" id="{kid}" from={quoteattr(dom)} to={quoteattr(self.jid + "/" + self.ressource)}><ping xmlns="{NS_PING}"/></iq>')

    # ---- Anwesenheit ----
    def presence(self, el) -> None:
        typ, an = el.get("type", ""), bare(el.get("to", ""))
        if typ in ("subscribe", "unsubscribe") and an:
            # niemand muss zustimmen: Die Besetztanzeige zeigt allen Kollegen dasselbe
            self.raus(f"<presence type=\"{typ}d\" from={quoteattr(an)} to={quoteattr(self.jid)}/>")
            self.gemeldet.pop(an, None)
            self.wecken("praesenz")
        if typ not in ("", "unavailable") or an:
            return
        show = el.findtext("{" + NS_C + "}show") or ""
        neu = (typ, show if show in ("chat", "away", "xa", "dnd") else "", (el.findtext("{" + NS_C + "}status") or "")[:200])
        if not self.marke:                           # Jabber nennt die Plattform (…/jabber?v=15.3.1&p=win), die Ressource wechselt
            m = next((m for k in el if (m := re.search(r"[?&]p=([a-z]{2,10})\b", k.get("node", "")))), None)
            self.marke = self.name + ("/" + m.group(1) if m else "")
        erste, self.gezeigt = self.gezeigt is None, neu
        ich = self.jid + "/" + self.ressource
        with self.jc.sperre:
            meine = [s for s in self.jc.sitzungen if s.nr == self.nr]
        for s in meine:                              # auch an sich selbst, daran erkennt Jabber, dass es gilt
            s.raus(als_text(el, **{"from": ich, "to": s.jid + "/" + s.ressource}))
        self.wecken("praesenz")
        if erste:
            self.wecken("chat")
        self.jc.praesenz_neu()

    def anwesenheit(self) -> None:
        z = self.jc.zustand(self.jid, self.sprache)
        if z[2] in {sprachen.text(self.sprache, t) for t in BESETZT.values()} and z[1] == "away" or "" in self.gemeldet:
            # der eigene Status aus Gespräch und Termin; vorher nichts, dann gilt, was Jabber selbst eingestellt hat
            z = self.gezeigt if z[0] else z
            # den eigenen Status liest Jabber nur aus diesem Zusatz, <show> und <status> übergeht es. Kein <meeting/> oder
            # <on-the-phone/>: Damit zeigte es nur „Abwesend“, den Text aus <note> nimmt es nur ohne diese Merkmale
            self.zeigen("", self.jid + "/composed", z, f'<presence xmlns="{NS_PIDF}" entity={quoteattr("sip:" + self.jid)}>'
                        f'<person xmlns="{NS_RPID}" id={quoteattr(self.jid)}><activities>'
                        f'<{ {"dnd": "dnd", "away": "away", "xa": "away"}.get(z[1], "available") }/></activities>'
                        + (f"<note>{escape(rein(z[2]))}</note>" if z[2] else "") + "</person></presence>")
        kontakte = self.jc.kontakte(self.nr)
        if self.liste is not None:                   # Haken am Anschluss, neuer oder gelöschter Anschluss
            soll = {j: self.eintrag(j, k) for j, k in kontakte.items()}
            for jid in [j for j in self.liste if j not in soll]:
                self.kontakt_melden(jid, f"<item jid={quoteattr(jid)} subscription=\"remove\"/>")
            for jid in [j for j, x in soll.items() if self.liste.get(j) != x]:
                self.kontakt_melden(jid, soll[jid])
        for jid in kontakte:
            self.zeigen(jid, jid + "/telrise", self.jc.zustand(jid, self.sprache))

    def zeigen(self, wer: str, von: str, z: tuple[str, str, str], dazu: str = "") -> None:
        if self.gemeldet.get(wer) == z:
            return
        self.gemeldet[wer] = z
        typ, show, text = z
        self.raus(f"<presence from={quoteattr(von)} to={quoteattr(self.jid + '/' + self.ressource)}"
                  + (' type="unavailable"/>' if typ else ">" + (f"<show>{show}</show>" if show else "")
                     + (f"<status>{escape(rein(text))}</status>" if text else "") + f"<priority>1</priority>{dazu}</presence>"))

    def melder(self) -> None:
        letzter = time.monotonic()
        while not self.zu:
            with self.bed:
                if not self.anlass:
                    self.bed.wait(15)
                anlass, self.anlass = self.anlass, set()
            try:
                if self.zu:
                    return
                g = self.jc.geraet(self.name)
                if not self.jc.bereit() or g is None or normal(g[1]["number"]) != self.nr:
                    return self.beenden("system-shutdown")
                if self.gezeigt is not None:         # vorher will Jabber nichts bekommen (RFC 6121)
                    if "praesenz" in anlass:
                        self.anwesenheit()
                    if "chat" in anlass:
                        self.nachrichten()
                jetzt = time.monotonic()
                if jetzt - self.empfangen > TOT_S:
                    return self.beenden("connection-timeout")
                if jetzt - max(self.empfangen, letzter) > PING_S:
                    letzter = jetzt
                    self.ping()
            except Exception as e:  # noqa: BLE001 - ein Fehler in einer Quelle beendet nicht die Verbindung
                print(f"Jabber: Chat von {self.name}: {type(e).__name__}", flush=True)
                time.sleep(1)


def annehmen(jc: JabberChat, s: socket.socket, ip: str, erlaubt: set[str]) -> None:
    """Verbindung vom Dienst „cisco“: erste Zeile nennt die Adresse des Jabber"""
    try:
        if ip not in erlaubt:
            return
        s.settimeout(5)
        zeile = b""
        while not zeile.endswith(b"\n") and len(zeile) < 64:
            if not (z := s.recv(1)):
                return
            zeile += z
        if not (m := re.fullmatch(rb"TELRISE ([0-9.]{7,15})\n", zeile)):
            return
        s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        Sitzung(jc, s, m.group(1).decode()).lauf()
    except OSError:
        pass
    finally:
        s.close()


def register(app, an, alle, passend) -> JabberChat:
    """alle() -> Jabber-Geräte, passend(benutzer|None, kennwort|token) -> Geräte dazu (beide aus jabber.py)"""
    jc = JabberChat(app, an, alle, passend)
    app.config["JABBER_CHAT"] = jc

    def antwort(inhalt: str, status: int = 200) -> Response:
        r = Response(f'<?xml version="1.0" encoding="UTF-8"?><SOAP-ENV:Envelope xmlns:SOAP-ENV="{request.environ.get("telrise.soap", NS_SOAP)}" xmlns:ns1="{NS_EPAS}"><SOAP-ENV:Body>'
                     f"{inhalt}</SOAP-ENV:Body></SOAP-ENV:Envelope>", status, content_type=("application/soap+xml" if "telrise.soap" in request.environ else "text/xml") + "; charset=utf-8")
        r.headers["Cache-Control"] = "no-store"
        return r

    def unlesbar(grund: str, roh: bytes, wurzel=None) -> Response:
        """nur der Aufbau ins Protokoll (Namen der Elemente), nie Werte: Darin stehen Kennwörter"""
        def bau(el, tiefe: int = 0) -> str:
            innen = ",".join(bau(k, tiefe + 1) for k in list(el)[:12]) if tiefe < 5 else ""
            return re.sub(r"[^A-Za-z0-9:/._{}-]", "", el.tag)[:80] + (f"({innen})" if innen else "")
        print(f"Jabber: Chat, Anfrage nicht verstanden ({grund}, {len(roh)} Bytes): {bau(wurzel)[:600] if wurzel is not None else '-'}", flush=True)
        return fehler("Invalid session-key element in SOAP request header." if grund == "Sitzung" else "Bad request")

    def fehler(text: str) -> Response:
        return antwort(f"<SOAP-ENV:Fault><faultcode>SOAP-ENV:Client</faultcode><faultstring>{escape(text)}</faultstring></SOAP-ENV:Fault>", 500)

    def domains(nr: str) -> list[str]:
        return list(dict.fromkeys([jc.domain(nr)] + [m.rpartition("@")[2] for m in jc.benutzer()]))

    def einstellungen(nr: str, host: str) -> dict[str, dict[str, str]]:
        """Namen wie in Jabber (libjabberwerxcpp); Wahrheitswerte vergleicht es mit „TRUE“"""
        jid = jc.adresse(nr)
        return {"system": {"Presence.Domain": jid.rpartition("@")[2], "Presence.Primary.Address": host, "SOAP.Primary.Address": host,
                           "Presence.enableGlobal": "TRUE", "IM.enable": "TRUE", "IM.AllowLocalTranscript": "TRUE", "IM.AllowCutAndPaste": "TRUE",
                           "OfflineIM.suppress": "FALSE", "CUP.xmppClientSecure": "TRUE", "AdhocSubscriptions.Enabled": "FALSE"},
                "user": {"Presence.IMAddress": jid}}

    def teile(nr: str, host: str) -> dict[str, str]:
        e = einstellungen(nr, host)
        def werte(d: dict) -> str:
            return "".join(f"<ns1:property name={quoteattr(k)}>{escape(v)}</ns1:property>" for k, v in d.items())
        def doms(d: list) -> str:
            return "".join(f"<ns1:domain name={quoteattr(x)}/>" for x in d)
        return {"system-config": f"<ns1:get-system-config-resp>{werte(e['system'])}</ns1:get-system-config-resp>",
                "user-config": f"<ns1:get-user-config-resp>{werte(e['user'])}</ns1:get-user-config-resp>",
                "federated-domains": "<ns1:get-federated-domains-resp></ns1:get-federated-domains-resp>",
                "non-presence-aware-contacts": "<ns1:get-non-presence-aware-contacts-resp></ns1:get-non-presence-aware-contacts-resp>",
                "contact-info": "<ns1:get-contact-info-resp></ns1:get-contact-info-resp>",
                "im-domains": f"<ns1:get-im-domains-resp>{doms(domains(nr))}</ns1:get-im-domains-resp>"}

    @app.post("/ipphone/epas/<fassung>")
    def jabber_epas(fassung):
        if request.environ.get("cme.phone") != "1" or not jc.an_sein() or fassung not in VERSIONEN:
            return Response("Not found", 404, content_type="text/plain")
        if not jc.bereit():
            return Response("Service Unavailable", 503, content_type="text/plain")
        roh = request.get_data()
        if len(roh) > 65536 or b"<!" in roh:
            return unlesbar("Inhalt", roh)
        try:
            wurzel = ElementTree.fromstring(roh)
        except ElementTree.ParseError:
            return unlesbar("XML", roh)
        env = NS_SOAP
        if wurzel.tag == "{" + NS_SOAP12 + "}Envelope":                 # SOAP 1.2: Antwort ebenso
            env = request.environ["telrise.soap"] = NS_SOAP12
        def q(n: str) -> str:
            return "{" + NS_EPAS + "}" + n
        was = next(iter(wurzel.find("{" + env + "}Body") if wurzel.find("{" + env + "}Body") is not None else ()), None)
        if was is None or not was.tag.startswith("{" + NS_EPAS + "}"):
            return unlesbar("Aufbau", roh, wurzel)
        art = was.tag.partition("}")[2]
        if art == "login":
            wer, wort = (was.findtext(q("username")) or "").strip(), was.findtext(q("password")) or ""
            a = request.authorization
            if a is not None and a.type == "bearer" and a.token:
                wort = a.token
            ist_token = _TOKEN.fullmatch(wort.encode()) is not None
            g = passend(None, wort) if ist_token else passend(wer, wort) if wer and wort else []
            print(f"Jabber: Chat, Anmeldung {re.sub('[^A-Z_]', '', was.get('auth-type', ''))[:30] or 'ohne Art'} "
                  f"{'für ' + g[0][0] if g else 'abgelehnt'}", flush=True)
            if not g:
                return antwort("<ns1:login-resp><ns1:failure><ns1:reason>18007</ns1:reason></ns1:failure></ns1:login-resp>")
            name, d = g[0]
            return antwort(f'<ns1:login-resp><ns1:success cup-version="{CUP_VERSION}"><ns1:session-key>{escape(jabber_sso.token(name, d["password"], "sitzung"))}</ns1:session-key>'
                           "<ns1:service-versions>" + "".join(f"<ns1:version>{v}</ns1:version>" for v in VERSIONEN) + "</ns1:service-versions></ns1:success></ns1:login-resp>")
        el = wurzel.find("{" + env + "}Header/" + q("session-key"))
        g = jc.aus_schluessel((el.text or "").strip()) if el is not None else None
        if g is None:
            return unlesbar("Sitzung", roh, wurzel)
        name, d = g
        host = (request.host or "").split(":")[0]
        if art == "logout":
            return antwort("<ns1:logout-resp><ns1:success></ns1:success></ns1:logout-resp>")
        if art == "get-onetime-password":
            return antwort(f"<ns1:get-onetime-password-resp><ns1:success><ns1:password>{jc.einmal_neu(name)}</ns1:password></ns1:success></ns1:get-onetime-password-resp>")
        t = teile(d["number"], host)
        if art == "get-all-config":
            wahl = {k.tag.partition("}")[2] for k in was}
            return antwort("<ns1:get-all-config-resp>" + "".join(v for k, v in t.items() if not wahl or k in wahl) + "</ns1:get-all-config-resp>")
        if art.removeprefix("get-") in t:
            return antwort(t[art.removeprefix("get-")])
        print(f"Jabber: Chat, unbekannte Abfrage {re.sub('[^a-z-]', '', art)[:40]}", flush=True)
        return fehler("Not supported")

    if os.environ.get("TELRISE_DEMO") == "true" or PORT == 0:
        return jc
    dienst_starten(jc)
    return jc


def dienst_starten(jc: JabberChat, port: int = PORT, ordner=None, warten: float = 10) -> int:
    """Port für den Dienst „cisco“ und die Datei, die ihm sagt, wohin; liefert den Port"""
    import telefondienst
    host_ip = (os.environ.get("VM_HOST_IP") or os.environ.get("HOST_IP") or "").strip()
    eigene = telefondienst.eigene_adresse(host_ip)
    erlaubt = telefondienst.vertraut(host_ip, eigene)
    try:
        srv = socket.create_server(("0.0.0.0", port), backlog=50)
    except OSError as e:
        print(f"Jabber: Port {port} für den Chat nicht verfügbar ({type(e).__name__})", flush=True)
        return 0
    port = srv.getsockname()[1]
    platz = threading.BoundedSemaphore(SITZUNGEN_MAX)

    def einer(s, ip):
        try:
            annehmen(jc, s, ip, erlaubt)
        finally:
            platz.release()

    def dienen():
        while True:
            try:
                s, adr = srv.accept()
            except OSError:
                time.sleep(1)
                continue
            if not platz.acquire(blocking=False):
                s.close()
                continue
            threading.Thread(target=einer, args=(s, adr[0]), daemon=True, name="jabber-chat").start()

    def datei():
        import cisco_web
        while True:
            ziel = Path(ordner or cisco_web.cisco_dir()) / DATEI
            soll = f"{eigene}:{port}\n" if eigene and jc.bereit() else ""
            try:
                if ziel.parent.is_dir() and (ziel.read_text() if ziel.is_file() else "") != soll:
                    if soll:
                        neu = ziel.with_name(DATEI + ".neu")
                        neu.write_text(soll)
                        neu.chmod(0o644)
                        neu.replace(ziel)
                    else:
                        ziel.unlink()
            except Exception as e:  # noqa: BLE001 – der Faden läuft weiter
                nebenlauf.melden(f"Jabber: {DATEI} nicht geschrieben", type(e).__name__)
            time.sleep(warten)

    threading.Thread(target=dienen, daemon=True, name="jabber-chat-port").start()
    threading.Thread(target=datei, daemon=True, name="jabber-chat-datei").start()
    return port
