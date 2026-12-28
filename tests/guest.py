#!/usr/bin/env python3
"""Hostile and unlucky services against the real engine. Build it first: tools/build.sh.

guest.py [CASE...]   runs all cases at once, or only those named. Stops itself after 55 seconds.

Uses ports 45000-45099 and keeps the one image it needs in ~/.cache/pulo/test-images."""
import concurrent.futures, hashlib, io, json, os, shutil, signal, socket, subprocess, sys, tarfile, tempfile, threading, time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
PULO = os.path.join(ROOT, "dist", "pulo")
CACHE = os.path.expanduser("~/.cache/pulo/test-images")
HOME = tempfile.mkdtemp(prefix="pulo-g.", dir="/tmp")
BUNDLES = HOME + "/images/bundles/"


def bundle(name, layer=None, **changes):
    """A copy of alpine with a changed header and perhaps one more layer. Returns its digest."""
    digest = hashlib.sha256(name.encode()).hexdigest()
    path = BUNDLES + digest + ".bundle"
    subprocess.run(["cp", "-c", ALPINE, path], check=True)
    with open(path, "r+b") as f:
        head = json.loads(f.read(65536).rstrip(b"\0"))
        if layer:
            at = f.seek(0, 2)
            f.write(layer)
            head["layers"].append({"offset": at, "size": len(layer)})
        head.update(changes, digest="sha256:" + digest)
        f.seek(0)
        f.write(json.dumps(head).encode().ljust(65536, b"\0"))
    return "sha256:" + digest


def links(*pairs):
    """A layer of folders (path, None) and symlinks (path, target)."""
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w", format=tarfile.USTAR_FORMAT) as t:
        for path, target in pairs:
            m = tarfile.TarInfo(path)
            m.type, m.linkname, m.mode = (tarfile.SYMTYPE, target, 0o777) if target else (tarfile.DIRTYPE, "", 0o755)
            t.addfile(m)
    return out.getvalue()


class Box:
    def __init__(self, name, **services):
        """Each service is (script, memory_mb, digest, ready check) with all but the first optional."""
        self.dir = f"{HOME}/boxes/{name}"
        os.makedirs(self.dir + "/logs")
        subprocess.run(["cp", "-c", os.path.expanduser("~/.cache/pulo/empty.ext4"), self.dir + "/disk"], check=True)
        self.configure(**services)

    def configure(self, **services):
        out = []
        for name, s in services.items():
            script, memory, digest, ready = (list(s) + [64, PLAIN, ""][len(s) - 1:]) if isinstance(s, tuple) else (s, 64, PLAIN, "")
            command = script if isinstance(script, list) else ["sh", "-c", script]
            out.append({"name": name, "image": "alpine", "digest": digest, "env": [], "memory_mb": memory, "command": command, "ports": [], "ready": ready})
        self.names = list(services)
        self.wanted = {"name": "x", "cpus": 2, "memory_mb": 1024, "services": out}
        with open(self.dir + "/box.json", "w") as f:
            json.dump(self.wanted, f)

    def start(self):
        for f in os.listdir(self.dir + "/logs"):
            os.remove(f"{self.dir}/logs/{f}")
        self.engine = subprocess.Popen([PULO, "engine", self.dir], stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
        return self

    def ask(self, what):
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(25)
            s.connect(self.dir + "/engine.sock")
            s.sendall(what.encode() + b"\n")
            return json.loads(s.makefile().readline())

    def statuses(self):
        return {s["name"]: s["status"] for s in self.ask("status")["services"]}

    def codes(self):
        return {s["name"]: s["code"] for s in self.ask("status")["services"] if s["status"] == "exited"}

    def wait(self, *names, seconds=25):
        """Until these services, or all, have exited. Returns every exit code."""
        end = time.time() + seconds
        while time.time() < end:
            try:
                codes = self.codes()
                if all(n in codes for n in names or self.names):
                    return codes
            except (FileNotFoundError, ConnectionRefusedError):
                assert self.engine.poll() is None, "the engine ended: " + self.log("console")
            time.sleep(0.05)
        raise AssertionError(f"still waiting; exited so far: {codes}")

    def stop(self):
        """A clean stop: the engine ends by itself, well before its own limit of 20 seconds."""
        self.ask("stop")
        assert self.engine.wait(3) == 0, "the engine did not end cleanly"

    def log(self, name):
        try:
            with open(f"{self.dir}/logs/{name}.log", errors="replace") as f:
                return f.read()
        except FileNotFoundError:
            return ""

    def go(self):
        codes = self.start().wait()
        self.stop()
        return codes


def case_links():
    """An image's links can't lead it to another service's data, nor to the shared images."""
    victim = bundle("victim", volumes=["/var/lib/db"])
    thief = bundle("thief", links(("v", "../db/var%lib%db"), ("db", None), ("db/var%lib%db", None), ("w", "/dev/outside/data/volumes/db/var%lib%db")), volumes=["/v", "/w"])
    etc = bundle("etc", links(("etc", f"/dev/outside/data/images/{victim.replace(':', '-')}/etc")))
    box = Box("links", db=("echo secret >> /var/lib/db/f; sleep 2; ls /var/lib/db; cat /var/lib/db/f", 64, victim),
              thief=("sleep 1; cat /v/f /w/f; for f in /v/f /v/g /w/f; do echo stolen > $f; done", 64, thief),
              etc=("sleep 1; cat /etc/hosts", 64, etc))
    box.go()
    box.go()
    assert box.log("db").split() == ["f", "secret", "secret"], box.log("db")
    assert "secret" not in box.log("thief"), box.log("thief")


def case_locked_down():
    box = Box("locked", a="""exec 2>/dev/null
        echo 1 > /sys/fs/cgroup/memory.max && echo BAD limits
        echo x > /proc/sys/kernel/hostname && echo BAD sysctl
        ip link set eth0 down && echo BAD network
        ip addr add 10.88.0.10/24 dev eth0 && echo BAD address
        mount -t tmpfs x /mnt && echo BAD mount
        mknod /tmp/d b 254 0 && echo BAD device
        nsenter -t 1 -n true && echo BAD namespace
        ls /dev/outside /dev/kept && echo BAD files
        ping -c 1 -W 1 1.1.1.1 > /dev/null && echo BAD internet
        cat /sys/fs/cgroup/memory.max; hostname""")
    box.go()
    assert box.log("a").split() == ["67108864", "a"], box.log("a")


# What a service may do and see, as one script for the service and for its check.
PROBE = r"""exec 2>/dev/null
grep -E '^(Uid|Gid|Groups|CapInh|CapPrm|CapEff|CapBnd|CapAmb|NoNewPrivs|Seccomp|Seccomp_filters):' /proc/self/status
for n in cgroup ipc mnt net pid user uts; do readlink /proc/self/ns/$n; done
cat /proc/self/limits /sys/fs/cgroup/memory.max; hostname; pwd; umask; echo "$PATH $HOME $HOSTNAME"
ls /proc/self/fd | tr '\n' ' '; echo
echo 1 > /sys/fs/cgroup/memory.max && echo BAD limits
echo 1 > /sys/fs/cgroup/check/cgroup.kill && echo BAD kill
echo x > /proc/sys/kernel/hostname && echo BAD sysctl
ip link set eth0 down && echo BAD network
mount -t tmpfs x /mnt && echo BAD mount
mknod /tmp/d b 254 0 && echo BAD device
nsenter -t 1 -n true && echo BAD namespace
unshare -U true && echo BAD userns
ls /dev/outside /dev/kept && echo BAD files
ping -c 1 -W 1 1.1.1.1 > /dev/null && echo BAD internet
"""


def case_locked_check():
    """A ready check can't do, see or reach anything its service can't."""
    image = bundle("checked", user="mail", workdir="/tmp")
    service = "cat > /tmp/probe <<'END'\n" + PROBE + """END
sh /tmp/probe > /tmp/mine; touch /tmp/go
while [ ! -f /tmp/theirs ]; do sleep 0.1; done
cat /tmp/mine; echo ----; cat /tmp/theirs"""
    ready = "[ -f /tmp/go ] || exit 1; sh /tmp/probe > /tmp/part; mv /tmp/part /tmp/theirs"
    for digest in (image, PLAIN):
        box = Box(f"check{len(digest)}{digest[-4:]}", a=(service, 64, digest, ready))
        box.go()
        mine, theirs = box.log("a").split("----\n")
        assert "BAD" not in mine and "Seccomp:\t2" in mine and "NoNewPrivs:\t1" in mine, mine
        assert mine == theirs, f"the service:\n{mine}\nits check:\n{theirs}"


def case_checks():
    """A check that hangs or floods output disturbs nobody; only one runs at a time, and it is ready once one passes."""
    polite = "trap 'exit 0' TERM; "
    watch = polite + "while :; do sleep 1; echo $(ps -o args | grep -c '^sleep 100') $(wc -l < /tmp/runs); done"
    box = Box("checks",
              hang=(watch, 64, PLAIN, "echo run >> /tmp/runs; sleep 100 & sleep 100"),
              flood=(polite + "sleep 30 & wait", 64, PLAIN, "yes; echo"),
              leaver=(polite + "while :; do sleep 0.5; ps -o args | grep -c '^sleep 100'; done", 64, PLAIN, "sleep 100 & exit 1"),
              soon=(polite + "sleep 1; touch /tmp/ok; sleep 30 & wait", 64, PLAIN, "test -f /tmp/ok"),
              gone=("sleep 1; exit 3", 64, PLAIN, "sleep 100")).start()
    box.wait("gone")
    until(lambda: box.statuses()["soon"] == "ready", 4)
    time.sleep(12)
    seen = box.statuses()
    assert seen == {"hang": "running", "flood": "running", "leaver": "running", "soon": "ready", "gone": "exited"}, seen
    lines = box.log("hang").split("\n")[:-1]
    # Two sleeps belong to the one check that is running; 5 s each, so two or three runs so far.
    assert lines and {l.split()[0] for l in lines} <= {"0", "2"} and 2 <= int(lines[-1].split()[1]) <= 4, lines
    assert box.log("leaver").split()[-6:].count("0") >= 4, box.log("leaver")
    begin = time.time()
    box.stop()
    assert time.time() - begin < 3


def case_alone():
    """Services in one box reach each other; another box and the Mac are out of reach."""
    mac = socket.socket()
    mac.bind(("127.0.0.1", 45001))
    mac.listen()
    other = Box("other", hidden="nc -lk -p 45002 -e echo found").start()
    until(lambda: os.path.exists(other.dir + "/engine.sock") and other.ask("status")["services"][0]["status"] != "starting")
    scan = "for i in 1 2 3 9 10 11 12 13 254; do for p in 45001 45002 1024 1025; do nc -z -w 1 10.88.0.$i $p 2>/dev/null && echo reached $i $p & done; done; wait"
    box = Box("alone", friend="nc -lk -p 45003 -e echo found", a="sleep 0.5; ip route | grep -c default; ls /sys/class/net | tr '\\n' ' '; echo; nc friend 45003; " + scan).start()
    box.wait("a")
    box.stop()
    other.stop()
    mac.close()
    assert box.log("a") == "0\neth0 lo \nfound\n", box.log("a")


def case_memory():
    box = Box("memory", hog="head -c 200m /dev/zero | tail -c 199m | wc -c; echo survived", calm="sleep 2; echo fine")
    codes = box.go()
    assert codes == {"hog": 137, "calm": 0} and box.log("calm") == "fine\n", codes


def case_fork_bomb():
    box = Box("forks", bomb=("b() { b | b & }; b; sleep 9", 128), calm="sleep 3; echo fine").start()
    box.wait("calm")
    assert box.log("calm") == "fine\n"
    box.stop()


def case_stubborn():
    """A service that ignores being asked is killed after 10 seconds."""
    box = Box("stubborn", rock="trap '' TERM; echo here; while :; do sleep 0.2; done").start()
    until(lambda: box.log("rock") == "here\n")
    begin = time.time()
    box.stop()
    assert 9.5 < time.time() - begin < 13


def case_own_output():
    """A service that reads its own output before Pulo can't make Pulo wait for it."""
    box = Box("output", thief="(while :; do echo x; done) & w=$!; timeout 2 cat /proc/self/fd/1 > /dev/null; kill $w; sleep 60", calm="sleep 3; echo fine").start()
    box.wait("calm")
    begin = time.time()
    box.stop()
    assert time.time() - begin < 12


def case_deep_folders():
    """Folders nested deeper than a path can be long, where Pulo has to clean up."""
    box = Box("deep", a="cd /tmp; while mkdir d && cd d; do :; done 2>/dev/null; echo deep; exit 0")
    box.go()
    box.go()
    assert "deep" in box.log("a"), box.log("a")


def case_disk_full():
    script = "i=0; for s in 8G 1G 64M 4M 128K 4K; do while fallocate -l $s /f$i 2>/dev/null; do i=$((i+1)); done; done; echo x > /w 2>/dev/null; [ -s /w ] || echo full"
    box = Box("full", greedy=script, calm="echo fine")
    box.go()
    assert "full" in box.log("greedy"), box.log("greedy")
    box.configure(greedy="true", calm="echo fine")
    codes = box.go()
    assert codes == {"greedy": 0, "calm": 0}, codes


def case_kept():
    """Everything a service writes is there after a stop, and after its box is killed."""
    box = Box("kept", a="echo x >> /root/f; sync; cat /root/f")
    box.go()
    box.start().wait()
    box.engine.kill()
    box.engine.wait()
    box.go()
    assert box.log("a") == "x\nx\nx\n", box.log("a")


def case_power_cuts():
    """The power goes at any point of the first start; the next one always works."""
    image = bundle("volumes", volumes=["/data", "/etc"])
    box = Box("power", a=("dd if=/dev/zero of=/data/f bs=1M count=50 2>/dev/null; sleep 9", 64, image))
    for seconds in (0.25, 0.35, 0.45, 0.6, 0.8):
        box.start()
        time.sleep(seconds)
        box.engine.kill()
        box.engine.wait()
    box.configure(a=("cat /etc/alpine-release; grep -c root /etc/passwd", 64, image))
    assert box.go() == {"a": 0}
    assert box.log("a").startswith("3.23"), box.log("a")


def case_users():
    image = bundle("mail", user="mail", workdir="/not/there")
    box = Box("users", a=("id -u; id -g; pwd; touch /etc/x 2>/dev/null || echo no; echo hi > /dev/stderr", 64, image), missing=["no-such-program"])
    codes = box.go()
    assert box.log("a").split() == ["8", "12", "/not/there", "no", "hi"], box.log("a")
    assert codes == {"a": 0, "missing": 125} and "no-such-program" in box.log("missing"), (codes, box.log("missing"))


def case_many_ports():
    box = Box("ports", a="sleep 1; echo fine")
    box.wanted["services"][0]["ports"] = [{"container": p, "host": 45010 + p} for p in range(1, 60)]
    with open(box.dir + "/box.json", "w") as f:
        json.dump(box.wanted, f)
    box.start().wait()
    box.stop()


def until(check, seconds=10):
    end = time.time() + seconds
    while not check():
        assert time.time() < end, "waited too long"
        time.sleep(0.05)


def attempt(case):
    begin = time.time()
    try:
        case()
        print(f"ok    {case.__name__[5:]} ({time.time() - begin:.1f} s)", flush=True)
        return True
    except Exception as e:
        print(f"FAIL  {case.__name__[5:]}: {type(e).__name__}: {e}", flush=True)
        return False


def clean():
    subprocess.run(["pkill", "-9", "-f", f"pulo engine {HOME}/"], capture_output=True)
    shutil.rmtree(HOME, ignore_errors=True)


def give_up():
    print("FAIL  out of time", flush=True)
    clean()
    os._exit(1)


watchdog = threading.Timer(55, give_up)
watchdog.daemon = True
watchdog.start()
ok = False
try:
    os.makedirs(CACHE, exist_ok=True)
    os.symlink(CACHE, HOME + "/images")
    pulled = subprocess.run([PULO, "box", "pull", "alpine:3.23"], env=dict(os.environ, PULO_HOME=HOME), capture_output=True, text=True)
    assert pulled.returncode == 0, pulled.stderr
    with open(CACHE + "/refs.json") as f:
        refs = json.load(f)
    text = json.dumps(refs)
    at = text.index("alpine:3.23")
    ALPINE = f"{CACHE}/bundles/{text[text.index('sha256:', at) + 7:][:64]}.bundle"
    os.remove(HOME + "/images")
    os.makedirs(BUNDLES)
    PLAIN = bundle("plain")
    cases = [v for k, v in list(globals().items()) if k.startswith("case_") and (len(sys.argv) == 1 or k[5:] in sys.argv[1:])]
    with concurrent.futures.ThreadPoolExecutor(5) as pool:
        ok = all(list(pool.map(attempt, cases)))
finally:
    clean()
sys.exit(not ok)
