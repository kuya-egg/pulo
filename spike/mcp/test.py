#!/usr/bin/env python3
"""Drives the real pulo_mcp binary over stdio against fake_daemon.py."""
import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
BINARY = os.environ.get("BINARY", "")  # built below unless given
MODERN = {"io.modelcontextprotocol/protocolVersion": "2026-07-28",
          "io.modelcontextprotocol/clientCapabilities": {}}


class Lines:
    """A process whose stdout lines can be awaited with a deadline."""

    def __init__(self, argv):
        self.proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.lines = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for line in self.proc.stdout:
            self.lines.put(line.decode().rstrip("\n"))
        self.lines.put(None)

    def line(self, timeout=3):
        return self.lines.get(timeout=timeout)

    def expect(self, wanted, timeout=3):
        deadline = time.monotonic() + timeout
        while True:
            got = self.line(max(0.01, deadline - time.monotonic()))
            assert got is not None, "process ended while waiting for " + wanted
            if got == wanted:
                return


class Server(Lines):
    def __init__(self, home, workspace="agent-1"):
        super().__init__([BINARY, home, workspace])
        self.ident = 0

    def send(self, message):
        self.proc.stdin.write((message if isinstance(message, str) else json.dumps(message)).encode() + b"\n")
        self.proc.stdin.flush()

    def receive(self, timeout=3):
        reply = json.loads(self.line(timeout))
        assert reply["jsonrpc"] == "2.0", reply
        return reply

    def request(self, method, params=None, timeout=3):
        self.ident += 1
        self.send({"jsonrpc": "2.0", "id": self.ident, "method": method, "params": params or {}})
        reply = self.receive(timeout)
        assert reply["id"] == self.ident, reply
        return reply

    def initialize(self):
        return self.request("initialize", {"protocolVersion": "2025-11-25", "capabilities": {},
                                           "clientInfo": {"name": "t", "version": "1"}})["result"]

    def call(self, tool, arguments=None, timeout=3):
        reply = self.request("tools/call", {"name": tool, "arguments": arguments or {}}, timeout)
        return reply["result"]

    def ok(self, tool, arguments=None):
        result = self.call(tool, arguments)
        assert not result.get("isError"), result
        return result["structuredContent"], result["content"][0]["text"]

    def error(self, tool, arguments=None, timeout=3):
        result = self.call(tool, arguments, timeout)
        assert result.get("isError"), result
        return result["content"][0]["text"]

    def finish(self):
        self.proc.stdin.close()
        assert self.proc.wait(timeout=2) == 0, self.proc.returncode
        assert self.line() is None
        assert self.proc.stderr.read() == b""


def daemon(home):
    fake = Lines([sys.executable, os.path.join(HERE, "fake_daemon.py"), home])
    fake.expect("listening", 5)
    return fake


def step(name):
    print("ok  %5.1fs  %s" % (time.monotonic() - START, name), flush=True)


def main(home, processes):
    def start(*args):
        server = Server(*args)
        processes.append(server)
        return server

    def fake():
        d = daemon(home)
        processes.append(d)
        return d

    d = fake()
    s = start(home)
    d.expect("present agent-1")
    step("presence registered at start-up")

    init = s.initialize()
    assert init["protocolVersion"] == "2025-11-25" and init["serverInfo"]["name"] == "pulo", init
    assert "tools" in init["capabilities"] and init["instructions"]
    s.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
    tools = s.request("tools/list")["result"]["tools"]
    assert [t["name"] for t in tools] == ["workspace_info", "ports", "run", "logs", "stop"]
    assert [t["annotations"]["readOnlyHint"] for t in tools] == [True, True, False, True, False]
    assert all(t["inputSchema"]["additionalProperties"] is False for t in tools)
    assert "$PORT" in tools[2]["description"] and "$$" not in tools[2]["description"]
    step("handshake era: initialize and tools/list")

    modern = s.request("tools/list", {"_meta": MODERN})["result"]
    assert modern["resultType"] == "complete" and len(modern["tools"]) == 5, modern
    called = s.request("tools/call", {"name": "ports", "arguments": {}, "_meta": MODERN})["result"]
    assert called["resultType"] == "complete" and called["structuredContent"]["ports"], called
    step("modern era: tools/list and tools/call with _meta")

    data, text = s.ok("workspace_info")
    assert data["dir"] == "/path" and data["processes"][0]["port"] == 41000, data
    assert "#1 running, pid 123, port 41000: npm run dev" in text, text
    data, text = s.ok("ports")
    assert [p["port"] for p in data["ports"]] == [3000, 5432], data
    assert "postgres (pid 13), no workspace, not started by Pulo" in text, text
    data, text = s.ok("run", {"command": 'echo "hi" $PORT'})
    assert data == {"id": 2, "command": 'echo "hi" $PORT', "pid": 123, "port": 41000, "status": "running"}, data
    assert "PORT=41000" in text and "#2" in text, text
    data, text = s.ok("logs", {"id": 1})
    assert data["lines"][0] == "asked for 100" and text.endswith('ready "on" 41000 é'), data
    assert s.ok("logs", {"id": 1, "lines": 500})[0]["lines"][0] == "asked for 500"
    data, text = s.ok("stop", {"id": 1})
    assert data["status"] == "stopping" and "stopping" in text, data
    step("every tool succeeds (ports answered chunked)")

    command = "echo " + "z" * 300_000
    assert s.ok("run", {"command": command})[0]["command"] == command
    assert s.ok("logs", {"id": 6})[0]["lines"] == ["y" * 6000] * 500
    step("a 300 kB request and a 3 MB answer arrive whole")

    message = s.error("logs", {"id": 9})
    assert "no such process" in message and "see workspace_info" in message, message
    assert "4 MiB" in s.error("logs", {"id": 5})
    step("daemon error and oversized response")

    for tool, arguments in [("logs", {}), ("logs", {"id": 1, "lines": 0}), ("logs", {"id": 1, "lines": 501}),
                            ("logs", {"id": "1"}), ("logs", {"id": -1}), ("run", {}), ("run", {"command": "  "}),
                            ("run", {"command": 7}), ("stop", {"id": 1, "force": True}), ("ports", {"port": 1})]:
        assert "Bad arguments" in s.error(tool, arguments), (tool, arguments)
    assert s.request("tools/call", {"name": "nope"})["error"]["code"] == -32602
    assert s.request("tools/call", {"name": "run", "arguments": [1]})["error"]["code"] == -32602
    s.send("this is not json")
    assert s.receive()["error"]["code"] == -32700
    step("bad arguments")

    s.proc.stdin.write(b"".join(json.dumps({"jsonrpc": "2.0", "id": i, "method": "ping"}).encode() + b"\n"
                                for i in (100, 101, 102)))
    s.proc.stdin.flush()
    assert [s.receive()["id"] for _ in range(3)] == [100, 101, 102]
    step("several requests in one write are all answered")

    d.proc.kill()
    d.proc.wait()
    message = s.error("workspace_info")
    assert "pulo daemon start" in message, message
    time.sleep(1)
    assert s.request("ping")["result"] == {}
    d = fake()
    d.expect("present agent-1", 3)
    s.ok("workspace_info")
    step("daemon down then back; re-registered while idle")

    d.proc.kill()
    d.proc.wait()
    d = fake()
    s.ok("ports")
    seen = []
    while not seen or not seen[-1].startswith("request"):
        seen.append(d.line())
    assert seen == ["present agent-1", "request GET /v1/ports"], seen
    step("re-registered before a tool call right after a restart")

    s.finish()
    d.expect("gone agent-1")
    step("stdin closing exits 0 and drops presence")

    s = start(home)
    d.expect("present agent-1")
    s.proc.kill()
    s.proc.wait()
    d.expect("gone agent-1")
    step("kill -9 drops presence")

    s = start(home, "refused")
    assert s.request("ping")["result"] == {}
    s.proc.stdin.close()
    assert s.proc.wait(timeout=2) == 0
    assert b"the daemon refused this agent: error no such workspace" in s.proc.stderr.read()
    step("a refused registration keeps the server serving")

    s = start(home)
    d.expect("present agent-1")
    s.initialize()
    s.send({"jsonrpc": "2.0", "id": 9, "method": "tools/call", "params": {"name": "ports"}})
    s.proc.stdin.close()
    assert s.receive()["result"]["structuredContent"]["ports"]
    assert s.proc.wait(timeout=2) == 0
    step("requests written just before stdin closes are answered")

    s = start(home)
    d.expect("present agent-1")
    s.initialize()
    began = time.monotonic()
    message = s.error("run", {"command": "hang"}, timeout=13)
    assert "10 seconds" in message and 9.5 < time.monotonic() - began < 11.5, message
    s.ok("workspace_info")
    s.finish()
    step("a daemon that never answers is given up after 10 s")

    broken = subprocess.run([BINARY, home], capture_output=True, timeout=2)
    assert broken.returncode == 2 and broken.stdout == b"", broken
    step("wrong usage exits 2 with nothing on stdout")


if __name__ == "__main__":
    START = time.monotonic()
    home = tempfile.mkdtemp(prefix="pmcp", dir="/tmp")
    processes = []
    try:
        if not BINARY:
            BINARY = os.path.join(home, "pulo_mcp")
            subprocess.run(["blood", "build", "pulo_mcp.main", "--release", "-o", BINARY], cwd=os.path.join(HERE, "../.."), check=True, stdout=subprocess.DEVNULL)
            START = time.monotonic()
        main(home, processes)
        print("PASS in %.1fs" % (time.monotonic() - START))
    finally:
        for p in processes:
            if p.proc.poll() is None:
                p.proc.kill()
        shutil.rmtree(home)
