"""
fax_anlage.py - Faxnummern der Anlage ohne CME an die gemeinsame Faxablage (faxablage.py) anbinden

Empfang: Wählplan [fax-empfang] (fax-mail.py legt PDF und JSON in <VM_SPOOL_DIR>/fax). Senden: AMI-Originate
Local/<Ziel>@fax-raus/n; [fax-raus] wählt mit den Rechten des Absenders (Faxnummer oder Anschluss, FAXNR) durch [raus],
die Seite der Anlage spielt [fax-senden] das TIFF ab. Nie aufgezeichnet, nie an 110/112 (beides im Wählplan).
"""

from __future__ import annotations

from pathlib import Path

from flask import abort, jsonify, send_file

import faxablage
import modul
from faxablage import FaxFehler, fax_text


def register(app, an, demo: bool) -> None:
    """an: AsteriskAnlage. Asterisk erreicht cme-web über an.ami (None ohne VM_AMI_SECRET)."""
    faxdir = an.spool / "fax"
    outdir = faxdir / "out"

    def an_() -> bool:
        return "fax" not in modul.aus(an.db, False)

    def need() -> None:
        if not an_():
            abort(404)

    def numbers() -> list[dict]:
        return [{"number": f["nummer"], "name": f["name"]} for f in an.daten().faxe]

    def absender() -> set[str]:
        d = an.daten()
        return {f["nummer"] for f in d.faxe} | {a["nummer"] for a in d.anschluesse}

    def abgehend(nr: str) -> str | None:
        d = an.daten()
        f = next((f for f in d.faxe if f["nummer"] == nr), None)
        return f["abgehend"] if f else next((a["abgehend"] for a in d.anschluesse if a["nummer"] == nr), None)

    def vorab(nr: str) -> None:
        if abgehend(nr):
            return
        art = "diese Faxnummer" if any(f["nummer"] == nr for f in an.daten().faxe) else "diesen Anschluss"
        raise FaxFehler(f"Für {art} ist keine Rufnummer nach draußen eingestellt.")

    def originate(job: dict) -> None:
        if demo:
            (outdir / f"{job['id']}.result").write_text(f"SUCCESS|{job['pages']}||DEMO\n")
            return
        if an.ami is None:
            raise FaxFehler("Asterisk ist nicht erreichbar (VM_AMI_SECRET fehlt).")
        nr = fax_text(job["from"], 5).replace(" ", "")
        station = fax_text(abgehend(job["from"]) or job["from"], 20)
        # FAXNR geerbt (__): Der Kanal Local;2 wählt damit in [fax-raus] durch [raus]; FAXJOB usw. gelten für [fax-senden]
        r = an.ami.run({"Action": "Originate", "Channel": f"Local/{job['to']}@fax-raus/n", "Context": "fax-senden",
                        "Exten": "s", "Priority": "1", "Timeout": "60000", "Async": "true",
                        "CallerID": f"\"{fax_text(job['header'] or job['from'], 30)}\" <{nr}>",
                        "Codecs": "alaw,ulaw",
                        "Variable": f"FAXJOB={job['id']},FAXSTATION={station},FAXHDR={fax_text(job['header'], 50)},__FAXNR={nr}"})[0]
        if r.get("Response") != "Success":
            raise FaxFehler(f"Asterisk hat den Anruf abgelehnt: {r.get('Message', r.get('Response'))}")

    ablage = faxablage.register(app, faxdir=faxdir, outdir=outdir, need=need, absender=absender, originate=originate,
                                numbers=numbers, enabled=an_, vorab=vorab)
    app.config["FAX"]["abgehend"] = abgehend             # Benutzerseite: Absender ohne Rufnummer nach draußen sperren

    @app.get("/static/fax.js")
    def fax_js():                        # Tab Fax: Senden und Ablage
        return send_file(Path(__file__).resolve().parent / "static" / "fax.js", mimetype="text/javascript", max_age=0)

    @app.get("/api/fax")
    def fax_uebersicht():
        """Karte Fax: empfangene und gesendete Faxe aller Nummern"""
        need()
        return jsonify(ok=True, received=ablage["received"](), sent=ablage["sent"]())
