"""Test der Datenbank (db.py). Start: tests/run.sh test_db"""
import json, os, subprocess, sys, tempfile, threading
from pathlib import Path
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
import db


def check(cond, msg):
    print("✓" if cond else "✗", msg)
    assert cond, msg


cfg = Path(tempfile.mkdtemp())
(cfg / "telrise-users.json").write_text('{"users": {"a": {"numbers": ["21"]}}}')
(cfg / "telrise-queues.json").write_text('{"queues": [')                      # abgeschnitten
(cfg / "telrise-apps.json").write_bytes(b'{"ivrs": "\xff"}')                  # kein UTF-8
(cfg / "fremd.json").write_text('{"x": 1}')
d = db.Db(cfg)
check(d.get("telrise-users", {})["users"]["a"]["numbers"] == ["21"], "JSON übernommen")
check((cfg / "telrise-users.json").exists(), "Datei bleibt als Sicherung liegen")
check(sorted(d.import_errors) == ["telrise-apps.json", "telrise-queues.json"]
      and d.get("telrise-queues", {"x": 1}) == {"x": 1}, "kaputte Dateien gemeldet")
check((cfg / "telrise-queues.json").read_text() == '{"queues": [', "kaputte Datei unverändert")
check(d.get("fremd", None) is None, "fremde Datei bleibt draußen")
check(d.get("phonebook", None) is None, "fehlende Datei: Vorgabe")

d.put("telrise-users", {"users": {}})
(cfg / "telrise-users.json").write_text('{"users": {"alt": {}}}')
check(db.Db(cfg).get("telrise-users", None) == {"users": {}}, "zweiter Start übernimmt die alte Datei nicht noch einmal")
(cfg / "telrise-queues.json").write_text('{"queues": [{"id": 1}]}')
e = db.Db(cfg)
check(e.get("telrise-queues", {}) == {"queues": [{"id": 1}]} and e.import_errors == ["telrise-apps.json"],
      "reparierte Datei wird beim nächsten Start übernommen")

x = d.get("telrise-users", {}); x["users"]["b"] = {}
check(d.get("telrise-users", {}) == {"users": {}}, "get liefert eine Kopie")
vorgabe = {"a": []}
d.get("gibtsnicht", vorgabe)["a"].append(1)
check(vorgabe == {"a": []}, "auch die Vorgabe wird kopiert")
d.put("phonebook", {"entries": [{"name": "Jürgen Süß"}]})
check(d.get("phonebook", {})["entries"][0]["name"] == "Jürgen Süß", "Umlaute")
try:
    d.put("phonebook", {"entries": {1, 2}})
    check(False, "nicht speicherbarer Wert")
except TypeError:
    check(d.get("phonebook", {})["entries"][0]["name"] == "Jürgen Süß", "nicht speicherbarer Wert lässt den alten stehen")

for f in cfg.glob("telrise.db*"):
    check(oct(os.stat(f).st_mode)[-3:] == "600", f"Rechte 0600: {f.name}")
c = d.connect()
check(c.execute("PRAGMA foreign_keys").fetchone()[0] == 1 and c.execute("PRAGMA user_version").fetchone()[0] == 1
      and c.execute("SELECT stand FROM dokument WHERE name='phonebook'").fetchone()["stand"], "Verbindung für Tabellen")
check(db.open_db(cfg) is db.open_db(Path(str(cfg) + "/.")), "je Ordner ein Objekt")

# kaputte Datei: Vorgaben dürfen den Inhalt nicht ersetzen, sonst gälte die reparierte Datei nicht mehr
for what in (lambda: e.put("telrise-apps", {}), lambda: e.get("telrise-apps", {}, strict=True)):
    try:
        what()
        check(False, "kaputte Datei")
    except db.KaputteDatei as ex:
        check("telrise-apps.json" in str(ex) and isinstance(ex, OSError) and isinstance(ex, ValueError), "kaputte Datei: abgelehnt")
check(len(e.problems()) == 1 and "telrise-apps.json" in e.problems()[0], "Meldung für die Oberfläche")

# gleichzeitige Schreiber
fehler = []
def schreiben(i):
    try:
        for n in range(50):
            d.put(f"t{i}", {"n": n})
    except Exception as ex:  # noqa: BLE001
        fehler.append(ex)
ts = [threading.Thread(target=schreiben, args=(i,)) for i in range(8)]
[t.start() for t in ts]; [t.join() for t in ts]
check(not fehler and all(d.get(f"t{i}", {}) == {"n": 49} for i in range(8)), f"8 Threads gleichzeitig {fehler}")

# Datenbank der ersten Fassung: Tabellen kommen dazu, Einstellungen bleiben
import sqlite3
alt = Path(tempfile.mkdtemp())
v1 = sqlite3.connect(alt / "telrise.db")
v1.executescript("""CREATE TABLE dokument (name TEXT PRIMARY KEY, inhalt TEXT NOT NULL, stand TEXT NOT NULL);
    INSERT INTO dokument VALUES ('telrise-users', '{"users": {"a": {}}}', 'x'); PRAGMA user_version = 1""")
v1.close()
a1 = db.Db(alt)
check(a1.get("telrise-users", {}) == {"users": {"a": {}}}, "Stand 1: Einstellungen bleiben")
check([tuple(r) for r in a1.anlage().execute("SELECT id, name FROM standort")] == [(1, "Zentrale")]
      and a1.anlage().execute("PRAGMA user_version").fetchone()[0] == 13, "Stand 1 → 13: Tabellen und erster Standort")
a1.anlage().execute("UPDATE standort SET name = 'Büro'"); a1.anlage().commit()
check(db.Db(alt).anlage().execute("SELECT name FROM standort").fetchone()[0] == "Büro", "zweiter Start ändert nichts")
def ohne_rand(conn):
    """Zurück auf die Tabellen vor Stand 13 (Rand-Proxy: Standortart, Eigenschaften der Leitungen, Notbetrieb der Rufnummern)"""
    conn.execute("ALTER TABLE standort DROP COLUMN art")
    for spalte in ("mehrfach", "ersatz", "reserve"):
        conn.execute(f"ALTER TABLE leitung DROP COLUMN {spalte}")
    conn.execute("ALTER TABLE rufnummer DROP COLUMN notbetrieb_an")


def ohne_kurz(conn):
    """Zurück vor Stand 11 (Kurznummern)"""
    ohne_rand(conn)
    conn.execute("ALTER TABLE rufnummer DROP COLUMN kurz")


def ohne_fax(conn):
    """Zurück vor Stand 10 (Faxnummern, T.38 je Leitung)"""
    ohne_kurz(conn)
    conn.execute("DROP TABLE fax")
    conn.execute("ALTER TABLE leitung DROP COLUMN t38")


def ohne_adresse(conn):
    """Zurück auf die Tabelle standort vor Stand 9 (Adresse des Proxys, „Zentrale verbindet“)"""
    ohne_fax(conn)
    for spalte in ("proxy_adresse", "kopplung_pub"):
        conn.execute(f"ALTER TABLE standort DROP COLUMN {spalte}")


def ohne_kopplung(conn):
    """Zurück auf die Tabelle standort vor Stand 8 (Kopplungscode, Standort-Proxy T2)"""
    ohne_adresse(conn)
    for spalte in ("kopplung_hash", "kopplung_bis"):
        conn.execute(f"ALTER TABLE standort DROP COLUMN {spalte}")


def ohne_proxy(conn):
    """Zurück auf die Tabelle standort vor Stand 7 (die Spalten kamen mit dem Standort-Proxy)"""
    ohne_kopplung(conn)
    for spalte in ("proxy", "wg_ip", "wg_pub", "token_hash", "gekoppelt", "zuletzt"):
        conn.execute(f"ALTER TABLE standort DROP COLUMN {spalte}")


# Anlage ohne CME auf dem Stand vor den Postfächern
x3 = a1.anlage()
ohne_proxy(x3)
x3.execute("INSERT INTO anschluss (nummer, name, standort) VALUES ('21', 'Flur', 1)")
x3.execute("DROP TABLE postfach")
x3.execute("PRAGMA user_version = 3")
x3 = db.Db(alt).anlage()
check(x3.execute("PRAGMA user_version").fetchone()[0] == 13 and x3.execute("SELECT count(*) FROM postfach").fetchone()[0] == 0
      and x3.execute("SELECT name FROM anschluss").fetchone()[0] == "Flur", "Stand 3 → 13: Postfächer dazu, Daten bleiben")
x3.execute("INSERT INTO postfach (nummer, pin) VALUES ('21', '0471')")
check(tuple(x3.execute("SELECT * FROM postfach").fetchone()) == ("21", 1, "0471", 25, ""), "Vorgaben eines Postfachs")
# Stand 4 (vor den Ansagemenüs): Tabelle menue kommt dazu, Daten bleiben
x3.execute("DROP TABLE menue")
ohne_proxy(x3)
x3.execute("PRAGMA user_version = 4")
x4 = db.Db(alt).anlage()
check(x4.execute("PRAGMA user_version").fetchone()[0] == 13 and x4.execute("SELECT count(*) FROM menue").fetchone()[0] == 0
      and x4.execute("SELECT pin FROM postfach").fetchone()[0] == "0471" and x4.execute("SELECT name FROM anschluss").fetchone()[0] == "Flur",
      "Stand 4 → 13: Menüs dazu, Daten bleiben")
x4.execute("INSERT INTO menue (nummer, name, inhalt) VALUES ('200', 'Haupt', '{}')")
try:
    x4.execute("INSERT INTO menue (nummer, name, inhalt) VALUES ('200', 'Doppelt', '{}')")
    check(False, "Menü-Nummer doppelt")
except sqlite3.IntegrityError:
    check([tuple(r) for r in x4.execute("SELECT id, nummer FROM menue")] == [(1, "200")], "Menü-Nummer eindeutig, ID fortlaufend")
x4.execute("DELETE FROM menue")
x4.execute("INSERT INTO menue (nummer, name, inhalt) VALUES ('201', 'Neu', '{}')")
check(x4.execute("SELECT id FROM menue").fetchone()[0] == 2, "ID eines gelöschten Menüs wird nicht wieder vergeben")

# Stand 5 (vor den Konferenzräumen): Tabelle konferenz kommt dazu, Daten bleiben
check(x4.execute("PRAGMA user_version").fetchone()[0] == 13 and x4.execute("SELECT count(*) FROM konferenz").fetchone()[0] == 0,
      "frische Anlage: Stand 13 mit Tabelle konferenz")
x4.execute("DROP TABLE konferenz")
ohne_proxy(x4)
x4.execute("PRAGMA user_version = 5")
x5 = db.Db(alt).anlage()
check(x5.execute("PRAGMA user_version").fetchone()[0] == 13 and x5.execute("SELECT count(*) FROM konferenz").fetchone()[0] == 0
      and x5.execute("SELECT nummer FROM menue").fetchone()[0] == "201", "Stand 5 → 13: Räume dazu, Daten bleiben")
x5.execute("INSERT INTO konferenz (nummer, name, inhalt) VALUES ('300', 'Team', '{}')")
try:
    x5.execute("INSERT INTO konferenz (nummer, name, inhalt) VALUES ('300', 'Doppelt', '{}')")
    check(False, "Raum-Nummer doppelt")
except sqlite3.IntegrityError:
    check(True, "Raum-Nummer eindeutig")
x5.execute("DELETE FROM konferenz")
x5.execute("INSERT INTO konferenz (nummer, name, inhalt) VALUES ('301', 'Neu', '{}')")
check(x5.execute("SELECT id FROM konferenz").fetchone()[0] == 2, "ID eines gelöschten Raums wird nicht wieder vergeben")

# Stand 6 (vor dem Standort-Proxy): Spalten kommen dazu, der Standort bleibt, Vorgabe proxy = 0
x5.execute("UPDATE standort SET name = 'Lager'")
ohne_proxy(x5)
x5.execute("PRAGMA user_version = 6")
x6 = db.Db(alt).anlage()
check(x6.execute("PRAGMA user_version").fetchone()[0] == 13 and tuple(x6.execute("SELECT name, proxy, wg_ip, token_hash FROM standort").fetchone())
      == ("Lager", 0, None, None) and x6.execute("SELECT nummer FROM konferenz").fetchone()[0] == "301", "Stand 6 → 13: Proxy-Spalten dazu, Daten bleiben")

# Stand 7 (vor dem Kopplungscode): Spalten kommen dazu, der gekoppelte Proxy bleibt
x6.execute("UPDATE standort SET proxy = 1, wg_ip = '10.99.0.2'")
ohne_kopplung(x6)
x6.execute("PRAGMA user_version = 7")
x7 = db.Db(alt).anlage()
check(x7.execute("PRAGMA user_version").fetchone()[0] == 13
      and tuple(x7.execute("SELECT name, proxy, wg_ip, kopplung_hash, kopplung_bis FROM standort").fetchone())
      == ("Lager", 1, "10.99.0.2", None, None), "Stand 7 → 13: Kopplungsspalten dazu, Daten bleiben")

# Stand 8 (vor der Adresse des Proxys): Spalten kommen dazu, Kopplung und Code bleiben, Adresse NULL (Proxy verbindet)
x7.execute("UPDATE standort SET kopplung_hash = 'h', kopplung_bis = 5.0")
ohne_adresse(x7)
x7.execute("PRAGMA user_version = 8")
x8 = db.Db(alt).anlage()
check(x8.execute("PRAGMA user_version").fetchone()[0] == 13
      and tuple(x8.execute("SELECT name, proxy, wg_ip, kopplung_hash, kopplung_bis, proxy_adresse, kopplung_pub FROM standort").fetchone())
      == ("Lager", 1, "10.99.0.2", "h", 5.0, None, None), "Stand 8 → 13: Spalten proxy_adresse und kopplung_pub dazu, Daten bleiben")

# Stand 9 (vor den Faxnummern): Tabelle fax und Spalte leitung.t38 kommen dazu, Daten bleiben
x8.execute("UPDATE standort SET proxy_adresse = 'proxy.test'")
ohne_fax(x8)
x8.execute("PRAGMA user_version = 9")
x9 = db.Db(alt).anlage()
check(x9.execute("PRAGMA user_version").fetchone()[0] == 13 and x9.execute("SELECT count(*) FROM fax").fetchone()[0] == 0
      and x9.execute("SELECT proxy_adresse FROM standort").fetchone()[0] == "proxy.test"
      and "t38" in {r[1] for r in x9.execute("PRAGMA table_info(leitung)")}, "Stand 9 → 13: Tabelle fax und leitung.t38 dazu, Daten bleiben")

# Stand 10 (vor den Kurznummern): Spalte rufnummer.kurz kommt dazu, Rufnummern bleiben
x9.execute("INSERT INTO rufnummer (e164, leitung, ziel) VALUES ('+4930274191286', 1, '21')")
ohne_kurz(x9)
x9.execute("PRAGMA user_version = 10")
x10 = db.Db(alt).anlage()
check(x10.execute("PRAGMA user_version").fetchone()[0] == 13
      and tuple(x10.execute("SELECT e164, kurz FROM rufnummer").fetchone()) == ("+4930274191286", None),
      "Stand 10 → 13: Spalte rufnummer.kurz dazu, Rufnummern bleiben")

# Stand 11 (Kurznummern): Kurznummern geleert, Anschluss mit genau einer Rufnummer bekommt sie als abgehend
x10.execute("DELETE FROM anschluss")
x10.execute("INSERT INTO anschluss (nummer, name, standort) VALUES ('21', 'A', 1), ('22', 'B', 1), ('23', 'C', 1)")
x10.execute("UPDATE rufnummer SET kurz = '286'")
x10.execute("INSERT INTO rufnummer (e164, leitung, ziel) VALUES ('+4930274191222', 1, '22'), ('+4930274191223', 1, '22')")
x10.execute("UPDATE anschluss SET abgehend = '+4930274191286' WHERE nummer = '23'")
ohne_rand(x10)
x10.execute("PRAGMA user_version = 11")
x11 = db.Db(alt).anlage()
check(x11.execute("PRAGMA user_version").fetchone()[0] == 13
      and x11.execute("SELECT count(*) FROM rufnummer WHERE kurz IS NOT NULL").fetchone()[0] == 0
      and dict(x11.execute("SELECT nummer, abgehend FROM anschluss").fetchall())
      == {"21": "+4930274191286", "22": None, "23": "+4930274191286"},
      "Stand 11 → 13: kurz leer, eine Rufnummer → abgehend, zwei → nichts, vorhandenes abgehend bleibt")

# Stand 12 (vor dem Rand-Proxy): Standortart, Leitungseigenschaften, „Im Notbetrieb an“ kommen dazu, Daten bleiben
x11.execute("INSERT INTO leitung (name, art, standort, host, port, transport, format, gerufen, absender) "
            "VALUES ('Amt', 'provider', 1, 'sip.example.net', 5060, 'udp', 'e164', 'to', 'pai')")
ohne_rand(x11)
x11.execute("PRAGMA user_version = 12")
x12 = db.Db(alt).anlage()
check(x12.execute("PRAGMA user_version").fetchone()[0] == 13
      and tuple(x12.execute("SELECT name, proxy, proxy_adresse, art FROM standort").fetchone()) == ("Lager", 1, "proxy.test", "standort")
      and tuple(x12.execute("SELECT name, mehrfach, ersatz, reserve FROM leitung").fetchone()) == ("Amt", 0, 0, 0)
      and x12.execute("SELECT t38 FROM leitung").fetchone()[0] == 1
      and [tuple(r) for r in x12.execute("SELECT e164, ziel, notbetrieb_an FROM rufnummer ORDER BY e164")]
      == [("+4930274191222", "22", None), ("+4930274191223", "22", None), ("+4930274191286", "21", None)],
      "Stand 12 → 13: art = standort, Leitungen ohne Mehrfach/Ersatz/Reserve, notbetrieb_an NULL, Daten bleiben")

# Datenbank einer neueren Fassung nicht anfassen
neu = Path(tempfile.mkdtemp())
db.Db(neu).connect().execute("PRAGMA user_version = 99")
try:
    db.Db(neu)
    check(False, "neuere Datenbank")
except RuntimeError as ex:
    check("neuer" in str(ex), "neuere Datenbank wird abgelehnt")

# Ordner (noch) nicht beschreibbar, z. B. Volume erst nach dem Start freigegeben: läuft an, liest die JSON-Dateien
class Gesperrt(db.Db):
    zu = True
    def _writable(self):
        return not self.zu
sp = Path(tempfile.mkdtemp())
(sp / "telrise-users.json").write_text('{"users": {"a": {}}}')
g = Gesperrt(sp)
check(g.get("telrise-users", {}) == {"users": {"a": {}}} and g.get("telrise-conf", 7) == 7, "nicht beschreibbar: liest die Dateien")
try:
    g.put("telrise-users", {})
    check(False, "nicht beschreibbar: put")
except OSError:
    check(not (sp / "telrise.db").exists(), "nicht beschreibbar: Speichern meldet einen Fehler")
g.zu = False
g.put("telrise-conf", {"rooms": []})
check(g.get("telrise-users", {}) == {"users": {"a": {}}} and g.get("telrise-conf", None) == {"rooms": []},
      "danach beschreibbar: Dateien übernommen, Speichern geht")

# einzelnes Surrogat (gültiges JSON): darf den Start nicht verhindern
su = Path(tempfile.mkdtemp())
(su / "telrise-users.json").write_text('{"n": "\\ud83d"}')
(su / "phonebook.json").write_text('{"entries": []}')
check(db.Db(su).get("telrise-users", {}) == {"n": "\ud83d"} and db.Db(su).get("phonebook", None) == {"entries": []}, "einzelnes Surrogat")
check(db.export(su, su / "x") and json.loads((su / "x" / "telrise-users.json").read_text()) == {"n": "\ud83d"}, "… auch im Export")

# Volume voll beim Umstieg: läuft mit den Dateien weiter, übernimmt später alles oder nichts
import sqlite3
class Voll(db.Db):
    voll = True
    def _insert(self, c, name, value):
        if self.voll and name == "phonebook":
            raise sqlite3.OperationalError("database or disk is full")
        super()._insert(c, name, value)
vo = Path(tempfile.mkdtemp())
(vo / "telrise-users.json").write_text('{"users": {}}'); (vo / "phonebook.json").write_text('{"entries": [1]}')
v = Voll(vo)
check(v.get("phonebook", {}) == {"entries": [1]} and v.get("telrise-users", {}) == {"users": {}}, "Volume voll: liest die Dateien")
try:
    v.put("telrise-users", {"neu": 1}); check(False, "Volume voll: put")
except OSError:
    check(v.problems() != [], "Volume voll: Speichern abgelehnt, Meldung in der Oberfläche")
v.voll = False
check(v.get("phonebook", {}) == {"entries": [1]} and v.import_errors == [] and v.problems() == [], "danach übernommen")

# Rückweg
ziel = Path(tempfile.mkdtemp()) / "zurueck"
def export(*a):
    return subprocess.run([sys.executable, ROOT + "/db.py", "--export", *map(str, a)], capture_output=True, text=True)
r = export(cfg, ziel)
check(r.returncode == 0, f"Export {r.stderr}")
check(all(json.loads((ziel / f"{n}.json").read_text()) == d.get(n, None) for n in ("telrise-users", "phonebook", "telrise-queues"))
      and not (ziel / "telrise-acme.json").exists(), "exportierte Dateien gleich dem Inhalt")
check(oct(os.stat(ziel / "telrise-users.json").st_mode)[-3:] == "600", "Export nur für telrise lesbar")
leer = Path(tempfile.mkdtemp())
check(export(leer, ziel).returncode != 0 and not (leer / "telrise.db").exists(), "Export ohne Datenbank: Fehler, nichts angelegt")

# Die Tabellen für den Betrieb ohne CME kommen erst, wenn ihn jemand benutzt: Mit der CME muss die vorige Fassung von
# telrise die Datenbank weiter öffnen können (sie lehnt Stände über 1 ab)
alt = Path(tempfile.mkdtemp())
(alt / "telrise-users.json").write_text('{"users": {}}')
x = db.Db(alt)
stand = lambda: x.connect().execute("PRAGMA user_version").fetchone()[0]
check(stand() == 1, "Betrieb mit CME: Stand bleibt 1")
check(x.anlage().execute("SELECT name FROM standort").fetchone()[0] == "Zentrale" and stand() == 13, "Betrieb ohne CME: Tabellen da")
x.put("telrise-conf", {"a": 1})
y = db.Db(alt)
check(y.get("telrise-conf", {}) == {"a": 1} and y.anlage().execute("SELECT count(*) FROM standort").fetchone()[0] == 1 and stand() == 13,
      "erneutes Öffnen ändert nichts")
print("alles ok")
