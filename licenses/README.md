# Other people's work in Pulo

Pulo itself is under the [MIT licence](https://github.com/kuya-egg/pulo/blob/main/LICENSE). It includes:

| What | Where | Licence |
| --- | --- | --- |
| Linux 6.18.71, unmodified | `lib/Image`, `lib/ci.Image` | GPL-2.0, with the syscall note: [linux](linux) |
| musl | the Linux programs, `lib/*.cpio` | MIT: [musl](musl) |
| Blood's runtime and standard library | every program | [blood](blood), with Unicode's tables: [unicode](unicode) |
| Docker's list of allowed system calls | the Linux programs | Apache-2.0: [apache-2.0](apache-2.0) |
| Geist, the typeface | `Fonts` | OFL-1.1: `Fonts/OFL.txt` |

Every release has the kernels' complete source next to the app, as `pulo-kernel-source-VERSION.tar`: kernel.org's
archive, the settings of both kernels and the scripts that build them.
