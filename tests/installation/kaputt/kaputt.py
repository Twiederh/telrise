"""Start der Version „kaputt“ (Ende-zu-Ende-Test, Ablauf I6): ändert die Daten wie eine missglückte Migration und
endet mit Exit 1. Das Zurück des Agents muss den Stand der Sicherung wiederherstellen.
Spur im Volume aufnahmen (nicht in der Sicherung): Der Test sieht daran, dass diese Version wirklich lief."""
import sqlite3
import sys
from pathlib import Path

config = Path("/data/asterisk")
(config / "kaputt-war-hier").write_text("kaputt\n")
geloescht = 0
db = config / "telrise.db"
if db.exists():
    c = sqlite3.connect(db)
    geloescht = c.execute("DELETE FROM anschluss WHERE nummer = '22'").rowcount
    c.commit()
    c.close()
with open("/data/aufnahme/kaputt-lief", "a") as f:
    f.write(f"geloescht={geloescht}\n")
print(f"kaputte Version: Anschluss 22 gelöscht ({geloescht}), Ende", flush=True)
sys.exit(1)
