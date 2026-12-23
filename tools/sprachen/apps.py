#!/usr/bin/env python3
"""Texte der iPhone- und Mac-App: zeigt, was in softphone/Shared/Localizable.xcstrings fehlt oder nicht passt.

  apps.py [Ordner]                fehlende Texte als {"deutsch": ""}; liest, was der Compiler beim letzten Bauen gefunden hat
                                  (Ordner = DerivedData, Standard softphone/build/DerivedData)
  apps.py en --eintragen neu.json Übersetzungen prüfen und eintragen; andere Kürzel = weitere Sprache
"""
import json
import re
import sys
from pathlib import Path

WURZEL = Path(__file__).resolve().parents[2] / "softphone"
KATALOG = WURZEL / "Shared/Localizable.xcstrings"
PLATZ = re.compile(r"%(?:\d+\$)?(?:lld|@|lf)")
EGAL = re.compile(r"[^A-Za-zÄÖÜäöüß]*|https://…|name@domain")       # nichts zu übersetzen


def lesen():
    return json.loads(KATALOG.read_text(encoding="utf-8"))


def gefunden(ordner):
    texte = set()
    for p in Path(ordner).rglob("*.stringsdata"):
        tabellen = json.loads(p.read_text(encoding="utf-8")).get("tables", {})
        texte |= {e["key"] for e in tabellen.get("Localizable", [])}
    return {t for t in texte if not EGAL.fullmatch(PLATZ.sub("", t))}


def eintragen(sprache, neu):
    k = lesen()
    for de, text in neu.items():
        if not text:
            continue
        if sorted(PLATZ.findall(de)) != sorted(PLATZ.findall(text)):
            sys.exit(f"Platzhalter passen nicht: {de!r} -> {text!r}")
        lok = k["strings"].setdefault(de, {}).setdefault("localizations", {})
        for kuerzel, wert in (("de", de), (sprache, text)):
            lok[kuerzel] = {"stringUnit": {"state": "translated", "value": wert}}
    k["strings"] = dict(sorted(k["strings"].items()))
    KATALOG.write_text(json.dumps(k, ensure_ascii=False, indent=2, separators=(",", " : ")) + "\n", encoding="utf-8")


def main(arg):
    if "--eintragen" in arg:
        i = arg.index("--eintragen")
        eintragen(arg[0], json.loads(Path(arg[i + 1]).read_text(encoding="utf-8")))
        return
    da = gefunden(arg[0] if arg else WURZEL / "build/DerivedData")
    if not da:
        sys.exit("Keine Texte gefunden: erst die Apps bauen.")
    fehlt = sorted(da - set(lesen()["strings"]))
    print(json.dumps({t: "" for t in fehlt}, ensure_ascii=False, indent=2))
    sys.exit(bool(fehlt))


main(sys.argv[1:])
