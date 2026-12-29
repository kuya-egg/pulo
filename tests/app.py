#!/usr/bin/env python3
"""The Mac app, for real: dist/Pulo.app worked through its own buttons, menus and sheets, with real
workspaces of examples/demo-app. It is started as the Finder would, with next to no PATH.

app.py             the whole story
app.py --shots DIR also takes pictures of the window in DIR (needs leave to record the screen)
app.py [--shots DIR] --pretend   only the parts with made-up daemons

Build first: tools/build-app.sh. Needs what tests/workspaces.py needs. Uses ports 45000-45999. A
window shows while it runs, but doesn't take the focus. Stops itself."""
import json
import os
import subprocess
import sys
import tempfile
import time

import workspaces as W
from fake_daemon import Fake, Refused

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
MAP, FIT, CONNECT, MAP_FIX = 52, 53, 54, 20000
PANEL_LOGS, PANEL_CONNECT, PANEL_UNLINK, PANEL_CLOSE, PANEL_GO = 56, 58, 59, 60, 61
OPEN_APP, COPY_SERVICE, STOP_PROGRAM, ROW_GO = 1000, 3000, 5000, 7000
CI_PAGE, TAB_CI, RUN_CHECKS, CI_BACK, CI_STOP, CI_AGAIN, CI_SETUP, CI_CLOSE_LOG, CI_EXAMPLE, PANEL_CHECKS = range(63, 73)
CI_RUN, CI_JOB, CI_STEP, STEPS = 1000000, 40000, 50000, 200
MAC_PORTS, MAC_TOOLS, MAC_DATABASES, MAC_CONTAINERS, INSTALL_STOP, INSTALL_COPY, INSTALL_CLOSE = range(73, 80)
JOBS_SETUP, JOBS_CANCEL, JOBS_AGREE, JOBS_XCODE_LICENCE, JOBS_MAC_LICENCE, JOBS_STOP, JOBS_REMOVE = range(80, 87)
SET_CI_MEMORY, USUAL_CI_MEMORY, INSTALL = 87, 89, 35000
KUBE_PAGE, KUBE_START, KUBE_STOP, KUBE_KEEP, KUBE_COPY, KUBE_RESET, KUBE_REMOVE = range(90, 97)
KUBE_EMPTY, KUBE_PORT, KUBE_POD, KUBE_FREE = 900000000, 910000000, 920000000, 930000000
DB_PAGE, DB_ROWS, DB_STRUCTURE, DB_PREV, DB_NEXT = range(97, 102)
DB_REFRESH, DB_APPLY, DB_CLEAR, DB_COPY, DB_CLOSE, DB_START, DB_RETRY = range(102, 109)
DB_QUERY, DB_ADD, DB_REMOVE, DB_MORE, DB_WRITE, DB_ADD_ROW, DB_DELETE_ROW, DB_SET, DB_SET_NULL, DB_SAVE, DB_DISCARD, DB_RUN, DB_STOP = range(111, 124)
BROWSE_SERVICE, ADD_LOCAL, COPY_ADDRESS = 15000, 16000, 17000


class App:
    def __init__(self, home=W.HOME):
        keep = ("HOME", "USER", "SHELL", "TMPDIR", "LOGNAME")
        env = {k: W.ENV[k] for k in keep if k in W.ENV}
        env.update(PATH="/usr/bin:/bin:/usr/sbin:/sbin", PULO_HOME=home, PULO_FIRST_PORT="45000", PULO_PROXY_PORT=W.ENV["PULO_PROXY_PORT"])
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

    def front(self):
        """Brings the window in front, which the pointer needs for lists and menus. macOS may leave
        the app behind the one the person at the Mac is using, so System Events is asked too."""
        self.do("activate")
        subprocess.run(["/usr/bin/osascript", "-e", 'tell application "System Events" to set frontmost of (first process whose unix id is %d) to true' % self.p.pid],
                       capture_output=True, timeout=20)
        time.sleep(0.2)

    def pointed(self, click, shows, without=()):
        """A click that needs the window in front, again if the person at the Mac took that back."""
        for _ in range(10):
            self.front()
            self.do(click)
            end = time.time() + 1.5
            while time.time() < end:
                screen = self.tell("screen")
                if shows in screen and not any(t in screen for t in without):
                    return
                time.sleep(0.05)
        raise AssertionError("%s never showed %r:\n%s" % (click, shows, self.tell("screen")))

    def logged(self, text):
        """Waits for the log view, which draws a moment after the lines come."""
        end = time.time() + 5
        while text not in self.tell("logtext"):
            assert time.time() < end, "the log never showed %r:\n%s" % (text, self.tell("logtext"))
            time.sleep(0.05)

    def drawn(self):
        """The map: where its islands, cards and words are, what is looked at, and the card's words."""
        found = {"islands": {}, "names": {}, "panel": "", "look": ""}
        for line in self.tell("map").splitlines():
            f = line.split()
            if f[0] == "size":
                found["size"] = line
            elif f[0] == "isle" and len(f) > 8:
                found["names"][f[7]] = f[6]
                found[f[6]] = tuple(float(x) for x in f[1:5])
                found["islands"][f[6]] = f[8]
            elif f[0] == "card":
                found[f[-2]] = tuple(float(x) for x in f[1:5])
            elif f[0] == "pill":
                found[f[4]] = (float(f[1]), float(f[2]))
            elif f[0] in ("panel", "focus"):
                found["panel" if f[0] == "panel" else "look"] = line
        return found

    def click_at(self, spot):
        """A real click at a place of the map: its middle when a box, else the point."""
        x, y = (spot[0] + spot[2] / 2, spot[1] + spot[3] / 2) if len(spot) == 4 else spot
        self.do("point %d %d" % (x, y))

    def drag(self, a, b):
        self.do("drag %d %d %d %d" % (a[0] + a[2] / 2, a[1] + a[3] / 2, b[0] + b[2] / 2, b[1] + b[3] / 2))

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


def footprint(pid):
    """The app's memory in MB, as Activity Monitor counts it."""
    said = memory(pid)
    number, unit = said.split()
    return int(float(number) * {"KB": 1 / 1024, "MB": 1, "GB": 1024}[unit])


def cpu_seconds(pid):
    said = subprocess.run(["/bin/ps", "-o", "time=", "-p", str(pid)], capture_output=True, text=True, timeout=10).stdout.strip()
    total = 0.0
    for part in said.split(":"):
        total = total * 60 + float(part)
    return total


def resting(app, page):
    """What the page costs while nobody touches it: the share of a core, and the footprint."""
    app.front()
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
    app.see("Memory for all islands: ", "Keep free on disk: 10 GB")
    app.shot("settings")
    app.front()
    app.do("slide %d 2" % SET_MEMORY)  # the pointer at the slider's start: 1 GB
    app.see("Memory for all islands: 1 GB", "Saved memory_mb", "Over the limit: agent-1")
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
    app.shot("refused-island")
    app.do("click %d" % SETTINGS)  # Change the limit
    app.see("Memory for all islands: 1 GB")
    app.do("click %d" % USUAL_MEMORY)
    app.see("Saved memory_mb", without=["Memory for all islands: 1 GB"])
    assert kept()["memory_mb"] == usual["memory_mb"]
    app.do("click %d" % ROOM_AGAIN)
    app.do("row agent-1")
    app.see("notes · Ready", without=["No room:"], seconds=30)
    W.say("a limit set by sliding refuses a start, says why, and Try Again starts it once there is room")

    app.do("menu %d" % SETTINGS)
    app.see("Cores for each island: 2")
    app.do("slide %d 2" % SET_CPUS)
    app.see("Cores for each island: 1", "Saved cpus")
    app.do("click %d" % USUAL_CPUS)
    app.see("Cores for each island: 2")
    app.do("enter %d 11" % TYPE_KEEP)
    app.see("Keep free on disk: 11 GB", "Saved keep_free_mb")
    app.do("click %d" % USUAL_KEEP)
    app.see("Keep free on disk: 10 GB")
    app.do("click %d" % IDLE_5)
    app.see("Stop idle islands after: 5 minutes", "Saved idle_minutes")
    assert kept()["idle_minutes"] == 5
    app.do("click %d" % USUAL_IDLE)
    app.see("Stop idle islands after: 10 minutes")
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
    app.front()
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
        fake.tools["missing"] = []  # tools_story has those
        for name in ["agent-1", "agent-2", "agent-10", "checkout", "search", "docs"]:
            fake.add(name)
        stopped = fake.workspaces[4]
        stopped["status"] = "stopped"
        for part in stopped["apps"]:
            part["status"] = "stopped"
        app = App(home)
        app.see("5 of 6 islands are running.", "agent-2", seconds=30)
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
        app.front()
        app.do("click %d" % (ROOM_STOP + 1))  # Stop agent-10
        app.see(without=["could stop agent-10"])
        assert any(path.endswith("/3/stop") for _, path, _ in fake.requests)
        fake.refuse = None
        app.do("click %d" % ROOM_AGAIN)
        app.see("checkout  notes · Ready", without=["No room:"])
        app.do("menu %d" % MAP)
        app.see("Map  6 islands · 1 needs you")
        drawn = app.tell("map").splitlines()
        isles = [l.split()[6] for l in drawn if l.startswith("isle ")]
        assert sorted(isles) == sorted(w["name"] for w in fake.workspaces.values()), drawn
        app.shot("fake-map")
        app.do("menu %d" % FIT)
        app.do("mappress %d" % (MAP_FIX + isles.index("agent-2")))
        end = time.time() + 5
        while not any(path.endswith("/2/reset") for _, path, _ in fake.requests):
            assert time.time() < end, "the fix on the island asked for nothing"
            app.tell("screen")
        map_story(app, fake)
        app.p.stdin.write("quit\n")
        app.p.wait(5)
    W.shutil.rmtree(home)
    W.say("a refusal names what can be stopped, one button each (pretend daemon)")


def map_story(app, fake):
    """The map by pointer and keys: a card, a focus, a link dragged and taken away, an island moved."""
    def asked(method, end):
        end_at = time.time() + 5
        while not any(m == method and p.endswith(end) for m, p, _ in fake.requests):
            assert time.time() < end_at, "nothing was asked for %s %s:\n%s" % (method, end, app.tell("screen"))
            app.tell("screen")

    def links():
        return [(p, b) for m, p, b in fake.requests if "/links" in p]

    app.front()
    app.do("menu %d" % MAP)
    app.see("Map  6 islands")
    time.sleep(0.5)
    drawn = app.drawn()
    app.motions()
    app.click_at(drawn["c:1:web"])
    drawn = app.drawn()
    assert "panel web | App of agent-1 | localhost:" in drawn["panel"] and "Uses db" in drawn["panel"], drawn["panel"]
    assert "focus 1 " in drawn["look"] and drawn["islands"]["agent-1"] == "false" and drawn["islands"]["search"] == "true"
    assert "focus" in app.kinds()
    app.shot("map-card")
    app.do("key escape")
    app.do("key escape")
    drawn = app.drawn()
    assert not drawn["panel"] and "focus 0 " in drawn["look"] and set(drawn["islands"].values()) == {"false"}
    # A link: dragged from the app of one island onto the app of another.
    app.motions()
    app.drag(drawn["c:1:web"], drawn["c:2:web"])
    asked("POST", "/1/links")
    assert links()[-1][1] == {"to": 2, "app": "web", "name": ""}
    app.see("Map  ")
    end = time.time() + 5
    while "l:1:WEB_URL" not in app.drawn():
        assert time.time() < end
    assert "grow" in app.kinds(), "a new link must grow from its start"
    app.shot("map-linked")
    app.click_at(app.drawn()["l:1:WEB_URL"])
    assert "panel WEB_URL | agent-1 uses web of agent-2" in app.drawn()["panel"]
    app.do("click %d" % PANEL_UNLINK)
    asked("DELETE", "/1/links/WEB_URL")
    end = time.time() + 5
    while "l:1:WEB_URL" in app.drawn():
        assert time.time() < end
    # Connect with the keyboard: the dialog, and the palette that offers it.
    app.do("toolbar %d" % CONNECT)
    app.see("Sheet: Connect")
    app.shot("map-connect")
    app.do("answer 0")
    asked("POST", "/links")
    app.do("menu %d" % PALETTE)
    app.do("search connect")
    app.see("* Connect…")
    app.do("key return")
    app.see("Sheet: Connect")
    app.do("key escape")
    app.see("Sheet: \n")
    # The arrows walk the map, Return opens a card and Escape puts it away.
    app.do("menu %d" % FIT)
    app.do("key down")
    app.do("key down")
    app.do("key return")
    assert app.drawn()["panel"]
    app.do("key escape")
    # An island stays where it is dragged, and takes the other's place.
    drawn = app.drawn()
    one, two = drawn["agent-1"], drawn["agent-2"]
    app.motions()
    app.do("drag %d %d %d %d" % (one[0] + one[2] / 2, one[1] + 20, two[0] + two[2] / 2, two[1] + 20))
    end = time.time() + 5
    while app.drawn()["agent-1"][:2] != two[:2]:
        assert time.time() < end, "the island didn't stay: %s %s" % (app.drawn()["agent-1"], two)
    assert app.drawn()["agent-2"][:2] == one[:2]
    assert "move" in app.kinds()
    said = app.tell("ax")
    assert "AXList Map" in said and "AXButton Island agent-1, project notes" in said and "AXButton web, app of agent-1" in said, said
    app.do("key escape")
    W.say("the map answers the pointer and the keys: cards, focus, links made and taken away, islands moved")


def link_story(app):
    """With agent-1 ready: an island of a second project whose app is linked to its, on the real
    daemon, until it really answers with what agent-1's app says."""
    repo = os.path.join(W.HOME, "shop")
    os.makedirs(repo)
    with open(os.path.join(repo, "pulo.yaml"), "w") as f:
        f.write("version: 1\nname: shop\napps:\n  web:\n    run: node server.js\n    health: /health\n")
    with open(os.path.join(repo, "server.js"), "w") as f:
        f.write("""const http = require('node:http')
http.createServer(async (request, response) => {
  if (request.url === '/health') return response.end('ok')
  if (!process.env.WEB_URL) return response.end('not linked')
  const peer = await fetch(process.env.WEB_URL)
  response.end(await peer.text())
}).listen(process.env.PORT)
""")
    subprocess.run(["git", "init", "-q", "-b", "main", repo], check=True, timeout=10)
    W.git("add", ".", cwd=repo)
    W.git("commit", "-qm", "A shop front", cwd=repo)
    app.do("menu %d" % ADD)
    app.do("folder " + repo)
    app.see("The commands of shop haven't been approved")
    app.do("press %d" % TRUST)
    app.see("No islands in shop yet.")
    app.do("toolbar %d" % NEW)
    app.do("type 1 front")
    app.do("answer 0")
    app.see("front  shop · Ready", seconds=60)
    front = json.loads(W.pulo("show", "front", "--json", cwd=repo))
    port = front["apps"][0]["port"]
    assert W.get(port, "/peer")[1] == "not linked"

    app.front()
    app.do("menu %d" % MAP)
    app.see("Map  2 islands")
    time.sleep(1)
    drawn = app.drawn()
    ids = {name: int(key.split(":")[1]) for key, name in drawn["names"].items()}
    app.shot("map")
    resting(app, "Map")
    began = time.time()
    app.drag(drawn["c:%d:web" % ids["front"]], drawn["c:%d:web" % ids["agent-1"]])
    end = time.time() + 30
    while True:
        status, body = 0, ""
        try:
            status, body = W.get(port, "/peer")
        except OSError:
            pass
        if W.NOTES in body:
            break
        assert time.time() < end, "front never used agent-1: %s %s\n%s" % (status, body, app.tell("screen"))
        time.sleep(0.2)
    W.times.append(("a link dragged, until the app answers with the other's page", time.time() - began))
    said = json.loads(W.pulo("show", "front", "--json", cwd=repo))["links"]
    assert [(x["name"], x["island"], x["status"]) for x in said] == [("WEB_URL", "agent-1", "ready")], said
    pill = "l:%d:WEB_URL" % ids["front"]
    app.see("Map  2 islands")
    end = time.time() + 10
    while pill not in app.drawn():
        assert time.time() < end, app.tell("map")
    time.sleep(1)
    app.shot("map-linked")
    app.click_at(app.drawn()[pill])
    assert "panel WEB_URL | front uses web of agent-1" in app.drawn()["panel"]
    app.shot("map-link-card")
    app.do("click %d" % PANEL_UNLINK)
    end = time.time() + 30
    while True:
        try:
            if W.get(port, "/peer")[1] == "not linked":
                break
        except OSError:
            pass
        assert time.time() < end, "front still uses agent-1"
        time.sleep(0.2)
    W.say("a link dragged on the map made one app really use another, and taking it away undid that")

    app.do("row front")
    app.see("front  shop · Ready")
    app.do("menu %d" % REMOVE)
    app.see("Sheet: Remove front?")
    app.do("answer 0")
    app.see("No islands in shop yet.", seconds=30)
    app.do("row agent-1")
    app.see("agent-1  notes · Ready")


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
    app.front()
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

    app.pointed("sideclick This Mac", "This Mac  Pulo uses")
    app.pointed("sideclick agent-1", "agent-1  notes · Ready")
    app.do("click %d" % SIDEBAR)  # the sidebar's own button, then the header's
    app.do("click %d" % SIDEBAR)
    app.do("click %d" % NEW)
    app.see("Sheet: New Island")
    app.do("click 1")  # Cancel
    app.see("Sheet: \n")
    app.do("click %d" % PALETTE)
    app.do("search this mac")
    app.see("* This Mac")
    app.pointed("resultclick 0", "This Mac  Pulo uses")
    app.see("Sheet: \n")
    app.pointed("sideclick agent-1", "notes · Ready")

    for _ in range(5):  # a menu only takes the keys while the app is in front
        app.front()
        app.do("menuclick %d 2" % MORE)  # the second line: Copy Path
        time.sleep(0.5)
        if app.tell("clipboard").strip() == path:
            break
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
    app.pointed("menuclick %d 1" % PICK_LOG, "Log ", without=["Log all:"])  # the first source after All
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
    app.pointed("sideclick agent-1", "agent-1  notes · Ready")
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


class CiFake(Fake):
    """A daemon whose next run can have a missing secret, or say much."""

    secrets = []
    bare = False        # no workflows
    chatter = 0         # lines a second
    said = None

    def route(self, method, path, query, body):
        # As the real daemon's, the list moves on with its runs.
        if (method, path) == ("GET", "/v1/ci"):
            for run in self.runs:
                if run["project"]:
                    self.ci("GET", run["id"], "", {})
        return super().route(method, path, query, body)

    def ci_ask(self, workspace, order):
        if self.bare:
            raise Refused("no_workflows", "There is no .github/workflows here.")
        run = super().ci_ask(workspace, order)
        run["missing_secrets"] = list(self.secrets)
        self.starting = run["jobs"]
        if self.run_waits:
            run["jobs"] = [dict(job, status="waiting", steps=[]) for job in run["jobs"]]
        return run

    def ci_log(self, run):
        lines = super().ci_log(run)
        if self.chatter:
            if self.said is None:
                self.said = time.monotonic()
            n = int((time.monotonic() - self.said) * self.chatter)
            lines += [{"job": "ci/test", "step": "Test", "line": "ok  github.com/example/notes/pkg%d  0.%03ds" % (i, i % 997)} for i in range(n)]
        return lines


def ci_story():
    """The CI page and an island's tab: nothing yet, preparing, waiting, running, passed, failed with
    its log, a missing secret, no workflows. Against the pretend daemon."""
    home = tempfile.mkdtemp(prefix="pulo-fake.", dir="/tmp")
    os.makedirs(home + "/notes")
    with CiFake(home + "/pulo.sock", home + "/notes") as fake:
        fake.tools["missing"] = []  # tools_story has those
        fake.add("agent-1")
        fake.add("agent-2")
        fake.ci_ready = False
        app = App(home)
        app.see("Everything is running.", seconds=30)
        app.do("menu %d" % CI_PAGE)
        app.see("CI  ", "isn't set up for checks yet", "about 170 MB")
        app.shot("ci-nothing")

        fake.run_ends = ""
        app.do("press %d" % CI_SETUP)
        app.see("Under way 1: Setting up this Mac  29 of 170 MB")
        app.shot("ci-setup")
        fake.runs[0]["status"] = "passed"
        fake.ci_ready = True
        app.see(without=["isn't set up", "Under way"])

        app.do("row agent-1")
        app.do("menu %d" % TAB_CI)
        app.see("Can: ", "checks")
        fake.run_waits = "Waiting for 4 GB: 10 GB of the 11 GB you allow Pulo are in use."
        app.do("toolbar %d" % RUN_CHECKS)
        app.see("Open run 2: agent-1", "Waiting: Waiting for 4 GB")
        app.shot("ci-waiting")
        fake.run_waits = ""

        app.see("Preparing: ")
        fake.runs[1].update(status="running", jobs=fake.starting)
        app.see("Running", "Job ci/test  Linux on Arm  running", "[running] Test")
        app.shot("ci-running")
        app.do("press %d" % (CI_STEP + 1))
        app.see("Log of ci/test", "Log Test:")
        app.logged("go test ./...")
        app.shot("ci-running-log")
        app.do("click %d" % CI_CLOSE_LOG)
        app.see(without=["Log of"])

        fake.run_ends = "passed"
        fake.runs[1]["status"] = "preparing"
        app.see("Passed · 2 of 2 jobs passed")
        app.shot("ci-passed")

        fake.run_ends = "failed"
        app.do("toolbar %d" % CI_AGAIN)
        app.see("Open run 3: agent-1", "Failed · 0 of 2 jobs passed", "Log of ci/test", "Log Test:", "Needs `test`, which failed.", seconds=30)
        app.logged("boom")
        app.shot("ci-failed")
        app.do("menu %d" % FIND_NEXT)
        app.do("find boom")
        assert app.tell("found").strip() == "1 of 1", app.tell("found")
        app.do("click %d" % CI_CLOSE_LOG)
        fake.run_ends = ""
        app.do("press %d" % CI_JOB)
        app.see("Open run 4: agent-1", "only test")
        asked = [b for m, p, b in fake.requests if m == "POST" and p == "/v1/workspaces/1/ci"][-1]
        assert asked == {"job": "test", "workflow": "ci.yml"}, asked
        app.do("toolbar %d" % CI_STOP)
        app.see("Stopped")

        fake.run_ends = ""
        fake.secrets = ["DEPLOY_KEY"]
        app.do("toolbar %d" % CI_AGAIN)
        app.see("Open run 5", "Secret DEPLOY_KEY missing from %s/notes/.pulo/ci-secrets" % home)
        app.shot("ci-secret")
        fake.secrets = []
        app.do("toolbar %d" % CI_STOP)
        app.do("toolbar %d" % CI_BACK)
        app.see("2 agent-1", "5 agent-1", without=["Open run"])
        app.shot("ci-island-tab")

        app.do("menu %d" % CI_PAGE)
        app.see("CI  ", "notes · agent-1", without=["Open run"])
        app.shot("ci-page")
        app.do("menu %d" % HOME)
        app.see("Everything is running.")
        fake.add_run(workspace=1, status="failed", jobs=fake.runs[2]["jobs"])
        app.see("agent-1 needs you.", "Checks failed at ci/test, Test")
        app.shot("ci-home")
        app.do("press %d" % NEED_FIX)  # Show Run
        app.see("Open run 6: agent-1", "Log of ci/test")
        app.do("menu %d" % HOME)
        app.do("menu %d" % MAP)
        app.see("Map  ")
        said = app.tell("ax")
        assert "checks failed" in said, said
        app.shot("ci-map")
        x, y, _, _ = app.drawn()["agent-2"]
        app.click_at((x + 80, y + 20))
        fake.bare = True
        app.do("mappress %d" % PANEL_CHECKS)
        app.see("agent-2  notes · Ready", "No workflows")
        app.shot("ci-no-workflows")
        app.do("press %d" % CI_EXAMPLE)
        assert "runs-on: ubuntu-24.04-arm" in app.tell("clipboard")
        fake.bare, fake.trusted = False, False
        app.see("haven't been approved", without=["checks\n"])
        app.cannot("toolbar %d" % RUN_CHECKS)
        app.shot("ci-not-approved")
        fake.trusted = True
        app.see(without=["haven't been approved"])

        app.do("menu %d" % PALETTE)
        app.do("search checks")
        app.see("Sheet: Palette")
        app.do("key escape")
        app.do("row agent-2")
        app.do("menu %d" % PALETTE)
        app.do("search run checks")
        app.see("* Run Checks")
        app.do("key escape")
        fake.run_ends = ""
        app.do("menu %d" % RUN_CHECKS)
        app.see("Open run 7: agent-2")
        fake.run_ends = ""
        fake.runs[-1]["status"] = "running"
        fake.chatter = 200
        app.see("Running")
        app.do("press %d" % (CI_STEP + 1))
        app.see("Log of ci/test")
        time.sleep(3)
        app.front()
        app.do("rest 12000")
        time.sleep(2)
        used, began = cpu_seconds(app.p.pid), time.time()
        time.sleep(8)
        print("        a run at 200 lines a second: CPU %.1f%%, footprint %s" % ((cpu_seconds(app.p.pid) - used) / (time.time() - began) * 100, memory(app.p.pid)), flush=True)
        time.sleep(2)
        app.logged("example/notes/pkg")
        app.do("toolbar %d" % CI_STOP)
        app.see("Stopped")
        fake.chatter = 0
        app.do("click %d" % CI_CLOSE_LOG)
        app.do("toolbar %d" % CI_BACK)
        time.sleep(3)
        resting(app, "the CI tab")
        app.do("menu %d" % CI_PAGE)
        resting(app, "the CI page")
        app.p.stdin.write("quit\n")
        app.p.wait(5)
    W.shutil.rmtree(home)
    W.say("checks start, wait, run, pass and fail with their log; Home and the map tell of it (pretend daemon)")


def made_up_tools():
    """A Mac that doesn't exist: what `GET /v1/tools` would say of it."""
    def tool(name, version, path, source, others=()):
        return {"name": name, "version": version, "path": path, "from": source, "others": [{"version": v, "path": p, "from": f} for v, p, f in others]}

    def missing(name, wanted, why, project, command, by, have=""):
        return {"tool": name, "wanted": wanted, "why": why, "project": project, "have": have, "how": {"command": command, "by": by}}

    return {
        "at_ms": 1, "looking": False,
        "managers": [{"name": "Homebrew", "version": "5.0.1", "path": "/opt/homebrew/bin/brew"}],
        "tools": [tool("node", "24.3.0", "/Users/sam/.local/share/mise/installs/node/24/bin/node", "mise", [("22.1.0", "/opt/homebrew/bin/node", "Homebrew")]),
                  tool("bun", "1.2.18", "/opt/homebrew/bin/bun", "Homebrew"), tool("git", "2.50.1", "/usr/bin/git", "Apple"),
                  tool("python3", "unknown", "/usr/local/bin/python3", "other"), tool("docker", "28.3.0", "/usr/local/bin/docker", "other")],
        "databases": [{"name": "PostgreSQL 18", "from": "Homebrew", "running": True, "port": 5432, "island": ""},
                      {"name": "Redis 8", "from": "Docker", "running": False, "port": 0, "island": ""},
                      {"name": "PostgreSQL 17", "from": "Pulo", "running": True, "port": 50003, "island": "agent-1"}],
        "containers": {"engine": "OrbStack", "running": 2, "images": 12, "image_bytes": 3400000000, "items": [
            {"name": "shop-api", "image": "ghcr.io/example/api:3", "running": True, "ports": [8080]},
            {"name": "shop-queue", "image": "rabbitmq:4", "running": True, "ports": [5672, 15672]},
            {"name": "old-worker", "image": "example/worker:1", "running": False, "ports": []}]},
        "missing": [missing("pnpm", "10", "packageManager in package.json", "notes", "brew install pnpm", "Homebrew"),
                    missing("ruby", "3.3", ".ruby-version", "shop", "", "", "2.6.10")],
    }


class ToolsFake(CiFake):
    """With a Mac's tools, installs that say what a test lets them, and a macOS setup."""

    tools = None
    install = None
    install_ends = ""
    tool_under_way = None

    def route(self, method, path, query, body):
        if (method, path) == ("GET", "/v1/tools"):
            return 200, dict(self.tools, install=self.tool_under_way)
        if (method, path) == ("POST", "/v1/tools/install"):
            self.install = {"id": 1, "status": "running", "lines": ["==> Fetching " + body["tool"]]}
            self.install_ends, self.installed = "", (body["tool"], body["project"])
            return 202, self.install
        m = path.startswith("/v1/tools/install/")
        if m and path.endswith("/stop"):
            self.install.update(status="stopped")
            return 200, self.install
        if m:
            if self.install["status"] == "running":
                if len(self.install["lines"]) == 1:
                    self.install["lines"] += ["==> Downloading https://ghcr.io/v2/homebrew/core", "######################## 100.0%"]
                if self.install_ends:
                    self.install["status"] = self.install_ends
                    self.install["lines"].append("==> Pouring the bottle" if self.install_ends == "done" else "Error: the download failed")
                    if self.install_ends == "done":
                        self.tools["missing"] = [x for x in self.tools["missing"] if (x["tool"], x["project"]) != self.installed]
            return 200, self.install
        if (method, path) == ("POST", "/v1/ci-setup") and body and body.get("mac"):
            return 202, self.add_run(project=0, jobs=[], job="mac")
        return super().route(method, path, query, body)

    def ci_log(self, run):
        if not run["project"] and run["job"] == "mac":
            return [{"job": "", "step": "setup", "line": "Downloading macOS from Apple: 4.1 of 26.0 GB"}]
        return super().ci_log(run)


def tools_story():
    """Missing things on Home and on a failed island, installing with its progress, This Mac's tabs
    and macOS jobs, against a pretend daemon and a made-up Mac."""
    home = tempfile.mkdtemp(prefix="pulo-fake.", dir="/tmp")
    os.makedirs(home + "/notes")
    with ToolsFake(home + "/pulo.sock", home + "/notes") as fake:
        fake.tools = made_up_tools()
        fake.add("agent-1")
        fake.run_ends = ""

        def asked(method, path):
            end = time.time() + 5
            while not any(m == method and p == path for m, p, _ in fake.requests):
                assert time.time() < end, "nothing was asked for %s %s:\n%s" % (method, path, app.tell("screen"))
                time.sleep(0.05)

        def opened(address):
            assert app.tell("opened").strip() == address, app.tell("opened")

        app = App(home)
        app.see("2 things need you.", "Needs you: notes needs pnpm 10", "Install runs: brew install pnpm", "Needs you: shop needs ruby 3.3", seconds=30)
        app.shot("home-missing")
        app.cannot("press %d" % (NEED_FIX + 1))  # no command and a manager there: nothing to press
        app.front()
        app.do("click %d" % NEED_FIX)
        app.see("Install: Installing pnpm for notes…  brew install pnpm  running/waiting", "shop needs ruby 3.3.", without=["Needs you: notes"])
        app.shot("home-installing")
        fake.install_ends = "done"
        app.see("Install: pnpm is installed  brew install pnpm  done/done", seconds=20)
        assert [b for m, p, b in fake.requests if (m, p) == ("POST", "/v1/tools/install")] == [{"tool": "pnpm", "project": "notes"}]
        app.shot("home-installed")
        app.do("click %d" % INSTALL_CLOSE)
        app.see(without=["Install: "])
        fake.tools = made_up_tools()
        W.say("Home names what a project lacks with its command, and Install runs it with its progress")

        app.do("row This Mac")
        app.front()
        app.do("click %d" % MAC_TOOLS)
        app.see("Tab: Tools", "Missing: notes needs pnpm 10", "Tool: node 24.3.0  mise", "22.1.0 from Homebrew", "Installers: Homebrew 5.0.1")
        app.shot("tools")
        resting(app, "Tools")
        app.do("menu %d" % PALETTE)
        app.do("search install pnpm")
        app.see("* Install pnpm  notes")
        app.do("key escape")
        app.front()
        app.do("click %d" % INSTALL)
        app.see("Installing pnpm for notes…")
        app.shot("tools-installing")
        app.do("click %d" % INSTALL_STOP)
        app.see("Install: Installing pnpm was stopped")
        app.do("click %d" % INSTALL_COPY)
        assert app.tell("clipboard").startswith("$ brew install pnpm\n==> Fetching pnpm"), app.tell("clipboard")
        app.do("click %d" % INSTALL_CLOSE)
        app.see(without=["Install: "])
        app.do("click %d" % INSTALL)
        app.see("Installing pnpm for notes…")
        fake.install_ends = "failed"
        app.see("Couldn't install pnpm", "Error: the download failed", seconds=20)
        app.shot("tools-failed")
        app.do("click %d" % INSTALL_CLOSE)
        app.see(without=["Install: "])

        app.do("click %d" % MAC_DATABASES)
        app.see("Tab: Databases", "Database: PostgreSQL 18  Homebrew · Running on port 5432", "for agent-1")
        app.shot("databases")
        resting(app, "Databases")
        app.front()
        app.do("click %d" % MAC_CONTAINERS)
        app.see("Tab: Containers", "Engine: OrbStack  2 running · 12 images taking 3.4 GB", "Container: shop-api")
        app.shot("containers")
        resting(app, "Containers")
        fake.tools["containers"] = {"engine": "", "running": 0, "items": [], "images": 0, "image_bytes": 0}
        fake.tools["managers"] = []
        app.front()
        app.do("click %d" % MAC_DATABASES)
        app.do("click %d" % MAC_CONTAINERS)
        app.see("Engine:   ", without=["Container: "])
        app.shot("containers-none")
        app.do("click %d" % MAC_TOOLS)
        app.see("Installers: \n")
        app.shot("tools-no-manager")
        app.do("click %d" % (INSTALL + 1))  # Get Homebrew
        opened("https://brew.sh")
        app.do("click %d" % MAC_PORTS)
        app.see(without=["Tab: "])
        fake.tools = made_up_tools()
        W.say("This Mac lists tools, databases and containers; an install can be stopped, copied and seen to fail")

        island = fake.workspaces[1]
        island.update(status="failed", error="The app web exited: sh: pnpm: command not found")
        app.do("row agent-1")
        app.see("notes · Failed", "Missing: notes needs pnpm 10", without=["Missing: shop"])
        app.shot("island-missing")
        app.front()
        app.do("click %d" % INSTALL)
        app.see("Installing pnpm for notes…")
        app.shot("island-installing")
        fake.install_ends = "done"
        app.see("pnpm is installed", seconds=20)
        app.do("click %d" % INSTALL_CLOSE)
        app.see(without=["Install: "])
        island.update(status="ready", error="")
        fake.tools = made_up_tools()
        W.say("an island that failed for want of a program says which and offers it")

        def reopened():
            app.p.stdin.write("quit\n")
            app.p.wait(5)
            return App(home)

        fake.tool_under_way = {"id": 1, "tool": "pnpm", "project": "notes", "command": "brew install pnpm"}
        fake.install = {"id": 1, "status": "running", "lines": ["==> Fetching pnpm"]}
        fake.install_ends, fake.installed = "", ("pnpm", "notes")
        app = reopened()
        app.see("Install: Installing pnpm for notes…", seconds=30)
        app.shot("home-install-reopened")
        fake.tool_under_way = None
        fake.install_ends = "done"
        app.see("pnpm is installed", seconds=20)
        app.do("click %d" % INSTALL_CLOSE)
        app.see(without=["Install: "])
        fake.tools = made_up_tools()
        W.say("an install under way shows again after the app is closed and opened")

        app.do("menu %d" % SETTINGS)
        app.see("macOS jobs: macOS jobs aren't set up", "about 26 GB", "about an hour")
        app.shot("jobs-off")
        app.front()
        app.do("click %d" % JOBS_SETUP)
        app.see("[agree]")
        app.shot("jobs-licence")
        app.do("click %d" % JOBS_XCODE_LICENCE)
        opened("https://www.apple.com/legal/sla/docs/xcode.pdf")
        app.do("click %d" % JOBS_MAC_LICENCE)
        opened("https://www.apple.com/legal/sla/")
        app.do("click %d" % JOBS_CANCEL)
        app.see(without=["[agree]"])
        assert not any((m, p) == ("POST", "/v1/ci-setup") for m, p, _ in fake.requests)
        app.do("click %d" % JOBS_SETUP)
        app.do("click %d" % JOBS_AGREE)
        app.see("Setting up macOS jobs…", "4.1 of 26.0 GB")
        assert [b for m, p, b in fake.requests if (m, p) == ("POST", "/v1/ci-setup")] == [{"mac": True, "xcode_license": True}]
        app.shot("jobs-busy")
        app = reopened()
        app.see("things need you.", seconds=30)
        app.do("menu %d" % SETTINGS)
        app.see("Setting up macOS jobs…", "4.1 of 26.0 GB", seconds=15)
        app.shot("jobs-busy-reopened")
        app.front()
        app.do("click %d" % JOBS_STOP)
        asked("POST", "/v1/ci/%d/stop" % len(fake.runs))
        app.see("macOS jobs aren't set up")
        fake.mac = "ready"
        app.see("Ready for macOS jobs", "36.0 GB", seconds=15)
        app.shot("jobs-ready")
        app.front()
        app.do("slide %d 700" % SET_CI_MEMORY)
        app.see("Saved ci_mac_memory_mb")
        assert fake.settings["ci_mac_memory_mb"] > 4096
        app.do("click %d" % USUAL_CI_MEMORY)
        end = time.time() + 5
        while fake.settings["ci_mac_memory_mb"] != 4096:
            assert time.time() < end, "the usual memory wasn't asked for"
            time.sleep(0.05)
        app.do("click %d" % JOBS_REMOVE)
        app.see("Sheet: Remove the macOS base?")
        app.shot("jobs-remove")
        app.front()
        app.do("click 0")
        asked("DELETE", "/v1/ci-setup/mac")
        app.see("macOS jobs aren't set up", "already on this Mac")
        W.say("Settings sets up macOS jobs in two steps, shows progress, stops, removes and sets their memory")

        fake.mac = "download"
        note = "There is no macOS base on this Mac: `pulo ci setup --mac` downloads about 26 GB."
        fake.add_run(workspace=1, status="failed", jobs=[{"name": "ci/ios", "arch": "", "matrix": "", "status": "unsupported", "ms": 0, "steps": [], "note": note, "id": "ios", "workflow": "ci.yml"}])
        number = len(fake.runs)
        app.do("menu %d" % CI_PAGE)
        app.see("%d notes · agent-1" % number)
        app.front()
        app.do("click %d" % (CI_RUN + number))
        app.see("Open run %d" % number, "Needs macOS jobs to be set up.", "macOS jobs: macOS jobs aren't set up")
        app.shot("ci-needs-mac")
        app.do("click %d" % JOBS_SETUP)
        app.see("[agree]")
        app.shot("ci-licence")
        app.do("click %d" % JOBS_CANCEL)
        app.see(without=["[agree]"])
        W.say("a macOS job that couldn't run offers the setup on the CI page")
        app.p.stdin.write("quit\n")
        app.p.wait(5)
    W.shutil.rmtree(home)


def kube_story():
    """The Kubernetes page from off to running and back, what Home, the map and an island say of it,
    against a pretend daemon."""
    home = tempfile.mkdtemp(prefix="pulo-fake.", dir="/tmp")
    os.makedirs(home + "/notes")
    with Fake(home + "/pulo.sock", home + "/notes") as fake:
        fake.tools["missing"] = []
        fake.add("agent-1")
        fake.add("agent-2")

        def asked(method, path):
            end = time.time() + 5
            while not any(m == method and p == path for m, p, _ in fake.requests):
                assert time.time() < end, "nothing was asked for %s %s:\n%s" % (method, path, app.tell("screen"))
                time.sleep(0.05)

        def count(method, path):
            return sum(1 for m, p, _ in fake.requests if (m, p) == (method, path))

        def click(number):
            app.front()
            app.do("click %d" % number)

        app = App(home)
        app.see("Everything is running.", seconds=30)
        app.do("menu %d" % KUBE_PAGE)
        app.see("Kubernetes: off")
        app.shot("k8s-off")
        click(KUBE_KEEP)
        app.see("Kubernetes: off kept")
        assert fake.k8s["kept"]
        app.shot("k8s-off-kept")
        click(KUBE_KEEP)
        app.see("Kubernetes: off\n")
        assert not fake.k8s["kept"]
        assert not count("GET", "/v1/k8s/pods"), "pods were asked for while nothing runs"

        fake.k8s_holds = True
        click(KUBE_START)
        app.see("Kubernetes: starting")
        fake.k8s["note"] = "Downloading Kubernetes (K3s v1.33), k3s-arm64: 40 of 70 MB"
        app.see("[running] Download Kubernetes  Downloading Kubernetes")
        app.shot("k8s-downloading")
        fake.k8s["note"] = "Waiting for DNS and storage"
        app.see("[running] Start its network and storage", "[done] Start Kubernetes")
        app.shot("k8s-starting")
        click(KUBE_STOP)  # Cancel
        app.see("Kubernetes: stopped")

        fake.k8s.update(error="Kubernetes did not become ready: only 300 MB of disk is free.")
        app.see("Failed: Kubernetes did not become ready")
        app.shot("k8s-failed")
        app.do("menu %d" % HOME)
        app.see("Needs you: Kubernetes  It didn't start:", "Kubernetes needs you.")
        app.shot("k8s-home-failed")
        fake.k8s_holds = False
        click(NEED_FIX)  # Try Again
        app.see(without=["Needs you: Kubernetes"])
        app.see("Kubernetes counts 2 GB")
        app.shot("k8s-home-running")

        for n in (1, 2):
            fake.cluster("POST", n, "", {}, None)
        fake.pods = {"notes-agent-1": [("web-7d9c8b6f5-x2k4j", "1/1", "Running"), ("worker-1", "0/1", "ImagePullBackOff")],
                     "notes-agent-2": [("api-0", "0/1", "CrashLoopBackOff"), ("db-0", "0/1", "Pending")],
                     "default": [("web-1", "1/1", "Running")]}
        fake.k8s.update(ports=[{"port": 45011, "ns": "notes-agent-1", "service": "web", "service_port": 80, "workspace": 1, "island": "agent-1"}],
                        disk={"total_mb": 64391, "free_mb": 62564, "used_by": [], "paused": []})
        app.do("menu %d" % KUBE_PAGE)
        app.see("localhost:45011  web, port 80", "Pod worker-1  Can't run  Its image can't be downloaded", "Pod api-0  Can't run", "Space:  default",
                "1.8 GB of its 62.9 GB disk used", seconds=15)
        app.shot("k8s-running")
        click(KUBE_PORT)
        app.see("Kubernetes: running")
        assert app.tell("opened").strip() == "http://localhost:45011"
        click(KUBE_POD + 1)
        app.see("Log of pod worker-1")
        app.logged("worker-1: ready")
        app.shot("k8s-pod-log")
        click(CI_CLOSE_LOG)
        app.see(without=["Log of pod"])
        click(KUBE_COPY)
        asked("GET", "/v1/k8s/kubeconfig")
        end = time.time() + 5
        while not app.tell("clipboard").startswith("apiVersion"):
            assert time.time() < end, "the kubeconfig wasn't copied"
            time.sleep(0.05)
        app.front()
        resting(app, "Kubernetes")
        before = count("GET", "/v1/k8s/pods")
        time.sleep(11)
        app.tell("screen")
        assert count("GET", "/v1/k8s/pods") - before <= 3, "pods asked for too often"

        click(KUBE_EMPTY)
        app.see("Sheet: Empty the namespace of agent-1?")
        app.shot("k8s-empty-island")
        app.do("key escape")
        app.see("Sheet: \n")
        assert not count("POST", "/v1/workspaces/1/k8s/reset")
        click(KUBE_EMPTY)
        app.see("Sheet: Empty the namespace of agent-1?")
        app.do("answer 0")
        asked("POST", "/v1/workspaces/1/k8s/reset")
        app.see(without=["Pod worker-1"], seconds=10)
        fake.pods["notes-agent-1"] = [("web-7d9c8b6f5-x2k4j", "1/1", "Running")]

        app.do("row agent-1")
        app.see("Space: agent-1 notes-agent-1", "localhost:45011", "Pod web-7d9c8b6f5-x2k4j  Running", without=["Pod api-0"], seconds=10)
        app.shot("k8s-island")
        click(KUBE_POD)
        app.see("Log of pod web-7d9c8b6f5-x2k4j")
        app.shot("k8s-island-log")
        click(CI_CLOSE_LOG)
        app.see(without=["Log of pod"])
        click(KUBE_PAGE)
        app.see("Space: agent-2 notes-agent-2")

        app.do("menu %d" % MAP)
        end = time.time() + 10
        while "2 pods in Kubernetes" not in app.tell("ax"):
            assert time.time() < end, "the map doesn't say how many pods:\n%s" % app.tell("ax")
            time.sleep(0.2)
        app.shot("k8s-map")

        app.do("menu %d" % PALETTE)
        app.do("search kubernetes")
        app.see("Stop Kubernetes", "Namespace notes-agent-1")
        app.shot("k8s-palette")
        app.do("key escape")

        fake.k8s["disk"] = {"total_mb": 64391, "free_mb": 3000, "used_by": [{"ns": "notes-agent-2", "island": "agent-2", "mb": 40000}], "paused": ["agent-2"]}
        fake.k8s["warning"] = "The cluster's disk is nearly full, so agent-2's pods are paused; 'pulo k8s reset agent-2' frees it."
        app.do("menu %d" % KUBE_PAGE)
        app.see("Warning: agent-2 is paused.", "Emptying agent-2 frees it", without=["pulo k8s"])
        app.shot("k8s-paused")
        click(KUBE_FREE)
        app.see("Sheet: Empty the namespace of agent-2?")
        app.do("key escape")
        app.do("menu %d" % HOME)
        app.see("Needs you: Kubernetes  agent-2 is paused.")
        app.shot("k8s-home-paused")
        fake.k8s["disk"] = {"total_mb": 64391, "free_mb": 9000, "used_by": [{"ns": "notes-agent-1", "island": "agent-1", "mb": 40000}], "paused": []}
        fake.k8s["warning"] = "The cluster's disk is 86% full. agent-1 takes the most (39.1 GB); 'pulo k8s reset agent-1' empties it."
        app.see("Needs you: Kubernetes  Disk space is running low.", "Emptying it frees that room.", without=["pulo k8s"], seconds=15)
        app.shot("k8s-home-warning")
        fake.k8s.update(warning="", disk={"total_mb": 64391, "free_mb": 62564, "used_by": [], "paused": []})

        app.do("menu %d" % KUBE_PAGE)
        app.see("Kubernetes: running", without=["Warning:"], seconds=10)
        click(KUBE_STOP)
        app.see("Kubernetes: stopped")
        app.shot("k8s-stopped")
        click(KUBE_RESET)
        app.see("Sheet: Empty Kubernetes?")
        app.shot("k8s-empty")
        app.do("answer 0")
        asked("POST", "/v1/k8s/reset")
        app.see("Sheet: \n")
        click(KUBE_REMOVE)
        app.see("Sheet: Remove Kubernetes?")
        app.shot("k8s-remove")
        app.do("answer 0")
        asked("DELETE", "/v1/k8s")
        app.see("Kubernetes: off")
        app.p.stdin.write("quit\n")
        app.p.wait(5)
    W.shutil.rmtree(home)
    W.say("Kubernetes starts, shows its islands, pods and logs, warns, empties, stops and goes (pretend daemon)")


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
    app.see("No islands in notes yet.", "Can: create")
    if SHOTS:
        app.front()
    app.shot("no-workspaces")

    app.do("toolbar %d" % NEW)
    app.see("Sheet: New Island")
    app.shot("new")
    app.do("key escape")
    app.see("Sheet: \n", "No islands in notes yet.")
    app.do("toolbar %d" % NEW)
    app.see("Sheet: New Island")
    began = time.time()
    app.motions()
    app.do("answer 0")
    app.see("Creating", "Copy the code", ">6   agent-1")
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
        app.front()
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
    app.see("Memory for all islands: ", " GB", "Stop idle islands after: ")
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
    link_story(app)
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
    app.pointed("click 0", "Sheet: \n")  # Remove, in red; a window behind takes the first click to come forward
    app.see("No islands in notes yet.", ">5 notes")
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
    # Another project is approved too, so New Island shows before this one's answer is in.
    app.see("Can: create", without=["haven't been approved"])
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
    pretend()


def db_story():
    """The Databases page: picking, paging, sorting and filtering, a value looked at and copied, the
    structure, and every way there can be nothing to show, against a pretend daemon."""
    home = tempfile.mkdtemp(prefix="pulo-fake.", dir="/tmp")
    os.makedirs(home + "/notes")
    with Fake(home + "/pulo.sock", home + "/notes") as fake:
        fake.tools["missing"] = []
        fake.add("agent-1")
        fake.add("agent-2", status="stopped")
        fake.no_dbs = True

        def orders():
            return [b for m, p, b in fake.requests if (m, p) == ("POST", "/v1/dbs/jobs")]

        def enter():
            """Return in the rows' field."""
            app.do("wherefocus")
            app.do("key return")

        def table(name):
            """A click on a table's line in the list, wherever it stands."""
            lines = [l for l in app.tell("screen").splitlines() if " Table: " in l or l.startswith("Schema: ")]
            app.front()
            app.do("tableclick %d" % next(i for i, l in enumerate(lines) if l.split("Table: ")[-1].startswith(name + "  ")))

        def database(line, nth=0):
            """A click on a database's line, the `nth` that reads so."""
            lines = [l for l in app.tell("screen").splitlines() if " Db: " in l or l.startswith("Island: ")]
            found = [i for i, l in enumerate(lines) if l[2:] == "Db: " + line]
            app.front()
            app.do("dbclick %d" % found[nth])

        def grid_has(text):
            end = time.time() + 5
            while text not in app.tell("grid"):
                assert time.time() < end, "the grid never showed %r:\n%s\n%s" % (text, app.tell("grid")[:2000], app.tell("screen"))
                time.sleep(0.05)
            return app.tell("grid")

        app = App(home)
        app.see("agent-1", seconds=30)
        app.do("menu %d" % DB_PAGE)
        app.see("No databases yet")
        app.shot("db-none")
        fake.no_dbs = False
        # The first that runs is opened by itself, at its first table with rows.
        app.see("* Db: db  Postgres", "* Table: logs  2", "Count: 2 rows", seconds=20)
        table("users")
        app.see("* Table: users  450", "Count: 1–200 of about 450 >")
        grid = grid_has("user1@example.com").splitlines()
        assert grid[0] == "id | email | note | joined" and len(grid) == 201, grid[:3]
        assert grid[1].split(" | ")[2] == "<empty>" and grid[3].split(" | ")[2] == "<null>" and grid[2].endswith("<cut>"), grid[1:4]
        app.shot("db-rows")

        fake.db_note = "row security: some rows may be missing"
        app.do("click %d" % DB_REFRESH)
        app.see("Remark: row security: some rows may be missing")
        fake.db_note = ""
        app.do("click %d" % DB_REFRESH)
        app.see(without=["Remark: "])

        app.do("click %d" % DB_NEXT)
        app.see("Count: 201–400 of about 450 < >")
        grid_has("user201@")
        app.do("click %d" % DB_NEXT)
        app.see("Count: Rows 401–450 <", without=["401–450 < >"])
        app.do("click %d" % DB_PREV)
        app.do("click %d" % DB_PREV)
        app.see("Count: 1–200 of about 450 >")

        app.front()
        app.do("header 0")
        app.see("Sorted: column 0 up")
        time.sleep(1)  # any sooner and the two clicks are one double click
        app.do("header 0")
        app.see("Sorted: column 0 down")
        grid_has("user450@")
        assert orders()[-1]["sort"] == "id" and orders()[-1]["down"] is True
        W.say("the first database opens by itself; rows page by 200 and sort by their headers")

        app.front()
        app.do("cell 0 1")
        app.see("Value: email · text = user450@example.com  (Copied)")
        assert app.tell("clipboard").strip() == "user450@example.com"
        assert app.tell("shownvalue").strip() == "user450@example.com"
        app.shot("db-value")
        app.do("gridfocus")
        app.do("key right")
        app.see("Value: note · text = NULL  (NULL, no value)")
        app.do("key down")
        app.see("Value: note · text = note 449")
        assert app.tell("clipboard").strip() == "user450@example.com", "moving must not copy"
        app.do("key return")
        app.see("(Copied)")
        assert app.tell("clipboard").strip() == "note 449"
        app.do("key escape")
        app.see(without=["Value: "])
        W.say("a click shows a cell's whole value and copies it; the arrows, Return and Escape do the same by keys")

        app.do("where id < 4")
        enter()
        app.see("Count: 3 rows")
        assert orders()[-1]["filter"] == "id < 4" and orders()[-1]["offset"] == 0
        app.do("where nonsense here")
        enter()
        app.see('Note: Couldn\'t read users  column "nonsense" does not exist', "Write it as SQL after WHERE, such as id > 10.")
        app.shot("db-error")
        app.do("press %d" % DB_CLEAR)
        app.see("Count: 1–200 of about 450 >", without=["Note: "])
        app.do("where id > 9999")
        enter()
        app.see("Note: No rows match")
        app.do("wherefocus")
        app.do("key escape")
        app.see(without=["Note: "])
        W.say("a filter narrows the rows; a bad one says why and how to write it")

        app.do("click %d" % DB_STRUCTURE)
        app.see("Column: id  int8 · primary key · not null · default nextval('users_id_seq')", "Column: note  text · can be NULL",
                "Index: users_pkey UNIQUE (id)")
        app.shot("db-structure")
        app.do("narrow ord")
        app.see("Table: orders  5", without=["Table: drafts"])
        table("orders")
        app.see("Column: user_id  int8 · not null · refers to public.users.id")
        app.do("click %d" % DB_ROWS)
        app.see("Count: 5 rows")
        app.do("narrow ")
        app.see("Table: drafts  0", "Schema: audit", "Table: events  view")
        table("drafts")
        app.see("Note: No rows  drafts is empty.")
        app.shot("db-empty")
        W.say("tables are found by name; a table's structure and an empty one say what they are")

        database("db  Stopped")
        app.see("Note: agent-2 is stopped")
        app.shot("db-stopped")
        app.do("press %d" % DB_START)
        app.see("* Table: logs", "Count: 2 rows", without=["is stopped"], seconds=20)
        assert any(p.endswith("/2/start") for _, p, _ in fake.requests)
        fake.saved_dbs = [{"workspace": 0, "island": "", "project": "", "service": "warehouse", "kind": "other", "port": 3306,
                           "running": True, "note": "Only Postgres and Redis can be browsed."}]
        app.see("Island: Saved", "Db: warehouse")
        database("warehouse  Database")
        app.see("Note: warehouse can't be browsed  Only Postgres and Redis can be browsed.")

        # A job that goes on is waited for, and given up on when something else is asked for.
        fake.db_holds = True
        database("db  Postgres")
        app.see("Note: Reading tables…")
        app.shot("db-loading")
        database("cache  Redis")
        end = time.time() + 5
        while not any(p.startswith("/v1/dbs/jobs/") and p.endswith("/stop") for _, p, _ in fake.requests):
            assert time.time() < end, "the job that isn't wanted was never stopped"
            time.sleep(0.05)
        fake.db_holds = False
        fake.saved_dbs = []
        W.say("islands that are stopped, other kinds and slow jobs each say so")

        def click(number):
            app.front()
            app.do("press %d" % number)

        def run(text):
            app.do("sql " + text)
            app.do("press %d" % DB_RUN)

        # Queries: read only, until changes are allowed.
        database("db  Postgres")
        app.see("* Db: db  Postgres", "Count: 2 rows", "Mode: Read only")
        click(DB_QUERY)
        app.see("View: query", "Result: Type SQL, then press ⌘↩.")
        app.shot("db-query")
        run("select id, email from users limit 3")
        app.see("Status: 3 rows · 12 ms", "Earlier: 1  select id, email from users limit 3")
        assert app.tell("grid 1").splitlines()[1] == "1 | user1@example.com"
        assert orders()[-1]["write"] is False and orders()[-1]["kind"] == "query"
        app.do("cellin 1 0 1")
        app.see("Value: email · text = user1@example.com  (Copied)")
        assert app.tell("clipboard").strip() == "user1@example.com"
        app.do("sql select * from users")
        app.do("sqlfocus")
        app.do("key command-return")
        app.see("Status: First 200 rows · there are more · 12 ms")
        app.shot("db-query-result")
        run("selec 1")
        app.see('Error: syntax error at or near "selec"')
        app.shot("db-query-error")
        run("delete from users")
        app.see("Error: Without writing only SELECT", "Turn on Allow Changes to run anything else.")
        app.do("sql select pg_sleep(60)")
        app.do("press %d" % DB_RUN)
        app.see("Running\n", "Status: Running… ")
        app.shot("db-query-running")
        stops = sum(p.endswith("/stop") for _, p, _ in fake.requests)
        click(DB_STOP)
        app.see("Status: Stopped.", without=["Running\n"])
        assert sum(p.endswith("/stop") for _, p, _ in fake.requests) == stops + 1
        app.do("history 2")
        app.see("Editor: delete from users")
        W.say("queries run by ⌘↩ with their time and count, say what went wrong, stop, and are kept")

        click(DB_WRITE)
        app.see("Mode: Changes are on")
        app.shot("db-write-on")
        app.do("press %d" % DB_RUN)
        app.see("Status: 3 rows changed · 3 ms")
        assert [b for b in orders() if b["kind"] == "query"][-1]["write"] is True
        database("cache  Redis")
        database("db  Postgres")
        app.see("Mode: Read only", without=["Changes are on"])
        W.say("Allow Changes is plainly on while it is, and goes off with another database")

        # Editing: collected, shown, then saved or thrown away together.
        table("users")
        app.see("Count: 1–200 of about 450 >", without=["editable"])
        app.do("cell 0 1")
        app.see("Value: email · text = user1@example.com", without=["editable"])
        click(DB_WRITE)
        app.see("Mode: Changes are on  editable", "(Copied)  editable")
        app.do("draft first@example.com")
        click(DB_SET)
        app.see("Pending: Change users where id = '1': email = 'first@example.com'", "Not saved yet")
        app.do("cell 0 2")
        click(DB_SET_NULL)
        app.see("Pending: Change users where id = '1': email = 'first@example.com', note = NULL")
        app.do("cell 2 0")
        click(DB_DELETE_ROW)
        app.see("Pending: Delete from users where id = '3'", "[Keep]", "Its row is to be deleted")
        click(DB_ADD_ROW)
        app.see("Pending: Add to users: a row of defaults", "The database fills it in")
        app.do("cell 200 1")
        app.do("draft new@example.com")
        click(DB_SET)
        app.see("Pending: Add to users: email = 'new@example.com'")
        shown = grid_has("new@example.com<changed>").splitlines()
        assert shown[1].startswith("1 | first@example.com<changed> | <null><changed>"), shown[1]
        assert shown[3].startswith("delete · 3<deleted>"), shown[3]
        assert shown[201].startswith("new · <default> | new@example.com<changed>"), shown[201]
        app.shot("db-pending")
        assert not any(b["kind"] == "change" for b in orders()), "nothing is written before Save"
        click(DB_SAVE)
        app.see("Remark: Saved 3 changes.", without=["Pending: "], seconds=10)
        sent = next(b for b in orders() if b["kind"] == "change")
        assert sent["write"] is True and [c["action"] for c in sent["changes"]] == ["update", "delete", "insert"], sent
        assert sent["changes"][0]["key"] == [{"column": "id", "value": "1", "null": False}]
        grid_has("first@example.com")
        assert "delete ·" not in app.tell("grid")
        W.say("a cell changed, a row added and one deleted are shown, then saved together")

        app.do("cell 0 1")
        click(DB_SET_NULL)
        click(DB_SAVE)
        app.see("Couldn't save: null value violates a not-null constraint", "Give that column a value.", "Pending: Change users")
        app.shot("db-save-failed")
        # Leaving asks before the changes go; Cancel keeps them.
        table("orders")
        app.see("Sheet: Discard 1 change?")
        app.front()
        app.do("answer 1")
        app.see("* Table: users", "Pending: Change users")
        click(DB_WRITE)
        app.see("Sheet: Discard 1 change?", "Mode: Changes are on")
        app.do("answer 1")
        app.see("Mode: Changes are on", "Pending: Change users")
        click(DB_DISCARD)
        app.see(without=["Pending: ", "Couldn't save"])
        app.do("cell 0 1")
        app.do("draft other@example.com")
        click(DB_SET)
        table("orders")
        app.see("Sheet: Discard 1 change?")
        app.front()
        app.do("answer 0")
        app.see("* Table: orders", without=["Pending: "])
        table("logs")
        app.see("Remark: logs has no primary key, so one row can't be told from another. Change it with a query.", without=["  editable"])
        app.shot("db-no-key")
        table("events")
        app.see("Remark: audit.events is a view, so it can't be edited here.")
        click(DB_WRITE)
        app.see("Mode: Read only", without=["Remark: "])
        W.say("tables without a key and views say why they can't be edited; leaving asks first")

        # Redis: keys by pattern, a value by its type, a command box.
        database("cache  Redis")
        app.see("View: keys", "Count: 200 keys so far +", "Key: Pick a key to see its value.", without=["Table: "])
        click(DB_MORE)
        app.see("Count: 257 keys", without=["keys so far"])
        app.do("where user:*")
        enter()
        app.see("Count: 1 key")
        app.do("cellin 2 0 0")
        app.see("Key: user:1 · hash")
        assert app.tell("grid 3").splitlines() == ["field | value", "email | ada@example.com", "name | Ada", "note | <empty>"], app.tell("grid 3")
        app.do("cellin 3 0 1")
        app.see("Value: value · hash = ada@example.com  (Copied)")
        app.shot("db-keys-hash")
        for key, kind, head, first in [("name", "string", "value", "ada"), ("queue", "list", "index | value", "0 | job-1"),
                                       ("tags", "set", "member", "blue"), ("scores", "zset", "member | score", "ada | 10"),
                                       ("events", "stream", "id | fields", "1-0 | kind=login user=1"), ("session:abc", "string", "value", "x" * 200 + "<cut>")]:
            app.do("where " + key)
            enter()
            app.see("Count: 1 key")
            app.do("cellin 2 0 0")
            app.see("Key: %s · %s" % (key, kind))
            got = app.tell("grid 3").splitlines()
            assert got[:2] == [head, first], got[:2]
            if key == "queue":
                click(DB_NEXT)
                app.see("Key: queue · list · from 201")
                assert app.tell("grid 3").splitlines()[1] == "200 | job-201"
                click(DB_PREV)
                app.see("Key: queue · list · from 1")
        app.do("where nothing:*")
        enter()
        app.see("Note: No keys match")
        app.shot("db-keys-none")
        app.do("where ")
        enter()
        app.see("Count: 200 keys so far")
        click(DB_QUERY)
        app.see("View: command", "Result: Type a command")
        run("GET name")
        app.see("Status: 1 row")
        assert app.tell("grid 1").splitlines() == ["value", "ada"]
        run("SET name bob")
        app.see("Error: SET writes, and this connection is read-only", "Turn on Allow Changes")
        click(DB_WRITE)
        app.do("press %d" % DB_RUN)
        app.see("Status: 1 row")
        app.shot("db-command")
        W.say("Redis keys are found by pattern, shown by their type, and commands run")

        # Saved connections.
        click(DB_ADD)
        app.see("Sheet: Add Connection")
        app.shot("db-add")
        app.do("type 0 Bad Name")
        app.do("type 1 postgres://me@localhost:5432/app")
        app.do("answer 0")
        app.see("Sheet: Couldn't save the connection")
        app.do("answer 0")
        click(DB_ADD)
        app.do("type 0 far")
        app.do("type 1 postgres://me@db.example.com/app")
        app.do("answer 0")
        app.see("Sheet: Couldn't save the connection")
        app.shot("db-add-refused")
        app.do("answer 0")
        click(DB_ADD)
        app.do("type 0 local")
        app.do("type 1 postgres://me:pw@localhost:5432/app")
        app.do("answer 0")
        app.see("Island: Saved", "* Db: local  Postgres", "Databases  local · Postgres", seconds=10)
        assert "pw@" not in app.tell("screen")
        click(DB_REMOVE)
        app.see("Sheet: Remove local?")
        app.do("answer 0")
        app.see(without=["Db: local", "Island: Saved"])
        fake.tools = made_up_tools()
        app.do("row This Mac")
        app.do("tab %d" % MAC_DATABASES)
        app.see("Tab: Databases", "Database: PostgreSQL 18")
        app.shot("db-this-mac")
        click(ADD_LOCAL)
        app.see("Sheet: Add Connection")
        app.shot("db-add-local")
        app.do("answer 0")
        app.see("Databases  postgresql-18 · Postgres", "* Db: postgresql-18", seconds=10)
        assert [b for m, p, b in fake.requests if (m, p) == ("POST", "/v1/dbs/saved")][-1] == {
            "name": "postgresql-18", "url": "postgres://localhost:5432/postgres"}
        W.say("a connection is added by pasting its address or from This Mac, and removed")

        # An app's address by name, and the island's uncommitted files.
        fake.tools["missing"] = []
        fake.workspaces[1]["apps"][0]["name_url"] = "http://web.agent-1.notes.localhost:7700"
        fake.workspaces[1]["changes"] = 3
        app.do("row agent-1")
        app.see("web.agent-1.notes.localhost:7700", "Uncommitted changes: 3")
        app.shot("db-named-island")
        click(COPY_ADDRESS)
        app.see("Services")
        assert app.tell("clipboard").strip() == "http://web.agent-1.notes.localhost:7700"
        click(OPEN_APP)
        end = time.time() + 5
        while app.tell("opened").strip() != "http://web.agent-1.notes.localhost:7700":
            assert time.time() < end, app.tell("opened")
        W.say("an app opens and is copied by its name, its address beside it; uncommitted files are counted")

        # An island's Browse, the palette, and what the page costs at rest.
        app.front()
        app.do("click %d" % BROWSE_SERVICE)
        app.see("Databases  agent-1 · db · Postgres", "* Db: db")
        app.do("menu %d" % PALETTE)
        app.do("search databases")
        app.see("* Databases")
        app.do("key escape")
        resting(app, "Databases")

        # The smallest window there is, and the usual one again.
        table("users")
        app.see("Count: 1–200 of about 450 >")
        click(DB_WRITE)
        app.do("cell 0 1")
        app.do("draft small@example.com")
        click(DB_SET)
        app.do("size 680 420")
        app.see("Pending: ")
        app.shot("db-small-pending")
        click(DB_DISCARD)
        click(DB_QUERY)
        run("selec 1")
        app.see("Error: syntax")
        app.shot("db-small-query")
        click(DB_STRUCTURE)
        app.see("Column: id")
        app.shot("db-small-structure")
        click(DB_ROWS)
        app.see("Count: 1–200")
        app.shot("db-small-rows")
        database("cache  Redis")
        app.see("Key: Pick")
        app.do("cellin 2 0 0")
        app.shot("db-small-keys")
        app.do("size 960 640")
        database("db  Postgres")
        app.see("Count: ")
        W.say("everything fits the smallest window")

        # A page of 200 rows by 40 columns: scrolled through, then left.
        columns = [{"name": "column_%d" % i, "kind": "text", "null": False, "key": i == 0, "refers": "", "default": ""} for i in range(40)]
        fake.db_tables["public.wide"] = {"kind": "table", "indexes": [], "columns": columns,
                                         "rows": [["r%d c%d some words" % (r, c) for c in range(40)] for r in range(200)]}
        app.do("row Home")
        time.sleep(3)
        before = footprint(app.p.pid)
        app.do("row Databases")
        click(DB_REFRESH)
        app.see("Table: wide")
        table("wide")
        app.see("Count: 200 rows")
        shown = footprint(app.p.pid)
        app.shot("db-wide")
        took = app.tell("scrollbench 240").split()
        app.do("row Home")
        time.sleep(3)
        after = footprint(app.p.pid)
        print("        200 x 40: footprint %d MB before, %d MB shown, %d MB after leaving; scrolled %s steps, %s ms each on average, %s ms at worst"
              % (before, shown, after, took[0], took[1], took[2]), flush=True)
        assert float(took[1]) < 16, "a step of scrolling takes longer than a frame"
        for _ in range(4):
            app.do("row Databases")
            app.see("Count: 200 rows")
            app.tell("scrollbench 60")
            app.do("row Home")
        time.sleep(3)
        again = footprint(app.p.pid)
        print("        after four more visits: %d MB" % again, flush=True)
        assert again < after + 25, "memory grows with every visit"
        W.say("a 200 by 40 page scrolls within a frame and its memory comes back")
        app.p.stdin.write("quit\n")
        app.p.wait(5)
    W.shutil.rmtree(home)


def pretend():
    db_story()
    kube_story()
    fake_story()
    ci_story()
    tools_story()


if __name__ == "__main__":
    if not os.path.exists(APP):
        W.shutil.rmtree(W.HOME)
        sys.exit("%s is missing; run tools/build-app.sh first" % APP)
    W.main(pretend if "--pretend" in sys.argv else story, 720)
