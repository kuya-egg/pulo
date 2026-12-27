#!/usr/bin/env python3
"""M0 checks 8 and 9: programs are always cleaned up, and Pulo's records survive anything.

test.py [CASE...]   runs all cases at once, or only those named. Stops itself after 40 seconds.

Uses Apple's sqlite3 as an independent judge of the records. DAEMON=path skips the build.
"""
import concurrent.futures, http.client, itertools, json, os, random, shutil, signal, socket, subprocess, sys, tempfile, threading, time, uuid

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "../.."))
W = tempfile.mkdtemp(prefix="pulo-daemon.", dir="/tmp")
MARK = "pulo" + uuid.uuid4().hex[:10]  # on the command line of every program these tests start


ranges = itertools.count(20000, 1000)  # a port range each, as these daemons don't know of one another


class Unix(http.client.HTTPConnection):
    def __init__(self, path):
        super().__init__("pulo", timeout=8)
        self.path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(8)
        self.sock.connect(self.path)


class Pulo:
    def __init__(self, name, grace=600_000):
        self.home, self.grace = f"{W}/{name}", grace
        os.mkdir(self.home)
        self.first = next(ranges)
        self.start()

    def start(self):
        self.proc = subprocess.Popen([DAEMON, self.home, str(self.grace), str(self.first)], stderr=subprocess.PIPE, text=True)
        assert self.proc.stderr.readline() == "ready\n", "the daemon did not start"

    def crash(self):
        self.proc.kill()
        self.proc.wait()

    def call(self, method, path, body=None):
        c = Unix(f"{self.home}/pulo.sock")
        c.request(method, path, None if body is None else json.dumps(body))
        r = c.getresponse()
        out = r.status, json.loads(r.read())
        c.close()
        return out

    def workspace(self, name):
        d = f"{self.home}/{name}-files"
        os.mkdir(d)
        code, _ = self.call("POST", "/v1/workspaces", {"name": name, "dir": d})
        assert code == 201
        return d

    def run(self, name, command):
        code, p = self.call("POST", f"/v1/workspaces/{name}/run", {"command": command})
        assert code == 201, p
        return p

    def status(self, name):
        return {p["id"]: p["status"] for p in self.call("GET", f"/v1/workspaces/{name}")[1]["processes"]}

    def arrive(self, name):
        s = socket.socket(socket.AF_UNIX)
        s.settimeout(5)
        s.connect(f"{self.home}/agents.sock")
        s.sendall(f"{name}\n".encode())
        assert s.recv(64) == b"ok\n"
        return s


def until(what, check, seconds=8):
    end = time.time() + seconds
    while time.time() < end:
        if check():
            return
        time.sleep(0.03)
    raise AssertionError(f"never happened: {what}")


def alive(tag):
    return subprocess.run(["pgrep", "-f", tag], capture_output=True).returncode == 0


def listens(port):
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def server(tag, port="$PORT"):
    return f"python3 -m http.server {port} --bind 127.0.0.1 --directory /var/empty/{MARK}-{tag}"


def case_api():
    p = Pulo("api")
    for f, mode in (("", 0o700), ("pulo.sock", 0o600), ("agents.sock", 0o600)):
        assert os.stat(f"{p.home}/{f}").st_mode & 0o777 == mode, f"{f or 'home'} isn't private"
    p.workspace("a")
    # Ten clients at once, all connected before any of them asks.
    clients = [Unix(f"{p.home}/pulo.sock") for _ in range(10)]
    [c.connect() for c in clients]
    [c.request("GET", "/v1/workspaces/a") for c in clients]
    assert [c.getresponse().status for c in clients] == [200] * 10
    for method, path, body, code in (
        ("GET", "/v1/nothing", None, "not_found"), ("GET", "/v1/workspaces/b", None, "not_found"),
        ("POST", "/v1/workspaces", {"name": "../x", "dir": "/tmp"}, "invalid_name"), ("POST", "/v1/workspaces", {"name": "a", "dir": "/tmp"}, "name_taken"),
        ("POST", "/v1/workspaces", {"name": "c", "dir": "/no/such"}, "not_found"), ("POST", "/v1/workspaces", {"nme": "c"}, "invalid_request"),
        ("POST", "/v1/workspaces/a/run", {"command": " "}, "invalid_request"), ("POST", "/v1/workspaces/a/run", {"command": "a\0b"}, "invalid_request"),
        ("GET", "/v1/workspaces/a/processes/99/log", None, "not_found"), ("POST", "/v1/workspaces/a/processes/x/stop", {}, "not_found"),
    ):
        status, r = p.call(method, path, body)
        assert status >= 400 and r["error"]["code"] == code and r["error"]["message"] and r["error"]["hint"], (path, body, r)
    second = subprocess.run([DAEMON, p.home, "1000"], capture_output=True, text=True, timeout=5)
    assert second.returncode == 1 and "already running" in second.stderr
    assert p.call("GET", "/v1/status")[0] == 200


def case_stop():
    p = Pulo("stop")
    p.workspace("a")
    # Ignores being asked, and has a grandchild that does too.
    stubborn = p.run("a", f"trap '' TERM; echo one; echo two; (trap '' TERM; {server('stubborn')}) & wait; sleep 60 # {MARK}")
    polite = p.run("a", server("polite"))
    quick = p.run("a", "echo done; exit 3")
    until("servers answer", lambda: listens(stubborn["port"]) and listens(polite["port"]))
    until("a finished program is noticed", lambda: p.status("a")[quick["id"]] == "exited")
    assert p.call("GET", f"/v1/workspaces/a/processes/{stubborn['id']}/log?lines=1")[1]["lines"] == ["two"]
    assert p.call("GET", f"/v1/workspaces/a/processes/{stubborn['id']}/log?lines=0")[0] == 422
    mine = {x["port"]: x for x in p.call("GET", "/v1/ports")[1]["ports"] if x["workspace"] == "a"}
    assert set(mine) == {stubborn["port"], polite["port"]} and all(x["managed"] for x in mine.values()), mine
    held = subprocess.run(["lsof", "-p", str(polite["pid"])], capture_output=True, text=True).stdout
    assert "pulo.sock" not in held and "agents.sock" not in held and "state.db" not in held, "a program inherited Pulo's files"
    begin = time.time()
    p.call("POST", f"/v1/workspaces/a/processes/{stubborn['id']}/stop", {})
    until("a stubborn program is forced", lambda: p.status("a")[stubborn["id"]] == "exited")
    assert 2.5 < time.time() - begin < 5 and not alive(f"{MARK}-stubborn")
    assert listens(polite["port"]), "stopping one program stopped another"


def case_agent_leaves():
    p = Pulo("leaves", grace=1200)
    here, there = p.workspace("a"), p.workspace("b")
    first, second, other = p.arrive("a"), p.arrive("a"), p.arrive("b")
    run, theirs = p.run("a", server("left")), p.run("b", server("theirs"))
    # Started by the agent itself, detached, without telling anyone.
    stray_port, outside_port = free(), free()
    stray = subprocess.Popen(server("stray", stray_port).split(), cwd=here, start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    outside = subprocess.Popen(server("outside", outside_port).split(), cwd=W, start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    until("all four answer", lambda: all(map(listens, (run["port"], theirs["port"], stray_port, outside_port))))
    found = [x for x in p.call("GET", "/v1/ports")[1]["ports"] if x["port"] == stray_port]
    assert found[0]["workspace"] == "a" and not found[0]["managed"]
    first.close()
    time.sleep(1.8)
    assert listens(run["port"]), "stopped while an agent was still there"
    second.close()
    time.sleep(0.5)
    back = p.arrive("a")  # it only restarted
    time.sleep(1.5)
    assert listens(run["port"]), "stopped although the agent came back"
    back.close()
    until("everything it left is stopped", lambda: not listens(run["port"]) and not listens(stray_port))
    assert stray.wait(5) != 0
    assert listens(theirs["port"]) and listens(outside_port), "stopped something that wasn't its own"
    assert p.call("GET", "/v1/workspaces/b")[1]["agents"] == 1
    outside.kill()
    other.close()


def case_agent_crashes():
    p = Pulo("crashes", grace=300)
    p.workspace("a")
    agent = subprocess.Popen([sys.executable, "-c", f"import socket,time; s=socket.socket(socket.AF_UNIX); s.connect('{p.home}/agents.sock'); s.sendall(b'a\\n'); print(s.recv(9), flush=True); time.sleep(60)"], stdout=subprocess.PIPE)
    agent.stdout.readline()
    run = p.run("a", server("orphan"))
    until("the server answers", lambda: listens(run["port"]))
    agent.kill()
    until("its server is stopped", lambda: not listens(run["port"]))


def case_daemon_crashes():
    p = Pulo("restart")
    p.workspace("a")
    kept = p.run("a", server("kept"))
    # Its first process ends and leaves a child behind.
    headless = p.run("a", f"{server('headless')} & sleep 0.5; exit 0")
    victim = p.run("a", server("victim"))
    until("all answer", lambda: all(listens(x["port"]) for x in (kept, headless, victim)))
    time.sleep(0.6)
    p.crash()
    assert listens(kept["port"]), "programs should outlive the daemon"
    # Pretend the victim's ID now belongs to some other program, started at another time.
    subprocess.run(["sqlite3", f"{p.home}/state.db", f"UPDATE processes SET started = started - 5000000 WHERE id = {victim['id']}"], check=True)
    p.start()
    time.sleep(0.4)
    assert p.status("a") == {kept["id"]: "running", headless["id"]: "running", victim["id"]: "exited"}, p.status("a")
    for x in (kept, headless):
        p.call("POST", f"/v1/workspaces/a/processes/{x['id']}/stop", {})
    until("both are stopped by the new daemon", lambda: not listens(kept["port"]) and not listens(headless["port"]))
    assert listens(victim["port"]), "a program that isn't ours was stopped"


def case_killed_mid_write():
    p = Pulo("write")
    p.workspace("a")
    rounds, answered = 12, 0
    for _ in range(rounds):
        def ask(i):
            try:
                return p.call("POST", "/v1/workspaces/a/run", {"command": f"exec sleep 300.{i} # {MARK}-w"})[0] == 201
            except (OSError, http.client.HTTPException, ValueError):
                return False
        with concurrent.futures.ThreadPoolExecutor(6) as pool:
            jobs = [pool.submit(ask, i) for i in range(6)]
            time.sleep(random.uniform(0.02, 0.5))
            p.crash()
            answered += sum(j.result() for j in jobs)
        check = subprocess.run(["sqlite3", f"{p.home}/state.db", "PRAGMA integrity_check; SELECT count(*) FROM processes"], capture_output=True, text=True).stdout.split()
        assert check[0] == "ok" and int(check[1]) >= answered, (check, answered)
        p.start()
    known = {x["pid"] for x in p.call("GET", "/v1/workspaces/a")[1]["processes"] if x["status"] == "running"}
    sleeping = {int(x) for x in subprocess.run(["pgrep", "-f", "sleep 300\\.[0-5]"], capture_output=True, text=True).stdout.split()}
    assert sleeping <= known, f"programs nobody knows about: {sleeping - known}"
    assert answered > 0
    p.call("POST", "/v1/workspaces/a/stop", {})
    until("all are gone", lambda: "running" not in p.status("a").values() and "stopping" not in p.status("a").values())
    print(f"        killed {rounds} times, {answered} programs started, none lost")


def free():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def attempt(case):
    begin = time.time()
    try:
        case()
        print(f"ok    {case.__name__[5:]} ({time.time() - begin:.1f} s)", flush=True)
        return True
    except Exception as e:
        print(f"FAIL  {case.__name__[5:]}: {type(e).__name__}: {e}", flush=True)
        return False


def clean():
    for pattern in (f"{W}/", MARK, "sleep 300\\.[0-5]"):
        subprocess.run(["pkill", "-9", "-f", pattern], capture_output=True)
    shutil.rmtree(W, ignore_errors=True)


def give_up():
    print("FAIL  out of time", flush=True)
    clean()
    os._exit(1)


DAEMON = os.environ.get("DAEMON")
ok = False
watchdog = threading.Timer(40, give_up)
watchdog.daemon = True
watchdog.start()
try:
    if not DAEMON:
        DAEMON = f"{W}/daemon"
        subprocess.run(["blood", "build", "pulo_daemon.main", "--release", "-o", DAEMON], cwd=ROOT, check=True, stdout=subprocess.DEVNULL)
    cases = [v for k, v in list(globals().items()) if k.startswith("case_") and (len(sys.argv) == 1 or k[5:] in sys.argv[1:])]
    with concurrent.futures.ThreadPoolExecutor(len(cases)) as pool:
        ok = all(list(pool.map(attempt, cases)))
finally:
    clean()
sys.exit(not ok)
