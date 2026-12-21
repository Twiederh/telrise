# Kurznummern für externe Rufnummern (Schatten-Rufnummernplan) – Entwurf

> **Abgelöst** (18.12.) durch `docs/superpowers/specs/2026-12-18-rufnummer-am-anschluss-design.md`: Die Kurznummern sind zurückgebaut, die interne Nummer ist die des Anschlusses.

Stand 18.12.2026, mit Max abgestimmt.

## Wozu

Jede externe Rufnummer bekommt intern eine Kurznummer (3–4 Ziffern). Wer sie im Haus wählt, erreicht dasselbe Ziel wie ein
Anrufer von draußen unter der vollen Nummer (Zentrale, Menü, Fax …), ohne die volle Nummer zu wählen. Vorbild ist
`num-exp` der CME (`num-exp 286 +4930274191286`, dort heute von Hand gesetzt).

## Ziele

- Beide Betriebsarten: ohne CME über den Wählplan, mit CME über `num-exp` je DN.
- Ein Standardmuster für die ganze Anlage, je Rufnummer überschreibbar (Muster oder feste Zahl) oder leer (keine).
- Vorschau „Für alle ohne Kurznummer anlegen“, Konflikte sichtbar und ausgelassen.

## Nicht-Ziele

- Kurznummern von draußen oder über Adressen erreichbar machen.
- Anzeige oder Absender ändern (bleibt volle Nummer bzw. Anschluss).
- `num-exp` mit Platzhaltern (`2..`) verwalten; sie werden nur angezeigt.

## Anti-Ziele

- Eine Kurznummer darf nie nach draußen führen oder einen Notruf (110–119) verdecken.
- `ANLAGE=cme`: Ohne Kurznummern bleibt alles Zeichen für Zeichen wie bisher; `kamailio.cfg` unberührt.
- Ohne CME: Eine Anlage ohne Kurznummern hat denselben Wählplan wie vorher.

## Regeln

- Muster: Ziffern und `X`, 3–4 Zeichen, keine 0 vorn. Jedes `X` übernimmt die Ziffer an derselben Stelle vom Ende der
  Rufnummer: `XXX` + `+4930274191286` → `286`; `1XX` + `…4191078` → `178`. Gespeichert wird die errechnete Zahl.
- Feld je Rufnummer: leer = keine Kurznummer; Muster oder 3–4 Ziffern.
- Standardmuster: DB-Dokument `kurznummern` `{"muster": "XXX"}` (leer = kein Standard). Es füllt neue Rufnummern vor und
  dient dem Knopf „Für alle ohne Kurznummer anlegen“ (Vorschau, dann Ausführen).
- Prüfung: keine 0 vorn, nicht 110–119, eindeutig unter allen Kurznummern, nicht gleich einer intern vergebenen Nummer.
  Bei einem Konflikt wird nichts gespeichert, die Meldung nennt ihn („Kurznummer 286 ist schon Anschluss Müller“).

## Ohne CME (`ANLAGE=asterisk`)

- Spalte `kurz` in Tabelle `rufnummer` (neue DB-Version).
- Wählplan: in `[von-geraet]` je Kurznummer `exten => <kurz>,1,Goto(eigene,<e164>,1)`. Damit gelten dieselben Ziele wie beim
  Wählen der vollen eigenen Nummer. Nicht in `von_adresse()`, nicht in `[von-jitsi]`, nicht in Menüs.
- Gemeinsamer Nummernraum: `_frei` kennt die Kurznummern (Art „Kurznummer von <e164>“); umgekehrt prüft die Kurznummer
  gegen Anschlüsse, Gruppen, Menüs, Räume, Fax, Jitsi.
- Oberfläche: Feld „Kurznummer“ bei den Rufnummern im Tab Anlage, Standardmuster und Vorschau-Knopf dort.

## Mit CME (`ANLAGE=cme`)

> **Zurückgestellt (18.12.):** Max: „lass den CME erst mal raus, da funktioniert das noch nicht“. Umgesetzt ist nur der Betrieb ohne CME.

- Kurznummer als Feld im Formular der DN (Tab Rufnummern). Speichern: `no num-exp <alt> <nummer>` (falls vorhanden),
  `num-exp <kurz> <nummer>`. DN löschen nimmt ihr `num-exp` mit heraus. Nummer der DN ändern zieht das `num-exp` nach.
- Lesen: `show running-config | include ^num-exp`. Ein `num-exp` mit fester Kurznummer und genau passender DN-Nummer gilt
  als deren Kurznummer (so erscheint das vorhandene `num-exp 286 +4930274191286` sofort). Andere Einträge (Platzhalter,
  ohne DN) zeigt der Tab nur an.
- Prüfung zusätzlich gegen alle DN-Nummern und alle übrigen `num-exp`.
- Standardmuster und Vorschau-Knopf im Tab Rufnummern.

## Ansätze

1. **Kurznummer je Rufnummer, Muster als Eingabehilfe** (gewählt): einfach, jede Ausnahme direkt sichtbar, auf der CME
   genau ein `num-exp` je DN.
2. Nur ein Muster (Platzhalter-`num-exp` wie `num-exp 2.. +49302741912..`): weniger Einträge, aber keine Ausnahmen je
   Nummer (`1XX` für Nummern mit 0) und ohne CME schwer gegen den Nummernraum zu prüfen.
3. Muster je Leitung: ohne CME naheliegend, mit CME gibt es keine Leitungen; verworfen zugunsten eines gemeinsamen Musters.

## Dem Bauenden überlassen

Feldnamen der API, genaue Platzierung im Formular, Texte der Meldungen, Testfälle (Unit-Tests für Muster und Prüfung,
Wählplan-Ausgabe, CME-Befehle gegen Demo/Fake; ein Ablauf in der Testanlage: Kurznummer wählen → Ziel klingelt, nichts
beim Amt).
