"""Cisco Jabber für Windows und macOS an der Anlage ohne CME: Anmeldung über UDS (User Data Services des CUCM).

Weg: Jabber -> Dienst „cisco“ (HTTPS 8443, cisco_dienst.py) -> telrise /ipphone/uds/… (telefondienst.py). Jabber fragt dort,
ob es den Benutzer gibt (clusterUser), prüft Benutzername und Kennwort und bekommt seine Geräteliste. Danach holt es wie ein
Cisco-Telefon <CSF…>.cnf.xml und jabber-config.xml über HTTP 6970 und meldet sich per SIP bei Kamailio an.

Benutzername ist die E-Mail-Adresse des Benutzers, dem die Nummer des Geräts gehört (Tab Benutzer), oder der Name des Geräts,
Kennwort das des Benutzers im AD (nur Benutzer aus dem Abgleich) oder das des Geräts. Hat ein Benutzer mehrere Jabber,
entscheidet das Kennwort des Geräts, welches gemeint ist; mit dem AD-Kennwort bekommt Jabber alle zur Auswahl. Was in Jabber
eingetippt wird, schickt es auch an Kamailio: Telefonieren geht so nur mit dem Kennwort des Geräts. Die Anmeldeseite
(jabber_sso.py) gibt Jabber stattdessen dieses Kennwort als Token, dann kommt es hier als „Bearer“ an.
Antworten wie die der CME (Version 10.5.1).

Verzeichnis (/cucm-uds/users?name=…, Sammelabfrage POST /cucm-uds/private/users): die nicht gesperrten Benutzer mit Nummer aus dem Tab Benutzer, mit den Angaben, die der
Abgleich mit dem AD mitbringt (adsync.VERZEICHNIS). Nur mit den Zugangsdaten eines Jabber-Geräts.
Voicemail: jabber_voicemail.py. Chat und Anwesenheit: jabber_chat.py.
"""
from __future__ import annotations

import hmac
import os
import re
import threading
import time
from urllib.parse import quote
from xml.etree import ElementTree
from xml.sax.saxutils import escape, quoteattr

from flask import Response, request
from flask import g as kontext

from praesenz import normal

VERSION = "10.5.1"
MODELL = "Cisco Unified Client Services Framework"      # daran erkennt Jabber sein Gerät
ORDNER = ".uds"               # im Volume „cisco“ (Namen mit Punkt liefert der Dienst nie aus): cert.pem, key.pem
AD_FEHLER_MAX = 3  # wie ad_anmeldung.FEHLER_MAX: verschiedene falsche AD-Kennwörter je Benutzer, danach fragt telrise das AD nicht mehr
AD_GUT_S, AD_NOTFALL_S = 600, 43200   # so lange gilt ein richtiges ohne neue Frage; so lange, wenn das AD nicht antwortet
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


def verzeichnis(db) -> list[dict]:
    """Einträge für die Suche in Jabber, nach Namen sortiert"""
    aus = []
    for mail, u in db.get("telrise-users", {}).get("users", {}).items():
        ad, nums = u.get("ad") or {}, u.get("numbers", [])
        name, nr = u.get("name") or "", (nums[0] if nums else ad.get("nummer", ""))
        if u.get("gesperrt") or not name or not nr:
            continue
        vor, _, nach = name.rpartition(" ")
        voll = ad.get("vorname") or ad.get("nachname")
        aus.append({"id": mail, "userName": mail.split("@")[0], "firstName": ad.get("vorname", "") if voll else vor,
                    "lastName": ad.get("nachname", "") if voll else nach, "displayName": name, "phoneNumber": nr,
                    "mobileNumber": ad.get("mobil", ""), "department": ad.get("abteilung", ""), "title": ad.get("position", ""),
                    "email": mail if "@" in mail else "", "directoryUri": mail if "@" in mail else "",
                    "_nummern": {normal(n) for n in [*nums, ad.get("nummer"), ad.get("mobil")] if n}})
    return sorted(aus, key=lambda e: e["displayName"].lower())


def suchen(eintraege: list[dict], args) -> list[dict]:
    """Treffer zu den Angaben von Jabber: name (jedes Wort am Anfang eines Namensteils), first, last, username, number, email …"""
    def worte(e):
        return re.split(r"[\s,.\-]+", f"{e['displayName']} {e['firstName']} {e['lastName']} {e['userName']}".lower())
    def passt(e, k, w):
        if k == "name":
            return all(any(t.startswith(x) for t in worte(e)) for x in re.split(r"[\s,]+", w) if x)
        if k in ("first", "last"):
            return e[k + "Name"].lower().startswith(w)
        if k == "username":
            return w in (e["userName"].lower(), e["id"].lower())
        if k in ("number", "phone", "phonenumber"):
            return normal(w) in e["_nummern"]
        return w == e["id"].lower()              # email, directoryUri
    fragen = [(k.lower(), v.strip().lower()) for k, v in args.items()
              if k.lower() in ("name", "first", "last", "username", "number", "phone", "phonenumber", "email", "directoryuri") and v.strip()]
    return [e for e in eintraege if all(passt(e, k, w) for k, w in fragen)] if fragen else []


def fremder(app, nr: str, args) -> list[dict]:
    """Suche nach einer vollständigen Adresse draußen: ein Treffer, wenn die Nummer dorthin schreiben darf (Tab XMPP,
    Domain-Regel). Ohne Treffer bietet Jabber für Windows zu einer eingetippten Adresse keinen Chat an."""
    import chat
    wert, x = (args.get("name") or "").strip().lower(), app.config.get("XMPP")
    if not re.fullmatch(r"[^@\s<>\"/]{1,64}@[a-z0-9-]+(\.[a-z0-9-]+)*\.[a-z][a-z0-9-]+", wert) or not x or not x.an():
        return []
    try:
        adr = x.ausgehend(normal(nr), wert)[0]
    except chat.ChatFehler:
        return []
    return [{"id": adr, "userName": adr, "firstName": "", "lastName": adr, "displayName": adr, "phoneNumber": "", "email": adr, "directoryUri": adr}]


def sammelabfrage(eintraege: list[dict], roh: bytes) -> list[dict] | None:
    """POST private/users: <users bulkSearch="userName|number|email|directoryUri|…">, je Wert ein Element. Leer = Jabber prüft
    nur Anmeldung und ob es die Abfrage gibt. None: nicht lesbar. Der gesuchte Wert steht in der Antwort so, wie Jabber ihn
    schrieb, sonst ordnet es sie nicht zu."""
    if b"<!" in roh:                             # keine DTD, keine Entitäten
        return None
    try:
        wurzel = ElementTree.fromstring(roh)
    except ElementTree.ParseError:
        return None
    art = (wurzel.get("bulkSearch") or "").lower()
    feld = {"username": "userName", "number": "phoneNumber", "email": "email", "directoryuri": "directoryUri", "msuri": "msUri"}.get(art)
    if feld is None:
        return None
    aus = []
    for el in list(wurzel)[:200]:
        wert = "".join(el.itertext()).strip()
        for e in suchen(eintraege, {"number" if art == "number" else "username" if art == "username" else "email": wert})[:1]:
            aus.append({**e, feld: wert})
    return aus


def dateien(voicemail: str = "", chat: str = "", kalender: bool = False) -> dict[str, str]:
    """Gemeinsame Dateien aller Jabber: Einstellungen und (leeres) Dienstprofil, ohne das Jabber die Anmeldung abbricht;
    voicemail = Name dieses Servers, leer = keine Voicemail in Jabber;
    chat = Name dieses Servers für Chat und Anwesenheit (jabber_chat.py), leer = Jabber nur als Telefon;
    kalender = Reiter Besprechungen mit den Terminen aus Outlook"""
    im = (f"<PresenceServerType>CUP</PresenceServerType>\n<PresenceServerAddress>{escape(chat)}</PresenceServerAddress>\n") if chat else ""
    kopf = '<?xml version="1.0" encoding="utf-8"?>\n'
    return {"jabber-config.xml": kopf + '<config version="1.0">\n<Policies>\n<Telephony_Enabled>true</Telephony_Enabled>\n'
            f"<Video_Enabled>true</Video_Enabled>\n<Voicemail_Enabled>{'true' if voicemail else 'false'}</Voicemail_Enabled>\n"
            f"<Meetings_Enabled>{'true' if kalender else 'false'}</Meetings_Enabled>\n<TelemetryEnabled>false</TelemetryEnabled>\n"
            # gibt es im Chat von Telrise nicht
            + ("<IM_Enabled>true</IM_Enabled>\n<File_Transfer_Enabled>false</File_Transfer_Enabled>\n<Screen_Capture_Enabled>false</Screen_Capture_Enabled>\n"
               "<Persistent_Chat_Enabled>false</Persistent_Chat_Enabled>\n" if chat else "") +
            # Anmeldeseite (jabber_sso.py) im Browser des Systems: Im Fenster von Jabber gehen auf dem Mac keine Passkeys
            "<UseExternalBrowserLogin>true</UseExternalBrowserLogin>\n</Policies>\n"
            # erst mit 0 (kein Kalender) und Meetings_Enabled=false lässt Jabber für Windows den Reiter Besprechungen weg; 1 = Outlook
            f"<Options>\n<CalendarIntegrationType>{int(kalender)}</CalendarIntegrationType>\n</Options>\n"
            # beide Namen: Jabber liest je nach Teil den einen oder den anderen. Zugangsdaten wie beim Telefon
            + (f"<Voicemail>\n<VVM_Mailstore_Server_0>{escape(voicemail)}</VVM_Mailstore_Server_0>\n<VoicemailPrimaryServer>{escape(voicemail)}"
               "</VoicemailPrimaryServer>\n<VoiceMailService_UseCredentialsFrom>phone</VoiceMailService_UseCredentialsFrom>\n</Voicemail>\n" if voicemail else "") +
            (f"<Presence>\n{im}</Presence>\n" if im else "") +
            # sonst sucht Jabber in einer Windows-Domäne selbst per LDAP
            "<Directory>\n<DirectoryServerType>UDS</DirectoryServerType>\n<MinimumCharacterQuery>2</MinimumCharacterQuery>\n</Directory>\n</config>\n",
            # nur daraus erfährt Jabber vor der Anmeldung, dass es einen Chat gibt (sonst reines Telefon). Unter
            # enterpriseConfig überliest es alles
            "SPDefault.cnf.xml": kopf + "<serviceProfile>\n<enterpriseConfig>\n</enterpriseConfig>\n"
            + (f"<IMandPresence>\n<Primary>\n<ProductType>Unified CM (IM and Presence)</ProductType>\n<Address>{escape(chat)}</Address>\n"
               "</Primary>\n</IMandPresence>\n" if chat else "") + "</serviceProfile>\n"}


def zertifikat(datadir, tls: dict | None) -> tuple[str, str] | None:
    """(Zertifikat, Schlüssel) für 8443: das der Anlage (Let's Encrypt), sonst das selbst signierte der Telefone"""
    try:
        return (datadir / "tls" / "cert.pem").read_text(), (datadir / "tls" / "key.pem").read_text()
    except OSError:
        return (tls["cert"], tls["key"]) if tls else None


def servername(zert: str, wunsch: str) -> str:
    """Name, unter dem Jabber diesen Server über HTTPS erreicht: der gewünschte, wenn das Zertifikat ihn enthält, sonst dessen erster"""
    from cryptography import x509
    try:
        namen = [n.lower() for n in x509.load_pem_x509_certificate(zert.encode()).extensions.get_extension_for_class(
            x509.SubjectAlternativeName).value.get_values_for_type(x509.DNSName) if not n.startswith("*")]
    except (ValueError, x509.ExtensionNotFound):
        namen = []
    return wunsch if wunsch.lower() in namen or not namen else namen[0]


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
    umgeleitet: dict[str, float] = {}            # Adresse -> seit wann zum aktiven Server geschickt
    sperre = threading.Lock()
    import ad_anmeldung                          # Fehlversuche zählen gemeinsam mit der Weboberfläche
    ad_sperre = ad_anmeldung.SPERRE              # eine Frage an das AD zur Zeit: Jabber schickt mehrere Anfragen zugleich
    ad_gut: dict[str, tuple[bytes, float]] = {}
    zuletzt: dict[str, str] = {}                 # Gerät -> Benutzername der letzten Anmeldung über die Anmeldeseite
    geheim = os.urandom(32)                      # Kennwörter merkt sich telrise nur als Prüfwert mit diesem Schlüssel

    def pruefwert(a: str, b: str) -> bytes:
        return hmac.digest(geheim, f"{a}\0{b}".encode(), "sha256")

    def ad_benutzer(wer: str) -> tuple[str, str] | None:
        """(E-Mail-Adresse, objectGUID) des Benutzers aus dem AD, wenn der Name genau einen meint"""
        wer = str(wer or "").strip().lower()
        t = [(k, u["ad"]["guid"]) for k, u in an.db.get("telrise-users", {}).get("users", {}).items()
             if wer in (k.lower(), k.lower().split("@")[0]) and not u.get("gesperrt") and (u.get("ad") or {}).get("guid")]
        return t[0] if len(t) == 1 else None

    def ad_stimmt(mail: str, guid: str, kennwort: str) -> bool:
        einst = app.config.get("ANMELDUNG")
        if einst is None or not einst.ad()["an"]:
            return False
        w = ad_anmeldung.pruefwert(guid, kennwort)
        if not ad_sperre.acquire(timeout=7):
            return False
        try:
            jetzt = time.monotonic()
            gut = ad_gut.get(mail)
            bekannt = gut is not None and hmac.compare_digest(gut[0], w)
            if bekannt and jetzt - gut[1] < AD_GUT_S:
                return True
            falsch = ad_anmeldung.falsche(guid)
            if w in falsch or len(falsch) >= AD_FEHLER_MAX:
                return False
            import adsync
            try:
                ok = adsync.kennwort_pruefen(einst.ad_werte(), guid, kennwort)
            except Exception as e:  # noqa: BLE001 – AD weg oder Einstellung unvollständig: das zuletzt richtige gilt weiter
                print(f"Jabber: AD-Kennwort nicht prüfbar ({e if isinstance(e, adsync.AdFehler) else type(e).__name__})", flush=True)
                return bekannt and jetzt - gut[1] < AD_NOTFALL_S
            if ok:
                ad_gut[mail] = (w, jetzt)
                falsch.clear()
            else:
                falsch[w] = jetzt
                if bekannt:
                    ad_gut.pop(mail)
                if len(falsch) >= AD_FEHLER_MAX:
                    print("Jabber: zu viele falsche AD-Kennwörter, 30 min keine Prüfung für diesen Benutzer", flush=True)
            return ok
        finally:
            ad_sperre.release()

    def alle() -> list[tuple[str, dict]]:
        return [(n, g) for n, g in app.config["PHONEAPP_MOBILE"]["mobiles"]().items() if (g.get("cisco") or {}).get("modell") == "jabber"]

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

    def pruefen(wer: str | None) -> tuple[str, dict] | None:
        """Gerät, zu dem die mitgeschickten Zugangsdaten passen; mit `wer` nur, wenn es das aus dem Pfad ist"""
        a = request.authorization
        if a is not None and a.type == "bearer" and a.token:
            t = passend(None, a.token, wer)
        elif a is not None and a.type == "basic" and a.password:
            t = passend(a.username or "", a.password, wer)
        else:
            return None
        if t and len(t) > 1:
            kontext.jabber_alle = t
        return t[0] if t else None

    def passend(benutzername: str | None, kennwort: str, wer: str | None = None, ip: str = "") -> list[tuple[str, dict]]:
        """Geräte, die zu diesen Zugangsdaten gehören; ohne Benutzername ist `kennwort` das Token der Anmeldeseite.
        ip nur außerhalb einer Webanfrage (Chat)"""
        ip, jetzt = ip or request.remote_addr or "", time.monotonic()
        # dasselbe falsche Kennwort zählt nur einmal: Jabber wiederholt es von selbst alle paar Minuten
        merk = pruefwert(benutzername or "", kennwort).hex()
        with sperre:
            liste = {k: t for k, t in fehler.get(ip, {}).items() if jetzt - t < FEHLER_S}
            fehler[ip] = liste
            if not liste:
                fehler.pop(ip)
            if len(liste) >= FEHLER_MAX:
                return []
        erlaubt = {n for n, _ in finden(wer)} if wer is not None else None
        for name, g in finden(benutzername) if benutzername is not None else alle():
            soll = g["password"] if benutzername is not None else jabber_sso.token(name, g["password"])
            if (erlaubt is None or name in erlaubt) and hmac.compare_digest(kennwort.encode(), soll.encode()):
                return [(name, g)]
        b = ad_benutzer(benutzername) if benutzername is not None and kennwort else None
        if b:
            # nur Geräte an einer Nummer dieses Benutzers
            seine = [(n, g) for n, g in finden(benutzername) if (erlaubt is None or n in erlaubt) and b[0] in benutzer(an.db, g["number"])]
            if seine and ad_stimmt(*b, kennwort):
                return seine
        with sperre:
            neu = merk not in fehler.setdefault(ip, {})
            fehler[ip][merk] = jetzt
        if neu:
            print(f"Jabber: Anmeldung von {ip} abgelehnt", flush=True)
        return []

    def anmelden(benutzername: str, kennwort: str) -> list[tuple[str, dict]]:
        t = passend(benutzername, kennwort) if benutzername and kennwort else []
        for name, _ in t:
            zuletzt[name] = benutzername.strip().lower()
        return t

    def geraete_von(mail: str) -> list[tuple[str, dict]]:
        """Jabber-Geräte an einer Nummer dieses Benutzers (nach Pocket ID)"""
        t = [(n, g) for n, g in alle() if mail in (b.lower() for b in benutzer(an.db, g["number"]))]
        for name, _ in t:
            zuletzt[name] = mail
        return t

    def name_von() -> str | None:
        """Benutzername zum Token: die E-Mail-Adresse, mit der sich jemand angemeldet hat, sonst die zur Nummer. Jabber
        vergleicht ihn mit seinem eigenen, deshalb nie den Gerätenamen, solange es eine Adresse gibt"""
        t = pruefen(None)
        if t is None:
            return None
        mails = [m.lower() for m in benutzer(an.db, t[1]["number"])]
        return zuletzt[t[0]] if zuletzt.get(t[0]) in mails else next(iter(mails), t[0])

    def xml(text: str) -> Response:
        r = Response('<?xml version="1.0" encoding="UTF-8"?>' + text, content_type="text/xml; charset=UTF-8")
        r.headers["Cache-Control"] = "no-store"
        return r

    def eintrag(e: dict) -> str:
        uri = f"{basis()}/user/{quote(e['userName'], safe='@')}"
        return f"<user uri={quoteattr(uri)}>" + "".join(
            f"<{k}>{escape(v)}</{k}>" for k, v in e.items() if not k.startswith("_")) + "</user>"

    def nein() -> Response:
        return Response("Unauthorized", 401, {"WWW-Authenticate": 'Basic realm="Cisco Web Services Realm"'}, content_type="text/plain")

    def host() -> str:
        h = (request.host or "").split(":")[0]
        return h if _HOST.match(h) else os.environ.get("VM_HOST_IP", "").strip()

    def zum_aktiven(ip: str) -> bool:
        """Server in Bereitschaft: die Serversuche von Jabber mit 503 ablehnen, damit es den nächsten SRV-Eintrag nimmt. Nur
        3 min je Adresse, dann einen Tag lang nicht (wie Kamailio route[ZURUECK]): Fehlt der andere im DNS, käme sonst
        niemand herein. Verzeichnis und Geräteliste antworten weiter, ein 503 dort hält Jabber für „ausgelastet“ und wartet."""
        red = app.config.get("REDUNDANZ")
        jetzt = time.time()
        with sperre:
            if red is None or not red.anderer_dient:
                umgeleitet.pop(ip, None)
                return False
            for k in [k for k, t in umgeleitet.items() if jetzt - t > 86400]:
                del umgeleitet[k]
            if ip not in umgeleitet:
                print(f"Jabber: {ip} zum aktiven Server geschickt (503)", flush=True)
            return jetzt - umgeleitet.setdefault(ip, jetzt) < 180

    def basis() -> str:
        return f"https://{host()}:8443/cucm-uds"

    import jabber_sso
    jabber_sso.register(app, an, host, anmelden, geraete_von, name_von)
    import jabber_voicemail
    jabber_voicemail.register(app, an, alle, pruefen, nein)
    import jabber_chat
    jabber_chat.register(app, an, alle, passend)

    @app.post("/ipphone/uds/private/users")
    def jabber_uds_sammel():
        if request.environ.get("cme.phone") != "1" or not getattr(an, "geheim", None):
            return Response("Not found", 404, content_type="text/plain")
        if pruefen(None) is None:
            return nein()
        if (request.content_length or 0) > 65536:
            return Response("Too large", 413, content_type="text/plain")
        teil = sammelabfrage(verzeichnis(an.db), request.get_data())
        if teil is None:
            return Response("Bad request", 400, content_type="text/plain")
        return xml(f"<users uri={quoteattr(basis() + '/private/users')} version=\"{VERSION}\" start=\"0\" requestedCount=\"{len(teil)}\" "
                   f"returnedCount=\"{len(teil)}\" totalCount=\"{len(teil)}\">" + "".join(map(eintrag, teil)) + "</users>")

    @app.get("/ipphone/uds/<path:weg>")
    def jabber_uds(weg):
        if request.environ.get("cme.phone") != "1" or not getattr(an, "geheim", None):
            return Response("Not found", 404, content_type="text/plain")
        teile = [t for t in weg.split("/") if t]
        if teile in (["version"], ["servers"], ["clusterUser"]) and zum_aktiven(request.remote_addr or ""):
            return Response("Service Unavailable", 503, content_type="text/plain")
        if teile == ["version"]:
            return xml(f"<versionInformation uri={quoteattr(basis() + '/version')} version=\"{VERSION}\">"
                       f"<version>{VERSION}</version>"
                       # ohne das sucht Jabber im Verzeichnis ohne Zugangsdaten und bekommt 401
                       "<capabilities><usersResourceAuthEnabled>true</usersResourceAuthEnabled></capabilities></versionInformation>")
        if teile == ["servers"]:
            return xml(f"<servers><server>{escape(host())}</server></servers>")
        if teile == ["clusterUser"]:
            wer = (request.args.get("username") or request.args.get("email") or request.args.get("upn") or "").strip()
            if not finden(wer):
                return xml('<clusterUser><result found="false" /></clusterUser>')
            return xml(f"<clusterUser><result version=\"{VERSION}\" uri={quoteattr(basis() + '/user/' + quote(wer, safe='@'))} found=\"true\" />"
                       f"<homeCluster serversUri={quoteattr(basis() + '/servers')}>{escape(host())}</homeCluster></clusterUser>")
        if teile == ["users"]:
            if (g := pruefen(None)) is None:
                return nein()
            ab, hoechstens = (max(0, int(w)) if (w := request.args.get(k, "")).isdigit() and len(w) < 7 else s
                              for k, s in (("start", 0), ("max", 64)))
            treffer = suchen(verzeichnis(an.db), request.args) or fremder(app, g[1]["number"], request.args)
            teil = treffer[ab:ab + min(hoechstens, 200)]
            return xml(f"<users uri={quoteattr(basis() + '/users')} version=\"{VERSION}\" start=\"{ab}\" requestedCount=\"{hoechstens}\" "
                       f"returnedCount=\"{len(teil)}\" totalCount=\"{len(treffer)}\">" + "".join(map(eintrag, teil)) + "</users>")
        if len(teile) == 2 and teile[0] == "user":
            g = pruefen(None)
            if g is None:
                return nein()
            if g[0] not in {n for n, _ in finden(teile[1])}:      # ein Kontakt, nicht der Benutzer selbst
                e = suchen(verzeichnis(an.db), {"username": teile[1]})
                return xml(eintrag(e[0])) if e else Response("Not found", 404, content_type="text/plain")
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
                return xml(f"<user uri={quoteattr(uri)} version=\"{VERSION}\"><id>{escape(wer)}</id><userName>{escape(wer.split('@')[0])}</userName>"
                           f"<firstName></firstName><lastName>{escape(anzeige)}</lastName><displayName>{escape(anzeige)}</displayName>"
                           f"<phoneNumber>{escape(nr)}</phoneNumber>"
                           f"<serviceProfile uri={quoteattr(profil)}><uri>{escape(profil)}</uri></serviceProfile>"
                           f"<devices uri={quoteattr(uri + '/devices')} /></user>")
            if teile[2] == "devices":
                mehrere = kontext.get("jabber_alle") or [g]
                liste = [(x["cisco"]["mac"], anzeige if len(mehrere) == 1 else f"{anzeige} ({n})") for n, x in mehrere]
                return xml(f"<devices uri={quoteattr(uri + '/devices')} version=\"{VERSION}\" start=\"0\" requestedCount=\"100\" "
                           f"returnedCount=\"{len(liste)}\" totalCount=\"{len(liste)}\">" + "".join(
                               f"<device uri={quoteattr(uri + '/device/' + m)} version=\"{VERSION}\">"
                               f"<id>{m}</id><name>{m}</name><type>Phone</type><model>{MODELL}</model>"
                               f"<description>{escape(text)}</description>"
                               f"<provision><uri>{escape(f'http://{host()}:6970/{m}.cnf.xml')}</uri></provision></device>"
                               for m, text in liste) + "</devices>")
            if teile[2] == "remoteDestinations":
                return xml("<remoteDestinations></remoteDestinations>")
        return Response("Not found", 404, content_type="text/plain")
