"""
warteschlange.py - Wartemusik und Warteschlangen der Anlage ohne CME (app_queue, res_musiconhold)

Dokument warteschlangen: {"queues": [...], "music": [...], "halten": <id der Musik oder "">}, dieselben Felder wie mit CME
(queues.py), dazu je Warteschlange „frei“ (Mitglieder im Gespräch überspringen). Den Wählplan und queues.conf erzeugt
waehlplan.py, musiconhold.conf auch; die Musik liegt in <cfgdir>/moh/<id>/. Schnittstelle /api/queues wie mit CME, damit
static/queues.js beide Betriebsarten bedient.
"""

from __future__ import annotations

import shutil
import time
import uuid
from pathlib import Path

from flask import jsonify, request, send_file

import modul
from queues import BASE, MAX_MUSIC, RE_ID, RE_NAME, STRATEGIES, QueueError, convert, parse_queue_show

DOK = "warteschlangen"
FALLBACKS = ("voicemail", "dial", "ivr", "hangup")


def dokument(db) -> dict:
    d = db.get(DOK, {})
    d = d if isinstance(d, dict) else {}
    return {"queues": list(d.get("queues") or []), "music": list(d.get("music") or []), "halten": str(d.get("halten") or "")}


def klassen(musik) -> set[str]:
    """Musikklassen für Konferenzräume und den Jitsi-Warteraum: default und jede Wartemusik mit mindestens einer Datei"""
    return {"default"} | {f"telrise-{m['id']}" for m in musik if m.get("files")}


def zahl(b: dict, feld: str, was: str, lo: int, hi: int, vorgabe: int, null: bool = False) -> int:
    try:
        n = int(b.get(feld, vorgabe))
    except (TypeError, ValueError):
        raise QueueError(f"{was}: bitte eine Zahl.") from None
    if null and n == 0:
        return 0
    if not lo <= n <= hi:
        raise QueueError(f"{was}: {lo} bis {hi}{' oder 0' if null else ''}.")
    return n


def register(app, an, demo: bool) -> None:
    """an: AsteriskAnlage"""
    db, mohdir = an.db, an.dir / "moh"
    app.config["MAX_CONTENT_LENGTH"] = max(app.config.get("MAX_CONTENT_LENGTH") or 0, MAX_MUSIC)

    def speichern(d: dict) -> None:
        db.put(DOK, d)
        an.schreiben()

    def finden(d: dict, art: str, kennung: str) -> dict:
        x = next((x for x in d[art] if x["id"] == kennung), None)
        if x is None:
            raise QueueError("Nicht gefunden.")
        return x

    def eingabe(b: dict, d: dict, alt: dict | None) -> dict:
        a = an.daten()
        name, nummer = str(b.get("name") or "").strip(), str(b.get("number") or "").strip()
        if not RE_NAME.match(name):
            raise QueueError("Name fehlt oder enthält unzulässige Zeichen.")
        if not alt or nummer != alt["number"]:
            an._frei(a, nummer)
            if alt and (stoert := [f"Rufnummer {r['e164']}" for r in a.rufnummern if r["ziel"] == alt["number"]]):
                raise QueueError("Wird noch benutzt: " + ", ".join(stoert) + ".")
        if b.get("strategy") not in STRATEGIES:
            raise QueueError("Unbekannte Verteilung.")
        anschluesse = {x["nummer"] for x in a.anschluesse}
        mitglieder = list(dict.fromkeys(str(m) for m in b.get("members") or []))
        if not mitglieder or not set(mitglieder) <= anschluesse:
            raise QueueError("Mindestens ein Mitglied auswählen, nur Anschlüsse.")
        musik = str(b.get("music") or "")
        if musik not in ("", "ring") and not any(m["id"] == musik for m in d["music"]):
            raise QueueError("Unbekannte Wartemusik.")
        f = b.get("fallback") if isinstance(b.get("fallback"), dict) else {}
        art, ziel = str(f.get("action") or "hangup"), str(f.get("target") or "")
        erlaubt = {"dial": anschluesse | {g["nummer"] for g in a.gruppen}, "ivr": {str(m["id"]) for m in a.menues},
                   "voicemail": {p["nummer"] for p in a.postfaecher if p["eingeschaltet"]}, "hangup": {ziel}}
        if art not in FALLBACKS or ziel not in erlaubt[art]:
            raise QueueError("Danach: bitte ein gültiges Ziel auswählen.")
        return {"name": name, "number": nummer, "strategy": b["strategy"], "members": mitglieder, "music": musik,
                "ring": zahl(b, "ring", "Klingeln", 5, 120, 15), "retry": zahl(b, "retry", "Pause", 1, 60, 3),
                "maxwait": zahl(b, "maxwait", "Höchstens warten", 10, 3600, 120, null=True),
                "announce": bool(b.get("announce")), "frei": bool(b.get("frei", True)),
                "fallback": {"action": art, "target": "" if art == "hangup" else ziel}}

    def need() -> None:
        if "warteschlangen" in modul.aus(db):
            raise QueueError("Das Modul Warteschlangen ist ausgeschaltet.")

    def status() -> dict:
        if demo or not an.ami:
            return {}
        try:
            return parse_queue_show(an.ami.command("queue show"))
        except Exception:  # noqa: BLE001
            return {}

    @app.errorhandler(QueueError)
    def q_fehler(e):
        return jsonify(ok=False, error=str(e)), 400

    @app.get("/static/queues.js")
    def q_js():
        return send_file(BASE / "static" / "queues.js", mimetype="text/javascript", max_age=0)

    @app.get("/api/queues")
    def q_liste():
        d, a = dokument(db), an.daten()
        st = status() if d["queues"] else {}
        for q in d["queues"]:
            q["status"] = st.get(f"q-{q['id']}")
        namen = lambda liste: [{"number": x["nummer"], "name": x["name"]} for x in liste]  # noqa: E731
        return jsonify(ok=True, enabled=True, anlage=True, modul="warteschlangen" not in modul.aus(db), halten=d["halten"],
                       queues=d["queues"], music=d["music"], numbers=namen(a.anschluesse),
                       dial_targets=namen([*a.anschluesse, *a.gruppen]),
                       mailboxes=[p["nummer"] for p in a.postfaecher if p["eingeschaltet"]],
                       ivrs=[{"id": str(m["id"]), "name": m["name"]} for m in a.menues], strategies=STRATEGIES)

    @app.post("/api/queues")
    def q_neu():
        need()
        with an.lock:
            d = dokument(db)
            q = {"id": uuid.uuid4().hex[:6], **eingabe(request.get_json(force=True) or {}, d, None)}
            d["queues"].append(q)
            speichern(d)
        return jsonify(ok=True, id=q["id"])

    @app.put("/api/queues/<qid>")
    def q_aendern(qid):
        need()
        with an.lock:
            d = dokument(db)
            q = finden(d, "queues", qid)
            q.update(eingabe(request.get_json(force=True) or {}, d, q))
            speichern(d)
        return jsonify(ok=True)

    @app.delete("/api/queues/<qid>")
    def q_weg(qid):
        with an.lock:
            d, a = dokument(db), an.daten()
            q = finden(d, "queues", qid)
            stoert = [f"Rufnummer {r['e164']}" for r in a.rufnummern if r["ziel"] == q["number"]] + an.menue_nutzer(a, qid, ("queue",))
            if stoert:
                raise QueueError("Wird noch benutzt: " + ", ".join(stoert) + ".")
            d["queues"].remove(q)
            speichern(d)
        return jsonify(ok=True)

    @app.put("/api/queues/halten")
    def halten():
        """Wartemusik beim Halten (Klasse default), leer = mitgelieferte"""
        with an.lock:
            d = dokument(db)
            wahl = str((request.get_json(force=True) or {}).get("music") or "")
            if wahl and not finden(d, "music", wahl)["files"]:
                raise QueueError("Diese Wartemusik hat noch keine Datei.")
            d["halten"] = wahl
            speichern(d)
        return jsonify(ok=True)

    # ---------- Wartemusik ----------

    def musikname(b: dict, vorgabe: str = "") -> str:
        name = str(b.get("name") or vorgabe).strip()
        if not RE_NAME.match(name):
            raise QueueError("Name fehlt oder enthält unzulässige Zeichen.")
        return name

    def musik_nutzer(d: dict, mid: str) -> list[str]:
        jitsi = db.get("telrise-jitsi", {})
        return (["Halten"] if d["halten"] == mid else []) + [q["name"] for q in d["queues"] if q["music"] == mid] + [
            f"Konferenzraum {r['name']}" for r in an.daten().konferenzen if r.get("music") == f"telrise-{mid}"] + (
            ["Jitsi-Warteraum"] if isinstance(jitsi, dict) and f"telrise-{mid}" in (jitsi.get("wait_music"), jitsi.get("moh")) else [])

    @app.post("/api/queues/music")
    def m_neu():
        b = request.get_json(force=True) or {}
        with an.lock:
            d = dokument(db)
            m = {"id": uuid.uuid4().hex[:6], "name": musikname(b), "shuffle": bool(b.get("shuffle")), "files": []}
            d["music"].append(m)
            (mohdir / m["id"]).mkdir(parents=True, exist_ok=True)
            speichern(d)
        return jsonify(ok=True, id=m["id"])

    @app.put("/api/queues/music/<mid>")
    def m_aendern(mid):
        b = request.get_json(force=True) or {}
        with an.lock:
            d = dokument(db)
            m = finden(d, "music", mid)
            m.update(name=musikname(b, m["name"]), shuffle=bool(b.get("shuffle")))
            speichern(d)
        return jsonify(ok=True)

    @app.delete("/api/queues/music/<mid>")
    def m_weg(mid):
        with an.lock:
            d = dokument(db)
            m = finden(d, "music", mid)
            if stoert := musik_nutzer(d, mid):
                raise QueueError(f"Die Wartemusik wird noch verwendet: {', '.join(stoert)}.")
            d["music"].remove(m)
            speichern(d)
            if RE_ID.match(mid):
                shutil.rmtree(mohdir / mid, ignore_errors=True)
        return jsonify(ok=True)

    @app.post("/api/queues/music/<mid>/files")
    def m_datei(mid):
        finden(dokument(db), "music", mid)
        f = request.files.get("file")
        raw = f.read() if f and f.filename else b""
        if not raw:
            raise QueueError("Keine Datei oder die Datei ist leer.")
        fid = f"{int(time.time())}-{uuid.uuid4().hex[:4]}"
        (mohdir / mid).mkdir(parents=True, exist_ok=True)
        secs = convert(raw, mohdir / mid / fid)         # dauert, deshalb ohne Sperre
        with an.lock:
            d = dokument(db)
            finden(d, "music", mid)["files"].append({"id": fid, "name": Path(f.filename).name[:80], "secs": secs})
            speichern(d)
        return jsonify(ok=True, id=fid, secs=secs)

    @app.get("/api/queues/music/<mid>/files/<fid>")
    def m_hoeren(mid, fid):
        if not any(x["id"] == fid for x in finden(dokument(db), "music", mid)["files"]):
            return jsonify(ok=False, error="Nicht gefunden"), 404
        return send_file(mohdir / mid / f"{fid}.wav", mimetype="audio/wav", max_age=0)

    @app.put("/api/queues/music/<mid>/files/<fid>")
    def m_datei_name(mid, fid):
        """Titel einer Datei ändern (nur die Anzeige, die Datei bleibt)"""
        name = str((request.get_json(force=True) or {}).get("name") or "").strip()
        if not name or len(name) > 80 or any(ord(c) < 32 for c in name):
            raise QueueError("Titel fehlt, ist länger als 80 Zeichen oder enthält Steuerzeichen.")
        with an.lock:
            d = dokument(db)
            x = next((x for x in finden(d, "music", mid)["files"] if x["id"] == fid), None)
            if not x:
                raise QueueError("Datei nicht gefunden.")
            x["name"] = name
            speichern(d)
        return jsonify(ok=True)

    @app.delete("/api/queues/music/<mid>/files/<fid>")
    def m_datei_weg(mid, fid):
        with an.lock:
            d = dokument(db)
            m = finden(d, "music", mid)
            x = next((x for x in m["files"] if x["id"] == fid), None)
            if not x:
                raise QueueError("Datei nicht gefunden.")
            if len(m["files"]) == 1 and (stoert := musik_nutzer(d, mid)):
                raise QueueError(f"Das ist die letzte Datei, die Wartemusik wird noch verwendet: {', '.join(stoert)}.")
            m["files"].remove(x)
            speichern(d)
            for endung in (".wav", ".sln16"):
                (mohdir / mid / f"{fid}{endung}").unlink(missing_ok=True)
        return jsonify(ok=True)
