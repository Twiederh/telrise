#!/usr/bin/env python3
"""Baut die statische Demo der Telrise-Oberfläche (website/demo/).

Quelle: in website/werkzeug/quelle/ die mitgeschnittenen Antworten (verwaltung.json, benutzer.json) einer lokalen Anlage
mit Demo-Daten (demo_fuellen.py, mitschnitt.py). Dazu Seiten und Skripte aus static/. Die Demo braucht keinen Server:
demo-api.js beantwortet alle Abfragen aus daten-*.js, Änderungen werden nicht gespeichert.

Englisch (?lang=en oder Auswahl in der Kopfzeile): die Oberfläche übersetzt static/i18n.js mit static/sprachen/en.json wie
in der Anlage, die Beispieldaten demo_englisch.json ("daten" ganze Texte, "teile" Namen in Meldungen, "oberflaeche" Texte
der Demo selbst).

    python3 website/werkzeug/demo_bauen.py
"""
import json
import re
import shutil
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
QUELLE = Path(__file__).resolve().parent / "quelle"
ZIEL = REPO / "website" / "demo"

JETZT = int(time.time())
TAG = 86400
FIRMA = "muster-partner.example"
SERVER = "telefon." + FIRMA


def iso(t: int) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(t))


# ------------------------------------------------------------------ Daten aufbereiten

def verwaltung(d: dict) -> dict:
    def body(p):
        return d[p]["body"]

    body("/api/meta")["version"] = (REPO / "VERSION").read_text().strip()

    # Anlage: Leitungen angemeldet, keine Warnungen aus der lokalen Testumgebung
    a = body("/api/anlage")
    a["meldung"] = ""
    a["host_ip"] = "192.168.10.20"
    for l in a["leitungen"]:
        l["zustand"] = "angemeldet"
        l["verbraucht"] = {1: 137, 2: 12}.get(l["id"], 0)
    body("/api/praesenz/admin").update(titel="", anschluesse=[
        {"nummer": x["nummer"], "name": x["name"], "verborgen": x["name"] == "Haustür", "unsichtbar_fest": False} for x in a["anschluesse"]])
    a["hinweise"] = [h for h in a["hinweise"] if "unbekannt" not in h["text"] and "noch keine Rufnummer" not in h["text"]]
    for p in a["postfaecher"]:
        p["neu"], p["alt"] = {"210": (2, 3), "200": (1, 4), "230": (0, 2)}.get(p["nummer"], (0, 0))
    for k in a["konferenzen"]:
        if k["number"] == "800":
            k["aktiv"] = 3
    for s in a["standorte"]:
        s["zuletzt"] = None

    # Geräte angemeldet (Tab Anlage, Softphone)
    ips = iter(f"192.168.10.{n}" for n in range(51, 99))
    sl = body("/api/sharedline")
    sl.update(error="", running=True, host="192.168.10.20", gateway=SERVER, last=JETZT)
    sl["apps"] = []
    for g in body("/api/phoneapp/mobiles")["devices"]:
        g["set"] = time.strftime("%Y-%m-%d %H:%M", time.localtime(JETZT - 9 * TAG))
        if g["art"] == "app":
            g["push"] = g["name"].startswith("MOB")
        zustand = "abgemeldet" if g["name"] == "MOBlukas" else "angemeldet"
        sl["apps"].append({"name": g["name"], "number": g["number"], "state": zustand, "ip": next(ips),
                           "time": JETZT - 3600, "until": JETZT + 6 * TAG})

    # Zugangsdaten der lokalen Testanlage nicht ausliefern
    pa = body("/api/phoneapp")
    pa.update(exec_password="", secret="", token="", url="https://" + SERVER, gateway_host=SERVER,
              public_domain=FIRMA, cme_host="")
    pa["apns"].update(configured=True, key_id="ABC123DEFG", team_id="TEAM123456", uploaded=iso(JETZT - 60 * TAG))
    pa["relay"] = {"online": True}
    j = body("/api/jitsi")
    j["pubkey"] = "ssh-ed25519 AAAA…demo telrise"

    body("/api/me")["user"].update(name="admin", provider="lokal", admin=True)

    # Zertifikat und Statusseite wie bei einer fertig eingerichteten Anlage
    body("/api/acme")["cert"] = {"names": [SERVER], "until": JETZT + 62 * TAG, "days": 62, "issuer": "Let's Encrypt"}

    # Aufzeichnung: Hauptanschluss wird aufgezeichnet, ein paar Gespräche
    rec = body("/api/recording?q=")
    rec["leitungen"][0]["aktiv"] = True
    rec["settings"].update(enabled=True, leitungen=[1], transcript=True, mail=True, default_email="aufnahmen@" + FIRMA)
    rec["mail_ready"] = True
    rec["notice"] = {"exists": True}
    rec["host_ip"] = "192.168.10.20"
    rec["recorder"] = {"active": [], "online": True}
    rec["recordings"] = [
        {"id": "r1", "start": JETZT - 4 * 3600, "direction": "in", "internal": "210", "external": "+493023125904",
         "duration": 312, "size": 2_480_000, "transcript_status": "ok"},
        {"id": "r2", "start": JETZT - 27 * 3600, "direction": "out", "internal": "220", "external": "+493023125902",
         "duration": 145, "size": 1_150_000, "transcript_status": "ok"},
        {"id": "r3", "start": JETZT - 2 * TAG, "direction": "in", "internal": "250", "external": "+4915112345678",
         "duration": 64, "size": 510_000, "partial": True, "transcript_status": "ok"},
    ]
    st = body("/api/setup")
    gut = {
        "einrichtung": "Abgeschlossen.",
        "cert": f"{SERVER}, gültig noch 62 Tage (Let's Encrypt).",
        "dns": f"{SERVER} zeigt auf diese Anlage.",
        "ports": "5060, 5061, 80 und 443 von außen erreichbar.",
        "leitung": "Hauptanschluss (SIP-Trunk): angemeldet, Fritz!Box Zweigstelle: angemeldet",
        "notruf": "Standort Berlin-Mitte: über Hauptanschluss (SIP-Trunk).",
        "push": "APNs-Schlüssel eingetragen.",
        "smtp": "Mails gehen über mail." + FIRMA + ".",
        "agent": "Erreichbar.",
    }
    for r in st["rows"]:
        if r["id"] in gut:
            r["state"], r["detail"] = "ok", gut[r["id"]]
    st["ts"] = JETZT

    # Zweiter Server: gekoppelt, dieser hier ist der aktive Hauptserver
    body("/api/redundanz").update(
        gekoppelt=True, rolle="haupt", aktiv=True, gesund=True, eigene="192.168.10.20", partner="192.168.10.21",
        partner_web="https://telefon2." + FIRMA, partner_da=True, partner_gesund=True, partner_aktiv=False, partner_zeit=JETZT,
        gleiche_version=True, abgeglichen=True, abgleich=JETZT - 40 * 60, seit=JETZT - 9 * TAG, mail=True, partner_mail=True,
        server=["192.168.10.20", "192.168.10.21"], **{k: {"zustand": "gleich", "offen": 0, "voll": False, "zeit": JETZT} for k in ("voicemail", "chat", "ablage")})

    # Module: wie in der Installation (Container-Module schaltbar)
    body("/api/module")["agent"] = True

    # Antworten, die lokal ohne Dienste-Agent fehlen
    versionen = [
        {"sha": "e2b96a50c7f1", "nr": 1431, "datum": iso(JETZT - TAG), "titel": "Zwei Server: Voicemails auf beiden gleich"},
        {"sha": "7c41d2e9a0b3", "nr": 1412, "datum": iso(JETZT - 2 * TAG), "titel": "Assistenz: Personen und KI-Assistent einzeln schaltbar"},
        {"sha": "5be0c87f12aa", "nr": 1398, "datum": iso(JETZT - 6 * TAG), "titel": "Cisco Jabber: Chat und Anwesenheit"},
        {"sha": "a90f3d4411c2", "nr": 1371, "datum": iso(JETZT - 12 * TAG), "titel": "Cisco 7965: Bereitstellung"},
    ]
    dienste = [{"dienst": n, "zustand": "running", "gesundheit": "healthy" if n in ("web", "asterisk", "kamailio") else "",
                "status": "Up", "neustarts": 0, "start": iso(JETZT - 2 * TAG)}
               for n in ("web", "kamailio", "asterisk", "rtpengine", "relay", "traefik", "recorder", "whisper", "sprache", "cisco")]
    d["/api/dienste"] = {"status": 200, "body": {"ok": True, "status": {
        "version": versionen[0]["sha"], "nr": versionen[0]["nr"], "frei": 41_200_000_000, "zurueck_moeglich": True,
        "dienste": dienste, "neuer": None},
        "sicherungen": {"sicherungen": [
            {"name": f"sicherung-{time.strftime('%Y%m%d', time.localtime(JETZT - i * TAG))}-0300.tar.gz",
             "zeit": iso(JETZT - i * TAG - 3600 * 5), "groesse": 18_400_000 + i * 120_000} for i in range(4)]}}}
    d["/api/dienste/versionen"] = {"status": 200, "body": {"ok": True, "versionen": versionen}}
    # Auswahl des Servers: der andere ist der Zweitserver
    red = body("/api/redundanz")
    hier, dort_web = d["/api/dienste"]["body"], red["partner_web"]
    hier["server"] = {"hier": "telefon", "dort": dort_web.split("//")[-1].split(".")[0], "dort_web": dort_web}
    d["/api/dienste/partner"] = {"status": 200, "body": {**hier, "status": {**hier["status"], "frei": 38_600_000_000}, "sicherungen": {"sicherungen": hier["sicherungen"]["sicherungen"][:3]}}}
    d["/api/dienste/partner/versionen"] = d["/api/dienste/versionen"]
    d["/api/dienste/wartung"] = {"status": 200, "body": {"ok": True,
        "sicherung": {"an": True, "ziel": "\\\\nas\\backup\\telefon", "benutzer": "MUSTER\\sicherung", "kennwort_gesetzt": True,
                      "von": "02:00", "bis": "04:00", "behalten": 14, "tage": [0, 1, 2, 3, 4, 5, 6]},
        "update": {"an": True, "von": "03:00", "bis": "05:00", "tage": [5]},
        "stand": {"sicherung": {"zeit": iso(JETZT - 18 * 3600), "ok": True, "meldung": "Sicherung kopiert (18,4 MB)."},
                  "update": {"zeit": iso(JETZT - 2 * TAG), "ok": True, "meldung": "Update auf Build 1431 eingespielt."}}}}
    d["/api/sperren"] = {"status": 200, "body": {"ok": True, "an": True,
        "sperren": [{"ip": "203.0.113.47", "jail": "telrise-sip", "seit": JETZT - 5 * 3600, "bis": JETZT + 19 * 3600},
                    {"ip": "198.51.100.12", "jail": "telrise", "seit": JETZT - 40 * 60, "bis": JETZT + 20 * 60}],
        "versuche": [{"zeit": JETZT - 40 * 60, "ip": "198.51.100.12", "bereich": "web", "grund": "falscher App-Schlüssel"},
                     {"zeit": JETZT - 5 * 3600, "ip": "203.0.113.47", "bereich": "sip", "grund": "falsches Kennwort für 210"},
                     {"zeit": JETZT - 5 * 3600 - 20, "ip": "203.0.113.47", "bereich": "sip", "grund": "unbekanntes Ziel 0049900…"}]}}
    d["/api/zugriff"] = {"status": 200, "body": {"ok": True, "totp": True, "extern": False, "zertifikat": True,
                                                 "verwaltung_netze": ["192.168.10.0/24", "10.8.0.0/24"]}}
    d["/api/umgebung"] = {"status": 200, "body": {"ok": True,
        "werte": {"HOST_IP": "192.168.10.20", "WEB_PORT": "8080", "TELRISE_PUBLIC_URL": "https://" + SERVER,
                  "SIP_DOMAIN": FIRMA, "SIP_PUBLIC_IP": "", "KAMAILIO_LOG_LEVEL": "1", "SMTP_HOST": "mail." + FIRMA,
                  "SMTP_PORT": "587", "SMTP_USER": "telefon@" + FIRMA, "SMTP_FROM": "Telefonanlage <telefon@" + FIRMA + ">",
                  "VERWALTUNG_NETZE": "192.168.10.0/24,10.8.0.0/24", "PUSH_ZENTRALE_URL": "", "VM_WHISPER_MODEL": "small",
                  "STANDORTE": "", "WG_NETZ": "10.99.0", "UPDATE_BRANCH": "main", "SIP_GW_NAME": SERVER,
                  "SIP_PUBLIC_DOMAIN": FIRMA},
        "gesetzt": {"SMTP_PASSWORD": True}, "nur_anzeige": ["SIP_GW_NAME", "SIP_PUBLIC_DOMAIN"],
        "aenderbar": ["HOST_IP", "WEB_PORT", "TELRISE_PUBLIC_URL", "SIP_DOMAIN", "SIP_PUBLIC_IP", "KAMAILIO_LOG_LEVEL",
                      "SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_PASSWORD", "SMTP_FROM", "VERWALTUNG_NETZE",
                      "PUSH_ZENTRALE_URL", "VM_WHISPER_MODEL", "STANDORTE", "WG_NETZ", "UPDATE_BRANCH"],
        "modelle": ["tiny", "base", "small", "medium"]}}
    neue_funktionen(d)
    return d


PROTOKOLL = """Zusammenfassung
Das Team hat den Projektstart für den Neubau besprochen. Der Zeitplan steht, offen ist die Netzwerkverkabelung im ersten Stock.

Beschlüsse
- Die Telefone im Neubau werden am 14. Januar angeschlossen.
- IT-Dienstleister Nordlicht übernimmt die Verkabelung.

Aufgaben
- Anna Berger: Angebot von Nordlicht bis Freitag bestätigen.
- Lukas Hoffmann: Liste der Anschlüsse je Raum erstellen."""
ABSCHRIFT = """Anna Berger: Guten Morgen zusammen, wir sprechen heute über den Start im Neubau.
Lukas Hoffmann: Die Räume sind fertig, im ersten Stock fehlt noch die Verkabelung.
Nordlicht: Das übernehmen wir, wenn die Bestellung bis Freitag da ist.
Anna Berger: Gut, dann schließen wir die Telefone am 14. Januar an."""


def raeume_mit_adresse(r: dict) -> None:
    """Videoräume haben mit eigener SIP-Domain eine Adresse"""
    for x in r["raeume"]:
        if x["nummer"] in ("810", "811") and "adresse" in x:
            x["adresse"] = {"810": "besprechung", "811": "beratung"}[x["nummer"]] + "@" + FIRMA
    webinar_termin(r)


WEBINAR = f"https://{SERVER}/client/v1/webinar/#"


def webinar_termin(r: dict) -> None:
    """Webinar-Raum und ein Webinar in drei Tagen mit Co-Moderatorin (static/reservierung.js)"""
    for x in r["liste"]:                        # aufgezeichnete Termine in die Zukunft legen
        while x["beginn"] < JETZT:
            x["beginn"], x["ende"] = x["beginn"] + 7 * TAG, x["ende"] + 7 * TAG
    r["raeume"].append({"art": "video", "nummer": "812", "name": "Kundenwebinar", "id": 0, "frei": True, "pin": "", "rufnummer": "",
                        "adresse": "webinar@" + FIRMA, "webinar": True})
    beginn = int(time.mktime(time.strptime(time.strftime("%Y-%m-%d", time.localtime(JETZT + 3 * TAG)) + " 10:00", "%Y-%m-%d %H:%M")))
    mod = lambda name, mail, code, **mehr: {"name": name, "mail": mail + "@" + FIRMA, "ich": False, "stand": "gesendet",  # noqa: E731
                                            "link": WEBINAR + code, **mehr}
    r["liste"].append({"id": "b7d20c5e91fa4386", "raum": "812", "titel": "Neuheiten im Frühjahr", "beginn": beginn, "ende": beginn + 3600,
                       "absender": "210", "anwahl": [], "von": "", "ort": WEBINAR + "demo-teilnehmer",
                       "text": "Neuheiten im Frühjahr\n\n" + WEBINAR + "demo-teilnehmer",
                       "moderatoren": [mod("Anna Berger", "anna.berger", "demo-anna", ich=True, stand=""),
                                       mod("Mira Schneider", "mira.schneider", "demo-mira")]})


AD_GRUPPEN = [{"dn": f"CN={n},OU=Gruppen,DC=muster-partner,DC=example", "name": n, "ort": "Gruppen"} for n in ("Telefonie", "Telrise-Softphone", "Telrise-Admins")]
NEUE = [("paul.richter", "Paul Richter", "+493023125212", "212"), ("lea.vogt", "Lea Vogt", "+493023125213", "213")]


def neue_funktionen(d: dict) -> None:
    """Zustände, die lokal ohne Brücke, whisper und echte Anrufe fehlen: Videokonferenz, KI-Protokoll, Anrufer sperren"""
    raeume_mit_adresse(d["/api/reservierung"]["body"])

    vk = d["/api/videokonferenz"]["body"]
    teiln = lambda i, name, nr, **mehr: {"id": i, "name": name, "nummer": nr, "video": True, "bild": True, "codec": "Opus",  # noqa: E731
                                         "spricht": False, "wartet": False, "intern": True, **mehr}
    vk.update(domains=[FIRMA], mit_bild=True, fehler="", bruecke={
        "kodierer": "H.264 und H.265", "kerne": 8, "max_kacheln": 9, "max_teilnehmer": 16, "abschrift": True, "raeume": [
            {"nummer": "810", "seit": JETZT - 1140, "vorne": "t1", "protokoll": True, "teilnehmer": [
                teiln("t1", "Anna Berger", "210", spricht=True), teiln("t2", "Lukas Hoffmann", "240"),
                teiln("t3", "Besprechungsraum", "270", codec="G.722"),
                teiln("t4", "IT-Dienstleister Nordlicht", "+493023125904", video=False, bild=False, intern=False, codec="G.711"),
                teiln("t5", "gast@kunde.example", "gast@kunde.example", intern=False, wartet=True)],
             "abschrift": [{"name": "Lukas Hoffmann", "text": "Die Räume sind fertig, im ersten Stock fehlt noch die Verkabelung."},
                           {"name": "Anna Berger", "text": "Dann schauen wir uns das am Donnerstag vor Ort an."}]}]})
    # Webinar: zwei Präsentatoren, Zuhörer im Browser, einer hat das Wort
    vk["raeume"].append({"number": "812", "name": "Kundenwebinar", "adresse": "webinar", "domain": FIRMA, "warteraum": False, "webinar": {
        "an": True, "aufnahme": True, "gast": "demo-teilnehmer", "praesentatoren": [
            {"name": "Anna Berger", "nummer": "210", "code": "demo-anna"}, {"name": "Mira Schneider", "nummer": "230", "code": "demo-mira"}]}})
    vk.update(webinar_link=WEBINAR, link_name="meeting." + FIRMA)
    vk["bruecke"]["raeume"].append({"nummer": "812", "seit": JETZT - 1560, "vorne": "w1", "webinar": True, "zuhoerer_browser": 48, "aufnahme": True,
        "aufnahme_fehler": "", "teilnehmer": [
            teiln("w1", "Anna Berger", "210", rolle="praesentator", spricht=True), teiln("w2", "Mira Schneider", "", rolle="praesentator"),
            teiln("w3", "Kanzlei Lindner", "", rolle="zuhoerer", redet=True, video=False, bild=False, intern=False),
            teiln("w4", "Druckerei Hahn", "+493023125903", rolle="zuhoerer", redet=False, video=False, bild=False, intern=False, codec="G.711")]})
    d["/api/videokonferenz/aufnahmen"] = {"status": 200, "body": {"ok": True, "dateien": [
        {"datei": "812-1.mp4", "raum": "812", "zeit": JETZT - 6 * TAG, "groesse": 846_000_000}]}}
    d["/api/videokonferenz/abschriften"] = {"status": 200, "body": {"ok": True, "dateien": [
        {"datei": "810-1.txt", "raum": "810", "zeit": JETZT - 3 * TAG, "groesse": 18_400}]}}

    p = d["/api/protokoll"]["body"]
    p["fehlt"] = ""
    p["einstellung"].update(mail="team@" + FIRMA, tage=90, schluessel={"claude": True, "openai": False, "gemini": False},
                            anweisung="Kurz und sachlich, Aufgaben mit Namen und Termin.")
    p["konferenzen"] = [{"kennung": "v:810", "name": "Videokonferenz Besprechung", "teilnehmer": 5, "protokoll": True},
                        {"kennung": "a:telrise-1", "name": "Team-Besprechung", "teilnehmer": 3, "protokoll": False}]
    p["protokolle"] = [
        {"id": "p1", "raum": "Videokonferenz Besprechung", "beginn": JETZT - 3 * TAG, "ende": JETZT - 3 * TAG + 2460, "zustand": "fertig",
         "teilnehmer": ["Anna Berger", "Lukas Hoffmann", "Nordlicht"], "fehler": "", "mail": "team@" + FIRMA},
        {"id": "p2", "raum": "Team-Besprechung", "beginn": JETZT - 7 * TAG, "ende": JETZT - 7 * TAG + 1800, "zustand": "fertig",
         "teilnehmer": ["Anna Berger", "Jonas Keller", "Mira Schneider"], "fehler": "", "mail": "team@" + FIRMA}]
    for x in p["protokolle"]:
        d["/api/protokoll/" + x["id"]] = {"status": 200, "body": {"ok": True, **x, "protokoll": PROTOKOLL, "abschrift": ABSCHRIFT}}

    d["/api/anmeldung/oidc"] = {"status": 200, "body": {"ok": True, "an": True, "issuer": "https://id." + FIRMA, "label": "Mit Pocket ID anmelden",
        "client_id": "telrise", "secret_gesetzt": True, "admin_gruppe": "telrise-admins", "gruppe": "",
        "callbacks": [f"https://{SERVER}/auth/callback"]}}
    d["/api/anmeldung/ad"] = {"status": 200, "body": {"ok": True, "an": True, "frei": True, "server": ["dc1." + FIRMA], "tls": "ldaps",
        "konto": "leser@" + FIRMA, "kennwort_gesetzt": True, "basis": "OU=Benutzer,DC=muster-partner,DC=example", "gruppe": "Telefonie",
        "feld": "telephoneNumber", "ca": "", "anmelden": True, "admin_gruppen": ["Telrise-Admins"], "admins": {"anzahl": 2, "fehler": ""},
        "prov_an": True, "prov_gruppe": AD_GRUPPEN[1]["dn"], "prov_frei": AD_GRUPPEN[1]["dn"], "prov_von": "200", "prov_bis": "299",
        "prov_standort": 1, "standorte": [{"id": x["id"], "name": x["name"]} for x in d["/api/anlage"]["body"]["standorte"]], "stand": {"ts": JETZT - 1800, "ok": True, "hinweise": [],
                                                     "zahlen": {"gelesen": 6, "neu": 0, "gesperrt": 0, "ohne_anschluss": 0, "eingerichtet": 0, "mails": 0}}}}
    d["/api/anmeldung/ad/gruppen"] = {"status": 200, "body": {"ok": True, "gruppen": AD_GRUPPEN}}
    d["/api/anmeldung/ad/vorschau"] = {"status": 200, "body": {"ok": True, "kennung": "demo", "massensperre": False, "hinweise": [],
        "zahlen": {"gelesen": 8, "neu": 2, "geaendert": 0, "umgezogen": 0, "zurueck": 0, "gesperrt": 0, "ohne_anschluss": 0, "von_aussen": 0},
        "zeilen": [{"key": k + "@" + FIRMA, "name": n, "art": "neu", "nummer": t, "anschluss": a, "vorher": "", "hand": False} for k, n, t, a in NEUE],
        "einrichten": [{"key": k + "@" + FIRMA, "name": n, "art": "neu", "nummer": a, "rufnummer": t} for k, n, t, a in NEUE]}}
    d["/api/anmeldung/windows"] = {"status": 200, "body": {"ok": True, "an": True, "automatisch": False, "keytab_gesetzt": True, "ad_an": True,
        "realm": FIRMA.upper(), "name": SERVER, "name_fehlt": False, "letzter": None,
        "eintraege": [{"name": f"HTTP/{SERVER}@{FIRMA.upper()}", "art": "AES256", "kvno": 2}]}}

    d["/api/mcp"] = {"status": 200, "body": {"ok": True, "schluessel": [
        {"id": "k1", "name": "Claude Code", "aendern": True, "angelegt": JETZT - 12 * TAG, "zuletzt": JETZT - 2 * 3600},
        {"id": "k2", "name": "Auswertung", "aendern": False, "angelegt": JETZT - 5 * TAG, "zuletzt": JETZT - 26 * 3600}]}}

    d["/api/anmeldung/jabber"] = {"status": 200, "body": {"ok": True, "sso": True, "chat": True, "kalender": False, "geraete": 1,
                                                          "pocket_id": True, "chat_modul": True}}

    kalender(d)
    if "/api/tuer" in d:        # Mitschnitt aus der Zeit, bevor der Türöffner ein Plugin war
        d["/api/plugin/tuer/"] = d.pop("/api/tuer")
    m = json.loads((REPO / "plugins" / "tuer" / "plugin.json").read_text())
    d["/api/plugins"] = {"status": 200, "body": {"ok": True, "texte": len(json.loads((REPO / "static" / "sprachen" / "en.json").read_text())), "plugins": [
        {**{f: m[f] for f in ("id", "art", "name", "version", "beschreibung", "autor")}, "eigen": True, "an": True, "laeuft": True, "fehler": "",
         "tab": "plugin-tuer", "kuerzel": "", "texte": 0}]}}
    d["/api/plugin/tuer/"]["body"]["letzte"] = [
        {"zeit": JETZT - m * 60, "tuer": "Haustür", "wer": w, "ok": True, "text": ""} for m, w in ((35, "250 Empfang"), (190, "210 Anna Berger"))]
    d["/api/plugin/tuer/entitaeten"] = {"status": 200, "body": {"ok": True, "entitaeten": [
        {"id": "lock.haustuer", "name": "Haustür"}, {"id": "switch.gartentor", "name": "Gartentor"}]}}

    # Begrüßungen wären mit Schlüssel vorgelesen; abspielbar ist in der Demo nur die Hörprobe der Stimme
    v = d["/api/voicemail-ansagen"]["body"]
    v.update(schluessel=True, laeuft=False, fehler="")
    v["stimmen"] = [{"id": i, "name": "Sulafat (KI, warm)", "sprache": s} for i, s in (("sulafat", "de"), ("en_sulafat", "en"))]
    for x in v["postfaecher"]:
        if de := x.pop("standard", ""):         # aufgenommen, bevor es die englische Stimme gab
            wer = de.split("Sie haben ")[1].split(" erreicht")[0].replace("den Anschluss von ", "the extension of ")
            x["standards"] = {"de": de, "en": f"Hello. You have reached {wer}. No one is available at the moment. Please leave your message after the tone."}
        x["fertig"], x["eigene"] = x["nummer"] != "240", x["nummer"] == "240"

    a = d["/api/anrufsperre"]["body"]
    a["gesperrt"] = [{"wert": "+493023125988", "anzahl": 14, "seit": JETZT - 1500, "bis": JETZT + 2100}]
    a["letzte"] = [{"zeit": JETZT - m * 60, "wert": w, "gesperrt": g} for m, w, g in (
        (12, "+493023125988", True), (25, "+493023125988", False), (48, "+493023125904", False), (95, "", False), (180, "+493023125999", True))]
    a["liste"] = [{**x, "seit": JETZT - 20 * TAG} for x in a["liste"]]
    a["frei"] = [{**x, "seit": JETZT - 20 * TAG} for x in a["frei"]]


def kalender(d: dict) -> None:
    """Karte „Konferenzen im Kalender“ (static/outlook.js)"""
    d["/api/outlook"] = {"status": 200, "body": {"ok": True, "name": SERVER, "verbindungen": [
        {"id": "a1b2c3d4", "angelegt": JETZT - 9 * TAG, "zuletzt": JETZT - 20 * 3600}]}}
    # Karte „Fax-API“ (static/fax_api.js)
    d["/api/fax-api"] = {"status": 200, "body": {"ok": True, "name": SERVER, "absender": 1, "verbindungen": [
        {"id": "e5f6a7b8", "angelegt": JETZT - 4 * TAG, "zuletzt": JETZT - 3 * 3600}]}}


def benutzer(d: dict) -> dict:
    kalender(d)
    # Reservierungen wie für einen Benutzer: nur eigene Anschlüsse und freigegebene Räume, fremde Termine als „belegt“
    r = d["/api/reservierung"]["body"]
    raeume_mit_adresse(r)
    frei = {x["nummer"] for x in r["raeume"] if x["frei"]}
    r["admin"] = False
    r["anschluesse"] = [x for x in r["anschluesse"] if x["nummer"] == "210"]
    r["raeume"] = [{k: x[k] for k in ("art", "nummer", "name", "webinar") if k in x} for x in r["raeume"] if x["nummer"] in frei]
    r["liste"] = [x if x["absender"] == "210" else {k: x[k] for k in ("raum", "beginn", "ende")} for x in r["liste"] if x["raum"] in frei]
    u = d["/api/user"]["body"]
    u["user"] = {"admin": False, "email": "anna.berger@" + FIRMA, "name": "Anna Berger", "provider": "oidc"}
    msgs = [
        (JETZT - 2 * 3600, "INBOX", "Kanzlei Lindner", "+493023125902", 41),
        (JETZT - 26 * 3600, "INBOX", "", "+4915112345678", 18),
        (JETZT - 3 * TAG, "Old", "Druckerei Hahn", "+493023125903", 33),
    ]
    for b in u["voicemail"]:
        liste = msgs if b["number"] == "210" else [(JETZT - 5 * 3600, "INBOX", "Bäckerei Sonnenschein", "+493023125905", 27)]
        b["messages"] = [{"time": t, "folder": f, "file": f"m{i}", "caller_name": n, "caller": c, "duration": s,
                          "audio": True, "video": c == "+4915112345678"} for i, (t, f, n, c, s) in enumerate(liste)]
        b["new"] = sum(1 for m in b["messages"] if m["folder"] == "INBOX")
    for p in u["postfaecher"]:
        p["direkt"] = "voicemail.anna.berger@" + FIRMA if p["nummer"] == "210" else ""
    u["recordings"] = [
        {"id": "r1", "start": JETZT - 4 * 3600, "direction": "in", "internal": "210", "external": "+493023125904",
         "duration": 312, "transcript": "Nordlicht: Guten Tag, hier Nordlicht, es geht um die Wartung am Donnerstag.\n"
         "Anna Berger: Ja, Donnerstag ab 14 Uhr passt uns gut.\nNordlicht: Prima, dann bis Donnerstag."},
        {"id": "r2", "start": JETZT - 2 * TAG, "direction": "out", "internal": "210", "external": "+493023125902",
         "duration": 145, "transcript_status": "pending"},
    ]
    u["fax"]["numbers"] = [{"number": "290", "name": "Fax Büro"}]
    u["fax"]["received"] = [{"id": "f1", "time": JETZT - 6 * 3600, "caller": "+493023125903", "pages": 2,
                             "status": "SUCCESS", "pdf": True}]
    u["fax"]["sent"] = [{"id": "s1", "time": JETZT - TAG, "to": "+493023125902", "file": "Angebot-2026-118.pdf",
                         "pages": 3, "sent": 3, "status": "SUCCESS", "pdf": True}]
    for e in u["phonebook"]:
        e["calls"], e["answered"], e["last"] = 4, 3, JETZT - 2 * TAG
    return d


# ------------------------------------------------------------------ statische Dateien

def pfade(text: str) -> str:
    """Absolute Pfade der Oberfläche auf die Demo umbiegen (Seiten liegen eine Ebene tief)."""
    text = text.replace("/login/kennwort.js", "/static/kennwort.js").replace("/login/i18n.js", "/static/i18n.js")
    text = text.replace("`/api/cisco/medien/bild/", "`../bilder/")
    text = text.replace("`/api/voicemail-ansagen/probe/${s.id}`", "`../static/hoerproben/${s.id}.mp3`")
    text = text.replace("`/api/plugin/tuer/${encodeURIComponent(b.dataset.bild)}/bild?${Date.now()}`", '"../bilder/tuer.svg"')
    text = text.replace("location.href = `/api/reservierung/", "void `/api/reservierung/")     # Kalendereintrag nach dem Anlegen
    text = text.replace('esc(a.wert) : "unterdrückt"}', 'esc(a.wert) : window.T("unterdrückt")}')
    # vorgeschlagener Text der Aufzeichnungsansage: steht in einem Eingabefeld, das i18n.js nicht übersetzt
    text = re.sub(r'const DEFAULT_NOTICE = ("[^"]+");', r'const DEFAULT_NOTICE = window.demoText(\1);', text)
    text = text.replace("location.href = b.dataset.link;", 'demoHinweis("Den Assistenten gibt es in der Demo nicht.");')
    text = re.sub(r'(["\'`])/static/', r"\1../static/", text)
    text = re.sub(r'href="/logout"', 'href="../"', text)
    text = re.sub(r'(["\'`])/me(["\'`])', r"\1../benutzer/\2", text)
    return text


KOPF = """<link rel="stylesheet" href="../demo.css">
<script src="../daten-{seite}.js"></script>
<script src="../daten-englisch.js"></script>
<script src="../demo-api.js"></script>
"""


def seite(name: str, ziel: str, titel: str) -> None:
    # wie anlage_asterisk.index() und portal.user_page(): Kopf aus index.html, Rumpf aus der eigenen Datei
    rumpf = {"verwaltung": "anlage", "benutzer": "user"}[name]
    html = pfade((REPO / "static" / "index.html").read_text().split("</head>", 1)[0] + "</head>\n"
                 + (REPO / "static" / f"{rumpf}.html").read_text())
    html = re.sub(r"<title>[^<]*</title>", f"<title>{titel}</title>", html)
    html = html.replace('href="/"', 'href="../verwaltung/"')
    html = html.replace("<head>", "<head>\n" + KOPF.format(seite=name), 1)
    html = re.sub(r'(<script src="\.\./[^"?]+\.js|<link rel="stylesheet" href="\.\./[^"?]+\.css)"', rf'\1?v={JETZT}"', html)     # nie Altes aus dem Cache
    # Plugins wie plugins.seite(): die Demo zeigt den Türöffner
    m = json.loads((REPO / "plugins" / "tuer" / "plugin.json").read_text())
    html = html.replace("<!-- PLUGIN-TABS -->", f'<section class="tab-panel" id="tab-plugin-tuer" data-label="{m["tab"]}"><section class="card" '
                        f'id="plugin-tuer-card" data-suche="{m["suche"]}" data-titel="{m["name"]}"></section></section>')
    html = html.replace("<!-- PLUGIN-SKRIPTE -->", f'<script src="../static/plugin/tuer/tuer.js?v={JETZT}"></script>')
    (ZIEL / ziel).mkdir(parents=True, exist_ok=True)
    (ZIEL / ziel / "index.html").write_text(html)


def sprache() -> None:
    """i18n.js ohne Server: Sprache aus der Adresse (?lang=en) statt Cookie, Wörterbuch mit den Texten der Demo"""
    js = (REPO / "static" / "i18n.js").read_text()
    for alt, neu in (
            ('(document.cookie.match(/(?:^|; )telrise_sprache=([a-z-]+)/i) || [])[1]', "window.DEMO_SPRACHE"),
            ("document.cookie = `telrise_sprache=${s}; path=/; max-age=31536000; samesite=lax`;\n    location.reload();",
             "window.demoSprache(s);"),
            ("`/login/sprachen/${sprache}.json", "`../static/sprachen/${sprache}.json")):
        if js.count(alt) != 1:
            raise SystemExit(f"i18n.js hat sich geändert, nicht gefunden: {alt[:60]}")
        js = js.replace(alt, neu)
    woerter = json.loads((REPO / "static" / "sprachen" / "en.json").read_text())
    demo = json.loads((Path(__file__).resolve().parent / "demo_englisch.json").read_text())
    woerter.update(demo["oberflaeche"])
    (ZIEL / "static" / "i18n.js").write_text(
        'window.TELRISE_SPRACHEN = {"de": "Deutsch", "en": "English"}; window.TELRISE_SPRACHEN_STAND = ' + str(JETZT) + ";\n" + js)
    (ZIEL / "static" / "sprachen").mkdir()
    (ZIEL / "static" / "sprachen" / "en.json").write_text(json.dumps(woerter, ensure_ascii=False, separators=(",", ":")))
    (ZIEL / "daten-englisch.js").write_text(
        "// Englische Beispieldaten, aus website/werkzeug/demo_englisch.json\nwindow.DEMO_EN = "
        + json.dumps({k: demo[k] for k in ("daten", "teile")}, ensure_ascii=False, separators=(",", ":")) + ";\n")


LEISTE = ["Telrise Demo", "Fiktive Daten · Änderungen werden nicht gespeichert", "Ansicht Administrator", "Ansicht Benutzer", "Softphone", "Webinar", "Zur Produktseite"]


def app() -> None:
    """Ansicht Softphone (demo-app.*): Texte englisch aus der App, der Rest aus demo_englisch.json ("app")"""
    hier = Path(__file__).resolve().parent
    js = (hier / "demo-app.js").read_text()
    demo = json.loads((hier / "demo_englisch.json").read_text())
    app_texte = json.loads((REPO / "softphone" / "Shared" / "Localizable.xcstrings").read_text())["strings"]
    en, fehlt = {}, []
    for t in dict.fromkeys(re.findall(r'\bT\("([^"]+)"', js.split("(() => {", 1)[1]) + LEISTE):
        e = app_texte.get(t, {}).get("localizations", {}).get("en", {}).get("stringUnit", {}).get("value")
        e = demo["app"].get(t) or e or demo["oberflaeche"].get(t) or demo["daten"].get(t)
        if e:
            en[t] = e
        else:
            fehlt.append(t)
    if fehlt:
        raise SystemExit("Ohne Übersetzung (demo_englisch.json, app):\n" + json.dumps(fehlt, ensure_ascii=False, indent=1))
    (ZIEL / "daten-app.js").write_text("// Texte der Ansicht Softphone, erzeugt von website/werkzeug/demo_bauen.py\nwindow.DEMO_APP_EN = "
                                       + json.dumps(en, ensure_ascii=False, separators=(",", ":")) + ";\n")
    (ZIEL / "app.js").write_text(js)
    shutil.copy(hier / "demo-app.css", ZIEL / "app.css")
    (ZIEL / "app").mkdir()
    (ZIEL / "app" / "index.html").write_text(re.sub(r'((?:src|href)="\.\./[^"?/]+\.(?:js|css))"', rf'\1?v={JETZT}"', (hier / "demo-app.html").read_text()))


def webinar() -> None:
    """Teilnehmerseite eines Webinars: die echte Seite (static/webinar/), die Brücke stellt demo-webinar.js nach"""
    hier, ziel = Path(__file__).resolve().parent, ZIEL / "webinar"
    js, texte = (hier / "demo-webinar.js").read_text(), json.loads((hier / "demo_englisch.json").read_text())
    alle = dict.fromkeys(re.findall(r'\bT\("([^"]+)"', js) + LEISTE)
    en = {t: texte["webinar"].get(t) or texte["oberflaeche"].get(t) or texte["daten"].get(t) for t in alle}
    if fehlt := [t for t, e in en.items() if not e]:
        raise SystemExit("Ohne Übersetzung (demo_englisch.json, webinar):\n" + json.dumps(fehlt, ensure_ascii=False, indent=1))
    shutil.rmtree(ZIEL / "static" / "webinar", ignore_errors=True)
    ziel.mkdir()
    seite_js = (REPO / "static" / "webinar" / "seite.js").read_text()
    for alt, neu in (('!navigator.language.toLowerCase().startsWith("de")', 'window.DEMO_SPRACHE === "en"'),
                     ('localStorage.setItem("webinar-name", $("name").value);', "")):          # in der Demo nichts merken
        if seite_js.count(alt) != 1:
            raise SystemExit(f"webinar/seite.js hat sich geändert, nicht gefunden: {alt}")
        seite_js = seite_js.replace(alt, neu)
    (ziel / "seite.js").write_text(seite_js)
    shutil.copy(REPO / "static" / "webinar" / "ton.js", ziel)
    (ziel / "demo.js").write_text("window.DEMO_WEBINAR_EN = " + json.dumps(en, ensure_ascii=False, separators=(",", ":")) + ";\n" + js)
    html = (REPO / "static" / "webinar" / "seite.html").read_text()
    kopf = f'<link rel="icon" href="../../favicon.png"><link rel="stylesheet" href="../demo.css?v={JETZT}">\n<script src="../demo-api.js?v={JETZT}"></script><script src="demo.js?v={JETZT}"></script>\n</head>'
    for alt, neu in (("</head>", kopf), ('src="seite.js"', f'src="seite.js?v={JETZT}"'), ("<title>Webinar</title>", "<title>Telrise Demo – Webinar</title>")):
        if html.count(alt) != 1:
            raise SystemExit(f"webinar/seite.html hat sich geändert, nicht gefunden: {alt}")
        html = html.replace(alt, neu)
    (ziel / "index.html").write_text(html)


def main() -> None:
    if ZIEL.exists():
        shutil.rmtree(ZIEL)
    (ZIEL / "static").mkdir(parents=True)
    for f in (REPO / "static").glob("*.js"):
        (ZIEL / "static" / f.name).write_text(pfade(f.read_text()))
    (ZIEL / "static" / "plugin" / "tuer").mkdir(parents=True)
    (ZIEL / "static" / "plugin" / "tuer" / "tuer.js").write_text(pfade((REPO / "plugins" / "tuer" / "static" / "tuer.js").read_text()))
    shutil.copytree(QUELLE / "bilder", ZIEL / "bilder")
    shutil.copy(Path(__file__).resolve().parent / "tuer.svg", ZIEL / "bilder")
    shutil.copytree(REPO / "static" / "hoerproben", ZIEL / "static" / "hoerproben")
    for f in (REPO / "static").glob("*.html"):
        (ZIEL / "static" / f.name).write_text(pfade(f.read_text()))

    for name, aufbereiten in (("verwaltung", verwaltung), ("benutzer", benutzer)):
        daten = aufbereiten(json.loads((QUELLE / f"{name}.json").read_text()))
        (ZIEL / f"daten-{name}.js").write_text(
            "// Demo-Daten (fiktiv), erzeugt von website/werkzeug/demo_bauen.py\nwindow.DEMO_STAND = " + str(JETZT) + ";\nwindow.DEMO_DATEN = "
            + json.dumps(daten, ensure_ascii=False, separators=(",", ":")) + ";\n")
    sprache()
    seite("verwaltung", "verwaltung", "Telrise Demo – Verwaltung")
    seite("benutzer", "benutzer", "Telrise Demo – Mein Telefon")
    app()
    webinar()
    for f in ("demo-api.js", "demo.css"):
        shutil.copy(Path(__file__).resolve().parent / f, ZIEL / f)
    print("Demo gebaut:", ZIEL)


if __name__ == "__main__":
    main()
