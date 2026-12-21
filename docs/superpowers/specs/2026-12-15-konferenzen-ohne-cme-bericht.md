# Bericht: Konferenzräume ohne CME

Stand 15.12.2026. Zum Plan `docs/superpowers/plans/2026-12-15-konferenzen-ohne-cme.md`, Entwurf `docs/superpowers/specs/2026-12-15-konferenzen-ohne-cme-design.md`, Teilprojekt 3, Teil A.

## Ergebnis
Im Betrieb ohne CME gibt es Konferenzräume (Asterisk ConfBridge) mit denselben Einstellungen wie mit CME: Name, Nummer, PIN, Moderator-PIN, höchstens N Teilnehmer, Wartemusik, Ansage der Teilnehmerzahl. Verwaltet wird im Tab Anlage (Karte „Konferenzräume“, mit der Zahl der Teilnehmer gerade). Erreichbar sind sie intern über die Nummer, von draußen als Ziel einer Rufnummer und aus dem Ansagemenü über die Aktion „Konferenzraum“. Mit `ANLAGE=cme` (Standard) bleiben `extensions_conf.conf` und `confbridge_cme.conf` Zeichen für Zeichen gleich (Fixture `tests/daten/konferenz-cme-vorher.json` und `.conf`, aus dem unveränderten Code aufgenommen).

In `main`, noch nicht ausgerollt. Das Ausrollen startet die Anlage neu und geschieht erst nach Max' Ja, außerhalb eines Gesprächs.

## Was gebaut ist
- **Kern `konferenz.py`:** Prüfung der Eingaben, Profile, Kontext `[conf-<id>]`, Teilnehmer aus `confbridge list`. `features.py` (CME) nutzt ihn; die Fehlertexte sind dieselben.
- **Datenbank:** Version 6, Tabelle `konferenz` (`id` AUTOINCREMENT, `nummer` UNIQUE, `name`, `inhalt` JSON).
- **Wählplan:** `waehlplan.py` erzeugt die Zeilen in `[von-geraet]` und `[eigene]`, die Kontexte `[conf-<id>]` und `confbridge_anlage.conf`. Ohne Räume bleibt der Wählplan unverändert (`tests/daten/waehlplan-vorher.conf`).
- **Asterisk:** `asterisk/etc-anlage/confbridge.conf` mit denselben Menüs wie `asterisk/etc/confbridge.conf` und `#include cme/confbridge_anlage.conf`. `asterisk/entrypoint.sh` legt eine leere Datei an, sonst scheitert das Include beim Start. Module: `bridge_softmix`, `app_confbridge`, `app_read`. Beim Neuladen kommt `app_confbridge` vor dem Wählplan.
- **API und Oberfläche:** `/api/anlage/konferenz/...` in `anlage_asterisk.py`; Karte in `static/anlage.html/.js`; Räume als Ziel bei Rufnummern und als Aktion im Menü-Editor.
- **Schutz:** Nummer Pflicht, 2 bis 5 Ziffern, frei unter Anschlüssen, Gruppen, Menüs und Räumen. Löschen eines benutzten Raums und Nummer ändern, solange eine Rufnummer darauf zeigt: „Wird noch benutzt: Menü …, Rufnummer ….“

## Geprüft
| Prüfung | Ergebnis |
|---|---|
| Python-Tests `tests/run.sh` | alle ok |
| Testanlage `tests/anlage/los.sh` | voller Lauf ohne Fehler, rc=0 (85 Abläufe auf dem Branch: 78 auf main, neu K1 bis K7) |
| CME-Ausgabe vorher/nachher | identisch (Test gegen die aufgenommene Fixture) |
| Oberfläche im Browser (Testanlage) | ok, siehe unten |

Abläufe K1 bis K7:
- K1: Zwei Telefone wählen die Nummer, beide hören sich; nach dem Auflegen sinkt die Zahl im Raum.
- K2: PIN mit führender Null (`0123`) bleibt Text; richtige PIN lässt hinein, dreimal falsche PIN legt auf, danach niemand im Raum; Ton nach den Ansagen in beide Richtungen.
- K3: Moderator-PIN. Der Teilnehmer wartet allein mit Wartemusik (Pakete, kein Telefonton); mit dem Moderator hören sich beide; legt der Moderator auf, wird der Teilnehmer entfernt.
- K4: Höchstzahl 2: Der dritte Anrufer wird abgewiesen, die zwei im Raum hören sich weiter.
- K5: Anruf vom simulierten Amt auf eine Rufnummer mit dem Raum als Ziel; der Ton vom Amt kommt am Telefon an.
- K6: Ansagemenü, Taste 1 mit Aktion „Konferenzraum“, führt in den Raum.
- K7: Aus dem Raum bringen `110` und `*98` nichts nach draußen (kein Anruf am Amt, beide bleiben im Raum); Taste 1 schaltet stumm und wieder laut.

Oberfläche (Browser-Pane, Testanlage, 15.12.): Raum anlegen; Nummer 21 → „gibt es schon (Anschluss)“; PIN `0123` bleibt erhalten; Kästchen Wartemusik und Ansage an; Menü-Taste „Konferenzraum“ mit Ziel „Team; Runde (500)“; Löschen eines benutzten Raums → „Wird noch benutzt: Menü Testmenü.“.

## Nicht geprüft (offen)
- **Echte Leitung und echte Geräte** (Deutsche Giganetz, Tischtelefone, Apps): nur gegen das simulierte Amt und Test-Telefone.
- **Rufnummer als Ziel in der Oberfläche:** in der Testanlage gibt es keine Leitung, nur über die API (K5) geprüft.
- **Betrieb mit CME nach dem Umbau von `features.py`:** nur über die Fixture, nicht an Max' CME.
- **Dreierkonferenz aus dem Gespräch** (Tischtelefon, Apps): eigener Punkt.
- **Aufzeichnung von Konferenzen:** kommt mit „Aufzeichnung“.
- **Eigene Wartemusik ohne CME:** nur ja oder nein, Klasse `default`.
- **Raumnamen in der Spracherkennung des Menüs:** nicht vorgesehen.

## Was dabei auffiel
- **Startfehler von Modulen** meldet Asterisk 20 als `Error loading module` oder `could not be loaded`. `los.sh` fand sie zuerst nicht; es sucht jetzt auch danach und nach fehlenden Ansagen (`does not exist in any format`). Wirksamkeit geprüft, indem `app_read.so` kurz verfälscht wurde (rc=1).
- **Leere `confbridge_anlage.conf`:** Ohne sie scheitert das Include beim Start. Der Entrypoint legt sie an, telrise schreibt sie auch ohne Räume (nur Kopf).
- **Reihenfolge beim Neuladen:** `app_confbridge` muss vor dem Wählplan neu geladen werden.
- **Hotfix auf `main`** (575401d, `FILTER` mit `+`) kam beim Merge in den Branch.

## Bekannte Grenzen
- **K2** prüft nicht, dass erst die dritte falsche PIN auflegt (DTMF während einer Ansage kann verloren gehen). **K3** unterscheidet Wartemusik nicht sicher von Stille-Paketen. **K4 bis K7** räumen bei einem Fehler nicht in `finally` auf. **K7**: Die Ziffern 1, 1, 0 im Raum schalten über das Menü stumm und wieder laut; das ist harmlos und wird nicht einzeln geprüft. `*8` ist nicht getestet.
- **`los.sh`-Muster** `Unable to find` und `Unable to open` sind breit.
- **`Failed to playback file`** von `app_confbridge` steht nicht in der Suche (erscheint, wenn ein Raum während einer Ansage gelöscht wird).
- **Im Testclient** erscheint im Protokoll ein Traceback („Bad file descriptor“), schon vorher vorhanden, harmlos.
