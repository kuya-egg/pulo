# Apple-platform CI: what works

Can Pulo run Xcode builds and macOS tests in throwaway macOS VMs? **Yes, on this Mac.** A base VM
with Xcode was built without anyone clicking, and each job ran in a clone of it that was deleted
afterwards. A job takes about 70 s for a tiny project. Everything runs locally: nothing connects to
GitHub Actions, and no token or runner registration is involved.

The iOS simulator is not wanted. A job run in this Mac's own simulator is not isolated, so that spike
was dropped.

```sh
spike/ci-apple/mac.sh fetch    # restore image (25.7 GB): resumable, size and SHA-256 checked
spike/ci-apple/mac.sh install  # makes ~/.cache/pulo/macos/base
spike/ci-apple/mac.sh start    # boots the base with no window, until it powers off; delete restore.ipsw now
spike/ci-apple/mac.sh xcode    # in another terminal: copies this Mac's Xcode in and sets it up
spike/ci-apple/mac.sh stop     # the base is ready
spike/ci-apple/mac.sh job NAME FOLDER SCRIPT [ARG...]   # one job in a clone
spike/ci-apple/act.sh          # the fixture's workflow, run by act inside a job's VM
spike/ci-apple/test.sh         # the checks that need no VM (about 1 to 4 minutes, 16 GB free disk)
```

A job copies FOLDER to `~/work` in a new clone, runs SCRIPT there, keeps what it printed and its exit
code in `~/.cache/pulo/macos/jobs/NAME/`, shuts down and deletes the clone.

## Results

| Point | Result |
| --- | --- |
| Newest restore image, VM settings, ad-hoc signing with the entitlement | **Works** |
| Download, install, first start with nobody clicking, headless boot, SSH | **Works** |
| Xcode 27.3 copied from the Mac into the base | **Works**, with a catch (below) |
| Xcode without the other platforms' SDKs | **Works** if they are removed after Xcode's first run |
| Simulator runtimes | none in the VM (`simctl list runtimes` is empty) |
| Clone of disk and auxiliary storage, new machine identifier and MAC address, boot | **Works** |
| `swift test` and `xcodebuild test` for macOS in a clone, output and exit code back | **Works**; a script's `exit 7` came back as 7 |
| A file written by one job is not there for the next | **Works** |
| A job can't read a file on the Mac | **Works** (limits below) |
| `act` running a `runs-on: macos-latest` workflow inside the VM | **Works** |
| Two macOS VMs at once | **Unknown** (not tried: the Mac was swapping with other work) |
| Cancelling an install that is under way | **Unknown** (needs another 25.7 GB download) |
| A real project: GUI tests, signing, packages from the network, a large build | **Unknown** |

## Times and disk

Apple M4 Pro, 24 GB, macOS 27.3. Other work was running (load average 5–220, swap in use), so these
are pessimistic. One or two runs each.

| | |
| --- | --- |
| Download, interrupted once and resumed | about 30 min |
| Install (4 CPUs, 4 GB) | 376 s |
| First start to SSH (account made, key put in) | 77 s |
| Later start of the base to SSH | 6–7 s |
| Copy Xcode into the base | 197–205 s |
| Set up Xcode, remove platforms | 118 s |
| Clone (disk, auxiliary storage) | 16–48 ms |
| Start of a clone to SSH | 11–17 s |
| Send the fixture | 0.5–2.3 s |
| `swift test`, clean | 22–25 s |
| `xcodebuild test` for macOS, clean, after `swift test` | 10.5–11 s |
| Shut down | 6–7 s |
| Delete the clone | 0.8–0.9 s |
| **Whole job, both tests** | **66–74 s** |
| Whole job with `act` (checkout and the same two steps) | 71 s |

| Disk | |
| --- | --- |
| Base (`base/disk.img`, 100 GB sparse) | **34 GiB** |
| What a job's clone had written when it was deleted | **320–330 MB** for both tests, 280 MB with `act`, 80 MB for a script that does nothing |
| Peak while installing, besides the restore image | about 40 GB (disk, 7.5 GiB unpacked, Mac swap) |
| Restore image, deleted after the first start | 25.7 GB |

A job also costs the Mac memory and swap while it runs. A real project will write far more than the
fixture.

**Memory:** a job's VM gets 4 CPUs and 4 GB (`PULO_MAC_MEMORY_GB` changes it). At 4 GB the fixture ran
no slower than at 6, with no swap in the guest and 63% of memory free at the end (not the peak). 4 GB
is macOS's minimum. A real project may need 8.

## Isolation

Checked by `job.sh`, in two jobs one after the other: marks left in the home folder, `/Users/Shared`
and the work folder were not there for the next; a file on the Mac could not be read; no folder of
the Mac was mounted; no `GH_`, `GITHUB_`, `AWS_` or `SSH_AUTH_SOCK` variable and no `gh` settings;
`~/.ssh` held only `authorized_keys`. Ports 22, 445 and 5900 of the Mac did not answer.

Limits:

- A job gets exactly what is in FOLDER. A `.env` or key lying there goes in with it.
- The network is NAT: a job reaches the internet, and whatever the Mac or the local network serves to
  it. Only those three ports were tried.
- A job runs as `ci`, an administrator with automatic login. That is harmless in a clone that is
  deleted, and means nothing in the VM is protected from the job.
- The licence limits below, and Apple's limit of two macOS VMs, still apply.

## What we learned

- **Copy the whole Xcode, then remove platforms.** A copy with platforms left out fails Gatekeeper's
  bundle check on first run: it shows a dialog in the guest, which nobody can click, and
  `xcodebuild` hangs for good. The verdict stuck to those files after the missing ones were added.
  `mac xcode` copies everything (without the App Store receipt), runs `xcodebuild` once, then removes
  the iOS, watchOS, tvOS and visionOS platforms: 4.0 GB became 2.8 GB. Clones ran it with no dialog.
  Whether the receipt alone would raise the dialog is unknown.
- That sequence ran from the start on a base that had already had Xcode removed, not on a freshly
  installed one. **A rebuilt base is the thing to check first.**
- `mac xcode` accepts the Xcode licence in the VM. The agreement is the owner's.
- The guest needs nobody: `VZMacGuestProvisioningOptions` makes the `ci` user, turns on SSH and logs
  it in. The VM's address is read from the Mac's `/var/db/dhcpd_leases` by its MAC address.
- The guest's password is random, in `~/.cache/pulo/macos/password`, readable by the user only.
- A clone takes a new machine identifier and boots normally.
- `act` (v0.2.99, SHA-256 checked, `-P macos-latest=-self-hosted`) needs no Docker and no token. A
  workflow needs `actions/checkout`, which `act` does locally; without it the steps start in an empty
  folder. It warns that the copy is not a git repository. Other `uses:` actions would be downloaded
  from GitHub, and tools a hosted runner has (Homebrew, several Xcodes) are not there. Not tried.
- A killed install can leave 7.5 GiB in `$TMPDIR/com.apple.Virtualization.Installation.*`. `mac` now
  waits for a cancelled installer to end; only installs that fail before starting were run again,
  and they left nothing.
- `mac job` does not check that the base is off. Cloning a running base gives a disk as if the power
  was cut. A killed `mac job` leaves its clone in `jobs/NAME/vm`.

## Entitlements

`com.apple.security.virtualization` is enough, ad-hoc signed. Without it Apple's image catalogue
fails to load and the settings are refused. `com.apple.vm.networking` (bridged) added to an ad-hoc
signature got the program killed at launch, so use NAT.

## Cloning (`clone.py`)

A 100 GB sparse file, cloned five times, then 1,000 random 4 KB writes into the clone (with fsync).
The original never changed. Measured earlier under load average 90–175.

| Real data in the base | On disk | Clone, median (worst) | 1,000 writes | Delete clone |
| --- | --- | --- | --- | --- |
| none | 0 | 0.2 ms (0.3) | 90–620 ms | 10–17 ms |
| 8 GB in 1 MB pieces | 13.3 GiB | 0.2 ms (99) | 490–770 ms | 115–140 ms |
| 2 GB in 16 KB pieces | 2.4 GiB | 0.2 ms (1.8) | 715–820 ms | about 570 ms |

## Licences

[macOS 27 licence](https://www.apple.com/legal/sla/docs/macOS27.pdf), 2B(iii): up to two more
instances of macOS in VMs on each Apple computer you own or control, for software development,
testing during development, macOS Server or personal non-commercial use, and not as a service bureau
or time-sharing service. Running your own projects' CI reads as development and testing; running
other people's jobs would not. [My reading, not legal advice.]

[Xcode and Apple SDKs Agreement](https://www.apple.com/legal/sla/docs/xcode.pdf): you may install a
reasonable number of copies on Apple computers you own or control (2.2), and may not redistribute or
host Xcode (2.7). **So Pulo must never ship or publish a base with Xcode in it.** Each person builds
their own. Whether copying the installed app into a VM counts as such a copy is **unconfirmed**.

## Recommendation

Build macOS CI on this: one base per macOS and Xcode version, a clone per job, `act` for projects
that have a `runs-on: macos-*` workflow and a plain command otherwise. For the product:

1. Rebuild a base from nothing once, to prove `mac xcode` on a fresh install.
2. Run a real project's tests, and use what it needs to set the default memory.
3. Allow one macOS job at a time until two have been tried with memory to spare.
4. Stop a base from being cloned while it runs, and delete clones left by killed jobs.
5. Offer a job no network, or only the internet, before running code you don't trust.

## Files

| | |
| --- | --- |
| `mac/` | The Blood program: probe, download, install, start, SSH, Xcode, stop, job |
| `mac.sh` | Builds and signs `mac`, then runs it |
| `job.sh` | The proof job: isolation checks, `swift test`, `xcodebuild test` |
| `act.sh` | Runs the fixture's workflow with `act` in a job |
| `fixture/` | The tiny Swift package and its workflow |
| `clone.py`, `test.sh` | The checks that need no VM |
| `workspace.blood` | A workspace of its own, so the root one is unchanged |
