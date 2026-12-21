# KI-Anschluss – Design

Stand 16.12.2026. Ein Anschluss der Anlage mit eigener Rufnummer, hinter dem statt eines Menschen ein KI-Agent sitzt.
Den Agenten baut ein anderer Entwickler auf seinem eigenen Server. Die Anlage liefert Rufnummer, Angaben zum Anruf
und den Ton in beide Richtungen; Erkennen, Denken und Sprechen macht der Agent.

## Zweck

- Entwickler sollen spezifische Telefon-Agenten bauen können (Empfang, Terminbuchung, Auskunft …), ohne sich um
  SIP, Codecs oder die Anlage zu kümmern.
- Der Agent erfährt die Nummer des Anrufers und holt damit selbst Informationen (eigenes CRM usw.) und aus der
  Anlage (Telefonbuch).
- Der Agent spricht direkt mit dem Anrufer: Der Ton wird durchgeleitet, nicht als Text vermittelt.

## Ziele

1. Anrufe an eine KI-Nummer (intern, von draußen über eine Rufnummer, aus einem Ansagemenü) gehen an den Agenten.
2. Ton in beide Richtungen per WebSocket, Protokoll **kompatibel zu Twilio Media Streams**, damit fertige
   Bausteine (Pipecat, OpenAI-Realtime-Beispiele für Twilio, ElevenLabs u. a.) ohne Umbau laufen.
3. Steuerung während des Gesprächs: auflegen, an Nebenstelle/Gruppe weitergeben, Tastentöne senden; Tastentöne
   des Anrufers kommen beim Agenten an.
4. Der Agent kann selbst anrufen (intern und, wenn freigegeben, nach draußen), das Gespräch läuft dann über
   dieselbe WebSocket-Schnittstelle.
5. MCP-Server der Anlage mit Werkzeugen für den Agenten (Auskunft zur Nummer, laufende Anrufe, weitergeben,
   anrufen).
6. Einrichtung im Tab Anlage, Karte „KI-Anschlüsse“.

## Nicht-Ziele (diese Fassung)

- Keine eigene Spracherkennung, kein Sprachmodell, keine Sprachausgabe in der Anlage.
- Keine Agenten, die in der Anlage laufen.
- Kein Betrieb mit CME (siehe „Phasen“). Kein Video. Keine Anrufliste/Historie (es gibt bisher keine CDR in
  der Anlage).

## Anti-Ziele (wäre ein Fehlschlag, auch wenn es technisch läuft)

- Der Agent kommt an den Grenzen der Anlage vorbei: Notruf, Minuten je Leitung, Ausland ohne Freigabe,
  gleichzeitige Gespräche.
- Ein toter oder langsamer Agent lässt Anrufer in Stille hängen.
- Für den Agenten muss mehr geöffnet werden als 443, das die Apps ohnehin brauchen (`/client/v1/`), oder die
  Verwaltung wird von außen erreichbar.
- `ANLAGE=cme` ändert sich (bleibt Zeichen für Zeichen gleich, wie bei allen Bausteinen bisher).

## Ansätze (entschieden: B)

| | Weg | Abwägung |
|---|---|---|
| A | Eigenes Softphone ohne Bildschirm (baresip/`telrisesip` unter Linux), meldet sich über Kamailio an | Wörtlich ein Softphone, mit CME und ohne gleich; aber Weitergeben/Halten/Codecs selbst per SIP, mit allen CME-Eigenheiten, und ein Linux-Build von baresip nur dafür |
| **B** | **Asterisk: Kamailio → Asterisk, ARI „External Media“ an einen Dienst `ki-anschluss`, der per WebSocket mit dem Agenten spricht** | Codecs, DTMF, Weitergeben, Anrufe nach draußen, Leitungsgrenzen, Notrufsperre, Aufzeichnung gibt es schon; kein echtes Gerät angemeldet, die Nummer lebt im Wählplan |
| C | Fertiges Produkt (jambonz, LiveKit SIP) | Ganzer zweiter Stack neben Kamailio/Asterisk, passt nicht zur Ein-Befehl-Installation |

Max hat B gewählt (16.12.). Agenten laufen auf eigenen Servern draußen; die Anlage baut die Verbindung auf.

## Aufbau

```
Anrufer ── Kamailio ── Asterisk ──(Stasis ki-anschluss)── ARI (HTTP+WS, intern)
                          │                                    │
                          └── External Media (RTP, intern) ── ki-anschluss ══wss══► Agent (draußen)
                                                                   ▲
                                         Agent ──https──► Traefik /ki/v1/ (REST + MCP) ──► telrise
```

### Asterisk

- Module zusätzlich: `res_http` (bisher nur für AEAP genutzt, prüfen), `res_ari`, `res_ari_channels`,
  `res_ari_bridges`, `res_ari_events`, `res_stasis`, `res_stasis_answer`, `res_stasis_playback` (Ansage im
  Rückfall), `chan_rtp` (UnicastRTP für External Media), `bridge_simple`. `los.sh` meldet fehlende Module schon.
- `ari.conf`: ein Benutzer, Kennwort aus der Umgebung (`ARI_PASS`, schreibt `entrypoint.sh` wie `aeap.conf`).
  HTTP nur im internen Netz (`http.conf` bindaddr auf die Stack-IP, kein Port nach außen).
- `waehlplan.py` erzeugt je KI-Anschluss:
  - `exten => <nummer>,1,Goto(ki-<id>,s,1)` in `[von-geraet]`, als Ziel einer Rufnummer von draußen und als
    Menü-Aktion „KI-Anschluss“ (wie Konferenzräume).
  - `[ki-<id>]`: `Stasis(ki-anschluss,<id>)`, danach (Stasis verlassen ohne Auflegen) der Rückfall.
  - Notruf und Echotest bleiben in ihren Kontexten; aus `[ki-<id>]` gibt es keinen Weg nach draußen.
- Rückfall je Anschluss: Nebenstelle/Gruppe, Postfach einer Nummer, oder Ansage „Derzeit nicht erreichbar“ und
  auflegen. Er greift, wenn der Agent nicht in `KI_VERBINDEN` (3 s) antwortet, die Verbindung abbricht, bevor das
  Gespräch angenommen ist, oder die Höchstzahl gleichzeitiger Gespräche erreicht ist.

### Dienst `ki-anschluss`

- Prozess aus dem telrise-Image (`command`, wie `sprache`), Container `telrise-ki`, feste IP im Netz `anlage`,
  Modul `ki` im Agent (`MODULE`), Standard aus. `cpu_shares` wie Asterisk (Ton ist zeitkritisch).
- Hält eine ARI-Verbindung (WS `events?app=ki-anschluss`), liest die Anschlüsse aus der DB von telrise (gleiches
  Volume, nur lesen) bzw. holt sie über eine interne Route.
- Ablauf eingehend:
  1. `StasisStart` → Anschluss nachschlagen, Grenze gleichzeitiger Gespräche prüfen.
     Vorher, im Wählplan `[ki-<id>]`: Ist am Anschluss „KI-Ansage“ an (Standard, abschaltbar; Max 16.12.),
     nimmt Asterisk an und spielt „Sie sprechen mit einem KI-Assistenten.“ (Piper, `sounds/ki-<id>.wav`, Text je
     Anschluss änderbar, wie bei den Menüs vorgelesen). Grund: Hinweispflicht EU AI Act Art. 50. Die Verbindung
     zum Agenten (Schritt 2) startet schon während der Ansage, damit sie keine Zeit kostet.
  2. wss-Verbindung zur Agenten-Adresse, Kopfzeile `Authorization: Bearer <Schlüssel>` (je Anschluss erzeugt),
     zusätzlich `X-Telrise-Signatur` (HMAC-SHA256 über Zeitstempel + Call-ID) für Agenten, die Bearer nicht prüfen
     können. Nur `wss://`, Zertifikat wird geprüft.
  3. Als „angenommen“ gilt der erfolgreiche WebSocket-Handshake (101) innerhalb von `KI_VERBINDEN`
     (*Entscheidung des Planers*; Twilio kennt kein Annehmen durch den Agenten). Dann → `connected` und `start` schicken, Kanal annehmen, External Media (`format` passend zum
     Anschluss: `ulaw` oder `slin16`) an eine eigene UDP-Adresse des Dienstes anlegen, Mixing-Bridge mit beiden.
  4. RTP ⇄ WebSocket in 20-ms-Blöcken; Ton vom Agenten in eine Warteschlange, mit Takt ausspielen (Agenten
     schicken schneller als Echtzeit), `clear` leert sie (Unterbrechen, „barge-in“), `mark` wird zurückgemeldet,
     sobald der Ton davor gespielt ist.
  5. Ende von einer Seite → die andere abbauen, `stop` schicken.
- Höchstdauer je Gespräch (Standard 30 min), danach auflegen.
- Protokoll: Anschluss, Call-ID, Dauer, Grund des Endes. Kein Ton, kein Inhalt.

### Protokoll zum Agenten

Twilio Media Streams, Nachrichten als JSON-Text. Kompatibel heißt: das WebSocket-Protokoll. Die REST-API von
Twilio (z. B. Auflegen über `…/Calls/{CallSid}.json`) wird nicht nachgebaut; der Entwickler hat noch keinen
festen Baustein (Max, 16.12.). Auflegen und Weitergeben gehen über die `cme.*`-Nachrichten bzw. `/ki/v1/`.
`start` enthält trotzdem `accountSid` (Name der Anlage) und `callSid`, damit Bausteine nicht an fehlenden
Feldern scheitern.


- Anlage → Agent: `connected`, `start` (`streamSid`, `callSid`, `mediaFormat`, `customParameters`), `media`
  (`payload` base64), `dtmf` (`digit`), `mark`, `stop`.
- Agent → Anlage: `media`, `mark`, `clear`.
- `customParameters`: `from`, `fromName` (Telefonbuch/CNAM), `to` (gewählte Nummer), `anschluss` (Nummer des
  KI-Anschlusses), `leitung` (bei Anrufen von draußen), `richtung` (`eingehend`/`ausgehend`), bei ausgehenden
  Anrufen zusätzlich die Parameter des Auftrags.
- Formate je Anschluss: `twilio` = `audio/x-mulaw` 8000 Hz (Standard), `pcm16` = `audio/l16` 16000 Hz
  little-endian (bessere Erkennung, gleiches Nachrichtenformat).
- Erweiterungen (Agent → Anlage, von Twilio-Bausteinen ignoriert): `{"event":"cme.auflegen"}`,
  `{"event":"cme.weitergeben","ziel":"21"}`, `{"event":"cme.dtmf","ziffern":"123#"}`. Antwort jeweils
  `{"event":"telrise.ergebnis","zu":"…","ok":true|false,"fehler":"…"}`.
- Weitergeben (*Entscheidung des Planers*): Asterisk wählt direkt die Geräte des Ziels (wie `[zum-geraet]`,
  ohne Postfach, ohne Weiterleitung nach draußen, ohne Hinweis-Ruf), höchstens 30 s. Währenddessen hört der
  Anrufer Wartemusik, der Agent bekommt keinen Ton. Nimmt ein Mensch an, wird der Anrufer verbunden und der Agent
  bekommt `stop`; sonst kommt der Anrufer zum Agenten zurück, `telrise.ergebnis` mit `ok:false`. Ziele nur aus der
  Liste des Anschlusses (Nebenstellen, Gruppen), nie nach draußen.

### Schnittstelle für den Agenten (REST und MCP)

- Unter `/ki/v1/` über Traefik von außen erreichbar (wie `/client/v1/`: eigener Router in `traefik_dyn.py`,
  Ratenbegrenzung, nur HTTPS, braucht also das Zertifikat aus B2). *Entscheidung des Planers:* Ein Weg ganz ohne
  eingehenden Port (Steuerverbindung von der Anlage zum Agenten) ist nicht vorgesehen; ohne 443 von außen gehen
  nur die Steuerbefehle über die Gesprächsverbindung (Phase 1), nicht REST/MCP. Anmeldung je Anschluss mit dem Bearer-Schlüssel; der Schlüssel gilt nur für Anrufe dieses Anschlusses.
- REST:
  - `POST /ki/v1/anrufe` `{"nummer", "parameter"}` → Anruf; Antwort mit `callSid`. Nimmt der Angerufene ab,
    verbindet die Anlage zur Agenten-Adresse wie bei eingehenden Anrufen (`richtung: ausgehend`).
  - `GET /ki/v1/anrufe` laufende Anrufe des Anschlusses, `DELETE /ki/v1/anrufe/<callSid>` auflegen,
    `POST /ki/v1/anrufe/<callSid>/weitergeben`.
  - `GET /ki/v1/nummer/<nummer>` Auskunft: Name aus dem Telefonbuch, ob intern (Anschluss/Gruppe), Postfach
    vorhanden.
- MCP (Streamable HTTP, `/ki/v1/mcp`): dieselben Funktionen als Werkzeuge `nummer_auskunft`, `anrufen`,
  `anrufe`, `auflegen`, `weitergeben`.
- Anrufen: nur wenn am Anschluss erlaubt. Intern immer, nach draußen nur über die freigegebenen Leitungen und
  durch den Kontext `raus` (Minuten, gleichzeitige Gespräche, Ausland bleiben wie sie sind). 110/112 und
  Sonderrufnummern sind für KI-Anschlüsse immer gesperrt. Intern ist der Absender die Nummer des KI-Anschlusses.
  Nach draußen (*Entscheidung des Planers*) hat ein KI-Anschluss wie ein normaler Anschluss `standort` (Vorwahl)
  und „Abgehend als“ (eine der eigenen Rufnummern), daraus entsteht seine Zeile in `[abgehend]`.

### Einrichtung (Tab Anlage, Karte „KI-Anschlüsse“)

Felder je Anschluss: Name, KI-Ansage (an/aus, Text), Nummer (Pflicht, frei unter Anschlüssen, Gruppen, Menüs, Räumen), Adresse des Agenten
(`wss://…`), Format, Schlüssel (wird erzeugt und einmal angezeigt, „neu erzeugen“), Rückfall, Weitergabe-Ziele,
gleichzeitige Gespräche (Standard 2), Höchstdauer, „Darf anrufen“ mit Leitungen, Standort und „Abgehend als“.
Knopf „Verbindung prüfen“: baut die wss-Verbindung auf und schickt `connected` (ohne `start`), meldet Ergebnis
und Zeit. Hinweis in der Karte: Der Ton des Gesprächs geht an den Server des Entwicklers.

Speicher: Tabelle `ki_anschluss` (DB-Version 7). Löschen eines benutzten Anschlusses (Rufnummer, Menü):
„Wird noch benutzt: …“ wie bei Räumen. Modul `ki` aus: Wählplan ohne KI-Anschlüsse, Daten bleiben.

Aufzeichnung (*Entscheidung des Planers*): unverändert. Ist die Leitung aufgezeichnet, läuft MixMonitor auch
beim KI-Anschluss weiter, die Ansage hat der Anrufer schon gehört.

## Phasen

1. Eingehend mit Twilio-Format, Rückfall, Auflegen, DTMF, Karte im Tab Anlage, Testanlage.
2. Weitergeben, `pcm16`, Auskunft per REST, MCP.
3. Anrufen durch den Agenten (REST/MCP) mit Leitungsgrenzen.
4. Später, eigenes Design: Betrieb mit CME (Dial-Peer zu Kamailio → Asterisk wie bei den Jitsi-Räumen).

## Tests

- Python (`tests/run.sh`): Protokoll (Nachrichten, Takt, `clear`/`mark`), Prüfung der Einstellungen, Wählplan,
  Fixtures für `ANLAGE=cme` unverändert.
- Testanlage (`tests/anlage/los.sh`): ein Test-Agent im Testnetz (wss mit eigenem Zertifikat), Abläufe KI1 ff.:
  Anruf intern und vom Amt, KI-Ansage an/aus, Agent spielt Ton zurück (Pegel gemessen wie bei R1), DTMF hin und her, Agent tot →
  Rückfall, Abbruch mitten im Gespräch, Höchstzahl, Weitergeben (angenommen/nicht angenommen), Agent ruft an
  (intern, nach draußen, 110 abgelehnt), Schlüssel falsch → 401.

## Dem Bauenden überlassen

Bibliothek für ARI (eigener schlanker Client über HTTP/WS empfohlen, wie `ami.py`), Jitterpuffer-Größe, genaue
Feldnamen der Karte, Aufbau der MCP-Implementierung.
