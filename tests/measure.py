#!/usr/bin/env python3
"""How long making and resetting an island takes, with Postgres and Valkey and so many MB of data.

measure.py [MB...]   100 and 1000 unless given. Build first: tools/build.sh. Needs psql and the
images in ~/.cache/pulo/test-images (tests/pulo.py gets them). Uses ports 52000-52999. Close what
keeps the Mac busy first. Each time is that of the whole command, until the island is ready. After it every
row is counted, which reads all the data from the disk for the first time."""
import json
import os
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
PULO = os.path.abspath(os.environ.get("PULO_BIN", os.path.join(ROOT, "dist", "pulo")))
CACHE = os.path.join(os.path.expanduser("~"), ".cache", "pulo", "test-images")
TIMES = 5
ROW_BYTES = 1192  # seven of our rows fill a page of 8 KB, and each has a line in the index
W = os.path.realpath(tempfile.mkdtemp(prefix="pulo-m.", dir="/tmp"))
ENV = dict(os.environ, PULO_HOME=W + "/home", PULO_FIRST_PORT="52000", PULO_PROXY_PORT="0")
ENV.pop("PULO_LIB", None)

MANIFEST = """version: 1
name: measure
services:
  db:
    image: postgres:18-alpine
    port: 5432
    env:
      POSTGRES_PASSWORD: ${secret.db}
    ready: pg_isready -U postgres
  cache:
    image: valkey/valkey:8-alpine
    port: 6379
env:
  DATABASE_URL: postgres://postgres:${secret.db}@${services.db.address}/postgres
seed:
  run: [psql "$DATABASE_URL" -qv ON_ERROR_STOP=1 -f seed.sql]
  inputs: [seed.sql]
"""


def run(*args, cwd, timeout=600):
    done = subprocess.run(args, cwd=cwd, env=ENV, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout)
    assert done.returncode == 0, "%s: exit %d\n%s%s" % (" ".join(args), done.returncode, done.stdout, done.stderr)
    return done.stdout


def measure(mb):
    rows = mb * 1_000_000 // ROW_BYTES
    repo = "%s/%d" % (W, mb)
    os.mkdir(repo)
    pulo = lambda *args: run(PULO, *args, cwd=repo)
    with open(repo + "/pulo.yaml", "w") as f:
        f.write(MANIFEST.replace("name: measure", "name: measure-%d" % mb))
    with open(repo + "/seed.sql", "w") as f:
        # Text Postgres can't shrink, so the data is as large as it says.
        f.write("create table things (id int primary key, body text);\n"
                "insert into things select g, (select string_agg(md5(g::text || i), '') from generate_series(1, 32) i) from generate_series(1, %d) g;\n" % rows)
    for command in (["init", "-q", "-b", "main"], ["add", "-A"], ["-c", "user.name=m", "-c", "user.email=m@localhost", "commit", "-qm", "x"]):
        run("git", *command, cwd=repo)
    pulo("trust", "--yes")

    def seconds(work):
        start = time.perf_counter()
        work()
        return time.perf_counter() - start

    def sql(name, statement):
        env = dict(line.split("=", 1) for line in pulo("env", name).splitlines() if "=" in line)
        return run("psql", env["DATABASE_URL"], "-qAtXc", statement, cwd=repo).strip()

    def whole(name):
        assert sql(name, "select count(*) from things") == str(rows), "rows are missing"

    try:
        first = seconds(lambda: pulo("new", "agent-1"))
        whole("agent-1")
        size = int(sql("agent-1", "select pg_database_size('postgres')")) / 1e6
        creates, resets, reads = [], [], []
        for _ in range(TIMES):
            creates.append(seconds(lambda: pulo("new", "agent-2")))
            whole("agent-2")
            pulo("rm", "agent-2", "--force", "--yes")
            run("git", "branch", "-qD", "pulo/agent-2", cwd=repo)
        for _ in range(TIMES):
            sql("agent-1", "drop table things")
            resets.append(seconds(lambda: pulo("reset", "agent-1")))
            reads.append(seconds(lambda: whole("agent-1")))
    finally:
        for name in ("agent-1", "agent-2"):
            subprocess.run([PULO, "rm", name, "--force", "--yes"], cwd=repo, env=ENV, stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
    say = lambda times: "%.1f s (%.1f to %.1f)" % (statistics.median(times), min(times), max(times))
    print("| %.0f MB | %.1f s | %s | %s | %s |" % (size, first, say(creates), say(resets), say(reads)), flush=True)


chip = subprocess.run(["/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True, text=True).stdout.strip()
print("%s, macOS %s, load %.1f, median of %d (lowest to highest)\n" % (chip, platform.mac_ver()[0], os.getloadavg()[0], TIMES))
print("| Data | First island, seed included | Next island | Reset | Then counting every row |\n| --- | --- | --- | --- | --- |", flush=True)
try:
    assert os.path.isdir(CACHE), CACHE + " is missing; tests/pulo.py fills it"
    os.mkdir(W + "/home", 0o700)
    os.symlink(CACHE, W + "/home/images")
    for mb in [int(a) for a in sys.argv[1:]] or [100, 1000]:
        measure(mb)
finally:
    subprocess.run([PULO, "daemon", "stop"], env=ENV, capture_output=True, timeout=30)
    subprocess.run(["/usr/bin/pkill", "-9", "-f", W], capture_output=True)
    shutil.rmtree(W, ignore_errors=True)
