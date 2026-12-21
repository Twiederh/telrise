# Voicemail im Betrieb ohne CME

Stand 14.12.2026, Teilprojekt 3, Teil A, erster Schritt. Gilt nur für `ANLAGE=asterisk`.
Weg 1 ist mit Max abgestimmt. Mit **(Vorschlag)** markierte Punkte sind noch nicht einzeln besprochen.

## Worum es geht

Ein Anruf, den niemand annimmt, endet heute nach 60 s ohne Ergebnis. Künftig kann der Anrufer eine Nachricht
hinterlassen, und der Angerufene hört sie in der App, am Tischtelefon oder per E-Mail. Zuerst läuft das bei Max, es
soll aber für jede Anlage ohne CME passen. Ansagemenü, Konferenzen und Aufzeichnung bekommen je einen eigenen Entwurf.

**Fertig ist es, wenn** ein verpasster Anruf von einer Leitung im Postfach landet und in der App, am Gigaset und per
E-Mail abrufbar ist, eingerichtet nur über die Oberfläche (Ausnahme: Zugang zum Mailserver, siehe E-Mail).

## Ziele

- Postfach je Anschluss und je Gruppe, einzeln einschaltbar im Tab Anlage
- Die vorhandenen Apps funktionieren ohne neuen Build
- Nachrichtenanzeige am Tischtelefon

## Nicht dabei

- Abfrage von unterwegs per Anruf, Mitteilung „Neue Sprachnachricht“ auf dem Handy
- Fax, Ansagemenü, Warteschlangen, Konferenzen, Aufzeichnung
- Dienst für die Cisco-Telefone (`vvm.py`)
- Zeitpläne und Umleitungen (Urlaub, Feierabend)
- Sicherung der Nachrichten: gehört zur Sicherung der ganzen Anlage in Teil B

## Darf nicht passieren

- Die Voicemail im Betrieb mit CME verhält sich anders als vorher.
- Das Anlegen eines Postfachs startet Asterisk neu oder trennt Gespräche.
- Eine Nachricht geht verloren oder landet im falschen Postfach.
- Ein Anrufer von draußen erreicht die Abfrage (`*98`) oder fremde Nachrichten.

## Verhalten

**Wann ein Anruf ins Postfach geht** (interne und externe Anrufer gleich):

| Fall | mit Postfach | ohne Postfach |
|---|---|---|
| niemand nimmt an | nach der eingestellten Klingelzeit, Vorgabe 25 s, erlaubt 5–120 s | wie bisher |
| alle Geräte besetzt | sofort | wie bisher |
| ein Gerät lehnt ab, oder Knopf „Voicemail“ in der App | sofort, alle Geräte dieser Nummer hören auf zu klingeln | Anruf endet |
| kein Gerät angemeldet, auch „Nicht stören“ überall | sofort | wie bisher |

- Geweckte iPhones zählen als erreichbar: Kamailio wartet wie bisher auf ihre Anmeldung, höchstens bis zum Ende der
  Klingelzeit.
- Gruppen: Es gilt die Klingelzeit der Gruppe und nur das Postfach der Gruppe, nie das eines Mitglieds. Lehnt ein
  Mitglied ab oder drückt „Voicemail“, klingelt es bei den anderen weiter **(Vorschlag)**.
- Gesprochen wird die deutsche Standardansage. Eine eigene nimmt man über `*98` auf.
- Eine Nachricht ist höchstens 3 Minuten lang, ein Postfach fasst 100 Nachrichten **(Vorschlag, nicht einstellbar)**.
- Hinweis-Anrufe bei gehaltenen Gesprächen und `*8` enden nie im Postfach.

**Abhören**

- *App:* Liste, Anhören, gehört/ungehört und Löschen wie mit der CME. Mitglieder einer Gruppe sehen auch deren
  Nachrichten, mit dem Namen der Gruppe vor dem Anrufer **(Vorschlag)**. Was einer löscht, ist für alle weg.
- *Benutzerseite:* dieselben Postfächer wie in der App.
- *Telefon:* `*98` öffnet das Postfach des eigenen Anschlusses ohne PIN, Kamailio hat das Gerät schon geprüft.
  `*98<Nummer>` öffnet ein anderes Postfach, etwa das der Gruppe, und fragt immer die PIN ab. Beides geht nur von
  angemeldeten Geräten.
- *Nachrichtenanzeige:* leuchtet am Tischtelefon, solange im eigenen Postfach oder in dem einer eigenen Gruppe neue
  Nachrichten liegen. Nach einer Anmeldung des Telefons wird der Stand erneut geschickt. Apps bekommen sie nicht.
- *E-Mail:* je Postfach eine Adresse, freiwillig. Die Aufnahme hängt an, die Nachricht bleibt im Postfach. Ist ein
  Whisper-Dienst eingetragen, steht die Abschrift in der Mail, sonst fehlt der Abschnitt ganz. Ein Fehler beim Abschreiben
  verhindert die Mail nicht.

**Einrichten** (Tab Anlage, beim Anschluss und bei der Gruppe)

```
Anschluss 21 · Empfang
  [x] Postfach     2 neue, 5 alte Nachrichten
      Klingelzeit [25] s    PIN [••••] (4–10 Ziffern)
      E-Mail [                              ]  (freiwillig)
```

- Bei Gruppen entfällt die Klingelzeit, sie steht schon bei der Gruppe.
- Die Verwaltung zeigt nur die Anzahl und spielt nichts ab **(Vorschlag)**. Anhören kann, wem die Nummer gehört.
- Die API gibt PINs nicht zurück. Ein leeres Feld lässt die PIN unverändert.
- Ist kein Mailserver eingetragen, steht das neben dem Feld E-Mail.
- Postfach abschalten: Nachrichten bleiben liegen und sind nach dem Einschalten wieder da.
- Anschluss oder Gruppe löschen: Die Oberfläche nennt die Zahl der Nachrichten und fragt nach, dann werden sie gelöscht.
  Sonst bekäme sie der nächste Inhaber der Nummer.

## Wege

1. **Voicemail von Asterisk (`app_voicemail`) mit eigener kleiner Verwaltung – gewählt.** Aufnahme, Ansagen, Menü und
   E-Mail sind mit der CME erprobt. `voicemail.py` bleibt dort fast unberührt. Preis: zwei Verwaltungen.
2. Die heutige Voicemail-Seite für beide Betriebsarten umbauen. Eine Seite, aber sie fragt überall den Router ab, und der
   Umbau träfe die laufende Anlage.
3. Eigene Voicemail in telrise. Volle Freiheit, aber Menü, Anzeige und E-Mail müssten neu entstehen.

## Aufbau

- **Nachrichten (gemeinsam):** Lesen, Pfadprüfung, Verschieben und Löschen kommen aus `voicemail.py` in ein eigenes Modul,
  das beide Betriebsarten benutzen. Das ist die einzige Änderung an der CME-Seite, vorher durch Tests abgesichert.
- **Verwaltung (neu):** Tabelle `postfach` (Nummer, PIN, Klingelzeit, E-Mail, eingeschaltet). telrise schreibt daraus
  `cme/mailboxes.conf` und den Wählplan und lädt nur `app_voicemail` und den Wählplan neu.
- **Anschluss an Apps und Benutzerseite:** Im Betrieb ohne CME füllt die Verwaltung `app.config["VOICEMAIL"]` wie
  `voicemail.py`. Neu ist darin, dass zu einer Nummer mehrere Postfächer gehören können. Ohne diese Angabe gilt das
  bisherige eine Postfach. `phoneapp.py` prüft weiter bei jedem Zugriff, ob das Postfach zur Nebenstelle gehört.
- **Wählplan:** Nach dem Klingeln entscheidet der Grund des Endes über das Postfach. Feste Teile stehen wie bisher in
  `etc-anlage/extensions.conf`, telrise schreibt nur die Daten.
- **Knopf „Voicemail“:** Die App antwortet mit 302 auf die Voicemail-Nummer, hier `*98`. Kamailio macht daraus in
  diesem Betrieb ein 603. Das beendet das Klingeln aller Geräte der Nummer, und Asterisk nimmt das Postfach. Das Ziel im
  302 wird nie benutzt, ein Gerät kann also keinen Anruf beliebig umleiten.
- **Nachrichtenanzeige:** telrise hört die Änderungen über AMI mit, zählt eigenes Postfach und Gruppen zusammen und lässt
  Asterisk ein NOTIFY (`message-summary`) schicken. Kamailio reicht es nur an Tischtelefone weiter, heute beantwortet
  es solche Anfragen selbst mit 200.
- **Stack:** `anlage-web` bekommt das Volume `spool`. Mailserver und `WHISPER_URL` kommen als Variablen in
  `docker-compose.anlage.yml`, beide dürfen leer sein. In die Oberfläche kommen sie mit Teil B. Whisper selbst kommt
  nicht in diesen Stack.

## Randbedingungen

- `kamailio.cfg` bleibt ohne `WITH_ASTERISK` Zeile für Zeile gleich (`tests/test_kamailio_cfg.py`).
- Asterisk lädt Module einzeln (`autoload=no`). Fehlt eins, scheitert der Wählplan leise; `los.sh` sucht danach.
- Nur telrise schreibt in die Datenbank. Bestehende Datenbanken bekommen die Tabelle beim Start.
- Die PIN muss Asterisk im Klartext lesen, wie heute mit der CME. Sie steht nie im Protokoll.
- Keine `.github/workflows` ändern. Keine Anrufe über die sipgate-Anmeldung der CME, 110/112 nur am simulierten Amt.

## Zuerst ausprobieren

1. Beendet das 603 aus dem 302 wirklich das Klingeln auf allen Geräten, auch auf iPhones, die nach dem Push noch nicht
   angemeldet waren?
2. Zeigt das Gigaset N610 das NOTIFY an, das ohne eigenes Abo kommt? Falls es ein Abo verlangt, kommt der Befund zu
   Max, bevor mehr gebaut wird. Alles andere hängt davon nicht ab.

## Prüfen

- Testanlage (`tests/anlage/los.sh`), neue Abläufe: keine Annahme, besetzt, abgelehnt, 302 bei zwei klingelnden Geräten,
  niemand angemeldet, Gruppe, Anruf vom simulierten Amt, Anschluss ohne Postfach, `*98` mit und ohne fremde Nummer,
  falsche PIN, Anrufer von draußen auf `*98`, Anzeige an und aus, Nachrichten nach einem Neustart noch da.
- Python-Tests: Zugriff auf fremde Postfächer, Gruppen, Löschen eines Anschlusses, PIN nie in der Antwort; Voicemail mit
  CME unverändert.
- Echt, mit Max: verpasster Anruf über die Deutsche Giganetz, Abruf auf iPhone, Mac und Gigaset, E-Mail.

## Dem Bauenden überlassen

- Name und Schnitt der Module, Aufteilung der Kontexte, Wortlaut der Oberfläche
- Was mit einer PIN geschieht, die jemand im Telefonmenü ändert: Sie muss entweder erhalten bleiben oder dort nicht
  änderbar sein. Stillschweigend überschreiben darf telrise sie nicht.
