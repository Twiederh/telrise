# Aufzeichnung ohne CME – Umsetzungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Im Betrieb `ANLAGE=asterisk` werden Gespräche über ausgewählte Leitungen und Konferenzräume aufgezeichnet. Das Ergebnis, die Oberfläche und die App-Schnittstelle sind dieselben wie mit CME.

**Architecture:** Asterisk zeichnet mit MixMonitor am Kanal der Leitung in das Volume `aufnahmen` auf. Konferenzen zeichnet das Bridge-Profil auf. Nach dem Auflegen legt ein Befehl `<id>.fertig` an. Der Recorder (`recorder/recorder.py`) bekommt einen zweiten Eingang für solche Dateien und wertet sie auf demselben Weg aus wie SIPREC: MP3, JSON, Abschrift, Mail. telrise (`aufnahme.py`) hört über AMI mit, kennt so die laufenden Aufnahmen, schaltet sie ein und aus und schreibt `<id>.info.json`. `recording.py` bekommt einen Treiber: Mit CME bleibt alles gleich, ohne CME liefert `aufnahme.py` Status, laufende Gespräche, Ein/Aus und die Leitungen.

**Tech Stack:** Python 3.12 (Flask, keine neuen Abhängigkeiten), Asterisk 20 (MixMonitor, ConfBridge), ffmpeg im Recorder, Docker Compose, Testanlage `tests/anlage/`.

**Spec:** `docs/superpowers/specs/2026-12-16-aufzeichnung-ohne-cme-design.md`

**Umsetzung abweichend:** `r()`/`t()` statt `bD` (Asterisk 20.6 kennt `D` nicht), siehe Bericht `docs/superpowers/specs/2026-12-16-aufzeichnung-ohne-cme-bericht.md`.

## Global Constraints

- Projektsprache Deutsch: UI-Texte, Protokoll, Kommentare, Commit-Messages. Commits enden mit `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Keine E-Mail-Adressen und keine Passwörter in Code, Tests, Commits oder Doku. Beispieladressen nur als `name@example.com`.
- `.github/workflows` nicht anfassen. Neue Dienste nutzen bestehende Images (`telrise-recorder`, `telrise-voicemail`, `telrise`).
- `ANLAGE=cme` bleibt Zeichen für Zeichen gleich. Dazu gehören `recording.py` (Ausgabe von `asterisk_conf`, Antworten von `/api/recording*`), der Wählplan mit CME und `features.py`/`konferenz.py` mit CME (`tests/daten/konferenz-cme-vorher.*`). `kamailio.cfg` wird nicht angefasst.
- Der SIPREC-Weg im Recorder ändert sein Verhalten nicht.
- Aufnahme-ID im Format `JJJJMMTT-HHMMSS-xxxxxx` (`RE_ID` in `recording.py`: `^[0-9]{8}-[0-9]{6}-[0-9a-f]{6}$`).
- Ergebnis-JSON mit denselben Feldern wie `recorder.process`: `id, start, duration, direction, internal, external, parties, channels, codec, file, size, partial, events, transcript, transcript_status, mailed, mail_error`. `direction` ist `in`, `out` oder `conf`.
- Stereo: links intern, rechts extern.
- Notrufe (Kontext `notruf`) werden nie aufgezeichnet. Interne Gespräche werden nicht aufgezeichnet.
- Ohne CME ist die Aufzeichnung standardmäßig aus (`enabled` false, `leitungen` leer).
- Im Modus `demand` startet der Wählplan keine Aufnahme. Nur telrise startet sie über AMI. Ist telrise aus, entsteht keine Aufnahme.
- Einstellungen stehen im DB-Dokument `telrise-recording` (neu: `leitungen`, Liste von Leitungs-IDs als Zahlen). Die Kopie `telrise-recording.json` liegt im Konfigurationsordner, der Recorder liest sie.
- Der Eingang liegt in Asterisk unter `/var/spool/asterisk/aufnahme` und im Recorder unter `/eingang` (Umgebung `EINGANG`). Das Volume heißt `aufnahmen`.
- Test nur gegen das simulierte Amt. 110/112 nie an einer echten Leitung.
- Neue Python-Tests als `tests/test_<name>.py` im Stil der bestehenden (ausführbar mit `python tests/test_x.py`, über `tests/run.sh`).

## Review Focus

- **Übernehmen mitten im Gespräch (`*8`, Replaces):** Es bleibt eine Aufnahme mit durchgehendem Ton, weil MixMonitor am Kanal der Leitung hängt. Test: R6.
- **telrise startet neu, während ein Gespräch läuft:** Die Aufnahme läuft weiter. Nach dem Neustart kennt telrise sie nicht mehr; der Recorder wertet sie trotzdem mit den Angaben aus `.fertig` aus. Test: Unit-Test in Task 1, Recorder ohne `info.json`.
- **Dateirechte:** Asterisk schreibt in `aufnahmen`, der Recorder (uid 10001) muss lesen und löschen können. Test: R1 läuft im echten Container.
- **Doppelte Auswertung:** Recorder-Neustart während einer Auswertung, oder `.fertig` kommt zweimal. Es darf höchstens eine Aufnahme je ID entstehen. Test: Unit-Test in Task 1.
- **Modus `demand` ohne Einschalten:** keine Datei, kein Eintrag in der Liste. Test: R5.

---

### Task 1: Recorder – Eingang für fertige Dateien

**Files:**
- Modify: `recorder/recorder.py`, `recorder/README.md` (Abschnitt „Betrieb ohne CME“)
- Create: `tests/test_recorder.py`

**Interfaces:**
- Produces:
  - Umgebung `EINGANG` (Standard `/eingang`).
  - Dateien im Eingang je ID:
    - `<id>.sln16`: Stereo, s16le, 16 kHz, verschachtelt; Kanal 0 = extern (von der Leitung), Kanal 1 = intern. Alternativ `<id>-r.sln16` (extern) und `<id>-t.sln16` (intern), mono. Konferenz: `<id>.wav` mono oder `<id>.sln16` mono, erkannt an `direction` `conf`.
    - `<id>.fertig`: JSON, vom Wählplan, nur aus gefilterten Werten: `{"richtung":"in|out|conf","leitung":"3","intern":"21","extern":"+4930…","format":"D|rt|mono"}`.
    - `<id>.info.json` (optional, von telrise, Vorrang vor `.fertig`): `{"direction","internal","external","parties":[{"number","name"}],"channels":[…],"events":[[sek, bool]…],"start":epoch}`.
  - Ergebnis in `REC_DIR` wie heute: `<id>.mp3`, `<id>.json` mit denselben Feldern.

- [ ] **Step 1: Tests schreiben.** Kleine Stereo-Datei mit ffmpeg erzeugen: 2 s, links Sinus 440 Hz, rechts Stille, s16le 16 kHz.
  - `test_eingang_stereo`: `.sln16`, `.fertig` mit `richtung` out, intern 21, extern +493012345678. Ein Durchlauf von `eingang_einmal()` ergibt `REC_DIR/<id>.mp3` und `.json` mit `direction` "out", `internal` "21", `external` "+493012345678", `channels` mit zwei Einträgen und `duration` ≈ 2.0 (±0,2). Links (intern) ist der Kanal aus Datei-Kanal 1. Pegel der MP3 per ffmpeg `astats` prüfen: der linke Kanal still, der rechte mit Ton. Der Eingang ist danach leer.
  - `test_eingang_info_vorrang`: `info.json` mit `internal` "22" und `events` [[0,true],[1.0,false]] ergibt `internal` "22" und `partial` true.
  - `test_eingang_ohne_fertig_wartet`: Ohne `.fertig` passiert nichts. Ist die Datei älter als 24 h, wird sie gelöscht.
  - `test_eingang_doppelt`: Zwei Durchläufe nacheinander ergeben genau eine Aufnahme. Ein zweites `.fertig` mit derselben ID nach der Auswertung wird verworfen.
  - `test_eingang_kurz`: kürzer als `min_secs`, keine Aufnahme, Eingang leer.
  - `test_eingang_konferenz`: Mono mit `richtung` conf ergibt `direction` "conf" und `channels` ["Konferenz"].
  - `test_eingang_ungueltige_id`: `../x.fertig` oder eine ID, die nicht zu `RE_ID` passt, wird ignoriert und nicht gelesen.
  - `test_siprec_unveraendert`: `classify` und `process` des SIPREC-Wegs mit einem kleinen künstlichen `Call` (zwei Ströme PCMA, Segmente) ergeben dieselbe JSON wie vor der Änderung. Erzeuge den erwarteten Wert vor dem Umbau aus dem alten Code und lege ihn als Fixture `tests/daten/recorder-siprec-vorher.json` ab, ohne `id`, `start` und `size`.
- [ ] **Step 2: Tests laufen lassen.** `tests/run.sh test_recorder` muss scheitern.
- [ ] **Step 3: Umbauen.**
  - `process(call)` teilt sich in das Erzeugen der PCM-Kanäle und eine gemeinsame `auswerten(rid, pcms, rate, meta, s)`. Diese macht MP3, JSON, Abschrift und Mail; der Code dafür wird nur verschoben.
  - Neu: `eingang_einmal()` mit einem Durchlauf über `EINGANG/*.fertig` und der Thread `eingang()`, der sie alle 2 s aufruft. Er wartet bis 5 s nach `.fertig` auf `info.json`.
  - Doppelte Auswertung verhindert eine Sperrdatei bzw. ein Umbenennen in `<id>.arbeit` vor der Auswertung.
  - Reste ohne `.fertig`, älter als 24 h, werden gelöscht. Der Eingang wird nach der Auswertung geleert.
  - `main()`:
    - Ohne `HOST_IP` startet nur der SIPREC-Teil nicht. Eingang, Aufräumen und Status laufen weiter.
    - `.status.json` bekommt `"eingang": true`, wenn der Eingang existiert.
- [ ] **Step 4: Tests laufen lassen.** `tests/run.sh test_recorder` ist grün.
- [ ] **Step 5: Commit.** `Recorder: Eingang für Aufnahmen aus Asterisk (Betrieb ohne CME)`

### Task 2: recording.py – Treiber, CME unverändert

**Files:**
- Modify: `recording.py`
- Create: `tests/test_recording.py`, Fixture(s) unter `tests/daten/recording-cme-vorher.*`

**Interfaces:**
- Produces:
  - `recording.register(app, router, apply, demo, ctx)` bleibt für CME gleich (Aufruf aus `vmapps.py`).
  - Neu: `recording.register_anlage(app, demo, ctx)` für den Betrieb ohne CME.
    - `ctx` enthält: `cfgdir`, `db`, `treiber` (Objekt mit den Methoden unten), `numbers()` → `[{"number","name"}]`, `mail_ready`, `vm_emails()` → `{nummer: adresse}`, `tts_info()`.
    - Gemeinsam genutzt werden die bisherigen Helfer: Einstellungen prüfen, `recordings()`, Dateien, `user_recordings`, `user_may`, `audio_path`, `delete_rec`, `app.config["RECORDING"]` mit denselben Schlüsseln.
  - Treiber-Methoden (von `aufnahme.py` in Task 3 umgesetzt):
    - `status() -> dict` wie `recorder_status()`
    - `active() -> list[dict]` (je Eintrag `id, start, recording, mode, numbers, events`)
    - `set(rid: str, on: bool) -> None`
    - `leitungen() -> list[{"id","name","aktiv"}]`
    - `notice(text: str) -> None` (spricht die Ansage nach `sounds/rec-notice.wav`)
    - `notice_exists() -> bool`
    - `apply(s: dict) -> None` (Wählplan neu, nach dem Speichern)
  - `GET /api/recording` ohne CME: dieselben Schlüssel wie mit CME. `router` ist `null`, dazu `anlage: true` und `leitungen: [...]`. `PUT /api/recording/settings` nimmt zusätzlich `leitungen` (IDs, nur vorhandene, sonst „Unbekannte Leitung“). `/api/recording/router` gibt es ohne CME nicht (404).

- [ ] **Step 1: Charakterisierungstests gegen den unveränderten Code** (CME, Demo-Modus wie in `tests/test_vmapps.py`):
  - `asterisk_conf` für zwei Einstellungen (mit und ohne `notice`, interne Nummern mit `+`, ein Fax).
  - JSON von `GET /api/recording` ohne zeitabhängige Felder.
  - `PUT /api/recording/settings` mit gültigen und ungültigen Werten, mit den Fehlertexten.
  - `POST /api/recording/active/<id>`.
  - Fixture ablegen. Die Tests sind grün.
- [ ] **Step 2: Tests für `register_anlage` mit einem Fake-Treiber.** Prüfen:
  - die Schlüssel von `GET /api/recording` (`anlage` true, `leitungen`)
  - das Speichern von `leitungen` (unbekannte ID ergibt 400 „Unbekannte Leitung: 9“), dass `apply` aufgerufen wird und `telrise-recording.json` geschrieben ist
  - `active` und `toggle` gehen an den Treiber
  - `/api/recording/router` ergibt 404
  - `RECORDING["set"]` ruft `treiber.set` auf
  - Der Prefix bzw. die Vorwahl für die Ansage gibt es ohne CME nicht. Die Prüfung „Mit … beginnt schon eine interne Rufnummer“ entfällt dort.
- [ ] **Step 3: Tests laufen lassen.** Sie scheitern.
- [ ] **Step 4: Umbauen.** Gemeinsame Teile auf Modulebene oder in eine innere Fabrik ziehen. Der CME-Weg ruft sie unverändert auf.
- [ ] **Step 5: Prüfen.** `tests/run.sh test_recording test_vmapps test_phoneapp` ist grün, die Fixture unverändert.
- [ ] **Step 6: Commit.** `Aufzeichnung: recording.py mit Treiber für den Betrieb ohne CME`

### Task 3: aufnahme.py – laufende Aufnahmen über AMI, Anbindung im Tab Anlage

**Files:**
- Create: `aufnahme.py`, `tests/test_aufnahme.py`
- Modify: `anlage_asterisk.py` (Registrierung, `TABS` mit `"recording"`), `static/tabs.js` nur falls der Tab dort fest an CME hängt

**Interfaces:**
- Consumes:
  - `recording.register_anlage` und die Treiber-Methoden aus Task 2.
  - `ami.py`: Ereignisse lesen wie in `halten.py`; Aktionen `MixMonitorMute`, `MixMonitor`, `Getvar`.
  - Sprachausgabe `menue.py` (`vorlesen`) wie für die Ansagemenüs.
- Produces:
  - `class Aufnahmen` (Treiber) mit den Methoden aus Task 2 und `ereignis(e: dict)` für AMI-Ereignisse.
  - Ausgewertete Ereignisse:
    - `UserEvent` `AufnahmeBeginn` mit `ID`, `Kanal`, `Richtung`, `Leitung`, `Intern`, `Extern`, `Modus`.
    - `BridgeEnter` des Leitungskanals: Die andere Seite gibt `intern` bei eingehenden Gesprächen. Über `Getvar ANLAGE_NR` am anderen Kanal, sonst über dessen CallerID-Nummer.
    - `Hangup` des Leitungskanals.
  - Nach `Hangup` schreibt telrise `<id>.info.json` in den Eingang. telrise braucht dafür das Volume `aufnahmen`, eingebunden unter `/data/aufnahme`, Umgebung `AUFNAHME_EINGANG`.
  - Modus `demand`, erstes `set(rid, True)`: AMI `MixMonitor` mit `Channel`, `File=<eingang-asterisk>/<id>.sln16`, `Options=bD` und `Command` wie im Wählplan (Task 4, gemeinsame Konstante `BEFEHL` in `aufnahme.py`). Danach `MixMonitorMute` mit `State` 0 bzw. 1, `Direction` both.
  - `events` zählen ab dem Start der Datei. Im Modus `always` ist das das `AufnahmeBeginn`; Option `b` fängt erst mit dem Verbinden an, deshalb verschiebt `BridgeEnter` den Nullpunkt dorthin.
  - Bei `demand` ohne Einschalten bleibt nichts im Eingang zurück.

- [ ] **Step 1: Tests mit AMI-Fake** (Muster: `tests/test_halten.py`):
  - Beginn → `active()` mit einer Aufnahme, `recording` true (`always`) bzw. false (`demand`).
  - `set(off)` → AMI `MixMonitorMute` mit `State: 1`.
  - `set(on)` bei `demand` → AMI `MixMonitor` mit `Options: bD`.
  - `BridgeEnter` → `intern` = 22.
  - `Hangup` → `info.json` mit `events` und `internal` 22, `active()` leer.
  - Unbekannte ID bei `set` → Fehler „Das Gespräch ist schon beendet.“
  - `leitungen()` aus der Tabelle `leitung`.
  - `notice()` schreibt `sounds/rec-notice.wav`. Die Sprachausgabe ist ein Fake wie in `tests/test_menue.py`.
- [ ] **Step 2: Tests laufen lassen.** Sie scheitern.
- [ ] **Step 3: Umsetzen.**
  - `anlage_asterisk.register` legt `Aufnahmen` an, hängt es an den bestehenden AMI-Ereignisstrom und ruft `recording.register_anlage` auf.
  - `TABS` bekommt `"recording"` nach `"phonebook"`.
  - `apply` schreibt den Wählplan neu und lädt ihn, wie das Speichern eines Menüs.
- [ ] **Step 4: Prüfen.** `tests/run.sh test_aufnahme test_anlage_asterisk test_recording` ist grün.
- [ ] **Step 5: Commit.** `Aufzeichnung ohne CME: laufende Aufnahmen über AMI (aufnahme.py)`

### Task 4: Wählplan und Konferenzen

**Files:**
- Modify: `waehlplan.py`, `konferenz.py` (nur Anlage-Teil), `anlage_asterisk.py` (Raumfeld `aufzeichnen`, `Daten.aufnahme`), `asterisk/etc-anlage/extensions.conf`, `asterisk/etc-anlage/modules.conf` (`app_mixmonitor`), Asterisk-Image: Skript `aufnahme-fertig` (`asterisk/`, im Dockerfile nach `/usr/local/bin`)
- Test: `tests/test_waehlplan.py`, `tests/test_konferenz.py`, `tests/test_anlage_asterisk.py`

**Interfaces:**
- Consumes: Einstellungen `telrise-recording` (`enabled`, `mode`, `notice`, `leitungen`) aus Task 2 und 3, `BEFEHL` aus `aufnahme.py`.
- Produces:
  - `Daten.aufnahme: dict`, Standard `{}`, Felder `enabled, mode, notice, leitungen, ansage` (WAV vorhanden).
  - Kontext `[aufnahme]` in `extensions_anlage.conf`, erzeugt von `waehlplan.extensions`. Je ausgewählter Leitung `exten => <id>,1,Return(<modus>)`. Fehlt sie oder ist `enabled` aus, gibt es den Kontext ohne Zeilen außer einem Kommentar.
  - Fester Teil in `extensions.conf`:
    - Kontext `[aufzeichnen]` mit Argument `in|out`. Er prüft `DIALPLAN_EXISTS(aufnahme,${LEITUNG},1)` und holt den Modus.
    - Er setzt `AUFNAHME_ID` aus `${STRFTIME(${EPOCH},,%Y%m%d-%H%M%S)}-` und 6 Hex-Zeichen aus `${RAND}`, gefiltert.
    - Bei `always`: `MixMonitor(/var/spool/asterisk/aufnahme/${AUFNAHME_ID}.sln16,bD,<BEFEHL>)`. Bei beiden Modi: `UserEvent(AufnahmeBeginn,…)`.
    - Aufruf in `amt-kanal` mit `out` und in `herein` mit `in`, vor `Goto(eigene…)`.
    - In `herein`, wenn aufgezeichnet wird und `notice` an ist und die Ansage existiert: `Progress()`, `Wait(0.3)`, `Playback(<sounds>/rec-notice,noanswer)`.
    - `notruf` ruft nichts davon auf.
  - `<BEFEHL>` ruft `/usr/local/bin/aufnahme-fertig` mit ID, Richtung, Leitung, intern und extern auf, alle mit `FILTER(0-9+,…)` bzw. `FILTER(0-9a-f-,…)`. Das Skript schreibt `<id>.fertig` als JSON (Format aus Task 1, `format` "D") und setzt Leserechte für den Recorder (uid 10001): Dateien 0664, Gruppe passend oder `chmod o+r`.
  - Konferenz: Raumfeld `aufzeichnen` (bool) im JSON `inhalt`. Die API nimmt es an, die Antwort enthält es. Mit CME bleibt `konferenz.profile` unverändert (Fixture).
    - Im Betrieb ohne CME bekommt ein Raum mit `aufzeichnen`, Aufzeichnung an und Modus `always` im Bridge-Profil `record_conference=yes`, `record_file=/var/spool/asterisk/aufnahme/konf-<id>.wav` und `record_command=/usr/local/bin/aufnahme-fertig konf …`. ConfBridge hängt an `record_file` einen Zeitstempel; das Skript benennt die Datei auf eine ID im `RE_ID`-Format um. Mit `record_file_timestamp` prüft das die Umsetzung in Task 5.
    - Ansage vor dem Betreten im Kontext `[conf-<id>]`, wenn aufgezeichnet wird.
  - Leitung löschen: Ihre ID verschwindet aus `leitungen` (`anlage_asterisk`).
- [ ] **Step 1: Tests.**
  - Wählplan:
    - `[aufnahme]` mit zwei Leitungen.
    - Ohne Aufnahme-Einstellungen ist die Ausgabe gleich der von heute; die Fixture der bestehenden Tests bleibt.
    - Konferenzprofil mit und ohne `aufzeichnen`.
    - CME-Konferenz-Fixture unverändert.
  - API:
    - `aufzeichnen` speichern und lesen.
    - Leitung löschen entfernt sie aus `leitungen`.
  - `extensions.conf`: Test, dass `notruf` kein `aufzeichnen` enthält und `amt-kanal`/`herein` es aufrufen (Text im festen Teil).
- [ ] **Step 2: Tests laufen lassen.** Sie scheitern.
- [ ] **Step 3: Umsetzen.**
- [ ] **Step 4: Prüfen.** `tests/run.sh` ist ganz grün.
- [ ] **Step 5: Commit.** `Aufzeichnung ohne CME: Wählplan, Konferenzräume, aufnahme-fertig`

### Task 5: Stack und Testanlage R1–R8

**Files:**
- Modify: `docker-compose.anlage.yml`, `tests/anlage/docker-compose.test.yml`, `tests/anlage/szenarien.py`, `tests/anlage/einrichten.py` (falls nötig), `tests/anlage/los.sh`, `asterisk/entrypoint.sh` (Ordner `aufnahme` anlegen, Rechte)

**Interfaces:**
- Consumes: alles aus Task 1–4.
- Produces:
  - Dienst `anlage-recorder` (`${IMAGE_PREFIX…}/telrise-recorder`, `cpu_shares: 4096`, `restart: unless-stopped`) im Netz `anlage`, ohne Ports.
    - Umgebung: `EINGANG=/eingang`, `REC_DIR=/recordings`, `REC_CONFIG=/config/telrise-recording.json`, `WHISPER_URL=${WHISPER_URL:-}`, `SMTP_*` wie bei Asterisk, `TZ`.
    - Volumes: `aufnahmen:/eingang`, `recordings:/recordings`, `config:/config:ro`.
  - Asterisk: `aufnahmen:/var/spool/asterisk/aufnahme`.
  - telrise: `aufnahmen:/data/aufnahme`, `recordings:/data/recordings`, `VM_REC_DIR=/data/recordings`, `AUFNAHME_EINGANG=/data/aufnahme`.
  - Testanlage: Recorder lokal gebaut (`build: ./recorder`, Image `anlagetest-recorder`). Der Kopf von `docker-compose.anlage.yml` nennt den neuen Dienst. `docker-compose.yml` und `docker-compose.traefik.yml` bleiben unberührt, denn sie sind der CME-Stack.
  - Abläufe R1–R8 wie im Entwurf, Abschnitt „Prüfung“. Jeder stellt die Einstellungen über die API von telrise ein und wartet bis 30 s auf `<id>.json` im Volume `recordings`.
    - Ton je Seite prüfen: Das Amt und das Test-Telefon senden unterschiedliche Töne, wie es die bestehenden Abläufe können. Pegel je Kanal per ffmpeg im Recorder-Container.
    - R2 prüft, dass das Amt vor dem 200 OK Ton bekommt (Early Media). Die Ansage ist in der Testanlage Stille aus `MENUE_SPRACHE_ERSATZ`; geprüft wird nur, dass 183 mit Ton vor dem 200 kommt.
    - R6 nutzt `*8` wie S-Abläufe.
    - R8 ruft 110 gegen das simulierte Amt.
  - `los.sh` meldet Fehler von MixMonitor im Asterisk-Protokoll (`MixMonitor.*(Cannot|Unable|failed)`) und Fehler im Recorder-Protokoll (`Auswertung fehlgeschlagen`).
- [ ] **Step 1: Abläufe R1–R8 schreiben.** Laufen lassen: `tests/anlage/los.sh R1 R2 R3 R4 R5 R6 R7 R8`. Zuerst scheitern sie, weil der Dienst fehlt.
- [ ] **Step 2: Stack und Testanlage ergänzen, Fehler beheben.** Die Option `D` und die Dateinamen von ConfBridge prüfen. Wo Asterisk anders arbeitet als im Entwurf angenommen, das Nötige anpassen und im Bericht vermerken (Task 7).
- [ ] **Step 3: Prüfen.** `tests/anlage/los.sh R1 R2 R3 R4 R5 R6 R7 R8` ist grün, danach der ganze Lauf `tests/anlage/los.sh` (alle Abläufe, auch S, A, V, M, K). Dazu `tests/run.sh`.
- [ ] **Step 4: Commit.** `Aufzeichnung ohne CME: Dienst im Stack, Abläufe R1–R8`

### Task 6: Oberfläche

**Files:**
- Modify: `static/recording.js`, `static/anlage.js` (Konferenzkarte: Häkchen „Aufzeichnen“)

**Interfaces:**
- Consumes: `GET /api/recording` mit `anlage`, `leitungen`, `router` null (Task 2). Raumfeld `aufzeichnen` (Task 4).
- Produces:
  - Bei `R.anlage` zeigt `recording.js` statt der Router-Karte eine Karte „Leitungen“: je Leitung ein Häkchen mit Namen, Speichern über `PUT /api/recording/settings` (`leitungen`). Die Router-Knöpfe und die Vorwahl der Ansage fehlen dort. Die Ansage bleibt Text mit Sprachausgabe, ohne Hochladen.
  - Hinweis auf § 201 StGB wie mit CME.
  - Konferenzraum: Häkchen „Aufzeichnen“. Ist der Modus „nur auf Wunsch“ oder die Aufzeichnung aus, steht daneben „Nur bei Aufzeichnung „immer“.“
  - Mit CME bleibt die Seite gleich.
- [ ] **Step 1: Umsetzen.** Bestehende Muster in `recording.js` und `anlage.js` nutzen. `tests/run.sh` ist grün. Die Prüfung im Browser macht der Controller selbst.
- [ ] **Step 2: Commit.** `Aufzeichnung ohne CME: Tab Aufzeichnung und Häkchen im Konferenzraum`

### Task 7: Bericht und Doku

**Files:**
- Create: `docs/superpowers/specs/2026-12-16-aufzeichnung-ohne-cme-bericht.md`
- Modify: `CLAUDE.md` (Tabelle „Betrieb ohne CME“ um `aufnahme.py`; neuer Punkt „Aufzeichnung“ im Abschnitt „Betrieb ohne CME“; Testanlage-Zeile mit R1–R8 und neuer Ablaufzahl), `recorder/README.md` (falls in Task 1 nicht schon geschehen)

- [ ] **Step 1: Bericht im Stil von `2026-12-15-konferenzen-ohne-cme-bericht.md` schreiben.** Inhalt:
  - was gebaut ist
  - Abweichungen vom Entwurf (z. B. Option `D`, Dateinamen von ConfBridge)
  - Grenzen
  - was offen ist
  - Die Ablaufzahl wird gezählt: `python3 -c` über die eindeutigen Schlüssel von `SCENARIOS` in `tests/anlage/szenarien.py`, nicht geschätzt.
- [ ] **Step 2: CLAUDE.md ergänzen.** Knapp, im Stil der Punkte „Konferenzen“ und „Spracherkennung“.
- [ ] **Step 3: Commit.** `Aufzeichnung ohne CME: Bericht und CLAUDE.md`
