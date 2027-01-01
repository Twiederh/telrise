[Deutsch](README.md) · **English**

# Telrise Softphone (iPhone, iPad, Mac, Windows, Android)

The apps of the Telrise phone system. SIP and RTP run on **baresip** (C layer `telrisesip` in
[`third_party/`](third_party/)). The apps register with the phone system's Kamailio, media goes through rtpengine. Devices are
managed in the phone system's web interface.

| | iPhone / iPad | Mac | Windows | Android |
|---|---|---|---|---|
| Interface | iOS Phone app (CallKit) plus tabs for phone, colleagues and messages | Menu bar with tabs, call toast | Main window with tabs, notification area | Own app |
| Incoming calls | VoIP push (APNs), even while the app is asleep | Registration with keepalive | Registration with keepalive | Push (FCM) |
| Encryption | TLS 5061 and SRTP | TLS, SRTP | TLS, SRTP | TLS, SRTP |
| Audio | G.722, G.711, Opus | same as iOS | same as iOS | same as iOS |
| Video | H.264, H.265 between Telrise apps | same as iOS, screen sharing | same as iOS (Media Foundation, H.265 with the "HEVC Video Extensions"), screen sharing | H.264, H.265 between Telrise apps |

All of them: hold and take over between all devices of a number, voicemail and recordings, busy status ("Kollegen"), chat,
calls to addresses (`name@domain`). iPhone, iPad, Mac and Android can also register with a second server (redundancy).

Languages: iPhone, iPad, Mac, Windows and Android in German and English, by default the same as the device, changeable in the app's
settings (iPhone: Settings → Apps → Telrise Softphone). Texts for iPhone and Mac: German in the source code, English in
[`Shared/Localizable.xcstrings`](Shared/Localizable.xcstrings); after building, `python3 ../tools/sprachen/apps.py` shows what is missing.
For Android: [`assets/sprachen/en.json`](android/app/src/main/assets/sprachen/en.json), checked with `python3 ../tools/sprachen/android.py`.

## Architecture

```
┌──────────────┐  SIP TLS 5061 / TCP 5062  ┌───────────┐       ┌──────────┐
│ App          │──────────────────────────▶│ Kamailio  │──────▶│ Asterisk │──▶ trunks
│ iOS/Mac/Win/ │◀──── RTP/SRTP ───────────▶│ rtpengine │       └──────────┘──▶ desk phones
│ Android      │◀── push (APNs/FCM) ───────│ push-relay│ (own key or central push service)
└──────┬───────┘                           └───────────┘
       │ HTTPS /client/v1 (app key)
       └──────────────────────────▶ Telrise (web interface)
```

* The app only stores the **extension**, the **address of the phone system** and the **app key**. It fetches everything else
  (gateway, server, voicemail number, push key) from `/client/v1/info`.
* On the road, the app registers using the name of the gateway, or through the edge proxy if there is one.
* If the iOS app is asleep, Kamailio wakes it through the push relay and waits up to 30 s for it to register.

## Setup

1. In the phone system's web interface, create an app device for the extension (copy the QR code or app key).
2. For iPhones: upload an APNs key in the Settings tab or enter the central push service.
3. Enter extension, address and app key in the app (or scan the QR code). Dial `*43` to test.

## Building

```bash
cd softphone
zsh build.command                # generates the Xcode projects and builds iOS + macOS
ONLY=mac zsh build.command       # one platform only
SIGN=1 zsh build.command         # iOS, signed
CARPLAY=1 zsh build.command      # iOS with CarPlay (only after approval by Apple, see below)
TESTFLIGHT=1 zsh build.command   # iOS to TestFlight (API key in ~/.appstoreconnect)
WEITERGABE=1 zsh build.command   # Mac DMG with Developer ID for other Macs
```

`build.command` fetches and builds baresip, libre, opus, libg722 and OpenSSL with `third_party/fetch.sh` and
`third_party/build.sh` if the framework is missing. Build number = number of commits.

Windows: see [`windows/README.en.md`](windows/README.en.md). Outlook add-in: `windows/outlook/`. Android: folder [`android/`](android/).

### Android Auto

```bash
cd softphone/android
./gradlew assembleRelease             # read chat notifications aloud in the car and reply, always included
./gradlew assembleRelease -Pauto=1    # plus colleagues, calls, voicemail and messages on the screen, answer calls in the car
```

Google currently accepts apps with their own calling and messaging interface in the car only in internal and closed testing
(beta). A build with `-Pauto=1` must therefore not go to open testing or the Play Store. Android Auto does not show an
APK you installed yourself, not even with “Unknown sources”: that switch does not apply to apps using the Car App Library. The app
has to come from the Play Store, that is through internal testing. Uninstall a self-installed APK first (different signature, the
settings are lost). The Android Auto launcher shows Telrise twice; one icon opens the car interface, the other opens nothing. Code: `app/src/auto/` (`Auto.kt` interface, `Telekom.kt` calls).

### Apple Watch

The watch app (watchOS 10 or later) is built and installed with the iPhone app. It is a remote control: colleagues, call
history, voicemail, dial pad, do not disturb, declining, hanging up, muting and holding calls. While the iPhone is locked,
the watch announces incoming calls. You answer and talk on the iPhone or its headset; when you dial from the watch, a locked
iPhone rings first (an iOS restriction). Everything goes through the iPhone; the watch holds no credentials and needs no
connection of its own to the phone system.

### Apple Developer Portal (once)

* App ID `org.telrise.softphone` (Push Notifications, App Groups), app group `group.org.telrise.softphone`.
* `org.telrise.softphone.mac` for the Mac (App Groups).
* `org.telrise.softphone.watchkitapp` for the Apple Watch, no special capabilities (Xcode creates it when signing).
* Your own bundle IDs and team in `Lokal.xcconfig` (template `Lokal.xcconfig.example`).
* CarPlay: request it at <https://developer.apple.com/contact/carplay/> for a communication app (VoIP). Once approved, enable CarPlay and
  Siri for the app ID and build with `CARPLAY=1`, also together with `TESTFLIGHT=1`. Without the switch the app has no CarPlay.
  In the car there are colleagues, calls, voicemail and messages (`Telrise/App/CarPlay.swift`); iOS shows the call itself. Siri reads messages
  aloud and takes dictation (`SiriNachrichten.swift`), also outside the car. Siri can place calls and search the call history (`SiriAnruf.swift`). Example phrases for Siri: `SiriSaetze/`.

## Folders

```
project.yml / project-mac.yml   XcodeGen (iOS / macOS)
build.command                   generate + build (logs in build-logs/)
Telrise/Core/                   shared: SIPManager, ClientAPI, chat, colleagues, push keys
Telrise/UI/                     iOS interface
TelriseWatch/                   Apple Watch app, embedded in the iPhone app (counterpart Telrise/App/UhrBruecke.swift)
TelriseMac/                     menu bar app, call toast, dial pad, screen sharing
third_party/                    baresip, libre, patches, C layer telrisesip, tests
windows/                        Win32 app (C++), Outlook add-in in windows/outlook/
android/                        Android app (Android Auto: app/src/auto/)
tests/                          tests without Xcode
```
