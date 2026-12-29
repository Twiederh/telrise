"""
recording.py - Gespraechsaufzeichnung ueber den CUBE (SIPREC) fuer telrise

Router:  media profile recorder / media class ... siprec an den gewaehlten Trunk-Dial-Peers,
         Dial-Peer zum Recorder (Container telrise-recorder, UDP 5070),
         Dial-Peer fuer Anrufe von Asterisk (incoming uri via), damit Gespraeche ueber Asterisk
         nicht doppelt aufgezeichnet werden,
         optional Dial-Peer <prefix>T -> Asterisk fuer die Ansage vor eingehenden Gespraechen.
         Ansage automatisch: fuer jeden aufgezeichneten eingehenden Dial-Peer eine Kopie seines
         translation-profile incoming (Name <profil>-rec, Regelsatz 8190-8299), deren called-Regeln die
         Vorwahl voranstellen; der Dial-Peer wird auf die Kopie umgestellt (Ausschalten stellt ihn zurueck).
Asterisk: telrise/extensions_rec.conf mit [telrise-recnotice]: Ansage als Early Media, dann zur Nummer
          (Fax-Nummern ohne Ansage, IVR/Konferenz/Warteschlange direkt in Asterisk).
Recorder: liest telrise-recording.json (Kopie aus der Datenbank: Einstellungen, interne und eigene Rufnummern),
          schreibt Aufnahmen und .status.json nach VM_REC_DIR.
Ein/Aus waehrend des Gespraechs: .control.json in VM_REC_DIR (Weboberflaeche und Telefondienst /ipphone/rec);
Modus "demand" = jedes Gespraech beginnt ohne Aufnahme.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import threading
import time
import wave
from pathlib import Path

from flask import Response, jsonify, request, send_file


from db import open_db

RE_EMAIL = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")
RE_NUM = re.compile(r"^\+?[0-9]{1,32}$")
RE_ID = re.compile(r"^[0-9]{8}-[0-9]{6}-[0-9a-f]{6}$")
REC_PORT = 5070
REC_PATTERN = "89990001"          # Rufnummer des Recorders (nur fuer die SIP-Anfrage)
REC_DESC = "Aufzeichnung (telrise-recorder)"
AST_DESC = "Von Asterisk (telrise)"
NOTICE_DESC = "Aufzeichnungshinweis (Asterisk)"
NOTICE_SUFFIX = "-rec"               # Kopie des Uebersetzungsprofils mit Vorwahl
NOTICE_DEFAULT = "telrise-rec-in"        # Kopie fuer Dial-Peers ohne eigenes Profil
NOTICE_RULES = range(8190, 8300)     # Regelsaetze der Kopien
DEFAULT_NOTICE = ("Dieses Gespräch wird aufgezeichnet. Wenn Sie damit nicht einverstanden sind, "
                  "beenden Sie bitte jetzt den Anruf.")


class RecError(ValueError):
    pass


def standard_einstellungen(anlage: bool = False) -> dict:
    """Voreinstellungen. Ohne CME ist die Aufzeichnung aus, es sind keine Leitungen gewaehlt und es gibt keine Abschrift
    (im Stack der Anlage laeuft kein whisper, WHISPER_URL ist leer)."""
    s = {"enabled": True, "transcript": True, "mail": False, "emails": {}, "default_email": "",
         "retention_days": 90, "min_secs": 3, "notice": True, "prefix": "8199", "notice_tts": None,
         "peers": [], "internal": [], "own": [], "mode": "always"}
    if anlage:
        s.update(enabled=False, leitungen=[], transcript=False)
    return s


def pruefe_allgemein(b: dict) -> dict:
    """Einstellungen, die mit und ohne CME gleich geprueft werden (Aufbewahrung, Mindestlaenge, Adressen)."""
    try:
        days, mins = int(b.get("retention_days") or 0), int(b.get("min_secs") or 0)
    except ValueError:
        raise RecError("Aufbewahrung und Mindestlänge müssen Zahlen sein.")
    if not 0 <= days <= 3650 or not 0 <= mins <= 60:
        raise RecError("Aufbewahrung 0–3650 Tage (0 = unbegrenzt), Mindestlänge 0–60 s.")
    emails = {}
    for num, mail in (b.get("emails") or {}).items():
        num, mail = str(num).strip(), str(mail or "").strip()
        if not mail:
            continue
        if not RE_NUM.match(num):
            raise RecError(f"Ungültige Rufnummer: {num}")
        if not RE_EMAIL.match(mail):
            raise RecError(f"Ungültige E-Mail-Adresse: {mail}")
        emails[num] = mail
    default = str(b.get("default_email") or "").strip()
    if default and not RE_EMAIL.match(default):
        raise RecError("Ungültige Standard-E-Mail-Adresse.")
    return {"retention_days": days, "min_secs": mins, "emails": emails, "default_email": default}


def pruefe_modus(b: dict, s: dict) -> str:
    mode = str(b.get("mode") or s.get("mode") or "always")
    if mode not in ("always", "demand"):
        raise RecError("Modus: always oder demand.")
    return mode


def tail(n: str) -> str:
    d = re.sub(r"\D", "", n or "")
    return d[-8:] if len(d) >= 8 else d


def rec_numbers(m: dict) -> set[str]:
    nums = {m.get("internal", ""), m.get("external", "")} | {p.get("number", "") for p in m.get("parties") or []}
    return {n for n in nums if n}


def matches(m: dict, nums: list[str]) -> bool:
    """Gehoert die Aufnahme zu einer der Rufnummern? Kurze Nummern exakt, lange ueber die letzten 8 Ziffern."""
    mine = {n for n in nums if n}
    long_tails = {tail(n) for n in mine if len(re.sub(r"\D", "", n)) >= 8}
    for n in rec_numbers(m):
        if n in mine or (len(re.sub(r"\D", "", n)) >= 8 and tail(n) in long_tails):
            return True
    return False


class Ablage:
    """Fertige Aufnahmen und Status im Ordner des Recorders (mit und ohne CME gleich)."""

    def __init__(self, recdir: Path):
        self.recdir = recdir

    def status(self) -> dict:
        try:
            st = json.loads((self.recdir / ".status.json").read_text())
        except (FileNotFoundError, ValueError):
            return {"online": False}
        st["online"] = time.time() - st.get("time", 0) < 90
        return st

    def liste(self, q: str = "", limit: int = 300) -> list[dict]:
        out = []
        files = sorted(self.recdir.glob("*.json"), reverse=True) if self.recdir.is_dir() else []
        q = q.strip().lower()
        for p in files:
            if not RE_ID.match(p.stem):
                continue          # .status.json, .control.json usw. sind keine Aufnahmen
            try:
                m = json.loads(p.read_text())
            except (ValueError, OSError):
                continue
            if q and q not in json.dumps(m, ensure_ascii=False).lower():
                continue
            m["id"] = p.stem
            out.append(m)
            if len(out) >= limit:
                break
        return out

    def datei(self, rid: str) -> Path:
        if not RE_ID.match(rid):
            raise RecError("Ungültige Aufnahme.")
        return self.recdir / rid

    def user_recordings(self, nums: list[str], limit: int = 200) -> list[dict]:
        if not nums:
            return []
        keep = ("id", "start", "duration", "direction", "internal", "external", "parties", "channels", "partial",
                "transcript", "transcript_status")
        return [{k: m.get(k) for k in keep} for m in self.liste(limit=5000) if matches(m, nums)][:limit]

    def user_may(self, rid: str, nums: list[str]) -> bool:
        if not RE_ID.match(rid):
            return False
        try:
            m = json.loads((self.recdir / f"{rid}.json").read_text())
        except (OSError, ValueError):
            return False
        return matches(m, nums)

    def audio_path(self, rid: str) -> Path | None:
        base = self.datei(rid)
        return next((base.with_suffix(x) for x in (".mp3", ".wav") if base.with_suffix(x).exists()), None)

    def delete_rec(self, rid: str) -> None:
        base = self.datei(rid)
        for x in (".mp3", ".wav", ".json", ".txt"):
            base.with_suffix(x).unlink(missing_ok=True)


def routen_gemeinsam(app, ab: Ablage, need) -> None:
    """Fehlerbehandlung, Skript und Aufnahmedateien: mit und ohne CME dieselben Adressen."""

    @app.errorhandler(RecError)
    def on_err(e):
        return jsonify(ok=False, error=str(e)), 400

    @app.get("/static/recording.js")
    def rec_recording_js():
        return send_file(Path(__file__).resolve().parent / "static" / "recording.js",
                         mimetype="text/javascript", max_age=0)

    @app.get("/api/recording/files/<rid>")
    def rec_get_file(rid):
        need()
        base = ab.datei(rid)
        p = next((base.with_suffix(x) for x in (".mp3", ".wav") if base.with_suffix(x).exists()), None)
        if not p:
            return jsonify(ok=False, error="Aufnahme nicht gefunden"), 404
        return send_file(p, mimetype="audio/mpeg" if p.suffix == ".mp3" else "audio/wav", max_age=0,
                         conditional=True, download_name=f"gespraech-{rid}{p.suffix}",
                         as_attachment=request.args.get("download") == "1")

    @app.delete("/api/recording/files/<rid>")
    def rec_delete_file(rid):
        need()
        ab.delete_rec(rid)
        return jsonify(ok=True)


def telefonseiten(app, phone_numbers, active_calls, set_control, an) -> None:
    """Telefondienst: Aufnahme am Telefon ein-/ausschalten, mit und ohne CME. Ueber den Telefon-Port (/ipphone/...).
    Das Telefon wird an seiner IP erkannt (phone_numbers) und sieht nur Gespraeche, an denen eine seiner Rufnummern
    beteiligt ist. an(): Aufzeichnung eingeschaltet (Eintrag im Menue)."""
    import vvm as _vvm
    from sprachen import am_telefon as AT
    PH = "/ipphone/rec"

    def calls_for(ip: str) -> list[dict]:
        mine = {tail(n) for n in phone_numbers(ip) if tail(n)}
        return [a for a in active_calls() if mine & {tail(n) for n in a.get("numbers", [])}]

    def other_side(a: dict, ip: str) -> str:
        mine = {tail(n) for n in phone_numbers(ip)}
        rest = [n for n in a.get("numbers", []) if tail(n) not in mine]
        return rest[0] if rest else "?"

    def phone_page(note: str = ""):
        ip = request.remote_addr or ""
        base = request.host_url.rstrip("/") + PH
        back = request.host_url.rstrip("/") + _vvm.PREFIX
        calls = calls_for(ip)
        if not calls:
            return _vvm.xml_resp(_vvm.xml_text(AT("Gesprächsaufnahme"), note, AT("Kein Gespräch mit Aufzeichnung aktiv."),
                                               [(AT("Aktual."), base), (AT("Zurück"), back), (AT("Beenden"), _vvm.EXIT)]))
        if len(calls) > 1:
            items = [(f"{AT('● läuft') if a['recording'] else AT('○ aus')}  {other_side(a, ip)}  ({_vvm.fmt_dur(int(time.time() - a['start']))})",
                      f"{base}/{a['id']}") for a in calls]
            return _vvm.xml_resp(_vvm.xml_menu(AT("Gesprächsaufnahme"), note or AT("Gespräch wählen"), items,
                                               [(AT("Auswahl"), "SoftKey:Select"), (AT("Aktual."), base), (AT("Beenden"), _vvm.EXIT)]))
        return call_page(calls[0], note)

    def call_page(a: dict, note: str = ""):
        ip = request.remote_addr or ""
        base = request.host_url.rstrip("/") + PH
        u = f"{base}/{a['id']}"
        text = (AT("Gespräch mit {0}", other_side(a, ip)) + "\n" + AT("Dauer: {0}", _vvm.fmt_dur(int(time.time() - a["start"]))) + "\n\n"
                + (AT("Die Aufnahme läuft.") if a["recording"] else AT("Die Aufnahme ist ausgeschaltet.")))
        keys = [(AT("Stopp"), f"{u}/off")] if a["recording"] else [(AT("Start"), f"{u}/on")]
        keys += [(AT("Aktual."), u), (AT("Beenden"), _vvm.EXIT)]
        return _vvm.xml_resp(_vvm.xml_text(AT("Gesprächsaufnahme"), note or (AT("● Aufnahme") if a["recording"] else AT("○ keine Aufnahme")),
                                           text, keys))

    def phone_guard():
        if request.environ.get("cme.phone") != "1":
            return Response("Nicht gefunden", status=404)
        return None

    @app.get(PH)
    def rec_phone():
        return phone_guard() or phone_page()

    @app.get(f"{PH}/<rid>")
    def rec_phone_call(rid):
        g = phone_guard()
        if g:
            return g
        a = next((x for x in calls_for(request.remote_addr or "") if x["id"] == rid), None) if RE_ID.match(rid) else None
        return call_page(a) if a else phone_page(AT("Gespräch beendet"))

    @app.get(f"{PH}/<rid>/<act>")
    def rec_phone_set(rid, act):
        g = phone_guard()
        if g:
            return g
        a = next((x for x in calls_for(request.remote_addr or "") if x["id"] == rid), None) if RE_ID.match(rid) else None
        if not a or act not in ("on", "off"):
            return phone_page(AT("Gespräch beendet"))
        try:
            set_control(rid, act == "on")
        except RecError as e:                # ohne CME: Konferenzraum, keine Verbindung zu Asterisk
            return call_page(a, AT(str(e))[:60])
        a["recording"] = act == "on"
        return call_page(a, AT("Aufnahme eingeschaltet") if act == "on" else AT("Aufnahme ausgeschaltet"))

    def phone_menu_item(ip: str):
        """Eintrag im Menue des Telefondienstes (vvm.py)."""
        if not an():
            return None
        calls = calls_for(ip)
        url = request.host_url.rstrip("/") + PH
        if calls:
            on = any(a["recording"] for a in calls)
            return (AT("● Aufnahme läuft – ein/aus") if on else AT("○ Aufnahme aus – ein/aus"), url, True)
        return (AT("Gesprächsaufnahme"), url, False)

    app.config.setdefault("PHONE_MENU", []).append(phone_menu_item)


def register_anlage(app, demo: bool, ctx: dict) -> None:
    """Aufzeichnung im Betrieb ohne CME: derselbe Tab, dieselbe API, dieselbe App-Schnittstelle.
    Den Rest erledigt der Treiber (aufnahme.py): Status, laufende Gespraeche, Ein/Aus, Leitungen, Ansage, Waehlplan.
    Es gibt keine Vorwahl fuer die Ansage, keinen Router und kein Hochladen der Ansage."""
    cfgdir: Path = ctx["cfgdir"]
    db = ctx.get("db") or open_db(cfgdir)
    t = ctx["treiber"]
    notice_wav = cfgdir / "sounds" / "rec-notice.wav"
    recdir = Path(os.environ.get("VM_REC_DIR", "/data/recordings"))
    if demo:
        recdir = Path(tempfile.gettempdir()) / "telrise-demo-rec"
        demo_seed(recdir)
    ab = Ablage(recdir)

    def settings() -> dict:
        s = standard_einstellungen(anlage=True)
        s.update(db.get("telrise-recording", {}))
        return s

    def save(s: dict, refresh: bool = True, apply: bool = True) -> None:
        if refresh:
            try:
                s["internal"] = [n["number"] for n in ctx["numbers"]()]
                s["own"] = ctx.get("own", lambda: [])()
                s["vm_emails"] = dict(ctx["vm_emails"]())
            except Exception:
                pass
        cfgdir.mkdir(parents=True, exist_ok=True)
        db.put("telrise-recording", s)
        # der Recorder-Container liest seine Einstellungen aus der Datei
        tmp = cfgdir / ".telrise-recording.json.tmp"
        tmp.write_text(json.dumps(s, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(cfgdir / "telrise-recording.json")
        if apply:
            t.apply(s)

    def need() -> None:
        pass

    routen_gemeinsam(app, ab, need)

    @app.get("/api/recording")
    def rec_get_recording():
        s = settings()
        nums = ctx["numbers"]()
        if [n["number"] for n in nums] != s.get("internal"):
            save(s, apply=False)          # neue Rufnummern an den Recorder weitergeben
        s.pop("demo_router", None)
        return jsonify(ok=True, enabled=True, anlage=True, settings=s, router=None, router_error="",
                       host_ip=ctx.get("host_ip", ""), recorder=t.status(), active=t.active(), numbers=nums,
                       mail_ready=ctx["mail_ready"], vm_emails=dict(ctx["vm_emails"]()),
                       notice={"exists": bool(t.notice_exists())}, tts=ctx["tts_info"](),
                       recordings=ab.liste(request.args.get("q", "")), notice_sync=None, leitungen=t.leitungen())

    @app.put("/api/recording/settings")
    def rec_put_settings():
        b = request.get_json(force=True) or {}
        s = settings()
        allg = pruefe_allgemein(b)
        mode = pruefe_modus(b, s)
        known = {int(l["id"]) for l in t.leitungen()}
        ids = []
        for x in b.get("leitungen") or []:
            try:
                x = int(x)
            except (TypeError, ValueError):
                raise RecError(f"Ungültige Leitung: {x}")
            if x not in known:
                raise RecError(f"Unbekannte Leitung: {x}")
            if x not in ids:
                ids.append(x)
        s.update(mode=mode, enabled=bool(b.get("enabled")), transcript=bool(b.get("transcript")), mail=bool(b.get("mail")),
                 emails=allg["emails"], default_email=allg["default_email"], retention_days=allg["retention_days"],
                 min_secs=allg["min_secs"], notice=bool(b.get("notice")), leitungen=ids)
        # Ansage an, aber noch keine Datei: Der Waehlplan spielte dann nichts, aufgezeichnet wuerde ohne Hinweis.
        # Deshalb den Standardtext vorlesen; geht das nicht, wird nicht gespeichert.
        if (s["enabled"] and s["notice"] and (ids or ctx.get("raeume_aufzeichnen", lambda: False)())
                and not t.notice_exists()):
            tts = s.get("notice_tts") if isinstance(s.get("notice_tts"), dict) else {}
            voice, speed = str(tts.get("voice") or "de_DE-thorsten-medium"), tts.get("speed") or 1.0
            try:
                t.notice(DEFAULT_NOTICE, voice, speed)
            except Exception as e:
                raise RecError(f"Die Ansage „wird aufgezeichnet“ fehlt und lässt sich nicht erzeugen ({e}). "
                               "Ohne Ansage wird nicht gespeichert; Ansage ausschalten oder später erneut versuchen.")
            s["notice_tts"] = {"text": DEFAULT_NOTICE, "voice": voice, "speed": speed}
        save(s)
        return jsonify(ok=True, router_change=False, notice_router=None)

    # Ansage: nur Text, den der Treiber vorliest

    @app.post("/api/recording/notice/tts")
    def rec_notice_tts():
        b = request.get_json(force=True) or {}
        text = " ".join(str(b.get("text") or "").split())
        if not text:
            raise RecError("Text fehlt.")
        if len(text) > 1500:
            raise RecError("Höchstens 1500 Zeichen.")
        try:
            t.notice(text, str(b.get("voice") or "de_DE-thorsten-medium"), b.get("speed") or 1.0)
        except Exception as e:
            raise RecError(f"Die Ansage lässt sich nicht erzeugen: {e}")
        s = settings()
        s["notice_tts"] = {"text": text, "voice": str(b.get("voice") or "de_DE-thorsten-medium"),
                           "speed": b.get("speed") or 1.0}
        save(s, refresh=False)
        return jsonify(ok=True)

    @app.get("/api/recording/notice")
    def rec_notice_get():
        if not notice_wav.exists():
            return jsonify(ok=False, error="Keine Ansage"), 404
        return send_file(notice_wav, mimetype="audio/wav", max_age=0)

    @app.delete("/api/recording/notice")
    def rec_notice_delete():
        notice_wav.unlink(missing_ok=True)
        s = settings()
        s["notice_tts"] = None
        save(s, refresh=False)
        return jsonify(ok=True)

    @app.post("/api/recording/active/<rid>")
    def rec_toggle(rid):
        """Body: {on: bool}"""
        if not RE_ID.match(rid):
            raise RecError("Ungültiges Gespräch.")
        if rid not in {a["id"] for a in t.active()}:
            raise RecError("Das Gespräch ist schon beendet.")
        on = bool((request.get_json(force=True) or {}).get("on"))
        t.set(rid, on)
        return jsonify(ok=True, on=on)

    telefonseiten(app, lambda ip: app.config["TELEFON_NUMMERN"](ip), t.active, t.set,      # telefondienst.py
                  lambda: bool(settings().get("enabled") and settings().get("leitungen")))

    app.config["RECORDING"] = {"enabled": lambda: True, "list": ab.user_recordings, "may": ab.user_may,
                               "active": t.active, "set": t.set, "settings": settings,
                               "audio": ab.audio_path, "delete": ab.delete_rec}

    # Lesen, Ändern und Schreiben der Einstellungen nacheinander: Sonst gewinnt der letzte Schreiber
    import nebenlauf
    nebenlauf.routen_sperren(app, threading.RLock(), "rec_put_settings", "rec_notice_tts", "rec_notice_delete")


def demo_seed(recdir: Path) -> None:
    """Zwei Beispielaufnahmen (Ton) fuer den Demo-Modus."""
    recdir.mkdir(parents=True, exist_ok=True)
    if any(recdir.glob("*.json")):
        return
    import math
    now = time.time()
    rows = [("in", "101", "+4917012345678", 95, "Max", "Mobil Anna",
             "[0:00] Max: Guten Tag, Muster.\n[0:02] Mobil Anna: Hallo, hier ist Anna, ich wollte kurz "
             "wegen des Termins morgen anrufen.\n[0:07] Max: Ja gerne, passt zehn Uhr?"),
            ("out", "102", "06151123456", 42, "Küche", "06151123456", "")]
    for i, (direction, internal, external, dur, a, b, text) in enumerate(rows):
        start = now - 3600 * (i * 20 + 2)
        rid = time.strftime("%Y%m%d-%H%M%S", time.localtime(start)) + f"-{i:06x}"
        with wave.open(str(recdir / f"{rid}.wav"), "wb") as w:
            w.setnchannels(2)
            w.setsampwidth(2)
            w.setframerate(8000)
            frames = bytearray()
            for n in range(8000 * 3):
                l = int(4000 * math.sin(2 * math.pi * 440 * n / 8000))
                r = int(4000 * math.sin(2 * math.pi * 660 * n / 8000))
                frames += l.to_bytes(2, "little", signed=True) + r.to_bytes(2, "little", signed=True)
            w.writeframes(bytes(frames))
        meta = {"id": rid, "start": start, "duration": dur, "direction": direction, "internal": internal,
                "external": external, "parties": [], "channels": [a, b], "codec": "G722", "file": f"{rid}.wav",
                "size": (recdir / f"{rid}.wav").stat().st_size, "transcript": text,
                "transcript_status": "ok" if text else "off", "mailed": "admin@example.de" if text else "",
                "mail_error": ""}
        (recdir / f"{rid}.json").write_text(json.dumps(meta, ensure_ascii=False))
