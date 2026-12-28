[Deutsch](README.md) · **English**

# Languages of the web interface

The source code is and stays German. `static/i18n.js` replaces the texts on display with the translation from
`static/sprachen/<code>.json` (German text → translation). This covers the administration, the setup wizard, the sign-in and the
user page, including server messages and confirmation prompts (`confirm`). If a text is missing, it appears in German.

The language is selected in the header (cookie `telrise_sprache`); otherwise the browser language applies, or English if that
language does not exist.

## Adding a language

Without changing Telrise it works as a language pack, see [Plugins and language packs](../../docs/plugins.en.md). To make the language a fixed part of Telrise:

French, for example:

1. `python3 tools/sprachen/auslesen.py fr > fr-neu.json` writes all texts as `{"German": ""}`. `static/sprachen/en.json` helps as a reference.
2. Translate the values. Add `"@name": "Français"` (name in the selection) and `"@locale": "fr-FR"` (date, time).
3. `python3 tools/sprachen/auslesen.py fr --eintragen fr-neu.json` checks placeholders and markup and writes `static/sprachen/fr.json`.

That is all; the language appears in the selection by itself.

## New or changed texts

Write them in German. `python3 tools/sprachen/auslesen.py` shows what is missing in the dictionaries; add it as above.
`null` as a translation means "not a text of the interface" and goes into `ausnahmen.json` for all languages.

## E-mails, phones, logs

The language of e-mails is set in the card "Language of e-mails and phones" (Settings tab, with CME the Softphone tab).
Pages on Cisco phones follow the phone's own menu language. Another language additionally needs:

| File | Used for |
|---|---|
| `asterisk/sprachen/<code>.json` | Voicemail and fax e-mails |
| `recorder/sprachen/<code>.json` | Call recording e-mails |
| `static/protokolle/<code>.json` | Logs under "Services and updates" (the containers write German) |
| `ANTWORT` in `protokoll.py` | Language of the AI minutes |
| `EN` in `push-relay/oberflaeche_seite.py` | Page of the central push service |

## iPhone and Mac app

Texts are German in the source code, translations are in `softphone/Shared/Localizable.xcstrings`. After building,
`python3 tools/sprachen/apps.py > neu.json` shows what is missing; `python3 tools/sprachen/apps.py en --eintragen neu.json` adds it.

## Notation

- `{0}`, `{1}` … are inserted values; their order may change.
- `{1:e=s}` selects an ending: if the German text has "e" (Gerät**e**), it becomes "s". Several: `{1:e=s,en=s}`.
- `<b>`, `<a>`, `<code>`, `<small>` … must occur equally often in the translation.

Inputs, `<pre>`, `<textarea>`, `.mono` and elements with `translate="no"` are not translated.
Limitation: if a device or user has exactly the same name as a text of the interface (for example "Telefon"), the translation
appears there too; the stored value is always the original name.

## Android app

Texts in the source code are German, as `L("… {0}", value)`; translations are in `softphone/android/app/src/main/assets/sprachen/<code>.json`.
`python3 tools/sprachen/android.py` shows what is missing or displayed without `L(…)`; `… android.py en --eintragen neu.json` adds it.
Another language: one more JSON file and a line in `res/xml/sprachen.xml`; the choice in the app appears by itself.
