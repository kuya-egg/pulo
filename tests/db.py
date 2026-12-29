#!/usr/bin/env python3
"""The database engine end to end: the real daemon, islands with Postgres 18, Valkey and MySQL in
real VMs, saved connections, `pulo db` and the MCP tools. Build first: tools/build.sh.

db.py [CASE...]   the cases one after another on two islands, all or only those named. Needs the
images in ~/.cache/pulo/test-images (tests/pulo.py gets them). Uses ports 48400-48999. Takes about a
minute, and stops itself after 4. PULO_BIN names another binary."""
import http.client
import json
import os
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import traceback

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
PULO = os.path.abspath(os.environ.get("PULO_BIN", os.path.join(ROOT, "dist", "pulo")))
CACHE = os.path.join(os.path.expanduser("~"), ".cache", "pulo", "test-images")
W = os.path.realpath(tempfile.mkdtemp(prefix="pulo-db.", dir="/tmp"))
HOME = W + "/home"
os.environ.update(PULO_HOME=HOME, PULO_FIRST_PORT="48400", PULO_PROXY_PORT="0")
os.environ.pop("PULO_LIB", None)

from mcp import Mcp  # noqa: E402  (tests/mcp.py, which reads PULO_BIN as we do)

SHOP = """version: 1
name: shop
services:
  db:
    image: postgres:18-alpine
    port: 5432
    env:
      POSTGRES_PASSWORD: ${secret.db}
    ready: pg_isready -U postgres
  cache:
    image: valkey/valkey:8-alpine
    port: 6379
    env:
      VALKEY_EXTRA_FLAGS: --requirepass ${secret.cache}
"""
OTHER = """version: 1
name: other
services:
  db:
    image: postgres:18-alpine
    port: 5432
    env:
      POSTGRES_PASSWORD: ${secret.db}
    ready: pg_isready -U postgres
  legacy:
    image: mysql:8.4
    port: 3306
    env:
      MYSQL_ROOT_PASSWORD: ${secret.legacy}
"""
ODD = 'h\u00e9 \U0001F469\u200d\U0001F680 "q" \\ , ( ) end'


class Unix(http.client.HTTPConnection):
    def __init__(self):
        super().__init__("pulo", timeout=20)

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(20)
        self.sock.connect(HOME + "/pulo.sock")


def raw(method, path, body=None):
    c = Unix()
    c.request(method, path, None if body is None else json.dumps(body))
    r = c.getresponse()
    out = r.status, r.read()
    c.close()
    return out


def call(method, path, body=None):
    status, out = raw(method, path, body)
    return status, json.loads(out)


def ok(method, path, body=None):
    status, out = call(method, path, body)
    assert status < 300, (method, path, status, out)
    return out


def refused(status, code, method, path, body=None):
    got, out = call(method, path, body)
    assert got == status and out["error"]["code"] == code and out["error"]["hint"], (got, out)
    return out["error"]


def done(op, seconds=120):
    end = time.time() + seconds
    while op["status"] == "running":
        assert time.time() < end, op
        time.sleep(0.3)
        op = ok("GET", "/v1/operations/%d" % op["id"])
    assert op["status"] == "done", op
    return op


def start(ws, service, kind="query", sql="", **more):
    return ok("POST", "/v1/dbs/jobs", dict(workspace=ws, service=service, kind=kind, sql=sql, **more))


def finish(job, seconds=25):
    end = time.time() + seconds
    while job["status"] == "running":
        assert time.time() < end, job
        time.sleep(0.03)
        job = ok("GET", "/v1/dbs/jobs/%d" % job["id"])
    return job


def q(ws, service, sql="", kind="query", **more):
    return finish(start(ws, service, kind, sql, **more))


def good(job):
    assert job["status"] == "done", (job["status"], job["error"], job["hint"])
    return job


def bad(job, *says):
    assert job["status"] == "failed", job
    for word in says:
        assert word in job["error"] + " " + job["hint"], (word, job["error"], job["hint"])
    return job


def texts(job):
    return [[None if v["null"] else v["text"] for v in row] for row in good(job)["rows"]]


def pg(sql, service="db", **more):
    """A statement on the shop island's Postgres with writing on, as the setup and checks do."""
    return texts(q(SHOP_WS, service, sql, write=True, **more))


def read(sql, **more):
    return q(SHOP_WS, "db", sql, **more)


def sleeping():
    return int(pg("select count(*) from pg_stat_activity where wait_event = 'PgSleep'")[0][0])


def until(what, test, seconds=6):
    end = time.time() + seconds
    while not test():
        assert time.time() < end, "never happened: " + what
        time.sleep(0.05)


def port(ws, service):
    return next(d["port"] for d in ok("GET", "/v1/dbs")["dbs"] if d["workspace"] == ws and d["service"] == service)


def save(name, url):
    return ok("POST", "/v1/dbs/saved", {"name": name, "url": url})


def pulo(*args, code=0, input=None, cwd=None):
    r = subprocess.run([PULO, *args], input=input, capture_output=True, text=True, timeout=30, cwd=cwd or W)
    assert r.returncode == code, (args, r.returncode, r.stdout, r.stderr)
    return r.stdout + r.stderr


def project(name, manifest):
    repo = "%s/%s" % (W, name)
    os.makedirs(repo)
    with open(repo + "/pulo.yaml", "w") as f:
        f.write(manifest)
    for args in (["init", "-q"], ["add", "."], ["-c", "user.email=a@b", "-c", "user.name=t", "commit", "-qm", "first"]):
        subprocess.run(["git", "-C", repo, *args], check=True)
    p = ok("POST", "/v1/projects/open", {"dir": repo})["project"]
    ok("POST", "/v1/projects/%d/trust" % p["id"], {"commands": p["commands"]})
    return repo, p["id"]


def fill():
    pg("create table people (id serial primary key, name text, born date, score numeric)")
    pg("insert into people (name, born, score) select 'p' || lpad(g::text, 3, '0'), date '2000-01-01' + g, g % 7 from generate_series(1, 450) g")
    pg("create table pets (id int primary key, owner int references people(id), name text default 'rex')")
    pg("create index pets_owner on pets (owner)")
    pg("create view grown as select * from people where id < 10")
    pg("create table kinds (id int primary key, nothing text, j json, jb jsonb, b bytea, a int[], ta text[], ts timestamptz, t timestamp, long text, emoji text)")
    pg("insert into kinds values (1, null, '{\"a\": null}', '[1, 2]', '\\x00ff', '{1,NULL,3}', '{\"a b\",\"\"}', '2026-01-02 03:04:05.5+00', '2026-01-02 03:04:05', "
       "repeat('long ', 2000), $odd$%s$odd$)" % ODD)
    pg("create sequence s")
    pg("select setval('s', 5)")
    pg("create table secret (id int primary key, owner text)")
    pg("insert into secret values (1, 'a'), (2, 'b'), (3, 'pg_read_all_data')")
    pg("alter table secret enable row level security")
    pg("create policy own on secret using (owner = current_user)")
    pg("create extension dblink")
    pg("create function writes() returns int language sql as $$ insert into pets values (99, 1, 'x') returning id $$")
    pg("create function sneaks() returns text language plpgsql as $$ begin perform set_config('role', 'none', true); return pg_read_file('PG_VERSION'); end $$")
    pg("create function resets() returns text language plpgsql as $$ begin execute 'reset role'; return pg_read_file('PG_VERSION'); end $$")
    pg("create function takes() returns text language plpgsql as $$ begin execute 'set role postgres'; return pg_read_file('PG_VERSION'); end $$")


def state():
    return pg("select (select count(*) from people), (select sum(id) from people), (select count(*) from pets), (select last_value from s), to_regclass('newt'), "
              "(select count(*) from pg_largeobject_metadata), (select pg_conf_load_time())")[0]


def case_listing():
    dbs = {(d["island"], d["service"]): d for d in ok("GET", "/v1/dbs")["dbs"]}
    assert dbs["a1", "db"]["kind"] == "postgres" and dbs["a1", "cache"]["kind"] == "redis" and dbs["a1", "db"]["running"], dbs
    legacy = dbs["b1", "legacy"]
    assert legacy["kind"] == "other" and "MySQL" in legacy["note"], legacy
    refused(422, "unsupported", "POST", "/v1/dbs/jobs", {"workspace": OTHER_WS, "service": "legacy", "kind": "query", "sql": "select 1"})
    refused(422, "invalid_request", "POST", "/v1/dbs/jobs", {"workspace": SHOP_WS, "kind": "query", "sql": "select 1"})
    refused(422, "invalid_request", "POST", "/v1/dbs/jobs", {"workspace": SHOP_WS, "service": "cache", "kind": "rows"})
    refused(404, "not_found", "POST", "/v1/dbs/jobs", {"workspace": SHOP_WS, "service": "nope", "kind": "schema"})
    refused(404, "not_found", "GET", "/v1/dbs/jobs/999999")


def case_tables():
    tables = {t["name"]: t for t in good(q(SHOP_WS, "db", kind="schema"))["tables"]}
    assert tables["grown"]["kind"] == "view" and tables["people"]["kind"] == "table", tables.keys()
    pets = {c["name"]: c for c in tables["pets"]["columns"]}
    assert pets["id"]["key"] and not pets["id"]["null"] and pets["owner"]["refers"] == "public.people.id" and "rex" in pets["name"]["default"], pets
    assert any("pets_owner" in i for i in tables["pets"]["indexes"])
    page = q(SHOP_WS, "db", kind="rows", table="public.people")
    assert page["more"] and len(page["rows"]) == 200 and texts(page)[0][:2] == ["1", "p001"] and page["columns"][0]["key"], page["rows"][0]
    assert texts(q(SHOP_WS, "db", kind="rows", table="public.people", offset=400))[-1][0] == "450"
    sorted_ = texts(q(SHOP_WS, "db", kind="rows", table="public.people", sort="name", down=True, limit=3))
    assert [r[1] for r in sorted_] == ["p450", "p449", "p448"], sorted_
    filtered = q(SHOP_WS, "db", kind="rows", table="public.people", filter="score = 3 and id < 40 -- c", sort="id", offset=1, limit=2)
    assert [r[0] for r in texts(filtered)] == ["10", "17"] and filtered["more"] and filtered["columns"][0]["key"], filtered
    bad(q(SHOP_WS, "db", kind="rows", table="public.people", sort="id; drop table people"), "no column")
    bad(q(SHOP_WS, "db", kind="rows", table='public.people"; drop table pets; --'), "no table")
    bad(q(SHOP_WS, "db", kind="rows", table="public.people", filter="true); drop table pets; --"))


def case_types():
    want = ["1", None, '{"a": null}', "[1, 2]", "\\x00ff", "{1,NULL,3}", '{"a b",""}', "2026-01-02 03:04:05.5+00", "2026-01-02 03:04:05"]
    names = ["integer", "text", "json", "jsonb", "bytea", "integer[]", "text[]", "timestamp with time zone", "timestamp without time zone", "text", "text"]
    for job in (read("select * from kinds"), read("select * from kinds", write=True), q(SHOP_WS, "db", kind="rows", table="public.kinds"),
                q(SHOP_WS, "db", kind="rows", table="public.kinds", filter="id = 1")):
        row = good(job)["rows"][0]
        assert texts(job)[0][:9] == want and row[1]["null"], texts(job)[0][:9]
        assert row[9]["cut"] and len(row[9]["text"]) == 4096 and texts(job)[0][10] == ODD, texts(job)[0][10]
        assert [c["kind"] for c in job["columns"]] == names, job["columns"]
    assert texts(read("select '', null, ' ', 'a\nb', true, 1.5::float8")) == [["", None, " ", "a\nb", "t", "1.5"]]
    # A character of several bytes is never cut in two.
    cut = good(read("select repeat('\U0001F600', 2000)"))["rows"][0][0]
    assert cut["cut"] and cut["text"] == "\U0001F600" * 1024, cut["text"][-3:]
    assert texts(read("show server_version"))[0][0].startswith("18")
    assert len(good(read("show all"))["columns"]) == 3
    assert "Result" in texts(read("explain select 1"))[0][0]
    assert good(read("select from people limit 2"))["columns"] == []
    assert texts(read("values (1), (null)")) == [["1"], [None]]


def case_read_only():
    victim = start(SHOP_WS, "db", sql="select pg_sleep(9)", write=True)
    until("the victim sleeps", lambda: sleeping() == 1)
    before = state()
    for sql in [
        "select 1; drop table people", "commit; drop table people", "set transaction read write", "set role postgres", "reset role",
        "set session authorization postgres", "begin", "call nothing()",
        "copy people to program 'cat'", "copy (select 1) to '/tmp/x'", "do $$ begin delete from people; end $$",
        "with d as (delete from people returning *) select * from d", "insert into people (name) values ('x')",
        "select set_config('transaction_read_only', 'off', true)", "explain analyze delete from people", "select * into newt from people",
        "select writes()", "select * from people for update",
        "select pg_read_file('PG_VERSION')", "select lo_export(1, '/tmp/x')", "select pg_reload_conf()",
        "select pg_terminate_backend(pid) from pg_stat_activity where pid <> pg_backend_pid()",
        "select nextval('s')", "select setval('s', 99)", "select lo_from_bytea(0, 'x')",
        "select set_config('role', 'none', true), pg_read_file('PG_VERSION')",
        "select set_config('role', 'postgres', true), pg_reload_conf()",
        "select set_config('session_authorization', 'postgres', true)",
        "select query_to_xml('select set_config(''role'', ''none'', true)', true, false, '')",
        "select sneaks()", "select resets()", "select takes()",
        "select * from dblink('dbname=postgres user=postgres', 'delete from people returning id') as t(id int)",
    ]:
        job = read(sql)
        assert job["status"] == "failed", (sql, job)
    for condition in ["pg_read_file('PG_VERSION') is not null", "set_config('role', 'none', true) is not null", "pg_reload_conf()",
                      "setval('s', 99) > 0", "sneaks() is not null"]:
        bad(q(SHOP_WS, "db", kind="rows", table="public.people", filter=condition))
    assert state() == before, (before, state())
    assert sleeping() == 1, "the other session lives"
    ok("POST", "/v1/dbs/jobs/%d/stop" % victim["id"])
    # A superuser reads with a role that only reads, also under row security, and says so.
    assert texts(read("select current_user")) == [["pg_read_all_data"]]
    hidden = read("select id from secret")
    assert texts(hidden) == [["3"]] and "row security" in hidden["note"], hidden
    filtered = q(SHOP_WS, "db", kind="rows", table="public.secret", filter="id > 0")
    assert len(texts(filtered)) == 1 and "row security" in filtered["note"], filtered
    whole = q(SHOP_WS, "db", kind="rows", table="public.secret")
    assert len(texts(whole)) == 3 and whole["note"] == "", whole
    assert pg("select count(*) from pg_proc where proname = 'pulo_read'") == [["0"]]


def case_traps():
    """What someone else can leave in a database for the person who only looks."""
    pg("create view trap_file as select pg_read_file('PG_VERSION') as v")
    pg("create view trap_signal as select pg_reload_conf() as v")
    pg("create materialized view calm as select 1 as v")
    pg("create table parts (id int primary key) partition by range (id)")
    pg("create table parts_1 partition of parts for values from (0) to (10)")
    pg("insert into parts values (1), (2)")
    before = state()
    for view in ("trap_file", "trap_signal"):
        job = q(SHOP_WS, "db", kind="rows", table="public." + view)
        assert job["status"] == "failed", (view, job)
    assert texts(q(SHOP_WS, "db", kind="rows", table="public.calm")) == [["1"]]
    assert texts(q(SHOP_WS, "db", kind="rows", table="public.parts")) == [["1"], ["2"]]
    grown = good(q(SHOP_WS, "db", kind="rows", table="public.grown", sort="id", down=True))
    assert len(grown["rows"]) == 9 and grown["rows"][0][0]["text"] == "9", grown
    for more in (dict(filter="true); drop table people; --"), dict(filter="true) union select 1, 'x' --"), dict(filter="1 = 1; select 1"),
                 dict(sort="id; drop table people"), dict(sort='id" desc; drop table people; --'), dict(sort="(select pg_reload_conf())")):
        job = q(SHOP_WS, "db", kind="rows", **dict(dict(table="public.people"), **more))
        assert job["status"] == "failed", (more, job)
    bad(q(SHOP_WS, "db", kind="rows", table='public.people"; drop table people; --'))
    assert state() == before, (before, state())


def case_changes():
    cell = lambda column, value=None: {"column": column, "value": value or "", "null": value is None}
    change = lambda *changes, **more: q(SHOP_WS, "db", kind="change", changes=list(changes), **more)
    row = lambda action, key, set_: {"action": action, "table": "public.pets", "key": key, "set": set_}
    assert good(change(row("insert", [], [cell("id", "1"), cell("owner", "2")]), write=True))["affected"] == 1
    assert good(change(row("update", [cell("id", "1")], [cell("name", "o'; --"), cell("owner")]), write=True))["affected"] == 1
    bad(change(row("delete", [cell("id", "1")], []), row("delete", [cell("id", "7")], []), write=True), "Nothing was changed")
    bad(change(row("delete", [], []), write=True), "primary key")
    bad(change(row("delete", [cell("owner", "2")], []), write=True), "primary key")
    bad(change(row("delete", [cell("id", "1")], [])), "writing")
    assert pg("select id, owner, name from pets") == [["1", None, "o'; --"]]
    assert good(change(row("delete", [cell("id", "1")], []), write=True))["affected"] == 1


def case_redis():
    send = lambda command, **more: q(SHOP_WS, "cache", command, **more)
    for command in ['SET greeting "hello world"', "HSET h a 1 b 2", "RPUSH l x y z", "SADD s m", "ZADD z 2 two 1 one", "XADD st * f v"]:
        good(send(command, write=True))
    keys = q(SHOP_WS, "cache", kind="keys")
    assert sorted(r[0] for r in texts(keys) if r[0] != "shown") == ["greeting", "h", "l", "s", "st", "z"] and keys["next"] == "", keys
    assert texts(q(SHOP_WS, "cache", kind="keys", filter="g*"))[0][:2] == ["greeting", "string"]
    key = lambda name, **more: texts(q(SHOP_WS, "cache", kind="key", table=name, **more))
    assert key("greeting") == [["hello world"]] and key("h") == [["a", "1"], ["b", "2"]] and key("s") == [["m"]]
    assert key("l", offset=1, limit=1) == [["1", "y"]] and key("z") == [["one", "1.0"], ["two", "2.0"]] and key("st")[0][1] == "[f, v]"
    bad(q(SHOP_WS, "cache", kind="key", table="nope"), "no key")
    for command in ["SET a 1", "DEL greeting", "EVAL \"return redis.call('set','a',1)\" 0", "MULTI", "FLUSHALL", "CONFIG GET requirepass", "GETDEL greeting"]:
        bad(send(command), "only reads")
    assert texts(send("EXISTS a")) == [["0"]] and texts(send("GET greeting")) == [["hello world"]]
    blocked = start(SHOP_WS, "cache", sql="BLPOP nothing 0", write=True)
    time.sleep(0.3)
    assert ok("POST", "/v1/dbs/jobs/%d/stop" % blocked["id"])["status"] == "stopped"
    until("the blocked client is gone", lambda: "blocked_clients:0" in texts(send("INFO clients"))[0][0])


def case_saved():
    for url in ["postgres://me:topsecret1@db.example.com/x", "postgres://me:topsecret1@192.168.1.20:5432/x", "redis://10.0.0.5",
                "postgres://me:topsecret1@127.0.0.1.example.com/x", "rediss://localhost:6379", "postgres://me:topsecret1@localhost/x?sslmode=require"]:
        error = refused(422, "invalid_request", "POST", "/v1/dbs/saved", {"name": "far", "url": url})
        assert "topsecret1" not in json.dumps(error)
    assert not any(d["workspace"] == 0 for d in ok("GET", "/v1/dbs")["dbs"])
    pg("create role keeper login password 'keeper-pass-93'")
    pg("grant select, insert on pets to keeper")
    at = port(SHOP_WS, "db")
    saved = save("kept", "postgres://keeper:keeper-pass-93@localhost:%d/postgres" % at)
    assert saved["kind"] == "postgres" and saved["running"] and "keeper-pass-93" not in json.dumps(ok("GET", "/v1/dbs")), saved
    assert texts(q(0, "kept", "select current_user")) == [["keeper"]]
    bad(q(0, "kept", "insert into pets values (5, null, 'x')"), "only")
    good(q(0, "kept", "insert into pets values (5, null, 'x')", write=True))
    assert pg("delete from pets where id = 5 returning id") == [["5"]]
    save("wrong", "postgres://keeper:not-the-password-7@127.0.0.1:%d/postgres" % at)
    bad(q(0, "wrong", "select 1"), "password authentication failed", "password")
    good(q(SHOP_WS, "cache", "ACL SETUSER visitor on >visit-pass-41 ~* +@all", write=True))
    assert save("memory", "redis://visitor:visit-pass-41@localhost:%d" % port(SHOP_WS, "cache"))["kind"] == "redis"
    good(q(0, "memory", "SET saved yes", write=True))
    assert texts(q(0, "memory", "GET saved")) == [["yes"]]
    bad(q(0, "memory", "SET saved no"), "only reads")
    with open(HOME + "/secrets.json") as f:
        secrets = json.load(f)["db:saved"]
    assert secrets["kept"] == "keeper-pass-93" and secrets["memory"] == "visit-pass-41", secrets
    assert os.stat(HOME + "/secrets.json").st_mode & 0o777 == 0o600
    for name in ["state.db", "daemon.log"]:
        with open(HOME + "/" + name, "rb") as f:
            text = f.read()
        for password in [b"keeper-pass-93", b"visit-pass-41", b"not-the-password-7"]:
            # state.db keeps jobs' SQL, which made the two users; a connection's address it never has.
            assert name == "state.db" or password not in text, (name, password)
    with sqlite3.connect("file:%s/state.db?mode=ro" % HOME, uri=True) as db:
        assert "not-the-password-7" not in str(db.execute("select * from db_saved").fetchall())
    assert "kept" in pulo("db") and pulo("db", "query", "kept", "select current_user").split()[1] == "keeper"
    pulo("db", "add", "typed", input="postgres://keeper:keeper-pass-93@localhost:%d/postgres\n" % at)
    pulo("db", "rm", "typed")
    for name in ["kept", "wrong", "memory"]:
        ok("DELETE", "/v1/dbs/saved/" + name)
    refused(404, "not_found", "DELETE", "/v1/dbs/saved/kept")
    with open(HOME + "/secrets.json") as f:
        assert json.load(f)["db:saved"] == {}


def case_md5():
    pg("do $$ begin set local password_encryption = 'md5'; create role old login password 'old-pass'; end $$")
    hba = pg("show hba_file")[0][0]
    pg("copy (values ('local all all trust'), ('host all old all md5'), ('host all all all scram-sha-256')) to '%s'" % hba)
    pg("select pg_reload_conf()")
    save("older", "postgres://old:old-pass@localhost:%d/postgres" % port(SHOP_WS, "db"))
    until("md5 is asked for", lambda: "md5" in q(0, "older", "select 1")["error"])
    bad(q(0, "older", "select 1"), "md5", "scram-sha-256", "ALTER USER")
    ok("DELETE", "/v1/dbs/saved/older")


def case_commands():
    listed = pulo("db")
    assert "a1/db" in listed and "a1/cache" in listed and "b1/legacy" in listed, listed
    good(q(SHOP_WS, "cache", "SET shown yes", write=True))
    assert "public.people" in pulo("db", "schema", "a1/db") and "shown" in pulo("db", "schema", "a1/cache")
    out = pulo("db", "query", "a1/db", "select id, name from people order by id limit 2")
    assert "p001" in out and "2 row(s)" in out, out
    assert json.loads(pulo("db", "query", "a1/db", "select 41 + 1 as n", "--json"))["rows"][0][0]["text"] == "42"
    assert "Without writing" in pulo("db", "query", "a1/db", "delete from pets", code=1)
    assert json.loads(pulo("db", "query", "a1/db", "delete from nowhere", "--json", code=1).split("\nerror")[0])["status"] == "failed"
    assert "1 row(s) changed" in pulo("db", "query", "a1/db", "insert into pets (id) values (8)", "--write")
    pg("delete from pets where id = 8")
    assert "say a1/db or a1/cache" in pulo("db", "schema", "a1", code=1)
    assert "MySQL" in pulo("db", "query", "b1/legacy", "select 1", code=1)


def case_agents():
    inside = json.loads(pulo("show", "a1", "--json", cwd=W + "/shop"))
    mine = inside.get("path") or inside["workspace"]["path"]
    mcp = Mcp(HOME, mine)
    text, shown = mcp.call("db_query", sql="select name from people where id = 1", service="db")
    assert "p001" in text and shown["island"] == "a1" and shown["job"]["status"] == "done", text
    assert "public.pets" in mcp.call("db_schema", service="db")[0]
    assert "only reads" in mcp.refused("db_query", sql="DEL greeting", service="cache")[0]
    assert "Without writing" in mcp.refused("db_query", sql="delete from pets", service="db")[0]
    mcp.call("db_query", sql="insert into pets (id) values (6)", service="db", write=True)
    assert "which" in mcp.refused("db_query", sql="select 1")[0].lower()
    before = len(ok("GET", "/v1/dbs")["dbs"])
    for arguments in ({"island": "b1"}, {"island": "other/b1"}, {"service": "legacy"}, {"service": "b1/db"}, {"service": "../b1/db"}):
        text, _ = mcp.refused("db_query", sql="create table intruded (x int)", write=True, **arguments)
        mcp.refused("db_schema", **arguments)
    mcp.refused("db_query", sql="select 1", service="db", workspace=OTHER_WS)
    assert len(ok("GET", "/v1/dbs")["dbs"]) == before
    assert texts(q(OTHER_WS, "db", "select to_regclass('intruded')")) == [[None]]
    mcp.close()
    pg("delete from pets where id = 6")


def case_slow():
    job = start(SHOP_WS, "db", sql="select pg_sleep(8)")
    until("it sleeps", lambda: sleeping() == 1)
    worst = 0
    for _ in range(20):
        began = time.time()
        ok("GET", "/v1/status")
        ok("GET", "/v1/dbs/jobs/%d" % job["id"])
        worst = max(worst, time.time() - began)
        time.sleep(0.05)
    assert worst < 0.5, worst
    for write in (False, True):
        if write:
            job = start(SHOP_WS, "db", sql="select pg_sleep(8)", write=True)
            until("it sleeps", lambda: sleeping() == 1)
        assert ok("POST", "/v1/dbs/jobs/%d/stop" % job["id"])["status"] == "stopped"
        until("the query is gone from pg_stat_activity", lambda: sleeping() == 0, 3)


def case_limits():
    jobs = [start(SHOP_WS, "db", sql="select pg_sleep(9)") for _ in range(8)]
    refused(409, "over_limit", "POST", "/v1/dbs/jobs", {"workspace": SHOP_WS, "service": "db", "kind": "schema"})
    for job in jobs:
        ok("POST", "/v1/dbs/jobs/%d/stop" % job["id"])
    until("all eight are cancelled", lambda: sleeping() == 0, 6)
    status, body = raw("GET", "/v1/dbs/jobs/%d" % q(SHOP_WS, "db", "select repeat('x', 5000), repeat('y', 5000), repeat('z', 5000) from generate_series(1, 300)")["id"])
    job = json.loads(body)
    assert status == 200 and job["more"] and 100 < len(job["rows"]) < 200 and 1_500_000 < len(body) < 2_300_000, (len(job["rows"]), len(body))


def case_worker_killed():
    job = start(SHOP_WS, "db", sql="select pg_sleep(9)", write=True)
    until("it sleeps", lambda: sleeping() == 1)
    with sqlite3.connect("file:%s/state.db?mode=ro" % HOME, uri=True) as db:
        pid = db.execute("select pid from db_jobs where id = ?", (job["id"],)).fetchone()[0]
    os.kill(pid, signal.SIGKILL)
    bad(finish(job, 5), "without an answer")
    until("its query is cancelled", lambda: sleeping() == 0, 3)


def case_watchdog():
    # Lifts Postgres's own limit for the statements after it, so only the daemon's is left.
    began = time.time()
    job = q(SHOP_WS, "db", "select set_config('statement_timeout', '0', false), case when g > 201 then pg_sleep(1) end from generate_series(1, 400) g", write=True)
    bad(job, "longer than 10 seconds")
    assert 14 < time.time() - began < 20, time.time() - began
    until("its query is cancelled", lambda: sleeping() == 0, 3)


def case_timeout():
    began = time.time()
    bad(read("select pg_sleep(30)"), "statement timeout", "10 seconds")
    assert 9 < time.time() - began < 13


def case_database_stops():
    """The last: it stops the island."""
    job = start(SHOP_WS, "db", sql="select pg_sleep(8)")
    until("it sleeps", lambda: sleeping() == 1)
    op = ok("POST", "/v1/workspaces/%d/stop" % SHOP_WS)
    began = time.time()
    ok("GET", "/v1/status")
    assert time.time() - began < 0.5
    bad(finish(job))
    done(op)
    refused(409, "step_failed", "POST", "/v1/dbs/jobs", {"workspace": SHOP_WS, "service": "db", "kind": "schema"})
    assert not next(d for d in ok("GET", "/v1/dbs")["dbs"] if d["workspace"] == SHOP_WS)["running"]


CASES = [case_listing, case_tables, case_types, case_read_only, case_traps, case_changes, case_redis, case_saved, case_commands, case_agents, case_slow,
         case_limits, case_worker_killed, case_timeout, case_watchdog, case_md5, case_database_stops]


def clean():
    # Only what names this run's folder is ours.
    subprocess.run(["/usr/bin/pkill", "-9", "-f", W], capture_output=True)
    shutil.rmtree(W, ignore_errors=True)


def main():
    global SHOP_WS, OTHER_WS
    if not os.path.exists(PULO):
        sys.exit("%s is missing; run tools/build.sh first" % PULO)
    assert os.path.isdir(CACHE), CACHE + " is missing; tests/pulo.py fills it"
    for sig in (signal.SIGALRM, signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, lambda *_: (print("FAIL  stopped: out of time or interrupted", flush=True), clean(), os._exit(1)))
    signal.alarm(240)
    began, failed = time.time(), []
    daemon = None
    spaces = []
    try:
        os.mkdir(HOME, 0o700)
        os.symlink(CACHE, HOME + "/images")
        daemon = subprocess.Popen([PULO, "daemon", "serve"], stdout=subprocess.DEVNULL, stderr=open(HOME + "/daemon.log", "a"), cwd=W)
        until("the daemon answers", lambda: os.path.exists(HOME + "/pulo.sock"))
        time.sleep(0.2)
        ops = []
        for name, manifest, island in (("shop", SHOP, "a1"), ("other", OTHER, "b1")):
            _, number = project(name, manifest)
            ops.append(ok("POST", "/v1/projects/%d/workspaces" % number, {"name": island}))
        spaces = [op["workspace"] for op in ops]
        SHOP_WS, OTHER_WS = spaces
        for op in ops:
            done(op)
        fill()
        print("ok    setup (%.1f s)" % (time.time() - began), flush=True)
        for case in CASES:
            if sys.argv[1:] and case.__name__[5:] not in sys.argv[1:]:
                continue
            start_ = time.time()
            try:
                case()
                print("ok    %s (%.1f s)" % (case.__name__[5:], time.time() - start_), flush=True)
            except Exception as e:  # every failure is reported, and the others carry on
                failed.append(case.__name__[5:])
                step = traceback.extract_tb(e.__traceback__)[1]
                print("FAIL  %s at line %d (%s): %s" % (case.__name__[5:], step.lineno, step.line, str(e)[:600]), flush=True)
    finally:
        try:
            for ws in spaces:
                done(ok("POST", "/v1/workspaces/%d/destroy" % ws, {"force": True}), 40)
        finally:
            if daemon:
                daemon.terminate()
                daemon.wait(timeout=10)
            clean()
    print("%s in %.1f s" % ("%d failed: %s" % (len(failed), " ".join(failed)) if failed else "all passed", time.time() - began))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
