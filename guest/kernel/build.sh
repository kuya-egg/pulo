#!/bin/sh
# Builds Pulo's Linux kernel from unmodified kernel.org source.
# Output: ~/.cache/pulo/kernel/Image. Needs a Docker-compatible engine on arm64;
# this is a build tool only, and Pulo itself never uses it.
# PULO_BUILD_CPUS limits the CPUs used (default 6).
set -eu
cd "$(dirname "$0")"

version=6.18.71
cpus="${PULO_BUILD_CPUS:-6}"
out="${PULO_CACHE:-$HOME/.cache/pulo}/kernel"
mkdir -p "$out"

tarball="linux-$version.tar.xz"
if [ ! -f "$out/$tarball" ]; then
  curl -fsSL "https://cdn.kernel.org/pub/linux/kernel/v6.x/$tarball" -o "$out/$tarball.part"
  mv "$out/$tarball.part" "$out/$tarball"
fi
want=$(awk -v f="$tarball" '$2 == f { print $1 }' SHA256SUMS)
got=$(shasum -a 256 "$out/$tarball" | cut -d' ' -f1)
if [ "$want" != "$got" ]; then
  echo "wrong SHA-256 for $tarball: $got" >&2
  exit 1
fi

docker run --rm -i --platform linux/arm64 --cpus "$cpus" \
  -v "$PWD:/config:ro" -v "$out:/out" \
  -e V="$version" -e CPUS="$cpus" debian:bookworm-slim sh -eu <<'EOF'
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq </dev/null
apt-get install -qq -y --no-install-recommends \
  gcc make bc bison flex perl xz-utils libc6-dev libssl-dev libelf-dev </dev/null >/dev/null
mkdir /src && tar -xJf "/out/linux-$V.tar.xz" -C /src --strip-components 1
cd /src
export KBUILD_BUILD_TIMESTAMP=@0 KBUILD_BUILD_USER=pulo KBUILD_BUILD_HOST=pulo
make -s KCONFIG_ALLCONFIG=/config/config allnoconfig </dev/null
# A misspelt or unmet option disappears silently, so check each one.
missing=0
for line in $(grep '^CONFIG_' /config/config); do
  if ! grep -qx "$line" .config; then echo "not applied: $line" >&2; missing=1; fi
done
for name in $(sed -n 's/^# \(CONFIG_[A-Z0-9_]*\) is not set$/\1/p' /config/config); do
  if grep -q "^$name=" .config; then echo "still on: $name" >&2; missing=1; fi
done
[ "$missing" = 0 ]
make -s -j"$CPUS" Image </dev/null
cp arch/arm64/boot/Image /out/Image.part
cp .config /out/full.config
mv /out/Image.part /out/Image
EOF
ls -l "$out/Image"
