"""Chat intern, Kern (ohne Flask): Nachrichten zwischen Anschlussnummern.

Eigene SQLite-Datei (`cme-chat.db`, user_version 1). Alles gehört zur
Anschlussnummer (praesenz.normal). Änderungen laufen über den Zähler `stand`,
der nie kleiner wird, auch wenn alle Nachrichten gelöscht sind.
Der Text taucht in keinem Protokoll und keiner Fehlermeldung auf."""
import sqlite3
import threading
import time
import unicodedata
from pathlib import Path

import praesenz

MAX_TEXT = 2000
VERSION = 1
PAPIERKORB_TAGE = 30


class ChatFehler(ValueError):
    """Text ist die Meldung für die API."""


def pruefe_text(text: str) -> str:
    t = str(text if text is not None else "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not t:
        raise ChatFehler("Text fehlt.")
    if len(t) > MAX_TEXT:
        raise ChatFehler("Text zu lang (höchstens 2000 Zeichen).")
    for z in t:
        # Cs: einzelne Surrogate (JSON "\ud800") brächten sqlite zum Absturz
        k = unicodedata.category(z)
        if k == "Cs" or (k == "Cc" and z not in "\n\t"):
            raise ChatFehler("Text enthält ungültige Zeichen.")
    return t


def _dict(r) -> dict:
    return {"id": r["id"], "von": r["von"], "an": r["an"], "text": r["text"],
            "zeit": r["zeit"], "zugestellt": r["zugestellt"], "gelesen": r["gelesen"]}


class Chat:
    def __init__(self, pfad, uhr=time.time):
        self.uhr = uhr
        self._lock = threading.RLock()
        self._c = sqlite3.connect(str(Path(pfad)), check_same_thread=False,
                                  isolation_level=None)
        self._c.row_factory = sqlite3.Row
        with self._lock:
            self._c.execute("PRAGMA journal_mode=WAL")
            self._c.executescript("""
                CREATE TABLE IF NOT EXISTS nachricht(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    von_art TEXT NOT NULL, von TEXT NOT NULL,
                    an_art TEXT NOT NULL, an TEXT NOT NULL,
                    text TEXT NOT NULL, zeit REAL NOT NULL,
                    zugestellt REAL, gelesen REAL, stand INTEGER NOT NULL);
                CREATE INDEX IF NOT EXISTS nachricht_an ON nachricht(an, stand);
                CREATE INDEX IF NOT EXISTS nachricht_von ON nachricht(von, stand);
                CREATE TABLE IF NOT EXISTS loeschung(
                    nr TEXT NOT NULL, mit TEXT NOT NULL,
                    korb_bis INTEGER NOT NULL DEFAULT 0, korb_zeit REAL,
                    weg_bis INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(nr, mit));
                CREATE TABLE IF NOT EXISTS meta(
                    schluessel TEXT PRIMARY KEY, wert INTEGER NOT NULL);""")
            hoechster = self._c.execute("SELECT COALESCE(MAX(stand),0) FROM nachricht").fetchone()[0]
            self._c.execute("INSERT OR IGNORE INTO meta VALUES('stand',0)")
            self._c.execute("UPDATE meta SET wert=? WHERE schluessel='stand' AND wert<?",
                            (hoechster, hoechster))
            self._c.execute(f"PRAGMA user_version={VERSION}")

    @property
    def stand(self) -> int:
        with self._lock:
            return self._stand()

    def _stand(self) -> int:
        return self._c.execute("SELECT wert FROM meta WHERE schluessel='stand'").fetchone()[0]

    def _neuer_stand(self) -> int:
        self._c.execute("UPDATE meta SET wert=wert+1 WHERE schluessel='stand'")
        return self._stand()

    def senden(self, von: str, an: str, text: str) -> dict:
        t = pruefe_text(text)
        v, a = praesenz.normal(von), praesenz.normal(an)
        with self._lock:
            self._c.execute("BEGIN IMMEDIATE")
            try:
                s = self._neuer_stand()
                cur = self._c.execute(
                    "INSERT INTO nachricht(von_art,von,an_art,an,text,zeit,stand) "
                    "VALUES('nr',?,'nr',?,?,?,?)", (v, a, t, self.uhr(), s))
                r = self._c.execute("SELECT * FROM nachricht WHERE id=?", (cur.lastrowid,)).fetchone()
                self._c.execute("COMMIT")
            except BaseException:
                self._c.execute("ROLLBACK")
                raise
            return _dict(r)

    def abholen(self, nr: str, seit: int, grenze: int = 500) -> dict:
        n = praesenz.normal(nr)
        grenze = max(1, int(grenze))
        with self._lock:
            self._c.execute("BEGIN IMMEDIATE")
            try:
                jetzt = self.uhr()
                offen = self._c.execute(
                    "SELECT id, von FROM nachricht WHERE an=? AND zugestellt IS NULL ORDER BY id",
                    (n,)).fetchall()
                absender = []
                for r in offen:  # je Zeile eigener Stand, sonst zerreißen Seiten
                    self._c.execute("UPDATE nachricht SET zugestellt=?, stand=? WHERE id=?",
                                    (jetzt, self._neuer_stand(), r["id"]))
                    if r["von"] not in absender:
                        absender.append(r["von"])
                zeilen = self._c.execute(
                    "SELECT * FROM nachricht WHERE (von=? OR an=?) AND stand>? "
                    "AND NOT EXISTS(SELECT 1 FROM loeschung l WHERE l.nr=? AND nachricht.id<=l.weg_bis "
                    "AND l.mit=CASE WHEN nachricht.von=? THEN nachricht.an ELSE nachricht.von END) "
                    "ORDER BY stand LIMIT ?", (n, n, int(seit), n, n, grenze + 1)).fetchall()
                self._c.execute("COMMIT")
            except BaseException:
                self._c.execute("ROLLBACK")
                raise
            mehr = len(zeilen) > grenze
            zeilen = zeilen[:grenze]
            stand = zeilen[-1]["stand"] if mehr else self._stand()
            return {"stand": stand, "nachrichten": [_dict(r) for r in zeilen],
                    "mehr": mehr, "zugestellt_an": absender}

    def gelesen(self, nr: str, mit: str, bis_id: int) -> list:
        n, m = praesenz.normal(nr), praesenz.normal(mit)
        with self._lock:
            self._c.execute("BEGIN IMMEDIATE")
            try:
                jetzt = self.uhr()
                rows = self._c.execute(
                    "SELECT id FROM nachricht WHERE an=? AND von=? AND id<=? AND gelesen IS NULL "
                    "ORDER BY id", (n, m, int(bis_id))).fetchall()
                for r in rows:
                    self._c.execute(
                        "UPDATE nachricht SET gelesen=?, zugestellt=COALESCE(zugestellt,?), stand=? "
                        "WHERE id=?", (jetzt, jetzt, self._neuer_stand(), r["id"]))
                self._c.execute("COMMIT")
            except BaseException:
                self._c.execute("ROLLBACK")
                raise
            return [m] if rows else []

    # ---- Unterhaltung löschen (nur für die eigene Nummer, auf allen ihren Geräten) ----
    # Nachrichten mit id <= weg_bis sind für diese Nummer weg, weg_bis < id <= korb_bis liegen im Papierkorb.
    # Die Gegenseite behält ihren Verlauf; neue Nachrichten lassen die Unterhaltung wieder erscheinen.
    def loeschen(self, nr: str, mit: str, aktion: str, bis: int = 0) -> int:
        n, m = praesenz.normal(nr), praesenz.normal(mit)
        with self._lock:
            self._c.execute("BEGIN IMMEDIATE")
            try:
                if aktion == "papierkorb":
                    # nie über die vorhandenen Nachrichten hinaus, sonst verschwänden künftige
                    hoechste = self._c.execute(
                        "SELECT COALESCE(MAX(id),0) FROM nachricht WHERE ((von=? AND an=?) OR (von=? AND an=?)) "
                        "AND id<=?", (n, m, m, n, int(bis))).fetchone()[0]
                    self._c.execute(
                        "INSERT INTO loeschung(nr,mit,korb_bis,korb_zeit) VALUES(?,?,?,?) "
                        "ON CONFLICT(nr,mit) DO UPDATE SET korb_bis=MAX(korb_bis,excluded.korb_bis), "
                        "korb_zeit=excluded.korb_zeit", (n, m, hoechste, self.uhr()))
                elif aktion == "zurueck":
                    self._c.execute("UPDATE loeschung SET korb_bis=weg_bis, korb_zeit=NULL WHERE nr=? AND mit=?", (n, m))
                elif aktion == "endgueltig":
                    self._c.execute("UPDATE loeschung SET weg_bis=MAX(weg_bis,korb_bis), korb_zeit=NULL "
                                    "WHERE nr=? AND mit=?", (n, m))
                    self._weg_entfernen()
                else:
                    raise ChatFehler("Unbekannte Aktion.")
                s = self._neuer_stand()
                self._c.execute("COMMIT")
            except BaseException:
                self._c.execute("ROLLBACK")
                raise
            return s

    def loeschungen(self, nr: str) -> tuple[dict, dict]:
        """({mit: {"bis", "zeit"}} im Papierkorb, {mit: bis} endgültig gelöscht)"""
        with self._lock:
            rows = self._c.execute("SELECT * FROM loeschung WHERE nr=?", (praesenz.normal(nr),)).fetchall()
        return ({r["mit"]: {"bis": r["korb_bis"], "zeit": r["korb_zeit"]} for r in rows if r["korb_bis"] > r["weg_bis"]},
                {r["mit"]: r["weg_bis"] for r in rows if r["weg_bis"]})

    def _weg_entfernen(self) -> None:
        """Was beide Seiten endgültig gelöscht haben, braucht niemand mehr."""
        self._c.execute(
            "DELETE FROM nachricht WHERE "
            "EXISTS(SELECT 1 FROM loeschung l WHERE l.nr=nachricht.von AND l.mit=nachricht.an AND nachricht.id<=l.weg_bis) "
            "AND EXISTS(SELECT 1 FROM loeschung l WHERE l.nr=nachricht.an AND l.mit=nachricht.von AND nachricht.id<=l.weg_bis)")

    def aufraeumen(self, tage: int) -> int:
        with self._lock:
            self._c.execute("UPDATE loeschung SET weg_bis=korb_bis, korb_zeit=NULL WHERE korb_bis>weg_bis AND korb_zeit<?",
                            (self.uhr() - PAPIERKORB_TAGE * 86400,))
            self._weg_entfernen()
            return self._c.execute("DELETE FROM nachricht WHERE zeit<?",
                                   (self.uhr() - int(tage) * 86400,)).rowcount
