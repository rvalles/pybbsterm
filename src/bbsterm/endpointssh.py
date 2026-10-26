import os
import time
import ctypes
import ctypes.util
import select
import socket
import threading
from . import dirs
vp = ctypes.c_void_p
ubp = ctypes.POINTER(ctypes.c_ubyte)
SIGNATURES = {
    "ssh_version": (ctypes.c_char_p, [ctypes.c_int]), "ssh_new": (vp, []), "ssh_free": (None, [vp]), "ssh_options_set": (ctypes.c_int, [vp, ctypes.c_int, vp]),
    "ssh_set_blocking": (None, [vp, ctypes.c_int]), "ssh_connect": (ctypes.c_int, [vp]), "ssh_disconnect": (None, [vp]), "ssh_get_error": (ctypes.c_char_p, [vp]),
    "ssh_get_fd": (ctypes.c_int, [vp]), "ssh_get_poll_flags": (ctypes.c_int, [vp]), "ssh_session_is_known_server": (ctypes.c_int, [vp]),
    "ssh_session_update_known_hosts": (ctypes.c_int, [vp]), "ssh_get_server_publickey": (ctypes.c_int, [vp, ctypes.POINTER(vp)]),
    "ssh_get_publickey_hash": (ctypes.c_int, [vp, ctypes.c_int, ctypes.POINTER(ubp), ctypes.POINTER(ctypes.c_size_t)]),
    "ssh_get_fingerprint_hash": (vp, [ctypes.c_int, ubp, ctypes.c_size_t]), "ssh_string_free_char": (None, [vp]), "ssh_clean_pubkey_hash": (None, [ctypes.POINTER(ubp)]),
    "ssh_key_free": (None, [vp]), "ssh_key_type": (ctypes.c_int, [vp]), "ssh_key_type_to_char": (ctypes.c_char_p, [ctypes.c_int]),
    "ssh_userauth_none": (ctypes.c_int, [vp, ctypes.c_char_p]), "ssh_userauth_list": (ctypes.c_int, [vp, ctypes.c_char_p]),
    "ssh_userauth_password": (ctypes.c_int, [vp, ctypes.c_char_p, ctypes.c_char_p]), "ssh_userauth_kbdint": (ctypes.c_int, [vp, ctypes.c_char_p, ctypes.c_char_p]),
    "ssh_userauth_kbdint_getnprompts": (ctypes.c_int, [vp]), "ssh_userauth_kbdint_getprompt": (ctypes.c_char_p, [vp, ctypes.c_uint, ctypes.POINTER(ctypes.c_char)]),
    "ssh_userauth_kbdint_setanswer": (ctypes.c_int, [vp, ctypes.c_uint, ctypes.c_char_p]), "ssh_channel_new": (vp, [vp]), "ssh_channel_open_session": (ctypes.c_int, [vp]),
    "ssh_channel_request_pty_size_modes": (ctypes.c_int, [vp, ctypes.c_char_p, ctypes.c_int, ctypes.c_int, ctypes.c_char_p, ctypes.c_size_t]),
    "ssh_channel_request_shell": (ctypes.c_int, [vp]), "ssh_channel_write": (ctypes.c_int, [vp, ctypes.c_char_p, ctypes.c_uint32]),
    "ssh_channel_read_nonblocking": (ctypes.c_int, [vp, vp, ctypes.c_uint32, ctypes.c_int]), "ssh_channel_is_eof": (ctypes.c_int, [vp]), "ssh_channel_is_closed": (ctypes.c_int, [vp]),
    "ssh_channel_send_eof": (ctypes.c_int, [vp]), "ssh_channel_close": (ctypes.c_int, [vp]), "ssh_channel_free": (None, [vp]),
    "ssh_channel_select": (ctypes.c_int, [vp, vp, vp, vp]),
}
#libssh's values, hardcoded since its header is often not installed; its enums are positional and only ever appended to
(OPT_HOST, OPT_PORT, OPT_USER, OPT_KNOWNHOSTS, OPT_GLOBAL_KNOWNHOSTS, OPT_PROCESS_CONFIG) = (0, 1, 4, 8, 35, 38)
(SSH_OK, SSH_AGAIN, SSH_EOF, WRITE_PENDING) = (0, -2, -127, 0x08)
(AUTH_SUCCESS, AUTH_DENIED, AUTH_INFO, AUTH_AGAIN) = (0, 1, 3, 4)
(HOSTS_NOT_FOUND, HOSTS_UNKNOWN, HOSTS_OK, HOSTS_CHANGED, HOSTS_OTHER) = (-1, 0, 1, 2, 3)
METHODS = {0x1: "none", 0x2: "password", 0x4: "publickey", 0x8: "hostbased", 0x10: "keyboard-interactive", 0x20: "gssapi-with-mic"}
(METHOD_PASSWORD, METHOD_INTERACTIVE) = (0x2, 0x10)
#appended at the lowest preference: Synchronet's and Mystic's cryptlib offer only CBC ciphers, older boards only SHA-1; the exchange hash covers both KEXINITs, so no one can force these
LEGACY = [(15, "+aes128-cbc,aes256-cbc"), (16, "+aes128-cbc,aes256-cbc"), (24, "+diffie-hellman-group14-sha1,diffie-hellman-group-exchange-sha1"), (25, "+ssh-rsa"), (29, "+hmac-sha1"), (30, "+hmac-sha1")]
PTYMODES = bytes([3, 0, 0, 0, 8, 0]) #VERASE ^H, as Backspace sends, whatever terminal pybbsterm was started from
NOWAIT = (ctypes.c_long*2)() #a zero struct timeval
lib = None
def library():
    #loaded on first use: libssh is needed only for SSH, and is a separate install on some systems
    global lib
    if lib is None:
        try:
            handle = ctypes.CDLL(ctypes.util.find_library("ssh") or "libssh.so.4")
            for (name, (res, args)) in SIGNATURES.items():
                f = getattr(handle, name)
                (f.restype, f.argtypes) = (res, args)
        except (OSError, AttributeError) as e:
            raise OSError(f"SSH needs libssh 0.10 or later: {e}")
        if not handle.ssh_version(0x000a00):
            raise OSError(f"SSH needs libssh 0.10 or later, this is {handle.ssh_version(0).decode()}")
        lib = handle
    return lib
def printable(text):
    #what the server says goes on screen before its host key is checked: no escape sequences
    return "".join(c if " " <= c <= "~" else "?" for c in text)
class Abort(Exception):
    pass
class EndpointSSH(object):
    def __init__(self, **kwargs):
        if not all(key in kwargs for key in ("host", "port", "user")):
            raise ValueError()
        (self.host, self.port, self.login) = (kwargs["host"], kwargs["port"], kwargs["user"])
        self.password = kwargs.get("password")
        self.auth = kwargs.get("auth", "auto") #auto: none, then the password; none: the name alone; password: never none
        self.interactive = kwargs.get("interactive", True) #pybbsterm-xfer's line carries only the protocol, so no questions or messages there
        self.knownhosts = os.path.join(dirs.statedir(), "known_hosts")
        self.stage = "connecting" #then asking, up
        self.outq = bytearray()
        self.lock = threading.Lock()
        (self.wakeread, self.wakewrite) = socket.socketpair()
        self.wakeread.setblocking(False)
        self.closing = False
        self.drain = False
        self.backlog = False
        self.accepted = False
        self.error = None
        self.thread = None
        self.ready = threading.Event()
        self.ending = threading.Lock()
        self.ended = False
        return
    def open(self, deliver, closed):
        #deliver(data) returns once the data is taken; closed() comes once, at the end; one thread makes every libssh call, as libssh requires
        (self.deliver, self.closed) = (deliver, closed)
        self.lib = library()
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()
        if not self.interactive:
            self.ready.wait()
            if self.stage != "up":
                raise OSError(self.error)
        return
    def run(self):
        (s, ch) = (None, None)
        try:
            s = self.lib.ssh_new()
            ch = self.handshake(s)
            self.stage = "up"
            self.ready.set()
            self.pump(s, ch)
        except Abort as e:
            if e.args[0]:
                self.say(e.args[0]+(" The host key is remembered, so connecting again won't ask." if self.accepted else ""))
        except Exception: #the consumer gone, as a terminal that has quit
            pass
        self.ready.set()
        try:
            self.teardown(s, ch)
        except Exception:
            pass
        for sock in (self.wakeread, self.wakewrite): #nothing waits on them now; a late wake() finds them closed and lets it be
            sock.close()
        self.end()
        return
    def say(self, text):
        if self.interactive:
            self.deliver(b"\r\n"+printable(text).encode()+b"\r\n")
        else:
            self.error = printable(text)
        return
    def where(self):
        return f"{self.host}:{self.port}"
    def failure(self, s, what):
        return f"{what}: {printable(self.lib.ssh_get_error(s).decode(errors='replace')) or 'no answer'}"
    def wait(self, s, call, again=SSH_AGAIN):
        #a nonblocking call repeated as the socket allows, until it is done, the line is closed or the deadline passes
        while True:
            rc = call()
            if rc != again:
                return rc
            if self.closing:
                raise Abort(None)
            left = self.deadline-time.monotonic()
            if left <= 0:
                raise Abort(f"Timed out connecting to {self.where()} over SSH.")
            fd = self.lib.ssh_get_fd(s)
            if fd < 0:
                time.sleep(0.05)
                continue
            select.select([fd, self.wakeread], [fd] if self.lib.ssh_get_poll_flags(s) & WRITE_PENDING else [], [], min(left, 0.1))
            self.drainwake()
    def setopt(self, s, option, value):
        if isinstance(value, str):
            arg = ctypes.cast(ctypes.c_char_p(value.encode()), vp)
        elif isinstance(value, bool):
            arg = ctypes.cast(ctypes.pointer(ctypes.c_bool(value)), vp)
        else:
            arg = ctypes.cast(ctypes.pointer(ctypes.c_uint(value)), vp)
        return self.lib.ssh_options_set(s, option, arg)
    def handshake(self, s):
        L = self.lib
        self.deadline = time.monotonic()+20
        for (option, value) in ((OPT_HOST, self.host), (OPT_PORT, self.port), (OPT_USER, self.login), (OPT_PROCESS_CONFIG, False), (OPT_KNOWNHOSTS, self.knownhosts), (OPT_GLOBAL_KNOWNHOSTS, os.devnull)):
            if self.setopt(s, option, value) != SSH_OK: #never ~/.ssh/config, ~/.ssh/known_hosts or the system's
                raise Abort(self.failure(s, "Could not set up SSH"))
        for (option, value) in LEGACY: #a libssh that cannot take one still names the mismatch when connecting
            self.setopt(s, option, value)
        L.ssh_set_blocking(s, 0)
        if self.wait(s, lambda: L.ssh_connect(s)) != SSH_OK:
            raise Abort(self.failure(s, f"Could not connect to {self.where()} over SSH"))
        self.checkhost(s)
        self.authenticate(s)
        ch = L.ssh_channel_new(s)
        if not ch or self.wait(s, lambda: L.ssh_channel_open_session(ch)) != SSH_OK:
            raise Abort(self.failure(s, "Could not open an SSH session"))
        if self.wait(s, lambda: L.ssh_channel_request_pty_size_modes(ch, b"ansi", 80, 25, PTYMODES, len(PTYMODES))) != SSH_OK or self.wait(s, lambda: L.ssh_channel_request_shell(ch)) != SSH_OK:
            raise Abort(self.failure(s, "The board refused a terminal"))
        return ch
    def hostkey(self, s):
        L = self.lib
        key = vp()
        if L.ssh_get_server_publickey(s, ctypes.byref(key)) != SSH_OK:
            raise Abort(self.failure(s, "Could not read the host key"))
        (h, n) = (ubp(), ctypes.c_size_t())
        L.ssh_get_publickey_hash(key, 2, ctypes.byref(h), ctypes.byref(n)) #SSH_PUBLICKEY_HASH_SHA256
        p = L.ssh_get_fingerprint_hash(2, h, n)
        text = f"{(L.ssh_key_type_to_char(L.ssh_key_type(key)) or b'?').decode()} key fingerprint {ctypes.string_at(p).decode()}"
        L.ssh_string_free_char(p)
        L.ssh_clean_pubkey_hash(ctypes.byref(h))
        L.ssh_key_free(key)
        return text
    def checkhost(self, s):
        state = self.lib.ssh_session_is_known_server(s)
        if state == HOSTS_OK:
            return
        name = self.host if self.port == 22 else f"[{self.host}]:{self.port}"
        if state in (HOSTS_CHANGED, HOSTS_OTHER):
            raise Abort(f"WARNING: the host key of {self.where()} is not the one remembered in {self.knownhosts}, now {self.hostkey(s)}. Someone may be intercepting the connection. If the board really changed its key: ssh-keygen -R '{name}' -f {self.knownhosts}")
        if state not in (HOSTS_UNKNOWN, HOSTS_NOT_FOUND):
            raise Abort(self.failure(s, "Could not check the host key"))
        if not self.interactive:
            raise Abort(f"the host key of {self.where()} is not known yet ({self.hostkey(s)}); connect once with pybbsterm to accept it")
        self.ask(f"\r\nThe host key of {self.where()} is not known yet.\r\n{self.hostkey(s)}\r\nType yes to remember it and connect, or no: ".encode())
        os.makedirs(os.path.dirname(self.knownhosts), mode=0o700, exist_ok=True)
        if self.lib.ssh_session_update_known_hosts(s) != SSH_OK:
            raise Abort(self.failure(s, f"Could not write {self.knownhosts}"))
        self.accepted = True
        self.deadline = time.monotonic()+20
        return
    def ask(self, question):
        #only a line saying yes or no, typed once the question shows: a Kermit packet, an autotyped login or a key pressed early cannot answer
        while True:
            self.deliver(question)
            with self.lock:
                self.outq.clear()
            self.stage = "asking"
            line = b''
            while True:
                select.select([self.wakeread], [], [])
                self.drainwake()
                if self.closing:
                    raise Abort(None)
                with self.lock:
                    (typed, self.outq[:]) = (bytes(self.outq), b'')
                for c in typed:
                    if c in (8, 127) and line:
                        line = line[:-1]
                        self.deliver(b"\b \b")
                    elif c == 13:
                        break
                    elif b"yes".startswith(line+bytes([c])) or b"no".startswith(line+bytes([c])): #echoes nothing else, so an autotyped password never shows
                        line += bytes([c])
                        self.deliver(bytes([c]))
                else:
                    continue
                break
            self.stage = "connecting"
            if line == b"yes":
                self.deliver(b"\r\n")
                return
            if line == b"no":
                raise Abort("Not connecting; nothing was remembered.")
    def authenticate(self, s):
        L = self.lib
        password = self.password.encode() if self.password is not None else None #UTF-8, as RFC 4252 has it
        if self.auth == "password":
            if password is None:
                raise Abort("Password authentication needs a stored password: --save NAME --password")
            rc = self.wait(s, lambda: L.ssh_userauth_password(s, None, password), AUTH_AGAIN)
            methods = L.ssh_userauth_list(s, None)
            if rc == AUTH_DENIED and not methods & METHOD_PASSWORD and methods & METHOD_INTERACTIVE:
                rc = self.kbdint(s, password)
        else:
            rc = self.wait(s, lambda: L.ssh_userauth_none(s, None), AUTH_AGAIN)
            if rc == AUTH_SUCCESS:
                return
            methods = L.ssh_userauth_list(s, None)
            accepted = ", ".join(name for (bit, name) in METHODS.items() if methods & bit) or "nothing pybbsterm offers"
            if rc != AUTH_DENIED:
                raise Abort(self.failure(s, "SSH authentication failed"))
            if self.auth == "none":
                raise Abort(f"The board refused authentication by name alone; it accepts: {accepted}.")
            if password is None:
                raise Abort(f"The board wants a password ({accepted}): store it with --save NAME --password")
            if methods & METHOD_PASSWORD:
                rc = self.wait(s, lambda: L.ssh_userauth_password(s, None, password), AUTH_AGAIN)
            elif methods & METHOD_INTERACTIVE:
                rc = self.kbdint(s, password)
            else:
                raise Abort(f"The board accepts neither a password nor a name alone, only: {accepted}.")
        if rc != AUTH_SUCCESS:
            raise Abort(f"SSH authentication failed for {self.login} at {self.where()}.")
        return
    def kbdint(self, s, password):
        #hidden prompts get the password, shown ones the user; a second round of prompts means the password was refused
        L = self.lib
        rounds = 0
        while True:
            rc = self.wait(s, lambda: L.ssh_userauth_kbdint(s, None, None), AUTH_AGAIN)
            if rc != AUTH_INFO:
                return rc
            n = L.ssh_userauth_kbdint_getnprompts(s)
            rounds += 1 if n else 0
            if rounds > 1:
                return AUTH_DENIED
            for i in range(n):
                echo = ctypes.c_char()
                L.ssh_userauth_kbdint_getprompt(s, i, ctypes.byref(echo))
                L.ssh_userauth_kbdint_setanswer(s, i, self.login.encode() if echo.value != b'\x00' else password)
    def pump(self, s, ch):
        L = self.lib
        fd = L.ssh_get_fd(s)
        buf = ctypes.create_string_buffer(65536)
        while not self.closing:
            self.flush(s, ch)
            for stream in (0, 1): #stderr too: unread, it would fill the window and stall the channel
                n = L.ssh_channel_read_nonblocking(ch, buf, len(buf), stream)
                if n > 0:
                    self.deliver(ctypes.string_at(buf, n))
                    break
                if n < 0:
                    if n != SSH_EOF:
                        self.say(self.failure(s, "SSH connection lost"))
                    return
            else: #idle only once libssh holds nothing for either stream: reading one can take the other's data off the socket, out of select's sight
                if L.ssh_channel_is_eof(ch) or L.ssh_channel_is_closed(ch):
                    return
                ready = (vp*2)(ch, None)
                if L.ssh_channel_select(ready, None, None, NOWAIT) == SSH_OK and ready[0]:
                    continue
                select.select([fd, self.wakeread], [fd] if self.backlog else [], [])
                self.drainwake()
        return
    def flush(self, s, ch):
        #what the channel's window takes now; the rest waits for the window to open
        with self.lock:
            data = bytes(self.outq)
        if data:
            n = self.lib.ssh_channel_write(ch, data, len(data))
            if n < 0:
                raise Abort(self.failure(s, "SSH connection lost"))
            with self.lock:
                del self.outq[:n]
        self.backlog = bool(self.lib.ssh_get_poll_flags(s) & WRITE_PENDING)
        return
    def teardown(self, s, ch):
        L = self.lib
        if ch:
            if self.drain and self.stage == "up": #our last packet out, then a moment for the peer's EOF
                end = time.monotonic()+1
                while self.outq and time.monotonic() < end:
                    self.flush(s, ch)
                    select.select([L.ssh_get_fd(s)], [], [], 0.05)
                L.ssh_channel_send_eof(ch)
                buf = ctypes.create_string_buffer(65536)
                end = time.monotonic()+1
                while not L.ssh_channel_is_eof(ch) and not L.ssh_channel_is_closed(ch) and time.monotonic() < end:
                    n = L.ssh_channel_read_nonblocking(ch, buf, len(buf), 0)
                    if n > 0:
                        self.deliver(ctypes.string_at(buf, n))
                    elif n < 0:
                        break
                    else:
                        select.select([L.ssh_get_fd(s)], [], [], 0.05)
            L.ssh_channel_close(ch)
            L.ssh_channel_free(ch)
        if s:
            L.ssh_disconnect(s)
            L.ssh_free(s)
        return
    def drainwake(self):
        try:
            while self.wakeread.recv(4096):
                pass
        except BlockingIOError:
            pass
        return
    def wake(self):
        try:
            self.wakewrite.send(b"w")
        except OSError:
            pass
        return
    def end(self):
        with self.ending:
            (ended, self.ended) = (self.ended, True)
        if not ended:
            self.closed()
        return
    def write(self, data):
        #only queued: the owning thread sends it; before the session is up, only an answer to the host key question is wanted
        if self.stage in ("asking", "up") and not self.closing:
            with self.lock:
                self.outq += data
            self.wake()
        return
    def close(self, drain=False):
        if not self.closing:
            (self.drain, self.closing) = (drain, True)
            self.wake()
        self.end() #first: Term's closed callback releases a reader waiting in deliver, which the join would otherwise wait out
        if self.thread and self.thread is not threading.current_thread():
            self.thread.join(3 if drain else 1)
        return
    def writable(self):
        #whether a write would go out at once, for senders that stream
        return self.stage == "up" and not self.closing and len(self.outq) < 4096 and not self.backlog
    def describe(self):
        return f"ssh:{self.login}@{self.host}:{self.port}"
    def user(self, callno):
        print(f"Unimplemented endpoint user function {callno}.")
        return
