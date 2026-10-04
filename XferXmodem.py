import struct
import os
import time
from Crc import Crc
class XferXmodem(object):
    headerattempts = 3 #a lost header looks exactly like a refused one, so allow two resends before giving up on YMODEM
    def __init__(self, **kwargs):
        if (not "action" in kwargs) or (not "paths" in kwargs) or (not "endpoint" in kwargs):
            raise ValueError()
        self.action = kwargs["action"]
        if not self.action in ["send", "receive"]:
            raise ValueError()
        if self.action != "send":
            raise ValueError() #FIXME
        self.endpoint = kwargs["endpoint"]
        self.forceprotocol = kwargs.get("forceprotocol") #xmodem, xmodem-crc, xmodem-1k, ymodem or ymodem-fallback
        self.ymodem = self.forceprotocol in ("ymodem", "ymodem-fallback")
        self.fallback = self.forceprotocol == "ymodem-fallback" and len(kwargs["paths"]) == 1 #XMODEM carries a single file
        self.files = []
        for path in kwargs["paths"]:
            fh = open(path, "rb")
            st = os.fstat(fh.fileno())
            self.files.append((path, fh, st.st_size, int(st.st_mtime)))
        self.filecount = len(self.files)
        self.fileindex = 0
        (self.path, self.fh, self.filesize, self.filemtime) = self.files[0]
        self.size = sum(size for (path, fh, size, mtime) in self.files)
        self.donebytes = 0
        self.fileacked = 0
        self.acked = 0
        self.errors = 0
        self.cans = 0
        self.senttime = 0
        self.leftover = b''
        self.recvhandler = self.handshake
        self.done = False
        self.protocol = "YMODEM" if self.ymodem else "XMODEM"
        self.status = "Waiting for receiver"
        self.starttime = None #set once handshaking is over, to keep rate honest
        return
    def processrecv(self, recv):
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
            self.recvhandler(bytes([byte]))
            if self.done:
                self.leftover = recv[i+1:] #whatever follows belongs to the terminal again
                return True
        return self.done
    def stale(self):
        #a request arriving this soon after our block was already in flight, such as a receiver retry; answering it would duplicate the block
        return time.monotonic()-self.senttime < 1
    def handshake(self, recv):
        if recv == b'C' and self.forceprotocol != "xmodem":
            self.xmodemcrc = True
            self.crc = Crc(model="CRC-16/XMODEM")
        elif recv == b'\x15' and self.forceprotocol not in ("xmodem-crc", "xmodem-1k"): #NAK
            self.xmodemcrc = False
        else:
            print(f'XMODEM handshake extraneous recv {recv}.')
            return
        self.go = recv #the receiver's request character, 'C' or NAK
        self.starttime = time.monotonic()
        if self.ymodem:
            self.xmodem1k = True
            self.protocol = "YMODEM" if self.xmodemcrc else "YMODEM (sum)"
            print(f"\nStarting {self.protocol} transfer.")
            self.attempts = 1
            self.status = "Sending header"
            self.sendheader()
            self.recvhandler = self.waitheaderack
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
        self.setblock(data, 128 if len(data) < 128 else 1024)
        self.sendblock()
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
        self.status = "Sending"
        self.blkno = 1
        if self.prepareblock():
            self.sendblock()
            self.recvhandler = self.waitack
        else: #an empty file has no data blocks
            self.sendeot()
    def sendeot(self):
        self.endpoint.write(b'\x04') #EOT
        self.recvhandler = self.waiteotack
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
            print(f'\nNAK on block {self.blkno} ({self.blkno%256}).')
            self.sendblock()
            return
        print(f'Waitack extraneous recv {recv}.')
    def waiteotack(self, recv):
        if recv != b'\x06': #ACK
            self.endpoint.write(b'\x04') #EOT
            print(f'Waiteotack extraneous recv: {recv}.')
            return
        self.fh.close()
        self.donebytes += self.filesize
        self.fileacked = 0
        self.acked = self.donebytes
        if not self.ymodem:
            self.finish("Complete")
            return
        self.fileindex += 1
        if self.fileindex < self.filecount:
            (self.path, self.fh, self.filesize, self.filemtime) = self.files[self.fileindex]
            self.status = "Waiting for receiver"
        else:
            self.status = "Ending batch"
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
        self.recvhandler = self.waitheaderack
    def cancel(self, status="Cancelled"):
        self.finish(status)
        self.endpoint.write(b'\x18\x18') #CAN CAN
        return
    def finish(self, status, leftover=b''):
        for (path, fh, size, mtime) in self.files:
            fh.close()
        self.done = True
        self.status = status
        self.leftover = leftover
        return
    def prepareblock(self):
        buf = self.fh.read(1024 if self.xmodem1k else 128)
        if not buf: #true EOF, not a short final block
            return False
        self.setblock(buf, 128 if len(buf) <= 128 else 1024) #a short tail fits a 128-byte block
        return True
    def setblock(self, buf, blksize):
        buf = buf.ljust(blksize, b'\x00')
        if self.xmodemcrc:
            self.cksum = struct.pack(">H", self.crc.crc(buf))
        else:
            self.cksum = struct.pack("B", sum(buf)%256)
        self.buf = buf
    def sendblock(self):
        print(f'Sending block {self.blkno}', end='\r', flush=True)
        self.endpoint.write(b'\x01' if len(self.buf) == 128 else b'\x02') #SOH XMODEM or STX XMODEM-1K
        self.endpoint.write(struct.pack("B", self.blkno%256))
        self.endpoint.write(struct.pack("B", 255-self.blkno%256))
        self.endpoint.write(self.buf)
        self.endpoint.write(self.cksum)
        self.senttime = time.monotonic()
        return
