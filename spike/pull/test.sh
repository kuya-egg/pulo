#!/bin/sh
# End-to-end checks of image_pull against Docker Hub. Needs jq and docker buildx
# (docker is the independent source for digests and diff_ids).
# IMAGE_PULL=/path/to/binary skips the build.
set -u
here=$(cd "$(dirname "$0")" && pwd)
tmp=$(mktemp -d /tmp/image-pull-test.XXXXXX) || exit 1
pids=
cleanup() {
    for p in $pids; do
        pkill -P "$p" 2>/dev/null
        kill "$p" 2>/dev/null
    done
    rm -rf "$tmp"
}
trap cleanup EXIT
trap 'exit 130' INT TERM HUP

# t SECONDS COMMAND...: the command dies with SIGALRM if it takes longer.
t() { perl -e 'alarm shift; exec @ARGV or die "exec: $!\n"' "$@"; }
die() { echo "$*"; exit 1; }
sha() { t 60 shasum -a 256 "$@" | cut -d' ' -f1; }
header() { head -c 65536 "$1" | tr -d '\000'; }
raw() { t 40 docker buildx imagetools inspect --raw "$1"; }
arm64_digest() {
    raw "$1" | jq -r '.manifests[] | select(.platform.os == "linux" and .platform.architecture == "arm64") | .digest'
}
# expect STATUS OUTDIR CACHE REF: the pull exits STATUS, says one line, leaves no files.
expect() {
    want=$1 dir=$2 cache=$3 ref=$4
    mkdir -p "$dir" "$cache"
    t 40 "$pull" "$ref" "$dir/out" --cache "$cache" >"$dir.stdout" 2>"$dir.stderr"
    got=$?
    [ "$got" = "$want" ] || die "'$ref': exit $got, wanted $want: $(cat "$dir.stderr")"
    [ "$(wc -l <"$dir.stderr" | tr -d ' ')" = 1 ] || die "'$ref': stderr is not one line"
    [ -z "$(ls -A "$dir")" ] || die "'$ref': left files: $(ls -A "$dir")"
    [ -z "$(ls -A "$cache")" ] || die "'$ref': left files in the cache: $(ls -A "$cache")"
}

case_postgres() {
    d=$tmp/postgres
    mkdir "$d"
    image=postgres:18-alpine
    t 50 "$pull" $image "$d/a" --cache "$d/cache" || die "pull failed"
    header "$d/a" >"$d/header.json"
    jq -e '
        (keys == ["cmd","digest","entrypoint","env","image","layers","stop_signal","user","version","workdir"])
        and .version == 1 and .image == "docker.io/library/postgres:18-alpine"
        and .entrypoint == ["docker-entrypoint.sh"] and .cmd == ["postgres"]
        and .stop_signal == "SIGINT" and (.layers | length > 0) and .layers[0].offset == 65536
    ' "$d/header.json" >/dev/null || die "bad header: $(cat "$d/header.json")"

    digest=$(jq -r .digest "$d/header.json")
    [ "$digest" = "$(arm64_digest $image)" ] || die "header digest is not docker's linux/arm64 manifest"
    t 40 docker buildx imagetools inspect --format '{{json .Image}}' "postgres@$digest" |
        jq -r '.rootfs.diff_ids[]' >"$d/want"
    [ -s "$d/want" ] || die "docker gave no diff_ids"

    : >"$d/got"
    end=65536
    jq -r '.layers[] | "\(.offset) \(.size)"' "$d/header.json" >"$d/layers"
    while read -r offset size; do
        [ $((offset % 512)) = 0 ] && [ "$offset" = "$end" ] || die "layer at $offset, expected $end"
        end=$((offset + (size + 511) / 512 * 512))
        tail -c +$((offset + 1)) "$d/a" | head -c "$size" >"$d/layer.tar"
        t 40 /usr/bin/tar -tf "$d/layer.tar" >/dev/null || die "tar cannot list the layer at $offset"
        echo "sha256:$(sha "$d/layer.tar")" >>"$d/got"
    done <"$d/layers"
    cmp -s "$d/want" "$d/got" || die "layer hashes differ from diff_ids: $(diff "$d/want" "$d/got")"
    [ "$(wc -c <"$d/a" | tr -d ' ')" = "$end" ] || die "bundle has trailing or missing bytes"

    # A downloaded blob is renamed into place, so unchanged inodes mean no download.
    ls -i "$d/cache" >"$d/before"
    t 50 "$pull" $image "$d/b" --cache "$d/cache" || die "second pull failed"
    ls -i "$d/cache" >"$d/after"
    cmp -s "$d/before" "$d/after" || die "second pull downloaded blobs again"
    cmp -s "$d/a" "$d/b" || die "second pull gave a different file"
}

case_corrupt_cache() {
    d=$tmp/corrupt
    mkdir "$d"
    t 40 "$pull" alpine:3.23 "$d/a" --cache "$d/cache" || die "pull failed"
    blob=$d/cache/$(ls -S "$d/cache" | head -n 1)
    good=$(sha "$blob")
    # Same size, different bytes: only the hash can tell.
    printf 'corrupted' | dd of="$blob" bs=1 seek=100 conv=notrunc 2>/dev/null
    [ "$(sha "$blob")" != "$good" ] || die "could not corrupt the blob"
    t 40 "$pull" alpine:3.23 "$d/b" --cache "$d/cache" || die "pull with a corrupted cache failed"
    [ "$(sha "$blob")" = "$good" ] || die "corrupted blob was not replaced"
    cmp -s "$d/a" "$d/b" || die "bundle differs after repairing the cache"
}

case_not_found() {
    expect 1 "$tmp/no-tag" "$tmp/no-tag-cache" alpine:no-such-tag-pulo
    expect 1 "$tmp/no-repo" "$tmp/no-repo-cache" pulo-no-such-image-7f3a9c
}

case_digest() {
    d=$tmp/digest
    mkdir "$d"
    index=$(t 40 docker buildx imagetools inspect --format '{{json .Manifest}}' alpine:3.23 | jq -r .digest)
    case $index in sha256:*) ;; *) die "docker gave no digest" ;; esac
    t 40 "$pull" "alpine@$index" "$d/a" --cache "$d/cache" || die "pull by digest failed"
    header "$d/a" | jq -e --arg image "docker.io/library/alpine@$index" --arg digest "$(arm64_digest "alpine@$index")" \
        '.image == $image and .digest == $digest' >/dev/null || die "bad header: $(header "$d/a")"
    case $index in *0) wrong=${index%?}1 ;; *) wrong=${index%?}0 ;; esac
    expect 1 "$tmp/wrong" "$tmp/wrong-cache" "alpine@$wrong"
}

case_malformed() {
    n=0
    for ref in '' 'Alpine' 'alpine:' 'alpine@sha256:abc' 'a//b' 'a b' 'http://example.com/x' 'ghcr.io/'; do
        n=$((n + 1))
        expect 2 "$tmp/bad$n" "$tmp/bad$n-cache" "$ref"
    done
}

pull=${IMAGE_PULL:-}
if [ -z "$pull" ]; then
    pull=$tmp/image_pull
    (cd "$here" && t 120 "${BLOOD:-$HOME/.blood/bin/blood}" build --release -o "$pull") >"$tmp/build.log" 2>&1 ||
        { cat "$tmp/build.log"; echo "FAIL build"; exit 1; }
fi

cases="postgres corrupt_cache not_found digest malformed"
for name in $cases; do
    (case_$name) >"$tmp/$name.log" 2>&1 &
    pids="$pids $!"
    eval "pid_$name=$!"
done
failed=0
for name in $cases; do
    eval "pid=\$pid_$name"
    if wait "$pid"; then
        echo "ok   $name"
    else
        echo "FAIL $name"
        sed 's/^/     /' "$tmp/$name.log"
        failed=$((failed + 1))
    fi
done
pids=
if [ "$failed" = 0 ]; then echo "all cases passed"; else echo "$failed case(s) failed"; exit 1; fi
