#!/usr/bin/env python3
"""Popular images, straight from the registry: each starts, answers, stops, and starts again.
Build Pulo first: tools/build.sh.

images.py [NAME...]   all, or only those named. Stops itself after 55 seconds.

Three run at a time. Uses ports 46000-46999 and keeps images (4 GB) in ~/.cache/pulo/test-images.
Download them first, or the first run is out of time: images.py --pull"""
import concurrent.futures, json, os, shutil, socket, struct, subprocess, sys, tempfile, threading, time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
PULO = os.path.join(ROOT, "dist", "pulo")
CACHE = os.path.expanduser("~/.cache/pulo/test-images")
HOME = tempfile.mkdtemp(prefix="pulo-i.", dir="/tmp")


def http(path="/"):
    return f"GET {path} HTTP/1.0\r\nHost: localhost\r\n\r\n".encode()


def mongo_ping():
    body = b"\x10ping\0" + struct.pack("<i", 1) + b"\x02$db\0" + struct.pack("<i", 6) + b"admin\0"
    body = struct.pack("<i", len(body) + 5) + body + b"\0"
    return struct.pack("<iiii", 21 + len(body), 1, 0, 2013) + b"\0" * 5 + body


# name: image, arguments, port, what to send, what must come back
IMAGES = {
    "elastic": ("elasticsearch:9.2.0", ["-e", "discovery.type=single-node", "-e", "xpack.security.enabled=false", "-m", "1800m"], 9200, http(), b"You Know, for Search"),
    "mysql": ("mysql:8.4", ["-e", "MYSQL_ROOT_PASSWORD=trial"], 3306, b"", b"8.4"),
    "mariadb": ("mariadb:11.4", ["-e", "MARIADB_ROOT_PASSWORD=trial"], 3306, b"", b"MariaDB"),
    "rabbitmq": ("rabbitmq:4-management-alpine", [], 15672, http(), b"RabbitMQ"),
    "mongo": ("mongo:8.0", [], 27017, mongo_ping(), b"ok"),
    "nginx": ("nginx:alpine", [], 80, http(), b"Welcome to nginx"),
    "redis": ("redis:8-alpine", [], 6379, b"PING\r\n", b"PONG"),
    "nats": ("nats:2-alpine", [], 4222, b"", b"INFO"),
    "mailpit": ("axllent/mailpit:latest", [], 8025, http("/api/v1/info"), b"Version"),
}


def pulo(*args, first=46000):
    env = dict(os.environ, PULO_HOME=HOME, PULO_FIRST_PORT=str(first))
    done = subprocess.run([PULO, "box", *args], env=env, capture_output=True, text=True)
    assert done.returncode == 0, f"pulo {args[0]}: exit {done.returncode}\n{done.stdout[-600:]}{done.stderr[-1500:]}"
    return done.stdout


def answer(box, port, send, want):
    boxes = json.loads(pulo("ps", "--json"))["boxes"]
    ports = next(b for b in boxes if b["name"] == box)["services"][0]["ports"]
    host = next(p["host"] for p in ports if p["container"] == port)
    got, end = b"", time.time() + 25
    while time.time() < end:
        got = b""
        try:
            with socket.create_connection(("127.0.0.1", host), 3) as s:
                s.settimeout(3)
                s.sendall(send)
                while want not in got:
                    part = s.recv(4096)
                    if not part:
                        break
                    got += part
        except OSError:
            pass
        if want in got:
            return
        time.sleep(0.2)
    raise AssertionError(f"wrong answer: {got[:100]!r}\n{pulo('logs', box)[-1500:]}")


def attempt(name):
    image, args, port, send, want = IMAGES[name]
    try:
        begin = time.time()
        pulo("run", name, f"{name}={image}", *args)
        answer(name, port, send, want)
        first = time.time() - begin
        pulo("stop", name)
        begin = time.time()
        pulo("start", name)
        answer(name, port, send, want)
        print(f"ok    {name}: {first:.1f} s the first time, then {time.time() - begin:.1f} s", flush=True)
        pulo("rm", name)
        return True
    except Exception as e:
        print(f"FAIL  {name}: {e}", flush=True)
        return False


def clean():
    subprocess.run(["pkill", "-9", "-f", f"pulo engine {HOME}/"], capture_output=True)
    shutil.rmtree(HOME, ignore_errors=True)


def give_up():
    print("FAIL  out of time", flush=True)
    clean()
    os._exit(1)


ok = False
try:
    os.makedirs(CACHE, exist_ok=True)
    os.symlink(CACHE, HOME + "/images")
    with concurrent.futures.ThreadPoolExecutor(3) as pool:
        if sys.argv[1:] == ["--pull"]:
            list(pool.map(lambda i: print("have ", i[0], pulo("pull", i[0])[:0], flush=True), IMAGES.values()))
            ok = True
        else:
            watchdog = threading.Timer(55, give_up)
            watchdog.daemon = True
            watchdog.start()
            ok = all(list(pool.map(attempt, sys.argv[1:] or list(IMAGES))))
finally:
    clean()
sys.exit(not ok)
