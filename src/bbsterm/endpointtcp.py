import socket
import select
import threading
class EndpointTCP(object):
    def __init__(self, **kwargs):
        if (not "host" in kwargs) or (not "port" in kwargs):
            raise ValueError()
        self.host = kwargs["host"]
        self.port = kwargs["port"]
        self.sockbufsize = 16384
        self.sock = None
        self.eof = threading.Event()
        self.error = None #why the connection ended, when the system said
        self.ending = threading.Lock()
        self.ended = False
        return
    def open(self, deliver, closed):
        #deliver(data) returns once the data is taken, so a board sending faster than it is drawn is slowed by TCP; closed() comes once, at the end
        (self.deliver, self.closed) = (deliver, closed)
        self.sock = socket.create_connection((self.host, self.port), timeout=5)
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1) #packets and keystrokes leave at once, not held until the last one is acknowledged
        self.sock.settimeout(None) #the reader blocks on recv, where a timeout would read as a disconnect
        threading.Thread(target=self.reader, args=(self.sock,), daemon=True).start()
        return
    def reader(self, sock):
        try:
            while incoming := sock.recv(self.sockbufsize):
                self.deliver(incoming)
        except Exception as e: #the connection reset, the socket closed under the read, or the consumer gone, as a terminal that has quit
            if self.sock: #not our own close
                self.error = self.error or str(e)
        self.eof.set()
        self.end()
        return
    def end(self):
        with self.ending:
            (ended, self.ended) = (self.ended, True)
        if not ended:
            self.closed()
        return
    def write(self, data):
        if self.sock:
            try:
                self.sock.sendall(data)
            except OSError as e: #the reader ends the line, once it has delivered what the peer sent before going
                self.error = self.error or str(e)
        return
    def close(self, drain=False):
        (sock, self.sock) = (self.sock, None)
        if sock:
            if drain: #half-close and give the peer a moment: closing with its bytes unread resets the connection, which can take our last packet with it
                try:
                    sock.shutdown(socket.SHUT_WR)
                except OSError:
                    pass
                self.eof.wait(1)
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            sock.close()
        self.end()
        return
    def writable(self):
        #whether a write would leave without blocking, for senders that stream
        return bool(self.sock) and bool(select.select([], [self.sock], [], 0)[1])
    def describe(self):
        return f"tcp:{self.host}:{self.port}"
    def user(self, callno):
        print(f"Unimplemented endpoint user function {callno}.")
        return
