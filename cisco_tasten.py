"""Leitungsvorlagen (Phone-Button-Templates) für Cisco 8845/88xx (nur ANLAGE=asterisk): Belegung der zehn Tasten neben dem Display mit
Leitungen, BLF-Tasten (Kurzwahl mit Besetztanzeige) und Kurzwahlen.

Dokument `cisco`: tasten = [{id, name, standard, tasten: [{art}, …]}], tasten_geraete = {MAC: id}. Die Leitungsvorlage
legt nur die Art jeder Taste fest; welche Nummer darauf liegt, steht beim Telefon: Leitungen in `cisco.leitungen` des Geräts,
BLF und Kurzwahlen in kurzwahl = {MAC: [{taste, art, number, label}]}. Die Belegung rechnet cisco_geraete.tastenplan aus, den Zustand der BLF-Tasten liefert cisco_blf. Telefone übernehmen
Änderungen beim Neustart.
"""
from __future__ import annotations

import copy
import threading
import uuid

from flask import jsonify, request

import cisco_geraete
import cisco_web
from cisco_web import AppError

ARTEN = ("leitung", "blf", "blf_holen", "kurzwahl", "tuer", "leer")   # tuer: Tür öffnen (plugins/tuer), ohne Nummer
MAX_LEITUNGEN = 5


def pruefen(tasten) -> list[dict]:
    if not isinstance(tasten, list) or not 1 <= len(tasten) <= cisco_geraete.TASTEN:
        raise AppError(f"1 bis {cisco_geraete.TASTEN} Tasten.")
    aus = []
    for i, t in enumerate(tasten, 1):
        art = str((t or {}).get("art") or "") if isinstance(t, dict) else ""
        if art not in ARTEN:
            raise AppError(f"Taste {i}: Art unbekannt.")
        aus.append({"art": art})             # welche Nummer darauf liegt, steht beim Telefon
    while len(aus) > 1 and aus[-1]["art"] == "leer":
        aus.pop()
    zahl = sum(t["art"] == "leitung" for t in aus)
    if not 1 <= zahl <= MAX_LEITUNGEN:
        raise AppError(f"Eine Leitungsvorlage braucht 1 bis {MAX_LEITUNGEN} Leitungen.")
    return aus


def umgebung(doc: dict) -> dict:
    """Für cisco_geraete: Leitungsvorlagen, Zuordnung und Standard"""
    liste = doc.get("tasten", [])
    return {"sets": {t["id"]: t["tasten"] for t in liste}, "geraete": doc.get("tasten_geraete", {}),
            "templates": {t["id"]: t["tasten"] for t in doc.get("templates", []) if t.get("tasten")},
            "standard": next((t["id"] for t in liste if t.get("standard")), "")}


def register(app, ctx) -> None:
    db, sperre, dateien_neu = ctx["db"], ctx["sperre"], ctx["dateien_neu"]

    def telefone() -> dict[str, dict]:
        return {n: g for n, g in sorted(ctx["mobil"]()["mobiles"]().items())
                if (g.get("cisco") or {}).get("modell") == "8845"}

    def uebersicht() -> dict:
        doc = db.get("cisco", {})
        wahl, wirksam = doc.get("tasten_geraete", {}), benutzt(doc)
        namen = {t["id"]: t["name"] for t in doc.get("templates", []) if t.get("tasten")}
        pools = {p["tag"]: p for p in app.config["CISCO"]["kurzwahl_telefone"]()}
        f = (app.config.get("PHONEBOOK") or {}).get("entries")
        return {"templates": [{**t, "standard": bool(t.get("standard"))} for t in doc.get("tasten", [])],
                "geraete": [{"name": n, "nummer": str(g["number"]), "leitungen": [str(l["nummer"]) for l in g["cisco"].get("leitungen") or []] or [str(g["number"])],
                             "belegung": (pools.get(n) or {}).get("tasten"), "modul": (pools.get(n) or {}).get("modul") or [], "ohne_platz": (pools.get(n) or {}).get("ohne_platz") or [], "tasten": wahl.get(g["cisco"]["mac"], ""),
                             "wirksam": wirksam[n], "template": namen.get(g["cisco"].get("template"), "")} for n, g in telefone().items()],
                "anschluesse": ctx["anschluesse"](), "max": cisco_geraete.TASTEN,
                "telefonbuch": [{"nummer": e["number"], "name": e["name"]} for e in f() if e.get("name")] if f else []}

    def eins(doc: dict, tid: str) -> dict:
        t = next((t for t in doc.get("tasten", []) if t["id"] == tid), None)
        if t is None:
            raise AppError("Diese Leitungsvorlage gibt es nicht mehr.")
        return t

    def name_pruefen(wert, doc: dict, tid: str = "") -> str:
        name = " ".join(str(wert or "").split())
        if not 1 <= len(name) <= 40:
            raise AppError("Name: 1 bis 40 Zeichen.")
        if any(t["name"].lower() == name.lower() and t["id"] != tid for t in doc.get("tasten", [])):
            raise AppError("Eine Leitungsvorlage mit diesem Namen gibt es schon.")
        return name

    def neustart(namen) -> None:
        if namen and cisco_web.ASYNC:
            threading.Thread(target=ctx["neustarten"], args=(sorted(namen),), daemon=True, name="cisco-neustart").start()
        elif namen:
            ctx["neustarten"](sorted(namen))

    def benutzt(doc: dict) -> dict[str, str]:
        """{Gerätename: id der wirksamen Leitungsvorlage}"""
        return {n: cisco_geraete.softkey_wahl(umgebung(doc), g["cisco"]) for n, g in telefone().items()}

    @app.get("/api/cisco/tasten")
    def cisco_tasten():
        return jsonify(ok=True, **uebersicht())

    @app.post("/api/cisco/tasten")
    def cisco_tasten_neu():
        """{name, vorlage: "" | id}"""
        d = request.get_json(force=True) or {}
        with sperre:
            doc = db.get("cisco", {})
            vorlage = str(d.get("vorlage") or "")
            t = {"id": uuid.uuid4().hex[:8], "name": name_pruefen(d.get("name"), doc), "standard": False,
                 "tasten": [dict(x) for x in eins(doc, vorlage)["tasten"]] if vorlage else [{"art": "leitung"}]}
            doc["tasten"] = sorted([*doc.get("tasten", []), t], key=lambda x: x["name"].lower())
            db.put("cisco", doc)
        return jsonify(ok=True, id=t["id"], **uebersicht())

    @app.put("/api/cisco/tasten/<tid>")
    def cisco_tasten_speichern(tid):
        """{name, standard, tasten, telefone: [Gerätename], neustart}"""
        d = request.get_json(force=True) or {}
        m = telefone()
        soll = [str(n) for n in d.get("telefone") or []]
        if any(n not in m for n in soll):
            raise AppError("Leitungsvorlagen gibt es nur für Cisco 88xx.")
        tasten = pruefen(d.get("tasten"))
        with sperre:
            doc = db.get("cisco", {})
            t, vorher = eins(doc, tid), benutzt(doc)
            alt = t["tasten"]
            t["name"], t["tasten"] = name_pruefen(d.get("name"), doc, tid), tasten
            t["standard"] = bool(d.get("standard"))
            if t["standard"]:
                for x in doc["tasten"]:
                    x["standard"] = x["id"] == tid
            wahl = {mac: i for mac, i in doc.get("tasten_geraete", {}).items() if i != tid}
            wahl.update({m[n]["cisco"]["mac"]: tid for n in soll})
            doc["tasten_geraete"] = wahl
            db.put("cisco", doc)
            jetzt = benutzt(doc)
            anders = [n for n in m if vorher[n] != jetzt[n] or (jetzt[n] == tid and alt != tasten)]
        dateien_neu()
        if d.get("neustart"):
            neustart(anders)
        return jsonify(ok=True, neu_gestartet=anders if d.get("neustart") else [], **uebersicht())

    @app.put("/api/cisco/belegung/<name>")
    def cisco_belegung(name):
        """{leitungen: [Nummern ab der zweiten Leitungstaste], speed: [{taste, number, label}], modul: [{taste, art, number, label}]}:
        Das Telefon startet danach neu. Ohne Leitungsvorlage nur `modul` (Tasten der Beistellmodule), alles andere bleibt."""
        d = request.get_json(force=True) or {}
        if name not in telefone():
            raise AppError("Dieses Telefon gibt es nicht.")
        pool = next(p for p in app.config["CISCO"]["kurzwahl_telefone"]() if p["tag"] == name)
        auf = d["modul"] if isinstance(d.get("modul"), list) else [x for x in pool["modul"] if x["number"]]
        if pool["tasten"] is None:
            app.config["PHONEBOOK"]["speeddials_setzen"](name, {"speed": [*pool["speed"], *auf]}, True)
            return jsonify(ok=True, **uebersicht())
        nummern = [str(n).strip() for n in d.get("leitungen") or [] if str(n).strip()]
        da = {a["nummer"] for a in ctx["anschluesse"]()}
        if fehlt := [n for n in nummern if n not in da]:
            raise AppError(f"Den Anschluss {fehlt[0]} gibt es nicht.")
        cisco_web.leitungen_setzen(copy.deepcopy(ctx["mobil"]()["mobiles"]()), name, nummern)     # nur prüfen, bevor etwas gespeichert ist
        app.config["PHONEBOOK"]["speeddials_setzen"](name, {"speed": [*(d.get("speed") or []), *auf]}, False)
        ctx["mobil"]()["aendern"](name, lambda e, alle: cisco_web.leitungen_setzen(alle, name, nummern), neustart=True)
        return jsonify(ok=True, **uebersicht())

    @app.delete("/api/cisco/tasten/<tid>")
    def cisco_tasten_weg(tid):
        with sperre:
            doc = db.get("cisco", {})
            eins(doc, tid)
            namen = [n for n, i in benutzt(doc).items() if i == tid] + [
                f"Telefonvorlage {t['name']}" for t in doc.get("templates", []) if t.get("tasten") == tid]
            if namen:
                raise AppError("Wird noch benutzt: " + ", ".join(namen) + ".")
            doc["tasten"] = [t for t in doc["tasten"] if t["id"] != tid]
            doc["tasten_geraete"] = {k: i for k, i in doc.get("tasten_geraete", {}).items() if i != tid}
            db.put("cisco", doc)
        return jsonify(ok=True, **uebersicht())
