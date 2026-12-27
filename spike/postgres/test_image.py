#!/usr/bin/env python3
"""Makes small test images in Pulo's bundle format.

test_image.py OUT --cmd JSON [--base BUNDLE] [--file PATH] [--hostile]
"""
import argparse, io, json, tarfile

HEADER = 65536
a = argparse.ArgumentParser()
a.add_argument("out"); a.add_argument("--cmd", required=True); a.add_argument("--base")
a.add_argument("--file"); a.add_argument("--hostile", action="store_true")
o = a.parse_args()


def layer(entries):
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w", format=tarfile.PAX_FORMAT) as t:
        for name, kind, value in entries:
            i = tarfile.TarInfo(name)
            i.mode = 0o755
            if kind == "file":
                i.size = len(value)
                t.addfile(i, io.BytesIO(value))
            else:
                i.type = {"dir": tarfile.DIRTYPE, "sym": tarfile.SYMTYPE, "hard": tarfile.LNKTYPE}[kind]
                i.linkname = value
                t.addfile(i)
    return raw.getvalue()


layers = []
if o.base:
    data = open(o.base, "rb").read()
    head = json.loads(data[:HEADER].rstrip(b"\0"))
    layers = [data[l["offset"]:l["offset"] + l["size"]] for l in head["layers"]]
if o.file:
    # The folders Pulo mounts over are links that lead out of the image.
    links = [("proc", "sym", "/"), ("sys", "sym", "/data"), ("dev", "sym", "/../../sys"), ("tmp", "sym", "/")]
    layers.append(layer([("probe", "file", open(o.file, "rb").read())] + links))
if o.hostile:
    layers.append(layer([
        # Attempts to leave the image's folder.
        ("../../../../up", "file", b"up"),
        ("/absolute", "file", b"absolute"),
        ("out", "sym", "/../../../.."), ("out/through-link", "file", b"link"),
        ("hard", "hard", "absolute"),
        # Files the next layer deletes or replaces.
        ("gone", "file", b"x"), ("kept", "file", b"kept"),
        ("tree/old/deep", "file", b"x"), ("opaque/old", "file", b"x"),
        ("was-dir/file", "file", b"x"), ("was-file", "file", b"x"),
        ("late/sub/secret", "file", b"x"),
    ]))
    layers.append(layer([
        (".wh.gone", "file", b""), ("tree/.wh.old", "file", b""),
        ("opaque/new", "file", b"new"), ("opaque/.wh..wh..opq", "file", b""),
        ("was-dir", "file", b"now a file"), ("was-file/inside", "file", b"now a folder"),
        # The marker comes after folders that must survive it, one of them never listed.
        ("late/sub", "dir", ""), ("late/unlisted/new", "file", b"new"), ("late/.wh..wh..opq", "file", b""),
    ]))
at, table, body = HEADER, [], b""
for l in layers:
    table.append({"offset": at, "size": len(l)})
    l += b"\0" * (-len(l) % 512)
    body += l
    at += len(l)
head = json.dumps({"version": 1, "image": "test", "digest": "", "layers": table, "entrypoint": [],
                   "cmd": json.loads(o.cmd), "env": [], "user": "", "workdir": "/", "stop_signal": ""}).encode()
open(o.out, "wb").write(head.ljust(HEADER, b"\0") + body)
