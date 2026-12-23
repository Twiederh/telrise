"""Sprachen der Weboberfläche: static/i18n.js und die Wörterbücher static/sprachen/<kürzel>.json.

Der Quelltext ist deutsch. Eine neue Sprache ist nur eine neue Datei dort ("@name": Name in der Auswahl, "@locale" für Datum
und Uhrzeit, dann deutscher Text → Übersetzung). Ausgeliefert unter /login/, weil /static/ erst nach der Anmeldung geht.
"""
import json
import re
from pathlib import Path

from flask import Response, abort, send_from_directory

STATIC = Path(__file__).resolve().parent / "static"
ORDNER = STATIC / "sprachen"


def verfuegbar(ordner: Path = ORDNER) -> tuple:
    """({kürzel: name}, stand) – Deutsch immer zuerst; stand ändert sich mit jeder Datei"""
    namen, stand = {"de": "Deutsch"}, 0
    for p in sorted(ordner.glob("*.json")):
        if not re.fullmatch(r"[a-z]{2}", p.stem):
            continue
        try:
            namen[p.stem] = str(json.loads(p.read_text(encoding="utf-8")).get("@name") or p.stem)
        except (OSError, ValueError, AttributeError):
            continue            # kaputte Datei: Sprache fehlt in der Auswahl
        s = p.stat()
        stand = max(stand, int(s.st_mtime)) + s.st_size
    return namen, stand


def text(sprache: str, deutsch: str, *werte) -> str:
    """Text in der Sprache einer App (Mitteilungen); {0} … = Werte. Ohne Wörterbuch oder Eintrag deutsch."""
    vorlage = deutsch
    if sprache and sprache != "de" and re.fullmatch(r"[a-z]{2}", sprache):
        try:
            vorlage = json.loads((ORDNER / f"{sprache}.json").read_text(encoding="utf-8")).get(deutsch) or deutsch
        except (OSError, ValueError, AttributeError):
            pass
    for i, w in enumerate(werte):
        vorlage = vorlage.replace("{%d}" % i, str(w))
    return vorlage


def register(app):
    @app.get("/login/i18n.js")
    def i18n_js():
        namen, stand = verfuegbar()
        kopf = f"window.TELRISE_SPRACHEN={json.dumps(namen, ensure_ascii=False)};window.TELRISE_SPRACHEN_STAND={stand};\n"
        return Response(kopf + (STATIC / "i18n.js").read_text(encoding="utf-8"), mimetype="text/javascript",
                        headers={"Cache-Control": "no-cache"})

    @app.get("/login/sprachen/<datei>")
    def sprachdatei(datei):
        if not re.fullmatch(r"[a-z]{2}\.json", datei):
            abort(404)
        return send_from_directory(ORDNER, datei, mimetype="application/json", max_age=86400)
