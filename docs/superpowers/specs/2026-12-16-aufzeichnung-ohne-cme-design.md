# Aufzeichnung ohne CME – Entwurf

Stand 16.12.2026. Teilprojekt 3, Teil A, letzter Schritt nach Voicemail, Ansagemenü, Spracherkennung und Konferenzen.
Gilt für `ANLAGE=asterisk`. Mit CME ändert sich nichts.

Max hat am 16.12. gesagt: „Baue bitte komplett alles“. Fragen gab es deshalb keine, alle Entscheidungen hier sind
meine. Jede steht mit Begründung im Abschnitt „Entscheidungen“.

## Wozu

Mit CME zeichnet der Router externe Gespräche per SIPREC auf und schickt sie an `telrise-recorder`. Daraus entstehen
eine Stereo-MP3 (links intern, rechts extern), Metadaten, optional eine Abschrift und eine Mail. Außerdem gibt es eine
Ansage vor eingehenden Gesprächen, „Aufnahme ein/aus“ im Gespräch (Tab, Apps, Telefondienst), die Modi „immer“ und
„nur auf Wunsch“ und die Listen in Tab, Benutzerseite und Apps.

Ohne CME gibt es keinen Router, der SIPREC schickt. Die Anlage soll trotzdem dasselbe können, mit derselben
Oberfläche und denselben Dateien.

## Ziele

- Gespräche über ausgewählte Leitungen werden aufgezeichnet, eingehend und abgehend. Eine Leitung ist das Gegenstück
  zum Dial-Peer zum Provider.
- Das Ergebnis ist dasselbe wie mit CME: `<id>.mp3` in Stereo (links intern, rechts extern) und `<id>.json` mit
  denselben Feldern. Abschrift, Mail und Aufbewahrung laufen wie bisher im Recorder.
- Die Ansage vor eingehenden Gesprächen läuft als Early Media, wie mit CME. Sie kommt nur auf Leitungen, die
  aufgezeichnet werden.
- Aufnahme ein/aus im Gespräch über `/api/recording/active/<id>` und die Apps (`RECORDING["set"]`). Der Modus „nur
  auf Wunsch“ beginnt ohne Aufnahme.
- Konferenzräume bekommen einen Schalter „Aufzeichnen“, mit Ansage beim Betreten. Das hat der Entwurf der Konferenzen
  auf diesen Schritt verschoben.
- Tab „Aufzeichnung“ auch ohne CME: dieselbe Seite (`static/recording.js`). Statt der Dial-Peers wählt man dort die
  Leitungen aus.

## Nicht-Ziele

- Interne Gespräche (Anschluss zu Anschluss): Auch mit CME wird nur nach draußen aufgezeichnet.
- Notrufe (110/112, Kontext `notruf`) werden nie aufgezeichnet.
- Hochgeladene Ansage: wie beim Ansagemenü ohne CME nur Text mit Sprachausgabe.
- SIPREC in Asterisk und Telefondienst `/ipphone/rec`: Der Dienst hängt an den Pools der CME.

## Entscheidungen

1. **Asterisk zeichnet selbst auf (MixMonitor), der Recorder wertet aus.**
   - Alternativen waren ein SIPREC-Nachbau in Asterisk (gibt es nicht) und eine Auswertung in telrise (dann gäbe es
     ffmpeg, Whisper und Mail doppelt).
   - Der Recorder bekommt einen zweiten Eingang: fertige Dateien statt RTP. Danach läuft derselbe Weg zu MP3, Abschrift,
     Mail und Aufbewahrung.
2. **MixMonitor sitzt am Kanal der Leitung, nicht am Gerät.**
   - Der Kanal des Geräts wechselt beim Übernehmen (`*8`, Replaces). Der Kanal der Leitung bleibt das ganze Gespräch
     über bestehen.
   - Abgehend wird im Kontext `amt-kanal` aufgezeichnet, eingehend in `herein`.
   - Was von der Leitung kommt, ist die externe Seite, was zu ihr geht, die interne.
   - Option `b`: Aufgezeichnet wird nur, solange verbunden ist. Klingeln, Menü und Wartemusik vor dem Annehmen fallen
     damit weg.
3. **Stereo mit MixMonitor-Option `D`** (zwei Kanäle verschachtelt, zeitgleich), Format `sln16`.
   - Geht `D` in Asterisk 20 nicht, werden es zwei Dateien mit `r()` und `t()`, und der Recorder gleicht die Längen an.
   - Das entscheidet die Umsetzung auf der Testanlage und schreibt es in den Bericht.
   - Umsetzung abweichend: `D` gibt es in Asterisk 20.6 nicht (MixMonitor übergeht die Option still und schreibt mono).
     Umgesetzt ist der Ausweichweg `r()`/`t()`; wo oben `bD` steht, gilt `b` mit `r()` und `t()`. Siehe Bericht.
4. **Dateien liegen im Volume `aufnahmen`.**
   - Asterisk schreibt nach `/var/spool/asterisk/aufnahme`, der Recorder liest es als `/eingang`.
   - Die ID hat dasselbe Format wie mit CME (`JJJJMMTT-HHMMSS-xxxxxx`, `RE_ID`). So bleiben Tab, Apps und
     Benutzerseite unverändert.
   - Nach dem Auflegen ruft MixMonitor einen Befehl auf (dritter Parameter). Der legt `<id>.fertig` an.
   - Der Recorder wertet nur IDs mit `.fertig` aus und räumt danach den Eingang auf.
5. **telrise führt Buch über laufende Aufnahmen** (neues Modul `aufnahme.py`, nur im Betrieb ohne CME).
   - Der Wählplan meldet jeden Beginn per `UserEvent(AufnahmeBeginn, …)` mit ID, Kanal, Richtung, Leitung, interner
     und externer Nummer.
   - telrise hört über AMI mit (wie `halten.py`) und kennt so die laufenden Gespräche für Tab und Apps.
   - Bei eingehenden Gesprächen trägt telrise nach, welcher Anschluss abgenommen hat (Bridge über AMI). Die
     Benutzerseite findet die Aufnahme dann unter der Nummer des Anschlusses. Ohne diese Angabe gilt die gerufene
     Rufnummer.
   - Nach dem Gespräch schreibt telrise `<id>.info.json` in den Eingang: Richtung, Nummern, Namen, Leitung und die
     Ein/Aus-Ereignisse. Fehlt die Datei, nimmt der Recorder die Angaben aus `.fertig`, die der Wählplan schreibt.
6. **Ein/Aus im Gespräch über AMI.**
   - „Aus“ ist `MixMonitorMute` in beide Richtungen. Die Zeit läuft weiter, es entsteht Stille, wie die Pausen mit
     CME.
   - Im Modus „nur auf Wunsch“ startet der Wählplan keine Aufnahme. Erst das erste „Ein“ startet sie über die
     AMI-Aktion `MixMonitor`, mit denselben Optionen und demselben Befehl am Ende. Ohne Einschalten gibt es keine
     Datei, und das Gespräch ist als „nicht eingeschaltet“ erledigt.
   - Ist telrise nicht erreichbar, entsteht im Modus „nur auf Wunsch“ also keine Aufnahme. Das ist der sichere Fehler.
7. **Welche Leitungen, steht im Wählplan.**
   - telrise erzeugt den Kontext `[aufnahme]` mit einer Zeile je aufgezeichneter Leitung sowie dem Modus und der
     Ansage.
   - Der feste Teil in `extensions.conf` prüft das mit `DIALPLAN_EXISTS`. Ist die Aufzeichnung aus oder die Leitung
     nicht ausgewählt, geschieht nichts.
   - Ändern lädt nur den Wählplan neu. Laufende Gespräche behalten ihren Stand.
8. **Einstellungen im selben Dokument wie mit CME.**
   - Dokument `telrise-recording` mit allen bisherigen Feldern, neu kommt `leitungen` (Liste der IDs) dazu.
   - Die Kopie `telrise-recording.json` für den Recorder bleibt, wie heute.
   - `internal` sind die Nummern der Anschlüsse und Gruppen, `own` die eigenen Rufnummern aus dem Tab Anlage.
9. **Gleiche Oberfläche.**
   - `recording.py` bekommt ein schmales Gegenstück für die Anlage. Nur ein Treiber stellt Status, laufende
     Gespräche, Ein/Aus und die Ansage, der Rest bleibt gemeinsam: Einstellungen prüfen, Liste, Dateien, Benutzerseite,
     `RECORDING` für die Apps.
   - Im Betrieb mit CME bleibt alles Zeichen für Zeichen gleich. Tests sichern das ab.
   - Im Tab steht statt „Dial-Peers“ die Karte „Leitungen“ mit Häkchen. Die Router-Knöpfe fehlen ohne CME.
   - Der Tab „recording“ kommt zu `TABS` der Anlage.
10. **Ansage.**
    - Text wie heute, gesprochen mit derselben Sprachausgabe wie die Ansagemenüs (`menue.py`). Die Datei heißt
      `sounds/rec-notice.wav` im Volume `config`.
    - Eingehend spielt `herein` sie vor dem Weiterverbinden mit `Progress()` und `Playback(…,noanswer)`, wie
      `[telrise-recnotice-run]`.
    - Im Konferenzraum hört jeder Teilnehmer sie vor dem Betreten.
11. **Konferenzen.**
    - Raumfeld `aufzeichnen` (Tabelle `konferenz`, Spalte im JSON `inhalt` bzw. eigene Spalte, wie der Plan festlegt).
    - Aufgezeichnet wird per MixMonitor am Kanal jedes Teilnehmers? Nein, das gäbe eine Datei je Teilnehmer.
      Stattdessen dient das Bridge-Profil mit `record_conference=yes`, `record_file` im Eingang und `record_command`
      für `.fertig`.
    - Mono, im JSON `direction` = `conf`, `internal` = Nummer des Raums, `channels` = `["Konferenz"]`.
    - Nur mit Modus „immer“. Im Modus „nur auf Wunsch“ wird ein Raum nicht aufgezeichnet, und der Tab sagt das.
12. **Stack.**
    - Neuer Dienst `anlage-recorder` aus dem bestehenden Image `telrise-recorder` (die Workflows bleiben unberührt), mit
      `cpu_shares` 4096 wie im CME-Stack.
    - Ohne SIP-Port: Der SIPREC-Teil startet nur, wenn `HOST_IP` und `CME_IP` gesetzt sind.
    - Neu ist `EINGANG=/eingang`. `WHISPER_URL` ist optional, leer heißt ohne Abschrift.
    - Volumes: `aufnahmen` für Asterisk und Recorder, `recordings` für Recorder und telrise (`VM_REC_DIR`).
13. **Rechtliches.**
    - Die Aufzeichnung ist ohne CME standardmäßig aus (`enabled` false, keine Leitung ausgewählt).
    - Beim Einschalten zeigt der Tab den Hinweis auf § 201 StGB und die Ansage. Diesen Hinweis hat die CME-Seite schon.

## Ablauf (abgehend, Modus „immer“)

1. Ein Gerät wählt nach draußen. `raus` wählt die Leitung, der Pre-Dial-Handler `amt-kanal` läuft am Kanal der
   Leitung.
2. `amt-kanal` ruft `Gosub(aufnahme,s,1(out))` auf. Ist die Leitung ausgewählt, setzt das `AUFNAHME_ID`, startet
   `MixMonitor(<eingang>/<id>.sln16,bD,<befehl>)` und meldet `UserEvent(AufnahmeBeginn,…)`.
3. Gespräch. Ein/Aus führt telrise per AMI aus und merkt sich die Zeitpunkte.
4. Nach dem Auflegen legt der Befehl `<id>.fertig` an. Dann schreibt telrise `<id>.info.json`; die Reihenfolge ist
   gleich, der Recorder wartet bis zu 5 s auf die Info.
5. Der Recorder macht daraus `recordings/<id>.mp3` und `.json`, Abschrift und Mail wie bisher, und löscht den Eingang.

## Fehlerfälle

- **Recorder aus:** Die Dateien bleiben im Eingang und werden beim nächsten Start ausgewertet. Der Tab zeigt
  „Recorder nicht erreichbar“, wie heute.
- **telrise aus:**
  - Modus „immer“: Die Aufnahme entsteht trotzdem, mit den Angaben aus `.fertig`.
  - Modus „nur auf Wunsch“: keine Aufnahme.
- **Eingang voll oder nicht schreibbar:** MixMonitor meldet einen Fehler im Protokoll, das Gespräch läuft weiter.
  `los.sh` sucht nach der Meldung.
- **Reste im Eingang:** Älter als 24 h und ohne `.fertig` (Absturz mitten im Gespräch) löscht der Recorder.

## Prüfung

- Unit-Tests:
  - Wählplan `[aufnahme]` und Konferenzprofil.
  - `aufnahme.py` mit einem AMI-Fake.
  - Recorder-Eingang mit einer kleinen `sln16`-Datei mit Ton links und Stille rechts.
  - Im Betrieb mit CME ist der Wählplan Zeichen für Zeichen gleich.
- Testanlage, neue Abläufe R1–R8 gegen das simulierte Amt:
  - R1 abgehend aufgezeichnet: MP3 mit zwei Kanälen, Ton je Seite richtig, JSON mit `direction` out und den Nummern.
  - R2 eingehend mit Ansage: Das Amt hört den Hinweis vor dem Annehmen, die Aufnahme beginnt erst danach.
  - R3 Leitung nicht ausgewählt: keine Aufnahme.
  - R4 Aus und wieder Ein im Gespräch: `partial` true, Stille in der Pause.
  - R5 Modus „nur auf Wunsch“ ohne Einschalten: keine Datei. Mit Einschalten: Aufnahme ab dann.
  - R6 Übernehmen (`*8`) mitten im Gespräch: eine Aufnahme, durchgehend.
  - R7 Konferenzraum mit „Aufzeichnen“: Mono-Datei, `direction` conf.
  - R8 Notruf: keine Aufnahme.
- Oberfläche im Browser:
  - Tab Aufzeichnung ohne CME: Leitungen, Einstellungen, Liste, Ein/Aus.
  - Tab Aufzeichnung mit CME im Demo-Modus: unverändert.

## Offen nach diesem Schritt

- Echte Leitung und Geräte.
- Abschrift mit echtem Whisper auf der Anlage.
- Die Rechtslage je Land: Die Anlage ist für Deutschland gedacht, der Hinweis bleibt auf Deutsch.
