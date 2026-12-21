# Entwurf: Spracherkennung im Ansagemenü

Stand 15.12.2026, mit Max besprochen. Baut auf dem Ansagemenü ohne CME auf (`menue.py`, `static/menue.js`,
Entwurf `2026-12-15-ansagemenue-ohne-cme-design.md`, in `main` seit df4aa29).

## Worum es geht

Ein Anrufer im Ansagemenü soll statt einer Taste auch sprechen können:
- die **Stichworte eines Menüpunkts** („Verkauf“, „Bestellung“) oder
- den **Namen eines Anschlusses oder einer Gruppe** („Max“, „Küche“). Das ist eine Durchwahl per Name. Die Namen
  stehen schon in der Anlage, niemand pflegt dafür etwas.

Tasten gehen immer weiter, auch wenn die Erkennung aus ist oder ausfällt. Weil beide Betriebsarten denselben Kern
nutzen, bekommt das Menü mit CME die Erkennung ebenfalls.

Warum: Ein Sprachmenü fühlt sich für Anrufer natürlicher an, und die Durchwahl per Name erspart das Auswendiglernen
von Nummern.

## Ziele

- Der Anrufer kann **schon während der Ansage** sprechen. Erkennt die Anlage etwas, bricht die Ansage ab, so wie heute
  bei einer Taste (Max: „mach Weg 2“).
- Wird etwas sicher erkannt, sagt die Anlage kurz „Ich verbinde mit <Name>“ und stellt durch. Bei Untermenü,
  Voicemail und den anderen Aktionen führt sie die Aktion ohne Ansage aus.
- Ist die Erkennung unsicher, fragt sie einmal nach: „<Name>, richtig? Sagen Sie Ja oder drücken Sie die 1.“
  „Ja“ oder 1 führt die Aktion aus. Alles andere zählt wie eine falsche Eingabe.
- Versteht sie gar nichts, gilt dasselbe wie bei einer falschen Taste: „ungültig“ und Wiederholung bis zur Höchstzahl.
- Die Erkennung läuft lokal. Keine Stimme verlässt das Haus.

## Nicht-Ziele

- Freie Sprache („Ich hätte gern jemanden vom Verkauf“) über das hinaus, was die Wortliste trägt. Erkannt werden nur
  die Stichworte und Namen des jeweiligen Menüs.
- Andere Sprachen als Deutsch.
- Spracherkennung außerhalb der Ansagemenüs (z. B. in der Voicemail-Abfrage).
- Namen von Personen, die nicht als Anschluss oder Gruppe in der Anlage stehen.

## Anti-Ziele (wäre ein Fehlschlag, auch wenn es technisch läuft)

- Ein gesprochenes Wort führt irgendwohin, wo die Taste nicht hinkäme. Sprache ist nur ein anderer Weg zu denselben
  Aktionen. Namen erreichen genau die Anschlüsse und Gruppen, die die Durchwahl erreichen würde, nie draußen, nie
  `*98`, nie 110/112.
- Fällt der Vosk-Dienst aus, gehen auch die Tasten nicht mehr oder der Anrufer hängt in Stille.
- Mit CME ändert sich der Wählplan von Menüs ohne Spracherkennung (heute Zeichen für Zeichen gleich, Fixture
  `tests/daten/ivr-cme-vorher.conf`).
- Die Erkennung nimmt Asterisk die CPU weg, sodass Ansagen stocken (vgl. whisper, CPU-Vorrang in CLAUDE.md).

## Wie es sich bedient

Im Menü-Editor (beide Tabs, gemeinsames `static/menue.js`):

```
Spracherkennung  [x] an
                 [x] Namen erkennen (alle Anschlüsse und Gruppen, die auch per Durchwahl erreichbar sind)

Taste 1  [Durchstellen zu ▾] [21 – Max ▾]   Stichworte: [Max, Chef        ]
Taste 2  [Untermenü ▾]       [Verkauf ▾]       Stichworte: [Verkauf, Bestellung ]
...
```

- Stichworte: kommagetrennt, je Menüpunkt (Taste). Leer = dieser Punkt nur per Taste.
- „Namen erkennen“ setzt voraus, dass die Erkennung an ist. Es braucht nicht „Durchwahl“ (Tasten), die Liste der
  erreichbaren Ziele ist aber dieselbe.
- Das Prüfen weist Stichworte zurück, die zwei verschiedene Ziele hätten (gleiches Stichwort an zwei Tasten oder
  Stichwort = Name eines anderen Anschlusses), mit einem klaren Text.
- Die Ansage selbst schreibt Max wie bisher. Er sollte die Sprachmöglichkeit darin erwähnen („Sagen Sie den Namen
  oder drücken Sie …“). Die Anlage fügt nichts automatisch hinzu.
- Ist der Vosk-Dienst nicht erreichbar, zeigt der Editor einen Hinweis (wie heute bei der Sprachausgabe).

## Bauweg (von Max gewählt: Weg 2, mit Rückfall auf Weg 1)

**Weg 2, Mithören während der Ansage:** Asterisk 20.6 aus Ubuntu bringt `res_speech_aeap` und `app_speech_utils`
mit (im Image `anlagetest-asterisk` geprüft). Menüs mit Spracherkennung spielen ihre Ansage mit `SpeechBackground`
statt `Background`/`WaitExten`. Asterisk schickt den Ton dabei über AEAP (WebSocket) an einen eigenen kleinen
Dienst mit Vosk. Tasten kommen auf demselben Weg als Ergebnis zurück (`SPEECH_TEXT`, Grammatik `dtmf`).

**Erster Schritt des Plans ist ein Probelauf** auf der Testanlage: Kommt über AEAP Ton beim Dienst an, kommt ein
erkanntes Wort als Ergebnis in den Wählplan zurück, bricht die Ansage dabei ab, und gehen Tasten (auch mehrstellige
Durchwahl) weiter? Klappt das nicht verlässlich, wird **Weg 1** gebaut: nach der Ansage mit `Record` bis zu 4 s
aufnehmen (endet bei Stille oder Taste), dann per `CURL` erkennen lassen. Oberfläche, Datenmodell und Prüfung bleiben
bei beiden Wegen gleich, nur der Wählplan und der Weg zum Dienst unterscheiden sich.

Verworfen: `AudioSocket` (Asterisk kann dabei nicht gleichzeitig die Ansage spielen); Whisper (absichtlich gedrosselt,
zu langsam); Cloud-Dienste (Stimmen gingen nach draußen); ein selbst gebautes Asterisk-Modul für Vosk (müsste gegen
das Ubuntu-Asterisk gebaut werden).

## Entscheidungen

- **Eigener Container** für die Erkennung (Name dem Builder überlassen), mit Vosk und dem kleinen deutschen Modell
  (etwa 50 MB) im Image, beim Bau geladen und per SHA-256 geprüft wie die Ansagen in `asterisk/Dockerfile`. Läuft in
  beiden Stacks (mit CME neben dem Voicemail-Asterisk, ohne CME in `docker-compose.anlage.yml`) und in der Testanlage.
  Niedriger CPU-Vorrang wie whisper, Asterisk behält Vorrang.
- **Wortliste je Menü:** Der Dienst erkennt nur die Stichworte und Namen des Menüs (Vosk mit Grammatik), dazu „ja“
  und „nein“ für die Nachfrage. Woher der Dienst die Liste bekommt (Parameter beim Aufruf, Datei von telrise), klärt
  der Probelauf.
- **Namen** kommen aus den Anschlüssen und Gruppen: ohne CME aus `waehlplan.Daten` (`anschluesse`, `gruppen`), mit CME
  aus `ctx["numbers"]()` (`name` der DNs). Zahlen, Abkürzungen und Sonderzeichen in Namen werden für die Wortliste
  vereinfacht (Regel dem Builder überlassen). Namen, die sich nicht sinnvoll sprechen lassen, fallen still heraus.
- **Sicher/unsicher:** anhand der Bewertung, die Vosk liefert. Die Schwelle legt der Builder fest und macht sie im
  Code an einer Stelle änderbar, nicht in der Oberfläche.
- **„Ich verbinde mit <Name>“ und die Nachfrage** erzeugt die Sprachausgabe (Piper, `menue.Sprache`) beim Speichern
  des Menüs mit, je erreichbarem Ziel. Fehlt eine dieser Ansagen, verbindet die Anlage ohne Ansage bzw. fragt nicht
  nach, sondern verhält sich wie bei unsicher → falsche Eingabe. Scheitert die Sprachausgabe, gilt dasselbe wie heute
  (`ansage_veraltet`).
- **Ausfall:** Ist der Dienst beim Anruf nicht erreichbar (`SpeechCreate` scheitert), spielt das Menü wie ohne
  Spracherkennung (`Background`/`WaitExten`). Der Anrufer merkt nur, dass Sprechen nicht wirkt.
- **Daten:** Stichworte und Schalter liegen im JSON `inhalt` des Menüs (ohne CME Tabelle `menue`, mit CME
  `d["ivrs"]`). Keine neue DB-Version nötig, wenn das JSON es trägt; alte Menüs ohne die Felder gelten als „aus“.
- **Wählplan:** Menüs ohne Spracherkennung erzeugen genau die heutigen Zeilen (beide Betriebsarten). Ein erkanntes
  Stichwort springt auf dieselbe Zeile wie seine Taste, ein erkannter Name auf dieselbe Zeile wie die Durchwahl dieser
  Nummer. Damit gelten die Sicherheitsregeln aus dem Ansagemenü unverändert (nur ausdrücklich erzeugte Zeilen).

## Nach der Builder-Prüfung festgelegt (meine Entscheidungen, Max kann widersprechen)

- **Ein Image für beide Stacks:** Beide Betriebsarten bauen Asterisk aus `asterisk/Dockerfile` und laden Module
  einzeln (`autoload=no` in `asterisk/etc/modules.conf` und `asterisk/etc-anlage/modules.conf`). Beide Listen bekommen
  die Module für AEAP und Sprache (mindestens `res_aeap`, `res_http_websocket`, `res_speech`, `res_speech_aeap`,
  `app_speech_utils`; genaue Liste klärt der Probelauf). `los.sh` sucht schon nach fehlenden Funktionen im Protokoll.
- **Mit CME beantwortet Asterisk den Menü-Anruf**, nicht die CME: `vmapps.py` schreibt `extensions_cme.conf` mit
  `Background(ivr-<id>)`. Die Erkennung passt also in beiden Betriebsarten an dieselbe Stelle.
- **Plan:** Weg 2 ausgeplant, Probelauf als erste Aufgabe. „Verlässlich“ heißt: Auf der Testanlage kommen 10 von 10
  eingespielten Wörtern richtig an, die Ansage bricht beim Sprechen ab, Tasten und eine zweistellige Durchwahl
  funktionieren. Scheitert das, schreibt der Controller den Plan für Weg 1 um, bevor weitergebaut wird.
- **Wählplan bei Erkennung an:** `SpeechBackground` ersetzt nur in solchen Menüs `Background`/`WaitExten`. Danach
  springt der Wählplan je nach Ergebnis auf die vorhandenen Zeilen des Kontexts: Tasten und Durchwahl auf ihre Ziffern,
  ein Stichwort auf die Zeile seiner Taste, ein Name auf die Zeile seiner Durchwahlnummer. Die Zeilen für Tasten,
  Durchwahl, `t` und `i` bleiben, wie sie sind. Ob `SpeechBackground` mehrstellige Tasten sammelt, prüft der
  Probelauf; sonst wartet der Wählplan nach der ersten Ziffer mit `WaitExten` auf weitere.
- **Ein Generator:** Die Kontexte mit Erkennung erzeugt `menue.kontexte` für beide Betriebsarten. Ohne Erkennung
  bleibt die Ausgabe unverändert.
- **Tonqualität:** Asterisk schickt dem Dienst `slin16`, wenn der Anruf G.722 hat, sonst `slin` (8 kHz). Der Dienst
  rechnet auf die Rate des Modells um. Modell: das kleine deutsche Vosk-Modell (16 kHz).
- **Schwelle:** zurückhaltender Startwert. Der Dienst schreibt je Erkennung Wort und Bewertung ins Protokoll (keine
  Aufnahme), damit die Schwelle später an echten Anrufen nachgestellt werden kann.

## Testen

- Unit-Tests: Prüfung der Stichworte (doppelt, Konflikt mit Namen, leere), Wortliste je Menü, Wählplan mit und ohne
  Erkennung (ohne: unverändert gegen die Fixtures).
- Testanlage (`tests/anlage/los.sh`, neue Abläufe nach M7): Das simulierte Amt spielt gesprochene Wörter ein, so wie
  heute die Tasten. Mindestens: Stichwort → richtige Taste; Name → richtiger Anschluss; Sprechen während der Ansage
  bricht sie ab; unbekanntes Wort → ungültig; Nachfrage mit „ja“; Taste geht weiter; Dienst gestoppt → Menü läuft mit
  Tasten; ein Name nach draußen oder `*98` gesprochen führt nirgendwohin.
- Die Testanlage hat beim Lauf kein Internet: Modell im Image, gesprochene Testwörter als WAV im Repo oder beim Bau
  erzeugt (dem Builder überlassen; in der Testanlage ersetzt `MENUE_SPRACHE_ERSATZ=1` Piper durch Stille, das taugt
  nicht als Sprechprobe).
- Echt: einmal von draußen über die Deutsche Giganetz (Ton nach G.711/G.722-Umweg) und einmal mit CME, beides mit
  Max.

## Risiken

- AEAP ist wenig verbreitet, das Verhalten von `SpeechBackground` mit Tasten und Abbruch ist nur aus der Doku bekannt.
  Abhilfe: Probelauf zuerst, Rückfall Weg 1.
- Erkennungsqualität über Telefonton (8 kHz) mit dem kleinen Modell. Abhilfe: Wortliste je Menü; reicht es nicht,
  größeres Modell (dann mehr Speicher und CPU) als spätere Entscheidung mit Max.
- Ähnlich klingende Namen. Abhilfe: Nachfrage bei Unsicherheit; die Prüfung warnt nur bei gleichen Wörtern, nicht
  bei ähnlichen.

## Dem Builder überlassen

Name und Aufbau des Dienstes, Schnittstelle AEAP im Detail, Schwelle für „sicher“, Vereinfachung der Namen für die
Wortliste, Ablage der „Ich verbinde mit …“-Ansagen, Nummerierung der Abläufe, Feldnamen im JSON.
