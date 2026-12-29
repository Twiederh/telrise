[Deutsch](README.md) · **English**

# telrise-asterisk – the phone system's Asterisk behind Kamailio

This image is the switching core of the phone system: dial plan, trunks to the outside, voicemail, voice menus, conference
rooms, queues, fax and recording. Devices do not register here but with Kamailio; for them Asterisk only knows the endpoint
`kamailio` and reaches the devices via `HOST_IP:5064`. Everything is set up and used in telrise; nothing is changed here by
hand.

Asterisk 22 (LTS) is built in the image from the official release archive (`bauen.sh`, version and
checksum as `ARG` in the `Dockerfile`), with only the modules that `etc-anlage/modules.conf` loads.
For a new version change both values; the checksum is next to the archive on GitHub
(`asterisk-<version>.sha256`). telrise checks daily whether severe security vulnerabilities have been
reported for the running version and sends the administrator an email (`cve_wache.py`).

## Environment

| Variable | Meaning |
|---|---|
| `HOST_IP` | Address of the server, used towards the outside in SIP and SDP. Required, otherwise the container waits |
| `AMI_SECRET` | Password for the connection telrise → Asterisk (AMI). Required, otherwise the container waits |
| `ARI_PASS` | Password of the ARI user `telrise` (AI receptionist); empty = no user |
| `SPRACHE_URL` | Speech recognition service for voice menus (default `ws://sprache:9091`) |
| `RTP_START`, `RTP_END` | Voice ports (default 40200–40379) |
| `LOCAL_NET` | own network; the default is the container's Docker network |
| `ASTERISK_NOFILE` | Limit for open files (default 65536) |

With any value other than `ANLAGE=asterisk`, Asterisk does not start: operation in front of a Cisco CME no longer exists.

## Ports

| Port | Purpose |
|---|---|
| UDP 5080 | SIP from and to Kamailio, only inside the Docker network |
| UDP 40200–40379 | Voice (RTP), published on `HOST_IP` |
| UDP 40380–40399 | Fax over T.38 (UDPTL), published on `HOST_IP` |
| TCP 5038 | AMI for telrise, only inside the Docker network |
| TCP 8088 | HTTP/ARI for telrise, only inside the Docker network |

## Files

- `etc-anlage/*.conf` – templates (in the image under `/opt/telrise`). On every start `entrypoint.sh` fills in `HOST_IP`,
  `AMI_SECRET`, `LOCAL_NET` and the voice ports and writes them to `/etc/asterisk`, plus `aeap.conf` and `ari.conf`. Asterisk
  loads modules one by one (`modules.conf`, `autoload=no`).
- `/etc/asterisk/telrise` (volume `config`) – what telrise writes: `extensions_anlage.conf`, `pjsip_anlage.conf`,
  `confbridge_anlage.conf`, `extensions_confwait.conf`, `mailboxes.conf`, `queues.conf`, `musiconhold.conf`, announcements in
  `sounds/`, music on hold in `moh/`. The start script creates missing files empty.
- `/var/spool/asterisk/voicemail` (volume `spool`) – messages, faxes in `fax/`
- `/var/lib/asterisk` (volume `asterisk`) – AstDB. On start only today's used minutes of the trunks are kept.
- `/var/spool/asterisk/aufnahme` (volume `aufnahmen`) – recordings for the recorder; `aufnahme-fertig` reports the end of a
  recording (see `recorder/README.en.md`)
- `vm-mail.py`, `fax-mail.py` – emails for voicemail and fax, texts in `sprachen/`
- `ansagen/` – voicemail announcements for each selectable voice

Asterisk runs with uid 10001 like telrise and the recorder. When stopping, the start script first hangs up all calls.

Troubleshooting: `docker exec -it telrise-asterisk asterisk -rvvv`, then for example `pjsip set logger on`,
`pjsip show registrations` or `voicemail show users`.
