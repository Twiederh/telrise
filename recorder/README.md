**Deutsch** · [English](README.en.md)

# telrise-recorder – Auswertung der Gesprächsaufzeichnung

Asterisk der Anlage zeichnet selbst auf (MixMonitor am Kanal der Leitung, Konferenzräume über die
Brücke) und legt fertige Dateien in den Eingang. Dieser Container macht daraus je Gespräch eine
Stereo-MP3 (links die interne Seite, rechts die Gegenseite) mit JSON-Metadaten, optional mit
Abschrift (Whisper) und Mail, und leert den Eingang. Eingerichtet und bedient wird alles in telrise
im Tab **Aufzeichnung**.

> In Deutschland dürfen Gespräche nur mit Einwilligung aller Beteiligten aufgezeichnet werden (§ 201 StGB).

Der Container braucht keinen Port: Er nimmt keine Verbindungen an, sondern liest nur den Eingang.

## Umgebung

| Variable | Bedeutung |
|---|---|
| `EINGANG` | Ordner mit den Dateien aus Asterisk (Standard `/eingang`, Volume `aufnahmen`) |
| `REC_DIR` | Ordner der Aufnahmen (Standard `/recordings`) |
| `REC_CONFIG` | Einstellungen, schreibt telrise (Standard `/config/telrise-recording.json`) |
| `WHISPER_URL` | Dienst für die Abschrift, z. B. `http://whisper:9000`; leer = keine Abschrift. Dazu `WHISPER_LANGUAGE` (Standard `de`), `WHISPER_TIMEOUT` (Standard 1800 s) |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM` | Mailversand |
| `MAIL_CA` | Zertifikat eines Mailservers mit eigenem Zertifikat (Standard `/config/mail-ca.pem`, schreibt telrise) |

## Eingang

Je Gespräch, ID im Format `JJJJMMTT-HHMMSS-xxxxxx`:

| Datei | Inhalt |
|---|---|
| `<id>-r.sln16`, `<id>-t.sln16` | Je Seite mono, s16le, 16 kHz: `-r` extern (von der Leitung), `-t` intern. So schreibt es die Anlage (MixMonitor `r()`/`t()`; Asterisk 20.6 kennt die Option `D` nicht). Fehlt eine Seite, wird sie mit Stille gefüllt. |
| `<id>.sln16` | Statt der beiden: Stereo, verschachtelt, Kanal 0 = extern, Kanal 1 = intern. Bei Konferenzen mono. |
| `<id>.wav` | Konferenz (`richtung` `conf`), mono |
| `<id>.fertig` | JSON von Asterisk (`asterisk/aufnahme-fertig`), kommt zuletzt: `{"richtung":"in|out|conf","leitung":"3","intern":"21","extern":"+4930…","format":"D|rt|mono"}` |
| `<id>.info.json` | optional, von telrise, hat Vorrang: `{"direction","internal","external","parties":[{"number","name"}],"channels":[…],"events":[[sek, an/aus]…],"start":epoch}` |

Ohne `info.json` wartet der Recorder bis 5 s nach `.fertig`, danach gelten die Angaben aus `.fertig`.
Im MP3 liegt intern links, extern rechts. Gespräche unter `min_secs` entfallen. Eine ID wird nur
einmal ausgewertet (ein zweites `.fertig` danach wird verworfen), Reste ohne `.fertig` löscht der
Recorder nach 24 Stunden. Scheitert eine Auswertung, bleiben die Dateien mit `<id>.fehler` liegen;
der Recorder versucht es nach 10 Minuten erneut, dann jeweils nach der doppelten Zeit, höchstens
täglich, bis die Aufbewahrungsfrist abgelaufen ist.

## Prüfen

Im Tab Aufzeichnung zeigt telrise unten das Protokoll des Recorders, sonst `docker logs` des
Containers. `.status.json` meldet `"eingang": true`, wenn der Ordner da ist.

## Dateien

- Volume `recordings`: `<id>.mp3`, `<id>.json`, `.status.json` (Lebenszeichen für telrise, alle 2 s)
- Volume `aufnahmen`: der Eingang, Asterisk schreibt, telrise legt `info.json` dazu
- Einstellungen: `telrise-recording.json` im Konfigurationsordner (schreibt telrise), daneben die Datei
  `sprache` für die Sprache der Mails
- Asterisk, telrise und der Recorder laufen alle mit uid 10001
