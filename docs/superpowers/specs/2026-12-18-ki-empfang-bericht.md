# KI-Empfang – Bericht

Stand 18.12.2026, Branch `ki-empfang`. Entwurf `2026-12-18-ki-empfang-design.md`, Bauplan
`docs/superpowers/plans/2026-12-18-ki-empfang.md`. Nur Betrieb ohne CME (`ANLAGE=asterisk`).

## Was gebaut ist

- **Entscheidungen im Code** (`ki_regeln.py`): Liste (Nummer → Person, zu Hause/Handy, „auch nachts“), Nacht
  (Werktag/Wochenende, von–bis), Verfügbarkeit (Besetztanzeige `frei` oder `unbekannt` bzw. kein Termin, und
  Home Assistant nicht „anderswo“; Home Assistant nicht erreichbar gilt als zu Hause). Das Modell führt nur das
  Gespräch und ruft Werkzeuge auf.
- **Einstellung** (`ki_einstellung.py`, Tab „KI-Empfang“, `static/ki.js`): Personen (Name, Anschluss,
  Home-Assistant-Entität, Ankündigen), Liste, Nacht, Modell (OpenAI Realtime Standard, Gemini Live), Modell-ID,
  Stimme, Anweisung, Begrüßung, Rückfall-Person, gleichzeitige Gespräche (1–5, Standard 2). Schlüssel des Modells
  und Home-Assistant-Token verschlüsselt (`geheim.Geheim`), die API liefert nur „gesetzt“. `PUT /api/ki` schreibt
  den Wählplan neu, `POST /api/ki/pruefen` prüft Agent und Home Assistant.
- **Rufnummer-Ziel „KI-Empfang“** (`ki` bzw. `ki:<nr>`) und Modul `ki` (`modul.py`; in der Installation Container
  `ki-agent`, Profil `ki`). Modul aus oder kein `ARI_PASS`: der Wählplan geht an Stasis vorbei in den Rückfall
  (Ansage, Postfach der Rückfall-Person).
- **Asterisk** (`extensions.conf` `[ki-empfang]`, `[ki-geraet]`, `[ki-ansage]`, ARI in `http.conf`/`ari.conf`,
  Port 8088 nur im Docker-Netz): Stasis-App `ki-empfang`, telrise (`ari.py`, `ki_empfang.py`) nimmt den Anruf
  an, External Media (μ-law, RTP an `KI_RTP_HOST`), Ton per WebSocket an den Agenten (`ki_bruecke.py`,
  Twilio-Media-Streams-Format plus `telrise.konfig`, `telrise.bereit`, `telrise.werkzeug`, `telrise.ergebnis`).
- **Agent** (`ki_agent.py`, Pipecat 1.19.0, FastAPI/uvicorn, eigener Container aus dem telrise-Image, kein Port
  nach außen): Werkzeuge `verfuegbar`, `zu_hause`, `handy`, `nachricht`; Schlüssel kommt je Anruf von telrise.
- **Durchstellen**: `continue` in `[ki-empfang]` Marke `weiter`, Dial mit Pre-Dial `b(ki-geraet^s^1(<nur>))`, das
  `X-Telrise-Nur: telefone|apps` setzt; Kamailio (`route KI_NUR`, htable `kinur`) lässt dann nur Tischtelefone bzw. nur
  Apps klingeln (App = Contact mit `pn-provider=` oder `telrise-srtp=1`), entfernt die Kopfzeile von Geräten
  (`GERAET_HDR`). Handy mit Ankündigung: `U(ki-ansage)`, Taste 1 verbindet, sonst `BUSY` → Werkzeug-Ergebnis
  `abgelehnt`; nicht angenommen → `nicht_angenommen`. Scheitert das Durchstellen, kehrt der Kanal per
  `Stasis(ki-empfang,zurueck,${DIALSTATUS})` zum Agenten zurück (Anrufer wieder in der Bridge).
- **Verbunden** erkennt telrise an `ChannelVarset BRIDGEPEER` (Gegenüber nicht `UnicastRTP/…`): Dann stoppt der
  Agent, das Gespräch zählt nicht mehr bei „gleichzeitig“.
- Keine Aufnahme: `KEINE_AUFNAHME` vor dem KI-Empfang (keine Ansage, kein MixMonitor, auch nach dem Durchstellen).

## Abweichungen vom Entwurf

- **Ankündigung nur mit Taste 1, nicht „ja“.** `SpeechCreate` in `U(ki-ansage)` baut die AEAP-Verbindung zum
  Dienst `sprache` im Dial-Thread auf. Asterisk 20.6 (`main/tcptls.c`, `handle_tcptls_connection` läuft beim
  Client-Start im aufrufenden Thread) markiert den Thread dabei dauerhaft als Benutzeroberfläche;
  `ast_autoservice_stop` überspringt dann den Anrufer, der im Autoservice bleibt. Folgen: Das Auflegen des
  Anrufers geht verloren (die App spricht weiter), später liegt der freigegebene Kanal noch in der Liste des
  Autoservice: `FRACK! bad magic number … ast_waitfor_nandfds`, Asterisk startet neu. KE4 viermal: mit
  Spracherkennung zweimal Absturz, ohne fünfmal sauber. Text der Ankündigung: „Anruf von … Annehmen mit der
  Taste 1.“
- **Gilt auch für Ansagemenüs:** Dort läuft `SpeechCreate` im Thread des Anrufers vor jedem Autoservice; Start und
  Stopp werden danach beide übersprungen (kein Leck), der Anrufer wird aber während eines späteren Pre-Dial nicht
  bedient. Wer Spracherkennung in einem Gosub mit Autoservice einbaut (`U()`, `b()`, `M()`), bekommt denselben
  Fehler.
- „Verbunden“ an `BRIDGEPEER`, nicht an `ChannelEnteredBridge`: Für einen Kanal außerhalb von Stasis meldet ARI die
  Bridge von Dial nicht.

## Getestet

- `tests/run.sh`: 79/79 Dateien (darunter `test_ki_regeln`, `test_ki_einstellung`, `test_ki_empfang`, `test_ki_bruecke`, `test_ki_agent`, `test_waehlplan`, `test_kamailio_cfg`; mit CME Ausgaben Zeichen für Zeichen gleich).
- Testanlage (`tests/anlage/los.sh`), Abläufe KE1–KE10 mit Agent- und Home-Assistant-Attrappe
  (`tests/anlage/ki/attrappe.py`, .34): KE1 Liste → nur Tischtelefon, kein Agent; KE2 Nacht → Postfach; KE3
  `zu_hause` → nur Tischtelefon, Ton beidseitig, ein normaler Anruf erreicht die App weiter; KE4 Handy mit
  Ankündigung, Taste 1 → verbunden, Ton beidseitig, Auflegen beendet die App; KE5 keine Taste → nach 10 s
  abgelehnt, zurück beim Agenten (Ton), `nachricht` → Postfach; KE6 Agent tot → Rückfall binnen 5 s; KE7
  aufgezeichnete Leitung → keine Ansage, keine Aufnahme; KE8 Regeln (Termin, unbekannte Person); KE9 gefälschtes
  `X-Telrise-Nur` vom Gerät wirkungslos; KE10 durchgestelltes Gespräch halten, App holt mit `*8`.
  KE1–KE10 zusammen mit KE4 und KE5 wiederholt: 12/12, Asterisk ohne Neustart, kein FRACK.
  Voller Lauf: 178/178, rc 0; `OHNE_EXT=1` 5/5, `OHNE_STANDORTE=1` 11/11.
- Installation (`tests/installation/los.sh`): I1–I16 grün nach 992 s, rc 0 (Modul `ki` dabei nicht eingeschaltet).
- Tab im Browser gegen die Testanlage (Task 8): Fehlermeldungen, Schlüssel nur „gesetzt“, Ziel in der
  Rufnummernliste, Modul aus → Tab weg, „Prüfen“.

## Nicht geprüft

- Echtes Sprachmodell (OpenAI Realtime, Gemini Live): Antwortzeit, Verständlichkeit, ob das Modell die Werkzeuge
  wie gedacht aufruft, Kosten je Anruf. Probeanruf je Modell mit echtem Schlüssel steht aus (nur mit Max).
- Echte Leitung (-1280), echtes iPhone mit Ankündigung und Push, Petras App.
- Echtes Home Assistant (Entitäten `person.*`), echter Kalender im Zusammenspiel.
- Installation mit Modul `ki` auf einem echten Server; nach einem Update durch den Agenten fehlt `ARI_PASS` in der
  `.env` (nur `install.sh` erzeugt es): ein Reparaturlauf von `install.sh` legt es an, bis dahin nimmt jeder Anruf
  auf ein KI-Ziel den Rückfall.
- Latenz des Tons über External Media und WebSocket unter Last; mehrere Gespräche gleichzeitig nur per Unit-Test.

## Nach der Gesamtprüfung (18.12.)

- Vorauswahl `ki:<nr>`: Der Agent bekommt den Namen der Person, nicht die Anschlussnummer.
- Nachtfenster ohne Mitternacht (z. B. 00:00–07:00) gilt nur in dem Fenster; Beginn = Ende wird abgelehnt.
- Liste: Wiedergabe mit eigener ID vor `play`, fehlende Ansage `ki-verbinde-<nr>` → gleich weiter, nach 30 s ohne Ende trotzdem weiter.
- ARI-Verbindung weg: Anrufer beim Agenten bekommen Postfach bzw. Rückfall statt Stille.
- Scheitert `continue` beim Durchstellen oder das Zurückholen in die Bridge: Postfach statt Stille.
- Auflegen während des Agent-Starts lässt keine Bridge und kein External Media mehr liegen.
