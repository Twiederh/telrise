# Fremde Software / Third-party software

Der eigene Code von Telrise steht unter der [MIT-Lizenz](LICENSE). Die folgenden Komponenten behalten ihre eigene Lizenz; für die
fertigen Container-Images und Apps gelten deshalb auch deren Bedingungen. Insbesondere lädt die Weboberfläche `piper-tts`
(GPL-3.0-or-later) als Python-Modul: Wer das Image `telrise` weitergibt, muss für das Gesamtwerk die GPL-3.0 beachten.

Telrise's own code is released under the [MIT license](LICENSE). The components below keep their own licenses, so their terms also
apply to the finished container images and apps. In particular, the web interface loads `piper-tts` (GPL-3.0-or-later) as a Python
module: anyone redistributing the `telrise` image must comply with the GPL-3.0 for the combined work.

Die Liste nennt die direkten Abhängigkeiten, nicht jedes Paket der Linux-Distributionen; deren Lizenztexte liegen in den Images unter
`/usr/share/doc/*/copyright`. Genaue Python-Versionen: [`requirements.lock`](requirements.lock),
[`push-relay/requirements.lock`](push-relay/requirements.lock). /
The list covers direct dependencies, not every package of the Linux distributions.

## Server (Images)

| Komponente | Lizenz |
|---|---|
| [Asterisk](https://www.asterisk.org) | GPL-2.0 |
| [Kamailio](https://www.kamailio.org) | GPL-2.0-or-later |
| [rtpengine](https://github.com/sipwise/rtpengine) | GPL-3.0 |
| [Traefik](https://github.com/traefik/traefik) | MIT |
| [lego (ACME)](https://github.com/go-acme/lego) | MIT |
| [WireGuard-Werkzeuge / tools (wireguard-tools, Debian-Paket)](https://www.wireguard.com) | GPL-2.0 |
| [OpenConnect VPN Server, ocserv (VPN für Cisco-Telefone / VPN for Cisco phones, Debian-Paket)](https://ocserv.openconnect-vpn.net) | GPL-2.0-or-later |
| [Prosody (Chat)](https://prosody.im) | MIT |
| [whisper-asr-webservice (Abschrift / transcription)](https://github.com/ahmetoner/whisper-asr-webservice) | MIT |
| [FFmpeg (Debian-Paket)](https://ffmpeg.org) | GPL-2.0-or-later |
| [Ghostscript (Debian-Paket)](https://ghostscript.com) | AGPL-3.0 |
| [GStreamer und Plugins](https://gstreamer.freedesktop.org) | LGPL-2.1-or-later |
| [x264 (über GStreamer)](https://www.videolan.org/developers/x264.html) | GPL-2.0-or-later |
| [SpanDSP (Fax)](https://github.com/freeswitch/spandsp) | LGPL-2.1 |
| [Asterisk-Ansagen Deutsch / German prompts (asterisksounds.org)](https://web.archive.org/web/20210522092455/https://www.asterisksounds.org/) | CC BY-SA 3.0 |

## Python-Pakete (direkte Abhängigkeiten / direct dependencies)

| Komponente | Lizenz |
|---|---|
| [piper-tts](https://github.com/OHF-Voice/piper1-gpl) | GPL-3.0-or-later |
| [recurring-ical-events](https://pypi.org/project/recurring-ical-events/) | LGPL-3.0-or-later |
| [ldap3](https://pypi.org/project/ldap3/) | LGPL-3.0 |
| [Flask](https://pypi.org/project/Flask/) | BSD-3-Clause |
| [paramiko](https://pypi.org/project/paramiko/) | LGPL-2.1 |
| [waitress](https://pypi.org/project/waitress/) | ZPL-2.1 |
| [Authlib](https://pypi.org/project/Authlib/) | BSD-3-Clause |
| [requests](https://pypi.org/project/requests/) | Apache-2.0 |
| [pillow](https://pypi.org/project/pillow/) | MIT-CMU |
| [segno](https://pypi.org/project/segno/) | BSD-3-Clause |
| [cryptography](https://pypi.org/project/cryptography/) | Apache-2.0 OR BSD-3-Clause |
| [vosk](https://pypi.org/project/vosk/) | Apache-2.0 |
| [websockets](https://pypi.org/project/websockets/) | BSD-3-Clause |
| [pipecat-ai](https://pypi.org/project/pipecat-ai/) | BSD-2-Clause |
| [uvicorn](https://pypi.org/project/uvicorn/) | BSD-3-Clause |
| [icalendar](https://pypi.org/project/icalendar/) | BSD-2-Clause |
| [tzdata](https://pypi.org/project/tzdata/) | Apache-2.0 |
| [smbprotocol](https://pypi.org/project/smbprotocol/) | MIT |
| [anthropic](https://pypi.org/project/anthropic/) | Apache-2.0 |
| [aiohttp (Push-Dienst / push service)](https://pypi.org/project/aiohttp/) | Apache-2.0 AND MIT |
| [httpx (Push-Dienst / push service)](https://pypi.org/project/httpx/) | BSD-3-Clause |
| [PyJWT (Push-Dienst / push service)](https://pypi.org/project/PyJWT/) | MIT |

## Softphone (iOS, Mac, Windows, Android)

| Komponente | Lizenz |
|---|---|
| [baresip, re (angepasst, siehe softphone/third_party/patches)](https://github.com/baresip) | BSD-3-Clause |
| [Opus](https://github.com/xiph/opus) | BSD-3-Clause |
| [OpenSSL](https://github.com/openssl/openssl) | Apache-2.0 |
| [libg722](https://github.com/sippy/libg722) | gemeinfrei / CMU / BSD-2-Clause |
| [Mozilla-CA-Liste aus certifi / Mozilla CA certificates from certifi](https://github.com/certifi/python-certifi) | MPL-2.0 |
| [AndroidX, Jetpack Compose (Android)](https://developer.android.com/jetpack) | Apache-2.0 |
| [Kotlin, Kotlin Coroutines (Android)](https://kotlinlang.org) | Apache-2.0 |
| [Firebase Cloud Messaging (Android)](https://firebase.google.com) | Apache-2.0 |
| [Google Play services, ML Kit (Android)](https://developers.google.com/android/guides/overview) | Android SDK License, ML Kit Terms of Service |

Die vollständigen Lizenztexte stehen in den Apps unter „Open-Source-Lizenzen“, erzeugt mit `tools/lizenzen.py`. /
The full license texts are shown in the apps under “Open-source licenses”, generated with `tools/lizenzen.py`.
