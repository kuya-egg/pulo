#!/bin/sh
# Builds and signs what the container tests need, into the folder given.
# Build first: guest/kernel/build.sh and tools/empty-disk.sh.
set -eu
out="$1"
cd "$(dirname "$0")/../.."
cache="${PULO_CACHE:-$HOME/.cache/pulo}"
for f in kernel/Image empty.ext4; do [ -f "$cache/$f" ] || { echo "missing $cache/$f; see the top of this script" >&2; exit 1; }; done
toolchain=$(tools/guest-toolchain.sh)
( eval "$toolchain"
  blood build run_guest.main --release --target aarch64-unknown-linux-musl -o "$out/init"
  blood build probe.main --release --target aarch64-unknown-linux-musl -o "$out/probe" )
blood build run_host.main --release -o "$out/run_host"
blood build image_pull.main --release -o "$out/image_pull"
codesign --sign - --force --entitlements spike/boot/host/entitlements.plist "$out/run_host" 2>/dev/null
( cd "$out" && echo init | cpio -o -H newc --quiet > init.cpio )
