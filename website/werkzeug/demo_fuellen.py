#!/usr/bin/env python3
"""Füllt eine lokale Telrise-Instanz (ANLAGE=asterisk, TELRISE_ANMELDUNG=offen) mit erfundenen Demo-Daten.

Firma, Namen und Rufnummern sind erfunden. Rufnummern aus 030 23125 xxx (für Film und Fernsehen reserviert).
Aufruf: python3 demo_fuellen.py http://127.0.0.1:18080
"""
import json
import sys
import urllib.request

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
    ("270", "Besprechungsraum", None), ("280", "Lager", None),
]
for nr, name, rn in anschluesse:
    b = {"neu": True, "name": name, "standort": 1}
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
print("fertig")
