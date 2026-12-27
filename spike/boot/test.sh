#!/bin/sh
# M0 check 1: a Blood program on the Mac boots Linux, whose first program is
# also written in Blood, and they exchange a message.
# Build the kernel first: guest/kernel/build.sh
set -u
cd "$(dirname "$0")/../.."
cache="${PULO_CACHE:-$HOME/.cache/pulo}"
kernel="$cache/kernel/Image"
[ -f "$kernel" ] || { echo "no kernel; run guest/kernel/build.sh" >&2; exit 1; }
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

toolchain=$(tools/guest-toolchain.sh)
( eval "$toolchain"
  blood build boot_guest.main --release --target aarch64-unknown-linux-musl -o "$work/init" )
blood build boot_host.main --release -o "$work/boot_host"
codesign --sign - --force --entitlements spike/boot/host/entitlements.plist "$work/boot_host" 2>/dev/null

# The guest is the only file in the VM.
( cd "$work" && echo init | cpio -o -H newc --quiet > good.cpio
  mkdir bad && echo "not a program" > bad/init && chmod +x bad/init
  cd bad && echo init | cpio -o -H newc --quiet > ../bad.cpio )

# macOS has no `timeout` command, so let an alarm end a boot that hangs.
boot() { perl -e 'alarm 20; exec @ARGV' "$work/boot_host" "$@"; }
failed=0
report() { if [ "$1" = 0 ]; then echo "ok    $2"; else echo "FAIL  $2"; failed=1; fi; }

for i in 1 2 3 4 5; do
  rc=0
  out=$(boot "$kernel" "$work/good.cpio" 2>"$work/console") || rc=$?
  echo "$out" | grep -Eq '^pid 1 on Linux [0-9.]+ heard: hello from the Mac \([0-9]+ ms after start\)$' || rc=1
  report "$rc" "boot $i: ${out:-$(tail -3 "$work/console")}"
done

# A broken setup must end with an error, never hang or report success.
boot /no/such/kernel "$work/good.cpio" >/dev/null 2>"$work/e1" & a=$!
boot "$kernel" "$work/bad.cpio" >/dev/null 2>"$work/e2" & b=$!
rc=0; wait "$a" || rc=$?; [ "$rc" = 1 ] && grep -q 'boot failed' "$work/e1"; report $? "missing kernel is an error"
rc=0; wait "$b" || rc=$?; [ "$rc" = 1 ] && grep -q 'boot failed' "$work/e2"; report $? "broken guest is an error"
exit "$failed"
