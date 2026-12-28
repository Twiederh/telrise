"""
windows_anmeldung.py - Anmeldung an der Weboberfläche mit der Windows-Sitzung (Kerberos/SPNEGO), nur ohne CME

Der Browser schickt an /auth/windows (auth.py) ein Ticket für HTTP/<Name der Weboberfläche>. Geprüft wird es mit der Keytab
eines Dienstkontos aus dem AD über libgssapi_krb5 (MIT Kerberos), das AD fragt telrise dafür nicht. Wer es ist, steht zweimal
darin: als Name und als RID im signierten PAC. telrise verlangt beides, denn der Name allein lässt sich über den UPN eines
anderen Kontos vortäuschen. Einstellungen im Dokument „anmeldung-windows“, die Keytab verschlüsselt.
"""

from __future__ import annotations

import base64
import binascii
import ctypes as C
import os
import re
import struct
import tempfile
import threading
import time

import adsync
from anmeldung import AnmeldungFehler

DOK = "anmeldung-windows"               # {"an", "automatisch", "keytab" (verschlüsselt), "eintraege"}
AES = {17: "AES-128", 18: "AES-256", 19: "AES-128-SHA2", 20: "AES-256-SHA2"}
KEYTAB_MAX = 20_000
LETZTER: dict = {}                      # letzter Fehlschlag {"ts", "text"}, für die Karte im Tab Anmeldung
_SCHREIBEN = threading.Lock()


class Abgelehnt(AnmeldungFehler):
    status = 403


# ---------------- Keytab ----------------

def keytab_lesen(roh: bytes) -> list[dict]:
    """Einträge [{"name", "kvno", "art"}] einer Keytab (Format 0x0502). Nur Dienste HTTP/… sind erlaubt: Ohne --principal
    schreibt samba-tool die Schlüssel der ganzen Domäne in die Datei, die gehören nicht hierher."""
    falsch = AnmeldungFehler("Keytab: Das ist keine gültige Keytab-Datei.")
    if len(roh) > KEYTAB_MAX or roh[:2] != b"\x05\x02":
        raise falsch
    aus, i = [], 2
    try:
        while i + 4 <= len(roh):
            n, = struct.unpack_from(">i", roh, i)
            i += 4
            if n == 0:
                break
            if n < 0:                   # gelöschter Eintrag
                i -= n
                continue
            e = roh[i:i + n]
            if len(e) != n:
                raise falsch
            i += n
            anzahl, = struct.unpack_from(">H", e)
            p, teile = 2, []
            for _ in range(anzahl + 1):
                laenge, = struct.unpack_from(">H", e, p)
                teile.append(e[p + 2:p + 2 + laenge].decode())
                p += 2 + laenge
            kvno, art, laenge = struct.unpack_from(">BHH", e, p + 8)
            p += 13 + laenge
            if p > n:
                raise falsch
            if n - p >= 4:
                kvno = struct.unpack_from(">I", e, p)[0] or kvno
            aus.append({"name": "/".join(teile[1:]) + "@" + teile[0], "kvno": kvno, "art": art})
    except (struct.error, UnicodeDecodeError):
        raise falsch from None
    if fremd := next((x["name"] for x in aus if not re.fullmatch(r"HTTP/[A-Za-z0-9.-]+@[A-Za-z0-9.-]+", x["name"])), None):
        raise AnmeldungFehler(f"Keytab: Sie enthält auch Schlüssel für {fremd[:100]}. Bitte nur HTTP/<Name der Weboberfläche> exportieren.")
    aus = [{**x, "art": AES[x["art"]]} for x in aus if x["art"] in AES]
    if not aus:
        raise AnmeldungFehler("Keytab: Es fehlt ein AES-Schlüssel für HTTP/<Name der Weboberfläche>. Bitte am Dienstkonto AES einschalten und die Keytab neu exportieren.")
    return aus


# ---------------- Ticket prüfen (GSSAPI) ----------------

class _Puffer(C.Structure):
    _fields_ = [("length", C.c_size_t), ("value", C.c_void_p)]


class _Paar(C.Structure):
    _fields_ = [("key", C.c_char_p), ("value", C.c_char_p)]


class _Ablage(C.Structure):
    _fields_ = [("count", C.c_uint32), ("elements", C.POINTER(_Paar))]


_LIB = None


def _lib():
    global _LIB
    if _LIB is None:
        g = C.CDLL("libgssapi_krb5.so.2")
        u32p, vp, vpp, bufp, intp = C.POINTER(C.c_uint32), C.c_void_p, C.POINTER(C.c_void_p), C.POINTER(_Puffer), C.POINTER(C.c_int)
        for name, arg in (
                ("gss_acquire_cred_from", [u32p, vp, C.c_uint32, vp, C.c_int, C.POINTER(_Ablage), vpp, vpp, u32p]),
                ("gss_accept_sec_context", [u32p, vpp, vp, bufp, vp, vpp, vpp, bufp, u32p, u32p, vpp]),
                ("gss_display_name", [u32p, vp, bufp, vpp]),
                ("gss_get_name_attribute", [u32p, vp, bufp, intp, intp, bufp, bufp, intp]),
                ("gss_display_status", [u32p, C.c_uint32, C.c_int, vp, u32p, bufp]),
                ("gss_release_buffer", [u32p, bufp]), ("gss_release_name", [u32p, vpp]),
                ("gss_release_cred", [u32p, vpp]), ("gss_delete_sec_context", [u32p, vpp, bufp])):
            f = getattr(g, name)
            f.argtypes, f.restype = arg, C.c_uint32
        _LIB = g
    return _LIB


def _ein(b: bytes) -> tuple[_Puffer, object]:
    halter = C.create_string_buffer(b, len(b))
    return _Puffer(len(b), C.cast(halter, C.c_void_p)), halter


def _aus(g, p: _Puffer) -> bytes:
    b = C.string_at(p.value, p.length) if p.value and p.length else b""
    g.gss_release_buffer(C.byref(C.c_uint32()), C.byref(p))
    return b


def _grund(g, major: int, minor: int) -> str:
    texte = []
    for wert, art in ((major, 1), (minor, 2)):
        p, weiter = _Puffer(), C.c_uint32()
        if wert and not g.gss_display_status(C.byref(C.c_uint32()), wert, art, None, C.byref(weiter), C.byref(p)) >> 16:
            texte.append(_aus(g, p).decode("utf-8", "replace"))
    return re.sub(r"\s+", " ", ": ".join(texte))[:300]


def rid_lesen(info: bytes) -> int:
    """RID des Benutzers aus KERB_VALIDATION_INFO (MS-PAC 2.5): 20 Byte Kopf, 6 Zeiten, 6 Texte, 2 Zähler, dann UserId"""
    if len(info) < 124 or info[:2] != b"\x01\x10":
        raise Abgelehnt("Das Ticket enthält keine Angaben des AD zum Benutzer.")
    return struct.unpack_from("<I", info, 120)[0]


def ticket_pruefen(token: bytes, keytab: bytes) -> tuple[str, int]:
    """(name@REALM, RID) aus einem gültigen Ticket, sonst Abgelehnt"""
    if b"NTLMSSP\x00" in token[:200]:
        raise Abgelehnt("Der Browser hat NTLM statt Kerberos geschickt: Der PC bekommt für diese Adresse kein Ticket.")
    try:
        g = _lib()
    except (OSError, AttributeError):
        raise AnmeldungFehler("Auf dem Server fehlt die Kerberos-Bibliothek.") from None
    minor, cred, ctx, wer = C.c_uint32(), C.c_void_p(), C.c_void_p(), C.c_void_p()
    antwort = _Puffer()
    with tempfile.NamedTemporaryFile(prefix="telrise-kt-", dir="/dev/shm" if os.path.isdir("/dev/shm") else None) as f:   # 0600
        f.write(keytab)
        f.flush()
        try:
            paar = _Paar(b"keytab", b"FILE:" + f.name.encode())
            m = g.gss_acquire_cred_from(C.byref(minor), None, 0xffffffff, None, 2, C.byref(_Ablage(1, C.pointer(paar))),
                                        C.byref(cred), None, None)
            if m >> 16:
                raise Abgelehnt(f"Keytab nicht nutzbar ({_grund(g, m, minor.value)})")
            ein, _halter = _ein(token)
            m = g.gss_accept_sec_context(C.byref(minor), C.byref(ctx), cred, C.byref(ein), None, C.byref(wer), None,
                                         C.byref(antwort), None, None, None)
            if m:                       # auch „weiter“ (1): Ein Ticket kommt immer in einem Schritt
                raise Abgelehnt(f"Ticket nicht angenommen ({_grund(g, m, minor.value)})")
            p = _Puffer()
            m = g.gss_display_name(C.byref(minor), wer, C.byref(p), None)
            if m >> 16:
                raise Abgelehnt("Das Ticket nennt keinen Benutzer.")
            name = _aus(g, p).decode("utf-8", "replace")
            feld, _halter2 = _ein(b"urn:mspac:logon-info")
            echt, ganz, mehr, wert, anzeige = C.c_int(), C.c_int(), C.c_int(-1), _Puffer(), _Puffer()
            m = g.gss_get_name_attribute(C.byref(minor), wer, C.byref(feld), C.byref(echt), C.byref(ganz), C.byref(wert),
                                         C.byref(anzeige), C.byref(mehr))
            info = _aus(g, wert)
            _aus(g, anzeige)
            if m >> 16 or not echt.value:       # echt = Signatur des PAC mit dem Schlüssel des Dienstkontos geprüft
                raise Abgelehnt("Das Ticket enthält keine geprüften Angaben des AD zum Benutzer.")
            return name, rid_lesen(info)
        finally:
            _aus(g, antwort)
            for tun, was in ((g.gss_release_name, wer), (g.gss_release_cred, cred)):
                if was:
                    tun(C.byref(minor), C.byref(was))
            if ctx:
                g.gss_delete_sec_context(C.byref(minor), C.byref(ctx), None)


# ---------------- Einstellungen und Anmeldung ----------------

def realm(basis: str) -> str:
    """Kerberos-Realm der Domäne aus der Suchbasis: DC=example,DC=com -> EXAMPLE.COM"""
    return ".".join(re.findall(r"DC=([^,\s]+)", adsync.domaene(basis), re.I)).upper()


class WindowsAnmeldung:
    def __init__(self, einstellungen, ad):
        self.e, self.ad = einstellungen, ad

    def _dok(self) -> dict:
        return self.e.db.get(DOK, {})

    def an(self) -> bool:
        d = self._dok()
        return bool(d.get("an") and d.get("keytab")) and self.ad.an()

    def automatisch(self) -> bool:
        return bool(self._dok().get("automatisch"))

    def anzeige(self) -> dict:
        d = self._dok()
        return {"an": bool(d.get("an")), "automatisch": bool(d.get("automatisch")), "keytab_gesetzt": bool(d.get("keytab")),
                "eintraege": d.get("eintraege") or [], "realm": realm(self.e.ad()["basis"]), "ad_an": self.ad.an(),
                "letzter": LETZTER or None}

    def schreiben(self, b: dict) -> None:
        roh = b.get("keytab")
        if roh:
            try:
                if not isinstance(roh, str) or len(roh) > KEYTAB_MAX * 2:
                    raise ValueError
                daten = base64.b64decode(roh, validate=True)
            except (ValueError, binascii.Error):
                raise AnmeldungFehler("Keytab: Das ist keine gültige Keytab-Datei.") from None
            eintraege = keytab_lesen(daten)
        with _SCHREIBEN:
            d = dict(self._dok())
            if roh:
                d["keytab"], d["eintraege"] = self.e._zu(base64.b64encode(daten).decode()), eintraege
            elif b.get("keytab_loeschen") is True:
                d.pop("keytab", None)
                d.pop("eintraege", None)
            d["an"], d["automatisch"] = b.get("an") is True, b.get("automatisch") is True
            if d["an"] and not d.get("keytab"):
                raise AnmeldungFehler("Zum Einschalten braucht es eine Keytab.")
            if d["an"] and not self.ad.an():
                raise AnmeldungFehler("Bitte zuerst die Anmeldung mit dem AD-Kennwort einschalten.")
            self.e.db.put(DOK, d)
        LETZTER.clear()

    def anmelden(self, token: str) -> dict:
        """Benutzer für die Sitzung; AnmeldungFehler: Grund"""
        try:
            roh = base64.b64decode(token, validate=True)
        except (ValueError, binascii.Error):
            raise Abgelehnt("Der Browser hat kein lesbares Ticket geschickt.") from None
        try:
            keytab = base64.b64decode(self.e._auf(DOK, "keytab"))
            if not keytab:
                raise AnmeldungFehler("Die Keytab ist nicht lesbar.")
            name, rid = ticket_pruefen(roh, keytab)
            w = self.e.ad_werte()
            konto, _, domaene = name.rpartition("@")
            if domaene.upper() != realm(w["basis"]) or not konto or re.search(r"[@/\\]", konto):
                raise Abgelehnt("Dieses Konto gehört nicht zur Domäne der Anlage.")
            import ad_anmeldung
            k = ad_anmeldung.finden(w, konto)
            if not k:
                raise Abgelehnt("Das Konto gibt es im AD nicht oder es ist deaktiviert.")
            if k["rid"] != rid:
                raise Abgelehnt("Name und Kennung im Ticket gehören nicht zum selben Konto.")
        except AnmeldungFehler as f:
            LETZTER.update(ts=int(time.time()), text=str(f))
            raise
        return {**self.ad.sitzung(k), "windows": True}


def dienstname() -> str:
    """Name, unter dem die Browser die Weboberfläche über HTTPS aufrufen"""
    from urllib.parse import urlsplit
    u = urlsplit(os.environ.get("TELRISE_PUBLIC_URL", "").strip())
    return ((u.hostname if u.scheme == "https" else "") or os.environ.get("SIP_GW_NAME", "").strip()).lower()


def register(app, win: WindowsAnmeldung) -> None:
    from flask import jsonify, request

    def antwort():
        a, name = win.anzeige(), dienstname()
        passt = any(x["name"].lower().startswith(f"http/{name}@") for x in a["eintraege"])
        return jsonify(ok=True, **a, name=name, name_fehlt=bool(name and a["keytab_gesetzt"] and not passt))

    @app.get("/api/anmeldung/windows")
    def anmeldung_windows_lesen():
        return antwort()

    @app.put("/api/anmeldung/windows")
    def anmeldung_windows_schreiben():
        d = request.get_json(silent=True)
        if not isinstance(d, dict):
            raise AnmeldungFehler("Ungültige Anfrage.")
        win.schreiben(d)
        return antwort()
