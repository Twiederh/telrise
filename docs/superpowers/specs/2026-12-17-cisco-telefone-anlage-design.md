# Cisco-Tischtelefone in der Anlage ohne CME – Entwurf (17.12.2026)

Grundlage: Prüfbericht `2026-12-16-cisco-telefone-pruefung.md` (8845, ATA192, 6901 am Prüfstand, Gespräche, Halten
und Übernehmen, Töne, Uhrzeit). Dieser Entwurf macht daraus einen Teil der Anlage.

## Wozu

Wer von der CME auf die Anlage ohne CME (`ANLAGE=asterisk`) umsteigt, soll seine Cisco-Telefone weiter benutzen können,
auch in einer Installation bei anderen (`install.sh`). Heute geht das nur mit dem Prüfstand (`tools/cisco_pruef.py`) und
einem Skript, das Telefondateien aus Dateien der CME abschreibt. Ziel: telrise legt ein Cisco-Telefon an, die Anlage
stellt ihm alles bereit, und auf einer Nummer mit mehreren Geräten zeigt das 8845 Belegt/Gehalten wie an der CME.

## Ziele

1. **Telefon anlegen in telrise:** Typ (8845/88xx, 6901, ATA-Port 1/2), MAC, Nummer. telrise erzeugt die Telefondatei
   (`SEP<MAC>.cnf.xml`, `ATA<MAC>.cnf.xml` bzw. `ATA<MAC ohne die ersten zwei Ziffern>01.cnf.xml`) und den Zugang.
2. **Bereitstellung:** neuer Dienst `cisco` liefert die Dateien per TFTP (UDP 69) und HTTP (TCP 6970) aus, dazu
   deutsche Töne, Wählplan des ATA, Softkey-Datei und, falls hochgeladen, Firmware, Klingeltöne, Hintergründe.
3. **Neue Geräte erkennen:** fragt ein unbekanntes Gerät nach seiner Datei, zeigt telrise es mit MAC, Typ und Adresse
   als „neues Gerät gesehen“, mit Knopf „Anlegen“.
4. **Leitungsanzeige (Shared Line):** das 8845 zeigt Gespräche anderer Geräte derselben Nummer (rote LED = spricht,
   blinkend + „Forts.“ = gehalten), „Forts.“ übernimmt das gehaltene Gespräch.
5. **Kleinigkeiten aus der Prüfung fest eingebaut:** Uhrzeit (`Date` in der Antwort auf REGISTER, schon da),
   Info-REFER der Telefone (`application/x-cisco-alarm+xml`) → 202, Kurzwahl `x-cisco-serviceuri-abbrdial-…` (schon da).

## Nicht jetzt (aber mitgedacht)

- **Mehrere Nummern auf einem Gerät.** Jetzt eine Leitung je Gerät. Das Datenmodell und der Erzeuger der Telefondatei
  arbeiten aber schon mit einer Liste `leitungen` (heute Länge 1). Das 8845 meldet jede Leitung mit eigenem REGISTER
  und eigenem `authName` an (Prüfbericht); später kann also jede Leitung ein eigener Zugang werden, ohne Umbau von Kamailio.
- Deutsche Menüsprache (Sprachpakete von Cisco), HTTPS-Bereitstellung mit eigener ITL, Kennwort nicht im Klartext.
- Aufschalten (Join), Umleiten (iDivert), Konferenz und Parken per Softkey; BLF-Kurzwahltasten.
- Telefone an einem Standort mit Standort-Proxy (T1): Server in der Telefondatei ist `HOST_IP` der Zentrale.
- Übernehmen von Firmware usw. per Knopf von einer CME (kommt später; jetzt nur Hochladen).
- CME-Betrieb: Mit `ANLAGE=cme` ändert sich nichts. `kamailio.cfg` bleibt Zeichen für Zeichen gleich
  (`tests/test_kamailio_cfg.py`), neue Teile nur in `#!ifdef WITH_ASTERISK`.

## Darf nicht passieren

- Cisco-Dateien (Firmware, Sprachpakete, Klingeltöne, Hintergründe) im Repo oder in einem Image. Sie kommen nur durch
  Hochladen des Administrators. Unsere `g3-tones.xml` (selbst berechnet) darf mit.
- Port 69/6970 von außen erreichbar. Eine Installation auf einem VPS hätte sonst die Kennwörter der Telefone offen im Netz.
- Ein Telefon, das in einer Firmware-Schleife hängt, weil die Datei eine Firmware nennt, die nicht da ist (6901 am
  17.12.). `loadInformation` bleibt leer, solange keine Firmware für das Modell hochgeladen ist.
- Ein Telefon zeigt „frei“, obwohl auf der Nummer gesprochen wird, oder „Forts.“ führt zu einem Anruf nach draußen.

## Wege (entschieden)

**Bereitstellung:** drei Wege betrachtet.
- **A (gewählt): eigener Dienst aus dem telrise-Image im Host-Netz**, wie `sprache` mit eigenem `command`, als Modul
  „Cisco-Telefone“ (`cisco`) über den Agent schaltbar. telrise schreibt die Dateien in ein gemeinsames Volume, der Dienst
  liefert aus und meldet unbekannte MACs an telrise. Host-Netz, weil TFTP jede Antwort von einem neuen Port schickt; durch
  Dockers Portweiterleitung kommt die nicht zuverlässig zurück (der Prüfstand lief deshalb auf dem Host).
- B: TFTP/HTTP im telrise-Prozess. Verworfen: telrise läuft nicht im Host-Netz (TFTP-Problem), Port 69 wäre auch ohne
  Cisco-Telefone offen.
- C: fertige Server (`tftpd-hpa`, Traefik für 6970). Verworfen: kein Erkennen neuer Geräte, zwei fremde Bausteine.

**Leitungsanzeige:** nur ein sinnvoller Weg. Kamailio gibt die `SUBSCRIBE Event: dialog` der Cisco-Telefone an telrise,
telrise antwortet und schickt NOTIFYs im Format der CME (Cisco-Erweiterungen, Call-ID und Tags je Gespräch). Asterisks
eigene dialog-Meldungen und Kamailios `presence_dialoginfo` haben weder die Cisco-Erweiterungen noch die Tags des Zweigs;
ohne sie zeigt das 8845 nichts (Prüfbericht) und „Forts.“ ginge nicht.

## Wie es gebaut wird

### Daten (telrise)

Ein Cisco-Telefon ist ein Gerät der Art `telefon` in der bestehenden Geräteliste (`/api/phoneapp/mobiles`), mit
zusätzlichem Feld `cisco`:
```json
{"art": "telefon", "number": "22", "password": "…",
 "cisco": {"modell": "8845|6901|ata", "mac": "E840400D4BEE", "port": 1, "leitungen": [{"nummer": "22"}]}}
```
- `mac` groß, 12 Hex-Ziffern, eindeutig über alle Geräte (bei ATA: MAC + Port). `port` nur bei `ata`.
- `leitungen[0].nummer` = `number` des Geräts (eine Quelle für die Wahrheit; später mehr Einträge).
- Löschen des Geräts löscht seine Telefondatei. Nummer ändern, Kennwort neu, Name der Nummer ändern: Datei neu.
- **Neustart nach Änderung (meine Wahl):** Ändert sich etwas, das das Telefon zum Anmelden braucht (Nummer, Kennwort,
  Server), startet telrise das Telefon neu: `NOTIFY Event: service-control`, `action=restart` an seinen Contact über
  Kamailio (im Prüfbericht erprobt; das Telefon öffnet keinen eigenen Port, nur die Verbindung der Anmeldung geht).
  Dazu ein Knopf „Neu starten“ je Telefon. Ist das Telefon nicht angemeldet, nur Hinweis „startet beim nächsten Einschalten
  mit der neuen Datei“.
- **Vorhandene Geräte ohne `cisco` (meine Wahl):** „Anlegen“ bei einem gesehenen Gerät kann auch ein vorhandenes Tischtelefon
  wählen; dann bekommt es das Feld `cisco`, Name und Kennwort bleiben. So werden die Testgeräte am Prüfstand
  (`LAB8845a`, `LAB6901b`, `LABata1/2`) übernommen. Vorher den Prüfstand beenden, sonst ist Port 69 belegt.
- Nur mit `ANLAGE=asterisk`; mit CME gibt es das Feld und die Routen nicht.

### Telefondatei

Vorlagen je Modell im Repo (`cisco/vorlagen/8845.xml`, `6901.xml`, `ata.xml`), abgeleitet aus den Dateien der CME
(Prüfstand), ohne Kennwörter, MACs und Adressen. Der Erzeuger (`cisco_geraete.py`, ohne Flask, testbar) setzt ein:
- Server `HOST_IP`, Port 5062, Transport TCP (`transportLayerProtocol` 1) für 8845/6901, UDP (2) für das ATA
  (6901 über UDP: sendet von Port 1024, hört auf 5060, Kamailio erreicht es nicht).
- je Leitung: `name` = Nummer, `authName` = Gerätename, Kennwort, `displayName` = Name des Anschlusses,
  `featureLabel` = Nummer; Ersetzen nur innerhalb `<sipLines>` (`<name>` steht auch bei NTP, Diensten, Sprachen).
- `preferredCodec` g722 (8845/6901), g711ulaw (ATA); `dialTemplate` `dialplan.xml`, `kpml` 0 (ATA, sonst INVITE nach
  der ersten Ziffer); `softKeyFile` eigene Datei; `loadInformation` nur mit hochgeladener Firmware des Modells.
- Zeitzone aus `TZ` (Europe/Berlin → „W. Europe Standard/Daylight Time“; andere Zonen: Tabelle, Rest UTC), NTP leer
  (Uhr kommt über `Date`), Netz-Gebietsschema `Germany` (unsere Töne), Telefonbuch-/Dienste-URLs leer.
- Feste Dateien vom Erzeuger: `dialplan.xml` (aus den Nummernlängen der Anlage: interne Nummern sofort, 110/112 sofort,
  sonst Ende nach 3 s), `softkey_cme.xml` (ohne Aufschalten, Umleiten, Konferenz, Parken), `SIP_Germany/g3-tones.xml`
  (aus `tools/cisco/`).

Schreiben atomar in das Volume `cisco` (telrise rw, Dienst ro), Dateien mit Kennwort 0640.

### Dienst `cisco` (`cisco_dienst.py`)

- Aus dem Prüfstand abgeleitet: TFTP (RRQ, `blksize`/`tsize`, Antwort von neuem Port) und HTTP/1.1 auf 6970
  (`text/xml`; mit HTTP/1.0 verwirft das 8845 die Datei), nur Lesen, keine Pfade außerhalb des Volumes.
- Lauscht nur auf `HOST_IP` und antwortet nur Absendern aus privaten Netzen (RFC 1918, wie die Voreinstellung von
  `VERWALTUNG_NETZE`). Kein Port im Compose nötig (Host-Netz).
- Fragt ein Gerät nach `SEP…/ATA….cnf.xml`, die es nicht gibt: `POST /api/intern/cisco/gesehen` an telrise
  (MAC, Dateiname, Adresse, TFTP/HTTP; Token wie beim Agent), höchstens einmal je MAC und Minute.
- Protokoll: Anfragen mit Datei und Ergebnis, nie Inhalte.
- Compose: `installation/docker-compose.yml` (Profil `cisco`), `docker-compose.anlage.yml`, Testanlage. Agent: Modul
  `cisco` in `MODULE`, Tab Module zeigt es.

### Oberfläche (Tab Anlage)

```
Telefone                                             [+ Telefon]
  LAB8845a   Cisco 8845   00AABB445566   21   angemeldet
  Küche      Cisco 6901   E840400D4BEE   22   angemeldet
  Neues Gerät gesehen: SEP108CCF75E087 (192.168.20.40, 12:03)   [Anlegen] [Ausblenden]

Cisco-Dateien (Modul Cisco-Telefone)
  Firmware 8845: sip8845_65.14-4-1-0401-1     [Hochladen] [Entfernen]
  Klingeltöne: 32 Dateien, Hintergründe: 22 Dateien   [Hochladen (ZIP)]
  Hinweis: DHCP-Option 150 = <HOST_IP> setzen.
```
„Telefon hinzufügen“ bekommt die Wahl „Cisco-Telefon“ mit Modell, MAC, (Port), Nummer. Hochladen: einzelne Dateien
oder ZIP; Firmware-Bündel (`.loads` + `.zz.sgn`) werden am Namen erkannt, `loadInformation` = Name ohne `.loads`.

### Kamailio (nur `WITH_ASTERISK`)

- `SUBSCRIBE` mit `Event: dialog` von einem angemeldeten Tischtelefon → an telrise (`SHARED_LINE_PORT` 5074, wie die
  Meldungen `x-telrise-app`), mit Record-Route; NOTIFYs von telrise im Abo-Dialog zurück zum Gerät (`loose_route`).
  Das Abo muss zur Nummer des Geräts passen (sonst 403), wie heute bei INVITE/REFER.
- `REFER` außerhalb eines Dialogs mit `Content-Type: application/x-cisco-alarm+xml` → 202, nicht weiter, kein F2B.
  Andere REFER außerhalb eines Dialogs (iDivert) weiter 403/F2B wie heute.
- „Forts.“: `INVITE sip:<anrufer>@…` mit `Replaces` auf ein Gespräch derselben Nummer → zu Asterisk, nie nach draußen
  (heute schon: Replaces nur auf Gespräche derselben Nummer; prüfen, dass die Ziel-URI keine Leitung wählt).
- `optionsind`/`unot` im ersten REGISTER nicht bestätigen (einfaches 200), dann abonniert das Telefon `dialog`.

### Leitungsanzeige (telrise, `cisco_dialog.py`)

- Abo-Verwaltung im bestehenden SIP-Teil von `sharedline.py` (Port 5074): SUBSCRIBE → 200 und erstes NOTIFY
  (`notify-state="full"`), Expires wie angefragt (höchstens 7200), Ablauf und `expires=0` beenden.
- Quelle: AMI wie `halten.py` (`CHANNEL(pjsip,call-id|local_tag|remote_tag)`) für jeden Kanal Asterisk ↔ Gerät einer
  Nummer, Zustand verbunden/gehalten aus den Hold-Ereignissen, Anrufer aus dem gebrückten Kanal.
- Jedes Gerät der Nummer bekommt die Gespräche der **anderen** Geräte (`partial`, `version` je Abo zählt hoch): `confirmed`,
  gehalten mit `<param pname="+sip.rendering" pval="no"/>`, Ende `terminated`. Format genau wie die Aufnahme der CME im
  Prüfbericht (`call:` Namensraum mit `parmams`, `call:instance`, `call:orientation`, `call:lock`). Tags so, dass „Forts.“
  `Replaces: <call-id>;to-tag=<local-tag Asterisk>;from-tag=<remote-tag Gerät>` ergibt (wie die Apps).
- `early` nicht schicken: auf einer Nummer klingeln alle Geräte selbst.
- **Hinweis-Anruf beim Halten (entschieden 17.12.):** Cisco-Telefone mit laufendem dialog-Abo werden beim Hinweis-Anruf
  (`halten.py`, „Gehalten: …“, Kontext `hinweis-ruf`) ausgelassen; sie zeigen das Gespräch ja schon an und übernehmen per
  „Forts.“. Weg (Vorschlag, Einzelheiten dem Bauenden): telrise gibt beim `Originate` die auszulassenden Geräte mit
  (Kopfzeile wie `X-Telrise-Call`), Kamailio (`route HINWEIS_RUF`) lässt deren Contacts aus, wie heute Apps und das haltende
  Gerät. Hat ein Cisco-Telefon gerade kein Abo (Neustart von telrise, Abo abgelaufen), klingelt es wie bisher. Bleibt
  nach dem Auslassen kein Gerät übrig, gibt es keinen Hinweis-Anruf.
- Neustart von telrise: Abos sind weg, die Telefone erneuern sie spätestens nach Ablauf; Gespräche danach per
  `CoreShowChannels` wie die Besetztanzeige.

## Prüfen

- Unit-Tests (`tests/run.sh`): Erzeuger (je Modell gegen Fixture, Ersetzen nur in `sipLines`, kein Kennwort im Protokoll,
  leeres `loadInformation` ohne Firmware), Dienst (TFTP mit `blksize`/`tsize`, HTTP/1.1 + `text/xml`, 404 meldet
  „gesehen“, Pfad-Ausbruch, fremdes Netz ohne Antwort), dialog-NOTIFY gegen das Format der CME, Kamailio-Ausgabe mit CME
  unverändert.
- Testanlage (`tests/anlage/los.sh`, neuer freier Buchstabe, C ist vergeben): Gerät anlegen → Datei per TFTP und HTTP
  abrufbar; Gerät mit dialog-Abo klingelt beim Hinweis-Anruf nicht, ohne Abo schon; Test-Telefon abonniert `dialog` → NOTIFY bei Gespräch/Halten/Ende eines anderen Geräts; „Forts.“ per INVITE
  mit Replaces übernimmt; alarm-REFER 202; unbekannte MAC erscheint als „gesehen“.
- Echt am Prüfstand: 8845 (21), 6901 + ATA-Port 1 (22), ATA-Port 2 (23): Bereitstellung über den Dienst statt
  Prüfstand, LED und „Forts.“ am 8845 bei Gespräch auf 21 über eine App.

## Dem Bauenden überlassen

Aufteilung der Module und Dateinamen, Darstellung im Tab Anlage, Zeitzonentabelle, genaue Wählplanregeln aus den
Nummernlängen, Reihenfolge der Umsetzung (Vorschlag: Daten + Erzeuger, Dienst, Kamailio-Kleinigkeiten, Leitungsanzeige).
