import pygame.fastevent
import serial
class EndpointSerial(object):
    reliable = False #a line may drop or garble bytes: transfers keep their acknowledgements
    def __init__(self, **kwargs):
        if (not "device" in kwargs) or (not "rate" in kwargs):
            raise ValueError()
        self.serialdev = kwargs['device']
        self.serialrate = kwargs['rate']
        return
    def setuploop(self, **kwargs):
        if (not "readevent" in kwargs) or (not "closeevent" in kwargs) or (not "readslot" in kwargs):
            raise ValueError()
        self.readevent = kwargs["readevent"]
        self.closeevent = kwargs["closeevent"]
        self.readslot = kwargs["readslot"]
        self.serial = serial.Serial(self.serialdev, self.serialrate, exclusive=True)
        return
    def loop(self):
        while True:
            self.readslot.acquire() #until Term has taken the previous read
            try:
                if incoming := self.serial.read(self.serial.in_waiting or 1):
                    pygame.event.post(pygame.event.Event(self.readevent, data=incoming))
                else:
                    break
            except:
                break
        if self.serial:
            pygame.event.post(pygame.event.Event(self.closeevent))
            self.serial = None
        return
    def write(self, data):
        if self.serial:
            try:
                self.serial.write(data)
            except OSError:
                self.serial = None
                pygame.event.post(pygame.event.Event(self.closeevent))
        return
    def close(self):
        if self.serial:
            serial = self.serial
            self.serial = None
            try:
                serial.cancel_read()
                serial.cancel_write()
            except OSError:
                pass
            serial.close()
            pygame.event.post(pygame.event.Event(self.closeevent))
            self.readslot.release() #a reader waiting for the slot wakes up and ends
        return
    def writable(self):
        return bool(self.serial) and self.serial.out_waiting < 4096 #room left in the output buffer
    def describe(self):
        return f"serial:{self.serialdev}@{self.serialrate}"
    def user(self, callno):
        print(f"Unimplemented endpoint user function {callno}.")
        return
