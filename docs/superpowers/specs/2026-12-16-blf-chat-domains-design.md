# Entwurf: Besetztanzeige, Chat und Domain-Regeln

Stand 16.12.2026. Gilt für beide Betriebsarten (`ANLAGE=cme` und `ANLAGE=asterisk`) und für die Apps iOS, Mac und Windows.

## Wozu

- **Vor allem intern:** Man sieht im Softphone, wer gerade telefoniert oder im Termin ist, und kann ihm eine kurze Nachricht schicken, statt anzurufen. Typischer Fall: Kollege spricht, man schreibt „Kunde X wartet auf Rückruf“.
- **Später auch nach draußen:** Chat mit Adressen `name@domain` soll möglich werden. Der Weg dahin darf nicht verbaut werden, wird aber erst in Schritt 4 gebaut.
- **Kontrolle für den Administrator:** Er legt fest, mit welchen Domains über Adressen gesprochen werden darf (Anrufe jetzt, Chat ab Schritt 4).

## Ziele

1. Domain-Regeln für den Verkehr über Adressen, in beiden Betriebsarten; dafür Adressen nach draußen auch ohne CME.
2. Besetztanzeige in den Apps mit Gesprächszustand, Kalender und „unsichtbar“.
3. Chat zwischen internen Anschlüssen.
4. (Später, nur vorbereitet) Chat nach draußen über XMPP (Prosody als Modul) und Kalender vom Gerät (EventKit, Mac).

## Nicht-Ziele

- Keine Chat-Nachrichten an Tischtelefone (8845 zeigt SIP MESSAGE nicht an, N610 nimmt sie nur an).
- Keine Gruppen-Chats, keine Dateien/Bilder in Schritt 3.
- Keine Anbindung an WhatsApp, Teams, Webex-Chat (geschlossene Protokolle). Matrix höchstens später als weiteres Modul.
- Kein klassisches SIP-BLF (SUBSCRIBE von der App bis Asterisk/CME). Die Tischtelefone bekommen durch dieses Vorhaben keine neuen BLF-Tasten.
- Kein OAuth mit Google/Microsoft für den Kalender in diesem Vorhaben.

## Anti-Ziele (wäre trotz Funktion ein Fehlschlag)

- Der Titel eines Termins wird anderen angezeigt oder landet in Protokollen.
- Eine Nachricht während eines Gesprächs stört den Ton (Klingelton, Unterbrechung, Wechsel der Audio-Sitzung).
- `ANLAGE=cme` ändert sich in `kamailio.cfg` ungewollt: Was ohne die neuen Einstellungen erzeugt wird, bleibt Zeile für Zeile gleich (`tests/test_kamailio_cfg.py`), Domain-Regeln mit Standard „alle Domains“ ändern nichts am Verhalten.
- Ein Unsichtbarer verschwindet aus der Liste und ist dadurch schwerer zu erreichen.
- Geheime Kalender-Links im Klartext in Protokollen, Sicherungs-Exporten für Fremde oder Antworten der API.

## Ansätze, die erwogen wurden

### Chat
1. **Nur SIP MESSAGE über Kamailio.** Wenig Arbeit, intern gut, nach draußen praktisch niemand erreichbar (nur SIP-Softphones; Webex/Teams nehmen keine SIP-Nachrichten). Verlauf über mehrere Geräte und Zwischenspeichern selbst zu bauen.
2. **XMPP im Server, Apps sprechen nur mit telrise (gewählt).** telrise hält Postfächer und Verlauf in der eigenen DB, liefert über `/client/v1/` und Long-Poll aus, weckt per Push. Für draußen kommt später Prosody als Modul dazu, telrise hängt sich als Komponente (XEP-0114) dran. Apps brauchen keine XMPP-Bibliothek. XMPP ist das einzige offene Chat-Netz, das zwischen fremden Servern heute wirklich funktioniert (Conversations, Monal, Gajim, Snikket, Cisco IM&P).
3. **Echtes XMPP in jeder App.** Vollwertige Jabber-Clients, aber eine XMPP-Bibliothek je Plattform, Mehrgeräte-Abgleich, XEP-0357-Push, Archiv: ein Vielfaches an App-Arbeit.

Gewählt: 2. Grund: Intern sofort ohne neuen Container, nach draußen der einzige Weg mit Gegenstellen, Apps bleiben einfach.

### Besetztanzeige
- a) App abonniert per SIP SUBSCRIBE über Kamailio bei Asterisk/CME: Termine und „unsichtbar“ kennen Asterisk/CME nicht, müssten in Kamailio hineingemischt werden.
- **b) telrise setzt den Status zusammen (gewählt)** aus Gesprächszustand, Kalender und „unsichtbar“; Apps holen ihn über `/client/v1/` und Long-Poll. Gleicher Kanal wie der Chat, Windows ohne Mehraufwand.

### Kalender
1. **ICS-Link oder CalDAV, eingetragen in telrise (gewählt für jetzt).** Geht für alle Benutzer, unabhängig von laufenden Apps, auch mit Windows. Geheimer Link liegt auf dem Server.
2. **EventKit in der App (später, nur Mac zuverlässig).** Nichts Geheimes auf dem Server; iPhone meldet im Hintergrund unregelmäßig, Windows gar nicht.

Gewählt: 1 jetzt, 2 als spätere Ergänzung. Das Datenmodell sieht beide Quellen vor.

## Bezug: alles je Anschluss

Chat, „unsichtbar“, Auswahl der Kollegen und Kalender gehören zur **Anschlussnummer**, nicht zur Person (Entscheidung Max, 16.12.; wie das Postfach). Nachrichten an 22 sehen alle Apps von 22. Auf der Benutzerseite pflegt man die Einstellungen für die eigenen Nummern (`numbers` in `telrise-users`); hat eine Nummer mehrere Benutzer, dürfen alle sie ändern. Wer privat schreiben will, braucht eine eigene Nummer. Die Kollegenliste zeigt Anschlüsse (Nummer + Name des Anschlusses), nicht Personen. Wo unten „Benutzer“ steht, ist der Anschluss gemeint, sofern es nicht um die Benutzerseite selbst geht.

## Reihenfolge

Jeder Schritt ist einzeln nutzbar und wird einzeln ausgerollt. Gebaut wird auf eigenen Zweigen ab `main`, nicht auf `installation-b4`.

1. Domain-Regeln, Adressen nach draußen ohne CME
2. Besetztanzeige mit Kalender und „unsichtbar“
3. Chat intern
4. Später: Prosody „Chat nach draußen“, EventKit auf dem Mac

---

## Schritt 1: Domain-Regeln und Adressen ohne CME

### Was der Administrator sieht
Karte „Adressen nach draußen“ (mit CME im Tab Softphone neben „Weitere SIP-Domains“, ohne CME im Tab Anlage):

```
Verkehr mit fremden Domains
( ) alle Domains erlauben            (Standard)
( ) nur diese Domains erlauben
( ) alle außer diesen Domains
Domains: [ webex.com, *.example.org                    ]
Prüfen: [ name@domain       ] → „erlaubt“ / „gesperrt durch *.example.org“
```

- Einträge: Domain (`example.com`) oder Muster `*.example.com` (alle Unterdomains, nicht die Domain selbst; für beides zwei Einträge). Kleinschreibung, IDN als Punycode gespeichert, IP-Adressen als Eintrag abgelehnt.
- Gilt für **beide Richtungen** (Anrufe von und an Adressen fremder Domains) und ab Schritt 4 für den Chat.
- Eigene Domains (`SIP_PUBLIC_DOMAIN`, weitere SIP-Domains, `SIP_GW_NAME`) sind immer erlaubt und nicht sperrbar.
- Gespeichert im DB-Dokument `domains` `{"modus": "alle"|"nur"|"ausser", "liste": [...]}`.

### Durchsetzung
- telrise schreibt die Regel in eine db_text-Tabelle für Kamailio (wie `sip-aliases`), Kamailio lädt sie wie die anderen Tabellen neu (≤ 20 s).
- Kamailio prüft in `TO_EXT_OUT`, `CME_TO_EXT` und `FROM_EXT` vor allem anderen. Gesperrt: 403 „Domain nicht erlaubt“, Protokollzeile ohne Benutzerteil der fremden Adresse (nur Domain), kein F2B-Eintrag (sonst sperrt fail2ban harmlose Gegenstellen).
- Geprüft wird an jedem Weg nach draußen und von draußen, auch bei Rückrufen auf alte `*9`-Kürzel zu inzwischen gesperrten Domains (`CME_TO_EXT`) und bei Anrufen von draußen ohne passenden Alias (Entscheidung beim Entwurf: lieber einmal zu viel prüfen).
- Bei Anrufen von draußen zählt die Domain im From; ein gefälschter From ist damit nicht abgewehrt, die Regel ist eine Richtlinie, keine Sicherheitsgrenze (im Hinweistext der Karte sagen).
- Mit Standard „alle Domains“ bleibt das Verhalten unverändert; der erzeugte `kamailio.cfg` für `ANLAGE=cme` darf sich nur um die Prüfroute ändern, die Fixture wird bewusst angepasst.

### Adressen nach draußen ohne CME
Heute antworten `TO_EXT_OUT`, `CME_TO_EXT` und `FROM_EXT` mit `WITH_ASTERISK` 403. Ohne CME entfällt der Grund für das `*9`-Kürzel (Asterisk kann URIs), deshalb:
- **Ausgehend (App wählt `name@fremd`):** wie mit CME direkt aus Kamailio per TLS nach draußen (`TO_EXT_OUT`), Absender aus `sip-aliases`, Berechtigung wie bisher (ohne Adresse im Tab Benutzer 403). Asterisk ist nicht beteiligt. Folge: keine Aufzeichnung, keine Minutengrenzen für diese Gespräche (im Bericht festhalten).
- **Eingehend (`name@unsere-domain` von draußen):** Kamailio bildet über `sip-aliases` auf die Nummer ab und schickt den Anruf an Asterisk wie einen Anruf von einem Gerät an diese Nummer, mit einer Kopfzeile, an der Asterisk ihn als „von draußen über Adresse“ erkennt (eigener Kontext, darf nur Anschlüsse/Gruppen/Menüs/Räume erreichen, nie `raus`/`notruf`/`*98`/`*43`; gleiche Grenze wie bei Anrufern über Leitungen).
- **Rückruf vom Tischtelefon an eine Adresse:** Telefone ohne CME können über Kamailio eine Adresse wählen, wenn das Gerät das kann (N610: offen, prüfen). Das `*9`-Kürzel wird ohne CME nicht gebaut.
- Voraussetzung wie mit CME: `SIP_PUBLIC_DOMAIN`, Zertifikat (`WITH_EXT`). In der Installation kommt das aus B2 (Zertifikat-Haken setzt `SIP_GW_NAME`/`SIP_PUBLIC_DOMAIN`).
- Neue Abläufe in `tests/anlage/` gegen eine simulierte Gegenstelle per TLS (Name z. B. D1–D6: raus erlaubt, raus gesperrt „nur“, raus gesperrt „außer“, rein erlaubt, rein gesperrt, rein darf nicht nach draußen weiter).

---

## Schritt 2: Besetztanzeige

### Was der Benutzer sieht (Apps)
Neue Liste „Kollegen“ (iOS eigener Tab, Mac im Menü-Fenster, Windows im Hauptfenster):

```
● Anna Berg        21   frei
● Bernd Kohl       22   spricht           [Nachricht] [Anrufen]
● Clara Diehl      23   im Termin bis 14:30   [Nachricht] [Anrufen]
● Dieter Ernst     24   klingelt          [Heranholen]
○ Eva Fink         25   Status unbekannt
```

- Zustände und Farben: frei (grün), klingelt (gelb), spricht (rot), gehalten (orange), im Termin (violett), unbekannt (grau). Vorrang: spricht/gehalten/klingelt vor Termin vor frei.
- Standard: alle internen Anschlüsse der ganzen Anlage (über Standorte hinweg), die nicht verborgen sind (Entscheidung beim Entwurf; Einschränkung je Standort später möglich); jeder kann einzelne ausblenden und Reihenfolge ändern. Die Auswahl gilt je Benutzer und wird in telrise gespeichert (gleich auf allen Geräten).
- „Heranholen“ bei klingelt: ohne CME über die Heranhol-Funktion von Asterisk (Kennziffer im Wählplan, z. B. `**<Nummer>`; existiert sie nicht, wird sie in diesem Schritt angelegt, nur für interne Anschlüsse, nur in `[von-geraet]`). Mit CME über deren Directed Pickup, falls auf der CME konfiguriert; sonst Knopf weglassen. Vor dem Bau auf der CME per `show` prüfen, Konfigurationsänderungen nur nach Freigabe.
- „Nachricht“ erscheint erst ab Schritt 3.
- Statusanzeige nur bei geöffneter App; kein Push für Zustandswechsel.

### Eigener Status
In App und Benutzerseite: Schalter **„Unsichtbar“**. Dann sehen andere „Status unbekannt“ (grau), der Eintrag bleibt in ihrer Liste, Anrufen und Nachricht gehen weiter. Der Administrator kann im Tab Benutzer/Anschlüsse einen Anschluss fest auf unsichtbar setzen (der Benutzer kann es dann nicht ausschalten).

### Kalender
Auf der Benutzerseite (und in der App unter Einstellungen) Abschnitt „Kalender für die Besetztanzeige“:
- Quelle: ICS-Link (https) oder CalDAV (URL, Benutzer, Kennwort). Mehrere Quellen je Benutzer erlaubt.
- Schlagworte: Liste, Groß-/Kleinschreibung egal, Treffer = Wort kommt im Titel vor (Teilwort genügt, „Kunde“ trifft „Kundentermin“). Leer = jeder Termin zählt.
- Zählt nicht: ganztägige Termine, Termine mit `TRANSP:TRANSPARENT` bzw. als „frei“, abgesagte (`STATUS:CANCELLED`), abgelehnte Einladungen (eigener `PARTSTAT=DECLINED`, falls ermittelbar).
- Wiederholungen (`RRULE`, `EXDATE`, geänderte Einzeltermine) korrekt auflösen; Zeitzonen der Einträge beachten.
- Abruf alle 5 min je Quelle, mit Zufallsversatz; Fehler (401, 404, kein Kalender) zeigt die Benutzerseite an, der Status fällt dann auf „nicht im Termin“ zurück.
- Anderen gezeigt: nur „im Termin bis HH:MM“ (Ende des aktuell laufenden zählenden Termins). Nie Titel, Ort, Teilnehmer.
- Speicherung: Link/Kennwort im DB-Dokument verschlüsselt (`geheim.py` falls passend), API liefert sie nie zurück (nur „gesetzt“). Titel werden nicht gespeichert, nur „Termin bis“.
- Datenmodell vorbereitet für eine zweite Quelle „Gerät“ (Schritt 4: Mac meldet über die Client-API „im Termin bis …“ selbst; gleiche Vorrangregeln, Schlagworte prüft dann die App).
- Microsoft 365: Hinweis auf der Benutzerseite, dass der veröffentlichte Kalender „alle Details“ freigeben muss, sonst greifen Schlagworte nicht (ohne Titel zählt dann jeder Termin, wenn Schlagworte leer, sonst keiner).

### Woher der Gesprächszustand kommt
- **Ohne CME:** telrise hört über AMI mit (wie `halten.py`), z. B. `DeviceStateChange`/`ExtensionStatus` mit Hints je Anschluss in `[von-geraet]`. Welche Ereignisse genau: Sache des Bauenden; Anforderung: klingelt/spricht/gehalten/frei je Anschlussnummer, auch bei mehreren Geräten einer Nummer (irgendeins spricht → spricht).
- **Mit CME:** telrise abonniert `dialog` je beobachtetem DN bei der CME, wie `sharedline.py` für die Shared Lines. Vorher auf der CME prüfen, ob dafür `presence`/`allow watch` nötig ist (nur `show`-Befehle; Konfigurationsänderungen nur nach Freigabe, dann als Teil von „Einrichten“ in der Statusseite anbieten). Was die CME nicht liefern kann, bleibt „unbekannt“, nicht „frei“.
- Gespräche der Apps direkt nach draußen (Adresse, `ext=3`), die an Asterisk/CME vorbeilaufen: Kamailio meldet Beginn/Ende an telrise (NOTIFY wie `x-telrise-app`), damit sie als „spricht“ zählen.

### Schnittstelle zu den Apps
- `GET /client/v1/praesenz` → Liste `{nummer, name, zustand, bis?}` der für diesen Benutzer sichtbaren Kollegen plus eigene Auswahl/Reihenfolge.
- `PUT /client/v1/praesenz/auswahl`, `PUT /client/v1/praesenz/unsichtbar`.
- Änderungen über den Long-Poll `/client/v1/events` (`type: "praesenz"`). Achtung: der heutige Ereignispuffer hält nur 100 Einträge für alle Nebenstellen zusammen; Präsenzwechsel würden ihn fluten. Präsenz deshalb als eigener Zähler/Stand, nicht als Einzelereignis je Wechsel je Empfänger (Lösung beim Bauenden, Anforderung: kein Verlust von `held`/`lobby`/Chat-Ereignissen).
- Kein Push für Präsenz.

---

## Schritt 3: Chat intern

### Was der Benutzer sieht
- Tab „Nachrichten“: Liste der Unterhaltungen (Name, letzte Nachricht, Zeit, ungelesen-Zähler); eine Unterhaltung je Gegenüber.
- Neue Nachricht aus der Kollegenliste, aus der Anrufliste und aus dem Telefonbuch (interne Nummern).
- Kurze Texte (Obergrenze 2000 Zeichen), Emoji ja, keine Dateien. Status je Nachricht: gesendet, zugestellt (ein Gerät hat sie abgeholt), gelesen.
- Eingang, wenn App im Vordergrund und **kein Gespräch**: Hinweiston kurz, Banner. **Während eines Gesprächs:** kein Ton, keine Vibration, nur Banner in der Gesprächsansicht (iOS: Mitteilung mit `interruption-level` passiv bzw. ohne Ton; Mac: Toast wie „Gehalten“, ohne „Tink“; Windows: Infobereich-Meldung ohne Ton).
- App im Hintergrund/geschlossen: iOS Alert-Push (Absender, Text gekürzt auf ~100 Zeichen), Mac/Windows über Long-Poll; Kategorie mit Aktion „Antworten“ (Texteingabe in der Mitteilung) wäre schön, nicht Pflicht.
- Gelesen auf einem Gerät = gelesen auf allen Geräten des Benutzers.

### Server
- DB-Tabelle `chat` (eigene DB-Version): id, von, an, Text, Zeit, zugestellt, gelesen. Teilnehmer werden als Art + Kennung gespeichert: intern die Anschlussnummer (`nr`), draußen die Adresse `name@domain` (`adr`, erst ab Schritt 4). Die angezeigte Adresse eines internen Anschlusses wird beim Ausliefern gebildet, nicht gespeichert; so braucht eine geänderte E-Mail im Tab Benutzer keine Migration, und Schritt 4 ändert weder Tabelle noch Apps (Entscheidung beim Entwurf nach der Prüfung, statt „immer Adresse speichern“).
- Empfänger: nur Anschlüsse mit mindestens einem App-Gerät. Anschlüsse ohne App (nur Tischtelefon, Fax) erscheinen nicht als Chat-Ziel, die API lehnt sie mit 400 „Dieser Anschluss hat keine App“ ab (Entscheidung beim Entwurf).
- Push: Schritt 3 wird erst nach dem Merge von B4 gebaut und nutzt den Push-Weg, der dann in `main` gilt.
- Aufbewahrung: Standard 90 Tage, im Tab einstellbar; ältere werden gelöscht.
- Schnittstelle: `GET /client/v1/chat?seit=…`, `POST /client/v1/chat` (an, text), `POST /client/v1/chat/gelesen`. Neue Nachrichten zusätzlich als Ereignis im Long-Poll (`type: "chat"`), iOS per Alert-Push (über den Push-Weg, der in der jeweiligen Betriebsart gilt, inkl. B4 zentraler Push).
- Berechtigung: nur eigene Unterhaltungen; Empfänger muss interner Anschluss sein (Schritt 3), sonst 400 „Nur interne Empfänger“. Ratenbegrenzung je Gerät (z. B. 30/min).
- Inhalt nie in Protokolle (nur von/an/Länge).
- Modul „Chat“ in `modul.py` (ohne Container, Standard an); aus = Tab und API weg, Daten bleiben.

---

## Schritt 4 (später, nur vorbereitet)

- **Prosody** als Container-Modul „Chat nach draußen“ (Agent schaltet es wie `sprache`), Port 5269 nach außen, SRV `_xmpp-server._tcp.<domain>`, Zertifikat auf die Domain. telrise als externe Komponente für die eigenen Domains; Domain-Regeln aus Schritt 1 setzt Prosody für Server-zu-Server-Verbindungen durch. Die Statusseite prüft DNS und Port wie heute die SRV-Einträge für SIP.
- **EventKit** auf dem Mac: zweite Kalenderquelle „Gerät“.
- Präsenz nach draußen (XMPP presence) nur, wenn gewünscht; Standard aus.

---

## Was dem Bauenden überlassen bleibt

- Genaue AMI-Ereignisse bzw. Hints und die Abbildung auf die Zustände; Dialog-Abos bei der CME im Detail.
- ICS/CalDAV-Bibliothek (muss ins telrise-Image, ohne Netz testbar) und Abrufsteuerung.
- Wie Präsenz im Long-Poll übertragen wird (Anforderung siehe oben).
- Layout der Listen in den drei Apps im Rahmen der Skizzen.
- Name und Form der db_text-Tabelle für die Domain-Regeln; Kennziffer fürs Heranholen ohne CME, falls noch keine da ist.
- Aufteilung in Pläne: je Schritt ein eigener Plan.

## Tests

- Python: `tests/run.sh` (Domain-Regeln: Muster, Prüfen-Feld, Tabelle; Kalender: Wiederholungen, Zeitzonen, Schlagworte, ganztägig/frei/abgesagt mit festen ICS-Dateien; Präsenz-Verrechnung; Chat-API, Rechte, Aufbewahrung).
- `tests/test_kamailio_cfg.py`: `ANLAGE=cme` ohne Domain-Regeln unverändert bis auf die Prüfroute.
- Testanlage `tests/anlage/los.sh`: neue Abläufe D (Domains/Adressen ohne CME), P (Präsenz über AMI: klingelt, spricht, gehalten, frei, mehrere Geräte einer Nummer, unsichtbar), C (Chat über die API zwischen zwei Test-Apps).
- Apps: Anruftest der C-Schicht bleibt grün; Chat und Präsenz auf iPhone, Mac und Windows von Hand, mit Build-Nummer.
- Mit CME: Präsenz und Domain-Regeln gegen die echte CME, Gespräch auf 8845 → App zeigt „spricht“.
