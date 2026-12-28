#!/usr/bin/env python3
"""Plugins und Sprachpakete anlegen, prüfen und packen (Anleitung: docs/plugins.md)

  python3 tools/plugins/paket.py neu <id> "<Name>" [Zielordner]                      Plugin aus der Vorlage
  python3 tools/plugins/paket.py sprache <kürzel> "<Name>" <Locale> [Zielordner]     Sprachpaket mit allen Texten, noch leer
                                                                    z. B. sprache fr "Français" fr-FR
  python3 tools/plugins/paket.py packen <Ordner>                    prüfen und als <id>-<version>.zip daneben legen
Braucht flask und werkzeug (requirements.txt), weil dieselbe Prüfung läuft wie beim Hochladen.
"""
import json
import re
import shutil
import sys
import zipfile
from pathlib import Path

WURZEL = Path(__file__).resolve().parent.parent.parent
VORLAGE = WURZEL / "beispiele" / "plugins" / "vorlage"


def _ziel(arg: list, nr: int, name: str) -> Path:
    z = Path(arg[nr] if len(arg) > nr else ".") / name
    if z.exists():
        sys.exit(f"{z} gibt es schon.")
    return z


def neu(arg: list) -> None:
    kennung, name = arg[0], arg[1]
    if not re.fullmatch(r"[a-z][a-z0-9-]{1,30}", kennung):
        sys.exit("id aus Kleinbuchstaben, Ziffern und Bindestrich, 2 bis 31 Zeichen.")
    ziel = _ziel(arg, 2, kennung)
    shutil.copytree(VORLAGE, ziel, ignore=shutil.ignore_patterns("__pycache__"))
    (ziel / "static" / "vorlage.js").rename(ziel / "static" / f"{kennung}.js")
    for p in ziel.rglob("*"):
        if p.is_file() and p.name != "plugin.json":
            t = p.read_text(encoding="utf-8")
            t = re.sub(r"(plugin-|plugin/|ipphone/)vorlage", rf"\g<1>{kennung}", t)
            p.write_text(t.replace("<h2>Vorlage</h2>", f"<h2>{name}</h2>").replace("Plugins „Vorlage“", f"Plugins „{name}“"), encoding="utf-8")
    m = json.loads((ziel / "plugin.json").read_text(encoding="utf-8"))
    m |= {"id": kennung, "name": name, "tab": name, "skripte": [f"{kennung}.js"]}
    (ziel / "plugin.json").write_text(json.dumps(m, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"{ziel} angelegt. Danach: paket.py packen {ziel}")


def sprache(arg: list) -> None:
    k, name, locale = arg[:3]
    if not re.fullmatch(r"[a-z]{2}", k):
        sys.exit("Kürzel mit zwei Buchstaben, zum Beispiel fr.")
    ziel = _ziel(arg, 3, f"sprache-{k}")
    ziel.mkdir(parents=True)
    m = {"id": f"sprache-{k}", "art": "sprache", "api": 1, "kuerzel": k, "name": name, "version": "1.0", "autor": "", "beschreibung": ""}
    (ziel / "plugin.json").write_text(json.dumps(m, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for datei, quelle in (("oberflaeche", "static/sprachen"), ("protokolle", "static/protokolle"),
                          ("asterisk", "asterisk/sprachen"), ("recorder", "recorder/sprachen")):
        en = json.loads((WURZEL / quelle / "en.json").read_text(encoding="utf-8"))
        d = {"@name": name, "@locale": locale} if datei == "oberflaeche" else {}
        d |= {de: "" for de in en if not de.startswith("@")}
        (ziel / f"{datei}.json").write_text(json.dumps(d, ensure_ascii=False, indent=0) + "\n", encoding="utf-8")
    print(f"{ziel} angelegt. Leere Texte bleiben in der Anzeige deutsch.")


def packen(arg: list) -> None:
    sys.path.insert(0, str(WURZEL))
    sys.dont_write_bytecode = True
    import plugins
    ordner = Path(arg[0]).resolve()
    try:
        m = plugins.lesen(ordner)
        datei = ordner.parent / f"{m['id']}-{re.sub(r'[^0-9A-Za-z.]', '_', m['version'])}.zip"
        with zipfile.ZipFile(datei, "w", zipfile.ZIP_DEFLATED) as z:
            for p in sorted(ordner.rglob("*")):
                if p.is_file() and "__pycache__" not in p.parts and not p.name.startswith("."):
                    z.write(p, f"{m['id']}/{p.relative_to(ordner).as_posix()}")
        import tempfile
        with tempfile.TemporaryDirectory() as t:        # nimmt telrise das Paket so an?
            plugins.auspacken(datei.read_bytes(), Path(t))
            plugins.lesen(Path(t))
    except plugins.PluginFehler as e:
        sys.exit(str(e))
    print(f"{datei}" + (f": {m['texte']} Texte übersetzt" if m["art"] == "sprache" else ""))
    if m.get("ansagen"):
        da = {p.relative_to(ordner / "ansagen").with_suffix("").as_posix() for p in (ordner / "ansagen").rglob("*") if p.is_file()}
        fehlt = sorted(set(json.loads((WURZEL / "asterisk" / "ansagen" / "texte_en.json").read_text(encoding="utf-8"))) - da)
        print(f"{len(da)} Ansagen" + (f", es fehlen (Asterisk nimmt dann die englischen): {', '.join(fehlt)}" if fehlt else ""))


if __name__ == "__main__":
    befehle = {"neu": (neu, 2), "sprache": (sprache, 3), "packen": (packen, 1)}
    f, n = befehle.get(sys.argv[1] if len(sys.argv) > 1 else "", (None, 0))
    if f is None or len(sys.argv) - 2 < n:
        sys.exit(__doc__)
    f(sys.argv[2:])
