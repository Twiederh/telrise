# Standort-Proxy T1 (Telefonie über den Tunnel, Notbetrieb) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Telefone und eine Fritz!Box an einem Standort telefonieren über einen Kamailio-Proxy und WireGuard mit der Zentrale ohne CME; ohne Tunnel gehen interne Anrufe vor Ort und der Notrufweg zur Fritz!Box.

**Architecture:** Neuer Dienst `wg` (aus dem Kamailio-Image) baut den Tunnel `10.99.0.0/24`. Der Proxy ist ein Edge-Proxy mit Path (eigene Vorlage `kamailio/standort.cfg.template`), die Zentrale-Vorlage bekommt einen Zweig `WITH_STANDORTE` (Path, Geräteadresse, Weg zu Leitungen am Standort), rtpengine eine Schnittstelle `tunnel`. telrise verwaltet Proxy-Daten je Standort (`standort_proxy.py`) und liefert dem Proxy per Abruf die Notruf-Daten; die Kopplung per Code folgt in T2.

**Tech Stack:** Kamailio 5.8 (Debian trixie, Module `path`, `dispatcher`, `uac`, `nathelper`, `registrar`), rtpengine, WireGuard (`wireguard-tools`, Kernel-Modul), Asterisk 20.6 PJSIP, Python 3.12 (telrise/Flask, SQLite `db.py`), Docker Compose, Testanlage `tests/anlage/`.

**Spec:** `docs/superpowers/specs/2026-12-16-standort-proxy-design.md` (Abschnitte 4, 5, 6.3, 7, 8.1). Lies ihn ganz, bevor du anfängst. `CLAUDE.md` im Repo beschreibt Kamailio, Asterisk und die Testanlage ausführlich.

## Global Constraints

- `ANLAGE=cme` erzeugt dieselbe `kamailio.cfg` Zeichen für Zeichen (`tests/test_kamailio_cfg.py`, Fixture `tests/daten/kamailio-vorher.cfg`); alle übrigen CME-Fixtures bleiben gleich.
- `ANLAGE=asterisk` ohne Standorte (`STANDORTE` nicht gesetzt): gleiches Verhalten; alle bisherigen Abläufe der Testanlage (`tests/anlage/los.sh` ohne Argumente, zuletzt 106/106) bleiben grün. Die erzeugte Datei darf sich ändern.
- Tunnelnetz `WG_NETZ`, Standard `10.99.0`; Zentrale `.1`, Standorte ab `.2`; WireGuard UDP `51820`; `AllowedIPs` je Peer `/32`; kein Forwarding zwischen Peers.
- SIP zwischen Proxy und Zentrale über **TCP** im Tunnel (Zentrale `10.99.0.1:5060`, Proxy `<wg_ip>:5060`); Geräte und Fritz!Box im LAN zum Proxy über UDP und TCP 5060.
- Notbetrieb: OPTIONS an die Zentrale alle 5 s, tot nach 2 Fehlschlägen, gesund nach der ersten Antwort; REGISTER im Notbetrieb mit `Expires` ≤ 60 s.
- Abruf des Proxys alle 60 s: `GET <zentrale_url>/client/v1/standort/daten`, `Authorization: Bearer <token>`.
- Kein Kennwort eines Geräts auf dem Proxy. Zugangsdaten der Notrufleitung nur in einer Datei 0600 bzw. im Speicher.
- Nie echte 110/112 wählen, auch nicht gegen die Attrappe: Abläufe benutzen `NOTRUF_TEST` (nur Testanlage).
- `.github/workflows` nicht anfassen. Kein neues Image: `wg` läuft aus dem Kamailio-Image (`wireguard-tools`, `iproute2` dazu).
- Keine E-Mail-Adressen und Passwörter in Code, Commits, Doku. Texte, Logs, Kommentare, Commits auf Deutsch, Commit-Trailer `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Neue Dienste in `docker-compose.anlage.yml` **und** `installation/docker-compose.yml` eintragen (Profil, das ohne `STANDORTE=1` nicht startet, oder Dienst, der ohne Standorte nichts tut und schläft – Entscheidung in Task 3).
- Keine Einstellung nur über `.env` (Vorgabe Max): `WG_NETZ` bekommt in T1 einen Wert in der DB (Dokument `standorte`, Feld `wg_netz`, Standard `10.99.0`), den telrise an `peers.conf`/Agent weitergibt; neue Umgebungsvariablen nur für Testhilfen und Interna. Die Karte dazu kommt in T2.
- Python-Tests: `tests/run.sh` (alle) bzw. `tests/run.sh test_<name>`; Testanlage: `tests/anlage/los.sh [Abläufe]`.

## Review Focus

1. Mehrere Geräte hinter **einer** Tunneladresse (gleiche oder verschiedene Nummern): keine Verwechslung bei Klingeln, Halten, `*8`, Übernehmen, Bereinigung alter Contacts → Abläufe P4 und P3 (Task 5).
2. Gefälschte Hinweise von Geräten außerhalb des Tunnels (`Path`, `X-Telrise-Quelle`, `telrise-st` in Route, `;line=` in der R-URI an die Zentrale) bleiben wirkungslos → Ablauf P10 (Task 6).
3. Neustart der Zentrale-Kamailio, während Geräte über den Proxy angemeldet sind: Path bleibt (usrloc db_text), Anruf an das Gerät geht danach noch → Ablauf P11 (Task 5).
4. Fritz!Box-Anruf von draußen landet bei Asterisk im Kontext `von-leitung-<id>`, nie in `von-geraet` → Prüfung in P5 (Task 5).
5. Rückkehr aus dem Notbetrieb: Geräte melden sich binnen 70 s wieder über die Zentrale an, Anrufe an die Zentrale gehen → P9 (Task 6).

---

### Task 1: Proxy-Daten je Standort in telrise

**Files:**
- Modify: `db.py` (neue DB-Version: Spalten an `standort`)
- Create: `standort_proxy.py`
- Modify: `anlage_asterisk.py` (Routen registrieren, Standortliste um Proxy-Felder ergänzen, beim Schreiben der Kamailio-Dateien `standorte` mitschreiben)
- Test: `tests/test_standort_proxy.py`

**Interfaces:**
- Produces (für Task 2, 3, 6 und T2):
  - Spalten `standort.proxy INTEGER NOT NULL DEFAULT 0`, `wg_ip TEXT`, `wg_pub TEXT`, `token_hash TEXT`, `gekoppelt TEXT`, `zuletzt TEXT`.
  - `standort_proxy.einrichten(conn, standort_id: int, wg_pub: str) -> dict` → `{"wg_ip": "10.99.0.<n>", "token": "<64 hex>", "zentrale_pub": str, "zentrale_wg_ip": "10.99.0.1", "sip_domain": str}`; vergibt die kleinste freie Adresse ab `.2`, speichert nur `sha256(token)`; erneuter Aufruf für denselben Standort ersetzt Schlüssel und Token, behält `wg_ip`. `wg_pub` muss ein gültiger WireGuard-Schlüssel sein (44 Zeichen Base64, 32 Byte), sonst `ValueError`.
  - `standort_proxy.entkoppeln(conn, standort_id: int) -> None` (Proxy-Felder leer, `proxy=0`).
  - `standort_proxy.zu_token(conn, token: str) -> int | None` (Standort-ID; Vergleich per `hmac.compare_digest` der Hashes).
  - `standort_proxy.daten(conn, standort_id: int, d) -> dict` (d = Anlagendaten wie in `anlage_asterisk`), Felder: `notruf` = `None` oder `{"host","port","transport","benutzer","kennwort","ziele": {"110": "<fertig formatiert>", "112": …}}` (nur wenn die Notrufleitung des Standorts selbst `standort` = dieser Standort hat und `transport` ≠ `tls`), `absender` = `{"<anschluss>": "<abgehende Nummer im Format der Notrufleitung>"}` für alle Anschlüsse des Standorts, `sip_domain`, `image_tag` (aus `IMAGE_TAG`, sonst `""`). Formatierung ausschließlich über die vorhandenen Funktionen in `waehlplan.py` (`e164()` und das Format der Leitung); keine eigene Nummernlogik.
  - `standort_proxy.peers_conf(conn, wg_netz: str) -> str`: WireGuard-`[Peer]`-Abschnitte (`PublicKey`, `AllowedIPs = <wg_ip>/32`) aller Standorte mit `proxy=1`, sortiert nach ID.
  - `standort_proxy.kamailio_standorte(conn) -> str`: Zeilen `<id> <wg_ip>` aller Proxy-Standorte (Datei `standorte` neben `sip-aliases`, Kamailio liest sie in Task 4).
  - `NOTRUF_TEST` (Umgebung, nur Testanlage): zusätzliche Notrufnummer in `ziele` (Schlüssel = der Wert), formatiert wie 110.
  - Routen: `POST /api/anlage/standort/<id>/proxy` (Body `{"wg_pub"}`, Antwort wie `einrichten`, nur angemeldet/Verwaltung), `DELETE /api/anlage/standort/<id>/proxy`, `GET /client/v1/standort/daten` (Bearer-Token, 401 ohne/falsch, setzt `zuletzt`, Antwort `daten()`).
  - Schreiben bei jeder Änderung (wie heute `sip-aliases`, atomar): `<PHONEAPP_DATA_DIR>/standorte` und `<PHONEAPP_DATA_DIR>/wg/peers.conf` (0600).

- [ ] **Step 1: Tests schreiben** in `tests/test_standort_proxy.py` (Stil wie `tests/test_anlage_asterisk.py`, `check()`), mindestens:
  - zwei Standorte einrichten → `wg_ip` `10.99.0.2` und `10.99.0.3`; entkoppeln von `.2`, neuer Standort bekommt wieder `.2`.
  - Token nur als Hash in der DB (`token` kommt in keiner Spalte vor); `zu_token` findet den Standort, falscher Token → `None`.
  - `wg_pub` `"abc"` → `ValueError`.
  - `daten()`: Notrufleitung am Standort mit `format=national`, Vorwahl `3027` → `ziele["110"] == "110"` bzw. so, wie `waehlplan` 110 für diese Leitung wählt (lies dazu Kontext `notruf`/`amt-kanal` und übernimm genau die dort erzeugte Form); Anschluss mit abgehender Nummer `+4930274191283` und `format=national` → `absender["21"] == "030274191283"`; Notrufleitung an einem **anderen** Standort → `notruf is None`.
  - `peers_conf` enthält `AllowedIPs = 10.99.0.2/32` und keine Zeile mit `0.0.0.0`.
  - `GET /client/v1/standort/daten` ohne Token 401, mit Token 200 und `zuletzt` gesetzt; Kennwort der Notrufleitung im Klartext nur in dieser Antwort (nicht im Protokoll).
  - `ANLAGE=cme`: Routen existieren nicht (wie andere Anlagen-Routen).
- [ ] **Step 2:** `tests/run.sh test_standort_proxy` → FAIL (Modul fehlt).
- [ ] **Step 3:** Migration und `standort_proxy.py` umsetzen; Routen in `anlage_asterisk.py` registrieren; Standortliste der API zeigt `proxy`, `wg_ip`, `zuletzt` (nie `token_hash`).
- [ ] **Step 4:** `tests/run.sh` → alle grün (auch Migrationstests in `tests/test_db.py`, falls vorhanden).
- [ ] **Step 5:** Commit `Standort-Proxy: Proxy-Daten je Standort, Abruf für den Proxy`.

### Task 2: Leitungen am Standort in Asterisk

**Files:**
- Modify: `waehlplan.py` (PJSIP-Abschnitte der Leitungen), `asterisk/etc-anlage/pjsip.conf` (`endpoint_identifier_order`)
- Test: `tests/test_waehlplan.py` (oder die Datei, die heute `pjsip`-Ausgabe prüft; erst suchen)

**Interfaces:**
- Consumes: Spalten aus Task 1 (`standort.proxy`, `standort.id`).
- Produces: Für eine Leitung, deren Standort `proxy=1` hat:
  - `endpoint` und `registration` mit `outbound_proxy=sip:<HOST_IP>:5064\;lr\;telrise-st=<standort>\;telrise-ln=<leitung>` (Komma/Semikolon-Escaping wie PJSIP es verlangt; in Asterisk 20 ist `;` in Werten mit `\;` zu schreiben – prüfe mit `pjsip show endpoint` in der Testanlage in Task 5). 5064 ist der Port, an dem Asterisk Kamailio heute erreicht (`[kamailio] contact=sip:@HOST_IP@:5064`).
  - **kein** `identify` mit `match=<host>` (Host im LAN des Kunden, stößt mit anderen zusammen); Zuordnung eingehender Anrufe über den `line`-Parameter der Registrierung (`line=yes`, schon gesetzt).
  - Leitungen am Standort mit `transport=tls` oder `anmelden=0`: werden nicht erzeugt; `hinweise()` meldet „Leitung <Name>: am Standort mit Proxy nur mit Anmeldung über UDP/TCP“. (Ohne Anmeldung gibt es keinen `line`-Parameter für die Zuordnung.)
- `pjsip.conf`: `endpoint_identifier_order=line,ip` (statt `ip`). Begründung im Kommentar: Leitungen am Standort kommen über Kamailio (Absender HOST_IP) und werden nur am `line`-Parameter erkannt; Kamailio entfernt `line` aus Anfragen von Geräten (Task 4).
- Leitungen an Standorten ohne Proxy: Ausgabe Zeichen für Zeichen wie vorher.

- [ ] **Step 1: Tests** (an bestehende `pjsip`-Tests anlehnen): Leitung an Standort 2 mit `proxy=1` → Ausgabe enthält `outbound_proxy=sip:172.30.78.20:5064\;lr\;telrise-st=2\;telrise-ln=<id>` in `endpoint` **und** `registration`, kein `type=identify` für diese Leitung; Leitung an Standort 1 ohne Proxy → unverändert gegenüber vorher (Vergleich mit der Ausgabe ohne Proxy-Spalten); TLS-Leitung am Proxy-Standort fehlt, Hinweis da.
- [ ] **Step 2:** `tests/run.sh test_waehlplan` → FAIL.
- [ ] **Step 3:** Umsetzen.
- [ ] **Step 4:** `tests/run.sh` → alle grün.
- [ ] **Step 5:** Commit `Standort-Proxy: Leitungen am Standort über Kamailio und den Proxy`.

### Task 3: Dienst `wg` und zweiter Standort in der Testanlage

**Files:**
- Modify: `kamailio/Dockerfile` (`wireguard-tools iproute2 iputils-ping`), Create: `kamailio/wg.sh`, Create: `kamailio/standort_abruf.py`
- Modify: `docker-compose.anlage.yml`, `installation/docker-compose.yml` (Dienst `wg` der Zentrale)
- Modify: `tests/anlage/docker-compose.test.yml`, `tests/anlage/los.sh`, `tests/anlage/einrichten.py`, `tests/anlage/szenarien.py`
- Create: `tests/anlage/fritz/` (Fritz!Box-Attrappe, Aufbau wie `tests/anlage/amt/`)

**Interfaces:**
- `wg.sh zentrale`: Volume-Pfad `WG_DATA` (Standard `/data/push/wg`, im Stack das Volume `softphone`, das telrise unter `/data/push` sieht). Erzeugt beim ersten Start `private.key` (0600) und `public.key`, legt `telrise-wg` mit `${WG_NETZ}.1/24`, `ListenPort 51820` an, übernimmt `peers.conf` (aus Task 1) alle 10 s per `wg syncconf` (Datei fehlt = keine Peers), nftables-Tabelle `inet telrise-wg`: kein `forward` von `telrise-wg` nach `telrise-wg`. Ohne `STANDORTE=1` beendet sich der Dienst sofort mit Exit 0 und `restart: on-failure` (startet also nicht neu).
- `wg.sh standort`: wartet auf `WG_DATA/standort.json` (`{"zentrale_url","token","wg_ip","zentrale_pub","zentrale_wg_ip","endpunkt","sip_domain"}`), erzeugt eigenes Schlüsselpaar beim ersten Start (vorher, damit der öffentliche Schlüssel für die Kopplung da ist), legt `telrise-wg` mit `<wg_ip>/24` an, Peer Zentrale mit `Endpoint`, `AllowedIPs = <zentrale_wg_ip>/32`, `PersistentKeepalive = 25`. Startet `standort_abruf.py` im Hintergrund.
- `standort_abruf.py`: alle 60 s Abruf (Global Constraints), schreibt bei Erfolg `WG_DATA/notruf.json` (0600, Inhalt = Antwort) atomar und `WG_DATA/abruf.ok` (Zeit); bei Fehler bleibt die alte Datei. Nur Standardbibliothek.
- Testanlage (Spec 8.1): Netz `standort` `${STANDORT_NETZ}.0/24` (los.sh: `STANDORT_NETZ=172.30.81`); Container `standort-netz` (Netzwerkraum des Proxys, `${STANDORT_NETZ}.2` im LAN, `${NETZ}.40` im Netz `anlage` als „Internet“, `cap_add: NET_ADMIN`); darin `standort-wg` (`wg.sh standort`), später `standort-kamailio` und `standort-rtpengine` (Task 5 füllt sie). `netz` bekommt zusätzlich `${STANDORT_NETZ}.20` im LAN des Standorts: Dort binden die Test-Telefone des Standorts (sie prüfen in Task 5, dass Anfragen vom Proxy kommen, nicht direkt von der Zentrale). Zentrale: `wg` im Netzwerkraum `netz` mit `STANDORTE=1`, `WG_NETZ=10.99.0`. Fritz!Box-Attrappe `fritz` auf `${STANDORT_NETZ}.30` (Asterisk wie `amt`: Konto mit Digest für REGISTER und INVITE, AMI für Anrufe nach innen, Kontext, der Anrufe annimmt und einen Ton sendet wie das Amt).
- Kopplung in der Testanlage (bis T2 sie ersetzt): `los.sh` liest nach `up` den öffentlichen Schlüssel aus `standort-wg` und gibt ihn als `STANDORT_PUB` an den `test`-Container; `einrichten.py` legt Standort 2 an, ruft `POST /api/anlage/standort/2/proxy` und schreibt `standort.json` in ein gemeinsames Test-Volume `standort-wg`, das `standort-wg` unter `WG_DATA` sieht. `zentrale_url` = `http://${HOST_IP}:8080`, `endpunkt` = `${HOST_IP}:51820`.
- los.sh-Befehle (wie `NEUSTART`): `TUNNELAUS` / `TUNNELAN` (nftables-Regel in `standort-netz`, die UDP 51820 verwirft bzw. sie wieder löscht), `KAMAILIONEU` (Zentrale-Kamailio neu starten).
- Ablauf `P0`: Tunnel steht (Ping `10.99.0.1` aus `standort-netz`, Handshake in `wg show`), `notruf.json` liegt binnen 70 s vor, `TUNNELAUS` → Ping scheitert, `TUNNELAN` → Ping geht wieder.

- [ ] **Step 1:** Ablauf `P0` in `szenarien.py` schreiben (P-Abläufe laufen nur, wenn `STANDORT` in der Umgebung gesetzt ist; ein voller Lauf setzt es).
- [ ] **Step 2:** `tests/anlage/los.sh P0` → FAIL.
- [ ] **Step 3:** `wg.sh`, `standort_abruf.py`, Dockerfile, Compose-Dateien, Testaufbau umsetzen. In den Stack-Compose-Dateien `wg` mit `network_mode: host`, `cap_add: [NET_ADMIN]`, `STANDORTE: ${STANDORTE:-}`, `WG_NETZ: ${WG_NETZ:-10.99.0}`, Port 51820/udp ist im Host-Netz ohne Veröffentlichung offen (Firewall-Hinweis kommt in T2).
- [ ] **Step 4:** `tests/anlage/los.sh P0` → ok; `tests/anlage/los.sh S1 A1` → ok (nichts kaputt); `tests/run.sh` → grün (u. a. `test_install_compose`).
- [ ] **Step 5:** Commit `Standort-Proxy: WireGuard-Dienst wg, zweiter Standort in der Testanlage`.

### Task 4: Zentrale-Kamailio und rtpengine mit Standorten

**Files:**
- Modify: `kamailio/kamailio.cfg.template` (Zweig `WITH_STANDORTE`, nur innerhalb `WITH_ASTERISK`), `kamailio/entrypoint.sh`, `kamailio/passwd2htable.py` (Datei `standorte` → htable), `rtpengine/entrypoint.sh`
- Test: `tests/test_kamailio_cfg.py` (CME unverändert; mit `STANDORTE=1` und `ANLAGE=asterisk` erzeugte Datei enthält die neuen Teile), `kamailio -c` in `tests/anlage/los.sh` um den Fall `STANDORTE=1` erweitern

**Interfaces:**
- Consumes: Datei `standorte` (Task 1), `telrise-wg` (Task 3), `outbound_proxy`-Parameter `telrise-st`/`telrise-ln` (Task 2).
- Produces (für Task 5):
  - Entrypoint: mit `ANLAGE=asterisk` und `STANDORTE=1` wartet er bis 30 s auf eine Adresse `${WG_NETZ}.1` und setzt `#!define WITH_STANDORTE`; `listen=tcp:${WG_NETZ}.1:5060`. Ohne `STANDORTE` keine Änderung.
  - rtpengine: mit `STANDORTE=1` zusätzlich `--interface=tunnel/${WG_NETZ}.1` (wartet ebenso auf die Adresse).
  - **Geräteadresse:** eine Route am Anfang jeder Anfrage setzt `$var(gadr)` (Form `ip:port`) und `$var(gip)`: kommt die Anfrage aus dem Tunnel (`$si` in `${WG_NETZ}.0/24` und auf dem Tunnel-Socket) und trägt `X-Telrise-Quelle: <ip>:<port>`, dann dieser Wert, sonst `$si:$sp`. `X-Telrise-Quelle` von allen anderen Absendern entfernen. Alle Stellen aus Spec 5.1 (`adr`, Bereinigung „gleiche private Adresse“, `halt`, `pc_keep`, `xo`, `X-Telrise-Source`) benutzen diese Variablen; die Bereinigung behandelt Tunneladressen nie als private Geräteadresse. Ohne `WITH_STANDORTE` ist `$var(gadr)` immer `$si:$sp` (Verhalten gleich).
  - REGISTER aus dem Tunnel: Digest wie bisher, `save()` mit Path (Modul `path`/`registrar` mit `use_path=1`, `path_mode=2`), Standort des Kontakts als Attribut (z. B. `xavp`/`ulattrs` oder eigene htable `geraet_st`), Path von anderen Absendern: 403.
  - Zu Geräten: `lookup` liefert den Path; die Anfrage geht über TCP an den Proxy. rtpengine-Richtung für Ziele hinter einem Proxy: `tunnel` statt `int`, für Absender aus dem Tunnel ebenso.
  - Anfragen von Asterisk mit Route-Parameter `telrise-st=<id>` (nur von Asterisk, `$si == HOST_IP` und Quelle Port 5080): `$du = sip:<wg_ip des Standorts>:5060;transport=tcp`, R-URI bleibt (LAN-Adresse der Leitung), rtpengine `int` ↔ `tunnel`, Record-Route. Unbekannter Standort: 404.
  - Anfragen aus dem Tunnel an eine Leitung (R-URI-Parameter `line` und Kopfzeile `X-Telrise-Leitung: <id>` vom Proxy, Task 5): weiter an Asterisk (`HOST_IP:5080`) mit unveränderter R-URI inklusive `line`, rtpengine `tunnel` ↔ `int`. Von allen anderen Absendern als dem Tunnel: Parameter `line` aus der R-URI entfernen und `X-Telrise-Leitung` löschen.
  - fail2ban: Tunneladressen nie melden (`route F2B` überspringt `${WG_NETZ}.0/24`).
- Kein Ablauf P1–P9 in diesem Task (der Proxy fehlt noch). Geprüft wird: CME-Fixture, `kamailio -c` mit und ohne `STANDORTE`, voller Lauf der bisherigen Abläufe.

- [ ] **Step 1:** Test in `tests/test_kamailio_cfg.py`: mit `ANLAGE=asterisk STANDORTE=1 WG_NETZ=10.99.0` enthält die Ausgabe `listen=tcp:10.99.0.1:5060` und `#!define WITH_STANDORTE`; ohne `STANDORTE` keins von beiden; CME-Fixture unverändert. `los.sh`: `kamailio_pruefen` zusätzlich mit `STANDORTE=1` (Adresse `10.99.0.1` im Prüfcontainer per `ip addr add … dev lo` anlegen, `--cap-add NET_ADMIN`).
- [ ] **Step 2:** `tests/run.sh test_kamailio_cfg` → FAIL.
- [ ] **Step 3:** Umsetzen.
- [ ] **Step 4:** `tests/run.sh` → grün; `tests/anlage/los.sh` (voller Lauf) → alle bisherigen Abläufe grün und `P0` ok. Ein voller Lauf dauert ~35 min: im Hintergrund starten.
- [ ] **Step 5:** Commit `Standort-Proxy: Zentrale-Kamailio mit Path, Geräteadresse und Weg zu Leitungen am Standort`.

### Task 5: Proxy-Kamailio (Normalbetrieb)

**Files:**
- Create: `kamailio/standort.cfg.template`
- Modify: `kamailio/entrypoint.sh` (`KAMAILIO_ROLLE=standort`), `rtpengine/entrypoint.sh` (Rolle Standort: `lan/<LAN_IP>` und `tunnel/<wg_ip>`)
- Modify: `tests/anlage/docker-compose.test.yml` (`standort-kamailio`, `standort-rtpengine` im Netzwerkraum `standort-netz`), `tests/anlage/einrichten.py` (Telefone `LABs1`, `LABs2` an Anschluss 24 und `LABs3` an 21 am Standort 2; Fritz!Box-Leitung an Standort 2), `tests/anlage/szenarien.py`
- Create: `installation/docker-compose.standort.yml` (Stack des Proxys: `wg`, `kamailio`, `rtpengine`, alle `network_mode: host`; T2 benutzt ihn)

**Interfaces:**
- Consumes: `standort.json`/`notruf.json` (Task 3), Zentrale (Task 4).
- Proxy-Umgebung: `KAMAILIO_ROLLE=standort`, `LAN_IP`, `WG_DATA`; Tunneladressen und Domain aus `standort.json`.
- Verhalten (Spec 5.1–5.3):
  - REGISTER aus dem LAN: `add_path_received()` (Path mit `received`), zusätzlich `X-Telrise-Quelle: $si:$sp`, über TCP an `<zentrale_wg_ip>:5060`. Bei 200: Kontakt zusätzlich lokal speichern (für Task 6; `save()` im `onreply_route` mit eigener Tabelle `location`), mit der Quelle des Geräts.
  - Anfragen aus dem LAN außer REGISTER (Normalbetrieb): `X-Telrise-Quelle` setzen, `record_route()`, an die Zentrale. Anfragen der Zentrale (Path-Route mit `received`): an die Adresse aus `received`, `record_route()`.
  - rtpengine: LAN ↔ Tunnel (`direction=lan`/`direction=tunnel`), für alle Gespräche über den Proxy.
  - Leitungen: Anfragen der Zentrale mit R-URI im LAN, die kein Gerät meinen (keine Path-Route): an die R-URI. Bei REGISTER Asterisk → Fritz!Box den Contact auf `sip:<user>@<LAN_IP>:5060;line=<token>;alias=…` umschreiben (`add_contact_alias` bzw. Gleichwertiges), so dass eingehende Anfragen der Fritz!Box zum Proxy kommen; die schickt er mit wiederhergestellter R-URI (inkl. `line`) und `X-Telrise-Leitung: <telrise-ln aus der Route der Anmeldung>` durch den Tunnel an die Zentrale. Die Zuordnung `line`-Token → Leitungs-ID merkt sich der Proxy aus der weitergeleiteten Anmeldung (htable, bleibt über Neustart).
  - Nur Anfragen aus `LAN_IP`/24 bzw. dem Tunnel; andere: 403.
- Abläufe (Spec 8.1) in `szenarien.py`, Telefone des Standorts binden an `${STANDORT_NETZ}.20` und melden sich an `${STANDORT_NETZ}.2:5060` an; jede eingehende Anfrage an sie muss vom Proxy (`.2`) kommen, sonst Fehler:
  - P1 (falsches Kennwort → 401 von der Zentrale; richtig → 200; `X-Telrise-Source`/Anzeige in telrise zeigt die echte Adresse `.20:<port>`).
  - P2 (LABs1 ↔ LABc, Ton beidseitig, Medien über beide rtpengine).
  - P3 (Halten an LABs3 (Nummer 21), `*8` an LABa holt es; Übernehmen per Replaces von LABa).
  - P4 (LABs1 und LABs2, beide 24: beide klingeln, LABs2 nimmt an, LABs1 hört auf; Abmelden von LABs1 lässt LABs2 angemeldet).
  - P5 (Fritz!Box-Leitung an Standort 2 angemeldet; Anruf von der Attrappe nach innen klingelt das Ziel der Rufnummer, Ton; Kanal in Asterisk hat Kontext `von-leitung-<id>`; Anruf nach draußen über diese Leitung kommt bei der Attrappe an, Ton).
  - P11 (`KAMAILIONEU`: Zentrale-Kamailio neu, danach Anruf LABc → LABs1 klingelt).
- `kamailio -c` der Proxy-Vorlage in `los.sh` (wie `kamailio_pruefen`).

- [ ] **Step 1:** Abläufe P1–P5, P11 schreiben.
- [ ] **Step 2:** `tests/anlage/los.sh P1 P2 P3 P4 P5 P11` → FAIL.
- [ ] **Step 3:** Proxy-Vorlage, Entrypoints, Testaufbau umsetzen; Fehler in Task 4-Teilen hier beheben (gehört dazu).
- [ ] **Step 4:** `tests/anlage/los.sh P0 P1 P2 P3 P4 P5 P11` → ok; `tests/run.sh` → grün.
- [ ] **Step 5:** Commit `Standort-Proxy: Proxy-Kamailio, Telefone und Fritz!Box über den Tunnel`.

### Task 6: Notbetrieb und Fälschungen

**Files:**
- Modify: `kamailio/standort.cfg.template`, `tests/anlage/szenarien.py`, `tests/anlage/fritz/` (Attrappe prüft Digest beim INVITE)

**Interfaces:**
- Consumes: lokale Tabelle `location` des Proxys (Task 5), `notruf.json` (Task 3), `dispatcher`-Ziel Zentrale.
- Verhalten (Spec 5.4): Dispatcher-Satz 1 = `sip:<zentrale_wg_ip>:5060;transport=tcp`, Probing alle 5 s, 2 Fehlschläge; Zustand im Protokoll („Standort: Zentrale nicht erreichbar – Notbetrieb“ / „… wieder erreichbar“). Im Notbetrieb:
  - REGISTER eines bekannten Geräts (Quelle und AOR passen zu einem lokal gespeicherten Kontakt) → lokal `save`, 200 mit `Expires` ≤ 60; unbekannt → 503.
  - INVITE eines bekannten Geräts (Quelle passt, From-Benutzer = AOR) an eine Nummer mit lokalen Kontakten → an alle (paralleles Forking), ohne rtpengine; From passt nicht → 403; Ziel ohne lokale Kontakte → 503.
  - Notrufnummern: Ziel ∈ Schlüssel von `notruf.ziele` (110, 112, `NOTRUF_TEST`) → an `notruf.host:port` mit R-URI = fertiges Ziel, From = `absender[<AOR>]`, `uac_auth()` mit Benutzer/Kennwort aus `notruf.json` (in htable laden, bei Änderung der Datei neu laden); ohne `notruf` → 503.
  - Alles andere → 503.
- Abläufe:
  - P6 (`TUNNELAUS`; binnen 15 s Notbetrieb; LABs1 ruft LABs3 (21) an: klingelt, Ton; LABa an der Zentrale klingelt dabei nicht).
  - P7 (`TUNNELAUS`; LABs3 wählt `NOTRUF_TEST`: Attrappe bekommt INVITE mit gültigem Digest, From = abgehende Nummer von 21 im Format der Leitung, Ton beidseitig; zusätzlich: Attrappe ohne Anmeldung von Asterisk (abgelaufen) nimmt das INVITE trotzdem an, wenn der Digest stimmt – das ist das Verhalten der Attrappe, die Frage an die echte Fritz!Box bleibt für T3).
  - P8 (`TUNNELAUS`; Anruf nach draußen `0611…` → 503; an `22` (LABc, nur Zentrale) → 503; Gerät mit unbekannter Quelle → 503; From fremder Nummer → 403).
  - P9 (`TUNNELAN`; binnen 70 s ist LABs1 an der Zentrale wieder über den Proxy angemeldet (Abfrage in Kamailio der Zentrale), LABc → LABs1 klingelt).
  - P10 (Fälschungen von einem Gerät an der Zentrale direkt (LABc): REGISTER mit `Path` → 403; INVITE mit `X-Telrise-Quelle` eines anderen Geräts → wirkt nicht (Geräteadresse bleibt die echte); INVITE an `sip:x@<HOST_IP>:5080;line=<Token der Fritz!Box-Leitung>` und Route-Parameter `telrise-st=2` → landet nicht im Kontext `von-leitung-<id>` und erreicht die Attrappe nicht).
  - Jeder Ablauf mit `TUNNELAUS` schaltet am Ende in `finally` mit `TUNNELAN` zurück und wartet, bis die Zentrale wieder erreichbar ist.

- [ ] **Step 1:** Abläufe P6–P10 schreiben.
- [ ] **Step 2:** `tests/anlage/los.sh P6 P7 P8 P9 P10` → FAIL.
- [ ] **Step 3:** Notbetrieb in der Proxy-Vorlage umsetzen.
- [ ] **Step 4:** `tests/anlage/los.sh P0 P1 P2 P3 P4 P5 P6 P7 P8 P9 P10 P11` → ok.
- [ ] **Step 5:** Commit `Standort-Proxy: Notbetrieb mit internen Anrufen und Notruf über die Leitung vor Ort`.

### Task 7: Voller Lauf, Bericht, Doku

**Files:**
- Create: `docs/superpowers/specs/2026-12-16-standort-proxy-t1-bericht.md`
- Modify: `CLAUDE.md` (Tabelle „Aufbau“: Zeile Standort-Proxy; Abschnitt unter „Betrieb ohne CME“ im Stil der übrigen: Aufbau, Stolpersteine, Grenzen, Offen), `tests/anlage/los.sh`-Kopfkommentar und `CLAUDE.md` „Bauen und Testen“ (Abläufe P0–P11)

- [ ] **Step 1:** `tests/run.sh` → alle grün.
- [ ] **Step 2:** `tests/anlage/los.sh` (voller Lauf, im Hintergrund) → alle Abläufe grün, inklusive P0–P11 und des angehängten Laufs `OHNE_EXT=1`.
- [ ] **Step 3:** Bericht: was gebaut ist, Testergebnisse mit Zahlen, Abweichungen vom Entwurf, offene Punkte für T2/T3 (u. a. echte Fritz!Box im Notbetrieb, Firewall-Hinweis 51820).
- [ ] **Step 4:** Commit `Standort-Proxy T1: Bericht und Doku`.
