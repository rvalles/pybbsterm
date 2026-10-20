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
    if len(param) > 2:
        print("Serial: Too many commas.")
        sys.exit(2)
    if len(param) > 1:
        return (param[0], int(param[1]))
    return (param[0], 115200)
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
    parser.add_argument('-s', '--serial', dest='serial', action='store', metavar='dev[,rate]', help="attach to a serial port, or a pyserial URL such as rfc2217://host:port")
    parser.add_argument('-t', '--tcp', dest='tcp', action='store', metavar='host[:port]', help="make a TCP connection")
    parser.add_argument('--ssh', dest='ssh', action='store', metavar='user@host[:port]', help="connect over SSH, through libssh")
    parser.add_argument('--ssh-auth', dest='sshauth', choices=('auto', 'none', 'password'), help="auto: the user name alone, then the stored password; none: the name alone; password: the stored password only")
    parser.add_argument('-r', '--replay', dest='replay', action='store', metavar='logfile', help="replay a capture log")
    parser.add_argument('--scheme', dest='colorscheme', action='store', metavar='colorscheme', help="pick a color scheme")
    parser.add_argument('--font', dest='font', action='store', metavar='font[,size]', help="request font by name and size ")
    parser.add_argument('--fontfile', dest='fontfile', action='store', metavar='fontfile[,size]', help="load font file with size")
    parser.add_argument('--no-sixel', dest='sixel', action='store_false', help="neither advertise nor draw sixel graphics, staying strictly ANSI-BBS")
    parser.add_argument('--no-repeat', dest='repeat', action='store_false', help="ignore REP, which ANSI-BBS2 defines but the original ANSI-BBS does not")
    parser.add_argument('-x', '--extensions', dest='extensions', action='store', metavar='name,...|all|none|help', help="switch on sequences beyond ANSI-BBS by name, replacing a directory entry's list; -x help lists them")
    parser.add_argument('--autodownload', dest='autodownload', action='store_true', help="start a Kermit download when the board sends a Send-Init, as C-Kermit's SET TERMINAL AUTODOWNLOAD")
    args = parser.parse_args()
    if (args.login or args.password) and not args.save:
        parser.error("--login and --password only apply with --save")
    #print(vars(args))
    if args.colorscheme == "help":
        from .term import Term
        term = Term()
        print(f"Color schemes available: {term.setcolorscheme(args.colorscheme)}")
        sys.exit(2)
    if args.extensions == "help":
        from .term import Term
        print("Extensions, off unless named with -x or in a directory entry:")
        for (name, what) in Term.knownextensions.items():
            print(f"  {name:<14} {what}")
        sys.exit(2)
    if args.list:
        entries = bbsdb.load()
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
            print(f"{bbsdb.key(entry['name'])}  {kind:<7} {bbsdb.describe(entry):<28} {entry['name']:<24} {creds}".rstrip())
        sys.exit(0)
    if args.save:
        entries = bbsdb.load()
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
            (entry["address"], entry["port"]) = parseserial(args.serial)
            entry["type"] = "serial"
        if args.ssh:
            (entry["login"], entry["address"], entry["port"]) = parsessh(args.ssh)
            entry["type"] = "ssh"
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
        bbsdb.save(entries)
        ext = f" ext:{extensionslabel(entry['extensions'])}" if "extensions" in entry else ""
        print(f"Saved {entry['name']!r} [{bbsdb.key(entry['name'])}] {entry['type']} {bbsdb.describe(entry)}{ext} to {bbsdb.path()}")
        sys.exit(0)
    endpoints = {'serial', 'tcp', 'ssh', 'replay', 'bbs'}.intersection({k: v for k, v in vars(args).items() if v is not None})
    if len(endpoints) != 1:
        parser.print_usage()
        sys.exit(2)
    bbsentry = None
    if args.bbs:
        bbsentry = bbsdb.find(bbsdb.load(), args.bbs)
        if not bbsentry:
            print(f"No directory entry matching {args.bbs!r}. Try --list.")
            sys.exit(2)
        if bbsentry["type"] == "tcp":
            from .endpointtcp import EndpointTCP
            endpoint = EndpointTCP(host=bbsentry["address"], port=bbsentry.get("port", 23))
        elif bbsentry["type"] == "serial":
            from .endpointserial import EndpointSerial
            endpoint = EndpointSerial(device=bbsentry["address"], rate=bbsentry.get("port", 115200))
        elif bbsentry["type"] == "ssh":
            endpoint = entryssh(bbsentry, args.sshauth, True)
        else:
            print(f"Entry {bbsentry['name']!r} uses transport {bbsentry['type']!r}, which pybbsterm cannot speak.")
            print(f"Edit {bbsdb.path()} and give it type tcp, serial or ssh, or: --save {bbsdb.key(bbsentry['name'])} -t host:port")
            sys.exit(2)
    if args.sshauth and not args.ssh and not (bbsentry and bbsentry["type"] == "ssh"):
        parser.error("--ssh-auth applies to SSH connections")
    if args.serial:
        (serialdev, serialrate) = parseserial(args.serial)
        from .endpointserial import EndpointSerial
        endpoint = EndpointSerial(device=serialdev, rate=serialrate)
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
    if len({'font', 'fontfile'}.intersection({k: v for k, v in vars(parser.parse_args()).items() if v is not None}))>1:
        print("Specify font or fontfile, not both.")
        sys.exit(2)
    fontsize = False
    fontnamedefault = ['terminus', 'profont', 'consolas', 'notosansmono', 'dejavusansmono', 'courier']
    fontpath = "/usr/share/fonts/misc/Bm437_Amstrad_PC-2y.otb"
    #fontpath = "/usr/share/fonts/misc/Bm437_IBM_VGA_9x16.otb"
    #fontpath = "/usr/share/fonts/misc/Bm437_IBM_XGA-AI_12x23.otb"
    if not os.path.isfile(fontpath):
        del fontpath
    if args.fontfile:
        fontfileparam = args.fontfile.split(',')
        if len(fontfileparam)>2:
            print("Fontpath: too many comma.")
            sys.exit(2)
        if len(fontfileparam) > 1:
            fontsize = float(fontfileparam[1])
        fontpath = fontfileparam[0]
    if args.font:
        fontparam = args.font.split(',')
        if len(fontparam)>2:
            print("Fontpath: too many comma.")
            sys.exit(2)
        if len(fontparam) > 1:
            fontsize = float(fontparam[1])
        fontname = fontparam[0]
    from .term import Term
    if args.extensions is not None:
        extensions = parseextensions(args.extensions.split(','), Term.knownextensions, "-x")
    elif bbsentry and "extensions" in bbsentry:
        extensions = parseextensions(bbsentry["extensions"], Term.knownextensions, f"Entry {bbsentry['name']!r}")
    else:
        extensions = set()
    term = Term()
    term.sixel = args.sixel
    term.repeat = args.repeat
    term.extensions = extensions
    term.autodownload = args.autodownload
    from .keyboardtranslatorbasic import KeyboardTranslatorBasic
    translator = KeyboardTranslatorBasic()
    term.setkeyboardtranslator(translator)
    if 'fontname' in locals():
        font = term.setfontbyname(fontname, fontsize)
    elif 'fontpath' in locals():
        font = term.setfontbypath(fontpath, fontsize)
    else:
        font = term.setfontbyname(fontnamedefault, 24)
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
    term.attach(endpoint)
    term.loop()
    return
