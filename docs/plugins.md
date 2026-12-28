**Deutsch** · [English](plugins.en.md)

# Plugins und Sprachpakete

Funktionen für besondere Fälle stehen als Plugin neben Telrise, weitere Sprachen als Sprachpaket. Beides ist eine ZIP-Datei,
hochgeladen im Tab „Module“, Karte „Plugins“, und lässt sich ohne Neustart ein- und ausschalten. Nur für die Anlage ohne CME.

**Ein Plugin ist ein Programm mit allen Rechten von Telrise.** Es kann Kennwörter und Gespräche lesen. Deshalb ist es nach dem
Hochladen aus, und Einschalten fragt nach. Nach einer neuen Fassung muss man es neu einschalten. Hochladen und Einschalten geht
nur aus dem Verwaltungsnetz. Sprachpakete enthalten kein Programm.

## Plugin schreiben

```
python3 tools/plugins/paket.py neu tuergong "Türgong"     # legt tuergong/ aus der Vorlage an
python3 tools/plugins/paket.py packen tuergong             # prüft und schreibt tuergong-1.0.zip
```

`packen` prüft wie Telrise beim Hochladen und braucht dafür dessen Python-Pakete (`pip install -r requirements.txt`).

Die Vorlage `beispiele/plugins/vorlage/` läuft so, wie sie ist, und zeigt jeden Baustein einmal. Ein größeres Beispiel ist der
mitgelieferte Türöffner in `plugins/tuer/`.

| Datei | Inhalt |
|---|---|
| `plugin.json` | Beschreibung, siehe unten |
| `__init__.py` | `start(p)` hängt das Plugin ein |
| `static/` | JavaScript und Bilder, erreichbar unter `/static/plugin/<id>/` |
| `sprachen/en.json` | Übersetzungen (deutscher Text → Übersetzung), je Sprache eine Datei |

### plugin.json

| Feld | Bedeutung |
|---|---|
| `id` | Kleinbuchstaben, Ziffern, Bindestrich; Name des Ordners und Teil aller Adressen |
| `art` | `plugin` |
| `api` | `1`, Fassung dieser Schnittstelle |
| `name`, `version`, `autor`, `beschreibung` | Anzeige im Tab „Module“ |
| `tab` | Name des eigenen Tabs; leer = keiner |
| `skripte` | Dateien aus `static/`, die die Oberfläche lädt |
| `suche` | Schlagworte für die Suche in der Kopfzeile |
| `nummern` | Stellen in den Einstellungen, an denen interne Nummern stehen, z. B. `"anschluesse.*"` oder `"tueren.*.nummer"`. Bekommt ein Anschluss eine andere Nummer, ändert Telrise sie dort mit |

### Was p kann

| Aufruf | Zweck |
|---|---|
| `p.lesen()`, `p.schreiben(d)` | Einstellungen als ein JSON-Dokument, in Sicherung und Redundanz enthalten |
| `p.verschluesseln(text)`, `p.entschluesseln(wert)` | Kennwörter in den Einstellungen |
| `p.anschluesse()` | Anschlüsse der Anlage (`nummer`, `name`) |
| `p.ereignis(f)` | `f(event)` für jedes AMI-Ereignis von Asterisk; muss schnell zurückkehren |
| `p.variable(kanal, name)` | Variable eines Kanals lesen |
| `@p.route("/x", ["PUT"])` | eigene Schnittstelle `/api/plugin/<id>/x`, nur für angemeldete Administratoren |
| `@p.telefonseite("/x")` | Seite am Cisco-Telefon, `/ipphone/<id>/x` |
| `p.telefonmenue(f)` | Eintrag unter „Dienste“: `f(ip)` → `(Text, Adresse, vorn)` oder `None` |
| `p.telefon_nummern()` | in einer Telefonseite: Nummern des Telefons, das fragt |
| `p.waehlplan("tueren", f)` | `f()` → Türklingeln, bei denen `*5` im Gespräch gilt. Andere Beiträge zum Wählplan gibt es noch nicht |
| `p.neu_schreiben()` | Wählplan neu schreiben, nachdem sich ein Beitrag geändert hat |
| `p.faden(f, …)`, `p.takt(sekunden, f)` | im Hintergrund, regelmäßig |
| `p.ende(f)` | beim Ausschalten aufräumen |
| `p.fehler(Klasse)` | diese Ausnahme wird zur Meldung mit Status 400, `ValueError` immer |
| `p.log(text)` | Zeile im Protokoll |

`p.app` (Flask) und `p.an` (die Anlage) gibt es auch, sie können sich aber mit jeder Version ändern. Eigene Python-Pakete
installiert Telrise nicht: Entweder reicht, was im Image ist, oder der Quelltext liegt im Plugin.

Die Karte der Oberfläche heißt `plugin-<id>-card`, der Tab `#plugin-<id>`. Vorhandene Helfer: `esc`, `api`, `badge`, `showMsg`.

### Wenn etwas schiefgeht

Fehler eines Plugins halten die Anlage nicht an, sie stehen im Protokoll und beim Start auch in der Karte. Reißt ein Plugin
Telrise beim Start mit, bleibt es beim nächsten Start aus.

## Sprachpaket

```
python3 tools/plugins/paket.py sprache fr "Français" fr-FR
python3 tools/plugins/paket.py packen sprache-fr
```

Der erste Befehl legt vier Wörterbücher mit allen deutschen Texten an, der zweite prüft Platzhalter und Auszeichnungen. Leere
Texte bleiben deutsch, ein Paket ist also schon halb fertig brauchbar. Vorgaben zur Schreibweise: `tools/sprachen/README.md`.

| Datei | Wofür |
|---|---|
| `oberflaeche.json` | Oberfläche, Cisco-Telefone, Mitteilungen (Pflicht) |
| `protokolle.json` | Protokolle unter „Dienste und Updates“ |
| `asterisk.json`, `recorder.json` | Mails zu Voicemail, Fax und Aufzeichnungen |

### Ansagen der Voicemail

Freiwillig. Das Paket bringt dann eine weitere Stimme mit, wählbar unter „Voicemail-Ansagen“. Die Aufnahmen liegen in `ansagen/`
unter den Namen von Asterisk (`vm-youhave.g722`, `digits/7.g722` …), am besten als `.g722` (16 kHz), auch `.wav16`, `.sln16` und
`.wav` (8 kHz) gehen. Welche Telrise braucht und was sie sagen, steht in `asterisk/ansagen/texte.json`. Pflicht ist nur `vm-gruss`, die
allgemeine Begrüßung; was fehlt, kommt auf Englisch. `packen` nennt die fehlenden. Dazu in `plugin.json`:

```json
"ansagen": {"stimme": "June", "gruss": "Bonjour, vous êtes bien chez {0}. …", "gemini": "Sulafat", "stil": "annonce téléphonique …"}
```

`gruss` ist der Standardtext der Begrüßung, `{0}` der Name. Mit einem Schlüssel für Gemini liest die Stimme `gemini` ihn in der Art
`stil` vor (beides freiwillig). Freie Aufnahmen in mehreren Sprachen gibt es als Pakete `asterisk-core-sounds-…` bei Debian und Ubuntu; Lizenz beachten.

Nicht enthalten: Ansagen außerhalb der Voicemail (Konferenzen, Warteschlangen, Rufumleitung), Spracherkennung und die Texte der Apps. Neue Texte einer späteren Version bleiben deutsch, bis das Paket sie kennt.

## Zwei Server

Die Redundanz gleicht ab, was eingeschaltet ist und wie es eingestellt ist, nicht die Dateien. Das Paket also an beiden Servern hochladen.
