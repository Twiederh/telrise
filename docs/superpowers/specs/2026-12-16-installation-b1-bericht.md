# Bericht: Installation B1 (Skript und Dienste-Agent)

Stand 16.12.2026. Zum Plan `docs/superpowers/plans/2026-12-16-installation-b1.md`, Entwurf `docs/superpowers/specs/2026-12-16-installation-design.md` §4, Teilprojekt 3, Teil B, erster Schritt.

## Ergebnis
Ein Befehl richtet die Anlage ohne CME auf einem leeren Debian oder Ubuntu ein. Ein Dienste-Agent (einziger Prozess mit Docker-Zugriff) bietet telrise Status, Protokoll, Neustart, Module, Update, Zurück und Sicherung. Im Tab Anlage gibt es die Karte „Dienste und Updates“.

Auf dem Branch `installation`, nicht in `main`, nicht ausgerollt. Mit `ANLAGE=cme` (Standard) ändert sich nichts: `docker-compose.yml`, `docker-compose.traefik.yml`, `docker-compose.anlage.yml`, `kamailio.cfg`-Template, `.github/workflows` und alle Fixtures sind unberührt.

Noch B1: Die Verwaltung läuft über HTTP auf Port 8080 im LAN. Traefik, Zertifikate und zweiter Faktor kommen mit B2, der Assistent mit B3, der zentrale Push mit B4.

## Was gebaut ist
- **Anmeldung (`auth.py`, `telrise.py`, `static/login.html`):** Ohne `TELRISE_WEB_PASS` und mit `ANLAGE=asterisk` gilt `admin` mit dem Einmal-Passwort (12 Zeichen, Datei `einmal-passwort`, 0640) oder dem scrypt-Hash im Dokument `anmeldung`. Nach dem Einmal-Passwort kommt „Neues Passwort setzen“ (mindestens 10 Zeichen, nicht gleich dem bisherigen); danach ist die Datei weg und das Einmal-Passwort abgelehnt. Bis dahin sperrt telrise alle `/api/` außer `/api/auth/` mit 403, Basic-Auth ist im Einmal-Modus aus. Mit `TELRISE_WEB_PASS` (CME-Stack, Testanlage) alles wie vorher.
- **`agent.py`:** HTTP auf Port 9095 mit Bearer-Token, feste Listen für Dienste, Module und Umgebungsschlüssel, `docker` nur mit Argumentlisten. Routen wie Entwurf §4.4. Aufträge nacheinander in einer Warteschlange (`agent/auftraege.json`). Update mit Sicherung, Healthcheck und automatischem Zurück, Zurück, Sicherung (`VACUUM INTO`, 5 behalten plus die des letzten Updates, nur für root: 0700/0600), Nachfolger-Container für das Selbst-Update. Versionsliste 10 min zwischengespeichert; `/update` antwortet sofort, die Prüfungen laufen im Auftrag. Die Docker-CLI 27.5.1 mit Compose-Plugin kommt aus `docker:27.5.1-cli` ins telrise-Image (`Dockerfile`).
- **`installation/docker-compose.yml`:** Projekt `cme`, Container `telrise-anlage-*`, Netz `anlage` mit festen IPs (.10 Asterisk, .11 telrise, .12 sprache, .13 agent), Module als Profile (`sprache`, `aufzeichnung`, `abschrift`), whisper mit fester Version.
- **`installation/install.sh`:** Prüfung (System, Ressourcen, Ports), Docker CE aus dem offiziellen Repository (Schlüssel und Fingerabdruck geprüft), Versionswahl über GitHub und Registry, `.env` mit Zufallsgeheimnissen, Einmal-Passwort ins Volume, `pull`, `up -d`, `/healthz`. Sperre per `flock`, Protokoll nach `/var/log/telrise-install.log` (0600), zweiter Lauf ändert nichts an `.env` und Daten.
- **`dienste.py`, `static/dienste.js`, `static/anlage.html`:** Client für den Agent, Routen nur mit `AGENT_URL`, Karte mit Version, Update, Zurück, Sicherungen, Diensten (Neustart, Protokoll). Sie übersteht den telrise-Neustart beim Update.
- **Tests:** `tests/test_auth_einmal.py`, `test_agent.py`, `test_install_compose.py`, `test_install_sh.py`, `test_dienste.py`, `tests/installation/` (Ende-zu-Ende).

## Geprüft
| Prüfung | Ergebnis |
|---|---|
| Python-Tests `tests/run.sh` | 38 von 38 Dateien ok (Stand nach der letzten Korrektur) |
| `tests/run.sh test_agent` | 131 Prüfungen vor der Zurück-Korrektur, danach um die Fälle Image fehlt, pull scheitert, IMAGE_TAG kein SHA ergänzt, ok |
| `tests/run.sh test_install_sh` | über 90 Prüfungen mit Attrappen für ip, ss, df, uname, curl, docker, gpg; Gegenproben (Mutationen) rot |
| Ende-zu-Ende `tests/installation/los.sh` | alle Abläufe grün, 394 s (6:35) gesamt, danach keine `telriseinst-*` Container, Netze, Volumes oder Images |
| `ANLAGE=cme` | unverändert (Fixtures, keine Änderung an den drei Compose-Dateien und den Workflows) |

Ende-zu-Ende-Test: Die sechs Images werden aus dem Repo gebaut, in eine Registry (`registry:2.8.3`) geschoben und von einem privilegierten „leeren Server“ (debian:12 mit Docker im Docker) gezogen. Versionen sind feste SHAs, `kaputt` ist ein telrise, das Daten löscht und mit Exit 1 endet.

| Ablauf | Beleg |
|---|---|
| I1 | `install.sh` Exit 0, `/healthz` 200, Einmal-Passwort in der Ausgabe, `IMAGE_TAG` = alte Version, Agent läuft |
| I1b | zweiter Lauf: Datei `einmal-passwort` byteweise gleich, Ausgabe nennt dasselbe Passwort |
| I3 | API vor der Anmeldung 403; Passwort setzen; Einmal-Passwort danach 401, eigenes 200; Datei im Volume weg (aus dem Volume belegt, `telrise.db` da) |
| I2 | zweiter Lauf: `.env` und Compose-Datei byteweise gleich, Anschluss 21 noch da |
| I4 | Modul `sprache` an: Container läuft, `COMPOSE_PROFILES=sprache`; aus: Container weg |
| I5 | Update auf neue Version: Auftrag fertig, Agent per Nachfolger auf neu, Sicherung `…-<sha7>.tar.gz`, Anschluss 21 da |
| I6 | Update auf `kaputt`: Spur belegt, dass die kaputte Version lief und Anschluss 22 löschte; Auftrag `fehler` mit „Zurück auf …“; Anschluss 22 wieder da, Markierung weg, Anlage gesund; Einspielen mit dem Image der Zielversion (das kaputte Image hat kein `tar`) |
| I7 | Zurück: Agent und telrise auf alt, nach dem Update angelegter Anschluss 22 weg |
| I8 | Agent-Port von Server und von außen nicht erreichbar, Gegenprobe 8080/healthz erreichbar |

## Abweichungen vom Plan und Entwurf
- **Aktivierung der Anmeldung umgekehrt (Task 1, Fix):** Entwurf: „Ist `TELRISE_WEB_PASS` leer, gilt `admin`“. Zuerst war der Einmal-Modus an `TELRISE_ANMELDUNG=eigen` gebunden, die Prüfung fand das fail-open (ohne Datei und Hash offen). Jetzt immer Eigen-/Einmal-Modus bei `ANLAGE=asterisk` ohne `TELRISE_WEB_PASS`, offen nur mit `TELRISE_ANMELDUNG=offen`. `tests/test_postfach.py` und `tests/test_anlage_asterisk.py` setzen das; die Testanlage hat `TELRISE_WEB_PASS=-`.
- **Agent im telrise-Image mit Docker-CLI** statt neuem Image (Beschluss, Kosten: Image +70 MB). Workflows unberührt.
- **Eigene Stack-Datei** `installation/docker-compose.yml` statt Umbau von `docker-compose.anlage.yml`. Kosten: zwei Dateien synchron halten; `test_install_compose` prüft die Kerndienste und Umgebung.
- **Vertrauensgrenze:** GitHub-Repo `main` und ghcr-Namensraum. Die Compose-Datei einer Version wird nicht inhaltlich beschränkt; wer Repo oder Images kontrolliert, kontrolliert ohnehin den Agent. `/update` nimmt aber nur SHAs, die in `main` stehen und für die alle Images da sind.
- **Agent nie in `up -d`-Listen (Task 2, Fix):** Alle `up`-Aufrufe nennen die Dienste ausdrücklich ohne `agent`; den Agent ersetzt der Nachfolger-Container.
- **Unterbrochenes Update (Task 2, Fix):** `agent/vorige.json` mit `unterbrochen: true` vor dem ersten Eingriff; beim Start spielt der Agent die Sicherung automatisch ein. Das Zurück ist nicht im Entwurf, er verlangte nur den Rücksprung bei fehlendem `/healthz`.
- **Zurück mit dem Image der Zielversion (Task 6, Fix, vorgezogen):** Das Einspielen läuft mit dem telrise-Image aus der `.env` der Sicherung, nicht mit dem laufenden. Das Image wird vor dem Anhalten geprüft und gepullt, scheitert das, bleibt alles stehen.
- **Portliste größer als im Entwurf:** zusätzlich TCP 8080, 8092 und UDP 5064, 5066, 5068, 5074, die die Compose-Datei belegt; 5060/5061 und 80/443 werden schon jetzt geprüft, obwohl erst B2 sie belegt.
- **Registry-Prüfung:** Nur 404 gilt als „fehlt“. 401, 403, 429, 5xx und Netzfehler brechen ab, damit keine ältere Version still gewählt wird. Image-Existenz immer über die Registry aus `IMAGE_PREFIX`, auch mit `TELRISE_QUELLE`.
- **Fremdes Docker:** Snap-Docker und `podman-docker` immer abgelehnt, `docker.io` nur ohne Compose v2.
- **RAM-Grenze 1,8 GB** statt 2 GB, weil „2 GB“-Server weniger melden.
- **Ende-zu-Ende-Test:** Push in die Registry über den Server (`docker save | load`), weil Docker Desktop einen veröffentlichten Registry-Port nicht erreicht; Registry per IP statt Name; Reihenfolge I1, I1b, I3, I2 (ohne eigenes Passwort antwortet die API mit 403). Der Agent bekommt `TELRISE_QUELLE`, `AGENT_REGISTRY_HTTP`, `AGENT_GESUND_WARTEN` aus der `.env` (im Betrieb leer, geprüft von `test_install_compose`); `GESUND_WARTEN` (Standard 300 s) ist per Umgebung änderbar, der Test nutzt 120 s.
- **Ablauf in `install.sh`:** `fremdes_docker` und `hilfsprogramme` laufen vor `pruefe_ports`, damit iproute2 da ist.

## Offen
- **Echter leerer Server:** Die Docker-Installation aus dem offiziellen Repository, echte `ss`-Ausgaben, `ghcr.io` mit Token und der Weg über `raw.githubusercontent.com` sind nur gegen Attrappen oder gar nicht geprüft (im Ende-zu-Ende-Test ist Docker vorinstalliert, die Images kommen aus einer lokalen Registry). `shellcheck` war nirgends verfügbar. Das ist der erste Schritt nach dem Merge. Die Registry liefert zudem erst Images, wenn die Workflows die Images für den SHA gebaut haben.
- **Karte „Dienste und Updates“ im Browser** nicht angesehen; nur Tests mit Agent-Attrappe und `node --check`.
- **B2 bis B4:** Traefik und Zertifikate, Zugriffsregeln, zweiter Faktor (B2); Assistent, Modul-Seite, Statusseite, Testanruf (B3); zentraler Push, verschlüsselter Anrufername (B4). Dazu die Apps.
- Ende-zu-Ende-Zeiten gelten bei warmem Build-Cache. Die Testeinstellungen landen über `.env` in den Sicherungen; im Betrieb stehen sie dort nicht.
- Laufende Gespräche brechen bei einem Update ab.
- Daten, die zwischen Sicherung und einem unterbrochenen Update entstanden, gehen beim automatischen Zurück verloren (Absturz direkt nach der Sicherung ist nicht gesondert behandelt).
- Zurück setzt auch das Admin-Passwort auf den Stand der Sicherung.

## Zurückgestellte Kleinigkeiten
Von den Prüfungen genannt, nicht behoben:
- Agent: Der automatische Wiederanlauf hat keinen Versuchszähler. (Unerwartete Ausnahmen im Update behebt die Fix-Welle, siehe unten.)
- Compose-Test: vergleicht Ports, Volumes und Werte nicht gegen `docker-compose.anlage.yml`; `NETZ` im Dienst `agent` ohne `:?`.
- `install.sh`: Ports erscheinen bei IPv4 und IPv6 doppelt; der Abgleich „eigene Prozesse“ im zweiten Lauf geht über den Namen (`docker-proxy`, `kamailio`, `rtpengine`, `python3`) und kann ein fremdes `python3` auf 8092 übersehen; `freies_netz` bei geteilten Standardrouten ungeprüft.
- Karte: kein Test für Nicht-Admins an `/api/dienste` (`portal.py` sperrt Pfade ohne Regel); ein laufender Auftrag wird nach dem Neuladen der Seite nicht wieder verfolgt; leeres `AGENT_TOKEN` wird nicht gewarnt.

## Fix-Welle nach der Abschlussprüfung
- **Versionen:** `/versionen` aus dem Zwischenspeicher (10 min), frisch nur mit `?frisch=1` (Knopf „Nach Updates suchen“). `/status` holt eine abgelaufene Liste im Hintergrund und wartet nicht. Die Karte lädt Versionen getrennt vom Status (nicht alle 30 s); ein Fehler dort zeigt nur einen Hinweis. Zeitlimit der Versionsliste in telrise 60 s.
- **Update:** antwortet sofort mit dem Auftrag; main (Versionsliste, sonst frisch nur die Commit-Liste von GitHub) und Images (nur dieser SHA) prüft der Auftrag. Läuft schon Update oder Zurück: 409.
- **Rechte:** `sicherungen/` und `agent/` 0700, Archive 0600 (tar mit `umask 077`, danach `chmod`); Agent und `install.sh` setzen bestehende Ordner und Archive beim Start.
- **Unerwartete Ausnahme im Update:** vor dem Eingriff nichts geändert, Zwischenstand zurück; nach dem Eingriff sofort zurückgespielt („Interner Fehler … zurückgespielt“), scheitert das, steht `unterbrochen: false` und „Zurück“ versucht es erneut.
- **Registry im Agent:** nur 404 = fehlt, sonst „Registry nicht erreichbar (HTTP …)“; die Versionsliste meldet dann einen Fehler statt still kürzer zu werden.
- Nachfolger-Start gescheitert: Schritt und Hinweis im Auftrag. Karte verfolgt Aufträge ohne Zeitgrenze. `UMGEBUNG_ERLAUBT` ohne `SIP_GW_NAME`/`SIP_PUBLIC_DOMAIN` (bis B2 wirkungslos). `install.sh` prüft `WEB_PORT` und bricht ab, solange der Agent einen Auftrag hat.
