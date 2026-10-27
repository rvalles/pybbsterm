import serial
import threading
import time
class EndpointSerial(object):
    def __init__(self, **kwargs):
        if (not "device" in kwargs) or (not "rate" in kwargs):
            raise ValueError()
        self.serialdev = kwargs['device']
        self.serialrate = kwargs['rate']
        self.flow = kwargs.get('flow', "none") #none, rtscts or xonxoff
        self.serial = None
        self.error = None #why the line ended, when the system said
        self.ending = threading.Lock()
        self.ended = False
        self.outq = bytearray() #written, for the writer to hand the port
        self.inflight = 0 #bytes in the writer's current write
        self.wake = threading.Condition()
        self.closing = False
        return
    def open(self, deliver, closed):
        #deliver(data) returns once the data is taken, and what arrives meanwhile comes in the next read; closed() comes once, at the end
        (self.deliver, self.closed) = (deliver, closed)
        self.serial = serial.serial_for_url(self.serialdev, self.serialrate, exclusive=True, rtscts=self.flow == "rtscts", xonxoff=self.flow == "xonxoff") #a device, or a URL such as rfc2217://host:port, whose server is told the flow control
        threading.Thread(target=self.reader, args=(self.serial,), daemon=True).start()
        threading.Thread(target=self.writer, args=(self.serial,), daemon=True).start()
        return
    def reader(self, port):
        try:
            while incoming := port.read(port.in_waiting or 1): #empty only after cancel_read, or once a URL port's connection ends
                self.deliver(incoming)
        except Exception as e: #a port unplugged, or closed under the read, which raises TypeError or SerialException
            if self.serial: #not our own close
                self.error = self.error or str(e)
        self.end()
        return
    def writer(self, port):
        #pyserial's write returns once the port has nearly emptied, never while flow control holds the line: it waits here, not in the protocols or the terminal
        while True:
            with self.wake:
                while not self.outq and not self.closing:
                    self.wake.wait()
                if not self.outq:
                    return
                (data, self.inflight) = (bytes(self.outq), len(self.outq))
                self.outq.clear()
            try:
                port.write(data)
            except Exception as e: #the reader ends the line, once it has delivered what came before
                if not self.closing:
                    self.error = self.error or str(e)
                self.inflight = 0
                return
            self.inflight = 0
    def end(self):
        with self.ending:
            (ended, self.ended) = (self.ended, True)
        if not ended:
            self.closed()
        return
    def write(self, data):
        if self.serial:
            with self.wake:
                self.outq += data
                self.wake.notify()
        return
    def close(self, drain=False):
        (port, self.serial) = (self.serial, None)
        if port:
            with self.wake:
                self.closing = True
                self.wake.notify()
            try:
                if drain: #the last packets out before the port goes, within 2 s: a peer holding CTS down would keep them, and the close after them, waiting for good
                    end = time.monotonic()+2
                    while (self.outq or self.inflight or getattr(port, "out_waiting", 0)) and time.monotonic() < end:
                        time.sleep(0.02)
                with self.wake:
                    self.outq.clear()
                if hasattr(port, "out_waiting"):
                    port.reset_output_buffer()
                    if port.out_waiting: #what the adapter already holds still waits for CTS, and the kernel's close would wait up to its closing_wait, 30 s for USB ports, so let it go
                        (port.rtscts, port.xonxoff) = (False, False)
                if hasattr(port, "cancel_read"): #URL ports have none: closing ends their reads and writes
                    port.cancel_read()
                    port.cancel_write()
            except Exception: #an OSError, or the termios.error that pyserial's POSIX port lets through
                pass
            port.close()
        self.end()
        return
    def writable(self):
        #room in what waits to leave: queued here, in the writer's write, and in the port's own buffer, which URL ports lack
        return bool(self.serial) and len(self.outq)+self.inflight+getattr(self.serial, "out_waiting", 0) < 4096
    def describe(self):
        return f"serial:{self.serialdev}@{self.serialrate}"+(f",{self.flow}" if self.flow != "none" else "")
    def user(self, callno):
        print(f"Unimplemented endpoint user function {callno}.")
        return
