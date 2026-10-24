import os
import sys
import pygame.font
import pygame.freetype
#the fonts looked for, in order: each one's bitmap first, crisp at its built-in size, then its outline at its native height
CANDIDATES = [("Bm437_IBM_VGA_9x16", None), ("Px437_IBM_VGA_9x16", 16), ("Bm437_Amstrad_PC-2y", None), ("Px437_Amstrad_PC-2y", 16)]
FALLBACK = (["dejavusansmono", "notosansmono", "liberationmono", "consolas", "couriernew"], 20)
EXTENSIONS = (".otb", ".fon", ".ttf")
HINT = "install the Ultimate Oldschool PC Font Pack (CC BY-SA 4.0) from https://int10h.org/oldschool-pc-fonts/; on Linux, unzip its _linux.zip into ~/.local/share/fonts"
files = None
def fontdirs():
    home = os.path.expanduser("~")
    if sys.platform == "win32":
        return [os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"), os.path.join(os.environ.get("LOCALAPPDATA", home), "Microsoft", "Windows", "Fonts")]
    if sys.platform == "darwin":
        return [os.path.join(home, "Library", "Fonts"), "/Library/Fonts", "/System/Library/Fonts"]
    if sys.platform.startswith("haiku"):
        return [os.path.join(home, "config", "non-packaged", "data", "fonts"), os.path.join(home, "config", "data", "fonts"), "/boot/system/non-packaged/data/fonts", "/boot/system/data/fonts"]
    data = os.environ.get("XDG_DATA_HOME") or os.path.join(home, ".local", "share")
    shared = os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share"
    return [os.path.join(data, "fonts"), os.path.join(home, ".fonts")]+[os.path.join(d, "fonts") for d in shared.split(":") if d]
def findfile(name):
    #a font file anywhere in the font directories, by its name with or without the extension; pygame's own lookup skips .otb bitmaps
    global files
    if files is None:
        files = {}
        for top in fontdirs():
            for (root, dirs, names) in os.walk(top):
                for n in names:
                    files.setdefault(n.lower(), os.path.join(root, n))
    for candidate in [name.lower()]+[name.lower()+ext for ext in EXTENSIONS]:
        if candidate in files:
            return files[candidate]
    return None
def openfont(path, size):
    #the font at size, or at its built-in size; None unless it loads and is fixed width, as a terminal needs
    pygame.freetype.init()
    try:
        font = pygame.freetype.Font(path, size) if size else pygame.freetype.Font(path)
    except OSError:
        return None
    return font if font.fixed_width else None
def default():
    #(path, size, recommended): the first listed font installed, else a generic monospace one; None if there is no fixed-width font at all
    for (name, size) in CANDIDATES:
        path = findfile(name)
        if path and openfont(path, size):
            return (path, size, True)
    (names, size) = FALLBACK
    for name in names:
        path = pygame.font.match_font(name)
        if path and openfont(path, size):
            return (path, size, False)
    return None
def tried():
    return ", ".join(name for (name, size) in CANDIDATES)
def resolve(spec):
    #--font's NAME|PATH[,SIZE]: (path, size, None), or (None, None, why not)
    (name, comma, size) = spec.rpartition(",")
    if comma and size.replace(".", "", 1).isdigit():
        size = float(size)
    else:
        (name, size) = (spec, None)
    if os.sep in name or "/" in name or os.path.isfile(name):
        path = name if os.path.isfile(name) else None
    else:
        path = findfile(name) or pygame.font.match_font(name)
    if not path:
        return (None, None, f"Font {name!r} not found as a path, a file in the font directories or a family name.")
    font = openfont(path, size)
    if not font:
        return (None, None, f"Font {path} is not a fixed-width font, which a terminal needs.")
    sizes = [strike[0] for strike in font.get_sizes()]
    if sizes: #bitmaps, alone or beside outlines as in the pack's Mx fonts: only their sizes, never outlines drawn at another
        if size and size not in sizes:
            return (None, None, f"Font {path} has bitmaps at sizes {', '.join(map(str, sizes))} only; leave the size out or pick one of those.")
        if not size and font.scalable: #unsized, pygame would open it at size 0: the pack's 16 if it has that bitmap
            size = 16 if 16 in sizes else sizes[0]
    elif not size: #outlines only, with no size given: the pack's are 16 pixels high
        size = 16
    return (path, size, None)
