# Entwurf: Anbieter enden in telrise, Trunk zur CME

Stand 18.12.2026. Status: freigegeben am 18.12.2026.

Mit **[Festlegung]** markierte Punkte sind Vorschläge aus diesem Entwurf, keine Vorgaben von Max.

## 1. Ziel und Zweck

Heute endet sipgate direkt an der CME (Dial-Peer 1 abgehend, Dial-Peer 2 mit `voice class uri sipgate` eingehend). Künftig sollen die SIP-Anbieter im Stack von telrise enden. Die CME bekommt nur noch **einen** SIP-Trunk zu telrise.

- Eingehend: Kamailio nimmt den Anruf des Anbieters an und reicht ihn mit der gerufenen Nummer und dem Anrufer im E.164-Format (`+49…`) an die CME weiter. Die CME verarbeitet ihn wie bisher (Übersetzungen, Hunt-Gruppen, Telefone).
- Abgehend: Die CME schickt jeden Anruf nach draußen über den Trunk an Kamailio. **telrise entscheidet an der abgehenden Rufnummer (Absender), über welchen Anbieter der Anruf hinausgeht.**

Zweck (Max, 18.12.): Für den Anfang eine reine SIP-Terminierung. Mehrere Anbieter sollen möglich sein, ohne die CME umzubauen; die Wahl des Anbieters liegt in telrise.

## 2. Ziele, Nicht-Ziele, Anti-Ziele

**Ziele**
- Mehrere Anbieter (Leitungen) gleichzeitig, mit und ohne Anmeldung (Registrierung).
- Anbieterwahl abgehend nach Absendernummer; eine Standardleitung, wenn keine Zuordnung passt.
- Codecs werden ausgehandelt, nicht umgerechnet: Die Codec-Liste jeder Seite geht unverändert durch (G.722, G.711, Opus, was beide Seiten können). Die CME wählt wie heute aus dem Angebot.
- Umstieg je Anbieter: sipgate bleibt an der CME, bis Max umschaltet.

**Nicht-Ziele (für den Anfang)**
- Keine Aufzeichnung, Minutengrenzen, Ausland-Sperre, Notruf-Regeln, Fax-Logik in telrise. Das bleibt bei der CME.
- Kein Asterisk im Weg, keine Codec-Umrechnung.
- Kein TLS zum Anbieter **[Festlegung]** (nur UDP und TCP; TLS wie im Betrieb ohne CME später).
- Kein Einsatz im Betrieb ohne CME (`ANLAGE=asterisk`); dort gibt es die Leitungen schon über Asterisk.

**Anti-Ziele (wäre ein Fehlschlag, auch wenn es technisch läuft)**
- `kamailio.cfg` ändert sich im CME-Betrieb, solange keine Leitung eingerichtet ist (Zeichen für Zeichen gleich, wie bei allen Erweiterungen bisher).
- Ein Anruf geht über einen anderen Anbieter hinaus als zur Absendernummer gehört, oder ein Fremder im Internet kann über den Trunk telefonieren.
- Kennwörter der Anbieter erscheinen im Protokoll, in Antworten der API oder in einer Befehlszeile.
- Die CME wird ohne Max' Freigabe umkonfiguriert.

## 3. Rahmen

- Kamailio läuft im Host-Netz auf cme-server (`HOST_IP` 192.168.10.110), rtpengine ebenso. cme-server steht hinter einem Router mit NAT.
- rtpengine hat die Schnittstellen `int` (LAN) und, mit `SIP_PUBLIC_IP`/`SIP_GW_NAME`, `ext` (öffentliche IP im SDP). Die RTP-Ports 40000–40199 sind am Router weitergeleitet.
- Die CME hat keinen Transcoder und schreibt beim Halten `m=video 0 RTP/AVP 255` (route `FIX_PT` gibt es schon).
- Belegte Ports im CME-Stack: 5062 Apps, 5064 Seite zur CME, 5066/5067 von außen, 5068 Jitsi, 5069 RPC, 5070 Recorder, 5072 Local Push, 5074 telrise. 5080 (`LEITUNG_PORT`) ist nur im Betrieb ohne CME belegt.
- Heutiger Dial-Peer 1 trägt `media-class 8999` (Aufzeichnung per SIPREC), `asserted-id ppi`, `voice-class codec 2`, `translation-profile outgoing stripzero`. Die Aufzeichnung muss am neuen Dial-Peer genauso hängen.

## 4. Wege (Approaches)

| Weg | Dafür | Dagegen |
|---|---|---|
| **Kamailio als Grenzstelle (gewählt, Max 18.12.)** | Codec-Listen gehen von Ende zu Ende durch, nur ein Vermittler, passt zu „reine Terminierung“, CME-Betrieb ohne Leitung unverändert | Eigenheiten der Anbieter (Nummernformate, „nur Kontoname“) müssen in Kamailio nachgebaut werden |
| Asterisk als Vermittler | Leitungs-Code aus dem Betrieb ohne CME vorhanden und an der Giganetz geprüft; später Aufzeichnung/Grenzen leicht | Zwei Aushandlungen, Codec-Listen pflegen, Opus braucht Modul; Leitungs-Code bisher nur `ANLAGE=asterisk` |

Verworfen: Leitungen weiter an der CME (das ist der heutige Stand, den Max ablösen will).

## 5. Aufbau

```
Anbieter  <-- UDP/TCP HOST_IP:5080 (öffentlich weitergeleitet) -->  Kamailio  <-- UDP HOST_IP:5065 -->  CME
                     RTP über rtpengine "ext"                                  RTP über rtpengine "int"
```

- `LEITUNG_PORT` 5080 (UDP und TCP) zu den Anbietern, wie im Betrieb ohne CME. Am Router: UDP/TCP 5080 auf cme-server **[Festlegung]**.
- Neuer `TRUNK_PORT` 5065 (UDP, nur LAN) zwischen Kamailio und CME **[Festlegung]**.
- Neues Define `WITH_TRUNK`: setzt `entrypoint.sh`, wenn `ANLAGE=cme` und die Datei der Leitungen von telrise mindestens eine aktive Leitung enthält. Ohne `WITH_TRUNK` bleibt `kamailio.cfg` gleich (Test mit `tests/daten/kamailio-vorher.cfg`). **[Festlegung]** Folge: Die erste Leitung braucht einen Neustart von Kamailio (telrise zeigt das an); weitere Änderungen wirken per Neuladen.

### 5.1 Daten in telrise

Neuer Tab „Leitungen“ im CME-Betrieb (eigener Tab, nicht Karte; Nutzervorgabe 17.12.). Je Leitung:

- Name, aktiv ja/nein
- Server (Name oder IP), Port, Transport UDP/TCP
- Anmeldung ja/nein; Benutzer, Anmeldename (Standard = Benutzer), Kennwort, Realm (optional)
- Rufnummern der Leitung: Liste von E.164-Nummern und Blöcken (`+493027999-0` bis `-99` bzw. Präfix) – zugleich die erlaubten Absender abgehend
- Nummernformat zum Anbieter: `+49…`, `49…`, `0049…`, national `03027…` (für gerufene Nummer und Absender)
- Gerufene Nummer eingehend: aus R-URI, aus To, oder „nur Kontoname“ (feste Nummer, wie Giganetz)
- Absender-Kopfzeile abgehend: From, P-Asserted-Identity oder P-Preferred-Identity **[Festlegung: alle drei setzen, wie Asterisk es tut; je Leitung abschaltbar]**

Global: Standardleitung (abgehend, wenn der Absender keiner Leitung gehört), Schalter „Ohne passende Absendernummer ablehnen“ statt Standardleitung **[Festlegung]**.

Absender ohne eigene Leitung (Weiterleitung der CME nach draußen, Durchwahl ohne Zuordnung) **[Festlegung, Max hat nicht widersprochen]**: Hinaus geht die Hauptnummer (erste Nummer) der Standardleitung in PAI/PPI und From; bei einer Weiterleitung bleibt der ursprüngliche Anrufer im Anzeigenamen des From. Kein Durchreichen fremder Nummern (bräuchte „CLIP no screening“ beim Anbieter; später je Leitung als Schalter denkbar).

Speicherung im DB-Dokument `trunk` (`db.py`), Kennwörter verschlüsselt mit `geheim.Geheim` wie die Kalender. Prüfungen und E.164-Regeln aus `e164.py`/`waehlplan.e164()` wiederverwenden, nicht duplizieren.

telrise schreibt für Kamailio in `<PHONEAPP_DATA_DIR>` (Volume `softphone-data`):
- `trunk-uacreg` – db_text-Tabelle `uacreg` für `uac_reg` (Kennwort im Klartext, Datei 0600, Ordner 0700; Kamailio braucht es im Klartext). Neuladen per RPC `uac.reg_reload`.
- `trunk` – Zeilen für htables: Leitung → Server, Port, Transport, Format, Absender-Art; Nummer/Block → Leitung; Adressen der Anbieter (aufgelöste IPs, wie `lip`) → Leitung; Standardleitung. Neuladen wie `sip-aliases` alle 20 s.
- Atomar schreiben, nie ins Protokoll.

### 5.2 Kamailio

- `uac_reg` meldet Leitungen mit Anmeldung beim Anbieter an (Contact `sip:<benutzer>@<öffentliche Adresse>:5080`, Kennung `l_uuid` = Leitungs-ID). Zustand per RPC `uac.reg_dump` für telrise (Anzeige „angemeldet / Fehler“).
- **Eingehend** (`route[TRUNK_VON_ANBIETER]`, nur auf `HOST_IP:5080`): Anbieter erkannt an der Quelladresse (htable der aufgelösten Adressen) oder bei angemeldeten Leitungen am R-URI-Benutzer = Kontaktbenutzer von `uac_reg` (`uac_reg_lookup`). Unbekannt → 403 und `F2B`, nie gegen bekannte Anbieteradressen. Gerufene Nummer und Anrufer nach E.164 (`+49…`), R-URI `sip:+49…@CME_IP`, From-Benutzer = Anrufer E.164 (Anzeigename bleibt), `X-Telrise-Leitung` nicht nach draußen. Kopfzeilen `X-Telrise-*` von draußen entfernen. Nur Nummern der Leitung als Ziel, sonst 404. Weiter an `CME_IP:CME_PORT` über Socket `udp:HOST_IP:5065`, `record_route`, rtpengine `direction=ext direction=int`, ohne `codec-strip`/`transcode`.
- **Abgehend** (`route[TRUNK_VON_CME]`, nur von `CME_IP` auf `:5065`): Absender aus PPI, sonst PAI, sonst From-Benutzer **[Festlegung]**, nach E.164 gebracht, in der Nummern-Tabelle gesucht → Leitung; sonst Standardleitung bzw. 403. R-URI auf Server und Format der Leitung, Absender in die gewählten Kopfzeilen, `force_send_socket` passend zum Transport. Antwortet der Anbieter 401/407: `failure_route` mit `uac_auth()` aus den Zugangsdaten der Leitung (AVPs aus htable bzw. `uac_reg`-Datensatz), einmal je Transaktion.
- Gespräche im Dialog über `loose_route`/topos wie bei den bestehenden Wegen; Socket nach Transport des nächsten Hops (wie `LEITUNG_SOCKET`).
- Notruf 110/112: Kamailio wählt die Leitung nach Absender wie jeden anderen Anruf; Regeln dafür bleiben in der CME. Der Schalter „Ohne passende Absendernummer ablehnen“ gilt nie für 110/112 (dann Standardleitung).
- Nummern umwandeln (in Kamailio, einfache Regeln, keine dritte Kopie von `e164()`) **[Festlegung]**: Landesvorwahl `49` für die Installation, Ortsvorwahl je Leitung (Pflicht). Eingehend und für den Absender: `+…` bleibt, `00…` → `+…`, `0…` → `+49…`, sonst → `+49<Ortsvorwahl>…`. Abgehend zum Anbieter nach dem Format der Leitung. telrise schreibt die Werte je Leitung in die htable; Unit-Tests gegen `waehlplan.e164()` mit denselben Beispielen.
- Kein Ausweichen auf eine andere Leitung bei Fehlern **[Festlegung]**: Die CME bekommt die Antwort des Anbieters (408/5xx) und kann selbst einen anderen Dial-Peer probieren.
- Protokoll: „Leitung <name>: Anruf von +49… an +49…“ bzw. „… hinaus über <name>“, nie Kennwörter.

### 5.3 rtpengine

Medien zwischen `ext` (Anbieter) und `int` (CME). Voraussetzung: eine öffentliche Adresse, ermittelt wie heute in `rtpengine/entrypoint.sh` (`SIP_PUBLIC_IP`, sonst A-Eintrag von `SIP_GW_NAME`) **[Festlegung]**. Kamailio bekommt dieselbe Adresse als `advertise` auf 5080 und im Contact von `uac_reg`. Ändert sie sich (dynamische IP), startet der Entrypoint Kamailio neu wie rtpengine. Gibt es keine, lehnt telrise das Aktivieren einer Leitung ab („Öffentliche IP fehlt“). T.38 (`m=image udptl`) reicht rtpengine durch; ob das mit der CME geht, ist offen (Abschnitt 7).

### 5.4 CME

Neue Zeile(n) im Tab Einrichtung mit Vorschau, ausgeführt nur auf Knopfdruck (wie Trusted-Liste und Dial-Peers zu Kamailio):
- Trusted-Liste: `HOST_IP` (gibt es schon).
- `voice class uri TELRISE-TRUNK sip` / `host ipv4:HOST_IP` und eingehender Dial-Peer `incoming uri via TELRISE-TRUNK` (mit den Eigenschaften von Dial-Peer 2: `translation-profile incoming addplus` entfällt, Nummern kommen schon mit +).
- Abgehender Dial-Peer zu `ipv4:HOST_IP:5065` UDP mit den Eigenschaften von Dial-Peer 1 (corlist, `media-class 8999`, `asserted-id ppi`, Codec-Klasse mit G.722 vorn, options-ping), Ziel-Nummern wie heute, **ohne `stripzero`**: Kamailio bekommt die Nummer so, wie die CME sie hat, und normalisiert selbst **[Festlegung; Builder prüft, was die CME heute an Dial-Peer 1 schickt]**.
- Umstieg: Die Zeile schlägt erst vor, den neuen Dial-Peer mit schlechterer `preference` neben Dial-Peer 1 zu legen; Umschalten = Preferences tauschen. sipgate wird erst in telrise eingerichtet und die alte Zuordnung `voice class uri sipgate` erst nach erfolgreichem Test entfernt. Jede Änderung an der CME nur nach Max' Freigabe; `create profile` nie.

## 6. Sicherheit

- Auf `:5065` nur `CME_IP`, sonst verwerfen. Auf `:5080` nur bekannte Anbieter (Adresse oder angemeldete Leitung), sonst 403 + F2B.
- `X-Telrise-*`, PAI/PPI/RPID von draußen werden ersetzt, nicht weitergereicht.
- Ein Anruf geht nur hinaus, wenn er von der CME kommt; Kamailio wählt nie selbst nach draußen.
- Die Absendernummer bestimmt die Leitung, kann aber nur von der CME kommen; die CME ist vertrauenswürdig.

## 7. Offen / dem Builder überlassen

- Genaue Kopfzeilen, die die CME an Dial-Peer 1 heute schickt (PPI, From-Format): vor dem Bauen per `debug ccsip messages` oder Mitschnitt auf cme-server nachsehen, ohne die CME zu ändern.
- T.38 und Faxe über die neue Strecke: nur testen, nicht zusichern.
- Re-INVITEs der CME beim Halten (sendonly, `m=video 0 … 255`): `FIX_PT` auch auf dieser Strecke anwenden.
- Testaufbau: Im CME-Betrieb gibt es keine Testanlage. Vorschlag: Kamailio-Konfiguration mit `WITH_TRUNK` in `kamailio -c` und Unit-Tests der erzeugten Dateien (`tests/run.sh`), dazu eine kleine Testanlage mit dem simulierten Amt (`tests/anlage/amt/`) als Anbieter und einem Asterisk als Ersatz-CME. Name und Umfang legt der Builder fest.
- Ob `uac_reg` mit db_text und Neuladen ohne Neustart zuverlässig läuft; sonst Datei + Neustart von Kamailio nur bei Änderungen an Anmeldungen.

## 8. Fertig, wenn

- Im CME-Betrieb ohne Leitung ist `kamailio.cfg` Zeichen für Zeichen gleich, `tests/run.sh` grün.
- In der Testumgebung: ein- und abgehender Anruf über zwei Leitungen, Wahl nach Absender, Standardleitung, unbekannter Anbieter 403, Anruf auf `:5065` von fremder Adresse verworfen, G.722 Ende zu Ende ohne Umrechnung, Kennwort nicht im Protokoll.
- Echter Test (nach Freigabe, ruhige Zeit) mit den Testkonten **Deutsche Giganetz und easybell** (Max 18.12.); sipgate bleibt dabei unverändert an der CME. Beide Leitungen über telrise an die CME, ein- und ausgehend, Wahl nach Absender zwischen den beiden, Halten und Übernehmen am 8845, Aufzeichnung läuft weiter. Giganetz meldet eingehend nur den Kontonamen (`gerufen=fest`) und den Anrufer als `0049…`, das muss die Leitung abbilden. Vorher prüfen, dass kein anderer Stack (z. B. eine laufende Anlage ohne CME) dieselben Konten angemeldet hat.
