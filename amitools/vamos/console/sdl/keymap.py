"""Translate SDL key events into the Amiga console input byte stream.

The console.device input that the medium-mode line editor consumes is a byte
stream: printable characters, the control bytes (Return, Backspace, Tab,
``Ctrl+...``) and the Amiga console *reports* (``CSI A`` for Up, ``CSI 44~`` for
Home, ...). The host-tty path builds those from the host's own escape sequences
through :class:`~amitools.vamos.console.esc.HostToAmiga`; the SDL window has no
host tty, so the keys are mapped straight from the SDL keysym onto the same
Amiga bytes here.

The special keys reuse the report bytes of
:data:`amitools.vamos.console.esc.AMIGA_KEY_REPORTS`, so the editor sees exactly
what it would see from a terminal.
"""

from ..esc import AMIGA_KEY_REPORTS

# the CSI introducer the console reports use (single byte, not ESC '[')
CSI = 0x9B

# SDL key names -> the Amiga console report each produces. The tuple form is
# (plain, shifted): the shifted cursor keys are their own reports.
_NAMED = (
    ("UP", "up", "shift_up"),
    ("DOWN", "down", "shift_down"),
    ("RIGHT", "right", "shift_right"),
    ("LEFT", "left", "shift_left"),
    ("HOME", "home", "shift_home"),
    ("END", "end", "shift_end"),
    ("INSERT", "insert", None),
    ("PAGEUP", "pageup", None),
    ("PAGEDOWN", "pagedown", None),
    ("DELETE", "delete", None),
)

# function keys F1..F12 -> their Amiga report
_FKEYS = ("f1", "f2", "f3", "f4", "f5", "f6", "f7", "f8", "f9", "f10", "f11", "f12")

# the keypad: SDL keeps the numeric keypad keys apart from the main row, so map
# the printable ones explicitly
_KEYPAD = {
    "KP_0": b"0",
    "KP_1": b"1",
    "KP_2": b"2",
    "KP_3": b"3",
    "KP_4": b"4",
    "KP_5": b"5",
    "KP_6": b"6",
    "KP_7": b"7",
    "KP_8": b"8",
    "KP_9": b"9",
    "KP_PERIOD": b".",
    "KP_DECIMAL": b".",
    "KP_COMMA": b",",
    "KP_PLUS": b"+",
    "KP_MINUS": b"-",
    "KP_MULTIPLY": b"*",
    "KP_DIVIDE": b"/",
    "KP_EQUALS": b"=",
    "KP_ENTER": b"\r",
}

# the plain control bytes the console.editor reacts to
_RETURN = b"\r"
_TAB = b"\t"
_BACKSPACE = b"\x08"

# the US shift pairs (host layout), as the terminal mapper uses
_PLAIN = "`1234567890-=[]\\;',./"
_SHIFTED = '~!@#$%^&*()_+{}|:"<>?'


def _special(sdl2, sym, shift):
    """return the report bytes for a named key, or ``None`` if it is not one"""
    for name, plain, shifted in _NAMED:
        code = getattr(sdl2, "SDLK_" + name, None)
        if code is not None and sym == code:
            report = shifted if (shift and shifted) else plain
            return AMIGA_KEY_REPORTS[report]
    for index, name in enumerate(_FKEYS, start=1):
        code = getattr(sdl2, "SDLK_F%d" % index, None)
        if code is not None and sym == code:
            return AMIGA_KEY_REPORTS[name]
    for name, data in _KEYPAD.items():
        code = getattr(sdl2, "SDLK_" + name, None)
        if code is not None and sym == code:
            return data
    return None


def _char(sym, mod, sdl2):
    """return the console bytes for a printable key, or ``None``"""
    if not 32 <= sym <= 255:
        return None
    shift = bool(mod & getattr(sdl2, "KMOD_SHIFT", 0))
    caps = bool(mod & getattr(sdl2, "KMOD_CAPS", 0))
    ctrl = bool(mod & getattr(sdl2, "KMOD_CTRL", 0))
    char = chr(sym)
    if char.isalpha() and shift != caps:
        char = char.upper()
    elif shift and char in _PLAIN:
        char = _SHIFTED[_PLAIN.index(char)]
    if ctrl:
        low = ord(char.lower()) if char.isalpha() else ord(char)
        if 64 <= low <= 95 or 97 <= low <= 122:
            return bytes((low & 31,))
    try:
        return char.encode("latin-1")
    except UnicodeEncodeError:
        return None


def console_key(keysym):
    """translate an SDL keysym into Amiga console bytes, or ``None``.

    ``None`` means the key is not part of the console input (a modifier, an
    unmapped key or a non-Latin-1 character). Only key *presses* should be
    passed here; a key release produces no input.
    """
    import sdl2

    sym = keysym.sym
    mod = keysym.mod
    shift = bool(mod & getattr(sdl2, "KMOD_SHIFT", 0))

    special = _special(sdl2, sym, shift)
    if special is not None:
        return special
    if sym == getattr(sdl2, "SDLK_RETURN", 13) or sym == getattr(
        sdl2, "SDLK_KP_ENTER", None
    ):
        return _RETURN
    if sym == getattr(sdl2, "SDLK_TAB", 9):
        return AMIGA_KEY_REPORTS["shift_tab"] if shift else _TAB
    if sym == getattr(sdl2, "SDLK_BACKSPACE", 8):
        return _BACKSPACE
    if sym == getattr(sdl2, "SDLK_ESCAPE", 27):
        return None
    return _char(sym, mod, sdl2)
