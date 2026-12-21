# Bericht: Installation B3 (Assistent, Module, Statusseite, Testanruf)

Stand 16.12.2026. Zum Plan `docs/superpowers/plans/2026-12-16-installation-b3.md`, Entwurf `docs/superpowers/specs/2026-12-16-installation-design.md` §6. In `main` (vom Branch `installation-b3`), noch nicht ausgerollt.

## Ergebnis
Nach dem eigenen Passwort führt die Seite `/einrichtung` durch sechs Schritte bis zum ersten Anruf: Name und Zertifikat, Anbindung, Nummern und Benutzer, Module, Push, Testanruf. Der Testanruf ist `*43` (Echotest), telrise erkennt ihn über AMI. Dazu gibt es einen Tab „Module“ (ein/aus mit Bedarf) und einen Tab „Einrichtung“ (Statusseite ohne CME). Mit `ANLAGE=cme` ändert sich nichts: `setupstatus.evaluate`/`register`, die Fixtures unter `tests/daten/` (CME), das `kamailio.cfg`-Template, die Compose-Dateien und `.github/workflows` sind unberührt. `static/setup.js` ist geändert (Knopf „Öffnen“ für Zeilen mit `link`, Tabs Anlage und Module, eigener Hinweistext ohne CME); mit CME liefert `setupstatus.evaluate` kein `link` und `META.anlage` ist nicht `asterisk`, die Seite verhält sich dort also wie vorher. `/einrichtung`, `/api/module` und `/api/einrichtung*` gibt es mit CME nicht.

## Was gebaut ist
- **Echotest (`waehlplan.py`, `asterisk/etc-anlage/extensions.conf`, `modules.conf`):** `*43` steht nur in `[von-geraet]`, führt in den festen Kontext `[echotest]`. Nur Geräte mit Anschluss; sonst `Hangup(21)` ohne Ereignis (Anrufer von draußen, den ein Gerät per REFER weitergibt). `TIMEOUT(absolute)` 120 s, `UserEvent(Echotest,Nummer,Geraet)` nach `Answer()`, dann `Echo()`. Neues Modul `app_echo.so`.
- **Module (`modul.py`, `static/module.js`, Tab „Module“):** Ohne Container `voicemail`, `ansagemenue`, `konferenzen`, `telefonbuch` im DB-Dokument `module` (`{"aus": [...]}`, Standard an). „Aus“ filtert die Daten vor dem Wählplan (`anlage_asterisk.schreiben`), die Daten bleiben; Karten und Tabs verschwinden. Aus und wieder an ergibt den Wählplan byteweise wie vorher. Wird etwas benutzt (Rufnummer → Menü, Menü-Taste → Raum oder Postfach), lehnt `pruefen` mit 400 „Wird noch benutzt: …“ ab. Mit Container (`sprache`, `aufzeichnung`, `abschrift`) schaltet der Agent; `container_an` gleicht telrise beim Start, bei `GET /api/module` und nach `PUT /api/dienste/module` ab. Bedarf (RAM, Platz) steht mit Warnung in der Karte. Abschrift setzt `WHISPER_URL` im Agent. Agent 409/503 wird durchgereicht, Zeitablauf ergibt 504 (der Stand kommt beim nächsten Laden); Stand und Wählplan bleiben dabei unverändert.
- **Statusseite (`setupstatus.evaluate_anlage`, `register_anlage`, Tab „Einrichtung“):** Zeilen `einrichtung`, `cert`, `dns`, `ports`, `leitung`, `notruf`, `push`, `smtp`, `agent`, `platz`. Die Notrufprüfung kommt strukturiert aus `anlage_asterisk.notruf_pruefung` (unbekannter Zustand ist nie grün). DNS 10 min zwischengespeichert (`?dns=1` frisch).
- **Assistent (`einrichtung.py`, `static/einrichtung.html/.js`):** Stand im DB-Dokument `einrichtung` (`offen`/`erledigt`/`uebersprungen` je Schritt, `abgeschlossen`, `anbindung`), unter einer Sperre. `Echotest` hört am gemeinsamen AMI-Strom (`Mithoerer`). Ein Echo zählt nur, wenn gewartet wird, es nach dem Start kam und vom Gerät des Testanrufs stammt; ein zweiter Start setzt es zurück; nach einem Neustart von telrise gilt der Stand aus der DB. Der Testanruf legt Gerät und Zugang an (Gerät ohne Anschluss: 400). `/` leitet nur mit `AGENT_URL` und nach eigenem Passwort auf `/einrichtung` um, bis der Assistent beendet ist. Zurück, Überspringen und Weiter sind je Schritt da; „Weiter“ im Schritt Module ist immer frei. Die Seite verfolgt die Ausstellung des Zertifikats und übersteht den Neustart von telrise danach.
- **Ende-zu-Ende (`tests/installation/ablaeufe.py`, `los.sh`):** I12 fährt den Assistenten im „leeren Server“ bis zum Echo eines echten Test-Telefons.
- **Kleinigkeiten (Task 8):** Hinweis auf bis zu 20 s bis zur ersten Anmeldung eines neuen Geräts; `stand()` hält höchstens einen Neuversuch; „Ausstellen“ ist beim Senden gesperrt und wird bei Fehlern wieder frei.

## Geprüft
| Prüfung | Ergebnis |
|---|---|
| `tests/run.sh` | 43 von 43 Dateien ok, 228 s |
| `tests/installation/los.sh` | I1–I12 grün, 516 s (I12 selbst 19 s) |
| `tests/anlage/los.sh` | 96 von 96 Abläufen ok, 1737 s |
| `node --check` | `static/einrichtung.js`, `module.js`, `setup.js`, `anlage.js` ok |
| Browser (Installation im „leeren Server“) | Umleitung auf `/einrichtung`, alle sechs Schritte, Modul-Karte im Assistenten, Tab Module (Telefonbuch und Voicemail aus), Tab Einrichtung mit zehn Zeilen |

| Ablauf | Beleg |
|---|---|
| E1 | `*43` von LABa: Gespräch kommt zustande, das Gerät hört nur sich selbst |
| E2 | Anrufer von draußen, vom Gerät per REFER auf `*43` gegeben: Gespräch endet, kein Echo, nichts nach draußen |
| E3 | Voicemail aus: niemand nimmt ab, Ende nach der Klingeldauer des Anschlusses (60 s), kein Postfach; wieder an: Postfach meldet sich nach 5 s |
| I12 | `GET /` 302 auf `/einrichtung`, `/api/setup` mit den zehn Zeilen, Schritte bis Testanruf, Echo von `*43`, danach `abgeschlossen` und `GET /` 200 |

Neue Python-Tests: `test_module`, `test_einrichtung`, Erweiterungen in `test_setupstatus`, `test_anlage_asterisk`, `test_waehlplan`, `test_agent`, `test_dienste`. Die Fix-Runden der Tasks 2, 4 und 6 (veralteter Container-Stand, Notruf bei unbekanntem Zustand, Abbruch beim Neustart nach der Ausstellung) hatten jeweils ein erneutes Review.

## Letzte Fix-Runde (Gesamt-Review)
- Links aus dem Assistenten in die Tabs (`„Später finden Sie das hier“`, „Tab Softphone öffnen“) führen auf `/?anlage=1#<tab>`; `/?anlage=1` leitet nie in den Assistenten um.
- Update von B2: Fehlt beim Start das Dokument `einrichtung` und gibt es Anschlüsse, gilt der Assistent als abgeschlossen (Schritte bleiben offen). Ohne Anschlüsse wird das Dokument offen angelegt; danach zählt nur noch das Dokument.
- Agent beim Start nicht erreichbar: Abgleich der Container-Module alle 60 s bis zum ersten Erfolg.
- Container-Module: lokale Sperre um `GET /status` und `PUT /module`, ein zweites Schalten gleichzeitig ergibt 409.
- `static/anlage.html` lädt `setup.js` erst beim Öffnen des Tabs Einrichtung (mit CME unverändert sofort).
- `[echotest]` legt bei Kanälen `PJSIP/leitung-…` sofort auf (wie `[pruefen]`).
- Push-Zeile der Statusseite prüft wie der Assistent Schlüssel und Key-ID (`einrichtung.apns_da`).
- Testanruf mit vorhandenem Telefon: kein Fehler, Knopf „Neues Kennwort erzeugen“.

## Entscheidungen
- Ohne Container sind Module standardmäßig an (bisheriges Verhalten), mit Container wie in B1 aus. Mit Agent und ohne bekannten Stand gelten Container-Module als aus; ohne Agent (Testanlage) als an und nicht schaltbar.
- `*43` nur in `[von-geraet]`. `tests/daten/waehlplan-vorher.conf` (Fixture des Asterisk-Betriebs, nicht der CME) enthält die neue Zeile.
- Mit CME kommt bei fehlender Route eine 500 mit „404 Not Found“ statt 404, weil `on_error` jede Ausnahme abfängt. Bewusst nicht geändert (CME Zeichen für Zeichen gleich); der Test prüft, dass die Routen nicht registriert sind.
- `frei` und `speicher_frei` in MB.
- Push-Schritt und Ports-Zeile sind Platzhalter bis B4.
- I12 wiederholt die Anmeldung des Test-Telefons bis zu 45 s: Kamailio liest neue Kennwörter nur alle 20 s ein, davor gibt es 401. Die Echo-Prüfungen blieben unverändert.

## Zurückgestellt
- Voicemail aus wirkt nur im Wählplan: `postfach.py` (Apps, Benutzerseite) und `lampe.py` (Nachrichtenanzeige) sehen die Postfächer weiter.
- `PUT /api/module/<container>` hält einen waitress-Thread bis zu 600 s (Agent mit Pull); ein zweites Schalten wartet nicht, sondern bekommt 409.
- Zeitablauf-Zweig (504) umfasst auch das Vorab-`GET /status`; 504 wird in der Oberfläche per Muster erkannt.
- Ausgeschaltete Tabs flackern beim Laden kurz auf; Lösch-Hinweis für Nachrichten bei Voicemail aus fehlt.
- `/api/einrichtung/dns` löst den Namen doppelt auf (bis 2 × 4 s).
- `register_anlage` mit leerem `VM_HOST_IP` (kein DNS-Test) und ein unlesbares Leitungskennwort sind schwach getestet; `ablaeufe.py` I12 gibt bei fehlendem Schlüssel einen `KeyError` statt einer Meldung.
- E3 dauert etwa 70 s (Klingeldauer).

## Offen
- Echter leerer Server: Docker-Installation, ghcr, Assistent mit echtem Zertifikat und echtem Telefon.
- Echo über eine echte App (iOS, Mac) statt des Test-Telefons.
- B4 (zentraler Push) und der Push-Schritt dazu.
- Ausrollen: erst Image-Build abwarten.
