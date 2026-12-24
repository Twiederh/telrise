#!/bin/zsh
# Baut DR-Scan.app (nur Apple-Chip) nach build/. Mit INSTALL=1 zusätzlich nach /Applications.
# Builds DR-Scan.app (Apple silicon only) into build/. INSTALL=1 also copies it to /Applications.
set -e
cd "${0:A:h}"
# FAX=1 baut stattdessen „Telrise Fax“: nur Drucker und Fax-Zugang, ohne Scanner. / builds “Telrise Fax” instead: printer and fax only.
[[ -f Lokal.sh ]] && source ./Lokal.sh      # eigene Werte, siehe Lokal.sh.example / own values
swift build -c release --arch arm64
NAME="DR-Scan"; [[ "$FAX" == 1 ]] && { NAME="Telrise Fax"; BUNDLE_ID=${FAX_BUNDLE_ID:-org.telrise.fax}; PAPERLESS_BISHER= }
DMG=${NAME// /-}.dmg; APP="build/$NAME.app"
rm -rf "$APP"; mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources" build/DR.iconset build/FAX.iconset
cp "$(swift build -c release --arch arm64 --show-bin-path)/DRScan" "$APP/Contents/MacOS/DRScan"
cp Info.plist "$APP/Contents/Info.plist"
/usr/libexec/PlistBuddy -c "Set :CFBundleVersion $(date +%Y%m%d%H%M)" "$APP/Contents/Info.plist"   # steigt bei jedem Bau, danach richtet sich der Updater
[[ -n "$BUNDLE_ID" ]] && plutil -replace CFBundleIdentifier -string "$BUNDLE_ID" "$APP/Contents/Info.plist"
[[ -n "$PAPERLESS_BISHER" ]] && plutil -replace PaperlessBisher -string "$PAPERLESS_BISHER" "$APP/Contents/Info.plist"
if [[ "$FAX" == 1 ]]; then
  P="$APP/Contents/Info.plist"
  for k in CFBundleName CFBundleDisplayName; do plutil -replace $k -string "$NAME" "$P"; done
  plutil -replace CFBundleShortVersionString -string "$(<drucker/VERSION)" "$P"; plutil -replace NurFax -bool true "$P"
  for k in NSBonjourServices UTExportedTypeDeclarations CFBundleDocumentTypes; do plutil -remove $k "$P"; done; plutil -remove NSAppTransportSecurity "$P"
  plutil -replace NSLocalNetworkUsageDescription -string "Telrise Fax spricht mit Deiner Telefonanlage. / Telrise Fax talks to your phone system." "$P"
  [[ -f build/FAX.icns ]] || { swift icon.swift build/FAX.iconset fax && iconutil -c icns build/FAX.iconset -o build/FAX.icns }
fi
[[ -f build/DR.icns ]] || { swift icon.swift build/DR.iconset && iconutil -c icns build/DR.iconset -o build/DR.icns }
if [[ "$FAX" == 1 ]]; then cp build/FAX.icns "$APP/Contents/Resources/DR.icns"; else cp build/DR.icns "$APP/Contents/Resources/DR.icns"; fi
cp drucker/TelriseFax.ppd "$APP/Contents/Resources/"
ID=$(security find-identity -v -p codesigning | awk '/Developer ID Application/{print $2; exit}')
if [[ "$FAX" != 1 ]]; then     # Druckertreiber für den EPSON ET-2870 / printer driver
  F="$APP/Contents/Resources/rastertoescpr"
  clang -O2 -Wall -Wno-deprecated-declarations -arch arm64 -mmacosx-version-min=14.0 epson/rastertoescpr.c -lcups -o "$F"
  Z=(); [[ "$WEITERGABE" == 1 ]] && Z=(--timestamp)
  codesign --force --options runtime $Z --sign "${ID:--}" "$F"; cp epson/ET-2870.ppd "$APP/Contents/Resources/"
fi
[[ "$FAX" == 1 ]] || for s in de en; do mkdir -p "$APP/Contents/Resources/$s.lproj"; cp "$s.strings" "$APP/Contents/Resources/$s.lproj/InfoPlist.strings"; done
codesign --force --options runtime --sign "${ID:--}" "$APP"
codesign --verify --strict "$APP" && echo "Fertig: $PWD/$APP"
if [[ "$INSTALL" == 1 ]]; then ditto "$APP" "/Applications/$NAME.app" && echo "Installiert: /Applications/$NAME.app"; fi

# WEITERGABE=1: von Apple beglaubigen, DMG erstellen und nach $APPS_URL hochladen (UPLOAD=0 schaltet das Hochladen ab).
# WEITERGABE=1: notarise, create a DMG and upload it to $APPS_URL (UPLOAD=0 skips the upload).
if [[ "$WEITERGABE" == 1 ]]; then
  APPS=$APPS_URL; PROFIL=${NOTAR_PROFIL:-telrise}; D=build/$DMG
  beglaubigen() { local a; a=$(xcrun notarytool submit "$1" --keychain-profile $PROFIL --wait 2>&1) || true
    [[ "$a" == *"status: Accepted"* ]] || { echo "Beglaubigung gescheitert:"; echo "$a"; exit 1; } }
  codesign --force --options runtime --timestamp --sign "$ID" "$APP"
  ditto -c -k --keepParent "$APP" build/app.zip; beglaubigen build/app.zip; xcrun stapler staple -q "$APP"
  spctl -a -t exec "$APP"
  rm -rf build/dmg; mkdir build/dmg; ditto "$APP" "build/dmg/$NAME.app"; ln -s /Applications build/dmg/Applications
  hdiutil create -quiet -volname "$NAME" -srcfolder build/dmg -ov -format UDZO $D
  codesign --force --timestamp --sign "$ID" $D; beglaubigen $D; xcrun stapler staple -q $D
  echo "Beglaubigt: $PWD/$D"
  if [[ -n "$APPS" && "${UPLOAD:-1}" == 1 ]]; then
    curl -sSf -F "file=@$D" "$APPS/upload" >/dev/null
    curl -sSf "$APPS/download/$DMG" | cmp - $D && echo "Hochgeladen: $APPS/download/$DMG"
  fi
fi
