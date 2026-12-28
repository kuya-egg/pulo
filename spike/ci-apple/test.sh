#!/bin/sh
# Everything NOTES.md measured, in one command. Downloads no installer and starts no VM. Needs the
# network, Xcode with an iOS simulator runtime, and about 16 GB of free disk while clone.py runs.
set -eu
cd "$(dirname "$0")"
work=$(mktemp -d /tmp/pulo-ci-apple.XXXXXX)
trap 'rm -rf "$work"' EXIT
failed=0
want() { # want NAME PATTERN FILE
  if grep -Eq "$2" "$3"; then echo "ok    $1"; else echo "FAIL  $1"; cat "$3"; failed=1; fi
}

blood build ci_apple_probe.main --release -o "$work/probe" > /dev/null
cp "$work/probe" "$work/unsigned"
codesign --sign - --force --entitlements entitlements.plist "$work/probe" 2>/dev/null
codesign --sign - --force "$work/unsigned" 2>/dev/null
mkdir "$work/vm" "$work/none"

"$work/probe" "$work/vm" > "$work/out" 2>&1 || true
cat "$work/out"
want "ad-hoc signed, with the entitlement: VM settings are valid" '^macOS VM configuration: valid' "$work/out"
want "the account for a first start is accepted" '^account without the setup assistant: accepted' "$work/out"
url=$(sed -n 's/^url: //p' "$work/out")
curl -sSfI "$url" | tr -d '\r' | awk -F': ' 'tolower($1) == "content-length" { printf "installer size: %s bytes (%.1f GB)\n", $2, $2 / 1e9 }'

"$work/unsigned" "$work/none" "$work/vm/hardware.model" > "$work/out" 2>&1 || true
want "without the entitlement the settings are refused" 'refused.*com.apple.security.virtualization' "$work/out"

./clone.py
sim/job.sh | tee "$work/out"
want "the simulator job ran and left the other devices alone" 'other simulator devices are as they were' "$work/out"
exit "$failed"
