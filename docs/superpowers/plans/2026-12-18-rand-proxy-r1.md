# Rand-Proxy (R1) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ein Rand-Proxy auf einem Server mit fester IP nimmt Provider-Leitungen, Apps von unterwegs, Adressanrufe und `/client/v1` an, reicht alles durch einen von der Zentrale aufgebauten WireGuard-Tunnel weiter und hält im Notbetrieb Apps, abgehende Anrufe, Notruf und eingehende Anrufe an Apps am Leben.

**Architecture:** Der Rand ist ein Standort besonderer Art (`standort.art = 'rand'`, höchstens einer): Kopplung, Tunnel („Zentrale verbindet“), Abruf, Status und Karte der Standorte werden wiederverwendet. Neu sind eine Kamailio-Vorlage `kamailio/rand.cfg.template` (Rolle `rand`), ein Zweig `WITH_RAND` in `kamailio/kamailio.cfg.template` der Zentrale, Leitungseigenschaften (am Rand, Mehrfachanmeldung, Ersatz Zentrale, Reserve) und der Stack `installation/docker-compose.rand.yml`.

**Tech Stack:** Kamailio 5.x (uac/uac_reg, dispatcher, htable, tls, rtpengine, path), rtpengine, WireGuard/nftables (`kamailio/wg.sh`), Traefik v3, Python/Flask (telrise), Asterisk PJSIP, Bash (`installation/install.sh`).

**Spec:** docs/superpowers/specs/2026-12-18-rand-proxy-design.md (nur R1; Grundlagen: …-standort-proxy-design.md, …-standort-zentrale-verbindet-design.md)

## Global Constraints

- Nur `ANLAGE=asterisk`. Mit `ANLAGE=cme` bleibt `kamailio.cfg` Zeichen für Zeichen gleich (`tests/test_kamailio_cfg.py`, `tests/daten/kamailio-vorher.cfg`).
- Ohne Rand (kein Standort mit `art='rand'`) bleibt alles wie heute: Zentrale mit `WITH_EXT`, Standort-Proxys T1/T2/„Zentrale verbindet“ unverändert; bestehende Tests und Abläufe grün.
- Höchstens ein Rand je Installation (400 „Es gibt schon einen Rand-Proxy.“). Kopplung nur im Verfahren „Zentrale verbindet“ (Adresse des Proxys Pflicht beim Rand).
- Tunnel: Netz `WG_NETZ` wie Standorte (Zentrale `.1`, Rand bekommt eine Tunneladresse wie ein Standort). **Abweichung vom Entwurf 4.1 (`WG_RAND_NETZ`), Ruling Claude:** gleiches Netz, damit Kopplung und Filter ohne zweite Schnittstelle bleiben.
- Klartext-Kennwörter der Geräte nie auf dem Rand: nur HA1 (wie `flexisip-passwd`). Erlaubt dort: HA1, Provider-Zugang der Leitungen am Rand, Push-Schlüssel der Geräte, Schlüssel des Push-Versands, Zertifikat. Alle Dateien 0600, nie im Protokoll, nie in argv.
- Notbetrieb-Anmeldung am Rand höchstens 60 s. Notbetrieb: dispatcher OPTIONS alle 5 s, tot nach 2 Fehlschlägen (wie Standort-Proxy).
- Notbetrieb abgehend: Leitung `abgehend` des Anschlusses, sonst erste Leitung am Rand; Ausland, 0900, 118xx nur mit Freigabe des Anschlusses; keine Minutengrenzen. Notruf 110/112 über die Notrufleitung, wenn am Rand, sonst erste Leitung am Rand; Absender `standard`. Nie an einer echten Leitung testen, Notruf nur mit `NOTRUF_TEST`.
- Notbetrieb eingehend: gerufene Nummer → Anschluss → alle Apps der Nummer mit Push; sonst Rufnummer-Feld „Im Notbetrieb an“ (Anschlussnummer), leer = 480.
- Mehrfachanmeldung „ja“: Rand und Zentrale dauernd beide angemeldet; Kamailio der Zentrale nimmt je Anruf nur die erste Kopie (Schlüssel Call-ID; zweite Kopie `482 Merged`), htable-Eintrag 32 s.
- Mehrfachanmeldung „nein“ + „Ersatz Zentrale“: nach `RAND_ERSATZ_NACH` = 300 s Tunnel weg meldet Asterisk direkt an; nach 300 s stabilem Tunnel zuerst Abmelden an der Zentrale, dann übernimmt der Rand. Der Rand meldet eine solche Leitung ab, wenn er die Zentrale 300 s nicht erreicht.
- Reserveleitung eingehend: alle Tischtelefone und Apps aller Anschlüsse außer abgemeldeten Apps („Nicht stören“); abgehend und Notruf normal.
- Leitungen am Rand: Fax nur G.711, T.38 wird für sie nicht erzeugt (`t38` aus). **Überholt 19.12.:** T.38 ab Werk an, auch am Rand, Rückfall auf G.711.
- `/client/v1` durch den Tunnel: telrise glaubt `X-Forwarded-For`/`X-Forwarded-Proto` nur von der Tunneladresse des Rands; Sperren je echter Adresse; `push_key` nur bei https.
- Zertifikat: lego bleibt in telrise der Zentrale (Methode `http`); die HTTP-01-Anfrage erreicht telrise über Traefik des Rands und den Tunnel; Zertifikat und Schlüssel gehen per Abruf an den Rand und gelten intern weiter an der Zentrale (Apps im Büro über Split-DNS). **Ruling Claude** (Entwurf 4.5: „Rand holt selbst“) – ein ACME-Weg statt zweier.
- DB-Version: nächste freie nach `main` (heute 10). Landet `fax-jitsi-ohne-cme` (DB 10) vorher auf `main`, wird umnummeriert (11).
- Neue Oberfläche als eigener Tab „Rand-Proxy“ (Nutzervorgabe: Tabs statt Karten).
- Keine E-Mail-Adressen, keine Passwörter in Code/Doku/Commits; `.github/workflows` nicht ändern (Rand nutzt die vorhandenen Images `telrise-kamailio`, `telrise-rtpengine`, `telrise-push-relay`, `traefik`); Commits deutsch mit `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Testanlage nur mit `PROJEKT=anlagetest-t2 NETZ=172.30.88 STANDORT_NETZ=172.30.89` (Rand-Netz neu: `RAND_NETZ=172.30.87`); nie `anlagetest`/`anlagetest-st` anfassen.

## Review Focus

- Tunnel weg mitten in einem Gespräch über eine Leitung am Rand: Gespräch endet sauber (BYE an beide Seiten nach Medienzeitlimit), keine hängende rtpengine-Sitzung; neue Anrufe sofort im Notbetrieb. Test in Task 7 (RP9).
- Zentrale kommt zurück, App hat noch eine Notbetrieb-Anmeldung am Rand: binnen 60 s wieder über die Zentrale angemeldet, kein doppeltes Klingeln. Test in Task 7 (RP8).
- Gabelnder Provider bei Mehrfachanmeldung schickt dieselbe Call-ID über Rand und direkt: nur ein Klingeln, die zweite Kopie 482, kein F2B. Test in Task 4 (Unit/Kamailio) und Task 7 (RP11).
- Gefälschte Kopfzeilen von draußen am Rand (`X-Telrise-Quelle`, `X-Telrise-Amt-Leitung`, `X-Telrise-Rand`, `X-Forwarded-For` an Traefik): wirkungslos, Zentrale vertraut sie nur vom Rand im Tunnel. Test in Task 3 und Task 7 (RP12).
- Rand-Konfiguration in einer Installation ohne Standorte (`STANDORTE` aus): Kopplung fragt wie bei Standorten nach (409 `bestaetigen`) und schaltet `STANDORTE` per Agent ein. Test in Task 1.

---

### Task 1: Zentrale – Rand als Standortart, Leitungseigenschaften, Abruf, Tab

**Files:**
- Modify: `db.py` (Version 10: `standort.art TEXT NOT NULL DEFAULT 'standort'`, `leitung.mehrfach INTEGER DEFAULT 0`, `leitung.ersatz INTEGER DEFAULT 0`, `leitung.reserve INTEGER DEFAULT 0`, `rufnummer.notbetrieb_an TEXT`), `anlage_asterisk.py` (Standort-/Leitungs-/Rufnummer-API, `daten()`, `hinweise()`), `standort_proxy.py` (`daten()` mit Rand-Block, `kamailio_standorte()`), `static/rand.js` (neu), `static/anlage.html` (Tab „Rand-Proxy“, Felder der Leitung/Rufnummer)
- Test: `tests/test_standort_proxy.py`, `tests/test_anlage_asterisk.py`, `tests/test_db.py`

**Interfaces:**
- Produces: `standort_proxy.rand_id(conn) -> int | None`; `standort_proxy.daten(standort_id, d)` liefert bei `art='rand'` zusätzlich `rand = {"ha1": [{"geraet","nummer","ha1"}], "leitungen": [{"id","kuerzel","server","port","transport","benutzer","kennwort","format","gerufen","mehrfach","ersatz","nummern":[…]}], "anschluesse": [{"nummer","abgehend","ausland","apps":[geraet…]}], "rufnummern": [{"nummer","anschluss","notbetrieb_an"}], "push": {"zentrale_url","schluessel"} | {"apns_key","key_id","team_id"}, "geraete_schluessel": {instanz: schluessel}, "domains": {...}, "sip_gw_name", "sip_domain", "tls": {"cert","key"} | null}`; Datei `standorte` bekommt Zeile `R <id>` (htable `standort` Schlüssel `rand` = Tunneladresse).
- Leitung am Rand = `leitung.standort = <rand_id>` (bestehende Bindung `L<leitung> <standort>`).

- [ ] **Step 1: Tests zuerst** – `test_rand_hoechstens_einer` (zweiter Rand → 400 „Es gibt schon einen Rand-Proxy.“), `test_rand_braucht_adresse` (ohne `proxy_adresse` → 400), `test_rand_daten_ohne_klartext` (Abrufantwort enthält kein Gerätekennwort, nur `ha1` = md5(`<geraet>:<realm>:<kennwort>`)), `test_rand_daten_leitungen_nur_am_rand`, `test_leitung_am_rand_ohne_t38` (pjsip-Ausgabe der Leitung ohne `t38_udptl`), `test_notbetrieb_an_nur_anschluss` (Gruppe → 400), `test_ohne_rand_unveraendert` (Abruf eines normalen Standorts byteweise wie vorher), `test_db_migration_9_10`, `test_rand_ohne_standorte_bestaetigen` (409 `bestaetigen`).
- [ ] **Step 2:** `tests/run.sh test_standort_proxy test_anlage_asterisk test_db` → rot.
- [ ] **Step 3:** Umsetzen. Tab „Rand-Proxy“ (`static/rand.js`): feste Adresse, Koppeln/Verwerfen/Entkoppeln wie Karte „Standorte“ (dieselben Endpunkte, `art: "rand"` beim Anlegen), Zustand aus `/api/anlage/standorte/status`; Leitung: Ort „Zentrale | Rand“, Schalter „Mehrfachanmeldung erlaubt“, „Ersatz Zentrale“ (nur ohne Mehrfach), „Reserve“; Rufnummer: „Im Notbetrieb an“. Karte „Standorte“ blendet den Rand aus.
- [ ] **Step 4:** `tests/run.sh` → alle grün.
- [ ] **Step 5:** Commit „Rand-Proxy: Standortart rand, Leitungseigenschaften, Abruf, Tab“.

### Task 2: Rand-Stack, Tunnel, Abruf, Traefik, install.sh

**Files:**
- Create: `installation/docker-compose.rand.yml` (Projekt `telrise-rand`, Host-Netz: `wg`, `kamailio` mit `KAMAILIO_ROLLE=rand`, `rtpengine` mit `RTPENGINE_ROLLE=rand`, `traefik`, `relay` mit `RELAY_ROLLE=rand`), `installation/traefik/rand.yml`
- Modify: `kamailio/wg.sh` (Rolle `rand` = Standort-Verhalten + Filter: aus dem Tunnel nur TCP 5060, UDP RTP; von außen UDP 51820), `kamailio/standort_abruf.py` (Rand-Block → `/data/wg/rand/` Dateien `ha1`, `leitungen.json`, `anschluesse.json`, `push.json`, `geraete.json`, `tls/cert.pem`, `tls/key.pem`, alle 0600), `rtpengine/entrypoint.sh` (Rolle `rand`: Schnittstellen `ext` = öffentliche Adresse, `tunnel` = wg_ip), `standort_proxy.py` (`TunnelWeg`: von der Rand-Tunneladresse auch `/client/v1/` und `/.well-known/acme-challenge/`; XFF/Proto von dort übernehmen statt löschen), `installation/install.sh` (`--rand <Code> --zentrale-verbindet <Pub>@<WG_IP>`, Ziel `/opt/telrise-rand`, Protokoll `/var/log/telrise-rand-install.log`, Ports TCP 80/443/5060/5061, UDP 5060/51820/RTP prüfen)
- Test: `tests/test_standort_abruf.py`, `tests/test_wg_sh.py`, `tests/test_install_sh.py`, `tests/test_standort_proxy.py`

**Interfaces:**
- Consumes: `daten()`-Rand-Block (Task 1).
- Produces: Dateien unter `/data/wg/rand/` (Formate oben; `ha1` Zeilen `geraet ha1 nummer`), Umgebung `RAND_OEFFENTLICH` (öffentliche IPv4, Standard: Adresse der Standardroute), Traefik am Rand: `:443` `/client/v1/` und `:80` `/.well-known/acme-challenge/` → `http://<zentrale_wg_ip>:8091` mit `X-Forwarded-For`/`-Proto`.

- [ ] **Step 1: Tests zuerst** – Abruf schreibt Rand-Dateien 0600 und nur bei `art=rand`; `TunnelWeg` lässt von der Rand-Adresse `/client/v1/info` durch und übernimmt XFF, von einer Standort-Adresse nicht (404), `/api/…` vom Rand 404; `wg.sh rand` erzeugt Filter mit UDP 51820 von außen; `install.sh --rand` ohne `--zentrale-verbindet` → Fehler „Der Rand-Proxy braucht --zentrale-verbindet“.
- [ ] **Step 2:** rot zeigen. **Step 3:** umsetzen. **Step 4:** `tests/run.sh` grün.
- [ ] **Step 5:** Commit „Rand-Proxy: Stack, Tunnel, Abruf, Traefik, install.sh --rand“.

### Task 3: Kamailio des Rands – Normalbetrieb

**Files:**
- Create: `kamailio/rand.cfg.template`
- Modify: `kamailio/entrypoint.sh` (Rolle `rand`: Vorlage füllen, htables aus `/data/wg/rand/` laden und alle 20 s neu, `uac_reg`-Tabelle aus `leitungen.json`, fail2ban wie `WITH_EXT`), `kamailio/Dockerfile` falls Module fehlen
- Test: `tests/test_kamailio_rand.py` (Vorlage füllen, `kamailio -c` im Container wie `los.sh` es tut)

**Interfaces:**
- Produces (Kopfzeilen zur Zentrale, nur aus dem Tunnel gültig): `X-Telrise-Rand: app|leitung|adresse`, `X-Telrise-Quelle: <ip>:<port>` (Adresse der App draußen), `X-Telrise-Amt-Leitung: <id>` (eingehend von einer Leitung), `X-Telrise-Ziel-Uri: <sip-uri>` (Zentrale → Rand: Adressanruf nach draußen). Path beim Weiterreichen von REGISTER.
- Listen: `tls:<öffentlich>:5061`, `tcp:<öffentlich>:5060`, `udp:<öffentlich>:5060`, `tcp:<wg_ip>:5060`.

- [ ] **Step 1: Tests zuerst** – Vorlage besteht `kamailio -c` mit Beispieldaten; Unit-Prüfung der Vorlage: keine Klartext-Kennwörter, `X-Telrise-*` werden von draußen entfernt (`remove_hf` vor jeder Weitergabe), REGISTER ohne TLS → 403 + F2B.
- [ ] **Step 2:** rot. **Step 3:** umsetzen:
  - Apps: Digest gegen htable `ha1` (`pv_auth_check` mit `$sht(ha1=>…)`), Nummer im To = Nummer des Geräts, sonst 403; REGISTER mit Path an die Zentrale; Antwort 200 → htable `lokal` (Gerät → Contact, Nummer, Push-Parameter).
  - Leitungen: `uac_reg` je Leitung am Rand (bei `mehrfach` oder ohne Ersatzlage immer); eingehend erkannt am `line` der eigenen Anmeldung bzw. Adresse → Zentrale mit `X-Telrise-Amt-Leitung`; abgehend aus dem Tunnel (`ZU_STANDORT` der Zentrale schickt `X-Telrise-Leitung`) mit `uac_auth` an den Provider.
  - Adressen: von draußen (fremde From-Domain an `name@SIP_PUBLIC_DOMAIN`) → Zentrale mit `X-Telrise-Rand: adresse` und `X-Telrise-Quelle`; aus dem Tunnel mit `X-Telrise-Ziel-Uri` → TLS nach draußen (DNS NAPTR/SRV durch Kamailio).
  - Medien: rtpengine `direction=ext direction=tunnel` bzw. umgekehrt, SRTP zu Apps mit `pn-provider` wie Zentrale.
- [ ] **Step 4:** `tests/run.sh test_kamailio_rand` grün. **Step 5:** Commit „Rand-Proxy: Kamailio des Rands (Normalbetrieb)“.

### Task 4: Kamailio der Zentrale – `WITH_RAND`, Mehrfachanmeldung

**Files:**
- Modify: `kamailio/kamailio.cfg.template` (neuer Zweig `#!ifdef WITH_RAND`, nur wenn `WITH_STANDORTE` und Datei `standorte` eine `R`-Zeile hat → `entrypoint.sh` setzt `WITH_RAND`), `kamailio/entrypoint.sh`, `kamailio/passwd2htable.py` (Zeile `R <id>`)
- Test: `tests/test_kamailio_cfg.py` (CME-Ausgabe unverändert, `WITH_RAND` gesetzt nur mit R-Zeile), `kamailio -c` mit/ohne `WITH_RAND`

**Interfaces:**
- Consumes: Kopfzeilen aus Task 3.
- Produces: Zentrale nimmt `X-Telrise-Rand`/`X-Telrise-Amt-Leitung`/`X-Telrise-Quelle` nur von `$sht(standort=>rand)` im Tunnel an (sonst entfernt); `TO_EXT_OUT` mit `WITH_RAND` → Rand mit `X-Telrise-Ziel-Uri` statt eigenem TLS; `FROM_EXT` akzeptiert Anfragen vom Rand wie von draußen (Domainregel, Alias, `X-Telrise-Adresse`), F2B nur am Rand; htable `mehr` (Call-ID, 32 s): zweite Kopie eines eingehenden INVITE von einer Leitung mit `mehrfach` → `482 Merged` ohne F2B.

- [ ] **Step 1: Tests zuerst** – `test_cme_unveraendert`, `test_ohne_rand_wie_vorher` (Ausgabe ohne R-Zeile = Ausgabe vor dem Zweig), `kamailio -c` mit `WITH_RAND` und mit `WITH_RAND`+`WITH_EXT`.
- [ ] **Step 2:** rot. **Step 3:** umsetzen; `WITH_EXT` bleibt mit Rand für TLS intern (Apps im Büro), öffentliche UDP/TCP-Sockets der Zentrale bleiben, werden aber durch den Rand nicht mehr gebraucht. **Step 4:** grün.
- [ ] **Step 5:** Commit „Rand-Proxy: Zweig WITH_RAND in Kamailio der Zentrale, Mehrfachanmeldung“.

### Task 5: Notbetrieb am Rand (Registrar, Push, abgehend, Notruf, eingehend)

**Files:**
- Modify: `kamailio/rand.cfg.template` (Routen `NB_*` nach dem Muster von `standort.cfg.template`), `push-relay/relay.py` (Rolle `rand`: liest `/data/wg/rand/push.json` und `geraete.json`, sonst wie örtlicher Relay mit `pushenc`), `kamailio/entrypoint.sh`
- Test: `tests/test_kamailio_rand.py`, `tests/test_relay.py` (Rolle rand: `enc` Pflicht, ohne Geräteschlüssel kein Klartext-Name), `tests/test_relay_zentral.py` unverändert

**Interfaces:**
- Consumes: Dateien aus Task 2, `lokal` aus Task 3.
- Produces: dispatcher-Satz 1 = Zentrale (`<zentrale_wg_ip>:5060;transport=tcp`); `$var(nb)=1` wenn tot; Notbetrieb-Routen `NB_REGISTER` (bekannte Geräte, `expires` ≤ 60), `NB_RAUS`, `NB_NOTRUF`, `NB_REIN`, `NB_INTERN` (nur direkte Anschlussnummer).

- [ ] **Step 1: Tests zuerst** – Vorlage enthält `max_expires` 60 im Notbetrieb; Freigabeprüfung Ausland (`^00`, `^\+(?!49)`), 0900, 118 nur mit `ausland`; Relay Rolle rand: Push mit `enc` entschlüsselbar (wie `test_push_enc`), ohne Schlüssel → Name leer.
- [ ] **Step 2:** rot. **Step 3:** umsetzen; Anmeldung einer Leitung ohne `mehrfach`: Rand meldet nach 300 s ohne Zentrale ab (`uac_reg_disable` per Timer `rtimer`), nach Rückkehr wieder an, sobald telrise im Abruf `ersatz_aktiv=false` meldet (Task 6).
- [ ] **Step 4:** grün. **Step 5:** Commit „Rand-Proxy: Notbetrieb am Rand“.

### Task 6: Zentrale – Ersatz Zentrale, Reserveleitung, Notbetrieb-Ziel, Zustand

**Files:**
- Modify: `standort_status.py` (Rand: Tunnel, Abruf, Leitungen beim Provider angemeldet laut Rand-Meldung in `abruf`-Anfrage `?leitungen=<id>:<0|1>,…`, Notbetrieb ja/nein; Statusseite Zeile `rand`; Mail ab 600 s), `anlage_asterisk.py` (Ersatz-Automatik: Tunnel > 300 s weg → `registration` der Leitung im pjsip schreiben und `pjsip send register`; 300 s stabil → abmelden, dann Abruf-Feld `ersatz_aktiv=false`), `waehlplan.py` (Reserveleitung: Kontext `von-leitung-<id>` → `Dial` aller Geräte aller Anschlüsse, ohne abgemeldete Apps), `kamailio/standort_abruf.py` (Leitungszustand mitschicken)
- Test: `tests/test_standort_status.py`, `tests/test_anlage_asterisk.py`, `tests/test_waehlplan.py`

**Interfaces:**
- Consumes: Task 1 Felder, Task 5 Abmeldung am Rand.
- Produces: `anlage_asterisk.ersatz_takt(jetzt: float, tunnel_seit: float | None) -> set[int]` (IDs der Leitungen, die die Zentrale gerade selbst anmeldet); Konstante `RAND_ERSATZ_NACH = 300`.

- [ ] **Step 1: Tests zuerst** – `test_ersatz_nach_300s` (299 s weg → leer, 300 s → {id}), `test_ersatz_zurueck_nach_300s_stabil`, `test_ersatz_nicht_bei_mehrfach`, `test_reserve_waehlt_alle` (Wählplan enthält alle Geräte aller Anschlüsse), `test_reserve_notruf_normal`, `test_status_rand_unbekannt_ohne_statusjson`.
- [ ] **Step 2:** rot. **Step 3:** umsetzen. **Step 4:** `tests/run.sh` grün.
- [ ] **Step 5:** Commit „Rand-Proxy: Ersatz Zentrale, Reserveleitung, Zustand“.

### Task 7: Testanlage – Rand mit Netz „draußen“

**Files:**
- Modify: `tests/anlage/docker-compose.test.yml` (Netz `draussen` `${RAND_NETZ}.0/24`; Container `rand` im Netz `draussen` und Tunnel zur Zentrale; Amt und eine Test-App `app_draussen` in `draussen`; Zentrale erreicht `draussen` nur über den Tunnel), `tests/anlage/einrichten.py` (Rand koppeln über die API wie Standort-Abläufe), `tests/anlage/szenarien.py` (Abläufe RP1–RP12), `tests/anlage/los.sh` (`OHNE_RAND=1`-Lauf wie `OHNE_STANDORTE`)
- Test: die Abläufe selbst

Abläufe (je Ton beidseitig per Pegel wie S-Abläufe):
- RP1 Amt → Anschluss mit Tischtelefon innen und App draußen (beide klingeln, App nimmt an)
- RP2 App draußen → Amt (Absender wie `[raus]`)
- RP3 Adressanruf von der Gegenstelle draußen an `name@anlage.test` und zurück
- RP4 `/client/v1/info` über Traefik des Rands (XFF = Adresse der App, `push_key` nur https)
- RP5 Tunnel weg → App draußen ruft Amt (Notbetrieb abgehend), Ausland ohne Freigabe 403
- RP6 Tunnel weg → Amt ruft Anschluss (App klingelt mit Push-Attrappe), Gruppe → Ersatznummer, ohne Ersatz 480
- RP7 Tunnel weg → 110 nur mit `NOTRUF_TEST`
- RP8 Zentrale zurück → App binnen 70 s wieder über die Zentrale, kein Doppelklingeln
- RP9 Tunnel weg mitten im Gespräch → beide Seiten bekommen BYE, rtpengine des Rands ohne offene Sitzung
- RP10 Ersatz Zentrale: Leitung ohne Mehrfach, Tunnel 300 s weg (`RAND_ERSATZ_NACH` in der Testanlage 20 s) → Asterisk meldet direkt an, Amt ruft durch; Tunnel zurück → Rand wieder angemeldet
- RP11 Mehrfachanmeldung, Amt gabelt an beide → ein Klingeln, zweite Kopie 482
- RP12 Fälschungen: `X-Telrise-Quelle`/`X-Telrise-Amt-Leitung` von draußen, `X-Forwarded-For` an Traefik des Rands, SIP aus dem Tunnel von einer Standort-Adresse mit `X-Telrise-Rand` → wirkungslos/403

- [ ] **Step 1:** Abläufe schreiben, `PROJEKT=anlagetest-t2 NETZ=172.30.88 STANDORT_NETZ=172.30.89 RAND_NETZ=172.30.87 tests/anlage/los.sh RP1 … RP12` → rot vor den Fixes, die sie finden.
- [ ] **Step 2:** Fehler beheben (in den Dateien der Tasks 1–6).
- [ ] **Step 3:** voller Lauf `los.sh` (alle Abläufe plus `OHNE_EXT=1`, `OHNE_STANDORTE=1`, `OHNE_RAND=1`) rc 0.
- [ ] **Step 4:** Commit „Testanlage: Rand-Proxy RP1–RP12“.

### Task 8: Installationstest I17, CLAUDE.md, Bericht

**Files:**
- Create: `tests/installation/rand.py`, `docs/superpowers/specs/2026-12-18-rand-proxy-bericht.md`
- Modify: `tests/installation/los.sh` (dritter „leerer Server“ `telriseinst-rand` .14 im Netz „öffentlich“, Zentrale nur mit Ausgang; I17: Kopplung, `install.sh --rand`, App draußen über den Rand angemeldet, Anruf zum Telefon im LAN der Zentrale, Notbetrieb abgehend, Entkoppeln), `CLAUDE.md` (Tabelle „Aufbau“ und Abschnitt unter „Standort-Proxy“), `installation/docker-compose.yml` nur falls Ports nötig
- Test: `tests/installation/los.sh I17`

- [ ] **Step 1:** I17 schreiben, `tests/installation/los.sh I17` → grün nach Fixes.
- [ ] **Step 2:** voller Installationstest grün; `tests/run.sh` grün.
- [ ] **Step 3:** CLAUDE.md und Bericht (getestet / nicht geprüft: echter VPS, echte Leitungen, gabelt Easybell/Giganetz wirklich, Split-DNS).
- [ ] **Step 4:** Commit „Rand-Proxy: Installationstest I17, Bericht, CLAUDE.md“.
