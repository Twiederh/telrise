# Konferenzräume ohne CME – Umsetzungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Konferenzräume (ConfBridge) im Betrieb ohne CME, mit denselben Einstellungen wie mit CME, verwaltet im Tab Anlage.

**Architecture:** Neuer gemeinsamer Kern `konferenz.py` (Prüfung der Einstellungen, ConfBridge-Profile, Kontext `[conf-<id>]`, Auswertung von `confbridge list`). `features.py` (CME) nutzt ihn ohne Änderung der Ausgabe; ohne CME speichert `anlage_asterisk.py` Räume in der Tabelle `konferenz`, `waehlplan.py` erzeugt Wählplan und `confbridge_anlage.conf`. Vorbild ist das Ansagemenü (`menue.py`).

**Tech Stack:** Python 3 (Flask, sqlite3), Asterisk 20 ConfBridge, Vanilla-JS (`static/anlage.js`), Testanlage `tests/anlage/` (Docker).

**Spec:** `docs/superpowers/specs/2026-12-15-konferenzen-ohne-cme-design.md`

## Global Constraints

- Im CME-Betrieb bleiben `extensions_conf.conf` und `confbridge_cme.conf` Zeichen für Zeichen gleich (Fixture aus dem unveränderten Code).
- Ohne Räume bleibt der Wählplan ohne CME Zeichen für Zeichen gleich (`tests/daten/waehlplan-vorher.conf`, bestehender Test).
- Brücken und Profile heißen wie mit CME: `cme-<id>`, `cme-<id>-bridge`, `cme-<id>-user`, `cme-<id>-admin`; Menüs `telrise-user-menu`, `telrise-admin-menu`.
- PIN und Moderator-PIN: `^[0-9]{3,8}$`, verschieden; Höchstzahl 2–50 oder leer (0); dreimal falsche PIN → `conf-invalidpin`, `vm-goodbye`, auflegen.
- Nummer Pflicht, 2–5 Ziffern wie Anschlüsse (`_frei`), frei unter Anschlüssen, Gruppen, Menüs, Räumen.
- Wartemusik ohne CME: nur ja/nein, Klasse `default` (`asterisk/etc-anlage/musiconhold.conf`).
- Kein Weg aus einem Raum nach draußen, an `*98`, `*8`, 110/112.
- Löschen/Nummer ändern eines benutzten Raums: „Wird noch benutzt: Menü …, Rufnummer ….“
- UI-Texte, Kommentare, Commit-Messages deutsch; Commits enden mit `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Keine E-Mail-Adressen und Passwörter in Code oder Commits; `.github/workflows` nicht anfassen; nicht pushen.
- Python-Tests: `tests/run.sh <datei>`; Testanlage: `tests/anlage/los.sh <Abläufe>` (räumt auf).

## Review Focus

- Raumname mit `;`, Zeilenumbruch oder `,` → Wählplan und Profile bleiben gültig (Name läuft durch `waehlplan.text`). Test in Task 2.
- PIN mit führender Null (`0123`) → bleibt Zeichenkette, Vergleich als Text. Test in Task 2.
- Nummer eines Raums ändern, auf den eine Rufnummer zeigt → abgelehnt wie bei Menüs. Test in Task 3.
- Menü-Aktion auf einen gelöschten Raum (Ziel-ID unbekannt) → Taste legt auf, kein `Goto` ins Leere. Test in Task 2.
- Fehlendes Asterisk-Modul oder fehlende Ansage (`conf-getpin`) ohne CME → Raum stumm; `los.sh` muss das im Protokoll finden. Prüfung in Task 4.

---

### Task 1: Gemeinsamer Kern `konferenz.py`, CME unverändert

**Files:**
- Create: `konferenz.py`, `tests/test_konferenz.py`, `tests/daten/konferenz-cme-vorher.json`, `tests/daten/konferenz-cme-vorher.conf`
- Modify: `features.py` (Abschnitt „Konferenzraeume“, Zeilen ~597–760)

**Interfaces:**
- Produces (`konferenz.py`):
  - `RE_PIN = re.compile(r"^[0-9]{3,8}$")`
  - `class KonferenzFehler(ValueError)`
  - `einstellungen(b: dict, musik: set[str]) -> dict` → `{"pin", "mpin", "max": int, "music": str, "announce": bool}`; Meldungen wörtlich wie heute in `room_input` („PIN: 3–8 Ziffern.“, „PIN und Moderator-PIN müssen verschieden sein.“, „Höchstens 2–50 Teilnehmer (oder leer lassen).“, „Unbekannte Wartemusik.“); `music` muss in `musik` liegen oder leer sein.
  - `profile(r: dict, klasse: Callable[[str], str]) -> str` – heutiges `profiles`, Wartemusikklasse über `klasse(r["music"])` (CME: `lambda m: f"cme-{m}"`).
  - `kontext(r: dict) -> list[str]` – die Zeilen eines Raums aus heutigem `dialplan` (beginnend mit `""`, `; <name>`, `[conf-<id>]`).
  - `teilnehmer(ausgabe: str) -> dict[str, int]` – heutiges Parsen in `live()`.

- [ ] **Step 1: Fixture aus dem unveränderten Code anlegen.** `konferenz-cme-vorher.json` = `{"rooms": [...]}` mit sechs Räumen: ohne PIN; nur PIN; PIN + Moderator-PIN `0123`; `max` 5; `music` gesetzt; `announce` false und externe Nummer. `konferenz-cme-vorher.conf` = Ausgabe der heutigen `dialplan(d)`, dann eine Zeile `; ---`, dann `"; Von telrise erzeugt\n\n" + "\n".join(profiles(r) …)`. Erzeugen mit einem Wegwerfskript, das die verschachtelten Funktionen aus `git show HEAD:features.py` ausführt; eigener Commit „Konferenzen: Fixture des CME-Wählplans“.
- [ ] **Step 2: Test schreiben** (`tests/test_konferenz.py`, Stil wie `tests/test_menue.py` mit `check`): `features`-Ausgabe für die Fixture gleich `konferenz-cme-vorher.conf` (Diff ausgeben bei Abweichung). Dazu `einstellungen` mit `{"pin": "12"}` → KonferenzFehler „PIN: 3–8 Ziffern.“, `{"pin": "123", "mpin": "123"}` → „verschieden“, `{"max": "51"}` → Fehler, `{"music": "x"}` mit `musik=set()` → „Unbekannte Wartemusik.“, `{"pin": "0123"}` → `pin == "0123"`; `teilnehmer("telrise-3   2 …\ncme-10  1 …")` → `{"telrise-3": 2, "telrise-10": 1}`. Damit der Fixture-Test `features` aufrufen kann: `features.py` bekommt auf Modulebene `cme_dateien(d: dict) -> dict[str, str]` (Dateiname → Text, das bisherige `files` in `save`).
- [ ] **Step 3: Test laufen lassen** – `tests/run.sh test_konferenz` → FEHLER (`konferenz` fehlt).
- [ ] **Step 4: `konferenz.py` schreiben, `features.py` darauf umstellen** (`room_input` ruft `einstellungen` und übersetzt `KonferenzFehler` in `FeatError` mit gleichem Text; `live()` ruft `teilnehmer`; `save` nutzt `cme_dateien`).
- [ ] **Step 5: Tests** – `tests/run.sh test_konferenz test_vmapps test_menue test_umstieg` → alle `ok`.
- [ ] **Step 6: Commit** „Konferenzen: gemeinsamer Kern konferenz.py, CME unverändert“.

### Task 2: Datenbank und Wählplan ohne CME

**Files:**
- Modify: `db.py` (VERSION 6, SCHEMA), `waehlplan.py`, `tests/test_waehlplan.py`, `tests/test_db.py`

**Interfaces:**
- Consumes: `konferenz.profile`, `konferenz.kontext` (Task 1).
- Produces:
  - Tabelle `konferenz (id INTEGER PRIMARY KEY AUTOINCREMENT, nummer TEXT NOT NULL UNIQUE, name TEXT NOT NULL, inhalt TEXT NOT NULL)`; `inhalt` = JSON aus `einstellungen` (`music` = `"default"` oder `""`).
  - `waehlplan.Daten.konferenzen: list | tuple = ()` – Räume im CME-Format: `{**inhalt, "id", "name", "number"}`.
  - `waehlplan.confbridge(d: Daten) -> str` – `KOPF` + Profile aller Räume, Klasse `lambda m: m`, Namen durch `text()`.
  - In `extensions(d)`: `exten => <number>,1,Goto(conf-<id>,s,1)` in `[von-geraet]` (nach den Menüs); in `[eigene]` springt eine Rufnummer mit Raumnummer als Ziel nach `Goto(conf-<id>,s,1)`; nach den Menü-Kontexten je Raum `konferenz.kontext({**r, "name": text(r["name"])})`.
  - `aktion_anlage`: `conf` mit Ziel-ID eines vorhandenen Raums → `[f"Goto(conf-{ziel},s,1)"]`, sonst `AUFLEGEN`.

- [ ] **Step 1: Tests schreiben** (`tests/test_waehlplan.py`): Daten ohne Räume → bestehender Vergleich mit `waehlplan-vorher.conf` bleibt grün; mit Raum `{id: 4, number: "300", name: "Team;A\nB", pin: "0123", mpin: "", max: 0, music: "default", announce: True}` und Rufnummer `+4930271111` → Ziel `"300"`: `[von-geraet]` enthält `exten => 300,1,Goto(conf-4,s,1)`; `[eigene]` enthält `exten => +4930271111,1,Goto(conf-4,s,1)`; Kontext `[conf-4]` enthält `"${CPIN}" = "0123"` und keine Zeile mit `\nB` oder `;A`; `confbridge(d)` enthält `[telrise-4-bridge]` und `music_on_hold_class=default`, keinen Zeilenumbruch im Namen; Menü mit Taste `1` → `{"action": "conf", "target": "4"}` erzeugt `Goto(conf-4,s,1)`, mit `target: "99"` → `Playback(vm-goodbye)` und `Hangup()`. `tests/test_db.py`: frische DB hat Tabelle `konferenz` und `user_version` 6; DB mit Stand 5 wird auf 6 gehoben.
- [ ] **Step 2: Laufen lassen** – `tests/run.sh test_waehlplan test_db` → FEHLER.
- [ ] **Step 3: Umsetzen** in `db.py` (neuer SCHEMA-Schritt, `VERSION = 5` → `6`, `VERSION_CME` bleibt 1) und `waehlplan.py`.
- [ ] **Step 4: Laufen lassen** – `tests/run.sh test_waehlplan test_db test_konferenz` → `ok`.
- [ ] **Step 5: Commit** „Konferenzen ohne CME: Tabelle und Wählplan“.

### Task 3: Räume verwalten in `anlage_asterisk.py`

**Files:**
- Modify: `anlage_asterisk.py`, `tests/test_anlage_asterisk.py`

**Interfaces:**
- Consumes: `konferenz.einstellungen`, `konferenz.teilnehmer`, `waehlplan.confbridge`, `Daten.konferenzen`.
- Produces:
  - `daten()` lädt `konferenzen` aus Tabelle `konferenz`.
  - `NEULADEN` bekommt `"confbridge_anlage.conf": "module reload app_confbridge.so"` vor `extensions_anlage.conf`; `schreiben()` schreibt die Datei.
  - `ARTEN` bekommt `"konferenz"`; `speichern("konferenz", key, b)` → `{"id": int}` (Name über `_name(b)`, Nummer `b["number"]` über `_frei` außer der eigenen, Einstellungen über `konferenz.einstellungen(b, {"default"})`; `KonferenzFehler` → `AnlageError`).
  - `_frei` prüft auch Räume (`("Konferenzraum", …)`); Rufnummer-Ziel darf eine Raumnummer sein; `_menue` kennt Ziel `conf` (ID eines Raums, Meldung „Konferenzraum auswählen.“).
  - `loeschen("konferenz", id)` und Nummernänderung: `stoert` = Rufnummern mit Ziel = Raumnummer + Menüs mit Aktion `conf` auf die ID → `AnlageError("Wird noch benutzt: …")`.
  - `GET /api/anlage` liefert `konferenzen: [{id, name, number, pin, mpin, max, music, announce, aktiv}]`, `aktiv` aus `confbridge list` (`cme-<id>`, 0 ohne AMI).

- [ ] **Step 1: Tests schreiben** (Stil der bestehenden `tests/test_anlage_asterisk.py`): Raum anlegen mit Nummer `300` → `id` zurück, `extensions_anlage.conf` und `confbridge_anlage.conf` geschrieben; zweiter Raum mit `300` → „gibt es schon (Konferenzraum)“; Anschluss mit Nummer `300` → abgelehnt; Raum mit Nummer `21` (Anschluss) → abgelehnt; PIN `12` → „PIN: 3–8 Ziffern.“; Rufnummer mit Ziel `300` speichern geht; danach Raumnummer auf `301` ändern → „Wird noch benutzt: Rufnummer +49…“; Menü mit `conf` auf den Raum → Löschen des Raums „Wird noch benutzt: Menü …“; Menü mit `conf` auf `"99"` → „Konferenzraum auswählen.“; nach Entfernen der Nutzer lässt sich der Raum löschen; `GET /api/anlage` enthält den Raum mit `aktiv == 0`.
- [ ] **Step 2: Laufen lassen** – `tests/run.sh test_anlage_asterisk` → FEHLER.
- [ ] **Step 3: Umsetzen.** `menue_nutzer` um Aktion `conf` erweitern oder eigene Prüfung; Ziel-Vergleich mit `str(id)`.
- [ ] **Step 4: Laufen lassen** – `tests/run.sh` (alle) → alle `ok`.
- [ ] **Step 5: Commit** „Konferenzen ohne CME: Räume im Tab Anlage (API)“.

### Task 4: Asterisk ohne CME und Testanlage

**Files:**
- Modify: `asterisk/etc-anlage/modules.conf`, `tests/anlage/szenarien.py`, ggf. `tests/anlage/los.sh`
- Create: `asterisk/etc-anlage/confbridge.conf`
- Test: `tests/test_konferenz.py` (Menüs gleich)

**Interfaces:**
- Consumes: alles aus Task 1–3 (API `PUT /api/anlage/konferenz/neu`, Rufnummern, Menü-Aktion `conf`).

- [ ] **Step 1: Test für gleiche Menüs** in `tests/test_konferenz.py`: Abschnitte `[telrise-user-menu]` und `[telrise-admin-menu]` in `asterisk/etc/confbridge.conf` und `asterisk/etc-anlage/confbridge.conf` sind gleich; die Anlage-Datei enthält `#include cme/confbridge_anlage.conf`.
- [ ] **Step 2: Konfiguration**: `confbridge.conf` anlegen; `modules.conf` lädt `bridge_softmix.so`, `app_confbridge.so`, `app_read.so` und was ConfBridge in 20.x sonst braucht. Ob die Ansagen `conf-getpin`, `conf-invalidpin`, `conf-onlyperson` im deutschen Satz liegen, im Image prüfen; fehlende in `los.sh` als Fehler melden (Protokoll nach `No such file`/`Unable to load module`).
- [ ] **Step 3: Abläufe schreiben** (Muster wie `m1_taste_anschluss`, Registrierung wie M21), Raum `300` per API angelegt:
  - K1: LABa und LABc wählen 300 (ohne PIN) → jeder hört den Ton des anderen (`hears`).
  - K2: PIN `0123`: richtig → drin; dreimal falsch → Gespräch endet, niemand im Raum.
  - K3: Moderator-PIN: Teilnehmer allein hört Wartemusik (Pakete, kein Ton eines Telefons); Moderator kommt → beide hören sich; Moderator legt auf → Teilnehmer fliegt raus.
  - K4: Höchstzahl 2: dritter Teilnehmer kommt nicht hinein.
  - K5: Amt ruft die Rufnummer mit Ziel 300 an → ist im Raum mit LABa.
  - K6: Menü-Taste `1` → Raum (Amt tippt 1, landet bei LABa im Raum).
  - K7: Im Raum `110` und `*98` tippen → kein Anruf beim Amt (`gesehen()` leer), Gespräch bleibt im Raum; Taste 1 schaltet stumm (LABc hört LABa nicht mehr).
- [ ] **Step 4: Laufen lassen** – `tests/anlage/los.sh K1 K2 K3 K4 K5 K6 K7` → alle grün; danach `tests/anlage/los.sh` (alle) → alle grün.
- [ ] **Step 5: Commit** „Konferenzen ohne CME: ConfBridge in Asterisk, Abläufe K1–K7“.

### Task 5: Oberfläche im Tab Anlage

**Files:**
- Modify: `static/anlage.js`, `static/anlage.html`

**Interfaces:**
- Consumes: `GET /api/anlage` → `konferenzen`; `PUT/DELETE /api/anlage/konferenz/<id|neu>`.

- [ ] **Step 1: Karte „Konferenzräume“** nach „Ansagemenüs“: Tabelle Name, Nummer, PIN (gesetzt ja/nein), „jetzt drin“ (`aktiv`), Knöpfe wie `knoepfe("konferenz", id)`; Formular mit Name, Nummer, PIN, Moderator-PIN, Höchstzahl, Wartemusik (Kästchen → `music` `"default"`/`""`), Teilnehmerzahl ansagen (Kästchen → `announce`). Löschen-Rückfrage „Konferenzraum wirklich löschen?“.
- [ ] **Step 2: Ziele**: Rufnummer-Ziel bekommt die Gruppe „Konferenzräume“ (wie „Ansagemenüs“, Zeile ~175 und Anzeige ~235); Menü-Editor bekommt `ziele.conf = D.konferenzen.map(r => ({id: String(r.id), name: r.name, number: r.number}))` und `"conf"` in `aktionen`.
- [ ] **Step 3: Im Browser prüfen** auf der Testanlage (`BLEIBT=1 tests/anlage/los.sh K1`, Tunnel wie bei der Spracherkennung): Raum anlegen, ändern, Fehler „gibt es schon“ sichtbar, Rufnummer auf Raum, Menü-Taste auf Raum, Löschen mit „Wird noch benutzt“; danach `tests/anlage/los.sh --weg`.
- [ ] **Step 4: Commit** „Konferenzen ohne CME: Karte im Tab Anlage“.

### Task 6: Bericht und CLAUDE.md

**Files:**
- Create: `docs/superpowers/specs/2026-12-15-konferenzen-ohne-cme-bericht.md`
- Modify: `CLAUDE.md` (Aufbau-Tabelle „Betrieb ohne CME“ um `konferenz.py`; neuer Punkt „Konferenzräume“ unter „Betrieb ohne CME“; Zahl der Abläufe in „Testanlage ohne CME“)

- [ ] **Step 1: Bericht**: was gebaut ist, Abläufe K1–K7 mit Ergebnis, geladene Module, offene Punkte (echte Leitung und Geräte, Dreierkonferenz aus dem Gespräch, eigene Wartemusik, Raumnamen nicht in der Spracherkennung).
- [ ] **Step 2: CLAUDE.md** knapp ergänzen (Stil der Punkte Voicemail/Ansagemenü).
- [ ] **Step 3: Commit** „Konferenzen ohne CME: Bericht und CLAUDE.md“.
