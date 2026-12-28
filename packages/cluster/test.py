#!/usr/bin/env python3
"""The cluster end to end, with a real VM: packages/cluster/test.py [--cold]

Builds apps/node's initramfs and cluster_tool, then starts a cluster in a folder of its own, deploys
sample.yaml with an island's credentials, and checks what the data and the credentials survive and
what the pods can't reach. Ends by removing the cluster and checking that nothing of it is left.

Needs the CI kernel (spike/ci-linux/kernel.sh), tools/empty-disk.sh and kubectl. --cold downloads K3s
into an empty cache instead of using ~/.cache/pulo. One VM of 2 GB; listens on ports 43100-43140.
Takes a few minutes, and two more with --cold."""
import json, os, pathlib, shutil, signal, socket, subprocess, sys, tempfile, threading, time
import urllib.request

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent.parent
CACHE = pathlib.Path(os.environ.get("PULO_CACHE") or pathlib.Path.home() / ".cache/pulo")
KERNEL = CACHE / "ci-linux/kernel/Image"
EMPTY = CACHE / "empty.ext4"
FIRST_PORT, PORTS, TRAP_PORT = 43100, 30, 43139
failures = []
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def check(name, ok, detail=""):
    print(f"{'ok  ' if ok else 'FAIL'}  {name}" + ("" if ok or not detail else f"\n      {str(detail)[-1500:]}"), flush=True)
    if not ok:
        failures.append(name)


def run(*command, timeout=600, **kw):
    return subprocess.run([str(c) for c in command], capture_output=True, text=True, errors="replace", timeout=timeout, **kw)


def wait_for(seconds, what):
    """The first true value `what` returns within `seconds`, else its last one."""
    end = time.time() + seconds
    while True:
        got = what()
        if got or time.time() > end:
            return got
        time.sleep(0.5)


def disk_space():
    free = shutil.disk_usage(CACHE).free >> 30
    if free < 20:
        sys.exit(f"only {free} GB of disk free; stopping under 20")


def build(work):
    env = {k: v for k, v in os.environ.items() if k != "PULO_BIN"}
    toolchain = run("tools/guest-toolchain.sh", cwd=ROOT, check=True).stdout
    for command in [
        ["sh", "-ec", f"{toolchain}\nblood build pulo_node.main --release --target aarch64-unknown-linux-musl -o {work}/init"],
        ["blood", "build", "cluster_tool.main", "--release", "-o", work / "cluster_tool"],
        ["codesign", "--sign", "-", "--force", "--entitlements", HERE / "entitlements.plist", work / "cluster_tool"],
    ]:
        done = run(*command, cwd=ROOT, env=env)
        if done.returncode:
            sys.exit(done.stdout + done.stderr)
    os.chmod(work / "init", 0o755)
    run("sh", "-ec", "echo init | cpio -o -H newc --quiet > node.cpio", cwd=work, check=True)


class Cluster:
    def __init__(self, work, cache):
        self.dir = work / "home/k8s"
        self.tool = work / "cluster_tool"
        self.command = [self.tool, "--dir", self.dir, "--cache", cache, "--kernel", KERNEL,
                        "--initramfs", work / "node.cpio", "--empty-disk", EMPTY,
                        "--first-port", FIRST_PORT, "--ports", PORTS]
        self.env = dict(os.environ, CLUSTER_TOOL=str(self.tool), KUBECONFIG="/dev/null")

    def __call__(self, *args, **kw):
        return run(*self.command, *args, env=self.env, **kw)

    def ok(self, *args, **kw):
        done = self(*args, **kw)
        if done.returncode:
            raise RuntimeError(f"{' '.join(map(str, args))}: {done.stdout}{done.stderr}")
        return done.stdout

    def start(self):
        disk_space()
        begin = time.time()
        done = self("start", timeout=1200)
        check("start", done.returncode == 0, done.stderr)
        return time.time() - begin, done.stderr

    def status(self):
        return json.loads(self.ok("status"))

    def port(self, namespace, service):
        for p in self.status()["ports"]:
            if p["ns"] == namespace and p["service"] == service:
                return p["host"]
        return 0

    def host_pid(self):
        return self.status()["pid"]

    def vm_pids(self):
        """The VMs that have the cluster's disk open."""
        pids = run("pgrep", "-f", "com.apple.Virtualization.VirtualMachine").stdout.split()
        return [p for p in pids if str(self.dir / "disk") in run("lsof", "-p", p).stdout]


def kubectl(config, *args, timeout=200, **kw):
    """With an island's kubeconfig only, never the person's own."""
    return run("kubectl", "--kubeconfig", config, "--request-timeout=180s", *args, timeout=timeout, **kw)


def web(cluster, path="/", data=None):
    port = cluster.port("demo", "web")
    if not port:
        return None
    try:
        with opener.open(f"http://127.0.0.1:{port}{path}", data=data, timeout=5) as r:
            return r.read().decode()
    except OSError:
        return None


def listening(port):
    with socket.socket() as s:
        s.settimeout(1)
        return s.connect_ex(("127.0.0.1", port)) == 0


def cpu_seconds(pid):
    seconds = 0.0
    for part in run("ps", "-o", "time=", "-p", pid).stdout.strip().split(":"):
        seconds = seconds * 60 + float(part)
    return seconds


def footprint(pid):
    """What Activity Monitor calls memory, in MB."""
    for line in run("footprint", "-f", "bytes", pid).stdout.splitlines():
        if "Footprint:" in line:
            return int(line.split("Footprint:")[1].split()[0]) >> 20
    return -1


def measure(cluster, what, settle=60):
    time.sleep(settle)
    vm, host = cluster.vm_pids()[0], cluster.host_pid()
    before = cpu_seconds(vm), cpu_seconds(host)
    time.sleep(60)
    vm_cpu, host_cpu = [(cpu_seconds(p) - b) / 60 * 100 for p, b in zip((vm, host), before)]
    used = cluster.ok("exec", "/bin/sh", "-c", "free -m | awk '/^Mem/ { print $3 }'").strip()
    print(f"      {what}: memory charged {footprint(vm)} MB (VM) + {footprint(host)} MB (host), {used} MB used inside; "
          f"CPU over a minute {vm_cpu:.1f}% of one core (VM), {host_cpu:.2f}% (host)", flush=True)


def disk_use(cluster):
    print(f"      disk: {run('du', '-sh', cluster.dir / 'disk').stdout.split()[0]} for the cluster's disk "
          f"(a clone; what it shares with the empty disk is counted)", flush=True)


def lan():
    """The Mac's address on the home network and the router's, or ''."""
    route = run("route", "-n", "get", "default").stdout.split()
    gateway = route[route.index("gateway:") + 1] if "gateway:" in route else ""
    interface = route[route.index("interface:") + 1] if "interface:" in route else ""
    return run("ipconfig", "getifaddr", interface).stdout.strip() if interface else "", gateway


class Trap:
    """A server on every address of the Mac, counting who reaches it."""
    def __init__(self):
        self.hits = []
        self.socket = socket.socket()
        self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.socket.bind(("0.0.0.0", TRAP_PORT))
        self.socket.listen()
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while True:
            try:
                connection, address = self.socket.accept()
            except OSError:
                return
            self.hits.append(address)
            connection.sendall(b"HTTP/1.0 200 OK\r\n\r\ntrap\n")
            connection.close()


def deploy(cluster):
    demo = cluster.ok("kubeconfig", "demo").strip()
    applied = cluster("apply", HERE / "sample.yaml", "demo")
    check("apply as the island", applied.returncode == 0 and "deployment.apps/web" in applied.stdout, applied.stderr)
    done = kubectl(demo, "rollout", "status", "deploy/web", "--timeout=170s")
    check("the web app and its Postgres are up", done.returncode == 0,
          done.stderr + kubectl(demo, "get", "pods").stdout + kubectl(demo, "get", "events").stdout)
    check("the service has a port on 127.0.0.1", wait_for(30, lambda: cluster.port("demo", "web")), cluster.status())
    check("it writes to the database", web(cluster, data=b"one") == "saved\n")
    check("and reads it back", web(cluster) == "one\n", web(cluster))
    ip = kubectl(demo, "get", "service", "web", "-o", "jsonpath={.status.loadBalancer.ingress[0].hostname}").stdout
    check("the LoadBalancer says localhost", ip == "localhost", ip)
    pvc = kubectl(demo, "get", "pvc", "db", "-o", "jsonpath={.status.phase}").stdout
    check("the volume is bound", pvc == "Bound", pvc)
    return demo


def isolation(cluster, demo):
    print("-- what an island's credentials can't do")
    other = cluster.ok("kubeconfig", "other").strip()
    for name, config, args in [
        ("list nodes", demo, ["get", "nodes"]),
        ("list namespaces", demo, ["get", "namespaces"]),
        ("list pods everywhere", demo, ["get", "pods", "-A"]),
        ("read the cluster's secrets", demo, ["get", "secrets", "-n", "kube-system"]),
        ("list another namespace's pods", other, ["get", "pods", "-n", "demo"]),
        ("read another namespace's secrets", other, ["get", "secrets", "-n", "demo"]),
        ("make a namespace", demo, ["create", "namespace", "mine"]),
        ("lift its own pod rules", demo, ["label", "--overwrite", "namespace", "demo", "pod-security.kubernetes.io/enforce=privileged"]),
        ("make a volume of the node's folders", demo, ["create", "-f", "-"]),
    ]:
        volume = "apiVersion: v1\nkind: PersistentVolume\nmetadata: {name: x}\nspec: {capacity: {storage: 1Gi}, accessModes: [ReadWriteOnce], hostPath: {path: /}}\n"
        done = kubectl(config, *args, input=volume if args[-1] == "-" else None)
        check(f"can't {name}", done.returncode != 0 and "orbidden" in done.stderr, done.stdout + done.stderr)
    bad = {"privileged": {"securityContext": {"privileged": True}}, "the node's folders": {},
           "the node's network": {}}
    for name, container in bad.items():
        spec = {"containers": [dict({"name": "c", "image": "busybox:1.37"}, **container)]}
        if name == "the node's folders":
            spec["volumes"] = [{"name": "root", "hostPath": {"path": "/"}}]
        if name == "the node's network":
            spec["hostNetwork"] = True
        pod = {"apiVersion": "v1", "kind": "Pod", "metadata": {"name": "bad"}, "spec": spec}
        done = kubectl(demo, "create", "-f", "-", input=json.dumps(pod))
        check(f"no pod with {name}", done.returncode != 0 and "PodSecurity" in done.stderr, done.stdout + done.stderr)
    service = {"apiVersion": "v1", "kind": "Service", "metadata": {"name": "steal"},
               "spec": {"externalIPs": ["10.43.0.10"], "ports": [{"port": 53}]}}
    done = kubectl(demo, "create", "-f", "-", input=json.dumps(service))
    check("no service that takes over an address", done.returncode != 0, done.stdout + done.stderr)
    elsewhere = "apiVersion: v1\nkind: ConfigMap\nmetadata: {name: x, namespace: kube-system}\n"
    path = cluster.dir.parent / "elsewhere.yaml"
    path.write_text(elsewhere)
    done = cluster("apply", path, "demo")
    check("apply for an island can't reach another namespace", done.returncode != 0, done.stdout + done.stderr)


def network(cluster, demo):
    print("-- what a pod can reach")
    address, router = lan()
    trap = Trap()
    try:
        check("the trap answers on the Mac itself", listening(TRAP_PORT))
        trap.hits.clear()
        kubectl(demo, "run", "net", "--image=busybox:1.37", "--restart=Never", "--", "sleep", "3600")
        done = kubectl(demo, "wait", "--for=condition=Ready", "pod/net", "--timeout=150s")
        check("a pod from an image on the internet", done.returncode == 0, done.stderr)

        def get(url):
            return kubectl(demo, "exec", "net", "--", "sh", "-c", f"wget -T 8 -qO- {url} | head -c 200").stdout

        check("a pod reaches the internet", "Example Domain" in get("https://example.com"))
        check("a pod resolves the cluster's names", "one" in get("http://web/"), get("http://web/"))
        # The node's address leads to the forwarder and its own ports, never to the Mac.
        targets = [f"http://{a}:{TRAP_PORT}/" for a in [address, "10.0.2.1", "192.168.64.1", "host.docker.internal"] if a]
        for url in targets:
            got = get(url)
            check(f"a pod can't reach the Mac at {url.split('/')[2]}", "trap" not in got, got)
        for port in (53, 80, 443):
            if not router:
                break
            done = kubectl(demo, "exec", "net", "--", "sh", "-c", f"echo | timeout 10 nc {router} {port} | wc -c; echo GET / | timeout 10 nc {router} {port} | head -c 100")
            check(f"a pod can't reach the router's port {port}", done.stdout.strip() in ("0", ""), done.stdout)
        check("nothing reached the Mac's server", not trap.hits, trap.hits)
        node = cluster("exec", "/bin/sh", "-c", f"wget -T 8 -qO- http://{address or '10.0.2.1'}:{TRAP_PORT}/")
        check("nor can the node", "trap" not in node.stdout and not trap.hits, node.stdout)
    finally:
        trap.socket.close()
    print("-- an amd64-only image")
    kubectl(demo, "run", "amd", "--image=amd64/busybox:1.37", "--restart=Never", "--", "true")
    told = wait_for(90, lambda: "x86-64" in cluster.ok("pods", "demo"))
    check("pods says why it can't run", told, cluster.ok("pods", "demo"))
    kubectl(demo, "delete", "pod", "amd", "net", "--wait=false")
    logs = cluster("logs", "deploy/db", "demo")
    check("logs", logs.returncode == 0 and "database system is ready" in logs.stdout + logs.stderr, logs.stderr)


def persistence(cluster, demo):
    print("-- stop and start")
    ports = [p["host"] for p in cluster.status()["ports"]] + [cluster.status()["api_port"]]
    begin = time.time()
    done = cluster("stop", timeout=90)
    print(f"      stop took {time.time() - begin:.1f} s")
    check("stop", done.returncode == 0 and cluster.status()["state"] == "stopped", done.stderr)
    check("no VM and no port after stop", not cluster.vm_pids() and not any(map(listening, ports)), cluster.vm_pids())
    log = (cluster.dir / "host.log").read_text()
    check("it stopped by itself, not by the power being cut", "did not stop in time" not in log and "still busy" not in (cluster.dir / "console.log").read_text(), log)
    warm, said = cluster.start()
    print(f"      warm start {warm:.1f} s")
    check("nothing is downloaded again", "Downloading" not in said, said)
    check("the data is there", wait_for(150, lambda: web(cluster) == "one\n"), web(cluster))
    print(f"      and the app answers {time.time() - begin:.1f} s after the stop began")
    check("the same ports", sorted(ports) == sorted([p["host"] for p in cluster.status()["ports"]] + [cluster.status()["api_port"]]), cluster.status())

    print("-- the host program killed")
    check("write before it", web(cluster, data=b"two") == "saved\n")
    vms = cluster.vm_pids()
    os.kill(cluster.host_pid(), signal.SIGKILL)
    check("its VM goes with it", wait_for(10, lambda: not any(run("ps", "-p", p).returncode == 0 for p in vms)), vms)
    check("status says stopped", cluster.status()["state"] == "stopped")
    again, _ = cluster.start()
    print(f"      start after a kill {again:.1f} s")
    check("nothing is lost", wait_for(150, lambda: web(cluster) == "one\ntwo\n"), web(cluster))


def reset_and_remove(cluster, demo):
    print("-- reset and remove")
    old = pathlib.Path(demo).with_name("old-demo")
    shutil.copy(demo, old)
    done = cluster("reset", "demo", timeout=300)
    check("reset a namespace", done.returncode == 0, done.stderr)
    check("it is empty", kubectl(demo, "get", "pods,deploy,pvc,svc", "-o", "name").stdout.strip() == "",
          kubectl(demo, "get", "pods,deploy,pvc,svc").stdout)
    check("its port is closed", wait_for(10, lambda: not cluster.port("demo", "web")), cluster.status())
    check("the old credentials are refused", wait_for(30, lambda: kubectl(old, "get", "pods").returncode != 0))
    cluster.ok("kubeconfig", "gone")
    cluster.ok("stop")
    cluster.ok("remove-namespace", "gone")
    cluster.start()
    admin = cluster.dir.parent / "admin"
    admin.write_text(cluster.ok("kubeconfig"))
    check("a namespace removed while stopped goes at the next start",
          wait_for(60, lambda: "namespace/gone" not in kubectl(admin, "get", "namespaces", "-o", "name").stdout))
    done = cluster("reset", timeout=600)
    check("reset the whole cluster", done.returncode == 0 and cluster.status()["state"] == "running", done.stderr)
    admin.write_text(cluster.ok("kubeconfig"))
    names = kubectl(admin, "get", "namespaces", "-o", "name").stdout
    check("nothing of the old one is left", "namespace/demo" not in names and "namespace/other" not in names, names)
    vms, port = cluster.vm_pids(), cluster.status()["api_port"]
    done = cluster("rm")
    check("remove", done.returncode == 0 and not cluster.dir.exists(), done.stderr)
    check("no VM, process or port is left",
          wait_for(10, lambda: not any(run("ps", "-p", p).returncode == 0 for p in vms))
          and not run("pgrep", "-f", str(cluster.dir)).stdout and not listening(port))


def main():
    disk_space()
    work = pathlib.Path(tempfile.mkdtemp(prefix="pk-", dir="/tmp")).resolve()
    cache = work / "cache" if "--cold" in sys.argv else CACHE
    cluster = None
    try:
        build(work)
        cluster = Cluster(work, cache)
        print("-- first start" + (" with nothing downloaded" if "--cold" in sys.argv else ""))
        cold, said = cluster.start()
        downloads = said.count("Downloading")
        print(f"      first start {cold:.1f} s ({downloads} lines of download progress)")
        check("ready", cluster.status()["state"] == "running")
        disk_use(cluster)
        measure(cluster, "at rest, empty", settle=90)
        demo = deploy(cluster)
        measure(cluster, "at rest with the web app and Postgres")
        disk_use(cluster)
        isolation(cluster, demo)
        network(cluster, demo)
        persistence(cluster, demo)
        reset_and_remove(cluster, demo)
    except Exception as e:
        check("the test ran to its end", False, repr(e))
    finally:
        if cluster and cluster.dir.exists():
            for name in ("host.log", "console.log"):
                if failures and (cluster.dir / name).exists():
                    print(f"--- {name}\n" + (cluster.dir / name).read_text(errors="replace")[-3000:])
            cluster("rm")
        shutil.rmtree(work, ignore_errors=True)
    print(f"{len(failures)} failed" + (f": {', '.join(failures)}" if failures else ""))
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
