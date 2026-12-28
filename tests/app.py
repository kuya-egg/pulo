#!/usr/bin/env python3
"""The Mac app, for real: dist/Pulo.app worked through its own buttons, menus and sheets, with real
workspaces of examples/demo-app. It is started as the Finder would, with next to no PATH.

app.py             the whole story
app.py --shots DIR also takes pictures of the window in DIR (needs leave to record the screen)

Build first: tools/build-app.sh. Needs what tests/workspaces.py needs. Uses ports 45000-45999. A
window shows while it runs, but doesn't take the focus. Stops itself."""
import json
import os
import subprocess
import sys
import time

import workspaces as W

APP = os.path.join(W.ROOT, "dist", "Pulo.app", "Contents", "MacOS", "Pulo")
SHOTS = os.path.abspath(sys.argv[2]) if sys.argv[1:2] == ["--shots"] else None
W.ENV.update(PULO_FIRST_PORT="45000")
# As in apps/mac/view.blood.
NEW, ADD, COPY_PATH, START, STOP, RESTART, RESET, RESET_CODE, REMOVE, LOGS, TRUST, START_STOP = 1, 2, 5, 7, 8, 9, 10, 11, 12, 13, 14, 16
OPEN_APP, COPY_SERVICE, STOP_PROGRAM = 1000, 3000, 5000


class App:
    def __init__(self):
        keep = ("HOME", "USER", "SHELL", "TMPDIR", "LOGNAME")
        env = {k: W.ENV[k] for k in keep if k in W.ENV}
        env.update(PATH="/usr/bin:/bin:/usr/sbin:/sbin", PULO_HOME=W.HOME, PULO_FIRST_PORT="45000")
        self.p = subprocess.Popen([APP, "--drive"], env=env, cwd="/", stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
        W.started.append(self.p)
        self.shots = 0

    def tell(self, line):
        self.p.stdin.write(line + "\n")
        out = []
        while True:
            got = self.p.stdout.readline()
            assert got, "the app ended: %s" % self.p.wait(5)
            if got == ".\n":
                return "".join(out)
            out.append(got)

    def do(self, line):
        said = self.tell(line)
        assert not said.startswith("no:"), said + self.tell("screen")

    def cannot(self, line):
        assert self.tell(line).startswith("no:"), "it could: %s\n%s" % (line, self.tell("screen"))

    def see(self, *texts, seconds=15, without=()):
        """Waits until all of these are on the screen."""
        end = time.time() + seconds
        while True:
            screen = self.tell("screen")
            if all(t in screen for t in texts) and not any(t in screen for t in without):
                return screen
            assert time.time() < end, "never showed %r without %r:\n%s" % (texts, without, screen)
            time.sleep(0.03)

    def shot(self, name):
        if SHOTS:
            os.makedirs(SHOTS, exist_ok=True)
            time.sleep(0.4)
            self.shots += 1
            subprocess.run(["/usr/sbin/screencapture", "-x", "-o", "-l", self.tell("window").strip(), "%s/%02d-%s.png" % (SHOTS, self.shots, name)], check=True)


def memory(pid):
    out = subprocess.run(["/usr/bin/footprint", str(pid)], capture_output=True, text=True, timeout=10).stdout
    return next((line.split("Footprint:")[1].split("(")[0].strip() for line in out.splitlines() if "Footprint:" in line), "?")


def story():
    W.shutil.copytree(os.path.join(W.ROOT, "examples", "demo-app"), W.REPO, ignore=W.shutil.ignore_patterns("node_modules"))
    subprocess.run(["git", "init", "-q", "-b", "main", W.REPO], check=True, timeout=10)
    W.git("add", ".")
    W.git("commit", "-qm", "The notes app")

    began = time.time()
    app = App()
    # The first time after a build, macOS checks the program before it runs.
    app.see("No projects yet.", seconds=60)
    W.times.append(("opening the app with nothing running", time.time() - began))
    app.shot("first-launch")
    W.say("opened with nothing running; the app started the daemon by itself")

    app.cannot("toolbar %d" % NEW)
    app.do("menu %d" % ADD)
    app.do("folder " + W.REPO)
    app.see("haven't been approved", "setup: npm ci", "app web: node server.js", "Can: trust")
    app.shot("not-approved")
    app.do("light")
    app.shot("not-approved-light")
    app.do("dark")
    app.cannot("toolbar %d" % NEW)
    app.do("press %d" % TRUST)
    app.see("No workspaces in notes yet.", "Can: create")
    if SHOTS:
        app.do("activate")
    app.shot("no-workspaces")

    app.do("toolbar %d" % NEW)
    app.see("Sheet: New Workspace")
    app.shot("new")
    began = time.time()
    app.do("answer 0")
    app.see("Creating", "Copy the code", ">1   agent-1")
    app.shot("creating")
    app.see("agent-1  notes · Ready", "web  http://localhost:45", seconds=60)
    W.times.append(("a workspace made in the app", time.time() - began))
    w = json.loads(W.pulo("show", "agent-1", "--json"))
    port, address = w["apps"][0]["port"], w["services"][0]["address"]
    assert W.NOTES in W.get(port)[1], "npm and node were not found by a daemon the app started"
    W.say("added a project, approved it and made a workspace")

    app.do("menu %d" % COPY_PATH)
    assert app.tell("clipboard").strip() == w["path"]
    app.do("press %d" % COPY_SERVICE)
    url = ""
    for _ in range(100):
        url = app.tell("clipboard").strip()
        if url.startswith("postgres://"):
            break
        time.sleep(0.03)
    assert address in url and url not in app.tell("screen"), "the password must not be on the screen"
    assert W.psql(url, "select count(*) from notes").strip() == "220000"

    app.do("toolbar %d" % LOGS)
    app.see("Log web:\n", "listening on port")
    assert "listening on port" in app.tell("logtext")
    W.pulo("run", "agent-1", "--", "echo", "hello from an agent")
    app.see("run-", "hello from an agent")
    app.shot("ready")
    app.do("light")
    app.shot("ready-light")
    if SHOTS:  # The accent colour only shows in the active window.
        app.do("activate")
        app.shot("active-light")
    app.do("log 3")
    app.see("Log run-", "\nhello from an agent")
    app.do("menu %d" % LOGS)
    app.see(without=["Log web", "Log run-"])

    # Wrecked by the agent, reset by the person in Terminal: the app follows.
    W.psql(url, "drop table notes")
    app.see("Problem", "unhealthy")
    app.shot("degraded-light")
    app.do("dark")
    app.shot("degraded")
    reset = subprocess.Popen([W.PULO, "reset", "agent-1"], env=W.ENV, cwd=W.REPO, stdout=subprocess.DEVNULL)
    app.see("Resetting", "Can: ", without=["Can: create open copy_path copy_url stop"])
    app.cannot("toolbar %d" % RESET)
    app.shot("resetting")
    assert reset.wait(20) == 0
    app.see("notes · Ready", without=["Resetting"])
    W.say("the app followed a reset started in Terminal")
    W.psql(url, "drop table notes")
    began = time.time()
    app.do("toolbar %d" % RESET)
    app.see("Resetting")
    app.see("notes · Ready", without=["Resetting"])
    W.times.append(("a reset in the app", time.time() - began))
    assert W.NOTES in W.get(port)[1]

    app.do("menu %d" % RESTART)
    app.see("Sheet: Restart")
    app.do("answer 0")
    app.see("Restarting")
    app.see("notes · Ready", without=["Restarting"])
    app.do("toolbar %d" % START_STOP)
    app.see("notes · Stopped", "Press Start to run it.", "Can: create copy_path start")
    app.shot("stopped")
    assert not W.open_port(port)
    app.do("toolbar %d" % START_STOP)
    app.see("notes · Ready")
    W.say("reset, restart, stop and start work")

    app.do("menu %d" % NEW)
    app.do("type 1 agent-1")
    app.do("answer 0")
    app.see("Sheet: Couldn't create agent-1")
    app.do("answer 0")
    app.do("row This Mac")
    app.see("This Mac  Pulo uses", "%d  node" % port, "notes  agent-1")
    app.shot("this-mac")
    app.do("size 700 460")
    app.do("row agent-1")
    app.shot("small")
    app.do("size 960 640")
    app.do("row This Mac")
    app.do("row agent-1")

    with open(os.path.join(w["path"], "new-file.txt"), "w") as f:
        f.write("work\n")
    app.see("Uncommitted changes: 1")
    app.do("menu %d" % REMOVE)
    app.see("Sheet: Remove agent-1?")
    app.shot("remove")
    # The agent goes on writing while the question is open.
    with open(os.path.join(w["path"], "later.txt"), "w") as f:
        f.write("more work\n")
    app.do("answer 0")
    app.see("Sheet: Remove agent-1?")
    app.shot("remove-changed")
    app.do("answer 1")
    app.see("notes · Ready")
    assert os.path.exists(os.path.join(w["path"], "new-file.txt")) and os.path.exists(os.path.join(w["path"], "later.txt"))

    # The daemon dies while everything runs.
    daemon = json.loads(W.pulo("daemon", "status", "--json"))["pid"]
    os.kill(daemon, W.signal.SIGKILL)
    W.get(port)
    end = time.time() + 15
    while time.time() < end:
        time.sleep(0.2)
        said = subprocess.run([W.PULO, "daemon", "status", "--json"], env=W.ENV, capture_output=True, text=True).stdout
        if '"running":true' in said.replace(" ", ""):
            break
    app.see("notes · Ready", "Can: create", without=["can't be reached", "Starting"])
    W.say("the daemon was killed; the app brought it back")

    print("        memory: %s" % memory(app.p.pid), flush=True)
    app.do("close")
    app.do("menu %d" % RESET)  # only shows the window: nothing is reset unseen
    app.see("notes · Ready", without=["Resetting"])
    app.do("close")
    app.do("reopen")
    app.see("notes · Ready", "Can: create")
    app.p.stdin.write("terminate\n")  # as Quit, a logout or a shutdown does
    assert app.p.wait(5) == 0 and W.NOTES in W.get(port)[1], "quitting the app must not stop workspaces"

    app = App()
    app.see("notes · Ready")
    app.do("menu %d" % REMOVE)
    app.see("Sheet: Remove agent-1?")
    app.do("answer 0")
    app.see("No workspaces in notes yet.", ">0 notes")
    assert subprocess.run(["pgrep", "-P", str(app.p.pid)], capture_output=True, text=True).stdout == "", "a finished helper was left as a zombie"
    assert not os.path.exists(w["path"]) and not W.open_port(port)
    W.git("rev-parse", "--verify", "refs/heads/pulo/agent-1")
    W.say("quitting left the workspace running; removing it after a second look worked")

    # An app that can't start: the failing step and its reason are shown.
    with open(os.path.join(W.REPO, "pulo.yaml")) as f:
        good = f.read()
    with open(os.path.join(W.REPO, "pulo.yaml"), "w") as f:
        f.write(good.replace("run: node server.js", "run: echo the port is taken; exit 3"))
    app.see("haven't been approved")
    app.do("press %d" % TRUST)
    app.see("Can: create")
    app.do("toolbar %d" % NEW)
    app.do("type 1 broken")
    app.do("answer 0")
    app.see("notes · Failed", "Create failed: The app web exited.", "the port is taken", "then press Start", "[xmark] Start apps", seconds=30)
    app.shot("failed")
    W.say("a failure names its step, reason and next move")
    app.p.stdin.write("quit\n")
    app.p.wait(5)
    W.pulo("rm", "broken", "--force", "--yes")
    W.pulo("daemon", "stop")


if __name__ == "__main__":
    if not os.path.exists(APP):
        W.shutil.rmtree(W.HOME)
        sys.exit("%s is missing; run tools/build-app.sh first" % APP)
    W.main(story, 120)
