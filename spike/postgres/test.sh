#!/bin/sh
# M0 checks 2-4: pull images, run them in locked-down containers, and reach Postgres from the Mac.
# Build first: guest/kernel/build.sh and tools/empty-disk.sh. Needs psql, pgbench and python3.
# KEEP=1 keeps the logs.
set -u
cd "$(dirname "$0")/../.."
cache="${PULO_CACHE:-$HOME/.cache/pulo}"
for f in kernel/Image empty.ext4; do [ -f "$cache/$f" ] || { echo "missing $cache/$f; see the top of this script" >&2; exit 1; }; done
w=$(mktemp -d /tmp/pulo-postgres.XXXXXX)
cleanup() { pkill -f "$w/run_host" 2>/dev/null; if [ "${KEEP:-}" ]; then echo "logs: $w"; else rm -rf "$w"; fi; }
trap cleanup EXIT
trap 'exit 130' INT TERM HUP

toolchain=$(tools/guest-toolchain.sh) || exit 1
( eval "$toolchain"
  blood build run_guest.main --release --target aarch64-unknown-linux-musl -o "$w/init" &&
  blood build probe.main --release --target aarch64-unknown-linux-musl -o "$w/probe" ) || exit 1
blood build run_host.main --release -o "$w/run_host" && blood build image_pull.main --release -o "$w/image_pull" || exit 1
codesign --sign - --force --entitlements spike/boot/host/entitlements.plist "$w/run_host" 2>/dev/null || exit 1
( cd "$w" && echo init | cpio -o -H newc --quiet > init.cpio )
"$w/image_pull" postgres:18-alpine "$w/pg.bundle" & a=$!
"$w/image_pull" alpine:3.23 "$w/alpine.bundle" & b=$!
wait $a && wait $b || exit 1

export PGPASSWORD=trial PGUSER=postgres PGHOST=127.0.0.1 PGCONNECT_TIMEOUT=2
die() { echo "$*"; exit 1; }
disk() { cp -c "$cache/empty.ext4" "$w/$1.disk"; } # an instant copy
# vm NAME BUNDLE PORT: runs until its input ends. Never longer than 40 seconds.
vm() { perl -e 'alarm 40; exec @ARGV' "$w/run_host" "$cache/kernel/Image" "$w/init.cpio" "$w/$2.bundle" "$w/$1.disk" "$3" 5432 POSTGRES_PASSWORD=trial PULO_TEST=ours > "$w/$1.out" 2> "$w/$1.err"; }
ready() { # ready NAME: waits for Postgres on $PGPORT
  for _ in $(seq 1 200); do
    psql -Atc 'select 1' >/dev/null 2>&1 && return 0
    grep -qE '^(failed|exited)' "$w/$1.out" 2>/dev/null && return 1
    sleep 0.05
  done
  return 1
}
# with_pg NAME COMMAND: runs a function while Postgres is up, then stops it cleanly.
with_pg() { ( ready "$1" && "$2" > "$w/$1.log" 2>&1; echo $? > "$w/$1.rc" ) | vm "$1" pg "$PGPORT" && [ "$(cat "$w/$1.rc")" = 0 ] && grep -q '^stopped' "$w/$1.out"; }

fill() {
  psql -qAt -c 'create table t as select g id, md5(g::text) m from generate_series(1,200000) g' || return 1
  psql -qAtc 'copy t to stdout' > "$w/down" && [ "$(wc -l < "$w/down" | tr -d ' ')" = 200000 ] || return 1
  psql -qAt -c 'create table u (like t)' -c '\copy u from pstdin' < "$w/down" || return 1
  [ "$(psql -Atc 'select count(*) from t join u using (id, m)')" = 200000 ] || return 1
  drift=$(( $(psql -Atc 'select extract(epoch from now())::bigint') - $(date +%s) ))
  [ "$drift" -ge -2 ] && [ "$drift" -le 2 ] || return 1
  pgbench -qi -s 1 postgres && pgbench -n -c 10 -j 2 -T 3 postgres
}
still_there() { [ "$(psql -Atc 'select count(*) from t')" = 200000 ]; }
crowd() { # far more connections than allowed at once: later ones wait, and Postgres stays up
  python3 - "$PGPORT" <<'PY' || return 1
import socket, sys
held = [socket.create_connection(("127.0.0.1", int(sys.argv[1])), 5) for _ in range(200)]
PY
  psql -Atc 'select 1'
}
only_local() { lsof -nP -a -iTCP:"$PGPORT" -sTCP:LISTEN | awk 'NR > 1 { print $9 }' | sort -u | grep -qx "127.0.0.1:$PGPORT"; }

case_postgres() {
  export PGPORT=41951; disk postgres
  with_pg postgres fill || die "first run: $(tail -3 "$w/postgres.err" "$w/postgres.log")"
  grep -E '^(number of failed|tps)' "$w/postgres.log"
  cp "$w/postgres.out" "$w/first.out"
  with_pg postgres still_there || die "data did not survive a restart"
  grep -q 'not properly shut down' "$w/postgres.err" && die "the first stop was not clean"
  echo "first boot: $(grep started "$w/first.out"); later boot: $(grep started "$w/postgres.out")"
}
case_power_cut() { # the plug is pulled halfway through unpacking
  export PGPORT=41952; disk power_cut
  sleep 30 | vm power_cut pg $PGPORT & v=$!
  sleep 0.6; pkill -9 -f "$w/power_cut.disk"
  wait $v 2>/dev/null
  grep -q unpacked "$w/power_cut.out" && die "too late: unpacking had finished"
  with_pg power_cut only_local || die "did not recover: $(tail -3 "$w/power_cut.err")"
  grep -q '^unpacked 0 ms' "$w/power_cut.out" && die "used a half-unpacked image"
  return 0
}
# contained NAME MODE: runs the probe as root in a container and shows what it said.
contained() {
  disk "$1"
  python3 spike/postgres/test_image.py "$w/$1.bundle" --file "$w/probe" --cmd "[\"/probe\",\"$2\"]" || return 1
  sleep 8 | vm "$1" "$1" "$3"
}
case_escapes() {
  contained escapes escapes 41953
  grep 'HOLE' "$w/escapes.err" && return 1
  grep -q '^exited 0' "$w/escapes.out" || die "the probe did not finish: $(cat "$w/escapes.out" "$w/escapes.err")"
  echo "$(grep -c 'probe: ok' "$w/escapes.err") checks passed"
}
case_fork_bomb() {
  contained forks forks 41954
  grep -q '^exited 0' "$w/forks.out" || die "$(cat "$w/forks.out" "$w/forks.err")"
  grep 'started' "$w/forks.err"
}
case_memory() {
  contained memory memory 41955
  grep -q '^exited 137' "$w/memory.out" || die "not killed at its limit: $(cat "$w/memory.out" "$w/memory.err")"
}
case_hostile_image() {
  disk hostile
  check='set -e; test "$(cat /up)" = up; test "$(cat /absolute)" = absolute; test "$(cat /hard)" = absolute
    test "$(cat /through-link)" = link; test ! -e /gone; test "$(cat /kept)" = kept; test -d /tree; test ! -e /tree/old
    test "$(ls /opaque)" = new; test -f /was-dir; test "$(cat /was-file/inside)" = "now a folder"
    test -z "$(find / -xdev -name ".wh.*")"; test "$(stat -c %u /kept)" = 0
    test "$(ls /late)" = "$(printf "sub\nunlisted")"; test -z "$(ls /late/sub)"; test "$(cat /late/unlisted/new)" = new
    test "$(stat -c %u /late/unlisted)" = 0; test "$PULO_TEST" = ours'
  python3 spike/postgres/test_image.py "$w/hostile.bundle" --base "$w/alpine.bundle" --hostile \
    --cmd "$(jq -nc --arg s "$check" '["sh","-xc",$s]')" || return 1
  sleep 6 | vm hostile hostile 41956
  grep -q '^exited 0' "$w/hostile.out" || die "$(cat "$w/hostile.out"; tail -5 "$w/hostile.err")"
}
case_crowd() {
  export PGPORT=41958; disk crowd
  with_pg crowd crowd || die "$(tail -5 "$w/crowd.out" "$w/crowd.err" "$w/crowd.log")"
}
case_port_taken() {
  disk port_taken
  # A program on this address, on every address, and on IPv6 only.
  for where in "127.0.0.1 41957" "-4 41957" "-6 ::1 41957"; do
    nc -lk $where & n=$!
    sleep 0.3
    vm port_taken pg 41957 < /dev/null; rc=$?
    kill $n; wait $n 2>/dev/null
    [ $rc = 1 ] && grep -q 'port 41957 is already in use' "$w/port_taken.err" || die "not noticed: nc -l $where"
  done
}

cases="postgres power_cut escapes fork_bomb memory hostile_image crowd port_taken"
for c in $cases; do ( case_$c > "$w/case.$c" 2>&1; echo $? > "$w/rc.$c" ) & done
wait
failed=0
for c in $cases; do
  if [ "$(cat "$w/rc.$c")" = 0 ]; then echo "ok    $c"; else echo "FAIL  $c"; failed=1; fi
  sed 's/^/        /' "$w/case.$c"
done
exit "$failed"
