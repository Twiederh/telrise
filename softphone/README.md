**Deutsch** · [English](README.en.md)

# Telrise Softphone (iPhone, iPad, Mac, Windows, Android)

Die Apps der Telefonanlage Telrise. SIP und RTP laufen über **baresip** (C-Schicht `telrisesip` in
[`third_party/`](third_party/)). Die Apps melden sich an Kamailio der Anlage an, die Medien laufen über rtpengine.
Verwaltet werden die Geräte in der Weboberfläche der Anlage.

| | iPhone / iPad | Mac | Windows | Android |
|---|---|---|---|---|
| Oberfläche | Telefon-App von iOS (CallKit) plus Tabs Telefon, Kollegen, Nachrichten | Menüleiste mit Reitern, Call-Toast | Hauptfenster mit Reitern, Infobereich | eigene App |
| Eingehend | VoIP-Push (APNs), auch wenn die App schläft | Anmeldung mit Keepalive | Anmeldung mit Keepalive | Push (FCM) |
| Verschlüsselung | TLS 5061 und SRTP | TLS, SRTP | TLS, SRTP | TLS, SRTP |
| Audio | G.722, G.711, Opus | wie iOS | wie iOS | wie iOS |
| Video | H.264, zwischen Telrise-Apps H.265 | wie iOS, Bildschirm teilen | wie iOS (Media Foundation, H.265 mit den „HEVC-Videoerweiterungen“), Bildschirm teilen | H.264, zwischen Telrise-Apps H.265 |

Gemeinsam: Halten und Übernehmen zwischen allen Geräten einer Nummer, Voicemail und Aufnahmen, Besetztanzeige
(„Kollegen“), Chat, Anrufe an Adressen (`name@domain`). iPhone, iPad, Mac und Android melden sich außerdem an einem
Zweitserver an (Redundanz).

Sprachen: iPhone, iPad, Mac, Windows und Android auf Deutsch und Englisch, ab Werk wie das Gerät, umstellbar in den Einstellungen
der App (iPhone: Einstellungen → Apps → Telrise Softphone). Texte für iPhone und Mac: im Quelltext deutsch, Englisch in
[`Shared/Localizable.xcstrings`](Shared/Localizable.xcstrings); was fehlt, zeigt nach dem Bauen `python3 ../tools/sprachen/apps.py`.
Für Android: [`assets/sprachen/en.json`](android/app/src/main/assets/sprachen/en.json), geprüft mit `python3 ../tools/sprachen/android.py`.

## Architektur

```
┌──────────────┐  SIP TLS 5061 / TCP 5062  ┌───────────┐       ┌──────────┐
│ App          │──────────────────────────▶│ Kamailio  │──────▶│ Asterisk │──▶ Leitungen
│ iOS/Mac/Win/ │◀──── RTP/SRTP ───────────▶│ rtpengine │       └──────────┘──▶ Tischtelefone
│ Android      │◀── Push (APNs/FCM) ───────│ push-relay│ (eigener Schlüssel oder zentraler Push-Dienst)
└──────┬───────┘                           └───────────┘
       │ HTTPS /client/v1 (App-Schlüssel)
       └──────────────────────────▶ Telrise (Weboberfläche)
```

* In der App stehen nur **Nebenstelle**, **Adresse der Anlage** und **App-Schlüssel**. Alles Weitere (Gateway, Server,
  Voicemail-Nummer, Push-Schlüssel) holt sie über `/client/v1/info`.
* Von unterwegs meldet sich die App über den Namen des Gateways an, bei einem Proxy am Rand über diesen.
* Schläft die iOS-App, weckt Kamailio sie über den push-relay und wartet bis zu 30 s auf die Anmeldung.

## Einrichtung

1. Weboberfläche der Anlage: App-Gerät für den Anschluss anlegen (QR-Code oder App-Schlüssel kopieren).
2. Für iPhones: im Tab Einstellungen einen APNs-Schlüssel hochladen oder den zentralen Push-Dienst eintragen.
3. In der App Nebenstelle, Adresse und App-Schlüssel eintragen (oder den QR-Code scannen). Zum Testen `*43` wählen.

## Bauen

```bash
cd softphone
zsh build.command                # erzeugt die Xcode-Projekte und baut iOS + macOS
ONLY=mac zsh build.command       # nur eine Plattform
SIGN=1 zsh build.command         # iOS signiert
CARPLAY=1 zsh build.command      # iOS mit CarPlay (erst nach Freigabe durch Apple, siehe unten)
TESTFLIGHT=1 zsh build.command   # iOS zu TestFlight (API-Schlüssel in ~/.appstoreconnect)
WEITERGABE=1 zsh build.command   # Mac-DMG mit Developer ID für andere Macs
```

`build.command` holt und baut baresip, libre, opus, libg722 und OpenSSL über `third_party/fetch.sh` und
`third_party/build.sh`, wenn das Framework fehlt. Build-Nummer = Anzahl der Commits.

Windows: siehe [`windows/README.md`](windows/README.md). Outlook-Add-in: `windows/outlook/`. Android: Ordner [`android/`](android/).

### Android Auto

```bash
cd softphone/android
./gradlew assembleRelease             # Chat-Mitteilungen im Auto vorlesen und beantworten, immer enthalten
./gradlew assembleRelease -Pauto=1    # dazu Kollegen, Anrufe, Voicemail und Nachrichten auf dem Bildschirm, Anrufe im Auto annehmen
```

Google nimmt Apps mit eigener Oberfläche für Anrufe und Nachrichten im Auto bisher nur in internen und geschlossenen Tests an
(Beta). Ein Build mit `-Pauto=1` darf deshalb nicht in offene Tests oder in den Play Store. Ein selbst installiertes APK
zeigt Android Auto nicht, auch nicht mit „Unbekannte Quellen“: Der Schalter gilt nicht für Apps mit der Car App Library. Die App
muss aus dem Play Store kommen, also über den internen Test. Vorher ein selbst installiertes APK deinstallieren (andere Signatur,
die Einstellungen gehen verloren). In der App-Übersicht von Android Auto steht Telrise zweimal; ein Symbol öffnet die Oberfläche
im Auto, das andere nichts. Code: `app/src/auto/` (`Auto.kt` Oberfläche, `Telekom.kt` Gespräche).

### Apple Watch

Die Uhr-App (ab watchOS 10) wird mit der iPhone-App gebaut und installiert. Sie ist eine Fernbedienung: Kollegen,
Anrufliste, Voicemail, Wähltastatur, Nicht stören, Anrufe ablehnen, auflegen, stumm schalten und halten. Ist das iPhone
gesperrt, meldet die Uhr eingehende Anrufe. Angenommen und gesprochen wird am iPhone oder an dessen Headset; beim Wählen
von der Uhr klingelt ein gesperrtes iPhone zuerst selbst (Vorgabe von iOS). Alles läuft über das iPhone, die Uhr hat keine
Zugangsdaten und braucht keine eigene Verbindung zur Anlage.

### Apple Developer Portal (einmalig)

* App-ID `org.telrise.softphone` (Push Notifications, App Groups), App Group `group.org.telrise.softphone`.
* `org.telrise.softphone.mac` für den Mac (App Groups).
* `org.telrise.softphone.watchkitapp` für die Apple Watch, ohne besondere Berechtigungen (legt Xcode beim Signieren selbst an).
* Eigene Bundle-IDs und Team in `Lokal.xcconfig` (Vorlage `Lokal.xcconfig.example`).
* CarPlay: unter <https://developer.apple.com/contact/carplay/> für eine Kommunikations-App (VoIP) beantragen. Nach der Freigabe in der
  App-ID CarPlay und Siri einschalten und mit `CARPLAY=1` bauen, auch zusammen mit `TESTFLIGHT=1`. Ohne den Schalter fehlt CarPlay in der App.
  Im Auto gibt es Kollegen, Anrufe, Voicemail und Nachrichten (`Telrise/App/CarPlay.swift`), das Gespräch zeigt iOS. Nachrichten liest Siri vor
  und nimmt Diktate an (`SiriNachrichten.swift`), auch ohne Auto. Siri kann anrufen und die Anrufliste durchsuchen (`SiriAnruf.swift`). Beispielsätze für Siri: `SiriSaetze/`.

## Ordner

```
project.yml / project-mac.yml   XcodeGen (iOS / macOS)
build.command                   erzeugen + bauen (Logs in build-logs/)
Telrise/Core/                   gemeinsam: SIPManager, ClientAPI, Chat, Kollegen, Push-Schlüssel
Telrise/UI/                     iOS-Oberfläche
TelriseWatch/                   Apple-Watch-App, steckt in der iPhone-App (Gegenstück Telrise/App/UhrBruecke.swift)
TelriseMac/                     Menüleisten-App, Call-Toast, Wähltastatur, Bildschirm teilen
third_party/                    baresip, libre, Patches, C-Schicht telrisesip, Tests
windows/                        Win32-App (C++), Outlook-Add-in in windows/outlook/
android/                        Android-App (Android Auto: app/src/auto/)
tests/                          Tests ohne Xcode
```
