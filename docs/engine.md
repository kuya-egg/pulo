# The engine

How containers run in Pulo, both in workspaces and with `pulo box`; what that has been tested with; and what it can't do yet.

## How it works

1. `pulo` downloads the images, checks every byte against its SHA-256, and keeps each as one file.
2. It makes the box: a folder with its settings, logs and a disk. The disk is an instant copy of an empty one.
3. It starts an engine process, which runs one VM and stays after the command ends.
4. In the VM, our own first program (`apps/guest`) unpacks the images and starts each service in a container of its own.
5. The engine listens on `127.0.0.1` and carries connections into the VM. The VM has no network card, so there is no other way in or out.

`apps/cli` is the command, `packages/boxes` makes and removes boxes, `packages/engine` runs one, `packages/image` downloads images, `packages/vz` talks to Apple's Virtualization framework, and `apps/guest` runs inside the VM.

## What a box uses

The engine answers `stats` on `engine.sock` by asking the guest, which reads each service's control group: CPU time, and memory without the file cache Linux would give up first. The daemon adds what the VM costs the Mac, which is the physical footprint of the process macOS runs it in. See [the daemon's API](api.md#stats).

## Tested images

Each one starts, answers a real request, stops, and starts again. Times are from `pulo box run` until the answer, with three images running at a time on one Mac.

| Image | First time | Again |
| --- | --- | --- |
| `nats:2-alpine` | 0.8 s | 0.3 s |
| `nginx:alpine` | 1.0 s | 0.5 s |
| `redis:8-alpine` | 1.1 s | 0.5 s |
| `axllent/mailpit` | 0.7 s | 0.6 s |
| `mongo:8.0` | 4.5 s | 0.9 s |
| `rabbitmq:4-management-alpine` | 4.2 s | 2.5 s |
| `elasticsearch:9.2.0` | 15.6 s | 9.9 s |
| `mariadb:11.4` | 17.1 s | 1.3 s |
| `mysql:8.4` | 28.5 s | 3.4 s |

`postgres:18-alpine` and `valkey/valkey:8-alpine` are tested together in one box, which is ready in about 2 s the first time.

MinIO isn't in the list: neither Docker Hub nor Quay let us download its image without a login.

## Memory

A box with Postgres and Valkey, a few seconds after it's ready and doing nothing:

| | Memory |
| --- | --- |
| New box | 371 MB |
| The same box, started again | 178 MB |
| Pulo's own process for it | 23 MB |

A new box uses more because it has just unpacked its images. A Mac can't take back memory a VM has used until the VM stops.

## What keeps services apart

- Boxes can't reach each other, the Mac or the internet.
- Each service has its own users, processes, files, network address, memory limit and process limit, and only the system calls Docker allows by default.
- An image can't use links to reach another service's files. An earlier version allowed that; a review found it, and `tests/guest.py` now tries it every time.
- A service that fills the disk, uses up its memory or starts too many processes doesn't stop the others in its box.
- Text from a VM or a registry can't control your terminal.

Two AI reviews of this code found 20 problems. All but one are fixed; the last is the first in the list below. No person has audited it.

## Known limits

- A registry can send a download to a public name that leads to a private address. Pulo refuses private addresses only when they're written as numbers.
- With `pulo box`, "ready" means a port is open, and Postgres may refuse questions for a moment longer. In `pulo.yaml`, a `ready` command such as `pg_isready` settles that.
- Services that exit aren't started again.
- Only public images, and only their arm64 version. Only TCP ports.
- Services have no internet access, so one that downloads something when it starts won't work.
- A box carries up to 100 connections at once over all its services; more wait their turn. Apple's VM process crashes with about 250 open, so this isn't a setting.
- With far too little memory, some programs get very slow instead of being stopped.
- Stopping gives services 10 seconds, then they are killed.
- Nothing starts boxes again after the Mac restarts.
- Old images are never deleted from `~/.pulo/images`.
- A box's disk can grow to 64 GB, and doesn't shrink until the box is removed.
