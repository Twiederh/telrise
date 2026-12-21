# Entwurf: Standort-Proxy (Teilprojekt 4)

Stand 16.12.2026. Grundlage: Gesamtentwurf `2026-12-12-eigenstaendige-anlage-design.md` (Abschnitte 3, 4.5, 6, 7, 10, 11),
Installation `2026-12-16-installation-design.md` (B1–B4, fertig). Freigegeben von Max am 16.12. („passt, x86 zuerst“).

## 1. Ziel und Zweck

Eine Zentrale ohne CME (`ANLAGE=asterisk`) läuft in der Cloud. An einem Standort ohne eigenen Server stehen
Tischtelefone (Gigaset, Cisco), eventuell eine Fritz!Box oder TK-Anlage. Ein kleiner **Standort-Proxy** vor Ort
verbindet sie über WireGuard mit der Zentrale. Für den Kunden fühlt sich das wie eine Anlage im Haus an, inklusive
Notruf.

Teilprojekt 4 ist fertig (Gesamtentwurf 11.4), wenn Gigaset und Fritz!Box über den Tunnel laufen und bei
Internetausfall interne Anrufe sowie der Notrufweg zur Fritz!Box gehen. Geprüft mit einer Testnummer, nie mit 110/112.

## 2. Ziele, Nicht-Ziele, Anti-Ziele

**Ziele**
- Kopplung mit einem Befehl: telrise zeigt `curl …/install.sh | sudo bash -s -- --standort <Code>`, Code einmalig, 30 min.
- Geräte vor Ort melden sich mit ihren gewohnten Zugangsdaten am Proxy an. Alle Leistungsmerkmale (Halten, `*8`,
  Voicemail, Menüs, Konferenzen, Aufzeichnung) funktionieren wie bei direkter Anmeldung an der Zentrale.
- Fritz!Box/TK-Anlage vor Ort ist eine normale Leitung der Zentrale („am Standort“), Asterisk erreicht sie über den Proxy.
- Ohne Tunnel: interne Anrufe zwischen Geräten desselben Standorts; 110/112 direkt an die Notrufleitung vor Ort.
- Tab Einrichtung und Karte „Standorte“ zeigen Tunnel, Geräte, Notrufleitung je Standort.

**Nicht-Ziele (v1)**
- ARM (Raspberry Pi). Erst x86-64, ARM später (braucht Workflow-Änderung).
- Updates des Proxys aus der Zentrale per Knopf. v1: derselbe Befehl erneut ausführen = Reparatur und Update auf
  die Version der Zentrale.
- Medien vor Ort im Normalbetrieb: Jeder Anruf läuft über Asterisk in der Zentrale (Gesamtentwurf 4.1), also auch
  die Medien. Nur im Notbetrieb sprechen Geräte vor Ort direkt miteinander.
- Externe Anrufe ohne Tunnel (außer 110/112), Voicemail/Menüs ohne Tunnel.
- Apps über den Proxy. Apps melden sich weiter direkt (TLS) an der Zentrale an; der Proxy ist für Telefone und
  Anlagen im LAN.
- Redundanz (Teilprojekt 5), Zeugenrolle des Proxys.
- Betriebsart mit CME: unverändert. `ANLAGE=cme` erzeugt dieselbe `kamailio.cfg` Zeichen für Zeichen
  (`tests/test_kamailio_cfg.py`). `ANLAGE=asterisk` ohne Standorte: gleiches Verhalten (alle bisherigen Abläufe der
  Testanlage grün), die erzeugte Datei darf sich ändern, weil die Erkennung der Geräte (5.1) an vielen Stellen
  umgestellt wird. **[Entscheidung Claude nach Prüfung, 16.12.]**

**Anti-Ziele** (wäre ein Fehlschlag, auch wenn es technisch geht)
- Kennwörter der Geräte liegen auf dem Proxy.
- Der Tunnel öffnet der Zentrale den Weg in das LAN des Kunden oder umgekehrt (nur die SIP- und RTP-Ports der
  Dienste, keine Weiterleitung von Netzen).
- Notruf hängt im Notbetrieb vom Tunnel ab.
- Ein Gerät am Standort kann mehr als direkt an der Zentrale (Nummer fälschen, fremde Gespräche übernehmen).

## 3. Ansätze

| Ansatz | Vorteil | Nachteil |
|---|---|---|
| **A: Kamailio als Edge-Proxy mit Path (RFC 3327), gewählt** | Zentrale prüft Anmeldung wie bisher, Proxy hat keine Kennwörter; Standardaufbau | Zentrale muss Path, mehrere Geräte hinter einer Tunnel-Adresse und eine dritte rtpengine-Schnittstelle können |
| B: Proxy prüft Kennwörter selbst (HA1 über den Tunnel) | Notbetrieb kann Anmeldungen neu prüfen | Kennwörter vor Ort (Anti-Ziel), Zentrale muss dem Proxy blind vertrauen |
| C: Volle Anlage (Asterisk) am Standort | Notbetrieb mit allen Merkmalen | Doppelter Betrieb, Abgleich von Wählplan und Daten, weit über v1 |
| D: Nur WireGuard, Telefone melden sich durch den Tunnel direkt an der Zentrale an (Netz-zu-Netz) | Kein Proxy-Kamailio | Router des Kunden braucht Routen, kein Notbetrieb, Tunnel öffnet LAN (Anti-Ziel) |

Gewählt A. Im Gespräch mit Max (16.12.) war noch B beschrieben („Kennwörter kommen über den Tunnel“); beim
Lesen des Codes ersetzt durch A, weil der Proxy damit keine Kennwörter braucht und der Notbetrieb trotzdem geht
(siehe 5.4). **[Entscheidung Claude, Max kann widersprechen]**

## 4. Aufbau

```
 Zentrale (Cloud, Host-Netz)                          Standort (LAN des Kunden)
 ┌──────────────────────────────┐   WireGuard UDP 51820  ┌──────────────────────────────┐
 │ telrise-wg 10.99.0.1 (Dienst wg) │◄──────────────────────►│ telrise-wg 10.99.0.<n> (Dienst wg)│
 │ Kamailio  HOST_IP, 10.99.0.1 │                        │ Kamailio  LAN-IP, 10.99.0.<n>│◄── Gigaset, Telefone
 │ rtpengine int/ext/tunnel     │                        │ rtpengine lan/tunnel         │◄── Fritz!Box
 │ Asterisk, telrise, …         │                        └──────────────────────────────┘
 └──────────────────────────────┘
```

- **Keine Einstellung von Hand (Vorgabe Max, 16.12.):** Alles, was ein Betreiber einstellt, geht in der
  Oberfläche; niemand muss eine `.env` bearbeiten. `STANDORTE` setzt telrise selbst über den Agent beim ersten
  Proxy, `WG_NETZ` steht in der Karte „Standorte“ (änderbar nur, solange kein Standort gekoppelt ist; telrise setzt
  es über den Agent), WireGuard-Port, Zentrale-Adresse und Notrufdaten kommen auf dem Proxy aus Kopplung und Abruf.
  Umgebungsvariablen nur noch für Testhilfen (`NOTRUF_TEST`) und Interna (Tokens, Images).
- **Tunnelnetz** `WG_NETZ` (Standard `10.99.0`, /24): Zentrale `.1`, Standorte ab `.2`. Je Standort ein Peer,
  `AllowedIPs` nur die Tunneladresse des Gegenübers (`/32`), keine Netze dahinter.
- **Dienst `wg`** in beiden Stacks: läuft aus dem Kamailio-Image (`wireguard-tools` und `iproute2` kommen dazu, kein
  neues Image, keine Workflow-Änderung), `network_mode: host`, `cap_add: NET_ADMIN`. Legt `telrise-wg` an (nicht `wg0`: im Host-Netz kann ein eigenes VPN des Betreibers so heißen; ein fremdes `telrise-wg` fasst der Dienst nicht an), liest seine
  Konfiguration aus einem Volume und übernimmt Änderungen alle 10 s per `wg syncconf` (wie Kamailio seine Tabellen).
- **Zentrale ohne Standorte** startet `wg` nicht und ändert an Kamailio und rtpengine nichts. Der erste Standort
  schaltet über den Agent `STANDORTE=1` ein (wie `SIP_GW_NAME` nach dem Zertifikat): `wg` startet, Kamailio und
  rtpengine werden mit der Tunnel-Adresse neu erzeugt. Ihre Entrypoints warten bis 30 s auf `telrise-wg`.
- **Proxy-Stack** (`installation/docker-compose.standort.yml`, Projekt `telrise-standort`, Container
  `telrise-standort-*`): nur `wg`, `kamailio` (`KAMAILIO_ROLLE=standort`), `rtpengine`. Kein telrise, keine Datenbank,
  kein Agent.

## 5. Telefonie

### 5.1 Anmeldung (Edge-Proxy mit Path)
- Eigene Vorlage `kamailio/standort.cfg.template`; `entrypoint.sh` wählt sie bei `KAMAILIO_ROLLE=standort`. Die große
  Vorlage der Zentrale bekommt nur einen neuen Zweig `#!ifdef WITH_STANDORTE` (innerhalb `WITH_ASTERISK`).
- Proxy: nimmt REGISTER aus dem LAN auf UDP/TCP 5060 an, fügt `Path` mit `received` hinzu, reicht durch den Tunnel an
  die Zentrale weiter. Antworten (401 und 200) gehen unverändert zurück. Bei 200 speichert der Proxy die Anmeldung
  zusätzlich in seiner eigenen Tabelle (für den Notbetrieb, 5.4).
- Zentrale: Anfragen von einer Tunnel-Adresse kommen von einem Standort (WireGuard garantiert die Quelle). Die
  Zentrale prüft den Digest wie bisher (gleicher Realm, gleiche Kennwörter), speichert mit Path und merkt sich den
  Standort des Kontakts. **Geräteadresse:** Alle Stellen, die heute ein Gerät an `$si`/`$sp` erkennen, nehmen eine
  einmal am Anfang berechnete Geräteadresse: bei Anfragen aus dem Tunnel die echte Adresse des Geräts (`received`,
  vom Proxy als Parameter im Path bzw. als Kopfzeile `X-Telrise-Quelle` mitgegeben, nur aus dem Tunnel beachtet), sonst
  `$si:$sp`. Betroffen (Stand der Prüfung): `adr` (kamailio.cfg.template ~450, ~801), Bereinigung „gleiche private
  Adresse“ (~491; Tunneladressen dürfen dort nie als Gerät gelten, sonst löscht eine Anmeldung die der anderen Geräte
  des Standorts), `halt` (~362), `pc_keep` (~721, ~732), `xo`-Vergleiche (~258, ~350, ~404), `X-Telrise-Source` an
  telrise (~523). Ohne Standorte ist die Geräteadresse immer `$si:$sp`, das Verhalten bleibt gleich.
- **Domain:** Telefone am Standort bekommen als Server (Registrar/Proxy) die LAN-Adresse des Proxys; Domain und Realm
  bleiben `SIP_DOMAIN` der Zentrale (die Kopplung zeigt sie an). Der Proxy schreibt To und R-URI nicht um. An der
  Konfiguration eines Telefons ändert sich beim Umzug an den Proxy nur die Serveradresse.
- Telefone vor Ort sind `art=telefon` wie bisher. Apps über den Proxy sind nicht vorgesehen (Nicht-Ziel); kommt eine
  App trotzdem so, gilt sie wie ein Telefon ohne Push.
- fail2ban der Zentrale sperrt nie Tunnel-Adressen (sonst sperrt ein falsch eingestelltes Telefon den ganzen Standort).
  Der Proxy hat kein fail2ban; das LAN gilt als vertrauenswürdig wie heute bei der Zentrale im LAN.

### 5.2 Anrufe und Medien
- Zentrale → Gerät: `lookup` liefert Path, Anfrage geht über den Proxy, der leitet an `received` weiter.
- Gerät → Zentrale: Proxy leitet alles Unbekannte (kein Notbetrieb) an die Zentrale (`Record-Route` beidseitig).
- Medien: Proxy-rtpengine zwischen `lan` (LAN-IP) und `tunnel` (10.99.0.n); Zentrale-rtpengine bekommt die dritte
  Schnittstelle `tunnel` (10.99.0.1) und vermittelt zwischen `tunnel` und `int` (Asterisk). Keine Verschlüsselung im
  LAN (wie heute für Telefone im LAN), im Tunnel verschlüsselt WireGuard.
- Notrufleitung und Leitungen eines Standorts werden wie bisher über den Standort des Anschlusses gewählt
  (Tabelle `anschluss.standort`); der Anmeldeweg ändert daran nichts. Hinweis auf der Statusseite, wenn ein Gerät
  über einen anderen Standort angemeldet ist als sein Anschluss. **[Entscheidung Claude]**

### 5.3 Fritz!Box und TK-Anlage vor Ort
- Eine Leitung mit `standort` = Standort mit Proxy geht über den Proxy. **Weg hinaus:** Der Endpunkt und die
  Registrierung der Leitung in Asterisk bekommen `outbound_proxy=sip:<HOST_IP>:5060;lr;telrise-st=<standort>;telrise-ln=<leitung>`.
  Die Parameter stehen damit in der Route-Kopfzeile jeder Anfrage, auch bei REGISTER und Qualify-OPTIONS, für die
  PJSIP keine eigenen Kopfzeilen kennt. Kamailio leitet nach `telrise-st` durch den Tunnel an den Proxy (nur bei Anfragen
  von Asterisk beachtet), der Proxy an die R-URI (Host:Port der Leitung im LAN). So stören gleiche LAN-Adressen an
  mehreren Standorten nicht (jede Fritz!Box hat ab Werk 192.168.178.1).
- **Weg herein:** Der Proxy schreibt den Contact der Anmeldung auf seine LAN-Adresse um (Alias), damit Anrufe der
  Fritz!Box zu ihm kommen, und gibt sie durch den Tunnel mit der Leitungs-ID an die Zentrale. Asterisk ordnet heute
  nur nach IP zu (`endpoint_identifier_order=ip`, `[kamailio] match=HOST_IP`, je Leitung `match=<host>`). Für
  Leitungen am Standort muss die Zentrale-Kamailio die Anfrage so an Asterisk geben, dass genau der Endpunkt
  `leitung-<id>` greift und nie `kamailio` (sonst Kontext `von-geraet` mit Rechten eines Geräts). Vorschlag: eine
  eigene Absenderadresse je Standort (Kamailio sendet von der Tunneladresse der Zentrale bzw. einem eigenen Port) plus
  `match_header` je Leitung; der Bau prüft, was Asterisk 20.6 eindeutig zuordnet. Pflicht-Test: P5 prüft den Kontext
  `von-leitung-<id>`, ein gefälschter Leitungs-Hinweis von einem Gerät landet nie dort. Das bisherige
  `match=<host>` entfällt für Leitungen am Standort.
- Medien: Fritz!Box ↔ Proxy-rtpengine (`lan`/`tunnel`) ↔ Zentrale-rtpengine (`tunnel`/`int`) ↔ Asterisk.
- Leitungen am Standort mit `transport=tls` über den Proxy: nicht in v1 (Proxy spricht UDP/TCP ins LAN).

### 5.4 Notbetrieb (Tunnel tot)
- Proxy prüft die Zentrale per OPTIONS alle 5 s (Modul `dispatcher`, Probing). Nach 2 Fehlschlägen (≈10 s) gilt der
  Tunnel als tot, nach der ersten Antwort wieder als gesund. Wechsel stehen im Protokoll.
- Tunnel tot:
  - REGISTER: Proxy antwortet selbst 200 für Geräte, deren Kontakt (Adresse, AOR) er schon kennt, und hält ihn
    aktuell, immer mit `Expires` höchstens 60 s. So meldet sich jedes Gerät nach dem Ende des Notbetriebs binnen einer
    Minute wieder über die Zentrale an (P9). Unbekannte bekommen 503. **Keine Digest-Prüfung**: Er erkennt das Gerät an Quelle und AOR einer früher
    von der Zentrale bestätigten Anmeldung.
  - INVITE von einem bekannten Gerät (Quelle passt zu einem gespeicherten Kontakt, From-Benutzer = dessen AOR) an
    eine interne Nummer, die vor Ort angemeldet ist: direkt an alle Kontakte dieser Nummer, ohne rtpengine.
  - 110/112 (auch `0110`, `0112`, mit Vorwahl wie in `notruf`): an die Notrufleitung des Standorts, wenn sie eine
    Leitung vor Ort ist. Der Proxy authentifiziert das INVITE mit deren Zugangsdaten (Modul `uac`, `uac_auth`).
    Absender und Ziel rechnet **die Zentrale** vorher aus und liefert sie im Abruf (6.3) fertig je Anschluss, im
    Format der Notrufleitung (`e164()`/`format` aus `waehlplan.py`), damit es keine dritte Fassung der Nummernregeln
    gibt. Ohne solche Leitung: 503 (Ton am Gerät).
  - Alles andere: 503.
- Zugangsdaten der Notrufleitung und die Nummernformate kennt der Proxy aus dem Abruf (6.3). Sie liegen auf dem Proxy
  nur im Speicher und in einer Datei mit 0600 im Volume. **Die Zugangsdaten einer Fritz!Box-Leitung sind kein
  Geräte-Kennwort**; das Anti-Ziel betrifft die Geräte.
- Offen für den echten Test: Nimmt die Fritz!Box ein INVITE mit gültigem Digest an, wenn die Anmeldung von Asterisk
  abgelaufen ist? Wenn nicht, meldet sich der Proxy im Notbetrieb selbst mit diesen Daten an (`uac_reg`). Die
  Testanlage simuliert beides.

## 6. Kopplung und Verwaltung

### 6.1 In telrise (nur `ANLAGE=asterisk`, nur mit Agent)
- Tabelle `standort` bekommt `proxy` (0/1), `wg_ip`, `wg_pub`, `token_hash`, `gekoppelt` (Zeit), `zuletzt` (Zeit).
- Karte **„Standorte“** im Tab Anlage (vorhandene Standorte, Spalte „Proxy“): Knopf „Standort-Proxy hinzufügen“
  erzeugt Kopplungscode (zufällig, 128 Bit, nur sha256 gespeichert, einmalig, 30 min) und zeigt den Befehl.
  „Entkoppeln“ entfernt Peer und Token sofort.
- Voraussetzungen: Zertifikat (öffentlicher Name), Agent. Sonst erklärt die Karte, was fehlt.
- Erster Proxy: telrise lässt den Agent `STANDORTE=1` setzen und `wg`, `kamailio`, `rtpengine` neu erzeugen
  (neuer Auftrag `standorte`, nimmt nur diesen Schlüssel). Zentrale-Schlüsselpaar für WireGuard erzeugt `wg` beim
  ersten Start in seinem Volume, telrise liest den öffentlichen Schlüssel.
- telrise schreibt die Peer-Liste (`wg/peers.conf`, atomar) in das gemeinsame Volume; `wg` übernimmt sie.

### 6.2 `install.sh --standort <Code>` (gleiches Skript, eigener Zweig)
1. Prüfungen wie B1 (System, Docker, Ports UDP/TCP 5060 und RTP frei), Ziel `/opt/telrise-standort`.
2. WireGuard-Schlüssel lokal erzeugen (der private bleibt auf dem Gerät).
3. `POST https://<Zentrale>/client/v1/standort/koppeln` mit Code und öffentlichem Schlüssel; Antwort: Tunneladresse,
   öffentlicher Schlüssel und Endpunkt der Zentrale (`<SIP_GW_NAME>:51820`), `IMAGE_TAG`, Standort-Token (für 6.3).
   Code falsch/abgelaufen/benutzt: Abbruch mit Meldung, nichts installiert.
4. `.env` und Compose schreiben, Images ziehen (gleiche Prüfung wie B1), `up -d`, warten bis der Tunnel steht
   (Ping 10.99.0.1, OPTIONS an die Zentrale), am Ende Adresse für die Telefone ausgeben.
- Die Zentrale-Adresse steht im Befehl (`--zentrale https://…`), die Kopplung geht immer über HTTPS (öffentliche
  `/client/v1/`, Traefik, Ratenbegrenzung wie B2).
- Zweiter Lauf mit `--standort` ohne Code: Reparatur und Update auf den `IMAGE_TAG`, den die Zentrale beim Abruf
  nennt; Schlüssel und Tunneladresse bleiben.

### 6.3 Laufender Abgleich
- Der Proxy ruft alle 60 s `GET https://<Zentrale>/client/v1/standort/daten` mit `Authorization: Bearer <Token>` ab:
  Notrufleitung (Host, Port, Transport, Benutzer, Kennwort), je Anschluss des Standorts die fertige Absendernummer
  und die fertigen Ziele für 110 und 112 im Format dieser Leitung, `SIP_DOMAIN`, `IMAGE_TAG`. Abruf scheitert → letzte
  Daten bleiben. Abruf meldet zugleich „lebt“ (`zuletzt`).
- Der Abruf läuft im Dienst `wg` (kleines Python-Skript, steht im Kamailio-Image), schreibt eine htable-Datei für
  Kamailio.

### 6.4 Statusseite
- Tab Einrichtung: je Standort mit Proxy eine Zeile: Tunnel (letzter WireGuard-Handshake < 3 min), Abruf
  (`zuletzt` < 3 min), Anzahl angemeldeter Geräte über diesen Proxy, Notrufleitung vor Ort ja/nein (ohne: Warnung
  „Bei Internetausfall kein Notruf“).
- Ausfall eines Tunnels > 10 min: Mail an „Meldung an“ wie bei B4.

## 7. Sicherheit
- Kopplungscode einmalig, 30 min, nur Hash gespeichert, Ratenbegrenzung des Routers `/client/v1/`.
- Standort-Token 256 Bit, nur Hash in der DB, Entkoppeln widerruft ihn und den Peer.
- Kamailio der Zentrale nimmt Anfragen ohne Digest nur von Asterisk (wie bisher); Tunnel-Adressen sind keine
  Vertrauensstellung für Anfragen von Geräten (Digest wie bisher). Nur `X-Telrise-Standort` und Path von Tunnel-Adressen
  werden beachtet. Path von Geräten außerhalb des Tunnels: abgelehnt.
- WireGuard: `AllowedIPs` je Peer `/32`; die Zentrale leitet zwischen Standorten nicht weiter (`wg` setzt eine
  nftables-Regel gegen Forwarding auf `telrise-wg`).
- Im Notbetrieb nur interne Nummern und Notruf; ein Angreifer im LAN kann höchstens, was er heute an einer Zentrale
  im LAN auch kann.

## 8. Teile und Reihenfolge

| Teil | Inhalt | fertig, wenn |
|---|---|---|
| T1 | Proxy-Vorlage, `wg`-Dienst, Zentrale `WITH_STANDORTE`, rtpengine `tunnel`, Fritz!Box über den Proxy, Notbetrieb | Testanlage mit zweitem Standort: Abläufe P1–P9 grün, alle bisherigen Abläufe grün, `tests/run.sh` grün, CME-Ausgabe unverändert |
| T2 | Kopplung (Karte, API, `install.sh --standort`, Abruf, Agent-Auftrag `standorte`), Statusseite, Mail | `tests/installation/los.sh`: zweiter „leerer Server“ als Standort gekoppelt, Telefon am Standort ruft Telefon an der Zentrale an, Tunnel weg → interner Anruf vor Ort geht |
| T3 | Echter Test | Gigaset und Fritz!Box (falls vorhanden) über den Tunnel an der Testanlage 192.168.20.111; Notbetrieb mit Testnummer statt 110 |

### 8.1 Abläufe der Testanlage (T1)
Zweiter Standort im Test-Compose: eigenes Netz `standort` (LAN), Netzwerkraum `standort-netz` mit Proxy-Kamailio,
-rtpengine, `wg`; Test-Telefone im LAN des Standorts; Fritz!Box-Attrappe (Asterisk, verlangt Anmeldung und Digest
für INVITE, wie `tests/anlage/amt/`).
- P1 Telefon am Standort meldet sich an, falsches Kennwort → 401 (von der Zentrale), richtiges → angemeldet, Zentrale
  sieht Standort.
- P2 Anruf Standort → Zentrale-Telefon und zurück, Ton in beide Richtungen (Pegel wie bisher gemessen).
- P3 Halten am Standort, `*8` an der Zentrale holt es; Übernehmen per Replaces.
- P4 Zwei Telefone am Standort, gleiche Nummer: beide klingeln, eines nimmt an (keine Verwechslung hinter einer Adresse).
- P5 Fritz!Box-Leitung am Standort: angemeldet, Anruf von draußen kommt an, Anruf nach draußen geht, Ton.
- P6 Tunnel weg: nach ≤ 15 s Notbetrieb; interner Anruf zwischen zwei Telefonen am Standort mit Ton.
- P7 Tunnel weg: Testnummer statt 110 (Test-Hook `NOTRUF_TEST=<Nummer>` nur in der Testanlage) geht an die
  Fritz!Box-Attrappe mit Digest; echte 110/112 im Test nie gewählt.
- P8 Tunnel weg: Anruf nach draußen und an die Zentrale → 503; unbekanntes Gerät → 503; gefälschter From → 403.
- P9 Tunnel wieder da: binnen 70 s laufen die Anmeldungen wieder über die Zentrale, Anruf an die Zentrale geht.
- Dazu: Path/`X-Telrise-Standort` von einem Gerät außerhalb des Tunnels gefälscht → wirkungslos.

## 9. Was dem Bau überlassen bleibt
Namen der htables und Routen, genaue Kamailio-Module (Vorschlag: `path`, `dispatcher`, `uac`, `nathelper`), Aufbau
des Abruf-Skripts, Form der Karte, ob `wg` eine eigene kleine Einstiegsdatei im Kamailio-Image bekommt, Zeitwerte
im Rahmen der genannten.

## 10. Offen nach v1
ARM-Images; Updates des Proxys per Knopf; Leitungen mit TLS über den Proxy; Apps über den Proxy; Proxy als Zeuge
(Teilprojekt 5); IPv6 im Tunnel; echte Fritz!Box-Eigenheiten (6.4 Notbetrieb-Anmeldung).
