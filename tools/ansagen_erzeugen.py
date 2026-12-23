#!/usr/bin/env python3
"""Feste Voicemail-Ansagen (asterisk/ansagen/texte.json, englisch texte_en.json) mit einer Gemini-Stimme erzeugen.

Läuft in einem telrise-Container mit eingetragenem Gemini-Schlüssel (braucht menue.py und ffmpeg):
  ansagen_erzeugen.py <Stimme> <texte.json> <Zielordner> [Name …]
Heißt die Textdatei texte_en.json, liest die Stimme englisch. Ergebnis: <Zielordner>/<de|en>_<stimme>/<Name>.g722
(16 kHz), Stille am Rand entfernt, gleiche Lautstärke. Die Dateien gehören nach asterisk/ansagen/. Vorhandene bleiben; für eine neue Stimme zusätzlich menue.GEMINI_STIMMEN und vm_ansagen.FERTIG ergänzen.
"""
import array
import json
import math
import os
import subprocess
import sys
from pathlib import Path

import db
import geheim
import ki_einstellung
import menue

RATE = 16000
N = RATE // 100                 # 10 ms


def pcm(wav: bytes) -> array.array:
    return array.array("h", subprocess.run(["ffmpeg", "-v", "error", "-i", "-", "-f", "s16le", "-ac", "1", "-ar", str(RATE), "-"],
                                           input=wav, capture_output=True, check=True, timeout=60).stdout)


def pegel(a) -> list[float]:
    return [math.sqrt(sum(x * x for x in a[i:i + N]) / N) for i in range(0, len(a) - N, N)]


def teilen(a, anzahl: int) -> list:
    """An den längsten Pausen schneiden; sie müssen deutlich länger sein als alle übrigen"""
    if anzahl == 1:
        return [a]
    p = pegel(a)
    laut = [i for i, x in enumerate(p) if x > 0.03 * max(p)]
    pausen = sorted(((b - v, v, b) for v, b in zip(laut, laut[1:]) if b - v > 12), reverse=True)
    if len(pausen) < anzahl - 1 or pausen[anzahl - 2][0] < 30:
        raise ValueError(f"nur {len(pausen) + 1} statt {anzahl} Teile")
    if len(pausen) >= anzahl and pausen[anzahl - 1][0] > 0.75 * pausen[anzahl - 2][0]:
        raise ValueError("Pausen nicht eindeutig")
    grenzen = [0, *sorted((v + b) // 2 * N for _, v, b in pausen[:anzahl - 1]), len(a)]
    return [a[x:y] for x, y in zip(grenzen, grenzen[1:])]


def g722(a, kurz: bool) -> bytes:
    p = pegel(a)
    laut = [i for i, x in enumerate(p) if x > 0.03 * max(p)]
    if not laut or max(p) < 200:
        raise ValueError("kein Ton")
    vor, nach = (3, 6) if kurz else (5, 20)
    a = a[max(0, laut[0] - vor) * N:(laut[-1] + 1 + nach) * N]
    sprache = [x for x in p if x > 0.1 * max(p)]
    rms = math.sqrt(sum(x * x for x in sprache) / len(sprache))
    f = min(3300 / rms, 28000 / max(abs(x) for x in a))      # etwa -20 dBFS
    a = array.array("h", (int(x * f) for x in a))
    return subprocess.run(["ffmpeg", "-v", "error", "-f", "s16le", "-ar", str(RATE), "-ac", "1", "-i", "-", "-c:a", "g722",
                           "-f", "g722", "-"], input=a.tobytes(), capture_output=True, check=True, timeout=60).stdout


def main() -> int:
    stimme, texte, ziel, nur = sys.argv[1], json.loads(Path(sys.argv[2]).read_text()), Path(sys.argv[3]), sys.argv[4:]
    cfg = Path(os.environ.get("VM_CONFIG_DIR", "").strip() or "/data/asterisk")
    ki = ki_einstellung.KiEinstellung(db.open_db(cfg), geheim.Geheim(cfg / "anlage.key"), cfg / "sounds")
    schluessel = ki.schluessel("gemini")
    sprache = menue.Sprache(cfg / "tts-voices", lambda: schluessel)
    en = Path(sys.argv[2]).stem.endswith("_en")
    stil = menue.GEMINI_STIL_EN if en else menue.GEMINI_STIL
    ordner = ziel / f"{'en' if en else 'de'}_{stimme.lower()}"

    def art(text):          # 0 Wort, 1 ein Satz, 2 mehrere Sätze
        return 0 if len(text.split()) < 4 and text[-1] not in ".?!" else 1 if sum(text.count(z) for z in ".?!") <= 1 else 2

    offen = {k: t for k, t in texte.items() if (k in nur if nur else not (ordner / f"{k}.g722").exists())}
    # Mehrere Ansagen je Anfrage: Google begrenzt die Anfragen je Minute, und ein Zug klingt gleichmäßiger
    stapel = [[k for k, t in offen.items() if art(t) == a] for a in (0, 1, 2)]
    gruppen = [x[i:i + n] for x, n in zip(stapel, (10, 5, 1)) for i in range(0, len(x), n)]
    fehler = 0
    while gruppen:
        g = gruppen.pop(0)
        saetze = [t if (t := texte[k])[-1] in ".?!" else t + "." for k in g]
        try:
            teile = teilen(pcm(sprache.vorlesen(" <long pause> ".join(saetze), menue.GEMINI + stimme, 1.0, geduld=True, stil=stil)), len(g))
            for k, a in zip(g, teile):
                datei = ordner / f"{k}.g722"
                datei.parent.mkdir(parents=True, exist_ok=True)
                datei.write_bytes(g722(a, art(texte[k]) == 0))
        except menue.MenueFehler as e:          # Grenze von Google, Schlüssel: kleinere Anfragen helfen nicht
            print(f"{e} Es fehlen noch {len(g) + sum(map(len, gruppen))} Ansagen, später noch einmal starten.", file=sys.stderr)
            return 1
        except Exception as e:  # noqa: BLE001
            print(f"{', '.join(g)}: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
            if len(g) > 1:                      # kleiner noch einmal
                gruppen += [g[:len(g) // 2], g[len(g) // 2:]]
            else:
                fehler += 1
    return int(bool(fehler))


if __name__ == "__main__":
    sys.exit(main())
