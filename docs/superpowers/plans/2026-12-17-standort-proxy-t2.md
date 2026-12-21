# Standort-Proxy T2 (Kopplung, Statusseite, Mail, Härtungen) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ein Betreiber koppelt einen Standort-Proxy ohne Handarbeit: Knopf in der Karte „Standorte“, ein Befehl `install.sh --standort <Code> --zentrale <URL>` auf dem Rechner vor Ort; die Zentrale zeigt Tunnel, Abruf, Geräte und Notrufweg je Standort, meldet Ausfälle per Mail, und die offenen Härtungen aus T1 sind geschlossen.

**Architecture:** telrise erzeugt einen einmaligen Kopplungscode (nur sha256 in der DB, 30 min) und schaltet beim ersten Proxy `STANDORTE=1` über den vorhandenen Agent-Auftrag `umgebung` ein. `install.sh --standort` erzeugt den WireGuard-Schlüssel mit openssl, holt sich per `POST /client/v1/standort/koppeln` Tunneladresse, Token und Version und startet `installation/docker-compose.standort.yml`. Der Dienst `wg` der Zentrale schreibt den Handshake-Stand in `wg/status.json`; `standort_status.py` bewertet ihn zusammen mit Abruf, Kamailio-Anmeldungen (`ul.dump`) und Notrufleitung für Statusseite, Karte und Mail.

**Tech Stack:** Python 3.12 (telrise/Flask, SQLite `db.py`), Bash (`install.sh`, `wg.sh`), Kamailio 5.8, Asterisk 20.6 PJSIP, WireGuard, nftables, Docker Compose, Testanlage `tests/anlage/`, Installationstest `tests/installation/`.

**Spec:** `docs/superpowers/specs/2026-12-16-standort-proxy-design.md` (Abschnitte 6.1–6.4, 7, Tabelle 8 Zeile T2). Dazu lesen: Bericht `docs/superpowers/specs/2026-12-16-standort-proxy-t1-bericht.md` (vor allem „Offen für T2/T3“, „Abweichungen vom Entwurf“), Plan `docs/superpowers/plans/2026-12-16-standort-proxy-t1.md`, `CLAUDE.md` Abschnitte „Standort-Proxy (T1, …)“ und „Installation (16.12., B1, B2, …)“ samt „Einstellungen in der Oberfläche“.

## Global Constraints

- Arbeitsort: Worktree `/Users/thomas/Projekte/telrise-standort`, Branch `standort-t2`. Nie in `/Users/thomas/Projekte/telrise` arbeiten (andere Sitzungen).
- `ANLAGE=cme` bleibt Zeichen für Zeichen gleich: `kamailio.cfg` (`tests/test_kamailio_cfg.py`, Fixture `tests/daten/kamailio-vorher.cfg`), `/client/v1/info`, alle übrigen CME-Fixtures. Kamailio-Änderungen nur innerhalb `#!ifdef WITH_STANDORTE` bzw. `WITH_ASTERISK`. Würde eine Härtung die CME-Ausgabe ändern: nicht umsetzen, im Bericht als „braucht Entscheidung des Nutzers“ nennen.
- `ANLAGE=asterisk` ohne Standorte: Verhalten unverändert; alle bisherigen Abläufe der Testanlage bleiben grün.
- Alle neuen Routen nur mit `ANLAGE=asterisk`; Kopplung über die Oberfläche nur mit Agent (`AGENT_URL`). Die Testanlage (ohne Agent) koppelt weiter über `POST /api/anlage/standort/<id>/proxy` (`tests/anlage/einrichten.py`).
- **Kein eigenes Image `telrise-wg`** (bräuchte eine Workflow-Änderung, Entscheidung Max „So lassen“): `wg` läuft weiter aus dem Kamailio-Image. `.github/workflows` nicht anfassen.
- **Beim ersten Koppeln schaltet telrise `STANDORTE=1` selbst ein**, über den vorhandenen Agent-Auftrag `umgebung` (`PUT /umgebung {"STANDORTE": "1"}`). Kein neuer Auftragstyp `standorte`: `umgebung` setzt genau diesen Schlüssel und erzeugt nach `UMGEBUNG_DIENSTE["STANDORTE"]` = kamailio, rtpengine, wg neu (Abweichung vom Entwurf 6.1, im Bericht nennen).
- Kopplungscode: 128 Bit (`secrets.token_urlsafe(16)`), nur sha256 in der DB, einmalig, gültig 1800 s. Standort-Token 256 Bit (vorhanden), nur sha256. Kopplung und Abruf nur über HTTPS (`/client/v1/`, Traefik).
- Befehl für den Standort: `curl -fsSL https://raw.githubusercontent.com/Twiederh/telrise/<IMAGE_TAG>/installation/install.sh | sudo bash -s -- --standort <Code> --zentrale https://<SIP_GW_NAME>` (`main` statt `<IMAGE_TAG>`, wenn der Tag leer ist).
- WireGuard-Endpunkt der Zentrale: `<SIP_GW_NAME>:51820`. Tunnelnetz `WG_NETZ` (Standard `10.99.0`), Zentrale `.1`, Standorte ab `.2`.
- Statusgrenzen (Spec 6.4): Tunnel gesund, wenn der letzte Handshake < 180 s alt ist; Abruf gesund, wenn `zuletzt` < 180 s; Mail bei Tunnelausfall ≥ 600 s, eine je Ausfall, an „Meldung an“ wie B4.
- Nie echte 110/112 wählen; Notruf nur über `NOTRUF_TEST` (Testanlage).
- Keine E-Mail-Adressen und Passwörter in Code, Commits, Doku (Testwerte wie `x@example.de` in Tests sind vorhanden und erlaubt). Token, Code und Kennwort der Notrufleitung nie ins Protokoll (auch nicht ins Protokoll von `install.sh`, das per `tee` mitschreibt).
- Texte, Logs, Kommentare, Commits auf Deutsch; Commit-Trailer `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Selbst committen, nicht pushen (Portainer deployt `main` automatisch).
- DB-Version: heute 7. T2 braucht Version 8. Vor Task 1 `git fetch` und prüfen, ob `origin/main` inzwischen eine Version 8 hat; dann die nächste freie nehmen.
- Tests: `tests/run.sh` (alle) bzw. `tests/run.sh test_<name>`; Testanlage einzeln `PROJEKT=anlagetest-t2 NETZ=172.30.88 STANDORT_NETZ=172.30.89 tests/anlage/los.sh <Abläufe>`, voller Lauf ohne Argumente mit denselben Variablen (im Hintergrund, ~40 min); Installation `tests/installation/los.sh` (~10 min warm).
- Abschluss: `tests/run.sh` grün, voller Lauf `tests/anlage/los.sh` grün (inkl. angehängter `OHNE_EXT=1`/`OHNE_STANDORTE=1`), `tests/installation/los.sh` grün inkl. neuem Ablauf I15.

## Review Focus

1. **Derselbe Code zweimal oder gleichzeitig benutzt** (zweites `install.sh` mit kopiertem Befehl): genau eine Kopplung gelingt, die zweite bekommt 403 und installiert nichts → Test in Task 1 (`koppeln` zweimal) und I15 (zweiter Lauf mit altem Code in anderem Zielordner).
2. **Kopplung, während der Tunnel der Zentrale noch startet** (STANDORTE gerade eingeschaltet, `zentrale.pub` fehlt): 503, der Code bleibt gültig, `install.sh` wiederholt bis 300 s → Test in Task 1 und Task 7.
3. **`wg` der Zentrale wird neu erzeugt** (Update, Änderung einer Einstellung, Agent-Auftrag): Standorte fallen nicht in den Notbetrieb, ein übrig gebliebenes `telrise-wg` ohne Schlüssel führt nicht zur Neustartschleife → Ablauf P18 in Task 2.
4. **`wg` läuft nicht oder `status.json` ist veraltet**: Statusseite zeigt „unbekannt“ bzw. BAD, nie „Tunnel steht“ → Test in Task 3.
5. **Entkoppeln eines laufenden Proxys**: Abruf sofort 401, Peer weg, kein Weg mehr in den Tunnel; erneutes Koppeln desselben Standorts geht → Test in Task 1, I15.
6. **Leitungen nach draußen über Kamailio (Task 6b)**: Ein Anrufer mit bekanntem `line`-Kürzel, aber fremder Adresse, kommt weder über Kamailios Port 5080 noch direkt an Asterisk in den Kontext einer Leitung; echte Anrufe des Amts (UDP/TCP, mit und ohne Anmeldung) klingeln weiter, SDP zum Anbieter trägt `HOST_IP` (nicht die Docker-Adresse) → A1–A17, A19, A20, Unit-Test `pjsip()`.

---

### Task 1: Kopplung in telrise (Code, öffentlicher Endpunkt, STANDORTE einschalten, Limit)

**Files:**
- Modify: `db.py` (Version 8: Spalten an `standort`), `standort_proxy.py`, `push_zentrale.py` (nur `empfaenger()` herausziehen, für Task 3)
- Test: `tests/test_standort_proxy.py`, `tests/test_db.py`, `tests/test_push_zentrale.py`

**Interfaces:**
- Consumes: `standort_proxy.einrichten/entkoppeln/zu_token/daten/dateien_schreiben` (T1), Agent `GET/PUT /umgebung` über den vorhandenen Agent-Client von telrise (wie `umgebung.py`), `auth.client_ip(request)`.
- Produces:
  - Spalten `standort.kopplung_hash TEXT`, `standort.kopplung_bis REAL` (Epoche).
  - `KOPPLUNG_GUELTIG = 1800`.
  - `kopplung_erzeugen(conn, standort_id: int, jetzt: float) -> tuple[str, float]` → `(code, gueltig_bis)`; ersetzt einen offenen Code; `KeyError` bei unbekanntem Standort.
  - `kopplung_verwerfen(conn, standort_id: int) -> None`.
  - `class KopplungUngueltig(Exception)`.
  - `koppeln(conn, code: str, wg_pub: str, jetzt: float) -> dict`: Code über alle Standorte per `hmac.compare_digest` der Hashes suchen, abgelaufen/unbekannt → `KopplungUngueltig`; `TunnelNichtBereit` **bevor** der Code verbraucht wird; sonst in einer Transaktion (`BEGIN IMMEDIATE`) Code löschen und `einrichten()`. Rückgabe = `einrichten()`-Dict plus `endpunkt` (`<SIP_GW_NAME>:51820`), `zentrale_url` (`https://<SIP_GW_NAME>`), `image_tag` (`IMAGE_TAG`), `standort` (ID).
  - `zentrale_url() -> str` (leer ohne `SIP_GW_NAME`), `befehl(code: str, zentrale_url: str, image_tag: str) -> str` (Text aus Global Constraints).
  - `voraussetzung() -> str`: leer, wenn `AGENT_URL` und `SIP_GW_NAME` gesetzt; sonst „Kopplung braucht die Installation mit Dienste-Agent.“ bzw. „Erst ein Zertifikat ausstellen: Proxys erreichen die Zentrale über ihren öffentlichen Namen.“
  - `class Sperre(grenze: int = 10, fenster: float = 60, dauer: float = 300)` mit `gesperrt(ip: str, jetzt: float) -> bool` und `fehlschlag(ip: str, jetzt: float) -> None` (M8; nur im Speicher).
  - Routen (in `register`):
    - `POST /api/anlage/standort/<id>/kopplung`, Body `{"bestaetigt": bool}`: Voraussetzung fehlt → 409 `{ok: false, error}`; `STANDORTE` laut Agent nicht `1` und nicht bestätigt → 409 `{ok: false, bestaetigen: "Der Tunnel zu Standort-Proxys wird eingeschaltet: Kamailio und rtpengine starten neu, laufende Gespräche brechen ab."}`; bestätigt → Agent `PUT /umgebung {"STANDORTE": "1"}`, Antwort enthält `auftrag`. In beiden Erfolgsfällen 200 `{ok, code, befehl, gueltig_bis, auftrag?}` mit `Cache-Control: no-store`.
    - `DELETE /api/anlage/standort/<id>/kopplung` → Code verwerfen.
    - `POST /client/v1/standort/koppeln`, Body `{"code", "wg_pub"}`: gesperrte IP → 429 mit `Retry-After`; `KopplungUngueltig` → 403 „Code falsch, abgelaufen oder schon benutzt.“ (zählt als Fehlschlag); ungültiger Schlüssel → 400; `TunnelNichtBereit` → 503 „Tunnel der Zentrale startet noch, bitte gleich erneut versuchen.“; Erfolg → 200 mit `koppeln()`-Dict, danach `dateien_schreiben`.
    - `GET /client/v1/standort/daten` (vorhanden) bekommt dieselbe `Sperre` (falscher Token = Fehlschlag, gesperrt → 429).
  - Entkoppeln (`DELETE …/proxy`, vorhanden) verwirft auch einen offenen Code.
  - `standort`-Liste der API zeigt `kopplung_bis` (nie den Hash).
  - `push_zentrale.empfaenger(db) -> str`: „Meldung an“ aus dem Dokument `push-zentrale`, sonst E-Mail aus `telrise-acme` (bisherige Logik aus `Wache._melden`, die sie danach benutzt).

- [ ] **Step 1: Tests schreiben** in `tests/test_standort_proxy.py` (Stil der vorhandenen Tests):
  - `kopplung_erzeugen` → Code mit 22 Zeichen, in keiner Spalte im Klartext; `kopplung_bis == jetzt + 1800`; zweiter Aufruf macht den ersten Code ungültig.
  - `koppeln` mit gültigem Code → `wg_ip == "10.99.0.2"`, `endpunkt == "anlage.test:51820"`, `zentrale_url == "https://anlage.test"`; derselbe Code noch einmal → `KopplungUngueltig`; Code nach `jetzt + 1801` → `KopplungUngueltig`.
  - `koppeln` ohne `zentrale.pub` → `TunnelNichtBereit`, danach (Datei angelegt) gelingt derselbe Code.
  - Route `POST /client/v1/standort/koppeln`: 403 falscher Code, 503 Tunnel nicht bereit, 200 Erfolg und `peers.conf` enthält den Schlüssel; elf falsche Codes von derselben IP binnen 60 s → zwölfte Anfrage 429 auch mit gültigem Code; nach 301 s wieder 403/200.
  - Route `POST /api/anlage/standort/<id>/kopplung` mit Agent-Attrappe: `STANDORTE` leer → 409 `bestaetigen`, Agent bekommt nichts; `bestaetigt: true` → Agent bekommt genau `{"STANDORTE": "1"}`, Antwort hat `code`, `befehl` enthält `--standort <code> --zentrale https://anlage.test`; `STANDORTE=1` → kein Agent-Auftrag; ohne `SIP_GW_NAME` → 409 mit Zertifikatstext; ohne `AGENT_URL` → 409.
  - Entkoppeln: danach `GET /client/v1/standort/daten` mit altem Token 401, offener Code ungültig, `peers.conf` ohne den Schlüssel; erneutes Koppeln desselben Standorts gelingt.
  - `tests/test_db.py`: Migration 7 → 8 legt beide Spalten an; Meldungen nennen Stand 8.
  - `tests/test_push_zentrale.py`: `empfaenger()` bevorzugt „Meldung an“, sonst `telrise-acme`; vorhandene Mail-Tests unverändert grün.
- [ ] **Step 2:** `tests/run.sh test_standort_proxy` → FAIL.
- [ ] **Step 3:** Umsetzen (Migration, Funktionen, Routen, `empfaenger`).
- [ ] **Step 4:** `tests/run.sh` → alle grün (auch `test_kamailio_cfg`, `test_umgebung`).
- [ ] **Step 5:** Commit `Standort-Proxy T2: Kopplungscode, öffentlicher Endpunkt, STANDORTE über den Agent`.

### Task 2: Dienst `wg` härten (bleibt beim Neuerzeugen, Reste ohne Schlüssel, nur SIP/RTP im Tunnel, Status)

**Files:**
- Modify: `kamailio/wg.sh`, `docker-compose.anlage.yml`, `installation/docker-compose.yml`, `installation/docker-compose.standort.yml` (Umgebung `RTP_PORTS` für `wg`, siehe unten)
- Modify: `tests/anlage/los.sh` (Befehle `WGNEU`, `WGREST`), `tests/anlage/szenarien.py` (P18, P19), `tests/anlage/docker-compose.test.yml` (falls `wg` der Zentrale `RTP_PORTS` braucht)

**Interfaces:**
- Produces:
  - **M4:** `beenden()` (TERM/INT) entfernt `telrise-wg` und die nft-Tabelle **nicht** mehr. Beim Start mit `STANDORTE=1` bzw. am Standort: gibt es ein eigenes `telrise-wg` (gleicher privater Schlüssel), wird es weiterbenutzt (Adresse per `ip addr replace`, Peers per `syncconf`), nicht gelöscht. Nur ohne `STANDORTE=1` (Zentrale) wird ein eigenes `telrise-wg` samt Tabelle entfernt (wie bisher).
  - **Neustartschleife:** Ein `telrise-wg` ohne privaten Schlüssel (`wg show telrise-wg private-key` = `(none)`) gilt als eigener Rest eines abgebrochenen Starts und wird gelöscht und neu angelegt. Ein `telrise-wg` mit fremdem Schlüssel bleibt unberührt (Exit 1 wie bisher).
  - **M5 (beide Rollen):** nft-Tabelle `inet telrise-wg` mit
    - `forward`: alles mit `iifname "telrise-wg"` oder `oifname "telrise-wg"` verwerfen (ersetzt die Regel „telrise-wg → telrise-wg“; Kamailio und rtpengine im Host-Netz brauchen kein Forwarding).
    - `input` (`iifname "telrise-wg"`): `ct state established,related` annehmen, ICMP-Echo annehmen, TCP 5060 annehmen, UDP `RTP_PORTS` (Bereich der rtpengine dieser Rolle, Standard `40000-40199` wie `rtpengine/entrypoint.sh`) annehmen, sonst verwerfen.
    - Die Tabelle wird bei jedem Start neu geschrieben (`delete table` + Anlegen wie heute).
  - **Status (für Task 3), nur Zentrale:** in jedem Takt `${WG_DATA}/status.json` atomar (0644): `{"zeit": <Epoche>, "peers": {"<öffentlicher Schlüssel>": <Epoche letzter Handshake, 0 = nie>}}` aus `wg show telrise-wg latest-handshakes`.
  - Testanlage: `WGNEU` = `dc up -d --force-recreate --no-deps wg` (Zentrale); `WGREST` = `wg` der Zentrale anhalten, `ip link del telrise-wg` und `ip link add telrise-wg type wireguard` im Netzwerkraum `netz`, `wg` wieder starten.
- Abläufe:
  - **P18:** Anruf LABs1 → LABc verbunden; `WGNEU`; binnen 30 s kein „Zentrale nicht erreichbar“ im Protokoll des Proxys (Befehl `PROXYLOG`), das Gespräch hat weiter Ton, neuer Anruf LABc → LABs1 klingelt; danach `WGREST` → `wg` läuft nach 20 s (`docker inspect` Zustand running, keine Neustarts), Ping `10.99.0.1` aus `standort-wg` geht.
  - **P19:** aus `standort-wg` über den Tunnel: TCP `10.99.0.1:5060` erreichbar, TCP `10.99.0.1:8080` und UDP `10.99.0.1:5080` nicht (Zeitablauf); Route über `10.99.0.1` in das Docker-Netz der Zentrale (`${NETZ}.0/24`, z. B. Asterisk) → Ping scheitert. Von der Zentrale aus TCP `<wg_ip des Proxys>:22` bzw. ein beliebiger anderer Port als 5060 → Zeitablauf.

- [ ] **Step 1:** P18 und P19 in `szenarien.py` schreiben, Befehle in `los.sh`.
- [ ] **Step 2:** `… tests/anlage/los.sh P0 P18 P19` → P18 FAIL (Notbetrieb nach `WGNEU`), P19 FAIL (8080 erreichbar).
- [ ] **Step 3:** `wg.sh` umsetzen; `RTP_PORTS` an `wg` in den drei Compose-Dateien durchreichen, wo `rtpengine` es hat (sonst Standard).
- [ ] **Step 4:** `… tests/anlage/los.sh P0 P1 P2 P5 P6 P9 P18 P19` → ok; `OHNE_STANDORTE=1 … tests/anlage/los.sh S1 A1` → ok; `tests/run.sh` grün (`test_install_compose`).
- [ ] **Step 5:** Commit `Standort-Proxy T2: wg bleibt beim Neuerzeugen, nur SIP und RTP im Tunnel, Status für telrise`.

### Task 3: Zustand je Standort, Statusseite, Mail bei Ausfall

**Files:**
- Create: `standort_status.py`
- Modify: `setupstatus.py` (`evaluate_anlage` neuer Parameter, `register_anlage` holt die Daten), `standort_proxy.py` (Route registrieren), `anlage_asterisk.py` (Wache starten, außer `TELRISE_DEMO`)
- Test: `tests/test_standort_status.py` (neu, in `tests/run.sh` aufnehmen, falls die Liste dort fest ist), `tests/test_setupstatus.py`

**Interfaces:**
- Consumes: `wg/status.json` (Task 2), `standort`-Spalten, `standort_proxy.daten()` (Notrufleitung vor Ort ja/nein), `push_zentrale.empfaenger()` (Task 1), `jitsi.send_mail` wie `push_zentrale.Wache`.
- Produces:
  - `TUNNEL_GESUND = 180`, `ABRUF_GESUND = 180`, `STATUS_ALT = 60`, `AUSFALL_MELDEN = 600`.
  - `wg_status(datadir: Path, jetzt: float) -> dict | None`: Inhalt von `wg/status.json`, `None` wenn fehlt, kaputt oder `zeit` älter als `STATUS_ALT`.
  - `geraete_je_proxy(ul_dump: object, wg_ips: dict[str, int]) -> dict[int, int]`: zählt Kontakte, deren erster Path-Eintrag den Host `<wg_ip>` hat; unlesbare Struktur → `{}`.
  - `kamailio_ul_dump(url: str) -> object | None`: JSON-RPC `ul.dump` an `KAMAILIO_RPC_URL` (Standard `http://<HOST_IP>:5069/RPC`), Zeitlimit 3 s, Fehler → `None`.
  - `bewerten(standorte: list[dict], wg: dict | None, geraete: dict[int, int] | None, notruf: dict[int, bool], jetzt: float) -> list[dict]` je Standort mit `proxy=1`: `{"id", "name", "tunnel": "ok"|"weg"|"unbekannt", "handshake": float|None, "abruf": "ok"|"alt"|"nie", "zuletzt": str|None, "geraete": int|None, "notruf": bool}`. `tunnel` = `unbekannt`, wenn `wg is None`; `weg`, wenn kein Handshake oder älter als `TUNNEL_GESUND`.
  - `GET /api/anlage/standorte/status` → `{ok, standorte: bewerten(...)}`.
  - Statusseite: je Standort mit Proxy eine Zeile `id="standort_<id>"`, `area="Standorte"`, `title=f"Standort {name}"`, `tab="einstellungen"`; OK: „Tunnel steht, Abruf vor <n> s, <k> Geräte angemeldet.“; WARN ohne Notrufleitung vor Ort: „Bei Internetausfall kein Notruf: keine Notrufleitung am Standort.“ (zusätzlich zum übrigen Text), WARN Tunnel weg < 600 s, BAD Tunnel weg ≥ 600 s oder `unbekannt` („Dienst wg meldet keinen Stand.“). `evaluate_anlage(..., standorte_status: list[dict] | None = None)`; `None` = keine Zeilen (bisherige Aufrufe unverändert).
  - `class Wache(db, an, datadir, senden=jitsi.send_mail)` mit `pruefen(jetzt: float) -> None` und `starten()` (Takt 60 s): je Standort Ausfallbeginn merken (erste Prüfung mit `weg`/`unbekannt`), ab `AUSFALL_MELDEN` eine Mail je Ausfall, ohne SMTP (`VM_SMTP_HOST`/`VM_SMTP_USER`) oder Empfänger still nichts, SMTP-Fehler → beim nächsten Takt erneut. Betreff „Standort <Name>: Tunnel unterbrochen“; Text nennt Beginn (TT.MM.JJJJ HH:MM) und die Folge „Telefone dort im Notbetrieb: nur interne Anrufe und Notruf über die Leitung vor Ort.“ (ohne Notrufleitung: „… kein Notruf.“). Rückkehr setzt den Zustand zurück (keine Mail).

- [ ] **Step 1: Tests** in `tests/test_standort_status.py`: `wg_status` mit `zeit` 61 s alt → `None`; `geraete_je_proxy` mit einem `ul.dump`-Beispiel (zwei Kontakte über `10.99.0.2`, einer direkt) → `{2: 2}`; `bewerten`: Handshake 179 s → `ok`, 181 s → `weg`, `wg None` → `unbekannt`, `zuletzt` 200 s → `alt`; Wache: Ausfall 599 s → keine Mail, 600 s → genau eine, 1200 s → keine zweite, Rückkehr und neuer Ausfall → wieder eine; SMTP-Ausnahme → nächster Takt sendet. In `tests/test_setupstatus.py`: Zeilen `standort_<id>` mit OK/WARN/BAD wie oben; ohne Parameter keine Standort-Zeile (bisherige Erwartungen unverändert).
- [ ] **Step 2:** `tests/run.sh test_standort_status test_setupstatus` → FAIL.
- [ ] **Step 3:** Umsetzen.
- [ ] **Step 4:** `tests/run.sh` → grün.
- [ ] **Step 5:** Commit `Standort-Proxy T2: Zustand je Standort, Statusseite und Mail bei Tunnelausfall`.

### Task 4: Karte „Standorte“ mit Kopplung

**Files:**
- Modify: `static/anlage.js` (Tabelle der Standorte im Tab Einstellungen, Zeilen 259–280), ggf. `static/umgebung.js` (Auftrag verfolgen wie bei Einstellungen)

**Interfaces:**
- Consumes: Routen aus Task 1 (`…/kopplung`, `…/proxy`) und Task 3 (`/api/anlage/standorte/status`).
- Verhalten:
  - Spalte „Proxy“ immer sichtbar, wenn `window.UMGEBUNG` (Installation mit Agent) oder ein Standort `proxy` hat. Inhalt: ohne Proxy Knopf „Proxy koppeln“; mit offenem Code „Code gültig bis HH:MM“ und „Verwerfen“; mit Proxy Tunneladresse, Zustand (Badge: `ok` grün „Tunnel steht“, `weg` rot „Tunnel weg seit …“, `unbekannt` grau), Abruf, Geräte, Hinweis ohne Notrufleitung vor Ort, Knopf „Entkoppeln“ (Rückfrage: „Telefone dort gehen in den Notbetrieb, bis der Proxy neu gekoppelt ist.“).
  - „Proxy koppeln“: `POST …/kopplung`; bei 409 `bestaetigen` den Text als Rückfrage zeigen und mit `bestaetigt: true` wiederholen; bei 409 `error` den Text zeigen (Voraussetzung). Erfolg: Feld mit dem Befehl (nur lesbar, Knopf „Kopieren“), Gültigkeit, Hinweis „Auf dem Rechner am Standort als root ausführen. An der Zentrale muss UDP 51820 von außen erreichbar sein (Portweiterleitung).“ Läuft ein Agent-Auftrag, seinen Fortschritt anzeigen wie bei den Einstellungen.
  - Zustand alle 30 s neu laden, solange der Tab offen ist.
- [ ] **Step 1:** Umsetzen.
- [ ] **Step 2:** Im Browser prüfen (Claude Browser, CME-Demo bzw. lokale telrise-Instanz mit `ANLAGE=asterisk`, `TELRISE_ANMELDUNG=offen`, Agent-Attrappe oder ohne): Knopf, Rückfrage, Befehl, Entkoppeln; Konsole ohne Fehler. Was nicht im Browser gesehen werden konnte, im Bericht nennen.
- [ ] **Step 3:** `tests/run.sh` → grün.
- [ ] **Step 4:** Commit `Standort-Proxy T2: Karte Standorte mit Kopplung und Zustand`.

### Task 5: Leitung an den Standort binden (M1)

**Files:**
- Modify: `standort_proxy.py` (`kamailio_standorte`), `kamailio/passwd2htable.py` (Muster `STANDORT`), `kamailio/kamailio.cfg.template` (nur `WITH_STANDORTE`, Block um Zeile 1128)
- Test: `tests/test_standort_proxy.py`, `tests/test_kamailio_cfg.py` (CME unverändert), Testanlage `tests/anlage/szenarien.py` (P17)

**Interfaces:**
- Produces:
  - Datei `standorte` bekommt zusätzlich Zeilen `L<leitung> <standort>` für jede Leitung, deren Standort `proxy=1` hat; `passwd2htable.py --standorte` legt sie als `ln=<leitung>` → `<standort>` in die htable `standort` (Tabelle `standort_wg`).
  - Kamailio: Trägt eine Anfrage aus dem Tunnel `X-Telrise-Leitung: <ln>` und gilt sie als Leitung, aber `$sht(standort=>ln=<ln>)` ≠ `$var(standort)` → `403 Leitung gehört nicht zu diesem Standort`, Protokoll nennt Standort und Leitung (kein Token, kein Kürzel).
- Ablauf **P17:** aus dem Netzwerkraum des Proxys (Quelle = Tunneladresse, wie P13) ein INVITE mit `X-Telrise-Quelle`, `X-Telrise-Leitung: <ID der Amt-Leitung an der Zentrale>` und `line=<Kürzel der Amt-Leitung>` (aus `pjsip show aor`) → 403, kein Kanal `PJSIP/leitung-…` in Asterisk, das Amt bekommt nichts. Gegenprobe: P5 (Fritz!Box am Standort) bleibt grün.

- [ ] **Step 1:** Tests: `kamailio_standorte` enthält `L<id> 2` für die Fritz!Box-Leitung an Standort 2 und keine Zeile für Leitungen ohne Proxy-Standort; `passwd2htable` schreibt `ln=<id>`; P17 schreiben.
- [ ] **Step 2:** `tests/run.sh test_standort_proxy` und `… tests/anlage/los.sh P17` → FAIL.
- [ ] **Step 3:** Umsetzen.
- [ ] **Step 4:** `tests/run.sh` (inkl. `test_kamailio_cfg`) grün; `… tests/anlage/los.sh P5 P10 P13 P15 P16 P17` → ok.
- [ ] **Step 5:** Commit `Standort-Proxy T2: Leitungen nur von ihrem Standort`.

### Task 6: Asterisk-Port 5080: `acl` je Leitungs-Endpunkt

**Files:**
- Modify: `waehlplan.py` (PJSIP-Abschnitte der Leitungen)
- Test: `tests/test_waehlplan.py`, Testanlage `tests/anlage/szenarien.py` (A18)

**Interfaces:**
- Produces (Teil A, immer): Endpunkt einer Leitung am Proxy-Standort bekommt `deny=0.0.0.0/0.0.0.0` und `permit=<HOST_IP>/255.255.255.255` (nur Kamailio, das von `HOST_IP` sendet wie der Endpunkt `[kamailio]`). Ausgabe für alle anderen Leitungen Zeichen für Zeichen wie vorher.
- **Teil B (Provider-Leitungen) ist entschieden (Max, 17.12.: „5080 nur im Docker Netz“) und wird in Task 6b gebaut.** Keine `permit`-Liste aus DNS in Asterisk; die Leitungen gehen über Kamailio.
- Ablauf **A18:** von `fremd` ein INVITE direkt an `HOST_IP:5080` mit dem `line`-Kürzel der Fritz!Box-Leitung (aus `pjsip show aor`) → kein 180/200, kein Kanal `PJSIP/leitung-…` (Asterisk antwortet 403 bzw. 401); Gegenprobe P5, P7 grün.

- [ ] **Step 1:** Test in `tests/test_waehlplan.py`: Leitung an Standort 2 mit `proxy=1` → Endpunkt enthält `deny=0.0.0.0/0.0.0.0` und `permit=<HOST_IP des Tests>/255.255.255.255`; Leitung ohne Proxy-Standort unverändert. A18 schreiben.
- [ ] **Step 2:** `tests/run.sh test_waehlplan`, `… tests/anlage/los.sh A18` → FAIL.
- [ ] **Step 3:** Umsetzen.
- [ ] **Step 4:** `tests/run.sh` grün; `… tests/anlage/los.sh P5 P7 P10 P15 P16 A1 A16 A18` → ok.
- [ ] **Step 5:** Commit `Standort-Proxy T2: Leitungen am Standort nur über Kamailio (acl)`.

### Task 6b: Port 5080 nur im Docker-Netz, Leitungen über Kamailio

Entscheidung Max (17.12.): „5080 nur im Docker Netz“. Asterisk veröffentlicht 5080 nicht mehr auf `HOST_IP`; Leitungen nach draußen laufen in der Signalisierung über Kamailio, wie heute schon die Leitungen am Standort-Proxy. Nur `ANLAGE=asterisk`; mit CME bleibt `kamailio.cfg` Zeichen für Zeichen gleich (alles in `#!ifdef WITH_ASTERISK`). **Medien bleiben unverändert direkt** zwischen Anbieter und den veröffentlichten RTP-Ports von Asterisk (`HOST_IP:40200-40399`), kein rtpengine auf diesem Weg.

**Festlegungen:**
- **Welche Leitungen:** alle Leitungen über UDP oder TCP ohne Proxy-Standort, mit und ohne Anmeldung (Anbieter, Fritz!Box oder TK-Anlage im LAN der Zentrale). Leitungen am Proxy-Standort bleiben wie in T1/Task 5/Task 6 (`transport-udp`, Port 5080 im Container, rtpengine, `ZU_STANDORT`).
- **TLS-Leitungen bleiben direkt** (Asterisk baut die Verbindung über `transport-tls`, Port 5081, selbst auf; der Port war nie veröffentlicht, Anfragen des Anbieters kommen nur über diese Verbindung). Grund: Kamailio bräuchte ein TLS-Client-Profil und bekäme die SDES-Schlüssel zu sehen; am Weg von außen ändert sich nichts. **TLS ohne Anmeldung** wird beim Speichern mit 400 abgelehnt („Leitung über TLS nur mit Anmeldung: ohne Anmeldung erreicht der Anbieter die Anlage nicht.“); das ging schon vorher nicht (5081 nicht veröffentlicht). Bestehende solche Leitungen: Hinweis „bad“, keine PJSIP-Abschnitte (wie `erzeugt()` am Proxy-Standort).
- **Asterisk:** neuer Transport `transport-leitung` (UDP, `bind=0.0.0.0:5082`, nur im Docker-Netz), **ohne `local_net`**, `external_signaling_address=<HOST_IP>`, `external_signaling_port=5080`, `external_media_address=<LEITUNG_MEDIEN_IP>` (telrise-Umgebung, Standard `HOST_IP`; nur die Testanlage setzt die Adresse von Asterisk, weil dort keine Ports veröffentlicht sind). Ohne `local_net` gilt jedes Ziel als „draußen“: Contact und Via nennen `HOST_IP:5080` (= Kamailios Leitungs-Socket), das SDP `HOST_IP` wie bisher. Endpunkt, Registrierung und AOR dieser Leitungen: `transport=transport-leitung`, `outbound_proxy=sip:<HOST_IP>:5064;lr;telrise-ln=<id>` (ohne `telrise-st`), `deny=0.0.0.0/0.0.0.0`, `permit=<HOST_IP>/255.255.255.255`. `transport-tcp` entfällt (TCP geht über Kamailio). `server_uri`/AOR-Contact behalten `;transport=tcp`; Kamailio schickt danach.
- **Kamailio → Anbieter** (`route[ZU_LEITUNG]`, früh in `request_route` vor `GERAET_ADR`): nur von `$si == CME_IP && $sp == 5082`, neue Anfragen mit Route-Parameter `telrise-ln` und ohne `telrise-st`. Route entfernen, `record_route()` bei INVITE/SUBSCRIBE/REFER (doppeltes RR: Asterisk-Seite 5064, Anbieter-Seite 5080), Senden von `udp:HOST_IP:5080` bzw. `tcp:HOST_IP:5080` nach dem `transport` der R-URI. Kein rtpengine, SDP unverändert. Bei REGISTER: Kürzel (`line` aus dem Contact) und Leitung merken; im `onreply_route` bei 200 `$sht(lr=>k=<kürzel>) = <leitung>` und `$sht(lr=>q=<leitung>) = $si` (Adresse, die die Anmeldung bestätigt hat), htable `lr` mit `autoexpire` 600 (Anmeldung alle 120 s).
- **Neue Listen-Sockets** `udp:HOST_IP:5080` und `tcp:HOST_IP:5080` (nur `WITH_ASTERISK`, Variable `LEITUNG_PORT` im Entrypoint, Standard 5080). Port bleibt 5080, damit Portweiterleitungen und Freigaben beim Anbieter gleich bleiben (jetzt Kamailio statt docker-proxy).
- **Anbieter → Anlage** (`route[VON_LEITUNG]`, alles mit `$Ri == HOST_IP && $Rp == 5080`, vor `GERAET_ADR`):
  - Neue Anfrage mit `line` (R-URI, sonst To): nur wenn `$sht(lr=>k=<kürzel>)` bekannt **und** `$si == $sht(lr=>q=<leitung>)`; sonst `403 Leitung unbekannt` (Protokoll: Quelle, Leitung falls bekannt, nie das Kürzel), `route(F2B)` bei öffentlicher Quelle.
  - Neue Anfrage ohne `line`: nur wenn `$si` in htable `lip` (Leitungen ohne Anmeldung, siehe unten); dann `X-Telrise-Amt-Leitung: <id>` anhängen. Sonst 403 wie oben.
  - OPTIONS ohne Benutzer von einer bekannten Anbieteradresse beantwortet Kamailio selbst mit 200.
  - Folgeanfragen: `loose_route()`; sonst 404.
  - Ziel immer `$du = sip:CME_IP:5082;transport=udp` von `udp:HOST_IP:5064`, R-URI (mit `line`) bleibt; `record_route()` bei INVITE/SUBSCRIBE/REFER; eigene Kopfzeilen (`X-Telrise-Geraet`, `X-Telrise-Ziel`, `X-Telrise-Adresse`) entfernen wie in `VON_STANDORT_LEITUNG`. Asterisk erkennt die Leitung am `line`-Parameter (vor jeder Liste, siehe `pjsip.conf`), die `permit`-Regel lässt nur `HOST_IP` zu.
- **Leitungen ohne Anmeldung** (Art `trunk`, TK-Anlage im LAN, Anbieter mit IP-Freischaltung): telrise schreibt `leitungen` (`<ip> <id>`, Volume `softphone`, atomar) mit den IPv4-Adressen von `host` (IP-Literal direkt, sonst A-Einträge), beim Speichern und alle 600 s neu aufgelöst; `passwd2htable.py --leitungen` → htable `lip` (`ip=<ip>` → id), Neuladen alle 20 s wie die anderen Tabellen. Auflösung scheitert: alte Adressen bleiben, Hinweis „warn“ an der Leitung. Asterisk erkennt sie an der Kopfzeile: `[leitung-<id>] type=identify`, `match_header=X-Telrise-Amt-Leitung: <id>`, `pjsip.conf` `endpoint_identifier_order=header,ip`. Kamailio entfernt `X-Telrise-Amt-Leitung` am Anfang von `request_route` aus **jeder** Anfrage (nur `WITH_ASTERISK`), gesetzt wird sie nur in `VON_LEITUNG`.
- **Rückfall, falls Step 1 zeigt, dass Asterisk 20.6 keinen Erkenner `header` hat:** Leitungen ohne Anmeldung werden nicht erzeugt (Hinweis „bad“: „Leitung ohne Anmeldung geht ohne veröffentlichten Port 5080 nicht“), Speichern neuer solcher Leitungen 400; im Bericht als „braucht Entscheidung des Nutzers“. A20 entfällt dann.
- **Compose:** `installation/docker-compose.yml` und `docker-compose.anlage.yml`: `"${HOST_IP}:5080:5080/udp"` am Dienst asterisk entfernen; Kopfkommentare „Ports auf dem Host“: TCP/UDP 5080 = Kamailio (Leitungen). `install.sh`: `PORTS_TCP` um 5080 ergänzen, Prozessname für 5080 beim zweiten Lauf ist `kamailio` statt `docker-proxy`; Hinweis am Ende „UDP 5080“ → „TCP/UDP 5080“. Entrypoint: fail2ban-Jail bekommt bei `ANLAGE=asterisk` zusätzlich 5080 (tcp und udp).
- **Update auf diese Version:** Der alte asterisk-Container hält 5080 bis zum Neuerzeugen; startet Kamailio vorher, scheitert das Binden. Kamailio-Entrypoint wartet deshalb bis 30 s auf freien Port 5080 (Meldung „Port 5080 noch belegt (alter Asterisk?)“), danach Neustart über `restart: unless-stopped`.

**Files:**
- Modify: `waehlplan.py` (`pjsip()`, `erzeugt()`, neue Funktion `leitungen_ohne_anmeldung()`), `anlage_asterisk.py` (Prüfung TLS ohne Anmeldung, Hinweise, Datei `leitungen` schreiben und alle 600 s neu auflösen), `asterisk/etc-anlage/pjsip.conf` (`endpoint_identifier_order`, Kommentar), `kamailio/kamailio.cfg.template` (nur `WITH_ASTERISK`: Listen-Sockets, `ZU_LEITUNG`, `VON_LEITUNG`, htables `lr`/`lip`, Entfernen von `X-Telrise-Amt-Leitung`), `kamailio/entrypoint.sh` (`LEITUNG_PORT`, Datei `leitungen`, Warten auf den Port, fail2ban-Ports), `kamailio/passwd2htable.py` (`--leitungen`), `installation/docker-compose.yml`, `docker-compose.anlage.yml`, `installation/install.sh`, `tests/anlage/docker-compose.test.yml` (`LEITUNG_MEDIEN_IP: ${NETZ}.10` an anlage-web), `tests/anlage/amt/pjsip.conf` + `start.sh` (Endpunkt `trunk` ohne Anmeldung, `identify match=@ANLAGE_IP@`, AOR-Contact `sip:@ANLAGE_IP@:5080`), `tests/anlage/fremd.py` (weitere Weiterleitungen: Port 5098 → `ASTERISK:5082`, 5097 → `HOST_IP:5080`)
- Test: `tests/test_waehlplan.py`, `tests/test_anlage_asterisk.py`, `tests/test_kamailio_cfg.py` (CME unverändert, Asterisk-Variante enthält die Routen), `passwd2htable.py --leitungen` in `tests/test_kamailio_cfg.py`, `tests/test_install_compose.py`, `tests/test_install_sh.py`, Testanlage `tests/anlage/szenarien.py` (A19, A20; A18 aus Task 6 zielt danach auf `ASTERISK:5080`, nicht `HOST_IP:5080`)

**Interfaces:**
- Consumes: `am_proxy()`, `erzeugt()` und die `deny`/`permit`-Ausgabe aus Task 6 Teil A; Muster `ZU_STANDORT`/`VON_STANDORT_LEITUNG`.
- Produces:
  - `waehlplan.pjsip(d, host_ip, medien_ip=None)`: `transport-leitung` wie oben, sobald es eine Leitung über Kamailio gibt; Leitungen über Kamailio mit `outbound_proxy=…;telrise-ln=<id>`, `deny`/`permit`; ohne Anmeldung zusätzlich `identify` mit `match_header`; TLS-Leitungen Zeichen für Zeichen wie vorher.
  - `waehlplan.ueber_kamailio(d, l) -> bool` (nicht am Proxy-Standort, nicht TLS), `waehlplan.leitungen_ohne_anmeldung(d, aufloesen) -> list[tuple[str, int]]`.
  - Datei `<PHONEAPP_DATA_DIR>/leitungen`, htables `lr` (Kamailio selbst) und `lip` (aus der Datei).
- **A19** (Testanlage): (1) LABc über `fremd` (Quelle `.31`) ein INVITE an `ASTERISK:5082` und an `ASTERISK:5080`, R-URI `sip:<NR1>@…;line=<Kürzel von konto1>` → 403 bzw. keine Antwort, kein Kanal `PJSIP/leitung-1-`; (2) dasselbe an Kamailios `HOST_IP:5080` → 403 „Leitung unbekannt“, kein Kanal, Amt-Zähler (`amt/<n>`) unverändert, Protokoll „Leitung unbekannt“ ohne das Kürzel; (3) an `HOST_IP:5080` ohne `line`, R-URI `sip:<NR1>@HOST_IP:5080` → 403; (4) Gegenprobe: `amt_ruft()` → LABa klingelt, Anrufer `+491701234567`; `pjsip show aor konto1` beim Amt zeigt den Contact `…@<HOST_IP>:5080;line=…` (Anmeldung lief über Kamailio).
- **A20** (Testanlage): Leitung 2 auf „ohne Anmeldung“ (`anmelden=0`, Konto bleibt), Amt ruft über Endpunkt `trunk` NR2 an → Gruppe klingelt, Anrufer richtig; LABa wählt über Leitung 2 hinaus → Amt sieht den Anruf auf Endpunkt `trunk` (`CHANNEL(endpoint)` in `amt/<n>`); danach Leitung 2 zurück auf Anmeldung (Grundzustand für die übrigen A-Abläufe).

- [ ] **Step 1 (Vorprüfung, kein Code im Produkt):** In der laufenden Testanlage `pjsip show identifiers` → enthält der Erkenner `header`? Einen Transport ohne `local_net` mit `external_signaling_address` von Hand anlegen und mit `pjsip set logger on` prüfen, dass Contact/Via/SDP an ein Ziel im Docker-Netz die externe Adresse tragen. Ergebnis (ja/nein je Punkt) in den Bericht; bei „nein“ beim Erkenner den Rückfall oben nehmen, bei „nein“ beim Transport anhalten und Max fragen.
- [ ] **Step 2:** Tests schreiben: `test_waehlplan` (Leitung UDP mit Anmeldung → `transport-leitung`, `outbound_proxy` mit `telrise-ln`, ohne `telrise-st`, `deny`/`permit`, kein `identify match=`; TCP-Leitung → kein `transport-tcp`, `server_uri` mit `;transport=tcp`; TLS-Leitung unverändert gegen eine Vorher-Ausgabe; ohne Anmeldung → `identify` mit `match_header`; `transport-leitung` ohne `local_net`, `external_media_address` = `medien_ip`); `test_anlage_asterisk` (TLS ohne Anmeldung → 400 mit Text; Datei `leitungen` mit aufgelöster Adresse über eine Attrappe des Resolvers; Auflösung scheitert → alte Adressen bleiben, Hinweis „warn“); `test_kamailio_cfg` (CME-Ausgabe gleich `tests/daten/kamailio-vorher.cfg`; Asterisk-Variante hat `listen=udp:…:5080`, `route[ZU_LEITUNG]`, `route[VON_LEITUNG]`, `remove_hf("X-Telrise-Amt-Leitung")`); `test_install_compose` (asterisk ohne 5080 in `ports`, in beiden Compose-Dateien); `test_install_sh` (`PORTS_TCP` enthält 5080). A19, A20 schreiben.
- [ ] **Step 3:** `tests/run.sh test_waehlplan test_anlage_asterisk test_kamailio_cfg test_install_compose test_install_sh` und `… tests/anlage/los.sh A19 A20` → FAIL.
- [ ] **Step 4:** Umsetzen (Reihenfolge: `pjsip()` und Transport, Kamailio-Routen und Sockets, Datei `leitungen`/htable `lip`, Compose/`install.sh`, Testanlage).
- [ ] **Step 5:** `tests/run.sh` grün (inkl. `test_kamailio_cfg` mit unveränderter CME-Ausgabe); `PROJEKT=anlagetest-t2 NETZ=172.30.88 STANDORT_NETZ=172.30.89 tests/anlage/los.sh A1 A2 A3 A6 A7 A8 A11 A12 A13 A14 A15 A16 A17 A18 A19 A20 R1 V1 M1 K4 D1 P5 P7 P15 P17` → ok; `OHNE_EXT=1 … los.sh S1 A1 E1` → ok (Leitungen gehen auch ohne `WITH_EXT` über Kamailio).
- [ ] **Step 6:** `tests/installation/los.sh` → grün (I5/I6: Update mit Wechsel von 5080 von Asterisk zu Kamailio; I1: Kamailio bindet 5080).
- [ ] **Step 7:** Commit `Anlage: Port 5080 nur im Docker-Netz, Leitungen über Kamailio`.

**Risiken (in den Bericht):** Anbieter, die eingehend von einer anderen Adresse als der Registrar senden, werden mit 403 abgewiesen (Protokoll nennt beide Adressen, Abhilfe später: zusätzliche Adressen je Leitung); nur gegen das simulierte Amt geprüft, die echte Leitung (Deutsche Giganetz) und eine Fritz!Box im LAN nach dem Ausrollen prüfen. In der Testanlage liegt `HOST_IP` im Docker-Netz und es gibt keine veröffentlichten Ports; dass das SDP in der Installation `HOST_IP` trägt, prüft nur der Unit-Test von `pjsip()`. Leitungen ohne Anmeldung hängen an der DNS-Auflösung (alle 600 s). Docker-Versionen vor 28 lassen Rechner im LAN mit eigener Route ins Docker-Netz Asterisk direkt erreichen; dagegen hilft die `permit`-Regel, für TLS-Leitungen nur das `line`-Kürzel.

### Task 7: Abruf nur über HTTPS, Stack des Standorts mit Ordner statt Volume

**Files:**
- Modify: `kamailio/standort_abruf.py`, `installation/docker-compose.standort.yml`, `tests/anlage/docker-compose.test.yml` (Ausnahme für die Testanlage)
- Test: `tests/test_standort_abruf.py`, `tests/test_install_compose.py`

**Interfaces:**
- Produces:
  - **M6:** `abrufen()` lehnt `zentrale_url` ohne `https://` ab („nur HTTPS“), außer `STANDORT_HTTP_ERLAUBT=1` (nur `tests/anlage/docker-compose.test.yml`, Kommentar „nur Testanlage“). Optional `CA_DATEI` (Umgebung): eigener Vertrauensanker per `ssl.create_default_context(cafile=…)` (nur für den Installationstest mit Pebble).
  - `standort_abruf.py` bei HTTP 429 (Task 1): nächster Versuch nach `Retry-After`, höchstens 300 s.
  - `docker-compose.standort.yml`: `wg` als Ordner `./wg:/data/wg` im Projektordner (`/opt/telrise-standort/wg`, 0700) statt Volume `wg` (install.sh legt dort vorher Schlüssel und `standort.json` ab); `kamailio`/`rtpengine` `./wg:/data/wg:ro`; `wg` bekommt `CA_DATEI: ${CA_DATEI:-}`.
- [ ] **Step 1:** Tests: `http://…` ohne Ausnahme → `RuntimeError` mit „nur HTTPS“, kein Netzzugriff; mit `STANDORT_HTTP_ERLAUBT=1` wie bisher; `CA_DATEI` wird an den Kontext gegeben (Attrappe); 429 mit `Retry-After: 120` → Pause 120. `test_install_compose`: Standort-Stack bindet `./wg`, kein Volume `wg`, `CA_DATEI` am Dienst `wg`.
- [ ] **Step 2:** `tests/run.sh test_standort_abruf test_install_compose` → FAIL.
- [ ] **Step 3:** Umsetzen.
- [ ] **Step 4:** `tests/run.sh` grün; `… tests/anlage/los.sh P0 P7` → ok (Abruf in der Testanlage weiter über HTTP).
- [ ] **Step 5:** Commit `Standort-Proxy T2: Abruf nur über HTTPS, Stack des Standorts mit eigenem Ordner`.

### Task 8: `install.sh --standort`

**Files:**
- Modify: `installation/install.sh`
- Test: `tests/test_install_sh.py`

**Interfaces:**
- Consumes: `POST /client/v1/standort/koppeln` (Task 1), `docker-compose.standort.yml` (Task 7), vorhandene Funktionen `pruefe_system`, `pruefe_ressourcen`, `fremdes_docker`, `docker_installieren`, `bild_da`, `quelle_holen`, `env_wert`, `schreibe_env`-Stil, Protokoll mit `tee`.
- Produces:
  - Aufruf: `install.sh --standort [<Code>] --zentrale <https-URL>`; ohne `--standort` unverändert. Ziel `TELRISE_ZIEL` Standard im Standortzweig `/opt/telrise-standort`, Projekt `telrise-standort`, Protokoll `/var/log/telrise-standort-install.log`. `TELRISE_CA_DATEI` (nur Test): Vertrauensanker für `curl` (`--cacert`) und, nach `<ziel>/wg/ca.pem` kopiert, `CA_DATEI=/data/wg/ca.pem` in `.env`.
  - `wg_schluessel <ordner>`: erzeugt mit `openssl genpkey -algorithm X25519` `private.key` (0600, Base64 der 32 Rohbytes) nur, wenn er fehlt; gibt den öffentlichen Schlüssel (Base64, 44 Zeichen) aus. `openssl` kommt im Standortzweig zu `hilfsprogramme`.
  - `standort_compose_adresse <sha>`: wie `compose_adresse`, Datei `installation/docker-compose.standort.yml` bzw. `<TELRISE_QUELLE>/<sha>/docker-compose.standort.yml`.
  - `standort_koppeln <zentrale> <code> <pub>`: `POST` mit JSON per stdin an curl (Code nicht in der Befehlszeile von curl), 503 → alle 10 s erneut bis 300 s, 403/400/429 → `fehler` mit der Meldung der Zentrale, nichts installiert. Erfolg: schreibt `<ziel>/wg/standort.json` (0600; Felder `zentrale_url`, `token`, `wg_ip`, `zentrale_pub`, `zentrale_wg_ip`, `endpunkt`, `sip_domain`) und gibt `image_tag` aus. Token erscheint nie auf stdout/stderr.
  - `standort_main`: Prüfungen (System, Ressourcen, Docker, Ports TCP/UDP 5060 und UDP 40000–40199 frei bzw. von der eigenen Anlage belegt), `--zentrale` muss `https://` sein; mit Code: Schlüssel, Kopplung, `IMAGE_TAG` = Tag der Zentrale; ohne Code (zweiter Lauf): `standort.json` muss da sein, `IMAGE_TAG` aus `wg/notruf.json` (`image_tag`), sonst der vorhandene; Images `telrise-kamailio` und `telrise-rtpengine` mit `bild_da` prüfen; Compose-Datei holen; `.env` (0600: `IMAGE_TAG`, `IMAGE_PREFIX`, ggf. `CA_DATEI`); `pull`, `up -d --remove-orphans`; warten bis 120 s auf Ping `<zentrale_wg_ip>` (`docker compose exec -T wg ping`) und `wg/abruf.ok`; scheitert das: `fehler` mit Hinweis „An der Zentrale muss UDP 51820 von außen erreichbar sein.“ (Installation bleibt, erneuter Aufruf repariert). Ausgabe am Ende: „Telefone am Standort: Server <LAN-Adresse>:5060, Domain <sip_domain>, Zugangsdaten wie an der Zentrale.“
  - `NUR_ERLAUBT` um `wg_schluessel`, `standort_compose_adresse`, `standort_koppeln` erweitern.
- [ ] **Step 1: Tests** in `tests/test_install_sh.py` (mit Attrappen wie vorhanden): `--nur wg_schluessel` → 44 Zeichen, `private.key` 0600, zweiter Aufruf gleicher Schlüssel; der öffentliche Schlüssel passt zum privaten (Gegenprobe mit `cryptography` X25519, im Testcontainer vorhanden). `standort_koppeln` gegen eine HTTP-Attrappe: 503, 503, 200 → Erfolg, `standort.json` 0600 mit Token, Token nicht in der Ausgabe; 403 → Exit ≠ 0, keine `standort.json`. `--standort` ohne Code und ohne `standort.json` → Fehler „erst koppeln“. `--zentrale http://…` → Fehler.
- [ ] **Step 2:** `tests/run.sh test_install_sh` → FAIL.
- [ ] **Step 3:** Umsetzen.
- [ ] **Step 4:** `tests/run.sh` grün (bisherige Tests von `install.sh` unverändert).
- [ ] **Step 5:** Commit `Standort-Proxy T2: install.sh --standort`.

### Task 9: Ende-zu-Ende I15 (zweiter „leerer Server“ als Standort)

**Files:**
- Modify: `tests/installation/los.sh`, `tests/installation/ablaeufe.py`
- Create: `tests/installation/standort.py` (läuft im Standort-Server), `tests/installation/telefone.py` (läuft im Telefon-Container)

**Interfaces:**
- Aufbau in `los.sh` (nach I14):
  - Netz `telriseinst-lan` `172.28.251.0/24` (LAN des Standorts).
  - `telriseinst-standort`: Image `telriseinst-server`, privilegiert, `DOCKER_REGISTRY` wie der Server, Netze `telriseinst-netz` (`.10`) und `telriseinst-lan` (`.2`), `--add-host anlage.test:<SERVER>` (Endpunkt und Abruf; challtestsrv antwortet nur auf 8053), Mounts `installation`, `tests/installation:/test`. Nach dem Start Standardroute über `172.28.251.1` (der Proxy nimmt die Schnittstelle der Standardroute als LAN; die Zentrale bleibt über die direkte Route erreichbar).
  - `telriseinst-telefon`: Image `telriseinst-server` ohne dockerd, Netze `telriseinst-lan` (`.20`) und `telriseinst-netz` (`.11`), Mounts `tests/anlage:/anlage:ro`, `tests/installation:/test:ro`.
  - Pebble-Wurzel für den Standort: `https://<PEBBLE_IP>:15000/roots/0` (Management-Port), abgelegt im Standort-Server als `TELRISE_CA_DATEI`.
  - Befehle wie in `tests/anlage/los.sh`: `telefone.py` schreibt `TUNNELAUS`/`TUNNELAN` auf stdout, `los.sh` setzt im Standort-Server eine nft-Tabelle, die UDP 51820 verwirft, bzw. löscht sie.
  - Aufräumen (`weg`): Container `telriseinst-standort`, `telriseinst-telefon`, Netz `telriseinst-lan`, Volume `telriseinst-standort-docker`.
- Ablauf **I15**:
  1. `ablaeufe.py i15` (Zentrale): Standort „Außenstelle“ ohne Notrufleitung, Anschlüsse 31 (Zentrale), 41 und 42 (Außenstelle), Telefone `ZT31`, `ST41`, `ST42` mit Zugang. `POST …/kopplung` → 409 `bestaetigen`; mit `bestaetigt` → Auftrag abwarten, `telrise-wg` läuft, `.env` hat `STANDORTE=1`; Antwort hat Code und Befehl mit `--zentrale https://anlage.test`. Code und Zugänge per stdout (JSON) an `los.sh`.
  2. `standort.py installieren` (Standort-Server, Code per stdin): Quelle `<sha>/docker-compose.standort.yml` anlegen, `install.sh --standort <Code> --zentrale https://anlage.test` mit `TELRISE_QUELLE`, `IMAGE_PREFIX`, `AGENT_REGISTRY_HTTP=1`, `TELRISE_PRUEFUNG_ARCH=0`, `TELRISE_CA_DATEI` → Exit 0; drei Container `telrise-standort-*` laufen; `wg/standort.json` und `private.key` 0600; der Token steht nicht im Protokoll von `install.sh`. Derselbe Code noch einmal mit `TELRISE_ZIEL=/opt/telrise-standort-2` → Exit ≠ 0, Ordner ohne `.env`, keine weiteren Container.
  3. `ablaeufe.py i15_status` (Zentrale): binnen 180 s `/api/anlage/standorte/status` mit `tunnel == "ok"`, `abruf == "ok"`, `notruf == false`; `/api/setup` Zeile `standort_<id>` WARN mit „kein Notruf“.
  4. `telefone.py` (Telefon-Container, Zugänge per stdin): `ZT31` meldet sich an `172.28.250.3:5060` an (Quelle `.11`), `ST41` und `ST42` am Proxy `172.28.251.2:5060` (Quelle `.20`, eigene Ports); `ST41` ruft 31 an: `ZT31` klingelt, nimmt an, beide hören die Gegenseite (`Dialog.hears()` wie I12), Auflegen. Dann `TUNNELAUS`, binnen 30 s: `ST41` ruft 42 an, `ST42` klingelt, Gespräch mit Ton in beide Richtungen; dazu `ST41` → 31 bekommt 503. `TUNNELAN`, binnen 70 s ruft `ZT31` erfolgreich `ST41` an.
  5. `ablaeufe.py i15_nach` (Zentrale): Status zeigt `geraete == 2`; zweiter Lauf `standort.py reparieren` (`install.sh --standort --zentrale …` ohne Code) → Exit 0, `wg_ip` und öffentlicher Schlüssel unverändert; Entkoppeln (`DELETE …/proxy`) → Abruf des Standorts im Protokoll „HTTP 401“ binnen 90 s, `peers.conf` ohne den Schlüssel.
- [ ] **Step 1:** Abläufe und Aufbau schreiben.
- [ ] **Step 2:** `tests/installation/los.sh` → I1–I14 grün, I15 zunächst FAIL an der ersten fehlenden Stelle (sonst ist der Test zu schwach).
- [ ] **Step 3:** Fehler in Tasks 1–8 beheben, bis I15 grün ist (gehört dazu).
- [ ] **Step 4:** `tests/installation/los.sh` → „Alle Abläufe grün“.
- [ ] **Step 5:** Commit `Standort-Proxy T2: Ende-zu-Ende-Test I15 mit gekoppeltem Standort`.

### Task 10: Volle Läufe, Bericht, Doku

**Files:**
- Create: `docs/superpowers/specs/2026-12-17-standort-proxy-t2-bericht.md`
- Modify: `CLAUDE.md` (Abschnitt „Standort-Proxy“: T2-Teil im Stil der übrigen; Tabelle „Aufbau“ um `standort_status.py`; „Bauen und Testen“: P17–P19, A18–A20, I15; „Leitungen nach draußen“: Weg über Kamailio, 5080 nur im Docker-Netz, TLS-Leitungen direkt), Kopfkommentare von `tests/anlage/los.sh` und `tests/installation/los.sh`

- [ ] **Step 1:** `tests/run.sh` → alle grün (Zahl notieren).
- [ ] **Step 2:** `PROJEKT=anlagetest-t2 NETZ=172.30.88 STANDORT_NETZ=172.30.89 tests/anlage/los.sh` (ohne Argumente, im Hintergrund) → alle Abläufe grün inkl. `OHNE_EXT=1` und `OHNE_STANDORTE=1`; danach mit denselben Werten `--weg`.
- [ ] **Step 3:** `tests/installation/los.sh` → grün (Dauer notieren).
- [ ] **Step 4:** Bericht: gebaut, Tests mit Zahlen, Abweichungen (Auftrag `umgebung` statt `standorte`, Ordner statt Volume am Standort, `telrise-wg` bleibt nach `docker compose down` bestehen), Task 6b: Ergebnis der Vorprüfung (Erkenner `header`, Transport ohne `local_net`) und die Risiken aus 6b, offen: echte Leitung über Kamailio, M7 (`wg` sieht das ganze Volume `softphone`), `LAN_IP` nicht über den Abruf, Sperre je IP kann einen Proxy hinter derselben NAT-Adresse 5 min aussperren, T3 (echte Geräte, echte Fritz!Box, echter Server mit Portweiterleitung 51820), eigenes Image `telrise-wg` bewusst nicht.
- [ ] **Step 5:** Commit `Standort-Proxy T2: Bericht und Doku`.
