**Deutsch** · [English](README.en.md)

# Telrise – Telefonanlage

Telrise ist eine eigenständige SIP-Telefonanlage für kleine und mittlere Betriebe. Sie läuft in Docker auf einem
Linux-Server und wird vollständig über die Weboberfläche eingerichtet, auf Deutsch oder Englisch.

| Teil | Aufgabe |
|---|---|
| **Server** | Anlage mit Weboberfläche: Kamailio (Registrar, Proxy, TLS), Asterisk (Wählplan, Voicemail, Menüs, Konferenzen, Fax), rtpengine (Medien, SRTP), Push-Relay, Traefik und ein Dienste-Agent für Updates und Sicherungen |
| **Proxy** | Kamailio-Proxy über WireGuard: als **Standort-Proxy** für Telefone und Fritz!Box an einem zweiten Standort, als **Proxy am Rand** auf einem Server mit fester IP vor der Anlage (Leitungen, Apps unterwegs, Notbetrieb) |
| **Softphone** | Telrise Softphone für iPhone/iPad (CallKit, Push), Mac (Menüleiste), Windows und Android, siehe [`softphone/`](softphone/README.md) |

## Leistungsmerkmale

- **Anschlüsse, Gruppen, Geräte:** interne Nummern, eigene Rufnummer (E.164) je Anschluss, Gruppen, mehrere Geräte je
  Nummer, Halten und Übernehmen zwischen allen Geräten einer Nummer (`*8`), Heranholen (`**<Nummer>`), Amtsholung mit 0
  (wahlweise).
- **Leitungen:** SIP-Anbieter, SIP-Trunks (Konten mit vielen Rufnummern), Fritz!Box oder andere Anlagen; Grenzen je
  Leitung (Minuten pro Tag, gleichzeitige Gespräche, Ausland nur mit Freigabe), Notrufleitung je Standort. 110 und 112
  gehen immer.
- **Voicemail** mit Mail und Abschrift, **Ansagemenüs** mit Tasten und Spracherkennung, **Konferenzräume**,
  **Wartemusik und Warteschlangen**, **Rufumleitung**, **Wahlberechtigungen**.
- **Aufzeichnung** gewählter Leitungen und Konferenzräume (Stereo-MP3, Abschrift, Mail).
- **Fax** (Empfang als PDF per Mail, Senden über die Benutzerseite, T.38) und [Fax-API](docs/fax-api.md) für eigene
  Programme; Beispiel: die Scanner-App [DR-Scan](beispiele/dr-scan/README.md) für den Mac.
- **KI-Empfang:** nimmt Anrufe an, fragt nach dem gewünschten Gesprächspartner und stellt durch.
- **KI-Assistent:** nimmt die Anrufe einer Person mit eigener Begrüßung an, verbindet, leitet ans Handy weiter oder nimmt eine Nachricht an. Auf Wunsch verbindet er auch zu weiteren Personen, z. B. vom Chef zum Sekretariat.
- **Assistenz (Chef und Sekretariat):** Personen, der KI-Assistent oder beide nehmen Anrufe für einen Anschluss an, ausgewählte Nummern kommen direkt durch.
- **Besetztanzeige** und **Chat** (auch in Gruppen) in den Apps, Kalender (ICS/CalDAV) als „im Termin“.
- **Adressen** (`name@domain`): Anrufe zu und von anderen SIP-Domains mit Regeln, welche Domains erlaubt sind; Chat mit
  fremden XMPP-Adressen über den Proxy am Rand.
- **Cisco-Tischtelefone** (88xx, 69xx, ATA; 88xx im Homeoffice per [VPN](docs/cisco-vpn.md)): Bereitstellung per TFTP/HTTP, Firmware, Sprache, Templates, Softkeys,
  BLF-Tasten, Leitungsanzeige, TLS und SRTP.
- **Jitsi-Räume** über Jigasi.
- **Benutzer aus dem Active Directory**, auf Wunsch mit automatisch angelegtem Anschluss, Softphone und QR-Code per Mail für die Mitglieder einer AD-Gruppe, Anmeldung mit AD-Kennwort, Windows-Anmeldung ohne Kennwort (Kerberos, [Anleitung](docs/windows-anmeldung.md) für Windows Server und Samba) oder Pocket ID (OIDC), zweiter Faktor für die Verwaltung von außen.
- **Redundanz** mit einem zweiten Server (der Hauptserver zeigt den Befehl dafür im Tab Redundanz), **SIP-Trace** im Browser, **fail2ban** für SIP und Web.
- **MCP-Server:** KI-Assistenten wie Claude fragen die Anlage ab oder ändern sie, mit eigenem Schlüssel (Tab Einstellungen).
- **Plugins und Sprachpakete:** Funktionen für besondere Fälle und weitere Sprachen als ZIP, im Tab Module hochgeladen und ohne Neustart ein- und ausgeschaltet; der **Türöffner** über Home Assistant ist als Plugin dabei. [Anleitung](docs/plugins.md), auch zum Schreiben eigener Plugins.

## Installation

Ein Befehl richtet die Anlage auf einem leeren Server ein:

```
curl -fsSL https://raw.githubusercontent.com/Twiederh/telrise/main/installation/install.sh | sudo bash
```

Das Skript spricht Deutsch, wenn der Server auf Deutsch eingestellt ist, sonst Englisch; wählen lässt sich die Sprache mit
`… | sudo bash -s -- --sprache de` (oder `en`).

**Ohne vorhandenes Linux:** Ein [Installations-ISO](https://github.com/Twiederh/telrise/releases/latest) mit Debian 13, Docker und allen Images richtet Server oder Proxy auf einem
leeren Rechner ein, den Server auch ohne Internet: [Anleitung](installation/iso/README.md).

**Voraussetzungen:** Debian 12 oder 13, Ubuntu 22.04 oder 24.04, x86-64, mindestens 2 GB RAM, 10 GB frei unter `/opt`.
Docker aus der Distribution (`docker.io`) ohne Compose v2, Snap-Docker und `podman-docker` lehnt das Skript ab und nennt,
was zu entfernen ist. Ohne Docker holt es Docker CE aus dem offiziellen Repository.

**Mit KI-Unterstützung:** Der Skill `.claude/skills/telrise-anlage-installieren/` führt Claude Code durch Vorprüfung,
`install.sh`, Assistent, Proxys und Fehlersuche. Im geklonten Repo lädt Claude Code ihn selbst; sonst auf dem Rechner mit
Claude Code:
```
mkdir -p ~/.claude/skills/telrise-anlage-installieren/scripts && cd ~/.claude/skills/telrise-anlage-installieren && curl -fsSLO https://raw.githubusercontent.com/Twiederh/telrise/main/.claude/skills/telrise-anlage-installieren/SKILL.md && curl -fsSL -o scripts/vorpruefung.sh https://raw.githubusercontent.com/Twiederh/telrise/main/.claude/skills/telrise-anlage-installieren/scripts/vorpruefung.sh
```
Dann in Claude Code: „Installiere den Telrise-Server auf diesem Server“ (oder per SSH auf einem anderen).

**Was das Skript tut:**
1. Prüft System, Platz und Ports. Belegte Ports nennt es mit dem Prozess und bricht ab: TCP 80, 443, 5060, 5061, 5062,
   8080 (bzw. `WEB_PORT`), 8091, 8092; UDP 5060, 5062, 5064, 5066, 5067, 5068, 5074, 5080; 40000–40399. Im LAN benutzt
   der Server für Sprache und Video außerdem UDP 42000–43999 (nicht geprüft, nur für Firewalls zwischen Telefonen und Server).
2. Wählt den neuesten Stand von `main`, für den alle Images da sind (Tag = Commit-SHA, nie `latest`).
3. Legt `/opt/telrise` an (`TELRISE_ZIEL` ändert den Ort): `docker-compose.yml`, `.env` (Zufallsgeheimnisse, Rechte 0600),
   `version`.
4. Zieht die Images, legt das Einmal-Passwort ab und startet den Stack (Projekt `telrise`, Container `telrise-*`).
   Es wartet bis zu 5 min auf `/healthz`.

**Erste Anmeldung:** Am Ende nennt das Skript die Adresse (`http://<Server-IP>:8080`; bei einer öffentlichen Adresse
stattdessen den SSH-Tunnel), einen **Einrichtungslink** und das Einmal-Passwort. Den Link im Browser öffnen und ein eigenes
Passwort setzen (mindestens 10 Zeichen). Er gilt 24 Stunden und nur, bis es ein eigenes Passwort gibt. Einen neuen erzeugt:
```
sudo docker exec telrise-web python auth.py --einrichtungslink
```
Ohne Link geht die Anmeldung als `admin` mit dem Einmal-Passwort. Beides steht auch im Protokoll
`/var/log/telrise-install.log` (Rechte 0600); das Protokoll nach der ersten Anmeldung löschen.

**Die Verwaltung gehört nicht ins offene Internet.** Port 8080 in der Firewall gesperrt lassen. Auf einem Server mit
öffentlicher Adresse per SSH-Tunnel arbeiten: `ssh -L 8080:<HOST_IP>:8080 <benutzer>@<server>`, dann
`http://localhost:8080`.

### Einrichtungsassistent

Nach dem eigenen Passwort öffnet die Anlage `/einrichtung` und fragt zuerst, ob das der erste Telrise-Server ist. Beim
zweiten genügt der Schlüssel vom ersten (siehe [Zweiter Server](#zweiter-server)). Darunter steht, welche Angaben gebraucht
werden: nötig sind nur Domain und Name des Servers, die Zugangsdaten des Telefonanbieters und die Nummern, alles andere ist optional. Jeder Schritt wird
grün, sobald er ausgefüllt ist, und lässt sich überspringen und später im Tab **Einrichtung** nachholen:
1. **Domain, Name und Zertifikat:** Ihre Domain (`example.de`, zugleich SIP-Domain der Geräte) und der Name dieses Servers
   (`telefon.example.de`). Telefone und Apps bekommen den Namen statt der IP-Adresse, sobald er im DNS Ihres Netzes auf den
   Server zeigt. Dazu ein Zertifikat von Let's Encrypt (über Port 80 oder über einen DNS-Anbieter).
   Danach hört Kamailio auch auf TCP 5060, TLS 5061 und UDP 5067.
2. **Anbindung:** Leitung zu einem Anbieter oder nur intern. Die erste Leitung ist auch die Notrufleitung.
3. **Active Directory** (nur bei Bedarf): Benutzer aus dem AD übernehmen, mit Vorschau. Hat das AD ein
   Zertifikat einer eigenen Stelle, deren Zertifikat als Datei (`.crt`, `.cer`, `.pem`) angeben.
4. **Nummern und Benutzer:** Anschlüsse, Rufnummern, Benutzer. Wählt man einen Benutzer aus dem AD, kommen Name und
   Rufnummer mit; die interne Nummer entsteht nach einem Muster (`XXX` macht aus …4191286 die 286).
5. **Module:** Voicemail, Ansagemenü, Konferenzen, Telefonbuch, Fax, Jitsi, Chat; Spracherkennung, Aufzeichnung,
   Abschrift, KI-Empfang und Cisco-Telefone als eigene Container.
6. **Push:** eigener APNs-Schlüssel oder Adresse und Schlüssel eines zentralen Push-Dienstes (ohne Push klingeln iPhones
   nicht im Hintergrund).
7. **E-Mail:** Postfach für Sprachnachrichten, QR-Codes und Meldungen, mit Testmail. Hat der Mailserver kein öffentlich
   gültiges Zertifikat, zeigt die Testmail es an, und man kann ihm oder der eigenen Zertifizierungsstelle vertrauen.
8. **Testanruf:** Gerät oder App anlegen (QR-Code), `*43` wählen: Man hört sich selbst. `*43` bleibt als Echotest an
   jedem Gerät.

Der Tab **Einrichtung** zeigt danach den Stand aller Punkte (Zertifikat, DNS, Ports, Leitung, Notruf, Push, Mail, Agent,
Platz).

### Zweiter Server

Ein zweiter Server übernimmt, wenn der erste ausfällt. Am ersten im Tab **Redundanz** „Schlüssel erzeugen“, dann entweder den
angezeigten Befehl am zweiten Server ausführen (`install.sh --hauptserver … --code …`, installiert ihn bei Bedarf gleich mit)
oder im Assistenten des zweiten Servers „Nein, es gibt schon einen“ wählen und den Schlüssel eintragen. Beide brauchen
dieselbe Version. Die Einstellungen des zweiten Servers werden ersetzt, danach gilt dort auch das Passwort des ersten.

SIP-Domain, Mailserver, Push-Dienst, Module und die Angaben für das Zertifikat stellt man nur am ersten Server ein, der zweite
übernimmt sie. Für sein eigenes Zertifikat trägt man am ersten im Tab Einstellungen den „Namen des Zweitservers“ ein (oder am zweiten seinen Namen, die Zugangsdaten kommen vom ersten).

Gekoppelte Proxys und Standorte mit eingetragener „Adresse des Proxys“ wechseln beim Umschalten mit: Den Tunnel baut immer der
aktive Server auf, am Proxy ist nichts einzustellen. Apps unterwegs, Anrufe über Adressen, Webinare, Outlook und Leitungen am
Proxy laufen damit auch über den zweiten Server. Standorte ohne diese Adresse verbinden sich selbst mit dem ersten Server und
gehen bei dessen Ausfall in den Notbetrieb. Was im eigenen Netz fest auf den ersten Server zeigt (Geräte mit nur
einem Server, Portweiterleitungen), schaltet nur mit einer gemeinsamen Adresse um.

Gemeinsame Adresse (Tab Redundanz, ab Werk aus): eine dritte, freie IP-Adresse im Netz der beiden Server, die immer der aktive
Server trägt. Tragen Sie sie am Hauptserver ein, am besten mit einem eigenen Namen, der im DNS auf sie zeigt, und stellen Sie
Browser, Türklingel und Portweiterleitungen darauf um. Der Router darf sie nicht per DHCP vergeben, und in virtuellen Maschinen
muss der Host mehrere Adressen je Maschine erlauben.

### Zugriff, Zertifikat und Ports

- `/client/v1/` (die Apps) ist über Traefik von überall erreichbar, die Verwaltung nur aus `VERWALTUNG_NETZE` (Standard:
  private Netze) und von der Adresse des Servers. Verwaltung von außen nur mit Zertifikat, zweitem Faktor (TOTP) und
  Passwort, einzuschalten in der Karte „Anmeldung und Zugriff“.
- Hinter einem Router weiterleiten: TCP 80, 443 (Web, Zertifikat, Apps), TCP 5060, 5061 und UDP 5060 → 5067 (SIP von
  außen), UDP 40000–40399 (Medien; 42000–43999 nicht, die gelten nur im LAN). Löst der Name nicht auf die öffentliche Adresse auf, in der Karte „Server und Netz“
  die öffentliche IP setzen.
- Alle Einstellungen der Installation (Netz, Mailversand, Verwaltungsnetze, Push-Dienst, Standorte) setzt man in der
  Oberfläche, nicht in `.env`.

### Updates und Sicherungen

Tab Anlage, Karte „Dienste und Updates“: Version, neuere Stände von `main`, Dienste (Neustart, Protokoll), Sicherungen.
- „Update auf diese Version“ sichert zuerst, spielt dann die neuen Images ein und prüft `/healthz`. Wird die Anlage nicht
  binnen 5 min gesund, geht sie selbst auf die alte Version zurück.
- „Zurück zur vorigen Version“ spielt die Sicherung von vor dem Update ein; was seitdem geändert wurde, geht verloren.
- Sicherungen liegen in `/opt/telrise/sicherungen/` (nur root, enthalten alle Geheimnisse). Sie lassen sich auch von Hand
  anlegen, herunterladen und hochladen.
- Bei zwei Servern wählt man oben in der Karte den Server; Update, Sicherung und Neustart gehen so für beide von jedem der zwei aus.
- Laufende Gespräche brechen bei einem Update ab.

### Support-Zugang

Ganz unten im Tab „Dienste und Updates“ öffnet ein Administrator mit **Support** einen Fernzugang: Die Anlage baut einen
WireGuard-Tunnel zum Support-Server auf und zeigt eine sechsstellige Support-ID. Mit ihr bedient der Support die
Weboberfläche im Browser wie ein Administrator. Solange der Zugang offen ist, steht oben „Fernzugang aktiv“, dort lässt er
sich jederzeit beenden. Unbenutzt endet er nach 30 Minuten, sonst nach höchstens 4 Stunden. Nötig ist nur ausgehend TCP 443
und UDP 51821. Einen eigenen Support-Server richtet `support-zentrale/docker-compose.yml` ein (Adresse in der `.env`:
`SUPPORT_URL`, `aus` schaltet die Funktion ab).

Im Tab „Support-Tickets“ schreibt man dem Support Tickets, auf Wunsch mit Bildschirmfotos und Protokollen der Dienste, und liest
dort die Antworten. Die Anlage meldet sich dafür einmal an, der Support gibt sie frei. Kennwörter und Schlüssel in den
Protokollen macht Telrise unkenntlich, Rufnummern und Namen nicht.

**Zweiter Lauf:** `install.sh` lässt sich jederzeit erneut starten. Es repariert und ergänzt, ändert aber weder
Geheimnisse noch Daten.

## Proxys

Beide Arten werden in der Weboberfläche gekoppelt: Standort anlegen, **Koppeln**, den angezeigten Befehl unverändert auf
dem Proxy-Server ausführen. Der Code gilt 30 Minuten und nur einmal.

- **Standort-Proxy** (`install.sh --standort …`, Ordner `/opt/telrise-standort`): Telefone und eine Fritz!Box an einem
  zweiten Standort telefonieren über WireGuard mit der Anlage. Fällt der Tunnel aus, gehen interne Anrufe, der Notruf
  und Anrufe über die Fritz!Box vor Ort weiter. Für den Notruf braucht der Standort dann eine eigene Notrufleitung.
  Telefone tragen als SIP-Server die LAN-Adresse des Proxys ein (Port 5060). Cisco-Telefone holen sich ihre Einstellungen
  selbst, wenn die DHCP-Option 150 am Standort auf den Proxy zeigt.
- **Proxy am Rand** (`install.sh --rand …`, Ordner `/opt/telrise-rand`, oder als Portainer-Stack
  `installation/docker-compose.rand.portainer.yml` hinter einem vorhandenen Traefik): Server mit fester IP vor der
  Anlage. Leitungen, Apps von unterwegs und Adressanrufe laufen über ihn, den Tunnel baut die Anlage auf. Er aktualisiert
  sich selbst auf die Version der Anlage. Zwei Proxys am Rand übernehmen füreinander.

## Push für iPhones

iPhones klingeln im Hintergrund nur über Apples Push (APNs). Entweder lädt man im Tab Einstellungen einen eigenen
APNs-Schlüssel hoch, oder man trägt einen Schlüssel für einen zentralen Push-Dienst ein (`push-zentrale/`). Name und
Nummer des Anrufers verschlüsselt die Anlage dabei je Gerät (AES-256-GCM); der zentrale Dienst sieht sie nicht.

## Version

Die Version steht in der Datei `VERSION` (jetzt `1.5.0`) und gilt für alle Teile:

- **Server und Proxy:** Der Workflow gibt sie den Images als `TELRISE_VERSION` mit (Label
  `org.opencontainers.image.version`). Die Weboberfläche zeigt sie im Kopf, `/api/meta` und `/client/v1/info` liefern sie
  im Feld `version`. Images bleiben mit dem Commit-SHA getaggt, Updates laufen nach SHA.
- **Softphone iOS/Mac:** `MARKETING_VERSION` aus `softphone/Konfiguration.xcconfig` (liest `build.command` aus `VERSION`),
  Build-Nummer = Anzahl der Commits.
- **Android:** `versionName` = `VERSION` plus Commit-Anzahl, `versionCode` = Commit-Anzahl.
- **Windows:** Versionsinfo in `softphone/windows/res/app.rc` (von Hand angleichen).

Eine neue Version: `VERSION`, `TELRISE_VERSION` in `softphone/Konfiguration.xcconfig` und `app.rc` ändern.

**Eigene Kopie (Fork):** Actions im Fork einschalten und einmal pushen; die Images landen unter
`ghcr.io/<konto>/telrise-…`. Pakete auf **Public** stellen und in der `.env` `TELRISE_REPO=<konto>/<repo>` und
`IMAGE_PREFIX=ghcr.io/<konto>` setzen.

## Entwicklung und Tests

```
tests/run.sh                  # Python-Tests in einem Container
tests/anlage/los.sh           # Testanlage mit Test-Telefonen, simuliertem Amt und Proxys (einzelne: los.sh S4 A1)
tests/installation/los.sh     # install.sh und Agent auf einem „leeren Server“ in Docker
softphone/build.command       # Apps für iOS und Mac
```

## Sicherheit

- Die Verwaltung ist ohne Anmeldung nicht erreichbar; bis zum eigenen Passwort sind alle Abfragen außer der Anmeldung
  gesperrt.
- Anmeldung über ein Session-Cookie (HttpOnly, SameSite=Lax, über HTTPS auch Secure). Ändernde API-Aufrufe werden nur als
  JSON angenommen (Schutz gegen CSRF).
- Geräte melden sich mit Digest an Kamailio an, Apps von draußen nur über TLS; Fehlversuche aus dem Internet sperrt
  fail2ban.
- Kennwörter von Leitungen und Kalendern und alle Schlüssel stehen verschlüsselt in der Datenbank und nie im Protokoll.

## Lizenz

Telrise steht unter der [MIT-Lizenz](LICENSE) und darf kostenlos benutzt, verändert und weitergegeben werden. Mitgelieferte und
beim Bauen geladene fremde Software (z. B. Asterisk, Kamailio, rtpengine, baresip, libg722) behält ihre eigene Lizenz.
Liste: [DRITTSOFTWARE.md](DRITTSOFTWARE.md).

## Installation und Support als Dienstleistung

Telrise und alle Updates sind kostenlos. Wer Hilfe bei der eigenen Anlage möchte, kann Planung, Installation und Support als
separate, kostenpflichtige Dienstleistung bei [Thomas Wiederhold Consulting](https://thowiecon.de/telrise-support.html) beauftragen.
