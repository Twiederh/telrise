"""Persönliches Telefonbuch je Benutzer, zusätzlich zum zentralen (nur ohne CME).

Dokument telefonbuch-eigen: {<benutzer>: [{id, number, name}]}. Die Namen gelten an den Anschlüssen, die dem Benutzer im
Tab Benutzer zugeordnet sind, und gehen dort dem zentralen Telefonbuch vor: beim Klingeln (Wählplan [buch-<nummer>],
angesprungen aus [zum-geraet]), in der Voicemail und im Verzeichnis der Cisco-Telefone. Sehen und ändern kann es nur der
Benutzer selbst. Haben zwei Benutzer denselben Anschluss, gilt bei gleicher Nummer der erste (nach Benutzername).
"""
from __future__ import annotations

import quopri
import re
import threading
import time
import uuid
from pathlib import Path

from flask import jsonify, request, send_file

import modul
import waehlplan

DOK = "telefonbuch-eigen"
MAX_EINTRAEGE = 2000
MAX_VCARD = 5 * 1024 * 1024
RE_NUM = re.compile(r"\+?[0-9*#]{2,32}")


class BuchFehler(ValueError):
    pass


def buecher(db) -> dict[str, list[tuple[str, str]]]:
    """Anschluss -> [(Rufnummer, Name)]"""
    alle, out = db.get(DOK, {}), {}
    if not alle:
        return out
    users = db.get("telrise-users", {}).get("users", {})
    for key in sorted(alle):
        u = users.get(key, {})
        if u.get("gesperrt"):
            continue
        for n in u.get("numbers", []):
            if alle[key]:
                out.setdefault(n, []).extend((e["number"], e["name"]) for e in alle[key])
    return out


def nummer_lesen(wert) -> str:
    return re.sub(r"[\s/().-]", "", str(wert or "")).replace("+490", "+49")


def vcards(text: str) -> list[tuple[str, str]]:
    """(Nummer, Name) aus einer vCard-Datei (2.1, 3.0, 4.0), mehrere Karten hintereinander"""
    text = re.sub(r"\r?\n[ \t]", "", text.replace("=\r\n", "").replace("=\n", ""))
    out, name, tel = [], "", []
    for zeile in text.splitlines():
        kopf, _, wert = zeile.partition(":")
        teile = kopf.upper().split(";")
        feld = teile[0].rpartition(".")[2]
        if any("QUOTED-PRINTABLE" in t for t in teile[1:]):
            wert = quopri.decodestring(wert.encode("utf-8", "replace")).decode("utf-8", "replace")
        wert = re.sub(r"\\([,;\\])", r"\1", wert).strip()
        if feld == "BEGIN":
            name, tel = "", []
        elif feld == "FN" and wert:
            name = wert
        elif feld == "ORG" and not name:
            name = wert.strip(";").replace(";", " ")
        elif feld == "TEL":
            tel.append(wert.removeprefix("tel:"))
        elif feld == "END":
            out += [(t, name) for t in tel if name]
    return out


def register(app, an, me) -> None:
    db, lock = an.db, threading.Lock()
    cache = {"t": 0.0, "roh": {}, "namen": {}}

    def wer() -> str:
        return (me() or {}).get("key") or "admin"

    def eigene() -> list[dict]:
        return sorted(db.get(DOK, {}).get(wer(), []), key=lambda e: e["name"].lower())

    def abgleichen() -> None:
        """Wählplan neu (lädt nur, wenn sich dort etwas geändert hat)"""
        cache["t"] = 0.0
        an.schreiben()

    def stand() -> dict:
        if not cache["t"] or time.monotonic() - cache["t"] > 30:
            cache.update(roh=buecher(db), namen={}, t=time.monotonic())
        return cache["roh"]

    def name_fuer(anschluss: str, anrufer: str) -> str:
        """Name aus dem persönlichen Telefonbuch des Anschlusses oder leer"""
        buch = stand().get(anschluss)
        if not buch or not anrufer or "telefonbuch" in modul.aus(db):
            return ""
        d = an.daten()
        if anschluss not in cache["namen"]:
            cache["namen"][anschluss] = waehlplan.buch_eintraege(d, buch)
        return cache["namen"][anschluss].get(waehlplan.buch_nummer(d, anrufer), "")

    def fuer_anschluesse(nummern) -> list[tuple[str, str]]:
        return [x for n in nummern for x in stand().get(n, [])]

    def benutzer_geaendert() -> None:
        """aus portal.speichern (hält dort die Sperre der Benutzer): im eigenen Faden"""
        if db.get(DOK, {}):
            threading.Thread(target=abgleichen, daemon=True, name="eigenbuch").start()

    app.config["EIGENBUCH"] = {"eintraege": eigene, "name": name_fuer, "fuer": fuer_anschluesse,
                               "benutzer_geaendert": benutzer_geaendert}

    def pruefen(nummer, name) -> tuple[str, str]:
        nummer, name = nummer_lesen(nummer), " ".join(str(name or "").split())[:60]
        if not RE_NUM.fullmatch(nummer):
            raise BuchFehler("Ungültige Rufnummer (Ziffern, optional + am Anfang).")
        if not name:
            raise BuchFehler("Der Name fehlt.")
        return nummer, name

    def eintragen(neue: list[tuple[str, str]]) -> int:
        """Vorhandene Nummern bekommen den neuen Namen. Rückgabe: Zahl der neuen Einträge"""
        d = an.daten()
        with lock:
            alle = db.get(DOK, {})
            liste = alle.setdefault(wer(), [])
            da = {waehlplan.buch_nummer(d, e["number"]) or e["number"]: e for e in liste}
            dazu = 0
            for nummer, name in neue:
                k = waehlplan.buch_nummer(d, nummer) or nummer
                if k in da:
                    da[k]["name"] = name
                    continue
                da[k] = {"id": uuid.uuid4().hex[:10], "number": nummer, "name": name}
                liste.append(da[k])
                dazu += 1
            if len(liste) > MAX_EINTRAEGE:
                raise BuchFehler(f"Höchstens {MAX_EINTRAEGE} Einträge je Benutzer.")
            db.put(DOK, alle)
        abgleichen()
        return dazu

    @app.errorhandler(BuchFehler)
    def fehler(e):
        return jsonify(ok=False, error=str(e)), 400

    @app.get("/static/eigenes.js")
    def eigenes_js():
        return send_file(Path(__file__).resolve().parent / "static" / "eigenes.js", mimetype="text/javascript", max_age=0)

    @app.get("/api/eigen/telefonbuch")
    def eigen_buch():
        return jsonify(ok=True, eintraege=eigene())

    @app.post("/api/eigen/telefonbuch")
    def eigen_neu():
        b = request.get_json(force=True) or {}
        eintragen([pruefen(b.get("number"), b.get("name"))])
        return jsonify(ok=True)

    @app.post("/api/eigen/telefonbuch/import")
    def eigen_import():
        f = request.files.get("file")
        roh = f.read(MAX_VCARD + 1) if f else b""
        if not roh:
            raise BuchFehler("Keine Datei gewählt.")
        if len(roh) > MAX_VCARD:
            raise BuchFehler("Datei zu groß (höchstens 5 MB).")
        try:
            text = roh.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = roh.decode("cp1252", "replace")
        gut = []
        for nummer, name in vcards(text):
            try:
                gut.append(pruefen(nummer, name))
            except BuchFehler:
                continue
        if not gut:
            raise BuchFehler("In der Datei steht keine Rufnummer mit Namen (erwartet: vCard, .vcf).")
        return jsonify(ok=True, gelesen=len(gut), neu=eintragen(gut))

    @app.put("/api/eigen/telefonbuch/<eid>")
    def eigen_aendern(eid):
        b = request.get_json(force=True) or {}
        with lock:
            alle = db.get(DOK, {})
            e = next((x for x in alle.get(wer(), []) if x["id"] == eid), None)
            if not e:
                raise BuchFehler("Eintrag nicht gefunden.")
            e["number"], e["name"] = pruefen(b.get("number", e["number"]), b.get("name", e["name"]))
            db.put(DOK, alle)
        abgleichen()
        return jsonify(ok=True)

    @app.delete("/api/eigen/telefonbuch/<eid>")
    def eigen_weg(eid):
        with lock:
            alle = db.get(DOK, {})
            alle[wer()] = [x for x in alle.get(wer(), []) if x["id"] != eid]
            if not alle[wer()]:
                del alle[wer()]
            db.put(DOK, alle)
        abgleichen()
        return jsonify(ok=True)
