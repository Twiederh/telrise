# Ansagemenü ohne CME – Umsetzungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Im Betrieb ohne CME hört ein Anrufer auf einer Rufnummer mit Menü eine vorgelesene Ansage und landet per Taste bei Anschluss, Gruppe, Postfach oder Untermenü, eingerichtet nur im Tab Anlage.

**Architecture:** Prüfung, Wählplan-Kontexte `[ivr-<id>]` und Sprachausgabe des Sprachmenüs wandern aus `vmapps.py` in ein gemeinsames Modul `menue.py`; die Unterschiede je Betriebsart (Wählplan je Aktion, erlaubte Ziele) kommen als Parameter. Ohne CME liegen Menüs in der Tabelle `menue`, `waehlplan.py` erzeugt ihre Kontexte, der Editor der Oberfläche ist ein gemeinsames Skript.

**Tech Stack:** Python/Flask, SQLite, Asterisk 20, Piper (piper-tts), ffmpeg, JavaScript ohne Framework, Testanlage in Docker

**Spec:** `docs/superpowers/specs/2026-12-15-ansagemenue-ohne-cme-design.md`

## Global Constraints

- Branch `ansagemenue-ohne-cme`. Kein Push auf `main` ohne Max' Ja, er startet dessen Anlage neu.
- Mit `ANLAGE=cme` oder ohne `ANLAGE` ändert sich nichts: Der Wählplan des Sprachmenüs bleibt Zeichen für Zeichen gleich (`tests/daten/ivr-cme-vorher.conf`, aufgenommen vor dem Umbau), API und Oberfläche des Tabs mit CME bleiben gleich, Hochladen einer Ansage bleibt dort.
- `kamailio/kamailio.cfg.template` wird nicht geändert.
- Ein Anrufer von draußen kommt über ein Menü nie nach draußen, an `*98`, `*8`, `110`/`112` oder auf ein Wählmuster von `[von-geraet]`.
- Ändern eines Menüs lädt nur den Wählplan neu (`dialplan reload`), kein Neustart von Asterisk.
- Grenzen wie mit CME: Name `RE_NAME` (1–40 Zeichen), Wartezeit 1–30 s (Vorgabe 5), Wiederholungen 1–5 (Vorgabe 2), Ansagetext 1–1500 Zeichen, Tempo 0,7–1,4, Tasten `1234567890*#`.
- Ohne CME: Menü-Nummer Pflicht, Regeln wie für Anschlüsse (`RE_NUMMER`, keine 11x), frei unter Anschlüssen, Gruppen und Menüs. Ansagetext Pflicht, kein Hochladen.
- Nur telrise schreibt in die Datenbank. Testcontainer heißen nie `cme-*`. `.github/workflows` nicht ändern. Keine Adressen und Kennwörter in Repo und Befehlen.
- Oberfläche, Protokoll und Commits deutsch. Commits enden mit `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Python-Tests: `tests/run.sh <name>` (Skripte mit `check()`, ohne Netz), Abläufe: `tests/anlage/los.sh <Nr>`.

## Review Focus

1. Ziel eines Menüs wird gelöscht oder ausgeschaltet (Anschluss, Gruppe, Postfach, Untermenü): wird mit „Wird noch benutzt: Menü …“ abgelehnt, das Menü zeigt nie ins Leere (Aufgabe 4).
2. Durchwahl an und eine Taste ist Anfang einer internen Nummer (Taste 2, Anschluss 21): Taste 2 wirkt nach 2 s, 21 stellt durch (Aufgabe 3).
3. Untermenüs im Kreis (1 → 2 → 1) und ein Menü, das auf sich selbst zeigen soll: Kreis erlaubt und erzeugbar, auf sich selbst abgelehnt mit Hinweis auf „wiederholen“ (Aufgabe 1 und 3).
4. Sprachausgabe scheitert oder lädt beim ersten Mal lange: Menü ist gespeichert, Anrufer hört die alte Ansage oder den Piepton, der Editor zeigt den Fehler und „Ansage erneut erzeugen“ (Aufgabe 4 und 5).
5. Anrufer von draußen tippt im Menü `110`, `*98`, `0049…` oder eine nicht vorhandene interne Nummer: „ungültige Eingabe“, kein Anruf am Amt (Aufgabe 3 und 6).

## Dateien

| Datei | Aufgabe |
|---|---|
| `menue.py` (neu) | Prüfen eines Menüs, Kontexte `[ivr-<id>]`, Sprachausgabe |
| `vmapps.py` | benutzt `menue.py`; `wahlplan()` auf Modulebene |
| `static/menue.js` (neu) | Editor eines Menüs für beide Tabs |
| `static/vmapps.js` | benutzt `static/menue.js` |
| `waehlplan.py` | `Daten.menues`, Menü-Kontexte, Rufnummer → Menü |
| `db.py` | Schritt 5: Tabelle `menue` |
| `anlage_asterisk.py` | Speichern, Löschen, Bezüge, Ansage, API |
| `static/anlage.js`, `static/anlage.html` | Karte „Ansagemenüs“, Ziel einer Rufnummer |
| `tests/anlage/szenarien.py`, `tests/anlage/docker-compose.test.yml` | Abläufe M1–M7, Sprachausgabe-Ersatz |

---

### Task 1: Gemeinsamer Kern `menue.py`, CME unverändert

**Files:**
- Create: `menue.py`, `tests/test_menue.py`
- Modify: `vmapps.py`
- Test: `tests/test_menue.py` (Vergleichsdateien `tests/daten/ivr-cme-vorher.json` und `.conf` liegen schon vor; sie wurden mit dem unveränderten Code aus `vmapps.py` erzeugt)

**Interfaces:**
- Produces (`menue.py`):
  - `class MenueFehler(ValueError)`
  - `TASTEN = [*"1234567890", "*", "#"]`, `RE_NAME` (aus `vmapps.py` übernommen)
  - `pruefen(body: dict, menues: list[dict], eigenes: dict | None, ziele: dict[str, tuple[Callable[[str], bool], str]], nummer_frei: Callable[[str], None], nummer_pflicht: bool = False) -> dict` — wie heute `ivr_input`. `ziele`: Aktion → (gültig?, Fehlertext) für alle Aktionen außer `ivr`, `repeat`, `hangup`; welche Aktionen erlaubt sind, ergibt sich aus den Schlüsseln von `ziele` plus `ivr`, `repeat`, `hangup`. `ivr` prüft der Kern selbst gegen `menues` (Zahl, vorhanden, nicht `eigenes`). `nummer_frei` wirft `MenueFehler`. Ergebnis enthält **keine** `id`.
  - `kontexte(menues: list[dict], durchwahl: list[str], aktion: Callable[[dict], list[str]], ansage: Callable[[dict], str], vorspann: Sequence[str] = ()) -> list[str]` — die Zeilen ab `""`, `"; <name>"`, `"[ivr-<id>]"` je Menü, wie heute der zweite Teil von `extensions`. `aktion` bekommt `{"action", "target"}` und liefert die Wählplan-Befehle (ohne `exten =>`/`same =>`). Durchwahl-Zeilen kommen aus `aktion({"action": "dial", "target": nr})`. `vorspann` steht direkt nach `Answer()`.
  - `ivr_ziele(m: dict) -> set[str]` — IDs (als Text) der Untermenüs, auf die `m` zeigt (Tasten, keine/falsche Eingabe).
  - `class Sprache(stimmen: Path)` mit `info() -> dict`, `eingabe(body: dict) -> tuple[str, str, float]`, `vorlesen(text, stimme, tempo) -> bytes`, `fuer_telefon(roh: bytes) -> bytes` — heute `tts_info`, `tts_input`, `synthesize`, `to_phone`, gleiche Texte und Grenzen; `STIMMEN` = heutiges `TTS_VOICES`. Ist die Umgebungsvariable `MENUE_SPRACHE_ERSATZ=1` gesetzt, liefert `vorlesen` 1 s Stille als WAV (16 bit, mono, 22050 Hz), ohne Piper, und `info()["available"]` ist `True`.
- Produces (`vmapps.py`): `wahlplan(d: dict, dn_numbers: list[str], sounds: Path, mbid: Callable[[str], str]) -> str` auf Modulebene (heute `extensions` in `register`); `AppError = menue.MenueFehler`; `register` gibt weiter `tools` mit den Schlüsseln `tts_info`, `tts_input`, `synthesize`, `to_phone` zurück (`recording.py` benutzt sie).

- [ ] **Step 1: Branch anlegen**

Run: `git switch -c ansagemenue-ohne-cme`

- [ ] **Step 2: Test schreiben**

`tests/test_menue.py`:
- `wahlplan(**aus ivr-cme-vorher.json)` mit `sounds` = Temp-Ordner, in dem für jede ID in `mit_ansage` eine Datei `ivr-<id>.wav` liegt, und `mbid = lambda n: f"mb{n}"` → gleich dem Inhalt von `ivr-cme-vorher.conf` (bei Abweichung `difflib.unified_diff` ausgeben).
- `pruefen` mit CME-Zielen: Untermenü auf sich selbst → `MenueFehler` mit „wiederholen“; Untermenü-ID gibt es nicht → Fehler; Wartezeit 0 und 31 → Fehler; fehlende `on_timeout` → `{"action": "hangup"}`; `repeat` bei `on_invalid` → Fehler; Aktion nicht in `ziele` (z. B. `queue`, wenn `ziele` sie nicht enthält) → Fehler „ungueltige Aktion“; `nummer_pflicht=True` und leere Nummer → Fehler.
- `kontexte` mit zwei Menüs im Kreis (1 → 2, 2 → 1) erzeugt beide Kontexte, je einmal.
- `ivr_ziele` findet Untermenüs in Tasten, `on_timeout` und `on_invalid`.
- `Sprache` mit `MENUE_SPRACHE_ERSATZ=1`: `vorlesen("Hallo", "de_DE-thorsten-medium", 1.0)` beginnt mit `b"RIFF"`; `eingabe({"text": ""})` → Fehler; Tempo 1,5 → Fehler; unbekannte Stimme → Fehler.

- [ ] **Step 3: Test laufen lassen, er scheitert**

Run: `tests/run.sh test_menue`
Expected: FEHLER (`ModuleNotFoundError: menue`)

- [ ] **Step 4: `menue.py` anlegen, `vmapps.py` darauf umstellen**

Code aus `vmapps.py` verschieben, nicht neu schreiben. `vmapps.extensions` wird `wahlplan()` (Fax-Teil und `[telrise-numbers]` bleiben in `vmapps.py`, die IVR-Kontexte kommen aus `menue.kontexte` mit `aktion` = heutigem `action_lines`, `ansage` = heutigem Pfad/`beep`, `vorspann=()`). `ivr_input` ruft `menue.pruefen` mit den heutigen Fehlertexten je Aktion; `check_free` wird `nummer_frei`. Die Löschprüfung „Das Menue wird noch verwendet“ benutzt `menue.ivr_ziele`.

- [ ] **Step 5: Tests laufen lassen**

Run: `tests/run.sh`
Expected: alle `ok`, besonders `test_menue`

- [ ] **Step 6: Commit**

```bash
git add menue.py vmapps.py tests/test_menue.py tests/daten/ivr-cme-vorher.json tests/daten/ivr-cme-vorher.conf
git commit -m "Sprachmenü: gemeinsamer Kern menue.py, Wählplan mit CME unverändert"
```

---

### Task 2: Gemeinsamer Editor `static/menue.js`

**Files:**
- Create: `static/menue.js`
- Modify: `static/vmapps.js`, `vmapps.py` (Route `/static/menue.js`), `static/index.html` oder das Nachladen in `voicemail.js` (wo `vmapps.js` geladen wird, dort `menue.js` davor)

**Interfaces:**
- Produces: `window.MenueEditor.oeffnen(el: HTMLElement, opt) -> void` und `MenueEditor.lesen(form) -> object` (Rumpf für PUT/POST, Form wie heute `readIvr`). `opt`:
  `{ menue: object|null, menues: [{id, name}], ziele: {dial: [{number, name}], voicemail: [{id, number}], queue?: [...], conf?: [...]}, freieNummer: bool, tasten: string[], sprache: {available, voices}, hochladen: bool, nummerPflicht: bool, aktionen: string[], urls: {speichern, ansageText, ansageDatei, anhoeren, probe, ansageLoeschen}, nachSpeichern(id) }`
  `ziele.dial` mit `freieNummer: true` → Eingabefeld mit Vorschlagsliste (wie heute), sonst Auswahlliste. Ohne `hochladen` fehlt das Formular zum Hochladen und „Ansage löschen“.

- [ ] **Step 1: Editor aus `vmapps.js` herausziehen**

`dialList`, `targetField`, `actionRow`, `openEditor`, `readIvr` und die Submit-Zweige `f-ivr`, `f-ivr-tts`, `f-ivr-greet` sowie Probehören wandern nach `static/menue.js`; `vmapps.js` ruft `MenueEditor.oeffnen` mit den heutigen URLs (`/api/vmapps/ivr…`), `freieNummer: true`, `hochladen: true`, `nummerPflicht: false`, `aktionen` = alle sieben.

- [ ] **Step 2: Im Demo-Modus prüfen, dass der Tab mit CME gleich aussieht und funktioniert**

Run: `TELRISE_DEMO=true python3 telrise.py` (bzw. wie im README für den Demo-Modus), dann im Browser: Menü anlegen, Tasten setzen, speichern, Ansage per Text erzeugen (ohne Piper: Fehlermeldung wie vorher), bearbeiten, löschen.
Expected: gleiche Felder, gleiche Meldungen wie vor dem Umbau; Konsole ohne Fehler.

- [ ] **Step 3: Commit**

```bash
git add static/menue.js static/vmapps.js vmapps.py static/index.html static/voicemail.js
git commit -m "Sprachmenü: Editor als gemeinsames Skript menue.js"
```

---

### Task 3: Wählplan ohne CME

**Files:**
- Modify: `waehlplan.py`
- Test: `tests/test_waehlplan.py`

**Interfaces:**
- Consumes: `menue.kontexte`
- Produces: `Daten.menues: list | tuple = ()`, Einträge wie die Menüs mit CME: `{"id": int, "number": str, "name": str, "timeout", "repeats", "direct", "keys", "on_timeout", "on_invalid", "tts"?: {...}, "ansage": bool}` (`ansage`: WAV vorhanden). `aktion_anlage(a: dict, d: Daten) -> list[str]`.

Wählplan je Aktion ohne CME:

| Aktion | Befehle |
|---|---|
| `dial` auf Anschluss oder Gruppe, die es gibt | `Playback(transfer)`, `Goto(von-geraet,<nr>,1)` |
| `voicemail` auf eingeschaltetes Postfach | `Set(POSTFACH=<nr>)`, `Goto(aufsprechen,s,1)` |
| `ivr` auf vorhandenes Menü | `Goto(ivr-<id>,s,1)` |
| `repeat` | `Goto(s,menu)` |
| `hangup` und jedes Ziel, das es nicht (mehr) gibt | `Playback(vm-goodbye)`, `Hangup()` |

Weiter:
- `vorspann = ["Set(CHANNEL(language)=de)"]`, Ansage `/etc/asterisk/cme/sounds/ivr-<id>` wenn `ansage`, sonst `beep`.
- Durchwahl: Nummern aller Anschlüsse und Gruppen.
- `[von-geraet]`: je Menü `exten => <number>,1,Goto(ivr-<id>,s,1)`.
- `[eigene]`: Rufnummer, deren `ziel` die Nummer eines Menüs ist → `Goto(ivr-<id>,s,1)` statt `Goto(von-geraet,<ziel>,klingeln)`.
- Die Kontexte stehen in `extensions_anlage.conf` nach `[eigene]`.

- [ ] **Step 1: Tests schreiben** (in `tests/test_waehlplan.py`, Daten aus `daten()` plus ein Menü 200 mit Durchwahl und Tasten 1 → Anschluss 21, 2 → Postfach 21, 3 → Menü 2, 4 → Anschluss 99 (gibt es nicht), Rufnummer `+4930271111` mit Ziel 200)
  - `[ivr-1]` existiert, enthält `Set(CHANNEL(language)=de)` direkt nach `Answer()` und `Set(TIMEOUT(digit)=2)`.
  - Taste 1 → `Goto(von-geraet,21,1)`; Taste 2 → `Set(POSTFACH=21)` nur wenn Postfach 21 eingeschaltet, sonst `Hangup()`; Taste 4 → `Hangup()`.
  - Durchwahl-Zeilen genau für 21, 22, 30; in `[ivr-*]` kommt kein `raus`, `notruf`, `abfragen`, `holen` und kein Muster (`exten => _`) vor.
  - `[von-geraet]` hat `exten => 200,1,Goto(ivr-1,s,1)`; `[eigene]` hat `exten => +4930271111,1,Goto(ivr-1,s,1)`.
  - Zwei Menüs im Kreis erzeugen ohne Fehler; Kontextnamen nicht doppelt (`kontexte()` im Test prüft das schon).
  - Ohne Menüs ist `extensions(daten())` gleich wie vorher (Vergleich mit einem vor der Änderung erzeugten Text im Test).

- [ ] **Step 2: Test laufen lassen, er scheitert**

Run: `tests/run.sh test_waehlplan`
Expected: FEHLER (`Daten` hat kein `menues`)

- [ ] **Step 3: `waehlplan.py` erweitern** wie in der Tabelle oben.

- [ ] **Step 4: Tests laufen lassen**

Run: `tests/run.sh test_waehlplan test_menue`
Expected: beide `ok`

- [ ] **Step 5: Commit**

```bash
git add waehlplan.py tests/test_waehlplan.py
git commit -m "Ohne CME: Ansagemenüs im Wählplan"
```

---

### Task 4: Datenbank, Speichern, Löschen, Ansage, API

**Files:**
- Modify: `db.py`, `anlage_asterisk.py`
- Test: `tests/test_anlage_asterisk.py`, `tests/test_db.py`

**Interfaces:**
- Consumes: `menue.pruefen`, `menue.ivr_ziele`, `menue.Sprache`, `Daten.menues`
- Produces:
  - `db.py`: `VERSION = 5`, Schritt 5: `CREATE TABLE IF NOT EXISTS menue (id INTEGER PRIMARY KEY, nummer TEXT NOT NULL UNIQUE, name TEXT NOT NULL, inhalt TEXT NOT NULL)` — `inhalt` JSON: `timeout, repeats, direct, keys, on_timeout, on_invalid, tts` (später auch Stichworte je Taste).
  - `Anlage.speichern("menue", key, b)` mit `key` = ID oder `"neu"`; Ergebnis `{"id": int}`. `b` wie der Rumpf mit CME plus `tts: {text, voice, speed}`.
  - `Anlage.ansage(id: int) -> str` erzeugt `sounds/ivr-<id>.wav` (unter `self.dir`) aus `tts`, gibt `""` oder den Fehlertext zurück.
  - `Anlage.loeschen("menue", key)`.
  - API: `PUT/DELETE /api/anlage/menue/<id|neu>` (in `ARTEN`), Antwort zusätzlich `id` und `ansage_fehler`; `POST /api/anlage/menue/<id>/ansage` (erneut erzeugen); `GET /api/anlage/menue/<id>/ansage` (WAV); `POST /api/anlage/sprache/probe` (WAV zum Probehören); `GET /api/anlage` liefert zusätzlich `menues` und `sprache` (`Sprache.info()`).
  - `MenueFehler` wird wie `AnlageError` mit 400 und `error` beantwortet.

Regeln:
- Ziele ohne CME: `dial` → Nummer eines Anschlusses oder einer Gruppe („Durchstellen: Anschluss oder Gruppe auswählen.“), `voicemail` → eingeschaltetes Postfach („Postfach auswählen.“). `queue`/`conf` nicht erlaubt.
- `nummer_frei`: wie `_frei` (Format, 11x, frei unter Anschlüssen, Gruppen, anderen Menüs). `_frei` prüft künftig auch Menü-Nummern.
- `tts.text` Pflicht, über `Sprache.eingabe`.
- Rufnummer: `ziel` darf Anschluss, Gruppe oder Menü-Nummer sein.
- Nummer eines Menüs ändern, auf das eine Rufnummer zeigt → „Wird noch benutzt: Rufnummer …“.
- „Wird noch benutzt“ zusätzlich bei: Anschluss/Gruppe ist `dial`-Ziel eines Menüs; Menü ist Ziel einer Rufnummer oder Untermenü eines anderen Menüs; Postfach ausschalten oder Anschluss/Gruppe löschen, solange ein Menü `voicemail` darauf zeigt. Text: `Menü <name>`.
- Ablauf PUT: speichern → `schreiben()` → wenn `tts` neu oder anders oder WAV fehlt: `ansage(id)`; scheitert sie, bleibt alles gespeichert, die alte WAV bleibt, Antwort `ok: true` mit `ansage_fehler`. Nach erfolgreicher Ansage noch einmal `schreiben()` (der Wählplan nennt dann die Datei statt `beep`).
- Löschen eines Menüs entfernt auch `sounds/ivr-<id>.wav`.

- [ ] **Step 1: Tests schreiben** (`tests/test_anlage_asterisk.py`, mit `MENUE_SPRACHE_ERSATZ=1`)
  - Menü 200 anlegen mit Taste 1 → 21 und Text → `id` 1, `sounds/ivr-1.wav` existiert, `extensions_anlage.conf` enthält `[ivr-1]` und `sounds/ivr-1`.
  - Nummer 21 (Anschluss) oder 110 für ein Menü → Fehler; Anschluss 200 anlegen, wenn Menü 200 existiert → Fehler.
  - `dial` auf `+4930271111` oder 99 → Fehler; `queue` → Fehler; `voicemail` auf ausgeschaltetes Postfach → Fehler.
  - Leerer Text → Fehler, nichts gespeichert.
  - Rufnummer mit Ziel 200 speichern geht; Menü 200 löschen → „Wird noch benutzt: Rufnummer +49…“; Nummer von 200 auf 201 ändern → derselbe Fehler.
  - Anschluss 21 löschen, solange Taste 1 → 21 → „Wird noch benutzt: Menü …“; Postfach 21 ausschalten, solange eine Taste dorthin zeigt → Fehler.
  - Menü 2 ist Untermenü von Menü 1: Menü 2 löschen → Fehler; Menü 1 → Untermenü 1 → Fehler mit „wiederholen“.
  - Sprachausgabe scheitert (Ersatz aus, Piper fehlt im Testimage oder `vorlesen` per Monkeypatch mit Fehler): PUT liefert `ok` und `ansage_fehler`, Menü gespeichert, Wählplan nennt `beep`.
  - Menü löschen entfernt die WAV.
  - `tests/test_db.py`: Stand 4 → 5 legt `menue` an, Daten bleiben; die bisherigen Prüfungen auf `user_version == 4` auf 5 anpassen.

- [ ] **Step 2: Tests laufen lassen, sie scheitern**

Run: `tests/run.sh test_anlage_asterisk test_db`
Expected: FEHLER

- [ ] **Step 3: `db.py` und `anlage_asterisk.py` umsetzen** nach den Regeln oben; `Anlage.daten()` füllt `menues` (JSON aus `inhalt`, `number` = `nummer`, `ansage` = WAV vorhanden).

- [ ] **Step 4: Alle Python-Tests laufen lassen**

Run: `tests/run.sh`
Expected: alle `ok`

- [ ] **Step 5: Commit**

```bash
git add db.py anlage_asterisk.py tests/test_anlage_asterisk.py tests/test_db.py
git commit -m "Ohne CME: Ansagemenüs speichern, löschen, vorlesen"
```

---

### Task 5: Tab Anlage

**Files:**
- Modify: `static/anlage.js`, `static/anlage.html`, `anlage_asterisk.py` (Route `/static/menue.js`, falls im Betrieb ohne CME noch nicht ausgeliefert)

**Interfaces:**
- Consumes: `MenueEditor.oeffnen`, API aus Aufgabe 4

- [ ] **Step 1: Karte „Ansagemenüs“** zwischen Gruppen und Rufnummern: Tabelle Name, Nummer, Ansage (▶ oder „keine Ansage“), Rufnummern mit diesem Ziel, Bearbeiten, Löschen; „+ Neues Menü“. Editor: `MenueEditor.oeffnen` mit `freieNummer: false`, `hochladen: false`, `nummerPflicht: true`, `aktionen: ["dial","ivr","voicemail","repeat","hangup"]`, `ziele.dial` = Anschlüsse und Gruppen, `ziele.voicemail` = eingeschaltete Postfächer. Text der Ansage wird mit dem Menü gespeichert (ein Knopf „Speichern“); `ansage_fehler` erscheint als Meldung mit Knopf „Ansage erneut erzeugen“. Während des Speicherns ist der Knopf gesperrt und zeigt „Ansage wird erzeugt …“ (die erste Stimme lädt 60–110 MB).
- [ ] **Step 2: Ziel einer Rufnummer** als Auswahl mit Gruppen „Anschlüsse“, „Gruppen“, „Ansagemenüs“.
- [ ] **Step 3: Im Browser prüfen** auf der Testanlage (`BLEIBT=1 tests/anlage/los.sh S1`, dann Oberfläche über den Port der Testanlage): Menü anlegen, Ansage anhören, Ziel einer Rufnummer auf das Menü stellen, Fehler „Wird noch benutzt“ beim Löschen sehen, Menü löschen. Danach `tests/anlage/los.sh --weg`.
Expected: alles wie beschrieben, Konsole ohne Fehler.
- [ ] **Step 4: Commit**

```bash
git add static/anlage.js static/anlage.html anlage_asterisk.py
git commit -m "Tab Anlage: Ansagemenüs"
```

---

### Task 6: Abläufe auf der Testanlage

**Files:**
- Modify: `tests/anlage/szenarien.py`, `tests/anlage/docker-compose.test.yml` (`anlage-web`: `MENUE_SPRACHE_ERSATZ: "1"`)

**Interfaces:**
- Produces: `menue_anlegen(**w) -> int` (PUT `/api/anlage/menue/neu`, gibt `id`), `amt_tippt(tasten: str, nummer: str = NR1) -> None` (Amt ruft an, wartet nach dem Annehmen 2 s, schickt die Tasten per RFC 4733 und bleibt dran, z. B. `Application: SendDTMF` gefolgt von `Wait` über einen Kontext in `tests/anlage/amt/extensions.conf`), Dekorator `mit_menue(...)` nach dem Muster von `mit_postfach` (legt Leitungen, Menü 200 und Rufnummer NR1 → 200 an und räumt danach auf).

Abläufe:
- [ ] **M1** Amt ruft NR1, tippt 1 → Anschluss 21 klingelt (LABa), Annehmen, Ton in beide Richtungen.
- [ ] **M2** Taste 2 → Postfach 21: nach dem Auflegen `stand("21") == (1, 0)`, kein Gerät hat geklingelt.
- [ ] **M3** Taste 3 → Untermenü, dort 1 → Gruppe 30 klingelt.
- [ ] **M4** Keine Eingabe: nach Wartezeit × Wiederholungen legt Asterisk auf (Vorgabe `on_timeout` Auflegen), kein Gerät klingelt.
- [ ] **M5** Durchwahl: tippt 22 → Anschluss 22 klingelt; tippt 2 und wartet → Postfach (Taste 2).
- [ ] **M6** Tippt nacheinander in getrennten Anrufen `110`, `*98`, `00491701234567`, `99`: jeweils kein zweiter Kanal am Amt (`amt_gespraeche() == 1`), kein Gerät klingelt, Anruf endet.
- [ ] **M7** Gerät LABa wählt intern 200, tippt 1 → klingelt bei 21 (anderes Gerät desselben Anschlusses ausgenommen, wie bei direkten Anrufen).

- [ ] **Step 1: Abläufe schreiben**, **Step 2:** `tests/anlage/los.sh M1 M2 M3 M4 M5 M6 M7` → alle `ok`. **Step 3:** alle Abläufe `tests/anlage/los.sh` → alle `ok` (nichts anderes kaputt). **Step 4: Commit**

```bash
git add tests/anlage/szenarien.py tests/anlage/docker-compose.test.yml tests/anlage/amt/extensions.conf
git commit -m "Test: Abläufe M1–M7 für Ansagemenüs"
```

---

### Task 7: Dokumentation und Abnahme

**Files:**
- Modify: `CLAUDE.md` (Abschnitt „Betrieb ohne CME“, ein Punkt „Ansagemenüs“ wie bei Voicemail), `docs/superpowers/specs/2026-12-14-eigenstaendiger-betrieb-bericht.md` nicht ändern
- Create: `docs/superpowers/specs/2026-12-15-ansagemenue-ohne-cme-bericht.md` (wie der Voicemail-Bericht: was geht, was offen ist, Entscheidungen während der Umsetzung)

- [ ] **Step 1:** Doku und Bericht schreiben. Offen bleibt im Bericht: Tasten über die echte Leitung (Deutsche Giganetz), Test mit CME an Max' Anlage.
- [ ] **Step 2: Commit**

```bash
git add CLAUDE.md docs/superpowers/specs/2026-12-15-ansagemenue-ohne-cme-bericht.md
git commit -m "Ansagemenü ohne CME: Dokumentation und Bericht"
```

- [ ] **Step 3: Mit Max** (nicht selbstständig): Merge nach `main` erst nach seinem Ja und außerhalb eines Gesprächs; danach am Tab mit CME ein Menü öffnen und speichern, Anruf auf ein Menü mit CME; ohne CME am echten Anschluss Tasten vom Handy.
