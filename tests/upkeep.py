#!/usr/bin/env python3
"""`pulo seed`, `pulo restart`, `pulo doctor` and ports, with real islands (one small Valkey VM each).

Build first: tools/build.sh. Needs the network the first time. Uses ports 54000-54999.
PULO_BIN names another binary."""
import json
import os
import shutil
import signal
import socket
import subprocess
import tempfile
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
PULO = os.path.abspath(os.environ.get("PULO_BIN", os.path.join(ROOT, "dist", "pulo")))
CACHE = os.path.join(os.path.expanduser("~"), ".cache", "pulo", "test-images")
HOME = os.path.realpath(tempfile.mkdtemp(prefix="pulo-u.", dir="/tmp"))
REPO = os.path.join(HOME, "shop")
# Outside the repo, so changing it doesn't change the seed's key: only `pulo seed` notices.
SOURCE = os.path.join(HOME, "source.txt")
ENV = dict(os.environ, PULO_HOME=HOME, PULO_FIRST_PORT="54000", PULO_PROXY_PORT="0", PULO_HEALTH_MS="4000")
ENV.setdefault("PULO_LIB", os.path.join(ROOT, "dist", "lib"))
started = []

# Both talk to Valkey with nothing but a socket.
CLIENT = r'''
import os, socket, sys

def ask(*words):
    host, port = os.environ["CACHE"].split(":")
    with socket.create_connection((host, int(port)), 5) as s:
        s.sendall(b"*%d\r\n" % len(words) + b"".join(b"$%d\r\n%s\r\n" % (len(w.encode()), w.encode()) for w in words))
        out = s.recv(4096).decode().split("\r\n")
    return out[1] if out[0].startswith("$") and out[0] != "$-1" else out[0]
'''
SEED = CLIENT + r'''
with open(sys.argv[1]) as f:
    assert ask("SET", "seeded", f.read().strip()) == "+OK"
ask("SAVE")
print("seeded")
'''
APP = CLIENT + r'''
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        words = self.path.strip("/").split("/")
        body = str(ask(*words) if words[0] else os.getpid()).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

ThreadingHTTPServer(("127.0.0.1", int(os.environ["PORT"])), Handler).serve_forever()
'''
MANIFEST = """version: 1
name: shop
services:
  cache:
    image: valkey/valkey:8-alpine
    port: 6379
env:
  CACHE: ${services.cache.address}
seed:
  run: [python3 seed.py %s]
apps:
  web:
    run: python3 -u app.py
""" % SOURCE


def pulo(*args, code=0, env=ENV, cwd=REPO):
    done = subprocess.run([PULO, *args], env=env, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120)
    assert done.returncode == code, "pulo %s: exit %d, wanted %d\n%s%s" % (
        " ".join(args), done.returncode, code, done.stdout, done.stderr)
    return done.stdout if code == 0 else done.stdout + done.stderr


def write(path, text):
    with open(path, "w") as f:
        f.write(text)


def git(*args):
    subprocess.run(["git", "-C", REPO, "-c", "user.name=t", "-c", "user.email=t@localhost", *args], check=True, capture_output=True, timeout=10)


def info(name):
    return json.loads(pulo("show", name, "--json"))


def get(name, path=""):
    url = info(name)["apps"][0]["url"]
    said = subprocess.run(["curl", "-s", "--noproxy", "*", "-m", "5", url.replace("localhost", "127.0.0.1") + "/" + path],
                          capture_output=True, text=True, timeout=10)
    return said.stdout


def seeds():
    project = os.listdir(HOME + "/seeds")[0]
    return sorted(f for f in os.listdir("%s/seeds/%s" % (HOME, project)) if f.endswith(".disk"))


def say(line):
    print("%5.1f s  %s" % (time.time() - began, line), flush=True)


def seeding():
    write(SOURCE, "one")
    pulo("new", "a")
    assert get("a", "GET/seeded") == "one"
    assert get("a", "SET/mine/kept") == "+OK"
    write(SOURCE, "two")
    pulo("new", "b")
    assert get("b", "GET/seeded") == "one", "an island made before `pulo seed` uses the seed there is"
    pulo("rm", "b", "--yes")
    old = seeds()
    said = pulo("seed")
    assert "seeded" in said and "Existing islands keep theirs" in said, said
    assert len(seeds()) == 2 and set(old) < set(seeds()), (old, seeds())
    assert get("a", "GET/seeded") == "one" and get("a", "GET/mine") == "kept", "seeding touched an island's data"
    pulo("new", "late")
    assert get("late", "GET/seeded") == "two"
    pulo("reset", "a")
    assert get("a", "GET/seeded") == "one" and get("a", "GET/mine") == "$-1", "reset must give what the island started with"
    assert json.loads(pulo("seed", "--json"))["status"] == "done"
    assert not os.path.exists(HOME + "/tmp/seed.1") and not [x for x in os.listdir(HOME + "/boxes") if x.startswith(("w.1000", "seed."))]
    # One that fails says why, keeps the seeds there were and leaves nothing behind.
    kept = seeds()
    os.remove(SOURCE)
    said = pulo("seed", code=1)
    assert "The seed command failed" in said and "FileNotFoundError" in said, said
    assert seeds() == kept and not os.path.exists(HOME + "/tmp/seed.1"), (kept, seeds())
    assert not [x for x in os.listdir(HOME + "/boxes") if x.startswith(("w.1000", "seed."))]
    write(SOURCE, "two")
    say("seed: old islands kept their data, new ones got the new seed")


def restarting():
    before = get("a")
    assert json.loads(pulo("restart", "a", "--json"))["workspace"]["status"] == "ready"
    assert get("a") not in ("", before)
    before = get("a")
    said = pulo("restart", "a")
    assert "web" in said and get("a") not in ("", before), said
    before = get("a")
    pulo("restart", "a", "web")
    assert get("a") != before
    assert get("a", "SET/x/1") == "+OK"
    pulo("restart", "a", "cache")
    assert get("a", "GET/seeded") == "one"
    assert "no app or service" in pulo("restart", "a", "nope", code=1)
    say("restart: all apps, one app, a service")


def ports():
    pulo("stop", "a")
    say("stopped")
    web = info("a")["apps"][0]["port"]
    cache = int(info("a")["services"][0]["address"].split(":")[1]) if info("a")["services"][0]["address"] else None
    for port, what in ((web, "web"), (cache, "cache")):
        holder = socket.socket()
        holder.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        holder.bind(("127.0.0.1", port))
        holder.listen(8)
        try:
            said = pulo("start", "a", code=1)
            say("refused " + what)
            assert "Port %d, kept for %s, is taken by" % (port, what) in said and "(pid %d)" % os.getpid() in said, said
            found = pulo("doctor", code=1)
            assert "Port %d, kept for a, is held by" % port in found, found
        finally:
            holder.close()
        pulo("start", "a")
        assert get("a", "GET/seeded") == "one"
        pulo("stop", "a")
    say("a taken port is named, and freeing it is enough")


def ignores_port():
    write(REPO + "/pulo.yaml", "version: 1\nname: shop\napps:\n  web:\n    run: ./vite\n")
    # Stands for a dev server that only takes the port as a flag.
    write(REPO + "/vite", "#!/bin/sh\nexec python3 -c 'from http.server import *; HTTPServer((\"127.0.0.1\", 54555), BaseHTTPRequestHandler).serve_forever()'\n")
    os.chmod(REPO + "/vite", 0o755)
    git("add", ".")
    git("commit", "-qm", "ignores PORT")
    pulo("trust", "--yes")
    said = pulo("new", "c", code=1)
    assert "listens on port 54555, not on $PORT" in said and "--port $PORT --strictPort" in said, said
    pulo("rm", "c", "--force", "--yes")
    write(REPO + "/pulo.yaml", MANIFEST)
    git("commit", "-qam", "back")
    pulo("trust", "--yes")
    say("an app that ignores $PORT is told which flag to use")


def doctor():
    clean = pulo("doctor")
    assert clean.startswith("Pulo itself is fine."), clean
    project = os.listdir(HOME + "/worktrees")[0]
    stray = [HOME + "/worktrees/%s/ghost" % project, HOME + "/boxes/w.77", HOME + "/seeds/99", HOME + "/logs/88", HOME + "/trash/w.66"]
    for path in stray:
        os.makedirs(path)
    orphan = subprocess.Popen(["sleep", "60"], cwd=stray[0])
    started.append(orphan)
    said = pulo("doctor", code=1)
    for path in stray:
        assert path in said and "rm -rf '%s'" % path in said, (path, said)
    assert "kill %d" % orphan.pid in said, said
    assert all(os.path.isdir(path) for path in stray) and orphan.poll() is None, "doctor must not remove or stop anything"
    found = json.loads(pulo("doctor", "--json", code=1))
    assert {p["check"] for p in found["pulo"]} == {"unclaimed"} and len(found["pulo"]) == len(stray) + 1, found
    low = pulo("doctor", code=1, cwd=HOME)
    assert "that no record claims" in low, low
    orphan.kill()
    orphan.wait()
    for path in stray:
        shutil.rmtree(path)
    assert pulo("doctor").startswith("Pulo itself is fine.")
    say("doctor lists what nothing claims, and leaves it")


began = time.time()
try:
    os.makedirs(CACHE, exist_ok=True)
    os.symlink(CACHE, os.path.join(HOME, "images"))
    os.mkdir(REPO)
    write(REPO + "/app.py", APP)
    write(REPO + "/seed.py", SEED)
    write(REPO + "/pulo.yaml", MANIFEST)
    subprocess.run(["git", "init", "-q", "-b", "main", REPO], check=True, timeout=10)
    git("add", ".")
    git("commit", "-qm", "shop")
    pulo("trust", "--yes")
    seeding()
    restarting()
    ports()
    ignores_port()
    doctor()
    print("ok")
finally:
    for p in started:
        p.kill()
    for name in ("a", "b", "late", "c"):
        subprocess.run([PULO, "rm", name, "--force", "--yes"], env=ENV, cwd=REPO, capture_output=True, timeout=40)
    subprocess.run([PULO, "daemon", "stop"], env=ENV, cwd=REPO, capture_output=True, timeout=20)
    if os.environ.get("KEEP"):
        print("kept", HOME)
    else:
        shutil.rmtree(HOME, ignore_errors=True)
