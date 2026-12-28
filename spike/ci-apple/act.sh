#!/bin/sh
# Runs fixture/'s workflow with act inside a throwaway VM. act is one release, checked against the
# hash below; only the download here uses the network, and no token or setting of the Mac goes in.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
dir=${PULO_MACOS_DIR:-$HOME/.cache/pulo/macos}
version=v0.2.99
sha256=53e650238211e6af86458c252e896dac30497eb16fecf08dd7fef4d9ce6eec5b
archive=$dir/act/$version.tar.gz
if [ ! -f "$archive" ]; then
  mkdir -p "$dir/act"
  curl -sSfL -o "$archive.part" "https://github.com/nektos/act/releases/download/$version/act_Darwin_arm64.tar.gz"
  mv "$archive.part" "$archive"
fi
echo "$sha256  $archive" | shasum -a 256 -c - > /dev/null
work=$(mktemp -d /tmp/pulo-act.XXXXXX)
trap 'rm -rf "$work"' EXIT
cp -R "$here/fixture/." "$work"
rm -rf "$work/.build"
tar -xzf "$archive" -C "$work" act
printf 'mv act ~/act\nexec ~/act -P macos-latest=-self-hosted\n' > "$work.sh"
trap 'rm -rf "$work" "$work.sh"' EXIT
"$here/mac.sh" job "${1:-act}" "$work" "$work.sh"
