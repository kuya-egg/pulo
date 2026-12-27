#!/bin/sh
# End-to-end checks of image_tool against Docker Hub. Needs jq and docker buildx
# (docker is the independent source for digests, diff_ids and image configs).
# IMAGE_PULL=/path/to/binary skips the build.
set -u
here=$(cd "$(dirname "$0")" && pwd)
pids=

# guard SECONDS COMMAND...: runs the command in its own process group and kills the whole
# group when time is up or the guard itself is stopped.
guard() {
    perl -e '
        my $limit = shift;
        my $pid = fork // die "fork: $!";
        if (!$pid) { setpgrp; exec @ARGV; die "exec: $!\n" }
        my $stop = sub { kill "KILL", -$pid; print STDERR "stopped: $_[0]\n"; exit 142 };
        $SIG{$_} = $stop for qw(ALRM INT TERM HUP);
        alarm $limit;
        waitpid $pid, 0;
        exit($? & 127 ? 1 : $? >> 8);
    ' "$@"
}
die() { echo "$*"; exit 1; }
sha() { openssl dgst -sha256 -r "$1" | cut -d' ' -f1; }
header() { head -c 65536 "$1" | tr -d '\000'; }
raw() { docker buildx imagetools inspect --raw "$1"; }
arm64_digest() {
    raw "$1" | jq -r '.manifests[] | select(.platform.os == "linux" and .platform.architecture == "arm64") | .digest'
}
files() { find "$1" -type f 2>/dev/null; }
# The sandbox takes the network away from the program, DNS included.
offline() { sandbox-exec -p '(version 1)(allow default)(deny network*)' "$@"; }
# expect NAME REF: the pull fails, says one line and leaves no files in an empty store.
expect() {
    store=$tmp/$1
    "$pull" "$2" "$store" >"$store.stdout" 2>"$store.stderr"
    got=$?
    [ "$got" = 1 ] || die "'$2': exit $got, wanted 1: $(cat "$store.stderr")"
    [ "$(wc -l <"$store.stderr" | tr -d ' ')" = 1 ] || die "'$2': stderr is not one line: $(cat "$store.stderr")"
    [ ! -s "$store.stdout" ] || die "'$2': printed a path"
    [ -z "$(files "$store")" ] || die "'$2': left files: $(files "$store")"
}
# config_matches NAME:TAG BUNDLE: the ports and volumes are the ones docker reports.
config_matches() {
    digest=$(header "$2" | jq -r .digest)
    [ "$digest" = "$(arm64_digest "$1")" ] || die "header digest is not docker's linux/arm64 manifest"
    docker buildx imagetools inspect --format '{{json .Image}}' "${1%:*}@$digest" >"$d/config.json" || die "docker inspect failed"
    jq -c '[(.config.ExposedPorts // {} | keys[] | select(endswith("/udp") | not) | split("/")[0] | tonumber)] | sort' "$d/config.json" >"$d/want-ports"
    jq -c '.config.Volumes // {} | keys' "$d/config.json" >"$d/want-volumes"
    header "$2" | jq -c .ports >"$d/got-ports"
    header "$2" | jq -c .volumes >"$d/got-volumes"
    cmp -s "$d/want-ports" "$d/got-ports" || die "ports $(cat "$d/got-ports"), docker has $(cat "$d/want-ports")"
    cmp -s "$d/want-volumes" "$d/got-volumes" || die "volumes $(cat "$d/got-volumes"), docker has $(cat "$d/want-volumes")"
    echo "$1: ports $(cat "$d/got-ports") volumes $(cat "$d/got-volumes")"
}

case_postgres() {
    image=postgres:18-alpine
    # Its 115 MB layer can take most of the time limit to download, so blobs are kept between
    # runs. The library checks each one before using it. The other cases always download.
    kept=${PULO_TEST_CACHE:-$HOME/.cache/pulo/test-blobs}
    mkdir -p "$kept" "$d/store" && ln -s "$kept" "$d/store/blobs" || die "cannot set up $kept"
    a=$("$pull" $image "$d/store") || die "pull failed"
    header "$a" >"$d/header.json"
    jq -e '
        (keys == ["cmd","digest","entrypoint","env","image","layers","ports","stop_signal","user","version","volumes","workdir"])
        and .version == 2 and .image == "docker.io/library/postgres:18-alpine"
        and .entrypoint == ["docker-entrypoint.sh"] and .cmd == ["postgres"]
        and .stop_signal == "SIGINT" and (.layers | length > 0) and .layers[0].offset == 65536
    ' "$d/header.json" >/dev/null || die "bad header: $(cat "$d/header.json")"
    config_matches $image "$a"

    digest=$(jq -r .digest "$d/header.json")
    [ "$a" = "$d/store/bundles/${digest#sha256:}.bundle" ] || die "unexpected bundle path $a"
    jq -r '.rootfs.diff_ids[]' "$d/config.json" >"$d/want"
    [ -s "$d/want" ] || die "docker gave no diff_ids"

    : >"$d/got"
    end=65536
    jq -r '.layers[] | "\(.offset) \(.size)"' "$d/header.json" >"$d/layers"
    while read -r offset size; do
        [ $((offset % 512)) = 0 ] && [ "$offset" = "$end" ] || die "layer at $offset, expected $end"
        end=$((offset + (size + 511) / 512 * 512))
        tail -c +$((offset + 1)) "$a" | head -c "$size" >"$d/layer.tar"
        /usr/bin/tar -tf "$d/layer.tar" >/dev/null || die "tar cannot list the layer at $offset"
        echo "sha256:$(sha "$d/layer.tar")" >>"$d/got"
    done <"$d/layers"
    cmp -s "$d/want" "$d/got" || die "layer hashes differ from diff_ids: $(diff "$d/want" "$d/got")"
    [ "$(wc -c <"$a" | tr -d ' ')" = "$end" ] || die "bundle has trailing or missing bytes"
}

case_corrupt_cache() {
    a=$("$pull" alpine:3.23 "$d/store") || die "pull failed"
    cp "$a" "$d/first"
    # A downloaded blob is renamed into place, so unchanged inodes mean no download.
    ls -i "$d/store/blobs" >"$d/before"
    rm "$a"
    [ "$("$pull" alpine:3.23 "$d/store")" = "$a" ] || die "second pull failed"
    ls -i "$d/store/blobs" >"$d/after"
    cmp -s "$d/before" "$d/after" || die "second pull downloaded blobs again"
    cmp -s "$a" "$d/first" || die "second pull gave a different file"
    blob=$d/store/blobs/$(ls -S "$d/store/blobs" | head -n 1)
    good=$(sha "$blob")
    # Same size, different bytes: only the hash can tell.
    printf 'corrupted' | dd of="$blob" bs=1 seek=100 conv=notrunc 2>/dev/null
    [ "$(sha "$blob")" != "$good" ] || die "could not corrupt the blob"
    rm "$a"
    "$pull" alpine:3.23 "$d/store" >/dev/null || die "pull with a corrupted blob failed"
    [ "$(sha "$blob")" = "$good" ] || die "corrupted blob was not replaced"
    cmp -s "$a" "$d/first" || die "bundle differs after repairing the store"
}

case_offline() {
    a=$("$pull" alpine:3.23 "$d/store") || die "pull failed"
    [ "$(offline "$pull" alpine:3.23 "$d/store")" = "$a" ] || die "known image did not work without a network"
    [ "$(offline "$pull" docker.io/library/alpine:3.23 "$d/store")" = "$a" ] || die "full name did not work without a network"
    # The same sandbox stops anything that does ask the registry, so the two above did not.
    offline "$pull" alpine:3.23 "$d/store" --fresh >/dev/null 2>"$d/err" && die "--fresh did not ask the registry"
    grep -q 'request to .* failed' "$d/err" || die "unexpected error: $(cat "$d/err")"
    offline "$pull" alpine:3.22 "$d/store" >/dev/null 2>&1 && die "an unknown image worked without a network"
    inode=$(ls -i "$a")
    [ "$("$pull" alpine:3.23 "$d/store" --fresh)" = "$a" ] || die "--fresh pull failed"
    [ "$(ls -i "$a")" = "$inode" ] || die "--fresh built an unchanged image again"
}

# together REF REF: two pulls into one empty store at the same time.
together() {
    "$pull" "$1" "$d/store" >"$d/one" 2>"$d/one.err" &
    one=$!
    "$pull" "$2" "$d/store" >"$d/two" 2>"$d/two.err" &
    two=$!
    wait $one || die "$1: $(cat "$d/one.err")"
    wait $two || die "$2: $(cat "$d/two.err")"
    [ -z "$(find "$d/store" -name '.*tmp*')" ] || die "temporary files left"
    # Both references must be on record, or one would need the network again.
    [ "$(offline "$pull" "$1" "$d/store")" = "$(cat "$d/one")" ] || die "$1 was not recorded"
    [ "$(offline "$pull" "$2" "$d/store")" = "$(cat "$d/two")" ] || die "$2 was not recorded"
}

case_same_image_twice() {
    together alpine:3.23 alpine:3.23
    cmp -s "$d/one" "$d/two" || die "different paths"
}

case_two_images() {
    together alpine:3.23 alpine:3.22
    [ "$(jq length "$d/store/refs.json")" = 2 ] || die "refs.json: $(cat "$d/store/refs.json")"
}

case_valkey() {
    a=$("$pull" valkey/valkey:8-alpine "$d/store") || die "pull failed"
    config_matches valkey/valkey:8-alpine "$a"
}

case_mailpit() {
    a=$("$pull" axllent/mailpit:latest "$d/store") || die "pull failed"
    config_matches axllent/mailpit:latest "$a"
}

case_not_found() {
    expect no-tag alpine:no-such-tag-pulo
    expect no-repo pulo-no-such-image-7f3a9c
}

case_digest() {
    index=$(docker buildx imagetools inspect --format '{{json .Manifest}}' alpine:3.23 | jq -r .digest)
    case $index in sha256:*) ;; *) die "docker gave no digest" ;; esac
    a=$("$pull" "alpine@$index" "$d/store") || die "pull by digest failed"
    header "$a" | jq -e --arg image "docker.io/library/alpine@$index" --arg digest "$(arm64_digest "alpine@$index")" \
        '.image == $image and .digest == $digest' >/dev/null || die "bad header: $(header "$a")"
    case $index in *0) wrong=${index%?}1 ;; *) wrong=${index%?}0 ;; esac
    expect wrong "alpine@$wrong"
}

case_malformed() {
    n=0
    for ref in '' 'Alpine' 'alpine:' 'alpine@sha256:abc' 'a//b' 'a b' 'http://example.com/x' 'ghcr.io/'; do
        n=$((n + 1))
        expect "bad$n" "$ref"
    done
}

case_private_registry() {
    n=0
    for ref in localhost/app localhost:5000/app 127.0.0.1/app 127.1:5000/app '[::1]:5000/app' \
        10.0.0.1/app 172.20.0.1/app 192.168.1.1/app 169.254.169.254/app; do
        n=$((n + 1))
        expect "private$n" "$ref"
        grep -q 'private network' "$tmp/private$n.stderr" || die "$ref: $(cat "$tmp/private$n.stderr")"
    done
}

# One case, run in its own guarded process by the loop below.
if [ "${1:-}" = --case ]; then
    pull=$IMAGE_PULL tmp=$2 d=$2/$3
    mkdir "$d"
    "case_$3"
    exit
fi

tmp=$(mktemp -d /tmp/image-pull-test.XXXXXX) || exit 1
cleanup() {
    # Stopping a case's guard takes its whole process group with it.
    for p in $pids; do pkill -P "$p" 2>/dev/null; kill "$p" 2>/dev/null; done
    wait
    rm -rf "$tmp"
}
trap cleanup EXIT
trap 'exit 130' INT TERM HUP

pull=${IMAGE_PULL:-}
if [ -z "$pull" ]; then
    pull=$tmp/image_tool
    (cd "$here/../.." && guard 40 "${BLOOD:-$HOME/.blood/bin/blood}" build image_tool.main --release -o "$pull") \
        >"$tmp/build.log" 2>&1 || { cat "$tmp/build.log"; echo "FAIL build"; exit 1; }
fi
export IMAGE_PULL="$pull"

# Each case prints as soon as it finishes; a line this short is written whole.
run() {
    if guard 40 sh "$here/test.sh" --case "$tmp" "$1" >"$tmp/$1.log" 2>&1; then
        printf 'ok   %s\n' "$1"
        sed 's/^/     /' "$tmp/$1.log"
    else
        printf 'FAIL %s\n%s\n' "$1" "$(sed 's/^/     /' "$tmp/$1.log")"
        : >"$tmp/$1.failed"
    fi
}

for name in postgres corrupt_cache offline same_image_twice two_images valkey mailpit not_found digest malformed private_registry; do
    run "$name" &
    pids="$pids $!"
done
wait
pids=
failed=$(find "$tmp" -maxdepth 1 -name '*.failed' | wc -l | tr -d ' ')
if [ "$failed" = 0 ]; then echo "all cases passed"; else echo "$failed case(s) failed"; exit 1; fi
