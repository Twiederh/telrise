# Bericht: Standort-Proxy, Teil T1 (Telefonie über den Tunnel, Notbetrieb)

Entwurf: `2026-12-16-standort-proxy-design.md`, Plan: `docs/superpowers/plans/2026-12-16-standort-proxy-t1.md`.
Branch `standort-proxy` (von `main` 98ece03), Stand 17.12.2026. Nur `ANLAGE=asterisk`; mit `ANLAGE=cme` ist die
erzeugte `kamailio.cfg` Zeichen für Zeichen gleich (`tests/test_kamailio_cfg.py`, Fixture unverändert).

## Was gebaut ist

**Zentrale**
- `standort_proxy.py`: Proxy-Daten je Standort (DB-Version 7: `proxy`, `wg_ip`, `wg_pub`, `token_hash`,
  `gekoppelt`, `zuletzt`). `POST/DELETE /api/anlage/standort/<id>/proxy` (Einrichten mit öffentlichem Schlüssel des
  Proxys, Entkoppeln), `GET /client/v1/standort/daten` mit `Authorization: Bearer <Token>` (nur sha256 gespeichert).
  Antwort: Notrufleitung (Host, Port, Transport, Benutzer, Kennwort), Absender je Anschluss im Format der Leitung,
  `standard` (erste Rufnummer der Notrufleitung), Ziele 110/112 (und `NOTRUF_TEST`, nur Testanlage). Schreibt
  `wg/peers.conf` und `standorte` bei jedem Start und jeder Änderung.
- Dienst `wg` (aus dem Kamailio-Image, `kamailio/wg.sh zentrale`): Tunnel `telrise-wg`, `${WG_NETZ}.1/24`, UDP 51820,
  `AllowedIPs` je Peer /32, nftables `inet telrise-wg` verbietet Forwarding zwischen Peers. Ohne `STANDORTE=1` beendet
  er sich sofort mit 0 (Karte „Dienste“: „aus (keine Standorte)“). Fasst ein fremdes `telrise-wg` nicht an.
- Kamailio der Zentrale (`WITH_STANDORTE`): `listen=tcp:${WG_NETZ}.1:5060`, Path (`path_mode 2`), Geräteadresse aus
  `X-Telrise-Quelle` mit Standort-Präfix (`st<id>/ip:port`, keine Verwechslung gleicher LAN-Adressen an zwei Standorten),
  Weg zu Leitungen am Standort (`ZU_STANDORT`, Route-Parameter `telrise-st`/`telrise-ln` von Asterisk), Anrufe von Leitungen
  am Standort zu Asterisk (`VON_STANDORT_LEITUNG`). Im ganzen Asterisk-Betrieb entfernt Kamailio `line` aus
  R-URIs von Geräten und lehnt neue Anfragen mit `line` im To mit 403 ab (siehe „Schlussprüfung“, I1). OPTIONS ohne Benutzer aus dem Tunnel bekommen sofort 200 (Prüfung des Proxys).
- rtpengine der Zentrale: Schnittstelle `tunnel/${WG_NETZ}.1`.
- Asterisk: Leitungen am Proxy-Standort mit `outbound_proxy=sip:<HOST_IP>:5064;lr;telrise-st=…;telrise-ln=…`,
  `endpoint_identifier_order=ip` (wie vor dem Branch; die Erkennung am `line` läuft in Asterisk 20.6 ohnehin immer
  zuerst, siehe I1); TLS-Leitungen und Leitungen ohne Anmeldung am Proxy-Standort werden nicht
  erzeugt (Hinweis im Tab Anlage).

**Standort** (`installation/docker-compose.standort.yml`, Projekt `telrise-standort`, alles im Host-Netz)
- `wg` (`wg.sh standort`): Tunnel zur Zentrale, Keepalive 25 s, Abgleich alle 10 s, hält den einmal gewählten UDP-Port;
  startet `standort_abruf.py` (alle 60 s, schreibt `notruf.json` 0600, alte Daten bleiben bei Fehlern).
- `kamailio` (`KAMAILIO_ROLLE=standort`, `kamailio/standort.cfg.template`): Edge-Proxy ohne Registrar und ohne
  Kennwörter. LAN UDP/TCP 5060, zur Zentrale TCP im Tunnel. LAN-Adresse und Netz von der Schnittstelle der
  Standardroute (`LAN_IP` nur Überschreibung). Anmeldungen mit Path (received), jede neue Anfrage mit `X-Telrise-Quelle`.
  Fritz!Box: Contact mit dem `line`-Kürzel von Asterisk, Zuordnung in der htable `leitung` (db_text, bleibt über
  Neustarts). rtpengine-Sitzungen nicht angenommener Anrufe gibt `failure_route[FEHLER]` frei (Zähler je Call-ID).
- `rtpengine` (`RTPENGINE_ROLLE=standort`): Schnittstellen `lan` und `tunnel`.
- **Notbetrieb:** dispatcher prüft die Zentrale alle 5 s (OPTIONS über TCP im Tunnel), tot nach 2 Fehlschlägen.
  Dann vermittelt der Proxy selbst: Anmeldungen bekannter Geräte (htable `lokal`, Schlüssel Nummer + Quelle, gemerkt
  bei jeder 200 der Zentrale) mit höchstens 60 s, interne Anrufe an alle Geräte der Nummer am Standort (Medien direkt,
  ohne rtpengine), Notrufe über die Notrufleitung vor Ort mit Digest (`uac_auth`). Alles andere 503, fremde Nummer
  eines bekannten Geräts 403. Gespräche des Notbetriebs tragen `telrise-nb=<Prüfwert>` im Record-Route und bleiben im LAN.

## Merge von main und Einstellungen in der Oberfläche (17.12.)

`main` (25 Commits seit dem Abzweig, u. a. Einstellungen der Installation in der Oberfläche, Leitungen
Fritz!Box/TK-Anlage, Tab Einstellungen) ist per Merge-Commit übernommen. Konflikte nur in `CLAUDE.md` und
`tests/test_agent.py`; `agent.py`, `anlage_asterisk.py`, `waehlplan.py`, `static/dienste.js` mischten sich ohne
Konflikt und sind inhaltlich geprüft (Dienst `wg` in der Dienstliste des Agenten, Module starten nur neue Dienste
wie in main, Anmeldepausen je Art der Leitung auch für Leitungen am Proxy-Standort).

Regel „jede Einstellung in der Oberfläche“: `STANDORTE` und `WG_NETZ` laufen jetzt über denselben Weg wie die
übrigen Schlüssel der `.env` (`umgebung.py`, Agent-Auftrag `umgebung`):
- Agent: beide in `UMGEBUNG_ERLAUBT`; betroffene Dienste `STANDORTE` → kamailio, rtpengine, wg; `WG_NETZ` → web,
  kamailio, rtpengine, wg; Vorgabe `WG_NETZ=10.99.0`. Prüfung `agent.wg_netz_pruefen`: genau drei Oktette 0–255
  ohne führende Null, Netz `<x>.0/24` in 10.0.0.0/8, 172.16.0.0/12 oder 192.168.0.0/16. `STANDORTE`: `1` = an,
  leer oder `0` = aus (gespeichert leer).
- Nach dem Auftrag gilt `wg` ohne `STANDORTE=1` mit Exit 0 als in Ordnung (`Agent._laeuft_wie_gewollt`); sonst nahm
  der Agent jede Änderung zurück, die `wg` neu erzeugt. Mit `STANDORTE=1` muss `wg` laufen, sonst zurück.
- telrise (`umgebung.standort_fehler`): `WG_NETZ` ändern nur ohne gekoppelten Proxy (die Tunneladressen der
  gekoppelten Standorte lägen sonst im alten Netz) und nicht, wenn `HOST_IP` im Tunnelnetz läge (ebenso umgekehrt
  bei `HOST_IP`). Ausschalten mit gekoppelten Proxys nur nach Rückfrage (Notbetrieb an den Standorten); jede
  Änderung warnt vor abgebrochenen Gesprächen (kamailio, rtpengine).
- Oberfläche: Tab Einstellungen, Karte „Standorte“ (aus main, keine zweite Karte), Abschnitt „Standort-Proxys“ mit
  „Tunnel zu Standort-Proxys“ (aus/an) und „Tunnelnetz“, nur in der Installation (mit Agent; sonst verborgen). Die
  Tabelle zeigt bei Standorten mit Proxy Tunneladresse und letzten Abruf (`wg_ip`, `zuletzt` aus `/api/anlage`).
- Nebenbei behoben (Fehler aus main): Der Submit-Handler von `anlage.js` lauscht auch im Tab Einstellungen und
  behandelte die Formulare von `umgebung.js` (Server, E-Mail) mit (falscher PUT an `/api/anlage/server/…`, danach
  Ausnahme bei `showMsg`). Formulare mit Klasse `umgebung-form` überspringt er jetzt.
- `LAN_IP` im Stack des Standorts fällt nicht unter die Regel: Das Gerät hat keine Oberfläche, der Wert ist eine
  Überschreibung für Sonderfälle (Standard leer = Schnittstelle der Standardroute). Kommt es darauf an, gehört er in
  T2 in die Daten des Abrufs von der Zentrale.
- Tests: `tests/test_umgebung.py` (GET, Prüfung, Rückfrage, Auftrag mit `wg` an/aus, Ablehnung bei gekoppeltem Proxy,
  Rücknahme, wenn `wg` nicht startet), `tests/test_agent.py` (Liste, Prüfung, `_laeuft_wie_gewollt`),
  `tests/test_install_compose.py`. Karte nicht im Browser gesehen (die Testanlage hat keinen Agent).

## Nachbesserungen in Task 7 (aus der Prüfung von Task 6)

1. **`telrise-nb` fälschbar:** Der Wert ist jetzt ein Prüfwert (md5 aus Geheimnis und Call-ID, 16 Zeichen). Das Geheimnis
   erzeugt `entrypoint.sh` einmal im Datenordner (`db/nb_geheim`, 0600) und behält es über Neustarts, damit laufende
   Gespräche des Notbetriebs einen Neustart des Proxys überstehen. Ohne bzw. mit falschem Wert geht eine Folgeanfrage
   wie jede Anfrage aus dem LAN zur Zentrale; nur Anfragen aus dem LAN werden geprüft. Nachweis P10: LABs1 schickt
   außerhalb des Notbetriebs eine MESSAGE mit `Route: <sip:<Proxy>;lr;telrise-nb=1>` bzw. `telrise-nb=0123456789abcdef` an
   LABs3; LABs3 bekommt nichts. RED vorher: „Route mit telrise-nb=1 wirkt: LABs3 bekam die Nachricht (SIP/2.0 200 OK)“.
2. **Notruf von jedem LAN-Gerät im Notbetrieb** (Entscheidung des Koordinators): Fehlt der `lokal`-Eintrag (neuer Port,
   Neustart, fremde Nummer), geht ein INVITE an ein Notrufziel trotzdem an die Notrufleitung, Absender =
   `notruf["standard"]` (nie die Nummer aus dem From). Andere Ziele bleiben 503. Erreichbar nur über `VOM_LAN`, also
   nur aus dem LAN des Proxys, nie aus dem Tunnel oder von außen. Nachweis P7: neues Gerät (21, neuer Port) wählt
   `NOTRUF_TEST` mit eigener und mit fremder Nummer (41) → Attrappe sieht From 06181900, Echo; dasselbe Gerät wählt 41
   → 503. RED vorher: „Notruf ohne Eintrag (From 21): ended, Status 503“.
3. **Contact ohne spitze Klammern:** `route[CONTACT_URI]` nimmt ohne Klammern nur die URI bis zum ersten `;` (die
   Parameter gehören zur Kopfzeile). Gilt für `REGISTER_LAN` (Ablage nach der Antwort der Zentrale) und
   `NB_REGISTER`. P6 meldet LABs2 (ohne Klammern) im Notbetrieb neu an; `lokal_passt` verlangt jetzt genau
   `sip:<nr>@<ip>:<port>`. RED vorher: „lokal 'sip:41@172.30.83.20:35547;transport=udp|udp'“.
4. **`o:<ci>` doppelt abgezogen?** Nein. Geprüft mit Kamailio 5.8 aus dem Image (eigene Mini-Konfiguration mit
   `t_on_failure` und `t_relay`): Scheitert `t_relay` beim Senden (UDP „No route to host“, blackhole) oder beim
   Auflösen (DNS), gibt `t_relay` einen Fehler zurück, tm beendet die Transaktion, `failure_route` läuft nie (auch
   nicht nach 40 s). Fehler nach dem Senden (TCP-Verbindung, Zeitablauf) melden `t_relay` Erfolg und laufen nur über
   die failure_route. Keine Änderung, nur ein Kommentar an `RUF_ZURUECK`.
5. **BYE der Fritz!Box im Notruf:** P7 legt in der zweiten Runde von der Attrappe aus auf (`channel request hangup
   all`). Das BYE kommt beim Gerät mit To = eigene Adresse und eigenes Tag, From mit dem Tag der Gegenseite an
   (uac setzt den ersetzten From zurück), das Gerät antwortet 200, die Attrappe hat keinen Kanal mehr. War schon vor
   der Änderung grün (kein Fehler, nur fehlender Test).
6. P10 wartet jetzt bis 130 s, bis Asterisk wieder bei der Attrappe angemeldet ist (P7 löscht die Anmeldung; einzeln
   nach P7 fehlte das line-Kürzel).

## Nachbesserungen aus der Schlussprüfung (17.12.)

- **I1 `line` im To:** Asterisk 20.6 erkennt Leitungen an `line` zuerst im To, dann in der R-URI, ohne die Quelle zu
  prüfen. Kamailio entfernte `line` nur aus der R-URI. Ein angemeldetes Gerät, das das Kürzel kennt (am Standort steht
  es im Klartext in jeder Anfrage der Fritz!Box), kam mit `To: <…;line=<Kürzel>>` in den Kontext `von-leitung-<id>`
  (Anrufernummer frei wählbar, keine Geräteregeln). Das galt auch ohne Standorte und auch schon in `main`.
  `endpoint_identifier_order` hilft nicht: Der Erkenner für `line` ist ohne Namen registriert und steht in Asterisk
  20.6 immer vor der Liste (`pjsip show identifiers`: „name not specified“ zuerst). Die Einstellung steht deshalb
  wieder auf `ip` wie vor dem Branch, mit erklärendem Kommentar. **Behebung:** `route[GERAET_ADR]` lehnt neue Anfragen
  (ohne To-Tag) mit `line` im To mit `403 Parameter line nicht erlaubt` ab (Groß-/Kleinschreibung und `%xx` egal),
  außer bei Leitungen am Standort (`$var(leitung)`) und Anfragen von Asterisk selbst. Folgeanfragen ordnet Asterisk
  dem Dialog zu (die Fritz!Box wiederholt dort ihr Kürzel); ein gefälschtes Re-INVITE mit erfundenem To-Tag ergibt
  keinen Kanal (Asterisk: 481). Mit CME ist `kamailio.cfg` unverändert (`WITH_ASTERISK`).
  - Neue Abläufe: **A16** (ohne Standort): LABc ruft eine eigene Rufnummer mit `line`, `LINE` und `%6cine` im To,
    R-URI ohne; Ziel LABa darf nicht klingeln, kein Kanal `PJSIP/leitung-…`, Antwort 403; dazu das gefälschte
    Re-INVITE. **P15** (Standort): LABc (Zentrale) und LABs3 (über den Proxy) mit dem Kürzel der Fritz!Box im To →
    403, LABs1 klingelt nicht; danach klingelt ein echter Anruf der Fritz!Box-Attrappe weiter bei LABs1 (Echo).
    Kanäle über AMI (Kanal und Variable `LEITUNG`), das Kürzel ungekürzt aus `pjsip show aor` (die Spalte in
    `pjsip show contacts` ist gekürzt, beim Amt `line=yts` statt sieben Zeichen; P10 liest jetzt ebenfalls dort).
  - RED (Kamailio ohne die Prüfung, `endpoint_identifier_order=ip`): A16 „Kanal PJSIP/leitung-1-00000000
    (LEITUNG='1'): Gerät im Kontext von-leitung-1“, ebenso mit `OHNE_STANDORTE=1`; P15 „LABc: Kanal
    PJSIP/leitung-3-00000002 (LEITUNG='3'): Gerät im Kontext von-leitung-3“. GREEN: siehe „Tests“.
- **Nachtrag N1 (aus dem Re-Review):** Die To-Prüfung lehnte das CANCEL der Fritz!Box ab: Der Proxy baut es per tm ohne
  `X-Telrise-Leitung`, mit dem To des INVITE (Kürzel). Legte der Anrufer vor dem Annehmen auf, klingelte das Gerät weiter.
  CANCEL ist jetzt ausgenommen (es geht nur an eine bestehende Transaktion, `t_check_trans`). Ablauf **P16** (Fritz!Box
  legt vor dem Annehmen auf: LABs1 hört binnen 3 s auf, kein Kanal der Leitung, keine Ablehnung im Protokoll), RED:
  „LABs1 klingelt weiter … CANCEL mit Parameter line im To abgelehnt“. **A17** dasselbe für das Amt an der Zentrale
  (CANCEL direkt an Asterisk, ohne Kamailio): war auch vorher grün.
- **Nachtrag N2:** Zwei To-Köpfe verwirft schon der Parser von Kamailio („duplicate To header field“, keine Antwort),
  bevor das Skript läuft; eine Prüfung `$hdrc(To)` dort wäre nie erreicht. A16 prüft es: kein Klingeln, kein Kanal.
- **M2 Prüfwert-Geheimnis nicht in argv:** `NB_GEHEIM` wird nicht mehr per sed eingesetzt. Der Entrypoint schreibt
  `/run/kamailio/geheim_st` (umask 077, nur Hex-Zeichen aus `db/nb_geheim`, ohne Befehlszeile: `tr` liest die Datei
  über die Umleitung), Kamailio lädt es als htable `geheim` (db_text, wie `notruf_st`).
- **M3 `telrise-nb` in allen Route-Köpfen:** `NB_DIALOG` prüft `$(hdr(Route)[*])` statt nur den ersten Kopf. Kein eigener
  Ablauf mit doppeltem Record-Route (TCP-Notrufleitung); P7/P10 decken den bisherigen Weg ab.
- **M9:** Meldungen in `tests/test_db.py` nennen Stand 7; `standort_proxy.daten()` ohne unbenutzte Verbindung;
  `transport-tcp`/`-tls` entstehen nicht mehr nur für Leitungen am Proxy (Test in `tests/test_waehlplan.py`), lange
  Zeile in `waehlplan.py` geteilt.

## Tests

- Nach dem Merge von main (17.12.): `tests/run.sh` 51/51 ok, rc 0 (`test_kamailio_cfg`: CME-Ausgabe Zeichen für
  Zeichen gleich). Voller Lauf siehe „Voller Lauf“, dritter Lauf.
- Nach der Schlussprüfung (17.12.): `tests/run.sh` 50/50 ok, rc 0 (auch `test_kamailio_cfg`: CME-Ausgabe gleich).
  `los.sh P0 … P15 A1 A2 A6 A14 A15 A16 S1 S4 S12 E2 D1 D7` 28/28 ok, rc 0; dieselbe Auswahl ohne P mit
  `OHNE_STANDORTE=1` 12/12 ok, rc 0. A16: gefälschtes Re-INVITE → 481. Im laufenden Proxy geprüft: htable `geheim`
  enthält den Wert aus `db/nb_geheim`, er steht weder in `kamailio.cfg` noch in einer Befehlszeile (`/proc/*/cmdline`).
  Kein voller Lauf nach diesen Änderungen.
- Nach dem Nachtrag N1/N2: `tests/run.sh` 50/50 ok; `los.sh P16 A17 P0 P1 P7 P10 P15 A1 A16 S1` 10/10 ok, mit
  `OHNE_STANDORTE=1` `A17 A1 A16 S1` 4/4 ok, rc 0. Kein voller Lauf (steht vor dem Merge aus).
- `tests/run.sh`: 50/50 ok, rc 0.
- Gezielt nach den Nachbesserungen: `los.sh P6 P7 P8 P9 P10 P14` → alle ok, rc 0 (P6 Notbetrieb nach 11 s,
  P7 From 06181900, P9 nach 30 s wieder an der Zentrale, P14 „36 angelegt, 38 freigegeben, offen 0“).
- Voller Lauf `PROJEKT=anlagetest-st NETZ=172.30.82 STANDORT_NETZ=172.30.83 tests/anlage/los.sh`: siehe unten
  „Voller Lauf“.
- `kamailio -c` für die vier Varianten der Zentrale (mit/ohne `WITH_EXT`, mit/ohne `WITH_STANDORTE`) und den Proxy: ok.

### Voller Lauf

- Erster voller Lauf (17.12.): 120/121 ok, D9 FEHLER „LABa hört [] statt sich selbst“; `OHNE_EXT=1` 5/5,
  `OHNE_STANDORTE=1` 9/9; rc 1. Das ist das zweite Mal, dass D9 im vollen Lauf scheitert. Befund aus den Protokollen:
  Kamailio und rtpengine der Zentrale arbeiten richtig. rtpengine hat 151 Pakete des Geräts an die Gegenstelle
  (172.30.82.32:10126) weitergegeben, von dort kam kein einziges Paket zurück. Die Gegenstelle (Asterisk-Attrappe,
  vom Branch unberührt) hat also nach dem 200 nicht geechot. Der SIP-Ablauf (rtpengine `offer` statt `answer` beim 200
  aus `onreply_route[MANAGE]`, Spawn-Meldungen der Gegenstelle) war im gescheiterten und im erfolgreichen Lauf gleich.
  D9 einzeln: ok nach 37 s. Einordnung: sporadisch, ohne Bezug zum Standort-Proxy. Vermutlich hängt es an der Last
  der zusätzlichen Container im vollen Lauf; belegt ist das nicht. D9 schreibt jetzt bei einem Fehlschlag die Kanäle
  und den SIP-Verlauf der Gegenstelle in die Meldung.
- Zweiter voller Lauf (17.12.): 121/121 ok (D9 nach 37 s), dazu `OHNE_EXT=1` 5/5 und `OHNE_STANDORTE=1` 9/9, rc 0,
  zusammen 135 Abläufe.

- Dritter voller Lauf nach dem Merge von main (17.12., `PROJEKT=anlagetest-st NETZ=172.30.82 STANDORT_NETZ=172.30.83`):
  123/124 ok, D9 FEHLER „LABa hört [] statt sich selbst“; `OHNE_EXT=1` 5/5, `OHNE_STANDORTE=1` 11/11; rc 1.
  Gleiches Bild wie im ersten Lauf: rtpengine der Zentrale gab 152 Pakete an die Gegenstelle (172.30.82.32:12470)
  weiter, von dort kam keins zurück; die Kanäle der Gegenstelle standen auf `Up` in `Echo`. D9 einzeln danach: ok nach 37 s, rc 0.
  Damit ist D9 dreimal im vollen Lauf gescheitert und jedes Mal einzeln gelaufen; der Merge berührt den Weg nicht
  (Kamailio-Vorlage, rtpengine und Gegenstelle aus beiden Seiten unverändert).

## Abweichungen vom Entwurf

- Schnittstelle heißt `telrise-wg` statt `wg0` (auf Servern mit eigenem WireGuard gibt es oft schon `wg0`).
- `WG_NETZ` steht in der `.env` (Standard `10.99.0`), nicht im DB-Dokument `standorte`; gesetzt wird es wie
  `STANDORTE` im Tab Einstellungen, Karte „Standorte“ (über den Agent, siehe Merge von main).
- Notrufziele nur `110`/`112` (und `NOTRUF_TEST`), keine Schreibweisen `0110`/mit Vorwahl. Das ist dieselbe Regel wie
  im Kontext `notruf` der Zentrale (`_11[02]`).
- Absender im Notbetrieb: neben dem Absender je Anschluss gibt es `standard` (erste Rufnummer der Notrufleitung) für
  Geräte von Anschlüssen anderer Standorte und für Notrufe ohne gemerkte Anmeldung.
- Notruf im Notbetrieb auch ohne bekannte Quelle (Entwurf: nur bekannte Geräte), siehe Nachbesserung 2.
- Kein `save()` am Proxy: `lokal` merkt sich nur das anmeldende Gerät (die Antwort der Zentrale nennt alle Kontakte
  der Nummer, auch solche an der Zentrale).
- Kürzel der Fritz!Box im Contact = `line`-Wert von Asterisk (Asterisk erkennt die Leitung zuerst am `line` im To).
- Statt `X-Telrise-Standort` vom Proxy erkennt die Zentrale den Standort an der Tunneladresse (htable `standort`) und
  das Gerät an `X-Telrise-Quelle`.
- `server_id` je Start zufällig (Proxy und Zentrale mit `ANLAGE=asterisk`): rtpengine hielt sonst Befehle nach einem
  Neustart von Kamailio für Wiederholungen (kein Ton).
- Mehr Abläufe als P1–P9: P0 (Tunnel), P10 (Fälschungen), P11 (Neustart der Zentrale), P12 (gleiche LAN-Adresse an
  zwei Standorten), P13 (Tunnel ohne Quelle), P14 (rtpengine des Proxys gibt frei).

## Grenzen

- Notruf im Notbetrieb hängt an der Notrufleitung des Standorts (Leitung vor Ort, UDP/TCP, kein TLS). Ohne sie: 503.
  Für Notrufe gelten keine Grenzen der Leitung (Minuten, Anzahl), wie an der Zentrale.
- Jedes Gerät im LAN des Proxys kann im Notbetrieb die Notrufziele wählen (wie ein analoges Telefon), mit der Nummer
  der Notrufleitung als Absender.
- Notbetrieb kennt nur Geräte, die seit dem letzten Leeren von `lokal` über die Zentrale angemeldet waren.
- `fr_timer` 3000 im Proxy gilt für alle Transaktionen, auch INVITEs ins LAN bis zur ersten vorläufigen Antwort
  (langsames Gerät oder Fritz!Box → 408 nach 3 s). Nötig, damit der Notbetrieb binnen 15 s erkannt wird.
- „Zentrale wieder erreichbar“ kann mehrfach im Protokoll stehen (einmal je Prozess).
- `htable.reload notruf` leert die Tabelle kurz vor dem Füllen: Ein Notruf genau in dem Augenblick findet keinen Weg
  (nur bei einer Änderung der Notrufleitung).
- Wird das Geheimnis `db/nb_geheim` gelöscht, enden Folgeanfragen laufender Gespräche des Notbetriebs bei der Zentrale.
- Late Offer am Proxy (INVITE ohne SDP) ist gebaut, aber ohne Ablauf.
- Startet `wg` am Standort neu, wechselt sein UDP-Port einmal; bis zum ersten Paket des Standorts (Handshake beim
  Start) erreicht die Zentrale ihn nicht.

## Offen für T2/T3

- Aus der Schlussprüfung, nicht behoben: **M1** Leitung nicht an den Standort gebunden (Zentrale prüft nicht, ob
  `X-Telrise-Leitung`/Kürzel zu diesem Standort gehört; htable Leitung → Standort). **M4** `wg` löscht `telrise-wg` beim
  Anhalten: jedes Neuerzeugen des Dienstes schickt alle Standorte für 10–70 s in den Notbetrieb. **M5** kein
  Forwarding-Verbot zwischen `telrise-wg` und dem LAN an beiden Enden (siehe auch T2 unten). **M6** `standort_abruf.py`
  erzwingt kein HTTPS (Token und Kennwort der Notrufleitung bei `http://` im Klartext). **M7** Dienst `wg` sieht das
  ganze Volume `softphone` (`flexisip-passwd`, `tls/`, `zentrale/`). **M8** kein Limit für 401 am Abruf (Token 256
  Bit, Ratenbegrenzung nur über Traefik).
- Alte Lücke (bestand schon vor dem Branch, auch `main`, nicht über Kamailio): Der Asterisk-Port 5080 ist an
  `HOST_IP` veröffentlicht. Wer ihn erreicht und ein Leitungskürzel kennt, wird an `line` als Leitung erkannt (in der
  Testanlage von `fremd` aus geprüft: 180 statt 401). Kamailio kann das nicht abfangen. Abhilfe für T2: `acl` je
  Endpunkt der Leitung (nur die Adresse des Providers bzw. Kamailio für Leitungen am Standort) oder Asterisk nur im
  Docker-Netz.

- Nebenbefund (auch in main, nicht Teil von T1): Bei Anrufen von draußen (`FROM_EXT`, `rtpengine_offer` in der
  Anfrage) schickt `onreply_route[MANAGE]` beim 200 ein zweites `offer` statt `answer` an rtpengine
  (`rtpengine_manage()` ohne Parameter). Der Ton läuft trotzdem (D1–D10 grün). Prüfen, ob dort ausdrücklich
  `rtpengine_answer` hingehört. Mit dem sporadischen D9 hängt es nicht zusammen (siehe unten).
- Sporadisches D9 (17.12. behoben, nur Testattrappe): Asterisk der Anlage schickt nach dem Annehmen das erste
  RTP-Paket mit eigener SSRC und Folgenummer, danach kommen die Pakete des Geräts. Traf dieses Paket bei der
  Gegenstelle ein, bevor deren Brücke stand (Dial wartet noch), lieferte die Umrechnung alaw → slin an ihrem Kanal
  (der Local-Kanal des Originate sprach slin) nach dem SSRC-Wechsel nur Null-Frames; Echo bekam nichts, schickte
  nichts (Receive 150, Transmit 0). Belegt mit Frame-Dump (`Control SRCCHANGE`, dann nur `Null Frame`) und einer
  erzwungenen Nachstellung (Paket fremd plus 0,3 s Vorlauf: ohne Abhilfe 2/2 rot, mit 3/3 grün). Abhilfe:
  Originate der Gegenstelle mit `Codecs: alaw` (keine Umrechnung). Neuer Ablauf D10 stellt den Fall gezielt nach.
  Nicht geklärt ist, welche Bedingung in Asterisk 20.6 die Frames verwirft. Ob ein echter Asterisk, der Anrufe der
  Anlage über eine Umrechnung annimmt, ebenso stumm bleiben kann, ist ungeprüft (Anlage und Kamailio unverändert).
- T2: Kopplung über die Oberfläche (Karte „Standorte“, Kopplungscode, `install.sh --standort`), `STANDORTE` beim
  ersten Koppeln selbst einschalten (der Schalter steht seit dem Merge in der Karte), Statusseite je Standort, Mail
  bei Ausfall, eigenes Image `telrise-wg` (braucht Workflow-Änderung).
- T2: `wg` zwischen `ip link add` und erstem `syncconf` beendet → fremd wirkendes `telrise-wg`, Neustartschleife; Zugriff
  aus `telrise-wg` ins LAN der Zentrale nicht gesperrt (Härtung).
- T3: echte Fritz!Box im Notbetrieb (nimmt sie ein INVITE mit Digest an, wenn die Anmeldung von Asterisk abgelaufen
  ist? sonst `uac_reg` im Proxy), echte Telefone (Gigaset) über den Tunnel, TCP zur Notrufleitung, Name statt IP für
  die Notrufleitung, `fr_timer` an echten Geräten beobachten.
- **Firewall:** An der Zentrale muss UDP 51820 von außen offen sein (Portweiterleitung am Router), am Standort reicht
  ausgehend UDP. Ohne Weiterleitung steht der Tunnel nie.
- CME-Stack: dasselbe Cookie-Problem von rtpengine nach einem Neustart von Kamailio allein besteht dort weiter
  (`server_id` nur mit `ANLAGE=asterisk` geändert; CME-Änderung braucht eine Entscheidung).
- Notruf an Quelle mit Port gebunden war die Ursache für Nachbesserung 2; für interne Anrufe im Notbetrieb gilt das
  weiter (neues Gerät, neuer Port → 503 bis zur nächsten Anmeldung über die Zentrale).
