#!/usr/bin/env python3
"""Zeigt die Seitenaufrufe von telrise.de (gezählt von zaehler/index.php, geholt per FTPS).

  python3 werkzeug/aufrufe.py [Tage]     Standard 30
"""
import json, subprocess, sys
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

tage = int(sys.argv[1]) if len(sys.argv) > 1 else 30
z = json.loads(Path("~/.config/telrise-website.json").expanduser().read_text())
kw = Path(z["kennwort_datei"]).expanduser().read_text().strip().replace("\\", "\\\\").replace('"', '\\"')
r = subprocess.run(["curl", "-sS", "--ssl-reqd", "-K", "-"], capture_output=True, text=True,
                   input=f'user = "{z["benutzer"]}:{kw}"\nurl = "{z["url"]}zaehler/stand.php"\n')
if r.returncode == 78:
    sys.exit("Noch keine Aufrufe gezählt")
if r.returncode:
    sys.exit(r.stderr.strip())
stand = json.loads(r.stdout.split("\n", 1)[1])
ab = str(date.today() - timedelta(days=tage - 1))
zeit = {t: s for t, s in sorted(stand.items()) if t >= ab}
seiten = sum((Counter(s) for s in zeit.values()), Counter())
print(f"Aufrufe der letzten {tage} Tage: {seiten.total()}   (gesamt seit {min(stand)}: "
      f"{sum(sum(s.values()) for s in stand.values())})\n")
for t, s in zeit.items():
    print(f"{t}  {sum(s.values()):6}")
print()
for s, n in seiten.most_common():
    print(f"{n:6}  {s}")
