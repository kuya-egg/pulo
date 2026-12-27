#!/usr/bin/env python3
"""M0 check 5: three agents, one wrecked database, one restore. Also measures memory for check 6.

Fails if anything it says isn't true. Needs psql and pgbench, and what spike/postgres/build.sh needs.
"""
import os, re, shutil, subprocess, sys, tempfile, threading, time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "../.."))
CACHE = os.environ.get("PULO_CACHE", os.path.expanduser("~/.cache/pulo"))
RESETS = 5
W = tempfile.mkdtemp(prefix="pulo-reset.", dir="/tmp")
ENV = dict(os.environ, PGPASSWORD="trial", PGUSER="postgres", PGHOST="127.0.0.1", PGDATABASE="postgres", PGCONNECT_TIMEOUT="2")
running = {}


def say(text):
    print(text, flush=True)


def check(ok, what):
    if not ok:
        raise SystemExit(f"FAIL: {what}")


def psql(port, sql):
    return subprocess.run(["psql", "-qAtX", "-v", "ON_ERROR_STOP=1", "-p", str(port), "-c", sql], env=ENV, capture_output=True, text=True, timeout=30)


def value(port, sql):
    r = psql(port, sql)
    check(r.returncode == 0, f"port {port}: {r.stderr.strip()}")
    return r.stdout.strip()


def copy_disk(source, target):
    """An APFS clone, put in place by a rename so there is never half a disk."""
    subprocess.run(["cp", "-c", source, target + ".part"], check=True)
    os.chmod(target + ".part", 0o600)
    os.rename(target + ".part", target)


def vm_processes():
    out = subprocess.run(["pgrep", "-f", "com.apple.Virtualization.VirtualMachine"], capture_output=True, text=True).stdout
    return set(map(int, out.split()))


class Agent:
    def __init__(self, name, port):
        self.name, self.port, self.disk = name, port, f"{W}/{name}.disk"

    def start(self):
        log = open(f"{W}/{self.name}.log", "ab")
        self.out = open(f"{W}/{self.name}.out", "wb")
        self.proc = subprocess.Popen(
            [f"{W}/run_host", f"{CACHE}/kernel/Image", f"{W}/init.cpio", f"{W}/pg.bundle", self.disk, str(self.port), "5432", "POSTGRES_PASSWORD=trial"],
            stdin=subprocess.PIPE, stdout=self.out, stderr=log)
        running[self.name] = self
        end = time.time() + 20
        while time.time() < end:
            check(self.proc.poll() is None, f"{self.name} stopped: {open(self.out.name).read()}")
            if psql(self.port, "select 1").returncode == 0:
                return
            time.sleep(0.01)
        check(False, f"{self.name} did not start")

    def stop(self):
        self.proc.stdin.close()
        check(self.proc.wait(15) == 0, f"{self.name} did not stop cleanly")
        del running[self.name]

    def reset(self):
        # Its data is about to be thrown away, so there's nothing to shut down gently.
        self.proc.kill()
        self.proc.wait()
        copy_disk(SEED, self.disk)
        self.start()


class Load:
    """Constant queries that note every failure and the longest wait."""

    def __init__(self, agent, *options):
        self.agent, self.prefix = agent, f"{W}/{agent.name}-load"
        self.proc = subprocess.Popen(
            ["pgbench", "-n", "-S", "-c", "4", "-T", "300", "-l", "--log-prefix", self.prefix, "-p", str(agent.port), *options],
            env=ENV, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def finish(self):
        check(self.proc.poll() is None, f"{self.agent.name}'s queries were interrupted")
        self.proc.send_signal(2)
        _, err = self.proc.communicate(timeout=10)
        check("aborted" not in err and "error" not in err.lower(), f"{self.agent.name}: {err}")
        waits = [int(line.split()[2]) for f in os.listdir(W) if f.startswith(os.path.basename(self.prefix)) for line in open(f"{W}/{f}") if len(line.split()) >= 6]
        check(waits, f"{self.agent.name} answered nothing")
        return len(waits), max(waits) / 1000


def footprint(pid):
    out = subprocess.run(["footprint", "-p", str(pid)], capture_output=True, text=True).stdout
    m = re.search(r"Footprint: ([\d.]+) (KB|MB|GB)", out)
    return float(m[1]) * {"KB": 1 / 1024, "MB": 1, "GB": 1024}[m[2]] if m else None


def memory(when, pids):
    sizes = [footprint(p) for p in sorted(pids)]
    check(all(sizes), "could not measure memory")
    ours = [footprint(a.proc.pid) for a in running.values()]
    check(all(ours), "could not measure memory")
    say(f"  memory {when}: " + ", ".join(f"{s:.0f} MB" for s in sizes) + f", plus {max(ours):.0f} MB each for Pulo itself")


SEED = f"{W}/seed.disk"
SAME = "select count(*) || ' ' || sum(abalance::bigint + aid) from pgbench_accounts"


def main():
    subprocess.run([f"{ROOT}/spike/postgres/build.sh", W], check=True, stdout=subprocess.DEVNULL)
    subprocess.run([f"{W}/image_pull", "postgres:18-alpine", f"{W}/pg.bundle"], check=True)

    say("Making the seed database once")
    copy_disk(f"{CACHE}/empty.ext4", SEED)
    seed = Agent("seed", 41980)
    seed.start()
    subprocess.run(["pgbench", "-i", "-q", "-s", "7", "-p", "41980"], env=ENV, check=True, capture_output=True)
    size, want = value(41980, "select pg_size_pretty(pg_database_size('postgres'))"), value(41980, SAME)
    seed.stop()
    os.chmod(SEED, 0o400)
    before = os.stat(SEED)
    say(f"  {size}, 700,000 rows")

    old = vm_processes()
    agents = [Agent(f"agent-{i}", 41980 + i) for i in (1, 2, 3)]
    begin = time.time()
    for a in agents:
        copy_disk(SEED, a.disk)
    say(f"Three copies of its disk: {(time.time() - begin) * 1000:.0f} ms")
    begin = time.time()
    threads = [threading.Thread(target=a.start) for a in agents]
    [t.start() for t in threads]
    [t.join() for t in threads]
    check(len(running) == 3, "not every agent started")
    say(f"Three agents running, each with its own database: {time.time() - begin:.2f} s")
    one, two, three = agents
    pids = vm_processes() - old
    check(len(pids) == 3, f"expected 3 VMs, found {len(pids)}")
    time.sleep(3)
    memory("when idle", pids)

    # agent-2 keeps its connections open; agent-3 opens a new one for every query.
    loads = [Load(two), Load(three, "-C")]
    time.sleep(1)

    value(one.port, "create table only_mine (x int)")
    check(psql(two.port, "select * from only_mine").returncode != 0, "agent-2 can see agent-1's table")
    # Someone is in the middle of a transaction when it all goes wrong.
    open_tx = subprocess.Popen(["psql", "-qAtX", "-p", str(one.port), "-c", "begin; update pgbench_tellers set tbalance = 1; select pg_sleep(60)"], env=ENV, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    value(one.port, "drop table pgbench_accounts, pgbench_history, only_mine")
    broken = psql(one.port, SAME)
    check(broken.returncode != 0, "agent-1's data is still there")
    say("agent-1 drops its tables")
    say("  " + broken.stderr.strip().splitlines()[0])

    times = []
    for i in range(RESETS):
        begin = time.time()
        one.reset()
        times.append(time.time() - begin)
        check(value(one.port, SAME) == want, "the restored data is different")
        value(one.port, "drop table pgbench_accounts")
        if i == 0:
            say(f"agent-1 is reset: all 700,000 rows back in {times[0]:.2f} s")
            open_tx.wait(5)
    say(f"  {RESETS} resets in a row: " + ", ".join(f"{t:.2f} s" for t in times))

    say("Meanwhile, during every reset")
    for load, how in zip(loads, ("on open connections", "on a new connection each")):
        count, longest = load.finish()
        say(f"  {load.agent.name} answered {count:,} queries {how}: 0 failed, longest wait {longest:.0f} ms")
        check(value(load.agent.port, SAME) == want, f"{load.agent.name}'s data changed")
    memory("after the work", vm_processes() - old)

    for a in agents:
        a.stop()
    after = os.stat(SEED)
    check((before.st_mtime_ns, before.st_size) == (after.st_mtime_ns, after.st_size), "the seed disk was changed")
    time.sleep(0.5)
    check(not vm_processes() - old, "a VM was left running")
    for a in agents:
        check(subprocess.run(["lsof", "-nP", f"-iTCP:{a.port}", "-sTCP:LISTEN"], capture_output=True).returncode != 0, f"port {a.port} is still open")
    say("Everything stopped: no VMs or open ports left behind")


try:
    main()
finally:
    for a in list(running.values()):
        a.proc.kill()
    subprocess.run(["pkill", "-f", f"--log-prefix {W}"], capture_output=True)
    if os.environ.get("KEEP"):
        print("logs:", W)
    else:
        shutil.rmtree(W, ignore_errors=True)
