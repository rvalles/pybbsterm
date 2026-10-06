#!/usr/bin/env python3
import os
import sys
import argparse
import BbsDb
def parsetcp(spec):
    param = spec.split(':')
    if len(param) > 2:
        print("Malformed hostname.")
        sys.exit(2)
    if len(param) > 1:
        return (param[0], int(param[1]))
    return (param[0], 23)
def parseserial(spec):
    param = spec.split(',')
    if len(param) > 2:
        print("Serial: Too many colons.")
        sys.exit(2)
    if len(param) > 1:
        return (param[0], int(param[1]))
    return (param[0], 115200)
def main():
    parser = argparse.ArgumentParser(description="ANSI-BBS terminal.")
    parser.add_argument('-b', '--bbs', dest='bbs', action='store', metavar='hash|name', help="connect using a stored directory entry")
    parser.add_argument('-l', '--list', dest='list', action='store_true', help="list stored directory entries and exit")
    parser.add_argument('--save', dest='save', action='store', metavar='hash|name', help="save/update a directory entry instead of connecting")
    parser.add_argument('--login', dest='login', action='store', metavar='user', help="set the login on the entry being saved")
    parser.add_argument('--password', dest='password', action='store_true', help="prompt for the password of the entry being saved")
    parser.add_argument('-s', '--serial', dest='serial', action='store', metavar='dev[,rate]', help="attach to a serial port")
    parser.add_argument('-t', '--tcp', dest='tcp', action='store', metavar='host[:port]', help="make a TCP connection")
    parser.add_argument('-r', '--replay', dest='replay', action='store', metavar='logfile', help="replay a capture log")
    parser.add_argument('--scheme', dest='colorscheme', action='store', metavar='colorscheme', help="pick a color scheme")
    parser.add_argument('--font', dest='font', action='store', metavar='font[,size]', help="request font by name and size ")
    parser.add_argument('--fontfile', dest='fontfile', action='store', metavar='fontfile[,size]', help="load font file with size")
    parser.add_argument('--no-sixel', dest='sixel', action='store_false', help="neither advertise nor draw sixel graphics, staying strictly ANSI-BBS")
    parser.add_argument('--autodownload', dest='autodownload', action='store_true', help="start a Kermit download when the board sends a Send-Init, as C-Kermit's SET TERMINAL AUTODOWNLOAD")
    args = parser.parse_args()
    if (args.login or args.password) and not args.save:
        parser.error("--login and --password only apply with --save")
    #print(vars(args))
    if args.colorscheme == "help":
        from Term import Term
        term = Term()
        print(f"Color schemes available: {term.setcolorscheme(args.colorscheme)}")
        sys.exit(2)
    if args.list:
        entries = BbsDb.load()
        if not entries:
            print(f"No directory entries. Expected database at {BbsDb.path()}")
            sys.exit(0)
        for entry in entries:
            if entry["type"] in ("tcp", "serial"):
                kind = entry["type"]
            else:
                kind = entry["type"]+"!" #no transport for it, needs hand editing
            if not entry.get("login"):
                creds = ""
            elif entry.get("password"):
                creds = "[login+pass]"
            else:
                creds = "[login]"
            print(f"{BbsDb.key(entry['name'])}  {kind:<7} {BbsDb.describe(entry):<28} {entry['name']:<24} {creds}")
        sys.exit(0)
    if args.save:
        entries = BbsDb.load()
        entry = BbsDb.find(entries, args.save)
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
        if args.login:
            entry["login"] = args.login
        if args.password:
            import getpass
            entry["password"] = getpass.getpass(f"Password for {entry['name']}: ")
        BbsDb.save(entries)
        print(f"Saved {entry['name']!r} [{BbsDb.key(entry['name'])}] {entry['type']} {BbsDb.describe(entry)} to {BbsDb.path()}")
        sys.exit(0)
    endpoints = {'serial', 'tcp', 'replay', 'bbs'}.intersection({k: v for k, v in vars(args).items() if v is not None})
    if len(endpoints) != 1:
        parser.print_usage()
        sys.exit(2)
    bbsentry = None
    if args.bbs:
        bbsentry = BbsDb.find(BbsDb.load(), args.bbs)
        if not bbsentry:
            print(f"No directory entry matching {args.bbs!r}. Try --list.")
            sys.exit(2)
        if bbsentry["type"] == "tcp":
            from EndpointTCP import EndpointTCP
            endpoint = EndpointTCP(host=bbsentry["address"], port=bbsentry.get("port", 23))
        elif bbsentry["type"] == "serial":
            from EndpointSerial import EndpointSerial
            endpoint = EndpointSerial(device=bbsentry["address"], rate=bbsentry.get("port", 115200))
        else:
            print(f"Entry {bbsentry['name']!r} uses transport {bbsentry['type']!r}, which pybbsterm cannot speak.")
            print(f"Edit {BbsDb.path()} and give it type tcp or serial, or: --save {BbsDb.key(bbsentry['name'])} -t host:port")
            sys.exit(2)
    if args.serial:
        (serialdev, serialrate) = parseserial(args.serial)
        from EndpointSerial import EndpointSerial
        endpoint = EndpointSerial(device=serialdev, rate=serialrate)
    if args.tcp:
        (host, port) = parsetcp(args.tcp)
        from EndpointTCP import EndpointTCP
        endpoint = EndpointTCP(host=host, port=port)
    if args.replay:
        from EndpointReplay import EndpointReplay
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
    from Term import Term
    term = Term()
    term.sixel = args.sixel
    term.autodownload = args.autodownload
    from KeyboardTranslatorBasic import KeyboardTranslatorBasic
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
        print(f"Directory entry: {bbsentry['name']} [{BbsDb.key(bbsentry['name'])}]")
    term.attach(endpoint)
    term.loop()
    return
if __name__ == "__main__":
    main()
