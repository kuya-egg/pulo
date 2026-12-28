# The daemon's API

HTTP and JSON on `$PULO_HOME/pulo.sock` (`~/.pulo` by default). Only your user can open it. The daemon makes it, and `agents.sock` beside it.

## Errors

```json
{"error": {"code": "workspace_busy", "message": "agent-1 is already resetting.", "hint": "Wait for that to finish, then try again."}}
```

Codes: `invalid_manifest`, `not_trusted`, `not_found`, `name_taken`, `branch_exists`, `workspace_busy`, `uncommitted_changes`, `dependency_missing`, `image_failed`, `engine_failed`, `step_failed`, `internal`, `invalid_request`, `invalid_name`, `over_limit`.

## Calls

`{p}` is a project's number, `{id}` a workspace's or operation's.

| Call | Body | Answer |
| --- | --- | --- |
| `GET /v1/status` | | `{"version", "pid"}` |
| `GET /v1/overview` | | `{"projects": [Project], "workspaces": [Workspace]}`: everything, for one look |
| `GET /v1/stats` | | `{"at_ms", "mac", "limit", "workspaces"}`: what everything uses now; see [Stats](#stats) |
| `GET /v1/settings` | | Settings; see [Settings and limits](#settings-and-limits) |
| `PUT /v1/settings` | any of `memory_mb`, `cpus`, `keep_free_mb`, `idle_minutes` | Settings, with `running_over` |
| `GET /v1/disk` | | `{"bytes", "free"}`: what boxes, seeds, images and logs take, and what the disk has left. Code isn't counted, and copies that share their blocks are each counted whole. 0 when it can't be told |
| `POST /v1/projects/open` | `{"dir"}` | `{"project", "workspace"}`; `workspace` is the name when `dir` is inside one, else `""` |
| `POST /v1/projects/{p}/trust` | `{"commands": [...]}` | `{"project"}`, only while these are exactly the current commands |
| `GET /v1/projects/{p}/workspaces` | | `{"workspaces": [Workspace]}` |
| `POST /v1/projects/{p}/workspaces` | `{"name", "from": "", "reuse_branch": false, "by_agent": false}` | 202 Operation |
| `GET /v1/workspaces/{id}` | | Workspace |
| `GET /v1/workspaces/{id}/changes` | | `{"changes": [...]}`: what removing would lose, looked at now |
| `GET /v1/workspaces/{id}/env` | | `{"env": ["KEY=value"]}` |
| `POST /v1/workspaces/{id}/start` | `{"by_agent": false}` | 202 Operation; on a workspace whose creation failed, it continues it |
| `POST /v1/workspaces/{id}/restart` | `{"name"}` | 202 Operation; `name` is an app or a service |
| `POST /v1/workspaces/{id}/ports` | | 201 `{"port"}`: a free port, kept until the workspace is stopped |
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

Opening a folder registers its project; a new project needs a readable `pulo.yaml`. `trust`, `new`, `start`, `reset`, `env` and `run` read `pulo.yaml` from the main checkout, and `new`, `start` and `reset` need its current commands approved. `destroy` answers `uncommitted_changes` unless `force` is set, naming up to five things it found. It counts changed and untracked files, copied files someone has edited, and commits no branch, tag or remote holds. It also refuses when it can't tell, for example when the folder has lost its `.git`. It looks again after stopping programs, so the operation itself can fail with the same code.

`reset` with `code` first saves the changes under `refs/pulo/backup/<name>/`. Copied files you edited are kept under `~/.pulo/backups/`, and a note gives the folder. Pulo never deletes those.

`restart` restarts one app by itself. Services share a VM, so restarting one restarts them all, and then the apps. When a restart fails, the rest of the workspace keeps running.

Slow work answers at once with an operation. Ask for it again until its `status` isn't `running`. A workspace runs one operation at a time.

## Links

An island is a workspace as a person or agent sees it: a copy of a project with its code, apps, databases and ports. A link lets island A (`{id}`) use an app of island B (`to`): A's apps, setup and `run` programs get its address, such as `http://localhost:41005`, in the variable `name`. It goes one way, apps only, and B isn't touched. Both ways and in circles is fine; a link to itself isn't.

- `app` may be left out when B has one app, and `name` for `<APP>_URL` in capitals, with `-` as `_`. A name fits `[A-Z][A-Z0-9_]*`, is at most 64 long, and isn't `PATH`, `HOME`, `PORT`, `NODE_OPTIONS`, `DYLD_*`, `LD_*` or `PULO_*`; otherwise `invalid_name`.
- The same `name` again replaces the link. A name that `pulo.yaml` sets is replaced on that island.
- The operation has the kind `restart`: a running A has its apps restarted. When A isn't running the operation is already `done`, with a note that the link takes effect at the next start, and it doesn't become the workspace's `operation`.
- While A runs another operation, the answer is `workspace_busy`. Stopping, resetting or removing A doesn't wait for a restart a link asked for.
- A link is `ready` while B's app answers, and otherwise `waiting`; A keeps running. B keeps its ports across stop, start and reset. Its `url` is `""` while B has no port yet, as early in being made, and then A keeps what `pulo.yaml` says. When B gets its port, or a different one, the daemon restarts A's apps.
- When B is removed, its links go. The daemon restarts A's apps without them, or does so once A is free, with a note; a stopped A has the note at its next start.

## Logs

```json
{"lines": [{"source": "web", "at_ms": 1765880000000, "text": "listening on port 41002"}],
 "next": "CURSOR", "sources": ["db", "cache", "web", "run-2"]}
```

- A workspace's logs as one stream, oldest first: `setup`, `seed`, its services, apps and `run-N`. `sources` lists those that have a log.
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
- A workspace's `memory` and `cpu_ms` are its VM's plus its apps' and programs'.
- `limit.memory` is the `memory_mb` setting. `limit.reserved` is what the limits of the running and starting VMs add up to, those of seeds being built and of `pulo box` too. Apps and programs are measured, not limited.
- A workspace with nothing running has no `vm` and an empty `parts`. A stopped workspace in which a program started with `run` still runs has that program in `parts`, and no `vm`.
- All boxes are asked at once and share a wait of 0.3 s. The services of one that hasn't answered by then are `-1`.

## Settings and limits

A workspace's VM holds its databases and services, and has limits. Its apps and programs run on the Mac itself: they are measured, not limited.

```json
{"memory_mb": 12288, "cpus": 2, "keep_free_mb": 10240, "idle_minutes": 10,
 "usual": {"memory_mb": 12288, "cpus": 2, "keep_free_mb": 10240, "idle_minutes": 10},
 "most": {"memory_mb": 24576, "cpus": 12}}
```

| Setting | Meaning | Usual | Range |
| --- | --- | --- | --- |
| `memory_mb` | All running workspaces' VMs together | Half the Mac's memory | 1024 to the Mac's memory |
| `cpus` | The most cores one workspace's VM may have; `vm.cpus` is lowered to it | 2 | 1 to the Mac's cores |
| `keep_free_mb` | A workspace isn't made when the disk has less free than this | 10240 | 0 to 1048576 |
| `idle_minutes` | A workspace is stopped this long after its last agent left; 0 for never | 10 | 0 to 10080 |

`PUT` answers `invalid_request` with the allowed range when a value is outside it, and then changes nothing. Memory and cores apply from the next start: running workspaces go on, and `running_over` names those that wouldn't be started as they are (all of them, when together they are over). Restarting or resetting a running workspace takes no new memory, so it is allowed.

`new`, `start`, `reset` and restarting a service fail with `over_limit` before anything is made or changed when the VM doesn't fit. The message has the numbers, and the hint names what takes the room, largest first. A starting workspace holds its room from the moment the call is accepted, so two starts can't both take the last of it. The room is looked up from the running operations and boxes each time, so nothing is left held when the daemon or a worker dies. A `new` is also refused with `over_limit` when the disk has less than `keep_free_mb` free. `pulo box` isn't limited, but its VMs count.


## Shapes

**project**: `{"id", "name", "root", "trusted", "commands": ["setup: bun install", ...]}`. `root` is the main checkout. `name` comes from `pulo.yaml`, with `-2` added when another repo has it.

**Workspace**:

```json
{"id": 1, "project": 1, "name": "agent-1", "status": "ready", "branch": "pulo/agent-1", "path": "/...",
 "kept": false, "by_agent": false, "agents": 0, "changes": 3,
 "services": [{"name": "db", "status": "ready", "address": "127.0.0.1:41000"}],
 "apps": [{"name": "web", "status": "ready", "url": "http://localhost:41001", "port": 41001}],
 "programs": [Program], "operation": Operation, "error": "",
 "links": [{"name": "API_URL", "to": 2, "island": "new-prices", "app": "api",
            "url": "http://localhost:41005", "status": "ready", "replaces": true}],
 "uses": [{"from": "web", "to": "db"}]}
```

`links` are the island's [links](#links); `replaces` says that `pulo.yaml` sets that variable too. `uses` says which app uses which app or service of its own workspace, from `needs` and from `${services.X…}` and `${apps.X…}` in the variables it is given; a variable a link replaces doesn't count.

`status` is `creating`, `starting`, `stopping`, `resetting`, `restarting` or `destroying` while an operation runs, and otherwise `ready`, `degraded` (an app or service isn't up, or an app's health path answers with an error; that app is `unhealthy`), `stopped` or `failed`. `operation` is the latest one, or `null`. `kept` means a person ran `pulo start`, so it isn't stopped when agents leave; `stop` clears it. `by_agent` means an agent made it and no person has started it since. `changes` counts changed, untracked and edited copied files; in a big repository it can be a moment old.

**Operation**:

```json
{"id": 1, "workspace": 1, "kind": "create", "status": "running",
 "steps": [{"name": "setup", "status": "done", "detail": "", "ms": 812}],
 "error": null, "notes": []}
```

`kind` is `create`, `start`, `stop`, `reset`, `restart` or `destroy`. `status` is `running`, `done` or `failed`; a step is also `waiting` first. `error` has `code`, `message` and `hint`.

**Program**: `{"id", "command", "pid", "port", "status"}`, for commands started with `run`. Each gets a free port in `PORT`. `status` is `running`, `stopping` or `exited`.

**Port**: `{"port", "address", "pid", "program", "workspace", "managed", "project"}`. `managed` means Pulo holds it: a program it started, or a workspace's service. `workspace` and `project` are `""` for a port that belongs to neither.

## Agents

An agent connects to `agents.sock`, sends its workspace's number and a newline, and gets `ok`. It keeps the connection open while it works. When the last agent of a workspace has been gone for `idle_minutes` (10 unless changed), the workspace is stopped, unless it is `kept`. One made or started with `by_agent` is also stopped when its agent never connects. A workspace no agent has been in is left alone. If the daemon goes away the connection ends, so an agent connects again; it then counts as if it had never left.
