#!/bin/sh
# Writes release/pulo.rb, the Homebrew cask for release/Pulo-VERSION.dmg. Publishes nothing: it goes
# in Casks/ of the tap github.com/kuya-egg/homebrew-pulo once the download is up.
set -eu
cd "$(dirname "$0")/.."
version=$(plutil -extract CFBundleShortVersionString raw apps/mac/Info.plist)
dmg="release/Pulo-$version.dmg"
[ -f "$dmg" ] || { echo "$dmg is missing; run tools/release.sh --notarize first" >&2; exit 1; }
sha=$(shasum -a 256 "$dmg" | cut -d' ' -f1)
cat > release/pulo.rb <<RUBY
cask "pulo" do
  version "$version"
  sha256 "$sha"

  url "https://github.com/kuya-egg/pulo/releases/download/v#{version}/Pulo-#{version}.dmg"
  name "Pulo"
  desc "Gives every coding agent its own code, databases and ports"
  homepage "https://github.com/kuya-egg/pulo"

  depends_on arch: :arm64
  depends_on macos: :sequoia

  app "Pulo.app"
  binary "#{appdir}/Pulo.app/Contents/Resources/pulo"

  uninstall quit: "dev.pulo.mac"

  # No zap: ~/.pulo holds the code agents are working on.

  caveats <<~EOS
    Your islands, their code and their databases are in ~/.pulo, and stay there
    when you uninstall Pulo. Before uninstalling, remove the islands you no
    longer need with 'pulo rm NAME', then run 'pulo daemon stop'.
  EOS
end
RUBY
echo "release/pulo.rb"
