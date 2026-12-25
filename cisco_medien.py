"""Tab „Cisco-Telefone“ ohne CME: Hintergrundbilder, Klingeltöne, Telefon-Firmware je Telefontyp, Sprache der
Telefone und Anpassungen der Telefondateien (wie die Karten der alten Oberfläche mit CME).

Alles liegt im Volume `cisco` (CISCO_DIR), der Dienst `cisco` liefert es per TFTP/HTTP aus. Umrechnen von Bildern
und Tönen wie mit CME (media.py), Anpassungen als Regeln wie phonecfg.py (Dokument `cisco`, Feld `anpassungen`).
Wird aus cisco_web.register eingehängt; Oberfläche: static/cisco_dateien.js."""
from __future__ import annotations

import hashlib
import io
import os
import re
import shutil
import tarfile
import tempfile
import threading
import zlib
from pathlib import Path

from flask import Response, jsonify, request

import cisco_geraete
import cisco_web
import media
import phonecfg
from phoneapp import AppError

WALL_DIR = "Desktops/800x480x24"
APP_DIR = "Klingeltoene-Apps"           # dieselben Töne in besserer Qualität für die Softphones (WAV)
EIGEN = "medien-eigen"                  # {"von": {<datei>: <benutzer>}, "ton": {<anschluss>: <datei>}, "gesperrt": bool}
MAX_JE_BENUTZER = 20
WALL_KOPF = "<CiscoIPPhoneImageList>"
RE_DATEI = re.compile(r"^[A-Za-z0-9_.\-]{1,80}$")
RE_LOCALE = re.compile(r"^CME-locale-([a-z]{2})_([A-Z]{2})-([A-Za-z_]{2,40})-[A-Za-z0-9_.\-]+\.tar$")
# Sprachpaket für den CUCM: alles (cm) oder nur die Telefone (po). Für 79xx nötig: Sie nehmen höchstens 850 Texte je
# Wörterbuch, im CME-Paket 14.1 stehen 1355 („Error Updating Locale“, 7965 am 24.12.2026)
RE_LOCALE_COP = re.compile(r"^(?:cm|po)-locale-([a-z]{2})_([A-Z]{2})-[A-Za-z0-9_.\-]+\.cop\.(?:sgn|sha512)$")
# Kennung in Ciscos Liste -> Headset (aus HeadsetConfigTemplate.json im Paket 4-0-0001-1)
HEADSET_NAME = {"7up": "320", "7up-ms": "320 MS", "ddp": "520, 530", "md": "560 (561, 562)", "crush": "720 (721, 722)",
                "crush-ms": "720 MS (721, 722)", "sk": "730", "dongle": "USB HD Adapter"}
# Töne aller Länder (…/tftp/<land>/g3-tones.xml, g4-tones.xml), dazu Ansagetöne für den CUCM, die hier niemand braucht
RE_TOENE_COP = re.compile(r"^cm-locale-combined_network-[A-Za-z0-9_.\-]+\.cop\.(?:sgn|sha512)$")
RE_JAR = re.compile(r"^[A-Za-z0-9_.\-]{1,64}\.jar$")
MAX_LOCALE = 150 * 1024 * 1024
MAX_COP = 600 * 1024 * 1024             # das ganze Paket entpackt, benutzt werden nur die .jar der Telefone
TYP_NAME = {t: "ATA 191/192" if t == "ata" else "Cisco Jabber" if t == "jabber" else f"Cisco {t}" for t in cisco_web.TYPEN}


def firmware_fuer(load):
    """Telefontypen einer Firmware zum Anzeigen. Auch Geräte, die telrise nicht einrichtet (ATA 190, 3905): nur der Name,
    zuweisen lässt sie sich nicht."""
    typen = cisco_web.firmware_typen(load + ".loads")
    if typen:
        return [TYP_NAME.get(t, t) for t in typen]
    m = re.match(r"(?:(ata)|cp-?|sip|sccp)(\d{3,4})(?!\d)", load, re.I)
    return [f"Cisco {'ATA ' if m[1] else ''}{m[2]}"] if m else []


def _datei(name: str) -> str:
    if not RE_DATEI.match(name or "") or name.startswith("."):
        raise AppError("Ungültiger Dateiname.")
    return name


def _lesen(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _schreiben(p: Path, daten, modus=0o644) -> None:
    cisco_geraete._atomar(p, daten, modus)


def load_dateien(ordner: Path, load: str) -> set[str]:
    """Dateien einer Firmware im Ordner: die .loads, die darin genannten Dateien und alle `<load>.*`"""
    namen = {f"{load}.loads"}
    try:
        text = (ordner / f"{load}.loads").read_bytes().decode("latin-1")
    except OSError:
        text = ""
    namen |= set(re.findall(r"[A-Za-z0-9_.\-]+\.(?:sbn|sebn|sgn|zz|bin|loads)(?![A-Za-z0-9_.\-])", text))
    try:
        namen |= {p.name for p in ordner.iterdir() if p.name.startswith(load + ".")}
    except OSError:
        pass
    return {n for n in namen if RE_DATEI.match(n) and (ordner / n).is_file()}


def cop_auspacken(paket: Path) -> None:
    """COP-Sprachpaket durch das TAR darin ersetzen: kurze Signatur, tar.gz, darin <paket>.tar mit den Dateien"""
    ohne = paket.with_suffix(".ohne")
    with open(paket, "rb") as ein, open(ohne, "wb") as aus:
        kopf = ein.read(65536)
        anfang = kopf.find(b"\x1f\x8b\x08")
        if anfang < 0:
            raise AppError("Kein gültiges Sprachpaket.")
        aus.write(kopf[anfang:])
        shutil.copyfileobj(ein, aus, 1 << 20)
    os.replace(ohne, paket)
    with tarfile.open(paket, "r:gz") as tar:
        innen = next((t for t in tar if t.isfile() and t.name.lower().endswith(".tar")), None)
        if innen is None:
            raise AppError("Kein gültiges Sprachpaket.")
        if innen.size > MAX_COP:
            raise AppError("Sprachpaket zu groß (höchstens 150 MB).")
        with tar.extractfile(innen) as ein, open(ohne, "wb") as aus:
            shutil.copyfileobj(ein, aus, 1 << 20)
    os.replace(ohne, paket)


def loads(ordner: Path) -> list[str]:
    try:
        return sorted(p.name[:-len(".loads")] for p in ordner.glob("*.loads") if p.is_file())
    except OSError:
        return []


def register(app, ctx: dict) -> None:
    db, sperre, dateien_neu = ctx["db"], ctx["sperre"], ctx["dateien_neu"]
    ordner = cisco_web.cisco_dir

    def doc() -> dict:
        return db.get("cisco", {})

    def geraete() -> dict:
        return ctx["mobil"]()["mobiles"]()

    def neustart(namen) -> None:
        namen = list(namen)
        if not namen:
            return
        if cisco_web.ASYNC:
            threading.Thread(target=ctx["neustarten"], args=(namen,), daemon=True, name="cisco-neustart").start()
        else:
            ctx["neustarten"](namen)

    def hochgeladen(feld="file", grenze=media.MAX_UPLOAD) -> tuple[str, bytes]:
        f = request.files.get(feld)
        if f is None or not f.filename:
            raise AppError("Keine Datei gewählt.")
        daten = f.read(grenze + 1)
        if len(daten) > grenze:
            raise AppError(f"Datei zu groß (höchstens {grenze // 1048576} MB).")
        return f.filename, daten

    # ---------------- Wem gehört was, Klingelton der Softphones ----------------

    def eigen() -> dict:
        d = db.get(EIGEN, {})
        d.setdefault("von", {})
        d.setdefault("ton", {})
        return d

    def ich() -> dict:
        f = app.config.get("ANGEMELDET")
        return (f() if f else None) or {"admin": True, "key": ""}

    def platz_pruefen() -> None:
        u = ich()
        if not u.get("admin") and sum(v == u.get("key") for v in eigen()["von"].values()) >= MAX_JE_BENUTZER:
            raise AppError(f"Höchstens {MAX_JE_BENUTZER} eigene Dateien, bitte zuerst eine löschen.")

    def merken(datei: str) -> None:
        d = eigen()
        d["von"][datei] = ich().get("key") or ""
        db.put(EIGEN, d)

    def vergessen(datei: str) -> None:
        d = eigen()
        d["von"].pop(datei, None)
        d["ton"] = {n: t for n, t in d["ton"].items() if t != datei}
        db.put(EIGEN, d)

    def app_ton(datei: str) -> bytes | None:
        """WAV für die Softphones: die gute Fassung, bei älteren Tönen die des Telefons mit einer Pause dahinter"""
        o = ordner()
        try:
            return (o / APP_DIR / f"{Path(datei).stem}.wav").read_bytes()
        except OSError:
            pass
        try:
            return media.ulaw_to_wav((o / datei).read_bytes() + b"\xff" * (2 * media.RING_RATE))
        except OSError:
            return None

    kennungen: dict[str, tuple] = {}

    def ton_stand(nummer: str) -> dict:
        """Klingelton der Softphones dieser Nummer: {name, id} oder {} (Ton der App). id ändert sich mit dem Inhalt"""
        datei = eigen()["ton"].get(nummer, "")
        if not datei:
            return {}
        o = ordner()
        p = next((x for x in (o / APP_DIR / f"{Path(datei).stem}.wav", o / datei) if x.is_file()), None)
        if p is None:
            return {}
        s = p.stat()
        marke = (str(p), s.st_mtime_ns, s.st_size)
        if kennungen.get(datei, (None,))[0] != marke:
            kennungen[datei] = (marke, hashlib.sha256(p.read_bytes()).hexdigest()[:12])
        name = next((r["display"] for r in ring_listen()["RingList.xml"] if r["file"] == datei), Path(datei).stem)
        return {"name": name, "id": kennungen[datei][1]}

    def ton_daten(nummer: str) -> bytes | None:
        datei = eigen()["ton"].get(nummer, "")
        return app_ton(datei) if datei else None

    @app.put("/api/eigen/klingelton/<nummer>")
    def eigen_klingelton(nummer):
        datei = str((request.get_json(force=True) or {}).get("datei") or "")
        if not re.fullmatch(r"[0-9]{1,20}", nummer):
            raise AppError("Unbekannte Nummer.")
        if datei and not any(r["file"] == datei for r in ring_listen()["RingList.xml"]):
            raise AppError("Unbekannter Klingelton.")
        if datei and app_ton(datei) is None:
            raise AppError("Dieser Klingelton liegt nicht auf dem Server.")
        with sperre:
            d = eigen()
            d["ton"].pop(nummer, None)
            if datei:
                d["ton"][nummer] = datei
            db.put(EIGEN, d)
        return jsonify(ok=True)

    @app.put("/api/cisco/medien/benutzer")
    def cisco_medien_benutzer():
        an = (request.get_json(force=True) or {}).get("an")
        if not isinstance(an, bool):
            raise AppError("an fehlt.")
        with sperre:
            db.put(EIGEN, {**eigen(), "gesperrt": not an})
        return jsonify(ok=True)

    # ---------------- Hintergrundbilder ----------------

    def wall_liste() -> list[dict]:
        return media.parse_wall_list(_lesen(ordner() / WALL_DIR / "List.xml"))

    def wall_schreiben(liste: list[dict]) -> None:
        _schreiben(ordner() / WALL_DIR / "List.xml", media.build_wall_list(liste))

    # ---------------- Klingeltöne ----------------

    def ring_listen() -> dict[str, list[dict]]:
        """Vorhandene Listen; RingList.xml gibt es immer"""
        aus = {}
        for n in media.RING_LISTS:
            p = ordner() / n
            if p.is_file() or n == "RingList.xml":
                aus[n] = media.parse_ring_list(_lesen(p))
        return aus

    def medien_liste() -> dict:
        o, von, wer = ordner(), eigen()["von"], ich()

        def wem(datei: str) -> dict:
            v = von.get(datei, "")
            return {"eigen": bool(v) and v == wer.get("key"), **({"von": v} if wer.get("admin") else {})}
        walls = [{"name": Path(w["file"]).stem, "datei": w["file"], "thumb": w["thumb"], **wem(w["file"]),
                  "da": (o / WALL_DIR / w["file"]).is_file()} for w in wall_liste()]
        rings = [{"name": r["display"], "datei": r["file"], "da": (o / r["file"]).is_file(), **wem(r["file"])}
                 for r in ring_listen()["RingList.xml"]]
        return {"hintergruende": walls, "klingeltoene": rings}

    app.config["MEDIEN"] = {"liste": medien_liste, "erlaubt": lambda: not eigen().get("gesperrt"),
                            "von": lambda datei: eigen()["von"].get(datei) or None,
                            "ton": lambda nummer: eigen()["ton"].get(nummer, ""), "stand": ton_stand, "daten": ton_daten}

    @app.get("/api/cisco/medien")
    def cisco_medien():
        return jsonify(ok=True, **medien_liste(), benutzer=not eigen().get("gesperrt"))

    @app.get("/api/cisco/medien/bild/<name>")
    def cisco_bild(name):
        name = _datei(name)
        if not any(name in (w["file"], w["thumb"]) for w in wall_liste()):
            raise AppError("Unbekanntes Bild.")
        try:
            daten = (ordner() / WALL_DIR / name).read_bytes()
        except OSError:
            raise AppError("Bild fehlt.") from None
        return Response(daten, mimetype="image/png", headers={"Cache-Control": "no-cache"})

    @app.post("/api/cisco/hintergrund")
    def cisco_hintergrund_neu():
        dateiname, daten = hochgeladen()
        slug = media.slugify(request.form.get("name") or Path(dateiname).stem)
        if not media.RE_SLUG.match(slug):
            raise AppError("Name: Buchstaben, Ziffern, _ und -, höchstens 40 Zeichen.")
        try:
            voll, klein = media.convert_image(daten)
        except media.MediaError as e:
            raise AppError(str(e)) from None
        with sperre:
            platz_pruefen()
            liste = wall_liste()
            if any(Path(w["file"]).stem.lower() == slug.lower() for w in liste):
                raise AppError(f"Ein Hintergrundbild „{slug}“ gibt es schon.")
            _schreiben(ordner() / WALL_DIR / f"{slug}.png", voll)
            _schreiben(ordner() / WALL_DIR / f"{slug}_thumb.png", klein)
            liste.append({"image": f"TFTP:{WALL_DIR}/{slug}_thumb.png", "url": f"TFTP:{WALL_DIR}/{slug}.png"})
            wall_schreiben(liste)
            merken(f"{slug}.png")
        print(f"Cisco: Hintergrundbild {slug} abgelegt", flush=True)
        return jsonify(ok=True, name=slug, size=len(voll))

    @app.delete("/api/cisco/hintergrund/<datei>")
    def cisco_hintergrund_weg(datei):
        datei = _datei(datei)
        with sperre:
            liste = wall_liste()
            treffer = [w for w in liste if w["file"] == datei]
            if not treffer:
                raise AppError("Unbekanntes Hintergrundbild.")
            wall_schreiben([w for w in liste if w["file"] != datei])
            for w in treffer:
                for n in (w["file"], w["thumb"]):
                    if RE_DATEI.match(n) and not any(n in (x["file"], x["thumb"]) for x in liste if x not in treffer):
                        (ordner() / WALL_DIR / n).unlink(missing_ok=True)
            vergessen(datei)
        return jsonify(ok=True)

    @app.post("/api/cisco/klingelton")
    def cisco_klingelton_neu():
        dateiname, daten = hochgeladen()
        anzeige = (request.form.get("name") or "").strip() or Path(dateiname).stem.replace("_", " ")[:40]
        if not media.RE_DISPLAY.match(anzeige):
            raise AppError("Name am Telefon: Buchstaben, Ziffern, Leerzeichen und _.,()/+-, höchstens 40 Zeichen.")
        try:
            start = max(0.0, min(600.0, float(request.form.get("start") or 0)))
        except ValueError:
            raise AppError("Start: Sekunden als Zahl.") from None
        datei = (media.slugify(anzeige) or "Ton") + ".raw"
        try:
            roh, wav = media.convert_ringtone(daten, dateiname, start), media.app_klingelton(daten, dateiname, start)
        except media.MediaError as e:
            raise AppError(str(e)) from None
        with sperre:
            platz_pruefen()
            listen = ring_listen()
            if (ordner() / datei).exists() or any(r["file"].lower() == datei.lower() for r in listen["RingList.xml"]):
                raise AppError(f"Einen Klingelton {datei} gibt es schon.")
            _schreiben(ordner() / datei, roh)
            _schreiben(ordner() / APP_DIR / f"{Path(datei).stem}.wav", wav)
            merken(datei)
            for n, liste in listen.items():
                _schreiben(ordner() / n, media.build_ring_list(liste + [{"display": anzeige, "file": datei}]))
        print(f"Cisco: Klingelton {datei} abgelegt", flush=True)
        return jsonify(ok=True, file=datei, seconds=round(len(roh) / media.RING_RATE, 1))

    @app.get("/api/cisco/klingelton/<datei>")
    def cisco_klingelton_hoeren(datei):
        datei = _datei(datei)
        if not datei.lower().endswith(".raw") or not any(r["file"] == datei for r in ring_listen()["RingList.xml"]):
            raise AppError("Unbekannter Klingelton.")
        try:
            roh = (ordner() / datei).read_bytes()
        except OSError:
            raise AppError("Klingelton fehlt.") from None
        if request.args.get("app"):
            return Response(app_ton(datei), mimetype="audio/wav")
        return Response(media.ulaw_to_wav(roh), mimetype="audio/wav")

    @app.delete("/api/cisco/klingelton/<datei>")
    def cisco_klingelton_weg(datei):
        datei = _datei(datei)
        with sperre:
            listen = ring_listen()
            if not any(r["file"] == datei for liste in listen.values() for r in liste):
                raise AppError("Unbekannter Klingelton.")
            for n, liste in listen.items():
                if (ordner() / n).is_file():
                    _schreiben(ordner() / n, media.build_ring_list([r for r in liste if r["file"] != datei]))
            if datei.lower().endswith(".raw"):
                (ordner() / datei).unlink(missing_ok=True)
                (ordner() / APP_DIR / f"{Path(datei).stem}.wav").unlink(missing_ok=True)
            vergessen(datei)
        return jsonify(ok=True)

    # ---------------- Telefon-Firmware ----------------

    def firmware_stand() -> dict:
        o = ordner()
        zug = ctx["firmware"]()
        roh = doc().get("firmware", {})
        vorhanden = loads(o)
        geraete_je = {}
        for name, g in sorted(geraete().items()):
            c = g.get("cisco")
            if c:
                geraete_je.setdefault(cisco_geraete.typ(c), []).append(name)
        typen = []
        for ty in cisco_web.TYPEN:
            if ty in ("webexboard", "jabber") or (not geraete_je.get(ty) and not roh.get(ty)):   # Board: Firmware nicht über telrise
                continue
            auswahl = [l for l in vorhanden if ty in cisco_web.firmware_typen(l + ".loads")]
            typen.append({"typ": ty, "name": TYP_NAME.get(ty, ty), "geraete": geraete_je.get(ty, []),
                          "load": roh.get(ty) or None, "load_ok": bool(zug.get(ty)), "auswahl": auswahl})
        fw = []
        for l in vorhanden:
            dateien = load_dateien(o, l)
            groesse = 0
            for n in dateien:
                try:
                    groesse += (o / n).stat().st_size
                except OSError:
                    pass
            fw.append({"load": l, "typen": list(cisco_web.firmware_typen(l + ".loads")), "fuer": firmware_fuer(l), "dateien": len(dateien),
                       "groesse": groesse, "zugewiesen": [t for t, v in roh.items() if v == l],
                       "templates": [t["name"] for t in doc().get("templates", []) if t.get("firmware") == l]})
        try:
            frei = shutil.disk_usage(o).free
        except OSError:
            frei = None
        return {"typen": typen, "firmware": fw, "frei": frei, "namen": TYP_NAME,
                "headsets": [{**h, "name": HEADSET_NAME.get(h["modell"], h["modell"])} for h in cisco_web.headsets(o)]}

    @app.get("/api/cisco/firmware")
    def cisco_firmware():
        return jsonify(ok=True, **firmware_stand())

    @app.put("/api/cisco/firmware/<typ>")
    def cisco_firmware_zuweisen(typ):
        if typ not in cisco_web.TYPEN:
            raise AppError("Telefontyp unbekannt.")
        d = request.get_json(force=True) or {}
        load = str(d.get("load") or "").strip()
        if load and (not RE_DATEI.match(load) or not (ordner() / f"{load}.loads").is_file()):
            raise AppError("Diese Firmware gibt es nicht.")
        with sperre:
            x = doc()
            fw = x.get("firmware", {})
            if load:
                fw[typ] = load
            else:
                fw.pop(typ, None)
            x["firmware"] = fw
            db.put("cisco", x)
        dateien_neu()
        if d.get("neustart"):
            neustart(n for n, g in geraete().items() if g.get("cisco") and cisco_geraete.typ(g["cisco"]) == typ)
        return jsonify(ok=True, **firmware_stand())

    @app.delete("/api/cisco/firmware-datei/<load>")
    def cisco_firmware_loeschen(load):
        load = _datei(load)
        with sperre:
            o = ordner()
            if not (o / f"{load}.loads").is_file():
                raise AppError("Diese Firmware gibt es nicht.")
            if load in doc().get("firmware", {}).values():
                raise AppError("Die Firmware ist noch zugewiesen.")
            if t := next((t for t in doc().get("templates", []) if t.get("firmware") == load), None):
                raise AppError(f"Wird noch benutzt: Telefonvorlage „{t['name']}“.")
            andere = set()
            for l in loads(o):
                if l != load:
                    andere |= load_dateien(o, l)
            weg = load_dateien(o, load) - andere
            for n in weg:
                (o / n).unlink(missing_ok=True)
        print(f"Cisco: Firmware {load} gelöscht ({len(weg)} Dateien)", flush=True)
        return jsonify(ok=True, **firmware_stand())

    @app.delete("/api/cisco/headset-firmware")
    def cisco_headset_loeschen():
        with sperre:
            for n in (cisco_web.HEADSET_LISTE, cisco_web.HEADSET_VORGABEN):
                (ordner() / n).unlink(missing_ok=True)
            cisco_web.headset_reste_weg(ordner())
        print("Cisco: Headset-Firmware gelöscht", flush=True)
        return jsonify(ok=True, **firmware_stand())

    # ---------------- Sprache der Telefone ----------------

    def sprache_stand() -> dict:
        x = doc()
        ordnername, code = ctx["umgebung"](regeln=False)["sprache"]
        installiert = {s["code"]: s for s in x.get("sprachen", [])}
        auswahl = [{"code": cisco_geraete.SPRACHE_STANDARD, "name": "German_Germany",
                    # von Hand abgelegtes Paket (ohne Eintrag) zaehlt auch
                    "installiert": cisco_geraete.SPRACHE_STANDARD in installiert
                    or any((ordner() / "SIP_German_Germany").glob("*.jar"))}]
        auswahl += [{"code": c, "name": n, "eingebaut": True} for c, n in cisco_geraete.SPRACHE_EINGEBAUT.items()]
        for c, s in sorted(installiert.items()):
            if c not in (a["code"] for a in auswahl):
                auswahl.append({"code": c, "name": s["name"], "installiert": True})
        for a in auswahl:
            if a["code"] in installiert:
                a["paket"], a["dateien"] = installiert[a["code"]].get("paket", ""), installiert[a["code"]].get("dateien", 0)
        laender = sorted(p.name[6:] for p in ordner().glob("Toene_*") if (p / "g3-tones.xml").is_file())
        land = x.get("toene") or ""
        return {"sprache": code, "ordner": ordnername, "auswahl": auswahl,
                "toene": {"land": land if land in laender else "", "laender": laender, "paket": x.get("toene_paket", "") if laender else ""}}

    def toene_installieren(stream, name: str) -> int:
        """Töne aller Länder aus dem Paket; ersetzt die vorigen. Gibt die Zahl der Länder zurück"""
        o = ordner()
        o.mkdir(parents=True, exist_ok=True)
        stage = Path(tempfile.mkdtemp(prefix=".toene-", dir=str(o)))
        try:
            paket, neu = stage / "paket.tar", stage / "neu"
            neu.mkdir()
            with open(paket, "wb") as aus:
                shutil.copyfileobj(stream, aus, 1 << 20)
            try:
                cop_auspacken(paket)
                with tarfile.open(paket, "r:*") as tar:
                    for t in tar:
                        teile = t.name.split("/")
                        if not t.isfile() or t.size > 100_000 or len(teile) < 3 or teile[-3] != "tftp" \
                                or teile[-1] not in ("g3-tones.xml", "g4-tones.xml") or not re.fullmatch(r"[A-Za-z_]{2,40}", teile[-2]):
                            continue
                        ziel = neu / f"Toene_{teile[-2].lower()}"
                        ziel.mkdir(mode=0o755, exist_ok=True)
                        (ziel / teile[-1]).write_bytes(tar.extractfile(t).read())
                        os.chmod(ziel / teile[-1], 0o644)
            except (tarfile.TarError, OSError, EOFError, zlib.error):
                raise AppError("Kein gültiges Sprachpaket.") from None
            laender = [p for p in neu.iterdir() if (p / "g3-tones.xml").is_file()]
            if not laender:
                raise AppError("Im Paket sind keine Töne.")
            with sperre:
                for p in o.glob("Toene_*"):
                    if p.is_dir() and not p.is_symlink():
                        shutil.rmtree(p)
                for p in laender:
                    os.replace(p, o / p.name)
                x = doc()
                x["toene_paket"] = name
                db.put("cisco", x)
        finally:
            shutil.rmtree(stage, ignore_errors=True)
        print(f"Cisco: Töne von {len(laender)} Ländern installiert", flush=True)
        return len(laender)

    def alle_neu_starten() -> None:
        neustart(n for n, g in geraete().items() if g.get("cisco"))

    @app.get("/api/cisco/sprache")
    def cisco_sprache():
        return jsonify(ok=True, **sprache_stand())

    @app.put("/api/cisco/sprache")
    def cisco_sprache_setzen():
        d = request.get_json(force=True) or {}
        code = str(d.get("sprache") or "")
        if code not in (a["code"] for a in sprache_stand()["auswahl"]):
            raise AppError("Diese Sprache ist nicht installiert.")
        land = d.get("toene")
        if land is not None and land != "" and land not in sprache_stand()["toene"]["laender"]:
            raise AppError("Für dieses Land sind keine Töne installiert.")
        with sperre:
            x = doc()
            x["sprache"] = code
            if land is not None:
                x["toene"] = land
            db.put("cisco", x)
        dateien_neu()
        if d.get("neustart"):
            alle_neu_starten()
        return jsonify(ok=True, **sprache_stand())

    @app.post("/api/cisco/sprache")
    def cisco_sprache_hochladen():
        f = request.files.get("file")
        if f is None or not f.filename:
            raise AppError("Keine Datei gewählt.")
        name = Path(f.filename).name
        if RE_TOENE_COP.match(name):
            n = toene_installieren(f.stream, name)
            dateien_neu()
            return jsonify(ok=True, laender=n, **sprache_stand())
        m = RE_LOCALE.match(name) or RE_LOCALE_COP.match(name)
        if not m:
            raise AppError("Ein Sprachpaket von Cisco, z. B. po-locale-de_DE-14.3.1.5000-1.cop.sha512 oder "
                           "CME-locale-de_DE-German_Germany-14.1.14.1.tar.")
        cop = m.re is RE_LOCALE_COP
        code, ordnername = f"{m.group(1)}_{m.group(2)}", "" if cop else m.group(3)
        o = ordner()
        o.mkdir(parents=True, exist_ok=True)
        stage = Path(tempfile.mkdtemp(prefix=".sprache-", dir=str(o)))
        try:
            paket = stage / "paket.tar"
            with open(paket, "wb") as aus:
                kopiert = 0
                while True:
                    block = f.stream.read(1 << 20)
                    if not block:
                        break
                    kopiert += len(block)
                    if kopiert > MAX_LOCALE:
                        raise AppError("Sprachpaket zu groß (höchstens 150 MB).")
                    aus.write(block)
            ziel = stage / "neu"
            ziel.mkdir()
            n, platz = 0, MAX_LOCALE
            try:
                if cop:
                    cop_auspacken(paket)
                with tarfile.open(paket, "r:*" if cop else "r:") as tar:
                    for t in tar:
                        base = t.name.rsplit("/", 1)[-1]
                        if cop:                 # …/tftp/german_germany/*.jar
                            teile = t.name.split("/")
                            if not RE_JAR.match(base) or len(teile) < 3 or teile[-3] != "tftp" or not re.fullmatch(r"[A-Za-z_]{2,40}", teile[-2]):
                                continue
                            ordnername = ordnername or teile[-2].title()
                            if teile[-2].lower() != ordnername.lower():
                                continue
                        if not t.isfile() or not RE_JAR.match(base) or (ziel / base).exists():
                            continue
                        quelle = tar.extractfile(t)
                        if quelle is None:
                            continue
                        platz -= t.size
                        if platz < 0:
                            raise AppError("Sprachpaket zu groß (höchstens 150 MB).")
                        with quelle, open(ziel / base, "wb") as aus:
                            shutil.copyfileobj(quelle, aus, 1 << 20)
                        os.chmod(ziel / base, 0o644)
                        n += 1
            except (tarfile.TarError, OSError, EOFError, zlib.error):
                raise AppError("Kein gültiges Sprachpaket.") from None
            if not n:
                raise AppError("Im Paket sind keine Sprachdateien (.jar).")
            os.chmod(ziel, 0o755)
            dir_name = "SIP_" + ordnername
            with sperre:
                endziel = o / dir_name
                if endziel.is_symlink() or (endziel.exists() and not endziel.is_dir()):
                    raise AppError("Unzulässiger Ordner.")
                alt = stage / "alt"
                if endziel.exists():
                    os.replace(endziel, alt)
                os.replace(ziel, endziel)
                x = doc()
                x["sprachen"] = [s for s in x.get("sprachen", []) if s["code"] != code] + \
                    [{"code": code, "name": ordnername, "paket": name, "dateien": n}]
                if request.form.get("setzen") in ("1", "on", "true"):
                    x["sprache"] = code
                db.put("cisco", x)
        finally:
            shutil.rmtree(stage, ignore_errors=True)
        print(f"Cisco: Sprachpaket {code} installiert ({n} Dateien)", flush=True)
        dateien_neu()
        if request.form.get("neustart") in ("1", "on", "true"):
            alle_neu_starten()
        return jsonify(ok=True, dateien=n, **sprache_stand())

    @app.delete("/api/cisco/sprache/<code>")
    def cisco_sprache_weg(code):
        with sperre:
            x = doc()
            s = next((s for s in x.get("sprachen", []) if s["code"] == code), None)
            if s is None:
                raise AppError("Dieses Sprachpaket ist nicht installiert.")
            if x.get("sprache", cisco_geraete.SPRACHE_STANDARD) == code:
                raise AppError("Die Sprache ist eingestellt. Erst eine andere wählen.")
            if t := next((t for t in x.get("templates", []) if t.get("sprache") == code), None):
                raise AppError(f"Wird noch benutzt: Telefonvorlage „{t['name']}“.")
            x["sprachen"] = [y for y in x["sprachen"] if y["code"] != code]
            db.put("cisco", x)
            p = ordner() / ("SIP_" + s["name"])
            if re.match(r"^[A-Za-z_]{2,40}$", s["name"]) and p.is_dir() and not p.is_symlink():
                shutil.rmtree(p, ignore_errors=True)
        dateien_neu()
        return jsonify(ok=True, **sprache_stand())

    # ---------------- Telefon-Konfiguration ----------------

    def fassungen(regeln=True) -> dict[str, dict]:
        u = ctx["umgebung"](regeln=regeln)
        return {d["datei"]: d for d in cisco_geraete.dateien(geraete(), ctx["anzeige_fn"](), u)}

    def regeln_von(datei: str) -> list[dict]:
        return doc().get("anpassungen", {}).get(datei, [])

    @app.get("/api/cisco/konfig")
    def cisco_konfig():
        aus = []
        for datei, d in sorted(fassungen(regeln=False).items()):
            r = regeln_von(datei)
            aus.append({"datei": datei, "geraet": d["geraet"], "typ": d["typ"], "nummern": d["nummern"],
                        "template": d["template"],
                        "regeln": [phonecfg.describe(x) for x in r]})
        return jsonify(ok=True, dateien=aus)

    def konfig_eine(datei: str) -> dict:
        f, o = fassungen().get(datei), fassungen(regeln=False).get(datei)
        if f is None or o is None:
            raise AppError("Unbekannte Telefondatei.")
        return {"datei": datei, "geraet": f["geraet"], "text": f["text"], "original": o["text"],
                "regeln": [phonecfg.describe(x) for x in regeln_von(datei)]}

    @app.get("/api/cisco/konfig/<datei>")
    def cisco_konfig_lesen(datei):
        return jsonify(ok=True, **konfig_eine(_datei(datei)))

    @app.put("/api/cisco/konfig/<datei>")
    def cisco_konfig_speichern(datei):
        datei = _datei(datei)
        d = request.get_json(force=True) or {}
        text = str(d.get("text") or "")
        orig = fassungen(regeln=False).get(datei)
        if orig is None:
            raise AppError("Unbekannte Telefondatei.")
        try:
            regeln = [r for r in phonecfg.diff(phonecfg.parse(orig["text"]), phonecfg.parse(text))
                      if not cisco_geraete.ohne_stand(r)]
            phonecfg.patch(orig["text"], regeln)
        except phonecfg.CfgError as e:
            raise AppError(str(e)) from None
        with sperre:
            x = doc()
            anp = x.get("anpassungen", {})
            if regeln:
                anp[datei] = regeln
            else:
                anp.pop(datei, None)
            x["anpassungen"] = anp
            db.put("cisco", x)
        dateien_neu()
        if d.get("neustart"):
            neustart([orig["geraet"]])
        print(f"Cisco: Telefondatei {datei} angepasst ({len(regeln)} Regeln)", flush=True)
        return jsonify(ok=True, **konfig_eine(datei))

    @app.delete("/api/cisco/konfig/<datei>")
    def cisco_konfig_zuruecksetzen(datei):
        datei = _datei(datei)
        with sperre:
            x = doc()
            x.get("anpassungen", {}).pop(datei, None)
            db.put("cisco", x)
        dateien_neu()
        return jsonify(ok=True, **konfig_eine(datei))
