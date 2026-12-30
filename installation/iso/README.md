# Installations-ISO für Telrise-Server und Proxy

[English](README.en.md)

Ein ISO für einen leeren Rechner oder eine VM: Debian 13 ohne Oberfläche, Docker und alle Images von Telrise. Die
Installation braucht kein Internet. Dasselbe ISO richtet den Server oder einen Proxy (Rand oder Standort) ein.

**Voraussetzungen:** x86-64, mindestens 2 GB RAM, 40 GB Festplatte empfohlen (nach der Installation müssen 10 GB frei sein),
BIOS oder UEFI, auch mit Secure Boot.

**Herunterladen:** [neuestes Release auf GitHub](https://github.com/Twiederh/telrise/releases/latest), zu jeder Version von Telrise eines.

## Installieren

1. ISO in die VM einlegen oder auf einen USB-Stick schreiben (Balena Etcher, Rufus im DD-Modus, `dd`).
2. Im Startmenü „Server installieren“ oder „Proxy installieren“ wählen, deutsch oder englisch.
3. Der Debian-Installer fragt nach Rechnername, Benutzer, Kennwort und Festplatte. **Die gewählte Festplatte wird gelöscht**,
   das bestätigt man selbst. Beim Server fragt er auch nach einer festen IP-Adresse, der Proxy nimmt DHCP, wenn es eines gibt.
4. Nach dem Neustart lädt der Server die Images und richtet Telrise ein, das dauert einige Minuten.

**Server:** Danach stehen am Bildschirm die Adresse der Verwaltung, der Benutzer `admin` und das Einmal-Passwort. Ein
zweiter Server für die Redundanz wird genauso installiert und dann im Einrichtungsassistenten gekoppelt.

**Proxy:** Per SSH mit dem angelegten Benutzer anmelden und den Befehl aus der Zentrale ausführen (Tab Proxy bzw. Karte
Standorte). Der Befehl selbst und das Koppeln brauchen eine Verbindung zu GitHub und zur Zentrale.

Scheitert die Einrichtung: `sudo journalctl -u telrise-erststart`, danach `sudo telrise-erststart`.

## Updates von Debian

- Das ISO enthält die Pakete vom Tag, an dem es gebaut wurde, auch einen neueren Kernel als das Debian-ISO.
- Beim ersten Start holt der Server die Updates, die es seitdem gab, falls er das Internet erreicht. Braucht der neue
  Kernel einen Neustart, macht er ihn gleich und richtet danach Telrise ein.
- Im Betrieb kommen Updates von Debian täglich von selbst (`unattended-upgrades`). Ist ein Neustart nötig, prüft
  `telrise-neustart` nachts zwischen 2 und 5 Uhr und startet nur neu, wenn niemand telefoniert und kein Update von Telrise läuft;
  sonst wartet es bis zu zwei Stunden und versucht es in der nächsten Nacht wieder.
  Abschalten: `sudo systemctl disable --now telrise-neustart.timer`.
- Docker aktualisiert sich nicht von selbst, weil dabei die Anlage neu startet: `sudo apt update && sudo apt full-upgrade`.
- Telrise selbst aktualisiert man wie immer in der Verwaltung (Karte „Dienste und Updates“).

## Was nicht dabei ist

- Das Image für die Abschrift von Voicemails und Aufnahmen (whisper, 2,5 GB). Das Modul lädt es beim Einschalten aus dem Internet.
- Firmware für WLAN, Bluetooth und Nvidia-Karten: Der Server braucht ein Netzwerkkabel. Auch Compiler, Kernel-Header und
  Sprachausgabe aus dem Debian-ISO fehlen (Liste: `weglassen.txt`), nach der Installation lässt sich alles mit `apt` nachholen.

## ISO bauen

Braucht nur Docker, auch auf einem Mac mit Apple-Chip, und rund 8 GB Platz:

```
installation/iso/bauen.sh            # neuester Stand von main mit allen Images
installation/iso/bauen.sh <SHA>      # ein bestimmter Stand
```

Das Ergebnis liegt in `installation/iso/build/`, mit SHA-256. Das Skript nimmt das aktuelle Netinst-ISO von Debian (Signatur
geprüft), Pakete von Debian und Docker (Signatur geprüft) und die Images aus der Registry. Der Startteil bleibt der von
Debian, deshalb geht Secure Boot. Für aktuelle Sicherheitsupdates von Zeit zu Zeit neu bauen.
