# Rand-Proxy und doppelte Zentrale – Entwurf

Stand 18.12.2026. Gilt nur für `ANLAGE=asterisk`. Mit CME ändert sich nichts (`kamailio.cfg` Zeichen für Zeichen gleich).

## 1. Absicht

Max will die Anlage so aufteilen:

- **Rand-Proxy** auf einem gemieteten virtuellen Server mit fester IP: Dort hängen der SIP-Provider, die Softphones
  (damit sie auch gehen, wenn das interne Netz weg ist), Anrufe an Adressen (`name@domain`) und später die
  XMPP-Federation.
- **Zentrale** intern: Tischtelefone und Fritz!Box hängen an ihr. Sie kann doppelt ausgelegt sein.
- Ziel wie bei redundanten Cisco CUBE: Fällt eine Zentrale aus, laufen Anmeldungen und möglichst die Gespräche weiter.

Warum: Die Außenseite (Provider, Apps, Adressen) soll nicht vom internen Netz und nicht von einem einzelnen Server
abhängen. Der Provider sieht nur noch eine feste Adresse, egal welche Zentrale gerade arbeitet.

Das sind drei Vorhaben, in dieser Reihenfolge:

| Teil | Inhalt | Ergebnis für sich |
|---|---|---|
| R1 | Rand-Proxy vor einer Zentrale | Provider, Apps, Adressen und `/client/v1` laufen über die feste IP; Apps telefonieren im Notbetrieb weiter |
| R2 | Zweite Zentrale, Umschalten mit Zeugen | Fällt die aktive Zentrale aus, übernimmt die Reserve; Anmeldungen bleiben |
| R3 | Erhalt laufender Gespräche | nur, was ohne Asterisk geht (siehe 7) |

Dieser Entwurf legt R1 fest und skizziert R2 und R3 so weit, dass R1 ihnen nicht im Weg steht.

## 2. Ziele, Nicht-Ziele, Anti-Ziele

**Ziele R1**
- Ein Rand-Proxy (Rolle `rand`) pro Installation. Provider-Leitungen, Apps (TLS 5061, TCP 5060, UDP 5067 wie heute
  `WITH_EXT`), Anrufe an und von Adressen und die HTTPS-Schnittstelle der Apps (`/client/v1/`) erreichen die
  Anlage nur über ihn.
- Die Zentrale baut den Tunnel von innen zum Rand auf (der Rand hat die feste IP). Sie braucht keine
  Portweiterleitung mehr, auch nicht für UDP 51820.
- **Notbetrieb am Rand:** Erreicht der Rand keine Zentrale, bleiben die Apps angemeldet und können
  - abgehend über den Provider telefonieren (Absender wie im Normalbetrieb),
  - 110/112 wählen,
  - von draußen angerufen werden (alle Apps der gerufenen Nummer klingeln, mit Push).
- Einrichtung wie beim Standort-Proxy: Code aus der Karte, ein Befehl auf dem gemieteten Server.

**Nicht-Ziele R1**
- XMPP-Federation (später; der Rand ist nur der Ort dafür).
- Tischtelefone am Rand. Die hängen an der Zentrale; Filialen bleiben beim Standort-Proxy (T1/T2), der unverändert
  weiter gilt.
- Interne Anrufe zwischen Apps im Notbetrieb über Gruppen, Menüs, Voicemail, Aufzeichnung (gibt es nur in Asterisk).
  App ruft App derselben Installation im Notbetrieb: geht nur als direkte Nummer eines Anschlusses (alle Apps der
  Nummer klingeln).
- Anrufe an Adressen im Notbetrieb.
- Mehrere Rand-Proxys.
- Update des Rands ohne Unterbrechung: Ein Neustart von Kamailio/rtpengine am Rand trennt laufende Gespräche
  über den Rand, Apps melden sich binnen Sekunden neu an. Entscheidung Max 18.12.: Die kurze Unterbrechung reicht,
  kein zweiter Rand.

**Anti-Ziele**
- Klartext-Kennwörter der Geräte auf dem gemieteten Server. Erlaubt sind die HA1-Werte (wie heute bei Kamailio)
  und, unvermeidlich, die Zugangsdaten der Provider-Leitungen (der Rand meldet sich selbst an, siehe 4.2).
- Der Tunnel öffnet dem Rand das interne Netz (nur SIP, RTP und `/client/v1` zu festen Diensten der Zentrale).
- Ein Ausfall des Rands legt die internen Telefone lahm (intern geht immer, nur nach draußen nicht).
- Notruf hängt im Notbetrieb von der Zentrale ab.

## 3. Ansätze

| Ansatz | Vorteil | Nachteil |
|---|---|---|
| **A: Rand als Weiterleiter mit Notbetrieb (gewählt)** | Regeln (Rechte, Domains, Grenzen, Wählplan) bleiben an einer Stelle, der Zentrale; der Rand kennt nur Netz, TLS, Medien, Anmeldung beim Provider und ein kleines Notprogramm | Rand braucht HA1 und Provider-Zugang; zwei Kamailio-Rollen zu pflegen |
| B: Rand nur als Paketweiterleiter (keine SIP-Logik, nur Ports durch den Tunnel) | sehr einfach | kein Notbetrieb, Provider sieht trotzdem den Tunnel-Ausgang, keine Wahl der Zentrale in R2 |
| C: Rand als volle zweite Anlage | alles geht auch ohne Zentrale | Daten doppelt, Gespräche über zwei Asterisk, widerspricht „Regeln an einer Stelle“ |

Max hat A gewählt (18.12.).

## 4. R1 im Einzelnen

### 4.1 Aufbau

```
Provider ─┐                         Tunnel (WireGuard, Zentrale baut auf)
Apps ─────┼── Rand (feste IP) ═══════════════════════════════ Zentrale (intern)
Adressen ─┘   wg, kamailio(rand),                              wg, kamailio, asterisk,
              rtpengine(rand), traefik, relay                  rtpengine, web, …
```

- Stack `installation/docker-compose.rand.yml`, Projekt `telrise-rand`, Host-Netz wie beim Standort-Proxy.
- Tunnel: Der Rand lauscht auf UDP 51820 (fester Schlüssel), die Zentrale verbindet sich (`Endpoint`,
  `PersistentKeepalive 25`) und braucht keine eingehenden Ports. Tunnelnetz = `WG_NETZ` wie bei Standorten (Zentrale
  `.1`, Rand eine Tunneladresse wie ein Standort) **[Entscheidung Claude im Plan, statt eigenem `WG_RAND_NETZ`]**.
- Kopplung: wie T2 in umgekehrter Rolle. Karte „Rand-Proxy“ (eigener Tab „Rand-Proxy“, Nutzervorgabe Tabs statt
  Karten) erzeugt Code und Befehl `install.sh --rand <Code> --zentrale-verbindet <Schlüssel der Zentrale>@<Tunneladresse>`.
  Das ist genau das Verfahren „Zentrale verbindet“ (18.12.): Die feste IP gibt der Administrator in der Karte ein,
  der Rand startet `wg` mit dem vorläufigen Schlüssel aus dem Code, die Zentrale baut den Tunnel auf, der Rand
  koppelt durch den Tunnel und tauscht den Schlüssel. **[Entscheidung Claude]**: unverändert wiederverwenden, nur die
  Rolle heißt `rand`.
- Daten: Der Rand holt alle 60 s `GET /client/v1/rand/daten` durch den Tunnel (wie Standort-Abruf: Bearer-Token,
  HTTP nur an `<WG_NETZ>.1:8091`, `TunnelWeg` um diesen Pfad erweitert) **[Entscheidung Claude]**: HA1 je App-Gerät, Nummer je Gerät, Provider-Leitungen mit Zugang, Absender je Anschluss,
  Notrufziele, Domains, Name von `SIP_GW_NAME`, Zertifikat oder ACME-Auftrag (siehe 4.5).

### 4.2 Provider-Leitungen

- Leitungen bekommen die Eigenschaft „am Rand“ (Vorschlag: Standort-Spalte `rand`, gleiche Mechanik wie
  Leitungen am Standort, `ZU_STANDORT` → neue Route `ZU_RAND`).
- **Der Rand meldet sich selbst beim Provider an** (Kamailio `uac` Registrierung, `uac_reg`), nicht Asterisk.
  Grund: Im Notbetrieb muss die Anmeldung weiterbestehen, und der Provider soll nur eine Adresse sehen.
  Asterisk-Endpunkte dieser Leitungen melden sich nicht mehr an (`registration` entfällt), Asterisk schickt über
  Kamailio der Zentrale → Tunnel → Rand; der Rand authentifiziert abgehende INVITEs mit `uac_auth`.
- Eingehend: Rand erkennt die Leitung (wie heute `VON_LEITUNG`: `line`-Kürzel aus der eigenen Anmeldung bzw.
  Adresse) und reicht mit `X-Telrise-Amt-Leitung` durch den Tunnel an Kamailio der Zentrale, die wie heute an
  `transport-leitung` übergibt.
- Medien der Leitungen am Rand laufen über rtpengine des Rands (sonst sähe der Provider die Zentrale). Fax über
  Leitungen am Rand mit T.38, Rückfall auf G.711 **[Max, 19.12.]** (vorher: nur G.711).
- Notbetrieb abgehend: Rand wählt über die Leitung des Anschlusses (`abgehend`, sonst erste Leitung), Absender wie
  `[raus]` in der Zentrale (aus dem Abruf). Grenzen: Ausland, 0900, 118xx nur mit Freigabe des Anschlusses
  (Freigabe im Abruf); Minutengrenzen gelten im Notbetrieb nicht **[Vorschlag Claude]**.
- Notbetrieb eingehend: gerufene Nummer → Anschluss (Tabelle im Abruf) → alle Apps der Nummer (mit Push). Ziele, die
  kein Anschluss sind (Gruppe, Menü, Raum, Fax), bekommen im Notbetrieb die Apps einer Ersatznummer je Rufnummer
  (Vorschlag: Feld „Im Notbetrieb an“ an der Rufnummer, Standard leer = 480).
- Notruf im Notbetrieb: über die Notrufleitung der Zentrale, wenn sie am Rand ist, sonst erste Leitung am Rand;
  Absender `standard` wie beim Standort-Proxy.

- **Mischbetrieb (Max 18.12.):** Jede Leitung liegt entweder an der Zentrale (Fritz!Box, TK-Anlage im LAN,
  TLS-Leitungen, Leitungen am Standort) oder am Rand. Die Zuordnung ist umschaltbar (wie heute der Standort einer
  Leitung): Der Administrator kann eine Leitung des Rands an die Zentrale holen, wenn der Rand weg ist, und zurück.
- **Automatik je Leitung „Ersatz Zentrale“** (Schalter, Standard aus): Ist der Tunnel länger als `RAND_ERSATZ_NACH`
  (Vorschlag 300 s) weg, meldet Asterisk der Zentrale die Leitung selbst beim Provider an (direkt, wie heute ohne
  Rand). Steht der Tunnel wieder 300 s stabil, meldet die Zentrale ab und der Rand übernimmt **[Entscheidung Claude:
  Zeiten]**. Risiko: Ist nur der Tunnel weg, der Rand aber noch beim Provider angemeldet, sind kurz beide angemeldet;
  der Provider stellt dann an die letzte Anmeldung zu. Der Rand meldet die Leitung deshalb ab, wenn er die Zentrale
  `RAND_ERSATZ_NACH` lang nicht erreicht.
- **Art der Anmeldung je Leitung (Max 18.12.):** Easybell und Deutsche Giganetz sind Client-Konten und erlauben
  mehrere Anmeldungen, sipgate (Trunk) nur eine. Je Leitung daher „Mehrfachanmeldung erlaubt“ (ja/nein):
  - **ja:** Rand und Zentrale sind **dauernd beide** angemeldet, keine Umschaltung nötig. Der Provider ruft beide
    an; Kamailio der Zentrale nimmt je Anruf nur den ersten Weg an (gleiche Call-ID bzw. From-Tag+CSeq über beide
    Wege → zweiter 482 „Merged“, htable je Call-ID 32 s), sonst klingelte alles doppelt. Abgehend über den Rand,
    ohne Tunnel direkt von der Zentrale. **[Vorschlag Claude]**: bevorzugter Betrieb für solche Leitungen.
  - **nein (Trunk):** nur einer angemeldet, Umschalten wie oben; Übergabe immer „erst abmelden, dann anmelden“.
  Ob ein Provider bei mehreren Anmeldungen wirklich gabelt (alle zugleich) oder nur die letzte nimmt, an der echten
  Leitung prüfen, bevor „ja“ gesetzt wird.
- **Reserveleitung (Max 18.12.):** Eine Leitung kann „Reserve“ sein (z. B. ein zweiter Provider an der Zentrale,
  auf den der Hauptprovider bei Verbindungsverlust umleitet). Eingehend klingeln dann **alle Telefone** (Broadcast:
  alle Tischtelefone und Apps aller Anschlüsse, Vorschlag: außer Anschlüssen mit „Nicht stören“); abgehend läuft
  sie wie jede andere Leitung. Notruf darf sie immer.

### 4.3 Apps

- **Apps im Büro (Max 18.12., Variante b):** Apps erreichen die Anlage intern direkt an der Zentrale und von
  unterwegs am Rand. Weg: Split-DNS (`SIP_GW_NAME` zeigt intern auf die Zentrale) oder eine zweite Adresse in
  `/client/v1/info` (`gateway.intern`), die die App zuerst versucht. Die Zentrale nimmt Apps dafür auch ohne Rand
  an (TLS 5061 intern mit demselben Zertifikat, das der Rand ausstellt und im Abruf zurückmeldet). Eine App ist
  immer nur an einer Stelle angemeldet: Kamailio der Zentrale ersetzt die Anmeldung desselben Geräts
  (`+sip.instance`), egal ob sie direkt oder über den Rand (Path) kam. Netzwechsel = neue Anmeldung (Apps tun das
  heute schon). **[Entscheidung Claude]**: Split-DNS zuerst, `gateway.intern` nur, wenn Split-DNS nicht geht
  (braucht App-Änderung).
- Apps unterwegs melden sich am Rand an (DNS `SIP_GW_NAME` zeigt öffentlich auf die feste IP). Normalbetrieb: Der Rand prüft den
  Digest selbst (HA1 aus dem Abruf), merkt sich die Anmeldung (htable `lokal`, wie Standort-Proxy) und reicht
  REGISTER mit Path an die Zentrale weiter; Registrar bleibt die Zentrale (Push, tsilo, `x-telrise-app` unverändert).
  **[Vorschlag Claude]**: Prüfung schon am Rand, damit F2B am Rand wirkt und Angreifer den Tunnel nicht belasten.
- Notbetrieb: Rand ist Registrar aus `lokal` (bekannte Geräte, Anmeldung höchstens 600 s, damit Apps nach der
  Rückkehr schnell wieder bei der Zentrale landen) und schickt Pushes selbst über seinen push-relay (gleiches Image;
  Schlüssel: zentraler Push-Dienst B4 oder eigener APNs-Schlüssel aus dem Abruf).
- Notbetrieb-Anmeldung mit höchstens 60 s (nicht 600 s): Nach der Rückkehr der Zentrale melden sich die Apps binnen
  60 s wieder über sie an; kein eigener Abgleich `lokal` → Zentrale **[Entscheidung Claude]**.
- Pushes im Notbetrieb: Der Rand bekommt im Abruf die Push-Schlüssel der Geräte (`enc` bleibt Pflicht wie im
  Normalbetrieb) und den Schlüssel des zentralen Push-Dienstes bzw. den APNs-Schlüssel. Beides zählt wie HA1 zu den
  erlaubten Geheimnissen am Rand (Dateien 0600, nie im Protokoll) **[Entscheidung Claude]**.
- SRTP zu iOS, Medien: rtpengine des Rands mit Schnittstellen `ext` (feste IP) und `tunnel`; rtpengine der Zentrale
  wie heute zum Tunnel. Zwei rtpengine im Weg (Rand und Zentrale) **[Vorschlag Claude]**, damit Asterisk nichts von
  der Außenseite wissen muss. Im Notbetrieb nur rtpengine des Rands.
- `/client/v1/`: Traefik am Rand (Zertifikat, Ratenbegrenzung) leitet durch den Tunnel an web der Zentrale weiter
  (Weg wie `TunnelWeg`, Port 8091 erweitert um `/client/v1/` von der Rand-Adresse). Der Rand gilt für telrise wie
  `TRAEFIK_IP`: Er setzt `X-Forwarded-For` (echte Adresse der App) und `X-Forwarded-Proto: https`, telrise glaubt
  beides nur von der Tunneladresse des Rands; Sperren gelten je echter Adresse, `push_key` geht nur bei https
  **[Entscheidung Claude]**. Im Notbetrieb antwortet der Rand
  selbst nur auf `/client/v1/info` (aus dem letzten Abruf) und gibt sonst 503.

### 4.4 Adressen (URI-Dialing)

- Regeln und Zuordnung bleiben in Kamailio der Zentrale (`DOMAIN_PRUEFEN`, `TO_EXT_OUT`, `FROM_EXT`, htable
  `alias`). Der Rand ist dafür nur Transport: TLS-Ende, fail2ban, DNS-Auflösung fremder Domains, rtpengine `ext`.
- Umsetzung: neuer Zweig `WITH_RAND` in `kamailio.cfg.template`; ohne Rand bleibt `WITH_EXT` wie heute (Rückweg),
  die D-Abläufe laufen in beiden Varianten **[Entscheidung Claude]**. Mit `WITH_RAND`: statt eigener öffentlicher
  Sockets geht `TO_EXT_OUT` an den Rand (`$du` = Tunneladresse, Ziel in einer Kopfzeile oder R-URI), und Anfragen
  von draußen kommen mit `X-Telrise-Quelle` vom Rand. Genauer Schnitt bleibt dem Umsetzer (siehe 9).

### 4.5 Zertifikat und Name

- `SIP_GW_NAME` und `SIP_PUBLIC_DOMAIN` zeigen auf den Rand. Das Zertifikat holt weiter telrise der Zentrale per
  HTTP-01; die Anfrage der CA kommt am Rand (Port 80) an und geht durch den Tunnel zu telrise, Zertifikat und Schlüssel
  bekommt der Rand im Abruf **[Entscheidung Claude im Plan]**. Die Zentrale braucht kein öffentliches Zertifikat mehr; die Karte „Zertifikat“ zeigt mit Rand
  dessen Zustand.

### 4.6 Zustand und Statusseite

- Wie Standort-Proxy: Tunnel (Handshake), Abruf, Anmeldung beim Provider je Leitung (vom Rand gemeldet im
  Statuspfad des Abrufs), Notbetrieb ja/nein. Mail an „Meldung an“ bei Ausfall > 10 min.

## 5. R2: zwei Zentralen (Skizze)

- Zentrale A und B bauen beide den Tunnel zum Rand auf. Der Rand ist der Zeuge (Gesamtentwurf Abschnitt 9: zwei von
  drei Stimmen), entscheidet, welche aktiv ist, und schickt alles an sie (dispatcher mit zwei Zielen, Priorität).
- Eine virtuelle IP im internen Netz (VRRP/keepalived) für die Tischtelefone und die Fritz!Box, wenn A und B im
  selben Netz stehen. Max: „Telefone hängen an der Zentrale, die kann redundant ausgelegt sein (z. B. über eine
  virtuelle IP)“. Die VIP hält nur die aktive (vom Zeugen bestätigt), damit nie beide sie haben.
- Daten (DB, Voicemail, Anmeldungen) wie im Gesamtentwurf zur Reserve kopiert.
- Der Provider merkt nichts: Er sieht nur den Rand.

- **Update ohne Ausfall (Ziel, Max 18.12.):** Ein Upgrade oder Downgrade läuft ohne Ausfall, als
  rollierendes Update:
  1. Reserve B auf die neue Version bringen und prüfen.
  2. A „abklingen“ lassen: Der Rand schickt neue Anrufe und Anmeldungen an B, laufende Gespräche bleiben auf A bis
     zum Auflegen (oder bis zu einer Höchstdauer).
  3. A aktualisieren, danach ist A die Reserve.
  Laufende Gespräche gehen so nicht verloren, auch ohne R3. Folgen:
  - **Zwei Versionen gleichzeitig:** A und B (und der Rand) laufen eine Zeit lang mit verschiedenen Versionen.
    Abruf, Kopfzeilen zwischen Rand und Zentrale und die Daten, die zur Reserve kopiert werden, müssen eine Version
    vor und zurück vertragen (unbekannte Felder ignorieren, nichts Neues voraussetzen, solange die andere Seite es
    nicht meldet).
  - **Datenbank nur „erst erweitern, dann aufräumen“:** Eine neue DB-Version darf nur hinzufügen (Spalten,
    Tabellen); Entfernen oder Umdeuten erst eine Version später. Sonst geht kein Downgrade ohne Einspielen einer
    Sicherung (heute: „Zurück“ = Sicherung, Daten seitdem weg).
  - Abklingen braucht einen Schalter je Zentrale (Agent-Auftrag), und der Rand muss Anrufe nach Zentrale
    unterscheiden (Folgeanfragen an die Zentrale, die den Dialog hat).

## 6. R3: Gespräche beim Umschalten (Skizze)

- Gespräche, die durch Asterisk laufen (fast alle: jeder Anruf über Asterisk, Gesamtentwurf 4.1), kann die Reserve
  nicht übernehmen; die Kanäle leben nur in einem Asterisk. Das ist eine harte Grenze.
- Erhalten lassen sich: Anmeldungen (usrloc-Kopie), Dialoge am Rand, Medien am Rand (rtpengine am Rand bleibt).
  Denkbar: Der Rand hält die Seite zum Provider/zur App, die Reserve baut die Seite nach innen per
  re-INVITE/Replaces neu auf („Gespräch hängt kurz, geht dann weiter“). Machbarkeit offen, erst nach R2 prüfen.

## 7. Einschränkungen

- Nur x86-64, Debian 12/13, Ubuntu 22.04/24.04 (wie Installation).
- Der Rand braucht offen: UDP 51820, TCP 80/443, TCP 5060, TLS 5061, UDP 5067 (bzw. 5060 → 5067), UDP-Medienbereich.
- Rückweg: Ohne Rand bleibt alles wie heute (Zentrale mit `WITH_EXT`, Portweiterleitungen).
- Wechsel einer bestehenden Installation auf den Rand: DNS von `SIP_GW_NAME` umstellen; Apps folgen beim nächsten
  Abruf von `/client/v1/info`.

## 8. Tests

- Testanlage: neuer Container „rand“ mit eigenem Netz „draußen“ (Amt, Gegenstelle, Test-App draußen), Zentrale ohne
  Weg nach draußen außer dem Tunnel. Abläufe R1-…: Amt ruft Anschluss (App draußen, Tischtelefon innen), App draußen
  ruft Amt, Adressanruf beide Richtungen, `/client/v1` über den Rand, Tunnel weg → App ruft Amt, Amt ruft App,
  110 nur mit `NOTRUF_TEST`, Rückkehr der Zentrale, Fälschungen aus dem Tunnel und von draußen.
- Installationstest: Rand als dritter „leerer Server“ mit öffentlicher Adresse, Zentrale nur mit Ausgang.

## 9. Dem Umsetzer überlassen

- Genauer Schnitt zwischen Kamailio der Zentrale und des Rands für Adressanrufe (4.4), Kopfzeilen dafür.
- Ob `uac_reg` die Leitungsdaten per db_text-Tabelle oder RPC bekommt.
- Aufteilung der Kamailio-Vorlage (eigene `rand.cfg.template` wie `standort.cfg.template` ist naheliegend).
- Wie der Abruf die Freigaben je Anschluss kompakt liefert.
