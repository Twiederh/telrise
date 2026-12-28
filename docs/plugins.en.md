[Deutsch](plugins.md) · **English**

# Plugins and language packs

Features for special cases live next to Telrise as a plugin, further languages as a language pack. Both are ZIP files, uploaded in
the “Modules” tab, card “Plugins”, and can be turned on and off without a restart. Only for the system without CME.

**A plugin is a program with all rights of Telrise.** It can read passwords and calls. That is why it is off after uploading and
turning it on asks for confirmation. After a new version it has to be turned on again. Uploading and turning on only work from the
administration network. Language packs contain no program.

## Writing a plugin

```
python3 tools/plugins/paket.py neu doorgong "Door gong"    # creates doorgong/ from the template
python3 tools/plugins/paket.py packen doorgong             # checks and writes doorgong-1.0.zip
```

`packen` checks like Telrise does on upload and needs its Python packages (`pip install -r requirements.txt`).

The template `beispiele/plugins/vorlage/` works as it is and shows every building block once. A larger example is the door opener
that ships with Telrise in `plugins/tuer/`.

| File | Content |
|---|---|
| `plugin.json` | Description, see below |
| `__init__.py` | `start(p)` hooks the plugin in |
| `static/` | JavaScript and images, available at `/static/plugin/<id>/` |
| `sprachen/en.json` | Translations (German text → translation), one file per language |

### plugin.json

| Field | Meaning |
|---|---|
| `id` | Lowercase letters, digits, hyphen; name of the folder and part of all addresses |
| `art` | `plugin` |
| `api` | `1`, version of this interface |
| `name`, `version`, `autor`, `beschreibung` | Name, version, author and description shown in the “Modules” tab |
| `tab` | Name of its own tab; empty = none |
| `skripte` | Files from `static/` loaded by the interface |
| `suche` | Keywords for the search in the header |
| `nummern` | Places in the settings that hold internal numbers, e.g. `"anschluesse.*"` or `"tueren.*.nummer"`. If an extension gets a different number, Telrise changes it there too |

### What p offers

| Call | Purpose |
|---|---|
| `p.lesen()`, `p.schreiben(d)` | Read and write the settings as one JSON document, included in backup and redundancy |
| `p.verschluesseln(text)`, `p.entschluesseln(value)` | Encrypt and decrypt passwords in the settings |
| `p.anschluesse()` | Extensions of the system (`nummer`, `name`) |
| `p.ereignis(f)` | `f(event)` for every AMI event from Asterisk; must return quickly |
| `p.variable(channel, name)` | Read a variable of a channel |
| `@p.route("/x", ["PUT"])` | Own interface `/api/plugin/<id>/x`, only for signed-in administrators |
| `@p.telefonseite("/x")` | Page on the Cisco phone, `/ipphone/<id>/x` |
| `p.telefonmenue(f)` | Entry under “Services”: `f(ip)` → `(text, address, first)` or `None` |
| `p.telefon_nummern()` | Inside a phone page: numbers of the phone that is asking |
| `p.waehlplan("tueren", f)` | `f()` → doorbells for which `*5` works during a call. There are no other contributions to the dial plan yet |
| `p.neu_schreiben()` | Write the dial plan again after a contribution has changed |
| `p.faden(f, …)`, `p.takt(seconds, f)` | In the background, at regular intervals |
| `p.ende(f)` | Clean up when turned off |
| `p.fehler(Class)` | This exception becomes a message with status 400, `ValueError` always does |
| `p.log(text)` | Line in the log |

`p.app` (Flask) and `p.an` (the phone system) exist too but may change with every version. Telrise does not install extra Python
packages: either what is in the image is enough, or the source is part of the plugin.

The card in the interface is called `plugin-<id>-card`, the tab `#plugin-<id>`. Helpers available: `esc`, `api`, `badge`, `showMsg`.
Write texts in German and add the English ones in `sprachen/en.json`.

### When something goes wrong

Errors in a plugin do not stop the phone system; they appear in the log and, on start, in the card as well. If a plugin takes
Telrise down while starting, it stays off at the next start.

## Language pack

```
python3 tools/plugins/paket.py sprache fr "Français" fr-FR
python3 tools/plugins/paket.py packen sprache-fr
```

The first command creates four dictionaries with all German texts, the second checks placeholders and markup. Empty texts stay
German, so a half-finished pack is already usable. Rules for the texts: `tools/sprachen/README.en.md`.

| File | What for |
|---|---|
| `oberflaeche.json` | Interface, Cisco phones, notifications (required) |
| `protokolle.json` | Logs under “Services and updates” |
| `asterisk.json`, `recorder.json` | E-mails about voicemail, fax and recordings |

### Voicemail prompts

Optional. The pack then adds another voice, selectable under “Voicemail prompts”. The recordings go into `ansagen/` under Asterisk's
names (`vm-youhave.g722`, `digits/7.g722` …), preferably as `.g722` (16 kHz); `.wav16`, `.sln16` and `.wav` (8 kHz) work too. Which ones
Telrise needs and what they say is listed in `asterisk/ansagen/texte_en.json`. Only `vm-gruss`, the general greeting, is required;
anything missing is played in English. `packen` lists what is missing. In `plugin.json`:

```json
"ansagen": {"stimme": "June", "gruss": "Bonjour, vous êtes bien chez {0}. …", "gemini": "Sulafat", "stil": "annonce téléphonique …"}
```

`gruss` is the default text of the greeting, `{0}` the name. With a Gemini key, the voice `gemini` reads it in the style `stil` (both
optional). Free recordings in several languages are available as `asterisk-core-sounds-…` packages in Debian and Ubuntu; mind the licence.

Not included: prompts outside voicemail (conferences, queues, call forwarding), speech recognition and the texts of the apps. New texts of a later version stay German until the pack knows them.

## Two servers

Redundancy synchronises what is turned on and how it is set up, not the files. So upload the package to both servers.
