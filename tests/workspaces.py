#!/usr/bin/env python3
"""The demo that defines done (docs/spec.md), for real: three islands of examples/demo-app, one
wrecks its database, one command brings it back while the other two serve every request.

Build first: tools/build.sh. Needs git, node, npm and psql, and the network the first time. Uses
ports 50000-50999. Stops itself after 50 seconds. PULO_BIN names another binary."""
import http.client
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

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
PULO = os.path.abspath(os.environ.get("PULO_BIN", os.path.join(ROOT, "dist", "pulo")))
CACHE = os.path.join(os.path.expanduser("~"), ".cache", "pulo", "test-images")
NAMES = ["agent-1", "agent-2", "agent-3"]
NOTES = "220,000 notes"

HOME = os.path.realpath(tempfile.mkdtemp(prefix="pulo-w.", dir="/tmp"))
REPO = os.path.join(HOME, "notes")
ENV = dict(os.environ, PULO_HOME=HOME, PULO_FIRST_PORT="50000", PULO_PROXY_PORT="0")
ENV.pop("PULO_LIB", None)
times = []
started = []  # programs this script started itself
began = time.time()


def pulo(*args, code=0, cwd=REPO):
    done = subprocess.run([PULO, *args], env=ENV, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=40)
    assert done.returncode == code, "pulo %s: exit %d, wanted %d\n%s%s" % (
        " ".join(args), done.returncode, code, done.stdout, done.stderr)
    return done.stdout


def say(line):
    print("%5.1f s  %s" % (time.time() - began, line), flush=True)


def timed(what, work):
    start = time.time()
    result = work()
    times.append((what, time.time() - start))
    say("%s: %.1f s" % times[-1])
    return result


def git(*args, cwd=REPO):
    return subprocess.run(["git", "-C", cwd, "-c", "user.name=demo", "-c", "user.email=demo@localhost", *args],
                          check=True, capture_output=True, text=True, timeout=10).stdout


def get(port, path="/"):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.request("GET", path)
        response = conn.getresponse()
        return response.status, response.read().decode()
    finally:
        conn.close()


def psql(url, statement):
    return subprocess.run(["psql", url, "-qAtX", "-v", "ON_ERROR_STOP=1", "-c", statement], check=True,
                          capture_output=True, text=True, timeout=10).stdout


class Client(threading.Thread):
    """Asks for a page over and over until told to stop. Any failure ends it and is kept."""

    def __init__(self):
        super().__init__(daemon=True)
        self.stop = threading.Event()
        self.count = 0
        self.failure = None

    def run(self):
        try:
            while not self.stop.is_set():
                self.once()
                self.count += 1
                time.sleep(0.05)
        except Exception as e:  # any kind of failure is what this test looks for
            self.failure = "%s after %d requests: %r" % (type(self).__name__, self.count, e)


class SameConnection(Client):
    """One HTTP connection for everything; reconnecting would hide a restart, so it may not."""

    def __init__(self, port):
        super().__init__()
        self.conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        self.conn.connect()
        self.sock = self.conn.sock

    def once(self):
        self.conn.request("GET", "/")
        response = self.conn.getresponse()
        page = response.read().decode()
        assert response.status == 200 and NOTES in page, (response.status, page[:200])
        assert self.conn.sock is self.sock, "the server closed the connection"


class NewConnections(Client):
    def __init__(self, port):
        super().__init__()
        self.port = port

    def once(self):
        status, page = get(self.port)
        assert status == 200 and NOTES in page, (status, page[:200])


class OpenSession(Client):
    """One database session, straight to the container, kept open."""

    def __init__(self, url):
        super().__init__()
        self.psql = subprocess.Popen(["psql", url, "-qAtX", "-v", "ON_ERROR_STOP=1"], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        started.append(self.psql)
        self.session = None

    def once(self):
        self.psql.stdin.write("select pg_backend_pid();\n")
        self.psql.stdin.flush()
        said = self.psql.stdout.readline().strip()
        assert said.isdigit() and self.session in (None, said), said
        self.session = said


def open_port(port):
    try:
        socket.create_connection(("127.0.0.1", port), 1).close()
        return True
    except OSError:
        return False


def ours():
    """Every process, but this one, with something of our folder open or a command naming it."""
    found = set()
    for command in (["/usr/sbin/lsof", "-t", "+D", HOME], ["pgrep", "-f", HOME]):
        said = subprocess.run(command, capture_output=True, text=True, timeout=10).stdout
        found.update(int(p) for p in said.split())
    found.discard(os.getpid())
    return found


def running(pid):
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False


def demo():
    shutil.copytree(os.path.join(ROOT, "examples", "demo-app"), REPO, ignore=shutil.ignore_patterns("node_modules"))
    subprocess.run(["git", "init", "-q", "-b", "main", REPO], check=True, timeout=10)
    git("add", ".")
    git("commit", "-qm", "The notes app")
    pulo("trust", "--yes")
    timed("first island, seeding the database", lambda: pulo("new", "agent-1"))
    errors = []

    def new(name):
        try:
            pulo("new", name)
        except Exception as e:
            errors.append(e)

    def two_more():
        threads = [threading.Thread(target=new, args=(n,)) for n in NAMES[1:]]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert not errors, errors

    timed("two more islands, at once", two_more)

    spaces = {n: json.loads(pulo("show", n, "--json")) for n in NAMES}
    ports = {n: w["apps"][0]["port"] for n, w in spaces.items()}
    urls = {}
    for n in NAMES:
        env = dict(line.split("=", 1) for line in pulo("env", n).splitlines())
        urls[n] = env["DATABASE_URL"]
        status, page = get(ports[n])
        assert status == 200 and NOTES in page, (n, status, page[:200])
    assert len(set(urls.values())) == 3 and len(set(ports.values())) == 3, (urls, ports)
    say("all three serve their own copy of the app")

    def app_pids():
        listening = json.loads(pulo("ports", "--json"))["ports"]
        return {p["port"]: p["pid"] for p in listening if p["port"] in (ports["agent-2"], ports["agent-3"])}

    before = app_pids()
    assert len(before) == 2, before
    clients = [OpenSession(urls["agent-2"]), SameConnection(ports["agent-2"]), NewConnections(ports["agent-3"])]
    for c in clients:
        c.start()
    psql(urls["agent-1"], "drop table notes")
    status, page = get(ports["agent-1"])
    assert status == 500 and "notes" in page, (status, page[:200])
    now = json.loads(pulo("show", "agent-1", "--json"))
    assert now["status"] == "degraded" and now["apps"][0]["status"] == "unhealthy", now
    say("agent-1 wrecked its database, and pulo says so")
    counts = [c.count for c in clients]
    timed("reset", lambda: pulo("reset", "agent-1"))
    assert json.loads(pulo("show", "agent-1", "--json"))["status"] == "ready"
    status, page = get(ports["agent-1"])
    assert status == 200 and NOTES in page, (status, page[:200])
    time.sleep(0.5)
    for c, count in zip(clients, counts):
        c.stop.set()
        c.join(timeout=10)
        assert c.failure is None, c.failure
        assert c.count > count, "%s made no requests during the reset" % type(c).__name__
    assert app_pids() == before, "an app of another island was restarted"
    say("agent-1 is back; agent-2 and agent-3 served %s requests without a failure" % ", ".join(str(c.count) for c in clients))
    clients[0].psql.stdin.close()
    clients[0].psql.wait(timeout=5)

    path = pulo("path", "agent-1")[:-1]
    with open(os.path.join(path, "server.js"), "a") as f:
        f.write("// changed by the agent\n")
    with open(os.path.join(path, "new-file.txt"), "w") as f:
        f.write("new\n")
    pulo("reset", "agent-1")
    with open(os.path.join(path, "server.js")) as f:
        assert f.read().endswith("// changed by the agent\n")
    assert os.path.exists(os.path.join(path, "new-file.txt"))
    say("code changes survived a reset")
    pulo("rm", "agent-1", "--yes", code=4)
    assert os.path.exists(os.path.join(path, "new-file.txt")) and get(ports["agent-1"])[0] == 200
    say("rm refused to throw away uncommitted changes")

    linked = timed("link agent-3 to the app of agent-2", lambda: pulo("connect", "agent-3", "agent-2"))
    url = "http://localhost:%d" % ports["agent-2"]
    assert "WEB_URL  %s  app web of island agent-2, ready" % url in linked, linked
    assert "WEB_URL=%s\n" % url in pulo("env", "agent-3") and get(ports["agent-3"])[0] == 200

    used = [int(s["address"].rsplit(":", 1)[1]) for w in spaces.values() for s in w["services"]] + list(ports.values())
    daemon = json.loads(pulo("daemon", "status", "--json"))["pid"]
    workers = ours() - {daemon}
    assert len(workers) >= 6, "expected engines, VMs and apps: %s" % workers

    def remove():
        pulo("rm", "agent-1", "--force", "--yes")
        assert "agent-3 no longer has WEB_URL" in pulo("rm", "agent-2", "--yes")
        # At once, while agent-3 may be restarting without the link.
        pulo("rm", "agent-3", "--yes")

    timed("rm, all three", remove)
    end = time.time() + 5
    while any(running(p) for p in workers) or ours() - {daemon}:
        assert time.time() < end, "still running: %s" % sorted(set(filter(running, workers)) | (ours() - {daemon}))
        time.sleep(0.1)
    assert not [p for p in used if open_port(p)], "a port is still open"
    assert git("worktree", "list").count("\n") == 1, git("worktree", "list")
    worktrees = os.path.join(HOME, "worktrees", "notes")
    assert not os.path.exists(worktrees) or not os.listdir(worktrees), os.listdir(worktrees)
    boxes = [b for b in os.listdir(os.path.join(HOME, "boxes")) if not b.startswith(".")]
    assert not boxes, boxes
    assert json.loads(pulo("ls", "--json"))["workspaces"] == []
    for n in NAMES:
        git("rev-parse", "--verify", "refs/heads/pulo/" + n)
    say("nothing is left: no process, port, VM, worktree or box; the branches are still there")
    pulo("daemon", "stop")
    assert not running(daemon) or daemon not in ours()


def cleanup():
    for p in started:
        p.kill()
    if os.path.exists(os.path.join(HOME, "pulo.sock")):
        try:
            subprocess.run([PULO, "daemon", "stop"], env=ENV, capture_output=True, timeout=5)
        except subprocess.TimeoutExpired:
            pass
    # Twice: a program being started while we look is caught the second time.
    for _ in range(2):
        for pid in ours():
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        time.sleep(0.2)
    shutil.rmtree(HOME, ignore_errors=True)


def give_up(*_):
    print("FAIL  stopped: out of time or interrupted", flush=True)
    cleanup()
    os._exit(1)


def main(demo=demo, seconds=50):
    for tool in ("git", "node", "npm", "psql"):
        if not shutil.which(tool):
            shutil.rmtree(HOME)
            sys.exit("%s is missing" % tool)
    if not os.path.exists(PULO):
        shutil.rmtree(HOME)
        sys.exit("%s is missing; run tools/build.sh first" % PULO)
    for sig in (signal.SIGALRM, signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, give_up)
    signal.alarm(seconds)
    os.makedirs(CACHE, exist_ok=True)
    os.symlink(CACHE, os.path.join(HOME, "images"))
    try:
        demo()
    except BaseException:
        log = os.path.join(HOME, "daemon.log")
        if os.path.exists(log):
            with open(log, errors="replace") as f:
                print("daemon.log ends:\n" + f.read()[-3000:], flush=True)
        raise
    finally:
        cleanup()
    print("\nIt works. Times:")
    for what, seconds in times:
        print("  %-40s %5.1f s" % (what, seconds))


if __name__ == "__main__":
    main()
