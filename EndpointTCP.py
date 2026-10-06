import pygame.fastevent
import socket
import select
class EndpointTCP(object):
    reliable = True #TCP delivers in order or not at all: a transfer may stream
    def __init__(self, **kwargs):
        if (not "host" in kwargs) or (not "port" in kwargs):
            raise ValueError()
        self.host = kwargs["host"]
        self.port = kwargs["port"]
        self.sockbufsize = 16384
        return
    def setuploop(self, **kwargs):
        if (not "readevent" in kwargs) or (not "closeevent" in kwargs) or (not "readslot" in kwargs):
            raise ValueError()
        self.readevent = kwargs["readevent"]
        self.closeevent = kwargs["closeevent"]
        self.readslot = kwargs["readslot"]
        self.sock = socket.create_connection((self.host, self.port), timeout=5)
        self.sock.settimeout(None) #loop() blocks on recv, a timeout there reads as a disconnect
        return
    def loop(self):
        while True:
            self.readslot.acquire() #until Term has taken the previous read
            try:
                if incoming := self.sock.recv(self.sockbufsize):
                    pygame.event.post(pygame.event.Event(self.readevent, data=incoming))
                else:
                    break
            except:
                break
        if self.sock:
            pygame.event.post(pygame.event.Event(self.closeevent))
            self.sock = None
        return
    def write(self, data):
        if self.sock:
            try:
                self.sock.sendall(data)
            except OSError:
                self.sock = None
                pygame.event.post(pygame.event.Event(self.closeevent))
        return
    def close(self):
        if self.sock:
            sock = self.sock
            self.sock = None
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            sock.close()
            pygame.event.post(pygame.event.Event(self.closeevent))
            self.readslot.release() #a reader waiting for the slot wakes up and ends
        return
    def writable(self):
        #whether a write would leave without blocking, for senders that stream
        return bool(self.sock) and bool(select.select([], [self.sock], [], 0)[1])
    def describe(self):
        return f"tcp:{self.host}:{self.port}"
    def user(self, callno):
        print(f"Unimplemented endpoint user function {callno}.")
        return
