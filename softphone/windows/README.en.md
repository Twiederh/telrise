[Deutsch](README.md) · **English**

# Telrise Softphone for Windows

Win32 app (C++20, MSVC) on the same SIP layer as iPhone and Mac: baresip/libre with the C layer `../third_party/telrisesip`. It
behaves like the Mac app via Kamailio: main window "Calls" with a taskbar button, an icon in the notification area and
a call window at the bottom right.

| | |
|---|---|
| Registration | through the gateway (Kamailio), pool `MOB<number>`, its own device name from telrise, TLS if telrise offers it, otherwise TCP; RFC 5626 (`sipnat=outbound`) and a fixed `+sip.instance` |
| Audio | WASAPI (baresip module `wasapi`), G.722, G.711 A/µ, Opus; SRTP (SDES) to the gateway |
| Video | H.264 (Constrained Baseline, packetization-mode=1) using the Windows codecs (Media Foundation), camera via Media Foundation (`telrisevideo_win.cpp`). **Video call** through the camera field to the right of the "Call" button (as on the Mac; the button itself calls without video); addresses (name@domain, e.g. Webex) are always offered video. Video window with self-view, full screen (double-click/F11), video on/off. Settings: video on/off, camera. H.265 between Telrise apps only with the "HEVC Video Extensions" from the Store (switched in `telrisesip.c`, see `telrisecodec.h`), otherwise H.264. |
| Video window | Replaces the call window during a video call: bar at the top with name, duration and buttons (mute, hold, record, video on/off, share, keypad, full screen, hang up), floats above other windows. While sharing, it shrinks to a bar at the top centre (picture can be unfolded) and is excluded from the shared picture. Closing it brings back the call window |
| Adding video | Setting "Video can be added during a call" (on by default; tested with the 8845, not yet with Gigaset and sipgate): calls without video offer it as inactive (`m=video` with `a=inactive`, `telrisesip_dial_idle_video`), "Turn video on" then sends a re-INVITE. Without the setting, video only works in video calls (camera field, "Video call" in the call list) |
| Incoming | Call window with **Voicemail** (302 to the voicemail number), **Decline** (603), **Answer**, ringtone `Ring01.wav` |
| During a call | **Mute**, **Hold** (re-INVITE with `Call-Info: <urn:x-cisco-remotecc:hold>`, reports `/client/v1/held`), **Record**, **More …** (dial pad, video window, screen sharing), **Hang up** |
| Recording | As on the Mac: if the telrise-recorder knows the call (`/client/v1/calls`), the button switches recording there (`POST /client/v1/calls/<id>`); otherwise (internal calls) the app records locally as WAV (`Musik\Telrise Softphone Aufnahmen\<date> <number>.wav`, can be turned off) |
| Voicemail and recordings | Tab "Voicemail" (menu: "Voicemail and recordings"): voicemail (`/client/v1/voicemail`) and recordings of the telrise-recorder (`/client/v1/recordings`, with transcript) plus local recordings. Playback (MCI, cache `%TEMP%\telrise-media`), call back, heard/new, delete. A voicemail that was played counts as heard. The number of new voicemails is shown in the tab and in the icon's menu |
| Screen sharing | Video calls only, via **More …** → screen (any monitor) or a window. Source `telrisescreen` in `telrisevideo_win.cpp` (GDI, 10 frames/s, at most 1920×1080, windows via `PrintWindow`); "Stop sharing" switches back to the camera. Further calls go to voicemail while sharing. If the shared window is closed, sharing ends. In the bar: highlight the mouse pointer and draw (pen, highlighter, arrow, frame; permanent or 2 to 60 s; Esc ends it), `ui_markieren.cpp` |
| Desk phone | Setting "Make calls on the desk phone": dialling sends `Dial:` via Cisco XML (`POST http://<phone>/CGI/Execute`, credentials from telrise as on the Mac) to the phone, status via `SUBSCRIBE presence` on its extension. Call window with answer/decline/hold/hang up (keys as on the Mac: `Key:Speaker`, `Key:Hold`, `Key:Soft3`), digits during a call as `SendDigits`, recording via the telrise-recorder. Video calls and addresses are still dialled by the app |
| Logitech keyboard for Cisco | UC Keyboard K725-C (USB `046D:B321`), no driver or setting: the handset with sound waves answers and hangs up, the voicemail key declines to voicemail (otherwise it opens the “Voicemail” tab), handset/headset/speaker answer and move the audio to their device until the call ends, plus hold, microphone and camera; the display shows name, number, state and duration, when idle your name and the time (`tastatur.cpp`) |
| Contacts | Names for numbers from a vCard file (`.vcf`, export from Outlook, Google or iCloud; settings → contacts). Numbers are compared as on the Mac (+49/0049/0, outside-line prefix), otherwise by the last 8 digits. Shown in the call window, in the missed-call notification and in voicemail and recordings |
| Take over | If another device of the same number puts a call on hold, the notice arrives via the long poll `/client/v1/events` (`type: held`), button **Take over** (INVITE with Replaces) |
| Colleagues | Tab "Colleagues" (main window and notification area menu): busy status of the internal extensions (dot in the status colour, name, number, status), double-click dials, context menu **Pick up** (only while ringing), **Hide**/**Show**, checkbox **Invisible**. The list comes from `/client/v1/praesenz`, changes via the long poll (`praesenz`), only while the window is visible |
| Messages | Tab "Messages" (main window and notification area menu, only if telrise reports chat: `info.chat`; number of unread messages in brackets): chat with internal extensions that have an app (list on the left, conversation on the right, input at the bottom, **New message** from `/client/v1/chat/ziele`). Enter sends, Ctrl+Enter starts a new line, at most 2000 characters (Unicode scalars, like the server). Status ✓ sent, ✓✓ delivered, ✓✓ read. Changes arrive via the long poll (`type: chat`, without text), the app then fetches `seit=<state>` page by page. New message: notification, during a call with `NIIF_NOSOUND`. Logic in `src/chat_logik.h`, test without Windows: `sh tests/run_chat_logik_test.sh` |
| Dialling | Tab "Phone" in the main window (Ctrl+D, click on the icon or the taskbar button): number or address, keys with letters, holding 0 or * gives "+", empty + call = redial, **Voicemail** (dials the voicemail number); `tel:`/`sip:`/`callto:` links |
| Tabs | One window as on the Mac: phone, call list, voicemail, colleagues, messages (chat), plus the gear (settings) and the log on the right appear as tabs in the main window, also from the notification area menu; no separate windows any more. Each tab has its own size (phone and settings fixed, the others resizable, remembered under `HKCU\Software\Telrise Softphone\Fenster`). Esc, cancel and save return to the phone tab |
| Language | German or English, by default like Windows (German if Windows is in German, otherwise English); can be changed at the top of the settings, applies after restarting the app. Another language: see "Structure" |
| Other | Start at sign-in, re-registration after a network change and sleep, log (including SIP) in `%APPDATA%\Telrise Softphone\telrise.log` |

Not available yet: Jitsi lobby notifications. Desktop apps cannot read Windows contacts (Outlook/People app) directly without
package identity, hence the vCard file.

## Taskbar

The main window "Calls" has its own taskbar button. Closing it (X or Esc) only minimises it; the button stays. When started
automatically, it sits there minimised. Quit the app from the menu of the icon in the notification area.

On Windows, pinning permanently has to be done by hand; apps may not pin themselves:
* **Taskbar:** right-click the button → **Pin to taskbar**. Clicking the pinned button starts the app or brings the window of
  the running one to the front.
* **Always show the icon in the notification area:** Windows 11 → Settings → Personalization → Taskbar →
  **Other system tray icons** → turn on Telrise Softphone (Windows 10: "Select which icons appear on the taskbar"). Or drag the
  icon from the overflow area (˄) onto the bar.

## Building

Requirements (once):

```powershell
winget install --source winget Git.Git
winget install --source winget Microsoft.VisualStudio.2022.BuildTools --override "--quiet --wait --add Microsoft.VisualStudio.Workload.VCTools --includeRecommended"
```

Then in the repository:

```powershell
powershell -ExecutionPolicy Bypass -File softphone\windows\build.ps1
```

* The first time, the script fetches the sources (fixed versions from `third_party/fetch.sh`, with `patches/`) into
  `third_party/src/`, builds OpenSSL via vcpkg (`third_party/src/vcpkg`, takes a few minutes) and then libg722, Opus, libre and
  baresip (static, `/MT`) into `softphone/windows/build/deps`.
* Video is enabled (`TELRISE_VIDEO=ON` in `CMakeLists.txt`). If it fails to build, the version without video can be built with
  `-DTELRISE_VIDEO=OFF` (uses `telrisevideo_stub.c`).
* `-Deps` rebuilds the dependencies (e.g. after changes in `patches/`; this also happens automatically if `patches/` or
  `fetch.sh` are newer), `-Debug` builds the app as a debug build.
* Result: `softphone\windows\build\app\Telrise.exe` plus `cacert.pem` (root certificates for TLS). Pass on both files together or
  copy them into one folder. The app needs no other DLLs.
* Build number = number of commits (as on iOS/Mac), `+` after the hash if there are uncommitted changes.

## Outlook: conference in an appointment

`outlook/` is an add-in for classic Outlook, the counterpart to the Apple Calendar plug-in (`../TelriseMacJitsi`): in an appointment the
button **Konferenz** adds a released room of the audio or video bridge or a Jitsi meeting. It reads address and key from the settings of
the app (`HKCU\Software\Telrise Softphone`). The new Outlook does not load COM add-ins;
for it, the user page in Telrise has the card "Conferences in the calendar" (web add-in, `outlook_web.py`).

```powershell
powershell -ExecutionPolicy Bypass -File softphone\windows\outlook\build.ps1                    # MSI to build\outlook
powershell -ExecutionPolicy Bypass -File softphone\windows\outlook\build.ps1 -Veroeffentlichen  # plus pre-release outlook-<build>
```

Or from the Mac, without a GitHub login on Windows: `softphone/windows/outlook/veroeffentlichen.sh` (`UPLOAD=0`: build only).

It is built with the `csc.exe` that ships with Windows (C# 5) and signed like the app. If Outlook does not load it: File → Options → Add-ins.

## Telrise Fax: a printer instead of paper

`fax/` is a separate program with the printer “Telrise Fax”: print to it, enter the recipient's number in the window, choose your own
fax and send it through the [fax API](../../docs/fax-api.en.md). The driver “Microsoft Print To PDF” that ships with Windows sends the
PDF to `127.0.0.1:19104`, where the program receives it. The MSI adds and removes the printer (administrator rights). If two users are
logged in at the same time, the jobs go to the one whose program started first. The Mac version is built by
[`beispiele/dr-scan`](../../beispiele/dr-scan/README.en.md) with `FAX=1`.

```powershell
powershell -ExecutionPolicy Bypass -File softphone\windows\fax\build.ps1      # MSI into build\fax
```

Build both, sign them and publish them as pre-release `fax-<build>` (on the Mac): `softphone/windows/fax/veroeffentlichen.sh`

## Automatic updates

`updater\AppDropUpdater.ps1` keeps the app up to date in the background (counterpart of the AppDropUpdater on the Mac). Install it
with `AppDropUpdater-Windows.msi` from the server or from the repository, both without administrator rights:

```powershell
powershell -ExecutionPolicy Bypass -File softphone\windows\updater\AppDropUpdater.ps1 -Einrichten -Server https://apps.example.com
```

* Scheduled task `AppDropUpdater` of the signed-in user, hourly, without a window. Not a Windows service, because the MSIs
  install per user.
* Updates every MSI on the server that is already installed here (same UpgradeCode) and has a higher version. It never installs
  new programs.
* Installs only what is validly signed with the same certificate as the installed `Telrise.exe` (otherwise `-Zert`). With
  a certificate from a public authority, name and issuer count, so a renewal changes nothing. Changing the certificate: see below.
* If a call is ringing or in progress, it waits until the next run.
* Log: `%LOCALAPPDATA%\Programs\AppDropUpdater\updater.log`. To remove it: the same script with `-Entfernen`.
* `updater\build-msi.ps1 -Server https://…` builds and signs the MSI (built-in tools only, commit first); upload it by hand.
  Installed by MSI, it updates itself the same way; set up from the repository it does not, so repeat `-Einrichten`.
* On other PCs a self-signed certificate must be trusted (`Telrise-Softphone-Signatur.cer`), otherwise it rejects everything.

### Building and signing with nobody signed in

Windows releases the key in `CurrentUser\My` only in the signed-in session. If the same certificate is also in the machine store
(`LocalMachine\My`), the scripts keep building and signing under the SSH account when nobody is signed in (to force it:
`OHNE_SITZUNG=1`). Once: export the certificate in the session as a PFX with a password, import it as administrator with
`Import-PfxCertificate -CertStoreLocation Cert:\LocalMachine\My` (without `-Exportable`) and delete the PFX file. After that, every
administrator of this computer can sign with it. The app is installed on the build machine only with a signed-in session.

### From the self-signed certificate to a purchased one (e.g. Certum)

The order matters, otherwise the installed updaters accept nothing any more:

1. Make the certificate available on the build machine. With Certum (key in the cloud), start SimplySign Desktop in the session of
   the signed-in user and log in. Read the thumbprint: `Get-ChildItem Cert:\CurrentUser\My -CodeSigningCert`
2. Build the updater once more with the **old** certificate, name the new one as successor, and upload it to the server:
   `updater\build-msi.ps1 -Server https://… -Zert <old> -Nachfolger <new>`
3. Wait until all PCs have this updater (it checks hourly). Replace updaters set up from the repository by hand.
4. Enter the new thumbprint as `TELRISE_WIN_ZERT` in `Lokal.xcconfig`, change the notes about the self-signed certificate in
   `NEUES.md` and `NEUES.en.md` (also in `fax/` and `outlook/`) and publish as usual.

After a renewal (at least every 460 days), only change the thumbprint in `Lokal.xcconfig`. To check whether signing works right now:
`signieren.ps1 -Pruefen`. A change of name or authority is again a change with `-Nachfolger`.

## Setting up

1. **telrise → Softphone tab → mobile devices**: create a device for the PC (e.g. `MOBpc` with the number).
2. Start Telrise Softphone → **Settings**: telrise address, app key, extension, device name. **Save**
   fetches everything else from telrise and registers. The status is shown at the bottom of the window and in the icon's tooltip.
3. Optional **Default app for calls …**: in Windows → Default apps, choose Telrise Softphone for `TEL`.

The settings are stored in the registry under `HKCU\Software\Telrise Softphone`. App key and SIP password are encrypted there with
DPAPI, so only this Windows user can read them.

## Firewall

On first start, Windows asks whether Telrise Softphone may communicate on the network. Allow it for **private networks**. RTP uses
UDP 30000–30999, registration is an outgoing TCP/TLS connection to the gateway.

## Camera

Windows only lets desktop apps use the camera if Settings → Privacy & security → Camera → **Let desktop apps access your camera**
is on. Otherwise the log reports "Kamera … öffnen" with an error and the other party sees no picture (audio and the other party's
picture still work).

## Structure

```
build.ps1            fetch sources, build dependencies + app (MSVC, CMake, Ninja from the Build Tools)
CMakeLists.txt       app; telrisesip.c with libre's definitions (re-config.cmake)
src/main.cpp         start, single instance, tel: links to the running instance
src/app.cpp          main window (invisible), notification area, log, network/sleep events
src/sip.cpp          account, calls, hold/take over, long poll /client/v1/events (like SIPManager.swift)
src/http.cpp         /client/v1/... via WinHTTP, fallback to the gateway name (like ClientAPI.swift)
src/settings.cpp     registry, DPAPI, start at sign-in, URL handler
src/sprache.cpp      interface languages: T(L"…") in the source, translations in src/sprache_<code>.inc (guide in sprache.h)
src/ui_dialpad.cpp   main window "Calls" (dial pad, taskbar button)
src/ui_video.cpp     video window (remote picture, self-view, full screen)
src/ui_media.cpp     voicemail and recordings (like MediaLibrary.swift)
src/recording.cpp    record button: telrise-recorder or local (like RecordingController.swift)
src/deskphone.cpp    desk phone: Cisco XML Execute, status via presence (like DeskPhoneController.swift)
src/tastatur.cpp     Logitech keyboard for Cisco: call keys and display (HID)
src/contacts.cpp     names for numbers from a vCard file (like ContactLookup.swift)
src/ui_*.cpp         call window, call list, settings, log
../third_party/telrisesip/telrisevideo_win.cpp  video: camera, H.264 encoder/decoder (Media Foundation), display
../third_party/telrisesip/telrisevideo_stub.c   video functions without video (TELRISE_VIDEO=OFF)
```
