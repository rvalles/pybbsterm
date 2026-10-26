import colorsys
VT340 = [(0, 0, 0), (20, 20, 80), (80, 13, 13), (20, 80, 20), (80, 20, 80), (20, 80, 80), (80, 80, 20), (53, 53, 53), (26, 26, 26), (33, 33, 60), (60, 26, 26), (33, 60, 33), (60, 33, 60), (33, 60, 60), (60, 60, 33), (80, 80, 80)] #percent RGB, VT330/VT340 manual table 2-3
REGISTERS = 256
ASPECT = {0: 2, 1: 2, 2: 5, 3: 3, 4: 3, 5: 2, 6: 2, 7: 1, 8: 1, 9: 1} #P1 to pixel height per sixel row
def bitruns(value):
    runs = []
    for bit in range(6):
        if value >> bit & 1:
            if runs and runs[-1][0]+runs[-1][1] == bit:
                runs[-1] = (runs[-1][0], runs[-1][1]+1)
            else:
                runs.append((bit, 1))
    return runs
RUNS = [bitruns(value) for value in range(64)]
def percent(rgb):
    return tuple(round(min(c, 100)*255/100) for c in rgb)
def hls(h, l, s):
    #DEC's hue wheel puts blue at 0 degrees where colorsys puts red
    return tuple(round(c*255) for c in colorsys.hls_to_rgb((h+240)%360/360, min(l, 100)/100, min(s, 100)/100))
class Sixel(object):
    def __init__(self, surface, x, y, params, foreground, background, scroll, scrolling):
        self.surface = surface
        (self.width, self.height) = surface.get_size()
        (self.left, self.x, self.y) = (x, x, y)
        self.aspect = ASPECT.get(params[0] if params else 0, 2)
        self.transparent = len(params) > 1 and params[1] == 1 #P2 1 leaves zero bits alone; 0 and 2 paint them
        self.scroll = scroll #scroll(pixels) scrolls the page up at least that much and returns how far it went
        self.scrolling = scrolling
        self.registers = [percent(c) for c in VT340]+[(0, 0, 0)]*(REGISTERS-len(VT340))
        self.colour = foreground #the manual names no default; SyncTERM draws in the text colours
        self.background = background
        self.firstpass = True #zero bits paint the background only until a $ overprints the band, as in SyncTERM
        (self.rasterwidth, self.rasterheight) = (0, 0) #the declared size, its height counted from the current band down
        self.command = None
        self.number = bytearray()
        self.repeat = 1
    def feed(self, data):
        for byte in data:
            if self.command:
                if 48 <= byte <= 57 or byte == 59: #digits and ; of the pending command
                    if len(self.number) < 64: #int() refuses thousands of digits
                        self.number.append(byte)
                    continue
                self.endcommand()
            if 63 <= byte <= 126:
                self.draw(byte-63)
            elif byte in (33, 34, 35): #! repeat, " raster attributes, # colour
                self.command = byte
                self.number = bytearray()
            elif byte == 36: #$ back to the left of this band
                self.x = self.left
                self.firstpass = False
            elif byte == 45: #- next band
                self.newline()
        return
    def newline(self):
        self.rasterheight -= min(self.rasterheight, 6)
        self.x = self.left
        self.y += 6*self.aspect
        self.firstpass = True
        if self.y+6*self.aspect > self.height:
            if self.scrolling:
                self.y -= self.scroll(self.y+6*self.aspect-self.height)
            else: #past the bottom nothing shows; keep coordinates bounded
                self.y = min(self.y, self.height)
        self.fillband()
        return
    def fillband(self):
        #one band at a time, as in SyncTERM, so an image redrawn in place covers the old one as it goes
        if not self.transparent and self.rasterwidth and self.rasterheight:
            self.surface.fill(self.background, (self.left, self.y, self.rasterwidth, min(self.rasterheight, 6)*self.aspect))
        return
    def endcommand(self):
        values = [min(int(v), 1<<20) if v else 0 for v in self.number.split(b';')]
        if self.command == 33:
            self.repeat = min(max(values[0], 1), self.width)
        elif self.command == 34:
            self.raster(values+[0]*4)
        else:
            self.colourcommand(values)
        self.command = None
        return
    def raster(self, values):
        (pan, pad, ph, pv) = values[:4]
        if pan and pad:
            self.aspect = min(max(round(pan/pad), 1), max(self.height//6, 1)) #a band of six sixel rows fits on the screen
        (self.rasterwidth, self.rasterheight) = (min(ph, self.width), min(pv, self.height))
        self.fillband()
        return
    def colourcommand(self, values):
        register = values[0]%REGISTERS
        if len(values) >= 5 and values[1] == 1:
            self.registers[register] = hls(values[2], values[3], values[4])
        elif len(values) >= 5 and values[1] == 2:
            self.registers[register] = percent(values[2:5])
        self.colour = self.registers[register] #a redefinition changes only what is drawn from now on
        return
    def draw(self, value):
        count = self.repeat
        self.repeat = 1
        if self.scrolling and self.y+6*self.aspect > self.height:
            self.y -= self.scroll(self.y+6*self.aspect-self.height)
        if self.firstpass and not self.transparent:
            self.surface.fill(self.background, (self.x, self.y, count, 6*self.aspect))
        for (start, length) in RUNS[value]:
            self.surface.fill(self.colour, (self.x, self.y+start*self.aspect, count, length*self.aspect))
        self.x = min(self.x+count, self.width)
        return
    def finish(self):
        if self.command:
            self.endcommand()
        self.rasterheight -= min(self.rasterheight, 6)
        if not self.transparent and self.rasterwidth and self.rasterheight: #declared but never drawn, painted as SyncTERM does
            self.surface.fill(self.background, (self.left, self.y+6*self.aspect, self.rasterwidth, self.rasterheight*self.aspect))
        return self.y+6*self.aspect-1 #the last band's bottom pixel row, whose text row SyncTERM leaves the cursor on
