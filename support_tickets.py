"""Support-Tickets: Tab „Support-Tickets“ (static/tickets.js). Gespeichert sind sie nur beim Support-Server
(push-relay/tickets.py, SUPPORT_URL wie beim Support-Zugang), telrise reicht durch und legt auf Wunsch Protokolle bei.

Die Anlage meldet sich einmal mit Name und E-Mail-Adresse an, der Support gibt sie frei. Ihr Schlüssel steht verschlüsselt im
Dokument support-kunde, mit Redundanz also auf beiden Servern. Nicht über MCP und nicht durch den Support-Zugang änderbar.

Protokolle: Kennwörter, Schlüssel und Digest-Antworten schwärzt telrise vorher (schwaerzen). Rufnummern, Namen und Adressen
bleiben, ohne sie ist ein Fehler selten zu finden; der Tab sagt das und zeigt den Text vor dem Abschicken."""
from __future__ import annotations

import json
import os
import re
import secrets
import threading
import time

import requests
from flask import Response, jsonify, request

import agent as agent_modul
import auth
import mcp_web
import support
from dienste import AgentFehler

DOK = "support-kunde"
MB = 1024 * 1024
DATEIEN, SENDUNG_MAX = 10, 40 * MB                  # wie im Support-Server
ZEILEN, PROTOKOLL_MAX = 2000, 5 * MB
GEHEIM = [(re.compile(r"(?i)\b(bearer|basic|digest)(\s+)(?!username)[A-Za-z0-9._~+/=-]{8,}"), r"\1\2***"),
          (re.compile(r"(?i)([\"']?[\w-]*(?:kennwort|passwor[dt]|password|secret|geheim(?:nis)?|token|api[_-]?key|schl(?:ue|ü)ssel)[\"']?\s*[=:]\s*[\"']?)"
                      r"[^\s\"',;&]{4,}"), r"\1***"),
          (re.compile(r"\b(cpz1|cst1|sk|ghp|xox[bp])([-._])[A-Za-z0-9._-]{12,}"), r"\1\2***"),
          (re.compile(r"(a=crypto:\d+ \S+ inline:)\S+"), r"\1***"),
          (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S), "***")]


class TicketFehler(Exception):
    def __init__(self, text: str, status: int = 502):
        super().__init__(text)
        self.status = status


def schwaerzen(text: str) -> str:
    text = mcp_web.schwaerzen(text)
    for muster, neu in GEHEIM:
        text = muster.sub(neu, text)
    return text


def register(app, agent, db, geheim) -> None:
    lock = threading.Lock()
    merk: dict = {"bis": 0.0, "stand": None}

    def dok() -> dict:
        return db.get(DOK, {}) or {}

    def schluessel() -> str:
        try:
            return geheim.auf(bytes.fromhex(dok().get("schluessel") or "")) or ""
        except (ValueError, TypeError, OSError):
            return ""

    def rufen(methode: str, pfad: str, strom: bool = False, **kw):
        kopf = {"Authorization": f"Bearer {schluessel()}", "X-Telrise-Version": os.environ.get("TELRISE_VERSION", ""), "User-Agent": "telrise"}
        try:
            r = requests.request(methode, f"{support.adresse()}/_support/v1/{pfad}", headers=kopf, stream=strom, allow_redirects=False,
                                 timeout=(10, 120 if "files" in kw else 20), **kw)
            if strom and r.status_code == 200:
                return r
            d = r.json()
            if not isinstance(d, dict):
                raise ValueError
        except (requests.RequestException, ValueError) as f:
            print(f"Support-Tickets: {support.adresse()} nicht erreichbar ({type(f).__name__})", flush=True)
            raise TicketFehler("Der Support-Server ist nicht erreichbar.", 503) from None
        if r.status_code == 404 and "fehler" not in d or r.status_code >= 300:
            raise TicketFehler(str(d.get("fehler") or "Der Support-Server lehnt die Anfrage ab."), r.status_code)
        return d

    def antwort(fn):
        try:
            a = fn()
            return a if isinstance(a, Response) else (jsonify(ok=True, **a), 200, {"Cache-Control": "no-store"})
        except TicketFehler as f:
            # 401 hieße für die Weboberfläche: Sitzung abgelaufen
            return jsonify(ok=False, error=str(f), weg=f.status == 404), 409 if f.status == 401 else f.status

    def nicht_der_support():
        if request.environ.get(auth.SUPPORT) or request.environ.get(auth.MCP):
            return jsonify(ok=False, error="Tickets schreibt nur die Anlage selbst."), 403
        return None

    def stand(frisch: bool = False) -> dict:
        d = dok()
        aus = {"moeglich": bool(support.adresse()), "zustand": "", "name": d.get("name") or "", "mail": d.get("mail") or "", "tickets": [],
               "server": support.adresse().split("//")[-1], "dienste": [x for x in agent_modul.DIENSTE if x not in ("agent", "support")]}
        if not aus["moeglich"] or not schluessel():
            return aus
        with lock:
            if frisch or merk["bis"] < time.time():
                try:
                    merk.update(stand=rufen("GET", "tickets"), bis=time.time() + 60)
                except TicketFehler as f:
                    if f.status != 401:
                        raise
                    merk.update(stand={"zustand": "", "tickets": []}, bis=time.time() + 60)     # dort gelöscht: neu anmelden
            return {**aus, "zustand": str(merk["stand"].get("zustand") or ""), "tickets": merk["stand"].get("tickets") or []}

    def protokoll(dienst: str) -> str:
        if dienst == "zustand":
            try:
                return schwaerzen(json.dumps(agent.aufruf("GET", "/status", zeitlimit=20), ensure_ascii=False, indent=1))
            except AgentFehler as f:
                return f.text
        if dienst not in agent_modul.DIENSTE:
            raise TicketFehler("Unbekannter Dienst", 400)
        try:
            text = str(agent.aufruf("GET", f"/protokoll/{dienst}?zeilen={ZEILEN}", zeitlimit=30).get("text") or "")
        except AgentFehler as f:                     # Dienst läuft nicht: das gehört auch ins Ticket
            text = f.text
        return schwaerzen(text)[-PROTOKOLL_MAX:]

    def senden(pfad: str) -> dict:
        try:
            d = json.loads(request.form.get("daten") or "")
            assert isinstance(d, dict)
        except (ValueError, AssertionError):
            raise TicketFehler("Anfrage nicht lesbar.", 400) from None
        dienste = d.get("protokolle") if isinstance(d.get("protokolle"), list) else []
        dateien = [f for f in request.files.getlist("datei") if f.filename]
        ich = (app.config["ANGEMELDET"]() or {}) if app.config.get("ANGEMELDET") else {}
        daten = {k: str(d.get(k) or "") for k in ("betreff", "art", "text", "zustand")}
        daten |= {"name": ich.get("name") or ich.get("email") or "", "version": os.environ.get("TELRISE_VERSION", "") + " " + os.environ.get("IMAGE_TAG", "")[:8]}
        teile = [("daten", (None, json.dumps(daten), "application/json"))] + [("datei", (f.filename, f.stream, "application/octet-stream")) for f in dateien]
        zeit = time.strftime("%Y%m%d-%H%M")
        # alle Protokolle eines Tickets in einer Datei, sonst wäre die Zahl der Anhänge schnell erreicht
        if dienste:
            text = "\n\n".join(f"===== {x} =====\n{protokoll(str(x))}" for x in dict.fromkeys(dienste))
            teile.append(("datei", (f"telrise-protokolle-{zeit}.txt", text.encode(), "text/plain")))
        if len(teile) - 1 > DATEIEN:
            raise TicketFehler("Höchstens 10 Anhänge je Nachricht.", 413)
        a = rufen("POST", pfad, files=teile)
        merk["bis"] = 0.0
        print(f"Support-Tickets: Nachricht zu #{a.get('nr')} geschickt ({len(teile) - 1} Anhänge)", flush=True)
        return {"nr": a.get("nr")}

    @app.before_request
    def tickets_grenze():
        if request.path.startswith("/api/tickets") and request.method == "POST":
            request.max_content_length = SENDUNG_MAX + MB

    @app.get("/api/tickets")
    def tickets_liste():
        return antwort(lambda: stand(request.args.get("frisch") == "1"))

    @app.post("/api/tickets/anmelden")
    def tickets_anmelden():
        def arbeit():
            d = request.get_json(silent=True) or {}
            name, mail = str(d.get("name") or "").strip()[:80], str(d.get("mail") or "").strip()[:200]
            if not support.adresse():
                raise TicketFehler("Der Support ist auf diesem Server ausgeschaltet.", 409)
            with lock:
                s = schluessel() or "cst1." + secrets.token_urlsafe(32)
                # erst merken: Ginge nur die Antwort verloren, gälte der Schlüssel dort schon
                db.put(DOK, {"schluessel": geheim.zu(s).hex(), "name": name, "mail": mail})
                rufen("POST", "kunde", json={"name": name, "mail": mail, "sprache": "en" if d.get("sprache") == "en" else "de"})
            return stand(True)
        return nicht_der_support() or antwort(arbeit)

    @app.post("/api/tickets")
    def tickets_neu():
        return nicht_der_support() or antwort(lambda: senden("tickets"))

    @app.get("/api/tickets/<int:nr>")
    def tickets_lesen(nr):
        def arbeit():
            t = rufen("GET", f"tickets/{nr}")
            merk["bis"] = 0.0                       # gilt jetzt als gelesen
            return {"ticket": t}
        return antwort(arbeit)

    @app.post("/api/tickets/<int:nr>")
    def tickets_antworten(nr):
        return nicht_der_support() or antwort(lambda: senden(f"tickets/{nr}"))

    @app.get("/api/tickets/protokoll/<dienst>")
    def tickets_protokoll(dienst):
        """Was mitgeschickt würde, zum Ansehen"""
        return antwort(lambda: {"text": protokoll(dienst)})

    @app.get("/api/tickets/anhang/<aid>")
    def tickets_anhang(aid):
        def arbeit():
            if not re.fullmatch(r"[0-9a-f]{32}", aid):
                raise TicketFehler("Diesen Anhang gibt es nicht mehr.", 404)
            r = rufen("GET", f"anhang/{aid}", strom=True)
            art = r.headers.get("Content-Type", "")
            bild = art in ("image/png", "image/jpeg", "image/gif", "image/webp")
            return Response(r.iter_content(65536), mimetype=art if bild else "application/octet-stream", headers={
                "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "Content-Security-Policy": "default-src 'none'; sandbox",
                "Content-Disposition": "inline" if bild else "attachment"})
        return antwort(arbeit)
