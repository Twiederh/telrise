"""
media.py - Hintergrundbilder und Klingeltoene fuer die Cisco-Telefone: Umrechnen und Listen

Rechnet hochgeladene Bilder und Audiodateien in die Formate der Cisco-Telefone um und liest und schreibt die Listen
(Desktops/800x480x24/List.xml, RingList.xml, Ringlist-wb.xml). Ablage und Web-Endpunkte: cisco_medien.py.

Formate:
- Hintergrund 88xx: PNG 800x480, 8 Bit RGB; Vorschaubild 139x109
- Klingelton: Rohdaten 8 kHz, 8 Bit mu-law, mono, Laenge ein Vielfaches von
  240 Byte, hoechstens 16080 Byte (gut 2 Sekunden)
"""

from __future__ import annotations

import io
import os
import posixpath
import re
import shutil
import subprocess
import tempfile
import wave
from xml.sax.saxutils import escape, quoteattr


WALL_SIZE = (800, 480)
THUMB_SIZE = (139, 109)
RING_MAX = 16080
RING_STEP = 240
RING_RATE = 8000
RING_LISTS = ("RingList.xml", "Ringlist-wb.xml", "DistinctiveRingList.xml")
MAX_UPLOAD = 30 * 1024 * 1024

RE_SLUG = re.compile(r"^[A-Za-z0-9_\-]{1,40}$")
RE_DISPLAY = re.compile(r"^[A-Za-z0-9 äöüÄÖÜß_.,()/+\-]{1,40}$")


class MediaError(ValueError):
    pass


# --------------------------------------------------------------------------
# Umrechnen
# --------------------------------------------------------------------------

def slugify(text: str) -> str:
    repl = {"ä": "ae", "ö": "oe", "ü": "ue", "Ä": "Ae", "Ö": "Oe", "Ü": "Ue", "ß": "ss"}
    s = "".join(repl.get(c, c) for c in (text or "").strip())
    s = re.sub(r"[^A-Za-z0-9_\-]+", "_", s).strip("_")
    return s[:40]


def convert_image(data: bytes) -> tuple[bytes, bytes]:
    """Beliebiges Bild -> (PNG 800x480, Vorschaubild 139x109), mittig zugeschnitten."""
    try:
        from PIL import Image, ImageOps
    except ImportError:
        raise MediaError("Pillow fehlt (pip install pillow).")
    try:
        im = Image.open(io.BytesIO(data))
        im = ImageOps.exif_transpose(im)
    except Exception:
        raise MediaError("Die Datei ist kein lesbares Bild.")
    if im.mode in ("RGBA", "LA", "P"):
        im = im.convert("RGBA")
        bg = Image.new("RGB", im.size, (0, 0, 0))
        bg.paste(im, mask=im.split()[3])
        im = bg
    else:
        im = im.convert("RGB")
    full = ImageOps.fit(im, WALL_SIZE, Image.LANCZOS)
    thumb = ImageOps.fit(full, THUMB_SIZE, Image.LANCZOS)

    def png(img) -> bytes:
        buf = io.BytesIO()
        img.save(buf, "PNG", optimize=True)   # ohne Metadaten, 8 Bit RGB
        return buf.getvalue()

    return png(full), png(thumb)


def _ulaw_encode(sample: int) -> int:
    bias, clip = 0x84, 32635
    sign = 0
    if sample < 0:
        sample, sign = -sample, 0x80
    sample = min(sample, clip) + bias
    exponent = max((sample >> 7).bit_length() - 1, 0)
    mantissa = (sample >> (exponent + 3)) & 0x0F
    return ~(sign | (exponent << 4) | mantissa) & 0xFF


def _ulaw_decode(byte: int) -> int:
    u = ~byte & 0xFF
    sign, exponent, mantissa = u & 0x80, (u >> 4) & 0x07, u & 0x0F
    s = (((mantissa << 3) + 0x84) << exponent) - 0x84
    return -s if sign else s


ULAW_DECODE = [_ulaw_decode(i) for i in range(256)]


def ulaw_to_wav(raw: bytes) -> bytes:
    import array
    pcm = array.array("h", (ULAW_DECODE[b] for b in raw))
    if pcm.itemsize != 2:
        raise MediaError("Unerwartete Plattform")
    import sys
    if sys.byteorder == "big":
        pcm.byteswap()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RING_RATE)
        w.writeframes(pcm.tobytes())
    return buf.getvalue()


APP_RATE = 22050
APP_SEKUNDEN = 28       # iOS spielt eigene Töne nur bis 30 s


def app_klingelton(data: bytes, filename: str = "", start: float = 0.0) -> bytes:
    """Beliebige Audio-/Videodatei -> WAV (16 Bit, mono, höchstens 30 s) für die Softphones; sie spielen es in Schleife"""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise MediaError("ffmpeg fehlt auf dem Server.")
    with tempfile.TemporaryDirectory() as tmp:
        src = os.path.join(tmp, "in" + (re.sub(r"[^.A-Za-z0-9]", "", os.path.splitext(filename or "")[1])[:8] or ".bin"))
        with open(src, "wb") as f:
            f.write(data)
        cmd = [ffmpeg, "-v", "error", "-y", *(["-ss", f"{start:.2f}"] if start > 0 else []), *NUR_TON, "-i", src, "-vn", "-t", str(APP_SEKUNDEN),
               "-ac", "1", "-ar", str(APP_RATE), "-f", "s16le", "-"]
        try:
            res = subprocess.run(cmd, capture_output=True, timeout=60)
        except subprocess.TimeoutExpired:
            raise MediaError("Umrechnen hat zu lange gedauert.") from None
    if res.returncode != 0 or not res.stdout:
        raise MediaError("Die Datei enthält keine lesbare Tonspur.")
    pcm = res.stdout[: len(res.stdout) // 2 * 2]
    if len(pcm) < 6 * APP_RATE * 2:             # kurze Töne nicht ohne Pause aneinanderreihen
        pcm += bytes(2 * APP_RATE * 2)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(APP_RATE)
        w.writeframes(pcm)
    return buf.getvalue()


# Hochladen dürfen auch Benutzer: nur echte Tondateien, keine Wiedergabelisten (die könnten Dateien des Servers einlesen)
NUR_TON = ["-protocol_whitelist", "file", "-format_whitelist",
           "wav,w64,mp3,aac,flac,ogg,aiff,asf,caf,amr,mov,mp4,m4a,3gp,3g2,mj2,matroska,webm"]


def convert_ringtone(data: bytes, filename: str = "", start: float = 0.0) -> bytes:
    """Beliebige Audio-/Videodatei -> Cisco-Klingelton (8 kHz mu-law, max. 16080 Byte)."""
    import array
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise MediaError("ffmpeg fehlt auf dem Server.")
    suffix = os.path.splitext(filename or "")[1][:8] or ".bin"
    with tempfile.TemporaryDirectory() as tmp:
        src = os.path.join(tmp, "in" + suffix)
        with open(src, "wb") as f:
            f.write(data)
        cmd = [ffmpeg, "-v", "error", "-y"]
        if start > 0:
            cmd += ["-ss", f"{start:.2f}"]
        cmd += [*NUR_TON, "-i", src, "-vn", "-ac", "1", "-ar", str(RING_RATE), "-f", "s16le", "-"]
        try:
            res = subprocess.run(cmd, capture_output=True, timeout=60)
        except subprocess.TimeoutExpired:
            raise MediaError("Umrechnen hat zu lange gedauert.")
    if res.returncode != 0 or not res.stdout:
        msg = res.stderr.decode(errors="replace").strip().splitlines()[-1:] or ["unbekannter Fehler"]
        raise MediaError(f"Die Datei enthaelt keine lesbare Tonspur ({msg[0]}).")
    pcm = array.array("h")
    pcm.frombytes(res.stdout[: len(res.stdout) // 2 * 2])
    if __import__("sys").byteorder == "big":
        pcm.byteswap()
    # Stille am Anfang abschneiden
    threshold = 300
    first = next((i for i, s in enumerate(pcm) if abs(s) > threshold), None)
    if first is None:
        raise MediaError("Die Tonspur ist stumm.")
    pcm = pcm[max(first - 40, 0):]
    pcm = pcm[:RING_MAX]
    n = max(RING_STEP, -(-len(pcm) // RING_STEP) * RING_STEP)
    pcm.extend([0] * (n - len(pcm)))
    # Lautstaerke anheben (Spitze etwa -1 dB) und weich ein-/ausblenden
    peak = max(abs(s) for s in pcm) or 1
    gain = min(29000 / peak, 8.0)
    fade_in, fade_out = 40, 240
    out = bytearray(n)
    for i, s in enumerate(pcm):
        f = 1.0
        if i < fade_in:
            f = i / fade_in
        elif i >= n - fade_out:
            f = (n - i) / fade_out
        out[i] = _ulaw_encode(int(max(-32768, min(32767, s * gain * f))))
    return bytes(out)


# --------------------------------------------------------------------------
# Listen lesen und schreiben
# --------------------------------------------------------------------------

def parse_wall_list(xml: str) -> list[dict]:
    items = []
    for m in re.finditer(r"<ImageItem\b([^>]*)/?>", xml or "", re.I):
        attrs = dict(re.findall(r'(\w+)\s*=\s*"([^"]*)"', m.group(1)))
        image, url = attrs.get("Image", ""), attrs.get("URL", "")
        if not url:
            continue
        items.append({"image": image, "url": url,
                      "file": posixpath.basename(url.split(":", 1)[-1]),
                      "thumb": posixpath.basename(image.split(":", 1)[-1])})
    return items


def build_wall_list(items: list[dict]) -> str:
    lines = ["<CiscoIPPhoneImageList>"]
    for it in items:
        lines.append(f"<ImageItem Image={quoteattr(it['image'])} URL={quoteattr(it['url'])}/>")
    lines.append("</CiscoIPPhoneImageList>")
    return "\r\n".join(lines) + "\r\n"


def parse_ring_list(xml: str) -> list[dict]:
    items = []
    for m in re.finditer(r"<Ring>(.*?)</Ring>", xml or "", re.S | re.I):
        name = re.search(r"<DisplayName>(.*?)</DisplayName>", m.group(1), re.S | re.I)
        file = re.search(r"<FileName>(.*?)</FileName>", m.group(1), re.S | re.I)
        if file:
            items.append({"display": (name.group(1).strip() if name else file.group(1).strip()),
                          "file": file.group(1).strip()})
    return items


def build_ring_list(items: list[dict]) -> str:
    lines = ["<CiscoIPPhoneRingList>"]
    for it in items:
        lines += ["<Ring>", f"<DisplayName>{escape(it['display'])}</DisplayName>",
                  f"<FileName>{escape(it['file'])}</FileName>", "</Ring>"]
    lines.append("</CiscoIPPhoneRingList>")
    return "\r\n".join(lines) + "\r\n"
