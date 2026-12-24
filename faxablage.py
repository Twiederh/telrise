"""
faxablage.py - empfangene und gesendete Faxe, gemeinsam für den Betrieb mit CME (vmapps.py) und ohne (fax_anlage.py)

  <spool>/fax/        empfangene Faxe als PDF + JSON (fax-mail.py), per Mail verschickt
  <spool>/fax/out/    zu sendende Faxe (PDF, Fax-TIFF, Auftrag als JSON, Ergebnis vom Wählplan als <id>.result)

Die Routen /api/vmapps/fax/files/…, /send und /sent/… bleiben wie vorher (Benutzerseite, portal.py). Wie Asterisk
anruft, entscheidet der Betrieb (originate).
"""

from __future__ import annotations

import json
import re
import shutil
import struct
import subprocess
import time
import uuid
from pathlib import Path
from typing import Callable

from flask import jsonify, request, send_file


class FaxFehler(Exception):
    """Meldung für die Oberfläche (400)"""


def fax_text(s: str, n: int) -> str:
    """Text für eine AMI-Variable und ExecIf(): keine Kommas, Klammern, Doppelpunkte, Anführungszeichen"""
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("Ä", "Ae"), ("Ö", "Oe"), ("Ü", "Ue"), ("ß", "ss")):
        s = s.replace(a, b)
    return re.sub(r"[^A-Za-z0-9 _./+\-]", "", s).strip()[:n]


def tiff_pages(path: Path) -> int:
    b = path.read_bytes()
    if b[:2] not in (b"II", b"MM"):
        return 0
    e = "<" if b[:2] == b"II" else ">"
    off, n = struct.unpack(e + "I", b[4:8])[0], 0
    while off and off + 2 <= len(b) and n < 1000:
        cnt = struct.unpack(e + "H", b[off:off + 2])[0]
        n += 1
        off = struct.unpack(e + "I", b[off + 2 + cnt * 12:off + 6 + cnt * 12])[0]
    return n


def to_tiff(pdf: Path, tif: Path) -> int:
    gs = shutil.which("gs")
    if not gs:
        raise FaxFehler("Ghostscript fehlt im telrise-Image (neu bauen).")
    # Fax-Format: 1728 Punkte breit, 204x196 dpi (fein), A4, eine Seite je Blatt
    r = subprocess.run([gs, "-q", "-dNOPAUSE", "-dBATCH", "-dSAFER", "-sDEVICE=tiffg4", "-r204x196",
                        "-g1728x2292", "-dFIXEDMEDIA", "-dPDFFitPage", f"-sOutputFile={tif}", str(pdf)],
                       capture_output=True, timeout=120)
    if r.returncode != 0 or not tif.exists():
        raise FaxFehler("PDF konnte nicht umgerechnet werden: "
                        + (r.stderr or r.stdout).decode(errors="replace").strip()[-300:])
    pages = tiff_pages(tif)
    if not pages:
        raise FaxFehler("Das PDF hat keine Seiten.")
    return pages


def register(app, *, faxdir: Path, outdir: Path, need: Callable[[], None], absender: Callable[[], set[str]],
             originate: Callable[[dict], None], numbers: Callable[[], list[dict]], enabled,
             vorab: Callable[[str], None] | None = None) -> dict:
    """Routen der Faxablage. need(): vor jeder Anfrage (wirft, wenn Fax nicht geht); absender(): erlaubte Absender;
    vorab(absender): weitere Prüfung vor dem Auftrag (wirft FaxFehler); originate(auftrag): Asterisk anrufen lassen
    (wirft bei Ablehnung); numbers(): Faxnummern als {"number", "name"}; enabled: bool oder Funktion (Benutzerseite).
    Ergebnis: {"received", "sent"} für eigene Übersichten."""

    @app.errorhandler(FaxFehler)
    def fax_fehler(e):
        return jsonify(ok=False, error=str(e)), 400

    def received() -> list[dict]:
        out = []
        for meta in sorted(faxdir.glob("*.json"), reverse=True) if faxdir.is_dir() else []:
            try:
                m = json.loads(meta.read_text())
            except Exception:
                continue
            m["id"] = meta.stem
            m["pdf"] = (faxdir / f"{meta.stem}.pdf").exists()
            out.append(m)
        return out

    def fax_file(fid: str) -> Path:
        if not re.fullmatch(r"[0-9A-Za-z._\-]{1,80}", fid):
            raise FaxFehler("Ungueltiges Fax")
        return faxdir / fid

    @app.get("/api/vmapps/fax/files/<fid>.pdf")
    def fax_pdf(fid):
        need()
        p = fax_file(fid).with_suffix(".pdf")
        if not p.exists():
            return jsonify(ok=False, error="PDF nicht gefunden"), 404
        return send_file(p, mimetype="application/pdf", max_age=0, download_name=f"fax-{fid}.pdf",
                         as_attachment=request.args.get("download") == "1")

    @app.delete("/api/vmapps/fax/files/<fid>")
    def fax_delete(fid):
        need()
        for suffix in (".pdf", ".json", ".tif"):
            fax_file(fid).with_suffix(suffix).unlink(missing_ok=True)
        return jsonify(ok=True)

    # ---------------- Fax senden ----------------
    # telrise rechnet das PDF mit Ghostscript in ein Fax-TIFF um (fax/out/<id>.tif) und lässt Asterisk per AMI
    # anrufen. Das Ergebnis schreibt der Wählplan nach <id>.result.

    def sent_list() -> list[dict]:
        out = []
        for meta in sorted(outdir.glob("*.json"), reverse=True) if outdir.is_dir() else []:
            try:
                job = json.loads(meta.read_text())
            except Exception:
                continue
            out.append(job_state(job))
        return out

    def job_state(job: dict) -> dict:
        """Ergebnis aus <id>.result (Status|Seiten|Fehler|Kennung) übernehmen."""
        res = outdir / f"{job['id']}.result"
        if job["status"] in ("calling",) and res.exists():
            try:
                st, pages, err, station = (res.read_text().strip().split("|") + ["", "", "", ""])[:4]
            except OSError:
                st = pages = err = station = ""
            reason = {"0": "Anruf fehlgeschlagen", "1": "aufgelegt", "3": "keine Antwort", "5": "besetzt",
                      "8": "Leitung überlastet"}
            if st.startswith("REASON_"):
                job.update(status="FAILED", error=reason.get(st[7:], f"nicht verbunden ({st[7:]})"))
            else:
                job.update(status="SUCCESS" if st == "SUCCESS" else "FAILED", sent=int(pages) if pages.isdigit() else 0,
                           error="" if st == "SUCCESS" else (err or st or "Gegenstelle hat kein Fax angenommen"),
                           station=station.strip())
            job["done"] = int(res.stat().st_mtime)
            res.unlink(missing_ok=True)
            (outdir / f"{job['id']}.json").write_text(json.dumps(job, ensure_ascii=False))
        elif job["status"] == "calling" and time.time() - job.get("started", 0) > 3600:
            job.update(status="FAILED", error="kein Ergebnis von Asterisk")
            (outdir / f"{job['id']}.json").write_text(json.dumps(job, ensure_ascii=False))
        job["pdf"] = (outdir / f"{job['id']}.pdf").exists()
        return job

    @app.post("/api/vmapps/fax/send")
    def fax_send():
        need()
        to = re.sub(r"[\s/()-]", "", request.form.get("to") or "")
        sender = (request.form.get("from") or "").strip()
        header = (request.form.get("header") or "").strip()
        if not re.fullmatch(r"\+?[0-9]{3,24}", to):
            raise FaxFehler("Ungültige Zielnummer.")
        if sender not in absender():
            raise FaxFehler("Absender: eine Faxnummer oder Rufnummer der Anlage wählen.")
        if vorab:
            vorab(sender)
        f = request.files.get("file")
        if not f or not f.filename:
            raise FaxFehler("Bitte ein PDF auswählen.")
        raw = f.read()
        if not raw.startswith(b"%PDF"):
            raise FaxFehler("Die Datei ist kein PDF.")
        outdir.mkdir(parents=True, exist_ok=True)
        jid = time.strftime("%Y%m%d%H%M%S") + uuid.uuid4().hex[:6]   # nur Ziffern/hex (Wählplan filtert so)
        pdf, tif = outdir / f"{jid}.pdf", outdir / f"{jid}.tif"
        pdf.write_bytes(raw)
        try:
            pages = to_tiff(pdf, tif)
        except Exception:
            pdf.unlink(missing_ok=True)
            tif.unlink(missing_ok=True)
            raise
        tif.chmod(0o664)
        job = {"id": jid, "time": int(time.time()), "to": to, "from": sender, "header": header,
               "file": re.sub(r"[^\w .()\-]", "", f.filename)[:80], "pages": pages, "tries": 0,
               "status": "calling", "error": "", "sent": 0}
        return start(job)

    def start(job: dict):
        job.update(tries=job.get("tries", 0) + 1, status="calling", error="", started=int(time.time()))
        (outdir / f"{job['id']}.result").unlink(missing_ok=True)
        (outdir / f"{job['id']}.json").write_text(json.dumps(job, ensure_ascii=False))
        try:
            originate(job)
        except Exception as e:
            job.update(status="FAILED", error=str(e))
            (outdir / f"{job['id']}.json").write_text(json.dumps(job, ensure_ascii=False))
            return jsonify(ok=False, error=str(e)), 400
        return jsonify(ok=True, job=job)

    def out_job(jid: str) -> dict:
        if not re.fullmatch(r"[0-9a-f]{10,40}", jid):
            raise FaxFehler("Ungültiger Auftrag.")
        p = outdir / f"{jid}.json"
        if not p.exists():
            raise FaxFehler("Auftrag nicht gefunden.")
        return json.loads(p.read_text())

    @app.post("/api/vmapps/fax/sent/<jid>/retry")
    def fax_retry(jid):
        need()
        job = job_state(out_job(jid))
        if job["status"] == "calling":
            raise FaxFehler("Das Fax wird gerade gesendet.")
        if not (outdir / f"{jid}.tif").exists():
            raise FaxFehler("Die Faxdatei ist nicht mehr da.")
        if vorab:
            vorab(job["from"])
        return start(job)

    @app.get("/api/vmapps/fax/sent/<jid>.pdf")
    def fax_sent_pdf(jid):
        need()
        out_job(jid)
        return send_file(outdir / f"{jid}.pdf", mimetype="application/pdf", max_age=0)

    @app.delete("/api/vmapps/fax/sent/<jid>")
    def fax_sent_delete(jid):
        need()
        out_job(jid)
        for suffix in (".pdf", ".tif", ".json", ".result"):
            (outdir / f"{jid}{suffix}").unlink(missing_ok=True)
        return jsonify(ok=True)

    # für die Benutzerseite (portal.py)
    app.config["FAX"] = {"received": received, "sent": sent_list, "numbers": numbers,
                         "faxdir": faxdir, "outdir": outdir, "enabled": enabled,
                         "senden": fax_send, "auftrag": lambda jid: job_state(out_job(jid))}      # fax_api.py
    return {"received": received, "sent": sent_list}
