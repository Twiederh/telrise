# Rufnummer am Anschluss statt Kurznummer (Entwurf, 18.12.)

Ersetzt den Ansatz aus `2026-12-18-kurznummern-design.md`. Nur `ANLAGE=asterisk`.

## Warum

Max: „Eigentlich sollten alle Geräte e164er Nummern haben und zusätzlich eine dreistellige Schattennummer.“
Mit der Kurznummer gab es drei Nummern (Rufnummer, Kurznummer, Anschlussnummer). Gewollt sind zwei: Die E.164 ist die
Nummer des Anschlusses, die dreistellige Anschlussnummer ist seine interne Schattennummer (wie `num-exp` an der CME).

## Ansätze

- **A (gewählt):** Der Anschluss trägt seine E.164 (Feld „Rufnummer“). Die Anschlussnummer bleibt der interne Schlüssel
  (Anmeldung, Voicemail, Besetztanzeige, Chat unverändert) und wird beim Anlegen per Muster aus der E.164 vorgeschlagen.
- B: Anschluss = E.164, Geräte melden sich mit `+49…` an. Verworfen: Umbau von Kamailio, Apps, Cisco, Voicemail, Chat,
  Standorten und fast aller Abläufe, ohne Nutzen für Max.

## Verhalten

- Formular Anschluss: zuerst „Rufnummer (E.164)“ mit Leitung (beides optional), dann „Interne Nummer“. Bei einem neuen
  Anschluss füllt die Oberfläche die interne Nummer beim Tippen der Rufnummer per Standardmuster vor (`XXX`, `1XX`, Regeln
  aus `kurznummer.eingabe`), solange der Nutzer sie nicht selbst geändert hat. Prüfung der internen Nummer wie bisher
  (2–5 Ziffern, frei im Nummernraum).
- Speichern mit Rufnummer: Zeile in `rufnummer` (e164, leitung, ziel = Anschluss) anlegen bzw. ändern, `abgehend` = diese
  Rufnummer. Ist die E.164 schon Rufnummer eines anderen Ziels: Fehler „… gehört schon zu …“. Wechsel der Rufnummer: die
  alte Zeile bleibt nur, wenn sie inzwischen auf etwas anderes zeigt, sonst wird sie gelöscht. Rufnummer leeren: Zeile
  weg, `abgehend` leer.
- Die Rufnummer eines Anschlusses ist `abgehend`, wenn es eine Rufnummer mit Ziel = dieser Anschluss ist.
  Liste der Anschlüsse: Spalten „Rufnummer“ und „Intern“. Ohne eigene Rufnummer bleibt die Auswahl „Nummer nach draußen“
  (z. B. die Hauptnummer) wie bisher; mit eigener Rufnummer ist sie fest diese.
- Karte „Rufnummern“ bleibt für Gruppen, Fax, Menüs, KI-Empfang und Zusatznummern; die Rufnummern der Anschlüsse stehen dort
  weiter (mit Ziel), ändern geht wie bisher. Standardmuster wandert dorthin, wo Anschlüsse angelegt werden.
- Entfällt: Spalte Kurznummer, Feld im Rufnummer-Formular, „Für alle ohne Kurznummer anlegen“ mit Vorschau,
  Wählplanzeilen für Kurznummern, `kurz_belegt`/`kurz_setzen`, `/api/kurznummern/vorschau|anlegen`, Kurznummern in der
  Cisco-`dialplan.xml`. `GET/PUT /api/kurznummern` bleibt nur für das Standardmuster.
- DB-Version 12: `UPDATE rufnummer SET kurz = NULL` (Spalte bleibt ungenutzt, sonst bräche ein Zurück auf Version 11);
  Anschlüsse ohne `abgehend` mit genau einer Rufnummer, die auf sie zeigt, bekommen diese als `abgehend`.

## Nicht-Ziele

Keine Anmeldung mit E.164, kein CME-Teil, kein Massen-Anlegen von Anschlüssen aus Rufnummern.

## Dem Bauenden überlassen

Aufteilung im Formular, Texte der Fehlermeldungen, Ablauf N1 umschreiben (Anschluss mit Rufnummer anlegen, vom Amt
erreichbar, nach draußen mit dieser Nummer, Kurznummer-Zeilen fehlen im Wählplan).
