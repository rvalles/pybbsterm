import os
import select
import threading
class EndpointStdio(object):
    #the line is our own stdin and stdout, as when a BBS or another terminal runs us as an external protocol
    def __init__(self):
        self.live = False
        self.saved = None
        self.ending = threading.Lock()
        self.ended = False
        return
    def open(self, deliver, closed):
        (self.deliver, self.closed) = (deliver, closed)
        if os.name != "nt":
            os.set_blocking(0, True) #an inherited O_NONBLOCK would make reads and writes fail instead of waiting
            os.set_blocking(1, True)
            if os.isatty(0):
                import termios, tty
                self.saved = termios.tcgetattr(0)
                tty.setraw(0, termios.TCSANOW) #not the default TCSAFLUSH, which would discard what the peer has already sent
        self.live = True
        threading.Thread(target=self.reader, daemon=True).start() #daemon: nothing can unblock a read on fd 0
        return
    def reader(self):
        try:
            while data := os.read(0, 16384):
                self.deliver(data)
        except Exception: #EIO once a pty's other side is gone
            pass
        self.end()
        return
    def end(self):
        with self.ending:
            (ended, self.ended) = (self.ended, True)
        if not ended:
            self.closed()
        return
    def write(self, data):
        if self.live:
            try:
                view = memoryview(data)
                while view:
                    view = view[os.write(1, view):]
            except OSError: #the peer is going: write no more, and let the reader end the line once it has delivered what the peer sent last
                self.live = False
        return
    def writable(self):
        return self.live and (os.name == "nt" or bool(select.select([], [1], [], 0)[1])) #Windows selects only sockets
    def describe(self):
        return "stdio"
    def close(self, drain=False):
        self.live = False
        if self.saved:
            import termios
            termios.tcsetattr(0, termios.TCSANOW, self.saved)
            self.saved = None
        self.end()
        return
