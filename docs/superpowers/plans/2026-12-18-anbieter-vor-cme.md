# Anbieter vor der CME – Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** SIP-Anbieter enden im CME-Stack an Kamailio; Anrufe gehen als E.164 über einen Trunk an die CME, abgehend wählt Kamailio die Leitung nach der Absendernummer.

**Architecture:** telrise pflegt Leitungen im DB-Dokument `trunk` (Tab „Leitungen“) und schreibt zwei Dateien ins Volume `softphone-data`. Kamailio (neues Define `WITH_TRUNK`, nur `ANLAGE=cme`) meldet sich per `uac_reg` an, nimmt Anbieter auf `HOST_IP:5080` und die CME auf `HOST_IP:5065` an und leitet Medien über rtpengine `ext`↔`int` ohne Umrechnung. Die CME-Seite (Dial-Peers) kommt als Zeile mit Vorschau in den Tab Einrichtung.

**Tech Stack:** Python 3 (Flask, telrise), Kamailio 6 (Debian trixie: `uac`, `htable`, `db_text`, `rtpengine`, `topos`), Shell (`entrypoint.sh`), Asterisk als Ersatz-CME und Amt im Test.

**Spec:** `docs/superpowers/specs/2026-12-18-anbieter-vor-cme-design.md`

## Global Constraints

- Nur `ANLAGE=cme`. Ohne aktive Leitung bleibt `kamailio.cfg` Zeichen für Zeichen gleich (`tests/test_kamailio_cfg.py` gegen `tests/daten/kamailio-vorher.cfg` für `set()` und `{"WITH_EXT"}`).
- Ports: `LEITUNG_PORT` 5080 UDP+TCP zu den Anbietern, `TRUNK_PORT` 5065 UDP nur zur CME.
- Transporte zum Anbieter: nur `udp`, `tcp`. Kein TLS.
- Keine Codec-Umrechnung: rtpengine ohne `codec-strip`, `codec-mask`, `transcode`.
- Landesvorwahl `49` fest; Ortsvorwahl je Leitung (Pflicht, Ziffern ohne führende 0, 2–5 Stellen).
- Nummernformate je Leitung: `plus` (`+49…`), `ohneplus` (`49…`), `nullnull` (`0049…`), `national` (`03027…`).
- Gerufene Nummer eingehend je Leitung: `ruri`, `to`, `fest` (feste Nummer = erste Rufnummer der Leitung).
- Absender ohne eigene Leitung: erste Nummer der Standardleitung in From/PAI/PPI; ursprünglicher Anrufer nur im Anzeigenamen des From. Schalter `ablehnen` (global) gilt nie für `110`/`112`.
- Kein Ausweichen auf eine andere Leitung bei Fehlern.
- Kennwörter: verschlüsselt im DB-Dokument (`geheim.Geheim`, Schlüssel wie Kalender: `ANLAGE_KEY_FILE` oder `<cfgdir>/anlage.key`), im Klartext nur in `trunk-uacreg` (0600, Ordner 0700); nie in Protokoll, API-Antwort, Befehlszeile.
- Öffentliche Adresse wie `rtpengine/entrypoint.sh` `public_ip()`: `SIP_PUBLIC_IP`, sonst A-Eintrag von `SIP_GW_NAME`. Ohne Adresse: Aktivieren einer Leitung 400 „Öffentliche IP fehlt“.
- Texte und Protokoll auf Deutsch. Änderungen an der CME nur per Knopf im Tab Einrichtung; `create profile` nie.
- `.github/workflows` nicht anfassen. Neue Umgebungsvariablen in `docker-compose.yml` **und** `docker-compose.traefik.yml`.

## Review Focus

1. Giganetz meldet eingehend nur den Kontonamen in R-URI/To (`gerufen=fest`), Anrufer als `0049…` → Ziel ist die feste Nummer, Anrufer `+49…` (Test in Task 1 und Ablauf TK3).
2. Unterdrückter Anrufer (`From: "Anonymous" <sip:anonymous@…>`) → bleibt `anonymous`, wird nicht zu `+49<vorwahl>anonymous` (Task 1, Task 3).
3. Kennwort mit `:`, Leerzeichen oder `\` → db_text-Zeile trotzdem gültig, Anmeldung klappt (Task 2).
4. Re-INVITE der CME beim Halten mit `m=video 0 RTP/AVP 255` → `FIX_PT` läuft auch auf dem Trunk, kein 488 (Ablauf TK6).
5. Anbieter mit mehreren IPs (sipgate: Namen und sieben Adressen) → jede aufgelöste Adresse wird erkannt; Auflösung alle 600 s neu (Task 1 und Task 4).

---

## File Structure

| Datei | Aufgabe |
|---|---|
| `trunk.py` (neu) | Kern ohne Flask: Prüfen, Nummern umwandeln, Dateien für Kamailio erzeugen |
| `trunk_web.py` (neu) | API `/api/trunk…`, Schreiben der Dateien, Auflösen der Hosts, Status per RPC |
| `static/trunk.js` (neu) | Tab „Leitungen“ |
| `static/tabs.js`, `anlage.py` | Tab `trunk` im CME-Betrieb |
| `kamailio/passwd2htable.py` | `--trunk`, `--uacreg` |
| `kamailio/kamailio.cfg.template` | `#!ifdef WITH_TRUNK` |
| `kamailio/entrypoint.sh` | Define, Port, öffentliche Adresse, Neuladen |
| `setupstatus.py` | Zeile `telrise-trunk` mit Vorschau |
| `tests/test_trunk.py`, `tests/test_trunk_api.py`, `tests/test_trunk_htable.py` | Unit-Tests |
| `tests/trunk/` (neu) | Testaufbau CME-Betrieb: Kamailio, rtpengine, Amt, Ersatz-CME, `los.sh` |

---

### Task 1: Kern `trunk.py`

**Files:**
- Create: `trunk.py`
- Test: `tests/test_trunk.py` (Stil wie `tests/test_domains.py`: einfache `assert`/`check`, läuft über `tests/run.sh test_trunk`)

**Interfaces:**
- Produces:
  - `class TrunkFehler(ValueError)`
  - `pruefen(daten: dict, alt: dict | None = None) -> dict` – normalisiertes Dokument `{"leitungen": [Leitung], "standard": int | None, "ablehnen": bool}`; leeres Kennwortfeld = altes behalten. `Leitung` = `{"id": int, "name", "aktiv": bool, "server", "port": int, "transport": "udp"|"tcp", "anmeldung": bool, "benutzer", "authname", "kennwort", "realm", "vorwahl", "nummern": [str], "format", "gerufen", "absender": ["from","pai","ppi"]}`. `nummern`-Einträge: `+49…` oder Block `+49…X` mit `X` = beliebige Endziffern (`+493027999X`).
  - `normal(nr: str, vorwahl: str) -> str` – `+…` bleibt, `00…`→`+…`, `0…`→`+49…`, Ziffern →`+49<vorwahl>…`; alles andere (z. B. `anonymous`) unverändert.
  - `zum_anbieter(e164: str, format: str) -> str`
  - `leitung_fuer(absender_e164: str, doc: dict) -> int | None`
  - `kamailio_trunk(doc: dict, adressen: dict[int, list[str]], pub_ip: str) -> str` – Zeilen für `--trunk`
  - `kamailio_uacreg(doc: dict, geheim, pub_ip: str) -> str` – Zeilen für `--uacreg`

**Zeilenformat `trunk`** (eine Angabe je Zeile, Leerzeichen getrennt, Kamailio-htable `tk`):
```
L<id> <server> <port> <transport> <format> <vorwahl> <gerufen> <absender,kommagetrennt> <feste_nummer> <hauptnummer>
N<e164> <id>          # einzelne Nummer
B<e164-präfix> <id>   # Block, längster Präfix gewinnt
A<ip> <id>            # aufgelöste Adresse des Anbieters
K<benutzer> <id>      # Kontakt-Benutzer der Anmeldung (Erkennung eingehend)
U<id> <authname> <realm|->   # Digest abgehend (Kennwort steht nur in trunk-uacreg)
S <id>                # Standardleitung
R 1                   # ablehnen
P <pub_ip>
```

- [ ] **Step 1: Tests schreiben**
  - `test_normal`: `normal("+493027999","3027")=="+493027999"`, `normal("00493027999","3027")=="+493027999"`, `normal("03027999","3027")=="+493027999"`, `normal("999","3027")=="+493027999"`, `normal("anonymous","3027")=="anonymous"`, `normal("004315551","3027")=="+4315551"`.
  - `test_zum_anbieter`: `+493027999` → `plus` `+493027999`, `ohneplus` `493027999`, `nullnull` `00493027999`, `national` `03027999`; Ausland `+4315551` → `national` `004315551`.
  - `test_pruefen`: Transport `tls` → `TrunkFehler`; Vorwahl `03027` → Fehler; Nummer `03027999` → Fehler (nur `+49…`); gleiche Nummer in zwei Leitungen → Fehler „Nummer … gehört schon zu …“; `standard` auf unbekannte ID → Fehler; leeres Kennwort mit `alt` behält das alte.
  - `test_leitung_fuer`: Nummer vor Block, längster Block gewinnt, unbekannt → `None`.
  - `test_kamailio_trunk`: enthält `L1 sip.giganetz.de 5060 udp plus 3027 fest from,pai,ppi +493027999 +493027999`, `A217.10.68.150 2`, `S 1`; inaktive Leitung fehlt ganz; kein Kennwort im Text.
  - `test_kamailio_uacreg`: Kennwort steht drin, nur für `anmeldung` und `aktiv`; Contact-Adresse `pub_ip:5080`.
- [ ] **Step 2:** `tests/run.sh test_trunk` → FAIL (Modul fehlt).
- [ ] **Step 3:** `trunk.py` mit obigen Signaturen; `kamailio_uacreg` liefert die Spaltenwerte als Tab-getrennte Zeilen (`l_uuid r_username r_domain realm auth_username auth_password auth_proxy expires flags reg_delay socket contact_addr`), `auth_proxy` = `sip:<server>:<port>;transport=<tp>`, `expires` 600, `socket` `<tp>:HOST_IP:5080` als Platzhalter `${HOST_IP}` (setzt `passwd2htable.py`).
- [ ] **Step 4:** `tests/run.sh test_trunk` → PASS.
- [ ] **Step 5:** Commit `Leitungen vor der CME: Kern (Prüfen, Nummern, Dateien für Kamailio)`.

### Task 2: `passwd2htable.py --trunk` und `--uacreg`

**Files:**
- Modify: `kamailio/passwd2htable.py`
- Test: `tests/test_trunk_htable.py`

**Interfaces:**
- Consumes: Zeilenformate aus Task 1.
- Produces: `trunk(src, dbdir) -> int` schreibt Tabelle `trunk` (htable `tk`, Schlüssel = erstes Wort, Wert = Rest); `uacreg(src, dbdir, host_ip) -> int` schreibt db_text-Tabelle `uacreg` mit Kopfzeile der Kamailio-Version (`l_uuid(str) l_username(str) l_domain(str) r_username(str) r_domain(str) realm(str) auth_username(str) auth_password(str) auth_ha1(str,null) auth_proxy(str) expires(int) flags(int) reg_delay(int) contact_addr(str,null) socket(str,null)`; beim Bauen gegen `/usr/share/kamailio/dbtext/kamailio/uacreg` des Images abgleichen). Dazu schreibt `uacreg` die Tabelle `trunk_auth` (0600, htable `tka`, Schlüssel `P<id>` → Kennwort) für `uac_auth` abgehend. Beide drucken `changed`/`unchanged`.

- [ ] **Step 1: Tests**: ungültige Zeilen fallen weg; `:` und `\` im Kennwort werden für db_text escaped (`\:`, `\\`) und die Tabelle hat genau so viele Spalten wie die Kopfzeile; zweiter Lauf mit gleicher Datei → `unchanged`; Dateien `uacreg` und `trunk_auth` 0600, `P<id>` enthält das Kennwort unverändert.
- [ ] **Step 2:** `tests/run.sh test_trunk_htable` → FAIL.
- [ ] **Step 3:** Implementieren, `main()` um beide Schalter ergänzen; `write_tables` für `trunk`, eigene Schreibfunktion mit `os.open(..., 0o600)` für `uacreg`.
- [ ] **Step 4:** PASS.
- [ ] **Step 5:** Commit.

### Task 3: Kamailio `WITH_TRUNK` und Entrypoint

**Files:**
- Modify: `kamailio/kamailio.cfg.template`, `kamailio/entrypoint.sh`, `tests/test_kamailio_cfg.py`

**Interfaces:**
- Consumes: Tabellen `trunk`, `uacreg` (Task 2); Dateien `${TRUNK_FILE:-/data/push/trunk}`, `${TRUNK_UACREG_FILE:-/data/push/trunk-uacreg}`.
- Produces: Protokollzeilen `Leitung <id>: Anruf von <e164> an <e164>`, `Leitung <id>: hinaus an <ziel>`; RPC `uac.reg_dump` für Task 4.

Entrypoint:
- `WITH_TRUNK` nur bei `ANLAGE=cme` und mindestens einer `L`-Zeile in der Datei; dann `listen=udp:${HOST_IP}:${LEITUNG_PORT} advertise <pub>:5080`, `listen=tcp:… advertise …`, `listen=udp:${HOST_IP}:${TRUNK_PORT}` (Standard 5065). Öffentliche Adresse mit derselben Funktion wie `rtpengine/entrypoint.sh` `public_ip()` (in beide Entrypoints kopieren ist erlaubt; Kommentar „gleich wie rtpengine“); fehlt sie, Warnung und ohne `WITH_TRUNK`.
- Neuladen im 20-s-Takt: `--trunk` → `htable.reload tk`; `--uacreg` geändert → `uac.reg_reload`. Kommt die erste Leitung dazu oder ändert sich die öffentliche Adresse, beendet sich der Entrypoint (Docker startet neu), wie bei `WG_WARTET`.
- F2B für `LEITUNG_PORT` wie bei `EXT_UDP_PORT` (nftables-Regel um 5080 ergänzen, nur mit `WITH_TRUNK`).

Vorlage (alles in `#!ifdef WITH_TRUNK`):
- `modparam("uac","reg_db_url","text:///<DBDIR>")`, `reg_contact_addr` `<pub>:5080`, `reg_timer_interval` 60, `auth_username_avp`/`auth_password_avp`/`auth_realm_avp`; htable `tk=>size=8;dbtable=trunk;…`.
- In `request_route` vor `route(AST_CONTACT)`: `route(TRUNK_VON_ANBIETER); route(TRUNK_VON_CME);` – beide kehren zurück, wenn Socket nicht passt.
- `route[TRUNK_VON_ANBIETER]` (`$Rp == LEITUNG_PORT`): Leitung über `$sht(tk=>A$si)` oder `$sht(tk=>K$rU)`; sonst 403 + `route(F2B)` (nie für bekannte Adressen). Entfernt `X-Telrise-*`, `P-Asserted-Identity`, `P-Preferred-Identity`, `Remote-Party-ID`. Ziel nach `gerufen`, Anrufer per Umwandlung wie `trunk.normal` (`anonymous` unverändert), `uac_replace_from`, R-URI `sip:<ziel>@CME_IP:CME_PORT`; Ziel keine Nummer der Leitung → 404. `record_route()`, `force_send_socket(udp:HOST_IP:TRUNK_PORT)`, `route(FIX_PT)`, rtpengine `direction=ext direction=int replace-origin replace-session-connection` ohne Codec-Flags.
- `route[TRUNK_VON_CME]` (`$Rp == TRUNK_PORT`): `$si != CME_IP` → verwerfen ohne Antwort. Absender PPI → PAI → `$fU`, umgewandelt; `$sht(tk=>N…)`, sonst längster `B…`, sonst `S` bzw. 403 wenn `R 1` und Ziel nicht `110`/`112`. Hauptnummer der Standardleitung, wenn keine eigene. R-URI und Absender ins Format der Leitung, Kopfzeilen nach `absender`, `t_on_failure("TRUNK_AUTH")`, Socket nach Transport, rtpengine `direction=int direction=ext`.
- `failure_route[TRUNK_AUTH]`: bei 401/407 und noch nicht versucht: AVPs aus `uacreg`-Daten der Leitung (`$sht(tk=>U<id>)` für Benutzer/Realm, `$sht(tka=>P<id>)` für das Kennwort aus Task 2, nie geloggt), `uac_auth()`, `t_relay()`.
- Folgeanfragen: in `WITHINDLG` greift topos/`loose_route`; Socket für Anbieter-Seite wie `LEITUNG_SOCKET` (eigene Route `TRUNK_SOCKET`, weil `LEITUNG_SOCKET` nur in `WITH_ASTERISK` steht).

- [ ] **Step 1: Tests in `tests/test_kamailio_cfg.py`**: CME ohne/mit `WITH_EXT` unverändert (besteht schon, muss weiter grün sein); für `{"WITH_TRUNK"}` und `{"WITH_TRUNK","WITH_EXT"}`: Routen `TRUNK_VON_ANBIETER`, `TRUNK_VON_CME`, `failure_route[TRUNK_AUTH]` vorhanden; in `TRUNK_VON_ANBIETER` `remove_hf("P-Asserted-Identity")` und `route(F2B)`; kein `transcode`/`codec-strip` im ganzen Text; kein `xlog` mit `$sht(tka`; `WITH_TRUNK` zusammen mit `WITH_ASTERISK` wird nicht ausgewertet (Entrypoint setzt es nie, Test prüft den Entrypoint per `grep`).
- [ ] **Step 2:** `tests/run.sh test_kamailio_cfg` → FAIL.
- [ ] **Step 3:** Vorlage und Entrypoint ändern.
- [ ] **Step 4:** `tests/run.sh test_kamailio_cfg` → PASS; `kamailio -c` im Image mit `WITH_TRUNK` (Weg wie `tests/anlage/los.sh` „check“: `docker run … kamailio-entrypoint check` mit `ANLAGE=cme` und Beispieldateien) → „config file ok“.
- [ ] **Step 5:** Commit.

### Task 4: telrise: API, Dateien, Tab „Leitungen“

**Files:**
- Create: `trunk_web.py`, `static/trunk.js`
- Modify: `telrise.py` (registrieren im CME-Zweig neben `voicemail.register`), `static/tabs.js` (Tab `{ id: "trunk", label: "Leitungen", parts: [top("#trunk-card")] }` nach `dialpeers`, Karte über die Liste der Karten-Skripte wie `jitsi-card`), `anlage.py` (`TABS_CME` + `"trunk"`), `docker-compose.yml`, `docker-compose.traefik.yml` (Kamailio: `TRUNK_PORT`, `LEITUNG_PORT`; web: nichts Neues außer `SIP_PUBLIC_IP` wo noch fehlend)
- Test: `tests/test_trunk_api.py` (Flask-Testclient wie `tests/test_domains_api.py`)

**Interfaces:**
- Consumes: `trunk.pruefen`, `trunk.kamailio_trunk`, `trunk.kamailio_uacreg`, `geheim.Geheim`, `db.open_db(cfgdir).get/put("trunk")`.
- Produces:
  - `register(app, cfgdir: Path, data_dir: Path, rpc_url: str) -> None`
  - `GET /api/trunk` → Dokument ohne Kennwörter (`"kennwort_gesetzt": true`), dazu `"pub_ip"`, `"neustart_noetig": bool`.
  - `PUT /api/trunk` → 200 mit Dokument wie GET, 400 `{"error"}` bei `TrunkFehler`, 400 „Öffentliche IP fehlt“.
  - `GET /api/trunk/status` → `{"<id>": "angemeldet"|"Fehler <text>"|"ohne Anmeldung"|"unbekannt"}` aus `uac.reg_dump` (JSON-RPC wie `standort_status.rpc_url()`), Fehler → alle `unbekannt`.
  - Hintergrundfaden alle 600 s: Hosts auflösen (`socket.getaddrinfo`, nur IPv4), Datei `trunk` neu schreiben, wenn sich Adressen ändern.

- [ ] **Step 1: Tests**: PUT gültig → Dateien `trunk` und `trunk-uacreg` geschrieben, `trunk-uacreg` 0600; GET enthält kein Kennwort, auch nicht verschlüsselt; PUT mit leerem Kennwort behält das alte (Datei unverändert); ungültiges PUT → 400, Dateien unverändert; ohne `SIP_PUBLIC_IP` und ohne `SIP_GW_NAME` und `aktiv` → 400 „Öffentliche IP fehlt“; Status bei nicht erreichbarem RPC → `unbekannt`; Host mit zwei IPs (gepatchtes `getaddrinfo`) → zwei `A`-Zeilen; mit `ANLAGE=asterisk` gibt es die Routen nicht (404).
- [ ] **Step 2:** `tests/run.sh test_trunk_api` → FAIL.
- [ ] **Step 3:** `trunk_web.py` implementieren; Dateien atomar (tmp + `replace`), Ordner 0700. `static/trunk.js`: Tabelle der Leitungen (Name, Server, Nummern, Zustand aus `/status` alle 10 s), Formular je Leitung mit den Feldern aus dem Entwurf 5.1, Kennwortfeld leer = unverändert, Auswahl Standardleitung, Schalter „Ohne passende Absendernummer ablehnen“, Hinweis bei `neustart_noetig` („Kamailio startet beim nächsten Abgleich neu, laufende Gespräche brechen ab“) und Hinweis „Am Router UDP/TCP 5080 auf cme-server weiterleiten“.
- [ ] **Step 4:** PASS; Tab im Browser mit `TELRISE_DEMO` ansehen (eine Leitung anlegen, Kennwort leer lassen, Fehlermeldung bei doppelter Nummer).
- [ ] **Step 5:** Commit.

### Task 5: Tab Einrichtung: Zeile `telrise-trunk`

**Files:**
- Modify: `setupstatus.py` (`cme_rows`, `fix_lines`), `tests/test_setupstatus.py`

**Interfaces:**
- Consumes: `ports(env)` erweitert um `"trunk": int(env.get("TRUNK_PORT") or 5065)`; Dokument `trunk` (nur: gibt es eine aktive Leitung).
- Produces: Zeile `{"id": "telrise-trunk", "area": "CME", "title": "Trunk zu telrise (Leitungen, Kamailio :5065)", "tab": "trunk"}`; `OFF` ohne aktive Leitung, `OK` wenn URI-Klasse und beide Dial-Peers da sind.

`fix_lines("telrise-trunk", cfg, env)` erzeugt (freie Tags über `free_tag`, Name `TELRISE-TRUNK` über `free_name`):
```
voice class uri TELRISE-TRUNK sip
 host ipv4:<HOST_IP>
dial-peer voice <tag_ein> voip
 description telrise Leitungen eingehend
 session protocol sipv2
 incoming uri via TELRISE-TRUNK
 voice-class codec 3
 dtmf-relay rtp-nte
 no vad
dial-peer voice <tag_aus> voip
 description telrise Leitungen abgehend
 <corlist/destination/max-conn/media-class/asserted-id/options-ping/codec wie Dial-Peer 1, aus cfg gelesen>
 preference <Dial-Peer-1-preference + 1>
 session protocol sipv2
 session target ipv4:<HOST_IP>:<trunk>
 session transport udp
```
Ohne Dial-Peer 1 (kein sipgate-Trunk erkannt per `is_trunk`): feste Werte `voice-class codec 3`, `media-class 8999`, `voice-class sip asserted-id ppi`, `preference 2`, kein `destination` (Hinweis in der Zeile „Ziel-Nummern von Hand“).

- [ ] **Step 1: Tests** mit der vorhandenen Beispielkonfiguration in `tests/test_setupstatus.py`: Zeilen wie oben, `translation-profile outgoing stripzero` kommt **nicht** mit, `media-class 8999` kommt mit, `preference 2` bei Dial-Peer 1 mit `preference 1`; Zustand OK, wenn die erzeugten Zeilen in der cfg stehen; `OFF` ohne aktive Leitung.
- [ ] **Step 2:** FAIL. **Step 3:** implementieren. **Step 4:** PASS.
- [ ] **Step 5:** Commit.

### Task 6: Testaufbau im CME-Betrieb (`tests/trunk/`)

**Files:**
- Create: `tests/trunk/docker-compose.yml`, `tests/trunk/los.sh`, `tests/trunk/cme/` (Asterisk als Ersatz-CME: `pjsip.conf`, `extensions.conf`, `manager.conf`), `tests/trunk/amt/` (zwei Ämter = zwei Asterisk mit eigener IP, aus `tests/anlage/amt/` abgeleitet, Konten `giganetz` mit Registrierung und „nur Kontoname“, `easybell` ohne Registrierung), `tests/trunk/ablaeufe.py`
- Reuse: `tests/anlage/sipclient.py` nur, wenn ohne Änderung nutzbar.

Netz `172.30.90.0/24` (Projekt `trunktest`), Kamailio und rtpengine mit fester IP statt Host-Netz (`HOST_IP` = Container-IP), `ANLAGE=cme`, `CME_IP` = Ersatz-CME, `SIP_PUBLIC_IP` = Kamailio-IP. Ersatz-CME: Endpunkt `kamailio` (Quelle Kamailio:5065), Kontext gibt eingehende Anrufe auf `Echo()` bzw. legt nach 2 s auf, abgehend per AMI-Originate mit gesetztem PPI. Codecs: Amt `g722,alaw`, Ersatz-CME `g722,alaw` → im SDP beider Seiten `G722` zuerst.

Abläufe (`los.sh [TK1 …]`, Ausgabe wie `tests/anlage/los.sh`):
- TK1 Anmeldung `giganetz` → `/api/trunk/status` = `angemeldet` binnen 30 s.
- TK2 Eingehend über `easybell` (Adresse): Ersatz-CME sieht R-URI `+49…` und From `+49…`, G722 im SDP, Echo kommt zurück.
- TK3 Eingehend über `giganetz` mit Kontoname und Anrufer `0049…` → Ziel = feste Nummer, Anrufer `+49…`.
- TK4 Abgehend mit PPI aus `easybell`-Nummer → kommt am Amt `easybell` an; mit `giganetz`-Nummer → Amt `giganetz` (mit Digest 407 → `uac_auth`); unbekannte Nummer → Standardleitung mit Hauptnummer; `ablehnen` an → 403, `110` trotzdem durch.
- TK5 Fremde Adresse auf 5065 → keine Antwort; fremde Adresse auf 5080 → 403, `F2B:` im Protokoll.
- TK6 Halten der Ersatz-CME mit `m=video 0 RTP/AVP 255` → 200, Ton danach weiter.
- TK7 Unterdrückter Anrufer → From-Benutzer `anonymous` an der Ersatz-CME.
- TK8 Protokoll von Kamailio und telrise enthält kein Kennwort (`grep` nach den Testkennwörtern, eins davon mit `:` und Leerzeichen).

- [ ] **Step 1:** Aufbau und `los.sh` schreiben, Abläufe erst rot sehen (vor Task 3 nicht möglich; hier: mit fehlerhaftem Ziel einmal rot prüfen).
- [ ] **Step 2:** `tests/trunk/los.sh` → alle TK grün; `tests/run.sh` grün; `tests/anlage/los.sh S1 A1 A19` grün (Betrieb ohne CME unberührt).
- [ ] **Step 3:** Commit.

### Task 7: Doku und Abschluss

**Files:**
- Modify: `CLAUDE.md` (Zeile in „Aufbau“, Abschnitt „Leitungen vor der CME (18.12.)“ mit Weg, Ports, Grenzen, Getestet/Nicht geprüft, Befehl `tests/trunk/los.sh` unter „Bauen und Testen“), `README.md` (Portweiterleitung 5080, Einrichtung)
- Create: `docs/superpowers/specs/2026-12-18-anbieter-vor-cme-bericht.md`

- [ ] **Step 1:** Doku schreiben; „Nicht geprüft“ nennt mindestens: echte Leitungen Giganetz/easybell, echte CME, Aufzeichnung über den neuen Dial-Peer, T.38, TCP zum Anbieter.
- [ ] **Step 2:** Commit und Push des Branches `anbieter-vor-cme` (nicht `main`: Push auf `main` startet den Stack neu).
