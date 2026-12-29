#!/usr/bin/env python3
"""Runs of a project's workflows in the daemon, with real VMs: tests/ci.py [CASE...]

Cases: refusals run queue kills demo setup mac (all without names). `mac` needs a macOS base in
~/.cache/pulo/macos to copy, and Xcode. Run tools/build.sh first; needs what
packages/ci/test.py needs. Each case has its own PULO_HOME and daemon. One VM of 4 GB at a time.
`setup` and `demo` make the base disk from nothing (170 MB to download); the others start from one
kept in the cache."""
import concurrent.futures, http.client, json, os, pathlib, shutil, signal, socket, subprocess, sys, tempfile, threading, time

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "packages/ci"))
sys.path.insert(1, str(ROOT / "tests"))
import test as jobs  # the job machine's tests: its builds and how to find a VM

PULO = ROOT / "dist/pulo"
SECRET = "s3cr3t-value-\"quoted\""
MANIFEST = "version: 1\nname: demo\n"
WORKFLOW = """name: ci
on: [push]
jobs:
  good:
    runs-on: ubuntu-24.04-arm
    steps:
      - uses: actions/checkout@v4
      - name: Say
        env: {KEY: '${{ secrets.GIVEN }}'}
        run: echo "key is $KEY"; echo "$KEY" | base64 >/dev/null; cat new.txt
      - name: No secrets file
        run: test ! -e .pulo/ci-secrets
  bad:
    runs-on: ubuntu-24.04-arm
    steps:
      - name: Missing
        env: {OTHER: '${{ secrets.ABSENT }}', HOME_OF_MAC: '${{ secrets.HOME }}'}
        run: echo "[$OTHER][$HOME_OF_MAC]"; exit 3
  mac:
    runs-on: macos-latest
    steps:
      - run: true
"""
SLOW = """name: slow
on: [push]
jobs:
  wait:
    runs-on: ubuntu-24.04-arm
    steps:
      - run: echo started; sleep 600
"""


def git(folder, *args):
    subprocess.run(["git", "-C", folder, "-c", "user.name=t", "-c", "user.email=t@t", *args], check=True,
                   capture_output=True)


def until(what, check, seconds=300):
    end = time.time() + seconds
    while time.time() < end:
        got = check()
        if got:
            return got
        time.sleep(0.2)
    raise AssertionError(f"never happened: {what}")


class Unix(http.client.HTTPConnection):
    def __init__(self, path):
        super().__init__("pulo", timeout=30)
        self.path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.connect(self.path)


class Pulo:
    def __init__(self, work, name, port, base, macos=None):
        self.home = work / name
        self.repo = work / f"{name}-repo"
        self.home.mkdir(mode=0o700)
        if base:
            (self.home / "ci").mkdir()
            subprocess.run(["cp", "-c", base, self.home / "ci" / base.name], check=True)
        self.env = dict(os.environ, PULO_HOME=str(self.home), PULO_LIB=str(ROOT / "dist/lib"), PULO_FIRST_PORT=str(port), PULO_PROXY_PORT="0",
                        PULO_MACOS_DIR=str(macos or work / "no-macos"))  # without one, macOS jobs are unsupported
        (self.repo / ".github/workflows").mkdir(parents=True)
        (self.repo / "pulo.yaml").write_text(MANIFEST)
        (self.repo / ".gitignore").write_text(".pulo/\n")
        (self.repo / ".github/workflows/ci.yml").write_text(WORKFLOW)
        (self.repo / ".github/workflows/slow.yml").write_text(SLOW)
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "first")
        (self.repo / "new.txt").write_text("not-committed-marker\n")
        self.start()

    def secrets(self, text, mode=0o600):
        (self.repo / ".pulo").mkdir(exist_ok=True)
        path = self.repo / ".pulo/ci-secrets"
        path.write_text(text)
        path.chmod(mode)

    def start(self):
        self.proc = subprocess.Popen([PULO, "daemon", "serve"], env=self.env, cwd=self.home, stderr=subprocess.PIPE, text=True)
        line = self.proc.stderr.readline()
        while line and line != "ready\n":
            line = self.proc.stderr.readline()
        assert line, "the daemon did not start"
        self.said = []
        threading.Thread(target=lambda p=self.proc: self.said.extend(p.stderr), daemon=True).start()

    def stop(self):
        for run in self.call("GET", "/v1/ci")[1]["runs"]:
            self.call("POST", f"/v1/ci/{run['id']}/stop")
        self.proc.terminate()
        self.proc.wait(timeout=30)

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
        assert status >= 400 and out["error"]["code"] == code and out["error"]["hint"], (path, status, out)
        return out["error"]["message"]

    def open(self, trust=True):
        p = self.ok("POST", "/v1/projects/open", {"dir": str(self.repo)})["project"]
        self.p = f"/v1/projects/{p['id']}"
        if trust:
            self.ok("POST", f"{self.p}/trust", {"commands": p["commands"]})

    def run(self, job="", workflow="ci.yml", at=None):
        return self.ok("POST", f"{at or self.p}/ci", {"job": job, "workflow": workflow})

    def show(self, run):
        return self.ok("GET", f"/v1/ci/{run['id']}")

    def ended(self, run, seconds=600):
        return until("the run ends", lambda: (r := self.show(run))["status"] in ("passed", "failed", "stopped") and r, seconds)

    def log(self, run, job=""):
        lines, after = [], 0
        while True:
            got = self.ok("GET", f"/v1/ci/{run['id']}/logs?job={job}&after={after}")
            lines += got["lines"]
            if got["next"] == after:
                return lines
            after = got["next"]

    def vms(self):
        return jobs.vms_under(self.home)

    def nothing_left(self):
        """No VM, no copy of the code and no disk but the base one."""
        self.ok("DELETE", "/v1/ci-setup/warm")  # one being made has a VM of its own
        until("the VM ends", lambda: not self.vms(), 20)
        ci = self.home / "ci"
        left = [p for p in ci.rglob("*") if p.name in ("pack", "input.tar", "code.tar") or ".part" in p.name
                or p.parent.name == "jobs"]
        assert not left, left


def case_refusals(work, base):
    p = Pulo(work, "no", 46000, base)
    p.open(trust=False)
    p.refused("not_trusted", "POST", f"{p.p}/ci", {})
    p.open()
    p.refused("no_workflows", "POST", f"{p.p}/ci", {"workflow": "none.yml"})
    p.refused("invalid_request", "POST", f"{p.p}/ci", {"workflow": "../../pulo.yaml"})
    p.secrets(f"GIVEN={SECRET}\n", 0o644)
    said = p.refused("ci_secrets", "POST", f"{p.p}/ci", {})
    assert "read" in said and SECRET not in said, said
    p.secrets(f"GIVEN={SECRET}\n")
    (p.repo / ".gitignore").write_text("")
    said = p.refused("ci_secrets", "POST", f"{p.p}/ci", {})
    assert "ignore" in said, said
    (p.repo / ".gitignore").write_text(".pulo/\n")
    p.secrets(f"{SECRET}\n")
    said = p.refused("ci_secrets", "POST", f"{p.p}/ci", {})
    assert "line 1" in said and SECRET not in said, said
    assert p.ok("GET", "/v1/ci")["runs"] == []
    p.refused("not_found", "GET", "/v1/ci/7")
    # Without room nothing starts: the last 20 ended runs stay, and removing an island stops its own.
    (p.repo / ".pulo/ci-secrets").unlink()
    p.ok("PUT", "/v1/settings", {"memory_mb": 1024})
    for _ in range(23):
        p.ok("POST", f"/v1/ci/{p.run()['id']}/stop")
    kept = [r["id"] for r in p.ok("GET", "/v1/ci")["runs"]]
    assert kept == list(range(23, 3, -1)), kept
    assert len(list((p.home / "ci/runs").glob("*"))) == 0  # none of these ran, so none left a folder
    op = p.ok("POST", f"{p.p}/workspaces", {"name": "gone"})
    until("the island", lambda: p.ok("GET", f"/v1/operations/{op['id']}")["status"] != "running")
    r = p.run(at=f"/v1/workspaces/{op['workspace']}")
    assert r["status"] == "waiting", r
    gone = p.ok("POST", f"/v1/workspaces/{op['workspace']}/destroy", {"force": True})
    until("removed", lambda: p.ok("GET", f"/v1/operations/{gone['id']}")["status"] != "running")
    assert p.show(r)["status"] == "stopped", p.show(r)
    p.stop()


def case_run(work, base):
    """An island's code, secrets, jobs and steps, logs."""
    p = Pulo(work, "run", 46100, base)
    p.open()
    p.secrets(f"# a comment\nGIVEN={SECRET}\nUNASKED=not-for-the-vm\n")
    op = p.ok("POST", f"{p.p}/workspaces", {"name": "a"})
    until("the island", lambda: p.ok("GET", f"/v1/operations/{op['id']}")["status"] != "running")
    island = p.ok("GET", f"/v1/workspaces/{op['workspace']}")
    (pathlib.Path(island["path"]) / ".github/workflows/ci.yml").write_text(WORKFLOW)
    (pathlib.Path(island["path"]) / "new.txt").write_text("island-marker\n")
    start = time.time()
    r = p.run(at=f"/v1/workspaces/{island['id']}")
    assert r["workspace"] == island["id"] and r["status"] in ("preparing", "running"), r
    until("a step", lambda: any(j["steps"] for j in p.show(r)["jobs"]) or p.show(r)["status"] == "failed")
    r = p.ended(r)
    print(f"      a run of three jobs: {time.time() - start:.1f} s, {r['ms']} ms")
    states = {j["name"]: j["status"] for j in r["jobs"]}
    assert r["status"] == "failed" and states == {"ci/good": "passed", "ci/bad": "failed", "ci/mac": "unsupported"}, \
        (r, p.log(r))
    good = next(j for j in r["jobs"] if j["name"] == "ci/good")
    assert good["arch"] == "arm64" and good["ms"] > 0 and [s["status"] for s in good["steps"] if s["name"] == "Say"] == ["passed"], good
    assert "pulo ci setup --mac" in next(j for j in r["jobs"] if j["name"] == "ci/mac")["note"], r
    assert sorted(r["missing_secrets"]) == ["ABSENT", "HOME"] and r["error"] is None, r
    lines = [l["line"] for l in p.log(r)]
    assert "key is ***" in lines and "island-marker" in lines and "[][]" in lines, lines
    everything = json.dumps(r) + "".join(f.read_text(errors="replace") for f in (p.home / "ci/runs").rglob("*") if f.is_file())
    for value in (SECRET, "s3cr3t", "not-for-the-vm"):
        assert value not in everything and value not in "".join(p.said) + (p.home / "daemon.log").read_text(errors="replace"), value
    assert {l["job"] for l in p.log(r, "good")} == {"ci/good"}
    assert p.ok("GET", f"/v1/ci?workspace={island['id']}")["runs"][0]["id"] == r["id"]
    assert p.ok("GET", "/v1/ci?workspace=999")["runs"] == []

    import mcp  # the client of tests/mcp.py, against the real daemon
    agent = mcp.Mcp(str(p.home), island["path"], PULO_LIB=str(ROOT / "dist/lib"), PULO_MCP_WAIT_MS="1000")
    try:
        text, shown = agent.call("ci_run", job="good")
        assert shown["done"] is False, text
        number = shown["run"]["id"]
        until("it ends", lambda: agent.call("ci_status", run=number)[1]["done"])
        text, shown = agent.call("ci_status")
        assert shown["run"]["status"] == "passed" and shown["run"]["id"] == number, text
        assert "key is ***" in agent.call("ci_logs", run=number)[0]
        second = agent.call("ci_run", workflow="slow.yml")[1]["run"]["id"]
        assert agent.call("ci_stop", run=second)[1]["run"]["status"] == "stopped"
    finally:
        agent.proc.kill()
    p.nothing_left()
    p.stop()


def case_queue(work, base):
    """One at a time, in order; no room means waiting, not refusal; stop."""
    p = Pulo(work, "queue", 46200, base)
    p.open()
    p.ok("PUT", "/v1/settings", {"memory_mb": 2048})
    first = p.run("wait", "slow.yml")
    assert first["status"] == "waiting" and "4 GB" in first["waiting_for"] and "2 GB" in first["waiting_for"], first
    time.sleep(2)
    assert p.show(first)["status"] == "waiting" and not p.vms()
    p.ok("PUT", "/v1/settings", {"memory_mb": 8192})
    until("it starts", lambda: p.show(first)["status"] == "running", 30)
    second = p.run("wait", "slow.yml")
    third = p.run("wait", "slow.yml")
    assert second["status"] == third["status"] == "waiting" and f"Run {first['id']}" in third["waiting_for"], third
    until("it says", lambda: any(l["line"] == "started" for l in p.log(first)))
    assert len(p.vms()) == 1
    assert p.ok("POST", f"/v1/ci/{third['id']}/stop")["status"] == "stopped"
    start = time.time()
    stopped = p.ok("POST", f"/v1/ci/{first['id']}/stop")
    print(f"      stopping a running run: {time.time() - start:.2f} s")
    assert stopped["status"] == "stopped" and stopped["jobs"][0]["status"] == "skipped", stopped
    until("the second starts", lambda: p.show(second)["status"] == "running", 120)
    assert p.ok("POST", f"/v1/ci/{second['id']}/stop")["status"] == "stopped"
    assert p.show(third)["status"] == "stopped" and p.show(third)["ms"] == 0
    p.nothing_left()
    p.stop()


def packing(p, run):
    """The run's copy of the code, while there is one."""
    return list((p.home / f"ci/runs/{run['id']}/pack").glob("*"))


def case_kills(work, base):
    """kill -9 of the daemon and of a run's process, while packing and while running."""
    p = Pulo(work, "kill", 46300, base)
    p.open()
    with open(p.repo / "big", "wb") as f:  # slow enough to pack to be caught at it
        for _ in range(300):
            f.write(os.urandom(1 << 20))
    for who in ("daemon", "daemon and run"):
        r = p.run("wait", "slow.yml")
        seen = until("packing", lambda: packing(p, r), 60)
        assert (p.home / f"ci/runs/{r['id']}/pack").stat().st_mode & 0o777 == 0o700
        pid = int(subprocess.run(["sqlite3", p.home / "state.db", f"SELECT pid FROM ci_runs WHERE id = {r['id']}"],
                                 capture_output=True, text=True, check=True).stdout)
        if who == "daemon and run":
            os.killpg(pid, signal.SIGSTOP)  # so that it can't tidy up itself
            p.proc.kill()
            os.killpg(pid, signal.SIGKILL)
        else:
            p.proc.kill()
        p.proc.wait()
        print(f"      killed the {who} with {[f.name for f in seen]} in pack")
        if who == "daemon":
            until("the run's process ends by itself", lambda: subprocess.run(["kill", "-0", str(pid)], capture_output=True).returncode, 60)
            assert not packing(p, r), packing(p, r)
        else:
            assert packing(p, r), "nothing left to clear"
        p.start()
        got = p.show(r)
        assert got["status"] == "failed" and "stopped" in got["error"]["message"], got
        p.nothing_left()
    (p.repo / "big").unlink()

    r = p.run("wait", "slow.yml")
    until("running", lambda: any(l["line"] == "started" for l in p.log(r)))
    assert len(p.vms()) == 1 and not packing(p, r), (p.vms(), packing(p, r))
    start = time.time()
    p.proc.kill()
    p.proc.wait()
    until("the VM ends with no daemon", lambda: not p.vms(), 20)
    print(f"      the VM of a killed daemon's run ends after {time.time() - start:.1f} s")
    p.start()
    got = p.show(r)
    assert got["status"] == "failed" and "daemon stopped" in got["error"]["message"] + got["error"]["hint"], got
    p.nothing_left()

    r = p.run("wait", "slow.yml")
    until("running", lambda: p.show(r)["status"] == "running" and p.vms())
    pid = int(subprocess.run(["sqlite3", p.home / "state.db", f"SELECT pid FROM ci_runs WHERE id = {r['id']}"],
                             capture_output=True, text=True, check=True).stdout)
    os.kill(pid, signal.SIGKILL)
    got = p.ended(r, 30)
    assert got["status"] == "failed" and "unexpectedly" in got["error"]["message"], got
    p.nothing_left()
    p.stop()


LEGS = """name: legs
on: [push]
jobs:
  on:
    strategy:
      matrix:
        os: [ubuntu-latest, ubuntu-24.04-arm]
    runs-on: ${{ matrix.os }}
    steps:
      - run: uname -m
"""
AFTER = """on: [push]
jobs:
  broken:
    runs-on: ubuntu-24.04-arm
    steps:
      - run: exit 1
  after:
    needs: broken
    runs-on: ubuntu-24.04-arm
    steps:
      - run: echo never
"""


def case_demo(work, base):
    """`pulo ci` as a person uses it, on the demo project with the sample workflow."""
    p = Pulo(work, "demo", 46500, None)
    shutil.rmtree(p.repo)
    shutil.copytree(ROOT / "examples/demo-app", p.repo, ignore=shutil.ignore_patterns("node_modules"))
    shutil.copytree(jobs.SAMPLE, p.repo, dirs_exist_ok=True, ignore=shutil.ignore_patterns(".gitignore"))
    (p.repo / ".github/workflows/legs.yml").write_text(LEGS)
    (p.repo / ".github/workflows/after.yml").write_text(AFTER)
    with open(p.repo / ".gitignore", "a") as f:
        f.write("\n.pulo/\n")
    git(p.repo, "init", "-q", "-b", "main")
    git(p.repo, "add", "-A")
    git(p.repo, "commit", "-qm", "the demo with the sample workflow")
    with open(p.repo / "add_test.go", "a") as f:
        f.write('\nfunc TestUncommitted(t *testing.T) { t.Log("uncommitted-marker") }\n')

    def pulo(*args, code=0, cwd=None):
        done = subprocess.run([PULO, *args], env=p.env, cwd=cwd or p.repo, capture_output=True, text=True, timeout=900)
        assert done.returncode == code, (args, done.returncode, done.stdout[-3000:], done.stderr[-2000:])
        return done.stdout

    def machine():
        return p.ok("GET", "/v1/ci-setup")

    def follow(*args):
        """A `pulo ci` left running, once its run has got to a step."""
        proc = subprocess.Popen([PULO, "ci", *args], env=p.env, cwd=p.repo, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True)
        number = int(proc.stdout.readline().split()[1])
        until("half way", lambda: any(j["steps"] for j in p.show({"id": number})["jobs"]), 300)
        return proc, number

    pulo("trust", "--yes")
    start = time.time()
    out = pulo("ci", "setup")
    print(f"      pulo ci setup: {time.time() - start:.1f} s")
    assert "of 170 MB" in out and "ready for CI" in out, out

    # Cold: passes, fails and a secret that is missing, in one run.
    start = time.time()
    out = pulo("ci", "--workflow", "ci.yml", code=1)
    cold = time.time() - start
    print(f"      cold: {cold:.1f} s")
    assert "---- ci/failing: Fail ----" in out and "about to fail" in out and "Not set, so empty in the run: DEPLOY_KEY" in out, out
    states = {j["name"]: j["status"] for j in p.show({"id": 2})["jobs"]}
    assert states == {"ci/matrix-1": "passed", "ci/matrix-2": "passed", "ci/x86": "passed", "ci/database": "passed",
                      "ci/failing": "failed", "ci/secret": "failed"}, states
    assert any("uncommitted-marker" in l["line"] for l in p.log({"id": 2})), "the change not committed wasn't there"

    start = time.time()
    until("the warm disk", lambda: (m := machine())["warm"] and not m["making"], 900)
    said = pulo("ci", "setup")
    print(f"      the warm disk took {time.time() - start:.1f} s more; " + " ".join(said.split("\n")[-4:]))
    assert "Warm disk of notes" in said, said  # the demo app's name
    disk = next((p.home / "ci/warm").glob("*.ext4"))
    before = disk.stat().st_mtime_ns
    start = time.time()
    pulo("ci", "--workflow", "ci.yml", code=1)
    print(f"      warm: {time.time() - start:.1f} s, against {cold:.1f} s cold")
    assert disk.stat().st_mtime_ns == before, "a job changed the warm disk"

    # With the secret it passes; it shows nowhere.
    p.secrets("DEPLOY_KEY=k3y-of-the-sample\n")
    start = time.time()
    out = pulo("ci", "--workflow", "ci.yml", "--job", "secret")
    print(f"      one job, warm: {time.time() - start:.1f} s")
    assert " passed in " in out and "k3y-of" not in out, out

    out = pulo("ci", "--workflow", "legs.yml")
    assert "legs/on (ubuntu-latest)" in out and "legs/on (ubuntu-24.04-arm)" in out, out
    log = pulo("ci", "logs", out.split()[1])
    assert "x86_64" in log and "aarch64" in log, log
    out = pulo("ci", "--workflow", "after.yml", code=1)
    assert "skipped: Needs `broken`, which failed." in out and "never" not in out, out

    # Stopped half way.
    proc, number = follow("--workflow", "ci.yml")
    start = time.time()
    pulo("ci", "stop", str(number))
    rest = proc.communicate(timeout=30)[0]
    assert proc.returncode == 1 and f"Run {number} stopped" in rest, rest
    print(f"      stopped half way, and the follower ends {time.time() - start:.1f} s later")

    # A killed daemon.
    proc, number = follow("--workflow", "ci.yml")
    p.proc.kill()
    p.proc.wait()
    until("the VM ends", lambda: not p.vms(), 30)
    said = proc.communicate(timeout=60)[1]
    assert proc.returncode == 1 and "Lost the daemon" in said, said
    p.start()
    listed = pulo("ci", "ls")
    print("\n".join("        " + l for l in listed.splitlines()))
    assert listed.splitlines()[0].split() == ["RUN", "STATUS", "OF", "JOBS", "TIME"], listed
    got = p.show({"id": number})
    assert got["status"] == "failed" and "daemon stopped" in got["error"]["message"] + got["error"]["hint"], got

    said = pulo("ci", "setup", "--clear")
    assert "Warm disk" not in said and not list((p.home / "ci/warm").glob("*.ext4")), said
    p.nothing_left()
    p.stop()


MAC_WORKFLOW = """name: apple
on: [push]
jobs:
  build:
    runs-on: ubuntu-24.04-arm
    steps:
      - name: Make
        run: echo made-on-linux > from-linux.txt
      - uses: actions/upload-artifact@v4
        with: {name: linux, path: from-linux.txt}
  test:
    needs: build
    runs-on: macos-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/download-artifact@v4
        with: {name: linux}
      - name: Arrived
        run: grep made-on-linux from-linux.txt && sudo -n true && sw_vers -productVersion
      - name: swift test
        run: swift test
      - name: xcodebuild test
        run: xcodebuild test -scheme Tiny -destination platform=macOS -derivedDataPath build | tail -20; exit ${PIPESTATUS[0]}
        shell: bash
      - name: Wait when asked
        run: if [ -f slow ]; then echo waiting-as-asked; sleep 600; fi
      - run: echo made-on-mac > from-mac.txt
      - uses: actions/upload-artifact@v4
        with: {name: mac, path: from-mac.txt}
  use:
    needs: test
    runs-on: ubuntu-24.04-arm
    steps:
      - uses: actions/download-artifact@v4
        with: {name: mac}
      - name: Arrived
        run: grep made-on-mac from-mac.txt
"""
PACKAGE = """// swift-tools-version:5.9
import PackageDescription
let package = Package(name: "Tiny", platforms: [.macOS(.v13)],
    products: [.library(name: "Tiny", targets: ["Tiny"])],
    targets: [.target(name: "Tiny"), .testTarget(name: "TinyTests", dependencies: ["Tiny"])])
"""
TINY = "public func plus(_ a: Int, _ b: Int) -> Int { a + b }\n"
TESTS = """import XCTest
import Tiny
final class TinyTests: XCTestCase { func testAdd() { XCTAssertEqual(plus(2, 2), 4) } }
"""


class Watch:
    """The most memory one of our VMs has taken, in MB."""

    def __init__(self, p):
        self.p, self.most, self.done = p, 0, False
        self.thread = threading.Thread(target=self.look, daemon=True)
        self.thread.start()

    def look(self):
        while not self.done:
            for pid in self.p.vms():
                out = subprocess.run(["ps", "-o", "rss=", "-p", pid], capture_output=True, text=True).stdout.strip()
                self.most = max(self.most, int(out or 0) // 1024)
            time.sleep(2)

    def end(self):
        self.done = True
        self.thread.join()
        return self.most


def used(folder):
    return int(subprocess.run(["du", "-sk", folder], capture_output=True, text=True).stdout.split()[0]) / (1 << 20)


def free():
    return shutil.disk_usage("/System/Volumes/Data").free / (1 << 30)


def case_mac(work, base):
    """`pulo ci setup --mac` from the base this Mac has, then a Linux job and a macOS job that needs it:
    passing, failing and stopped half way. Artifacts go from one machine to the next."""
    old = pathlib.Path.home() / ".cache/pulo/macos"
    assert (old / "base/ready").exists(), "there is no base to copy"
    before = {f: (old / "base" / f).stat().st_mtime_ns for f in ("disk.img", "auxiliary.img", "machine.id")}
    p = Pulo(work, "apple", 46600, base, macos=old)
    for path, text in ((".github/workflows/ci.yml", MAC_WORKFLOW), ("Package.swift", PACKAGE),
                       ("Sources/Tiny/Tiny.swift", TINY), ("Tests/TinyTests/TinyTests.swift", TESTS)):
        (p.repo / path).parent.mkdir(parents=True, exist_ok=True)
        (p.repo / path).write_text(text)
    (p.repo / ".github/workflows/slow.yml").unlink()
    git(p.repo, "add", "-A")
    git(p.repo, "commit", "-qm", "a Swift package")

    def pulo(*args, code=0):
        done = subprocess.run([PULO, *args], env=p.env, cwd=p.repo, capture_output=True, text=True, timeout=1500)
        assert done.returncode == code, (args, done.returncode, done.stdout[-3000:], done.stderr[-2000:])
        return done.stdout

    p.open()
    room = free()
    watch = Watch(p)
    start = time.time()
    out = pulo("ci", "setup", "--mac", "--yes", "--accept-xcode-license")
    print(f"      setup --mac from the base here: {time.time() - start:.0f} s, VM at most {watch.end()} MB, "
          f"disk {room - free():.1f} GB more (base {used(p.home / 'ci/macos/base'):.0f} GB as du counts, mostly shared)")
    assert "isn't downloaded again" in out and "macOS base for" in out, out

    def follow(what, code, want):
        watch = Watch(p)
        start = time.time()
        out = pulo("ci", "--workflow", "ci.yml", code=code)
        run = p.ok("GET", "/v1/ci")["runs"][0]
        times = ", ".join(f"{j['name']} {j['ms'] / 1000:.0f} s" for j in run["jobs"])
        print(f"      {what}: {time.time() - start:.0f} s ({times}), VM at most {watch.end()} MB")
        states = {j["name"]: j["status"] for j in run["jobs"]}
        assert states == want, (states, out[-3000:])
        return run, [l["line"] for l in p.log(run)]

    run, lines = follow("passing", 0, {"apple/build": "passed", "apple/test": "passed", "apple/use": "passed"})
    assert any("TEST SUCCEEDED" in l for l in lines) and "made-on-mac" in lines and "made-on-linux" in lines, lines[-30:]
    (p.repo / "Tests/TinyTests/TinyTests.swift").write_text(TESTS.replace("), 4)", "), 5)"))
    run, lines = follow("failing", 1, {"apple/build": "passed", "apple/test": "failed", "apple/use": "skipped"})
    steps = {s["name"]: s["status"] for s in run["jobs"][1]["steps"]}
    assert steps["swift test"] == "failed" and run["jobs"][2]["note"] == "Needs `test`, which failed.", run
    (p.repo / "Tests/TinyTests/TinyTests.swift").write_text(TESTS)

    (p.repo / "slow").write_text("")
    r = p.run()
    until("half way", lambda: "waiting-as-asked" in [l["line"] for l in p.log(r)], 600)
    start = time.time()
    got = p.ok("POST", f"/v1/ci/{r['id']}/stop")
    until("the VM ends", lambda: not p.vms(), 20)
    print(f"      stopped half way: VM gone after {time.time() - start:.1f} s")
    states = {j["name"]: j["status"] for j in got["jobs"]}
    assert got["status"] == "stopped" and states["apple/test"] == "skipped" and states["apple/use"] == "skipped", got
    p.nothing_left()
    assert not list((p.home / "ci").glob("*.part")) and not list((p.home / "ci/runs").rglob("*.tar"))

    print(f"      the disk macOS jobs start from: {used(next((p.home / 'ci').glob('mac-*'))):.0f} GB as du counts, "
          f"free disk {room - free():.1f} GB less than at the start")
    pulo("ci", "setup", "--mac", "--clear", "--yes")
    assert not (p.home / "ci/macos").exists() and not list((p.home / "ci").glob("mac-*"))
    assert before == {f: (old / "base" / f).stat().st_mtime_ns for f in before}, "the base it was copied from changed"
    print(f"      removed; free disk {room - free():.1f} GB less than at the start")
    p.stop()


def case_setup(work, base):
    """The first run of a new Pulo prepares the machine itself, saying how far it is."""
    p = Pulo(work, "new", 46400, None)
    p.open()
    start = time.time()
    r = p.ended(p.run("bad"))
    lines = p.log(r)
    said = [l["line"] for l in lines if l["step"] == "setup"]
    print(f"      first run: {time.time() - start:.1f} s; " + " | ".join(said))
    assert r["jobs"][0]["status"] == "failed" and any(l["line"] == "[][]" for l in lines), (r, lines[-5:])
    assert said[-1].startswith("done in") and any(" of 170 MB" in s for s in said) and len(list((p.home / "ci").glob("base-*.ext4"))) == 1, (r, said)
    p.nothing_left()
    p.stop()


def main():
    cases = {name[5:]: f for name, f in globals().items() if name.startswith("case_")}
    wanted = sys.argv[1:] or list(cases)
    failed = []
    with tempfile.TemporaryDirectory(prefix="pci.", dir="/tmp") as tmp:
        work = pathlib.Path(tmp).resolve()
        base, _ = jobs.build(work) if set(wanted) - {"setup", "refusals", "demo"} else (None, None)
        for name in wanted:
            jobs.disk_space()
            start = time.time()
            try:
                cases[name](work, base)
                print(f"ok    {name} ({time.time() - start:.0f} s)", flush=True)
            except Exception as e:
                import traceback
                traceback.print_exc()
                failed.append(name)
                print(f"FAIL  {name}", flush=True)
        for pid in subprocess.run(["pgrep", "-f", str(work)], capture_output=True, text=True).stdout.split():
            os.kill(int(pid), signal.SIGKILL)
    print(f"{len(failed)} failed: {failed}" if failed else "all passed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
