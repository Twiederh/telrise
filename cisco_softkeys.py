"""Bedienungsvorlagen (Softkey-Templates) für Cisco 8845/88xx (nur ANLAGE=asterisk): Tasten am Display je Zustand des Telefons.

Dokument `cisco`: softkeys = [{id, name, standard, sets: {Zustand: [keyID, …]}}], softkeys_geraete = {MAC: id}. Ein
Telefon ohne Zuordnung nimmt die Standard-Bedienungsvorlage, ohne Standard die Datei softkey_cme.xml. Die Dateien
softkey_<id>.xml schreibt cisco_geraete.schreiben; das Telefon liest sie beim Neustart.
"""
from __future__ import annotations

import threading
import uuid

from flask import jsonify, request

import cisco_geraete
import cisco_web
from cisco_web import AppError

MAX_TASTEN = 12
# Belegung aus der Vorlage von Max (19.12.); die übrigen Zustände wie im Standard der Anlage
KLASSISCH = {"On Hook": ["Redial", "NewCall", "CFwdALL", "DND", "PickUp"],
             "Connected": ["Hold", "EndCall", "Transfer", "Confrn", "Park"],
             "Ring In": ["Answer", "iDivert"]}


def standard_sets() -> dict[str, list[str]]:
    return {z: [t.replace("&lt;", "<") for t in tasten] for z, tasten in cisco_geraete._SETS}


def pruefen(sets) -> dict[str, list[str]]:
    """Alle Zustände mit ihren Tasten; fehlende Zustände wie im Standard"""
    if not isinstance(sets, dict):
        raise AppError("Tasten fehlen.")
    bekannt, aus = set(cisco_geraete.softkey_namen()), standard_sets()
    for zustand, tasten in sets.items():
        if zustand not in aus:
            raise AppError(f"Zustand unbekannt: {zustand}")
        if not isinstance(tasten, list) or len(tasten) > MAX_TASTEN:
            raise AppError(f"{zustand}: höchstens {MAX_TASTEN} Tasten.")
        tasten = [str(t) for t in tasten]
        if any(t not in bekannt for t in tasten):
            raise AppError("Taste unbekannt: " + ", ".join(t for t in tasten if t not in bekannt))
        if len(set(tasten)) != len(tasten):
            raise AppError(f"{zustand}: Jede Taste nur einmal.")
        aus[zustand] = tasten
    for zustand, noetig in (("Connected", "EndCall"), ("Ring In", "Answer"), ("On Hold", "Resume")):
        if noetig not in aus[zustand]:
            raise AppError(f"Im Zustand „{zustand}“ muss die Taste {noetig} bleiben.")
    return aus


def umgebung(doc: dict) -> dict:
    """Für cisco_geraete: Bedienungsvorlagen, Zuordnung und Standard"""
    liste = doc.get("softkeys", [])
    return {"sets": {t["id"]: t["sets"] for t in liste}, "geraete": doc.get("softkeys_geraete", {}),
            "templates": {t["id"]: t["softkeys"] for t in doc.get("templates", []) if t.get("softkeys")},
            "standard": next((t["id"] for t in liste if t.get("standard")), "")}


def register(app, ctx) -> None:
    db, sperre, dateien_neu = ctx["db"], ctx["sperre"], ctx["dateien_neu"]

    def telefone() -> dict[str, dict]:
        return {n: g for n, g in sorted(ctx["mobil"]()["mobiles"]().items())
                if (g.get("cisco") or {}).get("modell") == "8845"}

    def uebersicht() -> dict:
        doc = db.get("cisco", {})
        wahl, wirksam = doc.get("softkeys_geraete", {}), benutzt(doc)
        namen = {t["id"]: t["name"] for t in doc.get("templates", []) if t.get("softkeys")}
        return {"templates": [{**t, "standard": bool(t.get("standard"))} for t in doc.get("softkeys", [])],
                "geraete": [{"name": n, "nummer": str(g["number"]), "softkeys": wahl.get(g["cisco"]["mac"], ""),
                             "wirksam": wirksam[n], "template": namen.get(g["cisco"].get("template"), "")}
                            for n, g in telefone().items()],
                "tasten": cisco_geraete.softkey_namen(), "standard": standard_sets()}

    def eins(doc: dict, tid: str) -> dict:
        t = next((t for t in doc.get("softkeys", []) if t["id"] == tid), None)
        if t is None:
            raise AppError("Diese Bedienungsvorlage gibt es nicht mehr.")
        return t

    def name_pruefen(wert, doc: dict, tid: str = "") -> str:
        name = " ".join(str(wert or "").split())
        if not 1 <= len(name) <= 40:
            raise AppError("Name: 1 bis 40 Zeichen.")
        if any(t["name"].lower() == name.lower() and t["id"] != tid for t in doc.get("softkeys", [])):
            raise AppError("Eine Bedienungsvorlage mit diesem Namen gibt es schon.")
        return name

    def neustart(namen) -> None:
        if namen and cisco_web.ASYNC:
            threading.Thread(target=ctx["neustarten"], args=(sorted(namen),), daemon=True, name="cisco-neustart").start()
        elif namen:
            ctx["neustarten"](sorted(namen))

    def benutzt(doc: dict) -> dict[str, str]:
        """{Gerätename: id der wirksamen Bedienungsvorlage}"""
        return {n: cisco_geraete.softkey_wahl(umgebung(doc), g["cisco"]) for n, g in telefone().items()}

    @app.get("/api/cisco/softkeys")
    def cisco_softkeys():
        return jsonify(ok=True, **uebersicht())

    @app.post("/api/cisco/softkeys")
    def cisco_softkeys_neu():
        """{name, vorlage: "standard" | "klassisch" | id}"""
        d = request.get_json(force=True) or {}
        vorlage = str(d.get("vorlage") or "standard")
        with sperre:
            doc = db.get("cisco", {})
            sets = {} if vorlage == "standard" else KLASSISCH if vorlage == "klassisch" else eins(doc, vorlage)["sets"]
            t = {"id": uuid.uuid4().hex[:8], "name": name_pruefen(d.get("name"), doc), "standard": False,
                 "sets": pruefen(sets)}
            doc["softkeys"] = sorted([*doc.get("softkeys", []), t], key=lambda x: x["name"].lower())
            db.put("cisco", doc)
        dateien_neu()
        return jsonify(ok=True, id=t["id"], **uebersicht())

    @app.put("/api/cisco/softkeys/<tid>")
    def cisco_softkeys_speichern(tid):
        """{name, standard, sets, telefone: [Gerätename], neustart}"""
        d = request.get_json(force=True) or {}
        m = telefone()
        soll = [str(n) for n in d.get("telefone") or []]
        if any(n not in m for n in soll):
            raise AppError("Bedienungsvorlagen gibt es nur für Cisco 88xx.")
        with sperre:
            doc = db.get("cisco", {})
            t, vorher = eins(doc, tid), benutzt(doc)
            alt = t["sets"]
            t["name"], t["sets"] = name_pruefen(d.get("name"), doc, tid), pruefen(d.get("sets"))
            t["standard"] = bool(d.get("standard"))
            if t["standard"]:
                for x in doc["softkeys"]:
                    x["standard"] = x["id"] == tid
            wahl = {mac: i for mac, i in doc.get("softkeys_geraete", {}).items() if i != tid}
            wahl.update({m[n]["cisco"]["mac"]: tid for n in soll})
            doc["softkeys_geraete"] = wahl
            db.put("cisco", doc)
            jetzt = benutzt(doc)
            anders = [n for n in m if vorher[n] != jetzt[n] or (jetzt[n] == tid and alt != t["sets"])]
        dateien_neu()
        if d.get("neustart"):
            neustart(anders)
        return jsonify(ok=True, neu_gestartet=anders if d.get("neustart") else [], **uebersicht())

    @app.delete("/api/cisco/softkeys/<tid>")
    def cisco_softkeys_weg(tid):
        with sperre:
            doc = db.get("cisco", {})
            eins(doc, tid)
            namen = [n for n, i in benutzt(doc).items() if i == tid] + [
                f"Telefonvorlage {t['name']}" for t in doc.get("templates", []) if t.get("softkeys") == tid]
            if namen:
                raise AppError("Wird noch benutzt: " + ", ".join(namen) + ".")
            doc["softkeys"] = [t for t in doc["softkeys"] if t["id"] != tid]
            doc["softkeys_geraete"] = {k: i for k, i in doc.get("softkeys_geraete", {}).items() if i != tid}
            db.put("cisco", doc)
        dateien_neu()
        return jsonify(ok=True, **uebersicht())
