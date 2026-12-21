# Chat intern – Bericht (17.12.2026, Branch `chat`)

Entwurf: `2026-12-16-blf-chat-domains-design.md`, Schritt 3. Plan: `docs/superpowers/plans/2026-12-17-chat-intern.md`. Ausführliche Fassung der Fakten: CLAUDE.md, Absatz „Chat intern“.

## Gebaut
- `chat.py` (Kern), `chat_web.py` (Schnittstellen, Push, Aufräumen), `static/chat.js` (Karte), Modul `chat` in `modul.py`.
- Abläufe C1–C4 in `tests/anlage/szenarien.py`.
- Apps: `Core/Chat.swift` (Mac und iOS), `ChatBereich.swift` (Mac), `NachrichtenView.swift` (iOS), `ui_chat.cpp`, `chat_logik.h` (Windows).

## Entscheidungen
- E1 App-Schlüssel gilt für jede Nummer (wie Voicemail); Schutz je Gerät später.
- E2 Eigene Datei `telrise-chat.db`, damit `telrise.db` einer CME-Anlage auf `VERSION_CME` bleibt.
- E3 Über den zentralen Push-Dienst nur „Neue Nachricht“. Die Durchwahl des Absenders steht trotzdem in `chat.von` und `thread-id` (ohne Name, ohne Text).
- E6 (Schlussprüfung) Nummern gelten überall als letzte 8 Ziffern (`praesenz.normal`): Mit CME ist die eigene Nummer der Apps die volle DN (+49…), vorher erschienen eigene Nachrichten als Unterhaltung mit sich selbst, ungelesen blieb 0, gelesen ging nie hinaus. Der Server liefert `ich` (GET und POST `/client/v1/chat`), `ziele[].nummer` normalisiert plus `anzeige` (Rufnummer der Anlage); Swift (`ChatModell.normal`) und Windows (`chat::Normal`) vergleichen nur diese Form, auch bei Einsprüngen aus Kollegen, Anrufliste und Mitteilung. `seit`/`bis` über 2^63−1 → 400 statt 500. Windows übernimmt den Stand des Servers auch, wenn er kleiner ist (zurückgespielte `telrise-chat.db`), wie Swift.
- E4 Der Server entscheidet für den Push nach der Besetztanzeige (`klingelt`, `spricht`, `gehalten` oder abgemeldet → passiv).
- E5 Karte „Chat“ wie die Domain-Regeln.
- Während der Umsetzung: `chat` steht in `/client/v1/info` immer (mit CME `true`; `test_push_enc` entsprechend erweitert). Ein Fehler im Push nach gespeicherter Nachricht ergibt trotzdem 200 (sonst doppelter Versand). `pruefe_text` lehnt Einzel-Surrogate ab. C3 sendet mit eigener Gerätekennung, damit der Ratenzähler nicht mit C1/C2 kollidiert. Mac: Knöpfe nie in Knöpfen, `sendeFehler` getrennt von Ladefehlern, Lesen lokal erst nach Bestätigung. iOS: Kaltstart-Tipp über `ChatNavigation.ausstehend`. Windows: Enter über Unterklasse des Eingabefelds.

## Getestet
- `tests/run.sh` grün (nach Task 2 und 3: 58/58).
- Testanlage, voller Lauf: 136/136, rc 0, `OHNE_EXT=1` 5/5, `OHNE_STANDORTE=1` 11/11, C1–C4 grün.
- Karte im Browser: CME-Demo (0 → Fehler, 30 gespeichert), ohne CME (Hinweis „Modul ausgeschaltet – Tab Module“).
- Builds: Mac 778, 779, zuletzt installiert 781; iOS 780, 781 nur kompiliert; Windows nicht gebaut, Logiktest 61/61.

## Nicht geprüft
Geräte, Push (eigener Schlüssel und Zentrale), echter Server, Windows-Build, Tippen auf die iOS-Mitteilung beim Kaltstart, Enter in der Windows-App; „Antworten“ auf der Mitteilung bewusst nicht gebaut.

## Bekannte Grenzen
iOS-Badge auf anderen Tabs nur per Push; Windows-Meldung öffnet das Fenster nicht; Shift+Enter sendet auch; Ratenzähler zählt abgelehnte Sendungen mit und behält leere Deques; Chat-Ereignisse teilen den 100er-Puffer; Kürzen kann ZWJ-Emoji teilen; `ziele` liest `mobiles()` je Nummer; Windows-Wiederholung nach Ladefehler alle 20 s auch bei verstecktem Fenster; Mac: überlappende `aktualisieren()` können eine Mitteilung verlieren, kein wachsender Backoff, Verlauf wächst im Speicher.
