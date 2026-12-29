#!/usr/bin/env python3
"""`pulo import` and `pulo export compose` on the Compose files in tests/compose, hostile ones
included. No daemon, VM, Docker or network. Build first: tools/build.sh. PULO_BIN names another binary."""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
PULO = os.path.abspath(os.environ.get("PULO_BIN", os.path.join(ROOT, "dist", "pulo")))
FIXTURES = os.path.join(ROOT, "tests", "compose")
DIGEST = "sha256:" + "a" * 64
homes = []


class Project:
    def __init__(self, fixture=None, **files):
        self.dir = os.path.realpath(tempfile.mkdtemp(prefix="pulo-cmp.", dir="/tmp"))
        homes.append(self.dir)
        subprocess.run(["git", "init", "-q", self.dir], check=True)
        if fixture:
            shutil.copy(os.path.join(FIXTURES, fixture + ".yaml"), self.path("compose.yaml"))
        for name, text in files.items():
            self.write(name, text)

    def path(self, name):
        return os.path.join(self.dir, name)

    def write(self, name, text):
        os.makedirs(os.path.dirname(self.path(name)), exist_ok=True)
        with open(self.path(name), "w") as f:
            f.write(text)

    def read(self, name):
        with open(self.path(name)) as f:
            return f.read()

    def run(self, *args, code=0):
        env = dict(os.environ, PULO_HOME=self.path(".home"))
        done = subprocess.run([PULO, *args], env=env, cwd=self.dir, stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, timeout=20)
        assert done.returncode == code, "pulo %s: exit %d, wanted %d\n%s%s" % (
            " ".join(args), done.returncode, code, done.stdout, done.stderr)
        return done.stdout + done.stderr

    def imported(self, *args):
        said = self.run("import", "compose.yaml", *args)
        return self.read("pulo.yaml"), said

    def export(self, *args, code=0):
        images = re.findall(r'^    image: "?([^"\n]+)"?$', self.read("pulo.yaml"), re.M)
        self.write("pulo.lock", json.dumps({"images": [{"image": i, "digest": DIGEST} for i in images]}))
        said = self.run("export", "compose", *args, code=code)
        return said


def has(text, *parts):
    for part in parts:
        assert part in text, "missing %r in:\n%s" % (part, text)


def lacks(text, *parts):
    for part in parts:
        assert part not in text, "%r should not be in:\n%s" % (part, text)


def exported(p, *secrets):
    """What every export must hold to."""
    p.export("--ci", "github")
    compose, env, test = p.read("deploy/compose.yaml"), p.read("deploy/.env.example"), p.read("deploy/test.sh")
    lacks(compose + env + test, *secrets)
    has(compose, "cap_drop: [ALL]", "no-new-privileges:true", "max-size")
    for block in re.split(r"\n  (?=[a-z][a-z0-9-]*:\n    <<)", compose.split("\nservices:")[1].split("\nnetworks:")[0])[1:]:
        has(block, "mem_limit", "pids_limit")
        if '    image: "' in block:
            has(block, "networks: [private]", DIGEST)
            lacks(block, "ports:")
        else:
            has(block, "_IMAGE:?", 'ports: ["127.0.0.1:')
    for name in re.findall(r"\$\{([A-Z0-9_]+):\?", compose):
        assert re.search("^%s=$" % name, env, re.M), name
    subprocess.run(["sh", "-n", p.path("deploy/test.sh")], check=True)
    assert os.access(p.path("deploy/test.sh"), os.X_OK)
    has(p.read(".github/workflows/pulo-compose.yml"), "sh deploy/test.sh")
    return compose, env, test


def case_shop():
    p = Project("shop", **{".env": "DB_PASSWORD=shop-password-1\n", "api/x": ""})
    yaml, said = p.imported()
    has(yaml, 'image: "postgres:17-alpine"', 'data: "/var/lib/postgresql/data"', 'ready: "pg_isready -U postgres"',
        'POSTGRES_PASSWORD: "${secret.db_password}"', "postgres://postgres:${secret.db_password}@${services.db.address}/shop",
        'REDIS_URL: "redis://${services.cache.address}/0"', 'dir: "api"', "needs: [db, cache]", "FILL IN", "port: 6379")
    lacks(yaml + said, "shop-password-1")
    compose, env, test = exported(p, "shop-password-1")
    has(compose, "postgres://postgres:${DB_PASSWORD:?", "@db:5432/shop", "redis://cache:6379/0", "pg_isready -h 127.0.0.1 -U postgres",
        "db-data:/var/lib/postgresql/data", "valkey-cli ping", "depends_on:", "A cache only", "tmpfs: [/data]")
    has(env, "API_IMAGE=", "DB_PASSWORD=")


def case_long():
    p = Project("long", **{"web.env": "COLOR=blue\n# c\nexport SIZE='big one'\n", "web/x": "", "schema/a.sql": ""})
    yaml, said = p.imported()
    has(yaml, "name: long-forms", "port: 3306", 'data: "/var/lib/mysql"', "memory: 1024m", 'ready: "mysqladmin ping -h 127.0.0.1"',
        'MYSQL_ROOT_PASSWORD: "${secret.mysql_root_password}"', 'DB_PASSWORD: "${secret.mysql_root_password}"',
        'DB_HOST: "${services.store.host}"', 'DB_PORT: "${services.store.port}"', 'COLOR: "blue"', 'SIZE: "big one"',
        'health: "/ready"', "needs: [store]", 'dir: "web"')
    has(said, "missing.env couldn't be read", "/docker-entrypoint-initdb.d", "tmpfs", "deploy")
    lacks(yaml + said, "rootpw-secret-9")
    exported(p, "rootpw-secret-9")


def case_anchors():
    p = Project("anchors")
    yaml, said = p.imported()
    has(yaml, "memory: 287m", 'MEILI_MASTER_KEY: "${secret.meili_master_key}"', 'MEILI_KEY: "${secret.meili_master_key}"',
        'QUEUE: "jobs"', 'NODE_ENV: "production"', "${services.search.address}", "  api:\n", "  worker:\n")
    lacks(yaml + said, "master-key-0123456789")
    exported(p, "master-key-0123456789")


SECRETS = ["pg-password-777", "smtp-password-888", "provider-key-999", "sk_live_abcdef123456", "session-secret-555",
           "elsewhere-pw-444", "ghp_from_dotenv", "webhook-secret-333"]


def keys(ignored):
    p = Project("keys", **{".env": "PGPW=pg-password-777\nGITHUB_TOKEN=ghp_from_dotenv\n",
                           "keys.env": "WEBHOOK_SECRET=webhook-secret-333\nREGION=eu\n"})
    if ignored is not None:
        p.write(".env.local", "X=1\n")
        p.write(".gitignore", ".env.local\n" if ignored else "other\n")
    return p


def case_keys():
    p = keys(True)
    yaml, said = p.imported()
    has(yaml, "copy: [.env.local]", 'POSTGRES_PASSWORD: "${secret.postgres_password}"',
        "postgres://postgres:${secret.postgres_password}@${services.db.address}/app", 'AUTH_TOKEN_TTL: "3600"', 'REGION: "eu"')
    assert yaml.count("${secret.") == 3, yaml
    lacks(yaml, "STRIPE_SECRET_KEY", "SESSION_SECRET", "GITHUB_TOKEN", "LEGACY_DB", "WEBHOOK_SECRET", "SMTP_PASSWORD", "PROVIDER_API_KEY")
    lacks(yaml + said, *SECRETS)
    for name in ["STRIPE_SECRET_KEY", "SESSION_SECRET", "GITHUB_TOKEN", "LEGACY_DB", "WEBHOOK_SECRET", "SMTP_PASSWORD", "PROVIDER_API_KEY"]:
        assert re.search(r"compose.yaml:\d+  services\.\w+\.environment\.%s was left out" % name, said), (name, said)
    has(said, "Put it in .env.local, which `repo.copy` brings")
    p = keys(False)
    yaml, said = p.imported()
    lacks(yaml, "copy:")
    has(said, "Git doesn't ignore .env.local")
    p = keys(None)
    yaml, said = p.imported()
    lacks(yaml, "copy:")
    has(said, "add that file to .gitignore")


def case_stack():
    p = Project("stack", **{"job/x": ""})
    yaml, said = p.imported()
    has(yaml, "  mongo-db:\n", "  rabbit-mq:\n", "  console-svc:\n", "port: 27017", 'data: "/data/db"', "port: 5672",
        "mongodb://root:${secret.mongo_initdb_root_password}@${services.mongo-db.address}", "${services.rabbit-mq.address}",
        "needs: [mongo-db, rabbit-mq]")
    lacks(yaml, "debug")
    has(said, "profile", "udp", "port range", "privileged", "second data folder", "also uses port 15672", "wasn't converted")
    lacks(yaml + said, "mongo-pass-1234")
    compose, _, _ = exported(p, "mongo-pass-1234")
    has(compose, "mongosh", "amqp://rabbit-mq:5672")


def refused(name, why, **files):
    p = Project(name, **files)
    said = p.run("import", "compose.yaml", code=1)
    has(said, why)
    assert not os.path.exists(p.path("pulo.yaml")), name
    return said


def case_hostile_bomb():
    refused("hostile-bomb", "expands into too much")


def case_hostile_cycle():
    refused("hostile-cycle", "refers to itself")
    refused("hostile-merge", "refers to itself")


def case_hostile_size():
    refused("hostile-deep", "isn't valid YAML")
    refused(None, "larger than 512 KB", **{"compose.yaml": "services:\n  a:\n    image: x\n#" + "x" * 600000})
    lacks(refused("hostile-broken", "isn't valid YAML"), "hunter2")


def case_hostile_files():
    p = Project("hostile-outside")
    yaml, said = p.imported()
    has(said, "outside the project, so it wasn't read", "builds from outside the project", "include", "extends")
    lacks(yaml + said, "root:", "localhost\t")
    os.remove(p.path("pulo.yaml"))
    os.symlink("/etc/passwd", p.path("link.env"))
    lacks(p.run("import", "compose.yaml", code=1), "root:")
    assert not os.path.exists(p.path("pulo.yaml"))
    p = Project()
    os.symlink("/etc/hosts", p.path("compose.yaml"))
    has(p.run("import", "compose.yaml", code=1), "outside this project")
    has(p.run("import", "/etc/hosts", code=1), "outside this project")
    p = Project(**{"compose.yaml": "services:\n  a:\n    image: x\n    env_file: pipe.env\n"})
    os.mkfifo(p.path("pipe.env"))
    has(p.run("import", "compose.yaml", code=1), "isn't a file")


def case_hostile_text():
    p = Project("hostile-injection")
    yaml, said = p.imported()
    for line in yaml.splitlines():
        assert not line.lstrip().startswith(("ready: touch", "run: touch", "version: 2")), yaml
    lacks(yaml, "${secret.stolen}", "BAD KEY")
    assert not os.path.exists("/tmp/pwned")
    exported(p)


def case_overwrite():
    p = Project("shop", **{".env": "DB_PASSWORD=shop-password-1\n", "api/x": ""})
    mine = "version: 1\nname: mine\nservices:\n  db:\n    image: postgres:18\n    env:\n      POSTGRES_PASSWORD: typed-by-me-1\n"
    p.write("pulo.yaml", mine)
    said = p.run("import", "compose.yaml", code=4)
    has(said, "- name: mine", "***", "--yes")
    lacks(said, "typed-by-me-1")
    assert p.read("pulo.yaml") == mine
    shown = json.loads(p.run("import", "compose.yaml", "--json", code=4).split("\nerror:")[0])
    assert shown["written"] is False and shown["diff"], shown
    p.run("import", "compose.yaml", "--yes")
    has(p.run("import", "compose.yaml"), "already says this")
    p.export()
    has(p.export(), "Unchanged deploy/compose.yaml")
    edited = p.read("deploy/compose.yaml") + "# mine\n"
    p.write("deploy/compose.yaml", edited)
    p.write("deploy/test.sh", "#!/bin/sh\n")
    has(p.export(code=4), "- # mine", "nothing was written")
    assert p.read("deploy/compose.yaml") == edited and p.read("deploy/test.sh") == "#!/bin/sh\n"
    p.export("--yes")
    lacks(p.read("deploy/compose.yaml"), "# mine")
    os.remove(p.path("deploy/compose.yaml"))
    os.symlink("/tmp/pulo-cmp-elsewhere", p.path("deploy/compose.yaml"))
    has(p.export("--yes", code=1), "isn't a plain file")
    assert not os.path.exists("/tmp/pulo-cmp-elsewhere")


def case_literal_passwords():
    p = Project()
    p.write("pulo.yaml", "version: 1\nname: lit\nservices:\n  db:\n    image: postgres:18\n    env:\n      POSTGRES_PASSWORD: written-out-1\n"
            "    ready: PGPASSWORD=written-out-1 psql -c 'select 1'\nenv:\n  DATABASE_URL: postgres://u:written-out-1@${services.db.address}/a\n"
            "  PRICE: cost$5\napps:\n  web:\n    run: x\n")
    compose, env, test = exported(p, "written-out-1")
    has(compose, "cost$$5", "db:5432", "pg_isready")
    assert compose.count("${POSTGRES_PASSWORD:?") == 2, compose


if __name__ == "__main__":
    cases = {name[5:]: fn for name, fn in globals().items() if name.startswith("case_")}
    failed = 0
    for name in sys.argv[1:] or cases:
        try:
            cases[name]()
            print("ok   ", name)
        except Exception as e:
            failed += 1
            print("FAIL ", name, "\n", e)
    for home in homes:
        shutil.rmtree(home, ignore_errors=True)
    sys.exit(1 if failed else 0)
