[Deutsch](README.md) · **English**

# telrise-recorder – call recording for CUBE / Cisco CME

The router copies the audio of external calls (media forking, SIPREC) and sends it to this container. Each call produces a
stereo MP3 (internal side left, remote party right) with JSON metadata, optionally with a transcript (Whisper) and an email.
Everything is set up and used in the **Recording** tab of telrise.

> In Germany, calls may only be recorded with the consent of everyone involved (section 201 of the German Criminal Code, StGB).

## Ports on the Docker host

| Port | Purpose |
|---|---|
| UDP/TCP 5070 | SIP from the router (accepted only from `CME_HOST`) |
| UDP 10100–10139 | Audio (2 ports per call, i.e. 20 simultaneous calls) |

## What telrise configures on the router

The descriptions are created in German, as shown here.

```
voice class codec 8999                     ! codecs the recorder understands
 codec preference 1 g711alaw
 codec preference 2 g711ulaw
 codec preference 3 g722-64
voice class uri 8999 sip                   ! recognise calls from Asterisk
 host ipv4:<VM_HOST_IP>
dial-peer voice 8190 voip                  ! to the recorder
 description Aufzeichnung (telrise-recorder)
 destination-pattern 89990001
 session protocol sipv2
 session target ipv4:<VM_HOST_IP>:5070
 session transport udp
 voice-class codec 8999
dial-peer voice 8191 voip                  ! do not record calls from Asterisk (IVR, announcement) twice
 description Von Asterisk (telrise)
 incoming uri via 8999
dial-peer voice 8192 voip                  ! only with announcement: <prefix>T -> Asterisk
 description Aufzeichnungshinweis (Asterisk)
 destination-pattern 8199T
 session target ipv4:<VM_HOST_IP>:5060
media profile recorder 8999
 media-type audio
 media-recording 8190
media class 8999
 recorder profile 8999 siprec
dial-peer voice 2 voip                     ! the selected dial peers to the provider
 media-class 8999
```

The numbers (tags) can differ if they are already in use.

## Announcement before incoming calls

For callers to hear the notice, the incoming call has to go to Asterisk first. Change the translation rule for incoming calls
so that `8199` is placed in front of the internal number (e.g. `/^\+49301234567\(..\)$/` → `/8199\1/`). The router sends
`8199…` to Asterisk, Asterisk plays the announcement as early media (the call has not been answered yet) and then calls the
number after it.

## Operation without CME (inbox)

With `ANLAGE=asterisk`, Asterisk does the recording itself (MixMonitor) and puts finished files into the inbox (`EINGANG`,
default `/eingang`, volume `aufnahmen`). The recorder processes them like SIPREC (MP3, JSON, transcript, email) and empties the
inbox. Without `HOST_IP` only this part runs.

For each call, with an ID in the format `YYYYMMDD-HHMMSS-xxxxxx`:

| File | Content |
|---|---|
| `<id>.sln16` | Stereo, s16le, 16 kHz, interleaved: channel 0 = external (from the trunk), channel 1 = internal. Mono for conferences. |
| `<id>-r.sln16`, `<id>-t.sln16` | One mono file per side: `-r` external, `-t` internal. This is how the phone system writes it (MixMonitor `r()`/`t()`; Asterisk 20.6 does not know the option `D`) |
| `<id>.wav` | Conference (`richtung` is `conf`), mono, otherwise like `.sln16` |
| `<id>.fertig` | JSON from Asterisk, arrives last: `{"richtung":"in|out|conf","leitung":"3","intern":"21","extern":"+4930…","format":"D|rt|mono"}` |
| `<id>.info.json` | optional, from telrise, takes precedence: `{"direction","internal","external","parties":[{"number","name"}],"channels":[…],"events":[[sec, on/off]…],"start":epoch}` |

Without `info.json` the recorder waits up to 5 s after `.fertig`, then uses the details from `.fertig`. In the MP3, internal is
on the left and external on the right. Calls shorter than `min_secs` are dropped. An ID is processed only once (a second
`.fertig` after that is discarded); the recorder deletes leftovers without `.fertig` after 24 hours. `.status.json` reports
`"eingang": true` if the folder exists.

## Checking

```
show call active voice brief          ! one additional leg to the recorder per recorded call
show voip recmsp session              ! recordings in progress
debug ccsip messages                  ! INVITE to <VM_HOST_IP>:5070 with multipart/mixed (SDP + metadata)
```

At the bottom of the Recording tab, telrise shows the recorder's log.

## Files

- Volume `recordings`: `<id>.mp3`, `<id>.json`, `.status.json` (sign of life for telrise)
- Settings: `telrise-recording.json` in the volume `vm-config` (written by telrise)
