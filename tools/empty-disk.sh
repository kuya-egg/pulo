#!/bin/sh
# Makes an empty Linux (ext4) disk that new VMs start from: ~/.cache/pulo/empty.ext4
# Needs a Docker-compatible engine; this is a build tool only.
set -eu
out="${PULO_CACHE:-$HOME/.cache/pulo}"
mkdir -p "$out"
docker run --rm --platform linux/arm64 -v "$out:/out" alpine:3.23 sh -euc '
  apk add -q e2fsprogs
  rm -f /out/empty.ext4.part
  truncate -s 4G /out/empty.ext4.part
  mkfs.ext4 -q -F -m 0 -L pulo -E lazy_itable_init=1,lazy_journal_init=1 /out/empty.ext4.part
  mv /out/empty.ext4.part /out/empty.ext4'
ls -ls "$out/empty.ext4"
