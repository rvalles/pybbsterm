import os
import sys
import stat
import time
import queue
import shutil
import signal
import argparse
import tempfile
import threading
import contextlib
from . import bbsdb, xferlog
from .cli import parsetcp, parseserial, checkflow, parsessh, sshline, entryssh
from .xferxmodem import XferXmodem, safename
from .xferkermit import XferKermit, errorpacket
from .endpointstdio import EndpointStdio
from .endpointtcp import EndpointTCP
sendprotocols = ("ymodem-fallback", "ymodem", "ymodem-g", "xmodem-auto", "xmodem-1k", "xmodem-crc", "xmodem", "kermit", "kermit-stream", "kermit-resend")
receiveprotocols = ("auto", "ymodem", "ymodem-g", "xmodem-1k", "xmodem-crc", "xmodem", "kermit", "kermit-get", "kermit-reget")
class Halted(Exception):
    #a signal while the line opens, where nothing polls the stop list
    pass
def writeall(fd, data):
    view = memoryview(data)
    while view:
        view = view[os.write(fd, view):]
    return
def piped(fd):
    return stat.S_ISFIFO(os.fstat(fd).st_mode)
def sameline(a, b):
    if os.name == "nt": #fstat gives pipes no inode there
        return os.isatty(a) and os.isatty(b)
    return os.path.samestat(os.fstat(a), os.fstat(b))
class Report(object):
    #progress and messages on stderr, since stdout may carry the line or the data
    def __init__(self, quiet, mute):
        (self.quiet, self.mute) = (quiet, mute)
        self.tty = os.isatty(2)
        self.shown = 0
    def say(self, text, error=False):
        if self.mute or (self.quiet and not error):
            return
        self.clear()
        print(text, file=sys.stderr, flush=True)
        return
    def clear(self):
        if self.shown:
            sys.stderr.write("\r"+" "*self.shown+"\r")
            self.shown = 0
        return
    def progress(self, x):
        if self.mute or self.quiet or not self.tty:
            return
        elapsed = (x.endtime or time.monotonic())-x.starttime if x.starttime else 0
        rate = x.acked/elapsed if elapsed > 0 else 0
        name = os.path.basename(x.path) or "waiting"
        if x.filecount and x.filecount > 1:
            name += f" ({min(x.fileindex+1, x.filecount)} of {x.filecount})"
        amount = xferlog.formatsize(x.acked) if x.size is None else f"{xferlog.formatsize(x.acked)} of {xferlog.formatsize(x.size)} ({x.acked*100//x.size if x.size else 100}%)"
        eta = xferlog.formatduration((x.size-x.acked)/rate) if rate > 0 and x.size and x.acked < x.size else "--:--"
        text = f"{name}  {amount}  {xferlog.formatsize(rate)}/s  ETA {eta}  {x.protocol}: {x.status}"+(f"  errors {x.errors}" if x.errors else "")
        text = text[:os.get_terminal_size(2).columns-1] #a wrapped line could not be rewritten in place
        sys.stderr.write("\r"+text+" "*(self.shown-len(text)))
        sys.stderr.flush()
        self.shown = len(text)
        return
def drive(x, inbox, stop, report, line):
    #what Term's loop does for a transfer: received bytes in, a tick every 250 ms whether bytes come or not; True if the line closed
    due = time.monotonic()
    closed = False
    while not x.done:
        try:
            data = inbox.get(timeout=max(0, due-time.monotonic()))
        except queue.Empty:
            data = b''
        if stop:
            x.cancel(stop[0])
            break
        if data is None:
            closed = True
            why = getattr(line, "error", None)
            x.cancel(f"Connection closed: {why}" if why else "Connection closed")
        elif data:
            x.processrecv(data)
        while getattr(x, "notes", None): #Kermit's account of the negotiation
            report.say(x.notes.pop(0))
        if time.monotonic() >= due and not x.done:
            x.tick()
            if x.action != "serve": #a server waiting for a command has no progress to show
                report.progress(x)
            due = time.monotonic()+0.25
    return closed
def windowsize(text):
    if not text.isdigit() or int(text) > 31:
        raise argparse.ArgumentTypeError(f"a Kermit window is 0 to 31 packets, not {text}")
    return int(text)
def serve(line, inbox, stop, report, root, stamp, source, logger, prefixing, window):
    #Kermit server: command wait, then each command's transaction on a fresh XferKermit, back to command wait whatever its outcome
    (cwd, leftover, repeat) = (root, b'', None)
    while True:
        x = XferKermit(action="serve", endpoint=line, directory=root, cwd=cwd, repeat=repeat, window=window)
        x.processrecv(leftover)
        if drive(x, inbox, stop, report, line) or stop or x.handoff == "finish":
            return x
        (cwd, leftover, repeat) = (x.cwd, x.leftover, None)
        if x.handoff is None: #refused with an E, or the client's own E
            report.say(x.status)
            continue
        if x.handoff == "receive":
            x = XferKermit(action="receive", endpoint=line, forceprotocol="kermit", directory=cwd, stamp=stamp, source=source, flat=True, logger=logger, window=window)
        else:
            try:
                x = XferKermit(action="send", endpoint=line, logger=None if "text" in x.handoff else logger, prefixing=prefixing, window=window, **x.handoff)
            except OSError as e: #gone or unreadable since the command listed it
                line.write(errorpacket(f"Cannot read {os.path.basename(e.filename or '')}: {e.strerror}"))
                report.say(f"Cannot read {e.filename}: {e.strerror}")
                continue
        x.processrecv(leftover)
        if drive(x, inbox, stop, report, line) or stop:
            return x
        if x.logger is None and x.status != "Complete": #a text reply has no log line to report its failure
            report.say(x.status)
        leftover = x.leftover
        if x.action == "receive" and x.status == "Complete": #its ACK to the client's B goes to command wait, in case that ACK is lost
            repeat = (x.expected % 64, x.lastack, x.chk)
def main():
    parser = argparse.ArgumentParser(prog="pybbsterm-xfer", description="Send or receive files with pybbsterm's XMODEM, YMODEM and Kermit, without the terminal.")
    actions = parser.add_subparsers(dest="action", required=True)
    commands = {}
    for (action, protocols, default, purpose) in (("send", sendprotocols, "ymodem-fallback", "send files"), ("receive", receiveprotocols, "auto", "receive files"), ("server", None, None, "serve a directory to a Kermit client until it says FINISH or BYE, exiting 0; a line that closes first exits 1")):
        command = commands[action] = actions.add_parser(action, help=purpose)
        line = command.add_mutually_exclusive_group(required=True)
        line.add_argument('-b', '--bbs', metavar='hash|name', help="connect using a stored directory entry")
        line.add_argument('-s', '--serial', metavar='dev[,rate[,flow]]', help="use a serial port, or a pyserial URL such as rfc2217://host:port; flow control none, rtscts or xonxoff (Kermit only)")
        line.add_argument('-t', '--tcp', metavar='host[:port]', help="make a TCP connection")
        line.add_argument('--ssh', metavar='user@host[:port]', help="connect over SSH, to a host whose key pybbsterm has accepted")
        line.add_argument('--stdio', action='store_true', help="talk the protocol on stdin and stdout, as a BBS or another terminal runs an external protocol")
        if protocols:
            command.add_argument('-p', '--protocol', choices=protocols, default=default, help=f"default: {default}")
        command.add_argument('--ssh-auth', dest='sshauth', choices=('auto', 'none', 'password'), help="auto: the user name alone, then the stored password; none: the name alone; password: the stored password only")
        if action != "receive":
            command.add_argument('--prefixing', choices=('all', 'cautious', 'minimal'), help="which control characters Kermit's data packets prefix: all, the default; cautious; or minimal, the fastest, for lines that pass control characters through; NUL, SOH, LF, CR, XON and XOFF always")
        command.add_argument('--window', type=windowsize, metavar='N', help="how many Kermit packets may be in flight at once, 1 to 31, 31 by default, or 0 to leave sliding windows out altogether. The smaller of our window and the peer's is used: lower ours for a peer that offers more than it can hold")
        command.add_argument('--transfer-log', dest='transferlog', metavar='FILE', help="append the transfer log to FILE instead of transfers.log in the state directory")
        command.add_argument('-q', '--quiet', action='store_true', help="no progress or messages, errors only")
        command.add_argument('-v', '--verbose', action='store_true', help="also show the protocols' own diagnostics")
    commands["send"].add_argument('--name', help="the name to send stdin's data under, stdin by default")
    commands["send"].add_argument('files', nargs='*', metavar='FILE', help="a file to send, - for stdin; stdin is also sent when it is a pipe and no file is named")
    commands["receive"].add_argument('--name', help="the name for an XMODEM file, which carries none")
    commands["receive"].add_argument('--remote', metavar='NAME', help="the file to ask a Kermit server for, with -p kermit-get or kermit-reget")
    commands["receive"].add_argument('dest', nargs='?', metavar='DEST', help="the directory to receive into, the current one by default; - for stdout, which is also used when stdout is a pipe")
    commands["server"].add_argument('dir', nargs='?', metavar='DIR', help="the directory to serve, the current one by default; GET reads from it, SEND writes into it")
    args = parser.parse_args()
    command = commands[args.action]
    tostdout = False
    if args.transferlog and not os.path.isdir(os.path.dirname(os.path.abspath(args.transferlog))):
        command.error(f"--transfer-log: no directory for {args.transferlog}")
    if args.action == "send":
        files = args.files or (["-"] if not args.stdio and piped(0) else [])
        if not files:
            command.error("nothing to send: name a file, or pipe data into stdin")
        if "-" in files and args.stdio:
            command.error("with --stdio, stdin is the line and cannot also be sent")
        if files.count("-") > 1:
            command.error("stdin can be sent only once")
        if args.name is not None and "-" not in files:
            command.error("--name names stdin's data, which is not being sent")
        if args.protocol.startswith("xmodem") and len(files) > 1:
            command.error(f"{args.protocol} carries a single file")
        if args.prefixing is not None and not args.protocol.startswith("kermit"):
            command.error(f"--prefixing is for Kermit; {args.protocol} sends every byte raw")
        if args.window is not None and not args.protocol.startswith("kermit"):
            command.error(f"--window is for Kermit, not {args.protocol}")
        missing = [f for f in files if f != "-" and not os.path.isfile(f)]
        if missing:
            command.error(f"not a file: {', '.join(missing)}")
    elif args.action == "server":
        if args.dir is not None and not os.path.isdir(args.dir):
            command.error(f"not a directory: {args.dir}")
    else:
        if (args.remote is None) == (args.protocol in ("kermit-get", "kermit-reget")):
            command.error("--remote goes with -p kermit-get or kermit-reget, which need it")
        if args.window is not None and not args.protocol.startswith(("kermit", "auto")):
            command.error(f"--window is for Kermit, not {args.protocol}")
        if args.name is not None and args.protocol not in ("auto", "xmodem-1k", "xmodem-crc", "xmodem"):
            command.error(f"--name is for XMODEM, which carries no name; {args.protocol} sends its own")
        if args.dest == "-" and args.stdio:
            command.error("with --stdio, stdout is the line and cannot also carry the data")
        tostdout = args.dest == "-" or (args.dest is None and not args.stdio and piped(1))
        if tostdout and args.protocol == "kermit-reget":
            command.error("kermit-reget resumes a partial file, which stdout cannot hold")
        if not tostdout and args.dest is not None and not os.path.isdir(args.dest):
            command.error(f"not a directory: {args.dest}")
    with contextlib.redirect_stdout(sys.stderr): #these print their own errors, and stdout may be the line
        (bbsname, host, port, device, rate, ssh, flow) = (None, None, None, None, None, None, "none")
        if args.bbs:
            entry = bbsdb.find(bbsdb.load() or [], args.bbs)
            if not entry:
                command.error(f"no directory entry matching {args.bbs!r}; pybbsterm --list shows them")
            if entry["type"] == "tcp":
                (host, port) = (entry["address"], entry.get("port", 23))
            elif entry["type"] == "serial":
                (device, rate, flow) = (entry["address"], entry.get("port", 115200), checkflow(entry.get("flow", "none"), f"Entry {entry['name']!r}"))
            elif entry["type"] == "ssh":
                (host, ssh) = (entry["address"], entryssh(entry, args.sshauth, False))
            else:
                command.error(f"entry {entry['name']!r} uses transport {entry['type']!r}, which pybbsterm cannot speak")
            bbsname = entry["name"]
        if args.tcp:
            (host, port) = parsetcp(args.tcp)
        if args.serial:
            (device, rate, flow) = parseserial(args.serial)
        if args.ssh:
            (user, host, port) = parsessh(args.ssh)
            ssh = sshline(host, port, user, None, args.sshauth or "auto", False)
        if args.sshauth and not ssh:
            command.error("--ssh-auth applies to SSH connections")
        if flow == "xonxoff" and args.action != "server" and not args.protocol.startswith("kermit"):
            command.error(f"XON/XOFF flow control swallows the bytes 0x11 and 0x13, which {args.protocol} sends raw; use rtscts, or Kermit, which prefixes them")
    spooldir = None
    if args.action == "send" and "-" in files: #spooled, so the protocols get a size, and the name rides on the file's
        spooldir = tempfile.mkdtemp(prefix="pybbsterm-xfer.")
        spooled = os.path.join(spooldir, safename(args.name or "stdin"))
        with open(spooled, "wb") as fh:
            while chunk := os.read(0, 65536):
                fh.write(chunk)
        files = [spooled if f == "-" else f for f in files]
    if args.stdio:
        line = EndpointStdio()
    elif ssh:
        line = ssh
    elif host:
        line = EndpointTCP(host=host, port=port)
    else:
        from .endpointserial import EndpointSerial #only here, so the other lines work without pyserial
        line = EndpointSerial(device=device, rate=rate, flow=flow)
    report = Report(args.quiet, args.stdio and sameline(2, 1))
    sink = sys.stderr if args.verbose and not report.mute else open(os.devnull, "w")
    (stop, opening) = ([], [])
    def halt(why):
        def handler(signum, frame):
            stop.append(why)
            if opening: #a connect or an SSH handshake waits up to 20 s: end it at once
                raise Halted()
        return handler
    signal.signal(signal.SIGINT, halt("Cancelled by user"))
    signal.signal(signal.SIGTERM, halt("Terminated"))
    if tostdout and os.name != "nt":
        os.set_blocking(1, True) #an inherited O_NONBLOCK would make os.write fail instead of waiting
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    label = bbsname or host or (os.path.basename(device) if device else "stdio")
    source = "".join(c if c.isalnum() or c in "._-" else "_" for c in label)[:40] or "bbs"
    directory = None
    if args.action == "receive":
        directory = tempfile.mkdtemp(prefix="pybbsterm-xfer.") if tostdout else (args.dest or os.getcwd())
    records = []
    outbox = queue.Queue()
    def logger(record):
        records.append(record)
        fields = xferlog.filefields(record, line.describe(), bbsname)
        if tostdout or (spooldir and record["local"].startswith(spooldir)):
            fields["local"] = "-"
        try:
            xferlog.append(xferlog.line(fields), args.transferlog)
        except OSError as e:
            report.say(f"Could not write the transfer log: {e}", True)
        report.say(f"{record['status']}: {os.path.basename(record['local'])}, {record['bytes']} bytes")
        if tostdout and record["status"] == "Complete":
            outbox.put(record["local"])
        return
    def writer():
        #copies each complete file to stdout in turn, apart from the protocol loop, so a slow reader of stdout cannot stall the sender
        while (path := outbox.get()) is not None:
            try:
                with open(path, "rb") as fh:
                    while chunk := fh.read(65536):
                        writeall(1, chunk)
            except OSError: #the reader of stdout is gone, as with | head
                stop.append("Output closed")
                return
            os.remove(path)
        return
    if tostdout:
        copier = threading.Thread(target=writer)
        copier.start()
    inbox = queue.Queue()
    try:
        try:
            opening.append(True)
            line.open(inbox.put, lambda: inbox.put(None)) #inside the try, so the finally below closes the line, and puts a tty back, whatever happens
            opening.clear()
        except Halted:
            report.say(f"pybbsterm-xfer: {stop[0]}", True)
            return 130 if stop[0] == "Cancelled by user" else 143
        except OSError as e:
            report.say(f"pybbsterm-xfer: cannot open {host or device or 'stdio'}: {e}", True)
            return 1
        with contextlib.redirect_stdout(sink): #the protocols print diagnostics, which must not reach a stdout carrying the line or the data
            if args.action == "server":
                x = serve(line, inbox, stop, report, os.path.realpath(args.dir or os.getcwd()), stamp, source, logger, args.prefixing or "all", args.window)
            else:
                forceprotocol = None if args.protocol in ("auto", "xmodem-auto") else args.protocol #-p takes the protocols' own names, but for the automatic choices
                if args.action == "send":
                    cls = XferKermit if args.protocol.startswith("kermit") else XferXmodem
                    x = cls(action="send", paths=files, endpoint=line, forceprotocol=forceprotocol, logger=logger, prefixing=args.prefixing or "all", window=args.window)
                elif args.protocol.startswith("kermit"):
                    x = XferKermit(action="receive", endpoint=line, forceprotocol=forceprotocol, directory=directory, stamp=stamp, source=source, name=args.remote, flat=True, logger=logger, window=args.window)
                else:
                    x = XferXmodem(action="receive", endpoint=line, forceprotocol=forceprotocol, directory=directory, stamp=stamp, source=source, name=args.name, flat=True, logger=logger)
                drive(x, inbox, stop, report, line)
                if x.action == "receive" and x.handoff == "kermit" and not stop: #auto found a Kermit sender: carry on from its Send-Init, as Term does
                    leftover = x.leftover
                    x = XferKermit(action="receive", endpoint=line, directory=directory, stamp=stamp, source=source, flat=True, logger=logger, window=args.window)
                    x.processrecv(leftover)
                    drive(x, inbox, stop, report, line)
    finally:
        report.clear()
        line.close(drain=True)
        if tostdout:
            outbox.put(None)
            copier.join()
            shutil.rmtree(directory)
        if spooldir:
            shutil.rmtree(spooldir)
    if args.action == "server":
        ok = x.action == "serve" and x.handoff == "finish" and not stop
        if ok:
            report.say(x.status)
    else:
        ok = bool(records) and all(record["status"] == "Complete" for record in records) and x.status == "Complete" and not stop
    if not ok: #a refused or discarded file leaves the transfer itself Complete: its own status says what went wrong
        failed = next((record["status"] for record in records if record["status"] != "Complete"), None)
        report.say(f"pybbsterm-xfer: {stop[0] if stop else failed or x.status}", True)
    if stop and stop[0] in ("Cancelled by user", "Terminated"):
        return 130 if stop[0] == "Cancelled by user" else 143
    return 0 if ok else 1
if __name__ == "__main__":
    sys.exit(main())
