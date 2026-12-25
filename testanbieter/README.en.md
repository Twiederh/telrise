# Test provider for Telrise

A small SIP provider for testing: accounts with phone numbers, registration, echo with audio and video, calls to addresses.
**Nothing reaches the real telephone network.** The German regulator reserves the numbers `+49 69 90009-000` to `-999` for film and
television, they belong to nobody.

## Install and remove

Linux with Docker (the script asks if it is missing). In use: UDP/TCP 5060, TCP 5061, UDP 30000–30199, internally 5070, 2233 and 30200–30399.

```bash
curl -fsSL https://raw.githubusercontent.com/Twiederh/telrise/main/testanbieter/install.sh | sudo bash
```

With a name (needed for calls to `echo@<name>`, the name must point to the server in DNS):

```bash
curl -fsSL https://raw.githubusercontent.com/Twiederh/telrise/main/testanbieter/install.sh | sudo DOMAIN=test.example.com bash
```

Users, passwords and numbers are printed at the end. Show them again with `| sudo bash -s -- --zeigen`. Remove everything, including
containers, images, accounts and `/opt/telrise-testanbieter`:

```bash
curl -fsSL https://raw.githubusercontent.com/Twiederh/telrise/main/testanbieter/install.sh | sudo bash -s -- --remove
```

Docker itself stays, and so do images that were there before.

## Create the line in Telrise

Type "Provider", server = name or address of the test provider, user `konto1`, password from the output, UDP, TCP or TLS, numbers
`+496990009100` to `…109`, "multiple registrations allowed" on. Each account has ten numbers, konto2 `…200` to `…209` and so on.

| Number | Address | |
|---|---|---|
| `+496990009000` | `echo@<name>` | echo with audio and video |
| `+496990009001` | `nummer@<name>` | reads out the number the provider sees for the caller |
| `+496990009002` | `rueckruf@<name>` | hangs up and calls back after 5 s, then echo (accounts only) |
| `+496990009003` | `besetzt@<name>` | busy |
| `+496990009004` | `klingelt@<name>` | only rings |

- The accounts' numbers reach each other, also as `069 90009…` and `90009…`. Everything else: 404.
- **Multiple registrations:** every registration of an account rings, with the same Call-ID as with real providers. `konto4` accepts only
  one, the latest wins (for the main site as fallback).
- **Caller ID:** only numbers of the own account, from P-Asserted-Identity, P-Preferred-Identity or From. Otherwise the main number is used.
- **Addresses without an account:** `echo@…` and the other services always. Over TLS, `konto1@…` and the accounts' numbers ring as well.
- It works behind NAT without port forwarding, the provider answers to where the packets come from.

> **Emergency calls:** The test provider rejects 110 and 112 (503). Telrise then takes the next line, so a real emergency call does not get
> stuck at the echo. Never dial 110 or 112 for testing: **the real emergency services will answer.**
>
> For short numbers without an area code, use the German public service number **115**. Here it reaches an announcement of your own number
> with echo, and it is harmless on a real line too. It does not test the emergency line and its fallback: 115 uses the line of the extension.
>
> `NOTRUF=1` accepts 110 and 112 like 115. Only for a system without a single real line that nobody really uses for calls.

## Settings

As a variable before `bash`, they are kept in `/opt/telrise-testanbieter/.env`; set empty = back to the default.

| Variable | Default | |
|---|---|---|
| `DOMAIN` | – | name for addresses |
| `HOST_IP` | address of the default route | |
| `OEFFENTLICHE_IP` | – | public address, behind a router with port forwarding |
| `KONTEN` | 4 | accounts, 1 to 9 |
| `EINFACH` | 4 | accounts with a single registration, e.g. `3,4` |
| `NOTRUF` | 0 | 1 = accept 110 and 112, see above |
| `FORMAT` | `plus` | numbers sent to the system: `plus`, `00` or `ohneplus` (no plus) |
| `KREIS`, `VORWAHL` | `+496990009`, `69` | other number range and area code |
| `SIP_PORT`, `TLS_PORT` | 5060, 5061 | choose others on a server that runs Telrise |

Own certificate: put `fullchain.pem` and `privkey.pem` into `/opt/telrise-testanbieter/daten/zert/` and run the script again.

On the internet, run it only for the duration of a test: the echo service accepts every call (10 min at most, 20 at a time).

Test without installing: `./test.sh` (Docker).
