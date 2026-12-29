"""
ad_anmeldung.py - Anmeldung an der Weboberfläche mit dem AD-Kennwort, Administratoren aus AD-Gruppen (nur ohne CME)

Einstellungen im Dokument „anmeldung-ad“ (anmelden, admin_gruppen; anmeldung.py). Wer Administrator ist, steht als
objectGUID im Dokument „anmeldung-ad-admins“: stündlich, beim Speichern und beim Abgleich neu gelesen, bei jeder Anmeldung
für diesen Benutzer. Antwortet das AD nicht, bleibt der letzte Stand. Sind Gruppen eingetragen, entscheiden sie auch bei Pocket ID.
Die Sitzung trägt nur die objectGUID; E-Mail-Adresse und Rolle ergeben sich bei jeder Anfrage neu (aufloesen).
Fehlversuche zählen je Konto gemeinsam mit Cisco Jabber (jabber.py), sonst sperrte das AD das Konto.
"""

from __future__ import annotations

import hmac
import os
import re
import threading
import time

import adsync
import portal
from anmeldung import AnmeldungFehler, ad_vollstaendig

DOK_ADMINS = "anmeldung-ad-admins"      # {"ts", "guids": [...], "fehler"}
FEHLER_MAX, FEHLER_S = 3, 1800          # verschiedene falsche Kennwörter je Konto, danach fragt telrise das AD nicht mehr
FRIST = 8
FALSCH: dict[str, dict[bytes, float]] = {}      # objectGUID -> Prüfwert -> wann
SPERRE = threading.Lock()                       # eine Kennwortfrage an das AD zur Zeit
_GEHEIM = os.urandom(32)                        # Kennwörter merkt sich telrise nur als Prüfwert mit diesem Schlüssel
_ADMINS = threading.Lock()


class Gesperrt(AnmeldungFehler):
    status = 403


class ZuViele(AnmeldungFehler):
    status = 429


def pruefwert(guid: str, kennwort: str) -> bytes:
    return hmac.digest(_GEHEIM, f"{guid}\0{kennwort}".encode("utf-8", "replace"), "sha256")


def falsche(guid: str) -> dict[bytes, float]:
    """Falsche Kennwörter dieses Kontos aus der letzten halben Stunde (unter SPERRE)"""
    jetzt = time.monotonic()
    FALSCH[guid] = {k: t for k, t in FALSCH.get(guid, {}).items() if jetzt - t < FEHLER_S}
    return FALSCH[guid]


def _mit_ad(w: dict, tun, frist: float = FRIST):
    """tun(verbindung, ende) mit dem Lesekonto, Netzfehler als AdFehler"""
    from ldap3.core.exceptions import LDAPException
    ad_vollstaendig(w)
    ende = time.monotonic() + frist
    try:
        c = adsync.verbinden(w, ende)
        try:
            return tun(c, ende)
        finally:
            c.unbind()
    except (LDAPException, OSError) as e:
        raise adsync.AdFehler(f"Die Verbindung zum AD ist abgebrochen ({type(e).__name__}).") from None


def name_filter(name: str) -> str:
    from ldap3.utils.conv import escape_filter_chars
    n = escape_filter_chars(name)
    felder = f"(userPrincipalName={n})(mail={n})" if "@" in name else f"(sAMAccountName={n})"
    return f"(&(objectCategory=person)(objectClass=user)(|{felder}))"


def finden(w: dict, name: str) -> dict | None:
    """{"guid", "konto", "rid"} des nicht deaktivierten Kontos in der ganzen Domäne, wenn der Name genau eines meint.
    Erlaubt: Anmeldename, DOMÄNE\\Anmeldename, name@domäne, E-Mail-Adresse"""
    name = name.strip().rpartition("\\")[2]
    if not name or len(name) > 200:
        return None
    treffer = _mit_ad(w, lambda c, ende: adsync._suchen(
        c, adsync.domaene(w["basis"]), name_filter(name), ["objectGUID", "sAMAccountName", "userAccountControl", "objectSid"],
        ende))
    if len(treffer) != 1:
        return None
    guid, uac = adsync._wert(treffer[0], "objectGUID").hex(), adsync._str(treffer[0], "userAccountControl")
    if not guid or (uac.isdigit() and int(uac) & adsync.DEAKTIVIERT):
        return None
    return {"guid": guid, "konto": adsync._str(treffer[0], "sAMAccountName") or name,
            "rid": int.from_bytes(adsync._wert(treffer[0], "objectSid")[-4:], "little")}


def admins_lesen(w: dict, feld: str = "admin_gruppen") -> set[str]:
    """objectGUID aller nicht deaktivierten Mitglieder der Admin-Gruppen (feld „verwalter_gruppen“: der Verwalter-Gruppen),
    auch über verschachtelte Gruppen"""
    basis = adsync.domaene(w["basis"])

    def tun(c, ende):
        aus = set()
        for g in w[feld]:
            dn = g
            if "=" not in g:
                t = adsync._suchen(c, basis, adsync.gruppe_filter(g), ["cn"], ende)
                if len(t) != 1:
                    raise adsync.AdFehler(f"Die Gruppe „{g}“ gibt es in der Domäne {'mehrfach' if t else 'nicht'}.")
                dn = t[0]["dn"]
            for x in adsync._suchen(c, basis, adsync.person_filter(dn), ["objectGUID", "userAccountControl"], ende):
                uac = adsync._str(x, "userAccountControl")
                if not (uac.isdigit() and int(uac) & adsync.DEAKTIVIERT):
                    aus.add(adsync._wert(x, "objectGUID").hex())
        return aus - {""}
    return _mit_ad(w, tun, adsync.FRIST) if w[feld] else set()


def gruppen_lesen(w: dict) -> list[dict]:
    """Gruppen der Domäne für die Auswahl: {"dn", "name", "ort"}"""
    def tun(c, ende):
        aus = []
        for x in adsync._suchen(c, adsync.domaene(w["basis"]), "(objectClass=group)", ["cn", "objectSid"], ende):
            # Domänen-Benutzer, -Gäste, -Computer, -Controller: primäre Gruppen, ihre Mitglieder stehen nicht in memberOf
            if int.from_bytes(adsync._wert(x, "objectSid")[-4:], "little") not in (513, 514, 515, 516):
                ort = [t.partition("=")[2] for t in re.split(r"(?<!\\),", x["dn"])[1:] if not t.upper().startswith("DC=")]
                aus.append({"dn": x["dn"], "name": adsync._str(x, "cn") or x["dn"], "ort": " / ".join(reversed(ort))})
        return sorted(aus, key=lambda g: (g["name"].lower(), g["dn"]))
    return _mit_ad(w, tun, adsync.FRIST)


class AdAnmeldung:
    def __init__(self, einstellungen):
        self.e = einstellungen
        self.versuch = 0.0

    def an(self) -> bool:
        a = self.e.ad()
        return a["an"] and a["anmelden"]

    def entscheidet(self) -> bool:
        """Bestimmen AD-Gruppen, wer Administrator ist?"""
        a = self.e.ad()
        return a["an"] and bool(a["admin_gruppen"])

    def liest(self) -> bool:
        """Gibt es Gruppen für Administratoren oder Verwalter, deren Mitglieder zu lesen sind?"""
        a = self.e.ad()
        return a["an"] and bool(a["admin_gruppen"] or a["verwalter_gruppen"])

    def ist_admin(self, guid: str) -> bool:
        return bool(guid) and self.entscheidet() and guid in (self.e.db.get(DOK_ADMINS, {}).get("guids") or [])

    def ist_verwalter(self, guid: str) -> bool:
        a = self.e.ad()
        return bool(guid) and a["an"] and bool(a["verwalter_gruppen"]) \
            and guid in (self.e.db.get(DOK_ADMINS, {}).get("verwalter") or [])

    def admins_holen(self) -> str:
        """Liste der Administratoren neu lesen; Fehlertext oder "". Bei einem Fehler gilt die alte weiter."""
        self.versuch = time.monotonic()
        with _ADMINS:
            alt = self.e.db.get(DOK_ADMINS, {})
            try:
                w = self.e.ad_werte()
                neu = {"ts": int(time.time()), "guids": sorted(admins_lesen(w)) if w["an"] else [],
                       "verwalter": sorted(admins_lesen(w, "verwalter_gruppen")) if w["an"] else [], "fehler": ""}
            except AnmeldungFehler as f:
                neu = {**alt, "fehler": str(f)}
            if neu != alt:
                self.e.db.put(DOK_ADMINS, neu)
            return neu["fehler"]

    def takt(self, abstand: float) -> None:
        """Minütlich gerufen: stündlich neu lesen, nach einem Fehler alle 5 min"""
        if self.liest() and time.time() - self.e.db.get(DOK_ADMINS, {}).get("ts", 0) >= abstand \
                and time.monotonic() - self.versuch >= 300 and (f := self.admins_holen()):
            print(f"AD-Administratoren nicht gelesen: {f}", flush=True)

    def _eintrag(self, guid: str) -> str:
        """E-Mail-Adresse (Schlüssel in telrise-users) des abgeglichenen, nicht gesperrten Benutzers"""
        return next((k for k, u in self.e.db.get("telrise-users", {}).get("users", {}).items()
                     if (u.get("ad") or {}).get("guid") == guid and not u.get("gesperrt")), "")

    def aufloesen(self, u: dict) -> dict | None:
        """Benutzer der Sitzung mit heutiger E-Mail-Adresse und Rolle; None = gilt nicht mehr"""
        if not self.an():
            return None
        guid = u["ad"]
        mail, admin, verwalter = self._eintrag(guid), self.ist_admin(guid), self.ist_verwalter(guid)
        if not mail and not admin and not verwalter:
            return None
        return {**u, "email": mail, "admin": admin, "verwalter": verwalter}

    def rolle(self, mail: str) -> bool:
        """Administrator laut AD-Gruppen für einen über Pocket ID Angemeldeten"""
        k = self.e.db.get("telrise-users", {}).get("users", {}).get(mail.lower()) or {}
        return not k.get("gesperrt") and self.ist_admin((k.get("ad") or {}).get("guid", ""))

    def verwalter_rolle(self, mail: str) -> bool:
        """Verwalter laut AD-Gruppen für einen über Pocket ID Angemeldeten"""
        k = self.e.db.get("telrise-users", {}).get("users", {}).get(mail.lower()) or {}
        return not k.get("gesperrt") and self.ist_verwalter((k.get("ad") or {}).get("guid", ""))

    def anmelden(self, name: str, kennwort: str) -> dict | None:
        """Benutzer für die Sitzung oder None (Name oder Kennwort falsch). AnmeldungFehler: Grund für den Benutzer"""
        if not kennwort or len(kennwort) > 500:
            return None
        w = self.e.ad_werte()
        k = finden(w, name)
        if not k:
            return None
        guid = k["guid"]
        wert = pruefwert(guid, kennwort)
        if not SPERRE.acquire(timeout=10):
            raise adsync.AdFehler("Das AD antwortet nicht rechtzeitig.")
        try:
            falsch = falsche(guid)
            if len(falsch) >= FEHLER_MAX:
                raise ZuViele("Zu viele falsche Kennwörter. Bitte in 30 Minuten noch einmal versuchen.")
            if wert in falsch:
                return None
            if not adsync.kennwort_pruefen({**w, "basis": adsync.domaene(w["basis"])}, guid, kennwort):
                falsch[wert] = time.monotonic()
                return None
            falsch.clear()
        finally:
            SPERRE.release()
        return self.sitzung(k)

    def sitzung(self, k: dict) -> dict:
        """Benutzer für die Sitzung zu einem geprüften Konto aus finden() (Kennwort oder windows_anmeldung.py)"""
        # Erst jetzt, sonst verriete die Meldung ohne Kennwort, wen es gibt. Fehler: der letzte Stand der Administratoren gilt
        if self.liest():
            try:
                self.admins_holen()
            except Exception as f:  # noqa: BLE001 – Server in Bereitschaft schreibt nicht, er bekommt die Liste vom aktiven
                print(f"AD-Administratoren nicht gespeichert: {type(f).__name__}", flush=True)
        u = self.aufloesen({"name": k["konto"], "email": "", "provider": "Active Directory", "ts": int(time.time()), "ad": k["guid"]})
        if u is None:
            raise Gesperrt("Dieses Konto ist in der Anlage nicht freigeschaltet.")
        if u["email"]:
            u["name"] = portal.laden(self.e.db)["users"][u["email"]].get("name") or u["name"]
        return u


def gruppen(v, was: str = "Admin-Gruppen") -> list[str]:
    """Admin- bzw. Verwalter-Gruppen, eine je Zeile (ein DN enthält Kommas)"""
    zeilen = v if isinstance(v, list) else str(v or "").splitlines()
    aus = list(dict.fromkeys(z.strip() for z in zeilen if isinstance(z, str) and z.strip()))
    if len(aus) > 20 or any(len(z) > 300 or re.search(r"[\x00-\x1f\x7f]", z) for z in aus):
        raise AnmeldungFehler(f"{was}: höchstens 20, eine je Zeile, je höchstens 300 Zeichen.")
    return aus
