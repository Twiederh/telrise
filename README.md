# CME Web – Weboberfläche für Cisco Call Manager Express (SIP)

Zeigt den Status der SIP-Trunks, Dial-Peers, SIP-Telefone und Rufnummern
und legt Rufnummern (`voice register dn`) und Telefone (`voice register pool`) an,
bearbeitet oder löscht sie – einschließlich Shared Lines.
Der Container verbindet sich per SSH (netmiko) mit dem Router.

Zum Stack gehören außerdem Voicemail (Asterisk), Gesprächsaufzeichnung (telrise-recorder) und
**Telrise Softphone** – das eigene Softphone für iPhone, iPad und Mac (Ordner [`softphone/`](softphone/README.md))
mit Push-Gateway (Flexisip) und push-relay. Eingerichtet wird es im Tab **Softphone**.

| Container | Netz | Ports auf dem Docker-Host |
|---|---|---|
| telrise | Bridge / Traefik | 8080 (ohne Traefik), 8081 Telefondienste |
| telrise-voicemail (Asterisk) | Bridge | UDP 5060, UDP 10000–10049 |
| telrise-recorder | Bridge | UDP/TCP 5070, UDP 10100–10139 |
| telrise-whisper | Bridge | – |
| telrise-flexisip | Host | TCP/UDP `SIP_GW_PORT` (5062) |
| telrise-push-relay | Host | TCP `RELAY_LOCALPUSH_PORT` (5072), 127.0.0.1:8092 |

## Version

Die Version steht in der Datei `VERSION` (jetzt `1.0.0`) und gilt für alle Teile:

- **Server und Proxy:** Der Workflow gibt sie den Images als `TELRISE_VERSION` mit (Label `org.opencontainers.image.version`). Die Weboberfläche zeigt sie im Kopf, `/api/meta` und `/client/v1/info` liefern sie im Feld `version`. Images bleiben mit dem Commit-SHA getaggt, Updates über den Agent laufen weiter nach SHA.
- **Softphone iOS/Mac:** `MARKETING_VERSION` aus `softphone/Konfiguration.xcconfig` (liest `build.command` aus `VERSION`), Build-Nummer = Anzahl der Commits.
- **Android:** `versionName` = `VERSION` plus Commit-Anzahl, `versionCode` = Commit-Anzahl.
- **Windows:** Versionsinfo in `softphone/windows/res/app.rc` (von Hand angleichen).

Eine neue Version: `VERSION`, `TELRISE_VERSION` in `softphone/Konfiguration.xcconfig` und `app.rc` ändern.

## Installation mit Portainer

1. **Stacks → Add stack**, Name z. B. `telrise`
2. **Build method: Repository**
   - Repository URL: `https://github.com/<benutzer>/telrise`
   - Repository reference: `refs/heads/main`
   - Compose path: `docker-compose.yml`
   - Bei einem privaten Repo: **Authentication** einschalten, GitHub-Benutzername
     und ein Personal Access Token (Leserechte auf das Repo) eintragen
3. Unter **Environment variables** eintragen:

| Variable | Beispiel | Bedeutung |
|---|---|---|
| `CME_HOST` | `192.168.10.4` | IP des Routers |
| `CME_USER` | `admin` | SSH-Benutzer (privilege 15) |
| `CME_PASSWORD` | | SSH-Passwort |
| `CME_SECRET` | | enable-Passwort, nur falls nötig |
| `TELRISE_WEB_USER` | `admin` | Login für die Weboberfläche |
| `TELRISE_WEB_PASS` | | Passwort für die Weboberfläche |
| `TELRISE_WEB_PORT` | `8080` | Port auf dem Docker-Host |
| `TELRISE_DEMO` | `false` | `true` = Beispieldaten statt Router |
| `VM_HOST_IP` | `192.168.10.110` | LAN-IP des Docker-Hosts (Voicemail, Aufzeichnung, Push-Gateway) |
| `SIP_GW_NAME` | `sip-gw.example.de` | DNS-Name des Push-Gateways für die Apps (optional) |
| `APNS_TEAM_ID` | `ABCDE12345` | Apple-Team-ID (Vorbelegung im Tab Softphone, optional) |
| `IMAGE_PREFIX` | `ghcr.io/example` | Woher die Images kommen (eigener Fork: `ghcr.io/<account>`) |

4. **Deploy the stack**. Portainer baut nichts selbst, sondern holt fertige Images aus der GitHub
   Container Registry. Gebaut werden sie von GitHub Actions (`.github/workflows/images.yml`) bei jedem
   Push auf `main` – Flexisip beim ersten Mal aus den Quellen (dauert), danach aus dem Cache.
5. Öffnen: `http://<docker-host>:8080`

**Updates:** Änderungen pushen, warten, bis unter GitHub → **Actions** der Lauf „Images“ grün ist, dann im
Stack **Pull and redeploy** mit **„Re-pull image and redeploy“**.
Die Dienste tragen das Label `com.centurylinklabs.watchtower.enable=false`: Ein laufender Watchtower
lässt sie in Ruhe, damit kein neues Image den Stack mitten in einem Gespräch neu startet.

**Eigene Kopie (Fork):** Actions im Fork einschalten, einmal pushen; die Images landen unter
`ghcr.io/<account>/…`. Unter GitHub → Packages jedes Paket auf **Public** stellen (oder in Portainer
unter Registries ghcr.io mit einem Token eintragen) und im Stack `IMAGE_PREFIX=ghcr.io/<account>` setzen.

**Selbst bauen** (ohne GitHub, z. B. zum Testen):
`docker compose -f docker-compose.yml -f docker-compose.build.yml up -d --build`.

## Hinter Traefik

Für einen vorhandenen Traefik (v3) gibt es `docker-compose.traefik.yml`.
Die Oberfläche ist nur über Traefik erreichbar; veröffentlicht wird nur Port 8081 für die
Telefondienste (siehe „Visual Voicemail am Telefon“). Die Datei hängt den Container ins Traefik-Netz
und setzt die Labels für HTTPS, die Weiterleitung von HTTP auf HTTPS,
eine IP-Allowlist (nur LAN) und Sicherheits-Header.

In Portainer als **Compose path** `docker-compose.traefik.yml` angeben und
zusätzlich zu den Variablen oben setzen:

| Variable | Standard | Bedeutung |
|---|---|---|
| `TELRISE_DOMAIN` | – (Pflicht) | Hostname, z. B. `telrise.example.de` |
| `TRAEFIK_NETWORK` | `proxy` | Docker-Netz, in dem Traefik hängt (muss existieren) |
| `TRAEFIK_ENTRYPOINT_HTTPS` | `websecure` | HTTPS-Entrypoint von Traefik |
| `TRAEFIK_ENTRYPOINT_HTTP` | `web` | HTTP-Entrypoint (für die Weiterleitung) |
| `TRAEFIK_CERTRESOLVER` | `letsencrypt` | Name des Certresolvers in Traefik |
| `TRAEFIK_ALLOW` | private Netze | Erlaubte Quell-IPs, kommagetrennt |

Hinweise:
- Traefik v2: in der Datei `ipallowlist` durch `ipwhitelist` ersetzen.
- Bei einem Wildcard-Zertifikat ohne Certresolver die Zeile mit
  `tls.certresolver` entfernen.
- Steht Traefik hinter einem weiteren Proxy oder NAT, sieht die Allowlist
  dessen IP. Dann `TRAEFIK_ALLOW` anpassen oder die Zeile entfernen.
- Der Login der Seite (`TELRISE_WEB_USER`/`TELRISE_WEB_PASS`) bleibt zusätzlich aktiv.

## Anmeldung mit Authentik / Pocket-ID (OIDC)

Die Seite kann sich per OpenID Connect bei einem oder mehreren Anbietern
anmelden. Auf der Login-Seite erscheint dann je Anbieter ein Knopf. Der lokale
Benutzer (`TELRISE_WEB_USER`/`TELRISE_WEB_PASS`) bleibt als Notzugang erhalten, falls er
gesetzt ist – lässt man ihn weg, geht es nur noch per OIDC.

| Variable | Beispiel | Bedeutung |
|---|---|---|
| `TELRISE_PUBLIC_URL` | `https://telrise.example.com` | Öffentliche URL, daraus wird die Redirect-URI gebildet |
| `TELRISE_SECRET_KEY` | (lange Zufallszeichenkette) | Schlüssel für das Session-Cookie; sonst nach Neustart neu anmelden |
| `OIDC_PROVIDERS` | `authentik,pocketid` | Aktive Anbieter |
| `OIDC_AUTHENTIK_ISSUER` | `https://auth.example.de/application/o/cme/` | Issuer von Authentik |
| `OIDC_AUTHENTIK_CLIENT_ID` / `_CLIENT_SECRET` | | Aus dem Authentik-Provider |
| `OIDC_POCKETID_ISSUER` | `https://id.example.de` | Issuer von Pocket-ID |
| `OIDC_POCKETID_CLIENT_ID` / `_CLIENT_SECRET` | | Aus dem Pocket-ID-Client (Secret leer bei „Public Client“) |
| `OIDC_POCKETID_SCOPES` | `openid email profile groups` | Standard; `groups` liefert die Gruppen |
| `OIDC_ALLOWED_GROUPS` | `telrise-admins` | Optional: nur Mitglieder dieser Gruppen |
| `OIDC_ALLOWED_USERS` | `admin@example.de` | Optional: nur diese Benutzer (E-Mail oder Benutzername) |

Sind `OIDC_ALLOWED_GROUPS` und/oder `OIDC_ALLOWED_USERS` gesetzt, reicht es, wenn
eine der beiden Bedingungen passt. Ohne beide darf jeder rein, den der Anbieter
anmeldet – dann den Zugriff im Anbieter selbst einschränken.

Redirect-URIs, die im Anbieter eingetragen werden müssen:
```
https://telrise.example.com/auth/callback/authentik
https://telrise.example.com/auth/callback/pocketid
```
(Der letzte Teil ist der Name aus `OIDC_PROVIDERS`.) Wer zusätzlich direkt über
Port 8080 zugreift, trägt `http://<docker-host>:8080/auth/callback/...` ebenfalls
ein – oder nutzt dort den lokalen Benutzer.

### Authentik

1. **Applications → Providers → Create → OAuth2/OpenID Provider**
   - Client type: *Confidential*
   - Redirect URIs: `https://telrise.example.com/auth/callback/authentik`
   - Signing Key: ein Zertifikat auswählen (z. B. „authentik Self-signed Certificate“),
     damit die ID-Tokens mit RS256 signiert werden
   - Client ID und Client Secret notieren
2. **Applications → Create**, Slug z. B. `cme`, Provider aus Schritt 1
3. Optional unter *Policy / Group / User Bindings* nur eine Gruppe zulassen
4. Issuer: `https://<authentik-host>/application/o/cme/`

Authentik schickt die Gruppen im Scope `profile` mit, `OIDC_ALLOWED_GROUPS`
funktioniert also ohne weitere Einstellung.

### Pocket-ID

1. **OIDC Clients → Add OIDC Client**, Name `CME`
2. Callback URL: `https://telrise.example.com/auth/callback/pocketid`
3. Optional *Public Client* aktivieren – dann `OIDC_POCKETID_CLIENT_SECRET` leer
   lassen, die Anmeldung läuft dann nur mit PKCE
4. Optional unter *Allowed User Groups* nur bestimmte Gruppen zulassen
5. Issuer: `https://<pocket-id-host>`

Der Container muss die Issuer-URL selbst erreichen können (Discovery und
Token-Abruf laufen vom Server aus).

## Mit docker compose auf der Kommandozeile

```
cp .env.example .env     # Werte eintragen
docker compose up -d --build
```

## Betrieb ohne CME

telrise kann auch ohne Cisco-Router arbeiten: Asterisk ist dann die Telefonanlage, Kamailio nimmt die Geräte an.
Das ist ein eigener Stack, `docker-compose.anlage.yml`. Am Betrieb mit CME ändert er nichts.

1. Neben `docker-compose.anlage.yml` eine Datei `.env` anlegen:

| Variable | Bedeutung |
|---|---|
| `HOST_IP` | LAN-Adresse des Docker-Hosts |
| `AMI_SECRET` | beliebiges langes Kennwort zwischen telrise und Asterisk |
| `TELRISE_WEB_USER`, `TELRISE_WEB_PASS` | Anmeldung an der Oberfläche |
| `SIP_DOMAIN` | SIP-Domain der Geräte (Vorgabe `anlage.local`) |
| `APNS_TEAM_ID` | Apple-Team-ID für Push an iOS (optional) |
| `NETZ` | erste drei Stellen des internen Netzes, falls `172.30.77` belegt ist |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM` | Mailserver für Sprachnachrichten und QR-Codes (optional, Port 587 = STARTTLS, 465 = TLS) |
| `WHISPER_URL` | Whisper-Dienst für die Abschrift in der E-Mail, z. B. `http://whisper:9000` (optional) |

2. `docker compose -f docker-compose.anlage.yml up -d`
3. `http://<HOST_IP>:8080` öffnen und im Tab **Anlage** einrichten:
   - **Standort** mit Ortsvorwahl, ohne sie gehen Ortsnummern ohne Vorwahl nicht
   - **Anschlüsse** (interne Nummern), **Gruppen** und **Geräte**
   - **Leitung** zum Anbieter, zur Fritz!Box oder zu einer TK-Anlage
   - **Rufnummern** mit ihrem Ziel und je Anschluss die Nummer, die beim Angerufenen erscheint
   - **Notrufleitung** je Standort

Oben im Tab stehen Hinweise, solange etwas fehlt, zum Beispiel eine Notrufleitung.

- **Anrufe von draußen kommen nicht an, obwohl die Leitung angemeldet ist:** Manche Anbieter nennen nur den Namen des
  Kontos statt der gerufenen Nummer. Dann an der Leitung „Gerufene Nummer bei Anrufen von draußen“ auf „Nur der
  Kontoname“ stellen. Die Leitung kann dann nur eine Rufnummer haben.
- **Grenzen je Leitung:** Minuten pro Tag, gleichzeitige Gespräche, Ausland und teure Sondernummern nur mit Freigabe.
  110 und 112 gehen immer.
- **Halten:** Hält ein Gerät ein Gespräch, können die anderen Geräte der Nummer es übernehmen, Tischtelefone durch
  Abheben beim kurzen Klingeln oder mit `*8`.
- **Voicemail:** Beim Anschluss oder bei der Gruppe unter „Bearbeiten“ den Haken **Postfach** setzen und eine PIN vergeben.
  Anrufe gehen nach der Klingelzeit ins Postfach, sofort bei besetzt, abgelehnt oder wenn kein Gerät angemeldet ist. Abhören
  in der App, auf der Benutzerseite oder am Telefon: `*98` öffnet das eigene Postfach ohne PIN, `*98<Nummer>` ein anderes
  mit PIN, etwa `*9830` das der Gruppe 30. Eigene Ansagen nimmt man über `*98` auf. Mitglieder sehen die Nachrichten ihrer
  Gruppen; was einer löscht, ist für alle weg. Solange jemand ein Postfach am Telefon abhört, lässt sich dort sonst nichts
  löschen. Tischtelefone zeigen neue Nachrichten an, wenn sie das können. Die Nachrichten liegen im Volume `spool`. Höchstens 3 Minuten je Nachricht und
  100 je Postfach.
- **Geprüft** ist bisher ein Anbieter (Deutsche Giganetz). Fritz!Box, TK-Anlage, andere Anbieter und der Notruf liefen nur
  gegen ein simuliertes Amt, TCP und TLS zum Anbieter noch gar nicht.
- **Fehlt noch:** Aufzeichnung, Ansagemenüs und Konferenzen ohne CME.
- **Besetztanzeige** (17.12., in `main`, noch nicht ausgerollt): Die Apps zeigen die Liste „Kollegen“ mit frei, klingelt, spricht, gehalten, im Termin
  oder unbekannt. Jeder Benutzer stellt auf seiner Seite (`/me`, Karte „Besetztanzeige“) „Unsichtbar“ und Kalender
  (ICS-Link oder CalDAV) je eigener Nummer ein; der Administrator verbirgt Anschlüsse oder macht sie fest unsichtbar im Tab
  Benutzer. Mit CME zeigt sie nur frei und spricht. Heranholen (`**<Nummer>`) gibt es nur ohne CME. Einzelheiten und Grenzen:
  `docs/superpowers/specs/2026-12-17-besetztanzeige-bericht.md`.
- **KI-Empfang** (18.12., noch nicht ausgerollt): Ein Assistent nimmt Anrufe an, fragt, wen der Anrufer sprechen will,
  und stellt an die Tischtelefone, mit Ankündigung an die App der Person (annehmen mit Taste 1) oder ins Postfach.
  Einrichten:
  1. Im Stack muss `ARI_PASS` gesetzt sein (beliebiges langes Kennwort; die Installation erzeugt es mit `install.sh`,
     nach einem Update ohne den Wert einmal `install.sh` erneut laufen lassen). Ohne `ARI_PASS` sagt die Anlage nur
     „nicht erreichbar“ an und nimmt eine Nachricht auf.
  2. Tab **KI-Empfang**: Modell (OpenAI Realtime oder Google Gemini Live) und dessen API-Schlüssel, Personen mit
     Anschluss und Home-Assistant-Entität (`person.…`), Home-Assistant-Adresse und ein langlebiges Zugriffstoken
     (Profil in Home Assistant → Sicherheit), Liste der Nummern, die direkt durchgestellt werden, Nachtzeiten.
     „Prüfen“ zeigt, ob Agent und Home Assistant erreichbar sind.
  3. Tab **Anlage**, Rufnummern: Ziel „KI-Empfang“ für die gewünschte Nummer.
  Es wird nichts aufgezeichnet. Ton und Inhalt des Gesprächs gehen an OpenAI bzw. Google. Einzelheiten und Grenzen:
  `docs/superpowers/specs/2026-12-18-ki-empfang-bericht.md`.

## Installation auf einem eigenen Server

Stand B4 (16.12.): Ein Befehl richtet die Anlage ohne CME auf einem leeren Server ein, mit Traefik, Zertifikat, zweitem Faktor für die Verwaltung von außen, einem Assistenten bis zum ersten Anruf und Push für iPhones über einen zentralen Dienst.

```
curl -fsSL https://raw.githubusercontent.com/example/telrise/main/installation/install.sh | sudo bash
```

**Mit KI-Unterstützung:** Der Skill `.claude/skills/telrise-anlage-installieren/` führt Claude Code durch Vorprüfung, `install.sh`, Assistent, Proxys und Fehlersuche. Im geklonten Repo lädt Claude Code ihn selbst; sonst auf dem Rechner mit Claude Code:
```
mkdir -p ~/.claude/skills/telrise-anlage-installieren/scripts && cd ~/.claude/skills/telrise-anlage-installieren && curl -fsSLO https://raw.githubusercontent.com/example/telrise/main/.claude/skills/telrise-anlage-installieren/SKILL.md && curl -fsSL -o scripts/vorpruefung.sh https://raw.githubusercontent.com/example/telrise/main/.claude/skills/telrise-anlage-installieren/scripts/vorpruefung.sh
```
Dann in Claude Code: „Installiere den Telrise-Server auf diesem Server“ (oder per SSH auf einem anderen).

**Voraussetzungen:** Debian 12 oder 13, Ubuntu 22.04 oder 24.04, x86-64, mindestens 2 GB RAM, 10 GB frei unter `/opt`. Docker aus der Distribution (`docker.io`) ohne Compose v2, Snap-Docker und `podman-docker` lehnt das Skript ab; es nennt, was zu entfernen ist. Ohne Docker holt es Docker CE aus dem offiziellen Repository.

**Was das Skript tut:**
1. Prüft System, Platz und Ports. Belegte Ports nennt es mit dem Prozess und bricht ab: TCP 80, 443, 5060, 5061, 5062, 8080 (bzw. `WEB_PORT`), 8092; UDP 5060, 5062, 5064, 5066, 5067, 5068, 5074, 5080; 40000–40399. Liefert `ss` keine Liste (zu alt), bricht es ab, statt „Ports frei“ zu melden.
2. Wählt den neuesten Stand von `main`, für den alle Images unter `ghcr.io/example` da sind (Tag = Commit-SHA, nie `latest`).
3. Legt `/opt/telrise` an (`TELRISE_ZIEL` ändert den Ort): `docker-compose.yml`, `.env` (Zufallsgeheimnisse, Rechte 0600), `version`.
4. Zieht die Images, legt das Einmal-Passwort ab und startet den Stack (Projekt `telrise`, ältere Installationen `cme` – steht in `.env` als `TELRISE_PROJEKT`; Container `telrise-*`). Es wartet bis zu 5 min auf `/healthz`.

**Erste Anmeldung:** Am Ende nennt das Skript die Adresse (`http://<Server-IP>:8080`; bei einer öffentlichen Adresse stattdessen den SSH-Tunnel, siehe unten) und das Einmal-Passwort (12 Zeichen). Benutzer ist `admin`. Nach der Anmeldung verlangt die Seite ein neues Passwort (mindestens 10 Zeichen); danach ist das Einmal-Passwort ungültig und die Datei gelöscht. Bis dahin sind alle Abfragen außer der Anmeldung gesperrt. Das Passwort steht auch im Protokoll `/var/log/telrise-install.log` (Rechte 0600). Nach der ersten Anmeldung löschen: `rm /var/log/telrise-install.log`.

**Web, Zertifikat und Zugriff (B2):** Traefik nimmt TCP 80 und 443 (nur IPv4) an. Bis ein Zertifikat da ist, läuft die Verwaltung über HTTP; `http://<Server-IP>:8080` bleibt als Rückfallweg im LAN.
- **Zugriffsregeln:** `/client/v1/` (die Apps) ist von überall erreichbar. Die Verwaltung nur aus `VERWALTUNG_NETZE` (Standard: private Netze, `127.0.0.0/8`; leer = Standard, änderbar in `.env`) und von der eigenen Adresse des Servers (`HOST_IP`, immer, auch bei ungültiger Liste). Der Docker-Host selbst gilt über 80/443 als „außen“, dort `WEB_PORT` benutzen. Von öffentlichen Adressen nimmt telrise die Verwaltung nur über Traefik mit HTTPS an (Port 443); direkt an `WEB_PORT` oder über HTTP (Port 80) antwortet es 403 „Von außen nur über HTTPS“. Über Port 80 bleibt die Verwaltung immer auf `VERWALTUNG_NETZE` beschränkt. IPv6 von außen wird noch nicht bedient.
- **Zertifikat:** Tab Anlage, Karte Zertifikat. Methode „HTTP (Port 80)“ braucht einen A-Eintrag des Namens auf diesen Server und offenen Port 80 aus dem Internet. „DNS-Anbieter“ geht auch ohne offenen Port. Nach der Ausstellung setzt telrise den Namen als SIP-Gateway: Kamailio und telrise starten einmal neu, Kamailio hört dann auch auf TCP 5060, TLS 5061 und UDP 5067 (Firewall freigeben). Erneuerung läuft selbst, ohne Neustart. Klappt die Ausstellung nicht, bleiben altes Zertifikat und Einstellungen und die Karte zeigt den Fehler. rtpengine bekommt `SIP_GW_NAME`/`SIP_PUBLIC_DOMAIN` ebenfalls und schreibt die öffentliche Adresse (A-Eintrag des Namens über 1.1.1.1) ins SDP; löst der Name dort nicht auf, `SIP_PUBLIC_IP=<Adresse>` von Hand in `.env` eintragen und `docker compose -p cme up -d rtpengine`.
- **Benutzer aus dem AD, Anmeldung über Pocket ID:** Tab „Anmeldung“.
  1. In Pocket ID einen OIDC-Client anlegen und die Callback-Adresse aus der Karte eintragen (jede Adresse, unter der telrise geöffnet wird). Adresse, Client-ID und Client-Secret in der Karte eintragen, „Testen“, einschalten. Benutzer sollten ihre E-Mail-Adresse in Pocket ID nicht selbst ändern dürfen.
  2. Im AD ein Konto nur zum Lesen anlegen. Server, Suchbasis, Konto, Kennwort und, bei eigener Zertifizierungsstelle, deren Zertifikat (PEM) eintragen. „Speichern und Vorschau“ zeigt, wer dazukommt und welcher Anschluss zur Telefonnummer passt. Nach „Übernehmen“ gleicht telrise stündlich ab. Im AD darf jeder Benutzer seine Telefonnummer ab Werk selbst ändern: Einen Anschluss, den schon ein anderer hat, ordnet telrise deshalb nie von selbst zu (Hinweis im Tab), einen freien schon. Wer das nicht will, nimmt den Benutzern im AD das Schreibrecht auf das Feld.
  Wer im AD fehlt oder deaktiviert ist, wird gesperrt; seine Telefone laufen weiter. Die Anmeldung über Pocket ID geht nur aus dem eigenen Netz, `admin` bleibt davon unabhängig.
- **Verwaltung von außen:** Karte „Anmeldung und Zugriff“. Aus (Standard) lehnt telrise Anmeldungen von öffentlichen Adressen ab. Einschalten geht nur mit Zertifikat, eingerichtetem zweitem Faktor (Authenticator-App, TOTP, 6 Ziffern) und Passwort. Dann braucht jede Anmeldung von außen Passwort und Code; ein Code gilt nur einmal. Nach 10 falschen Passwörtern oder 5 falschen Codes von außen ist die Anmeldung von außen 15 min gesperrt (für alle, das LAN nie). Sitzungen über OIDC gelten von außen nie. Über HTTPS trägt das Sitzungs-Cookie `Secure`. Ein neues Passwort beendet alle anderen Sitzungen von außen. Anmeldungen von außen laufen über einen eigenen Traefik-Router `/auth/` mit Ratenbegrenzung 10/40; während der Sperre antwortet telrise sofort mit 429, die Pause von 1 s nach einem Fehlversuch gibt es für höchstens 4 Anfragen gleichzeitig.
- **Ports neu:** TCP 80, 443 (Traefik), TCP 5060, 5061, UDP 5067 (Kamailio, erst nach dem ersten Zertifikat).

**Assistent, Module und Status (B3):** Nach dem eigenen Passwort öffnet die Anlage `/einrichtung`. Der Assistent führt durch sechs Schritte, jeder lässt sich überspringen und später wiederholen:
1. **Name und Zertifikat:** Name, DNS-Prüfung, Zertifikat ausstellen (wie die Karte Zertifikat).
2. **Anbindung:** Leitung zu einem Anbieter oder nur intern.
3. **Nummern und Benutzer:** Anschlüsse, Rufnummern, Benutzer.
4. **Module:** ein oder aus, siehe unten.
5. **Push:** eigener APNs-Schlüssel (Tab Softphone) oder Schlüssel für den zentralen Push-Dienst, siehe unten.
6. **Testanruf:** Der Assistent legt ein Gerät samt Zugang an (bei einer App als QR-Code). Ist das Telefon schon eingerichtet, genügt `*43`; „Neues Kennwort erzeugen“ macht einen neuen Zugang. Nach der Anmeldung (bis zu 20 Sekunden) `*43` wählen: Man hört sich selbst, der Assistent erkennt den Anruf und schließt ab. `*43` gibt es auch später als Echotest an jedem Gerät mit Anschluss.

Der Tab **Module** schaltet Voicemail, Ansagemenü, Konferenzen und Telefonbuch (Daten bleiben beim Ausschalten, Karten verschwinden; was noch benutzt wird, lässt sich nicht ausschalten) sowie Spracherkennung, Aufzeichnung und Abschrift (eigene Container, über den Agent, mit Angabe von RAM und Platz). Der Tab **Einrichtung** zeigt den Stand aller Schritte (Zertifikat, DNS, Ports, Leitung, Notruf, Push, Mail, Agent, Platz; mit Schlüssel für den zentralen Push-Dienst zusätzlich dessen Zustand). Die Ports von außen (TCP 80, 443, 5060, 5061) prüft der zentrale Push-Dienst; ohne Schlüssel bleibt die Zeile aus.

**Push über den zentralen Dienst (B4):** iPhones klingeln nur über Apples Push (APNs). Wer keinen eigenen APNs-Schlüssel hat, trägt im Assistenten oder im Tab Softphone (Karte „Zentraler Push-Dienst“) einen Schlüssel für den zentralen Push-Dienst ein (`cpz1.…`, vergibt der Betreiber des Dienstes). Der örtliche Relay reicht die Pushes dann dorthin weiter. Der Dienst sieht nur Geräte-Token, Anrufkennung und verschlüsselte Daten: Name und Nummer des Anrufers verschlüsselt die Anlage je Gerät (AES-256-GCM), den Schlüssel bekommt die App nur über HTTPS bei der Einrichtung. Ältere Apps und App-Einrichtungen über HTTP bekommen sie weiter im Klartext, ebenso Mitteilungen wie „Gehalten“. Die Anlage prüft den Dienst alle 5 Minuten, zeigt Ausfälle auf der Statusseite und schickt nach 10 Minuten Ausfall eine Mail (an „Meldung an“, sonst an die Adresse aus der Zertifikatskarte; nur mit eingerichtetem Mailversand). Adresse des Dienstes: `PUSH_ZENTRALE_URL` in `.env` (Standard `https://push.example.com`), danach `docker compose -p cme up -d relay web`. Zieht ein iPhone zu einer neu installierten Anlage um, nimmt der Dienst sein Token erst an, wenn die alte Anlage das Gerät gelöscht hat oder ihr Schlüssel gesperrt ist. Der zentrale Dienst selbst (`push-zentrale/docker-compose.yml`) ist noch nicht in Betrieb.

**Die Verwaltung gehört nicht ins offene Internet.** Port 8080 in der Firewall des Anbieters gesperrt lassen. Auf einem Server mit öffentlicher Adresse (VPS) per SSH-Tunnel arbeiten: `ssh -L 8080:<HOST_IP>:8080 <benutzer>@<server>`, dann im Browser `http://localhost:8080`. Die Anfragen kommen dann von `HOST_IP` und zählen als Verwaltungsnetz. Das Skript nennt den Befehl bei einer öffentlichen Adresse.

**Zweiter Lauf:** Das Skript lässt sich jederzeit erneut starten. Es repariert und ergänzt (auch einen Ordner `traefik/traefik.yml`, den Docker anlegt, wenn Traefik ohne die Datei startete), ändert aber weder Geheimnisse in `.env` noch Daten und sucht keine neue Version. Ist das Einmal-Passwort noch nicht ersetzt, nennt es dasselbe erneut. Solange der Dienste-Agent einen Auftrag (Update, Zurück, Sicherung) ausführt, bricht es ab.

**Updates:** Im Tab Anlage, Karte „Dienste und Updates“. Sie zeigt die Version, neuere Stände von `main` (bis zu 10 min alt, „Nach Updates suchen“ fragt neu), die Dienste (Neustart, Protokoll) und die Sicherungen.
- „Update auf diese Version“ sichert zuerst, spielt dann die neuen Images ein und prüft `/healthz`. Wird die Anlage nicht binnen 5 min gesund, geht sie selbst mit der Sicherung auf die alte Version zurück.
- „Zurück zur vorigen Version“ spielt die Sicherung von vor dem Update ein. **Was seitdem geändert wurde (Anschlüsse, Nachrichten, Einstellungen), geht dabei verloren. Auch das Passwort von `admin` ist danach wieder das von damals.**
- Sicherungen liegen in `/opt/telrise/sicherungen/<Datum>-<Zeit>-<sha7>.tar.gz` (Volumes `config softphone kamailio asterisk spool`, dazu `.env` und `docker-compose.yml`; keine Aufnahmen). Die letzten 5 bleiben, dazu die Sicherung des letzten Updates (für „Zurück“). Sie enthalten alle Geheimnisse aus `.env` und sind nur für root lesbar (Ordner 0700, Dateien 0600).
- Module mit eigenem Container (Spracherkennung, Aufzeichnung, Abschrift) schaltet der Agent über Compose-Profile, im Tab „Module“.

Laufende Gespräche brechen bei einem Update ab.

## Ohne Docker (zum Testen auf dem Mac)

```
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python3 telrise.py --host 192.168.10.4 --user admin      # http://127.0.0.1:8080
.venv/bin/python3 telrise.py --demo                                 # ohne Router
```

## Was die Seite an den Router schickt

Rufnummer anlegen (nächster freier DN-Tag):
```
voice register dn <tag>
 number <nummer>
 name <name>
 label <beschriftung>
```

Telefon anlegen (nächster freier Pool-Tag):
```
voice register pool <tag>
 id mac <mac>
 type <typ>
 number 1 dn <dn> ...
 dtmf-relay rtp-nte
 codec g711alaw
 username <benutzer> password <passwort>
 description <beschreibung>
voice register global
 create profile
```

Telefon bearbeiten: Es werden nur geänderte Werte geschickt (z. B. `type`,
`description`, `no number 2 dn 5` / `number 2 dn 7`, bei neuer MAC erst
`no id mac <alt>`), danach `create profile` und optional `restart` für den Pool.

Rufnummer bearbeiten: `number`, `name`/`no name`, `label`/`no label` und
Shared Line; danach `create profile` und optional `restart` für alle Telefone,
auf denen die Nummer liegt.

Telefon löschen: `no voice register pool <tag>`, danach `create profile`. Die
Rufnummern des Telefons bleiben erhalten.

Rufnummer löschen: Hängt die Nummer noch an Telefonen, wird sie dort zuerst mit
`no number <n> dn <tag>` entfernt (die Seite fragt vorher nach), dann
`no voice register dn <tag>`, `create profile` und `restart` der betroffenen Telefone.

### Fremdgeräte (z. B. Gigaset-Basisstation)

Im CME-Modus erkennt der Router **alle** Telefone nur an der MAC-Adresse, auch
Fremdgeräte (`id ip …` lehnt er mit „CME mode only accept mac address“ ab). Für eine
Gigaset-Basis also die MAC der Basis eintragen (Aufkleber oder Gigaset-Weboberfläche)
und als Typ „Fremdgerät (ohne Typ)“ wählen:
```
voice register pool <tag>
 id mac 7C2F.8011.2233
 number 1 dn <dn>
 number 2 dn <dn> ...
 dtmf-relay rtp-nte
 codec g711alaw
 username <benutzer> password <passwort>
 description Gigaset
```
CME verlangt für das SIP-Passwort 6–15 Buchstaben/Ziffern ohne Sonderzeichen, mit
mindestens einer Ziffer, einem Groß- und einem Kleinbuchstaben. Ein leer gelassenes
Passwort erzeugt die Seite passend dazu. Am Gerät je Mobilteil bzw.
VoIP-Verbindung eintragen:

| Gigaset | Wert |
|---|---|
| Domain / Registrar / Proxy | IP des Routers, Port 5060 |
| Benutzername (SIP-User) | die Rufnummer der Leitung, z. B. `110` |
| Authentifizierungsname | SIP-Benutzer aus dem Formular |
| Passwort | SIP-Passwort aus dem Formular |

Mehrere Mobilteile: je Mobilteil eine Rufnummer anlegen und alle als Leitungen
desselben Pools eintragen; sie teilen sich Authentifizierungsname und Passwort.

Damit CME die Anmeldedaten auch wirklich prüft, sollte unter
`voice register global` der Befehl `authenticate register` gesetzt sein.

### Cisco Jabber und 8945

Unter *Typ* gibt es neben den Tischtelefonen (auch **8945**) die Softclients
**Cisco Jabber** für Windows/Mac (`Jabber-CSF-Client`), iPhone (`Jabber-iPhone`) und
Android (`Jabber-Android`). Jabber hat keine feste MAC; CME erkennt es über einen
Gerätenamen:
```
voice register pool <tag>
 id device-id-name CSFMAX
 type Jabber-CSF-Client
 number 1 dn <dn>
 username <benutzer> password <passwort>
```
Üblich sind die Präfixe `CSF` (Windows/Mac), `TCT` (iPhone) und `BOT` (Android) plus
Benutzername. In Jabber denselben Gerätenamen, als Server die IP des Routers sowie
SIP-Benutzer und SIP-Passwort eintragen.

### Single Number Reach (SNR)

Beim Anlegen oder Bearbeiten einer Rufnummer lässt sich **Single Number Reach** einschalten: Klingelt die
Nummer, ruft CME nach einer einstellbaren Verzögerung zusätzlich ein externes Telefon (Handy) über den
SIP-Trunk an. Die Oberfläche setzt dafür in `voice register dn`:

```
 mobility
 snr 01701234567 delay 5 timeout 20 [cfwd-noan <nummer>]
 snr ring-stop                 # Tischtelefon verstummt, wenn das Handy abnimmt
 snr calling-number local      # am Handy die eigene Nummer statt des Anrufers zeigen
 snr answer-too-soon 2         # sofort "abgenommene" Anrufe (Handy-Mailbox) verwerfen
```

Die Handynummer muss so eingetragen werden, wie ein Telefon sie wählen würde, also passend zu einem
ausgehenden Dial-Peer. Viele Provider lehnen eine fremde Absendernummer ab; dann
„eigene Rufnummer anzeigen“ aktivieren. Am Handy angenommene Gespräche lassen sich am Tischtelefon mit
*Fortsetzen* zurückholen.

**Mobility-Taste am Telefon:** Im Formular „Telefon anlegen/bearbeiten“ legt der Haken
*Mobility-Taste* ein Softkey-Template an (oder nimmt ein vorhandenes mit Mobility) und hängt es an den Pool:
```
voice register template 1
 softkeys idle Redial Newcall Cfwdall Pickup DND Mobility
 softkeys connected Hold Endcall Trnsfer Confrn Park Mobility
voice register pool <tag>
 template 1
```
Mit der Taste schaltet man SNR am Telefon ein und aus; während eines Gesprächs schiebt sie das Gespräch
aufs Handy. Nutzt ein Pool schon ein anderes Template, ändert die Seite nichts und meldet das. Nicht
möglich bei 6901, ATA, Jabber und Fremdgeräten.

### Hintergrundbilder und Klingeltöne

Die Karten **Hintergrundbilder** und **Klingeltöne** zeigen, was die Telefone per TFTP
angeboten bekommen (aus `Desktops/800x480x24/List.xml` bzw. `RingList.xml`), mit
Vorschaubild bzw. Anhören, und laden neue Dateien hoch:

- **Bilder** (JPG, PNG, …) werden mittig auf 800×480 zugeschnitten und als PNG
  (8 Bit RGB, ohne Metadaten) gespeichert, dazu ein Vorschaubild 139×109. Passend für
  8811/8841/8845/8851/8861/8865.
- **Klingeltöne** (MP3, WAV, M4A, auch die Tonspur eines Videos) werden ins Cisco-Format
  umgerechnet: 8 kHz, µ-law, mono, höchstens 16080 Byte (gut 2 Sekunden). Stille am
  Anfang wird abgeschnitten; mit *Start ab Sekunde* lässt sich ein Ausschnitt wählen.

Die Seite lädt die Dateien per SCP in den Flash (`ip scp server enable` nötig), setzt
die `tftp-server`-Aliase und schreibt die Listen neu (`RingList.xml`,
`Ringlist-wb.xml` und – falls vorhanden – `DistinctiveRingList.xml`). Die Verzeichnisse
werden aus den vorhandenen Aliasen der Listen ermittelt; gibt es keine, gilt
`bootflash:/its` (änderbar mit `CME_MEDIA_DIR`). Beim Löschen werden Eintrag, Datei und
Alias entfernt. Danach wie immer „Konfiguration speichern“.

Vorschaubilder und Klingeltöne liest die Seite nur einmal vom Router (das Auslesen über
SSH ist langsam) und speichert sie lokal in `media-cache` im Volume `vm-config`
(anderer Ort mit `CME_MEDIA_CACHE`). Fehlende Dateien holt sie im Hintergrund; neu
hochgeladene landen gleich im Cache. Alle 30 Minuten vergleicht sie die Dateigrößen mit
dem Router und holt geänderte Dateien neu.

### Codec-Listen

In der Karte **Codec-Listen** werden `voice class codec`-Listen angelegt, sortiert,
bearbeitet und gelöscht:
```
voice class codec <tag>
 codec preference 1 g722-64
 codec preference 2 g711alaw
 codec preference 3 g711ulaw
```
Beim Telefon wählt man unter *Codec* entweder einen einzelnen Codec (`codec …`)
oder eine Liste (`voice-class codec <tag>`). Die Tabelle zeigt, wo eine Liste
verwendet wird – auch von Dial-Peers, etwa dem SIP-Trunk. Wird eine solche Liste
geändert, wirkt das dort sofort; die Seite weist darauf hin. Beim Bearbeiten
werden erst alle alten Einträge entfernt (`no codec preference n`) und dann die
neuen gesetzt. Gelöscht werden kann eine Liste nur, wenn sie nirgends verwendet wird.

Welche Codecs der Router für Listen kennt (z. B. `opus`, `ilbc`), hängt von der
IOS-Version ab; ein unbekannter Codec wird vom Router mit einer `%`-Meldung abgelehnt.

### Sammelgruppen (Hunt Groups)

In der Karte **Sammelgruppen** werden `voice hunt-group`s angelegt, bearbeitet und
gelöscht. Eine Sammelgruppe hat eine eigene **Pilotnummer**; ruft jemand sie an,
klingeln die Mitglieder (Rufnummern/DNs):
```
voice hunt-group <tag> parallel
 pilot +4930274191283
 list 2831,2832
 timeout 30
 final 2831
 name Testnummer
```

| Art | Verhalten |
|---|---|
| Parallel | alle Mitglieder gleichzeitig |
| Nacheinander (`sequential`) | in Listenreihenfolge, immer ab dem ersten |
| Reihum (`peer`) | ab dem Mitglied nach dem zuletzt angerufenen |
| Längste Ruhezeit (`longest-idle`) | zuerst das Mitglied, das am längsten keinen Anruf hatte |

Hinweise:
- Die Pilotnummer darf keine vorhandene Rufnummer (DN) sein. Soll eine externe
  Nummer auf mehreren Geräten klingeln, bekommt jedes Gerät eine eigene interne
  Nummer und die externe Nummer wird Pilot einer parallelen Gruppe. Das ist auch
  der Weg für Fremdgeräte wie Gigaset, die bei Shared Lines nicht mitklingeln.
- Die Art lässt sich in IOS nicht ändern; die Seite löscht die Gruppe dafür und
  legt sie neu an (`no voice hunt-group <tag>`).
- Wird die Nummer eines Mitglieds geändert, passt die Seite die Liste der Gruppe an.
  Eine Rufnummer, die noch Mitglied ist, lässt sich nicht löschen.
- Ausgehende Anrufe zeigen die interne Nummer des Geräts. Soll nach außen die
  Pilotnummer erscheinen, braucht der ausgehende Dial-Peer eine Übersetzungsregel
  (`translation-profile outgoing`).

### Shared Lines

Eine Rufnummer, die auf mehreren Telefonen klingeln soll, wird im Formular
„Rufnummer anlegen/bearbeiten“ als **Shared Line** markiert:
```
voice register dn <tag>
 shared-line [max-calls <n>]
```
Erst dann lässt sie sich in „Telefon anlegen/bearbeiten“ mehreren Telefonen als
Leitung zuordnen. Nummern ohne Shared Line, die schon an einem anderen Telefon
hängen, sind in der Auswahl gesperrt. Shared Line ausschalten geht erst, wenn die
Nummer nur noch auf einem Telefon liegt.

Geänderte Konfiguration wird erst mit „Konfiguration speichern“ (`write memory`)
dauerhaft gespeichert.

**Wer klingelt mit?** CME klingelt eine Shared Line nur an den Geräten an, die die
Leitung per `SUBSCRIBE Event: dialog` abonniert haben (`show shared-line details`).
Den Teilnehmer führt CME unter dem From-URI des Abos und sucht dessen Dial-Peer über
die IP darin. Cisco-Telefone und Telrise Softphone abonnieren selbst. Für alle anderen
angemeldeten Geräte auf einer Shared Line – etwa eine Gigaset-Basis – hält telrise das
Abo stellvertretend (`sharedline.py`, Tab Telefone → „Shared Line für Fremdgeräte“):
SUBSCRIBE mit der IP des Geräts im From, NOTIFYs bestätigen, erneuern, beim Abmelden
beenden. Die Anrufe schickt CME weiter direkt an das Gerät.

Dafür muss CME telrise per UDP erreichen: `SHARED_LINE_PORT` (Standard `5074`) auf
`VM_HOST_IP` bzw. `SHARED_LINE_HOST`. Zum Ausprobieren ohne telrise:
`python3 tools/shared_line_sub.py --cme <CME-IP> --number <Nummer> --device-ip <IP des Geräts>`.

### Visual Voicemail am Telefon

Im Tab „Voicemail“ gibt es einen Telefondienst, der die Asterisk-Mailboxen ähnlich wie die
Visual Voicemail von Unity Connection am Telefon zeigt. Du siehst die Liste der Nachrichten mit
Anrufer, Zeit, Dauer und ob eine Nachricht neu ist. Du kannst Nachrichten abspielen, zurückrufen,
löschen und als gehört oder neu markieren.

- **Port:** Die Telefone sprechen nur HTTP ohne Anmeldung. Deshalb antwortet telrise dafür auf
  einem eigenen Port: `TELRISE_PHONE_PORT`, Standard `8081`. Dieser Port liefert nur `/ipphone/...` aus.
  Über den normalen Zugang (auch über Traefik) sind diese Pfade gesperrt.
- **Erkennung:** Ein Telefon wird an seiner IP-Adresse erkannt
  (`show voice register pool all brief`). Es sieht nur die Mailboxen seiner eigenen Leitungen.
- **Abspielen:** telrise schickt die Aufnahme per RTP (G.711 µ-law) an das Telefon. Das Telefon
  bekommt dazu `RTPRx:<eigene IP>:20480` und spielt den Ton über Hörer oder Lautsprecher ab.
  Nach dem Abspielen ist die Nachricht als gehört markiert.
- **Tasten:** Die Karte trägt die Adresse als `servicesURL` (Taste Dienste/Anwendungen)
  und/oder als `messagesURL` (Taste Nachrichten) in die Telefon-Konfiguration ein. Das geschieht
  als Anpassung, die nach „create profile“ erhalten bleibt.

### Telefonbuch, Namen beim Klingeln, Verzeichnis und Kurzwahltasten

Der Tab „Telefonbuch“ verwaltet Rufnummern mit Namen:

- **Sammeln:** telrise fragt jede Minute `show call history voice brief` ab und übernimmt eingehende
  Nummern (nur über die gewählten Provider-Dial-Peers). Neue Nummern erscheinen ohne Namen; den
  Namen trägt man in der Tabelle ein. Damit der Router genug Anrufe aufhebt:
  `dial-control-mib retain-timer 60` und `dial-control-mib max-size 500`.
- **Rückwärtssuche (optional):** Neue deutsche Nummern werden einmal im öffentlichen Telefonbuch
  gesucht (Adresse einstellbar, `{number}` = Nummer national mit 0).
- **Namen in der Voicemail:** in der Weboberfläche und in der Visual Voicemail am Telefon.
- **Namen beim Klingeln:** `directory entry` wirkt bei SIP-Telefonen nicht. Stattdessen legt die Seite
  ein eingehendes SIP-Profil an, das den Anzeigenamen im `From` setzt, und hängt es an die gewählten
  Dial-Peers:
  ```
  voice class sip-profiles 95
   rule 1 request INVITE sip-header From modify ":[^<]*<sip:([+]*[0-9]*30271234567)@" ": Max Muster <sip:\1@"
  voice service voip
   sip
    sip-profiles inbound
  dial-peer voice <trunk> voip
   voice-class sip profiles 95 inbound
  ```
- **Verzeichnis am Telefon:** Die Taste *Verzeichnisse* zeigt das Telefonbuch und die internen
  Rufnummern mit Suche (`directoryURL` → `http://<docker-host>:8081/ipphone/dir`).
- **Kurzwahltasten:** je Telefon `speed-dial <n> <nummer> label "<name>"` im Pool, danach
  `create profile` und Neustart.

### Telrise Softphone (Softphone)

Eigene App für iPhone/iPad (nur über die Telefon-App und CallKit, Einstellungen in der
Einstellungen-App) und Mac (Menüleiste, Call-Toast, wahlweise Softphone oder Steuerung eines
Cisco-Tischtelefons). Im Tab **Softphone**: APNs-Schlüssel hochladen, Local Push, App-Schlüssel,
Status.

* **Mac**: meldet sich wie Cisco Jabber direkt an CME an (UDP oder TCP, Port 5060) – Telefon vom
  Typ **Telrise Softphone** (`id device-id-name <Name>`, z. B. `SIPMacMini`, `type Jabber-CSF-Client`). Er
  abonniert seine Leitung selbst und klingelt so auf einer Shared Line mit.
* **iPhone/iPad/Vision Pro**: melden sich nur am Push-Gateway (Flexisip) an, jedes mit eigenem Namen
  (z. B. `MOBIphone`, Tab Softphone → „Mobilgeräte“) und Passwort. Flexisip reicht ihre REGISTER an
  telrise weiter (Port `SHARED_LINE_PORT`), das Name, Passwort und Nummer prüft. Für CME stehen alle
  Mobilgeräte einer Nummer als EIN Pool `MOB<Nummer>`, den telrise anlegt, mit Flexisip als Ziel
  anmeldet und für den es das Shared-Line-Abo hält. Klingelt die Nummer, weckt Flexisip alle
  Mobilgeräte der Nummer und klingelt sie parallel an.
* In der App: Nummer und **Gerätename** eintragen (wie in telrise angelegt); den Rest holt sie sich.
Die Apps holen sich ihre Einstellungen über `/client/v1/…` (Anmeldung mit dem App-Schlüssel)
und schalten darüber auch die Gesprächsaufzeichnung ein und aus.
Anleitung: [softphone/README.md](softphone/README.md).

### Chat intern

Die Apps (iOS, Mac, Windows) schreiben sich kurze Texte zwischen internen Anschlüssen (nur Text,
höchstens 2000 Zeichen, mit Status gesendet, zugestellt, gelesen). Nachrichten gehören zur Nummer,
nicht zum Gerät. Empfänger braucht ein App-Gerät. Im Gespräch gibt es keinen Ton. Verwaltung:
Karte **Chat** (Tab Anlage ohne CME, Tab Softphone mit CME) mit der Aufbewahrung (Standard 90
Tage, 1 bis 3650); ohne CME lässt sich der Chat im Tab Module ausschalten (Daten bleiben). Die
Nachrichten liegen in der Datei `telrise-chat.db` im Konfigurationsordner. Der Text steht nie im
Protokoll. Mitteilungen auf dem iPhone zeigen den Text nur mit eigenem APNs-Schlüssel; über den
zentralen Push-Dienst steht dort nur „Neue Nachricht“. Höchstens 30 Nachrichten je Minute je Gerät.

### Jitsi-Konferenzen über Jigasi (Tab Jitsi)

Jigasi (das SIP-Gateway von Jitsi Meet) hängt an Kamailio, nicht direkt an der CME:

```
CME --Rufnummer des Raums--> Kamailio (VM_HOST_IP:5068) --Jitsi-Conference-Room: raum@conference...--> Jigasi
Jigasi ("Telefon einladen") --> Kamailio (5068) --> CME (Dial-Peer "incoming uri via JITSI")
Internet: <name>@SIP_PUBLIC_DOMAIN --> Kamailio --> Jigasi (wenn der Raum einen Namen hat)
```

- telrise greift per SSH auf den Jitsi-Server zu (eigener Schlüssel, im Tab angezeigt; der Benutzer braucht `sudo` ohne
  Passwort). Es liest und ändert `/etc/jitsi/jigasi/sip-communicator.properties` (Sicherung `*.telrise-<Zeit>` daneben,
  danach Neustart von Jigasi).
- „Mit Kamailio verbinden“ stellt das SIP-Konto von Jigasi auf Proxy `VM_HOST_IP:CONF_PORT` ohne Registrar um. Kamailio
  erkennt Jigasi an seiner IP.
- Räume: Rufnummer → Raum (→ Datei `conferences` im Volume `softphone-data`, Kamailio lädt sie alle 20 s) und je Rufnummer
  ein Dial-Peer auf der CME (Ziel Kamailio, `voice-class codec 3`). Alte Dial-Peers direkt zu Jitsi werden übernommen.
- Verlangt Jitsi eine Anmeldung (`authentication = "token"`), muss Jigasi mit seinem Konto (`jigasi@auth.<domain>`) in den
  Raum: Häkchen „Mit dem Jigasi-Konto in den Raum“.
- Prosody braucht ein Zertifikat, dem Jigasi traut. Der Knopf „Let's-Encrypt-Zertifikat für Prosody verwenden“ legt
  `/etc/letsencrypt/renewal-hooks/deploy/prosody-cme-web.sh` an und führt es aus (kopiert das Zertifikat für `<domain>` und
  `auth.<domain>`, startet Prosody, Jicofo, Videobridge und Jigasi neu).

### Leitungen vor der CME (Tab Leitungen)

Statt direkt an der CME können SIP-Anbieter an Kamailio von telrise enden. Kamailio meldet sich beim Anbieter an,
nimmt dessen Anrufe an und gibt sie als E.164-Nummer (`+49…`) über einen SIP-Trunk an die CME. Abgehend schickt die
CME alles über denselben Trunk, und Kamailio wählt die Leitung nach der Absendernummer. Die Codecs gehen unverändert
durch (keine Umrechnung), die Medien laufen über rtpengine.

```
Anbieter  <-- UDP/TCP 5080 (Router) -->  Kamailio  <-- UDP 5065 (LAN) -->  CME
```

Voraussetzungen:
- Am Router UDP und TCP 5080 auf den Docker-Host weiterleiten (`LEITUNG_PORT`), dazu wie für die Apps die
  RTP-Ports von rtpengine (40000–40199).
- Eine öffentliche Adresse: `SIP_PUBLIC_IP`, sonst der A-Eintrag von `SIP_GW_NAME`. Ohne sie lehnt telrise das
  Speichern einer aktiven Leitung ab („Öffentliche IP fehlt“).
- `TRUNK_PORT` (Standard 5065) ist nur für die CME; Anfragen von anderen Adressen verwirft Kamailio stumm.

Einrichtung:
1. Tab **Leitungen**: je Anbieter Server, Port, Transport (UDP/TCP), Anmeldung (Benutzer, Kennwort, optional
   Anmeldename und Realm), Ortsvorwahl, Rufnummern (einzeln oder Blöcke wie `+4930279990X`), Nummernformat zum
   Anbieter (`+49…`, `49…`, `0049…`, national), woher die gerufene Nummer eingehend kommt (R-URI, To oder „nur
   Kontoname“, dann gilt die erste Rufnummer) und welche Kopfzeilen den Absender tragen (From, PAI, PPI).
   Ohne „From“ steht im From die Kennung des Kontos (Feld Benutzer, auch ohne Anmeldung) und die Nummer nur in
   PAI/PPI, so erwarten es sipgate (PPI) und Deutsche Giganetz.
   „Weitere Adressen“: IPv4-Adressen, von denen der Anbieter außer seinem Server anruft (sonst 403).
   Zwei aktive Leitungen mit demselben Server gehen nur, wenn sich beide anmelden.
   Global: Standardleitung und „Ohne passende Absendernummer ablehnen“ (gilt nie für 110/112). 110/112 gehen
   über die Standardleitung hinaus, ohne aktive Standardleitung über die erste aktive Leitung.
2. Die erste aktive Leitung startet Kamailio nach bis zu 20 s neu (ebenso das Abschalten der letzten und ein Wechsel
   der öffentlichen Adresse); laufende Gespräche über Kamailio brechen dabei ab. Weitere Änderungen wirken ohne
   Neustart.
3. Tab **Einrichtung**, Zeile „Trunk zu telrise“: zeigt die Befehle für die CME (URI-Klasse, eingehender Dial-Peer,
   abgehender Dial-Peer zu Kamailio) und führt sie erst auf Knopfdruck aus. Vorlage sind die Dial-Peers des
   Anbieters, dessen Server eine aktive Leitung im Tab Leitungen hat (sonst der erste Anbieter-Dial-Peer):
   abgehend Ziel (`destination-pattern` oder `destination e164-pattern-map`), corlist, Codec-Klasse,
   DTMF, media-class und dessen preference + 1 (kein `max-conn`: über den Trunk laufen am Ende alle Anrufe
   nach draußen); eingehend Codec-Klasse, DTMF, `voice-class sip profiles`
   (Namen der Anrufer) und media-class. Nicht übernommen werden Tenant, sip-profiles und bind des abgehenden
   Dial-Peers und die Übersetzung des Absenders (Kennung und Format setzt Kamailio), nur die der gerufenen Nummer
   (Amtsholung). Beide bekommen `asserted-id ppi` (abgehend) bzw. keine Übersetzung (eingehend, Kamailio liefert
   E.164) und `no supplementary-service sip refer`/`moved-temporarily`. Umschalten auf den neuen Weg =
   preferences tauschen; der alte Dial-Peer bleibt als Rückweg.
4. Die Leitung beim Anbieter an genau einer Stelle anmelden: Ist dasselbe Konto noch an der CME (oder an einer
   anderen Anlage) angemeldet, landen Anrufe dort.

Der Tab zeigt je Leitung „angemeldet“, „ohne Anmeldung“, „aus“ oder „Fehler: nicht angemeldet“. Kennwörter stehen
verschlüsselt in der Datenbank und im Klartext nur in `trunk-uacreg` im Volume `softphone-data` (0600), nie im
Protokoll.

Unterdrückt die CME die Rufnummer (From `anonymous` oder `Privacy: id`), geht der Anruf mit anonymem From hinaus,
die Nummer steht dann nur in PAI/PPI. Fordert der Anbieter auch für BYE oder re-INVITE eine Anmeldung (Digest),
beantwortet Kamailio das nicht: vor dem Umstieg an der echten Leitung prüfen.

### Einrichtung (Tab Einrichtung)

Statusseite für eine neue Umgebung: Umgebungsvariablen, Verbindung zur CME, Zertifikat und DNS des Gateways,
Router-Ports, Reverse Proxy, VPN, OIDC (Redirect-URIs), APNs-Schlüssel und die Teile der CME-Konfiguration, die
Kamailio und Asterisk brauchen. Jede Zeile zeigt „ok“, „prüfen“, „fehlt“, „von Hand“ oder „aus“.

- **Einrichten** gibt es für: Docker-Host in der Trusted-Liste, Codec-Klasse 3 (G.722 + G.711), Anrufe aus dem Internet
  (`voice class uri KAMAILIOEXT` + Dial-Peer `incoming uri via`, `VM_HOST_IP:CME_EXT_PORT`) und Rückruf an Adressen
  (Dial-Peer `*9........` → Kamailio). Erst kommt eine Vorschau der Befehle, übernommen wird auf Knopfdruck, gespeichert
  wie sonst über „Konfiguration speichern“. Vorhandenes wird nicht überschrieben (freie Tags, eigene Namen).
- **DNS:** Fehlen SRV-Einträge (`_sip._tcp`, `_sip._udp`, `_sips._tcp`) einer SIP-Domain ganz, legt „Einrichten“ sie beim
  DNS-Anbieter an. Anbieter und Zugangsdaten kommen aus „Zertifikat für das SIP-Gateway“ (Tab Softphone), wie für lego.
  Selbst anlegen kann telrise bisher nur bei All-Inkl (KAS-API); falsche Einträge ändert es nicht.
- **Adressen nach draußen (Domain-Regeln):** Karte „Adressen nach draußen“ (Tab Anlage ohne CME, Tab Softphone mit CME). Modus „alle“ (Standard), „nur“ (nur die Liste) oder „außer“ (alle außer der Liste); Einträge `example.com` oder `*.example.com` (nur Unterdomains). Eigene Domains sind immer erlaubt. Gesperrte Anrufe bekommen `403 Domain nicht erlaubt`. Ohne CME gehen Adressanrufe direkt über Kamailio nach draußen (ohne Aufzeichnung und Minutengrenzen) und von draußen nur an interne Anschlüsse, Gruppen, Menüs und Räume. Das Absenderfeld ist fälschbar, die Regel ist eine Richtlinie.
- Voicemail, Aufzeichnung (`media-class` an den Trunks) und Jitsi richten ihre eigenen Tabs ein; die Statusseite zeigt nur
  den Zustand und führt dorthin.
- Router, Reverse Proxy, VPN und den OIDC-Client gibt es nur als Anleitung.

## Abfragen für den Status

- `show sip-ua register status` – Registrierung beim Provider
- `show dial-peer voice summary` – Dial-Peers inkl. SIP-Options-Keepalive
- `show voice register pool all brief` – registrierte Telefone
- `show running-config | section voice register` – Rufnummern und Pools

## Sicherheit

- Ohne OIDC und ohne `TELRISE_WEB_USER`/`TELRISE_WEB_PASS` ist die Seite ohne Login
  erreichbar – im Container daher immer eines davon setzen.
- Anmeldung über ein Session-Cookie (HttpOnly, SameSite=Lax, bei https auch
  Secure). Ändernde API-Aufrufe werden nur als JSON angenommen (Schutz gegen CSRF).
- Formulareingaben werden streng geprüft, damit keine fremden Befehle in die
  Router-Konfiguration gelangen.
- In der Rohausgabe sind nur fest hinterlegte `show`-Befehle erlaubt.
