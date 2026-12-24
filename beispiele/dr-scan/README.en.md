# DR-Scan

*[Deutsch](README.md)*

Native Mac app (Apple silicon) with its own driver for the Canon DR-C225W over Wi-Fi, plus flatbed scanning and a printer driver for the EPSON ET-2870. No Canon or Epson software needed.

- Lives in the menu bar: icon with status, “Scan” and “File …”; the window opens when needed, and only then the app appears in the Dock. Starts at login (can be switched off in the menu). Without an open window it only queries the scanner when the menu is opened.
- Finds the scanner via Bonjour (`_scanner._tcp`), remembers its address and keeps trying on poor Wi-Fi. The address can also be entered manually.
- Choosing a scanner: click the device name in the window. The Epson is found via `_uscans._tcp` and speaks eSCL (`Sources/DRScan/Escl.swift`); one page per scan, more with “Scan more pages”.
- More scanners as plugins: double-click `Name.drscanner` or choose “Import plugin …” (menu at the device name, settings). Network scanners with AirScan/eSCL only need a small JSON file, others their own program. Guide and templates: [`plugins`](plugins/README.en.md).
- Printer EPSON ET-2870 (settings, “Set up”, asks for an administrator): see below.
- Colour, greyscale, black and white; 200, 300, 600 dpi; single or double sided; blank page removal, straightening, searchable PDF.
- “File …”: local folder (default `~/Documents/Rechnungen/{Jahr}`, `{Jahr}` = year), Paperless-ngx (token in the keychain).
- Fax via [Telrise](../../README.en.md): enter the destination, choose your own fax, send; the app reports the result. Example for the [fax API](../../docs/fax-api.en.md), see `Sources/DRScan/Fax.swift`. Paste the key from your user page under “Settings”, “Fax via Telrise”.
- Printer “Telrise Fax” (settings, “Set up”): print from any program, choose number and fax in the window, send. macOS hands the PDF to `127.0.0.1:19104`, the app must be running; printer description `drucker/TelriseFax.ppd`, code `Sources/DRScan/Faxdrucker.swift`.
- “Share” button with the macOS share menu (AirDrop, Mail, Messages …).
- More destinations, freely configurable (Settings): folders (`{Year}`, `{Month}`), email (recipient, subject, text; opens the draft in the mail app), website (separate window, the PDF is provided on “Choose file”, only to the configured domain; the user signs in and submits), “Send to” (a fixed app or the share menu). Handing over does not count as saved.

Example app for Telrise, not affiliated with Canon or Epson. Your own values (bundle ID, upload) go into `Lokal.sh`, template `Lokal.sh.example`.

Build: `./bauen.command`, add `INSTALL=1` to copy it to `/Applications`. With `FAX=1` it builds “Telrise Fax”: printer and fax only, without the scanner (version in `drucker/VERSION`). For Windows: [`softphone/windows/fax`](../../softphone/windows/README.en.md). Testing without the UI: see `Sources/DRScan/Befehlszeile.swift`.

## Printer driver for the EPSON ET-2870

`epson/ET-2870.ppd` (printer description) and `epson/rastertoescpr.c` (filter: CUPS raster to ESC/P-R, Apple silicon only). “Set up” copies the filter to `/Library/Printers/DR-Scan/` and creates the queue `EPSON_ET_2870_DRScan`; it prints via `ipps://EPSON<…>.local/ipp/print` using `application/vnd.epson.escpr`. Compared with AirPrint it adds Epson media types, brightness, contrast and saturation; the printer has no draft mode for plain paper. The filter is our own code, the command sequence matches Epson's open Linux driver `epson-inkjet-printer-escpr` (compared for A4 in colour and greyscale).

## DR-C225W protocol

`POST http://<scanner>/cgi-bin/cgiscsi`, body `c=<CDB, 12 bytes hex>` plus `&i&dl=<n>` (read) or `&o&d=<hex>&dl=<n>` (write), plus `&a=<ID, 12 hex digits>`. Response: data, 14 bytes sense, 4 bytes status.

Sequence: windows 0 and 1 (`24`), modes (`d6`, pages 30, 32, 36), feed (`31 01`), scan (`1b`), read (`28`), eject (`31 00`). Each page arrives as one JPEG; the end of a page is signalled by sense with ILI (`20`), the end of the stack by `3a00`. JPEG quality is byte 33 of the window descriptor, byte 32 must be 0. Errors: `8000` jam, `8001` cover open, `8101` double feed.

Several Macs: each has its own ID (`a=`). Before scanning the app reserves the scanner (`16`) and releases it afterwards (`17`); meanwhile all other IDs get sense key 2 with `8000`. In a test the reservation had not expired after 50 s. If a Mac fails during a scan, DR-Scan releases it on its next start there; otherwise switch the scanner off and on.
