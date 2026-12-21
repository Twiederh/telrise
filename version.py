"""Versionsnummer von Telrise: aus der Umgebung (Image, TELRISE_VERSION) oder der Datei VERSION im Quellordner."""
import os
from pathlib import Path


def version() -> str:
    v = os.environ.get("TELRISE_VERSION", "").strip()
    if v:
        return v
    for p in (Path(__file__).with_name("VERSION"), Path(__file__).parent.parent / "VERSION"):
        try:
            return p.read_text().strip() or "1.0.0"
        except OSError:
            pass
    return "1.0.0"


VERSION = version()
