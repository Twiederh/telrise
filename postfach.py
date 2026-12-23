"""
postfach.py - Nachrichten der Postfächer für Apps und Benutzerseite, Betrieb ohne CME

Füllt app.config["VOICEMAIL"] wie voicemail.py. Statt des Dateinamens, der sich beim Löschen einer anderen Nachricht
ändert, bekommen Apps und Benutzerseite eine feste Kennung ("m" + msg_id von Asterisk).
"""

from __future__ import annotations

import re
from pathlib import Path

from flask import jsonify, request, send_file

import nachrichten
import video_nachricht
from nachrichten import FOLDERS, NachrichtFehler

RE_KENNUNG = re.compile(r"m(\d{1,20}-[0-9a-f]{8})")


def register(app, an) -> None:
    def postfaecher(d) -> dict[str, dict]:
        return {p["nummer"]: p for p in d.postfaecher if p["eingeschaltet"]}

    def settings() -> dict:
        return {"pilot": "*98", "mailboxes": {nr: {"email": p["email"]} for nr, p in postfaecher(an.daten()).items()}}

    def boxes(nummer: str) -> list[str]:
        """eigenes Postfach, dann die der Gruppen, in denen die Nummer Mitglied ist"""
        d = an.daten()
        da = postfaecher(d)
        return [n for n in [nummer, *(g["nummer"] for g in d.gruppen if nummer in g["mitglieder"])] if n in da]

    def name(box: str) -> str:
        d = an.daten()
        return next((x["name"] for x in d.anschluesse + d.gruppen if x["nummer"] == box), "")

    def gruppe(box: str) -> str:
        return next((g["name"] for g in an.daten().gruppen if g["nummer"] == box), "")

    def messages(box: str) -> list[dict]:
        buch = app.config.get("PHONEBOOK")
        out = []
        for m in nachrichten.list_messages(an.spool, box):
            if not RE_KENNUNG.fullmatch("m" + m["id"]):
                continue                              # wird gerade aufgesprochen
            if "@" in m["caller"]:                    # Adresse: als Name, die Apps machten aus der Nummer sonst nur ihre Ziffern
                m["caller_name"], m["caller"] = m["caller"], ""
            elif not re.fullmatch(r"\+?[0-9*#]+", m["caller"]):
                m["caller"] = m["caller_name"] = ""   # unterdrückt: "anonymous", "Unknown"
            elif not m["caller_name"] and buch:
                m["caller_name"] = buch["name"](m["caller"]) or ""
            if m["caller"] and app.config.get("EIGENBUCH"):
                m["caller_name"] = app.config["EIGENBUCH"]["name"](box, m["caller"]) or m["caller_name"]
            video = m["audio"] and video_nachricht.hat_bild(nachrichten.msg_path(an.spool, box, m["folder"], m["file"]).with_suffix(".wav"))
            out.append({**m, "file": "m" + m["id"], "video": video})
        return out

    def finden(box: str, folder: str, kennung: str) -> dict:
        """Der Ordner zählt nicht, die Liste in der App kann älter sein."""
        k = RE_KENNUNG.fullmatch(kennung)
        if box not in postfaecher(an.daten()) or folder not in FOLDERS or not k:
            raise NachrichtFehler("Nachricht nicht gefunden.")
        for m in nachrichten.list_messages(an.spool, box):
            if m["id"] == k.group(1):
                return m
        raise NachrichtFehler("Nachricht nicht gefunden.")

    def msg_path(box: str, folder: str, file: str) -> Path:
        m = finden(box, folder, file)
        return nachrichten.msg_path(an.spool, box, m["folder"], m["file"])

    def video(box: str, folder: str, file: str) -> Path:
        """MP4 einer Nachricht mit Bild (video_nachricht.py)"""
        try:
            return video_nachricht.mp4(msg_path(box, folder, file).with_suffix(".wav"), f"{box}-{file}")
        except video_nachricht.VideoFehler as e:
            raise NachrichtFehler(str(e)) from None

    def wird_abgehoert(box: str) -> bool:
        """VoiceMailMain merkt sich Plätze, nicht Nachrichten, und löscht erst beim Auflegen. Rückt inzwischen eine andere
        Nachricht auf den Platz, träfe es die."""
        for zeile in an.ami.command("core show channels concise").splitlines():
            feld = zeile.split("!")
            if len(feld) > 6 and feld[5] == "VoiceMailMain" and feld[6].partition("@")[0] == box:
                return True
        return False

    def msg_action(box: str, folder: str, file: str, action: dict) -> dict:
        m = finden(box, folder, file)
        if action.get("ToFolder") == m["folder"]:
            return {"ok": True}
        if wird_abgehoert(box):
            raise NachrichtFehler("Das Postfach wird gerade am Telefon abgehört. Bitte danach noch einmal versuchen.")
        return nachrichten.aktion(an.ami, box, m["folder"], m["id"], action)

    @app.errorhandler(NachrichtFehler)
    def on_err(e):
        return jsonify(ok=False, error=str(e)), 400

    @app.get("/api/voicemail/audio/<box>/<folder>/<file>")
    def vm_audio(box, folder, file):
        p = msg_path(box, folder, file).with_suffix(".wav")
        if not p.exists():
            return jsonify(ok=False, error="Aufnahme nicht gefunden"), 404
        return send_file(p, mimetype="audio/wav", max_age=0, as_attachment=request.args.get("download") == "1",
                         download_name=f"voicemail-{box}-{file}.wav")

    @app.get("/api/voicemail/video/<box>/<folder>/<file>")
    def vm_video(box, folder, file):
        return send_file(video(box, folder, file), mimetype="video/mp4", max_age=0, conditional=True,
                         as_attachment=request.args.get("download") == "1", download_name=f"voicemail-{box}-{file}.mp4")

    @app.delete("/api/voicemail/messages/<box>/<folder>/<file>")
    def vm_loeschen(box, folder, file):
        return jsonify(msg_action(box, folder, file, {"Action": "VoicemailRemove"}))

    @app.post("/api/voicemail/messages/<box>/<folder>/<file>/move")
    def vm_verschieben(box, folder, file):
        to = "Old" if folder == "INBOX" else "INBOX"
        return jsonify(msg_action(box, folder, file, {"Action": "VoicemailMove", "ToFolder": to}))

    app.config["VOICEMAIL"] = {"settings": settings, "numbers": an.numbers, "mbid": lambda n: n,
                               # immer: Die Apps holen die Nummer für den Knopf „Voicemail“ nur beim Start, ein später angelegtes Postfach
                               # kennten sie sonst nicht. Ohne Postfach beendet der Knopf das Klingeln trotzdem (Kamailio: 603).
                               "enabled": lambda: True, "messages": messages,
                               "msg_path": msg_path, "msg_action": msg_action,
                               # nur ohne CME: mehrere Postfächer je Nummer, feste Kennungen
                               "boxes": boxes, "video": video, "name": name, "gruppe": gruppe, "kennung": RE_KENNUNG}
