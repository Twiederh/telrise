# Domain-Regeln und Adressen ohne CME – Implementierungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Der Administrator legt fest, mit welchen fremden Domains über Adressen telefoniert werden darf; im Betrieb ohne CME gehen Adressen nach draußen und von draußen überhaupt erst.

**Architecture:** telrise speichert die Regel (DB-Dokument `domains`) und hängt sie als zusätzliche Zeilen an `sip-aliases`; `passwd2htable.py --aliases` legt sie in die htable `alias`, die Kamailio ohnehin alle 20 s neu lädt. Eine Kamailio-Route `DOMAIN_PRUEFEN` entscheidet an jedem Weg nach/von draußen. Ohne CME schickt Kamailio Anrufe an Adressen an Asterisk auf die feste Extension `adresse` (Ziel in `X-Telrise-Ziel`), Asterisk springt in den von telrise erzeugten Kontext `[von-adresse]`, der nur interne Ziele kennt.

**Tech Stack:** Python 3.12/Flask (telrise), Kamailio-Konfiguration (`kamailio.cfg.template`), Asterisk-Wählplan, Testanlage `tests/anlage/` (Docker).

**Spec:** `docs/superpowers/specs/2026-12-16-blf-chat-domains-design.md`, Abschnitt „Schritt 1“.

## Global Constraints

- Sprache: UI-Texte, Logs, Commit-Messages deutsch; Commits enden mit `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- Keine E-Mail-Adressen, keine Passwörter in Code, Tests, Commits; `.github/workflows` nicht anfassen.
- `ANLAGE=cme`: erzeugte `kamailio.cfg` ändert sich nur um `route[DOMAIN_PRUEFEN]` und deren Aufrufe; `tests/daten/kamailio-vorher.cfg` wird genau darum ergänzt. Mit Modus „alle“ kein Verhaltensunterschied.
- Modi exakt: `"alle"` (Standard), `"nur"`, `"ausser"`. DB-Dokument `domains` = `{"modus": ..., "liste": [...]}`.
- Ablehnung: SIP `403 Domain nicht erlaubt`; Protokoll nennt nur die Domain, nie den Benutzerteil; kein `route(F2B)`.
- Eigene Domains (`SIP_PUBLIC_DOMAIN`, weitere SIP-Domains `@d`, `SIP_GW_NAME`) sind immer erlaubt.
- Listeneintrag: `example.com` oder `*.example.com`; `*.x` trifft nur Unterdomains (nicht `x` selbst, nicht `fooexample.com`); Kleinschreibung, IDN als Punycode, abschließender Punkt entfernt; IPs, `*` allein und `*.<eine Ebene>` (z. B. `*.com`) abgelehnt; höchstens 200 Einträge.
- Ohne CME: kein `*9`-Kürzel, `CME_TO_EXT` und `FROM_EXT_CONF` bleiben bei 403.
- Arbeitszweig `domain-regeln` ab `main`.

## Review Focus

1. Gerät oder Gegenstelle schickt selbst `X-Telrise-Ziel`/`X-Telrise-Adresse` → Kamailio entfernt sie, bevor etwas zu Asterisk geht (Test: Task 5, Ablauf D6).
2. Groß-/Kleinschreibung und abschließender Punkt (`Fremd.TEST.`) → wird wie `fremd.test` behandelt (Test: Task 1 und 4).
3. `*.example.com` darf weder `example.com` noch `badexample.com` treffen (Test: Task 1 und Ablauf D3).
4. Modus „nur“ mit leerer Liste → alle fremden Domains gesperrt, Karte warnt deutlich (Test: Task 1 und 3).
5. Anruf von draußen über Adresse an ein Ziel, das kein interner Anschluss ist (110, `*98`, Leitungsmuster) → aufgelegt, nichts nach draußen (Test: Task 6 und Ablauf D7).

---

### Task 0: Zweig anlegen

- [ ] **Step 1:** `git switch -c domain-regeln main` und den Entwurf übernehmen: `git cherry-pick ca8d8ab` (nur die Datei des Entwurfs). Erwartet: sauberer Zweig, Entwurf vorhanden. Diesen Plan dort committen: `git add -- docs/superpowers/plans/2026-12-16-domain-regeln-adressen.md && git commit -m "Plan: Domain-Regeln und Adressen ohne CME" -- docs/superpowers/plans/2026-12-16-domain-regeln-adressen.md`. Voraussetzung: Arbeitsverzeichnis sauber (`git status` ohne Änderungen). Liegen noch nicht committete B4-Änderungen da, nicht wechseln, sondern fragen (sonst wandern sie in diesen Zweig).

---

### Task 1: Regel-Kern `domains.py`

**Files:**
- Create: `domains.py`
- Test: `tests/test_domains.py`

**Interfaces:**
- Produces:
  - `MODI = ("alle", "nur", "ausser")`
  - `normalisieren(eintrag: str) -> str` – wirft `ValueError` mit deutschem Text („Keine gültige Domain: …“).
  - `pruefen_regel(d: dict) -> dict` – validiert `{"modus", "liste"}` (Liste auch als Text mit `,;` oder Leerraum), gibt normalisierte, entdoppelte, sortierte Regel zurück; `ValueError` bei unbekanntem Modus oder > 200 Einträgen.
  - `erlaubt(regel: dict, domain: str, eigene: list[str]) -> tuple[bool, str]` – Grund: `""`, `"eigene Domain"`, `"gesperrt durch <eintrag>"`, `"nicht in der Liste"`, `"erlaubt durch <eintrag>"`.
  - `zeilen(regel: dict) -> list[str]` – für `sip-aliases`: leer bei Modus `alle`, sonst `["@m nur"|"@m ausser", "@x <eintrag>", ...]`.

- [ ] **Step 1: Tests schreiben** (`tests/test_domains.py`, Skriptstil wie die anderen Tests: Funktionen und Aufruf am Ende)

```python
import domains as D
assert D.normalisieren(" Fremd.TEST. ") == "fremd.test"
assert D.normalisieren("*.Example.com") == "*.example.com"
assert D.normalisieren("bücher.de") == "xn--bcher-kva.de"
for schlecht in ("1.2.3.4", "*", "*.com", "a b.de", "", "example", "-x.de", "x..de"):
    try: D.normalisieren(schlecht); raise SystemExit(f"angenommen: {schlecht}")
    except ValueError: pass
r = D.pruefen_regel({"modus": "ausser", "liste": "*.example.com, Spam.TEST; spam.test"})
assert r == {"modus": "ausser", "liste": ["*.example.com", "spam.test"]}
eig = ["anlage.test", "sip.anlage.test"]
assert D.erlaubt(r, "a.example.com", eig) == (False, "gesperrt durch *.example.com")
assert D.erlaubt(r, "example.com", eig)[0] is True
assert D.erlaubt(r, "badexample.com", eig)[0] is True
assert D.erlaubt(r, "SPAM.test.", eig)[0] is False
nur = D.pruefen_regel({"modus": "nur", "liste": []})
assert D.erlaubt(nur, "fremd.test", eig) == (False, "nicht in der Liste")
assert D.erlaubt(D.pruefen_regel({"modus": "ausser", "liste": ["anlage.test"]}), "anlage.test", eig) == (True, "eigene Domain")
assert D.erlaubt({"modus": "alle", "liste": []}, "x.de", eig) == (True, "")
assert D.zeilen(r) == ["@m ausser", "@x *.example.com", "@x spam.test"]
assert D.zeilen({"modus": "alle", "liste": ["a.de"]}) == []
```

- [ ] **Step 2:** `tests/run.sh test_domains` → FEHLER (Modul fehlt).
- [ ] **Step 3: `domains.py` umsetzen.** IDN über `str.encode("idna")` je Label; Muster je Label `^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$`, mindestens zwei Labels (bei `*.` mindestens zwei nach dem Stern); IP über `ipaddress.ip_address`. `erlaubt` prüft erst eigene Domains, dann exakten Eintrag, dann `*.`-Einträge für jeden echten Suffix ab dem zweiten Label.
- [ ] **Step 4:** `tests/run.sh test_domains` → ok.
- [ ] **Step 5: Commit** `git add domains.py tests/test_domains.py && git commit -m "Domain-Regeln: Kern (Normalisieren, Prüfen, Zeilen für sip-aliases)"`

---

### Task 2: Regel nach Kamailio bringen (`sip-aliases`, `passwd2htable.py`)

**Files:**
- Modify: `phoneapp.py` (`write_sip_aliases`), `kamailio/passwd2htable.py` (`aliases`)
- Test: `tests/test_domains.py` (erweitern), `tests/test_phoneapp.py` (erweitern)

**Interfaces:**
- Consumes: `domains.zeilen(regel)`, DB-Dokument `domains` (`db.get("domains", {"modus": "alle", "liste": []})`).
- Produces: htable-Schlüssel in `alias`: `@m` → `nur`|`ausser` (fehlt bei `alle`), `@x=<eintrag>` → `1`.

- [ ] **Step 1: Tests.** In `tests/test_domains.py`: `passwd2htable.aliases()` auf eine Datei mit `version:1`, `@m nur`, `@x *.example.com`, `@x fremd.test`, `@x 1.2.3.4`, `@m quatsch` → Tabelle `sip_alias` enthält `@m:0:0:nur:0`, `@x=*.example.com:0:0:1:0`, `@x=fremd.test:0:0:1:0`, aber keinen Eintrag für `1.2.3.4` und `@m` nicht `quatsch`. In `tests/test_phoneapp.py`: mit gesetztem `SIP_PUBLIC_DOMAIN` und `db["domains"] = {"modus": "nur", "liste": ["fremd.test"]}` endet `sip-aliases` mit `@m nur` und `@x fremd.test`; ohne Dokument keine `@m`-Zeile.
- [ ] **Step 2:** `tests/run.sh test_domains test_phoneapp` → FEHLER.
- [ ] **Step 3: Umsetzen.** `passwd2htable.py`: Regex `^@m (nur|ausser)$` und `^@x (\*\.)?[a-z0-9.-]{3,253}$` (zweite prüft nur Zeichen; die echte Prüfung macht telrise). `write_sip_aliases`: `lines += domains.zeilen(db.get("domains", {...}))` nach den `@d`-Zeilen, auch wenn keine Benutzer da sind. Docstring von `passwd2htable.py` um die zwei Zeilenarten ergänzen.
- [ ] **Step 4:** `tests/run.sh test_domains test_phoneapp test_callbacks test_jitsi` → alle ok.
- [ ] **Step 5: Commit** `"Domain-Regeln: über sip-aliases in die htable alias"`

---

### Task 3: API und Karte „Adressen nach draußen“

**Files:**
- Modify: `domains.py` (Registrierung), `telrise.py` (Aufruf `domains.register`), `static/anlage.html` (Script), Tab Softphone (`static/phoneapp.js`, Karte neben „Weitere SIP-Domains“)
- Create: `static/domains.js`
- Test: `tests/test_domains.py` (Flask-Testclient)

**Interfaces:**
- Consumes: `pruefen_regel`, `erlaubt`, `app.config["SIP_ALIASES"]` (schreibt neu), `app.config["SIP_DOMAINS"]` (eigene Domains, plus `SIP_GW_NAME` aus der Umgebung).
- Produces:
  - `register(app, db) -> None`
  - `GET /api/domains` → `{"ok": true, "modus", "liste", "eigene": [...], "aktiv": bool}` (`aktiv` = `SIP_PUBLIC_DOMAIN` gesetzt).
  - `PUT /api/domains` Body `{"modus", "liste"}` → speichert, ruft `SIP_ALIASES()`, Antwort wie GET; 400 mit Text bei `ValueError`.
  - `POST /api/domains/pruefen` Body `{"adresse"}` (`name@domain` oder nur Domain, gegen die **gespeicherte** Regel) → `{"ok": true, "erlaubt": bool, "grund": str}`.
  - `static/domains.js`: `window.domainKarte(container)` rendert die Karte (Skizze im Entwurf); Hinweistext „Eine Richtlinie, keine Sicherheitsgrenze: Der Absender von Anrufen aus dem Internet lässt sich fälschen.“; bei `nur` + leerer Liste Warnung „Damit ist jeder Verkehr mit fremden Domains gesperrt.“; bei `aktiv == false` Hinweis „Wirkt erst mit Zugang von außen (Zertifikat).“

- [ ] **Step 1: Tests** mit Testclient (Muster: `tests/test_module.py`): GET liefert Standard `alle`; PUT mit `{"modus": "nur", "liste": "Fremd.test"}` → 200, `liste == ["fremd.test"]`, die `sip-aliases`-Funktion wurde aufgerufen; PUT `{"modus": "egal"}` → 400; PUT 201 Einträge → 400; `pruefen` mit `x@fremd.test` → erlaubt, mit `x@andere.test` → `nicht in der Liste`; ohne Admin-Sitzung → 401/403 wie andere `/api/`-Routen.
- [ ] **Step 2:** `tests/run.sh test_domains` → FEHLER.
- [ ] **Step 3: Umsetzen.** Routen unter `/api/` wie `modul.py`; in beiden Betriebsarten registrieren. Karte im Tab Anlage (ohne CME) unter den Leitungen, im Tab Softphone (mit CME) direkt nach „Weitere SIP-Domains“.
- [ ] **Step 4:** `tests/run.sh test_domains test_module test_phoneapp` → ok; Karte im Browser gegen `TELRISE_DEMO=true` einmal ansehen (Speichern, Prüfen-Feld, Warnung bei leerem „nur“).
- [ ] **Step 5: Commit** `"Domain-Regeln: API und Karte Adressen nach draußen"`

---

### Task 4: Kamailio prüft die Regel (beide Betriebsarten)

**Files:**
- Modify: `kamailio/kamailio.cfg.template`, `tests/daten/kamailio-vorher.cfg`
- Test: `tests/test_kamailio_cfg.py`

**Interfaces:**
- Consumes: htable `alias` mit `@m`, `@x=…`, `@d=…` (Task 2).
- Produces: `route[DOMAIN_PRUEFEN]` – Eingabe `$var(pdom)`, Ausgabe `$var(dok)` (1 erlaubt, 0 gesperrt), `$var(dgrund)` für das Protokoll.

- [ ] **Step 1: Tests** in `tests/test_kamailio_cfg.py` für alle vier Kombinationen (`{}`, `{WITH_EXT}`, `{WITH_ASTERISK}`, `{WITH_ASTERISK, WITH_EXT}`) mit `WITH_EXT`: `route[DOMAIN_PRUEFEN]` existiert; `route(DOMAIN_PRUEFEN);` steht in `FROM_OUTSIDE` vor `route(FROM_EXT)` und `route(FROM_EXT_CONF)`, in `TO_EXT_OUT` vor `route(EXT_OUT_ID)`, in `CME_TO_EXT` vor dem Senden; nach jedem Aufruf `sl_send_reply("403", "Domain nicht erlaubt")`; kein `route(F2B)` im Zweig der Ablehnung. Der Vergleich CME-Betrieb gegen `kamailio-vorher.cfg` bleibt.
- [ ] **Step 2:** `tests/run.sh test_kamailio_cfg` → FEHLER.
- [ ] **Step 3: Route umsetzen.** Eingabe klein und ohne abschließenden Punkt (`{s.tolower}`, `{re.subst,/\.$//}`); Ablauf:

```
$var(dok) = 1; $var(dgrund) = "";
if ($sht(alias=>@m) == $null) return;                       # alle
if ($var(pdom) == "${PUBLIC_DOMAIN}" || $var(pdom) == "${EXT_NAME}" || $sht(alias=>@d=$var(pdom)) != $null) return;
$var(hit) = 0;
if ($sht(alias=>@x=$var(pdom)) != $null) $var(hit) = 1;
$var(rest) = $var(pdom);
while ($var(hit) == 0 && $var(rest) =~ "\.") {
    $var(rest) = $(var(rest){re.subst,/^[^.]*\.//});
    if ($var(rest) =~ "\." && $sht(alias=>@x=*.$var(rest)) != $null) $var(hit) = 1;
}
if ($sht(alias=>@m) == "nur") $var(dok) = $var(hit); else $var(dok) = 1 - $var(hit);
```

  Domain je Aufrufer: `FROM_OUTSIDE` = `$fd`; `TO_EXT_OUT` = `$rd`; `CME_TO_EXT` = Domain aus `$sht(xn=>…)`. Protokoll: `xlog("L_INFO", "Domain nicht erlaubt: $var(pdom)\n")`. Die gleichen Zeilen (ohne `WITH_ASTERISK`-Teile) in `tests/daten/kamailio-vorher.cfg` einfügen.
- [ ] **Step 4:** `tests/run.sh test_kamailio_cfg` → ok; `git diff tests/daten/kamailio-vorher.cfg` zeigt nur die neue Route und ihre Aufrufe.
- [ ] **Step 5: Commit** `"Kamailio: Domain-Regeln an jedem Weg nach und von draußen"`

---

### Task 5: Kamailio ohne CME: Adressen nach draußen und von draußen

**Files:**
- Modify: `kamailio/kamailio.cfg.template`
- Test: `tests/test_kamailio_cfg.py`

**Interfaces:**
- Produces (zu Asterisk, nur `WITH_ASTERISK`): Anruf von draußen an `name@<eigene Domain>` geht als `INVITE sip:adresse@${CME_IP}:${CME_PORT}` mit `X-Telrise-Ziel: <rufnummer aus alias>` und `X-Telrise-Adresse: <name>@<domain des Anrufers>` (klein). Von Asterisk zurück erwartet Kamailio im INVITE an ein Gerät `X-Telrise-Adresse`; `FROM_CME` setzt damit den From für die Apps (`uac_replace_from("sip:<adresse>")`) und entfernt den Header.

- [ ] **Step 1: Tests** (nur `{WITH_ASTERISK, WITH_EXT}`): `TO_EXT_OUT` und `FROM_EXT` beginnen nicht mehr mit dem 403 „Adressen von draussen sind abgeschaltet“; `CME_TO_EXT` und `FROM_EXT_CONF` schon; `FROM_EXT` enthält `sip:adresse@` und `append_hf("X-Telrise-Ziel: `; kein `*9`-Kürzel (`XN:`) im Zweig ohne CME; `GERAET_HDR` entfernt `X-Telrise-Ziel` und `X-Telrise-Adresse`; `FROM_OUTSIDE` entfernt beide vor `route(FROM_EXT)`; `FROM_CME` enthält `remove_hf("X-Telrise-Adresse")`. Kommentar Zeile 25 („SIP-Adressen von draußen sind abgeschaltet“) angepasst. CME-Vergleich unverändert grün.
- [ ] **Step 2:** `tests/run.sh test_kamailio_cfg` → FEHLER.
- [ ] **Step 3: Umsetzen** mit `#!ifdef WITH_ASTERISK`/`#!else` innerhalb `FROM_EXT`, damit der CME-Zweig zeichengleich bleibt. Medien wie im CME-Zweig (rtpengine `direction=ext direction=int` bei `pubsrc`), Ziel `$du = "sip:${CME_IP}:${CME_PORT};transport=udp"`, `t_on_failure("FROM_APP")`.
- [ ] **Step 4:** `tests/run.sh test_kamailio_cfg` → ok.
- [ ] **Step 5: Commit** `"Kamailio ohne CME: Adressen nach draußen und von draußen über Asterisk"`

---

### Task 6: Asterisk: Kontext `[von-adresse]`

**Files:**
- Modify: `waehlplan.py`, `asterisk/etc-anlage/extensions.conf` (`[zum-geraet]`)
- Test: `tests/test_waehlplan.py`

**Interfaces:**
- Consumes: `X-Telrise-Ziel`, `X-Telrise-Adresse` aus Task 5.
- Produces: in `[von-geraet]` die Zeile `exten => adresse,1,Goto(von-adresse,${FILTER(0-9,${PJSIP_HEADER(read,X-Telrise-Ziel)})},1)`; Kontext `[von-adresse]` mit je einer Zeile für jeden Anschluss und jede Gruppe (`Goto(von-geraet,<nr>,klingeln)`), jedes Menü (`Goto(ivr-<id>,s,1)`) und jeden Raum (`Goto(conf-<id>,s,1)`), davor `Set(__ADRESSE=${FILTER(a-z0-9._+@-,${PJSIP_HEADER(read,X-Telrise-Adresse)})})` und `Set(CALLERID(num)=${ADRESSE})`; Rest `exten => _X!,1,Hangup(1)` und `exten => s,1,Hangup(1)`. `[zum-geraet]` hängt bei gesetztem `ADRESSE` `X-Telrise-Adresse` an.

- [ ] **Step 1: Tests** in `tests/test_waehlplan.py`: mit zwei Anschlüssen (21, 22), einer Gruppe (30), einem Menü (40) und einem Raum (50) enthält `[von-adresse]` genau diese fünf Ziele und `_X!` → `Hangup(1)`; `110`, `112`, `*98`, `*43`, `_+X.`, `_0X.` kommen in `[von-adresse]` nicht vor; ohne Anschlüsse nur die Hangup-Zeilen; Modul Konferenzen/Menüs aus (`modul.py`) entfernt deren Zeilen auch hier. Fixtures für `ANLAGE=cme` unverändert.
- [ ] **Step 2:** `tests/run.sh test_waehlplan` → FEHLER.
- [ ] **Step 3:** Umsetzen in `waehlplan.py` neben `[von-geraet]`.
- [ ] **Step 4:** `tests/run.sh test_waehlplan test_module test_menue test_konferenz` → ok.
- [ ] **Step 5: Commit** `"Wählplan ohne CME: Anrufe über Adressen nur an interne Ziele"`

---

### Task 7: Testanlage: Gegenstelle per TLS, Abläufe D1–D7

**Files:**
- Modify: `tests/anlage/docker-compose.test.yml`, `tests/anlage/los.sh`, `tests/anlage/szenarien.py`, `tests/anlage/einrichten.py`
- Create: `tests/anlage/gegenstelle/` (`pjsip.conf`, `extensions.conf`, `start.sh`, nach dem Muster von `tests/anlage/amt/`)

**Interfaces:**
- Consumes: alles aus Task 2–6.
- Produces: Dienst `gegenstelle` (Image `anlagetest-asterisk`, eigene IP `${NETZ}.30`, TLS 5061 mit selbstsigniertem Zertifikat, Domains `fremd.test` und `a.gesperrt.test`, AMI zum Auslösen); Kamailio der Testanlage mit `SIP_PUBLIC_DOMAIN=anlage.test`, `SIP_GW_NAME=sip.anlage.test`, `TLS_CERT_DIR` mit Zertifikat, das `los.sh` per `openssl` erzeugt; Namensauflösung über `extra_hosts` am Dienst `netz` (prüfen, dass Kamailio sie nutzt; sonst kleiner DNS-Container).

- [ ] **Step 1: Abläufe schreiben** (in `szenarien.py`, Muster der A-Abläufe):
  - D1 App 21 (mit Adresse im Tab Benutzer) wählt `bob@fremd.test`, Modus `alle` → Gegenstelle klingelt, beide hören sich.
  - D2 Modus `nur` [`anderes.test`] → App bekommt 403 „Domain nicht erlaubt“, Gegenstelle sieht nichts.
  - D3 Modus `ausser` [`*.gesperrt.test`]: `x@a.gesperrt.test` → 403; `bob@fremd.test` → klingelt.
  - D4 Gegenstelle ruft `anna@anlage.test` (Alias auf 21) → Apps von 21 klingeln, Absender in der App `bob@fremd.test`, beide hören sich.
  - D5 Wie D4 von `a.gesperrt.test` mit Modus `ausser` → Gegenstelle bekommt 403, Asterisk sieht keinen Kanal.
  - D6 Gegenstelle schickt `X-Telrise-Ziel: 110` an `anna@anlage.test`, und eine App schickt `X-Telrise-Ziel: 110` mit Wahl 21 → klingelt jeweils 21, nie Notruf/Amt (Amt-AMI zeigt keinen Kanal).
  - D7 Gegenstelle ruft `notruf@anlage.test`, der per Alias auf `110` zeigt (in `einrichten.py` absichtlich so eingetragen) → aufgelegt, Amt sieht nichts.
  Nach jedem Ablauf Modus zurück auf `alle` (über `PUT /api/domains`, dann 25 s warten oder `htable.reload alias` per `kamcmd` im Kamailio-Container).
- [ ] **Step 2:** `tests/anlage/los.sh D1 D2 D3 D4 D5 D6 D7` → schlägt vor der Infrastruktur fehl.
- [ ] **Step 3:** Gegenstelle, Zertifikat und Umgebung einrichten, bis die Abläufe laufen.
- [ ] **Step 4:** `tests/anlage/los.sh D1 D2 D3 D4 D5 D6 D7` → alle grün; danach `tests/anlage/los.sh` komplett → alle 96 bisherigen plus D grün (`los.sh` meldet keine fehlenden Module).
- [ ] **Step 5: Commit** `"Testanlage: Gegenstelle per TLS, Abläufe D1–D7 (Domain-Regeln, Adressen ohne CME)"`

---

### Task 8: Dokumentation und Abschluss

**Files:**
- Modify: `CLAUDE.md` (Abschnitt „Betrieb ohne CME“ neuer Punkt „Adressen und Domain-Regeln“, Abschnitt „Von außen“ ein Satz zu `DOMAIN_PRUEFEN`; Testanlage-Absatz um D1–D7 ergänzen), `README.md` falls dort Adressen beschrieben sind
- Create: `docs/superpowers/specs/2026-12-16-domain-regeln-bericht.md` (was gebaut, was geprüft, Grenzen: Absender fälschbar, Gespräche über Adressen ohne Aufzeichnung und ohne Minutengrenzen, Tischtelefon-Rückruf an Adressen ohne CME offen, nicht gegen echte Gegenstelle/echte CME getestet)

- [ ] **Step 1:** `tests/run.sh` komplett → alle ok.
- [ ] **Step 2:** Doku schreiben, Commit `"Domain-Regeln: Doku und Bericht"`.
- [ ] **Step 3:** Mit CME (nach Freigabe des Nutzers, nicht während eines Tests): nach dem Merge und Ausrollen Webex-Anruf an die eigene Adresse mit Modus `alle` und mit `ausser [webex.com]` prüfen; Ergebnis im Bericht nachtragen.
