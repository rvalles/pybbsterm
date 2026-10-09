import pygame
class KeyboardTranslatorBasic(object):
    CSI = '\x1b[' #ESC[
    modifiers = {pygame.K_LSHIFT, pygame.K_RSHIFT, pygame.K_LCTRL, pygame.K_RCTRL, pygame.K_LALT, pygame.K_RALT, pygame.K_LGUI, pygame.K_RGUI, pygame.K_MODE, pygame.K_NUMLOCK, pygame.K_CAPSLOCK, pygame.K_SCROLLOCK}
    def __init__(self, **kwargs):
        return
    def translate(self, key, mod, text=""):
        #the characters a key press sends; printable text arrives as TEXTINPUT instead, except under Ctrl or Alt, which SDL keeps out of text input
        if len(text) == 1 and (not text.isprintable() or mod & (pygame.KMOD_CTRL | pygame.KMOD_ALT)):
            return text #Ctrl's control codes, Enter, Tab, Backspace, Esc and Delete, or a character under Alt
        if text:
            return None
        if key >= 0x20 and key <= 0x7e: #no character at all, as with Ctrl+2: the key's own symbol
            return chr(key)
        elif key==pygame.K_RETURN or key==pygame.K_KP_ENTER:
            return '\r'
        elif key==pygame.K_TAB:
            return '\t'
        elif key==pygame.K_BACKSPACE:
            return '\b'
        elif key==pygame.K_ESCAPE:
            return '\x1b'
        elif key==pygame.K_LEFT:
            return self.CSI+'D'
        elif key==pygame.K_RIGHT:
            return self.CSI+'C'
        elif key==pygame.K_UP:
            return self.CSI+'A'
        elif key==pygame.K_DOWN:
            return self.CSI+'B'
        elif key==pygame.K_INSERT:
            return self.CSI+'@'
        elif key==pygame.K_DELETE:
            return '\x7f'
        elif key==pygame.K_HOME:
            return self.CSI+'H'
        elif key==pygame.K_END:
            return self.CSI+'K'
        elif key==pygame.K_PAGEUP:
            return self.CSI+'V'
        elif key==pygame.K_PAGEDOWN:
            return self.CSI+'U'
        elif key==pygame.K_F1:
            return '\x1bOP'
        elif key==pygame.K_F2:
            return '\x1bOQ'
        elif key==pygame.K_F3:
            return '\x1bOR'
        elif key==pygame.K_F4:
            return '\x1bOS'
        elif key==pygame.K_F5:
            return '\x1bOt'
        elif key==pygame.K_F6:
            return self.CSI+'17~'
        elif key==pygame.K_F7:
            return self.CSI+'18~'
        elif key==pygame.K_F8:
            return self.CSI+'19~'
        elif key==pygame.K_F9:
            return self.CSI+'20~'
        elif key==pygame.K_F10:
            return self.CSI+'21~'
        elif key==pygame.K_F11:
            return self.CSI+'23~'
        elif key==pygame.K_F12:
            return self.CSI+'24~'
        elif key==pygame.K_KP_DIVIDE:
            return '/'
        elif key==pygame.K_KP_MULTIPLY:
            return '*'
        elif key==pygame.K_KP_MINUS:
            return '-'
        elif key==pygame.K_KP_PLUS:
            return '+'
        elif key==pygame.K_KP_PERIOD:
            return '.'
        elif key==pygame.K_KP0:
            return '0'
        elif key==pygame.K_KP1:
            return '1'
        elif key==pygame.K_KP2:
            return '2'
        elif key==pygame.K_KP3:
            return '3'
        elif key==pygame.K_KP4:
            return '4'
        elif key==pygame.K_KP5:
            return '5'
        elif key==pygame.K_KP6:
            return '6'
        elif key==pygame.K_KP7:
            return '7'
        elif key==pygame.K_KP8:
            return '8'
        elif key==pygame.K_KP9:
            return '9'
        elif key not in self.modifiers:
            print(f"Not sure how to process keycode: {key}")
        return
