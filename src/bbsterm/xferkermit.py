import io
import os
import time
import glob
import shutil
import hashlib
from .crc import Crc
from .xferxmodem import safename, freename
SOH = 1
PRINTABLE = range(0x20, 0x7f)
PREFIXABLE = (*range(33, 63), *range(96, 127)) #the characters a prefix may be
COMMANDS = (b'I', b'S', b'R', b'J', b'G', b'C', b'K') #what a client opens a transaction with, always packet 0 with a type 1 check
crc16 = Crc(model="CRC-16/KERMIT")
#the control bytes each prefixing level prefixes, as C-Kermit's SET PREFIXING; every level prefixes NUL, SOH, LF, CR, XON and XOFF, with or without the 8th bit, and 255
ALL = frozenset((*range(32), 127, *range(128, 160), 255))
MINIMAL = frozenset((0, 1, 10, 13, 17, 19, 128, 129, 138, 141, 145, 147, 255))
PREFIXED = {"all": ALL, "cautious": MINIMAL | {3, 14, 15, 16, 27, 28, 29, 30, 127, 131}, "minimal": MINIMAL}
def tochar(x):
    return x+32
def unchar(c):
    return c-32
def chk1(data):
    s = sum(data)
    return (s+((s & 192) >> 6)) & 63
def check(data, kind):
    if kind == 1:
        return bytes([tochar(chk1(data))])
    if kind == 2:
        s = sum(data)
        return bytes([tochar((s >> 6) & 63), tochar(s & 63)])
    c = crc16.crc(data)
    return bytes([tochar((c >> 12) & 15), tochar((c >> 6) & 63), tochar(c & 63)])
def packet(ptype, seq, data=b'', kind=1):
    #short format while LEN fits one printable character, else the long format with its own header check
    n = len(data)+kind
    if n+2 <= 94:
        body = bytes([tochar(n+2), tochar(seq % 64)])+ptype+data
    else:
        head = bytes([tochar(0), tochar(seq % 64)])+ptype+bytes([tochar(n//95), tochar(n % 95)])
        body = head+bytes([tochar(chk1(head))])+data
    return bytes([SOH])+body+check(body, kind)
def sendinit(buf):
    #index of a complete, valid Send-Init in buf, or None; the whole packet is checked, so ANSI art holding SOH cannot pass
    start = 0
    while (i := buf.find(SOH, start)) >= 0:
        start = i+1
        if len(buf) < i+4 or not 35 <= buf[i+1] <= 126 or buf[i+2] != 32 or buf[i+3] != 83:
            continue
        end = i+2+unchar(buf[i+1])
        if len(buf) < end or any(b not in PRINTABLE for b in buf[i+1:end]):
            continue
        body = buf[i+1:end]
        if body[-1:] == check(body[:-1], 1) or (len(body) > 13 and body[10] == 53 and body[-3:] == check(body[:-3], 3)): #CHKT '5' is FORCE-3: CRC on the Send-Init too
            return i
    return None
def errorpacket(text):
    return packet(b'E', 0, text.encode())+b'\r'
def control(c):
    return f"^{chr(c ^ 64)}" if c < 32 or c == 127 else chr(c)
def initfields(data):
    #a Send-Init's fields as the peer sent them, (name, value) pairs, those it left out not shown
    out = []
    for (i, name) in enumerate(["MAXL", "TIME", "NPAD", "PADC", "EOL", "QCTL", "QBIN", "CHKT", "REPT"][:len(data)]):
        c = data[i]
        out.append((name, f"{unchar(c) if i < 3 else control(c ^ 64) if i == 3 else (control(unchar(c)) if 32 <= c < 160 else f'0x{c:02x}') if i == 4 else 'none' if c == 32 else chr(c)}"))
    if len(data) > 9:
        c = 9
        while unchar(data[c]) & 1 and c+1 < len(data): #continuation bytes carry nothing we know
            c += 1
        caps = unchar(data[9])
        out.append(("CAPAS", "+".join(name for (bit, name) in ((2, "long"), (4, "windows"), (8, "attributes"), (16, "resend")) if caps & bit) or "none"))
        rest = data[c+1:]
        if rest:
            out.append(("WINDO", str(unchar(rest[0]))))
        if len(rest) > 2:
            out.append(("MAXLX", str(unchar(rest[1])*95+unchar(rest[2]))))
        if len(rest) > 7 and unchar(rest[7]) & 32: #WHATAMI, valid
            out.append(("WHATAMI", "+".join(name for (bit, name) in ((1, "server"), (2, "binary"), (4, "converted-names"), (8, "streaming"), (16, "clear-channel")) if unchar(rest[7]) & bit)))
    return out
SERVERHELP = "\r\n".join(["pybbsterm-xfer, serving as a Kermit server:", "  GET, REGET    files from the current directory; * and ? match several", "  SEND, RESEND  files into the current directory", "  REMOTE DIR    list files", "  REMOTE CD     change directory, within the served one", "  REMOTE SPACE  free space", "  REMOTE HELP   this text", "  FINISH, BYE   stop the server", ""]).encode()
class XferKermit(object):
    maxl = 94 #the longest short packet we take
    maxlx = 9000 #our long-packet limit, under C-Kermit 9.0's 9024 edge
    windowsize = 31 #the window we advertise
    caps = 2 | 4 | 8 | 16 #CAPAS bits we advertise: 2 long packets, 4 windows, 8 attributes, 16 RESEND
    retrylimit = 10
    strictnames = {"kermit": "Kermit"}
    def __init__(self, **kwargs):
        if (not "action" in kwargs) or (not "endpoint" in kwargs):
            raise ValueError()
        self.action = kwargs["action"]
        if not self.action in ["send", "receive", "serve"]:
            raise ValueError()
        required = {"send": ("paths",), "receive": ("directory", "stamp", "source"), "serve": ("directory",)}[self.action]
        if not all(key in kwargs for key in required):
            raise ValueError()
        self.endpoint = kwargs["endpoint"]
        self.forceprotocol = kwargs.get("forceprotocol") #send: kermit, kermit-stream or kermit-resend; receive: None (auto), kermit, kermit-get or kermit-reget
        self.logger = kwargs.get("logger") #called with one dict per file, for the transfer log
        self.prefixing = kwargs.get("prefixing", "all") #which control bytes our data packets prefix
        if kwargs.get("window") is not None: #a smaller window, for a peer that offers more than it can hold; 0 turns windows off, 1 agrees to a window of one
            self.windowsize = max(1, kwargs["window"])
            if kwargs["window"] == 0:
                self.caps &= ~4
        self.errors = 0
        self.faults = dict(damaged=0, timeouts=0, naks=0, resent=0) #what the errors were: packets arriving damaged, timeouts, NAKs sent or received, packets we sent again
        self.leftover = b''
        self.done = False
        self.starttime = None #set once the Send-Init exchange is over, to keep rate honest
        self.endtime = None #set by finish, so a finished transfer's rate stays put
        self.inbuf = bytearray()
        self.junk = b'' #the last bytes the framer threw away, for the mismatch heuristics
        self.protocol = "Kermit"
        self.namedbydefault = False
        self.handoff = None
        self.filecount = None #Kermit announces no batch total
        self.notes = [] #lines on how the Send-Init exchange went, for the frontend to show
        self.peerinit = None #the peer's Send-Init or its ACK, as initfields gives it, for the log
        self.fileclock = None #when the current file's own exchange began, for its rate
        self.longest = 0 #the current file's longest data field, in characters on the line
        self.fileindex = 0
        self.size = None
        self.acked = 0
        self.path = ""
        self.destination = ""
        self.setparams()
        if self.action == "send":
            self.setupsend(kwargs["paths"], kwargs.get("text"))
        elif self.action == "receive":
            self.setupreceive(kwargs["directory"], kwargs["stamp"], kwargs["source"], kwargs.get("name"), kwargs.get("flat", False))
        else:
            self.setupserve(kwargs["directory"], kwargs.get("cwd", kwargs["directory"]), kwargs.get("repeat"))
        return
    def setparams(self):
        #the protocol manual's defaults, in force until the Send-Init exchange
        self.chk = 1 #Send-Inits and their ACKs use the single-character check unless FORCE-3
        self.force3 = False
        self.eol = b'\r' #what the peer wants after our packets
        self.pad = b''
        self.qctl = 35 #the peer's control prefix
        self.ebq = None #the 8th-bit prefix, once agreed
        self.rept = None #the peer's repeat prefix
        self.timeout = 10
        self.spsiz = 80 #the largest packet the peer takes
        self.window = 1
        self.longpackets = False
        self.attributes = False
        self.resendok = False
        self.streaming = False
        return
    def offerstream(self):
        #as with YMODEM-G, streaming is the sender's choice: ours offer it only when told to, and we always agree when receiving
        return self.action == "receive" or self.forceprotocol == "kermit-stream"
    def myparams(self, chkt, rept, ebq):
        out = bytearray([tochar(self.maxl), tochar(10), tochar(0), 64, tochar(13), 35]) #MAXL TIME NPAD PADC EOL QCTL
        out.append(ebq or 89) #'Y': we never need 8th-bit prefixing, but agree to it
        out.append(chkt)
        out.append(rept or 32)
        out.append(tochar(self.caps))
        out.append(tochar(self.windowsize if self.caps & 4 else 1))
        out += bytes([tochar(self.maxlx//95), tochar(self.maxlx % 95)])
        out += b'0___' #no checkpoints
        out.append(tochar(32 | 2 | (8 if self.offerstream() else 0))) #WHATAMI: valid, binary, streaming
        out += bytes([tochar(2)])+b'U1'
        return bytes(out)
    def takeparams(self, data, reply):
        #the peer's Send-Init (receiving) or its answer to ours (sending, reply=True)
        def field(i):
            return data[i] if i < len(data) else 32
        x = unchar(field(0))
        self.spsiz = x if x >= 10 else 80
        x = unchar(field(1))
        self.timeout = max(x, 2) if x > 0 else 10
        npad = max(unchar(field(2)), 0)
        self.pad = bytes([field(3) ^ 64]) * npad
        eol = unchar(field(4))
        self.eol = bytes([eol]) if 0 < eol < 32 else b'\r'
        self.qctl = field(5) if field(5) in PREFIXABLE else 35
        qbin = field(6)
        self.ebq = qbin if qbin in PREFIXABLE and qbin != self.qctl else None #a prefix character is a request, or an agreement to ours
        chkt = field(7)
        kind = {49: 1, 50: 2, 51: 3, 53: 3}.get(chkt, 1)
        rept = field(8)
        if reply:
            self.rept = 126 if rept == 126 else None #repeat counts only if the receiver echoed our tilde
        else:
            self.rept = rept if rept in PREFIXABLE and rept not in (self.qctl, self.ebq) else None
        c = 9
        theircaps = unchar(field(c))
        while unchar(field(c)) & 1 and c < len(data): #continuation bytes carry nothing we know
            c += 1
        both = theircaps & self.caps
        self.attributes = bool(both & 8)
        self.resendok = bool(both & 16)
        self.longpackets = bool(both & 2)
        if both & 4:
            self.window = max(1, min(unchar(field(c+1)), self.windowsize))
        if self.longpackets:
            x = unchar(field(c+2))*95+unchar(field(c+3))
            if x > 94:
                self.spsiz = min(x-2, self.maxlx) #C-Kermit 11's safety margin against 9.0's edge cases
        whatami = unchar(field(c+8))
        self.streaming = bool(whatami & 32 and whatami & 8 and self.offerstream())
        return (chkt, kind, rept, qbin)
    def frame(self, ptype, seq, data=b'', kind=None):
        return self.pad+packet(ptype, seq, data, self.chk if kind is None else kind)+self.eol
    def decode(self, field):
        out = bytearray()
        i = 0
        n = len(field)
        while i < n:
            c = field[i]
            i += 1
            count = 1
            if c == self.rept and i+1 < n:
                count = unchar(field[i])
                c = field[i+1]
                i += 2
            high = 0
            if c == self.ebq and i < n:
                high = 128
                c = field[i]
                i += 1
            if c == self.qctl and i < n:
                c = field[i]
                i += 1
                if 64 <= c & 127 < 96 or c & 127 == 63: #a prefixed control character; a prefixed prefix stays as it is
                    c ^= 64
            out += bytes([c | high]) * count
        return bytes(out)
    def encode(self, buf, limit):
        #prefix buf's bytes until limit characters are used; returns (characters, bytes consumed)
        out = bytearray()
        i = 0
        n = len(buf)
        while i < n:
            c = buf[i]
            run = 1
            if self.rept:
                while run < 94 and i+run < n and buf[i+run] == c:
                    run += 1
                if run < 4:
                    run = 1
            a = c & 127
            piece = bytearray()
            if run > 1:
                piece += bytes([self.rept, tochar(run)])
            if self.ebq and c & 128:
                piece.append(self.ebq)
                c = a
            if c in PREFIXED[self.prefixing]:
                piece += bytes([35, c ^ 64])
            elif a == 35 or a == self.ebq or a == self.rept:
                piece += bytes([35, c])
            else:
                piece.append(c)
            if len(out)+len(piece) > limit:
                break
            out += piece
            i += run
        return (bytes(out), i)
    def processrecv(self, recv):
        self.inbuf += recv
        self.scan()
        return self.done
    def scan(self):
        while not self.done:
            i = self.inbuf.find(SOH)
            if i < 0:
                self.discard(len(self.inbuf))
                return
            if i:
                self.discard(i)
            if len(self.inbuf) < 2:
                return
            length = self.inbuf[1]
            if length == 32: #long format: the extended header carries its own check
                if len(self.inbuf) < 7:
                    return
                head = bytes(self.inbuf[1:6])
                if self.inbuf[6] != tochar(chk1(head)):
                    self.badpacket()
                    continue
                end = 7+unchar(head[3])*95+unchar(head[4])
            elif 35 <= length <= 126:
                end = 2+unchar(length)
            else: #not a packet start
                self.discard(1)
                continue
            j = self.inbuf.find(SOH, 1, end)
            if j > 0: #a new packet begins before this one is complete
                self.badpacket(j)
                continue
            if len(self.inbuf) < end:
                return
            body = bytes(self.inbuf[1:end])
            (ptype, seq) = (body[2:3], unchar(body[1]))
            kind = self.checkkind(ptype, body)
            if kind is None:
                self.badpacket()
                continue
            data = body[3:-kind] if length != 32 else body[6:-kind]
            del self.inbuf[:end]
            self.received(seq, ptype, data)
            if self.done: #what follows the last packet belongs to the terminal again, less that packet's terminator, CR or CR LF after any NUL padding; the board's own blank lines stay
                tail = bytes(self.inbuf).lstrip(b'\x00')
                self.leftover = (tail[2:] if tail[:2] == b'\r\n' else tail[1:] if tail[:1] == b'\r' else tail) if self.status == "Complete" else b''
                self.inbuf.clear()
        return
    def checkkind(self, ptype, body):
        #the check type a packet carries: Send-Inits always use type 1 unless the sender forces 3 with CHKT '5'
        kinds = [self.chk]
        if ptype == b'S':
            kinds = [1, 3]
        elif ptype == b'Y' and self.action == "send" and self.state == "sinit":
            kinds = [1]
        elif ptype in COMMANDS and self.action == "send" and self.state == "sbreak": #a client's next command: our B reached it
            kinds = [1]
        elif ptype == b'B' and self.action == "serve" and self.repeat: #the last receive's B again, in that transaction's check type
            kinds = [self.repeat[2]]
        for kind in kinds:
            if body[-kind:] == check(body[:-kind], kind):
                if ptype == b'S' and kind == 3:
                    if body[10:11] != b'5':
                        return None
                    self.force3 = True
                return kind
        return None
    def discard(self, n):
        piece = bytes(self.inbuf[:n])
        junk = self.junk+piece
        self.junk = junk[-64:]
        del self.inbuf[:n]
        if self.action == "receive":
            self.junkreceived(junk)
        elif self.state == "sinit" and n == 1 and piece in (b'C', b'G', b'\x15'): #an X/YMODEM receiver asking, every few seconds
            self.junkruns += 1
            if self.junkruns >= 2:
                self.cancel("Receiver asked for X/YMODEM, but Kermit was chosen")
        elif self.state == "sbreak" and piece.strip(b'\r\n\x00\x11\x13'): #board text where only the last ACK belongs: the receiver is done
            self.finish("Complete", piece+bytes(self.inbuf))
            self.inbuf.clear()
        return
    def badpacket(self, skip=1):
        self.discard(skip)
        self.faults["damaged"] += 1
        if self.action == "receive" and self.state != "rinit" and not self.streaming:
            self.nak(self.wanted())
            return
        self.errors += 1
        if self.action == "send" and self.table and not self.streaming: #a damaged answer, perhaps the ACK we wait for: resend as after a repeated previous ACK
            self.table[next(iter(self.table))]["suspect"] = True
        if self.streaming and self.action == "receive": #streamed data cannot come again; a sender drops a bad answer as it drops stale ones, such as a Send-Init's second ACK
            self.cancel(f"Bad packet in the {self.protocol} stream")
        return
    def received(self, seq, ptype, data):
        self.lastrecv = time.monotonic()
        if ptype == b'D':
            self.longest = max(self.longest, len(data))
        if ptype == b'E':
            self.finish(f"Error from {dict(send='receiver', receive='sender', serve='client')[self.action]}: {self.decode(data).decode('ascii', 'replace')}")
            return
        if self.action == "receive":
            try:
                self.receivepacket(seq, ptype, data)
            except OSError as e: #saving the file: a full disk, or its directory or permissions changed under us
                self.cancel(f"Cannot save {os.path.basename(self.final)}: {e.strerror or e}")
        elif self.action == "serve":
            self.servepacket(seq, ptype, data)
        else:
            self.sendpacket(seq, ptype, data)
        return
    def setupreceive(self, directory, stamp, source, name, flat):
        self.directory = directory
        self.source = source
        self.flat = flat
        self.monthdir = os.path.join(directory, stamp[:6])
        self.sessiondir = os.path.join(self.monthdir, f"{stamp}_{source}")
        if flat: #everything straight into directory, as the transfer tool wants
            self.monthdir = self.sessiondir = directory
        self.destination = self.sessiondir
        self.remotename = name
        self.file = None
        self.remote = None
        self.filesize = None
        self.filemtime = None
        self.fileacked = 0
        self.table = {} #data packets received ahead of the one we write next
        self.naked = set()
        self.expected = 0
        self.retries = 0
        self.requests = 0
        self.lastack = b''
        self.lastrecv = time.monotonic()
        self.state = "rinit"
        self.status = "Waiting for sender"
        if self.forceprotocol in ("kermit-get", "kermit-reget"):
            self.sendrequest()
        elif self.forceprotocol == "kermit":
            self.deadline = time.monotonic()+1 #the first NAK after a quiet second: one sent while a Send-Init waits brings a repeat, and a second ACK ends G-Kermit's stream
        else:
            self.deadline = time.monotonic()+self.timeout #auto: the Send-Init is already in hand, or on its way
        return
    def sendrequest(self):
        #strict: NAK(0) asks the sender to begin; GET and REGET ask a server for the file
        self.requests += 1
        if self.forceprotocol in ("kermit-get", "kermit-reget"):
            self.status = f"Asking the server for {self.remotename}"
            self.endpoint.write(self.frame(b'J' if self.forceprotocol == "kermit-reget" else b'R', 0, self.encode(self.remotename.encode(), 90)[0], 1))
        else:
            self.endpoint.write(self.frame(b'N', 0, b'', 1))
        self.deadline = time.monotonic()+5
        return
    def junkreceived(self, junk):
        if self.state != "rinit":
            return
        if b"**\x18B0" in junk: #a ZMODEM sender's autostart header
            self.cancel("Sender is using ZMODEM, which pybbsterm does not support")
        elif any(start in junk for start in (b'\x01\x01\xfe', b'\x01\x00\xff', b'\x02\x01\xfe', b'\x02\x00\xff')): #X/YMODEM's first block
            self.cancel(f"Sender started X/YMODEM, but {self.strictnames.get(self.forceprotocol, 'Kermit')} only was chosen")
        return
    def receivepacket(self, seq, ptype, data):
        if ptype == b'S':
            self.startreceive(seq, data)
            return
        if self.state == "rinit":
            return
        if seq == (self.expected-1) % 64 and ptype != b'D': #a repeat of what we just acknowledged: our ACK was lost
            if not self.streaming:
                self.endpoint.write(self.lastack)
            return
        if ptype == b'D':
            if self.state in ("rattr", "rdata"):
                self.receivedata(seq, data)
            elif (seq-self.expected) % 64 >= 64-self.window and not self.streaming: #the last file's data again: our ACK was lost
                self.ack(seq)
            return
        if seq != self.expected % 64:
            return
        if (ptype in (b'A', b'Z') and self.file is None) or (ptype in (b'F', b'B') and self.file is not None):
            self.cancel(f"{ptype.decode()} packet out of turn")
            return
        if ptype == b'F':
            self.receivefile(data)
        elif ptype == b'A':
            self.receiveattributes(data)
        elif ptype == b'Z':
            self.receiveeof(data)
        elif ptype == b'B':
            self.ack(seq)
            self.finish("Complete")
        return
    def startreceive(self, seq, data):
        if self.state != "rinit": #a repeated Send-Init: our ACK was lost, unless it follows within a second, answering our NAK
            if self.expected == 1 and time.monotonic()-self.initacked > 1:
                self.endpoint.write(self.lastack)
            return
        (chkt, kind, rept, qbin) = self.takeparams(data, False)
        if self.force3:
            (chkt, kind) = (53, 3)
        elif chkt not in (49, 50, 51):
            (chkt, kind) = (49, 1)
        self.lastack = self.frame(b'Y', 0, self.myparams(chkt, self.rept, self.ebq), 3 if self.force3 else 1)
        self.endpoint.write(self.lastack)
        self.initacked = time.monotonic()
        self.chk = kind
        self.negotiated(data, "Send-Init")
        self.starttime = time.monotonic()
        self.expected = 1
        self.state = "rfile"
        self.status = "Receiving, "+self.describe()
        self.deadline = time.monotonic()+self.timeout
        self.retries = 0
        return
    def describe(self):
        parts = []
        if self.streaming:
            parts.append("streaming")
        elif self.window > 1:
            parts.append(f"window {self.window}")
        parts.append("long packets" if self.longpackets else "short packets")
        parts.append({1: "6-bit checksum", 2: "12-bit checksum", 3: "CRC-16"}[self.chk])
        if self.ebq: #half of binary data's bytes cost one more character
            parts.append("8th-bit prefixing")
        if self.rept:
            parts.append("repeat counts")
        if self.prefixing != "all":
            parts.append(f"{self.prefixing} prefixing")
        return ", ".join(parts)
    def negotiated(self, data, what):
        #what the peer offered and what was agreed
        parts = ["long packets" if self.longpackets else "short packets"] if self.action == "receive" else [f"packets up to {self.spsiz}"]
        parts += [{1: "6-bit checksum", 2: "12-bit checksum", 3: "CRC-16"}[self.chk], f"window {self.window}"]
        parts += [label for (on, label) in ((self.rept, f"repeat counts with {chr(self.rept or 32)}"), (self.ebq, f"8th-bit prefixing with {chr(self.ebq or 32)}"), (self.attributes, "attributes"), (self.resendok, "RESEND"), (self.streaming, "streaming")) if on]
        self.peerinit = initfields(data)
        self.notes += [f"Kermit peer's {what}: {' '.join(f'{name}={value}' for (name, value) in self.peerinit)}", f"Kermit agreed: {', '.join(parts)}"]
        return
    def receivefile(self, data):
        remote = self.decode(data)
        if not self.openfile(remote, self.sessiondir, safename(remote)):
            return
        self.ack(self.expected, self.encode(os.fsencode(os.path.basename(self.final)), 90)[0])
        self.expected += 1
        self.state = "rattr"
        return
    def receiveattributes(self, data):
        i = 0
        offered = False
        while i+1 < len(data):
            (code, n) = (data[i], unchar(data[i+1]))
            if n < 0:
                break
            value = data[i+2:i+2+n]
            i += 2+n
            if code == 49 and value.isdigit(): #'1': length in bytes
                self.filesize = self.size = int(value)
            elif code == 33 and value.isdigit() and self.filesize is None: #'!': length in K, a fallback
                self.filesize = self.size = int(value)*1024
            elif code == 35: #'#': creation date
                self.filemtime = self.parsedate(value)
            elif code == 34: #'"': the file type, A for text; only logged, the file saved as sent, since MS-Kermit labels binaries text by default
                self.filetype = "text" if value[:1] == b'A' else "binary"
            elif code == 43 and value[:1] == b'R': #'+R': the sender offers to resume our partial file
                offered = True
        self.ack(self.expected, self.findpartial() if offered else b'')
        self.expected += 1
        return
    def findpartial(self):
        #the newest .part of this name from an earlier session with the same board; the answer carries its length
        if not self.fileacked: #once per file: a second +R gets the same answer, not another partial
            if self.flat: #one directory: the earlier .part has the name freename steered this file away from, or a numbered one of its own
                (stem, ext) = os.path.splitext(safename(self.remote))
                parts = [os.path.join(self.directory, stem+ext+".part")]+glob.glob(os.path.join(glob.escape(self.directory), glob.escape(stem)+"-[0-9]*"+glob.escape(ext)+".part"))
            else:
                parts = glob.glob(os.path.join(glob.escape(self.directory), "[0-9]"*6, f"*_{self.source}", glob.escape(os.path.basename(self.part))))
            parts = [p for p in parts if p != self.part and os.path.exists(p) and 0 < os.path.getsize(p) and (self.filesize is None or os.path.getsize(p) < self.filesize)] #one as big as the file cannot be a part of it
            if not parts:
                return b''
            part = max(parts, key=os.path.getmtime)
            self.file.close()
            os.remove(self.part)
            if not os.listdir(self.sessiondir): #nothing else landed here: leave no empty directory behind
                os.rmdir(self.sessiondir)
            self.file = open(part, "ab")
            (self.part, self.final, self.destination) = (part, part[:-5], os.path.dirname(part))
            self.path = self.final
            with open(part, "rb") as fh:
                while chunk := fh.read(65536):
                    self.sha.update(chunk)
            self.fileacked = self.acked = os.path.getsize(part)
        digits = str(self.fileacked).encode()
        return b'1'+bytes([tochar(len(digits))])+digits
    def parsedate(self, value):
        text = value.decode("ascii", "replace")
        for fmt in ("%Y%m%d %H:%M:%S", "%Y%m%d %H:%M", "%Y%m%d", "%y%m%d %H:%M:%S", "%y%m%d %H:%M", "%y%m%d"):
            try:
                return int(time.mktime(time.strptime(text, fmt)))
            except ValueError:
                pass
        return None
    def wanted(self):
        #the most desired packet: the lowest one missing from the window
        return self.expected % 64
    def receivedata(self, seq, data):
        pos = (seq-self.expected) % 64
        if pos == 0:
            self.writedata(self.decode(data))
            self.expected += 1
            self.naked.discard(seq)
            while self.expected % 64 in self.table:
                self.writedata(self.table.pop(self.expected % 64))
                self.naked.discard(self.expected % 64)
                self.expected += 1
            if not self.streaming:
                self.ack(seq)
            else:
                self.deadline = time.monotonic()+self.timeout
            self.state = "rdata"
        elif pos < self.window: #ahead of a lost packet: keep it, and ask for the first one still missing
            if self.streaming:
                self.cancel(f"Packet {seq} out of sequence in the {self.protocol} stream")
                return
            self.table[seq] = self.decode(data)
            self.ack(seq)
            for missing in range(self.expected % 64, self.expected % 64+pos):
                if missing % 64 not in self.table and missing % 64 not in self.naked:
                    self.nak(missing % 64)
                    break
        elif pos >= 64-self.window and not self.streaming: #the previous window: our ACK was lost
            self.ack(seq)
        return
    def receiveeof(self, data):
        if self.table: #a lost packet never came, so nothing can be written in order
            self.nak(self.wanted())
            return
        if data[:1] == b'D':
            self.discardfile()
        else:
            self.completefile()
        if self.done:
            return
        self.ack(self.expected)
        self.expected += 1
        self.state = "rfile"
        self.status = "Waiting for the next file"
        return
    def openfile(self, remote, directory, name):
        try:
            os.makedirs(directory, exist_ok=True)
            final = freename(directory, name)
            self.file = open(final+".part", "xb")
        except OSError as e:
            self.cancel(f"Cannot create a file in {directory}: {e.strerror}")
            return False
        (self.remote, self.final, self.part, self.path, self.destination) = (remote, final, final+".part", final, directory)
        (self.filesize, self.filemtime, self.fileacked, self.filestart) = (None, None, 0, time.time())
        (self.fileclock, self.longest) = (time.monotonic(), 0)
        (self.size, self.acked) = (None, 0)
        self.filetype = None #the sender's label, from its attributes
        self.sha = hashlib.sha256()
        self.starttime = time.monotonic() #progress, rate and ETA are the current file's
        self.status = "Receiving, "+self.describe()
        return True
    def writedata(self, data):
        self.file.write(data)
        self.sha.update(data)
        self.fileacked += len(data)
        self.acked = self.fileacked
        return
    def completefile(self):
        self.file.close()
        if self.filemtime:
            os.utime(self.part, (self.filemtime, self.filemtime))
        if os.path.exists(self.final): #taken while we were receiving
            self.final = freename(os.path.dirname(self.final), os.path.basename(self.final))
        os.rename(self.part, self.final)
        self.file = None #only now: a cancel for a failed rename still logs the .part
        self.path = self.final
        self.logfile("Complete")
        self.fileindex += 1
        return
    def discardfile(self):
        self.file.close()
        self.file = None
        self.logfile("Discarded by sender")
        self.fileindex += 1
        return
    def ack(self, seq, data=b''):
        self.lastack = self.frame(b'Y', seq, data)
        self.endpoint.write(self.lastack)
        self.retries = 0
        self.deadline = time.monotonic()+self.timeout
        return
    def nak(self, seq):
        self.errors += 1
        self.faults["naks"] += 1
        self.retries += 1
        if self.retries > self.retrylimit:
            self.cancel("Too many errors")
            return
        self.naked.add(seq)
        self.endpoint.write(self.frame(b'N', seq))
        self.deadline = time.monotonic()+self.timeout
        return
    def tick(self):
        if self.done:
            return True
        if self.action == "serve": #command wait never times out, and sends no NAKs: clients resend their commands
            return False
        if self.action == "send":
            return self.sendtick()
        now = time.monotonic()
        if self.streaming:
            if now-self.lastrecv > 60: #a stream has no retransmissions: silence means the sender is gone
                self.cancel("Sender stopped mid-stream")
            return self.done
        if now < self.deadline:
            return False
        if self.state == "rinit":
            if self.forceprotocol is None:
                self.cancel("Sender stopped responding")
            elif self.requests >= 20:
                self.finish(f"No sender answered the Kermit {'requests' if self.forceprotocol != 'kermit' else 'NAKs'}")
            else:
                self.sendrequest()
            return self.done
        self.errors += 1
        self.faults["timeouts"] += 1
        self.faults["naks"] += 1
        self.retries += 1
        if self.retries > self.retrylimit:
            self.cancel("Sender stopped responding")
        else:
            self.naked.add(self.wanted())
            self.endpoint.write(self.frame(b'N', self.wanted()))
            self.deadline = now+self.timeout
        return self.done
    def logfile(self, status):
        if not self.logger:
            return
        if self.action == "send":
            (remote, local, sha) = (os.fsencode(os.path.basename(self.path)), self.path, self.sha.hexdigest() if status == "Complete" else None)
        else:
            (remote, local, sha) = (self.remote, self.final if status == "Complete" else self.part, self.sha.hexdigest())
        self.logger(dict(start=self.filestart, end=time.time(), direction=self.action, protocol=self.protocol, file=self.fileindex+1, files=self.filecount, status=status, remote=remote, local=local, bytes=self.fileacked, announced=self.filesize, sha256=sha, errors=self.errors, details=self.logdetails()))
        return
    def logdetails(self):
        #the errors by kind, our settings, the file's own rate, what the Send-Init exchange agreed and what the peer offered, for troubleshooting from the log
        elapsed = time.monotonic()-self.fileclock if self.fileclock else 0
        out = {kind: count or None for (kind, count) in self.faults.items()}
        out.update(mode=self.forceprotocol or "auto", type="binary" if self.action == "send" else self.filetype, prefixing=self.prefixing if self.action == "send" else None, cps=int(self.fileacked/elapsed) if elapsed > 0 else None)
        if self.peerinit is not None:
            agreed = [f"window:{self.window}", "check:"+{1: "sum6", 2: "sum12", 3: "crc16"}[self.chk]]+([f"maxpacket:{self.spsiz}"] if self.action == "send" else [])
            agreed += [label for (on, label) in ((self.rept, f"repeat:{chr(self.rept or 32)}"), (self.ebq, f"8thbit:{chr(self.ebq or 32)}"), (self.attributes, "attributes"), (self.resendok, "resend"), (self.streaming, "streaming")) if on]
            out.update(agreed=",".join(agreed), longest=self.longest or None, peerinit=",".join(f"{name}:{value}" for (name, value) in self.peerinit))
        return out
    def cancel(self, status="Cancelled by user"):
        if not self.done:
            self.endpoint.write(self.frame(b'E', (self.seq if self.action == "send" else self.expected) % 64, self.encode(status.encode(), 90)[0]))
        self.finish(status)
        return
    def finish(self, status, leftover=b''):
        if self.action == "send":
            if status != "Complete" and self.fileindex < self.filecount:
                self.logfile(status)
            if self.fh:
                self.fh.close()
        elif self.file: #keep the partial file as .part
            self.file.close()
            self.file = None
            self.logfile(status)
        self.done = True
        self.endtime = time.monotonic()
        self.status = status
        self.leftover = leftover
        return
    def setupsend(self, paths, text=None):
        self.resend = self.forceprotocol == "kermit-resend"
        self.screen = text is not None #a server's text reply, (header, bytes), goes under an X header to the client's screen
        self.files = [(text[0], io.BytesIO(text[1]), len(text[1]), None)] if self.screen else []
        for path in paths:
            st = os.stat(path)
            self.files.append((path, None, st.st_size, int(st.st_mtime))) #each opened in its turn, so a large batch never runs out of descriptors
        self.filecount = len(self.files)
        (self.path, self.fh, self.filesize, self.filemtime) = self.files[0]
        self.fh = self.fh or open(self.path, "rb")
        self.size = sum(size for (path, fh, size, mtime) in self.files)
        self.donebytes = 0
        self.fileacked = 0
        self.filestart = time.time()
        self.sha = hashlib.sha256()
        self.seq = 0
        self.table = {} #packets awaiting their ACK, oldest first
        self.rtt = 0 #the time from sending to ACK of the last packet acknowledged without a resend
        self.attempts = 0
        self.junkruns = 0
        self.interrupt = None
        self.lastrecv = time.monotonic()
        self.state = "sinit"
        self.status = "Waiting for receiver"
        self.sendinit()
        return
    def put(self, ptype, data=b'', kind=None, size=0):
        seq = self.seq % 64
        if ptype == b'D':
            self.longest = max(self.longest, len(data))
        buf = self.frame(ptype, seq, data, kind)
        if self.streaming and ptype == b'D': #nothing will acknowledge it: count it now
            self.fileacked = min(self.fileacked+size, self.filesize)
            self.acked = self.donebytes+self.fileacked
        else:
            self.table[seq] = dict(buf=buf, sent=time.monotonic(), retries=0, size=size, ptype=ptype, count=self.seq, suspect=False, resent=False)
        self.endpoint.write(buf)
        self.seq += 1
        return seq
    def resendpacket(self, seq):
        entry = self.table[seq]
        self.errors += 1
        self.faults["resent"] += 1
        entry["retries"] += 1
        if entry["retries"] > max(self.retrylimit, self.window+1):
            if self.state == "sinit":
                self.finish("No receiver answered the Send-Init")
            elif self.state == "seof":
                self.finish("End of file not acknowledged")
            else:
                self.cancel("Too many retries")
            return
        entry["sent"] = time.monotonic()
        entry["suspect"] = False
        entry["resent"] = True
        self.endpoint.write(entry["buf"])
        return
    def sendinit(self):
        self.put(b'S', self.myparams(51, 126, None), 1) #propose CRC-16 and tilde repeat counts
        return
    def sendpacket(self, seq, ptype, data):
        if self.state == "sbreak" and seq == 0 and ptype in COMMANDS: #the client got our B, whose ACK was lost, and sent its next command: hand that on
            self.inbuf[:0] = packet(ptype, seq, data, 3 if ptype == b'S' and self.force3 else 1)
            self.finish("Complete")
            return
        if ptype == b'N':
            self.faults["naks"] += 1
            if seq in self.table:
                if self.state != "sdata" or not self.table[seq]["resent"] or time.monotonic()-self.table[seq]["sent"] > 1: #the first NAK resends at once; a receiver with a full window NAKs on every arrival, so later ones resend once a second
                    self.resendpacket(seq)
            elif self.state == "sdata" and self.window == 1 and self.table and seq == (next(iter(self.table))+1) % 64: #NAK for the next packet: the ACK for this one was lost
                self.acknowledged(next(iter(self.table)), b'')
            return
        if ptype != b'Y':
            return
        if seq not in self.table:
            if self.streaming:
                return
            oldest = next(iter(self.table), None)
            if self.window == 1 and oldest is not None and seq == (oldest-1) % 64: #the previous packet acknowledged again: a duplicate, or G-Kermit's answer to a damaged packet, as it never NAKs
                self.table[oldest]["suspect"] = True
            return
        self.acknowledged(seq, data)
        return
    def acknowledged(self, seq, data):
        entry = self.table.pop(seq)
        since = time.monotonic()-entry["sent"]
        if not entry["resent"]: #a resent packet's ACK may answer either copy, so only the others time the round trip
            self.rtt = since
        elif since >= self.rtt/2: #the resend's own ACK, not the first copy's coming late: what went out before it and is still unacknowledged was lost too, or thrown away by a go-back-N receiver such as E-Kermit
            for other in [s for (s, o) in self.table.items() if o["sent"] < entry["sent"]]:
                self.resendpacket(other)
                if self.done:
                    return
        ptype = entry["ptype"]
        for other in self.table.values(): #the receiver is alive: only unanswered resends count
            other["retries"] = 0
        if ptype == b'S':
            (chkt, kind, rept, qbin) = self.takeparams(data, True)
            self.chk = 3 if chkt == 51 else 1 #only an echo of our CRC-16 proposal agrees to it; any other answer means the 1-character checksum
            self.negotiated(data, "Send-Init ACK")
            self.starttime = time.monotonic()
            if self.resend and not (self.attributes and self.resendok):
                self.cancel("Receiver cannot resume (no RESEND)")
                return
            self.sendfile()
        elif ptype in (b'F', b'X'):
            if self.attributes and not self.screen:
                self.sendattributes()
            else:
                self.startdata()
        elif ptype == b'A':
            self.attributesacked(data)
        elif ptype == b'D':
            self.fileacked = min(self.fileacked+entry["size"], self.filesize)
            self.acked = self.donebytes+self.fileacked
            if data[:1] in (b'X', b'Z') and self.interrupt is None: #the receiver's user wants this file, or the whole batch, stopped
                self.interrupt = data[:1]
                self.table.clear()
                self.seof(b'D')
            else:
                self.fill()
        elif ptype == b'Z':
            self.fileended()
        elif ptype == b'B':
            self.finish("Complete")
        return
    def sendfile(self):
        self.status = "Sending, "+self.describe()
        (self.fileclock, self.longest) = (time.monotonic(), 0)
        self.put(b'X' if self.screen else b'F', self.encode(os.fsencode(os.path.basename(self.path)), min(self.spsiz, 94)-2-self.chk)[0])
        self.state = "sfile"
        return
    def sendattributes(self):
        #type, date and length as C-Kermit lays them out; all in one packet, as RESEND must know the type
        self.state = "sattr"
        items = [(b'"', b'B8'), (b'#', time.strftime("%Y%m%d %H:%M:%S", time.localtime(self.filemtime)).encode()), (b'1', str(self.filesize).encode())]
        if self.resend:
            items.append((b'+', b'R'))
        self.put(b'A', b''.join(code+bytes([tochar(len(value))])+value for (code, value) in items))
        return
    def attributesacked(self, data):
        if data[:1] == b'N': #refused; the codes name the attributes it objected to
            reasons = {33: "size", 49: "size", 35: "date", 63: "name", 43: "disposition", 34: "type"}
            self.interrupt = "Refused by receiver ("+", ".join(reasons.get(c, chr(c)) for c in data[1:])+")"
            self.seof(b'D')
            return
        value = data[2:2+unchar(data[1])] if data[:1] == b'1' and len(data) > 2 else b''
        if value.isdigit(): #the receiver's partial file: carry on after it
            offset = min(int(value), self.filesize)
            left = offset
            while left and (chunk := self.fh.read(min(left, 65536))): #the hash logged covers the whole file, read a piece at a time
                self.sha.update(chunk)
                left -= len(chunk)
            self.fileacked = offset
            self.acked = self.donebytes+offset
        self.startdata()
        return
    def startdata(self):
        self.state = "sdata"
        self.eof = False
        self.pending = b''
        self.fill()
        return
    def budget(self):
        #characters of data a packet may carry: short packets keep LEN under 95, long ones carry three more header bytes
        if self.longpackets and self.spsiz > 94:
            return self.spsiz-5-self.chk
        return min(self.spsiz, 94)-2-self.chk
    def fill(self):
        #send what the window and the link take now, for as long as a tick lasts, so a stream carries straight on into the next; later ACKs and ticks send the rest
        end = time.monotonic()+0.25
        while self.state == "sdata" and (self.streaming or self.inwindow()) and time.monotonic() < end and self.endpoint.writable():
            if len(self.pending) < 2*self.budget() and not self.eof:
                more = self.fh.read(16384)
                self.sha.update(more)
                self.pending += more
                self.eof = not more
            if not self.pending:
                if not any(entry["ptype"] == b'D' for entry in self.table.values()): #every data packet acknowledged: end the file
                    self.seof()
                return
            (chars, consumed) = self.encode(self.pending, self.budget())
            self.pending = self.pending[consumed:]
            self.put(b'D', chars, size=consumed)
        return
    def inwindow(self):
        #the window starts at the oldest unacknowledged packet: running further could leave a lost ACK beyond the receiver's re-ACK of its previous window
        return not self.table or self.seq-next(iter(self.table.values()))["count"] < self.window
    def seof(self, data=b''):
        self.state = "seof"
        self.put(b'Z', data)
        return
    def fileended(self):
        self.fh.close()
        if self.interrupt is None:
            self.fileacked = self.filesize
        self.logfile("Complete" if self.interrupt is None else ("Discarded by receiver" if self.interrupt in (b'X', b'Z') else self.interrupt))
        self.donebytes += self.filesize
        self.fileacked = 0
        self.acked = self.donebytes
        self.fileindex += 1
        if self.fileindex < self.filecount and self.interrupt != b'Z':
            (self.path, self.fh, self.filesize, self.filemtime) = self.files[self.fileindex]
            self.filestart = time.time()
            self.sha = hashlib.sha256()
            self.interrupt = None
            try:
                self.fh = open(self.path, "rb")
            except OSError as e:
                self.cancel(f"Cannot open {os.path.basename(self.path)}: {e.strerror}")
                return
            self.sendfile()
        else:
            self.status = "Ending batch"
            self.state = "sbreak"
            self.put(b'B')
        return
    def sendtick(self):
        now = time.monotonic()
        if self.streaming: #no retransmissions on a stream: silence means the receiver is gone
            if self.table and now-self.lastrecv > 60:
                self.cancel("Receiver stopped mid-stream")
        elif self.table:
            oldest = next(iter(self.table))
            entry = self.table[oldest]
            late = now-entry["sent"] > (5 if self.state == "sinit" else max(self.timeout, 2*self.rtt)) #a slow receiver's queue can hold a packet longer than its TIME
            if late or (entry["suspect"] and now-entry["sent"] > max(1, 1.5*self.rtt)): #a suspect packet's own ACK would have come within a round trip and a half
                self.faults["timeouts"] += late
                self.resendpacket(oldest)
        if not self.done and self.state == "sdata":
            self.fill()
        return self.done
    def setupserve(self, directory, cwd, repeat):
        #a server's command wait: short replies here, anything longer handed over to a fresh send or receive
        (self.root, self.cwd) = (os.path.realpath(directory), os.path.realpath(cwd))
        self.repeat = repeat #(seq, ACK, check type) of the receive just finished: its ACK to the client's B, sent again if that was lost
        self.state = "idle"
        self.status = "Waiting for a command"
        self.expected = 0
        self.file = None
        return
    def servepacket(self, seq, ptype, data):
        if ptype == b'B' and self.repeat and seq == self.repeat[0]: #the client sends its B again: our ACK to it was lost
            self.endpoint.write(self.repeat[1])
            return
        if seq != 0 or ptype in (b'Y', b'N'): #the last transaction's stragglers
            return
        self.repeat = None #a command: the last transaction is over for the client too
        if ptype == b'I': #parameters for what follows: the client encodes its next command with the prefixes agreed here
            (chkt, kind, rept, qbin) = self.takeparams(data, False)
            self.ack(0, self.myparams(chkt if chkt in (49, 50, 51) else 49, self.rept, self.ebq))
            return
        if ptype == b'S': #the client sends: the receive that takes over gets this very packet
            self.inbuf[:0] = packet(b'S', seq, data, 3 if self.force3 else 1)
            self.handoff = "receive"
        elif ptype in (b'R', b'J'):
            paths = self.matches(os.fsdecode(self.decode(data)), lambda p: os.path.isfile(p) and os.access(p, os.R_OK))
            if not paths:
                self.cancel("File not found")
                return
            self.handoff = dict(paths=paths, forceprotocol="kermit-resend" if ptype == b'J' else "kermit")
        elif ptype == b'G':
            text = self.decode(data)
            (command, name) = (text[:1], os.fsdecode(text[2:2+max(unchar(text[1]), 0)]) if len(text) > 1 else "")
            if command in (b'F', b'L'):
                self.ack(0)
                self.handoff = "finish"
                self.finish(("FINISH" if command == b'F' else "BYE")+" from the client")
                return
            if command == b'C':
                path = os.path.join(self.root if name.startswith("/") else self.cwd, name.lstrip("/")) if name else self.root
                if os.path.splitdrive(name)[0] or not os.path.isdir(path) or not self.inside(path): #isdir first: realpath raises on a NUL
                    self.cancel("No such directory")
                    return
                self.cwd = os.path.realpath(path)
                self.ack(0, self.encode(self.shown(self.cwd).encode(), self.budget())[0])
                return
            if command == b'U':
                self.ack(0, self.encode(f"{shutil.disk_usage(self.cwd).free//1024} K bytes free".encode(), self.budget())[0])
                return
            if command == b'D':
                listed = self.matches(name, os.path.isdir) if name and not any(c in name for c in "*?") else [self.cwd] if not name else [] #a directory: its contents
                found = self.matches(os.path.join(name, "*") if listed else name, os.path.exists)
                if not found and not listed:
                    self.cancel("File not found")
                    return
                lines = [f"Directory of {self.shown(listed[0] if listed else self.cwd)}"]+[f"{'' if os.path.isdir(p) else os.path.getsize(p):>12}  {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(os.path.getmtime(p)))}  {os.path.basename(p)}{'/' if os.path.isdir(p) else ''}" for p in found]
                self.handoff = dict(paths=[], text=("Directory", b"".join(os.fsencode(line)+b"\r\n" for line in lines)))
            elif command == b'H':
                self.handoff = dict(paths=[], text=("Help", SERVERHELP))
            else:
                self.cancel("Unimplemented server command")
                return
        else:
            self.cancel("Unimplemented server command")
            return
        self.finish("Complete") #exactly that, so scan keeps what follows for the transaction taking over
        return
    def matches(self, name, keep):
        #what name matches, wildcards and all: from the current directory, or from the root after a leading slash, and never outside the root
        if os.path.splitdrive(name)[0]: #a drive or UNC prefix would replace the base in join
            return []
        base = self.root if name.startswith("/") else self.cwd
        return sorted(p for p in glob.glob(os.path.join(glob.escape(base), name.lstrip("/").replace("[", "[[]"))) if keep(p) and self.inside(p))
    def inside(self, path):
        return os.path.commonpath([self.root, os.path.realpath(path)]) == self.root
    def shown(self, path):
        relative = os.path.relpath(path, self.root)
        return "/" if relative == "." else "/"+relative.replace(os.sep, "/")
