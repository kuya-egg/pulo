#!/usr/bin/env python3
"""Records docs/images/demo.gif and takes the README's pictures, all from one real run: three islands of
the demo app, one loses its table, Reset Data brings it back. Nothing is sped up or made up.

Build first: tools/build-app.sh. Needs ffmpeg, leave to record the screen, and the window left alone
for a minute. Uses the ports of tests/app.py."""
import os
import subprocess
import sys
import tempfile
import threading
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "tests"))
import app as A  # noqa: E402
import workspaces as W  # noqa: E402

IMAGES = os.path.join(ROOT, "docs", "images")
WIDTH = 1000


def picture(window, path):
    return subprocess.run(["/usr/sbin/screencapture", "-x", "-o", "-l", window, path], capture_output=True).returncode == 0


def still(app, name):
    app.front()
    time.sleep(0.8)
    path = os.path.join(IMAGES, name + ".png")
    assert picture(app.tell("window").strip(), path), name
    subprocess.run(["/usr/bin/sips", "--resampleWidth", "1600", path], check=True, capture_output=True)


class Film(threading.Thread):
    """Pictures of the window, one after another, each with the moment it was taken."""

    def __init__(self, window, folder):
        super().__init__()
        self.window, self.folder, self.taken, self.over = window, folder, [], threading.Event()

    def run(self):
        while not self.over.is_set():
            path = "%s/%04d.png" % (self.folder, len(self.taken))
            at = time.time()
            if picture(self.window, path):
                self.taken.append((at, path))
            time.sleep(max(0, 0.1 - (time.time() - at)))

    def save(self, to):
        self.over.set()
        self.join()
        with open(self.folder + "/list", "w") as f:
            for (at, path), (after, _) in zip(self.taken, self.taken[1:] + [(self.taken[-1][0] + 2, "")]):
                f.write("file '%s'\nduration %.3f\n" % (path, after - at))
            f.write("file '%s'\n" % self.taken[-1][1])
        look = "scale=%d:-1:flags=lanczos,split[a][b];[a]palettegen=max_colors=128:stats_mode=diff[p];[b][p]paletteuse=dither=none:diff_mode=rectangle" % WIDTH
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", self.folder + "/list", "-vf", look, "-fps_mode", "vfr", to], check=True)
        print("%d pictures over %.1f s, %.1f MB" % (len(self.taken), self.taken[-1][0] - self.taken[0][0], os.path.getsize(to) / 1e6))


def story():
    W.shutil.copytree(os.path.join(ROOT, "examples", "demo-app"), W.REPO, ignore=W.shutil.ignore_patterns("node_modules"))
    subprocess.run(["git", "init", "-q", "-b", "main", W.REPO], check=True, timeout=10)
    W.git("add", ".")
    W.git("commit", "-qm", "The notes app")
    W.pulo("trust", "--yes")
    names = ["fix-login", "new-search", "dark-mode"]
    for name in names:
        W.pulo("new", name)
    W.say("three islands are ready")
    env = dict(line.split("=", 1) for line in W.pulo("env", "fix-login").splitlines())

    app = A.App()
    app.see("fix-login", "new-search", "dark-mode", seconds=60)
    app.do("size 1100 720")
    app.do("row fix-login")
    app.see("fix-login  notes · Ready")
    app.front()
    time.sleep(4)  # until the numbers are in
    still(app, "app")
    with tempfile.TemporaryDirectory() as folder:
        film = Film(app.tell("window").strip(), folder)
        film.start()
        time.sleep(1.5)
        W.psql(env["DATABASE_URL"], "drop table notes")
        app.see("Problem", "unhealthy")
        time.sleep(2.5)
        began = time.time()
        app.do("toolbar %d" % A.RESET)
        app.see("Resetting")
        app.see("notes · Ready", without=["Resetting"])
        print("the reset took %.1f s" % (time.time() - began))
        time.sleep(2)
        film.save(os.path.join(IMAGES, "demo.gif"))
    assert W.psql(env["DATABASE_URL"], "select count(*) from notes").strip() == "220000"

    app.do("menu %d" % A.DB_PAGE)
    app.see("Databases", "notes", "id")
    time.sleep(1.5)
    print(app.tell("screen")[:1500])
    still(app, "databases")
    W.pulo("connect", "dark-mode", "new-search")
    app.do("menu %d" % A.MAP)
    app.see("Map", "dark-mode")
    time.sleep(3)
    app.do("fit")
    still(app, "map")
    W.psql(env["DATABASE_URL"], "drop table notes")
    app.do("row fix-login")
    app.see("Problem", "unhealthy")
    still(app, "app-problem")
    for name in names:
        W.pulo("rm", name, "--force", "--yes")


if __name__ == "__main__":
    W.main(story, 200)
