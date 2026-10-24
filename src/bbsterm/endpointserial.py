import serial
import threading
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
        return
    def open(self, deliver, closed):
        #deliver(data) returns once the data is taken, and what arrives meanwhile comes in the next read; closed() comes once, at the end
        (self.deliver, self.closed) = (deliver, closed)
        self.serial = serial.serial_for_url(self.serialdev, self.serialrate, exclusive=True, rtscts=self.flow == "rtscts", xonxoff=self.flow == "xonxoff") #a device, or a URL such as rfc2217://host:port, whose server is told the flow control
        threading.Thread(target=self.reader, args=(self.serial,), daemon=True).start()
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
    def end(self):
        with self.ending:
            (ended, self.ended) = (self.ended, True)
        if not ended:
            self.closed()
        return
    def write(self, data):
        if self.serial:
            try:
                self.serial.write(data)
            except OSError as e: #the reader ends the line, once it has delivered what came before
                self.error = self.error or str(e)
        return
    def close(self, drain=False):
        (port, self.serial) = (self.serial, None)
        if port:
            try:
                if drain: #the last packet out before the port goes
                    port.flush()
                if hasattr(port, "cancel_read"): #URL ports have none: closing ends their reads
                    port.cancel_read()
                    port.cancel_write()
            except OSError:
                pass
            port.close()
        self.end()
        return
    def writable(self):
        return bool(self.serial) and getattr(self.serial, "out_waiting", 0) < 4096 #room left in the output buffer; URL ports block in write instead
    def describe(self):
        return f"serial:{self.serialdev}@{self.serialrate}"+(f",{self.flow}" if self.flow != "none" else "")
    def user(self, callno):
        print(f"Unimplemented endpoint user function {callno}.")
        return
