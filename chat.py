"""Chat intern, Kern (ohne Flask): Nachrichten zwischen Anschlussnummern.

Eigene SQLite-Datei (`telrise-chat.db`, user_version 1). Alles gehört zur
Anschlussnummer (praesenz.normal). Teilnehmer draußen (Art `adr`) sind XMPP-Adressen
`name@domain`, klein geschrieben; interne Kennungen bestehen nur aus Ziffern, deshalb
entscheidet das `@`. Nachrichten nach draußen warten in `ausgang`, bis der Rand-Proxy sie
abgeholt hat (xmpp.py). Änderungen laufen über den Zähler `stand`,
der nie kleiner wird, auch wenn alle Nachrichten gelöscht sind.
Mit zweitem Server (chat_abgleich.py) hat eine Nachricht auf beiden dieselbe id: Der Hauptserver vergibt gerade, der
Zweitserver ungerade (`paritaet`). Der Zähler übernimmt beim Zusammenführen den höheren Wert, damit der Stand, den eine App
vom einen Server kennt, am anderen nichts verdeckt.
Gruppen (nur interne Anschlüsse) heißen `<12 hex>@gruppe.telrise`, Art `grp`. Der Absender hat eine Zeile an die Gruppe, jedes
andere Mitglied eine eigene von der Gruppe (`autor` = wer schrieb, `ref` = Zeile des Absenders): So gelten zugestellt,
gelesen, Papierkorb und Abgleich je Mitglied wie bei jeder anderen Unterhaltung. Zugestellt und gelesen ist die Zeile des
Absenders, sobald es alle sind. Wer dazukommt, sieht nur, was danach geschrieben wird.
Der Text taucht in keinem Protokoll und keiner Fehlermeldung auf."""
import json
import secrets
import sqlite3
import threading
import time
import unicodedata
from pathlib import Path

import praesenz

MAX_TEXT = 2000
VERSION = 1
AUSGANG_STUNDEN = 24     # so lange wartet eine Nachricht nach draußen auf den Rand-Proxy
PAPIERKORB_TAGE = 30
VERLAUF_TAGE, VERLAUF_MAX = 30, 200     # so viel bekommt ein neues Jabber nachgeliefert


GRUPPE = "@gruppe.telrise"             # keine echte Domain; die Apps behandeln die Kennung wie eine Adresse
GRUPPE_NAME_MAX, MITGLIEDER_MAX, GRUPPEN_MAX = 60, 50, 100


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


def ist_adresse(k) -> bool:
    """Adresse draußen (keine Nummer, keine Gruppe)"""
    return "@" in str(k or "") and not ist_gruppe(k)


def ist_gruppe(k) -> bool:
    return str(k or "").strip().split("/", 1)[0].lower().endswith(GRUPPE)


def ist_nummer(k) -> bool:
    return "@" not in str(k or "")


def kennung(k) -> str:
    """Nummer normalisiert (letzte 8 Ziffern), Adresse und Gruppe ohne Ressource klein geschrieben"""
    if not ist_nummer(k):
        return str(k).strip().split("/", 1)[0].lower()
    return praesenz.normal(k)


def _art(k: str) -> str:
    return "grp" if ist_gruppe(k) else "adr" if ist_adresse(k) else "nr"


def _dict(r) -> dict:
    d = {"id": r["id"], "von": r["von"], "an": r["an"], "text": r["text"],
         "zeit": r["zeit"], "zugestellt": r["zugestellt"], "gelesen": r["gelesen"]}
    if r["fehler"]:
        d["fehler"] = r["fehler"]
    if r["autor"]:
        d["autor"] = r["autor"]
    return d


class Chat:
    def __init__(self, pfad, uhr=time.time):
        self.uhr = uhr
        self.paritaet: int | None = None     # 0 oder 1 mit gekoppeltem zweiten Server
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
                    schluessel TEXT PRIMARY KEY, wert INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS ausgang(
                    id INTEGER PRIMARY KEY,
                    geholt INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS gruppe(
                    id TEXT PRIMARY KEY, name TEXT NOT NULL,
                    mitglieder TEXT NOT NULL, geaendert REAL NOT NULL);""")
            spalten = [x["name"] for x in self._c.execute("PRAGMA table_info(nachricht)")]
            for sp in ("fehler", "eigene", "autor"):      # die ersten nur bei Nachrichten nach/von draußen, autor nur in Gruppen
                if sp not in spalten:
                    self._c.execute(f"ALTER TABLE nachricht ADD COLUMN {sp} TEXT")
            if "ref" not in spalten:             # Gruppe: Zeile des Absenders
                self._c.execute("ALTER TABLE nachricht ADD COLUMN ref INTEGER")
            self._c.execute("CREATE INDEX IF NOT EXISTS nachricht_ref ON nachricht(ref) WHERE ref IS NOT NULL")
            if "umn" not in spalten:             # wie oft umnummeriert: am anderen Server gilt die spätere Nummer
                self._c.execute("ALTER TABLE nachricht ADD COLUMN umn INTEGER NOT NULL DEFAULT 0")
            if "geaendert" not in [x["name"] for x in self._c.execute("PRAGMA table_info(loeschung)")]:
                self._c.execute("ALTER TABLE loeschung ADD COLUMN geaendert REAL NOT NULL DEFAULT 0")
            self._c.execute("INSERT OR IGNORE INTO meta VALUES('kennung',?)", (secrets.randbits(62),))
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

    def _neue_id(self) -> int | None:
        """None: SQLite zählt selbst (nur ein Server)"""
        if self.paritaet is None:
            return None
        r = self._c.execute("SELECT seq FROM sqlite_sequence WHERE name='nachricht'").fetchone()
        i = (r[0] if r else 0) + 1
        return i + (i % 2 != self.paritaet)

    def _hoechste_id(self, i: int) -> None:
        self._c.execute("INSERT INTO sqlite_sequence(name,seq) SELECT 'nachricht',0 WHERE NOT EXISTS("
                        "SELECT 1 FROM sqlite_sequence WHERE name='nachricht')")
        self._c.execute("UPDATE sqlite_sequence SET seq=MAX(seq,?) WHERE name='nachricht'", (i,))

    def senden(self, von: str, an: str, text: str, eigene: str = "") -> dict:
        """eigene: unsere Adresse in einer Unterhaltung mit einer Adresse draußen (Absender bzw. Ziel)"""
        t = pruefe_text(text)
        v, a = kennung(von), kennung(an)
        with self._lock:
            self._c.execute("BEGIN IMMEDIATE")
            try:
                s = self._neuer_stand()
                cur = self._c.execute(
                    "INSERT INTO nachricht(id,von_art,von,an_art,an,text,zeit,stand,eigene) "
                    "VALUES(?,?,?,?,?,?,?,?,?)", (self._neue_id(), _art(v), v, _art(a), a, t, self.uhr(), s, eigene or None))
                if ist_adresse(a):
                    self._c.execute("INSERT INTO ausgang(id) VALUES(?)", (cur.lastrowid,))
                r = self._c.execute("SELECT * FROM nachricht WHERE id=?", (cur.lastrowid,)).fetchone()
                self._c.execute("COMMIT")
            except BaseException:
                self._c.execute("ROLLBACK")
                raise
            return _dict(r)

    # ---- Gruppen ----
    @staticmethod
    def _gruppe_dict(r) -> dict:
        return {"id": r["id"], "name": r["name"], "mitglieder": json.loads(r["mitglieder"])}

    def gruppe(self, id_: str) -> dict | None:
        with self._lock:
            r = self._c.execute("SELECT * FROM gruppe WHERE id=?", (kennung(id_),)).fetchone()
        return self._gruppe_dict(r) if r else None

    def gruppen(self, nr: str = "") -> list:
        """Alle Gruppen bzw. nur die, in denen diese Nummer Mitglied ist"""
        n = praesenz.normal(nr)
        with self._lock:
            alle = [self._gruppe_dict(r) for r in self._c.execute("SELECT * FROM gruppe ORDER BY name COLLATE NOCASE, id")]
        return [g for g in alle if not n or n in g["mitglieder"]]

    def gruppe_speichern(self, id_: str, name: str, mitglieder: list) -> dict:
        """id_ leer = neue Gruppe"""
        t = " ".join(pruefe_text(name).split())
        if len(t) > GRUPPE_NAME_MAX:
            raise ChatFehler("Name der Gruppe zu lang (höchstens 60 Zeichen).")
        m = [x for x in dict.fromkeys(praesenz.normal(x) for x in mitglieder) if x]
        if len(m) > MITGLIEDER_MAX:
            raise ChatFehler("Höchstens 50 Mitglieder je Gruppe.")
        k = kennung(id_) if id_ else secrets.token_hex(6) + GRUPPE
        with self._lock:
            self._c.execute("INSERT OR REPLACE INTO gruppe(id,name,mitglieder,geaendert) VALUES(?,?,?,?)", (k, t, json.dumps(m), self.uhr()))
            self._neuer_stand()
        return {"id": k, "name": t, "mitglieder": m}

    def senden_gruppe(self, von: str, gruppe: str, text: str, an: list) -> tuple[dict, list]:
        """(Zeile des Absenders, je Empfänger seine Zeile)"""
        t, v, g = pruefe_text(text), praesenz.normal(von), kennung(gruppe)
        with self._lock:
            self._c.execute("BEGIN IMMEDIATE")
            try:
                jetzt, aus, ref = self.uhr(), [], None
                for vo, a, autor in [(v, g, None)] + [(g, praesenz.normal(x), v) for x in an]:
                    cur = self._c.execute(
                        "INSERT INTO nachricht(id,von_art,von,an_art,an,text,zeit,stand,autor,ref) VALUES(?,?,?,?,?,?,?,?,?,?)",
                        (self._neue_id(), _art(vo), vo, _art(a), a, t, jetzt, self._neuer_stand(), autor, ref))
                    ref = ref or cur.lastrowid
                    aus.append(_dict(self._c.execute("SELECT * FROM nachricht WHERE id=?", (cur.lastrowid,)).fetchone()))
                self._c.execute("COMMIT")
            except BaseException:
                self._c.execute("ROLLBACK")
                raise
        return aus[0], aus[1:]

    def _nachziehen(self, refs) -> None:
        """Zeile des Absenders: zugestellt bzw. gelesen, sobald es alle Mitglieder sind (in der Transaktion des Aufrufers)"""
        for ref in {x for x in refs if x}:
            r = self._c.execute("SELECT * FROM nachricht WHERE id=? AND an_art='grp'", (ref,)).fetchone()
            s = self._c.execute("SELECT COUNT(*) AS n, COUNT(zugestellt) AS z, COUNT(gelesen) AS g, MAX(zugestellt) AS zt, "
                                "MAX(gelesen) AS gt FROM nachricht WHERE ref=?", (ref,)).fetchone()
            if not r or not s["n"]:
                continue
            z = r["zugestellt"] or (s["zt"] if s["z"] == s["n"] else None)
            g = r["gelesen"] or (s["gt"] if s["g"] == s["n"] else None)
            if (z, g) != (r["zugestellt"], r["gelesen"]):
                self._c.execute("UPDATE nachricht SET zugestellt=?, gelesen=?, stand=? WHERE id=?", (z, g, self._neuer_stand(), ref))

    def abholen(self, nr: str, seit: int, grenze: int = 500, adressen: bool = True) -> dict:
        """adressen=False (ältere Apps): Unterhaltungen mit Adressen fehlen und gelten nicht als zugestellt"""
        nur_nr = "" if adressen else " AND von_art='nr' AND an_art='nr'"
        n = praesenz.normal(nr)
        grenze = max(1, int(grenze))
        with self._lock:
            self._c.execute("BEGIN IMMEDIATE")
            try:
                jetzt = self.uhr()
                offen = self._c.execute(
                    "SELECT id, COALESCE(autor,von) AS von, ref FROM nachricht WHERE an=? AND zugestellt IS NULL" + nur_nr + " ORDER BY id",
                    (n,)).fetchall()
                absender = []
                for r in offen:  # je Zeile eigener Stand, sonst zerreißen Seiten
                    self._c.execute("UPDATE nachricht SET zugestellt=?, stand=? WHERE id=?",
                                    (jetzt, self._neuer_stand(), r["id"]))
                    if r["von"] not in absender:
                        absender.append(r["von"])
                self._nachziehen(r["ref"] for r in offen)
                zeilen = self._c.execute(
                    "SELECT * FROM nachricht WHERE (von=? OR an=?) AND stand>?" + nur_nr +
                    " AND NOT EXISTS(SELECT 1 FROM loeschung l WHERE l.nr=? AND nachricht.id<=l.weg_bis "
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

    def umnummerieren(self, alt: str, neu: str) -> None:
        """Interne Nummer geändert: Verlauf mitnehmen. Jede Zeile bekommt einen neuen Stand, damit die Apps sie neu holen."""
        a, n = praesenz.normal(alt), praesenz.normal(neu)
        with self._lock:
            self._c.execute("BEGIN IMMEDIATE")
            try:
                for r in self._c.execute("SELECT id FROM nachricht WHERE (von_art='nr' AND von=?) OR (an_art='nr' AND an=?) OR autor=? "
                                         "ORDER BY id", (a, a, a)).fetchall():
                    self._c.execute("UPDATE nachricht SET von=CASE WHEN von_art='nr' AND von=? THEN ? ELSE von END, "
                                    "an=CASE WHEN an_art='nr' AND an=? THEN ? ELSE an END, "
                                    "autor=CASE WHEN autor=? THEN ? ELSE autor END, umn=umn+1, stand=? WHERE id=?",
                                    (a, n, a, n, a, n, self._neuer_stand(), r["id"]))
                for r in self._c.execute("SELECT * FROM gruppe").fetchall():
                    if a in (m := json.loads(r["mitglieder"])):
                        self._c.execute("UPDATE gruppe SET mitglieder=?, geaendert=? WHERE id=?",
                                        (json.dumps(list(dict.fromkeys(n if x == a else x for x in m))), self.uhr(), r["id"]))
                for spalte in ("nr", "mit"):
                    self._c.execute(f"UPDATE OR REPLACE loeschung SET {spalte}=? WHERE {spalte}=?", (n, a))
                self._c.execute("COMMIT")
            except BaseException:
                self._c.execute("ROLLBACK")
                raise

    def gelesen(self, nr: str, mit: str, bis_id: int) -> list:
        n, m = praesenz.normal(nr), kennung(mit)
        with self._lock:
            self._c.execute("BEGIN IMMEDIATE")
            try:
                jetzt = self.uhr()
                rows = self._c.execute(
                    "SELECT id, COALESCE(autor,von) AS von, ref FROM nachricht WHERE an=? AND von=? AND id<=? AND gelesen IS NULL "
                    "ORDER BY id", (n, m, int(bis_id))).fetchall()
                for r in rows:
                    self._c.execute(
                        "UPDATE nachricht SET gelesen=?, zugestellt=COALESCE(zugestellt,?), stand=? "
                        "WHERE id=?", (jetzt, jetzt, self._neuer_stand(), r["id"]))
                self._nachziehen(r["ref"] for r in rows)
                self._c.execute("COMMIT")
            except BaseException:
                self._c.execute("ROLLBACK")
                raise
            return list(dict.fromkeys(r["von"] for r in rows))

    # ---- Cisco Jabber (jabber_chat.py): jedes Gerät merkt sich die letzte Nachricht, die es bekommen hat ----
    def merker(self, name: str, nr: str, alt: str = "", verlauf: bool = False) -> int:
        """id der letzten Nachricht an dieses Gerät; beim ersten Mal bekommt es nur, was noch kein Gerät hat, mit verlauf
        auch die letzten Nachrichten davor. alt: früherer Name des Geräts, dessen Stand weiter gilt"""
        n = praesenz.normal(nr)
        with self._lock:
            for k in filter(None, (name, alt)):
                r = self._c.execute("SELECT wert FROM meta WHERE schluessel=?", ("jabber:" + k,)).fetchone()
                if r and k == name:
                    return r["wert"]
                if r:
                    self._c.execute("INSERT INTO meta VALUES(?,?)", ("jabber:" + name, r["wert"]))
                    return r["wert"]
            wert = self._c.execute(
                "SELECT COALESCE((SELECT MIN(id)-1 FROM nachricht WHERE an=? AND zugestellt IS NULL), "
                "(SELECT MAX(id) FROM nachricht), 0)", (n,)).fetchone()[0]
            if verlauf:
                r = self._c.execute("SELECT MIN(id)-1 FROM (SELECT id FROM nachricht WHERE (von=? OR an=?) AND zeit>? ORDER BY id DESC LIMIT ?)",
                                    (n, n, self.uhr() - VERLAUF_TAGE * 86400, VERLAUF_MAX)).fetchone()[0]
                wert = wert if r is None else min(wert, r)
            self._c.execute("INSERT INTO meta VALUES(?,?)", ("jabber:" + name, wert))
            return wert

    def offen(self, nr: str, ab: int, grenze: int = 200) -> list:
        """Nachrichten an diese Nummer mit id > ab, die noch auf keinem Gerät gelesen oder gelöscht sind"""
        n = praesenz.normal(nr)
        with self._lock:
            return [_dict(r) for r in self._c.execute(
                "SELECT * FROM nachricht WHERE an=? AND id>? AND gelesen IS NULL AND NOT EXISTS("
                "SELECT 1 FROM loeschung l WHERE l.nr=? AND l.mit=nachricht.von AND nachricht.id<=MAX(l.weg_bis,l.korb_bis)) "
                "ORDER BY id LIMIT ?", (n, int(ab), n, int(grenze)))]

    def verlauf(self, nr: str, ab: int, grenze: int = 200) -> list:
        """Wie offen(), dazu schon Gelesenes und was diese Nummer selbst geschrieben hat (Abgleich mehrerer Jabber)"""
        n = praesenz.normal(nr)
        with self._lock:
            return [_dict(r) for r in self._c.execute(
                "SELECT * FROM nachricht WHERE (an=? OR von=?) AND id>? AND NOT EXISTS("
                "SELECT 1 FROM loeschung l WHERE l.nr=? AND l.mit=CASE WHEN nachricht.von=? THEN nachricht.an ELSE nachricht.von END "
                "AND nachricht.id<=MAX(l.weg_bis,l.korb_bis)) ORDER BY id LIMIT ?", (n, n, int(ab), n, n, int(grenze)))]

    def gelesen_seit(self, nr: str, seit: float) -> list:
        """[(Absender, id, wann)]: bis wohin seit diesem Zeitpunkt gelesen wurde"""
        with self._lock:
            return [tuple(r) for r in self._c.execute("SELECT von, MAX(id), MAX(gelesen) FROM nachricht WHERE an=? AND gelesen>? GROUP BY von",
                                                      (praesenz.normal(nr), seit))]

    def draussen(self, nr: str) -> list:
        """Adressen draußen, mit denen diese Nummer zuletzt geschrieben hat (nicht gelöschte Unterhaltungen)"""
        n = praesenz.normal(nr)
        with self._lock:
            return [r[0] for r in self._c.execute(
                "SELECT mit FROM (SELECT CASE WHEN von=? THEN an ELSE von END AS mit, MAX(id) AS id FROM nachricht "
                "WHERE (von=? AND an_art='adr') OR (an=? AND von_art='adr') GROUP BY 1) u WHERE NOT EXISTS("
                "SELECT 1 FROM loeschung l WHERE l.nr=? AND l.mit=u.mit AND u.id<=MAX(l.weg_bis,l.korb_bis)) ORDER BY id DESC LIMIT 50", (n, n, n, n))]

    def bekommen(self, name: str, nr: str, ids: list) -> list:
        """Das Gerät hat diese Nachrichten; liefert die Absender, für die das neu ist"""
        n = praesenz.normal(nr)
        with self._lock:
            self._c.execute("BEGIN IMMEDIATE")
            try:
                absender, refs = [], []
                for i in ids:
                    r = self._c.execute("SELECT COALESCE(autor,von) AS von, ref FROM nachricht WHERE id=? AND an=? AND zugestellt IS NULL", (int(i), n)).fetchone()
                    if r:
                        self._c.execute("UPDATE nachricht SET zugestellt=?, stand=? WHERE id=?",
                                        (self.uhr(), self._neuer_stand(), int(i)))
                        refs.append(r["ref"])
                        if r["von"] not in absender:
                            absender.append(r["von"])
                self._nachziehen(refs)
                if ids:
                    self._c.execute("UPDATE meta SET wert=MAX(wert,?) WHERE schluessel=?", (max(map(int, ids)), "jabber:" + name))
                self._c.execute("COMMIT")
            except BaseException:
                self._c.execute("ROLLBACK")
                raise
            return absender

    # ---- Ausgang zum Rand-Proxy ----
    def eigene_adresse(self, nr: str, mit: str) -> str:
        """Unsere Adresse, die in dieser Unterhaltung zuletzt galt (die Antwort kommt dann von derselben)"""
        n, m = praesenz.normal(nr), kennung(mit)
        with self._lock:
            r = self._c.execute("SELECT eigene FROM nachricht WHERE ((von=? AND an=?) OR (von=? AND an=?)) "
                                "AND eigene IS NOT NULL ORDER BY id DESC LIMIT 1", (n, m, m, n)).fetchone()
            return r["eigene"] if r else ""

    def ausgang(self, bis: int = 0, grenze: int = 50) -> list:
        """Nachrichten nach draußen. `bis` bestätigt die zuvor geholten bis zu dieser id."""
        with self._lock:
            self._c.execute("DELETE FROM ausgang WHERE geholt=1 AND id<=?", (int(bis),))
            rows = self._c.execute(
                "SELECT n.id, n.an, n.text, n.zeit, n.eigene FROM ausgang a JOIN nachricht n ON n.id=a.id "
                "ORDER BY a.id LIMIT ?", (int(grenze),)).fetchall()
            for r in rows:
                self._c.execute("UPDATE ausgang SET geholt=1 WHERE id=?", (r["id"],))
            return [{"id": r["id"], "von": r["eigene"] or "", "an": r["an"], "text": r["text"],
                     "zeit": r["zeit"]} for r in rows]

    def ausgang_abgelaufen(self, alle: bool = False, grund: str = "Der Server war nicht erreichbar.") -> list:
        """Zu lange wartende Nachrichten (alle=True: jede) als gescheitert eintragen, liefert die Absender"""
        with self._lock:
            rows = self._c.execute(
                "SELECT a.id FROM ausgang a JOIN nachricht n ON n.id=a.id WHERE n.zeit<? OR ?",
                (self.uhr() - AUSGANG_STUNDEN * 3600, int(alle))).fetchall()
            wer = []
            for r in rows:
                self._c.execute("DELETE FROM ausgang WHERE id=?", (r["id"],))
                v = self.status(r["id"], None, "fehler", grund)
                if v and v not in wer:
                    wer.append(v)
            return wer

    def status(self, id_: int, von, was: str, grund: str = "") -> str | None:
        """Rückmeldung zu einer Nachricht nach draußen: was = zugestellt | gelesen | fehler.
        `von` (Adresse der Rückmeldung) muss der Empfänger sein, None = von uns selbst.
        Liefert die Nummer des Absenders, None wenn sich nichts geändert hat."""
        with self._lock:
            self._c.execute("BEGIN IMMEDIATE")
            try:
                r = self._c.execute("SELECT * FROM nachricht WHERE id=? AND an_art='adr'", (int(id_),)).fetchone()
                neu = None
                if r and (von is None or kennung(von) == r["an"]):
                    jetzt = self.uhr()
                    if was == "fehler" and not (r["zugestellt"] or r["fehler"]):
                        neu = (None, None, grund or "Nicht zugestellt.")
                    elif was == "zugestellt" and not r["zugestellt"]:
                        neu = (jetzt, r["gelesen"], None)
                    elif was == "gelesen" and not r["gelesen"]:
                        neu = (r["zugestellt"] or jetzt, jetzt, None)
                if neu:
                    self._c.execute("UPDATE nachricht SET zugestellt=?, gelesen=?, fehler=?, stand=? WHERE id=?",
                                    (*neu, self._neuer_stand(), r["id"]))
                self._c.execute("COMMIT")
            except BaseException:
                self._c.execute("ROLLBACK")
                raise
            return r["von"] if neu else None

    # ---- Unterhaltung löschen (nur für die eigene Nummer, auf allen ihren Geräten) ----
    # Nachrichten mit id <= weg_bis sind für diese Nummer weg, weg_bis < id <= korb_bis liegen im Papierkorb.
    # Die Gegenseite behält ihren Verlauf; neue Nachrichten lassen die Unterhaltung wieder erscheinen.
    def loeschen(self, nr: str, mit: str, aktion: str, bis: int = 0) -> int:
        n, m = praesenz.normal(nr), kennung(mit)
        with self._lock:
            self._c.execute("BEGIN IMMEDIATE")
            try:
                if aktion == "papierkorb":
                    # nie über die vorhandenen Nachrichten hinaus, sonst verschwänden künftige
                    hoechste = self._c.execute(
                        "SELECT COALESCE(MAX(id),0) FROM nachricht WHERE ((von=? AND an=?) OR (von=? AND an=?)) "
                        "AND id<=?", (n, m, m, n, int(bis))).fetchone()[0]
                    self._c.execute(
                        "INSERT INTO loeschung(nr,mit,korb_bis,korb_zeit,geaendert) VALUES(?,?,?,?,?) "
                        "ON CONFLICT(nr,mit) DO UPDATE SET korb_bis=MAX(korb_bis,excluded.korb_bis), "
                        "korb_zeit=excluded.korb_zeit, geaendert=excluded.geaendert", (n, m, hoechste, self.uhr(), self.uhr()))
                elif aktion == "zurueck":
                    self._c.execute("UPDATE loeschung SET korb_bis=weg_bis, korb_zeit=NULL, geaendert=? WHERE nr=? AND mit=?", (self.uhr(), n, m))
                elif aktion == "endgueltig":
                    self._c.execute("UPDATE loeschung SET weg_bis=MAX(weg_bis,korb_bis), korb_zeit=NULL, geaendert=? "
                                    "WHERE nr=? AND mit=?", (self.uhr(), n, m))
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
        """Was beide Seiten endgültig gelöscht haben, braucht niemand mehr. Eine Adresse draußen und eine Gruppe löschen hier nie:
        dort genügt die eigene Nummer, außer die Nachricht wartet noch auf den Rand-Proxy."""
        self._c.execute(
            "DELETE FROM nachricht WHERE id NOT IN (SELECT id FROM ausgang) "
            "AND (von_art<>'nr' OR EXISTS(SELECT 1 FROM loeschung l WHERE l.nr=nachricht.von AND l.mit=nachricht.an AND nachricht.id<=l.weg_bis)) "
            "AND (an_art<>'nr' OR EXISTS(SELECT 1 FROM loeschung l WHERE l.nr=nachricht.an AND l.mit=nachricht.von AND nachricht.id<=l.weg_bis))")

    def aufraeumen(self, tage: int) -> int:
        with self._lock:
            self._c.execute("DELETE FROM ausgang WHERE id IN (SELECT id FROM nachricht WHERE zeit<?)",
                            (self.uhr() - int(tage) * 86400,))
            self._c.execute("UPDATE loeschung SET weg_bis=korb_bis, korb_zeit=NULL WHERE korb_bis>weg_bis AND korb_zeit<?",
                            (self.uhr() - PAPIERKORB_TAGE * 86400,))
            self._weg_entfernen()
            return self._c.execute("DELETE FROM nachricht WHERE zeit<?",
                                   (self.uhr() - int(tage) * 86400,)).rowcount

    # ---- Zweiter Server (chat_abgleich.py) ----
    def sprung(self) -> None:
        """Dieser Server wird aktiv: Der Stand liegt danach sicher über dem, was die Apps vom anderen kennen"""
        with self._lock:
            self._c.execute("UPDATE meta SET wert=wert+1000 WHERE schluessel='stand'")

    def auszug(self, seit: int, grenze: int = 500, bestaetigt: bool = False) -> dict:
        """Alles mit höherem Stand für den anderen Server. bestaetigt: Er hat alles bis `seit` und stellt Nachrichten
        nach draußen zu (nur der Hauptserver hat den Rand-Proxy)."""
        with self._lock:
            if bestaetigt:
                self._c.execute("DELETE FROM ausgang WHERE id IN (SELECT id FROM nachricht WHERE stand<=?)", (int(seit),))
            rows = self._c.execute("SELECT *, id IN (SELECT id FROM ausgang) AS wartet FROM nachricht WHERE stand>? ORDER BY stand LIMIT ?",
                                   (int(seit), grenze + 1)).fetchall()
            mehr, rows = len(rows) > grenze, rows[:grenze]
            r = self._c.execute("SELECT seq FROM sqlite_sequence WHERE name='nachricht'").fetchone()
            return {"kennung": self.datei_kennung(), "stand": rows[-1]["stand"] if mehr else self._stand(), "mehr": mehr, "hoechste": r[0] if r else 0,
                    "nachrichten": [{k: x[k] for k in x.keys() if k != "stand"} for x in rows],
                    "loeschungen": [list(x) for x in self._c.execute("SELECT nr,mit,korb_bis,korb_zeit,weg_bis,geaendert FROM loeschung")],
                    "gruppen": [list(x) for x in self._c.execute("SELECT id,name,mitglieder,geaendert FROM gruppe")],
                    "merker": {x[0]: x[1] for x in self._c.execute("SELECT schluessel,wert FROM meta WHERE schluessel LIKE 'jabber:%'")}}

    def datei_kennung(self) -> int:
        """Zufallszahl dieser Datei: Hat der andere Server eine neue, holt man dort wieder alles"""
        return self._c.execute("SELECT wert FROM meta WHERE schluessel='kennung'").fetchone()[0]

    def partner_stand(self) -> tuple[int, int]:
        """(Kennung der Datei am anderen Server, bis zu welchem Stand sie hier übernommen ist)"""
        with self._lock:
            d = dict(self._c.execute("SELECT schluessel,wert FROM meta WHERE schluessel IN ('partner','partner_stand')").fetchall())
        return d.get("partner", 0), d.get("partner_stand", 0)

    def uebernehmen(self, a: dict, haupt: bool, tage: int) -> tuple[set, bool]:
        """Auszug des anderen Servers einarbeiten: ganz oder gar nicht. Ergebnis: (betroffene Nummern, neue Nachricht nach draußen)"""
        wer, hinaus, refs = set(), False, []
        frueher = lambda x, y: min((z for z in (x, y) if z is not None), default=None)  # noqa: E731
        with self._lock:
            self._c.execute("BEGIN IMMEDIATE")
            try:
                self._c.execute("UPDATE meta SET wert=MAX(wert,?) WHERE schluessel='stand'", (int(a["stand"]),))
                self._hoechste_id(int(a["hoechste"]))
                neu = 0
                for n in a["nachrichten"]:
                    ich = self._c.execute("SELECT * FROM nachricht WHERE id=?", (int(n["id"]),)).fetchone()
                    if ich and (ich["zeit"], ich["text"]) != (n["zeit"], n["text"]):
                        # zwei verschiedene Nachrichten, zum Beispiel aus der Zeit vor dem Koppeln: Die des Hauptservers behält die id
                        if haupt:
                            continue          # der andere gibt seiner eine neue und schickt sie noch einmal
                        nr = self._neue_id()
                        self._c.execute("UPDATE nachricht SET id=?, stand=? WHERE id=?", (nr, self._neuer_stand(), ich["id"]))
                        self._hoechste_id(nr)
                        self._c.execute("UPDATE ausgang SET id=? WHERE id=?", (nr, ich["id"]))
                        for x in self._c.execute("SELECT id FROM nachricht WHERE ref=?", (ich["id"],)).fetchall() if ich["an_art"] == "grp" else ():
                            self._c.execute("UPDATE nachricht SET ref=?, stand=? WHERE id=?", (nr, self._neuer_stand(), x["id"]))
                        wer |= {ich["von"], ich["an"]}
                        ich = None
                    if not ich:
                        if n["zeit"] < self.uhr() - tage * 86400:
                            continue
                        self._c.execute(
                            "INSERT INTO nachricht(id,von_art,von,an_art,an,text,zeit,zugestellt,gelesen,fehler,eigene,umn,stand,autor,ref) "
                            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                            (int(n["id"]), _art(n["von"]), n["von"], _art(n["an"]), n["an"], n["text"], n["zeit"], n["zugestellt"],
                             n["gelesen"], n["fehler"], n["eigene"], int(n["umn"]), self._neuer_stand(), n.get("autor"), n.get("ref")))
                        neu += 1
                        if haupt and n["wartet"]:
                            self._c.execute("INSERT OR IGNORE INTO ausgang(id) VALUES(?)", (int(n["id"]),))
                            hinaus = True
                        wer |= {n["von"], n["an"]}
                        continue
                    z = frueher(ich["zugestellt"], n["zugestellt"])
                    g = frueher(ich["gelesen"], n["gelesen"])
                    x = n if int(n["umn"]) > ich["umn"] else ich
                    autor = (n.get("autor") if x is n else ich["autor"]) or ich["autor"] or n.get("autor")
                    ref = ich["ref"] if haupt or not n.get("ref") else n["ref"]
                    werte = (z, g, None if z else ich["fehler"] or n["fehler"], ich["eigene"] or n["eigene"], x["von"], x["an"], x["umn"], autor, ref)
                    if werte != tuple(ich[k] for k in ("zugestellt", "gelesen", "fehler", "eigene", "von", "an", "umn", "autor", "ref")):
                        self._c.execute("UPDATE nachricht SET zugestellt=?,gelesen=?,fehler=?,eigene=?,von=?,an=?,umn=?,autor=?,ref=?,stand=? WHERE id=?",
                                        (*werte, self._neuer_stand(), ich["id"]))
                        wer |= {x["von"], x["an"]} | ({autor} if autor else set())
                        refs.append(ref)
                self._nachziehen(refs)
                for id_, name, mitglieder, wann in a.get("gruppen", []):
                    ich = self._c.execute("SELECT * FROM gruppe WHERE id=?", (id_,)).fetchone()
                    if ich and (wann < ich["geaendert"] or wann == ich["geaendert"] and (haupt or (name, mitglieder) == (ich["name"], ich["mitglieder"]))):
                        continue
                    self._c.execute("INSERT OR REPLACE INTO gruppe(id,name,mitglieder,geaendert) VALUES(?,?,?,?)", (id_, name, mitglieder, wann))
                    self._neuer_stand()
                    wer |= set(json.loads(mitglieder)) | set(json.loads(ich["mitglieder"]) if ich else ())
                for nr, mit, korb, korb_zeit, weg, wann in a["loeschungen"]:
                    ich = self._c.execute("SELECT * FROM loeschung WHERE nr=? AND mit=?", (nr, mit)).fetchone()
                    alt = (ich["korb_bis"], ich["korb_zeit"], ich["weg_bis"], ich["geaendert"]) if ich else None
                    seins = not ich or wann > ich["geaendert"] or wann == ich["geaendert"] and not haupt
                    w = max(weg, ich["weg_bis"] if ich else 0)
                    jetzt = (korb, korb_zeit, w, wann) if seins else (alt[0], alt[1], w, alt[3])
                    if jetzt != alt:
                        self._c.execute("INSERT OR REPLACE INTO loeschung(nr,mit,korb_bis,korb_zeit,weg_bis,geaendert) VALUES(?,?,?,?,?,?)",
                                        (nr, mit, *jetzt))
                        self._neuer_stand()
                        wer.add(nr)
                        neu += 1
                for k, v in a["merker"].items():
                    if k.startswith("jabber:"):
                        self._c.execute("INSERT INTO meta VALUES(?,?) ON CONFLICT(schluessel) DO UPDATE SET wert=MAX(wert,excluded.wert)", (k, int(v)))
                if neu:
                    self._weg_entfernen()
                for k, v in (("partner", a["kennung"]), ("partner_stand", a["stand"])):
                    self._c.execute("INSERT OR REPLACE INTO meta VALUES(?,?)", (k, int(v)))
                self._c.execute("COMMIT")
            except BaseException:
                self._c.execute("ROLLBACK")
                raise
        return {x for x in wer if ist_nummer(x)}, hinaus
