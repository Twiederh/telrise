# Benutzer aus dem AD, Anmeldung über Pocket ID – Umsetzungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** In der Anlage ohne CME kommen Benutzer samt Telefonnummer aus dem AD und melden sich mit Pocket ID an.

**Architecture:** `adsync.py` liest das AD und rechnet aus Personen, `telrise-users` und Nummern der Anlage einen Plan (reine
Funktion), den es unter der Sperre von `portal.py` schreibt. `anmeldung.py` hält Einstellungen, Geheimnisse und Routen.
`auth.py` baut den OIDC-Client aus der Datenbank und prüft Pocket-ID-Sitzungen bei jeder Anfrage.

**Tech Stack:** Flask, authlib, `ldap3` (neu), `geheim.Geheim`, Dokumente in `db.py`, JavaScript ohne Framework.

**Spec:** `docs/superpowers/specs/2026-12-19-benutzer-ad-pocketid-design.md`

## Global Constraints

- Nur `ANLAGE=asterisk` mit `einmal_dir`; mit CME keine Routen, kein Tab, Antworten von `/api/users` unverändert.
- LDAP nur LDAPS/StartTLS, Zertifikat immer geprüft, kein Schalter dagegen. Frist 15 s.
- Secret und Kennwort nur verschlüsselt, API liefert nur „gesetzt“; Protokoll nur Zahlen (keine Namen, Nummern, Adressen).
- Issuer nur `https://` (Ausnahme `OIDC_HTTP_ERLAUBT=1`, nur für Tests).
- Deutsch in Oberfläche, Protokoll, Commits. Keine echten E-Mail-Adressen in Code und Tests (`example.test`).
- `.github/workflows` bleibt unberührt. Tests über `tests/run.sh <name>`.

## Review Focus

1. Ein AD-Konto wird neu angelegt (neue objectGUID, gleiche E-Mail): Die neue Person darf Voicemail und Bindung der alten nicht erben → Konflikt, bis der Administrator den gesperrten Eintrag entfernt (Task 2).
2. E-Mail in Pocket ID fehlt, dann fiele der Schlüssel auf den Namen zurück, den jemand wie eine fremde Adresse wählen kann → Anmeldung abgelehnt (Task 3).
3. Beschriftung „lokal“ des Knopfs machte jede Sitzung zum Administrator (`provider == "lokal"`) → abgelehnt (Task 1 und 3).
4. Issuer gewechselt: alte `sub`-Bindungen sperrten alle aus → Bindung gilt je Issuer (Task 3).
5. Benutzer im AD ohne E-Mail oder mit doppelter E-Mail: nicht neu anlegen, aber auch nicht sperren (Task 2).

## Entscheidungen gegenüber dem Entwurf

- „AD aktiv“ bei der Zulassung heißt: eingeschaltet **und** einmal übernommen (`frei`). Sonst sperrte das Einschalten alle aus, bevor es Benutzer gibt.
- Ändert sich der Server (AD) oder der Issuer, muss Kennwort bzw. Secret neu eingegeben werden: Sonst ließe sich ein gespeichertes Geheimnis an eine fremde Adresse schicken.
- Jede Änderung an Issuer, Client-ID, Gruppen oder an/aus beendet die Pocket-ID-Sitzungen (neuer `stand`), damit Gruppen neu gelten.

---

### Task 1: Einstellungen und Geheimnisse (`anmeldung.py`)

**Files:** Create `anmeldung.py`, `tests/test_anmeldung.py`; Modify `requirements.txt` (`ldap3>=2.9`), `anlage_asterisk.py` (`register`), `portal.py` (Sperre).

**Interfaces – Produces:**
- `portal.LOCK` (RLock auf Modulebene); `portal.laden(db) -> dict`; `app.config["BENUTZER_SPEICHERN"](d)` = schreiben + `SIP_ALIASES`.
- `class AnmeldungFehler(ValueError)` → 400.
- `class Einstellungen(cfgdir)` mit `oidc() -> dict`, `oidc_secret() -> str`, `oidc_schreiben(b)`, `ad() -> dict`, `ad_kennwort() -> str`, `ad_schreiben(b)`, `ad_werte(b) -> dict` (gespeichert + Formular, geprüft, samt `kennwort`, speichert nicht), `oidc_werte(b)`, `ad_frei()`, `ad_frei_setzen()`.
- `oidc()`: `an, issuer, client_id, label, admin_gruppe, gruppe, stand, secret_gesetzt`; `ad()`: `an, server[list], tls ("ldaps"|"starttls"), ca, konto, basis, gruppe, feld, frei, kennwort_gesetzt`.
- `register(app, an, cfgdir, demo)`: Routen nur mit `app.config["AUTH"]["einmal"]`.

- [ ] Test: Standardwerte; Speichern; Secret/Kennwort nicht in Antwort, nicht im Klartext in der DB-Datei; leeres Feld lässt stehen; `secret_loeschen`; Issuer `http://` → Fehler; Label „Lokal“ → Fehler; Serverwechsel ohne Kennwort → Fehler; ungültiges PEM → Fehler; an ohne Pflichtfelder → Fehler; `stand` ändert sich bei Aus/Issuer/Gruppe, nicht beim Label; ohne `einmal` gibt es die Routen nicht.
- [ ] Rot: `tests/run.sh test_anmeldung` → FEHLER. Umsetzen. Grün. Commit.

### Task 2: Abgleich (`adsync.py`)

**Files:** Create `adsync.py`, `tests/test_adsync.py`; Modify `anmeldung.py` (Routen `ad/pruefen`, `ad/vorschau`, `ad/abgleich`, `DELETE …/zuordnung`, Stundentakt), `portal.py` (`users_get/put/delete`).

**Interfaces – Produces:**
- `nummer_finden(roh: str, daten) -> str` (interne Nummer oder `""`), `daten` mit `anschluesse`, `rufnummern`.
- `lesen(werte, verbinden=verbinden) -> Gelesen(personen, uebersprungen)`; Person = `{"guid","mail","name","nummer"}`; Fehler als `AdFehler(ValueError)` mit deutschem Text.
- `planen(d, gelesen, daten, sip_domains) -> Plan` mit `neu` (Dokument), `zeilen` (`{"key","art","name","nummer","anschluss"}`, art: neu/geaendert/umgezogen/gesperrt/zurueck), `hinweise`, `zahlen`, `massensperre: bool`, `kennung: str`; ändert `d` nicht.
- Stand im Dokument `anmeldung-ad-stand`: `{"ts","ok","fehler","zahlen","hinweise"}`.

- [ ] Test Nummern: `+49 (0)3027 999-21`, `03027/99921`, `004930279 9921`, `21` → Anschluss; Gruppe/Menü als Ziel, `99921` ohne 0, Text → `""`; eigene Rufnummer vor Ziel.
- [ ] Test Plan: neu, Hand mit Nummern bleibt, ohne Nummern übernimmt, Umzug samt `sub`, `sip_domain`, `seen`, Umzug auf belegten Schlüssel → Hinweis und unverändert, Tausch zweier Adressen → unverändert, neue GUID bei gleicher Mail → Konflikt, Sperre und Rückkehr (Hand und AD), nur `ad` wird gesperrt, übersprungene mit bekannter GUID bleiben, Massensperre genau an der Grenze (4 von 5 nein, 5 von 10 nein, 5 von 9 ja), Zahl der von außen Erreichbaren.
- [ ] Test Lesen: `MOCK_SYNC` mit deaktiviertem Konto, ohne Mail, doppelter Mail; Filter bei Gruppe maskiert (`*()\`); leere Liste und Fehler mitten im Lesen → `AdFehler`; selbstsigniertes Zertifikat an einem echten TLS-Socket abgelehnt.
- [ ] Test Routen: erster Abgleich ohne Kennung → 400; veraltete Kennung → 409; Übernahme setzt `frei`; Massensperre ohne Kennung → 409 und nichts geändert; parallel → 409; Fehler ändert `telrise-users` nicht; Protokoll ohne Namen/Adressen; `PUT /api/users` setzt `hand`, gesperrt → 400; `DELETE` bei aktivem AD-Benutzer → 400; `DELETE …/zuordnung` setzt die AD-Nummer wieder; mit CME dieselbe Antwort wie vorher.
- [ ] Rot, umsetzen, grün, dazu `test_portal*`/`test_postfach`. Commit.

### Task 3: Anmeldung über Pocket ID (`auth.py`)

**Files:** Modify `auth.py`, `anmeldung.py` (`oidc/pruefen`, `DELETE …/bindung`); Create `tests/test_auth_oidc.py`.

**Interfaces – Consumes:** `Einstellungen`, `portal.LOCK`. **Produces:** Anbietername `oidc`, Routen `/auth/login/oidc`, `/auth/callback/oidc`; Sitzung zusätzlich `oidc` (= `stand`) und `sub`, beide nie in Antworten.

- [ ] Test mit nachgebautem Anbieter (HTTP-Server im Test, signiertes ID-Token): Knopf erscheint ohne Neustart; Callback folgt dem Host; ohne AD mit/ohne Gruppe; mit AD nur Abgeglichene, auch Administratoren; gesperrt in laufender Sitzung → 401; anderes `sub` → abgelehnt; `sub` gelöst → Sitzung endet, neue Bindung; Issuer gewechselt → neue Bindung; ohne E-Mail abgelehnt; `email_verified: false` geht weiter; Adminrolle nur über Gruppe; Ausschalten beendet Sitzung; von außen kein Knopf, Start abgelehnt, Sitzung ungültig; toter Anbieter → `admin` meldet sich an; kein Secret und kein `sub` in Antworten.
- [ ] Rot, umsetzen, grün, dazu `test_auth_einmal`, `test_auth_totp`. Commit.

### Task 4: Oberfläche

**Files:** Create `static/anmeldung.js`; Modify `static/anlage.html`, `static/users.js`, `static/anlage.js` nur falls nötig.

- [ ] Tab „Anmeldung“ nach „Benutzer“, zwei Karten wie im Entwurf, Laden erst bei `#anmeldung`; Vorschau als Tabelle mit Knopf „Übernehmen“; alles durch `esc`.
- [ ] Tab Benutzer: Herkunft, AD-Nummer, „gesperrt“, „kein passender Anschluss“, beide Knöpfe; nur wenn die Antwort `anmeldung: true` trägt (mit CME unverändert).
- [ ] Im Browser gegen eine örtliche Anlage ohne CME mit Test-LDAP und Test-Anbieter prüfen. Commit.

### Task 5: Abschluss

- [ ] `tests/run.sh` vollständig grün.
- [ ] CLAUDE.md (Tabelle und Absatz), README. Commit.
- [ ] Frischer Reviewer über den ganzen Branch, Befunde beheben, erneut alle Tests.
