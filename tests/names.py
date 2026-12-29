#!/usr/bin/env python3
"""Named URLs, for real: an island of two small apps (one on IPv6 only) behind the local proxy.

Build first: tools/build.sh. Uses ports 51000-51999. PULO_BIN names another binary."""
import base64
import concurrent.futures
import hashlib
import http.client
import json
import os
import shutil
import signal
import socket
import subprocess
import tempfile
import threading
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
PULO = os.path.abspath(os.environ.get("PULO_BIN", os.path.join(ROOT, "dist", "pulo")))
PROXY = 51700
HOME = os.path.realpath(tempfile.mkdtemp(prefix="pulo-n.", dir="/tmp"))
REPO = os.path.join(HOME, "shop")
ENV = dict(os.environ, PULO_HOME=HOME, PULO_FIRST_PORT="51000", PULO_PROXY_PORT=str(PROXY))
ENV.setdefault("PULO_LIB", os.path.join(ROOT, "dist", "lib"))
WEB = "web.agent-1.shop.localhost:%d" % PROXY
SIX = "six.agent-1.shop.localhost:%d" % PROXY

# Also given to the app, so both ends speak the same WebSocket frames.
FRAMES = r'''
import os, struct

def send(opcode, payload, mask=False):
    head, size, bit = bytes([0x80 | opcode]), len(payload), 0x80 if mask else 0
    if size < 126:
        head += bytes([bit | size])
    elif size < 65536:
        head += bytes([bit | 126]) + struct.pack(">H", size)
    else:
        head += bytes([bit | 127]) + struct.pack(">Q", size)
    if not mask:
        return head + payload
    key = os.urandom(4)
    return head + key + bytes(b ^ key[i % 4] for i, b in enumerate(payload))

def receive(stream):
    head = stream.read(2)
    if len(head) < 2:
        return None
    size = head[1] & 127
    if size == 126:
        size = struct.unpack(">H", stream.read(2))[0]
    elif size == 127:
        size = struct.unpack(">Q", stream.read(8))[0]
    key = stream.read(4) if head[1] & 128 else None
    payload = stream.read(size)
    if key:
        payload = bytes(b ^ key[i % 4] for i, b in enumerate(payload))
    return head[0] & 15, payload
'''
exec(FRAMES)

APP = FRAMES + r'''
import base64, hashlib, json, socket, sys, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os

class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def reply(self, body):
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        with open("seen.txt", "a") as f:
            f.write(self.path + "\n")
        if self.headers.get("Upgrade") == "websocket":
            key = self.headers["Sec-WebSocket-Key"] + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
            self.send_response(101)
            self.send_header("Upgrade", "websocket")
            self.send_header("Connection", "Upgrade")
            self.send_header("Sec-WebSocket-Accept", base64.b64encode(hashlib.sha1(key.encode()).digest()).decode())
            self.end_headers()
            while True:
                frame = receive(self.rfile)
                if frame is None:
                    break
                opcode, payload = frame
                self.wfile.write(send(opcode, payload))
                self.wfile.flush()
                if opcode == 8:
                    break
            self.close_connection = True
        elif self.path == "/sse":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(b"data: one\n\n")
            self.wfile.flush()
            time.sleep(1.5)
            self.wfile.write(b"data: two\n\n")
        elif self.path == "/big":
            self.reply(b"x" * 30_000_000)
        else:
            self.reply(json.dumps(dict(self.headers)).encode())

    def do_POST(self):
        h, n = hashlib.sha256(), 0
        if self.headers.get("Transfer-Encoding") == "chunked":
            while True:
                size = int(self.rfile.readline().split(b";")[0], 16)
                part = self.rfile.read(size)
                self.rfile.readline()
                if not size:
                    break
                h.update(part)
                n += size
        else:
            left = int(self.headers["Content-Length"])
            while left:
                part = self.rfile.read(min(left, 65536))
                if not part:
                    break
                h.update(part)
                left -= len(part)
                n += len(part)
        self.reply(("%d %s" % (n, h.hexdigest())).encode())

six = sys.argv[1:] == ["six"]
class Server(ThreadingHTTPServer):
    address_family = socket.AF_INET6 if six else socket.AF_INET
Server(("::1" if six else "127.0.0.1", int(os.environ["PORT"])), Handler).serve_forever()
'''
MANIFEST = """version: 1
name: shop
apps:
  web:
    run: python3 -u app.py
  six:
    run: python3 -u app.py six
"""


def pulo(*args, code=0, env=ENV):
    done = subprocess.run([PULO, *args], env=env, cwd=REPO, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=40)
    assert done.returncode == code, "pulo %s: exit %d, wanted %d\n%s%s" % (
        " ".join(args), done.returncode, code, done.stdout, done.stderr)
    return done.stdout


def git(*args):
    subprocess.run(["git", "-C", REPO, "-c", "user.name=t", "-c", "user.email=t@localhost", *args], check=True, capture_output=True, timeout=10)


def get(host, path="/", headers=None, body=None, method="GET", chunked=False):
    conn = http.client.HTTPConnection("127.0.0.1", PROXY, timeout=20)
    try:
        conn.request(method, path, body=body, headers=dict({"Host": host}, **(headers or {})), encode_chunked=chunked)
        response = conn.getresponse()
        assert response.getheader("Connection") in ("close", "Upgrade"), response.getheaders()
        return response.status, response.read()
    finally:
        conn.close()


def until(what, test, seconds=10):
    end = time.time() + seconds
    while not test():
        assert time.time() < end, "never: " + what
        time.sleep(0.05)


def open_port(port):
    try:
        socket.create_connection(("127.0.0.1", port), 1).close()
        return True
    except OSError:
        return False


def proxies():
    said = subprocess.run(["pgrep", "-f", PULO + " daemon proxy"], capture_output=True, text=True).stdout.split()
    return [int(p) for p in said if HOME in subprocess.run(["lsof", "-p", p, "-Fn"], capture_output=True, text=True).stdout]


def raw(data, stop=None):
    s = socket.create_connection(("127.0.0.1", PROXY), 10)
    s.sendall(data)
    out = b""
    while stop is None or stop not in out:
        part = s.recv(65536)
        if not part:
            break
        out += part
    return s, out


def websocket():
    key = base64.b64encode(os.urandom(16))
    s, out = raw(b"GET /ws HTTP/1.1\r\nHost: %s\r\nConnection: Upgrade\r\nUpgrade: websocket\r\n"
                 b"Sec-WebSocket-Version: 13\r\nSec-WebSocket-Key: %s\r\n\r\n" % (WEB.encode(), key), stop=b"\r\n\r\n")
    assert out.startswith(b"HTTP/1.1 101") and b"Sec-WebSocket-Accept" in out, out
    stream = s.makefile("rb")
    for payload in (b"hello", os.urandom(1_000_000)):
        s.sendall(send(2, payload, mask=True))
        assert receive(stream) == (2, payload)
    s.sendall(send(8, b"", mask=True))
    assert receive(stream) == (8, b"") and stream.read() == b""
    s.close()


def serving():
    until("the proxy", lambda: open_port(PROXY))
    until("name_url", lambda: info()["apps"][0]["name_url"] != "")


def info():
    return json.loads(pulo("show", "agent-1", "--json"))


def check():
    web = info()["apps"][0]
    assert web["name_url"] == "http://" + WEB, web
    assert "http://" + WEB in pulo("ls") and "http://" + WEB in pulo("show", "agent-1") and web["url"] in pulo("show", "agent-1")
    assert "localhost:%d" % PROXY not in pulo("env", "agent-1")

    status, body = get(WEB, "/h", {"X-Forwarded-For": "6.6.6.6", "Forwarded": "for=evil", "X-Real-IP": "6.6.6.6"})
    seen = json.loads(body)
    assert status == 200 and seen["Host"] == WEB and seen["X-Forwarded-For"] == "127.0.0.1", seen
    assert seen["X-Forwarded-Host"] == WEB and seen["X-Forwarded-Proto"] == "http" and "Forwarded" not in seen and "X-Real-IP" not in seen, seen
    assert get(SIX, "/h")[0] == 200
    assert subprocess.run(["curl", "-sf", "--noproxy", "*", "http://%s/h" % WEB], capture_output=True, timeout=10).returncode == 0

    for host in ["evil.example:%d" % PROXY, "localhost:%d" % PROXY, "127.0.0.1:%d" % PROXY, "web.nobody.shop.localhost",
                 "nope.agent-1.shop.localhost", "web.agent-1.shop.localhost.evil.example"]:
        status, body = get(host)
        assert status == 404 and b"doesn't know" in body, (host, status, body)

    s, out = raw(b"GET /sse HTTP/1.1\r\nHost: %s\r\n\r\n" % WEB.encode(), stop=b"data: one")
    began = time.time()
    while b"data: two" not in out:
        out += s.recv(100)
    assert time.time() - began > 1, "the first event was held back"
    s.close()

    data = os.urandom(1_000_000) * 100
    want = ("%d %s" % (len(data), hashlib.sha256(data).hexdigest())).encode()
    assert get(WEB, "/up", body=data, method="POST") == (200, want)
    pieces = (data[i:i + 70_000] for i in range(0, 3_000_000, 70_000))
    status, body = get(WEB, "/up", body=pieces, method="POST", chunked=True, headers={"Transfer-Encoding": "chunked"})
    assert status == 200 and body.startswith(b"3010000 "), (status, body)
    with open(HOME + "/blob", "wb") as f:
        f.write(data[:5_000_000])
    said = subprocess.run(["curl", "-s", "--noproxy", "*", "-H", "Expect: 100-continue", "--data-binary", "@" + HOME + "/blob",
                           "http://%s/up" % WEB], capture_output=True, timeout=20).stdout
    assert said.startswith(b"5000000 "), said
    assert len(get(WEB, "/big")[1]) == 30_000_000

    websocket()
    # Fifty connections open at the same time, then all ask.
    with concurrent.futures.ThreadPoolExecutor(50) as pool:
        barrier = threading.Barrier(50)

        def one(i):
            conn = socket.create_connection(("127.0.0.1", PROXY), 20)
            barrier.wait(10)
            conn.sendall(b"GET /n%d HTTP/1.1\r\nHost: %s\r\n\r\n" % (i, WEB.encode()))
            out = b""
            while True:
                part = conn.recv(65536)
                if not part:
                    break
                out += part
            conn.close()
            return out.startswith(b"HTTP/1.1 200") and b'"Host"' in out

        assert all(pool.map(one, range(50)))

    # A second request on the same connection never reaches the app.
    open(REPO_W + "/seen.txt", "w").close()
    s, out = raw(b"GET /first HTTP/1.1\r\nHost: %s\r\n\r\nGET /second HTTP/1.1\r\nHost: evil\r\n\r\n" % WEB.encode())
    assert out.count(b"HTTP/1.1 ") == 1 and open(REPO_W + "/seen.txt").read() == "/first\n", out

    # The app is down, then the island stopped.
    for p in info()["apps"]:
        if p["name"] == "six":
            said = subprocess.run(["lsof", "-nP", "-t", "-iTCP:%d" % p["port"], "-sTCP:LISTEN"], capture_output=True, text=True).stdout
            os.kill(int(said.split()[0]), signal.SIGKILL)
    until("six down", lambda: get(SIX)[0] == 503)
    assert b"pulo logs agent-1 six" in get(SIX)[1]
    pulo("stop", "agent-1")
    status, body = get(WEB)
    assert status == 503 and b"pulo start agent-1" in body, (status, body)
    pulo("start", "agent-1")
    assert get(WEB)[0] == 200


def lifecycle():
    assert len(proxies()) == 1, proxies()
    pulo("daemon", "stop")
    assert not proxies() and not open_port(PROXY), "the proxy outlived the daemon"

    pulo("daemon", "start")
    serving()
    status = json.loads(pulo("daemon", "status", "--json"))
    os.kill(status["pid"], signal.SIGKILL)
    until("the proxy goes with a killed daemon", lambda: not proxies() and not open_port(PROXY))
    pulo("daemon", "start")
    serving()
    # One that dies by itself is started again.
    os.kill(proxies()[0], signal.SIGKILL)
    until("the proxy gone", lambda: not open_port(PROXY))
    serving()

    pulo("daemon", "stop")
    holder = socket.socket()
    holder.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    holder.bind(("127.0.0.1", PROXY))
    holder.listen()
    try:
        pulo("daemon", "start")
        web = info()["apps"][0]
        assert web["name_url"] == "" and web["url"].startswith("http://localhost:"), web
        assert web["url"] in pulo("ls")
        said = pulo("doctor", code=1)
        assert "port %d is held by" % PROXY in said and "(pid %d)" % os.getpid() in said, said
    finally:
        holder.close()
    serving()


try:
    os.mkdir(REPO)
    open(REPO + "/app.py", "w").write(APP)
    open(REPO + "/pulo.yaml", "w").write(MANIFEST)
    subprocess.run(["git", "init", "-q", "-b", "main", REPO], check=True, timeout=10)
    git("add", ".")
    git("commit", "-qm", "shop")
    pulo("trust", "--yes")
    pulo("new", "agent-1")
    REPO_W = pulo("path", "agent-1").strip()
    serving()
    check()
    lifecycle()
    print("ok")
finally:
    subprocess.run([PULO, "rm", "agent-1", "--force", "--yes"], env=ENV, cwd=REPO, capture_output=True, timeout=40)
    subprocess.run([PULO, "daemon", "stop"], env=ENV, cwd=REPO, capture_output=True, timeout=20)
    shutil.rmtree(HOME, ignore_errors=True)
