# Eigenständiger Betrieb (Teilprojekt 2) – Umsetzungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** telrise läuft wahlweise mit der CME (wie heute) oder mit Asterisk als eigener Anlage und telefoniert dann über Provider, Fritz!Box oder TK-Anlage nach draußen.

**Architecture:** `ANLAGE=cme|asterisk` (Standard `cme`) wählt den Treiber. Eine SQLite-Datenbank ersetzt die JSON-Dateien von telrise. Im Betrieb `asterisk` erzeugt telrise daraus Wählplan und Leitungen, Asterisk steht hinter Kamailio an der Stelle der CME, wie im Versuch erprobt.

**Tech Stack:** Python 3.12 (Flask, sqlite3, cryptography/Fernet), Asterisk 20 (PJSIP), Kamailio, rtpengine, Docker Compose

**Spec:** `docs/superpowers/specs/2026-12-12-eigenstaendige-anlage-design.md` (Abschnitte 4, 5, 11.2) und `docs/superpowers/specs/2026-12-12-versuch-ohne-cme-bericht.md`. Vorlagen: Branch `versuch-ohne-cme`, Ordner `versuch/`.

## Abschnitte

| Abschnitt | Aufgaben | Ergebnis |
|---|---|---|
| A Unterbau | 1–4 | Max' Anlage läuft mit Datenbank und CME-Treiber wie vorher |
| B Anlage intern | 5–9 | Testanlage ohne CME: Nummern und Geräte in telrise, Halten, Übernehmen, `*8` |
| C Leitungen | 10–13 | Testanlage telefoniert extern |

Nach A wird auf der echten Anlage getestet, bevor B beginnt. B und C ändern am Betrieb `cme` nichts.

## Global Constraints

- Ohne `ANLAGE` oder mit `ANLAGE=cme` ändert sich nichts am Verhalten: gleiche Befehle an die CME, gleiche Dateien für Kamailio, Asterisk, Recorder und push-relay.
- Nur telrise schreibt in die Datenbank.
- Zugangsdaten von Leitungen liegen verschlüsselt in der Datenbank, der Schlüssel als Datei daneben, nicht in der Datenbank. Die API gibt sie nie zurück.
- `.github/workflows` nicht anfassen. Es gibt keine neuen Images, `telrise-voicemail` bekommt den zweiten Betrieb.
- Keine Passwörter oder E-Mail-Adressen in Code, Befehle, Commits. Zugangsdaten von Leitungen trägt nur Max in der Oberfläche ein.
- Push auf `main` startet Max' Anlage neu: jedes Mal vorher fragen, nie während eines Gesprächs.
- **110 und 112 nie an eine echte Leitung wählen**, auch nicht kurz. Geprüft wird nur gegen das simulierte Amt.
- Für Leitungstests nie die sipgate-Anmeldung benutzen, an der die CME hängt. Sie nähme ihr die Anrufe weg.
- Keine Container unter den Namen `cme-*` von Hand starten. Die Testanlage heißt `anlage-*`.
- UI-Texte, Logs, Commits deutsch. Commits enden mit `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Arbeit auf dem Branch `eigenstaendiger-betrieb`.

## Festlegungen dieses Plans

1. **Datenbank in zwei Teilen:** Die vorhandenen JSON-Inhalte wandern als Dokumente in eine Tabelle `dokument`, ihre Struktur bleibt. Nur die neuen Daten (Anschlüsse, Rufnummern, Gruppen, Leitungen, Standorte) bekommen eigene Tabellen. Das hält den Umbau an der laufenden Anlage klein.
2. **Ein Anschluss ist eine interne Nummer.** Benutzer bekommen Anschlüsse wie heute im Tab Benutzer zugeordnet.
3. **Geräte** aller Art (Apps, Gigaset, Tischtelefone) sind die heutigen „Mobilgeräte“ mit einem zusätzlichen Feld `art`. Kamailio prüft ihre Anmeldung wie bisher.
4. **Amtswahl:** Die abgehende Rufnummer eines Anschlusses bestimmt die Leitung. Weitere Regeln gibt es nicht.
5. **SIP-Adressen von außen** (`name@domain`) sind im Betrieb `asterisk` abgeschaltet. Unbekannte Anrufer aus dem Internet kämen sonst in denselben Wählplan wie die Geräte. Sie folgen mit Teilprojekt 3.

**Nicht in diesem Plan, sondern in Teilprojekt 3:** Voicemail, IVR, Konferenzen und Aufzeichnung im Betrieb `asterisk`, Installationsskript, Assistent, endgültige Ports, Sicherung der Datenbank. **Teilprojekt 4:** Notruf vom Standort-Proxy bei Internetausfall.

## Review Focus

- **Kaputte oder halb geschriebene JSON-Datei beim Umstieg:** Die übrigen werden übernommen, die kaputte bleibt liegen und wird gemeldet, nichts wird überschrieben (Aufgabe 2).
- **Schlüsseldatei fehlt** (Umzug, Wiederherstellung): telrise startet, die Leitung zeigt „Kennwort neu eingeben“ (Aufgabe 10).
- **Interner Anrufer wählt die externe Nummer eines eigenen Anschlusses:** bleibt intern, belegt keine Leitung (Aufgabe 11).
- **Fremder schickt ein INVITE direkt an Asterisk:** wird abgelehnt, kein Weg nach draußen (Aufgabe 11).
- **Asterisk startet neu, während ein Gespräch gehalten ist:** Die Mitteilung „Übernehmen“ verschwindet, `*8` findet nichts Altes (Aufgabe 8).

## Dateien

| Datei | Aufgabe |
|---|---|
| `db.py` (neu) | SQLite: Dokumente, Übernahme der JSON-Dateien, Rückweg `--export` |
| `anlage.py` (neu) | Auswahl und Schnittstelle der Treiber, `CmeAnlage` |
| `anlage_asterisk.py` (neu) | `AsteriskAnlage`: Daten, API, Dateien schreiben, Asterisk neu laden |
| `waehlplan.py` (neu) | reine Funktionen: Daten → Texte für Asterisk |
| `ami.py` (neu) | AMI-Verbindung mit Ereignissen |
| `halten.py` (neu) | gehaltene Gespräche aus AMI-Ereignissen |
| `static/anlage.js` (neu) | Tab „Anlage“ |
| `asterisk/etc-anlage/` (neu) | Vorlagen, die im Betrieb `asterisk` die aus `etc/` ersetzen |
| `docker-compose.anlage.yml` (neu) | Stack der Testanlage |
| `tests/run.sh`, `tests/Dockerfile` (neu) | alle Python-Tests im Container |
| `tests/anlage/` (neu) | Test-Telefone, Szenarien, simuliertes Amt (aus `versuch/`) |
| `voicemail.py`, `phoneapp.py`, `portal.py`, `sharedline.py`, `telrise.py`, `static/tabs.js` | Treiber statt fester Annahme CME |
| `kamailio/*`, `asterisk/entrypoint.sh`, `asterisk/Dockerfile` | zweiter Betrieb |

---

## Abschnitt A: Unterbau

### Aufgabe 1: Alle Tests laufen mit einem Befehl

Sechs der zehn Testdateien laufen auf dem Mac nicht (flask, httpx fehlen). Ohne grünen Ausgangsstand ist „alle Tests grün“ nicht prüfbar.

**Files:** Create `tests/Dockerfile`, `tests/run.sh`

**Interfaces:** Produces `tests/run.sh [name …]`: baut das Testimage, führt jede `tests/test_*.py` einzeln aus, druckt je Datei `ok` oder die letzten 20 Zeilen, Exit 1 bei einem Fehler.

- [ ] **Schritt 1:** `tests/Dockerfile` auf `python:3.12-slim` mit `openssl`, `ffmpeg`, `ghostscript`, `requirements.txt` und `push-relay/requirements.txt`. `run.sh` startet mit `--rm --network none`, Repo nur lesbar eingehängt, `PYTHONPATH=/app`, `TELRISE_DEMO=true`, `PYTHONDONTWRITEBYTECODE=1`.
- [ ] **Schritt 2:** Run: `tests/run.sh` — Expected: zehn Dateien, je ein Ergebnis. Was jetzt schon scheitert, ist ein Befund: Ursache klären, Test oder Code getrennt reparieren, bevor es weitergeht.
- [ ] **Schritt 3:** Run: `tests/run.sh` — Expected: zehnmal `ok`, Exit 0. Danach `CLAUDE.md`, Abschnitt „Python-Tests“, auf diesen Befehl umstellen.
- [ ] **Schritt 4:** Commit „Tests: alle in einem Container mit tests/run.sh“

### Aufgabe 2: Datenbank

**Files:** Create `db.py`, `tests/test_db.py`

**Interfaces:** Produces
```python
class Db:
    def __init__(self, cfgdir: Path): ...          # <cfgdir>/telrise.db, WAL, Rechte 0600
    def get(self, name: str, default): ...         # Kopie des Dokuments oder default
    def put(self, name: str, value) -> None: ...   # atomar
    def connect(self) -> sqlite3.Connection: ...   # row_factory=sqlite3.Row, foreign_keys an; für Aufgabe 6
    import_errors: list[str]                       # Dateinamen
def open_db(cfgdir: Path) -> Db                    # je Pfad ein Objekt im Prozess
```
Tabellen: `dokument(name TEXT PRIMARY KEY, inhalt TEXT NOT NULL, stand TEXT NOT NULL)`, `PRAGMA user_version = 1`.

Übernommene Namen (Datei `<name>.json`): `telrise-acme telrise-apps telrise-conf telrise-jitsi telrise-phoneapp telrise-phoneapp-creds telrise-phoneapp-mobile telrise-queues telrise-recording telrise-sharedline telrise-sharedline-apps telrise-users telrise-voicemail phonebook phonecfg`. `Db()` übernimmt beim Öffnen jede Datei, deren Name noch nicht in der Tabelle steht.

- [ ] **Schritt 1: Tests schreiben** (`check()` wie in den vorhandenen Tests, Arbeitsordner `tempfile.mkdtemp()`)

```python
(cfg/"telrise-users.json").write_text('{"users": {"a": {"numbers": ["21"]}}}')
(cfg/"telrise-queues.json").write_text('{"queues": [')                      # abgeschnitten
d = db.Db(cfg)
check(d.get("telrise-users", {})["users"]["a"]["numbers"] == ["21"], "JSON übernommen")
check((cfg/"telrise-users.json").exists(), "Datei bleibt als Sicherung liegen")
check(d.import_errors == ["telrise-queues.json"] and d.get("telrise-queues", {"x": 1}) == {"x": 1}, "kaputte Datei gemeldet")
check((cfg/"telrise-queues.json").read_text() == '{"queues": [', "kaputte Datei unverändert")
d.put("telrise-users", {"users": {}})
(cfg/"telrise-users.json").write_text('{"users": {"alt": {}}}')
check(db.Db(cfg).get("telrise-users", None) == {"users": {}}, "zweiter Start übernimmt die alte Datei nicht noch einmal")
x = d.get("telrise-users", {}); x["users"]["b"] = {}
check(d.get("telrise-users", {}) == {"users": {}}, "get liefert eine Kopie")
check(oct(os.stat(cfg/"telrise.db").st_mode)[-3:] == "600", "Rechte 0600")
# 8 Threads mit je 50 put auf eigene Namen: danach sind alle 8 Endstände da, keine Ausnahme
```

- [ ] **Schritt 2:** Run: `tests/run.sh test_db` — Expected: FAIL, `No module named 'db'`
- [ ] **Schritt 3:** `db.py` umsetzen. Eine Verbindung je Thread, `busy_timeout` 5000.
- [ ] **Schritt 4: Rückweg testen und umsetzen:** `python3 db.py --export <cfgdir> <ziel>` schreibt alle Dokumente als `<name>.json` (0600) nach `<ziel>`, damit ein älteres Image wieder starten kann. Test: exportieren, Inhalt mit `get` vergleichen.
- [ ] **Schritt 5:** Run: `tests/run.sh test_db` — Expected: ok. Commit „Datenbank: Dokumente in SQLite, Übernahme der JSON-Dateien“

### Aufgabe 3: Module auf die Datenbank umstellen

**Files:** Modify `acme.py features.py jitsi.py phoneapp.py phonebook.py phonecfg.py portal.py queues.py recording.py setupstatus.py sharedline.py vmapps.py voicemail.py`; Tests `tests/test_acme.py test_jitsi.py test_phoneapp.py`; Create `tests/test_umstieg.py`

**Interfaces:** Consumes `open_db(cfgdir).get/put`.

- [ ] **Schritt 1: Test für den Umstieg** (`tests/test_umstieg.py`): Demo-App mit einem Ordner starten, in dem zu allen 15 Namen JSON-Dateien liegen. Für `telrise-phoneapp-mobile`, `telrise-users`, `telrise-voicemail`, `phonebook`, `telrise-queues` prüfen, dass die zugehörigen API-Aufrufe die Werte liefern. Danach je eine Änderung per API speichern und prüfen: Datenbank geändert, JSON-Datei byteweise unverändert. Dazu:

```python
src = [p for p in Path(ROOT).glob("*.py") if p.name != "db.py"]
hits = [f"{p.name}: {n}" for p in src for n in db.NAMEN if f'"{n}.json"' in p.read_text()]
check(hits == ["recording.py: telrise-recording"], f"kein Modul liest die JSON-Dateien noch direkt: {hits}")
```

- [ ] **Schritt 2:** Run: `tests/run.sh test_umstieg` — Expected: FAIL, Liste der direkten Zugriffe
- [ ] **Schritt 3:** Alle Lese- und Schreibstellen umstellen, auch die Querzugriffe (z. B. `queues.py` liest `telrise-jitsi`). Die Funktionen `settings()/load()/save()` der Module behalten Namen und Rückgabe. **Ausnahme:** `recording.py` schreibt `telrise-recording.json` zusätzlich weiter, der Recorder-Container liest sie. Die Reihenfolge dort ist erst Datenbank, dann Datei. Erzeugte Dateien für Asterisk, Kamailio und push-relay bleiben unverändert.
- [ ] **Schritt 4:** Tests, die JSON-Dateien von Hand schreiben, auf `open_db(...).put(...)` umstellen. Keine Prüfung entfernen oder abschwächen.
- [ ] **Schritt 5:** Run: `tests/run.sh` — Expected: alle ok. Commit „telrise: Einstellungen in der Datenbank statt in JSON-Dateien“

### Aufgabe 4: Treiber-Schnittstelle, CME als erster Treiber

**Files:** Create `anlage.py`, `tests/test_anlage.py`; Modify `telrise.py`, `voicemail.py`, `phoneapp.py`, `portal.py`, `sharedline.py`, `static/tabs.js`

**Interfaces:** Produces
```python
TABS_CME = ("overview","phones","dialpeers","translation","voicemail","phonebook","recording","softphone",
            "jitsi","user","users","backup","setup")
class Anlage(Protocol):
    name: str                                              # "cme" | "asterisk"
    tabs: tuple[str, ...]
    def numbers(self) -> list[dict]: ...                   # [{"number", "name"}]
    def device_number(self, ziel: str) -> str: ...         # Ziel aus dem Formular -> Rufnummer, sonst AppError
    def prepare_device(self, ziel: str) -> str: ...        # legt an, was die Anlage je Nummer braucht; CME: Pool MOB…
    def app_held(self, number, call_id, device, held, dlg) -> int: ...   # Meldung der App (/client/v1/held)
def betrieb(env=os.environ) -> str                         # "cme"|"asterisk", sonst SystemExit mit klarem Text
```
`app.config["ANLAGE"]` enthält das Objekt. `/api/meta` liefert zusätzlich `anlage` und `tabs`.

- [ ] **Schritt 1: Tests:** `betrieb({}) == "cme"`, `betrieb({"ANLAGE": "asterisk"}) == "asterisk"`, `betrieb({"ANLAGE": "fritz"})` bricht ab. Demo-App: `/api/meta` hat `anlage == "cme"` und `tabs == list(TABS_CME)`. `CmeAnlage.numbers()` liefert dieselben Nummern wie `/api/users`. Ein Mitschnitt der Router-Befehle (Demo-Router mit protokollierendem `configure`) beim Anlegen eines Mobilgeräts und beim Wechsel der Nummer ist **gleich einem vor der Änderung erzeugten**, abgelegt als `tests/daten/telrise-befehle.json`, Passwörter durch `***` ersetzt.
- [ ] **Schritt 2:** Zuerst die Vergleichsdatei mit dem unveränderten Code erzeugen. Dann Run: `tests/run.sh test_anlage` — Expected: FAIL, `No module named 'anlage'`
- [ ] **Schritt 3:** Umsetzen. `ensure_group_pool` und die DN-Suche wandern aus `phoneapp.py` nach `CmeAnlage`, `client_held` ruft `anlage.app_held`, `portal.py` nimmt die Nummern von der Anlage. `tabs.js` blendet Tabs aus, die nicht in `/api/meta` → `tabs` stehen. `CmeAnlage` benutzt den vorhandenen Code und schickt keinen neuen Befehl.
- [ ] **Schritt 4:** Run: `tests/run.sh` — Expected: alle ok. Commit „Treiber-Schnittstelle, CME als erster Treiber“

### Halt A: echte Anlage

- [ ] **Vor dem Push fragen.** Vorher auf cme-server den Ordner des Volumes `vm-config` nach `~/sicherung-vor-db` kopieren.
- [ ] Nach dem Neustart: telrise `healthy`, `import_errors` leer (steht im Protokoll), alle Tabs zeigen dieselben Werte wie vorher.
- [ ] Mit Max: Anruf von außen, iPhone ↔ Mac ↔ 8845 je einmal Halten und Übernehmen, Voicemail abhören, Aufzeichnung ein/aus, eine Einstellung ändern. Build-Nummern nennen. Erst danach Abschnitt B.
- [ ] Rückweg, falls etwas fehlt: **zuerst** noch mit dem neuen Image `docker exec telrise python db.py --export /data/asterisk /data/asterisk` (das alte Image kennt `db.py` nicht; so gehören die Dateien auch telrise), danach `telrise.db*` löschen, altes Image-Tag setzen, Neustart.

---

## Abschnitt B: Anlage intern

### Aufgabe 5: Asterisk und Kamailio für den zweiten Betrieb

**Files:** Create `asterisk/etc-anlage/{pjsip,extensions,features,modules,musiconhold}.conf`, `tests/test_kamailio_cfg.py`; Modify `asterisk/Dockerfile` (Paket `asterisk-moh-opsound-wav`, Ordner kopieren), `asterisk/entrypoint.sh`, `kamailio/entrypoint.sh`, `kamailio/kamailio.cfg.template`

**Interfaces:**
- Umgebung `ANLAGE` in beiden Containern. Kamailio setzt bei `asterisk` ein `#!define WITH_ASTERISK`, `CME_IP` ist dann die feste IP von Asterisk, `CME_PORT` 5080.
- Asterisk lädt bei `asterisk` die Dateien aus `etc-anlage/` statt der gleichnamigen aus `etc/`. `CME_IP` ist dort nicht nötig. SIP auf UDP 5080, RTP 40200–40399. `pjsip.conf` bindet `cme/pjsip_anlage.conf` ein, `extensions.conf` `cme/extensions_anlage.conf`. Fehlen sie, legt `entrypoint.sh` sie leer an.
- Kopfzeile `X-Telrise-Geraet: <Anmeldename>`: Kamailio setzt sie an Asterisk (eine mitgeschickte wird entfernt), der Wählplan gibt sie an den Anruf zurück zu Kamailio weiter.

- [ ] **Schritt 1: Test „CME unverändert“** (`test_kamailio_cfg.py`): eine kleine Funktion wertet `#!ifdef/#!ifndef/#!else/#!endif` für eine Menge gesetzter Namen aus. Für `{}` und `{"WITH_EXT"}` muss die neue Vorlage ohne Kommentare und Leerzeilen dieselben Zeilen ergeben wie die Vorlage aus Commit `6c6f056` (als `tests/daten/kamailio-vorher.cfg` abgelegt).
- [ ] **Schritt 2: Test „Asterisk“** im selben File, für `{"WITH_ASTERISK"}` und `{"WITH_ASTERISK","WITH_EXT"}`: `own=>` als htable vorhanden, `change_reply_status("100"` nicht vorhanden, `remove_hf("P-Asserted-Identity")` in `route[FROM_APP]`, `remove_hf("X-Telrise-Geraet")` vor jedem `append_hf("X-Telrise-Geraet`. Run — Expected: FAIL beim zweiten Teil, der erste ist grün.
- [ ] **Schritt 3: Kamailio umsetzen**, alles in `#!ifdef WITH_ASTERISK`:
  - **Übernehmen nur bei eigener Nummer (S6):** htable `own` (`autoexpire=43200`, bei jeder Anfrage im Gespräch erneuert): Call-ID → Nummer. Gesetzt in `FROM_APP` auf `$fU` und in `FROM_CME` auf `$rU`. INVITE mit `Replaces`: `own` der genannten Call-ID muss `$fU` sein, sonst 403. Unbekannt ist ebenfalls 403.
  - **REFER:** außerhalb eines Gesprächs 403. Im Gespräch mit `Replaces` im `Refer-To` (dort URL-kodiert): `own` der genannten Call-ID muss gleich `own` von `$ci` sein, sonst 403.
  - **Identität (S13):** `P-Asserted-Identity`, `P-Preferred-Identity`, `Remote-Party-ID`, `Diversion` und `X-Telrise-Geraet` von Geräten entfernen, auch in Folgeanfragen. Die Remote-Party-ID fürs Halten an der CME entfällt.
  - **Klingeln (S14):** das 180 nicht unterdrücken.
  - **Eigene Nummer (S11):** htable `adr` (Anmeldename → `$si:$sp` bei REGISTER). Zweige, deren Ziel zur Adresse von `X-Telrise-Geraet` gehört, verwerfen, ebenso den Push an dieses Gerät.
  - **`FROM_EXT`, `FROM_EXT_CONF`, `TO_EXT_OUT`, `CME_TO_EXT`:** 403. Anmelden und Anrufen der Apps über TLS bleibt möglich.
- [ ] **Schritt 4: Asterisk umsetzen.** Ausgang sind die Dateien aus `versuch/asterisk/etc`. In `pjsip.conf` gilt für den Endpunkt `kamailio`: `match=@HOST_IP@` als einziger Eintrag (nicht das Gateway des Docker-Netzes, sonst gälte weitergereichter Verkehr als Kamailio), `context=von-geraet`, `trust_id_inbound=no`. Die Module zusätzlich: `res_pjsip_refer`, `res_pjsip_outbound_registration`, `res_srtp`, `app_db`, `func_db`, `func_import`, `func_groupcount`, `func_pjsip_endpoint`. `features.conf`: `pickupexten=*7`. `trust_id_inbound=yes` in `etc/pjsip.conf` (CME) bleibt.
- [ ] **Schritt 5:** Run: `tests/run.sh test_kamailio_cfg` — Expected: ok. Run: Kamailio-Image bauen und `entrypoint.sh check` viermal ausführen (mit und ohne `ANLAGE=asterisk`, mit und ohne Zugang von außen) — Expected: viermal Exit 0. Asterisk mit `ANLAGE=asterisk` starten, `asterisk -rx "module show"` — Expected: alle genannten Module geladen, keine `ERROR`-Zeile im Protokoll.
- [ ] **Schritt 6:** Commit „Kamailio und Asterisk: Betrieb ohne CME“

### Aufgabe 6: Anschlüsse, Gruppen und Geräte

**Files:** Create `anlage_asterisk.py`, `waehlplan.py`, `tests/test_waehlplan.py`, `tests/test_anlage_asterisk.py`; Modify `telrise.py`, `voicemail.py` (Einhängen der Module), `phoneapp.py` (`art`), `db.py` (`user_version` 2)

**Interfaces:** Produces
```sql
standort(id INTEGER PRIMARY KEY, name TEXT, vorwahl TEXT, notruf_leitung INTEGER NULL)  -- vorwahl z. B. "3027"
anschluss(nummer TEXT PRIMARY KEY, name TEXT, standort INTEGER NOT NULL, abgehend TEXT NULL)
gruppe(nummer TEXT PRIMARY KEY, name TEXT, mitglieder TEXT, sekunden INTEGER DEFAULT 30) -- JSON-Liste
rufnummer(e164 TEXT PRIMARY KEY, leitung INTEGER NOT NULL, ziel TEXT NOT NULL)           -- ziel = Anschluss/Gruppe
```
```python
@dataclass(frozen=True)
class Daten: standorte: list; anschluesse: list; gruppen: list; rufnummern: list; leitungen: list   # dicts
def extensions(d: Daten) -> str
def pjsip(d: Daten, host_ip: str) -> str          # Aufgabe 10
class AsteriskAnlage:                             # erfüllt Anlage, name "asterisk"
    tabs = ("anlage","softphone","users","phonebook")
    def schreiben(self) -> None                   # Dateien atomar, nur bei Änderung neu laden
```
API: `GET /api/anlage` (alles, ohne Kennwörter), `PUT|DELETE /api/anlage/{standort,anschluss,gruppe}/<schlüssel>`. Geräte weiter über `/api/phoneapp/mobiles`, neu mit `"art": "app"|"telefon"` (ohne Angabe `app`). Für `telefon` liefert `GET /api/phoneapp/mobiles/<name>/zugang` einmalig sichtbare Zugangsdaten (Server, Port, Domain, Anmeldename, Kennwort).

Regeln: interne Nummern 2–5 Ziffern, nicht mit 0 beginnend, nicht 110, 112, 11x; eindeutig über Anschlüsse und Gruppen. Ein Anschluss mit Geräten oder Zielen lässt sich nicht löschen (400 mit Aufzählung). Bei der ersten Einrichtung gibt es den Standort 1 „Zentrale“.

- [ ] **Schritt 1: Tests** `test_waehlplan.py`: Für zwei Anschlüsse 21, 22 und Gruppe 30 enthält `extensions()` genau einen Eintrag je Nummer, `*8` und keine Nummer doppelt. Namen mit Zeilenumbruch, `;`, `,` oder `${` ergeben keine zusätzliche Zeile und keinen Variablenausdruck. `test_anlage_asterisk.py`: alle Regeln oben je einmal verletzt → 400 mit deutschem Text; gleiches Speichern zweimal → nur ein Neuladen (AMI-Attrappe zählt); `/api/meta` → `tabs`; `GET /api/phoneapp/mobiles` ohne Kennwort; kein Aufruf von `router.show`.
- [ ] **Schritt 2:** Run: `tests/run.sh test_waehlplan test_anlage_asterisk` — Expected: FAIL, Module fehlen
- [ ] **Schritt 3: Umsetzen.** Aufbau des Wählplans:
  - `[von-geraet]`: Anrufer muss ein bekannter Anschluss sein, sonst `Hangup(21)`. `Set(ANLAGE_NR=${CALLERID(num)})`, Anzeigename aus dem Anschluss.
  - Anruf an ein Gerät: `Dial(PJSIP/<nr>@kamailio,60,rb(zum-geraet^s^1(<nr>)))`. `zum-geraet` setzt `ANLAGE_NR` und gibt `X-Telrise-Geraet` weiter. Gruppe: alle Mitglieder verbunden mit `&`, Dauer `sekunden`.
  - `*8`: `held/<nummer>` enthält den **haltenden** Kanal. Gegenseite erst beim Holen bestimmen: `Bridge(${IMPORT(<kanal>,BRIDGEPEER)})`. So stimmt sie auch, wenn die Gegenseite während des Haltens gewechselt hat.
  - Im Betrieb `asterisk` registriert `create_app` nur `phoneapp`, `acme`, `phonebook`, `portal`, `sharedline` (ohne CME-Abos, nur für die Meldungen `x-telrise-app`) und `anlage_asterisk`. An Stelle des Routers steht ein Objekt, dessen `show`/`configure` eine Ausnahme „keine CME“ werfen. `CME_HOST` ist dann keine Pflicht.
- [ ] **Schritt 4:** Run: `tests/run.sh` — Expected: alle ok. Commit „Anschlüsse, Gruppen und Geräte ohne CME“

### Aufgabe 7: Testanlage und Szenarien

**Files:** Create `docker-compose.anlage.yml`, `tests/anlage/{docker-compose.test.yml,sipclient.py,szenarien.py,einrichten.py,los.sh}`, `tests/test_sipclient.py`

**Interfaces:** Produces `tests/anlage/los.sh [S1 A1 …]`: startet alles lokal unter dem Projektnamen `anlagetest`, richtet per API 21 (LABa, LABb, LABgig), 22 (LABc), 23 (LABd) ein, fährt die Szenarien, räumt auf. Exit 1 bei Fehler oder `LÜCKE`.

- [ ] **Schritt 1:** `git checkout versuch-ohne-cme -- versuch/sipclient.py versuch/szenarien.py versuch/tests/test_sipclient.py versuch/docker-compose.lokal.yml` und nach `tests/anlage/` bzw. `tests/` verschieben. Der übrige Versuch kommt nicht mit.
- [ ] **Schritt 2:** `docker-compose.anlage.yml`: Dienste `anlage-web`, `-asterisk` (feste IP 172.30.77.10), `-kamailio`, `-rtpengine`, `-relay`. Kamailio hängt per `depends_on` an rtpengine. Asterisk veröffentlicht `${HOST_IP}:5080:5080/udp` und `${HOST_IP}:40200-40399:40200-40399/udp`, also nur IPv4 auf dieser Adresse.
- [ ] **Schritt 3: Szenarien verschärfen:** S6, S11, S13, S14 geben statt `LÜCKE` einen Fehler. S5 entfällt. Neu:
  - S15: 200 eines Geräts ohne die 0,3 s Pause aus `connect()` → das andere Gerät hört binnen 2 s auf zu klingeln.
  - S16: 23 schickt im eigenen Gespräch ein REFER mit `Replaces` auf das gehaltene Gespräch der 21 → 403, 21 hält weiter. Dasselbe von der 21 mit zwei eigenen Gesprächen → 202, beide Gegenstellen hören sich.
  - S17: Gruppe 30 klingelt bei 21 und 22, nach dem Annehmen hört die andere Nummer auf.
- [ ] **Schritt 4:** Run: `tests/anlage/los.sh S1 S2 S3 S4 S6 S7 S8 S9 S10 S11 S13 S14 S15 S16 S17` — Expected: zuerst kann S15 scheitern (Befund aus dem Versuch). Dann `modparam("tm", "cancel_b_method", 2)` im Zweig `WITH_ASTERISK` setzen. Hilft das nicht, mit `systematic-debugging` die Ursache suchen. Am Ende Exit 0, zweimal hintereinander.
- [ ] **Schritt 5:** Commit „Testanlage mit automatischen Abläufen“

### Aufgabe 8: Gehaltene Gespräche

**Files:** Create `ami.py`, `halten.py`, `tests/test_halten.py` (Vorlagen `versuch/holdwatch.py`, `versuch/tests/test_holdwatch.py`); Modify `anlage_asterisk.py`, `tests/anlage/szenarien.py` (S12, S18)

**Interfaces:**
- Consumes `notify_held(kind, number, dlg, holder, exclude)` aus `phoneapp.py` (unverändert, `kind` `"held"`/`"end"`).
- Produces
```python
class AMI: run(handler, on_connect) ; action(name, **felder) -> dict ; getvar ; dbput ; dbdel ; dbdeltree
class Halten:
    def __init__(self, ami, melden: Callable, domain: str, warten: float = 3.0): ...
    def handle(self, event: dict) -> None
    def holder(self, call_id: str, device: str, held: bool) -> None      # aus AsteriskAnlage.app_held
    def verbunden(self) -> None                                          # nach jeder (Neu-)Verbindung
```
`dlg`: `call_id`, `local_tag` = Tag von **Asterisk**, `remote_tag` = Tag des Geräts, `remote_uri` = `sip:<nummer>@<domain>`, `remote_name` (`<unknown>` → leer).

- [ ] **Schritt 1: Tests:** Halten und 3 s warten → eine Meldung mit obigen Tags. Halten, nach 1 s fortsetzen, viermal (Makeln) → keine Meldung, `held/<nr>` trotzdem sofort gesetzt. Auflegen des haltenden Kanals → `end`, aber nur, wenn vorher gemeldet wurde. Gerät aus `holder()` steht in `exclude`, auch wenn die Meldung der App vor dem AMI-Ereignis kommt. Zwei gehaltene Gespräche: Ende des neueren → `held/<nr>` zeigt auf das ältere. `verbunden()` mit offenem Eintrag → `end` gemeldet, Familie `held` geleert. Nach einem Übernehmen ohne `ANLAGE_NR` zählt `CallerIDNum`.
- [ ] **Schritt 2:** Run: `tests/run.sh test_halten` — Expected: FAIL. Umsetzen, dann ok. Die Uhr wird im Test übergeben, es wird nicht wirklich gewartet.
- [ ] **Schritt 3: Szenarien:** S12 gegen `/client/v1/events` von telrise statt `labweb`. S18: 21 hält, `docker restart` von Asterisk → `heldEnd` binnen 15 s, danach liefert `*8` „nichts gehalten“ und ein neuer Anruf 22 → 21 geht. Run: `tests/anlage/los.sh` — Expected: Exit 0.
- [ ] **Schritt 4:** Commit „Gehaltene Gespräche aus Asterisk“

### Aufgabe 9: Tab „Anlage“ und Gerätetest intern

**Files:** Create `static/anlage.js`; Modify `static/tabs.js`, `static/phoneapp.js`, `static/users.js`

- [ ] **Schritt 1:** Tab „Anlage“ mit den Karten Anschlüsse (mit Geräten und Anmeldezustand), Gruppen, Standorte. Anlegen, Ändern, Löschen im Stil der vorhandenen Karten (`esc`, `api`, `showMsg`). Neues Gerät: App → QR-Code wie heute, Telefon → Zugangsdaten zum Abtippen mit Kopierknopf. Im Betrieb `asterisk` zeigt der Tab Softphone nichts von Pools.
- [ ] **Schritt 2: Im Browser prüfen** gegen den lokalen Stack: Anschluss 24 anlegen, App-Gerät anlegen, QR sichtbar, Fehlermeldung bei doppelter Nummer, Löschen mit Gerät wird abgelehnt. Demo-App mit CME: alle 13 Tabs wie vorher, kein Tab „Anlage“. Konsole ohne Fehler.
- [ ] **Schritt 3: Testanlage auf dem Server** 192.168.20.111 aufsetzen (Compose-Datei aus Aufgabe 7). Der Ordner `telrise-versuch` bleibt liegen. Den APNs-Schlüssel lädt Max selbst in der Oberfläche hoch.
- [ ] **Schritt 4: Mit Max, iPad, Mac und Gigaset:** G1–G6, D1–D3 und D5 aus dem Bericht wiederholen, dazu ein Anruf an die eigene Nummer (das anrufende Gerät klingelt nicht mit). Beim Makeln in 10 s kommt keine Mitteilung.
- [ ] **Schritt 5:** Commit „Tab Anlage“. Merge nach `main` nur nach Rückfrage.

---

## Abschnitt C: Leitungen

### Aufgabe 10: Leitungen speichern und an Asterisk geben

**Files:** Create `geheim.py`, `tests/test_geheim.py`; Modify `anlage_asterisk.py`, `waehlplan.py`, `db.py` (`user_version` 3), `tests/test_waehlplan.py`, `tests/test_anlage_asterisk.py`

**Interfaces:** Produces
```sql
leitung(id INTEGER PRIMARY KEY, name TEXT, art TEXT,        -- provider | fritzbox | sip | trunk
        standort INTEGER NOT NULL, host TEXT, port INTEGER, transport TEXT,     -- udp | tcp | tls
        benutzer TEXT, kennwort BLOB, anmelden INTEGER,     -- trunk: 0, feste IP
        format TEXT,        -- e164 (+49…) | ohneplus (49…) | national (0…)
        gerufen TEXT,       -- ruri | to | fest
        absender TEXT,      -- from | pai | konto
        ausland INTEGER DEFAULT 0, minuten INTEGER DEFAULT 120, gleichzeitig INTEGER DEFAULT 2)
```
```python
class Geheim:                          # Schlüssel: ANLAGE_KEY_FILE, Standard <cfgdir>/anlage.key, 0600
    def zu(self, text: str) -> bytes
    def auf(self, blob: bytes) -> str | None        # None: Schlüssel passt nicht
def pjsip(d: Daten, host_ip: str) -> str
```
API: `PUT|DELETE /api/anlage/leitung/<id>`, `PUT|DELETE /api/anlage/rufnummer/<e164>`. `GET /api/anlage` liefert je Leitung `kennwort_gesetzt`, `kennwort_lesbar` und `zustand` (`angemeldet`, `abgelehnt`, `nicht erreichbar`, `ohne Anmeldung`) aus AMI `PJSIPShowRegistrationsOutbound` bzw. dem Zustand des Contacts.

Vorgaben je Art: Fritz!Box → `udp`, 5060, `national`, `fest`, `konto`. Provider → `udp`, 5060, `e164`, `to`, `pai`. Alles änderbar. `fest` verlangt genau eine Rufnummer auf der Leitung.

- [ ] **Schritt 1: Tests `test_geheim`:** Hin und zurück gleich; zwei Verschlüsselungen desselben Texts verschieden; anderer Schlüssel → `None`; Datei 0600; vorhandene Datei wird nicht ersetzt.
- [ ] **Schritt 2: Tests `test_waehlplan`:** Je Art eine Leitung: `type=registration` nur bei `anmelden`, mit `line=yes` und `endpoint=leitung-<id>`; `context=von-leitung-<id>`; `trust_id_inbound=yes` nur bei Leitungen; bei `tls` `media_encryption=sdes`; `external_media_address` gleich `host_ip`. Kennwort mit `;` steht maskiert (`\;`). Zeilenumbruch in jedem Feld → 400.
- [ ] **Schritt 3: Tests `test_anlage_asterisk`:** Das Klartext-Kennwort kommt in keiner API-Antwort, nicht in `telrise.db` und nicht im Protokoll vor. Schlüsseldatei löschen und neu starten → App läuft, `kennwort_lesbar` falsch, die Leitung fehlt in `pjsip_anlage.conf`, die anderen sind da. Speichern ohne Kennwortfeld behält das alte.
- [ ] **Schritt 4:** Run — Expected: FAIL, dann umsetzen, dann `tests/run.sh` ok. Die erzeugte `pjsip_anlage.conf` enthält das Kennwort zwangsläufig im Klartext, deshalb Rechte 0640.
- [ ] **Schritt 5:** Commit „Leitungen: Provider, Fritz!Box, TK-Anlage“

### Aufgabe 11: Wählplan nach draußen und herein

**Files:** Modify `waehlplan.py`, `halten.py`, `tests/test_waehlplan.py`, `tests/test_halten.py`; Create `tests/anlage/amt/{pjsip,extensions}.conf`; Modify `tests/anlage/{docker-compose.test.yml,szenarien.py,einrichten.py}`

**Interfaces:** Produces in `waehlplan.py`: `def e164(gewaehlt: str, vorwahl: str) -> str`, Vergleichsfunktion für Tests und API-Eingaben. Der Wählplan setzt dieselben Regeln um: `+…` bleibt; `00…` → `+…`; `0…` → `+49…`; sonst → `+49<vorwahl>…`.

- [ ] **Schritt 1: Tests** `e164`: `("+4930123","3027")→"+4930123"`, `("004930123",…)→"+4930123"`, `("030123",…)→"+4930123"`, `("98765","3027")→"+49302798765"`. `extensions()`: 110 und 112 stehen als feste Einträge ohne Muster, führen zur `notruf_leitung` des Standorts und laufen **nicht** über die Prüfungen für Minuten, Anzahl und Ausland.
- [ ] **Schritt 2: Simuliertes Amt:** zweiter Asterisk `anlagetest-amt` (172.30.77.30). Nimmt Anmeldungen an, meldet Anrufe an `+493027999` als angenommen mit einem 400-Hz-Ton und schreibt gerufene Nummer, From und PAI ins Protokoll. Ruft auf Befehl `+4930271111` an. 110/112 beantwortet er mit einem eigenen Ton.
- [ ] **Schritt 3: Szenarien** (21 hat abgehend `+4930271111` über Leitung 1, 22 hat keine abgehende Nummer):

| Nr. | Ablauf | Erwartet |
|---|---|---|
| A1 | 21 wählt `0618 7999` ohne Leerzeichen | Amt sieht `+493027999`, Absender `+4930271111`, Ton in beide Richtungen |
| A2 | Amt ruft `+4930271111` | alle Geräte der 21 klingeln, Anrufernummer stimmt |
| A3 | wie A2, halten, Übernehmen per `Replaces`, dann per `*8` | Amt behält das Gespräch |
| A4 | 22 wählt nach draußen | abgelehnt (403), Amt sieht nichts |
| A5 | 21 wählt `0033…` | abgelehnt; mit `ausland=1` geht es |
| A6 | `minuten=1`, Gespräch läuft; einmal normal, einmal nach 20 s gehalten und übernommen | endet jeweils nach 60 s ± 5, der nächste Anruf wird abgelehnt |
| A7 | dritter gleichzeitiger Anruf | abgelehnt (486) |
| A8 | 21 wählt 112 bei erschöpften Minuten, belegter Leitung und Standort mit eigener `notruf_leitung` | kommt bei der Notrufleitung an, gewählt `112` |
| A9 | 21 wählt 112 ohne `notruf_leitung` | geht über die eigene Leitung des Anschlusses, sonst über die erste angemeldete |
| A10 | 22 wählt `+4930271111` | bleibt intern, Amt sieht nichts |
| A11 | Fremdes Gerät schickt INVITE an `HOST_IP:5080`, mit From 21 | abgelehnt, weder 22 klingelt noch sieht das Amt etwas |
| A12 | 21 hat zwei Gespräche über Leitungen und verbindet sie; einmal direkt, einmal nachdem eines mit `*8` geholt wurde | beide enden binnen 2 s; mit einer internen Seite bleibt das Gespräch bestehen |
| A13 | Amt schickt 183 mit Ansage, dann besetzt | 21 hört die Ansage, bekommt 486 |

- [ ] **Schritt 4:** Run: `tests/anlage/los.sh A1 … A13` — Expected: Fehler. Umsetzen:
  - Eigene externe Nummern stehen vor den Mustern (A10). Anrufe nach draußen ohne `r` in `Dial`, sonst überdeckt das Freizeichen die Ansage (A13).
  - Minuten: Summe je Leitung und Tag in der AstDB (`minuten/<id>/<JJJJMMTT>`, Sekunden), vor dem Wählen prüfen, Rest als `S(<sekunden>)` an `Dial`. Gezählt wird am Kanal der Leitung (Hangup-Handler über `b()`), nicht beim Anrufer: Dessen Kanal wechselt beim Übernehmen. Überlebt die Grenze aus `S()` das Übernehmen nicht, stattdessen `TIMEOUT(absolute)` am Kanal der Leitung setzen. Gleichzeitig: `GROUP(leitung-<id>)`. Notrufe belegen die Gruppe nicht.
  - A12: `halten.py` bekommt `class AmtSperre` mit `handle(event)`. Sie führt aus `BridgeEnter`, `BridgeLeave` und `Hangup` Buch. Sind zwei Kanäle `PJSIP/leitung-…` allein in einer Brücke, legt sie beide per AMI `Hangup` auf. Das gilt für jeden Weg dorthin (REFER, `Replaces`, `*8`). Unit-Test in `tests/test_halten.py`: zwei Leitungen → zweimal Hangup; Leitung und Gerät → keins; Leitung, Gerät und zweite Leitung, dann geht das Gerät → zweimal Hangup. Ohne laufendes telrise greift die Sperre nicht, Minuten und Anzahl bleiben wirksam.
- [ ] **Schritt 5:** Run: `tests/anlage/los.sh` (alle S und A) zweimal — Expected: Exit 0. `tests/run.sh` — Expected: alle ok, `test_kamailio_cfg` zeigt den Betrieb `cme` weiter unverändert. Commit „Anrufe über Leitungen, Sperren, Notruf“

### Aufgabe 12: Leitungen in der Oberfläche, Warnungen

**Files:** Modify `static/anlage.js`, `anlage_asterisk.py`, `tests/test_anlage_asterisk.py`

**Interfaces:** `GET /api/anlage` liefert `hinweise: [{"stufe": "bad"|"warn"|"info", "text"}]`, angezeigt oben im Tab.

- [ ] **Schritt 1: Tests** für Hinweise: Standort ohne `notruf_leitung` → `bad`; Notrufleitung nicht angemeldet → `bad`; Leitung ohne TLS → `info` „unverschlüsselt“; Leitung abgelehnt → `bad`; Kennwort nicht lesbar → `bad` „Kennwort neu eingeben“; `ausland=1` → `info`; Anschluss ohne abgehende Nummer → `info`; alles in Ordnung → leere Liste.
- [ ] **Schritt 2:** Umsetzen. Karte „Leitungen“ mit Auswahl der Art, Vorgaben werden eingesetzt, Kennwortfeld nur schreibend, Zustand mit Farbe, verbrauchte Minuten heute. Karte „Rufnummern“: externe Nummer, Leitung, Ziel. Beim Anschluss Auswahl der abgehenden Nummer, beim Standort die Notrufleitung.
- [ ] **Schritt 3:** Im Browser gegen den lokalen Stack mit dem simulierten Amt: Leitung anlegen → „angemeldet“ binnen 10 s, falsches Kennwort → „abgelehnt“, Notrufleitung entfernen → roter Hinweis.
- [ ] **Schritt 4:** `tests/run.sh` — Expected: ok. Commit „Tab Anlage: Leitungen, Rufnummern, Hinweise“

### Aufgabe 13: Echte Leitung und Abschluss

**Voraussetzung:** eine Leitung, die nicht an der CME hängt, z. B. ein IP-Telefon in einer Fritz!Box oder ein eigenes Testkonto beim Provider.

- [ ] **Schritt 1:** Max trägt die Zugangsdaten auf der Testanlage ein. Prüfen: angemeldet, Absender, Ton beidseitig über 2 Minuten, G.711 und wenn möglich G.722, Anruf herein mit Push aufs gesperrte iPad, Halten und Übernehmen iPad ↔ Mac, `*8` am Gigaset, Auflegen von beiden Seiten. Leitung 15 Minuten stehen lassen, dann herein anrufen (Anmeldung und NAT noch offen). Die Notrufleitung nur in der Oberfläche prüfen, **nicht wählen**.
- [ ] **Schritt 2:** Nicht geprüfte Arten (Provider, Fritz!Box, TK-Anlage) ausdrücklich als „nur gegen das simulierte Amt geprüft“ festhalten.
- [ ] **Schritt 3:** Bericht `docs/superpowers/specs/<Datum>-eigenstaendiger-betrieb-bericht.md`, README-Abschnitt „Betrieb ohne CME“, `CLAUDE.md` (neue Dateien, `ANLAGE`, Stolpersteine, Testbefehle).
- [x] **Schritt 4:** Nach Rückfrage Merge und Push. Danach auf Max' Anlage wie bei Halt A prüfen.

## Abnahme

- [ ] `tests/run.sh` und `tests/anlage/los.sh` Exit 0
- [ ] Testanlage ohne CME telefoniert über eine echte Leitung in beide Richtungen
- [ ] Max' Anlage unverändert: Halten und Übernehmen iPhone ↔ Mac ↔ 8845
