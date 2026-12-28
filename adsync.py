"""
adsync.py - Benutzer aus dem Active Directory abgleichen (nur ohne CME)

lesen() holt die Personen per LDAPS oder StartTLS (Zertifikat immer geprüft), planen() rechnet daraus das neue Dokument
telrise-users, ohne etwas zu ändern. Abgleich schreibt es unter der Sperre von portal.py. Regeln im Entwurf
docs/superpowers/specs/2026-12-19-benutzer-ad-pocketid-design.md. Das Protokoll nennt nur Zahlen.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
import socket
import ssl
import threading
import time
from dataclasses import dataclass, field

import adprov
import portal
import waehlplan
from anmeldung import DOK_STAND, PORTS, RE_MAIL, AnmeldungFehler, ad_vollstaendig

FRIST = 15                              # Sekunden für das ganze Lesen
SEITE = 500
DEAKTIVIERT = 0x2                       # userAccountControl ACCOUNTDISABLE
MITGLIED = "1.2.840.113556.1.4.1941"    # memberOf über verschachtelte Gruppen
MASSE_MIN = 5
# Zusätzlich für das Verzeichnis in Cisco Jabber (jabber.py), gespeichert unter users[…]["ad"], wenn im AD gefüllt
VERZEICHNIS = {"vorname": "givenName", "nachname": "sn", "abteilung": "department", "position": "title", "mobil": "mobile"}


class AdFehler(AnmeldungFehler):
    pass


class Abgelehnt(AdFehler):
    """Das AD ist erreichbar, nimmt aber Konto oder Kennwort nicht an"""


class Veraltet(AnmeldungFehler):
    status = 409


@dataclass
class Gelesen:
    personen: list[dict]                # {"guid", "mail", "name", "nummer"}
    uebersprungen: list[dict] = field(default_factory=list)     # {"guid", "name", "grund"}
    prov: set[str] | None = field(default_factory=set)          # GUID der Mitglieder von prov_gruppe, None = Gruppe fehlt im AD
    lesekonto: str = ""                 # GUID des Kontos, mit dem Telrise liest (planen() lässt es weg)


@dataclass
class Plan:
    neu: dict
    zeilen: list[dict]
    hinweise: list[str]
    zahlen: dict
    massensperre: bool
    kennung: str


# ---------------- Lesen ----------------

def verbinden(w: dict, ende: float):
    """Verbindung zum ersten erreichbaren Server, angemeldet mit dem Lesekonto"""
    import ldap3
    from ldap3.core.exceptions import LDAPException

    ctx = ssl.create_default_context(cadata=w["ca"] or None)
    # ab Python 3.13 Standard, lehnt manche Zertifikate von Windows-CAs ab; Kette, Name und Ablauf prüft es weiterhin
    ctx.verify_flags &= ~getattr(ssl, "VERIFY_X509_STRICT", 0)

    class Tls(ldap3.Tls):
        """Python prüft Kette und Namen selbst (mit SNI); ldap3 täte es mit eigenem Namensvergleich"""

        def wrap_socket(self, connection, do_handshake=False):
            connection.socket = ctx.wrap_socket(connection.socket, server_hostname=connection.server.host,
                                                do_handshake_on_connect=do_handshake)

    fehler = None
    for s in w["server"]:
        rest = int(ende - time.monotonic())
        if rest < 1:
            break
        host, _, port = s.partition(":")
        c = None
        try:
            srv = ldap3.Server(host, port=int(port or PORTS[w["tls"]]), use_ssl=w["tls"] == "ldaps",
                               tls=Tls(validate=ssl.CERT_REQUIRED), connect_timeout=min(5, rest), get_info=ldap3.NONE)
            c = ldap3.Connection(srv, user=w["konto"], password=w["kennwort"], auto_bind=ldap3.AUTO_BIND_NONE,
                                 auto_referrals=False, check_names=False, read_only=True, receive_timeout=min(5, rest))
            c.open()
            if w["tls"] == "starttls" and not c.start_tls():
                raise LDAPException("startTLS")
            if not c.bind():
                c.unbind()
                # ein falsches Kennwort nicht auf jedem Server wiederholen, sonst sperrt das AD das Konto
                raise Abgelehnt("Das AD lehnt das Lesekonto oder sein Kennwort ab.")
            return c
        except (LDAPException, OSError) as e:
            fehler = fehler or _grund(e)
            if c is not None and c.socket is not None:
                try:
                    c.socket.close()
                except OSError:
                    pass
    raise AdFehler(fehler or "Das AD antwortet nicht rechtzeitig.")


def _grund(e: Exception) -> str:
    t = str(e)
    if "CERTIFICATE_VERIFY_FAILED" in t:
        if "ostname mismatch" in t or "IP address mismatch" in t:
            return "Das Zertifikat des AD-Servers lautet auf einen anderen Namen. Bitte den Server mit diesem Namen eintragen."
        return "Dem Zertifikat des AD-Servers wird nicht vertraut. Bitte das CA-Zertifikat eintragen."
    if "startTLS" in t:
        return "Der AD-Server bietet kein StartTLS an."
    return f"AD-Server nicht erreichbar ({type(e).__name__})."


def person_filter(gruppe_dn: str = "") -> str:
    from ldap3.utils.conv import escape_filter_chars
    g = f"(memberOf:{MITGLIED}:={escape_filter_chars(gruppe_dn)})" if gruppe_dn else ""
    return f"(&(objectCategory=person)(objectClass=user){g})"


def gruppe_filter(name: str) -> str:
    from ldap3.utils.conv import escape_filter_chars
    n = escape_filter_chars(name)
    return f"(&(objectClass=group)(|(cn={n})(sAMAccountName={n})))"


def domaene(basis: str) -> str:
    """Wurzel der Domäne (die DC-Teile am Ende der Suchbasis): Gruppen liegen oft nicht bei den Benutzern"""
    m = re.search(r"(?:^|,)\s*(DC=[^,]+(?:\s*,\s*DC=[^,]+)*)\s*$", basis, re.I)
    return m[1] if m else basis


def _suchen(c, basis: str, filter: str, attribute: list[str], ende: float) -> list[dict]:
    """Alle Seiten; jede Antwort außer „success“ ist ein Fehler (nie mit einem Teil weiterrechnen)"""
    out, cookie = [], None
    while True:
        if time.monotonic() > ende:
            raise AdFehler("Das AD antwortet nicht rechtzeitig.")
        c.search(basis, filter, attributes=attribute, paged_size=SEITE, paged_cookie=cookie)
        r = c.result or {}
        if r.get("result") != 0:
            if r.get("description") == "noSuchObject":
                raise AdFehler("Die Suchbasis gibt es im AD nicht.")
            raise AdFehler(f"Das AD hat die Suche abgebrochen ({r.get('description', 'unbekannt')}).")
        out += [x for x in c.response or [] if x.get("type") == "searchResEntry"]
        cookie = (((r.get("controls") or {}).get("1.2.840.113556.1.4.319") or {}).get("value") or {}).get("cookie")
        if not cookie:
            return out


def _wert(x: dict, name: str) -> bytes:
    for k, v in (x.get("raw_attributes") or {}).items():
        if k.lower() == name.lower():
            v = v[0] if isinstance(v, list) and v else v
            return v if isinstance(v, bytes) else str(v).encode() if v else b""
    return b""


def _str(x: dict, name: str) -> str:
    return re.sub(r"\s+", " ", _wert(x, name).decode("utf-8", "replace")).strip()[:200]


def lesen(w: dict, verbinden=verbinden) -> Gelesen:
    """Personen aus dem AD, vollständig oder AdFehler"""
    from ldap3.core.exceptions import LDAPException
    ad_vollstaendig(w)
    ende = time.monotonic() + FRIST
    c = verbinden(w, ende)
    zu_spaet = threading.Event()

    def abbrechen():
        zu_spaet.set()
        try:
            c.socket.shutdown(socket.SHUT_RDWR)
        except (OSError, AttributeError):
            pass
    waechter = threading.Timer(max(0.1, ende - time.monotonic()), abbrechen)
    waechter.daemon = True
    waechter.start()
    try:
        dn = w["gruppe"]
        if dn and "=" not in dn:
            treffer = _suchen(c, domaene(w["basis"]), gruppe_filter(dn), ["cn"], ende)
            if len(treffer) != 1:
                raise AdFehler(f"Die Gruppe gibt es in der Domäne {'mehrfach' if treffer else 'nicht'}. "
                               "Bitte den vollständigen Namen (DN) eintragen.")
            dn = treffer[0]["dn"]
        roh = _suchen(c, w["basis"], person_filter(dn),
                      ["objectGUID", "mail", "displayName", "cn", "userAccountControl", "sAMAccountName", "userPrincipalName", *VERZEICHNIS.values(), w["feld"]], ende)
        prov = set()
        if w.get("prov_an") and w.get("prov_gruppe"):
            from ldap3.utils.conv import escape_filter_chars
            da = _suchen(c, domaene(w["basis"]),
                         f"(&(objectClass=group)(distinguishedName={escape_filter_chars(w['prov_gruppe'])}))", ["cn"], ende)
            prov = {_wert(x, "objectGUID").hex() for x in
                    _suchen(c, w["basis"], person_filter(w["prov_gruppe"]), ["objectGUID"], ende)} if da else None
    except (LDAPException, OSError) as e:
        raise AdFehler("Das AD antwortet nicht rechtzeitig." if zu_spaet.is_set()
                       else f"Die Verbindung zum AD ist abgebrochen ({type(e).__name__}).") from None
    finally:
        waechter.cancel()
        try:
            c.unbind()
        except Exception:  # noqa: BLE001 – Verbindung ist schon weg
            pass
    g = auswerten(roh, w["feld"], w["konto"])
    g.prov = prov
    return g


def kennwort_pruefen(w: dict, guid: str, kennwort: str, frist: float = 6, verbinden=verbinden) -> bool:
    """Stimmt das Kennwort des Benutzers mit dieser objectGUID? AdFehler, wenn das AD nicht antwortet. Fragt genau einmal:
    Jeder Fehlversuch zählt im AD und sperrt dort irgendwann das Konto; darauf achtet der Aufrufer."""
    from ldap3.core.exceptions import LDAPException
    if not kennwort or not re.fullmatch(r"[0-9a-f]{32}", guid or ""):   # leeres Kennwort: LDAP meldet dann anonym an
        return False
    ad_vollstaendig(w)
    ende = time.monotonic() + frist
    try:
        c = verbinden(w, ende)
        try:
            filter = "(objectGUID=" + "".join(f"\\{guid[i:i + 2]}" for i in range(0, 32, 2)) + ")"
            treffer = _suchen(c, w["basis"], filter, ["userAccountControl"], ende)
        finally:
            c.unbind()
        if len(treffer) != 1:
            return False
        uac = _str(treffer[0], "userAccountControl")
        if uac.isdigit() and int(uac) & DEAKTIVIERT:
            return False
        try:
            verbinden({**w, "konto": treffer[0]["dn"], "kennwort": kennwort}, ende).unbind()
        except Abgelehnt:
            return False
        return True
    except (LDAPException, OSError) as e:
        raise AdFehler(f"Die Verbindung zum AD ist abgebrochen ({type(e).__name__}).") from None


def ist_konto(x: dict, konto: str) -> bool:
    """Ist das der Eintrag des Lesekontos? Eingetragen als name@domäne, DOMÄNE\\name oder DN"""
    k, sam = konto.strip().lower(), _str(x, "sAMAccountName").lower()
    if "=" in k:
        return re.sub(r"\s*,\s*", ",", k) == re.sub(r"\s*,\s*", ",", str(x.get("dn") or "").lower())
    if "\\" in k:
        return bool(sam) and k.rpartition("\\")[2] == sam
    # ohne eigenen UPN gilt im AD <sAMAccountName>@<Domäne>
    dns = ".".join(re.findall(r"dc=([^,]+)", str(x.get("dn") or "").lower()))
    return bool(k) and k in (_str(x, "userPrincipalName").lower(), f"{sam}@{dns}")


def auswerten(roh: list[dict], feld: str, konto: str = "") -> Gelesen:
    personen, ohne, je_mail, lesekonto = [], [], {}, ""
    for x in roh:
        guid = _wert(x, "objectGUID").hex()
        uac = _str(x, "userAccountControl")
        if not guid or (uac.isdigit() and int(uac) & DEAKTIVIERT):
            continue
        p = {"guid": guid, "mail": _str(x, "mail").lower(), "name": (_str(x, "displayName") or _str(x, "cn"))[:100],
             "nummer": _str(x, feld)[:60], **{k: v[:100] for k, a in VERZEICHNIS.items() if (v := _str(x, a))}}
        if ist_konto(x, konto):
            lesekonto = guid
        if not RE_MAIL.fullmatch(p["mail"]):
            ohne.append({"guid": guid, "name": p["name"], "grund": "keine E-Mail-Adresse"})
            continue
        je_mail.setdefault(p["mail"], []).append(p)
    for gleiche in je_mail.values():
        if len(gleiche) == 1:
            personen += gleiche
        else:
            ohne += [{"guid": p["guid"], "name": p["name"], "grund": "E-Mail-Adresse mehrfach vergeben"} for p in gleiche]
    if not personen:
        raise AdFehler("Das AD liefert keinen Benutzer mit E-Mail-Adresse. Suchbasis und Gruppe prüfen.")
    return Gelesen(sorted(personen, key=lambda p: p["mail"]), sorted(ohne, key=lambda p: p["name"]), lesekonto=lesekonto)


# ---------------- Rechnen ----------------

def nummer_finden(roh: str, daten) -> str:
    """Interne Nummer des Anschlusses zu einer Telefonnummer aus dem AD oder "" """
    nr = re.sub(r"\(0\)", "", roh or "")
    nr = re.sub(r"[\s\-/.()\u00a0\u2010-\u2015]", "", nr)
    if not re.fullmatch(r"\+?[0-9]+", nr):
        return ""
    intern = {a["nummer"] for a in daten.anschluesse}
    e = waehlplan.e164(nr, "")                  # ohne + und ohne 0 ergibt das "": nur interne Nummer
    if e:
        ziel = {r["e164"]: r["ziel"] for r in daten.rufnummern}.get(e)
        for a in daten.anschluesse:             # eigene Rufnummer: abgehend, und die Rufnummer zeigt auf den Anschluss
            if a["abgehend"] == e and ziel == a["nummer"]:
                return a["nummer"]
        if ziel in intern:
            return ziel
    return nr if nr in intern else ""


def inhaber(users: dict, nr: str, ausser: str) -> str:
    """Schlüssel eines anderen Benutzers, dem der Anschluss gehört, oder "" """
    return next((k for k, u in sorted(users.items()) if k != ausser and nr in u.get("numbers", [])), "")


def _ohne_anschluss(users: dict) -> int:
    return sum(1 for u in users.values() if u.get("ad") and not u.get("gesperrt") and not u.get("numbers"))


def _von_aussen(d: dict, domains: list[str]) -> set[str]:
    return {k for k, u in d["users"].items() if u.get("numbers") and k.rpartition("@")[2] in domains}


def planen(d: dict, g: Gelesen, daten, domains: list[str]) -> Plan:
    """Neues Dokument telrise-users aus dem jetzigen und den Personen; d bleibt unverändert"""
    neu = copy.deepcopy(d)
    users, seen = neu["users"], neu["seen"]
    zeilen, hinweise, fest = [], [], set()      # fest: GUID, deren Eintrag in diesem Lauf unverändert bleibt
    wo = {u["ad"]["guid"]: k for k, u in users.items() if u.get("ad")}
    aktiv = {guid for guid, k in wo.items() if not users[k].get("gesperrt")}
    personen, uebersprungen = {p["guid"]: p for p in g.personen}, g.uebersprungen

    # Das Lesekonto ist kein Benutzer, außer es gehört jemandem: mit Telefonnummer im AD oder schon mit Anschluss
    lese = users.get(wo.get(g.lesekonto, ""), {})
    if g.lesekonto and not (personen.get(g.lesekonto) or {}).get("nummer") and not lese.get("numbers") and not lese.get("numbers_gesperrt"):
        personen.pop(g.lesekonto, None)
        uebersprungen = [x for x in uebersprungen if x["guid"] != g.lesekonto]
        aktiv.discard(g.lesekonto)
        if alt := wo.pop(g.lesekonto, ""):
            users.pop(alt)
        if not personen:
            if aktiv:                           # nie alle sperren, nur weil sonst niemand mehr gefunden wird
                raise AdFehler("Das AD liefert keinen Benutzer mit E-Mail-Adresse. Suchbasis und Gruppe prüfen.")
            hinweise.append("Außer dem Lesekonto liefert das AD keinen Benutzer mit E-Mail-Adresse. Suchbasis und Gruppe prüfen.")

    # geänderte E-Mail-Adressen, in Runden: Ein Schlüssel kann erst durch einen anderen Umzug frei werden
    offen = {guid: p for guid, p in personen.items() if guid in wo and wo[guid] != p["mail"]}
    umgezogen = {}
    while True:
        geht = [guid for guid, p in offen.items() if p["mail"] not in users]
        if not geht:
            break
        for guid in geht:
            alt, mail = wo[guid], offen.pop(guid)["mail"]
            users[mail] = users.pop(alt)
            if alt in seen:
                s = seen.pop(alt)
                seen.setdefault(mail, {**s, "email": mail})
            wo[guid] = mail
            umgezogen[guid] = alt
    for guid, p in offen.items():
        fest.add(guid)
        hinweise.append(f"{p['name']}: Die neue E-Mail-Adresse {p['mail']} gehört schon zu einem anderen Benutzer, "
                        f"der Eintrag {wo[guid]} bleibt unverändert.")

    fertig, will = [], {}                       # will: Schlüssel -> Anschluss, den die Nummer im AD ergibt
    for guid, p in personen.items():
        if guid in fest:
            continue
        key, alt = p["mail"], users.get(p["mail"])
        if alt and alt.get("ad") and alt["ad"]["guid"] != guid:
            hinweise.append(f"{p['name']}: {key} gehört schon zu einem anderen Konto aus dem AD. Ist es gesperrt, "
                            "den Benutzer im Tab Benutzer entfernen, dann übernimmt der nächste Abgleich das neue Konto.")
            continue
        u = dict(alt or {"numbers": []})
        zurueck = bool(u.pop("gesperrt", False))
        if zurueck:
            u["numbers"] = u.pop("numbers_gesperrt", [])
        u.setdefault("zuordnung", "hand" if u.get("numbers") else "ad")
        if p["name"]:
            u["name"] = p["name"]
        u["ad"] = {"guid": guid, "nummer": p["nummer"], **{k: p[k] for k in VERZEICHNIS if p.get(k)}}
        if u["zuordnung"] == "ad":
            # von adprov.py eingerichtet: behält seinen Anschluss, auch wenn im AD keine Nummer dafür steht
            will[key] = nummer_finden(p["nummer"], daten) or (
                next((n for n in u.get("numbers", []) if any(a["nummer"] == n for a in daten.anschluesse)), "") if u.get("prov") else "")
            u["numbers"] = [will[key]] if will[key] else []
        u.setdefault("numbers", [])
        users[key] = u
        fertig.append((guid, p, key, alt, zurueck))

    # Seine Telefonnummer darf im AD jeder selbst ändern. Ein Anschluss, der einem anderen gehört (oder den zwei zugleich
    # wollen), wird deshalb nie von selbst zugeordnet; wer ihn schon hatte, behält ihn.
    for key, (nr, wem) in {k: (nr, inhaber(users, nr, k)) for k, nr in will.items() if nr}.items():
        guid = users[key]["ad"]["guid"]
        if wem and nr not in d["users"].get(umgezogen.get(guid, key), {}).get("numbers", []):
            users[key]["numbers"] = []
            hinweise.append(f"{users[key].get('name') or key}: Anschluss {nr} nicht zugeordnet, ihn hat oder will auch {wem}. "
                            "Ist das gewollt, im Tab Benutzer von Hand zuordnen.")

    for guid, p, key, alt, zurueck in fertig:
        u = users[key]
        art = "neu" if not alt else "zurueck" if zurueck else "umgezogen" if guid in umgezogen \
            else "geaendert" if u != alt else ""
        if art:
            zeilen.append({"key": key, "art": art, "name": u.get("name", ""), "nummer": p["nummer"],
                           "anschluss": ", ".join(u["numbers"]), "hand": u["zuordnung"] == "hand",
                           "vorher": umgezogen.get(guid, "")})

    geschont = {x["guid"] for x in uebersprungen}
    gesperrt = [guid for guid in aktiv if guid not in personen and guid not in geschont]
    for guid in gesperrt:
        key = wo[guid]
        u = users[key]
        u["gesperrt"], u["numbers_gesperrt"], u["numbers"] = True, u.get("numbers", []), []
        zeilen.append({"key": key, "art": "gesperrt", "name": u.get("name", ""), "nummer": u["ad"].get("nummer", ""),
                       "anschluss": "", "hand": False, "vorher": ""})
    hinweise += [f"{x['name'] or 'Konto ohne Namen'}: übersprungen, {x['grund']}." for x in uebersprungen]

    zahl = {a: sum(z["art"] == a for z in zeilen) for a in ("neu", "geaendert", "umgezogen", "gesperrt", "zurueck")}
    zahl |= {"gelesen": len(personen), "uebersprungen": len(uebersprungen),
             "ohne_anschluss": _ohne_anschluss(users),
             "von_aussen": len(_von_aussen(neu, domains) - _von_aussen(d, domains))}
    reihenfolge = {a: i for i, a in enumerate(("gesperrt", "zurueck", "umgezogen", "neu", "geaendert"))}
    zeilen.sort(key=lambda z: (reihenfolge[z["art"]], z["key"]))
    kennung = hashlib.sha256(json.dumps([d["users"], users], sort_keys=True).encode()).hexdigest()[:32]
    return Plan(neu, zeilen, hinweise, zahl, len(gesperrt) >= MASSE_MIN and len(gesperrt) * 2 > len(aktiv), kennung)


# ---------------- Ausführen ----------------

class Abgleich:
    prov = None                         # adprov.Provisionierung, setzt anmeldung.register

    def __init__(self, app, einstellungen, daten, lesen=lesen):
        self.app, self.e, self.daten, self.lesen = app, einstellungen, daten, lesen
        self.lauf = threading.Lock()

    def _plan(self, g: Gelesen) -> tuple[dict, Plan]:
        d = portal.laden(self.e.db)
        f = self.app.config.get("SIP_DOMAINS")
        return d, planen(d, g, self.daten(), f() if f else [])

    def _prov(self, p: Plan, g: Gelesen, w: dict) -> tuple[list[dict], list[str]]:
        """Automatisch einrichten (adprov.py); gehört zu dem, was die Vorschau zeigt und die Kennung festhält"""
        zeilen, hinweise = self.prov.planen(p.neu["users"], g, w) if self.prov else ([], [])
        if zeilen:
            p.kennung = hashlib.sha256((p.kennung + json.dumps(zeilen, sort_keys=True)).encode()).hexdigest()[:32]
        return zeilen, hinweise

    def _allein(self):
        if not self.lauf.acquire(blocking=False):
            raise Veraltet("Ein Abgleich läuft gerade.")

    def vorschau(self) -> dict:
        self._allein()
        try:
            w = self.e.ad_werte()
            g = self.lesen(w)
            _, p = self._plan(g)
            prov, hinweise = self._prov(p, g, w)
        finally:
            self.lauf.release()
        domains = (self.app.config.get("SIP_DOMAINS") or list)()
        p.zahlen["von_aussen"] += sum(1 for z in prov if z["art"] == "neu" and z["key"].rpartition("@")[2] in domains)
        return {"zeilen": p.zeilen, "hinweise": p.hinweise + hinweise, "zahlen": p.zahlen, "massensperre": p.massensperre,
                "kennung": p.kennung, "einrichten": [z for z in prov if z["art"] != "da"]}

    def ausfuehren(self, kennung: str = "", url: str = "") -> dict:
        """Abgleichen. Mit Kennung: genau das aus der Vorschau übernehmen, sonst Veraltet. url: Adresse von Telrise für die
        QR-Codes, gemerkt für die selbsttätigen Läufe"""
        if not self.e.ad()["an"]:
            raise AnmeldungFehler("Der Abgleich mit dem AD ist ausgeschaltet.")
        if not kennung and not self.e.ad()["frei"]:
            raise AnmeldungFehler("Bitte zuerst die Vorschau ansehen und übernehmen.")
        self._allein()
        try:
            w = self.e.ad_werte()
            g = self.lesen(w)
            with portal.LOCK:
                d, p = self._plan(g)
                prov, hinweise = self._prov(p, g, w)
                if kennung and kennung != p.kennung:
                    raise Veraltet("Seit der Vorschau hat sich etwas geändert. Bitte die Vorschau neu laden.")
                if p.massensperre and not kennung:
                    raise Veraltet(f"Angehalten: {p.zahlen['gesperrt']} Benutzer würden gesperrt. Bitte in der Vorschau "
                                   "prüfen und dort übernehmen.")
                if p.neu != d:
                    portal.speichern(self.app, self.e.db, p.neu)
            if kennung:
                self.e.ad_frei_setzen(url)
                w = self.e.ad_werte()
            if any(z["art"] != "da" for z in prov) and w["prov_frei"] != w["prov_gruppe"]:
                hinweise += ["Automatisch einrichten wartet: Bitte die Vorschau ansehen und übernehmen."]
            elif not kennung and (n := sum(z["art"] in ("neu", "app") for z in prov)) > adprov.MASSE:
                hinweise += [f"Automatisch einrichten angehalten: {n} Benutzer auf einmal. Bitte in der Vorschau prüfen und dort übernehmen."]
            elif prov and w["prov_frei"] == w["prov_gruppe"]:
                zahlen, mehr = self.prov.ausfuehren(prov, p.neu["users"], w)
                p.zahlen |= {**zahlen, "ohne_anschluss": _ohne_anschluss(portal.laden(self.e.db)["users"])}
                hinweise += mehr
            stand = {"ts": int(time.time()), "ok": True, "fehler": "", "zahlen": p.zahlen, "hinweise": (hinweise + p.hinweise)[:200]}
            self.e.db.put(DOK_STAND, stand)
            print("AD-Abgleich: " + ", ".join(f"{v} {k}" for k, v in p.zahlen.items()), flush=True)
            return {"stand": stand}
        except Exception as f:
            text = str(f) if isinstance(f, AnmeldungFehler) else f"Unerwarteter Fehler ({type(f).__name__})."
            if not (kennung and isinstance(f, Veraltet)):
                self.e.db.put(DOK_STAND, {**self.e.db.get(DOK_STAND, {}), "ts": int(time.time()), "ok": False, "fehler": text})
                print(f"AD-Abgleich nicht ausgeführt: {text}", flush=True)
            raise
        finally:
            self.lauf.release()
