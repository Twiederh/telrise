# BLF-Tasten an Cisco-Telefonen (Anlage ohne CME) – Entwurf

Stand 18.12.2026, Entscheidung Max („mach alles so“).

## Zweck

Beim Umzug von der CME bekommt jedes Cisco-Telefon nur noch **eine** Leitung (das 8845 hat auf der CME heute
vier: DN 2, 4, 5, 8). Statt der übrigen Leitungen gibt es Kurzwahltasten auf interne Anschlüsse, die per LED
zeigen, ob der Anschluss frei ist, klingelt oder spricht. Drücken wählt die Nummer; klingelt es dort gerade,
holt der Druck den Anruf heran.

**Priorität:** niedrig. Kritisch für den Umzug sind Gigaset und Softphones (siehe
`2026-12-18-umzug-asterisk-design.md`). Ein Fehler an den Tasten darf weder Anmeldung noch Gespräche der
Cisco-Telefone stören und den Umzug nicht aufhalten.

## Ziele

- Modelle 88xx (8845, 8851, 8865; 8851 ist dieselbe Gerätefamilie, nur eigene Firmware-Datei) in der
  Anlage ohne CME (`ANLAGE=asterisk`).
- Je Gerät eine Liste „Tasten“ im Tab „Cisco-Telefone“: Nummer und Beschriftung, Reihenfolge = Tasten 2, 3, …
- Wählbar nur Anschlüsse der Anlage (keine Gruppen, Menüs, Räume, Adressen, Nummern draußen).
- LED: frei, klingelt (blinkt), spricht/gehalten (an). Zustand aus der Besetztanzeige (`praesenz.py`).
- Drücken bei „klingelt“ = Heranholen wie `**<Nummer>` (Rechte wie dort), sonst Anruf an die Nummer.
- Unsichtbar (Besetztanzeige) zeigt „unbekannt“/aus; Heranholen geht trotzdem (wie in den Apps).
- Jeder interne Anschluss darf jeden beobachten und heranholen; keine Freigaben je Anschluss
  (Entscheidung Max 18.12.).
- Ändern der Tasten schreibt die Telefondatei neu und startet das Telefon neu (wie Nummer/Kennwort heute).

## Nicht-Ziele

- Keine Tasten am Gigaset, an 6901 oder ATA.
- Keine zweite Leitung je Gerät (bleibt „Liste für später“).
- Nichts im CME-Betrieb; `kamailio.cfg` mit `ANLAGE=cme` bleibt Zeichen für Zeichen gleich.
- Kein Übernehmen eines schon verbundenen Gesprächs eines anderen Anschlusses über die Taste (nur Klingeln).

## Anti-Ziele

- Abos für fremde Nummern dürfen keine Gesprächsdaten an Geräte außerhalb der Anlage liefern
  (nur angemeldete Tischtelefone, wie `DIALOG_ABO`).
- Die Taste darf keinen Weg nach draußen öffnen (Heranholen nur `**<Anschluss>`, nie Gruppen/110).
- Kein Verhalten der übrigen Geräte ändert sich, solange kein Telefon Tasten hat.

## Was schon da ist

- Zustände je Anschluss: `praesenz.py` (Quellen `ami`, Kamailio), inkl. unsichtbar.
- Heranholen: `**<Nummer>` in `[von-geraet]` mit Rechteprüfung.
- dialog-Abos von Tischtelefonen: Kamailio `route DIALOG_ABO` → telrise 5074 (`sharedline.py`,
  `cisco_dialog.py`), bisher nur für die eigene Nummer (sonst 403).
- Telefondatei: `cisco_geraete.telefondatei`, Vorlage `cisco/vorlagen/8845.xml` (Zeilenblock je Leitung,
  `featureID` 9).
- Prüfstand `tools/cisco_pruef.py` (192.168.20.111, altes 8845 SEP00AABB445566): protokolliert jede Nachricht.

## Unbekannt: Protokoll des Telefons

Wie die CUCM-Firmware der 88xx BLF abonniert (Event `presence` mit PIDF, `dialog`, oder eine Liste/RLS)
und was sie beim Drücken während „klingelt“ sendet (INVITE an die Nummer, an einen Pickup-Code, REFER mit
`x-cisco-remotecc`), ist am Gerät zu klären. Ebenso die Einträge der Telefondatei (`featureID` für BLF-Kurzwahl,
`featureOptionMask` für Pickup).

## Ansätze

1. **Erst Mitschnitt am Prüfstand, dann bauen (gewählt).** BLF-Zeile in die Datei des Prüfstands, Abo und
   Tastendruck mitschneiden, `cisco_pruef.py` um passende NOTIFYs erweitern. Danach steht fest, was Kamailio
   und telrise sprechen müssen. Kostet einen Handtest am Telefon, vermeidet Raten.
2. Direkt nach Annahme bauen (presence/PIDF wie die CME). Schneller, aber wenn das Telefon anders abonniert,
   ist ein Teil umsonst.
3. BLF über die CME nachstellen (`blf-speed-dial` im Pool) und dort mitschneiden. Verworfen: ändert die
   produktive CME.

## Aufbau (nach dem Mitschnitt zu bestätigen)

- **Daten:** `cisco.tasten = [{"nummer", "name"}]` am Gerät (`/api/phoneapp/mobiles`), nur 88xx, höchstens
  so viele wie das Modell freie Tasten hat; Nummer muss ein Anschluss sein (sonst 400).
- **Telefondatei:** je Taste ein `<line button="n">` mit BLF-Kurzwahl (Werte aus dem Mitschnitt).
- **Kamailio (`#!ifdef WITH_ASTERISK`):** Abo eines angemeldeten Tischtelefons für eine fremde Nummer nur,
  wenn die Nummer zu den Tasten dieses Geräts gehört (htable aus einer Datei von telrise, wie `kinur`/`ln`),
  sonst weiter 403. Weiter an telrise mit `X-Telrise-Geraet`.
- **telrise:** beantwortet die Abos aus `praesenz.py` (eigene Klasse neben `cisco_dialog`), NOTIFY bei jedem
  Zustandswechsel der beobachteten Nummer, Abos überleben einen Neustart wie die dialog-Abos.
- **Heranholen:** Was das Telefon beim Drücken schickt, wird in Kamailio/Asterisk auf `**<Nummer>`
  abgebildet (nie direkt `Pickup()` aus einer Kopfzeile).
- **Oberfläche:** Tab „Cisco-Telefone“, je Gerät Abschnitt „Tasten“ (hinzufügen, entfernen, Reihenfolge).
- **8851:** als Modell `8851` (gleiche Vorlage wie 8845, eigener Firmware-Eintrag).

## Tests

- Unit: Telefondatei mit Tasten, Prüfung der Daten, NOTIFY-Inhalt je Zustand, unsichtbar.
- Testanlage: neue Abläufe (Abo für Tastennummer ok, fremde Nummer 403, Zustandsfolge frei → klingelt →
  spricht → frei, Heranholen über die Taste, kein Weg nach draußen).
- Am Prüfstand: LED und Heranholen am echten 8845.

## Dem Umsetzer überlassen

Namen von Klassen und Dateien, Form der htable, Aufteilung der Abläufe.
