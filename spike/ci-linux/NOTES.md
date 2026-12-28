# Can one of our Linux VMs be a CI job's machine?

**Yes**, with a second, bigger kernel. amd64 runs but starting amd64 programs is slow, and a VM with a plain NAT card can reach too much to run code you don't trust.

| # | Question | Answer |
| --- | --- | --- |
| 1 | amd64 through Rosetta | **Works.** Compute is near native; starting programs costs 20–30 times as much |
| 2 | Internet | **Works** with no network card: the Mac connects for the job and refuses everything local |
| 4 | A job machine | **Built** (`packages/ci`): a throwaway VM that runs a command, or a folder's GitHub workflows with `act` |
| 3 | K3s and Docker in our kernel | **Works** with the options in `kernel.config`; a pod and containers ran |

## Run it

```sh
guest/kernel/build.sh && tools/empty-disk.sh   # once
spike/ci-linux/kernel.sh                       # once; needs Docker, as the other kernel does
spike/ci-linux/run                             # or: run boot check rosetta net k3s docker outbound speed vsock-limit
packages/ci/test.py                            # every test of the job machine and its workflows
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

### Built since: no card, the Mac connects for the job (`packages/outbound`, `apps/job`)

The VM has no network card. nftables in it sends outgoing TCP and DNS to a forwarder, which carries each connection over vsock; the Mac resolves names, checks the address it connects to and refuses everything local (`packages/outbound/policy.blood`). Nothing in the VM needs to honour a proxy. `run outbound`: apk, git over https, npm, go modules, `docker pull`, apt and apk inside containers all worked; 33 refused addresses, names leading to private ones, a changing name and a job speaking raw to the vsock port never reached the Mac.

- **macOS's process for a VM crashes with about 250 vsock connections open** (`com.apple.Virtualization.VirtualMachine` traps; its report is in `~/Library/Logs/DiagnosticReports`). `run vsock-limit`: keeping them open, or half-closed, crashed it with 224 held and about 16 spares; 400 that the guest had closed, though the Mac still held them, were fine, as were 1360 opened one after another. So it is how many are open at once, not the guest kernel. We aren't told the VM has gone: connections are just refused. The Mac side holds at most 200.
- **Speed**, medians of two alternating runs, load about 10: internet downloads the same (50 MB at 15 MB/s both; 8 × 25 MB 14.5 s against 13.8 s with NAT); an HTTPS request 71 ms against 54; 100 name lookups one after another 2.45 s against 0.14, since each went to the resolver. **The Mac now keeps answers** for as long as they say, a minute at most, 256 of them, with only the addresses a job may reach: 100 lookups of one name took 0.07 s. From a server on the Mac, with the refusal switched off for that run: 470 MB/s for one stream and 860 MB/s for four, against about 4 GB/s with NAT.
- **Port 25 (mail) is refused** unless the caller sets `mail`.
- **Gap: the router's public address** isn't refused, and may lead back into the home network through a port the router forwards. Smallest fix: when a job starts, ask the router for that address (NAT-PMP or PCP, one UDP packet to the gateway on port 5351) and add it to the refused ones. A router that answers neither would stay uncovered.
- **Not covered:** public addresses that only a VPN route leads to; what a job puts into DNS names. UDP other than DNS is refused (no QUIC or NTP) and ping gets no answer. A VPN's own resolver for its domains isn't used.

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

## 4. The job machine (`packages/ci`, `apps/job`)

`ci_tool --setup DIR` (`packages/ci/setup.blood`) makes the disk every job starts from, without Docker: Ubuntu 24.04 arm64 pulled with `packages/image`, unpacked onto a blank disk by `apps/job` in a VM of ours, then git, Docker 29.10.2 and act 0.2.99 installed there over `outbound`, pinned by hash (Ubuntu's own packages float). It takes 30–40 s, downloads about 170 MB and the disk takes 0.5 GB. It has the same packages and files as the disk Docker built before, less that engine's own certificate, which had got into it. A job gets a copy-on-write clone, a VM without a network card, Rosetta, the clock and Docker; the command's output comes back as it is written, with its exit code. The clone is deleted as soon as the VM has it open, so `kill -9`, a crash or Ctrl-C leave nothing; a clone left by a program killed before that is removed by the next job. **Nothing here talks to GitHub Actions**: no runner, token or registration.

`packages/ci/test.py`, all passing, load about 11:

| | Time |
| --- | --- |
| Clone | under 1 ms |
| VM start to the command running, Docker ready (5 empty jobs) | median 605 ms (407–703) |
| Whole empty job, VM gone | median 701 ms (427–741) |
| A job that pulls and runs an amd64 container | 6.1 s |

One after the other, jobs shared no file, Docker volume, Git setting or network device; two at once saw neither's files nor processes.

### A folder's workflows, with act

`ci_tool --workflows DIR` packs the folder on the Mac (what Git tracks or would add, not what it ignores, and a bundle of its branches and tags), gives it to the VM as a second disk, and runs act there. Nothing from the Mac's keychain, `gh`, SSH or environment goes in; secrets only as `--secret NAME=VALUE`, and those a workflow asks for and doesn't get are named first. act's JSON log becomes one event a line for each job and step (`events.blood`). Back come output, the exit code and, with `--artifacts`, a tar of what `upload-artifact` uploaded. `--warm DIR` keeps a disk with the runner images, the images and actions the workflows name, and nothing of the folder's code; only that command writes it.

act is a good fit on arm64: `actions/checkout` (no remote needed), `setup-go`, `setup-node`, `upload-artifact`, a postgres service with a health check, secrets and failing steps behaved. x86-64 jobs run through Rosetta. `spike/ci-linux/sample`, step times vary with the network and load:

| | Cold | Warm disk |
| --- | --- | --- |
| Whole run: 5 jobs, one with 2 legs | 213 and 228 s | 62 and 155 s |
| `setup-go` | 12–20 s | 9–31 s |
| `setup-node` (x86-64) | 10–12 s | 9–40 s |
| `go test`, arm64 / amd64 | 6 / 2–7 s | 6–27 / 8–14 s |
| Test against postgres | 6 s | 6–17 s |
| A shell step | under 0.3 s | |

Warming took 109–205 s and 5.5–5.9 GB of disk, nearly all two runner images (1.1 GB to download). Warm runs still download Go and Node.

### What GitHub does that doesn't work here

- **Runners:** only `ubuntu-latest`, `ubuntu-24.04`, `ubuntu-22.04` and their `-arm`. Jobs for macOS, Windows or other labels are left out, shown as `unsupported`, and the run fails.
- **A matrix that chooses `runs-on`:** act gives every leg the same runner, so an x86-64 leg would pass on arm64. Refused unless each value is given with `--matrix os:VALUE`; then each runs by itself. Only a one-line `runs-on` is noticed.
- **One machine for all jobs:** they share the VM, its Docker and its network, and legs of a matrix run at the same time. Two jobs publishing the same port would collide (not tried). Each job has its own tool cache, because a shared one was corrupted by two `setup-go` at once.
- **The runner image is catthehacker's small `act-24.04`,** not GitHub's: much of what GitHub preinstalls is missing. `RUNNER_ARCH` says `ARM64` in x86-64 jobs too.
- **No GitHub behind it:** `github.token` and `GITHUB_TOKEN` are empty, so steps calling the API fail; the repository is called `local/FOLDER`; there is no pull request, environment, OIDC or check run. The event can't be chosen.
- **Caches** (`actions/cache`, setup actions') last one run.
- **The code:** submodules arrive empty; a folder inside a repository arrives without history.
- **Not tried:** `container:` jobs, Docker and local actions, composite and reusable workflows, LFS, shallow clones.

### Limits of ours

- Artifacts up to 2 GB. They are a tar made by the job: unpack it as you would any stranger's.
- Killed while packing, a copy of the code stays in `$TMPDIR`; killed while warming, a part of a disk stays in the cache. Old warm disks are never deleted.
- A job that doesn't read its output fast enough holds up its own network too: one loop on the Mac serves both.
- Secrets reach the VM as environment variables, so anything the workflows run can read them.

## Smallest path to the product

1. **Ship two kernels.** Keep the small one for boxes; build the CI one from the same source with `kernel.config` added (+2.8 MB). Its extra code (BPF, netfilter) is extra attack surface boxes don't need.
2. **Daemon and app:** start jobs with `packages/ci`, show its events, count its VMs (4 GB each) against the allowed resources.
3. **Warm disks:** warm on a folder's first run, delete old ones.
4. **The router's public address** (above).
5. **amd64:** offer it, and say it is slow for builds that start many programs. Use arm64 images wherever one exists.

Not tried here: shared Kubernetes reached from the Mac with `kubectl`.
