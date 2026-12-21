# Fax und Jitsi in der Anlage ohne CME – Umsetzungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Faxnummern und Jitsi-Räume laufen in der Anlage ohne CME (`ANLAGE=asterisk`) über Kamailio und Asterisk der Anlage, mit Tabs „Fax“ und „Jitsi“, Modulen und Abläufen in der Testanlage.

**Architecture:** Faxnummern sind eine neue Art der Anlage (Tabelle `fax`, gemeinsamer Nummernraum); der Wählplan empfängt in einem festen Kontext ohne Aufzeichnung und sendet über `[raus]` mit den Rechten des Absenders. Die Fax-Dateiverwaltung wird aus `vmapps.py` in `faxablage.py` gezogen und von CME und Anlage gemeinsam benutzt, die URLs `/api/vmapps/fax/…` bleiben (Benutzerseite unverändert). Jitsi nutzt `jitsi.py` weiter; die Anlage registriert es mit einem Anlage-Gegenstück statt CME-Dial-Peers, Räume bekommen Wählplanzeilen, Jigasi ruft über eine neue Kamailio-Route in einen eingeschränkten Kontext zurück.

**Tech Stack:** Python 3 (Flask, sqlite3), Asterisk 20 (res_fax_spandsp, PJSIP), Kamailio-Template, Vanilla-JS, Testanlage (`tests/anlage/`, Docker).

**Spec:** `docs/superpowers/specs/2026-12-18-fax-jitsi-ohne-cme-design.md`

## Global Constraints

- `ANLAGE=cme` bleibt Zeichen für Zeichen gleich: `kamailio.cfg` (`tests/test_kamailio_cfg.py`, `tests/daten/kamailio-vorher.cfg`), Wählplan von `vmapps.py` und `extensions_confwait.conf` mit CME (`tests/test_vmapps.py`, `tests/test_jitsi.py`). Neues in Kamailio nur in `#!ifdef WITH_ASTERISK`.
- Wählplan einer Anlage ohne Faxnummern und ohne Jitsi-Räume bleibt Zeichen für Zeichen gleich (bestehende Wählplan-Tests unverändert grün).
- Nummer Pflicht, 2–5 Ziffern, frei unter Anschlüssen, Gruppen, Menüs, Konferenzräumen, **Faxnummern, Jitsi-Räumen**. Löschen/Umnummerieren, solange etwas darauf zeigt: „Wird noch benutzt: …“.
- Fax nie aufzeichnen (weder Empfang über eine aufgezeichnete Leitung noch Senden); Faxsenden nie an 110/112; ohne „abgehend“ beim Absender kein Versand (400).
- Jigasi nur intern (keine Freigabe nach draußen); Rückweg von Jigasi nur an Anschlüsse und Gruppen, nie nach draußen, an 110/112, `*98`, Menüs, Räume; keine Rechte eines Anschlusses, kein REFER.
- Module `fax` und `jitsi` ohne Container, Standard an; „aus“ filtert nur den Wählplan, Daten bleiben.
- Eigene Tabs „Fax“ und „Jitsi“ (Nutzervorgabe: Tabs statt Karten).
- UI, Logs, Commits auf Deutsch; keine echten E-Mail-Adressen oder Passwörter in Code, Tests, Commits (Tests: Domain `example.invalid`).
- `.github/workflows` nicht anfassen. Vor dem Push auf `main` fragen (Portainer deployt sofort).
- Commit-Trailer: `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

- Faxnummer mit Ziel über eine aufgezeichnete Leitung: Ansage „wird aufgezeichnet“ würde den Faxton zerstören → keine Ansage, kein MixMonitor, kein `AufnahmeBeginn` (Test in Task 2 `test_herein_fax_ohne_aufnahme`, Ablauf F1).
- Faxversand an `+1…` von einer Faxnummer ohne Ausland-Freigabe oder an `110`: muss scheitern, ohne dass beim Amt etwas klingelt (Task 2 `test_fax_raus_*`, Ablauf F3).
- Jigasi wählt eine Nummer, die kein Anschluss/keine Gruppe ist (`110`, `*98`, `0049…`, Menü, Raum, leer): Asterisk legt auf, nichts geht nach draußen (Task 5 `test_von_jitsi_nur_anschluesse`, Ablauf J4).
- Gerät schickt gefälschtes `X-Telrise-Room` oder `X-Telrise-Ziel`, um in einen anderen Raum oder am Rechte-Check vorbei zu kommen: wirkungslos (Task 6 Kamailio-Test, Ablauf J5).
- Nummer einer Faxnummer/eines Jitsi-Raums kollidiert mit vorhandenen Nummern, oder ein benutztes Ziel wird gelöscht: Fehlermeldung statt kaputtem Wählplan (Task 1 und 4 Tests).

---

## Dateiübersicht

| Datei | Änderung |
|---|---|
| `db.py` | `VERSION = 9`: Tabelle `fax`, Spalte `leitung.t38` |
| `waehlplan.py` | `Daten.faxe`, `Daten.jitsi`; Fax-Ziele, `[faxziel]`, `[abgehend]` für Faxnummern, T.38 in `pjsip()`, Jitsi-Zeilen, `[von-jitsi]`, Menüaktion `jitsi`, `von_adresse()` mit Räumen |
| `asterisk/etc-anlage/extensions.conf` | `[fax-empfang]`, `[fax-raus]`, Marke in `[raus]`, `KEINE_AUFNAHME` in `[aufzeichnen]`/`[herein]`, `JITSI` in `[anrufer]`, `#include` Warteraum |
| `asterisk/etc-anlage/modules.conf` | `res_fax.so`, `res_fax_spandsp.so` |
| `asterisk/entrypoint.sh` (Anlage-Teil) | leere `extensions_confwait.conf` anlegen, Faxordner mit Rechten |
| `anlage_asterisk.py` | Art `fax` (Speichern, Löschen, `_frei`), Rufnummer-Ziel Fax, Leitung `t38`, Jitsi-Räume in `_frei`/Daten, Registrierung von Fax und Jitsi, `TABS` |
| `faxablage.py` (neu) | Dateiverwaltung und Routen `/api/vmapps/fax/…`, aus `vmapps.py` herausgelöst |
| `vmapps.py` | nutzt `faxablage.py`, Verhalten gleich |
| `fax_anlage.py` (neu) | Faxnummern der Anlage an `faxablage` anbinden, Originate über `fax-raus` |
| `modul.py` | Module `fax`, `jitsi` |
| `jitsi.py` | `register(..., anlage=None)`, `confwait_dialplan(..., anlage=False)` |
| `kamailio/kamailio.cfg.template` | `route[VON_JIGASI]` und Aufruf in `route[CONF]`, `X-Telrise-Room` in `GERAET_HDR` (alles `WITH_ASTERISK`) |
| `static/anlage.html`, `static/anlage.js`, `static/menue.js`, `static/jitsi.js` | Tabs Fax/Jitsi, Ziel Fax/Jitsi, T.38, Menüaktion |
| Compose (`docker-compose.anlage.yml`, `installation/docker-compose.yml`, `tests/anlage/docker-compose.test.yml`) | `CONFWAIT_HOOK_URL`, Jigasi-Attrappe nur im Test |
| `tests/anlage/szenarien.py`, `tests/anlage/jigasi/` (neu) | F1–F3, J1–J7 |
| `CLAUDE.md`, Bericht `docs/superpowers/specs/2026-12-18-fax-jitsi-ohne-cme-bericht.md` | Abschnitt „Fax und Jitsi ohne CME“ |

---

### Task 1: Faxnummern als Art der Anlage

**Files:**
- Modify: `db.py`, `anlage_asterisk.py`, `waehlplan.py` (nur `Daten`)
- Test: `tests/test_anlage_asterisk.py`

**Interfaces:**
- Produces: Tabelle `fax(nummer TEXT PRIMARY KEY, name TEXT NOT NULL, mail TEXT NOT NULL DEFAULT '', abgehend TEXT)`, Spalte `leitung.t38 INTEGER NOT NULL DEFAULT 0`; `waehlplan.Daten.faxe: tuple[dict]` (Felder `nummer`, `name`, `mail`, `abgehend`, Standard `()`); `AsteriskAnlage.speichern("fax", nummer, {"neu", "name", "mail", "abgehend"})`, `loeschen("fax", nummer)`; Rufnummer `ziel` darf eine Faxnummer sein; Leitung nimmt `t38` (bool).

- [ ] **Step 1: Tests schreiben** in `tests/test_anlage_asterisk.py`:
  - `test_fax_anlegen`: `speichern("fax","8100",{"neu":True,"name":"Fax Büro","mail":"fax@example.invalid"})` → in `daten().faxe` mit `abgehend None`.
  - `test_fax_nummer_belegt`: Anschluss `21` vorhanden → Fax `21` → `AnlageError` „Die Nummer 21 gibt es schon (Anschluss).“; umgekehrt Anschluss auf Faxnummer → „(Fax)“.
  - `test_fax_mail_pruefen`: `mail="kein-at"` → `AnlageError` („E-Mail-Adresse ungültig.“); leere Mail erlaubt.
  - `test_fax_abgehend_unbekannt`: `abgehend="+499999"` ohne Rufnummer → `AnlageError` „Die Rufnummer +499999 gibt es nicht.“
  - `test_rufnummer_auf_fax`: Rufnummer mit `ziel="8100"` speichern geht; `loeschen("fax","8100")` → „Wird noch benutzt: Rufnummer +49…“.
  - `test_leitung_t38`: Leitung mit `t38: True` gespeichert → `daten().leitungen[0]["t38"] == 1`; ohne Feld bleibt der alte Wert.
  - `test_db_version_9`: frische DB hat `user_version 9`, eine DB mit Stand 8 wird ergänzt (Tabelle `fax`, Spalte `t38`).
- [ ] **Step 2:** `tests/run.sh test_anlage_asterisk` → die neuen Tests scheitern.
- [ ] **Step 3: Umsetzen.** `db.py`: neuer Schritt in `SCHEMA`, `VERSION = 9`. `anlage_asterisk.py`: `daten()` liest `fax ORDER BY nummer`; `_frei` prüft zusätzlich `("Fax", d.faxe)` und (Task 4) Jitsi-Räume; `speichern` Zweig `art == "fax"` wie Anschluss (`neu` → `_frei`, sonst `_vorhanden`; Mail-Regex `^[^@\s]+@[^@\s]+\.[^@\s]+$` oder leer; `abgehend` wie Anschluss); `loeschen` Zweig `fax` mit Störern „Rufnummer …“ und `menue_nutzer`; `_rufnummer` erlaubt Faxnummern als Ziel; `_leitung` übernimmt `t38` (bool → 0/1); `ARTEN` um `"fax"` ergänzen; Umnummerieren gibt es nicht (Schlüssel = Nummer).
- [ ] **Step 4:** `tests/run.sh test_anlage_asterisk test_db` → grün.
- [ ] **Step 5: Commit** `Anlage: Faxnummern und T.38 je Leitung in der Datenbank`.

### Task 2: Wählplan für Fax

**Files:**
- Modify: `waehlplan.py`, `asterisk/etc-anlage/extensions.conf`, `asterisk/etc-anlage/modules.conf`, Anlage-Teil von `asterisk/entrypoint.sh`
- Test: `tests/test_waehlplan.py`

**Interfaces:**
- Consumes: `Daten.faxe`, `leitung["t38"]` (Task 1).
- Produces: Kontexte `[fax-empfang]` (Variablen `FAXNUM`, `FAXMAIL`, `FAXNAME`), `[fax-raus]` (Extension = Ziel, Variable `FAXNR` = Absender), `[faxziel]` (eine Zeile je E.164 mit Ziel Fax), `[abgehend]`-Einträge auch für Faxnummern mit `abgehend`. Ordner `/var/spool/asterisk/voicemail/fax` und `…/fax/out` (uid 10001, 0775).

- [ ] **Step 1: Tests schreiben** in `tests/test_waehlplan.py`:
  - `test_ohne_fax_unveraendert`: bestehende Fixture-Daten ohne `faxe` → Ausgabe gleich wie vorher (vorhandener Vergleich bleibt grün, kein neuer Fixture-Stand).
  - `test_fax_intern_und_eigene`: Fax `8100` (Mail gesetzt), Rufnummer `+493027…296 → 8100` → `[von-geraet]` enthält `exten => 8100,1,Set(FAXNUM=8100)` … `Goto(fax-empfang,s,1)`; `[eigene]` springt für die E.164 auf `Goto(von-geraet,8100,1)`; `[faxziel]` enthält `exten => +493027…296,1,Return()`.
  - `test_fax_text_gefiltert`: Name/Mail mit `,()";` erscheinen gefiltert (Wählplan-Text nur `[-a-z0-9._+@]` für Mail, `text()` für Namen).
  - `test_fax_abgehend`: Fax mit `abgehend` → `[abgehend]` hat `exten => 8100,…Set(ABGEHEND=…)`, `Set(_LEITUNG=…)`, kein `NOTRUF`-Eintrag nötig, aber Zeile wie beim Anschluss; Fax ohne `abgehend` → nur `Set(VORWAHL=…)`.
  - `test_t38`: Leitung mit `t38=1` → `pjsip()` enthält im Endpunkt `t38_udptl=yes`, `t38_udptl_ec=redundancy`, `t38_udptl_maxdatagram=400`; ohne → keine dieser Zeilen.
  - `test_fax_nicht_von_adresse`: `von_adresse()` enthält `8100` nicht.
- [ ] **Step 2:** `tests/run.sh test_waehlplan` → scheitern.
- [ ] **Step 3: `waehlplan.py` umsetzen.** `Daten.faxe: tuple = ()`. Faxzeilen in `[von-geraet]` nach den Räumen (Vorwahl für `[abgehend]`: Standort des ersten Standorts, da Faxnummern keinen Standort haben). `[faxziel]` nach `[eigene]`. T.38-Zeilen in `pjsip()` beim Endpunkt `leitung-<id>`.
- [ ] **Step 4: `extensions.conf` umsetzen.**
  - `[fax-empfang]`: Inhalt von `[telrise-fax]` aus `asterisk/etc/extensions.conf` übernehmen (ReceiveFax, `h` mit `fax-mail.py`), erste Zeile `Set(KEINE_AUFNAHME=1)`.
  - `[herein]`: vor `Gosub(aufzeichnen,s,1(in))` die Zeile `ExecIf(${DIALPLAN_EXISTS(faxziel,${NUMMER},1)}?Set(__KEINE_AUFNAHME=1))`.
  - `[aufzeichnen]`: erste Zeile `GotoIf($["${KEINE_AUFNAHME}" = "1"]?nein)`.
  - `[raus]`: Marke `n(recht)` an `Gosub(abgehend,${ANLAGE_NR},1)`.
  - `[fax-raus]`: `exten => _X.` und `_+X.`: `Set(__KEINE_AUFNAHME=1)`, `Set(ANLAGE_NR=${FILTER(0-9,${FAXNR})})`, `GotoIf($["${ANLAGE_NR}" = ""]?weg)`, `Set(GEWAEHLT=${FILTER(0-9+,${EXTEN})})`, `Set(FREMD=0)`, `Goto(raus,s,recht)`; `n(weg),Hangup(21)`. 110/112 erreichen so nur den Zweig `sonder` und scheitern dort (`GUT` ≠ 1).
- [ ] **Step 5:** `modules.conf`: `load => res_fax.so`, `load => res_fax_spandsp.so`; Entrypoint legt die Faxordner an (Rechte wie Aufnahme-Eingang).
- [ ] **Step 6:** `tests/run.sh test_waehlplan test_anlage_asterisk` → grün.
- [ ] **Step 7: Commit** `Anlage: Wählplan für Fax empfangen und senden, ohne Aufzeichnung`.

### Task 3: Fax-Ablage gemeinsam, Versand in der Anlage, Modul „fax“

**Files:**
- Create: `faxablage.py`, `fax_anlage.py`
- Modify: `vmapps.py`, `anlage_asterisk.py` (`register`), `modul.py`, `portal.py` nur falls `senders` Anschlüsse nicht findet
- Test: `tests/test_vmapps.py` (unverändert grün), `tests/test_fax_anlage.py` (neu), `tests/test_module.py`

**Interfaces:**
- Produces: `faxablage.register(app, *, faxdir: Path, outdir: Path, need: Callable[[], None], absender: Callable[[], set[str]], originate: Callable[[dict], None], numbers: Callable[[], list[dict]], enabled: Callable[[], bool]) -> None` registriert `/api/vmapps/fax/files/…`, `/send`, `/sent/…` wie bisher und setzt `app.config["FAX"]` (Schlüssel unverändert: `received`, `sent`, `numbers`, `faxdir`, `outdir`, `enabled`). `fax_anlage.register(app, an: AsteriskAnlage, ami, demo: bool)`.
- Originate in der Anlage: `Channel: Local/<to>@fax-raus/n`, `Context: fax-senden`, `Exten: s` (neuer Kontext `[fax-senden]` in `asterisk/etc-anlage/extensions.conf` als Kopie von `[telrise-faxout]`, mit `failed`), `Variable: FAXJOB=…,FAXSTATION=…,FAXHDR=…,FAXNR=<from>`.
- `app.config["FAX"]["numbers"]()` liefert in der Anlage die Faxnummern als `{"number", "name"}`; damit bieten Tab Benutzer und Benutzerseite sie wie mit CME an (Zuordnung Benutzer ↔ Faxnummer über die Nummernliste des Benutzers).
- Modul `fax`: `modul.MODULE["fax"] = _modul("Fax", False)`; `fuer_waehlplan` leert `faxe` und lässt Rufnummern mit Faxziel weg; `nutzer("fax")` = Rufnummern mit Faxziel; `pruefen` lehnt Art `fax` und Rufnummer-Ziel Fax bei „aus“ ab; aus → `/api/vmapps/fax/send` 404.

- [ ] **Step 1: Tests schreiben.** `tests/test_fax_anlage.py` mit Flask-Testclient, `TELRISE_ANLAGE=…`, `TELRISE_ANMELDUNG=offen` und AMI-Attrappe (Muster aus `tests/test_anlage_asterisk.py`):
  - `test_senden_von_faxnummer`: Fax `8100` mit `abgehend`, POST `/api/vmapps/fax/send` (PDF aus `tests/daten/`, sonst ein Ein-Seiten-PDF per `gs` erzeugen) → 200, AMI bekam `Channel == "Local/+4930123@fax-raus/n"`, `Context == "fax-senden"`, `FAXNR=8100` in `Variable`.
  - `test_senden_von_anschluss`: Absender Anschluss `21` → erlaubt, `FAXNR=21`.
  - `test_senden_ohne_abgehend`: Fax ohne `abgehend` als Absender → 400 „Für diese Faxnummer ist keine Rufnummer nach draußen eingestellt.“
  - `test_senden_fremder_absender`: Absender `99` → 400 wie bisher.
  - `test_fax_nummern_fuer_benutzer`: `app.config["FAX"]["numbers"]()` == `[{"number": "8100", "name": "Fax Büro"}]`.
  - `test_modul_aus`: Modul `fax` aus → `POST …/send` 404; Speichern Art `fax` → 400 „ausgeschaltet“.
  - `test_empfangen_liste`: JSON-Datei im `faxdir` → in `app.config["FAX"]["received"]()`.
- [ ] **Step 2:** `tests/run.sh test_fax_anlage` → scheitern.
- [ ] **Step 3:** `faxablage.py` aus `vmapps.py` herauslösen (Funktionen `received`, `sent_list`, `job_state`, `tiff_pages`, `to_tiff`, `fax_text`, `start`, `out_job` und die Routen). `vmapps.register` ruft `faxablage.register` mit seinem bisherigen `originate` und `absender` = Faxnummern ∪ DNs. Keine Änderung an URLs, JSON, Meldungen.
- [ ] **Step 4:** `tests/run.sh test_vmapps` → unverändert grün (Nachweis, dass der CME-Weg gleich blieb).
- [ ] **Step 5:** `fax_anlage.py` umsetzen; `anlage_asterisk.register` ruft es auf (Spool wie Voicemail: `VM_SPOOL_DIR`/`fax`, `…/fax/out`). `[fax-senden]` in `extensions.conf`. Modul in `modul.py`.
- [ ] **Step 6:** `tests/run.sh test_fax_anlage test_vmapps` test_module → grün (Benutzerseite prüft Task 7 im Browser).
- [ ] **Step 7: Commit** `Fax-Ablage gemeinsam für CME und Anlage, Versand über die Rechte des Absenders`.

### Task 4: Jitsi-Räume in der Anlage

**Files:**
- Modify: `jitsi.py`, `anlage_asterisk.py`, `waehlplan.py`, `modul.py`, `menue.py` falls die Aktionsliste dort fest steht
- Test: `tests/test_jitsi.py`, `tests/test_waehlplan.py`, `tests/test_anlage_asterisk.py`

**Interfaces:**
- Produces: `jitsi.register(app, router, apply, demo, cfgdir, ami=None, anlage=None)`; `anlage` hat `nummer_frei(nummer: str, eigene: str = "") -> None` (wirft `AnlageError`) und `wahlplan_neu() -> None`. Mit `anlage`: keine Dial-Peers/`cme_lines`, kein `apply`; Speichern eines Raums prüft die Nummer über `anlage.nummer_frei` und ruft danach `anlage.wahlplan_neu()`; `GET /api/jitsi` liefert zusätzlich `"anlage": true`.
- `jitsi.confwait_dialplan(host_ip, conf_port, moh, hdr_file, hook_url, anlage: bool = False)`: mit `anlage=True` ist die erste Zeile `Set(ROOM=${FILTER(a-z0-9._@,${TOLOWER(${JITSI_RAUM})})})` (nie aus der Kopfzeile); ohne bleibt der Text gleich.
- `waehlplan.Daten.jitsi: tuple[dict] = ()` mit `number`, `jid` (aus `jitsi.room_jid`). Zeilen: `[von-geraet]` `exten => <nr>,1,Set(__JITSI_RAUM=<jid>)`, bei Aufzeichnung davor `RAUM_EVENT` und `StopMixMonitor()` (wie `raum_stopp`), dann `Goto(telrise-confwait,confwait,1)`; `[eigene]` mit Ziel Raum → `Goto(von-geraet,<nr>,1)`; `von_adresse()` mit Räumen; Menüaktion `{"action":"jitsi","target":"<nr>"}` → `Goto(von-geraet,<nr>,1)`.
- Modul `jitsi` (`_modul("Jitsi", False)`), `fuer_waehlplan` leert `jitsi`, `nutzer` = Rufnummern und Menüs mit Raumziel.

- [ ] **Step 1: Tests schreiben.**
  - `tests/test_jitsi.py::test_confwait_cme_unveraendert` (Vergleich mit dem bisherigen Text, ohne `anlage`) und `test_confwait_anlage_raum_aus_variable` (Zeile mit `JITSI_RAUM`, kein `PJSIP_HEADER(read,X-Telrise-Room)`).
  - `tests/test_jitsi.py::test_anlage_raum_nummer_belegt`: Attrappe `anlage.nummer_frei` wirft → PUT der Räume 400 mit dieser Meldung, `cme_lines` nie aufgerufen.
  - `tests/test_waehlplan.py::test_jitsi_raum_zeilen`, `test_jitsi_aufzeichnung_stoppt` (bei `aufnahme_modus` → `UserEvent(AufnahmeRaum` vor `Goto(telrise-confwait`), `test_jitsi_von_adresse`, `test_menue_aktion_jitsi`, `test_ohne_jitsi_unveraendert`.
  - `tests/test_anlage_asterisk.py::test_jitsi_nummer_im_nummernraum`: Raum `8888` vorhanden → Anschluss `8888` → „(Jitsi-Raum)“; Rufnummer mit Ziel `8888` erlaubt; Raum löschen/umnummerieren mit Rufnummer darauf → „Wird noch benutzt“ (Prüfung über `anlage.nummer_frei`/eigene Prüffunktion beim Speichern der Raumliste).
- [ ] **Step 2:** `tests/run.sh test_jitsi test_waehlplan test_anlage_asterisk` → scheitern.
- [ ] **Step 3: Umsetzen.** Räume bleiben im Dokument `telrise-jitsi` (`rooms`); `AsteriskAnlage.daten()` liest sie in `Daten.jitsi`. `anlage_asterisk.register` ruft `jitsi.register(..., ami=an.ami, anlage=<Gegenstück>)` und `write_confwait` mit `anlage=True`; `CONFWAIT_HOOK_URL` kommt aus der Umgebung. `asterisk/etc-anlage/extensions.conf` `#include cme/extensions_confwait.conf` (Entrypoint legt leere Datei an, wie bei `confbridge_anlage.conf`). `TABS` um `"fax"`, `"jitsi"` ergänzen.
- [ ] **Step 4:** Tests aus Step 2 → grün; `tests/run.sh` gesamt grün.
- [ ] **Step 5: Commit** `Anlage: Jitsi-Räume im Nummernraum, Wählplan und Warteraum`.

### Task 5: Rückweg von Jigasi in die Anlage (Wählplan)

**Files:**
- Modify: `waehlplan.py`, `asterisk/etc-anlage/extensions.conf`
- Test: `tests/test_waehlplan.py`

**Interfaces:**
- Produces: `[von-geraet]` `exten => jitsi,1,Goto(von-jitsi,${FILTER(0-9,${PJSIP_HEADER(read,X-Telrise-Ziel)})},1)`; `waehlplan.von_jitsi(d) -> list[str]`: Kontext `[von-jitsi]` nur mit Anschlüssen und Gruppen: `Set(__JITSI=1)`, `Set(CALLERID(name)=Jitsi)`, `Goto(von-geraet,<nr>,klingeln)`; dahinter `exten => _X!,1,Hangup(1)`, `exten => s,1,Hangup(1)`, `exten => jitsi,1,Hangup(1)`. `[anrufer]`: zweite Zeile `GotoIf($["${JITSI}" != ""]?extern)`.

- [ ] **Step 1: Test `test_von_jitsi_nur_anschluesse`**: Daten mit Anschluss 21, Gruppe 30, Menü 40, Raum 300, Fax 8100, Jitsi-Raum 8888 → `[von-jitsi]` enthält Zeilen für 21 und 30, keine für 40, 300, 8100, 8888, `110`, `*98`; letzte Zeilen sind die drei Hangup.
- [ ] **Step 2:** scheitert → umsetzen → `tests/run.sh test_waehlplan` grün.
- [ ] **Step 3: Commit** `Anlage: Jigasi wählt nur Anschlüsse und Gruppen`.

### Task 6: Kamailio – Jigasi zur Anlage

**Files:**
- Modify: `kamailio/kamailio.cfg.template`
- Test: `tests/test_kamailio_cfg.py`

**Interfaces:**
- Consumes: `jitsi`-Extension aus Task 5.
- Produces (nur `WITH_ASTERISK`): in `route[CONF]` im Zweig `$si == $sht(conf=>@ip)` vor dem CME-Teil `route(VON_JIGASI); exit;`. `route[VON_JIGASI]`: `$rU` muss `^[1-9][0-9]{1,4}$` sein, sonst `404 Not Found`; entfernt `Jitsi-Conference-Room`, `X-Telrise-Ziel`, `X-Telrise-Adresse`, `X-Telrise-Geraet`, `X-Telrise-Room`, PAI/RPID; setzt `X-Telrise-Ziel: $rU`; `$ru = "sip:jitsi@${ASTERISK_SIP}"`, Weg und rtpengine wie `TO_CONFWAIT`. REFER in Dialogen mit Jigasi → `403 Verbinden nicht erlaubt` (Stelle wie bei Adressen in `WITHINDLG`). `GERAET_HDR` entfernt zusätzlich `X-Telrise-Room` (nur `WITH_ASTERISK`).

- [ ] **Step 1: Tests** in `tests/test_kamailio_cfg.py`: `test_cme_unveraendert` bleibt grün (Vorlage ohne `WITH_ASTERISK` gleich `tests/daten/kamailio-vorher.cfg`); neu `test_asterisk_von_jigasi`: erzeugte Konfiguration mit `WITH_ASTERISK` enthält `route[VON_JIGASI]`, `sip:jitsi@`, die Prüfung `^[1-9][0-9]{1,4}$` und `remove_hf("X-Telrise-Room")` in `GERAET_HDR`; `kamailio -c` (Entrypoint `check`) läuft in `tests/anlage/los.sh` ohnehin.
- [ ] **Step 2:** scheitern → umsetzen → `tests/run.sh test_kamailio_cfg` grün.
- [ ] **Step 3: Commit** `Kamailio: Jigasi ruft in die Anlage ohne CME`.

### Task 7: Oberfläche – Tabs Fax und Jitsi

**Files:**
- Modify: `static/anlage.html`, `static/anlage.js`, `static/menue.js`, `static/jitsi.js`, `static/module.js` (falls Module dort fest gelistet sind)

**Interfaces:**
- Consumes: `GET /api/anlage` liefert `faxe`; Arten `fax`; `GET /api/jitsi` mit `anlage: true`; Fax-Listen über `/api/vmapps/fax/…`.

- [ ] **Step 1:** Tab „Fax“ (nur ohne CME): Faxnummern anlegen/ändern/löschen (Nummer, Name, Mail, Rufnummer nach draußen), empfangene und gesendete Faxe mit PDF, Senden (Absender: Faxnummern und Anschlüsse). Bei ausgeschaltetem Modul Hinweis „Modul ausgeschaltet – Tab Module“ wie beim Chat.
- [ ] **Step 2:** Tab „Jitsi“ in der Anlage: vorhandenes `static/jitsi.js`, mit `anlage: true` ohne CME-Teile (Dial-Peers, Codec-Klasse, „Auf CME übertragen“); Nummernfehler aus der API anzeigen.
- [ ] **Step 3:** Rufnummer-Ziel um Faxnummern und Jitsi-Räume ergänzen; Leitung: Schalter „Fax mit T.38“ (Standard aus); `static/menue.js`: Aktion „Jitsi-Raum“ (nur ohne CME).
- [ ] **Step 4: Im Browser prüfen** (Anlagen-Stack der Testanlage mit `BLEIBT`-artigem Lauf oder Wegwerf-Container): beide Tabs laden ohne Konsolenfehler, Faxnummer anlegen, Kollision mit Anschluss zeigt die Meldung, Jitsi-Raum anlegen, Rufnummer auf Fax/Raum setzen, Benutzerseite zeigt die Faxnummer nach Zuordnung im Tab Benutzer.
- [ ] **Step 5: Commit** `Anlage: Tabs Fax und Jitsi`.

### Task 8: Testanlage – Abläufe F1–F3, J1–J7

**Files:**
- Create: `tests/anlage/jigasi/` (Attrappe auf Basis von `tests/anlage/sipclient.py`: nimmt INVITE an, prüft `Jitsi-Conference-Room`, schickt Echo, kann per Befehl eine Nummer über Kamailio `HOST_IP:CONF_PORT` anrufen; feste IP im Testnetz, frei neben `.32`)
- Modify: `tests/anlage/docker-compose.test.yml` (Dienst `jigasi`, `CONFWAIT_HOOK_URL`), `tests/anlage/einrichten.py` (Faxnummer `8100` mit `abgehend`, Fax `8101` ohne, Rufnummer des Amts auf `8100`, Jitsi-Einstellungen `jigasi_ip`, Raum `8888`), `tests/anlage/amt/` (Fax senden/empfangen: `res_fax_spandsp` im Amt laden, AMI-Originate mit `SendFAX` aus einer Test-TIFF, Kontext mit `ReceiveFAX`), `tests/anlage/szenarien.py`, `tests/anlage/los.sh` (Ablaufliste)

- [ ] **Step 1: Abläufe schreiben.**
  - `f1_fax_empfang`: Aufzeichnung der Leitung an (Modus always, Ansage da). Amt schickt Fax an die Rufnummer von `8100` → nach höchstens 90 s liegt im Fax-Spool eine `.json` mit `pages >= 1`; kein `AufnahmeBeginn` im AMI, keine Datei im Aufnahme-Eingang, `rec-notice` nicht gespielt (Asterisk-Protokoll).
  - `f2_fax_senden`: `POST /api/vmapps/fax/send` von `8100` an die Fax-Nummer des Amts → Auftrag `SUCCESS`, Amt hat die Seiten; Minuten der Leitung gezählt; keine Aufnahme.
  - `f3_fax_grenzen`: von `8100` an `+1…` (Ausland nicht frei) → `FAILED`, beim Amt kein Anruf; an `110` → `FAILED`, kein Anruf beim Amt; von `8101` (ohne `abgehend`) → 400.
  - `j1_raum_vom_amt`: Amt ruft die Rufnummer des Raums `8888` → Jigasi-Attrappe bekommt INVITE mit `Jitsi-Conference-Room` = JID des Raums; Ton beidseitig.
  - `j2_warteraum`: Attrappe lehnt die ersten Versuche ab → Anrufer hört Ansage, Hook `/hooks/jitsi/confwait` meldet (telrise-Protokoll „wartet am Telefon“), nächster Versuch verbindet.
  - `j3_jigasi_ruft_anschluss`: Attrappe ruft `21` → Test-Telefon `LABa` klingelt, Ton beidseitig, Anzeigename „Jitsi“.
  - `j4_jigasi_nur_intern`: Attrappe ruft `110`, `*98`, `004930…`, Menü-Nummer, Raum `300`, `8100` → jeweils Ablehnung, beim Amt kein Anruf, kein Gerät klingelt; REFER der Attrappe im Gespräch mit `21` → 403.
  - `j5_gefaelschte_kopfzeilen`: `LABa` wählt `8888` mit `X-Telrise-Room: anderer@…` und `X-Telrise-Ziel: 110` → Attrappe sieht den Raum von `8888`; `LABa` wählt `jitsi` → Auflegen.
  - `j6_raum_ueber_aufgezeichnete_leitung`: wie R9: Ansage spielt, Aufnahme der Leitung endet vor dem Warteraum (`AufnahmeRaum`), keine Aufnahme der Konferenz.
  - `j7_adressen`: Anruf der Gegenstelle an eine Adresse mit Alias `8888` → Attrappe bekommt den Anruf; Alias auf `8100` → kein Fax, Auflegen (404/Hangup), nichts beim Amt.
- [ ] **Step 2:** `tests/anlage/los.sh F1 F2 F3 J1 J2 J3 J4 J5 J6 J7` → grün (vorher rot, solange Task 1–7 fehlen, bei sauberer Reihenfolge direkt grün; einen Ablauf zur Probe gegen `HEAD~` rot sehen).
- [ ] **Step 3:** Voller Lauf `tests/anlage/los.sh` (inklusive `OHNE_EXT=1` und `OHNE_STANDORTE=1`) → alle grün; `tests/run.sh` → alle grün.
- [ ] **Step 4: Commit** `Testanlage: Abläufe Fax F1–F3 und Jitsi J1–J7`.

### Task 9: Compose, Doku, Bericht

**Files:**
- Modify: `docker-compose.anlage.yml`, `installation/docker-compose.yml` (`CONFWAIT_HOOK_URL: http://<web-Dienst>:8080/hooks/jitsi/confwait`; Spool für Fax ist das vorhandene Volume der Voicemail – prüfen, dass web und asterisk es teilen), `CLAUDE.md` (Tabelle „Aufbau“ und Abschnitt unter „Betrieb ohne CME“), Bericht `docs/superpowers/specs/2026-12-18-fax-jitsi-ohne-cme-bericht.md` (was getestet, was nicht: echte Faxgeräte, T.38 über eine echte Leitung, echter Jigasi in der Anlage)
- Test: `tests/installation/` nur Python-Teil (`tests/run.sh test_install_compose`)

- [ ] **Step 1:** Compose-Änderungen; `tests/run.sh test_install_compose` grün.
- [ ] **Step 2:** `CLAUDE.md` und Bericht schreiben.
- [ ] **Step 3: Commit** `Fax und Jitsi ohne CME: Compose, CLAUDE.md, Bericht`. Nicht pushen ohne Rückfrage.
