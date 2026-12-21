# KI-Empfang – Design

Stand 18.12.2026. Ein KI-Assistent nimmt Anrufe auf einer eigenen Rufnummer an, fragt, wen der Anrufer sprechen
will (Max oder Petra), prüft, ob die Person verfügbar ist, und stellt durch, leitet mit Ankündigung an die App
(„Handy“) weiter oder nimmt eine Nachricht auf.

**Nur Betrieb ohne CME** (`ANLAGE=asterisk`): Die CME fliegt in Kürze ganz raus (Max, 18.12.). Mit
`ANLAGE=cme` gibt es den KI-Empfang nicht, Ausgaben bleiben dort Zeichen für Zeichen gleich. Baut auf der
Grundlage aus `2026-12-16-ki-anschluss-design.md` auf (ARI, External Media, Twilio-Format), aber mit **eigenem
Agenten** im Stack statt fremder Agenten draußen.

## Zweck

Anrufer sollen Max und Petra erreichen, ohne dass die Telefone in jedem Termin oder bei Abwesenheit klingeln.
Wer unterwegs ist, bekommt den Anruf aufs iPhone (Telrise-Softphone-App) und erfährt vorher, wer anruft und warum.

## Ablauf, wie ihn der Anrufer erlebt

1. Anruf auf **+49 3027 4191280** (Rufnummer einer Leitung, Ziel „KI-Empfang“).
2. **Nummer auf der Liste** (Ziel je Eintrag: Max/Petra, zu Hause/Handy): „Einen Moment, ich verbinde mit
   Max“, durchgestellt ohne Prüfung von Termin oder Zuhause. Nachts nur mit Haken „auch nachts“ (Standard aus).
3. **Nachts** (einstellbar von–bis, getrennt für Werktag und Wochenende, Schalter „nachts direkt Voicemail“):
   „Wir sind gerade nicht erreichbar. Für wen ist die Nachricht, Max oder Petra?“ → Postfach der Person.
4. **Sonst**: „Hallo, willkommen bei den Musters. Hier spricht der digitale Assistent. Wen möchten Sie
   sprechen?“ (Hinweis auf KI: EU AI Act Art. 50). Unklare Antwort („egal“, anderer Name, Stille): einmal
   nachfragen, dann Nachricht.
5. **Verfügbar** = zu Hause laut Home Assistant **und** kein Termin **und** nicht im Gespräch: Die Tischtelefone
   der Person klingeln (nicht die App). Dem Anrufer wird nie gesagt, warum jemand nicht erreichbar ist.
6. **Nicht verfügbar oder niemand nimmt ab**: Der Anrufer wählt „Nachricht hinterlassen“ oder „aufs Handy“.
7. **Handy**: Die App der Person klingelt. Mit „Ankündigen“ (Einstellung je Person) fragt der Assistent vorher
   nach Name und Anliegen; wer annimmt, hört „Anruf von Herrn Müller wegen der Heizung – annehmen mit 1 oder ja“,
   dann wird verbunden. Ablehnen, keine Antwort (10 s nach dem Annehmen) oder niemand nimmt ab (30 s) → „… kann
   gerade nicht, Sie können eine Nachricht hinterlassen“ → Postfach.
8. Verbundene Gespräche (Tischtelefon oder App) sind normale Gespräche der Anlage: Halten, `*8`, Übernehmen,
   Besetztanzeige wie bei jedem Anruf von draußen.

## Ziele

1. Ablauf oben für -1280 und die Anschlüsse von Max (-1286) und Petra (-1282) in der Anlage ohne CME.
2. Neues Ziel „KI-Empfang“ für Rufnummern und eigener Tab „KI-Empfang“ (Vorgabe Max: eigene Tabs statt
   Karten).
3. Sprachmodell wählbar: OpenAI Realtime (Standard) oder Google Gemini Live; Max entscheidet nach Probeanrufen.
4. Petras App ist ein Gerät an ihrem Anschluss (wie jede App in der Anlage).
5. Später: KI-Empfang auch vor den normalen Nummern (siehe Phasen).

## Nicht-Ziele

- Kein CME-Betrieb.
- Keine fremden Agenten, keine REST/MCP-Schnittstelle nach außen, der Agent ruft nicht selbst an (bleibt der
  allgemeine KI-Anschluss, eigener Entwurf).
- Keine Anrufliste, kein Mitschnitt, keine Abschrift des Gesprächs mit dem Assistenten.
- Keine Weiterleitung an echte Mobilfunknummern (nur die App).

## Anti-Ziele (Fehlschlag, auch wenn es technisch läuft)

- Das Sprachmodell entscheidet, wer durchgestellt wird. **Liste, Nacht, Verfügbarkeit und Ziele entscheidet der
  Code**, das Modell führt nur das Gespräch und ruft Werkzeuge auf.
- Der Anrufer hängt in Stille, wenn der Agent, OpenAI/Google oder Home Assistant ausfällt.
- Termin-Inhalte oder „ist nicht zu Hause“ werden dem Anrufer verraten.
- Ein Anruf kommt über den Assistenten nach draußen (Weiterleitung, 110, beliebige Nummern) oder an Menüs,
  Räume, Faxnummern, `*98`.
- Inhalte (Anliegen, Namen, Ton) landen im Protokoll.
- Eine Anlage ohne KI-Empfang hat einen anderen Wählplan als vorher, oder ein Anruf ohne die neue Kopfzeile
  klingelt anders als vorher.

## Ansätze

| | Weg | Abwägung |
|---|---|---|
| **A** | **Sprachmodell für Echtzeit mit Ton (OpenAI Realtime / Gemini Live)** | 0,5–1 s Antwortzeit, natürliches Deutsch, Unterbrechen; Ton geht an den Anbieter; einige Cent je Anruf |
| B | Kette Spracherkennung + Textmodell + Sprachausgabe (Pipecat mit Deepgram, Claude, ElevenLabs) | Bausteine frei, aber 1–1,5 s Pause je Antwort, drei Anbieter |
| C | Weitgehend im Haus (Vosk, Piper lokal, nur Text in die Cloud) | Ton bleibt zu Hause, aber Vosk versteht freie Sätze (Anliegen) schlecht, whisper auf dem Server zu langsam, Piper hörbar künstlich |

Max hat **A** gewählt (18.12.). Zwischen OpenAI und Google wird nicht vorab entschieden: Der Agent wird mit
**Pipecat** gebaut, das beide Modelle, das Twilio-Format und die Umrechnung des Tons mitbringt; das Modell ist eine
Einstellung, Standard **OpenAI** (nimmt μ-law 8 kHz ohne Umrechnung). Ein Wechsel auf B wäre später nur ein
anderer Agent. Eine Variante ganz ohne KI (Ansagemenü mit Namenserkennung) hat Max verworfen.

Grob geschätzte Kosten: OpenAI 6–11 ct/min (mini 2–5), Gemini 2–3 ct/min; bei Google nur bezahlter Tarif (im
kostenlosen nutzt Google die Daten zum Training).

## Aufbau

```
Anrufer ─ Leitung ─ Kamailio ─ Asterisk ─ [herein] ─ [ki-empfang] ─ Stasis ─ ARI ─ ki-empfang (in telrise) ═ws═ ki-agent ═wss═ OpenAI/Google
                                  │                                                │
                                  ├─ Dial(Anschluss, nur Tischtelefone) ─ Kamailio  ├─ Liste, Nacht, Besetztanzeige, Postfächer
                                  └─ Dial(Anschluss, nur Apps, Push)    ─ Kamailio  └─ Home Assistant (REST): zu Hause?
```

### Asterisk

- Module: `res_ari`, `res_ari_channels`, `res_ari_bridges`, `res_ari_events`, `res_ari_playbacks`, `res_stasis`,
  `res_stasis_answer`, `res_stasis_playback`, `chan_rtp` (External Media), `bridge_simple`; `res_http` (für AEAP
  schon da, prüfen), `http.conf` nur im Docker-Netz, kein Port nach außen. `ari.conf` mit Kennwort aus der Umgebung
  (`ARI_PASS`), geschrieben vom Entrypoint wie `aeap.conf`.
- Ziel „KI-Empfang“ einer Rufnummer → `[ki-empfang]`: setzt `__KEINE_AUFNAHME=1` **vor** `[aufzeichnen]` (wie
  die Faxnummern, also keine Aufnahme und kein Aufzeichnungshinweis, auch nicht nach dem Durchstellen;
  Entscheidung Max 18.12.), dann `Stasis(ki-empfang)`, danach (Stasis ohne Auflegen verlassen) der Rückfall.
- Durchstellen über die vorhandene Marke `klingeln` des Anschlusses (keine Rechte, nie nach draußen), mit einer
  Variable, die Kamailio sagt, welche Geräte klingeln: nur Tischtelefone (`zu_hause`) oder nur Apps (`handy`).
  Ohne die Variable unverändert.
- Postfach: Kontext `postfach` wie bei „nicht angenommen“ eines Anschlusses.
- Fehlende Module meldet `los.sh` schon (Protokoll).

### Kamailio

- Kopfzeile von Asterisk (z. B. `X-Telrise-Nur: telefone|apps`) beim Ruf an eine Nummer: Kamailio verzweigt nur an die
  passenden Geräte (Apps mit Push und Warten auf die Anmeldung wie sonst). Die Unterscheidung App/Tischtelefon
  kennt Kamailio schon (Hinweis-Anruf lässt Apps aus, `X-Telrise-Ohne`). Kopfzeile nur von Asterisk, von Geräten und
  draußen entfernt (`GERAET_HDR`). Bleibt kein Gerät → 480, der Assistent behandelt das wie „nicht angenommen“.
- Die neuen Zeilen stehen in `#!ifdef WITH_ASTERISK`; mit CME bleibt `kamailio.cfg` Zeichen für Zeichen gleich.

### `ki-empfang` (im Prozess von telrise, *Entscheidung des Entwurfs*)

Läuft wie `halten.py` als Faden in telrise, weil Besetztanzeige, Telefonbuch, Postfächer und Einstellungen dort
leben. Teile, die der allgemeine KI-Anschluss später wiederverwendet (ARI-Client, Brücke External Media ⇄ Twilio-
WebSocket), als eigene Module (`ari.py`, `ki_bruecke.py`).

- Hält die ARI-Verbindung (WS `events?app=ki-empfang`), entscheidet **vor** dem Agenten: Liste und Nacht,
  Höchstzahl gleichzeitiger Gespräche (Standard 2).
- Startet für normale Anrufe und nachts eine Sitzung beim Agenten, External Media ⇄ WebSocket im
  Twilio-Media-Streams-Format (`connected`, `start` mit `customParameters`, `media`, `mark`, `clear`, `stop`; Takt
  und Unterbrechen wie im KI-Anschluss-Entwurf). `customParameters`: `modus` (`normal`/`nacht`), `from`,
  `fromName` (Telefonbuch).
- Führt die Werkzeuge des Agenten aus (`cme.*`-Nachrichten auf derselben Verbindung, Antwort `telrise.ergebnis`):
  - `verfuegbar(person)` → `ja`/`nein`. Besetztanzeige (`praesenz.zustand` des Anschlusses): `termin`,
    `spricht`, `klingelt`, `gehalten` = nicht verfügbar, `unbekannt` zählt wie frei (Termin trotzdem). Zuhause aus
    Home Assistant. Nichts weiter geht an das Modell.
  - `zu_hause(person)` → Tischtelefone 30 s; nicht angenommen → `ok:false`, Anrufer zurück zum Agenten.
  - `handy(person, ansage)` → Anrufer hört Wartemusik, Apps klingeln 30 s; mit Ankündigung spielt der Dienst
    nach dem Annehmen den Text per Piper und wartet bis 10 s auf Taste 1 (bzw. „ja“ über den Dienst `sprache`,
    wenn vorhanden); verbunden → Agent bekommt `stop`; sonst `ok:false`.
  - `nachricht(person)` → Postfach, Agent bekommt `stop`.
  - Personen nur die aus der Einstellung, Ziele nur deren Anschluss. Alles andere → Fehler.
- Höchstdauer des Gesprächs mit dem Assistenten 5 min, dann Postfach der zuletzt genannten Person bzw. Rückfall.
- Protokoll: Call-ID, Ablauf (`liste`, `nacht`, `verfuegbar=nein`, `handy angenommen` …), Dauer. Kein Ton, kein
  Anliegen, keine Namen von Anrufern.

### `ki-agent` (eigener Dienst aus dem telrise-Image, `command` wie `sprache`)

- Kein neues Image, kein neuer Workflow. WebSocket-Server nur im Docker-Netz (unverschlüsselt erlaubt, nur
  intern), Modul `ki` (Container-Modul über den Agent der Installation, Standard aus).
- Pipecat-Pipeline: Twilio-Serializer → OpenAI Realtime bzw. Gemini Live → zurück. Werkzeuge wie oben, die
  Ausführung schickt er als `cme.*` an `ki-empfang`.
- Anweisung an das Modell (deutsch, kurz, siezt, keine Auskünfte über Termine/Abwesenheit, keine anderen Themen,
  keine Versprechen; im Modus `nacht` nur `nachricht`). Text in der Einstellung änderbar, mit Standardtext.
- Begrüßung spricht das Modell selbst (eine Stimme durchgehend). `ki-empfang` nimmt erst an, wenn der Agent
  bereit ist (Klingeln bis höchstens 3 s).

### Einstellungen (Tab „KI-Empfang“, Modul `ki`)

An/aus, Modell (OpenAI/Gemini, Modell-ID, Stimme), API-Schlüssel (verschlüsselt mit `geheim.Geheim`, API zeigt nur
„gesetzt“), Home Assistant (URL, Token verschlüsselt, je Person die Entität, z. B. `person.thomas`, „zu Hause“ =
Zustand `home`), Personen (Name, Anschluss, Ankündigen an/aus), Liste der Nummern (Nummer, Name, Ziel, auch
nachts), Nachtzeiten, Begrüßung/Anweisung, Rückfall, Knopf „Verbindung prüfen“ (Agent, Modell, Home Assistant).
Die Rufnummer -1280 bekommt das Ziel „KI-Empfang“ im Tab Anlage (Rufnummern), wie Fax und Menüs; Löschen oder
Ausschalten, solange eine Rufnummer darauf zeigt: „Wird noch benutzt: …“. Hinweis im Tab: Der Ton des Gesprächs mit
dem Assistenten geht an OpenAI bzw. Google.

### Rückfall

Agent nicht bereit in 3 s, Modell/Agent bricht ab, Höchstzahl erreicht, Modul aus → Ansage per Piper „Bitte
hinterlassen Sie eine Nachricht“ und Postfach einer einstellbaren Person (Standard Max). Home Assistant nicht
erreichbar → Person gilt als zu Hause (Kalender zählt weiter).

## Phasen

1. Ziel „KI-Empfang“ auf -1280 mit dem ganzen Ablauf, Tab, Probeanrufe mit beiden Modellen.
2. „Vor die normale Nummer“: Die Rufnummern -1286/-1282 bekommen das Ziel „KI-Empfang“ (mit Vorauswahl der
   Person). Keine Schleife, weil der KI-Empfang die Anschlüsse über `klingeln` wählt, nicht über die Rufnummer.

## Tests

- `tests/run.sh`: Entscheidungslogik (Liste, Nacht über Mitternacht, Werktag/Wochenende, verfügbar mit allen
  Zuständen, Ausfälle), Wählplan mit/ohne KI-Empfang (ohne: gleich wie vorher), `ANLAGE=cme` unverändert
  (Fixtures), Protokoll der Twilio-Nachrichten, Werkzeuge mit unbekannter Person abgelehnt.
- Testanlage (`tests/anlage/los.sh`, Abläufe KE1 ff.) mit Test-Agent ohne echtes Modell (spricht das
  Twilio-Format, ruft Werkzeuge nach Skript) und Attrappe für Home Assistant: Anruf vom Amt auf eine
  KI-Empfang-Nummer; Liste → durchgestellt; nachts → Postfach; verfügbar → nur Tischtelefone (App klingelt nicht,
  normaler Anruf auf denselben Anschluss erreicht die App weiter); nicht verfügbar → Handy mit Ankündigung (Taste 1
  / keine Taste); Postfach; Agent tot → Rückfall; keine Aufnahme über eine aufgezeichnete Leitung; Werkzeug mit
  fremdem Ziel → abgelehnt, nichts beim Amt; gefälschte `X-Telrise-Nur` vom Gerät wirkungslos; Übernehmen eines über
  den KI-Empfang verbundenen Gesprächs.
- Echtes Modell nur von Hand (Probeanrufe), nicht in der Testanlage (kein Internet).

## Dem Bauenden überlassen

ARI-Client (schlank, wie `ami.py`), genaue Pipecat-Version und Klassen, Jitterpuffer, Name und Werte der
Kopfzeile an Kamailio, Feldnamen der Einstellung, Texte der Ansagen, RTP-Bereich (External Media braucht Ports im
Bereich von Asterisk, ggf. erweitern).
