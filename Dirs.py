import os
import sys
def userdir(xdgvar, xdgdefault, macos, windowsvar):
    if os.environ.get(xdgvar):
        base = os.environ[xdgvar]
    elif sys.platform == "win32":
        base = os.environ[windowsvar]
    elif sys.platform == "darwin":
        base = os.path.expanduser(macos)
    else:
        base = os.path.expanduser(xdgdefault)
    return os.path.join(base, "pybbsterm")
def configdir():
    return userdir("XDG_CONFIG_HOME", "~/.config", "~/Library/Application Support", "APPDATA")
def statedir():
    return userdir("XDG_STATE_HOME", "~/.local/state", "~/Library/Logs", "LOCALAPPDATA")
