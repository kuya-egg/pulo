# Shared by the jobs.
network() {
  ip link set eth0 up
  udhcpc -i eth0 -n -q -t 5 >/tmp/dhcp.log 2>&1 || { cat /tmp/dhcp.log; return 1; }
  gateway=$(ip route | awk '/^default/ { print $3 }')
}
rosetta() {
  mkdir -p /mnt/rosetta && mount -t virtiofs rosetta /mnt/rosetta || return 1
  mount -t binfmt_misc binfmt_misc /proc/sys/fs/binfmt_misc
  # Any x86-64 program. F keeps Rosetta open, so it works inside containers; C keeps credentials.
  printf '%s' ':rosetta:M::\x7fELF\x02\x01\x01\x00\x00\x00\x00\x00\x00\x00\x00\x00\x02\x00\x3e\x00:\xff\xff\xff\xff\xff\xfe\xfe\x00\xff\xff\xff\xff\xff\xff\xff\xff\xfe\xff\xff\xff:/mnt/rosetta/rosetta:CF' \
    > /proc/sys/fs/binfmt_misc/register
}
uptime_now() { cut -d' ' -f1 /proc/uptime; }
since() { awk -v a="$1" -v b="$(uptime_now)" 'BEGIN { printf "%.2f", b - a }'; }
used_mb() { awk '/^MemTotal/ { t = $2 } /^MemAvailable/ { a = $2 } END { printf "%d", (t - a) / 1024 }' /proc/meminfo; }
