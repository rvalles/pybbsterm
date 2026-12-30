import os
import json
import tempfile
from . import dirs
from .crc import Crc
crc32 = Crc()
def path():
    return os.path.join(dirs.configdir(), "bbs.json")
def key(name):
    return f"{crc32.crc(name.encode('utf-8')):08x}"
def load():
    #the entries, [] when there is no database yet, or None when one exists but cannot be read, which --save must then not overwrite
    dbpath = path()
    try:
        mode = os.stat(dbpath).st_mode
    except OSError:
        return []
    if os.name != "nt" and mode & 0o077: #Windows reports every file as 0666 and guards access with ACLs instead
        print(f"Refusing to read {dbpath}: mode {mode&0o777:03o} allows group or world access.")
        print(f"Fix it with: chmod 600 {dbpath}")
        return None
    try:
        with open(dbpath, "r") as fh:
            return json.load(fh)
    except (OSError, ValueError) as e:
        print(f"Could not read {dbpath}: {e}")
        return None
def save(entries):
    #written beside it and renamed over it, so a crash or a full disk midway leaves the old database whole
    dbpath = path()
    os.makedirs(os.path.dirname(dbpath), mode=0o700, exist_ok=True)
    (fd, temp) = tempfile.mkstemp(prefix="bbs.json.", dir=os.path.dirname(dbpath))
    try:
        with os.fdopen(fd, "w") as fh:
            json.dump(entries, fh, indent=1)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(temp, 0o600) #mkstemp's 0600 less the umask, which load would refuse if it took more
        os.replace(temp, dbpath)
    except OSError:
        os.unlink(temp)
        raise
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
        return f"{entry['address']}@{entry.get('port', 115200)}"+(f",{entry['flow']}" if "flow" in entry else "")
    return f"{entry['address']}:{entry.get('port', 22 if entry['type'] == 'ssh' else 23)}"
