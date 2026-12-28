#!/bin/zsh
# Runs inside a job's VM, in a fresh copy of fixture/. The first argument is a file on the Mac that
# the job must not be able to read, the second the Mac's name for the job.
zmodload zsh/datetime
failed=0
host_file=$1
name=$2

step() { # step NAME COMMAND...
  local label=$1 from=$EPOCHREALTIME
  shift
  "$@"
  local code=$?
  printf 'STEP %s: exit %d, %.1f s\n' $label $code $(( EPOCHREALTIME - from ))
  (( code )) && failed=1
}

# Nothing from an earlier job: each job leaves these behind.
for mark in ~/pulo-mark /Users/Shared/pulo-mark ~/work/pulo-mark; do
  if [[ -e $mark ]]; then
    echo "MARK $mark was left by job $(<$mark)"
    failed=1
  else
    echo "MARK $mark: none from an earlier job"
  fi
  echo $name > $mark
done

# The Mac's files are not here, and no folder of the Mac is shared in.
if cat -- $host_file 2>&1; then
  echo "HOST read $host_file"
  failed=1
else
  echo "HOST cannot read the Mac's file"
fi
echo "HOST shared folders mounted: $(mount | grep -cE 'virtiofs|AppleVirtIOFS')"
# Only what the job was sent is here: no variables, keys or sign-ins of the Mac.
echo "HOST variables from outside: $(env | grep -cE '^(GH_|GITHUB_|AWS_|SSH_AUTH_SOCK)')"
echo "HOST in ~/.ssh: $(ls -A ~/.ssh | tr '\n' ' ')"
[[ -e ~/.config/gh ]] && echo "HOST gh is set up" || echo "HOST no gh settings"
# What the network still reaches: whatever the Mac serves to it.
gateway=$(route -n get default | awk '/gateway/ { print $2 }')
for port in 22 445 5900; do
  nc -z -G 2 $gateway $port > /dev/null 2>&1 && echo "HOST port $port of the Mac answers" || echo "HOST port $port of the Mac is closed"
done

sw_vers -productVersion
xcodebuild -version
step swift-test swift test
step xcodebuild-test xcodebuild test -scheme Tiny -destination platform=macOS -derivedDataPath build

sysctl -n hw.ncpu hw.memsize vm.swapusage
memory_pressure | tail -1
df -h / | tail -1
exit $failed
