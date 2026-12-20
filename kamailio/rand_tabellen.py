#!/usr/bin/env python3
"""Kamailio des Rand-Proxys (KAMAILIO_ROLLE=rand): Tabellen aus den Dateien des Abrufs (WG_DATA/rand/, standort_abruf.py)
und die Konfiguration aus rand.cfg.template. Aufruf durch entrypoint.sh, die Tests (tests/test_kamailio_rand.py) nehmen
denselben Weg.

  rand_tabellen.py tabellen <rand-ordner> <tabellen-ordner> <uac-ordner> <öffentliche Adresse> [<lokale Adresse>]
      (lokal: gebundene Adresse, wenn die öffentliche nicht auf dem Rechner liegt, NAT) schreibt die db_text-Tabellen (nur bei Änderung, 0600, atomar, Änderungszeit immer neuer) und nennt je Zeile, was
      sich geändert hat: ha1, ln, lauth, dom, nb (htables) bzw. uacreg (Anmeldungen bei den Anbietern)
  rand_tabellen.py vorlage <vorlage> <ziel> [TLS] NAME=WERT ...
      füllt die Platzhalter (Dollar, Name in geschweiften Klammern); TLS: Sockets und Modul für TLS (#!define WITH_TLS)
  rand_tabellen.py anbieter <rand-ordner>
      aufgelöste IPv4-Adressen der Anbieter, eine je Zeile (fail2ban sperrt sie nie)
  rand_tabellen.py namen <rand-ordner>
      "<Realm> <Gateway-Name>" aus name.json (leer: "-")
  rand_tabellen.py zustand <rand-ordner> <ziel-datei>
      fragt Kamailio über die JSON-RPC-FIFO (uac.reg_dump, htable.get nbz tot) und schreibt den Zustand für den Abruf
      (standort_abruf.py meldet ihn der Zentrale): {"zeit", "leitungen": {"<id>": 0|1}, "notbetrieb": 0|1}. Die Antwort
      von uac.reg_dump enthält die Kennwörter der Leitungen: sie bleibt im Speicher, ausgegeben wird nur 0/1 je Leitung.

Geheimnisse (HA1 der Geräte, Zugänge der Leitungen) stehen nur in den Tabellen (0600, unter /run, nicht im Volume), nie
in der Ausgabe oder einer Befehlszeile. Klartext-Kennwörter der Geräte gibt es am Rand nicht (nur HA1).

Tabellen:
  ha1   <gerät klein> -> HA1                   num   <gerät klein> -> Nummer (wie passwd2htable.py an der Zentrale)
  ln    <Kürzel> -> Leitung; i:<Leitung> -> Kürzel; q:<IP> -> Leitung; q:<IP>:<Leitung> -> 1 (Adressen des Anbieters)
  lauth u:<Leitung> -> Benutzer, p:<Leitung> -> Kennwort, z:<Leitung> -> host:port[;transport=tcp] (Ziel der Leitung),
        r:<Leitung> -> Benutzer escaped für die R-URI zur Zentrale (wie contact_user; fehlt: Kürzel)
  dom   @m -> nur|ausser (fehlt bei „alle“), @x=<Eintrag> -> 1, @d=<eigene Domain> -> 1
  nb    Notbetrieb: a:<Anschluss> -> 1, av: Vorwahl, au: 1 (Ausland erlaubt), al: Leitung hinaus, as: Absender im Format
        der Leitung (nur mit Nummer nach draußen); lf:<Leitung> -> Format; nl -> Notrufleitung, ns -> ihr Absender
        (standard), nz:<Ziel> -> 1; rz:<gerufene Nummer, jede Schreibweise> -> Anschluss, rf:<Leitung> -> Anschluss
        (gerufen fest); ers:<Leitung> -> Kürzel (Ersatz Zentrale ohne mehrfach), ea:<Leitung> -> 1 (Ersatz aktiv);
        en -> RAND_ERSATZ_NACH; abruf -> Zeit des letzten Abrufs
  uacreg (uac_reg): je Leitung eine Anmeldung, l_uuid = Kürzel (Contact sip:<Kürzel>@<öffentlich>:5060)
"""
import ipaddress
import json
import os
import re
import socket
from urllib.parse import quote
import sys
import time
from pathlib import Path

KOPF = "key_name(str) key_type(int) value_type(int) key_value(str) expires(int,null)"
# uac_reg (Kamailio 6.0, Version 5 in dbtext/kamailio/version); leere Spalten erlaubt (null), sonst lehnt db_text sie ab
UACREG_KOPF = ("id(int,auto) l_uuid(string) l_username(string) l_domain(string) r_username(string) r_domain(string) "
               "realm(string,null) auth_username(string) auth_password(string,null) auth_ha1(string,null) "
               "auth_proxy(string,null) expires(int) flags(int) reg_delay(int) contact_addr(string,null) socket(string,null)")
UACREG_ABLAUF = 600

GERAET_RE = re.compile(r"[A-Za-z0-9._@+-]{1,128}")
HA1_RE = re.compile(r"[0-9a-fA-F]{32,64}")
NUMMER_RE = re.compile(r"[0-9+*#]{1,32}")
KUERZEL_RE = re.compile(r"[0-9a-f]{16}")
RURI_RE = re.compile(r"[A-Za-z0-9._~%-]{1,128}")   # Benutzer der R-URI zur Zentrale (nur Zeichen von quote(…, safe=""))
HOST_RE = re.compile(r"[A-Za-z0-9.-]{1,253}")
E164_RE = re.compile(r"\+[1-9][0-9]{4,16}")
ANSCHLUSS_RE = re.compile(r"[1-9][0-9]{1,4}")
VORWAHL_RE = re.compile(r"[1-9][0-9]{1,4}")
NOTRUF_RE = re.compile(r"[0-9]{2,6}")
FORMATE = ("e164", "ohneplus", "national")
ERSATZ_NACH = 300           # Standard für RAND_ERSATZ_NACH, wenn der Abruf nichts nennt
DOMAIN_RE = re.compile(r"(\*\.)?[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+")


def esc(t: str) -> str:
    """Maskierung von db_text"""
    return t.replace("\\", "\\\\").replace(":", "\\:").replace("\t", "\\t")


def _json(datei: Path, standard):
    try:
        return json.loads(datei.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return standard


def _ipv4(host: str, aufloesen) -> list[str]:
    try:
        return [str(ipaddress.IPv4Address(host))]
    except ValueError:
        pass
    try:
        return sorted(set(aufloesen(host)))
    except OSError:
        return []


def dns(host: str) -> list[str]:
    return [a[4][0] for a in socket.getaddrinfo(host, None, socket.AF_INET, socket.SOCK_DGRAM)]


def leitungen(rd: Path) -> list[dict]:
    """Brauchbare Leitungen am Rand: UDP/TCP mit Anmeldung (TLS und ohne Anmeldung erzeugt cme-web am Rand nicht)"""
    out = []
    for l in _json(rd / "leitungen.json", []) or []:
        try:
            lid, port = int(l["id"]), int(l["port"])
            k, host, tp = str(l["kuerzel"]), str(l["server"]), str(l["transport"])
            ben, kw = str(l.get("benutzer") or ""), str(l.get("kennwort") or "")
        except (KeyError, TypeError, ValueError):
            continue
        if (KUERZEL_RE.fullmatch(k) and HOST_RE.fullmatch(host) and tp in ("udp", "tcp") and 0 < port < 65536
                and 0 < lid < 10 ** 9 and ben and not any(c in ben + kw for c in "\r\n\0")):
            nummern = [n for n in (l.get("nummern") or []) if isinstance(n, str) and E164_RE.fullmatch(n)]
            out.append({"id": lid, "kuerzel": k, "server": host, "port": port, "transport": tp, "benutzer": ben,
                        "kennwort": kw, "mehrfach": int(bool(l.get("mehrfach"))), "ersatz": int(bool(l.get("ersatz"))),
                        # ersatz_aktiv: Asterisk der Zentrale hat die Leitung übernommen (Aufgabe 6; fehlt = nein)
                        "ersatz_aktiv": int(l.get("ersatz_aktiv") is True),
                        # paar: zwei Rand-Proxys; ersatz_aktiv heißt dann auch „der andere hält die Leitung“
                        "paar": int(l.get("paar") is True),
                        "format": l.get("format") if l.get("format") in FORMATE else "e164",
                        "gerufen": str(l.get("gerufen") or ""), "nummern": nummern})
    return out


def format_nummer(format: str, nr: str) -> str:
    """Schreibweise der Leitung für +…: wie waehlplan.format_nummer bzw. der Kontext format"""
    if format == "ohneplus":
        return nr[1:]
    if format == "national":
        return "0" + nr[3:] if nr.startswith("+49") else "00" + nr[1:]
    return nr


def schreibweisen(nr: str) -> list[str]:
    """Wie ein Anbieter eine eigene Nummer +… melden kann: +49…, 49…, 0049…, national 0…"""
    out = [nr, nr[1:], "00" + nr[1:]]
    if nr.startswith("+49"):
        out.append("0" + nr[3:])
    return out


def notbetrieb(rd: Path) -> list[tuple[str, str]]:
    """htable nb (Notbetrieb am Rand, siehe Kopf)"""
    ls = leitungen(rd)
    if not ls:
        return []
    nb = _json(rd / "notbetrieb.json", {}) or {}
    if not isinstance(nb, dict):
        nb = {}
    out: list[tuple[str, str]] = []
    nach_nr = {n: l for l in ls for n in l["nummern"]}
    erste = ls[0]
    for a in _json(rd / "anschluesse.json", []) or []:
        if not isinstance(a, dict) or not isinstance(a.get("nummer"), str) or not ANSCHLUSS_RE.fullmatch(a["nummer"]):
            continue
        nr = a["nummer"]
        out.append((f"a:{nr}", "1"))
        if str(a.get("vorwahl") or "") and VORWAHL_RE.fullmatch(str(a["vorwahl"])):
            out.append((f"av:{nr}", str(a["vorwahl"])))
        if a.get("ausland") in (1, True):
            out.append((f"au:{nr}", "1"))
        ab = a.get("abgehend")
        # Ohne eigene Nummer nach draußen: nur Notruf (wie [raus] an der Zentrale)
        if not isinstance(ab, str) or not E164_RE.fullmatch(ab):
            continue
        l = nach_nr.get(ab)
        if l is not None:
            absender = format_nummer(l["format"], ab)
        else:
            # Nummer gehört zu keiner Leitung am Rand: über die erste, mit deren erster Nummer (keine fremde Nummer)
            l = erste
            absender = format_nummer(l["format"], l["nummern"][0]) if l["nummern"] else ""
        if absender:
            out += [(f"al:{nr}", str(l["id"])), (f"as:{nr}", absender)]
    for l in ls:
        out.append((f"lf:{l['id']}", l["format"]))
        ersatz = l["ersatz"] and not l["mehrfach"]
        if ersatz or l["paar"]:
            out.append((f"ers:{l['id']}", l["kuerzel"]))
            if not ersatz:              # im Notbetrieb angemeldet bleiben: die Zentrale übernimmt sie nicht
                out.append((f"eb:{l['id']}", "1"))
            if l["ersatz_aktiv"]:
                out.append((f"ea:{l['id']}", "1"))
    nid = nb.get("notruf_leitung")
    nl = next((l for l in ls if l["id"] == nid), erste)
    out.append(("nl", str(nl["id"])))
    if nl["nummern"]:
        out.append(("ns", format_nummer(nl["format"], nl["nummern"][0])))
    for z in nb.get("notrufe") or ["110", "112"]:
        if isinstance(z, str) and NOTRUF_RE.fullmatch(z):
            out.append((f"nz:{z}", "1"))
    # Eingehend: gerufene Nummer -> Anschluss (oder „Im Notbetrieb an“); fehlt beides, kein Eintrag (480)
    am_rand = {n for l in ls for n in l["nummern"]}
    ziele = {}
    for r in _json(rd / "rufnummern.json", []) or []:
        if not isinstance(r, dict) or r.get("nummer") not in am_rand:
            continue
        ziel = r.get("anschluss") if isinstance(r.get("anschluss"), str) else r.get("notbetrieb_an")
        if isinstance(ziel, str) and ANSCHLUSS_RE.fullmatch(ziel):
            ziele[r["nummer"]] = ziel
    gesehen = set()
    for nr, ziel in ziele.items():
        for w in schreibweisen(nr):
            if w not in gesehen:
                gesehen.add(w)
                out.append((f"rz:{w}", ziel))
    for l in ls:
        # „Nur der Kontoname“: der Anbieter nennt die Nummer nicht, die Leitung hat genau eine
        if l["gerufen"] == "fest" and len(l["nummern"]) == 1 and l["nummern"][0] in ziele:
            out.append((f"rf:{l['id']}", ziele[l["nummern"][0]]))
    try:
        sek = int(nb.get("ersatz_nach"))
    except (TypeError, ValueError):
        sek = ERSATZ_NACH
    out.append(("en", str(max(5, min(sek, 86400)))))
    # Zeit des letzten Abrufs (abruf.ok im Datenordner): Leitungen „Ersatz Zentrale“ meldet der Rand nach der Rückkehr
    # der Zentrale erst wieder an, wenn ein Abruf danach ersatz_aktiv = nein meldet
    try:
        out.append(("abruf", str(int((rd.parent / "abruf.ok").stat().st_mtime))))
    except OSError:
        pass
    return out


def namen(rd: Path) -> dict:
    n = _json(rd / "name.json", {}) or {}
    if not isinstance(n, dict):
        n = {}
    gw = str(n.get("sip_gw_name") or "").strip().lower().rstrip(".")
    realm = str(n.get("sip_domain") or "").strip()
    eigene = [str(d).strip().lower().rstrip(".") for d in (n.get("eigene_domains") or []) if isinstance(d, str)]
    return {"gw": gw if HOST_RE.fullmatch(gw or "-") and gw else "",
            "realm": realm if re.fullmatch(r"[A-Za-z0-9._-]{1,253}", realm) else "cme-web",
            "eigene": [d for d in eigene if DOMAIN_RE.fullmatch(d) and not d.startswith("*.")]}


def ruri_benutzer(benutzer) -> str:
    """Kontoname als Benutzer einer R-URI wie waehlplan.py (contact_user = quote(benutzer, safe="")); "" = nicht darstellbar"""
    if not isinstance(benutzer, str):
        return ""
    r = quote(benutzer, safe="")
    return r if RURI_RE.fullmatch(r) else ""


def tabellen(rd: Path, oeff: str, aufloesen=dns, lokal: str = "") -> dict[str, list[tuple[str, str]]]:
    """Inhalt der htables (Name -> [(Schlüssel, Wert)]) und der uacreg-Zeilen (Name uacreg -> [Zeile])"""
    ha1, num = [], []
    try:
        zeilen = (rd / "ha1").read_text(encoding="utf-8").splitlines()
    except OSError:
        zeilen = []
    for z in zeilen:
        t = z.split()
        if len(t) == 3 and GERAET_RE.fullmatch(t[0]) and HA1_RE.fullmatch(t[1]) and NUMMER_RE.fullmatch(t[2]):
            ha1.append((t[0].lower(), t[1].lower()))
            num.append((t[0].lower(), t[2]))
    ln, lauth, uacreg = [], [], []
    for i, l in enumerate(leitungen(rd), 1):
        lid = str(l["id"])
        ln += [(l["kuerzel"], lid), (f"i:{lid}", l["kuerzel"])]
        for ip in _ipv4(l["server"], aufloesen):
            ln += [(f"q:{ip}", lid), (f"q:{ip}:{lid}", "1")]
        ziel = f"{l['server']}:{l['port']}" + (";transport=tcp" if l["transport"] == "tcp" else "")
        # leeres Kennwort: kein Eintrag (db_text erlaubt in key_value keine leeren Werte; ohne p: kein Digest)
        lauth += [(f"u:{lid}", l["benutzer"]), (f"z:{lid}", ziel)] + ([(f"p:{lid}", l["kennwort"])] if l["kennwort"] else [])
        # r: Benutzer der R-URI zur Zentrale, genau wie contact_user auf dem direkten Weg (waehlplan.py: quote(…, safe=""));
        # nicht darstellbar (leer, zu lang): kein Eintrag, der Rand nimmt dann das Kürzel
        r = ruri_benutzer(l["benutzer"])
        if r:
            lauth.append((f"r:{lid}", r))
        # Leitungen „Ersatz Zentrale“ ohne „mehrfach“ meldet Kamailio selbst ab und wieder an (route NB_TAKT, Schlüssel
        # ers:/ea: in nb); hier steht jede Leitung
        contact = f"{oeff}:5060" + (";transport=tcp" if l["transport"] == "tcp" else "")
        uacreg.append(":".join([
            str(i), esc(l["kuerzel"]), esc(l["kuerzel"]), esc(oeff), esc(l["benutzer"]), esc(l["server"]), "",
            esc(l["benutzer"]), esc(l["kennwort"]), "", esc(f"sip:{ziel}"), str(UACREG_ABLAUF),
            # zwei Rands: hält der andere die Leitung, gar nicht erst anmelden (auch nicht beim Start oder Neuladen)
            str(UAC_DISABLED if l["paar"] and l["ersatz_aktiv"] else 0), "0",
            esc(contact), esc(f"{l['transport']}:{lokal or oeff}:5060")]))
    d = _json(rd / "domains.json", {}) or {}
    dom = []
    if isinstance(d, dict) and d.get("modus") in ("nur", "ausser"):
        dom.append(("@m", d["modus"]))
        for e in d.get("liste") or []:
            e = str(e).strip().lower().rstrip(".")
            if DOMAIN_RE.fullmatch(e):
                dom.append((f"@x={e}", "1"))
    n = namen(rd)
    for e in sorted({x for x in (n["gw"], n["realm"].lower(), *n["eigene"]) if x}):
        dom.append((f"@d={e}", "1"))
    return {"ha1": ha1, "num": num, "ln": ln, "lauth": lauth, "dom": dom, "nb": notbetrieb(rd), "uacreg": uacreg}


def _schreiben(datei: Path, inhalt: str) -> bool:
    """Atomar mit 0600, nur bei Änderung; Änderungszeit immer neuer (db_text liest nur bei neuerer Sekunde neu)"""
    try:
        if datei.read_text(encoding="utf-8") == inhalt:
            return False
    except OSError:
        pass
    neu = datei.with_name(f".{datei.name}.neu")
    fd = os.open(neu, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(inhalt)
    try:
        alt = int(datei.stat().st_mtime)
    except OSError:
        alt = 0
    zeit = max(int(time.time()), alt + 1)
    os.utime(neu, (zeit, zeit))
    os.replace(neu, datei)
    return True


def schreiben(rd: Path, ziel: Path, uac: Path, oeff: str, aufloesen=dns, lokal: str = "") -> list[str]:
    """Tabellen schreiben; Rückgabe: geänderte (htable-Namen, uacreg)"""
    t = tabellen(rd, oeff, aufloesen, lokal)
    for o in (ziel, uac):
        o.mkdir(parents=True, exist_ok=True)
        os.chmod(o, 0o700)
    geaendert = []
    for name in ("ha1", "num", "ln", "lauth", "dom", "nb"):
        inhalt = "\n".join([KOPF] + [f"{esc(k)}:0:0:{esc(v)}:" for k, v in t[name]]) + "\n"
        if _schreiben(ziel / f"{name}_r", inhalt):
            geaendert.append(name)
    _schreiben(uac / "version", "id(int,auto) table_name(string) table_version(int)\n0:uacreg:5\n")
    if _schreiben(uac / "uacreg", "\n".join([UACREG_KOPF] + t["uacreg"]) + "\n"):
        geaendert.append("uacreg")
    return geaendert


def vorlage_fuellen(text: str, werte: dict[str, str], tls: bool) -> str:
    """Platzhalter ersetzen; ein übrig gebliebener ist ein Fehler (ValueError)"""
    for k, v in werte.items():
        if not re.fullmatch(r"[A-Za-z0-9.:_/-]*", v):
            raise ValueError(f"Wert für {k} ungültig")
        text = text.replace("${" + k + "}", v)
    rest = sorted(set(re.findall(r"\$\{[A-Z_]+\}", text)))
    if rest:
        raise ValueError("Platzhalter nicht ersetzt: " + ", ".join(rest))
    if tls:
        kopf, _, rumpf = text.partition("\n")
        text = kopf + "\n#!define WITH_TLS\n" + rumpf
    return text


RPC_FIFO = "/run/kamailio/kamailio_rpc.fifo"
RPC_ANTWORT = "/run/kamailio"       # modparam("jsonrpcs", "fifo_reply_dir") in rand.cfg.template
UAC_ONLINE, UAC_DISABLED = 4, 1     # Flags von uac_reg (UAC_REG_ONLINE, UAC_REG_DISABLED)


def rpc(methode: str, params: list, fifo: str = RPC_FIFO, antwort_dir: str = RPC_ANTWORT, warten: float = 3.0):
    """Eine Anfrage an jsonrpcs über die FIFO; Ergebnis (result) oder None bei Fehler/Zeitablauf. Die Antwort kommt in
    eine eigene FIFO (reply_name) im Ordner fifo_reply_dir."""
    import secrets
    import select
    name = f"cme_zustand_{os.getpid()}_{secrets.token_hex(4)}"
    pfad = os.path.join(antwort_dir, name)
    os.mkfifo(pfad, 0o600)
    try:
        fd = os.open(pfad, os.O_RDONLY | os.O_NONBLOCK)
        try:
            anfrage = json.dumps({"jsonrpc": "2.0", "method": methode, "params": params, "id": 1, "reply_name": name})
            w = os.open(fifo, os.O_WRONLY | os.O_NONBLOCK)      # ENXIO: Kamailio liest nicht (läuft nicht)
            try:
                os.write(w, (anfrage + "\n").encode())
            finally:
                os.close(w)
            daten, ende = b"", time.monotonic() + warten
            while (rest := ende - time.monotonic()) > 0:
                bereit, _, _ = select.select([fd], [], [], rest)
                if not bereit:
                    break
                stueck = os.read(fd, 1 << 16)
                if not stueck:                  # noch kein Schreiber (oder fertig ohne ganzes JSON)
                    time.sleep(0.05)
                    continue
                daten += stueck
                try:
                    j = json.loads(daten)
                except ValueError:
                    continue
                return j.get("result") if isinstance(j, dict) and "error" not in j else None
            return None
        finally:
            os.close(fd)
    finally:
        os.unlink(pfad)


def zustand(rd: Path, rpc_aufruf=None) -> dict:
    """Je Leitung am Rand: beim Anbieter angemeldet (uac_reg online und nicht abgeschaltet); Notbetrieb laut nbz tot.
    Nicht befragbar: Leitungen fehlen (die Zentrale zeigt dann „unbekannt“)."""
    rpc_aufruf = rpc_aufruf or rpc
    nach_kuerzel = {l["kuerzel"]: l["id"] for l in leitungen(rd)}
    dump = rpc_aufruf("uac.reg_dump", [])
    if isinstance(dump, dict):
        dump = [dump]
    ln = {}
    for e in dump if isinstance(dump, list) else []:
        if not isinstance(e, dict) or (lid := nach_kuerzel.get(str(e.get("l_uuid", "")))) is None:
            continue
        try:
            f = int(e.get("flags", 0))
        except (TypeError, ValueError):
            continue
        ln[str(lid)] = int(bool(f & UAC_ONLINE) and not f & UAC_DISABLED)
    aus = {"zeit": int(time.time()), "leitungen": ln}
    if dump is None:
        aus["leitungen"] = None
    tot = rpc_aufruf("htable.get", ["nbz", "tot"])
    wert = tot.get("item", {}).get("value") if isinstance(tot, dict) and isinstance(tot.get("item"), dict) else None
    aus["notbetrieb"] = int(wert is not None)
    return aus


def main(argv: list[str]) -> int:
    if len(argv) in (6, 7) and argv[1] == "tabellen":
        for n in schreiben(Path(argv[2]), Path(argv[3]), Path(argv[4]), argv[5], lokal=argv[6] if len(argv) == 7 else ""):
            print(n)
        return 0
    if len(argv) >= 4 and argv[1] == "vorlage":
        rest = argv[4:]
        tls = bool(rest) and rest[0] == "TLS"
        werte = dict(a.split("=", 1) for a in rest[1 if tls else 0:])
        try:
            text = vorlage_fuellen(Path(argv[2]).read_text(encoding="utf-8"), werte, tls)
        except ValueError as e:
            print(f"kamailio: {e}", file=sys.stderr)
            return 1
        Path(argv[3]).write_text(text, encoding="utf-8")
        return 0
    if len(argv) == 3 and argv[1] == "anbieter":
        for ip in sorted({ip for l in leitungen(Path(argv[2])) for ip in _ipv4(l["server"], dns)}):
            print(ip)
        return 0
    if len(argv) == 3 and argv[1] == "namen":
        n = namen(Path(argv[2]))
        print(n["realm"], n["gw"] or "-")
        return 0
    if len(argv) == 4 and argv[1] == "zustand":
        try:
            z = zustand(Path(argv[2]))
        except OSError as e:                # FIFO fehlt, Kamailio startet gerade: ohne Inhalt der Antwort
            print(f"kamailio: Zustand der Leitungen nicht abgefragt ({type(e).__name__})", file=sys.stderr)
            return 1
        if z["leitungen"] is None:
            print("kamailio: Zustand der Leitungen nicht abgefragt (keine Antwort)", file=sys.stderr)
            return 1
        _schreiben(Path(argv[3]), json.dumps(z, sort_keys=True) + "\n")
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
