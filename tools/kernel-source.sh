#!/bin/sh
# Makes release/pulo-kernel-source-VERSION.tar, which the GPL asks for next to every download of the
# app: Linux as kernel.org published it, the settings of both kernels, and what builds them.
# Refuses when a kernel in dist/lib isn't the one these settings made. Publishes nothing.
set -eu
cd "$(dirname "$0")/.."
cache="${PULO_CACHE:-$HOME/.cache/pulo}"
tarball=$(awk '{ print $2 }' guest/kernel/SHA256SUMS)
version=${tarball#linux-}; version=${version%.tar.xz}
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
to="$work/pulo-kernel-source-$version"
mkdir -p "$to/guest/kernel" "$to/spike/ci-linux" release

check() { # check SHIPPED BUILT-IN SETTINGS...
  shipped=$1; built=$2; shift 2
  cmp -s "$shipped" "$built/Image" || { echo "$shipped isn't the kernel in $built; build it again" >&2; exit 1; }
  # Later settings win, as they do in the build.
  cat "$@" | awk '/^CONFIG_/ { split($0, a, "="); want[a[1]] = $0 }
    /^# CONFIG_[A-Z0-9_]* is not set$/ { want[$2] = $0 } END { for (k in want) print want[k] }' > "$work/wanted"
  while IFS= read -r line; do
    case $line in
      CONFIG_*) grep -qxF "$line" "$built/full.config" || { echo "$shipped was built without $line" >&2; exit 1; } ;;
      *) name=${line#\# }; name=${name% is not set}
         ! grep -q "^$name=" "$built/full.config" || { echo "$shipped was built with $name" >&2; exit 1; } ;;
    esac
  done < "$work/wanted"
}
check dist/lib/Image "$cache/kernel" guest/kernel/config
check dist/lib/ci.Image "$cache/ci-linux/kernel" guest/kernel/config spike/ci-linux/kernel.config

cp guest/kernel/SHA256SUMS guest/kernel/build.sh guest/kernel/config "$to/guest/kernel/"
cp spike/ci-linux/kernel.config spike/ci-linux/kernel.sh "$to/spike/ci-linux/"
cp "$cache/kernel/full.config" "$to/guest/kernel/full.config"
cp "$cache/ci-linux/kernel/full.config" "$to/spike/ci-linux/full.config"
cp -c "$cache/kernel/$tarball" "$to/"
(cd "$to" && shasum -a 256 -c guest/kernel/SHA256SUMS >/dev/null) || { echo "$tarball isn't kernel.org's" >&2; exit 1; }
cp -R licenses/linux "$to/licenses"
cat > "$to/README" <<TEXT
The complete source of the two Linux kernels in Pulo, https://github.com/kuya-egg/pulo.

$tarball is as kernel.org published it; Pulo changes nothing in it. To build them, with Docker on arm64:

  mkdir -p ~/.cache/pulo/kernel && cp $tarball ~/.cache/pulo/kernel/
  guest/kernel/build.sh       # lib/Image, from guest/kernel/config
  spike/ci-linux/kernel.sh    # lib/ci.Image, with spike/ci-linux/kernel.config added

full.config beside each is what the build made of its settings. Linux is under GPL-2.0: see licenses.
TEXT
out="release/pulo-kernel-source-$version.tar"
tar -cf "$out.part" -C "$work" "pulo-kernel-source-$version"
mv "$out.part" "$out"
echo "$out  $(shasum -a 256 "$out" | cut -d' ' -f1)"
