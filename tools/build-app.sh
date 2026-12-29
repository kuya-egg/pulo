#!/bin/sh
# Builds dist/Pulo.app: the window, with the pulo command and its Linux files inside, so the app
# works by itself. Needs Xcode for the icon. Runs tools/build.sh first; --only-app skips that and uses the dist/ that is there.
set -eu
cd "$(dirname "$0")/.."
[ "${1:-}" = --only-app ] || tools/build.sh
[ -x dist/pulo ] || { echo "dist/pulo is missing; run tools/build.sh first" >&2; exit 1; }
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
app="$work/Pulo.app/Contents"
mkdir -p "$app/MacOS" "$app/Resources"
cp apps/mac/Info.plist "$app/"
# The type, with its licence.
cp -R apps/mac/Fonts "$app/Resources/Fonts"
# The licences of everything else in it. The kernels' own has to go wherever they go.
cp -R licenses "$app/Resources/licenses"
cp LICENSE "$app/Resources/licenses/pulo"
# The icon and the accent colour (a grey). The person's own accent colour, if they picked one, wins.
xcrun actool apps/mac/Pulo.icon apps/mac/Assets.xcassets --compile "$app/Resources" --platform macosx \
  --minimum-deployment-target 15.0 --app-icon Pulo --accent-color AccentColor \
  --output-partial-info-plist "$work/partial.plist" --output-format human-readable-text --errors >"$work/actool.log" 2>&1 ||
  { cat "$work/actool.log" >&2; exit 1; }
blood build pulo_mac.main --release -o "$app/MacOS/Pulo"
# In Resources, because a Mac's disk doesn't tell pulo from Pulo in the same folder. Instant copies.
cp -c dist/pulo "$app/Resources/pulo"
cp -cR dist/lib "$app/Resources/lib"
codesign --sign - --force --entitlements apps/cli/entitlements.plist "$app/Resources/pulo"
codesign --sign - --force "$work/Pulo.app"
codesign --verify --strict "$work/Pulo.app"
rm -rf dist/Pulo.app
mv "$work/Pulo.app" dist/
