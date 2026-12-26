#!/usr/bin/env python3
"""Lädt geänderte Dateien der Webseite per FTPS hoch und vergleicht sie danach live.

  python3 werkzeug/hochladen.py            nur aus einem Stand, der origin/main enthält und committet ist
  python3 werkzeug/hochladen.py --zeigen   nennt nur, was sich unterscheidet

Zugang (nicht im Repo): ~/.config/telrise-website.json {"url": "ftp://…/", "benutzer": "…", "kennwort_datei": "…"}
Nie dabei: werkzeug/, kontakt/, download/ und PHP (lässt sich von außen nicht vergleichen).
"""
import json, subprocess, sys, time, urllib.error, urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

WEB = Path(__file__).resolve().parent.parent
SEITE = "https://telrise.de/"
git = lambda *a: subprocess.run(["git", *a], cwd=WEB, capture_output=True, text=True)


def anders(name):
    try:
        bitte = urllib.request.Request(f"{SEITE}{name}?x={time.time()}", headers={"User-Agent": "curl/8"})
        return urllib.request.urlopen(bitte, timeout=30).read() != (WEB / name).read_bytes()
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return True
        raise


def unterschiede(namen):
    with ThreadPoolExecutor(8) as p:
        return [n for n, a in zip(namen, p.map(anders, namen)) if a]


git("fetch", "-q")
if git("status", "--porcelain", ".").stdout or git("merge-base", "--is-ancestor", "origin/main", "HEAD").returncode:
    sys.exit("Erst committen und auf origin/main bringen, sonst überschreibt der Upload Neueres")
namen = [n for n in git("ls-files", ".").stdout.split("\n")
         if n and not n.startswith(("werkzeug/", "kontakt/", "download/")) and not n.endswith((".php", ".gitignore"))]
namen += ["kontakt/index.html"]
namen += [f"video/{p.name}" for p in sorted((WEB / "video").glob("*.mp4"))]      # nicht im Repo (.gitignore), zu groß
neu = sorted(unterschiede(namen), key=lambda n: n.endswith("index.html"))
print("\n".join(neu) or "nichts zu tun")
if neu and "--zeigen" not in sys.argv:
    z = json.loads(Path("~/.config/telrise-website.json").expanduser().read_text())
    kw = Path(z["kennwort_datei"]).expanduser().read_text().strip().replace("\\", "\\\\").replace('"', '\\"')
    cfg = [f'user = "{z["benutzer"]}:{kw}"']
    for n in neu:
        cfg += [f'upload-file = "{WEB / n}"', f'url = "{z["url"]}{n}"']
    subprocess.run(["curl", "-sS", "--ssl-reqd", "--ftp-create-dirs", "-K", "-"], input="\n".join(cfg), text=True, check=True)
    rest = unterschiede(neu)
    print(f"{len(neu) - len(rest)} von {len(neu)} live gleich", *rest)
    sys.exit(bool(rest))
