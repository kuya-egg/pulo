#!/usr/bin/env python3
"""Throwaway fake Pulo daemon: fake_daemon.py HOME_DIR. Prints presence and request events."""
import json
import os
import re
import socket
import sys
import threading
import time

home = sys.argv[1]
lock = threading.Lock()


def say(*words):
    with lock:
        print(*words, flush=True)


def listen(name):
    path = os.path.join(home, name)
    if os.path.exists(path):
        os.unlink(path)
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.bind(path)
    os.chmod(path, 0o600)
    sock.listen(16)
    return sock


def presence(conn):
    stream = conn.makefile("rb")
    name = stream.readline().decode().rstrip("\n")
    if name == "refused":
        conn.sendall(b"error no such workspace\n")
        conn.close()
        return
    conn.sendall(b"ok\n")
    say("present", name)
    stream.read()
    say("gone", name)


PROGRAM = {"id": 1, "command": "npm run dev", "pid": 123, "port": 41000, "status": "running"}


def route(method, target, body):
    if method == "GET" and target == "/v1/ports":
        return 200, {"ports": [
            {"port": 3000, "address": "127.0.0.1", "pid": 12, "program": "node", "workspace": "agent-1", "managed": True},
            {"port": 5432, "address": "127.0.0.1", "pid": 13, "program": "postgres", "workspace": "", "managed": False},
        ]}
    if method == "GET" and target == "/v1/workspaces/agent-1":
        return 200, {"name": "agent-1", "dir": "/path", "agents": 1, "processes": [PROGRAM]}
    if method == "POST" and target == "/v1/workspaces/agent-1/run":
        command = json.loads(body)["command"]
        if command == "hang":
            time.sleep(20)
        return 201, dict(PROGRAM, id=2, command=command)
    log = re.fullmatch(r"/v1/workspaces/agent-1/processes/(\d+)/log\?lines=(\d+)", target)
    if method == "GET" and log:
        ident, lines = int(log[1]), int(log[2])
        if ident == 1:
            return 200, {"lines": ["asked for %d" % lines, 'ready "on" 41000 é']}
        if ident == 6:
            return 200, {"lines": ["y" * 6000] * 500}
        if ident == 5:
            return 200, {"lines": ["x" * (5 * 1024 * 1024)]}
    stop = re.fullmatch(r"/v1/workspaces/agent-1/processes/1/stop", target)
    if method == "POST" and stop:
        return 200, dict(PROGRAM, status="stopping")
    return 404, {"error": {"code": "not_found", "message": "no such process", "hint": "see workspace_info"}}


def request(conn):
    with conn:
        stream = conn.makefile("rb")
        method, target, _ = stream.readline().decode().split(" ")
        length = 0
        while (line := stream.readline()) not in (b"\r\n", b""):
            key, _, value = line.decode().partition(":")
            if key.lower() == "content-length":
                length = int(value)
        status, value = route(method, target, stream.read(length))
        say("request", method, target)
        data = json.dumps(value).encode()
        head = "HTTP/1.1 %d X\r\nContent-Type: application/json\r\n" % status
        try:
            if target == "/v1/ports":  # one route answers chunked, which HTTP/1.1 allows
                half = len(data) // 2
                conn.sendall((head + "Transfer-Encoding: chunked\r\n\r\n").encode())
                for part in (data[:half], data[half:]):
                    conn.sendall(b"%x\r\n%s\r\n" % (len(part), part))
                    time.sleep(0.02)
                conn.sendall(b"0\r\n\r\n")
            else:
                conn.sendall((head + "Content-Length: %d\r\n\r\n" % len(data)).encode() + data)
        except OSError:
            pass


def serve(sock, handler):
    while True:
        conn, _ = sock.accept()
        threading.Thread(target=handler, args=(conn,), daemon=True).start()


agents, api = listen("agents.sock"), listen("pulo.sock")
say("listening")
threading.Thread(target=serve, args=(agents, presence), daemon=True).start()
serve(api, request)
