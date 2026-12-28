# Apple-platform CI: what works

Can Pulo run Xcode builds and macOS and iOS simulator tests in throwaway macOS VMs? **Probably yes.
Everything that can be checked without installing macOS passed.** No macOS VM was installed or
started, so nothing inside one is proven.

Run it all: `spike/ci-apple/test.sh` (about 3.5 minutes; needs the network, Xcode with an iOS
runtime, and about 16 GB of free disk for a while).

Measured on the Apple M4 Pro Mac (24 GB), macOS 27.3, Xcode 27.3, Blood 0.0.25. **Other work was
running the whole time (load average 90–175), so timings are pessimistic and vary a lot.**

| # | Question | Result |
| --- | --- | --- |
| 1 | Newest restore image, from Blood | **Works** |
| 2 | Build and validate a macOS VM, ad-hoc signed | **Works** |
| 3 | APFS clone for a job's disk | **Works** |
| 4 | iOS simulator job on the Mac, no VM | **Works**, but isolates almost nothing |
| 5a | Setup without clicking | **Works** as far as the API accepts it; not run |
| 5b | Installing macOS, booting, SSH, Xcode, simulator inside a VM | **Unknown** (not tried) |

## 1. Restore image

`probe/main.blood` calls `VZMacOSRestoreImage.fetchLatestSupported`. Answered in 0.5–2 s.

| | |
| --- | --- |
| macOS | 27.3.1, build 26C91, supported on this Mac |
| URL | `https://updates.cdn-apple.com/2026FallFCS/b4fd2908-58c9-4027-b19b-0a631089ba22/UniversalMac_27.3.1_26C91_Restore.ipsw` |
| Size (HTTP HEAD) | 25,731,481,818 bytes (25.7 GB) |
| Minimum | 2 CPUs, 4096 MB memory |

## 2. Entitlements

- `com.apple.security.virtualization` is enough, ad-hoc signed. With it, a configuration with a Mac
  platform, hardware model, new auxiliary storage (33.6 MB file, little of it on disk), 100 GB
  sparse disk, display, NAT network, keyboard and trackpad **validates**.
- Without it, Apple's image catalogue fails to load, and validation is refused ("The process
  doesn't have the com.apple.security.virtualization entitlement").
- `com.apple.vm.networking` (bridged networking) added to an ad-hoc signature got the program killed
  at launch (exit 137). Use NAT. This was tried once by hand; `test.sh` doesn't repeat it.
- Not tried: actually starting a macOS VM.

## 3. Cloning (`clone.py`, `clonefile`)

A 100 GB sparse file, cloned five times, then 1,000 random 4 KB writes into the clone (with fsync).
The original never changed.

| Real data in the base | On disk | Clone, median (worst) | 1,000 writes | Delete clone |
| --- | --- | --- | --- | --- |
| none | 0 | 0.2 ms (0.3) | 90–620 ms | 10–17 ms |
| 8 GB in 1 MB pieces | 13.3 GiB | 0.2 ms (99) | 490–770 ms | 115–140 ms |
| 2 GB in 16 KB pieces | 2.4 GiB | 0.2 ms (1.8) | 715–820 ms | about 570 ms |

The worst clone is the first, just after the base was written. I don't know why 8 GB takes 13 GiB.
Not measured: a real installed macOS disk, which is bigger and more fragmented.

## 4. iOS simulator on the Mac (`sim/job.sh`)

A new device, a one-file SwiftPM library with tests in a temporary folder, then the device and
folder are deleted. The three existing devices were left alone. Six runs, four of them complete
jobs with the current script:

| Step | Seconds |
| --- | --- |
| create device | 0.2–2.0 |
| boot | 22–49 |
| build for testing | 16–66 |
| test (install, launch, two tests) | 9–28 |
| shut down, delete | about 4 |
| **whole job** | **52–134** |
| for comparison, `xcodebuild test` for macOS | 8–11 warm, 56 first time |

A booted device used 2.4–2.7 GB (`footprint`, 240–270 processes), its folder 0.6–1.7 GB, and the
build output 31 MB.

### What is not isolated

The test in `sim/Fixture` **read a file outside its folder and wrote a new one on the Mac**, and it
passed. A simulator is a set of ordinary processes run as you, not a VM:

- Tests and build scripts can read and change your files (keys, tokens, other projects), use the
  network and `localhost` (Pulo's databases included), and start programs that outlive the job.
  [Keychain access was not tried.]
- Xcode, the simulator runtimes, CoreSimulator's service, SwiftPM's caches and the Mac's kernel and
  GPU are shared with every other job and with you. One job can upset another's.
- Only the device's own data is new each time, plus the build folder if the job sets it.
- macOS tests have no separate device at all.

So this is a quick way to run **your own** tests, not the throwaway runner the brief asks for.

## 5. From primary sources

### Two VMs, and the licence

[macOS 27 licence](https://www.apple.com/legal/sla/docs/macOS27.pdf), 2B(iii): up to "two (2)
additional copies or instances" of macOS in virtual environments on each Apple computer you own or
control that already runs macOS, for "(a) software development; (b) testing during software
development; (c) using macOS Server; or (d) personal, non-commercial use".

- Not "in connection with service bureau, time-sharing, terminal sharing, relay service or other
  similar types of services". Running your own projects' CI reads as development and testing; running
  other people's jobs would not. [My reading, not legal advice.]
- The same section ends: "Except as expressly permitted in this Section 2B, you may not use the Apple
  Software to run any Apple operating system software, including iOS, iPadOS, watchOS or tvOS, in
  virtual operating system environments on Mac Computer(s)." **Unconfirmed** whether a simulator
  runtime inside a macOS VM counts. I read it as being about virtualizing iOS itself, but the owner
  should decide.
- Renting Macs out for CI is section 3: 24-hour minimum, one customer per machine, tell Apple first.
  It doesn't apply to your own Mac.
- The framework enforces a limit too: `VZErrorVirtualMachineLimitExceeded` (SDK header `VZError.h`).
  We didn't hit it. That Linux VMs don't count towards it is **unconfirmed**; Pulo needs to test
  Linux boxes and two macOS VMs together.

### Setup without a person

macOS 27 added
[`VZMacGuestProvisioningOptions`](https://developer.apple.com/documentation/virtualization/vzmacguestprovisioningoptions)
([WWDC26 session 224](https://developer.apple.com/videos/play/wwdc2026/224/)): full name, user name,
password, automatic login and SSH, passed with the start options. Guest must be macOS 27 or later,
and it only applies to the first start after a restore. The probe built these from Blood and the
framework **accepted** them (and refused an empty password). That a guest then skips the whole setup
assistant is Apple's claim; **not run**.

Installing is `VZMacOSInstaller` with the downloaded IPSW
([Apple's sample](https://developer.apple.com/documentation/virtualization/running_macos_in_a_virtual_machine_on_apple_silicon)).

### Getting Xcode in, legally

[Xcode and Apple SDKs Agreement](https://www.apple.com/legal/sla/docs/xcode.pdf):

- Downloading or clicking "Agree" accepts it. You may install "a reasonable number of copies" on
  Apple-branded computers you own or control, for your own development (2.2).
- You may not redistribute, host or share Xcode (2.7). **So Pulo must never ship or publish a base
  with Xcode in it.** Each person builds their own.
- Ways in: (a) the person downloads the `.xip` from Apple while signed in with their Apple Account;
  (b) copy the Mac's own `/Applications/Xcode.app` into the VM. (b) looks allowed if the VM counts as
  one of those copies, but that is **unconfirmed** and untried.
- Then, scripted: `sudo xcodebuild -license accept`, `xcodebuild -runFirstLaunch`, and
  [`xcodebuild -downloadPlatform iOS`](https://developer.apple.com/documentation/xcode/downloading-and-installing-additional-xcode-components).

### Does the iOS simulator run in a macOS VM?

**Unconfirmed by Apple and by us.** I found no Apple page that says either way. Others report that
it does: a [Tart user's write-up](https://gist.github.com/brennanMKE/cf0ea3ec5f1b8655b76ce54f485bb30d)
("a process tree on macOS, not a nested VM"), and Cirrus Labs'
[Xcode VM template](https://github.com/cirruslabs/macos-image-templates/blob/main/templates/xcode.pkr.hcl)
installs iOS runtimes (4 CPUs, 8 GB, 140 GB disk). Nested virtualization isn't available to
[GitHub's arm64 macOS runners](https://docs.github.com/en/actions/reference/runners/github-hosted-runners),
so no Linux containers inside a macOS job. Graphics go through a paravirtual GPU, so speed and Metal
behaviour are unknown.

### GitHub just-in-time runners

- [`POST /repos/{owner}/{repo}/actions/runners/generate-jitconfig`](https://docs.github.com/en/rest/actions/self-hosted-runners#create-configuration-for-a-just-in-time-runner-for-a-repository)
  (also per organization), with a name, runner group, labels and work folder. Needs admin access to
  the repository (classic token: `repo` scope).
- It returns `encoded_jit_config`; the VM runs `./run.sh --jitconfig <value>`. The runner takes
  [at most one job and is then removed](https://docs.github.com/en/actions/reference/security/secure-use#using-just-in-time-runners).
  GitHub adds that reusing hardware can still leak things: use a clean environment each time.
- A queued job with no matching runner waits
  [up to 24 hours](https://docs.github.com/en/actions/reference/runners/self-hosted-runners).
- **Public repositories:** self-hosted runners should
  ["almost never be used"](https://docs.github.com/en/actions/reference/security/secure-use), because
  anyone can open a pull request against them. Private repositories aren't automatically safe either:
  whoever can open a pull request can run code in the runner.
- Not tried: registering a runner.

## Disk for a first macOS runner

| | Size | |
| --- | --- | --- |
| Restore image (can be deleted after installing) | 25.7 GB | measured |
| Installed macOS | about 30 GB | **estimate** |
| Xcode 27.3 app | 4.2 GB | measured on the Mac |
| iOS 27.2 simulator runtime | 7.8 GB | measured on the Mac |
| Xcode `.xip` download, if used | unknown | needs sign-in |
| Each running job's changes | 5–15 GB | **estimate** |

Plan for **about 90 GB free while building the base**, and about 60 GB after deleting the image.
The Mac had 80 GB free (GiB, from `df -g`) when measured, so free some space first. A 100 GB or
larger disk file is fine, since only written blocks take room. Memory: give each VM 8 GB, so two use
16 of the 24 GB.

## What a person must do by hand

1. Say yes to downloading the 25.7 GB restore image.
2. Get Xcode: sign in to Apple and download it, or decide that copying the installed app is fine.
3. Agree to the Xcode licence (the command can be scripted; the agreement is theirs).
4. Decide the simulator-in-a-VM licence question above.
5. Give Pulo a GitHub token or app with admin access to chosen **private** repositories.

Account creation and the setup assistant shouldn't need anyone on a macOS 27 guest.

## Recommendation

Go ahead with macOS VMs; it is the only option here that meets "nothing from one job is there for the
next". Next spike, with the owner's yes: install once, provision, SSH in, add Xcode, run
`sim/Fixture` inside, then clone the disk and auxiliary storage for a second job. It should answer:

- Does the simulator boot, and how long does a job take from clone to result?
- Does a clone start with a new machine identifier? (Apple says two running VMs must not share one.)
- How does the Mac find the guest's address, or does a vsock agent work better than SSH?
- Do two macOS VMs run beside Pulo's Linux VMs?

Don't offer the on-Mac simulator job as a CI runner. If it is wanted as a fast local test command,
label it "not isolated" and use it only for your own code.

## Files

| | |
| --- | --- |
| `probe/` | The Blood program: restore image, VM configuration, provisioning options |
| `clone.py` | Clone timings |
| `sim/` | The simulator job and its tiny test project |
| `test.sh` | Runs all of it and removes what it made |
| `workspace.blood` | A workspace of its own, so the root one is unchanged |
