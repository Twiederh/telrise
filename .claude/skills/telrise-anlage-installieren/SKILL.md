---
name: telrise-anlage-installieren
description: Installation der Telefonanlage telrise ohne CME („Telrise-Server“) auf einem eigenen Linux-Server mit KI-Unterstützung – Vorprüfung, install.sh ausführen und auswerten, erste Anmeldung, Einrichtungsassistent, Zertifikat, DNS, Ports, Push, Standort-Proxy und Rand-Proxy (Script oder Portainer), Reparaturlauf, Updates und Fehlersuche. Verwenden, wenn jemand die Anlage neu installieren, einen Proxy koppeln, eine Installation reparieren oder Installationsprobleme lösen will.
---

# Telrise-Server installieren (KI-gestützt)

Du begleitest eine Person durch die Installation der Anlage ohne CME. Die Arbeit macht `installation/install.sh`
(Repo `Twiederh/telrise`); du prüfst vorher, startest es, liest seine Ausgabe, erklärst sie und führst danach
durch die Weboberfläche. Sprache: Deutsch, kurz, ohne Fachjargon, wo es nicht nötig ist.

## Grundregeln

- **Erst fragen, dann ändern.** Vor jedem Befehl mit `sudo`, vor dem Entfernen von Paketen/Containern und vor
  Firewall-Änderungen kurz sagen, was passiert, und Zustimmung abwarten. Lesende Prüfungen gehen ohne Rückfrage.
- **Keine Kennwörter tippen oder weitergeben.** Einmal-Passwort, Admin-Passwort, TOTP, API-Schlüssel, Kopplungscodes
  gibt die Person selbst im Browser ein. Ausnahme ist der **Einrichtungslink**: Den gibst du ihr am Ende der
  Installation vollständig und anklickbar, öffnest ihn aber nicht selbst und schreibst ihn nirgends hin. Keine Geheimnisse aus `.env` ausgeben (`grep -v` für PASS/KEY/TOKEN/SECRET).
- **`.env` nicht von Hand bearbeiten.** Einstellungen gehören in die Oberfläche (Karten „Server und Netz“,
  „E-Mail-Versand“ usw.); einzige Ausnahmen stehen unten ausdrücklich.
- **Befehle immer unverändert aus der Oberfläche übernehmen** (Kopplung von Standort/Proxy). Nie Codes erfinden.
- **Nie gegen eine echte Notrufleitung testen** (110/112). Zum Testen `*43` (Echotest).
- Unklare Fehler: Ausgabe zeigen lassen bzw. lesen, Ursache benennen, eine Abhilfe vorschlagen – nicht raten.

## 0. Wo läuft Claude?

Frage zuerst:
1. **Direkt auf dem Zielserver** (Claude Code dort installiert) → Befehle lokal.
2. **Auf einem anderen Rechner mit SSH** → jeden Befehl als `ssh <ziel> '…'` (Schlüssel-Anmeldung; kein Kennwort
   per Befehl übergeben). Mit `ssh -t` für install.sh, weil es Rückfragen am Terminal stellen kann.
3. **Kein Zugang** → Befehle zum Kopieren vorgeben und die Ausgabe einfügen lassen.

Dann klären, **was** installiert wird:

| Ziel | Befehl | Ordner |
|---|---|---|
| Zentrale (die Anlage selbst) | `install.sh` | `/opt/telrise` |
| Standort-Proxy (zweiter Standort, Telefone/Fritz!Box im LAN) | `install.sh --standort <Code> --zentrale https://<Name>` oder `--zentrale-verbindet <Schlüssel>@<Tunnel-IP>` | `/opt/telrise-standort` |
| Proxy am Rand (VPS mit fester IP vor der Zentrale) | `install.sh --rand <Code> --zentrale-verbindet <Schlüssel>@<Tunnel-IP>` | `/opt/telrise-rand` |
| Proxy am Rand in Portainer | Stack-Datei + Variablen aus dem Tab „Proxy“ | Volumes |

Standort und Proxy setzen eine **laufende Zentrale** voraus; der Befehl kommt aus deren Oberfläche.

## 1. Vorprüfung (lesend)

`scripts/vorpruefung.sh [zentrale|standort|rand]` aus diesem Skill auf dem Zielserver ausführen
(per SSH: `ssh <ziel> 'bash -s zentrale' < scripts/vorpruefung.sh`). Es prüft:
- Debian 12/13 oder Ubuntu 22.04/24.04, x86-64, ≥ 2 GB RAM, ≥ 10 GB frei unter `/opt`
- Docker: keins (install.sh holt Docker CE), Docker CE mit Compose v2 (gut), `docker.io` ohne Compose v2,
  Snap-Docker oder `podman-docker` (alles drei lehnt install.sh ab → Entfernen vorschlagen, nur nach Zustimmung)
- belegte Ports mit Prozess
- öffentliche oder private Adresse

Ports je Art (install.sh bricht bei belegten ab):
- Zentrale: TCP 80, 443, 5060, 5061, 5062, 5080, 8080 (`WEB_PORT`), 8091, 8092; UDP 5060, 5062, 5064, 5066,
  5067, 5068, 5074, 5080; UDP 40000–40399 (im LAN dazu 42000–43999, nicht geprüft)
- Standort: TCP/UDP 5060, UDP 40000–40199
- Rand: TCP 80, 443, 5060, 5061, 5269; UDP 5060, 51820, 40000–40199

Belegt ein anderer Dienst einen Port (oft ein vorhandener Webserver auf 80/443), mit der Person klären:
Dienst stoppen, anderer Server, oder beim Rand-Proxy die Portainer-Variante hinter vorhandenem Traefik.

## 2. Zentrale installieren

```bash
curl -fsSL https://raw.githubusercontent.com/Twiederh/telrise/main/installation/install.sh | sudo bash
```
- Dauer 3–10 min (Images ziehen). Im Hintergrund laufen lassen und die Ausgabe verfolgen, nicht abbrechen.
- Das Skript wählt den neuesten `main`-Stand mit allen sechs Images (Tag = Commit-SHA).
- Am Ende: Adresse `http://<HOST_IP>:8080`, der **Einrichtungslink** und das Einmal-Passwort.
  **Den Link immer als letzte Zeile deiner Antwort nennen**, die Person sieht die Ausgabe des Skripts oft nicht.
  Er gilt 24 Stunden. Fehlt er oder ist er abgelaufen, einen neuen erzeugen (nur vor dem eigenen Passwort):
  `sudo docker exec telrise-web python auth.py --einrichtungslink`
  Auf einem Server mit öffentlicher Adresse nennt es stattdessen den SSH-Tunnel:
  `ssh -L 8080:<HOST_IP>:8080 <benutzer>@<server>` → `http://localhost:8080`.
- Protokoll: `/var/log/telrise-install.log` (0600, enthält Link und Einmal-Passwort → nach der ersten Anmeldung
  `sudo rm /var/log/telrise-install.log` vorschlagen).
- Nützliche Variablen vor `bash`: `TELRISE_ZIEL=…` (anderer Ordner), `WEB_PORT=…` (wenn 8080 belegt ist),
  z. B. `curl … | sudo WEB_PORT=8180 bash`.

**Port 8080 nie ins Internet freigeben.** Verwaltung nur aus dem LAN oder per SSH-Tunnel.

## 3. Erste Anmeldung und Assistent (die Person klickt, du erklärst)

1. Einrichtungslink öffnen → eigenes Passwort (≥ 10 Zeichen) setzen. Ohne Link: `admin` + Einmal-Passwort.
2. Assistent `/einrichtung`, acht Schritte (jeder überspringbar, später im Tab „Einrichtung“ nachholbar):
   1. **Domain, Name und Zertifikat** – erst Domain (`example.de`) und Name des Servers speichern (im DNS des eigenen Netzes auf die Adresse des Servers), dann das Zertifikat: DNS-Name (A-Eintrag auf die öffentliche Adresse). Methode „HTTP“ braucht offenen
      Port 80 aus dem Internet, „DNS-Anbieter“ (z. B. All-Inkl, ipv64, Cloudflare) geht ohne. Danach starten
      Kamailio und web einmal neu (~30 s).
   2. **Anbindung** – SIP-Leitung (Anbieter, Benutzer, Kennwort) oder nur intern. Art „SIP-Trunk“ für Konten mit
      vielen Nummern (sipgate).
   3. **Active Directory** – nur, wenn die Benutzer in einem AD stehen, sonst überspringen: Server (LDAPS oder StartTLS),
      Lesekonto, Suchbasis, Gruppe, bei eigener Stelle das CA-Zertifikat; Vorschau ansehen, übernehmen.
   4. **Nummern und Benutzer** – Anschlüsse (intern, 2–5 Ziffern), Rufnummern (E.164) mit Ziel; Benutzer aus dem AD lassen sich
      dabei auswählen.
   5. **Module** – Voicemail, Menüs, Konferenzen, Telefonbuch; Container-Module (Spracherkennung, Aufzeichnung,
      Abschrift) brauchen RAM.
   6. **Push** – eigener APNs-Schlüssel oder Adresse und Schlüssel `cpz1.…` des zentralen Push-Dienstes (vom Betreiber).
      Ohne Push klingeln iPhones nicht im Hintergrund.
   7. **E-Mail** – Mailserver, Port, Benutzer, Kennwort, Absender; danach Testmail. Hat der Mailserver
      kein öffentlich gültiges Zertifikat, bietet die Testmail an, ihm zu vertrauen.
   8. **Testanruf** – Gerät/App anlegen (QR-Code), nach bis zu 20 s `*43` wählen → Echo = fertig.
3. Tab **Einrichtung** zeigt den Stand aller Punkte (Zertifikat, DNS, Ports, Leitung, Notruf, Push, Mail,
   Agent, Platz). Jede rote Zeile gemeinsam abarbeiten.

### Zweiter Server (Redundanz)
Am Hauptserver Tab „Redundanz“ → „Schlüssel erzeugen“, den angezeigten Befehl (`install.sh --hauptserver … --code …`)
am zweiten Server ausführen. Anmelden oder ein eigenes Passwort setzen ist dort nicht nötig; seine Einstellungen werden ersetzt.
Ist er schon installiert, geht es auch im Assistenten: Er fragt zuerst, ob es der erste Server ist; bei „Nein“ nur den
Schlüssel eintragen. Beide Server brauchen dieselbe Version.

### Router/Firewall (Zentrale hinter NAT)
Weiterleiten auf den Server, nur was gebraucht wird:
- TCP 80, 443 (Web, Zertifikat, Apps unterwegs)
- TCP 5060, 5061 und UDP 5060 → 5067 (SIP von außen, erst nach dem Zertifikat aktiv)
- UDP 40000–40399 (Medien)
- UDP 5080 nur, wenn ein Anbieter ohne Anmeldung direkt zustellt
- UDP 51820 nur für Standort-Proxys, die selbst zur Zentrale verbinden
Löst der Name über 1.1.1.1 nicht auf die öffentliche Adresse auf: in der Karte „Server und Netz“
`SIP_PUBLIC_IP` setzen (nicht in `.env`).

### DNS
- A-Eintrag `<Name>` → öffentliche Adresse; im eigenen Netz besser auf die LAN-Adresse (Split-DNS).
- Optional SRV `_sips._tcp.<Domain>` → `<Name>:5061`, `_sip._tcp` → `<Name>:5060`.
- Mit Rand-Proxy zeigt der Name öffentlich auf den Rand.

## 4. Standort-Proxy und Proxy am Rand

1. In der Zentrale: Tab Anlage → Karte „Standorte“ bzw. Tab „Proxy“ → Standort anlegen → **Koppeln**.
   Für Standorte, die die Zentrale nicht erreichen, und für den Rand immer: Feld „Adresse des Proxys“ füllen
   („Zentrale verbindet“). Der Code gilt 30 min und einmal.
2. Den angezeigten Befehl **unverändert** auf dem Proxy-Server ausführen (Vorprüfung vorher mit `standort`/`rand`).
3. Warten bis „Tunnel steht“ / frischer Abruf (bis 120 s). Meldung „UDP 51820 an der Zentrale“ → Portweiterleitung
   der Zentrale prüfen. Code verbraucht → neuen Code in der Oberfläche erzeugen.
4. Rand in Portainer statt Script: Installationsart „Portainer“ wählen, Stack-Datei und Variablen kopieren,
   als Stack anlegen; nicht beides auf einem Server. Ein alter Proxy aus Portainer wird von
   `install.sh --rand` erkannt und nur nach „j“ entfernt.
5. Rand hinter einem Router: Feld „Öffentliche IP-Adresse“ im Tab Proxy setzen.

## 5. Reparieren, Updates, Sicherung

- **Reparaturlauf:** derselbe Befehl noch einmal (ohne Code beim Proxy). Ändert keine Geheimnisse/Daten,
  ergänzt Fehlendes (z. B. `ARI_PASS` für den KI-Empfang). Bricht ab, solange der Agent einen Auftrag hat.
- **Updates:** nur über die Karte „Dienste und Updates“ (sichert, spielt ein, geht bei Fehler selbst zurück).
  Laufende Gespräche brechen ab. „Zurück“ verwirft alle Änderungen seit dem Update.
- **Sicherungen:** `/opt/telrise/sicherungen/` (nur root, enthalten Geheimnisse).

## 6. Fehlersuche

Status und Protokolle (lesend):
```bash
sudo docker compose -p cme ps
sudo docker logs --tail 100 telrise-web
sudo docker logs --tail 100 telrise-kamailio
sudo docker logs --tail 100 telrise-asterisk
curl -s http://<HOST_IP>:8080/healthz
```
Standort/Rand: Projekt `telrise-standort` bzw. `telrise-rand`, Container `telrise-standort-*` / `telrise-rand-*`.

| Meldung / Zeichen | Ursache | Abhilfe |
|---|---|---|
| „Port … belegt durch …“ | anderer Dienst | Dienst stoppen oder `WEB_PORT` / anderer Server |
| „Snap-Docker“ / „podman-docker“ / `docker.io` ohne Compose v2 | ungeeignetes Docker | nach Zustimmung entfernen, Skript neu starten |
| Registry „nicht erreichbar“ (401/403/429/5xx) | ghcr.io oder Netz | später erneut, Proxy/DNS des Servers prüfen |
| `/healthz` nach 5 min nicht gesund | Start gescheitert | `docker logs telrise-web`, Reparaturlauf |
| 403 „Von außen nur über HTTPS“ | Verwaltung von öffentlicher Adresse | SSH-Tunnel oder LAN; `VERWALTUNG_NETZE` in „Anmeldung und Zugriff“ |
| Zertifikat scheitert (HTTP) | Port 80 zu, A-Eintrag falsch | Weiterleitung/DNS prüfen oder Methode DNS |
| Gerät 401 direkt nach Anlegen | Kamailio lädt Zugänge alle 20 s | 20–45 s warten |
| Kein Ton von außen | UDP 40000–40399 nicht weitergeleitet / falsche öffentliche IP | Weiterleitung, `SIP_PUBLIC_IP` |
| Adresse gesperrt (Web/SIP) | fail2ban | Tab „Sperren“; entsperren: `docker exec telrise-kamailio fail2ban-client set telrise unbanip <IP>` (bzw. `telrise-sip`) |
| install.sh „läuft bereits“ | Sperre / Agent-Auftrag | Ende abwarten |

Mehr Hintergrund: `README.md` (Abschnitt „Installation auf einem eigenen Server“) und
`docs/superpowers/specs/2026-12-16-installation-*-bericht.md` im Repo.

## Abschluss

Am Ende kurz zusammenfassen: was installiert ist (Version aus `/opt/telrise/version`), Adresse der
Verwaltung, offene rote Zeilen im Tab Einrichtung, und erinnern an: Protokoll mit Einmal-Passwort löschen,
Port 8080 nicht freigeben, Push eingerichtet?
