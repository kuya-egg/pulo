#!/usr/bin/env python3
"""Drives the real `pulo` from end to end. Build it first: tools/build.sh.

pulo.py [CASE...]   three cases at a time, all or only those named. Stops itself after 50 seconds,
so name a few.

What `pulo box` has no command for is tried through packages/boxes/driver.blood, built here.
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
build = tempfile.mkdtemp(prefix="pulo-t-build.", dir="/tmp")
DRIVER = os.path.join(build, "driver")


def build_driver():
    subprocess.run(["blood", "build", "boxes.driver.main", "-o", DRIVER], cwd=ROOT, check=True, capture_output=True, timeout=40)
    subprocess.run(["codesign", "--sign", "-", "--force", "--entitlements", "apps/cli/entitlements.plist", DRIVER],
                   cwd=ROOT, check=True, capture_output=True, timeout=10)


class Home:
    """A PULO_HOME of its own, with its own port range."""

    def __init__(self, first_port):
        self.dir = tempfile.mkdtemp(prefix="pulo-t.", dir="/tmp")
        homes.append(self)
        os.symlink(CACHE, os.path.join(self.dir, "images"))
        self.env = dict(os.environ, PULO_HOME=self.dir, PULO_FIRST_PORT=str(first_port))
        self.env.pop("PULO_LIB", None)

    def run(self, *args, code=0, **env):
        """`pulo box ARGS`."""
        return self.call([PULO, "box", *args], code, env)

    def lib(self, *args, code=0):
        """A call into packages/boxes, as the daemon makes them."""
        return self.call([DRIVER, *args], code, {"PULO_LIB": os.path.join(os.path.dirname(PULO), "lib")})

    def call(self, command, code, env):
        done = subprocess.run(command, env=dict(self.env, **env), capture_output=True, text=True, timeout=30)
        assert done.returncode == code, "%s: exit %d, wanted %d\n%s%s" % (
            " ".join(command[1:]), done.returncode, code, done.stdout, done.stderr)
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
    found = subprocess.run(["pgrep", "-f", " engine %s/" % folder], capture_output=True, text=True)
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
    assert "pulo box run BOX" in h.run().stdout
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
    started = [subprocess.Popen([PULO, "box", *c], env=h.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True) for c in commands]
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
    os.makedirs(os.path.join(h.dir, "boxes", "broken", "logs"))
    with open(os.path.join(h.dir, "boxes", "broken", "box.json"), "w") as f:
        f.write("{")
    h.run("rm", "broken")
    assert not os.path.exists(os.path.join(h.dir, "boxes", "broken"))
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


def first_query(port):
    """One try, so a database that isn't quite ready fails."""
    done = subprocess.run(["psql", "-h", "127.0.0.1", "-p", str(port), "-U", "postgres", "-qAtX", "-c", "select 1"],
                          env=dict(os.environ, PGPASSWORD="trial", PGCONNECT_TIMEOUT="5"), capture_output=True, text=True, timeout=10)
    assert done.stdout == "1\n", done.stderr


def ready_check():
    """With pg_isready as the check, the very first query after a start works."""
    h = Home(42700)
    h.lib("create", "w.1", "", "0", "db", POSTGRES, "pg_isready", "POSTGRES_PASSWORD=trial")
    port = json.loads(h.lib("spec", "w.1").stdout)["services"][0]["ports"][0]["host"]
    for i in range(21):  # the first start also makes the database
        h.lib("start", "w.1")
        first_query(port)
        h.lib("stop", "w.1")


def disks():
    h = Home(42800)
    h.lib("create", "w.2", "", "0", "cache", VALKEY, "valkey-cli ping | grep -q PONG", "")
    port = json.loads(h.lib("spec", "w.2").stdout)["services"][0]["ports"][0]["host"]
    seed, disk = os.path.join(h.dir, "seed.disk"), os.path.join(h.box("w.2"), "disk")
    h.lib("start", "w.2")
    assert "+OK" in valkey(port, "SET word seeded\r\nSAVE")
    for args in (("save", "w.2", seed), ("swap", "w.2", disk)):
        assert "is running; stop it first" in h.lib(*args, code=1).stderr
    h.lib("stop", "w.2")
    h.lib("save", "w.2", seed)
    h.lib("start", "w.2")
    assert "+OK" in valkey(port, "SET word changed\r\nSAVE")
    ours = engines(h.dir) + holders(disk)
    h.lib("cut", "w.2")
    until("the power to be off", lambda: not any(running(p) for p in ours))
    assert json.loads(h.lib("status", "w.2").stdout)["status"] == "stopped"
    h.lib("swap", "w.2", seed)
    h.lib("start", "w.2")
    assert "seeded" in valkey(port, "GET word")
    h.lib("stop", "w.2")
    # A new box can start from the saved disk, and what it does stays off the original.
    h.lib("create", "seed.3", seed, "0", "cache", VALKEY, "", "")
    other = json.loads(h.lib("spec", "seed.3").stdout)["services"][0]["ports"][0]["host"]
    h.lib("start", "seed.3")
    assert "seeded" in valkey(other, "GET word")
    assert not [n for n in os.listdir(h.dir) + os.listdir(h.box("w.2")) if n.endswith(".new")]
    h.lib("remove", "w.2")
    h.lib("remove", "seed.3")


def dotted():
    """The daemon's boxes don't show in `pulo box ps`, but their ports are taken."""
    h = Home(42900)
    h.lib("create", "w.4", "", "2")
    spec = json.loads(h.lib("spec", "w.4").stdout)
    assert spec["reserved"] == [42900, 42901] and spec["services"] == [], spec
    assert os.stat(os.path.join(h.box("w.4"), "box.json")).st_mode & 0o777 == 0o600
    h.lib("start", "w.4")
    assert json.loads(h.lib("status", "w.4").stdout)["status"] == "running" and not engines(h.dir)
    assert "No boxes" in h.run("ps").stdout
    h.lib("create", "w.5", "", "1", "cache", VALKEY, "", "")
    spec = json.loads(h.lib("spec", "w.5").stdout)
    assert [p["host"] for p in spec["services"][0]["ports"]] == [42902] and spec["reserved"] == [42903], spec
    h.run("run", "demo", VALKEY)
    assert h.services()["valkey"]["ports"][0]["host"] == 42904
    assert [b["name"] for b in json.loads(h.run("ps", "--json").stdout)["boxes"]] == ["demo"]
    assert "can't be a box name" in h.run("rm", "w.4", code=2).stderr
    assert "already exists" in h.lib("create", "w.4", "", "0", code=1).stderr
    for _ in range(2):  # removing what is gone is fine
        h.lib("remove", "w.4")
    assert not os.path.exists(h.box("w.4"))


CASES = [lifecycle, exits, no_memory, refusals, range_full, at_once, mac_shuts_down, settings, ready_check, disks, dotted]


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
    h = Home(42950)
    with concurrent.futures.ThreadPoolExecutor() as pool:
        list(pool.map(lambda image: h.run("pull", image), missing))


def cleanup():
    for h in homes:
        h.close()
    shutil.rmtree(build, ignore_errors=True)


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
        cases = [c for c in CASES if not sys.argv[1:] or c.__name__ in sys.argv[1:]]
        if any(c in (ready_check, disks, dotted) for c in cases):
            build_driver()
        with concurrent.futures.ThreadPoolExecutor(3) as pool:
            list(pool.map(one, cases))
    finally:
        cleanup()
    print("%d of %d passed in %.1f s" % (len(cases) - len(failed), len(cases), time.time() - began))
    sys.exit(1 if failed else 0)


main()
