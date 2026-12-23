[Deutsch](README.md) · **English**

# Load test of the phone system without CME

`tests/last/los.sh` starts Kamailio, rtpengine, Asterisk and telrise like the test system and puts load on them with simulated
desk phones (UDP, digest, BLF subscriptions, real RTP with G.711). Usage and variables are described at the top of `los.sh`.

    tests/last/los.sh                                                    # port ranges as shipped
    VIDEO=1 STUFEN="10 12 13" tests/last/los.sh
    EXTERN=100 STUFEN="40 44 46" tests/last/los.sh                       # only calls to the simulated provider
    GROSS=1 TELEFONE=500 BLF=10 STUFEN="50 150 250" tests/last/los.sh

"Silent": rtpengine had no ports left. Kamailio then still puts the call through and gives the phone Asterisk's address in the
Docker network, which cannot be reached from the LAN.

## On a real server (23 December 2026)

`server.sh` temporarily replaces the phone system on the standby server with an empty one using the same images; `fern.sh`
generates the load from another computer. Server: Intel Core i7-8700, WD Red SSDs, 96 GB, LXC container with 2 cores and 4 GB;
generator: LXC container with 1 core on another host. Between two runs: `server.sh neu`. Commit f90442a.

| Run (standard installation) | Result |
|---|---|
| 100 desk phones, internal or outgoing | 45 calls, the 46th is rejected (488); Asterisk 25 %, rtpengine 40 % of one core |
| 60 desk phones offering video | 22 calls, the 23rd is rejected (603) |
| 100 softphones (TCP, SRTP, event connection) | 45 calls, web interface 95 % within 0.6 s |
| 300 desk phones, 5 BLF each | 1500 subscriptions and 45 calls without errors |
| 200 desk phones, 10 BLF each | 56 of 2000 subscriptions without a reply |
| 300 desk phones, 10 BLF each | 781 of 3000 subscriptions without a reply, 45 calls without errors |
| 150 desk phones (5 BLF), 100 softphones | 45 calls without errors, BLF up to 3.2 s, "ringing" no longer arrived for 33 of 75 |
| 150 desk phones (5 BLF), 150 softphones | 45 calls without errors, `/healthz` takes 22–24 s: all 128 waitress threads are waiting |
| Asterisk with RTP 40400–41199, 300 desk phones | 150 calls without errors, limit not reached |

- BLF: telrise uses one full core while registering subscriptions; the effort per subscription grows with their number (50 new
  subscriptions per second).
- If both phones disappeared during a call, the call stayed in Asterisk and kept its ports; after 45 such calls the phone system
  rejected every call with 488. Since then telrise ends calls in which nobody sends audio any more after 5 minutes
  (`halten.Stumm`, test S32).

## After the change of 23 December 2026 (Mac with Docker Desktop)

rtpengine in the LAN on 42000–43999 (from outside still 40000–40199), Kamailio with 512 MB of shared memory:

| Run | Result |
|---|---|
| Ports as shipped, internal, audio | 45 calls, the 46th is rejected (488, Asterisk's RTP ports) |
| same, offering video | 22 calls, the 23rd is rejected (603) |
| 300 phones, 10 BLF each | 3000 subscriptions without errors, 40 calls without errors, no crash (crashed before) |

## Results before the change (23 December 2026)

"Large ports": rtpengine 20000–29999, Asterisk 30000–39999 (`GROSS=1`), `SHM_MB` as stated.

Mac with Docker Desktop (8 cores, 8 GB), generator on the same computer, commits 80418e3/03d09e2.

| Run | Result |
|---|---|
| Ports as shipped, internal, audio | 25 calls, silent from the 26th |
| same, offering video | 12 calls, silent from the 13th |
| same, outgoing only | 45 calls, then 488 (Asterisk's RTP ports) |
| 200 phones, 5 or 10 BLF each, large ports, 64 MB | 95 calls without errors, Kamailio up to 45 MB |
| 300 phones, 10 BLF each, large ports, 64 MB | Kamailio crashes (shared memory full) |
| 500 phones, 10 BLF each, large ports, 512 MB | 250 calls without errors, 6 % of the BLF subscriptions without a reply |
| 1000 phones, 5 BLF each, large ports, 512 MB | 400 calls with clean audio, 13 % of the BLF subscriptions without a reply, ringing delayed by up to 1 s, BLF by up to 3.6 s |

- Kamailio needs around 10 KB of shared memory per BLF subscription; the default is 64 MB (`-m` is not set).
- Creating an extension takes longer the more extensions there are: 7 ms with 50, 174 ms with 500; 1000 take just over 4 minutes.
- CPU figures apply to this computer only. With 400 calls, Asterisk and rtpengine needed about one core each.

## Not tested

Real phones and trunks, continuous operation for hours (renewing subscriptions), hold/take over under load, G.722 with
transcoding, recording, Cisco phones over TCP or TLS, restart under load, video with actual pictures.
