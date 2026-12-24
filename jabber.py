"""Cisco Jabber für Windows und macOS an der Anlage ohne CME: Anmeldung über UDS (User Data Services des CUCM).

Weg: Jabber -> Dienst „cisco“ (HTTPS 8443, cisco_dienst.py) -> telrise /ipphone/uds/… (telefondienst.py). Jabber fragt dort,
ob es den Benutzer gibt (clusterUser), prüft Benutzername und Kennwort und bekommt seine Geräteliste. Danach holt es wie ein
Cisco-Telefon <CSF…>.cnf.xml und jabber-config.xml über HTTP 6970 und meldet sich per SIP bei Kamailio an.

Benutzername ist die E-Mail-Adresse des Benutzers, dem die Nummer des Geräts gehört (Tab Benutzer), oder der Name des Geräts,
Kennwort immer das des Geräts. Hat ein Benutzer mehrere Jabber, entscheidet das Kennwort, welches Gerät gemeint ist.
Antworten wie die der CME (Version 10.5.1: ohne OAuth und SSO). Noch nicht dabei: Verzeichnis, Voicemail, Chat und Präsenz.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import threading
import time
from urllib.parse import quote
from xml.sax.saxutils import escape, quoteattr

from flask import Response, request

from praesenz import normal

VERSION = "10.5.1"
MODELL = "Cisco Unified Client Services Framework"      # daran erkennt Jabber sein Gerät
ORDNER = ".uds"               # im Volume „cisco“ (Namen mit Punkt liefert der Dienst nie aus): cert.pem, key.pem
FEHLER_MAX, FEHLER_S = 20, 300        # verschiedene falsche Zugangsdaten je Adresse und Zeitraum
_HOST = re.compile(r"^[A-Za-z0-9.-]{1,253}$")


def geraetename(name: str, belegt=()) -> str:
    """CSF und höchstens 12 Zeichen aus dem Namen des Geräts, eindeutig unter `belegt`"""
    kern = re.sub(r"[^A-Z0-9]", "", name.upper())
    kern = kern.removeprefix("CSF") or kern
    aus, n = "CSF" + kern[:12], 2
    while aus in belegt:
        aus = "CSF" + kern[:12 - len(str(n))] + str(n)
        n += 1
    return aus


def benutzer(db, nummer: str) -> list[str]:
    """E-Mail-Adressen der Benutzer (nicht gesperrt), denen die Nummer gehört: Benutzername in Jabber"""
    return sorted(k for k, u in db.get("telrise-users", {}).get("users", {}).items()
                  if "@" in k and not u.get("gesperrt") and normal(nummer) in {normal(n) for n in u.get("numbers", [])})


def dateien() -> dict[str, str]:
    """Gemeinsame Dateien aller Jabber: Einstellungen und (leeres) Dienstprofil, ohne das Jabber die Anmeldung abbricht"""
    kopf = '<?xml version="1.0" encoding="utf-8"?>\n'
    return {"jabber-config.xml": kopf + '<config version="1.0">\n<Policies>\n<Telephony_Enabled>true</Telephony_Enabled>\n'
            "<Video_Enabled>true</Video_Enabled>\n<Voicemail_Enabled>false</Voicemail_Enabled>\n"
            "<Meetings_Enabled>false</Meetings_Enabled>\n<TelemetryEnabled>false</TelemetryEnabled>\n</Policies>\n</config>\n",
            "SPDefault.cnf.xml": kopf + "<serviceProfile>\n<enterpriseConfig>\n</enterpriseConfig>\n</serviceProfile>\n"}


def zertifikat(datadir, tls: dict | None) -> tuple[str, str] | None:
    """(Zertifikat, Schlüssel) für 8443: das der Anlage (Let's Encrypt), sonst das selbst signierte der Telefone"""
    try:
        return (datadir / "tls" / "cert.pem").read_text(), (datadir / "tls" / "key.pem").read_text()
    except OSError:
        return (tls["cert"], tls["key"]) if tls else None


def ablegen(ordner, paar: tuple[str, str] | None) -> None:
    """Zertifikat für den Dienst „cisco“ ablegen; ohne Jabber (None) entfernen, dann lauscht er nicht mehr auf 8443"""
    ziel = ordner / ORDNER
    if paar is None:
        for n in ("cert.pem", "key.pem"):
            (ziel / n).unlink(missing_ok=True)
        return
    ziel.mkdir(mode=0o700, exist_ok=True)
    for name, text in (("key.pem", paar[1]), ("cert.pem", paar[0])):
        p = ziel / name
        if p.is_file() and p.read_text() == text:
            continue
        tmp = ziel / f".{name}.tmp"
        tmp.unlink(missing_ok=True)
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
            f.write(text)
        os.replace(tmp, p)


def register(app, an) -> None:
    fehler: dict[str, dict[str, float]] = {}
    sperre = threading.Lock()

    def finden(wer: str) -> list[tuple[str, dict]]:
        """Jabber-Geräte zu einem Benutzernamen: E-Mail-Adresse (auch nur der Teil vor dem @, Jabber lässt die Domain
        manchmal weg) oder Name des Geräts"""
        wer = str(wer or "").strip().lower()
        kurz, aus = wer.split("@")[0], []
        if not kurz:
            return aus
        for name, g in app.config["PHONEAPP_MOBILE"]["mobiles"]().items():
            c = g.get("cisco") or {}
            if c.get("modell") == "jabber" and (kurz in (name.lower(), c["mac"].lower()) or any(
                    wer in (a.lower(), a.lower().split("@")[0]) for a in benutzer(an.db, g["number"]))):
                aus.append((name, g))
        return aus

    def pruefen(wer: str) -> tuple[str, dict] | None:
        """Gerät aus dem Pfad, wenn die mitgeschickten Zugangsdaten dazu passen"""
        a, ip, jetzt = request.authorization, request.remote_addr or "", time.monotonic()
        if a is None or a.type != "basic" or not a.password:
            return None
        # dasselbe falsche Kennwort zählt nur einmal: Jabber wiederholt es von selbst alle paar Minuten
        merk = hashlib.sha256(f"{a.username}\0{a.password}".encode()).hexdigest()
        with sperre:
            liste = {k: t for k, t in fehler.get(ip, {}).items() if jetzt - t < FEHLER_S}
            fehler[ip] = liste
            if not liste:
                fehler.pop(ip)
            if len(liste) >= FEHLER_MAX:
                return None
        erlaubt = {n for n, _ in finden(wer)}
        for name, g in finden(a.username):
            if name in erlaubt and hmac.compare_digest(a.password.encode(), g["password"].encode()):
                return name, g
        with sperre:
            neu = merk not in fehler.setdefault(ip, {})
            fehler[ip][merk] = jetzt
        if neu:
            print(f"Jabber: Anmeldung von {ip} abgelehnt", flush=True)
        return None

    def xml(text: str) -> Response:
        r = Response('<?xml version="1.0" encoding="UTF-8"?>' + text, content_type="text/xml; charset=UTF-8")
        r.headers["Cache-Control"] = "no-store"
        return r

    def nein() -> Response:
        return Response("Unauthorized", 401, {"WWW-Authenticate": 'Basic realm="Cisco Web Services Realm"'}, content_type="text/plain")

    def host() -> str:
        h = (request.host or "").split(":")[0]
        return h if _HOST.match(h) else os.environ.get("VM_HOST_IP", "").strip()

    def basis() -> str:
        return f"https://{host()}:8443/cucm-uds"

    @app.get("/ipphone/uds/<path:weg>")
    def jabber_uds(weg):
        if request.environ.get("cme.phone") != "1" or not getattr(an, "geheim", None):
            return Response("Not found", 404, content_type="text/plain")
        teile = [t for t in weg.split("/") if t]
        if teile == ["version"]:
            return xml(f"<versionInformation uri={quoteattr(basis() + '/version')} version=\"{VERSION}\">"
                       f"<version>{VERSION}</version></versionInformation>")
        if teile == ["servers"]:
            return xml(f"<servers><server>{escape(host())}</server></servers>")
        if teile == ["clusterUser"]:
            wer = (request.args.get("username") or request.args.get("email") or request.args.get("upn") or "").strip()
            if not finden(wer):
                return xml('<clusterUser><result found="false" /></clusterUser>')
            return xml(f"<clusterUser><result version=\"{VERSION}\" uri={quoteattr(basis() + '/user/' + quote(wer, safe='@'))} found=\"true\" />"
                       f"<homeCluster serversUri={quoteattr(basis() + '/servers')}>{escape(host())}</homeCluster></clusterUser>")
        if len(teile) in (2, 3) and teile[0] == "user":
            g = pruefen(teile[1])
            if g is None:
                return nein()
            name, d = g
            nr, geraet = str(d["number"]), d["cisco"]["mac"]
            anzeige = next((str(n["name"]) for n in an.numbers() if str(n["number"]) == nr), "") or name
            wer = teile[1]                 # wie angefragt: Jabber benutzt die Kennung aus der Antwort weiter
            uri = f"{basis()}/user/{quote(wer, safe='@')}"
            if len(teile) == 2:
                profil = f"http://{host()}:6970/SPDefault.cnf.xml"
                return xml(f"<user uri={quoteattr(uri)} version=\"{VERSION}\"><id>{escape(wer)}</id><userName>{escape(wer)}</userName>"
                           f"<firstName></firstName><lastName>{escape(anzeige)}</lastName><displayName>{escape(anzeige)}</displayName>"
                           f"<phoneNumber>{escape(nr)}</phoneNumber>"
                           f"<serviceProfile uri={quoteattr(profil)}><uri>{escape(profil)}</uri></serviceProfile>"
                           f"<devices uri={quoteattr(uri + '/devices')} /></user>")
            if teile[2] == "devices":
                return xml(f"<devices uri={quoteattr(uri + '/devices')} version=\"{VERSION}\" start=\"0\" requestedCount=\"100\" "
                           f"returnedCount=\"1\" totalCount=\"1\"><device uri={quoteattr(uri + '/device/' + geraet)} version=\"{VERSION}\">"
                           f"<id>{geraet}</id><name>{geraet}</name><type>Phone</type><model>{MODELL}</model>"
                           f"<description>{escape(anzeige)}</description>"
                           f"<provision><uri>{escape(f'http://{host()}:6970/{geraet}.cnf.xml')}</uri></provision></device></devices>")
            if teile[2] == "remoteDestinations":
                return xml("<remoteDestinations></remoteDestinations>")
        return Response("Not found", 404, content_type="text/plain")
