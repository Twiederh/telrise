#!/usr/bin/env python3
"""Texte der Android-App: zeigt, was in softphone/android/app/src/main/assets/sprachen/<kürzel>.json fehlt.

  android.py                         fehlende Texte je Sprache als {"deutsch": ""}, dazu Texte ohne L("…")/N("…")
  android.py en --eintragen neu.json Übersetzungen prüfen und eintragen; andere Kürzel = weitere Sprache
                                     (dann auch in res/xml/sprachen.xml)

Zusätzliche Einträge (Meldungen des Servers) dürfen in der Datei stehen und werden nicht gemeldet.
"""
import json
import re
import sys
from pathlib import Path

APP = Path(__file__).resolve().parents[2] / "softphone/android/app/src/main"
SPRACHEN = APP / "assets/sprachen"
TEXT = re.compile(r'\b[LN]\(\s*"((?:[^"\\]|\\.)*)"')
# angezeigte Literale ohne Übersetzung: Text("…"), Titel und Beschriftung mit Wörtern
OHNE = re.compile(r'(?:\bText|setContentTitle|setContentText|Schalter)\(\s*"((?:[^"\\]|\\.)*)"')
EGAL = re.compile(r"Telrise Softphone|name@domain|Build .*|https://.*")
PLATZ = re.compile(r"\{\d\}")


def lesen(p):
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def eintragen(sprache, neu):
    p = SPRACHEN / f"{sprache}.json"
    alle = lesen(p)
    for de, text in neu.items():
        if not text:
            continue
        if sorted(PLATZ.findall(de)) != sorted(PLATZ.findall(text)):
            sys.exit(f"Platzhalter passen nicht: {de!r} -> {text!r}")
        alle[de] = text
    p.write_text(json.dumps(dict(sorted(alle.items())), ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def main(arg):
    if "--eintragen" in arg:
        eintragen(arg[0], json.loads(Path(arg[arg.index("--eintragen") + 1]).read_text(encoding="utf-8")))
        return
    da, schlecht = set(), False
    for p in sorted(APP.parent.rglob("*.kt")):      # auch src/auto (Android Auto)
        q = p.read_text(encoding="utf-8")
        da |= set(TEXT.findall(q))
        for t in OHNE.findall(q):
            if re.search(r"[A-Za-zÄÖÜäöü]{3}", re.sub(r"\$\{.*\}|\$\w+", "", t)) and not EGAL.fullmatch(t):
                print(f"ohne L(…): {p.name}: {t}")
                schlecht = True
    for p in sorted(SPRACHEN.glob("*.json")):
        fehlt = sorted(da - set(lesen(p)))
        print(f"{p.stem}: {len(da)} Texte, {len(fehlt)} fehlen", file=sys.stderr)
        if fehlt:
            print(json.dumps({t: "" for t in fehlt}, ensure_ascii=False, indent=1))
            schlecht = True
    sys.exit(schlecht)


main(sys.argv[1:])
