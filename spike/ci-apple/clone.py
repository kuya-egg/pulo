#!/usr/bin/env python3
"""How long APFS takes to clone a macOS-sized disk, as a job's disk would be made.
Writes at most 8 GB at a time in a temporary folder, and removes it."""
import ctypes, os, random, statistics, tempfile, time

libc = ctypes.CDLL(None, use_errno=True)
SIZE = 100 * 10**9


def clone(source, target):
    start = time.perf_counter()
    if libc.clonefile(source.encode(), target.encode(), 0) != 0:
        raise OSError(ctypes.get_errno(), "clonefile")
    return (time.perf_counter() - start) * 1000


def make(path, written, chunk):
    """A sparse file of SIZE bytes holding `written` bytes in `chunk`-sized pieces spread over it."""
    block = os.urandom(chunk)
    with open(path, "wb", buffering=0) as f:
        f.truncate(SIZE)
        count = written // chunk
        for i in range(count):
            f.seek(i * (SIZE // count) // 16384 * 16384)
            f.write(block)
        os.fsync(f.fileno())


with tempfile.TemporaryDirectory() as folder:
    for name, written, chunk in [("empty", 0, 1 << 20), ("8 GB in 1 MB pieces", 8 << 30, 1 << 20),
                                 ("2 GB in 16 KB pieces", 2 << 30, 16 << 10)]:
        base = os.path.join(folder, "base.img")
        make(base, written, chunk)
        clones, writes, removes = [], [], []
        for i in range(5):
            job = os.path.join(folder, "job.img")
            clones.append(clone(base, job))
            start = time.perf_counter()
            with open(job, "r+b", buffering=0) as f:
                for _ in range(1000):
                    f.seek(random.randrange(SIZE // 4096) * 4096)
                    f.write(b"job!" * 1024)
                os.fsync(f.fileno())
            writes.append((time.perf_counter() - start) * 1000)
            with open(base, "rb") as f:
                assert f.read(4) != b"job!", "the base changed"
            start = time.perf_counter()
            os.remove(job)
            removes.append((time.perf_counter() - start) * 1000)
        on_disk = os.stat(base).st_blocks * 512 / 2**30
        print(f"{name:22} on disk {on_disk:5.2f} GiB  clone {statistics.median(clones):7.1f} ms (max {max(clones):.1f})"
              f"  1000 writes {statistics.median(writes):6.0f} ms  delete {statistics.median(removes):6.1f} ms")
        os.remove(base)
