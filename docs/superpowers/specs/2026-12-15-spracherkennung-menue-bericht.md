# Bericht: Spracherkennung im Ansagemenü

Stand 15.12.2026. Zum Plan `docs/superpowers/plans/2026-12-15-spracherkennung-menue.md`, Entwurf `docs/superpowers/specs/2026-12-15-spracherkennung-menue-design.md`, Folgeschritt zum Ansagemenü (Bericht `2026-12-15-ansagemenue-ohne-cme-bericht.md`).

## Ergebnis
Ein Anrufer im Ansagemenü kann schon während der Ansage ein Stichwort eines Menüpunkts oder den Namen eines Anschlusses oder einer Gruppe sagen und landet dort, wo die Taste oder Durchwahl hinführt. Tasten gehen immer weiter, auch mehrstellige Durchwahlen. Es funktioniert in beiden Betriebsarten (mit und ohne CME), der Kern bleibt `menue.py`. Menüs ohne die neuen Felder erzeugen genau die bisherigen Zeilen (`tests/daten/ivr-cme-vorher.conf`, `tests/daten/waehlplan-vorher.conf` unverändert gültig).

Auf Branch `spracherkennung-menue`, noch nicht in `main`. Das Zusammenführen startet Max' Anlage neu und geschieht erst nach seinem Ja, außerhalb eines Gesprächs.

## Aufbau
- Ein Dienst `sprache_dienst.py` (Vosk, kleines deutsches Modell 0.15, SHA-256 im Dockerfile geprüft) spricht AEAP über WebSocket (Port 9091) mit Asterisk. Er läuft als Container `telrise-sprache` bzw. `anlage-sprache` aus dem telrise-Image; kein neues Image, `.github/workflows` unberührt.
- Asterisk: `SpeechBackground` spielt die Ansage und hört mit. Module `res_http_websocket res_aeap res_speech res_speech_aeap app_speech_utils`, im CME-Betrieb zusätzlich `func_dialplan`. `aeap.conf` `[sprache]` mit `codecs=slin16`, geschrieben von `asterisk/entrypoint.sh` aus `SPRACHE_URL`.
- Je Menü gibt der Wählplan dem Dienst die Zuordnung Wort → Extension (`set ziele`) und springt auf das Ergebnis nur, wenn `DIALPLAN_EXISTS(ivr-<id>,<ergebnis>,1)` gilt, sonst „ungültig“. Sätze („Ich verbinde mit …“, „…, richtig? Sagen Sie Ja oder drücken Sie die 1.“) liegen als WAV `menue-<id>-<v|f>-<ext>.wav` (mit CME `ivr-<id>-…`).
- Oberfläche: Schalter „Spracherkennung“ und „Namen erkennen“, Stichwortfelder je Taste, Hinweise zu unbekannten Wörtern und zum Dienst (`static/menue.js`, beide Tabs).

## Befunde des Probelaufs (Aufgabe 1)
- **Weg 2 (AEAP, Mithören während der Ansage) funktioniert:** 10 von 10 Testwörtern richtig, die Ansage bricht beim Treffer ab (Ergebnis 2,4–2,7 s ab SpeechBackground, davon 0,7 s Wortende), Tasten 2 und 21 kommen an.
- **Codec:** Der Name im AEAP-Setup ist bei 8 und 16 kHz gleich `slin`, der Dienst sieht die Rate nicht. Mit `codecs=slin16` liefert Asterisk immer 16 kHz. Vosk rechnet nicht selbst um (Rate 8000 am 16-kHz-Modell: „Sampling frequency mismatch“).
- **Tasten:** `SpeechBackground` sammelt sie als ein Ergebnis mit Grammatik `dtmf` (Bewertung 1000), nach jeder Ziffer wartet es `TIMEOUT(digit)` (Vorgabe 5 s), `#` beendet sofort. Die erste Taste stoppt die Ansage, danach geht kein Ton mehr an den Dienst. Ein eigenes `WaitExten` ist nicht nötig.
- **Wortschatz:** Wörter müssen im Modell stehen (`küche`, nicht `kueche`), sonst ignoriert Vosk sie still. Deshalb `GET /woerter` und der Hinweis im Editor; Bindestrich wird zu Leerzeichen (Vosk kennt keine Bindestrich-Wörter).
- **Bewertung:** Mit Grammatik liefert Vosk für jedes erkannte Wort 1,0. Gelöst über den Abstand zwischen bester und zweitbester Alternative und eine Gegenprobe (Erkenner mit `SetMaxAlternatives(3)` für den Abstand, zweiter ohne Grammatik; hört er das Wort nicht: höchstens 500). Gemessen: richtige Wörter 1000, „Tobi“ 500, „Doris“ 145–185 (zwei Messreihen, Nachfrage), „Tomas“ 1000 (klingt wie Max, nicht unterscheidbar), „Bananenbrot“ kein Treffer. `SICHER` 700.
- **Wortende:** Vosk meldet ein Wort erst, wenn danach weiter Ton kommt. Der Dienst wertet deshalb nach 0,7 s ohne Ton aus (Test „thomas ohne Stille“: 21 nach 2,5 s).
- **CPU:** rund 3 % eines Kerns je laufender Erkennung (beide Erkenner, aarch64, Messung Aufgabe 1).
- **Asterisk:** `Set(DB(…))` ist in Kanälen aus AMI-Originate gesperrt, im simulierten Amt gilt deshalb `live_dangerously` (nur dort).

## Geprüft
| Prüfung | Ergebnis |
|---|---|
| Python-Tests `tests/run.sh` | 28 Dateien ok |
| Testanlage `tests/anlage/los.sh` | 77/77 ok (vorher 63, neu M8 bis M21) |
| Wählplan ohne Spracherkennung vorher/nachher | identisch (beide Fixtures) |

Abläufe M8 bis M21 (Anruf vom simulierten Amt, gesprochene Testwörter mit Piper `de_DE-thorsten-medium` unter `tests/anlage/worte/`):
- M8: Probe, alle Wörter richtig, `ERROR=1` vor `SpeechCreate` stört nicht, Dauer von `set` 25–47 ms.
- M9: Stichwort „Verkauf“ → Untermenü, Taste 1 → Gruppe.
- M10: Name „Max“ → 21; die Ansage (6 s) bricht nach 2,5 s ab, 21 klingelt nach 6,8 s.
- M11: unbekanntes Wort → „ungültig“ nach 2,7 s, nichts klingelt, nichts geht nach draußen.
- M12: niedrige Bewertung („Doris“ ≈185 → Max) → Nachfrage; „ja“ → 21, Taste 1 → 21, „nein“ → ungültig.
- M13: Tasten „21“ und „22#“ im Sprachmenü stellen durch.
- M14: `*` und `#` als Tasten (Terminator `A`).
- M15: Dienst gestoppt → Menü wie ohne Erkennung; nach Neustart erkennt es wieder.
- M16: Dienst mitten im Gespräch getötet → Anrufer hängt nicht, Taste 1 führt weiter (21 klingelt 11,7 s nach dem Annehmen).
- M16b: Dienst während der ersten Ansage getötet, keine Taste bis nach der Wiederholung → die Ansage läuft in der Wiederholung wieder (kein sofortiges Durchlaufen aller Wiederholungen), Taste 1 stellt durch. Dafür baut das Menü die Sitzung vor jeder Wiederholung ab (`t`/`i`), SpeechCreate wird neu versucht und fällt auf „ohne Erkennung“ zurück.
- M17: gelöschter Anschluss („tobias“) → „ungültig“, keiner klingelt.
- M18: sechs Anrufe gleichzeitig: `set` 154–293 ms (Fenster 1 s), Ergebnis 3,2–3,9 s statt 2,4–2,7 s.
- M19: zweimal Rauschen während der Ansage → die Ansage läuft weiter, kein „ungültig“.
- M20: Taste 2, dann „ja“, dann 1 → 21 klingelt, andere nicht.
- M21: Dienst aus (`SpeechCreate` scheitert) → 3,2 s vom Annehmen bis zur Ansage (Grenze 4 s).
- M1 bis M7 laufen mit der 6-s-Ansage weiter.

Im Browser (Tab Anlage, Testanlage, über einen Hilfscontainer, danach entfernt): Schalter, Stichwortfelder erst mit Spracherkennung, „Xqzwurst“ → „Diese Wörter kennt die Erkennung nicht: …“, Dienst gestoppt → „Spracherkennung nicht erreichbar – Tasten gehen weiter.“

## Nicht geprüft (offen)
- **Echte Leitung (Deutsche Giganetz) und echte Geräte:** nur das simulierte Amt mit Piper-Wörtern. Echte Stimmen, Dialekte, Telefonqualität (G.711, Verzerrung), Rauschen und Echo sind ungetestet. Die Schwellen (500 für die Gegenprobe, Abstand 10, `SICHER` 700) beruhen auf wenigen Wörtern und gehören an echten Anrufen nachgestellt.
- **CME-Betrieb auf Max' Anlage:** nur Wählplan-Test gegen die Fixture und Unit-Tests, kein Anruf. Der Editor im Tab mit CME ist nicht im Browser gelaufen.
- **Echte Piper-Stimme für die Sätze:** auf der Testanlage ersetzt `MENUE_SPRACHE_ERSATZ` (Sekunden Stille, Testanlage 6, Sätze 1 s) die Sprachausgabe.
- **Produktiv-Compose:** nur `docker compose config` beider Stacks, nicht gestartet. Ob das Modell im Image beim Bau geladen wird, zeigt erst der Bau (Internet nötig).
- **Gesamtlauf `los.sh`:** 77/77 nach der letzten Fix-Runde, der einstündige Lauf davor hatte A13 nur wegen eines Namenskonflikts im Test (behoben).

## Sicherheit
Sprache führt nur dorthin, wo Taste oder Durchwahl hinkäme:
- Sprünge nur auf vorhandene Zeilen des Kontexts `[ivr-<id>]` (`DIALPLAN_EXISTS`), nie auf Muster, nie nach draußen. 110, `*98`, gelöschte Anschlüsse und Unsinn ergeben „ungültig“ (M11, M17).
- Namen bei ausgeschalteter Durchwahl liegen auf eigenen Extensions `n<nr>`, die per Taste nicht erzeugbar sind; der Schalter Durchwahl behält seine Bedeutung.
- Eine Durchwahl wird nie abgeschnitten: Nach der ersten Taste schickt der Dienst bis zum nächsten `set ziele` nichts mehr, und Asterisk schickt dann ohnehin keinen Ton mehr (M20).
- Stichwort doppelt oder gleich dem Namen eines anderen erreichbaren Ziels: Speichern abgelehnt. Zeichen, Länge und Anzahl werden geprüft.
- Keine Aufnahme gespeichert, der Dienst protokolliert je Ergebnis nur Menü, Wort, Bewertung.

## Was dabei auffiel
- **Bewertung 1000 immer** bei Grammatik: erst die Gegenprobe trennt sicher von unsicher.
- **`[unk]` zunächst als „ungültig“** brach bei Geräuschen die Ansage ab und konnte eine Durchwahl abschneiden. Jetzt zählt es nur, wenn der freie Erkenner ein echtes Wort hörte und die Äußerung ≥ 0,4 s dauerte (M19, M20).
- **Dienst aus:** Ausgelöst wird es, wenn `SpeechCreate` scheitert; das Menü spielt dann wie ohne Erkennung (Messung M21 oben). Unter einer toten festen IP antwortet niemand, Asterisk wartet 2 s (AEAP-Zeitlimit), telrise 1 s; abgelehnte Verbindungen und unbekannte Namen scheitern sofort. Beim Töten mitten im Gespräch (M16) meldet Asterisk `read failure`, danach je 1 s Zeitüberschreitung für `get` und `set`, SpeechBackground endet, der Anrufer hängt nicht.
- **Lost Update in `vmapps.saetze()`:** Ein Stand von vor der Sprachausgabe wurde danach gespeichert und überschrieb eine Änderung. Behoben (Aufgabe 3); eine Gegenprobe mit dem alten Code schlägt fehl.
- **Testanlage:** `ANSAGE = 6.0` überdeckte die Rufnummer `ANSAGE` des Amts (A13), umbenannt in `ANSAGE_S`. `STRFTIME(,,%s)` lag mit TZ=Europe/Berlin eine Stunde daneben, das Amt nimmt `${EPOCH}`. Das Netz der Anlage hat `ip_range <NETZ>.128/25`, damit feste Adressen nicht mit dynamischen kollidieren.

## Bekannte Grenzen
- **„Tomas“ und „Max“** sind nicht zu unterscheiden (gleicher Klang), ebenso gleich klingende Namen zweier Anschlüsse; dann hilft nur die Nachfrage oder die Taste.
- **Wörter außerhalb des Modell-Wortschatzes** (Eigennamen, Fremdwörter) erkennt Vosk nicht; der Editor warnt erst nach dem Speichern oder beim Öffnen, nicht schon beim Einschalten.
- **Name mit Nummer = Taste** geht zur Taste. „Ja“ bei der Nachfrage gilt unabhängig von der Bewertung.
- **Umbenennen** eines Anschlusses liest die Sätze nicht neu vor, der alte Satz spielt bis zum nächsten Speichern. Verwaiste Sätze bleiben bis dahin liegen.
- **Die Tastensperre** hängt an `set ziele` vor jedem `SpeechBackground`; die Zeitreserve von M21 (3,2 s gegen 4 s) ist knapp. Im ERSATZ-Modus sind die Sätze weiter 1 s Stille (nicht trivial zu ändern).
- **Durchwahl-Sprachmenüs** warten nach der letzten Taste immer `TIMEOUT(digit)` (2 s), weil `SpeechBackground` die Tasten selbst sammelt; `WaitExten` löste eindeutige Einzeltasten sofort auf.
- **CME-Betrieb, Wortliste:** `extensions_cme.conf` wird nur beim Speichern eines Menüs (oder Ändern der Menüliste) neu geschrieben, nicht bei Änderungen der DNs auf der CME. Wird ein DN gelöscht oder umbenannt, wählt `n<Nummer>` (Name ohne Durchwahl) eine tote Nummer, bis ein Menü wieder gespeichert wird. Ohne CME entsteht die Wortliste dagegen mit jedem Schreiben des Wählplans neu.
- **Länge der Wortliste:** `Set(SPEECH_ENGINE(ziele)=…)` wächst mit den Namen; Asterisks Puffer für Anwendungsdaten ist begrenzt (vermutlich ~8 KB). Bei Hunderten Anschlüssen und Gruppen mit Namen prüfen.
- **Stille bei gestopptem Dienst:** die ~3,2 s (M21) gelten für die feste IP der Anlage (`anlage-sprache`, niemand antwortet, Zeitlimit 2 s). Im CME-Stack (Name `sprache`) scheitert die Namensauflösung eines gestoppten Dienstes sofort, das Menü beginnt dort schneller.
- **`repeat`** bei „keine/falsche Eingabe“ läuft weiter endlos (von der CME geerbt).

## Ergänzungen: Sätze und Messwerte
- **Sätze:** `inhalt.erzeugt_saetze` merkt Text, Stimme und Tempo jedes Satzes (`satz_stempel`). Beim Umbenennen eines Ziels ist die Wortliste im Wählplan sofort neu, nur die Sätze gelten als veraltet.
- **Messwerte (Testanlage, ein Kern):** Ergebnis 2,4–2,7 s ab SpeechBackground (davon 0,7 s Stille); das 1-s-Fenster für `set` einzeln 25–47 ms. Sechs gleichzeitig: M18.

## Einführen (Merge nach `main`)
1. Erst nach Max' Ja und außerhalb eines Gesprächs: Portainer deployt nach dem Push selbst neu.
2. Nach dem Push zuerst den Image-Build der Actions abwarten, erst dann in Portainer „Pull and redeploy“. Sonst startet `telrise-sprache` mit dem alten Image ohne `sprache_dienst.py` und läuft in einer Schleife (harmlos, hört nach dem neuen Image auf).
3. `docker-compose.anlage.yml` hat im Netz `anlage` ein neues `ip_range`; das kann Docker veranlassen, das Netz neu anzulegen. Einmal gegen den laufenden Anlage-Stack prüfen (`docker compose up -d` im Wartungsfenster, Container danach erreichbar?).
4. Neue Dienste und Schalter in Tab Anlage bzw. Ansagemenü zuerst mit einem Testmenü prüfen; ohne Haken bei „Spracherkennung“ ändert sich nichts.
