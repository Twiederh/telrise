#!/usr/bin/env python3
"""Sammelt alle Texte der Weboberfläche und vergleicht sie mit den Wörterbüchern in static/sprachen/ (README.md).

  python3 tools/sprachen/auslesen.py                 Stand je Sprache, was fehlt und was es nicht mehr gibt
  python3 tools/sprachen/auslesen.py fr              fehlende Texte als JSON {text: ""} nach stdout
  python3 tools/sprachen/auslesen.py fr --eintragen datei.json
                                                     Übersetzungen prüfen und in fr.json übernehmen (null = kein Text der Oberfläche)
Braucht Node (für JavaScript), sonst nichts.
"""
import ast
import json
import re
import subprocess
import sys
from pathlib import Path

HIER = Path(__file__).resolve().parent
WURZEL = HIER.parent.parent
STATIC, ORDNER = WURZEL / "static", WURZEL / "static" / "sprachen"
PLUGINS = WURZEL / "plugins"                 # nur die mitgelieferten, eigene bringen ihre Wörterbücher mit
AUSNAHMEN = HIER / "ausnahmen.json"         # Fundstücke, die kein Text sind (Kennungen, Attribute); gilt für alle Sprachen
# Dienste und Werkzeuge ohne eigene Oberfläche
OHNE_PY = {"mcp_web.py", "cisco_dienst.py", "sprache_dienst.py", "ki_agent.py", "ki_bruecke.py", "waehlplan.py", "ari.py", "ami.py",
           "telefondienst.py", "vvm.py", "cisco_dialog.py", "cisco_blf.py", "halten.py", "lampe.py", "ki_empfang.py", "ki_regeln.py", "sip_trace.py",
           "praesenz_ami.py", "sprachen.py"}
OHNE_RUF = {"print", "log", "debug", "info", "warning", "warn_log", "exception", "protokoll", "_log", "execute", "executemany", "executescript",
            "compile", "match", "search", "fullmatch", "sub", "findall", "finditer", "split", "startswith", "endswith", "replace", "strip",
            "get", "getenv", "pop", "setdefault", "add_argument", "ArgumentParser", "encode", "strftime", "command", "add_url_rule", "before_request", "route",
            "post", "put", "delete", "after_request", "open", "Path", "join_path", "run", "Popen", "add_header", "index", "count", "find"}
SPRACH_RUF = {"AT", "am_telefon"}                              # Text mit {0} im Quelltext, auch in den Dateien ohne eigene Oberfläche
RAUSCHEN = re.compile(r'^[/#.]\w|^https?://|="|^\s*[\w-]+:\s*[\w#(-]+;?$|var\(--|^\d+px|\{\s*[a-z-]+:|;\s*[a-z-]+:\S|^[a-z]+/[a-z0-9.+-]+$|^type=|^required |'
                      r'^\{0\}(px|%)$|^data-|^[a-z0-9_.-]+(/[a-z0-9_.{}-]+)+$')


def js_texte() -> dict:
    dateien = [str(p) for p in sorted([*STATIC.glob("*.js"), *STATIC.glob("*.html"), *PLUGINS.glob("*/static/*.js")]) if p.name != "i18n.js"]
    aus = subprocess.run(["node", "--expose-internals", str(HIER / "js_texte.js"), *dateien], check=True, capture_output=True, text=True)
    if aus.stderr.strip():
        sys.stderr.write(aus.stderr)
    return json.loads(aus.stdout)


def _py_text(n, nr):
    if isinstance(n, ast.Constant) and isinstance(n.value, str):
        return n.value.replace("{", "(").replace("}", ")") if re.search(r"\{\d+\}", n.value) else n.value
    if isinstance(n, ast.JoinedStr):
        return "".join(_py_text(v, nr) if isinstance(v, ast.Constant) else _platz(nr) for v in n.values)
    if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Add):
        return _py_text(n.left, nr) + _py_text(n.right, nr)
    return _platz(nr)


def _platz(nr):
    nr.append(1)
    return "{%d}" % (len(nr) - 1)


def _ist_text(n):
    return (isinstance(n, ast.Constant) and isinstance(n.value, str)) or isinstance(n, ast.JoinedStr) or (
        isinstance(n, ast.BinOp) and isinstance(n.op, ast.Add) and (_ist_text(n.left) or _ist_text(n.right)))


def py_texte() -> dict:
    """Meldungen des Servers: deutsche Sätze und Bezeichnungen, ohne Protokoll, Docstrings und Schlüssel"""
    funde: dict = {}

    def geh(n, name):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Module)):
            koerper = n.body
            if koerper and isinstance(koerper[0], ast.Expr) and isinstance(koerper[0].value, ast.Constant):
                koerper = koerper[1:]
            for k in koerper:
                geh(k, name)
            return
        if _ist_text(n):
            for roh in _py_text(n, []).split("\n"):
                t = re.sub(r"\s+", " ", roh).strip()
                nrn = list(dict.fromkeys(re.findall(r"\{(\d+)\}", t)))
                t = re.sub(r"\{(\d+)\}", lambda m: "{%d}" % nrn.index(m[1]), t)
                nackt = re.sub(r"\{\d+\}", " ", t)
                deutsch = re.search(r"[äöüßÄÖÜ„“–]", nackt) or re.match(r"[A-ZÄÖÜ][a-zäöüß]+", nackt.strip()) or \
                    (" " in nackt.strip() and re.search(r"\b(ist|sind|wird|nicht|kein\w*|der|die|das|und|oder|für|mit|von|im|zu|noch|nur|schon|an|aus|je|frei|ohne|auf|nach|seit|vor|bis|mehr|wieder|alle|"
                              r"nichts|gerade|gibt|werden|läuft|weg)\b", nackt)) or \
                    re.fullmatch(r"[\d{} ]*[A-Z][a-zäöüß]{3,}[\w {}.,:()-]*", t)
                if deutsch and re.search(r"[^\W\d_]{2}", nackt) and not re.search(r"^\s*[\[;<>&|]|=>|same =>|\\\\|</|%\(|^\w+\(.*\)$|^[A-Z][\w-]+: ?\{0\}$|^\[", t):
                    funde.setdefault(t, []).append(f"{name}:{n.lineno}")
            for k in ast.walk(n):
                if isinstance(k, ast.FormattedValue):
                    geh(k.value, name)
            return
        if isinstance(n, ast.Constant) and isinstance(n.value, bytes) and len(n.value) < 300:
            return geh(ast.copy_location(ast.Constant(n.value.decode("utf-8", "replace")), n), name)
        if isinstance(n, ast.Call):
            ruf = n.func.attr if isinstance(n.func, ast.Attribute) else getattr(n.func, "id", "")
            geh(n.func, name)
            if ruf in SPRACH_RUF or (ruf == "text" and getattr(getattr(n.func, "value", None), "id", "") == "sprachen"):
                for a in n.args:
                    if isinstance(a, ast.Constant) and isinstance(a.value, str) and re.search(r"[^\W\d_]{2}", a.value) and len(a.value) > 2:
                        funde.setdefault(a.value, []).append(f"{name}:{n.lineno}")
                    elif not isinstance(a, ast.Constant):
                        geh(a, name)
                return
            for a in [*n.args, *(k.value for k in n.keywords)]:
                if not (ruf in OHNE_RUF and _ist_text(a)):
                    geh(a, name)
            return
        if isinstance(n, ast.Compare):
            for k in [n.left, *n.comparators]:
                if not _ist_text(k):
                    geh(k, name)
            return
        if isinstance(n, ast.Dict):
            for k in n.values:
                if k is not None:
                    geh(k, name)
            return
        if isinstance(n, ast.Subscript):
            geh(n.value, name)
            return
        for k in ast.iter_child_nodes(n):
            geh(k, name)

    for p in sorted([*WURZEL.glob("*.py"), *PLUGINS.glob("*/*.py")]):
        baum = ast.parse(p.read_text(encoding="utf-8"))
        if p.name not in OHNE_PY:
            geh(baum, p.name)
            continue
        for n in ast.walk(baum):        # nur die Texte fürs Display
            if isinstance(n, ast.Call) and (getattr(n.func, "id", getattr(n.func, "attr", "")) in SPRACH_RUF or ast.unparse(n.func) == "sprachen.text"):
                geh(n, p.name)
    return funde


def alle() -> dict:
    d = {k: v for k, v in js_texte().items() if not RAUSCHEN.search(k)}
    for k, v in py_texte().items():
        d.setdefault(k, []).extend(v)
    for p in PLUGINS.glob("*/plugin.json"):
        m = json.loads(p.read_text(encoding="utf-8"))
        for k in {m["name"], m.get("tab"), m.get("beschreibung")} - {None, ""}:
            d.setdefault(k, []).append(f"{p.parent.name}/plugin.json")
    return d


def lesen(p: Path) -> dict:
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def fehler(de: str, neu: str) -> str:
    """Platzhalter und Auszeichnungen müssen zueinander passen"""
    a, b = set(re.findall(r"\{(\d+)", de)), set(re.findall(r"\{(\d+)(?::[^}]*)?\}", neu))
    if not b <= a:
        return "Platzhalter gibt es im Original nicht"
    if a - b:
        return "Platzhalter fehlt: " + ", ".join(sorted(a - b))
    tags = lambda s: sorted(re.findall(r"</?(?:b|strong|i|em|code|a|small|kbd|u)>", s))
    return "" if tags(de) == tags(neu) else "Auszeichnungen verschieden"


def eintragen(kuerzel: str, datei: str) -> int:
    neu, ziel = json.loads(Path(datei).read_text(encoding="utf-8")), ORDNER / f"{kuerzel}.json"
    buch, aus, schlecht = lesen(ziel), set(lesen(AUSNAHMEN) or []), 0
    for de, t in neu.items():
        if t is None:
            aus.add(de)
        elif de.startswith("@") or not (f := fehler(de, t)):
            buch[de] = t
        else:
            schlecht += 1
            print(f"{f}\n  {de}\n  {t}")
    speichern(ziel, buch)
    AUSNAHMEN.write_text(json.dumps(sorted(aus), ensure_ascii=False, indent=0) + "\n", encoding="utf-8")
    print(f"{len(neu) - schlecht} übernommen, {schlecht} abgelehnt")
    return 1 if schlecht else 0


def speichern(ziel: Path, buch: dict):
    kopf = {k: buch[k] for k in ("@name", "@locale") if k in buch}
    rest = {k: buch[k] for k in sorted(buch) if not k.startswith("@")}
    ziel.write_text(json.dumps({**kopf, **rest}, ensure_ascii=False, indent=0) + "\n", encoding="utf-8")


def main() -> int:
    arg = sys.argv[1:]
    if len(arg) == 3 and arg[1] == "--eintragen":
        return eintragen(arg[0], arg[2])
    texte, aus = alle(), set(lesen(AUSNAHMEN) or [])
    texte = {k: v for k, v in texte.items() if k not in aus}
    if arg:
        buch = lesen(ORDNER / f"{arg[0]}.json")
        print(json.dumps({k: "" for k in texte if k not in buch}, ensure_ascii=False, indent=0))
        return 0
    print(f"{len(texte)} Texte")
    for p in sorted(ORDNER.glob("*.json")):
        buch = lesen(p)
        fehlt = [k for k in texte if k not in buch]
        alt = [k for k in buch if k not in texte and not k.startswith("@")]
        print(f"{p.stem}: {len(fehlt)} fehlen, {len(alt)} nicht mehr benutzt")
        for k in fehlt[:40]:
            print(f"  fehlt: {k[:140]}   ({texte[k][0]})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
