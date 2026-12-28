#!/usr/bin/env python3
"""Every test of a CI job's VM, end to end: packages/ci/test.py

Builds apps/job's initramfs and ci_tool, makes the base disk (once), then runs real jobs and the sample
workflows of spike/ci-linux/sample. Needs the CI kernel (spike/ci-linux/kernel.sh) and Rosetta; no
Docker. Nothing here talks to GitHub Actions. Ends by checking that no clone and no VM is left. One VM
of 4 GB at a time, but for the two-at-once test (2 GB each). Takes about ten minutes and 8 GB of disk
while it runs."""
import json, os, pathlib, shutil, signal, socket, statistics, subprocess, sys, tempfile, threading, time

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent.parent
CACHE = pathlib.Path(os.environ.get("PULO_CACHE") or pathlib.Path.home() / ".cache/pulo")
KERNEL = CACHE / "ci-linux/kernel/Image"
SAMPLE = ROOT / "spike/ci-linux/sample"
failures = []


def check(name, ok, detail=""):
    print(f"{'ok  ' if ok else 'FAIL'}  {name}" + ("" if ok or not detail else f"\n      {detail}"), flush=True)
    if not ok:
        failures.append(name)


def disk_space():
    free = shutil.disk_usage(CACHE).free >> 30
    if free < 20:
        sys.exit(f"only {free} GB of disk free; stopping under 20")


def build(work):
    disk_space()
    toolchain = subprocess.run(["tools/guest-toolchain.sh"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    subprocess.run(["sh", "-ec", f"{toolchain}\nblood build pulo_job.main --release "
                    f"--target aarch64-unknown-linux-musl -o {work}/init"], cwd=ROOT, check=True, stdout=subprocess.DEVNULL)
    os.chmod(work / "init", 0o755)
    subprocess.run("echo init | cpio -o -H newc --quiet > job.cpio", shell=True, cwd=work, check=True)
    tool = work / "ci_tool"
    subprocess.run(["blood", "build", "ci_tool.main", "--release", "-o", tool], cwd=ROOT, check=True,
                   stdout=subprocess.DEVNULL)
    subprocess.run(["codesign", "--sign", "-", "--force", "--entitlements", HERE / "entitlements.plist", tool],
                   check=True, capture_output=True)
    made = subprocess.run(setup_command(work, tool, CACHE / "ci"), check=True, stdout=subprocess.PIPE, text=True)
    return pathlib.Path(made.stdout.splitlines()[-1]), tool


def setup_command(work, tool, folder, *options):
    return [tool, "--setup", folder, "--kernel", KERNEL, "--initramfs", work / "job.cpio", *options]


def vms_under(folder):
    """The VMs that have a disk of ours in `folder` open."""
    pids = subprocess.run(["pgrep", "-f", "com.apple.Virtualization.VirtualMachine"],
                          capture_output=True, text=True).stdout.split()
    return [pid for pid in pids if str(folder) in subprocess.run(
        ["lsof", "-p", pid], capture_output=True, text=True).stdout]


def nothing_made(folder):
    return sorted(f.name for f in folder.iterdir()) in ([".setup.lock"], [".setup.lock", "jobs"])


def setup_network_tests(work, tool, base):
    print("-- setup: the network goes, two at once")
    folder = work / "no-network"
    for name, options in (("the image can't be downloaded", ["--image", "registry.invalid/ubuntu:24.04@sha256:" + "0" * 64]),
                          ("the network goes while Ubuntu's packages download", ["--cut-network", "10"]),
                          ("the network goes while Docker downloads", ["--cut-network", "90"])):
        disk_space()
        start = time.time()
        p = subprocess.run(setup_command(work, tool, folder, *options), capture_output=True, text=True, timeout=300)
        check(f"{name}: setup fails and nothing is kept", p.returncode == 125 and nothing_made(folder),
              f"{p.returncode} {p.stdout}{p.stderr[-600:]} {list(folder.iterdir())}")
        print(f"      after {time.time() - start:.1f} s: {(p.stderr.strip().splitlines() or [''])[-1][:200]}")
    folder = work / "twice"
    disk_space()
    both = []
    for _ in range(2):
        both.append(subprocess.Popen(setup_command(work, tool, folder), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True))
        time.sleep(1)
    said = [p.communicate(timeout=600)[0] for p in both]
    check("two setups at once: one does it, the other waits for it", all(p.returncode == 0 for p in both)
          and "downloading" in said[0] and "downloading" not in said[1] and "waiting for the setup" in said[1]
          and said[1].splitlines()[-1] == str(folder / base.name) and len(list(folder.glob("base-*"))) == 1, str(said))


def setup_tests(work, tool, base):
    print("-- setup")
    folder = work / "setup"
    p = subprocess.run(setup_command(work, tool, folder, "--keep-free", "100000000"), capture_output=True, text=True)
    check("setup is refused under the disk floor, before a download", p.returncode == 125 and "free" in p.stderr
          and "downloading" not in p.stdout and not list(folder.glob("base-*")), p.stdout + p.stderr)
    for when in ("downloading", "installing Docker"):
        disk_space()
        p = subprocess.Popen(setup_command(work, tool, folder), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             text=True)
        seen = any(when in line for line in p.stdout)  # stops reading at the line
        p.kill()
        p.wait(timeout=30)
        end = time.time() + 10
        while vms_under(folder) and time.time() < end:
            time.sleep(0.2)
        check(f"setup killed while {when}: no disk and no VM", seen and not list(folder.glob("base-*.ext4"))
              and not vms_under(folder), f"{seen} {list(folder.iterdir())}")
    disk_space()
    start = time.time()
    p = subprocess.run(setup_command(work, tool, folder), capture_output=True, text=True, timeout=900)
    made = [f.name for f in folder.iterdir()]
    disks = list(folder.glob("base-*.ext4"))
    check("the next setup makes the disk and removes what was left", p.returncode == 0 and len(disks) == 1
          and disks[0].name == base.name and sorted(made) == sorted([base.name, "jobs", ".setup.lock"])
          and not list((folder / "jobs").iterdir()), p.stdout + p.stderr[-600:] + str(made))
    if disks:
        print(f"      setup: {time.time() - start:.1f} s, {disks[0].stat().st_blocks * 512 / 1e9:.2f} GB on disk")
    start = time.time()
    p = subprocess.run(setup_command(work, tool, folder), capture_output=True, text=True, timeout=60)
    check("a setup that is done says so at once", p.returncode == 0 and time.time() - start < 2
          and p.stdout.splitlines() == [str(folder / base.name)], p.stdout + p.stderr)


class Jobs:
    def __init__(self, work, base, tool):
        self.clones = work / "cache/jobs"
        self.command = [tool, "--base", base, "--kernel", KERNEL, "--initramfs", work / "job.cpio",
                        "--cache", work / "cache", "--times"]

    def start(self, command, *options):
        disk_space()
        return subprocess.Popen([*self.command, *options, "--", *command],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, errors="replace")

    def run(self, command, *options):
        """(exit code, stdout, stderr, times in ms)"""
        return self.finish(self.start(command, *options))

    def workflows(self, *options):
        disk_space()
        return self.finish(subprocess.Popen([*self.command, *options], stdout=subprocess.PIPE,
                                            stderr=subprocess.PIPE, text=True, errors="replace"))

    def finish(self, p):
        out, err = p.communicate(timeout=900)
        times = {}
        for line in err.splitlines():
            if line.startswith("ci: times "):
                times = {k: int(v) for k, v in (w.split("=") for w in line.split()[2:-1])}
        return p.returncode, out, err, times

    def sh(self, script, *options):
        return self.run(["bash", "-euc", script], *options)

    def vms(self):
        """The VMs that have one of our clones open."""
        return vms_under(self.clones)

    def left(self):
        return [p.name for p in self.clones.glob("*")]


def gone(jobs, pids, seconds=10):
    """Whether those VM processes end."""
    end = time.time() + seconds
    while time.time() < end:
        if not any(subprocess.run(["ps", "-p", pid], capture_output=True).returncode == 0 for pid in pids):
            return True
        time.sleep(0.1)
    return False


def tests(jobs):
    print("-- times: an empty job, 5 runs (arm64, 4 CPUs, 4 GB)")
    runs = [jobs.run(["true"]) for _ in range(5)]
    check("an empty job ends with 0", all(r[0] == 0 for r in runs), runs[0][2])
    for key, name in (("clone", "clone"), ("command", "boot to command"), ("total", "whole empty job")):
        ms = [r[3].get(key, -1) for r in runs]
        print(f"      {name:16} median {statistics.median(ms)} ms (min {min(ms)}, max {max(ms)})")

    print("-- the machine")
    code, out, err, _ = jobs.sh("id -un; id -Gn; uname -m; date +%s; docker version --format '{{.Server.Version}}';"
                                " sudo -n true && echo sudo; nproc; df -h / | tail -1; git --version")
    lines = out.splitlines() + [""] * 9
    check("runs as runner, in the docker group, with sudo", code == 0 and lines[0] == "runner" and
          "docker" in lines[1].split() and "sudo" in lines, out + err)
    check("arm64, Docker 29.10.2 and git", lines[2] == "aarch64" and "29.10.2" in lines and "git version" in out, out)
    code, out, err, _ = jobs.sh("act --version")
    check("act 0.2.99", out.strip() == "act version 0.2.99", out + err)
    check("the clock is the Mac's", lines[3].isdigit() and abs(int(lines[3]) - time.time()) < 30, lines[3])
    print("      " + " | ".join(lines[5:9]).strip(" |"))
    code, out, err, _ = jobs.sh("id -un; echo $A; pwd", "--root", "--env", "A=two words")
    check("--root and --env", out.split("\n")[:3] == ["root", "two words", "/root"], out + err)
    code, out, err, _ = jobs.sh("echo to-out; echo to-err >&2; exit 7")
    check("exit code 7, output and errors apart", code == 7 and out == "to-out\n" and "to-err" in err
          and "to-out" not in err, f"{code} {out!r} {err!r}")
    code, out, err, _ = jobs.sh("kill -TERM $$")
    check("a command ended by a signal gives 143", code == 143, f"{code} {err}")
    p = jobs.start(["bash", "-c", "echo first; sleep 3; echo second"])
    first = p.stdout.readline()
    at = time.time()
    rest, _ = p.communicate(timeout=60)
    check("output arrives while the command runs", first == "first\n" and rest == "second\n" and time.time() - at > 2.5,
          f"{first!r} {rest!r} {time.time() - at:.1f}")
    code, out, err, _ = jobs.sh("yes 0123456789abcde | head -c 20000000")
    check("20 MB of output arrives whole", code == 0 and len(out) == 20000000, f"{code} {len(out)} {err[-300:]}")

    print("-- the network")
    server = socket.create_server(("0.0.0.0", 0))
    port = server.getsockname()[1]
    route = subprocess.run(["route", "-n", "get", "default"], capture_output=True, text=True).stdout
    card = next(l.split()[1] for l in route.splitlines() if "interface:" in l)
    lan = subprocess.run(["ipconfig", "getifaddr", card], capture_output=True, text=True).stdout.strip()
    code, out, err, _ = jobs.sh(
        "curl -sSf -o /dev/null https://github.com && echo https;"
        "git ls-remote https://github.com/octocat/Hello-World HEAD | grep -q HEAD && echo git;"
        f"curl -s -m 8 http://{lan}:{port}/ && echo REACHED || echo refused;"
        "curl -s -m 8 smtp://smtp.gmail.com:25/ && echo MAILED || echo no-mail;"
        f"for i in $(seq 300); do curl -s -m 4 http://10.0.0.1:$i/ & done; wait; echo after")
    check("https and git work", "https" in out and "git" in out.split(), out + err)
    check("the Mac and port 25 are refused", "refused" in out and "no-mail" in out and "25 (" not in out, out + err)
    check("a flood of refusals doesn't stall the job", "after" in out and "more refusals" in err, out + err[-300:])
    server.close()

    print("-- jobs share nothing")
    code, out, err, _ = jobs.sh("touch ~/marker /var/tmp/marker; sudo touch /etc/marker; docker volume create marker;"
                                "git config --global user.name marker; sudo ip link add marker type dummy")
    check("the first job leaves marks", code == 0, err)
    code, out, err, _ = jobs.sh("for f in ~/marker /var/tmp/marker /etc/marker ~/.gitconfig; do test ! -e $f; done;"
                                "test -z \"$(docker volume ls -q)\"; ! ip link show marker 2>/dev/null; echo clean")
    check("the next job finds none", code == 0 and out.strip() == "clean", out + err)
    results = {}
    def one(name):
        results[name] = jobs.sh(
            f"echo {name} > ~/mine; (exec -a proc-{name} sleep 60) & date +%s.%N; sleep 12;"
            "cat ~/mine; ps -eo args | grep ^proc- ; ip -4 -o addr | grep -c .; date +%s.%N", "--memory", "2048")
    pair = [threading.Thread(target=one, args=(n,)) for n in ("aaa", "bbb")]
    for thread in pair:
        thread.start()
    time.sleep(8)
    running = len(jobs.vms())
    for thread in pair:
        thread.join()
    a, b = results["aaa"], results["bbb"]
    al, bl = a[1].split(), b[1].split()
    check("two at once: both ran", a[0] == 0 and b[0] == 0, a[2] + b[2])
    check("two at once: they overlapped, in two VMs", running == 2 and al and bl and
          max(float(al[0]), float(bl[0])) < min(float(al[-1]), float(bl[-1])), f"{running} {al} {bl}")
    check("two at once: neither sees the other", "aaa" in a[1] and "bbb" not in a[1] and "bbb" in b[1]
          and "aaa" not in b[1], a[1] + b[1])

    print("-- amd64")
    code, out, err, t = jobs.sh("uname -m; s=$(date +%s.%N);"
                                "docker run -q --rm --platform linux/amd64 alpine:3.23 uname -m;"
                                "echo $(date +%s.%N) $s | awk '{ printf \"%.1f\\n\", $1 - $2 }'")
    lines = out.split()
    check("an amd64 container runs", code == 0 and lines[:2] == ["aarch64", "x86_64"], out + err)
    if t and len(lines) > 2:
        print(f"      amd64 job: whole {t['total']} ms, of which pull and run {lines[2]} s")

    print("-- ending badly")
    for name, how in (("kill -9", signal.SIGKILL), ("a crash (SIGABRT)", signal.SIGABRT), ("Ctrl-C", signal.SIGINT)):
        p = jobs.start(["bash", "-c", "dd if=/dev/urandom of=big bs=1M count=200 2>/dev/null; echo ready; sleep 120"])
        ready = p.stdout.readline()
        pids = jobs.vms()
        during = jobs.left()
        p.send_signal(how)
        p.wait(timeout=30)
        check(f"{name}: the job had a VM and no file", ready == "ready\n" and len(pids) == 1 and not during,
              f"{ready!r} {pids} {during}")
        check(f"{name}: the VM ends and nothing is left", gone(jobs, pids) and not jobs.left() and not jobs.vms(),
              f"{jobs.left()} {jobs.vms()}")
    jobs.clones.mkdir(exist_ok=True)
    stale = jobs.clones / "job-1.ext4"
    stale.write_bytes(b"left by a program that died while starting")
    code, out, err, _ = jobs.run(["true"])
    check("a clone abandoned before its VM had it is removed by the next job", code == 0 and not stale.exists(), err)
    code, out, err, _ = jobs.run(["sleep", "120"], "--timeout", "8")
    check("a job past its time ends with 125", code == 125 and "longer than 8 s" in err, f"{code} {err}")
    code, out, err, _ = jobs.sh("sudo sh -c 'echo b > /proc/sysrq-trigger' 2>/dev/null || sudo kill -9 -1; sleep 30",
                                "--timeout", "60")
    check("a job that takes its own machine down ends", code != 0, f"{code} {err}")
    code, out, err, _ = jobs.run(["no-such-program"])
    check("a command that isn't there gives 127", code == 127, f"{code} {err}")


def project(work):
    """The sample as a repository, with a change not committed and a file Git ignores."""
    folder = work / "project"
    shutil.copytree(SAMPLE, folder)
    git = ["git", "-C", folder, "-c", "user.name=t", "-c", "user.email=t@t"]
    for command in (["init", "-q", "-b", "main"], ["add", "-A"], ["commit", "-qm", "first"]):
        subprocess.run([*git, *command], check=True)
    with open(folder / "add_test.go", "a") as f:
        f.write('\nfunc TestUncommitted(t *testing.T) { t.Log("uncommitted-marker") }\n')
    (folder / "ignored.txt").write_text("not for the VM\n")
    return folder


def said(out):
    """The events, the state of each job, and every log line of each."""
    events = [json.loads(l) for l in out.splitlines()]
    states = {e["job"]: e["state"] for e in events if e["event"] == "job"}
    logs = {}
    for e in events:
        if e["event"] == "log":
            logs.setdefault(e["job"], []).append(e.get("line", ""))
    return events, states, logs


def sample(jobs, work, name):
    artifacts = work / f"{name}.tar"
    start = time.time()
    code, out, err, t = jobs.workflows("--workflows", work / "project", "--artifacts", artifacts)
    events, states, logs = said(out)
    print(f"      {name}: whole run {t.get('total', -1) / 1000:.1f} s (the tool {time.time() - start:.1f} s)")
    for e in events:
        if e["event"] == "step" and e["state"] in ("passed", "failed") and e.get("ms", 0) >= 1000:
            print(f"        {e['job']:14} {e['step'][:40]:40} {e['ms'] / 1000:6.1f} s {e['state']}")
    check(f"{name}: a failing workflow exits with 1", code == 1, f"{code} {err[-600:]}")
    check(f"{name}: both architectures of the matrix pass", states.get("ci/matrix-1") == states.get("ci/matrix-2")
          == "passed" and {"arm64", "amd64"} <= {w for j in ("ci/matrix-1", "ci/matrix-2") for l in logs.get(j, [])
                                                 for w in l.split() if "runs as" in l}, f"{states} {err[-600:]}")
    check(f"{name}: ubuntu-latest is x86-64", states.get("ci/x86") == "passed" and "x86_64" in logs.get("ci/x86", []),
          str(logs.get("ci/x86")))
    check(f"{name}: the test against the postgres service passes", states.get("ci/database") == "passed",
          str(logs.get("ci/database")))
    ran = {(e["job"], e.get("step")): e["state"] for e in events if e["event"] == "step"}
    check(f"{name}: the failing step fails, the next is left out, `always` runs",
          states.get("ci/failing") == "failed" and ran.get(("ci/failing", "Fail")) == "failed"
          and ("ci/failing", "Not reached") not in ran and ran.get(("ci/failing", "Always")) == "passed", str(ran))
    check(f"{name}: the missing secret is named", {"event": "missing-secret", "line": "DEPLOY_KEY"} in events
          and states.get("ci/secret") == "failed", str(logs.get("ci/secret")))
    everything = [l for lines in logs.values() for l in lines]
    check(f"{name}: the change not committed is there, the ignored file isn't",
          any("uncommitted-marker" in l for l in everything) and "ignored.txt" not in everything
          and "add_test.go" in everything, "")
    names = subprocess.run(["tar", "-tf", artifacts], capture_output=True, text=True).stdout
    check(f"{name}: the artifacts come back", "built-arm64.zip" in names and "built-amd64.zip" in names, names)


def workflow_tests(jobs, work):
    print("-- workflows")
    folder = project(work)
    sample(jobs, work, "cold")
    start = time.time()
    code, out, err, t = jobs.workflows("--warm", folder)
    warm = list((work / "cache").glob("warm-*.ext4"))
    check("the warm disk is made", code == 0 and len(warm) == 1, out[-600:] + err[-600:])
    if warm:
        print(f"      warming: {time.time() - start:.1f} s, {warm[0].stat().st_blocks * 512 / 1e9:.1f} GB on disk")
    before = [p.stat().st_mtime_ns for p in warm]
    sample(jobs, work, "warm")
    check("a job leaves the warm disk as it was", before == [p.stat().st_mtime_ns for p in warm], "")
    code, out, err, _ = jobs.workflows("--workflows", folder, "--job", "secret", "--secret", "DEPLOY_KEY=s3cr3t-value")
    check("a secret that is given is used, and not shown", code == 0 and "s3cr3t-value" not in out
          and "missing-secret" not in out, out[-600:] + err[-600:])
    (folder / ".github/workflows/runs-on.yml").write_text(
        "on: push\njobs:\n  legs:\n    strategy:\n      matrix:\n        os: [ubuntu-latest, ubuntu-24.04-arm]\n"
        "    runs-on: ${{ matrix.os }}\n    steps:\n      - run: uname -m\n")
    code, out, err, _ = jobs.workflows("--workflows", folder, "--job", "legs")
    check("a matrix that chooses the runner is refused without --matrix", code == 125 and "matrix.os" in err, err)
    code, out, err, _ = jobs.workflows("--workflows", folder, "--job", "legs", "--matrix", "os:ubuntu-latest",
                                       "--matrix", "os:ubuntu-24.04-arm")
    _, _, logs = said(out)
    lines = [l for v in logs.values() for l in v]
    check("with --matrix each leg gets its own runner", code == 0 and "x86_64" in lines and "aarch64" in lines,
          f"{code} {lines} {err[-600:]}")


def main():
    if not KERNEL.exists():
        sys.exit("no kernel; run spike/ci-linux/kernel.sh")
    with tempfile.TemporaryDirectory(prefix="pulo-ci-test-") as tmp:
        work = pathlib.Path(tmp).resolve()
        base, tool = build(work)
        jobs = Jobs(work, base, tool)
        print(f"      load average {os.getloadavg()[0]:.0f}")
        try:
            setup_tests(work, tool, base)
            setup_network_tests(work, tool, base)
            tests(jobs)
            workflow_tests(jobs, work)
        finally:
            print("-- the end")
            check("no clone left", not jobs.left(), jobs.left())
            check("no VM left", not jobs.vms(), jobs.vms())
    print(f"{len(failures)} failed: {failures}" if failures else "all passed")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
