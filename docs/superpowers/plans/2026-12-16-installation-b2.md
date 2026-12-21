# Installation B2: Web, Zertifikate, Zugriff – Umsetzungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Die Installation bekommt Traefik vor telrise, ein Zertifikat (HTTP-01 oder DNS-01) für Web und SIP, Zugriffsregeln (Verwaltung nur aus privaten Netzen, `/client/v1/` von überall) und einen zweiten Faktor (TOTP) für Anmeldungen von öffentlichen Adressen.

**Architecture:** Dienst `traefik` im Installationsstack mit statischer Konfiguration aus dem Repo und einer dynamischen Datei, die telrise (`traefik_dyn.py`) in das Volume `traefik` schreibt (Router, erlaubte Netze, Zertifikat aus `tls/`). `acme.py` bekommt die Methode `http` (lego `--http`, Port 8089 in telrise, Traefik leitet `/.well-known/acme-challenge/` dorthin). Nach jeder Ausstellung schreibt telrise die dynamische Datei neu und setzt über den Agent `SIP_GW_NAME`/`SIP_PUBLIC_DOMAIN`, Kamailio startet mit `WITH_EXT` (TLS 5061). TOTP (`totp.py`, RFC 6238, Standardbibliothek) in `auth.py`, nur im Einmal-/Eigen-Modus.

**Tech Stack:** Traefik v3 (feste Version), Python 3.12 Standardbibliothek, lego (schon im Image), Pebble als Test-CA im Ende-zu-Ende-Test.

**Spec:** `docs/superpowers/specs/2026-12-16-installation-design.md` (§5 ist B2; §8 Tests)

## Global Constraints

- `ANLAGE=cme` bleibt Zeichen für Zeichen gleich: `auth.py`-Verhalten mit `TELRISE_WEB_PASS`/OIDC unverändert (ProxyFix wie heute), `acme.py` mit Methode `dns` (Standard, auch für bestehende Einstellungen ohne Feld `methode`) unverändert; Fixtures unter `tests/daten/`, `kamailio.cfg`-Template, `docker-compose.yml`, `docker-compose.traefik.yml`, `docker-compose.anlage.yml`, `.github/workflows` nicht ändern.
- Keine E-Mail-Adressen, keine Passwörter in Code, Tests, Commits. Deutsche Texte und Commits, Commits enden mit `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Traefik: Image `traefik:v3.3.5` (fest; existiert das Tag nicht, das neueste `v3.3.x` nehmen und im Bericht nennen), Container `telrise-traefik`, feste IP `${NETZ}.14`, Ports `80:80` und `443:443` auf allen Adressen, statische Datei `installation/traefik/traefik.yml` (Entrypoints `web` :80, `websecure` :443, File-Provider `/dyn` mit `watch: true`, kein ACME-Resolver, Dashboard aus, `ping` an).
- Dynamische Datei: `<Volume traefik>/dyn/telrise.yml`, geschrieben nur von `traefik_dyn.py` (atomar per Umbenennen). Router:
  - `telrise-app`: `PathPrefix(/client/v1/)`, Priorität 100, von überall, Middleware Ratenbegrenzung `average 10`, `burst 40`.
  - `telrise-acme`: `PathPrefix(/.well-known/acme-challenge/)` auf Entrypoint `web`, Priorität 200, zu `http://${NETZ}.11:8089`.
  - `telrise`: alles andere, Middleware `ipAllowList` mit `VERWALTUNG_NETZE` (Standard `10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,127.0.0.0/8,fc00::/7`), außer „Verwaltung von außen“ ist an (dann ohne Liste).
  - HTTP (`web`) leitet außer ACME auf HTTPS um, sobald ein Zertifikat da ist; vorher wird HTTP normal bedient (LAN-Zugang ohne Browserwarnung).
  - Zertifikat: `tls.certificates` mit `/data/push/tls/cert.pem` und `key.pem` (Volume `softphone` read-only in Traefik), solange vorhanden; sonst Traefiks eigenes.
- Header für alle Router: `stsSeconds` nur mit Zertifikat, `contentTypeNosniff`, `frameDeny`, `referrerPolicy same-origin` (wie im CME-Stack).
- telrise vertraut `X-Forwarded-For`/`-Proto`/`-Host` nur, wenn die Anfrage von `${NETZ}.14` (Umgebung `TRAEFIK_IP`) kommt; sonst gilt `remote_addr`. Gilt nur im Einmal-/Eigen-Modus; mit `TELRISE_WEB_PASS` oder OIDC bleibt der heutige `ProxyFix` unverändert.
- „Öffentliche Adresse“ = nicht in `VERWALTUNG_NETZE` (gleiche Liste wie Traefik, Python `ipaddress`).
- TOTP: RFC 6238, SHA-1, 6 Ziffern, 30 s, Fenster ±1, Geheimnis 20 Byte, Base32 ohne `=`; Gespeichert im DB-Dokument `anmeldung` als `totp` (Base32) und `totp_letzter` (zuletzt benutzter Zeitschritt, Wiederverwendung abgelehnt). `otpauth://totp/CME-Anlage:admin?secret=…&issuer=CME-Anlage` als QR (vorhandene QR-Erzeugung in telrise benutzen, sonst nur Text).
- „Verwaltung von außen“: Einstellung im DB-Dokument `zugriff` `{"extern": bool}`, Standard aus. Einschalten nur, wenn TOTP eingerichtet ist (sonst 400 „Erst den zweiten Faktor einrichten.“). Ist sie an, verlangt die Anmeldung von einer öffentlichen Adresse den Code; ist sie aus, lehnt telrise Anmeldungen von öffentlichen Adressen mit 403 ab (zweite Sperre hinter Traefik).
- `acme.py`: neues Feld `methode` (`dns` | `http`), lego mit `--http --http.port :8089` bei `http`; Anbieterliste ergänzt um `ipv64` (`IPV64_API_KEY`) – `duckdns` ist schon da. Nach erfolgreicher Ausstellung oder Verlängerung: `traefik_dyn.schreiben(...)` und, wenn ein Agent da ist, `PUT /umgebung {"SIP_GW_NAME": name, "SIP_PUBLIC_DOMAIN": name}` plus Neustart von `kamailio`.
- Agent: `UMGEBUNG_ERLAUBT` um `SIP_GW_NAME`, `SIP_PUBLIC_DOMAIN`, `VERWALTUNG_NETZE` ergänzen (die B1-Fix-Welle hat die beiden SIP-Schlüssel entfernt); `DIENSTE` um `traefik`. Stack-Datei reicht `SIP_GW_NAME`/`SIP_PUBLIC_DOMAIN` an Kamailio und `VERWALTUNG_NETZE`/`TRAEFIK_IP` an web.
- Ports auf dem Host neu: TCP 80, 443 (Traefik), TCP 5060, TCP 5061, UDP 5067 (Kamailio von außen, nur mit `WITH_EXT`). `install.sh` prüft 80/443 als belegt-Fehler mit Hinweis.
- `http://HOST_IP:8080` bleibt im LAN als Rückfallweg (direkter Port von telrise, nur `HOST_IP`).
- Testläufe: `tests/run.sh` ganz grün; `tests/installation/los.sh` grün (neue Abläufe I9–I11).

## Review Focus

1. Anfrage an die Verwaltung von einer öffentlichen Adresse mit gefälschtem `X-Forwarded-For: 192.168.10.5`: bleibt gesperrt (Traefik überschreibt XFF nicht blind; telrise nimmt XFF nur von Traefik) – `test_traefik_dyn` (Konfiguration: `forwardedHeaders.insecure` aus, keine `trustedIPs` am Entrypoint) und `test_auth_totp` (XFF von fremder Adresse ignoriert).
2. TOTP-Code zweimal im selben Zeitschritt, Code aus dem Fenster ±2, leeres Geheimnis: abgelehnt – `test_auth_totp`.
3. Ausstellung per HTTP-01 schlägt fehl (Port 80 nicht erreichbar): altes Zertifikat und dynamische Datei bleiben, Fehler sichtbar, Kamailio nicht neu gestartet – `test_acme_http`.
4. Bestehende `telrise-acme`-Einstellungen ohne Feld `methode` (CME-Stack): weiter DNS, gleiche lego-Argumente wie vorher – `test_acme_http` (Argumentliste gegen die heutige).
5. Zertifikat erneuert: Traefik liefert das neue ohne Neustart, Kamailio übernimmt es (Entrypoint-Schleife, `tls.reload`) – E2E I10.

---

### Task 1: Dynamische Traefik-Datei (`traefik_dyn.py`)

**Files:** Create `traefik_dyn.py`, `tests/test_traefik_dyn.py`.

**Interfaces – Produces:** `traefik_dyn.erzeugen(netz: str, verwaltung_netze: list[str], extern: bool, zertifikat: bool) -> str` (YAML-Text, deterministisch, ohne PyYAML: kleiner eigener Schreiber oder JSON – Traefik liest auch `.json`; dann Datei `cme.json`), `traefik_dyn.schreiben(ziel: Path, **wie_oben) -> bool` (atomar, True wenn geändert), `traefik_dyn.netze_aus_env() -> list[str]` (`VERWALTUNG_NETZE`, Kommas, jede per `ipaddress.ip_network(strict=False)` geprüft, ungültige → ValueError).

- [ ] Tests (rot): Router/Middlewares/Services wie in Global Constraints; ohne Zertifikat keine `tls.certificates`, keine Umleitung auf HTTPS, kein `stsSeconds`; mit Zertifikat Umleitung (außer ACME) und `stsSeconds`; `extern=True` → `telrise` ohne `ipAllowList`, `telrise-app` unverändert; ungültiges Netz → ValueError; zweimal schreiben mit gleichen Werten → False.
- [ ] Umsetzen; `tests/run.sh test_traefik_dyn` grün; Commit.

### Task 2: Traefik im Stack

**Files:** Create `installation/traefik/traefik.yml`; Modify `installation/docker-compose.yml`, `installation/install.sh` (kopiert `traefik/traefik.yml` nach `<ziel>/traefik/`, Portprüfung 80/443), `agent.py` (`DIENSTE`, `UMGEBUNG_ERLAUBT`), `anlage_asterisk.py` (beim Start `traefik_dyn.schreiben` nach `/data/traefik/dyn/`), Tests `test_install_compose.py`, `test_install_sh.py`, `test_agent.py`.

**Interfaces – Consumes:** Task 1. **Produces:** Volume `traefik` (in web unter `/data/traefik`, in traefik unter `/dyn` read-only… Achtung: web schreibt nach `/data/traefik/dyn/cme.json`, traefik liest `/dyn` = Unterordner `dyn` des Volumes – Volume in traefik als `traefik:/data/traefik:ro`, `providers.file.directory: /data/traefik/dyn`).

- [ ] Tests (rot): Compose hat `traefik` mit Image, Container, IP `.14`, Ports 80/443, Volumes `traefik:ro`, `softphone:ro` (Zertifikat), `./traefik/traefik.yml:/etc/traefik/traefik.yml:ro`; web hat `TRAEFIK_IP: ${NETZ}.14`, `VERWALTUNG_NETZE: ${VERWALTUNG_NETZE:-}`, Volume `traefik:/data/traefik`; kamailio hat `SIP_GW_NAME`/`SIP_PUBLIC_DOMAIN` als `${X:-}`; statische Datei ohne `api.insecure`, ohne `forwardedHeaders.insecure`, mit `ping`; install.sh kopiert die Datei und meldet belegte Ports 80/443; Agent kennt `traefik`, `/umgebung` nimmt `SIP_GW_NAME` an.
- [ ] Umsetzen; Tests grün; Commit.

### Task 3: Herkunft der Anfrage und TOTP

**Files:** Create `totp.py`, `tests/test_auth_totp.py`; Modify `auth.py`, `static/login.html`, Karte „Anmeldung und Zugriff“ im Tab Anlage (`static/anlage.html`/`.js` oder eigenes `static/zugriff.js`), Routen in `auth.py` oder neuem `zugriff.py`.

**Interfaces – Produces:** `totp.neues_geheimnis() -> str`, `totp.code(geheimnis: str, zeit: int) -> str`, `totp.pruefen(geheimnis: str, code: str, zeit: int, letzter: int | None) -> int | None` (gibt den benutzten Zeitschritt zurück); `auth.client_ip(request) -> str`; Routen `GET /api/zugriff` (`{"extern", "totp": bool, "verwaltung_netze": [...]}`), `POST /api/zugriff/totp/start` (neues Geheimnis in der Sitzung, `otpauth`-URL und QR), `POST /api/zugriff/totp/bestaetigen` `{"code"}` (speichert erst nach richtigem Code), `DELETE /api/zugriff/totp` (nur mit Passwort, schaltet `extern` mit aus), `PUT /api/zugriff` `{"extern": bool}`.

- [ ] Tests (rot): Testvektoren RFC 6238 (SHA-1, Geheimnis `12345678901234567890`, Zeiten 59, 1111111109, 1111111111, 1234567890, 2000000000 → letzte 6 Ziffern der RFC-Werte); Fenster ±1 ok, ±2 nein; gleicher Zeitschritt zweimal → None; XFF von `TRAEFIK_IP` wird übernommen, von anderer Adresse ignoriert; Anmeldung von öffentlicher Adresse bei `extern` aus → 403; bei `extern` an ohne Code → 401 `{"totp": true}`, mit Code → 200; aus privatem Netz kein Code nötig; `extern` einschalten ohne TOTP → 400; mit `TELRISE_WEB_PASS` sind alle neuen Routen 404 und `ProxyFix` unverändert.
- [ ] Umsetzen (Login-Seite zeigt Codefeld, wenn die Antwort `totp: true` hat); Tests grün; Commit.

### Task 4: Zertifikat per HTTP-01, Übernahme in Traefik und Kamailio

**Files:** Modify `acme.py`, `static/acme.js` (bzw. die vorhandene Oberfläche des Zertifikats), `anlage_asterisk.py` (Haken nach Ausstellung), `dienste.py` (Aufruf Agent `/umgebung` + Neustart `kamailio`), Create `tests/test_acme_http.py`.

**Interfaces – Consumes:** Task 1, Agent-Client aus `dienste.py`. **Produces:** `acme.lego_args(..., methode="dns")` (neuer Parameter mit Standard), Haken `acme.nach_ausstellung: list[Callable[[list[str]], None]]` (telrise registriert im Anlagenbetrieb: dynamische Datei schreiben, Agent setzen, Kamailio neu starten).

- [ ] Tests (rot): `lego_args` mit `methode="http"` enthält `--http`, `--http.port`, `:8089` und keinen `--dns`; ohne `methode` identisch zur heutigen Argumentliste (fester Erwartungswert im Test); gescheiterte Ausstellung ruft keinen Haken; erfolgreiche ruft alle Haken mit den Domains; `ipv64` in der Anbieterliste; Speichern mit `methode=http` und Domain, die kein A-Eintrag auf `HOST_IP` hat → Warnung (nicht Fehler).
- [ ] Umsetzen; Tests grün; Commit.

### Task 5: Ende-zu-Ende I9–I11

**Files:** Modify `tests/installation/los.sh`, `tests/installation/ablaeufe.py`; Create `tests/installation/pebble/` (Konfiguration).

- Pebble (`ghcr.io/letsencrypt/pebble:2.7.0` o. ä., fest) und `pebble-challtestsrv` im Testnetz; Name `anlage.test` per `challtestsrv` auf die Server-IP; telrise vertraut der Pebble-CA über `LEGO_CA_CERTIFICATES` (nur im Test gesetzt, `${X:-}` in der Stack-Datei) und `TELRISE_ACME_SERVER` (lego `--server`, nur wenn gesetzt).
- Traefik-Image in die Testregistry spiegeln (Server hat kein Internet) und `install.sh` per `TRAEFIK_IMAGE` darauf zeigen lassen (Testhilfe, Standard das feste Tag).
- **I9 Zugriff:** Prüfer im äußeren Netz gilt als „öffentlich“ (Test setzt `VERWALTUNG_NETZE` auf das innere Netz des Servers + 127.0.0.0/8): `https://<server>/` → 403, `/client/v1/info` → nicht 403 (401/200), `http://HOST_IP:8080/` aus dem Server → 200; gefälschtes `X-Forwarded-For: 127.0.0.1` vom Prüfer → weiterhin 403.
- **I10 Zertifikat:** Ausstellen per HTTP-01 über die API (angemeldet aus dem Server-Netz), dann `openssl s_client` auf 443 und auf Kamailio 5061 zeigt den Aussteller von Pebble und den Namen `anlage.test`; zweites Ausstellen → neue Seriennummer auf 443 binnen 30 s ohne Neustart von Traefik.
- **I11 Zweiter Faktor:** TOTP einrichten (Code im Test aus dem Geheimnis berechnen), `extern` an; Prüfer meldet sich ohne Code an → 401 `totp`, mit Code → 200, gleicher Code nochmal → 401.
- [ ] Umsetzen; `tests/installation/los.sh` grün (Dauer notieren); Commit.

### Task 6: Doku

**Files:** Modify `README.md` (Abschnitt Installation: Ports 80/443, Zertifikat, Verwaltung von außen, zweiter Faktor), `CLAUDE.md` (Absatz Installation: B2-Fakten kompakt; Testabschnitt I9–I11); Create `docs/superpowers/specs/2026-12-16-installation-b2-bericht.md`.
- [ ] Schreiben, nur was gebaut und geprüft ist; Commit.
