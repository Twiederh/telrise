# Scanner plugins for DR-Scan

*[Deutsch](README.md)*

A plugin is a folder with the extension `.drscanner` containing the file `plugin.json`. To import it, double-click it in Finder, or click the device name in DR-Scan and choose “Import plugin …”. DR-Scan keeps a copy in `~/Library/Application Support/DR-Scan/Scanner`; remove it in the settings under “More scanners”.

| Template | Purpose |
|---|---|
| `AirScan-Glas.drscanner` | network scanner with AirScan/eSCL, flatbed (uses the first device found) |
| `AirScan-Einzug.drscanner` | the same with a feeder, single or double sided |
| `Vorlage.drscanner` | own program, returns a sample page |

## plugin.json

| Field | Meaning |
|---|---|
| `format` | always `1` |
| `id` | unique; lower-case letters, digits, dot, hyphen; the same `id` replaces the existing plugin |
| `name`, `nameEn`, `version` | display |
| `type` | `escl` (settings only) or `program` (own program) |
| `feeder`, `duplex`, `doubleFeed` | feeder, double sided, double feed detection (`true`/`false`); without `feeder` the device counts as a flatbed |
| `resolutions` | e.g. `[200, 300, 600]` |
| `discovery.service` | Bonjour service: `_uscans._tcp`, `_uscan._tcp` or `_scanner._tcp` (macOS does not allow others for the app) |
| `discovery.txt`, `discovery.contains` | only devices whose TXT entry (default `ty`) contains this text, e.g. `"contains": "HP"` |
| `discovery.command` | `true`: the program searches itself (`find`) |
| `https`, `port`, `path` | `escl` only, otherwise defaults (`https`, announced port, `/eSCL`) |
| `program` | `program` only: file name inside the folder, executable |

The address can always be entered by hand in the app.

## Own program

DR-Scan starts it once per command, the working directory is the plugin. Responses are JSON objects, one per line, on standard output; write them immediately (no buffering). Exit code 0 if all went well. `DRSCAN_LANGUAGE` is `de` or `en`.

| Call | Response |
|---|---|
| `find` | `{"address": "…"}`, 15 s at most |
| `info <address>` | `{"model": "…"}` |
| `status <address>` | `{"paper": true}`; asked every few seconds, 10 s at most |
| `scan <address>` | per page `{"page": "1.jpg", "back": false}` |

`scan` receives the job as one JSON line on standard input: `color` (`color` or `gray`; DR-Scan does black and white itself), `dpi`, `duplex`, `doubleFeed`, `width` and `height` in inches, `folder`. Store pages as JPEG in exactly the requested resolution in `folder`, finish writing, then report them. On cancel SIGTERM is sent, SIGKILL after 10 s. At most 180 s may pass between two lines.

Errors: `{"error": "…", "text": "…"}` with `offline`, `no-paper`, `jam`, `cover-open`, `double-feed`, `busy`, `in-use` (another computer) or `other` (the app then shows `text`).

A program runs with the user's permissions, so DR-Scan warns on import and names who signed it. Sign it with a Developer ID and notarise it before distributing, otherwise macOS blocks downloaded programs.

Testing without importing: `DR-Scan.app/Contents/MacOS/DRScan --plugin <folder.drscanner> [address] [target.pdf]`
