#!/bin/zsh
# Telrise Softphone – beide Projekte erzeugen und bauen (iOS + macOS).
# Doppelklick im Finder oder: ./build.command
#   nur iOS:   ONLY=ios zsh build.command   (die laufende Mac-App bleibt unberührt)
#   nur Mac:   ONLY=mac zsh build.command
#   Mac-App für andere Macs: WEITERGABE=1 zsh build.command   (siehe unten, „Weitergabe“): beglaubigtes DMG,
#                            wird nach TELRISE_APPS_URL (Lokal.xcconfig) hochgeladen (UPLOAD=0 schaltet das ab)
#   iOS-App zu TestFlight: TESTFLIGHT=1 zsh build.command   (Archiv bauen und zu App Store Connect hochladen; nach jeder
#                            neuen Version der iOS-App. Erst committen: Jede Build-Nummer geht nur einmal. Braucht den API-Schlüssel, siehe unten)
# Die Mac-App wird nach dem Bauen nach /Applications/Telrise.app kopiert und neu gestartet
# (INSTALL=0 schaltet das ab). Starte sie immer von dort – nicht aus build/DerivedData: dort ersetzt jeder
# Build das Bundle, und macOS beendet die laufende App dabei.
# Logs: build-logs/*.log
cd "$(dirname "$0")"
mkdir -p build-logs
LOG=build-logs/summary.log
: > "$LOG"
say() { echo "$@" | tee -a "$LOG"; }

say "=== $(date) ==="
if ! command -v xcodegen >/dev/null 2>&1; then
  say "XcodeGen fehlt – installiere über Homebrew …"
  if command -v brew >/dev/null 2>&1; then brew install xcodegen 2>&1 | tail -3 | tee -a "$LOG"
  else say "FEHLER: Homebrew nicht gefunden"; exit 1; fi
fi
say "xcodegen $(xcodegen --version 2>/dev/null)"

# xcode-select zeigt evtl. auf die Command Line Tools – dann Xcode.app suchen und nur für diesen Lauf nutzen
if ! xcodebuild -version >/dev/null 2>&1; then
  XC=""
  for c in /Applications/Xcode.app /Applications/Xcode-beta.app $(mdfind "kMDItemCFBundleIdentifier == 'com.apple.dt.Xcode'" 2>/dev/null); do
    [ -d "$c/Contents/Developer" ] && { XC="$c"; break; }
  done
  if [ -z "$XC" ]; then say "FEHLER: Xcode.app nicht gefunden"; exit 1; fi
  export DEVELOPER_DIR="$XC/Contents/Developer"
  say "nutze $XC (DEVELOPER_DIR) – dauerhaft: sudo xcode-select -s $DEVELOPER_DIR"
fi
say "$(xcodebuild -version | head -1)"


# Build-Nummer aus Git: Anzahl Commits (steigt mit jedem Commit), Hash, "+" bei uncommitteten Änderungen, Zeit
BUILD_NO=$(git rev-list --count HEAD 2>/dev/null || echo 0)
BUILD_HASH=$(git rev-parse --short HEAD 2>/dev/null || echo "?")
git diff --quiet HEAD -- . 2>/dev/null || BUILD_HASH="$BUILD_HASH+"
VERSION=$(tr -d " \n" < ../VERSION 2>/dev/null || echo 1.0.0)
# Bundle-ID, Team und Upload-Adresse: Konfiguration.xcconfig, eigene Werte in Lokal.xcconfig (nicht eingecheckt)
konf() { local v=""; for f in Konfiguration.xcconfig Lokal.xcconfig; do [ -f $f ] && { local w=$(sed -n "s/^$1 *= *//p" $f | tail -1); [ -n "$w" ] && v=$w; }; done; echo "$v"; }
TEAM=$(konf TELRISE_TEAM_ID); BUNDLE=$(konf TELRISE_BUNDLE_ID); MACBUNDLE=$(sed -n "s/^TELRISE_MAC_BUNDLE_ID *= *//p" Lokal.xcconfig 2>/dev/null | tail -1); MACBUNDLE=${MACBUNDLE:-$BUNDLE}; APPS=$(konf TELRISE_APPS_URL)
NOTAR=$(konf TELRISE_NOTAR_PROFIL); NOTAR=${NOTAR:-telrise}   # Name des Zugangs für notarytool
BUILD_INFO="Build $BUILD_NO · $BUILD_HASH · $(date '+%d.%m. %H:%M')"
say "$BUILD_INFO"

# SIP-Bibliothek der Mac-App (baresip, third_party/): nur bauen, wenn sie fehlt oder die C-Schicht neuer ist
XCF=third_party/build/TELRISESIP.xcframework
# immer alle Plattformen (build.sh baut das xcframework nur aus den gebauten Teilen)
if true; then
  if [ ! -d $XCF/macos-arm64 ] || [ ! -d $XCF/ios-arm64 ] || [ -n "$(find third_party/telrisesip third_party/patches -newer $XCF -type f 2>/dev/null)" ]; then
    say "--- SIP-Bibliothek (baresip) bauen"
    { zsh third_party/fetch.sh && zsh third_party/build.sh; } > build-logs/telrisesip.log 2>&1 \
      && say "SIP-Bibliothek OK" || { say "SIP-Bibliothek FEHLER (siehe build-logs/telrisesip.log)"; exit 1; }
  fi
fi

# Weitergabe: Der normale Bau ist mit dem Entwicklerzertifikat signiert und startet nur auf diesem Mac. Für andere
# Macs signiert Xcode mit „Developer ID“, und Apple beglaubigt die App (notarytool). Einmalig nötig:
#   Zertifikat: Xcode → Settings → Accounts → Manage Certificates… → + → Developer ID Application
#   Zugang:     xcrun notarytool store-credentials $NOTAR --team-id $TEAM
if [ "${WEITERGABE:-0}" = "1" ]; then
  ONLY=mac
  FEHLT=0
  security find-identity -v -p codesigning | grep -q "Developer ID Application:.*($TEAM)" || {
    say "FEHLER: Zertifikat „Developer ID Application“ fehlt (Xcode → Settings → Accounts → Manage Certificates…)"; FEHLT=1; }
  xcrun notarytool history --keychain-profile $NOTAR >/dev/null 2>&1 || {
    say "FEHLER: kein Zugang zur Beglaubigung: xcrun notarytool store-credentials $NOTAR --team-id $TEAM"; FEHLT=1; }
  [ $FEHLT = 0 ] || exit 1
fi

if [ "${TESTFLIGHT:-0}" = "1" ]; then
  ONLY=ios
  case "$BUILD_HASH" in *+) say "FEHLER: erst committen, sonst passt die Build-Nummer nicht zum Stand"; exit 1;; esac
  # Upload mit dem API-Schlüssel von App Store Connect statt mit dem Konto in Xcode, das seine Anmeldung immer wieder verliert.
  # Einmalig: App Store Connect → Benutzer und Zugriff → Integrationen; die Schlüssel-ID steht im Dateinamen
  ASC="$HOME/.appstoreconnect"
  ASCKEY=("$ASC"/private_keys/AuthKey_*.p8(N))
  [ ${#ASCKEY} = 1 ] || { say "FEHLER: in $ASC/private_keys muss genau ein API-Schlüssel AuthKey_<ID>.p8 liegen (gefunden: ${#ASCKEY})"; exit 1; }
  ASCID=${${ASCKEY[1]:t:r}#AuthKey_}
  ASCISS=$(tr -d '[:space:]' < "$ASC/issuer-id" 2>/dev/null)
  [ -n "$ASCISS" ] || { say "FEHLER: Issuer-ID fehlt in $ASC/issuer-id (steht bei den API-Schlüsseln in App Store Connect)"; exit 1; }
fi

say "--- Projekte erzeugen"
# iOS-Spec ohne bzw. mit Local Push (Blöcke "# >>> LOCALPUSH" … "# <<< LOCALPUSH" in project.yml):
# ohne Freigabe von Apple muss die Local-Push-Extension ganz raus, sonst lehnt TestFlight den Upload ab.
# Ebenso CarPlay (Blöcke CARPLAY): ohne Freigabe von Apple gibt es kein Profil, das Signieren schlüge fehl.
awk -v lp="${LOCALPUSH:-0}" -v cp="${CARPLAY:-0}" '
  /# >>> LOCALPUSH/{skip=(lp!="1");next} /# >>> CARPLAY/{skip=(cp!="1");next} /# <<< (LOCALPUSH|CARPLAY)/{skip=0;next} !skip' project.yml > project.gen.yml
# TestFlight-Build-Nummer = Build-Nummer aus Git (steigt mit jedem Commit) – gilt auch fürs Archivieren in Xcode
sed -i '' -E "s/^( *CURRENT_PROJECT_VERSION: ).*/\1\"$BUILD_NO\"/" project.gen.yml
xcodegen generate --spec project.gen.yml > build-logs/xcodegen-ios.log 2>&1 && say "iOS-Projekt OK"  || say "iOS-Projekt FEHLER (siehe xcodegen-ios.log)"
xcodegen generate --spec project-mac.yml > build-logs/xcodegen-mac.log 2>&1 && say "Mac-Projekt OK"  || say "Mac-Projekt FEHLER (siehe xcodegen-mac.log)"

# Local Push (NetworkExtension app-push-provider) vergibt Apple nur auf Antrag. Erst nach der Freigabe:
#   LOCALPUSH=1 zsh build.command   (trägt das Entitlement in die erzeugten Entitlements ein)
if [ "${LOCALPUSH:-0}" = "1" ]; then
  for f in Telrise/Resources/Telrise.entitlements LocalPushProvider/LocalPushProvider.entitlements; do
    [ -f "$f" ] || continue
    /usr/libexec/PlistBuddy -c "Delete :com.apple.developer.networking.networkextension" "$f" >/dev/null 2>&1
    /usr/libexec/PlistBuddy -c "Add :com.apple.developer.networking.networkextension array" \
      -c "Add :com.apple.developer.networking.networkextension:0 string app-push-provider" "$f"
  done
  say "Local Push: an"
else
  say "Local Push: aus (Entitlement nicht freigegeben; LOCALPUSH=1 schaltet es ein)"
fi

say "CarPlay: $([ "${CARPLAY:-0}" = "1" ] && echo an || echo "aus (Entitlement nicht freigegeben; CARPLAY=1 schaltet es ein)")"

DD="$PWD/build/DerivedData"


# Standard: ohne Signierung kompilieren (prüft den Code, braucht keinen Apple-Account in Xcode).
# Signiert bauen (Profile automatisch anlegen):  SIGN=1 zsh build.command
if [ "${SIGN:-0}" = "1" ]; then
  # -allowProvisioningDeviceRegistration: trägt diesen Mac selbst im Developer-Account ein
  SIGNARGS=(-allowProvisioningUpdates -allowProvisioningDeviceRegistration)
  say "Signierung iOS: an (Team $TEAM)"
else
  SIGNARGS=(CODE_SIGNING_ALLOWED=NO CODE_SIGNING_REQUIRED=NO CODE_SIGN_IDENTITY="")
  say "Signierung iOS: aus (nur Kompilieren) – Mac-App wird immer signiert"
fi

MAC=-; IOS=-
# Mac-App immer signiert bauen (Team-Zertifikat aus Xcode): Nur so läuft sie in der Sandbox und liest ihre
# Einstellungen aus ~/Library/Containers/<Bundle-ID>.mac. Unsigniert hätte sie eigene, leere
# Einstellungen (kein Gerätename/Passwort -> 401 Unauthorized). MACSIGN=0 baut unsigniert (nur zum Kompilieren).
if [ "${MACSIGN:-1}" = "1" ]; then
  MACSIGNARGS=(-allowProvisioningUpdates)
else
  MACSIGNARGS=("${SIGNARGS[@]}")
fi
schritt() {   # Name, Protokoll, Befehl …
  say "--- $1"
  local log="build-logs/$2"; shift 2
  "$@" > "$log" 2>&1 || { say "FEHLER (siehe $log)"; grep -E "error:|status:" "$log" | sort -u | head -20 | tee -a "$LOG"; exit 1; }
}
# macOS merkt sich Freigaben wie „Bildschirmaufnahme“ mit der Signaturregel der App. Ab Werk nennt sie das einzelne
# Zertifikat: Nach dem Wechsel zwischen Entwickler-Build und DMG galt die Freigabe nicht mehr, obwohl sie in den
# Systemeinstellungen an war. Deshalb bekommen beide dieselbe Regel: diese App, irgendein Zertifikat des Teams.
gleiche_regel() {   # App, Zeitstempel (--timestamp oder --timestamp=none)
  local tmp id regel
  tmp=$(mktemp -d) || return 1
  codesign -d --extract-certificates="$tmp/z" "$1" || return 1
  id=$(shasum "$tmp/z0" | cut -c1-40 | tr a-f A-F)
  rm -rf "$tmp"
  regel="identifier \"$MACBUNDLE.mac\" and anchor apple generic and certificate leaf[subject.OU] = \"$TEAM\""
  codesign --force "$2" --sign "$id" --preserve-metadata=entitlements,flags,runtime \
    --requirements "=designated => $regel" "$1" || return 1
  codesign --verify --deep --strict -R="$regel" "$1"
}
# TestFlight: Release-Archiv, signieren und hochladen macht xcodebuild mit dem in Xcode angemeldeten Konto (Team $TEAM)
if [ "${TESTFLIGHT:-0}" = "1" ]; then
  ZIEL="$PWD/build/TestFlight"
  rm -rf "$ZIEL" && mkdir -p "$ZIEL"
  schritt "iOS-App für TestFlight bauen" testflight-bau.log xcodebuild -project Telrise.xcodeproj \
    -scheme Telrise -configuration Release -destination 'generic/platform=iOS' -derivedDataPath "$DD" \
    -archivePath "$ZIEL/Telrise.xcarchive" -allowProvisioningUpdates TELRISE_BUILD_INFO="$BUILD_INFO" TELRISE_VERSION="$VERSION" archive
  OPT="$ZIEL/export.plist"
  # manageAppVersionAndBuildNumber aus: sonst vergibt Apple eine andere Build-Nummer als die aus Git
  /usr/libexec/PlistBuddy -c "Add :method string app-store-connect" -c "Add :destination string upload" \
    -c "Add :teamID string $TEAM" -c "Add :signingStyle string automatic" \
    -c "Add :manageAppVersionAndBuildNumber bool false" "$OPT" >/dev/null
  schritt "zu TestFlight hochladen" testflight-upload.log xcodebuild -exportArchive \
    -archivePath "$ZIEL/Telrise.xcarchive" -exportPath "$ZIEL" -exportOptionsPlist "$OPT" -allowProvisioningUpdates \
    -authenticationKeyPath "${ASCKEY[1]}" -authenticationKeyID "$ASCID" -authenticationKeyIssuerID "$ASCISS"
  say "=== fertig: Build $BUILD_NO ist bei App Store Connect (Verarbeitung dauert einige Minuten) ==="
  exit 0
fi
if [ "${WEITERGABE:-0}" = "1" ]; then
  ZIEL="$PWD/build/Weitergabe"
  ZIP="$ZIEL/Telrise-$BUILD_NO.zip"
  rm -rf "$ZIEL" && mkdir -p "$ZIEL"
  # nur arm64: TELRISESIP.xcframework enthält keinen Intel-Teil
  schritt "Mac-App für andere Macs bauen" weitergabe-bau.log xcodebuild -project TelriseMac.xcodeproj \
    -scheme TelriseMac -configuration Release -destination 'generic/platform=macOS' -derivedDataPath "$DD" \
    -archivePath "$ZIEL/Telrise.xcarchive" -allowProvisioningUpdates ARCHS=arm64 \
    CURRENT_PROJECT_VERSION="$BUILD_NO" TELRISE_BUILD_INFO="$BUILD_INFO" TELRISE_VERSION="$VERSION" archive
  OPT="$ZIEL/export.plist"
  /usr/libexec/PlistBuddy -c "Add :method string developer-id" -c "Add :teamID string $TEAM" \
    -c "Add :signingStyle string automatic" "$OPT" >/dev/null
  schritt "mit Developer ID signieren" weitergabe-export.log xcodebuild -exportArchive \
    -archivePath "$ZIEL/Telrise.xcarchive" -exportPath "$ZIEL" -exportOptionsPlist "$OPT" -allowProvisioningUpdates
  APP="$ZIEL/Telrise.app"
  schritt "Signaturregel wie beim Entwickler-Build" weitergabe-regel.log gleiche_regel "$APP" --timestamp
  ditto -c -k --keepParent "$APP" "$ZIP"
  beglaubigen() {   # Name, Protokoll, Datei – endet auch bei Ablehnung mit 0, deshalb entscheidet der Status
    schritt "$1 von Apple beglaubigen lassen (dauert einige Minuten)" "$2" \
      xcrun notarytool submit "$3" --keychain-profile $NOTAR --wait
    grep -q "status: Accepted" "build-logs/$2" || {
      say "FEHLER: von Apple abgelehnt. Gründe: xcrun notarytool log <id aus build-logs/$2> --keychain-profile $NOTAR"; exit 1; }
  }
  beglaubigen "App" weitergabe-notar.log "$ZIP"
  schritt "Beglaubigung anheften" weitergabe-staple.log xcrun stapler staple "$APP"
  schritt "prüfen wie ein fremder Mac" weitergabe-pruefen.log spctl -a -t exec -vv "$APP"
  rm "$ZIP"
  # DMG mit fester Benennung wie bei den anderen Apps am Upload-Ziel; der Build steht im Namen des Volumes
  DMG="$ZIEL/Telrise.dmg"
  mkdir "$ZIEL/dmg" && ditto "$APP" "$ZIEL/dmg/Telrise.app" && ln -s /Applications "$ZIEL/dmg/Programme"
  schritt "DMG erstellen" weitergabe-dmg.log \
    hdiutil create -volname "Telrise Softphone $BUILD_NO" -srcfolder "$ZIEL/dmg" -ov -format UDZO "$DMG"
  rm -rf "$ZIEL/dmg"
  schritt "DMG signieren" weitergabe-dmg-sign.log \
    codesign --force --timestamp --sign "$(security find-identity -v -p codesigning | sed -n "s/.*\"\(Developer ID Application:.*($TEAM)\)\".*/\1/p" | head -1)" "$DMG"
  beglaubigen "DMG" weitergabe-dmg-notar.log "$DMG"
  schritt "Beglaubigung ans DMG anheften" weitergabe-dmg-staple.log xcrun stapler staple "$DMG"
  schritt "DMG prüfen wie ein fremder Mac" weitergabe-dmg-pruefen.log \
    spctl -a -t open --context context:primary-signature -vv "$DMG"
  if [ "${UPLOAD:-1}" = "1" ] && [ -n "$APPS" ]; then
    schritt "auf $APPS hochladen" weitergabe-upload.log curl -sSf -F "file=@$DMG" "$APPS/upload"
    # der Server leitet auch bei Fehlern um, deshalb zurückladen und vergleichen
    schritt "Upload prüfen" weitergabe-upload-pruefen.log \
      zsh -c 'set -o pipefail; curl -sSf "$1/download/Telrise.dmg" | cmp - "$2"' - "$APPS" "$DMG"
    say "hochgeladen: $APPS/download/Telrise.dmg"
  fi
  # dazu als Vorabversion mac-<Build> auf GitHub (Text: TelriseMac/NEUES.md und NEUES.en.md, vorher anpassen), nur aus gepushtem Stand
  if [ "${UPLOAD:-1}" = "1" ]; then
    case "$BUILD_HASH" in *+) say "GitHub: übersprungen (nicht committet)"; exit 1;; esac
    { echo "Telrise Softphone für macOS, Build $BUILD_NO ($BUILD_HASH). Mit Developer ID signiert und von Apple beglaubigt, nur Apple-Chip."
      echo; cat TelriseMac/NEUES.md
      echo; echo "---"; echo; echo "Telrise Softphone for macOS, build $BUILD_NO ($BUILD_HASH). Signed with Developer ID and notarized by Apple, Apple silicon only."
      echo; cat TelriseMac/NEUES.en.md; } > "$ZIEL/text.md"
    schritt "auf GitHub veröffentlichen" weitergabe-github.log gh release create "mac-$BUILD_NO" "$DMG" --prerelease \
      --target "$(git rev-parse HEAD)" --title "Telrise Softphone für macOS – Build $BUILD_NO (Vorabversion)" --notes-file "$ZIEL/text.md"
    say "GitHub: mac-$BUILD_NO"
  fi
  say "=== fertig: $DMG (Build $BUILD_NO) ==="
  exit 0
fi
if [ "${ONLY:-}" != "ios" ]; then
  say "--- macOS bauen"
  xcodebuild -project TelriseMac.xcodeproj -scheme TelriseMac -configuration Debug \
    -derivedDataPath "$DD" "${MACSIGNARGS[@]}" \
    CURRENT_PROJECT_VERSION="$BUILD_NO" TELRISE_BUILD_INFO="$BUILD_INFO" TELRISE_VERSION="$VERSION" build > build-logs/build-mac.log 2>&1
  MAC=$?
  if [ $MAC -eq 0 ] && [ "${MACSIGN:-1}" = "1" ]; then
    gleiche_regel "$DD/Build/Products/Debug/Telrise.app" --timestamp=none > build-logs/regel-mac.log 2>&1 \
      || { MAC=1; say "FEHLER: Signaturregel (siehe build-logs/regel-mac.log)"; }
  fi
  say "macOS: $([ $MAC -eq 0 ] && echo ERFOLG || echo "FEHLER ($MAC)")"
  [ $MAC -ne 0 ] && [ "${MACSIGN:-1}" = "1" ] && grep -q -i -E "error:.*(sign|provision|certificate|team)" build-logs/build-mac.log && \
    say "Hinweis: Signieren fehlgeschlagen – in Xcode unter Settings → Accounts anmelden (Team $TEAM)"
  grep -E "error:|warning: .*deprecated" build-logs/build-mac.log | sort -u | head -60 >> "$LOG"
fi

if [ "${ONLY:-}" != "mac" ]; then
  say "--- iOS bauen (generisches Gerät)"
  xcodebuild -project Telrise.xcodeproj -scheme Telrise -configuration Debug \
    -destination 'generic/platform=iOS' -derivedDataPath "$DD" "${SIGNARGS[@]}" \
    TELRISE_BUILD_INFO="$BUILD_INFO" TELRISE_VERSION="$VERSION" build > build-logs/build-ios.log 2>&1
  IOS=$?
  say "iOS: $([ $IOS -eq 0 ] && echo ERFOLG || echo "FEHLER ($IOS)")"
  grep -E "error:" build-logs/build-ios.log | sort -u | head -60 >> "$LOG"
fi

# Mac-App installieren: laufende App sauber beenden (meldet sich an der CME ab), nach /Applications kopieren,
# neu starten. So läuft immer eine feste Kopie, die ein neuer Build nicht unter der laufenden App ersetzt.
if [ "$MAC" = "0" ] && [ "${INSTALL:-1}" = "1" ] && [ "${MACSIGN:-1}" = "1" ]; then
  BID=$MACBUNDLE.mac
  SRC="$DD/Build/Products/Debug/Telrise.app"
  DEST=/Applications/Telrise.app
  if pgrep -f "/Telrise.app/Contents/MacOS/" >/dev/null 2>&1; then
    say "Mac-App beenden …"
    osascript -e "tell application id \"$BID\" to quit" >/dev/null 2>&1
    for i in {1..10}; do pgrep -f "/Telrise.app/Contents/MacOS/" >/dev/null 2>&1 || break; sleep 0.5; done
  fi
  if ditto "$SRC" "$DEST.new" 2>>"$LOG" && rm -rf "$DEST" && mv "$DEST.new" "$DEST"; then
    say "Mac-App installiert: $DEST (Build $BUILD_NO)"
    open "$DEST"
  else
    rm -rf "$DEST.new"
    say "FEHLER: konnte $DEST nicht ersetzen – Mac-App liegt in $SRC"
  fi
fi

say "=== fertig: macOS=$MAC iOS=$IOS ==="
