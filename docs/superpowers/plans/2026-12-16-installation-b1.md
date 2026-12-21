# Installation B1: Skript und Dienste-Agent – Umsetzungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ein Befehl installiert die Anlage ohne CME auf einem leeren Debian/Ubuntu; ein Dienste-Agent (einziger Prozess mit Docker-Zugriff) bietet telrise Status, Protokoll, Neustart, Module, Update, Zurück und Sicherung.

**Architecture:** `installation/install.sh` (Bash) prüft das System, installiert Docker, legt `/opt/telrise` mit `docker-compose.yml` (aus `installation/`), `.env` und Einmal-Passwort an und startet. `agent.py` läuft im telrise-Image mit Docker-CLI und Compose-Plugin, spricht HTTP mit Token und führt nur fest verdrahtete `docker compose`-Aufrufe aus. telrise zeigt im Tab Anlage die Karte „Dienste und Updates“.

**Tech Stack:** Bash, Python 3.12 (Standardbibliothek, Flask in telrise), Docker Compose v2 mit Profilen.

**Spec:** `docs/superpowers/specs/2026-12-16-installation-design.md` (§4 ist B1)

## Global Constraints

- `ANLAGE=cme` bleibt Zeichen für Zeichen gleich; alle Fixtures unter `tests/daten/` unverändert; `kamailio.cfg`-Template, `docker-compose.yml`, `docker-compose.traefik.yml`, `docker-compose.anlage.yml` und `.github/workflows` nicht ändern.
- Keine E-Mail-Adressen, keine Passwörter in Code, Tests, Commits.
- Sprache: deutsche UI-Texte, Meldungen, Kommentare, Commit-Messages; Commits enden mit `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Installationsziel `/opt/telrise` (Variable `TELRISE_ZIEL`), Compose-Projektname `cme`, Container `telrise-anlage-<dienst>`; nie Namen des CME-Stacks (`telrise-kamailio` …).
- Images immer mit festem Tag = Commit-SHA (`IMAGE_TAG`), nie `latest`; Präfix `IMAGE_PREFIX` (Standard `ghcr.io/twiederh`).
- Agent: Port 9095, feste IP `${NETZ}.13`, `Authorization: Bearer <AGENT_TOKEN>`; Dienste- und Modullisten fest; `docker` nur mit Argumentlisten (`subprocess.run([...])`, nie `shell=True`).
- Module mit Container: `sprache` (Dienst `sprache`), `aufzeichnung` (Dienst `recorder`), `abschrift` (Dienst `whisper`); als Compose-Profile über `COMPOSE_PROFILES` in `.env`.
- Sicherung: Volumes `config softphone kamailio asterisk spool` + `.env` + `docker-compose.yml` nach `<ziel>/sicherungen/<YYYYmmdd-HHMMSS>-<sha7>.tar.gz`, höchstens 5 behalten; SQLite vorher per `VACUUM INTO`.
- Einmal-Passwort: 12 Zeichen aus `ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789`, Datei `einmal-passwort` im Konfigurationsordner von telrise (`VM_CONFIG_DIR`, im Stack Volume `config` → `/data/asterisk`), Rechte 0640.
- Neues Passwort ≥ 10 Zeichen, gespeichert als scrypt-Hash (`hashlib.scrypt`, n=2**14, r=8, p=1, 16 Byte Salz) im DB-Dokument `anmeldung`.
- Docker-CLI im telrise-Image: aus `docker:27-cli` kopiert (`docker` und Plugin `docker-compose`), feste Version.
- Testläufe: `tests/run.sh` ganz grün; `tests/installation/los.sh` grün.

## Review Focus

1. Zweiter Lauf von `install.sh` auf einer laufenden Anlage: darf `.env`-Geheimnisse und Daten nicht ändern, nur ergänzen und `up -d` – Test I2.
2. Update auf eine Version, deren telrise nicht gesund wird: automatisch zurück auf die alte Version mit alten Daten – Test I6.
3. Agent mit falschem/fehlendem Token, unbekanntem Dienst, Pfad mit `../`, Wert mit Zeilenumbruch in `/umgebung`: 401/400, nichts ausgeführt – `test_agent`.
4. Zwei Aufträge gleichzeitig (Update und Sicherung): laufen nacheinander, nicht verschränkt – `test_agent`.
5. Anmeldung mit dem Einmal-Passwort nachdem ein eigenes gesetzt ist: abgelehnt; CME-Stack mit `TELRISE_WEB_PASS` unverändert – `test_auth_einmal`.

---

### Task 1: Anmeldung mit Einmal-Passwort und eigenem Passwort

**Files:** Modify `auth.py`, `static/login.html` (falls nötig), `telrise.py` (Übergabe des Konfigurationsordners); Create `tests/test_auth_einmal.py`.

**Interfaces – Produces:** `auth.passwort_hash(pw: str) -> str` (Format `scrypt$<salz-hex>$<hash-hex>`), `auth.passwort_pruefen(pw: str, h: str) -> bool`; Route `POST /api/auth/passwort` `{"alt": "...", "neu": "..."}`; `/api/auth/info` liefert zusätzlich `passwort_setzen: bool`.

- [ ] Test (rot): ohne `TELRISE_WEB_PASS`, Datei `einmal-passwort` vorhanden → `POST /auth/local` mit `admin`/Einmal-Passwort 200 und `/api/auth/info.passwort_setzen == true`; jede `/api/…`-Anfrage außer `/api/auth/*` → 403 `{"error": "Bitte zuerst ein eigenes Passwort setzen."}`; `POST /api/auth/passwort` mit 9 Zeichen → 400; mit 10 → 200, Datei gelöscht, Hash im Dokument `anmeldung`; danach Einmal-Passwort → 401, neues → 200. Ohne Datei und ohne Hash → Login 401 (kein offener Zugang!). Mit `TELRISE_WEB_PASS=x`: Verhalten wie heute, `passwort_setzen` fehlt oder false, Route `/api/auth/passwort` → 404.
- [ ] Umsetzen; Login-Seite zeigt nach Anmeldung mit Einmal-Passwort ein Formular „Neues Passwort“ (zweimal eingeben).
- [ ] `tests/run.sh test_auth_einmal` und alle vorhandenen `test_auth*` grün; Commit.

### Task 2: Agent-Kern

**Files:** Create `agent.py`, `tests/test_agent.py`; Modify `Dockerfile` (Docker-CLI).

**Interfaces – Produces:**
- `agent.DIENSTE = ("web","asterisk","kamailio","rtpengine","relay","sprache","recorder","whisper","agent")`, `agent.MODULE = {"sprache": "sprache", "aufzeichnung": "recorder", "abschrift": "whisper"}`, `agent.UMGEBUNG_ERLAUBT = ("SIP_DOMAIN","SIP_GW_NAME","SIP_PUBLIC_DOMAIN","TELRISE_PUBLIC_URL","SMTP_HOST","SMTP_PORT","SMTP_USER","SMTP_PASSWORD","SMTP_FROM","WHISPER_URL")`.
- `class Agent(ziel: Path, token: str, docker: Callable[[list[str]], tuple[int,str]], github: Callable[[str], bytes], registry: Callable[[str,str], bool])` – alle Außenwirkungen über die drei Aufrufbaren (im Test Attrappen).
- `Agent.app()` → WSGI-App (Standardbibliothek `wsgiref`, keine neue Abhängigkeit) mit den Routen aus Entwurf §4.4.
- `env_lesen(p) -> dict`, `env_setzen(p, werte: dict)` (bewahrt Reihenfolge und Kommentare, atomar, 0600).
- `versionen(github, registry, bilder) -> list[dict]` (`{"sha","datum","titel"}`, nur Commits mit allen Images, ≤ 20).
- Aufträge: `{"id","art","zustand": "wartet|läuft|fertig|fehler","schritte":[…],"meldung"}` in `<ziel>/agent/auftraege.json`; ein Worker-Thread.

- [ ] Tests (rot) mit Attrappe für `docker`, die die Argumentlisten aufzeichnet: Token fehlt/falsch → 401 und kein Aufruf; `/protokoll/unbekannt` und `/protokoll/..%2Fx` → 400; `/protokoll/web?zeilen=5000` → zeilen auf 2000 begrenzt, Aufruf `["compose","-p","cme","--project-directory",<ziel>,"logs","--no-color","--tail","2000","web"]`; `PUT /module {"an":["sprache","x"]}` → 400; `{"an":["sprache","abschrift"]}` → `.env` hat `COMPOSE_PROFILES=sprache,abschrift`, dann `up -d --remove-orphans`; `PUT /umgebung {"SMTP_HOST":"a\nb"}` → 400, `{"FOO":"1"}` → 400, gültig → in `.env`, andere Zeilen unverändert; Update: Reihenfolge Sicherung → Compose-Datei des SHA geladen (github-Attrappe) → `IMAGE_TAG` → `pull` → `up -d` (ohne `agent`) → Healthcheck; Healthcheck-Attrappe scheitert → Zurück: alte Compose-Datei, alter Tag, Sicherung eingespielt, Auftrag `fehler` mit Meldung; Update und Sicherung gleichzeitig angestoßen → Schritte nicht verschränkt; Sicherungen > 5 → älteste gelöscht; `versionen` überspringt Commits mit fehlendem Image.
- [ ] Umsetzen. Sicherung: `docker run --rm -v cme_<vol>:/q/<vol>:ro -v <ziel>/sicherungen:/z <telrise-image> tar …`; SQLite: vorher `docker compose exec -T web python -c "<VACUUM INTO /data/asterisk/sicherung.db>"`, die Datei gehört in die Sicherung und wird danach gelöscht. Einspielen analog mit `tar -x` in leere Volumes (Dienste vorher `stop`, danach `up -d`). `--nachfolger`: wartet 3 s, `compose up -d agent`.
- [ ] Healthcheck des Updates: `GET http://${NETZ}.11:8080/healthz` (feste IP von web, siehe Task 3) bis 300 s.
- [ ] `Dockerfile`: `COPY --from=docker:27-cli /usr/local/bin/docker /usr/local/bin/docker` und `/usr/local/libexec/docker/cli-plugins/docker-compose`; `docker version --format '{{.Client.Version}}'` im Build prüfen.
- [ ] `tests/run.sh test_agent` grün; ganze Suite grün; Commit.

### Task 3: Stack-Datei für Installationen

**Files:** Create `installation/docker-compose.yml`, `tests/test_install_compose.py`.

**Interfaces – Produces:** Dienstnamen wie `agent.DIENSTE`; Projekt `name: cme`; `container_name: telrise-anlage-<dienst>`; feste IPs `${NETZ}.10` asterisk, `.11` web, `.12` sprache, `.13` agent; web bekommt `AGENT_URL=http://${NETZ}.13:9095` und `AGENT_TOKEN`.

- [ ] Test (rot, liest YAML mit `yaml` falls im Testimage, sonst kleiner Parser – prüfen, was `tests/Dockerfile` hat): gleiche Umgebungsvariablen je Kerndienst wie `docker-compose.anlage.yml` (Liste erlaubter Abweichungen im Test: `AGENT_URL`, `AGENT_TOKEN`, Container-Namen, Profile, Volume-Präfixe); `sprache`/`recorder`/`whisper` haben `profiles` laut `agent.MODULE`; kein Dienst außer `agent` hat `docker.sock`; `agent` hat keine `ports`; jedes `image:` endet auf `:${IMAGE_TAG:?…}` (kein Standardwert `latest`) außer `whisper` mit fester Version.
- [ ] Datei schreiben (Kopfkommentar wie in `docker-compose.anlage.yml`: was `.env` enthält). whisper: `onerahmet/openai-whisper-asr-webservice:v1.9.1` (vorher per ghcr/hub-Manifest prüfen, dass das Tag existiert; sonst das neueste vorhandene feste Tag), `ASR_ENGINE: faster_whisper`, `cpus: 2`, `cpu_shares: 128`; `WHISPER_URL` für asterisk/recorder `${WHISPER_URL:-}` (B3 setzt ihn beim Einschalten).
- [ ] Commit.

### Task 4: Installationsskript

**Files:** Create `installation/install.sh`, `tests/test_install_sh.py`.

**Interfaces – Produces:** Shell-Funktionen (aufrufbar mit `bash installation/install.sh --nur <funktion> <args>`): `pruefe_system`, `pruefe_ports`, `waehle_version`, `schreibe_env`, `einmal_passwort`, `freies_netz`, `host_ip`. Umgebung: `TELRISE_ZIEL`, `TELRISE_QUELLE`, `IMAGE_PREFIX`, `TELRISE_PRUEFUNG_ARCH`, `TELRISE_OS_RELEASE` (Pfad statt `/etc/os-release`, für Tests).

- [ ] Tests (rot, `subprocess` mit bash im Testcontainer): `pruefe_system` mit os-release Debian 12/13, Ubuntu 22.04/24.04 → ok; Debian 11, Alpine → Exit ≠ 0 und deutsche Meldung; `schreibe_env` erster Lauf → alle Schlüssel aus Entwurf §4.1 Schritt 4, Rechte 0600, Geheimnisse 64 Hex-Zeichen; zweiter Lauf mit vorhandener `.env` → bestehende Werte unverändert, fehlende ergänzt; `einmal_passwort` → 12 Zeichen aus dem Alphabet; `freies_netz` mit belegten 172.30.0–2 (Attrappe `ip`) → `172.30.3`; `waehle_version` mit Attrappen-Antworten (Dateien unter `TELRISE_QUELLE`) → neuester Commit mit allen Images.
- [ ] Skript schreiben: Hauptablauf §4.1 Schritte 1–6, `set -euo pipefail`, Protokoll per `tee`. Docker-Installation über `download.docker.com` (Schlüssel nach `/etc/apt/keyrings/docker.asc`). Mit `TELRISE_QUELLE` (Verzeichnis) kommen Compose-Datei und Versionsliste von dort. Ausgabe am Ende: `http://<HOST_IP>:8080` (wenn privat) und das Einmal-Passwort, Hinweis auf Ports.
- [ ] `shellcheck` falls im Testimage verfügbar, sonst `bash -n`; Commit.

### Task 5: Karte „Dienste und Updates“ in telrise

**Files:** Create `dienste.py` (Client), `static/dienste.js`; Modify `anlage_asterisk.py` (Registrierung nur wenn `AGENT_URL` gesetzt), `static/anlage.html`; Create `tests/test_dienste.py`.

**Interfaces – Consumes:** Agent-API (Task 2). **Produces:** Routen `GET /api/dienste` (Status + Versionen), `POST /api/dienste/neustart/<dienst>`, `GET /api/dienste/protokoll/<dienst>`, `POST /api/dienste/update` `{"version"}`, `POST /api/dienste/zurueck`, `POST /api/dienste/sicherung`, `GET /api/dienste/auftrag/<id>`, `PUT /api/dienste/module` (für B3). Alle nur für Admins, Fehler des Agents als deutsche Meldung (Agent nicht erreichbar → 503 „Dienste-Agent nicht erreichbar“).

- [ ] Tests (rot) gegen eine Agent-Attrappe (lokaler HTTP-Server im Test): Weitergabe von Token, Zeitlimit 5 s, 503 ohne Agent, Dienstnamen werden vor dem Weiterreichen gegen die Liste geprüft. Ohne `AGENT_URL`: keine Routen, keine Karte (Testanlage unverändert).
- [ ] Karte: Version (7 Zeichen + Datum), „Update auf …“ (Auswahl aus Versionen, Bestätigung mit Hinweis „Gespräche brechen ab“), „Zurück zur vorigen Version“ (Bestätigung: „Änderungen seit dem Update gehen verloren“), Sicherungen (Liste, „Jetzt sichern“), Dienste (Zustand, Neustart, Protokoll in einem `<pre>`), Fortschritt langer Aufträge per Abfrage alle 2 s.
- [ ] `tests/run.sh` ganz grün; Commit.

### Task 6: Ende-zu-Ende-Test der Installation

**Files:** Create `tests/installation/los.sh`, `tests/installation/Dockerfile` (debian:12 mit systemd-freiem dockerd-Start), `tests/installation/ablaeufe.py`.

- [ ] Aufbau: Registry-Container `telriseinst-registry` (`registry:2`) im eigenen Netz; Images aus dem Repo bauen (`docker build` wie `tests/anlage/docker-compose.test.yml`) und als `<registry>/cme-*:alt` und `:neu` pushen (für „neu“ eine sichtbare Änderung, z. B. Label); Repo-Kopie mit einer Versionsliste (alt, neu) als `TELRISE_QUELLE`. Container `telriseinst-server` (privilegiert, eigenes dockerd mit `--insecure-registry`) führt `install.sh` mit `TELRISE_PRUEFUNG_ARCH=0`, `IMAGE_PREFIX`, `TELRISE_QUELLE` aus (Version „alt“).
- [ ] Abläufe: I1 Installation endet mit Exit 0, `/healthz` 200, Ausgabe enthält das Einmal-Passwort; I2 zweiter Lauf: `.env` byteweise gleich, Daten erhalten (vorher angelegter Anschluss noch da); I3 Anmeldung mit Einmal-Passwort, Passwort setzen, Einmal-Passwort danach abgelehnt; I4 Modul `sprache` an → Container läuft, aus → weg; I5 Update auf „neu“ → Version neu, Anschluss noch da, Sicherung vorhanden; I6 Update auf eine kaputte Version (Image `web` startet nicht) → automatisch zurück, Anlage auf vorheriger Version gesund; I7 „Zurück“ nach I5 → wieder „alt“, Daten von vor dem Update; I8 Agent von außen (Port 9095 am Host) nicht erreichbar.
- [ ] Aufräumen per `trap` (alle `telriseinst-*` Container, Netze, Volumes), `BLEIBT=1` wie in `tests/anlage/los.sh`.
- [ ] Lauf grün; Commit.

### Task 7: Doku

**Files:** Modify `README.md` (Abschnitt „Installation auf einem eigenen Server“), `CLAUDE.md` (Tabelle Aufbau, Absatz „Installation (B1, …)“, Testabschnitt `tests/installation/los.sh`); Create `docs/superpowers/specs/2026-12-16-installation-b1-bericht.md` (was geht, was offen, Abweichungen).
- [ ] Schreiben, nur was gebaut und geprüft ist; Commit.
