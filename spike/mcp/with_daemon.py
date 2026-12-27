#!/usr/bin/env python3
"""M0 check 9: an agent's tools working against the real daemon, over the real MCP server.

with_daemon.py            the whole story, with this script as the agent
with_daemon.py --claude   the same, but Claude Code is the agent (uses your Claude account)
"""
import json, os, shutil, socket, subprocess, sys, tempfile, time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "../.."))
W = tempfile.mkdtemp(prefix="pulo-mcp.", dir="/tmp")
HOME, DIR = f"{W}/home", f"{W}/project"
SERVER = "exec python3 -m http.server $PORT --bind 127.0.0.1"


def listens(port):
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def until(what, check, seconds=10):
    end = time.time() + seconds
    while time.time() < end:
        if check():
            return
        time.sleep(0.03)
    sys.exit(f"FAIL: {what}")


def daemon(method, path, body=None):
    out = subprocess.run(["curl", "-sS", "-m", "5", "-X", method, "--unix-socket", f"{HOME}/pulo.sock", f"http://pulo{path}"] + (["-d", json.dumps(body)] if body else []), capture_output=True, text=True)
    return json.loads(out.stdout)


class Mcp:
    def __init__(self):
        self.p = subprocess.Popen([f"{W}/pulo_mcp", HOME, "agent-1"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
        self.n = 0
        self.ask("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}})
        self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")

    def ask(self, method, params):
        self.n += 1
        self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params}) + "\n")
        r = json.loads(self.p.stdout.readline())
        assert r["id"] == self.n and "result" in r, r
        return r["result"]

    def tool(self, name, **args):
        r = self.ask("tools/call", {"name": name, "arguments": args})
        assert not r.get("isError"), r
        return r["structuredContent"]


def by_script():
    agent = Mcp()
    assert {t["name"] for t in agent.ask("tools/list", {})["tools"]} == {"workspace_info", "ports", "run", "logs", "stop"}
    until("the agent is counted", lambda: daemon("GET", "/v1/workspaces/agent-1")["agents"] == 1)
    web = agent.tool("run", command=SERVER)
    until("its server answers", lambda: listens(web["port"]))
    mine = [p for p in agent.tool("ports")["ports"] if p["port"] == web["port"]]
    assert mine and mine[0]["workspace"] == "agent-1" and mine[0]["managed"], mine
    done = agent.tool("run", command="echo hello from an agent")
    until("its output is there", lambda: agent.tool("logs", id=done["id"], lines=5)["lines"] == ["hello from an agent"])
    agent.p.kill()  # it crashes
    until("its server is stopped", lambda: not listens(web["port"]))
    print("ok    an agent ran a server, saw its port, read a log and crashed; its server was stopped")


def by_claude():
    config = {"mcpServers": {"pulo": {"command": f"{W}/pulo_mcp", "args": [HOME, "agent-1"]}}}
    open(f"{W}/mcp.json", "w").write(json.dumps(config))
    prompt = (f"Use the pulo tools only. Start this program: {SERVER}\nThen check the list of ports to confirm it is listening and belongs to your workspace. "
              "Reply with one line: the port, and the names of the pulo tools you used.")
    r = subprocess.run(["claude", "-p", prompt, "--mcp-config", f"{W}/mcp.json", "--strict-mcp-config", "--allowedTools",
                        "mcp__pulo__run,mcp__pulo__ports,mcp__pulo__workspace_info,mcp__pulo__logs", "--max-turns", "8", "--output-format", "stream-json", "--verbose"], cwd=DIR, capture_output=True, text=True, timeout=45, stdin=subprocess.DEVNULL)
    events = [json.loads(x) for x in r.stdout.splitlines() if x.startswith("{")]
    first = next((e for e in events if e.get("subtype") == "init"), {})
    print("Claude Code connected to:", first.get("mcp_servers"), "and sees:", [t for t in first.get("tools", []) if "pulo" in t])
    print("Claude Code said:", next((e.get("result") for e in events if e.get("type") == "result"), r.stderr.strip()))
    started = daemon("GET", "/v1/workspaces/agent-1")["processes"]
    if not started:
        sys.exit("FAIL: Claude Code didn't start anything")
    until("what it left is stopped", lambda: all(p["status"] == "exited" for p in daemon("GET", "/v1/workspaces/agent-1")["processes"]))
    if listens(started[0]["port"]):
        sys.exit("FAIL: its port is still open")
    print(f"ok    Claude Code started a program on port {started[0]['port']}; after it finished, Pulo stopped it")


server = None
try:
    os.mkdir(HOME), os.mkdir(DIR)
    for package, name in (("pulo_daemon", "daemon"), ("pulo_mcp", "pulo_mcp")):
        subprocess.run(["blood", "build", f"{package}.main", "--release", "-o", f"{W}/{name}"], cwd=ROOT, check=True, stdout=subprocess.DEVNULL)
    server = subprocess.Popen([f"{W}/daemon", HOME, "1000", "30000"], stderr=subprocess.PIPE, text=True)
    assert server.stderr.readline() == "ready\n"
    daemon("POST", "/v1/workspaces", {"name": "agent-1", "dir": DIR})
    by_claude() if "--claude" in sys.argv else by_script()
finally:
    if server:
        server.terminate()
    subprocess.run(["pkill", "-9", "-f", f"{W}/"], capture_output=True)
    shutil.rmtree(W, ignore_errors=True)
