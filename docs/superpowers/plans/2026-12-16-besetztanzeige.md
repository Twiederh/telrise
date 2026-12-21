# Besetztanzeige mit Kalender Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Die Apps zeigen eine Liste „Kollegen“ mit dem Zustand jedes internen Anschlusses (frei, klingelt, spricht, gehalten, im Termin, unbekannt), gespeist aus Asterisk bzw. CME, Kamailio und Kalendern, mit „unsichtbar“ und Heranholen.

**Architecture:** telrise setzt den Zustand je Anschluss in einem neuen Kern `praesenz.py` zusammen. Quellen: AMI-Mithörer ohne CME (`praesenz_ami.py`), presence-Abos bei der CME (in `sharedline.py`), Meldungen von Kamailio für Gespräche an Adressen (`x-telrise-gespraech`) und Kalender (`kalender.py`). Die Apps holen die Liste über `/client/v1/praesenz` und erfahren Änderungen über einen eigenen Zähler im Long-Poll, nicht über den Ereignispuffer.

**Tech Stack:** Python 3.12/Flask (telrise), `icalendar` + `recurring-ical-events` + `tzdata`, CalDAV per `requests` (REPORT, kein caldav-Paket), Asterisk 20 AMI und Wählplan, Kamailio-Template, SwiftUI (iOS/Mac), Win32/C++ (Windows).

**Spec:** `docs/superpowers/specs/2026-12-16-blf-chat-domains-design.md`, Abschnitte „Bezug: alles je Anschluss“ und „Schritt 2: Besetztanzeige“.

## Global Constraints

- Alles gehört zur **Anschlussnummer**, nicht zur Person: „unsichtbar“, Auswahl/Reihenfolge, Kalender. Auf der Benutzerseite pflegt man die eigenen Nummern (`numbers` in `telrise-users`); hat eine Nummer mehrere Benutzer, dürfen alle sie ändern.
- Zustände (API-Werte): `frei`, `klingelt`, `spricht`, `gehalten`, `termin`, `unbekannt`. Farben: frei grün, klingelt gelb, spricht rot, gehalten orange, im Termin violett, unbekannt grau. Vorrang: `spricht` > `gehalten` > `klingelt` > `termin` > `frei`.
- Unsichtbar oder Quelle für Gespräche nicht verfügbar: andere sehen `unbekannt` (Termin zählt dann noch: `termin` statt `unbekannt`; unsichtbar zeigt immer `unbekannt`). Was eine Quelle nicht liefern kann, ist nie `frei`.
- Ein Unsichtbarer bleibt in der Liste der anderen, Anrufen geht weiter.
- Standardliste: alle internen Anschlüsse der ganzen Anlage außer vom Administrator verborgenen und der eigenen Nummer; jeder kann ausblenden und umsortieren (gespeichert in telrise).
- Anderen gezeigt wird nur „im Termin bis HH:MM“. Titel, Ort und Teilnehmer werden nie gespeichert, nie protokolliert, nie ausgeliefert.
- Kalender-Links und Kennwörter verschlüsselt mit `geheim.Geheim` (Schlüssel `ANLAGE_KEY_FILE` oder `<cfgdir>/anlage.key`); die API liefert nur „gesetzt“ und den Hostnamen. Im Protokoll höchstens Hostname und Status.
- Kalender: ICS nur `https://` (Ausnahme `KALENDER_HTTP_ERLAUBT=1` nur für die Testanlage), CalDAV-URL `https://`. Abruf alle 300 s je Quelle mit Zufallsversatz 0–60 s, Zeitlimit 15 s.
- Zählt nicht: ganztägige Termine, `TRANSP:TRANSPARENT`, `STATUS:CANCELLED`, eigene Einladung mit `PARTSTAT=DECLINED` (eigen = ATTENDEE `mailto:` gleich einem Schlüssel/einer E-Mail der Benutzer dieser Nummer in `telrise-users`). Schlagworte: Groß-/Kleinschreibung egal, Teilwort im Titel genügt, leer = jeder Termin zählt.
- Kein Push für Präsenz. Statusanzeige nur bei geöffneter App.
- Der Ereignispuffer `/client/v1/events` (100 Einträge) bekommt **keine** Präsenz-Ereignisse; Präsenz läuft über einen eigenen Zähler. Ohne den neuen Parameter verhält sich der Long-Poll genau wie vorher.
- `ANLAGE=cme`: `kamailio.cfg` ändert sich nur um `route[GESPRAECH_MELDEN]` und ihre Aufrufe (Fixture `tests/daten/kamailio-vorher.cfg` wird genau darum ergänzt, wie in Schritt 1 für `DOMAIN_PRUEFEN`). Keine Konfigurationsänderung an der CME ohne Freigabe des Nutzers; `allow watch` an allen DNs ist seit 16.12. gesetzt und gespeichert.
- Heranholen ohne CME: `**<Nummer>` nur in `[von-geraet]`, nur für Anschlüsse. Mit CME gibt es keinen Knopf (CME hat kein gerichtetes Heranholen eingerichtet).
- UI-Texte, Protokolle und Commit-Messages deutsch. Keine E-Mail-Adressen und Passwörter in Code, Tests oder Commits. Commits enden mit `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

- Kalenderserver antwortet nicht oder sehr langsam: andere Quellen und `liste()` dürfen nicht warten; nach 15 s Fehler „Zeitüberschreitung“, Status fällt auf „nicht im Termin“ zurück (Test in Task 3).
- AMI-Verbindung bricht ab oder telrise startet mitten im Gespräch neu: kein hängendes `spricht`/`frei`; bis zur Neuverbindung `unbekannt`, danach Bestand über `CoreShowChannels` neu (Test in Task 6).
- Termine über Mitternacht, über den Sommerzeitwechsel, ohne `DTEND` (nur `DURATION` oder gar nichts), in „floating time“ (ohne Zeitzone = Europe/Berlin): richtiges „bis“ (Tests in Task 2).
- Anschluss wird gelöscht, umbenannt oder neu angelegt: Liste folgt binnen 60 s; Auswahl und Kalender einer gelöschten Nummer stören nicht (Test in Task 1).
- Alte Apps ohne Parameter `praesenz` im Long-Poll: werden durch Präsenzwechsel nicht aufgeweckt, Antwort wie vorher plus Feld `praesenz` (Test in Task 4).

---

### Task 1: Kern `praesenz.py` (Zustand, Einstellungen, Liste)

**Files:**
- Create: `praesenz.py`
- Test: `tests/test_praesenz.py`

**Interfaces:**
- Consumes: `db.open_db(cfgdir)` (Dokument-API `get/put`), `geheim.Geheim(datei)` (`zu(text)->bytes`, `auf(blob)->str|None`).
- Produces (alle späteren Tasks):
  - `normal(nr: str) -> str`: wie `phoneapp.tail` (letzte 8 Ziffern, kürzere unverändert), hier neu definiert, damit `praesenz.py` nichts aus `phoneapp` importiert.
  - `class Praesenz(db, nummern: Callable[[], list[dict]], geheim: Geheim, uhr=time.time)`; `nummern()` liefert `[{"number","name"}]` (= `app.config["ANLAGE"].numbers`), wird höchstens alle 60 s neu gelesen.
  - `gespraech(quelle: str, nummer: str, kennung: str, zustand: str | None) -> None`: setzt/entfernt den Zustand eines Kanals/Dialogs (`klingelt|spricht|gehalten`, `None` = weg). Quellen: `"ami"`, `"cme"`, `"kamailio"`.
  - `quelle_status(quelle: str, verfuegbar: bool) -> None`: `False` löscht alle Kanäle dieser Quelle; solange keine Gesprächsquelle (`ami` bzw. `cme`) verfügbar ist, gilt jede Nummer als unbekannt (außer `termin`).
  - `kalender_intervalle(nummer: str, quelle_id: str, intervalle: list[tuple[float, float]]) -> None` und `kalender_weg(nummer, quelle_id)`.
  - `zustand(nummer: str) -> tuple[str, float | None]` (Zustand, „bis“ als Epoch nur bei `termin`).
  - `liste(ext: str) -> dict` (Format siehe Task 4), `stand: int` (steigt bei jeder sichtbaren Änderung), `beobachter: list[Callable[[], None]]` (wird nach jeder Erhöhung von `stand` aufgerufen).
  - `einstellungen(nummer) -> dict`, `setze_unsichtbar(nummer, an: bool)` (wirft `Gesperrt`, wenn fest), `setze_auswahl(nummer, aus: list[str], reihenfolge: list[str])`, `admin() -> list[dict]`, `setze_admin(nummer, verborgen: bool, unsichtbar_fest: bool)`, `class Gesperrt(Exception)`.
  - DB-Dokument `praesenz` = `{"anschluesse": {<normal(nr)>: {"unsichtbar": bool, "aus": [...], "reihenfolge": [...], "kalender": {"schlagworte": [...], "quellen": [...]}}}, "admin": {<normal(nr)>: {"verborgen": bool, "unsichtbar_fest": bool}}}`. Quellen-Felder legt Task 3 fest.
  - `heranholen: bool` (Konstruktor-Argument, Standard `False`).

- [ ] **Step 1: Write the failing tests** in `tests/test_praesenz.py` (Stil wie `tests/test_domains.py`: einfache Funktionen, am Ende aufgerufen, `tests/run.sh` startet die Datei). Mit Fake-DB im Temp-Ordner, fester Uhr und `nummern` = 21 Max, 22 Küche, 23 Büro:
  - `test_vorrang`: Kanäle `spricht` und `klingelt` auf 22 → `zustand("22") == ("spricht", None)`; `gehalten` + `klingelt` → `gehalten`; nur Termin bis T → `("termin", T)`; Termin und `klingelt` → `klingelt`.
  - `test_mehrere_kanaele`: zwei Kanäle auf 21, einer `spricht`, einer weg → `spricht`; beide weg → `frei`.
  - `test_quelle_weg`: `quelle_status("ami", False)` → alle `unbekannt`; mit laufendem Termin `termin`; danach `quelle_status("ami", True)` → `frei`.
  - `test_unsichtbar`: `setze_unsichtbar("22", True)` → in `liste("21")` steht 22 mit `zustand == "unbekannt"` und ohne `bis`, auch bei `spricht`; Eintrag bleibt in der Liste.
  - `test_fest_unsichtbar`: `setze_admin("22", False, True)` → `setze_unsichtbar("22", False)` wirft `Gesperrt`; `liste("22")["unsichtbar_fest"] is True`.
  - `test_verborgen`: `setze_admin("23", True, False)` → 23 fehlt in `liste("21")`.
  - `test_auswahl`: `setze_auswahl("21", aus=["22"], reihenfolge=["23","22"])` → `liste("21")["kollegen"]` = 23, 22 (22 mit `ausgeblendet: True`); eigene Nummer 21 nie enthalten.
  - `test_nummern_folgen` (Review Focus): `nummern` liefert danach nur 21 und 24 „Neu“; nach 61 s Uhr: 22/23 fehlen, 24 erscheint ans Ende; Auswahl mit 22 stört nicht.
  - `test_stand_und_beobachter`: Zustandswechsel erhöht `stand` genau einmal und ruft jeden Beobachter; gleicher Zustand erneut gesetzt → keine Erhöhung.
  - `test_normal`: `+4930274191283` und `4191283`-Varianten: `normal("+49 3027 4191283") == "74191283"`, `normal("21") == "21"`.

- [ ] **Step 2: Run** `tests/run.sh test_praesenz` → FAIL (Modul fehlt).

- [ ] **Step 3: Implement `praesenz.py`** mit den Signaturen oben. Ein `threading.Lock` um alle Zustände; Beobachter außerhalb des Locks aufrufen. Kanäle als `{(quelle, kennung): (nummer, zustand)}`.

- [ ] **Step 4: Run** `tests/run.sh test_praesenz` → alles ok.

- [ ] **Step 5: Commit** `praesenz.py tests/test_praesenz.py`, Message „Besetztanzeige: Kern (Zustand, Einstellungen, Liste)“.

---

### Task 2: Kalender auswerten (`kalender.py`, ohne Netz)

**Files:**
- Create: `kalender.py`, `tests/test_kalender.py`, `tests/daten/kalender/*.ics`
- Modify: `requirements.txt` (`icalendar`, `recurring-ical-events`, `tzdata`)

**Interfaces:**
- Produces: `intervalle(ics: bytes, schlagworte: list[str], eigene: set[str], von: float, bis: float) -> list[tuple[float, float]]` — zählende Termine im Fenster als Epoch-Paare, sortiert, überlappende zusammengefasst. `eigene` = kleingeschriebene E-Mail-Adressen für `PARTSTAT=DECLINED`. Wirft `KalenderFehler(text)` bei nicht lesbarem ICS.
- `termin_bis(intervalle, jetzt: float) -> float | None`: Ende des Intervalls, in dem `jetzt` liegt (nach Zusammenfassen: Ende der zusammenhängenden Kette).

- [ ] **Step 1: Write fixtures and failing tests.** Feste ICS-Dateien in `tests/daten/kalender/`, Uhr Europe/Berlin:
  - `woechentlich.ics`: `RRULE:FREQ=WEEKLY;BYDAY=MO` 10:00–11:00 Europe/Berlin, `EXDATE` an einem Montag, ein geänderter Einzeltermin (`RECURRENCE-ID`, 14:00–15:30). Test: der ausgenommene Montag fehlt, der geänderte liegt 14:00–15:30.
  - `zonen.ics`: Termin in `America/New_York` 09:00–10:00 → 15:00–16:00 Berlin; Termin in UTC (`Z`); Termin ohne Zeitzone (floating) 12:00 gilt als Berlin.
  - `sommerzeit.ics`: täglich 08:00–09:00 über den 29.03.2026 → immer 08:00 Ortszeit.
  - `mitternacht.ics`: 23:00–01:00 → `termin_bis` um 23:30 = 01:00 des Folgetags.
  - `dauer.ics`: `DURATION:PT45M` statt `DTEND`; ein Termin nur mit `DTSTART` (Datum-Zeit) zählt 0 s und ist nicht enthalten.
  - `ausnahmen.ics`: ganztägig (`VALUE=DATE`), `TRANSP:TRANSPARENT`, `STATUS:CANCELLED`, Einladung mit `ATTENDEE;PARTSTAT=DECLINED:mailto:anna@example.org` → mit `eigene={"anna@example.org"}` keiner zählt; mit `eigene=set()` zählt die Einladung.
  - `schlagworte.ics`: Titel „Kundentermin Müller“, „Mittag“, ein Termin ohne `SUMMARY`. `schlagworte=["kunde"]` → nur der erste; `[]` → alle drei; `["KUNDE"]` wie `["kunde"]`.
  - `ueberlapp.ics`: 10:00–11:00 und 10:30–12:00 → ein Intervall 10:00–12:00, `termin_bis` um 10:15 = 12:00.
  - `kaputt.ics`: kein gültiges ICS → `KalenderFehler`.

- [ ] **Step 2: Run** `tests/run.sh test_kalender` → FAIL.

- [ ] **Step 3: Implement `kalender.py`** mit `recurring_ical_events.of(cal).between(von, bis)`; Titel nur im Speicher der Funktion, nie zurückgeben. Pakete in `requirements.txt` ohne Versionsbindung nach oben (`>=` wie die übrigen).

- [ ] **Step 4: Run** `tests/run.sh test_kalender` → ok (das Test-Image baut mit den neuen Paketen neu).

- [ ] **Step 5: Commit** `kalender.py requirements.txt tests/test_kalender.py tests/daten/kalender/`, Message „Besetztanzeige: Kalender auswerten (ICS, Wiederholungen, Zeitzonen)“.

---

### Task 3: Kalender abrufen (ICS, CalDAV, Zeitplan, Geheimnisse)

**Files:**
- Modify: `kalender.py`, `praesenz.py`
- Test: `tests/test_kalender_abruf.py`

**Interfaces:**
- Consumes: Task 1 (`Praesenz.kalender_intervalle`, `kalender_weg`, Dokument `praesenz`), Task 2 (`intervalle`).
- Produces:
  - Quelle im Dokument: `{"id": "<8 hex>", "art": "ics"|"caldav", "url": "<Geheim-Token als str>", "host": "<Hostname>", "benutzer": "", "kennwort": "<Geheim-Token als str>"|""}`. `art` `"geraet"` ist für Schritt 4 reserviert und wird jetzt mit `ValueError("Quelle nicht unterstützt.")` abgelehnt.
  - `holen(quelle: dict, klartext_url: str, kennwort: str, von: float, bis: float, http=requests) -> bytes`: ICS per GET; CalDAV per `REPORT` (Depth 1, `calendar-query` mit `time-range` von/bis, Basic-Auth), alle `calendar-data` zu einem VCALENDAR zusammengefügt. Fehler → `KalenderFehler` mit Text „Anmeldung abgelehnt (401)“, „Nicht gefunden (404)“, „Zeitüberschreitung“, „Kein Kalender“ (Antwort ohne VCALENDAR/multistatus), sonst „Fehler <Status>“.
  - In `Praesenz`: `kalender_quelle_neu(nummer, art, url, benutzer, kennwort) -> dict` (prüft Schema `https://`, außer `KALENDER_HTTP_ERLAUBT=1`; ruft sofort einmal ab und gibt `{"id", "art", "host", "benutzer", "kennwort_gesetzt", "status"}` zurück, gespeichert wird auch bei Fehler), `kalender_quelle_weg(nummer, id)`, `setze_schlagworte(nummer, liste)` (höchstens 30, je 1–40 Zeichen, getrimmt, doppelte entfernt), `kalender_status(nummer) -> list[dict]` mit `{"id","art","host","benutzer","kennwort_gesetzt","ok","fehler","stand"}`.
  - `Praesenz.kalender_starten()`: ein Hintergrund-Thread, der jede Quelle alle 300 s + `random.uniform(0, 60)` abruft (Fenster jetzt−1 h bis jetzt+24 h), parallel höchstens 4 Abrufe (ThreadPoolExecutor), Fehler → `kalender_intervalle(..., [])` und Status mit Fehlertext.

- [ ] **Step 1: Write failing tests** mit einem Fake für `http` (Objekt mit `get`/`request`, das feste Antworten oder `requests.Timeout` liefert):
  - `test_ics_ok`: Fake liefert `woechentlich.ics`; Status `ok`, Intervalle gesetzt.
  - `test_caldav_report`: Fake prüft Methode `REPORT`, Header `Depth: 1`, Basic-Auth, `time-range` im Body; Antwort multistatus mit zwei `calendar-data` → beide Termine zählen.
  - `test_fehlertexte`: 401, 404, Timeout, HTML statt ICS → die vier Texte oben; danach `zustand()` ohne `termin`.
  - `test_langsam_blockiert_nicht` (Review Focus): eine Quelle hängt 2 s (Fake mit `time.sleep`), `liste()` antwortet in < 0,2 s.
  - `test_geheim`: nach `kalender_quelle_neu` steht im Dokument weder die URL noch das Kennwort im Klartext (Suche im JSON-Text), `kalender_status` liefert nur `host` und `kennwort_gesetzt: True`; `Geheim.auf` des gespeicherten Tokens ergibt die URL.
  - `test_nur_https`: `http://` → `ValueError("Nur https-Links.")`; mit `KALENDER_HTTP_ERLAUBT=1` erlaubt.
  - `test_kein_titel_im_protokoll`: `capsys`/umgeleitetes stdout während eines Abrufs enthält weder Titel noch URL-Pfad.

- [ ] **Step 2: Run** `tests/run.sh test_kalender_abruf` → FAIL.

- [ ] **Step 3: Implement** die Funktionen. `host` = `urllib.parse.urlsplit(url).hostname`. Protokollzeilen höchstens `Kalender <nummer>/<id> <host>: <status>`.

- [ ] **Step 4: Run** `tests/run.sh test_kalender_abruf test_praesenz test_kalender` → ok.

- [ ] **Step 5: Commit**, Message „Besetztanzeige: Kalender abrufen (ICS, CalDAV), verschlüsselt“.

---

### Task 4: Schnittstellen (Apps, Benutzerseite, Administrator) und Long-Poll

**Files:**
- Create: `praesenz_web.py`
- Modify: `phoneapp.py` (Long-Poll, Aufruf von `praesenz_web.register` neben `domains.register`), `portal.py` (`RULES`)
- Test: `tests/test_praesenz_api.py`

**Interfaces:**
- Consumes: Task 1/3 (`Praesenz`), `app.config["ANLAGE"].numbers`, `app.config["AUTH"]["whoami"]`, Dokument `telrise-users`.
- Produces:
  - `praesenz_web.register(app, db, cfgdir) -> Praesenz`; legt `app.config["PRAESENZ"]` an, startet `kalender_starten()` (nicht in `TELRISE_DEMO`), `heranholen = app.config["ANLAGE"].name != "cme"`.
  - `GET /client/v1/praesenz?ext=` → `{"ok": true, "stand": int, "heranholen": bool, "unsichtbar": bool, "unsichtbar_fest": bool, "kollegen": [{"nummer", "name", "zustand", "bis"?: "HH:MM", "ausgeblendet": bool}]}` in Auswahl-Reihenfolge (erst `reihenfolge`, Rest nach Nummer). `bis` als Ortszeit `HH:MM` (Europe/Berlin bzw. `TZ`).
  - `PUT /client/v1/praesenz/auswahl` Body `{"ext", "aus": [...], "reihenfolge": [...]}`; `PUT /client/v1/praesenz/unsichtbar` Body `{"ext", "an": bool}` → 409 `{"ok": false, "error": "Vom Administrator festgelegt."}` bei fest.
  - Long-Poll `GET /client/v1/events`: neuer optionaler Parameter `praesenz=<int>`; Antwort enthält immer `"praesenz": <stand>`. Nur wenn der Parameter da ist, endet das Warten auch, sobald `stand != praesenz`. `phoneapp` hängt einen Beobachter an, der `events_cv.notify_all()` aufruft.
  - Benutzer: `GET /api/praesenz/mein` → `{"ok", "nummern": [{"nummer", "name", "unsichtbar", "unsichtbar_fest", "schlagworte", "quellen": kalender_status}]}` nur für eigene Nummern; `PUT /api/praesenz/mein/<nr>` Body `{"unsichtbar"?, "schlagworte"?}`; `POST /api/praesenz/mein/<nr>/quellen` Body `{"art", "url", "benutzer", "kennwort"}`; `DELETE /api/praesenz/mein/<nr>/quellen/<id>`.
  - Administrator: `GET /api/praesenz/admin` → `{"ok", "anschluesse": [{"nummer", "name", "verborgen", "unsichtbar_fest"}]}`; `PUT /api/praesenz/admin/<nr>` Body `{"verborgen", "unsichtbar_fest"}`.
  - `portal.RULES`: `GET /api/praesenz/mein` mit `always`; `PUT|POST|DELETE` unter `/api/praesenz/mein/<nr>...` mit neuer Prüfung `chk_nummer` (Nummer per `normal()` in den eigenen Nummern). `/api/praesenz/admin` bleibt nur für Administratoren.

- [ ] **Step 1: Write failing tests** (Muster `tests/test_domains_api.py` / `tests/test_phoneapp.py`, Flask-Testclient, `TELRISE_DEMO=true`):
  - `test_client_liste`: Format und Reihenfolge wie oben; ohne gültigen App-Schlüssel 401.
  - `test_client_unsichtbar_fest_409`.
  - `test_longpoll_alt_unveraendert` (Review Focus): ohne `praesenz`-Parameter weckt ein Zustandswechsel den Long-Poll nicht (Antwort erst nach `wait`, `events == []`), Feld `praesenz` vorhanden.
  - `test_longpoll_praesenz`: mit `praesenz=<alter Stand>` und `wait=5` endet der Aufruf nach einem Zustandswechsel in < 1 s mit neuem `praesenz`.
  - `test_held_geht_nicht_verloren`: 150 Zustandswechsel, dann `notify_event(21, held)` → `held` kommt beim nächsten Long-Poll an.
  - `test_benutzer_nur_eigene`: Benutzer mit Nummer 21 darf `PUT /api/praesenz/mein/21`, bekommt 403 für 22; `GET /api/praesenz/mein` enthält nur 21; `/api/praesenz/admin` → 403.
  - `test_quelle_api_ohne_geheimnis`: POST einer Quelle, Antwort und folgendes GET enthalten weder URL noch Kennwort.

- [ ] **Step 2: Run** `tests/run.sh test_praesenz_api` → FAIL.

- [ ] **Step 3: Implement** `praesenz_web.py`, die Änderung in `client_events` (Prädikat `mine() or (p is not None and stand != p)`) und die `RULES`.

- [ ] **Step 4: Run** `tests/run.sh` → alles ok (auch `test_phoneapp`, `test_domains_api`).

- [ ] **Step 5: Commit**, Message „Besetztanzeige: Schnittstellen für Apps, Benutzerseite und Administrator“.

---

### Task 5: Oberfläche (Benutzerseite und Tab Benutzer)

**Files:**
- Modify: `static/user.html`, `static/user.js`, `static/users.js` (bzw. Tab Anlage ohne CME, falls der Tab Benutzer dort fehlt; Muster `static/domains.js`)

**Interfaces:**
- Consumes: Task 4 (`/api/praesenz/mein…`, `/api/praesenz/admin…`).

- [ ] **Step 1: Benutzerseite** Abschnitt „Besetztanzeige“ je eigener Nummer: Schalter „Unsichtbar“ (bei fest: ausgegraut mit „Vom Administrator festgelegt“), Unterabschnitt „Kalender für die Besetztanzeige“ mit Liste der Quellen (Art, Host, Benutzer, Status „ok, Stand HH:MM“ oder Fehlertext, Knopf „Entfernen“), Formular „Quelle hinzufügen“ (Art ICS-Link/CalDAV; bei CalDAV Benutzer und Kennwort), Feld „Schlagworte“ (eine Zeile, durch Komma getrennt; leer = jeder Termin zählt). Hinweistext wörtlich: „Microsoft 365: Der veröffentlichte Kalender muss „alle Details“ freigeben, sonst greifen Schlagworte nicht. Ohne Titel zählt dann jeder Termin, wenn keine Schlagworte eingetragen sind, sonst keiner.“

- [ ] **Step 2: Administrator** Karte „Besetztanzeige“: Tabelle aller Anschlüsse mit Häkchen „Verborgen“ und „Fest unsichtbar“, Speichern je Zeile.

- [ ] **Step 3: Im Browser prüfen** mit dem Demo-Container (wie in Schritt 1: `TELRISE_DEMO=true`, beide Betriebsarten): Quelle mit ungültiger URL hinzufügen zeigt den Fehlertext, Schlagworte bleiben nach Neuladen, Admin-Häkchen wirken in `/client/v1/praesenz`. Konsole ohne Fehler.

- [ ] **Step 4: Commit**, Message „Besetztanzeige: Benutzerseite und Karte für den Administrator“.

---

### Task 6: Gesprächszustand ohne CME (AMI) und Heranholen

**Files:**
- Create: `praesenz_ami.py`, `tests/test_praesenz_ami.py`
- Modify: `waehlplan.py` (`[anschluss]`, `[von-geraet]`), `asterisk/etc-anlage/extensions.conf` (`[zum-geraet]`), `asterisk/etc-anlage/modules.conf` (`app_directed_pickup.so`), `anlage_asterisk.py` (`Mithoerer` bekommt den Mithörer), `ami.py` falls `CoreShowChannels` einen Helfer braucht, `tests/test_waehlplan.py`

**Interfaces:**
- Consumes: `app.config["PRAESENZ"]` (Task 4), `Praesenz.gespraech("ami", …)`, `quelle_status("ami", …)`; Mithörer-Muster `lampe.py` (`handle(event)`, `alle()`).
- Produces: `class PraesenzAmi(praesenz, ami)` mit `handle(event: dict) -> None` und `alle() -> None`.
  - Wählplan: in `[anschluss]` nach `Set(ANLAGE_NR=<n>)` die Zeile `same => n,UserEvent(AnlageNr,Nummer: <n>)`; in `[zum-geraet]` `Set(PICKUPMARK=${CUT(DIALEDPEERNUMBER,@,1)})`; in `[von-geraet]` je Anschluss `exten => **<n>,1,Pickup(<n>@PICKUPMARK)` und `same => n,Hangup()`.
  - Zuordnung Kanal → Nummer: `UserEvent AnlageNr`; Kanäle ohne Wählplan (Übernehmen mit Replaces) über `CallerIDNum`, wenn das ein Anschluss ist.
  - Zustände: `Newstate` `ChannelState` 5 → `klingelt`; 4 und 6 → `spricht`; `Hold` → `gehalten`, `Unhold` → `spricht`; `Hangup` → weg. Kennung = `Uniqueid`.
  - `alle()` (nach jeder Verbindung): `quelle_status("ami", True)` erst, nachdem `CoreShowChannels` den Bestand geliefert hat; bei Verbindungsverlust (`None` im Ereignisstrom, siehe `ami.run`) `quelle_status("ami", False)`.

- [ ] **Step 1: Write failing tests** `tests/test_praesenz_ami.py` mit Fake-Praesenz und Ereignisfolgen: Klingeln → Annehmen → Halten → Fortsetzen → Auflegen ergibt `klingelt, spricht, gehalten, spricht, frei`; ein Kanal ohne `AnlageNr` mit `CallerIDNum` 21 zählt für 21; unbekannte Nummer wird ignoriert; Verbindungsverlust → `quelle_status("ami", False)`, nach `alle()` mit zwei laufenden Kanälen aus `CoreShowChannel` stehen beide wieder da (Review Focus). In `tests/test_waehlplan.py`: die drei Wählplanzeilen, `**<n>` nicht in `[eigene]`, `[von-adresse]`, Menüs oder Räumen.

- [ ] **Step 2: Run** `tests/run.sh test_praesenz_ami test_waehlplan` → FAIL.

- [ ] **Step 3: Implement**; in `anlage_asterisk.py` den Mithörer in `Mithoerer.handle`/`alle` einhängen (jeweils `try/except` wie die übrigen). `AMI.action` blockiert den Ereignis-Thread bis 3 s: in `handle` keine Aktionen außer in `alle()`.

- [ ] **Step 4: Run** `tests/run.sh` → alles ok.

- [ ] **Step 5: Commit**, Message „Besetztanzeige: Gesprächszustand über AMI, Heranholen mit **<Nummer>“.

---

### Task 7: Gespräche an Adressen (Kamailio meldet Beginn und Ende)

**Files:**
- Modify: `kamailio/kamailio.cfg.template`, `sharedline.py` (`_recv_loop`), `tests/test_kamailio_cfg.py`, `tests/daten/kamailio-vorher.cfg`
- Test: `tests/test_sharedline.py`

**Interfaces:**
- Consumes: `Praesenz.gespraech("kamailio", nummer, call_id, "spricht"|None)`.
- Produces: `route[GESPRAECH_MELDEN]` im `WITH_EXT`-Block: `uac_req` `NOTIFY sip:telrise@${HOST_IP}:${SHARED_LINE_PORT}`, Kopfzeilen `Event: x-telrise-gespraech`, `X-Telrise-Number: <Nummer der App>`, `X-Telrise-Call: <Call-ID>`, `X-Telrise-Zustand: beginn|ende` (Muster der `x-telrise-app`-Meldung in `route[REGISTER]`). Beginn beim 200 OK auf das erste INVITE eines Anrufs mit `ext=3` aus `TO_EXT_OUT` (Nummer der App beim INVITE in einer htable merken, z. B. `$sht(xnr=>$ci)`), Ende beim BYE in `WITHINDLG` an der Stelle, die `ext` aufräumt. `sharedline` nimmt die Meldung nur von denselben Absendern an wie `x-telrise-app` und gibt sie an `app.config.get("PRAESENZ")`. telrise vergisst Einträge ohne Ende nach 8 h.

- [ ] **Step 1: Write failing tests:** `test_kamailio_cfg.py`: für `WITH_EXT` und `WITH_ASTERISK+WITH_EXT` gibt es die Route mit genau den vier Kopfzeilen, Aufruf in `TO_EXT_OUT`-Antwortweg und in `WITHINDLG`; CME-Vergleich gegen die ergänzte Fixture bleibt gleich; ohne `WITH_EXT` taucht die Route nicht auf. `test_sharedline.py`: NOTIFY `x-telrise-gespraech` von 172.x → `gespraech("kamailio", "21", "<cid>", "spricht")` und bei `ende` `None`; von fremder Adresse ignoriert.

- [ ] **Step 2: Run** `tests/run.sh test_kamailio_cfg test_sharedline` → FAIL.

- [ ] **Step 3: Implement**; Fixture `tests/daten/kamailio-vorher.cfg` genau um Route und Aufrufe ergänzen.

- [ ] **Step 4: Run** `tests/run.sh` → ok; `tests/anlage/los.sh` prüft `kamailio -c` mit und ohne `WITH_EXT` (Lauf in Task 9).

- [ ] **Step 5: Commit**, Message „Besetztanzeige: Kamailio meldet Gespräche an Adressen“.

---

### Task 8: Gesprächszustand mit CME (presence-Abos)

**Files:**
- Create: `tools/cme_praesenz_probe.py`, `tests/daten/cme-presence/*.xml`
- Modify: `sharedline.py`
- Test: `tests/test_sharedline.py`

**Interfaces:**
- Consumes: `Praesenz.gespraech("cme", nummer, nummer, zustand|None)`, `quelle_status("cme", …)`, `app.config["ANLAGE"].numbers`.
- Produces: in `sharedline.Agent`: `beobachten(nummern: set[str]) -> None` (SUBSCRIBE `Event: presence`, `Accept: application/pidf+xml`, From `sip:telrise@<host>`, Expires 600, Erneuerung bei 0,8·Expires wie `start(Sub)`), Auswertung der NOTIFYs in `parse_presence(body: str) -> str | None` (`frei`/`klingelt`/`spricht`/`None` = nicht lesbar). Aufruf aus `check()` alle 60 s mit allen DNs aus `numbers()`. Scheitert ein Abo (keine Antwort, 4xx), zählt die Nummer als `unbekannt` (eigener Kanal mit Zustand fehlt, `quelle_status("cme", …)` nur für die Verbindung zur CME insgesamt).

- [ ] **Step 1: Probe gegen die echte CME** (nur SUBSCRIBE/NOTIFY, keine Konfigurationsänderung): `tools/cme_praesenz_probe.py <CME-IP> <DN> <eigene-IP>` abonniert eine DN, gibt jede NOTIFY roh aus. Der Controller lässt sie auf cme-server laufen (die CME vertraut 192.168.10.110), während am 8845 (DN +4930274191283) klingelt, gesprochen, gehalten und aufgelegt wird. Die Bodies als `tests/daten/cme-presence/{frei,klingelt,spricht,gehalten}.xml` speichern (anonymisiert: Nummern bleiben, keine Namen). Ergebnis in den Bericht: welche Zustände die CME liefert. Liefert sie kein „klingelt“ oder „gehalten“, wird es `spricht` bzw. bleibt unbekannt, nie `frei`.

- [ ] **Step 2: Write failing tests** `parse_presence` gegen die vier Dateien; Abo-Ablauf mit Fake-Socket (200 → aktiv, NOTIFY → `gespraech`, 403 → Nummer `unbekannt`, keine Antwort 3× → `unbekannt`).

- [ ] **Step 3: Run** `tests/run.sh test_sharedline` → FAIL.

- [ ] **Step 4: Implement.** Die bisherigen `dialog`-Abos für Shared Lines bleiben unverändert.

- [ ] **Step 5: Run** `tests/run.sh` → ok.

- [ ] **Step 6: Commit**, Message „Besetztanzeige: Zustand von der CME (presence)“.

---

### Task 9: Testanlage, Abläufe P1–P7

**Files:**
- Modify: `tests/anlage/szenarien.py`, `tests/anlage/docker-compose.test.yml` (`KALENDER_HTTP_ERLAUBT=1` für telrise), ggf. `tests/anlage/einrichten.py`

**Interfaces:**
- Consumes: alle Schnittstellen aus Task 4, 6, 7; Helfer `ruf`, `KEY`, `lab.phone`, `connect`, `halten`, `warten`, `check`.

- [ ] **Step 1: Abläufe schreiben** (`@scenario`, Präfix `p`):
  - P1 LABa (21) ruft 22: 22 `klingelt`, 21 `spricht`; LABc nimmt an: 22 `spricht`; Auflegen: beide `frei` (Abfrage `GET /client/v1/praesenz?ext=23`).
  - P2 Halten an LABa: 21 `gehalten`; Fortsetzen: `spricht`.
  - P3 Zwei Geräte einer Nummer (LABa, LABb = 21): 23 ruft 21, beide klingeln → 21 `klingelt` (ein Eintrag); LABa nimmt an → `spricht`.
  - P4 21 unsichtbar → 23 sieht 21 `unbekannt` während eines Gesprächs; fest unsichtbar → `PUT …/unsichtbar` 409.
  - P5 Heranholen: 21 ruft 22, LABd (23) wählt `**22`, LABd ist mit LABa verbunden, LABc klingelt nicht mehr; `**99` (kein Anschluss) → abgelehnt, nichts nach draußen.
  - P6 Kalender: Szenario startet einen HTTP-Server mit einer ICS (Termin jetzt bis jetzt+30 min, Titel „Kunde Test“), Quelle per `/api/praesenz/mein/23/quellen` (Admin-Sitzung), Schlagwort „kunde“ → 23 `termin` mit `bis`; Schlagwort „xyz“ → `frei`; die Antwort von `/client/v1/praesenz` enthält „Kunde“ nicht.
  - P7 Adresse: 21 ruft eine Adresse an der `gegenstelle` (wie D1) → 21 `spricht` über die Kamailio-Meldung; BYE → `frei`.
  - Long-Poll: in P1 einmal `events(since, wait, praesenz=<stand>)` aufrufen und prüfen, dass er beim Klingeln vor Ablauf endet.

- [ ] **Step 2: Run** `tests/anlage/los.sh P1 P2 P3 P4 P5 P6 P7` → alle grün; dann voller Lauf `tests/anlage/los.sh` → alle bisherigen Abläufe weiter grün (Stand vor diesem Schritt: 106/106 plus `OHNE_EXT` 5/5).

- [ ] **Step 3: Commit**, Message „Besetztanzeige: Abläufe P1–P7 in der Testanlage“.

---

### Task 10: Mac-App (Kollegen im Menüfenster)

**Files:**
- Modify: `softphone/Telrise/Core/ClientAPI.swift`, `softphone/TelriseMac/UI/MenuPanel.swift`, `softphone/TelriseMac/App/LobbyWatcher.swift`
- Create: `softphone/Telrise/Core/Kollegen.swift` (gemeinsam iOS/Mac)

**Interfaces:**
- Consumes: Task 4 (`/client/v1/praesenz`, `…/auswahl`, `…/unsichtbar`, Long-Poll `praesenz`).
- Produces: `ClientAPI.praesenz(ext:) async throws -> PraesenzAntwort`, `setUnsichtbar(ext:an:)`, `setAuswahl(ext:aus:reihenfolge:)`, `events(ext:since:wait:praesenz:)` (neuer optionaler Parameter, `EventsResponse.praesenz: Int?`); `@MainActor final class KollegenModell: ObservableObject` mit `kollegen`, `unsichtbar`, `unsichtbarFest`, `heranholen`, `laden()`, `stand`.

- [ ] **Step 1: Implement** Reiter „Kollegen“ als viertes Segment im Picker `list` des Menüfensters: Zeile mit farbigem Punkt (Farben aus den Global Constraints), Name, Nummer, Zustandstext („frei“, „klingelt“, „spricht“, „gehalten“, „im Termin bis HH:MM“, „Status unbekannt“), Knopf „Anrufen“ (wählt die Nummer wie das Wahlfeld), „Heranholen“ nur bei `klingelt` und `heranholen` (wählt `**<Nummer>`). Bearbeiten-Modus: ausblenden/einblenden und verschieben → `setAuswahl`. Schalter „Unsichtbar“ oben (bei fest ausgegraut). `LobbyWatcher` schickt `praesenz` mit und lädt die Liste bei neuem Stand, nur solange das Menüfenster offen ist oder der Reiter gewählt ist (sonst ohne Parameter wie bisher).

- [ ] **Step 2: Bauen und installieren** `ONLY=mac softphone/build.command` (installiert und startet neu); Build-Nummer notieren.

- [ ] **Step 3: Von Hand prüfen** gegen cme-server nach dem Ausrollen (Absprache mit dem Nutzer, kein Push während eines Tests): Gespräch am 8845 → Mac zeigt „spricht“; Unsichtbar am Mac → iPhone/anderer Anschluss sieht „Status unbekannt“.

- [ ] **Step 4: Commit**, Message „Mac: Kollegen mit Besetztanzeige“.

---

### Task 11: iOS-App (Tab „Kollegen“)

**Files:**
- Modify: `softphone/Telrise/UI/ContentView.swift` (Wurzel in `TabView`: „Telefon“ = bisheriger Inhalt, „Kollegen“), Einstellungsansicht (Schalter „Unsichtbar“ und Zeile „Kalender auf der Benutzerseite einrichten“, öffnet `<telrise>/me`)
- Create: `softphone/Telrise/UI/KollegenView.swift`

**Interfaces:**
- Consumes: Task 10 (`KollegenModell`, `ClientAPI`-Funktionen).

- [ ] **Step 1: Implement** Tab „Kollegen“ mit derselben Zeilenlogik wie Mac (Anrufen über `SIPManager`/CallKit wie das Wahlfeld, Heranholen = `**<Nummer>`), Bearbeiten mit `onMove`/Ausblenden. Long-Poll-Schleife nur, solange der Tab sichtbar ist und die App im Vordergrund (`scenePhase == .active`), sonst keine Abfragen.

- [ ] **Step 2: Bauen** `ONLY=ios softphone/build.command` → kompiliert ohne Fehler; auf das iPhone per Xcode, Build-Nummer notieren.

- [ ] **Step 3: Von Hand prüfen:** Tab zeigt die Liste, Zustandswechsel kommen binnen 2 s, Hintergrund → keine Anfragen (Protokoll von telrise).

- [ ] **Step 4: Commit**, Message „iOS: Tab Kollegen mit Besetztanzeige“.

---

### Task 12: Windows-App (Kollegen im Hauptfenster)

**Files:**
- Modify: `softphone/windows/src/http.cpp`, `softphone/windows/src/sip.cpp` (Long-Poll mit `praesenz`)
- Create: `softphone/windows/src/ui_kollegen.cpp` (+ Header, Eintrag in `CMakeLists.txt`)

**Interfaces:**
- Consumes: Task 4.

- [ ] **Step 1: Implement** Liste „Kollegen“ im Hauptfenster (ListView: Punkt, Name, Nummer, Zustand), Doppelklick = Anrufen, Kontextmenü „Heranholen“ (nur bei klingelt) und „Ausblenden“, Häkchen „Unsichtbar“. Abfragen nur bei sichtbarem Fenster.

- [ ] **Step 2: Bauen** auf dem Windows-Rechner mit `softphone\windows\build.ps1` (der Nutzer startet es; hier nur Syntax per Review). Im Plan-Ledger vermerken, dass der Build aussteht, falls kein Windows-Rechner erreichbar ist.

- [ ] **Step 3: Commit**, Message „Windows: Kollegen mit Besetztanzeige“.

---

### Task 13: Dokumentation

**Files:**
- Modify: `CLAUDE.md` (Zeile „Aufbau“ und neuer Absatz „Besetztanzeige (16.12., …)“ unter „Betrieb ohne CME“ bzw. Kamailio), `README.md`
- Create: `docs/superpowers/specs/2026-12-16-besetztanzeige-bericht.md`

- [ ] **Step 1: Schreiben:** Weg der Zustände (AMI, CME presence mit den tatsächlich gelieferten Zuständen aus Task 8, Kamailio-Meldung), Long-Poll-Zähler, Datenmodell, Grenzen (Heranholen nicht mit CME, Windows-Build offen falls zutreffend, Schwellen), Testergebnisse mit Zahlen und Build-Nummern, was nicht geprüft wurde.

- [ ] **Step 2: Run** `tests/run.sh` → ok.

- [ ] **Step 3: Commit**, Message „Besetztanzeige: Doku und Bericht“.
