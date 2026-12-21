# Einstellungen der Installation in der Oberfläche – Entwurf

Stand 16.12.2026, freigegeben von Max („Ja, umsetzen“). Branch `einstellungen-gui`.

## Ziel

In einer Installation (`installation/`, `ANLAGE=asterisk` mit `AGENT_URL`) ist jede Einstellung in der Weboberfläche
von telrise einstellbar. Niemand muss `/opt/telrise/.env` von Hand bearbeiten. Festlegung von Max (16.12.):
„Die ganzen Umgebungsvariablen müssen in der GUI konfiguriert werden.“

Nicht-Ziele: Geheimnisse und Interna (`AGENT_TOKEN`, `AMI_SECRET`, `TELRISE_SECRET_KEY`, `IMAGE_TAG`/`IMAGE_PREFIX`,
`NETZ`, `WHISPER_URL`, `COMPOSE_PROFILES`) und Testhilfen (`TELRISE_ACME_SERVER`, `LEGO_CA_CERTIFICATES`,
`AGENT_REGISTRY_HTTP`, `AGENT_GESUND_WARTEN`, `TELRISE_QUELLE`, `TELRISE_ZIEL`, `TRAEFIK_IMAGE`) bleiben in der `.env`.
`APNS_TEAM_ID` ist im Tab Softphone schon einstellbar, die Variable bleibt reine Vorgabe. Mit CME (ohne `AGENT_URL`)
ändert sich nichts.

Anti-Ziel: Eine Änderung in der Oberfläche darf die Anlage nicht unerreichbar machen (falsche IP, belegter Port,
eigene Adresse aus dem Verwaltungsnetz).

## Ansätze

1. **`.env` bleibt die Quelle, Änderung über den Agent** (gewählt). Asterisk, Kamailio, rtpengine, Recorder und
   whisper lesen ihre Werte beim Start aus der Umgebung; der Agent schreibt die `.env` schon heute (`PUT /umgebung`)
   und erzeugt die betroffenen Dienste mit `up -d` neu. Sicherung und Zurück nehmen die Werte über die `.env` mit.
2. Werte in die Datenbank von telrise, Dienste lesen sie von dort: verlangt Umbau jedes Images und der Entrypoints,
   Zurück/Sicherung müssten zwei Quellen abgleichen. Verworfen.
3. Nur telrise-eigene Werte in die Datenbank, Rest über den Agent: zwei Wege für dieselbe Art Einstellung, unklar,
   was wo gilt. Verworfen.

## Wohin welche Variable

| Variable | Ort | Dienste neu |
|---|---|---|
| `HOST_IP`, `WEB_PORT`, `TELRISE_PUBLIC_URL`, `SIP_DOMAIN`, `SIP_PUBLIC_IP`, `KAMAILIO_LOG_LEVEL` | neue Karte „Server und Netz“ (Tab Anlage) | je nach Variable (Tabelle `UMGEBUNG_DIENSTE` in `agent.py`) |
| `SIP_GW_NAME`, `SIP_PUBLIC_DOMAIN` | „Server und Netz“, nur Anzeige (setzt der Zertifikats-Haken) | – |
| `SMTP_HOST/PORT/USER/PASSWORD/FROM` | neue Karte „E-Mail-Versand“ (Tab Anlage), Testmail | web, asterisk, recorder |
| `VERWALTUNG_NETZE` | Karte „Anmeldung und Zugriff“ | web (Traefik-Datei schreibt telrise) |
| `PUSH_ZENTRALE_URL` | Karte „Zentraler Push-Dienst“ (Tab Softphone) | web, relay |
| `VM_WHISPER_MODEL` | Tab Module, Modul Abschrift | whisper |

## Ablauf einer Änderung

- telrise: `GET /api/umgebung` (Werte, `SMTP_PASSWORD` nur als „gesetzt“), `PUT /api/umgebung`
  `{"werte": {...}, "bestaetigt": bool}`. Prüft die Werte mit derselben Funktion wie der Agent
  (`agent.umgebung_pruefen`). Gefährliche Änderungen ohne `bestaetigt` → 409 mit den Warnungen, die Karte fragt nach:
  - `HOST_IP`, `WEB_PORT`: Adresse der Oberfläche ändert sich (neuer Link); `HOST_IP` betrifft Tischtelefone.
  - `SIP_DOMAIN`: Realm der Kennwörter; telrise rechnet die HA1 aus den Klartext-Kennwörtern neu, Apps holen die
    Domain neu, Tischtelefone mit fest eingetragener Domain brauchen ggf. Anpassung.
  - `VERWALTUNG_NETZE`: wenn die eigene Adresse danach nicht mehr Verwaltung wäre (Zugang über `HOST_IP` bleibt).
  - Kamailio, Asterisk oder rtpengine starten neu: laufende Gespräche brechen ab.
- Leeres `SMTP_PASSWORD` im Formular = unverändert; Löschen nur ausdrücklich (`SMTP_PASSWORD_LOESCHEN`).
  Das Kennwort geht nie an die Oberfläche zurück.
- Agent: `GET /umgebung`; `PUT /umgebung` legt einen Auftrag `umgebung` an (202 mit Kennung, wie Update), damit die
  Oberfläche den Neustart von telrise übersteht. Auftrag: alte `.env` merken, Werte setzen, `up -d` (ohne Agent),
  `/healthz` von telrise, danach Kerndienste laufen (nicht `restarting`/`exited`). Scheitert ein Schritt: alte `.env`
  zurück, `up -d`, Auftrag `fehler` mit „zurückgenommen“. Damit fängt der Agent falsche `HOST_IP` (Port nicht
  bindbar, Kamailio startet nicht) und belegte `WEB_PORT` ab.
- Werte bleiben unverändert → kein Auftrag (Antwort „nichts geändert“).
- Testmail: `POST /api/umgebung/testmail {"an": ...}` mit den laufenden Werten (nach dem Speichern).

## Prüfung der Werte (`agent.umgebung_pruefen`)

`HOST_IP`: IPv4, nicht 0.0.0.0/Loopback/Multicast. `SIP_PUBLIC_IP`: leer oder IPv4. `WEB_PORT`: 1024–65535, nicht
in den festen Ports der Anlage (80, 443, 5060–5080, 9091, 9095, 40000–40399). `SMTP_PORT`: 1–65535.
`TELRISE_PUBLIC_URL`, `PUSH_ZENTRALE_URL`: leer oder `http(s)://host[:port][/pfad]`. `SIP_DOMAIN`: Hostname oder IPv4,
Pflicht. `SIP_GW_NAME`/`SIP_PUBLIC_DOMAIN`, `SMTP_HOST`: leer oder Hostname. `SMTP_FROM`: leer oder Adresse mit @.
`KAMAILIO_LOG_LEVEL`: -5 bis 3. `VM_WHISPER_MODEL`: tiny, base, small, medium, large-v3. `VERWALTUNG_NETZE`: wie
bisher (`traefik_dyn._pruefen`). Alle: kein Zeilenumbruch, kein Hochkomma (`.env`-Format).

## Dem Builder überlassen

Gestaltung der Karten im Stil der vorhandenen, Texte der Warnungen, Aufteilung der JS-Dateien (ein gemeinsamer
Formular-Baustein `static/umgebung.js`, den die Karten nutzen).

## Tests

`tests/test_agent.py` (Prüfung, Auftrag, Rücknahme bei `up`-Fehler und bei ungesundem telrise, GET ohne Kennwort),
`tests/test_umgebung.py` (telrise-Seite: Bestätigungen, Kennwort, Weitergabe), `tests/installation/los.sh` neuer
Ablauf I14 (Mail und `TELRISE_PUBLIC_URL` setzen, belegter `WEB_PORT` wird zurückgenommen), Karten im Browser gegen die
Installation im „leeren Server“.
