"""Videokonferenz (nur ohne CME): Räume im gemeinsamen Nummernraum, Tab „Videokonferenz“, Weg zur Brücke (Dienst konferenz).

Räume stehen im DB-Dokument videokonferenz = {"raeume": [{"number", "name", "adresse", "domain"}]}. Die Adresse (Teil vor dem @,
gilt für alle eigenen SIP-Domains) schreibt phoneapp.write_sip_aliases nach den Benutzern in sip-aliases; Kamailio schickt
Anrufe von draußen an die Adresse eines Raums mit Bild direkt an die Brücke (FROM_EXT, htable vk). Geräte wählen die Nummer, Kamailio schickt
sie mit Bild direkt an die Brücke (Datei videoraeume → htable vk, AsteriskAnlage.videoraeume_schreiben); Anrufer von draußen,
aus Menüs und über Rufnummern kommen über Asterisk (Endpunkt videokonferenz, nur Ton).
Status, „nach vorn“, Auflegen und Abschriften reicht telrise an die API der Brücke (KONFERENZ_URL, Port 8097) weiter;
die Brücke nimmt Aufrufe nur von telrise an (API_ERLAUBT)."""
from __future__ import annotations

import dataclasses
import json
import os
import re
import urllib.error
import urllib.request
from pathlib import Path

from flask import Response, abort, jsonify, request, send_file

import modul

BASE = Path(__file__).resolve().parent
RE_ADRESSE = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
RE_DATEI = re.compile(r"[0-9A-Za-z._-]{1,120}\.(txt|jsonl)")
HOECHSTENS = 50


def _url() -> str:
    return os.environ.get("KONFERENZ_URL", "").rstrip("/")


def _bruecke(methode: str, pfad: str, daten: dict | None = None, zeit: float = 5):
    """Aufruf der Brücke: (Status, Body-Bytes, Content-Type). Nicht erreichbar → (0, Meldung, "")"""
    if not _url():
        return 0, b"KONFERENZ_URL ist nicht gesetzt", ""
    body = json.dumps(daten).encode() if daten is not None else None
    req = urllib.request.Request(_url() + pfad, data=body, method=methode,
                                 headers={"Content-Type": "application/json"} if body else {})
    try:
        with urllib.request.urlopen(req, timeout=zeit) as r:
            return r.status, r.read(), r.headers.get("Content-Type", "")
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers.get("Content-Type", "")
    except OSError as e:
        return 0, f"Brücke nicht erreichbar ({type(e).__name__})".encode(), ""


def raeume(db) -> list[dict]:
    s = db.get("videokonferenz", {})
    s = s if isinstance(s, dict) else {}
    return [{"number": str(x["number"]), "name": str(x.get("name") or ""), "adresse": str(x.get("adresse") or ""),
             "domain": str(x.get("domain") or "")}
            for x in s.get("raeume") or [] if isinstance(x, dict) and x.get("number")]


def pruefen(an, eingabe, benutzer: set | frozenset = frozenset(), domains: list | tuple = ()) -> list[dict]:
    """Neue Raumliste prüfen (ganz ersetzt). `benutzer` = Adressen der Benutzer (Teil vor dem @),
    `domains` = eigene SIP-Domains (Auswahl der Domain, unter der die Adresse angezeigt wird; erreichbar ist sie unter allen). ValueError mit Text
    für die Oberfläche."""
    from anlage_asterisk import AnlageError
    if not isinstance(eingabe, list) or len(eingabe) > HOECHSTENS:
        raise ValueError(f"Höchstens {HOECHSTENS} Räume.")
    d = dataclasses.replace(an.daten(), video=())
    neu, gesehen, adressen = [], set(), set()
    for x in eingabe:
        if not isinstance(x, dict):
            raise ValueError("Ungültiger Raum.")
        nr = str(x.get("number") or "").strip()
        name = re.sub(r"\s+", " ", str(x.get("name") or "")).strip()
        if not name or len(name) > 60 or re.search(r"[\x00-\x1f\"\\;,]", name):
            raise ValueError(f"Raum {nr or '?'}: Name 1 bis 60 Zeichen, ohne Anführungszeichen, Komma, Semikolon.")
        if nr in gesehen:
            raise ValueError(f"Die Nummer {nr} steht doppelt in der Liste.")
        try:
            an._frei(d, nr)
        except AnlageError as e:
            raise ValueError(str(e)) from None
        adresse = str(x.get("adresse") or "").strip().lower()
        if adresse:
            if not RE_ADRESSE.fullmatch(adresse):
                raise ValueError(f"Raum {nr}: Adresse nur aus a-z, 0-9, Punkt, Bindestrich, Unterstrich (ohne @ und Domain).")
            if adresse in adressen:
                raise ValueError(f"Die Adresse {adresse} steht doppelt in der Liste.")
            if adresse in benutzer:
                raise ValueError(f"Die Adresse {adresse} gehört schon einem Benutzer.")
            adressen.add(adresse)
        domain = str(x.get("domain") or "").strip().lower() if adresse else ""
        if domain and domains and domain not in domains:
            raise ValueError(f"Raum {nr}: Die Domain {domain} ist keine eigene SIP-Domain.")
        gesehen.add(nr)
        neu.append({"number": nr, "name": name, "adresse": adresse, "domain": domain})
    weg = {r["number"] for r in raeume(an.db)} - gesehen
    stoert = [f"Rufnummer {r['e164']}" for r in d.rufnummern if r["ziel"] in weg]
    for nr in sorted(weg):
        stoert += [s for s in an.menue_nutzer(d, nr) if s not in stoert]
    if stoert:
        raise ValueError("Wird noch benutzt: " + ", ".join(stoert) + ".")
    return neu


def register(app, an, demo: bool = False) -> None:
    def need() -> None:
        if "videokonferenz" in modul.aus(an.db):
            abort(404)

    def weiter(methode: str, pfad: str, daten: dict | None = None):
        status, body, typ = _bruecke(methode, pfad, daten)
        if not status:
            return jsonify({"ok": False, "error": body.decode()}), 502
        return Response(body, status=status, content_type=typ or "application/json")

    @app.get("/static/videokonferenz.js")
    def videokonferenz_js():
        return send_file(BASE / "static" / "videokonferenz.js", mimetype="text/javascript", max_age=0)

    @app.get("/api/videokonferenz")
    def vk_lesen():
        need()
        status, body, _ = _bruecke("GET", "/status", zeit=3)
        bruecke = None
        if status == 200:
            try:
                bruecke = json.loads(body)
            except ValueError:
                bruecke = None
        return jsonify({"ok": True, "raeume": raeume(an.db), "bruecke": bruecke,
                        "fehler": "" if bruecke else (body.decode(errors="replace") if not status else f"Brücke antwortet {status}"),
                        "mit_bild": bool(os.environ.get("KONFERENZ_SIP")),
                        "domains": list((app.config.get("SIP_DOMAINS") or list)())})

    @app.put("/api/videokonferenz")
    def vk_schreiben():
        need()
        b = request.get_json(silent=True)
        try:
            benutzer = {a["local"] for a in (app.config.get("SIP_ADRESSEN") or list)()}
            neu = pruefen(an, (b or {}).get("raeume") if isinstance(b, dict) else None, benutzer,
                          list((app.config.get("SIP_DOMAINS") or list)()))
        except ValueError as e:
            return jsonify({"ok": False, "error": str(e)}), 400
        with an.lock:
            an.db.put("videokonferenz", {"raeume": neu})
        an.schreiben()                   # Wählplan, pjsip (Endpunkt videokonferenz), Datei videoraeume für Kamailio
        if app.config.get("SIP_ALIASES"):
            app.config["SIP_ALIASES"]()  # Adressen der Räume (sip-aliases)
        return jsonify({"ok": True, "raeume": neu, "warnung": an.meldung})

    @app.post("/api/videokonferenz/raum/<nr>/<aktion>")
    def vk_raum(nr: str, aktion: str):
        need()
        if not re.fullmatch(r"[0-9]{2,5}", nr) or aktion not in ("vorne", "auflegen"):
            abort(404)
        b = request.get_json(silent=True)
        t = b.get("teilnehmer") if isinstance(b, dict) else None
        return weiter("POST", f"/raum/{nr}/{aktion}", {"teilnehmer": None if t is None else str(t)})

    @app.get("/api/videokonferenz/abschriften")
    def vk_abschriften():
        need()
        return weiter("GET", "/abschriften")

    @app.route("/api/videokonferenz/abschriften/<datei>", methods=["GET", "DELETE"])
    def vk_abschrift(datei: str):
        need()
        if not RE_DATEI.fullmatch(datei) or ".." in datei:
            abort(404)
        return weiter(request.method, f"/abschriften/{datei}")
