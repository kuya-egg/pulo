#!/bin/sh
# Builds pulo into dist/: the signed program, and lib/ beside it with the kernel, the guest and
# the empty disk, for CI jobs their kernel (ci.Image) and first program (ci.cpio), and for Kubernetes,
# which runs on ci.Image too, its first program (node.cpio). Build the
# kernels and disk first: guest/kernel/build.sh, spike/ci-linux/kernel.sh and tools/empty-disk.sh.
set -eu
cd "$(dirname "$0")/.."
cache="${PULO_CACHE:-$HOME/.cache/pulo}"
for f in kernel/Image ci-linux/kernel/Image empty.ext4; do
  [ -f "$cache/$f" ] || { echo "missing $cache/$f; see the top of tools/build.sh" >&2; exit 1; }
done
mkdir -p dist/lib
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
toolchain=$(tools/guest-toolchain.sh)
( eval "$toolchain"; blood build pulo_guest.main --release --target aarch64-unknown-linux-musl -o "$work/init" )
( cd "$work" && echo init | cpio -o -H newc --quiet > init.cpio )
mkdir "$work/ci"
( eval "$toolchain"; blood build pulo_job.main --release --target aarch64-unknown-linux-musl -o "$work/ci/init" )
chmod 755 "$work/ci/init"
( cd "$work/ci" && echo init | cpio -o -H newc --quiet > ../ci.cpio )
mkdir "$work/node"
( eval "$toolchain"; blood build pulo_node.main --release --target aarch64-unknown-linux-musl -o "$work/node/init" )
chmod 755 "$work/node/init"
( cd "$work/node" && echo init | cpio -o -H newc --quiet > ../node.cpio )
blood build pulo.main --release -o "$work/pulo"
# macOS only lets a signed program start a VM.
codesign --sign - --force --entitlements apps/cli/entitlements.plist "$work/pulo"
# cp -c makes an instant copy; renaming over the old files leaves running boxes theirs.
cp -c "$cache/kernel/Image" "$work/"
cp -c "$cache/ci-linux/kernel/Image" "$work/ci.Image"
tools/pack-disk.py "$cache/empty.ext4" "$work/empty.disk"
rm -f dist/lib/empty.ext4
mv -f "$work/init.cpio" "$work/Image" "$work/empty.disk" "$work/ci.cpio" "$work/ci.Image" "$work/node.cpio" dist/lib/
mv -f "$work/pulo" dist/pulo
