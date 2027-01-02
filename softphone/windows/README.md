**Deutsch** · [English](README.en.md)

# Telrise Softphone für Windows

Win32-App (C++20, MSVC) auf derselben SIP-Schicht wie iPhone und Mac: baresip/libre mit der C-Schicht
`../third_party/telrisesip`. Sie verhält sich wie die Mac-App über Kamailio: Hauptfenster „Anrufe“ mit Knopf in der Taskleiste, Symbol im
Infobereich und Anruf-Fenster unten rechts.

| | |
|---|---|
| Anmeldung | über das Gateway (Kamailio), Pool `MOB<Nummer>`, eigener Gerätename aus telrise, TLS wenn telrise es anbietet, sonst TCP; RFC 5626 (`sipnat=outbound`) und feste `+sip.instance` |
| Audio | WASAPI (baresip-Modul `wasapi`), G.722, G.711 A/µ, Opus; SRTP (SDES) zum Gateway |
| Video | H.264 (Constrained Baseline, packetization-mode=1) über die Codecs von Windows (Media Foundation), Kamera über Media Foundation (`telrisevideo_win.cpp`). **Videoanruf** über das Kamera-Feld rechts am Knopf „Anruf“ (wie am Mac; der Knopf selbst ruft ohne Video an); Adressen (name@domain, z. B. Webex) bekommen Video immer angeboten. Videofenster mit eigenem Bild, Vollbild (Doppelklick/F11), Video an/aus. Einstellungen: Video an/aus, Kamera. H.265 zwischen Telrise-Apps nur mit den „HEVC-Videoerweiterungen“ aus dem Store (umgeschaltet in `telrisesip.c`, siehe `telrisecodec.h`), sonst H.264. |
| Videofenster | Ersetzt im Videogespräch das Anruf-Fenster: Leiste oben mit Name, Dauer und Knöpfen (Stumm, Halten, Aufnahme, Video an/aus, Teilen, Tasten, Vollbild, Auflegen), schwebt über anderen Fenstern. Beim Teilen schrumpft es zu einer Leiste oben in der Mitte (Bild aufklappbar) und ist vom geteilten Bild ausgenommen. Schließen bringt das Anruf-Fenster zurück |
| Video zuschalten | Einstellung „Video im Gespräch zuschaltbar“ (Standard an; mit dem 8845 getestet, Gigaset und sipgate noch nicht): Anrufe ohne Video bieten Video ruhend an (`m=video` mit `a=inactive`, `telrisesip_dial_idle_video`), „Video einschalten“ schickt dann ein re-INVITE. Ohne die Einstellung geht Video nur in Videoanrufen (Kamera-Feld, Anrufliste „Videoanruf“) |
| Eingehend | Anruf-Fenster mit **Voicemail** (302 an die Voicemail-Nummer), **Ablehnen** (603), **Annehmen**, Klingelton `Ring01.wav` |
| Im Gespräch | **Stumm**, **Halten** (re-INVITE mit `Call-Info: <urn:x-cisco-remotecc:hold>`, meldet `/client/v1/held`), **Aufnehmen**, **Mehr …** (Wähltastatur, Videofenster, Bildschirm teilen), **Auflegen** |
| Aufnahme | Wie am Mac: Kennt der telrise-recorder das Gespräch (`/client/v1/calls`), schaltet der Knopf die Aufnahme dort (`POST /client/v1/calls/<id>`); sonst (interne Gespräche) nimmt die App lokal als WAV auf (`Musik\Telrise Softphone Aufnahmen\<Datum> <Nummer>.wav`, abschaltbar) |
| Voicemail und Aufnahmen | Reiter „Voicemail“ (Menü: „Voicemail und Aufnahmen“, hieß vor dem Chat „Nachrichten“): Voicemail (`/client/v1/voicemail`) und Aufnahmen des telrise-recorders (`/client/v1/recordings`, mit Abschrift) plus lokale Aufnahmen. Abspielen (MCI, Zwischenspeicher `%TEMP%\telrise-media`), Rückruf, gehört/neu, Löschen. Abgespielte Voicemail gilt als gehört. Zahl neuer Voicemails im Reiter und im Menü des Symbols |
| Bildschirm teilen | Nur bei Videogesprächen, über **Mehr …** → Bildschirm (jeder Monitor) oder ein Fenster. Quelle `telrisescreen` in `telrisevideo_win.cpp` (GDI, 10 Bilder/s, höchstens 1920×1080, Fenster per `PrintWindow`), „Teilen beenden“ schaltet zurück auf die Kamera. Weitere Anrufe gehen beim Teilen an die Voicemail. Wird das geteilte Fenster geschlossen, endet das Teilen. In der Leiste: Mauszeiger hervorheben und Markieren (Stift, Textmarker, Pfeil, Rahmen; dauerhaft oder 2 bis 60 s; Esc beendet), `ui_markieren.cpp` |
| Tischtelefon | Einstellung „Anrufe über das Tischtelefon führen“: Wählen schickt `Dial:` per Cisco XML (`POST http://<telefon>/CGI/Execute`, Zugang von telrise wie am Mac) an das Telefon, Status über `SUBSCRIBE presence` auf dessen Nebenstelle. Anruf-Fenster mit Annehmen/Ablehnen/Halten/Auflegen (Tasten wie am Mac: `Key:Speaker`, `Key:Hold`, `Key:Soft3`), Ziffern im Gespräch als `SendDigits`, Aufnahme über den telrise-recorder. Videoanrufe und Adressen wählt weiter die App |
| Logitech-Tastatur für Cisco | UC Keyboard K725-C (USB `046D:B321`), ohne Treiber und Einstellung: Hörer mit Schallwellen nimmt an und legt auf, Voicemail-Taste weist an die Voicemail ab (sonst Reiter „Voicemail“), Hörer/Headset/Lautsprecher nehmen an und legen den Ton bis zum Gesprächsende auf ihr Gerät, dazu Halten, Mikrofon und Kamera; das Display zeigt Name, Nummer, Zustand und Dauer, in Ruhe Name und Uhrzeit (`tastatur.cpp`) |
| Kontakte | Namen zu Nummern aus einer vCard-Datei (`.vcf`, Export aus Outlook, Google oder iCloud; Einstellungen → Kontakte). Nummernvergleich wie am Mac (+49/0049/0, Amtsholung), sonst letzte 8 Ziffern. Anzeige im Anruf-Fenster, in der Mitteilung „Verpasst“ und bei Voicemail und Aufnahmen |
| Übernehmen | Hält ein anderes Gerät derselben Nummer, kommt die Meldung über den Long-Poll `/client/v1/events` (`type: held`), Knopf **Übernehmen** (INVITE mit Replaces) |
| Kollegen | Reiter „Kollegen“ (Hauptfenster und Infobereich-Menü): Besetztanzeige der internen Anschlüsse (Punkt in Zustandsfarbe, Name, Nummer, Zustand), Doppelklick wählt, Kontextmenü **Heranholen** (nur bei „klingelt“), **Ausblenden**/**Einblenden**, Häkchen **Unsichtbar**. Die Liste kommt von `/client/v1/praesenz`, Änderungen über den Long-Poll (`praesenz`), nur bei sichtbarem Fenster |
| Nachrichten | Reiter „Nachrichten“ (Hauptfenster und Infobereich-Menü, nur wenn telrise den Chat meldet: `info.chat`; Zahl ungelesener in Klammern): Chat mit internen Anschlüssen, die eine App haben (Liste links, Verlauf rechts, Eingabe unten, **Neue Nachricht** aus `/client/v1/chat/ziele`). Enter sendet, Strg+Enter neue Zeile, höchstens 2000 Zeichen (Unicode-Scalars wie der Server). Status ✓ gesendet, ✓✓ zugestellt, ✓✓ gelesen. Änderungen kommen über den Long-Poll (`type: chat`, ohne Text), die App holt dann `seit=<stand>` seitenweise. Neue Nachricht: Infobereich-Meldung, im Gespräch mit `NIIF_NOSOUND`. Logik in `src/chat_logik.h`, Test ohne Windows: `sh tests/run_chat_logik_test.sh` |
| Wählen | Reiter „Telefon“ im Hauptfenster (Strg+D, Klick aufs Symbol oder den Taskleisten-Knopf): Nummer oder Adresse, Tasten mit Buchstaben, langes Drücken von 0 oder * gibt „+“, leer + Anruf = Wahlwiederholung, **Voicemail** (wählt die Voicemail-Nummer); `tel:`/`sip:`/`callto:`-Links |
| Reiter | Ein Fenster wie am Mac: Telefon, Anrufliste, Voicemail, Kollegen, Nachrichten (Chat) sowie Zahnrad (Einstellungen) und Protokoll rechts erscheinen als Reiter im Hauptfenster, auch aus dem Menü des Infobereichs; keine eigenen Fenster mehr. Jeder Reiter hat seine Größe (Telefon und Einstellungen fest, die übrigen mit der Maus änderbar, gemerkt unter `HKCU\Software\Telrise Softphone\Fenster`). Esc, Abbrechen und Speichern führen zurück zum Reiter Telefon |
| Sprache | Deutsch oder Englisch, ab Werk wie Windows (Deutsch, wenn Windows auf Deutsch steht, sonst Englisch); wählbar oben in den Einstellungen, gilt nach einem Neustart der App. Weitere Sprache: siehe „Aufbau“ |
| Sonstiges | Autostart, Neuanmeldung nach Netzwechsel und Ruhezustand, Protokoll (inkl. SIP) in `%APPDATA%\Telrise Softphone\telrise.log` |

Noch nicht: Lobby-Mitteilungen von Jitsi. Windows-Kontakte (Outlook/Personen-App) direkt lesen geht für
Desktop-Apps nicht ohne Paketidentität, deshalb die vCard-Datei.

## Taskleiste

Das Hauptfenster „Anrufe“ hat einen eigenen Knopf in der Taskleiste. Schließen (X oder Esc) minimiert es nur, der
Knopf bleibt. Beim Autostart liegt es minimiert dort. Beendet wird die App über das Menü des Symbols im
Infobereich.

Dauerhaft anheften geht unter Windows nur von Hand, Apps dürfen sich nicht selbst anheften:
* **Taskleiste:** Rechtsklick auf den Knopf → **An Taskleiste anheften**. Ein Klick auf den angehefteten Knopf
  startet die App bzw. holt das Fenster der laufenden nach vorn.
* **Symbol im Infobereich immer sichtbar:** Windows 11 → Einstellungen → Personalisierung → Taskleiste →
  **Andere Symbole der Taskleiste** → Telrise Softphone einschalten (Windows 10: „Symbole für die Anzeige auf der Taskleiste
  auswählen“). Alternativ das Symbol aus dem Überlaufbereich (˄) in die Leiste ziehen.

## Bauen

Voraussetzungen (einmalig):

```powershell
winget install --source winget Git.Git
winget install --source winget Microsoft.VisualStudio.2022.BuildTools --override "--quiet --wait --add Microsoft.VisualStudio.Workload.VCTools --includeRecommended"
```

Dann im Repo:

```powershell
powershell -ExecutionPolicy Bypass -File softphone\windows\build.ps1
```

* Beim ersten Mal holt das Skript die Quellen (feste Versionen aus `third_party/fetch.sh`, mit `patches/`) nach
  `third_party/src/`, baut OpenSSL über vcpkg (`third_party/src/vcpkg`, dauert einige Minuten) und danach
  libg722, Opus, libre und baresip (statisch, `/MT`) nach `softphone/windows/build/deps`.
* Video ist eingeschaltet (`TELRISE_VIDEO=ON` in `CMakeLists.txt`). Klappt es beim Bauen nicht, lässt sich die
  Fassung ohne Video mit `-DTELRISE_VIDEO=OFF` bauen (nimmt `telrisevideo_stub.c`).
* `-Deps` baut die Abhängigkeiten neu (z. B. nach Änderungen an `patches/`; das passiert auch automatisch, wenn
  `patches/` oder `fetch.sh` neuer sind), `-Debug` die App als Debug-Build.
* Ergebnis: `softphone\windows\build\app\Telrise.exe` plus `cacert.pem` (Wurzelzertifikate für TLS). Beide
  Dateien zusammen weitergeben bzw. in einen Ordner kopieren. Weitere DLLs braucht die App nicht.
* Build-Nummer = Anzahl der Commits (wie bei iOS/Mac), `+` am Hash bei uncommitteten Änderungen.

## Outlook: Konferenz im Termin

`outlook/` ist ein Add-in für das klassische Outlook, das Gegenstück zum Plugin im Apple-Kalender (`../TelriseMacJitsi`): Im Termin
fügt der Knopf **Konferenz** einen freigegebenen Raum der Audio- oder Videobrücke oder ein Jitsi-Meeting hinzu. Adresse und Schlüssel
liest es aus den Einstellungen der App (`HKCU\Software\Telrise Softphone`). Das neue Outlook lädt keine COM-Add-ins,
dafür gibt es in Telrise auf der Benutzerseite die Karte „Konferenzen im Kalender“ (Web-Add-in, `outlook_web.py`).

```powershell
powershell -ExecutionPolicy Bypass -File softphone\windows\outlook\build.ps1                    # MSI nach build\outlook
powershell -ExecutionPolicy Bypass -File softphone\windows\outlook\build.ps1 -Veroeffentlichen  # dazu Vorabversion outlook-<Build>
```

Oder vom Mac aus, ohne GitHub-Anmeldung unter Windows: `softphone/windows/outlook/veroeffentlichen.sh` (`UPLOAD=0`: nur bauen).

Gebaut wird mit dem `csc.exe` aus Windows (C# 5), signiert wie die App. Lädt Outlook das Add-in nicht: Datei → Optionen → Add-Ins.

## Telrise Fax: Drucker statt Papier

`fax/` ist ein eigenes Programm mit dem Drucker „Telrise Fax“: Wer darauf druckt, gibt im Fenster die Zielnummer ein, wählt sein Fax
und sendet über die [Fax-API](../../docs/fax-api.md). Der in Windows enthaltene Treiber „Microsoft Print To PDF“ schickt das PDF an
`127.0.0.1:19104`, dort nimmt es das Programm an. Das MSI legt den Drucker an und entfernt ihn (Administratorrechte). Sind zwei
Benutzer gleichzeitig angemeldet, bekommt der die Aufträge, dessen Programm zuerst lief. Die Mac-Fassung baut
[`beispiele/dr-scan`](../../beispiele/dr-scan/README.md) mit `FAX=1`.

```powershell
powershell -ExecutionPolicy Bypass -File softphone\windows\fax\build.ps1      # MSI nach build\fax
```

Beide bauen, signieren und als Vorabversion `fax-<Build>` veröffentlichen (auf dem Mac): `softphone/windows/fax/veroeffentlichen.sh`

## Automatische Updates

`updater\AppDropUpdater.ps1` hält die App im Hintergrund aktuell (Gegenstück zum AppDropUpdater am Mac). Installieren mit
`AppDropUpdater-Windows.msi` vom Server oder aus dem Repo, beides ohne Administratorrechte:

```powershell
powershell -ExecutionPolicy Bypass -File softphone\windows\updater\AppDropUpdater.ps1 -Einrichten -Server https://apps.example.com
```

* Geplante Aufgabe `AppDropUpdater` des angemeldeten Benutzers, stündlich, ohne Fenster. Kein Windows-Dienst, weil die MSIs je
  Benutzer installieren.
* Aktualisiert jedes MSI des Servers, das hier schon installiert ist (gleicher UpgradeCode) und eine höhere Version hat. Neue
  Programme installiert er nie.
* Installiert nur, was gültig und mit demselben Zertifikat signiert ist wie die installierte `Telrise.exe` (sonst `-Zert`).
  Bei einem Zertifikat einer öffentlichen Stelle zählen Name und Aussteller, eine Erneuerung ändert also nichts. Wechsel des
  Zertifikats: siehe unten.
* Klingelt oder läuft ein Gespräch, wartet er bis zum nächsten Lauf.
* Protokoll: `%LOCALAPPDATA%\Programs\AppDropUpdater\updater.log`. Entfernen: dasselbe Skript mit `-Entfernen`.
* Das MSI baut und signiert `updater\build-msi.ps1 -Server https://…` (nur Bordmittel, vorher committen), hochgeladen wird von
  Hand. Per MSI installiert aktualisiert er sich darüber selbst; aus dem Repo eingerichtet nicht, dann `-Einrichten` wiederholen.
* Auf anderen PCs muss ein selbstsigniertes Zertifikat vertrauenswürdig sein (`Telrise-Softphone-Signatur.cer`), sonst lehnt er alles ab.

### Bauen und signieren, ohne dass jemand angemeldet ist

Den Schlüssel in `CurrentUser\My` gibt Windows nur in der angemeldeten Sitzung frei. Liegt dasselbe Zertifikat zusätzlich im Speicher
des Rechners (`LocalMachine\My`), bauen und signieren die Skripte unter dem SSH-Konto weiter, wenn niemand angemeldet ist
(erzwingen: `OHNE_SITZUNG=1`). Einmalig: das Zertifikat in der Sitzung als PFX mit Kennwort exportieren, als Administrator mit
`Import-PfxCertificate -CertStoreLocation Cert:\LocalMachine\My` einspielen (ohne `-Exportable`) und die PFX-Datei löschen. Danach kann
auf diesem Rechner jeder Administrator damit signieren. Auf dem Baurechner installiert wird die App nur mit angemeldeter Sitzung.

### Vom selbstsignierten Zertifikat zu einem gekauften (z. B. Certum)

Die Reihenfolge ist wichtig, sonst nehmen die installierten Updater nichts mehr an:

1. Zertifikat auf dem Baurechner bereitstellen. Bei Certum (Schlüssel in der Cloud) SimplySign Desktop in der Sitzung des
   angemeldeten Benutzers starten und anmelden. Fingerabdruck ablesen: `Get-ChildItem Cert:\CurrentUser\My -CodeSigningCert`
2. Updater noch einmal mit dem **alten** Zertifikat bauen, das neue als Nachfolger nennen, und auf den Server hochladen:
   `updater\build-msi.ps1 -Server https://… -Zert <alt> -Nachfolger <neu>`
3. Warten, bis alle PCs diesen Updater haben (er sieht stündlich nach). Aus dem Repo eingerichtete Updater von Hand ersetzen.
4. In `Lokal.xcconfig` bei `TELRISE_WIN_ZERT` den neuen Fingerabdruck eintragen, in `NEUES.md` und `NEUES.en.md` (auch `fax/` und
   `outlook/`) die Hinweise auf das selbstsignierte Zertifikat ändern und wie gewohnt veröffentlichen.

Nach einer Erneuerung (spätestens alle 460 Tage) nur den Fingerabdruck in `Lokal.xcconfig` ändern. Ob das Signieren gerade geht:
`signieren.ps1 -Pruefen`. Ein Wechsel des Namens oder der Stelle ist wieder ein Wechsel mit `-Nachfolger`.

## Einrichten

1. **telrise → Tab Softphone → Mobilgeräte**: ein Gerät für den PC anlegen (z. B. `MOBpc` mit der Nummer).
2. Telrise Softphone starten → **Einstellungen**: telrise-Adresse, App-Schlüssel, Nebenstelle, Gerätename.
   **Speichern** holt alles Weitere von telrise und meldet an. Der Status steht unten im Fenster und im
   Tooltip des Symbols.
3. Optional **Standard-App für Anrufe …**: unter Windows → Standard-Apps Telrise Softphone für `TEL` wählen.

Die Einstellungen liegen in der Registry unter `HKCU\Software\Telrise Softphone`. App-Schlüssel und SIP-Passwort sind
dort mit DPAPI verschlüsselt, also nur für diesen Windows-Benutzer lesbar.

## Firewall

Windows fragt beim ersten Start, ob Telrise Softphone im Netzwerk kommunizieren darf. Für **private Netzwerke** zulassen.
RTP läuft über UDP 30000–30999, die Anmeldung als ausgehende TCP/TLS-Verbindung zum Gateway.

## Kamera

Windows lässt Desktop-Apps nur an die Kamera, wenn Einstellungen → Datenschutz und Sicherheit → Kamera →
**Desktop-Apps den Zugriff auf die Kamera erlauben** eingeschaltet ist. Sonst meldet das Protokoll
„Kamera … öffnen“ mit einem Fehler, und die Gegenstelle sieht kein Bild (Ton und Bild der Gegenstelle gehen trotzdem).

## Aufbau

```
build.ps1            Quellen holen, Abhängigkeiten + App bauen (MSVC, CMake, Ninja aus den Build Tools)
CMakeLists.txt       App; telrisesip.c mit den Definitionen von libre (re-config.cmake)
src/main.cpp         Start, eine Instanz, tel:-Links an die laufende Instanz
src/app.cpp          Hauptfenster (unsichtbar), Infobereich, Protokoll, Netz-/Ruhezustands-Ereignisse
src/sip.cpp          Konto, Anrufe, Halten/Übernehmen, Long-Poll /client/v1/events (wie SIPManager.swift)
src/http.cpp         /client/v1/... über WinHTTP, Ausweichen auf den Gateway-Namen (wie ClientAPI.swift)
src/settings.cpp     Registry, DPAPI, Autostart, URL-Handler
src/sprache.cpp      Sprachen der Oberfläche: T(L"…") im Quelltext, Übersetzungen in src/sprache_<kürzel>.inc (Anleitung in sprache.h)
src/ui_dialpad.cpp   Hauptfenster „Anrufe“ (Wähltastatur, Taskleisten-Knopf)
src/ui_video.cpp     Videofenster (Bild der Gegenstelle, eigenes Bild, Vollbild)
src/ui_media.cpp     Fenster „Nachrichten“ (Voicemail, Aufnahmen; wie MediaLibrary.swift)
src/recording.cpp    Aufnahme-Knopf: telrise-recorder oder lokal (wie RecordingController.swift)
src/deskphone.cpp    Tischtelefon: Cisco XML Execute, Status über presence (wie DeskPhoneController.swift)
src/tastatur.cpp     Logitech-Tastatur für Cisco: Anruftasten und Display (HID)
src/contacts.cpp     Namen zu Nummern aus einer vCard-Datei (wie ContactLookup.swift)
src/ui_*.cpp         Anruf-Fenster, Anrufliste, Einstellungen, Protokoll
../third_party/telrisesip/telrisevideo_win.cpp  Video: Kamera, H.264-Kodierer/-Dekodierer (Media Foundation), Anzeige
../third_party/telrisesip/telrisevideo_stub.c   Video-Funktionen ohne Video (TELRISE_VIDEO=OFF)
```
