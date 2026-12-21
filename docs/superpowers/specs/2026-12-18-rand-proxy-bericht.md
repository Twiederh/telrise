# Rand-Proxy (R1): Bericht (18.12.)

Branch `rand-proxy` (Entwurf `2026-12-18-rand-proxy-design.md`, Plan `docs/superpowers/plans/2026-12-18-rand-proxy-r1.md`).
Ein Rand-Proxy auf einem gemieteten Server mit fester IP nimmt Provider-Leitungen, Apps von unterwegs, Anrufe an und
von Adressen und `/client/v1/` an und reicht alles durch einen WireGuard-Tunnel an die Zentrale, den die **Zentrale**
aufbaut (Verfahren „Zentrale verbindet“). Erreicht der Rand die Zentrale nicht, telefonieren die Apps im Notbetrieb
weiter: abgehend über die Leitung am Rand, Notruf, von draußen angerufen. Nur `ANLAGE=asterisk`. Mit `ANLAGE=cme` bleibt
`kamailio.cfg` Zeichen für Zeichen gleich, ohne Rand (kein Standort mit `art='rand'`) ändert sich nichts
(`tests/daten/kamailio-vor-rand.cfg`, Abläufe `OHNE_RAND=1`).

## Gebaut

**Zentrale (telrise)**

- DB-Version 13 (vor dem Merge mit main 10; nur hinzufügend): `standort.art` (`standort`|`rand`), `leitung.mehrfach`, `leitung.ersatz`,
  `leitung.reserve`, `rufnummer.notbetrieb_an`. Höchstens ein Rand (400 „Es gibt schon einen Rand-Proxy.“), Adresse des
  Proxys Pflicht, Kopplung nur über „Zentrale verbindet“ (Befehl `install.sh --rand <Code> --zentrale-verbindet
  <Schlüssel>@<Tunneladresse>`). `STANDORTE` aus → Rückfrage 409 `bestaetigen` wie bei Standorten.
- Tab „Rand-Proxy“ (`static/rand.js`): feste Adresse, Koppeln/Verwerfen/Entkoppeln, Zustand (Tunnel, Abruf,
  Notbetrieb, Anmeldung je Leitung, Ersatz aktiv). Leitung: Ort „Zentrale | Rand“, „Mehrfachanmeldung erlaubt“,
  „Ersatz Zentrale“ (nur ohne Mehrfach), „Reserve“; Rufnummer: „Im Notbetrieb an“ (nur Anschlüsse). Die Karte
  „Standorte“ blendet den Rand aus.
- Abruf `GET /client/v1/standort/daten` liefert dem Rand zusätzlich den Block `rand`: HA1 je App-Gerät (nie Klartext),
  Leitungen am Rand mit Zugang, Anschlüsse mit Absender, Ausland und Apps, Rufnummern mit „Im Notbetrieb an“,
  Push-Weg (Zentrale oder APNs-Schlüssel), Geräteschlüssel (`enc`), Domains, `SIP_GW_NAME`, Realm, Zertifikat und
  Schlüssel. Der Rand meldet beim Abruf `?leitungen=<id>:<0|1>,…&notbetrieb=<0|1>` (nur im Speicher,
  `standort_proxy.meldung_merken`), Statusseite und Tab zeigen das.
- Leitungen am Rand: nur UDP/TCP mit Anmeldung (R5), Asterisk-Endpunkt ohne `registration`, Erkennung über
  `identify match_header X-Telrise-Amt-Leitung`, `outbound_proxy …;telrise-st=<rand>;telrise-ln=<id>` (R1), T.38 wie an der Zentrale (seit 19.12., RP16),
  `rtp_timeout=60`. Wählplan: tote Rand-Strecke (503 „Rand antwortet nicht“, CHANUNAVAIL/CONGESTION) → bei
  Mehrfach-Leitungen direkt von der Zentrale, auch 110/112.
- Ersatz Zentrale: Ist der Tunnel `RAND_ERSATZ_NACH` (300 s) weg, meldet Asterisk die Leitung direkt an; steht er wieder
  300 s, erst abmelden, dann übernimmt der Rand. Zustand übersteht einen Neustart von telrise.
- Reserveleitung: eingehend klingeln alle Tischtelefone und Apps aller Anschlüsse außer abgemeldeten Apps.
- `/client/v1/` durch den Tunnel: Port 8091 (`TunnelWeg`) nimmt vom Rand auch `/client/v1/` an und glaubt
  `X-Forwarded-For`/`-Proto` nur von dessen Tunneladresse (R8); Sperren je echter Adresse, `push_key` nur bei https.
- Zertifikat: lego bleibt in telrise (HTTP-01 über Traefik des Rands und den Tunnel), Zertifikat und Schlüssel gehen
  per Abruf an den Rand.

**Kamailio der Zentrale (`WITH_RAND` in `kamailio.cfg.template`)**

- Kopfzeilenvertrag mit dem Rand: `X-Telrise-Rand: app|leitung|adresse`, `X-Telrise-Quelle`, `X-Telrise-Amt-Leitung`,
  `X-Telrise-Ziel-Uri`, `X-Telrise-Rand-Geraet`. Die Zentrale entfernt sie von jeder Quelle außer der Tunneladresse des Rands
  (auch in `GERAET_HDR`); Folgeanfragen aus dem Tunnel gelten nie als geprüft. REGISTER und INVITE vom Rand ohne zweiten
  Digest (der Rand hat geprüft), Registrar bleibt die Zentrale (Path, Push, tsilo, `x-telrise-app` unverändert).
- Adressanrufe: `TO_EXT_OUT` geht mit `X-Telrise-Ziel-Uri` an den Rand, von draußen kommen sie mit `X-Telrise-Quelle`. Regeln
  (`DOMAIN_PRUEFEN`, `alias`) bleiben in der Zentrale.
- Haarnadel (App draußen ruft Adresse draußen): getrennt über die Zentrale, Teil der App per geheimem
  Record-Route-Merkmal `telrise-a` (fail-closed bei leerem Geheimnis), RTP/AVP zum Rand.
- Mehrfachanmeldung: Ein Anbieter, der beide Anmeldungen anruft (Rand und Zentrale), bekommt für die zweite Kopie
  derselben Call-ID `482 Merged` (htable 32 s), ohne F2B.
- `handle_ruri_alias()` nicht, wenn der nächste Hop der Rand ist (sonst gingen BYE/ACK am Tunnel vorbei).

**Rand (`installation/docker-compose.rand.yml`, Projekt `telrise-rand`, Host-Netz)**

- Dienste `wg`, `kamailio` (`kamailio/rand.cfg.template`, Tabellen aus `kamailio/rand_tabellen.py`), `rtpengine`
  (Schnittstellen `ext` und `tunnel`), `traefik` (`installation/traefik/rand.yml`; Router nur `/client/v1/` und ACME zu
  telrise durch den Tunnel, als root mit nur `NET_BIND_SERVICE`, R9), `relay` (Pushes im Notbetrieb).
- `install.sh --rand <Code> --zentrale-verbindet <Pub>@<WG_IP>`: `/opt/telrise-rand`, Protokoll
  `/var/log/telrise-rand-install.log`, sonst wie „Zentrale verbindet“ (nur `wg`, Handshake, Kopplung durch den Tunnel, dann
  der Stack in der Version der Zentrale). `RAND_OEFFENTLICH` = Adresse der Standardroute.
- Apps: REGISTER nur über TLS 5061, Digest am Rand (HA1), F2B am Rand, weiter mit Path an die Zentrale. Leitungen:
  `uac_reg` beim Anbieter, eingehend Erkennung am `line`-Kürzel/Adresse, abgehend `uac_auth`. Folgeanfragen von draußen
  nur in bekannten Dialogen, gebunden an Quelle und Lebensdauer; abgelehnte ACKs nie weiter; 404 ohne F2B für
  BYE/ACK/CANCEL unbekannter Dialoge (R11).
- Notbetrieb: dispatcher OPTIONS alle 5 s, tot nach 2 Fehlschlägen; Anmeldung bekannter Apps höchstens 60 s, abgehend
  über die Leitung des Anschlusses mit dessen Absender (Ausland aus der Leitung, R7), Notruf über die Notrufleitung am
  Rand (sonst erste), eingehend gerufene Nummer → Anschluss bzw. „Im Notbetrieb an“ → alle Apps mit Push, sonst 480.
  Gespräche des Notbetriebs tragen `telrise-nb` im Record-Route; Contact-Bereinigung und `alias` an Apps in Folgeanfragen.
- Tunnel stirbt im Gespräch: dialog keepalive (`ka_interval 30`, 2 Fehlschläge) beendet beide Seiten (`send_bye`).
- `RAND_TEST_DRAUSSEN=<a.b.c>.0/24` nur für Tests: dieses private Netz gilt als „draußen“ (sonst lehnt `NACH_DRAUSSEN`
  private Ziele ab).

## Entscheidungen (Rulings)

| | Entscheidung | Grund |
|---|---|---|
| R1 | Asterisk-Endpunkte der Leitungen am Rand ohne `registration`, Erkennung über `X-Telrise-Amt-Leitung`, `outbound_proxy …;telrise-st;telrise-ln` | Der Rand meldet sich selbst an (Entwurf 4.2), sonst doppelte Anmeldung |
| R2 | Rand liest `ersatz_aktiv` mit Standard false | Reihenfolge der Aufgaben |
| R3 | `RAND_ERSATZ_NACH` als Umgebung (Standard 300) | Testanlage braucht 20 s |
| R4 | DB-Version 10 auf dem Zweig; beim Merge mit main (Stand 12) auf 13 umnummeriert | main hatte 9 |
| R5 | Leitungen am Rand nur UDP/TCP mit Anmeldung | `uac_reg`/`uac_auth` brauchen Zugang, TLS am Rand nicht im Umfang |
| R6 | `POST …/standort/<id>/proxy` bleibt für den Rand offen | Testanlage ohne Agent koppelt so |
| R7 | Ausland im Notbetrieb aus der Leitung abgeleitet | Es gibt keine Freigabe je Anschluss |
| R8 | Port 8091 immer mit `clear_untrusted_proxy_headers=False`, `TunnelWeg` filtert selbst | sonst kein `/client/v1/` über den Rand außerhalb des Einmal-Modus |
| R9 | Traefik am Rand als root mit nur `NET_BIND_SERVICE` | Host-Netz erlaubt den sysctl nicht |
| R10 | Abruf und Kopfzeilen versionstolerant (Unbekanntes ignorieren), DB nur hinzufügend | Ziel Update ohne Ausfall (R2) |
| R11 | 404 ohne F2B für BYE/ACK/CANCEL bei unbekanntem Dialog | Neustart des Rands sonst Sperren |
| R12 | Haarnadel und `gerufen=exten` im Fix der Zentrale | wer beide Seiten kennt |

Entscheidung Max (18.12.): Update des Rands mit kurzer Unterbrechung reicht, kein zweiter Rand.

## Getestet

- `tests/run.sh`: 70/70 grün (Stand dieses Commits), darunter `test_kamailio_rand`, `test_relay_rand`,
  `test_kamailio_cfg` (CME und ohne Rand Zeichen für Zeichen gleich), `test_standort_*`, `test_waehlplan`,
  `test_install_sh`, `test_install_compose`; dazu `tests/rand/haarnadel.sh`, `tests/rand/notbetrieb.sh`.
- Testanlage (`RAND_NETZ`, Rand `.5` im Netz „draußen“ mit Amt, Gegenstelle, Push-Attrappe und Test-Apps), Abläufe:
  - RP1 Amt ruft Rufnummer (gerufen fest): App draußen und Tischtelefon klingeln, Echo über den Rand.
  - RP2 App ruft Amt über den Rand (Absender), 40 s Klingeln: je genau ein Anruf beim Anbieter.
  - RP3 Adressanrufe in beide Richtungen über den Rand, Haarnadel der App mit Echo.
  - RP4 `/client/v1/` über Traefik des Rands: `push_key` nur über https, Sperre je echter Adresse, XFF wirkungslos.
  - RP5 Notbetrieb abgehend (Absender, Echo), Ausland 403.
  - RP6 Notbetrieb eingehend (Anschluss, „Im Notbetrieb an“, leer 480).
  - RP7 Notruf im Notbetrieb (nur `NOTRUF_TEST`, gegen das simulierte Amt).
  - RP8 Rückkehr der Zentrale: Notbetrieb nach 5 s beendet, ein Klingeln.
  - RP9 Tunnel stirbt im Gespräch: BYE am Gerät nach 60 s, beim Amt nach 75 s, rtpengine leer nach 135 s.
  - RP10 Ersatz Zentrale und zurück, nie beide angemeldet, übersteht Neustart von telrise.
  - RP11 Mehrfach: gabelnder Anbieter, zweite Kopie 482, kein F2B an beiden Kamailios.
  - RP12 Fälschungen von draußen (403) und aus dem Tunnel (407).
  - RP13 toter Tunnel an Mehrfach-Leitung: 503 nach 5 s, direkt über die Zentrale (auch 110); CANCEL vor Antwort ohne
    Ausweichen.
  - RP14 lange Gespräche (95 s je Richtung, drei Keepalive-Runden): kein Gespräch endet.
  - „Fix-Runde 1“ von Aufgabe 7: RP14 neu, RP11 zählt F2B. Voller Lauf 194/194, rc 0 (Hauptlauf 167, `OHNE_EXT=1` 5/5,
    `OHNE_STANDORTE=1` 11/11, `OHNE_RAND=1` 11/11).
  - Fix-Runde nach der Gesamtprüfung: RP15 (Notruf bei eben totem Tunnel) neu. Voller Lauf 195/195, rc 0 (Hauptlauf 168
    samt angehängter Modi); `tests/run.sh` 70/70.
- Installationstest I17 (`tests/installation/rand.py`, vierter „leerer Server“ `telriseinst-rand` .14 im äußeren Netz,
  simuliertes Amt `telriseinst-amt` .15 aus dem Asterisk-Image): siehe „Installationstest“ unten.

## Installationstest I17

`tests/installation/los.sh I17` (nur I1–I7, I10 und I17; I8/I9/I11–I16 übersprungen) grün nach 741 s. Ablauf:

- Zentrale: Rand „Rand“ mit Adresse 172.28.250.14, Leitung „Amt am Rand“ (simuliertes Amt 172.28.250.15, Konto
  `konto3`, „nur der Kontoname“, Notrufleitung), Rufnummer +496183777 → 61 (auch im Notbetrieb), App RA61, Telefon
  ZT62. Kopplung mit Rückfrage (`STANDORTE` an per Agent-Auftrag; die erste Antwort ist 503 „Tunnel der Zentrale
  startet noch“, der Test wartet den Auftrag ab und fragt erneut), Befehl `--rand <Code> --zentrale-verbindet …`,
  vorläufiger Peer mit Endpoint des Rands.
- Rand-Server (vierter „leerer Server“, nur im äußeren Netz, Sperre wie I16): `install.sh --rand` Exit 0 nach 17 s,
  fünf Container, Code und Token nicht im Protokoll, Abruf über `http://10.99.0.1:8091`, Version der Zentrale.
  Traefik-Datei mit dem Zertifikat der Zentrale (0600), Router nur `rand-app`/`rand-acme`; TLS 5061 und 443 offen
  (Kamailio startet nach dem ersten Abruf mit Zertifikat neu); Leitung beim Amt angemeldet (`zustand.json`).
- Zentrale sieht: Tunnel ok, Abruf ok, Leitung laut Rand angemeldet, kein Notbetrieb, Peer mit dem Schlüssel des
  Rands, Statuszeile `rand` ok.
- Von draußen über den Rand: `https://anlage.test/client/v1/info` 200 durch den Tunnel, `/api/anlage` 404; TLS 5061
  mit dem Zertifikat der Zentrale. App RA61 über TLS am Rand ↔ ZT62 an der Zentrale in beiden Richtungen mit Ton;
  App → Amt über die Leitung am Rand (`konto3`, PAI +496183777, Echo); Amt → +496183777: App klingelt, Medien vom
  Rand, Echo.
- Tunnel weg (UDP 51820 im Rand verworfen): App nach 16 s im Notbetrieb am Rand angemeldet, 62 der Zentrale nicht
  erreichbar (480), App → Amt direkt am Rand, Amt → App (Ziel im Notbetrieb), Echo. Tunnel wieder da: App erreicht
  ZT62 nach 17 s; die Zentrale zählt RA61 als Gerät über den Rand und sieht in einem neuen Abruf keinen Notbetrieb.
- Der Rand-Server hat die Zentrale außer über WireGuard nicht angefragt (Zähler der Sperre unverändert). Eigene WireGuard-Handshakes (UDP 51820) zählt die Sperre bewusst nicht (wie I16); gemeint sind alle anderen neuen Verbindungen.
- Entkoppeln: Schlüssel weder in `peers.conf` noch in `wg` der Zentrale, keine Zustandszeile; am Rand scheitert der
  Ping zur Zentrale, 75 s kein erfolgreicher Abruf. Anders als bei T2 gibt es keine 401: Der Abruf läuft durch den
  Tunnel, und den gibt es ohne Peer nicht mehr.

Beim Schreiben gefunden (nur Test, kein Produktfehler): Kopplung antwortet beim Einschalten der Standorte zuerst 503;
TLS 5061 am Rand erst nach dem Neustart von Kamailio mit Zertifikat; Statuszeile heißt `rand`; `standort_abruf.py`
protokolliert nur Wechsel (Fehlschläge im Notbetrieb und nach dem Entkoppeln haben dieselbe Meldung).

Voller Lauf `tests/installation/los.sh` (I1–I17): alle grün nach 1222 s, rc 0.

## Bekannte Grenzen

- **Mehrfachanmeldung:** Gabelt der Anbieter seriell und kommt die zweite Kopie innerhalb von 32 s, ist sie `482`
  (gewollt); verschiedene Call-IDs je Anmeldung werden nicht entdoppelt (beide klingeln). Ruft ein Mehrfach-Anbieter im
  Notbetrieb nur den Contact der Zentrale an, erreicht der Anruf die App draußen nicht.
- **Geheimnis des Rands:** Ein neues Datenverzeichnis am Rand ergibt ein neues Geheimnis (`telrise-a`, `telrise-nb`); geänderte
  Ableitungen brechen laufende Dialoge ab.
- **Notbetrieb:** Abmeldung einer App im Notbetrieb ungetestet; wirkt nur, wenn die App sie später an der Zentrale
  wiederholt. `nbd` (Dialoge des Notbetriebs) nur im Speicher. Die private Adresse der App kann im Contact zum Anbieter
  stehen. Der SBC-Host des Anbieters gilt nur als Ziel, nicht als Quelle. `uac_reg` prüft alle 3 s.
- **Notruf vom Rand bei eben totem Tunnel (Fix-Runde nach der Gesamtprüfung):** 110/112 einer App gehen erst an die
  Zentrale; ohne vorläufige Antwort binnen 3 s, mit 408 oder 503 nimmt der Rand selbst die Notrufleitung (nb `nl`,
  Absender `ns`, wie im Notbetrieb; route `NOTRUF_ZENTRALE`, Ablauf RP15). Das deckt die 10–12 s, bis der dispatcher
  den toten Tunnel merkt. **Grenze:** Stirbt der Tunnel erst nach der `100 Trying` der Zentrale, kommt der Notruf erst
  nach `fr_inv_timer` (180 s) beim Rand-Zweig an (T6). Scheitert `t_relay` zur Zentrale sofort (Schnittstelle weg,
  nicht nur Pakete verworfen), gibt es keinen zweiten Zweig (500). **Der Standort-Proxy hat dieselbe Lücke** (Notruf
  innerhalb der 10–12 s bis zum Notbetrieb geht an die tote Zentrale); bewusst nicht geändert (Entscheidung nach der
  Gesamtprüfung), gemeinsamer Folgepunkt. Antwortet die Zentrale endgültig (auch 404), gilt ihre Antwort, kein
  Ausweichen. Fordert die Notrufleitung Digest an, setzt `failure_route[LEITUNG_AUTH]` Ziel und Socket der Leitung
  neu (`$avp(nru)`): Die Anfrage einer failure_route ist die ursprüngliche mit Ziel Zentrale, ohne das ging die
  Wiederholung mit Digest an die tote Zentrale (im ersten Lauf von RP15 gefunden).
- **Notruf ohne Geheimnis des Rands:** Fehlt das Geheimnis (`telrise-nb`), lehnt der Notbetrieb normale Anrufe ab (500),
  Notrufe gehen trotzdem hinaus (Prüfwert dann nur aus der Call-ID, gilt nur für ein Notrufgespräch, das der Rand
  selbst kennt).
- **Zustand der Leitungen am Rand:** Asterisk meldet sie nicht selbst an (außer Mehrfach oder Ersatz Zentrale). Ihr
  Zustand kommt aus der Meldung des Rands (`standort_proxy.meldung`, frisch < 180 s) und dem Tunnel: Tunnel weg oder
  Rand im Notbetrieb = „nicht erreichbar“ (`leitung-weg` gesetzt, der Notruf der Zentrale versucht sie zuletzt), ohne
  frische Meldung „unbekannt“, nie tot nur wegen eines Neustarts von telrise (`anlage_asterisk.rand_leitung_zustand`).
- **Tunnel:** Stirbt der Tunnel nach `100 Trying`, weicht nichts aus (408 nach 125 s, Asterisk `Dial` 120 s). Ist er nur
  in einer Richtung tot, sind zwei Anrufe beim Anbieter möglich (503 nach 5 s, dann direkt). Ein kurzer Aussetzer
  (unter 10–12 s) ist für die Zentrale unsichtbar. Leitungen an der Zentrale und am Standort-Proxy klingeln abgehend
  weiter höchstens 30 s (alt), über den Rand 125 s.
- **Ersatz Zentrale:** Lücke ohne Anmeldung 1½–3½ min (ohne Mehrfach). Ist der Rand-Rechner ganz tot, bleibt seine
  Anmeldung beim Anbieter bis zum Ablauf stehen.
- **Zustand:** Der vom Rand gemeldete Zustand (Leitungen, Notbetrieb) ist nur gegen eine Attrappe geprüft (Unit-Test)
  und in I17 gegen den echten Rand im Test-Docker; Meldung und `art` nur im Speicher.
- **Dialoge am Rand:** Nach dem BYE eines Dialogs räumt rtpengine erst nach 60 s auf; das BYE des Dialog-Moduls läuft
  ohne `rtpengine_delete`; `send_bye` beendet Gespräche über den Rand nach 12 h (`default_timeout`); `rtp_timeout=60`
  trifft Anbieter, die in Stille kein RTP schicken. Ein Anrufer kann während des Klingelns im eigenen Dialog senden.
- **Tests:** DIALSTATUS des toten Tunnels nur über den Wählplanzweig belegt (nicht aus dem Protokoll); Tunnelteil von
  RP12 nur mit `STANDORT`; Keepalive in RP14 nur indirekt (kein BYE nach 95 s, RP9 zeigt das Ende nach 60–75 s).
- **Vor dem Betrieb an einer echten Leitung:** Prüfen, ob der Anbieter in Stille RTP oder Comfort Noise schickt;
  sonst beendet `rtp_timeout=60` echte Gespräche nach 60 s Stille. `send_bye` beendet jedes Gespräch über den Rand
  nach 12 h.
- **Kamailio-Speicher:** `-M ${KAMAILIO_PKG_MB:-32}` (pkg 32 MB je Prozess) gilt jetzt für jedes Kamailio mit
  `ANLAGE=asterisk`, mit und ohne Rand (`kamailio/entrypoint.sh`). Die Vorlage ändert sich dadurch nicht; der Speicher
  wird erst bei Bedarf belegt, aber es ist eine Änderung im Betrieb bestehender Installationen.
- **Versionen von Rand und Zentrale:** Der Rand wird nicht automatisch aktualisiert; seine Version (`IMAGE_TAG`) ändert
  sich nur mit einem Reparaturlauf `install.sh --rand` am VPS. Die Zentrale lehnt unbekannte Werte von `X-Telrise-Rand`
  mit 403 ab. R10 („Unbekanntes ignorieren“) gilt deshalb nur in einer Richtung: Ein neuerer Rand vor einer älteren
  (zurückgespielten) Zentrale bekommt für neue `art`-Werte 403. Nach einem Update der Zentrale den Rand per
  Reparaturlauf nachziehen.
- **Vertrauen in den VPS:** Der APNs-Schlüssel (bzw. der Schlüssel des zentralen Push-Dienstes) und der private
  TLS-Schlüssel der Zentrale werden auf den VPS kopiert (Abruf, `rand_block`). Wer den VPS übernimmt, kann Pushes an
  die Apps schicken und sich als Gateway (`SIP_GW_NAME`) ausgeben.
- **Sonstiges:** Ausland im Notbetrieb aus der Leitung (R7); fail2ban `ignoreip` der Anbieteradressen nur beim Start
  des Rands; DNAT an der Zentrale ohne SNAT: Anfragen aus dem Tunnel kommen bei web mit der Tunneladresse des Rands
  an, `TunnelWeg` erkennt den Rand am Tunnelport plus dieser Adresse (bis 20 s gemerkt) und übernimmt erst dann den
  letzten Eintrag von X-Forwarded-For; ändert sich die Tunneladresse, gelten Anfragen bis zu 20 s nicht als Rand.

## Nicht geprüft

- Echter gemieteter Server (VPS) mit fester IP, echte Portfreigaben, echtes DNS.
- Echte Leitungen (Easybell, Deutsche Giganetz, sipgate); ob Easybell und Giganetz bei mehreren Anmeldungen wirklich
  gabeln oder nur die letzte nehmen (vor „Mehrfachanmeldung erlaubt“ an der echten Leitung prüfen).
- Split-DNS für Apps im Büro (`SIP_GW_NAME` intern auf die Zentrale).
- Echte Apps (iOS mit Push und `enc`, Mac, Windows) über den Rand und im Notbetrieb.
- Echtes Zertifikat von Let's Encrypt über den Rand (nur Pebble in I10 an der Zentrale; I17 nutzt dieses Zertifikat am
  Rand).
- Tab „Rand-Proxy“ mit echten Zuständen im Browser.
