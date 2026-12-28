# Can one of our Linux VMs be a CI job's machine?

**Yes**, with a second, bigger kernel. amd64 runs but starting amd64 programs is slow, and a VM with a plain NAT card can reach too much to run code you don't trust.

| # | Question | Answer |
| --- | --- | --- |
| 1 | amd64 through Rosetta | **Works.** Compute is near native; starting programs costs 20–30 times as much |
| 2 | Internet | **Works.** The job can also reach the Mac and the home router; no fix is built |
| 3 | K3s and Docker in our kernel | **Works** with the options in `kernel.config`; a pod and containers ran |

## Run it

```sh
guest/kernel/build.sh && tools/empty-disk.sh   # once
spike/ci-linux/kernel.sh                       # once; needs Docker, as the other kernel does
spike/ci-linux/run                             # or: run boot check rosetta net k3s docker
```

Downloads (about 560 MB with the kernel build) stay in `~/.cache/pulo/ci-linux/`. `run` needs no daemon or `PULO_HOME`. Its `net` job listens on Mac ports 47311–47313 while it runs and connects to the home router on ports 53, 80 and 443.

Measured on an M4 Pro (12 CPUs), macOS 27.3, Linux 6.18.71. **Other work was running on the Mac**, with load averages from 8 to over 50, so treat single timings as rough.

## Kernel and boot

| | Size | Boot, 20 alternating boots |
| --- | --- | --- |
| Pulo's kernel | 7,970,824 bytes | median 184 ms (176–193) |
| CI kernel | 10,809,352 bytes | median 191 ms (179–200) |

Boot is the M0 test's `boot_host` and `boot_guest`. An earlier run while the Mac was very busy gave medians of 774 and 906 ms.

## 1. amd64: works

A share of Apple's Rosetta (virtiofs) and one line written to `binfmt_misc` are enough. With the `F` flag it also works in chroots, Docker containers and containerd. Alpine images with Go 1.25 and Node 24 ran; an Ubuntu 24.04 image (glibc 2.39) ran `uname`, `ldd` and `apt-get --version` and nothing heavier.

Median seconds, one run with 4 CPUs and 8 GB, load about 10–20:

| Work | arm64 | amd64 | amd64 with Apple's translation cache |
| --- | --- | --- | --- |
| SHA-256 of 1 GB (busybox) | 3.7 | 5.7 | 4.5 |
| gzip | 3.2 | 3.9 | 2.4 |
| Start `/bin/true` 3000 times | 1.0 | 13.4 | 6.8 |
| Node: a loop making objects and JSON | 3.6 | 5.0 | 5.4 |
| Start Node 10 times | 0.18 | 3.9 | 2.9 |
| `go build -a std` (one run each) | 6.0 | 65.8 | 72.1 |

Over four runs: `go build` took 5.7–7.0 s on arm64 and 62.8–80.6 s on amd64, about 10–11 times as long. With less load, 3000 starts took 0.4 s against 10.5–11.7 s (about 3.5 ms each), and 10 Node starts 0.13 s against 2.7 s.

- **The cache (`rosettad`) gave no gain we could rely on.** It filled (2–14 MB), but results moved both ways with load. Translating Node's binary fails in Apple's daemon (`assertion failed ... Not all x86 entry points were contained in a code segment`); Node still runs. Its socket is made in `CACHE/uds/` and has to be bind-mounted to `/run/rosettad`, also inside each container that should use it.
- **Kubernetes won't pull an amd64-only image** on an arm64 node (`ErrImagePull`, "no match for platform"). `k3s ctr run --platform linux/amd64` ran the same image, and so did `docker run --platform linux/amd64`.
- **Unknown:** memory ordering in multi-threaded amd64 programs, programs that need AVX, and Rosetta inside Pulo's locked-down box containers (their seccomp list and user namespaces weren't tried).

## 2. Internet: works, and reaches too far

With a NAT card the VM got an address by `udhcpc` or by the kernel alone (`ip=dhcp`), resolved names, downloaded 524 KB over TLS with the certificate checked, and refused an expired certificate. The VM has no clock, so the Mac passes the time on the command line; without it TLS would fail.

What a job, which is root in its VM, could reach (tested with servers of our own; the Mac's firewall was off):

| From the job's VM | Reached? |
| --- | --- |
| A Mac server listening on all addresses, via the gateway or the Mac's home network address | **Yes** |
| The same over IPv6 link-local | **Yes** |
| A Mac server listening on `127.0.0.1` only | No |
| The home router, ports 53 and 80 (443 refused or closed) | **Yes** |
| Another job's VM, listening and reachable from the Mac | No |

So a job can use anything on the Mac that listens on all addresses (this user had 4 such TCP ports when tested), and can talk to devices on the home network. **Not tested:** other home devices, the Mac's VPN or other virtual networks, and UDP other than DHCP and DNS. VMs not reaching each other is what we saw, not something Apple promises in the API we use.

What would block it:

| Way | State |
| --- | --- |
| No network card; an HTTP proxy on the Mac over vsock that refuses private addresses | Smallest. Having no card already keeps boxes off every network (`spike/postgres` escape test). The proxy isn't built. Only programs that honour a proxy would work |
| `VZFileHandleNetworkDeviceAttachment`: our own user-space network stack decides every connection | Full control without root. Not built, the most work |
| A `pf` rule on the Mac's bridge | Needs administrator rights. Not tried |
| A firewall inside the VM | No protection: the job is root and can remove it |

## 3. K3s and Docker: work in the CI kernel

`run check` prints what `k3s check-config` and Docker's `check-config.sh` find missing in both kernels.

- **Pulo's kernel: K3s reports 18 failures.** Missing: cgroup CPU accounting, devices, freezer and cpusets; keys; all netfilter, NAT and iptables options (`BRIDGE_NETFILTER`, `IP_NF_*`, `NF_NAT`, the `XT_MATCH_*` ones); and, listed as optional, IPVS, IP sets, VXLAN, block and net cgroups, IPsec. Docker's script adds `IP6_NF_*`, `CGROUP_BPF`, ipvlan, macvlan and dummy.
- **CI kernel: K3s says `STATUS: pass`.** What both scripts still list are old names (`MEMCG_SWAP`, `IP_NF_TARGET_REDIRECT`, ext3) or things nothing here uses (SELinux, AppArmor, btrfs, zfs, FTP/TFTP helpers).

The K3s job (4 CPUs, 4 GB, K3s 1.37.4, data on an ext4 disk):

| | Result |
| --- | --- |
| Node ready | 4.7–6.8 s |
| First pod ready, image pulled from the internet | 20–37 s after starting K3s |
| Pod resolves a service name | a few seconds after CoreDNS says it's available |
| Pod downloads over TLS | works |
| Memory in use in the VM | 165–237 MB before, about 700 MB with K3s and a pod |
| Memory macOS charged the VM | about 1.6–1.7 GB |

Docker 29.10.2: ready in 1–1.5 s, ran arm64 and amd64 containers, a container downloaded over TLS, 380 MB in use in the VM, about 675 MB charged on the Mac.

The "in use" figures include programs held in RAM, because the VM's files are a RAM disk (the Docker binaries alone are about 200 MB). A job disk would need less; not measured.

## Smallest path to the product

1. **Ship two kernels.** Keep the small one for boxes; build the CI one from the same source with `kernel.config` added (+2.8 MB). Its extra code (BPF, netfilter) is extra attack surface boxes don't need.
2. **Job VM:** a finished base disk, cloned per job with `cp -c` and deleted after. Its first program sets the clock, mounts the Rosetta share, writes the `binfmt_misc` line and starts the runner. `ip=dhcp` needs no network program.
3. **`vz`:** `Config` now has `nat`, `rosetta` and `command_line`, all off by default. Still missing: noticing that the guest powered itself off (this spike watches the console for `##done`).
4. **Network: decide before running anyone else's code.** For your own repositories NAT may be acceptable if the app says what it opens. Otherwise build the proxy, then the user-space stack if tools ignore proxies.
5. **amd64:** offer it, and say it is slow for builds that start many programs. Use arm64 images wherever one exists.

Not tried here: a GitHub runner in the VM, a persistent base disk, shared Kubernetes reached from the Mac with `kubectl`.
