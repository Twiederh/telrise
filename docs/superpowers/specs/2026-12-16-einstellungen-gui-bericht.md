# Bericht: Einstellungen der Installation in der Oberfläche

Stand 16.12.2026. Zum Entwurf `docs/superpowers/specs/2026-12-16-einstellungen-gui-design.md` und zum Plan `docs/superpowers/plans/2026-12-16-einstellungen-gui.md`. Branch `einstellungen-gui`.

## Ergebnis
Alle Einstellungen der Installation, die ein Betreiber ändern muss, lassen sich in telrise setzen. `/opt/telrise/.env` muss niemand mehr von Hand bearbeiten (Regel von Max, 16.12.). `.env` bleibt die einzige Quelle. Jede Änderung läuft als Auftrag des Dienste-Agenten: Er schreibt `.env`, erzeugt die betroffenen Dienste neu, prüft sie und nimmt die Änderung zurück, wenn etwas scheitert. Sicherung und Zurück übernehmen die Werte mit `.env` wie bisher.

Alles gibt es nur mit `ANLAGE=asterisk` und `AGENT_URL`. Mit CME und in der Testanlage ohne Agent liefert `/api/umgebung` 404 und die Karten bleiben verborgen. `.github/workflows` ist nicht angefasst.

## Wo was steht
| Einstellung | Ort |
|---|---|
| `HOST_IP`, `WEB_PORT`, `TELRISE_PUBLIC_URL`, `SIP_DOMAIN`, `SIP_PUBLIC_IP`, `KAMAILIO_LOG_LEVEL` | Karte „Server und Netz“ (Tab Anlage) |
| `SIP_GW_NAME`, `SIP_PUBLIC_DOMAIN` | dort nur Anzeige; der Haken nach der Zertifikatausstellung setzt sie |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM` | Karte „E-Mail-Versand“ mit Testmail |
| `VERWALTUNG_NETZE` | Karte „Anmeldung und Zugriff“ |
| `PUSH_ZENTRALE_URL` | Karte „Zentraler Push-Dienst“ (Tab Softphone) |
| `VM_WHISPER_MODEL` | Tab Module, Zeile Abschrift (nur mit Agent) |
| `APNS_TEAM_ID` | wie bisher (Push-Karte) |
| `WHISPER_URL` | setzt das Modul Abschrift, nicht änderbar |

Nur in `.env` bleiben Geheimnisse und Interna (`AGENT_TOKEN`, `TELRISE_SECRET_KEY`, `VM_AMI_SECRET`, `NETZ`, `IMAGE_TAG`, `COMPOSE_PROFILES`) und Testhilfen (`TELRISE_ACME_SERVER`, `LEGO_CA_CERTIFICATES`, …).

## Was gebaut ist
- **Agent (`agent.py`):**
  - `UMGEBUNG_ERLAUBT` um `HOST_IP`, `WEB_PORT`, `SIP_PUBLIC_IP`, `PUSH_ZENTRALE_URL`, `KAMAILIO_LOG_LEVEL` und `VM_WHISPER_MODEL` erweitert. `PUSH_ZENTRALE_URL` war in B4 bewusst ausgeschlossen („nur von Hand“, ohne Sicherheitsgrund); das gilt nach der neuen Regel nicht mehr, `tests/test_install_compose.py` ist angepasst.
  - `umgebung_pruefen(k, v)` prüft und normalisiert jeden Wert. Der Agent und telrise nutzen dieselbe Funktion.
    - IPv4 nicht unspezifiziert, Loopback, Multicast, reserviert oder link-local.
    - `WEB_PORT` 1024–65535 und keiner der festen Ports (80, 443, 5060–5080, 9091, 9095, 40000–40399).
    - URLs nur http/https, ohne Schrägstrich am Ende.
    - `SIP_DOMAIN` Pflicht, IPv4 oder Hostname, klein geschrieben.
    - `SMTP_FROM` mit `@`; Protokollstufe −5 bis 3.
    - Netze wie `traefik_dyn`, mit Komma verbunden.
    - Whisper-Modell nur aus `WHISPER_MODELLE` (`tiny`, `base`, `small`, `medium`, `large-v3`).
  - `UMGEBUNG_DIENSTE` sagt, welche Dienste ein Schlüssel betrifft, und `UMGEBUNG_STANDARD` enthält die Standardwerte der Compose-Datei. Wer einen Standardwert „setzt“, ändert nichts: Es gibt keinen Auftrag und keinen Neustart.
  - `GET /umgebung` liefert die wirksamen Werte ohne Kennwort und ohne `WHISPER_URL`; für das Kennwort kommt nur `gesetzt`.
  - `PUT /umgebung`:
    - 400 bei ungültigem Wert.
    - 200 `geaendert: []`, wenn sich nichts ändert.
    - Sonst 202 mit einem Auftrag `umgebung`. Im Auftrag stehen nur die Schlüssel, die Werte hält der Agent im Speicher. Das Kennwort landet deshalb nie in `auftraege.json`.
  - Der Auftrag merkt sich `.env` byteweise, schreibt die neuen Werte und führt `up -d` mit den betroffenen Diensten aus (nie `agent`). Danach prüft er:
    - `/healthz`.
    - Die betroffenen Dienste laufen zweimal im Abstand von 5 s, ohne dass die Zahl der Neustarts wächst. Das ist nötig, weil Kamailio, rtpengine und relay im Host-Netz erst beim Binden an einer falschen Adresse scheitern.

    Scheitert etwas, schreibt er die alte `.env` zurück, führt `up -d` erneut aus und meldet „… Änderung zurückgenommen.“
- **telrise (`umgebung.py`):**
  - `GET /api/umgebung` liefert die Werte und dazu `aenderbar`, `nur_anzeige`, `modelle` und `absender` (die eigene Adresse).
  - `PUT /api/umgebung {"werte", "bestaetigt"}`:
    - Ein leeres Kennwortfeld bedeutet unverändert. Gelöscht wird das Kennwort nur mit `SMTP_PASSWORD_LOESCHEN`.
    - Unbekannte oder nur angezeigte Schlüssel ergeben 400.
    - Ohne `bestaetigt` kommt bei einer gefährlichen Änderung 409 mit `bestaetigen` (Liste der Rückfrage-Texte), danach 202 mit Auftrag und gegebenenfalls `neue_adresse`.
  - `POST /api/umgebung/testmail` sendet mit den gespeicherten Werten. Bei Port 465 läuft der Versand über TLS, sonst über STARTTLS.
- **Rückfragen:** Vor dem Speichern muss bestätigt werden:
  - **`HOST_IP`:** Tischtelefone und Leitungen müssen danach die neue Adresse benutzen.
  - **`HOST_IP` oder `WEB_PORT`:** neue Adresse der Oberfläche, die Antwort enthält den Link.
  - **`SIP_DOMAIN`:** neuer Realm. telrise rechnet die HA1 aus den gespeicherten Kennwörtern neu, nur fest eingetragene Tischtelefone müssen angepasst werden.
  - **`VERWALTUNG_NETZE`:** wenn die eigene Adresse danach nicht mehr dazugehört. Leer heißt private Netze, und `HOST_IP` zählt immer dazu.
  - **`PUSH_ZENTRALE_URL`:** nur bei eingetragenem Schlüssel, weil der Schlüssel an die neue Adresse geht.
  - **Neustart von Kamailio, Asterisk oder rtpengine:** Laufende Gespräche brechen ab. Das betrifft auch jede Änderung am Mailversand, denn Asterisk verschickt die Sprachnachrichten.
- **Oberfläche:**
  - `static/umgebung.js` zeichnet die Karten „Server und Netz“ und „E-Mail-Versand“. Andere Karten bauen einzelne Felder über `<div data-umgebung="…">` und `UMGEBUNG.einbauen(karte)` ein.
  - Die Rückfrage läuft über `confirm`. Den Auftrag verfolgt die Oberfläche wie bei Updates über `/api/dienste/auftrag/<id>`.
  - Bei neuer Adresse erscheint der Link. Antwortet die alte Adresse nicht mehr, zeigt die Karte nach etwa 30 s nur noch den Link.
  - Der Hinweis „VM_SMTP_USER fehlt“ in der Aufzeichnung heißt jetzt „E-Mail-Versand nicht eingerichtet“.

## Tests
- **`tests/test_agent.py`:**
  - Prüfung aller Schlüssel, Abgleich mit `installation/docker-compose.yml` (jeder erlaubte Schlüssel kommt dort vor, Standardwerte gleich).
  - GET ohne Kennwort; unverändert ergibt keine Docker-Aufrufe.
  - Das Kennwort steht nicht in `auftraege.json`.
  - Zurücknehmen nach gescheitertem `up`, nach ungesundem web und nach Kamailio im Neustart-Kreislauf, jeweils mit `.env` byteweise wie vorher.
  - Ein anderer Dienst, der ohnehin steht, verhindert die Änderung nicht.
  - Zwei PUTs laufen nacheinander.
- **`tests/test_umgebung.py` (neu, echter Agent mit docker-Attrappe hinter telrise):**
  - Karten und Skript in der Seite.
  - Prüffehler 400, leeres Kennwortfeld, Kennwort löschen.
  - Rückfragen für Mail (Gespräche), `WEB_PORT` (neue Adresse), `HOST_IP`, `SIP_DOMAIN`, Verwaltungsnetz ohne eigene Adresse, Push-URL mit Schlüssel.
  - Normalisierung, Testmail (Adresse, Erfolg, Fehler des Servers).
- **I14 in `tests/installation/los.sh` (`ablaeufe.py i14`):**
  - Mail und `TELRISE_PUBLIC_URL` über `/api/umgebung` setzen: Rückfrage, Auftrag, Werte in `.env`, in telrise und Asterisk. Das Kennwort steht weder in Antworten noch in `auftraege.json`, und ein leeres Feld ändert nichts.
  - `WEB_PORT` auf einen belegten Port: Der Auftrag scheitert, `.env` ist byteweise wie vorher, telrise ist unter dem alten Port gesund.
- Ergebnisse: siehe Abschnitt „Stand der Prüfung“ unten.

## Grenzen
- Wird der Agent mitten in einem Auftrag `umgebung` neu gestartet, bleibt `.env` auf den neuen Werten; es gibt kein automatisches Zurück wie bei Update (die Werte waren nur im Speicher). Der Auftrag endet mit „Werte verloren (Agent neu gestartet), bitte erneut speichern.“, falls er noch nicht geschrieben hatte.
- Eine falsche, aber gültige `HOST_IP` (andere Adresse im LAN, an die der Server nicht gebunden ist) erkennt der Agent nur, weil Dienste nicht starten. Ist die Adresse auf dem Server zufällig vorhanden, gilt sie als richtig.
- Die Testmail prüft nur Server und Anmeldung, nicht die Zustellung.
- Der Port der Oberfläche ändert nur den Weg im LAN (`http://HOST_IP:WEB_PORT`); Traefik (80/443) bleibt.
- `SIP_DOMAIN` mit Tischtelefonen, die die Domain fest eingetragen haben, ist nicht mit echten Geräten geprüft.
- `WHISPER_MODELLE` ist eine feste Liste; andere Modelle von faster-whisper sind nicht wählbar.

## Stand der Prüfung
- `tests/run.sh`: alle 49 Dateien ok (vor dem Cookie-Fix; danach `test_auth_einmal`, `test_auth_totp`, `test_traefik_dyn`, `test_umgebung` erneut ok).
- `tests/installation/los.sh`: I1–I14 grün (643 s). Der erste Lauf scheiterte an I9 (der Test erwartete 200 statt Auftrag), der zweite an I14 und fand dabei einen echten Fehler (unten).
- Im Browser gegen den „leeren Server“ geprüft, über eine Weiterleitung aus dem Verwaltungsnetz:
  - Karten „Server und Netz“ (Speichern von `TELRISE_PUBLIC_URL`, Auftrag mit Schritten, „Gespeichert.“) und „E-Mail-Versand“ (Rückfrage „asterisk … Gespräche brechen ab“, Auftrag, Testmail mit verständlichem Fehler bei unbekanntem Server).
  - Feld Verwaltungsnetze in „Anmeldung und Zugriff“, Modell der Abschrift im Tab Module, Adresse in der Push-Karte.
- **Gefundener Fehler (behoben):** Mit einer https-`TELRISE_PUBLIC_URL` setzte telrise das Sitzungs-Cookie immer `Secure`; der Browser verwarf es über `http://HOST_IP:WEB_PORT`, die Anmeldung im LAN ging nicht mehr (Anmeldung 200, danach 401). Bisher fiel das nicht auf, weil `TELRISE_PUBLIC_URL` in der Installation nur von Hand gesetzt wurde. In der Installation (Einmal-/Eigen-Modus) richtet sich `Secure` jetzt nur nach der Anfrage (`_sitzung_https`); mit CME unverändert (`tests/test_auth_einmal.py`).
- Nach der Sichtprüfung geändert: Während eines Auftrags zeigen die Felder die gespeicherten Werte (vorher sprangen sie auf die alten zurück; im Browser mit eingespielter `umgebung.js` gesehen) und Abstand vor dem Adressfeld der Push-Karte (nicht im Browser gesehen).
- **Echter Server (17.12., telefon2, Proxmox-LXC, Debian 13, 2 Kerne, 4 GB, nesting/keyctl):** `install.sh` mit Stand
  `5f0be16` lief durch (mit 1 GB brach es wie vorgesehen ab: „Zu wenig Arbeitsspeicher“). Zertifikat über All-Inkl (KAS)
  aus dem Assistenten: Traefik (443) und Kamailio (TLS 5061) liefern es aus, der Auftrag für `SIP_GW_NAME` lief durch.
  Protokollstufe Kamailio über die Oberfläche: nur Kamailio neu erzeugt. `WEB_PORT` auf einen belegten Port: Auftrag
  scheitert mit „address already in use. Änderung zurückgenommen.“, `.env` gleiche Prüfsumme, Oberfläche weiter auf 8080,
  Asterisk und Traefik unberührt. fail2ban in Kamailio im LXC nicht geprüft (ohne Anfragen von außen).
- **Dabei gefunden (behoben):**
  - Der Assistent bot mit Traefik bei eigenem Namen nur die Prüfung über Port 80 an. Jetzt Wahl „Über Port 80“ /
    „Über den DNS-Anbieter“ (All-Inkl zuerst), frische Anlage: Port 80 vorgewählt (`static/einrichtung.js`).
  - Der erste Auftrag nach `install.sh` erzeugte die ganze Anlage neu, Asterisk eingeschlossen (laufende Gespräche
    wären ohne Rückfrage abgebrochen): Compose des Hosts (v5.8.1) und des Agenten berechnen den Konfig-Hash verschieden.
    Der Auftrag `umgebung` startet jetzt nur die betroffenen Dienste mit `--no-deps`, auch beim Zurücknehmen. Updates
    und Module erzeugen nach einer Installation weiterhin einmal alles neu (bei Updates ohnehin so).
- Nicht geprüft: Anlage aus dem Internet (Portweiterleitung), echter Mailversand, Änderung von `HOST_IP` und `SIP_DOMAIN` Ende zu Ende (nur Unit-Tests), Rückfrage-Dialoge mit echtem `confirm` (im Test abgefangen).
