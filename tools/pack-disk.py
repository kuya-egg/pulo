#!/usr/bin/env python3
"""pack-disk.py DISK OUT: the parts of a disk image that hold something, for Pulo to lay out again.

A disk that claims 64 GB can't be shipped: macOS reads all of it when it checks a new app. OUT is the
disk's size, then for each part its offset, its length and its bytes; numbers are 8 bytes, little-endian."""
import os
import struct
import sys

BLOCK = 4096
source = os.open(sys.argv[1], os.O_RDONLY)
size = os.fstat(source).st_size
with open(sys.argv[2], "wb") as out:
    out.write(struct.pack("<Q", size))
    at = 0
    while at < size:
        try:
            at = os.lseek(source, at, os.SEEK_DATA)
        except OSError:
            break  # only a hole is left
        end = os.lseek(source, at, os.SEEK_HOLE)
        data = os.pread(source, end - at, at)
        assert len(data) == end - at
        # Blocks of zeros inside a part are holes too, once laid out.
        first = None
        for i in range(0, len(data) + BLOCK, BLOCK):
            full = i < len(data) and any(data[i:i + BLOCK])
            if full and first is None:
                first = i
            if not full and first is not None:
                part = data[first:i]
                out.write(struct.pack("<QQ", at + first, len(part)) + part)
                first = None
        at = end
