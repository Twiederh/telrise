"""
nachrichten.py - Nachrichten im Spool von Asterisk (app_voicemail) lesen, verschieben, löschen

Gemeinsam für die Voicemail der CME (voicemail.py) und den Betrieb ohne CME (postfach.py).
"""

from __future__ import annotations

import configparser
import re
import threading
from pathlib import Path

FOLDERS = {"INBOX": "Neu", "Old": "Gehört"}
SPERRE = threading.RLock()        # Löschen und Verschieben über Asterisk und im Spool (voicemail_abgleich.py) nie zugleich


class NachrichtFehler(ValueError):
    pass


def resequence(folder: Path) -> None:
    msgs = sorted({f.stem for f in folder.glob("msg*.*")})
    for i, stem in enumerate(msgs):
        new = f"msg{i:04d}"
        if stem != new:
            for f in folder.glob(stem + ".*"):
                f.rename(folder / (new + f.suffix))


def read_msg(txt: Path) -> dict:
    cp = configparser.ConfigParser(interpolation=None, strict=False)
    try:
        cp.read_string(txt.read_text(encoding="utf-8", errors="replace"))
        return dict(cp["message"]) if cp.has_section("message") else {}
    except Exception:
        return {}


def parse_callerid(cid: str) -> tuple[str, str]:
    m = re.match(r'^\s*"?([^"<]*?)"?\s*<([^>]*)>\s*$', cid or "")
    if m:
        return m.group(1).strip(), m.group(2).strip()
    return "", (cid or "").strip()


def list_messages(spool: Path, mailbox: str) -> list[dict]:
    out = []
    for folder in FOLDERS:
        d = spool / "default" / mailbox / folder
        if not d.is_dir():
            continue
        for txt in sorted(d.glob("msg*.txt")):
            info = read_msg(txt)
            wav = txt.with_suffix(".wav")
            name, number = parse_callerid(info.get("callerid", ""))
            out.append({"folder": folder, "file": txt.stem, "id": info.get("msg_id", ""),
                        "time": int(info.get("origtime") or 0), "duration": int(info.get("duration") or 0),
                        "caller_name": name, "caller": number, "audio": wav.exists()})
    out.sort(key=lambda m: -m["time"])
    return out


def msg_path(spool: Path, box: str, folder: str, file: str) -> Path:
    if not re.fullmatch(r"\d{1,32}", box) or folder not in FOLDERS or not re.fullmatch(r"msg\d{4}", file):
        raise NachrichtFehler("Ungueltige Nachricht")
    return spool / "default" / box / folder / file


def msg_action(ami, spool: Path, box: str, folder: str, file: str, action: dict) -> dict:
    """Nachricht über Asterisk löschen oder verschieben (action = AMI-Aktion ohne die Angaben zur Nachricht)"""
    info = read_msg(msg_path(spool, box, folder, file).with_suffix(".txt"))
    if not info.get("msg_id"):
        raise NachrichtFehler("Nachricht nicht gefunden.")
    return aktion(ami, box, folder, info["msg_id"], action)


def abgehoert(ami) -> set[str]:
    """Postfächer, die gerade jemand abhört. VoiceMailMain merkt sich Plätze, nicht Nachrichten, und löscht erst beim
    Auflegen. Rückt inzwischen eine andere Nachricht auf den Platz, träfe es die."""
    feld = [z.split("!") for z in ami.command("core show channels concise").splitlines()]
    return {f[6].partition("@")[0] for f in feld if len(f) > 6 and f[5] == "VoiceMailMain"}


def aktion(ami, box: str, folder: str, msg_id: str, action: dict) -> dict:
    with SPERRE:
        r = ami.run({**action, "Context": "default", "Mailbox": box, "Folder": folder, "ID": msg_id})[0]
    if r.get("Response") != "Success":
        raise NachrichtFehler(f"Asterisk: {r.get('Message', 'Fehler')}")
    try:
        ami.run({"Action": "VoicemailRefresh", "Context": "default", "Mailbox": box})
    except Exception:
        pass
    return {"ok": True}
