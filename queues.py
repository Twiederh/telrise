"""
queues.py - Gemeinsames der Warteschlangen (Asterisk app_queue): Muster, Strategien, Wartemusik umrechnen

Genutzt von warteschlange.py, umleitung.py, anrufsperre.py und assistenz.py.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from pathlib import Path


from db import open_db

BASE = Path(__file__).resolve().parent
RE_NUM = re.compile(r"^\+?[0-9*#]{1,32}$")
RE_NAME = re.compile(r"^[A-Za-z0-9 äöüÄÖÜß_.,()/+\-]{1,40}$")
RE_ID = re.compile(r"^[0-9a-f]{1,12}$")
STRATEGIES = {
    "ringall": "Alle gleichzeitig",
    "linear": "Der Reihe nach (immer ab dem ersten)",
    "rrmemory": "Reihum (beim Nächsten weitermachen)",
    "leastrecent": "Wer am längsten keinen Anruf hatte",
    "fewestcalls": "Wer die wenigsten Anrufe hatte",
    "random": "Zufällig",
}


def dial_targets(numbers: list[dict], cfgdir: Path) -> list[dict]:
    """Vorschläge fürs Durchstellen: Rufnummern der Telefone und Jitsi-Räume.
    Durchstellen geht aber an jede Nummer, die die CME wählen kann."""
    out = [{"number": n["number"], "name": n.get("name", "")} for n in numbers]
    rooms = open_db(cfgdir).get("telrise-jitsi", {}).get("rooms", [])
    have = {n["number"] for n in out}
    out += [{"number": r["number"], "name": f"Jitsi {r.get('room', '')}"} for r in rooms
            if r.get("number") and r["number"] not in have]
    return out

FALLBACKS = ["voicemail", "dial", "ivr", "hangup"]
MAX_MUSIC = 60 * 1024 * 1024
MAX_MUSIC_SECS = 1200


class QueueError(ValueError):
    pass


def parse_queue_show(out: str) -> dict[str, dict]:
    """queue show -> {q-<id>: {calls, completed, abandoned, holdtime, members: {nr: status}}}"""
    res, cur = {}, None
    for line in out.splitlines():
        m = re.match(r"^(q-[0-9a-f]+) has (\d+) calls?.*?\((\d+)s holdtime.*?C:(\d+), A:(\d+)", line)
        if m:
            cur = res[m.group(1)] = {"calls": int(m.group(2)), "holdtime": int(m.group(3)),
                                     "completed": int(m.group(4)), "abandoned": int(m.group(5)), "members": {}}
            continue
        mm = re.match(r"^\s+.*?(?:PJSIP/([^@\s]+)@cme|Local/([^@\s]+)@warteschlange-mitglied).*?\((Not in use|In use|Busy|Ringing|Unavailable|Invalid|"
                      r"On Hold|Unknown|paused)", line)
        if cur is not None and mm:
            cur["members"][mm.group(1) or mm.group(2)] = mm.group(3)
    return res


def convert(raw: bytes, dest: Path) -> int:
    """Audiodatei -> <dest>.wav (8 kHz) und <dest>.sln16 (16 kHz roh); gibt die Dauer in s zurueck."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise QueueError("ffmpeg fehlt auf dem Server.")
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "in"
        src.write_bytes(raw)
        norm = Path(tmp) / "norm.wav"
        r = subprocess.run([ffmpeg, "-v", "error", "-y", "-i", str(src), "-t", str(MAX_MUSIC_SECS), "-ac", "1",
                            "-ar", "16000", "-c:a", "pcm_s16le", "-af", "loudnorm=I=-20:TP=-3", str(norm)],
                           capture_output=True, timeout=300)
        if r.returncode != 0 or not norm.exists():
            raise QueueError("Die Datei konnte nicht umgewandelt werden: " +
                             r.stderr.decode(errors="replace")[-300:])
        for args, suffix in ((["-ar", "8000", "-c:a", "pcm_s16le"], ".wav"),
                             (["-ar", "16000", "-f", "s16le", "-c:a", "pcm_s16le"], ".sln16")):
            out = Path(tmp) / f"out{suffix}"
            r = subprocess.run([ffmpeg, "-v", "error", "-y", "-i", str(norm), *args, str(out)],
                               capture_output=True, timeout=300)
            if r.returncode != 0:
                raise QueueError("Umwandeln fehlgeschlagen: " + r.stderr.decode(errors="replace")[-300:])
            shutil.copyfile(out, dest.with_suffix(suffix))
        return int(norm.stat().st_size / 32000)
