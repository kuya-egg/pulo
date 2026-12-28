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
import tempfile
import time

import workspaces as W
from fake_daemon import Fake

APP = os.path.join(W.ROOT, "dist", "Pulo.app", "Contents", "MacOS", "Pulo")
SHOTS = os.path.abspath(sys.argv[2]) if sys.argv[1:2] == ["--shots"] else None
W.ENV.update(PULO_FIRST_PORT="45000")
# As in apps/mac/view.blood.
NEW, ADD, COPY_PATH, START, STOP, RESTART, RESET, RESET_CODE, REMOVE, LOGS, TRUST, START_STOP, SIDEBAR, PALETTE = 1, 2, 5, 7, 8, 9, 10, 11, 12, 13, 14, 16, 17, 18
SETTINGS, HOME, TAB_OVERVIEW, TAB_LOGS, TAB_STATS, DETAILS = 19, 20, 21, 22, 23, 24
FIND_NEXT, FIND_BACK, LOG_COPY, FOLLOW, JUMP, PICK_LOG = 26, 27, 29, 31, 32, 34
RESTART_SERVICE, ROW_APP, NEED_FIX, MORE = 4000, 6000, 8000, 999999
ROOM_AGAIN, ROOM_CLOSE, SET_MEMORY, SET_CPUS, TYPE_KEEP, USUAL_MEMORY, USUAL_CPUS, USUAL_KEEP, USUAL_IDLE, IDLE_5 = 35, 36, 37, 39, 40, 41, 42, 43, 44, 45
ONLY_OURS, ROOM_STOP, OVER_RESTART = 51, 10000, 11000
OPEN_APP, COPY_SERVICE, STOP_PROGRAM, ROW_GO = 1000, 3000, 5000, 7000


class App:
    def __init__(self, home=W.HOME):
        keep = ("HOME", "USER", "SHELL", "TMPDIR", "LOGNAME")
        env = {k: W.ENV[k] for k in keep if k in W.ENV}
        env.update(PATH="/usr/bin:/bin:/usr/sbin:/sbin", PULO_HOME=home, PULO_FIRST_PORT="45000")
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

    def logged(self, text):
        """Waits for the log view, which draws a moment after the lines come."""
        end = time.time() + 5
        while text not in self.tell("logtext"):
            assert time.time() < end, "the log never showed %r:\n%s" % (text, self.tell("logtext"))
            time.sleep(0.05)

    def motions(self):
        """What started moving since the last call: (kind, milliseconds, milliseconds before)."""
        return [(k, int(ms), int(wait)) for k, ms, wait in (l.split() for l in self.tell("motions").splitlines())]

    def kinds(self):
        return {k for k, _, _ in self.motions()}

    def moving(self):
        """What is moving now, as drawn: (animations, opacity, offset, scale, stroke, y)."""
        out = []
        for line in self.tell("moving").splitlines():
            keys, opacity, shift, scale, stroke, _, y = line.split()
            out.append((set(keys.strip(",").split(",")), int(opacity) / 100, int(shift) / 100, int(scale) / 100, int(stroke) / 100, int(y)))
        return out

    def shot(self, name):
        if SHOTS:
            os.makedirs(SHOTS, exist_ok=True)
            time.sleep(0.4)
            self.shots += 1
            picture = ["/usr/sbin/screencapture", "-x", "-o", "-l", self.tell("window").strip(), "%s/%02d-%s.png" % (SHOTS, self.shots, name)]
            # macOS now and then can't picture a window it has just changed.
            for attempt in range(3):
                if subprocess.run(picture).returncode == 0:
                    break
                time.sleep(0.5)
            else:
                subprocess.run(picture, check=True)


def memory(pid):
    out = subprocess.run(["/usr/bin/footprint", str(pid)], capture_output=True, text=True, timeout=10).stdout
    return next((line.split("Footprint:")[1].split("(")[0].strip() for line in out.splitlines() if "Footprint:" in line), "?")


def cpu_seconds(pid):
    said = subprocess.run(["/bin/ps", "-o", "time=", "-p", str(pid)], capture_output=True, text=True, timeout=10).stdout.strip()
    total = 0.0
    for part in said.split(":"):
        total = total * 60 + float(part)
    return total


def resting(app, page):
    """What the page costs while nobody touches it: the share of a core, and the footprint."""
    app.do("activate")
    app.do("rest 12000")
    time.sleep(2)
    used, began = cpu_seconds(app.p.pid), time.time()
    time.sleep(8)
    share = (cpu_seconds(app.p.pid) - used) / (time.time() - began)
    time.sleep(2)
    print("        resting on %s: CPU %.1f%%, footprint %s" % (page, share * 100, memory(app.p.pid)), flush=True)
    assert share < 0.05, "%s costs %.1f%% at rest" % (page, share * 100)


def settings_story(app, port):
    """With agent-1 ready: the settings, a start refused for want of room, This Mac's filter, and
    what Stats and Logs cost. All against the real daemon."""
    def kept():
        return json.loads(W.pulo("settings", "--json"))

    usual = kept()["usual"]
    app.do("row agent-1")
    app.do("tab %d" % TAB_STATS)
    app.see("CPU, ", without=["collecting"])
    end = time.time() + 10
    while "%" not in app.tell("chart CPU 995"):
        assert time.time() < end, "the chart says nothing under the pointer: %r" % app.tell("chart CPU 995")
        time.sleep(0.2)
    assert " at " in app.tell("chart Memory 995")
    app.shot("stats")
    resting(app, "Stats")
    app.do("tab %d" % TAB_LOGS)
    app.see("Log all:")
    app.shot("logs")
    resting(app, "Logs")

    app.do("menu %d" % SETTINGS)
    app.see("Memory for all workspaces: ", "Keep free on disk: 10 GB")
    app.shot("settings")
    app.do("activate")
    app.do("slide %d 2" % SET_MEMORY)  # the pointer at the slider's start: 1 GB
    app.see("Memory for all workspaces: 1 GB", "Saved memory_mb", "Over the limit: agent-1")
    assert kept()["memory_mb"] == 1024
    app.shot("settings-over")
    app.do("click %d" % OVER_RESTART)
    app.see("No room: agent-1 needs", seconds=30)
    app.shot("refused")
    app.do("click %d" % ROOM_CLOSE)
    app.see(without=["No room:"])
    app.do("row agent-1")
    app.see("notes · Stopped")
    app.do("click %d" % START_STOP)
    app.see("No room: agent-1 needs")
    app.shot("refused-workspace")
    app.do("click %d" % SETTINGS)  # Change the limit
    app.see("Memory for all workspaces: 1 GB")
    app.do("click %d" % USUAL_MEMORY)
    app.see("Saved memory_mb", without=["Memory for all workspaces: 1 GB"])
    assert kept()["memory_mb"] == usual["memory_mb"]
    app.do("click %d" % ROOM_AGAIN)
    app.do("row agent-1")
    app.see("notes · Ready", without=["No room:"], seconds=30)
    W.say("a limit set by sliding refuses a start, says why, and Try Again starts it once there is room")

    app.do("menu %d" % SETTINGS)
    app.see("Cores for each workspace: 2")
    app.do("slide %d 2" % SET_CPUS)
    app.see("Cores for each workspace: 1", "Saved cpus")
    app.do("click %d" % USUAL_CPUS)
    app.see("Cores for each workspace: 2")
    app.do("enter %d 11" % TYPE_KEEP)
    app.see("Keep free on disk: 11 GB", "Saved keep_free_mb")
    app.do("click %d" % USUAL_KEEP)
    app.see("Keep free on disk: 10 GB")
    app.do("click %d" % IDLE_5)
    app.see("Stop idle workspaces after: 5 minutes", "Saved idle_minutes")
    assert kept()["idle_minutes"] == 5
    app.do("click %d" % USUAL_IDLE)
    app.see("Stop idle workspaces after: 10 minutes")
    assert kept()["cpus"] == usual["cpus"] and kept()["keep_free_mb"] == usual["keep_free_mb"]
    W.say("settings are saved as they change and go back to the usual ones")

    app.do("row This Mac")
    app.see("%d  node" % port)
    app.do("filter %d" % port)
    app.see("Filter: %d only-ours=false" % port, "%d  node" % port)
    app.do("filter nothing-listens-like-this")
    app.see(without=["%d  node" % port])
    app.shot("this-mac-nothing")
    app.do("filter ")
    app.do("activate")
    app.do("click %d" % ONLY_OURS)  # the switch
    app.see("only-ours=true", "%d  node" % port)
    app.shot("this-mac-ours")
    app.do("click %d" % ONLY_OURS)
    app.see(without=["only-ours=true"])
    app.do("row agent-1")
    W.say("This Mac narrows to what is typed and to Pulo's own")


def fake_story():
    """What one real workspace can't show: several to stop to make room, and a full home page."""
    home = tempfile.mkdtemp(prefix="pulo-fake.", dir="/tmp")
    os.makedirs(home + "/notes")
    with Fake(home + "/pulo.sock", home + "/notes") as fake:
        for name in ["agent-1", "agent-2", "agent-10", "checkout", "search", "docs"]:
            fake.add(name)
        stopped = fake.workspaces[4]
        stopped["status"] = "stopped"
        for part in stopped["apps"]:
            part["status"] = "stopped"
        app = App(home)
        app.see("5 of 6 workspaces are running.", "agent-2", seconds=30)
        rows = [l for l in app.tell("screen").splitlines() if "agent-" in l]
        assert rows.index(next(l for l in rows if "agent-2 " in l)) < rows.index(next(l for l in rows if "agent-10" in l))
        time.sleep(4.5)
        app.shot("fake-home")
        fake.workspaces[2]["status"] = "degraded"
        fake.workspaces[2]["apps"][0]["status"] = "unhealthy"
        app.see("agent-2 needs you.")
        app.shot("fake-home-broken")
        app.do("row checkout")
        fake.refuse = ("checkout needs 2 GB, and 10 GB of the 11 GB you allow Pulo are in use.",
                       "Stop what you can, largest first: agent-1 (2 GB), agent-10 (2 GB), search (2 GB), or allow Pulo more with 'pulo settings set memory 12g'.")
        app.do("click %d" % START_STOP)
        app.see("No room: checkout needs", "could stop agent-1", "could stop agent-10", "could stop search")
        app.shot("fake-refused")
        app.do("activate")
        app.do("click %d" % (ROOM_STOP + 1))  # Stop agent-10
        app.see(without=["could stop agent-10"])
        assert any(path.endswith("/3/stop") for _, path, _ in fake.requests)
        fake.refuse = None
        app.do("click %d" % ROOM_AGAIN)
        app.see("checkout  notes · Ready", without=["No room:"])
        app.p.stdin.write("quit\n")
        app.p.wait(5)
    W.shutil.rmtree(home)
    W.say("a refusal names what can be stopped, one button each (pretend daemon)")


def motion_story(app):
    """With a ready workspace on the window: what moves, when it doesn't, and what idle costs."""
    app.motions()
    app.do("row This Mac")
    assert {"select", "enter"} <= app.kinds(), "another page didn't come in"
    time.sleep(2.5)  # several polls
    again = app.kinds() & {"select", "enter", "status", "row-in", "row-out", "draw"}
    assert not again, "polling moved: %s" % again

    # A second change half way starts from where the first has got to. Rows close together glide.
    app.do("row agent-1")
    time.sleep(0.6)
    app.do("slow 20")
    highlight = lambda: [y for keys, _, _, _, _, y in app.moving() if keys == {"shift"}]
    app.do("row notes")
    time.sleep(1.2)
    before = highlight()
    app.do("row agent-1")
    after = highlight()
    assert len(before) == 1 and len(after) == 1 and abs(before[0] - after[0]) <= 6, "the highlight jumped: %s %s" % (before, after)
    time.sleep(0.8)
    later = highlight()
    assert later[0] > after[0], "the highlight didn't turn back: %s %s" % (after, later)
    entering = [o for keys, o, _, _, _, _ in app.moving() if {"shift", "opacity"} <= keys]
    assert entering and all(o < 1 for o in entering), "the page wasn't part way in: %s" % entering
    app.do("slow 1")
    time.sleep(5)  # what was started slowed runs out
    app.motions()
    app.do("row This Mac")  # far down: faded there, not glided
    said = app.motions()
    assert ("select", 120, 0) in said and not highlight(), "%s %s" % (said, app.moving())
    assert max(wait + ms for k, ms, wait in said if k == "enter") <= 200, "a new page must be readable in 200 ms: %s" % said
    time.sleep(0.5)

    app.do("reduce on")
    app.motions()
    app.do("row agent-1")
    assert {"select", "enter"} <= app.kinds()
    assert all(t == 0 and c == 1 for _, _, t, c, _, _ in app.moving()), "something moved with Reduce Motion: %s" % app.moving()
    app.do("menu %d" % REMOVE)
    app.see("Sheet: Remove agent-1?")
    assert all(t == 0 and c == 1 for _, _, t, c, _, _ in app.moving())
    app.do("key escape")
    app.do("reduce off")
    time.sleep(0.4)

    app.motions()
    app.do("click %d" % TAB_LOGS)  # a real press and release
    app.see("Log all:")
    said = app.motions()
    assert {"press", "release", "tab"} <= {k for k, _, _ in said}, said
    assert ("tab", 250, 0) in said, said
    time.sleep(0.6)
    app.do("menu %d" % TAB_OVERVIEW)
    app.see(without=["Log all:"])
    time.sleep(0.4)
    app.motions()
    app.do("key command-l")
    app.see("Log all:")
    assert ("tab", 100, 0) in app.motions(), "⌘L must be quick"
    app.do("menu %d" % TAB_OVERVIEW)
    app.do("menu %d" % REMOVE)
    app.see("Sheet: Remove agent-1?")
    assert ("dialog-in", 160, 0) in app.motions()
    app.do("key escape")
    app.see("Sheet: \n")
    assert ("dialog-out", 110, 0) in app.motions()

    time.sleep(2)
    app.do("activate")
    app.do("rest 12000")
    time.sleep(1)
    used, began = cpu_seconds(app.p.pid), time.time()
    time.sleep(8)
    share = (cpu_seconds(app.p.pid) - used) / (time.time() - began)
    time.sleep(3)
    assert app.moving() == [], "idle, yet moving: %s" % app.moving()
    print("        idle CPU: %.1f%%" % (share * 100), flush=True)
    assert share < 0.03, "idle CPU %.1f%%" % (share * 100)
    W.say("motions start when something changes, turn from where they are, and only fade with Reduce Motion")


def pointer_story(app, url, path):
    """With agent-1 ready on the window: every kind of button, a tab, a row, a result of the palette
    and the menus behind More and the pop-up, each with the pointer."""
    def said(command, start=""):
        end = time.time() + 5
        while True:
            got = app.tell(command).strip()
            if got.startswith(start) and got:
                return got
            assert time.time() < end, "%s said %r" % (command, got)
            time.sleep(0.05)

    app.do("activate")
    app.do("sideclick This Mac")
    app.see("This Mac  Pulo uses")
    app.do("sideclick agent-1")
    app.see("agent-1  notes · Ready")
    app.do("click %d" % SIDEBAR)  # the sidebar's own button, then the header's
    app.do("click %d" % SIDEBAR)
    app.do("click %d" % NEW)
    app.see("Sheet: New Workspace")
    app.do("click 1")  # Cancel
    app.see("Sheet: \n")
    app.do("click %d" % PALETTE)
    app.do("search this mac")
    app.see("* This Mac")
    app.do("resultclick 0")
    app.see("Sheet: \n", "This Mac  Pulo uses")
    app.do("sideclick agent-1")
    app.see("notes · Ready")

    app.do("menuclick %d 2" % MORE)  # the second line: Copy Path
    assert said("clipboard", "/") == path
    app.do("click %d" % COPY_SERVICE)
    said("clipboard", "postgres://")
    app.do("click %d" % DETAILS)
    app.see("Details are open")
    app.do("click %d" % DETAILS)
    app.see(without=["Details are open"])

    app.do("click %d" % TAB_LOGS)
    app.see("Log all:", "Sources: ")
    app.logged("listening on port")
    app.do("find listening")
    first = said("found")
    assert not first.startswith("0 "), first
    app.do("click %d" % FIND_BACK)
    app.do("click %d" % FIND_NEXT)
    assert said("found") == first
    app.do("click %d" % LOG_COPY)
    assert "listening on port" in said("clipboard")
    app.do("click %d" % FOLLOW)
    said("following", "false")
    app.do("click %d" % JUMP)
    said("following", "true")
    app.do("menuclick %d 1" % PICK_LOG)  # the first source after All
    app.see("Log ", without=["Log all:"])
    app.do("log 0")
    app.do("click %d" % TAB_STATS)
    app.see("CPU, ")
    app.do("click %d" % TAB_OVERVIEW)
    app.see(without=["Log "])

    app.do("click %d" % RESTART_SERVICE)  # a row's button
    app.see("Restarting")
    app.see("notes · Ready", without=["Restarting"])
    app.do("click %d" % START_STOP)  # Stop, in the header
    app.see("notes · Stopped")
    app.do("click %d" % START)  # Start, on the page's card
    app.see("notes · Ready")
    app.do("menu %d" % RESTART)
    app.see("Sheet: Restart")
    app.do("click 0")  # a dialog's filled button
    app.see("Restarting")
    app.see("notes · Ready", without=["Restarting"])

    app.do("menu %d" % HOME)
    app.see("Everything is running.")
    app.do("click %d" % ROW_GO)  # Open, on Home
    app.see("agent-1  notes · Ready")
    W.psql(url, "drop table notes")
    app.do("menu %d" % HOME)
    app.see("needs you.")
    app.do("click %d" % NEED_FIX)  # the fix, on Home
    app.see("Everything is running.", seconds=30)
    app.do("activate")
    time.sleep(0.3)
    app.do("sideclick agent-1")
    app.see("agent-1  notes · Ready")
    W.say("every kind of button works under the pointer, as do tabs, rows, results and menus")


def palette_story(app):
    """With a ready workspace on the window: the ⌘K palette, opened, searched, used and put away."""
    closed = "Sheet: \n"
    app.motions()
    app.do("key command-k")
    screen = app.see("Sheet: Palette", "* Open App", "- Stop", "- agent-1  notes", "- Add Project…")
    assert "- Start  " not in screen and "- Trust" not in screen, "offers what can't be done:\n%s" % screen
    assert ("dialog-in", 100, 0) in app.motions(), "opened with a key it must be quick"
    app.shot("palette")
    app.do("menu %d" % RESET)  # a sheet: the menus do nothing behind it
    app.see("notes · Ready", without=["Resetting"])
    app.do("search sto")
    app.see("Search: sto", "* Stop")
    app.shot("palette-filtered")
    app.do("search zzzz")
    app.see("No results")
    app.shot("palette-empty")
    app.do("key return")  # nothing to run
    app.see("Sheet: Palette")
    app.do("key escape")
    app.see(closed)

    app.do("click %d" % PALETTE)  # the sidebar's search button, by the pointer
    app.see("Sheet: Palette")
    app.do("key command-k")
    app.see(closed)

    app.do("menu %d" % PALETTE)
    app.do("search this mac")
    app.see("* This Mac")
    app.do("key return")
    app.see(closed, "This Mac  Pulo uses")
    app.do("menu %d" % PALETTE)
    app.do("search agent")
    app.see("* agent-1  notes")
    app.do("key return")
    app.see(closed, "agent-1  notes · Ready")

    app.do("menu %d" % PALETTE)
    app.do("search re")
    first = next(l for l in app.see("Search: re").splitlines() if l.startswith("* "))
    app.do("key down")
    app.see("Search: re", without=[first])
    app.do("key up")
    app.see(first)
    app.do("search logs")
    app.see("* Logs")
    app.do("result 0")
    app.see(closed, "Log all:")
    app.do("menu %d" % PALETTE)
    app.do("search overview")
    app.do("key return")
    app.see(closed, without=["Log all:"])

    app.do("menu %d" % PALETTE)
    app.do("search remove")
    app.see("* Remove…")
    app.do("key return")
    app.see("Sheet: Remove agent-1?")  # removing still asks
    app.do("key escape")
    app.see(closed, "agent-1  notes · Ready")
    W.say("the palette opens, filters, runs, goes places and closes")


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
    app.do("click %d" % ADD)  # the first step's button
    app.do("folder " + W.REPO)
    app.see("haven't been approved", "setup: npm ci", "app web: node server.js", "Can: trust")
    app.shot("not-approved")
    app.cannot("toolbar %d" % NEW)
    app.do("click %d" % TRUST)
    app.see("No workspaces in notes yet.", "Can: create")
    if SHOTS:
        app.do("activate")
    app.shot("no-workspaces")

    app.do("toolbar %d" % NEW)
    app.see("Sheet: New Workspace")
    app.shot("new")
    app.do("key escape")
    app.see("Sheet: \n", "No workspaces in notes yet.")
    app.do("toolbar %d" % NEW)
    app.see("Sheet: New Workspace")
    began = time.time()
    app.motions()
    app.do("answer 0")
    app.see("Creating", "Copy the code", ">2   agent-1")
    app.shot("creating")
    app.see("agent-1  notes · Ready", "web  http://localhost:45", seconds=60)
    W.times.append(("a workspace made in the app", time.time() - began))
    said = app.kinds()
    assert {"row-in", "draw", "fill", "status"} <= said, "a creation must show its steps finishing: %s" % said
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

    app.do("tab %d" % TAB_LOGS)
    app.see("Log all:", "Sources: ")
    app.logged("listening on port")
    W.pulo("run", "agent-1", "--", "echo", "hello from an agent")
    app.see("run-", "hello from an agent")
    if SHOTS:  # The window's buttons only have their colours while it is in front.
        app.do("activate")
    app.shot("ready")
    app.do("menu %d" % SIDEBAR)
    app.shot("sidebar-hidden")
    app.do("toolbar %d" % SIDEBAR)  # the header's button, there while the sidebar is away
    app.cannot("toolbar %d" % OPEN_APP)
    sources = next(l for l in app.see("Sources: ", " run-").splitlines() if l.startswith("Sources: ")).split()[1:]
    run = next(name for name in sources if name.startswith("run-"))
    app.do("log %d" % (1 + sources.index(run)))
    app.see("Log %s: " % run)
    app.logged("hello from an agent")
    app.do("log 0")
    app.do("tab %d" % TAB_OVERVIEW)
    app.see(without=["Log "])
    app.do("press %d" % DETAILS)
    app.see("Details are open")
    app.do("press %d" % DETAILS)
    app.see(without=["Details are open"])

    palette_story(app)
    motion_story(app)

    # Wrecked by the agent, reset by the person in Terminal: the app follows.
    app.motions()
    W.psql(url, "drop table notes")
    app.see("Problem", "unhealthy")
    assert {"status", "pulse"} <= app.kinds()
    app.shot("degraded")
    reset = subprocess.Popen([W.PULO, "reset", "agent-1"], env=W.ENV, cwd=W.REPO, stdout=subprocess.DEVNULL)
    app.see("Resetting", "Can: ", without=["Can: create open copy_path copy_url stop"])
    app.do("close")
    time.sleep(0.2)
    assert not [m for m in app.moving() if {"spin", "breathe"} & m[0]], "an arc turns in a closed window"
    app.do("reopen")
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

    app.do("menu %d" % HOME)
    app.see("Home  ", "Everything is running.")
    app.shot("home")
    app.do("rowclick %d" % ROW_GO)  # the pointer on the row's words
    app.see("agent-1  notes · Ready")
    app.do("menu %d" % HOME)
    app.see("Everything is running.")
    app.do("press %d" % ROW_GO)  # its Open button
    app.see("agent-1  notes · Ready")
    W.say("Home says how everything is and a row opens its workspace")

    # What the daemon measures: a rate after two looks, and the limit it keeps.
    app.do("menu %d" % HOME)
    app.see("% CPU", " MB", " you allow", "really in use")
    app.shot("home-measured")
    app.do("row agent-1")
    app.do("tab %d" % TAB_STATS)
    app.see("  web  app  ", "  db  service  ", "% CPU", "CPU, ", "Memory, ")
    app.shot("stats")
    app.do("menu %d" % SETTINGS)
    app.see("Memory for all workspaces: ", " GB", "Stop idle workspaces after: ")
    app.shot("settings")
    app.do("row agent-1")
    app.see("agent-1  notes · Ready")
    W.say("Home, Stats and Settings show what the daemon measures and keeps")
    pointer_story(app, url, w["path"])
    settings_story(app, port)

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
    app.do("tab %d" % TAB_LOGS)
    app.see("Log all:")
    app.do("tab %d" % TAB_OVERVIEW)
    app.see(without=["Log all:"])
    app.do("size 960 640")
    app.do("row This Mac")
    app.do("row agent-1")

    with open(os.path.join(w["path"], "new-file.txt"), "w") as f:
        f.write("work\n")
    app.see("Uncommitted changes: 1")
    app.do("menu %d" % REMOVE)
    app.see("Sheet: Remove agent-1?")
    app.shot("remove")
    app.do("key return")  # removing is never what Return does
    app.see("Sheet: Remove agent-1?")
    app.do("click 1")  # the pointer on Cancel
    app.see("Sheet: \n", "notes · Ready")
    app.do("menu %d" % REMOVE)
    app.see("Sheet: Remove agent-1?")
    app.do("key escape")
    app.see("Sheet: \n", "notes · Ready")
    app.do("menu %d" % REMOVE)
    app.see("Sheet: Remove agent-1?")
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
    app.see("Everything is running.")
    app.do("row agent-1")
    app.see("notes · Ready")
    app.do("menu %d" % REMOVE)
    app.see("Sheet: Remove agent-1?")
    app.motions()
    app.do("activate")  # a window behind takes the first click to come forward
    time.sleep(0.5)
    app.do("click 0")  # Remove, in red
    app.see("No workspaces in notes yet.", ">1 notes")
    assert subprocess.run(["pgrep", "-P", str(app.p.pid)], capture_output=True, text=True).stdout == "", "a finished helper was left as a zombie"
    assert not os.path.exists(w["path"]) and not W.open_port(port)
    W.git("rev-parse", "--verify", "refs/heads/pulo/agent-1")
    assert "row-out" in app.kinds()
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
    app.do("row notes")
    time.sleep(0.6)
    app.motions()
    app.do("row broken")
    assert not app.kinds() & {"draw", "fill", "status"}, "a page that opens must not replay what had happened"
    W.say("a failure names its step, reason and next move")
    app.p.stdin.write("quit\n")
    app.p.wait(5)
    W.pulo("rm", "broken", "--force", "--yes")
    W.pulo("daemon", "stop")
    fake_story()


if __name__ == "__main__":
    if not os.path.exists(APP):
        W.shutil.rmtree(W.HOME)
        sys.exit("%s is missing; run tools/build-app.sh first" % APP)
    W.main(story, 240)
