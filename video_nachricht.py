"""
video_nachricht.py - Video-Voicemail (Betrieb ohne CME): MP4 aus der Aufnahme von app_voicemail

Kommt ein Anruf mit Bild ins Postfach (Adresse von draußen oder eine App), schreibt Asterisk mit format_h264 neben
msgNNNN.wav eine msgNNNN.h264. Verschieben, Umnummerieren und Löschen erledigt Asterisk für beide Dateien zusammen. Die
Datei ist kein H.264-Strom, sondern die Folge der RTP-Nutzlasten: 4 Byte Abstand zum vorigen Paket (90 kHz), 2 Byte Länge
(oberstes Bit = Marker), Nutzlast nach RFC 6184. Daraus wird FLV (trägt die Zeitstempel) und mit ffmpeg MP4 samt Ton.

Das MP4 entsteht beim ersten Ansehen und liegt nur in einem temporären Ordner, nie im Spool: Asterisk nummeriert die
Dateien dort um und kennt .mp4 nicht.
"""

from __future__ import annotations

import functools
import os
import re
import struct
import subprocess
import tempfile
import threading
import time
from pathlib import Path

AUFHEBEN = 24 * 3600                      # MP4 im temporären Ordner
SPRUNG = 60 * 90000                       # größerer Abstand = neuer Strom (SSRC gewechselt), kein echter
_lock = threading.Lock()


class VideoFehler(RuntimeError):
    pass


def _pakete(f):
    while len(kopf := f.read(6)) == 6:
        abstand, laenge = struct.unpack(">IH", kopf)
        daten = f.read(laenge & 0x7FFF)
        if len(daten) < (laenge & 0x7FFF):
            return
        yield abstand, bool(laenge & 0x8000), daten


def _nals(f):
    """(Zeit in ms, NAL) je Einheit. Verstümmelte Fragmente (Paket fehlt) fallen weg."""
    zeit, erstes, fu = 0, True, None
    for abstand, _, d in _pakete(f):
        if not erstes:
            zeit += abstand if abstand <= SPRUNG else 3600
        erstes = False
        if len(d) < 2:
            continue
        art, ms = d[0] & 0x1F, zeit // 90
        if art == 28:                                     # FU-A
            if d[1] & 0x80:
                fu = bytearray([d[0] & 0xE0 | d[1] & 0x1F])
            if fu is not None:
                fu += d[2:]
                if d[1] & 0x40:
                    yield ms, bytes(fu)
                    fu = None
            continue
        fu = None
        if art == 24:                                     # STAP-A
            p = 1
            while p + 2 <= len(d):
                n = int.from_bytes(d[p:p + 2], "big")
                if n and p + 2 + n <= len(d):
                    yield ms, d[p + 2:p + 2 + n]
                p += 2 + n
        elif 1 <= art <= 23:
            yield ms, d


@functools.lru_cache(maxsize=2000)
def _brauchbar(pfad: str, mtime: int, groesse: int) -> bool:
    arten = set()
    with open(pfad, "rb") as f:
        for _, n in _nals(f):
            arten.add(n[0] & 0x1F)
            if {5, 7, 8} <= arten:
                return True
    return False


def hat_bild(wav: Path) -> bool:
    """Gibt es zur Nachricht ein Video mit mindestens einem Schlüsselbild?"""
    p = wav.with_suffix(".h264")
    try:
        s = p.stat()
        return _brauchbar(str(p), s.st_mtime_ns, s.st_size)
    except OSError:
        return False


def _flv(quelle: Path, ziel: Path) -> bool:
    """Schreibt das Bild als FLV. Rückgabe: Die Bildgröße wechselt unterwegs (Telefon gedreht), also neu kodieren."""
    with quelle.open("rb") as f:
        sps = pps = b""
        for _, n in _nals(f):
            sps, pps = (n if n[0] & 0x1F == 7 and not sps else sps), (n if n[0] & 0x1F == 8 and not pps else pps)
            if sps and pps:
                break
    if len(sps) < 4 or not pps:
        raise VideoFehler("Das Video enthält kein vollständiges Bild.")
    wechsel, begonnen = False, False

    def tag(aus, ms: int, art: int, daten: bytes) -> None:
        k = struct.pack(">B", 9) + len(daten).to_bytes(3, "big") + (ms & 0xFFFFFF).to_bytes(3, "big") + bytes([ms >> 24 & 0xFF, 0, 0, 0])
        aus.write(k + bytes([(0x10 if art else 0x20) | 7]) + daten[1:] + struct.pack(">I", 11 + len(daten)))

    with quelle.open("rb") as f, ziel.open("wb") as aus:
        aus.write(b"FLV\x01\x01\x00\x00\x00\x09\x00\x00\x00\x00")
        avcc = (b"\x01" + sps[1:4] + b"\xff\xe1" + len(sps).to_bytes(2, "big") + sps + b"\x01" + len(pps).to_bytes(2, "big") + pps)
        tag(aus, 0, 1, b"\x00\x00\x00\x00\x00" + avcc)
        bild, jetzt, schluessel = b"", -1, False
        for ms, n in [*_nals(f), (1 << 31, b"\x00")]:
            if ms != jetzt:
                if bild and (begonnen or schluessel):     # alles vor dem ersten Schlüsselbild ist nicht zu entschlüsseln
                    if not begonnen and jetzt > 0:        # Bild kam erst später (Webex): bis dahin steht das erste, statt schwarz
                        tag(aus, 0, 1, b"\x00\x01\x00\x00\x00" + bild)
                    begonnen = True
                    tag(aus, jetzt, int(schluessel), b"\x00\x01\x00\x00\x00" + bild)
                bild, jetzt, schluessel = b"", ms, False
            art = n[0] & 0x1F
            if art in (7, 8):
                if n in (sps, pps):
                    continue
                wechsel = True
            elif art not in (1, 5):
                continue
            schluessel |= art == 5
            bild += len(n).to_bytes(4, "big") + n
    if not begonnen:
        raise VideoFehler("Das Video enthält kein vollständiges Bild.")
    return wechsel


def rtp_schreiben(annexb: bytes, ziel: Path, bilder: int) -> None:
    """Umgekehrt: H.264-Strom mit fester Bildrate in das Format von format_h264 (Video-Ansage, video_ansage.py).

    Asterisk 20.6 liest den Abstand anders, als es ihn schreibt: Es wartet (Abstand * 4 mod 2^32) / 45 ms und nimmt den Abstand
    zugleich als Vorhersage des RTP-Zeitstempels. Mit 90 kHz liefe das Bild achtmal zu langsam, mit dem kleineren Wert stimmten die
    Zeitstempel nicht. 2^30 dazu ändert die Wartezeit nicht, macht die Vorhersage aber unbrauchbar, dann gilt die Uhr."""
    nals = [n.rstrip(b"\x00") for n in re.split(rb"\x00\x00\x01", annexb)[1:]]
    nals = [n for n in nals if n and n[0] & 0x1F in (1, 5, 7, 8)]
    abstand = 0                                           # vor dem ersten Paket eines neuen Bildes
    with ziel.open("wb") as aus:
        for n in nals:
            ende = n[0] & 0x1F in (1, 5)                  # ein Slice je Bild
            if len(n) <= 1200:
                teile = [n]
            else:
                kopf, art, rest = bytes([n[0] & 0xE0 | 28]), n[0] & 0x1F, n[1:]
                stuecke = [rest[i:i + 1190] for i in range(0, len(rest), 1190)]
                teile = [kopf + bytes([(0x80 if i == 0 else 0) | (0x40 if i == len(stuecke) - 1 else 0) | art]) + s for i, s in enumerate(stuecke)]
            for i, t in enumerate(teile):
                aus.write(struct.pack(">IH", abstand, len(t) | (0x8000 if ende and i == len(teile) - 1 else 0)) + t)
                abstand = 0
            if ende:
                abstand = 11250 // bilder + (1 << 30)


def _ordner() -> Path:
    d = Path(tempfile.gettempdir()) / f"telrise-video-{os.getuid()}"
    d.mkdir(mode=0o700, exist_ok=True)
    if d.is_symlink() or d.stat().st_uid != os.getuid():
        raise VideoFehler("Temporärer Ordner gehört einem anderen Benutzer.")
    return d


def mp4(wav: Path, kennung: str) -> Path:
    """MP4 (H.264, AAC) der Nachricht; kennung = feste Kennung über alle Postfächer"""
    if not hat_bild(wav):
        raise VideoFehler("Zu dieser Nachricht gibt es kein Video.")
    with _lock:
        d = _ordner()
        for alt in d.iterdir():
            if time.time() - alt.stat().st_mtime > AUFHEBEN:
                alt.unlink(missing_ok=True)
        ziel = d / (re.sub(r"[^A-Za-z0-9-]", "_", kennung) + ".mp4")
        if ziel.exists():
            return ziel
        flv, neu = ziel.with_suffix(".flv"), ziel.with_suffix(".neu")
        try:
            wechsel = _flv(wav.with_suffix(".h264"), flv)
            bild = (["-vf", "scale=960:960:force_original_aspect_ratio=decrease,pad=960:960:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p",
                     "-c:v", "libx264", "-preset", "veryfast", "-crf", "24", "-threads", "2"] if wechsel else ["-c:v", "copy"])
            r = subprocess.run(["nice", "-n", "15", "ffmpeg", "-nostdin", "-v", "error", "-y", "-copyts", "-f", "flv", "-i", str(flv), "-f", "wav", "-i", str(wav),
                                "-map", "0:v:0", "-map", "1:a:0", *bild, "-fps_mode", "passthrough", "-c:a", "aac", "-ar", "16000", "-b:a", "48k",
                                "-shortest", "-movflags", "+faststart", "-f", "mp4", str(neu)],
                               capture_output=True, text=True, timeout=300)
            if r.returncode or not neu.exists():
                print(f"Video-Voicemail: ffmpeg scheitert ({r.stderr.strip()[-200:]})", flush=True)
                raise VideoFehler("Das Video lässt sich nicht umwandeln.")
            neu.replace(ziel)
        except subprocess.TimeoutExpired:
            raise VideoFehler("Das Umwandeln des Videos dauert zu lange.") from None
        finally:
            flv.unlink(missing_ok=True)
            neu.unlink(missing_ok=True)
        return ziel
