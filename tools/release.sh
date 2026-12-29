#!/bin/sh
# Makes the download: release/Pulo-VERSION.dmg, signed, and with --notarize checked by Apple, so it
# opens on any Mac without a warning. Publishes nothing.
#
# tools/release.sh             signs only, to try it here
# tools/release.sh --notarize  also sends it to Apple and waits, usually a few minutes
#
# Needs a "Developer ID Application" certificate in the keychain; PULO_SIGN_AS picks one of several.
# --notarize needs the login once, kept in the keychain: xcrun notarytool store-credentials pulo
set -eu
cd "$(dirname "$0")/.."
[ -z "$(git status --porcelain)" ] || { echo "commit or put away your changes first; a release is made from a commit" >&2; exit 1; }
identity="${PULO_SIGN_AS:-Developer ID Application}"
security find-identity -v -p codesigning | grep -q "$identity" || { echo "no \"$identity\" certificate in the keychain" >&2; exit 1; }
if [ "${1:-}" = --notarize ]; then
  xcrun notarytool history --keychain-profile pulo >/dev/null 2>&1 ||
    { echo "Apple's login is missing; run: xcrun notarytool store-credentials pulo" >&2; exit 1; }
fi
version=$(plutil -extract CFBundleShortVersionString raw apps/mac/Info.plist)
tools/build-app.sh

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
mkdir -p "$work/disk" release
cp -cR dist/Pulo.app "$work/disk/"
app="$work/disk/Pulo.app"
# From the inside out. The hardened runtime and Apple's timestamp are what notarizing asks for.
codesign --sign "$identity" --force --options runtime --timestamp --identifier dev.pulo.cli \
  --entitlements apps/cli/entitlements.plist "$app/Contents/Resources/pulo"
codesign --sign "$identity" --force --options runtime --timestamp "$app"
codesign --verify --strict --deep "$app"

ln -s /Applications "$work/disk/Applications"
dmg="release/Pulo-$version.dmg"
rm -f "$dmg"
hdiutil create -quiet -volname Pulo -srcfolder "$work/disk" -fs APFS -format ULFO "$dmg"
codesign --sign "$identity" --timestamp "$dmg"

if [ "${1:-}" = --notarize ]; then
  xcrun notarytool submit "$dmg" --keychain-profile pulo --wait
  xcrun stapler staple "$dmg"
  spctl --assess --type open --context context:primary-signature "$dmg"
fi
echo "$dmg  $(shasum -a 256 "$dmg" | cut -d' ' -f1)"
# What goes up beside it: the kernels' source, which has to, and the Homebrew cask.
tools/kernel-source.sh
tools/cask.sh
