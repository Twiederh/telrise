"""Stimme der Voicemail: Text, Dokument, Begrüßungen mit nachgebautem Vorleser"""
import json
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import vm_ansagen
import waehlplan


def check(c, m):
    print("✓" if c else "✗", m)
    assert c, m


class DB(dict):
    def put(self, k, v): self[k] = v


with tempfile.TemporaryDirectory() as tmp:
    d = waehlplan.Daten([], [{"nummer": "21", "name": "Anna"}, {"nummer": "22", "name": "Ben"}], [{"nummer": "30", "name": "Werkstatt"}], [], [],
                        [{"nummer": n, "eingeschaltet": 1} for n in ("21", "30")])
    gelesen, key = [], ["k"]

    def vorlesen(text, voice, speed, geduld=False):
        gelesen.append((voice, text))
        return b"RIFF"
    an = SimpleNamespace(db=DB(), sounds=Path(tmp) / "sounds", spool=Path(tmp), daten=lambda: d,
                         sprache=SimpleNamespace(vorlesen=vorlesen, _gemini=lambda: key[0]))
    vm_ansagen.fuer_telefon = lambda w: w
    a = vm_ansagen.Ansagen(an)
    a.schreiben({"stimme": "sulafat", "texte": {"21": "Hallo bei Anna.", "22": "ohne Postfach", "30": ""}})
    a.abgleichen()
    check([v for v, _ in gelesen] == ["gemini-Sulafat"] * 2 and gelesen[0][1] == "Hallo bei Anna." and "Sie haben Werkstatt erreicht" in gelesen[1][1], "Begrüßungen vorgelesen")
    check(a.datei("21").exists() and all(p["fertig"] for p in a.lesen()["postfaecher"]), "Dateien da, fertig")
    a.abgleichen()
    check(len(gelesen) == 2, "unverändert: nichts neu")
    d.gruppen[0]["name"] = "Lager"
    key[0] = None
    a.abgleichen()
    check(not a.datei("30").exists() and a.datei("21").exists(), "neuer Name ohne Schlüssel: alte Begrüßung weg, allgemeine gilt")
    a.schreiben({"stimme": "", "texte": {}})
    a.abgleichen()
    check(not a.datei("21").exists() and vm_ansagen.stimme(an.db) == "", "wie bisher: keine Begrüßungen")
    for falsch in ({"stimme": "../x", "texte": {}}, {"stimme": "sulafat"}, {"stimme": "sulafat", "texte": {"21": "x" * 501}}):
        try:
            a.schreiben(falsch)
            check(False, "abgelehnt")
        except vm_ansagen.AnsagenFehler:
            pass
texte = json.loads((vm_ansagen.BASE / "asterisk/ansagen/texte.json").read_text())
for s in vm_ansagen.STIMMEN:
    fehlt = [k for k in texte if not (vm_ansagen.BASE / f"asterisk/ansagen/de_{s}/{k}.g722").exists()]
    check(not fehlt and (vm_ansagen.BASE / f"static/hoerproben/{s}.mp3").exists(), f"Stimme {s} vollständig {fehlt}")
print("ok")
