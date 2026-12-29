[Deutsch](README.md) · **English**

# telrise-recorder – processing of call recordings

The phone system's Asterisk does the recording itself (MixMonitor on the trunk channel, conference rooms via the bridge) and
puts finished files into the inbox. For each call this container turns them into a stereo MP3 (internal side left, remote
party right) with JSON metadata, optionally with a transcript (Whisper) and an email, and empties the inbox. Everything is
set up and used in the **Recording** tab of telrise.

> In Germany, calls may only be recorded with the consent of everyone involved (section 201 of the German Criminal Code, StGB).

The container needs no port: it accepts no connections and only reads the inbox.

## Environment

| Variable | Meaning |
|---|---|
| `EINGANG` | Folder with the files from Asterisk (default `/eingang`, volume `aufnahmen`) |
| `REC_DIR` | Folder for the recordings (default `/recordings`) |
| `REC_CONFIG` | Settings, written by telrise (default `/config/telrise-recording.json`) |
| `WHISPER_URL` | Service for the transcript, e.g. `http://whisper:9000`; empty = no transcript. Also `WHISPER_LANGUAGE` (default `de`), `WHISPER_TIMEOUT` (default 1800 s) |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM` | Sending email |
| `MAIL_CA` | Certificate of a mail server with its own certificate (default `/config/mail-ca.pem`, written by telrise) |

## Inbox

For each call, with an ID in the format `YYYYMMDD-HHMMSS-xxxxxx`:

| File | Content |
|---|---|
| `<id>-r.sln16`, `<id>-t.sln16` | One mono file per side, s16le, 16 kHz: `-r` external (from the trunk), `-t` internal. This is how the phone system writes it (MixMonitor `r()`/`t()`; Asterisk 20.6 does not know the option `D`). A missing side is filled with silence. |
| `<id>.sln16` | Instead of the two: stereo, interleaved, channel 0 = external, channel 1 = internal. Mono for conferences. |
| `<id>.wav` | Conference (`richtung` is `conf`), mono |
| `<id>.fertig` | JSON from Asterisk (`asterisk/aufnahme-fertig`), arrives last: `{"richtung":"in|out|conf","leitung":"3","intern":"21","extern":"+4930…","format":"D|rt|mono"}` |
| `<id>.info.json` | optional, from telrise, takes precedence: `{"direction","internal","external","parties":[{"number","name"}],"channels":[…],"events":[[sec, on/off]…],"start":epoch}` |

Without `info.json` the recorder waits up to 5 s after `.fertig`, then uses the details from `.fertig`. In the MP3, internal is
on the left and external on the right. Calls shorter than `min_secs` are dropped. An ID is processed only once (a second
`.fertig` after that is discarded); the recorder deletes leftovers without `.fertig` after 24 hours. If processing fails, the
files stay in place with `<id>.fehler`; the recorder tries again after 10 minutes, then after twice as long each time, at most
daily, until the retention period has passed.

## Checking

At the bottom of the Recording tab, telrise shows the recorder's log; otherwise use `docker logs` of the container.
`.status.json` reports `"eingang": true` if the folder exists.

## Files

- Volume `recordings`: `<id>.mp3`, `<id>.json`, `.status.json` (sign of life for telrise, every 2 s)
- Volume `aufnahmen`: the inbox; Asterisk writes, telrise adds `info.json`
- Settings: `telrise-recording.json` in the configuration folder (written by telrise), next to it the file `sprache` for the
  language of the emails
- Asterisk, telrise and the recorder all run with uid 10001
