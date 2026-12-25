#!/usr/bin/env python3
"""Passwörter der Apps (von telrise, phoneapp.write_flexisip_passwd) in db_text-Tabellen für Kamailio umsetzen.

Eingabe (eine Zeile je Gerät und From-Domain, erste Zeile "version:1"):
    +4930274191283@cme.local md5:<HA1 aus Anmeldename:Realm:Passwort> ; MOBiPhone
    @l TestL2 Test 23         weitere Leitung eines Cisco-Telefons: Konto Test darf auch die 23, Leitung heißt TestL2
Ausgabe im db_text-Verzeichnis (htable "ha1" und "num", Schlüssel = Anmeldename in Kleinbuchstaben):
    subs_ha1:  mobiphone -> <HA1>
    subs_num:  mobiphone -> +4930274191283, test/23 -> TestL2

Aufruf: passwd2htable.py <passwd-datei> <db_text-verzeichnis>
Exit 0 = geschrieben (oder unverändert), 1 = Eingabe fehlt/ungültig (alte Tabellen bleiben).

Mit --aliases <datei> <db_text-verzeichnis>: Adressen für Anrufe von draußen (telrise, phoneapp.write_sip_aliases)
    version:1
    <name> <rufnummer> [Anzeigename]   Anzeigename zusätzlich unter "n=<name>" (P-Asserted-Identity nach draußen),
                              Rückrichtung "r=<rufnummer>" -> <name> (Absender bei Anrufen der Apps nach draußen)
    @d <domain>               weitere Domain (Schlüssel "@d=<domain>"): name@<domain> wie name@SIP_PUBLIC_DOMAIN
    @m nur|ausser             Domain-Regel für fremde Domains (Schlüssel "@m"; fehlt bei "alle")
    @x <domain>|*.<domain>    Eintrag der Regel (Schlüssel "@x=<eintrag>", Wert 1)
    @e <name> <domain>        Domain der E-Mail-Adresse, falls nicht SIP_PUBLIC_DOMAIN (Schlüssel "e=<name>"):
                              Identität nach draußen <name>@<domain>
in die Tabelle sip_alias (htable "alias", Schlüssel = Name in Kleinbuchstaben).

Mit --trunk <datei> <db_text-verzeichnis>: Leitungen vor der CME (telrise, trunk.kamailio_trunk), Tabelle trunk
    (htable tk, Schlüssel = erstes Wort: L<id>, N<nummer>, B<präfix>, A<ip>, K<benutzer>, U<id>, S, R, P).
Mit --uacreg <datei> <db_text-verzeichnis> <HOST_IP>: Anmeldungen der Leitungen (trunk.kamailio_uacreg) in die
    db_text-Tabelle uacreg (uac_reg) und Kennwörter in trunk_auth (htable tka), beide 0600.

Mit --conf <datei> <db_text-verzeichnis>: Konferenzräume in Jitsi (telrise, jitsi.write_conf)
    version:1
    @ip 192.168.30.111          Jigasi (SIP)
    @port 5060
    8888 raum@conference.jitsi.example.de      Rufnummer an der CME -> Raum
    =team team@conference.jitsi.example.de     Name von draußen (<name>@SIP_PUBLIC_DOMAIN) -> Raum
    ~team@conference.jitsi.example.de 1         nur ohne CME: eingerichteter Raum (Warteraum -> Jigasi)
in die Tabelle conf_room (htable "conf").

Mit --callbacks <datei> <db_text-verzeichnis>: Rückruf-Kürzel für Anrufer draußen (Kamailio schreibt je neue
Zuordnung eine Zeile "... XN: *912345678 name@domain <angerufener name> <unix-zeit>" ins Protokoll,
entrypoint.sh hängt sie an <datei> an). Beim Start: Tabelle ext_callback (htable "xn") aus den Einträgen der
letzten 90 Tage (letzter gilt), <datei> wird auf diese Einträge gekürzt.
    *912345678   -> name@domain
    l*912345678  -> angerufener Name (Absender beim Rückruf)

Mit --standorte <datei> <db_text-verzeichnis>: Standorte mit Proxy (telrise, standort_proxy.kamailio_standorte)
    <id> <wg_ip>               eine Zeile je Standort, ohne Kopfzeile; fehlt die Datei: keine Standorte
    L<leitung> <id>            eine Zeile je Leitung an einem dieser Standorte
    R <id>                     gekoppelter Rand-Proxy (höchstens einer, die erste Zeile gilt)
in die Tabelle standort_wg (htable "standort"): <id> -> wg_ip, ip=<wg_ip> -> id, ln=<leitung> -> id,
rand -> wg_ip des Rands, rid -> seine id.
Ungültige Zeilen fallen weg.
"""
import os
import re
import sys
from pathlib import Path

LINE = re.compile(r"^([^@\s]+)@\S+ md5:([0-9a-f]{32}) ; ([A-Za-z0-9._-]+)$")
LEITUNG = re.compile(r"^@l ([A-Za-z0-9]+) ([A-Za-z0-9]+) (\+?[0-9]+)$")
HEADER = "key_name(str) key_type(int) value_type(int) key_value(str) expires(int)\n"


ALIAS = re.compile(r"^([A-Za-z0-9._+-]{1,64}) (\+?[0-9]{2,32})(?: ([\w .'-]{1,60}))?$")
ALIAS_DOM = re.compile(r"^@d ([a-z0-9.-]{4,200})$")   # weitere Domain: name@<domain> wie name@SIP_PUBLIC_DOMAIN
ALIAS_MODUS = re.compile(r"^@m (nur|ausser)$")   # Domain-Regel: Modus (fehlt bei "alle")
ALIAS_X = re.compile(r"^@x (?![0-9.]+$)((?:\*\.)?[a-z0-9.-]{3,253})$")   # Eintrag der Regel; nur Zeichen, keine IP
ALIAS_EMAIL = re.compile(r"^@e ([a-z0-9._+-]{1,64}) ([a-z0-9.-]{4,200})$")   # Domain der E-Mail-Adresse


def write_tables(dbdir: Path, tables) -> bool:
    dbdir.mkdir(parents=True, exist_ok=True)
    changed = False
    for table, data in tables:
        # db_text trennt Spalten mit ":" - Werte enthalten keins (HA1 hex, Rufnummer, Namen ohne ":")
        body = HEADER + "".join(f"{k}:0:0:{v}:0\n" for k, v in sorted(data.items()))
        path = dbdir / table
        if not path.exists() or path.read_text() != body:
            tmp = path.with_suffix(".tmp")
            tmp.unlink(missing_ok=True)
            with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:      # HA1 der Geräte
                f.write(body)
            tmp.replace(path)
            changed = True
    return changed


def aliases(src: Path, dbdir: Path) -> int:
    try:
        lines = src.read_text().splitlines()
    except OSError:
        lines = ["version:1"]
    if not lines or lines[0].strip() != "version:1":
        return 1
    data = {}
    for raw in lines[1:]:
        m = ALIAS.match(raw.strip())
        if m:
            data[m.group(1).lower()] = m.group(2)
            # Rückrichtung für Anrufe der Apps nach draußen: Rufnummer -> Name (erster Eintrag gilt)
            data.setdefault("r=" + m.group(2), m.group(1).lower())
            if m.group(3) and m.group(3).strip():
                data["n=" + m.group(1).lower()] = m.group(3).strip()
        m = ALIAS_DOM.match(raw.strip().lower())
        if m:
            data["@d=" + m.group(1)] = "1"
        m = ALIAS_MODUS.match(raw.strip().lower())
        if m:
            data["@m"] = m.group(1)
        m = ALIAS_X.match(raw.strip().lower())
        if m:
            data["@x=" + m.group(1)] = "1"
        m = ALIAS_EMAIL.match(raw.strip().lower())
        if m:
            data["e=" + m.group(1)] = m.group(2)
    print("changed" if write_tables(dbdir, [("sip_alias", data)]) else "unchanged")
    return 0


CONF = re.compile(r"^(@ip|@port|[0-9*#]{1,32}|=[a-z0-9._+-]{1,64}|~[a-z0-9._-]{1,100}@[a-z0-9.-]{1,100}) ([A-Za-z0-9._@-]{1,200})$")


def conf(src: Path, dbdir: Path) -> int:
    try:
        lines = src.read_text().splitlines()
    except OSError:
        lines = ["version:1"]
    if not lines or lines[0].strip() != "version:1":
        return 1
    data = {}
    for raw in lines[1:]:
        m = CONF.match(raw.strip())
        if m:
            data[m.group(1).lower()] = m.group(2)
    print("changed" if write_tables(dbdir, [("conf_room", data)]) else "unchanged")
    return 0


VIDEO = re.compile(r"^(@ziel (?:[0-9]{1,3}\.){3}[0-9]{1,3}:[0-9]{1,5}|[1-9][0-9]{1,4} 1)$")


def video(src: Path, dbdir: Path) -> int:
    """Videokonferenz-Räume (telrise: videoraeume): "@ziel ip:port" der Brücke, "<nummer> 1" je Raum → htable vk.
    Ohne @ziel bleibt die Tabelle leer (Geräte gehen dann über Asterisk, nur Ton)."""
    try:
        lines = src.read_text().splitlines()
    except OSError:
        lines = []
    data = {}
    for raw in lines:
        if VIDEO.match(raw.strip()):
            k, v = raw.strip().split(" ", 1)
            data[k] = v
    # db_text trennt Spalten mit ":", deshalb Adresse und Port der Brücke getrennt (@ip, @port)
    ziel = data.pop("@ziel", "")
    if not ziel:
        data = {}
    else:
        data["@ip"], _, data["@port"] = ziel.partition(":")
    print("changed" if write_tables(dbdir, [("video_raum", data)]) else "unchanged")
    return 0


STANDORT = re.compile(r"^([0-9]{1,9}) ((?:(?:25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])\.){3}"
                      r"(?:25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9]))$")
STANDORT_LEITUNG = re.compile(r"^L([0-9]{1,9}) ([0-9]{1,9})$")
STANDORT_RAND = re.compile(r"^R ([0-9]{1,9})$")
# Zwei Rand-Proxys: Leitungen am ersten, Adresse des aktiven, Adresse des anderen und ob er antwortet
STANDORT_PAAR = re.compile(r"^R ([0-9]{1,9}) ([0-9.]{7,15})(?: ([0-9.]{7,15}) ([01]))?$")


def standorte(src: Path, dbdir: Path) -> int:
    try:
        lines = src.read_text().splitlines()
    except OSError:
        lines = []
    data = {}
    rand = paar = None
    for raw in lines:
        m = STANDORT.match(raw.strip())
        if m:
            data[m.group(1)] = m.group(2)
            data[f"ip={m.group(2)}"] = m.group(1)
        elif m := STANDORT_LEITUNG.match(raw.strip()):
            data[f"ln={m.group(1)}"] = m.group(2)
        elif (m := STANDORT_RAND.match(raw.strip())) and rand is None:
            rand = m.group(1)
        elif (m := STANDORT_PAAR.match(raw.strip())) and paar is None:
            paar = m
    # Rand-Proxy (R1): rand = seine Tunneladresse, rid = Standort; nur mit Zeile "<id> <wg_ip>" (sonst kein Rand)
    if rand is not None and rand in data:
        data["rand"] = data[rand]
        data["rid"] = rand
    elif paar is not None and all(f"ip={a}" in data for a in (paar.group(2), paar.group(3)) if a):
        # Beide Tunneladressen gelten als der erste Rand; rand = aktiver, rand2 = anderer (nur wenn er antwortet)
        rid, aktiv, anderer, da = paar.groups()
        data.update({rid: aktiv, "rid": rid, "rand": aktiv, f"ip={aktiv}": rid})
        if anderer:
            data[f"ip={anderer}"] = rid
            if da == "1":
                data["rand2"] = anderer
    print("changed" if write_tables(dbdir, [("standort_wg", data)]) else "unchanged")
    return 0


LEITUNG_IP = re.compile(r"^((?:(?:25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])\.){3}"
                        r"(?:25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])) ([0-9]{1,9})$")


def leitungen(src: Path, dbdir: Path) -> int:
    """telrise: leitungen ("<ip> <leitung>", Leitungen ohne Anmeldung) -> Tabelle leitung_ip (htable lip, ip=<ip>)"""
    try:
        lines = src.read_text().splitlines()
    except OSError:
        lines = []
    data = {}
    for raw in lines:
        m = LEITUNG_IP.match(raw.strip())
        if m:
            data[f"ip={m.group(1)}"] = m.group(2)
    print("changed" if write_tables(dbdir, [("leitung_ip", data)]) else "unchanged")
    return 0


def partner(src: Path, dbdir: Path) -> int:
    """telrise: partner ("<ip> <schlüssel>", der andere Server bei Redundanz; "@b": in Bereitschaft, "@z <gerät>": zu ihm
    zurückschicken) -> Tabelle partner (htable partner)"""
    try:
        zeilen = src.read_text().splitlines()
    except OSError:
        zeilen = []
    m = re.fullmatch(r"([0-9]{1,3}(?:\.[0-9]{1,3}){3}) ([0-9a-f]{64})", zeilen[0].strip()) if zeilen else None
    data = {"ip": m[1], "key": m[2]} if m else {}
    if m:
        data |= {f"z={z[1].lower()}": "1" for x in zeilen[1:] if (z := re.fullmatch(r"@z ([A-Za-z0-9]+)", x.strip()))}
        data |= {"b": "1"} if "@b" in zeilen else {}
    dbdir.mkdir(parents=True, exist_ok=True)
    body = HEADER + "".join(f"{k}:0:0:{v}:0\n" for k, v in data.items())
    print("changed" if _schreiben(dbdir / "partner", body, 0o600) else "unchanged")
    return 0


CALLBACK = re.compile(r"XN: (\*9[0-9]{8}) ([a-z0-9._+%!~-]{1,64}@[a-z0-9.-]{1,200}) ([a-z0-9._+-]{1,64}) ([0-9]{9,11})\s*$")
CALLBACK_DAYS = 90


def callbacks(src: Path, dbdir: Path, now=None) -> int:
    import time
    now = time.time() if now is None else now
    try:
        lines = src.read_text(errors="replace").splitlines()
    except OSError:
        lines = []
    entries = {}
    for raw in lines:
        m = CALLBACK.search(raw)
        if m and now - int(m.group(4)) < CALLBACK_DAYS * 86400:
            entries.pop(m.group(1), None)
            entries[m.group(1)] = m.groups()
    data = {}
    for tok, addr, name, _ in entries.values():
        data[tok] = addr
        data["l" + tok] = name
    write_tables(dbdir, [("ext_callback", data)])
    body = "".join(f"XN: {' '.join(e)}\n" for e in entries.values())
    try:
        if src.exists() and src.read_text(errors="replace") != body:
            tmp = src.with_suffix(".tmp")
            tmp.write_text(body)
            tmp.replace(src)
    except OSError:
        pass
    print(len(entries))
    return 0


TRUNK_ZEILE = [re.compile(x) for x in (
    r"(L[0-9]{1,3}) ([a-z0-9.-]{1,253} [0-9]{1,5} (?:udp|tcp) (?:plus|ohneplus|nullnull|national) [0-9]{2,5} "
    r"(?:ruri|to|fest) (?:from|pai|ppi)(?:,(?:from|pai|ppi)){0,2} (?:\+[0-9]{5,17}|-) \+[0-9]{5,17}"
    r"(?: (?:[A-Za-z0-9._+-]{1,64}|-))?)",
    r"([NB]\+[0-9]{3,17}) ([0-9]{1,3})",
    r"(A[0-9]{1,3}(?:\.[0-9]{1,3}){3}) ([0-9]{1,3})",
    r"(K[A-Za-z0-9._+-]{1,64}) ([0-9]{1,3})",
    r"(U[0-9]{1,3}) ([A-Za-z0-9._+-]{1,64} (?:[a-z0-9.-]{1,253}|-))",
    r"([SF]) ([0-9]{1,3})",
    r"(R) (1)",
    r"(P) ([0-9]{1,3}(?:\.[0-9]{1,3}){3})")]
# Wie /usr/share/kamailio/dbtext/kamailio/uacreg, aber realm, auth_ha1 und auth_proxy dürfen leer sein (sonst lehnt
# db_text die ganze Tabelle ab: "null value not allowed")
UACREG_HEADER = ("id(int,auto) l_uuid(string) l_username(string) l_domain(string) r_username(string) "
                 "r_domain(string) realm(string,null) auth_username(string) auth_password(string) "
                 "auth_ha1(string,null) auth_proxy(string,null) expires(int) flags(int) reg_delay(int) "
                 "contact_addr(string) socket(string) \n")


def _esc(v: str) -> str:
    """Wert für db_text: \\ und : escapen (Kennwörter dürfen beides enthalten)"""
    return v.replace("\\", "\\\\").replace(":", "\\:")


def _schreiben(path: Path, body: str, modus=None) -> bool:
    if path.exists() and path.read_text() == body and (modus is None or path.stat().st_mode & 0o777 == modus):
        return False
    tmp = path.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, modus or 0o644)
    with os.fdopen(fd, "w") as f:
        f.write(body)
    tmp.replace(path)
    return True


def trunk(src: Path, dbdir: Path) -> int:
    """Leitungen vor der CME (telrise, trunk.kamailio_trunk) → Tabelle trunk (htable tk)"""
    try:
        lines = src.read_text().splitlines()
    except OSError:
        lines = []
    data = {}
    for raw in lines:
        for rx in TRUNK_ZEILE:
            if m := rx.fullmatch(raw.strip()):
                data[m.group(1)] = m.group(2)
                break
    print("changed" if write_tables(dbdir, [("trunk", data)]) else "unchanged")
    return 0


def uacreg(src: Path, dbdir: Path, host_ip: str) -> int:
    """Anmeldungen der Leitungen (telrise, trunk.kamailio_uacreg, Tab-getrennt) → db_text uacreg (uac_reg) und
    trunk_auth (htable tka, P<id> → Kennwort für uac_auth abgehend). Beide 0600, Kennwörter nie im Protokoll."""
    try:
        lines = src.read_text().splitlines()
    except OSError:
        lines = []
    dbdir.mkdir(parents=True, exist_ok=True)
    rows, auth = [], {}
    for raw in lines:
        f = raw.split("\t")
        if len(f) != 12 or not re.fullmatch(r"tk[0-9]{1,3}", f[0]) or not f[7].isdigit():
            continue
        uuid, user, dom, realm, authname, pw, proxy, expires, flags, delay, sock, contact = f
        auth[f"P{uuid[2:]}"] = _esc(pw)
        if expires == "0":
            continue
        sock = sock.replace("${HOST_IP}", host_ip)
        rows.append(":".join([str(len(rows) + 1)] + [_esc(x) for x in (
            uuid, user, dom, user, dom, realm, authname, pw, "", proxy, expires, flags, delay, contact, sock)]))
    a = _schreiben(dbdir / "uacreg", UACREG_HEADER + "".join(r + "\n" for r in rows), 0o600)
    b = _schreiben(dbdir / "trunk_auth", HEADER + "".join(f"{k}:0:0:{v}:0\n" for k, v in sorted(auth.items())),
                   0o600)
    print("changed" if a or b else "unchanged")
    return 0


def main() -> int:
    if sys.argv[1] == "--trunk":
        return trunk(Path(sys.argv[2]), Path(sys.argv[3]))
    if sys.argv[1] == "--uacreg":
        return uacreg(Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4])
    if sys.argv[1] == "--callbacks":
        return callbacks(Path(sys.argv[2]), Path(sys.argv[3]))
    if sys.argv[1] == "--leitungen":
        return leitungen(Path(sys.argv[2]), Path(sys.argv[3]))
    if sys.argv[1] == "--partner":
        return partner(Path(sys.argv[2]), Path(sys.argv[3]))
    if sys.argv[1] == "--standorte":
        return standorte(Path(sys.argv[2]), Path(sys.argv[3]))
    if sys.argv[1] == "--video":
        return video(Path(sys.argv[2]), Path(sys.argv[3]))
    if sys.argv[1] == "--conf":
        return conf(Path(sys.argv[2]), Path(sys.argv[3]))
    if sys.argv[1] == "--aliases":
        return aliases(Path(sys.argv[2]), Path(sys.argv[3]))
    src, dbdir = Path(sys.argv[1]), Path(sys.argv[2])
    try:
        lines = src.read_text().splitlines()
    except OSError:
        return 1
    if not lines or lines[0].strip() != "version:1":
        return 1
    ha1, num = {}, {}
    for raw in lines[1:]:
        raw = raw.strip()
        if not raw:
            continue
        if l := LEITUNG.match(raw):
            num[f"{l[2].lower()}/{l[3]}"] = l[1]
            continue
        m = LINE.match(raw)
        if not m:
            return 1
        number, h, name = m.groups()
        ha1[name.lower()] = h
        num[name.lower()] = number
    changed = write_tables(dbdir, [("subs_ha1", ha1), ("subs_num", num)])
    print("changed" if changed else "unchanged")
    return 0


if __name__ == "__main__":
    sys.exit(main())
