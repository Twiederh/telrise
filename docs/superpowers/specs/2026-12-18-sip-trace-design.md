# SIP-Trace in telrise (Anlage ohne CME) – Entwurf

Stand 18.12.2026. Nur `ANLAGE=asterisk`. Mit `ANLAGE=cme` bleiben `kamailio.cfg` und telrise Zeichen für Zeichen gleich.

## Wozu

Der Administrator will einen Fehler („klingelt nicht“, „403“, „kein Ton“, „Leitung meldet sich nicht an“) in der Weboberfläche nachvollziehen, ohne SSH, tcpdump oder sngrep. Er startet einen SIP-Trace für **ein Gerät** (App, Tischtelefon, Cisco-Telefon) oder **eine Leitung** (Provider), sieht die mitgeschnittenen Gespräche und verfolgt eines davon Nachricht für Nachricht. OPTIONS-Pings stören dabei und werden standardmäßig ausgeblendet.

## Ziele

- Tab „SIP-Trace“ in der Anlage-Oberfläche (eigener Tab, nicht Karte; Nutzervorgabe „Tabs statt Scrollen“).
- Trace starten für ein Gerät oder eine Leitung, mit Dauer (Standard 10 min, 1–60 min), vorzeitig beenden.
- Liste der Gespräche des Trace (zusammengefasst nach Call-ID), Filter auf ein einzelnes Gespräch, Ablaufdiagramm (Pfeile zwischen Teilnehmern) mit voller Nachricht samt SDP beim Anklicken.
- OPTIONS standardmäßig ausgeblendet, per Schalter einblendbar.
- Ein Anruf soll über die Anlage hinweg verfolgbar sein: Gerät ↔ Kamailio ↔ Asterisk ↔ Kamailio ↔ Provider.
- Download als `.pcap` für Wireshark.
- Apps über TLS im Klartext (Kamailio hat entschlüsselt).

## Nicht-Ziele

- Betrieb mit CME.
- TLS-Leitungen (Asterisk baut sie direkt auf, an Kamailio vorbei). Die Oberfläche sagt das bei Auswahl einer TLS-Leitung („TLS-Leitungen laufen nicht über Kamailio und sind im Trace nicht zu sehen“). Ansatz C (Asterisk-Protokoll) erst bei Bedarf.
- RTP/Medien.
- Kamailio des Standort-Proxys (Geräte am Standort erscheinen trotzdem, sobald ihre Nachrichten durch den Tunnel an die Zentrale kommen).
- Dauerhafter Mitschnitt im Hintergrund, Homer o. Ä.

## Anti-Ziele

- Kein Mitschnitt, wenn kein Trace läuft (weder Kosten noch Daten). Nach einem Neustart von telrise oder Kamailio darf ein Mitschnitt nicht unbemerkt weiterlaufen.
- Kein Zugriff außer für den Administrator; Traces nie im Protokoll, nie per Mail.
- Der Trace darf Kamailio nicht ausbremsen oder Anrufe stören.

## Ansätze

- **A – Kamailio `siptrace` → HEP an telrise (gewählt).** Kamailio spiegelt bei laufendem Trace jede gesendete und empfangene Nachricht per HEPv3 an einen UDP-Empfänger in telrise; gefiltert wird in telrise. Sieht TLS im Klartext, beide Seiten, alle Nachrichten im Dialog. Lücke: TLS-Leitungen.
- B – tcpdump im Host-Netz: einfacher, aber Apps (TLS 5061) nur verschlüsselt. Verworfen.
- C – A plus `pjsip set logger` von Asterisk für TLS-Leitungen: schließt die Lücke, zweite Quelle mit eigenem Format. Zurückgestellt.

Max hat A gewählt (18.12.).

## Wie (entschieden)

### Kamailio (`kamailio.cfg.template`, nur `#!ifdef WITH_ASTERISK`)

- `loadmodule "siptrace.so"`, Mitschnitt über Core-Ereignisse (`trace_mode` 1: alle gesendeten und empfangenen Nachrichten auf Netzebene, nach TLS-Entschlüsselung), `hep_mode_on 1`, `hep_version 3`, `trace_on 0` (beim Start aus), `duplicate_uri` = Empfänger in telrise.
- Ein- und Ausschalten ohne Neustart über RPC `siptrace.status on|off` (vorhandener JSON-RPC auf `HOST_IP:5069`).
- Paket im Image prüfen (`siptrace` steht in `kamailio` bzw. `kamailio-extra-modules`). Der Builder prüft in der Testanlage, dass bei `trace_mode` 1 TLS-Nachrichten entschlüsselt ankommen und topos' Umschreibungen (Nachricht zu Asterisk) als gesendete Fassung erscheinen.
- `tests/daten/kamailio-vorher.cfg` (CME) bleibt unverändert.

### Empfänger und Speicher (telrise)

- Neues Modul `sip_trace.py` (ohne Flask): HEPv3-Parser, Filter, Gruppierung, pcap-Erzeugung, Speicher. `sip_trace_web.py`: Routen. Nur mit `ANLAGE=asterisk` registriert.
- UDP-Empfänger in einem Faden auf Port 9060 (`TRACE_PORT`) im Container web. Kamailio (Host-Netz) schickt direkt an die feste Adresse von web im Docker-Netz (`${NETZ}.11:9060`, Umgebung `TRACE_ZIEL` für Kamailio); **kein veröffentlichter Port**. Angenommen werden nur Pakete von `HOST_IP` und dem Gateway des Docker-Netzes; alles andere still verworfen. Läuft kein Trace, wird verworfen.
- Ein Trace zur Zeit (zweiter Start → 409).
- Start: telrise legt den Trace an, schaltet per RPC `on`. Ende (Knopf, Ablauf der Dauer, Größengrenze): `off`. Beim Start von telrise immer `off` senden, ein beim Neustart laufender Trace gilt als beendet („unterbrochen“). Scheitert `off`, versucht der Taktgeber es alle 30 s erneut, solange telrise keinen aktiven Trace hat. Kamailio startet immer mit `trace_on 0`.
- Neustart von Kamailio während eines Trace: Der Taktgeber fragt alle 10 s `siptrace.status check`. Meldet Kamailio „Disabled“, schaltet telrise wieder ein und vermerkt im Trace eine Lücke („Kamailio neu gestartet, 14:05:10–14:05:31 nichts mitgeschnitten“), die die Ansicht als Zeile zeigt. Ist Kamailio nicht erreichbar, läuft der Trace weiter und vermerkt die Lücke ebenso.
- Ablage: Volume `config`, Ordner `sip-trace/` (0700), je Trace `<id>.jsonl` (eine Nachricht je Zeile: Zeit µs, Richtung, Quelle/Ziel IP:Port, Transport, Rohtext) und `<id>.json` (Ziel, Start, Ende, Zustand, Zähler), Dateien 0600. Höchstens 10 Traces (ältester fällt weg), je Trace 20 MB (dann endet er mit Grund „Größe erreicht“), Dauer höchstens 60 min.

### Was zum Trace gehört

Kamailio spiegelt alles; telrise behält nur, was zum Ziel gehört:

- Nur SIP: Pakete, die nicht mit einer SIP-Anfrage- oder Statuszeile beginnen (z. B. Kamailios eigener JSON-RPC über HTTP auf 5069, auch die `ul.dump`-Abfragen von telrise), und alles mit Port 5069 verwirft der Empfänger sofort.
- **Gerät:** Nachricht trifft das Gerät, wenn Quelle oder Ziel eine Adresse **IP:Port** des Geräts ist (aus `ul.dump`: `received`/Contact-Adresse, beim Start und alle 30 s neu gelesen, plus jede IP:Port, von der eine Anfrage mit `Authorization username` = Anmeldename des Geräts kommt – so wird eine neue TCP/TLS-Verbindung, z. B. iOS nach einem Push, gleich gelernt), oder wenn sie `X-Telrise-Geraet: <gerät>` trägt (Kamailio → Asterisk). Nur IP reicht nicht: Testtelefone teilen eine IP, Apps hinter NAT ebenso.
- **Geräte am Standort-Proxy:** Alle kommen von der Tunneladresse des Proxys. Für sie zählt nicht die Adresse, sondern `X-Telrise-Quelle: st<id>/<ip:port>` (Proxy → Zentrale), die Path-/Contact-Angabe aus `ul.dump` und `Authorization username`; die Adresse des Proxys allein trifft nie.
- **Leitung:** Quelle oder Ziel ist die Adresse des Anbieters (Anmeldung aus htable `lr`, Leitungen ohne Anmeldung aus `leitungen`; Hostnamen auflösen), oder die Nachricht trägt `telrise-ln=<id>` in einer Route, `line=<kürzel der Leitung>` in R-URI/To oder `X-Telrise-Amt-Leitung: <id>`. Leitungen am Standort (Fritz!Box) sind wählbar und werden nur über `telrise-st=`/`telrise-ln=`, `X-Telrise-Leitung` und `line` erkannt, nie über die Adresse des Proxys.
- Trifft eine Nachricht, gehört **ihre ganze Call-ID** zum Trace (auch spätere Nachrichten und Antworten ohne Treffer).
- **Verbundene Gesprächsabschnitte (Asterisk ist B2BUA):** telrise hält alle gespiegelten Nachrichten der letzten 10 s im Speicher. Beginnt eine getroffene Call-ID mit INVITE, gehören auch INVITE-Call-IDs von/zu Asterisk dazu, die binnen ±5 s beginnen und eine Nummer teilen (From-/To-/R-URI-Benutzer, letzte 8 Ziffern wie `praesenz.normal`); sie werden aus dem Puffer nachgetragen und künftig behalten. In der Ansicht sind sie als „verbunden“ mit dem Ausgangsgespräch markiert. Das ist eine Heuristik; Fehlzuordnungen bei gleichzeitigen Anrufen derselben Nummer sind möglich und werden in Kauf genommen.
- OPTIONS werden gespeichert (zählen zur Größe), aber standardmäßig ausgeblendet. Hinweis: ein Gerät, das alle 30 s OPTIONS schickt, braucht ~1 KB je Ping – unkritisch für 20 MB.

### Ansicht (Tab „SIP-Trace“, `static/trace.js`)

```
[ Ziel: (Gerät ▾ | Leitung ▾) [LABcis ▾]  Dauer [10] min  (Starten) ]
Läuft seit 14:02:11, noch 7:48 min, 312 Nachrichten   (Beenden)

Frühere Traces: 18.12. 13:40 LABcis (beendet, 1,2 MB) [Öffnen] [pcap] [Löschen]

Gespräche   [x] OPTIONS ausblenden   Suche [______]
 14:02:15  REGISTER  21 → anlage.test           200
 14:03:02  INVITE    21 → +493027999            200  (+1 verbunden)
 14:03:02   └ INVITE Asterisk → Amt             200

Ablauf: INVITE 21 → +493027999
         Telefon 21      Kamailio      Asterisk       Amt
14:03:02.101 |--INVITE------->|             |            |
14:03:02.104 |<-100-----------|             |            |
14:03:02.110 |                |--INVITE---->|            |
...
[Klick auf Pfeil: ganze Nachricht, SDP]
```

- Spalten im Diagramm: je Teilnehmer eine, benannt (Gerätename, „Kamailio“, „Asterisk“, Leitungsname, sonst IP:Port). Alle Ports von `HOST_IP` (5060/5061/5062/5064/5067/5080, Tunnel) sind eine Spalte „Kamailio“; der Port steht am Pfeil.
- Während der Trace läuft, frischt die Seite alle 2 s auf.
- Suche filtert die Gesprächsliste nach Text in den Nachrichten (Nummer, Call-ID, Statuscode).

### Schnittstelle (nur Administrator, `/api/`)

- `GET /api/sip-trace` – Ziele (Geräte, Leitungen mit Hinweis TLS), aktiver Trace, frühere Traces.
- `POST /api/sip-trace` `{"art": "geraet"|"leitung", "id", "minuten"}` → 409 wenn einer läuft, 400 bei unbekanntem Ziel oder Dauer außerhalb 1–60, 502 wenn Kamailio nicht einschaltet (dann kein Trace angelegt).
- `POST /api/sip-trace/<id>/stopp`, `DELETE /api/sip-trace/<id>`.
- `GET /api/sip-trace/<id>/gespraeche?options=0|1` – Liste (Call-ID, Beginn, Methode, Von, An, letzter Status, Anzahl, verbunden mit).
- `GET /api/sip-trace/<id>/gespraech?callid=…` – Nachrichten des Gesprächs und der verbundenen Abschnitte.
- `GET /api/sip-trace/<id>.pcap` – alle Nachrichten (mit OPTIONS) als pcap, IP/UDP bzw. TCP mit den Adressen aus HEP (Nachrichten über TLS stehen im Klartext; damit Wireshark sie als SIP und nicht als TLS liest, schreibt die pcap den TLS-Port als 5060 bzw. den Gegenport als 5060 um, Transport TCP).

### Datenschutz

Traces enthalten Nummern, Namen, Digest-Antworten, `line`-Kürzel und Push-Token im Contact. Deshalb: nur Administrator, Dateien 0600, nie im Protokoll von telrise (nur „SIP-Trace <id> gestartet/beendet (<Ziel>, <n> Nachrichten)“), Löschen-Knopf, Höchstzahl 10. Die Oberfläche weist beim pcap-Download darauf hin.

## Tests

- `tests/run.sh`: HEPv3-Parser (Fixture-Pakete), Filter Gerät/Leitung, Call-ID-Übernahme, verbundene Abschnitte, OPTIONS-Ausblenden, Grenzen (Größe, Anzahl), pcap von Wireshark-lesbar (Kopf prüfen), Kamailio-Ausgabe mit CME unverändert, Absenderprüfung des Empfängers.
- Testanlage, neue Abläufe T1–T3: T1 Trace auf ein Test-Telefon, Anruf zum Amt: Gesprächsliste hat INVITE Telefon→Kamailio→Asterisk und den verbundenen Abschnitt Asterisk→Amt, OPTIONS ausgeblendet; T2 Trace auf die Leitung des Amts zeigt REGISTER und einen eingehenden Anruf, aber kein Gespräch eines anderen Geräts; T3 nach Ende bzw. Neustart von telrise ist `siptrace.status` aus; T4 Neustart von Kamailio während eines Trace: Trace läuft weiter, Lücke vermerkt, danach wieder Nachrichten; T5 zwei Test-Telefone an derselben IP: Trace auf eines zeigt das andere nicht.
- Ein Blick im Browser auf den Tab (Liste, Diagramm, pcap).

## Dem Builder überlassen

- Genaue Darstellung des Diagramms (SVG oder HTML-Tabelle), Farben.
- Ob der 10-s-Puffer als Deque oder Ringpuffer.
- Name des Taktgebers, Aufteilung der Dateien über `sip_trace.py`/`sip_trace_web.py` hinaus.
- Ein Eintrag in CLAUDE.md (Aufbau-Tabelle und Abschnitt unter „Betrieb ohne CME“) und ein Bericht am Ende.
