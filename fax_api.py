"""Fax-API (nur ohne CME): Programme schicken mit einem Schlüssel des Benutzers ein PDF als Fax. Beschreibung: docs/fax-api.md

Wege unter /client/v1/fax/, weil dieser Pfad schon über Traefik und den Rand-Proxy erreichbar ist. Der Schlüssel (Dokument
fax-api, nur sha256, wie beim Outlook-Add-in) darf nur von den Nummern seines Benutzers faxen und nur dessen Aufträge ansehen.
Geprüft wird bei jeder Anfrage neu: Nimmt der Administrator eine Nummer weg, gilt das sofort.
Pfade und Feldnamen sind für fremde Programme gedacht und deshalb englisch; nichts umbenennen, nur ergänzen."""
from __future__ import annotations

from pathlib import Path

from flask import Response, abort, jsonify, request, send_file

import acme
import faxablage
import outlook_web

PFAD = "/client/v1/fax/"
GROESSE = 50 * 1024 * 1024


class Schluessel(outlook_web.Schluessel):
    DOK = "fax-api"
    VORSILBE = "tfax_"


def register(app, an) -> Schluessel:
    k = Schluessel(an.db)

    def fax() -> dict:
        f = app.config.get("FAX") or {}
        if not f or not f["enabled"]():
            abort(Response('{"ok": false, "error": "Fax ist an dieser Anlage ausgeschaltet."}', 404, mimetype="application/json"))
        return f

    def benutzer() -> str:
        b = k.pruefen(request.headers.get("Authorization", ""))
        if b is None:
            abort(Response('{"ok": false, "error": "Schl\\u00fcssel fehlt oder ist falsch."}', 401, mimetype="application/json"))
        return b

    def absender(wer: str) -> list[dict]:
        """Nummern des Benutzers mit Rufnummer nach draußen, Faxnummern zuerst; Administrator ohne Eintrag: alle Faxnummern"""
        f, d = fax(), an.daten()
        u = an.db.get("telrise-users", {}).get("users", {}).get(wer)
        faxe = [{"number": x["number"], "name": x["name"], "kind": "fax"} for x in f["numbers"]()]
        alle = faxe + [{"number": a["nummer"], "name": a["name"], "kind": "phone"} for a in d.anschluesse]
        meine = {x["number"] for x in faxe} if u is None else set(u.get("numbers", []))
        return [{**x, "caller_id": f["abgehend"](x["number"])} for x in alle if x["number"] in meine and f["abgehend"](x["number"])]

    def auftrag(j: dict) -> dict:
        return {"id": j["id"], "status": {"calling": "sending", "SUCCESS": "sent"}.get(j["status"], "failed"), "to": j["to"], "from": j["from"],
                "file": j.get("file", ""), "pages": j.get("pages", 0), "pages_sent": j.get("sent", 0), "error": j.get("error", ""),
                "created": j.get("time", 0), "finished": j.get("done", 0)}

    @app.get(PFAD + "senders")
    def fax_api_senders():
        return jsonify(ok=True, senders=absender(benutzer()))

    @app.post(PFAD + "send")
    def fax_api_send():
        b = benutzer()                       # vor dem Lesen des Formulars
        if (request.content_length or 0) > GROESSE:
            return jsonify(ok=False, error="Das PDF ist zu groß (höchstens 50 MB)."), 413
        if (request.form.get("from") or "").strip() not in {a["number"] for a in absender(b)}:
            return jsonify(ok=False, error="Von dieser Nummer darfst du nicht faxen."), 403
        a = app.make_response(fax()["senden"]())
        j = a.get_json(silent=True) or {}
        return jsonify(ok=True, job=auftrag(j["job"])) if j.get("ok") else a

    @app.get(PFAD + "jobs")
    def fax_api_jobs():
        meine = {a["number"] for a in absender(benutzer())}
        return jsonify(ok=True, jobs=[auftrag(j) for j in fax()["sent"]() if j.get("from") in meine][:100])

    @app.get(PFAD + "jobs/<jid>")
    def fax_api_job(jid):
        meine = {a["number"] for a in absender(benutzer())}
        try:
            j = fax()["auftrag"](jid)
        except faxablage.FaxFehler:
            j = {}
        if j.get("from") not in meine:
            return jsonify(ok=False, error="Auftrag nicht gefunden."), 404
        return jsonify(ok=True, job=auftrag(j))

    # ---- Karte „Fax-API“ (Benutzerseite und Tab Zusätzliche Leistungsmerkmale)
    def stand(**mehr):
        ich = k.wer(app)[0]
        name = acme.gateway_name(an.db)
        return jsonify(ok=True, name=name, absender=len(absender(ich)), verbindungen=[
            {"id": s["id"], "angelegt": s["angelegt"], "zuletzt": k.zuletzt.get(s["id"], 0)} for s in k.liste() if s["wer"] == ich], **mehr)

    @app.get("/static/fax_api.js")
    def fax_api_js():
        return send_file(Path(__file__).resolve().parent / "static" / "fax_api.js", mimetype="text/javascript", max_age=0)

    @app.get("/api/fax-api")
    def fax_api_stand():
        return stand()

    @app.post("/api/fax-api")
    def fax_api_neu():
        name = acme.gateway_name(an.db)
        try:
            if not name:
                raise ValueError("Dafür braucht die Anlage einen Namen mit Zertifikat (Tab Einstellungen).")
            return stand(neu=f"https://{name}#{k.neu(*k.wer(app))}")
        except ValueError as e:
            return jsonify(ok=False, error=str(e)), 400

    @app.delete("/api/fax-api/<kid>")
    def fax_api_weg(kid):
        if not k.loeschen(kid, k.wer(app)[0]):
            abort(404)
        return stand()

    return k
