import os
import sys
import argparse
from . import bbsdb
def parsetcp(spec, port=23):
    param = spec.split(':')
    if len(param) > 2:
        print("Malformed hostname.")
        sys.exit(2)
    if len(param) > 1:
        if not (param[1].isdecimal() and 0 < int(param[1]) < 65536):
            print(f"Port {param[1]!r} is not a number from 1 to 65535.")
            sys.exit(2)
        return (param[0], int(param[1]))
    return (param[0], port)
def parsessh(spec):
    (user, at, hostport) = spec.rpartition('@')
    if not user: #rather than this machine's account name, sent to every board before its host key is checked
        print("SSH: give the user name, as user@host[:port].")
        sys.exit(2)
    return (user,)+parsetcp(hostport, 22)
def sshline(host, port, user, password, auth, interactive):
    if auth not in ("auto", "none", "password"):
        print(f"SSH authentication {auth!r} is not one of auto, none or password.")
        sys.exit(2)
    if auth == "password" and password is None:
        print("SSH password authentication needs a stored password: --save NAME --password")
        sys.exit(2)
    from .endpointssh import EndpointSSH
    return EndpointSSH(host=host, port=port, user=user, password=password, auth=auth, interactive=interactive)
def entryssh(entry, auth, interactive):
    #an ssh directory entry's line; auth from the command line overrides the entry's
    if not entry.get("login"):
        print(f"Entry {entry['name']!r} has no login, which SSH needs: --save {bbsdb.key(entry['name'])} --login NAME")
        sys.exit(2)
    return sshline(entry["address"], entry.get("port", 22), entry["login"], entry.get("password"), auth or entry.get("sshauth", "auto"), interactive)
def parseserial(spec):
    param = spec.split(',')
    if len(param) > 3:
        print("Serial: Too many commas.")
        sys.exit(2)
    if len(param) > 1 and not (param[1].isdecimal() and int(param[1]) > 0):
        print(f"Serial: rate {param[1]!r} is not a positive number.")
        sys.exit(2)
    return (param[0], int(param[1]) if len(param) > 1 else 115200, checkflow(param[2] if len(param) > 2 else "none", "Serial"))
def windowsize(text):
    if not text.isdigit() or int(text) > 31:
        raise argparse.ArgumentTypeError(f"a Kermit window is 0 to 31 packets, not {text}")
    return int(text)
def kermitsettings(entry, prefixing, window):
    #--prefixing and --window, else the directory entry's, which a hand edit may have spoiled
    if entry and prefixing is None and "prefixing" in entry:
        prefixing = entry["prefixing"]
        if prefixing not in ("all", "cautious", "minimal"):
            print(f"Entry {entry['name']!r}: prefixing {prefixing!r} is not one of all, cautious or minimal.")
            sys.exit(2)
    if entry and window is None and "window" in entry:
        window = entry["window"]
        if type(window) is not int or not 0 <= window <= 31:
            print(f"Entry {entry['name']!r}: window {window!r} is not a number from 0 to 31.")
            sys.exit(2)
    return (prefixing or "all", window)
def checkflow(flow, where):
    #pyserial's DSR/DTR flow control works on Windows only, so it is not offered
    if flow not in ("none", "rtscts", "xonxoff"):
        print(f"{where}: flow control {flow!r} is not one of none, rtscts or xonxoff.")
        sys.exit(2)
    return flow
def parseextensions(tokens, known, where):
    #-x's comma-separated names or a directory entry's list: all or none alone, or known names
    if not isinstance(tokens, list) or not all(isinstance(token, str) for token in tokens):
        print(f"{where}: extensions must be a list of names, as --save -x writes it.")
        sys.exit(2)
    if tokens in (["all"], ["none"]):
        return set(known) if tokens == ["all"] else set()
    if "all" in tokens or "none" in tokens:
        print(f"{where}: all and none stand alone, not in a list of names.")
        sys.exit(2)
    unknown = [token for token in tokens if token not in known]
    if unknown:
        print(f"{where}: unknown extension {', '.join(map(repr, unknown))}. Known: {', '.join(known)}; -x help describes them.")
        sys.exit(2)
    return set(tokens)
def extensionslabel(value):
    return ",".join(map(str, value)) if isinstance(value, list) else repr(value) #tolerates a hand-edited entry
def main():
    os.environ.setdefault("SDL_VIDEO_X11_WMCLASS", "pybbsterm") #else pygame takes sys.argv[0]'s name, __main__.py under -m
    parser = argparse.ArgumentParser(prog="pybbsterm", description="ANSI-BBS terminal.")
    parser.add_argument('-b', '--bbs', dest='bbs', action='store', metavar='hash|name', help="connect using a stored directory entry")
    parser.add_argument('-l', '--list', dest='list', action='store_true', help="list stored directory entries and exit")
    parser.add_argument('--save', dest='save', action='store', metavar='hash|name', help="save/update a directory entry instead of connecting")
    parser.add_argument('--login', dest='login', action='store', metavar='user', help="set the login on the entry being saved")
    parser.add_argument('--password', dest='password', action='store_true', help="prompt for the password of the entry being saved")
    parser.add_argument('-s', '--serial', dest='serial', action='store', metavar='dev[,rate[,flow]]', help="attach to a serial port, or a pyserial URL such as rfc2217://host:port; flow control none, rtscts or xonxoff (Kermit only)")
    parser.add_argument('-t', '--tcp', dest='tcp', action='store', metavar='host[:port]', help="make a TCP connection")
    parser.add_argument('--ssh', dest='ssh', action='store', metavar='user@host[:port]', help="connect over SSH, through libssh")
    parser.add_argument('--ssh-auth', dest='sshauth', choices=('auto', 'none', 'password'), help="auto: the user name alone, then the stored password; none: the name alone; password: the stored password only")
    parser.add_argument('-r', '--replay', dest='replay', action='store', metavar='logfile', help="replay a capture log")
    parser.add_argument('--scheme', dest='colorscheme', action='store', metavar='colorscheme', help="pick a color scheme")
    parser.add_argument('--font', dest='font', action='store', metavar='name|path[,size]', help="a font file name such as Bm437_Amstrad_PC-2y, a path, or a family name, with an optional size; the default is Bm437_IBM_VGA_9x16 from the Ultimate Oldschool PC Font Pack, int10h.org")
    parser.add_argument('--no-sixel', dest='sixel', action='store_false', help="neither advertise nor draw sixel graphics, staying strictly ANSI-BBS")
    parser.add_argument('--no-repeat', dest='repeat', action='store_false', help="ignore REP, which ANSI-BBS2 defines but the original ANSI-BBS does not")
    parser.add_argument('-x', '--extensions', dest='extensions', action='store', metavar='name,...|all|none|help', help="switch on sequences beyond ANSI-BBS by name, replacing a directory entry's list; -x help lists them")
    parser.add_argument('--transfer-log', dest='transferlog', metavar='FILE', help="append the transfer log to FILE instead of transfers.log in the state directory")
    parser.add_argument('--prefixing', choices=('all', 'cautious', 'minimal'), help="which control characters Kermit's data packets prefix: all, the default; cautious; or minimal, the fastest, for lines that pass control characters through; NUL, SOH, LF, CR, XON and XOFF always. --save stores it on the entry")
    parser.add_argument('--window', type=windowsize, metavar='N', help="how many Kermit packets may be in flight at once, 1 to 31, 31 by default, or 0 to leave sliding windows out altogether; the smaller of ours and the peer's is used. --save stores it on the entry")
    parser.add_argument('--autodownload', dest='autodownload', action='store_true', help="start a Kermit download when the board sends a Send-Init, as C-Kermit's SET TERMINAL AUTODOWNLOAD")
    args = parser.parse_args()
    if (args.login or args.password) and not args.save:
        parser.error("--login and --password only apply with --save")
    if args.transferlog and not os.path.isdir(os.path.dirname(os.path.abspath(args.transferlog))):
        parser.error(f"--transfer-log: no directory for {args.transferlog}")
    #print(vars(args))
    if args.colorscheme == "help":
        from .term import Term
        print(f"Color schemes available: {list(Term.colortable.keys())}")
        sys.exit(0)
    if args.extensions == "help":
        from .term import Term
        print("Extensions, off unless named with -x or in a directory entry:")
        for (name, what) in Term.knownextensions.items():
            print(f"  {name:<14} {what}")
        sys.exit(0)
    if args.list:
        entries = bbsdb.load()
        if entries is None:
            sys.exit(2)
        if not entries:
            print(f"No directory entries. Expected database at {bbsdb.path()}")
            sys.exit(0)
        for entry in entries:
            if entry["type"] in ("tcp", "serial", "ssh"):
                kind = entry["type"]
            else:
                kind = entry["type"]+"!" #no transport for it, needs hand editing
            if not entry.get("login"):
                creds = ""
            elif entry.get("password"):
                creds = "[login+pass]"
            else:
                creds = "[login]"
            if "extensions" in entry:
                creds = f"{creds} ext:{extensionslabel(entry['extensions'])}".lstrip()
            if "sshauth" in entry:
                creds = f"{creds} auth:{entry['sshauth']}".lstrip()
            if "prefixing" in entry:
                creds = f"{creds} pfx:{entry['prefixing']}".lstrip()
            if "window" in entry:
                creds = f"{creds} win:{entry['window']}".lstrip()
            print(f"{bbsdb.key(entry['name'])}  {kind:<7} {bbsdb.describe(entry):<28} {entry['name']:<24} {creds}".rstrip())
        sys.exit(0)
    if args.save:
        entries = bbsdb.load()
        if entries is None:
            print("Not saving, as that would replace the whole database with this one entry.")
            sys.exit(2)
        entry = bbsdb.find(entries, args.save)
        if not entry:
            if len(args.save) == 8 and all(c in "0123456789abcdefABCDEF" for c in args.save):
                print(f"No entry with hash {args.save}. A hash can only update an existing entry, since it carries no name.")
                sys.exit(2)
            entry = {"name": args.save, "type": "tcp", "address": "", "port": 23}
            entries.append(entry)
            print(f"Creating entry {args.save!r}.")
        if args.tcp:
            (entry["address"], entry["port"]) = parsetcp(args.tcp)
            entry["type"] = "tcp"
        if args.serial:
            (entry["address"], entry["port"], flow) = parseserial(args.serial)
            entry["type"] = "serial"
            if flow == "none":
                entry.pop("flow", None)
            else:
                entry["flow"] = flow
        if args.ssh:
            (entry["login"], entry["address"], entry["port"]) = parsessh(args.ssh)
            entry["type"] = "ssh"
        if entry["type"] != "serial": #another transport's settings go with it, so switching back cannot revive them
            entry.pop("flow", None)
        if entry["type"] != "ssh":
            entry.pop("sshauth", None)
        if args.sshauth:
            if entry["type"] != "ssh":
                print(f"--ssh-auth applies to ssh entries; {entry['name']!r} is {entry['type']}.")
                sys.exit(2)
            if args.sshauth == "auto":
                entry.pop("sshauth", None)
            else:
                entry["sshauth"] = args.sshauth
        if args.login:
            entry["login"] = args.login
        if args.password:
            import getpass
            entry["password"] = getpass.getpass(f"Password for {entry['name']}: ")
        if args.extensions is not None:
            from .term import Term
            tokens = list(dict.fromkeys(args.extensions.split(',')))
            parseextensions(tokens, Term.knownextensions, "-x")
            if tokens == ["none"]:
                entry.pop("extensions", None)
            else:
                entry["extensions"] = tokens #as given, so all keeps meaning every extension
        if args.prefixing == "all":
            entry.pop("prefixing", None)
        elif args.prefixing:
            entry["prefixing"] = args.prefixing
        if args.window == 31:
            entry.pop("window", None)
        elif args.window is not None:
            entry["window"] = args.window
        bbsdb.save(entries)
        ext = f" ext:{extensionslabel(entry['extensions'])}" if "extensions" in entry else ""
        ext += f" pfx:{entry['prefixing']}" if "prefixing" in entry else ""
        ext += f" win:{entry['window']}" if "window" in entry else ""
        print(f"Saved {entry['name']!r} [{bbsdb.key(entry['name'])}] {entry['type']} {bbsdb.describe(entry)}{ext} to {bbsdb.path()}")
        sys.exit(0)
    endpoints = {'serial', 'tcp', 'ssh', 'replay', 'bbs'}.intersection({k: v for k, v in vars(args).items() if v is not None})
    if len(endpoints) != 1:
        parser.print_usage()
        sys.exit(2)
    bbsentry = None
    if args.bbs:
        bbsentry = bbsdb.find(bbsdb.load() or [], args.bbs)
        if not bbsentry:
            print(f"No directory entry matching {args.bbs!r}. Try --list.")
            sys.exit(2)
        if bbsentry["type"] == "tcp":
            from .endpointtcp import EndpointTCP
            endpoint = EndpointTCP(host=bbsentry["address"], port=bbsentry.get("port", 23))
        elif bbsentry["type"] == "serial":
            from .endpointserial import EndpointSerial
            endpoint = EndpointSerial(device=bbsentry["address"], rate=bbsentry.get("port", 115200), flow=checkflow(bbsentry.get("flow", "none"), f"Entry {bbsentry['name']!r}"))
        elif bbsentry["type"] == "ssh":
            endpoint = entryssh(bbsentry, args.sshauth, True)
        else:
            print(f"Entry {bbsentry['name']!r} uses transport {bbsentry['type']!r}, which pybbsterm cannot speak.")
            print(f"Edit {bbsdb.path()} and give it type tcp, serial or ssh, or: --save {bbsdb.key(bbsentry['name'])} -t host:port")
            sys.exit(2)
    if args.sshauth and not args.ssh and not (bbsentry and bbsentry["type"] == "ssh"):
        parser.error("--ssh-auth applies to SSH connections")
    if args.serial:
        (serialdev, serialrate, flow) = parseserial(args.serial)
        from .endpointserial import EndpointSerial
        endpoint = EndpointSerial(device=serialdev, rate=serialrate, flow=flow)
    if args.tcp:
        (host, port) = parsetcp(args.tcp)
        from .endpointtcp import EndpointTCP
        endpoint = EndpointTCP(host=host, port=port)
    if args.ssh:
        (user, host, port) = parsessh(args.ssh)
        endpoint = sshline(host, port, user, None, args.sshauth or "auto", True)
    if args.replay:
        from .endpointreplay import EndpointReplay
        endpoint = EndpointReplay(path=args.replay)
    from .term import Term
    from . import fonts #pygame, which pybbsterm-xfer, importing this module, must not load
    if args.extensions is not None:
        extensions = parseextensions(args.extensions.split(','), Term.knownextensions, "-x")
    elif bbsentry and "extensions" in bbsentry:
        extensions = parseextensions(bbsentry["extensions"], Term.knownextensions, f"Entry {bbsentry['name']!r}")
    else:
        extensions = set()
    (prefixing, window) = kermitsettings(bbsentry, args.prefixing, args.window)
    term = Term()
    term.sixel = args.sixel
    term.repeat = args.repeat
    term.extensions = extensions
    term.autodownload = args.autodownload
    term.transferlog = args.transferlog
    (term.prefixing, term.kermitwindow) = (prefixing, window)
    from .keyboardtranslatorbasic import KeyboardTranslatorBasic
    translator = KeyboardTranslatorBasic()
    term.setkeyboardtranslator(translator)
    if args.font:
        (fontpath, fontsize, why) = fonts.resolve(args.font)
        if why:
            print(why)
            sys.exit(2)
    else:
        found = fonts.default()
        if not found:
            print(f"No fixed-width font found, not even a generic one; tried {fonts.tried()}. To fix it, {fonts.HINT}.")
            sys.exit(2)
        (fontpath, fontsize, recommended) = found
        if not recommended:
            print(f"Warning: none of the recommended fonts was found (tried {fonts.tried()}); using {os.path.basename(fontpath)}. For the intended look, {fonts.HINT}.")
    font = term.setfontbypath(fontpath, fontsize)
    if not font:
        sys.exit(2)
    print(f"Selected font: {font}")
    if args.colorscheme:
        result = term.setcolorscheme(args.colorscheme)
        if result != args.colorscheme:
            print(f"Color schemes available: {result}")
            sys.exit(2)
        del result
    if bbsentry:
        term.setbbsentry(bbsentry)
        print(f"Directory entry: {bbsentry['name']} [{bbsdb.key(bbsentry['name'])}]")
    if not term.attach(endpoint):
        sys.exit(1)
    term.loop()
    return
