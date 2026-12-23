"""
Einstellungen von telrise in einer SQLite-Datenbank: <VM_CONFIG_DIR>/telrise.db

Die früheren JSON-Dateien sind Dokumente in der Tabelle "dokument" (Name = Dateiname ohne .json, Inhalt = JSON).
Beim Öffnen wird jede Datei übernommen, deren Name noch nicht in der Tabelle steht. Die Dateien bleiben als
Sicherung liegen und werden danach nicht mehr gelesen. Eine kaputte Datei bleibt unverändert, wird in der
Oberfläche gemeldet (problems) und beim nächsten Start wieder versucht. Bis dahin lehnt put() ihr Dokument ab, damit
keine Vorgaben gespeichert werden.

Nur telrise schreibt in die Datenbank.

Zurück zu einer älteren Fassung von telrise:
    python3 db.py --export <VM_CONFIG_DIR> <Zielordner>      schreibt alle Dokumente wieder als <name>.json
Vor einem erneuten Umstieg telrise.db* löschen, sonst gilt der alte Stand aus der Datenbank.

Übergang von cme-web (bis 1.0): cme-web.db wird beim ersten Start zu telrise.db, Dokumente cme-<x> zu telrise-<x>
(uebergang, Db._dokumente_umbenennen). Zurück zu cme-web geht danach nur über --export und die alten Namen.
"""

import copy
import json
import os
import sqlite3
import sys
import threading
import time
from pathlib import Path

DATEI = "telrise.db"
VERSION = 13                # höchster Stand, den diese Fassung kennt
VERSION_CME = 1             # reicht für den Betrieb mit der CME, siehe Db.anlage
NAMEN = ("telrise-acme", "telrise-apps", "telrise-conf", "telrise-jitsi", "telrise-phoneapp", "telrise-phoneapp-creds",
         "telrise-phoneapp-mobile", "telrise-queues", "telrise-recording", "telrise-sharedline", "telrise-sharedline-apps",
         "telrise-users", "telrise-voicemail", "phonebook", "phonecfg")

# Übergang von cme-web (bis 1.0): alte Dateinamen im Konfigurationsordner -> neue (nur, solange die neue fehlt)
UEBERGANG_DATEIEN = (("cme-web.db", DATEI), ("cme-chat.db", "telrise-chat.db"),
                     ("cme-recording.json", "telrise-recording.json"))


def uebergang(cfgdir: Path) -> list[str]:
    """Benennt Dateien aus cme-web um (SQLite samt -wal/-shm). Gibt die alten Namen zurück."""
    d = Path(cfgdir)
    erledigt = []
    for alt, neu in UEBERGANG_DATEIEN:
        if (d / alt).exists() and not (d / neu).exists():
            for x in ("-wal", "-shm", ""):          # die Hauptdatei zuletzt: erst dann gilt die neue als vorhanden
                if (d / f"{alt}{x}").exists():
                    os.replace(d / f"{alt}{x}", d / f"{neu}{x}")
            erledigt.append(alt)
    if erledigt:
        print(f"Übergang: umbenannt {', '.join(erledigt)}", flush=True)
    return erledigt


def _alter_name(name: str) -> str | None:
    """Name eines Dokuments in cme-web (telrise-users -> cme-users), sonst None"""
    return "cme-" + name[len("telrise-"):] if name.startswith("telrise-") else None


# Schritte von user_version n nach n+1
SCHEMA = [
    ["""CREATE TABLE IF NOT EXISTS dokument (
        name   TEXT PRIMARY KEY,
        inhalt TEXT NOT NULL,
        stand  TEXT NOT NULL
    )"""],
    # Betrieb ohne CME (anlage_asterisk.py)
    ["""CREATE TABLE IF NOT EXISTS standort (
        id             INTEGER PRIMARY KEY,
        name           TEXT NOT NULL,
        vorwahl        TEXT NOT NULL DEFAULT '',      -- ohne führende 0, z. B. 3027
        notruf_leitung INTEGER
    )""", """CREATE TABLE IF NOT EXISTS anschluss (
        nummer   TEXT PRIMARY KEY,
        name     TEXT NOT NULL,
        standort INTEGER NOT NULL REFERENCES standort(id),
        abgehend TEXT                                 -- Rufnummer (e164), unter der er nach draußen anruft
    )""", """CREATE TABLE IF NOT EXISTS gruppe (
        nummer     TEXT PRIMARY KEY,
        name       TEXT NOT NULL,
        mitglieder TEXT NOT NULL,                     -- JSON-Liste von Anschlüssen
        sekunden   INTEGER NOT NULL DEFAULT 30
    )""", """CREATE TABLE IF NOT EXISTS rufnummer (
        e164    TEXT PRIMARY KEY,
        leitung INTEGER NOT NULL,
        ziel    TEXT NOT NULL                         -- Anschluss oder Gruppe
    )""", "INSERT OR IGNORE INTO standort (id, name) VALUES (1, 'Zentrale')"],
    # Leitungen nach draußen
    ["""CREATE TABLE IF NOT EXISTS leitung (
        id           INTEGER PRIMARY KEY,
        name         TEXT NOT NULL,
        art          TEXT NOT NULL,                   -- provider | fritzbox | sip | trunk
        standort     INTEGER NOT NULL REFERENCES standort(id),
        host         TEXT NOT NULL,
        port         INTEGER NOT NULL,
        transport    TEXT NOT NULL,                   -- udp | tcp | tls
        benutzer     TEXT NOT NULL DEFAULT '',
        kennwort     BLOB,                            -- verschlüsselt, siehe geheim.py
        anmelden     INTEGER NOT NULL DEFAULT 1,      -- 0: feste Adresse
        format       TEXT NOT NULL,                   -- e164 (+49…) | ohneplus (49…) | national (0…)
        gerufen      TEXT NOT NULL,                   -- wo die gerufene Nummer steht: ruri | to | fest
        absender     TEXT NOT NULL,                   -- wo die eigene Nummer steht: from | pai | konto
        ausland      INTEGER NOT NULL DEFAULT 0,
        minuten      INTEGER NOT NULL DEFAULT 120,    -- je Tag, abgehend
        gleichzeitig INTEGER NOT NULL DEFAULT 2
    )"""],
    # Voicemail
    ["""CREATE TABLE IF NOT EXISTS postfach (
        nummer        TEXT PRIMARY KEY,               -- Anschluss oder Gruppe
        eingeschaltet INTEGER NOT NULL DEFAULT 1,
        pin           TEXT NOT NULL,                  -- gilt, bis jemand sie am Telefon ändert (secret.conf im Spool)
        sekunden      INTEGER NOT NULL DEFAULT 25,    -- Klingelzeit, nur Anschluss
        email         TEXT NOT NULL DEFAULT ''
    )"""],
    # Ansagemenüs
    ["""CREATE TABLE IF NOT EXISTS menue (
        id     INTEGER PRIMARY KEY AUTOINCREMENT,     -- nie wieder vergeben: sounds/menue-<id>.wav gehört zu genau einem Menü
        nummer TEXT NOT NULL UNIQUE,
        name   TEXT NOT NULL,
        inhalt TEXT NOT NULL                          -- JSON: timeout, repeats, direct, keys, on_timeout, on_invalid, tts,
                                                      -- erzeugt (tts, aus dem die Ansage entstand)
    )"""],
    # Konferenzräume
    ["""CREATE TABLE IF NOT EXISTS konferenz (
        id     INTEGER PRIMARY KEY AUTOINCREMENT,
        nummer TEXT NOT NULL UNIQUE,
        name   TEXT NOT NULL,
        inhalt TEXT NOT NULL                          -- JSON: pin, mpin, max, music ("default" oder ""), announce
    )"""],
    # Standort-Proxy (standort_proxy.py): Kamailio am Standort, Tunnel zur Zentrale
    ["ALTER TABLE standort ADD COLUMN proxy INTEGER NOT NULL DEFAULT 0",
     "ALTER TABLE standort ADD COLUMN wg_ip TEXT",
     "ALTER TABLE standort ADD COLUMN wg_pub TEXT",
     "ALTER TABLE standort ADD COLUMN token_hash TEXT",         # sha256 des Tokens, der Token selbst nirgends
     "ALTER TABLE standort ADD COLUMN gekoppelt TEXT",
     "ALTER TABLE standort ADD COLUMN zuletzt TEXT"],
    # Kopplung eines Standort-Proxys mit Einmalcode (standort_proxy.kopplung_erzeugen, T2)
    ["ALTER TABLE standort ADD COLUMN kopplung_hash TEXT",      # sha256 des Codes, der Code selbst nirgends
     "ALTER TABLE standort ADD COLUMN kopplung_bis REAL"],      # Epoche, danach ungültig
    # „Zentrale verbindet“: Adresse des Proxys (host[:port], NULL = der Proxy verbindet sich wie in T2) und der
    # öffentliche vorläufige Schlüssel aus dem offenen Code (standort_proxy.vorlaeufig_pub; der Code selbst nirgends)
    ["ALTER TABLE standort ADD COLUMN proxy_adresse TEXT",
     "ALTER TABLE standort ADD COLUMN kopplung_pub TEXT"],
    # Stand 10. Fax ohne CME (fax_anlage.py): Faxnummern im Nummernraum der Anlage, T.38 je Leitung
    ["""CREATE TABLE IF NOT EXISTS fax (
        nummer   TEXT PRIMARY KEY,
        name     TEXT NOT NULL,
        mail     TEXT NOT NULL DEFAULT '',             -- Empfangene Faxe gehen als PDF dorthin
        abgehend TEXT                                  -- Rufnummer (e164), unter der gesendet wird; leer: kein Versand
    )""",
     "ALTER TABLE leitung ADD COLUMN t38 INTEGER NOT NULL DEFAULT 0"],
    # Stand 11. Kurznummern (kurznummer.py): interne Zweitnummer einer Rufnummer, NULL = keine
    ["ALTER TABLE rufnummer ADD COLUMN kurz TEXT"],
    # Stand 12. Rufnummer am Anschluss statt Kurznummer: kurz bleibt ungenutzt (Zurück auf 11 geht), ein Anschluss, auf den
    # genau eine Rufnummer zeigt, bekommt sie als eigene (abgehend)
    ["UPDATE rufnummer SET kurz = NULL",
     "UPDATE anschluss SET abgehend = (SELECT e164 FROM rufnummer r WHERE r.ziel = anschluss.nummer) "
     "WHERE abgehend IS NULL AND (SELECT count(*) FROM rufnummer r WHERE r.ziel = anschluss.nummer) = 1"],
    # Stand 13. Rand-Proxy (R1): Standortart (standort | rand, höchstens ein Rand), Leitungen mit Mehrfachanmeldung beim Anbieter,
    # „Ersatz Zentrale“ und „Reserve“, Rufnummern mit Ersatzziel im Notbetrieb des Rands (nur ein Anschluss)
    ["ALTER TABLE standort ADD COLUMN art TEXT NOT NULL DEFAULT 'standort'",
     "ALTER TABLE leitung ADD COLUMN mehrfach INTEGER NOT NULL DEFAULT 0",
     "ALTER TABLE leitung ADD COLUMN ersatz INTEGER NOT NULL DEFAULT 0",
     "ALTER TABLE leitung ADD COLUMN reserve INTEGER NOT NULL DEFAULT 0",
     "ALTER TABLE rufnummer ADD COLUMN notbetrieb_an TEXT",
     # T.38 ab jetzt ab Werk an: Kann die Gegenseite es nicht, geht das Fax als Ton weiter (vorher brach es ab)
     "UPDATE leitung SET t38 = 1"],
]


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


class KaputteDatei(OSError, ValueError):
    """Einstellungen aus einer unlesbaren JSON-Datei. Beide Basisklassen, weil die Module bisher diese abfingen."""


class Db:
    sperre = None             # redundanz.Redundanz.sperre_db

    def __init__(self, cfgdir: Path):
        self.dir = Path(cfgdir)
        self.path = self.dir / DATEI
        self.import_errors: list[str] = []
        self._local = threading.local()     # eine Verbindung je Thread
        self._lock = threading.Lock()
        self._ready = False
        self._later = ""                    # warum die Datenbank noch nicht angelegt werden konnte
        self._prepare()

    def _writable(self) -> bool:
        return os.access(self.dir, os.W_OK)

    def _prepare(self) -> bool:
        """Datenbank anlegen und Dateien übernehmen. False, solange das nicht geht: Bei einer Neuinstallation gibt erst
        der Asterisk-Container den Ordner frei, telrise kann früher starten; oder das Volume ist voll."""
        if self._ready:
            return True
        with self._lock:
            if self._ready:
                return True
            try:
                if self.dir.is_dir() and self._writable():
                    uebergang(self.dir)
                if not self.path.exists():
                    self.dir.mkdir(parents=True, exist_ok=True)
                    if not self._writable():
                        raise PermissionError(f"{self.dir} ist nicht beschreibbar.")
                    # gleich mit 0600 anlegen, -wal und -shm übernehmen die Rechte
                    os.close(os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600))
            except OSError as e:
                return self._not_yet(e)
            os.chmod(self.path, 0o600)
            c = self._conn()
            v = c.execute("PRAGMA user_version").fetchone()[0]
            if v > VERSION:
                raise RuntimeError(f"{self.path} stammt von einer neueren Fassung von telrise "
                                   f"(Stand {v}, diese kennt {VERSION}).")
            try:
                c.execute("PRAGMA journal_mode = WAL")
                self._import(c, v)
            except sqlite3.OperationalError as e:
                if v:           # die Datenbank gilt schon, dann nie mehr auf die alten Dateien ausweichen
                    raise
                # halb angelegt und nie gültig gewesen: wegräumen, der nächste Zugriff fängt neu an
                c.close()
                self._local.conn = None
                for x in ("", "-wal", "-shm"):
                    Path(f"{self.path}{x}").unlink(missing_ok=True)
                return self._not_yet(e)
            self._ready, self._later = True, ""
            return True

    def _not_yet(self, e: Exception) -> bool:
        if not self._later:
            print(f"Datenbank: noch nicht angelegt, telrise liest die JSON-Dateien ({e})", flush=True)
        self._later = str(e)
        return False

    def _import(self, c: sqlite3.Connection, version: int) -> None:
        """Tabellen anlegen und fehlende Dokumente übernehmen, ganz oder gar nicht"""
        self.import_errors = []
        if version:
            self._dokumente_umbenennen(c)
            self._musik_umbenennen(c)
        have = {r["name"] for r in c.execute("SELECT name FROM dokument")} if version else set()
        found = {}
        for name in NAMEN:
            f = self.dir / f"{name}.json"
            if not f.exists() and _alter_name(name):
                f = self.dir / f"{_alter_name(name)}.json"     # Dateien aus cme-web
            if name in have or not f.exists():
                continue
            try:
                found[name] = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError) as e:
                self.import_errors.append(f.name)
                print(f"Datenbank: {f.name} nicht übernommen, Datei bleibt liegen ({type(e).__name__}: {e})", flush=True)
        if version and not found:
            return
        c.execute("BEGIN IMMEDIATE")
        try:
            for schritt in SCHEMA[version:VERSION_CME]:
                for sql in schritt:
                    c.execute(sql)
            for name, value in found.items():
                self._insert(c, name, value)
            c.execute(f"PRAGMA user_version = {max(version, VERSION_CME)}")
            c.execute("COMMIT")
        except BaseException:
            if c.in_transaction:
                c.execute("ROLLBACK")
            raise
        if found:
            print(f"Datenbank: übernommen {', '.join(found)}", flush=True)

    @staticmethod
    def _dokumente_umbenennen(c: sqlite3.Connection) -> None:
        """Übergang von cme-web: Dokumente cme-<x> heißen telrise-<x> (gibt es das neue schon, bleibt das alte liegen)"""
        alt = [r["name"] for r in c.execute("SELECT name FROM dokument WHERE name LIKE 'cme-%'")]
        if not alt:
            return
        c.execute("BEGIN IMMEDIATE")
        try:
            c.execute("UPDATE OR IGNORE dokument SET name = 'telrise-' || substr(name, 5) WHERE name LIKE 'cme-%'")
            c.execute("COMMIT")
        except BaseException:
            if c.in_transaction:
                c.execute("ROLLBACK")
            raise
        print(f"Übergang: Dokumente umbenannt ({len(alt)})", flush=True)

    @staticmethod
    def _musik_umbenennen(c: sqlite3.Connection) -> None:
        """Übergang von cme-web: Wartemusik-Klassen cme-<id> heißen telrise-<id> (Konferenzräume, Jitsi-Warteraum)"""
        neu = []
        if c.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'konferenz'").fetchone():
            neu += [("konferenz", "inhalt", "id", r["id"], r["inhalt"], ("music",))
                    for r in c.execute("SELECT id, inhalt FROM konferenz WHERE inhalt LIKE '%cme-%'")]
        neu += [("dokument", "inhalt", "name", r["name"], r["inhalt"], ("moh", "wait_music"))
                for r in c.execute("SELECT name, inhalt FROM dokument WHERE name = 'telrise-jitsi' AND inhalt LIKE '%cme-%'")]
        for tabelle, spalte, schluessel, wert, text, felder in neu:
            d = json.loads(text)
            treffer = [f for f in felder if str(d.get(f) or "").startswith("cme-")]
            for f in treffer:
                d[f] = "telrise-" + d[f][4:]
            if treffer:
                c.execute(f"UPDATE {tabelle} SET {spalte} = ? WHERE {schluessel} = ?", (json.dumps(d), wert))

    def _insert(self, c: sqlite3.Connection, name: str, value) -> None:
        # OR IGNORE: ein zweiter Prozess kann schneller gewesen sein
        c.execute("INSERT OR IGNORE INTO dokument VALUES (?, ?, ?)", (name, json.dumps(value), _now()))

    def problems(self) -> list[str]:
        """Meldungen für die Oberfläche"""
        out = [str(self._broken(n[:-5])) for n in self.import_errors]
        if not self._prepare():
            out.append(f"Einstellungen lassen sich nicht speichern: {self._later}")
        return out

    def _broken(self, name: str) -> KaputteDatei | None:
        if f"{name}.json" not in self.import_errors:
            return None
        return KaputteDatei(f"{self.dir / name}.json ist unlesbar, die Einstellungen darin gelten nicht und lassen sich "
                            "nicht ändern. Datei reparieren (oder löschen, dann gelten die Vorgaben) und telrise neu starten.")

    def _conn(self) -> sqlite3.Connection:
        c = getattr(self._local, "conn", None)
        if c is None:
            c = sqlite3.connect(self.path, timeout=5, isolation_level=None)     # busy_timeout 5000
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA foreign_keys = ON")
            self._local.conn = c
        return c

    def connect(self) -> sqlite3.Connection:
        """Verbindung dieses Threads (Autocommit; mehrere Änderungen in BEGIN IMMEDIATE … COMMIT)"""
        if not self._prepare():
            raise OSError(f"Datenbank noch nicht angelegt: {self._later}")
        return self._conn()

    def anlage(self) -> sqlite3.Connection:
        """Verbindung mit den Tabellen für den Betrieb ohne CME. Sie entstehen erst hier, damit sich die Datenbank einer
        Anlage mit CME weiter mit der vorigen Fassung von telrise öffnen lässt."""
        c = self.connect()
        if c.execute("PRAGMA user_version").fetchone()[0] < VERSION:
            c.execute("BEGIN IMMEDIATE")
            try:
                for schritt in SCHEMA[c.execute("PRAGMA user_version").fetchone()[0]:]:
                    for sql in schritt:
                        c.execute(sql)
                c.execute(f"PRAGMA user_version = {VERSION}")
                c.execute("COMMIT")
            except BaseException:
                if c.in_transaction:
                    c.execute("ROLLBACK")
                raise
        return c

    def get(self, name: str, default, strict: bool = False):
        """Kopie des Dokuments oder der Vorgabe. strict: KaputteDatei statt der Vorgabe, wenn die alte Datei unlesbar
        ist – für alles, woraus Dateien für Asterisk entstehen."""
        ready = self._prepare()
        if strict and (e := self._broken(name)):
            raise e
        if not ready:
            try:
                return json.loads((self.dir / f"{name}.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return copy.deepcopy(default)
        r = self._conn().execute("SELECT inhalt FROM dokument WHERE name = ?", (name,)).fetchone()
        return copy.deepcopy(default) if r is None else json.loads(r["inhalt"])

    def put(self, name: str, value) -> None:
        if self.sperre:
            self.sperre(name)                 # Redundanz: Der Server in Bereitschaft nimmt keine Änderungen an
        text = json.dumps(value)
        c = self.connect()
        if e := self._broken(name):
            raise e
        c.execute(
            "INSERT INTO dokument VALUES (?, ?, ?) "
            "ON CONFLICT(name) DO UPDATE SET inhalt = excluded.inhalt, stand = excluded.stand", (name, text, _now()))


_dbs: dict[Path, Db] = {}
_dbs_lock = threading.Lock()


def open_db(cfgdir: Path) -> Db:
    """Je Ordner ein Objekt im Prozess"""
    key = Path(cfgdir).resolve()
    with _dbs_lock:
        if key not in _dbs:
            _dbs[key] = Db(key)
        return _dbs[key]


def problems() -> list[str]:
    """Meldungen aller geöffneten Datenbanken"""
    return [p for d in list(_dbs.values()) for p in d.problems()]


def export(cfgdir: Path, ziel: Path) -> list[str]:
    path = Path(cfgdir) / DATEI
    if not path.exists():
        raise SystemExit(f"{path} gibt es nicht.")
    c = sqlite3.connect(path, timeout=5)
    ziel = Path(ziel)
    ziel.mkdir(parents=True, exist_ok=True)
    names = []
    for name, text in c.execute("SELECT name, inhalt FROM dokument ORDER BY name"):
        tmp = ziel / f".{name}.json.tmp"
        tmp.unlink(missing_ok=True)
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT, 0o600), "w", encoding="utf-8") as f:
            f.write(json.dumps(json.loads(text), indent=1))
        tmp.replace(ziel / f"{name}.json")
        names.append(name)
    c.close()
    return names


if __name__ == "__main__":
    if len(sys.argv) != 4 or sys.argv[1] != "--export":
        raise SystemExit("Aufruf: python3 db.py --export <Konfigurationsordner> <Zielordner>")
    print("Geschrieben: " + ", ".join(export(Path(sys.argv[2]), Path(sys.argv[3]))))
