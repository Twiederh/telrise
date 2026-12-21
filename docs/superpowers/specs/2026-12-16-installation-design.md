# Entwurf: Installation und Module (Teilprojekt 3, Teil B)

Stand 16.12.2026. Grundlage: `2026-12-12-eigenstaendige-anlage-design.md` §6–§8, §10, §11 Nr. 3 (freigegeben 12.12.).
Max hat den Bau ohne Rückfragen beauftragt („Baue bitte komplett alles“). Alle mit **[Festlegung]** markierten
Punkte sind meine Entscheidungen; sie stehen zur Korrektur.

## 1. Ziel

Ein leerer Debian- oder Ubuntu-Server telefoniert in unter 30 Minuten. Nach dem ersten Befehl braucht es keine
Kommandozeile mehr: Einrichtung, Module, Updates und Rückkehr zur vorigen Version gehen im Browser.

**Nicht-Ziele (später, eigene Teilprojekte):** Standort-Proxy und WireGuard (TP 4), zweite Zentrale (TP 5),
Jitsi als Modul (TP 6), Android-App. Max' CME-Anlage bleibt unverändert, `ANLAGE=cme` verhält sich Zeichen für
Zeichen gleich.

**Woran es scheitern würde:** ein Update, das Daten verliert oder nicht zurück kann; ein Agent, über den telrise
beliebige Container starten kann; eine Verwaltung, die mit dem Einmal-Passwort offen im Internet steht.

## 2. Ansätze

**Wie der Agent Docker steuert**

| Ansatz | Dafür | Dagegen |
|---|---|---|
| **Agent im telrise-Image mit Docker-CLI und Compose-Plugin (gewählt)** | Kein neues Image, kein Workflow-Eingriff; `docker compose` kennt Profile, Pull, Abhängigkeiten | Image wächst um ~70 MB |
| Docker-Engine-API direkt | Kein CLI nötig | Compose-Logik (Netze, Volumes, Reihenfolge) selbst nachbauen |
| systemd-Dienst auf dem Host | Kein Socket im Container | Zweiter Installationsweg, Python auf dem Host, schwerer zu aktualisieren |

**Module mit eigenem Container:** Compose-Profile (`profiles:`), die eingeschalteten stehen in `.env` als
`COMPOSE_PROFILES`. **[Festlegung]**

**Zertifikate fürs Web:** Traefik holt keine (Konzept §7). `acme.py` holt per lego (neu auch HTTP-01) und legt
die Dateien ab, Traefik liest sie über den File-Provider. **[Festlegung]**

**Push für mehrere Installationen:** derselbe `push-relay` in zwei Rollen, „örtlich“ (wie heute, je Installation)
und „zentral“ (bei Max, mit Schlüssel je Installation). Der örtliche reicht an den zentralen weiter, wenn er
keinen eigenen APNs-Schlüssel hat. **[Festlegung]** Ein eigener Dienst wäre doppelter Code für APNs und FCM.

## 3. Teile und Reihenfolge

Jeder Teil ist für sich nutzbar, bekommt einen eigenen Plan und wird nach seiner Prüfung nach `main` gemergt.

| Teil | Inhalt | fertig, wenn |
|---|---|---|
| B1 | Installationsskript, Stack-Datei für Installationen, Dienste-Agent (Status, Protokoll, Neustart, Module, Update, Zurück, Sicherung) | Im Testcontainer: Skript installiert aus einem leeren Debian, Agent schaltet ein Modul, aktualisiert auf eine neue Version und kehrt zurück |
| B2 | Traefik im Stack, Zertifikate per HTTP-01 und DNS-01 für Web und SIP, Zugriffsregeln, Anmeldung mit eigenem Passwort und zweitem Faktor | Testcontainer: Verwaltung nur aus LAN, `/client/v1/` von außen, Zertifikat gegen eine Test-CA (Pebble) ausgestellt und von Traefik und Kamailio übernommen |
| B3 | Assistent im Browser, Modul-Seite, Statusseite ohne CME, Testanruf | Testcontainer: Einmal-Passwort → Assistent bis Testanruf ohne Kommandozeile, im Browser geprüft |
| B4 | Zentraler Push-Dienst (Schlüssel je Installation, Mengenlimit, Token-Besitz, Überwachung), Weiterleitung aus der Installation, verschlüsselter Anrufername (iOS-App) | Tests: örtlicher Relay ohne APNs-Schlüssel → zentraler → APNs-Attrappe; App baut (`ONLY=ios`) |

## 4. B1 Installation und Dienste-Agent

### 4.1 Der eine Befehl

```
curl -fsSL https://raw.githubusercontent.com/Twiederh/telrise/main/installation/install.sh | sudo bash
```

Repo und Images sind öffentlich (geprüft 16.12.: GitHub 200, ghcr anonym 200), also keine Anmeldung nötig.

**Ablauf von `installation/install.sh`** (POSIX-Bash, idempotent: ein zweiter Lauf repariert):

1. Prüfen: root, Debian 12/13 oder Ubuntu 22.04/24.04, x86-64 **[Festlegung]**, ≥ 2 GB RAM, ≥ 10 GB frei unter
   `/opt`, Ports frei (TCP 80, 443, 5060, 5061, 5062; UDP 5060, 5062, 5080, 40000–40399). Belegte Ports nennt es mit
   dem Prozess und bricht ab, außer der Port gehört schon zur Anlage (zweiter Lauf).
2. Docker aus dem offiziellen Docker-Repository (Schlüssel geprüft), falls nicht vorhanden oder ohne Compose-Plugin.
   **[Festlegung]** Die Pakete der Distribution haben auf Debian 12 kein Compose v2.
3. Version wählen: der neueste Commit auf `main`, für den alle Images unter `ghcr.io/twiederh/<name>:<sha>` existieren
   (höchstens 20 Commits zurück). `IMAGE_TAG` = dieser SHA. Nie `latest`.
4. Nach `/opt/telrise/` (**[Festlegung]**, `TELRISE_ZIEL` ändert es) legen: `docker-compose.yml` aus genau diesem Commit,
   `.env` (nur beim ersten Lauf; fehlende Schlüssel ergänzt ein zweiter Lauf), `version` (SHA und Datum).
   `.env` enthält: `HOST_IP` (Adresse der Standardroute), `NETZ` (erstes freies 172.30.x-Netz), `AMI_SECRET`,
   `TELRISE_SECRET_KEY`, `AGENT_TOKEN` (je 32 Byte Zufall), `IMAGE_TAG`, `COMPOSE_PROFILES=` (leer), `SIP_DOMAIN`
   (= `HOST_IP`, der Assistent ändert ihn), `WEB_PORT=8080`. Rechte 0600.
5. Einmal-Passwort: 12 Zeichen aus einem Alphabet ohne Verwechsler, Datei `einmal-passwort` im Volume `config`
   (telrise liest sie, siehe 4.3), auf der Konsole ausgegeben.
6. `docker compose pull` und `up -d`, warten bis `/healthz` antwortet (höchstens 5 min), dann ausgeben:
   Adresse(n) der Verwaltung, Einmal-Passwort, Hinweis auf Ports in der Firewall des Anbieters.

Abbruch an jeder Stelle mit einer deutschen Meldung und Exit ≠ 0. Protokoll nach `/var/log/telrise-install.log`.

Testbarkeit: Umgebungsvariablen `TELRISE_QUELLE` (Verzeichnis oder URL statt GitHub), `IMAGE_PREFIX` (eigene Registry),
`TELRISE_PRUEFUNG_ARCH=0` (Test auf arm64). Die Prüffunktionen liegen in Shell-Funktionen, die ein Test einzeln aufruft.

### 4.2 Stack für Installationen

`installation/docker-compose.yml` **[Festlegung]**: eigene Datei, abgeleitet aus `docker-compose.anlage.yml`, damit
die Testanlage und Max' Versuchsstack unberührt bleiben. Projektname `cme`, Container `telrise-anlage-*`
(nicht die Namen des CME-Stacks). Unterschiede:

- Dienst `agent` (telrise-Image, `command: python3 agent.py`), Docker-Socket, `/opt/telrise` gebunden, nur im
  internen Netz, feste IP `.13`, kein Port nach außen.
- `sprache` im Profil `sprache`, `recorder` im Profil `aufzeichnung`, `whisper` im Profil `abschrift`
  (`onerahmet/openai-whisper-asr-webservice` mit fester Version, `cpus: 2`, `cpu_shares: 128`).
- Traefik kommt in B2 dazu.

Ein Test prüft, dass beide Compose-Dateien dieselben Kerndienste mit denselben Umgebungsvariablen haben
(Abweichungen nur in einer Liste im Test).

### 4.3 Anmeldung bis B2

`auth.py`: Ist `TELRISE_WEB_PASS` leer, gilt der Benutzer `admin` mit
(a) dem gespeicherten Passwort-Hash aus der Datenbank (Dokument `anmeldung`, scrypt) oder,
(b) solange keiner gespeichert ist, dem Einmal-Passwort aus der Datei.
Nach Anmeldung mit dem Einmal-Passwort führt jede Seite auf „Neues Passwort setzen“ (≥ 10 Zeichen); danach wird die
Datei gelöscht. **[Festlegung]** Mit gesetztem `TELRISE_WEB_PASS` (CME-Stack, Testanlage) bleibt alles wie heute.

### 4.4 Dienste-Agent

`agent.py`, HTTP auf `.13:9095` im internen Netz, jede Anfrage mit `Authorization: Bearer <AGENT_TOKEN>`
(telrise bekommt den Wert über die Umgebung). Nur diese Aufrufe **[Festlegung]**:

| Aufruf | Wirkung |
|---|---|
| `GET /status` | Version, verfügbare neuere Version, je Dienst Zustand/Start/Neustarts, eingeschaltete Module, freier Platz |
| `GET /protokoll/<dienst>?zeilen=n` | letzte n (≤ 2000) Zeilen, nur Dienste aus der Liste |
| `POST /neustart/<dienst>` | `docker compose restart <dienst>` |
| `PUT /module` `{"an":[…]}` | `COMPOSE_PROFILES` setzen, `up -d --remove-orphans` |
| `PUT /umgebung` `{schlüssel: wert}` | nur Schlüssel aus einer festen Liste (Name, Domain, SMTP, öffentliche URL); Werte ohne Zeilenumbruch, danach `up -d` |
| `GET /versionen` | Commits auf `main` mit vollständigen Images (wie 4.1 Schritt 3), höchstens 20 |
| `POST /update` `{"version": sha}` | Sicherung, Compose-Datei dieses Commits laden, `IMAGE_TAG` setzen, `pull`, `up -d`; scheitert `/healthz` binnen 5 min: automatisch zurück |
| `POST /zurueck` | vorige Version und die Sicherung von vor dem Update einspielen (Daten seit dem Update gehen verloren, die Oberfläche sagt das) |
| `GET /sicherungen`, `POST /sicherung` | Liste, neue Sicherung |
| `GET /auftrag/<id>` | Fortschritt langer Aufträge (Update, Zurück, Sicherung) |

Dienstnamen und Module stehen als feste Listen im Agent; alles andere → 400. Der Agent führt `docker` nur mit
Argumentlisten aus (kein Shell-String). Lange Aufträge laufen nacheinander (eine Warteschlange), Status in
`/opt/telrise/agent/auftraege.json`.

**Sicherung:** Volumes `config`, `softphone`, `kamailio`, `asterisk`, `spool` als `tar.gz` über einen kurzlebigen
Container des laufenden telrise-Images nach `/opt/telrise/sicherungen/<zeit>-<sha7>.tar.gz`, dazu `.env` und
`docker-compose.yml`. Aufnahmen nicht (zu groß). Die letzten 5 bleiben. Während der Sicherung läuft die Anlage
weiter; SQLite wird vorher per `VACUUM INTO` kopiert, damit die Datei stimmig ist.

**Selbst-Update:** Der Agent aktualisiert erst alle anderen Dienste, dann startet er einen kurzlebigen Container
des neuen Images (`agent.py --nachfolger`), der nach 3 s `up -d agent` ausführt und endet.

**Oberfläche:** Karte „Dienste und Updates“ im Tab Anlage (B1): Version, Update-Knopf, Zurück, Sicherungen,
Dienste mit Neustart und Protokoll. Module kommen in B3 auf eine eigene Seite.

## 5. B2 Web, Zertifikate, Zugriff

- Dienst `traefik` (`traefik:v3.x`, feste Version), Ports 80 und 443 auf dem Host, statische Konfiguration als Datei
  im Repo, dynamische Datei schreibt telrise in das Volume `traefik` (Zertifikat, erlaubte Netze).
- Router: `PathPrefix(/client/v1/)` von überall (Ratenbegrenzung wie im CME-Stack); `/.well-known/acme-challenge/`
  zu lego in telrise (Port 8089); alles andere nur aus privaten Netzen, außer „Verwaltung von außen“ ist an.
- „Verwaltung von außen“ (Schalter, Standard aus; der Assistent schlägt ihn vor, wenn `HOST_IP` öffentlich ist)
  verlangt einen zweiten Faktor (TOTP, RFC 6238, eigene Umsetzung ohne neue Abhängigkeit) für alle Anmeldungen von
  öffentlichen Adressen. telrise nimmt `X-Forwarded-For` nur von der IP des Traefik-Containers an. **[Festlegung]**
- `acme.py`: Methode `http` neben `dns`; ein Zertifikat für den Namen der Anlage, gilt für Web und SIP (`tls/`).
  Nach jeder Ausstellung schreibt es die dynamische Traefik-Datei neu (Traefik lädt sie selbst). DuckDNS und IPv64
  in der Anbieterliste. Bis ein Zertifikat da ist, liefert Traefik sein eigenes (Browserwarnung, im Assistenten
  erklärt); im LAN zusätzlich `http://HOST_IP:8080`.
- Kamailio mit TLS 5061 nach außen, sobald Name und Zertifikat da sind (vorhandener Weg `WITH_EXT`; `.env` über
  den Agent setzen und Kamailio neu starten).

## 6. B3 Assistent und Module

Nach dem Setzen des Passworts startet der Assistent (`/einrichtung`), solange er nicht abgeschlossen ist; jeder
Schritt ist überspringbar und später im Tab erreichbar.

1. **Name und Zertifikat:** eigener Name (empfohlen) oder DuckDNS/IPv64; Prüfung DNS → Server; Methode HTTP oder
   DNS; Ausstellen mit Fortschritt.
2. **Anbindung:** Leitung zu einem Provider (Vorlagen aus dem Tab Anlage), Fritz!Box, TK-Anlage oder „nur intern“.
   Prüft die Anmeldung live.
3. **Nummern und Benutzer:** erster Anschluss, erste Rufnummer mit Ziel, Notrufleitung des Standorts, Benutzer
   mit E-Mail (für QR-Code).
4. **Module:** Voicemail, Ansagemenü, Konferenzen, Telefonbuch, Aufzeichnung, Abschrift, Spracherkennung. Jedes
   zeigt vorher Bedarf (Speicher, Platz, Ports). Ohne Container: schaltet Karten/Tabs und die Erzeugung im Wählplan
   (Daten bleiben). Mit Container: über den Agent.
5. **Push:** Schlüssel für den zentralen Push-Dienst eintragen (B4) oder eigener APNs-Schlüssel.
6. **Testanruf:** QR-Code für die App bzw. Zugangsdaten fürs Telefon; der Assistent wartet, bis das Gerät angemeldet
   ist, und bittet dann, `*43` (Echotest, neu im Wählplan) zu wählen. Erkannt über AMI; Erfolg beendet den Assistenten.

Statusseite ohne CME (`setupstatus.evaluate_anlage`): Zertifikat, DNS, Ports von außen (über den zentralen
Push-Dienst als Gegenstelle, wenn eingetragen), Leitungen, Notrufleitung, Push, SMTP, Agent, freier Platz.

## 7. B4 Push-Dienst für mehrere Installationen

- **Zentral** (`RELAY_ROLLE=zentral`): `POST /v1/push` und `POST /v1/abmelden` hinter Traefik bei Max,
  `Authorization: Bearer <Installationsschlüssel>`. Schlüssel als Hash in `installationen.json`, Verwaltung über
  `python3 relay.py installation neu|sperren|liste` (Kommandozeile auf Max' Server, nicht für Kunden).
  Mengenlimit je Installation (Standard 120 Pushes/Minute, 429 darüber). Ein Geräte-Token gehört der ersten
  Installation, die es benutzt, bis sie es abmeldet oder 90 Tage nichts schickt; andere bekommen 403.
- **Örtlich** (wie heute): hat er keinen eigenen APNs-Schlüssel, aber `PUSH_ZENTRALE_URL` und einen Schlüssel
  (Datei im Volume, gesetzt in telrise), reicht er VoIP- und Alert-Pushes dorthin weiter. Local Push bleibt örtlich.
- **Verschlüsselung:** telrise erzeugt je App-Gerät einen 256-Bit-Schlüssel, die App bekommt ihn bei der
  Provisionierung (`/client/v1/info`, nur über TLS) und meldet die Fähigkeit mit `telrise-enc=1` im Contact. Für solche
  Geräte verschlüsselt der örtliche Relay Name und Nummer (AES-256-GCM, Feld `enc`); der zentrale sieht nur Token,
  Anrufkennung und `enc`. Ältere Apps bekommen weiter Klartext. Die iOS-App entschlüsselt im PushKit-Handler mit
  CryptoKit, vor `reportNewIncomingCall`.
- **Überwachung:** `GET /health` am zentralen Dienst; jede Installation prüft ihn alle 5 min und schickt nach 10 min
  Ausfall eine Mail an den Verwalter (wenn SMTP eingerichtet ist) und zeigt es auf der Statusseite.
- **Betrieb bei Max:** `push-zentrale/docker-compose.yml` mit Traefik-Labels für den Cloud-Server. Das Ausrollen
  dorthin macht Max (oder ich nach seiner Zustimmung); es gehört nicht zum Bau.

## 8. Tests

- `tests/run.sh`: neue Testdateien je Modul (`test_install_sh` ruft die Shell-Funktionen, `test_agent`,
  `test_auth_einmal`, `test_traefik_dyn`, `test_einrichtung`, `test_relay_zentral`, `test_push_enc`).
- `tests/installation/los.sh` **[Festlegung]**: lokale Registry, Images aus dem Repo bauen und mit zwei Tags
  hineinlegen („alt“, „neu“), ein privilegierter `debian:12`-Container mit eigenem Docker (DinD) führt
  `install.sh` aus. Abläufe I1… (Installation, zweiter Lauf, Anmeldung, Modul, Update, Zurück, Sicherung,
  Zugriffsregeln, Zertifikat mit Pebble, Assistent bis Echotest mit einem Testtelefon).
- Ein echter leerer x86-Server (Stoppuhr „unter 30 Minuten“) ist von hier aus nicht möglich und bleibt offen.

## 9. Was offen bleibt

Ausrollen des zentralen Push-Dienstes; Test auf einem echten Server; Test der App-Entschlüsselung auf dem
iPhone; Jitsi-Modul (TP 6); Kopplung von Standort-Proxy und Reserve (TP 4/5).
