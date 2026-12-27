"""Outlook-Add-in „Telrise-Konferenz“ als Web-Add-in (nur ohne CME): neues Outlook, Outlook im Web, klassisches Outlook, Mac.

Outlook zeigt im Termin die Seite /client/v1/outlook/ (static/outlook/). Sie liegt unter /client/v1/, weil dieser Pfad schon über
Traefik und den Rand-Proxy von überall erreichbar ist. In Outlook kommt sie über die Manifest-Datei (/api/outlook/manifest.xml),
die sich jeder Benutzer auf seiner Seite herunterlädt.
Anmeldung: eigener Schlüssel je Benutzer (Dokument outlook, nur sha256). Er kann nur die freigegebenen Räume lesen und eine offene
Reservierung anlegen (reservierung.anlegen_offen), wie das Plugin im Apple-Kalender.
Traefik schickt X-Frame-Options: DENY; mit frame-ancestors gilt allein die CSP (CSP Level 2), deshalb genügt sie hier."""
from __future__ import annotations

import hashlib
import re
import secrets
import threading
import time
import uuid
from pathlib import Path
from xml.sax.saxutils import escape

from flask import Response, abort, jsonify, request, send_file

import acme
import reservierung

DOK = "outlook"
PFAD = "/client/v1/outlook/"
HOECHSTENS = 5              # Schlüssel je Benutzer (einer je Gerät bzw. Browser)
SEITE = Path(__file__).resolve().parent / "static" / "outlook"
DATEIEN = {"": "seite.html", "seite.js": "seite.js", **{f"symbol-{n}.png": f"symbol-{n}.png" for n in (16, 32, 64, 80, 128)}}
# Wo Outlook läuft (privat, Microsoft 365, neue Adresse); nur diese Seiten dürfen das Add-in einbetten
RAHMEN = ("frame-ancestors 'self' https://*.live.com https://*.office.com https://*.office365.com https://*.cloud.microsoft "
          "https://*.microsoft.com")


def manifest(name: str) -> str:
    """Manifest für die Anlage unter https://<name>; die Kennung hängt am Namen und bleibt deshalb bei jedem Herunterladen gleich"""
    if not re.fullmatch(r"[A-Za-z0-9.-]{1,253}", name):
        raise ValueError("Name")
    basis = f"https://{name}{PFAD}"
    texte = {"titel": ("Telrise-Konferenz", "Telrise conference"), "knopf": ("Konferenz", "Conference"),
             "hilfe": ("Audio-, Videokonferenz oder Jitsi-Meeting in diesen Termin eintragen.",
                       "Add an audio or video conference or a Jitsi meeting to this appointment.")}

    def kurz(k):
        return f'<bt:String id="{k}" DefaultValue="{escape(texte[k][0])}"><bt:Override Locale="en-US" Value="{escape(texte[k][1])}"/></bt:String>'
    bilder = "".join(f'<bt:Image id="symbol{n}" DefaultValue="{basis}symbol-{n}.png"/>' for n in (16, 32, 80))
    symbol = "".join(f'<bt:Image size="{n}" resid="symbol{n}"/>' for n in (16, 32, 80))

    def fassung(innen=""):
        return f"""<Requirements><bt:Sets DefaultMinVersion="1.3"><bt:Set Name="Mailbox"/></bt:Sets></Requirements>
    <Hosts><Host xsi:type="MailHost"><DesktopFormFactor>
      <ExtensionPoint xsi:type="AppointmentOrganizerCommandSurface"><OfficeTab id="TabDefault"><Group id="telriseGruppe">
        <Label resid="titel"/>
        <Control xsi:type="Button" id="telriseKnopf">
          <Label resid="knopf"/>
          <Supertip><Title resid="titel"/><Description resid="hilfe"/></Supertip>
          <Icon>{symbol}</Icon>
          <Action xsi:type="ShowTaskpane"><SourceLocation resid="seite"/></Action>
        </Control>
      </Group></OfficeTab></ExtensionPoint>
    </DesktopFormFactor></Host></Hosts>
    <Resources>
      <bt:Images>{bilder}</bt:Images>
      <bt:Urls><bt:Url id="seite" DefaultValue="{basis}"/></bt:Urls>
      <bt:ShortStrings>{kurz("titel")}{kurz("knopf")}</bt:ShortStrings>
      <bt:LongStrings>{kurz("hilfe")}</bt:LongStrings>
    </Resources>{innen}"""
    v11 = f"""
    <VersionOverrides xmlns="http://schemas.microsoft.com/office/mailappversionoverrides/1.1" xsi:type="VersionOverridesV1_1">
    {fassung()}
    </VersionOverrides>"""
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<OfficeApp xmlns="http://schemas.microsoft.com/office/appforoffice/1.1" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xmlns:bt="http://schemas.microsoft.com/office/officeappbasictypes/1.0" xmlns:mailappor="http://schemas.microsoft.com/office/mailappversionoverrides/1.0" xsi:type="MailApp">
  <Id>{uuid.uuid5(uuid.NAMESPACE_URL, basis.lower())}</Id>
  <Version>1.0.0.0</Version>
  <ProviderName>Telrise</ProviderName>
  <DefaultLocale>de-DE</DefaultLocale>
  <DisplayName DefaultValue="{texte['titel'][0]}"><Override Locale="en-US" Value="{texte['titel'][1]}"/></DisplayName>
  <Description DefaultValue="{texte['hilfe'][0]}"><Override Locale="en-US" Value="{texte['hilfe'][1]}"/></Description>
  <IconUrl DefaultValue="{basis}symbol-64.png"/>
  <HighResolutionIconUrl DefaultValue="{basis}symbol-128.png"/>
  <SupportUrl DefaultValue="https://github.com/Twiederh/telrise"/>
  <AppDomains><AppDomain>https://{name}</AppDomain></AppDomains>
  <Hosts><Host Name="Mailbox"/></Hosts>
  <Requirements><Sets DefaultMinVersion="1.3"><Set Name="Mailbox"/></Sets></Requirements>
  <FormSettings><Form xsi:type="ItemEdit"><DesktopSettings><SourceLocation DefaultValue="{basis}"/></DesktopSettings></Form></FormSettings>
  <Permissions>ReadWriteItem</Permissions>
  <Rule xsi:type="ItemIs" ItemType="Appointment" FormType="Edit"/>
  <DisableEntityHighlighting>false</DisableEntityHighlighting>
  <VersionOverrides xmlns="http://schemas.microsoft.com/office/mailappversionoverrides" xsi:type="VersionOverridesV1_0">
    {fassung(v11)}
  </VersionOverrides>
</OfficeApp>
"""


class Schluessel:
    """Dokument outlook: {"schluessel": [{"id", "wer", "admin", "hash", "angelegt"}]}; fax_api.py nutzt dasselbe mit eigenem Dokument"""
    DOK = DOK
    VORSILBE = "tout_"

    def __init__(self, db):
        self.db = db
        self.lock = threading.RLock()
        self.zuletzt: dict[str, float] = {}         # nur im Speicher

    def liste(self) -> list[dict]:
        d = self.db.get(self.DOK, {})
        return (d.get("schluessel") if isinstance(d, dict) else None) or []

    @staticmethod
    def wer(app) -> tuple[str, bool]:
        """Angemeldeter Benutzer der Oberfläche und ob er Administrator ist"""
        f = (app.config.get("AUTH") or {}).get("whoami")
        u = (f() if f else None) or {"admin": True, "key": ""}
        return str(u.get("key") or ""), bool(u.get("admin"))

    def _benutzer(self, wer: str) -> dict | None:
        return self.db.get("telrise-users", {}).get("users", {}).get(wer)

    def erlaubt(self, wer: str, admin: bool) -> bool:
        """Gesperrte und gelöschte Benutzer nicht; nur Administratoren brauchen keinen Eintrag im Tab Benutzer"""
        u = self._benutzer(wer)
        return admin if u is None else not u.get("gesperrt")

    def neu(self, wer: str, admin: bool) -> str:
        if not self.erlaubt(wer, admin):
            raise ValueError("Deinem Konto ist noch keine Rufnummer zugeordnet.")
        klar = self.VORSILBE + secrets.token_urlsafe(24)
        with self.lock:
            alle = self.liste()
            if sum(s["wer"] == wer for s in alle) >= HOECHSTENS:
                raise ValueError(f"Höchstens {HOECHSTENS} Verbindungen. Bitte zuerst eine alte trennen.")
            self.db.put(self.DOK, {"schluessel": [*alle, {"id": secrets.token_hex(4), "wer": wer, "admin": bool(admin),
                                                   "angelegt": int(time.time()), "hash": hashlib.sha256(klar.encode()).hexdigest()}]})
        return klar

    def loeschen(self, kid: str, wer: str) -> bool:
        with self.lock:
            alle = self.liste()
            rest = [s for s in alle if s["id"] != kid or s["wer"] != wer]
            if len(rest) == len(alle):
                return False
            self.db.put(self.DOK, {"schluessel": rest})
        return True

    def pruefen(self, kopf: str) -> str | None:
        """Benutzer zu „Bearer <Schlüssel>“, sonst None"""
        art, _, wert = (kopf or "").partition(" ")
        probe = hashlib.sha256(wert.strip().encode("utf-8", "replace")).hexdigest()
        s = next((s for s in self.liste() if secrets.compare_digest(s["hash"], probe)), None) if art.lower() == "bearer" else None
        if s is None or not self.erlaubt(s["wer"], s["admin"]):
            return None
        self.zuletzt[s["id"]] = time.time()
        return s["wer"]


def register(app, an, reservierungen, demo: bool = False) -> Schluessel:
    k = Schluessel(an.db)

    def wer() -> tuple[str, bool]:
        return k.wer(app)

    # ---- Seite in Outlook: ohne Anmeldung ladbar, enthält nichts von der Anlage
    @app.get(PFAD)
    @app.get(PFAD + "<name>")
    def outlook_seite(name=""):
        if name not in DATEIEN:
            abort(404)
        bild = name.endswith(".png")                 # Outlook merkt sich die Symbole, sie dürfen kein no-store tragen
        a = send_file(SEITE / DATEIEN[name], max_age=86400 if bild else 0)
        a.headers["Content-Security-Policy"] = RAHMEN
        return a

    def benutzer() -> str:
        b = k.pruefen(request.headers.get("Authorization", ""))
        if b is None:
            abort(Response('{"ok": false, "error": "Schl\\u00fcssel fehlt oder ist falsch."}', 401, mimetype="application/json"))
        return b

    @app.get(PFAD + "raeume")
    def outlook_raeume():
        benutzer()
        dom = str(an.db.get("telrise-jitsi", {}).get("domain") or "")
        return jsonify(ok=True, jitsi=f"https://{dom}" if dom else "",
                       raeume=[reservierung.raum_aussen(r) for r in reservierungen.raeume() if r["frei"]])

    @app.post(PFAD + "reservierung")
    def outlook_reservieren():
        b, von = request.get_json(silent=True), benutzer()
        try:
            r = reservierungen.anlegen_offen(str((b if isinstance(b, dict) else {}).get("raum") or ""), von, b=b)
        except ValueError as e:
            return jsonify(ok=False, error=str(e)), 400
        if not demo:
            threading.Thread(target=reservierungen.ansage_sicher, daemon=True, name="ansage").start()
        text, ort = reservierungen.einladung(r)
        mehr = {"id": r["id"], "moderatoren": reservierungen.moderatoren(r), "mail": reservierung.mail_moeglich()} if r.get("webinar") else {}
        return jsonify(ok=True, text=text, ort=ort, **mehr)

    @app.route(PFAD + "reservierung/<rid>/moderatoren", methods=["GET", "PUT"])
    def outlook_moderatoren(rid):
        """Co-Moderatoren eines Webinars, das dieser Benutzer angelegt hat"""
        von = benutzer()
        r = reservierungen.finden(rid, von)
        try:
            if r is None:
                raise ValueError("Dieses Webinar gibt es in Telrise nicht mehr oder es gehört jemand anderem.")
            if request.method == "PUT":
                r = reservierungen.moderatoren_setzen(rid, (request.get_json(silent=True) or {}).get("moderatoren"), von)
        except ValueError as e:
            return jsonify(ok=False, error=str(e)), 400
        return jsonify(ok=True, moderatoren=reservierungen.moderatoren(r), mail=reservierung.mail_moeglich())

    # ---- Karte „Konferenzen im Kalender“ (Benutzerseite und Tab Reservierungen)
    def stand(**mehr):
        ich = wer()[0]
        return jsonify(ok=True, name=acme.gateway_name(an.db), verbindungen=[
            {"id": s["id"], "angelegt": s["angelegt"], "zuletzt": k.zuletzt.get(s["id"], 0)} for s in k.liste() if s["wer"] == ich], **mehr)

    @app.get("/static/outlook.js")
    def outlook_js():
        return send_file(SEITE.parent / "outlook.js", mimetype="text/javascript", max_age=0)

    @app.get("/api/outlook")
    def outlook_stand():
        return stand()

    @app.post("/api/outlook")
    def outlook_neu():
        try:
            return stand(neu=k.neu(*wer()))
        except ValueError as e:
            return jsonify(ok=False, error=str(e)), 400

    @app.delete("/api/outlook/<kid>")
    def outlook_weg(kid):
        if not k.loeschen(kid, wer()[0]):
            abort(404)
        return stand()

    @app.get("/api/outlook/manifest.xml")
    def outlook_manifest():
        name = acme.gateway_name(an.db)
        if not name:
            return jsonify(ok=False, error="Dafür braucht die Anlage einen Namen mit Zertifikat (Tab Einstellungen)."), 400
        return Response(manifest(name), mimetype="application/xml",
                        headers={"Content-Disposition": 'attachment; filename="telrise-outlook.xml"'})
    return k
