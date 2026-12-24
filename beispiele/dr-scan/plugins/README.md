# Scanner-Plugins für DR-Scan

*[English](README.en.md)*

Ein Plugin ist ein Ordner mit der Endung `.drscanner` und der Datei `plugin.json`. Importieren: im Finder doppelklicken oder in DR-Scan auf den Gerätenamen klicken, „Plugin importieren …“. DR-Scan legt eine Kopie unter `~/Library/Application Support/DR-Scan/Scanner` ab; entfernen in den Einstellungen unter „Weitere Scanner“.

| Vorlage | Zweck |
|---|---|
| `AirScan-Glas.drscanner` | Netzwerkscanner mit AirScan/eSCL, Vorlagenglas (nimmt das erste gefundene Gerät) |
| `AirScan-Einzug.drscanner` | dasselbe mit Einzug, ein- oder beidseitig |
| `Vorlage.drscanner` | eigenes Programm, liefert eine Probeseite |

## plugin.json

| Feld | Bedeutung |
|---|---|
| `format` | immer `1` |
| `id` | eindeutig, Kleinbuchstaben, Ziffern, Punkt, Bindestrich; gleiche `id` ersetzt das vorhandene Plugin |
| `name`, `nameEn`, `version` | Anzeige |
| `type` | `escl` (nur Einstellungen) oder `program` (eigenes Programm) |
| `feeder`, `duplex`, `doubleFeed` | Einzug, beidseitig, Doppeleinzug-Erkennung (`true`/`false`); ohne `feeder` gilt das Gerät als Vorlagenglas |
| `resolutions` | z. B. `[200, 300, 600]` |
| `discovery.service` | Bonjour-Dienst: `_uscans._tcp`, `_uscan._tcp` oder `_scanner._tcp` (andere gibt macOS der App nicht frei) |
| `discovery.txt`, `discovery.contains` | nur Geräte, deren TXT-Eintrag (Standard `ty`) diesen Text enthält, z. B. `"contains": "HP"` |
| `discovery.command` | `true`: das Programm sucht selbst (`find`) |
| `https`, `port`, `path` | nur `escl`, sonst Vorgabe (`https`, gemeldeter Port, `/eSCL`) |
| `program` | nur `program`: Dateiname im Ordner, ausführbar |

Die Adresse lässt sich in der App immer von Hand eintragen.

## Eigenes Programm

DR-Scan startet es je Befehl neu, Arbeitsordner ist das Plugin. Antworten sind JSON-Objekte, eines je Zeile, auf der Standardausgabe; Ausgaben sofort schreiben (nicht puffern). Exit-Code 0, wenn alles gut ging. `DRSCAN_LANGUAGE` ist `de` oder `en`.

| Aufruf | Antwort |
|---|---|
| `find` | `{"address": "…"}`, höchstens 15 s |
| `info <Adresse>` | `{"model": "…"}` |
| `status <Adresse>` | `{"paper": true}`; wird alle paar Sekunden gefragt, höchstens 10 s |
| `scan <Adresse>` | je Seite `{"page": "1.jpg", "back": false}` |

`scan` bekommt den Auftrag als eine JSON-Zeile auf der Standardeingabe: `color` (`color` oder `gray`; Schwarzweiß rechnet DR-Scan selbst), `dpi`, `duplex`, `doubleFeed`, `width` und `height` in Zoll, `folder`. Seiten als JPEG in genau der verlangten Auflösung in `folder` ablegen, fertig schreiben, dann melden. Beim Abbrechen kommt SIGTERM, nach 10 s SIGKILL. Zwischen zwei Zeilen dürfen höchstens 180 s vergehen.

Fehler: `{"error": "…", "text": "…"}` mit `offline`, `no-paper`, `jam`, `cover-open`, `double-feed`, `busy`, `in-use` (anderer Rechner) oder `other` (dann zeigt die App `text`).

Ein Programm läuft mit den Rechten des Benutzers, DR-Scan warnt deshalb beim Import und nennt, wer es unterschrieben hat. Für die Weitergabe mit „Developer ID“ signieren und beglaubigen, sonst hält macOS heruntergeladene Programme auf.

Prüfen ohne Import: `DR-Scan.app/Contents/MacOS/DRScan --plugin <Ordner.drscanner> [Adresse] [ziel.pdf]`
