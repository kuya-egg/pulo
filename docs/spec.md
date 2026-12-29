# Pulo v0.1 spec

Status: built, except for the launch itself (M5). The [README](../README.md) shows what it does; the [first experiments](../spike/RESULTS.md) are kept too.

## Summary

Pulo is a Mac app and command-line tool for developers who work with AI coding agents. You install one thing. Every agent gets its own copy of the project with its own code, databases, ports and URLs, and you see all of it in one window.

Pulo is Filipino for "island": one for every agent.

It fixes three problems:

1. **Setup.** Each agent needs databases and other services started and configured for it.
2. **Port clashes.** Agents don't know which ports other agents and projects are using.
3. **Leftovers.** Agents finish and leave servers, containers and ports behind.

**The demo that defines done:** on a Mac without Docker, three agents work on one repo at the same time. One destroys its database. One command restores it while the other two keep running. When the agents finish, nothing is left running.

## Decisions

- **Our own engine.** Pulo runs container images itself. It doesn't need or include Docker, OrbStack, Podman or Kiri.
- **All Blood.** The app, daemon, engine, Linux guest, proxy and MCP server are written in Blood. The exceptions are listed under [What isn't Blood](#what-isnt-blood).
- **One small VM per island.** Each agent gets its own Linux, so agents share no kernel, network or database.
- **Compose is for deploying, not for local work.** `pulo.yaml` lists the images to run. `pulo import` converts an existing Compose file once, and `pulo export compose` writes one for a server.
- **Data runs in containers; apps run on the Mac.** Dev servers are normal processes inside each worktree. This avoids sharing Mac folders with Linux, which is slow and hard to get right.
- **Reset is a disk swap.** Pulo replaces the island's VM disk with a copy of a seeded one, so a reset works for any database, not only Postgres.

## Scope

### In v0.1

- macOS 15 or later on Apple Silicon
- arm64 Linux images from public registries
- Islands: create, stop, start, reset and destroy
- Port tracking for the whole Mac, including programs Pulo didn't start
- Automatic cleanup when an agent finishes
- CLI, MCP server and a one-window Mac app
- One-time import from a Compose file
- Export to a tested Compose file for deployment

### Not in v0.1

- Building images from a Dockerfile
- A Docker-compatible API or `docker` command
- Freezing a running VM and resuming it later. Apple's framework offers this, but [others found](https://encore.dev/blog/firecracker-apple-silicon) it needs a permission Apple doesn't give outside developers. A stopped island boots again instead.
- Mounting Mac folders into containers
- amd64 images, private registries and GPUs (Kubernetes came after: see the README and [the API](api.md#kubernetes))
- Updating or removing Node, Python or other runtimes, or installing a package manager
- Deleting things Pulo didn't create
- Launching the agents themselves
- HTTPS for local URLs, teams, accounts and telemetry

### Targets

These are goals. The README has [what was measured](../README.md#how-fast-it-is).

| Measure | Target |
| --- | --- |
| Start a VM | Under 1 s |
| Postgres ready, image already downloaded | Under 3 s |
| Create an island, excluding the project's own setup command | Under 10 s |
| Reset an island with a 100 MB database | Under 5 s |
| Islands running at once | 3 |
| Memory for one island's VM with Postgres and Valkey, idle | Under 400 MB |
| Effect of a reset on other islands | No dropped connections or restarts |
| Left behind after destroy | No processes, containers, ports or data |

## The engine

The engine takes one idea from each of the tools people like:

| From | What Pulo takes | How |
| --- | --- | --- |
| Podman | Security | No root on the Mac. Root inside a container is an ordinary user outside it. |
| Kiri | Speed | A small kernel and one small Linux program that starts containers directly. |
| Docker | Compatibility | The same images from the same registries, with familiar settings. |

### How it works

```mermaid
flowchart TD
  App[Mac app] --> D
  CLI --> D
  MCP[MCP server] --> D
  D[Daemon on the Mac] --> Apps[App processes in worktrees]
  D --> Proxy[Local URLs on port 7700]
  D --> E1[Engine process: agent-1]
  D --> E2[Engine process: agent-2]
  E1 -->|vsock| G1
  E2 -->|vsock| G2
  subgraph VM1[VM for agent-1]
    G1[pulo-guest, PID 1] --> C1[db, cache]
  end
  subgraph VM2[VM for agent-2]
    G2[pulo-guest, PID 1] --> C2[db, cache]
  end
```

1. The daemon starts one engine process per island, and each one runs a single VM through Apple's Virtualization framework. If one crashes, the others keep running.
2. `pulo-guest` is the first program in the VM. It takes instructions over vsock, a private channel between the Mac and the VM.
3. The daemon downloads images and checks them. Their layers are unpacked once, into the project's seed disk.
4. The guest starts each container directly, using Linux namespaces, cgroups and overlayfs.
5. The engine process listens on `127.0.0.1:<port>` and forwards connections to the container over vsock.
6. Stopping an island shuts down its VM and returns all of its memory to the Mac.

Each VM gets 2 CPUs and may use up to 2 GB of memory by default, or more when its services' limits add up to more. It only takes what it uses. `vm.cpus` and `vm.memory` in `pulo.yaml` change that.

The person sets how much memory all islands' VMs may use together (half the Mac's unless changed) and the most cores one VM may have (2). Pulo checks before every start and refuses one that doesn't fit, naming what to stop. It also refuses to make an island when the disk has less than 10 GB free. Apps and programs run on the Mac itself: they are measured, not limited.

### Images

- Pull by tag or digest. On one Mac a tag is resolved to a digest once, so every agent gets the same image. `pulo export compose` saves the digests in `pulo.lock`; with that file in the main checkout, new islands use exactly those images on every Mac. An island made earlier keeps the image it has.
- Always choose the image's Linux arm64 version, whatever the computer doing the download.
- Check the SHA-256 of every manifest and layer before using it, both compressed and unpacked.
- Apply the "delete this file" markers in layers, so files an image removed don't come back.
- Unpack inside the VM, never on the Mac, and confined to the image folder so no path or symlink can lead out.
- Write downloads and unpacked images under a temporary name and rename them when complete, so a crash never leaves half an image in use.
- Support the image's entrypoint, command, environment, user, working folder and exposed ports.

### Seed disks

macOS can copy a file on its own disk format, APFS, without duplicating the contents. Only later changes take up space. Pulo uses this for whole VM disks.

1. Start a VM with an empty disk, unpack the images, start the services and run the project's seed commands.
2. Stop the services cleanly and shut down the VM. Its disk is now the **seed disk** and is never written to again.
3. Every new island starts from a copy of the seed disk, with images and data already in place.
4. A reset shuts down that island's VM, replaces its disk with a new copy and starts it again.

The seed key is a hash of the image digests, service settings, seed commands and seed input files. A new key builds a new seed disk. Each island remembers which one it started from, so a reset always brings back the same data. A seed disk that no island uses is deleted, except the project's newest.

### What isn't Blood

| Part | Why |
| --- | --- |
| Linux kernel | Containers need Linux. Pulo builds a small, unmodified kernel from source and publishes that source, as its GPL-2.0 licence requires. |
| Apple's Virtualization framework | macOS provides it for running VMs. |
| Apple's AppKit | It draws the app's window and controls. |
| Apple's networking, for HTTPS downloads | Blood's TLS is unaudited, so image downloads use the system's. |
| A C library inside the guest | Blood's Linux programs link against musl. |
| Git | Pulo runs the installed `git` for worktrees. |

If Blood can't do something the engine needs, that piece is written in Rust, behind a Blood interface and kept as small as possible. We don't write C. Each Rust piece is listed in the README; so far there are none.

## Security

### What Pulo protects

- **Your Mac from containers.** Containers run in a VM as your normal user, with no root helper on the Mac. No Mac folder is visible inside the VM.
- **Agents' containers from each other.** Each island has its own VM, with its own kernel, network and disk. There is no route between them.
- **The VM from containers.** Containers lose all Linux capabilities except a short list, can't gain new privileges, and run behind a system-call filter with memory and process limits. There is no privileged mode.
- **Your network.** Everything listens on `127.0.0.1` only.
- **The control API.** Its socket is readable only by your user and is never available inside a container.
- **The private channel into the VM.** The system-call filter stops containers from opening vsock connections, so they can't give the engine orders.
- **You from an untrusted repo.** Commands in `pulo.yaml` don't run until you approve them with `pulo trust`, together with the folders and variables they use. Any change to those needs approval again.
- **Your work.** Destroy refuses when there are uncommitted changes.

### What it doesn't protect

- Agents and apps run on the Mac as you. They can read your files, keys and other islands.
- Containers in the same island share a Linux kernel and network. They are not protected from each other as strongly.
- Blood is pre-alpha, and this engine is new and unaudited. Don't use Pulo for untrusted images, real customer data or production.

The README must say this near the top.

## Using it

```bash
cd ~/code/myapp
pulo init                  # writes pulo.yaml; offers to import a Compose file
pulo trust                 # shows the commands and asks for approval
pulo new agent-1
pulo new agent-2
pulo ls

cd "$(pulo path agent-1)" && claude

pulo reset agent-1         # restores data; code is untouched
```

```text
NAME     STATUS  BRANCH        WEB
agent-1  ready   pulo/agent-1  http://web.agent-1.myapp.localhost:7700
agent-2  ready   pulo/agent-2  http://web.agent-2.myapp.localhost:7700
```

### Commands

Every command accepts `--json`.

| Command | What it does |
| --- | --- |
| `pulo init` | Writes `pulo.yaml` and connects your agents to Pulo |
| `pulo import <compose-file> [--yes]` | Converts a Compose file and lists anything it couldn't convert; see [Importing](#importing-a-compose-file) |
| `pulo trust` | Shows the project's commands and approves them |
| `pulo new <name> [--from <ref>] [--reuse-branch]` | Creates an island |
| `pulo ls` | Lists islands |
| `pulo show <name>` | Prints paths, URLs, ports and connection strings |
| `pulo path <name>` | Prints the worktree path |
| `pulo env <name>` | Prints the environment as `KEY=value` lines |
| `pulo logs <name> [app-or-service] [-f]` | Shows every log as one stream, or one of them; `-f` follows |
| `pulo settings [set <name> <value>]` | Shows or changes what Pulo may use: `memory`, `cpus`, `keep-free`, `idle` |
| `pulo stats [name] [--watch]` | Shows the CPU and memory of each island, its VM, services, apps and programs |
| `pulo run <name> -- <command>` | Runs a command that Pulo tracks and can stop |
| `pulo stop <name>` and `pulo start <name>` | Stops or starts everything; keeps data |
| `pulo reset <name> [--code]` | Restores data; `--code` also restores files |
| `pulo restart <name> [app-or-service]` | Restarts every app, or one app or service |
| `pulo rm <name> [--force]` | Removes everything except the Git branch |
| `pulo connect <name> <island>[.<app>] [--as <VAR>]` | Links an island to an app of another; see [Links](#links) |
| `pulo disconnect <name> <VAR>` | Removes a link |
| `pulo ports` | Shows every listening port on the Mac and who owns it |
| `pulo ci [name] [--job <job>] [--workflow <file>]` | Runs the GitHub workflows on an island's code, or the project's folder, in throwaway Linux and macOS VMs |
| `pulo ci ls`, `ci logs <run> [--job <job>]`, `ci stop <run>`, `ci setup [--mac] [--clear]` | Lists runs, reads one, stops one, prepares the machine ahead, makes (`--mac`) or removes (`--mac --clear`) the macOS base, or removes the warm disks |
| `pulo seed` | Rebuilds the seed disk for new islands; existing ones keep their data |
| `pulo export compose [--ci github] [--yes]` | Writes a Compose file for deployment, with a test; see [Deploying](#deploying-with-compose) |
| `pulo db` | Lists databases; `schema`, `query`, `add` and `rm` look into them and save others. See [Databases](#databases) |
| `pulo tools` | Lists the Mac's developer tools, databases and containers |
| `pulo doctor [--fix]` | Says what is wrong with Pulo itself (git, the daemon, ports, disk, anything under its folder that no record claims) and what the project here lacks, each with a fix. It deletes nothing; `--fix` asks before running each install command. Exits 1 when something is wrong or missing |
| `pulo mcp` | Runs the MCP server for the current folder |
| `pulo daemon start\|stop\|status` | Controls the daemon, which starts by itself when needed |
| `pulo box <command>` | Runs containers without a project; see [the engine](engine.md) |

Exit codes: `0` success, `1` failed, `2` bad usage, `3` missing dependency, `4` refused because work would be lost.

If the branch `pulo/<name>` already exists, `pulo new` refuses and suggests another name or `--reuse-branch`. Old work never comes back unnoticed.

## Links

An island is one copy of a project as people and agents see it: its code, apps, databases and ports. A link lets one island use an app of another, typically a front end's island using an API's island of another project.

```bash
pulo connect web-fix shop-api/new-prices.api   # web-fix now has API_URL
pulo disconnect web-fix API_URL
```

- One way: island A uses app X of island B. A's apps, setup and `run` programs get its address in a variable. Seeds don't, because they are shared.
- Apps only. Databases of another island are not shared.
- `ISLAND` is `island` or `project/island`; a plain name means this project's first. The app may be left out when B has one, and the variable is `<APP>_URL` unless `--as` says otherwise. It can't be `PATH`, `HOME`, `PORT`, `NODE_OPTIONS`, `DYLD_*`, `LD_*` or `PULO_*`.
- A variable that `pulo.yaml` already sets is replaced on that island: that is the point. `pulo show` says so.
- It takes effect at once by restarting A's apps. B isn't touched.
- While B is stopped, failed or being made, A keeps running and the link shows `waiting`. When B is removed the link goes, A's apps restart without it, and a note says so.
- Both ways and in circles is fine. An island can't link to itself.

## pulo.yaml

The file sits at the repo root. Unknown keys are errors that name the line. Pulo reads it only from the main checkout, so an agent editing its own copy changes nothing until you merge and approve it.

```yaml
version: 1
name: myapp

repo:
  base: main
  copy: [.env.local]            # untracked files copied into each worktree
  setup: bun install            # runs once in each new worktree

services:
  db:
    image: postgres:18
    port: 5432
    data: /var/lib/postgresql
    env:
      POSTGRES_PASSWORD: ${secret.db}
    ready: pg_isready -U postgres
  cache:
    image: valkey/valkey:8
    port: 6379

env:                            # given to setup, seed and every app
  DATABASE_URL: postgres://postgres:${secret.db}@${services.db.address}/postgres
  REDIS_URL: redis://${services.cache.address}

seed:
  run: [bun run db:migrate, bun run db:seed]
  inputs: [db/migrations/**, db/seed.ts]

apps:
  api:
    dir: api
    run: bun run dev
    health: /health
  web:
    dir: web
    run: bun run dev
    needs: [api]
    env:
      API_URL: ${apps.api.url}
```

| Field | Rule |
| --- | --- |
| `name` | `[a-z][a-z0-9-]{0,30}`, the same as island names |
| `repo.copy` | Must stay inside the repo, including through symlinks |
| `services.<name>.data` | Folder to include in snapshots. The image's own data folders are included without it |
| `services.<name>.ready` | Command run inside the container; without it, an open port counts |
| `services.<name>.memory` | Defaults to `512m`, within the VM's limit |
| `vm.memory`, `vm.cpus` | Limits for each island's VM. Memory defaults to what the services add up to, at least 2 GB. Cores default to 2 and are lowered to the person's setting |
| `apps.<name>.run` | Must stay in the foreground and listen on `$PORT` |
| `apps.<name>.health` | Path that must return 2xx or 3xx; without it, an open port counts |
| `needs` | Waits for those services or apps to be ready; cycles are errors |

- `${secret.<name>}` is a random password that Pulo creates for each project.
- `${services.<name>.address}` is `127.0.0.1:<port>` for apps on the Mac.
- Containers in the same island reach each other by service name, such as `db:5432`.
- Pulo chooses all Mac ports. The file can't set one, so two islands can't clash.

## Importing a Compose file

`pulo import compose.yaml` writes `pulo.yaml` once, at the project's root, and lists by line everything it didn't carry over, with what to do instead. `pulo init` offers it when it finds a Compose file.

| In the Compose file | In pulo.yaml |
| --- | --- |
| A service with `image` | A service. `ports` and `expose` give its `port`, a named volume its `data`, `healthcheck` its `ready`, and the memory limit its `memory` |
| A service with `build` | An app, with a `run` command marked `FILL IN` for you to write. A database built that way, or a build from outside the project, is listed instead |
| `environment` and `env_file` | `env`, with `${VAR}` and `${VAR:-default}` filled in from `.env`. Your shell's variables are never used |
| `depends_on` | `needs`, for apps |
| Addresses such as `db:5432` in an app's `env` | `${services.db.address}` |
| The password of one of the file's own services, wherever it is used | `${secret.NAME}`, the same name in every place |
| Any other secret | Left out, and listed by name and line |

Values that every app gets alike go under the top `env`, so that setup and seed commands have them too.

`${secret.NAME}` is a password Pulo makes up. That is right for a database Pulo starts and wrong for a key from an outside service, or for anything Pulo can't tell apart from one, such as `SESSION_SECRET`. Those stay out of `pulo.yaml`: put them in `.env.local`, which `repo.copy` brings into each island. Import adds it to `repo.copy` only when the file exists and Git ignores it. No secret is ever printed.

A secret is found by the name of its setting, or where it stands in a URL or a command. Read the result before you commit it: one that is hidden elsewhere can't be told apart from other text.

The Compose file is untrusted input. Importing runs no command, reads only files inside the project, and refuses a file that is huge or whose anchors go round in circles. An existing `pulo.yaml` is replaced only after you've seen the difference and said yes, or with `--yes`.

## Deploying with Compose

`pulo export compose` writes three files to `deploy/`. It never overwrites a file you've changed without showing the difference and asking.

| File | What it's for |
| --- | --- |
| `compose.yaml` | The services and apps, with production settings |
| `.env.example` | Every value you need to fill in |
| `test.sh` | Starts the file under a throwaway name, checks it and removes it |

[`examples/deploy`](../examples/deploy) is the template it follows. In the exported file:

- Databases and caches publish no ports. Apps publish on `127.0.0.1` only, for a reverse proxy with HTTPS in front.
- Databases sit on a private network with no internet access.
- Containers drop all Linux capabilities, get back only what they need, and can't gain new privileges.
- Every service has a memory limit, a process limit and rotated logs, and restarts after a crash.
- Databases and caches have health checks, and apps wait for them.
- Images are pinned to the digests in `pulo.lock`. Export looks up the ones it doesn't have at their registry and adds them.
- Passwords are never exported, those written out in `pulo.yaml` included. The file refuses to start until you set them.
- A Redis or Valkey without `data:` is a cache, and saves nothing.

An app must listen on `0.0.0.0:$PORT` inside its container. Pulo doesn't build images in v0.1, so each app appears as `image: ${WEB_IMAGE}` for you to fill in. Seed commands are left out, because development data doesn't belong on a server. Backups, HTTPS and database migrations stay your job, and the file says so at the top.

`test.sh` needs Docker with Compose, because it tests the tool the server will use. Without Docker on your Mac, `pulo export compose --ci github` also writes a GitHub Actions workflow that runs the test on every change.

## For agents

`pulo init` offers to add the MCP server to the project's agent settings, along with a short note in `AGENTS.md`. It shows the change before writing it.

`pulo mcp` works out the island from the folder it runs in. In an island, its tools act on that island only. In the main checkout, they act on the islands the session has created. There can be several, because subagents share their parent's connection. An agent whose session restarted gets its island back by creating it again under the same name, as long as an agent made it, no person has started it, and no other agent is in it.

| Tool | What it does |
| --- | --- |
| `island_info` | Returns the status, paths, URLs, ports and connection strings |
| `island_list` | Lists the project's islands and what each one runs |
| `island_create` | Creates an island |
| `island_start` | Starts a stopped or failed island |
| `island_reset` | Restores data, never code |
| `ports` | Lists every port in use on the Mac, with its owner |
| `port_request` | Reserves a free port for this island |
| `logs` | Returns up to 500 recent lines from an app or service |
| `restart` | Restarts an app, or the services together, and returns their health |
| `run` and `stop` | Start and stop a long-running command that Pulo tracks |
| `connect` and `disconnect` | Link the session's own island to an app of any island on the Mac, or remove the link |
| `ci_run`, `ci_status`, `ci_logs` and `ci_stop` | Run the project's workflows on the session's own island, and follow or stop those runs |
| `db_schema` and `db_query` | Show the tables or keys of the island's databases and query them, 200 rows and 10 seconds at most |
| `tools_missing` | Lists what the project needs that the Mac lacks; agents can't install it |

No tool destroys an island or installs anything. That stays with you.

### Cleanup

1. Pulo starts apps and `run` commands in their own process groups, so it can stop each one with its children.
2. An island counts as in use while an agent is connected through MCP, or after you've run `pulo start` or chosen "Keep running" in the app. One you've just created with `pulo new` keeps running until an agent has come and gone.
3. When the last agent disconnects, Pulo waits 10 minutes (the `idle` setting) and then stops the island: apps, containers and ports. Data and code stay.
4. A program that opened a port from inside the island folder, but wasn't started by Pulo, is stopped too. Pulo checks its working folder, process ID and start time first.
5. Pulo never stops a program outside its islands unless you ask it to in the app.

`pulo stop` turns the automatic stop back on.

## Tools

Pulo shows what a developer has on the Mac: tools and their versions, databases and containers, and what a trusted project lacks. It looks; it changes only what the person asks for, and never removes, stops or updates what it didn't make.

- Looking runs no project code: a fixed list of tools is asked its version outside any project, with a time limit. A repository's version files are read as data: only digits and comparisons come out of them.
- Installing takes a click or a yes to the exact command, which comes from a fixed list and a checked version. It uses the manager that is there (mise, asdf or Homebrew), runs as you without `sudo`, one at a time, and can be stopped.

## Databases

The app, `pulo db` and agents look into an island's Postgres and Redis or Valkey without a tool to install. [The API](api.md#databases) has the details.

```sh
pulo db [NAME]                               # the databases, or those of one island
pulo db schema NAME[/SERVICE]                # tables, or keys
pulo db query NAME[/SERVICE] SQL [--write] [--json]
pulo db add NAME                             # save another database on this Mac; the address is read from stdin
pulo db rm NAME
```

Agents have `db_schema` and `db_query`, which act on their own island only, may write there when they ask to, and answer with 200 rows at most within 10 seconds.

The person can save connections to other databases on this Mac (`localhost` only, without TLS). Their passwords are in Pulo's secrets file and never shown again.

- Each job is a process of its own with a time limit, so the daemon never waits for a database, and stopping a job cancels the query there.
- Reading is the default, and the database enforces it; writing is asked for job by job.
- Passwords come from the island's own settings. They are never sent by a client, put in a program's arguments or written to a log.
- Nothing goes through `psql`, whose commands can run shell commands. Names are quoted and values are parameters.

## Mac app

One window. The left side lists projects and their islands. The right side shows the selected one.

- **Island:** status, branch, connected agent, uncommitted files, app URLs, services, live logs and the current operation's steps
- **This Mac:** every listening port and its owner, grouped by project, plus the disk space Pulo uses
- **Databases** (`⌘5`): every island's databases and the saved ones, grouped by island. Postgres: tables, rows 200 a page with sorting and a filter, structure, the whole value of a clicked cell, and a query editor (`⌘↩`, Stop, time and count, errors under it, this session's queries). Redis: keys by pattern, a value by its type, a command box. It only reads until Allow Changes is on, which goes off with another database; edits to rows of a table with a primary key wait, listed, until saved or discarded together. Saved connections are added by address or from This Mac and removed. An island's page has Browse on each database, opens and copies an app's address by name, and counts uncommitted files.
- **Actions:** new, open URL, copy path, copy connection string, start, stop, restart, reset, destroy
- **States to design:** first launch, no project, no islands, creating, ready, stopped, failed with the failing step, daemon unreachable
- **Keyboard:** `⌘N` new, `⌘R` reset, `⌘⌫` destroy, `⌘L` logs, arrow keys to move
- **Confirmation:** destroy always asks; reset asks only when it would discard code

The window is made of AppKit's own controls, called from Blood, not drawn by us. That gives it the Mac's menus, keyboard and accessibility, and a tenth of the memory of the first experiment.

Remove looks for unsaved work again after you say yes, and asks once more if an agent has changed something meanwhile.

Visual direction: dark and dense, with hairline borders and one typeface (Geist). Each island has a colour of its own, which only says which island it is; green, amber and red only say how something is doing. No gradients or glow, and motion never makes anyone wait. A state always has a shape and a word, never only a colour. A message at the top of a page comes with the buttons that do what it advises. Closing the window leaves the daemon running.

## Island lifecycle

Each operation is a list of recorded steps that are safe to run twice, so a crash is recoverable. One operation runs per island at a time.

| Status | Meaning | Allowed next |
| --- | --- | --- |
| `creating` | Steps are running | Wait |
| `ready` | Everything is healthy | Stop, restart, reset, destroy |
| `degraded` | An app or service exited or is unhealthy | Stop, restart, reset, destroy |
| `stopped` | Nothing is running; data is kept | Start, reset, destroy |
| `resetting` | Data is being restored | Wait |
| `failed` | A step failed; its output is kept | Retry, destroy |
| `destroying` | Cleanup is running | Wait, or retry if it fails |

**Create:** check the name, file and approval; reserve ports; add the worktree at `~/.pulo/worktrees/<project>/<name>`; copy files; run setup; build the seed disk if needed; copy it; start the VM and services; start apps in order. Setup comes before seeding because migrations usually need the project's packages.

**Retry** after a failed create continues from the step that failed. Reset is only allowed once the worktree and data exist.

**Reset:** stop the apps; shut down the VM; replace its disk; start the VM and services, then the apps. With `--code`, first save all changes to `refs/pulo/backup/<name>/<timestamp>`. Migrations that exist only on the agent's branch must be run again, and Pulo says so when the branch changed a seed input.

**Destroy:** refuse if there are uncommitted changes, unless `--force` is given. Then remove URLs, apps, the VM and its disk, the worktree and ports, in that order. Keep the branch.

**After a crash:** the daemon compares its records with what is running before it accepts requests. An interrupted create becomes `failed`. An interrupted reset or destroy runs again. Anything unrecognised is listed by `pulo doctor` and never deleted silently.

## Networking

| What | Address |
| --- | --- |
| App, by name | `http://<app>.<island>.<project>.localhost:7700` |
| App, direct | `http://localhost:<port>` |
| Service | `127.0.0.1:<port>` |

- Ports come from 41000–41999. Pulo checks that each is free and keeps it for the life of the island.
- The proxy is a process of its own that the daemon starts, restarts and ends, so a slow app never holds up the daemon. It supports WebSockets, server-sent events and large uploads. It accepts only hostnames it knows, which also stops DNS rebinding.
- Port 7700 can be changed with `PULO_PROXY_PORT`. If it is taken, direct addresses still work and `pulo doctor` says who holds it.
- Chrome and Firefox resolve `.localhost` names themselves, but other tools vary, so `${apps.*.url}` always gives the direct address.
- Dev servers may listen on IPv6 only, so health checks and the proxy try both `127.0.0.1` and `::1`.
- If an app ignores `$PORT`, the error says so and names the framework's port flag, also when it is behind an `npm run` script.
- A stopped island keeps its ports. If another program has taken one, starting says which program and its process ID.

## Daemon API

HTTP and JSON on `~/.pulo/pulo.sock`. The CLI, MCP server and app use only this API. Slow calls return an operation at once, and clients follow `GET /v1/events?after=<seq>`.

Every error has the same shape:

```json
{
  "error": {
    "code": "workspace_busy",
    "message": "agent-1 is already resetting.",
    "hint": "Wait for op_01 to finish, then try again."
  }
}
```

Codes: `invalid_manifest`, `not_trusted`, `not_found`, `name_taken`, `branch_exists`, `workspace_busy`, `uncommitted_changes`, `dependency_missing`, `image_failed`, `engine_failed`, `step_failed`, `internal`.

`docs/api.md` will hold the full contract, written with M2.

## Files on disk

```text
~/.pulo/                    # mode 0700
├── pulo.sock               # API, mode 0600
├── state.db                # projects, islands, ports, operations, events
├── secrets.json            # generated passwords, mode 0600
├── images/                 # downloaded layers, by digest
├── vm/                     # kernel and guest
├── ci/                     # the disk CI jobs start from, warm disks and each run's logs
├── boxes/                  # one folder per VM: settings, disk and service logs
├── seeds/<project>/        # seed disks
├── logs/<island>/          # setup, seed and app logs
├── backups/<project>/      # copied files you had changed before a reset with --code
└── worktrees/<project>/<island>/
```

State is in SQLite, with foreign keys turned on for every connection. App logs rotate at 10 MB, keeping one old file. Pulo keeps the latest 10,000 events.

## Code layout

```text
pulo/
├── apps/cli/               # pulo: commands, daemon and MCP server
├── apps/mac/               # Mac app: model (what it knows), view (the window)
├── apps/guest/             # pulo-guest: the Linux side
├── packages/appkit/        # the Mac's own controls, from Blood
├── packages/client/        # the daemon's shapes and requests, for the CLI and the app
├── packages/daemon/        # the API, lifecycle, processes, ports, recovery, SQLite
├── packages/manifest/      # pulo.yaml
├── packages/dbclient/      # reading and changing Postgres and Redis
├── packages/boxes/         # boxes: a VM's settings, disk and services
├── apps/job/               # pulo-job: the first program in a CI job's VM
├── packages/ci/            # CI jobs: their VM, its setup and act's events
├── packages/outbound/      # the network of a VM without a network card
├── packages/engine/        # the process that runs one VM
├── packages/image/         # downloads and keeps container images
├── packages/vz/            # Apple's Virtualization framework
├── guest/kernel/           # kernel config and build script
├── examples/demo-app/      # used by the demo and tests
├── examples/deploy/        # Compose template and its test
└── spike/                  # M0 programs, kept as compiler checks
```

Blood is pinned to 0.0.25. Compiler upgrades get their own pull request and must pass `spike/`.

## Build plan

### M0: Prove the hard parts

Small programs under `spike/`, each with a test. The order puts the riskiest first.

1. **Boot.** A Blood program on the Mac starts a Linux VM whose first process is also written in Blood, and they exchange a message.
2. **Pull.** Download a Postgres image over HTTPS, check every digest and unpack it safely.
3. **Run.** Start that image with its own namespaces, user IDs, limits and system-call filter.
4. **Connect.** Reach Postgres from the Mac at `127.0.0.1:<port>`.
5. **Reset.** Seed a disk, start two VMs from copies of it, wipe one and restore it while the other keeps answering.
6. **Memory.** Measure three VMs running Postgres and Valkey at once. If they're too heavy, decide whether to share one VM.
7. **Window.** Show a live-updating list with `pkg/ui`, and render it in a test without a screen.
8. **Processes.** Stop a server and its children, including after the daemon was killed.
9. **Plumbing.** Serve JSON on a Unix socket, survive a kill during a SQLite write, and answer an MCP client.

If a check fails, record the exact error, try a small Rust piece behind a Blood interface, and then stop for a decision. Results go in `spike/RESULTS.md`.

### M1: Engine (done)

**Done when** `pulo` can pull, run, stop and remove Postgres, Valkey and Mailpit on a Mac with no Docker, and one VM can't reach another.

### M2: Islands (done)

**Done when** the demo works in the terminal: destroy one agent's data, restore it, and the other two serve every request without a failure.

### M3: Agents (done)

**Done when** an agent sets up its own island through MCP, sees the ports other agents use, and leaves nothing running after it disconnects.

### M4: Mac app (done)

**Done when** every designed state renders in a test, and the app follows a reset started from the CLI.

Left for M5: checking VoiceOver and the keyboard by hand.

### Compose export (done)

Built alongside M4. **Done when** the exported file for the demo app passes its own `test.sh` in CI.

### M5: Launch

A README that opens with the demo and states the security limits, a signed and notarized app, a Homebrew tap, published measurements with the hardware used, and a kernel source download.

## Testing

| Layer | What it covers |
| --- | --- |
| Unit | Manifest rules, names, step order, port choice, image parsing |
| Hostile input | Broken manifests, wrong digests, layers that try to escape their folder, downloads and unpacking cut off halfway |
| Isolation | From inside a container: reach another island, the Mac, the API socket, the private channel or extra privileges |
| Failure | Every step of create, reset and destroy failing, then a retry |
| Crash | Kill the daemon, guest and VM during each operation |
| End to end | A script that performs the demo |

Cases that are easy to miss: two creates at once, a reset during an open transaction, a deleted worktree folder, a port taken while an island was stopped, a full data disk, the Mac going to sleep, and an agent that crashes instead of disconnecting.

## Risks

| Risk | Response |
| --- | --- |
| Our own engine is by far the largest part of Pulo | M0 tests it first, and v0.1 supports only what databases and similar services need |
| Security mistakes in a new engine | A VM around everything, isolation tests, clear limits in the README |
| Some images won't work | Test a published list of common images, and give a clear error for the rest |
| Blood breaks or lacks something | Pinned compiler, small Rust fallback, `spike/` kept as checks |
| Several VMs use too much memory | Measured in M0; most of the engine also works with one shared VM |
| The seed disk of a running database is damaged | Seed disks are made only after a clean shutdown |
| `pkg/ui` uses too much memory | Measure in M0; the app can close while the daemon keeps running |

## Open questions

- **Name.** Other projects already use "Pulo", so check domains and trademarks before launch.
- **After v0.1.** Dockerfile builds, a Docker-compatible API, or local CI?
