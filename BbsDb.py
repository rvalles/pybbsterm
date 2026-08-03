import os
import json
from Crc import Crc
crc32 = Crc()
def path():
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "pybbsterm", "bbs.json")
def key(name):
    return f"{crc32.crc(name.encode('utf-8')):08x}"
def load():
    dbpath = path()
    try:
        mode = os.stat(dbpath).st_mode
    except OSError:
        return []
    if mode & 0o077:
        print(f"Refusing to read {dbpath}: mode {mode&0o777:03o} allows group or world access.")
        print(f"Fix it with: chmod 600 {dbpath}")
        return []
    try:
        with open(dbpath, "r") as fh:
            return json.load(fh)
    except (OSError, ValueError) as e:
        print(f"Could not read {dbpath}: {e}")
        return []
def save(entries):
    dbpath = path()
    os.makedirs(os.path.dirname(dbpath), mode=0o700, exist_ok=True)
    fd = os.open(dbpath, os.O_WRONLY|os.O_CREAT|os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        json.dump(entries, fh, indent=1)
        fh.write("\n")
    os.chmod(dbpath, 0o600) #O_CREAT mode does not apply to a file that already existed
    return
def find(entries, token):
    for entry in entries:
        if key(entry["name"]) == token.lower():
            return entry
    for entry in entries:
        if entry["name"].lower() == token.lower():
            return entry
    return None
def describe(entry):
    if entry["type"] == "serial":
        return f"{entry['address']}@{entry.get('port', 115200)}"
    return f"{entry['address']}:{entry.get('port', 23)}"
