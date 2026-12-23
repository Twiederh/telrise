[Deutsch](README.md) · **English**

# telrise-voicemail – Asterisk as voicemail for Cisco CME

The container only accepts calls from the CME router: forwarded calls go to the mailbox of the forwarding number, calls to the
voicemail number open the caller's own mailbox. Asterisk reports new messages to the router by SIP NOTIFY (unsolicited MWI),
and the phones then show the lamp or envelope icon. The prompts are in German.

Everything is set up and used in the **Voicemail** tab of telrise.

## Variables in the Portainer stack

| Variable | Example | Meaning |
|---|---|---|
| `VM_HOST_IP` | `192.168.20.20` | IP of the Docker host; the router sends the calls there |
| `VM_AMI_SECRET` | (long, random) | Password for the connection telrise → Asterisk |
| `CME_HOST` | `192.168.20.4` | already set; Asterisk accepts calls only from there |

**UDP 5060** and **UDP 10000–10049** must be free on the Docker host.

## What telrise configures on the router

```
sip-ua
 mwi-server ipv4:<VM_HOST_IP> expires 3600 port 5060 transport udp unsolicited
voice register global
 voicemail 8000
dial-peer voice 8000 voip
 description Voicemail (Asterisk)
 destination-pattern 8000
 session protocol sipv2
 session target ipv4:<VM_HOST_IP>:5060
 dtmf-relay rtp-nte
 codec g711alaw
voice register dn <n>          ! for each mailbox
 mwi
 call-forward b2bua noan 8000 timeout 20
 call-forward b2bua busy 8000
```

The router also needs `allow-connections sip to sip` under `voice service voip`.

## Files

- `etc/*.conf` – templates, the start script fills in IPs and password
- Volume `vm-config` (`/etc/asterisk/telrise`) – mailboxes etc., written by telrise
- Volume `vm-spool` (`/var/spool/asterisk/voicemail`) – the messages (WAV)

Troubleshooting: `docker exec -it telrise-voicemail asterisk -rvvv`, then for example `pjsip set logger on` or
`voicemail show users`.
