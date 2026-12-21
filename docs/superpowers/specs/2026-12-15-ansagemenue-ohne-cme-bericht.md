# Bericht: Ansagemenü ohne CME

Stand 15.12.2026. Zum Plan `docs/superpowers/plans/2026-12-15-ansagemenue-ohne-cme.md`, Entwurf `docs/superpowers/specs/2026-12-15-ansagemenue-ohne-cme-design.md`, Teilprojekt 3, zweiter Schritt (nach der Voicemail).

## Ergebnis
Im Betrieb ohne CME hört ein Anrufer auf einer Rufnummer mit Menü eine vorgelesene Ansage und landet per Taste bei einem Anschluss, einer Gruppe, einem Postfach oder einem Untermenü. Eingerichtet wird es nur im Tab Anlage (Karte „Ansagemenüs“, Ziel-Auswahl bei den Rufnummern). Das Sprachmenü mit CME benutzt jetzt denselben Kern (`menue.py`) und denselben Editor (`static/menue.js`). Mit `ANLAGE=cme` (Standard) bleibt der Wählplan des Menüs Zeichen für Zeichen gleich (`tests/daten/ivr-cme-vorher.conf`, vor dem Umbau aufgenommen).

Auf Branch `ansagemenue-ohne-cme`, noch nicht in `main`. Das Zusammenführen startet Max' Anlage neu und geschieht erst nach seinem Ja, außerhalb eines Gesprächs.

## Geprüft
| Prüfung | Ergebnis |
|---|---|
| Python-Tests `tests/run.sh` | 26/26 ok |
| Testanlage `tests/anlage/los.sh` | 63/63 ok (vorher 56, neu M1 bis M7) |
| Wählplan mit CME vorher/nachher | identisch (Test gegen die aufgenommene Datei) |

Abläufe M1 bis M7 (Anruf vom simulierten Amt, Tasten per DTMF):
- M1: Taste → Anschluss klingelt, Ton in beide Richtungen.
- M2: Taste → Postfach, kein Gerät klingelt.
- M3: Taste → Untermenü → Gruppe.
- M4: keine Eingabe → nach den Wiederholungen aufgelegt.
- M5: Durchwahl an, `22` stellt durch, die Taste 2 allein wirkt erst nach der Wartezeit.
- M6: `110`, `*98`, `0049…` und eine unbekannte Nummer enden ohne Anruf am Amt.
- M7: intern das Menü wählen und eine Taste tippen.

## Nicht geprüft (offen)
- **Oberfläche im Tab Anlage:** am 15.12. im Browser auf der Testanlage durchgeklickt, ok: neues Menü anlegen („Gespeichert.“, Editor bleibt mit dem gespeicherten Menü offen), Aktionsliste ohne Warteschlange und Konferenz, Durchstellen-Ziel als Auswahl (21, 22, 23, 30), Ziel-Auswahl der Rufnummer mit Gruppe „Ansagemenüs“ und Verweis in beiden Karten, Löschen eines noch benutzten Menüs mit „Wird noch benutzt: Rufnummer …“ abgelehnt, Anhören liefert audio/wav, erneutes Öffnen zeigt die gespeicherten Werte. Offen: der Fehlerweg `ansage_fehler` im Browser (nur im Unit-Test) und der Tab mit CME nach dem Auslagern des Editors (braucht Max' CME, bisher nur gelesen und mit `node --check` geprüft).
- **Mit CME an Max' Anlage:** nicht getestet. Nach dem Zusammenführen am Tab mit CME ein Menü öffnen und speichern, dann ein Anruf auf ein Menü.
- **Tasten über die echte Leitung (Deutsche Giganetz):** ungeprüft. Ob der Provider DTMF als RFC 4733 schickt, ist offen. Sonst braucht die Leitung eine andere DTMF-Einstellung in `pjsip`.
- **Echte Sprachausgabe (Piper):** auf der Testanlage nicht gelaufen, dort ersetzt `MENUE_SPRACHE_ERSATZ=1` sie durch 1 s Stille. Die erste Nutzung einer Stimme lädt sie aus dem Internet (60 bis 110 MB).
- **Piepton nach gescheiterter Sprachausgabe:** nur im Unit-Test (`tests/test_anlage_asterisk.py`), nicht als Ablauf.

## Sicherheit
Ein Anrufer von draußen kommt über ein Menü nie nach draußen. Bewiesen durch Wählplan-Tests und Ablauf M6:
- Menüaktionen springen nur auf ausdrücklich erzeugte Zeilen der Nummer in `[von-geraet]`, nie auf ein Muster (`_+X.`, `_0X.`, `_11X` …). Fehlt ein Ziel, wird es nicht erzeugt, die Taste legt auf.
- `110`, `*98`, `0049…` und unbekannte Nummern ergeben „ungültige Eingabe“.
- Namen, Tasten und Nummern werden vor dem Schreiben des Wählplans geprüft (Zeilenumbruch im Namen, Taste `_X.`, leere Nummer).
- Ziele von Untermenüs werden auf ASCII-Ziffern ohne führende Null gebracht (Korrektur in Aufgabe 4: `01` oder Unicode-Ziffern zeigten ins Leere und umgingen den Löschschutz).
- Löschen oder Ausschalten eines Ziels (Anschluss, Gruppe, Postfach, Untermenü) wird mit „Wird noch benutzt: Menü …“ abgelehnt.

## Was dabei auffiel
- **Neues Menü ging nicht:** Die Oberfläche schickte POST an `/api/anlage/menue/neu`, der Server kennt nur PUT (405). Behoben, die Oberfläche nimmt PUT.
- **Untermenü-Ziel nicht normalisiert:** siehe oben.
- **Testanlage:** Die Module lädt Asterisk einzeln, für `SendDTMF` im simulierten Amt musste `app_senddtmf.so` in `tests/anlage/amt/start.sh` dazu.
- **Abschlussprüfung (15.12.), behoben:**
  - Nach gescheiterter Sprachausgabe stand der neue Text schon in der Datenbank, die WAV gehörte noch zum alten. Die Oberfläche zeigte „Anhören“ wie aktuell, erneutes Speichern tat nichts, Anrufer hörten die alte Ansage zu den neuen Tasten. Jetzt merkt sich das Menü in `inhalt.erzeugt`, aus welchem Text die WAV entstand (gesetzt mit dem Ablegen der Datei, unter der Sperre). Weicht er ab, wird beim Speichern neu vorgelesen, und GET und die Antwort des Speicherns melden `ansage_veraltet`; Karte und Editor zeigen „Ansage veraltet – erneut erzeugen“.
  - Zwei überlappende Speichern: Hat ein anderes den Text inzwischen geändert, verfällt das ältere Ergebnis, statt die neuere WAV zu überschreiben.
  - Die Ansage heißt `sounds/menue-<id>.wav`: Mit CME liegen im selben Ordner `ivr-<id>.wav` (vmapps). Die Tabelle `menue` vergibt IDs mit `AUTOINCREMENT` nie wieder, eine alte Datei passt so nie zu einem neuen Menü.
  - Taste → Voicemail setzt `DIALSTATUS` zurück: Ein Anrufer, der nach einem angenommenen Gespräch ins Menü zurückkam, trug noch `ANSWER`, und `[aufsprechen]` legte auf.
  - `/api/anlage/sprache/probe` meldet Fehler von Piper und ffmpeg als 400 mit Text statt 500; Wartezeit oder Wiederholungen als Liste/Objekt ergeben 400 statt 500.
  - Editor ohne CME: Überschrift „Neues Ansagemenü“, Platzhalter der Nummer 200; M6 prüft `<= 1` Gespräche am Amt (0, wenn es gerade auflegt) und legt vorher das Gespräch aus M5 auf, das noch ins Postfach sprach (sonst einmal „zweiter Kanal am Amt“ bei `110`). Danach `tests/run.sh` 26/26 ok, `tests/anlage/los.sh M1 … M7` 7/7 ok.
- **M6 ohne Taste 1:** Mit Taste 1 → 21 gälte `110` sofort als Taste 1 (Anruf an 21). Es käme auch dann nichts nach draußen, aber die Prüfung „kein Anruf am Amt“ wäre nicht mehr aussagekräftig.

## Bekannte Grenzen
- **`repeat` als „keine Eingabe“ oder „falsche Eingabe“ läuft endlos** (von der CME geerbt). Ein Anrufer, der nichts tippt, kann so einen Leitungsplatz belegen, bis er auflegt.
- **Die erste Nutzung einer Stimme** lädt sie aus dem Internet (60 bis 110 MB) und hält dabei einen Thread von waitress minutenlang fest (Speichern, „erneut erzeugen“ und Probehören warten darauf), wie mit CME.
- **`anlage_asterisk.py`** hat rund 790 Zeilen. Die Menüteile ließen sich in ein eigenes Modul auslagern.
- **Tests:** Die Eingabe `0049…1234567` enthält die Tasten 2 und 3 (zeitabhängig), M2 und M5 warten nicht auf das Ende der Amt-Ansage.
- **Kein Hochladen** einer Ansage ohne CME, nur Text. Mit CME bleibt das Hochladen.
- **Ohne Zeitpläne, Warteschlange, Konferenz und Spracherkennung** (eigener Schritt, siehe Entwurf).
- **Zurück auf eine ältere Fassung** geht bei einer Anlage ohne CME nur mit der Sicherung der Datenbank: Das Schema steht jetzt auf Stand 5, ältere Images lehnen es ab. Anlagen mit CME sind nicht betroffen (Stand 1 genügt).
