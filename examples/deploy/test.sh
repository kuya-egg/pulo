#!/bin/sh
# Starts the template under a throwaway name, checks it, and removes it again.
# Needs Docker with Compose. Set WEB_IMAGE to test your own app.
set -eu
cd "$(dirname "$0")"

export PROJECT_NAME="pulo-test-$$"
export WEB_IMAGE="${WEB_IMAGE:-nginxinc/nginx-unprivileged:stable-alpine}"
export WEB_PORT="${WEB_PORT:-41980}"
DB_PASSWORD="$(openssl rand -hex 32)"
export DB_PASSWORD

dc() { docker compose --env-file /dev/null "$@"; }
cleanup() { dc down --volumes --timeout 5 >/dev/null 2>&1 || true; }
trap cleanup EXIT
trap 'exit 1' INT TERM
failed=0
check() { # check NAME COMMAND...
  name=$1; shift
  if "$@" >/dev/null 2>&1; then echo "ok    $name"; else echo "FAIL  $name"; failed=1; fi
}
sql() { dc exec -T db psql -h 127.0.0.1 -U app -d app -v ON_ERROR_STOP=1 -Atc "$1"; }
inspect() { docker inspect --format "$2" "$(dc ps -q "$1")"; }

missing_password_refused() { ! (unset DB_PASSWORD; dc config -q); }
no_public_ports() {
  [ -z "$(docker port "$(dc ps -q db)")" ] && [ -z "$(docker port "$(dc ps -q cache)")" ] &&
    [ "$(docker port "$(dc ps -q web)")" = "8080/tcp -> 127.0.0.1:$WEB_PORT" ]
}
hardened() {
  for s in web db cache; do
    [ "$(inspect "$s" '{{.HostConfig.CapDrop}}')" = "[ALL]" ] || return 1
    inspect "$s" '{{.HostConfig.SecurityOpt}}' | grep -q no-new-privileges || return 1
    [ "$(inspect "$s" '{{.HostConfig.Memory}}')" -gt 0 ] || return 1
  done
}
private_has_no_internet() { ! dc exec -T db nc -z -w 3 1.1.1.1 443; }
web_reaches_db() { dc exec -T web nc -z -w 3 db 5432; }
web_is_read_only() { ! dc exec -T web touch /etc/pulo-test; }
web_answers() { curl -fsS --max-time 5 "http://127.0.0.1:$WEB_PORT/"; }
data_survives() {
  sql "create table t as select 42 as n" &&
    dc up -d --wait --wait-timeout 90 --force-recreate db &&
    [ "$(sql 'select n from t')" = 42 ]
}

check "refuses to start without a password" missing_password_refused
check "file is valid" dc config -q
if ! dc up -d --wait --wait-timeout 120; then
  dc ps -a; dc logs --tail 20; echo "FAIL  start"; exit 1
fi
echo "ok    everything starts and is healthy"
check "only the web app is published, on loopback" no_public_ports
check "all containers are hardened and limited" hardened
check "database network has no internet" private_has_no_internet
check "web can reach the database" web_reaches_db
check "web filesystem is read-only" web_is_read_only
check "web answers" web_answers
check "data survives replacing the database container" data_survives
exit "$failed"
