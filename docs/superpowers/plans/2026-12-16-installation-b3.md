# Installation B3: Assistent, Module, Statusseite, Testanruf – Umsetzungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Nach dem eigenen Passwort führt ein Assistent im Browser (`/einrichtung`) bis zum ersten Anruf: Name und Zertifikat, Anbindung, Nummern und Benutzer, Module, Push, Testanruf `*43` (Echotest, erkannt über AMI). Dazu ein Tab „Module“ (Module ein/aus mit Bedarf) und ein Tab „Einrichtung“ (Statusseite ohne CME).

**Architecture:** Der Assistent ist eine eigene Seite, die fast nur vorhandene Schnittstellen benutzt (`/api/acme`, `/api/anlage/...`, `/api/phoneapp/mobiles`, `/api/users`, `/api/sharedline`); neu im Server sind nur sein Stand (DB-Dokument `einrichtung`, `einrichtung.py`), die DNS-Prüfung und das Warten auf den Echotest. `*43` führt im Wählplan in den festen Kontext `[echotest]` (nur Geräte mit Anschluss, `UserEvent Echotest`, `Echo()`), telrise hört über den gemeinsamen AMI-Strom mit (`Mithoerer`). Module (`modul.py`): ohne Container stehen sie im DB-Dokument `module`, „aus“ filtert die Daten vor dem Wählplan (Daten bleiben) und blendet Karten/Tabs aus; mit Container schaltet der Agent. Statusseite: `setupstatus.evaluate_anlage` (reine Funktion) und `register_anlage` für den Betrieb ohne CME.

**Tech Stack:** Python 3.12 (Flask, Standardbibliothek), Asterisk 20 (`app_echo`), Vanilla-JS wie die übrigen Karten.

**Spec:** `docs/superpowers/specs/2026-12-16-installation-design.md` (§6 ist B3, §8 Tests, §1 Ziel)

## Global Constraints

- `ANLAGE=cme` bleibt Zeichen für Zeichen gleich: `setupstatus.evaluate`/`register` unverändert, Fixtures unter `tests/daten/` unverändert, `kamailio.cfg`-Template unverändert (`tests/test_kamailio_cfg.py` grün). `/einrichtung`, `/api/module`, `/api/einrichtung*` gibt es mit CME nicht (404).
- Nicht ändern: `docker-compose.yml`, `docker-compose.traefik.yml`, `docker-compose.anlage.yml`, `installation/docker-compose.yml`, `kamailio/`, `.github/workflows`.
- Testanlage (`tests/anlage/los.sh`) bleibt ganz grün; neue Abläufe E1–E3 kommen dazu. Ohne `AGENT_URL` (Testanlage) gibt es keine Umleitung auf `/einrichtung`.
- Keine E-Mail-Adressen und Passwörter in Code, Tests, Doku, Commits; in Tests nur `…@example.de`. Deutsche UI-Texte, Meldungen, Kommentare, Commits; Commits enden mit `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Nicht pushen.
- Asterisk lädt Module einzeln (`modules.conf`, `autoload=no`): `load => app_echo.so` neu. Keine `Playback` von Dateien, die es nicht gibt (`los.sh` sucht „does not exist in any format“).
- Echotest: Nummer `*43` (`waehlplan.ECHOTEST`), nur in `[von-geraet]`, nie in `[eigene]`, `[von-leitung-*]`, `[ivr-*]`, `[conf-*]`; Anrufer ohne Anschluss (von draußen per REFER) → `Hangup()` ohne Ereignis; `TIMEOUT(absolute)=120`; Ereignis `UserEvent(Echotest,Nummer: ${ANLAGE_NR},Geraet: ${GERAET})` nach `Answer()`. Notruf nur gegen das simulierte Amt testen.
- DB: keine neue Schema-Version; nur Dokumente `einrichtung` und `module` (`db.get`/`db.put`).
- Module, feste Kennungen: ohne Container `voicemail`, `ansagemenue`, `konferenzen`, `telefonbuch`; mit Container `sprache`, `aufzeichnung`, `abschrift` (= `agent.MODULE`). **[Festlegung]** Ohne Container Standard **an** (bisheriges Verhalten; Dokument `module` = `{"aus": [...]}`), mit Container wie B1 Standard aus. Ohne Agent (Testanlage) gelten Container-Module als an und sind nicht schaltbar.
- Assistent: Schritte in dieser Reihenfolge und mit diesen Kennungen: `name` „Name und Zertifikat“, `anbindung` „Anbindung“, `nummern` „Nummern und Benutzer“, `module` „Module“, `push` „Push“, `testanruf` „Testanruf“. Zustände `offen` | `erledigt` | `uebersprungen`.
- Testläufe: `tests/run.sh` ganz grün; `tests/anlage/los.sh` grün; `tests/installation/los.sh` grün (neu I12). JS: `node --check` je geänderter Datei. Die Prüfung im Browser macht der Controller nach Task 7, nicht die Umsetzer.

## Review Focus

1. Anrufer von draußen landet auf `*43` (Gerät gibt ihn per REFER weiter): Gespräch endet, kein Echo, kein Ereignis, nichts nach draußen – Testanlage E2, `test_waehlplan` (`*43` nur in `[von-geraet]`).
2. Modul aus, während etwas darauf zeigt (Rufnummer → Menü, Menü-Taste → Raum/Postfach): 400 „Wird noch benutzt: …“, nichts geändert; aus und wieder an: Wählplan byteweise wie vorher – `test_module`.
3. Echotest vom falschen Gerät, Ereignis vor dem Start des Wartens, zweimal gestartet, telrise neu gestartet: zählt nicht bzw. Stand aus der DB – `test_einrichtung`.
4. Container-Modul schalten, Agent nicht erreichbar oder Auftrag läuft (409): Fehler durchgereicht, gespeicherter Stand und Wählplan unverändert – `test_module`.
5. Betrieb ohne `AGENT_URL` (Testanlage) und mit CME: `/` leitet nicht auf `/einrichtung` um; CME: neue Routen 404, `/api/setup` wie bisher – `test_einrichtung`, `test_setupstatus`.

---

### Task 1: Echotest `*43` im Wählplan

**Files:** Modify `asterisk/etc-anlage/extensions.conf` (Kontext `[echotest]`), `asterisk/etc-anlage/modules.conf`, `waehlplan.py`, `tests/test_waehlplan.py`, `tests/anlage/szenarien.py` (E1, E2).

**Interfaces – Produces:** `waehlplan.ECHOTEST = "*43"`; `[von-geraet]` enthält `exten => *43,1,Goto(echotest,s,1)` (direkt nach den `*98`-Zeilen); Ereignis `UserEvent: Echotest` mit Feldern `Nummer`, `Geraet` (Task 5 hört es).

- [ ] Tests (rot) in `test_waehlplan.py`: Zeile genau einmal und nur in `[von-geraet]`; in `[eigene]`, `[von-leitung-1]`, `[ivr-1]`, `[conf-1]` kein `*43`; `extensions.conf` hat `[echotest]` mit `Gosub(anrufer,s,1)`, dann `GotoIf` auf leeres `ANLAGE_NR` → `Hangup()`, erst danach `Answer()`, `UserEvent(Echotest,…)`, `Echo()`; `modules.conf` enthält `app_echo.so`, `app_userevent.so`, `func_timeout.so`.
- [ ] Umsetzen (Kontext wie Global Constraints, ohne Ansage); `tests/run.sh test_waehlplan` grün.
- [ ] Testanlage: `e1_echotest` – LABa wählt `*43`, Zustand `up` binnen 5 s, `hears() == {0x11}` (eigener Ton), auflegen. `e2_echotest_von_draussen` (mit `amtslauf`, nach dem Muster in `a12`: `amt_ruft()`, LABa nimmt an, `refer("*43")` in (202, 403)) → `amt_gespraeche() == 0` binnen 5 s. `tests/anlage/los.sh E1 E2` grün; Commit.

### Task 2: Module – Kern und Schnittstelle

**Files:** Create `modul.py`, `tests/test_module.py`; Modify `anlage_asterisk.py` (`schreiben` filtert, `speichern` prüft, Routen registrieren, `/api/anlage` liefert `module`), `waehlplan.py` (`Daten.voicemail: bool = True`; `False` → keine `*98`-Zeilen), `agent.py` (`_module_setzen` setzt `WHISPER_URL`), `tests/test_agent.py`.

**Interfaces – Produces:**
- `modul.MODULE: dict[str, dict]` je Kennung `{"name", "container": bool, "bedarf": {"speicher_mb": int, "platz_mb": int, "ports": list[str], "hinweis": str}}`. **[Festlegung]** Richtwerte: voicemail 0/0 („etwa 1 MB je Minute Nachricht“), ansagemenue 0/0 („Ansagen je Menü unter 1 MB“), konferenzen 0/0 („Rechenzeit je Teilnehmer“), telefonbuch 0/0, sprache 300/150, aufzeichnung 100/0 („etwa 0,5 MB je Gesprächsminute“), abschrift 1500/3000 („2 Prozessorkerne“); keine Ports von außen.
- `modul.aus(db) -> set[str]` (Dokument `module`: `aus` plus Container-Module, die laut zwischengespeichertem `container_an` aus sind; fehlt `container_an`: alle Container-Module an).
- `modul.fuer_waehlplan(d: waehlplan.Daten, aus: set[str]) -> waehlplan.Daten`: voicemail → `postfaecher=()`, `voicemail=False`; ansagemenue → `menues=()`; konferenzen → `konferenzen=()`; sprache → jedes Menü mit `sprache=False`, `namen=False`; aufzeichnung → `aufnahme={}`; übrige unverändert.
- `modul.nutzer(kennung: str, d) -> list[str]` („Rufnummer +49…“, „Menü <Name>“): ansagemenue ← Rufnummern mit Ziel = Menünummer; konferenzen ← Rufnummern mit Ziel = Raumnummer und Menüs mit Aktion `conf`; voicemail ← Menüs mit Aktion `voicemail`.
- `modul.pruefen(aus: set[str], art: str, b: dict, d) -> None`, wirft `modul.ModulFehler(ValueError)` (in `anlage_asterisk` als 400 registriert): `menue`/`konferenz`/`postfach` bei ausgeschaltetem Modul → „Das Modul <Name> ist ausgeschaltet.“; `rufnummer` mit Ziel Menü/Raum eines ausgeschalteten Moduls und `menue` mit Aktion `conf`/`voicemail` bei ausgeschaltetem Ziel-Modul ebenso. Löschen bleibt immer erlaubt.
- Routen (`modul.register(app, an, client: dienste.Client | None)`): `GET /api/module` → `{"module": [{"id","name","container","an","bedarf","nutzer"}], "agent": bool, "frei": int|None, "speicher_frei": int|None}` (`frei` aus Agent-`/status`, sonst `shutil.disk_usage(cfgdir)`; `speicher_frei` = `MemAvailable` aus `/proc/meminfo`, sonst None); `PUT /api/module/<id>` `{"an": bool}`.
- `PUT` ohne Container: aus mit Nutzern → 400 „Wird noch benutzt: …“; sonst speichern, `an.schreiben()`. Mit Container: ohne Agent 400 „Nur in der Installation mit Dienste-Agent.“; sonst Agent `PUT /module` mit der neuen Liste (aus `/status.module`), bei `AgentFehler` dessen Status und Text, Cache unverändert; bei Erfolg `container_an` speichern, `an.schreiben()`. `GET` aktualisiert `container_an` aus `/status`.
- Agent: `PUT /module` setzt im selben `env_setzen` `WHISPER_URL=http://whisper:9000`, wenn `abschrift` an ist, sonst `WHISPER_URL=` (nur bei Änderung).

- [ ] Tests (rot) `test_module.py` (Flask-Testclient wie `test_anlage_asterisk.py`, `TELRISE_ANMELDUNG=offen`, Agent-Attrappe): Standard alle internen an; `PUT voicemail {"an": false}` → `extensions_anlage.conf` ohne `*98`, `mailboxes.conf` ohne Postfach, Tabelle `postfach` unverändert; wieder an → beide Dateien byteweise wie vor dem Ausschalten; Rufnummer zeigt auf Menü → `PUT ansagemenue false` 400 „Wird noch benutzt: Rufnummer +49…“, Dokument unverändert; bei Ansagemenü aus `PUT /api/anlage/menue/neu` 400; sprache aus → Menü mit Spracherkennung erzeugt kein `SpeechCreate`; ohne Agent `PUT sprache` 400; Agent-Attrappe 409 bzw. 503 → gleicher Status, `container_an` unverändert; Erfolg → Attrappe bekam `{"an": [...]}` mit der alten Liste plus dem Modul. `test_agent`: `{"an": ["abschrift"]}` → `.env` `WHISPER_URL=http://whisper:9000`, `{"an": []}` → `WHISPER_URL=`.
- [ ] Umsetzen; `tests/run.sh test_module test_agent test_waehlplan test_anlage_asterisk test_menue test_konferenz` grün; Commit.

### Task 3: Tab „Module“ und Ausblenden

**Files:** Create `static/module.js`; Modify `static/anlage.html`, `static/anlage.js`, `anlage_asterisk.py` (Route `/static/module.js`), `tests/anlage/szenarien.py` (E3), `tests/test_module.py`.

**Interfaces – Consumes:** Task 2. **Produces:** `window.ModulKarte(el: HTMLElement) -> Promise<void>` (zeichnet die Modulliste in `el`, Task 6 benutzt sie); `/api/anlage` hat `module: {id: bool}`.

- [ ] Oberfläche: Tab `tab-module` „Module“ mit `module-card`. Je Modul Name, Schalter, Bedarf (Speicher, Platz, Ports, Hinweis), Warnung, wenn `platz_mb` > `frei` oder `speicher_mb` > `speicher_frei`; Container-Module ohne Agent: „nur in der Installation“. Schalten mit Bestätigung; Container: „Wird eingeschaltet …“, bis die Antwort da ist.
- [ ] Ausblenden: `data-modul` an `menue-card` (ansagemenue), `konferenz-card` (konferenzen), `tab-recording` (aufzeichnung), `tab-phonebook` (telefonbuch); ausgeblendete Panels verschwinden auch aus der Reiterleiste. Voicemail aus: in `anlage.js` keine Postfach-Felder an Anschlüssen und Gruppen.
- [ ] Test `test_module.py`: `GET /` enthält `id="tab-module"` und `data-modul="telefonbuch"`; `node --check static/module.js static/anlage.js`.
- [ ] Testanlage `e3_modul_voicemail`: über `PUT /api/module/voicemail` aus → LABc ruft 21, niemand nimmt ab → Gespräch endet nach der Klingeldauer ohne Postfach (kein Answer); wieder an → V-Ablauf-Muster: nach der Klingeldauer meldet sich das Postfach. `tests/anlage/los.sh E3 V1` grün; Commit.

### Task 4: Statusseite ohne CME (Tab „Einrichtung“)

**Files:** Modify `setupstatus.py`, `static/setup.js`, `static/anlage.html` (Tab `tab-setup` „Einrichtung“ mit `setup-card`), `anlage_asterisk.py` (`setupstatus.register_anlage` aufrufen), `tests/test_setupstatus.py`.

**Interfaces – Produces:**
- `setupstatus.evaluate_anlage(env: dict, cert: dict | None, name: str, dns: tuple[str, str] | None, leitungen: list[dict], zustand: dict[int, str], standorte: list[dict], intern: bool, apns: bool, agent: dict | None, agent_fehler: str, frei: int | None, abgeschlossen: bool) -> list[dict]` – Zeilen wie `evaluate` (`id, area, title, state, detail`, optional `tab`, neu `link`), Reihenfolge und Kennungen: `einrichtung, cert, dns, ports, leitung, notruf, push, smtp, agent, platz`.
- `setupstatus.register_anlage(app, an, cfgdir: Path) -> None`: `GET /api/setup` (`?dns=1` prüft neu, sonst 10 min Zwischenspeicher) und `/static/setup.js`. `name` = erste Domain aus `telrise-acme`, sonst `SIP_GW_NAME`; `dns` = `acme.a_pruefung([name], HOST_IP)`; `intern` = Anbindung im Dokument `einrichtung` ist `intern`.

- [ ] Tests (rot), exakte Zustände: einrichtung abgeschlossen OK, sonst INFO mit `link="/einrichtung"`; cert None → WARN „Noch kein Zertifikat: Der Browser warnt, Apps erreichen die Anlage von außen nicht.“, Tage < 0 BAD, < 21 WARN, sonst OK; name "" → INFO „Noch kein Name eingerichtet.“, Warnung aus `a_pruefung` → WARN mit deren Text; ports immer OFF „Prüfung von außen braucht den zentralen Push-Dienst als Gegenstelle (noch nicht verfügbar).“ **[Festlegung, B4]**; keine Leitung und `intern` → WARN „Nur intern eingerichtet: keine Leitung nach draußen, 110 und 112 gehen nicht.“, keine Leitung sonst BAD, Zustand `abgelehnt`/`nicht erreichbar` → BAD „Leitung <Name>: <Zustand>.“, sonst OK; notruf: Standort ohne `notruf_leitung` oder Notrufleitung kaputt → BAD (Texte wie `anlage_asterisk.hinweise`); push: `apns` → OK, sonst INFO; smtp: `VM_SMTP_HOST` und `VM_SMTP_USER` gesetzt → OK, sonst INFO; agent: ohne `AGENT_URL` OFF, Fehler → BAD mit Text, sonst OK „Version <sha7>“; platz: None INFO, < 2 GiB BAD, < 5 GiB WARN, sonst OK **[Festlegung]**. Vorhandene `evaluate`-Tests unverändert grün.
- [ ] Umsetzen; `setup.js`: im Betrieb ohne CME (`META.anlage === "asterisk"`) eigener Hinweistext ohne CME, Knopf „Öffnen“ für `link`, Tab-Namen `anlage`, `module` ergänzt; mit CME gleiche Darstellung wie heute. `node --check static/setup.js`; `tests/run.sh test_setupstatus` grün; Commit.

### Task 5: Assistent – Stand, Echotest, Umleitung

**Files:** Create `einrichtung.py`, `tests/test_einrichtung.py`; Modify `anlage_asterisk.py` (`Mithoerer` bekommt `echo`, `index` leitet um, `register` ruft `einrichtung.register`).

**Interfaces – Consumes:** Task 1 (Ereignis), `acme.aufloesen`/`a_pruefung`. **Produces:**
- `einrichtung.SCHRITTE: tuple[tuple[str, str], ...]` (Kennung, Titel; Global Constraints).
- `class Einrichtung(db)`: `stand() -> dict` (`{"schritte": {id: zustand}, "abgeschlossen": bool, "anbindung": "leitung"|"intern"|None, "testanruf": {"geraet": str, "seit": float, "echo": float|None} | None}`), `setzen(schritt: str, zustand: str, wahl: str | None = None)`, `abschliessen()` (offene → `uebersprungen`), `neu()` (`abgeschlossen=False`, Schritte bleiben), `warten(geraet: str, jetzt: float)`, `echo(nummer: str, geraet: str, jetzt: float) -> bool` (zählt nur, wenn gewartet wird, `jetzt >= seit` und Gerät ohne Groß/Klein gleich; dann `testanruf` erledigt und `abgeschlossen=True`). Alles unter einer Sperre, gespeichert im Dokument `einrichtung`.
- `class Echotest(e: Einrichtung)`: `handle(event: dict) -> None` für `Event: UserEvent`, `UserEvent: Echotest`.
- `einrichtung.register(app, an, cfgdir: Path, installation: bool) -> Einrichtung`; Routen: `GET /einrichtung` (Kopf aus `index.html` + `static/einrichtung.html`, wie `index` in `anlage_asterisk`), `GET /static/einrichtung.js`; `GET /api/einrichtung` → `{"stand", "schritte": [{"id","titel","zustand","erfuellt"}], "installation"}` (`erfuellt`: name ← `tls/cert.pem` vorhanden; anbindung ← Leitung vorhanden oder `intern`; nummern ← ein Anschluss und (eine Rufnummer oder `intern`); module ← erledigt; push ← APNs-Schlüssel da; testanruf ← echo); `PUT /api/einrichtung/schritt/<id>` `{"zustand", "wahl"?}` (unbekannt → 400); `POST /api/einrichtung/abschliessen`; `POST /api/einrichtung/neu`; `GET /api/einrichtung/dns?name=` → `{"ips","warnung","hinweis"}` (Name wie `anlage_asterisk.RE_HOST`, sonst 400); `POST /api/einrichtung/testanruf` `{"geraet"}` (Gerät muss in `telrise-phoneapp-mobile` stehen, sonst 400) → `{"nummer": "*43"}`; `GET /api/einrichtung/testanruf` → `{"geraet","seit","echo"}`.
- `index` (`/`): mit `installation` (= `AGENT_URL` gesetzt) und nicht `abgeschlossen` → 302 auf `/einrichtung`. **[Festlegung]** Der Assistent läuft nur im Installationsstack von selbst an; erreichbar ist er im Betrieb ohne CME immer (Tab Einrichtung).

- [ ] Tests (rot): neuer Stand: alle `offen`, nicht abgeschlossen; `setzen("anbindung","erledigt","intern")` → `anbindung == "intern"`; `setzen("x", …)` und Zustand `fertig` → 400; `abschliessen()` → offene `uebersprungen`; Stand übersteht ein neues `Einrichtung(open_db(...))`; `warten("EINtest", 100)`, dann `echo("21","eintest",99)` → False, `echo("21","Fremd",101)` → False, `echo("21","eintest",101)` → True, `testanruf` erledigt, abgeschlossen; `Echotest.handle` mit `{"Event":"UserEvent","UserEvent":"Echotest","Nummer":"21","Geraet":"EINtest"}` wirkt, mit `UserEvent: AufnahmeBeginn` nicht; mit `AGENT_URL` und offen: `GET /` 302 `Location` endet auf `/einrichtung`, nach `abschliessen` 200; ohne `AGENT_URL` 200; ANLAGE=cme (wie `test_setupstatus`): `/einrichtung` und `/api/einrichtung` 404; `POST testanruf` mit unbekanntem Gerät 400; `GET dns?name=a b` 400.
- [ ] Umsetzen; `tests/run.sh test_einrichtung test_anlage_asterisk` grün; Commit.

### Task 6: Assistent – Seite

**Files:** Create `static/einrichtung.html`, `static/einrichtung.js`; Modify `tests/test_einrichtung.py`.

**Interfaces – Consumes:** Task 5 (Routen), Task 3 (`ModulKarte`), vorhandene: `GET/POST /api/acme`, `POST /api/acme/issue` (Stand `state.running`/`ok`/`log`), `GET /api/anlage` (`vorgaben`, `leitungen[].zustand`), `PUT /api/anlage/{leitung,anschluss,rufnummer,standort}/<key>`, `PUT /api/users/<email>` `{"numbers"}`, `GET /api/phoneapp` (`apns.configured`), `POST /api/phoneapp/mobiles` `{"name","dn","art"}`, `POST /api/phoneapp/mobiles/<name>/onboarding` (`svg`), `GET /api/phoneapp/mobiles/<name>/zugang`, `GET /api/sharedline` (`apps[].state`).

Je Schritt: Inhalt, „Weiter“ (setzt `erledigt`, wenn `erfuellt`), „Überspringen“ (`uebersprungen`), Verweis auf den Tab, in dem er später steht; oben „Assistent beenden“ (`abschliessen`, dann `/`). Stand kommt immer vom Server (zweiter Browser, Neuladen).
1. **Name:** „Eigener Name“ (Methode HTTP, wenn `http_moeglich`, sonst DNS-Anbieter), „DuckDNS“ (`provider duckdns`, `DUCKDNS_TOKEN`), „IPv64“ (`provider ipv64`, `IPV64_API_KEY`); „Prüfen“ zeigt `/api/einrichtung/dns`; „Ausstellen“ speichert und stellt aus, Fortschritt per Abfrage alle 3 s, Protokoll bei Fehler; Hinweis: bis zum Zertifikat warnt der Browser, im LAN geht `http://<HOST_IP>:8080`.
2. **Anbindung:** Provider, Fritz!Box (`fritzbox`), TK-Anlage (`trunk`) mit Feldern aus `vorgaben`, oder „Nur intern“ (`wahl intern`, Warnung: kein Notruf). Nach dem Anlegen Zustand alle 2 s bis 60 s: angemeldet / abgelehnt / nicht erreichbar, mit dem Hinweistext aus `hinweise`.
3. **Nummern und Benutzer:** erster Anschluss (Nummer, Name), erste Rufnummer (E.164, Leitung, Ziel = Anschluss; ohne Leitung ausgeblendet), Notrufleitung des Standorts 1, Benutzer (E-Mail, Nummer) für den QR-Code per Mail.
4. **Module:** `ModulKarte`.
5. **Push:** **[Festlegung, B4]** nur Anzeige: eigener APNs-Schlüssel vorhanden (Hochladen im Tab Softphone) oder Hinweis „Zentraler Push-Dienst folgt mit einer späteren Version.“; kein Feld für einen Schlüssel der Zentrale (Format und Ablage legt B4 fest).
6. **Testanruf:** „App (QR-Code)“ oder „Telefon (Zugangsdaten)“, Name, Anschluss; anlegen, QR-SVG bzw. Server, Port, Domain, Benutzer, Kennwort (einmalig) zeigen; `POST testanruf`; warten auf `angemeldet`, dann „Wählen Sie jetzt *43. Sie hören sich selbst mit kurzer Verzögerung.“; bei `echo` „Fertig“ und Knopf zur Anlage. Hinweis nach 60 s ohne Ton: UDP 40000–40399 und 5062 in der Firewall des Anbieters freigeben.

- [ ] Test: `GET /einrichtung` 200, enthält `einrichtung.js` und `<title>Telefonanlage`; `node --check static/einrichtung.js`. Umsetzen; Commit.

### Task 7: Ende-zu-Ende I12 und volle Läufe

**Files:** Modify `tests/installation/los.sh` (Server bekommt `-v "$PWD/tests/anlage:/anlage:ro"`, am Ende `ablaeufe i12`), `tests/installation/ablaeufe.py` (`i12`, `Web.ruf` mit Option ohne Umleitung).

**I12 Assistent bis Echotest** (API-Ebene, angemeldet mit dem eigenen Passwort aus dem Zustand, im Server):
- `GET /` ohne Umleitung folgen → 302 auf `/einrichtung`; `GET /api/einrichtung` → `installation` true, nicht abgeschlossen; `name.erfuellt` true (Zertifikat aus I10).
- `GET /api/setup` → Kennungen der Zeilen wie Task 4, `agent` OK, `platz` in (`ok`, `warn`), `ports` OFF.
- Schritte: `name` erledigt; `anbindung` erledigt mit `intern`; `nummern`: Anschluss 21 (aus I2), `PUT /api/users/test@example.de {"numbers":["21"]}`, erledigt; `module`: `PUT /api/module/voicemail {"an": false}`, dann wieder an, erledigt; `push` übersprungen.
- Testanruf: App `EINapp` → `onboarding` liefert nicht leeres `svg`; Telefon `EINtest` (`art telefon`, `dn 21`), `zugang` holen, `POST /api/einrichtung/testanruf {"geraet": "EINtest"}`; Test-Telefon aus `/anlage/sipclient.py` (`Phone("EINtest", "21", kennwort, (HOST_IP, 5062), SIP_DOMAIN, HOST_IP, 0, 0x11)`) meldet sich an (200); `/api/sharedline` zeigt `EINtest` `angemeldet` binnen 30 s; `*43` wählen, `up` binnen 5 s, `hears() == {0x11}`; `GET /api/einrichtung/testanruf` → `echo` gesetzt binnen 5 s; auflegen; `abgeschlossen` true; `GET /` → 200.
- Hört das Telefon im Docker-im-Docker kein Echo, nicht abschwächen: Ursache suchen oder als BLOCKED melden.
- [ ] Umsetzen; `tests/installation/los.sh` grün (Dauer notieren), `tests/anlage/los.sh` ganz grün, `tests/run.sh` ganz grün; Commit. Danach prüft der Controller Assistent, Tab Module und Tab Einrichtung im Browser (Testanlage oder `BLEIBT=1`).

### Task 8: Doku

**Files:** Modify `README.md` (Abschnitt Installation: Assistent, Module, Statusseite, `*43`), `CLAUDE.md` (Absatz Installation: B3 kompakt mit Stolpersteinen; Tabelle „Aufbau“ um `einrichtung.py`, `modul.py`, `static/einrichtung.*`, `static/module.js`; Testabschnitt: E1–E3, I12, neue Zahl der Abläufe); Create `docs/superpowers/specs/2026-12-16-installation-b3-bericht.md` (Ergebnis, Gebaut, Geprüft mit Tabelle, Entscheidungen, Zurückgestellt, Offen – wie der Bericht B2).
- [ ] Schreiben, nur was gebaut und geprüft ist; Commit.
