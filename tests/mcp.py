#!/usr/bin/env python3
"""Drives the real `pulo mcp` over stdio against a pretend daemon. Build first: tools/build.sh.

mcp.py [CASE...]   all cases at once, or only those named. PULO_BIN names another binary."""
import concurrent.futures
import json
import os
import queue
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import traceback

from fake_daemon import Fake, Refused

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
PULO = os.path.abspath(os.environ.get("PULO_BIN", os.path.join(ROOT, "dist", "pulo")))
TOOLS = {"island_info", "island_list", "island_create", "island_start", "island_reset", "ports",
         "port_request", "logs", "restart", "run", "stop", "connect", "disconnect", "ci_run", "ci_status", "ci_logs", "ci_stop", "tools_missing",
         "k8s_apply", "k8s_pods", "k8s_logs", "k8s_reset", "db_schema", "db_query"}

homes = []
processes = []


class Daemon(Fake):
    """The pretend daemon over a project folder in `home`."""

    def __init__(self, home):
        root = os.path.join(home, "notes")
        os.mkdir(root)
        super().__init__(os.path.join(home, "pulo.sock"), root)
        self.refuse_open = None

    def add(self, name, **changes):
        changes.setdefault("kept", False)
        changes.setdefault("by_agent", True)
        w = super().add(name, **changes)
        os.makedirs(w["path"], exist_ok=True)
        return w

    def route(self, method, path, query, body):
        if (method, path) == ("POST", "/v1/projects/open") and self.refuse_open:
            raise Refused(*self.refuse_open)
        return super().route(method, path, query, body)

    def bodies(self, suffix):
        with self.lock:
            return [b for m, p, b in self.requests if m == "POST" and p.endswith(suffix)]


class Mcp:
    """A client of one `pulo mcp`."""

    def __init__(self, home, cwd, **env):
        env = dict(os.environ, PULO_HOME=home, PULO_PROXY_PORT="0", **env)
        self.proc = subprocess.Popen([PULO, "mcp"], cwd=cwd, env=env, stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        processes.append(self.proc)
        self.n = 0
        self.lines = queue.Queue()
        self.replies = {}
        threading.Thread(target=self.read, daemon=True).start()
        hello = self.ask("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                        "clientInfo": {"name": "test", "version": "1"}})
        self.instructions = hello["result"]["instructions"]
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def read(self):
        for line in self.proc.stdout:
            self.lines.put(line)
        self.lines.put(None)

    def send(self, message):
        self.proc.stdin.write(json.dumps(message).encode() + b"\n")
        self.proc.stdin.flush()

    def post(self, method, params):
        self.n += 1
        self.send({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params})
        return self.n

    def reply(self, n):
        while n not in self.replies:
            line = self.lines.get(timeout=8)
            assert line is not None, "pulo mcp ended: %s" % self.proc.stderr.read()
            message = json.loads(line)  # stdout carries only MCP
            assert message["jsonrpc"] == "2.0", message
            if "id" in message:
                self.replies[message["id"]] = message
        return self.replies.pop(n)

    def message(self):
        """The next line of output, whatever it answers."""
        line = self.lines.get(timeout=8)
        assert line is not None, "pulo mcp ended: %s" % self.proc.stderr.read()
        return json.loads(line)

    def ask(self, method, params):
        return self.reply(self.post(method, params))

    def start(self, tool, **arguments):
        return self.post("tools/call", {"name": tool, "arguments": arguments})

    def result(self, n, error=False):
        reply = self.reply(n)
        result = reply["result"]
        text = result["content"][0]["text"]
        assert result.get("isError", False) is error, text
        assert isinstance(result["structuredContent"], dict), result
        return text, result["structuredContent"]

    def call(self, tool, **arguments):
        return self.result(self.start(tool, **arguments))

    def refused(self, tool, **arguments):
        return self.result(self.start(tool, **arguments), error=True)

    def close(self):
        """Ends stdin, which must end the program."""
        self.proc.stdin.close()
        assert self.proc.wait(timeout=3) == 0, self.proc.stderr.read()


def until(what, test, seconds=4):
    end = time.monotonic() + seconds
    while not test():
        assert time.monotonic() < end, "never happened: " + what
        time.sleep(0.02)


def new_home():
    home = os.path.realpath(tempfile.mkdtemp(prefix="pm.", dir="/tmp"))
    homes.append(home)
    return home


def case_catalog():
    home = new_home()
    with Daemon(home) as daemon:
        daemon.refuse_open = ("invalid_manifest", "There is no pulo.yaml here.", "Run 'pulo init'.")
        daemon.ports = [{"port": 5432, "address": "127.0.0.1", "pid": 7, "program": "postgres\x1b[31m",
                         "workspace": "", "managed": False, "project": ""}]
        mcp = Mcp(home, daemon.root)
        for rule in ("folder", "`run`", "PORT", "port_request", "Never stop", "10 minutes"):
            assert rule in mcp.instructions, mcp.instructions
        tools = {t["name"]: t for t in mcp.ask("tools/list", {})["result"]["tools"]}
        assert set(tools) == TOOLS, set(tools)
        read_only = {n for n, t in tools.items() if t["annotations"]["readOnlyHint"]}
        assert read_only == {"island_info", "island_list", "ports", "logs", "ci_status", "ci_logs", "tools_missing", "k8s_pods", "k8s_logs", "db_schema"}, read_only
        assert tools["island_reset"]["annotations"]["destructiveHint"] is True
        assert tools["island_create"]["annotations"]["destructiveHint"] is False
        # Without a project, ports still works and everything else says why.
        text, shown = mcp.call("ports")
        assert "postgres" in text and "\x1b" not in text and shown["ports"][0]["port"] == 5432, text
        for tool, arguments in (("island_info", {}), ("island_list", {}), ("island_create", {"name": "a"})):
            text, shown = mcp.refused(tool, **arguments)
            assert "pulo.yaml" in text and "pulo init" in text and shown["error"]["code"] == "invalid_manifest", text
        # The folder is looked up again until there is a project.
        daemon.refuse_open = None
        assert "No islands" in mcp.call("island_list")[0]
        mcp.close()


def case_tools():
    home = new_home()
    with Daemon(home) as daemon:
        daemon.tools["missing"][0]["why"] = "a file\x1b[31m"
        mcp = Mcp(home, daemon.root)
        text, shown = mcp.call("tools_missing")
        assert "pnpm 10 is missing" in text and "brew install pnpm" in text and "doctor --fix" in text and "\x1b" not in text, text
        assert shown["project"] == "notes" and [x["tool"] for x in shown["missing"]] == ["pnpm", "node"], shown
        daemon.trusted = False
        text, shown = mcp.refused("tools_missing")
        assert "pulo trust" in text and shown["error"]["code"] == "not_trusted", text
        assert not [r for r in daemon.requests if r[1].startswith("/v1/tools/install")], "agents can't install"
        mcp.close()


def case_no_daemon():
    home = new_home()
    began = time.monotonic()
    # No socket and no kernel, so the daemon can't be started.
    mcp = Mcp(home, home, PULO_LIB=os.path.join(home, "none"))
    assert time.monotonic() - began < 3, "start-up waited for something"
    text, _ = mcp.result(mcp.start("ports"), error=True)
    assert "daemon" in text, text
    assert mcp.ask("ping", {})["result"] == {}
    mcp.close()


def case_main_checkout():
    home = new_home()
    with Daemon(home) as daemon:
        daemon.add("theirs", kept=True)
        mcp = Mcp(home, daemon.root)
        text, _ = mcp.refused("island_info")
        assert "island_create" in text, text
        daemon.step_seconds = 0.05
        n = mcp.start("island_create", name="alpha")
        until("presence while creating", lambda: daemon.agents(2) == 1)
        assert daemon.workspaces[2]["status"] != "ready"
        text, shown = mcp.result(n)
        daemon.step_seconds = 0.0
        path = daemon.workspaces[2]["path"]
        assert path in text and "subagent" in text and shown["done"] is True and shown["joined"] is False, text
        assert daemon.bodies("/workspaces")[0] == {"name": "alpha", "from": "", "reuse_branch": False, "by_agent": True}
        assert daemon.hellos == ["2\n"], daemon.hellos

        text, shown = mcp.call("island_info")
        assert "DATABASE_URL=postgres://" in text and len(shown["env"]) == 5 and shown["island"]["path"] == path, text
        text, _ = mcp.refused("island_info", island="theirs")
        assert "alpha" in text and daemon.agents(1) == 0, text
        text, _ = mcp.refused("island_create", name="alpha")
        assert "already have" in text, text

        mcp.call("island_create", name="beta")
        until("presence in both", lambda: daemon.agents(2) == 1 and daemon.agents(3) == 1)
        text, _ = mcp.refused("island_info")
        assert "alpha, beta" in text, text
        text, shown = mcp.call("island_list")
        assert [w["name"] for w in shown["islands"]] == ["theirs", "alpha", "beta"], shown
        assert shown["islands"][1]["agents"] == 1 and "s3cret" not in json.dumps(shown) + text, shown

        daemon.logs["web"] = (["\x1b[32mlistening\x1b[0m"], "/nowhere")
        text, shown = mcp.call("logs", island="alpha", name="web", lines=10)
        assert text == "listening" and shown["lines"] == ["listening"], text
        mcp.refused("logs", island="alpha", name="../x")
        mcp.refused("logs", island="alpha", name="web", lines=501)
        mcp.refused("run", island="alpha", command=" ")
        text, shown = mcp.call("run", island="alpha", command="npm run worker")
        assert shown["program"]["port"] == 50901 and "run-1" in text, text
        text, shown = mcp.call("stop", island="alpha", id=1)
        assert shown["program"]["status"] == "exited", text
        text, shown = mcp.call("port_request", island="beta")
        assert shown == {"island": "beta", "port": 41007}, shown
        text, shown = mcp.call("restart", island="alpha", name="web")
        assert shown["done"] and daemon.bodies("/restart") == [{"name": "web"}], text
        text, shown = mcp.call("island_reset", island="alpha")
        assert shown["done"] and daemon.bodies("/reset") == [{"code": False}] and "code is untouched" in text, text

        daemon.workspaces[2]["status"] = "stopped"
        assert "island_start" in mcp.call("island_info", island="alpha")[0]
        assert mcp.call("island_start", island="alpha")[1]["island"]["status"] == "ready"

        # A person removed one: it is forgotten, and the other is the default again.
        del daemon.workspaces[3]
        assert mcp.call("island_info")[1]["island"]["name"] == "alpha"
        mcp.close()
        until("presence ends with the client", lambda: not daemon.presence)


def case_islands():
    home = new_home()
    with Daemon(home) as daemon:
        daemon.projects = {2: "shop"}
        theirs = daemon.add("prices", project=2, kept=True, apps=[{"name": "api", "status": "ready", "url": "http://localhost:41005", "port": 41005}])
        mine = daemon.add("mine", kept=True)
        daemon.add("other", kept=True)
        mcp = Mcp(home, mine["path"])
        text, shown = mcp.call("connect", to="shop/prices")
        assert "link API_URL: http://localhost:41005  app api of island prices, ready" in text, text
        assert shown["island"]["links"][0]["url"] == "http://localhost:41005" and daemon.bodies("/links") == [{"to": theirs["id"], "app": "", "name": ""}]
        assert "link API_URL" in mcp.call("island_info")[0]
        text, _ = mcp.call("connect", to="other", app="web", name="WEB_URL")
        assert daemon.bodies("/links")[-1] == {"to": 3, "app": "web", "name": "WEB_URL"} and "WEB_URL" in text, text
        text, shown = mcp.call("disconnect", name="WEB_URL")
        assert [x["name"] for x in shown["island"]["links"]] == ["API_URL"] and "removed" in text, text
        text, shown = mcp.refused("connect", to="nope")
        assert "no island called nope" in text and "shop/prices (api)" in text, text
        mcp.refused("disconnect", name="../x")
        mcp.refused("disconnect", name="NOPE")
        # Only ever for its own island.
        assert "mine only" in mcp.refused("connect", to="prices", island="other")[0]
        assert "mine only" in mcp.refused("disconnect", name="API_URL", island="other")[0]
        assert not [r for r in daemon.requests if r[0] != "GET" and r[1].startswith(("/v1/workspaces/1/", "/v1/workspaces/3/"))]
        hostile = "\x1b[31mred\x1b[0m\u202e"
        mine["links"] = [{"name": hostile, "to": 1, "island": hostile, "app": hostile, "url": hostile, "status": hostile}]
        theirs["name"] = hostile
        for text in (mcp.call("island_info")[0], mcp.refused("connect", to="nope")[0]):
            assert "\x1b" not in text and "\u202e" not in text and "red" in text, repr(text)
        mcp.close()


def case_pinned():
    home = new_home()
    with Daemon(home) as daemon:
        mine = daemon.add("mine", kept=True)
        daemon.add("theirs")
        inside = os.path.join(mine["path"], "src")
        os.mkdir(inside)
        mcp = Mcp(home, inside)
        until("presence without a call", lambda: daemon.agents(1) == 1)
        assert mcp.call("island_info")[1]["island"]["name"] == "mine"
        assert mcp.call("island_info", island="mine")[1]["island"]["id"] == 1
        for tool in ("island_info", "island_reset", "island_start"):
            assert "theirs" in mcp.refused(tool, island="theirs")[0]
        assert "main checkout" in mcp.refused("island_create", name="more")[0]
        assert not daemon.bodies("/reset") and not daemon.bodies("/start") and not daemon.bodies("/workspaces")
        assert len(mcp.call("island_list")[1]["islands"]) == 2
        # Removed by a person, and its name given to someone else's.
        daemon.workspaces[3] = dict(daemon.workspaces.pop(1), id=3)
        assert "removed" in mcp.refused("island_reset")[0] and not daemon.bodies("/reset")
        until("it no longer counts as there", lambda: not daemon.presence)
        mcp.close()


def case_rejoin():
    home = new_home()
    with Daemon(home) as daemon:
        daemon.add("old", status="stopped")
        daemon.add("kept", kept=True)
        daemon.add("busy", agents=1)
        daemon.add("idle")
        daemon.add("persons", by_agent=False)  # `pulo new`: nobody is in it, and still it isn't an agent's
        mcp = Mcp(home, daemon.root)
        for name in ("kept", "busy", "persons"):
            text, shown = mcp.refused("island_create", name=name)
            assert shown["error"]["code"] == "name_taken" and "another name" in text and "pulo rm" not in text, text
        text, shown = mcp.call("island_create", name="old")
        assert shown["joined"] and shown["island"]["status"] == "ready" and "back" in text, text
        assert daemon.bodies("/start") == [{"by_agent": True}]
        text, shown = mcp.call("island_create", name="idle")
        assert shown["joined"] and len(daemon.bodies("/start")) == 1, text
        until("presence in the joined", lambda: daemon.agents(1) == 1 and daemon.agents(4) == 1)
        assert daemon.agents(2) == 0 and daemon.agents(3) == 0
        mcp.close()


def case_slow_and_failed():
    home = new_home()
    with Daemon(home) as daemon:
        mcp = Mcp(home, daemon.root, PULO_MCP_WAIT_MS="700")
        daemon.step_seconds = 5
        n = mcp.start("island_create", name="slow")
        until("accepted", lambda: daemon.agents(1) == 1)
        # Another call is answered while that one waits.
        other = mcp.start("island_list")
        assert "slow" in mcp.result(other)[0] and n not in mcp.replies
        text, shown = mcp.result(n)
        assert shown["done"] is False and shown["steps"][0]["status"] == "running", shown
        assert "island_info" in text and "check: running" in text and daemon.workspaces[1]["path"] in text, text

        daemon.step_seconds = 0.0
        daemon.fail = ("setup", "step_failed", "setup exited with 1.", "See the setup log.")
        text, shown = mcp.refused("island_create", name="broken")
        assert text.startswith("broken: ") and "setup exited with 1." in text and "See the setup log." in text, text
        assert shown["island"] == "broken", shown
        until("presence in the failed one", lambda: daemon.agents(2) == 1)

        daemon.fail = None
        daemon.trusted = False
        text, shown = mcp.refused("island_create", name="new")
        assert "pulo trust" in text and "Don't run it yourself" in text and shown["error"]["code"] == "not_trusted", text

        daemon.trusted = True
        create = daemon.create

        def full(order, by_agent):
            raise Refused("over_limit", "big needs 2 GB, and 11 GB of the 12 GB you allow Pulo are in use.", "Stop what you can: slow (2 GB).")

        daemon.create = full
        text, shown = mcp.refused("island_create", name="big")
        daemon.create = create
        assert shown["error"]["code"] == "over_limit" and "Ask the person to make room" in text and "slow (2 GB)" in text, text
        mcp.close()


def case_ci():
    home = new_home()
    with Daemon(home) as daemon:
        theirs = daemon.add("theirs", kept=True)
        daemon.ci_ask(theirs["id"], {})
        mine = daemon.add("mine", kept=False)
        mcp = Mcp(home, mine["path"], PULO_MCP_WAIT_MS="700")
        assert "no CI run yet" in mcp.refused("ci_status")[0]
        daemon.run_ends = "failed"
        text, shown = mcp.call("ci_run", job="test")
        assert shown["done"] is True and shown["run"]["status"] == "failed" and "---- ci/test: Test ----" in text, text
        assert "boom" in text and "\x1b" not in text and daemon.bodies("/ci")[-1] == {"job": "test", "workflow": ""}, text
        # Its own island's runs only: run 1 is another's.
        for tool in ("ci_status", "ci_logs", "ci_stop"):
            assert "isn't one of mine's" in mcp.refused(tool, run=1)[0]
        assert daemon.runs[0]["status"] == "preparing"
        text, shown = mcp.call("ci_logs", lines=1)
        assert shown["run"] == 2 and len(shown["lines"]) == 1 and "boom" in text, shown
        daemon.run_ends = ""
        text, shown = mcp.call("ci_run")
        assert shown["done"] is False and "ci_status with run 3" in text, text
        assert mcp.call("ci_stop", run=3)[1]["run"]["status"] == "stopped"
        mcp.close()


def case_db():
    """db_query and db_schema reach the databases of the session's own island only."""
    home = new_home()

    def db(workspace, island, service, kind):
        return {"workspace": workspace, "island": island, "project": "notes" if island else "", "service": service, "kind": kind,
                "port": 5, "running": True, "note": "Not one of ours." if kind == "other" else ""}

    class Databases(Daemon):
        def route(self, method, path, query, body):
            if (method, path) == ("GET", "/v1/dbs"):
                return 200, {"dbs": [db(1, "mine", "db", "postgres"), db(1, "mine", "cache", "redis"), db(1, "mine", "old", "other"),
                                     db(2, "theirs", "vault", "postgres"), db(0, "", "saved", "postgres")]}
            if (method, path) == ("POST", "/v1/dbs/jobs"):
                value = {"text": "h\x1b[31mi", "null": False, "cut": False}
                return 202, {"id": 7, "status": "done", "columns": [{"name": "n", "kind": "text", "null": True, "key": False, "refers": "", "default": ""}],
                             "rows": [[value]], "more": False, "next": "", "affected": 0, "ms": 1, "tables": [], "error": "", "hint": "",
                             "note": "Some rows may be missing."}
            return super().route(method, path, query, body)

    with Databases(home) as daemon:
        mine = daemon.add("mine", kept=True)
        daemon.add("theirs")
        mcp = Mcp(home, mine["path"])
        text, shown = mcp.call("db_query", sql="select 1", service="db")
        assert "hi" in text and "\x1b" not in text and "may be missing" in text and shown["island"] == "mine" and shown["job"]["rows"], text
        mcp.call("db_query", sql="GET a", service="cache", write=True)
        mcp.call("db_schema", service="db")
        mcp.call("db_schema", service="cache")
        sent = daemon.bodies("/dbs/jobs")
        assert [(b["workspace"], b["service"], b["kind"], b["write"]) for b in sent] == [
            (1, "db", "query", False), (1, "cache", "query", True), (1, "db", "schema", False), (1, "cache", "keys", False)], sent
        assert "db, cache" in mcp.refused("db_query", sql="select 1")[0]
        assert "Not one of ours" in mcp.refused("db_query", sql="select 1", service="old")[0]
        for arguments in ({"island": "theirs", "service": "vault"}, {"service": "vault"}, {"service": "saved"}, {"service": "theirs/vault"}):
            mcp.refused("db_query", sql="select 1", write=True, **arguments)
            mcp.refused("db_schema", **arguments)
        assert len(daemon.bodies("/dbs/jobs")) == 4
        mcp.close()


def case_k8s():
    home = new_home()
    with Daemon(home) as daemon:
        daemon.add("alpha", agents=0)
        mcp = Mcp(home, daemon.root)
        mcp.call("island_create", name="beta")
        text, shown = mcp.call("k8s_apply", manifests="apiVersion: v1\n")
        assert "created" in text and shown["island"] == "beta", shown
        # Started for an agent: it stops again when unused.
        assert daemon.k8s["state"] == "running" and not daemon.k8s["kept"], daemon.k8s
        assert "web-1" in mcp.call("k8s_pods")[0]
        assert "deploy/web: ready" in mcp.call("k8s_logs", pod="deploy/web")[0]
        assert "empty" in mcp.call("k8s_reset")[0]
        assert "isn't an island of this session" in mcp.refused("k8s_pods", island="alpha")[0]


def case_stdin_closes_while_waiting():
    home = new_home()
    with Daemon(home) as daemon:
        daemon.step_seconds = 30
        mcp = Mcp(home, daemon.root)
        mcp.start("island_create", name="slow")
        until("accepted", lambda: daemon.agents(1) == 1)
        mcp.close()
        until("presence gone", lambda: not daemon.presence)


def case_daemon_restarts():
    home = new_home()
    with Daemon(home) as daemon:
        mine = daemon.add("mine")
        mcp = Mcp(home, mine["path"])
        until("presence", lambda: daemon.agents(1) == 1)
        daemon.leave()
        time.sleep(0.3)
        began = time.monotonic()
        daemon.__enter__()
        until("presence again", lambda: daemon.agents(1) == 1, seconds=3)
        assert time.monotonic() - began < 2.5
        assert mcp.call("island_info")[1]["island"]["name"] == "mine"
        assert len(daemon.hellos) == 2, daemon.hellos
        mcp.close()


def case_no_daemon_at_first():
    home = new_home()
    daemon = Daemon(home)
    mine = daemon.add("mine")
    mcp = Mcp(home, mine["path"], PULO_LIB=os.path.join(home, "none"))
    assert mcp.ask("ping", {})["result"] == {}
    with daemon:
        # Nothing was called: the agent is counted as soon as there is a daemon.
        until("presence once the daemon is up", lambda: daemon.agents(1) == 1)
        assert mcp.call("island_info")[1]["island"]["name"] == "mine"
        mcp.close()


def case_session_restart():
    home = new_home()
    with Daemon(home) as daemon:
        first = Mcp(home, daemon.root)
        first.call("island_create", name="alpha")
        until("presence", lambda: daemon.agents(1) == 1)
        second = Mcp(home, daemon.root)
        text, shown = second.refused("island_create", name="alpha")
        assert shown["error"]["code"] == "name_taken" and daemon.agents(1) == 1, text
        # A crash: nothing says goodbye, and the daemon still learns of it.
        first.proc.send_signal(signal.SIGKILL)
        first.proc.wait(timeout=3)
        until("presence dropped by the crash", lambda: daemon.agents(1) == 0)
        daemon.workspaces[1]["kept"] = True
        assert second.refused("island_create", name="alpha")[1]["error"]["code"] == "name_taken"
        daemon.workspaces[1]["kept"] = False
        text, shown = second.call("island_create", name="alpha")
        assert shown["joined"] and shown["island"]["path"] in text, text
        until("presence of the new session", lambda: daemon.agents(1) == 1)
        assert len(daemon.workspaces) == 1
        second.close()


def case_bad_lines():
    home = new_home()
    with Daemon(home) as daemon:
        mcp = Mcp(home, daemon.root)
        for line, code in ((b"not json", -32700), (b"\xff\xfe{", -32700), (b"[]", -32600), (b"{\"id\":1}", -32600),
                           (b'{"jsonrpc":"2.0","id":9,"method":"ping","params":{"x":"' + b"a" * 5_000_000 + b'"}}', -32600)):
            mcp.proc.stdin.write(line + b"\n")
            mcp.proc.stdin.flush()
            reply = mcp.message()
            assert reply["error"]["code"] == code, (line[:40], reply)
        assert mcp.ask("ping", {})["result"] == {}
        assert "No islands" in mcp.call("island_list")[0]
        # Arguments of the wrong shape are tool errors, not the end.
        assert "Bad arguments" in mcp.refused("logs", lines="many")[0]
        assert "error" in mcp.ask("tools/call", {"name": "island_destroy", "arguments": {}})
        mcp.close()


def cleanup():
    for proc in processes:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    for home in homes:
        shutil.rmtree(home, ignore_errors=True)


def give_up(*_):
    print("FAIL  stopped: out of time or interrupted", flush=True)
    cleanup()
    os._exit(1)


def main():
    if not os.path.exists(PULO):
        sys.exit("%s is missing; run tools/build.sh first" % PULO)
    cases = {name[5:]: f for name, f in globals().items() if name.startswith("case_")}
    wanted = sys.argv[1:] or list(cases)
    for sig in (signal.SIGALRM, signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, give_up)
    signal.alarm(28)
    failed = 0
    began = time.time()
    try:
        with concurrent.futures.ThreadPoolExecutor(len(wanted)) as pool:
            running = {pool.submit(cases[n]): n for n in wanted}
            for done in concurrent.futures.as_completed(running):
                error = done.exception()
                print("%-4s  %s" % ("FAIL" if error else "ok", running[done]), flush=True)
                if error:
                    failed += 1
                    traceback.print_exception(error)
    finally:
        cleanup()
    print("%d of %d passed in %.1f s" % (len(wanted) - failed, len(wanted), time.time() - began))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
