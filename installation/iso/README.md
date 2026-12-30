# Installations-ISO für Telrise-Server und Proxy

[English](README.en.md)

Ein ISO für einen leeren Rechner oder eine VM: Debian 13 ohne Oberfläche, Docker und alle Images von Telrise. Die
Installation braucht kein Internet. Dasselbe ISO richtet den Server oder einen Proxy (Rand oder Standort) ein.

**Voraussetzungen:** x86-64, mindestens 2 GB RAM, 40 GB Festplatte empfohlen (nach der Installation müssen 10 GB frei sein),
BIOS oder UEFI, auch mit Secure Boot. In Hyper-V (Generation 2) dafür unter „Sicherheit“ die Vorlage
„Microsoft UEFI-Zertifizierungsstelle“ wählen, mit der voreingestellten startet kein Linux.

**Herunterladen:** [neuestes Release auf GitHub](https://github.com/Twiederh/telrise/releases/latest), zu jeder Version von Telrise eines.

## Installieren

1. ISO in die VM einlegen oder auf einen USB-Stick schreiben (Balena Etcher, Rufus im DD-Modus, `dd`).
2. Im Startmenü „Server installieren“ oder „Proxy installieren“ wählen, deutsch oder englisch.
3. Der Debian-Installer fragt nach Rechnername und Festplatte. **Die gewählte Festplatte wird gelöscht**,
   das bestätigt man selbst. Beim Server fragt er auch nach einer festen IP-Adresse, der Proxy nimmt DHCP, wenn es eines gibt.
4. Nach dem Neustart lädt der Server die Images und richtet Telrise ein, das dauert einige Minuten.

**Server:** Danach stehen am Bildschirm die Adresse der Verwaltung, der Benutzer `admin` und das Einmal-Passwort. Ein
zweiter Server für die Redundanz wird genauso installiert und dann im Einrichtungsassistenten gekoppelt.

**Proxy:** In der Zentrale den Befehl erzeugen (Tab Proxy bzw. Karte Standorte) und am Bildschirm des Proxys die Taste `k`
drücken. Er nennt eine Adresse und eine PIN: Dort im Browser den Befehl einfügen, oder ihn am Bildschirm eintippen. Das Koppeln
braucht eine Verbindung zu GitHub und zur Zentrale.

Scheitert die Einrichtung, zeigt das Menü am Bildschirm das Protokoll (`p`) und versucht es erneut (`e`).

## Kommandozeile gesperrt

Ein Rechner vom ISO hat keine Anmeldung: kein SSH, kein Benutzer, root gesperrt, an jeder Konsole nur ein Menü, das Startmenü
lässt sich nicht bearbeiten, und der Hypervisor kann über den Gastagenten keine Befehle ausführen.

- **VM:** Der Installer richtet die passenden Gast-Werkzeuge ein: QEMU Guest Agent unter Proxmox und KVM, `open-vm-tools` unter
  VMware, die Dienste für Hyper-V. Herunterfahren, IP-Anzeige und Snapshots gehen damit, Gastbefehle und die Gastanpassung von
  vSphere sind gesperrt. Für VirtualBox und XenServer gibt es in Debian keine Pakete. Unter Proxmox muss der Agent in den
  Optionen der VM eingeschaltet sein.
- **Wartungsschlüssel:** steht nach der Installation am Bildschirm, bis man ihn mit `n` bestätigt. Bitte aufschreiben.
- **Befristeter Zugang am Server:** Verwaltung → Dienste und Updates → „Kommandozeile“, 30 Minuten bis 8 Stunden, nur für
  Administratoren und nur aus dem eigenen Netz. Telrise nennt Benutzer und Einmal-Kennwort für SSH und Bildschirm, auch für `sudo`.
- **Befristeter Zugang am Bildschirm** (Proxy, oder wenn die Verwaltung nicht antwortet): Taste `w` und der Wartungsschlüssel.
- **Startet die Verwaltung nicht mehr:** Das Menü am Bildschirm hängt weder am Webserver noch an Docker. Erst `s` (Neustart) oder
  `r` (Telrise reparieren, die Daten bleiben) versuchen, beides geht ohne Schlüssel, danach `w`. Ist auch der Wartungsschlüssel
  verloren, hilft nur eine Neuinstallation mit einer Sicherung. Sie löscht die Platte: Sicherungen auf eine Freigabe legen.
- Nach Ablauf und nach jedem Neustart ist der Zugang zu, der Benutzer samt Dateien und Programmen weg.
- Die Netzwerkeinstellungen ändert man in einem solchen Zugang.

Wer am Rechner selbst die Platte ausbauen oder von einem anderen Medium starten kann, kommt an die Daten. Dagegen helfen ein
Kennwort im BIOS und ein abgeschlossener Raum, bei einer VM der Schutz des Hypervisors.

## Updates von Debian

- Das ISO enthält die Pakete vom Tag, an dem es gebaut wurde, auch einen neueren Kernel als das Debian-ISO.
- Beim ersten Start holt der Server die Updates, die es seitdem gab, falls er das Internet erreicht. Braucht der neue
  Kernel einen Neustart, macht er ihn gleich und richtet danach Telrise ein.
- Im Betrieb kommen Updates von Debian täglich von selbst (`unattended-upgrades`). Ist ein Neustart nötig, prüft
  `telrise-neustart` nachts zwischen 2 und 5 Uhr und startet nur neu, wenn niemand telefoniert und kein Update von Telrise läuft;
  sonst wartet es bis zu zwei Stunden und versucht es in der nächsten Nacht wieder.
- Docker aktualisiert sich nicht von selbst, weil dabei die Anlage neu startet, sondern in einem befristeten Zugang: `sudo apt update && sudo apt full-upgrade`.
- Telrise selbst aktualisiert man wie immer in der Verwaltung (Karte „Dienste und Updates“).

## Was nicht dabei ist

- Das Image für die Abschrift von Voicemails und Aufnahmen (whisper, 2,5 GB). Das Modul lädt es beim Einschalten aus dem Internet.
- Firmware für WLAN, Bluetooth und Nvidia-Karten: Der Server braucht ein Netzwerkkabel. Auch Compiler, Kernel-Header und
  Sprachausgabe aus dem Debian-ISO fehlen (Liste: `weglassen.txt`), in einem befristeten Zugang lässt sich alles mit `apt` nachholen.

## ISO bauen

Braucht nur Docker, auch auf einem Mac mit Apple-Chip, und rund 8 GB Platz:

```
installation/iso/bauen.sh            # neuester Stand von main mit allen Images
installation/iso/bauen.sh <SHA>      # ein bestimmter Stand
```

Das Ergebnis liegt in `installation/iso/build/`, mit SHA-256. Das Skript nimmt das aktuelle Netinst-ISO von Debian (Signatur
geprüft), Pakete von Debian und Docker (Signatur geprüft) und die Images aus der Registry. Der Startteil bleibt der von
Debian, deshalb geht Secure Boot. Für aktuelle Sicherheitsupdates von Zeit zu Zeit neu bauen.
