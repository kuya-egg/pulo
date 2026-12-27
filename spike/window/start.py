#!/usr/bin/env python3
"""M0 check 7: opens a window on three agents with real databases.

start.py          opens the window; close it to stop everything
start.py --test   presses the buttons with no window open and checks what happens
start.py --pictures DIR   as --test, and keeps the pictures

Needs psql and pgbench, and what spike/postgres/build.sh needs.
"""
import os, shutil, subprocess, sys, tempfile, time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "../.."))
CACHE = os.environ.get("PULO_CACHE", os.path.expanduser("~/.cache/pulo"))
NAMES = ["agent-1", "agent-2", "agent-3"]
W = tempfile.mkdtemp(prefix="pulo-window.", dir="/tmp")
ENV = dict(os.environ, PGPASSWORD="trial", PGUSER="postgres", PGHOST="127.0.0.1", PGCONNECT_TIMEOUT="2")
KERNEL = f"{CACHE}/kernel/Image"


def make_seed():
    subprocess.run(["cp", "-c", f"{CACHE}/empty.ext4", f"{W}/seed.disk"], check=True)
    vm = subprocess.Popen([f"{W}/run_host", KERNEL, f"{W}/init.cpio", f"{W}/pg.bundle", f"{W}/seed.disk", "41980", "5432", "POSTGRES_PASSWORD=trial"],
                          stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(200):
        if subprocess.run(["psql", "-p", "41980", "-c", "select 1"], env=ENV, capture_output=True).returncode == 0:
            break
        time.sleep(0.05)
    subprocess.run(["pgbench", "-i", "-q", "-s", "7", "-p", "41980"], env=ENV, check=True, capture_output=True)
    vm.stdin.close()
    if vm.wait(15) != 0:
        sys.exit("the seed database did not stop cleanly")


agents = []
code = 1
try:
    print("Building…", flush=True)
    subprocess.run([f"{ROOT}/spike/postgres/build.sh", W], check=True, stdout=subprocess.DEVNULL)
    for name in ("agent", "window"):
        subprocess.run(["blood", "build", f"{name}.main", "--release", "-o", f"{W}/{name}"], cwd=ROOT, check=True, stdout=subprocess.DEVNULL)
    subprocess.run([f"{W}/image_pull", "postgres:18-alpine", f"{W}/pg.bundle"], check=True)
    print("Making the seed database…", flush=True)
    make_seed()
    for i, name in enumerate(NAMES):
        agents.append(subprocess.Popen([f"{W}/agent", name, str(41981 + i), W, KERNEL], env=ENV, stdin=subprocess.PIPE))
    if len(sys.argv) > 1:
        out = sys.argv[2] if sys.argv[1] == "--pictures" else W
        os.makedirs(out, exist_ok=True)
        code = subprocess.run([f"{W}/window", "--rehearse", out, W, *NAMES], timeout=60).returncode
    else:
        print("Close the window to stop everything.", flush=True)
        code = subprocess.run([f"{W}/window", W, *NAMES]).returncode
finally:
    for a in agents:
        a.stdin.close()
    for a in agents:
        try:
            a.wait(15)
        except subprocess.TimeoutExpired:
            a.kill()
            code = 1
    shutil.rmtree(W, ignore_errors=True)
print("ok" if code == 0 else "FAILED")
sys.exit(code)
