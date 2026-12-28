**Deutsch** · [English](README.en.md)

# Sprachen der Weboberfläche

Der Quelltext ist und bleibt deutsch. `static/i18n.js` tauscht die Texte beim Anzeigen gegen die Übersetzung aus
`static/sprachen/<kürzel>.json` (deutscher Text → Übersetzung). Das gilt für Administration, Assistent, Anmeldung und
Benutzerseite, auch für Meldungen des Servers und Rückfragen (`confirm`). Fehlt ein Text, steht er auf Deutsch da.

Gewählt wird in der Kopfzeile (Cookie `telrise_sprache`), sonst gilt die Sprache des Browsers; gibt es die nicht, Englisch.

## Neue Sprache

Ohne Änderung an Telrise geht es als Sprachpaket, siehe [Plugins und Sprachpakete](../../docs/plugins.md). Soll die Sprache fest zu Telrise gehören:

Beispiel Französisch:

1. `python3 tools/sprachen/auslesen.py fr > fr-neu.json` schreibt alle Texte als `{"deutsch": ""}`. Als Vorlage hilft auch `static/sprachen/en.json`.
2. Werte übersetzen. Dazu `"@name": "Français"` (Name in der Auswahl) und `"@locale": "fr-FR"` (Datum, Uhrzeit).
3. `python3 tools/sprachen/auslesen.py fr --eintragen fr-neu.json` prüft Platzhalter und Auszeichnungen und schreibt `static/sprachen/fr.json`.

Mehr ist nicht nötig, die Sprache erscheint von selbst in der Auswahl.

## Neue oder geänderte Texte

Einfach deutsch schreiben. `python3 tools/sprachen/auslesen.py` zeigt, was in den Wörterbüchern fehlt; eintragen wie oben.
`null` als Übersetzung heißt „kein Text der Oberfläche“ und landet für alle Sprachen in `ausnahmen.json`.

## Mails, Telefone, Protokolle

Die Sprache der Mails steht in der Karte „Sprache der Mails und Telefone“ (Tab Einstellungen, mit CME Tab Softphone).
Seiten am Cisco-Telefon folgen der Menüsprache des Telefons. Eine weitere Sprache braucht dafür zusätzlich:

| Datei | Wofür |
|---|---|
| `asterisk/sprachen/<kürzel>.json` | Mails zu Voicemail und Fax |
| `recorder/sprachen/<kürzel>.json` | Mails zu Aufzeichnungen |
| `static/protokolle/<kürzel>.json` | Protokolle unter „Dienste und Updates“ (die Container schreiben deutsch) |
| `ANTWORT` in `protokoll.py` | Sprache des KI-Protokolls |
| `EN` in `push-relay/oberflaeche_seite.py` | Seite des zentralen Push-Dienstes |

## iPhone- und Mac-App

Texte deutsch im Quelltext, Übersetzungen in `softphone/Shared/Localizable.xcstrings`. Nach dem Bauen zeigt
`python3 tools/sprachen/apps.py > neu.json`, was fehlt; `python3 tools/sprachen/apps.py en --eintragen neu.json` trägt es ein.

## Schreibweise

- `{0}`, `{1}` … sind eingesetzte Werte, die Reihenfolge darf sich ändern.
- `{1:e=s}` wählt eine Endung: Steht im Deutschen „e“ (Gerät**e**), wird „s“ daraus. Mehrere: `{1:e=s,en=s}`.
- `<b>`, `<a>`, `<code>`, `<small>` … müssen in der Übersetzung ebenso oft vorkommen.

Nicht übersetzt werden Eingaben, `<pre>`, `<textarea>`, `.mono` und Elemente mit `translate="no"`.
Grenze: Heißt ein Gerät oder Benutzer genau wie ein Text der Oberfläche (zum Beispiel „Telefon“), steht auch dort die Übersetzung; gespeichert wird immer der eigene Name.

## Android-App

Texte im Quelltext deutsch als `L("… {0}", wert)`, Übersetzungen in `softphone/android/app/src/main/assets/sprachen/<kürzel>.json`.
`python3 tools/sprachen/android.py` zeigt, was fehlt oder ohne `L(…)` angezeigt wird; `… android.py en --eintragen neu.json` trägt es ein.
Weitere Sprache: eine weitere JSON-Datei und eine Zeile in `res/xml/sprachen.xml`, die Auswahl in der App kommt von selbst dazu.
