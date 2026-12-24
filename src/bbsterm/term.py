import sys
try:
    import pygame
    import pygame.freetype
    pygame.IS_CE
except (ImportError, AttributeError) as e: #the original pygame lacks scrap.get_text, and uninstalling it deletes files it shares with pygame-ce
    sys.exit(f"pybbsterm needs pygame-ce, which conflicts with the original pygame: uninstall pygame if you have it, then install pygame-ce again ({e}).")
import threading
import time
import os
from . import dirs, xferlog
from .xferxmodem import XferXmodem, safename, freename
from .xferkermit import XferKermit, sendinit
from .sixel import Sixel, REGISTERS
class Term(object):
    CSI = '\x1b[' #ESC[
    caption = "pybbsterm (alt-x to quit)"
    pastelimit = 65536 #a larger paste is refused
    knownextensions = { #opt-in sequences beyond ANSI-BBS, by the names -x takes
        "defaultcolors": "SGR 39/49: default foreground and background",
        "underline": "SGR 4/24: underline on and off",
        "autowrap": "DECAWM, CSI ?7 h/l: wrapping at the right margin on and off",
        "cursor": "DECTCEM, CSI ?25 h/l: cursor shown and hidden",
        "column": "CHA, CSI n G: cursor to column n",
        "row": "VPA, CSI n d: cursor to row n",
        "tabs": "CHT, CSI n I: forward n tab stops",
    }
    finalextensions = {b'G': "column", b'd': "row", b'I': "tabs"}
    sgrextensions = {4: "underline", 24: "underline", 39: "defaultcolors", 49: "defaultcolors"}
    modeextensions = {7: "autowrap", 25: "cursor"}
    controlglyphs = { #CP437 pictures for the control-range bytes not executed as controls, which the codec decodes as C0
        0x01: '☺', 0x02: '☻', 0x03: '♥', 0x04: '♦', 0x05: '♣', 0x06: '♠', 0x0b: '♂', 0x0e: '♫', 0x0f: '☼',
        0x10: '►', 0x11: '◄', 0x12: '↕', 0x13: '‼', 0x14: '¶', 0x15: '§', 0x16: '▬', 0x17: '↨',
        0x18: '↑', 0x19: '↓', 0x1a: '→', 0x1c: '∟', 0x1d: '↔', 0x1e: '▲', 0x1f: '▼', 0x7f: '⌂'
        }
    overlayfgcolor = (255, 255, 255)
    overlaybgcolor = (0, 0, 128)
    overlayselcolor = (0, 168, 168)
    overlaybarcolor = (64, 64, 64)
    colortable = {
        'guess' : [
            [ #normal intensity
                (0, 0, 0), #black
                (160, 0, 0), #red
                (0, 160, 0), #green
                (160, 160, 0), #yellow
                (0, 0, 160), #blue
                (160, 0, 160), #magenta
                (0, 160, 160), #cyan
                (160, 160, 160), #white
                ],
            [ #bright intensity
                (80, 80, 80), #black
                (255, 0, 0), #red
                (0, 255, 0), #green
                (255, 255, 0), #yellow
                (0, 0, 255), #blue
                (255, 0, 255), #magenta
                (0, 255, 255), #cyan
                (255, 255, 255) #white
                ]
            ],
        'vga' : [
            [ #normal intensity
                (0, 0, 0), #black
                (170, 0, 0), #red
                (0, 170, 0), #green
                (170, 85, 0), #yellow
                (0, 0, 170), #blue
                (170, 0, 170), #magenta
                (0, 170, 170), #cyan
                (170, 170, 170) #white
                ],
            [ #bright intensity
                (85, 85, 85), #black
                (255, 85, 85), #red
                (85, 255, 85), #green
                (255, 255, 85), #yellow
                (85, 85, 255), #blue
                (255, 85, 255), #magenta
                (85, 255, 255), #cyan
                (255, 255, 255) #white
                ]
            ],
        'syncterm' : [
            [ #normal intensity
                (0, 0, 0), #black
                (168, 0, 0), #red
                (0, 168, 0), #green
                (168, 84, 0), #yellow
                (0, 0, 168), #blue
                (168, 0, 168), #magenta
                (0, 168, 168), #cyan
                (168, 168, 168) #white
                ],
            [ #bright intensity
                (84, 84, 84), #black
                (255, 84, 84), #red
                (84, 255, 84), #green
                (255, 255, 84), #yellow
                (84, 84, 255), #blue
                (255, 84, 255), #magenta
                (84, 255, 255), #cyan
                (255, 255, 255) #white
                ]
            ],
        'amber' : [
            [ #normal intensity
                (16, 16, 0), #black
                (224, 224, 72), #red
                (224, 224, 72), #green
                (224, 224, 72), #yellow
                (224, 224, 72), #blue
                (224, 224, 72), #magenta
                (224, 224, 72), #cyan
                (224, 224, 72), #white
                ],
            [ #bright intensity
                (64, 64, 16), #black
                (255, 255, 128), #red
                (255, 255, 128), #green
                (255, 255, 128), #yellow
                (255, 255, 128), #blue
                (255, 255, 128), #magenta
                (255, 255, 128), #cyan
                (255, 255, 128), #white
                ]
            ]
        }
    def __init__(self, **kwargs):
        pygame.init()
        pygame.freetype.init()
        pygame.display.set_caption(self.caption)
        self.encoding = "cp437"
        self.glyphs = [self.controlglyphs.get(byte) or bytes([byte]).decode(self.encoding) for byte in range(256)] #what each byte draws, looked up rather than decoded per byte
        self.bell = "stdout"
        #self.bell = False
        self.cols = 80
        self.rows = 25
        self.eolwrap = True
        self.cursorvisible = True
        self.underline = False
        self.cursorx = 1 #column is 1-indexed
        self.cursory = 1 #row is 1-indexed
        self.cursorsavedx = None
        self.cursorsavedy = None
        self.escape = False
        self.setcolorscheme('vga')
        self.blink = False
        self.bright = False
        self.readevent = pygame.event.custom_type()
        self.closeevent = pygame.event.custom_type()
        self.readslot = threading.Semaphore(0) #one read in flight: deliver() waits on it until the loop has drawn the read, so a board sending faster than we draw is slowed by TCP, not queued as events
        self.controlsequence = False
        self.controlsequencedata = b''
        self.controlsequencecmdseen = set()
        self.controlsequenceunhandled = set()
        self.lastglyph = None #the graphic character REP repeats, while nothing else has come since
        self.controlstring = None #"params", "sixel" or "skip" inside ESC P or ESC _ ... ESC \
        self.controlstringparams = bytearray()
        self.controlstringesc = False #the last chunk ended in an ESC inside the string
        self.sixel = True
        self.extensions = set() #names from knownextensions, all off by default
        self.repeat = True #REP, which ANSI-BBS2 defines; --no-repeat keeps to the original spec
        self.sixelscrolling = True #DECSDM reset
        self.sixelimage = None
        self.capture = False
        self.endpoint = False
        self.linelabel = None #the directory entry's name or the line's description, from attach on
        self.scale = 1
        self.xfer = False
        self.overlay = None
        self.overlaydir = "."
        self.overlayentries = []
        self.overlaysel = 0
        self.overlaytop = 0
        self.overlayfilesel = 0
        self.overlayfiletop = 0
        self.overlaysurface = None
        self.overlaypicked = []
        self.overlaymarked = set()
        self.overlaychoices = []
        self.overlaymode = "send"
        self.overlaytext = ""
        self.overlaypurpose = None
        self.overlaystamp = None
        self.overlayreceive = None
        self.transferpeer = "-"
        self.overlayxfer = None
        self.autodownload = False #start a Kermit receive when a Send-Init shows up in the output
        self.transferlog = None #--transfer-log's file, instead of the state directory's transfers.log
        self.prefixing = "all" #which control bytes Kermit sends prefix: --prefixing, or the directory entry's
        self.kermitwindow = None #the Kermit window to state, --window or the entry's; None for the protocol's own
        self.outputtail = b''
        self.timerevent = pygame.event.custom_type()
        self.bbsentry = None
        self.autotyped = False
        self.autotypequeue = b''
        self.autotypeevent = pygame.event.custom_type()
        self.pasteevent = pygame.event.custom_type()
        self.pasteplan = None
        self.pastequeue = []
        self.pastetotal = 0
        self.pastesent = 0.0
        self.lastoutput = 0.0
        self.heldkey = None
        self.heldmod = 0
        self.heldtext = ""
        self.mutedkey = None #a key pressed while an overlay was open, or one that stopped a paste: its text, repeats included, must not reach the board
        self.keyrepeatable = False
        self.keyrepeatdelay = 500
        self.keyrepeatinterval = 50
        self.keyrepeatevent = pygame.event.custom_type() #pygame's own repeat arrives untranslated under sdl2-compat
        self.overlayprotocols = [
            ("YMODEM, falling back to XMODEM", "ymodem-fallback"),
            ("YMODEM, no fallback", "ymodem"),
            ("YMODEM-G", "ymodem-g"),
            ("XMODEM (auto)", None),
            ("XMODEM-1K", "xmodem-1k"),
            ("XMODEM (plain)", "xmodem"),
            ("Kermit", "kermit"),
            ("Kermit streaming", "kermit-stream"),
            ("Kermit RESEND, resume an interrupted upload", "kermit-resend")
            ]
        self.receiveprotocols = [
            ("auto (kermit/y/xmodem)", None),
            ("YMODEM only", "ymodem"),
            ("YMODEM-G only", "ymodem-g"),
            ("XMODEM-1K only", "xmodem-1k"),
            ("XMODEM-CRC only", "xmodem-crc"),
            ("XMODEM checksum only", "xmodem"),
            ("Kermit only", "kermit"),
            ("Kermit GET from a Kermit server", "kermit-get"),
            ("Kermit REGET, resume from a Kermit server", "kermit-reget")
            ]
        return
    def linechoices(self, choices):
        #XON/XOFF flow control swallows the bytes 0x11 and 0x13, which X/YMODEM sends raw: over it only Kermit, which prefixes them
        if getattr(self.endpoint, "flow", None) != "xonxoff":
            return choices
        return [(label, protocol) for (label, protocol) in choices if protocol and protocol.startswith("kermit")]
    def setbbsentry(self, entry):
        self.bbsentry = entry
        return
    def attach(self, endpoint):
        self.endpoint = endpoint
        self.autotyped = False
        try:
            endpoint.open(self.deliver, self.lineclosed)
        except OSError as e:
            print(f"\nCould not connect: {e}")
            self.endpoint = False
            return False
        self.linelabel = self.bbsentry["name"] if self.bbsentry else endpoint.describe()
        self.showcaption()
        return True
    def deliver(self, data):
        #from the endpoint's reader: returns once the loop has drawn this read
        pygame.event.post(pygame.event.Event(self.readevent, data=data))
        self.readslot.acquire()
        return
    def lineclosed(self):
        pygame.event.post(pygame.event.Event(self.closeevent))
        self.readslot.release() #a reader still waiting in deliver() ends, even once the loop has stopped drawing
        return
    def setkeyboardtranslator(self, translator):
        self.keyboardtranslator = translator
        return
    def setwindowmode(self, x, y):
        self.screen = pygame.display.set_mode((x, y))
        return
    def adjusttofont(self):
        #a bitmap font's cell is its strike, a scalable one's its advance by ascender plus descender; padded, every glyph is placed from the ascender, so all share a baseline, a rounding row below cropped
        self.font.pad = True
        strikes = {size: (height, width) for (size, height, width, ppemx, ppemy) in self.font.get_sizes()}
        if strikes:
            (self.fonty, self.fontx) = strikes[self.font.size[0] if type(self.font.size) is tuple else self.font.size]
        else:
            self.fontx = round(self.font.get_metrics("#")[0][4])
            self.fonty = self.font.get_sized_ascender()-self.font.get_sized_descender()
        self.surfacex = self.cols*self.fontx
        self.surfacey = self.rows*self.fonty
        self.setwindowmode(self.surfacex*self.scale, self.surfacey*self.scale)
        self.surface = pygame.Surface((self.surfacex, self.surfacey))
        self.cell = pygame.Surface((self.fontx, self.fonty))
        return
    def setfontbypath(self, fontpath, fontsize):
        if fontsize:
            self.font = pygame.freetype.Font(fontpath, fontsize)
        else:
            self.font = pygame.freetype.Font(fontpath)
        if not self.font.fixed_width:
            print(f"Font {str(self.font)} is not fixed width.")
            return None
        self.adjusttofont()
        return str(self.font)
    def setcolorscheme(self, scheme):
        if not scheme in self.colortable:
            return list(self.colortable.keys())
        self.color = self.colortable[scheme]
        self.fgcolordefault = len(self.color[0])-1
        self.bgcolordefault = 0
        self.fgcolor = self.fgcolordefault
        self.bgcolor = self.bgcolordefault
        return scheme
    def getfgcolor(self):
        if self.bright:
            return self.color[1][self.fgcolor]
        else:
            return self.color[0][self.fgcolor]
    def getbgcolor(self):
        if self.blink: #nothing blinks here: the bit selects the bright background instead, as the spec allows
            return self.color[1][self.bgcolor]
        return self.color[0][self.bgcolor]
    def getcursorx(self):
        return self.fontx*(self.cursorx-1)
    def getcursory(self):
        return self.fonty*(self.cursory-1)
    def getcursorcolor(self): 
        #return (255, 192, 192)
        return self.getfgcolor()
    def processcontrol(self, cmd, data):
        (glyph, self.lastglyph) = (self.lastglyph, None) #REP repeats only a graphic character received right before it
        params = data.rstrip(bytes(range(0x20, 0x30))) #intermediate bytes trail the parameter bytes
        private = params[:1] in (b'<', b'=', b'>', b'?') #ANSI-BBS leaves these extensions to other documents
        if any(byte < 0x30 for byte in params) or (not private and any(byte > 0x3b for byte in params)):
            print(f"CS illegal sequence: {data} cmd: {cmd}") #intermediate before a parameter, or <=>? after a digit
            return
        if private and self.sixel and params == data and self.sixelcontrol(cmd, params):
            return
        if private and params == data and self.decmode(cmd, params):
            return
        if private or params != data or b':' in params: #legal but not implemented: extension, intermediate bytes or colon subvalues
            self.logunhandled(cmd, data)
            return
        if cmd in b'ABCD@LMPSTXZ' or (cmd == b'b' and self.repeat) or self.finalextensions.get(cmd) in self.extensions: #sequences taking a single count
            params = data.split(b';')
            if len(params) != 1:
                self.logunhandled(cmd, data)
                return
            p1 = min(max(int(params[0]), 1), max(self.cols, self.rows)) if params[0] else 1 #0 means 1, as in ECMA-48; the cap keeps pixel offsets in range
            (x, y) = (self.getcursorx(), self.getcursory())
            if cmd == b'A': #Cursor Up
                self.cursory = max(self.cursory-p1, 1)
            elif cmd == b'B': #Cursor Down
                self.cursory = min(self.cursory+p1, self.rows)
            elif cmd == b'C': #Cursor Right
                self.cursorx = min(self.cursorx+p1, self.cols)
            elif cmd == b'D': #Cursor Left
                self.cursorx = max(self.cursorx-p1, 1)
            elif cmd == b'@': #Insert Character
                self.shiftregion(x, y, self.surfacex-x, self.fonty, p1*self.fontx, 0)
            elif cmd == b'P': #Delete Character
                self.shiftregion(x, y, self.surfacex-x, self.fonty, -p1*self.fontx, 0)
            elif cmd == b'L': #Insert Line
                self.shiftregion(0, y, self.surfacex, self.surfacey-y, 0, p1*self.fonty)
            elif cmd == b'M': #Delete Line
                self.shiftregion(0, y, self.surfacex, self.surfacey-y, 0, -p1*self.fonty)
            elif cmd == b'S': #Scroll Up
                self.shiftregion(0, 0, self.surfacex, self.surfacey, 0, -p1*self.fonty)
            elif cmd == b'T': #Scroll Down
                self.shiftregion(0, 0, self.surfacex, self.surfacey, 0, p1*self.fonty)
            elif cmd == b'X': #Erase Character, the surface edge stops it at the end of the line
                self.surface.fill(color=self.getbgcolor(), rect=(x, y, p1*self.fontx, self.fonty))
            elif cmd == b'Z': #Cursor Backward Tabulation, to the previous 8-column stop but not past column 1
                self.cursorx = max(((self.cursorx-2)//8-p1+1)*8+1, 1)
            elif cmd == b'G': #Cursor Character Absolute, an extension
                self.cursorx = min(p1, self.cols)
            elif cmd == b'd': #Line Position Absolute, an extension
                self.cursory = min(p1, self.rows)
            elif cmd == b'I': #Cursor Forward Tabulation, an extension: the stops HT uses
                self.cursorx = min((self.cursorx-1)//8*8+1+8*p1, self.cols)
            elif cmd == b'b' and glyph: #Repeat, from ANSI-BBS2; the cap suffices, as ncurses repeats within a line
                for _ in range(p1):
                    self.drawglyph(glyph)
            return
        if cmd == b'H' or cmd == b'f': #Cursor Position
            params = data.split(b';')
            if len(params) > 2:
                self.logunhandled(cmd, data)
                return
            p1 = int(params[0]) if params[0] else 1
            p2 = int(params[1]) if len(params) == 2 and params[1] else 1
            self.cursory = min(max(p1, 1), self.rows)
            self.cursorx = min(max(p2, 1), self.cols)
            return
        if cmd == b'J': #Erase in Page
            params = data.split(b';')
            if len(params) > 1:
                self.logunhandled(cmd, data)
                return
            if len(params[0]):
                p1 = int(params[0])
            else:
                p1 = 0
            if p1 == 0: #Erase from the current position to the end of the screen.
                self.surface.fill(color=self.getbgcolor(), rect=(self.getcursorx(), self.getcursory(), self.fontx*self.cols, self.fonty))
                self.surface.fill(color=self.getbgcolor(), rect=(0, self.fonty*self.cursory, self.fontx*self.cols, self.fonty*(self.rows-self.cursory)))
                return
            if p1 == 1: #Erase from the start of the screen to the current position.
                self.surface.fill(color=self.getbgcolor(), rect=(0, 0, self.fontx*self.cols, self.getcursory()))
                self.surface.fill(color=self.getbgcolor(), rect=(0, self.getcursory(), self.fontx*self.cursorx, self.fonty))
                return
            if p1 == 2: #Erase entire screen
                self.cursorx = 1
                self.cursory = 1
                self.surface.fill(color=self.getbgcolor())
                return
            self.logunhandled(cmd, data)
            return
        if cmd == b'K': #Erase in Line
            params = data.split(b';')
            if len(params) > 1:
                self.logunhandled(cmd, data)
                return
            if len(params[0]):
                p1 = int(params[0])
            else:
                p1 = 0
            if p1 == 0: #Erase from the current position to the end of the line.
                self.surface.fill(color=self.getbgcolor(), rect=(self.getcursorx(), self.getcursory(), self.fontx*self.cols, self.fonty))
                return
            if p1 == 1: #Erase from the current position to the start of the line.
                self.surface.fill(color=self.getbgcolor(), rect=(0, self.getcursory(), self.fontx*self.cursorx, self.fonty))
                return
            if p1 == 2: #Erase entire line
                self.surface.fill(color=self.getbgcolor(), rect=(0, self.getcursory(), self.fontx*self.cols, self.fonty))
                return
            self.logunhandled(cmd, data)
            return
        if cmd == b'm': #Select Graphic Rendition
            params = data.split(b';')
            if not len(params[0]):
                params[0] = b'0'
            values = iter(params)
            for param in values:
                pX = int(param) if param else 0
                if pX == 0: #Default attribute, white on black
                    self.blink = False
                    self.bright = False
                    self.underline = False
                    self.fgcolor = self.fgcolordefault
                    self.bgcolor = self.bgcolordefault
                    continue
                if pX == 1: #Bright Intensity
                    self.bright = True
                    continue
                if pX == 5 or pX == 6: #Blink, slow or fast
                    self.blink = True
                    continue
                if pX == 7: #Negative Image - Reverses FG and BG	
                    self.fgcolor, self.bgcolor = self.bgcolor, self.fgcolor
                    continue
                if pX == 8: #Concealed characters. Sets the FG to the BG
                    self.fgcolor = self.bgcolor
                    self.bright = False #the bg attribute carries no intensity bit
                    continue
                if pX == 2 or pX == 22: #Dim or Normal intensity: there is no dim state, so both clear bright
                    self.bright = False
                    continue
                if pX == 25: #Steady (not blinking)
                    self.blink = False
                    continue
                if pX == 38 or pX == 48: #extended colour, not ANSI-BBS: skip its arguments so they are not read as attributes
                    self.logunhandled(cmd, param)
                    selector = next(values, b'')
                    for _ in range({5: 1, 2: 3}.get(int(selector or 0), 0)): #5;index or 2;r;g;b
                        next(values, None)
                    continue
                if pX >= 30 and pX <= 37: #Set foreground color
                    self.fgcolor = pX%10
                    continue
                if pX >= 40 and pX <= 47: #Set background color
                    self.bgcolor = pX%10
                    continue
                if pX == 39 and "defaultcolors" in self.extensions: #Default foreground color, an extension
                    self.fgcolor = self.fgcolordefault
                    continue
                if pX == 49 and "defaultcolors" in self.extensions: #Default background color, an extension
                    self.bgcolor = self.bgcolordefault
                    continue
                if pX in (4, 24) and "underline" in self.extensions: #Underline on or off, an extension
                    self.underline = pX == 4
                    continue
                self.logunhandled(cmd, param, f"-x {self.sgrextensions[pX]}" if pX in self.sgrextensions else None) #per value, since the rest of the list still applies
            return
        if cmd == b'n': #Device Status Report
            params = data.split(b';')
            if len(params) != 1:
                self.logunhandled(cmd, data)
                return
            p1 = int(params[0]) if params[0] else 0
            if p1 == 6: #Request active cursor position
                if self.endpoint: #a read can still land after a failed send posted the close event
                    response = self.CSI + str(self.cursory) + ';' + str(self.cursorx) + 'R'
                    self.endpoint.write(response.encode(self.encoding))
                return
            self.logunhandled(cmd, data)
            return
        if cmd == b's': #Save Current Cursor Position
            if len(data):
                self.logunhandled(cmd, data)
                return
            self.cursorsavedx = self.cursorx
            self.cursorsavedy = self.cursory
            return
        if cmd == b'u': #Restore Cursor Position
            if len(data):
                self.logunhandled(cmd, data)
                return
            if self.cursorsavedx is not None: #with nothing saved the cursor stays, per the spec
                self.cursorx = self.cursorsavedx
                self.cursory = self.cursorsavedy
            return
        name = self.finalextensions.get(cmd)
        hint = f"-x {name}" if name else "due to --no-repeat" if cmd == b'b' else None
        self.logunhandled(cmd, data, hint if not data or data.isdigit() else None) #hint only at a form the switch would take
        return
    def logunhandled(self, cmd, data, hint=None):
        if (cmd, data) not in self.controlsequenceunhandled and len(self.controlsequenceunhandled) < 256: #legal sequences are ignored; log each distinct one once, the first 256, as a board picks them
            self.controlsequenceunhandled.add((cmd, data))
            print(f"CS unhandled: ESC[{data.decode(self.encoding)}{cmd.decode(self.encoding)}" + (f" ({hint})" if hint else ""))
            if len(self.controlsequenceunhandled) == 256:
                print("CS unhandled: 256 distinct ones logged, no more will be")
        return
    def decmode(self, cmd, params):
        #CSI ? n;... h/l: applies the modes whose extension is on, then logs any left once, naming the -x that would take them
        if params[:1] != b'?' or cmd not in (b'h', b'l'):
            return False
        values = params[1:].split(b';')
        if not all(value.isdigit() for value in values):
            return False
        left = []
        for value in map(int, values):
            name = self.modeextensions.get(value)
            if name not in self.extensions:
                left.append(name)
            elif value == 7:
                self.eolwrap = cmd == b'h'
            else:
                self.cursorvisible = cmd == b'h'
        if left:
            names = [name for name in self.knownextensions if name in left]
            self.logunhandled(cmd, params, f"-x {','.join(names)}" if names else None)
        return True
    def shiftregion(self, x, y, w, h, dx, dy):
        self.surface.set_clip((x, y, w, h))
        self.surface.scroll(dx, dy) #confined to the clip, and the vacated strip keeps its old pixels
        if dx:
            self.surface.fill(color=self.getbgcolor(), rect=(x if dx > 0 else x+w+dx, y, abs(dx), h))
        if dy:
            self.surface.fill(color=self.getbgcolor(), rect=(x, y if dy > 0 else y+h+dy, w, abs(dy)))
        self.surface.set_clip(None)
        return
    def sixelcontrol(self, cmd, params):
        #the queries and the mode that come with sixel; any other private sequence stays unhandled
        values = params[1:].split(b';')
        if not all(value.isdigit() or not value for value in values):
            return False
        values = [int(value) if value else 0 for value in values]
        if params[:1] == b'?' and cmd in b'hl' and values == [80]: #DECSDM: set turns sixel scrolling off
            self.sixelscrolling = cmd == b'l'
            return True
        if params[:1] == b'<' and cmd == b'c' and values == [0]: #CTerm Device Attributes: 4 is pixel operations, sixel among them
            response = "<0;4c"
        elif params[:1] == b'?' and cmd == b'S' and len(values) > 1: #XTSMGRAPHICS: item, action
            (item, action) = values[:2]
            if action not in (1, 2, 3, 4):
                response = f"?{item};2;0S"
            elif item == 1: #colour registers, a fixed count
                response = f"?1;0;{REGISTERS}S"
            elif item == 2: #sixel geometry, always the whole screen
                response = f"?2;0;{self.surfacex};{self.surfacey}S"
            else:
                response = f"?{item};1;0S"
        else:
            return False
        if self.endpoint: #a read can still land after a failed send posted the close event
            self.endpoint.write((self.CSI+response).encode(self.encoding))
        return True
    def startsixel(self):
        params = [int(param) if param else 0 for param in self.controlstringparams.split(b';')]
        (x, y) = (self.getcursorx(), self.getcursory()) if self.sixelscrolling else (0, 0) #with scrolling off the image sits at the top left
        self.sixelimage = Sixel(self.surface, x, y, params, self.getfgcolor(), self.getbgcolor(), self.sixelscroll, self.sixelscrolling)
        self.controlstring = "sixel"
        return
    def sixelscroll(self, pixels):
        rows = -(-pixels//self.fonty) #whole text rows, so text stays on its grid
        self.shiftregion(0, 0, self.surfacex, self.surfacey, 0, -rows*self.fonty)
        return rows*self.fonty
    def endcontrolstring(self):
        if self.sixelimage:
            bottom = self.sixelimage.finish()
            self.sixelimage = None
            if self.sixelscrolling: #the column stays where the image started
                self.cursory = min(bottom//self.fonty+1, self.rows)
        self.controlstring = None
        return
    def processcontrolstring(self, data):
        #consumes a DCS, APC or OSC string up to its ST, or an OSC's BEL, and returns what follows
        if self.controlstringesc:
            self.controlstringesc = False
            data = b'\x1b'+data
        start = 0
        if self.controlstring == "params":
            for (i, byte) in enumerate(data):
                if (48 <= byte <= 57 or byte == 59) and len(self.controlstringparams) < 64: #digits and ;
                    self.controlstringparams.append(byte)
                    continue
                if byte == 113: #q introduces sixel
                    self.startsixel()
                    start = i+1
                else:
                    self.controlstring = "skip"
                    start = i
                break
            else:
                return b''
        end = data.find(b'\x1b', start)
        if self.controlstring == "osc" and 0 <= (bel := data.find(b'\x07', start)) and (end < 0 or bel < end): #xterm's other terminator
            self.endcontrolstring()
            return data[bel+1:]
        if self.sixelimage:
            self.sixelimage.feed(data[start:end] if end >= 0 else data[start:])
        if end < 0:
            return b''
        if end+1 == len(data): #ST split across chunks
            self.controlstringesc = True
            return b''
        self.endcontrolstring()
        return data[end+2:] if data[end+1] == 0x5c else data[end:] #any other ESC ends the string and starts a sequence
    def processoutput(self, data):
        packet = None
        if self.autodownload and not self.xfer: #a Kermit Send-Init in the output starts a download, as C-Kermit's SET TERMINAL AUTODOWNLOAD
            tail = self.outputtail+data
            at = sendinit(tail)
            if at is None:
                self.outputtail = tail[-95:] #a Send-Init is 96 bytes at most, and may be split across reads
            else:
                (packet, data) = (tail[at:], data[:max(at-len(self.outputtail), 0)])
                self.outputtail = b''
        while data: #a DCS or APC string can start mid-chunk and run on across chunks
            data = self.processcontrolstring(data) if self.controlstring else self.processtext(data)
        if packet:
            (ox, oy, w, h) = self.overlayrect()
            self.overlaysurface = pygame.Surface((w, h))
            self.overlaystamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
            self.startkermit(packet)
        return
    def processtext(self, data):
        for (i, byte) in enumerate(data):
            if not byte: #NUL
                continue
            if self.controlsequence:
                if byte >= 0x40 and byte <= 0x7e:
                    cmd = byte.to_bytes(1, byteorder='big')
                    self.controlsequence = False
                    self.controlsequencecmdseen.add(cmd)
                    self.processcontrol(cmd, self.controlsequencedata)
                    self.controlsequencedata = b''
                    continue
                if byte >= 0x20 and byte <= 0x3f: #parameter/intermediate bytes
                    if len(self.controlsequencedata) >= 64: #should not happen: no real sequence is this long
                        print(f"CS discarded, too long: {self.controlsequencedata}")
                        self.controlsequence = False
                        self.controlsequencedata = b''
                        continue
                    self.controlsequencedata += byte.to_bytes(1, byteorder='big')
                    continue
                print(f"CS aborted by byte: {byte.to_bytes(1, byteorder='big')} data: {self.controlsequencedata}")
                self.controlsequence = False
                self.controlsequencedata = b''
                self.lastglyph = None #part of a control function came last
                #no continue: the aborting byte is processed normally below
            if self.escape:
                self.escape = False
                if byte == ord('['):
                    self.controlsequence = True
                    continue
                self.lastglyph = None #a two-byte function, a control string or ESC ESC
                if byte == 0x5d: #OSC, which ANSI-BBS lacks: hosts send titles and shell marks, systemd's 3008 at every prompt, never meant as text
                    self.controlstring = "osc"
                    return data[i+1:]
                if self.sixel and byte in (0x50, 0x5f): #DCS frames sixel; APC frames SyncTERM's pixel operations, which the sixel reply also advertises
                    self.controlstring = "params" if byte == 0x50 else "skip"
                    self.controlstringparams = bytearray()
                    return data[i+1:]
                if byte != 0x1b:
                    if byte < 0x40 or byte > 0x7e: #legal two-byte functions are ignored silently, illegal ones made known
                        print(f"Illegal escape sequence: ESC {byte.to_bytes(1, byteorder='big')}")
                    continue
            if byte == 0x1b:
                self.escape = True
                continue
            self.lastglyph = None #a C0 control ends what REP may repeat; a glyph sets it again below
            if byte == 10:
                if self.cursory == self.rows:
                    self.surface.scroll(0, -self.fonty)
                    self.surface.fill(color=self.getbgcolor(), rect=(0, self.fonty*(self.rows-1), self.fontx*self.cols, self.fonty*self.rows))
                    continue
                self.cursory += 1
                continue
            if byte == 12:
                self.cursorx = 1
                self.cursory = 1
                self.surface.fill(color=self.getbgcolor())
                continue
            if byte == 13:
                self.cursorx = 1
                continue
            if byte == 8:
                self.cursorx = max(1,self.cursorx-1)
                continue
            if byte == 9: #HT: fixed stops every 8 columns, stops at the right margin
                self.cursorx = min((self.cursorx-1)//8*8+9, self.cols)
                continue
            if byte == 7:
                if self.bell == "stdout":
                    print("BELL!!!"+'\a')
                else:
                    print("BELL!!!")
                continue
            char = self.glyphs[byte]
            self.drawglyph(char)
            self.lastglyph = char
        return b''
    def drawglyph(self, char):
        (x, y) = (self.getcursorx(), self.getcursory())
        self.cell.fill(self.getbgcolor()) #drawn into a surface of the screen's own format, whose edges crop it: a rendered glyph has per-pixel alpha, which every blit would have to convert, and render_to ignores clipping
        self.font.render_to(self.cell, (0, 0), char, fgcolor=self.getfgcolor(), bgcolor=self.getbgcolor())
        self.surface.blit(self.cell, (x, y))
        if self.underline:
            h = max(1, self.fonty//16)
            self.surface.fill(color=self.getfgcolor(), rect=(x, y+self.fonty-h, self.fontx, h))
        if self.eolwrap:
            self.cursorx += 1
            if self.cursorx > self.cols: #wrap
                self.cursorx = 1
                if self.cursory == self.rows:
                    self.surface.scroll(0, -self.fonty)
                    self.surface.fill(color=self.getbgcolor(), rect=(0, self.fonty*(self.rows-1), self.fontx*self.cols, self.fonty*self.rows))
                else:
                    self.cursory += 1
        else:
            self.cursorx = min(self.cursorx+1, self.cols)
        return
    def capturetoggle(self):
        if self.capture:
            self.capture.close()
            print(f"Capture finished, file: {self.capture.name}.")
            self.capture = None
        else:
            directory = os.path.join(dirs.statedir(), "captures")
            os.makedirs(directory, mode=0o700, exist_ok=True) #captures hold whatever the board sent, private mail included
            self.capture = open(os.path.join(directory, f"capture_{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}_{self.transfersource()}.log"), "wb")
            print(f"Capture started, file: {self.capture.name}.")
        self.showcaption()
        return
    def showcaption(self):
        #the board and its state first, as taskbars cut titles short
        parts = [self.linelabel] if self.linelabel else []
        if self.linelabel and not self.endpoint:
            parts.append("closed")
        if self.capture:
            parts.append("capturing")
        if self.pastequeue:
            parts.append(f"pasting {self.pastetotal-len(self.pastequeue)} of {self.pastetotal}, any key stops")
        pygame.display.set_caption(" - ".join([*parts, self.caption]))
        return
    def processkeyboardinput(self, key, mod, text=""):
        self.keyrepeatable = False #set by the actions that are meant to repeat while the key is held
        if self.autotypequeue:
            self.autotypequeue = b''
            pygame.time.set_timer(self.autotypeevent, 0)
            print("\nAutotype cancelled.")
        if self.pastequeue: #the key that stops a paste goes no further, as an Enter would send what came so far
            self.stoppaste("Paste stopped.")
            self.mutedkey = key
            return
        if mod & pygame.KMOD_ALT:
            if key==ord('x'):
                pygame.event.post(pygame.event.Event(pygame.QUIT))
                return
        if self.overlay:
            self.processoverlayinput(key, mod)
            return
        if mod & pygame.KMOD_CTRL:
            if key==pygame.K_PLUS or key==pygame.K_KP_PLUS or key==pygame.K_PAGEUP:
                self.scale += 1
                print(f"Output scale: {self.scale}x")
                self.setwindowmode(self.surfacex*self.scale, self.surfacey*self.scale)
                return
            if key==pygame.K_MINUS or key==pygame.K_KP_MINUS or key==pygame.K_PAGEDOWN:
                self.scale = max(self.scale-1, 1)
                print(f"Output scale: {self.scale}x")
                self.setwindowmode(self.surfacex*self.scale, self.surfacey*self.scale)
                return
        if self.endpoint:
        #special keys with local meaning
            if key==pygame.K_PRINT:
                self.capturetoggle()
                return
            if mod & pygame.KMOD_ALT and not self.xfer:
                if key==ord('s'):
                    self.openfilepicker()
                    return
                if key==ord('l'):
                    self.startautotype()
                    return
                if key==ord('r'):
                    self.openreceivepicker()
                    return
                if key==ord('v'):
                    self.openpaste()
                    return
            if mod & pygame.KMOD_SHIFT:
                if key==pygame.K_ESCAPE:
                    self.endpoint.close()
                    return
                elif key==pygame.K_F1:
                    self.keyrepeatable = True
                    self.endpoint.user(1)
                    return
                elif key==pygame.K_F2:
                    self.keyrepeatable = True
                    self.endpoint.user(2)
                    return
                elif key==pygame.K_F3:
                    self.keyrepeatable = True
                    self.endpoint.user(3)
                    return
                elif key==pygame.K_F4:
                    self.keyrepeatable = True
                    self.endpoint.user(4)
                    return
                elif key==pygame.K_F12:
                    self.capturetoggle()
                    return
                elif key==pygame.K_INSERT and not self.xfer:
                    self.openpaste()
                    return
            #rest of events go to keyb translator
            if data := self.keyboardtranslator.translate(key, mod, text):
                self.keyrepeatable = True
                self.sendtext(data)
                return
        return
    def sendtext(self, text):
        #typed characters go out in the session encoding; ones it lacks are refused
        (data, refused) = (b'', '')
        for char in text:
            try:
                data += char.encode(self.encoding)
            except UnicodeEncodeError:
                refused += char
        if refused:
            print(f"Cannot send {refused!r}: {self.encoding} has no such character")
        if data:
            self.endpoint.write(data)
        return
    def openpaste(self):
        #Alt+V or Shift+Insert: the clipboard's text, cleaned up, waits in an overlay for confirmation
        self.pasteplan = self.preparepaste(pygame.scrap.get_text())
        (ox, oy, w, h) = self.overlayrect()
        self.overlaysurface = pygame.Surface((w, h))
        self.overlay = "paste"
        return
    def preparepaste(self, text):
        #CR between lines and none at the end, nor for trailing lines with nothing left; control characters and what the session encoding lacks are dropped; tabs become spaces, as Synchronet takes TAB for Enter at most prompts
        plan = dict(empty=not text, stripped=0, dropped=0, tabs=0, trimmed=False, preview=[], chunks=[], lines=0, size=0)
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        plan["trimmed"] = text.endswith("\n")
        (lines, size) = ([], 0)
        for line in text.rstrip("\n").split("\n"):
            kept = ""
            for char in line:
                if size+len(kept) > self.pastelimit: #certainly too large: the rest need not be cleaned
                    break
                if char == "\t":
                    plan["tabs"] += 1
                    kept += char
                elif ord(char) < 0x20 or ord(char) == 0x7f:
                    plan["stripped"] += 1
                else:
                    try:
                        char.encode(self.encoding)
                        kept += char
                    except UnicodeEncodeError:
                        plan["dropped"] += 1
            lines.append(kept.expandtabs(8)) #after the stripping, so columns count only what is sent
            size += len(lines[-1])+1
            if size > self.pastelimit+1: #the last line's CR, counted above, is never sent
                plan["size"] = size
                return plan
        while lines and not lines[-1]:
            lines.pop()
            plan["trimmed"] = True
        plan["preview"] = lines[:100] #more than the overlay can show
        for (i, line) in enumerate(lines):
            data = line.encode(self.encoding)+(b'\r' if i < len(lines)-1 else b'')
            plan["chunks"] += [data[j:j+256] for j in range(0, len(data), 256)] #long lines go in pieces, each waiting for quiet
        plan["lines"] = len(lines) if plan["chunks"] else 0
        plan["size"] = sum(len(chunk) for chunk in plan["chunks"])
        return plan
    def pastesendable(self):
        return bool(self.pasteplan["chunks"]) and self.pasteplan["size"] <= self.pastelimit
    def renderpaste(self, h, cols):
        plan = self.pasteplan
        count = lambda n, word: f"{n} {word}"+("" if n == 1 else "s")
        if plan["size"] > self.pastelimit:
            (title, notes, hint) = ("Too large to paste", [f"Over the {xferlog.formatsize(self.pastelimit)} limit."], " Any key: close ")
        elif not plan["chunks"]:
            (title, notes, hint) = ("Nothing to paste", ["The clipboard holds no text." if plan["empty"] else "Nothing is left once cleaned up."], " Any key: close ")
        else:
            notes = [f"{count(plan['lines'], 'line')}, {xferlog.formatsize(plan['size'])}, at least {xferlog.formatduration(0.15*(len(plan['chunks'])-1))}"]
            if plan["stripped"]:
                notes.append(f"{count(plan['stripped'], 'control character')} stripped")
            if plan["dropped"]:
                notes.append(f"{count(plan['dropped'], 'character')} {self.encoding} lacks dropped")
            if plan["tabs"]:
                notes.append(f"{count(plan['tabs'], 'tab')} expanded to spaces")
            if plan["trimmed"]:
                notes.append("Trailing line break removed")
            if plan["lines"] > 50 or plan["size"] > 2048:
                notes.append("Long: the board has to keep up")
            (title, hint) = ("Paste the clipboard?", " Enter: send  Esc: cancel ")
        self.overlaydrawtext(2*self.fontx, self.fonty, title, self.overlayfgcolor, self.overlaybgcolor)
        for (i, note) in enumerate(notes):
            self.overlaydrawtext(2*self.fontx, (3+i)*self.fonty, note[:cols], self.overlayfgcolor, self.overlaybgcolor)
        if self.pastesendable():
            first = 4+len(notes)
            for (i, line) in enumerate(plan["preview"][:h//self.fonty-1-first]):
                y = (first+i)*self.fonty
                self.overlaysurface.fill(color=self.overlaybarcolor, rect=(2*self.fontx, y, cols*self.fontx, self.fonty))
                if line:
                    self.overlaydrawtext(2*self.fontx, y, line[:cols], self.overlayfgcolor, self.overlaybarcolor)
        self.overlaydrawtext(2*self.fontx, h-self.fonty, hint, self.overlaybgcolor, self.overlayfgcolor)
        return
    def startpaste(self):
        self.pastequeue = list(self.pasteplan["chunks"])
        self.pastetotal = len(self.pastequeue)
        self.closeoverlay()
        self.sendpastechunk()
        if self.pastequeue:
            pygame.time.set_timer(self.pasteevent, 50)
        return
    def sendpastechunk(self):
        self.endpoint.write(self.pastequeue.pop(0))
        self.pastesent = time.monotonic()
        if self.pastequeue:
            self.showcaption()
        else:
            self.stoppaste(None)
        return
    def pastetick(self):
        #the next piece goes once the board has been quiet for 150 ms, or after 2 s of steady output
        if self.xfer:
            self.stoppaste("Paste stopped: a transfer started.")
            return
        now = time.monotonic()
        if now-max(self.lastoutput, self.pastesent) >= 0.15 or now-self.pastesent >= 2:
            self.sendpastechunk()
        return
    def stoppaste(self, note):
        self.pastequeue = []
        pygame.time.set_timer(self.pasteevent, 0)
        self.showcaption()
        if note:
            print(f"\n{note}")
        return
    def startautotype(self):
        if not self.bbsentry:
            print("\nNo BBS directory entry for this connection.")
            return
        if self.autotyped:
            print("\nAlready autotyped once for this connection.")
            return
        login = self.bbsentry.get("login")
        if not login:
            print(f"\nNo login stored for {self.bbsentry['name']}.")
            return
        sequence = login+"\r"
        password = self.bbsentry.get("password")
        if password:
            sequence += password+"\r"
        try:
            queue = sequence.encode(self.encoding)
        except UnicodeEncodeError: #which characters is not said, as they may be the password's
            print(f"\nCannot autotype for {self.bbsentry['name']}: the stored login or password has characters {self.encoding} lacks.")
            return
        self.autotyped = True
        self.autotypequeue = queue
        self.sendautotypebyte()
        return
    def sendautotypebyte(self):
        if not self.endpoint or not self.autotypequeue:
            self.autotypequeue = b''
            return
        byte = self.autotypequeue[:1]
        self.autotypequeue = self.autotypequeue[1:]
        self.endpoint.write(byte)
        if not self.autotypequeue:
            return
        if byte == b'\r':
            delay = self.bbsentry.get("linedelay", 1000)
        else:
            delay = self.bbsentry.get("chardelay", 200)
        pygame.time.set_timer(self.autotypeevent, max(delay, 1), loops=1) #0 would disable the timer
        return
    def processoverlayinput(self, key, mod):
        if self.overlay == "paste":
            if not self.pastesendable():
                self.closeoverlay()
            elif key==pygame.K_RETURN or key==pygame.K_KP_ENTER:
                self.startpaste()
            elif key==pygame.K_ESCAPE:
                self.closeoverlay()
            return
        if self.overlay == "transfer":
            if not self.xfer: #finished or cancelled, waiting to be dismissed
                self.closeoverlay()
                return
            if key==pygame.K_ESCAPE or (key==ord('c') and mod & pygame.KMOD_ALT):
                self.xfer.cancel()
                self.xfer = None
                print("\nTransfer cancelled.")
                self.closeoverlay()
            return
        if self.overlay == "nameprompt": #characters arrive as TEXTINPUT, see loop()
            if key==pygame.K_BACKSPACE:
                self.keyrepeatable = True
                self.overlaytext = self.overlaytext[:-1]
            elif key==pygame.K_RETURN or key==pygame.K_KP_ENTER:
                self.acceptname()
            elif key==pygame.K_ESCAPE:
                self.rejectname()
            return
        if self.overlay == "filepicker":
            count = len(self.overlayentries)
        else:
            count = len(self.overlaychoices)
        if key==pygame.K_SPACE and self.overlay == "filepicker" and count: #mark or unmark a file, then move on like Down
            (name, isdir) = self.overlayentries[self.overlaysel]
            if not isdir:
                self.overlaymarked ^= {self.overlaypath(name)}
            key = pygame.K_DOWN
        if key==pygame.K_UP or key==pygame.K_DOWN:
            self.keyrepeatable = True
            if key==pygame.K_UP:
                self.overlaysel = max(self.overlaysel-1, 0)
            else:
                self.overlaysel = min(self.overlaysel+1, max(count-1, 0))
            self.overlaytop = min(self.overlaytop, self.overlaysel)
            self.overlaytop = max(self.overlaytop, self.overlaysel-self.overlayvisiblerows()+1)
            return
        if key==pygame.K_ESCAPE:
            if self.overlay == "protocolpicker" and self.overlaymode == "send":
                self.overlay = "filepicker"
                self.overlaysel = self.overlayfilesel
                self.overlaytop = self.overlayfiletop
            else:
                self.closeoverlay()
            return
        if key==pygame.K_RETURN or key==pygame.K_KP_ENTER:
            if not count:
                return
            if self.overlay == "protocolpicker" and self.overlaymode == "receive":
                self.choosereceive(self.overlaysel)
                return
            if self.overlay == "protocolpicker":
                self.starttransfer(self.overlaysel)
                if self.xfer:
                    self.overlay = "transfer"
                else:
                    self.closeoverlay()
                return
            (name, isdir) = self.overlayentries[self.overlaysel]
            if isdir:
                self.overlaydir = os.path.normpath(os.path.join(self.overlaydir, name))
                self.refreshoverlaylisting()
                self.overlaysel = 0
                self.overlaytop = 0
                return
            self.overlaypicked = sorted(self.overlaymarked) or [self.overlaypath(name)]
            if len(self.overlaypicked) == 1:
                self.overlaychoices = self.linechoices(self.overlayprotocols)
            else: #XMODEM carries a single file
                self.overlaychoices = self.linechoices([(f"YMODEM batch, {len(self.overlaypicked)} files", "ymodem"), (f"YMODEM-G batch, {len(self.overlaypicked)} files", "ymodem-g"), (f"Kermit batch, {len(self.overlaypicked)} files", "kermit"), (f"Kermit streaming batch, {len(self.overlaypicked)} files", "kermit-stream")])
            self.overlayfilesel = self.overlaysel
            self.overlayfiletop = self.overlaytop
            self.overlay = "protocolpicker"
            self.overlaysel = 0
            self.overlaytop = 0
        return
    def overlaypath(self, name):
        return os.path.normpath(os.path.join(self.overlaydir, name))
    def overlayrect(self):
        w = 50*self.fontx
        h = 15*self.fonty
        return ((self.surfacex-w)//2, (self.surfacey-h)//2, w, h)
    def overlayvisiblerows(self):
        #box height minus two border rows, a title row and a separator row
        return self.overlayrect()[3]//self.fonty-4
    def overlaydrawtext(self, x, y, text, fgcolor, bgcolor):
        textsurface, textrect = self.font.render(text, fgcolor=fgcolor, bgcolor=bgcolor)
        self.overlaysurface.blit(textsurface, (x, y), (0, 0, textsurface.get_width(), self.fonty))
        return
    def renderoverlay(self):
        (ox, oy, w, h) = self.overlayrect()
        cols = w//self.fontx-4
        self.overlaysurface.fill(color=self.overlayfgcolor)
        self.overlaysurface.fill(color=self.overlaybgcolor, rect=(self.fontx, self.fonty, w-2*self.fontx, h-2*self.fonty))
        if self.overlay == "transfer":
            self.rendertransfer(cols)
            return
        if self.overlay == "paste":
            self.renderpaste(h, cols)
            return
        if self.overlay == "nameprompt":
            self.renderprompt(h, cols)
            return
        if self.overlay == "filepicker":
            title = f"Send file: {self.overlaydir}"
            if self.overlaymarked:
                title += f" [{len(self.overlaymarked)} marked]"
            if len(title) > cols:
                title = "..."+title[3-cols:]
            rows = [("* " if self.overlaypath(name) in self.overlaymarked else "  ")+name+("/" if isdir else "") for (name, isdir) in self.overlayentries]
            hint = " Enter: send  Space: mark  Esc: cancel "
        elif self.overlaymode == "receive":
            title = "Receive: choose protocol"
            rows = [label for (label, forceprotocol) in self.overlaychoices]
            hint = " Enter: start  Esc: cancel "
        else:
            title = "Choose protocol"
            rows = [label for (label, forceprotocol) in self.overlaychoices]
            hint = " Enter: send  Esc: back "
        self.overlaydrawtext(2*self.fontx, self.fonty, title, self.overlayfgcolor, self.overlaybgcolor)
        self.overlaydrawtext(2*self.fontx, h-self.fonty, hint, self.overlaybgcolor, self.overlayfgcolor) #on the bottom border
        for i in range(self.overlaytop, min(len(rows), self.overlaytop+self.overlayvisiblerows())):
            y = (3+i-self.overlaytop)*self.fonty
            if i == self.overlaysel:
                self.overlaysurface.fill(color=self.overlayselcolor, rect=(2*self.fontx, y, cols*self.fontx, self.fonty))
                self.overlaydrawtext(2*self.fontx, y, rows[i][:cols], self.overlaybgcolor, self.overlayselcolor)
            else:
                self.overlaydrawtext(2*self.fontx, y, rows[i][:cols], self.overlayfgcolor, self.overlaybgcolor)
        return
    def rendertransfer(self, cols):
        xfer = self.overlayxfer
        if xfer.starttime:
            elapsed = (xfer.endtime or time.monotonic())-xfer.starttime
        else:
            elapsed = 0
        if elapsed > 0:
            rate = xfer.acked/elapsed
        else:
            rate = 0
        if rate > 0 and xfer.size and xfer.acked < xfer.size:
            eta = xferlog.formatduration((xfer.size-xfer.acked)/rate)
        else:
            eta = "--:--"
        if xfer.size is None: #XMODEM receives carry no size
            fraction = None
        elif xfer.size:
            fraction = xfer.acked/xfer.size
        else:
            fraction = 1
        name = os.path.basename(xfer.path) or "waiting for the sender"
        if xfer.filecount and xfer.filecount > 1:
            name += f" ({min(xfer.fileindex+1, xfer.filecount)} of {xfer.filecount})"
        if self.xfer:
            hint = "Esc or Alt+C to cancel"
        else:
            hint = "Press any key to dismiss"
        lines = {
            1: f"{'Sending' if xfer.action == 'send' else 'Receiving'}: {name}",
            2: f"Protocol: {xfer.protocol}",
            3: f"Status: {xfer.status}",
            6: f"{xferlog.formatsize(xfer.acked)} received" if fraction is None else f"{xferlog.formatsize(xfer.acked)} of {xferlog.formatsize(xfer.size)} ({fraction*100:.0f}%)",
            7: f"{xferlog.formatsize(rate)}/s  elapsed {xferlog.formatduration(elapsed)}  ETA {eta}",
            8: f"Errors: {xfer.errors}",
            11: hint,
            }
        if xfer.action == "receive":
            lines[4] = f"Into: {xfer.destination}" if len(xfer.destination) <= cols-6 else f"Into: ...{xfer.destination[9-cols:]}"
        for (row, text) in lines.items():
            self.overlaydrawtext(2*self.fontx, row*self.fonty, text[:cols], self.overlayfgcolor, self.overlaybgcolor)
        if fraction is not None:
            self.overlaysurface.fill(color=self.overlaybarcolor, rect=(2*self.fontx, 5*self.fonty, cols*self.fontx, self.fonty))
            self.overlaysurface.fill(color=self.overlayselcolor, rect=(2*self.fontx, 5*self.fonty, int(cols*self.fontx*fraction), self.fonty))
        return
    def refreshoverlaylisting(self):
        entries = []
        if os.path.abspath(self.overlaydir) != os.sep:
            entries.append(("..", True))
        try:
            for name in sorted(os.listdir(self.overlaydir)):
                if name.startswith('.'):
                    continue
                entries.append((name, os.path.isdir(os.path.join(self.overlaydir, name))))
        except OSError as e:
            print(f"\nCould not list {self.overlaydir}: {e}")
        self.overlayentries = entries
        return
    def openfilepicker(self):
        (ox, oy, w, h) = self.overlayrect()
        self.overlaysurface = pygame.Surface((w, h))
        self.overlaydir = "."
        self.overlaymode = "send"
        self.overlaymarked = set()
        self.refreshoverlaylisting()
        self.overlay = "filepicker"
        self.overlaysel = 0
        self.overlaytop = 0
        return
    def closeoverlay(self):
        pygame.time.set_timer(self.timerevent, 0)
        self.pasteplan = None
        self.overlay = None
        self.overlaysurface = None
        self.overlayxfer = None
        return
    def starttransfer(self, index):
        (label, forceprotocol) = self.overlaychoices[index]
        self.transferpeer = self.endpoint.describe()
        kwargs = dict(paths=self.overlaypicked, action="send", endpoint=self.endpoint, logger=self.logtransfer, prefixing=self.prefixing, window=self.kermitwindow)
        if forceprotocol:
            kwargs["forceprotocol"] = forceprotocol
        try:
            self.xfer = (XferKermit if forceprotocol and forceprotocol.startswith("kermit") else XferXmodem)(**kwargs)
        except OSError as e:
            print(f"\nCould not open a file for sending: {e}")
            return
        self.overlayxfer = self.xfer
        #rate and ETA must keep ticking between remote events, and while stalled
        pygame.time.set_timer(self.timerevent, 250)
        return
    def openreceivepicker(self):
        (ox, oy, w, h) = self.overlayrect()
        self.overlaysurface = pygame.Surface((w, h))
        self.overlaymode = "receive"
        self.overlaychoices = self.linechoices(self.receiveprotocols)
        self.overlay = "protocolpicker"
        self.overlaysel = 0
        self.overlaytop = 0
        return
    def choosereceive(self, index):
        (label, forceprotocol) = self.overlaychoices[index]
        self.overlaystamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
        self.overlayreceive = forceprotocol
        if forceprotocol in (None, "ymodem", "ymodem-g", "kermit"): #these name their own files; auto offers a name only if XMODEM turns up
            self.startreceive(None)
            return
        if forceprotocol in ("kermit-get", "kermit-reget"): #a server has to be told which file
            self.overlaypurpose = "get"
            self.overlaytext = ""
            self.overlay = "nameprompt"
            return
        self.overlaypurpose = "start"
        self.overlaytext = f"{self.overlaystamp}_{self.transfersource()}.bin"
        self.overlay = "nameprompt"
        return
    def startreceive(self, name):
        self.transferpeer = self.endpoint.describe()
        cls = XferKermit if self.overlayreceive and self.overlayreceive.startswith("kermit") else XferXmodem
        self.xfer = cls(action="receive", endpoint=self.endpoint, forceprotocol=self.overlayreceive, directory=os.getcwd(), stamp=self.overlaystamp, source=self.transfersource(), name=name, logger=self.logtransfer, window=self.kermitwindow)
        self.overlayxfer = self.xfer
        self.overlay = "transfer"
        pygame.time.set_timer(self.timerevent, 250) #drives the receiver's timeouts as well as the display
        return
    def startkermit(self, data):
        #a Kermit sender found by auto or by autodownload: carry on from its Send-Init
        self.transferpeer = self.endpoint.describe()
        self.xfer = XferKermit(action="receive", endpoint=self.endpoint, directory=os.getcwd(), stamp=self.overlaystamp, source=self.transfersource(), logger=self.logtransfer, window=self.kermitwindow)
        self.overlayxfer = self.xfer
        self.overlay = "transfer"
        pygame.time.set_timer(self.timerevent, 250)
        done = self.xfer.processrecv(data)
        self.shownotes()
        if done:
            self.endtransfer()
        return
    def shownotes(self):
        #Kermit's account of the negotiation goes to the console, with the other transfer messages
        while getattr(self.xfer, "notes", None):
            print(self.xfer.notes.pop(0))
        return
    def renderprompt(self, h, cols):
        if self.overlaypurpose == "start":
            (title, where, hint) = ("Name the file to receive:", os.path.join(os.getcwd(), self.overlaystamp[:6]), " Enter: start  Esc: back ")
        elif self.overlaypurpose == "get":
            (title, where, hint) = ("Remote file to resume:" if self.overlayreceive == "kermit-reget" else "Remote file to get:", os.path.join(os.getcwd(), self.overlaystamp[:6], f"{self.overlaystamp}_{self.transfersource()}"), " Enter: ask the server  Esc: back ")
        else:
            (title, where, hint) = ("Received. Rename the file?", os.path.dirname(self.overlayxfer.path), " Enter: rename  Esc: keep ")
        shown = self.overlaytext[1-cols:]
        self.overlaydrawtext(2*self.fontx, self.fonty, title, self.overlayfgcolor, self.overlaybgcolor)
        self.overlaysurface.fill(color=self.overlaybarcolor, rect=(2*self.fontx, 3*self.fonty, cols*self.fontx, self.fonty))
        if shown:
            self.overlaydrawtext(2*self.fontx, 3*self.fonty, shown, self.overlayfgcolor, self.overlaybarcolor)
        self.overlaysurface.fill(color=self.overlayselcolor, rect=((2+len(shown))*self.fontx, 3*self.fonty, self.fontx, self.fonty)) #cursor
        where = f"Into: {where}" if len(where) <= cols-6 else f"Into: ...{where[9-cols:]}"
        self.overlaydrawtext(2*self.fontx, 5*self.fonty, where, self.overlayfgcolor, self.overlaybgcolor)
        self.overlaydrawtext(2*self.fontx, h-self.fonty, hint, self.overlaybgcolor, self.overlayfgcolor)
        return
    def acceptname(self):
        if self.overlaypurpose == "start":
            self.startreceive(self.overlaytext.strip() or None)
        elif self.overlaypurpose == "get":
            if self.overlaytext.strip():
                self.startreceive(self.overlaytext.strip())
        else:
            self.renamereceived(self.overlaytext.strip())
            self.overlay = "transfer"
        return
    def rejectname(self):
        if self.overlaypurpose in ("start", "get"):
            self.overlay = "protocolpicker"
        else: #keep the name it was saved under
            self.overlay = "transfer"
        return
    def renamereceived(self, text):
        xfer = self.overlayxfer
        if not text or safename(text) == os.path.basename(xfer.path):
            return
        target = freename(os.path.dirname(xfer.path), safename(text))
        try:
            os.rename(xfer.path, target)
        except OSError as e:
            print(f"\nCould not rename {xfer.path}: {e}")
            return
        self.writetransferlog(dict(time=xferlog.isotime(time.time()), dir="rename", local=os.path.abspath(xfer.path), to=os.path.abspath(target)))
        xfer.path = target
        return
    def endtransfer(self):
        xfer = self.xfer
        self.xfer = None
        if xfer.action == "receive" and xfer.namedbydefault and xfer.status == "Complete" and self.overlay == "transfer": #auto found XMODEM: offer a name now
            self.overlaypurpose = "rename"
            self.overlaytext = os.path.basename(xfer.path)
            self.overlay = "nameprompt"
        if xfer.action == "receive" and xfer.handoff == "kermit" and self.overlay == "transfer": #auto found Kermit: its Send-Init is in the leftover
            self.startkermit(xfer.leftover)
            return
        if xfer.leftover: #bytes after the transfer's end, such as the BBS's next message
            self.processoutput(xfer.leftover)
        return
    def transfersource(self):
        if self.bbsentry:
            label = self.bbsentry["name"]
        else:
            (kind, rest) = self.endpoint.describe().split(":", 1)
            label = rest.rsplit(":", 1)[0].rpartition("@")[2] if kind in ("tcp", "ssh") else os.path.basename(rest.split("@")[0])
        return "".join(c if c.isalnum() or c in "._-" else "_" for c in label)[:40] or "bbs"
    def logtransfer(self, record):
        self.writetransferlog(xferlog.filefields(record, self.transferpeer, self.bbsentry["name"] if self.bbsentry else None))
        return
    def writetransferlog(self, fields):
        line = xferlog.line(fields)
        print(f"\nTransfer log: {line}")
        try:
            xferlog.append(line, self.transferlog)
        except OSError as e: #a log that cannot be written must not end the session
            print(f"Could not write the transfer log: {e}")
        return
    def loop(self):
        while True:
            event = pygame.event.wait()
            if event.type==pygame.QUIT:
                print("QUIT event received.")
                if self.endpoint:
                    self.endpoint.close()
                break
            if event.type==self.readevent:
                self.lastoutput = time.monotonic()
                if self.capture:
                    self.capture.write(event.data)
                if self.xfer: #transfer bytes never reach processtext, so whatever escape was unfinished before is over
                    (self.lastglyph, self.escape, self.controlsequence, self.controlsequencedata, self.controlstring, self.controlstringesc, self.sixelimage) = (None, False, False, b'', None, False, None)
                    done = self.xfer.processrecv(event.data)
                    self.shownotes()
                    if done:
                        self.endtransfer()
                else:
                    self.processoutput(event.data)
                self.readslot.release()
            if event.type==self.autotypeevent:
                self.sendautotypebyte()
            if event.type==self.pasteevent and self.pastequeue:
                self.pastetick()
            if event.type==self.timerevent and self.xfer and self.xfer.tick(): #receive timeouts
                self.endtransfer()
            if event.type==pygame.TEXTINPUT and self.overlay == "nameprompt":
                self.overlaytext = (self.overlaytext+event.text)[:200]
            elif event.type==pygame.TEXTINPUT and not self.overlay and self.endpoint and self.mutedkey is None and not (self.heldkey and self.heldmod & (pygame.KMOD_CTRL | pygame.KMOD_ALT)): #typed characters, a held key's repeats included; under Ctrl or Alt, AltGr too in SDL 2, the key press has sent its own
                self.sendtext(event.text)
            if event.type==self.closeevent:
                why = getattr(self.endpoint, "error", None)
                self.endpoint = False
                self.autotypequeue = b''
                if self.overlay in ("paste", "filepicker", "protocolpicker") or (self.overlay == "nameprompt" and self.overlaypurpose != "rename"): #their next step needs the line
                    self.closeoverlay()
                if self.pastequeue:
                    self.stoppaste("Paste stopped: the connection closed.")
                if self.xfer:
                    self.xfer.cancel()
                    self.xfer = None
                print(f"Connection closed: {why}." if why else "Connection closed.")
                print(f"Commands seen: {b''.join(sorted(self.controlsequencecmdseen))}")
                self.showcaption()
            if event.type==pygame.KEYDOWN:
                self.heldkey = event.key
                self.heldmod = event.mod
                self.heldtext = event.unicode
                self.mutedkey = event.key if self.overlay else None
                self.processkeyboardinput(event.key, event.mod, event.unicode)
                pygame.time.set_timer(self.keyrepeatevent, self.keyrepeatdelay if self.keyrepeatable else 0, loops=1)
            if event.type==self.keyrepeatevent and self.heldkey:
                self.processkeyboardinput(self.heldkey, self.heldmod, self.heldtext)
                pygame.time.set_timer(self.keyrepeatevent, self.keyrepeatinterval if self.keyrepeatable else 0, loops=1)
            if event.type==pygame.KEYUP and event.key == self.mutedkey:
                self.mutedkey = None
            if event.type==pygame.KEYUP and event.key == self.heldkey:
                self.heldkey = None
                pygame.time.set_timer(self.keyrepeatevent, 0)
            if event.type==pygame.MOUSEWHEEL and event.y: #one arrow per wheel event; the button 4/5 emulation arrives mangled under sdl2-compat
                self.processkeyboardinput(pygame.K_UP if event.y > 0 else pygame.K_DOWN, 0)
            if pygame.event.peek(self.readevent): #draw once queued output is in, as a flip can wait a whole frame; untyped peek() frees posted events' data in pygame 2.6.1
                continue
            if self.scale == 1:
                self.screen.blit(self.surface, (0, 0))
            else:
                self.screen.blit(pygame.transform.scale(self.surface, (self.surfacex*self.scale, self.surfacey*self.scale)), (0, 0))
            if self.cursorvisible: #DECTCEM, with the cursor extension
                self.screen.fill(color=self.getcursorcolor(), rect=(self.getcursorx()*self.scale, self.getcursory()*self.scale, self.fontx*self.scale, self.fonty*self.scale))
            if self.overlay:
                self.renderoverlay()
                (ox, oy, w, h) = self.overlayrect()
                if self.scale == 1:
                    self.screen.blit(self.overlaysurface, (ox, oy))
                else:
                    self.screen.blit(pygame.transform.scale(self.overlaysurface, (w*self.scale, h*self.scale)), (ox*self.scale, oy*self.scale))
            pygame.display.flip()
        pygame.quit()
        return
