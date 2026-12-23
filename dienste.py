"""Karte „Dienste und Updates“ (Tab Einstellungen): Weitergabe an den Dienste-Agenten (agent.py, Port 9095).

telrise hat selbst keinen Docker-Zugriff; alles, was Dienste betrifft, geht als HTTP mit Token an den Agenten.
Registriert wird nur, wenn AGENT_URL gesetzt ist (Betrieb aus installation/docker-compose.yml)."""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request

from flask import Response, jsonify, request

import agent
import sprachen

ZEITLIMIT = 5            # Sekunden je Aufruf; lange Aufträge (auch Update) antworten sofort mit einer Kennung
ZEITLIMIT_VERSIONEN = 60  # nur die Versionsliste: frisch fragt der Agent GitHub und die Registry
NICHT_ERREICHBAR = "Dienste-Agent nicht erreichbar"


class AgentFehler(Exception):
    def __init__(self, status: int, text: str, zeitablauf: bool = False):
        super().__init__(text)
        self.status, self.text = status, text
        self.zeitablauf = zeitablauf    # Anfrage ging hinaus, die Antwort kam nicht rechtzeitig (der Agent arbeitet evtl. noch)


class Client:
    def __init__(self, url: str, token: str):
        self.url, self.token = url.rstrip("/"), token

    def aufruf(self, methode: str, pfad: str, daten: dict | None = None, zeitlimit: int = ZEITLIMIT):
        """Antwort des Agenten als Objekt; Fehler als AgentFehler mit Status und deutscher Meldung"""
        roh = json.dumps(daten).encode() if daten is not None else None
        try:
            with self.oeffnen(methode, pfad, roh, zeitlimit=zeitlimit) as r:
                return json.loads(r.read() or b"{}")
        except TimeoutError:
            raise AgentFehler(503, NICHT_ERREICHBAR, zeitablauf=True)
        except (OSError, ValueError):
            raise AgentFehler(503, NICHT_ERREICHBAR)

    def oeffnen(self, methode: str, pfad: str, koerper=None, laenge: int | None = None, zeitlimit: int = 120):
        """Offene Antwort des Agenten (auch für Dateien); koerper: Bytes oder Datei mit laenge"""
        kopf = {"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"}
        if laenge is not None:
            kopf |= {"Content-Type": "application/gzip", "Content-Length": str(laenge)}
        req = urllib.request.Request(self.url + pfad, data=koerper, method=methode, headers=kopf)
        try:
            return urllib.request.urlopen(req, timeout=zeitlimit)
        except urllib.error.HTTPError as e:
            try:
                j = json.loads(e.read() or b"{}")
            except ValueError:
                j = {}
            text = j.get("fehler") if isinstance(j, dict) else None
            if e.code == 401:
                raise AgentFehler(502, "Der Dienste-Agent lehnt das Token ab (AGENT_TOKEN prüfen).")
            raise AgentFehler(e.code, text or f"Dienste-Agent: HTTP {e.code}")
        except TimeoutError:
            # Verbunden und gesendet, Antwort zu spät (urlopen verpackt nur Fehler beim Verbinden und Senden in URLError)
            raise AgentFehler(503, NICHT_ERREICHBAR, zeitablauf=True)
        except (urllib.error.URLError, OSError, ValueError):   # auch Zeitüberschreitung beim Verbinden und kaputte Antwort
            raise AgentFehler(503, NICHT_ERREICHBAR)


def register(app, url: str, token: str, nach_module=None, gemeinsam=None) -> None:
    """nach_module: wird nach erfolgreichem PUT /api/dienste/module gerufen (modul.py gleicht seinen Stand ab);
    gemeinsam: wartung_gemeinsam.Gemeinsam, Zeitplan in der Datenbank statt nur im Agenten"""
    ag = Client(url, token)

    def antwort(fn):
        try:
            return jsonify({**fn(), "ok": True})
        except AgentFehler as e:
            return jsonify(ok=False, error=e.text), e.status

    def dienst_pruefen(dienst: str):
        if dienst not in agent.DIENSTE:
            return jsonify(ok=False, error="Unbekannter Dienst"), 400
        return None

    @app.get("/api/dienste")
    def dienste_get():
        """Status und Sicherungen (alle 30 s); die Versionen holt die Karte getrennt (dienste_versionen)."""
        def arbeit():
            aus = {"status": ag.aufruf("GET", "/status")}
            try:
                aus["sicherungen"] = ag.aufruf("GET", "/sicherungen")
            except AgentFehler as e:
                if e.status == 503:
                    raise
                aus["sicherungen"], aus["sicherungen_fehler"] = {}, e.text
            return aus
        return antwort(arbeit)

    @app.get("/api/dienste/versionen")
    def dienste_versionen():
        """Versionsliste, beim Agenten 10 min zwischengespeichert; ?frisch=1 („Nach Updates suchen“) fragt neu."""
        pfad = "/versionen?frisch=1" if request.args.get("frisch") == "1" else "/versionen"
        return antwort(lambda: ag.aufruf("GET", pfad, zeitlimit=ZEITLIMIT_VERSIONEN))

    @app.post("/api/dienste/neustart/<dienst>")
    def dienste_neustart(dienst):
        return dienst_pruefen(dienst) or antwort(lambda: ag.aufruf("POST", f"/neustart/{dienst}", {}))

    @app.get("/api/dienste/protokoll/<dienst>")
    def dienste_protokoll(dienst):
        falsch = dienst_pruefen(dienst)
        if falsch:
            return falsch
        try:
            zeilen = int(request.args.get("zeilen", agent.PROTOKOLL_STANDARD))
        except ValueError:
            return jsonify(ok=False, error="zeilen muss eine Zahl sein"), 400

        def holen():
            j = ag.aufruf("GET", f"/protokoll/{dienst}?" + urllib.parse.urlencode({"zeilen": zeilen}))
            if isinstance(j, dict) and isinstance(j.get("text"), str):       # die Container protokollieren deutsch
                j["text"] = sprachen.protokoll(request.args.get("sprache", ""), j["text"])
            return j
        return antwort(holen)

    @app.get("/api/sperren")
    def sperren():                       # Tab „Sperren“ (static/sperren.js)
        return antwort(lambda: ag.aufruf("GET", "/sperren", zeitlimit=15))

    @app.post("/api/dienste/update")
    def dienste_update():
        sha = (request.get_json(silent=True) or {}).get("version")
        if not isinstance(sha, str) or not agent.SHA.fullmatch(sha):
            return jsonify(ok=False, error="Bitte eine Version auswählen."), 400
        return antwort(lambda: ag.aufruf("POST", "/update", {"version": sha}))

    @app.post("/api/dienste/zurueck")
    def dienste_zurueck():
        return antwort(lambda: ag.aufruf("POST", "/zurueck", {}))

    @app.post("/api/dienste/sicherung")
    def dienste_sicherung():
        return antwort(lambda: ag.aufruf("POST", "/sicherung", {}))

    def name_pruefen(name):
        return None if isinstance(name, str) and agent.SICHERUNG_NAME.fullmatch(name) \
            else (jsonify(ok=False, error="Sicherung nicht gefunden"), 404)

    @app.post("/api/dienste/einspielen")
    def dienste_einspielen():
        name = (request.get_json(silent=True) or {}).get("name")
        return name_pruefen(name) or antwort(lambda: ag.aufruf("POST", "/einspielen", {"name": name}))

    @app.delete("/api/dienste/sicherungen/<name>")
    def dienste_sicherung_loeschen(name):
        return name_pruefen(name) or antwort(lambda: ag.aufruf("DELETE", f"/sicherungen/{name}"))

    @app.get("/api/dienste/sicherungen/<name>")
    def dienste_sicherung_holen(name):
        """Herunterladen: durchgereicht, ohne die Datei im Speicher zu halten"""
        falsch = name_pruefen(name)
        if falsch:
            return falsch
        try:
            r = ag.oeffnen("GET", f"/sicherungen/{name}")
        except AgentFehler as e:
            return jsonify(ok=False, error=e.text), e.status
        def teile():
            with r:
                while stueck := r.read(1 << 18):
                    yield stueck
        return Response(teile(), mimetype="application/gzip", headers={
            "Content-Length": r.headers.get("Content-Length", ""), "Cache-Control": "no-store",
            "Content-Disposition": f'attachment; filename="telrise-{name}"'})

    @app.put("/api/dienste/sicherungen")
    def dienste_sicherung_hochladen():
        request.max_content_length = agent.HOCHLADEN_MAX
        if not request.content_length:
            return jsonify(ok=False, error="Keine Datei"), 400
        def arbeit():
            with ag.oeffnen("PUT", "/sicherungen/hochladen", request.stream, request.content_length) as r:
                return json.loads(r.read() or b"{}")
        return antwort(arbeit)

    @app.get("/api/dienste/auftrag/<aid>")
    def dienste_auftrag(aid):
        if not agent.AUFTRAG_ID.fullmatch(aid):
            return jsonify(ok=False, error="Auftrag unbekannt"), 404
        return antwort(lambda: {"auftrag": ag.aufruf("GET", f"/auftrag/{aid}")})

    @app.get("/api/dienste/wartung")
    def dienste_wartung():
        return antwort(gemeinsam.lesen if gemeinsam else lambda: ag.aufruf("GET", "/wartung"))

    @app.put("/api/dienste/wartung")
    def dienste_wartung_setzen():
        neu = request.get_json(silent=True) or {}
        try:
            return antwort(lambda: gemeinsam.setzen(neu) if gemeinsam else ag.aufruf("PUT", "/wartung", neu))
        except ValueError as e:
            return jsonify(ok=False, error=str(e)), 400

    @app.post("/api/dienste/wartung/pruefen")
    def dienste_wartung_pruefen():
        return antwort(lambda: ag.aufruf("POST", "/wartung/pruefen", request.get_json(silent=True) or {}, zeitlimit=45))

    @app.post("/api/dienste/wartung/jetzt")
    def dienste_wartung_jetzt():
        return antwort(lambda: ag.aufruf("POST", "/wartung/jetzt", {}))

    @app.put("/api/dienste/module")
    def dienste_module():
        an = (request.get_json(silent=True) or {}).get("an")
        if not isinstance(an, list) or not all(isinstance(m, str) and m in agent.MODULE for m in an):
            return jsonify(ok=False, error="Unbekanntes Modul"), 400
        def arbeit():
            aus = ag.aufruf("PUT", "/module", {"an": an})
            if nach_module:
                try:
                    nach_module()
                except Exception as e:  # noqa: BLE001 – die Module sind geschaltet, nur der Abgleich fehlt
                    print(f"Dienste: Abgleich der Module gescheitert ({type(e).__name__}: {e})", flush=True)
            return aus
        return antwort(arbeit)


def aus_umgebung(app, nach_module=None, gemeinsam=None) -> bool:
    """Registriert die Routen, wenn AGENT_URL gesetzt ist"""
    url = os.environ.get("AGENT_URL", "").strip()
    if not url:
        return False
    register(app, url, os.environ.get("AGENT_TOKEN", ""), nach_module, gemeinsam)
    return True
