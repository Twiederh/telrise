**Deutsch** · [English](README.en.md)

# telrise-recorder – Gesprächsaufzeichnung für CUBE / Cisco CME

Der Router kopiert die Sprache externer Gespräche (Media Forking, SIPREC) und schickt sie an diesen
Container. Je Gespräch entsteht eine Stereo-MP3 (links die interne Seite, rechts die Gegenseite) mit
JSON-Metadaten, optional mit Abschrift (Whisper) und Mail. Eingerichtet und bedient wird alles in
telrise im Tab **Aufzeichnung**.

> In Deutschland dürfen Gespräche nur mit Einwilligung aller Beteiligten aufgezeichnet werden (§ 201 StGB).

## Ports auf dem Docker-Host

| Port | Wofür |
|---|---|
| UDP/TCP 5070 | SIP vom Router (nur von `CME_HOST` angenommen) |
| UDP 10100–10139 | Sprache (2 Ports je Gespräch, also 20 Gespräche gleichzeitig) |

## Was telrise am Router einrichtet

```
voice class codec 8999                     ! Codecs, die der Recorder versteht
 codec preference 1 g711alaw
 codec preference 2 g711ulaw
 codec preference 3 g722-64
voice class uri 8999 sip                   ! Anrufe von Asterisk erkennen
 host ipv4:<VM_HOST_IP>
dial-peer voice 8190 voip                  ! zum Recorder
 description Aufzeichnung (telrise-recorder)
 destination-pattern 89990001
 session protocol sipv2
 session target ipv4:<VM_HOST_IP>:5070
 session transport udp
 voice-class codec 8999
dial-peer voice 8191 voip                  ! Anrufe von Asterisk (IVR, Ansage) nicht doppelt aufzeichnen
 description Von Asterisk (telrise)
 incoming uri via 8999
dial-peer voice 8192 voip                  ! nur mit Ansage: <prefix>T -> Asterisk
 description Aufzeichnungshinweis (Asterisk)
 destination-pattern 8199T
 session target ipv4:<VM_HOST_IP>:5060
media profile recorder 8999
 media-type audio
 media-recording 8190
media class 8999
 recorder profile 8999 siprec
dial-peer voice 2 voip                     ! die ausgewählten Dial-Peers zum Provider
 media-class 8999
```

Die Nummern (Tags) können abweichen, wenn sie schon belegt sind.

## Ansage vor eingehenden Gesprächen

Damit Anrufer den Hinweis hören, muss der eingehende Anruf erst zu Asterisk. Dazu die
Übersetzungsregel für eingehende Anrufe so ändern, dass vor die interne Nummer `8199` gesetzt wird
(z. B. `/^\+49301234567\(..\)$/` → `/8199\1/`). Der Router schickt `8199…` an Asterisk, Asterisk spielt
die Ansage als Early Media (der Anruf ist noch nicht angenommen) und ruft dann die Nummer dahinter an.

## Betrieb ohne CME (Eingang)

Mit `ANLAGE=asterisk` zeichnet Asterisk selbst auf (MixMonitor) und legt fertige Dateien in den
Eingang (`EINGANG`, Standard `/eingang`, Volume `aufnahmen`). Der Recorder wertet sie wie SIPREC aus
(MP3, JSON, Abschrift, Mail) und leert den Eingang. Ohne `HOST_IP` läuft nur dieser Teil.

Je Gespräch, ID im Format `JJJJMMTT-HHMMSS-xxxxxx`:

| Datei | Inhalt |
|---|---|
| `<id>.sln16` | Stereo, s16le, 16 kHz, verschachtelt: Kanal 0 = extern (von der Leitung), Kanal 1 = intern. Bei Konferenzen mono. |
| `<id>-r.sln16`, `<id>-t.sln16` | Je Seite mono: `-r` extern, `-t` intern. So schreibt es die Anlage (MixMonitor `r()`/`t()`; Asterisk 20.6 kennt die Option `D` nicht) |
| `<id>.wav` | Konferenz (`richtung` `conf`), mono, sonst wie `.sln16` |
| `<id>.fertig` | JSON von Asterisk, kommt zuletzt: `{"richtung":"in|out|conf","leitung":"3","intern":"21","extern":"+4930…","format":"D|rt|mono"}` |
| `<id>.info.json` | optional, von telrise, hat Vorrang: `{"direction","internal","external","parties":[{"number","name"}],"channels":[…],"events":[[sek, an/aus]…],"start":epoch}` |

Ohne `info.json` wartet der Recorder bis 5 s nach `.fertig`, danach gelten die Angaben aus `.fertig`.
Im MP3 liegt intern links, extern rechts. Gespräche unter `min_secs` entfallen. Eine ID wird nur
einmal ausgewertet (ein zweites `.fertig` danach wird verworfen), Reste ohne `.fertig` löscht der
Recorder nach 24 Stunden. `.status.json` meldet `"eingang": true`, wenn der Ordner da ist.

## Prüfen

```
show call active voice brief          ! je aufgezeichnetem Gespräch ein zusätzlicher Abschnitt zum Recorder
show voip recmsp session              ! laufende Aufzeichnungen
debug ccsip messages                  ! INVITE an <VM_HOST_IP>:5070 mit multipart/mixed (SDP + Metadaten)
```

Im Tab Aufzeichnung zeigt telrise unten das Protokoll des Recorders.

## Dateien

- `recordings`-Volume: `<id>.mp3`, `<id>.json`, `.status.json` (Lebenszeichen für telrise)
- Einstellungen: `telrise-recording.json` im Volume `vm-config` (schreibt telrise)
