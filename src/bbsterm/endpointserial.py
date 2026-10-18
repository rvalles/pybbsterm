import serial
import threading
class EndpointSerial(object):
    def __init__(self, **kwargs):
        if (not "device" in kwargs) or (not "rate" in kwargs):
            raise ValueError()
        self.serialdev = kwargs['device']
        self.serialrate = kwargs['rate']
        self.serial = None
        self.ending = threading.Lock()
        self.ended = False
        return
    def open(self, deliver, closed):
        #deliver(data) returns once the data is taken, and what arrives meanwhile comes in the next read; closed() comes once, at the end
        (self.deliver, self.closed) = (deliver, closed)
        self.serial = serial.Serial(self.serialdev, self.serialrate, exclusive=True)
        threading.Thread(target=self.reader, args=(self.serial,), daemon=True).start()
        return
    def reader(self, port):
        try:
            while incoming := port.read(port.in_waiting or 1): #empty only after cancel_read
                self.deliver(incoming)
        except Exception: #a port closed under the read raises TypeError or SerialException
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
        if self.serial:
            try:
                self.serial.write(data)
            except OSError:
                self.close()
        return
    def close(self, drain=False):
        (port, self.serial) = (self.serial, None)
        if port:
            try:
                if drain: #the last packet out before the port goes
                    port.flush()
                port.cancel_read()
                port.cancel_write()
            except OSError:
                pass
            port.close()
        self.end()
        return
    def writable(self):
        return bool(self.serial) and self.serial.out_waiting < 4096 #room left in the output buffer
    def describe(self):
        return f"serial:{self.serialdev}@{self.serialrate}"
    def user(self, callno):
        print(f"Unimplemented endpoint user function {callno}.")
        return
