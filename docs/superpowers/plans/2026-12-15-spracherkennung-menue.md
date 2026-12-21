# Spracherkennung im Ansagemenü – Umsetzungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ein Anrufer im Ansagemenü kann schon während der Ansage Stichworte eines Menüpunkts oder den Namen eines Anschlusses oder einer Gruppe sagen und landet dort, wo die Taste oder Durchwahl hinführt – in beiden Betriebsarten, Tasten gehen immer weiter.

**Architecture:** Ein kleiner Python-Dienst `sprache_dienst.py` (Vosk, kleines deutsches Modell) spricht AEAP über WebSocket mit Asterisk (`res_speech_aeap`). Er läuft als eigener Container aus dem telrise-Image (kein neues Image, keine Änderung an den Workflows). Menüs mit Erkennung spielen ihre Ansage mit `SpeechBackground`; der Dienst bekommt je Menü die Zuordnung Wort → Ziel-Extension und liefert die Extension zurück, der Wählplan springt nur auf vorhandene Zeilen des Kontexts `[ivr-<id>]`. Kern bleibt `menue.py` für beide Betriebsarten.

**Tech Stack:** Python 3.12, vosk (pip), websockets (pip), Asterisk 20.6 (Ubuntu 24.04, `res_aeap`, `res_speech_aeap`, `app_speech_utils`), Piper, Flask, JavaScript ohne Framework, Testanlage in Docker

**Spec:** `docs/superpowers/specs/2026-12-15-spracherkennung-menue-design.md`

## Global Constraints

- Branch `spracherkennung-menue` (von `main`). Kein Push auf `main` ohne Max' Ja, er startet dessen Anlage neu.
- Menüs ohne Spracherkennung erzeugen genau die heutigen Zeilen, in beiden Betriebsarten (`tests/daten/ivr-cme-vorher.conf`, `tests/daten/waehlplan-vorher.conf` bleiben gültig). Menüs ohne die neuen Felder gelten als „aus“.
- Sprache führt nur dorthin, wo Taste oder Durchwahl hinkäme: nie nach draußen, nie `*98`, `*8`, 110/112, nie auf ein Wählmuster. Der Wählplan springt auf ein Ergebnis des Dienstes nur, wenn `DIALPLAN_EXISTS(ivr-<id>,<ergebnis>,1)` gilt, sonst `i`.
- Ist der Dienst nicht erreichbar (`SpeechCreate` scheitert), spielt das Menü wie ohne Erkennung (`Background`/`WaitExten`).
- Erkennung lokal, keine Aufnahme wird gespeichert. Der Dienst protokolliert je Ergebnis nur Menü, Wort, Bewertung.
- Kein neues Image und keine Änderung an `.github/workflows` oder `docker-compose.build.yml`: Der Dienst läuft aus dem telrise-Image (`command`), Vosk und das Modell kommen in `Dockerfile` (Modell beim Bau geladen, SHA-256 geprüft wie in `asterisk/Dockerfile`).
- CPU: Dienst `cpu_shares: 128`, `cpus: "1.0"`; Asterisk behält Vorrang.
- `kamailio/kamailio.cfg.template` wird nicht geändert.
- Schwelle „sicher“: eine Konstante `SICHER` in `menue.py` (Bewertung 0–1000, Startwert 700). Keine Einstellung in der Oberfläche.
- Texte: „Ich verbinde mit <Name>.“ und „<Name>, richtig? Sagen Sie Ja oder drücken Sie die 1.“ (wörtlich, `<Name>` = Name des Ziels bzw. erstes Stichwort bei Menüpunkten ohne Durchstellen).
- Grenzen: je Menüpunkt höchstens 5 Stichworte, je Stichwort 2–30 Zeichen (Buchstaben inkl. Umlaute/ß, Leerzeichen, Bindestrich); Vergleich ohne Groß/Klein.
- Nur telrise schreibt in die Datenbank. Testcontainer heißen nie `cme-*`. Keine Adressen und Kennwörter in Repo und Befehlen.
- Oberfläche, Protokoll, Commits deutsch; Commits enden mit `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Python-Tests: `tests/run.sh <name>` (ohne Netz); Abläufe: `tests/anlage/los.sh <Nr>`.

## Review Focus

1. Ein gesprochener Name oder ein Ergebnis des Dienstes, zu dem es im Kontext keine Zeile gibt (Name eines inzwischen gelöschten Anschlusses, „110“, „*98“, Unsinn): „ungültige Eingabe“, kein Anruf nach draußen (Aufgabe 2, Ablauf in Aufgabe 5).
2. Dienst aus oder hängt mitten im Anruf: Menü läuft mit Tasten weiter, Anrufer hängt nicht in Stille (Aufgabe 2 Wählplan, Ablauf in Aufgabe 5).
3. Stichwort doppelt (zwei Tasten) oder gleich dem Namen eines erreichbaren Anschlusses: Speichern abgelehnt mit klarem Text (Aufgabe 2).
4. Namen, die sich nicht sprechen lassen („Büro 2“, „Fax-Gerät“, „ABC“, „21“): werden vereinfacht oder fallen still heraus, nie ein Fehler beim Speichern (Aufgabe 2).
5. Mehrstellige Durchwahl per Taste in einem Menü mit Erkennung (Taste 2, Anschluss 21): 21 stellt durch (Aufgabe 2 nach dem Befund von Aufgabe 1, Ablauf in Aufgabe 5).

## Dateien

| Datei | Aufgabe |
|---|---|
| `sprache_dienst.py` (neu) | AEAP-Server mit Vosk |
| `Dockerfile`, `requirements.txt` | vosk, websockets, Modell |
| `tests/anlage/amt/*`, `tests/anlage/worte/*.wav` (neu) | Probelauf, gesprochene Testwörter |
| `menue.py` | Stichworte prüfen, Wortliste, Treffer, Sätze, Kontexte mit Erkennung |
| `waehlplan.py`, `vmapps.py`, `anlage_asterisk.py` | Namen, Sätze erzeugen/löschen, Dienst-Status |
| `static/menue.js` | Felder Stichworte, Schalter, Hinweis |
| `asterisk/etc*/modules.conf`, `asterisk/etc*/aeap.conf` (neu), `asterisk/entrypoint.sh` | Module, Verbindung zum Dienst |
| `docker-compose.yml`, `docker-compose.anlage.yml`, `tests/anlage/docker-compose.test.yml` | Dienst `sprache` |
| `tests/anlage/szenarien.py` | Abläufe M8 ff. |

---

### Task 1: Dienst und Probelauf (Entscheidung Weg 2 / Weg 1)

**Files:**
- Create: `sprache_dienst.py`, `tests/test_sprache_dienst.py`, `tests/anlage/worte/` (WAV 8 kHz mono 16 bit: `thomas`, `kueche`, `verkauf`, `ja`, `nein`, `bananenbrot`, je ≤ 2 s; mit Piper `de_DE-thorsten-medium` erzeugt, Stimme CC0)
- Modify: `Dockerfile`, `requirements.txt`, `tests/anlage/amt/start.sh`, `tests/anlage/amt/extensions.conf`, `tests/anlage/docker-compose.test.yml`, `tests/anlage/szenarien.py`

**Interfaces:**
- Produces: Dienst hört auf `0.0.0.0:${SPRACHE_PORT:-9091}` (WebSocket, AEAP `speech_to_text`), Start `python3 sprache_dienst.py`. Je Erkennungssitzung nimmt er per AEAP-`set` den Parameter `ziele` an: `wort:extension|wort:extension|…` (Wörter klein, Extension = Taste oder Nummer). Ergebnis: Text = Extension, Bewertung 0–1000, Grammatik `sprache`. Kein Treffer: kein Ergebnis.
- Produces (Befund, im Bericht festzuhalten): wie Asterisk den Parameter übergibt (erwartet: `Set(SPEECH_ENGINE(ziele)=…)`), welche Module nötig sind, wie Tasten zurückkommen (Grammatik, mehrere Ziffern ja/nein), ob die Ansage beim Sprechen abbricht.

- [ ] **Step 1:** Test `tests/test_sprache_dienst.py`: `ziele_lesen("thomas:21|chef:1")` → `{"thomas": "21", "chef": "1"}`, leere/kaputte Teile werden übersprungen; `bewertung(vosk_ergebnis)` → Mittel der Wort-`conf` × 1000 als int; `treffer({"thomas":"21"}, "thomas", 900)` → `("21", 900)`, unbekanntes Wort → `None`. Lauf: `tests/run.sh test_sprache_dienst` → FAIL.
- [ ] **Step 2:** `sprache_dienst.py` mit diesen Funktionen und dem AEAP-Server (Protokoll nach Asterisk-Doku/Quelltext `res_speech_aeap.c`: JSON-Anfragen `setup`/`get`/`set`, Ton als Binärframes). Vosk-Recognizer je Sitzung mit Grammatik = Wörter aus `ziele` plus `[unk]`; Ton in der vom `setup` genannten Rate an Vosk (Modell 16 kHz, 8 kHz umrechnen). Erkennt Vosk ein Endergebnis, Ergebnis an Asterisk; Protokollzeile `Sprache: Wort <w> Bewertung <b> -> <ext>`. Test → PASS.
- [ ] **Step 3:** `Dockerfile`: `vosk-model-small-de-0.15` beim Bau nach `/opt/vosk/de` laden, SHA-256 prüfen (Wert beim ersten Laden ermitteln und fest eintragen); `requirements.txt`: `vosk`, `websockets`.
- [ ] **Step 4:** Probelauf im Amt (nicht in der Anlage-Konfiguration): `start.sh` lädt zusätzlich die AEAP-/Speech-Module, schreibt `aeap.conf` auf den Dienst; Kontext `[sprachprobe]` in `amt/extensions.conf` verbindet einen Local-Kanal, der ein Wort aus `/amt/worte` spielt, mit einer Seite, die `SpeechCreate(sprache)`, `Set(SPEECH_ENGINE(ziele)=thomas:21|kueche:22|verkauf:2|ja:1)`, `SpeechBackground(<lange Ansage>,5)` ausführt und das Ergebnis per `UserEvent` meldet. Dienst `sprache` in `docker-compose.test.yml` (Image `anlagetest-web`, `command`), `worte` ins Amt eingebunden.
- [ ] **Step 5:** Ablauf `M8` (Probe): 10 Durchläufe gemischt `thomas`/`kueche`/`verkauf` → je richtige Extension, Bewertung im Protokoll; `bananenbrot` → kein Treffer; Wort nach 1 s einer 6-s-Ansage → Ergebnis kommt vor Ende der Ansage; Tasten `2` und `21` (SendDTMF) → wie zurückgemeldet festhalten. Lauf: `tests/anlage/los.sh M8` → PASS.
- [ ] **Step 6:** Bericht: Befunde aus „Produces“. **Kriterium:** 10/10 richtig, Abbruch der Ansage, Tasten kommen an. Scheitert eines: Status BLOCKED mit Befund – der Controller entscheidet über Weg 1 (`Record` + `CURL`, Spec „Bauweg“), bevor weitergebaut wird.
- [ ] **Step 7:** Commit „Spracherkennung: Dienst mit Vosk und Probelauf“.

### Task 2: Kern in `menue.py`

**Files:**
- Modify: `menue.py`, `tests/test_menue.py`

**Interfaces:**
- Consumes: Befund aus Task 1 (Parametername, Tastenverhalten).
- Produces (`menue.py`):
  - `SICHER = 700`
  - Felder im Menü (Ergebnis von `pruefen`): `"sprache": bool`, `"namen": bool`, je Taste in `keys[k]` zusätzlich `"stichworte": list[str]` (nur wenn nicht leer). `pruefen(..., namen: dict[str, str] = {})` – `namen` = Nummer → Name der per Durchwahl erreichbaren Ziele.
  - `wort(s: str) -> str | None`: Name/Stichwort vereinfachen (klein, Umlaute behalten, Ziffern/Sonderzeichen außer Leerzeichen und Bindestrich raus, ≥ 2 Buchstaben, sonst `None`).
  - `treffer(m: dict, namen: dict[str, str]) -> dict[str, str]`: Wort → Extension (Stichworte → Taste; bei `m["namen"]` Name → Nummer, Stichworte haben Vorrang).
  - `saetze(m: dict, namen: dict[str, str]) -> dict[str, dict]`: Extension → `{"verbinden": str | None, "frage": str}` mit den Texten aus den Global Constraints.
  - `satz_datei(prefix: str, mid: int, art: str, ext: str) -> str`: `<prefix>-<mid>-<art>-<ext>` mit `*`→`stern`, `#`→`raute`, `art` ∈ `v`, `f`.
  - `kontexte(..., namen: dict[str, str] = {}, satz: Callable[[dict, str, str], str | None] = lambda m, art, ext: None)`: `satz` liefert den Pfad der Satz-Datei oder `None`, wenn sie fehlt.

- [ ] **Step 1:** Tests: `pruefen` mit Stichworten (Grenzen aus Global Constraints; doppelt über zwei Tasten → `MenueFehler` „Stichwort … doppelt“; gleich einem Namen bei `namen` an → `MenueFehler`; `sprache` aus → Stichworte bleiben gespeichert); `wort("Büro 2") == "büro"`, `wort("21") is None`, `wort("Fax-Gerät") == "fax-gerät"`; `treffer` und `saetze` an einem Beispiel mit Taste 1 = dial 21 „Max“ + Stichwort „chef“, Taste 2 = ivr + „verkauf“; Wählplan: Menü ohne `sprache` = bisherige Fixture-Ausgabe; mit `sprache`: enthält `SpeechCreate(sprache)`, `SPEECH_ENGINE(ziele)=chef:1|thomas:21|verkauf:2` (sortiert), `DIALPLAN_EXISTS(ivr-<id>,`, Rückfall `Background(` nach gescheitertem `SpeechCreate`, Nachfrage-Zweig mit `ja:1|nein:0`, keine Zeile `exten => 110` / `*98`. Lauf: `tests/run.sh test_menue` → FAIL.
- [ ] **Step 2:** Umsetzen. Ablauf im Kontext bei `sprache` (Ziffern-/Durchwahlverhalten nach Befund Task 1): `SpeechCreate` → bei `${ERROR}` Sprung auf den alten Ablauf `Background`/`WaitExten`; sonst `SpeechBackground(ansage,timeout)`; kein Ergebnis → `t`; Grammatik `dtmf` → Ziffern wie heute; sonst Ergebnis-Extension prüfen (`DIALPLAN_EXISTS`, sonst `i`); Bewertung ≥ `SICHER` → Satz `v` abspielen (falls vorhanden) und `Goto(<ext>,1)`; darunter → Satz `f` vorhanden? dann `SpeechBackground(f,timeout)` mit `ziele=ja:1|nein:0`, „ja“ oder Taste 1 → `Goto(<ext>,1)`, sonst `i`; ohne Satz `f` → `i`. `SpeechDestroy` vor jedem Verlassen. Tests → PASS, `tests/run.sh` gesamt grün.
- [ ] **Step 3:** Commit „Spracherkennung: Kern in menue.py“.

### Task 3: Betriebsarten anbinden (Namen, Sätze, Status)

**Files:**
- Modify: `waehlplan.py`, `anlage_asterisk.py`, `vmapps.py`, `tests/test_waehlplan.py`, `tests/test_anlage_asterisk.py`, `tests/test_voicemail.py` (oder die Testdatei, die heute `vmapps` prüft)

**Interfaces:**
- Consumes: Task 2 (`pruefen(namen=…)`, `treffer`, `saetze`, `satz_datei`, `kontexte(namen=, satz=)`).
- Produces: Satz-Dateien ohne CME `sounds/menue-<id>-<v|f>-<ext>.wav`, mit CME `sounds/ivr-<id>-<v|f>-<ext>.wav`; `sprache.info()` bzw. GET-Antworten tragen `"erkennung": bool` (Dienst per TCP-Verbindung zu `SPRACHE_HOST:SPRACHE_PORT` erreichbar, Zeitlimit 1 s).

- [ ] **Step 1:** Tests: ohne CME – `namen` aus Anschlüssen und Gruppen (Nummer → Name); Speichern eines Menüs mit `sprache` erzeugt Ansage und Sätze (mit `MENUE_SPRACHE_ERSATZ`), `ansage_veraltet` deckt auch fehlende/veraltete Sätze ab; Löschen entfernt alle `menue-<id>-*`; Umbenennen eines Anschlusses macht Sätze des Menüs veraltet; mit CME – `namen` aus `ctx["numbers"]()` (`name`), Sätze werden beim Speichern und bei „Ansage vorlesen“ erzeugt, Löschen entfernt `ivr-<id>-*`, Menüs ohne `sprache` erzeugen keine Sätze und unveränderten Wählplan. Lauf → FAIL.
- [ ] **Step 2:** Umsetzen; Sprachausgabe der Sätze außerhalb von Sperren wie bei der Ansage (`anlage_asterisk.ansage`), Ergebnis „erzeugt“ um die Sätze erweitern. Tests → PASS, gesamt grün.
- [ ] **Step 3:** Commit „Spracherkennung: Namen und Sätze in beiden Betriebsarten“.

### Task 4: Editor

**Files:**
- Modify: `static/menue.js` (beide Tabs), ggf. `static/anlage.js`, `static/vmapps.js` nur zum Durchreichen von `erkennung`

**Interfaces:**
- Consumes: Felder `sprache`, `namen`, `keys[k].stichworte`, `erkennung` (Task 2/3).

- [ ] **Step 1:** Umsetzen wie Spec „Wie es sich bedient“: Schalter „Spracherkennung“, „Namen erkennen“ (nur aktiv mit Spracherkennung), je Taste Feld „Stichworte“ (kommagetrennt, nur sichtbar mit Spracherkennung), Hinweis „Spracherkennung nicht erreichbar – Tasten gehen weiter.“ wenn `erkennung` falsch. `lesen(form)` liefert die Felder.
- [ ] **Step 2:** `node --check static/menue.js static/anlage.js static/vmapps.js`; Test in `tests/test_anlage_asterisk.py`, dass der Editor die Feldnamen `sprache`, `namen`, `stichworte` enthält (Quelltext-Prüfung wie beim Ansagemenü).
- [ ] **Step 3:** Commit „Spracherkennung: Editor“.

### Task 5: Verdrahtung in den Stacks und Abläufe

**Files:**
- Create: `asterisk/etc/aeap.conf`, `asterisk/etc-anlage/aeap.conf` (oder Erzeugung in `asterisk/entrypoint.sh` aus `SPRACHE_URL`)
- Modify: `asterisk/etc/modules.conf`, `asterisk/etc-anlage/modules.conf`, `asterisk/entrypoint.sh`, `docker-compose.yml`, `docker-compose.anlage.yml`, `tests/anlage/docker-compose.test.yml`, `tests/anlage/szenarien.py`, `tests/anlage/amt/extensions.conf`, `menue.py` (nur `MENUE_SPRACHE_ERSATZ`)

**Interfaces:**
- Consumes: Module und Parameter aus dem Befund von Task 1; alles aus Task 2–4.
- Produces: Dienst `sprache` in beiden Stacks (Image telrise, `command: python3 sprache_dienst.py`, CPU wie Global Constraints, `restart: unless-stopped`, Container-Name `telrise-sprache` nur im CME-Stack); Asterisk erreicht ihn über `SPRACHE_URL` (Vorgabe passend zum jeweiligen Netz).
- `MENUE_SPRACHE_ERSATZ`: Wert = Sekunden Stille (`"1"` wie bisher); Testanlage `"4"`, damit Sprechen während der Ansage prüfbar ist.

- [ ] **Step 1:** Verdrahten; `los.sh` meldet keine fehlenden Funktionen.
- [ ] **Step 2:** Amt: Kontext `[tippen]` spielt optional `WORT` aus `/amt/worte` (vor oder statt Tasten). Helfer `amt_sagt(wort, nummer=NR1)` in `szenarien.py`.
- [ ] **Step 3:** Abläufe (Nummern nach M8): Stichwort → Taste (verkauf → Untermenü); Name → Anschluss klingelt (thomas → 21); Wort während der Ansage bricht sie ab (Zeit bis Klingeln < Ansagelänge); unbekanntes Wort → ungültig, Wiederholung, kein Anruf am Amt; Nachfrage: Schwelle im Test über Umgebungsvariable `MENUE_SICHER` (nur wenn gesetzt, sonst `SICHER`) auf 1001 → Frage, „ja“ → durchgestellt; Taste und Durchwahl `21` gehen in Menü mit Erkennung; Dienst gestoppt (`docker stop`) → Menü mit Taste geht, kein Hängen; Name eines gelöschten Anschlusses → ungültig. Lauf: `tests/anlage/los.sh M1 … M<letzte>` → alle PASS, dann `tests/anlage/los.sh` gesamt → alle PASS.
- [ ] **Step 4:** Commit „Spracherkennung: Stacks und Abläufe“.

### Task 6: Dokumentation

**Files:**
- Modify: `CLAUDE.md` (Tabelle Aufbau, Abschnitt „Betrieb ohne CME“/Ansagemenü, Anzahl Abläufe, CPU-Vorrang), Create: `docs/superpowers/specs/2026-12-15-spracherkennung-menue-bericht.md`

- [ ] **Step 1:** Bericht: Befunde des Probelaufs, was geprüft ist (Zahlen aus den Läufen), was nicht (echte Leitung, CME-Anlage, echte Piper-Stimme, Schwelle an echten Anrufen), bekannte Grenzen. CLAUDE.md knapp im Stil der Datei.
- [ ] **Step 2:** Commit „Spracherkennung: Dokumentation und Bericht“.
