# Konferenzräume ohne CME – Entwurf

Stand 15.12.2026, freigegeben von Max („passt so“). Teilprojekt 3, Teil A (Konzept `2026-12-12-eigenstaendige-anlage-design.md` §6: „Konferenzen – in Asterisk, ConfBridge, ohne Video“).

## Wozu

Ohne CME soll nichts fehlen, was die Anlage mit CME kann. Mit CME gibt es Konferenzräume zum Einwählen (Tab Voicemail, `features.py`), ohne CME gar keine. Gleiches Vorgehen wie beim Ansagemenü: ein gemeinsamer Kern für beide Betriebsarten, im CME-Betrieb bleibt alles Zeichen für Zeichen gleich.

## Ziele

- Konferenzräume im Tab Anlage: anlegen, ändern, löschen, sehen, wer drin ist.
- Je Raum dieselben Einstellungen wie mit CME: Name, Nummer, PIN, Moderator-PIN, höchstens N Teilnehmer (2–50 oder leer), Wartemusik ja/nein, Ansage der Teilnehmerzahl ja/nein.
- Im Raum dieselben Tasten wie mit CME (Teilnehmer: 1 stumm, 4/6 leiser/lauter; Moderator zusätzlich 2 sperren, 3 letzten entfernen, 9 alle stumm). Mit Moderator-PIN warten Teilnehmer auf den Moderator, der Raum endet mit ihm.
- Erreichbar intern über die Nummer, von draußen über eine eigene Rufnummer der Leitung (Ziel einer Rufnummer wie Anschlüsse und Menüs), aus dem Ansagemenü über die Aktion „Konferenzraum“.

## Nicht-Ziele

- Dreierkonferenz mitten im Gespräch (Tischtelefon, Apps): später, eigener Punkt.
- Video, Jitsi (eigenes Modul), Aufzeichnung von Konferenzen (kommt mit „Aufzeichnung“).
- Eigene Wartemusik hochladen: ohne CME gibt es nur die Klasse `default` (`asterisk/etc-anlage/musiconhold.conf`).

## Anti-Ziele

- Im CME-Betrieb ändert sich nichts an `extensions_conf.conf` und `confbridge_cme.conf` (Fixture wie `tests/daten/ivr-cme-vorher.conf`).
- Kein Weg nach draußen, an `*98`, `*8` oder 110/112 über einen Raum; ein Raum erreicht nur sich selbst.
- Eine falsche PIN lässt niemanden hinein (dreimal falsch → Ansage, auflegen, wie mit CME).

## Vorgehen (entschieden)

Nur ein sinnvoller Weg: ConfBridge in Asterisk, wie mit CME. MeetMe ist veraltet und braucht DAHDI-Timing, eine eigene Lösung außerhalb von Asterisk wäre ein Neubau ohne Gewinn.

1. **Gemeinsamer Kern** `konferenz.py`: Prüfung der Eingaben (heute `room_input` in `features.py`), Profile (`profiles`) und Kontexte `[conf-<id>]` (heute in `dialplan`), Auswertung von `confbridge list`. `features.py` nutzt den Kern; seine Ausgabe bleibt Zeichen für Zeichen gleich (Fixture der heutigen Ausgabe vorher anlegen).
2. **Ohne CME:** Tabelle `konferenz` (DB-Version 6; `id INTEGER PRIMARY KEY AUTOINCREMENT`, `nummer TEXT NOT NULL UNIQUE`, `name`, `inhalt` JSON mit pin, mpin, max, musik, ansage). `waehlplan.py` erzeugt `exten => <nummer>,1,Goto(conf-<id>,s,1)` in `[von-geraet]`, die Kontexte `[conf-<id>]` und `confbridge_anlage.conf`; Rufnummern mit einem Raum als Ziel springen in `[eigene]` dorthin. Brücken heißen wie mit CME `cme-<id>` usw. (getrennte Stacks, keine Kollision).
3. **Asterisk ohne CME:** `app_confbridge` in `asterisk/etc-anlage/modules.conf` (und was es braucht, z. B. `bridge_softmix`, `func_*` – fehlende Module scheitern leise, `los.sh` prüft das Protokoll), `confbridge.conf` mit denselben Menüs wie `asterisk/etc/confbridge.conf` und `#include cme/confbridge_anlage.conf`. Nach Änderungen `module reload app_confbridge.so` und `dialplan reload`.
4. **Nummern:** Pflicht, 2–5 Ziffern wie Anschlüsse, frei unter Anschlüssen, Gruppen, Menüs und Räumen (`_frei` um Räume erweitern, Menüs und Anschlüsse prüfen umgekehrt auch Räume).
5. **Ansagemenü:** Aktion `conf` auch ohne CME (`aktion_anlage`, Ziel = Raum-ID; der Editor `static/menue.js` kann sie schon, er bekommt `ziele.conf`). Ein Raum, den ein Menü oder eine Rufnummer benutzt, lässt sich nicht löschen und seine Nummer nicht ändern, ohne die Rufnummer anzupassen: „Wird noch benutzt: Menü …, Rufnummer …“ (wie bei Menüs).
6. **Oberfläche:** Abschnitt „Konferenzräume“ im Tab Anlage (`static/anlage.html/.js`), Felder wie im Tab Voicemail mit CME, dazu je Raum die Zahl der Teilnehmer gerade (`confbridge list`, beim Neuladen des Tabs). Rufnummern bekommen Räume als mögliches Ziel.
7. **Tests:** Unit-Tests für Kern, Wählplan, Prüfungen, CME-Fixture. Testanlage: neue Abläufe K… – zwei Teilnehmer hören sich (Ton von einem Telefon kommt beim anderen an), PIN richtig/falsch/dreimal falsch, Moderator-PIN (Teilnehmer wartet mit Musik, Raum endet mit Moderator), Höchstzahl, Anruf von draußen über die Rufnummer, Menü-Taste in den Raum, Taste 1 stumm, 110 im Raum gewählt führt nirgendwohin.

## Dem Umsetzer überlassen

Aufteilung in Aufgaben, Namen der Hilfsfunktionen, genaue Spalten des Abschnitts im Tab, Text der Fehlermeldungen (an die vorhandenen angelehnt), welche zusätzlichen Asterisk-Module ConfBridge in 20.6 braucht.

## Offen für später

Dreierkonferenz aus dem Gespräch; Konferenzen mit echter Leitung und echten Geräten testen; eigene Wartemusik ohne CME.
