import queue
import threading
class EndpointReplay(object):
    def __init__(self, **kwargs):
        if (not "path" in kwargs):
            raise ValueError()
        self.path = kwargs["path"]
        self.fh = None
        self.requests = queue.Queue()
        self.ending = threading.Lock()
        self.ended = False
        return
    def open(self, deliver, closed):
        (self.deliver, self.closed) = (deliver, closed)
        self.fh = open(self.path, "rb")
        threading.Thread(target=self.reader, args=(self.fh,), daemon=True).start() #user() comes from the terminal's loop, which a blocking deliver there would stall
        print("Replay log: Shift-F1 to F4 to advance 1, 4, 16, 64 characters respectively.")
        return
    def reader(self, fh):
        try:
            while (amount := self.requests.get()) is not None:
                data = fh.read(amount)
                print([hex(char) for char in data])
                if data:
                    self.deliver(data)
                if len(data) != amount: #the end of the log
                    break
        except Exception: #the log closed under a queued request, or the consumer gone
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
        return
    def close(self, drain=False):
        self.requests.put(None)
        if self.fh:
            self.fh.close()
        self.end()
        return
    def writable(self):
        return True
    def describe(self):
        return f"replay:{self.path}"
    def user(self, callno):
        if callno in (1, 2, 3, 4):
            self.requests.put({1: 1, 2: 4, 3: 16, 4: 64}[callno])
            return
        print(f"Unimplemented endpoint user function {callno}.")
        return
