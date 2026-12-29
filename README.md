<img src="docs/images/icon.png" width="96" alt="">

# Pulo

An island for every coding agent.

An island is one agent's own copy of a project, with its own code, databases, ports and URLs, running on your Mac. Pulo gives each AI agent one and shows you all of them in one window. You won't need Docker.

![Recorded from the app, not sped up: an agent drops its table, the page says there is a problem, Reset Data is clicked, and 1.3 seconds later the island is ready again.](docs/images/demo.gif)

*A real recording at real speed. An agent dropped its table; one click brought back all 220,000 rows in 1.3 seconds. The two other islands kept running.*

> **Status:** in development. Everything works from the terminal and in the Mac app. There is no download yet. Read [how the engine works](docs/engine.md), the [v0.1 spec](docs/spec.md) and the [experiments behind it](spike/RESULTS.md).

## What it does

You describe your project once, in `pulo.yaml`. Then every agent gets its own:

```console
$ pulo new agent-1
Creating agent-1
  reserve                   0.1 s
  worktree                  0.1 s  ~/.pulo/worktrees/notes/agent-1
  copy                      0.0 s
  setup                     0.2 s
  seed                      0.0 s  already built
  disk                      0.0 s
  services                  1.1 s
  apps                      0.1 s
agent-1 is ready in 1.9 s
  http://localhost:41005
```

- **Its own code:** a Git worktree on a branch of its own.
- **Its own databases:** real container images in a small Linux VM, filled with your seed data. No Docker needed.
- **Its own ports:** Pulo picks free ones, and `pulo ports` shows who uses every port on your Mac.
- **Within bounds:** `pulo settings` sets how much memory and how many cores the VMs may use. An island that doesn't fit isn't started, and Pulo says what to stop. Apps run on your Mac itself, so they are measured but not limited.
- **One log:** `pulo logs agent-1 -f` follows its databases, apps and programs as one stream.
- **In view:** `pulo stats` shows the CPU and memory of each island's VM, databases, apps and programs.
- **A way back:** when an agent wrecks its database, `pulo reset agent-1` restores it in [a second or three](#how-fast-it-is). The other agents don't notice.
- **No leftovers:** 10 minutes after an agent leaves or crashes (`pulo settings` changes that), Pulo stops everything in its island. Code and data stay. `pulo rm agent-1` stops its programs and removes its VM, ports and folder. It refuses if that would lose work, and keeps the branch.

Commands from `pulo.yaml` only run after you've read and approved them with `pulo trust`.

## How fast it is

Measured with `tests/measure.py` on a Mac with an M4 Pro and macOS 27.3. Each island runs Postgres and Valkey; the times are the middle of five, with the fastest and slowest.

| Data in Postgres | First island, seeding included | Every next island | Reset |
| --- | --- | --- | --- |
| 108 MB | 5.6 s | 1.4 s (1.3 to 1.8) | 1.2 s (1.1 to 1.6) |
| 1 GB | 27.1 s | 1.5 s (1.3 to 2.0) | 2.7 s (2.4 to 2.9) |

The images were already downloaded, and the project had no setup command, whose time comes on top. A copied disk is read for the first time after a reset: counting every row of the 1 GB then took 7.7 seconds.

## Names for apps

Every app also has a name that stays the same: `http://web.agent-1.notes.localhost:7700`, in `pulo ls` and `pulo show`. A small proxy on `127.0.0.1` sends it to that island's app, WebSockets and streams included. It answers only names it knows, and says so on a plain page when an island is stopped or an app is down. It runs while the daemon does. If something else has port 7700, the direct addresses still work and `pulo doctor` says who has it; `PULO_PROXY_PORT` picks another port (0 turns names off). `${apps.*.url}` stays the direct address, because not every tool resolves `.localhost` names.

## Link islands

A front end that needs an API from another copy, often of another project, can be linked to it:

```sh
pulo connect web-fix shop-api/new-prices   # web-fix's apps now get API_URL
pulo disconnect web-fix API_URL
```

The variable replaces whatever `pulo.yaml` set under that name, and Pulo restarts `web-fix`'s apps. The other island isn't touched, and its databases stay its own.

## Run your CI here

```sh
pulo ci web-fix            # the GitHub workflows, on the code in web-fix as it is now
pulo ci                    # in an island's folder, or for the project's own
pulo ci ls
pulo ci logs 3 --job test
pulo ci stop 3
```

The jobs run with [act](https://github.com/nektos/act) in a throwaway Linux VM with its own Docker and no network card: your Mac connects for it and refuses everything on your network. Nothing is pushed, and there is no account or runner to register. You get a line for every step, the log of whatever failed, and exit code 0 only when every job passed. Runs go one at a time and go on if you close the terminal.

The first run prepares the machine (about 170 MB to download and 0.5 GB of disk; `pulo ci setup` does it ahead). After a run, when nothing is waiting, Pulo keeps a warm disk for the project with the runner images, images and actions its workflows name, never your code, secrets or caches. It takes some gigabytes; `pulo ci setup` says how much and `pulo ci setup --clear` removes it. On the sample workflows that took a run from 221 s to 72 s. Tools a step installs, such as with `setup-go`, are still downloaded each time.

A step that runs `docker run -v "$PWD:/x"` sees an empty folder here, unlike on GitHub. Use `docker cp` or `docker build` instead.

A job gets a secret only from `.pulo/ci-secrets` in your project, `NAME=value` lines, ignored by Git and with mode 600. Workflows run code, so they need `pulo trust` like other commands.

Linux jobs run, `ubuntu-latest` through Rosetta, and, as an **experiment**, `runs-on: macos-*` jobs in a throwaway macOS VM once `pulo ci setup --mac` has made its base. It says the size and time and asks first: it downloads about 26 GB, takes about an hour, needs about 60 GB free while it works and keeps about 35 GB, with a copy of this Mac's Xcode, after you agree to Xcode's licence. If it is interrupted, running it again goes on; `pulo ci setup --mac --clear` removes it. Each macOS job gets a fresh VM of 4 GB (`pulo settings set ci-mac-memory`) that reaches the internet and nothing else: not your Mac, not your network, even as administrator. In a run with a macOS job each job has a machine of its own, so artifacts (`upload-artifact`) go from job to job, but a workflow that reads `needs.*` outputs or results is refused. Every `macos-*` label means that one macOS and Xcode. A `runs-on` from a matrix works when the values are a plain list. Windows jobs are shown as unsupported. There is no GitHub behind them: `GITHUB_TOKEN` is empty, and caches last one run.

## Everyday upkeep

```sh
pulo restart agent-1        # every app; or one app or service: pulo restart agent-1 web
pulo seed                   # build the seed data again, for islands made from now on
pulo doctor                 # is Pulo itself fine, and what does this project lack
```

`pulo seed` never touches the data of islands you already have. `pulo doctor` also checks git, the daemon, the ports and the disk, and lists any VM, disk, folder or program under `~/.pulo` that Pulo has no record of, with the command that would remove it. It never removes anything itself. An app that ignores `$PORT` is told which flag its framework takes, and a port someone else has taken is reported with who has it.

## What a project lacks

```console
$ pulo doctor
pnpm 10 is missing (packageManager in package.json)
  brew install pnpm
```

`pulo doctor` reads the project's version files (`package.json`, `.nvmrc`, `.tool-versions`, `go.mod` and more) and says only what surely isn't met. `pulo doctor --fix` asks before running each command, with mise, asdf or Homebrew, as you and never with `sudo`. `pulo tools` lists what your Mac has: tools and versions, databases and containers. Pulo never updates or removes any of it.

## Look into its databases

Pulo reads each island's Postgres and Redis or Valkey itself: tables, rows and keys, with nothing to install and no passwords to copy.

```sh
pulo db                                      # every island's databases
pulo db schema agent-1/db
pulo db query agent-1/db "select * from users limit 5"
pulo db query agent-1/cache "GET session:1"
pulo db query agent-1/db "delete from users where id = 3" --write
echo "$DATABASE_URL" | pulo db add old-shop  # another database on this Mac
```

It only reads unless you say `--write`, and the database enforces that. Agents get `db_schema` and `db_query` for their own island. Saved connections are to this Mac only; their passwords are kept in Pulo's folder and never shown again. See [the API](docs/api.md#databases).

## Kubernetes, when a project needs it

One small Kubernetes (K3s) runs in a VM of its own, off until you use it. No Docker, no cloud.

```sh
pulo k8s apply deploy.yaml agent-1   # starts it the first time (downloads about 250 MB)
pulo k8s pods agent-1
pulo k8s logs deploy/web agent-1
pulo ports                           # where its services are, on 127.0.0.1
pulo k8s status
```

- Each island has a namespace of its own. Its apps and programs get `KUBECONFIG` (from their next start) with credentials that reach that namespace and nothing else, so `kubectl` works there if you have it. In an island's folder the commands mean that island.
- Islands can't reach each other over the network. A pod gets 256 MB of memory unless it asks for more; an island gets 1 GB and 20 pods in all. Images made only for x86-64 don't run.
- It takes 2 GB of the memory you allow Pulo, and stops when nothing has used it for your idle time, unless you started it with `pulo k8s start`. It never starts by itself at login. Data survives.
- Removing an island removes its namespace, also while the cluster is off. `pulo k8s reset` empties an island's namespace or everything; `pulo k8s rm` removes the cluster.
- If its disk fills, the island taking the most is named, and at 90% its pods are paused until it is reset or removed, so the others go on.
- `~/.kube/config` is never changed. `pulo k8s kubeconfig` prints one for you.

## The app

![The Pulo window: an agent's app and two databases, each with its address, CPU and memory.](docs/images/app.png)

One window for every agent. **Home** says whether everything is fine and what needs you. Add a project, approve its commands, make an island, open its app by its name, copy a connection string, see its logs and what it uses, and reset, restart, stop or remove it. Press ⌘K to go anywhere or run anything. **This Mac** lists every port in use and who holds it, your tools, databases and containers, and installs what a project lacks once you have seen the command. **CI** (⌘3), **Kubernetes** (⌘4) and **Databases** (⌘5) have a page each. The window follows whatever agents and the terminal do.

**Map** (⌘2) shows what runs on each island and how islands connect, each in a colour of its own. Click a node or an island for its details, drag an app onto another island's app to link them, click a link's name to take it away, and drag an island to where you want it. The arrow keys walk it too, and VoiceOver reads it as a list.

![The map: three islands, each with its app and databases. One island's app is linked to another's.](docs/images/map.png)

**Databases** (⌘5) shows the tables and rows of every island's Postgres and the keys of its Redis or Valkey: sort, filter, see a table's structure, and click a cell to see its whole value and copy it. **Query** runs SQL (or one Redis command) with ⌘↩, can be stopped, and keeps the queries of the session. It only reads until you turn on **Allow Changes**, which shows plainly and goes off with another database; then you can change cells, add and delete rows of tables with a primary key, and save or discard it all together. A database on this Mac can be added by pasting its address, or from This Mac.

![The Databases page: the first rows of a real table of notes, read only.](docs/images/databases.png)

When something is wrong, it says what, and offers what usually helps:

![An agent deleted its table. The app's page says so and has a Reset Data button.](docs/images/app-problem.png)

It's dark, works from the keyboard, and only fades if you've turned on Reduce Motion. It only talks to Pulo's daemon: closing or quitting it stops nothing.

```sh
tools/build-app.sh       # builds dist/Pulo.app
open dist/Pulo.app
```

## Connect your agents

```sh
pulo init
```

This writes a starter `pulo.yaml` and adds Pulo to your agents' settings: Claude Code, and Cursor and Codex when the project has a `.cursor` or `.codex` folder. It shows every change before making it. Commit the files, because a new island only holds what is committed.

Agents start `pulo` by name, so it must be on your `PATH`. `pulo init` prints the command to link it when it isn't.

Then ask for something like *"make an island called fix-login and fix the login bug there"*. Through Pulo, an agent can:

- make its own island, start it, and reset its data
- see every port on your Mac and who uses it, and reserve a free one
- start and stop programs, restart apps and databases, and read their logs
- link its island to another island's app, and remove the link
- run the project's GitHub workflows on its own code, and read what failed
- apply to, read and empty its island's own Kubernetes namespace
- look at its island's database tables and keys, and query them, writing only when it says so

It can see which programs are missing, but not install them. It can't remove an island, reset code, approve commands, or touch another agent's island or yours. These limits apply to Pulo's tools: an agent still runs as you and can do anything your terminal can.

## Bring a Compose file, and take one to a server

```sh
pulo import compose.yaml              # writes pulo.yaml, once
pulo export compose --ci github       # writes deploy/compose.yaml, .env.example and test.sh
```

Import lists what it couldn't convert, by line. Services with an image stay containers. Ones with `build:` become apps with a `run` command for you to fill in. A database's password becomes `${secret.NAME}`. Other secrets, such as keys of outside services, stay out of `pulo.yaml`; keep them in `.env.local`. It never replaces your `pulo.yaml` without showing the difference first.

Export writes a hardened Compose file with pinned images and no passwords, and a script that starts it and checks it. Building your apps' images, HTTPS, backups and migrations stay your job. See [the spec](docs/spec.md#deploying-with-compose).

## Try it

[Build Pulo](#development), then follow the [demo app](examples/demo-app/README.md): a small Node app with Postgres, Valkey and 100 MB of data.

You can also run containers without a project:

```console
$ export POSTGRES_PASSWORD=trial
$ pulo box run shop db=postgres:18-alpine cache=valkey/valkey:8-alpine -e db.POSTGRES_PASSWORD
BOX   SERVICE  STATUS  ADDRESS
shop  db       ready   127.0.0.1:41000 -> 5432
shop  cache    ready   127.0.0.1:41001 -> 6379
```

Run `pulo` to see every command.

## Good to know

- Your apps run on your Mac as you, not in the VM. Only databases and other services do.
- Pulo stops an island by itself only after an agent has been in it and left. To keep one running anyway, use `pulo start agent-1`; `pulo stop agent-1` ends that.
- Stopping or removing an island also stops any program that holds a port from inside its folder, even one you started there yourself.
- `pulo reset agent-1 --code` puts the files back too. It first saves them as a commit under `refs/pulo/backup/agent-1/`.
- After your Mac restarts, bring an island back with `pulo start agent-1`.

## Still to come for v0.1

- A signed download

Pulo is written in [Blood](https://github.com/anomalyco/blood), which is pre-alpha. Pulo's container engine is new and unaudited, so it isn't suitable for untrusted images, real customer data or production.

## Development

Needs an Apple Silicon Mac with macOS 15 or later, and Blood 0.0.25.

```sh
blood check apps packages spike
blood test
```

Name the folders: a bare `blood check` also reports seven helpers in Blood's own `objc` package, which Pulo doesn't use ([known issue](https://github.com/anomalyco/blood/blob/v0.0.25/pkg/objc/README.md)).

Building the app needs Xcode, for its icon. Building the Linux side also needs [uv](https://docs.astral.sh/uv/) and Docker or a compatible engine. The tests need Python 3 and `psql`; the older experiments also need `pgbench` and `jq`. They are only used to build Pulo, never to run it.

```sh
guest/kernel/build.sh    # builds the Linux kernel, once
spike/ci-linux/kernel.sh # builds the kernel of CI jobs, once
tools/empty-disk.sh      # makes an empty Linux disk, once
tools/build.sh           # builds dist/pulo
tools/build-app.sh       # builds dist/Pulo.app, with dist/pulo inside

tests/workspaces.py      # the demo: three agents, one wrecked database, one reset
tests/agents.py          # agents that crash, come back and leave (--claude uses Claude Code)
tests/app.py             # the app, worked through its own buttons, from first launch to a crash
tests/commands.py        # what the commands say, with a pretend daemon
tests/measure.py         # how long making and resetting an island takes
tools/demo.py            # records this page's pictures from a real run
tests/compose.py         # Compose import and export, hostile files included
tests/ci.py              # `pulo ci` and the daemon's runs, with real VMs
packages/ci/test.py      # a CI job's VM, its setup and the sample workflows
tests/mcp.py             # the agents' tools, with a pretend daemon
packages/daemon/test.py  # keeps your work safe, even when Pulo is killed (add "vm" for real VMs)
tests/pulo.py            # `pulo box`, from run to rm
tests/guest.py           # hostile and unlucky services
tests/images.py          # nine popular images (add --pull the first time)
packages/engine/test.py  # the engine against a pretend VM
packages/image/test.sh   # downloads and checks images
```

The experiments that came first still run:

```sh
spike/boot/test.sh       # boots the kernel with our own program inside
spike/postgres/test.sh   # runs real Postgres and tries to break out of its container
spike/reset/demo.py      # three agents, one wrecked database, one half-second restore
spike/window/start.py    # the same three agents in a window
spike/daemon/test.py     # cleans up after agents, even when Pulo itself is killed
spike/mcp/with_daemon.py # an agent using Pulo's tools
```

## Licence

[MIT](LICENSE). The list of allowed system calls comes from Docker's default profile, under Apache-2.0. The Linux kernel is a separate work under GPL-2.0. This repository contains only its settings and build script; every release comes with its complete source. The licences of everything in the app are in [licenses](licenses/README.md).
