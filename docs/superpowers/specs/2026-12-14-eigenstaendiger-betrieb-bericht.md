# Bericht: Eigenständiger Betrieb ohne CME

Stand 14.12.2026. Zum Plan `docs/superpowers/plans/2026-12-12-eigenstaendiger-betrieb.md`, Teilprojekt 2.

## Ergebnis
**Die Testanlage telefoniert ohne CME über eine echte Leitung in beide Richtungen.** Klingeln, Push, Halten und Übernehmen laufen dabei mit iOS-App, Mac-App und Gigaset N610. Verwaltet wird alles im Tab Anlage von telrise.

Mit `ANLAGE=cme` (Standard) bleibt alles wie bisher. Nach dem Merge am 14.12. von Max auf der Anlage mit CME geprüft: Halten und Übernehmen zwischen iPhone, Mac und 8845 gehen.

## Echte Leitung
Anbieter Deutsche Giganetz, Anmeldung mit Benutzername, UDP. Geprüft am 14.12. mit Mitschnitt auf der Testanlage (192.168.20.111).

| Ablauf | Ergebnis |
|---|---|
| Anmeldung | ok |
| Anruf herein, Push, App nimmt an | ok (iOS-App Build 491) |
| Ton über 2 Minuten | ok, 134 s in beide Richtungen, größte Lücke 0,8 s, vermutlich beim Gerätewechsel |
| G.722 | ok, vom Anbieter bis zur Anlage |
| G.711 | nicht geprüft, der Anbieter wählte immer G.722 |
| Anruf hinaus | ok |
| Absender | ok, draußen erscheint die eingestellte Rufnummer |
| Halten, Übernehmen App ↔ Gigaset | ok, das Gigaset über den Hinweis-Anruf |
| Halten, Übernehmen iOS ↔ Mac | ok |
| `*8` am Gigaset | ok laut Max, im Mitschnitt nicht einzeln belegt |
| Auflegen von beiden Seiten | ok |
| Anruf herein nach langer Ruhe | ok, der Anruf erreichte die Anlage nach 2 h 20 min ohne Gespräch |
| Notrufleitung | nur in der Oberfläche und gegen das simulierte Amt geprüft, nie gewählt |

### Was dabei auffiel
- **Gerufene Nummer fehlt:** Der Anbieter nennt bei eingehenden Anrufen nur den Namen des Kontos. Je Leitung einstellbar: „Nur der Kontoname, immer die eine Rufnummer der Leitung“. Eine solche Leitung kann nur eine Rufnummer haben.
- **Name und interne Nummer gingen nach draußen:** Die erste Antwort auf einen Anruf von draußen nannte dem Anbieter manchmal den Anschluss (`P-Asserted-Identity`), ein Wettlauf in Asterisk. Behoben mit der Option `I` beim Wählen, nachgestellt im Ablauf A14.

## Nur gegen das simulierte Amt geprüft
Diese Teile liefen nie gegen eine echte Gegenstelle:
- Leitungsart **Fritz!Box**
- Leitungsart **TK-Anlage** (ohne Anmeldung)
- andere Anbieter als Deutsche Giganetz, darunter sipgate. Offen ist dort, ob sipgate die eigene Nummer in der `P-Asserted-Identity` annimmt (die CME schickt `P-Preferred-Identity`).
- Nummern ohne + (`49…`), hinaus und herein
- **Notruf**, Reihenfolge der Leitungen und Ausweichen bei Ausfall
- Grenzen: Minuten pro Tag, gleichzeitige Gespräche, Sperre für Ausland
- mehrere Leitungen gleichzeitig

Über **TCP und TLS** hat sich noch keine Leitung angemeldet, auch nicht am simulierten Amt.

## Automatische Prüfung
- `tests/run.sh`: alle Python-Tests
- `tests/anlage/los.sh`: 41 Abläufe mit Test-Telefonen, S = intern, A = Leitungen

## Bekannte Grenzen
- Laufende Gespräche zählen erst am Ende zu den Minuten. Mehrere gleichzeitige können die Grenze überschreiten.
- Startet telrise neu, während ein Gespräch gehalten wird, findet `*8` nichts. Startet Kamailio neu, wird das Übernehmen mit 403 abgelehnt.
- Alle Apps einer Anlage benutzen denselben Schlüssel und können damit Daten anderer Nummern abrufen. Das ist mit CME genauso.
- SIP-Adressen von außen (`name@domain`) gibt es ohne CME noch nicht.

## Noch nicht enthalten (Teilprojekt 3 und 4)
Voicemail, Ansagemenü, Konferenzen und Aufzeichnung ohne CME, Installationsskript, Assistent, Sicherung der Datenbank, Notruf bei Internetausfall.

## Anhang: zurückgestellte Kleinigkeiten
- keine Warnung, wenn nach Rückweg+erneutem Umstieg eine JSON-Datei neuer ist als die DB (dokumentiert).
- telrise-Neustart beim Halten → *8 findet nichts; Kamailio-Neustart beim Halten → Übernehmen 403; Reihenfolge verbunden/Hold nach AMI-Login.
- /static/acme.js und sharedline.js werden jetzt auch mit CME ausgeliefert → Karten Zertifikat und Shared Line erscheinen.
- kein Hinweis im Tab Anlage, wenn einem Standort die Vorwahl fehlt.
- Adresse des Providers (identify match=Name) löst Asterisk nur beim Laden auf; nach einem Wechsel der IP hängt die Zuordnung eingehender Anrufe allein an line=, ungeprüft.

## Anhang: Entscheidungen während der Umsetzung
Stichworte aus dem Arbeitsprotokoll, meist mit dem Preis, falls die Entscheidung falsch war.

- Aufgabe 2: Ordner nicht beschreibbar (Neuinstallation, vor Asterisks chown) → Db startet trotzdem, liest JSON, put meldet Fehler — telrise lief bisher auch so an — falls falsch: Fehler fällt erst beim Speichern auf.
- Aufgabe 2: DB mit höherer user_version wird abgelehnt (RuntimeError, telrise startet nicht) — sonst Schaden an neuerem Schema — nur nach Downgrade relevant.
- Aufgabe 4: voicemail.py und sharedline.py unverändert — im Betrieb cme nichts umzustellen, Abschaltung kommt mit dem zweiten Treiber (Aufgabe 6) — falls falsch: etwas mehr Arbeit dort.
- Aufgabe 4: ANLAGE=asterisk bricht bis Aufgabe 6 mit klarer Meldung ab — sonst liefe telrise halb — keine Kosten.
- Aufgabe 4: Vergleichsdatei enthält auch die show-Befehle und das save, nicht nur configure — strenger als der Plan.
- Abschluss: kaputte telrise-phoneapp.json → App-Schlüssel wird nicht neu erzeugt, Apps gehen bis zur Reparatur nicht — besser als dauerhaft neuer Schlüssel.
- Abschnitt B: Branch eigenstaendiger-betrieb-b ab 5077412 (Ruling: eigener Branch, A ist gemergt). BASE Task 5: 5077412
- Aufgabe 5: func_import.so gibt es in Asterisk 20 (Ubuntu) nicht, IMPORT ist trotzdem da — Zeile weggelassen — keine Kosten.
- Aufgabe 5: wiederverwendete fremde Call-ID → 403, sonst ließe sich own überschreiben (S6 umgehen) — Test in Aufgabe 7.
- Aufgabe 5: INVITE mit Replaces bekommt Ziel "uebernehmen" statt Nummer der Gegenstelle — sonst 404 bei Gegenstellen ohne Wählplan-Eintrag (unterdrückte Nummer) — Wählplan muss uebernehmen enthalten (Aufgabe 6).
- Aufgabe 6: feste Kontexte (anrufer, zum-geraet, holen) in etc-anlage/extensions.conf, telrise schreibt nur von-geraet/anschluss — weniger erzeugter Text — keine Kosten.
- Aufgabe 6: Nummer 11 ebenfalls gesperrt (Anfang von 110/112) — keine Kosten.
- Aufgabe 6: Klingeldauer in Kamailio ohne CME 125 s statt 30 s, sonst enden Gruppen/Dial nach 30 s.
- Aufgabe 6: ANLAGE=asterisk: app_held meldet noch nichts (Tags der App nützen anderen nichts), kommt mit Aufgabe 8.
- Aufgabe 7: S8-S11, S13 brauchen *8 (held/…) und laufen erst mit Aufgabe 8.
- Aufgabe 7: cancel_b_method=2 hilft nicht (tm: F_CANCEL_B_KILL gibt auf, wenn noch kein 180 da ist). Ursache: Rennen zwischen 200 und 180 im Millisekundenbereich. Abhilfe: 20 ms warten in onreply_route[TO_APP]; 150 Runden, 48 Rennen, 0 Fehler.
- Aufgabe 7: Netzbereich per NETZ einstellbar, Testanlage nutzt 172.30.78 (versuch_lab belegt 172.30.77 noch).
- Aufgabe 8: Entscheidend ist der haltende Kanal in held/<nr>, nicht die Gegenseite (die kann wechseln).
- Aufgabe 8: S18 beendet Asterisk hart statt docker restart (sonst meldet der geordnete Stopp das Ende schon selbst, verbunden() bliebe ungeprüft).
- Aufgabe 8: zusätzlicher Ablauf S21 (Makeln); los.sh scheitert auch bei Fehlern im Wählplan. Dabei gefunden: func_cut fehlte, Nummer/Name am angerufenen Kanal wurden nicht gesetzt.
- Aufgabe 9: eigene Startseite static/anlage.html statt Umbau von tabs.js/index.html – die Oberfläche der CME bleibt dadurch unberührt.
- Aufgabe 9: Geräte stehen nur im Tab Anlage, im Tab Softphone entfällt der Teil.
- Aufgabe 9: Nummer eines Geräts ändern nur per Entfernen und neu Anlegen (Schnittstelle kann es, Knopf fehlt).
- Abschluss: gemeinsamer App-Schlüssel (Apps einer Anlage können Daten anderer Nummern abrufen) bleibt — Altbestand, eigene Aufgabe, Max entscheidet.
- Aufgabe 10: Zustand aus „pjsip show registrations/contacts“ statt AMI PJSIPShowRegistrationsOutbound — dort steht bei Stille und Ablehnung gleich „Rejected“, NextReg 0 — kurz vor dem nächsten Versuch (30 von 300 s) zeigt eine abgelehnte Leitung „nicht erreichbar“.
- Aufgabe 10: external_media_address für UDP steht in etc-anlage/pjsip.conf (transport-udp), pjsip() erzeugt nur TCP/TLS-Transporte — Port 5080 gibt es nur einmal.
- Aufgabe 10: „fest“ verlangt höchstens eine Rufnummer (beim Anlegen gibt es noch keine); fehlt sie, meldet es Aufgabe 12.
- Aufgabe 10: OPTIONS-Abfrage nur bei Leitungen ohne Anmeldung — Provider ohne Antwort gälten sonst als tot.
- Aufgabe 10: notruf_leitung eines Standorts schon jetzt über die API setzbar (Aufgabe 11 braucht es).
- Aufgabe 11: AstDB behält beim Start die Minuten von heute und liegt im Volume „asterisk“ — sonst hebt jeder Neustart bzw. jedes Deployment die Grenze auf (A6 mit neu angelegtem Container RED→GREEN) — falsch: ein Volume mehr.
- Aufgabe 11: Grenze über TIMEOUT(absolute) am Leitungskanal statt S() — soll das Übernehmen überstehen (A6) — falsch: keine.
- Aufgabe 11: Minuten zählen erst beim Auflegen; n gleichzeitige Gespräche können zusammen bis n-mal den Rest verbrauchen, ein Absturz verliert das laufende Gespräch — falsch: Kosten etwas über der Grenze.
- Aufgabe 11: 0900 und 118xx zählen wie Ausland (nur mit ausland=1); 115, 116xxx, 118xx ohne Vorwahl gewählt — falsch: Nummer gesperrt, bis freigegeben.
- Aufgabe 11: Gleichzeitig zählt auch eingehende Gespräche; Notrufe belegen nichts — falsch: abgehend früher besetzt.
- Aufgabe 11: Notruf versucht nach der Notrufleitung alle weiteren Leitungen, als tot gemeldete zuletzt (leitung-weg) — falsch: Notruf könnte über die Leitung eines anderen Standorts gehen und bei der falschen Leitstelle landen; besser als gar keiner.
- Aufgabe 11: Anrufer von draußen bekommen nach REFER keine Rechte nach draußen (A12) — falsch: keine.
- Aufgabe 11: los.sh übergeht „Request to hangup non-existent channel“ — AmtSperre legt beide auf, die zweite ist manchmal schon weg — falsch: keine.
- Aufgabe 11: Zustand „meldet sich an“ zusätzlich zum Plan; noch nicht versuchte Leitungen gelten beim Notruf nicht als tot — A9 fiel einmal nach Neustart auf Leitung 2 aus (Messung: zufällige Wartezeit bis 10 s) — Unit-Test RED→GREEN; A9 trifft das Zeitfenster nur manchmal.
- Aufgabe 12: max_random_initial_delay=1 statt 10 s — Leitung nach Start/Änderung sofort da, auch für Notruf — falsch: keine (Streuung nur bei vielen Leitungen nützlich).
- Aufgabe 12: nach dem Ändern einer Leitung „pjsip send register“ — falsches Kennwort fiel sonst bis 2 min nicht auf (im Browser gemessen) — falsch: kurze Ab-/Anmeldung bei jedem Speichern.
- Aufgabe 12: zusätzliche Hinweise: gar keine Leitung, Minuten verbraucht, „fest“ ohne Rufnummer, Zustand der Notrufleitung unbekannt, nicht erreichbar — falsch: ein Hinweis zu viel.
- Aufgabe 12: „send register“ nur bei geändertem Zugang, nicht bei Namen oder Grenzen — A8 verlor sonst einen Anruf in der kurzen Abmeldung (Unit-Test RED→GREEN).
- Aufgabe 13: keine Automatik für den Kontonamen, sondern Einstellung gerufen=fest (Wunsch Max) — falsch: man muss sie kennen, Hinweis steht daneben.
- Aufgabe 13: Dial-Option I bei Anrufen von draußen (WAHLOPTION) — erste Antwort nannte dem Provider sonst manchmal Name und Nummer des Anschlusses (P-Asserted-Identity, Wettlauf in Asterisk); A14 RED→GREEN auf einem Kern — falsch: keine, send_connected_line war ohnehin aus.
- Aufgabe 13: anlage-asterisk läuft im Test auf einem Kern (cpuset 0), sonst fällt der Wettlauf nicht auf — falsch: andere, nur mit mehreren Kernen sichtbare Wettläufe seltener.
- Abschluss: 49… ohne + eingehend immer erkannt (A15 RED→GREEN, 41/41) — auf Wunsch von Max — falsch nur, wenn eine Ortsnummer zufällig der eigenen Rufnummer ohne + gleicht
