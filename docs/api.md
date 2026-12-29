# The daemon's API

HTTP and JSON on `$PULO_HOME/pulo.sock` (`~/.pulo` by default). Only your user can open it. The daemon makes it, and `agents.sock` beside it.

## Errors

```json
{"error": {"code": "workspace_busy", "message": "agent-1 is already resetting.", "hint": "Wait for that to finish, then try again."}}
```

Codes: `invalid_manifest`, `not_trusted`, `not_found`, `name_taken`, `branch_exists`, `workspace_busy`, `uncommitted_changes`, `dependency_missing`, `image_failed`, `engine_failed`, `step_failed`, `internal`, `invalid_request`, `invalid_name`, `over_limit`, `no_workflows`, `ci_secrets`, `unsupported`, `interrupted`.

## Calls

`{p}` is a project's number, `{id}` an island's or operation's. Paths, fields and codes still use an island's old name, workspace.

| Call | Body | Answer |
| --- | --- | --- |
| `GET /v1/status` | | `{"version", "pid"}` |
| `GET /v1/overview` | | `{"projects": [Project], "workspaces": [Island]}`: everything, for one look |
| `GET /v1/stats` | | `{"at_ms", "mac", "limit", "workspaces"}`: what everything uses now; see [Stats](#stats) |
| `GET /v1/settings` | | Settings; see [Settings and limits](#settings-and-limits) |
| `PUT /v1/settings` | any of `memory_mb`, `cpus`, `keep_free_mb`, `idle_minutes` | Settings, with `running_over` |
| `GET /v1/doctor` | | `{"problems": [{"check", "what", "fix"}], "starting"}`: what is wrong with Pulo itself; see [Doctor](#doctor) |
| `POST /v1/projects/{p}/seed` | | 202 `{"id", "status", "logs", "error"}`: builds the seed disk again; see [Seeding again](#seeding-again) |
| `GET /v1/seedings/{id}` | | The same; `status` is `running`, `done` or `failed` |
| `GET /v1/disk` | | `{"bytes", "free"}`: what boxes, seeds, images and logs take, and what the disk has left. Code isn't counted, and copies that share their blocks are each counted whole. 0 when it can't be told |
| `POST /v1/projects/open` | `{"dir"}` | `{"project", "workspace"}`; `workspace` is the name when `dir` is inside one, else `""` |
| `POST /v1/projects/{p}/trust` | `{"commands": [...]}` | `{"project"}`, only while these are exactly the current commands |
| `GET /v1/projects/{p}/workspaces` | | `{"workspaces": [Island]}` |
| `POST /v1/projects/{p}/workspaces` | `{"name", "from": "", "reuse_branch": false, "by_agent": false}` | 202 Operation |
| `GET /v1/workspaces/{id}` | | Island |
| `GET /v1/workspaces/{id}/changes` | | `{"changes": [...]}`: what removing would lose, looked at now |
| `GET /v1/workspaces/{id}/env` | | `{"env": ["KEY=value"]}` |
| `POST /v1/workspaces/{id}/start` | `{"by_agent": false}` | 202 Operation; on an island whose creation failed, it continues it |
| `POST /v1/workspaces/{id}/restart` | `{"name"}` | 202 Operation; `name` is an app or a service |
| `POST /v1/workspaces/{id}/ports` | | 201 `{"port"}`: a free port, kept until the island is stopped |
| `POST /v1/workspaces/{id}/stop` | | 202 Operation |
| `POST /v1/workspaces/{id}/reset` | `{"code": false}` | 202 Operation |
| `POST /v1/workspaces/{id}/destroy` | `{"force": false}` | 202 Operation |
| `POST /v1/workspaces/{id}/run` | `{"command"}` | 201 Program |
| `POST /v1/workspaces/{id}/programs/{n}/stop` | | Program |
| `GET /v1/workspaces/{id}/logs/{name}?lines=100` | | `{"lines", "path"}`; `name` is `setup`, `seed`, an app, a service or `run-N`; `lines` from 1 to 500 |
| `GET /v1/workspaces/{id}/logs?lines=100&after=CURSOR` | | All logs as one; see [Logs](#logs) |
| `POST /v1/workspaces/{id}/links` | `{"to": 2, "app": "api", "name": "API_URL"}` | 202 Operation; see [Links](#links) |
| `DELETE /v1/workspaces/{id}/links/{name}` | | 202 Operation |
| `GET /v1/operations/{id}` | | Operation |
| `GET /v1/ports` | | `{"ports": [Port]}`: every listening port on the Mac |
| `POST /v1/workspaces/{id}/ci` | `{"job": "", "workflow": ""}` | 202 Run; see [CI](#ci) |
| `POST /v1/projects/{p}/ci` | `{"job": "", "workflow": ""}` | 202 Run, of the project's own folder |
| `GET /v1/ci?workspace=ID` | | `{"runs": [Run]}`, newest first; `?project=ID` narrows by project |
| `GET /v1/ci/{run}` | | Run |
| `GET /v1/ci/{run}/logs?job=&after=` | | `{"lines": [{"job", "step", "line"}], "next"}` |
| `POST /v1/ci/{run}/stop` | | Run; one that has ended is left as it was |
| `GET /v1/ci-setup` | | `{"ready", "base_bytes", "warm": [{"project", "bytes", "made_ms"}], "making", "mac_ready", "mac_bytes", "mac_setup", "mac_need_mb", "mac_free_mb", "setup_run"}`; `setup_run` is the number of the run that prepares the machine while one is under way or waiting, else `0` |
| `POST /v1/ci-setup` | `{"mac": false, "xcode_license": false}` or none | 202 Run of project `0`, which only prepares the machine; `mac` prepares for [macOS jobs](#macos-jobs) |
| `DELETE /v1/ci-setup/mac` | | Removes the macOS base; answers as the `GET` |
| `DELETE /v1/ci-setup/warm` | | Removes the warm disks; answers as the `GET` |
| `GET /v1/k8s` | | Kubernetes: how it is; see [Kubernetes](#kubernetes) |
| `POST /v1/k8s/start` | `{"kept": false}` | 202 as `GET /v1/k8s`; `kept` keeps it running when unused |
| `PUT /v1/k8s` | `{"kept": true}` | 200 as `GET /v1/k8s`; whether it keeps running when unused, without starting or stopping it |
| `POST /v1/k8s/stop` | | 202 |
| `POST /v1/k8s/reset` | | 202; empties the whole cluster |
| `DELETE /v1/k8s` | | 202; removes the cluster and its disk |
| `GET /v1/k8s/kubeconfig` | | `{"kubeconfig"}`, the owner's |
| `GET /v1/k8s/pods`, `GET /v1/k8s/logs?pod=`, `POST /v1/k8s/apply` `{"manifests"}` | | `{"code", "output"}` of `kubectl`, as the owner |
| `POST /v1/workspaces/{id}/k8s` | | `{"ns", "kubeconfig"}`: makes the island's namespace at its first use; `kubeconfig` is the file |
| `GET /v1/workspaces/{id}/k8s/pods`, `.../logs?pod=`, `POST .../apply`, `POST .../reset` | | As above, in the island's namespace; `reset` is 202 |

Opening a folder registers its project; a new project needs a readable `pulo.yaml`. `trust`, `new`, `start`, `reset`, `env` and `run` read `pulo.yaml` from the main checkout, and `new`, `start` and `reset` need its current commands approved. `destroy` answers `uncommitted_changes` unless `force` is set, naming up to five things it found. It counts changed and untracked files, copied files someone has edited, and commits no branch, tag or remote holds. It also refuses when it can't tell, for example when the folder has lost its `.git`. It looks again after stopping programs, so the operation itself can fail with the same code.

`reset` with `code` first saves the changes under `refs/pulo/backup/<name>/`. Copied files you edited are kept under `~/.pulo/backups/`, and a note gives the folder. Pulo never deletes those.

`restart` restarts one app by itself. Services share a VM, so restarting one restarts them all, and then the apps. When a restart fails, the rest of the island keeps running.

Slow work answers at once with an operation. Ask for it again until its `status` isn't `running`. An island runs one operation at a time.

## Links

An island is one copy of a project as a person or agent sees it: its code, apps, databases and ports. A link lets island A (`{id}`) use an app of island B (`to`): A's apps, setup and `run` programs get its address, such as `http://localhost:41005`, in the variable `name`. It goes one way, apps only, and B isn't touched. Both ways and in circles is fine; a link to itself isn't.

- `app` may be left out when B has one app, and `name` for `<APP>_URL` in capitals, with `-` as `_`. A name fits `[A-Z][A-Z0-9_]*`, is at most 64 long, and isn't `PATH`, `HOME`, `PORT`, `NODE_OPTIONS`, `DYLD_*`, `LD_*` or `PULO_*`; otherwise `invalid_name`.
- The same `name` again replaces the link. A name that `pulo.yaml` sets is replaced on that island.
- The operation has the kind `restart`: a running A has its apps restarted. When A isn't running the operation is already `done`, with a note that the link takes effect at the next start, and it doesn't become the island's `operation`.
- While A runs another operation, the answer is `workspace_busy`. Stopping, resetting or removing A doesn't wait for a restart a link asked for.
- A link is `ready` while B's app answers, and otherwise `waiting`; A keeps running. B keeps its ports across stop, start and reset. Its `url` is `""` while B has no port yet, as early in being made, and then A keeps what `pulo.yaml` says. When B gets its port, or a different one, the daemon restarts A's apps.
- When B is removed, its links go. The daemon restarts A's apps without them, or does so once A is free, with a note; a stopped A has the note at its next start.

## Logs

```json
{"lines": [{"source": "web", "at_ms": 1765880000000, "text": "listening on port 41002"}],
 "next": "CURSOR", "sources": ["db", "cache", "web", "run-2"]}
```

- An island's logs as one stream, oldest first: `setup`, `seed`, its services, apps and `run-N`. `sources` lists those that have a log.
- Without `after` it gives the last `lines` of the whole (1 to 500, 100 if not given). With `after`, set to the last answer's `next`, it gives only what is new, the oldest first: when there is more than one answer holds, the next call gives the rest. A source that started since is read from its start, and so is a log that was replaced (an app restarted) or cut short.
- `at_ms` is when the line was written, within about 0.2 s, or `0` when that isn't known, such as for what a program wrote while the daemon wasn't running. Such lines keep their place in their own source. A line written a moment ago may be given by the next call instead, once its time is noted.
- A line longer than 8192 bytes comes in pieces. A line without an end is given after 1 s of quiet.
- Colours, other terminal escapes and control characters are left out, as in the call for one log. Text in any language stays.

The times are kept beside each log in `<log>.times`: apps and programs write their own logs, so the daemon notes how far each has grown as it looks at the programs; the engine notes the services' lines as it writes them.

## Stats

Measured when asked: nothing is sampled while nobody asks, and there is no history. `cpu_ms` is CPU time used so far, so a caller works out rates from two answers and `at_ms`. A value smaller than before means it was started again, and there is no rate yet. Sizes are in bytes. A value that can't be told is `-1`, never `0`.

```json
{"at_ms": 1765880000000,
 "mac": {"cpus": 12, "memory": 25769803776},
 "limit": {"memory": 12884901888, "reserved": 2147483648},
 "workspaces": [{"id": 1, "cpu_ms": 81234, "memory": 734003200,
   "vm": {"cpus": 2, "memory": 612368384, "memory_limit": 2147483648},
   "parts": [{"name": "db", "kind": "service", "cpu_ms": 4100, "memory": 91226112, "memory_limit": 536870912},
             {"name": "web", "kind": "app", "cpu_ms": 900, "memory": 82837504, "memory_limit": 0},
             {"name": "run-2", "kind": "program", "cpu_ms": 20, "memory": 4194304, "memory_limit": 0}]}]}
```

- `vm.memory` is what the VM costs the Mac: the physical footprint of the process macOS runs it in, the number Activity Monitor shows. A Mac can't take memory back from a VM until it stops, so this is often more than the services use. Pulo's own engine, about 20 MB for each VM, isn't counted.
- A `service` is counted inside the VM, from its control group, without the file cache Linux would give up first. Its `memory` is part of `vm.memory`.
- An `app` or `program` runs on the Mac, and is counted with everything it started. It has no limit, so its `memory_limit` is `0`.
- An island's `memory` and `cpu_ms` are its VM's plus its apps' and programs'.
- `limit.memory` is the `memory_mb` setting. `limit.reserved` is what the limits of the running and starting VMs add up to, those of seeds being built and of `pulo box` too. Apps and programs are measured, not limited.
- An island with nothing running has no `vm` and an empty `parts`. A stopped island in which a program started with `run` still runs has that program in `parts`, and no `vm`.
- All boxes are asked at once and share a wait of 0.3 s. The services of one that hasn't answered by then are `-1`.

## Settings and limits

An island's VM holds its databases and services, and has limits. Its apps and programs run on the Mac itself: they are measured, not limited.

```json
{"memory_mb": 12288, "cpus": 2, "keep_free_mb": 10240, "idle_minutes": 10, "ci_mac_memory_mb": 4096,
 "usual": {"memory_mb": 12288, "cpus": 2, "keep_free_mb": 10240, "idle_minutes": 10, "ci_mac_memory_mb": 4096},
 "most": {"memory_mb": 24576, "cpus": 12}}
```

| Setting | Meaning | Usual | Range |
| --- | --- | --- | --- |
| `memory_mb` | All running islands' VMs together | Half the Mac's memory | 1024 to the Mac's memory |
| `cpus` | The most cores one island's VM may have; `vm.cpus` is lowered to it | 2 | 1 to the Mac's cores |
| `keep_free_mb` | An island isn't made when the disk has less free than this | 10240 | 0 to 1048576 |
| `idle_minutes` | An island is stopped this long after its last agent left; 0 for never | 10 | 0 to 10080 |
| `ci_mac_memory_mb` | What the VM of a macOS CI job gets, counted in `memory_mb` | 4096 | 4096 to the Mac's memory |

`PUT` answers `invalid_request` with the allowed range when a value is outside it, and then changes nothing. Memory and cores apply from the next start: running islands go on, and `running_over` names those that wouldn't be started as they are (all of them, when together they are over). Restarting or resetting a running island takes no new memory, so it is allowed.

`new`, `start`, `reset` and restarting a service fail with `over_limit` before anything is made or changed when the VM doesn't fit. The message has the numbers, and the hint names what takes the room, largest first. A starting island holds its room from the moment the call is accepted, so two starts can't both take the last of it. The room is looked up from the running operations and boxes each time, so nothing is left held when the daemon or a worker dies. A `new` is also refused with `over_limit` when the disk has less than `keep_free_mb` free. `pulo box` isn't limited, but its VMs count.


## CI

Runs the `.github/workflows` of a folder, as it is now with uncommitted changes, in throwaway VMs (`packages/ci`): Linux jobs in one with no network card, `runs-on: macos-*` jobs in [macOS ones](#macos-jobs). Nothing is sent to GitHub. `workflow` is one file of `.github/workflows`, `job` one job of the workflows; `""` for all.

```json
{"id": 3, "workspace": 1, "project": 1, "job": "", "workflow": "", "status": "failed", "started_ms": 1765880000000, "ms": 48100,
 "jobs": [{"name": "ci/test", "arch": "arm64", "matrix": "", "status": "failed", "ms": 45700, "note": "", "id": "test", "workflow": "ci.yml",
           "steps": [{"name": "Set up job", "status": "passed", "ms": 45200}, {"name": "go test", "status": "failed", "ms": 400}]}],
 "missing_secrets": ["DEPLOY_KEY"], "error": null, "waiting_for": ""}
```

- `job` and `workflow` are what was asked for, so it can be asked again. A run is `waiting`, `preparing`, `running`, `passed`, `failed` or `stopped`. It passes only when every job did. `workspace` is `0` for the project's own folder. `error` says why when no job does: the machine couldn't be prepared, the workflows couldn't be read, or the daemon or the run's process ended.
- A job is `waiting`, `running`, `passed`, `failed`, `skipped` or `unsupported` (Windows and other runners, and macOS without a base). `note` says in a sentence why one didn't run, such as ``Needs `test`, which failed.`` A job whose name is made by an expression is listed only once it starts. `ms` of a job is from its start. To run one job again, send its `id` and `workflow` as `job` and `workflow`; both are `""` when its name doesn't settle which it is. The `ms` of a run, its running jobs and their running steps goes on while they run.
- A `runs-on` of `${{ matrix.KEY }}` runs each value by itself, and each leg is a job of its own, such as `ci/test (ubuntu-latest)`. The values must be a plain list, without `include` or `exclude`, and no other job may need that one; otherwise the run fails with why. What such a job needs runs again with each leg.
- One run at a time on the Mac, the rest wait in order. A run's VM has 4 GB and counts in `memory_mb`; without room the run waits, and `waiting_for` says for what. The disk floor `keep_free_mb` applies.
- After a run, when nothing runs or waits, the daemon makes the project's warm disk: the base disk with the runner images, the `image:` and `container:` images and the public actions named in the workflows of the project's main folder. It gets only those names, and jobs start from clones of it. It is made again when they change or after 14 days, holds 4 GB of memory while being made and gives way to runs and islands. Warm disks go oldest first when the disk floor is near, and with their project.
- The first run on a Mac prepares the machine: about 170 MB to download, then 0.5 GB on disk. The log says how far it is, on lines with the step `setup`.
- Starting needs the project's approval (`trust`), as other commands do.
- Secrets come only from `.pulo/ci-secrets` in the project's main folder, one `NAME=value` a line. It must be ignored by Git and have mode 600, else the run is refused with `ci_secrets`. A job gets only those its workflows name; `missing_secrets` lists the rest of the names. Their values are replaced by `***` in all a run says, though a workflow can still send them out, or print them changed.
- `after` is the last answer's `next`; an answer with the same `next` has nothing new. `job` takes a job's full name or the part after the `/`.
- The last 20 runs of a project are kept, with their logs in `$PULO_HOME/ci/runs/`. The copy of the code a run starts from is removed once its VM has it (in a run with a macOS job, when the run ends), and when the daemon starts.
- A Linux job's steps run in a container beside the ones they start, so `docker run -v "$PWD:/x"` mounts an empty folder, unlike on GitHub. Use `docker cp` or `docker build` instead.
- Removing an island stops its runs. When the daemon goes, a run that is under way ends and is `failed`; a waiting one still waits.

### macOS jobs

`runs-on: macos-*` jobs run in a clone of a macOS VM with this Mac's Xcode, with the same events, logs, secrets, stopping and cleanup as Linux jobs. Every `macos-*` label means that one macOS and Xcode, not GitHub's image of that name: tools a hosted runner has, such as Homebrew, aren't there. Steps may use `sudo` without a password, as there.

- `pulo ci setup --mac` makes the base once, in `$PULO_HOME/ci/macos`. It says the size and time and asks first (`--yes`), and asks you to agree to Xcode's licence for the copy in the VM (`--accept-xcode-license`; through the API, `xcode_license: true`). Xcode must be installed, selected and its licence agreed to on the Mac. It downloads Apple's newest macOS for this Mac (about 26 GB; size and SHA-256 are checked, and the image is deleted once installed), installs it, makes an account with no one clicking, copies the Mac's Xcode in, and runs a `swift test` there. It takes about an hour, needs about 60 GB of free disk while it works and keeps about 35 GB; with less it says so (`over_limit`) and does nothing. It goes on if you leave. Interrupted, it is run again and goes on: the part downloaded and the installed macOS are kept.
- A base already in `~/.cache/pulo/macos` (or `PULO_MACOS_DIR`) is copied instead, which downloads no macOS and takes a few minutes; the copy takes little disk until it changes, and the older one is left as it was. `mac_setup` is `ready`, `resume`, `reuse` or `download`, and `mac_need_mb` what it needs free. If the copy doesn't start, the next setup downloads.
- `pulo ci setup --mac --clear` removes the base and the disks made from it. It is refused (`workspace_busy`) while a CI run is under way or waiting.
- Without a base a macOS job is `unsupported`, and its `note` says what setup takes. Jobs only clone the base. The first run with a macOS job, or setup, makes a disk from it with act, Node.js and the program that runs jobs (about a minute, under 1 GB; act and Node.js are downloaded once, about 70 MB, pinned by SHA-256). Steps run in the logged-in session of the VM's user, as `xcodebuild test` needs.
- A run with a macOS job runs each of its jobs, and each leg of a macOS job's matrix, on a VM of its own, one at a time, after the jobs it `needs`; one whose need didn't pass is skipped. What a job uploads with `actions/upload-artifact` goes on to the jobs after it, up to 2 GB. The results and outputs of other jobs don't, so a workflow that reads `needs.*`, or a job whose `if:` asks how the jobs it needs ended (`always()`, `failure()`, `cancelled()`), is refused before any job runs rather than run with empty values. A macOS job's matrix must be plain lists, without `include` or `exclude`.
- One macOS VM runs at a time. It has 4 cores and `ci_mac_memory_mb` of memory, which count in `memory_mb`; the run waits for room. Nothing of one job is there for the next: its clone is deleted.
- The VM's network is Pulo's own (`packages/outbound/gate.blood`), not macOS's NAT. The guest has a network card whose only other end is Pulo, which gives it an address (10.0.2.2), answers its DNS questions and makes each TCP connection on the Mac, under the same rules as a Linux job's: the public internet, never the Mac, the home network or private addresses. There is no IPv6, no UDP but DNS and no ping. The job is an administrator in the guest and reaches no more for it. Refused connections are noted in the log.
- Running macOS in VMs is under [Apple's licence](https://www.apple.com/legal/sla/): up to two more copies on your own Mac, for developing and testing your software. Pulo never ships a base: each person makes their own.

## Tools and what is missing

What the Mac has for projects, and what trusted projects lack. Pulo only looks, until someone asks it to install one thing, and it never updates or removes anything.

| Call | Body | Answer |
| --- | --- | --- |
| `GET /v1/tools` | | Tools, below |
| `POST /v1/tools/install` | `{"tool", "project"}` | 202 Install |
| `GET /v1/tools/install/{id}` | | Install: `{"id", "status", "lines"}` |
| `POST /v1/tools/install/{id}/stop` | | Install |

```json
{"at_ms": 0, "looking": false,
 "managers": [{"name": "Homebrew", "version": "5.0.1", "path": "/opt/homebrew/bin/brew"}],
 "tools": [{"name": "node", "version": "24.3.0", "path": "/…/bin/node", "from": "mise", "others": [{"version": "22.1.0", "path": "/…", "from": "Homebrew"}]}],
 "databases": [{"name": "PostgreSQL 18", "from": "Homebrew", "running": true, "port": 5432, "island": ""}],
 "containers": {"engine": "OrbStack", "running": 3, "items": [{"name": "", "image": "", "running": true, "ports": [8080]}], "images": 12, "image_bytes": 0},
 "missing": [{"tool": "pnpm", "wanted": "10", "why": "packageManager in package.json", "project": "shop", "have": "", "how": {"command": "brew install pnpm", "by": "Homebrew"}}],
 "install": null}
```

- A look is made when asked, at most every 30 s, by a process of its own; nothing is looked at while nobody asks. `looking` says one is under way, and `at_ms` is when the rest was looked at, `0` before the first: ask again. `missing` is worked out at each call from the last look.
- `install` is the install under way, `{"id", "tool", "project", "command"}`, or `null`: a client that was closed and opened again follows it from there.
- `tools` are node, bun, deno, npm, pnpm, yarn, python3, uv, ruby, go, rustc, cargo, java, php, dotnet, swift, xcodebuild, git, gh, docker, kubectl, terraform, aws, psql and redis-cli, found on your shell's `PATH` and in the folders of Homebrew, mise, asdf and nvm, never in a project's. Each is asked its version in `/`, with a time limit; one that hangs, fails or says nonsense is `unknown`. `from` is `mise`, `Homebrew`, `nvm`, `Apple` or `other`.
- `databases` are those of Homebrew, Postgres.app, containers, Pulo's islands (`island` is `project/island`) and any other that listens. `from` is `Homebrew`, `Postgres.app`, `Docker`, `Pulo` or `other`.
- `containers` are read from the engine's own socket (`DOCKER_HOST`, else OrbStack's, Docker Desktop's, Colima's or `/var/run/docker.sock`), only with `GET`. `engine` is `""` when none answers; none is started.
- `missing` comes from each trusted project's main folder: `packageManager` and `engines` in `package.json`, `.nvmrc`, `.node-version`, `.tool-versions`, `mise.toml`, `.python-version`, `go.mod`, `rust-toolchain(.toml)`, `.ruby-version` and the programs `setup`, `seed` and the apps in `pulo.yaml` start with. Files are read as data only, and only what surely isn't met is listed. `have` is `""` when there is none at all.
- `how` is the command that would install it, and by whom: mise or asdf when the project has their file and they are installed, else Homebrew. Both are `""` when nothing fits: no manager, Xcode's tools, or it would mean updating what is installed.
- `install` runs exactly `how.command` for that tool in that project, as you, never with `sudo`; `not_found` when the project doesn't lack it, `workspace_busy` while another install runs. Its `status` is `running`, `done`, `failed` or `stopped`, and `lines` are the last 200 it said. It is `done` only when a new look no longer finds the tool missing. One that needs a password fails and says to run the command in Terminal. Stopping ends the manager; what it had already done stays.
- Without a manager, nothing is installed: Pulo doesn't install Homebrew by itself.

## Databases

The islands' Postgres and Redis (or Valkey), and connections you saved to others on this Mac. Jobs run one to a process, so a slow query holds nothing up. Never through `psql`.

| Call | Body | Answer |
| --- | --- | --- |
| `GET /v1/dbs` | | `{"dbs": [Db]}` |
| `POST /v1/dbs/jobs` | Order | 202 Job, `running` |
| `GET /v1/dbs/jobs/{id}` | | Job |
| `POST /v1/dbs/jobs/{id}/stop` | | Job; also cancels the query in Postgres. One that has ended is left as it was |
| `POST /v1/dbs/saved` | `{"name", "url"}` | 201 Db; saving a name again replaces it |
| `DELETE /v1/dbs/saved/{name}` | | `{"dbs": [Db]}` |

**Db**: `{"workspace", "island", "project", "service", "kind", "port", "running", "note"}`. `kind` is `postgres`, `redis` or `other` (MySQL and the like, which `note` explains). A saved connection has `workspace` 0 and its name as `service`; `running` says whether something listens on its port.

A saved `url` is `postgres://user:password@localhost:5432/name` or `redis://user:password@localhost:6379/0`, on `localhost`, `127.0.0.1` or `::1` only, without TLS (Blood's isn't audited, so nothing leaves this Mac). The only setting it takes is `sslmode=disable`; anything else is `invalid_request`. The password goes to `secrets.json` in Pulo's folder (mode 600) and is never given out again.

**Order**: `{"workspace", "service", "kind", "table", "sql", "filter", "sort", "down", "offset", "limit", "write", "changes"}`; all but `kind` may be left out, and `service` too when the island has one database to browse.

| `kind` | On | Does |
| --- | --- | --- |
| `schema` | Postgres | `tables`: `{"schema", "name", "kind", "rows", "columns", "indexes"}`, at most 500. `rows` is an estimate, -1 unknown |
| `rows` | Postgres | A page of `table` (`schema.name`), from `offset`, at most `limit` (200). `filter` is a `WHERE` condition, `sort` a column, `down` for descending |
| `query` | Both | `sql`: one SQL statement, or one command as `redis-cli` reads it |
| `change` | Postgres | `changes`, all in one transaction: `{"action": "update", "insert" or "delete", "table", "key": [Cell], "set": [Cell]}`, Cell `{"column", "value", "null"}`. An update or delete needs the whole primary key and must touch exactly one row, or nothing is changed |
| `keys` | Redis | A page of keys matching `filter` (`*`), as `key`, `type`, `ttl`. `table` is the cursor; send `next` for more, `""` at the end |
| `key` | Redis | What the key `table` holds, from `offset`. The columns' `kind` is the key's type |

**Job**: `{"id", "status", "columns", "rows", "more", "next", "affected", "ms", "tables", "error", "hint", "note"}`. `note` is something to tell the person, such as that rows may be missing, or `""`. `status` is `running`, `done`, `failed` or `stopped`; `error` and `hint` say why. A column is `{"name", "kind", "null", "key", "refers", "default"}` (`refers` is `schema.table.column` for a foreign key), a value `{"text", "null", "cut"}`.

- Without `write`, Postgres runs a `READ ONLY` transaction and takes only `SELECT`, `WITH`, `VALUES`, `TABLE`, `SHOW` and `EXPLAIN`, one statement at a time. Redis takes only commands that read. `change` needs `write`.
- A login that is a superuser (or may write files or end sessions on the server) could do more than write tables. So its `query`, its filtered `rows` and any page of a view or a table that isn't a plain stored one run as `pg_read_all_data`, inside a `SECURITY DEFINER` function made in the same transaction and rolled back with it: there the role can't be taken back, not by `SET ROLE`, `set_config` or a function. `current_user` says `pg_read_all_data`. Where the database uses row security that role sees only what its policies give it, and `note` says rows may be missing. Before Postgres 14, or where the role can't be set up, the job fails instead of running unprotected. An unfiltered page of a table, whose SQL is all Pulo's, runs as the login itself.
- What read-only can't stop: a `SECURITY DEFINER` function already in the database runs with its owner's rights, and a query that gives `dblink` a valid password opens a session of its own, which may write.
- At most 200 rows a page (`keys` can give a few more), values cut at 4 KB, answers at about 2 MB, and 10 seconds. Eight jobs run at a time, and the last 20 answers are kept.
- An island's password comes from the service's own settings (`POSTGRES_PASSWORD`, `REDIS_PASSWORD`, `--requirepass`) and is read by the job's process.
- An island that isn't running answers `step_failed`. A server that asks for an md5 password can't be opened; the job says how to store it as `scram-sha-256`.
- `pulo db` and the MCP tools `db_schema` and `db_query` use these calls. The MCP tools reach the databases of the session's own island only, never saved connections.

## Kubernetes

One small cluster (`packages/cluster`) in a VM of 2 GB, made at its first use.

```json
{"state": "running", "note": "", "error": "", "job": "", "kept": false, "memory_mb": 2048, "api_port": 42000,
 "ports": [{"port": 42001, "ns": "shop-agent-1", "service": "web", "service_port": 80, "workspace": 1, "island": "agent-1"}],
 "islands": [{"workspace": 1, "island": "agent-1", "ns": "shop-agent-1"}],
 "disk": {"total_mb": 64391, "free_mb": 62564, "used_by": [], "paused": []},
 "warning": "", "limits": "An island's pods get 256 MB of memory each unless they ask for more, and 1 GB and 20 pods in all."}
```

- `state` is `off` (never made or removed), `stopped`, `starting`, `running` or `stopping`. Starting and stopping take a while: ask again. `note` says what a start is doing, such as downloading; `error` why the last thing failed; `job` what is under way (`start`, `stop`, `reset`, `reset-island`, `rm`, `remove`).
- Everything except `GET /v1/k8s`, `start`, `stop`, `reset` and `DELETE` answers `workspace_busy` unless it runs. `start` answers `over_limit` when 2 GB of memory or the disk floor isn't there.
- It stops after `idle_minutes` without use (a command or a connection to the API or a service), unless `kept`. It also stops when the Mac's disk has less than `keep_free_mb`.
- `disk` is the cluster's own, only while it runs. `used_by` is filled from 75% full, the largest first; `paused` names the islands whose pods are paused at 90% full. `warning` is a sentence for the person, or "".
- Ports are held on `127.0.0.1` and show in `GET /v1/ports` with the island. An island that has used the cluster has `KUBECONFIG` in its `env`. Removing it removes its namespace, at the next start when the cluster is off.

## Shapes

**project**: `{"id", "name", "root", "trusted", "commands": ["setup: bun install", ...]}`. `root` is the main checkout. `name` comes from `pulo.yaml`, with `-2` added when another repo has it.

**Island**:

```json
{"id": 1, "project": 1, "name": "agent-1", "status": "ready", "branch": "pulo/agent-1", "path": "/...",
 "kept": false, "by_agent": false, "agents": 0, "changes": 3,
 "services": [{"name": "db", "status": "ready", "address": "127.0.0.1:41000"}],
 "apps": [{"name": "web", "status": "ready", "url": "http://localhost:41001", "port": 41001, "name_url": "http://web.agent-1.shop.localhost:7700"}],
 "programs": [Program], "operation": Operation, "error": "",
 "links": [{"name": "API_URL", "to": 2, "island": "new-prices", "app": "api",
            "url": "http://localhost:41005", "status": "ready", "replaces": true}],
 "uses": [{"from": "web", "to": "db"}]}
```

`links` are the island's [links](#links); `replaces` says that `pulo.yaml` sets that variable too. `uses` says which app uses which app or service of its own island, from `needs` and from `${services.X…}` and `${apps.X…}` in the variables it is given; a variable a link replaces doesn't count.

`status` is `creating`, `starting`, `stopping`, `resetting`, `restarting` or `destroying` while an operation runs, and otherwise `ready`, `degraded` (an app or service isn't up, or an app's health path answers with an error; that app is `unhealthy`), `stopped` or `failed`. `operation` is the latest one, or `null`. `kept` means a person ran `pulo start`, so it isn't stopped when agents leave; `stop` clears it. `by_agent` means an agent made it and no person has started it since. `changes` counts changed, untracked and edited copied files; in a big repository it can be a moment old.

**Operation**:

```json
{"id": 1, "workspace": 1, "kind": "create", "status": "running",
 "steps": [{"name": "setup", "status": "done", "detail": "", "ms": 812}],
 "error": null, "notes": []}
```

`kind` is `create`, `start`, `stop`, `reset`, `restart` or `destroy`. `status` is `running`, `done` or `failed`; a step is also `waiting` first. `error` has `code`, `message` and `hint`.

**Program**: `{"id", "command", "pid", "port", "status"}`, for commands started with `run`. Each gets a free port in `PORT`. `status` is `running`, `stopping` or `exited`.

**Port**: `{"port", "address", "pid", "program", "workspace", "managed", "project"}`. `managed` means Pulo holds it: a program it started, or an island's service. `workspace` and `project` are `""` for a port that belongs to neither.

## Named URLs

Each app's `name_url` is `http://APP.ISLAND.PROJECT.localhost:PORT`, and `""` while the proxy isn't up; `url` is the direct address. The port is 7700, or `PULO_PROXY_PORT` in the daemon's environment (0 turns names off). The proxy is a process the daemon starts and ends; it listens on `127.0.0.1` only and sends a request to the port of the app its `Host` names, trying `127.0.0.1` and `::1`. Any other name gets a 404 page; an island or app that isn't running gets a 503 or 502 page with the command that helps. The app sees the `Host` the client sent, with `X-Forwarded-For`, `-Host`, `-Proto` and `-Port` set by Pulo (those sent in are dropped). Each connection carries one request, except WebSockets.

## Doctor

`check` is `names` (something else holds the named URLs' port), `ports` (another program holds a port kept for an island, or few ports of the range are free), `disk` (less free than `keep_free_mb`) or `unclaimed` (a VM, disk, folder or program under Pulo's folder that no record claims). Each has a `fix` for the person; nothing is ever removed or stopped. `starting` says the names' port isn't taken yet but isn't held by anyone else: ask again in a moment. Git and whether the daemon starts are checked by `pulo doctor` itself.

## Seeding again

`POST /v1/projects/{p}/seed` builds the data of the project's `repo.base` again (else the current branch), in a worker: a throwaway worktree, copies, `setup` and `seed`, as a new island would, without starting apps. New islands get the new disk. Existing islands keep their data and the disk they started from, so `reset` still gives them that. `logs` is the folder with `setup.log` and `seed.log`. Asking while one is under way answers with that one. It needs the project trusted, services in `pulo.yaml`, and room for one more VM.

## Agents

An agent connects to `agents.sock`, sends its island's number and a newline, and gets `ok`. It keeps the connection open while it works. When the last agent of an island has been gone for `idle_minutes` (10 unless changed), the island is stopped, unless it is `kept`. One made or started with `by_agent` is also stopped when its agent never connects. An island no agent has been in is left alone. If the daemon goes away the connection ends, so an agent connects again; it then counts as if it had never left.
