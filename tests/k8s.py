#!/usr/bin/env python3
"""Kubernetes through `pulo`, with a real VM: tests/k8s.py

A first start cut short, first use, two islands each with the sample app and Postgres, neither reaching the other, reset, a
killed daemon, the idle stop, removing islands, a disk that fills up, removing the cluster. Run
tools/build.sh first; needs what packages/cluster/test.py needs, and kubectl. K3s comes from
PULO_CACHE (~/.cache/pulo). Has its own PULO_HOME and daemon. Uses ports 52000-53099 (islands from 52000,
the cluster from 53000). One VM of 2 GB, 6 GB of disk while it runs; about ten minutes."""
import json, os, pathlib, shutil, signal, socket, subprocess, sys, tempfile, threading, time
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
PULO = ROOT / "dist/pulo"
CACHE = pathlib.Path(os.environ.get("PULO_CACHE") or pathlib.Path.home() / ".cache/pulo")
SAMPLE = ROOT / "packages/cluster/sample.yaml"
failures, times = [], {}
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

MANIFEST = """version: 1
name: shop
apps:
  web:
    run: printenv KUBECONFIG > kube.txt; exec python3 -m http.server $PORT
    health: /
"""


def check(name, ok, detail=""):
    print(f"{'ok  ' if ok else 'FAIL'}  {name}" + ("" if ok or not detail else f"\n      {str(detail)[-1500:]}"), flush=True)
    if not ok:
        failures.append(name)


def run(*command, timeout=900, **kw):
    return subprocess.run([str(c) for c in command], capture_output=True, text=True, errors="replace", timeout=timeout, **kw)


def wait_for(seconds, what):
    end = time.monotonic() + seconds
    while True:
        got = what()
        if got or time.monotonic() > end:
            return got
        time.sleep(0.5)


def disk_space():
    free = shutil.disk_usage(CACHE).free >> 30
    if free < 20:
        sys.exit(f"only {free} GB of disk free; stopping under 20")


class Pulo:
    def __init__(self, work):
        self.home = work / "home"
        self.home.mkdir(mode=0o700)
        self.repo = work / "repo"
        self.repo.mkdir()
        (self.repo / "pulo.yaml").write_text(MANIFEST)
        for args in (["init", "-q", "-b", "main"], ["add", "-A"], ["commit", "-qm", "first"]):
            run("git", "-C", self.repo, "-c", "user.name=t", "-c", "user.email=t@t", *args, check=True)
        self.env = {k: v for k, v in os.environ.items() if k not in ("PULO_BIN", "KUBECONFIG")}
        self.env.update(PULO_HOME=str(self.home), PULO_LIB=str(ROOT / "dist/lib"), PULO_FIRST_PORT="52000", PULO_PROXY_PORT="0",
                        PULO_CACHE=str(CACHE))
        self.daemon = None

    def __call__(self, *args, cwd=None, **kw):
        return run(PULO, *args, cwd=cwd or self.repo, env=self.env, **kw)

    def ok(self, *args, **kw):
        done = self(*args, **kw)
        if done.returncode:
            raise RuntimeError(f"pulo {' '.join(map(str, args))}: {done.stdout}{done.stderr}")
        return done.stdout

    def start_daemon(self, **env):
        self.log = open(self.home / "test-daemon.log", "a")
        self.daemon = subprocess.Popen([PULO, "daemon", "serve"], env=dict(self.env, **env), cwd=self.home,
                                       stdout=self.log, stderr=subprocess.STDOUT)
        assert wait_for(20, lambda: self("daemon", "status").returncode == 0), "the daemon did not start"

    def end_daemon(self, how=signal.SIGTERM):
        self.daemon.send_signal(how)
        self.daemon.wait(timeout=30)

    def status(self):
        return json.loads(self.ok("k8s", "status", "--json"))

    def number(self, island):
        return next(i["workspace"] for i in self.status()["islands"] if i["island"] == island)

    def http(self, method, path):
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(30)
            s.connect(str(self.home / "pulo.sock"))
            s.sendall(f"{method} {path} HTTP/1.1\r\nHost: pulo\r\nConnection: close\r\n\r\n".encode())
            return int(s.makefile("rb").readline().split()[1])

    def env_of(self, island):
        return self.ok("env", island)

    def path(self, island):
        return pathlib.Path(self.ok("path", island).strip())

    def kubeconfig(self, island):
        return self.home / "k8s/kubeconfigs" / f"shop-{island}"

    def host(self, island, service="web"):
        for p in self.status()["ports"]:
            if p["island"] == island and p["service"] == service:
                return p["port"]
        return 0

    def web(self, island, data=None):
        port = self.host(island)
        if not port:
            return None
        try:
            with opener.open(f"http://127.0.0.1:{port}/", data=data, timeout=5) as r:
                return r.read().decode()
        except OSError:
            return None

    def vms(self):
        """The VMs that hold a disk of this home."""
        pids = run("pgrep", "-f", "com.apple.Virtualization.VirtualMachine").stdout.split()
        return [p for p in pids if str(self.home) in run("lsof", "-p", p).stdout]


def kubectl(pulo, island, *args, **kw):
    return run("kubectl", "--kubeconfig", pulo.kubeconfig(island), "--request-timeout=120s", *args, **kw)


def admin(pulo, *args, **kw):
    path = pulo.home / "admin"
    path.write_text(pulo.ok("k8s", "kubeconfig"))
    return run("kubectl", "--kubeconfig", path, "--request-timeout=120s", *args, **kw)


def footprint(pid):
    for line in run("footprint", "-f", "bytes", pid).stdout.splitlines():
        if "Footprint:" in line:
            return int(line.split("Footprint:")[1].split()[0]) >> 20
    return -1


def timed(name, what):
    begin = time.monotonic()
    got = what()
    times[name] = time.monotonic() - begin
    print(f"      {name}: {times[name]:.1f} s", flush=True)
    return got


def deployed(pulo, island):
    done = kubectl(pulo, island, "rollout", "status", "deploy/web", "--timeout=200s", timeout=220)
    check(f"{island}: the web app and its Postgres are up", done.returncode == 0, done.stderr + pulo.ok("k8s", "pods", island))
    check(f"{island}: it has a port on 127.0.0.1", wait_for(60, lambda: pulo.host(island)), pulo.status())
    check(f"{island}: it writes to its database", wait_for(60, lambda: pulo.web(island, data=island.encode()) == "saved\n"))
    check(f"{island}: and reads it back", pulo.web(island) == f"{island}\n", pulo.web(island))


def cut_start(pulo):
    print("-- stopped in the middle of its first start")
    starting = subprocess.Popen([PULO, "k8s", "start"], cwd=pulo.repo, env=pulo.env, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL)
    console, end = pulo.home / "k8s/console.log", time.monotonic() + 60
    while time.monotonic() < end and not (console.exists() and "installing K3s" in console.read_text(errors="replace")):
        time.sleep(0.02)
    # While K3s unpacks itself: what a power cut then leaves used to break the disk for good.
    time.sleep(0.8)
    pulo.ok("k8s", "stop")
    starting.wait(timeout=60)
    check("stopped", wait_for(10, lambda: not pulo.vms()) and pulo.status()["state"] == "stopped", pulo.status())
    done = pulo("k8s", "start")
    check("and starts after all", done.returncode == 0, done.stderr)
    pulo.ok("k8s", "rm", "--yes")


def first_use(pulo):
    print("-- first use")
    check("nothing is made before it is used", pulo.status()["state"] == "off" and not (pulo.home / "k8s").exists())
    for name in ("a", "b"):
        pulo.ok("new", name)
    check("no KUBECONFIG before it is used", "KUBECONFIG" not in pulo.env_of("a"))
    done = timed("first use, `pulo k8s apply` from nothing", lambda: pulo("k8s", "apply", SAMPLE, "a"))
    check("apply starts it", done.returncode == 0 and "deployment.apps/web" in done.stdout, done.stdout + done.stderr)
    check("an island that used it has KUBECONFIG", f"KUBECONFIG={pulo.kubeconfig('a')}" in pulo.env_of("a"), pulo.env_of("a"))
    check("the other one doesn't yet", "KUBECONFIG" not in pulo.env_of("b"))
    done = pulo("k8s", "apply", SAMPLE, cwd=pulo.path("b"))
    check("in an island's folder, apply is that island's", done.returncode == 0, done.stdout + done.stderr)
    for name in ("a", "b"):
        deployed(pulo, name)
    status = pulo.status()
    check("status names both islands", sorted(i["island"] for i in status["islands"]) == ["a", "b"] and status["state"] == "running", status)
    text = pulo.ok("k8s", "status")
    check("status says the limits", "256 MB" in text and "20 pods" in text, text)
    ports = json.loads(pulo.ok("ports", "--json"))["ports"]
    mine = {(p["workspace"], p["program"]) for p in ports if p["program"].startswith("kubernetes")}
    check("pulo ports shows them with their island", {("a", "kubernetes web"), ("b", "kubernetes web")} <= mine and any(p == "kubernetes API" for _, p in mine), mine)
    pulo.ok("start", "a")
    check("the island's apps get KUBECONFIG", wait_for(20, lambda: (pulo.path("a") / "kube.txt").read_text().strip() == str(pulo.kubeconfig("a"))))
    check("memory counts in the limit", json.loads(pulo.ok("stats", "--json"))["limit"]["reserved"] >= 2048 << 20)
    vm = pulo.vms()[0]
    print(f"      memory charged: {footprint(vm)} MB (VM), with two islands' apps", flush=True)
    logs = pulo("k8s", "logs", "deploy/db", "a")
    check("logs", logs.returncode == 0 and "database system is ready" in logs.stdout, logs.stdout + logs.stderr)


def apart(pulo):
    print("-- neither reaches the other")
    b_db = kubectl(pulo, "b", "get", "service", "db", "-o", "jsonpath={.spec.clusterIP}").stdout
    b_web = kubectl(pulo, "b", "get", "pods", "-l", "app=web", "-o", "jsonpath={.items[0].status.podIP}").stdout

    said = [""]

    def reaches(island, host, port):
        code = f"import socket; socket.create_connection(({host!r}, {port}), 5)"
        done = kubectl(pulo, island, "exec", "deploy/web", "--", "python", "-c", code)
        said[0] = done.stderr
        return done.returncode == 0

    for name, host, port in (("by name", "db.shop-b.svc.cluster.local", 5432), ("by address", b_db, 5432), ("its pod", b_web, 8000)):
        check(f"a can't reach b's database or app {name}", not reaches("a", host, port))
        check(f"  b can", reaches("b", host, port), said[0])


def mcp(pulo):
    print("-- the MCP tools, in b's folder")
    server = subprocess.Popen([PULO, "mcp"], cwd=pulo.path("b"), env=pulo.env, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, text=True)

    def ask(number, method, params):
        server.stdin.write(json.dumps({"jsonrpc": "2.0", "id": number, "method": method, "params": params}) + "\n")
        server.stdin.flush()
        while True:
            got = json.loads(server.stdout.readline())
            if got.get("id") == number:
                return got["result"]

    def call(number, tool, **arguments):
        got = ask(number, "tools/call", {"name": tool, "arguments": arguments})
        return got.get("isError", False), got["content"][0]["text"]

    ask(1, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}})
    error, said = call(2, "k8s_pods")
    check("k8s_pods lists b's own", not error and "web-" in said, said)
    error, said = call(3, "k8s_logs", pod="deploy/db")
    check("k8s_logs", not error and "database system" in said, said)
    error, said = call(4, "k8s_apply", manifests="apiVersion: v1\nkind: ConfigMap\nmetadata: {name: from-mcp}\n")
    check("k8s_apply", not error and "from-mcp" in said, said)
    error, said = call(5, "k8s_apply", manifests="apiVersion: v1\nkind: ConfigMap\nmetadata: {name: x, namespace: shop-a}\n")
    check("an agent can't reach another island", error and "shop-a" in said, said)
    error, said = call(6, "k8s_apply", manifests="apiVersion: v1\nkind: Pod\nmetadata: {name: big}\nspec: {containers: [{name: c, image: busybox, resources: {limits: {memory: 2Gi}}}]}\n")
    check("a refusal for the limits says them", error and "256 MB" in said, said)
    error, said = call(7, "k8s_pods", island="a")
    check("nor ask for another island's pods", error, said)
    server.stdin.close()
    server.wait(timeout=20)


def reset(pulo):
    print("-- reset one")
    done = timed("reset an island's namespace", lambda: pulo("k8s", "reset", "a"))
    check("reset", done.returncode == 0, done.stderr)
    left = kubectl(pulo, "a", "get", "deploy,pvc,svc", "-o", "name").stdout.strip()
    check("a is empty", left == "", left)
    check("b still answers", pulo.web("b") == "b\n", pulo.web("b"))
    done = pulo("k8s", "apply", SAMPLE, "a")
    check("a can be filled again", done.returncode == 0, done.stderr)
    deployed(pulo, "a")


def killed_daemon(pulo):
    print("-- the daemon killed")
    port = pulo.host("b")
    pulo.end_daemon(signal.SIGKILL)
    with opener.open(f"http://127.0.0.1:{port}/", timeout=5) as r:
        check("the cluster goes on", pulo.vms() and r.read() == b"b\n")
    # Before any `pulo` command: one would start a daemon of its own.
    pulo.start_daemon(PULO_GRACE_MS="20000")
    status = pulo.status()
    check("the next daemon finds it", status["state"] == "running" and len(status["ports"]) == 2, status)


def idle(pulo):
    print("-- idle")
    begin = time.monotonic()
    looks = []

    def stopped():  # as the app's page asks, which is not use
        if pulo.status()["state"] == "stopped":
            return True
        looks.append([pulo.http("GET", path) for path in ("/v1/k8s/pods", "/v1/workspaces/%d/k8s/pods" % pulo.number("a"))])
        return False
    check("it stops when nothing uses it, though its pods are looked at", wait_for(90, stopped) and looks[2:3] == [[200, 200]], (pulo.status(), looks[-1:]))
    print(f"      stopped {time.monotonic() - begin:.0f} s after the last look (20 s of quiet set)")
    check("no VM is left", wait_for(10, lambda: not pulo.vms()))
    pulo.end_daemon()
    pulo.start_daemon()
    done = timed("warm start, `pulo k8s start`", lambda: pulo("k8s", "start"))
    check("start again", done.returncode == 0, done.stderr)
    check("the data is there", wait_for(150, lambda: pulo.web("a") == "a\n" and pulo.web("b") == "b\n"), (pulo.web("a"), pulo.web("b")))
    check("one started by a person stays", pulo.status()["kept"])


def removing(pulo):
    print("-- removing islands")
    pulo.ok("k8s", "stop")
    check("stopped", pulo.status()["state"] == "stopped")
    pulo.ok("rm", "b", "--force", "--yes")
    check("an island is removed while the cluster is off", not pulo.kubeconfig("b").exists())
    pulo.ok("k8s", "start")
    gone = lambda: "shop-b" not in admin(pulo, "get", "namespaces", "-o", "name").stdout
    check("its namespace goes at the next start", wait_for(60, gone), admin(pulo, "get", "namespaces").stdout)
    check("a is untouched", wait_for(150, lambda: pulo.web("a") == "a\n"))


def small_disk(pulo, work):
    """A 6 GB empty disk, made by the cluster that runs: macOS can't make ext4."""
    admin(pulo, "run", "mkfs", "--image=alpine:3.21", "--restart=Never", "--", "sleep", "900")
    admin(pulo, "wait", "--for=condition=Ready", "pod/mkfs", "--timeout=120s")
    script = "apk add -q e2fsprogs >&2 && truncate -s 6G /tmp/d && mkfs.ext4 -q -F -m 0 /tmp/d >&2 && gzip -1 -c /tmp/d"
    path = work / "small.gz"
    with open(path, "wb") as out:
        subprocess.run(["kubectl", "--kubeconfig", pulo.home / "admin", "exec", "mkfs", "--", "sh", "-c", script],
                       stdout=out, check=True, timeout=600)
    small = work / "small.ext4"
    subprocess.run(f"gunzip -c '{path}' | dd of='{small}' bs=1m conv=sparse 2>/dev/null", shell=True, check=True, timeout=600)
    os.truncate(small, 6 << 30)
    path.unlink()
    return small


def full_disk(pulo, work):
    print("-- a disk that fills up")
    small = small_disk(pulo, work)
    pulo.ok("k8s", "rm", "--yes")
    pulo.end_daemon()
    pulo.start_daemon(PULO_K8S_DISK=str(small))
    pulo.ok("new", "b", "--reuse-branch")
    for name in ("a", "b"):
        pulo.ok("k8s", "apply", SAMPLE, name)
        deployed(pulo, name)
    hog = """apiVersion: v1
kind: PersistentVolumeClaim
metadata: {name: hog}
spec: {accessModes: [ReadWriteOnce], resources: {requests: {storage: 1Gi}}}
---
apiVersion: v1
kind: Pod
metadata: {name: hog}
spec:
  containers:
    - name: c
      image: python:3.13-alpine
      command: [python, -c, "import time\\nf = open('/d/x', 'wb')\\nwhile True:\\n  try: f.write(bytes(1048576)); f.flush()\\n  except OSError: time.sleep(1)"]
      volumeMounts: [{name: d, mountPath: /d}]
  volumes: [{name: d, persistentVolumeClaim: {claimName: hog}}]
"""
    (work / "hog.yaml").write_text(hog)
    pulo.ok("k8s", "apply", work / "hog.yaml", "a")
    begin = time.monotonic()
    warned = wait_for(300, lambda: (s := pulo.status())["warning"] and s)
    check("it warns, naming the island that takes the most", warned and " a " in f" {warned['warning']} " and "a" in str(warned["disk"]), warned)
    paused = wait_for(300, lambda: (s := pulo.status())["disk"] and s["disk"]["paused"] and s)
    check("at 90% that island's pods are paused", paused and paused["disk"]["paused"] == ["a"], pulo.status())
    print(f"      paused {time.monotonic() - begin:.0f} s after the hog was applied")
    time.sleep(10)
    disk = pulo.status()["disk"]
    used = 100 - disk["free_mb"] * 100 // disk["total_mb"]
    check("the disk never fills", used < 98, disk)
    print(f"      {used}% used")
    check("the other island writes and reads", pulo.web("b", data=b"more") == "saved\n" and pulo.web("b") == "b\nmore\n", pulo.web("b"))
    done = pulo("k8s", "apply", work / "hog.yaml", "b")
    check("and can still be applied to", done.returncode == 0, done.stderr)
    kubectl(pulo, "b", "delete", "pod", "hog", "--force", "--grace-period=0")
    done = timed("reset of the island that filled the disk", lambda: pulo("k8s", "reset", "a"))
    check("reset works with the disk nearly full", done.returncode == 0, done.stderr)
    check("the room is back", wait_for(60, lambda: not (d := pulo.status()["disk"])["paused"] and d["free_mb"] > d["total_mb"] // 4), pulo.status())
    # Again, and this time the island is removed and the cluster stopped with the disk full.
    pulo.ok("k8s", "apply", work / "hog.yaml", "a")
    check("full again", wait_for(300, lambda: (s := pulo.status())["disk"] and s["disk"]["paused"]), pulo.status())
    done = timed("stop with a full disk", lambda: pulo("k8s", "stop"))
    check("stop works", done.returncode == 0 and pulo.status()["state"] == "stopped", done.stderr)
    done = pulo("k8s", "start")
    check("start works", done.returncode == 0, done.stderr)
    done = pulo("rm", "a", "--force", "--yes")
    check("the island can be removed", done.returncode == 0, done.stderr)
    gone = lambda: "shop-a" not in admin(pulo, "get", "namespaces", "-o", "name").stdout
    check("and its namespace goes, and the disk with it", wait_for(90, gone) and wait_for(60, lambda: not pulo.status()["disk"]["paused"]), pulo.status())
    check("the other island is fine", wait_for(150, lambda: pulo.web("b") == "b\nmore\n"), pulo.web("b"))


def removed(pulo):
    print("-- removing the cluster")
    ports = [p["port"] for p in pulo.status()["ports"]] + [pulo.status()["api_port"]]
    vms = pulo.vms()
    pulo.ok("k8s", "rm", "--yes")
    check("the folder is gone", not (pulo.home / "k8s").exists() and pulo.status()["state"] == "off")
    check("no VM is left", wait_for(10, lambda: not any(run("ps", "-p", p).returncode == 0 for p in vms)), vms)
    listening = run("lsof", "-nP", "-iTCP", "-sTCP:LISTEN").stdout
    check("no port is left", not any(f":{p} " in listening for p in ports), listening)
    check("no KUBECONFIG is given any more", "KUBECONFIG" not in pulo.env_of("b"))


def main():
    disk_space()
    pulo = None
    work = pathlib.Path(tempfile.mkdtemp(prefix="pk8.", dir="/tmp")).resolve()
    try:
        pulo = Pulo(work)
        pulo.start_daemon()
        pulo.ok("trust", "--yes")
        cut_start(pulo)
        first_use(pulo)
        apart(pulo)
        mcp(pulo)
        reset(pulo)
        killed_daemon(pulo)
        idle(pulo)
        removing(pulo)
        full_disk(pulo, work)
        removed(pulo)
    except Exception as e:
        import traceback
        traceback.print_exc()
        check("the test ran to its end", False, repr(e))
    finally:
        if pulo and pulo.daemon:
            if failures:
                print((pulo.home / "test-daemon.log").read_text(errors="replace")[-3000:])
                for name in ("host.log", "console.log"):
                    if (pulo.home / "k8s" / name).exists():
                        print(f"--- {name}\n" + (pulo.home / "k8s" / name).read_text(errors="replace")[-3000:])
            pulo("k8s", "rm", "--yes")
            for island in json.loads(pulo("ls", "--json").stdout or '{"workspaces":[]}')["workspaces"]:
                pulo("rm", island["name"], "--force", "--yes")
            pulo("daemon", "stop")
        for pid in run("pgrep", "-f", str(work)).stdout.split():
            os.kill(int(pid), signal.SIGKILL)
        shutil.rmtree(work, ignore_errors=True)
    print(f"{len(failures)} failed" + (f": {', '.join(failures)}" if failures else ""))
    for name, seconds in times.items():
        print(f"      {name}: {seconds:.1f} s")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
