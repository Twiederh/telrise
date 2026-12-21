# Bericht: Installation B4 (zentraler Push-Dienst)

Stand 16.12.2026. Zum Plan `docs/superpowers/plans/2026-12-16-installation-b4.md`, Entwurf `docs/superpowers/specs/2026-12-16-installation-design.md` §7. In `main`; die Zentrale ist nicht ausgerollt. Die Zentrale läuft noch nirgends.

## Ergebnis
Installationen ohne eigenen APNs-Schlüssel wecken iPhones über einen zentralen Push-Dienst. Jede Installation hat dort einen eigenen Schlüssel und ein Mengenlimit. Ein Geräte-Token gehört der Installation, die es zuerst zustellt. telrise überwacht den Dienst und meldet Ausfälle per Mail. Name und Nummer des Anrufers gehen für neue iOS-Apps nur verschlüsselt hinaus (AES-256-GCM, Schlüssel je Gerät); die Zentrale sieht nur Token, Anrufkennung und `enc`. Über die Zentrale prüft die Anlage auch ihre Ports von außen; die Zeile `ports` der Statusseite ist damit kein Platzhalter mehr.

Mit `ANLAGE=cme` ändert sich nichts: Das `kamailio.cfg`-Template ist im CME-Betrieb gleich (`&enc=` nur unter `WITH_ASTERISK`). `/client/v1/info` liefert dieselben 13 Schlüssel wie vorher, und die Fixtures unter `tests/daten/` sind unberührt. `/api/push-zentrale` ist nicht registriert. Der Relay im CME-Stack verhält sich ohne `zentrale/zentrale.json` und ohne `enc` wie bisher; `tests/test_relay.py` ist unverändert grün. `.github/workflows`, `docker-compose.yml`, `docker-compose.traefik.yml`, `docker-compose.anlage.yml` und `agent.UMGEBUNG_ERLAUBT` sind nicht geändert. Die Zentrale läuft aus dem vorhandenen Image `telrise-push-relay`.

## Was gebaut ist
- **Zentrale (`push-relay/zentrale.py`, `RELAY_ROLLE=zentral`):**
  - Endpunkte: `POST /v1/push`, `POST /v1/abmelden`, `GET /v1/ich`, `POST /v1/erreichbar`, `GET /health`, jeweils mit `Authorization: Bearer cpz1.<8 hex>.<43>`.
  - `installationen.json` enthält nur den sha256 des Schlüssels. Der Vergleich läuft zeitkonstant, auch für unbekannte IDs.
  - Kommandozeile: `relay.py installation neu|sperren|liste`. Sie wirkt im laufenden Dienst bei der nächsten Anfrage (mtime/inode, `flock`, atomar).
  - Reihenfolge der Prüfungen: 401 → 429 (120 je gleitender Minute, `Retry-After`) → 413/400 (strenge Prüfung, auch unbekannte Felder) → 403 → 503 (kein APNs) → APNs. Bei BadDeviceToken mit `wechseln` wird einmal die andere Umgebung versucht.
  - Token-Besitz in `tokens.json` (nur sha256): Der Besitz wird erst nach APNs 200 vergeben. Er verfällt nach 410/Unregistered und nach 90 Tagen ohne Push, und eine gesperrte Installation besitzt nichts mehr.
  - `/v1/erreichbar` prüft TCP 80, 443, 5060 und 5061 der Aufruferadresse. XFF gilt nur aus `RELAY_PROXY_NETZE` und wird von rechts nach links gelesen: Einträge aus `RELAY_PROXY_NETZE` werden übersprungen (mehrere Proxys, etwa NPM vor Traefik), der erste andere ist der Aufrufer. Ist er keine Adresse oder Loopback, link-local, reserviert usw., oder liegen alle Einträge in den Proxy-Netzen, gilt die Verbindungsadresse. `RELAY_PROXY_NETZE` muss deshalb jeden Proxy davor abdecken (Kommentar in `push-zentrale/docker-compose.yml`). Höchstens einmal pro Minute, zählt nicht zum Push-Limit.
  - Protokoll ohne Namen, Nummern und volle Tokens (httpx/hpack auf WARNING).
- **Weiterleitung (`push-relay/weiterleitung.py`, `relay.py`):**
  - Sie greift nur ohne eigenen APNs-Schlüssel und nur mit `PUSH_ZENTRALE_URL` und einem Schlüssel in `zentrale/zentrale.json`.
  - VoIP-Pushes und Outbox-Mitteilungen (alert, background) gehen an die Zentrale. Local Push und FCM bleiben örtlich.
  - Zeitlimit 5 s, Lauf als Task hinter `asyncio.shield`: Gibt Kamailio nach 2 s auf, kommt der Push trotzdem an.
  - `gesendet.json` merkt bis zu 4 zugestellte Tokens je Instanz.
  - Outbox-Auftrag `abmelden` (aus telrise beim Löschen eines Geräts) meldet die gemerkten Tokens und das Alert-Token ab. Wiederholt wird nach 1, 5, 30 und 30 min, dann gibt er mit einer Warnung auf.
  - `status.json` zeigt unter `zentrale` die Felder `aktiv`, `url` und `letztes`.
- **Verschlüsselung (`push-relay/pushenc.py`, Kamailio):**
  - Kamailio hängt `&enc=1` an, wenn der Contact `telrise-enc=1` trägt (nur `WITH_ASTERISK`; der rohe Wert der App geht nie in die URL). Der Relay liest den Schlüssel der Instanz aus `geraete.json`.
  - `enc` = Base64 von Nonce(12) ‖ Chiffrat ‖ Tag(16), Klartext `{"display-name","from-uri"}`, AAD = Call-ID.
  - Mit `enc` sind `display-name`, `from-uri` und `loc-args` leer, und `last_push` und das Protokoll enthalten keinen Namen.
  - Call-ID, Name und Nummer werden vorher auf 200 Zeichen gekürzt, bis `enc` ≤ 1024 ist.
  - Abbruch-Pushes werden nie verschlüsselt (sie haben keinen Namen). `enc=1` ohne Schlüssel ergibt Klartext.
- **Geräteschlüssel (`phoneapp.py`):**
  - `/client/v1/info` erzeugt beim ersten Aufruf über TLS mit gültiger `instance` 32 Byte (`push_key`). Voraussetzungen: ohne CME, `art != "telefon"`, `UEBER_TRAEFIK` und https.
  - `push_key_id` kommt immer, sobald ein Schlüssel existiert.
  - Eine Instanz gehört genau einem Gerät. `geraete.json` (0600/0700, atomar) wird nach jeder Änderung und beim Start geschrieben.
  - Die Instanz merkt sich telrise bei jeder gültigen `instance`, auch ohne TLS (nur `push_key` braucht TLS); `geraete.json` enthält weiter nur Geräte mit Schlüssel.
  - Löschen eines App-Geräts schreibt den Auftrag `abmelden` mit der Instanz, damit der Relay auch das VoIP-Token freigibt.
- **telrise (`push_zentrale.py`):**
  - Dokument `push-zentrale` (`schluessel`, `name`, `meldung_an`), Routen `GET/PUT/DELETE /api/push-zentrale`.
  - PUT prüft zuerst URL, Adresse und Format, dann `/v1/ich`, schreibt danach erst die Datei für den Relay und zuletzt das Dokument. Der Schlüssel steht nie in Antwort, Protokoll oder Mail.
  - Die Wache prüft alle 300 s `/health` und danach `GET /v1/ich` mit dem Schlüssel; 401/403 ergibt den Ausfall „Schlüssel ungültig oder gesperrt“ (eigener Betreff und Text in der Mail, Schlüssel nie darin). Ab 600 s Ausfall geht eine Mail je Ausfall hinaus; scheitert der Versand, wird er erneut versucht. Ports von außen werden alle 3600 s geprüft. Beim Abruf werden keine Umleitungen befolgt.
- **Oberfläche (`setupstatus.py`, `einrichtung.py`, `static/einrichtung.js`, `static/phoneapp.js`):**
  - Zeile `ports` (OFF ohne Schlüssel, INFO, OK, WARN mit den geschlossenen Ports).
  - `push` ist auch über die Zentrale ok.
  - Neue Zeile `push_zentrale` (WARN unter 600 s, dann BAD, Text „Seit HH:MM nicht erreichbar: …“ bzw. „Seit HH:MM Schlüssel ungültig oder gesperrt“).
  - Der Schritt Push im Assistenten nimmt den Schlüssel an, und Statusseite und Assistent sind sich einig (`apns_da or gesetzt`).
  - Karte „Zentraler Push-Dienst“ im Tab Softphone (nur ohne CME): Schlüssel, „Meldung an“, Entfernen.
- **Compose und Stack:**
  - `installation/docker-compose.yml`: `PUSH_ZENTRALE_URL=${PUSH_ZENTRALE_URL:-https://push.example.com}` für `web` und `relay`.
  - `push-relay/Dockerfile` kopiert `*.py`.
  - `push-zentrale/docker-compose.yml` ist nur vorbereitet: Traefik `push.example.com`, Port 8093, Netz `proxy`, `./apns/AuthKey.p8` nur lesbar, Healthcheck auf `/health`.
- **iOS (`softphone/Telrise/Core/PushSchluessel.swift`, `ClientAPI`, `PhoneSettings`, `SIPManager`):**
  - Schlüssel im Schlüsselbund (`AfterFirstUnlockThisDeviceOnly`), im Speicher zwischengespeichert. `info()` schickt `instance`.
  - `;telrise-enc=1` nur mit Schlüssel; der Fingerprint löst die Neuanmeldung aus.
  - PushKit entschlüsselt vor `reportNewIncomingCall`. Scheitert es: „Unbekannt“, gemeldet wird trotzdem.
  - `push_key_id` passt nicht oder Speichern scheitert → Schlüssel löschen.
  - Builds 658/659 iOS und Mac ohne Fehler.
- **Ende-zu-Ende (`tests/installation/los.sh`, `ablaeufe.py`, `apns_attrappe.py`):** I13 mit Zentrale (.6) und APNs-Attrappe (.7) im Testnetz.

## Geprüft
| Prüfung | Ergebnis |
|---|---|
| `tests/run.sh` | 46 von 46 Dateien ok, Exit 0 |
| `tests/anlage/los.sh` | 96 von 96 Abläufen ok, 1738 s |
| `tests/installation/los.sh` | I1–I13 grün, 575 s (I13 41 s + 13 s) |
| `node --check` | `static/einrichtung.js`, `static/phoneapp.js` ok (Task 7) |
| `ONLY=ios`/`ONLY=mac zsh softphone/build.command` | Build 659 (`516ad15`): iOS und macOS ERFOLG, kein `error:` |
| Format-Gegenprobe | Python `cryptography` verschlüsselt, Swift `PushSchluessel` entschlüsselt; ID gleich, falsche AAD scheitert (Task 10, nicht eingecheckt) |

| Ablauf / Test | Beleg |
|---|---|
| I13 | Schlüssel per `installation neu` erzeugt (stdin, nicht in der Kommandozeile), `PUT /api/push-zentrale` 200, `/api/setup` 11 Zeilen mit `push`/`push_zentrale` ok. Ports von außen über `/v1/erreichbar` ok. `push_key` nur über `https://anlage.test/client/v1/info`, über HTTP nur die ID. Push wie Kamailio → Relay → Zentrale → Attrappe: genau ein VoIP-Push, „Jörg“ und Nummer nur in `enc`, mit `push_key` unabhängig entschlüsselt. Nach `sperren`: 502 (Zentrale 401), nichts bei der Attrappe |
| `test_sperren_gibt_tokens_frei` | Gerät einer gesperrten Installation geht sofort an eine andere |
| `test_cli_waehrend_betrieb` | `neu`/`sperren` während der Dienst läuft: wirkt bei der nächsten Anfrage, nichts geht verloren |
| `test_weiterleitung_nach_abbruch_von_kamailio` | Attrappe 2,5 s verzögert, Client gibt nach 2 s auf: Push kommt trotzdem an |
| `test_zentrale_weg` | Port zu → 502 binnen 5 s, hängende Zentrale → Zeitlimit, nichts gemerkt |
| `test_enc_ohne_schluessel_klartext` | `enc=1` ohne Schlüssel: Klartext, nie ein Push ohne Namen und ohne `enc` |
| `test_info_push_key_id` | ohne TLS oder ohne Instanz nur `push_key_id` |

Neue Python-Tests: `test_relay_zentral`, `test_push_enc`, `test_push_zentrale`, Erweiterungen in `test_setupstatus`, `test_einrichtung`, `test_install_compose`. Die Tasks 2, 3, 4, 5, 8 und 10 hatten nach dem Review eine Nachbesserung. Task 2 hatte zwei wichtige Funde: Ein Token mit `\n` kam durch die Prüfung, und der Besitz wurde schon vor der Zustellung vergeben, sodass `tokens.json` unbegrenzt wuchs.

## Entscheidungen
- Eine gesperrte Installation besitzt keine Tokens mehr. Das ist der Weg für eine Neuinstallation mit neuem Schlüssel; die Kommandozeile schreibt `tokens.json` nie.
- Alert-Pushes (gehalten, Lobby) bleiben Klartext. Verschlüsselt ginge das nur mit einer Notification Service Extension.
- Standard-URL `https://push.example.com` in der Compose-Datei der Installation, nur von Hand in `.env` änderbar (nicht über den Agent). Ohne Schlüssel ist sie wirkungslos.
- `push_key_id` = sha256 über die 32 Rohbytes (nicht über Base64), erste 8 hex; App und telrise rechnen gleich.
- Ein Token gehört der Installation, die es zuerst **erfolgreich zustellt** (nicht der ersten Anfrage).
- Mit CME kommt `/api/push-zentrale` als 500 „404 Not Found“ (`on_error`, wie in B3), nicht als 404.
- Ports ohne Schlüssel: OFF „… (kein Schlüssel eingetragen)“ statt „(noch nicht verfügbar)“; WARN unter 600 s mit demselben Text wie BAD.
- I13 startet telrise nach dem Sperren neu, damit die Wache sofort prüft; von außen lässt sich `pruefen` mit gesperrtem Schlüssel nicht auslösen. Erwartet wird seit der Fix-Welle Zeile `push_zentrale` WARN „Schlüssel ungültig oder gesperrt“ (vorher ok).

## Zurückgestellt
- Zentrale:
  - Zwei Installationen können gleichzeitig um ein freies Token wetteifern (beide stellen zu).
  - Für 401 gibt es kein Limit: Ratenbegrenzung gehört in den Proxy davor.
  - Die Kommandozeile als root (`docker exec -u 0`) macht `installationen.json` für den Dienst unschreibbar.
  - `wait_closed` hat kein Zeitlimit; die 60-s-Zeitstempel je Installation werden nie aufgeräumt.
  - `/health` meldet 200 auch ohne APNs-Schlüssel (`apns: false`).
  - Fehlt `./apns/AuthKey.p8`, legt Docker einen Ordner an.
- Relay:
  - Das Access-Log von aiohttp im örtlichen Relay enthält weiter die ganze Anfrage-URL (`from-uri`, Name als Hex, Token), auch mit `enc`. Es bleibt örtlich und ist bewusst unverändert (gleicher Relay wie im CME-Stack).
  - Ein in telrise gelöschtes Gerät bleibt bis zum Ablauf seiner Anmeldung bei Kamailio (iOS bis 7 Tage). Ein Push in dieser Zeit beansprucht sein Token bei der Zentrale wieder für diese Installation, die Abmeldung ist dann wirkungslos.
  - Ein kaputter Base64-Eintrag in `geraete.json` macht die ganze Datei unbrauchbar.
  - Ein `OSError` im Abmelde-Task verliert den Auftrag still.
  - Gemerkte Tokens werden nicht per `TOKEN_RE` geprüft.
  - Der Abbruch-Push mit eigenem APNs kürzt eine Call-ID über 200 Zeichen nicht.
  - Abmelde-Aufträge ohne aktive Zentrale werden verworfen.
  - Das `shield` ist ungetestet (aiohttp 3.14 bricht Handler ohnehin nicht ab).
- telrise:
  - Der Stand der Ports liegt nur im Speicher.
  - PUT wartet bei langsamer Zentrale bis 2 × 5 s.
  - DELETE löscht per rohem SQL; die Route hat keinen eigenen Auth-Test.
  - `_write_privat` und die TLS-Prüfung sind doppelt zu `push_zentrale.datei_schreiben` bzw. `auth.ueber_https`.
  - `b64decode` von `push_key` ist ohne Schutz.
- Oberfläche: Ohne Wache gilt Parität als erfüllt; bei `!ok` bleibt eine veraltete Karte stehen; nach dem Entfernen fehlt eine Erfolgsmeldung; es gibt keine JS-Tests.
- I13: HTTPS ohne Prüfung gegen die Pebble-CA; die Zeile `ports` setzt voraus, dass I10 vorher lief.
- iOS: Base64 von `enc` wird streng dekodiert (der Relay schickt Standard-Base64 mit Padding, passt).

## Fix-Welle nach dem Gesamt-Review
- I1: Instanz auch ohne TLS gemerkt, sonst verfehlte `abmelden` das VoIP-Token (`tests/test_push_enc.py`).
- M1: `&enc=1` nur bei `telrise-enc=1`, nie der rohe Parameter (`tests/test_kamailio_cfg.py`, nur Asterisk-Variante).
- M2: XFF von rechts nach links ohne Proxy-Netze (`tests/test_relay_zentral.py`, zwei Proxys).
- M5: Wache prüft den Schlüssel mit `/v1/ich` (`tests/test_push_zentrale.py`, `tests/test_setupstatus.py`); I13 im Code angepasst, `tests/installation/los.sh` muss dafür neu laufen.
- M3, M4: nur dokumentiert (Zurückgestellt, Relay).

## Offen
- Ausrollen der Zentrale (`push-zentrale/docker-compose.yml` auf dem Cloud-Server, APNs-Schlüssel, Schlüssel je Installation mit `installation neu`, Ratenbegrenzung im Proxy). Das macht Max.
- Echtes iPhone: Push mit `enc` entschlüsseln, „Unbekannt“ bei veraltetem Schlüssel, `telrise-enc=1` im Contact.
- Alert-Pushes (gehalten, Lobby) verschlüsselt: braucht eine Notification Service Extension.
- Erreichbarkeit nur über TCP und IPv4 geprüft (kein UDP 5067, kein IPv6).
- Token-Konflikt bei einer Neuinstallation ohne Abmeldung der alten nur über `sperren` lösbar.
- Im Browser geprüft (16.12., Installation im „leeren Server“ nach I13): Tab Einrichtung (Zeilen Push, Zentrale, Ports), Karte im Tab Softphone (Speichern mit Name aus `/v1/ich`, falscher Schlüssel abgelehnt, Entfernen, gesperrter Schlüssel rot), Schritt Push im Assistenten. Der Schritt bleibt „übersprungen“, wenn der Schlüssel später im Tab Softphone eingetragen wird (Wahl des Nutzers wie in B3).
