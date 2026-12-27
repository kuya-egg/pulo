"""A pretend Pulo daemon: the HTTP API on $PULO_HOME/pulo.sock and nothing behind it.

Used by tests/commands.py. Run it as a program, `fake_daemon.py SOCKET`, to have a process to stop."""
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
    "destroy": ["programs", "box", "worktree", "records"],
}
DOING = {"create": "creating", "start": "creating", "stop": "ready", "reset": "resetting", "destroy": "destroying"}


class Refused(Exception):
    def __init__(self, code, message, hint=""):
        self.code, self.message, self.hint = code, message, hint


class Fake:
    """One project and its workspaces. Change the attributes to shape what happens."""

    def __init__(self, sock, root="/nowhere/notes", pid=None):
        self.sock, self.root, self.pid = sock, root, pid or os.getpid()
        self.name = os.path.basename(root)
        self.trusted = True
        self.commands = ["setup: npm ci", "seed: node db/seed.js", "app web: node server.js"]
        self.workspaces = {}
        self.operations = {}
        self.requests = []          # (method, path, body)
        self.step_seconds = 0.0
        self.detail = ""
        self.fail = None            # (step name, code, message, hint)
        self.notes = []
        self.vanish_after = None    # operation reads before the daemon goes away
        self.ports = []
        self.logs = {}              # name -> (lines, path)
        self.lock = threading.RLock()
        self.server = None

    # What a test sets up.

    def add(self, name, **changes):
        n = len(self.workspaces) + 1
        w = {
            "id": n, "project": 1, "name": name, "status": "ready", "branch": "pulo/" + name,
            "path": "%s/worktrees/%s/%s" % (os.path.dirname(self.sock), self.name, name), "kept": True, "agents": 0,
            "changes": 0,
            "services": [{"name": "db", "status": "ready", "address": "127.0.0.1:%d" % (50000 + 3 * n)},
                         {"name": "cache", "status": "ready", "address": "127.0.0.1:%d" % (50001 + 3 * n)}],
            "apps": [{"name": "web", "status": "ready", "url": "http://localhost:%d" % (50002 + 3 * n), "port": 50002 + 3 * n}],
            "programs": [], "operation": None, "error": "",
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

            do_GET = do_POST = answer

        class Server(socketserver.ThreadingUnixStreamServer):
            daemon_threads = True

        self.server = Server(self.sock, Handler)
        threading.Thread(target=self.server.serve_forever, args=(0.05,), daemon=True).start()
        return self

    def __exit__(self, *_):
        self.leave()

    def leave(self):
        """Stops answering, as a daemon that was killed does."""
        server, self.server = self.server, None
        if server:
            server.shutdown()
            server.server_close()
            os.unlink(self.sock)

    # The API.

    def route(self, method, path, query, body):
        if (method, path) == ("GET", "/v1/status"):
            return 200, {"version": "0.1.0", "pid": self.pid}
        if (method, path) == ("GET", "/v1/ports"):
            return 200, {"ports": self.ports}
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
                return 200, {"workspaces": [self.show(w) for w in self.workspaces.values()]}
            if m[2] == "workspaces" and method == "POST":
                return 202, self.create(self.want(body, name=str, **{"from": str, "reuse_branch": bool}))
        m = re.fullmatch(r"/v1/operations/(\d+)", path)
        if m and method == "GET":
            if self.vanish_after is not None:
                if self.vanish_after == 0:
                    threading.Thread(target=self.leave).start()
                    return None, None
                self.vanish_after -= 1
            return 200, self.progress(int(m[1]))
        m = re.fullmatch(r"/v1/workspaces/(\d+)(/.*)?", path)
        if m:
            w = self.workspaces.get(int(m[1]))
            if not w:
                raise Refused("not_found", "There is no such workspace.")
            return self.workspace(method, w, m[2] or "", query, body)
        raise Refused("not_found", "There is nothing at this address.")

    def want(self, body, **fields):
        if not isinstance(body, dict) or set(body) != set(fields) or any(type(body[k]) is not t for k, t in fields.items()):
            raise Refused("invalid_request", "The request isn't what was expected: %r" % body)
        return body

    def open(self, folder):
        inside = [w["name"] for w in self.workspaces.values() if (folder + "/").startswith(w["path"] + "/")]
        return {"project": {"id": 1, "name": self.name, "root": self.root, "trusted": self.trusted, "commands": self.commands},
                "workspace": inside[0] if inside else ""}

    def create(self, order):
        name = order["name"]
        if not self.trusted:
            raise Refused("not_trusted", "The commands in pulo.yaml aren't approved yet.", "Run 'pulo trust'.")
        if not re.fullmatch(r"[a-z][a-z0-9-]{0,30}", name):
            raise Refused("invalid_name", "\"%s\" can't be a workspace name." % name, "Use lower-case letters, digits and dashes.")
        if any(w["name"] == name for w in self.workspaces.values()):
            raise Refused("name_taken", "%s already exists." % name, "Pick another name.")
        return self.begin("create", self.add(name, status="creating"))

    def workspace(self, method, w, rest, query, body):
        if method == "GET":
            if rest == "":
                return 200, self.show(w)
            if rest == "/changes":
                return 200, {"changes": ["file-%d" % i for i in range(w["changes"])]}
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
            if rest in ("/start", "/stop"):
                self.want(body)
                return 202, self.begin(rest[1:], w)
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
        shown["operation"] = self.progress(w["operation"]) if w["operation"] else None
        return shown


if __name__ == "__main__":
    with Fake(sys.argv[1]):
        print("listening", flush=True)
        time.sleep(30)
