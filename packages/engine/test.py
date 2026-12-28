#!/usr/bin/env python3
"""Runs the engine against a fake guest: no VM, no images. Uses ports 44000-44099.
Test harness only; the engine itself is Blood."""
import json, os, shutil, signal, socket, subprocess, sys, tempfile, threading, time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "../.."))


class Guest:
    """Listens where the VM's vsock ports would be."""

    def __init__(self, box, ports):
        self.dir = tempfile.mkdtemp(prefix="pulo-eng.", dir="/tmp")
        self.box = os.path.join(self.dir, "boxes", "demo")
        os.makedirs(os.path.join(self.box, "logs"))
        service = {"name": "db", "image": "x", "digest": "sha256:" + "0" * 64, "env": ["A=1"],
                   "memory_mb": 512, "command": [], "ports": [{"container": 5432, "host": p} for p in ports]}
        self.spec = {"name": "demo", "cpus": 2, "memory_mb": 2048, "services": [service]}
        with open(os.path.join(self.box, "box.json"), "w") as f:
            json.dump({"name": "demo", "cpus": 2, "memory_mb": 2048, "services": [service]}, f)
        self.control = self.listen("1024")
        self.tunnel = self.listen("1025")
        self.engine = None

    def listen(self, name):
        s = socket.socket(socket.AF_UNIX)
        s.bind(os.path.join(self.dir, name))
        s.listen(256)
        s.settimeout(10)
        return s

    def start(self, binary):
        self.engine = subprocess.Popen([binary, self.box, self.dir], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

    def boot(self, binary):
        self.start(binary)
        self.conn, _ = self.control.accept()
        self.conn.settimeout(25)
        self.lines = self.conn.makefile("r")
        return json.loads(self.lines.readline())

    def say(self, event, service="db", value=0, text=""):
        self.conn.sendall((json.dumps({"event": event, "service": service, "value": value, "text": text}) + "\n").encode())

    def ask(self, what="status"):
        s = socket.socket(socket.AF_UNIX)
        s.settimeout(25)
        s.connect(os.path.join(self.box, "engine.sock"))
        s.sendall((what + "\n").encode())
        data = s.makefile("r").readline()
        s.close()
        return json.loads(data)

    def until(self, check):
        for _ in range(200):
            try:
                status = self.ask()
                if check(status):
                    return status
            except (OSError, ValueError):
                pass
            time.sleep(0.02)
        raise AssertionError("status never matched: %r" % self.ask())

    def log(self, name):
        with open(os.path.join(self.box, "logs", name), encoding="utf-8") as f:
            return f.read()

    def close(self):
        if self.engine and self.engine.poll() is None:
            self.engine.kill()
            self.engine.wait()
        shutil.rmtree(self.dir, ignore_errors=True)


def lifecycle(g, binary):
    order = g.boot(binary)
    assert order["version"] == 1 and order["now_ns"] > 0, order
    assert order["services"] == [{"name": "db", "device": "vdb", "env": ["A=1"], "memory_mb": 512, "command": [], "ports": [5432], "ready": ""}], order
    assert g.until(lambda s: s["status"] == "starting")["services"][0]["status"] == "starting"
    g.say("started")
    status = g.until(lambda s: s["status"] == "running")
    assert status["services"][0]["status"] == "running" and not status["services"][0]["ports"][0]["open"]
    g.say("ready", value=5432)
    g.until(lambda s: s["services"][0]["status"] == "ready")
    assert os.stat(os.path.join(g.box, "engine.sock")).st_mode & 0o777 == 0o600

    began = int(time.time() * 1000)
    g.say("log", text="héllo \u001b]0;x\u0007 日本\ttab")
    g.conn.sendall(b"junk\n")

    # Bytes both ways through the tunnel, and a half-close that is carried across.
    client = socket.create_connection(("127.0.0.1", 44000), 5)
    client.sendall(b"ping")
    client.shutdown(socket.SHUT_WR)
    inner, _ = g.tunnel.accept()
    inner.settimeout(5)
    got = b""
    while True:
        part = inner.recv(65536)
        if not part:
            break
        got += part
    assert got == bytes([0, 0, 0x38, 0x15]) + b"ping", got
    blob = os.urandom(3 << 20)
    sender = threading.Thread(target=lambda: (inner.sendall(blob), inner.shutdown(socket.SHUT_WR)))
    sender.start()
    back = b""
    while True:
        part = client.recv(65536)
        if not part:
            break
        back += part
    sender.join()
    assert back == blob
    client.close()
    inner.close()

    g.say("exited", value=137)
    status = g.until(lambda s: s["services"][0]["status"] == "exited")
    assert status["services"][0]["code"] == 137 and status["status"] == "running"

    final = {}
    stopper = threading.Thread(target=lambda: final.update(g.ask("stop")))
    stopper.start()
    assert json.loads(g.lines.readline()) == {"stop": True}
    g.say("stopped", service="")
    stopper.join()
    assert final["status"] == "stopping", final
    out, _ = g.engine.communicate(timeout=10)
    assert g.engine.returncode == 0, out
    assert "héllo ?]0;x? 日本\ttab\n" == g.log("db.log"), repr(g.log("db.log"))
    # When it was written is noted beside the log.
    inode, start, end, ms = map(int, g.log("db.log.times").split())
    assert inode == os.stat(os.path.join(g.box, "logs", "db.log")).st_ino and (start, end) == (0, os.path.getsize(os.path.join(g.box, "logs", "db.log")))
    assert began <= ms <= time.time() * 1000
    assert g.log("console.log").startswith("fake console: hello?]0;title?\n"), repr(g.log("console.log"))
    assert not os.path.exists(os.path.join(g.box, "engine.sock"))


def checked_then_cut(g, binary):
    g.spec["services"][0]["ready"] = "pg_isready"
    with open(os.path.join(g.box, "box.json"), "w") as f:
        json.dump(g.spec, f)
    assert g.boot(binary)["services"][0]["ready"] == "pg_isready"
    g.say("started")
    g.say("ready", value=5432)
    status = g.until(lambda s: s["services"][0]["ports"][0]["open"])
    assert status["services"][0]["status"] == "running", status
    g.say("healthy")
    g.until(lambda s: s["services"][0]["status"] == "ready")
    began = time.time()
    final = g.ask("cut")
    assert final["status"] == "stopping" and time.time() - began < 3, final
    out, _ = g.engine.communicate(timeout=10)
    assert g.engine.returncode == 0, out


def crowd(g, binary):
    g.boot(binary)
    g.say("started")
    g.say("ready", value=5432)
    g.until(lambda s: s["status"] == "running")
    held = [socket.create_connection(("127.0.0.1", p), 5) for p in [44010, 44011] * 75]
    g.tunnel.settimeout(2)
    inner = []
    try:
        while True:
            inner.append(g.tunnel.accept()[0])
    except socket.timeout:
        pass
    assert len(inner) == 100, len(inner)
    assert g.ask()["status"] == "running"
    for s in held:
        s.close()
    for s in inner:
        s.close()
    # Room again: the connections that waited get their turn.
    g.tunnel.accept()[0].close()


def two_engines(g, binary):
    g.boot(binary)
    second = subprocess.run([binary, g.box, g.dir], capture_output=True, text=True, timeout=10)
    assert second.returncode == 1 and "already running" in second.stderr, second.stderr
    assert g.ask()["status"] == "starting"


def port_taken(g, binary):
    for family, host in [(socket.AF_INET, "127.0.0.1"), (socket.AF_INET, "0.0.0.0"), (socket.AF_INET6, "::1")]:
        other = socket.socket(family)
        other.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        other.bind((host, 44030))
        other.listen()
        g.start(binary)
        out, _ = g.engine.communicate(timeout=10)
        other.close()
        assert g.engine.returncode == 1 and "port 44030 is already in use" in out, (host, out)


def box_failed(g, binary):
    g.boot(binary)
    g.say("failed", service="", text="no disk\u001b[2J")
    assert json.loads(g.lines.readline()) == {"stop": True}
    assert g.ask()["status"] == "failed"
    g.say("stopped", service="")
    out, _ = g.engine.communicate(timeout=10)
    assert g.engine.returncode == 1 and "error: no disk?[2J" in out, out


def vm_gone(g, binary):
    g.boot(binary)
    g.lines.close()
    g.conn.close()
    out, _ = g.engine.communicate(timeout=10)
    assert g.engine.returncode == 1 and "stopped unexpectedly" in out, out


def rotation(g, binary):
    g.boot(binary)
    line = "x" * 8000
    for _ in range(1500):
        g.say("log", text=line)
    g.say("started")
    g.until(lambda s: s["status"] == "running")
    new, old = (os.path.getsize(os.path.join(g.box, "logs", n)) for n in ["db.log", "db.log.1"])
    assert old <= 10 << 20 and new <= 10 << 20 and old + new == 1500 * 8001, (old, new)


def guest_hangs(g, binary):
    g.boot(binary)
    began = time.time()
    final = g.ask("stop")
    assert final["status"] == "stopping" and "power was cut" in final["error"] and 19 < time.time() - began < 24, time.time() - began
    out, _ = g.engine.communicate(timeout=10)
    assert "did not stop in time" in out, out


def stats(g, binary):
    g.boot(binary)
    # Nobody is asked while the box starts.
    assert g.ask("stats") == {"services": []}
    g.say("started")
    g.until(lambda s: s["status"] == "running")
    got = {}
    asker = threading.Thread(target=lambda: got.update(g.ask("stats")))
    asker.start()
    assert json.loads(g.lines.readline()) == {"stats": True}
    used = [{"name": "db", "cpu_ms": 12, "memory": 4096}, {"name": "nobody", "cpu_ms": 1, "memory": 1}]
    g.say("usage", service="", text=json.dumps(used))
    asker.join()
    assert got == {"services": used[:1]}, got


CASES = {lifecycle: [44000], crowd: [44010, 44011], two_engines: [44020], port_taken: [44030],
         box_failed: [44040], checked_then_cut: [44080], stats: [44090], vm_gone: [44050], rotation: [44060], guest_hangs: [44070]}


def main():
    build = tempfile.mkdtemp(prefix="pulo-eng-build.", dir="/tmp")
    binary = os.path.join(build, "fake_engine")
    guests = []
    failed = []

    def cleanup(*_):
        for g in guests:
            g.close()
        shutil.rmtree(build, ignore_errors=True)

    def timed_out(*_):
        print("FAIL  timed out")
        cleanup()
        os._exit(1)

    signal.signal(signal.SIGTERM, timed_out)
    signal.signal(signal.SIGINT, timed_out)
    try:
        subprocess.run(["blood", "build", "engine.fake.main", "-o", binary], cwd=ROOT, check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=300)
        signal.signal(signal.SIGALRM, timed_out)
        signal.alarm(40)

        def run(case, g):
            try:
                case(g, binary)
                print("ok   ", case.__name__, flush=True)
            except Exception as e:
                failed.append(case.__name__)
                print("FAIL ", case.__name__, repr(e), flush=True)
            finally:
                g.close()

        threads = []
        for case, ports in CASES.items():
            guests.append(Guest(case.__name__, ports))
            threads.append(threading.Thread(target=run, args=(case, guests[-1]), daemon=True))
            threads[-1].start()
        for t in threads:
            t.join()
    finally:
        cleanup()
    sys.exit(1 if failed else 0)


main()
