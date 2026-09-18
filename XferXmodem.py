import struct
import os
import time
from Crc import Crc
class XferXmodem(object):
    def __init__(self, **kwargs):
        if (not "action" in kwargs) or (not "path" in kwargs) or (not "endpoint" in kwargs):
            raise ValueError()
        self.action = kwargs["action"]
        if not self.action in ["send", "receive"]:
            raise ValueError()
        if self.action == "send":
            self.fh = open(kwargs["path"], "rb")
        else:
            raise ValueError() #FIXME
        self.endpoint = kwargs["endpoint"]
        if "forceprotocol" in kwargs: #xmodem, xmodem-crc or xmodem-1k
            self.forceprotocol = kwargs["forceprotocol"]
        else:
            self.forceprotocol = None
        self.recvhandler = self.handshake
        self.done = False
        self.path = kwargs["path"]
        self.size = os.fstat(self.fh.fileno()).st_size
        self.acked = 0
        self.errors = 0
        self.cans = 0
        self.protocol = "XMODEM"
        self.status = "Waiting for receiver"
        self.starttime = None #set once handshaking is over, to keep rate honest
        return
    def processrecv(self, recv):
        for byte in recv:
            byte = byte.to_bytes(1, byteorder='big')
            if byte == b'\x18': #CAN, the receiver aborts with two or more in a row
                self.cans += 1
                if self.cans >= 2:
                    self.abort("Cancelled by receiver")
                continue
            self.cans = 0
            self.recvhandler(byte)
        return self.done
    def handshake(self, recv):
        if recv == b'C' and not self.forceprotocol=="xmodem": #xmodem-crc
            self.xmodemcrc = True
            self.crc = Crc(model="CRC-16/XMODEM")
            if self.forceprotocol != "xmodem-1k":
                print("\nStarting XMODEM-CRC transfer.")
                self.xmodem1k = False
                self.protocol = "XMODEM-CRC"
            else:
                print("\nStarting XMODEM-1K transfer.")
                self.xmodem1k = True
                self.protocol = "XMODEM-1K"
        elif recv == b'\x15' and self.forceprotocol not in ("xmodem-crc", "xmodem-1k"): #NAK
            self.xmodemcrc = False
            self.xmodem1k = False
            print("\nStarting XMODEM (sum%256) transfer.")
            self.protocol = "XMODEM (sum)"
        else:
            print(f'XMODEM handshake extraneous recv {recv}.')
            return
        self.status = "Sending"
        self.starttime = time.monotonic()
        self.blkno = 1
        if self.prepareblock():
            self.sendblock()
            self.recvhandler = self.waitack
        else:
            self.endpoint.write(b'\x04') #EOT
            self.recvhandler = self.waiteotack
    def waitack(self, recv):
        if recv == b'\x06': #ACK
            self.acked = min(self.acked+len(self.buf), self.size) #buf may be tail padding
            self.blkno += 1
            if self.fh and self.prepareblock():
                self.sendblock()
            else:
                print("\nLast block ACK'd.")
                self.endpoint.write(b'\x04') #EOT
                self.recvhandler = self.waiteotack
            return
        if recv == b'\x15': #NAK
            self.errors += 1
            print(f'\nNAK on block {self.blkno} ({self.blkno%256}).')
        if recv == b'\x15' or recv == b'\06': #NAK or ACK
            self.sendblock()
        else:
            print(f'Waitack extraneous recv {recv}.')
        return
    def waiteotack(self, recv):
        if recv == b'\x06': #ACK
            self.done = True
            self.acked = self.size
            self.status = "Complete"
        else:
            self.endpoint.write(b'\x04') #EOT
            print(f'Waiteotack extraneous recv: {recv}.')
        return
    def cancel(self):
        self.abort("Cancelled")
        self.endpoint.write(b'\x18\x18') #CAN CAN
        return
    def abort(self, status):
        if self.fh:
            self.fh.close()
            self.fh = None
        self.done = True
        self.status = status
        return
    def prepareblock(self):
        if self.xmodem1k:
            blksize = 1024
        else:
            blksize = 128
        buf = self.fh.read(blksize)
        if not buf: #true EOF, not a short final block
            self.fh.close()
            self.fh = None
            return False
        pad = b''
        if len(buf)<blksize and self.xmodem1k and len(buf)>128:
            pad = bytes(blksize-len(buf))
        elif len(buf)<128:
            pad = bytes(128-len(buf))
        if pad:
            print(f'\nEOF buf len {len(buf)} pad {len(pad)}')
            buf += pad
            self.fh.close()
            self.fh = None
        if self.xmodemcrc:
            cksum = self.crc.crc(buf)
            cksum = struct.pack(">H", cksum)
        else:
            cksum = sum(buf)%256
            cksum = struct.pack("B", cksum)
        self.cksum = cksum
        self.buf = buf
        self.blocktype = len(buf)
        return True
    def sendblock(self):
        print(f'Sending block {self.blkno}', end='\r', flush=True)
        if self.blocktype==128:
            self.endpoint.write(b'\x01') #SOH XMODEM
        else:
            self.endpoint.write(b'\x02') #STX XMODEM-1K
        self.endpoint.write(struct.pack("B", self.blkno%256))
        self.endpoint.write(struct.pack("B", 255-self.blkno%256))
        self.endpoint.write(self.buf)
        self.endpoint.write(self.cksum)
        return
