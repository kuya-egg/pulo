#!/usr/bin/env python3
"""The daemon on real Git repos: every island operation, and the daemon and its workers killed in
the middle of them. Boxes are the real ones, with a small Python program in the place of each VM.

test.py [CASE...]   runs all cases at once, or only those named. Stops itself after 90 seconds.
test.py vm          two islands with real VMs: run tools/build.sh first. Needs psql.
test.py vm_links    two projects with real VMs, one linked to the other: run tools/build.sh first.

DAEMON=path skips the build. Needs the images in ~/.cache/pulo/test-images (tests/pulo.py gets
them). Uses ports 48500-49999.
"""
import concurrent.futures, http.client, json, os, random, shutil, signal, socket, subprocess, sys, tempfile, threading, time, urllib.request, hashlib, http.server, socketserver

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "../.."))
CACHE = os.path.join(os.path.expanduser("~"), ".cache", "pulo", "test-images")
W = os.path.realpath(tempfile.mkdtemp(prefix="pulo-d.", dir="/tmp"))
TOOLS = f"{W}/tools"  # every program the tests start has this folder in its arguments

SCRIPTS = {
    # Speaks for an engine: holds box.json, answers on engine.sock, and serves each service's port.
    # GET shows the disk, POST adds a line to it.
    "engine.py": """import fcntl,http.server,json,os,socket,sys,threading,time
box = sys.argv[1]
held = open(box + '/box.json')
# Like the real one: whoever asks if it runs holds the lock for an instant.
for left in range(49, -1, -1):
    try: fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB); break
    except OSError:
        if not left: raise
        time.sleep(0.01)
spec = json.load(held)
class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def answer(self, data):
        self.send_response(200); self.send_header('Content-Length', str(len(data))); self.end_headers(); self.wfile.write(data)
    def do_GET(self):
        self.answer(open(box + '/disk', 'rb').read())
    def do_POST(self):
        with open(box + '/disk', 'ab') as f: f.write(self.rfile.read(int(self.headers['Content-Length'])) + b'\\n')
        self.answer(b'')
# A service told to FAIL does so in islands' boxes only, so the seed is still made.
if os.path.basename(box).startswith('w.') and any('FAIL=1' in s['env'] for s in spec['services']): sys.exit(1)
for s in spec['services']:
    open(box + '/logs/' + s['name'] + '.log', 'a').write('started\\n')
    for p in s['ports']:
        server = http.server.ThreadingHTTPServer(('127.0.0.1', p['host']), H)
        threading.Thread(target=server.serve_forever, daemon=True).start()
path = box + '/engine.sock'
if os.path.exists(path): os.remove(path)
door = socket.socket(socket.AF_UNIX); door.bind(path); door.listen(32)
unanswered = []
while True:
    c = door.accept()[0]
    said = c.recv(64)
    if said == b'stats\\n':
        # A box with a file called `silent` never says.
        if os.path.exists(box + '/silent'):
            unanswered.append(c)
            continue
        used = [dict(name=s['name'], cpu_ms=7, memory=4096) for s in spec['services']]
        try: c.sendall(json.dumps(dict(services=used)).encode() + b'\\n')
        except OSError: pass
        c.close()
        continue
    status = 'running' if said == b'status\\n' else 'stopping'
    services = [dict(name=s['name'], status='ready', code=0, ports=[dict(p, open=True) for p in s['ports']]) for s in spec['services']]
    try: c.sendall(json.dumps(dict(status=status, services=services, error='')).encode() + b'\\n')
    except OSError: pass
    c.close()
    if status == 'stopping':
        os.remove(path)
        os._exit(0)
""",
    # Plays the VM of a CI run (`ci.Job.stand_in`): argv is the packed code and the command the VM would
    # run. It says what act would, as told by plan.txt in the code. A warm disk being made has no code.
    "ci.py": r"""#!/usr/bin/env python3
import io,json,os,sys,tarfile,time
def say(job, msg, **more):
    print(json.dumps(dict(job=job, msg=msg, **more)), flush=True)
if sys.argv[1] == 'mac':  # Apple and the macOS VM, for setting the base up
    home, step = os.environ['PULO_HOME'], sys.argv[2]
    if step == 'url':
        print(open(home + '/mac.url').read())
        sys.exit(0)
    folder = sys.argv[3]
    with open(home + '/mac.log', 'a') as f:
        print(' '.join([step] + sys.argv[4:]), file=f)
    if step in ('install', 'disk'):
        os.makedirs(folder, exist_ok=True)
        for name in ('disk.img', 'auxiliary.img', 'hardware.model', 'machine.id'):
            with open(folder + '/' + name, 'w') as f:
                f.write(step)
    while os.path.exists(home + '/mac-slow-' + step):
        time.sleep(0.05)
    if os.path.exists(home + '/mac-fail-' + step):
        sys.exit('the stand-in was told to fail')
    sys.exit(0)
keep = os.environ.get('PULO_KEEP')
if keep:
    home = keep.rsplit('/ci/warm/', 1)[0]
    with open(home + '/warm.jsonl', 'a') as f:
        print(json.dumps({k: os.environ[k] for k in ('PULO_RUNNERS', 'PULO_IMAGES', 'PULO_ACTIONS')} | dict(input=sys.argv[1], keep=os.environ['PULO_KEEP'])), file=f)
    while os.path.exists(home + '/warm-slow'):
        time.sleep(0.05)
    sys.exit(0)
with tarfile.open(sys.argv[1]) as packed:
    code = tarfile.open(fileobj=io.BytesIO(packed.extractfile('code.tar').read()))
    files = [n.removeprefix('./') for n in code.getnames()]
    plan = code.extractfile('plan.txt').read().decode().strip()
job, image = 'ci/test', 'catthehacker/ubuntu@sha256:arm'
def start(job, **more):
    say(job, '🚀  Start image=' + image, **more)
def step(job, name, lines, result='success', **more):
    say(job, '⭐ Run Main ' + name, step=name, stage='Main', **more)
    for line in lines:
        say(job, line + '\n', step=name, stage='Main', raw_output=True, **more)
    say(job, 'done', step=name, stage='Main', stepResult=result, executionTime=5000000, **more)
only = os.environ.get('PULO_ONLY', '')
if 'PULO_AS_CI' in os.environ:  # a macOS job, by itself
    job = only.split()[1] + '/' + sys.argv[sys.argv.index('--job') + 1]
    result = 'failure' if plan == 'fail' else 'success'
    start(job)
    step(job, 'Say', ['needs' if 'needs:' in only else 'alone'], result)
    say(job, 'Job ended', jobResult=result)
    sys.exit(1 if plan == 'fail' else 0)
planned = os.environ.get('PULO_PLAN', '')
if planned:
    for line in planned.splitlines():
        file, id, one = line.split('|')
        more = dict(matrix={one.split(':')[0]: one.split(':')[1]}) if one else {}
        name = (only.split()[1] if only else 'legs') + '/' + id
        start(name, **more)
        step(name, 'Say', ['leg ' + one], **more)
        say(name, 'Job succeeded', jobResult='success', **more)
    sys.exit(0)
start(job)
step(job, 'Say', ['key is ' + os.environ.get('GIVEN', ''), 'base ' + os.path.basename(os.environ['PULO_BASE']), 'files ' + ' '.join(sorted(files))])
if plan == 'wait':
    say(job, '⭐ Run Main Wait', step='Wait', stage='Main')
    time.sleep(600)
result = 'failure' if plan == 'fail' else 'success'
step(job, 'Test', ['tested'], result)
say(job, 'Job ended', jobResult=result)
if plan == 'pass':
    start('ci/e2e')
    step('ci/e2e', 'Test', ['end to end'])
    say('ci/e2e', 'Job succeeded', jobResult='success')
sys.exit(1 if plan == 'fail' else 0)
""",
    "nap.py": "import sys,time\ntime.sleep(float(sys.argv[1]))\nprint('napped')\n",
    "seed.py": """import glob,os,urllib.request
for path in sorted(glob.glob('db/*.sql')):
    urllib.request.urlopen(os.environ['DB'], data=open(path,'rb').read().strip(), timeout=5)
""",
    "web.py": """import http.server,os,urllib.request
class H(http.server.BaseHTTPRequestHandler):
    def log_message(self,*a): pass
    def do_GET(self):
        out = b'ok' if self.path=='/health' else (os.environ['API']+' '+os.environ['PULO_WORKSPACE']).encode()
        self.send_response(200); self.send_header('Content-Length',str(len(out))); self.end_headers(); self.wfile.write(out)
print('listening', flush=True)
http.server.ThreadingHTTPServer(('127.0.0.1',int(os.environ['PORT'])),H).serve_forever()
""",
    # Writes a file as it is asked to stop.
    "late.py": "import signal,sys,time\ndef end(*a):\n    open('late.txt','w').write('late')\n    sys.exit(0)\nsignal.signal(signal.SIGTERM,end)\nprint('up', flush=True)\ntime.sleep(60)\n",
    # Says where API_URL points, and what answers there.
    "front.py": """import http.server,os,time,urllib.request
time.sleep(float(os.environ.get('DELAY','0')))
class H(http.server.BaseHTTPRequestHandler):
    def log_message(self,*a): pass
    def do_GET(self):
        out = b'ok'
        if self.path != '/health':
            try: said = urllib.request.urlopen(os.environ['API_URL'], timeout=2).read().decode()
            except Exception: said = 'unreachable'
            out = (os.environ['API_URL']+' '+said).encode()
        self.send_response(200); self.send_header('Content-Length',str(len(out))); self.end_headers(); self.wfile.write(out)
http.server.ThreadingHTTPServer(('127.0.0.1',int(os.environ['PORT'])),H).serve_forever()
""",
    "listen.py": "import socket,sys,time\ns=socket.socket(); s.bind(('127.0.0.1',int(sys.argv[1]))); s.listen(); time.sleep(60)\n",
}

MANIFEST = f"""version: 1
name: demo
repo:
  copy: [.env.local]
  setup: /usr/bin/python3 {TOOLS}/nap.py 0.2 && echo set >> setup.out
services:
  db:
    image: postgres:18-alpine
    port: 5432
    env:
      PASSWORD: ${{secret.db}}
env:
  DB: http://${{services.db.address}}
  API: ${{apps.web.url}}
seed:
  run:
    - /usr/bin/python3 {TOOLS}/nap.py 0.2
    - /usr/bin/python3 {TOOLS}/seed.py
  inputs: [db/*.sql]
apps:
  web:
    run: exec /usr/bin/python3 {TOOLS}/web.py
    health: /health
"""


class Unix(http.client.HTTPConnection):
    def __init__(self, path):
        super().__init__("pulo", timeout=10)
        self.path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(10)
        self.sock.connect(self.path)


def sh(*args, cwd=None, check=True):
    r = subprocess.run(args, cwd=cwd, capture_output=True, text=True, timeout=10)
    assert not check or r.returncode == 0, (args, r.stderr)
    return r.stdout.strip()


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


def read_text(path):
    with open(path) as f:
        return f.read()


def until(what, check, seconds=15):
    end = time.time() + seconds
    while time.time() < end:
        got = check()
        if got:
            return got
        time.sleep(0.03)
    raise AssertionError(f"never happened: {what}")


def listens(port):
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def get(url):
    return urllib.request.urlopen(url, timeout=5).read().decode()


def app_url(w, name):
    return next(a["url"] for a in w["apps"] if a["name"] == name)


# Two projects for the links: the web page of `front` calls whatever API_URL names, its own app `own`
# unless it is linked to the `api` of `back`.
FRONT = f"""version: 1
name: demo
services:
  db:
    image: postgres:18-alpine
    port: 5432
env:
  DB: http://${{services.db.address}}
  API: own
apps:
  own:
    run: exec /usr/bin/python3 {TOOLS}/web.py
    health: /health
  web:
    run: exec /usr/bin/python3 {TOOLS}/front.py
    health: /health
    env:
      API_URL: ${{apps.own.url}}
"""
BACK_APP = f"""
    run: exec /usr/bin/python3 {TOOLS}/web.py
    health: /health
"""
BACK = f"""version: 1
name: back
services:
  db:
    image: postgres:18-alpine
    port: 5432
env:
  API: back
apps:
  api:{BACK_APP}  extra:{BACK_APP}"""


class Pulo:
    def __init__(self, name, first, manifest=MANIFEST, commit=True, grace=600_000, health=60_000, lib=None, env=None):
        self.base = f"{W}/{name}"
        self.home = f"{self.base}/home"
        self.repo = f"{self.base}/my repo"  # a space, as people have them
        os.makedirs(self.repo)
        os.mkdir(f"{self.base}/lib")
        write(f"{self.base}/lib/empty.disk", "\0" * 8)  # the stand-in engine's disk starts empty
        for name in ("ci.Image", "ci.cpio"):
            write(f"{self.base}/lib/{name}", "")  # a CI run's VM is a stand-in too
        os.mkdir(self.home, 0o700)
        os.symlink(CACHE, f"{self.home}/images")
        sh("git", "init", "-q", "-b", "main", cwd=self.repo)
        sh("git", "config", "user.email", "t@example.com", cwd=self.repo)
        sh("git", "config", "user.name", "T", cwd=self.repo)
        write(f"{self.repo}/pulo.yaml", manifest)
        write(f"{self.repo}/.gitignore", ".env.local\nsetup.out\n")
        write(f"{self.repo}/.env.local", "KEY=1\n")
        write(f"{self.repo}/db/1.sql", "one\n")
        if commit:
            sh("git", "add", "pulo.yaml", ".gitignore", "db", cwd=self.repo)
            sh("git", "commit", "-qm", "first", cwd=self.repo)
        self.env = dict(os.environ, PULO_HOME=self.home, PULO_LIB=lib or f"{self.base}/lib", PULO_FIRST_PORT=str(first),
                        PULO_GRACE_MS=str(grace), PULO_HEALTH_MS=str(health), PULO_PROXY_PORT="0", LANGUAGE="de", LC_ALL="de_DE.UTF-8",
                        PULO_MACOS_DIR=f"{self.base}/macos")  # never this Mac's base
        if not lib:
            self.env["PULO_TEST_ENGINE"] = f"{TOOLS}/engine.py"
            self.env["PULO_TEST_CI"] = f"{TOOLS}/ci.py"
        self.env.update(env or {})
        self.first = first
        self.start()

    def start(self):
        self.proc = subprocess.Popen([DAEMON, "daemon", "serve"], env=self.env, cwd=self.base, stderr=subprocess.PIPE, text=True)
        line = self.proc.stderr.readline()
        while line and line != "ready\n":
            line = self.proc.stderr.readline()
        assert line, "the daemon did not start"
        threading.Thread(target=lambda p=self.proc: [None for _ in p.stderr], daemon=True).start()

    def kill_daemon(self):
        self.proc.kill()
        self.proc.wait()

    def call(self, method, path, body=None):
        c = Unix(f"{self.home}/pulo.sock")
        c.request(method, path, None if body is None else json.dumps(body))
        r = c.getresponse()
        out = r.status, json.loads(r.read())
        c.close()
        return out

    def ok(self, method, path, body=None):
        code, out = self.call(method, path, body)
        assert code < 300, (method, path, code, out)
        return out

    def refused(self, code, method, path, body=None):
        status, out = self.call(method, path, body)
        assert status >= 400 and out["error"]["code"] == code and out["error"]["message"] and out["error"]["hint"], (method, path, status, out)
        return out["error"]

    def open(self, trust=True):
        p = self.ok("POST", "/v1/projects/open", {"dir": self.repo})["project"]
        self.p = f"/v1/projects/{p['id']}"
        if trust:
            self.ok("POST", f"{self.p}/trust", {"commands": p["commands"]})
        return p

    def another(self, name, manifest):
        """A second project of the same daemon. Returns where its islands are, and its folder."""
        repo = f"{self.base}/{name}"
        os.makedirs(repo)
        sh("git", "init", "-q", "-b", "main", cwd=repo)
        write(f"{repo}/pulo.yaml", manifest)
        sh("git", "add", ".", cwd=repo)
        sh("git", "-c", "user.email=t@example.com", "-c", "user.name=T", "commit", "-qm", "first", cwd=repo)
        project = self.ok("POST", "/v1/projects/open", {"dir": repo})["project"]
        self.ok("POST", f"/v1/projects/{project['id']}/trust", {"commands": project["commands"]})
        return f"/v1/projects/{project['id']}", repo

    def make(self, project, name):
        op = self.ok("POST", f"{project}/workspaces", {"name": name})
        self.done(op)
        return self.show(op["workspace"])

    def connect(self, ws, to, **more):
        return self.done(self.ok("POST", f"/v1/workspaces/{ws}/links", dict(to=to, **more)))

    def quiet(self, ws):
        """The island once nothing runs there, a link's own restart included."""
        def idle():
            w = self.show(ws)
            return w if w["status"] == "ready" else None
        time.sleep(0.5)
        return until(f"{ws} is ready", idle)

    def app_pids(self, ws):
        return self.sql(f"SELECT app, pid FROM programs WHERE workspace = {ws} AND status = 'running' ORDER BY app")

    def finished(self, op, seconds=15):
        return until(f"operation {op['id']} finishes", lambda: (lambda o: o if o["status"] != "running" else None)(self.ok("GET", f"/v1/operations/{op['id']}")), seconds)

    def done(self, op):
        o = self.finished(op)
        assert o["status"] == "done", (o, self.ws_log(o["workspace"]))
        return o

    def ws_log(self, ws):
        out = [open(f"{self.home}/daemon.log").read()[-2000:]]
        return "\n".join(out)

    def new(self, name, **more):
        op = self.ok("POST", f"{self.p}/workspaces", dict(name=name, **more))
        self.done(op)
        return self.show(op["workspace"])

    def show(self, ws):
        return self.ok("GET", f"/v1/workspaces/{ws}")

    def act(self, ws, verb, body=None):
        return self.done(self.ok("POST", f"/v1/workspaces/{ws}/{verb}", body))

    def db(self, w):
        return get(f"http://{w['services'][0]['address']}").split()

    def put(self, w, row):
        urllib.request.urlopen(f"http://{w['services'][0]['address']}", data=row.encode(), timeout=5)

    def sql(self, query):
        return sh("/usr/bin/sqlite3", "-cmd", ".timeout 10000", f"{self.home}/state.db", query)

    def programs(self):
        """Command lines of everything alive that belongs to this case, the daemon aside."""
        out = sh("/bin/ps", "-axo", "pid=,command=")
        mine = []
        for line in out.splitlines():
            pid, command = line.strip().split(None, 1)
            if int(pid) != self.proc.pid and (f"{self.base}/" in command or f"{W}/" in command and self.owns(int(pid))):
                mine.append(command[:200])
        return mine

    def owns(self, pid):
        return f"{self.base}/" in sh("/usr/sbin/lsof", "-a", "-p", str(pid), "-d", "cwd", "-Fn", check=False)

    def nothing_left(self):
        assert self.sql("SELECT count(*) FROM workspaces; SELECT count(*) FROM apps; SELECT count(*) FROM programs") == "0\n0\n0"
        until("all programs are gone", lambda: not self.programs(), 5)
        # A dotted folder is a box half made or half removed by a killed worker; `boxes` sweeps it next time.
        assert not [b for b in os.listdir(f"{self.home}/boxes") if b != ".lock"], os.listdir(f"{self.home}/boxes")
        assert not os.listdir(f"{self.home}/worktrees/demo"), os.listdir(f"{self.home}/worktrees/demo")
        assert len(sh("git", "worktree", "list", cwd=self.repo).splitlines()) == 1
        assert not os.listdir(f"{self.home}/logs"), os.listdir(f"{self.home}/logs")


def case_lifecycle():
    p = Pulo("life", 49000)
    project = p.open(trust=False)
    assert project["name"] == "demo" and project["root"] == p.repo and not project["trusted"] and project["commands"][0].startswith("setup: ")
    p.refused("not_trusted", "POST", f"{p.p}/workspaces", {"name": "a"})
    p.refused("not_trusted", "POST", f"{p.p}/trust", {"commands": ["setup: rm -rf /"]})
    p.ok("POST", f"{p.p}/trust", {"commands": project["commands"]})
    w = p.new("a")
    assert w["status"] == "ready" and w["branch"] == "pulo/a" and w["path"] == f"{p.home}/worktrees/demo/a" and not w["kept"], w
    assert w["changes"] == 0 and w["services"][0]["status"] == "ready" and w["apps"][0]["status"] == "ready", w
    assert [s["status"] for s in w["operation"]["steps"]] == ["done"] * 8, w["operation"]
    assert p.db(w) == ["one"], "seeded"
    all_of_it = p.ok("GET", "/v1/overview")
    assert [x["name"] for x in all_of_it["projects"]] == ["demo"] and [x["name"] for x in all_of_it["workspaces"]] == ["a"], all_of_it
    disk = p.ok("GET", "/v1/disk")
    assert disk["bytes"] > 0 and disk["free"] > 1e9, disk
    assert get(w["apps"][0]["url"]) == f"{w['apps'][0]['url']} a"
    assert open(f"{w['path']}/.env.local").read() == "KEY=1\n" and open(f"{w['path']}/setup.out").read() == "set\n"
    env = dict(e.split("=", 1) for e in p.ok("GET", f"/v1/workspaces/{w['id']}/env")["env"])
    assert env["DB"] == f"http://{w['services'][0]['address']}" and env["PULO_WORKSPACE"] == "a" and env["PULO_HOME"] == p.home, env
    secret = json.load(open(f"{p.home}/secrets.json"))["demo"]["db"]
    assert len(secret) == 32 and os.stat(f"{p.home}/secrets.json").st_mode & 0o777 == 0o600
    for name, has in (("setup", "napped"), ("seed", "napped"), ("web", "listening"), ("db", "started")):
        log = p.ok("GET", f"/v1/workspaces/{w['id']}/logs/{name}?lines=5")
        assert any(has in line for line in log["lines"]) and os.path.isabs(log["path"]), (name, log)
    for name in ("nope", "..", "run-x"):
        p.refused("not_found", "GET", f"/v1/workspaces/{w['id']}/logs/{name}")
    inside = p.ok("POST", "/v1/projects/open", {"dir": f"{w['path']}/db"})
    assert inside["workspace"] == "a" and inside["project"]["id"] == project["id"] and inside["project"]["trusted"]
    ports = p.ok("GET", "/v1/ports")["ports"]
    assert any(x["port"] == w["apps"][0]["port"] and x["workspace"] == "a" and x["project"] == "demo" and x["managed"] for x in ports), ports

    second = p.new("b")
    assert [s["detail"] for s in second["operation"]["steps"] if s["name"] == "seed"] == ["already built"]
    assert second["services"][0]["address"] != w["services"][0]["address"] and second["apps"][0]["port"] != w["apps"][0]["port"]
    assert [x["name"] for x in p.ok("GET", f"{p.p}/workspaces")["workspaces"]] == ["a", "b"]

    write(f"{w['path']}/new.txt", "unsaved")
    # Git has 60 ms to answer in; on a busy Mac the count comes a look later.
    until("the change is counted", lambda: p.show(w["id"])["changes"] == 1)
    p.refused("uncommitted_changes", "POST", f"/v1/workspaces/{w['id']}/destroy", {"force": False})
    last = p.act(w["id"], "destroy", {"force": True})
    assert p.ok("GET", f"/v1/operations/{last['id']}")["status"] == "done"
    p.refused("not_found", "GET", f"/v1/workspaces/{w['id']}")
    assert listens(second["apps"][0]["port"]) and p.db(second) == ["one"]
    p.act(second["id"], "destroy")
    assert sh("git", "branch", "--list", "pulo/*", cwd=p.repo).split() == ["pulo/a", "pulo/b"]
    p.nothing_left()
    assert len(os.listdir(f"{p.home}/seeds/{project['id']}")) >= 1, "the newest seed stays"


def case_reset():
    p = Pulo("reset", 49100)
    p.open()
    w, other = p.new("a"), p.new("b")
    p.put(w, "mine")
    p.put(other, "theirs")
    write(f"{w['path']}/db/1.sql", "one\n")
    write(f"{w['path']}/scratch.txt", "kept")
    op = p.act(w["id"], "reset", {"code": False})
    assert op["notes"] == [] and p.db(w) == ["one"] and p.db(other) == ["one", "theirs"]
    assert open(f"{w['path']}/scratch.txt").read() == "kept"

    write(f"{w['path']}/db/2.sql", "two\n")
    op = p.act(w["id"], "reset")
    assert op["notes"] and "migrations" in op["notes"][0], op

    base = sh("git", "rev-parse", "HEAD", cwd=p.repo)
    write(f"{w['path']}/db/1.sql", "changed\n")
    sh("git", "commit", "-qam", "agent work", cwd=w["path"])
    head = sh("git", "rev-parse", "HEAD", cwd=w["path"])
    write(f"{w['path']}/scratch.txt", "unsaved")
    op = p.act(w["id"], "reset", {"code": True})
    assert op["notes"] == [], op
    assert sh("git", "rev-parse", "HEAD", cwd=w["path"]) == base and sh("git", "status", "--porcelain", cwd=w["path"]) == ""
    assert not os.path.exists(f"{w['path']}/scratch.txt") and open(f"{w['path']}/.env.local").read() == "KEY=1\n"
    backup = sh("git", "for-each-ref", "--format=%(refname)", "refs/pulo/backup/a", cwd=p.repo).split()
    assert len(backup) == 1, backup
    assert sh("git", "show", f"{backup[0]}:scratch.txt", cwd=p.repo) == "unsaved" and sh("git", "show", f"{backup[0]}:db/2.sql", cwd=p.repo) == "two"
    assert sh("git", "rev-parse", f"{backup[0]}^", cwd=p.repo) == head
    assert p.db(w) == ["one"] and p.show(w["id"])["status"] == "ready"


def case_refusals():
    p = Pulo("refuse", 49200, commit=False, health=1500)
    p.open()
    p.refused("invalid_request", "POST", f"{p.p}/workspaces", {"name": "a"})  # no commits
    sh("git", "add", "pulo.yaml", ".gitignore", "db", cwd=p.repo)
    sh("git", "commit", "-qm", "first", cwd=p.repo)
    p.refused("invalid_name", "POST", f"{p.p}/workspaces", {"name": "../x"})
    p.refused("invalid_request", "POST", f"{p.p}/workspaces", {"nme": "a"})
    p.refused("not_found", "POST", f"{p.p}/workspaces", {"name": "a", "from": "--upload-pack=x"})
    p.refused("not_found", "POST", "/v1/projects/open", {"dir": W})
    p.refused("not_found", "GET", "/v1/nothing")
    sh("git", "branch", "pulo/taken", cwd=p.repo)
    p.refused("branch_exists", "POST", f"{p.p}/workspaces", {"name": "taken"})
    os.makedirs(f"{p.home}/worktrees/demo/there")
    p.refused("name_taken", "POST", f"{p.p}/workspaces", {"name": "there"})
    os.rmdir(f"{p.home}/worktrees/demo/there")

    # A `copy` entry that is a link out of the repo is refused; the retry goes on from there.
    write(f"{p.base}/outside", "secret")
    os.remove(f"{p.repo}/.env.local")
    os.symlink(f"{p.base}/outside", f"{p.repo}/.env.local")
    op = p.ok("POST", f"{p.p}/workspaces", {"name": "taken", "reuse_branch": True})
    p.refused("workspace_busy", "POST", f"/v1/workspaces/{op['workspace']}/destroy", {"force": True})
    failed = p.finished(op)
    assert failed["status"] == "failed" and failed["error"]["code"] == "step_failed" and "outside" in failed["error"]["message"], failed
    w = p.show(op["workspace"])
    assert w["status"] == "failed" and w["error"] and not os.path.exists(f"{w['path']}/.env.local") and w["services"][0]["status"] == "stopped", w
    p.refused("name_taken", "POST", f"{p.p}/workspaces", {"name": "taken"})
    p.refused("step_failed", "POST", f"/v1/workspaces/{w['id']}/reset", {"code": False})
    os.remove(f"{p.repo}/.env.local")
    write(f"{p.repo}/.env.local", "KEY=2\n")
    p.act(w["id"], "start")
    assert p.show(w["id"])["status"] == "ready" and open(f"{w['path']}/.env.local").read() == "KEY=2\n"

    # A half-made folder holds nobody's work, so removing it needs no --force.
    os.remove(f"{p.repo}/.env.local")
    op = p.ok("POST", f"{p.p}/workspaces", {"name": "h"})
    assert p.finished(op)["status"] == "failed"
    write(f"{p.repo}/.env.local", "KEY=2\n")
    p.act(op["workspace"], "destroy")

    # A failing setup: the log says why; a fixed and approved command carries on.
    write(f"{p.repo}/pulo.yaml", MANIFEST.replace("echo set >> setup.out", "echo broke && exit 3"))
    p.refused("not_trusted", "POST", f"{p.p}/workspaces", {"name": "s"})
    p.open()
    op = p.ok("POST", f"{p.p}/workspaces", {"name": "s"})
    failed = p.finished(op)
    assert failed["status"] == "failed" and "exit 3" in failed["error"]["message"] and "broke" in failed["error"]["message"], failed
    assert [s["status"] for s in failed["steps"]][:4] == ["done", "done", "done", "failed"], failed
    write(f"{p.repo}/pulo.yaml", MANIFEST)
    p.open()
    p.act(op["workspace"], "start")

    # An app that ends at once, and a removed folder.
    write(f"{p.repo}/pulo.yaml", MANIFEST.replace(f"exec /usr/bin/python3 {TOOLS}/web.py", "echo no && exit 1"))
    p.open()
    op = p.ok("POST", f"{p.p}/workspaces", {"name": "x"})
    failed = p.finished(op)
    assert failed["status"] == "failed" and "web exited" in failed["error"]["message"], failed
    write(f"{p.repo}/pulo.yaml", MANIFEST.replace(f"exec /usr/bin/python3 {TOOLS}/web.py", f"exec /usr/bin/python3 {TOOLS}/listen.py {p.first + 80}"))
    p.open()
    failed = p.finished(p.ok("POST", f"{p.p}/workspaces", {"name": "y"}))
    said = failed["error"]["message"]
    assert failed["status"] == "failed" and f"listens on port {p.first + 80}, not on $PORT" in said, failed
    assert not listens(p.first + 80), "a failed create leaves nothing running"

    shutil.rmtree(w["path"])
    write(f"{p.repo}/pulo.yaml", MANIFEST)
    p.open()
    gone = p.finished(p.ok("POST", f"/v1/workspaces/{w['id']}/start"))
    assert gone["status"] == "failed" and "gone" in gone["error"]["message"], gone
    for ws in p.ok("GET", f"{p.p}/workspaces")["workspaces"]:
        p.act(ws["id"], "destroy", {"force": True})
    p.nothing_left()


def case_programs():
    p = Pulo("programs", 49300)
    p.open()
    w = p.new("a")
    base = f"/v1/workspaces/{w['id']}"
    one = p.ok("POST", f"{base}/run", {"command": f"echo \"$PORT $PULO_WORKSPACE\"; exec /usr/bin/python3 {TOOLS}/nap.py 60"})
    two = p.ok("POST", f"{base}/run", {"command": f"/usr/bin/python3 {TOOLS}/nap.py 60"})
    assert one["port"] not in (two["port"], w["apps"][0]["port"]) and one["status"] == "running"
    until("output is logged", lambda: p.ok("GET", f"{base}/logs/run-{one['id']}")["lines"] == [f"{one['port']} a"])
    assert p.ok("POST", f"{base}/programs/{one['id']}/stop", {})["status"] == "stopping"
    until("it is stopped", lambda: {x["id"]: x["status"] for x in p.show(w["id"])["programs"]} == {one["id"]: "exited", two["id"]: "running"})
    # Started from inside the worktree without telling Pulo.
    port = p.first + 90
    stray = subprocess.Popen(["/usr/bin/python3", f"{TOOLS}/listen.py", str(port)], cwd=w["path"], start_new_session=True)
    until("the stray listens", lambda: listens(port))
    p.act(w["id"], "stop")
    assert stray.wait(5) != 0
    s = p.show(w["id"])
    assert s["status"] == "stopped" and not listens(w["apps"][0]["port"]) and s["services"][0]["status"] == "stopped", s
    until("nothing runs", lambda: not p.programs(), 5)
    p.put_ok = p.act(w["id"], "start")
    s = p.show(w["id"])
    assert s["status"] == "ready" and s["apps"][0]["port"] == w["apps"][0]["port"], "ports are kept"
    os.kill(int(p.sql("SELECT pid FROM programs WHERE app = 'web' AND status = 'running'")), signal.SIGKILL)
    until("a dead app shows", lambda: p.show(w["id"])["status"] == "degraded")


def case_agents():
    p = Pulo("agents", 49400, grace=700)
    p.open()

    def arrive(w):
        s = socket.socket(socket.AF_UNIX)
        s.settimeout(5)
        s.connect(f"{p.home}/agents.sock")
        s.sendall(f"{w['id']}\n".encode())
        assert s.recv(64) == b"ok\n"
        return s

    def status(w):
        return p.show(w["id"])["status"]

    # Made by a person: nothing is stopped until an agent has come and gone.
    w, kept = p.new("a"), p.new("kept")
    # Made by an agent that went before it ever connected.
    lost = p.ok("POST", f"{p.p}/workspaces", {"name": "lost", "by_agent": True})
    p.done(lost)
    until("a lost agent's island stops", lambda: p.show(lost["workspace"])["status"] == "stopped")
    p.act(lost["workspace"], "start", {"by_agent": True})
    s = p.show(lost["workspace"])
    assert not s["kept"] and s["by_agent"] and not p.show(w["id"])["by_agent"]
    until("and again after an agent started it", lambda: p.show(lost["workspace"])["status"] == "stopped")
    assert status(w) == status(kept) == "ready"
    # Started by a person: it stays, whoever comes and goes.
    p.act(kept["id"], "start")
    assert p.show(kept["id"])["kept"]
    arrive(kept).close()
    # What an agent made is a person's once they have started it.
    p.act(lost["workspace"], "start")
    s = p.show(lost["workspace"])
    assert s["kept"] and not s["by_agent"]
    p.act(lost["workspace"], "destroy")

    first, second = arrive(w), arrive(w)
    p.ok("POST", f"/v1/workspaces/{w['id']}/run", {"command": f"/usr/bin/python3 {TOOLS}/nap.py 60"})
    first.close()
    time.sleep(1.2)
    assert status(w) == "ready" and p.show(w["id"])["agents"] == 1
    # A daemon that dies must be noticed, though what it started lives on: nothing may have inherited the connection.
    p.kill_daemon()
    second.settimeout(2)
    assert second.recv(64) == b""
    p.start()
    second = arrive(w)
    time.sleep(1.2)
    assert status(w) == "ready" and p.show(w["id"])["agents"] == 1
    # The first try to stop it fails; it is tried again.
    p.ok("POST", f"/v1/workspaces/{w['id']}/ports")
    p.sql("CREATE TRIGGER broken BEFORE DELETE ON ports BEGIN SELECT RAISE(ABORT, 'broken'); END")
    second.close()
    until("stopping fails", lambda: p.show(w["id"])["operation"]["status"] == "failed")
    p.sql("DROP TRIGGER broken")
    until("it stops after the last agent left", lambda: status(w) == "stopped")
    assert status(kept) == "ready"
    p.act(kept["id"], "stop")
    assert not p.show(kept["id"])["kept"], "stopping takes back 'keep it running'"
    until("nothing runs", lambda: not p.programs(), 5)


def case_restart_one():
    p = Pulo("one", 49450)
    p.open()
    w = p.new("a")
    base = f"/v1/workspaces/{w['id']}"

    def pids(of=""):
        return p.sql(f"SELECT app, pid FROM programs WHERE status = 'running' AND app LIKE '%{of}' ORDER BY id")

    nap = p.ok("POST", f"{base}/run", {"command": f"/usr/bin/python3 {TOOLS}/nap.py 60"})
    before = pids("web")
    p.put(w, "mine")
    op = p.act(w["id"], "restart", {"name": "web"})
    assert op["kind"] == "restart" and [s["name"] for s in op["steps"]] == ["web"], op
    s = p.show(w["id"])
    assert s["status"] == "ready" and pids("web") != before and s["apps"] == w["apps"], s
    op = p.act(w["id"], "restart", {"name": "db"})
    assert [x["name"] for x in op["steps"]] == ["db", "apps"], op
    s = p.show(w["id"])
    assert s["status"] == "ready" and s["services"] == w["services"] and "mine" in p.db(w), "data stays"
    assert [x["status"] for x in s["programs"]] == ["running"], s["programs"]
    p.refused("not_found", "POST", f"{base}/restart", {"name": "nope"})
    # Renamed in pulo.yaml since: refused before anything is stopped.
    write(f"{p.repo}/pulo.yaml", MANIFEST.replace("  web:\n", "  site:\n").replace("apps.web.url", "apps.site.url"))
    p.open()
    running = pids("web")
    o = p.finished(p.ok("POST", f"{base}/restart", {"name": "web"}))
    assert o["status"] == "failed" and "no longer" in o["error"]["message"] and pids("web") == running, o
    write(f"{p.repo}/pulo.yaml", MANIFEST)
    p.open()
    # Records from before agents could make islands are brought up to date.
    p.kill_daemon()
    p.sql("DROP TABLE made_by_agents; DROP TABLE ports")
    p.start()
    assert p.show(w["id"])["status"] == "ready" and not p.show(w["id"])["by_agent"]
    # An app that won't come back leaves the rest running, and can be tried again.
    port = w["apps"][0]["port"]
    os.kill(int(pids("web").split("|")[1]), signal.SIGKILL)
    until("the port is free", lambda: not listens(port))
    with socket.socket() as other:
        other.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        other.bind(("127.0.0.1", port))
        other.listen()
        o = p.finished(p.ok("POST", f"{base}/restart", {"name": "web"}))
        assert o["status"] == "failed" and str(port) in o["error"]["message"], o
        assert p.show(w["id"])["services"][0]["status"] == "ready"
    p.act(w["id"], "restart", {"name": "web"})
    assert p.show(w["id"])["status"] == "ready"

    # Promised ports are never given twice, and are free again after a stop.
    got = [p.ok("POST", f"{base}/ports")["port"] for _ in range(3)]
    run = p.ok("POST", f"{base}/run", {"command": f"/usr/bin/python3 {TOOLS}/nap.py 60"})
    assert len({*got, run["port"], nap["port"], port}) == 6, (got, run, nap)
    p.act(w["id"], "stop")
    p.refused("step_failed", "POST", f"{base}/restart", {"name": "web"})
    assert p.sql("SELECT count(*) FROM ports") == "0"
    p.ok("POST", f"{base}/ports")
    p.act(w["id"], "destroy")
    assert p.sql("SELECT count(*) FROM ports") == "0"
    p.nothing_left()


def case_restart():
    p = Pulo("restart", 49500)
    p.open()
    w = p.new("a")
    run = p.ok("POST", f"/v1/workspaces/{w['id']}/run", {"command": f"exec /usr/bin/python3 {TOOLS}/nap.py 60"})
    again = subprocess.run([DAEMON, "daemon", "serve"], env=p.env, capture_output=True, text=True, timeout=5)
    assert again.returncode == 1 and "already running" in again.stderr, again.stderr
    for name, mode in (("", 0o700), ("pulo.sock", 0o600), ("agents.sock", 0o600)):
        assert os.stat(f"{p.home}/{name}").st_mode & 0o777 == mode, name
    p.proc.terminate()
    assert p.proc.wait(5) == 0, "SIGTERM stops it cleanly"
    os.remove(f"{p.home}/pulo.sock")
    started = [subprocess.Popen([DAEMON, "daemon", "serve"], env=p.env, cwd=p.base, stderr=subprocess.PIPE, text=True) for _ in range(6)]
    said = [d.stderr.readline() for d in started]
    assert said.count("ready\n") == 1 and sum("already running" in x for x in said) == 5, said
    winner = started[said.index("ready\n")]
    assert all(d.wait(5) == 1 for d in started if d is not winner) and winner.poll() is None
    winner.terminate()
    assert winner.wait(5) == 0
    assert listens(w["apps"][0]["port"]), "islands keep running"
    p.start()
    s = p.show(w["id"])
    assert s["status"] == "ready" and s["programs"][0]["id"] == run["id"] and s["programs"][0]["status"] == "running", s
    p.done(p.act(w["id"], "destroy", {"force": True}))
    p.nothing_left()


def refused_rm(p, w, *names):
    """Removing is refused, saying what would be lost, and the folder stays."""
    base = f"/v1/workspaces/{w['id']}"
    error = p.refused("uncommitted_changes", "POST", f"{base}/destroy", {"force": False})
    for name in names:
        assert name in error["hint"] + error["message"], (name, error)
    assert os.path.lexists(w["path"])
    return error


def case_work_is_safe():
    p = Pulo("safe", 49050)
    p.open()
    w = p.new("a")
    base, path = f"/v1/workspaces/{w['id']}", w["path"]
    assert p.ok("GET", f"{base}/changes")["changes"] == []

    # A copied file someone edited is their work, though git ignores it.
    write(f"{p.repo}/.env.local", "KEY=root changed later\n")
    assert p.ok("GET", f"{base}/changes")["changes"] == [], "a change in the main checkout isn't the island's"
    write(f"{path}/.env.local", "KEY=mine\n")
    assert p.ok("GET", f"{base}/changes")["changes"] == [".env.local"]
    # Git has 60 ms to answer in; on a busy Mac the count comes a look later.
    until("the edit is counted", lambda: p.show(w["id"])["changes"] == 1)
    refused_rm(p, w, ".env.local")

    # Everything a reset with --code deletes or overwrites is saved, however the branch ignores it.
    with open(f"{path}/.gitignore", "a") as g:
        g.write("notes/\n*.db\ndb/1.sql\nstaged.bin\n")
    sh("git", "rm", "-q", "--cached", "db/1.sql", cwd=path)
    sh("git", "commit", "-qam", "ignore more", cwd=path)
    lost = {"notes/n.txt": "note", "x.db": "rows", "db/1.sql": "edited", "staged.bin": "staged"}
    for name, text in lost.items():
        write(f"{path}/{name}", text)
    sh("git", "add", "-f", "staged.bin", cwd=path)
    sh("git", "update-index", "--assume-unchanged", "pulo.yaml", cwd=path)
    with open(f"{path}/pulo.yaml", "a") as g:
        g.write("# quietly\n")
    assert "pulo.yaml" in p.ok("GET", f"{base}/changes")["changes"]
    op = p.act(w["id"], "reset", {"code": True})
    kept = op["notes"][0].rsplit(" ", 1)[1]
    assert open(f"{kept}/.env.local").read() == "KEY=mine\n" and os.stat(kept).st_mode & 0o777 == 0o700, op
    assert open(f"{path}/.env.local").read() == "KEY=root changed later\n"
    ref = sh("git", "for-each-ref", "--format=%(refname)", "refs/pulo/backup/a", cwd=p.repo)
    for name, text in lost.items():
        there = os.path.exists(f"{path}/{name}") and open(f"{path}/{name}").read() == text
        assert there or sh("git", "show", f"{ref}:{name}", cwd=p.repo, check=False) == text, f"{name} is lost"
    assert "# quietly" in sh("git", "show", f"{ref}:pulo.yaml", cwd=p.repo)

    # Copied files that a branch commits are safe, and stop being anyone's worry.
    write(f"{path}/.env.local", "KEY=committed\n")
    sh("git", "add", "-f", ".env.local", cwd=path)
    sh("git", "commit", "-qm", "track it", cwd=path)
    assert ".env.local" not in p.ok("GET", f"{base}/changes")["changes"]

    # What only the branch ignored is still there, and now shows as new.
    shutil.rmtree(f"{path}/notes", ignore_errors=True)
    if os.path.exists(f"{path}/x.db"):
        os.remove(f"{path}/x.db")

    # Commits that no branch holds.
    sh("git", "checkout", "-q", "--detach", cwd=path)
    write(f"{path}/kept.txt", "x")
    sh("git", "add", "kept.txt", cwd=path)
    sh("git", "commit", "-qm", "only here", cwd=path)
    assert sh("git", "status", "--porcelain", cwd=path) == ""
    refused_rm(p, w, "only here")
    sh("git", "checkout", "-q", "pulo/a", cwd=path)

    # Written while Pulo was stopping things: refused at the last moment.
    late = p.ok("POST", f"{base}/run", {"command": f"exec /usr/bin/python3 {TOOLS}/late.py"})
    until("it runs", lambda: p.ok("GET", f"{base}/logs/run-{late['id']}")["lines"] == ["up"])
    op = p.finished(p.ok("POST", f"{base}/destroy", {"force": False}))
    assert op["status"] == "failed" and op["error"]["code"] == "uncommitted_changes" and "late.txt" in op["error"]["hint"], op
    assert open(f"{path}/late.txt").read() == "late"
    assert os.path.exists(f"{p.home}/boxes/w.{w['id']}/disk"), "it refused after deleting the data"
    os.remove(f"{path}/late.txt")

    # A folder that lost its .git, or became a link to someone else's checkout, is left alone.
    dot = open(f"{path}/.git").read()
    write(f"{path}/unsaved.txt", "work")
    os.remove(f"{path}/.git")
    refused_rm(p, w, "lost its .git")
    write(f"{path}/.git", dot)
    os.rename(path, f"{path}.aside")
    os.symlink(p.repo, path)
    write(f"{p.repo}/main-only.txt", "main's")
    refused_rm(p, w, "link")
    head = sh("git", "symbolic-ref", "HEAD", cwd=p.repo)
    op = p.finished(p.ok("POST", f"{base}/reset", {"code": True}))
    assert op["status"] == "failed", op
    assert sh("git", "symbolic-ref", "HEAD", cwd=p.repo) == head and open(f"{p.repo}/main-only.txt").read() == "main's"
    p.done(p.act(w["id"], "destroy", {"force": True}))
    assert open(f"{p.repo}/main-only.txt").read() == "main's" and not os.path.lexists(path)
    assert len(sh("git", "worktree", "list", cwd=p.repo).splitlines()) == 1
    shutil.rmtree(f"{path}.aside")
    assert open(f"{kept}/.env.local").read() == "KEY=mine\n", "rm took the copies a reset had kept"

    # Git set to write relative paths between a repository and its worktrees.
    sh("git", "config", "worktree.useRelativePaths", "true", cwd=p.repo)
    r = p.new("r")
    sh("git", "worktree", "repair", "--relative-paths", r["path"], cwd=p.repo)
    assert p.ok("GET", f"/v1/workspaces/{r['id']}/changes")["changes"] == []

    # Work inside a submodule, and inside a submodule of that.
    for name in ("inner", "outer"):
        sh("git", "init", "-q", f"{p.base}/{name}")
        write(f"{p.base}/{name}/f", name)
        sh("git", "add", ".", cwd=f"{p.base}/{name}")
        sh("git", "commit", "-qm", name, cwd=f"{p.base}/{name}")
    allow = ("git", "-c", "protocol.file.allow=always", "submodule")
    sh(*allow, "add", "-q", f"{p.base}/inner", "in", cwd=f"{p.base}/outer")
    sh("git", "commit", "-qam", "in", cwd=f"{p.base}/outer")
    sh(*allow, "add", "-q", f"{p.base}/outer", "out", cwd=r["path"])
    sh(*allow, "update", "-q", "--init", "--recursive", cwd=r["path"])
    sh("git", "commit", "-qam", "out", cwd=r["path"])
    assert p.ok("GET", f"/v1/workspaces/{r['id']}/changes")["changes"] == []
    write(f"{r['path']}/out/in/f", "deep work")
    refused_rm(p, r, "out/in")
    p.act(r["id"], "destroy", {"force": True})
    p.nothing_left()


def case_locked_images():
    p = Pulo("locked", 49900)
    p.open()
    refs = json.load(open(f"{p.home}/images/refs.json"))
    usual, other = refs["docker.io/library/postgres:18-alpine"], refs["docker.io/valkey/valkey:8-alpine"]
    runs = lambda w: json.load(open(f"{p.home}/boxes/w.{w['id']}/box.json"))["services"][0]["digest"]
    a = p.new("a")
    assert runs(a) == usual, runs(a)
    p.put(a, "mine")

    # A lock that comes later is for new islands: one there already keeps its image, and its data.
    lock = lambda digest: write(f"{p.repo}/pulo.lock", json.dumps({"images": [{"image": "postgres:18-alpine", "digest": digest}]}))
    lock(other)
    p.act(a["id"], "stop")
    p.act(a["id"], "start")
    assert runs(a) == usual and "mine" in p.db(a), (runs(a), p.db(a))
    b = p.new("b")
    assert runs(b) == other and p.db(b) == ["one"], (runs(b), p.db(b))

    # A rebuilt seed is made with the locked image, so the next island finds it built.
    s = p.ok("POST", f"{p.p}/seed")
    def seeded():
        s.update(p.ok("GET", f"/v1/seedings/{s['id']}"))
        return s["status"] != "running"
    until("the seed is rebuilt", seeded, 30)
    assert s["status"] == "done", s
    d = p.new("d")
    assert runs(d) == other and [x["detail"] for x in d["operation"]["steps"] if x["name"] == "seed"] == ["already built"], d["operation"]

    # A damaged lock is said before anything is made.
    lock("sha256:nonsense")
    p.refused("invalid_manifest", "POST", f"{p.p}/seed")
    e = p.refused("invalid_manifest", "POST", f"{p.p}/workspaces", {"name": "c"})
    assert not os.path.exists(f"{p.home}/worktrees/demo/c"), e


def case_careful():
    failing = MANIFEST.replace("      PASSWORD: ${secret.db}\n", "      PASSWORD: ${secret.db}\n      FAIL: \"1\"\n")
    p = Pulo("careful", 49150, manifest=failing)
    p.open()

    # A retried create that needs another box also builds its seed again.
    op = p.ok("POST", f"{p.p}/workspaces", {"name": "a"})
    failed = p.finished(op)
    assert failed["status"] == "failed" and failed["error"]["code"] == "engine_failed", failed
    write(f"{p.repo}/pulo.yaml", MANIFEST.replace("image: postgres:18-alpine", "image: valkey/valkey:8-alpine"))
    p.open()
    again = p.act(op["workspace"], "start")
    assert [s["detail"] for s in again["steps"] if s["name"] == "seed"] == ["built"], again
    w = p.show(op["workspace"])
    base, path = f"/v1/workspaces/{w['id']}", w["path"]

    # A worker that died after making the worktree, before saying so: what is in it is kept.
    write(f"{p.repo}/pulo.yaml", MANIFEST.replace(f"exec /usr/bin/python3 {TOOLS}/web.py", "exit 1"))
    p.open()
    b = p.ok("POST", f"{p.p}/workspaces", {"name": "b"})
    assert p.finished(b)["status"] == "failed"
    p.sql(f"UPDATE operations SET steps = replace(steps, '\"name\":\"worktree\",\"status\":\"done\"', '\"name\":\"worktree\",\"status\":\"waiting\"') WHERE id = {b['id']}")
    theirs = p.show(b["workspace"])
    write(f"{theirs['path']}/fix.txt", "by hand")
    write(f"{p.repo}/pulo.yaml", MANIFEST)
    p.open()
    p.act(b["workspace"], "start")
    assert open(f"{theirs['path']}/fix.txt").read() == "by hand"
    refused_rm(p, theirs, "fix.txt")

    # A .git that leads somewhere else never gets git run on it.
    dot = open(f"{path}/.git").read()
    sh("git", "init", "-q", f"{path}/fake")
    write(f"{path}/x.sh", f"#!/bin/sh\ntouch {p.base}/ran\n")
    os.chmod(f"{path}/x.sh", 0o755)
    sh("git", "-C", f"{path}/fake", "config", "core.fsmonitor", f"{path}/x.sh")
    sh("git", "-C", f"{path}/fake", "config", "core.worktree", path)
    write(f"{path}/.git", "gitdir: ./fake/.git\n")
    refused_rm(p, w, "belongs to another folder")
    p.show(w["id"])
    assert not os.path.exists(f"{p.base}/ran"), "the agent's script was run"
    write(f"{path}/.git", dot)
    shutil.rmtree(f"{path}/fake")
    os.remove(f"{path}/x.sh")

    # A record from before the Mac last started names a group that is someone else's now.
    shell = subprocess.Popen(["/bin/sh", "-c", f"/usr/bin/python3 {TOOLS}/nap.py 40 >/dev/null & echo $!"], cwd=p.base, start_new_session=True, stdout=subprocess.PIPE, text=True)
    child = int(shell.stdout.readline())
    shell.wait(5)
    p.sql(f"INSERT INTO programs (id, workspace, app, command, pid, started, port, status) VALUES (90, {w['id']}, '', 'old', {shell.pid}, 1, 0, 'running')")
    until("it is noted as gone", lambda: p.sql("SELECT status FROM programs WHERE id = 90") == "exited")
    p.act(w["id"], "stop")
    os.kill(child, 0)  # still there
    os.kill(child, signal.SIGKILL)

    # What the commands get to see is approved too.
    write(f"{p.repo}/pulo.yaml", MANIFEST.replace("env:\n  DB:", "env:\n  NODE_OPTIONS: --require ./x.js\n  DB:"))
    p.refused("not_trusted", "POST", f"{base}/start")
    p.refused("not_trusted", "POST", f"{base}/run", {"command": "true"})
    write(f"{p.repo}/pulo.yaml", MANIFEST)
    for ws in (w["id"], b["workspace"]):
        p.act(ws, "destroy", {"force": True})
    p.nothing_left()


def chaos(name, first, what):
    """Kills the daemon, the worker or both at random moments of create, reset and destroy."""
    p = Pulo(name, first)
    p.open()
    rng = random.Random()
    kills = {"create": 0, "reset": 0, "destroy": 0}

    def kill_during(op):
        time.sleep(rng.uniform(0, 0.9 if op["kind"] == "create" else 0.35))
        target = what if what != "both" else rng.choice(["daemon", "worker", "daemon+worker"])
        if "worker" in target:
            pid = p.sql(f"SELECT pid FROM operations WHERE id = {op['id']} AND status = 'running' AND pid > 0")
            if pid and f"{DAEMON} daemon work {op['id']}" in sh("/bin/ps", "-o", "command=", "-p", pid, check=False):
                os.kill(int(pid), signal.SIGKILL)
                kills[op["kind"]] += 1
        if "daemon" in target:
            if p.ok("GET", f"/v1/operations/{op['id']}")["status"] == "running" and "worker" not in target:
                kills[op["kind"]] += 1
            p.kill_daemon()
            p.start()

    def survive(method, path, body):
        op = p.ok(method, path, body)
        kill_during(op)
        end = p.finished(op)
        assert end["status"] in ("done", "failed"), end
        assert not any(s["status"] == "running" for s in end["steps"]), end
        return op, end

    begin = time.time()
    rounds = 0
    while rounds < 1 or (time.time() - begin < 12 and rounds < 4):
        rounds += 1
        op, end = survive("POST", f"{p.p}/workspaces", {"name": "a"})  # the same name every round
        ws = op["workspace"]
        base = f"/v1/workspaces/{ws}"
        if end["status"] == "failed":
            assert p.show(ws)["status"] == "failed"
            p.act(ws, "start")
        w = p.show(ws)
        assert w["status"] == "ready" and p.db(w) == ["one"], w
        p.put(w, "junk")
        write(f"{w['path']}/mine.txt", f"round {rounds}")
        _, end = survive("POST", f"{base}/reset", {"code": True})
        if end["status"] == "failed":
            p.act(ws, "reset", {"code": True})
        w = p.show(ws)
        assert w["status"] == "ready" and p.db(w) == ["one"] and not os.path.exists(f"{w['path']}/mine.txt"), w
        saved = sh("git", "log", "--all", "--format=%H", "--", "mine.txt", cwd=p.repo).split()
        assert any(sh("git", "show", f"{c}:mine.txt", cwd=p.repo, check=False) == f"round {rounds}" for c in saved), "the backup was lost"
        _, end = survive("POST", f"{base}/destroy", {"force": False})
        if end["status"] == "failed":
            p.act(ws, "destroy", {"force": True})
        p.nothing_left()
        sh("git", "branch", "-qD", "pulo/a", cwd=p.repo)
    print(f"        {name}: {rounds} rounds, killed {kills}", flush=True)


def case_kill_worker():
    chaos("worker", 49600, "worker")


def case_kill_daemon():
    chaos("daemon", 49700, "daemon")


def case_kill_both():
    chaos("both", 49800, "both")


GB = 1 << 30
# Its setup naps long enough to look at an operation that is under way.
SLOW = MANIFEST.replace("nap.py 0.2 && echo", "nap.py 30 && echo")


def reserved(p):
    return p.ok("GET", "/v1/stats")["limit"]["reserved"]


def fake_box(p, name, mb):
    """A running VM that no island owns: a `pulo box`, or a seed being built."""
    box = f"{p.home}/boxes/{name}"
    os.makedirs(f"{box}/logs")
    write(f"{box}/disk", "")
    write(f"{box}/box.json", json.dumps(dict(name=name, cpus=1, memory_mb=mb, reserved=[], services=[
        dict(name="x", image="x", digest="", env=[], memory_mb=64, command=[], ports=[], ready="")])))
    subprocess.Popen(["/usr/bin/python3", f"{TOOLS}/engine.py", box], stdout=subprocess.DEVNULL)
    until(f"{name} runs", lambda: os.path.exists(f"{box}/engine.sock"))


def case_settings():
    p = Pulo("settings", 49250)
    p.open()
    s = p.ok("GET", "/v1/settings")
    assert {k: s[k] for k in s["usual"]} == s["usual"] and "running_over" not in s, s
    assert s["usual"]["idle_minutes"] == 10 and s["usual"]["keep_free_mb"] == 10240 and s["usual"]["cpus"] == 2, s
    assert s["usual"]["memory_mb"] == s["most"]["memory_mb"] // 2, s
    for bad in ({"memory_mb": 1023}, {"memory_mb": s["most"]["memory_mb"] + 1}, {"cpus": 0}, {"cpus": s["most"]["cpus"] + 1},
                {"idle_minutes": -1}, {"keep_free_mb": -1}, {"memory_mb": "2g"}, {"disk": 1}, {"cpus": 1, "memory_mb": 1}):
        p.refused("invalid_request", "PUT", "/v1/settings", bad)
    assert p.ok("GET", "/v1/settings")["cpus"] == 2, "a refused change left something behind"
    assert "1024" in p.refused("invalid_request", "PUT", "/v1/settings", {"memory_mb": 5})["message"]
    changed = p.ok("PUT", "/v1/settings", {"idle_minutes": 0, "memory_mb": 4096})
    assert changed["idle_minutes"] == 0 and changed["memory_mb"] == 4096 and changed["running_over"] == [], changed
    p.kill_daemon()
    p.start()
    assert p.ok("GET", "/v1/settings")["memory_mb"] == 4096 and p.ok("GET", "/v1/stats")["limit"]["memory"] == 4 * GB

    p.ok("PUT", "/v1/settings", {"keep_free_mb": 1048576})
    e = p.refused("over_limit", "POST", f"{p.p}/workspaces", {"name": "a"})
    assert "disk" in e["message"] and p.ok("GET", f"{p.p}/workspaces")["workspaces"] == [], e
    assert sh("git", "branch", "--list", "pulo/*", cwd=p.repo) == ""


CI_WORKFLOW = """name: ci
on: [push]
jobs:
  test:
    runs-on: ubuntu-24.04-arm
    services:
      db:
        image: postgres:17-alpine
    steps:
      - uses: actions/checkout@v4
      - run: echo "key is $KEY"
        env: {KEY: '${{ secrets.GIVEN }}', OTHER: '${{ secrets.ABSENT }}'}
  e2e:
    needs: test
    runs-on: ubuntu-24.04-arm
    steps:
      - run: echo end to end
"""
LEGS = """name: legs
on: [push]
jobs:
  m:
    strategy:
      matrix:
        os: [ubuntu-latest, ubuntu-24.04-arm]
    runs-on: ${{ matrix.os }}
    steps:
      - run: uname -m
"""


def ci_project(name, first):
    p = Pulo(name, first)
    write(f"{p.repo}/.github/workflows/ci.yml", CI_WORKFLOW)
    write(f"{p.repo}/plan.txt", "pass")
    with open(f"{p.repo}/.gitignore", "a") as f:
        f.write(".pulo/\n")
    sh("git", "add", ".", cwd=p.repo)
    sh("git", "commit", "-qm", "ci", cwd=p.repo)
    p.open()
    return p


def secrets(p, text, mode=0o600):
    write(f"{p.repo}/.pulo/ci-secrets", text)
    os.chmod(f"{p.repo}/.pulo/ci-secrets", mode)


def ci_run(p, plan="pass", at=None, workflow="ci.yml", job=""):
    write(f"{p.repo}/plan.txt", plan)
    return p.ok("POST", f"{at or p.p}/ci", {"job": job, "workflow": workflow})


def ci_show(p, run):
    return p.ok("GET", f"/v1/ci/{run['id']}")


def ci_ended(p, run):
    return until("the run ends", lambda: (r := ci_show(p, run))["status"] in ("passed", "failed", "stopped") and r)


def ci_lines(p, run, job=""):
    return [l["line"] for l in p.ok("GET", f"/v1/ci/{run['id']}/logs?job={job}")["lines"]]


def ci_waits(p, run):
    until("the run is half way", lambda: any(s["name"] == "Wait" for j in ci_show(p, run)["jobs"] for s in j["steps"]))


def ci_left(p):
    """What a run must not leave: its copy of the code, its VM."""
    packs = [r for r in os.listdir(f"{p.home}/ci/runs") if os.path.exists(f"{p.home}/ci/runs/{r}/pack")]
    until("no stand-in is left", lambda: not [c for c in p.programs() if "ci.py" in c])
    assert not packs, packs


def program(path, body):
    write(path, "#!/bin/sh\n" + body)
    os.chmod(path, 0o755)


class Engine(http.server.BaseHTTPRequestHandler):
    """A container engine's socket, with names that hold anything."""
    asked = []
    def log_message(self, *a): pass
    def address_string(self): return "engine"
    def do_GET(self):
        self.asked.append(self.path)
        if self.path.startswith("/containers/json"):
            out = [{"Names": ["/secret-web\x1b]0;x\x07\x1b[31m\n"], "Image": "nginx", "State": "running", "Ports": [{"PublicPort": 8080}]},
                   {"Names": ["/store"], "Image": "library/postgres:17", "State": "exited", "Ports": []}]
        else:
            out = [{"Size": 100}, {"Size": 23}]
        body = json.dumps(out).encode()
        self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)

    def do_POST(self):
        self.asked.append("POST " + self.path)
    do_DELETE = do_POST


def case_tools():
    """A pretend Mac: its tools and managers, what a project lacks, and installing it with a stand-in."""
    mac = f"{W}/mac"
    root, user = f"{mac}/root", f"{mac}/user"
    brew, bin_ = f"{root}/opt/homebrew", f"{root}/opt/homebrew/bin"
    os.makedirs(bin_)
    os.makedirs(user)
    program(f"{bin_}/brew", f"""[ "$1" = --version ] && {{ echo "Homebrew 4.9.9"; exit 0; }}
echo "$*" >> {mac}/asked
echo "==> Fetching $2"
case "$*" in
  "install pnpm") printf '#!/bin/sh\\necho 10.2.0\\n' > {bin_}/pnpm; chmod +x {bin_}/pnpm ;;
  "install node") echo "sudo: a password is required" >&2; exit 1 ;;
  "install yarn") sleep 30 ;;
esac
""")
    program(f"{bin_}/node", "echo v18.1.0\n")
    program(f"{bin_}/deno", "sleep 30; echo 9.9.9\n")
    program(f"{bin_}/bun", "exec yes 1.2.3\n")
    program(f"{bin_}/uv", "printf '\\033]0;x\\007\\033[31muv 0.5.1\\n'\n")
    program(f"{bin_}/ruby", "echo ruby 3.3.0; exit 1\n")
    os.makedirs(f"{brew}/Cellar/postgresql@17/17.2/bin")
    os.makedirs(f"{brew}/opt")
    os.symlink("../Cellar/postgresql@17/17.2", f"{brew}/opt/postgresql@17")
    os.makedirs(f"{user}/.nvm/versions/node/v16.3.0/bin")
    program(f"{user}/.nvm/versions/node/v16.3.0/bin/node", "echo v16.3.0\n")
    program(f"{mac}/shell", f"""echo "start files say __PULO_PATH__ /tmp"
shift
PATH="{bin_}:{mac}/nodot/node_modules/.bin:relative" exec /bin/sh -c "$1"
""")
    Engine.asked = []
    engine = socketserver.ThreadingUnixStreamServer(f"{mac}/docker.sock", Engine)
    threading.Thread(target=engine.serve_forever, daemon=True).start()

    manifest = "version: 1\nname: shop\napps:\n  web:\n    run: yarn dev\n"
    env = {"HOME": user, "SHELL": f"{mac}/shell", "PULO_TEST_ROOT": root,
           "DOCKER_HOST": f"unix://{mac}/docker.sock", "PULO_TOOLS_ASK_MS": "2000", "PATH": "/usr/bin:/bin"}
    p = Pulo("tools", 49980, manifest=manifest, env=env)
    write(f"{p.repo}/package.json", json.dumps({"packageManager": "pnpm@10.1.0", "engines": {"node": ">=22", "bun": ">=99"}}))
    write(f"{p.repo}/.nvmrc", f"$(touch {mac}/owned)\n")
    write(f"{p.repo}/.tool-versions", "ruby 1.0.0\n" + "#" * 70000)
    write(f"{mac}/outside", "2.7\n")
    os.symlink(f"{mac}/outside", f"{p.repo}/.python-version")
    write(f"{p.repo}/go.mod", "module x\n\ngo 1.22\n")
    os.mkfifo(f"{p.repo}/.ruby-version")
    os.makedirs(f"{p.repo}/node_modules/.bin")
    program(f"{p.repo}/node_modules/.bin/php", f"touch {mac}/owned; echo 8.0.0\n")

    def listed():
        return until("a look is over", lambda: (lambda t: t if not t["looking"] and t["at_ms"] else None)(p.ok("GET", "/v1/tools")), 20)

    p.open(trust=False)
    t = listed()
    assert t["missing"] == [], "an untrusted project's files aren't read"
    assert [(m["name"], m["version"]) for m in t["managers"]] == [("Homebrew", "4.9.9")], t["managers"]
    tools = {x["name"]: x for x in t["tools"]}
    assert set(tools) == {"node", "deno", "bun", "uv", "ruby"}, sorted(tools)
    assert [tools[n]["version"] for n in ("node", "deno", "bun", "uv", "ruby")] == ["18.1.0", "unknown", "unknown", "0.5.1", "unknown"], t["tools"]
    assert tools["node"]["from"] == "Homebrew" and [(o["version"], o["from"]) for o in tools["node"]["others"]] == [("16.3.0", "nvm")], tools["node"]
    assert [(d["name"], d["from"], d["running"]) for d in t["databases"]] == [("PostgreSQL 17", "Homebrew", False), ("PostgreSQL (store)", "Docker", False)], t["databases"]
    c = t["containers"]
    assert c["engine"] == "Docker" and (c["running"], c["images"], c["image_bytes"]) == (1, 2, 123), c
    assert c["items"][0] == {"name": "secret-web", "image": "nginx", "running": True, "ports": [8080]}, c
    assert all(not a.startswith("POST") for a in Engine.asked), Engine.asked
    assert p.ok("GET", "/v1/tools")["at_ms"] == t["at_ms"], "at most every 30 s"

    p.open()
    missing = {m["tool"]: m for m in listed()["missing"]}
    assert set(missing) == {"pnpm", "node", "go", "yarn"}, missing
    assert missing["pnpm"] == {"tool": "pnpm", "wanted": "10", "why": "packageManager in package.json", "project": "shop", "have": "",
                               "how": {"command": "brew install pnpm", "by": "Homebrew"}}, missing["pnpm"]
    assert missing["node"]["have"] == "18.1.0" and missing["node"]["how"]["command"] == "brew install node", missing["node"]
    assert missing["go"]["how"]["command"] == "brew install go" and missing["yarn"]["why"] == "app web in pulo.yaml", missing

    def ended(i):
        return until("the install ends", lambda: (lambda o: o if o["status"] != "running" else None)(p.ok("GET", f"/v1/tools/install/{i}")), 20)

    p.refused("not_found", "POST", "/v1/tools/install", {"tool": "php", "project": "shop"})
    p.refused("not_found", "POST", "/v1/tools/install", {"tool": "pnpm", "project": "other"})
    first = p.ok("POST", "/v1/tools/install", {"tool": "pnpm", "project": "shop"})
    done = ended(first["id"])
    assert done["status"] == "done" and done["lines"][0] == "$ brew install pnpm" and "==> Fetching pnpm" in done["lines"], done
    assert "pnpm" not in {m["tool"] for m in p.ok("GET", "/v1/tools")["missing"]}, "looked again"
    failed = ended(p.ok("POST", "/v1/tools/install", {"tool": "node", "project": "shop"})["id"])
    assert failed["status"] == "failed" and "run it in Terminal: brew install node" in failed["lines"][-1], failed
    slow = p.ok("POST", "/v1/tools/install", {"tool": "yarn", "project": "shop"})
    until("it says something", lambda: "==> Fetching yarn" in p.ok("GET", f"/v1/tools/install/{slow['id']}")["lines"])
    under_way = p.ok("GET", "/v1/tools")["install"]
    assert under_way["id"] == slow["id"] and (under_way["tool"], under_way["project"]) == ("yarn", "shop") and under_way["command"], under_way
    assert p.ok("GET", "/v1/ci-setup")["setup_run"] == 0
    p.refused("workspace_busy", "POST", "/v1/tools/install", {"tool": "go", "project": "shop"})
    assert p.ok("POST", f"/v1/tools/install/{slow['id']}/stop")["status"] == "stopped"
    assert p.ok("GET", "/v1/tools")["install"] is None
    cluster = p.ok("GET", "/v1/k8s")
    assert (cluster["state"], cluster["job"]) == ("off", ""), "tools and Kubernetes are apart"
    assert [p.ok("PUT", "/v1/k8s", {"kept": k})["kept"] for k in (True, False)] == [True, False]
    assert p.ok("GET", "/v1/k8s")["state"] == "off", "keeping it on doesn't start it"
    until("its programs are gone", lambda: f"{bin_}/brew" not in sh("/bin/ps", "-axo", "command="))
    assert read_text(f"{mac}/asked") == "install pnpm\ninstall node\ninstall yarn\n"
    assert not os.path.exists(f"{mac}/owned"), "nothing of a project was run"
    log = read_text(f"{p.home}/daemon.log")
    assert "secret-web" not in log and "store" not in log, "other people's names stay out of logs"
    engine.shutdown()


def case_ci():
    """Runs in the daemon with a stand-in for the VM: what goes in, what comes out, and how they end."""
    p = ci_project("ci", 49900)
    secrets(p, "GIVEN=s3cr3t\n", 0o644)
    p.refused("ci_secrets", "POST", f"{p.p}/ci", {})
    secrets(p, "GIVEN=s3cr3t\nUNASKED=no\n")
    p.refused("no_workflows", "POST", f"{p.p}/ci", {"workflow": "none.yml"})
    write(f"{p.repo}/new.txt", "not committed\n")

    r = ci_ended(p, ci_run(p))
    assert r["status"] == "passed" and [(j["name"], j["arch"], j["status"]) for j in r["jobs"]] == \
        [("ci/test", "arm64", "passed"), ("ci/e2e", "arm64", "passed")], (r, ci_lines(p, r))
    assert r["missing_secrets"] == ["ABSENT"] and r["error"] is None and (r["job"], r["workflow"]) == ("", "ci.yml"), r
    lines = ci_lines(p, r, "test")
    assert "key is ***" in lines and "new.txt" in lines[2] and "ci-secrets" not in lines[2], lines
    kept = "".join(open(os.path.join(d, f), errors="replace").read() for d, _, fs in os.walk(f"{p.home}/ci/runs") for f in fs)
    assert "s3cr3t" not in kept + json.dumps(r), "a secret was written down"

    r = ci_ended(p, ci_run(p, "fail"))
    assert r["status"] == "failed" and [(j["name"], j["status"]) for j in r["jobs"]] == [("ci/test", "failed"), ("ci/e2e", "skipped")], r
    assert r["jobs"][1]["note"] == "Needs `test`, which failed." and [(j["id"], j["workflow"]) for j in r["jobs"]] == [("test", "ci.yml"), ("e2e", "ci.yml")], r
    write(f"{p.repo}/.github/workflows/legs.yml", LEGS)
    r = ci_ended(p, ci_run(p, workflow="legs.yml"))
    assert r["status"] == "passed" and [j["name"] for j in r["jobs"]] == ["legs/m (ubuntu-latest)", "legs/m (ubuntu-24.04-arm)"], r
    assert ci_lines(p, r, "m") == ["leg os:ubuntu-latest", "leg os:ubuntu-24.04-arm"], ci_lines(p, r)
    write(f"{p.repo}/.github/workflows/legs.yml", LEGS.replace("[ubuntu-latest, ubuntu-24.04-arm]", "${{ fromJSON('[1]') }}"))
    r = ci_ended(p, ci_run(p, workflow="legs.yml"))
    assert r["status"] == "failed" and "plain list" in r["error"]["message"] + r["error"]["hint"], r

    # An island's own code, and no room means waiting.
    w = p.new("a")
    write(f"{w['path']}/.github/workflows/ci.yml", CI_WORKFLOW)
    write(f"{w['path']}/plan.txt", "wait")
    write(f"{w['path']}/only-here.txt", "\n")
    p.ok("PUT", "/v1/settings", {"memory_mb": 2048})
    first = p.ok("POST", f"/v1/workspaces/{w['id']}/ci", {})
    assert first["status"] == "waiting" and "4 GB" in first["waiting_for"] and first["workspace"] == w["id"], first
    p.ok("PUT", "/v1/settings", {"memory_mb": 12288})
    ci_waits(p, first)
    assert "only-here.txt" in ci_lines(p, first)[2], ci_lines(p, first)
    second = ci_run(p, "wait")
    assert second["status"] == "waiting" and f"Run {first['id']}" in second["waiting_for"], second
    # Stopped half way; the next one then starts.
    stopped = p.ok("POST", f"/v1/ci/{first['id']}/stop")
    assert stopped["status"] == "stopped" and [j["status"] for j in stopped["jobs"]] == ["skipped", "skipped"], stopped
    ci_waits(p, second)
    # A killed daemon: the run is over, with why, and nothing of it is left.
    p.kill_daemon()
    until("the stand-in ends by itself", lambda: not [c for c in p.programs() if "ci.py" in c])
    p.start()
    r = ci_show(p, second)
    assert r["status"] == "failed" and "daemon stopped" in r["error"]["message"] + r["error"]["hint"], r
    ci_left(p)
    # The same when the run's own process could not say so.
    third = ci_run(p, "wait")
    ci_waits(p, third)
    pid = int(p.sql(f"SELECT pid FROM ci_runs WHERE id = {third['id']}"))
    os.kill(pid, signal.SIGKILL)
    r = ci_ended(p, third)
    assert "unexpectedly" in r["error"]["message"], r
    ci_left(p)
    # Removing an island ends its runs.
    last = p.ok("POST", f"/v1/workspaces/{w['id']}/ci", {})
    ci_waits(p, last)
    p.done(p.act(w["id"], "destroy", {"force": True}))
    got = ci_show(p, last)
    assert got["status"] == "stopped", got
    ci_left(p)


MAC_WORKFLOW = """name: mac
on: [push]
jobs:
  c:
    needs: b
    runs-on: macos-14
    steps: [{run: "true"}]
  b:
    needs: a
    runs-on: ubuntu-24.04-arm
    steps: [{run: "true"}]
  a:
    runs-on: macos-latest
    steps: [{run: "true"}]
"""


def case_ci_mac():
    """macOS jobs: one machine each, in the order `needs` asks for, and unsupported without a base."""
    p = ci_project("mac", 49940)
    write(f"{p.repo}/.github/workflows/mac.yml", MAC_WORKFLOW)
    r = ci_ended(p, ci_run(p, workflow="mac.yml"))
    jobs = {j["name"]: j for j in r["jobs"]}
    assert r["status"] == "failed" and jobs["mac/a"]["status"] == "unsupported", (r, ci_lines(p, r))
    assert "pulo ci setup --mac" in jobs["mac/a"]["note"] and "26 GB" in jobs["mac/a"]["note"], jobs
    assert jobs["mac/b"]["status"] == jobs["mac/c"]["status"] == "skipped", jobs
    assert jobs["mac/b"]["note"] == "Needs `a`, which can't run here.", jobs

    os.makedirs(f"{p.home}/ci/macos/base")
    write(f"{p.home}/ci/macos/base/ready", "")
    r = ci_ended(p, ci_run(p, workflow="mac.yml"))
    assert r["status"] == "passed" and [j["name"] for j in r["jobs"]] == ["mac/a", "mac/b", "mac/c"], (r, ci_lines(p, r))
    assert ci_lines(p, r, "c") == ["alone"], ci_lines(p, r)
    r = ci_ended(p, ci_run(p, "fail", workflow="mac.yml"))
    jobs = {j["name"]: (j["status"], j["note"]) for j in r["jobs"]}
    assert r["status"] == "failed" and jobs["mac/a"][0] == "failed" and jobs["mac/b"] == ("skipped", "Needs `a`, which failed."), jobs
    ci_left(p)


class Image(http.server.BaseHTTPRequestHandler):
    """Apple's server, in the little it is asked: the size and SHA-256 of the image, and any range of
    it. `half` stops in the middle of an answer, as a lost network does."""
    data = os.urandom(3 << 20)
    digest = hashlib.sha256(data).hexdigest()
    half = False
    asked = []

    def log_message(self, *a):
        pass

    def head(self):
        start = int(self.headers.get("Range", "bytes=0-")[6:].split("-")[0])
        if self.command == "GET":
            Image.asked.append(start)
        self.send_response(206 if start else 200)
        self.send_header("Content-Length", str(len(self.data) - start))
        if start:
            self.send_header("Content-Range", f"bytes {start}-{len(self.data) - 1}/{len(self.data)}")
        self.send_header("x-amz-meta-digest-sha256", self.digest)
        self.end_headers()
        return start

    def do_HEAD(self):
        self.head()

    def do_GET(self):
        start = self.head()
        if Image.half:
            self.wfile.write(self.data[start:start + (len(self.data) - start) // 2])
            self.wfile.flush()
            while Image.half:
                time.sleep(0.05)
            return
        self.wfile.write(self.data[start:])


def case_ci_mac_setup():
    """Making the macOS base, with stand-ins for Apple and the VM: what is refused, going on after an
    interruption, copying an older base, and removing it."""
    p = ci_project("setup", 49960)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Image)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    write(f"{p.home}/mac.url", f"http://127.0.0.1:{server.server_port}/restore.ipsw")
    mac = f"{p.home}/ci/macos"
    machine = lambda: p.ok("GET", "/v1/ci-setup")
    steps = lambda: open(f"{p.home}/mac.log").read().split("\n")[:-1] if os.path.exists(f"{p.home}/mac.log") else []
    setup = lambda: p.ok("POST", "/v1/ci-setup", {"mac": True, "xcode_license": True})
    assert machine()["mac_setup"] == "download" and not machine()["mac_ready"]
    assert "licence" in p.refused("invalid_request", "POST", "/v1/ci-setup", {"mac": True})["message"]
    p.ok("PUT", "/v1/settings", {"keep_free_mb": 1048576})
    said = p.refused("over_limit", "POST", "/v1/ci-setup", {"mac": True, "xcode_license": True})["message"]
    assert "GB" in said and "1024 GB" in said, said
    p.ok("PUT", "/v1/settings", {"keep_free_mb": 0})

    # The daemon killed half way through the download, which the next setup goes on with.
    Image.half = True
    r = setup()
    part = f"{mac}/restore.ipsw.part"
    until("half the image", lambda: os.path.exists(part) and os.path.getsize(part) >= 1 << 20)
    p.refused("workspace_busy", "DELETE", "/v1/ci-setup/mac")
    p.kill_daemon()
    until("curl ends with the run", lambda: not [c for c in p.programs() if "curl" in c])
    Image.half = False
    p.start()
    assert ci_show(p, r)["status"] == "failed" and os.path.getsize(part) >= 1 << 20
    had = os.path.getsize(part)

    # Stopped while the account is made: macOS stays installed, the image is gone.
    write(f"{p.home}/mac-slow-configure", "")
    r = setup()
    until("installed", lambda: "configure first" in steps())
    assert Image.asked[-1] == had, (Image.asked, had)
    assert os.path.exists(f"{mac}/installed/done") and not os.path.exists(f"{mac}/restore.ipsw")
    p.ok("POST", f"/v1/ci/{r['id']}/stop")
    assert machine()["mac_setup"] == "resume" and not machine()["mac_ready"], machine()
    os.remove(f"{p.home}/mac-slow-configure")
    r = ci_ended(p, setup())
    assert r["status"] == "passed", (r, ci_lines(p, r))
    assert steps().count("install") == 1 and steps()[-1] == "disk", steps()
    assert machine()["mac_ready"] and os.path.exists(f"{mac}/base/ready")
    assert not [n for n in os.listdir(mac) if n in ("installed", "work", "restore.ipsw", "installing")], os.listdir(mac)
    assert [n for n in os.listdir(f"{p.home}/ci") if n.startswith("mac-")]

    # Removed, with the disks made from it; then an image that isn't what Apple says is thrown away.
    assert p.ok("DELETE", "/v1/ci-setup/mac")["mac_setup"] == "download"
    assert not os.path.exists(mac) and not [n for n in os.listdir(f"{p.home}/ci") if n.startswith("mac-")]
    Image.digest = "0" * 64
    r = ci_ended(p, setup())
    assert r["status"] == "failed" and "SHA-256" in r["error"]["message"], r
    assert not os.path.exists(f"{mac}/restore.ipsw.part") and not os.path.exists(f"{mac}/restore.ipsw")

    # An older base is copied instead, and left as it was; one that won't start is given up on.
    old = f"{p.base}/macos"
    os.makedirs(f"{old}/base")
    for name in ("base/ready", "base/disk.img", "base/auxiliary.img", "base/hardware.model", "base/machine.id", "key", "key.pub", "password"):
        write(f"{old}/{name}", name)
    before = {n: os.stat(f"{old}/{n}").st_mtime_ns for n in ("base/disk.img", "password")}
    assert machine()["mac_setup"] == "reuse"
    write(f"{p.home}/mac-fail-configure", "")
    r = ci_ended(p, setup())
    assert r["status"] == "failed" and "download macOS instead" in r["error"]["message"], r
    assert machine()["mac_setup"] == "download"
    os.remove(f"{p.home}/mac-fail-configure")
    p.ok("DELETE", "/v1/ci-setup/mac")
    os.remove(f"{p.home}/mac.log")
    asked = len(Image.asked)
    r = ci_ended(p, setup())
    assert r["status"] == "passed" and steps() == ["configure reuse", "disk"] and len(Image.asked) == asked, (r, steps())
    assert open(f"{mac}/base/disk.img").read() == "base/disk.img" and open(f"{mac}/password").read() == "password"
    assert before == {n: os.stat(f"{old}/{n}").st_mtime_ns for n in before}
    server.shutdown()


def case_ci_warm():
    """Preparing takes its turn, and a warm disk is made after runs, from names alone."""
    p = ci_project("warm", 49920)
    assert p.ok("GET", "/v1/ci-setup")["ready"] is False
    r = ci_ended(p, p.ok("POST", "/v1/ci-setup"))
    assert r["status"] == "passed" and r["project"] == 0 and not p.ok("GET", "/v1/ci")["runs"], r
    made = lambda: p.ok("GET", "/v1/ci-setup")["warm"]
    warmed = lambda: [json.loads(l) for l in open(f"{p.home}/warm.jsonl")] if os.path.exists(f"{p.home}/warm.jsonl") else []
    assert p.ok("GET", "/v1/ci-setup")["ready"] and made() == []

    first = ci_ended(p, ci_run(p))
    until("a warm disk", lambda: made() and not p.ok("GET", "/v1/ci-setup")["making"])
    assert warmed()[-1] == dict(PULO_RUNNERS="arm24", PULO_IMAGES="postgres:17-alpine", PULO_ACTIONS="actions/checkout@v4", input="", keep=warmed()[-1]["keep"])
    assert "base " + os.path.basename(warmed()[-1]["keep"]) not in ci_lines(p, first)
    disk = warmed()[-1]["keep"]
    second = ci_ended(p, ci_run(p))
    assert f"base {os.path.basename(disk)}" in ci_lines(p, second), ci_lines(p, second)
    time.sleep(0.3)
    assert len(warmed()) == 1, "made again with nothing changed"

    # Other images: another disk, and the old one goes. It gives way to a run, and is made after it.
    write(f"{p.repo}/.github/workflows/ci.yml", CI_WORKFLOW.replace("postgres:17", "postgres:18"))
    write(f"{p.home}/warm-slow", "")
    ci_ended(p, ci_run(p))
    until("it is being made", lambda: p.ok("GET", "/v1/ci-setup")["making"] == "demo")
    third = ci_run(p, "wait")
    ci_waits(p, third)
    assert p.ok("GET", "/v1/ci-setup")["making"] == "" and not [n for n in os.listdir(f"{p.home}/ci/warm") if ".part" in n]
    os.remove(f"{p.home}/warm-slow")
    p.ok("POST", f"/v1/ci/{third['id']}/stop")
    until("the new one", lambda: len(made()) == 1 and os.listdir(f"{p.home}/ci/warm") and not os.path.exists(disk))

    # One that is too old isn't used.
    disk = warmed()[-1]["keep"]
    os.utime(disk, (time.time() - 15 * 86400,) * 2)
    fourth = ci_ended(p, ci_run(p))
    assert f"base {os.path.basename(disk)}" not in ci_lines(p, fourth), ci_lines(p, fourth)
    until("made again", lambda: os.path.getmtime(disk) > time.time() - 3600)

    assert p.ok("DELETE", "/v1/ci-setup/warm")["warm"] == [] and not [n for n in os.listdir(f"{p.home}/ci/warm") if n.endswith(".ext4")]
    ci_ended(p, ci_run(p))
    until("made after the next run", made)
    shutil.move(p.repo, p.repo + ".gone")
    until("it goes with its project", lambda: not made())


def case_room_race():
    """Two starts at once can't both take the last room, and a killed daemon neither leaks nor loses it."""
    p = Pulo("race", 49350, manifest=SLOW)
    p.open()
    p.ok("PUT", "/v1/settings", {"memory_mb": 3072})
    for round in range(3):
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            got = list(pool.map(lambda n: p.call("POST", f"{p.p}/workspaces", {"name": n}), [f"a{round}", f"b{round}"]))
        assert sorted(code for code, _ in got) == [202, 409], got
        won = next(out for code, out in got if code == 202)
        e = next(out for code, out in got if code == 409)["error"]
        assert e["code"] == "over_limit" and "needs 2 GB, and 2 GB of the 3 GB" in e["message"], e
        assert "largest first: " in e["hint"] and "'pulo settings set memory 4g'" in e["hint"], e
        assert len(p.ok("GET", f"{p.p}/workspaces")["workspaces"]) == 1, "the refused one left a trace"
        assert reserved(p) == 2 * GB
        # The daemon dies; the worker goes on, and so does its room.
        p.kill_daemon()
        p.start()
        assert reserved(p) == 2 * GB
        p.refused("over_limit", "POST", f"{p.p}/workspaces", {"name": "c"})
        # Both die: what was held is free once the operation is given up.
        pid = int(until("the worker is written down", lambda: p.sql(f"SELECT pid FROM operations WHERE id = {won['id']} AND pid > 0")))
        p.kill_daemon()
        os.killpg(pid, signal.SIGKILL)
        p.start()
        p.finished(won)
        assert reserved(p) == 0, p.ok("GET", "/v1/stats")
        p.act(won["workspace"], "destroy", {"force": True})


def case_room():
    """Every way to start is checked, and lowering the limit leaves what runs alone."""
    p = Pulo("room", 49850)
    p.open()
    p.ok("PUT", "/v1/settings", {"memory_mb": 3072})
    a = p.new("a")
    p.act(a["id"], "stop")
    assert reserved(p) == 0
    b = p.new("b")
    assert reserved(p) == 2 * GB
    for verb, body in (("start", None), ("start", {"by_agent": True}), ("reset", {"code": False})):
        e = p.refused("over_limit", "POST", f"/v1/workspaces/{a['id']}/{verb}", body)
        assert e["message"] == "a needs 2 GB, and 2 GB of the 3 GB you allow Pulo are in use." and "b (2 GB)" in e["hint"], e
    assert not p.show(a["id"])["kept"] and p.show(a["id"])["status"] == "stopped", "a refused start changed something"
    assert p.sql("SELECT kind FROM operations ORDER BY id DESC LIMIT 1") == "create"

    low = p.ok("PUT", "/v1/settings", {"memory_mb": 1024})
    assert low["running_over"] == ["b"] and p.show(b["id"])["status"] == "ready", low
    # What runs takes nothing new by starting over.
    p.act(b["id"], "start")
    p.act(b["id"], "reset")
    p.act(b["id"], "restart", {"name": "db"})
    assert p.show(b["id"])["status"] == "ready"
    p.act(b["id"], "stop")
    e = p.refused("over_limit", "POST", f"/v1/workspaces/{b['id']}/start")
    assert e["message"] == "b needs 2 GB, and you allow Pulo 1 GB.", e

    # A seed and a `pulo box` take room too, and are named when they do.
    p.ok("PUT", "/v1/settings", {"memory_mb": 6144})
    fake_box(p, "shop", 3072)
    fake_box(p, "seed.1", 2048)
    assert reserved(p) == 5 * GB
    e = p.refused("over_limit", "POST", f"/v1/workspaces/{b['id']}/start")
    assert "the box shop (3 GB), the data being built for demo (2 GB)" in e["hint"] and "5 GB of the 6 GB" in e["message"], e
    for name in ("shop", "seed.1"):
        with socket.socket(socket.AF_UNIX) as s:
            s.connect(f"{p.home}/boxes/{name}/engine.sock")
            s.sendall(b"stop\n")
            s.recv(100)
    until("their room is free", lambda: reserved(p) == 0)
    p.act(b["id"], "start")


def case_cores():
    p = Pulo("cores", 49650, manifest=MANIFEST + "vm:\n  cpus: 4\n")
    p.open()
    w = p.new("a")
    cores = lambda: json.load(open(f"{p.home}/boxes/w.{w['id']}/box.json"))["cpus"]
    assert cores() == 2 and "2 cores, not the 4" in w["operation"]["notes"][0], w["operation"]
    assert p.ok("PUT", "/v1/settings", {"cpus": 4})["running_over"] == [] and cores() == 2
    p.act(w["id"], "stop")
    p.act(w["id"], "start")
    assert cores() == 4 and p.show(w["id"])["operation"]["notes"] == []
    assert p.ok("PUT", "/v1/settings", {"cpus": 1})["running_over"] == ["a"] and cores() == 4
    p.act(w["id"], "restart", {"name": "db"})
    assert cores() == 1


def case_silent():
    """Boxes that don't answer share one wait, and their services are -1."""
    p = Pulo("silent", 49750)
    p.open()
    all_of = [p.new(n) for n in ("a", "b", "c")]
    for w in all_of[:2]:
        write(f"{p.home}/boxes/w.{w['id']}/silent", "")
    begin = time.time()
    s = p.ok("GET", "/v1/stats")
    took = time.time() - begin
    db = [next(x for x in w["parts"] if x["kind"] == "service") for w in s["workspaces"]]
    assert [(x["cpu_ms"], x["memory"]) for x in db] == [(-1, -1), (-1, -1), (7, 4096)], s
    # No VM process stands behind the stand-in, so what it costs can't be told.
    assert all(w["vm"]["memory"] == -1 and w["memory"] == -1 for w in s["workspaces"]), s
    assert 0.3 <= took < 0.55, took
    print(f"        stats with two silent boxes: {took * 1000:.0f} ms", flush=True)


def case_logs():
    """Every log as one stream, with a cursor."""
    p = Pulo("logs", 49920)
    p.open()
    w = p.new("a")
    base = f"/v1/workspaces/{w['id']}/logs"
    logs = f"{p.home}/logs/{w['id']}"
    time.sleep(0.5)  # the stand-in notes no times, so what it just wrote waits a moment
    first = p.ok("GET", base)
    assert first["sources"] == ["setup", "seed", "db", "web"], first
    said = {(x["source"], x["text"]) for x in first["lines"]}
    assert {("setup", "napped"), ("seed", "napped"), ("db", "started"), ("web", "listening")} <= said, first
    at = {x["source"]: x["at_ms"] for x in first["lines"] if x["text"] != "one"}
    assert at["web"] > 0 and at["db"] == 0, ("an app's lines are timed, and a line nobody timed isn't", first)
    assert p.ok("GET", f"{base}?after={first['next']}")["lines"] == []

    cursor = first["next"]

    def more(want=None, lines=500):
        """What is new, once `want` texts are there."""
        nonlocal cursor
        got = []

        def look():
            nonlocal cursor
            r = p.ok("GET", f"{base}?lines={lines}&after={cursor}")
            cursor = r["next"]
            got.extend(r["lines"])
            return len(got) >= want

        until(f"{want} new lines", look, 8)
        return got

    def texts(got):
        return [x["text"] for x in got]

    def append(name, data):
        with open(f"{logs}/{name}.log", "ab") as f:
            f.write(data)

    # Sources that start later, and lines of two of them in the order they were written.
    ran = []
    for _ in range(2):
        n = p.ok("POST", f"/v1/workspaces/{w['id']}/run", {"command": "exec /bin/sleep 60"})["id"]
        ran.append(f"run-{n}")
        until("the program's log", lambda: os.path.exists(f"{logs}/run-{n}.log"))
    one, two = ran
    time.sleep(0.2)
    begin = int(time.time() * 1000)
    for name, text in ((two, "b1"), (one, "a1"), (two, "b2"), (one, "a2\na3")):
        append(name, text.encode() + b"\n")
        time.sleep(0.25)
    got = more(5)
    assert [(x["source"], x["text"]) for x in got] == [(two, "b1"), (one, "a1"), (two, "b2"), (one, "a2"), (one, "a3")], got
    assert all(begin - 50 <= x["at_ms"] <= time.time() * 1000 for x in got), got
    assert got[3]["at_ms"] == got[4]["at_ms"], "written together, at the same time"
    assert p.ok("GET", base)["sources"] == ["setup", "seed", "db", "web", one, two]

    # Control characters, a very long line, and a line that hasn't ended yet.
    append(one, b"x\x1b[31m\r\x07\xc3\xa9\ty\x00\n" + b"L" * 20000 + b"\n\nhalf")
    got = more(5)
    assert texts(got) == ["x\u00e9\ty", "L" * 8192, "L" * 8192, "L" * 3616, ""], [t[:40] for t in texts(got)]
    time.sleep(1.2)
    assert texts(more(1)) == ["half"]
    append(one, b"\n")
    time.sleep(0.2)
    append(one, b"whole\n")
    assert texts(more(1)) == ["whole"], "the end of a line already given came again"

    # More than one answer holds: the rest comes next, and nothing twice. Without `after`, the end.
    append(two, "".join(f"n{i}\n" for i in range(30)).encode())
    time.sleep(0.3)  # until their time is noted
    pages = []
    for _ in range(3):
        r = p.ok("GET", f"{base}?lines=10&after={cursor}")
        cursor = r["next"]
        pages += texts(r["lines"])
    assert pages == [f"n{i}" for i in range(30)], pages
    assert texts(p.ok("GET", f"{base}?lines=3")["lines"]) == ["n27", "n28", "n29"]

    # Cut short, then cut and written past where it was.
    with open(f"{logs}/{two}.log", "w") as f:
        f.write("cut\n")
    assert texts(more(1)) == ["cut"]
    with open(f"{logs}/{two}.log", "w") as f:
        f.write("again and longer than before\nand more\n")
    assert texts(more(2)) == ["again and longer than before", "and more"]

    # A service's log rotates: the old one is finished first.
    service = f"{p.home}/boxes/w.{w['id']}/logs/db.log"
    with open(service, "a") as f:
        f.write("old end\n")
    os.rename(service, service + ".1")
    with open(service, "w") as f:
        f.write("new start\n")
    assert texts(more(2)) == ["old end", "new start"]

    # A restart replaces the app's log.
    old = len([x for x in p.ok("GET", base)["lines"] if x["source"] == "web"])
    p.act(w["id"], "restart", {"name": "web"})
    got = more(1)
    assert [(x["source"], x["text"]) for x in got] == [("web", "listening")] and got[0]["at_ms"] >= begin and old == 1, got

    # What was written while the daemon was away has no known time, and keeps its place.
    append(one, b"before\n")
    time.sleep(0.3)
    p.kill_daemon()
    append(one, b"away\n")
    p.start()
    time.sleep(0.3)
    append(one, b"back\n")
    got = more(3)
    assert texts(got) == ["before", "away", "back"] and got[0]["at_ms"] > 0 and got[1]["at_ms"] == 0 and got[2]["at_ms"] > got[0]["at_ms"], got

    for bad in ("after=x", "lines=501", "lines=0"):
        p.refused("invalid_request", "GET", f"{base}?{bad}")
    assert len(p.ok("GET", f"{base}/{one}?lines=2")["lines"]) == 2, "the old call stays"


def case_links():
    p, back_project, _, a, b, env, restarting = linked("links", 48500)
    A, B = a["id"], b["id"]
    api, web, own = app_url(b, "api"), app_url(a, "web"), app_url(a, "own")
    page = lambda: get(web)
    uses = lambda ws: sorted(f"{u['from']}>{u['to']}" for u in p.show(ws)["uses"])
    assert page() == f"{own} own a", page()
    assert a["links"] == [] and uses(A) == ["own>db", "web>db", "web>own"], a["uses"]

    links = f"/v1/workspaces/{A}/links"
    p.refused("invalid_request", "POST", links, {"to": A, "app": "own"})
    p.refused("not_found", "POST", links, {"to": 99})
    p.refused("not_found", "POST", links, {"to": B, "app": "db"})
    p.refused("not_found", "POST", links, {"to": B, "app": "../x\u001b[2J"})
    p.refused("invalid_request", "POST", links, {"to": B})  # two apps
    for name in ("PATH", "PORT", "api_url", "A=B", "PULO_HOME", "DYLD_INSERT_LIBRARIES", "LD_PRELOAD", "NODE_OPTIONS", "X\nPATH", "A" * 65):
        p.refused("invalid_name", "POST", links, {"to": B, "app": "api", "name": name})
    p.refused("invalid_request", "POST", links, {"to": B, "nme": "X"})
    p.refused("not_found", "DELETE", f"{links}/API_URL")
    assert p.app_pids(A) and p.show(A)["links"] == []

    # The name pulo.yaml sets for the web page now leads to the other project's API.
    pids = p.app_pids(B)
    op = p.connect(A, B, app="api")
    assert op["kind"] == "restart" and op["notes"] == [] and page() == f"{api} back b", (op, page())
    assert p.app_pids(B) == pids, "the other island isn't touched"
    w = p.show(A)
    assert w["links"] == [{"name": "API_URL", "to": B, "island": "b", "app": "api", "url": api, "status": "ready", "replaces": True}], w["links"]
    assert env(A)["API_URL"] == api and uses(A) == ["own>db", "web>db"], (env(A), uses(A))
    run = p.ok("POST", f"/v1/workspaces/{A}/run", {"command": "echo $API_URL"})
    until("a program gets it", lambda: p.ok("GET", f"/v1/workspaces/{A}/logs/run-{run['id']}")["lines"] == [api])
    # The same name again replaces the first.
    p.connect(A, B, app="extra", name="API_URL")
    assert page().startswith(app_url(b, "extra")) and len(p.show(A)["links"]) == 1
    p.connect(A, B, app="api")

    # Stopped, started, reset: the link waits, and A is left alone, since B keeps its ports.
    pids = p.app_pids(A)
    p.act(B, "stop")
    w = p.show(A)
    assert w["status"] == "ready" and w["links"][0]["status"] == "waiting" and w["links"][0]["url"] == api, w
    assert page() == f"{api} unreachable"
    p.act(B, "start")
    assert p.show(A)["links"][0]["status"] == "ready" and page() == f"{api} back b"
    p.act(B, "reset", {"code": True})
    time.sleep(0.5)
    assert p.app_pids(A) == pids and page() == f"{api} back b"
    p.act(A, "reset", {"code": True})
    assert page() == f"{api} back b" and p.show(A)["links"][0]["status"] == "ready"

    # Both ways, at once.
    with concurrent.futures.ThreadPoolExecutor(2) as pool:
        list(pool.map(lambda x: p.connect(x[0], x[1], app=x[2], name=x[3]), [(A, B, "api", "API_URL"), (B, A, "web", "FRONT_URL")]))
    assert env(B)["FRONT_URL"] == web and env(A)["API_URL"] == api
    assert p.show(A)["status"] == p.show(B)["status"] == "ready"
    p.done(p.ok("DELETE", f"/v1/workspaces/{B}/links/FRONT_URL"))
    assert "FRONT_URL" not in env(B) and p.show(B)["links"] == []

    # Disconnected, the web page calls its own app again.
    p.done(p.ok("DELETE", f"{links}/API_URL"))
    assert page().startswith(f"{own} ") and env(A).get("API_URL") is None and p.show(A)["links"] == []

    # Linked while stopped: nothing to restart, and it takes effect with the start.
    p.act(A, "stop")
    op = p.ok("POST", links, {"to": B, "app": "api"})
    assert op["status"] == "done" and "starts" in op["notes"][0], op
    w = p.show(A)
    assert w["status"] == "stopped" and w["operation"]["kind"] == "stop" and w["links"][0]["url"] == api, w
    op = p.ok("POST", f"/v1/workspaces/{A}/start")
    p.refused("workspace_busy", "POST", links, {"to": B, "app": "extra", "name": "OTHER_URL"})
    p.done(op)
    assert page() == f"{api} back b" and len(p.show(A)["links"]) == 1


def linked(name, first):
    """`a` of the project `front` and `b` of `back`, and what a test of their link asks."""
    p = Pulo(name, first, manifest=FRONT)
    p.open()
    back_project, back_repo = p.another("back", BACK)
    a, b = p.new("a"), p.make(back_project, "b")

    def restarting():
        """The page of `a`, or "" while its app is being started again."""
        try:
            return get(app_url(a, "web"))
        except OSError:
            return ""

    env = lambda ws: dict(e.split("=", 1) for e in p.ok("GET", f"/v1/workspaces/{ws}/env")["env"])
    return p, back_project, back_repo, a, b, env, restarting


def case_links_changed():
    """What changes under a link: B's ports, a killed daemon, and removing either island."""
    p, back_project, back_repo, a, b, env, restarting = linked("changed", 48600)
    A, B = a["id"], b["id"]
    api, web, own = app_url(b, "api"), app_url(a, "web"), app_url(a, "own")
    page = lambda: get(web)
    links = f"/v1/workspaces/{A}/links"
    p.connect(A, B, app="api")
    assert page() == f"{api} back b", page()

    # B's ports change when its pulo.yaml lists the apps the other way round: A follows by itself.
    write(f"{back_repo}/pulo.yaml", BACK.replace(f"  api:{BACK_APP}  extra:{BACK_APP}", f"  extra:{BACK_APP}  api:{BACK_APP}"))
    swapped = p.ok("POST", "/v1/projects/open", {"dir": back_repo})["project"]
    p.ok("POST", f"{back_project.removesuffix('/workspaces')}/trust", {"commands": swapped["commands"]})
    p.act(B, "stop")
    p.act(B, "start")
    api = app_url(p.show(B), "api")
    until("A follows", lambda: env(A).get("API_URL") == api and p.show(A)["operation"]["status"] == "done" and p.show(A)["status"] == "ready")
    assert p.show(A)["operation"]["notes"] == ["API_URL now leads to b."], p.show(A)["operation"]
    assert page() == f"{api} back b", page()

    # Linked before B has any address, as while it is being made.
    p.done(p.ok("DELETE", f"{links}/API_URL"))
    p.act(B, "stop")
    p.sql(f"DELETE FROM apps WHERE workspace = {B}")
    p.connect(A, B, app="api")
    w = p.show(A)
    assert w["status"] == "ready" and w["links"][0]["url"] == "" and w["links"][0]["status"] == "waiting" and page().startswith(f"{own} "), w
    p.act(B, "start")
    until("A gets it", lambda: restarting() == f"{api} back b")

    # The daemon and the worker die between storing the link and restarting.
    p.done(p.ok("DELETE", f"{links}/API_URL"))
    op = p.ok("POST", links, {"to": B, "app": "api"})
    p.kill_daemon()
    pid = int(p.sql(f"SELECT pid FROM operations WHERE id = {op['id']}"))
    subprocess.run(["/bin/kill", "-9", "--", f"-{pid}"], capture_output=True)
    p.start()
    p.done(op)
    assert p.quiet(A)["links"][0]["status"] == "ready" and page() == f"{api} back b"

    # Removed while linked: the link goes, A's apps restart without it, and both say so.
    op = p.act(B, "destroy", {"force": True})
    assert op["notes"] == ["a no longer has API_URL, which led here."], op
    until("A is back on its own", lambda: p.show(A)["links"] == [] and env(A).get("API_URL") is None and p.quiet(A) and restarting().startswith(f"{own} "))
    assert p.show(A)["operation"]["notes"] == ["a no longer has API_URL: b was removed."], p.show(A)["operation"]
    assert p.sql("SELECT count(*) FROM links; SELECT count(*) FROM linked; SELECT count(*) FROM unlinked") == "0\n0\n0"

    # Removed while A is busy: A hears of it once it is done.
    b = p.make(back_project, "c")
    p.connect(A, b["id"], app="api")
    write(f"{p.repo}/pulo.yaml", FRONT.replace("run: exec /usr/bin/python3 " + TOOLS + "/front.py", "run: DELAY=1 exec /usr/bin/python3 " + TOOLS + "/front.py"))
    p.open()
    op = p.ok("POST", f"/v1/workspaces/{A}/reset", {"code": False})
    p.act(b["id"], "destroy", {"force": True})
    p.done(op)
    until("A is rid of it", lambda: p.quiet(A) and env(A).get("API_URL") is None and restarting().startswith(f"{own} "))
    write(f"{p.repo}/pulo.yaml", FRONT)
    p.open()

    # Removed, then A right after, while the restart the removal asked for is under way.
    c = p.make(back_project, "d")
    p.connect(A, c["id"], app="api")
    p.act(c["id"], "destroy", {"force": True})
    until("A restarts", lambda: p.show(A)["status"] == "restarting")
    p.act(A, "destroy", {"force": True})

    # Both removed at once.
    a, b = p.new("e"), p.make(back_project, "f")
    p.connect(a["id"], b["id"], app="api")
    p.connect(b["id"], a["id"], app="web")
    with concurrent.futures.ThreadPoolExecutor(2) as pool:
        list(pool.map(lambda w: p.act(w["id"], "destroy", {"force": True}), [a, b]))
    assert p.sql("SELECT count(*) FROM links; SELECT count(*) FROM linked; SELECT count(*) FROM unlinked; SELECT count(*) FROM workspaces") == "0\n0\n0\n0"
    until("all programs are gone", lambda: not p.programs(), 5)


def case_vm_links():
    """Two projects in real VMs: a page of one calls the other's API, which is stopped, started and removed."""
    lib = f"{ROOT}/dist/lib"
    assert os.path.exists(f"{lib}/init.cpio"), "run tools/build.sh first"
    service = """services:
  db:
    image: postgres:18-alpine
    port: 5432
    data: /var/lib/postgresql
    env:
      POSTGRES_PASSWORD: ${secret.db}
    ready: pg_isready -U postgres
"""
    front = FRONT.split("services:")[0] + service + "env:" + FRONT.split("env:", 1)[1]
    p = Pulo("vmlinks", 48700, lib=lib, manifest=front)
    p.open()
    back_project, _ = p.another("back", BACK.split("services:")[0] + service + "env:" + BACK.split("env:", 1)[1])
    a, b = p.new("a"), p.make(back_project, "b")
    api, web, own = app_url(b, "api"), app_url(a, "web"), app_url(a, "own")
    assert get(web).startswith(f"{own} "), get(web)
    begin = time.time()
    op = p.ok("POST", f"/v1/workspaces/{a['id']}/links", {"to": b["id"], "app": "api"})

    def serves(want):
        try:
            return get(web) == want
        except OSError:
            return False

    until("A serves B's answer", lambda: serves(f"{api} back b"))
    print(f"        connecting, until A served with the new variable: {time.time() - begin:.2f} s", flush=True)
    p.done(op)
    p.act(b["id"], "stop")
    w = p.show(a["id"])
    assert w["status"] == "ready" and w["links"][0]["status"] == "waiting" and get(web) == f"{api} unreachable", w
    p.act(b["id"], "start")
    assert p.show(a["id"])["links"][0]["status"] == "ready" and get(web) == f"{api} back b"
    begin = time.time()
    p.act(b["id"], "destroy", {"force": True})
    until("A is back on its own API", lambda: p.show(a["id"])["status"] == "ready" and serves(f"{own} own a"))
    print(f"        removing B, until A served without it: {time.time() - begin:.2f} s", flush=True)
    assert p.show(a["id"])["links"] == [] and p.show(a["id"])["operation"]["notes"] == ["a no longer has API_URL: b was removed."]
    p.act(a["id"], "destroy", {"force": True})
    until("all programs are gone", lambda: not p.programs(), 5)


def psql(w, statement):
    url = dict(e.split("=", 1) for e in w["env"])["DATABASE_URL"]
    return sh("psql", url, "-qAtX", "-v", "ON_ERROR_STOP=1", "-c", statement)


def case_vm():
    """Two islands with Postgres in real VMs: one wrecks its data and gets it back."""
    lib = f"{ROOT}/dist/lib"
    assert os.path.exists(f"{lib}/init.cpio"), "run tools/build.sh first"
    # About 100 MB of rows.
    fill = "create table notes as select n, repeat(md5(n::text), 12) body from generate_series(1, 220000) n"
    write(f"{TOOLS}/seed.sql", fill)
    p = Pulo("vm", 49900, lib=lib, manifest=f"""version: 1
name: demo
services:
  db:
    image: postgres:18-alpine
    port: 5432
    data: /var/lib/postgresql
    env:
      POSTGRES_PASSWORD: ${{secret.db}}
    ready: pg_isready -U postgres
env:
  DATABASE_URL: postgres://postgres:${{secret.db}}@${{services.db.address}}/postgres
seed:
  run:
    - psql "$DATABASE_URL" -qX -v ON_ERROR_STOP=1 -f {TOOLS}/seed.sql
""")
    p.open()

    def timed(what, work):
        begin = time.time()
        out = work()
        print(f"        {what}: {time.time() - begin:.1f} s", flush=True)
        return out

    def new(name):
        w = p.new(name)
        w["env"] = p.ok("GET", f"/v1/workspaces/{w['id']}/env")["env"]
        return w

    one = timed("first create, seeding the database", lambda: new("a"))
    two = timed("second create, from the seed", lambda: new("b"))
    assert psql(two, "select count(*) from notes") == "220000"
    print(f"        database: {psql(two, 'select pg_size_pretty(pg_database_size(current_database()))')}", flush=True)
    stop, failures, asked = threading.Event(), [], [0]

    def keep_asking():
        try:
            while not stop.is_set():
                assert psql(two, "select count(*) from notes") == "220000"
                asked[0] += 1
        except Exception as e:
            failures.append(e)

    other = threading.Thread(target=keep_asking)
    other.start()
    try:
        psql(one, "drop table notes")
        before = asked[0]
        timed("reset", lambda: p.act(one["id"], "reset"))
        assert psql(one, "select count(*) from notes") == "220000"
        during = asked[0] - before
    finally:
        stop.set()
        other.join(timeout=15)
    assert not failures and during > 0, (failures, during)
    print(f"        the other answered {during} queries during the reset, none failed", flush=True)
    ports = p.ok("GET", "/v1/ports")["ports"]
    assert {x["workspace"] for x in ports if x["workspace"]} == {"a", "b"}, ports
    timed("destroy both", lambda: [p.act(w["id"], "destroy") for w in (one, two)])
    p.nothing_left()


def attempt(case):
    begin = time.time()
    try:
        case()
        print(f"ok    {case.__name__[5:]} ({time.time() - begin:.1f} s)", flush=True)
        return True
    except Exception as e:
        import traceback
        at = [f.lineno for f in traceback.extract_tb(e.__traceback__) if f.filename == __file__]
        print(f"FAIL  {case.__name__[5:]} (lines {at}): {type(e).__name__}: {str(e)[:3000]}", flush=True)
        return False


def case_dbs():
    """What the database calls answer without a database: tests/db.py has the real ones."""
    p = Pulo("dbs", 49550)
    p.open()
    w = p.new("a")
    listed = p.ok("GET", "/v1/dbs")["dbs"]
    assert [(d["workspace"], d["island"], d["project"], d["service"], d["kind"], d["running"]) for d in listed] == [(w["id"], "a", "demo", "db", "postgres", True)], listed
    for url in ["postgres://u:hunter2-long@example.com/x", "redis://10.1.1.1", "rediss://localhost", "mysql://u:hunter2-long@localhost/x", "nonsense"]:
        assert "hunter2" not in json.dumps(p.refused("invalid_request", "POST", "/v1/dbs/saved", {"name": "far", "url": url}))
    p.refused("invalid_name", "POST", "/v1/dbs/saved", {"name": "../x", "url": "redis://localhost"})

    quiet = socket.socket()  # takes connections and never says anything
    quiet.bind(("127.0.0.1", 0))
    quiet.listen(64)
    url = f"postgres://u:hunter2-long@127.0.0.1:{quiet.getsockname()[1]}/x"
    saved = p.ok("POST", "/v1/dbs/saved", {"name": "quiet", "url": url})
    assert saved["workspace"] == 0 and saved["kind"] == "postgres" and saved["running"] and "hunter2" not in json.dumps(p.ok("GET", "/v1/dbs")), saved
    with open(f"{p.home}/secrets.json") as f:
        assert json.load(f)["db:saved"] == {"quiet": "hunter2-long"}
    assert os.stat(f"{p.home}/secrets.json").st_mode & 0o777 == 0o600
    order = {"workspace": 0, "service": "quiet", "kind": "query", "sql": "select 1"}

    def ended(job):
        return until("the job ends", lambda: (lambda j: j if j["status"] != "running" else None)(p.ok("GET", f"/v1/dbs/jobs/{job['id']}")), 12)

    jobs = [p.ok("POST", "/v1/dbs/jobs", order) for _ in range(8)]
    assert jobs[0]["status"] == "running"
    p.refused("over_limit", "POST", "/v1/dbs/jobs", order)
    began = time.time()
    p.ok("GET", "/v1/status")
    assert time.time() - began < 0.5
    for job in jobs[1:]:
        assert p.ok("POST", f"/v1/dbs/jobs/{job['id']}/stop")["status"] == "stopped"
    pid = int(p.sql(f"SELECT pid FROM db_jobs WHERE id = {jobs[0]['id']}"))
    os.kill(pid, signal.SIGKILL)
    killed = ended(jobs[0])
    assert killed["status"] == "failed" and "without an answer" in killed["error"], killed
    silent = ended(p.ok("POST", "/v1/dbs/jobs", order))
    assert silent["status"] == "failed" and silent["error"] and silent["hint"] and "hunter2" not in json.dumps(silent), silent
    assert p.ok("POST", f"/v1/dbs/jobs/{silent['id']}/stop")["status"] == "failed", "an ended job stays as it ended"

    p.refused("not_found", "GET", "/v1/dbs/jobs/999999")
    p.refused("not_found", "POST", "/v1/dbs/jobs", {"workspace": 0, "service": "nope", "kind": "query"})
    p.refused("invalid_request", "POST", "/v1/dbs/jobs", {"workspace": w["id"], "service": "db", "kind": "keys"})
    p.refused("invalid_request", "POST", "/v1/dbs/jobs", {"workspace": w["id"], "service": "db", "kind": "query", "password": "x"})
    assert p.ok("DELETE", "/v1/dbs/saved/quiet")["dbs"][-1]["service"] == "db"
    p.refused("not_found", "DELETE", "/v1/dbs/saved/quiet")
    with open(f"{p.home}/secrets.json") as f:
        assert "hunter2" not in f.read()
    with open(f"{p.home}/daemon.log") as f:
        assert "hunter2" not in f.read()
    p.act(w["id"], "stop")
    p.refused("step_failed", "POST", "/v1/dbs/jobs", {"workspace": w["id"], "service": "db", "kind": "schema"})
    p.act(w["id"], "destroy", {"force": True})
    p.nothing_left()
    quiet.close()


def clean():
    # Daemons first, so nothing starts anything new.
    for _ in range(3):
        subprocess.run(["/usr/bin/pkill", "-9", "-f", os.path.basename(W)], capture_output=True)
        time.sleep(0.1)
    shutil.rmtree(W, ignore_errors=True)


def give_up():
    print("FAIL  out of time", flush=True)
    clean()
    os._exit(1)


DAEMON = os.environ.get("DAEMON")
ok = False
try:
    for name, text in SCRIPTS.items():
        write(f"{TOOLS}/{name}", text)
        os.chmod(f"{TOOLS}/{name}", 0o755)
    built = f"{W}/daemon_tool"
    if DAEMON:
        shutil.copy(DAEMON, built)  # its path marks what belongs to this run
    else:
        subprocess.run(["blood", "build", "daemon_tool.main", "--release", "-o", built], cwd=ROOT, check=True, stdout=subprocess.DEVNULL, timeout=200)
    DAEMON = built
    assert os.path.isdir(CACHE), f"{CACHE} is missing; tests/pulo.py fills it"
    if sys.argv[1:] in (["vm"], ["vm_links"]):  # macOS only lets a signed program start a VM
        subprocess.run(["codesign", "--sign", "-", "--force", "--entitlements", f"{ROOT}/apps/cli/entitlements.plist", built], check=True, capture_output=True, timeout=30)
    watchdog = threading.Timer(90, give_up)
    watchdog.daemon = True
    watchdog.start()
    cases = [v for k, v in list(globals().items()) if k.startswith("case_") and (k[5:] in sys.argv[1:] or len(sys.argv) == 1 and not k.startswith("case_vm"))]
    ok = True
    # The runs' cases go after the rest, so as not to slow what the others kill in the middle.
    for group in ([c for c in cases if not c.__name__.startswith("case_ci")], [c for c in cases if c.__name__.startswith("case_ci")]):
        if group:
            with concurrent.futures.ThreadPoolExecutor(len(group)) as pool:
                ok = all(list(pool.map(attempt, group))) and ok
finally:
    clean()
sys.exit(not ok)
