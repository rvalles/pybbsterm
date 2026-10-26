import os
import time
from . import dirs
def escape(value):
    #one unambiguous token per value: anything but printable ASCII, and the separators, becomes \xNN
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        value = value.encode("utf-8")
    return "".join(chr(b) if 0x20 < b < 0x7f and b not in b'\\=' else f"\\x{b:02x}" for b in value)
def formatsize(count):
    for (unit, scale) in (("MiB", 1<<20), ("KiB", 1<<10)):
        if count >= scale:
            return f"{count/scale:.1f} {unit}"
    return f"{int(count)} B"
def formatduration(seconds):
    return f"{int(seconds)//60}:{int(seconds)%60:02d}"
def isotime(seconds):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(seconds))
def line(fields):
    return " ".join(f"{key}={escape(value)}" for (key, value) in fields.items() if value is not None)
def append(text, path=None):
    #to path, or else the state directory's transfers.log, kept private as bbs.json and captures/ are: it names boards, peers and local files
    if path is None:
        os.makedirs(dirs.statedir(), mode=0o700, exist_ok=True)
        path = os.path.join(dirs.statedir(), "transfers.log")
        os.close(os.open(path, os.O_WRONLY|os.O_CREAT, 0o600))
        os.chmod(path, 0o600) #a log made before under the umask
    with open(path, "a") as fh:
        fh.write(text+"\n")
    return
def filefields(record, peer, bbs):
    files = record["files"] or "?"
    return dict(start=isotime(record["start"]), end=isotime(record["end"]), dir=record["direction"], peer=peer, bbs=bbs, protocol=record["protocol"], file=f"{record['file']}/{files}", status=record["status"], remote=record["remote"], local=os.path.abspath(record["local"]), bytes=record["bytes"], announced=record["announced"], sha256=record["sha256"], errors=record["errors"], **record.get("details", {}))
