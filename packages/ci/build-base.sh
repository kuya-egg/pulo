#!/bin/sh
# Builds the disk Linux CI jobs start from, ~/.cache/pulo/ci/base-ID.ext4, and prints its path: Ubuntu
# 24.04 arm64 with git, Docker and act (nektos/act, which runs a project's GitHub workflows here) and
# the user `runner`. ID is this script's hash, so a change builds a new disk and leaves the old one. Needs a
# Docker-compatible engine on arm64; this is a build tool only. The runner is not registered anywhere.
#
# Ubuntu, Docker and act are pinned by hash; Ubuntu's own packages are the newest there are.
set -eu
ubuntu=ubuntu:24.04@sha256:541f4bc68ba6724c7bbf055e3f8e9fd1be134f690a5521a22e7904249ed82f09
act=0.2.99
act_sha256=e7544abd0d74a06fd63a158a45c0f935c54a3f8759bf4c615034b1eb66d3a950
docker=29.10.2
docker_sha256=99b00c61e432feedd1c723fb95c9d8b639e7d46948d527346764f467611d205f

dir="${PULO_CACHE:-$HOME/.cache/pulo}/ci"
out="$dir/base-$(shasum -a 256 "$0" | cut -c1-12).ext4"
if [ -f "$out" ]; then echo "$out"; exit 0; fi
mkdir -p "$dir"
name="pulo-ci-base-$$"
trap 'docker rm -f "$name" >/dev/null 2>&1; rm -f "$out.part"' EXIT

docker run --name "$name" --platform linux/arm64 -i \
  -e ACT="$act" -e ACT_SHA256="$act_sha256" -e DOCKER="$docker" -e DOCKER_SHA256="$docker_sha256" \
  "$ubuntu" bash -euo pipefail >&2 <<'IN'
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -qq -y --no-install-recommends ca-certificates curl git sudo iproute2 nftables iptables >/dev/null

cd /tmp
curl -fsSL -o docker.tgz "https://download.docker.com/linux/static/stable/aarch64/docker-$DOCKER.tgz"
echo "$DOCKER_SHA256  docker.tgz" | sha256sum -c -
tar -xzf docker.tgz -C /usr/local/bin --strip-components 1
curl -fsSL -o act.tgz "https://github.com/nektos/act/releases/download/v$ACT/act_Linux_arm64.tar.gz"
echo "$ACT_SHA256  act.tgz" | sha256sum -c -
tar -xzf act.tgz -C /usr/local/bin act

groupadd -g 1001 runner
useradd -m -u 1001 -g 1001 -s /bin/bash runner
groupadd docker
usermod -aG docker,sudo runner
echo 'runner ALL=(ALL) NOPASSWD:ALL' > /etc/sudoers.d/runner
chmod 440 /etc/sudoers.d/runner
rm -rf /tmp/* /var/lib/apt/lists/* /var/cache/apt/*.bin /var/log/apt /var/log/dpkg.log
IN

docker export "$name" | docker run --rm -i --platform linux/arm64 -v "$dir:/out" "$ubuntu" bash -euo pipefail -c '
  mkdir /disk && tar -xpf - -C /disk --numeric-owner
  rm -f /disk/.dockerenv
  # 32 GB at most; the file only takes the space that is used.
  truncate -s 32G "/out/$1"
  mkfs.ext4 -q -F -m 0 -L pulo-ci -E lazy_itable_init=1,lazy_journal_init=1 -d /disk "/out/$1"
' - "$(basename "$out").part" >&2
mv "$out.part" "$out"
echo "$out"
