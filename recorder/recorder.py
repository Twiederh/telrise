#!/usr/bin/env python3
"""
recorder.py - Auswertung der Gesprächsaufzeichnung

Asterisk der Anlage zeichnet selbst auf (MixMonitor, Konferenzen über die Brücke) und legt fertige
Dateien in den Eingang (EINGANG): <id>-r.sln16 (extern), <id>-t.sln16 (intern) bzw. <id>.wav einer
Konferenz, zuletzt <id>.fertig. telrise legt <id>.info.json dazu (Teilnehmer, Ein/Aus). Aufbau der
Dateien: README.

Ergebnis je Gespräch in REC_DIR:
  <id>.mp3    Stereo: links die interne Seite, rechts die Gegenseite (Konferenz: mono)
  <id>.json   Zeit, Dauer, Richtung, Rufnummern, Abschrift, Mailstatus

Danach optional: Abschrift (Whisper, je Kanal getrennt -> Dialog), Mail mit Anhang,
automatisches Löschen nach N Tagen. Einstellungen liest der Dienst bei jedem Durchlauf aus
REC_CONFIG (schreibt telrise).

Umgebung: EINGANG, REC_DIR, REC_CONFIG, WHISPER_URL, WHISPER_LANGUAGE, WHISPER_TIMEOUT, SMTP_*, MAIL_CA.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import smtplib
import ssl
import subprocess
import sys
import threading
import time
import urllib.request
import uuid
from array import array
from collections import deque
from email.message import EmailMessage
from email.utils import formataddr, formatdate
from pathlib import Path

VERSION = "2.0"
REC_DIR = Path(os.environ.get("REC_DIR", "/recordings"))
REC_CONFIG = Path(os.environ.get("REC_CONFIG", "/config/telrise-recording.json"))
SPRACHDATEI = REC_CONFIG.with_name("sprache")

SPRACHEN = Path(__file__).resolve().parent / "sprachen"


def sprache() -> dict:
    """Übersetzungen der Mail in der Sprache der Anlage (Datei neben REC_CONFIG, schreibt telrise); leer = Deutsch"""
    try:
        s = SPRACHDATEI.read_text(encoding="utf-8").strip()
        if s == "de" or not re.fullmatch(r"[a-z]{2}", s):
            return {}
        p = SPRACHEN / f"{s}.json"          # sonst aus einem Sprachpaket (telrise, plugins.py)
        return json.loads((p if p.exists() else SPRACHDATEI.with_name("sprachen") / "recorder" / p.name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def L(deutsch: str, *werte) -> str:
    t = sprache().get(deutsch) or deutsch
    return re.sub(r"\{(\d)\}", lambda m: str(werte[int(m[1])]) if int(m[1]) < len(werte) else m[0], t)


EINGANG = Path(os.environ.get("EINGANG", "/eingang"))              # fertige Dateien aus Asterisk
EINGANG_RATE = 16000                                            # sln16
INFO_WARTEN = 5                                                 # Sekunden auf info.json nach .fertig
RE_ID = re.compile(r"^[0-9]{8}-[0-9]{6}-[0-9a-f]{6}$")
RE_ID_ANFANG = re.compile(r"^([0-9]{8}-[0-9]{6}-[0-9a-f]{6})[.-]")
MAIL_MAX = 18 * 1024 * 1024                                     # groessere Anhaenge weglassen

LOG = deque(maxlen=60)


def log(text: str) -> None:
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {text}"
    LOG.append(line)
    print(line, flush=True)


def settings() -> dict:
    s = {"transcript": True, "mail": False, "emails": {}, "default_email": "",
         "retention_days": 90, "min_secs": 3}
    try:
        s.update(json.loads(REC_CONFIG.read_text()))
    except (FileNotFoundError, ValueError):
        pass
    return s


# --------------------------------------------------------------------------
# Auswertung: Audio, Abschrift, Mail
# --------------------------------------------------------------------------

def ffmpeg(args: list[str], data: bytes | None = None, timeout: int = 900) -> bytes:
    r = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", *args], input=data, capture_output=True,
                       timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.decode(errors="replace")[-400:])
    return r.stdout


def digits(n: str) -> str:
    return re.sub(r"[^0-9+]", "", n or "")


def transcribe(wav: Path) -> list[dict]:
    url = os.environ.get("WHISPER_URL", "").rstrip("/")
    if not url:
        raise RuntimeError("WHISPER_URL fehlt")
    boundary = uuid.uuid4().hex
    body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"audio_file\"; filename=\"{wav.name}\"\r\n"
            f"Content-Type: audio/wav\r\n\r\n").encode() + wav.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
    lang = os.environ.get("WHISPER_LANGUAGE", "de")
    req = urllib.request.Request(
        f"{url}/asr?task=transcribe&language={lang}&output=json&encode=true&vad_filter=true",
        data=body, method="POST", headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    with urllib.request.urlopen(req, timeout=int(os.environ.get("WHISPER_TIMEOUT", "1800"))) as r:
        j = json.loads(r.read().decode("utf-8", "replace") or "{}")
    segs = j.get("segments") or []
    if not segs and j.get("text"):
        segs = [{"start": 0, "text": j["text"]}]
    return [{"start": float(x.get("start") or 0), "text": " ".join(str(x.get("text") or "").split())}
            for x in segs if str(x.get("text") or "").strip()]


def fmt_pos(sec: float) -> str:
    sec = int(sec)
    return f"{sec // 60}:{sec % 60:02d}"


def send_mail(to: str, meta: dict, mp3: Path) -> None:
    user = os.environ.get("SMTP_USER", "")
    sender = os.environ.get("SMTP_FROM", "") or user
    if not user:
        raise RuntimeError("SMTP_USER fehlt")
    t = time.localtime(meta["start"])
    richtung = {"in": "eingehend", "out": "ausgehend"}.get(meta["direction"], "")
    other = meta["external"] or L("unbekannt")
    msg = EmailMessage()
    msg["From"] = formataddr((L("Gesprächsaufzeichnung"), sender))
    msg["To"] = to
    msg["Date"] = formatdate(localtime=True)
    msg["Subject"] = (f"{L('Gesprächsaufzeichnung')} {other} ("
                      + (f"{L(richtung)}, " if richtung else "") + f"{time.strftime('%d.%m.%Y %H:%M', t)})")
    lines = [L({"eingehend": "Eingehendes Gespräch", "ausgehend": "Ausgehendes Gespräch"}.get(richtung, "Gespräch")), "",
             L("Datum:   {0}", time.strftime("%d.%m.%Y %H:%M:%S", t)), L("Dauer:   {0} min", fmt_pos(meta["duration"])),
             L("Intern:  {0}", meta["internal"] or "–"), L("Extern:  {0}", other), ""]
    big = mp3.stat().st_size > MAIL_MAX
    if big:
        lines += [L("Die Aufnahme ist zu groß für den Anhang, sie liegt in telrise unter Aufzeichnung."), ""]
    if meta.get("transcript"):
        lines += [L("Abschrift (automatisch erstellt, kann Fehler enthalten):"), "", meta["transcript"], ""]
    msg.set_content("\n".join(lines))
    if not big:
        msg.add_attachment(mp3.read_bytes(), maintype="audio", subtype="mpeg",
                           filename=f"{L('gespraech')}-{meta['id']}.mp3")
    host = os.environ.get("SMTP_HOST", "smtp.mail.me.com")
    port = int(os.environ.get("SMTP_PORT", "587"))
    ctx = ssl.create_default_context()
    ca = os.environ.get("MAIL_CA", "/config/mail-ca.pem")      # Mailserver mit eigenem Zertifikat (mail_tls.py)
    if os.path.isfile(ca):
        ctx.load_verify_locations(cafile=ca)
        ctx.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
    s = smtplib.SMTP_SSL(host, port, timeout=60, context=ctx) if port == 465 else smtplib.SMTP(host, port, timeout=60)
    with s:
        if port != 465:
            s.starttls(context=ctx)
        s.login(user, os.environ.get("SMTP_PASSWORD", ""))
        s.send_message(msg, from_addr=sender, to_addrs=[to])


def recipient(s: dict, meta: dict) -> str:
    merged = {**(s.get("vm_emails") or {}), **(s.get("emails") or {})}   # leer = Voicemail-Adresse
    emails = {digits(k): v for k, v in merged.items() if v}
    for n in (meta["internal"], meta["external"]):
        if n and digits(n) in emails:
            return emails[digits(n)]
    for n in (meta["internal"], meta["external"]):     # z. B. Durchwahl am Ende der Rufnummer
        for k, v in emails.items():
            if n and len(k) >= 2 and digits(n).endswith(k):
                return v
    return s.get("default_email", "")


def auswerten(rid: str, pcms: list[Path], rate: int, meta: dict, s: dict, tmp: Path) -> None:
    """Aus den PCM-Kanälen (s16le, mono, gleich lang;
    links zuerst) MP3, JSON, Abschrift und Mail erzeugen. `meta` ist das fertige Ergebnis ohne
    Größe, Abschrift und Mailstatus."""
    REC_DIR.mkdir(parents=True, exist_ok=True)
    mp3 = REC_DIR / f"{rid}.mp3"
    inputs = []
    for p in pcms:
        inputs += ["-f", "s16le", "-ar", str(rate), "-ac", "1", "-i", str(p)]
    if len(pcms) == 2:
        ffmpeg([*inputs, "-filter_complex", "[0:a][1:a]amerge=inputs=2[a]", "-map", "[a]",
                "-c:a", "libmp3lame", "-b:a", "64k", str(mp3)])
    else:
        ffmpeg([*inputs, "-c:a", "libmp3lame", "-b:a", "32k", str(mp3)])
    meta["size"] = mp3.stat().st_size
    duration = meta["duration"]
    meta_path = REC_DIR / f"{rid}.json"

    def save() -> None:
        tmpf = meta_path.with_suffix(".json.tmp")
        tmpf.write_text(json.dumps(meta, ensure_ascii=False, indent=1))
        tmpf.replace(meta_path)
    if s.get("transcript"):
        meta["transcript_status"] = "pending"
    save()
    log(f"{rid}: {fmt_pos(duration)} min gespeichert ({meta['internal'] or '?'} / {meta['external'] or '?'})")

    if s.get("transcript"):
        try:
            t0, rows = time.time(), []
            for i, p in enumerate(pcms):
                wav = tmp / f"ch{i}.wav"
                ffmpeg(["-f", "s16le", "-ar", str(rate), "-ac", "1", "-i", str(p), "-ar", "16000", str(wav)])
                rows += [(x["start"], i, x["text"]) for x in transcribe(wav)]
            rows.sort()
            out, last = [], None
            for start, i, text in rows:
                if out and last == i:
                    out[-1] += " " + text
                else:
                    out.append(f"[{fmt_pos(start)}] {meta['channels'][i]}: {text}")
                last = i
            meta["transcript"], meta["transcript_status"] = "\n".join(out), "ok"
            log(f"{rid}: Abschrift in {time.time() - t0:.0f} s")
        except Exception as e:
            meta["transcript_status"] = "failed"
            log(f"{rid}: Abschrift fehlgeschlagen: {type(e).__name__}: {e}")
        save()

    if s.get("mail"):
        to = recipient(s, meta)
        if to:
            try:
                send_mail(to, meta, mp3)
                meta["mailed"] = to
                log(f"{rid}: Mail an {to}")
            except Exception as e:
                meta["mail_error"] = f"{type(e).__name__}: {e}"[:300]
                log(f"{rid}: Mail an {to} fehlgeschlagen: {meta['mail_error']}")
            save()


# --------------------------------------------------------------------------
# Eingang: fertige Dateien aus Asterisk
# --------------------------------------------------------------------------

def eingang_ids() -> set[str]:
    """IDs mit .fertig im Eingang (nur gültige)"""
    return {p.name[:-len(".fertig")] for p in EINGANG.glob("*.fertig")
            if RE_ID.match(p.name[:-len(".fertig")])}


def eingang_loeschen(rid: str) -> None:
    for p in EINGANG.glob(rid + "*"):
        if p.name[len(rid):len(rid) + 1] in (".", "-"):
            p.unlink(missing_ok=True)


def eingang_wiederaufnehmen() -> None:
    """Beim Start: eine unterbrochene Auswertung (.arbeit) neu beginnen, falls es noch kein Ergebnis gibt"""
    if not EINGANG.is_dir():
        return
    for p in EINGANG.glob("*.arbeit"):
        rid = p.name[:-len(".arbeit")]
        if not RE_ID.match(rid):
            continue
        if (REC_DIR / f"{rid}.json").exists():
            eingang_loeschen(rid)
        else:
            p.rename(EINGANG / f"{rid}.fertig")


def eingang_pcm(rid: str, fertig: dict, tmp: Path) -> tuple[list[Path], str]:
    """Dateien eines Gesprächs -> (PCM-Kanäle links zuerst, Fehlertext). Links intern, rechts extern.
    Gespräche können Stunden dauern: Die Dateien werden kopiert bzw. stückweise getrennt, nie ganz gelesen; die Kanäle
    werden auf die größere Länge mit Stille aufgefüllt (truncate)."""
    def da(name: str) -> Path | None:
        p = EINGANG / name
        return p if p.exists() else None

    if fertig["richtung"] == "conf":
        out = tmp / "ch0.s16"
        if src := da(f"{rid}.sln16"):
            shutil.copyfile(src, out)
        elif src := da(f"{rid}.wav"):
            ffmpeg(["-i", str(src), "-f", "s16le", "-ac", "1", "-ar", str(EINGANG_RATE), str(out)])
        else:
            return [], "keine Sprachdatei"
        pcms = [out]
    else:
        pcms = [tmp / "ch0.s16", tmp / "ch1.s16"]          # intern, extern
        if src := da(f"{rid}.sln16"):                       # Stereo: links extern, rechts intern
            with open(src, "rb") as f, open(pcms[0], "wb") as intern, open(pcms[1], "wb") as extern:
                while block := f.read(1 << 20):
                    a = array("h")
                    a.frombytes(block[:len(block) // 4 * 4])   # Blockgröße durch 4 teilbar: nur am Ende ein Rest
                    extern.write(a[0::2].tobytes())
                    intern.write(a[1::2].tobytes())
        else:
            r, t = da(f"{rid}-r.sln16"), da(f"{rid}-t.sln16")
            if r is None and t is None:
                return [], "keine Sprachdatei"
            for src, out in ((t, pcms[0]), (r, pcms[1])):
                if src:
                    shutil.copyfile(src, out)
                else:
                    out.write_bytes(b"")
    n = max(p.stat().st_size for p in pcms) // 2 * 2
    for p in pcms:
        with open(p, "r+b") as f:
            f.truncate(n)
    return pcms, ""


# Gescheiterte Auswertungen: <id>.fehler bleibt samt Tondateien liegen und wird erneut versucht (nach 10 min, dann
# jeweils doppelt so lange, höchstens täglich; nach einem Neustart gleich). {id: (nächster Versuch, Abstand)}
FEHLER: dict[str, tuple[float, float]] = {}


def eingang_gescheitert(rid: str, arbeit: Path) -> None:
    abstand = min(FEHLER[rid][1] * 2, 86400.0) if rid in FEHLER else 600.0
    FEHLER[rid] = (time.time() + abstand, abstand)
    arbeit.rename(EINGANG / f"{rid}.fehler")
    log(f"{rid}: Aufnahme bleibt im Eingang, neuer Versuch in {abstand / 60:.0f} min")


def eingang_erneut(s: dict) -> None:
    tage = float(s.get("retention_days") or 0)
    for p in EINGANG.glob("*.fehler"):
        rid = p.name[:-len(".fehler")]
        if not RE_ID.match(rid):
            continue
        if tage > 0 and time.time() - p.stat().st_mtime > tage * 86400:
            log(f"{rid}: nicht auswertbar und älter als {tage:g} Tage, gelöscht")
            FEHLER.pop(rid, None)
            eingang_loeschen(rid)
        elif time.time() >= FEHLER.get(rid, (0.0, 0.0))[0]:
            p.rename(EINGANG / f"{rid}.fertig")


def eingang_auswerten(rid: str, s: dict) -> None:
    arbeit = EINGANG / f"{rid}.arbeit"
    try:
        (EINGANG / f"{rid}.fertig").rename(arbeit)         # Sperre: nur ein Durchlauf bekommt die Datei
    except OSError:
        return
    tmp = REC_DIR / ".tmp" / rid
    behalten = False
    try:
        if (REC_DIR / f"{rid}.json").exists():
            log(f"{rid}: schon ausgewertet, Eingang verworfen")
            return
        try:
            f = json.loads(arbeit.read_text())
            f = f if isinstance(f, dict) else {}
        except ValueError:
            f = {}
        info = {}
        try:
            info = json.loads((EINGANG / f"{rid}.info.json").read_text())
            info = info if isinstance(info, dict) else {}
        except (OSError, ValueError):
            pass
        richtung = f.get("richtung") if f.get("richtung") in ("in", "out", "conf") else ""
        fertig = {"richtung": richtung, "intern": digits(str(f.get("intern") or ""))[:40],
                  "extern": digits(str(f.get("extern") or ""))[:40]}
        if info.get("direction") in ("in", "out", "conf"):
            fertig["richtung"] = info["direction"]
        tmp.mkdir(parents=True, exist_ok=True)
        pcms, fehler = eingang_pcm(rid, fertig, tmp)
        if not pcms:
            log(f"{rid}: {fehler}, verworfen")
            return
        rate = EINGANG_RATE
        duration = pcms[0].stat().st_size / 2 / rate
        if duration < float(s.get("min_secs") or 0):
            log(f"{rid}: nur {duration:.1f} s, verworfen")
            return
        conf = fertig["richtung"] == "conf"
        internal = str(info.get("internal", fertig["intern"]) or "")
        external = str(info.get("external", fertig["extern"]) or "")
        parties = info.get("parties")
        if not isinstance(parties, list):
            parties = [{"number": n, "name": ""} for n in (internal, external) if n]
        channels = info.get("channels")
        if not isinstance(channels, list) or len(channels) != len(pcms):
            channels = ["Konferenz"] if conf else ["Intern", "Extern"]
        events = info.get("events")
        if not isinstance(events, list) or not events:
            events = [[0.0, True]]
        start = info.get("start")
        if not isinstance(start, (int, float)):
            start = arbeit.stat().st_mtime - duration
        meta = {"id": rid, "start": round(start, 1), "duration": round(duration, 1),
                "direction": fertig["richtung"], "internal": internal, "external": external,
                "parties": parties, "channels": [str(c) for c in channels],
                "codec": "SLIN16", "file": f"{rid}.mp3", "size": 0,
                "partial": len(events) > 1 or not events[0][1],
                "events": events,
                "transcript": "", "transcript_status": "off", "mailed": "", "mail_error": ""}
        auswerten(rid, pcms, rate, meta, s, tmp)
    except Exception as e:
        log(f"{rid}: Auswertung fehlgeschlagen: {type(e).__name__}: {e}")
        behalten = not (REC_DIR / f"{rid}.json").exists()       # mit Ergebnis (MP3 und JSON) ist nichts verloren
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        if behalten:
            eingang_gescheitert(rid, arbeit)
        else:
            FEHLER.pop(rid, None)
            eingang_loeschen(rid)


def eingang_einmal(warten: float | None = None) -> None:
    """Ein Durchlauf über den Eingang: fertige Gespräche auswerten, alte Reste ohne .fertig löschen.
    `.fertig` kommt zuletzt; telrise legt `info.json` kurz davor oder danach ab, darauf wartet ein
    frisches `.fertig` bis zu `warten` Sekunden (Standard INFO_WARTEN)."""
    if not EINGANG.is_dir():
        return
    warten = INFO_WARTEN if warten is None else warten
    s = settings()
    jetzt = time.time()
    eingang_erneut(s)
    fertige = eingang_ids()
    for rid in sorted(fertige):
        p = EINGANG / f"{rid}.fertig"
        try:
            if not (EINGANG / f"{rid}.info.json").exists() and jetzt - p.stat().st_mtime < warten:
                continue
        except OSError:
            continue
        eingang_auswerten(rid, s)
    laufend = {x.stem for muster in ("*.arbeit", "*.fehler") for x in EINGANG.glob(muster)}
    for p in EINGANG.iterdir():
        m = RE_ID_ANFANG.match(p.name)
        if m and m.group(1) in laufend:
            continue
        try:
            if p.is_file() and jetzt - p.stat().st_mtime > 86400:
                p.unlink(missing_ok=True)
        except OSError:
            pass


def eingang() -> None:
    while True:
        try:
            eingang_einmal()
        except Exception as e:
            log(f"Eingang: {type(e).__name__}: {e}")
        time.sleep(2)


def housekeeping() -> None:
    """Statusdatei fuer telrise, alte Aufnahmen und Reste loeschen."""
    last_clean = 0.0
    while True:
        try:
            REC_DIR.mkdir(parents=True, exist_ok=True)
            # "active" und "queue" bleiben leer stehen: telrise liest die Felder (laufende Gespräche kennt nur Asterisk)
            st = {"time": time.time(), "version": VERSION, "eingang": EINGANG.is_dir(), "active": [], "queue": 0,
                  "log": list(LOG)[-25:]}
            tmp = REC_DIR / ".status.json.tmp"
            tmp.write_text(json.dumps(st, ensure_ascii=False))
            tmp.replace(REC_DIR / ".status.json")
            if time.time() - last_clean > 3600:
                last_clean = time.time()
                days = float(settings().get("retention_days") or 0)
                if days > 0:
                    limit = time.time() - days * 86400
                    n = 0
                    for meta in REC_DIR.glob("*.json"):
                        try:
                            start = json.loads(meta.read_text()).get("start", meta.stat().st_mtime)
                        except ValueError:
                            start = meta.stat().st_mtime
                        if start < limit:
                            for f in REC_DIR.glob(meta.stem + ".*"):
                                f.unlink(missing_ok=True)
                            n += 1
                    if n:
                        log(f"{n} Aufnahmen älter als {days:g} Tage gelöscht")
                for d in (REC_DIR / ".tmp").glob("*") if (REC_DIR / ".tmp").is_dir() else []:
                    if time.time() - d.stat().st_mtime > 86400:
                        shutil.rmtree(d, ignore_errors=True)
        except Exception as e:
            log(f"Aufräumen: {type(e).__name__}: {e}")
        time.sleep(2)


def main() -> None:
    if not shutil.which("ffmpeg"):
        sys.exit("ffmpeg fehlt")
    # Reste eines Absturzes verwerfen
    shutil.rmtree(REC_DIR / ".tmp", ignore_errors=True)
    eingang_wiederaufnehmen()
    log(f"telrise-recorder {VERSION}: Eingang {EINGANG}" + ("" if EINGANG.is_dir() else " (Ordner fehlt)"))
    for fn in (housekeeping, eingang):
        threading.Thread(target=fn, daemon=True, name=fn.__name__).start()
    while True:
        time.sleep(3600)


if __name__ == "__main__":
    main()
