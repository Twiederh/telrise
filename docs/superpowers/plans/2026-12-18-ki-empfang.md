# KI-Empfang Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ein KI-Assistent nimmt Anrufe auf Rufnummern mit dem Ziel „KI-Empfang“ an, fragt nach Max oder Petra,
stellt an die Tischtelefone durch, leitet mit Ankündigung an die App weiter oder schickt ins Postfach.

**Architecture:** Asterisk übergibt den Anruf per `Stasis(ki-empfang)` an telrise (`ki_empfang.py`, ARI). telrise
entscheidet Liste/Nacht/Verfügbarkeit selbst, verbindet den Ton per External Media (RTP μ-law) mit dem Dienst
`ki-agent` (Pipecat, WebSocket im Twilio-Format) und führt dessen Werkzeuge aus. Durchstellen läuft per ARI `continue`
in einen festen Wählplan-Kontext mit normalem `Dial`, Kamailio wählt per Kopfzeile `X-Telrise-Nur` nur Tischtelefone oder
nur Apps.

**Tech Stack:** Python 3.12 (telrise, `websockets`, `requests`), Asterisk 20.6 ARI + `chan_rtp`, Kamailio, Pipecat
(`pipecat-ai[openai,google]`), Piper (vorhanden über `menue.Sprache`).

**Spec:** `docs/superpowers/specs/2026-12-18-ki-empfang-design.md`

## Global Constraints

- Nur `ANLAGE=asterisk`. Mit `ANLAGE=cme` bleiben `kamailio.cfg` (Fixture `tests/daten/kamailio-vorher.cfg`), Wählplan
  von `vmapps.py`, `/client/v1/info` und alle Routen Zeichen für Zeichen gleich; `/api/ki` gibt es dort nicht.
- Eine Anlage ohne Rufnummer mit Ziel KI-Empfang erzeugt denselben Wählplan (generierter Teil) wie vorher.
- Ein Anruf ohne `X-Telrise-Nur` klingelt genau wie vorher.
- Kein Inhalt im Protokoll: kein Ton, kein Anliegen, keine Anrufernamen, keine Ansagetexte, keine Schlüssel. Erlaubt:
  Call-ID (gekürzt), Ablaufschritt, Person (Max/Petra), Dauer.
- Keine Aufnahme und kein Aufzeichnungshinweis auf Rufnummern mit Ziel KI-Empfang, auch nicht nach dem Durchstellen
  (`__KEINE_AUFNAHME=1` vor `[aufzeichnen]`).
- Über den KI-Empfang nie nach draußen, nie 110/112, `*98`, Menüs, Räume, Faxnummern: gewählt wird nur
  `PJSIP/<Anschluss einer Person>@kamailio`.
- API-Schlüssel und Home-Assistant-Token verschlüsselt mit `geheim.Geheim` (Datei wie Kalender: `ANLAGE_KEY_FILE` oder
  `<cfgdir>/anlage.key`); die API liefert nur `"gesetzt": true/false`.
- Höchstdauer Gespräch mit dem Assistenten 300 s, höchstens 2 gleichzeitig (einstellbar 1–5), Agent muss in 3 s
  bereit sein, Klingeln an Geräten 30 s, Bestätigung der Ankündigung 10 s.
- Keine E-Mail-Adressen und Passwörter in Code, Tests, Commits. `.github/workflows` nicht anfassen. Kein neues Image.
- Neue UI als eigener Tab „KI-Empfang“, nicht als Karte in einem bestehenden Tab.
- Commit-Messages deutsch, Arbeit auf Branch `ki-empfang` (Worktree), nicht pushen vor dem Abschlusstest.

## Review Focus

1. Anrufer legt auf, während der Assistent spricht oder während Geräte klingeln → Sitzung zu, WebSocket zu, External
   Media weg, Ansage-WAV gelöscht, Zähler „gleichzeitig“ wieder frei (Task 6: `test_auflegen_raeumt_auf`).
2. Anrufer mit unterdrückter Nummer (`anonymous`, leer) → nie Treffer auf der Liste, normaler Ablauf
   (Task 1: `test_anonym_nie_auf_liste`).
3. Modell nennt eine Person anders („thomas “, „Herr Muster“, „Petra W.“) oder eine dritte → nur Name ohne
   Groß/Klein und Leerzeichen zählt, sonst `ok:false, grund:"unbekannte_person"` (Task 6: `test_person_unscharf`).
4. Nacht über Mitternacht, Wechsel Fr→Sa und So→Mo, Zeitumstellung (Task 1: `test_nacht_*`).
5. Anschluss einer Person wird gelöscht oder umnummeriert, während der KI-Empfang an ist → „Wird noch benutzt:
   KI-Empfang (Max)“ (Task 3: `test_anschluss_loeschen_ki`).

---

## Dateien

| Datei | Zweck |
|---|---|
| `ki_regeln.py` (neu) | reine Logik: Einstellung prüfen, Liste, Nacht, verfügbar; ohne Netz |
| `ki_einstellung.py` (neu) | DB-Dokument `ki-empfang`, Geheimnisse, Home Assistant, Ansage-WAVs, `/api/ki`, `static/ki.js` |
| `ari.py` (neu) | schlanker ARI-Client (REST + Ereignis-WebSocket), wiederverwendbar für den KI-Anschluss |
| `ki_bruecke.py` (neu) | External Media (RTP μ-law) ⇄ WebSocket im Twilio-Format |
| `ki_empfang.py` (neu) | Ablauf je Anruf, Werkzeuge, Grenzen, Rückfall; Faden in telrise |
| `ki_agent.py` (neu) | Dienst `ki-agent`: Pipecat mit OpenAI Realtime / Gemini Live |
| `waehlplan.py`, `anlage_asterisk.py`, `modul.py`, `agent.py` | Ziel `ki`, Kontext `[kiziel]`, Modul `ki` |
| `asterisk/etc-anlage/extensions.conf`, `modules.conf`, `http.conf`, `asterisk/entrypoint.sh` | ARI, feste Kontexte `[ki-empfang]`, `[ki-weiter]`, `[ki-geraet]`, `[ki-ansage]` |
| `kamailio/kamailio.cfg.template` | `X-Telrise-Nur` (nur `WITH_ASTERISK`) |
| `docker-compose.anlage.yml`, `installation/docker-compose.yml`, `tests/anlage/docker-compose.test.yml`, `requirements.txt` | Dienst `ki-agent`, `ARI_PASS`, `ARI_URL`, `KI_AGENT_URL` |
| `static/anlage.html`, `static/ki.js` | Tab „KI-Empfang“ |
| `tests/test_ki_regeln.py`, `tests/test_ki_einstellung.py`, `tests/test_ki_bruecke.py`, `tests/test_ki_empfang.py`, `tests/test_ki_agent.py`, `tests/test_waehlplan*.py` | Unit-Tests |
| `tests/anlage/ki/attrappe.py`, `tests/anlage/szenarien.py` | Agent- und HA-Attrappe, Abläufe KE1–KE10 |

---

### Task 1: Entscheidungslogik `ki_regeln.py`

**Files:**
- Create: `ki_regeln.py`, `tests/test_ki_regeln.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class Entscheidung: art: str  # "liste"|"nacht"|"normal"; person: str | None; ziel: str | None  # "zu_hause"|"handy"|None`
  - `entscheiden(e: dict, von: str, jetzt: datetime) -> Entscheidung`
  - `ist_nacht(nacht: dict, jetzt: datetime) -> bool`
  - `verfuegbar(zustand: str, zu_hause: bool | None) -> bool`
  - `person(e: dict, name: str) -> dict | None` (Name ohne Groß/Klein, getrimmt)
  - `pruefen(b: dict, anschluesse: set[str]) -> dict` (normalisierte Einstellung, `ValueError` mit deutschem Text)
  - Konstante `NICHT_VERFUEGBAR = {"termin", "spricht", "klingelt", "gehalten"}`

Einstellung (DB-Dokument `ki-empfang`, Felder fest):
```
{"an": false, "modell": "openai", "modell_id": "", "stimme": "",
 "personen": [{"name": "Max", "anschluss": "21", "entitaet": "person.thomas", "ankuendigen": true}],
 "liste": [{"nummer": "+491701234567", "name": "Mutti", "person": "Max", "ziel": "handy", "nachts": false}],
 "nacht": {"an": false, "werktag": ["22:00", "07:00"], "wochenende": ["23:00", "08:00"]},
 "anweisung": "", "begruessung": "", "rueckfall_person": "Max", "gleichzeitig": 2}
```
Nachtregel: Zeit `t` an Tag `D` ist Nacht, wenn `t >= start(Typ(D))` oder `t < ende(Typ(D))`; Typ = `wochenende` für
Sa/So, sonst `werktag`. Zeiten in `Europe/Berlin`. Feiertage zählen nicht.

- [ ] **Step 1: Tests schreiben**

```python
B = ZoneInfo("Europe/Berlin")
E = {...}  # Einstellung oben, nacht an, Personen Max 21 und Petra 22
def t(s): return datetime.fromisoformat(s).replace(tzinfo=B)

def test_nacht_werktag_abend():      assert ist_nacht(E["nacht"], t("2026-12-17 22:00"))      # Do
def test_nacht_werktag_tag():        assert not ist_nacht(E["nacht"], t("2026-12-17 21:59"))
def test_nacht_freitag_spaet():      assert ist_nacht(E["nacht"], t("2026-12-18 23:30"))      # Fr = Werktag
def test_nacht_samstag_morgen():     assert ist_nacht(E["nacht"], t("2026-12-19 07:30"))      # Sa bis 08:00
def test_nacht_montag_morgen():      assert not ist_nacht(E["nacht"], t("2026-12-21 07:30"))  # Mo bis 07:00
def test_nacht_zeitumstellung():     assert ist_nacht(E["nacht"], t("2026-03-29 02:30"))      # So, Sprung
def test_nacht_aus():                assert not ist_nacht({**E["nacht"], "an": False}, t("2026-12-17 23:00"))

def test_liste_tags():
    assert entscheiden(E, "01701234567", t("2026-12-17 12:00")) == Entscheidung("liste", "Max", "handy")
def test_liste_nachts_ohne_haken():
    assert entscheiden(E, "+491701234567", t("2026-12-17 23:00")).art == "nacht"
def test_liste_nachts_mit_haken():
    e = {**E, "liste": [{**E["liste"][0], "nachts": True}]}
    assert entscheiden(e, "+491701234567", t("2026-12-17 23:00")).art == "liste"
def test_anonym_nie_auf_liste():
    e = {**E, "liste": [{**E["liste"][0], "nummer": "anonymous"}]}
    for von in ("anonymous", "", "unknown"):
        assert entscheiden(e, von, t("2026-12-17 12:00")).art == "normal"
def test_verfuegbar():
    assert verfuegbar("frei", True) and verfuegbar("unbekannt", True) and verfuegbar("frei", None)
    assert not any(verfuegbar(z, True) for z in NICHT_VERFUEGBAR)
    assert not verfuegbar("frei", False)
def test_person_unscharf():
    assert person(E, " thomas ")["anschluss"] == "21"
    assert person(E, "Max W.") is None and person(E, "Herr Muster") is None
def test_pruefen_fehler():
    for b, text in [({**E, "personen": [{**E["personen"][0], "anschluss": "99"}]}, "Anschluss 99 gibt es nicht"),
                    ({**E, "liste": [{**E["liste"][0], "person": "Klaus"}]}, "Person Klaus"),
                    ({**E, "liste": [{**E["liste"][0], "ziel": "draussen"}]}, "Ziel"),
                    ({**E, "nacht": {**E["nacht"], "werktag": ["25:00", "07:00"]}}, "Uhrzeit"),
                    ({**E, "gleichzeitig": 9}, "1 bis 5"),
                    ({**E, "personen": E["personen"] * 2}, "doppelt")]:
        with pytest.raises(ValueError, match=text): pruefen(b, {"21", "22"})
```

- [ ] **Step 2: Laufen lassen, muss scheitern** — `tests/run.sh test_ki_regeln` → ImportError.
- [ ] **Step 3: `ki_regeln.py` umsetzen** — Nummernvergleich über `praesenz.normal()` (letzte 8 Ziffern); Nummern ohne
  mindestens 6 Ziffern treffen nie. `pruefen` lehnt ab: Namen leer/doppelt/über 30 Zeichen, Anschluss nicht in
  `anschluesse`, Liste > 200, Nummer nicht E.164 oder national, Ziel ∉ {`zu_hause`, `handy`}, Uhrzeit nicht `HH:MM`,
  `modell` ∉ {`openai`, `gemini`}, `anweisung`/`begruessung` > 4000 Zeichen, `rueckfall_person` keine Person.
- [ ] **Step 4: `tests/run.sh test_ki_regeln` → alle grün.**
- [ ] **Step 5: Commit** `git commit -m "KI-Empfang: Entscheidungslogik"`

---

### Task 2: Einstellung, Home Assistant, Ansagen, `/api/ki`

**Files:**
- Create: `ki_einstellung.py`, `tests/test_ki_einstellung.py`
- Modify: `anlage_asterisk.py` (Aufruf `ki_einstellung.register(app, an, cfgdir)` neben `fax_anlage.register`)

**Interfaces:**
- Consumes: `ki_regeln.pruefen`, `geheim.Geheim`, `an.sprache.vorlesen(text, voice, speed) -> bytes`, `an.numbers()`
- Produces:
  - `class KiEinstellung(db, geheim: Geheim, sounds: Path)` mit
    `lesen() -> dict` (ohne Geheimnisse), `schreiben(b: dict, anschluesse: set[str]) -> dict`,
    `schluessel(modell: str) -> str | None`, `ha() -> tuple[str, str] | None` (URL, Token),
    `ansagen_schreiben(sprache) -> None`
  - `zu_hause(url: str, token: str, entitaet: str, timeout: float = 2.0) -> bool | None` — `GET {url}/api/states/{entitaet}`
    mit `Authorization: Bearer`; `state == "home"` → True, anderer Zustand → False, Fehler/Zeitüberschreitung → None.
    Nur `http(s)://`, keine Umleitungen.
  - Routen: `GET/PUT /api/ki`, `POST /api/ki/pruefen` (Agent erreichbar, Schlüssel gesetzt, HA je Person),
    `GET /static/ki.js`. Alle mit Modul `ki` aus → 404.
  - Ansage-Dateien im Volume `config` unter `sounds/`: `ki-rueckfall.wav` („Bitte hinterlassen Sie eine Nachricht.“),
    `ki-verbinde-<anschluss>.wav` („Einen Moment, ich verbinde mit <Name>.“), Stimme wie die Aufzeichnungsansage.

Geheimnisse im PUT: `schluessel_openai`, `schluessel_gemini`, `ha_token`; leer = unverändert, `null` = löschen. Im
Dokument verschlüsselt (Base64 von `Geheim.zu`), im GET als `{"schluessel_openai": {"gesetzt": true}, ...}`.

- [ ] **Step 1: Tests schreiben** — `test_geheimnis_nie_im_get` (PUT mit Schlüssel `sk-test`, GET-Text enthält ihn
  nicht, `gesetzt` true), `test_leer_unveraendert`, `test_null_loescht`, `test_pruefen_400` (deutscher Text aus
  `ki_regeln` in `{"error"}`), `test_zu_hause` (Fake-HTTP-Server: `home`→True, `not_home`→False, 500→None,
  Zeitlimit→None, 302→None), `test_ansagen_geschrieben` (mit `MENUE_SPRACHE_ERSATZ=1`: beide Dateien da, alte
  `ki-verbinde-*` eines entfernten Anschlusses gelöscht), `test_modul_aus_404`.
- [ ] **Step 2: `tests/run.sh test_ki_einstellung` → scheitert.**
- [ ] **Step 3: Umsetzen.** Schreiben ruft `ansagen_schreiben` nach dem Speichern; scheitert Piper, bleibt die
  Einstellung gespeichert, Antwort 200 mit `"ansage_fehler": "<Text>"`.
- [ ] **Step 4: Tests grün.**
- [ ] **Step 5: Commit** `"KI-Empfang: Einstellung und Home Assistant"`

---

### Task 3: Ziel „KI-Empfang“ und Modul `ki`

**Files:**
- Modify: `anlage_asterisk.py` (`_rufnummer`, Löschen/Umnummerieren eines Anschlusses), `waehlplan.py`, `modul.py`,
  `agent.py` (`MODULE["ki"] = "ki-agent"`, `DIENSTE` um `ki-agent`), `asterisk/etc-anlage/extensions.conf` (nur die
  `[kiziel]`-Zeile in `herein`)
- Test: `tests/test_waehlplan.py` (bzw. die vorhandene Datei für `erzeugen`), `tests/test_anlage_asterisk.py`,
  `tests/test_modul.py`, `tests/test_agent.py`

**Interfaces:**
- Produces: Rufnummer-Ziel `"ki"` (Person wird gefragt) oder `"ki:<anschluss>"` (Vorauswahl, Phase 2).
  `waehlplan.Daten.ki: bool = False` (KI-Empfang an). Wählplan:
  - `[eigene]`: `exten => <e164>,1,Goto(ki-empfang,s,1)` bzw. mit Vorauswahl
    `exten => <e164>,1,Set(__KI_PERSON=<anschluss>)` + `same => n,Goto(ki-empfang,s,1)`
  - `[kiziel]` mit `exten => <e164>,1,Return()` je Rufnummer mit KI-Ziel (nur wenn es eine gibt)
  - statisch in `herein` direkt nach der Fax-Zeile:
    `same => n,ExecIf(${DIALPLAN_EXISTS(kiziel,${NUMMER},1)}?Set(__KEINE_AUFNAHME=1))`
  - Modul `ki` aus oder KI-Empfang aus (`an: false`): Rufnummer mit KI-Ziel → `Goto(ki-empfang,s,rueckfall)`.
- Modul: `MODULE["ki"] = _modul("KI-Empfang", True, 300, 400, "Ton der Gespräche mit dem Assistenten geht an OpenAI bzw. Google")`.

- [ ] **Step 1: Tests schreiben**
  - `test_ohne_ki_gleich`: `erzeugen(Daten)` ohne KI-Ziel == Ausgabe vor der Änderung (vorhandene Fixture bzw.
    Vergleich mit `git show HEAD:waehlplan.py` über eine eingefrorene Ausgabe in `tests/daten/waehlplan-ohne-ki.conf`).
  - `test_ki_ziel`: Rufnummer `+4930274191280` → `Goto(ki-empfang,s,1)`, `[kiziel]` enthält sie.
  - `test_ki_vorauswahl`: Ziel `ki:21` → `Set(__KI_PERSON=21)`.
  - `test_ki_ziel_pruefen`: Ziel `ki:99` → 400 „Das Ziel“, Ziel `ki` bei Modul aus → 400 „Modul KI-Empfang ist aus“.
  - `test_anschluss_loeschen_ki`: Anschluss 21 ist Person „Max“ → Löschen 400 „Wird noch benutzt: KI-Empfang (Max)“; ebenso Nummer ändern.
  - `test_ki_modul_aus_nutzer`: Modul `ki` ausschalten, solange eine Rufnummer `ki` als Ziel hat → „Wird noch benutzt: Rufnummer +49…“.
  - `test_cme_unveraendert`: vorhandene CME-Fixtures weiter grün.
- [ ] **Step 2: `tests/run.sh test_waehlplan test_anlage_asterisk test_modul test_agent` → neue Tests scheitern.**
- [ ] **Step 3: Umsetzen.** `ki`-Ziele sind keine Nummern im Nummernraum (nicht in `_frei`).
- [ ] **Step 4: Tests grün, `tests/run.sh` gesamt grün.**
- [ ] **Step 5: Commit** `"KI-Empfang: Ziel für Rufnummern, Modul ki"`

---

### Task 4: Asterisk (ARI, feste Kontexte) und Kamailio (`X-Telrise-Nur`)

**Files:**
- Modify: `asterisk/etc-anlage/modules.conf`, `asterisk/etc-anlage/extensions.conf`, `asterisk/entrypoint.sh`,
  `kamailio/kamailio.cfg.template`, `docker-compose.anlage.yml`, `installation/docker-compose.yml`,
  `tests/anlage/docker-compose.test.yml`
- Create: `asterisk/etc-anlage/http.conf`
- Test: `tests/test_kamailio_cfg.py` (CME unverändert), `tests/anlage/los.sh` (`kamailio -c`)

**Interfaces:**
- Produces (Wählplan, fest):
```
[ki-empfang]
exten => s,1,Set(CHANNEL(language)=de)
 same => n,Ringing()
 same => n,Stasis(ki-empfang)          ; kehrt nur zurück, wenn telrise nicht da ist oder continue sagt
 same => n(rueckfall),Answer()
 same => n,Playback(/etc/asterisk/cme/sounds/ki-rueckfall)
 same => n(postfach),Set(POSTFACH=${IF($["${POSTFACH}" = ""]?${KI_RUECKFALL}:${POSTFACH})})
 same => n,GotoIf($["${POSTFACH}" = ""]?ende)
 same => n,VoiceMail(${POSTFACH}@default,u)
 same => n(ende),Hangup()
exten => s,n(weiter),Dial(PJSIP/${KI_NR}@kamailio,30,${KI_OPT}b(ki-geraet^s^1(${KI_NUR})))
 same => n,GotoIf($["${DIALSTATUS}" = "ANSWER"]?ende2)
 same => n,Stasis(ki-empfang,zurueck,${DIALSTATUS})
 same => n,Goto(rueckfall)
 same => n(ende2),Hangup()

[ki-geraet]                           ; Pre-Dial am Kanal zum Gerät
exten => s,1,Set(PJSIP_HEADER(add,X-Telrise-Nur)=${ARG1})
 same => n,Gosub(zum-geraet,s,1())
 same => n,Return()

[ki-ansage]                           ; Dial U(): nach dem Annehmen am Handy, vor dem Verbinden
exten => s,1,Playback(${KI_ANSAGE})
 same => n,Read(TASTE,,1,,1,10)
 same => n,ExecIf($["${TASTE}" != "1"]?Set(GOSUB_RESULT=BUSY))   ; abgelehnt: Gerät auf, Anrufer weiter mit DIALSTATUS=BUSY
 same => n,Return()
```
  `KI_NR`, `KI_NUR` (`telefone`|`apps`), `KI_OPT` (`m` bzw. `mU(ki-ansage^s^1)` für Handy), `KI_ANSAGE`,
  `KI_RUECKFALL`, `POSTFACH` setzt telrise vor `continue`. Die Marken `weiter`, `postfach`, `rueckfall` sind das
  Ziel von `continue`. „Ja“ statt Taste: in `[ki-ansage]` per `SpeechCreate(sprache)` mit Ziel `ja` wie
  `menue._hoeren`, scheitert SpeechCreate → nur Taste.
- Asterisk-Module: `res_ari res_ari_channels res_ari_bridges res_ari_events res_ari_playbacks res_ari_recordings
  res_stasis res_stasis_answer res_stasis_playback res_stasis_snoop chan_rtp bridge_simple bridge_native_rtp res_http_websocket`
  (manche schon geladen). `http.conf`: `enabled=yes`, `bindaddr=0.0.0.0`, `bindport=8088` (Docker-Netz, nicht
  veröffentlicht). Entrypoint schreibt `ari.conf` (`[cme]`, `type=user`, `read_only=no`, `password=${ARI_PASS}`,
  0640) wie `aeap.conf`; ohne `ARI_PASS` kein Benutzer (Stasis scheitert → Rückfall).
- Kamailio (`#!ifdef WITH_ASTERISK`): Anfrage von Asterisk (`$si` = `CME_IP`) mit `X-Telrise-Nur` → `$sht(kinur=>$ci)`
  (`telefone`|`apps`, sonst ignoriert; htable `kinur`, 300 s), Kopfzeile entfernen. `branch_route[TO_APP]`:
  `kinur=telefone` und App (`$ru =~ "pn-provider=|telrise-srtp=1"`) → `drop`; `kinur=apps` und keine App → `drop`.
  Apps bekommen wie sonst Push und tsilo. Kein Zweig übrig → 480 wie beim Hinweis-Anruf. `GERAET_HDR` entfernt
  `X-Telrise-Nur`.
- Compose: web bekommt `ARI_URL=http://<asterisk>:8088`, `ARI_PASS`, `KI_AGENT_URL=ws://ki-agent:9092`,
  `KI_RTP_HOST` (Adresse von web im Docker-Netz), asterisk bekommt `ARI_PASS`. `install.sh` erzeugt `ARI_PASS` wie
  `AGENT_TOKEN`. Dienst `ki-agent` (Image telrise, `command: ["python3", "ki_agent.py"]`, Healthcheck aus,
  `cpu_shares: 512`, im Anlagen-Stack immer, in der Installation `profiles: ["ki"]`).

- [ ] **Step 1:** `tests/test_kamailio_cfg.py` und CME-Fixture laufen lassen → grün vor der Änderung (Ausgangslage).
- [ ] **Step 2: Umsetzen** (Kontexte, Module, http.conf, Entrypoint, Kamailio, Compose).
- [ ] **Step 3:** `tests/run.sh test_kamailio_cfg test_install_compose test_install_sh` → grün; CME-Ausgabe unverändert.
- [ ] **Step 4:** `tests/anlage/los.sh S1 S4 A1` → grün (Prüfung `kamailio -c` und fehlende Module im Protokoll inklusive).
- [ ] **Step 5: Commit** `"KI-Empfang: ARI, feste Kontexte, X-Telrise-Nur"`

---

### Task 5: ARI-Client und Ton-Brücke

**Files:**
- Create: `ari.py`, `ki_bruecke.py`, `tests/test_ki_bruecke.py`

**Interfaces:**
- Produces:
  - `class Ari(url: str, benutzer: str, kennwort: str, app: str)`:
    `ereignisse(rueckruf: Callable[[dict], None]) -> None` (Faden, WebSocket `…/ari/events?app=<app>`, Wiederverbinden
    alle 5 s, meldet `{"type": "TelriseVerbindungVerloren"}`), `post(pfad, **params) -> dict`, `delete(pfad) -> None`,
    `answer(kanal)`, `hangup(kanal)`, `continue_(kanal, kontext, marke, variablen: dict)`,
    `variable(kanal, name, wert)`, `bridge() -> str`, `bridge_add(bridge, kanal)`, `external_media(host_port) -> dict`
    (Format `ulaw`, `encapsulation=rtp`, `transport=udp`, `direction=both`), `moh(kanal, an: bool)`.
  - `class Bruecke(rtp_host: str, ports: range, agent_url: str)`:
    `starten(parameter: dict, konfig: dict) -> None` (WebSocket auf, `connected`, `start` mit `streamSid`,
    `callSid`, `customParameters`, dann `{"event":"telrise.konfig", ...}`), `ton_an(host_port: str) -> None`,
    `ton_aus() -> None` (External Media weg, WebSocket bleibt), `senden(nachricht: dict)`,
    `werkzeug: Callable[[dict], None]` (für `telrise.werkzeug`), `beendet: Callable[[str], None]`, `stoppen() -> None`
    (`stop`, schließen, Port frei). `bereit` (Event) sobald der Agent nach `start` die erste Nachricht schickt oder
    `{"event":"telrise.bereit"}`.
- RTP: ein UDP-Socket je Sitzung aus `KI_RTP_PORTS` (Standard `41000-41019`, nur Docker-Netz). Eingehend: 12-Byte-Kopf
  ab, Nutzlast Base64 → `media` (`track: inbound`, `chunk`, `timestamp`). Ausgehend: Agent-`media` in 160-Byte-Stücke,
  Takt 20 ms, eigene SSRC/Folgenummer/Zeitstempel, Ziel = Absender des ersten eingehenden Pakets. `clear` leert die
  Warteschlange, `mark` kommt zurück, sobald alle Stücke davor gesendet sind. Puffer höchstens 10 s.

- [ ] **Step 1: Tests schreiben** (Fake-Agent mit `websockets.serve`, Fake-Asterisk = UDP-Socket):
  `test_start_und_konfig` (Reihenfolge `connected`, `start`, `telrise.konfig`; Schlüssel nur in `telrise.konfig`),
  `test_rtp_zu_media` (3 RTP-Pakete → 3 `media` mit richtiger Nutzlast), `test_media_zu_rtp_takt` (480 Byte →
  3 Pakete, Abstand ≥ 18 ms, fortlaufende Folgenummer), `test_clear`, `test_mark_nach_ton`,
  `test_dtmf_und_fremde_pakete_egal` (RTP mit Payload-Typ 101 und Müll-Paket → kein Absturz, nichts gesendet),
  `test_ton_aus_ton_an` (WebSocket bleibt offen, neue Zieladresse gilt), `test_port_frei_nach_stoppen`,
  `test_agent_weg` (Agent schließt → `beendet("agent")`).
- [ ] **Step 2: `tests/run.sh test_ki_bruecke` → scheitert.**
- [ ] **Step 3: Umsetzen** (asyncio-Schleife je Sitzung in einem Faden; `websockets` ist schon Abhängigkeit).
- [ ] **Step 4: Tests grün.**
- [ ] **Step 5: Commit** `"KI-Empfang: ARI-Client und Ton-Brücke"`

---

### Task 6: Ablauf `ki_empfang.py`

**Files:**
- Create: `ki_empfang.py`, `tests/test_ki_empfang.py`
- Modify: `anlage_asterisk.py` (Start nach `an.halten.start()`, nur mit `ARI_URL` und Modul `ki` an)

**Interfaces:**
- Consumes: `ki_regeln.*` (Task 1), `KiEinstellung`, `zu_hause` (Task 2), `Ari`, `Bruecke` (Task 5),
  `app.config["PRAESENZ"].zustand(nr)[0]`, Postfächer aus `waehlplan._postfaecher` bzw. `an`.
- Produces: `class KiEmpfang(ari: Ari, einstellung: KiEinstellung, praesenz, postfach: Callable[[str], str | None],
  bruecke: Callable[[], Bruecke], uhr: Callable[[], datetime])` mit `start()`, `ereignis(e: dict)`,
  `werkzeug(sitzung, nachricht: dict) -> dict`, `aktiv() -> int`.

Ablauf je `StasisStart` (args leer):
1. `aktiv() >= gleichzeitig` oder `an` false → `continue_(…, "rueckfall")`.
2. `entscheiden(e, CALLERID(num), uhr())`. `liste`: `answer`, `Playback ki-verbinde-<anschluss>`, `continue_` nach
   `weiter` mit `KI_NR`, `KI_NUR` (`telefone`/`apps`), `KI_OPT` (`m` für Handy), `POSTFACH` der Person. Kein Agent.
3. sonst: Bruecke starten (`customParameters`: `modus` `normal`|`nacht`, `from`, `fromName` aus dem Telefonbuch,
   `person` = Name aus `KI_PERSON`, `personen` = Namen kommagetrennt; `telrise.konfig`: `modell`, `modell_id`, `stimme`,
   `schluessel`, `anweisung`, `begruessung`), höchstens 3 s auf `bereit`, sonst Rückfall. Dann `answer`, Bridge
   (caller + External Media), Zeitgeber 300 s.
4. `StasisStart` mit args `zurueck,<DIALSTATUS>`: gleiche Sitzung (über Kanal-ID), `ton_an` mit neuer External
   Media, offenes Werkzeug bekommt `{"ok": false, "grund": …}`: `BUSY` (auch Ablehnen in `[ki-ansage]`) →
   `abgelehnt`, `NOANSWER`, `CHANUNAVAIL`, `CONGESTION` → `nicht_angenommen`.
5. `StasisEnd`/`ChannelDestroyed` des Anrufers → aufräumen (Bridge, External Media, WAV `ki-<id>.wav`, Sitzung).

Werkzeuge (Agent → `{"event":"telrise.werkzeug","id":"…","name":…,"args":{…}}`, Antwort
`{"event":"telrise.ergebnis","id":"…","ok":…,…}`):

| Name | Args | Regeln (Code, nicht Modell) | Ergebnis |
|---|---|---|---|
| `verfuegbar` | `person` | Modus `nacht` → `ok:false, grund:"nacht"` | `{"ok":true,"verfuegbar":bool}`; merkt sich `nicht_verfuegbar[person]` |
| `zu_hause` | `person` | nur wenn `verfuegbar` jetzt erneut true | Brücke `ton_aus`, `continue_` nach `weiter` mit `KI_NUR=telefone`; Ergebnis erst bei Rückkehr |
| `handy` | `person`, `ansage` (≤ 200 Zeichen) | nur nach `verfuegbar=false` oder gescheitertem `zu_hause` derselben Person | Ankündigen an: `KI_ANSAGE` = WAV aus „Anruf von <ansage>. Annehmen mit 1 oder ja.“; `KI_NUR=apps`, `KI_OPT=m` bzw. `mU(ki-ansage^s^1)` |
| `nachricht` | `person` | immer erlaubt | `continue_` nach `postfach` mit `POSTFACH`; Person ohne Postfach → `ok:false, grund:"kein_postfach"` |

Unbekannte Person → `ok:false, grund:"unbekannte_person"`; unbekanntes Werkzeug → `grund:"unbekannt"`; gleichzeitig
zweites Werkzeug, während eins läuft → `grund:"beschaeftigt"`. Zeitgeber 300 s → `nachricht` für die zuletzt
genannte gültige Person, sonst Rückfall. Agent bricht ab → wie Zeitgeber.

Protokoll je Schritt: `KI-Empfang <Call-ID[:8]>: liste Max handy` / `nacht` / `normal` / `verfuegbar Max nein` /
`zu_hause Max nicht_angenommen` / `handy Petra angenommen` / `nachricht Max` / `rueckfall agent` / `ende 74 s`.

- [ ] **Step 1: Tests schreiben** (Fake-`Ari` zeichnet Aufrufe auf, Fake-`Bruecke`, feste Uhr, Präsenz-Attrappe):
  `test_liste_ohne_agent`, `test_nacht_modus`, `test_nacht_nur_nachricht` (`zu_hause` in `nacht` → `ok:false`),
  `test_voll_rueckfall` (3. Anruf bei `gleichzeitig=2`), `test_agent_nicht_bereit_3s`,
  `test_zu_hause_nur_wenn_verfuegbar` (Präsenz `termin` → `ok:false, grund:"nicht_verfuegbar"`, kein `continue_`),
  `test_handy_erst_nach_nein`, `test_handy_ankuendigung_variablen`, `test_zurueck_nicht_angenommen`,
  `test_person_unscharf` (Review Focus 3), `test_ha_weg_gilt_zu_hause`, `test_hoechstdauer`,
  `test_auflegen_raeumt_auf` (Review Focus 1: Auflegen während `handy` → Bridge/External Media gelöscht, WAV weg,
  `aktiv()==0`, Brücke gestoppt), `test_protokoll_ohne_inhalt` (`capsys`: weder `ansage`-Text noch `fromName` noch
  Schlüssel im Protokoll).
- [ ] **Step 2: `tests/run.sh test_ki_empfang` → scheitert.**
- [ ] **Step 3: Umsetzen.**
- [ ] **Step 4: Tests grün, `tests/run.sh` gesamt grün.**
- [ ] **Step 5: Commit** `"KI-Empfang: Ablauf und Werkzeuge"`

---

### Task 7: Dienst `ki-agent` (Pipecat)

**Files:**
- Create: `ki_agent.py`, `tests/test_ki_agent.py`
- Modify: `requirements.txt` (`pipecat-ai[openai,google]==<aktuelle Version beim Bau, fest>`), `Dockerfile` nur falls
  nötig (keine neuen Systempakete ohne Grund)

**Interfaces:**
- Consumes: Protokoll aus Task 5/6 (`start`, `telrise.konfig`, `media`, `mark`, `clear`, `stop`, `telrise.werkzeug`, `telrise.ergebnis`).
- Produces: WebSocket-Server `0.0.0.0:9092` (`KI_AGENT_PORT`); je Verbindung eine Pipecat-Pipeline
  `transport.input() → llm → transport.output()` mit `TwilioFrameSerializer`-Unterklasse `KiSerializer`
  (`auto_hang_up=False`, ohne Twilio-Zugangsdaten), die `telrise.konfig`/`telrise.ergebnis` abfängt und
  `telrise.werkzeug`/`telrise.bereit` als Transport-Nachrichten schreibt. LLM: `modell=openai` →
  `OpenAIRealtimeBetaLLMService` (bzw. aktueller Name), `gemini` → `GeminiMultimodalLiveLLMService`; Modell-ID und
  Stimme aus `telrise.konfig`, leer = Standard des Dienstes. Werkzeuge per Function Calling: `verfuegbar`, `zu_hause`,
  `handy`, `nachricht` mit JSON-Schema (`person: enum` aus `customParameters.personen`; `ansage: string, maxLength 200`).
  Ergebnis wartet bis 90 s auf `telrise.ergebnis`.
- `anweisung(params: dict, eigene: str) -> str` (reine Funktion): Standardtext, wenn `eigene` leer, plus fester
  Zusatz je Modus. Standardtext (deutsch, gekürzt im Plan, ganz in `ki_agent.STANDARD`): siezen, kurz, Begrüßung
  „Hallo, willkommen bei den Musters. Hier spricht der digitale Assistent. Wen möchten Sie sprechen?“ (bzw.
  `begruessung`), nie Gründe für Abwesenheit nennen, keine anderen Themen, nichts versprechen, bei unklarer Antwort
  einmal nachfragen, dann `nachricht`; mit `person` gesetzt nicht nach der Person fragen; Modus `nacht`: „Wir sind
  gerade nicht erreichbar. Für wen ist die Nachricht, Max oder Petra?“ und nur `nachricht`.
- Kein Protokoll von Ton, Text oder Werkzeug-Argumenten; nur `Sitzung <callSid[:8]> <modell> <Dauer>` und Fehlerklassen.

- [ ] **Step 1: Tests schreiben** (ohne Netz, ohne echtes Modell): `test_anweisung_modi` (nacht enthält
  „nur nachricht“-Regel, Vorauswahl lässt die Frage weg, eigene Anweisung ersetzt den Standardtext, Modus-Zusatz
  bleibt), `test_serializer_cme` (`telrise.ergebnis` erreicht den wartenden Werkzeug-Aufruf; `media` wird weiter als
  Audio-Frame gelesen), `test_werkzeug_schema` (enum = Personen), `test_kein_schluessel_im_log`.
- [ ] **Step 2: `tests/run.sh test_ki_agent` → scheitert.**
- [ ] **Step 3: Umsetzen.**
- [ ] **Step 4: Tests grün; `docker build` des telrise-Images geht (Testanlage-Build in Task 9 nutzt es).**
- [ ] **Step 5: Commit** `"KI-Empfang: Dienst ki-agent mit Pipecat"`

---

### Task 8: Tab „KI-Empfang“

**Files:**
- Create: `static/ki.js`
- Modify: `static/anlage.html` (Tab mit `data-modul="ki"`), `ki_einstellung.py` (`GET /static/ki.js`)

**Interfaces:**
- Consumes: `GET/PUT /api/ki`, `POST /api/ki/pruefen` (Task 2).
- Produces: Tab mit Abschnitten: Ein/aus und Modell (OpenAI/Gemini, Modell-ID, Stimme, Schlüssel je Anbieter mit
  „gesetzt“/„ändern“/„löschen“), Home Assistant (URL, Token), Personen (Name, Anschluss aus Liste, Entität,
  Ankündigen), Liste der Nummern (Nummer, Name, Person, Ziel, auch nachts), Nacht (Schalter, Werktag von–bis,
  Wochenende von–bis), Begrüßung/Anweisung (leer = Standardtext, als Platzhalter gezeigt), Rückfall-Person,
  Gleichzeitig, Knopf „Verbindung prüfen“. Hinweistext fest: „Der Ton der Gespräche mit dem Assistenten geht an
  OpenAI bzw. Google. Anrufe auf diese Rufnummern werden nicht aufgezeichnet.“ Ziel „KI-Empfang“ und
  „KI-Empfang (<Person>)“ in der Zielauswahl der Rufnummern im Tab Anlage (`static/anlage.js`).

- [ ] **Step 1:** Testanlage hochfahren (`BLEIBT=1 tests/anlage/los.sh S1`), Tab im Browser öffnen.
- [ ] **Step 2: Umsetzen.**
- [ ] **Step 3: Im Browser prüfen:** Speichern mit Fehler zeigt den deutschen Text; Schlüssel erscheint nach
  Speichern nur als „gesetzt“; Rufnummer bekommt Ziel KI-Empfang; Modul aus → Tab weg.
- [ ] **Step 4: Commit** `"KI-Empfang: Tab"`

---

### Task 9: Testanlage KE1–KE10

**Files:**
- Create: `tests/anlage/ki/attrappe.py`
- Modify: `tests/anlage/docker-compose.test.yml` (Dienst `ki` .34: Agent-Attrappe WS 9092, HA-Attrappe HTTP 8123,
  Steuerung HTTP 8097), `tests/anlage/einrichten.py`, `tests/anlage/szenarien.py`, `tests/anlage/los.sh` (KE in die
  Liste des vollen Laufs)

**Interfaces:**
- Attrappe Agent: spricht das Twilio-Format, schickt nach `start` `telrise.bereit`, spielt einen festen Ton (Byte 0x5B
  wie die Jigasi-Attrappe), führt ein Skript aus `POST /skript` aus (Liste von Werkzeugaufrufen mit Wartezeiten),
  meldet empfangene Ergebnisse unter `GET /ergebnisse`; `POST /tot` → nimmt keine Verbindungen mehr an.
- Attrappe HA: `GET /api/states/<entität>` aus `POST /ha` (`{"person.thomas": "home"}`), prüft Bearer-Token.
- Testanlage setzt `KI_AGENT_URL=ws://<.34>:9092`, Personen Max = 21, Petra = 22 (vorhandene Test-Telefone mit
  je Tischtelefon und App).

Abläufe (je eine Funktion in `szenarien.py`, Präfix `ke`):
- KE1 Liste → Amt ruft KI-Nummer von der Listen-Nummer, Ziel `zu_hause`: nur Tischtelefon 21 klingelt, App nicht; kein Agent kontaktiert.
- KE2 Nacht (Uhr per `KI_JETZT` im Testbetrieb, nur mit `TELRISE_ANMELDUNG=offen`) → Skript `nachricht Max` → Postfach 21 hat eine Nachricht.
- KE3 verfügbar → `verfuegbar`, `zu_hause` → Tischtelefon nimmt an, Ton beidseitig, App klingelte nie; gleichzeitiger normaler Anruf auf 21 erreicht die App.
- KE4 nicht verfügbar (HA `not_home`) → `handy` mit Ankündigung → App nimmt an, schickt DTMF 1 → verbunden, Ton beidseitig; Tischtelefon klingelte nie.
- KE5 wie KE4, App drückt nichts → nach 10 s zurück, Agent bekommt `abgelehnt`, dann `nachricht` → Postfach.
- KE6 Agent tot → Rückfall-Ansage, Postfach der Rückfall-Person, Anruf nicht in Stille (Ton innerhalb von 5 s).
- KE7 aufgezeichnete Leitung mit Ansage → keine Ansage „wird aufgezeichnet“, keine Aufnahme (wie F1).
- KE8 Skript `zu_hause` ohne vorheriges `verfuegbar`, Präsenz `termin` (Kalender-Attrappe wie B6) → `ok:false`, nichts klingelt; `handy` mit `person: "Klaus"` → `unbekannte_person`; nichts beim Amt.
- KE9 Gerät schickt INVITE mit `X-Telrise-Nur: telefone` an 21 → App klingelt trotzdem (Kopfzeile wirkungslos).
- KE10 über den KI-Empfang verbundenes Gespräch (KE3) halten und per `*8` von der App holen.

- [ ] **Step 1: Attrappe und Abläufe schreiben.**
- [ ] **Step 2:** `tests/anlage/los.sh KE1 … KE10` → anfangs rot bis alles läuft, dann grün.
- [ ] **Step 3:** Voller Lauf `tests/anlage/los.sh` (alle Abläufe plus `OHNE_EXT=1`, `OHNE_STANDORTE=1`) → grün;
  `tests/run.sh` gesamt grün; `tests/installation/los.sh` grün (Modul `ki` über den Agent an/aus).
- [ ] **Step 4: Commit** `"KI-Empfang: Abläufe KE1-KE10 in der Testanlage"`

---

### Task 10: Doku und Abschluss

**Files:**
- Modify: `CLAUDE.md` (Zeile in „Aufbau“, Abschnitt „KI-Empfang (18.12., …)“ unter „Betrieb ohne CME“, Testanlage
  KE1–KE10), `README.md` (Einrichtung: Schlüssel, Home-Assistant-Token, Rufnummer-Ziel)
- Create: `docs/superpowers/specs/2026-12-18-ki-empfang-bericht.md` (was gebaut, was getestet, **nicht geprüft**:
  echtes Modell, echte Leitung, echtes iPhone mit Ankündigung, Gemini, Kosten je Anruf, Latenz)

- [ ] **Step 1:** Doku schreiben, Testergebnisse mit Zahlen eintragen.
- [ ] **Step 2:** Probeanruf von Hand mit echtem Schlüssel (nur mit Max, nicht in der Testanlage): ein Anruf je
  Modell, Antwortzeit und Verständlichkeit im Bericht festhalten.
- [ ] **Step 3: Commit** `"KI-Empfang: CLAUDE.md, README, Bericht"`; Merge/Push erst nach Freigabe von Max.
