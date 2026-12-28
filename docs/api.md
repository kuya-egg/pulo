# The daemon's API

HTTP and JSON on `$PULO_HOME/pulo.sock` (`~/.pulo` by default). Only your user can open it. The daemon makes it, and `agents.sock` beside it.

## Errors

```json
{"error": {"code": "workspace_busy", "message": "agent-1 is already resetting.", "hint": "Wait for that to finish, then try again."}}
```

Codes: `invalid_manifest`, `not_trusted`, `not_found`, `name_taken`, `branch_exists`, `workspace_busy`, `uncommitted_changes`, `dependency_missing`, `image_failed`, `engine_failed`, `step_failed`, `internal`, `invalid_request`, `invalid_name`.

## Calls

`{p}` is a project's number, `{id}` a workspace's or operation's.

| Call | Body | Answer |
| --- | --- | --- |
| `GET /v1/status` | | `{"version", "pid"}` |
| `GET /v1/overview` | | `{"projects": [Project], "workspaces": [Workspace]}`: everything, for one look |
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
| `GET /v1/operations/{id}` | | Operation |
| `GET /v1/ports` | | `{"ports": [Port]}`: every listening port on the Mac |

Opening a folder registers its project; a new project needs a readable `pulo.yaml`. `trust`, `new`, `start`, `reset`, `env` and `run` read `pulo.yaml` from the main checkout, and `new`, `start` and `reset` need its current commands approved. `destroy` answers `uncommitted_changes` unless `force` is set, naming up to five things it found. It counts changed and untracked files, copied files someone has edited, and commits no branch, tag or remote holds. It also refuses when it can't tell, for example when the folder has lost its `.git`. It looks again after stopping programs, so the operation itself can fail with the same code.

`reset` with `code` first saves the changes under `refs/pulo/backup/<name>/`. Copied files you edited are kept under `~/.pulo/backups/`, and a note gives the folder. Pulo never deletes those.

`restart` restarts one app by itself. Services share a VM, so restarting one restarts them all, and then the apps. When a restart fails, the rest of the workspace keeps running.

Slow work answers at once with an operation. Ask for it again until its `status` isn't `running`. A workspace runs one operation at a time.

## Shapes

**project**: `{"id", "name", "root", "trusted", "commands": ["setup: bun install", ...]}`. `root` is the main checkout. `name` comes from `pulo.yaml`, with `-2` added when another repo has it.

**Workspace**:

```json
{"id": 1, "project": 1, "name": "agent-1", "status": "ready", "branch": "pulo/agent-1", "path": "/...",
 "kept": false, "by_agent": false, "agents": 0, "changes": 3,
 "services": [{"name": "db", "status": "ready", "address": "127.0.0.1:41000"}],
 "apps": [{"name": "web", "status": "ready", "url": "http://localhost:41001", "port": 41001}],
 "programs": [Program], "operation": Operation, "error": ""}
```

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

An agent connects to `agents.sock`, sends its workspace's number and a newline, and gets `ok`. It keeps the connection open while it works. When the last agent of a workspace has been gone for 10 minutes, the workspace is stopped, unless it is `kept`. One made or started with `by_agent` is also stopped when its agent never connects. A workspace no agent has been in is left alone. If the daemon goes away the connection ends, so an agent connects again; it then counts as if it had never left.
