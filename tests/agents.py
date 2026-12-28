#!/usr/bin/env python3
"""Agents, for real: they make their own workspaces of examples/demo-app over MCP, see each other's
ports, and leave nothing running when they go, even when they or the daemon crash.

agents.py            this script plays the agents
agents.py --claude   Claude Code is the agent (one short call on your account)

Build first: tools/build.sh. Needs what tests/workspaces.py needs. Uses ports 47000-47999. Stops itself."""
import json
import os
import subprocess
import sys
import time

import workspaces as W

GRACE = 3.0
W.ENV.update(PULO_FIRST_PORT="47000", PULO_GRACE_MS=str(int(GRACE * 1000)))
# Leaves a server behind, and a child of it, as agents do.
SERVER = "python3 -m http.server $PORT --bind 127.0.0.1 & exec python3 -m http.server $((PORT - 500)) --bind 127.0.0.1"


class Agent:
    """An MCP client with `pulo mcp` started in `folder`."""

    def __init__(self, folder):
        self.p = subprocess.Popen([W.PULO, "mcp"], cwd=folder, env=W.ENV, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
        W.started.append(self.p)
        self.n = 0
        self.ask("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}})
        self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")

    def ask(self, method, params):
        self.n += 1
        self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params}) + "\n")
        r = json.loads(self.p.stdout.readline())
        assert r["id"] == self.n and "result" in r, r
        return r["result"]

    def tool(self, tool, /, error=False, **args):
        r = self.ask("tools/call", {"name": tool, "arguments": args})
        assert bool(r.get("isError")) == error, (tool, r)
        return r["content"][0]["text"] if error else r["structuredContent"]


def show(name):
    return json.loads(W.pulo("show", name, "--json"))


def until(what, check, seconds=10):
    end = time.time() + seconds
    while not check():
        assert time.time() < end, "never happened: " + what
        time.sleep(0.1)


def url_of(info):
    return next(line for line in info["env"] if line.startswith("DATABASE_URL="))[13:]


def prepare():
    W.shutil.copytree(os.path.join(W.ROOT, "examples", "demo-app"), W.REPO, ignore=W.shutil.ignore_patterns("node_modules"))
    subprocess.run(["git", "init", "-q", "-b", "main", W.REPO], check=True, timeout=10)
    W.git("add", ".")
    W.git("commit", "-qm", "The notes app")


def nothing_left(daemon):
    until("only the daemon is left", lambda: not W.ours() - {daemon})
    listening = json.loads(W.pulo("ports", "--json"))["ports"]
    assert not [p for p in listening if p["workspace"]], listening


def scripted():
    prepare()
    one = Agent(W.REPO)
    assert "trust" in one.tool("workspace_create", error=True, name="agent-1")
    W.pulo("trust", "--yes")
    made = W.timed("an agent makes its own workspace", lambda: one.tool("workspace_create", name="agent-1"))
    assert made["done"] and made["workspace"]["status"] == "ready", made
    info = one.tool("workspace_info")
    folder, web = info["workspace"]["path"], info["workspace"]["apps"][0]["port"]

    two = Agent(W.REPO)
    W.timed("a second agent makes another", lambda: two.tool("workspace_create", name="agent-2"))
    assert "agent-1" in two.tool("workspace_reset", error=True, workspace="agent-1")
    ran = one.tool("run", command=SERVER)["program"]
    until("its server answers", lambda: W.open_port(ran["port"]) and W.open_port(ran["port"] - 500))
    seen = {p["port"]: p for p in two.tool("ports")["ports"]}
    assert seen[web]["workspace"] == seen[ran["port"]]["workspace"] == "agent-1", seen
    kept = two.tool("port_request")["port"]
    assert kept not in seen
    W.say("the second agent sees the ports of the first, and got a free one of its own")

    linked = W.timed("the second agent links its island to the first", lambda: two.tool("connect", to="agent-1"))
    assert linked["workspace"]["links"][0]["url"] == "http://localhost:%d" % web, linked
    assert "WEB_URL=http://localhost:%d" % web in two.tool("workspace_info")["env"]
    two.tool("disconnect", name="WEB_URL")
    assert not two.tool("workspace_info")["workspace"]["links"]

    # Without telling Pulo, from its own shell, as agents often do.
    stray = subprocess.Popen(["python3", "-m", "http.server", str(kept - 100), "--bind", "127.0.0.1"], cwd=folder,
                             start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    W.started.append(stray)
    W.psql(url_of(info), "drop table notes")
    assert one.tool("workspace_info")["workspace"]["status"] == "degraded"
    W.timed("the agent resets its own data", lambda: one.tool("workspace_reset"))
    W.timed("and restarts its database", lambda: one.tool("restart", name="db"))
    assert W.NOTES in W.get(web)[1]

    # The daemon crashes: nobody loses anything, and the agents still count afterwards.
    daemon = json.loads(W.pulo("daemon", "status", "--json"))["pid"]
    os.kill(daemon, W.signal.SIGKILL)
    assert one.tool("workspace_info")["workspace"]["status"] == "ready"
    until("both agents are back", lambda: show("agent-1")["agents"] == show("agent-2")["agents"] == 1, 4)
    time.sleep(GRACE + 1)
    assert show("agent-1")["status"] == show("agent-2")["status"] == "ready"
    W.say("the daemon was killed; both agents stayed, and so did their workspaces")

    one.p.kill()
    until("the crashed agent's workspace is stopped", lambda: show("agent-1")["status"] == "stopped", GRACE + 8)
    assert not any(W.open_port(p) for p in (web, ran["port"], ran["port"] - 500, kept - 100)) and stray.wait(3) is not None
    assert show("agent-2")["status"] == "ready"
    W.say("an agent crashed; everything it left is stopped, the other's still runs")

    back = Agent(W.REPO)
    again = W.timed("its next session gets the workspace back", lambda: back.tool("workspace_create", name="agent-1"))
    assert again["joined"] and again["workspace"]["status"] == "ready", again
    assert back.tool("workspace_info")["workspace"]["path"] == folder and W.NOTES in W.get(web)[1]
    inside = Agent(folder)
    assert inside.tool("workspace_info")["workspace"]["name"] == "agent-1"
    until("one started in the folder counts too", lambda: show("agent-1")["agents"] == 2)
    for agent in (two, back, inside):
        agent.p.stdin.close()
        assert agent.p.wait(3) == 0
    daemon = json.loads(W.pulo("daemon", "status", "--json"))["pid"]
    until("both are stopped", lambda: show("agent-1")["status"] == show("agent-2")["status"] == "stopped", GRACE + 8)
    nothing_left(daemon)
    W.say("all agents left; no process, port or VM is left running")
    W.pulo("daemon", "stop")


def claude():
    prepare()
    W.pulo("trust", "--yes")
    config = os.path.join(W.HOME, "mcp.json")
    with open(config, "w") as f:
        json.dump({"mcpServers": {"pulo": {"command": W.PULO, "args": ["mcp"]}}}, f)
    prompt = ("Set up your own workspace called fix-title. In it, start `python3 -m http.server $PORT --bind 127.0.0.1` as a long-running program, "
              "then check that its port belongs to your workspace. Use only the pulo tools. Leave everything running. "
              "Finish with one line: the workspace's folder, the app's URL and the port of the program you started.")
    done = subprocess.run(["claude", "-p", prompt, "--mcp-config", config, "--strict-mcp-config", "--allowedTools", "mcp__pulo",
                           "--max-turns", "15", "--output-format", "stream-json", "--verbose"], cwd=W.REPO, env=W.ENV,
                          stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=100)
    events = [json.loads(line) for line in done.stdout.splitlines() if line.startswith("{")]
    used = [c["name"] for e in events if e.get("type") == "assistant" for c in e["message"]["content"] if c.get("type") == "tool_use"]
    W.say("Claude Code used: " + ", ".join(used))
    W.say("Claude Code said: %s" % next((e.get("result") for e in events if e.get("type") == "result"), done.stderr[-500:]))
    w = show("fix-title")
    assert w["programs"], "it started nothing"
    port = w["programs"][0]["port"]
    until("what it left is stopped", lambda: show("fix-title")["status"] == "stopped", GRACE + 8)
    assert not W.open_port(port) and not W.open_port(w["apps"][0]["port"])
    nothing_left(json.loads(W.pulo("daemon", "status", "--json"))["pid"])
    W.say("Claude Code left; no process, port or VM is left running")
    W.pulo("daemon", "stop")


if __name__ == "__main__":
    W.main(claude if "--claude" in sys.argv else scripted, 150 if "--claude" in sys.argv else 75)
