#!/usr/bin/env python3
"""Drives the real `pulo` from end to end. Build it first: tools/build.sh.

Needs psql, and the network the first time. Uses ports 42000-43999 and keeps downloaded images in
~/.cache/pulo/test-images, so later runs don't download. PULO_BIN names another binary."""
import concurrent.futures
import glob
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
PULO = os.path.abspath(os.environ.get("PULO_BIN", os.path.join(ROOT, "dist", "pulo")))
CACHE = os.path.join(os.path.expanduser("~"), ".cache", "pulo", "test-images")
POSTGRES = "postgres:18-alpine"
VALKEY = "valkey/valkey:8-alpine"
MYSQL = "mysql:8.4"
PASSWORD = ["-e", "db.POSTGRES_PASSWORD=trial"]

homes = []


class Home:
    """A PULO_HOME of its own, with its own port range."""

    def __init__(self, first_port):
        self.dir = tempfile.mkdtemp(prefix="pulo-t.", dir="/tmp")
        homes.append(self)
        os.symlink(CACHE, os.path.join(self.dir, "images"))
        self.env = dict(os.environ, PULO_HOME=self.dir, PULO_FIRST_PORT=str(first_port))
        self.env.pop("PULO_LIB", None)

    def run(self, *args, code=0, **env):
        done = subprocess.run([PULO, *args], env=dict(self.env, **env), capture_output=True, text=True, timeout=30)
        assert done.returncode == code, "pulo %s: exit %d, wanted %d\n%s%s" % (
            " ".join(args), done.returncode, code, done.stdout, done.stderr)
        return done

    def box(self, name):
        return os.path.join(self.dir, "boxes", name)

    def services(self, name="demo"):
        boxes = json.loads(self.run("ps", "--json").stdout)["boxes"]
        found = [b for b in boxes if b["name"] == name]
        assert found, boxes
        return {s["name"]: s for s in found[0]["services"]}

    def close(self):
        # Only processes that name this folder are ours.
        for pid in engines(self.dir):
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        shutil.rmtree(self.dir, ignore_errors=True)


def engines(folder):
    found = subprocess.run(["pgrep", "-f", "pulo engine %s" % folder], capture_output=True, text=True)
    return [int(p) for p in found.stdout.split()]


def holders(path):
    """Every process with the file open: for a box's disk, its engine's VM."""
    found = subprocess.run(["/usr/sbin/lsof", "-t", path], capture_output=True, text=True)
    return [int(p) for p in found.stdout.split()]


def running(pid):
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False


def until(what, check):
    end = time.time() + 5
    while not check():
        assert time.time() < end, "still waiting for " + what
        time.sleep(0.05)


def open_port(port):
    try:
        socket.create_connection(("127.0.0.1", port), 1).close()
        return True
    except OSError:
        return False


def psql(port, *statements):
    args = ["psql", "-h", "127.0.0.1", "-p", str(port), "-U", "postgres", "-qAtX", "-v", "ON_ERROR_STOP=1"]
    for s in statements:
        args += ["-c", s]
    end = time.time() + 10
    while True:
        done = subprocess.run(args, env=dict(os.environ, PGPASSWORD="trial", PGCONNECT_TIMEOUT="5"),
                              capture_output=True, text=True, timeout=20)
        # "ready" means the port is open; Postgres opens it a moment before it can answer.
        busy = "not yet accepting connections" in done.stderr or "is starting up" in done.stderr
        if not busy or time.time() > end:
            assert done.returncode == 0, done.stderr
            return done.stdout
        time.sleep(0.1)


def valkey(port, command):
    with socket.create_connection(("127.0.0.1", port), 5) as s:
        s.sendall((command + "\r\nQUIT\r\n").encode())
        said = b""
        while True:
            part = s.recv(4096)
            if not part:
                return said.decode()
            said += part


def lifecycle():
    h = Home(42000)
    out = json.loads(h.run("run", "demo", "db=" + POSTGRES, VALKEY, *PASSWORD, "--json").stdout)
    assert out["status"] == "running", out
    assert [(s["name"], s["status"]) for s in out["services"]] == [("db", "ready"), ("valkey", "ready")], out
    db, cache = (s["ports"][0]["host"] for s in out["services"])
    assert (db, cache) == (42000, 42001), out

    assert psql(db, "create table kept(x text)", "insert into kept values ('still here')", "select x from kept") == "still here\n"
    assert "+OK" in valkey(cache, "SET greeting hello\r\nSAVE")
    assert "hello" in valkey(cache, "GET greeting")
    # From inside the postgres container, the other service is known by its name.
    by_name = psql(db, "create temp table said(x text)",
                   "copy said from program 'printf \"GET greeting\\r\\nQUIT\\r\\n\" | nc valkey 6379'",
                   "select x from said")
    assert "hello" in by_name, by_name

    table = h.run("ps").stdout.splitlines()
    assert table[0].split() == ["BOX", "SERVICE", "STATUS", "ADDRESS"], table
    assert table[1].split() == ["demo", "db", "ready", "127.0.0.1:42000", "->", "5432"], table
    assert h.services()["valkey"]["ports"] == [{"container": 6379, "host": 42001, "open": True}]

    assert "ready to accept connections" in h.run("logs", "demo", "db").stdout
    both = h.run("logs", "demo").stdout
    assert "db | " in both and "valkey | " in both, both

    h.run("stop", "demo")
    assert not engines(h.dir) and not open_port(db) and not open_port(cache)
    assert {s["status"] for s in h.services().values()} == {"stopped"}
    assert "already stopped" in h.run("stop", "demo").stdout

    with socket.socket() as other:
        other.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        other.bind(("127.0.0.1", db))
        other.listen()
        refused = h.run("start", "demo", code=1).stderr
        assert "port %d is already in use" % db in refused, refused

    h.run("start", "demo")
    assert h.services()["db"]["ports"][0]["host"] == db
    assert psql(db, "select x from kept") == "still here\n"
    # This Valkey image declares no volume: what a service writes anywhere is kept.
    assert "hello" in valkey(cache, "GET greeting")

    pids = engines(h.dir)
    assert len(pids) == 1, pids
    os.kill(pids[0], signal.SIGKILL)
    until("the killed engine", lambda: not engines(h.dir))
    assert {s["status"] for s in h.services().values()} == {"stopped"}
    h.run("start", "demo")
    assert [s["ports"][0]["host"] for s in h.services().values()] == [db, cache]
    assert psql(db, "select x from kept") == "still here\n"

    ours = engines(h.dir) + holders(os.path.join(h.box("demo"), "disk"))
    assert len(ours) >= 2, "expected an engine and a VM: %s" % ours
    h.run("rm", "demo")
    until("the VM and engine to go", lambda: not any(running(p) for p in ours))
    assert not open_port(db) and not open_port(cache)
    assert os.listdir(os.path.join(h.dir, "boxes")) == [".lock"]
    assert "No boxes" in h.run("ps").stdout


def exits():
    h = Home(42100)
    failed = h.run("run", "demo", POSTGRES, code=1)
    assert "service postgres exited with code 1" in failed.stderr, failed.stderr
    assert "POSTGRES_PASSWORD" in failed.stderr, failed.stderr
    assert h.services()["postgres"]["status"] == "exited"
    assert "exited (1)" in h.run("ps").stdout
    assert "POSTGRES_PASSWORD" in h.run("logs", "demo").stdout
    again = h.run("run", "demo", POSTGRES, code=1)
    assert "already exists" in again.stderr, again.stderr
    h.run("rm", "demo")


def no_memory():
    h = Home(42200)
    # MySQL sets aside far more than this at once. Postgres would only get slower and slower.
    failed = h.run("run", "demo", MYSQL, "-e", "MYSQL_ROOT_PASSWORD=trial", "-m", "100m", "--json", code=1)
    assert "exited with code 137" in failed.stderr and "-m mysql=200m" in failed.stderr, failed.stderr
    assert json.loads(failed.stdout)["services"][0]["code"] == 137, failed.stdout
    h.run("rm", "demo")


def refusals():
    h = Home(42300)
    assert "pulo run BOX" in h.run().stdout
    for args in [("run", "Demo", POSTGRES), ("run", "../demo", POSTGRES), ("run", "a" * 32, POSTGRES),
                 ("run", "demo", "Db=" + POSTGRES), ("run", "demo"), ("stop", ".."), ("rm",), ("frob",)]:
        said = h.run(*args, code=2).stderr
        assert said.startswith("error: "), said
    assert "there is no box called demo" in h.run("start", "demo", code=1).stderr
    lost = h.run("run", "demo", POSTGRES, code=3, PULO_LIB=h.dir).stderr
    assert "is missing" in lost and "PULO_LIB" in lost, lost
    unknown = h.run("run", "demo", "pulo-test/there-is-no-such-image:1", code=1).stderr
    assert unknown.startswith("error: ") and "there-is-no-such-image" in unknown, unknown
    assert "No boxes" in h.run("ps").stdout


def range_full():
    h = Home(43000)
    # Another box that has every port of the range, without having to run anything.
    other = h.box("other")
    os.makedirs(other)
    service = {"name": "a", "image": "a", "digest": "sha256:" + "0" * 64, "env": [], "memory_mb": 32, "command": [],
               "ports": [{"container": 1, "host": p} for p in range(43000, 44000)]}
    with open(os.path.join(other, "box.json"), "w") as f:
        json.dump({"name": "other", "cpus": 2, "memory_mb": 2048, "services": [service]}, f)
    full = h.run("run", "demo", POSTGRES, code=1).stderr
    assert "no free port from 43000 on" in full, full
    assert not os.path.exists(h.box("demo"))


def together(h, *commands):
    """Runs commands at the same moment. Returns [(exit code, what it said)]."""
    started = [subprocess.Popen([PULO, *c], env=h.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True) for c in commands]
    return [(p.communicate(timeout=30)[0], p.returncode)[::-1] for p in started]


def at_once():
    """Commands that get in each other's way never leave a box half there, or a VM without one."""
    h = Home(42400)
    h.run("run", "demo", VALKEY)
    disk = os.path.join(h.box("demo"), "disk")
    for _ in range(3):
        h.run("stop", "demo")
        assert [code for code, _ in together(h, ["start", "demo"], ["start", "demo"], ["start", "demo"])] == [0, 0, 0]
        assert len(engines(h.dir)) == 1
    for i in range(6):
        if not os.path.exists(disk):
            h.run("run", "demo", VALKEY)
        h.run("stop", "demo")
        said = together(h, ["rm", "demo"], ["start", "demo"])
        up = engines(h.dir)
        assert len(up) == (1 if os.path.exists(disk) else 0), (said, up)
        assert os.path.exists(disk) or said[0][0] == 0, said


def mac_shuts_down():
    """macOS asks programs to end before it turns off: the database gets to finish properly."""
    h = Home(42500)
    h.run("run", "demo", POSTGRES, "-e", "POSTGRES_PASSWORD=trial")
    psql(h.services()["postgres"]["ports"][0]["host"], "create table t(x int)")
    pid = engines(h.dir)[0]
    os.kill(pid, signal.SIGTERM)
    until("the engine to end", lambda: not running(pid))
    assert "database system is shut down" in h.run("logs", "demo").stdout


def settings():
    h = Home(42600)
    assert "has no value" in h.run("run", "demo", POSTGRES, "-e", "PULO_NOT_SET", code=1).stderr
    assert "this Mac has" in h.run("run", "demo", VALKEY, "-m", "64g", code=1).stderr or os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE") > 65 << 30
    assert "too long" in h.run("run", "demo", VALKEY, "-e", "A=" + "x" * 60000, code=1).stderr
    # What an interrupted command left behind goes with the next one.
    for left in (".new-old", ".gone-old"):
        os.makedirs(os.path.join(h.dir, "boxes", left, "logs"))
    os.chmod(h.dir, 0o755)
    h.run("run", "demo", POSTGRES, "-e", "POSTGRES_PASSWORD", POSTGRES_PASSWORD="trial")
    assert psql(h.services()["postgres"]["ports"][0]["host"], "select 1") == "1\n"
    assert sorted(os.listdir(os.path.join(h.dir, "boxes"))) == [".lock", "demo"]
    assert os.stat(h.dir).st_mode & 0o777 == 0o700
    assert os.stat(os.path.join(h.box("demo"), "box.json")).st_mode & 0o777 == 0o600
    assert "folder of your own" in h.run("run", "x", VALKEY, code=1, PULO_HOME="/private/var/empty").stderr


CASES = [lifecycle, exits, no_memory, refusals, range_full, at_once, mac_shuts_down, settings]


def pull_missing():
    """Downloads what isn't in the cache yet, so the cases don't spend their time on it."""
    try:
        with open(os.path.join(CACHE, "refs.json")) as f:
            have = f.read()
    except FileNotFoundError:
        have = ""
    missing = [i for i in (POSTGRES, VALKEY, MYSQL) if i not in have]
    if not missing:
        return
    print("downloading", ", ".join(missing), flush=True)
    h = Home(42900)
    with concurrent.futures.ThreadPoolExecutor() as pool:
        list(pool.map(lambda image: h.run("pull", image), missing))


def cleanup():
    for h in homes:
        h.close()


def give_up(*_):
    print("FAIL  stopped: out of time or interrupted", flush=True)
    cleanup()
    os._exit(1)


def main():
    if not os.path.exists(PULO):
        sys.exit("%s is missing; run tools/build.sh first" % PULO)
    if not shutil.which("psql"):
        sys.exit("psql is missing; install it, for example with brew install libpq")
    os.makedirs(CACHE, exist_ok=True)
    for sig in (signal.SIGALRM, signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, give_up)
    signal.alarm(50)
    failed = []
    lock = threading.Lock()
    began = time.time()

    def one(case):
        start = time.time()
        try:
            case()
            line = "ok    %s" % case.__name__
        except Exception as e:  # every failure is reported, and the others carry on
            failed.append(case.__name__)
            step = traceback.extract_tb(e.__traceback__)[1]
            line = "FAIL  %s at line %d (%s): %s" % (case.__name__, step.lineno, step.line, e)
        with lock:
            print("%s (%.1f s)" % (line, time.time() - start), flush=True)

    try:
        pull_missing()
        threads = [threading.Thread(target=one, args=(c,), daemon=True) for c in CASES]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    finally:
        cleanup()
    print("%d of %d passed in %.1f s" % (len(CASES) - len(failed), len(CASES), time.time() - began))
    sys.exit(1 if failed else 0)


main()
