# Umzug auf die Anlage ohne CME (Schritte 1–5) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** „telefon“ (192.168.20.111) wird die dauerhafte Anlage ohne CME, mit allen Anschlüssen, einem App-Testgerät
und einem Gigaset-Konto auf 283, den Cisco-Dateien der CME und vorbereiteten Leitungen – ohne die CME oder die
laufenden Geräte anzufassen.

**Architecture:** Überwiegend Betrieb, kaum Code. Die Testanlage auf „telefon“ (`~/anlage`,
`docker-compose.anlage.yml`, ohne Agent) wird nach einer Sicherung durch eine Installation per
`installation/install.sh` ersetzt (`/opt/telrise`, Agent, Traefik, Updates über die Oberfläche). Die Daten legt
ein Wegwerf-Skript über die API an, das Max mit seinem Passwort startet. Handgriffe an Geräten macht Max.

**Tech Stack:** Debian 13 auf „telefon“ (Docker 26.1.5, Compose 2.26.1), telrise API, macOS `tftp`, Python 3
(nur Standardbibliothek).

**Spec:** `docs/superpowers/specs/2026-12-18-umzug-asterisk-design.md`

## Global Constraints

- Keine Änderung an der CME (cme 192.168.20.4): dort nur `show`-Befehle und TFTP-Lesen.
- Keine Änderung an Router, DHCP, DNS, Portweiterleitungen oder Anbieterkonten ohne Freigabe im Chat.
- Kein Konto eines Anbieters (sipgate, Giganetz) in der Anlage anlegen, solange es anderswo angemeldet ist
  („Ein Konto beim Anbieter darf nur an einer Stelle angemeldet sein“).
- Kein Push auf `main` ohne Rückfrage, ob gerade jemand über cme-server telefoniert (Portainer deployt neu).
- Keine Kennwörter, Einmal-Passwörter oder E-Mail-Adressen in Befehle, Code, Commits oder Protokolle dieses Plans;
  Passwörter tippt Max selbst (Skript fragt per `getpass`).
- Cisco-Dateien nie ins Repo oder Image; Arbeitsordner im Scratch-Verzeichnis der Sitzung.
- Interne Nummern (Spec): 279 Keller, 286 Max Muster, 990 Max, 158 Petra, 190 (…192090), 192 Windows,
  282 Petra Muster, 278 Haustür, 283 test, 300–306 ohne Namen.
- Postfächer wie auf der CME: 279, 286, 282 mit Weiterleitung nach 20 s.

## Review Focus

1. Die Anlage auf „telefon“ hat eine echte Leitung (Leitung 1 bei 203.0.113.50): Nach dem Ersetzen meldet sie
   sich nicht mehr an. Erwartung: bewusst so, Max weiß es vorher (Task 1, Rückfrage).
2. `install.sh` bricht wegen belegter Ports ab, solange der alte Stack läuft. Erwartung: alter Stack gestoppt,
   Volumes bleiben (Task 2).
3. Das App-Testgerät bekommt in der Anlage ohne `SIP_GW_NAME` kein TLS; iOS ohne TLS bekommt kein SRTP und ohne
   APNs-Schlüssel keinen Push. Erwartung: Test zuerst mit dem Mac über TCP im LAN, iPhone erst mit Schlüssel (Task 4).
4. Das Gigaset meldet zwei Konten von derselben Adresse an: Die Anmeldung mit `+sip.instance` entfernt Contacts
   derselben Nummer von derselben Adresse – bei zwei verschiedenen Nummern darf nichts verschwinden (Task 5, Prüfung).
5. TFTP der CME liefert eine Datei unvollständig oder gar nicht (Zeitüberschreitung). Erwartung: Liste und Größen
   gegen `show flash` prüfen, nichts Unvollständiges hochladen (Task 6).

---

### Task 1: Bestand auf „telefon“ sichern

**Files:** keine im Repo; Sicherung `~/sicherung/anlage-vor-umzug-<Datum>.tgz` auf „telefon“.

- [ ] **Step 1:** Max fragen: „Die Anlage auf telefon hat Leitung 1 bei 203.0.113.50 angemeldet. Nach dem
  Umbau ist sie weg, bis wir die Leitungen anlegen. In Ordnung?“ – erst bei Ja weiter.
- [ ] **Step 2:** Stand festhalten (ohne Kennwörter): `GET /api/anlage` als JSON nach Scratch (`curl` mit
  Sitzung nur, wenn Max angemeldet ist; sonst per `docker exec anlage-web sqlite3 … .dump` nur die Tabellen
  `leitung` (ohne Spalte Kennwort), `anschluss`, `rufnummer`).
- [ ] **Step 3:** `cd ~/anlage && docker compose -f docker-compose.anlage.yml stop`, dann alle Volumes des
  Projekts per `docker run --rm -v <vol>:/v alpine tar czf - -C /v .` in eine Datei sichern; Größe prüfen (> 0).
- [ ] **Step 4:** Erwartung: Sicherung liegt in `~/sicherung/`, Stack gestoppt. Kein Commit.

### Task 2: Installation per install.sh

**Files:** keine im Repo.

- [ ] **Step 1:** Max fragen, ob gerade über cme-server telefoniert wird; dann `git push` (main ist origin
  voraus). Warten, bis die Actions für den Commit alle sechs Images gebaut haben (`gh run list --branch main`).
- [ ] **Step 2:** Alten Stack ganz entfernen (`docker compose -f docker-compose.anlage.yml down`, Volumes
  bleiben), Ports 80, 443, 5060–5068, 8080, 8091, 40000–40399 frei prüfen (`ss -tulpn`).
- [ ] **Step 3:** Auf „telefon“: `curl -fsSL https://raw.githubusercontent.com/Twiederh/telrise/main/installation/install.sh | sudo bash`
  (Max startet, weil sudo); Ergebnis: Protokoll `/var/log/telrise-install.log` endet ohne Fehler,
  `docker ps` zeigt `telrise-anlage-*` gesund.
- [ ] **Step 4:** Max meldet sich unter `http://192.168.20.111:8080` mit dem Einmal-Passwort an und setzt ein
  eigenes; danach Protokolldatei löschen (`sudo rm /var/log/telrise-install.log`).
- [ ] **Step 5:** Assistent: Schritt „name“ ausfüllen (Max), übrige Schritte überspringen.
  Erwartung: Tab Einrichtung zeigt die Zeilen, `ports`/`push` dürfen noch rot sein.

### Task 3: Grunddaten anlegen

**Files:**
- Create: `<Scratch>/umzug/anlegen.py` (Wegwerf, nicht im Repo)

**Interfaces:**
- Produces: Standort, Anschlüsse und Postfächer in der Anlage; `GET /api/anlage` listet sie.

- [ ] **Step 1:** `anlegen.py --url http://192.168.20.111:8080 [--probe]` schreiben: fragt Benutzer (`admin`) und
  Passwort per `getpass`, meldet sich über `/auth/local` an (Cookie in `http.cookiejar`), dann der Reihe nach
  `PUT /api/anlage/standort/neu` `{"name": "Haus", "vorwahl": "03027"}`, je Anschluss
  `PUT /api/anlage/anschluss/<nr>` `{"name", "standort": <id>}` (Nummern und Namen aus Global Constraints; ohne
  Namen: Name = Nummer), je Postfach `PUT /api/anlage/postfach/<nr>` `{"eingeschaltet": true, "sekunden": 20}`
  für 279, 286, 282. `--probe` macht nur `GET /api/anlage` und druckt, was fehlt. Bereits vorhandene Einträge
  überspringen (idempotent). Gibt jede Antwort mit Status aus, nie das Passwort.
- [ ] **Step 2:** Max startet `python3 <Scratch>/umzug/anlegen.py --url http://192.168.20.111:8080 --probe`;
  Erwartung: Liste der fehlenden 16 Anschlüsse, keine Änderung.
- [ ] **Step 3:** Max startet ohne `--probe`; Erwartung: alle Antworten 200, zweiter Lauf meldet „nichts zu tun“.
- [ ] **Step 4:** Im Browser (Tab Anlage) prüfen: 16 Anschlüsse, 3 Postfächer; Echotest `*43` geht erst mit
  einem Gerät (Task 4).

### Task 4: App-Testgerät auf 283

- [ ] **Step 1:** Gerät „MOBtest283“ (Art App) für 283 anlegen (Tab Anlage, „+ Gerät“), QR-Code anzeigen.
- [ ] **Step 2:** Max richtet den Mac (zweites Konto oder Testbenutzer) per QR ein; Erwartung im Kamailio-
  Protokoll: `angemeldet: MOBtest283 (283) … tcp`.
- [ ] **Step 3:** Prüfen: `*43` (Echo), Anruf 283 → 283 von einem zweiten Gerät (Task 5), Voicemail `*98`.
- [ ] **Step 4:** APNs-Schlüssel: Schlüssel und Key-ID des Relays auf cme-server (nur Pfad/Herkunft nennen, Inhalt
  nicht ausgeben) in der Push-Karte von „telefon“ hochladen – nur mit Freigabe von Max. Dann iPhone-Test (Push
  im LAN, ohne TLS kein SRTP; TLS erst mit `SIP_GW_NAME` beim Umschalten, Schritt 6 der Spec).

### Task 5: Gigaset-Konto auf 283

- [ ] **Step 1:** Gerät „Gigaset283“ (Art Telefon) für 283 anlegen; Zugangsdaten zeigt die Oberfläche.
- [ ] **Step 2:** Max trägt im N610 (Web-Oberfläche 192.168.20.6) ein **freies** Konto ein: Server
  192.168.20.111, Port 5062, Benutzer/Anmeldename/Kennwort aus Step 1; die Konten 286/282 zur CME bleiben unberührt.
- [ ] **Step 3:** Prüfen, Ergebnis je Punkt notieren: klingelt bei Anruf von der App; Gigaset ruft App an; Halten
  am Gigaset, Übernehmen an der App; Hinweis-Anruf; Nachrichtenanzeige nach `*98`; die CME-Konten des Gigaset
  bleiben angemeldet (`show voice register pool 1` REGISTERED) – Review Focus 4.

### Task 6: Cisco-Dateien von der CME

**Files:**
- Create: `<Scratch>/umzug/cisco/` (alle Dateien), `<Scratch>/umzug/cisco.zip`

- [ ] **Step 1:** Liste per SSH: `show running-config | include ^tftp-server` → je Zeile Pfad und Alias.
- [ ] **Step 2:** Je Alias `tftp -m binary 192.168.20.4 -c get <alias>` in den Ordner (Unterordner wie im Alias);
  Erwartung: 90 Dateien.
- [ ] **Step 3:** Größen gegen `dir bootflash:/its/ …` bzw. `dir bootflash:/phones/8851-sip/` vergleichen;
  Abweichung = Datei neu holen, sonst Abbruch mit Liste.
- [ ] **Step 4:** ZIP bauen (Klingeltöne, `Desktops/800x480x24/…`, `RingList.xml`, `DistinctiveRingList.xml`), Firmware
  je Modell getrennt (8845: `sip8845_65.14-4-1-0401-1`, 6901: `SIP6901.9-3-1-SR3-1`, ATA190: `ATA190.1-2-2-003_SR2-1`,
  8851: `sip88xx.14-4-1-0301-6`).
- [ ] **Step 5:** Im Tab „Cisco-Telefone“ hochladen (ZIP und je Firmware). 8851 ist noch kein Modell
  (kommt mit den BLF-Tasten) – die Datei trotzdem ablegen. Erwartung: Tab zeigt Firmware je Modell, kein Fehler.

### Task 7: Leitungen vorbereiten

**Files:**
- Modify: `docs/superpowers/specs/2026-12-18-umzug-asterisk-design.md` (Abschnitt „Leitungen“)

- [ ] **Step 1:** Je Anbieter aus der CME (nur `show`) festhalten: sipgate (Registrar, Rufnummern, Absender in
  PPI), Giganetz (welche Rufnummern, wo angemeldet). Keine Kennwörter.
- [ ] **Step 2:** In die Spec schreiben: je Leitung Werte für den Tab Anlage, die Rufnummern (Ziel = Anschluss laut Tabelle; Rufnummern brauchen eine
  Leitung und entstehen deshalb erst hier), Reihenfolge des Umschaltens,
  Rückweg (Leitung in der Anlage löschen, CME meldet sich nach `expires` wieder an).
- [ ] **Step 3:** Commit:

```bash
git commit -m "Umzug: Leitungen vorbereitet" -- docs/superpowers/specs/2026-12-18-umzug-asterisk-design.md
```

### Task 8: Stand festhalten

- [ ] **Step 1:** CLAUDE.md, Abschnitt „Netz und Geräte“: „telefon“ als Anlage (Installation, Stand, was umgezogen
  ist); Memory „Cisco-Testgeräte“ prüfen.
- [ ] **Step 2:** Commit `Umzug: Stand nach Schritt 5` (nur CLAUDE.md), Push erst nach Rückfrage.
