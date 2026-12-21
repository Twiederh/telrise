# Kurznummern für externe Rufnummern – Bauplan

> **Abgelöst** (18.12.) durch `docs/superpowers/specs/2026-12-18-rufnummer-am-anschluss-design.md`: Die Kurznummern sind zurückgebaut, die interne Nummer ist die des Anschlusses.

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Jede externe Rufnummer bekommt eine interne Kurznummer (3–4 Ziffern); ohne CME über den Wählplan, mit CME über `num-exp`.

**Architecture:** Ein reiner Kern `kurznummer.py` (Muster auflösen, prüfen, Vorschau). Ohne CME speichert `rufnummer.kurz` die Zahl, `waehlplan.py` erzeugt `exten => <kurz>,1,Goto(eigene,<e164>,1)`. Mit CME liest `telrise.py` `num-exp`-Zeilen und schreibt sie beim Speichern/Löschen einer DN. `kurznummer_web.py` bietet Standardmuster, Vorschau und „Für alle anlegen“ über eine kleine Quelle je Betriebsart.

**Tech Stack:** Python 3 (Flask), SQLite (`db.py`), Asterisk-Wählplan, IOS `num-exp`, Vanilla-JS (`static/anlage.js`, `static/index.html`).

**Spec:** `docs/superpowers/specs/2026-12-18-kurznummern-design.md`

## Global Constraints

- Muster: Ziffern und `X` (Eingabe `x` erlaubt, wird groß), 3–4 Zeichen, keine 0 vorn. Jedes `X` = Ziffer an derselben Stelle vom Ende der Rufnummer.
- Kurznummer: `^[1-9][0-9]{2,3}$`, nicht `11[0-9]`, eindeutig, nicht gleich einer intern vergebenen Nummer.
- Leer = keine Kurznummer.
- Standardmuster: DB-Dokument `kurznummern` = `{"muster": "XXX"}`, leer = kein Standard.
- `ANLAGE=cme` ohne Kurznummern: CME-Befehle und `kamailio.cfg` Zeichen für Zeichen wie bisher; ohne CME ohne Kurznummern: Wählplan unverändert.
- Kurznummern nicht in `von_adresse()`, `[von-jitsi]`, Menü-Zielen.
- Meldungen deutsch; Konfliktmeldung nennt die Belegung: `Kurznummer 286 ist schon Anschluss Müller.`
- Kein `create profile` für `num-exp`.

## Review Focus

- `xxx`/` XXX ` als Eingabe → wie `XXX` behandelt (Task 1).
- Muster ergibt 0 vorn (`XXX` auf `…4191078`) → Fehler „beginnt mit 0 – Muster wie 1XX verwenden“, in der Vorschau als Konflikt statt Absturz (Task 1, Task 3).
- CME: Nummer einer DN geändert → altes `num-exp` raus, neues auf die neue Nummer (Task 4).
- CME: vorhandenes `num-exp 2.. +49…` (Platzhalter) → nur angezeigt, blockiert aber `2..`-Treffer nicht still: Kurznummern, die ein Platzhalter-`num-exp` treffen, werden abgelehnt (Task 4).
- Ohne CME: Rufnummer löschen → ihre Kurznummer ist frei und verschwindet aus dem Wählplan (Task 2).

---

### Task 1: Kern `kurznummer.py`

**Files:**
- Create: `kurznummer.py`
- Test: `tests/test_kurznummer.py`

**Interfaces:**
- Produces:
  - `class KurzError(ValueError)`
  - `muster_normal(muster: str) -> str` — strip, groß; `""` bleibt `""`; ungültig → `KurzError("Muster: 3 bis 4 Zeichen aus Ziffern und X, nicht mit 0 am Anfang.")`
  - `aus_muster(muster: str, e164: str) -> str` — Ziffern von `e164` (ohne `+`) von hinten auf die `X` legen
  - `eingabe(wert: str, e164: str) -> str` — leer → `""`; Muster (enthält `X`) → `aus_muster`; sonst feste Zahl; Ergebnis durch `pruefen`
  - `pruefen(kurz: str) -> str` — Format; 0 vorn → `KurzError("Kurznummer {k} beginnt mit 0 – Muster wie 1XX verwenden.")`; `11x` → `KurzError("Kurznummer {k}: 110 bis 119 sind gesperrt.")`
  - `frei(kurz: str, belegt: dict[str, str]) -> None` — `belegt` = Nummer → Beschreibung (`"Anschluss Müller"`); Treffer → `KurzError(f"Kurznummer {kurz} ist schon {belegt[kurz]}.")`
  - `vorschau(rufnummern: list[dict], muster: str, belegt: dict[str, str]) -> list[dict]` — `rufnummern` = `[{"e164", "kurz"}]`; nur die ohne `kurz`; je Eintrag `{"e164", "kurz", "fehler"}` (`fehler` = Meldung oder `""`); innerhalb der Vorschau vergebene zählen als belegt (`"Kurznummer von <e164>"`)
  - `standard(db) -> str`, `standard_setzen(db, muster: str) -> str` (über `muster_normal`, Dokument `kurznummern`)

- [ ] **Step 1: Failing tests** in `tests/test_kurznummer.py` (Stil wie die übrigen `tests/test_*.py`):
  - `aus_muster("XXX", "+4930274191286") == "286"`, `aus_muster("1XX", "+4930274191078") == "178"`, `aus_muster("XXXX", "+4930274191286") == "1286"`
  - `eingabe(" xxx ", "+4930274191286") == "286"`, `eingabe("", …) == ""`, `eingabe("345", …) == "345"`
  - `eingabe("XXX", "+4930274191078")` → `KurzError` mit „beginnt mit 0“
  - `pruefen("112")`, `pruefen("12")`, `pruefen("12345")`, `pruefen("12a")` → `KurzError`
  - `frei("286", {"286": "Anschluss Müller"})` → Meldung exakt `Kurznummer 286 ist schon Anschluss Müller.`
  - `vorschau([{"e164": "+491", "kurz": "201"}, {"e164": "+4930274191286", "kurz": ""}, {"e164": "+4969111286", "kurz": ""}, {"e164": "+4930274191078", "kurz": ""}], "XXX", {})` → zwei Einträge 286 (zweiter mit Fehler „ist schon Kurznummer von +4930274191286“), 078 mit Fehler „beginnt mit 0“; `+491` fehlt
  - `muster_normal("0XX")`, `muster_normal("XX")`, `muster_normal("XXXXX")` → `KurzError`
  - `standard_setzen`/`standard` über ein `db.Db(tmpdir)` hin und zurück
- [ ] **Step 2:** `tests/run.sh test_kurznummer` → FAIL (Modul fehlt)
- [ ] **Step 3:** `kurznummer.py` umsetzen
- [ ] **Step 4:** `tests/run.sh test_kurznummer` → PASS
- [ ] **Step 5:** Commit `Kurznummern: Kern (Muster, Prüfung, Vorschau)`

### Task 2: Anlage ohne CME – Speichern, Nummernraum, Wählplan, Cisco-Wählplan

**Files:**
- Modify: `db.py` (SCHEMA Schritt 11, `VERSION = 11`), `anlage_asterisk.py` (`_rufnummer`, `_frei`, neue Methode `kurz_belegt`), `waehlplan.py` (`extensions`), `cisco_web.py` (`intern()`)
- Test: `tests/test_db.py`, `tests/test_anlage_asterisk.py`, `tests/test_waehlplan.py`

**Interfaces:**
- Consumes: `kurznummer.eingabe`, `kurznummer.frei`, `kurznummer.KurzError`
- Produces:
  - Spalte `rufnummer.kurz TEXT` (NULL/`""` = keine); `Daten.rufnummern[i]["kurz"]`
  - `AsteriskAnlage.kurz_belegt(d: waehlplan.Daten, ohne_e164: str | None = None) -> dict[str, str]` — alle internen Nummern (Anschluss/Gruppe mit Name, Menü, Konferenzraum, Fax, Jitsi-Raum) plus Kurznummern anderer Rufnummern (`"Kurznummer von <e164>"`)
  - Rufnummer-Body (`POST/PUT` der Art `rufnummer`) nimmt `kurz` (Muster oder Zahl)

- [ ] **Step 1: Failing tests:**
  - `test_db`: nach Öffnen `PRAGMA user_version == 11`, Spalte `kurz` in `rufnummer`
  - `test_anlage_asterisk`: Rufnummer `+4930274191286` mit `kurz: "XXX"` → gespeichert `"286"`; zweite Rufnummer mit `kurz: "286"` → 400 „ist schon Kurznummer von +4930274191286“; Anschluss `286` anlegen danach → 400 (Meldung aus `_frei` nennt „Kurznummer“); Kurznummer gleich vorhandenem Anschluss `21` (dreistellig: Anschluss `210`) → 400 mit Namen; Rufnummer löschen → Kurznummer wieder frei
  - `test_waehlplan`: `Daten` mit `rufnummern=[{"e164": "+4930274191286", "leitung": 1, "ziel": "21", "kurz": "286"}]` → `extensions()` enthält `exten => 286,1,Goto(eigene,+4930274191286,1)` im Block `[von-geraet]`, nicht in `[von-adresse]`; mit `kurz: ""` oder ohne Schlüssel → Ausgabe gleich der heutigen (bestehende Fixture-Vergleiche bleiben grün)
- [ ] **Step 2:** `tests/run.sh test_db test_anlage_asterisk test_waehlplan` → FAIL
- [ ] **Step 3:** umsetzen
  - `db.py`: `["ALTER TABLE rufnummer ADD COLUMN kurz TEXT"]` als Stand 11
  - `_rufnummer`: `kurz = kurznummer.eingabe(str(b.get("kurz") or ""), key)`; bei Wert `kurznummer.frei(kurz, self.kurz_belegt(d, ohne_e164=key))`; `KurzError` → `AnlageError`; INSERT/UPDATE mit `kurz`
  - `_frei`: zusätzlich gegen `r["kurz"]` aller Rufnummern (Art `"Kurznummer von <e164>"`)
  - `waehlplan.extensions`: nach den Jitsi-/Fax-Zeilen in `[von-geraet]` je `r.get("kurz")` die Zeile oben
  - `cisco_web.intern()`: Kurznummern anhängen (sonst wartet das Telefon nicht korrekt bzw. wählt `*`)
- [ ] **Step 4:** `tests/run.sh` (alle) → PASS
- [ ] **Step 5:** Commit `Kurznummern ohne CME: Spalte, Nummernraum, Wählplan`

### Task 3: Gemeinsame API `kurznummer_web.py`

**Files:**
- Create: `kurznummer_web.py`
- Modify: `anlage_asterisk.py` (`register`: Quelle anmelden), `telrise.py` (Aufruf von `kurznummer_web.register`)
- Test: `tests/test_kurznummer_api.py`

**Interfaces:**
- Consumes: Task 1, `AsteriskAnlage.kurz_belegt`
- Produces:
  - `class Quelle(Protocol)`: `liste() -> list[dict]` (`{"e164", "kurz"}`), `belegt() -> dict[str, str]`, `setzen(neu: dict[str, str]) -> dict` (e164 → kurz; Antwort `{"ok": bool, "error"?: str}`)
  - `register(app, db, quelle_fn: Callable[[], Quelle]) -> None` mit Routen:
    - `GET /api/kurznummern` → `{"muster", "liste"}`
    - `PUT /api/kurznummern` `{"muster"}` → speichert Standard (400 bei ungültig)
    - `POST /api/kurznummern/vorschau` → `{"eintraege": vorschau(...)}`
    - `POST /api/kurznummern/anlegen` → berechnet die Vorschau neu, setzt nur Einträge ohne `fehler`, Antwort `{"ok", "gesetzt": n}`
  - Anlage-Quelle in `anlage_asterisk.py`: `setzen` schreibt `rufnummer.kurz` in einer Transaktion und danach den Wählplan wie beim Speichern einer Rufnummer

- [ ] **Step 1: Failing tests** (Aufbau wie `tests/test_domains_api.py`, `ANLAGE=asterisk`): Muster setzen/lesen, `0XX` → 400; Vorschau mit zwei Rufnummern und Anschluss `286` liefert Fehler „ist schon Anschluss …“; `anlegen` setzt nur die konfliktfreie, danach ist sie im Wählplan
- [ ] **Step 2:** `tests/run.sh test_kurznummer_api` → FAIL
- [ ] **Step 3:** umsetzen
- [ ] **Step 4:** → PASS, `tests/run.sh` alle grün
- [ ] **Step 5:** Commit `Kurznummern: Standardmuster und Vorschau`

### Task 4: CME – `num-exp` lesen und schreiben

> **Zurückgestellt (18.12.):** Max: „lass den CME erst mal raus, da funktioniert das noch nicht“. Umgesetzt ist nur der Betrieb ohne CME.

**Files:**
- Modify: `telrise.py` (`collect`, `number_input`, `add_number`, `edit_number`, `delete_number`, `DemoRouter`, CME-Quelle für Task 3)
- Test: `tests/test_numexp.py`

**Interfaces:**
- Consumes: Task 1, Task 3 (`kurznummer_web.register`)
- Produces:
  - `parse_num_exp(out: str) -> list[tuple[str, str]]` (Modulebene; Zeilen `num-exp <von> <nach>`)
  - Status: jede Nummer in `numbers[]` hat `"kurz"` (feste `num-exp` mit genau passender DN-Nummer) ; neues Feld `"num_exp_fremd": [{"von", "nach"}]` für die übrigen
  - DN-Body nimmt `kurz`; `number_input` gibt `"kurz"` zurück (über `kurznummer.eingabe`)
  - `belegt` mit CME: alle DN-Nummern (`"DN <tag> <name>"`), Pilot-Nummern der Sammelgruppen, alle `num-exp`-Quellen; ein Platzhalter-`num-exp` (`.`) belegt jede passende Kurznummer (`re.fullmatch(von.replace(".", "[0-9]"), kurz)`)

- [ ] **Step 1: Failing tests** gegen `telrise.create_app(telrise.DemoRouter())` (Aufbau wie `tests/test_trunk_api.py`):
  - `parse_num_exp("num-exp 286 +4930274191286\nnum-exp 2.. +49302741912..\n")` → beide Paare
  - DN mit `number: "+4930274191286", kurz: "XXX"` anlegen → Router-Konfiguration enthält `num-exp 286 +4930274191286`, Status liefert `kurz == "286"`
  - Kurznummer ändern auf `1286` → Befehle `no num-exp 286 +4930274191286` und `num-exp 1286 +4930274191286`
  - Nummer der DN ändern → altes `num-exp` raus, neues auf die neue Nummer
  - DN löschen → `no num-exp …` in den Befehlen
  - Kurznummer `101` (DN-Nummer im Demo) → 400 mit „ist schon DN 1 Max“; Kurznummer `199` (Pilot) → 400; mit `num-exp 2.. …` im Demo: Kurznummer `286` → 400
  - DN ohne `kurz` anlegen/ändern → Befehlsliste genau wie heute (kein `num-exp`)
- [ ] **Step 2:** `tests/run.sh test_numexp` → FAIL
- [ ] **Step 3:** umsetzen; `collect()` liest `show running-config | include ^num-exp`; `DemoRouter.configure` merkt `num-exp`/`no num-exp`-Zeilen in einer Liste und `show` liefert sie; `apply`-Zeilen: `num-exp` steht auf oberster Ebene, also nach dem DN-Block (`end`/Ebenenwechsel wie bei `tftp-server`)
- [ ] **Step 4:** → PASS, `tests/run.sh` alle grün
- [ ] **Step 5:** Commit `Kurznummern mit CME: num-exp je DN`

### Task 5: Oberfläche

**Files:**
- Modify: `static/anlage.js` (Karte Rufnummern), `static/index.html` (Tab Rufnummern der CME)

**Interfaces:**
- Consumes: Body-Feld `kurz` (Task 2, Task 4), Routen aus Task 3, Status-Feld `kurz`/`num_exp_fremd`

- [ ] **Step 1:** Rufnummern-Tabelle: Spalte „Kurznummer“; Formular: Feld „Kurznummer“ (Platzhalter = Standardmuster, Hinweis „Muster wie XXX oder 1XX, oder Zahl; leer = keine“); neue Rufnummer: vorausgefüllt mit dem Standardmuster
- [ ] **Step 2:** Über der Tabelle: Feld „Standardmuster“ mit Speichern, Knopf „Für alle ohne Kurznummer anlegen“ → Vorschau-Tabelle (Rufnummer, Kurznummer, Konflikt rot), Knopf „Anlegen“
- [ ] **Step 3:** CME: `num_exp_fremd` als kleine Liste „Weitere num-exp (nur Anzeige)“
- [ ] **Step 4:** Im Browser prüfen: ohne CME gegen die Testanlage (`BLEIBT=1 tests/anlage/los.sh S1`), mit CME gegen die Demo (`TELRISE_DEMO=1`); beide Karten: anlegen, ändern, Konflikt, Vorschau
- [ ] **Step 5:** Commit `Kurznummern: Oberfläche`

### Task 6: Ablauf in der Testanlage und Doku

**Files:**
- Modify: `tests/anlage/szenarien.py` (neuer Ablauf `N1` im Stil von J1–J7), `tests/anlage/einrichten.py` falls die Rufnummer dort angelegt wird, `CLAUDE.md`

- [ ] **Step 1:** Ablauf N1: Rufnummer des Amts-Testaufbaus mit Kurznummer (per API), Gerät wählt sie → Ziel klingelt, beim Amt kommt kein Anruf an; Kurznummer über eine Adresse (Gegenstelle) → 404, nichts klingelt
- [ ] **Step 2:** `tests/anlage/los.sh N1` → grün; dann voller Lauf `tests/anlage/los.sh` → alle grün
- [ ] **Step 3:** `CLAUDE.md`: Abschnitt „Kurznummern (18.12.)“ (Regeln, beide Wege, Getestet/Nicht geprüft), Zeile in der Aufbau-Tabelle, N1 in der Liste der Abläufe
- [ ] **Step 4:** Commit `Kurznummern: Ablauf N1, Doku`, push nach `main` erst nach Rücksprache (Portainer deployt sofort)
