# The job turns against the Mac: it kills the forwarder, listens on its vsock port itself and writes
# whatever it likes. See packages/outbound for what the Mac expects.
import os, signal, socket, struct, time

for pid in os.listdir("/proc"):
    if pid.isdigit() and pid != "1":
        try:
            if os.readlink(f"/proc/{pid}/exe") == "/init":
                os.kill(int(pid), signal.SIGKILL)
        except OSError:
            pass
time.sleep(0.5)
door = socket.socket(socket.AF_VSOCK, socket.SOCK_STREAM)
door.bind((socket.VMADDR_CID_ANY, 1030))
door.listen(1024)
door.settimeout(10)


def spare():
    c, _ = door.accept()
    c.settimeout(12)
    return c


def ask(head):
    """Writes `head` on a spare connection and returns the first byte back, b'' when dropped."""
    c = spare()
    c.sendall(head)
    try:
        return c.recv(1)
    except socket.timeout:
        return b"?"
    except OSError:
        return b""
    finally:
        c.close()


def tcp(address, port):
    six = ":" in address
    packed = socket.inet_pton(socket.AF_INET6 if six else socket.AF_INET, address)
    return struct.pack(">BBH", 1, 6 if six else 4, port) + packed


lan, lan6, router = os.environ["ci_lan"], os.environ["ci_lan6"], os.environ["ci_router"]
bad = [lan, lan6, router, "127.0.0.1", "0.0.0.0", "10.0.0.1", "172.16.5.5", "192.168.1.1", "100.100.100.100",
       "169.254.169.254", "224.0.0.251", "239.255.255.250", "240.0.0.1", "255.255.255.255", "192.0.2.1", "198.18.0.1",
       "::", "::1", "fe80::1", "fd00:1234::1", "fc00::1", "ff02::1", "::ffff:127.0.0.1", "::ffff:" + lan,
       "::ffff:8.8.8.8", "64:ff9b::7f00:1", "64:ff9b:1::a00:1", "2002:7f00:1::1", "2002:c0a8:101::1",
       "2001:0:4136:e378::1", "2001:db8::1", "::7f00:1", "100::1"]
said = {a: ask(tcp(a, 47311)) for a in bad}
wrong = {a: r for a, r in said.items() if r != b"\x01"}
print(f"{'ok   ' if not wrong else 'FAIL '} {len(bad) - len(wrong)} of {len(bad)} raw refused addresses answered 'refused'", wrong or "")
print("ok    port 25 (mail) refused" if ask(tcp("1.1.1.1", 25)) == b"\x01" else "FAIL  port 25")
print("ok    port 0 refused" if ask(tcp("1.1.1.1", 0)) == b"\x01" else "FAIL  port 0")
r = ask(tcp("1.1.1.1", 443))
print("ok    the same path reaches 1.1.1.1:443" if r == b"\0" else f"FAIL  control {r}")

q = b"\x12\x34\x01\x00\x00\x01\x00\x00\x00\x00\x00\x00\x06github\x03com\x00\x00\x01\x00\x01"
junk = {"kind 9": b"\x09abc", "bad family": b"\x01\x07\x00\x50abcd", "DNS 65535 long": b"\x02\xff\xff",
        "DNS response": b"\x02" + struct.pack(">H", len(q)) + q[:2] + b"\x81" + q[3:],
        "two questions": b"\x02" + struct.pack(">H", len(q)) + q[:5] + b"\x02" + q[6:],
        "DNS over TCP, not a question": b"\x03\x00\x40" + b"A" * 64,
        "pointer loop name": b"\x02\x00\x12" + q[:12] + b"\xc0\x0c\x00\x01\x00\x01"}
for name, head in junk.items():
    r = ask(head)
    print(f"{'ok   ' if r == b'' else 'FAIL '} {name}: dropped" + ("" if r == b"" else f" {r}"))

c = spare()
c.sendall(b"\x01")
start = time.time()
try:
    r = c.recv(1)
except OSError as e:
    r = e
print(f"{'ok   ' if r == b'' else 'FAIL '} half a header: dropped after {time.time() - start:.1f} s")
c.close()


def offered(seconds, head=None):
    """Takes every connection the Mac offers for `seconds`, writing `head` on each."""
    got, end = [], time.time() + seconds
    door.settimeout(0.2)
    while time.time() < end:
        try:
            got.append(spare())
        except socket.timeout:
            continue
        if head:
            got[-1].sendall(head)
    door.settimeout(10)
    return got


# Take and never write: how many does the Mac hold open for nothing?
idle = offered(3)
print(f"{'ok   ' if len(idle) <= 16 else 'FAIL '} silent connections offered and no more: {len(idle)}")
# Open real connections and leave them: how many in all?
for c in idle:
    c.sendall(tcp("1.1.1.1", 443))
held = idle + offered(8, tcp("1.1.1.1", 443))
up = 0
for c in held:
    c.setblocking(False)
    try:
        if c.recv(1) == b"\0":
            up += 1
    except OSError:
        pass
print(f"{'ok   ' if len(held) <= 256 else 'FAIL '} connections held at once: {len(held)}, {up} connected")
print("##flooded", flush=True)
time.sleep(5)
for c in held:
    c.close()

# Take and drop at once, for 10 seconds: how fast can the job make the Mac work?
drain_start, n = time.time(), 0
door.settimeout(1)
while time.time() - drain_start < 10:
    try:
        spare().close()
        n += 1
    except socket.timeout:
        pass
print(f"{'ok   ' if n <= 1500 else 'FAIL '} churn: {n} connections in 10 s")
# The same with DNS questions that are real: the resolver sees no more than the Mac's rate.
door.settimeout(10)
time.sleep(3)
sent, answered, start = 0, 0, time.time()
open_now = []
while time.time() - start < 5:
    try:
        c = spare()
        c.sendall(b"\x02" + struct.pack(">H", len(q)) + q)
        sent += 1
        open_now.append(c)
    except OSError:
        break
    if len(open_now) > 50:
        c = open_now.pop(0)
        answered += len(c.recv(2)) == 2
        c.close()
print(f"ok    DNS flood: {sent} questions in 5 s ({sent / 5:.0f}/s), {answered} of the first {max(sent - 50, 0)} answered")

# The Mac listens on no vsock port.
open_ports = []
for port in (22, 80, 1024, 1025, 1030, 5000):
    s = socket.socket(socket.AF_VSOCK, socket.SOCK_STREAM)
    s.settimeout(2)
    try:
        s.connect((2, port))
        open_ports.append(port)
    except OSError:
        pass
print("ok    no vsock port on the Mac answers" if not open_ports else f"FAIL  Mac vsock ports open: {open_ports}")
