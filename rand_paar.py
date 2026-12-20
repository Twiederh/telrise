"""Zwei Rand-Proxys (Oberfläche: „Proxy“ und „Reserve-Proxy“): Wer ist aktiv, wer meldet die Leitungen an?

Beide Proxys nehmen Apps und Adressen gleichzeitig an (zwei A-Einträge im DNS). Die Leitungen hängen in der Datenbank
immer am ersten Rand (kleinste ID, „primär“); angemeldet sind sie nur beim Halter. Mit höchstens einem Rand ist dieses
Modul ohne Wirkung. Reine Logik ohne Netz; den Takt gibt anlage_asterisk.ersatz_schleife."""
import json
import os
import threading
from pathlib import Path

FEHLSCHLAEGE = 2         # Takte in Folge (je 10 s) ohne Antwort, dann gilt der Proxy als ausgefallen
STABIL = 300             # s, die der erste Proxy wieder da sein muss, bevor er übernimmt
UEBERGABE = 180          # s, so lange behält der bisherige Proxy die Leitungen höchstens neben dem neuen
DATEI = "rand-paar.json"

_STAND = {"aktiv": None, "halter": frozenset(), "krank": frozenset()}
_LOCK = threading.Lock()


def stand_setzen(aktiv, halter, krank) -> None:
    with _LOCK:
        _STAND.update(aktiv=aktiv, halter=frozenset(halter), krank=frozenset(krank))


def verteilung(standorte) -> dict:
    """primaer: erster Rand (an ihm hängen die Leitungen), ids: gekoppelte Rands, paar: zwei gekoppelt, aktiv: über ihn
    gehen die Anrufe hinaus, halter: melden die Leitungen an, krank: antwortet gerade nicht"""
    rands = sorted((s for s in standorte if s.get("art") == "rand"), key=lambda s: s["id"])
    ids = [s["id"] for s in rands if s.get("proxy")]
    with _LOCK:
        stand = dict(_STAND)
    aktiv = stand["aktiv"] if len(ids) > 1 and stand["aktiv"] in ids else (ids[0] if ids else None)
    halter = {i for i in stand["halter"] if i in ids} if len(ids) > 1 else set()
    return {"primaer": rands[0]["id"] if rands else None, "ids": ids, "paar": len(ids) > 1, "aktiv": aktiv,
            "halter": (halter or {aktiv}) - {None}, "krank": set(stand["krank"]) & set(ids) if len(ids) > 1 else set()}


class Paar:
    """Umschalten. Ausfall des aktiven und der andere da: sofort. Zurück zum ersten nach STABIL s; dabei sind kurz beide
    angemeldet, bis der erste seine Leitungen als angemeldet meldet (höchstens UEBERGABE s), damit nichts verloren geht."""

    def __init__(self, datei: Path | None = None):
        self.datei, self.aktiv, self.halter = datei, None, frozenset()
        self._fehl: dict[int, int] = {}
        self._seit: dict[int, float] = {}       # gesund seit
        self._uebergabe: float | None = None
        self._gespeichert = None
        if datei:
            try:
                d = json.loads(Path(datei).read_text(encoding="utf-8"))
                self.aktiv = d["aktiv"] if isinstance(d.get("aktiv"), int) else None
            except (OSError, ValueError, KeyError, AttributeError):
                pass
        self._gespeichert = self.aktiv
        if self.aktiv is not None:              # bis zum ersten Takt gilt der gemerkte, nicht der erste
            self.halter = frozenset({self.aktiv})
            stand_setzen(self.aktiv, self.halter, ())

    def takt(self, jetzt: float, gesund: dict[int, bool | None], angemeldet) -> str:
        """gesund: gekoppelte Rands (aufsteigend) -> ja/nein/None (unbekannt: nichts ändern).
        angemeldet(id) -> meldet dieser Rand alle Leitungen als angemeldet? Rückgabe: Meldung fürs Protokoll (leer: keine)"""
        ids = sorted(gesund)
        if len(ids) < 2:
            self.aktiv, self.halter, self._uebergabe = None, frozenset(), None
            self._fehl, self._seit = {}, {}
            stand_setzen(None, (), ())
            self._speichern()
            return ""
        for i in ids:
            if gesund[i] is True:
                self._fehl[i] = 0
                self._seit.setdefault(i, jetzt)
            elif gesund[i] is False:
                self._fehl[i] = self._fehl.get(i, 0) + 1
                if self._fehl[i] >= FEHLSCHLAEGE:
                    self._seit.pop(i, None)
        krank = {i for i in ids if self._fehl.get(i, 0) >= FEHLSCHLAEGE}
        text, erster = "", ids[0]
        if self.aktiv not in ids:
            self.aktiv, self._uebergabe = erster, None
        if self.aktiv in krank:
            da = [i for i in ids if i not in krank and gesund[i] is True]
            if da:
                text = f"Proxy {self.aktiv} antwortet nicht, Proxy {da[0]} übernimmt die Leitungen"
                self.aktiv, self._uebergabe = da[0], None
        elif self.aktiv != erster:
            if erster in krank or erster not in self._seit:
                self._uebergabe = None
            elif self._uebergabe is None:
                if jetzt - self._seit[erster] >= STABIL:
                    self._uebergabe = jetzt
                    text = f"Proxy {erster} ist seit {STABIL} s wieder da und meldet die Leitungen wieder an"
            elif angemeldet(erster) or jetzt - self._uebergabe >= UEBERGABE:
                text = f"Proxy {erster} hat die Leitungen zurück"
                self.aktiv, self._uebergabe = erster, None
        self.halter = frozenset({self.aktiv, erster} if self._uebergabe is not None else {self.aktiv})
        stand_setzen(self.aktiv, self.halter, krank)
        self._speichern()
        return text

    def _speichern(self) -> None:
        if not self.datei or self.aktiv == self._gespeichert:
            return
        tmp = Path(self.datei).with_name(Path(self.datei).name + ".neu")
        try:
            with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
                json.dump({"aktiv": self.aktiv}, f)
            os.replace(tmp, self.datei)
            self._gespeichert = self.aktiv
        except OSError as e:
            print(f"Anlage: Proxy-Paar: Stand nicht gespeichert ({type(e).__name__})", flush=True)
