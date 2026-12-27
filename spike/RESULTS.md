# M0 results

| # | Check | Result |
| --- | --- | --- |
| 1 | Boot | **Pass** |
| 2 | Pull | **Pass** |
| 3 | Run | **Pass** |
| 4 | Connect | **Pass** |
| 5 | Reset | **Pass** |
| 6 | Memory | **Pass**, with one part estimated |
| 7 | Window | **Pass**, but it uses more memory than we want |
| 8 | Processes | **Pass** |
| 9 | Plumbing | **Pass**, except that Claude Code using the tools by itself still has to be seen |

## 1. Boot

A Blood program on the Mac starts Linux in a VM. The first and only program in that VM is also written in Blood. The Mac says hello over vsock and gets an answer.

| Measured on Apple M4 Pro, macOS 27.3, Blood 0.0.25 | |
| --- | --- |
| From starting the VM to its answer | 169–196 ms over 10 boots |
| Linux 6.18.71 kernel | 8.0 MB |
| Linux program | 188 KB |
| VM size | 1 CPU, 256 MB, no disk or network |

The time doesn't include a disk, containers or Postgres, so it isn't yet comparable with the targets in the spec.

A missing kernel and a guest that can't run both end with an error.

No C or Rust was needed. What we learned:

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

`spike/postgres/test.sh` runs nine cases, each in its own VM:

| Case | What it shows |
| --- | --- |
| postgres | 200,000 rows go out and back unchanged, 10 clients work at once, and data survives a clean restart |
| power_cut | Killed halfway through unpacking, it starts again cleanly on the same disk |
| escapes | A hostile program running as root can't reach the Mac, the VM's disks, the internet or more privileges |
| fork_bomb, memory | Limits hold, and a container killed for memory is reported as killed |
| hostile_image | An image can't write outside its folder, and deleted files stay deleted |
| valkey | A second kind of database starts, answers and stops cleanly |
| crowd | 200 connections at once don't take the database down |
| port_taken | A port used by another program is reported, never shared |

An independent AI review of the code found no way out of the container. It did find nine problems, all now fixed. Most of the fixes have a test of their own.

### Known gaps

- One container per VM, running as root or a numeric user. Named users come with M1.
- The download can be sent to any HTTPS address by a hostile registry when it asks for a token. No password is sent, but M1 should refuse private addresses.
- Files changed outside a data folder also survive a restart, which the spec doesn't want.
- Stopping a download with Ctrl-C can leave a temporary file behind.
- Only `postgres:18-alpine`, `valkey:8-alpine` and `alpine:3.23` have been run. zstd layers are covered by a unit test only.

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

## 5. Reset

`spike/reset/demo.py` seeds one 112 MB Postgres database, gives three agents a copy each, and has agent-1 drop its tables while someone is in the middle of a transaction. It then restores agent-1 five times. The other two agents answer queries the whole time.

| Measured over 3 runs, same Mac as above | |
| --- | --- |
| Copy the seed disk for three agents | 11–16 ms in total |
| Start three agents, each with its own database | 0.6–0.9 s in total |
| Reset, from the command to the first answer | 0.45–0.52 s over 15 resets |
| agent-2, on open connections | 60,000–73,000 queries, 0 failed, longest wait 10 ms |
| agent-3, opening a connection for each query | 1,500–1,900 queries, 0 failed, longest wait 31 ms |

The restored data matches the original every time, the seed disk is never changed, and no VM or port is left behind.

A reset doesn't shut the old database down gently, because its data is thrown away. The longest waits are for the query itself and leave out the time to connect.

This covers the database only. A full reset also stops and starts the project's apps.

## 6. Memory

| Memory used on the Mac by one agent's VM | |
| --- | --- |
| Postgres, idle | about 125 MB |
| Postgres, after heavy work | 220–355 MB |
| Valkey, idle, in a VM of its own | 150 MB |
| Pulo's own process for each VM | about 18 MB |

One VM per agent is affordable, so the design stays as it is. Postgres and Valkey together haven't been measured, because a VM can only run one container so far. Two separate VMs add up to about 275 MB, under the 400 MB target, and sharing one should need less.

A VM keeps the memory it has used until it stops. If that becomes a problem with long-running agents, Linux can hand memory back through a "balloon" device, which we haven't added.

### What we learned

- **A kernel can be too small.** Valkey checks its own memory map before starting and refused to run until we added `CONFIG_PROC_PAGE_MONITOR`. Expect other images to need something too, which is why M1 tests a list of common ones.

## 7. Window

`spike/window/start.py` opens a window on three agents with real databases. It shows each one's state as it changes, and its Reset button works. The window is written in Blood with `pkg/ui`.

The window never touches a VM. It talks over a private socket to one small program per agent, as the finished app will talk to the daemon, so it can't freeze while a database is being reset.

| Shown by | What |
| --- | --- |
| `blood test spike/window/app` | Buttons do what they say, can't be pressed at the wrong time, and all seven states draw without a screen |
| `start.py --test` | The real buttons, pressed with no window open: a table is deleted, then all 700,000 rows are back in 0.47 s, with no failed queries on the other agents |
| Opening it | A real window appears on screen and closes without leaving anything running |

| Measured with the window open | |
| --- | --- |
| Memory | 225 MB, steady over 6 s |
| Processor time | under 1 s in 5 s, the finest this check could see |

**Memory is the weak point.** It's more than one agent's idle database. [Others have reported](https://github.com/anomalyco/blood/issues/3964) that most of this comes from Apple's graphics driver at the first frame. Closing the window frees it, and the agents keep running without it in the finished design. M4 should look at drawing less often and at Blood's plans for drawing without the graphics chip.

Not checked yet: VoiceOver, light mode, and clicking by hand in an automated test.

### What we learned

- **Measure text with the real font.** Blood's `OutlineText` only estimates widths, and cut words short in the first pictures. `step_host_with` measures properly.
- **Look at pictures of every state.** The tests passed while the text was cut off.

## 8. Processes

`spike/daemon` starts programs for agents, tracks every listening port on the Mac, and stops what an agent leaves behind. `spike/daemon/test.py` checks it:

| Case | What it shows |
| --- | --- |
| stop | A program that ignores being asked is forced to stop after 3 s, with its children. Other programs carry on. |
| agent_leaves | Everything is stopped once the last agent has been gone for the waiting time, including a server it started without telling Pulo. Coming back in time cancels that. Other workspaces and programs outside are left alone. |
| agent_crashes | The same when the agent is killed instead of leaving |
| daemon_crashes | Programs keep running when the daemon is killed, and the next daemon can still stop them. If a process ID now belongs to another program, that program is left alone. |

How it works:

- **An agent is an open connection.** The Mac closes it however the agent ends, so a crash looks the same as leaving.
- **Programs wait at a gate.** Each one is written down before it's allowed to run, so a crash can't leave one that nobody knows about.
- **An ID is only trusted with its start time,** because the Mac reuses IDs.

## 9. Plumbing

| Part | Result |
| --- | --- |
| JSON over a private socket | Ten connected clients are all answered. Only your user can open the socket or its folder. |
| Records in SQLite, written by Blood's own `bsqlite` | The daemon was killed 12 times while saving. Apple's `sqlite3` found the file healthy every time, and none of the programs it had started (50–62 per run) was lost. |
| MCP server | All 16 checks in `spike/mcp/test.py` pass, and `with_daemon.py` runs it with the real daemon |
| Claude Code | Connects and lists the five tools. It hasn't used them by itself yet, because the login on the test Mac had expired. |

To finish the last one, sign in with `claude auth login` and run `spike/mcp/with_daemon.py --claude`.

### Known gaps

- Killing the daemon isn't the same as a power cut, which hasn't been tested.
- When a workspace is stopped, any program holding a port from inside its folder is stopped, including one you started there yourself. The app should show this clearly.
- The MCP server handles one request at a time, so a stuck one can hold up the next for 10 s.
- Nothing starts the daemon again if it crashes. That comes with M2.

### What we learned

- **Rules live in the database, not in memory.** The daemon opens its records for each change, so there is nothing to lose.
- **Blood's `http.Handler` can't use files or processes.** An `http.App` layer can.
- **`mcp.stdio.Runner` waits for input and nothing else.** To hold a second connection, the server reads its own input with `mcp.LineFramer`.

## Where M0 stands

The engine, the reset, the window and the daemon all work in Blood, with no C or Rust. One VM per agent is affordable. The two things to keep an eye on are the window's memory and how many images need something our small kernel doesn't have.
