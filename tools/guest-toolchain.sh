#!/bin/sh
# Prepares what Blood needs to build Linux programs on a Mac: a linker (LLD)
# and musl, a small C library. Prints the settings to use:
#   eval "$(tools/guest-toolchain.sh)"
# Needs uv and a Docker-compatible engine on arm64. These are build tools only.
set -eu
dir="${PULO_CACHE:-$HOME/.cache/pulo}/guest-toolchain"
lib="$dir/musl/usr/lib/aarch64-linux-musl"
mkdir -p "$dir/bin"
if [ ! -x "$dir/bin/ld.lld" ]; then
  uv venv -q --clear "$dir/venv" >&2
  uv pip install -q --python "$dir/venv/bin/python" ziglang==0.17.1 >&2
  zig=$(find "$dir/venv" -path '*ziglang/zig' -type f)
  printf '#!/bin/sh\nexec "%s" ld.lld "$@"\n' "$zig" > "$dir/bin/ld.lld"
  chmod +x "$dir/bin/ld.lld"
fi
if [ ! -f "$lib/crtend.o" ]; then
  mkdir -p "$lib"
  docker run --rm --platform linux/arm64 -v "$dir/musl:/out" alpine:3.23 sh -euc '
    apk add -q musl-dev linux-headers gcc
    mkdir -p /out/usr/include && cp -r /usr/include/. /out/usr/include/
    to=/out/usr/lib/aarch64-linux-musl
    cp /usr/lib/crt1.o /usr/lib/crti.o /usr/lib/crtn.o /usr/lib/rcrt1.o /usr/lib/Scrt1.o /usr/lib/lib*.a $to/
    for f in libgcc.a libgcc_eh.a crtbeginT.o crtend.o; do cp "$(find /usr/lib/gcc -name $f)" $to/; done
  ' >&2
fi
echo "export PATH=\"$dir/bin:\$PATH\" BLOOD_MUSL_SYSROOT=\"$dir/musl\""
