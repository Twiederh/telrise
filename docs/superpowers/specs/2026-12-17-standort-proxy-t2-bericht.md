# Bericht: Standort-Proxy, Teil T2 (Kopplung, Statusseite, Mail, Härtungen)

Entwurf: `2026-12-16-standort-proxy-design.md` (Abschnitte 6.1–6.4, 7, Tabelle 8 Zeile T2), Plan:
`docs/superpowers/plans/2026-12-17-standort-proxy-t2.md`, Bericht T1: `2026-12-16-standort-proxy-t1-bericht.md`.
Branch `standort-t2` (Worktree `~/Projekte/telrise-standort`, von 0b846c2), Stand 17.12.2026. Nur `ANLAGE=asterisk`;
mit `ANLAGE=cme` ist die erzeugte `kamailio.cfg` Zeichen für Zeichen gleich (`tests/test_kamailio_cfg.py`, Fixture
unverändert), ebenso `/client/v1/info`.

## Was gebaut ist

**Kopplung (telrise, `standort_proxy.py`, DB-Version 8)**
- Spalten `standort.kopplung_hash`, `standort.kopplung_bis`. Kopplungscode `secrets.token_urlsafe(16)` (128 Bit,
  22 Zeichen, nie mit `-` vorn, sonst hielte ihn `install.sh` für eine Option), nur sha256 in der DB, einmalig,
  1800 s gültig; ein neuer Code ersetzt den offenen.
- `POST /api/anlage/standort/<id>/kopplung` (Code und Befehl, `Cache-Control: no-store`), `DELETE …` (verwerfen).
  Ohne `SIP_GW_NAME` oder ohne `AGENT_URL`: 409 mit Text. Ist `STANDORTE` aus: 409 `bestaetigen`, bestätigt startet
  telrise den Agent-Auftrag `umgebung` mit genau `{"STANDORTE": "1"}` (erzeugt kamailio, rtpengine, wg neu) und gibt
  `auftrag` zurück.
- Befehl: `curl -fsSL https://raw.githubusercontent.com/Twiederh/telrise/<IMAGE_TAG>/installation/install.sh |
  sudo bash -s -- --standort <Code> --zentrale https://<SIP_GW_NAME>` (`main` bei leerem Tag).
- `POST /client/v1/standort/koppeln` (`{"code", "wg_pub"}`): erst Code prüfen (`hmac.compare_digest` über alle
  Standorte; unbekannt/abgelaufen → 403), dann Schlüssel (400) und `zentrale.pub` (fehlt → 503, Tunnel der Zentrale
  startet noch); bis dahin bleibt der Code gültig. Danach in `BEGIN IMMEDIATE` Code erneut suchen und löschen:
  gleichzeitiger zweiter Aufruf bekommt 403. Antwort wie `einrichten()` plus `endpunkt` (`<SIP_GW_NAME>:51820`),
  `zentrale_url`, `image_tag`, `standort`. Im Protokoll nur „Standort n gekoppelt (IP)“.
- Sperre je Adresse (`Sperre`, nur im Speicher) für Kopplung **und** Abruf: mehr als 10 Fehlschläge in 60 s sperren
  die Adresse 300 s (429 mit `Retry-After`). Schließt M8 aus T1 (kein Limit für 401 am Abruf).
- Entkoppeln verwirft auch einen offenen Code; Abruf danach 401, Schlüssel weg aus `peers.conf`, erneutes Koppeln
  desselben Standorts geht.
- `push_zentrale.empfaenger(db)` herausgezogen (Empfänger der Meldungen wie B4).

**Dienst `wg` (`kamailio/wg.sh`, beide Rollen)**
- Anhalten lässt `telrise-wg` und die Tabelle `inet telrise-wg` stehen; der nächste Start übernimmt ein eigenes `telrise-wg`
  (gleicher privater Schlüssel, `ip addr replace`, Peers per `syncconf`). Neuerzeugen von `wg` (Update, Einstellung,
  Agent-Auftrag) schickt die Standorte nicht mehr in den Notbetrieb (M4 aus T1). Ein Rest ohne Schlüssel (`(none)`)
  wird gelöscht und neu angelegt (keine Neustartschleife), ein fremder Schlüssel bleibt Exit 1.
- Filter bei jedem Start (M5): `forward` verwirft alles von und nach `telrise-wg`; Eingang aus `telrise-wg` nur
  established/related, ICMP echo, TCP 5060 und UDP `RTP_PORTS` (Standard `40000-40199`, geprüft), sonst drop.
- Zentrale schreibt in jedem Takt `wg/status.json` (`{"zeit", "peers": {"<pub>": <Epoche des Handshakes>}}`, 0644).

**Zustand, Statusseite, Mail (`standort_status.py`)**
- `GET /api/anlage/standorte/status`: je Standort mit Proxy Tunnel (Handshake < 180 s), Abruf (`zuletzt` < 180 s),
  angemeldete Geräte (Kamailio `ul.dump` über RPC `HOST_IP:5069`, gezählt am Path mit der Tunneladresse), Notrufweg.
  `status.json` fehlt, kaputt oder älter als 60 s → „unbekannt“, nie „Tunnel steht“.
- Statusseite (`setupstatus.py`): Zeile `standort_<id>` je Proxy, WARN/BAD nach 600 s Ausfall, WARN „kein Notruf“
  ohne Notrufleitung; nicht lesbarer Zustand ergibt eine BAD-Zeile (nie stilles Verschwinden).
- Wache: Mail bei Tunnelausfall ab 600 s, eine je Ausfall, an „Meldung an“ (sonst E-Mail aus `telrise-acme`), nicht in
  der Demo.

**Karte „Standorte“ (`static/anlage.js`)**
- Spalte „Proxy“ (mit Agent oder wenn ein Standort einen Proxy hat): Proxy koppeln (Rückfrage bei 409
  `bestaetigen`, Fortschritt des Agent-Auftrags), Befehl mit Kopieren (nur einmal herausgegeben, nur im Speicher der
  Seite), „Code gültig bis“, Verwerfen, Entkoppeln (Rückfrage), Badge Tunnel steht / weg seit / unbekannt,
  Notrufhinweis; Zustand höchstens alle 30 s.

**`install.sh --standort <Code> --zentrale <https-URL>`**
- Ziel `/opt/telrise-standort`, Projekt `telrise-standort`, Protokoll `/var/log/telrise-standort-install.log` (0600). Erst alle
  Prüfungen (System, Sperre, Ressourcen, fremdes Docker, Hilfsprogramme mit `openssl`, Ports TCP/UDP 5060 und
  UDP 40000–40199, Docker), dann Schlüssel und Kopplung: scheitert vorher etwas, bleibt der Code gültig.
- WireGuard-Schlüssel mit `openssl genpkey -algorithm X25519` (Rohbytes Base64 wie `wg genkey`), `wg/private.key`
  0600 im Ordner `wg` 0700; der private Schlüssel steht nie in argv.
- Kopplung per curl (Körper über stdin, ohne Umleitungen, `--cacert` mit `TELRISE_CA_DATEI`): 503 → Wiederholung alle
  10 s bis 300 s, 400/403/404/429 → Abbruch mit der Meldung der Zentrale. `standort.json` (0600) atomar, `.env` mit
  `IMAGE_PREFIX`/`IMAGE_TAG` (andere Schlüssel wie `LAN_IP` bleiben), Compose-Datei der Version holen, `pull`,
  `up -d`. Warten bis 120 s auf Ping durch den Tunnel und ein frisches `abruf.ok`, sonst „An der Zentrale muss
  UDP 51820 von außen erreichbar sein.“ Am Ende die Zeile für die Telefone (Server, Domain).
- Zweiter Lauf ohne Code repariert (Version aus `wg/notruf.json`, sonst `.env`; gleicher Schlüssel, gleiche
  Tunneladresse). Token, Code und privater Schlüssel stehen weder im Protokoll noch in der Ausgabe noch in den argv
  von docker und curl.

**Abruf nur über HTTPS (M6 aus T1)**
- `standort_abruf.py` lehnt `http://` ab (Ausnahme `STANDORT_HTTP_ERLAUBT=1`, nur in der Compose-Datei der
  Testanlage), `CA_DATEI` als eigene CA, 429 mit `Retry-After` (höchstens 300 s).
- Stack des Standorts mit Ordner `./wg` statt Volume (install.sh legt Schlüssel und `standort.json` vor dem Start
  hinein), kamailio und rtpengine lesen ihn nur (`:ro`).

**Leitungen an den Standort gebunden (M1 aus T1)**
- `standorte` (Datei für Kamailio) trägt zusätzlich `L<leitung> <standort>` für Leitungen an Standorten mit Proxy,
  htable-Schlüssel `ln=<leitung>`. `route[GERAET_ADR]` nimmt eine Anfrage aus dem Tunnel nur als Leitung an, wenn
  sie zu diesem Standort gehört, sonst `403 Leitung gehört nicht zu diesem Standort` (Protokoll ohne Kürzel).
- Asterisk: Endpunkt einer Leitung am Proxy-Standort mit `deny 0.0.0.0/0`, `permit HOST_IP/32` (`res_pjsip_acl`
  in `modules.conf`); andere Absender bekommen 401.

**Port 5080 nur im Docker-Netz, Leitungen über Kamailio (Task 6b, Entscheidung des Nutzers)**
- Asterisk veröffentlicht 5080 nicht mehr (Installation und `docker-compose.anlage.yml`). Kamailio lauscht auf
  `HOST_IP:5080` (UDP/TCP, `LEITUNG_PORT`), fail2ban schützt auch 5080.
- Asterisk: Transport `transport-leitung` (UDP `0.0.0.0:5082`, ohne `local_net`, `external_signaling_address=HOST_IP`,
  `external_signaling_port=5080`, `external_media_address`). UDP- und TCP-Leitungen (nicht am Standort) gehen über
  `outbound_proxy=sip:HOST_IP:5064;lr;telrise-ln=<id>[;telrise-tp=tcp]`, `deny 0.0.0.0/0`, `permit HOST_IP/32`, erkannt am
  `line` bzw. an `identify match_header = X-Telrise-Amt-Leitung: <id>`; `endpoint_identifier_order=header,ip`.
  `transport-tcp` entfällt. **TLS-Leitungen bleiben direkt** (5081 nie veröffentlicht), TLS ohne Anmeldung lehnt
  telrise mit 400 ab.
- Kamailio (nur `WITH_ASTERISK`): `ZU_LEITUNG`, `LEITUNG_SOCKET`, `onreply_route[LEITUNG_REG]`, `VON_LEITUNG`,
  `LEITUNG_QUELLE`, `LEITUNG_ABLEHNEN`. htable `lr` (Kürzel → Leitung, Adresse der bestätigten Anmeldung) dauerhaft
  (`dbtable=leitung_lr`, beim Stoppen gespeichert) mit der **gewährten** Dauer plus 600 s (mindestens 3600 s,
  höchstens 604800 s, per `$shtex`). Leitungen ohne Anmeldung: telrise löst die Hosts auf und schreibt
  `<PHONEAPP_DATA_DIR>/leitungen` (beim Speichern und alle 600 s), Kamailio lädt sie als htable `lip` alle 20 s.
  Ohne `line` erkennt Kamailio eine angemeldete Leitung an der Adresse ihrer Anmeldung; zwei Leitungen an derselben
  Adresse (Markierung `m=`) → 403 ohne F2B. `line` in To und R-URI müssen gleich sein. `X-Telrise-Amt-Leitung` entfernt
  Kamailio aus jeder Anfrage.
- **Gültiges Kürzel von fremder Adresse → 403 ohne F2B** (Entscheidung des Nutzers 17.12.). Die Regel ist eine Zeile
  in `route[LEITUNG_QUELLE]` (`if ($sht(lr=>q=$var(ln)) != $si) return -1;`); soll ein Kürzel von jeder Adresse
  gelten, nur diese Zeile entfernen. F2B nie gegen bekannte Anbieteradressen.
- Entrypoint wartet bis 30 s auf freien Port 5080 (Update: alter Asterisk hält ihn noch).

**Nebenbei behoben**
- `installation/docker-compose.yml`: Dienst `web` bekam kein `IMAGE_TAG`; die Zentrale nannte Standorten keine
  Version, `install.sh --standort` brach ab (gefunden in I15, eigener Commit a290849).

## Abweichungen vom Entwurf und Plan

- **Auftrag `umgebung` statt neuem Auftrag `standorte`** (Entwurf 6.1): telrise schaltet `STANDORTE=1` beim ersten
  Koppeln über den vorhandenen Auftrag ein (`PUT /umgebung {"STANDORTE": "1"}`, Dienste nach
  `UMGEBUNG_DIENSTE["STANDORTE"]`).
- **Ordner `./wg` statt Volume am Standort**: install.sh muss Schlüssel und Kopplungsdaten vor dem ersten Start
  ablegen.
- **`telrise-wg` bleibt nach `docker compose down` bestehen** (gewollt für M4). Wegräumen von Hand:
  `ip link del telrise-wg; nft delete table inet telrise-wg`.
- Kein eigenes Image `telrise-wg` (bräuchte eine Workflow-Änderung, Entscheidung „So lassen“); `wg` läuft aus dem
  Kamailio-Image.
- Task 6 Teil B (Provider-Leitungen per acl) nicht gebaut, ersetzt durch Task 6b (5080 nur im Docker-Netz).
- Route der Statusabfrage in `standort_status.register` statt in `standort_proxy.py`.
- Transport TCP als Route-Parameter `telrise-tp=tcp` (Asterisk lässt beim INVITE die Parameter des AOR-Contacts weg, auch
  `;transport=tcp`).

## Task 6b: Vorprüfung und Risiken

- Vorprüfung (Asterisk 20.6): Erkenner `header` vorhanden. Ein Transport ohne `local_net` schreibt Via und Contact
  auf `HOST_IP:5080` und das SDP auf `external_media_address` um, Route-Parameter bleiben erhalten.
- Quelladresse, die Asterisk sieht: `HOST_IP` (Kamailio sendet über `udp:HOST_IP:5064`, Host-Netz); daran hängt
  `permit`. Kamailio sieht Asterisk als `<Docker-IP>:5082`.
- `record_route()` für jede neue Anfrage außer REGISTER (sonst fehlte der Antwort auf OPTIONS über topos der Via).
- Risiken:
  - Ein Anbieter, der INVITEs von einer anderen Adresse schickt als der, die die Anmeldung bestätigt hat, bekommt
    403 (gewollt, siehe Entscheidung). **Vor dem Umstieg an jeder echten Leitung prüfen**: Ruft der Anbieter von der
    Adresse an, die die Anmeldung bestätigt? Schickt er `line` überhaupt mit? Welche Dauer gewährt er?
  - Angemeldete Leitungen ohne `line` gehen nur, solange an dieser Adresse genau eine Leitung angemeldet ist.
    Ausweg: Leitung „ohne Anmeldung“ mit fester Adresse.
  - TCP-Leitungen über Kamailio sind ungetestet (das simulierte Amt spricht nur UDP), ebenso die Umgehung von
    SRV/NAPTR im TCP-Zweig von `ZU_LEITUNG`.
  - Medien gehen weiter direkt an die veröffentlichten RTP-Ports von Asterisk (40200–40399), ohne rtpengine.
  - Update: ob nach dem Wechsel von 5080 noch UDP-conntrack-Einträge des alten DNAT stehen, während der Anbieter
    durchgehend sendet, ist nur im Installationstest ohne echten Anbieter geprüft. Nach dem ersten echten Update
    `conntrack -L -p udp --dport 5080` ansehen.
  - Zwei Leitungen ohne Anmeldung an derselben Adresse: `lip` behält still nur die letzte (kein Hinweis beim
    Speichern). Steht eine Adresse in `lip` und `lr`, gewinnt `lip`.
  - telrise löst Hosts der Leitungen ohne Anmeldung bei jedem Speichern synchron auf; bei gestörtem DNS hängt die
    Antwort der API für die Dauer des Resolver-Zeitlimits.
  - ~~`LEITUNG_REG` liest die Dauer nur aus dem ersten Contact der 200~~ – behoben nach der Schlussprüfung (I1, A22).

## Tests

Abschluss (17.12., Stand nach d0ca268):

- `tests/run.sh`: 57/57 ok, rc 0 (`test_kamailio_cfg`: CME-Ausgabe Zeichen für Zeichen gleich).
- Voller Lauf `PROJEKT=anlagetest-t2 NETZ=172.30.88 STANDORT_NETZ=172.30.89 tests/anlage/los.sh` (erster): 138/139,
  **A21 FEHLER** „Amt gewährt nicht mehr als 600 s (noch 340 s)“; `OHNE_EXT=1` 5/5, `OHNE_STANDORTE=1` 11/11; rc 1.
  Ursache im Test, nicht in der Anlage: A21 setzt voraus, dass die Anmeldung von Leitung 1 beim Amt (900 s gewährt)
  noch mehr als 600 s gilt. In Einzelläufen ist sie frisch, im vollen Lauf lag sie schon Minuten zurück. Behoben in
  d0ca268: A21 stößt dann `pjsip send register leitung-1` an und wartet auf die neue Ablaufzeit beim Amt. Geprüft mit
  `los.sh A1 … A21` (21/21, Weg ohne Neuanmeldung, 770 s übrig) und einmal mit vorübergehend erzwungener Neuanmeldung
  (A21 ok, „900 s (vorher frisch angemeldet)“).
- Voller Lauf (zweiter, nach d0ca268): **139/139 ok**, `OHNE_EXT=1` 5/5, `OHNE_STANDORTE=1` 11/11, rc 0, zusammen
  155 Abläufe. A21 nahm dort den neuen Weg („vorher frisch angemeldet“), D9 ok nach 37 s, D10 ok. Danach `--weg`.
  Im Protokoll stehen wie in früheren Läufen Tracebacks aus Empfangsfäden der Test-Telefone (`OSError: Bad file
  descriptor` beim Schließen, einmal `IndexError` in `parse_message` bei einem unvollständigen Paket); sie beenden
  keinen Ablauf.
- `tests/installation/los.sh`: I1–I15 grün, „Alle Abläufe grün nach 817 s“, rc 0 (Task 9: 837 s).
- Neue Abläufe in T2: P17 (Leitung eines anderen Standorts aus dem Tunnel → 403), P18 (`wg` der Zentrale neu erzeugt,
  kein Notbetrieb; Rest ohne Schlüssel weggeräumt), P19 (nur TCP 5060 und RTP im Tunnel, kein Forwarding), A18 (Leitung
  am Standort nur von Kamailio, acl), A19 (Anmeldung beim Amt über `HOST_IP:5080`, Asterisk direkt 401, Kürzel von
  fremder Adresse über Kamailio 403), A20 (Leitung ohne Anmeldung an der Adresse des Amts, herein und hinaus), A21
  (gewährte Dauer, Neustart von Kamailio, ohne `line` nur bei eindeutiger Adresse), I15 (Kopplung Ende zu Ende mit
  zweitem Server, Telefon, Notbetrieb, Reparaturlauf, Entkoppeln, erneutes Koppeln).
- RED-Nachweise je Task (in den Task-Berichten): P17 „keine Antwort“ (Proxy gab sich als Amt-Leitung aus), P18
  „Proxy im Notbetrieb nach dem Neuerzeugen von wg“, P19 Port 8080 aus dem Tunnel offen und Weiterleitung ins
  Docker-Netz, A18 „Kanal der Leitung 3“, A19/A20 gegen 4d30be9, A21 gegen 0f2c6e2 („Kürzel vergessen“), I15 „Die
  Zentrale nennt keine Version“ (→ a290849), Unit-Tests vor dem Code rot.

## Nicht geprüft

- Kein echter Server: weder eine echte Zentrale mit Portweiterleitung UDP 51820 noch ein echter Standort-Rechner
  (geplant: `proxy.example.com`, nach dem Push nach `main` `install.sh --standort` dort ausführen).
- Keine echte Leitung über Kamailio (Deutsche Giganetz, sipgate, Fritz!Box als Anbieter); keine TCP-Leitung über
  Kamailio.
- Karte „Standorte“ nur gegen eine lokale telrise mit Agent-Attrappe im Browser gesehen (Koppeln mit Rückfrage,
  Befehl, Verwerfen, Entkoppeln); echte Zustände `ok`/`weg` nur in I15 über die API, nicht im Browser.
- Mail bei Tunnelausfall nur per Unit-Test (Wache mit Attrappe), nicht Ende zu Ende.
- Der openssl-Weg für den öffentlichen WireGuard-Schlüssel ist nur mit OpenSSL 3 im Testcontainer (Debian 12) erprobt.
- F2B gegen Anbieteradressen nur per Unit-Test (private Adressen der Testanlage melden nie F2B).

## Bekannte Grenzen und offene Punkte

- **M7 (aus T1):** Dienst `wg` sieht das ganze Volume `softphone` (`flexisip-passwd`, `tls/`, `zentrale/`).
- `LAN_IP` des Standorts kommt nicht über den Abruf, bleibt eine Überschreibung in dessen `.env`.
- Die Sperre zählt je Adresse: Mehrere Proxys hinter derselben NAT-Adresse, von denen einer mit altem Token abruft,
  sperren sich gegenseitig bis 5 min aus.
- Der Kopplungscode steht in der Befehlszeile (`bash -s -- --standort <Code>`): `ps` sieht ihn während des Laufs,
  `sudo` protokolliert ihn. Gilt nur einmal und höchstens 30 min.
- Neue Leitung an einem Proxy-Standort (oder Wechsel des Standorts): bis zu 20 s 403, bis Kamailio `standorte` neu
  lädt.
- Ein Reparaturlauf von `install.sh --standort` kann nach 120 s scheitern, wenn die Zentrale den Abruf gerade mit
  429 drosselt (Pause bis 300 s); ebenso gilt der Abruf dann in der Statusseite als ungesund.
- WARN/BAD und die Mail hängen am Gedächtnis der Wache: Nach einem Neustart von telrise während eines langen
  Ausfalls zeigt die Statusseite 10 min WARN statt BAD, und es geht eine zweite Mail für denselben Ausfall hinaus.
- Karte: Ohne Agent fragt die Karte bei jedem Auffrischen `/api/umgebung` (404). (Das Verwerfen des eben
  ausgegebenen Befehls durch ein laufendes Auffrischen ist nach der Schlussprüfung behoben, M2.)
- `RTP_PORTS` muss bei `wg` und rtpengine derselben Rolle gleich sein; heute setzt keine Compose-Datei der
  Installation den Wert.
- **T3:** echte Geräte (Gigaset, Cisco) über den Tunnel, echte Fritz!Box im Notbetrieb (auch mit abgelaufener
  Anmeldung von Asterisk), echter Server mit Portweiterleitung UDP 51820, TCP zur Notrufleitung, Name statt IP für
  die Notrufleitung.
- Eigenes Image `telrise-wg`: bewusst nicht (Workflow-Änderung).

## Nachbesserung nach der Schlussprüfung (17.12.)

Befunde: `.superpowers/sdd/2026-12-17-standort-proxy-t2/final-review.md`.

**Behoben**
- **I1 – Ablaufzeit der Leitungsanmeldung aus dem eigenen Contact.** `onreply_route[LEITUNG_REG]` las nur die erste
  Contact-Kopfzeile und darin gierig das letzte `expires=`. Nennt ein Anbieter in der 200 alle Bindungen des Kontos,
  bekam Kamailio die Dauer einer fremden; bei mehr als 3000 s Gewährung verfiel `lr` vor dem Auffrischen (403, ohne
  `line` sogar F2B gegen den Anbieter). Jetzt: alle Contacts (`$(hdr(Contact)[*])`), Treffer nur im Contact mit
  `line=<Kürzel>` (`[^a-z0-9,]` nach dem Kürzel, `[^,]*` bis `expires=` bleibt im selben Contact), sonst Kopfzeile
  `Expires` (nur > 0); Antwort auf eine Abmeldung (`Expires: 0`, ohne Contact) ändert nichts mehr (vorher setzte sie
  `lr` noch einmal auf 3600 s). Neue Protokollzeile „Leitung <n> bei <Adresse> angemeldet für <s> s, gilt in
  Kamailio <s> s“. Nur in `WITH_ASTERISK`, CME-Ausgabe unverändert (`test_kamailio_cfg`).
  Ablauf **A22**: Registrar-Attrappe in `tests/anlage/fremd.py` (UDP 5096) antwortet mit erster Kopfzeile fremd
  (60 s) und zweiter Kopfzeile eigene Bindung (4000 s) plus fremde (70 s). RED mit der alten Auswertung: „Leitung 2
  bei 172.30.88.31 angemeldet für 60 s“; GREEN: „4000 s, gilt in Kamailio 4600 s“.
- **M1** – `/client/v1/standort/koppeln` und `/daten` lehnen öffentliche Anfragen ohne HTTPS mit 403 „Von außen nur
  über HTTPS (Port 443).“ ab (vor der Sperre, zählt nicht als Fehlschlag); aus dem LAN (Testanlage) weiter auch HTTP.
  Kriterium `request.scheme` (über Traefik von ProxyFix gesetzt). Ein im Klartext geschickter Code bleibt gültig
  (wird nicht verbrannt); dann in der Karte verwerfen.
- **M2** – Karte: Befehl merkt sich den Zeitpunkt des Erzeugens; ein `load()`, das davor begann, löscht ihn nicht.
- **M8** – Hinweis in der Karte: Der Code gilt einmal und ist nach dem Koppeln wertlos, auch im Verlauf der Shell.
- **M9** – `wg.sh` prüft das Eigentum an `telrise-wg` vor dem Filter; ein fremdes `telrise-wg` bleibt ganz unberührt (Exit 1).
- CLAUDE.md: DB-Version 8 (T1 7), Satz zu Port 5080 (Asterisk nur im Docker-Netz, Leitungen über Kamailio
  `HOST_IP:5080` → Asterisk `transport-leitung` 5082), Zahl der Abläufe 140 (A22).

**Offen (bewusst nicht in dieser Nachbesserung)**
- M3: Sperre je Adresse sperrt Proxys hinter derselben NAT-Adresse bis 300 s aus (länger als `ABRUF_GESUND`); braucht
  eine Entscheidung über getrenntes Zählen oder kürzere Pause.
- M4: Zwei Leitungen ohne Anmeldung an derselben Adresse: die zuletzt geschriebene gewinnt, telrise warnt noch nicht.
- M5: TCP-Leitung über Kamailio weiter ungetestet (Amt-Attrappe spricht nur UDP); vor der ersten echten TCP-Leitung.
- M6: Port 5080 ohne `pike` (wie vorher bei Asterisk), nur fail2ban.
- M7: `lr` übersteht einen harten Absturz von Kamailio nur bis zum letzten `htable.store`.
- M10: `STANDORT_HTTP_ERLAUBT` gilt nur genau mit `1` (gewollt, nur Testanlage); redundante Compose-Tests,
  `i15_entkoppelt` hängt am Protokolltext, Telefone im I15 nicht abgemeldet, A18 nur indirekt geprüft – alles nur
  Testkosmetik, nicht angefasst (Installationstest nicht neu gefahren). Die 20 s 403 nach neuer Leitung stehen schon
  in CLAUDE.md und oben.

**Hinweis für den Merge mit `main`**
- CLAUDE.md des Branches ist älter als `main` (Abschnitte Chat intern und Cisco-Telefone fehlen hier): beim Merge
  entsteht ein Konflikt in CLAUDE.md; die Abschnitte stehen nebeneinander und sind von Hand zusammenzuführen.
- Zahl der Abläufe in „Bauen und Testen“: `main` 145, hier 140 (mit A22) → nach dem Merge neu zählen (der Ablauf-
  Satz wurde in beiden Zweigen erweitert: Z1–Z7, S28/S29, C1–C4 aus `main`; A18–A22, P17–P19 von hier).
- DB-Version: hier 8; hat `main` inzwischen eine Version 8 (z. B. aus einem anderen Branch), muss eine davon
  umnummeriert werden (Stand 17.12.: `main` auf 7).

**Tests der Nachbesserung**
- `tests/run.sh`: 57/57 ok, rc 0 (`test_kamailio_cfg`: CME-Ausgabe unverändert; `test_standort_proxy` mit den neuen
  Prüfungen „Kopplung/Abruf von außen über HTTP: 403“, die übrigen Aufrufe von außen jetzt über HTTPS).
- `PROJEKT=anlagetest-t2 NETZ=172.30.88 STANDORT_NETZ=172.30.89 tests/anlage/los.sh A1 A16 A17 A18 A19 A20 A21 A22
  P0 P1 P5 P17 P18 P19`: 14/14 ok, rc 0 (`kamailio -c` aller fünf Varianten ok), danach `--weg`.
- Nicht neu gefahren: voller Lauf der Testanlage, `OHNE_EXT=1`/`OHNE_STANDORTE=1`, `tests/installation/los.sh`.
