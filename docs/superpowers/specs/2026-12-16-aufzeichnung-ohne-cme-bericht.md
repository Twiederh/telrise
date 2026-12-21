# Bericht: Aufzeichnung ohne CME

Stand 16.12.2026. Zum Plan `docs/superpowers/plans/2026-12-16-aufzeichnung-ohne-cme.md`, Entwurf `docs/superpowers/specs/2026-12-16-aufzeichnung-ohne-cme-design.md`, Teilprojekt 3, Teil A, letzter Schritt.

## Ergebnis
Im Betrieb ohne CME werden Gespräche über ausgewählte Leitungen und Konferenzräume aufgezeichnet. Ergebnis, Oberfläche und App-Schnittstelle sind dieselben wie mit CME: Stereo-MP3 (links intern, rechts extern), JSON mit denselben Feldern, optional Abschrift (whisper) und Mail. Mit `ANLAGE=cme` (Standard) bleibt alles Zeichen für Zeichen gleich (Fixtures `tests/daten/recording-cme-vorher.json`, `recorder-siprec-vorher.json`, `konferenz-cme-vorher.*`, aus dem unveränderten Code aufgenommen).

Auf dem Branch `aufzeichnung-ohne-cme`, nicht in `main`, nicht ausgerollt. Das Ausrollen startet die Anlage neu (neuer Dienst `anlage-recorder`) und geschieht erst nach Max' Ja, außerhalb eines Gesprächs.

## Was gebaut ist
- **Recorder (`recorder/recorder.py`):** zweiter Eingang `/eingang` (Umgebung `EINGANG`) für fertige Dateien aus Asterisk. `.fertig` wird zu `.arbeit` umbenannt (Sperre, keine doppelte Auswertung), nach einem Neustart wird `.arbeit` ohne Ergebnis wieder `.fertig`. Danach derselbe Weg wie SIPREC (`auswerten`: MP3, JSON, Abschrift, Mail). Der SIPREC-Weg ist unverändert.
- **Treiber in `recording.py`:** gemeinsame Teile auf Modulebene, `register_anlage(app, demo, ctx)` für den Betrieb ohne CME. Mit CME unverändert.
- **`aufnahme.py` (telrise):** hört über den AMI-Strom von `halten.py` mit (kein zweiter Login, `ami.py` meldet sich mit `Events="call,user"` an), kennt so laufende Aufnahmen, schaltet sie ein und aus (`MixMonitorMute`, im Modus `demand` das erste Einschalten per AMI `MixMonitor`), führt die Ereignisliste (`partial`) und schreibt `<id>.info.json`. Ansage ohne CME nur als Text (Sprachausgabe), `sounds/rec-notice.wav`.
- **Wählplan:** Kontext `[aufnahme]` (von `waehlplan.py`, je gewählter Leitung ein `Return(<modus>)`), `[aufzeichnen]` in `extensions.conf` (ID, Ansage, `MixMonitor`, `UserEvent(AufnahmeBeginn)`), Aufruf in `amt-kanal` (abgehend) und `herein` (eingehend). `asterisk/aufnahme-fertig` legt nach dem Auflegen `<id>.fertig` an.
- **Konferenzräume:** Häkchen „Aufzeichnen“ am Raum; das ConfBridge-Profil zeichnet mit `record_command` auf (`konferenz.py`, `profile(..., aufnahme=)`).
- **Stack:** Dienst `anlage-recorder` (Image `telrise-recorder`, `cpu_shares: 4096`) nur in `docker-compose.anlage.yml` und der Testanlage; Volume `aufnahmen` (Asterisk `/var/spool/asterisk/aufnahme`, telrise `/data/aufnahme`, Recorder `/eingang`), `recordings` gemeinsam mit telrise. Der CME-Stack ist unverändert.
- **Oberfläche:** Tab „Aufzeichnung“ im Tab Anlage (`static/recording.js` mit `R.anlage`: Karte „Leitungen“ mit Häkchen, keine Router-Karte, keine Vorwahl, Ansage nur per Text, Hinweis § 201 StGB, Hinweis zur Abschrift ohne whisper), Häkchen im Raumformular (`static/anlage.js`).
- **Regeln:** Standard aus (`enabled` false, `leitungen` leer). Notrufe (Kontext `notruf`) und interne Gespräche werden nie aufgezeichnet. Modus `demand`: der Wählplan startet nichts, nur telrise über AMI; ist telrise aus, entsteht keine Aufnahme. Einstellungen im DB-Dokument `telrise-recording` (neu `leitungen`), Kopie `telrise-recording.json` für den Recorder.

## Abweichungen vom Entwurf
- **MixMonitor-Option `D` gibt es in Asterisk 20.6 nicht.** `core show application MixMonitor` listet sie nicht, MixMonitor übergeht sie still und schreibt mono (erster Lauf R1: „Dauer 3.0 s statt etwa 6 s“). Umgesetzt ist der im Entwurf vorgesehene Ausweichweg: `MixMonitor(,br(<eingang>/<id>-r.sln16)t(<eingang>/<id>-t.sln16),<befehl>)`. `-r` = von der Leitung = extern, `-t` = intern. Der Recorder legt links intern, rechts extern; fehlt eine Seite, füllt er Stille auf. Im Test mit Tönen geprüft (links 1000 Hz, rechts 400 Hz, Übersprechen unter −59 dB). Entwurf und Plan nennen noch `bD`; im Entwurf steht eine Notiz.
- **ID in Ortszeit:** `STRFTIME(${EPOCH},,…)` rechnet in UTC (Asterisk beachtet `TZ` nicht), die IDs lagen eine Stunde neben denen der Konferenzen und mit CME; die Liste sortiert nach ID. Jetzt `STRFTIME(${EPOCH},${ENV(TZ)},…)` mit Modul `func_env`. R1 und R7 prüfen das.
- **Ansage:** spielt bei jeder aufgezeichneten Leitung, auch im Modus `demand`, und vor `MixMonitor` (sie ist nicht Teil der Aufnahme). Konferenzräume werden nur im Modus „immer“ aufgezeichnet.
- **ConfBridge:** `${MIXMONITOR_FILENAME}` im `record_command` wird ersetzt, die Datei heißt `konf-<raum>-<epoch>.wav`; `aufnahme-fertig` benennt sie in die Aufnahme-ID um. Die Suche trennt `konf-4` von `konf-44`.
- **Rechte:** Asterisk (Benutzer `asterisk`, im Image uid 10001), telrise und Recorder laufen alle als uid 10001. Der Entrypoint setzt Besitzer und Eingang `0775` bei jedem Start (ein neues Volume gehört sonst `root`), `aufnahme-fertig` legt Dateien mit `0664` an. Keine setgid-Gruppe, kein `0777`.
- **Test-Container:** nutzt das Recorder-Image (ffmpeg/ffprobe), damit die Abläufe die Pegel ohne Docker-Zugriff messen.
- **Kein whisper:** Ohne `WHISPER_URL` startet der Recorder trotzdem (nur Eingang). Ist die Abschrift an, bleibt die Aufnahme erhalten, es entsteht keine Abschrift (Protokoll „Abschrift fehlgeschlagen“). Ohne whisper die Abschrift im Tab ausschalten.

## Geprüft
| Prüfung | Ergebnis |
|---|---|
| Python-Tests `tests/run.sh` | alle ok (33 Dateien) |
| Testanlage `tests/anlage/los.sh` | voller Lauf: 93 Abläufe grün, rc=0 (85 vorher plus R1 bis R8); nach den Korrekturen 94 Abläufe grün, rc=0 (mit R9) |
| CME-Ausgabe vorher/nachher | identisch (Fixtures) |
| Oberfläche im Browser (Testanlage) | Leitungen-Karte, Speichern, Ansage per Text, Häkchen im Raum, keine Konsolenfehler |

Abläufe R1 bis R8 (gegen simuliertes Amt, Töne gemessen mit ffmpeg):
- R1: abgehend, Stereo (links 1000 Hz, rechts 400 Hz), `direction` out, intern, extern, ID in Ortszeit.
- R2: eingehend mit Ansage; die Ansage geht an die Leitung, 21 klingelt erst danach; Aufnahme nur das Gespräch.
- R3: nicht gewählte Leitung: keine Datei.
- R4: Aus und wieder Ein im Gespräch: `partial`, Ereignisse, Pause in beiden Kanälen still.
- R5: Modus `demand`: ohne Einschalten keine Datei, mit Einschalten Aufnahme ab da.
- R6: `*8` mitten im Gespräch: eine Aufnahme mit durchgehendem Ton.
- R7: Konferenzraum mit „Aufzeichnen“: Mono-MP3, `direction` conf, beide Töne.
- R8: 110 und 112 (nur simuliertes Amt): nichts aufgezeichnet.
- R9: Amt über die aufgezeichnete Leitung in einen Raum ohne „Aufzeichnen“: keine Aufnahme mit dem Ton aus dem Raum, Gespräch zeigt „aus“.

## Korrekturen nach der Abschlussprüfung
- **Konferenzraum über eine aufgezeichnete Leitung** (wichtig): MixMonitor am Kanal der Leitung lief im Raum weiter und zeichnete die ganze Konferenz auf, auch in Räumen ohne „Aufzeichnen“ und im Modus `demand`, ohne Ansage für die anderen. Jetzt meldet `[conf-<id>]` (nur ohne CME und nur bei eingeschalteter Aufzeichnung, `konferenz.kontext(..., vorher=)`) `UserEvent AufnahmeRaum` und ruft `StopMixMonitor()` vor Ansage, PIN und ConfBridge. Entscheidung: auch in Räumen mit „Aufzeichnen“, denn die zeichnet die Brücke vollständig auf; die Leitung ergäbe sonst eine zweite Datei derselben Konferenz unter dem Namen eines Teilnehmers. `aufnahme.py` schreibt `info.json` sofort (der Recorder wartet nur 5 s darauf), das Gespräch bleibt in der Liste mit „aus“, Ein/Aus wird abgelehnt („Im Konferenzraum wird hier nicht aufgezeichnet …“). Kommt der Kanal ohne Wählplan in einen Raum (`ConfbridgeJoin`, etwa Übergabe mit Rückfrage), schickt telrise `StopMixMonitor` über AMI. Mit CME bleibt `[conf-<id>]` gleich (Fixture). Ablauf R9.
- **Ansage an, aber keine Datei:** Speichern im Tab Aufzeichnung mit Aufzeichnung, Ansage und mindestens einer Leitung oder einem Raum mit „Aufzeichnen“ liest den Standardtext vor (Stimme/Tempo der letzten Ansage); scheitert das, 400 und nichts gespeichert. Ebenso beim Speichern eines Raums mit „Aufzeichnen“ im Tab Anlage.
- **Recorder:** `eingang_pcm` liest nichts mehr ganz in den Speicher. `-r`/`-t` werden kopiert und per `truncate` auf die größere Länge gebracht, Stereo in 1-MB-Blöcken getrennt, die Konferenz-WAV wandelt ffmpeg direkt in eine Datei. SIPREC unverändert (Fixture).
- **Probehören** ohne CME über `/api/anlage/sprache/probe` (vorher 404 auf `/api/vmapps/tts/preview`).
- **Kleinigkeiten:** Stimme und Tempo gehen an die Sprachausgabe; ohne CME ist die Abschrift standardmäßig aus; `info.json` nur, wenn MixMonitor lief und der Kanal verbunden war (nicht bei verpassten Anrufen, Voicemail), ohne leere `internal`/`external` (der Recorder nimmt dann `.fertig`), Namen fehlertolerant.

## Nicht geprüft (offen)
- **Echte Leitung und echte Geräte** (Deutsche Giganetz, Tischtelefone, Apps): nur gegen das simulierte Amt und Test-Telefone.
- **Betrieb mit CME nach dem Umbau von `recording.py` und `recorder.py`:** nur über Fixtures, nicht an Max' CME.
- **Minuten je Tag** (und andere `STRFTIME` im Wählplan) rechnen weiter in UTC, nicht in Ortszeit.
- **Echte whisper-Abschrift** im Betrieb ohne CME.
- Dreierkonferenz aus dem Gespräch, eigene Wartemusik, Aufzeichnung von Menü und Voicemail: nicht Teil.

## Bekannte Grenzen und zurückgestellte Kleinigkeiten
- Recorder: bei einem Fehler in der Auswertung sind die Rohdaten weg (wie SIPREC); ein spätes `.fertig` nach der Auswertung bleibt bis zum Aufräumen nach 24 h.
- Nach einem Neustart von telrise kennt es laufende Aufnahmen nicht mehr; der Recorder wertet sie mit den Angaben aus `.fertig` aus, Namen und Ereignisse fehlen dann. Bei einer neuen AMI-Verbindung ist die Buchführung leer.
- `set()` hält die Sperre während der AMI-Aktion; bei Übernahme wird `intern` überschrieben (Entwurf: erster Anschluss).
- Eingehend ist `intern` beim Beginn leer und wird erst beim Verbinden eingetragen. `telrise-recording.json` wird beim Löschen einer Leitung nur in der DB bereinigt.
- `recording.py` (ohne CME): Ansage hochladen fehlt, ein Fehler in `apply` nach dem Speichern ergibt 500; Test „Vorwahl nicht geprüft“ beweist nichts.
- Oberfläche: Test für `/api/anlage` `aufzeichnung.immer` fehlt; der Hinweis im Raumformular ist erst nach Neuladen aktuell.
- Testanlage: Stille-Schwelle −60 dB knapp (gemessen −55 bis −74 dB), `los.sh` baut das Recorder-Image bei jedem Lauf, der Recorder hat kein `depends_on`, ein Traceback („Bad file descriptor“) im Test-Telefon ist harmlos.
