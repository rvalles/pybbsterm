import struct
import os
import time
import hashlib
from .crc import Crc
def safename(raw):
    #remote names can carry directories, drive letters or control characters: keep one plain component
    if isinstance(raw, bytes):
        try:
            raw = raw.decode("utf-8")
        except UnicodeDecodeError:
            raw = raw.decode("cp437")
    name = raw.replace("\\", "/").split("/")[-1]
    name = "".join("_" if ord(c) < 32 or ord(c) == 127 or c in '<>:"|?*' else c for c in name).strip(" .")
    return name[:200] or "unnamed.bin"
def freename(directory, name):
    (stem, ext) = os.path.splitext(name)
    n = 0
    while True:
        candidate = os.path.join(directory, f"{stem}-{n}{ext}" if n else name)
        if not os.path.exists(candidate) and not os.path.exists(candidate+".part"):
            return candidate
        n += 1
class XferXmodem(object):
    headerattempts = 3 #a lost header looks exactly like a refused one, so allow two resends before giving up on YMODEM
    strictnames = {"ymodem": "YMODEM", "ymodem-g": "YMODEM-G", "xmodem-1k": "XMODEM-1K", "xmodem-crc": "XMODEM-CRC", "xmodem": "XMODEM checksum"}
    def __init__(self, **kwargs):
        if (not "action" in kwargs) or (not "endpoint" in kwargs):
            raise ValueError()
        self.action = kwargs["action"]
        if not self.action in ["send", "receive"]:
            raise ValueError()
        required = ("paths",) if self.action == "send" else ("directory", "stamp", "source")
        if not all(key in kwargs for key in required):
            raise ValueError()
        self.endpoint = kwargs["endpoint"]
        self.forceprotocol = kwargs.get("forceprotocol") #send: xmodem, xmodem-crc, xmodem-1k, ymodem, ymodem-fallback or ymodem-g; receive: ymodem, ymodem-g, xmodem-1k, xmodem-crc or xmodem
        self.logger = kwargs.get("logger") #called with one dict per file, for the transfer log
        self.errors = 0
        self.cans = 0
        self.senttime = 0
        self.heard = 0 #when the receiver last sent anything
        self.refusals = 0
        self.leftover = b''
        self.done = False
        self.starttime = None #set once handshaking is over, to keep rate honest
        self.faults = dict(timeouts=0, naks=0) #what the errors were: timeouts waiting for the sender, NAKs sent or received
        self.fileclock = None #when the current file's data began, for its rate
        self.endtime = None #set by finish, so a finished transfer's rate stays put
        if self.action == "send":
            self.setupsend(kwargs["paths"])
        else:
            self.setupreceive(kwargs["directory"], kwargs["stamp"], kwargs["source"], kwargs.get("name"), kwargs.get("flat", False))
        return
    def setupsend(self, paths):
        self.ymodem = self.forceprotocol in ("ymodem", "ymodem-fallback", "ymodem-g")
        self.streaming = self.forceprotocol == "ymodem-g" #only ever for a receiver asking with G
        self.fallback = self.forceprotocol == "ymodem-fallback" and len(paths) == 1 #XMODEM carries a single file
        self.files = []
        for path in paths:
            st = os.stat(path)
            self.files.append((path, None, st.st_size, int(st.st_mtime))) #each opened in its turn, so a large batch never runs out of descriptors
        self.filecount = len(self.files)
        self.fileindex = 0
        (self.path, self.fh, self.filesize, self.filemtime) = self.files[0]
        self.fh = open(self.path, "rb")
        self.size = sum(size for (path, fh, size, mtime) in self.files)
        self.donebytes = 0
        self.fileacked = 0
        self.acked = 0
        self.filestart = time.time()
        self.sha = hashlib.sha256()
        self.eots = 0
        self.waitsince = time.monotonic()
        self.recvhandler = self.handshake
        self.recent = b''
        self.protocol = "YMODEM-G" if self.streaming else ("YMODEM" if self.ymodem else "XMODEM")
        self.status = "Waiting for receiver"
    def processrecv(self, recv):
        if self.action == "receive":
            try:
                return self.processreceive(recv)
            except OSError as e: #saving the file: a full disk, or its directory or permissions changed under us
                self.cancel(f"Cannot save {os.path.basename(self.final)}: {e.strerror or e}")
                return True
        self.heard = time.monotonic()
        if self.recvhandler == self.handshake:
            self.recent = (self.recent+recv)[-64:]
            if b'\x01# N3' in self.recent: #a Kermit receiver's NAK(0), asking for a Send-Init
                from .xferkermit import errorpacket
                self.finish(f"Receiver is waiting for Kermit, but {self.protocol} was chosen")
                self.endpoint.write(errorpacket(self.status))
                return True
        for (i, byte) in enumerate(recv):
            if self.recvhandler == self.waitnext:
                self.waitnext(recv[i:])
                return self.done
            if byte == 0x18: #CAN, the receiver aborts with two or more in a row
                self.cans += 1
                if self.cans >= 2:
                    self.finish("Cancelled by receiver")
                    return True
                continue
            self.cans = 0
            if self.endtext(byte): #text where only an end-of-transfer reply belongs: the receiver is done and the BBS talks again
                self.finish("Complete" if self.recvhandler == self.waitheaderack else "End of file not acknowledged", recv[i:])
                return True
            self.recvhandler(bytes([byte]))
            if self.done:
                self.leftover = recv[i+1:] #whatever follows belongs to the terminal again
                return True
        return self.done
    def stale(self):
        #a request arriving this soon after our block was already in flight, such as a receiver retry; answering it would duplicate the block
        return time.monotonic()-self.senttime < 1
    def endtext(self, byte):
        if self.recvhandler == self.waiteotack:
            return byte not in (0x06, 0x15) and not (byte == self.go[0] and self.ymodem and self.xmodemcrc)
        if self.recvhandler == self.waitheaderack and self.fileindex == self.filecount:
            return byte not in (0x06, 0x15, self.go[0])
        return False
    def handshake(self, recv):
        if self.streaming: #strict: a receiver asking for anything else was set up for another protocol
            if recv in (b'C', b'\x15'):
                self.cancel(f"Receiver asked for {'YMODEM' if recv == b'C' else 'checksum X/YMODEM'}, but YMODEM-G was chosen")
                return
            if recv != b'G':
                print(f'XMODEM handshake extraneous recv {recv}.')
                return
            self.xmodemcrc = True
            self.crc = Crc(model="CRC-16/XMODEM")
        elif recv == b'C' and self.forceprotocol != "xmodem":
            self.xmodemcrc = True
            self.crc = Crc(model="CRC-16/XMODEM")
        elif recv == b'\x15' and self.forceprotocol not in ("xmodem-crc", "xmodem-1k"): #NAK
            self.xmodemcrc = False
        elif recv == b'G': #a receiver trying streaming first may still offer C or NAK
            self.status = "Receiver asks for streaming (G), which was not chosen"
            return
        elif recv == b'\x15': #a checksum-only receiver, which the chosen CRC protocol cannot serve; one NAK could be line noise
            self.refusals += 1
            if self.refusals >= 3:
                self.cancel(f"Receiver asked for checksum XMODEM, but {self.strictnames[self.forceprotocol]} was chosen")
            return
        else:
            print(f'XMODEM handshake extraneous recv {recv}.')
            return
        self.go = recv #the receiver's request character: 'G', 'C' or NAK
        self.starttime = time.monotonic()
        if self.ymodem:
            self.xmodem1k = True
            self.protocol = "YMODEM-G" if self.streaming else ("YMODEM" if self.xmodemcrc else "YMODEM (sum)")
            print(f"\nStarting {self.protocol} transfer.")
            self.attempts = 1
            self.status = "Sending header"
            self.sendheader()
            self.recvhandler = self.headerwait()
            return
        self.xmodem1k = self.forceprotocol == "xmodem-1k"
        self.protocol = "XMODEM-1K" if self.xmodem1k else ("XMODEM-CRC" if self.xmodemcrc else "XMODEM (sum)")
        print(f"\nStarting {self.protocol} transfer.")
        self.senddata()
    def sendheader(self):
        if self.fileindex < self.filecount:
            data = os.fsencode(os.path.basename(self.path))+b'\x00'+f"{self.filesize} {self.filemtime:o}".encode()
        else:
            data = b'' #an empty pathname ends the batch
        self.blkno = 0
        self.setblock(data, 128 if len(data) < 128 else 1024, b'\x00') #the rest of a header must be NUL, for upward compatibility
        self.sendblock()
    def headerwait(self):
        #YMODEM-G answers a file's header with G alone; the empty header ending the batch still gets an ACK
        return self.waitgo if self.streaming and self.fileindex < self.filecount else self.waitheaderack
    def waitheaderack(self, recv):
        if recv == b'\x06': #ACK
            if self.fileindex == self.filecount: #the empty header ending the batch
                self.finish("Complete")
            else:
                self.recvhandler = self.waitgo
            return
        if recv not in (self.go, b'\x15') or (recv == self.go and self.stale()):
            print(f'Waitheaderack extraneous recv {recv}.')
            return
        self.errors += 1
        self.faults["naks"] += 1
        if self.attempts < self.headerattempts:
            self.attempts += 1
            print(f"\nYMODEM header not acknowledged, sending it again (attempt {self.attempts}).")
            self.sendheader()
        elif self.fileindex == self.filecount: #every file went through, only the end of the batch went unacknowledged
            self.finish("Complete")
        elif self.fallback:
            self.fallbacktoxmodem()
        else:
            self.cancel("Receiver refused the YMODEM header")
    def waitgo(self, recv):
        if recv == self.go:
            self.senddata()
        elif recv == b'\x15' and self.go == b'C': #an XMODEM-CRC receiver took the header for a duplicate block and wants block 1
            if self.fallback:
                self.fallbacktoxmodem()
            else:
                self.cancel("Receiver is not YMODEM")
        else:
            print(f'Waitgo extraneous recv {recv}.')
    def fallbacktoxmodem(self):
        self.ymodem = False
        self.xmodem1k = False #a plain XMODEM receiver may not accept 1K blocks
        self.protocol = ("XMODEM-CRC" if self.xmodemcrc else "XMODEM (sum)")+", fallback"
        print(f"\nReceiver does not speak YMODEM, falling back to {self.protocol}.")
        self.senddata()
    def senddata(self):
        self.fileclock = time.monotonic()
        self.eots = 0
        self.status = "Sending"
        self.blkno = 1
        if self.streaming:
            self.recvhandler = self.waitstream
            self.streamblocks()
            return
        if self.prepareblock():
            self.sendblock()
            self.recvhandler = self.waitack
        else: #an empty file has no data blocks
            self.sendeot()
    def streamblocks(self):
        #no ACKs to wait for: send what the link takes now, for as long as a tick lasts, so the next one carries straight on, and the rest on later ticks
        end = time.monotonic()+0.25
        while time.monotonic() < end and self.endpoint.writable():
            if not self.prepareblock():
                self.sendeot()
                return
            self.sendblock()
            self.fileacked = min(self.fileacked+len(self.buf), self.filesize)
            self.acked = self.donebytes+self.fileacked
            self.blkno += 1
    def waitstream(self, recv):
        print(f'Waitstream extraneous recv {recv}.') #only CAN matters mid-stream, and processrecv takes it
    def sendeot(self):
        self.eots += 1
        self.endpoint.write(b'\x04') #EOT
        self.waitsince = time.monotonic()
        self.recvhandler = self.waiteotack
    def resendeot(self):
        if self.eots >= 10:
            self.finish("End of file not acknowledged")
        else:
            self.sendeot()
    def waitack(self, recv):
        if recv == b'\x06': #ACK
            self.fileacked = min(self.fileacked+len(self.buf), self.filesize) #buf may be tail padding
            self.acked = self.donebytes+self.fileacked
            self.blkno += 1
            if self.prepareblock():
                self.sendblock()
            else:
                print("\nLast block ACK'd.")
                self.sendeot()
            return
        if recv == b'\x15' or (recv == self.go and self.blkno == 1): #NAK, or the request for block 1 repeated because it was lost
            if recv == self.go and self.blkno == 1 and self.stale():
                return
            self.errors += 1
            self.faults["naks"] += 1
            print(f'\nNAK on block {self.blkno} ({self.blkno%256}).')
            self.sendblock()
            return
        print(f'Waitack extraneous recv {recv}.')
    def waiteotack(self, recv):
        if recv == self.go and self.ymodem and self.xmodemcrc: #the receiver already asks for the next header: our EOT arrived, its ACK did not
            self.waiteotack(b'\x06')
            self.waitnext(self.go)
            return
        if recv == b'\x15': #NAK, often a receiver guarding against an EOT made by line noise
            self.resendeot()
            return
        if recv != b'\x06': #ACK
            print(f'Waiteotack extraneous recv: {recv}.')
            return
        self.fh.close()
        self.fileacked = self.filesize
        self.logfile("Complete")
        self.donebytes += self.filesize
        self.fileacked = 0
        self.acked = self.donebytes
        if not self.ymodem:
            self.finish("Complete")
            return
        self.fileindex += 1
        if self.fileindex < self.filecount:
            (self.path, self.fh, self.filesize, self.filemtime) = self.files[self.fileindex]
            self.filestart = time.time()
            self.sha = hashlib.sha256()
            try:
                self.fh = open(self.path, "rb")
            except OSError as e:
                self.cancel(f"Cannot open {os.path.basename(self.path)}: {e.strerror}")
                return
            self.status = "Waiting for receiver"
        else:
            self.status = "Ending batch"
        self.waitsince = time.monotonic()
        self.recvhandler = self.waitnext
    def waitnext(self, rest):
        if b'\x18\x18' in rest: #CAN CAN between files
            self.finish("Cancelled by receiver")
            return
        if rest.strip(self.go): #not a bare request for the next header: the receiver is done and the BBS talks again
            if self.fileindex < self.filecount:
                self.finish(f"Receiver stopped after {self.fileindex} of {self.filecount} files", rest)
            else:
                self.finish("Complete", rest)
            return
        self.attempts = 1
        if self.fileindex < self.filecount:
            self.status = "Sending header"
        self.sendheader()
        self.recvhandler = self.headerwait()
    def sendtick(self):
        now = time.monotonic()
        if self.recvhandler == self.waitstream:
            self.streamblocks()
            if not self.done and now-self.senttime > 60: #a link that takes nothing for a minute
                self.cancel("Receiver stopped taking data")
            return self.done
        if self.recvhandler in (self.handshake, self.waitack, self.waitgo) or (self.recvhandler == self.waitheaderack and self.fileindex < self.filecount):
            if now-max(self.waitsince, self.heard) > 60: #the receiver drives every resend, so a minute of silence means it is gone, ymodem.txt's suggested limit
                self.cancel("Receiver stopped responding")
            return self.done
        #the end of a transfer waits on replies that may never come, such as a lost final ACK
        if time.monotonic()-self.waitsince < 10:
            return False
        if self.recvhandler == self.waiteotack:
            self.resendeot()
        elif self.recvhandler == self.waitheaderack and self.fileindex == self.filecount: #every file was acknowledged, the end header is a courtesy
            self.finish("Complete")
        elif self.recvhandler == self.waitnext:
            if self.fileindex < self.filecount:
                self.finish(f"Receiver stopped after {self.fileindex} of {self.filecount} files")
            else:
                self.finish("Complete")
        return self.done
    def setupreceive(self, directory, stamp, source, name, flat):
        self.monthdir = os.path.join(directory, stamp[:6])
        self.sessiondir = os.path.join(self.monthdir, f"{stamp}_{source}") #one per YMODEM session, so a batch never meets existing files
        if flat: #everything straight into directory, as the transfer tool wants
            self.monthdir = self.sessiondir = directory
        self.xname = safename(name or f"{stamp}_{source}.bin")
        self.namedbydefault = False
        self.ymodem = {None: None, "ymodem": True, "ymodem-g": True}.get(self.forceprotocol, False) #None until the first block tells
        self.xmodemcrc = self.forceprotocol != "xmodem"
        self.streaming = self.forceprotocol in (None, "ymodem-g") #ask with G; auto falls back to C when no sender answers it
        self.confirmed = False #some senders take G for C: a stream counts once a block or EOT follows a block we left unACKed
        self.crc = Crc(model="CRC-16/XMODEM")
        self.allow1k = self.forceprotocol in (None, "ymodem", "ymodem-g", "xmodem-1k")
        self.expected = 1 if self.ymodem is False else 0
        self.file = None
        self.remote = None
        self.path = ""
        self.destination = self.monthdir
        self.filecount = None
        self.fileindex = 0
        self.filesize = None
        self.fileacked = 0
        self.size = None
        self.acked = 0
        self.batchsize = None
        self.batchdone = 0
        self.protocol = "auto (kermit/y/xmodem)" if self.ymodem is None else self.strictnames[self.forceprotocol]
        self.status = "Waiting for sender"
        self.recent = b''
        self.handoff = None #set to "kermit" when auto finds a Kermit sender, for Term to carry on with
        self.blockbuf = bytearray()
        self.eotpending = False
        self.retries = 0
        self.requests = 1
        self.state = "start"
        self.lastrecv = time.monotonic()
        self.sendrequest()
    def sendrequest(self):
        self.endpoint.write(b'G' if self.streaming else (b'C' if self.xmodemcrc else b'\x15'))
        self.deadline = time.monotonic()+(3 if self.state == "start" else 10)
    def tick(self):
        if self.done:
            return True
        if self.action == "send":
            return self.sendtick()
        now = time.monotonic()
        if self.state == "block":
            if now-self.lastrecv > 1: #the sender stalled mid-block: drop it and ask again
                self.state = self.prevstate
                self.nak()
            return self.done
        if now < self.deadline:
            return self.done
        if self.state == "start":
            if self.requests >= 20:
                self.finish("No sender answered the YMODEM-G request" if self.forceprotocol == "ymodem-g" else "No sender answered")
                return True
            if self.forceprotocol is None and self.requests == 2 and self.streaming: #a sender ignoring G cannot stream: ask with C
                self.streaming = False
            elif self.forceprotocol is None and self.requests == 7 and self.xmodemcrc: #a sender ignoring five C may only know checksums
                self.xmodemcrc = False
            self.requests += 1
            self.sendrequest()
        elif self.state == "eot": #the sender did not repeat its EOT: take the first one
            self.ack()
            self.completefile()
        elif self.state == "header": #a sender may end a batch without the empty header
            if self.retries >= 3:
                self.finish(self.batchend())
            else:
                self.retries += 1
                self.sendrequest()
        else:
            self.errors += 1
            self.faults["timeouts"] += 1
            self.retries += 1
            if self.retries >= 10:
                self.cancel("Sender stopped responding")
            elif self.expected == 1 and not self.fileacked: #nothing came after the header: repeat the request, a NAK would read as not YMODEM
                self.sendrequest()
            elif self.streaming and not self.confirmed: #one block, then a pause: the sender took G for C and waits for its ACK
                self.unstream()
                if not self.done:
                    self.ack()
            elif self.streaming: #a stream that stops cannot be resumed
                self.cancel("Sender stopped mid-stream")
            else:
                self.faults["naks"] += 1
                self.endpoint.write(b'\x15') #NAK
                self.deadline = now+10
        return self.done
    def processreceive(self, recv):
        if self.state == "start" or (self.state == "block" and self.prevstate == "start"): #an SOH may be a Kermit Send-Init rather than a block
            self.recent = (self.recent+recv)[-192:]
            if b"**\x18B0" in self.recent: #a ZMODEM sender's autostart header
                self.cancel("Sender is using ZMODEM, which pybbsterm does not support")
                return True
            from .xferkermit import sendinit, errorpacket #here, as xferkermit imports this module's helpers
            if (at := sendinit(self.recent)) is not None:
                if self.forceprotocol is None:
                    self.handoff = "kermit"
                    self.finish("Sender is using Kermit", self.recent[at:])
                else:
                    self.finish(f"Sender started Kermit, but {self.strictnames[self.forceprotocol]} only was chosen")
                    self.endpoint.write(errorpacket(self.status))
                return True
        i = 0
        while i < len(recv) and not self.done:
            if self.state == "block":
                take = recv[i:i+self.blockneed-len(self.blockbuf)]
                self.blockbuf += take
                i += len(take)
                self.lastrecv = time.monotonic()
                if len(self.blockbuf) == self.blockneed:
                    self.receiveblock()
                continue
            byte = recv[i]
            i += 1
            if byte == 0x18: #CAN outside a block; two in a row abort
                self.cans += 1
                if self.cans >= 2:
                    self.finish("Cancelled by sender")
                continue
            self.cans = 0
            if byte in (1, 2): #SOH or STX starts a 128 or 1024 byte block
                self.blockbuf = bytearray([byte])
                self.blockneed = 3+(128 if byte == 1 else 1024)+(2 if self.xmodemcrc else 1)
                self.prevstate = self.state
                self.state = "block"
                self.lastrecv = time.monotonic()
            elif byte == 4: #EOT
                self.receiveeot()
            elif self.state == "header" and self.fileindex: #board text instead of a header: the sender is done
                self.finish(self.batchend(), recv[i-1:])
                return True
        if self.done and self.status == "Complete" and not self.leftover: #after a cancel the rest is protocol garbage
            self.leftover = recv[i:]
        return self.done
    def receiveblock(self):
        buf = bytes(self.blockbuf)
        self.state = self.prevstate
        size = 128 if buf[0] == 1 else 1024
        (num, data, check) = (buf[1], buf[3:3+size], buf[3+size:])
        if buf[2] != 255-num or check != self.checksum(data):
            self.nak()
            return
        if buf[0] == 2 and not self.allow1k:
            self.cancel(f"Sender used 1K blocks, but {self.strictnames[self.forceprotocol]} only was chosen")
            return
        if self.expected == 0: #a YMODEM header is due
            if num == 0:
                self.receiveheader(data)
                return
            if num != 1 or self.ymodem is not None:
                strict = num == 1 and self.forceprotocol in ("ymodem", "ymodem-g") and not self.fileindex
                self.cancel(f"Sender started XMODEM, but {self.strictnames[self.forceprotocol]} only was chosen" if strict else f"Block {num} came where a YMODEM header was due")
                return
            self.ymodem = False #block 1 first: an XMODEM sender
            self.namedbydefault = True
            self.expected = 1
        elif self.expected == 1 and num == 0 and self.file is None:
            self.cancel(f"Sender started YMODEM, but {self.strictnames[self.forceprotocol]} only was chosen")
            return
        if num == (self.expected-1)%256 and (self.expected > 1 or self.file): #a repeat of the block or header just ACKed
            if self.streaming and not self.confirmed: #a repeat while we stay silent: the sender took G for C and waits for an ACK
                self.unstream()
                if self.done:
                    return
                self.ack()
                if not self.fileacked: #it was the header: ask for the data the plain way
                    self.sendrequest()
            elif not self.streaming:
                self.ack()
            return
        if num != self.expected%256:
            self.cancel(f"Block {num} out of sequence, expected {self.expected%256}")
            return
        if self.file is None and not self.openfile(None, self.monthdir, self.xname):
            return
        if self.ymodem is False:
            onek = size == 1024 or self.protocol.startswith("XMODEM-1K")
            if self.streaming: #Synchronet streams XMODEM too when asked with G
                self.protocol = "XMODEM-1K-G" if onek else "XMODEM-G"
            else:
                self.protocol = "XMODEM-1K" if onek else ("XMODEM-CRC" if self.xmodemcrc else "XMODEM (sum)")
        self.writedata(data)
        self.expected += 1
        self.eotpending = False
        self.state = "data"
        if self.streaming: #nothing is acknowledged in a stream
            self.confirmed = self.confirmed or self.expected > 2
            (self.retries, self.deadline) = (0, time.monotonic()+(10 if self.confirmed else 2))
        else:
            self.ack()
    def receiveheader(self, data):
        (name, nul, rest) = data.partition(b'\x00')
        if not nul: #a header always ends its name with NUL
            self.nak()
            return
        if not name: #an empty pathname ends the batch
            self.ack()
            self.finish("Complete" if self.fileindex else "Sender had no files to send")
            return
        fields = rest.split(b'\x00', 1)[0].split() #anything after the fields' NUL is ignored; lrzsz puts a block count at the end
        size = int(fields[0]) if fields and fields[0].isdigit() else None
        mtime = self.octal(fields[1]) if len(fields) > 1 else None
        if self.filecount is None and len(fields) > 4 and fields[4].isdigit(): #ZMODEM's files remaining, counting this one
            self.filecount = self.fileindex+int(fields[4])
        if self.batchsize is None and len(fields) > 5 and fields[5].isdigit(): #ZMODEM's bytes remaining
            self.batchsize = self.batchdone+int(fields[5])
        self.ymodem = True
        self.protocol = "YMODEM-G" if self.streaming else ("YMODEM" if self.xmodemcrc else "YMODEM (sum)")
        if not self.openfile(name, self.sessiondir, safename(name), size, mtime):
            return
        if self.streaming: #YMODEM-G answers a header with G alone
            self.retries = 0
        else:
            self.ack()
        self.expected = 1
        self.state = "data"
        self.sendrequest() #'G', 'C' or NAK asks for the data
    def unstream(self):
        if self.forceprotocol == "ymodem-g":
            self.cancel("Sender does not stream, but YMODEM-G only was chosen")
            return
        self.streaming = False
        self.protocol = {"YMODEM-G": "YMODEM", "XMODEM-G": "XMODEM-CRC", "XMODEM-1K-G": "XMODEM-1K"}[self.protocol]
    def octal(self, field):
        try:
            value = int(field, 8)
        except ValueError:
            return None
        return value if 0 < value < 253402300800 else None #0 means unknown; past the year 9999, os.utime fails
    def openfile(self, remote, directory, name, size=None, mtime=None):
        try:
            os.makedirs(directory, exist_ok=True)
            final = freename(directory, name)
            self.file = open(final+".part", "xb")
        except OSError as e:
            self.cancel(f"Cannot create a file in {directory}: {e.strerror}")
            return False
        if self.starttime is None or self.batchsize is None: #without a batch total, progress, rate and ETA are the current file's
            self.starttime = time.monotonic()
        (self.remote, self.final, self.part, self.path, self.destination) = (remote, final, final+".part", final, directory)
        (self.filesize, self.filemtime, self.fileacked, self.filestart, self.fileclock) = (size, mtime, 0, time.time(), time.monotonic())
        (self.size, self.acked) = (self.batchsize, self.batchdone) if self.batchsize is not None else (size, 0)
        self.sha = hashlib.sha256()
        self.status = "Receiving"
        return True
    def writedata(self, data):
        if self.filesize is not None:
            data = data[:self.filesize-self.fileacked] #the header's length excludes the padding
        self.file.write(data)
        self.sha.update(data)
        self.fileacked += len(data)
        self.acked = self.fileacked if self.batchsize is None else self.batchdone+self.fileacked
    def receiveeot(self):
        if self.file is None:
            if self.fileindex: #a repeated EOT while we ask for the next header: our ACK was lost
                self.ack()
            return
        self.confirmed = self.confirmed or self.streaming #EOT straight after an unACKed block: the sender did not wait
        if not self.eotpending and not self.streaming: #NAK the first EOT, so a noise byte cannot end the file early; a stream just ends
            self.eotpending = True
            self.endpoint.write(b'\x15')
            self.state = "eot"
            self.deadline = time.monotonic()+3
            return
        self.ack()
        self.completefile()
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
        self.batchdone += self.fileacked
        if self.ymodem:
            self.expected = 0
            self.retries = 0
            self.state = "header"
            self.status = "Waiting for the next file"
            self.sendrequest() #ask for the next header
        else:
            self.finish("Complete")
    def batchend(self):
        #a batch that ended without its empty header is complete unless the sender announced more files
        return "Complete" if self.filecount is None or self.fileindex >= self.filecount else f"Sender stopped after {self.fileindex} of {self.filecount} files"
    def ack(self):
        self.endpoint.write(b'\x06')
        self.retries = 0
        self.deadline = time.monotonic()+10
    def nak(self):
        self.errors += 1
        self.faults["naks"] += 1
        self.retries += 1
        if self.retries >= 10:
            self.cancel("Too many errors")
            return
        if self.state in ("start", "header"):
            self.sendrequest()
        elif self.streaming: #a stream has no way to resend a block
            self.cancel(f"Bad block in the {self.protocol} stream")
        else:
            self.endpoint.write(b'\x15')
            self.deadline = time.monotonic()+10
    def checksum(self, data):
        if self.xmodemcrc:
            return struct.pack(">H", self.crc.crc(data))
        return struct.pack("B", sum(data)%256)
    def logfile(self, status):
        if not self.logger:
            return
        if self.action == "send":
            (remote, local, sha) = (os.fsencode(os.path.basename(self.path)) if self.ymodem else None, self.path, self.sha.hexdigest() if status == "Complete" else None)
        else:
            (remote, local, sha) = (self.remote, self.final if status == "Complete" else self.part, self.sha.hexdigest())
        self.logger(dict(start=self.filestart, end=time.time(), direction=self.action, protocol=self.protocol, file=self.fileindex+1, files=self.filecount, status=status, remote=remote, local=local, bytes=self.fileacked, announced=self.filesize, sha256=sha, errors=self.errors, details=self.logdetails()))
    def logdetails(self):
        #the errors by kind, our choice of protocol and the file's own rate, for troubleshooting from the log
        elapsed = time.monotonic()-self.fileclock if self.fileclock else 0
        out = {kind: count or None for (kind, count) in self.faults.items()}
        out.update(mode=self.forceprotocol or "auto", cps=int(self.fileacked/elapsed) if elapsed > 0 else None)
        return out
    def cancel(self, status="Cancelled"):
        self.finish(status)
        self.endpoint.write(b'\x18'*8) #CAN; two abort, more survive a corrupted one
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
    def prepareblock(self):
        buf = self.fh.read(1024 if self.xmodem1k else 128)
        if not buf: #true EOF, not a short final block
            return False
        self.sha.update(buf)
        self.setblock(buf, 128 if len(buf) <= 128 else 1024, b'\x1a') #a short tail fits a 128-byte block, padded with CP/M's EOF as in Forsberg's reference
        return True
    def setblock(self, buf, blksize, pad):
        buf = buf.ljust(blksize, pad)
        self.cksum = self.checksum(buf)
        self.buf = buf
    def sendblock(self):
        self.endpoint.write(bytes([1 if len(self.buf) == 128 else 2, self.blkno%256, 255-self.blkno%256])+self.buf+self.cksum) #SOH or STX for 128 or 1024 bytes, the number and its complement, data and check, in one write: over TCP, a lone first byte holds the rest back until it is acknowledged
        self.senttime = time.monotonic()
        self.waitsince = self.senttime
        return
