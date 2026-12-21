# Rufnummer am Anschluss – Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Der Anschluss trägt seine E.164 als Rufnummer, die Anschlussnummer ist die interne Schattennummer; die getrennte Kurznummer entfällt.

**Architecture:** Tabellen bleiben. Das Speichern eines Anschlusses legt die Zeile in `rufnummer` (ziel = Anschluss) an und setzt `abgehend`. Kurznummer-Code (Wählplan, Belegung, Massen-Anlegen, Cisco) wird entfernt; das Standardmuster bleibt und schlägt in der Oberfläche die interne Nummer vor.

**Tech Stack:** Python/Flask (`anlage_asterisk.py`, `kurznummer.py`, `kurznummer_web.py`, `db.py`, `waehlplan.py`), Vanilla-JS (`static/anlage.js`), Tests `tests/run.sh`, Testanlage `tests/anlage/los.sh`.

**Spec:** `docs/superpowers/specs/2026-12-18-rufnummer-am-anschluss-design.md`

## Global Constraints

- Nur `ANLAGE=asterisk`; mit CME ändert sich nichts.
- Interne Nummer wie bisher: `[1-9][0-9]{1,4}`, keine 11x, frei im Nummernraum (`_frei`).
- Rufnummer: `RE_E164`; Leitung Pflicht, wenn eine Rufnummer angegeben ist.
- Fehlt das Feld `rufnummer` im Body (ältere Aufrufer, Assistent), bleibt die Rufnummer des Anschlusses unverändert.
- DB-Version 12; Spalte `rufnummer.kurz` bleibt (Zurück auf 11 möglich).
- Testanlage nur mit `PROJEKT=anlagetest-kz NETZ=172.30.84 STANDORT_NETZ=172.30.85`.

## Review Focus

- E.164 gehört schon einer Gruppe/Fax/anderem Anschluss → Fehler, nichts geändert.
- Rufnummer wechseln: alte Zeile weg, nur wenn sie noch auf diesen Anschluss zeigt.
- Leitung mit `gerufen=fest` hat schon eine Rufnummer → gleicher Fehler wie im Rufnummer-Formular.
- Anschluss mit eigener Rufnummer löschen → Rufnummer mit weg (sonst „Wird noch benutzt“ ohne Ausweg im Formular).
- Anschluss ohne eigene Rufnummer, `abgehend` = Hauptnummer → bleibt wählbar und wird nicht zur „eigenen“.

---

### Task 1: Server – Rufnummer am Anschluss, DB-Version 12

**Files:** Modify `anlage_asterisk.py` (Zweig `art == "anschluss"` in `speichern`, `loeschen`, Ausgabe der Anschlüsse), `db.py`; Test `tests/test_anlage_asterisk.py`, `tests/test_db.py`

**Interfaces:** Produces: Body `anschluss` mit `rufnummer` (E.164 oder `""`) und `leitung` (id); `/api/anlage` liefert je Anschluss `rufnummer` (E.164 oder `""`) und `leitung` (id oder null). Eigene Rufnummer = `abgehend`, wenn `rufnummer` mit `e164 == abgehend` und `ziel == nummer` existiert.

- [ ] Tests (RED): neuer Anschluss 286 mit `rufnummer="+4930274191286", leitung=1` → Rufnummer-Zeile ziel 286, `abgehend` gesetzt, API zeigt `rufnummer`; Wählplan hat `+4930274191286` in `[eigene]`; Wechsel auf `…287` → alte Zeile weg; alte Zeile, die auf Gruppe zeigt, bleibt; E.164 einer Gruppe → Fehler „gehört schon zu“; ohne Feld `rufnummer` bleibt sie; `rufnummer=""` → Zeile weg, `abgehend` leer; Anschluss mit `abgehend` = fremde Hauptnummer → API `rufnummer == ""`; Löschen mit eigener Rufnummer → beides weg. `test_db`: Stand 11 → 12 leert `kurz`, setzt `abgehend` bei genau einer Rufnummer auf den Anschluss, nicht bei zwei.
- [ ] Run `tests/run.sh test_anlage_asterisk test_db` → FAIL.
- [ ] Implementieren: Prüfung über gemeinsame Hilfe mit `_rufnummer` (Leitung, `gerufen=fest`), Upsert, alte eigene Zeile löschen; `loeschen` löscht die eigene Rufnummer in derselben Transaktion; Migration 12 als SQL-Liste.
- [ ] Run → PASS; `tests/run.sh` grün. Commit „Rufnummer am Anschluss (Server, DB 12)“.

### Task 2: Kurznummer-Teile zurückbauen

**Files:** Modify `waehlplan.py`, `anlage_asterisk.py` (`_frei`, `kurz_belegt`, `kurz_setzen`, `KurzQuelle`, `_rufnummer` ohne `kurz`), `kurznummer_web.py` (nur noch GET/PUT Muster), `kurznummer.py` (unbenutzte `vorschau`, `frei` weg), `cisco_web.py`; Tests `test_waehlplan`, `test_anlage_asterisk`, `test_kurznummer`, `test_kurznummer_api`, `test_cisco_web` (falls betroffen)

- [ ] Tests anpassen (RED, wo Verhalten neu): Rufnummer mit `kurz` im Body ignoriert, Wählplan ohne Kurznummer-Zeilen auch bei gesetzter Spalte, `/api/kurznummern/vorschau` und `/anlegen` 404/405, GET liefert nur `muster`.
- [ ] Code entfernen; Run `tests/run.sh` → grün. Commit „Kurznummern zurückgebaut“.

### Task 3: Oberfläche

**Files:** Modify `static/anlage.js`

- [ ] `formAnschluss`: zuerst „Rufnummer (E.164)“ + Leitung (Leitung nur sichtbar/nötig mit Rufnummer), dann „Interne Nummer“ (neu: beim Tippen der Rufnummer per `D.kurz_muster` vorgeschlagen, bis selbst geändert; JS-Gegenstück zu `kurznummer.eingabe`). „Nummer nach draußen“ nur ohne eigene Rufnummer.
- [ ] Liste der Anschlüsse: Spalten „Rufnummer“, „Intern“. Standardmuster-Feld zur Anschluss-Karte; `kurzKarte`, Kurznummer-Spalte und -Feld der Rufnummern weg; Senden `rufnummer`/`leitung`.
- [ ] `node --check static/anlage.js`; im Browser gegen die Testanlage: anlegen mit Vorschlag 286, Wechsel, Löschen. Commit „Rufnummer am Anschluss (Oberfläche)“.

### Task 4: Ablauf N1, Doku

**Files:** Modify `tests/anlage/szenarien.py` (N1), `CLAUDE.md`, Spec/Plan Kurznummern (Hinweis „ersetzt“)

- [ ] N1 neu: Anschluss mit Rufnummer über API, Anruf vom Amt auf die E.164 klingelt am Gerät, Anruf nach draußen trägt diese Nummer, keine Kurznummer-Zeilen im Wählplan.
- [ ] `tests/anlage/los.sh N1 S1 A1` → ok. CLAUDE.md-Abschnitt „Kurznummern“ durch „Rufnummer am Anschluss“ ersetzen. Commit.
