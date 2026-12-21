# Chat intern Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Interne Anschlüsse schreiben sich kurze Nachrichten in den Apps (iOS, Mac, Windows), mit Status gesendet/zugestellt/gelesen, ohne Ton während eines Gesprächs, in beiden Betriebsarten.

**Architecture:** telrise hält Nachrichten in einer eigenen SQLite-Datei (`chat.py`, Kern ohne Flask) und liefert sie über `/client/v1/chat…` aus (`chat_web.py`). Änderungen laufen über einen eigenen Zähler `stand`: Die Apps holen `seit=<stand>` und erfahren Änderungen über ein inhaltsloses Ereignis `type: "chat"` im bestehenden Long-Poll; iOS bekommt für neue Nachrichten einen Alert-Push über den vorhandenen Outbox-Weg (eigener APNs-Schlüssel oder zentraler Push-Dienst aus B4).

**Tech Stack:** Python 3.12/Flask, sqlite3 (Standardbibliothek), push-relay-Outbox, SwiftUI (iOS/Mac, gemeinsamer `Telrise/Core`), Win32/C++ (Windows).

**Spec:** `docs/superpowers/specs/2026-12-16-blf-chat-domains-design.md`, Abschnitte „Wozu“, „Anti-Ziele“, „Ansätze/Chat“, „Bezug: alles je Anschluss“, „Schritt 3: Chat intern“, „Tests“.

## Global Constraints

- Alles gehört zur **Anschlussnummer**: Nachrichten an 22 sehen alle Apps von 22; gelesen auf einem Gerät = gelesen auf allen Geräten der Nummer. Nummern werden mit `praesenz.normal()` normalisiert gespeichert.
- Teilnehmer werden als Art + Kennung gespeichert: `nr` (Anschlussnummer) jetzt, `adr` (`name@domain`) erst in Schritt 4. Keine Adresse speichern; Schritt 4 ändert weder Tabelle noch App-Schnittstelle.
- Nur Text, höchstens **2000 Zeichen** (Unicode-Codepoints, Python `len`), Emoji ja, keine Dateien, keine Gruppen.
- Empfänger nur interne Anschlüsse (sonst 400 „Nur interne Empfänger“) mit mindestens einem App-Gerät (`telrise-phoneapp-mobile`, `art != "telefon"`; sonst 400 „Dieser Anschluss hat keine App“).
- Ratenbegrenzung 30 Nachrichten je Minute je Gerät (Feld `device`, ohne: je Nummer) → 429 mit `Retry-After`.
- **Inhalt nie in Protokolle**, nie in den Ereignispuffer des Long-Polls, nie in Fehlermeldungen: Protokoll nur `Chat: <von> -> <an> (<n> Zeichen)`.
- Während eines Gesprächs: kein Ton, keine Vibration, nur Banner (iOS `interruption-level: passive` ohne `sound`, Mac Toast ohne „Tink“, Windows Infobereich-Meldung mit `NIIF_NOSOUND`). Eine Nachricht darf die Audio-Sitzung nie anfassen.
- Push-Text: nur mit eigenem APNs-Schlüssel (`einrichtung.apns_da(<PHONEAPP_DATA_DIR>)`) Absendername und Text gekürzt auf 100 Zeichen; über den zentralen Push-Dienst nur „Neue Nachricht“ ohne Namen und Text (der Inhalt verlässt die Installation nicht).
- Aufbewahrung Standard **90 Tage**, einstellbar 1–3650 (DB-Dokument `chat` = `{"tage": 90}`); ältere Nachrichten werden gelöscht, `stand` sinkt dabei nie.
- Modul „Chat“ in `modul.py` (ohne Container, Standard an); aus = alle `/client/v1/chat…` 404 „Das Modul Chat ist ausgeschaltet.“, `/client/v1/info` meldet `chat: false`, Apps blenden den Tab aus; Daten bleiben. Mit CME gibt es keine Module: Chat ist immer an.
- `ANLAGE=cme` bleibt Zeichen für Zeichen gleich, wo der Chat nicht hinkommt: `kamailio.cfg` unverändert (`tests/test_kamailio_cfg.py`), `telrise.db` bleibt auf `VERSION_CME` (eigene Datei `telrise-chat.db`, siehe Entscheidungen).
- UI-Texte, Protokolle und Commit-Messages deutsch. Keine E-Mail-Adressen und Passwörter in Code, Tests oder Commits. Commits enden mit `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Entscheidungen beim Planen (vom Nutzer zu bestätigen)

- **E1 Berechtigung:** Die Apps melden sich mit dem gemeinsamen App-Schlüssel an, wie bei Voicemail, Aufnahmen und Besetztanzeige. „Nur eigene Unterhaltungen“ heißt: Die API liefert und ändert nur Nachrichten, an denen die angefragte Nummer `ext` beteiligt ist. Wer den App-Schlüssel hat, kann jede Nummer angeben (wie heute bei Voicemail). Ein Schutz je Gerät bräuchte eine neue Anmeldung der Apps und gehört in einen eigenen Schritt.
- **E2 Eigene Datei `telrise-chat.db`** (eigene `user_version`) statt einer Tabelle in `telrise.db`: Die Tabelle müsste sonst über `Db.anlage()` angelegt werden und höbe die Datenbank einer CME-Anlage auf Version 8; dann ließe sie sich mit einer älteren Fassung von telrise nicht mehr öffnen. `db.py --export` betrifft den Chat nicht.
- **E3 Push über den zentralen Dienst ohne Inhalt** (siehe Global Constraints).
- **E4 „Im Gespräch“ entscheidet der Server** für den Push nach der Besetztanzeige der Empfängernummer (`klingelt`, `spricht`, `gehalten` → passiv, ohne Ton); im Vordergrund entscheidet die App selbst nach ihrem eigenen Gesprächszustand. Abgemeldete Apps („Nicht stören“) bekommen den Push ebenfalls nur passiv.
- **E5 Einstellung „Aufbewahrung“** als Karte „Chat“ wie die Domain-Regeln: Tab Anlage ohne CME, Tab Softphone mit CME.

## Review Focus

- Empfänger-App war tagelang aus und hat mehr als 500 Nachrichten verpasst: Abholen in Seiten (`mehr: true`) liefert alle innerhalb der Aufbewahrung, nichts doppelt, nichts fehlt (Test in Task 1).
- Aufräumen löscht alle Nachrichten, danach Neustart von telrise: `stand` ist danach nicht kleiner als vorher, Apps mit altem `seit` verpassen keine neue Nachricht (Test in Task 1).
- Text an der Grenze und kaputte Eingaben: genau 2000 Zeichen mit Emoji ok, 2001 abgelehnt, nur Leerzeichen abgelehnt, `\r\n` → `\n`, NUL und andere Steuerzeichen außer `\n`/`\t` abgelehnt (Test in Task 1); die Apps zählen wie der Server Unicode-Scalars, nicht Grapheme (Task 5–7).
- Anschluss gelöscht oder App-Gerät entfernt, nachdem es Nachrichten gab: Verlauf bleibt lesbar und markierbar, neue Nachrichten an ihn → 400 (Test in Task 2).
- Text taucht nirgends auf, wo er nicht hingehört: Protokoll von telrise, Ereignis im Long-Poll, Push über die Zentrale (Tests in Task 2 und Task 4).

---

### Task 1: Kern `chat.py` (Speicher, Senden, Abholen, Status, Aufräumen)

**Files:**
- Create: `chat.py`
- Test: `tests/test_chat.py`

**Interfaces:**
- Consumes: `praesenz.normal(nr) -> str`.
- Produces:
  - `MAX_TEXT = 2000`, `class ChatFehler(ValueError)` (Text ist die Meldung für die API).
  - `pruefe_text(text: str) -> str`: `\r\n`/`\r` → `\n`, außen `strip()`; leer → `ChatFehler("Text fehlt.")`; `len > 2000` → `ChatFehler("Text zu lang (höchstens 2000 Zeichen).")`; Steuerzeichen (Kategorie `Cc`) außer `\n`/`\t` → `ChatFehler("Text enthält ungültige Zeichen.")`.
  - `class Chat(pfad: Path, uhr=time.time)`: Datei `pfad` (in telrise `<cfgdir>/telrise-chat.db`), `user_version` 1, thread-sicher (ein Lock, `check_same_thread=False`).
    - Tabelle `nachricht(id INTEGER PRIMARY KEY AUTOINCREMENT, von_art TEXT NOT NULL, von TEXT NOT NULL, an_art TEXT NOT NULL, an TEXT NOT NULL, text TEXT NOT NULL, zeit REAL NOT NULL, zugestellt REAL, gelesen REAL, stand INTEGER NOT NULL)`, Indizes auf `(an, stand)` und `(von, stand)`; Tabelle `meta(schluessel TEXT PRIMARY KEY, wert INTEGER NOT NULL)` mit `stand` (wird nie kleiner, auch wenn alle Zeilen gelöscht sind).
    - `senden(von: str, an: str, text: str) -> dict`: speichert (`*_art = "nr"`), neuer `stand`, gibt die Nachricht zurück.
    - `abholen(nr: str, seit: int, grenze: int = 500) -> dict`: `{"stand": int, "nachrichten": [...], "mehr": bool}` — Zeilen mit `von == nr` oder `an == nr` und `stand > seit`, aufsteigend nach `stand`, höchstens `grenze`; `stand` der Antwort = höchster gelieferter `stand` (bei `mehr`) bzw. aktueller Gesamtstand. Bei eingehenden Zeilen ohne `zugestellt` setzt sie `zugestellt = uhr()` mit neuem `stand` und gibt die betroffenen Absendernummern in `"zugestellt_an": [...]` zurück (für Ereignisse).
    - Nachricht als dict: `{"id", "von", "an", "text", "zeit", "zugestellt", "gelesen"}` (Zeiten Epoch-Sekunden oder `None`).
    - `gelesen(nr: str, mit: str, bis_id: int) -> list[str]`: setzt `gelesen` (und fehlendes `zugestellt`) für Zeilen `an == nr`, `von == mit`, `id <= bis_id`; gibt `[mit]` zurück, wenn sich etwas änderte, sonst `[]`.
    - `aufraeumen(tage: int) -> int`: löscht Zeilen mit `zeit < uhr() - tage*86400`, gibt die Zahl zurück.
    - `stand: int` (Eigenschaft).

- [ ] **Step 1: Write the failing tests** in `tests/test_chat.py` (Stil wie `tests/test_praesenz.py`: Funktionen, am Ende aufgerufen, Temp-Ordner, feste Uhr):
  - `test_text_pruefung`: `pruefe_text("a\r\nb ") == "a\nb"`; `"😀" * 2000` ok; `"x" * 2001` → `ChatFehler`; `"   "` → „Text fehlt.“; `"a\x00b"` und `"a\x1bb"` → „Text enthält ungültige Zeichen.“; `"a\tb"` ok.
  - `test_senden_abholen_zugestellt`: 21 → 22; `abholen("22", 0)` liefert sie mit `zugestellt` gesetzt und `zugestellt_an == ["21"]`; `abholen("21", s_vorher)` liefert dieselbe Zeile mit `zugestellt`; zweites `abholen("22", 0)` ändert nichts mehr (`zugestellt_an == []`).
  - `test_gelesen_nur_eigene`: `gelesen("23", "21", id)` ändert nichts; `gelesen("22", "21", id)` → `["21"]`, Zeile hat `gelesen`; Wiederholung → `[]`.
  - `test_seiten`: 1203 Nachrichten 21 → 22; `abholen("22", 0, grenze=500)` dreimal mit dem jeweils gelieferten `stand` ergibt genau 1203 verschiedene IDs, `mehr` nur bei den ersten beiden.
  - `test_stand_sinkt_nie`: senden, `aufraeumen(1)` nach 2 Tagen löscht alles, neues `Chat(pfad)` (Neustart) hat `stand` ≥ vorher; neue Nachricht hat größeren `stand`.
  - `test_normalisierung`: `senden("+4930274191283", "22", …)` speichert `normal()`; `abholen("4191283"…)` gemäß `normal()` findet sie.

- [ ] **Step 2: Run** `tests/run.sh test_chat` — Expected: FAIL (`chat` fehlt).

- [ ] **Step 3: Implement** `chat.py` nach den Interfaces. `stand` erhöhen und Zeile schreiben in einer Transaktion (`BEGIN IMMEDIATE`).

- [ ] **Step 4: Run** `tests/run.sh test_chat` — Expected: PASS.

- [ ] **Step 5: Commit** `chat.py tests/test_chat.py`, Message „Chat: Kern mit eigener Datenbank“.

---

### Task 2: Schnittstellen, Ereignis, Push, Modul und Aufbewahrung (`chat_web.py`)

**Files:**
- Create: `chat_web.py`
- Modify: `phoneapp.py` (Aufruf von `chat_web.register`, Feld `chat` in `/client/v1/info`), `modul.py` (`"chat": _modul("Chat", False)`), `tests/run.sh` nur falls neue Dateien dort eingetragen werden müssen
- Test: `tests/test_chat_api.py`

**Interfaces:**
- Consumes: Task 1; `app.config["ANLAGE"].numbers()` (`[{"number","name"}]`), `app.config["PRAESENZ"].zustand(nr)`, `notify_event(ext, ev)`, `queue_push(token, env, payload, collapse="", alert=True)` und `mobiles()` aus `phoneapp.register` (als Argumente übergeben), `signed_off()`, `modul.aus(db)`, `einrichtung.apns_da(data)`.
- Produces:
  - `register(app, db, cfgdir, data: Path, notify_event, queue_push, mobiles, signed_off, demo=False) -> chat.Chat`, aufgerufen am Ende von `phoneapp.register` nach `notify_event`; legt `app.config["CHAT"]` an.
  - App-Schnittstelle (App-Schlüssel wie alle `/client/v1/`):
    - `GET /client/v1/chat?ext=21&seit=0` → `{"ok": true, "stand", "nachrichten", "mehr", "namen": {nr: name}}` (`namen` für alle vorkommenden Nummern aus `numbers()`, unbekannte fehlen).
    - `POST /client/v1/chat` `{"ext", "an", "text", "device"?}` → `{"ok": true, "nachricht": {...}}`; Fehler 400 mit den Meldungen aus Global Constraints und Task 1, `an == ext` → 400 „Nachricht an sich selbst geht nicht.“, 429 „Zu viele Nachrichten, bitte kurz warten.“
    - `POST /client/v1/chat/gelesen` `{"ext", "mit", "bis"}` → `{"ok": true, "stand"}`.
    - `GET /client/v1/chat/ziele?ext=21` → `{"ok": true, "ziele": [{"nummer", "name"}]}`: interne Nummern mit App, ohne die eigene, sortiert nach Nummer.
    - `/client/v1/info` bekommt `chat: true|false` (Modul an/aus).
  - Ereignis: nach jeder Änderung `notify_event(<nr>, {"type": "chat", "stand": <stand>})` an jede betroffene Nummer (Empfänger und Absender beim Senden; Absender bei zugestellt/gelesen; Leser selbst bei gelesen, für seine anderen Geräte). Kein Text, keine Namen.
  - Push (nur neue Nachricht, nur an Geräte der Empfängernummer mit `apns.token`, `art != "telefon"`): `{"aps": {"alert": {"title", "body"}, "category": "CHAT", "thread-id": "chat-<von>", "sound": "default" | (fehlt, "interruption-level": "passive")}, "chat": {"von": <nr>, "id": <id>}}`. Mit eigenem APNs-Schlüssel `title` = Name des Absender-Anschlusses (sonst Nummer), `body` = Text, nach 100 Zeichen gekürzt mit „…“; ohne: `title` „Neue Nachricht“, `body` „Tippen zum Lesen“. Passiv ohne `sound`, wenn `PRAESENZ.zustand(an)[0] in ("klingelt", "spricht", "gehalten")` oder das Gerät in `signed_off()` steht.
  - Verwaltung: `GET /api/chat` → `{"tage", "modul_an"}`, `PUT /api/chat` `{"tage": 1..3650}` (nur Administratoren wie `/api/domains`). Aufräumen beim Start und alle 3600 s (nicht in `TELRISE_DEMO`).

- [ ] **Step 1: Write the failing tests** in `tests/test_chat_api.py` (Flask-Testclient wie `tests/test_praesenz_api.py`, Fake-Anlage 21/22/23/29, Mobilgeräte: 21 und 22 je eine App mit APNs-Token, 23 eine App ohne Token, 29 nur `art: "telefon"`; Outbox im Temp-Ordner):
  - `test_senden_und_abholen`: POST 21 → 22 ok; GET ext=22 liefert sie mit `zugestellt` und `namen["21"]`; Long-Poll-Ereignis `{"type": "chat", "stand"}` für 22 und 21, ohne Feld `text`.
  - `test_ablehnungen`: an 29 → 400 „Dieser Anschluss hat keine App“; an `"+493012345678"` und `"999"` → 400 „Nur interne Empfänger“; an sich selbst → 400; 2001 Zeichen → 400; ohne App-Schlüssel → 401.
  - `test_rate`: 30 POST mit `device: "MOBa"` ok, der 31. → 429 mit `Retry-After`; anderes Gerät derselben Nummer geht weiter.
  - `test_gelesen_alle_geraete`: 22 markiert gelesen → Ereignis an 21 und 22; GET ext=21 zeigt `gelesen`.
  - `test_push_inhalt`: mit eigenem APNs-Schlüssel (Dateien wie in `einrichtung.apns_da`) enthält der Outbox-Auftrag Titel „Max“ und den gekürzten Text (101 Zeichen → 100 + „…“), `sound`; ohne Schlüssel nur „Neue Nachricht“, der Text kommt in keiner Outbox-Datei vor; 22 im Zustand `spricht` → `interruption-level: passive`, kein `sound`.
  - `test_kein_text_im_protokoll`: stdout während Senden/Abholen/Gelesen (capsys o. ä.) enthält den Text nicht, aber `Chat: 21 -> 22 (`.
  - `test_geloeschter_empfaenger`: Nachricht 21 → 22, dann 22 aus `numbers()` entfernt: GET ext=21 liefert die Nachricht weiter, POST an 22 → 400 „Nur interne Empfänger“.
  - `test_modul_aus`: Dokument `module` = `{"aus": ["chat"]}` → alle vier Routen 404 mit „Das Modul Chat ist ausgeschaltet.“, `/client/v1/info` `chat: false`; wieder an → Daten noch da.
  - `test_aufbewahrung`: PUT `/api/chat` `{"tage": 0}` und `{"tage": 3651}` → 400; `{"tage": 1}` ok und löscht beim nächsten Aufräumen Nachrichten älter als 1 Tag.

- [ ] **Step 2: Run** `tests/run.sh test_chat_api` — Expected: FAIL.

- [ ] **Step 3: Implement** `chat_web.py`, die Änderungen in `phoneapp.py` und `modul.py`. Ratenfenster gleitend im Speicher (`deque` je Schlüssel). Modul-Prüfung je Anfrage über `modul.aus(db)` (mit CME leer = an).

- [ ] **Step 4: Run** `tests/run.sh test_chat_api test_chat test_module test_phoneapp test_kamailio_cfg` und danach `tests/run.sh` — Expected: alles PASS.

- [ ] **Step 5: Commit**, Message „Chat: Schnittstellen für die Apps, Ereignisse, Push, Modul und Aufbewahrung“.

---

### Task 3: Oberfläche (Karte „Chat“)

**Files:**
- Create: `static/chat.js`
- Modify: `static/anlage.html` und die Stellen, an denen die Karte aus `static/domains.js` im Tab Anlage und im Tab Softphone erscheint (gleiches Muster)
- Test: `tests/test_chat_api.py` (nur, falls eine Route dazukommt)

**Interfaces:**
- Consumes: `GET/PUT /api/chat` aus Task 2.

- [ ] **Step 1:** Karte „Chat“ nach dem Muster der Karte „Adressen nach draußen“ (`static/domains.js`): Feld „Nachrichten aufbewahren (Tage)“, Knopf „Speichern“, Hinweis „Ältere Nachrichten werden gelöscht.“; ohne CME zusätzlich „Modul ausgeschaltet – Tab Module“, wenn `modul_an` falsch ist. Fehlermeldungen der API anzeigen.
- [ ] **Step 2:** Im Browser mit `TELRISE_DEMO=1` (Tab Softphone) und in der Testanlage (Tab Anlage) ansehen: Laden, Speichern, Fehler bei 0. Ergebnis mit Screenshot im Bericht festhalten.
- [ ] **Step 3: Commit**, Message „Chat: Karte für die Aufbewahrung“.

---

### Task 4: Testanlage, Abläufe C1–C4

**Files:**
- Modify: `tests/anlage/szenarien.py`, `tests/anlage/los.sh` (Kopfkommentar), keine neue Compose-Datei

**Interfaces:**
- Consumes: Task 2 über HTTP mit dem App-Schlüssel (`ruf(...)` wie `pz()` in den Abläufen B).

- [ ] **Step 1: Write the scenarios** (`@scenario`, Namen `c1_…` bis `c4_…`):
  - `c1_nachricht`: Long-Poll von 22 (Thread, `since` aus erstem Aufruf) wartet; 21 schreibt „Kunde wartet auf Rückruf 😀“ → Long-Poll endet vor Ablauf mit `type: chat`; GET ext=22 enthält den Text mit `zugestellt`; GET ext=21 zeigt `zugestellt`.
  - `c2_gelesen`: 22 markiert gelesen; Ereignis bei 21; GET ext=21 zeigt `gelesen`.
  - `c3_grenzen`: Anschluss 29 anlegen (ohne Gerät) → 400 „Dieser Anschluss hat keine App“, danach wieder löschen; `+4930…` → 400; 2001 Zeichen → 400; 31 Nachrichten in einer Minute mit `device: LABa` → die 31. 429.
  - `c4_modul_und_protokoll`: Modul Chat aus (`PUT /api/module/chat`) → `/client/v1/chat` 404, `/client/v1/info` `chat: false`; wieder an → Nachricht aus C1 noch da; `docker logs` von telrise enthält „Kunde wartet“ nicht.
- [ ] **Step 2: Run** `tests/anlage/los.sh C1 C2 C3 C4` — Expected: alle ok.
- [ ] **Step 3: Run** den vollen Lauf `tests/anlage/los.sh` — Expected: rc 0, alle Abläufe ok (bisher 132 plus C1–C4), Zusatzläufe `OHNE_EXT=1` und `OHNE_STANDORTE=1` grün.
- [ ] **Step 4: Commit**, Message „Chat: Abläufe C1–C4 in der Testanlage“.

---

### Task 5: Mac-App (Reiter „Nachrichten“)

**Files:**
- Create: `softphone/Telrise/Core/Chat.swift` (gemeinsam für iOS und Mac, wie `Kollegen.swift`)
- Modify: `softphone/Telrise/Core/ClientAPI.swift`, `softphone/TelriseMac/App/LobbyWatcher.swift`, `softphone/TelriseMac/UI/MenuPanel.swift`, `softphone/TelriseMac/UI/CallToast.swift`, Projektdatei, falls Dateien dort eingetragen werden müssen

**Interfaces:**
- Consumes: Task 2 (JSON-Felder exakt wie dort).
- Produces (für Task 6):
  - `ClientAPI.chat(ext:seit:) -> ChatAntwort`, `ClientAPI.chatSenden(ext:an:text:device:) -> ChatNachricht`, `ClientAPI.chatGelesen(ext:mit:bis:)`, `ClientAPI.chatZiele(ext:) -> [ChatZiel]`; `info.chat: Bool?` (fehlt bei älterem telrise = aus).
  - `final class ChatModell: ObservableObject` mit `unterhaltungen: [Unterhaltung]` (je Gegenüber: Nummer, Name, letzte Nachricht, Zeit, `ungelesen`), `nachrichten(mit:)`, `ungelesenGesamt`, `aktualisieren() async` (holt `seit=stand` bis `mehr == false`, liefert neu eingegangene fremde Nachrichten zurück), `senden(an:text:)`, `gelesen(mit:)`, `ziele`, `aktiv: Bool`.
  - Textlänge in den Apps: `text.unicodeScalars.count <= 2000`.

- [ ] **Step 1:** `ClientAPI` und `ChatModell`; `aktualisieren()` holt seitenweise, merkt `stand` unabhängig vom Erfolg des Ladens nicht (nur nach Erfolg), Fehler werden angezeigt, keine Heißlaufschleife (gleiche Regel wie Kollegen: nach Fehler wachsende Pause im Long-Poll).
- [ ] **Step 2:** `LobbyWatcher`: Fall `"chat"` → `chat.aktualisieren()`; für jede neu eingegangene fremde Nachricht: läuft ein Gespräch (`SIPManager.shared` hat einen aktiven Anruf) → Toast in `CallToast` ohne Ton; sonst Mitteilung mit Ton (Absender, Text gekürzt auf 100). Ist die Unterhaltung gerade offen, keine Mitteilung, sondern sofort `gelesen`.
- [ ] **Step 3:** `MenuPanel`: Reiter „Nachrichten“ neben „Kollegen“ mit Zähler der ungelesenen; Liste der Unterhaltungen; Unterhaltung mit Verlauf, Status je eigener Nachricht (✓ gesendet, ✓✓ zugestellt, ✓✓ blau gelesen), Eingabefeld (Enter sendet, Zeichenzähler ab 1800); „Neue Nachricht“ mit Auswahl aus `ziele`; in der Kollegenliste, der Anrufliste und dem Telefonbuch (wo die App eines zeigt) ein Knopf „Nachricht“ bei Nummern aus `ziele`. Reiter fehlt, wenn `info.chat != true`.
- [ ] **Step 4: Build** `ONLY=mac zsh softphone/build.command` — Expected: Build erfolgreich, App installiert; Build-Nummer notieren. Mit der Testanlage oder einem lokalen telrise von Hand prüfen, was ohne cme-server geht.
- [ ] **Step 5: Commit**, Message „Mac-App: Nachrichten“.

---

### Task 6: iOS-App (Tab „Nachrichten“, Push)

**Files:**
- Create: `softphone/Telrise/UI/NachrichtenView.swift`
- Modify: `softphone/Telrise/UI/ContentView.swift` (dritter Tab), `softphone/Telrise/App/HeldCallNotifications.swift` (Kategorie `CHAT`), `softphone/Telrise/UI/KollegenView.swift` und `softphone/Telrise/UI/CallHistoryView.swift` (Knopf „Nachricht“), Projektdatei falls nötig

**Interfaces:**
- Consumes: `ChatModell` und `ClientAPI.chat*` aus Task 5; Push-Payload aus Task 2 (`category "CHAT"`, `chat.von`, `chat.id`).

- [ ] **Step 1:** Tab „Nachrichten“ (Badge = ungelesen) mit Liste und Unterhaltung wie auf dem Mac; Laden beim Öffnen des Tabs und beim Wechsel in den Vordergrund; Long-Poll nur bei geöffnetem Tab (wie `KollegenView`, gleiche Pausenregel). Ein Gespräch, das aus dem Tab heraus beginnt, schaltet wie bei Kollegen auf den Tab Telefon.
- [ ] **Step 2:** Kategorie `CHAT` registrieren; Tippen auf die Mitteilung öffnet die Unterhaltung mit `chat.von`; `willPresent`: läuft ein Gespräch (CallKit), nur `.banner` ohne `.sound`, sonst `.banner` und `.sound`; ist die Unterhaltung offen, gar nichts zeigen und `gelesen` senden. Optional: Aktion „Antworten“ mit Texteingabe (`UNTextInputNotificationAction`), sendet über `ClientAPI.chatSenden`.
- [ ] **Step 3: Build** `ONLY=ios zsh softphone/build.command` — Expected: kompiliert; Build-Nummer notieren.
- [ ] **Step 4: Commit**, Message „iOS-App: Nachrichten“.

---

### Task 7: Windows-App (Fenster „Nachrichten“)

**Files:**
- Create: `softphone/windows/src/chat.h`, `softphone/windows/src/chat_logik.h` (reine Logik: Unterhaltungen bilden, `stand`, ungelesen, Textlänge in Codepoints aus UTF-8), `softphone/windows/src/ui_chat.cpp`
- Modify: `softphone/windows/src/http.cpp`, `http.h` (Chat-Aufrufe), `app.cpp` (Long-Poll-Fall `chat`, Infobereich-Menü „Nachrichten“), `CMakeLists.txt`, `softphone/windows/README.md`

**Interfaces:**
- Consumes: Task 2; Muster von `kollegen.h`/`kollegen_logik.h`/`ui_kollegen.cpp`.

- [ ] **Step 1:** Logik in `chat_logik.h` mit kleinem Test (clang++ wie bei `kollegen_logik.h`): Seitenweises Abholen bis `mehr == false`, Zusammenfassen je Gegenüber, Zählen ungelesen, Codepoints aus UTF-8 (`"😀"` = 1).
- [ ] **Step 2:** Fenster „Nachrichten“ über das Infobereich-Menü (Liste links, Verlauf rechts, Eingabe unten, „Neue Nachricht“ aus `ziele`), Infobereich-Meldung bei neuer Nachricht: im Gespräch mit `NIIF_NOSOUND`, sonst mit Ton; Menüeintrag fehlt, wenn `info.chat` nicht wahr ist.
- [ ] **Step 3: Build** `softphone\windows\build.ps1` auf einem Windows-Rechner mit MSVC — wenn keiner erreichbar ist: Logik mit clang++ testen und im Bericht „nicht gebaut“ vermerken.
- [ ] **Step 4: Commit**, Message „Windows-App: Nachrichten“.

---

### Task 8: Dokumentation

**Files:**
- Modify: `CLAUDE.md` (Zeile in der Tabelle „Aufbau“, Absatz „Chat intern (…)“ unter „Betrieb ohne CME“ im Stil der anderen, Testanlage: Abläufe C1–C4 und neue Zahl), `README.md` (kurzer Abschnitt für Administratoren)
- Create: `docs/superpowers/specs/2026-12-17-chat-intern-bericht.md` (was gebaut wurde, Entscheidungen E1–E5 und während der Umsetzung, was getestet ist, was nicht, Build-Nummern)

- [ ] **Step 1:** Texte schreiben; Zahlen nur aus echten Läufen.
- [ ] **Step 2: Commit**, Message „Chat: Dokumentation und Bericht“.
