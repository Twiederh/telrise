#!/usr/bin/env python3
"""Release Notes der Webseite (versionen/index.html) aus versionen.json, Texte dort immer Deutsch und Englisch.

  python3 werkzeug/versionen.py --pruefen    zeigt, was auf der Seite fehlt: Version, Builds auf GitHub, App Store,
                                             Commits seit dem zuletzt eingearbeiteten ("stand")
  python3 werkzeug/versionen.py --erledigt   merkt HEAD als eingearbeitet
  python3 werkzeug/englisch.py               baut die Seite deutsch und englisch (ruft bauen() auf)

versionen.json: "einreichungen" (App Store, Google Play), "offen" (offene Punkte, Behobenes herausnehmen),
"seither" (fertig, aber noch ohne neue Versionsnummer), "versionen" (neueste zuerst).
"""
import json, re, subprocess, sys, urllib.request
from html import escape
from pathlib import Path

WEB = Path(__file__).resolve().parent.parent
DATEN = Path(__file__).with_name("versionen.json")
MONATE = {"de": "Januar Februar März April Mai Juni Juli August September Oktober November Dezember".split(),
          "en": "January February March April May June July August September October November December".split()}
APP = "https://itunes.apple.com/lookup?id=6850708503&country=de"
ISO = "https://github.com/Twiederh/telrise/releases/tag/iso-"      # Feld "iso": true am Eintrag der Version
texte = {}      # deutsch -> englisch, für englisch.py


def t(paar):
    texte[escape(paar["de"], quote=False)] = escape(paar["en"], quote=False)
    return escape(paar["de"], quote=False)


def datum(d):
    j, m, tag = (int(x) for x in d.split("-"))
    return t({"de": f"{tag}. {MONATE['de'][m - 1]} {j}", "en": f"{tag} {MONATE['en'][m - 1]} {j}"})


def gleich(s):
    return t({"de": s, "en": s})


def bauen():
    d = json.loads(DATEN.read_text())
    marke = lambda e: f'<div class="stufe {e["art"]}">{t(e["status"])}</div>'
    ein = "\n".join(
        f'        <tr><td>{t(e["app"])}</td><td class="mono">{escape(e["version"])}</td><td class="mono">{e["build"] or "–"}</td>'
        f'<td>{marke(e)}</td><td>{t(e["text"])}</td></tr>' for e in d["einreichungen"])
    offen = "\n".join(
        f'      <div class="card">{marke(o)}<h3>{t(o["titel"])}</h3><div class="wo">{t(o["bereich"])}</div><p>{t(o["text"])}</p></div>'
        for o in d["offen"])
    liste = lambda ps: "<ul>" + "".join(f"<li>{t(p)}</li>" for p in ps) + "</ul>"
    vers = ""
    if d["seither"]:
        vers += (f'    <article class="card version"><h3>{t({"de": "Seit der letzten Version", "en": "Since the last version"})}</h3>'
                 f'<p>{t({"de": "Fertig und im Server schon enthalten, noch ohne eigene Versionsnummer.", "en": "Finished and already in the server, but without a version number yet."})}</p>'
                 f'{liste(d["seither"])}</article>\n')
    for v in d["versionen"]:
        vers += (f'    <article class="card version" id="v{v["version"]}"><h3>{gleich("Version " + v["version"])}</h3>'
                 f'<div class="wo">{datum(v["datum"])}</div><p>{t(v["kurz"])}</p>'
                 + "".join(f'<h4>{t(x["titel"])}</h4>{liste(x["punkte"])}' for x in v["teile"])
                 + (f'<p><a href="{ISO}{v["version"]}">{t({"de": "Installations-ISO herunterladen (GitHub)", "en": "Download the installation ISO (GitHub)"})}</a></p>' if v.get("iso") else "")
                 + f'<p class="builds">{t(v["builds"])}</p></article>\n')
    html = (Path(__file__).with_name("versionen.html").read_text()
            .replace("@@EINREICHUNGEN@@", ein).replace("@@OFFEN@@", offen).replace("@@VERSIONEN@@", vers.rstrip()))
    (WEB / "versionen").mkdir(exist_ok=True)
    (WEB / "versionen/index.html").write_text(html)
    return texte


def lauf(*a):
    return subprocess.run(a, cwd=WEB, capture_output=True, text=True, check=True).stdout.strip()


def pruefen():
    d, offen = json.loads(DATEN.read_text()), []
    soll = (WEB.parent / "VERSION").read_text().strip()
    if d["versionen"][0]["version"] != soll:
        offen.append(f"Version {soll} fehlt")
    alle = " ".join(v["builds"]["de"] for v in d["versionen"])
    zahlen = [int(x) for x in re.findall(r"\b\d{4}\b", alle)]
    for r in json.loads(lauf("gh", "release", "list", "--limit", "30", "--json", "tagName")):
        art, _, build = r["tagName"].rpartition("-")
        # ältere Builds von 1.0.0 stehen dort nur als Bereich
        if build.isdigit() and int(build) > 1272 and int(build) not in zahlen:
            offen.append(f"Build {build} ({art}) fehlt")
    if subprocess.run(["gh", "release", "view", f"iso-{soll}"], cwd=WEB, capture_output=True).returncode:
        offen.append(f"Installations-ISO iso-{soll} fehlt bei GitHub (installation/iso/veroeffentlichen.sh)")
    try:
        live = json.load(urllib.request.urlopen(APP, timeout=15))["results"][0]["version"]
        im_store = next(e["version"] for e in d["einreichungen"] if e["art"] == "ist")
        if live != im_store:
            offen.append(f"App Store zeigt {live}, die Seite nennt {im_store}")
    except (OSError, LookupError, StopIteration) as e:
        offen.append(f"App Store nicht geprüft: {e!r}")
    neu = [z for z in lauf("git", "log", "--reverse", "--no-merges", "--format=%h %s", f"{d['stand']}..HEAD").split("\n")
           if z and not re.match(r"\w+ (Website|CLAUDE\.md|Doku|Tests?)\b", z)]
    offen += [f"Commit {z}" for z in neu]
    print("\n".join(offen) or "Release Notes sind auf dem Stand")


if __name__ == "__main__":
    if "--pruefen" in sys.argv:
        pruefen()
    elif "--erledigt" in sys.argv:
        neu = lauf("git", "rev-parse", "--short", "HEAD")
        DATEN.write_text(re.sub(r'"stand": "\w+"', f'"stand": "{neu}"', DATEN.read_text(), count=1))
        print("eingearbeitet bis", neu)
    else:
        sys.exit(__doc__)
