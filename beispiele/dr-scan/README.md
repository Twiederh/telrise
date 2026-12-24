# DR-Scan

*[English](README.en.md)*

Native Mac-App (Apple-Chip) mit eigenem Treiber für den Canon DR-C225W im WLAN. Braucht keine Canon-Software.

- Wohnt in der Menüleiste: Symbol mit Zustand, „Scannen“ und „Ablegen …“; das Fenster öffnet sich bei Bedarf, im Dock steht die App nur solange. Startet bei der Anmeldung am Mac (im Menü abschaltbar). Ohne offenes Fenster fragt sie den Scanner nur beim Öffnen des Menüs ab.
- Findet den Scanner per Bonjour (`_scanner._tcp`), merkt sich die Adresse und versucht es bei schlechtem WLAN weiter. Adresse auch von Hand eintragbar.
- Farbe, Graustufen, Schwarzweiß; 200, 300, 600 dpi; ein- und beidseitig; leere Seiten entfernen, ausrichten, durchsuchbares PDF.
- „Ablegen …“: lokaler Ordner (Vorgabe `~/Documents/Rechnungen/{Jahr}`), Paperless-ngx (Token im Schlüsselbund).
- Fax über [Telrise](../../README.md): Zielnummer eingeben, eigenes Fax wählen, senden; das Ergebnis meldet die App. Beispiel für die [Fax-API](../../docs/fax-api.md), siehe `Sources/DRScan/Fax.swift`. Schlüssel von der Benutzerseite unter „Einstellungen“, „Fax über Telrise“ einfügen.
- Drucker „Telrise Fax“ (Einstellungen, „Einrichten“): aus jedem Programm drucken, im Fenster Zielnummer und Fax wählen, senden. macOS übergibt das PDF an `127.0.0.1:19104`, die App muss laufen; Druckerbeschreibung `drucker/TelriseFax.ppd`, Code `Sources/DRScan/Faxdrucker.swift`.
- Knopf „Teilen“ mit dem Teilen-Menü von macOS (AirDrop, Mail, Nachrichten …).
- Weitere Ablagen frei einstellbar (Einstellungen): Ordner (`{Jahr}`, `{Monat}`), E-Mail (Empfänger, Betreff, Text; öffnet den Entwurf im Mailprogramm), Webseite (eigenes Fenster, das PDF wird bei „Datei auswählen“ übergeben, nur an die eingestellte Domain; anmelden und absenden macht der Benutzer), „Senden an“ (festes Programm oder Teilen-Menü). Übergaben gelten nicht als gesichert.

Beispiel-App zu Telrise, von Canon unabhängig. Eigene Werte (Kennung der App, Hochladen) stehen in `Lokal.sh`, Vorlage `Lokal.sh.example`.

Bauen: `./bauen.command`, mit `INSTALL=1` auch nach `/Applications`. Mit `FAX=1` entsteht „Telrise Fax“: nur Drucker und Fax-Zugang, ohne Scanner (Version in `drucker/VERSION`). Für Windows: [`softphone/windows/fax`](../../softphone/windows/README.md). Prüfen ohne Oberfläche: siehe `Sources/DRScan/Befehlszeile.swift`.

## Protokoll

`POST http://<Scanner>/cgi-bin/cgiscsi`, Inhalt `c=<CDB, 12 Byte hex>` und `&i&dl=<n>` (lesen) oder `&o&d=<hex>&dl=<n>` (schreiben), dazu `&a=<Kennung, 12 Hex-Ziffern>`. Antwort: Daten, 14 Byte Sense, 4 Byte Status.

Ablauf: Fenster 0 und 1 (`24`), Modi (`d6`, Seiten 30, 32, 36), Einzug (`31 01`), Scan (`1b`), Lesen (`28`), Auswurf (`31 00`). Je Seite kommt ein JPEG; das Ende einer Seite meldet Sense mit ILI (`20`), das Ende des Stapels `3a00`. Im Fenster steht die JPEG-Qualität in Byte 33 der Beschreibung, Byte 32 muss 0 sein. Fehler: `8000` Stau, `8001` Deckel offen, `8101` Doppeleinzug.

Mehrere Macs: Jeder hat eine eigene Kennung (`a=`). Vor dem Scan reserviert die App den Scanner (`16`), danach gibt sie ihn frei (`17`); alle anderen Kennungen bekommen solange Sense-Schlüssel 2 mit `8000`. Die Reservierung lief im Test auch nach 50 s nicht ab. Fällt ein Mac mitten im Scan aus, gibt DR-Scan sie beim nächsten Start dort frei, sonst den Scanner aus- und einschalten.
