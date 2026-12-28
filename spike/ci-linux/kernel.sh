#!/bin/sh
# Builds Pulo's kernel plus spike/ci-linux/kernel.config into ~/.cache/pulo/ci-linux/kernel/.
# Pulo's own kernel is left alone. Needs what guest/kernel/build.sh needs.
set -eu
cd "$(dirname "$0")/../.."
cache="${PULO_CACHE:-$HOME/.cache/pulo}"
work=$(mktemp -d "$PWD/.kernel-ci.XXXXXX")
trap 'rm -rf "$work"' EXIT
cp guest/kernel/build.sh guest/kernel/SHA256SUMS "$work/"
cat guest/kernel/config spike/ci-linux/kernel.config > "$work/config"
mkdir -p "$cache/ci-linux/kernel"
tarball=$(awk '{ print $2 }' guest/kernel/SHA256SUMS)
if [ ! -f "$cache/ci-linux/kernel/$tarball" ] && [ -f "$cache/kernel/$tarball" ]; then
  cp -c "$cache/kernel/$tarball" "$cache/ci-linux/kernel/"
fi
PULO_CACHE="$cache/ci-linux" "$work/build.sh"
