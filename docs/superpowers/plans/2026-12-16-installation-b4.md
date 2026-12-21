# Installation B4: Zentraler Push-Dienst – Umsetzungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Installationen ohne eigenen APNs-Schlüssel wecken iPhones über einen zentralen Push-Dienst bei Max (Schlüssel je Installation, Mengenlimit, Token-Besitz, Überwachung); Name und Nummer des Anrufers gehen für neue Apps nur verschlüsselt hinaus (AES-256-GCM, Schlüssel je Gerät).

**Architecture:** Derselbe `push-relay` in zwei Rollen. `RELAY_ROLLE=zentral` (neu, `push-relay/zentrale.py`) nimmt `POST /v1/push` und `POST /v1/abmelden` mit Bearer-Schlüssel an und schickt mit dem eigenen APNs-Schlüssel. Der örtliche Relay (wie heute) reicht VoIP- und Alert-Pushes dorthin weiter, wenn er keinen eigenen APNs-Schlüssel, aber `PUSH_ZENTRALE_URL` und einen Schlüssel hat (`push-relay/weiterleitung.py`); vorher verschlüsselt er für Geräte mit `telrise-enc=1` Name und Nummer (`push-relay/pushenc.py`). telrise (`push_zentrale.py`, nur ohne CME) verwaltet den Schlüssel, prüft den Dienst alle 5 min, meldet Ausfälle per Mail und prüft über den Dienst die Ports von außen; `phoneapp.py` erzeugt die Geräteschlüssel und gibt sie über TLS an die App. Die iOS-App entschlüsselt im PushKit-Handler mit CryptoKit.

**Tech Stack:** Python 3.12 (aiohttp, httpx, cryptography im Relay; Flask in telrise), Kamailio-Vorlage (`#!ifdef WITH_ASTERISK`), Swift (CryptoKit, Security/Keychain), Vanilla-JS.

**Spec:** `docs/superpowers/specs/2026-12-16-installation-design.md` (§7 ist B4, §3 Zeile B4, §6 Nr. 5 und Statusseite, §8 Tests, §9 offen)

## Global Constraints

- `ANLAGE=cme` bleibt Zeichen für Zeichen gleich: `kamailio.cfg`-Template im CME-Betrieb unverändert (`tests/test_kamailio_cfg.py`), `/client/v1/info` mit CME liefert dieselben Schlüssel wie vorher, `/api/push-zentrale` gibt es mit CME nicht (404), Fixtures unter `tests/daten/` unverändert.
- Der Relay im CME-Stack (Portainer rollt `main` aus) verhält sich ohne `zentrale/zentrale.json` und ohne Parameter `enc` genau wie bisher: `tests/test_relay.py` bleibt unverändert grün. `RELAY_ROLLE` fehlt = `oertlich`.
- Nicht ändern: `.github/workflows` (kein neues Image: die Zentrale läuft aus `telrise-push-relay`), `docker-compose.yml`, `docker-compose.traefik.yml`, `docker-compose.anlage.yml`, `agent.UMGEBUNG_ERLAUBT`.
- Zentrale, feste Werte: Endpunkte `POST /v1/push`, `POST /v1/abmelden`, `GET /v1/ich`, `POST /v1/erreichbar`, `GET /health`; `Authorization: Bearer <Schlüssel>`; Schlüsselformat `cpz1.<id: 8 hex>.<43 Zeichen token_urlsafe(32)>`; in `<RELAY_DATA_DIR>/installationen.json` nur `sha256(schluessel).hexdigest()`; Mengenlimit `RELAY_LIMIT_MINUTE` = 120 je Installation und gleitender Minute, darüber 429 mit `Retry-After`; Token-Besitz `RELAY_TOKEN_TAGE` = 90 Tage ohne Push des Besitzers, Token nur als `sha256` gespeichert (`tokens.json`); fremde Installation → 403. Kommandozeile `python3 relay.py installation neu <name> | sperren <id> | liste`.
- **[Festlegung]** Eine gesperrte Installation besitzt keine Tokens mehr (Prüfung beim Zugriff, die Kommandozeile schreibt `tokens.json` nie). Das ist der Weg für eine Neuinstallation mit neuem Schlüssel.
- Örtlich: Weiterleitung nur, wenn `apns.configured` falsch ist, `PUSH_ZENTRALE_URL` gesetzt ist und `<RELAY_DATA_DIR>/zentrale/zentrale.json` einen Schlüssel hat. Local Push bleibt örtlich und im Klartext. FCM wird nie weitergeleitet. Zeitlimit zur Zentrale 5 s (Kamailio wartet nur `connection_timeout` 2 s; der Push läuft danach weiter).
- Verschlüsselung: Schlüssel 32 Byte je App-Gerät, `enc` = Base64 von `nonce(12) ‖ Chiffrat ‖ Tag(16)` (= CryptoKit `AES.GCM.SealedBox.combined`), Klartext `json.dumps({"display-name", "from-uri"}, sort_keys=True, ensure_ascii=False, separators=(",", ":"))` in UTF-8, AAD = Call-ID in UTF-8. Mit `enc` sind `from-uri`, `display-name` und `loc-args` leer. Nur VoIP-Anrufe; Abbruch-Pushes haben keinen Namen. **[Festlegung]** Alert-Pushes (gehalten, Lobby) bleiben Klartext (bräuchten eine Notification Service Extension; offen im Bericht).
- Geräteschlüssel nur ohne CME, nur an Apps (`art != "telefon"`), nur über TLS (`request.environ.get(auth.UEBER_TRAEFIK)` und `request.scheme == "https"`); zugeordnet über die `+sip.instance` der App (Parameter `instance`, Kleinbuchstaben-UUID). Datei für den Relay: `<PHONEAPP_DATA_DIR>/zentrale/geraete.json` `{instanz: schluessel_b64}`, 0600, Ordner 0700, atomar.
- Überwachung: `GET <PUSH_ZENTRALE_URL>/health` alle 300 s; Ausfall (kein 200, `ok` oder `apns` falsch) ab 600 s → eine Mail je Ausfall an `meldung_an` (sonst E-Mail aus `telrise-acme`), nur wenn `VM_SMTP_HOST` und `VM_SMTP_USER` gesetzt sind; Ports von außen alle 3600 s.
- **[Festlegung]** Standard-URL der Zentrale in `installation/docker-compose.yml`: `PUSH_ZENTRALE_URL=${PUSH_ZENTRALE_URL:-https://push.example.com}`; nur von Hand in `.env` änderbar (nicht über den Agent).
- Keine E-Mail-Adressen und Passwörter in Code, Tests, Doku, Commits; in Tests nur `…@example.de`. Deutsche UI-Texte, Meldungen, Kommentare, Commits; Commits enden mit `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Nicht pushen. Die Zentrale wird nicht ausgerollt.
- Testläufe: `tests/run.sh` ganz grün (neu `test_relay_zentral`, `test_push_enc`, `test_push_zentrale`); `tests/anlage/los.sh` grün; `tests/installation/los.sh` grün (neu I13); `ONLY=ios zsh softphone/build.command` ohne Fehler. JS: `node --check` je geänderter Datei. Browserprüfung macht der Controller nach Task 7.

## Review Focus

1. Gerät zieht zu einer neuen Installation (Neuinstallation, neuer Schlüssel): 403 bis zur Abmeldung durch die alte oder bis sie gesperrt ist; `sperren` gibt die Tokens sofort frei – Test `test_sperren_gibt_tokens_frei` (Task 2).
2. Zentrale langsam oder weg während eines Anrufs: Kamailio gibt nach 2 s auf, der Push muss trotzdem bei APNs ankommen; Zentrale weg → 502 binnen 5 s, keine Wiederholungsschleife – `test_weiterleitung_nach_abbruch_von_kamailio`, `test_zentrale_weg` (Task 4).
3. `enc=1` im Contact, aber telrise hat keinen Schlüssel für die Instanz (App über HTTP eingerichtet, neu installiert): Klartext wie ältere Apps, nie ein Push ohne Namen und ohne `enc` – `test_enc_ohne_schluessel_klartext` (Task 1).
4. Entschlüsseln scheitert auf dem iPhone (veralteter Schlüssel): trotzdem `reportNewIncomingCall` mit „Unbekannt“ (sonst beendet iOS die App); `push_key_id` passt nicht → Schlüssel löschen, kein `telrise-enc=1` mehr – Code-Review Task 10, `test_info_push_key_id` (Task 6).
5. `installation neu`/`sperren` auf der Kommandozeile, während der Dienst läuft: wirkt bei der nächsten Anfrage, keine Installation geht verloren (atomar, mtime) – `test_cli_waehrend_betrieb` (Task 2).

---

### Task 1: Verschlüsselung im örtlichen Relay und `enc` von Kamailio

**Files:** Create `push-relay/pushenc.py`, `tests/test_push_enc.py`; Modify `push-relay/relay.py` (`voip_payload`, `/push`), `kamailio/kamailio.cfg.template` (`route[PUSH]`), `tests/test_kamailio_cfg.py`.

**Interfaces – Produces:**
- `pushenc.instanz_id(roh: str) -> str`: `"<urn:uuid:ABC…>"` mit oder ohne Anführungszeichen → `abc…` (36 Zeichen, klein); keine UUID → `""`.
- `pushenc.verschluesseln(schluessel: bytes, call_id: str, klartext: dict, nonce: bytes | None = None) -> str`; `pushenc.entschluesseln(schluessel: bytes, call_id: str, enc: str) -> dict` (wirft `ValueError`).
- `pushenc.GeraeteSchluessel(pfad: Path)` mit `.fuer(instanz: str) -> bytes | None` (liest neu bei geänderter mtime; kaputte Datei → None, Warnung einmal).
- `relay.voip_payload(call)`: hat `call["enc"]`, steht es oben im Payload als `"enc"`.
- Kamailio (nur `WITH_ASTERISK`): direkt nach dem Zusammenbau von `$var(url)` in `route[PUSH]` `$var(url) = $var(url) + "&enc=" + $(var(addr){uri.param,telrise-enc});`. Nicht in `PUSH_CANCEL`.

- [ ] Tests (rot) `test_push_enc.py`, Teil Relay: Rundweg; Format = Base64 von 12 + len(klartext) + 16 Byte; mit festem Schlüssel `bytes(range(32))`, Nonce `bytes(12)`, Call-ID `"abc"` gleich dem Ergebnis von `AESGCM(k).encrypt(n, klartext, b"abc")` direkt aus `cryptography` (unabhängige Gegenprobe des Formats für CryptoKit); andere Call-ID → `ValueError`; `instanz_id('"<urn:uuid:0A1B…>"')` → klein, `instanz_id("x")` → `""`. Relay in-process wie `test_relay.py` mit APNs-Attrappe (Task 2 führt `APNS_URL` ein; bis dahin `apns.send_voip` per Monkeypatch abfangen): `geraete.json` mit Schlüssel für Instanz U, `/push?…&uid=<urn:uuid:U>&enc=1&from-name-hex=<Jörg>` → Payload ohne „Jörg“, `display-name == ""`, `aps.loc-args == [""]`, `entschluesseln(...)["display-name"] == "Jörg Müller"`; `test_enc_ohne_schluessel_klartext`: `enc=1`, keine Datei oder andere Instanz → Klartext-Name im Payload, kein `enc`; ohne `enc`-Parameter Klartext; Local-Push-Gerät verbunden → bekommt Klartext.
- [ ] `test_kamailio_cfg.py`: im Teil ohne CME `'"&enc=" + $(var(addr){uri.param,telrise-enc})'` in `route[PUSH]` und nicht in `route[PUSH_CANCEL]`; CME-Teil unverändert grün.
- [ ] Umsetzen: im Handler Local Push mit dem Klartext-`call`; danach für APNs/Zentrale `call_aussen` (verschlüsselt, wenn `q["enc"] == "1"` und `GeraeteSchluessel(<data>/zentrale/geraete.json).fuer(instanz_id(q["uid"]))`). Protokoll ohne Namen, wenn verschlüsselt.
- [ ] `tests/run.sh test_push_enc test_relay test_kamailio_cfg` grün; Commit „Push: Name und Nummer verschlüsselt (AES-256-GCM, telrise-enc)“.

### Task 2: Zentraler Dienst (`RELAY_ROLLE=zentral`)

**Files:** Create `push-relay/zentrale.py`, `tests/test_relay_zentral.py`; Modify `push-relay/relay.py` (`Config`, `APNs`, `main`, Kommandozeile).

**Interfaces – Produces:**
- `Config`: `rolle` (`RELAY_ROLLE`, `oertlich`), `zentrale_url` (`PUSH_ZENTRALE_URL`, `""`), `apns_url` (`APNS_URL`, `""` = Apple; nur Tests), `limit_minute` (`RELAY_LIMIT_MINUTE`, 120), `token_tage` (`RELAY_TOKEN_TAGE`, 90), `proxy_netze` (`RELAY_PROXY_NETZE`, `10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,127.0.0.0/8`). `APNs.send_voip`/`send_app` nehmen `apns_url` statt der Apple-Hosts, wenn gesetzt.
- `zentrale.Installationen(pfad: Path)`: `neu(name: str) -> tuple[str, str]` (id, Schlüssel), `sperren(id_: str) -> bool`, `liste() -> list[dict]` (`id`, `name`, `angelegt`, `zuletzt`, `gesperrt`), `pruefen(schluessel: str) -> str | None` (id; unbekannt, falscher Hash oder gesperrt → None; `hmac.compare_digest`), `gesperrt(id_) -> bool`, `beruehrt(id_, jetzt)` (`zuletzt`, höchstens alle 60 s geschrieben). Lesen neu bei geänderter mtime, Schreiben atomar (tmp + `replace`), Datei 0600.
- `zentrale.Mengenlimit(pro_minute: int)`: `erlaubt(id_: str, jetzt: float) -> tuple[bool, int]` (Sekunden bis frei).
- `zentrale.TokenBesitz(pfad: Path, tage: int, inst: Installationen)`: `pruefen(id_, token, jetzt) -> bool` (frei, abgelaufen oder Besitzer gesperrt → übernimmt; eigener → `zuletzt` neu), `abmelden(id_, token) -> bool | None` (None = fremd), `speichern()` (höchstens alle 30 s und beim Beenden).
- `zentrale.build_zentrale_app(cfg, apns, inst, limit, besitz) -> web.Application`. `POST /v1/push` JSON (höchstens 8 KB, sonst 413): `{"art": "voip"|"alert"|"background", "token": hex 64–200, "umgebung": "prod"|"sandbox", "wechseln": bool, "call": {...}}` bzw. `"payload": {...}, "collapse": str` (Payload höchstens 4096 Byte). `call` nur `call-id` (≤200), `uuid` (≤80), `video`, `cancel`, `enc` (≤1024), `from-uri`, `display-name` (≤200); andere Schlüssel → 400. Reihenfolge: 401 `{"error": "schluessel"}` → 429 → 400 `{"error": "anfrage", "text"}` → 403 `{"error": "token"}` → 503 ohne APNs → APNs (bei 400 `BadDeviceToken` und `wechseln` einmal die andere Umgebung) → 200 `{"zugestellt": true}` bzw. 502 `{"error": "apns", "status", "body"}`. `POST /v1/abmelden` `{"token"}` → 200 `{"abgemeldet": bool}`, fremd 403; zählt zum Limit. `GET /v1/ich` → `{"id", "name"}` oder 401. `GET /health` → `{"ok": true, "apns": bool, "rolle": "zentral"}` ohne Anmeldung. Protokoll nur id, `token[:8]`, Status – nie Namen oder Nummern.
- `zentrale.cli(argv: list[str], cfg) -> int`; `relay.py installation neu <name>` gibt id und Schlüssel einmal aus („Schlüssel nur jetzt sichtbar“), `sperren <id>`, `liste` (Tabelle). `main()`: mit `rolle == "zentral"` nur HTTP (kein Local Push, keine Outbox, kein `status.json`).

- [ ] Tests (rot) `test_relay_zentral.py` (in-process, aiohttp-Server als APNs-Attrappe auf 127.0.0.1, `APNS_URL` darauf, Test-`.p8` wie in `test_relay.py`): `test_schluessel` (ohne/falscher/gesperrter → 401; Datei enthält den Schlüssel nicht im Klartext); `test_voip_weitergabe` (Attrappe bekommt `/3/device/<token>`, `apns-push-type: voip`, `apns-topic: org.telrise.softphone.voip`, `enc` unverändert); `test_alert` (Topic ohne `.voip`, `apns-collapse-id`); `test_limit` (121. Push in derselben Minute → 429 mit `Retry-After` ≥ 1, andere Installation unberührt, nach 60 s mit gestelltem `jetzt` wieder 200); `test_token_besitz` (A schickt, B → 403; A meldet ab, B → 200; nach 91 Tagen ohne Push von A → B übernimmt); `test_sperren_gibt_tokens_frei`; `test_cli_waehrend_betrieb` (`cli(["installation", "neu", "X"])` während der App läuft → Schlüssel sofort gültig; `sperren` → nächste Anfrage 401; `liste` hat beide); `test_anfragen` (zu groß 413, unbekannter `call`-Schlüssel 400, Token kein Hex 400, keine Namen im Protokoll per `caplog`-Ersatz `logging`-Handler); `test_bad_device_token` (Attrappe 400 `BadDeviceToken` bei prod → zweiter Versuch, Ergebnis 200).
- [ ] Umsetzen; `tests/run.sh test_relay_zentral test_relay` grün; Commit „Zentraler Push-Dienst: Schlüssel je Installation, Mengenlimit, Token-Besitz“.

### Task 3: Ports von außen über die Zentrale

Die Spec (§6 Statusseite) verlangt die Prüfung „über den zentralen Push-Dienst als Gegenstelle, wenn eingetragen“; B4 liefert die Gegenstelle. **[Festlegung]** Nur TCP, nur die Adresse des Aufrufers, feste Ports.

**Files:** Modify `push-relay/zentrale.py`, `tests/test_relay_zentral.py`.

**Interfaces – Produces:** `zentrale.ERREICHBAR_PORTS = (80, 443, 5060, 5061)`; `zentrale.aufrufer_ip(request, proxy_netze: list) -> str` (letzter Eintrag von `X-Forwarded-For` nur, wenn `request.remote` in `proxy_netze`); `async zentrale.pruefe_ports(ip: str, ports: tuple[int, ...], zeitlimit: float = 3.0) -> dict[int, bool]` (gleichzeitig); `POST /v1/erreichbar` (Anmeldung wie `/v1/push`, Körper leer) → `{"ip": str, "ports": {"80": bool, …}}`, höchstens einmal je 60 s und Installation (sonst 429), zählt nicht zum Push-Limit. `build_zentrale_app(..., ports: tuple[int, ...] = ERREICHBAR_PORTS)`.

- [ ] Tests (rot): `test_erreichbar` mit `ports=(<offener Testport>, <geschlossener>)` → `{offen: true, geschlossen: false}`, `ip == "127.0.0.1"`; zweiter Aufruf binnen 60 s 429; `X-Forwarded-For: 203.0.113.5` von 127.0.0.1 (Proxy-Netz) → `ip == "203.0.113.5"`, mit `proxy_netze=[]` → `127.0.0.1`; Körper mit fremder IP wird ignoriert.
- [ ] Umsetzen; `tests/run.sh test_relay_zentral` grün; Commit.

### Task 4: Weiterleitung im örtlichen Relay

**Files:** Create `push-relay/weiterleitung.py`; Modify `push-relay/relay.py` (`/push`, `outbox_loop`, `status_dict`, `main`), `tests/test_relay_zentral.py`.

**Interfaces – Consumes:** Task 1 (`call_aussen`), Task 2 (Anfrageformat). **Produces:**
- `weiterleitung.Zentrale(url: str, ordner: Path, zeitlimit: float = 5.0)`: `aktiv -> bool` (url und `ordner/zentrale.json` mit `schluessel`; mtime), `async voip(token, call: dict, umgebung: str, wechseln: bool) -> tuple[int, str]`, `async app(token, payload, umgebung, alert: bool, collapse: str) -> tuple[int, str]`, `async abmelden(token) -> int`, `merken(instanz: str, token: str)` / `tokens_von(instanz) -> list[str]` (Datei `ordner/gesendet.json`, je Instanz höchstens 4 Tokens), `letztes: str` (Zeit, Art, Status). Netzfehler/Zeitlimit → `(0, "<Fehler>")`.
- `/push`: ohne APNs und mit `zentrale.aktiv` → `voip(...)` mit `umgebung` wie bisher aus dem Hinweis (`apns.dev`/`env=dev`) und `wechseln = (apns.env == "auto")`; 200 → `{"delivered": "zentrale"}`, sonst 502 `{"error": "zentrale", "status", "body"}`; ohne beides wie bisher 503.
- `outbox_loop`: ohne APNs und mit `zentrale.aktiv` → `app(...)`; neue Auftragsart `{"art": "abmelden", "instanz": str, "tokens": [str]}` → `abmelden` für `tokens_von(instanz) + tokens` (nur mit `aktiv`).
- `status.json` neu `"zentrale": {"aktiv": bool, "url": str, "letztes": str}`.

- [ ] Tests (rot), Ende zu Ende in-process (Spec §3 B4): örtlicher Relay ohne APNs-Schlüssel, Zentrale (Task 2) und APNs-Attrappe auf drei Ports. `test_kette_voip` (Kamailio-URL wie in der Vorlage mit `enc=1` → `{"delivered": "zentrale"}`, Attrappe bekommt `enc`, keinen Namen); `test_kette_alert` (Outbox-Auftrag → Attrappe `apns-push-type: alert`); `test_ohne_schluesseldatei` (503 wie bisher, nichts an der Zentrale); `test_eigener_apns_geht_vor` (APNs-Schlüssel da → Zentrale bekommt nichts); `test_weiterleitung_nach_abbruch_von_kamailio` (Zentrale-Attrappe verzögert 2,5 s, Client bricht nach 2 s ab → Attrappe bekommt den Push trotzdem); `test_zentrale_weg` (Port zu → 502 binnen 6 s); `test_abmelden_auftrag` (nach einem Push mit `uid` U ein Auftrag `abmelden` U → Zentrale meldet das VoIP-Token ab, danach kann eine zweite Installation es benutzen); `status.json` hat `zentrale.aktiv`.
- [ ] Umsetzen; `tests/run.sh test_relay_zentral test_relay test_push_enc` grün; Commit „Push-Relay: Weiterleitung an den zentralen Push-Dienst“.

### Task 5: telrise – Schlüssel der Zentrale, Überwachung, Ports

**Files:** Create `push_zentrale.py`, `tests/test_push_zentrale.py`; Modify `anlage_asterisk.py` (Registrierung nach `phoneapp.register`, nur ohne CME).

**Interfaces – Produces:**
- `push_zentrale.RE_SCHLUESSEL = r"^cpz1\.[0-9a-f]{8}\.[A-Za-z0-9_-]{43}$"`; DB-Dokument `push-zentrale` `{"schluessel", "name", "meldung_an"}`; Datei `<data>/zentrale/zentrale.json` `{"schluessel"}` (0600, atomar; gelöscht beim Entfernen).
- `push_zentrale.gesetzt(db) -> bool`; `push_zentrale.ich(url, schluessel, zeitlimit=5) -> str` (Name; wirft `PushZentraleFehler(ValueError)`: 401 → „Der Schlüssel ist ungültig oder gesperrt.“, sonst „Zentraler Push-Dienst nicht erreichbar: …“).
- `push_zentrale.Wache(db, url: str, senden=jitsi.send_mail, abruf=<urllib-GET/POST>)`: `pruefen(jetzt: float) -> None`, `ports_pruefen(jetzt: float) -> None`, `zustand() -> dict` = `{"ok": bool | None, "seit": float | None, "fehler": str, "gemeldet": bool, "erreichbar": {"ip", "ports", "zeit"} | None}`; `starten()` (Daemon-Thread: `pruefen` alle `PRUEF_TAKT = 300` s, `ports_pruefen` alle `PORT_TAKT = 3600` s, nur mit gesetztem Schlüssel). `AUSFALL_MELDEN = 600`. Mail Betreff „Telefonanlage: zentraler Push-Dienst nicht erreichbar“, Text mit Zeitpunkt und Fehler, Folge für iPhones („klingeln nur bei laufender App oder im WLAN mit Local Push“).
- Routen (`push_zentrale.register(app, cfgdir, data: Path) -> Wache`): `GET /api/push-zentrale` → `{"url", "gesetzt", "name", "meldung_an", "zustand"}` (nie der Schlüssel); `PUT` `{"schluessel"?: str, "meldung_an"?: str}` → Format prüfen (400 „Ungültiger Schlüssel.“), `ich()` (Fehler → 400 mit dessen Text, nichts gespeichert), speichern, Datei schreiben, sofort `pruefen`; `meldung_an` per `acme.RE_EMAIL` oder leer; ohne `PUSH_ZENTRALE_URL` 400 „Kein zentraler Push-Dienst eingetragen (PUSH_ZENTRALE_URL).“; `DELETE` → Dokument und Datei weg.

- [ ] Tests (rot) `test_push_zentrale.py` (Flask-Testclient wie `test_module.py`, `TELRISE_ANMELDUNG=offen`, Zentrale als `http.server`-Attrappe im Thread, Zeit gestellt): PUT gültig → 200, Datei 0600 mit Schlüssel, GET ohne Schlüssel im JSON; PUT falsches Format 400; Attrappe 401 → 400 „ungültig oder gesperrt“, nichts gespeichert; DELETE → Datei weg; Wache: Ausfall bei 0 s, 300 s → `ok False`, keine Mail; 600 s → genau eine Mail an `meldung_an`; 900 s → keine zweite; wieder gesund, neuer Ausfall → neue Mail; `apns: false` gilt als Ausfall; ohne SMTP keine Mail, kein Fehler; ohne `meldung_an` geht sie an die E-Mail aus `telrise-acme`; `ports_pruefen` speichert `erreichbar`, 429 der Zentrale lässt den alten Stand stehen. Mit `ANLAGE=cme`: `/api/push-zentrale` 404.
- [ ] Umsetzen; `tests/run.sh test_push_zentrale` grün; Commit „telrise: zentraler Push-Dienst (Schlüssel, Überwachung, Mail, Ports)“.

### Task 6: Geräteschlüssel bei der Provisionierung

**Files:** Modify `phoneapp.py` (`client_info`, `admin_mobile_delete`), `tests/test_push_enc.py` (Teil telrise).

**Interfaces – Produces:** In `mobiles()[name]` die Felder `push_key` (Base64, 32 Byte) und `instanz`. `/client/v1/info` ohne CME für Apps zusätzlich: `push_key` (nur über TLS, Parameter `instance` gültig; Schlüssel wird beim ersten Mal erzeugt, `instanz` aktualisiert) und `push_key_id` (`sha256(schluessel).hexdigest()[:8]`, immer wenn ein Schlüssel existiert). Danach `geraete.json` neu (alle Geräte mit Schlüssel und Instanz). Löschen eines Geräts ohne CME: `geraete.json` neu und Outbox-Auftrag `{"time", "art": "abmelden", "instanz", "tokens": [<APNs-Token der Mitteilungen>]}`.

- [ ] Tests (rot) in `test_push_enc.py`: `/client/v1/info?…&instance=<UUID>` über TLS (`environ_overrides={auth.UEBER_TRAEFIK: True, "wsgi.url_scheme": "https"}`) → `push_key` 44 Zeichen Base64, `geraete.json[uuid] == push_key`, zweiter Aufruf gleicher Schlüssel; ohne TLS kein `push_key`, aber `push_key_id`, wenn schon erzeugt (`test_info_push_key_id`); ohne gültiges `instance` kein Schlüssel; `art == "telefon"` nie; Instanz wechselt → `geraete.json` nur noch neue Instanz; Gerät löschen → Eintrag weg und Outbox-Auftrag `abmelden`; mit `ANLAGE=cme` (wie `test_phoneapp.py`) liefert `/client/v1/info` genau die bisherigen Schlüssel.
- [ ] Umsetzen; `tests/run.sh test_push_enc test_phoneapp` grün; Commit „Provisionierung: Push-Schlüssel je App-Gerät (nur über TLS)“.

### Task 7: Statusseite, Assistent, Karte im Tab Softphone

**Files:** Modify `setupstatus.py` (`evaluate_anlage`, `register_anlage`), `einrichtung.py` (`erfuellt`), `static/einrichtung.js` (`schrittPush`), `static/phoneapp.js` (Karte „Zentraler Push-Dienst“), `tests/test_setupstatus.py`, `tests/test_einrichtung.py`.

**Interfaces – Consumes:** Task 5 (`gesetzt`, `Wache.zustand`, Routen). **Produces:**
- `evaluate_anlage(..., zentrale: dict | None = None, jetzt: float | None = None)` (neue Parameter am Ende, Standard = bisheriges Verhalten). `zentrale` = `Wache.zustand()` oder None ohne Schlüssel.
- Zeile `ports`: None → OFF „Prüfung von außen braucht den zentralen Push-Dienst als Gegenstelle (kein Schlüssel eingetragen).“; `erreichbar` None → INFO „Noch nicht geprüft.“; alle offen → OK „Von <ip> aus erreichbar: TCP 80, 443, 5060, 5061.“; sonst WARN „Von <ip> aus nicht erreichbar: TCP …. Portweiterleitung im Router prüfen.“
- Zeile `push`: APNs → wie bisher; sonst Schlüssel → OK „Über den zentralen Push-Dienst.“; sonst INFO wie bisher.
- Neue Zeile `push_zentrale` „Zentraler Push-Dienst“ direkt nach `push`, nur mit Schlüssel: `ok` None INFO „Noch nicht geprüft.“, True OK „Erreichbar.“, False und `jetzt - seit < 600` WARN, sonst BAD „Seit <HH:MM> nicht erreichbar: <fehler>“.
- Assistent: `erfuellt["push"] = apns_da(data) or push_zentrale.gesetzt(db)`. `schrittPush`: Feld „Schlüssel für den zentralen Push-Dienst“, Knopf „Speichern“ (`PUT /api/push-zentrale`, Fehlertext anzeigen), Zustand aus `GET`; der Hinweis „folgt mit einer späteren Version“ entfällt; eigener APNs-Schlüssel weiter über den Tab Softphone.
- Tab Softphone: Karte nur, wenn `GET /api/push-zentrale` 200 liefert (mit CME 404 → nichts sichtbar): URL, Name, Zustand, Feld Schlüssel, Feld „Meldung an“ (E-Mail), Knöpfe Speichern/Entfernen.

- [ ] Tests (rot): `test_setupstatus.py` – ohne `zentrale` Zeilen und Texte genau wie bisher (Liste der IDs wie `SETUP_ZEILEN` in `ablaeufe.py`); mit Zustand die vier `push_zentrale`-Fälle (599 s WARN, 600 s BAD) und die drei `ports`-Fälle; `push` OK über Zentrale. `test_einrichtung.py` – Schritt `push` erfüllt nach gesetztem Schlüssel (Dokument direkt in der DB), ohne nicht.
- [ ] Umsetzen; `node --check static/einrichtung.js static/phoneapp.js`; `tests/run.sh test_setupstatus test_einrichtung` grün; Commit.

### Task 8: Compose, Image, Stack der Zentrale

**Files:** Modify `push-relay/Dockerfile` (`COPY *.py ./` statt `COPY relay.py .`), `installation/docker-compose.yml` (Dienste `relay` und `web`: `PUSH_ZENTRALE_URL: ${PUSH_ZENTRALE_URL:-https://push.example.com}`; Kopfkommentar), `tests/test_install_compose.py`; Create `push-zentrale/docker-compose.yml`.

**Interfaces – Produces:** `push-zentrale/docker-compose.yml`: Dienst `zentrale`, Image `ghcr.io/twiederh/telrise-push-relay:${IMAGE_TAG:?…}`, `container_name: telrise-push-zentrale`, Umgebung `RELAY_ROLLE=zentral`, `RELAY_HTTP_HOST=0.0.0.0`, `RELAY_HTTP_PORT=8093`, `RELAY_DATA_DIR=/data`, `APNS_TEAM_ID`, `APNS_KEY_ID`, `APNS_KEY_PATH=/data/apns/AuthKey.p8`, `TZ`; Volume `zentrale-daten:/data`; Netz `proxy` (extern) und Labels `traefik.enable=true`, `traefik.docker.network=proxy`, Router `push-zentrale` `Host(\`push.example.com\`)`, `entrypoints=https`, `tls.certresolver=letsencrypt`, Service-Port 8093; kein Port auf dem Host. Kopfkommentar: Ausrollen macht Max (§7), Schlüssel anlegen mit `docker exec telrise-push-zentrale python3 relay.py installation neu <Name>`.

- [ ] Tests (rot) `test_install_compose.py`: `relay` und `web` haben `PUSH_ZENTRALE_URL` mit dem Standard; `push-zentrale/docker-compose.yml` lädt als YAML, `RELAY_ROLLE == "zentral"`, keine `ports:`, Label-Router mit `certresolver=letsencrypt`; Dockerfile kopiert `pushenc.py`, `zentrale.py`, `weiterleitung.py` (Glob).
- [ ] Umsetzen; `docker build push-relay` baut; `tests/run.sh test_install_compose` grün; Commit.

### Task 9: Ende-zu-Ende I13 in der Installation

**Files:** Modify `tests/installation/los.sh` (Container `telriseinst-zentrale` .6 und `telriseinst-apns` .7 aus `telriseinst-relay`, aufräumen in `weg()`), `tests/installation/ablaeufe.py` (`i13`, `main`), Create `tests/installation/apns_attrappe.py` (aiohttp, HTTP/1.1 auf :8443, merkt sich Anfragen, `GET /empfangen`).

**Interfaces – Consumes:** Tasks 1–8. Zentrale mit `APNS_URL=http://172.28.250.7:8443`, Test-`.p8` (wie I-Tests: im Container erzeugt) und `RELAY_PROXY_NETZE=` leer.

- [ ] I13 (nach I12, gleicher Aufruf-Stil wie `i12`): Schlüssel per `docker exec telriseinst-zentrale python3 relay.py installation neu I13`; `PUSH_ZENTRALE_URL=http://172.28.250.6:8093` in `.env` des Servers und `docker compose up -d relay web`; `PUT /api/push-zentrale` → 200, `/api/setup` hat `push_zentrale` OK binnen 10 s und `push` OK; `/client/v1/info?ext=21&device=EINapp&instance=<UUID>&tls=1` über `https://anlage.test` (Zertifikat aus I10) → `push_key`; im Relay-Container per `python3 -c` (urllib) `GET 127.0.0.1:8092/push` im Kamailio-Format mit `uid=<urn:uuid:UUID>`, `enc=1`, `from-name-hex` von „Jörg“ → `{"delivered": "zentrale"}`; `GET /empfangen` der Attrappe: ein VoIP-Push, `enc` entschlüsselt mit `push_key` ergibt „Jörg“, kein „Jörg“ im Rohtext. Danach `relay.py installation sperren <id>` → nächster Push 502, `/api/setup` nach `Wache.pruefen` unverändert OK (Gesundheit ≠ Schlüssel).
- [ ] `tests/installation/los.sh` grün (I1–I13); Commit „Installation: Ablauf I13 (Push über die Zentrale)“.

### Task 10: iOS-App – Schlüssel, `telrise-enc=1`, Entschlüsseln

**Files:** Create `softphone/Telrise/Core/PushSchluessel.swift`; Modify `softphone/Telrise/Core/ClientAPI.swift`, `PhoneSettings.swift` (`apply(info:)`, `accountFingerprint`), `SIPManager.swift` (`uriParams`, `incomingPush`).

**Interfaces – Produces:**
- `enum PushSchluessel`: `static func speichern(_ base64: String) -> Bool`, `static func loeschen()`, `static var id: String?` (erste 8 Hex-Zeichen von SHA-256 über die 32 Rohbytes, nicht den Base64-Text; wie `push_key_id` in phoneapp.py), `static var vorhanden: Bool`, `static func entschluesseln(_ enc: String, callId: String) -> (fromURI: String, name: String)?` (`AES.GCM.SealedBox(combined:)`, `AES.GCM.open(_:using:authenticating: Data(callId.utf8))`, JSON-Schlüssel `from-uri`, `display-name`). Keychain: Dienst `org.telrise.softphone.push`, Konto `push-key`, `kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly` (PushKit weckt die App auch vor dem Entsperren).
- `ClientAPI.Info`: `pushKey: String?` (`push_key`), `pushKeyID: String?` (`push_key_id`); `info()` schickt unter iOS `instance = SIPManager.sipInstanceUUID`.
- `apply(info:)`: `pushKey` gesetzt → speichern; sonst `pushKeyID == nil` oder `!= PushSchluessel.id` → löschen. `accountFingerprint` enthält `PushSchluessel.vorhanden` (Neuanmeldung mit/ohne `telrise-enc=1`).
- `uriParams` (iOS, Gateway, mit VoIP-Token): `…;telrise-enc=1` nur mit Schlüssel.
- `incomingPush`: `payload["enc"]` vorhanden → entschlüsseln vor `reportIncoming`; scheitert es → `from = ""`, `name = ""` (Handle „Unbekannt“), Protokollzeile „Push nicht entschlüsselbar“, `reportIncoming` wird immer aufgerufen.

- [ ] Umsetzen (keine Swift-Testziele im Projekt; Prüfung über Build und Review, Format über die Gegenprobe in `test_push_enc`).
- [ ] `cd softphone && ONLY=ios zsh build.command` ohne `error:`; zusätzlich `ONLY=mac` baut (gemeinsamer `Core`); Commit „iOS: Anrufername im Push entschlüsseln (CryptoKit)“.

### Task 11: Doku und Gesamtlauf

**Files:** Create `docs/superpowers/specs/2026-12-16-installation-b4-bericht.md`; Modify `CLAUDE.md` (Abschnitt Installation: B4-Absatz; Tabelle „Aufbau“: push-relay mit Rolle zentral, `push_zentrale.py`; Abschnitt „Bauen und Testen“: I13, neue Testdateien), `README.md` (nur falls dort B1–B3 beschrieben sind: ein Absatz B4).

- [ ] Bericht nach dem Muster des B3-Berichts: Umfang, Festlegungen dieses Plans, Testergebnisse, offen (Ausrollen der Zentrale, echtes iPhone, Alert-Pushes im Klartext, Erreichbarkeit nur TCP/IPv4, Token-Konflikt bei Neuinstallation nur über `sperren`).
- [ ] `tests/run.sh`, `tests/anlage/los.sh`, `tests/installation/los.sh` grün; Commit „Installation B4: Doku“.
