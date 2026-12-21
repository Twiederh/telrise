# Einstellungen der Installation in der Oberfläche – Umsetzungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Alle Einstellungen der `.env` einer Installation (außer Geheimnissen, Interna, Testhilfen) in der Oberfläche von telrise einstellbar machen.

**Architecture:** `.env` bleibt die Quelle. Der Agent prüft und setzt Werte als Auftrag `umgebung` mit Gesundheitsprüfung und Rücknahme. telrise reicht über `/api/umgebung` weiter, verlangt Bestätigung für gefährliche Änderungen; ein gemeinsamer Formular-Baustein `static/umgebung.js` steckt in den Karten.

**Tech Stack:** Python 3 (Flask, wsgiref), Vanilla-JS, Docker Compose, Shell-Ende-zu-Ende-Test.

**Spec:** `docs/superpowers/specs/2026-12-16-einstellungen-gui-design.md`

## Global Constraints

- Deutsch in Code, UI, Commits; Trailer `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Keine E-Mail-Adressen oder Passwörter in Code/Commits (Tests: `@beispiel.test`).
- `ANLAGE=cme` unverändert; Routen nur mit `AGENT_URL`.
- `SMTP_PASSWORD` verlässt Agent und telrise nie in einer Antwort.
- `.github/workflows` nicht anfassen.

## Review Focus

- Agent-Neustart mitten im Auftrag `umgebung`: Auftrag wird wie andere „fehler“ (vorhandene Logik), `.env` steht dann evtl. auf neuen Werten – im Bericht nennen.
- Gleichzeitig Zertifikats-Haken (`gateway_namen_setzen`) und Karte: beide als Aufträge nacheinander; Test: zwei PUT → zwei Aufträge, keine Verschränkung.
- Leeres Kennwortfeld darf ein gesetztes Kennwort nicht löschen (Test in Task 2).
- Unveränderte Werte → kein Neustart (Test in Task 1).
- `VERWALTUNG_NETZE` leer = private Netze: eigene private Adresse bleibt Verwaltung, keine Warnung (Test in Task 2).

---

### Task 1: Agent – Prüfung, GET, Auftrag mit Rücknahme

**Files:** Modify `agent.py`; Test `tests/test_agent.py`

**Interfaces – Produces:**
- `UMGEBUNG_ERLAUBT` (Tupel) + neu `HOST_IP, WEB_PORT, SIP_PUBLIC_IP, PUSH_ZENTRALE_URL, KAMAILIO_LOG_LEVEL, VM_WHISPER_MODEL`.
- `UMGEBUNG_DIENSTE: dict[str, tuple[str, ...]]` laut Spec-Tabelle (aus Compose abgeleitet).
- `UMGEBUNG_STANDARD: dict[str, str]` Vorgaben der Compose-Datei (`WEB_PORT` 8080, `SMTP_PORT` 587, `SIP_DOMAIN` anlage.local, `KAMAILIO_LOG_LEVEL` 2, `VM_WHISPER_MODEL` small, `PUSH_ZENTRALE_URL` https://push.example.com).
- `umgebung_pruefen(k: str, v) -> str` (normalisiert, `ValueError` mit deutschem Text), Regeln laut Spec.
- `GET /umgebung` → `{"werte": {k: v ohne SMTP_PASSWORD}, "gesetzt": {"SMTP_PASSWORD": bool}}` (fehlend → Standard).
- `PUT /umgebung` → 400 bei Prüffehler; 200 `{"ok": true, "geaendert": []}` wenn nichts anders; sonst 202 `{"auftrag": id}`.
- Auftrag `umgebung` (`_auftrag_umgebung`): Felder `werte` werden NICHT im Auftrag gespeichert (Kennwort), nur `schluessel`. Werte reicht der Agent im Speicher (`self._umgebung_werte[aid]`).

- [ ] Tests: ungültige Werte (HOST_IP `0.0.0.0`, `WEB_PORT` 80/abc/70000, URL `ftp://x`, `KAMAILIO_LOG_LEVEL` 9, Modell `huge`, SMTP_FROM ohne @) → 400; gültig → 202, Auftrag fertig, `.env` gesetzt, letzter docker-Aufruf `up -d` mit Dienstliste; `up` rc≠0 → `.env` byte-gleich wie vorher, Auftrag `fehler` mit „zurückgenommen“, zweites `up -d`; ungesund → ebenso; Kerndienst `restarting` nach Start → ebenso; GET enthält kein Kennwort; gleiche Werte → 200 ohne docker-Aufruf; `auftraege.json` enthält das Kennwort nicht.
- [ ] Rot sehen: `tests/run.sh test_agent`.
- [ ] Umsetzen; Kerndienst-Prüfung über `_dienste_status`, Wartezeit `UMGEBUNG_LAUFEN` (10 s, in Tests über `schlafen` übersprungen).
- [ ] Grün: `tests/run.sh test_agent`; bestehende Umgebungs-Tests auf 202 + Auftrag anpassen.
- [ ] Commit.

### Task 2: telrise – `umgebung.py` mit Bestätigung, Testmail

**Files:** Create `umgebung.py`; Modify `anlage_asterisk.py` (Registrierung neben `dienste.aus_umgebung`, `gateway_namen_setzen` unverändert lauffähig mit 202); Test `tests/test_umgebung.py`

**Interfaces – Consumes:** `dienste.Client`, `agent.umgebung_pruefen`, `agent.UMGEBUNG_DIENSTE`, `traefik_dyn._pruefen`, `zugriff`-Logik für öffentliche Adressen.
**Produces:** `umgebung.register(app, client)`; `GET /api/umgebung` → Agent-Antwort + `dienste` (UMGEBUNG_DIENSTE) + `eigene_adresse`; `PUT /api/umgebung {"werte", "bestaetigt"}` → 400/409 `{"ok": false, "bestaetigen": [Texte]}`/202 `{"ok": true, "auftrag", "neue_adresse"?}`; `POST /api/umgebung/testmail {"an"}`.

- [ ] Tests (Agent-Attrappe per HTTP wie `test_dienste`): `SMTP_PASSWORD` "" wird nicht weitergereicht; `SMTP_PASSWORD_LOESCHEN` → "" weitergereicht; `SIP_DOMAIN`/`HOST_IP`/`WEB_PORT` ohne `bestaetigt` → 409 mit Text, mit → weitergereicht; Änderung, die kamailio/asterisk/rtpengine trifft → 409 „Gespräche“; `VERWALTUNG_NETZE` „10.9.0.0/16“ bei Absender 192.168.10.20 → 409, bei leerem Wert → keine Warnung; unbekannter Schlüssel → 400; Antwort von GET ohne Kennwort.
- [ ] Rot, umsetzen, grün (`tests/run.sh test_umgebung`), Commit.

### Task 3: Oberfläche

**Files:** Create `static/umgebung.js`; Modify `static/anlage.html` (Karten `server-card`, `mail-card` vor `zugriff-card`, Skript), `static/zugriff.js`, `static/module.js`, Push-Karte (Datei der Karte „Zentraler Push-Dienst“).

**Interfaces – Produces:** `window.UMGEBUNG = {laden(), formular(el, schluessel[], {titel, nurAnzeige[]})}`; Formular speichert über PUT, zeigt Bestätigungsdialog (`confirm` mit allen Texten), verfolgt den Auftrag über `/api/dienste/auftrag/<id>` (wartet Neustart von telrise ab), zeigt bei `neue_adresse` einen Link.

- [ ] Umsetzen; Karten bleiben `hidden`, wenn `GET /api/umgebung` nicht 200 liefert.
- [ ] `node --check` für die geänderten JS-Dateien; Commit.

### Task 4: Ende-zu-Ende I14, Browser, Bericht, CLAUDE.md

**Files:** Modify `tests/installation/los.sh`; Create `docs/superpowers/specs/2026-12-16-einstellungen-gui-bericht.md`; Modify `CLAUDE.md`.

- [ ] I14: über telrise `PUT /api/umgebung` SMTP_HOST + TELRISE_PUBLIC_URL setzen → Auftrag fertig, `.env` enthält Werte, `docker exec telrise-web env` zeigt sie; `WEB_PORT` auf einen im leeren Server belegten Port → Auftrag `fehler`, `.env` unverändert, telrise erreichbar.
- [ ] `tests/run.sh` komplett, `tests/installation/los.sh` (Hintergrund) grün.
- [ ] Karten im Browser gegen `BLEIBT=1`-Installation ansehen.
- [ ] Bericht, CLAUDE.md-Abschnitt, Commit; Merge/Push nach Rücksprache.
