# hold: keep every connection. half: keep it, after shutting our writing side. closed: close ours at
# once, while the Mac keeps its side.
import socket, sys, threading, time

mode = sys.argv[1]
door = socket.socket(socket.AF_VSOCK, socket.SOCK_STREAM)
door.bind((socket.VMADDR_CID_ANY, 5000))
door.listen(512)
kept, count = [], 0


def beat():
    while True:
        sys.stdout.write(f"beat {count}\n")
        sys.stdout.flush()
        time.sleep(1)


print("##hold", flush=True)
threading.Thread(target=beat, daemon=True).start()
door.settimeout(8)
try:
    while count < 400:
        c, _ = door.accept()
        count += 1
        if mode == "closed":
            c.close()
            continue
        if mode == "half":
            c.shutdown(socket.SHUT_WR)
        kept.append(c)
except socket.timeout:
    pass
time.sleep(2)
print(f"##alive {count}", flush=True)
