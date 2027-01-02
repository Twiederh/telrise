[Deutsch](README.md) · **English**

# Telrise – phone system

Telrise is a self-contained SIP phone system for small and medium-sized businesses. It runs in Docker on a Linux server
and is configured entirely through the web interface, in English or German.

| Part | Purpose |
|---|---|
| **Server** | Phone system with web interface: Kamailio (registrar, proxy, TLS), Asterisk (dial plan, voicemail, menus, conferences, fax), rtpengine (media, SRTP), push relay, Traefik and a service agent for updates and backups |
| **Proxy** | Kamailio proxy over WireGuard: as a **site proxy** for phones and a Fritz!Box at a second site, or as an **edge proxy** on a server with a static IP in front of the phone system (trunks, apps on the road, emergency operation) |
| **Softphone** | Telrise Softphone for iPhone/iPad (CallKit, push), Mac (menu bar), Windows and Android, see [`softphone/`](softphone/README.en.md) |

## Features

- **Extensions, groups, devices:** internal numbers, a dedicated phone number (E.164) per extension, groups, several
  devices per number, hold and take over between all devices of a number (`*8`), call pickup (`**<number>`), optional
  outside-line prefix 0.
- **Trunks:** SIP providers, SIP trunks (accounts with many phone numbers), Fritz!Box or other phone systems; limits per
  trunk (minutes per day, simultaneous calls, international calls only if enabled), an emergency trunk per site. 110 and
  112 are exempt from all limits.
- **Voicemail** with email and transcript, **IVR menus** with keys and speech recognition, **conference rooms**,
  **music on hold and queues**, **call forwarding**, **calling permissions**.
- **Recording** of selected trunks and conference rooms (stereo MP3, transcript, email).
- **Fax** (received as PDF by email, sent from the user page, T.38), and a [fax API](docs/fax-api.en.md)
  for your own programs; example: the scanner app [DR-Scan](beispiele/dr-scan/README.en.md) for the Mac.
- **AI receptionist:** answers calls, asks whom the caller wants to speak to and transfers the call.
- **AI assistant:** answers one person's calls with their own greeting, connects the caller, forwards to the mobile or takes a message. It can also connect to additional people, e.g. from the manager to their secretary.
- **Assistants (manager and secretary):** people, the AI assistant or both answer calls for an extension, selected numbers ring straight through.
- **Busy status** and **chat** (including groups) in the apps, calendars (ICS/CalDAV) shown as "in a meeting".
- **Addresses** (`name@domain`): calls to and from other SIP domains, with rules for which domains are allowed; chat with
  external XMPP addresses through the edge proxy.
- **Cisco desk phones** (88xx, 69xx, ATA; 88xx in the home office over [VPN](docs/cisco-vpn.en.md)): provisioning over TFTP/HTTP, firmware, language, templates, softkeys, BLF keys,
  line status, TLS and SRTP.
- **Jitsi rooms** via Jigasi.
- **Users from Active Directory**, optionally with an extension, softphone and QR code by email set up automatically for the members of an AD group, sign-in with AD password, Windows sign-in without a password (Kerberos, [guide](docs/windows-anmeldung.en.md) for Windows Server and Samba) or Pocket ID (OIDC), second factor for administration from outside.
- **Redundancy** with a second server (the main server shows the command for it on the Redundancy tab), **SIP trace** in the browser, **fail2ban** for SIP and web.
- **MCP server:** AI assistants such as Claude can query or change the phone system with a key of their own (Settings tab).
- **Plugins and language packs:** features for special cases and further languages as a ZIP, uploaded in the Modules tab and turned on and off without a restart; the **door opener** through Home Assistant is included as a plugin. [Guide](docs/plugins.en.md), also for writing your own plugins.

## Installation

One command sets up the phone system on an empty server:

```
curl -fsSL https://raw.githubusercontent.com/Twiederh/telrise/main/installation/install.sh | sudo bash
```

The script speaks English unless the server is set to German; choose the language with `… | sudo bash -s -- --sprache en`
(or `de`).

**Without an existing Linux:** An [installation ISO](https://github.com/Twiederh/telrise/releases/latest) with Debian 13, Docker and all images sets up the server or a proxy on an
empty computer; the server even without internet: [guide](installation/iso/README.en.md).

**Requirements:** Debian 12 or 13, Ubuntu 22.04 or 24.04, x86-64, at least 2 GB RAM, 10 GB free under `/opt`. The script
rejects the distribution's Docker (`docker.io`) without Compose v2, Snap Docker and `podman-docker`, and tells you what to
remove. If Docker is missing, it installs Docker CE from the official repository.

**With AI assistance:** The skill `.claude/skills/telrise-anlage-installieren/` (in German) guides Claude Code through the
preliminary check, `install.sh`, the setup wizard, proxies and troubleshooting. In a cloned repository Claude Code loads it
by itself; otherwise run this on the computer with Claude Code:
```
mkdir -p ~/.claude/skills/telrise-anlage-installieren/scripts && cd ~/.claude/skills/telrise-anlage-installieren && curl -fsSLO https://raw.githubusercontent.com/Twiederh/telrise/main/.claude/skills/telrise-anlage-installieren/SKILL.md && curl -fsSL -o scripts/vorpruefung.sh https://raw.githubusercontent.com/Twiederh/telrise/main/.claude/skills/telrise-anlage-installieren/scripts/vorpruefung.sh
```
Then tell Claude Code: "Install the Telrise server on this server" (or on another one via SSH).

**What the script does:**
1. Checks system, disk space and ports. If a port is in use, it names the process and stops: TCP 80, 443, 5060, 5061,
   5062, 8080 (or `WEB_PORT`), 8091, 8092; UDP 5060, 5062, 5064, 5066, 5067, 5068, 5074, 5080; 40000–40399. Within the LAN
   the server also uses UDP 42000–43999 for voice and video (not checked, only relevant for firewalls between phones and
   server).
2. Picks the latest state of `main` for which all images exist (tag = commit SHA, never `latest`).
3. Creates `/opt/telrise` (`TELRISE_ZIEL` changes the location): `docker-compose.yml`, `.env` (random secrets, mode 0600),
   `version`.
4. Pulls the images, stores the one-time password and starts the stack (project `telrise`, containers `telrise-*`).
   It waits up to 5 minutes for `/healthz`.

**First sign-in:** At the end the script prints the address (`http://<server IP>:8080`; for a public address the SSH tunnel
instead), a **setup link** and the one-time password. Open the link in the browser and set a password of your own (at least
10 characters). It is valid for 24 hours and only until you have set your own password. To create a new one:
```
sudo docker exec telrise-web python auth.py --einrichtungslink en
```
Without the link, sign in as `admin` with the one-time password. Both are also in the log `/var/log/telrise-install.log`
(mode 0600); delete the log after the first sign-in.

**The administration does not belong on the open internet.** Keep port 8080 blocked in the firewall. On a server with a
public address, use an SSH tunnel: `ssh -L 8080:<HOST_IP>:8080 <user>@<server>`, then `http://localhost:8080`.

### Setup wizard

After you set your own password, the system opens `/einrichtung` and first asks whether this is the first Telrise server. For
the second one, the key from the first is enough (see [Second server](#second-server)). Below that it lists which information
is needed: only the domain and server name, the credentials from your phone provider and the numbers are required, everything else is optional. Each step
turns green as soon as it is filled in, and can be skipped and completed later in the **Setup** tab:
1. **Domain, name and certificate:** your domain (`example.de`, also the devices' SIP domain) and the name of this server
   (`telefon.example.de`). Phones and apps get the name instead of the IP address once it points to the server in your
   network's DNS. Plus a certificate from Let's Encrypt (via port 80 or a DNS provider). Kamailio then also
   listens on TCP 5060, TLS 5061 and UDP 5067.
2. **Connection to the outside:** trunk to a provider, or internal calls only. The first trunk also carries emergency calls.
3. **Active Directory** (only if needed): import users from the AD, with a preview. If the AD has a certificate from your
   own authority, provide that authority's certificate as a file (`.crt`, `.cer`, `.pem`).
4. **Numbers and users:** extensions, phone numbers, users. When you select a user from the AD, name and phone number come
   along; the internal number is derived from a pattern (`XXX` turns …4191286 into 286).
5. **Modules:** voicemail, IVR menu, conferences, phone book, fax, Jitsi, chat; speech recognition, recording, transcripts,
   AI receptionist and Cisco phones run as separate containers.
6. **Push:** your own APNs key, or the address and key of a central push service (without push, iPhones do not ring in the
   background).
7. **Email:** mailbox for voice messages, QR codes and notifications, with a test email. If the mail server has no publicly
   valid certificate, the test email shows it, and you can trust it or your own certificate authority.
8. **Test call:** create a device or app (QR code) and dial `*43`: you hear yourself. `*43` remains available as an echo
   test on every device.

Afterwards the **Setup** tab shows the state of every item (certificate, DNS, ports, trunk, emergency calls, push, email,
agent, disk space).

### Second server

A second server takes over when the first one fails. On the first server, open the **Redundancy** tab and create a key. Then
either run the command shown there on the second server (`install.sh --hauptserver … --code …`, which also installs it if
needed), or choose “No, there already is one” in the second server's wizard and enter the key. Both need the same version. The
second server's settings are replaced; afterwards the first server's password applies there as well.

SIP domain, mail server, push service, modules and certificate details are set on the first server only, the second one picks
them up. For its own certificate, enter the “Name of the second server” in the Settings tab of the first server (or its name on the second one, the credentials come from the first).

Paired proxies and sites with an “Address of the proxy” move along when the servers switch: the active server always sets up the
tunnel, nothing has to be configured on the proxy. Apps on the move, calls to addresses, webinars, Outlook and lines at the proxy
therefore also run through the second server. Sites without that address connect to the first server themselves and go into
emergency operation if it fails. Anything in your own network that points to the first server only (devices that know
just one server, port forwardings) switches only with a shared address.

Shared address (Redundancy tab, off by default): a third, free IP address in the network of the two servers that the active
server always holds. Enter it on the main server, ideally with a separate name that points to it in DNS, and switch browsers,
door stations and port forwardings to it. The router must not hand it out by DHCP, and with virtual machines the host must allow
several addresses per machine.

### Access, certificate and ports

- `/client/v1/` (the apps) is reachable from anywhere through Traefik; the administration only from `VERWALTUNG_NETZE`
  (default: private networks) and from the server's own address. Administration from outside requires a certificate, a second
  factor (TOTP) and the password, and is enabled in the "Sign-in and access" card.
- Behind a router, forward TCP 80, 443 (web, certificate, apps), TCP 5060, 5061 and UDP 5060 → 5067 (SIP from outside),
  UDP 40000–40399 (media; not 42000–43999, which are for the LAN only). If the name does not resolve to the public address,
  set the public IP in the "Server and network" card.
- All installation settings (network, email, administration networks, push service, sites) are made in the web interface,
  not in `.env`.

### Updates and backups

Phone system tab, "Services and updates" card: version, newer states of `main`, services (restart, log), backups.
- "Update to this version" creates a backup first, then installs the new images and checks `/healthz`. If the phone system
  is not healthy within 5 minutes, it returns to the old version by itself.
- "Roll back to the previous version" restores the backup made before the update; anything changed since then is lost.
- Backups are stored in `/opt/telrise/sicherungen/` (root only, they contain all secrets). You can also create, download and
  upload them manually.
- With two servers, select the server at the top of the card; update, backup and restart then work for both from either one.
- An update ends calls in progress.

### Support access

At the very bottom of the "Services and updates" tab an administrator opens remote access with **Support**: the phone system
establishes a WireGuard tunnel to the support server and shows a six-digit support ID. With it, support uses the web interface
in the browser like an administrator. While access is open, "Remote access active" is shown at the top, where it can be ended
at any time. It ends after 30 minutes if unused, otherwise after 4 hours at most. Only outgoing TCP 443 and UDP 51821 are
needed. `support-zentrale/docker-compose.yml` sets up your own support server (address in `.env`: `SUPPORT_URL`, `aus` turns
the feature off).

In the "Support tickets" tab you write tickets to support, optionally with screenshots and service logs, and read the replies
there. The phone system registers once for this, and support approves it. Telrise masks passwords and keys in the logs, but not
phone numbers and names.

**Running it again:** `install.sh` can be started again at any time. It repairs and completes the installation but changes
neither secrets nor data.

## Proxies

Both kinds are paired in the web interface: create the site, choose **Pair** and run the displayed command unchanged on the
proxy server. The code is valid for 30 minutes and only once.

- **Site proxy** (`install.sh --standort …`, folder `/opt/telrise-standort`): phones and a Fritz!Box at a second site connect
  to the phone system over WireGuard. If the tunnel fails, internal calls, emergency calls and calls through the local
  Fritz!Box keep working. Emergency calls then need an emergency trunk at that site. Phones use the LAN address of the proxy as
  SIP server (port 5060). Cisco phones fetch their settings themselves if DHCP option 150 at the site points to the proxy.
- **Edge proxy** (`install.sh --rand …`, folder `/opt/telrise-rand`, or as the Portainer stack
  `installation/docker-compose.rand.portainer.yml` behind an existing Traefik): a server with a static IP in front of the
  phone system. Trunks, apps on the road and address calls go through it; the phone system establishes the tunnel. It updates
  itself to the version of the phone system. Two edge proxies can take over for each other.

## Push for iPhones

iPhones ring in the background only through Apple's push service (APNs). Either upload your own APNs key in the Settings tab
or enter a key for a central push service (`push-zentrale/`). The phone system encrypts the caller's name and number for each
device (AES-256-GCM); the central service cannot see them.

## Version

The version is stored in the file `VERSION` (currently `1.5.0`) and applies to all parts:

- **Server and proxy:** the workflow passes it to the images as `TELRISE_VERSION` (label
  `org.opencontainers.image.version`). The web interface shows it in the header, `/api/meta` and `/client/v1/info` return it
  in the field `version`. Images are still tagged with the commit SHA, and updates go by SHA.
- **Softphone iOS/Mac:** `MARKETING_VERSION` from `softphone/Konfiguration.xcconfig` (`build.command` reads it from
  `VERSION`), build number = number of commits.
- **Android:** `versionName` = `VERSION` plus number of commits, `versionCode` = number of commits.
- **Windows:** version info in `softphone/windows/res/app.rc` (adjust manually).

For a new version, change `VERSION`, `TELRISE_VERSION` in `softphone/Konfiguration.xcconfig`, and `app.rc`.

**Your own copy (fork):** enable Actions in the fork and push once; the images end up under `ghcr.io/<account>/telrise-…`.
Set the packages to **Public** and put `TELRISE_REPO=<account>/<repo>` and `IMAGE_PREFIX=ghcr.io/<account>` into `.env`.

## Development and tests

```
tests/run.sh                  # Python tests in a container
tests/anlage/los.sh           # test system with test phones, a simulated provider and proxies (single ones: los.sh S4 A1)
tests/installation/los.sh     # install.sh and agent on an "empty server" in Docker
softphone/build.command       # apps for iOS and Mac
```

Source code, comments and commit messages are in German. How to add another language to the web interface:
[`tools/sprachen/`](tools/sprachen/README.en.md).

## Security

- The administration cannot be reached without signing in; until you set your own password, all requests except the sign-in
  are blocked.
- Sign-in uses a session cookie (HttpOnly, SameSite=Lax, over HTTPS also Secure). API calls that change something are only
  accepted as JSON (protection against CSRF).
- Devices register with Kamailio using digest authentication, apps from outside only over TLS; fail2ban blocks failed
  attempts from the internet.
- Passwords of trunks and calendars and all keys are stored encrypted in the database and never appear in the log.

## License

Telrise is released under the [MIT license](LICENSE) and may be used, modified and redistributed free of charge. Third-party
software that is included or downloaded during the build (e.g. Asterisk, Kamailio, rtpengine, baresip, libg722) keeps its own
license.
List: [DRITTSOFTWARE.md](DRITTSOFTWARE.md).

## Installation and support as a service

Telrise and all updates are free. If you would like help with your own system, you can book planning, installation and support as a
separate, paid service from [Thomas Wiederhold Consulting](https://thowiecon.de/en/telrise-support.html).
