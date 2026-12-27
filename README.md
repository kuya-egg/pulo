# Pulo

An island for every coding agent.

Pulo will give each AI agent on your Mac its own copy of a project, with its own code, databases, ports and URLs, and show you all of them in one window. You won't need Docker.

> **Status:** early experiments. Nothing here is ready to use yet. Read the [v0.1 spec](docs/spec.md) and the [results so far](spike/RESULTS.md).

![An early window showing three agents. agent-1's table was deleted, and a Reset button offers to bring the data back.](docs/images/window.png)

*An early experiment, showing real databases.*

## Planned for v0.1

- Run databases and other services straight from container images, on Pulo's own engine
- Restore a broken database with one command, without affecting other agents
- Show agents and people which ports are in use, and by what
- Stop everything an agent started once it's finished

Pulo is written in [Blood](https://github.com/anomalyco/blood), which is pre-alpha. Pulo's container engine will be new and unaudited, so it won't be suitable for untrusted images, real customer data or production.

## Development

Needs an Apple Silicon Mac with macOS 15 or later, and Blood 0.0.25.

```sh
blood check apps spike
blood test
```

Name the folders: a bare `blood check` also reports seven helpers in Blood's own `objc` package, which Pulo doesn't use ([known issue](https://github.com/anomalyco/blood/blob/v0.0.25/pkg/objc/README.md)).

Building the Linux side also needs [uv](https://docs.astral.sh/uv/) and Docker or a compatible engine. The Postgres test needs `psql`, `pgbench`, `jq` and Python 3. They are only used to build Pulo, never to run it.

```sh
guest/kernel/build.sh    # builds the Linux kernel, once
tools/empty-disk.sh      # makes an empty Linux disk, once
spike/boot/test.sh       # boots the kernel with our own program inside
spike/postgres/test.sh   # runs real Postgres and tries to break out of its container
spike/reset/demo.py      # three agents, one wrecked database, one half-second restore
spike/window/start.py    # the same three agents in a window
spike/daemon/test.py     # cleans up after agents, even when Pulo itself is killed
spike/mcp/with_daemon.py # an agent using Pulo's tools
```

## Licence

[MIT](LICENSE). The list of allowed system calls comes from Docker's default profile, under Apache-2.0. The Linux kernel is a separate work under GPL-2.0. This repository contains only its settings and build script.
