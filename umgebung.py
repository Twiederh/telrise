"""Einstellungen der Installation in der Oberfläche (Entwurf 2026-12-16-einstellungen-gui-design.md).

Die Werte liegen in der .env der Installation; geändert werden sie nur über den Dienste-Agent (agent.py, PUT /umgebung,
legt einen Auftrag an: Dienste neu, prüfen, sonst zurück). Hier: Weitergabe, Bestätigung gefährlicher Änderungen und
eine Testmail. Karten: „Server und Netz“, „E-Mail-Versand“, dazu Felder in „Anmeldung und Zugriff“, „Zentraler
Push-Dienst“, „Standorte“ (STANDORTE, WG_NETZ) und im Tab Module (static/umgebung.js). Registriert nur mit AGENT_URL.

Das SMTP-Kennwort geht nie an die Oberfläche: Leer im Formular heißt unverändert, löschen nur mit SMTP_PASSWORD_LOESCHEN."""
from __future__ import annotations

import ipaddress
import os
import re
import ssl
from pathlib import Path

from flask import jsonify, request

import agent
import auth
import mail_tls
import sprachen
import traefik_dyn

# Nur Anzeige: setzt der Haken nach dem Zertifikat (anlage_asterisk.gateway_namen_setzen); WHISPER_URL das Modul abschrift
NUR_ANZEIGE = ("SIP_GW_NAME", "SIP_PUBLIC_DOMAIN")
AENDERBAR = tuple(k for k in agent.UMGEBUNG_ERLAUBT if k not in NUR_ANZEIGE and k != "WHISPER_URL")
GESPRAECHE = ("kamailio", "asterisk", "rtpengine")
NAMEN = {"HOST_IP": "Adresse des Servers", "WEB_PORT": "Port der Oberfläche", "TELRISE_PUBLIC_URL": "Öffentliche Adresse",
         "SIP_DOMAIN": "SIP-Domain", "SIP_PUBLIC_IP": "Öffentliche IP für Medien", "KAMAILIO_LOG_LEVEL": "Protokollstufe Kamailio",
         "SMTP_HOST": "Mailserver", "SMTP_PORT": "Port", "SMTP_USER": "Benutzer", "SMTP_PASSWORD": "Kennwort",
         "SMTP_FROM": "Absender", "VERWALTUNG_NETZE": "Verwaltungsnetze", "PUSH_ZENTRALE_URL": "Adresse des Push-Dienstes", "APNS_BUNDLE_ID": "Kennung der iOS-App",
         "VM_WHISPER_MODEL": "Modell der Abschrift", "STANDORTE": "Standort-Proxys", "WG_NETZ": "Tunnelnetz",
         "UPDATE_BRANCH": "Updates aus Branch"}
ADRESSE = re.compile(r"[^@\s<>,;]+@[^@\s<>,;]+\.[^@\s<>,;]+")


def verwaltung(ip: str, netze_text: str, host_ip: str, gateways: set[str]) -> bool:
    """Wäre die Adresse mit dieser Liste Verwaltung? Wie zugriff.oeffentlich, nur mit einer angegebenen Liste."""
    try:
        a = ipaddress.ip_address(str(ip or "").split("%")[0])
        if getattr(a, "ipv4_mapped", None):
            a = a.ipv4_mapped
    except ValueError:
        return False
    if str(a) in gateways:
        return False
    if host_ip and str(a) == host_ip:
        return True
    wert = netze_text if netze_text.replace(",", "").strip() else traefik_dyn.STANDARD_NETZE
    try:
        netze = [ipaddress.ip_network(n.strip(), strict=False) for n in wert.split(",") if n.strip()]
    except ValueError:
        return False
    return any(a.version == n.version and a in n for n in netze)


def standort_fehler(neu: dict, jetzt: dict, gekoppelt: int) -> str:
    """Grund, die Änderung abzulehnen (leer = in Ordnung). gekoppelt: Zahl der Standorte mit Proxy und Tunneladresse."""
    if "WG_NETZ" in neu:
        if gekoppelt:
            return (f"Tunnelnetz: {gekoppelt} Standort-Proxy(s) haben Adressen im bisherigen Netz "
                    f"{jetzt.get('WG_NETZ')}.x. Erst die Proxys entkoppeln, dann das Netz ändern.")
        netz = ipaddress.ip_network(neu["WG_NETZ"] + ".0/24")
        ip = neu.get("HOST_IP", jetzt.get("HOST_IP", ""))
        try:
            if ip and ipaddress.ip_address(ip) in netz:
                return f"Tunnelnetz: {neu['WG_NETZ']}.x enthält die Adresse des Servers {ip}."
        except ValueError:
            pass
    elif "HOST_IP" in neu and jetzt.get("WG_NETZ"):
        try:
            if ipaddress.ip_address(neu["HOST_IP"]) in ipaddress.ip_network(jetzt["WG_NETZ"] + ".0/24"):
                return f"Adresse des Servers: {neu['HOST_IP']} liegt im Tunnelnetz {jetzt['WG_NETZ']}.x."
        except ValueError:
            pass
    return ""


def warnungen(neu: dict, jetzt: dict, absender: str, gateways: set[str], push_schluessel: bool,
              gekoppelt: int = 0) -> list[str]:
    """Texte, die vor dem Speichern bestätigt werden müssen. neu: nur geänderte Werte."""
    aus = []
    if neu.get("STANDORTE") == "" and gekoppelt:
        aus.append(f"Der Tunnel zu {gekoppelt} Standort-Proxy(s) wird abgebaut. Die Telefone dort erreichen die Zentrale "
                   "nicht mehr (Notbetrieb vor Ort: interne Anrufe, Notruf und Anrufe über die Leitungen dort).")
    ip, port = neu.get("HOST_IP", jetzt.get("HOST_IP", "")), neu.get("WEB_PORT", jetzt.get("WEB_PORT", ""))
    if "HOST_IP" in neu:
        aus.append(f"Die Anlage hört danach auf {ip} statt {jetzt.get('HOST_IP')}. Tischtelefone und Leitungen, die die "
                   "alte Adresse kennen, müssen angepasst werden. Gehört die Adresse nicht zu diesem Server, nimmt der "
                   "Agent die Änderung zurück.")
    if "HOST_IP" in neu or "WEB_PORT" in neu:
        aus.append(f"Die Oberfläche ist im LAN danach unter http://{ip}:{port}/ erreichbar "
                   "(über den Namen mit https unverändert).")
    if "SIP_DOMAIN" in neu:
        aus.append(f"Die SIP-Domain ist der Realm der Gerätekennwörter. telrise rechnet sie neu, die Apps holen die Domain "
                   f"beim nächsten Abruf. Tischtelefone, in denen „{jetzt.get('SIP_DOMAIN')}“ fest eingetragen ist, "
                   "melden sich erst nach dem Anpassen wieder an.")
    if "VERWALTUNG_NETZE" in neu:
        h = jetzt.get("HOST_IP", "")
        if verwaltung(absender, jetzt.get("VERWALTUNG_NETZE", ""), h, gateways) and \
                not verwaltung(absender, neu["VERWALTUNG_NETZE"], h, gateways):
            aus.append(f"Ihre Adresse {absender} gehört danach nicht mehr zum Verwaltungsnetz: Diese Sitzung endet, "
                       "eine Anmeldung von dort geht nur noch mit „Verwaltung von außen“ (zweiter Faktor). Vom Server "
                       f"selbst bleibt die Oberfläche erreichbar (z. B. ssh -L 8080:{h}:{port} …).")
    if "PUSH_ZENTRALE_URL" in neu and push_schluessel:
        aus.append(f"Der Schlüssel des zentralen Push-Dienstes geht künftig an {neu['PUSH_ZENTRALE_URL'] or '(niemand)'}. "
                   "Nur eine Adresse eintragen, der Sie vertrauen.")
    dienste = [d for d in dict.fromkeys(x for k in neu for x in agent.UMGEBUNG_DIENSTE.get(k, ())) if d in GESPRAECHE]
    if dienste:
        aus.append("Neu gestartet werden " + ", ".join(dienste) + ": laufende Gespräche brechen ab.")
    return aus


def testmail_senden(an: str) -> None:
    """Testmail mit den laufenden Werten (VM_SMTP_* aus der .env, gelten nach dem Speichern)"""
    import smtplib
    from email.message import EmailMessage
    host = os.environ.get("VM_SMTP_HOST", "").strip()
    user = os.environ.get("VM_SMTP_USER", "").strip()
    if not host:
        raise ValueError("Kein Mailserver eingetragen.")
    msg = EmailMessage()
    msg["From"] = os.environ.get("VM_SMTP_FROM", "").strip() or user or f"anlage@{host}"
    msg["To"], msg["Subject"] = an, sprachen.mail("Testmail der Telefonanlage")
    msg.set_content(sprachen.mail("Der E-Mail-Versand der Telefonanlage funktioniert.\n"))
    port = int(os.environ.get("VM_SMTP_PORT", "587") or 587)
    with (smtplib.SMTP_SSL(host, port, timeout=20, context=mail_tls.kontext()) if port == 465 else smtplib.SMTP(host, port, timeout=20)) as smtp:
        if port != 465:
            smtp.starttls(context=mail_tls.kontext())
        if user:
            smtp.login(user, os.environ.get("VM_SMTP_PASSWORD", ""))
        smtp.send_message(msg)


def mailfehler(e: Exception, an: str) -> str:
    """Häufige Gründe, warum der Mailserver nicht annimmt, in einem Satz; leer = unbekannt"""
    import smtplib
    import socket
    host, port = os.environ.get("VM_SMTP_HOST", "").strip(), os.environ.get("VM_SMTP_PORT", "587") or "587"
    user = os.environ.get("VM_SMTP_USER", "").strip()
    von = os.environ.get("VM_SMTP_FROM", "").strip() or user
    if isinstance(e, smtplib.SMTPAuthenticationError):
        return "Der Mailserver lehnt Benutzer oder Kennwort ab."
    antwort = ""
    if isinstance(e, smtplib.SMTPSenderRefused):
        antwort = e.smtp_error
    elif isinstance(e, smtplib.SMTPRecipientsRefused) and e.recipients:
        antwort = next(iter(e.recipients.values()))[1]
    antwort = antwort.decode(errors="replace") if isinstance(antwort, bytes) else str(antwort)
    if isinstance(e, smtplib.SMTPSenderRefused) or "sender" in antwort.lower():      # Postfix prüft den Absender erst beim Empfänger
        return (f"Der Mailserver erlaubt dem Benutzer {user} den Absender {von} nicht. Bitte die Adresse dieses Postfachs als "
                f"Absender eintragen. Antwort des Mailservers: {antwort}")
    if antwort:
        return f"Der Mailserver nimmt den Empfänger {an} nicht an. Antwort des Mailservers: {antwort}"
    if isinstance(e, socket.gaierror):
        return f"Der Mailserver {host} wurde nicht gefunden. Stimmt der Name?"
    if isinstance(e, (TimeoutError, ConnectionRefusedError)):
        return f"Der Mailserver {host} antwortet auf Port {port} nicht."
    return ""


def register(app, client, data_dir: Path, gekoppelt=lambda: 0, db=None) -> None:
    """GET/PUT /api/umgebung, POST /api/umgebung/testmail. client: dienste.Client; gekoppelt(): Zahl der Standorte mit
    Proxy und Tunneladresse (standort_proxy.py)"""
    from dienste import AgentFehler
    import push_zentrale
    import servername
    import zugriff

    def fehler(text, status=400, **mehr):
        return jsonify(ok=False, error=text, **mehr), status

    def push_schluessel() -> bool:
        return push_zentrale._datei(data_dir).is_file()

    def vom_haupt() -> list[str]:
        """Am Zweitserver der Redundanz: Einstellungen, die vom Hauptserver kommen"""
        import zweitserver
        z = app.config.get("ZWEITSERVER")
        return list(zweitserver.UMGEBUNG) if z and z.folgt() else []

    @app.get("/api/umgebung")
    def umgebung_get():
        try:
            r = client.aufruf("GET", "/umgebung")
        except AgentFehler as e:
            return fehler(e.text, e.status)
        return jsonify(ok=True, werte=r.get("werte", {}), gesetzt=r.get("gesetzt", {}), aenderbar=list(AENDERBAR),
                       nur_anzeige=list(NUR_ANZEIGE), dienste={k: list(v) for k, v in agent.UMGEBUNG_DIENSTE.items()},
                       modelle=list(agent.WHISPER_MODELLE), vom_haupt=vom_haupt(), absender=auth.client_ip(request))

    @app.put("/api/umgebung")
    def umgebung_put():
        daten = request.get_json(silent=True) or {}
        roh = daten.get("werte")
        if not isinstance(roh, dict):
            return fehler("Keine Werte")
        roh = dict(roh)
        loeschen = roh.pop("SMTP_PASSWORD_LOESCHEN", False) is True
        werte, fest = {}, vom_haupt()
        if loeschen and "SMTP_PASSWORD" in fest:
            return fehler("Das wird am Hauptserver eingestellt und gilt für beide Server.", 409, feld="SMTP_PASSWORD")
        for k, v in roh.items():
            if k not in AENDERBAR:
                return fehler(f"Nicht änderbar: {k}")
            if k in fest:
                return fehler("Das wird am Hauptserver eingestellt und gilt für beide Server.", 409, feld=k)
            if k == "SMTP_PASSWORD" and v in ("", None):
                continue                         # leer = unverändert
            try:
                werte[k] = agent.umgebung_pruefen(k, v)
            except ValueError as e:
                return fehler(f"{NAMEN.get(k, k)}: {e}", feld=k)
        if loeschen:
            werte["SMTP_PASSWORD"] = ""
        try:
            jetzt = client.aufruf("GET", "/umgebung")
        except AgentFehler as e:
            return fehler(e.text, e.status)
        stand = jetzt.get("werte", {})
        neu = {k: v for k, v in werte.items()
               if k == "SMTP_PASSWORD" and (v or jetzt.get("gesetzt", {}).get(k)) or k != "SMTP_PASSWORD" and stand.get(k, "") != v}
        if not neu:
            return jsonify(ok=True, geaendert=[])
        if neu.get("SMTP_HOST") and stand.get("SMTP_HOST") and jetzt.get("gesetzt", {}).get("SMTP_PASSWORD") \
                and "SMTP_PASSWORD" not in werte:      # das Kennwort nie an einen anderen Server schicken
            return fehler("Neuer Mailserver: Bitte auch das Kennwort neu eingeben.", feld="SMTP_PASSWORD")
        anzahl = gekoppelt() if {"STANDORTE", "WG_NETZ"} & set(neu) else 0
        grund = standort_fehler(neu, stand, anzahl)
        if grund:
            return fehler(grund, feld="WG_NETZ" if "WG_NETZ" in neu else "HOST_IP")
        texte = warnungen(neu, stand, auth.client_ip(request), zugriff._gateways(), push_schluessel(), anzahl)
        if texte and daten.get("bestaetigt") is not True:
            return fehler("Bitte bestätigen", 409, bestaetigen=texte)
        try:
            r = client.aufruf("PUT", "/umgebung", neu)
        except AgentFehler as e:
            return fehler(e.text, e.status)
        # Eine SIP-Domain, zu der der Name des Servers gehört, ist die Domain der Anlage: Telefone bekommen dann Namen
        dom = neu.get("SIP_DOMAIN", "").lower()
        if db is not None and dom and not servername.ist_ip(dom) and servername.eigener(db).endswith("." + dom):
            db.put(servername.DOKUMENT, {"domain": dom})
        aus = {"ok": True, "geaendert": list(neu), "auftrag": r.get("auftrag")}
        if "HOST_IP" in neu or "WEB_PORT" in neu:
            aus["neue_adresse"] = f"http://{neu.get('HOST_IP', stand.get('HOST_IP'))}:{neu.get('WEB_PORT', stand.get('WEB_PORT'))}/"
        return jsonify(aus), 202 if r.get("auftrag") else 200

    @app.post("/api/umgebung/testmail")
    def umgebung_testmail():
        an = str((request.get_json(silent=True) or {}).get("an", "")).strip()
        if not ADRESSE.fullmatch(an):
            return fehler("Bitte eine E-Mail-Adresse angeben.")
        try:
            testmail_senden(an)
        except ssl.SSLCertVerificationError as e:        # vor ValueError: davon abgeleitet
            text, z = mail_tls.fehler(e)
            return fehler(text, 502, mail_zertifikat=z)
        except ValueError as e:
            return fehler(str(e))
        except Exception as e:  # noqa: BLE001 – Meldung des Mailservers an die Oberfläche (enthält kein Kennwort)
            if text := mailfehler(e, an):
                return fehler(text, 502)
            return fehler(f"Versand gescheitert: {type(e).__name__}: {e}", 502)
        return jsonify(ok=True)
