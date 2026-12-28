#!/bin/sh
# One iOS test job without a VM: a fresh simulator device in this Mac's own CoreSimulator, a
# build and test in a temporary folder, then both are deleted. Times each step, in seconds.
set -eu
cd "$(dirname "$0")"
type=${PULO_SIM_TYPE:-com.apple.CoreSimulator.SimDeviceType.iPhone-17}
work=$(mktemp -d /tmp/pulo-ci-apple.XXXXXX)
udid=
cleanup() {
  if [ -n "$udid" ]; then
    xcrun simctl shutdown "$udid" >/dev/null 2>&1 || true
    xcrun simctl delete "$udid" >/dev/null 2>&1 || true
    rm -rf "$HOME/Library/Logs/CoreSimulator/$udid"
  fi
  rm -rf "$work"
}
trap cleanup EXIT
trap 'exit 130' INT TERM

# Only the other devices' names and identifiers: their state is their users' business.
others() { xcrun simctl list devices | grep -v 'pulo-ci-' | grep -Eo '^ +.*\([0-9A-F-]{36}\)'; }
others > "$work/before"
cp -R Fixture "$work/project"
echo "the Mac's secret" > "$work/canary"
now() { perl -MTime::HiRes=time -e 'printf "%.3f", time'; }
step() { # step NAME COMMAND...
  name=$1; shift
  from=$(now)
  "$@" > "$work/$name.log" 2>&1 || { echo "FAIL $name"; tail -30 "$work/$name.log"; exit 1; }
  echo "$name $(echo "$(now) - $from" | bc)" | awk '{printf "  %-20s %6.1f s\n", $1, $2}'
}
xc() { ( cd "$work/project" && TEST_RUNNER_PULO_CANARY="$work/canary" xcodebuild "$@" -scheme Tiny -parallel-testing-enabled NO ); }

echo "iOS simulator job"
started=$(now)
step create xcrun simctl create "pulo-ci-$$" "$type"
udid=$(tail -1 "$work/create.log")
dest="platform=iOS Simulator,id=$udid"
step boot xcrun simctl bootstatus "$udid" -b
step build xc build-for-testing -destination "$dest" -derivedDataPath "$work/derived"
step test xc test-without-building -destination "$dest" -derivedDataPath "$work/derived"
grep -h '^ISOLATION' "$work/test.log" | sed "s|$work|\$JOB|; s/^/    /"
[ -f "$work/canary.escaped" ] && echo "    ISOLATION the test's file is on the Mac"
# Every process of this device descends from its own launchd_sim.
pids=$(ps -axo pid=,ppid=,command= | awk -v id="$udid" '
  { parent[$1] = $2 } /launchd_sim/ && index($0, id) { root = $1 }
  END { for (p in parent) for (q = p; q > 1; q = parent[q]) if (q == root) { print p; break } }')
memory=$(footprint $(printf ' -p %s' $pids) 2>/dev/null | awk '/TOTAL$/ { line = $1 " " $2 } END { print line }')
echo "  booted device: $(echo "$pids" | wc -l | tr -d ' ') processes, $memory of its own memory (footprint)"
size=$(du -sk "$HOME/Library/Developer/CoreSimulator/Devices/$udid" | awk '{printf "%.0f", $1 / 1024}')
build=$(du -sk "$work/derived" | awk '{printf "%.0f", $1 / 1024}')
step shutdown xcrun simctl shutdown "$udid"
step delete xcrun simctl delete "$udid"
rm -rf "$HOME/Library/Logs/CoreSimulator/$udid"
[ ! -e "$HOME/Library/Developer/CoreSimulator/Devices/$udid" ]
udid=
echo "  whole job $(echo "$(now) - $started" | bc | awk '{printf "%.1f", $1}') s, device $size MB, build output $build MB"

echo "macOS job, on this Mac as this user"
step mac-test xc test -destination "platform=macOS" -derivedDataPath "$work/derived-mac"

others > "$work/after"
diff "$work/before" "$work/after" && echo "the other simulator devices are as they were"
