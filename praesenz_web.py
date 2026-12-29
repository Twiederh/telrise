"""Besetztanzeige: HTTP-Schnittstellen (Apps, Benutzerseite, Administrator).

Alles gehört zur Anschlussnummer. Kalender-Links und Kennwörter verlassen den Server nie:
die API nennt nur Hostname und „Kennwort gesetzt“. Start der Tests: tests/run.sh test_praesenz_api
"""
import os
import re
import threading
from pathlib import Path

from flask import jsonify, request

from geheim import Geheim
from kalender import KalenderFehler
from praesenz import Gesperrt, Praesenz, normal

MAX_QUELLEN = 5
TAKT = 30.0
RE_NR = re.compile(r"^\+?[0-9]{1,20}$")
RE_ID = re.compile(r"^[0-9a-f]{1,16}$")


class _Unbekannt(Exception):
    pass


def register(app, db, cfgdir, demo: bool = False) -> Praesenz:
    from phoneapp import AppError

    schluessel = os.environ.get("ANLAGE_KEY_FILE", "").strip() or Path(cfgdir) / "anlage.key"
    anlage = app.config["ANLAGE"]
    def angemeldet() -> set[str] | None:
        """Nummern mit angemeldetem Gerät, an beiden Servern; None, solange Telrise es nicht weiß"""
        holen = app.config.get("SHAREDLINE_AGENT")
        agent = holen() if holen else None
        if agent is None:
            return None
        apps = agent.app_status()
        red = app.config.get("REDUNDANZ")
        alle = red.apps_alle(apps) if red else None
        if alle is None:
            return {normal(a["number"]) for a in apps if a["state"] == "angemeldet"}
        if any(a.get("unbekannt") for a in alle):
            return None                       # der andere Server antwortet nicht: dort kann es angemeldet sein
        return {normal(a["number"]) for a in alle if a.get("server")}

    p = Praesenz(db, lambda: anlage.numbers(), Geheim(Path(schluessel)), heranholen=True, angemeldet=angemeldet)
    app.config["PRAESENZ"] = p

    def json_body() -> dict:
        b = request.get_json(silent=True)
        if not isinstance(b, dict):
            raise AppError("Erwartet wird ein JSON-Objekt.")
        return b

    def strliste(b: dict, feld: str) -> list:
        w = b.get(feld, [])
        if not isinstance(w, list) or not all(isinstance(x, (str, int)) for x in w):
            raise AppError(f"{feld} muss eine Liste sein.")
        return w

    # ---------------- Apps ----------------

    @app.get("/client/v1/praesenz")
    def client_praesenz():
        from phoneapp import RE_EXT
        ext = str(request.args.get("ext") or "").strip()
        if not RE_EXT.match(ext):
            raise AppError("Nebenstelle fehlt oder ist ungültig.")
        return jsonify(p.liste(ext))

    @app.put("/client/v1/praesenz/auswahl")
    def client_auswahl():
        from phoneapp import RE_EXT
        b = json_body()
        ext = str(b.get("ext") or "").strip()
        if not RE_EXT.match(ext):
            raise AppError("Nebenstelle fehlt oder ist ungültig.")
        p.setze_auswahl(ext, strliste(b, "aus"), strliste(b, "reihenfolge"))
        return jsonify(ok=True)

    @app.put("/client/v1/praesenz/gruppe")
    def client_gruppe():
        """nummer + gruppe: Kollegen einordnen (leer = keine Gruppe); gruppe + name: umbenennen (leer = auflösen);
        gruppen: Reihenfolge der Gruppen"""
        from phoneapp import RE_EXT
        b = json_body()
        ext = str(b.get("ext") or "").strip()
        if not RE_EXT.match(ext):
            raise AppError("Nebenstelle fehlt oder ist ungültig.")
        if not all(isinstance(b.get(k, ""), (str, int)) for k in ("nummer", "gruppe", "name")):
            raise AppError("Gruppe ist ungültig.")
        try:
            if "gruppen" in b:
                p.gruppen_ordnen(ext, [str(g) for g in strliste(b, "gruppen")])
            elif b.get("nummer"):
                p.setze_gruppe(ext, [b["nummer"]], b.get("gruppe"))
            elif "name" in b and b.get("gruppe"):
                p.gruppe_umbenennen(ext, str(b["gruppe"]), b["name"])
            else:
                raise AppError("Gruppe fehlt.")
        except ValueError as ex:
            raise AppError(str(ex))
        return jsonify(ok=True)

    @app.put("/client/v1/praesenz/unsichtbar")
    def client_unsichtbar():
        from phoneapp import RE_EXT
        b = json_body()
        ext = str(b.get("ext") or "").strip()
        if not RE_EXT.match(ext):
            raise AppError("Nebenstelle fehlt oder ist ungültig.")
        if not isinstance(b.get("an"), bool):
            raise AppError("an muss wahr oder falsch sein.")
        try:
            p.setze_unsichtbar(ext, b["an"])
        except Gesperrt:
            return jsonify(ok=False, error="Vom Administrator festgelegt."), 409
        return jsonify(ok=True)

    # ---------------- Benutzerseite ----------------

    def me() -> dict:
        f = (app.config.get("AUTH") or {}).get("whoami")
        return (f() if f else None) or {}

    def eigene_nummern() -> set[str]:
        u = me()
        users = (db.get("telrise-users", {}) or {}).get("users", {})
        return {normal(n) for n in (users.get(u.get("key", ""), {}) or {}).get("numbers", []) if normal(n)}

    def anschluesse() -> dict[str, dict]:
        out: dict[str, dict] = {}
        for e in anlage.numbers():
            out.setdefault(normal(e.get("number")), e)
        return out

    def eintrag(n: str, e: dict) -> dict:
        s = p.einstellungen(n)
        return {"nummer": e.get("number"), "name": e.get("name"), "unsichtbar": s["unsichtbar"],
                "unsichtbar_fest": s["unsichtbar_fest"], "schlagworte": s["kalender"]["schlagworte"],
                "quellen": p.kalender_status(n)}

    def ziel(nr: str) -> tuple[str, dict]:
        """Nummer aus der Adresse; Zugriffsrecht prüft portal.guard. Unbekannt: 404."""
        n = normal(nr) if RE_NR.match(nr) else ""
        e = anschluesse().get(n) if n else None
        if e is None:
            raise _Unbekannt
        return n, e

    @app.errorhandler(_Unbekannt)
    def nicht_gefunden(_e):
        return jsonify(ok=False, error="Anschluss unbekannt."), 404

    @app.get("/api/praesenz/mein")
    def praesenz_mein():
        mein = eigene_nummern()
        alle = anschluesse()
        return jsonify(ok=True, nummern=[eintrag(n, e) for n, e in alle.items() if n in mein])

    @app.put("/api/praesenz/mein/<nr>")
    def praesenz_mein_put(nr):
        n, e = ziel(nr)
        b = json_body()
        try:
            if "schlagworte" in b:
                if not isinstance(b["schlagworte"], list):
                    raise AppError("schlagworte muss eine Liste sein.")
                p.setze_schlagworte(n, b["schlagworte"])
            if "unsichtbar" in b:
                if not isinstance(b["unsichtbar"], bool):
                    raise AppError("unsichtbar muss wahr oder falsch sein.")
                p.setze_unsichtbar(n, b["unsichtbar"])
        except Gesperrt:
            return jsonify(ok=False, error="Vom Administrator festgelegt."), 409
        except (ValueError, KalenderFehler) as ex:
            return jsonify(ok=False, error=str(ex)), 400
        return jsonify(ok=True, **eintrag(n, e))

    @app.post("/api/praesenz/mein/<nr>/quellen")
    def praesenz_quelle_neu(nr):
        n, _e = ziel(nr)
        b = json_body()
        if len(p.kalender_status(n)) >= MAX_QUELLEN:
            return jsonify(ok=False, error="Höchstens 5 Kalender."), 400
        try:
            q = p.kalender_quelle_neu(n, str(b.get("art") or ""), str(b.get("url") or ""),
                                      str(b.get("benutzer") or ""), str(b.get("kennwort") or ""))
        except (ValueError, KalenderFehler) as ex:
            return jsonify(ok=False, error=str(ex)), 400
        return jsonify(ok=True, quelle=q)

    @app.put("/api/praesenz/mein/<nr>/quellen/<qid>")
    def praesenz_quelle_aendern(nr, qid):
        """Leere Adresse oder leeres Kennwort = unverändert"""
        n, _e = ziel(nr)
        if not RE_ID.match(qid):
            raise AppError("Ungültige Quelle.")
        b = json_body()
        try:
            p.kalender_quelle_aendern(n, qid, str(b.get("url") or ""), str(b.get("benutzer") or ""),
                                      str(b.get("kennwort") or ""))
        except (ValueError, KalenderFehler) as ex:
            return jsonify(ok=False, error=str(ex)), 400
        return jsonify(ok=True, quelle=next((q for q in p.kalender_status(n) if q["id"] == qid), None))

    @app.delete("/api/praesenz/mein/<nr>/quellen/<qid>")
    def praesenz_quelle_weg(nr, qid):
        n, _e = ziel(nr)
        if not RE_ID.match(qid):
            raise AppError("Ungültige Quelle.")
        p.kalender_quelle_weg(n, qid)
        return jsonify(ok=True)

    # ---------------- Administrator ----------------

    @app.get("/api/praesenz/admin")
    def praesenz_admin():
        return jsonify(ok=True, anschluesse=p.admin(), titel=p.titel())

    @app.put("/api/praesenz/titel")
    def praesenz_titel():
        """Eigener Name der Liste „Kollegen“ in Apps und Jabber, leer = „Kollegen“"""
        t = json_body().get("titel")
        if not isinstance(t, str):
            raise AppError("titel muss ein Text sein.")
        p.setze_titel(t)
        return jsonify(ok=True, titel=p.titel())

    @app.put("/api/praesenz/admin/<nr>")
    def praesenz_admin_put(nr):
        n, _e = ziel(nr)
        b = json_body()
        if not isinstance(b.get("verborgen"), bool) or not isinstance(b.get("unsichtbar_fest"), bool):
            raise AppError("verborgen und unsichtbar_fest müssen wahr oder falsch sein.")
        p.setze_admin(n, b["verborgen"], b["unsichtbar_fest"])
        return jsonify(ok=True)

    # ---------------- Takt ----------------

    if not demo:
        def takt():
            stop = threading.Event()
            while not stop.wait(TAKT):
                try:
                    p.tick()
                except Exception as ex:  # noqa: BLE001
                    print(f"Besetztanzeige: Takt fehlgeschlagen ({type(ex).__name__})", flush=True)
        threading.Thread(target=takt, name="praesenz-takt", daemon=True).start()
        p.kalender_starten()
    return p
