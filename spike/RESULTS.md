# M0 results

| # | Check | Result |
| --- | --- | --- |
| 1 | Boot | **Pass** |
| 2–9 | Pull, Run, Connect, Reset, Memory, Window, Processes, Plumbing | Not started |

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
