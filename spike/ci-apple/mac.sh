#!/bin/sh
# Builds `mac`, signs it for virtualization and runs it: ./mac.sh fetch | install | start | ssh | xcode | stop | job
set -eu
here=$(cd "$(dirname "$0")" && pwd)
dir=${PULO_MACOS_DIR:-$HOME/.cache/pulo/macos}
mkdir -p "$dir"
chmod 700 "$dir"
# Signed beside the old one and then moved over it, so a `mac start` still running is left alone.
(cd "$here" && blood build ci_apple_mac.main --release -o "$dir/mac.new" > /dev/null)
codesign --sign - --force --entitlements "$here/entitlements.plist" "$dir/mac.new" 2>/dev/null
mv "$dir/mac.new" "$dir/mac"
exec "$dir/mac" "$@"
