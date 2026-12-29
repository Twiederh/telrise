"""
nebenlauf.py - Hilfen für alles, was nebeneinander läuft: Meldungen aus Hintergrundfäden, Sperren für Routen

Schleifen in Hintergrundfäden fangen jede Ausnahme (auch „database is locked“) und laufen weiter; sonst stürbe der Faden
still, und die Aufgabe bliebe bis zum nächsten Neustart liegen. Derselbe Fehlertext steht höchstens einmal je Minute im
Protokoll.

Routen, die ein Dokument lesen, ändern und wieder schreiben, laufen nacheinander (routen_sperren): Sonst gewinnt bei zwei
gleichzeitigen Änderungen der letzte Schreiber, und die Änderung des anderen ist still weg.
"""

from __future__ import annotations

import threading
import time

ABSTAND = 60.0
_zuletzt: dict[str, float] = {}
_sperre = threading.Lock()


def melden(wo: str, fehler) -> None:
    """Protokollzeile „<wo>: <Art des Fehlers>: <Text>“, je Text höchstens einmal je Minute"""
    text = f"{wo}: {type(fehler).__name__}: {fehler}" if isinstance(fehler, BaseException) else f"{wo}: {fehler}"
    jetzt = time.monotonic()
    with _sperre:
        if jetzt - _zuletzt.get(text, -ABSTAND) < ABSTAND:
            return
        if len(_zuletzt) > 500:
            _zuletzt.clear()
        _zuletzt[text] = jetzt
    print(text, flush=True)


def routen_sperren(app, sperre, *endpunkte: str) -> None:
    """Die genannten Routen (Name der Funktion) laufen nur einzeln, unter sperre (threading.RLock)"""
    import functools
    for name in endpunkte:
        f = app.view_functions.get(name)
        if f is None:
            continue

        def huelle(*a, _f=f, **kw):
            with sperre:
                return _f(*a, **kw)
        app.view_functions[name] = functools.wraps(f)(huelle)
