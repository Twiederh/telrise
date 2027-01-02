"""Cisco-Telefone in der Anlage ohne CME: Gerätedaten, Telefondateien, Neustart, gesehene Geräte.

Nur mit ANLAGE=asterisk (anlage_asterisk.register). phoneapp.py kennt kein Cisco und ruft nur die Haken
`CISCO_PRUEFEN` (Prüfung beim Anlegen) und `CISCO_NEU` (nach jeder Änderung der Geräte), die hier gesetzt werden."""
from __future__ import annotations

import contextlib
from datetime import datetime
import functools
import gzip
import io
import itertools
import json
import os
import re
import shutil
import stat
import tarfile
import tempfile
import threading
import time
import zipfile
import xml.etree.ElementTree as ET
import zlib
from pathlib import Path

from flask import jsonify, request

import acme
import servername
import cisco_geraete
import jabber
import modul
import telefon_tls
from phoneapp import AppError, new_pw

ASYNC = True            # Neustarts der Telefone im eigenen Thread (der Test schaltet das ab)
INTERVALL = 60          # Sekunden zwischen zwei Abgleichen der Dateien
MAX_HOCHLADEN = 400 * 1024 * 1024     # Größe der Anfrage (ZIP oder Datei)
MAX_ENTPACKT = 300 * 1024 * 1024      # entpackt, Summe aller Dateien
MAX_EINTRAEGE = 5000
ENDUNGEN = (".loads", ".sgn", ".sbn", ".sebn", ".zz", ".raw", ".xml", ".png", ".jpg", ".ptc")
TAR = (".tar", ".tar.gz", ".tgz")      # Cisco liefert manche Firmware so statt als ZIP, z. B. cmterm-894x-sip.9-2-2-0.tar
COP = (".cop.sgn", ".cop.sha512")         # Paket für den CUCM: kurze Signatur, dahinter ein tar.gz
COP_FIRMWARE = (".loads", ".sgn", ".sbn", ".sebn", ".zz")      # .sebn: 8961, 9951, 9971; nur das zählt darin, der Rest ist das Installationsskript
# Firmware der Cisco-Headsets (24.12., cmterm-headset…): Liste je Modell, Einstellungen, dazu die .ptc aus der Liste. Die
# 88xx fragen die Dateien ohne Eintrag in der Telefondatei im Hauptordner an und aktualisieren damit ihr Headset
HEADSET_LISTE, HEADSET_VORGABEN = "ciscoheadsetfirmware.xml", "defaultheadsetconfig.json"
# diese Dateien schreibt telrise selbst oder der Dienst: nie durch Hochladen ersetzen
GESCHUETZT = ("jabber-config.xml", "spdefault.cnf.xml", "dialplan.xml", "softkey_cme.xml", "sip_germany/g3-tones.xml")
# Firmware (Anfang des Namens der .loads) -> Telefontypen, wie im alten Tab „Telefon-Firmware“ (firmware.py)
FIRMWARE_TYPEN = (("sip8845_65", ("8845", "8865")), ("sip88xx", ("8811", "8841", "8851", "8861")),
                  ("sip6901", ("6901",)), ("sip6911", ("6911",)), ("sip6945", ("6945",)), ("sip69xx", ("6921", "6941", "6961")),
                  ("sip894x", ("8945",)), ("sip8941_8945", ("8945",)), ("sip9951", ("9951",)), ("sip9971", ("9971",)),
                  ("sip42.", ("7942", "7962")), ("sip45.", ("7945", "7965")), ("sip75.", ("7975",)),
                  ("ata192", ("ata",)), ("ata191", ("ata",)))
TYPEN = tuple(t for r in cisco_geraete.REIHEN.values() for t in r)


def pfad_pruefen(name: str) -> tuple[str, ...]:
    """Teile des relativen Pfads einer hochgeladenen Datei, sonst ValueError. Keine absoluten Pfade, kein `..`,
    nur zulässige Endungen, keine Dateien, die telrise oder der Dienst selbst schreiben."""
    if not name or "\0" in name or "\\" in name or name.startswith("/") or re.match(r"^[A-Za-z]:", name):
        raise ValueError(name)
    teile = tuple(name.split("/"))
    if len(teile) > 5 or any(t in ("", ".", "..") or t.startswith(".") for t in teile):
        raise ValueError(name)
    if not (teile[-1].lower().endswith(ENDUNGEN) or teile == (HEADSET_VORGABEN,)) or any(re.search(r"[*?\[\]]", t) for t in teile):
        raise ValueError(name)
    low = "/".join(teile).lower()
    if teile[0].lower() == "gesehen" or low in GESCHUETZT or re.fullmatch(r"softkey_[0-9a-f]{8}\.xml", low) \
            or (len(teile) == 1 and low.endswith(".cnf.xml") and low.startswith(("sep", "ata"))):
        raise ValueError(name)
    return teile


def cop_auspacken(stream, stage: Path) -> list[tuple[tuple[str, ...], Path]]:
    """Firmwaredateien aus einem COP-Paket von Cisco (auch aus einem TAR darin), abgelegt in `stage`. Die Signatur des
    Pakets prüft telrise nicht, die Dateien darin sind selbst signiert, und das Telefon prüft sie."""
    kopf = stream.read(65536)
    anfang = kopf.find(b"\x1f\x8b\x08")
    if anfang < 0:
        raise AppError("Keine gültige COP-Datei" + (" (eine Webseite, beim Herunterladen ging etwas schief)."
                                                   if kopf.lstrip()[:1] == b"<" else "."))
    paket = stage / "paket.tgz"
    with open(paket, "wb") as f:
        f.write(kopf[anfang:])
        shutil.copyfileobj(stream, f, 1 << 20)
    dateien: dict[str, Path] = {}
    rest = MAX_ENTPACKT
    offen, n = [paket], 0
    while offen:
        quelle_tar = offen.pop()
        with tarfile.open(quelle_tar, mode="r:*") as tar:
            for t in tar:
                n += 1
                if n > MAX_EINTRAEGE:
                    raise AppError("COP hat zu viele Dateien.")
                name = t.name.rsplit("/", 1)[-1]
                innen = quelle_tar == paket and name.lower().endswith(TAR)
                if not t.isreg() or not (innen or name.lower().endswith((*COP_FIRMWARE, ".ptc")) or name in (HEADSET_LISTE, HEADSET_VORGABEN)):
                    continue
                try:
                    innen or pfad_pruefen(name)
                except ValueError:
                    raise AppError(f"Unzulässige Datei im COP: {name[:80]}") from None
                rest -= t.size
                if rest < 0:
                    raise AppError("COP zu groß: entpackt höchstens 300 MB.")
                ziel = stage / f"{n}.teil"
                with tar.extractfile(t) as quelle, open(ziel, "wb") as f:
                    shutil.copyfileobj(quelle, f, 1 << 20)
                if innen:
                    offen.append(ziel)
                else:
                    dateien[name] = ziel
    if HEADSET_LISTE not in dateien and not any(d.lower().endswith(".loads") for d in dateien):
        raise AppError("In dieser COP-Datei ist keine Telefon-Firmware und keine Headset-Firmware.")
    return [((d,), z) for d, z in dateien.items()]


def hochladen(ordner: Path, name: str, stream, sperre=None, fertig_fn=None) -> list[str]:
    """Legt eine Einzeldatei oder den Inhalt eines ZIP, TAR oder COP unter `ordner` ab. Alles oder nichts: zuerst in einen
    Ordner im selben Dateisystem, dann umbenennen. Gibt die abgelegten relativen Pfade zurück.

    Entpackt wird ohne `sperre` (bis 300 MB dauern; sonst warteten Gerätänderungen und damit phoneapp); nur die
    Prüfung der Ziele, das Umbenennen und `fertig_fn(fertig)` (Firmware-Dokument) laufen unter der Sperre."""
    ordner.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=".hochladen-", dir=str(ordner)))
    try:
        dateien: list[tuple[tuple[str, ...], Path]] = []
        if name.lower().endswith(".zip"):
            try:
                z = zipfile.ZipFile(stream)
            except (zipfile.BadZipFile, OSError):
                raise AppError("Kein gültiges ZIP.") from None
            with z:
                infos = [i for i in z.infolist() if not i.is_dir()]
                if len(infos) > MAX_EINTRAEGE:
                    raise AppError("ZIP hat zu viele Dateien.")
                for i in infos:
                    try:
                        teile = pfad_pruefen(i.filename)
                    except ValueError:
                        raise AppError(f"Unzulässige Datei im ZIP: {i.filename[:80]}") from None
                    if stat.S_IFMT(i.external_attr >> 16) not in (0, stat.S_IFREG) or i.flag_bits & 1:
                        raise AppError(f"Unzulässige Datei im ZIP: {i.filename[:80]}")
                if sum(i.file_size for i in infos) > MAX_ENTPACKT:
                    raise AppError("ZIP zu groß: entpackt höchstens 300 MB.")
                rest = MAX_ENTPACKT
                for n, i in enumerate(infos):
                    teile = pfad_pruefen(i.filename)
                    ziel = stage / f"{n}.teil"
                    with z.open(i) as quelle, open(ziel, "wb") as f:
                        while True:
                            block = quelle.read(1 << 20)
                            if not block:
                                break
                            rest -= len(block)
                            if rest < 0:
                                raise AppError("ZIP zu groß: entpackt höchstens 300 MB.")
                            f.write(block)
                    dateien.append((teile, ziel))
        elif name.lower().endswith(COP):
            try:
                dateien = cop_auspacken(stream, stage)
            except (tarfile.TarError, EOFError, zlib.error, gzip.BadGzipFile):
                raise AppError("Keine gültige COP-Datei.") from None
        elif name.lower().endswith(TAR):
            try:
                with tarfile.open(fileobj=stream, mode="r:*") as tar:
                    rest = MAX_ENTPACKT
                    for n, t in enumerate(tar):
                        if n >= MAX_EINTRAEGE:
                            raise AppError("TAR hat zu viele Dateien.")
                        if t.isdir():
                            continue
                        try:
                            teile = pfad_pruefen(t.name.removeprefix("./"))
                        except ValueError:
                            raise AppError(f"Unzulässige Datei im TAR: {t.name[:80]}") from None
                        if not t.isreg():               # Links, Geräte
                            raise AppError(f"Unzulässige Datei im TAR: {t.name[:80]}")
                        rest -= t.size
                        if rest < 0:
                            raise AppError("TAR zu groß: entpackt höchstens 300 MB.")
                        ziel = stage / f"{n}.teil"
                        with tar.extractfile(t) as quelle, open(ziel, "wb") as f:
                            shutil.copyfileobj(quelle, f, 1 << 20)
                        dateien.append((teile, ziel))
            except (tarfile.TarError, EOFError, zlib.error):
                raise AppError("Kein gültiges TAR.") from None
            if not dateien:
                raise AppError("Das TAR enthält keine Dateien.")
        else:
            try:
                teile = pfad_pruefen(name)
            except ValueError:
                raise AppError(f"Unzulässige Datei: {name[:80]}") from None
            if len(teile) != 1:
                raise AppError(f"Unzulässige Datei: {name[:80]}")
            ziel = stage / "0.teil"
            with open(ziel, "wb") as f:
                shutil.copyfileobj(stream, f, 1 << 20)
            dateien.append((teile, ziel))
        ziele = [(teile, quelle, ordner.joinpath(*teile)) for teile, quelle in dateien]
        for _, quelle, _ in ziele:
            os.chmod(quelle, 0o644)
        with sperre or contextlib.nullcontext():
            for teile, quelle, endziel in ziele:     # vorher: keine Datei wo ein Ordner hin soll und umgekehrt
                kette = [endziel, *endziel.parents]
                for q in kette[:kette.index(ordner)]:
                    if q.is_symlink() or (q.exists() and q != endziel and not q.is_dir()) \
                            or (q == endziel and q.exists() and not q.is_file()):
                        raise AppError(f"Unzulässige Datei: {'/'.join(teile)[:80]}")
            fertig = []
            try:
                for teile, quelle, endziel in ziele:
                    endziel.parent.mkdir(parents=True, exist_ok=True)
                    os.replace(quelle, endziel)
                    fertig.append("/".join(teile))
            except OSError as e:
                print(f"Cisco: Hochladen teilweise abgelegt ({type(e).__name__})", flush=True)
                raise AppError(f"Teilweise abgelegt ({len(fertig)} von {len(ziele)} Dateien), der Rest ließ sich nicht ablegen.") from None
            if fertig_fn:
                fertig_fn(fertig)
        return fertig
    finally:
        shutil.rmtree(stage, ignore_errors=True)


_jar_crc: dict[tuple, int] = {}


def toene(ordner: Path, land: str | None) -> tuple[str, str] | None:
    """(Ordner, Stand) der Töne eines Landes aus dem Paket combined_network, None = die eingebauten deutschen"""
    name = f"Toene_{land}"
    if not land or not re.fullmatch(r"[a-z_]{2,40}", land) or not (ordner / name / "g3-tones.xml").is_file():
        return None
    return name, sprachstand(ordner, name, "*-tones.xml")


def sprachstand(ordner: Path, name: str, muster: str = "*.jar") -> str:
    """Stand der Sprachdateien eines Ordners wie bei Cisco geschrieben (1.0.<n>.<n>-1), "" = keine. Aus dem Inhalt, damit
    beide Server der Redundanz denselben nennen."""
    crc = 0
    for p in sorted((ordner / name).glob(muster)):
        try:
            st = p.stat()
            k = (str(p), st.st_size, st.st_mtime_ns)
            if k not in _jar_crc:
                _jar_crc[k] = zlib.crc32(p.read_bytes())
        except OSError:
            continue
        crc = zlib.crc32(f"{p.name} {_jar_crc[k]}".encode(), crc)
    return f"1.0.{crc >> 16}.{crc & 0xffff}-1" if crc else ""


def headsets(ordner: Path) -> list[dict]:
    """Headset-Firmware laut Liste von Cisco: Modell (md, ddp …), Version, Datei, Größe (None = Datei fehlt)"""
    try:
        wurzel = ET.fromstring((ordner / HEADSET_LISTE).read_bytes().strip())     # Cisco beginnt mit einer Leerzeile
    except (OSError, ET.ParseError):
        return []
    aus = []
    for e in wurzel.iter("ciscoheadset"):
        datei = e.get("filename") or ""
        if not re.fullmatch(r"[A-Za-z0-9_.\-]{1,80}\.ptc", datei):
            continue
        p = ordner / datei
        aus.append({"modell": e.get("model") or "", "version": e.get("version") or "", "datei": datei,
                    "groesse": p.stat().st_size if p.is_file() else None})
    return aus


def headset_reste_weg(ordner: Path) -> None:
    """.ptc löschen, die keine Liste mehr nennt (nach einem neuen Paket oder dem Löschen)"""
    bleibt = {h["datei"] for h in headsets(ordner)}
    for p in ordner.glob("*.ptc"):
        if p.name not in bleibt and p.is_file():
            p.unlink()


def firmware_typen(datei: str) -> tuple[str, ...]:
    """Telefontypen, für die eine Firmware (Name der .loads) gedacht ist; () = unbekannt (z. B. ATA 190)"""
    low = datei.lower()
    for anfang, typen in FIRMWARE_TYPEN:
        if low.startswith(anfang):
            return typen
    return ()


def cisco_dir() -> Path:
    return Path(os.environ.get("CISCO_DIR", "/cisco"))


MAX_LEITUNGEN = 5          # Leitungstasten der 88xx


def leitungen_setzen(m: dict, name: str, nummern: list[str]) -> None:
    """Weitere Leitungen des Telefons `name` (Tasten 2 bis 5). Eine Nummer, die schon da war, behält ihren Namen,
    eine neue bekommt einen: `<Gerät>L<n>`, eindeutig unter allen Geräten und Leitungen."""
    e = m[name]
    c = e.get("cisco")
    if not c or c.get("modell") != "8845":
        raise AppError("Mehrere Leitungen gibt es nur bei Cisco 88xx.")
    if len(nummern) >= MAX_LEITUNGEN:
        raise AppError(f"Höchstens {MAX_LEITUNGEN} Leitungen je Telefon.")
    if len({str(e["number"]), *nummern}) != len(nummern) + 1:
        raise AppError("Jede Nummer geht nur einmal je Telefon.")
    alt = {l["nummer"]: l for g, l in cisco_geraete.zusatzleitungen(m) if g == name}
    belegt = {k.lower() for k in m} | {l["name"].lower() for _, l in cisco_geraete.zusatzleitungen(m)}
    neu = []
    for nr in nummern:
        l = alt.get(nr)
        if l is None:
            n = 2
            while (konto := f"{name[:20 - len(str(n)) - 1]}L{n}").lower() in belegt:
                n += 1
            belegt.add(konto.lower())
            l = {"nummer": nr, "name": konto}
        neu.append({"nummer": nr, "name": l["name"]})
    c["leitungen"] = [{"nummer": str(e["number"])}] + neu


def pruefen(m: dict, name: str, number: str, cisco) -> dict:
    """Prüft die Angaben `cisco` eines Geräts (Name `name` ist noch nicht in `m` oder wird ersetzt)."""
    if not isinstance(cisco, dict):
        raise AppError("Cisco-Angaben fehlen.")
    modell = str(cisco.get("modell", "")).strip()
    if not modell:
        raise AppError("Bitte das Modell wählen.")
    if modell not in cisco_geraete.MODELLE:
        raise AppError("Modell: " + ", ".join(cisco_geraete.MODELLE) + ".")
    if modell == "jabber":         # Gerätename statt MAC, einmal vergeben bleibt er
        alt = next((v.get("cisco") or {} for k, v in m.items() if k.lower() == name.lower()), {})
        mac = alt["mac"] if alt.get("modell") == "jabber" else jabber.geraetename(
            name, {(v.get("cisco") or {}).get("mac") for v in m.values()})
        return {"modell": modell, "mac": mac, "leitungen": [{"nummer": str(number)}]}
    try:
        mac = cisco_geraete.normal_mac(cisco.get("mac"))
    except ValueError as e:
        raise AppError(str(e)) from None
    neu = {"modell": modell, "mac": mac}
    t = str(cisco.get("typ") or "").strip()
    if t and t != modell:
        if t not in cisco_geraete.REIHEN[modell]:
            raise AppError("Typ: " + ", ".join(cisco_geraete.REIHEN[modell]) + ".")
        neu["typ"] = t
    if modell == "ata":
        try:
            port = int(cisco.get("port") or 1)
        except (TypeError, ValueError):
            port = 0
        if port not in (1, 2):
            raise AppError("Port: 1 oder 2.")
        neu["port"] = port
    datei = cisco_geraete.dateiname(modell, mac, neu.get("port", 1))
    for k, v in m.items():
        c = v.get("cisco")
        if c and k.lower() != name.lower() \
                and cisco_geraete.dateiname(c["modell"], c["mac"], c.get("port") or 1) == datei:
            raise AppError("Diese MAC gibt es schon.")
    neu["leitungen"] = [{"nummer": str(number)}]
    return neu


def register(app, an) -> dict:
    import cisco_tasten
    import cisco_vpn
    import cisco_softkeys           # erst hier: beide benutzen dieses Modul
    import cisco_templates
    db = an.db
    sperre = threading.Lock()
    zustand = {"letzter_fehler": ""}
    vpn_ablegen = []                 # Funktion aus cisco_vpn.register

    def agent():
        f = app.config.get("SHAREDLINE_AGENT")
        return f() if f else None

    def anzeige_fn():
        namen = {str(n["number"]): n["name"] for n in an.numbers()}
        return lambda nr: namen.get(str(nr), "")

    def firmware() -> dict:
        """{telefontyp: Name ohne .loads oder None}; nur, was als Datei noch da ist"""
        doc = db.get("cisco", {}).get("firmware", {})
        ordner = cisco_dir()
        return {k: (doc.get(k) if doc.get(k) and (ordner / f"{doc[k]}.loads").is_file() else None)
                for k in TYPEN}

    def sprache():
        doc = db.get("cisco", {})
        return cisco_geraete.sprache(doc.get("sprache"), {s["code"]: s["name"] for s in doc.get("sprachen", [])})

    def tls() -> dict | None:
        """Zertifikat für verschlüsselte Telefone, zugleich für Kamailio abgelegt; None: ohne Verschlüsselung weiter"""
        if not (getattr(an, "datadir", None) and getattr(an, "geheim", None)):
            return None
        try:
            t = telefon_tls.laden(db, an.geheim)
            if t:
                telefon_tls.schreiben(t, an.datadir)
            meldung = "" if t else "Schlüssel nicht lesbar"
        except (OSError, KeyError, ValueError) as e:
            t, meldung = None, type(e).__name__
        if meldung and meldung != zustand.get("tls_fehler"):
            print(f"Cisco: Verschlüsselung nicht bereit ({meldung})", flush=True)
        zustand["tls_fehler"] = meldung
        return t

    def telefonsprache(name: str) -> str:
        """Menüsprache eines Telefons als Kürzel (Telefonvorlage, sonst die gemeinsame) für die Seiten am Display"""
        doc = db.get("cisco", {})
        c = (app.config["PHONEAPP_MOBILE"]["mobiles"]().get(name) or {}).get("cisco") or {}
        t = next((t for t in doc.get("templates", []) if t["id"] == c.get("template")), {})
        code = t.get("sprache") if t.get("sprache") in cisco_templates.sprachen(doc) else sprache()[1]
        return str(code)[:2].lower()

    app.config["CISCO_SPRACHE"] = telefonsprache

    def umgebung(regeln=True) -> dict:
        doc = db.get("cisco", {})
        ip = os.environ.get("VM_HOST_IP", "").strip()
        server = [(s["host"], servername.adresse(db, s["host"], None if s["host"] == ip else str(s.get("gw") or ""))) for s in an.redundanz.server()] if an.redundanz else []
        server = server or [(ip, servername.adresse(db, ip))]
        return {"host": server[0][1], "host2": server[1][1] if len(server) > 1 else "", "ip": [s[0] for s in server], "tz": os.environ.get("TZ", ""),
                "templates": cisco_templates.umgebung(doc, cisco_dir()),
                "firmware": firmware(), "sprache": sprache(), "sprachstand": functools.partial(sprachstand, cisco_dir()), "toene": toene(cisco_dir(), doc.get("toene")), "verwalter": doc.get("verwalter", ""), "kurzwahl": doc.get("kurzwahl", {}),
                "softkeys": cisco_softkeys.umgebung(doc), "tasten": cisco_tasten.umgebung(doc),
                "itl": functools.partial(telefon_tls.itl, t) if (t := tls()) else None,
                "vpn": cisco_vpn.umgebung(db),
                "regeln": doc.get("anpassungen", {}) if regeln else None}

    def intern() -> list[str]:
        """Alle internen Nummern der Anlage (Wählplan der Telefone: eine Nummer, die Anfang einer anderen ist, wartet)"""
        d = an.daten()
        return [str(x) for x in ([a["nummer"] for a in d.anschluesse] + [g["nummer"] for g in d.gruppen]
                                 + [m["number"] for m in d.menues] + [r["number"] for r in [*d.konferenzen, *d.warteschlangen, *d.video]] + ([d.ki_nummer] if d.ki_nummer else []))]

    def jabber_voicemail(m: dict, tls_) -> str:
        """Server für die Voicemail in Jabber; leer, solange keine Nummer eines Jabber ein Postfach hat"""
        vm = app.config.get("VOICEMAIL") or {}
        if "boxes" not in vm or not getattr(an, "datadir", None) or "voicemail" in modul.aus(db):
            return ""
        if not any((v.get("cisco") or {}).get("modell") == "jabber" and vm["boxes"](str(v["number"])) for v in m.values()):
            return ""
        return jabber_server(tls_)

    def jabber_server(tls_) -> str:
        paar = jabber.zertifikat(Path(an.datadir), tls_) if getattr(an, "datadir", None) else None
        name = acme.gateway_name(db) or os.environ.get("VM_HOST_IP", "").strip()
        return jabber.servername(paar[0], name) if paar else ""

    def jabber_chat(tls_) -> str:
        """Server für den Chat in Jabber; leer, solange er ausgeschaltet ist"""
        j = app.config.get("JABBER_CHAT")
        return jabber_server(tls_) if j is not None and j.an_sein() else ""

    def dateien_neu(m: dict | None = None) -> None:
        """Schreibt die Telefondateien neu. Ohne `m` liest es die Geräte erst unter der Sperre: Der Abgleich alle
        60 s überschreibt so nie eine frische Datei mit einem älteren Stand (Nummer, Kennwort)."""
        ordner = cisco_dir()
        with sperre:
            t = tls()                    # auch ohne Cisco-Telefone: Kamailio braucht das Zertifikat für Port 5063
            if m is None:
                m = app.config["PHONEAPP_MOBILE"]["mobiles"]()
            if not any(v.get("cisco") for v in m.values()) and not ordner.exists():
                return
            try:
                cisco_geraete.schreiben(ordner, m, anzeige_fn(), {**umgebung(), "amt": an.einstellungen()["amt"],
                                                                    "jabber_voicemail": jabber_voicemail(m, t), "jabber_chat": jabber_chat(t),
                                                                    "jabber_kalender": db.get("jabber", {}).get("kalender") is True}, intern())
                if getattr(an, "datadir", None):
                    mit = any((v.get("cisco") or {}).get("modell") == "jabber" for v in m.values())
                    jabber.ablegen(ordner, jabber.zertifikat(Path(an.datadir), t) if mit else None)
                zustand["letzter_fehler"] = ""
            except (OSError, KeyError, ValueError) as e:
                meldung = type(e).__name__
                if meldung != zustand["letzter_fehler"]:
                    print(f"Cisco: Telefondateien nicht geschrieben ({meldung})", flush=True)
                zustand["letzter_fehler"] = meldung

    def neustarten(namen: list[str]) -> None:
        a = agent()
        if a is None:
            return
        for n in namen:
            try:
                a.neustart(n)
            except Exception as e:  # noqa: BLE001
                print(f"Cisco: Neustart von {n} gescheitert ({type(e).__name__})", flush=True)

    def neu(m: dict, neustart=()):
        """Haken von phoneapp.mobile_save (vor dem Speichern): Nummer der Leitung angleichen. Gibt die Funktion zurück,
        die nach dem Speichern die Dateien schreibt (aus dem gespeicherten Stand, unter der Sperre) und die Telefone
        mit geänderter Nummer oder geändertem Kennwort neu starten lässt. Ein Fehler hier verhindert nie das Speichern."""
        try:
            for v in m.values():
                c = v.get("cisco")
                if c:
                    c["leitungen"] = [{"nummer": str(v["number"])}] + list(c.get("leitungen") or [])[1:]
            namen = [n for n in neustart if (m.get(n) or {}).get("cisco")]
        except Exception as e:  # noqa: BLE001
            print(f"Cisco: Telefondateien nicht geschrieben ({type(e).__name__})", flush=True)
            return None

        def danach() -> None:
            try:
                dateien_neu()
            except Exception as e:  # noqa: BLE001
                print(f"Cisco: Telefondateien nicht geschrieben ({type(e).__name__})", flush=True)
            if not namen:
                return
            try:
                if ASYNC:
                    threading.Thread(target=neustarten, args=(namen,), daemon=True, name="cisco-neustart").start()
                else:
                    neustarten(namen)
            except Exception as e:  # noqa: BLE001
                print(f"Cisco: Neustart gescheitert ({type(e).__name__})", flush=True)
        return danach

    def pruefen_mit_template(m: dict, name: str, number: str, cisco) -> dict:
        """pruefen() plus Telefonvorlage: angegebene, sonst die bisherige des Geräts, sonst der Standard des Modells"""
        neu = pruefen(m, name, number, cisco)
        alt = next((v.get("cisco") for k, v in m.items() if k.lower() == name.lower()), None)
        tid = cisco_templates.waehlen(db.get("cisco", {}), cisco, neu["modell"], alt)
        if neu["modell"] == "8845" and (alt or {}).get("sicher"):
            neu["sicher"] = True
        if (alt or {}).get("modul") and cisco_geraete.modul({**neu, "modul": alt["modul"]})[1]:
            neu["modul"] = alt["modul"]
        return {**neu, "template": tid} if tid else neu

    app.config["MAX_CONTENT_LENGTH"] = max(app.config.get("MAX_CONTENT_LENGTH") or 0, MAX_HOCHLADEN)
    app.config["CISCO_PRUEFEN"] = pruefen_mit_template
    jabber.register(app, an)
    app.config["CISCO_NEU"] = neu
    app.config["CISCO_DATEIEN_NEU"] = dateien_neu
    def tasten_frei(c: dict) -> int:
        """Tasten, die nach Leitungen und Leitungsvorlage für die Kurzwahlen des Telefons bleiben"""
        tpl = cisco_geraete.tasten_wahl(cisco_tasten.umgebung(db.get("cisco", {})), c)
        return 0 if tpl else cisco_geraete.TASTEN - max(1, len(c.get("leitungen") or []))

    def tasten_belegung(c: dict, eintraege: list[dict]) -> list[dict] | None:
        """BLF- und Kurzwahltasten der Leitungsvorlage mit ihrer Belegung am Telefon; None ohne Leitungsvorlage"""
        tpl = cisco_geraete.tasten_wahl(cisco_tasten.umgebung(db.get("cisco", {})), c)
        if not tpl:
            return None
        ist = cisco_geraete.kurzwahl_verteilen(tpl, cisco_geraete.am_telefon(eintraege))[0]
        return [{"taste": i, "art": ist.get(i, {}).get("art") or art or "kurzwahl", "number": ist.get(i, {}).get("number", ""),
                 "label": ist.get(i, {}).get("label", ""), "frei": not art} for i, art in cisco_geraete.freie_tasten(tpl).items()]

    def ohne_platz(c: dict, eintraege: list[dict]) -> list[dict]:
        """Einträge, für die mit der jetzigen Leitungsvorlage keine Taste bleibt: Sie bleiben gespeichert"""
        tpl = cisco_geraete.tasten_wahl(cisco_tasten.umgebung(db.get("cisco", {})), c)
        return cisco_geraete.kurzwahl_verteilen(tpl, cisco_geraete.am_telefon(eintraege))[1] if tpl else []

    def modul_belegung(c: dict, eintraege: list[dict]) -> list[dict]:
        """Alle Tasten der Beistellmodule mit ihrer Belegung ("modul" = wievieltes Modul)"""
        ist = {k["taste"]: k for k in eintraege if k.get("taste")}
        je = cisco_geraete.MODULE.get(cisco_geraete.modul(c)[0], (1, {}))[0]
        return [{"taste": i, "modul": (i - cisco_geraete.TASTEN - 1) // je + 1, "art": ist.get(i, {}).get("art") or "kurzwahl",
                 "number": ist.get(i, {}).get("number", ""), "label": ist.get(i, {}).get("label", "")} for i in cisco_geraete.modultasten(c)]

    def telefone() -> list[dict]:
        """Alle Cisco-Telefone mit den Nummern ihrer Leitungen (Benutzerseite)"""
        return [{"name": n, "nummern": [str(l["nummer"]) for l in g["cisco"].get("leitungen") or []] or [str(g["number"])]}
                for n, g in sorted(app.config["PHONEAPP_MOBILE"]["mobiles"]().items()) if g.get("cisco")]

    def kurzwahl_telefone() -> list[dict]:
        """8845/88xx mit ihren Kurzwahltasten, im Format der Pools der CME (Tab Telefonbuch)"""
        kw = db.get("cisco", {}).get("kurzwahl", {})
        return [{"tag": n, "desc": n, "type": cisco_geraete.typ(g["cisco"]),
                 "lines": [str(l["nummer"]) for l in g["cisco"].get("leitungen") or []], "speed": [{f: k[f] for f in ("number", "label", "art") if f in k} for k in cisco_geraete.am_telefon(kw.get(g["cisco"]["mac"]))],
                 "ohne_platz": [k.get("label") or k["number"] for k in ohne_platz(g["cisco"], kw.get(g["cisco"]["mac"]))],
                 "modul": modul_belegung(g["cisco"], kw.get(g["cisco"]["mac"], [])),
                 "frei": tasten_frei(g["cisco"]), "tasten": tasten_belegung(g["cisco"], kw.get(g["cisco"]["mac"], []))}
                for n, g in sorted(app.config["PHONEAPP_MOBILE"]["mobiles"]().items())
                if (g.get("cisco") or {}).get("modell") == "8845"]

    def kurzwahl_setzen(name: str, eintraege: list[dict], neustart: bool) -> None:
        t = next((x for x in kurzwahl_telefone() if x["tag"] == name), None)
        if t is None:
            raise ValueError(f"Ein Telefon {name} mit Kurzwahltasten gibt es nicht.")
        mac = app.config["PHONEAPP_MOBILE"]["mobiles"]()[name]["cisco"]["mac"]
        module = {x["taste"] for x in t["modul"]}
        auf = [k for k in eintraege if k.get("taste") in module]
        eintraege = [k for k in eintraege if k.get("taste") not in module]
        if len({k["taste"] for k in auf}) != len(auf):
            raise ValueError("Jede Taste geht nur einmal.")
        if any((k.get("taste") or 0) > cisco_geraete.TASTEN for k in eintraege):
            raise ValueError("Das Beistellmodul dieses Telefons hat sich geändert. Bitte die Seite neu laden.")
        if t["tasten"] is not None:          # die Art bestimmt die Leitungsvorlage, dahinter der Eintrag
            arten = {x["taste"]: "" if x["frei"] else x["art"] for x in t["tasten"]}
            if any(k.get("taste") not in arten for k in eintraege):
                raise ValueError("Die Leitungsvorlage dieses Telefons hat sich geändert. Bitte die Seite neu laden.")
            if len({k["taste"] for k in eintraege}) != len(eintraege):
                raise ValueError("Jede Taste geht nur einmal.")
            platz = {taste: i for i, taste in enumerate(arten, 1)}
            eintraege = [{"platz": platz[k["taste"]], "number": k["number"], "label": k["label"],
                          **({} if art == "kurzwahl" else {"art": art})}
                         for k in eintraege for art in [arten[k["taste"]] or k.get("art") or "kurzwahl"]]
        elif len(eintraege) > t["frei"]:
            raise ValueError(f"An {name} sind nur {t['frei']} Tasten frei.")
        eintraege = eintraege + auf
        da = {str(n["number"]) for n in an.numbers()}
        for k in eintraege:
            if k.get("art") and k["number"] not in da:
                raise ValueError(f"Besetztanzeige: Den Anschluss {k['number']} gibt es nicht.")
        with sperre:
            doc = db.get("cisco", {})
            kw = doc.setdefault("kurzwahl", {})
            if t["tasten"] is not None:      # was gerade keine Taste hat, ist im Formular nicht zu sehen und bleibt
                eintraege = eintraege + ohne_platz(app.config["PHONEAPP_MOBILE"]["mobiles"]()[name]["cisco"], kw.get(mac, []))
            kw[mac] = eintraege
            if not eintraege:
                del kw[mac]
            db.put("cisco", doc)
        dateien_neu()
        if neustart:
            neustarten([name])

    gezeigt: dict[tuple[str, int], str] = {}            # (Gerät, Leitung) -> zuletzt bestätigter Stand

    def umleitung_zeigen(nummer: str = "", geraet: str = "") -> None:
        """Rufumleitung „immer“ am Display der 8845/88xx: nach einer Änderung (nummer) und nach jeder Anmeldung (geraet)"""
        um, a = app.config.get("UMLEITUNG"), agent()
        if um is None or a is None:
            return
        for name, g in app.config["PHONEAPP_MOBILE"]["mobiles"]().items():
            c = g.get("cisco") or {}
            if c.get("modell") != "8845":
                continue
            leitungen = c.get("leitungen") or [{"nummer": str(g["number"])}]
            if geraet and geraet.lower() not in {name.lower(), *(str(l.get("name", "")).lower() for l in leitungen)}:
                continue
            for i, l in enumerate(leitungen, 1):
                if nummer and l["nummer"] != nummer:
                    continue
                ziel = um.stand(l["nummer"])["immer"]
                if geraet and not ziel and gezeigt.get((name, i)) == "":
                    continue
                if a.umleitung_zeigen(name, i, {"voicemail": "*98", "ki": an.daten().ki_nummer or "*",
                                                 "assistenz": an.assistenz.stand(l["nummer"])["ki"] and an.daten().ki_nummer or "*"}.get(ziel, ziel), ziel == "voicemail"):
                    gezeigt[(name, i)] = ziel
                else:
                    print(f"Cisco: {name} hat die Anzeige der Rufumleitung nicht bestätigt", flush=True)

    app.config["CISCO"] = {"dateien_neu": dateien_neu, "telefone": telefone, "sperre": sperre, "kurzwahl_telefone": kurzwahl_telefone,
                           "kurzwahl_setzen": kurzwahl_setzen, "umleitung_zeigen": umleitung_zeigen}

    def mobil():
        return app.config["PHONEAPP_MOBILE"]

    @app.post("/api/cisco/uebernehmen")
    def cisco_uebernehmen():
        d = request.get_json(force=True) or {}
        name = str(d.get("name", "")).strip()

        def aendern(e: dict, alle: dict) -> None:
            if e.get("art") != "telefon":
                raise AppError("Nur Tischtelefone können Cisco-Telefone sein.")
            alt = e.get("cisco") or {}
            e["cisco"] = pruefen_mit_template(alle, name, e["number"], {
                k: d.get(k) for k in ("modell", "mac", "port", "typ", "template")})
            if e["cisco"]["modell"] == "8845":          # andere MAC: weitere Leitungen bleiben
                e["cisco"]["leitungen"] += (alt.get("leitungen") or [])[1:]

        key = mobil()["aendern"](name, aendern, neustart=True)
        return jsonify(ok=True, name=key)

    @app.put("/api/cisco/mac/<name>")
    def cisco_mac(name):
        """{"mac": "…", "typ": "8865" (freiwillig)}: anderes Telefon oder Tippfehler. Nummern, Telefonvorlage, Tasten,
        Kurzwahlen und Abweichungen ziehen mit um; wechselt die Baureihe (8845 → 6901), passen sie nicht mehr: Dann gilt das
        Standard-Telefonvorlage der neuen, nur die Hauptnummer bleibt. ATA und WebexBoard wechseln die Reihe nicht. Das Gerät bekommt ein neues Kennwort: Das bisherige Telefon behält seine
        letzte Datei und meldete sich sonst weiter unter dem gleichen Namen an. Ein ATA wechselt mit beiden Ports."""
        d = request.get_json(force=True) or {}
        mit = []

        def aendern(e: dict, alle: dict) -> None:
            c = e.get("cisco")
            if not c:
                raise AppError("Das ist kein Cisco-Telefon.")
            alt = c["mac"]
            key = next(k for k, v in alle.items() if v is e)
            typ = str(d.get("typ") or c.get("typ") or c["modell"])
            modell = next((m for m, t in cisco_geraete.REIHEN.items() if typ in t), c["modell"])
            wechsel = modell != c["modell"]
            if "jabber" in (modell, c["modell"]) or (wechsel and {modell, c["modell"]} & {"ata", "webexboard"}):
                raise AppError("Dieses Modell lässt sich nicht umstellen. Bitte das Gerät löschen und neu eintragen.")
            neu = pruefen(alle, key, e["number"], {**c, "modell": modell, "mac": d.get("mac"), "typ": typ})
            mac = neu["mac"]
            betroffen = [(key, e)]
            if c["modell"] == "ata" and mac != alt:
                betroffen += [(k, v) for k, v in alle.items() if v is not e and (v.get("cisco") or {}).get("modell") == "ata"
                              and v["cisco"]["mac"] == alt]
                for k, v in betroffen[1:]:
                    pruefen(alle, k, v["number"], {**v["cisco"], "mac": mac})
            c.pop("typ", None)
            if neu.get("typ"):
                c["typ"] = neu["typ"]
            if not cisco_geraete.modul({**c, "modell": modell})[1]:
                c.pop("modul", None)
            if wechsel:
                with sperre:
                    doc = db.get("cisco", {})
                    for feld in ("kurzwahl", "softkeys_geraete", "tasten_geraete"):
                        doc.get(feld, {}).pop(alt, None)
                    doc.get("anpassungen", {}).pop(cisco_geraete.dateiname(c["modell"], alt), None)
                    db.put("cisco", doc)
                c.update(modell=modell, leitungen=neu["leitungen"])
                c.pop("sicher", None)
                c.pop("template", None)
                if tid := cisco_templates.waehlen(doc, {}, modell, None):
                    c["template"] = tid
            if mac == alt:
                return
            with sperre:
                doc = db.get("cisco", {})
                for feld in ("kurzwahl", "softkeys_geraete", "tasten_geraete"):
                    x = doc.get(feld, {})
                    x.pop(mac, None)                      # Rest eines früher gelöschten Telefons
                    if alt in x:
                        x[mac] = x.pop(alt)
                anp = doc.get("anpassungen", {})
                for _, v in betroffen:
                    port = v["cisco"].get("port") or 1
                    von, nach = (cisco_geraete.dateiname(c["modell"], m, port) for m in (alt, mac))
                    anp.pop(nach, None)
                    if von in anp:
                        anp[nach] = anp.pop(von)
                db.put("cisco", doc)
            for k, v in betroffen:
                v["cisco"]["mac"] = mac
                v["password"] = new_pw()
                v["set"] = time.strftime("%Y-%m-%d %H:%M")
                if k != key:
                    mit.append(k)

        key = mobil()["aendern"](name, aendern, neustart=True)
        neustarten(mit)
        print(f"Cisco: {', '.join([key, *mit])} MAC-Adresse oder Typ geändert", flush=True)
        return jsonify(ok=True, name=key, mit=mit)

    @app.put("/api/cisco/leitungen/<name>")
    def cisco_leitungen(name):
        """{"nummern": ["22", "23"]}: weitere Leitungen (ab Taste 2) des Telefons; es startet danach neu"""
        nummern = (request.get_json(force=True) or {}).get("nummern")
        if not isinstance(nummern, list):
            raise AppError("Nummern fehlen.")
        nummern = [an.device_number(str(n).strip()) for n in nummern]

        def aendern(e: dict, alle: dict) -> None:
            leitungen_setzen(alle, next(k for k, v in alle.items() if v is e), nummern)

        key = mobil()["aendern"](name, aendern, neustart=True)
        print(f"Cisco: {key} hat {len(nummern) + 1} Leitung(en)", flush=True)
        return jsonify(ok=True, name=key)

    @app.put("/api/cisco/modul/<name>")
    def cisco_modul(name):
        """{"art": "BEKEM", "anzahl": 1} oder {"art": ""}: Beistellmodule des Telefons; es startet danach neu"""
        d = request.get_json(force=True) or {}
        art, anzahl = str(d.get("art") or ""), d.get("anzahl", 1)
        if art and (art not in cisco_geraete.MODULE or not isinstance(anzahl, int) or isinstance(anzahl, bool) or anzahl < 1):
            raise AppError("Beistellmodul unbekannt.")

        def aendern(e: dict, alle: dict) -> None:
            c = e.get("cisco") or {}
            c.pop("modul", None)
            if art:
                hoechstens = cisco_geraete.MODULE[art][1].get(cisco_geraete.typ(c), 0) if c else 0
                if not hoechstens:
                    raise AppError(f"{art} passt nicht zu diesem Telefon.")
                if anzahl > hoechstens:
                    raise AppError(f"Höchstens {hoechstens} Beistellmodule an diesem Telefon.")
                c["modul"] = {"art": art, "anzahl": anzahl}

        key = mobil()["aendern"](name, aendern, neustart=True)
        print(f"Cisco: {key} Beistellmodule {f'{anzahl} x {art}' if art else 'keine'}", flush=True)
        return jsonify(ok=True, name=key)

    @app.put("/api/cisco/verschluesselung/<name>")
    def cisco_verschluesselung(name):
        """{"an": true|false}: Signalisierung per TLS und Sprache per SRTP; das Telefon startet danach neu"""
        an_ = (request.get_json(force=True) or {}).get("an")
        if not isinstance(an_, bool):
            raise AppError("Angabe fehlt.")
        if an_ and not tls():
            raise AppError("Das Zertifikat für die Telefone fehlt.")

        def aendern(e: dict, alle: dict) -> None:
            c = e.get("cisco") or {}
            if c.get("modell") != "8845":
                raise AppError("Verschlüsselung gibt es nur für Telefone der Reihe 8800.")
            if an_:
                c["sicher"] = True
            else:
                c.pop("sicher", None)

        key = mobil()["aendern"](name, aendern, neustart=True)
        print(f"Cisco: {key} Verschlüsselung {'ein' if an_ else 'aus'}", flush=True)
        return jsonify(ok=True, name=key)

    @app.post("/api/cisco/neustart/<name>")
    def cisco_neustart(name):
        e = next((v for k, v in mobil()["mobiles"]().items() if k.lower() == name.lower()), None)
        if e is None:
            raise AppError("Unbekanntes Gerät.")
        if not e.get("cisco"):
            raise AppError("Das ist kein Cisco-Telefon.")
        a = agent()
        gesendet = False
        if a is not None:
            try:
                gesendet = bool(a.neustart(next(k for k in mobil()["mobiles"]() if k.lower() == name.lower())))
            except Exception as ex:  # noqa: BLE001
                print(f"Cisco: Neustart von {name} gescheitert ({type(ex).__name__})", flush=True)
        return jsonify(ok=True, gesendet=gesendet)

    def angelegt() -> set[str]:
        s = set()
        for v in mobil()["mobiles"]().values():
            c = v.get("cisco")
            if c:
                s.add(c["mac"])
                if c.get("modell") == "ata" and int(c.get("port") or 1) == 2:   # Port 2 meldet ATA<MAC[2:]>01
                    s.add(c["mac"][2:] + "01")
        return s

    def ausgeblendet() -> set[str]:
        return set(db.get("cisco", {}).get("ausgeblendet", []))

    def erkannt() -> dict[str, str]:
        """{MAC: Typ} aller Telefone, die der Dienst cisco schon gesehen und erkannt hat, auch der eingetragenen"""
        aus = {}
        for p in (cisco_dir() / "gesehen").glob("*.json"):
            try:
                j = json.loads(p.read_text(encoding="utf-8"))
                typ = "ata" if str(j.get("datei", "")).startswith("ATA") else str(j.get("typ") or "")
                if any(typ in t for t in cisco_geraete.REIHEN.values()):
                    aus[cisco_geraete.normal_mac(p.stem)] = typ
            except (OSError, ValueError, AttributeError):
                continue
        return aus

    @app.get("/api/cisco/gesehen")
    def cisco_gesehen():
        ordner = cisco_dir() / "gesehen"
        weg = angelegt() | ausgeblendet()
        orte = {s["id"]: s["name"] for s in an.daten().standorte}
        aus = []
        try:
            dateien = sorted(ordner.glob("*.json"))
        except OSError:
            dateien = []
        for p in dateien:
            try:
                mac = cisco_geraete.normal_mac(p.stem)
                if mac in weg:
                    continue
                j = json.loads(p.read_text(encoding="utf-8"))
                try:                      # der Dienst schreibt Ortszeit mit Zone, die Seite erwartet Sekunden
                    zeit = int(datetime.strptime(str(j["zeit"]), "%Y-%m-%dT%H:%M:%S%z").timestamp())
                except (KeyError, ValueError):
                    zeit = int(p.stat().st_mtime)
            except (ValueError, OSError):
                continue
            if not isinstance(j, dict):
                continue
            typ = str(j.get("typ", ""))
            unterstuetzt = any(typ in t for t in cisco_geraete.REIHEN.values())
            sid, adresse = cisco_standort.standort_von(j.get("adresse")), str(j.get("adresse", ""))[:64]
            aus.append({"mac": mac, "datei": str(j.get("datei", ""))[:80], "adresse": adresse if sid is None else adresse.partition("/")[2],
                        "standort": "" if sid is None else orte.get(sid, ""),
                        "weg": str(j.get("weg", ""))[:16], "zeit": zeit, "typ": typ if unterstuetzt else "",
                        "modell_text": str(j.get("modell_text", ""))[:60] if typ else ""})
        return jsonify(aus)

    # Mit dem Admin-Tab der App gescannte MAC-Adressen für das Formular der Webseite; nur im Speicher, 30 min
    gescannt: dict[str, dict] = {}
    scan_nr = itertools.count(int(time.time()))          # steigt auch über einen Neustart: Die Webseite merkt sich die letzte

    def scans() -> list[dict]:
        weg = {v["cisco"]["mac"] for v in mobil()["mobiles"]().values() if v.get("cisco")}
        with sperre:
            for m in [m for m, x in gescannt.items() if m in weg or time.time() - x["zeit"] > 1800]:
                del gescannt[m]
            return sorted(({"mac": m, **x} for m, x in gescannt.items()), key=lambda x: -x["nr"])

    @app.post("/client/v1/admin/mac")
    def client_admin_mac():
        """{"device", "mac", "typ" (freiwillig)}: Admin-Tab der App. Gibt zurück, ob das Telefon schon eingetragen ist."""
        d = request.get_json(force=True) or {}
        von = mobil()["admin_pruefen"](str(d.get("device", "")).strip()[:40])
        if "cisco" in modul.aus(db):
            raise AppError("Das Modul Cisco-Telefone ist ausgeschaltet.")
        try:
            mac = cisco_geraete.normal_mac(d.get("mac"))
        except ValueError as e:
            raise AppError(str(e)) from None
        da = [(k, v) for k, v in mobil()["mobiles"]().items() if (v.get("cisco") or {}).get("mac") == mac]
        if da:
            return jsonify(ok=True, mac=mac, geraet=da[0][0], nummer=str(da[0][1]["number"]))
        typ = str(d.get("typ") or "")
        if typ != "ata" and not any(typ in t for t in cisco_geraete.REIHEN.values()):
            typ = ""
        with sperre:
            gescannt.pop(mac, None)
            gescannt[mac] = {"typ": typ, "von": von, "zeit": int(time.time()), "nr": next(scan_nr)}
            while len(gescannt) > 50:
                del gescannt[next(iter(gescannt))]
        print(f"Cisco: MAC-Adresse gescannt von {von}", flush=True)
        return jsonify(ok=True, mac=mac, geraet="", nummer="")

    @app.get("/api/cisco/gescannt")
    def cisco_gescannt():
        return jsonify(ok=True, liste=scans())

    @app.delete("/api/cisco/gescannt/<mac>")
    def cisco_gescannt_weg(mac):
        with sperre:
            gescannt.pop(mac.upper(), None)
        return jsonify(ok=True)

    @app.post("/api/cisco/gesehen/<mac>/ausblenden")
    def cisco_ausblenden(mac):
        try:
            m = cisco_geraete.normal_mac(mac)
        except ValueError as e:
            raise AppError(str(e)) from None
        with sperre:
            doc = db.get("cisco", {})
            liste = sorted(set(doc.get("ausgeblendet", [])) | {m})
            doc["ausgeblendet"] = liste
            db.put("cisco", doc)
        return jsonify(ok=True)

    def zaehler() -> dict:
        ordner = cisco_dir()
        try:
            ton = sum(1 for p in ordner.glob("*.raw") if p.is_file())
            bild = sum(1 for p in (ordner / "Desktops").rglob("*")
                       if p.is_file() and p.suffix.lower() in (".png", ".jpg")
                       and not p.stem.lower().endswith(("-tn", "_thumb")) and "_thumb_" not in p.stem.lower())
        except OSError:
            ton = bild = 0
        return {"klingeltoene": ton, "hintergruende": bild}

    def uebersicht() -> dict:
        return {"verwalter": db.get("cisco", {}).get("verwalter", ""), "modul_an": "cisco" not in modul.aus(db), "firmware": firmware(), **zaehler(),
                "templates": [{k: t[k] for k in ("id", "name", "modell")}
                              for t in db.get("cisco", {}).get("templates", [])]}

    @app.get("/api/cisco")
    def cisco_uebersicht():
        return jsonify(ok=True, erkannt=erkannt(), standorte=app.config["CISCO_STANDORTE"](), **uebersicht())

    @app.put("/api/cisco/verwalterkennwort")
    def cisco_verwalterkennwort():
        """{"kennwort": "4 bis 15 Buchstaben oder Ziffern" oder "", "neustart": bool}: Kennwort der Verwaltereinstellungen am Telefon, für
        alle Telefone gleich. Buchstaben sind am 88xx schneller getippt als Ziffern (dort 4- bis 5-mal drücken); keine Umlaute und Zeichen."""
        b = request.get_json(force=True) or {}
        kw = str(b.get("kennwort") or "").strip()
        if kw and not re.fullmatch(r"[A-Za-z0-9]{4,15}", kw):
            raise AppError("Das Kennwort besteht aus 4 bis 15 Buchstaben (ohne Umlaute) oder Ziffern, damit es sich am Telefon eingeben lässt.")
        with sperre:
            doc = db.get("cisco", {})
            doc["verwalter"] = kw
            db.put("cisco", doc)
        dateien_neu()
        telefone = [n for n, v in mobil()["mobiles"]().items() if v.get("cisco") and v["cisco"].get("modell") != "ata"]
        if b.get("neustart"):
            neustarten(telefone)
        print(f"Cisco: Verwalterkennwort {'gesetzt' if kw else 'entfernt'}, {len(telefone)} Telefon(e)", flush=True)
        return jsonify(ok=True, telefone=len(telefone), **uebersicht())

    @app.post("/api/cisco/dateien")
    def cisco_dateien():
        f = request.files.get("datei")
        if f is None or not f.filename:
            raise AppError("Keine Datei gewählt.")
        name = f.filename

        def firmware_merken(fertig: list[str]) -> None:      # unter der Sperre, gleich nach dem Ablegen
            jetzt = firmware()                                 # zugewiesen und noch da
            neu_fw = {}
            if HEADSET_LISTE in fertig and headsets(cisco_dir()):      # unlesbare Liste: nichts löschen
                headset_reste_weg(cisco_dir())
            for p in fertig:                                   # nur Typen ohne Firmware bekommen die neue
                if p.lower().endswith(".loads") and "/" not in p:
                    for ty in firmware_typen(p):
                        if not jetzt.get(ty):
                            neu_fw[ty] = p[:-len(".loads")]
            if neu_fw:
                doc = db.get("cisco", {})
                doc["firmware"] = {**doc.get("firmware", {}), **neu_fw}
                db.put("cisco", doc)
        try:
            fertig = hochladen(cisco_dir(), name, f.stream, sperre, firmware_merken)
        except OSError as e:
            print(f"Cisco: Hochladen gescheitert ({type(e).__name__})", flush=True)
            raise AppError("Die Datei ließ sich nicht ablegen.") from None
        print(f"Cisco: {len(fertig)} Datei(en) abgelegt", flush=True)
        dateien_neu()
        return jsonify(ok=True, dateien=len(fertig), **uebersicht())

    @app.delete("/api/cisco/firmware/<modell>")
    def cisco_firmware_weg(modell):
        if modell not in TYPEN:
            raise AppError("Telefontyp unbekannt.")
        with sperre:
            doc = db.get("cisco", {})
            name = doc.get("firmware", {}).pop(modell, None)
            db.put("cisco", doc)
            if name and name != Path(name).name:
                name = None
            benutzt = {v for k, v in doc.get("firmware", {}).items()} \
                | {t.get("firmware") for t in doc.get("templates", [])}
            if name and name not in benutzt:
                for p in cisco_dir().iterdir():          # Namen genau vergleichen, kein Muster
                    if p.is_file() and p.name.startswith(name + ".") and p.name.lower().endswith(ENDUNGEN):
                        p.unlink()
        dateien_neu()
        return jsonify(ok=True, **uebersicht())

    cisco_templates.register(app, {"db": db, "sperre": sperre, "dateien_neu": dateien_neu, "umgebung": umgebung,
                                   "anzeige_fn": anzeige_fn, "neustarten": neustarten, "mobil": mobil})
    cisco_softkeys.register(app, {"db": db, "sperre": sperre, "dateien_neu": dateien_neu, "umgebung": umgebung,
                                   "anzeige_fn": anzeige_fn, "neustarten": neustarten, "mobil": mobil})
    cisco_tasten.register(app, {"db": db, "sperre": sperre, "dateien_neu": dateien_neu, "neustarten": neustarten, "mobil": mobil,
                                "anschluesse": lambda: [{"nummer": str(n["number"]), "name": n["name"]} for n in an.numbers()]})
    import cisco_medien             # Hintergründe, Klingeltöne, Firmware je Telefontyp, Sprache, Anpassungen
    cisco_medien.register(app, {"db": db, "sperre": sperre, "dateien_neu": dateien_neu, "firmware": firmware,
                                "umgebung": umgebung, "anzeige_fn": anzeige_fn, "neustarten": neustarten,
                                "uebersicht": uebersicht, "mobil": mobil})

    vpn_ablegen.append(cisco_vpn.register(app, an, {"db": db, "sperre": sperre, "dateien_neu": dateien_neu, "neustarten": neustarten, "mobil": mobil, "fehler": AppError}))

    import cisco_standort           # Cisco-Telefone an Standorten mit Standort-Proxy
    cisco_standort.register(app, an, {"umgebung": umgebung, "anzeige_fn": anzeige_fn, "cisco_dir": cisco_dir})

    def schleife() -> None:
        while True:
            time.sleep(INTERVALL)
            try:
                dateien_neu()
                vpn_ablegen[0]()
            except Exception as e:  # noqa: BLE001
                print(f"Cisco: Abgleich gescheitert ({type(e).__name__})", flush=True)

    def starten() -> None:
        try:
            dateien_neu()
            vpn_ablegen[0]()         # legt den Ordner an, bevor der Dienst cisco-vpn ihn einbindet
        except Exception as e:  # noqa: BLE001
            print(f"Cisco: Start gescheitert ({type(e).__name__})", flush=True)
        threading.Thread(target=schleife, daemon=True, name="cisco-dateien").start()

    return {"dateien_neu": dateien_neu, "starten": starten}
