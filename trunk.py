"""
trunk.py - Leitungen der Anbieter vor der CME (Kern ohne Flask)

Die Anbieter enden an Kamailio, die CME bekommt die Anrufe über einen Trunk (HOST_IP:5065) als E.164.
Abgehend wählt Kamailio die Leitung nach der Absendernummer. Dieses Modul prüft das DB-Dokument `trunk`
und erzeugt die Dateien für Kamailio (`trunk` → htable tk, `trunk-uacreg` → Tabellen uacreg und trunk_auth).
Kennwörter stehen im Dokument nur verschlüsselt (geheim.Geheim), im Klartext nur in `trunk-uacreg`.
"""

from __future__ import annotations

import re

import waehlplan

TRANSPORTE = ("udp", "tcp")
FORMATE = ("plus", "ohneplus", "nullnull", "national")
GERUFEN = ("ruri", "to", "fest")
ABSENDER = ("from", "pai", "ppi")
LEITUNG_PORT = 5080

_NUMMER = re.compile(r"\+49[1-9][0-9]{3,14}")
_BLOCK = re.compile(r"\+49[1-9][0-9]{2,13}X")
_HOST = re.compile(r"(?=.{1,253}$)[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*")
_IPV4 = re.compile(r"(25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])(\.(25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])){3}")
_TOKEN = re.compile(r"[A-Za-z0-9._+-]{1,64}")


class TrunkFehler(ValueError):
    pass


def normal(nr: str, vorwahl: str) -> str:
    """Nummer eines Anrufers oder Ziels als E.164; was keine Nummer ist (anonymous), bleibt unverändert."""
    nr = (nr or "").strip()
    if not re.fullmatch(r"\+?[0-9]+", nr):
        return nr
    return waehlplan.e164(nr, vorwahl) or nr


def zum_anbieter(e164: str, format: str) -> str:
    """Schreibweise der Leitung; Nummern ohne + (110, 112) bleiben."""
    if not e164.startswith("+"):
        return e164
    if format == "nullnull":
        return "00" + e164[1:]
    return waehlplan.format_nummer(format, e164)


def _text(v, feld: str, pflicht=True, laenge=128) -> str:
    s = str(v if v is not None else "").strip()
    if pflicht and not s:
        raise TrunkFehler(f"{feld} fehlt.")
    if len(s) > laenge or any(c in s for c in "\t\r\n"):
        raise TrunkFehler(f"{feld} ist ungültig.")
    return s


def _leitung(r: dict, alt: dict | None, geheim) -> dict:
    name = _text(r.get("name"), "Name", laenge=60)
    server = _text(r.get("server"), f"{name}: Server").lower()
    if not _HOST.fullmatch(server):
        raise TrunkFehler(f"{name}: Server ist kein gültiger Name.")
    try:
        port = int(r.get("port") or 5060)
    except (TypeError, ValueError):
        port = 0
    if not 1 <= port <= 65535:
        raise TrunkFehler(f"{name}: Port ungültig.")
    transport = str(r.get("transport") or "udp").lower()
    if transport not in TRANSPORTE:
        raise TrunkFehler(f"{name}: Transport nur UDP oder TCP.")
    vorwahl = str(r.get("vorwahl") or "").strip()
    if not re.fullmatch(r"[1-9][0-9]{1,4}", vorwahl):
        raise TrunkFehler(f"{name}: Ortsvorwahl ohne führende 0, 2 bis 5 Ziffern (z. B. 3027).")
    fmt = r.get("format") or "plus"
    if fmt not in FORMATE:
        raise TrunkFehler(f"{name}: Nummernformat ungültig.")
    gerufen = r.get("gerufen") or "ruri"
    if gerufen not in GERUFEN:
        raise TrunkFehler(f"{name}: Gerufene Nummer ungültig.")
    absender = [a for a in ABSENDER if a in (r.get("absender") or [])]
    if not absender:
        raise TrunkFehler(f"{name}: Mindestens eine Absender-Kopfzeile wählen.")
    nummern = r.get("nummern") or []
    if isinstance(nummern, str):
        nummern = re.split(r"[\s,;]+", nummern)
    nummern = [n.strip().replace(" ", "") for n in nummern if n and n.strip()]
    if not nummern:
        raise TrunkFehler(f"{name}: Mindestens eine Rufnummer eintragen.")
    for n in nummern:
        if not (_NUMMER.fullmatch(n) or _BLOCK.fullmatch(n)):
            raise TrunkFehler(f"{name}: Rufnummer {n} ungültig (nur +49…, Block mit X am Ende).")
    if gerufen == "fest" and nummern[0].endswith("X"):
        raise TrunkFehler(f"{name}: Bei „Nur der Kontoname“ muss die erste Rufnummer eine einzelne Nummer sein.")
    adressen = r.get("adressen") or []
    if isinstance(adressen, str):
        adressen = re.split(r"[\s,;]+", adressen)
    adressen = list(dict.fromkeys(a.strip() for a in adressen if isinstance(a, str) and a.strip()))
    if len(adressen) > 20:
        raise TrunkFehler(f"{name}: Höchstens 20 weitere Adressen.")
    for a in adressen:
        if not _IPV4.fullmatch(a):
            raise TrunkFehler(f"{name}: Adresse {a} ist keine IPv4-Adresse.")
    anmeldung = bool(r.get("anmeldung"))
    benutzer = _text(r.get("benutzer"), f"{name}: Benutzer", pflicht=anmeldung)
    if benutzer and not _TOKEN.fullmatch(benutzer):
        raise TrunkFehler(f"{name}: Benutzer ungültig.")
    if "from" not in absender and not benutzer:
        raise TrunkFehler(f"{name}: Ohne „From“ beim Absender trägt der From die Kennung des Kontos: "
                          "Benutzer (Kennung) eintragen.")
    authname = _text(r.get("authname"), f"{name}: Anmeldename", pflicht=False)
    if authname and not _TOKEN.fullmatch(authname):
        raise TrunkFehler(f"{name}: Anmeldename ungültig.")
    realm = _text(r.get("realm"), f"{name}: Realm", pflicht=False)
    if realm and not _HOST.fullmatch(realm):
        raise TrunkFehler(f"{name}: Realm ungültig.")
    kennwort = r.get("kennwort") or ""
    if kennwort:
        if len(kennwort) > 128 or any(c in kennwort for c in "\t\r\n"):
            raise TrunkFehler(f"{name}: Kennwort ungültig.")
        kennwort = geheim.zu(kennwort).decode()
    elif alt:
        kennwort = alt.get("kennwort") or ""
    if anmeldung and not kennwort:
        raise TrunkFehler(f"{name}: Kennwort fehlt.")
    return {"id": int(r["id"]), "name": name, "aktiv": bool(r.get("aktiv", True)), "server": server, "port": port,
            "transport": transport, "anmeldung": anmeldung, "benutzer": benutzer, "authname": authname,
            "kennwort": kennwort, "realm": realm, "vorwahl": vorwahl, "nummern": nummern, "format": fmt,
            "gerufen": gerufen, "absender": absender, "adressen": adressen}


def pruefen(daten: dict, alt: dict | None = None, geheim=None) -> dict:
    """Normalisiertes Dokument; leeres Kennwort = altes behalten. TrunkFehler bei ungültigen Angaben."""
    if not isinstance(daten, dict):
        raise TrunkFehler("Ungültige Angaben.")
    alte = {l["id"]: l for l in (alt or {}).get("leitungen", [])}
    roh = daten.get("leitungen") or []
    if not isinstance(roh, list) or len(roh) > 20:
        raise TrunkFehler("Höchstens 20 Leitungen.")
    naechste = max([0] + [int(r["id"]) for r in roh if isinstance(r, dict) and str(r.get("id") or "").isdigit()]
                   + list(alte)) + 1
    leitungen, besitzer, namen = [], {}, set()
    for r in roh:
        if not isinstance(r, dict):
            raise TrunkFehler("Ungültige Angaben.")
        r = dict(r)
        if not str(r.get("id") or "").isdigit():
            r["id"], naechste = naechste, naechste + 1
        l = _leitung(r, alte.get(int(r["id"])), geheim)
        if l["id"] in {x["id"] for x in leitungen} or l["name"] in namen:
            raise TrunkFehler(f"Leitung {l['name']} doppelt.")
        namen.add(l["name"])
        for n in l["nummern"]:
            if n in besitzer:
                raise TrunkFehler(f"Nummer {n} gehört schon zu {besitzer[n]}.")
            besitzer[n] = l["name"]
        for a in l["adressen"]:
            if a in besitzer:
                raise TrunkFehler(f"Adresse {a} gehört schon zu {besitzer[a]}.")
            besitzer[a] = l["name"]
        leitungen.append(l)
    # Anrufe von draußen erkennt Kamailio an der Adresse des Anbieters; teilen sich aktive Leitungen einen Server,
    # unterscheidet sie nur der Contact-Benutzer der Anmeldung (tk<id>)
    for i, a in enumerate(leitungen):
        for b in leitungen[i + 1:]:
            if a["aktiv"] and b["aktiv"] and a["server"] == b["server"] and not (a["anmeldung"] and b["anmeldung"]):
                raise TrunkFehler(f"{a['name']} und {b['name']} haben den gleichen Server: Das geht nur, wenn sich "
                                  "beide anmelden (sonst ist nicht erkennbar, für welche Leitung ein Anruf ist).")
    standard = daten.get("standard")
    if standard in ("", None):
        standard = None
    else:
        try:
            standard = int(standard)
        except (TypeError, ValueError):
            standard = -1
        if standard not in {l["id"] for l in leitungen}:
            raise TrunkFehler("Standardleitung unbekannt.")
    return {"leitungen": leitungen, "standard": standard, "ablehnen": bool(daten.get("ablehnen"))}


def leitung_fuer(absender_e164: str, doc: dict) -> int | None:
    """Leitung für eine Absendernummer: einzelne Nummer vor Block, längster Block gewinnt."""
    best, laenge = None, -1
    for l in doc.get("leitungen", []):
        for n in l["nummern"]:
            if n == absender_e164:
                return l["id"]
            if n.endswith("X") and absender_e164.startswith(n[:-1]) and len(n) > laenge:
                best, laenge = l["id"], len(n)
    return best


def hauptnummer(l: dict) -> str:
    """Erste einzelne Nummer; nur Blöcke: Abfragestelle (Durchwahl 0)."""
    for n in l["nummern"]:
        if not n.endswith("X"):
            return n
    return l["nummern"][0][:-1] + "0"


def kamailio_trunk(doc: dict, adressen: dict, pub_ip: str) -> str:
    """Zeilen für passwd2htable.py --trunk (htable tk). Nur aktive Leitungen, nie ein Kennwort."""
    z = []
    for l in doc.get("leitungen", []):
        if not l["aktiv"]:
            continue
        i = l["id"]
        z.append(f"L{i} {l['server']} {l['port']} {l['transport']} {l['format']} {l['vorwahl']} {l['gerufen']} "
                 f"{','.join(l['absender'])} {l['nummern'][0] if l['gerufen'] == 'fest' else '-'} {hauptnummer(l)} "
                 f"{'-' if 'from' in l['absender'] else l['benutzer']}")   # Kennung im From
        for n in l["nummern"]:
            z.append(f"B{n[:-1]} {i}" if n.endswith("X") else f"N{n} {i}")
        for ip in sorted(set(adressen.get(i, [])) | set(l.get("adressen") or [])):
            z.append(f"A{ip} {i}")
        if l["anmeldung"]:
            z.append(f"Ktk{i} {i}")                 # Contact-Benutzer der Anmeldung (uac_reg: l_uuid)
            z.append(f"K{l['benutzer']} {i}")
        if l["kennwort"]:
            z.append(f"U{i} {l['authname'] or l['benutzer'] or '-'} {l['realm'] or '-'}")
    aktiv = {l["id"] for l in doc.get("leitungen", []) if l["aktiv"]}
    if doc.get("standard") in aktiv:
        z.append(f"S {doc['standard']}")
    if aktiv:
        # Notrufleitung: 110/112 gehen immer hinaus, auch ohne (aktive) Standardleitung
        z.append(f"F {doc['standard'] if doc.get('standard') in aktiv else next(l['id'] for l in doc['leitungen'] if l['aktiv'])}")
    if doc.get("ablehnen"):
        z.append("R 1")
    if pub_ip:
        z.append(f"P {pub_ip}")
    return "\n".join(z) + "\n"


def kamailio_uacreg(doc: dict, geheim, pub_ip: str) -> str:
    """Tab-getrennte Zeilen für passwd2htable.py --uacreg:
    l_uuid r_username r_domain realm auth_username auth_password auth_proxy expires flags reg_delay socket contact_addr.
    l_uuid = tk<id> (uac_reg nimmt sie als Benutzer im Contact). Leitungen ohne Anmeldung, aber mit Kennwort (Digest
    abgehend) mit expires 0: passwd2htable schreibt sie nur nach trunk_auth. Socket mit Platzhalter ${HOST_IP}."""
    z = []
    for l in doc.get("leitungen", []):
        if not l["aktiv"] or not l["kennwort"]:
            continue
        kennwort = geheim.auf(l["kennwort"].encode())
        if kennwort is None:
            continue
        auth = l["authname"] or l["benutzer"]
        z.append("\t".join([f"tk{l['id']}", l["benutzer"], l["server"], l["realm"], auth, kennwort,
                            f"sip:{l['server']}:{l['port']};transport={l['transport']}",
                            "600" if l["anmeldung"] else "0", "0", "0",
                            f"{l['transport']}:${{HOST_IP}}:{LEITUNG_PORT}", f"{pub_ip}:{LEITUNG_PORT}"]))
    return "\n".join(z) + ("\n" if z else "")
