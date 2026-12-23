"""Video-Ansage des Postfachs (nur ohne CME): auf der Benutzerseite mit der Kamera aufgenommen oder hochgeladen.

Im Ordner sounds liegen je Postfach vm-selbst-<nummer>.wav16 (Ton), .h264 (Bild als RTP-Nutzlasten, video_nachricht.py) und .mp4
(nur zum Ansehen). Der Wählplan ([aufsprechen]) spielt sie Anrufern mit Bild vor jeder anderen Ansage, sobald die .h264 da ist; wer
ohne Bild anruft, hört die übliche Begrüßung. Der Ordner sounds wird auf den zweiten Server gespiegelt.
"""
from __future__ import annotations

import re
import subprocess
import tempfile
import threading
from pathlib import Path

from flask import abort, jsonify, request, send_file

import video_nachricht

SEKUNDEN = 60
MAX_BYTES = 200 * 1024 * 1024
BILDER = 25
FORMATE = "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm"      # nichts, was auf andere Dateien oder Adressen verweist (Wiedergabelisten)
_lauf = threading.Lock()


class AnsageFehler(ValueError):
    pass


def dateien(sounds: Path, nr: str) -> list[Path]:
    """.h264 zuerst: An ihr erkennt der Wählplan die Ansage"""
    return [sounds / f"vm-selbst-{nr}{e}" for e in (".h264", ".wav16", ".mp4")]


def loeschen(sounds: Path, nr: str) -> None:
    for p in dateien(sounds, nr):
        p.unlink(missing_ok=True)


def _ffmpeg(*arg) -> None:
    try:
        r = subprocess.run(["nice", "-n", "15", "ffmpeg", "-nostdin", "-v", "error", "-y", *map(str, arg)], capture_output=True, text=True, timeout=240)
    except subprocess.TimeoutExpired:
        raise AnsageFehler("Das Umwandeln dauert zu lange.") from None
    if r.returncode:
        print(f"Video-Ansage: ffmpeg scheitert ({r.stderr.strip()[-200:]})", flush=True)
        raise AnsageFehler("Das Video lässt sich nicht lesen. Es braucht Bild und Ton (MP4, MOV oder WebM).")


def ablegen(sounds: Path, nr: str, quelle: Path) -> None:
    sounds.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        mp4, ton, roh, bild = (Path(tmp) / n for n in ("a.mp4", "a.wav", "a.264", "a.rtp"))
        # Baseline, jede Sekunde ein Schlüsselbild: Der Anrufer braucht eins, bevor er etwas sieht
        _ffmpeg("-protocol_whitelist", "file", "-format_whitelist", FORMATE, "-i", quelle, "-t", SEKUNDEN, "-map", "0:v:0", "-map", "0:a:0",
                "-vf", f"fps={BILDER},scale=640:360:force_original_aspect_ratio=decrease,pad=640:360:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p",
                "-c:v", "libx264", "-profile:v", "baseline", "-level", "3.0", "-preset", "fast", "-threads", "2", "-g", BILDER, "-sc_threshold", "0",
                "-b:v", "600k", "-maxrate", "700k", "-bufsize", "350k", "-x264-params", "slices=1:repeat-headers=1",
                "-af", "aresample=async=1:first_pts=0,loudnorm=I=-20:TP=-2", "-c:a", "aac", "-ar", "48000", "-ac", "1", "-movflags", "+faststart", mp4)
        _ffmpeg("-i", mp4, "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", ton)
        _ffmpeg("-i", mp4, "-an", "-c:v", "copy", "-bsf:v", "h264_mp4toannexb", "-f", "h264", roh)
        video_nachricht.rtp_schreiben(roh.read_bytes(), bild, BILDER)
        ziele = dateien(sounds, nr)
        ziele[0].unlink(missing_ok=True)
        for q, z in ((mp4, ziele[2]), (ton, ziele[1]), (bild, ziele[0])):
            t = z.with_name(f".{z.name}.tmp")
            t.write_bytes(q.read_bytes())
            t.chmod(0o644)
            t.replace(z)


def register(app, an) -> None:
    def pruefen(nr: str) -> None:
        if not re.fullmatch(r"\d{1,20}", nr) or not any(p["nummer"] == nr and p["eingeschaltet"] for p in an.daten().postfaecher):
            raise AnsageFehler("Dieses Postfach gibt es nicht.")

    @app.errorhandler(AnsageFehler)
    def fehler(e):
        return jsonify(ok=False, error=str(e)), 400

    @app.get("/api/voicemail/ansage/<nr>")
    def video_ansage(nr):
        """Video-Ansage eines Postfachs als MP4"""
        pruefen(nr)
        p = dateien(an.sounds, nr)
        if not p[0].exists() or not p[2].exists():
            abort(404)
        return send_file(p[2], mimetype="video/mp4", max_age=0, conditional=True)

    @app.post("/api/voicemail/ansage/<nr>")
    def video_ansage_neu(nr):
        """Video-Ansage hochladen (Feld datei, höchstens 60 Sekunden)"""
        pruefen(nr)
        request.max_content_length = MAX_BYTES
        f = request.files.get("datei")
        if not f:
            raise AnsageFehler("Keine Datei.")
        if not _lauf.acquire(blocking=False):
            raise AnsageFehler("Es wird gerade eine andere Ansage umgewandelt. Bitte gleich noch einmal versuchen.")
        try:
            with tempfile.TemporaryDirectory() as tmp:
                q = Path(tmp) / "quelle"
                f.save(q)
                ablegen(an.sounds, nr, q)
        finally:
            _lauf.release()
        return jsonify(ok=True)

    @app.delete("/api/voicemail/ansage/<nr>")
    def video_ansage_weg(nr):
        """Video-Ansage löschen, danach gilt wieder die übliche Begrüßung"""
        pruefen(nr)
        loeschen(an.sounds, nr)
        return jsonify(ok=True)
