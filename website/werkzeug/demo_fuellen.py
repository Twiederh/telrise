#!/usr/bin/env python3
"""Füllt eine lokale Telrise-Instanz (ANLAGE=asterisk, TELRISE_ANMELDUNG=offen) mit erfundenen Demo-Daten.

Firma, Namen und Rufnummern sind erfunden. Rufnummern aus 030 23125 xxx (für Film und Fernsehen reserviert).
Aufruf: python3 demo_fuellen.py http://127.0.0.1:18080
"""
import json
import subprocess
import sys
import time
import urllib.request
import uuid

BASIS = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:18080"
VW = "+493023125"


def rufe(methode, pfad, daten=None, still=False):
    req = urllib.request.Request(BASIS + pfad, method=methode,
                                 data=None if daten is None else json.dumps(daten).encode(),
                                 headers={"Content-Type": "application/json", "X-Telrise-Request": "1"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        text = e.read().decode(errors="replace")[:300]
        if not still:
            print(f"{methode} {pfad}: {e.code} {text}")
        return None


# Leitungen
rufe("PUT", "/api/anlage/leitung/neu", {"neu": True, "art": "siptrunk", "name": "Hauptanschluss (SIP-Trunk)",
     "standort": 1, "host": "sip.beispiel-carrier.de", "benutzer": "k123456t0", "kennwort": "demo-geheim",
     "rufnummern": [f"{VW}{n}" for n in ("100", "200", "210", "220", "230", "240", "250", "260", "300", "310", "400", "500")]})
rufe("PUT", "/api/anlage/leitung/neu", {"neu": True, "art": "fritzbox", "name": "Fritz!Box Zweigstelle",
     "standort": 1, "host": "192.168.178.1", "benutzer": "telrise", "kennwort": "demo-geheim"})
rufe("PUT", "/api/anlage/standort/1", {"name": "Berlin-Mitte", "vorwahl": "030", "notruf_leitung": 1})

anschluesse = [
    ("210", "Anna Berger", "210"), ("220", "Jonas Keller", "220"), ("230", "Mira Schneider", "230"),
    ("240", "Lukas Hoffmann", "240"), ("250", "Empfang", "250"), ("260", "Sophie Wagner", "260"),
    ("270", "Besprechungsraum", None), ("280", "Haustür", None),
]
for nr, name, rn in anschluesse:
    b = {"neu": True, "name": name, "standort": 1}
    if rn and nr != "250":
        b["email"] = name.lower().replace(" ", ".") + "@muster-partner.example"
    if rn:
        b |= {"rufnummer": f"{VW}{rn}", "leitung": 1}
    rufe("PUT", f"/api/anlage/anschluss/{nr}", b)

rufe("PUT", "/api/anlage/gruppe/200", {"neu": True, "name": "Zentrale", "mitglieder": ["250", "210", "220"], "sekunden": 25})
rufe("PUT", "/api/anlage/gruppe/300", {"neu": True, "name": "Support", "mitglieder": ["230", "240", "260"], "sekunden": 30})

rufe("PUT", "/api/anlage/konferenz/neu", {"name": "Team-Besprechung", "number": "800", "pin": "4711", "mpin": "0815",
                                         "max": 10, "music": "default", "announce": True})
rufe("PUT", "/api/anlage/konferenz/neu", {"name": "Kundentermine", "number": "801", "pin": "", "mpin": "", "max": 6,
                                         "music": "", "announce": True})

rufe("PUT", "/api/anlage/menue/neu", {
    "name": "Begrüßung", "number": "900", "timeout": 5, "repeats": 2, "direct": True, "sprache": True, "namen": True,
    "tts": {"text": "Willkommen bei Muster und Partner. Für den Vertrieb drücken Sie die 1, für den Support die 2, "
                    "für die Buchhaltung die 3. Oder sagen Sie einfach den Namen Ihres Ansprechpartners.",
            "voice": "de_DE-thorsten-medium", "speed": 1.0},
    "keys": {"1": {"action": "dial", "target": "200", "stichworte": ["vertrieb", "verkauf"]},
             "2": {"action": "dial", "target": "300", "stichworte": ["support", "technik"]},
             "3": {"action": "dial", "target": "260", "stichworte": ["buchhaltung", "rechnung"]},
             "9": {"action": "repeat"}},
    "on_timeout": {"action": "dial", "target": "200"}, "on_invalid": {"action": "hangup"}})

rufe("PUT", "/api/anlage/fax/290", {"neu": True, "name": "Fax Büro", "mail": "fax@muster-partner.example",
                                     "rufnummer": f"{VW}500", "leitung": 1})

for e164, ziel in (("100", "900"), ("200", "200"), ("300", "300"), ("310", "801"), ("400", "800")):
    rufe("PUT", f"/api/anlage/rufnummer/{VW}{e164}", {"neu": True, "leitung": 1, "ziel": ziel})

for nr in ("210", "220", "230", "240", "250", "260", "200", "300"):
    rufe("PUT", f"/api/anlage/postfach/{nr}", {"eingeschaltet": True, "pin": "1357", "email": "", "sekunden": 25}, still=True)

# Geräte: Tischtelefone und Apps
geraete = [("SEPA0B1C2D3E4F5", "telefon", "210", {"modell": "8845", "typ": "8845", "mac": "A0B1C2D3E4F5", "port": 1,
                                                    "leitungen": [{"nummer": "210"}]}),
           ("SEP00AABB01C2D3", "telefon", "220", {"modell": "8845", "typ": "8865", "mac": "00AABB01C2D3", "port": 1,
                                                  "leitungen": [{"nummer": "220"}]}),
           ("SEP0C1D2E3F4A5B", "telefon", "250", {"modell": "8845", "typ": "8851", "mac": "0C1D2E3F4A5B", "port": 1,
                                                  "leitungen": [{"nummer": "250"}]}),
           ("SEP00112233A945", "telefon", "260", {"modell": "8945", "mac": "00112233A945"}),
           ("SEP00112233A965", "telefon", "240", {"modell": "7965", "typ": "7965", "mac": "00112233A965"}),
           ("SEP00112233A901", "telefon", "230", {"modell": "6901", "typ": "6901", "mac": "00112233A901"}),
           ("WebexBoard", "telefon", "270", {"modell": "webexboard", "mac": "00112233AB55"}),
           ("JabberAnna", "telefon", "210", {"modell": "jabber"}),
           ("Gigaset230", "telefon", "230", None), ("Konferenz270", "telefon", "270", None),
           ("MOBanna", "app", "210", None), ("MOBjonas", "app", "220", None), ("MOBmira", "app", "230", None),
           ("MOBlukas", "app", "240", None), ("MOBsophie", "app", "260", None), ("MACanna", "app", "210", None)]
for name, art, nr, cisco in geraete:
    b = {"name": name, "dn": nr, "art": art}
    if cisco:
        b["cisco"] = cisco
    if rufe("POST", "/api/phoneapp/mobiles", b, still=True) is None and cisco:
        b.pop("cisco")
        rufe("POST", "/api/phoneapp/mobiles", b)

# Benutzer
for mail, nums in (("anna.berger@muster-partner.example", ["210"]), ("jonas.keller@muster-partner.example", ["220"]),
                   ("mira.schneider@muster-partner.example", ["230"]), ("lukas.hoffmann@muster-partner.example", ["240"]),
                   ("sophie.wagner@muster-partner.example", ["260"]), ("empfang@muster-partner.example", ["250", "200"])):
    rufe("PUT", f"/api/users/{mail}", {"numbers": nums})

# Telefonbuch
for name, nr in (("Stadtwerke Berlin Kundenservice", "+493023125901"), ("Kanzlei Lindner", "+493023125902"),
                 ("Druckerei Hahn", "+493023125903"), ("IT-Dienstleister Nordlicht", "+493023125904"),
                 ("Bäckerei Sonnenschein", "+493023125905")):
    rufe("POST", "/api/phonebook/entries", {"name": name, "number": nr, "numbers": [{"type": "work", "number": nr}]},
         still=True)

rufe("PUT", "/api/chat", {"tage": 90})


def ffmpeg(*args) -> bytes:
    return subprocess.run(["docker", "exec", "telrise-demo-quelle", "ffmpeg", "-v", "error", *args, "-"], capture_output=True, check=True).stdout


def hochladen(pfad, name, dateiname, daten):
    grenze = uuid.uuid4().hex
    rumpf = (f'--{grenze}\r\nContent-Disposition: form-data; name="name"\r\n\r\n{name}\r\n--{grenze}\r\nContent-Disposition: form-data; '
             f'name="file"; filename="{dateiname}"\r\nContent-Type: application/octet-stream\r\n\r\n').encode() + daten + f"\r\n--{grenze}--\r\n".encode()
    req = urllib.request.Request(BASIS + pfad, method="POST", data=rumpf, headers={
        "Content-Type": f"multipart/form-data; boundary={grenze}", "X-Telrise-Request": "1"})
    try:
        return json.loads(urllib.request.urlopen(req, timeout=60).read())
    except urllib.error.HTTPError as e:
        print(f"{pfad} {name}: {e.code} {e.read().decode(errors='replace')[:200]}")


# Klingeltöne (erzeugte Töne) und Hintergrundbilder (Farbverläufe)
for name, f1, f2 in (("Zweiklang", 659, 523), ("Büro leise", 440, 554), ("Aufsteigend", 392, 784)):
    hochladen("/api/cisco/klingelton", name, "ton.wav", ffmpeg(
        "-f", "lavfi", "-i", f"sine={f1}:d=1", "-f", "lavfi", "-i", f"sine={f2}:d=1", "-filter_complex", "concat=n=2:v=0:a=1", "-f", "wav"))
for name, c0, c1 in (("Nachtblau", "0x0f2a4a", "0x1f6feb"), ("Waldgruen", "0x0b3d2e", "0x6fbf73"), ("Abendrot", "0x5b1a3a", "0xf0935a")):
    hochladen("/api/cisco/hintergrund", name, "bild.png", ffmpeg(
        "-f", "lavfi", "-i", f"gradients=s=800x480:c0={c0}:c1={c1}:x0=0:y0=0:x1=800:y1=480", "-frames:v", "1", "-f", "image2pipe", "-c:v", "png"))

# Wartemusik und Warteschlange
musik = rufe("POST", "/api/queues/music", {"name": "Ruhig"})
if musik:
    hochladen(f"/api/queues/music/{musik['id']}/files", "Klaviermusik", "Klaviermusik.wav", ffmpeg("-f", "lavfi", "-i", "sine=330:d=95", "-f", "wav"))
    rufe("POST", "/api/queues", {"name": "Hotline", "number": "700", "strategy": "leastrecent", "members": ["230", "240", "260"],
                                  "music": musik["id"], "ring": 15, "retry": 3, "maxwait": 180, "announce": True, "frei": True,
                                  "fallback": {"action": "voicemail", "target": "300"}})

# Videokonferenz-Räume, Reservierungen
rufe("PUT", "/api/videokonferenz", {"raeume": [
    {"number": "810", "name": "Besprechung", "adresse": "besprechung", "domain": "", "warteraum": True},
    {"number": "811", "name": "Kundenberatung", "adresse": "beratung", "domain": "", "warteraum": True}]})
rufe("PUT", "/api/reservierung/raeume", {"raeume": ["801", "810", "811"]})
heute = time.time() // 86400 * 86400
for tage, stunde, dauer, raum, titel, anwahl, von in (
        (1, 9, 1, "810", "Projektstart Neubau", ["210", "240", "+493023125904"], "210"),
        (2, 13, 1.5, "801", "Angebot Druckerei Hahn", ["220", "+493023125903"], "220"),
        (6, 8, 1, "800", "Wochenrunde", ["210", "220", "230", "240", "260"], "210")):
    b = heute + tage * 86400 + stunde * 3600
    rufe("POST", "/api/reservierung", {"raum": raum, "titel": titel, "anwahl": anwahl, "absender": von,
                                       "beginn": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(b)),
                                       "ende": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(b + dauer * 3600))})
for nr in ("210", "240"):
    rufe("PUT", f"/api/reservierung/auto/{nr}", {"an": True})

# KI-Empfang mit eigener Begrüßung für die Türklingel
rufe("PUT", "/api/ki", {
    "an": True, "nummer": "890", "modell": "openai", "gleichzeitig": 2, "schluessel_openai": "demo",
    "begruessung": "Guten Tag, Muster und Partner, mit wem darf ich Sie verbinden?",
    "anweisung": "Freundlich und kurz. Bei Rechnungsfragen an Sophie verbinden.",
    "personen": [{"name": "Anna", "anschluss": "210", "ankuendigen": True}, {"name": "Jonas", "anschluss": "220", "ankuendigen": True},
                 {"name": "Sophie", "anschluss": "260", "ankuendigen": True}],
    "liste": [{"nummer": "+493023125902", "name": "Kanzlei Lindner", "person": "Anna", "ziel": "handy", "nachts": True}],
    "anrufer": [{"nummer": "280", "name": "Türklingel", "personen": ["Anna", "Jonas"], "alle": True, "nachts": False,
                 "begruessung": "Hallo, zu wem möchten Sie?",
                 "anweisung": "Du sprichst über die Türklingel. Frag nur, zu wem der Besucher möchte."}],
    "nacht": {"an": True, "werktag": ["18:00", "08:00"], "wochenende": ["00:00", "23:59"]}, "rueckfall_person": "Anna"})

# Assistenz: Anna (Chefin) mit KI-Assistent und Empfang, Jonas mit Personen reihum
rufe("PUT", "/api/assistenz/210", {"ki": True, "personen": ["250", "260"], "aus": ["260"], "darf": ["250"], "sekunden": 20, "buch": False,
     "durch": [{"nummer": "+493023125902", "name": "Kanzlei Lindner"}, {"nummer": "240", "name": "Lukas Hoffmann"}]})
rufe("PUT", "/api/assistenz/220", {"ki": False, "personen": ["250", "230"], "sekunden": 15, "buch": True, "wann": ["besetzt"]})
rufe("PUT", "/api/ki/mein/210", {"begruessung": "Guten Tag, hier ist der digitale Assistent von Anna Berger."}, still=True)

# Benutzervorlagen
v = rufe("POST", "/api/benutzervorlagen", {"name": "Büro", "standard": True, "merkmale": [
    "besetztanzeige", "assistenz", "reservierung", "outlook", "aufzeichnungen", "fax", "faxapi", "kurzwahl", "telefone", "medien", "eigenbuch", "telefonbuch"]})
v = rufe("POST", "/api/benutzervorlagen", {"name": "Empfang", "merkmale": ["besetztanzeige", "kurzwahl", "telefone", "telefonbuch"]})
if v:
    rufe("PUT", "/api/users/empfang@muster-partner.example/vorlage", {"vorlage": v["id"]})

# Rufumleitungen, Anrufer sperren
rufe("PUT", "/api/umleitung/220", {"keine": "voicemail", "sekunden": 20})
rufe("PUT", "/api/umleitung/210", {"besetzt": "assistenz", "keine": "assistenz", "sekunden": 25})
rufe("PUT", "/api/umleitung/280", {"recht": "intern"})
rufe("PUT", "/api/anrufsperre", {"auto": True, "anzahl": 10, "minuten": 10, "dauer": 60, "anonym": "ki", "fern": "ausland"})
rufe("POST", "/api/anrufsperre/liste", {"wert": "0900*", "name": "Sondernummern"})
rufe("POST", "/api/anrufsperre/liste", {"wert": "+493023125999", "name": "Werbeanrufe"})
rufe("POST", "/api/anrufsperre/frei", {"wert": "+493023125902", "name": "Kanzlei Lindner"})

# Türöffner: Türklingel 280 mit Schloss in Home Assistant
rufe("PUT", "/api/plugins/tuer", {"an": True})
rufe("PUT", "/api/plugin/tuer/", {"ha_url": "http://homeassistant.local:8123", "ha_token": "demo", "tueren": [
    {"name": "Haustür", "nummer": "280", "entitaet": "lock.haustuer", "bild_url": "https://192.168.10.90/snapshot/view0.jpg",
     "bild_user": "telrise", "bild_kennwort_neu": "demo", "seite": "ohne_video", "code": True}]})

# Beistellmodul am 8865
rufe("PUT", "/api/cisco/modul/SEP00AABB01C2D3", {"art": "BEKEM", "anzahl": 1})
rufe("PUT", "/api/cisco/belegung/SEP00AABB01C2D3", {"modul": [
    {"taste": 11 + i, "art": "blf_holen", "number": n, "label": l} for i, (n, l) in enumerate(
        (("210", "Anna Berger"), ("230", "Mira Schneider"), ("240", "Lukas Hoffmann"), ("260", "Sophie Wagner"), ("270", "Besprechung")))]})

# Phone-Button-Template für den Empfang: Leitungen, Kollegen und Türöffner
t = rufe("POST", "/api/cisco/tasten", {"name": "Empfang"})
if t:
    arten = ("leitung", "leitung", "kurzwahl", "leer", "tuer", "blf_holen", "blf_holen", "blf_holen", "blf_holen")
    rufe("PUT", f"/api/cisco/tasten/{t['id']}", {"name": "Empfang", "standard": False, "tasten": [{"art": x} for x in arten],
                                                 "telefone": ["SEP0C1D2E3F4A5B"]})
    rufe("PUT", "/api/cisco/belegung/SEP0C1D2E3F4A5B", {"leitungen": [], "speed": [
        {"taste": 3, "number": "+493023125904", "label": "Nordlicht"}, {"taste": 6, "number": "210", "label": "Anna Berger"},
        {"taste": 7, "number": "220", "label": "Jonas Keller"}, {"taste": 8, "number": "230", "label": "Mira Schneider"},
        {"taste": 9, "number": "260", "label": "Sophie Wagner"}]})

# Voicemail-Ansagen: neue Stimme, eigener Text für die Zentrale
stimmen = (rufe("GET", "/api/voicemail-ansagen") or {}).get("stimmen")
if stimmen:
    rufe("PUT", "/api/voicemail-ansagen", {"stimme": stimmen[0]["id"], "texte": {
        "200": "Guten Tag, hier ist Muster und Partner. Wir sind montags bis freitags von 8 bis 17 Uhr für Sie da. Bitte hinterlassen Sie uns eine Nachricht."}})
print("fertig")
