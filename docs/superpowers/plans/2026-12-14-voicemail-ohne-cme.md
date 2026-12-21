# Voicemail ohne CME – Umsetzungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Im Betrieb ohne CME landet ein nicht angenommener Anruf im Postfach des Anschlusses oder der Gruppe und ist in App, Benutzerseite, am Telefon und per E-Mail abrufbar.

**Architecture:** Asterisk nimmt mit `app_voicemail` auf, telrise schreibt Postfächer und Wählplan aus der Tabelle `postfach`. Lesen und Löschen der Nachrichten wird ein gemeinsames Modul mit der Voicemail der CME. Kamailio beendet bei 302 das Klingeln aller Geräte und reicht die Nachrichtenanzeige an Tischtelefone weiter.

**Tech Stack:** Python/Flask, SQLite, Asterisk 20.6, Kamailio, JavaScript ohne Framework, Testanlage in Docker

**Spec:** `docs/superpowers/specs/2026-12-14-voicemail-ohne-cme-design.md`

## Global Constraints

- Branch `voicemail-ohne-cme`. Kein Push auf `main` ohne Max' Ja, er startet dessen Anlage neu.
- Mit `ANLAGE=cme` oder ohne `ANLAGE` ändert sich nichts; `kamailio.cfg` bleibt dort Zeile für Zeile gleich.
- Anlegen und Ändern eines Postfachs startet Asterisk nicht neu und trennt keine Gespräche.
- Nur telrise schreibt in die Datenbank. PINs stehen weder in API-Antworten noch im Protokoll.
- Klingelzeit 5–120 s, Vorgabe 25. PIN 4–10 Ziffern. Nachricht höchstens 180 s, mindestens 2 s. Postfach 100 Nachrichten.
- 110/112 nur am simulierten Amt. Keine Tests mit der sipgate-Anmeldung der CME.
- Testcontainer heißen nie `cme-*`. `.github/workflows` nicht ändern. Keine Adressen und Kennwörter in Repo und Befehlen.
- Oberfläche, Protokoll und Commits deutsch. Commits enden mit `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Python-Tests: `tests/run.sh <name>`, Abläufe: `tests/anlage/los.sh <Nr>`.

## Review Focus

1. Zwei Leute löschen im Gruppenpostfach kurz nacheinander: Asterisk nummeriert die Dateien um, gelöscht wird trotzdem nur die gemeinte Nachricht (Aufgabe 5).
2. Der Anrufer legt während der Ansage oder nach weniger als 2 s auf: keine leere Nachricht (Aufgabe 4, V8).
3. Anrufer ohne Rufnummer: Nachricht erscheint mit leerem Namen und ohne Rückrufnummer, nicht als Fehler (Aufgabe 5).
4. telrise steht, während jemand aufspricht: Nachricht wird aufgenommen, die Anzeige nach dem Start nachgeholt (Aufgabe 6, V13).
5. Name mit Komma, `|`, `;` oder Umlaut: Die Zeile in `mailboxes.conf` bleibt gültig (Aufgabe 3).

## Dateien

| Datei | Aufgabe |
|---|---|
| `kamailio/kamailio.cfg.template` | 302 → 603, NOTIFY an Tischtelefone |
| `nachrichten.py` (neu) | Nachrichten im Spool lesen, finden, verschieben, löschen |
| `voicemail.py` | benutzt `nachrichten.py`, sonst unverändert |
| `db.py`, `anlage_asterisk.py` | Tabelle `postfach`, Speichern, Dateien, API |
| `waehlplan.py` | Text von `mailboxes.conf`, Weg ins Postfach |
| `postfach.py` (neu) | `app.config["VOICEMAIL"]` ohne CME, Routen der Benutzerseite |
| `lampe.py` (neu) | Nachrichtenanzeige |
| `asterisk/etc-anlage/` | `voicemail.conf`, Kontexte `aufsprechen` und `abfragen`, Module |

---

### Task 1: Kamailio – „Voicemail“-Knopf und Nachrichtenanzeige

Zuerst, weil hier die beiden offenen Fragen des Entwurfs liegen.

**Files:**
- Modify: `kamailio/kamailio.cfg.template` (`route[FROM_CME]`, `onreply_route[TO_APP]`), `asterisk/etc-anlage/pjsip.conf`, `tests/anlage/sipclient.py`, `tests/anlage/szenarien.py`
- Test: `tests/test_kamailio_cfg.py`, Abläufe V1, V2

**Interfaces:**
- Produces: 302 oder 603 eines Geräts beendet bei Asterisk den Zweig der Nummer mit 603. `NOTIFY sip:<nummer>@HOST_IP:5064` mit `Event: message-summary` erreicht alle Tischtelefone der Nummer.
- Produces (Testtelefon): `Dialog.redirect(number: str) -> None` (302 mit Contact), `Dialog.dtmf(ziffern: str) -> None` (RFC 4733, Payload 101, auch im SDP), `Phone.notifies: list[Message]`, `ami(aktion: str, **felder) -> dict` in `szenarien.py`.

- [ ] **Step 1: Abläufe schreiben**
  - `v1_knopf_voicemail`: LABc ruft 21, LABa und LABb klingeln, `da.redirect("*98")`. Erwartet: `db.wait_state("ended", 2)` und `dc.wait_state("ended", 2)`. Zweiter Teil mit 486 statt 302: LABb klingelt nach 2 s noch.
  - `v2_anzeige_nur_telefone`: LABa (App, Contact mit `telrise-srtp=1`) und LABgig sind angemeldet. AMI `PJSIPNotify` mit `URI=sip:21@HOST_IP:5064` und `Variable=Event=message-summary,Content-type=application/simple-message-summary,Content=Messages-Waiting: yes,Content=Voice-Message: 2/5 (0/0)`. Erwartet: LABgig hat genau ein NOTIFY mit `Messages-Waiting: yes` und `Voice-Message: 2/5 (0/0)`, LABa keins.
  - V-Abläufe benutzen `@scenario`.
- [ ] **Step 2:** `tests/anlage/los.sh V1 V2` → beide scheitern (LABb klingelt weiter; kein NOTIFY).
- [ ] **Step 3: Umsetzen**, alles in `#!ifdef WITH_ASTERISK`:
  - `onreply_route[TO_APP]`: bei INVITE und `$rs == 302` `change_reply_status("603", "Decline")`. Das Ziel im Contact wird nie ausgewertet. Bei 302 und 603 außerdem `$var(pc_keep) = $si; route(PUSH_CANCEL);`, damit geweckte, noch nicht angemeldete Apps aufhören.
  - `FROM_CME`: NOTIFY mit `Event` beginnend mit `message-summary` → `route(TO_TELEFON)`. Die Route lässt Apps schon aus.
  - `pjsip.conf`, `[global]`: `default_outbound_endpoint=kamailio`.
- [ ] **Step 4:** `tests/anlage/los.sh V1 V2 S1 S2 S17 S25 S27` → alle ok. `tests/run.sh test_kamailio_cfg` → ok (Fassung für die CME unverändert).
- [ ] **Step 5: Commit** „Ohne CME: Knopf Voicemail beendet das Klingeln, Nachrichtenanzeige an Tischtelefone“
- [ ] **Step 6: An echten Geräten probieren, mit Max.** Testanlage 192.168.20.111 auf diesen Stand bringen (Images dort bauen und eigens benennen. Den Workflow nicht für den Branch starten: Er überschreibt `latest`, und damit liefe der Stand beim nächsten Neustart auf Max' Anlage).
  1. NOTIFY wie in V2 an die Nummer des Gigaset. Frage an Max: Erscheint die Anzeige? Danach `Messages-Waiting: no` und `0/0`: Geht sie aus?
  2. iPhone gesperrt und Mac klingeln, am Mac „Voicemail“ drücken. Erwartet: Das iPhone verstummt.
  - Zeigt das Gigaset nichts an: im Protokoll von Kamailio nach seiner Antwort und einem eigenen SUBSCRIBE sehen, Max den Befund vorlegen und Aufgabe 6 bis zu seiner Entscheidung zurückstellen. Die Aufgaben 2–5 und 7–8 gehen weiter.

### Task 2: Nachrichten als gemeinsames Modul

**Files:**
- Create: `nachrichten.py`, `tests/test_voicemail.py`
- Modify: `voicemail.py`

**Interfaces:**
- Produces in `nachrichten.py`: `FOLDERS`, `read_msg(txt: Path) -> dict`, `parse_callerid(cid: str) -> tuple[str, str]`, `list_messages(spool: Path, mailbox: str) -> list[dict]`, `resequence(folder: Path) -> None` (unverändert verschoben), dazu `msg_path(spool: Path, box: str, folder: str, file: str) -> Path` und `msg_action(ami, spool: Path, box: str, folder: str, file: str, action: dict) -> dict`. Beide werfen `NachrichtFehler(ValueError)`.
- `voicemail.py` importiert die Namen, sodass `from voicemail import list_messages` weiter geht. `VMError` bleibt die Fehlerklasse seiner Routen, die Texte bleiben gleich.

- [ ] **Step 1: Verhalten festhalten, vor dem Umbau.** `tests/test_voicemail.py` startet `create_app(DemoRouter())` mit `TELRISE_DEMO=true` und prüft: `/api/voicemail` liefert Postfächer mit Nachrichten; Audio 200 mit `audio/wav`; Verschieben INBOX → Old ändert `new`/`old` um je 1; Löschen entfernt genau eine; `folder=../x` und `file=msg1` geben 400; die Schlüssel von `app.config["VOICEMAIL"]` sind `settings, numbers, mbid, enabled, messages, msg_path, msg_action`.
- [ ] **Step 2:** `tests/run.sh test_voicemail` → ok mit dem alten Code.
- [ ] **Step 3:** Funktionen verschieben.
- [ ] **Step 4:** `tests/run.sh` → alle ok, `test_voicemail.py` dabei unverändert.
- [ ] **Step 5: Commit** „Voicemail: Nachrichten lesen und löschen als eigenes Modul“

### Task 3: Postfächer speichern

**Files:**
- Modify: `db.py`, `waehlplan.py`, `anlage_asterisk.py`
- Test: `tests/test_db.py`, `tests/test_waehlplan.py`, `tests/test_anlage_asterisk.py`

**Interfaces:**
- Consumes: `nachrichten.list_messages`
- Produces: Tabelle `postfach (nummer TEXT PRIMARY KEY, eingeschaltet INTEGER NOT NULL DEFAULT 1, pin TEXT NOT NULL, sekunden INTEGER NOT NULL DEFAULT 25, email TEXT NOT NULL DEFAULT '')` als neuer letzter Eintrag der Umstiege.
- Produces: `waehlplan.Daten.postfaecher: list = ()` (letztes Feld, alle Zeilen), `waehlplan.mailboxes(d: Daten) -> str`, `AsteriskAnlage.spool: Path` (aus `VM_SPOOL_DIR`, sonst `/data/voicemail`).
- Produces API: `PUT /api/anlage/postfach/<nummer>` mit `{eingeschaltet, sekunden, pin, email}`. `GET /api/anlage` enthält `postfaecher: [{nummer, eingeschaltet, sekunden, email, neu, alt}]` und `mail: bool` (`VM_SMTP_USER` gesetzt). `DELETE /api/anlage/{anschluss|gruppe}/<nummer>?nachrichten=1`.

- [ ] **Step 1: Tests schreiben**
  - `mailboxes()`: `{nummer:"21", pin:"0471", email:"a@example.org"}` und Name `Müller, Büro; "Süd"|x` ergibt eine Zeile `21 => 0471,<Name ohne , ; | ">,a@example.org,,attach=yes|delete=no`. Ohne E-Mail ist das Feld leer und der letzte Teil fehlt. Abgeschaltete Postfächer fehlen.
  - Wählplan: 21 mit Postfach (25 s) → `Dial(…,25,…)`, danach `Set(POSTFACH=21)` und `Goto(aufsprechen,s,1)`. 22 ohne Postfach → wie bisher `Dial(…,60,…)` und `Hangup()`. Gruppe 30 mit Postfach → Klingelzeit aus `gruppe.sekunden`, `POSTFACH=30`, kein Bezug auf Postfächer der Mitglieder. Kontext `postfach` enthält `exten => <nr>,1,Return()` nur für eingeschaltete.
  - API: erstes Einschalten ohne PIN → 400; PIN `123`, `12345678901`, `12a4` → 400; Sekunden 4 und 121 → 400; E-Mail mit Komma, Zeilenumbruch oder ohne @ → 400; unbekannte Nummer → 400; spätere Änderung ohne PIN behält sie; kein `pin` in irgendeiner Antwort.
  - Nach dem Speichern wird nur `module reload app_voicemail.so` und `dialplan reload` gerufen, beim zweiten gleichen Speichern nichts.
  - Neue PIN löscht `<spool>/default/21/secret.conf`, eine Änderung ohne PIN lässt sie liegen.
  - Löschen: Anschluss mit 2 Nachrichten ohne `nachrichten=1` → 400, Text nennt `2 Nachrichten`, alles bleibt. Mit `nachrichten=1` sind Anschluss, Zeile in `postfach` und `<spool>/default/21` weg, der Ordner von 22 bleibt. Abschalten lässt den Ordner stehen.
  - `test_db`: eine Datenbank auf dem Stand vor diesem Umstieg bekommt die Tabelle, vorhandene Daten bleiben.
- [ ] **Step 2:** `tests/run.sh test_db test_waehlplan test_anlage_asterisk` → die neuen Prüfungen scheitern.
- [ ] **Step 3: Umsetzen.** `postfach` als weitere Art in `speichern()`; `mailboxes.conf` in `schreiben()` mit Rechten 0640 und in `NEULADEN` vor dem Wählplan. Beim Löschen zuerst Datenbank und Dateien für Asterisk, dann der Ordner.
- [ ] **Step 4:** dieselben Tests → ok, danach `tests/run.sh` → alle ok.
- [ ] **Step 5: Commit** „Ohne CME: Postfächer anlegen und speichern“

### Task 4: Aufsprechen und Abfragen in Asterisk

**Files:**
- Create: `asterisk/etc-anlage/voicemail.conf`
- Modify: `asterisk/etc-anlage/extensions.conf`, `asterisk/etc-anlage/modules.conf`, `waehlplan.py`, `docker-compose.anlage.yml`, `tests/anlage/einrichten.py`, `tests/anlage/szenarien.py`
- Test: Abläufe V3–V11, `tests/test_waehlplan.py`

**Interfaces:**
- Consumes: `POSTFACH`, Kontext `postfach`, `mailboxes.conf` (Aufgabe 3); `redirect`, `dtmf`, `ami` (Aufgabe 1)
- Produces: Kontexte `aufsprechen` und `abfragen`. In `szenarien.py`: `postfach(nr: str, **w) -> None` (PUT), `stand(nr: str) -> tuple[int, int]` (neu, alt aus `GET /api/anlage`).

`voicemail.conf` entspricht `asterisk/etc/voicemail.conf` mit diesen Abweichungen: `maxmsg=100`, `maxsecs=180`, `minsecs=2`, `tz=european`, `operator=no`, `minpassword=4`, `passwordlocation=spooldir` (eine am Telefon geänderte PIN bleibt so erhalten), keine Einbindung von `vm_general.conf`.

- [ ] **Step 1: Abläufe schreiben** (jeder räumt sein Postfach am Ende ab)
  - V3 niemand nimmt an: Postfach 21 mit 5 s. LABc ruft an, LABa klingelt und endet nach 5–7 s, LABc ist „up“, spricht 4 s nach der Ansage und legt auf. `stand("21") == (1, 0)`.
  - V4 Besetzt (486 vom einzigen Gerät), abgelehnt (603) und 302: jeweils binnen 2 s „up“. Bei 302 klingeln zwei Geräte und beide verstummen.
  - V5 kein Gerät angemeldet: binnen 2 s „up“.
  - V6 ohne Postfach: 603 → der Anruf endet, kein „up“.
  - V7 Gruppe 30 mit Postfach, 21 mit eigenem: LABd ruft 30, LABa (21) lehnt ab, LABc (22) klingelt weiter; nach der Klingelzeit spricht LABd auf, nur `stand("30")` steigt.
  - V8 Anrufer legt nach 1 s „up“ auf: `stand` unverändert.
  - V9 Anruf vom simulierten Amt an die Rufnummer von 21: Nachricht da, Anrufer `+49…`; `amt_absender()` zeigt weder Name noch Nummer des Anschlusses (wie A14).
  - V10 Abfragen: LABa wählt `*98`, drückt `1` und hört den Ton von LABc (`TONES["LABc"] in d.hears(20)`). `*9830` mit richtiger PIN geht, dreimal falsche PIN beendet den Anruf, `*9822` ohne Postfach wird abgelehnt. Ein Anrufer vom Amt, den LABa per REFER an `*98` und `*9821` gibt, hört nie eine Nachricht und wird getrennt.
  - V11 `NEUSTART` von Asterisk: `stand("21")` gleich, Abfragen geht. Eine über das Menü geänderte PIN gilt danach noch.
- [ ] **Step 2:** `tests/anlage/los.sh V3 V10` → scheitern (`No application 'VoiceMail'`).
- [ ] **Step 3: Umsetzen**
  - Module aus `asterisk/etc/modules.conf`: `res_adsi`, `res_smdi`, `app_voicemail`, `codec_gsm`, `format_gsm`, `format_wav_gsm`. `asterisk-prompt-de` liefert die Rückfall-Ansagen als GSM.
  - `[aufsprechen]` `s`: `Set(CHANNEL(language)=de)`, `VoiceMail(${POSTFACH}@default,b)` bei `DIALSTATUS` = `BUSY`, sonst `u`, dann `Hangup()`.
  - `[abfragen]`: `Gosub(anrufer,s,1)`. Kanäle `PJSIP/leitung-…` und leeres `ANLAGE_NR` → `Hangup(21)`. Ohne weitere Ziffern `VoiceMailMain(${ANLAGE_NR}@default,s)`, mit Ziffern `VoiceMailMain(<Ziffern>@default)`. Ist die Nummer nicht im Kontext `postfach`: `Hangup(1)`.
  - `waehlplan.extensions`: `*98` und `_*98X!` im Kontext `von-geraet` → `abfragen`.
  - Compose: `anlage-web` bekommt `spool:/data/voicemail` und `VM_SPOOL_DIR: /data/voicemail`.
- [ ] **Step 4:** `tests/anlage/los.sh V3 V4 V5 V6 V7 V8 V9 V10 V11` → alle ok, ohne Treffer bei „not registered|non-existent“.
- [ ] **Step 5:** `tests/anlage/los.sh` → alle ok (bisherige Abläufe ohne Postfach unverändert).
- [ ] **Step 6: Commit** „Ohne CME: Anrufe ins Postfach, Abfrage mit *98“

### Task 5: Apps und Benutzerseite

**Files:**
- Create: `postfach.py`, `tests/test_postfach.py`
- Modify: `phoneapp.py` (`my_box`, `vm_check`, `client_voicemail`, `RE_VM_FILE`), `portal.py` (`my_boxes`, Rechte-Muster, `user_data`), `anlage_asterisk.py` (`register`)
- Test: `tests/test_phoneapp.py`, Ablauf V12

**Interfaces:**
- Consumes: `nachrichten.*`, `Daten.postfaecher`, `Daten.gruppen`
- Produces: `postfach.register(app, an: AsteriskAnlage) -> None` füllt `app.config["VOICEMAIL"]` mit denselben Schlüsseln wie `voicemail.py` (`settings()["pilot"] == "*98"`, `settings()["mailboxes"]` ohne PIN, nur eingeschaltete) und zusätzlich `boxes(nummer: str) -> list[str]`: eigenes Postfach zuerst, dann die der Gruppen, in denen die Nummer Mitglied ist.
- Produces: `file` ist ohne CME eine feste Kennung `m<msg_id>` statt `msgNNNN`. `msg_path` und `msg_action` suchen damit die Nachricht in beiden Ordnern. So trifft eine Umnummerierung nie die falsche.
- Fehlt `boxes` (CME), bleibt es beim bisherigen einen Postfach und bei `msg\d{4}`.

- [ ] **Step 1: Tests schreiben**
  - 21 ist in Gruppe 30, 22 nicht: `/client/v1/voicemail?ext=21` enthält Nachrichten aus `21` und `30`, nach Zeit sortiert, bei 30 mit `caller_name` = `Alle: <Anrufer>`; `ext=22` nur die eigenen. Zugriff von 22 auf Audio, POST und DELETE von Box 30 → `Nachricht nicht gefunden.`
  - Umnummerieren: drei Nachrichten, Kennung der dritten merken, erste löschen (Datei wird `msg0001`), dann mit der alten Kennung löschen → die dritte ist weg, die zweite da. Zweites Löschen derselben Kennung → Fehler, nichts weiter gelöscht.
  - Kennungen `m../x`, `m`, `msg0000` → abgelehnt.
  - Anrufer `anonymous` oder leer: `caller == ""` und `caller_name == ""`, Antwort 200; in der Gruppe nur `Alle`.
  - `/client/v1/info` liefert `voicemail == "*98"`, sobald es ein eingeschaltetes Postfach gibt, sonst `""`.
  - Benutzerseite: Benutzer mit Nummer 21 sieht und löscht in 21 und 30, nicht in 22.
  - `test_phoneapp` und `test_voicemail`: Antworten mit CME unverändert.
- [ ] **Step 2:** `tests/run.sh test_postfach` → scheitert (Modul fehlt).
- [ ] **Step 3:** Umsetzen. `register()` vor `portal` und `phoneapp` aufrufen. Routen `/api/voicemail/audio/…` und `/api/voicemail/messages/…` wie in `voicemail.py`. Die Swift-Apps reichen `file` nur durch (`ClientAPI.swift`, `MediaLibrary.swift`, geprüft beim Planen). Für Android und Windows vorher nachsehen; passt die Kennung dort nicht, sie so wählen, dass es ohne neuen Build geht.
- [ ] **Step 4:** Ablauf V12 schreiben und fahren: Nachricht wie V3, dann über die Schnittstelle der App auflisten, Audio laden (`RIFF`), gehört setzen → `stand == (0, 1)`, löschen → `(0, 0)`. `tests/anlage/los.sh V12` → ok, `tests/run.sh` → alle ok.
- [ ] **Step 5: Commit** „Ohne CME: Postfächer in den Apps und auf der Benutzerseite“

### Task 6: Nachrichtenanzeige

Nur nach Erfolg am Gigaset in Aufgabe 1 oder nach Max' Entscheidung.

**Files:**
- Create: `lampe.py`, `tests/test_lampe.py`
- Modify: `halten.py` (Ereignisse weiterreichen), `anlage_asterisk.py`
- Test: Ablauf V13

**Interfaces:**
- Consumes: `VOICEMAIL["boxes"]`, `nachrichten.list_messages`, `ami.AMI.action`, `on_app_reg(name: str, angemeldet: bool)` aus `sharedline.py` (vorhandenen Empfänger behalten)
- Produces: `Lampe(ami, stand: Callable[[str], tuple[int, int]], telefone: Callable[[], dict[str, str]], empfaenger: Callable[[str], list[str]], host: str)`; `telefone()` = Gerätename → Nummer, nur `art == "telefon"`; `empfaenger(box)` = Nummern, deren Anzeige das Postfach zählt. Methoden `handle(event: dict)`, `alle()`, `angemeldet(geraet: str)`.
- `Halten(…, auch: Lampe | None = None)`: `handle` gibt jedes Ereignis weiter, `verbunden` ruft `alle()`.

- [ ] **Step 1: Tests schreiben** (AMI-Attrappe zählt Aktionen)
  - `MessageWaiting` mit `Mailbox: 30@default`, 21 und 22 sind Mitglieder, nur 21 hat ein Telefon: genau ein `PJSIPNotify` an `sip:21@<host>:5064`, Zahlen = Summe aus 21 und 30.
  - 0 neue → `Messages-Waiting: no`. Unveränderter Stand → kein zweites NOTIFY, nach `angemeldet("LABgig")` aber doch. `angemeldet` einer App → nichts.
  - Fehler beim Lesen des Spools hält `Halten.handle` nicht auf.
- [ ] **Step 2:** `tests/run.sh test_lampe` → scheitert.
- [ ] **Step 3:** Umsetzen. Auch nach jeder Änderung in Aufgabe 3 (`geaendert()`) `alle()` rufen: abgeschaltetes Postfach oder geänderte Gruppe ändert die Summe.
- [ ] **Step 4:** Ablauf V13: Nachricht für 21 → LABgig bekommt `yes`; in der App gelöscht → `no`; LABgig meldet sich neu an → Stand kommt erneut; Nachricht während `WEBAUS`, nach `WEBAN` kommt `yes`. `tests/anlage/los.sh V13 S22 S25 S27` → ok, `tests/run.sh` → alle ok.
- [ ] **Step 5: Commit** „Ohne CME: Nachrichtenanzeige am Tischtelefon“

### Task 7: E-Mail

**Files:**
- Modify: `asterisk/vm-mail.py`, `docker-compose.anlage.yml`
- Create: `tests/test_vm_mail.py`

**Interfaces:**
- Produces: Variablen im Stack, alle mit leerer Vorgabe: `SMTP_HOST`, `SMTP_PORT` (587), `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM`, `WHISPER_URL` an `anlage-asterisk`; an `anlage-web` dieselben Werte als `VM_SMTP_*` (dort auch für den QR-Code per Mail).

- [ ] **Step 1: Tests schreiben** (SMTP und Whisper durch Attrappen ersetzt)
  - ohne `WHISPER_URL`: kein „Abschrift“ und keine Marke im Text, Anhang unverändert.
  - `WHISPER_URL` gesetzt, Dienst antwortet: Abschrift steht im Text. Dienst scheitert: Mail geht trotzdem hinaus, Text `(keine Abschrift verfuegbar)` wie heute.
  - ohne `SMTP_USER`: Rückgabe 1, kein Verbindungsversuch.
- [ ] **Step 2:** `tests/run.sh test_vm_mail` → der erste Fall scheitert.
- [ ] **Step 3:** Umsetzen: Ohne `WHISPER_URL` den Abschnitt `Abschrift:` samt Marke entfernen.
- [ ] **Step 4:** `tests/run.sh test_vm_mail` → ok.
- [ ] **Step 5: Commit** „Voicemail per E-Mail auch ohne CME, Abschrift nur mit Whisper“

### Task 8: Oberfläche im Tab Anlage

**Files:**
- Modify: `static/anlage.js`

**Interfaces:**
- Consumes: API aus Aufgabe 3

- [ ] **Step 1: Umsetzen.** Im aufgeklappten Anschluss und in der Gruppe ein Formular `data-form="postfach"`: Haken „Postfach“, „Klingelzeit in Sekunden“ (nur beim Anschluss), „PIN (4–10 Ziffern)“ als Kennwortfeld mit Platzhalter „gespeichert, leer lassen zum Behalten“, „E-Mail (freiwillig)“, Knopf „Speichern“. Daneben „2 neue, 5 alte Nachrichten“. Hinweise: „Abhören am Telefon mit *98“, bei Gruppen „Abhören am Telefon mit *98<Nummer> und PIN“; ohne Mailserver „E-Mail-Versand ist nicht eingerichtet.“. Beim Löschen mit Nachrichten: „Anschluss wirklich löschen? Auch 7 Nachrichten werden gelöscht.“, erst dann `?nachrichten=1`.
- [ ] **Step 2: Im Browser prüfen** (`BLEIBT=1 tests/anlage/los.sh V3`, sonst telrise lokal mit erzeugten Werten): anlegen, ändern ohne PIN, falsche PIN zeigt die Meldung am Formular, abschalten, Gruppe, Löschen abbrechen und bestätigen; auch bei 375 px Breite und dunkel. Erwartet: keine Fehler in der Konsole, keine PIN in den Antworten.
- [ ] **Step 3: Commit** „Tab Anlage: Postfächer“

### Task 9: Dokumentation und Abnahme

**Files:**
- Modify: `README.md` („Betrieb ohne CME“), `CLAUDE.md`
- Create: `docs/superpowers/specs/2026-12-14-voicemail-ohne-cme-bericht.md`

- [ ] **Step 1:** README: Postfach einrichten, `*98`, Variablen für Mailserver und Whisper, Nachrichten liegen im Volume `spool`. Ohne installationsspezifische Angaben.
- [ ] **Step 2:** `tests/run.sh` → alle ok. `tests/anlage/los.sh` → alle ok.
- [ ] **Step 3: Abnahme auf der Testanlage mit Max.** Den Zugang zum Mailserver trägt er selbst im Stack ein.
  1. Anruf über die Deutsche Giganetz, niemand nimmt an → Nachricht auf iPhone und Mac, Anzeige am Gigaset, E-Mail mit Aufnahme.
  2. Am Gigaset mit `*98` abhören, in der App löschen → Anzeige geht aus.
  3. „Voicemail“ am iPhone, während Mac und Gigaset klingeln → alle still, Anrufer hört die Ansage.
  4. „Nicht stören“ auf allen Geräten → Ansage sofort.
- [ ] **Step 4:** Bericht mit Ergebnissen und allem Ungetesteten, CLAUDE.md um Stolpersteine ergänzen.
- [ ] **Step 5: Commit** „Voicemail ohne CME: Dokumentation und Bericht“

Danach Prüfung des ganzen Branches. Übernahme nach `main` und Push nur nach Max' Ja.
