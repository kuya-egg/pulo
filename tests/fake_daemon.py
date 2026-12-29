"""A pretend Pulo daemon: the HTTP API on $PULO_HOME/pulo.sock, presence on agents.sock beside it,
and nothing behind them.

Used by tests/commands.py and tests/mcp.py. Run it as a program, `fake_daemon.py SOCKET`, to have a process to stop."""
import json
import os
import re
import socket
import socketserver
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlparse

STATUS = {"not_found": 404, "invalid_name": 422, "invalid_request": 422, "invalid_manifest": 422,
          "internal": 500, "step_failed": 500}
STEPS = {
    "create": ["check", "worktree", "copy files", "setup", "seed", "disk", "services", "apps"],
    "start": ["services", "apps"],
    "stop": ["apps", "services"],
    "reset": ["apps", "cut", "disk", "services", "apps"],
    "restart": ["apps"],
    "destroy": ["programs", "box", "worktree", "records"],
}
DOING = {"create": "creating", "start": "creating", "stop": "ready", "reset": "resetting",
         "restart": "restarting", "destroy": "destroying"}


class Refused(Exception):
    def __init__(self, code, message, hint=""):
        self.code, self.message, self.hint = code, message, hint


def made_up_tools(project):
    """What a made-up Mac has, and what `project` lacks on it."""
    def tool(name, version, source, path, others=()):
        return {"name": name, "version": version, "path": path, "from": source, "others": list(others)}

    def lacks(name, wanted, why, have, command, by):
        return {"tool": name, "wanted": wanted, "why": why, "project": project, "have": have, "how": {"command": command, "by": by}}

    older = {"version": "18.19.0", "path": "/Users/sam/.nvm/versions/node/v18.19.0/bin/node", "from": "nvm"}
    return {
        "at_ms": 1700000000000, "looking": False,
        "managers": [{"name": "Homebrew", "version": "5.0.1", "path": "/opt/homebrew/bin/brew"}],
        "tools": [tool("node", "22.1.0", "Homebrew", "/opt/homebrew/bin/node", [older]), tool("git", "2.49.0", "Apple", "/usr/bin/git")],
        "databases": [{"name": "PostgreSQL 18", "from": "Homebrew", "running": True, "port": 5432, "island": ""},
                      {"name": "Redis", "from": "Pulo", "running": False, "port": 0, "island": "shop/fix-cart"}],
        "containers": {"engine": "OrbStack", "running": 1, "images": 3, "image_bytes": 734003200,
                       "items": [{"name": "mailbox\x1b[31m", "image": "mail/catcher:1", "running": True, "ports": [8025]}]},
        "missing": [lacks("pnpm", "10", "packageManager in package.json", "", "brew install pnpm", "Homebrew"),
                    lacks("node", ">=24", "engines in package.json", "22.1.0", "", "")],
    }


class Fake:
    """One project and its islands. Change the attributes to shape what happens."""

    def __init__(self, sock, root="/nowhere/notes", pid=None):
        self.sock, self.root, self.pid = sock, root, pid or os.getpid()
        self.name = os.path.basename(root)
        self.trusted = True
        self.commands = ["setup: npm ci", "seed: node db/seed.js", "app web: node server.js"]
        self.workspaces = {}
        self.projects = {}          # other projects, number -> name
        self.operations = {}
        self.requests = []          # (method, path, body)
        self.step_seconds = 0.0
        self.detail = ""
        self.fail = None            # (step name, code, message, hint)
        self.notes = []
        self.vanish_after = None    # operation reads before the daemon goes away
        self.ports = []
        self.tools = made_up_tools(self.name)   # GET /v1/tools
        self.still_looking = 1      # answers that say a look is under way
        self.installs = []          # in the shape of docs/api.md
        self.install_ends = "done"  # "done", "failed", or "" for one that goes on
        self.runs = []              # CI runs, newest last, in the shape of docs/api.md
        self.run_ends = "passed"    # "passed", "failed", or "" for one that goes on
        self.run_waits = ""         # why the next run waits, "" when it doesn't
        self.warm = []              # warm disks: {"project", "bytes", "made_ms"}
        self.ci_ready = True
        self.mac = "download"       # what making the macOS base would do, or "ready"
        self.logs = {}              # name -> (lines, path)
        self.started = time.monotonic()
        self.cpus = 12
        self.mac_memory = 24 << 30
        self.settings = {"memory_mb": 12288, "cpus": 2, "keep_free_mb": 10240, "idle_minutes": 10, "ci_mac_memory_mb": 4096}
        self.usual = dict(self.settings)
        self.refuse = None          # (message, hint): no room for whatever would take it
        self.stream = []            # (source, text[, at_ms]), every log as one
        # Kubernetes, in the shape of docs/api.md: `state` off, stopped, starting, running or stopping.
        self.k8s = {"state": "off", "note": "", "error": "", "job": "", "kept": False, "memory_mb": 2048, "api_port": 0,
                    "ports": [], "islands": [], "disk": None, "warning": "",
                    "limits": "An island's pods get 256 MB of memory each unless they ask for more, and 1 GB and 20 pods in all."}
        self.pods = {"default": [("web-1", "1/1", "Running")]}  # namespace -> [(name, ready, status)]
        self.pod_notes = []         # what the listing says under its table
        self.k8s_holds = False      # a start stays under way until `cluster_up`
        self.lock = threading.RLock()
        self.server = None
        self.agents_path = os.path.join(os.path.dirname(sock), "agents.sock")
        self.listener = None
        self.presence = []          # (island id, connection), the open ones
        self.hellos = []            # every line received on agents.sock

    # What a test sets up.

    def add(self, name, **changes):
        n = len(self.workspaces) + 1
        w = {
            "id": n, "project": 1, "name": name, "status": "ready", "branch": "pulo/" + name,
            "path": "%s/worktrees/%s/%s" % (os.path.dirname(self.sock), self.name, name), "kept": True, "by_agent": False, "agents": 0,
            "changes": 0,
            "services": [{"name": "db", "status": "ready", "address": "127.0.0.1:%d" % (50000 + 3 * n)},
                         {"name": "cache", "status": "ready", "address": "127.0.0.1:%d" % (50001 + 3 * n)}],
            "apps": [{"name": "web", "status": "ready", "url": "http://localhost:%d" % (50002 + 3 * n), "port": 50002 + 3 * n}],
            "programs": [], "links": [], "uses": [{"from": "web", "to": "db"}], "operation": None, "error": "",
        }
        w.update(changes)
        self.workspaces[n] = w
        return w

    def env(self, w):
        return ["PATH=/usr/bin:/bin", "PULO_WORKSPACE=" + w["name"],
                "DATABASE_URL=postgres://postgres:s3cret@%s/postgres" % w["services"][0]["address"],
                "REDIS_URL=redis://" + w["services"][1]["address"],
                "GREETING= two  spaces, \"quotes\", 'more' and \u00e9 "]

    # Serving.

    def __enter__(self):
        fake = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def address_string(self):
                return "local"

            def answer(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length)) if length else None
                url = urlparse(self.path)
                try:
                    with fake.lock:
                        fake.requests.append((self.command, url.path, body))
                        status, reply = fake.route(self.command, url.path, parse_qs(url.query), body)
                except Refused as r:
                    status = STATUS.get(r.code, 409)
                    reply = {"error": {"code": r.code, "message": r.message, "hint": r.hint}}
                if status is None:
                    self.close_connection = True
                    return
                # Raw, not \\u-escaped: the reader must cope with whatever bytes arrive.
                data = json.dumps(reply, ensure_ascii=False).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(data)
                self.close_connection = True

            do_GET = do_POST = do_PUT = do_DELETE = answer

        class Server(socketserver.ThreadingUnixStreamServer):
            daemon_threads = True

        self.server = Server(self.sock, Handler)
        threading.Thread(target=self.server.serve_forever, args=(0.05,), daemon=True).start()
        if os.path.exists(self.agents_path):
            os.unlink(self.agents_path)
        self.listener = socket.socket(socket.AF_UNIX)
        self.listener.bind(self.agents_path)
        self.listener.listen(16)
        threading.Thread(target=self.accept, args=(self.listener,), daemon=True).start()
        return self

    def __exit__(self, *_):
        self.leave()

    def leave(self):
        """Stops answering, as a daemon that was killed does."""
        listener, self.listener = self.listener, None
        if listener:
            listener.close()
            os.unlink(self.agents_path)
        with self.lock:
            for _, conn in self.presence:
                try:
                    conn.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
        server, self.server = self.server, None
        if server:
            server.shutdown()
            server.server_close()
            os.unlink(self.sock)

    # Presence.

    def accept(self, listener):
        while True:
            try:
                conn, _ = listener.accept()
            except OSError:
                return
            threading.Thread(target=self.hold, args=(conn,), daemon=True).start()

    def hold(self, conn):
        line = conn.makefile("rb").readline().decode()
        with self.lock:
            self.hellos.append(line)
            known = line.endswith("\n") and line[:-1].isdigit() and int(line) in self.workspaces
            entry = (int(line), conn) if known else None
            if entry:
                self.presence.append(entry)
        try:
            conn.sendall(b"ok\n" if entry else b"error there is no such island\n")
            while entry and conn.recv(100):
                pass
        except OSError:
            pass
        with self.lock:
            if entry:
                self.presence.remove(entry)
        conn.close()

    def agents(self, n):
        """How many agents are connected to island `n`."""
        with self.lock:
            return sum(1 for w, _ in self.presence if w == n)

    # The API.

    def route(self, method, path, query, body):
        if (method, path) == ("GET", "/v1/status"):
            return 200, {"version": "0.1.0", "pid": self.pid}
        if (method, path) == ("GET", "/v1/overview"):
            project = {"id": 1, "name": self.name, "root": self.root, "trusted": self.trusted, "commands": self.commands}
            islands = [self.show(w) for w in list(self.workspaces.values())]
            others = [dict(project, id=n, name=name) for n, name in self.projects.items()]
            return 200, {"projects": [project, *others], "workspaces": islands}
        if (method, path) == ("GET", "/v1/stats"):
            return 200, self.stats()
        if path == "/v1/settings" and method == "GET":
            return 200, self.kept()
        if path == "/v1/settings" and method == "PUT":
            return 200, self.change(body)
        if (method, path) == ("GET", "/v1/disk"):
            return 200, {"bytes": 7340032000, "free": 48318382080}
        if (method, path) == ("GET", "/v1/ports"):
            return 200, {"ports": self.ports}
        if path == "/v1/tools" or path.startswith("/v1/tools/"):
            return self.tool_route(method, path, body)
        if (method, path) == ("POST", "/v1/projects/open"):
            return 200, self.open(self.want(body, dir=str)["dir"])
        m = re.fullmatch(r"/v1/projects/(\d+)/(trust|workspaces)", path)
        if m:
            if m[1] != "1":
                raise Refused("not_found", "There is no such project.")
            if m[2] == "trust" and method == "POST":
                if self.want(body, commands=list)["commands"] != self.commands:
                    raise Refused("not_trusted", "The commands in pulo.yaml changed.", "Run 'pulo trust' again.")
                self.trusted = True
                return 200, {}
            if m[2] == "workspaces" and method == "GET":
                return 200, {"workspaces": [self.show(w) for w in self.workspaces.values() if w["project"] == 1]}
            if m[2] == "workspaces" and method == "POST":
                order = dict(body) if isinstance(body, dict) else body
                by_agent = self.by_agent(order)
                order = self.want(order, name=str, **{"from": str, "reuse_branch": bool})
                return 202, self.create(order, by_agent)
        m = re.fullmatch(r"/v1/operations/(\d+)", path)
        if m and method == "GET":
            if self.vanish_after is not None:
                if self.vanish_after == 0:
                    threading.Thread(target=self.leave).start()
                    return None, None
                self.vanish_after -= 1
            return 200, self.progress(int(m[1]))
        m = re.fullmatch(r"/v1/projects/1/ci|/v1/workspaces/(\d+)/ci", path)
        if m and method == "POST":
            return 202, self.ci_ask(int(m[1] or 0), self.want(body, job=str, workflow=str))
        if path == "/v1/ci" and method == "GET":
            ws, project = (int(query.get(k, [0])[0]) for k in ("workspace", "project"))
            return 200, {"runs": [r for r in reversed(self.runs) if r["project"] and (not ws or r["workspace"] == ws)
                                  and (not project or r["project"] == project)]}
        if (method, path) == ("POST", "/v1/ci-setup"):
            return 202, self.add_run(project=0, jobs=[])
        if (method, path) == ("GET", "/v1/ci-setup"):
            return 200, self.machine()
        if (method, path) == ("DELETE", "/v1/ci-setup/mac"):
            self.mac = "reuse"
            return 200, self.machine()
        if (method, path) == ("DELETE", "/v1/ci-setup/warm"):
            self.warm = []
            return 200, self.machine()
        m = re.fullmatch(r"/v1/ci/(\d+)(/logs|/stop)?", path)
        if m:
            return self.ci(method, int(m[1]), m[2] or "", query)
        m = re.fullmatch(r"(?:/v1/workspaces/(\d+))?/(?:v1/)?k8s(/start|/stop|/reset|/kubeconfig|/pods|/logs|/apply)?", path)
        if m:
            return self.cluster(method, int(m[1] or 0), m[2] or "", query, body)
        m = re.fullmatch(r"/v1/workspaces/(\d+)(/.*)?", path)
        if m:
            w = self.workspaces.get(int(m[1]))
            if not w:
                raise Refused("not_found", "There is no such island.")
            return self.island(method, w, m[2] or "", query, body)
        raise Refused("not_found", "There is nothing at this address.")

    def tool_route(self, method, path, body):
        if (method, path) == ("GET", "/v1/tools"):
            looking, self.still_looking = self.still_looking > 0, max(0, self.still_looking - 1)
            under_way = next(({"id": j["id"], "tool": j["missing"]["tool"], "project": j["missing"]["project"],
                               "command": j["missing"]["how"]["command"]} for j in self.installs if j["status"] == "running"), None)
            return 200, dict(self.tools, looking=looking, install=under_way)
        if (method, path) == ("POST", "/v1/tools/install"):
            order = self.want(body, tool=str, project=str)
            found = [m for m in self.tools["missing"] if (m["tool"], m["project"]) == (order["tool"], order["project"])]
            if not found:
                raise Refused("not_found", "No trusted project of that name lacks that.", "'pulo doctor' says what is missing.")
            job = {"id": len(self.installs) + 1, "status": "running", "lines": [], "missing": found[0]}
            self.installs.append(job)
            self.install_says(job, "$ " + found[0]["how"]["command"])
            return 202, {k: job[k] for k in ("id", "status", "lines")}
        m = re.fullmatch(r"/v1/tools/install/(\d+)(/stop)?", path)
        if not m or int(m[1]) > len(self.installs):
            raise Refused("not_found", "There is no such install.")
        job = self.installs[int(m[1]) - 1]
        if m[2] and method == "POST":
            job["status"] = "stopped"
        elif job["status"] == "running":
            self.install_says(job, "==> Fetching " + job["missing"]["tool"])
            if self.install_ends:
                job["status"] = self.install_ends
                if job["status"] == "done":
                    self.tools["missing"].remove(job["missing"])
        return 200, {k: job[k] for k in ("id", "status", "lines")}

    def install_says(self, job, line):
        job["lines"].append(line)
        logs = os.path.join(os.path.dirname(self.sock), "logs")
        os.makedirs(logs, exist_ok=True)
        with open(os.path.join(logs, "install-%d.log" % job["id"]), "a") as f:
            f.write(line + "\n")

    def machine(self):
        return {"ready": self.ci_ready, "base_bytes": 512000000 if self.ci_ready else 0, "warm": self.warm, "making": "",
                "mac_ready": self.mac == "ready", "mac_setup": self.mac, "mac_bytes": 36000000000 if self.mac == "ready" else 0,
                "mac_need_mb": 62240, "mac_free_mb": 81920,
                "setup_run": next((r["id"] for r in reversed(self.runs) if not r["project"]
                                   and r["status"] in ("waiting", "preparing", "running")), 0)}

    def ci_ask(self, workspace, order):
        steps = [{"name": "Set up job", "status": "passed", "ms": 900}, {"name": "Test", "status": "running", "ms": 0}]
        jobs = [{"name": "ci/test", "arch": "arm64", "matrix": "", "status": "running", "ms": 0, "steps": steps, "note": "", "id": "test", "workflow": "ci.yml"},
                {"name": "ci/e2e", "arch": "", "matrix": "", "status": "waiting", "ms": 0, "steps": [], "note": "", "id": "e2e", "workflow": "ci.yml"}]
        return self.add_run(workspace=workspace, jobs=jobs, **order)

    def add_run(self, **changes):
        """A run, as it is when asked for: waiting if `run_waits` says why, else preparing."""
        run = {"id": len(self.runs) + 1, "workspace": 0, "project": 1, "job": "", "workflow": "", "status": "waiting" if self.run_waits else "preparing",
               "started_ms": 1765880000000, "ms": 0, "jobs": [], "missing_secrets": [], "error": None,
               "waiting_for": self.run_waits}
        run.update(changes)
        self.runs.append(run)
        return run

    def ci_log(self, run):
        setup = [{"job": "", "step": "setup", "line": "29 of 170 MB"}]
        if not run["project"]:
            return setup
        return setup + [{"job": "ci/test", "step": "Test", "line": line} for line in ("go test ./...", "boom\x1b[31m")]

    def ci(self, method, number, rest, query):
        if not 0 < number <= len(self.runs):
            raise Refused("not_found", "There is no such run.")
        run = self.runs[number - 1]
        if rest == "/stop" and method == "POST":
            if run["status"] in ("waiting", "preparing", "running"):
                run.update(status="stopped", waiting_for="")
                for job in run["jobs"]:
                    job["status"] = "skipped"
                    job["note"] = "The run was stopped." if not job["steps"] else ""
            return 200, run
        if rest == "/logs":
            after = int(query.get("after", [0])[0])
            job = query.get("job", [""])[0]
            lines = self.ci_log(run)
            return 200, {"lines": [x for x in lines[after:] if not job or x["job"].endswith(job)], "next": len(lines)}
        if run["status"] == "waiting" and not self.run_waits:
            run.update(status="preparing", waiting_for="")
        elif run["status"] == "preparing" and self.run_ends:
            run.update(status=self.run_ends, ms=2500)
            if run["jobs"]:
                test, then = run["jobs"]
                test.update(status=self.run_ends, ms=2400)
                test["steps"][1].update(status=self.run_ends, ms=1200)
                then.update(status="passed" if self.run_ends == "passed" else "skipped",
                            note="" if self.run_ends == "passed" else "Needs `test`, which failed.")
        return 200, run

    def cluster_up(self):
        self.k8s.update(state="running", api_port=45000, job="", note="", error="")

    def pod_table(self, ns):
        """`kubectl get pods -o wide`, of one namespace or, with "", of all."""
        rows = [] if ns else ["NAMESPACE   NAME   READY   STATUS   RESTARTS   AGE"]
        if ns:
            rows = ["NAME   READY   STATUS   RESTARTS   AGE"]
        for space, pods in self.pods.items():
            if not ns or space == ns:
                rows += [("" if ns else space + "   ") + "%s   %s   %s   2 (5m ago)   1m" % p for p in pods]
        return "\n".join(rows + self.pod_notes) + "\n"

    def cluster(self, method, number, rest, query, body):
        """`/v1/k8s` (number 0) and `/v1/workspaces/{id}/k8s`. What takes a while is done at once."""
        k = self.k8s
        if method == "GET" and rest == "" and not number:
            return 200, k
        if method == "DELETE" and rest == "" and not number:
            k.update(state="off", kept=False, api_port=0, ports=[], islands=[], disk=None, job="", error="", warning="")
            self.pods = {}
            return 202, k
        if method == "PUT" and rest == "" and not number:
            k["kept"] = self.want(body, kept=bool)["kept"]
            return 200, k
        if method == "POST" and not number and rest in ("/start", "/stop", "/reset"):
            if rest == "/start":
                k["kept"] = self.want(body, kept=bool)["kept"] or k["kept"]
                if self.k8s_holds:
                    k.update(state="starting", job="start", error="")
                else:
                    self.cluster_up()
            elif rest == "/stop":
                k.update(state="stopped", kept=False, api_port=0, ports=[], job="", note="")
            else:
                self.pods = {}
            return 202, k
        if k["state"] != "running":
            raise Refused("workspace_busy", "Kubernetes isn't running yet.", "Start it with 'pulo k8s start'; then try again.")
        if number:
            w = self.workspaces.get(number)
            if not w:
                raise Refused("not_found", "There is no such island.")
            namespace = "%s-%s" % (self.name, w["name"])
            if not any(i["workspace"] == number for i in k["islands"]):
                k["islands"].append({"workspace": number, "island": w["name"], "ns": namespace})
                self.pods.setdefault(namespace, [("web-1", "1/1", "Running")])
            if method == "POST" and rest == "":
                return 200, {"ns": namespace, "kubeconfig": "%s/k8s/kubeconfigs/%s" % (os.path.dirname(self.sock), namespace)}
            if method == "POST" and rest == "/reset":
                self.pods.pop(namespace, None)
                return 202, k
        if method == "GET" and rest == "/kubeconfig" and not number:
            return 200, {"kubeconfig": "apiVersion: v1\nkind: Config\n"}
        if method == "GET" and rest == "/pods":
            return 200, {"code": 0, "output": self.pod_table("%s-%s" % (self.name, w["name"]) if number else "")}
        if method == "GET" and rest == "/logs":
            return 200, {"code": 0, "output": "%s: ready\n" % query.get("pod", [""])[0]}
        if method == "POST" and rest == "/apply":
            self.want(body, manifests=str)
            return 200, {"code": 0, "output": "configmap/x created\n"}
        raise Refused("not_found", "There is nothing at this address.")

    def most(self):
        return {"memory_mb": self.mac_memory >> 20, "cpus": self.cpus}

    def stats(self):
        """Counters that grow with time, a VM and parts for what runs, none for what doesn't."""
        ms = int((time.monotonic() - self.started) * 1000)
        used, reserved = [], 0
        for w in self.workspaces.values():
            if w["status"] not in ("ready", "degraded"):
                used.append({"id": w["id"], "cpu_ms": 0, "memory": 0, "parts": []})
                continue
            vm = {"cpus": self.settings["cpus"], "memory": (500 + 40 * w["id"]) << 20, "memory_limit": 2 << 30}
            reserved += vm["memory_limit"]
            parts = [{"name": s["name"], "kind": "service", "cpu_ms": ms // 50, "memory": 87 << 20, "memory_limit": 512 << 20}
                     for s in w["services"]]
            parts += [{"name": a["name"], "kind": "app", "cpu_ms": ms // 20, "memory": 79 << 20, "memory_limit": 0}
                      for a in w["apps"] if a["status"] != "stopped"]
            parts += [{"name": "run-%d" % p["id"], "kind": "program", "cpu_ms": ms // 100, "memory": 4 << 20, "memory_limit": 0}
                      for p in w["programs"] if p["status"] == "running"]
            used.append({"id": w["id"], "cpu_ms": sum(p["cpu_ms"] for p in parts),
                         "memory": vm["memory"] + sum(p["memory"] for p in parts if p["kind"] != "service"),
                         "vm": vm, "parts": parts})
        return {"at_ms": int(time.time() * 1000), "mac": {"cpus": self.cpus, "memory": self.mac_memory},
                "limit": {"memory": self.settings["memory_mb"] << 20, "reserved": reserved}, "workspaces": used}

    def kept(self):
        running = [w["name"] for w in self.workspaces.values() if w["status"] in ("ready", "degraded")]
        over = running if 2048 * len(running) > self.settings["memory_mb"] else []
        return dict(self.settings, usual=self.usual, most=self.most(), running_over=over)

    def change(self, body):
        least = {"memory_mb": 1024, "cpus": 1, "keep_free_mb": 0, "idle_minutes": 0, "ci_mac_memory_mb": 4096}
        most = {"memory_mb": self.mac_memory >> 20, "cpus": self.cpus, "keep_free_mb": 1 << 30, "idle_minutes": 1 << 20, "ci_mac_memory_mb": self.mac_memory >> 20}
        if not isinstance(body, dict) or not body or set(body) - set(least) or any(type(v) is not int for v in body.values()):
            raise Refused("invalid_request", "The request isn't what was expected: %r" % body)
        for name, value in body.items():
            if not least[name] <= value <= most[name]:
                raise Refused("invalid_request", "%s must be from %d to %d." % (name, least[name], most[name]))
        self.settings.update(body)
        return self.kept()

    def want(self, body, **fields):
        if not isinstance(body, dict) or set(body) != set(fields) or any(type(body[k]) is not t for k, t in fields.items()):
            raise Refused("invalid_request", "The request isn't what was expected: %r" % body)
        return body

    def by_agent(self, order):
        """Takes the optional `by_agent` out of a request."""
        if not isinstance(order, dict):
            return False
        said = order.pop("by_agent", False)
        if type(said) is not bool:
            raise Refused("invalid_request", "by_agent must be true or false.")
        return said

    def open(self, folder):
        inside = [w["name"] for w in self.workspaces.values() if (folder + "/").startswith(w["path"] + "/")]
        return {"project": {"id": 1, "name": self.name, "root": self.root, "trusted": self.trusted, "commands": self.commands},
                "workspace": inside[0] if inside else ""}

    def room(self):
        if self.refuse:
            raise Refused("over_limit", *self.refuse)

    def create(self, order, by_agent):
        self.room()
        name = order["name"]
        if not self.trusted:
            raise Refused("not_trusted", "The commands in pulo.yaml aren't approved yet.", "Run 'pulo trust'.")
        if not re.fullmatch(r"[a-z][a-z0-9-]{0,30}", name):
            raise Refused("invalid_name", "\"%s\" can't be an island name." % name, "Use lower-case letters, digits and dashes.")
        if any(w["name"] == name for w in self.workspaces.values()):
            raise Refused("name_taken", "%s already exists." % name, "Pick another name.")
        return self.begin("create", self.add(name, status="creating", kept=False, by_agent=by_agent))

    def island(self, method, w, rest, query, body):
        if method == "GET":
            if rest == "":
                return 200, self.show(w)
            if rest == "/changes":
                return 200, {"changes": ["file-%d" % i for i in range(w["changes"])]}
            if rest == "/logs":
                count = int(query.get("lines", ["100"])[0])
                start = int(query["after"][0]) if "after" in query else max(0, len(self.stream) - count)
                part = self.stream[start:start + count]
                return 200, {"lines": [{"source": x[0], "at_ms": x[2] if len(x) > 2 else 0, "text": x[1]} for x in part],
                             "next": str(start + len(part)), "sources": sorted({x[0] for x in self.stream})}
            if rest == "/env":
                return 200, {"env": self.env(w)}
            m = re.fullmatch(r"/logs/([A-Za-z0-9._-]+)", rest)
            if m:
                if m[1] not in self.logs:
                    raise Refused("not_found", "%s has no log called %s." % (w["name"], m[1]), "Try an app or a service.")
                lines, path = self.logs[m[1]]
                count = int(query.get("lines", ["100"])[0])
                return 200, {"lines": lines[-count:], "path": path}
        if method == "POST":
            if rest == "/links":
                order = self.want(body, to=int, app=str, name=str)
                other = self.workspaces[order["to"]]
                app = order["app"] or other["apps"][0]["name"]
                url = next(a["url"] for a in other["apps"] if a["name"] == app)
                name = order["name"] or app.upper().replace("-", "_") + "_URL"
                link = {"name": name, "to": other["id"], "island": other["name"], "app": app, "url": url, "status": "ready", "replaces": name == "API_URL"}
                done = self.begin("restart", w)
                w["links"] = [x for x in w["links"] if x["name"] != name] + [link]
                return 202, done
            if rest == "/start":
                left = dict(body) if isinstance(body, dict) else body
                self.by_agent(left)
                self.want(left)
                self.room()
                return 202, self.begin("start", w)
            if rest == "/restart":
                name = self.want(body, name=str)["name"]
                if name not in [x["name"] for x in w["apps"] + w["services"]]:
                    raise Refused("not_found", "%s has nothing called %s." % (w["name"], name), "See 'pulo show'.")
                return 202, self.begin("restart", w)
            if rest == "/ports":
                if body is not None:
                    raise Refused("invalid_request", "This takes no body.")
                return 201, {"port": 41007}
            m = re.fullmatch(r"/programs/(\d+)/stop", rest)
            if m:
                found = [p for p in w["programs"] if p["id"] == int(m[1])]
                if not found:
                    raise Refused("not_found", "%s has no program %s." % (w["name"], m[1]))
                found[0]["status"] = "exited"
                return 200, found[0]
            if rest == "/stop":
                self.want(body)
                return 202, self.begin("stop", w)
            if rest == "/reset":
                self.want(body, code=bool)
                return 202, self.begin("reset", w)
            if rest == "/destroy":
                if w["changes"] and not self.want(body, force=bool)["force"]:
                    raise Refused("uncommitted_changes", "%s has work that would be lost." % w["name"], "Found: file-0. Commit or move it, or use --force.")
                return 202, self.begin("destroy", w)
            if rest == "/run":
                command = self.want(body, command=str)["command"]
                n = len(w["programs"]) + 1
                program = {"id": n, "command": command, "pid": 4000 + n, "port": 50900 + n, "status": "running"}
                w["programs"].append(program)
                return 201, program
        if method == "DELETE" and rest.startswith("/links/"):
            left = [x for x in w["links"] if x["name"] != rest[len("/links/"):]]
            if left == w["links"]:
                raise Refused("not_found", "%s has no link called %s." % (w["name"], rest[len("/links/"):]))
            done = self.begin("restart", w)
            w["links"] = left
            return 202, done
        raise Refused("not_found", "There is nothing at this address.")

    def begin(self, kind, w):
        if w["operation"]:
            raise Refused("workspace_busy", "%s is busy." % w["name"], "Wait for it to finish, then try again.")
        n = len(self.operations) + 1
        self.operations[n] = {"w": w["id"], "kind": kind, "began": time.monotonic()}
        w["operation"] = n
        return self.progress(n)

    def progress(self, n):
        op = self.operations.get(n)
        if not op:
            raise Refused("not_found", "There is no such operation.")
        names = STEPS[op["kind"]]
        failing = self.fail and self.fail[0] in names and names.index(self.fail[0])
        failed = failing is not False and failing is not None
        passed = int((time.monotonic() - op["began"]) / self.step_seconds) if self.step_seconds else len(names)
        last = failing if failed else len(names)
        done = min(passed, last)
        status = "running" if passed < last + (1 if failed else 0) else "failed" if failed else "done"
        steps = []
        for i, name in enumerate(names):
            state = "done" if i < done else "waiting"
            if i == done and status != "done":
                state = "failed" if status == "failed" else "running"
            ms = int(self.step_seconds * 1000) if state in ("done", "failed") else 0
            steps.append({"name": name, "status": state, "detail": self.detail if i == done else "", "ms": ms})
        error = None
        if status == "failed":
            error = {"code": self.fail[1], "message": self.fail[2], "hint": self.fail[3]}
        w = self.workspaces.get(op["w"])
        if w and w["operation"] == n:
            w["status"] = DOING[op["kind"]]
            if status != "running":
                w["operation"] = None
                w["status"] = "failed" if failed else "stopped" if op["kind"] == "stop" else "ready"
                w["error"] = error["message"] if error else ""
                if op["kind"] == "destroy" and not failed:
                    del self.workspaces[w["id"]]
        return {"id": n, "workspace": op["w"], "kind": op["kind"], "status": status, "steps": steps, "error": error,
                "notes": self.notes if status == "done" else []}

    def show(self, w):
        shown = dict(w)
        shown["agents"] += self.agents(w["id"])
        shown["operation"] = self.progress(w["operation"]) if w["operation"] else None
        return shown


if __name__ == "__main__":
    with Fake(sys.argv[1]):
        print("listening", flush=True)
        time.sleep(30)
