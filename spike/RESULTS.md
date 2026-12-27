# M0 results

| # | Check | Result |
| --- | --- | --- |
| 1 | Boot | **Pass** |
| 2 | Pull | **Pass** |
| 3 | Run | **Pass** |
| 4 | Connect | **Pass** |
| 5–9 | Reset, Memory, Window, Processes, Plumbing | Not started |

## 1. Boot

A Blood program on the Mac starts Linux in a VM. The first and only program in that VM is also written in Blood. The Mac says hello over vsock and gets an answer.

| Measured on Apple M4 Pro, macOS 27.3, Blood 0.0.25 | |
| --- | --- |
| From starting the VM to its answer | 169–196 ms over 10 boots |
| Linux 6.18.71 kernel | 7.9 MB |
| Linux program | 188 KB |
| VM size | 1 CPU, 256 MB, no disk or network |

The time doesn't include a disk, containers or Postgres, so it isn't yet comparable with the targets in the spec.

A missing kernel and a guest that can't run both end with an error.

No C code was needed. What we learned:

- **Variadic C functions.** Blood can't pass the extra argument of functions such as `fcntl` correctly on arm64 Macs. The call seems to work and does nothing. Use an alternative such as `poll`.
- **Apple objects.** The owning types in Blood's `objc` package can't be fully used from other packages. We use our own small handle type and release objects ourselves.
- **Apple callbacks** can't change our variables, so they report through a pipe.
- **Kernel options** can stay on without a warning, so the build script checks every one.

Run it:

```sh
guest/kernel/build.sh    # once
spike/boot/test.sh
```

## 2–4. Pull, Run and Connect

Pulo downloads `postgres:18-alpine`, runs it in a locked-down container inside its own VM, and `psql` on the Mac connects to it at `127.0.0.1`. Docker isn't involved.

| Measured on Apple M4 Pro, nothing else running | |
| --- | --- |
| Download the image, nothing cached | 12.9 s (one run, depends on the network) |
| VM off to first query answered, new database | 1.4–1.7 s over 4 runs |
| VM off to first query answered, existing database | 0.45–0.52 s over 4 runs |
| VM size | 2 CPUs, up to 1 GB |

These leave out creating a worktree, starting apps and seeding data, so they aren't the full targets in the spec.

`spike/postgres/test.sh` runs eight cases, each in its own VM:

| Case | What it shows |
| --- | --- |
| postgres | 200,000 rows go out and back unchanged, 10 clients work at once, and data survives a clean restart |
| power_cut | Killed halfway through unpacking, it starts again cleanly on the same disk |
| escapes | A hostile program running as root can't reach the Mac, the VM's disks, the internet or more privileges |
| fork_bomb, memory | Limits hold, and a container killed for memory is reported as killed |
| hostile_image | An image can't write outside its folder, and deleted files stay deleted |
| crowd | 200 connections at once don't take the database down |
| port_taken | A port used by another program is reported, never shared |

An independent AI review of the code found no way out of the container. It did find nine problems, all now fixed. Most of the fixes have a test of their own.

### Known gaps

- One container per VM, running as root or a numeric user. Named users come with M1.
- The download can be sent to any HTTPS address by a hostile registry when it asks for a token. No password is sent, but M1 should refuse private addresses.
- Files changed outside a data folder also survive a restart, which the spec doesn't want.
- Stopping a download with Ctrl-C can leave a temporary file behind.
- Only `postgres:18-alpine` and `alpine:3.23` have been run. zstd layers are covered by a unit test only.

### What we learned

- **A dedicated queue for each VM** lets the Mac side sleep until something happens. Apple's calls and callbacks must all run there.
- **The VM thinks it is 1970** until the Mac tells it the time. This will matter again after the Mac sleeps.
- **Layers can turn files into folders** and list folders in any order. Real unpacking has to handle both.
- **macOS shares ports quietly.** A program can listen on `127.0.0.1` while another has the same port on every address, so Pulo asks first.

Run it:

```sh
guest/kernel/build.sh    # once
tools/empty-disk.sh      # once
spike/postgres/test.sh
spike/pull/test.sh       # the downloader's own tests
```
