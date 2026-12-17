"""Host terminal backends for the Amiga console ESC-code translator.

The Amiga ``console.device`` speaks a mostly-ANSI byte stream with a few
private sequences. Mapping it onto a real host terminal means turning an Amiga
sequence into *the host's* byte sequence for the same effect -- which is what
``HostBackend`` answers ("what are the host's bytes for cursor up / clear / ...").

A backend is the *whole* host side: it owns the host stream(s) (a tty, a raw
pipe/socket door or a redirected file) and the termios/raw-mode handling, and it
answers the byte-capability questions.
:class:`~amitools.vamos.console.device.ConsoleUnit` drives one injected backend,
so the same engine serves ``CONSOLE:``, a remote client or a future
``console.device`` LibImpl.

``AnsiBackend`` is a deterministic ECMA-48 implementation. It is the fallback used
when no terminfo database is available and it is what the golden-vector tests
pin. A terminfo-backed ``TerminfoBackend`` (using the ``curses`` module without
entering curses mode) refines it.

The reverse direction -- recognising host key sequences and emitting Amiga
reports -- is ``HostToAmiga`` in :mod:`amitools.vamos.console.esc`.
"""

import io
import os
import stat
import sys

try:
    import termios
except ImportError:  # pragma: no cover - non-Unix
    termios = None

try:
    import select
except ImportError:  # pragma: no cover - select is missing on some platforms
    select = None

from . import win32
from .modes import SCREEN_MODE_COOKED, SCREEN_MODE_MEDIUM


def get_tty_state(obj):
    """capture the termios state of ``obj`` or return None if not a tty

    Used to share one saved state between the two sides of a console so a
    later restore always goes back to the original (cooked) mode.
    """
    if termios is None or obj is None:
        return None
    try:
        return termios.tcgetattr(obj.fileno())
    except (
        AttributeError,
        OSError,
        ValueError,
        io.UnsupportedOperation,
        termios.error,
    ):
        return None


def _fileno(obj):
    """return the file descriptor of ``obj`` or None when there is none"""
    if obj is None:
        return None
    try:
        return obj.fileno()
    except (AttributeError, OSError, ValueError, io.UnsupportedOperation):
        return None


def _isatty(obj):
    """is ``obj`` a host terminal?"""
    if obj is None:
        return False
    try:
        return bool(obj.isatty())
    except (AttributeError, OSError, ValueError, io.UnsupportedOperation):
        return False


def _stream_fd(obj):
    """return the fd of ``obj`` if it is a pipe or a socket, else None"""
    fd = _fileno(obj)
    if fd is None:
        return None
    try:
        mode = os.fstat(fd).st_mode
    except OSError:
        return None
    if stat.S_ISFIFO(mode) or stat.S_ISSOCK(mode):
        return fd
    return None


class HostBackend:
    """the whole host side of the console: transport and byte capabilities.

    A backend owns the host stream(s) -- a tty, a raw pipe/socket door or a
    redirected file -- and answers "what are the host's bytes for cursor up /
    clear / ...". :class:`~amitools.vamos.console.device.ConsoleUnit` drives one
    injected backend, so the same engine serves a host tty, a raw door, a
    remote client or a full-screen curses console.

    The byte capabilities return ``bytes``. ``n`` is a positive repeat count;
    the translator passes ``1`` when an Amiga sequence carried no parameter.
    Subclasses override what they can do better than plain ANSI. The transport
    works without streams (a capability-only backend), which keeps a backend
    usable as the key-map source of the full-screen backend.
    """

    def __init__(
        self,
        in_obj=None,
        out_obj=None,
        tty_state=None,
        capture_signals=False,
        raw_console=False,
    ):
        self.in_obj = in_obj
        self.out_obj = out_obj
        # whether raw mode should also capture the signal keys: the console
        # then receives Ctrl+C/\/Z as bytes (so it can raise the Amiga break
        # signal) instead of the kernel turning them into SIGINT/SIGQUIT/SIGTSTP
        self.capture_signals = bool(capture_signals)
        # a raw door (pipe/socket) is read unbuffered
        self.raw_console = bool(raw_console)
        # the current console buffer mode (see console.modes.SCREEN_MODE_*)
        self.mode = None
        self._in_fd = _fileno(in_obj)
        self._out_fd = _fileno(out_obj)
        self._tty_in = _isatty(in_obj)
        self._tty_out = _isatty(out_obj)
        # a raw door is a pipe/socket (not a tty, not a plain file); the input
        # door is read unbuffered, an output door passes its bytes through
        self._in_door = _stream_fd(in_obj) if self.raw_console else None
        self._out_door = _stream_fd(out_obj) if self.raw_console else None
        # a Windows console needs VT processing enabled before it renders ANSI
        if win32.IS_WINDOWS:
            for fd in (self._in_fd, self._out_fd):
                if fd is not None:
                    win32.enable_fd(fd)
        # one captured tty state shared by both sides so a restore always
        # returns to the original (cooked) mode
        self.tty_state = tty_state
        if self.tty_state is None and (self._tty_in or self._tty_out):
            self.tty_state = get_tty_state(in_obj if self._tty_in else out_obj)

    def out_encoding(self):
        """the host output stream's text encoding, or None for a raw byte sink.

        ``None`` means "pass the Amiga bytes through untouched": a raw door
        (CP437 art) or a stream that is not the host's text output. The
        :class:`~amitools.vamos.console.device.ConsoleUnit` reads this to decide
        whether to encode the guest's Latin-1 output as UTF-8.
        """
        if self._out_door is not None:
            return None
        if not self._tty_out and self.out_obj is not sys.stdout.buffer:
            return None
        return getattr(sys.stdout, "encoding", None)

    def in_encoding(self):
        """the host input stream's text encoding, or None for a raw byte sink.

        ``None`` means "the guest receives the host bytes as they are": a raw
        door or a stream that is not the host's text input. The
        :class:`~amitools.vamos.console.device.ConsoleUnit` reads this to decide
        whether to decode the host's UTF-8 input into Latin-1.
        """
        if self._in_door is not None:
            return None
        if not self._tty_in and self.in_obj is not sys.stdin.buffer:
            return None
        return getattr(sys.stdin, "encoding", None)

    # ----- transport -----

    def is_tty_in(self):
        """is the input side a host terminal?"""
        return self._tty_in

    def is_tty_out(self):
        """is the output side a host terminal?"""
        return self._tty_out

    def is_tty(self):
        """is either side a host terminal?"""
        return self._tty_in or self._tty_out

    def is_interactive(self):
        """is this a live console endpoint (a terminal or a raw door)?"""
        return (
            self._tty_in
            or self._tty_out
            or self._in_door is not None
            or self._out_door is not None
        )

    def is_door(self):
        """is the input a raw pipe/socket door?"""
        return self._in_door is not None

    def fileno(self):
        """the underlying input file descriptor, or None when there is none"""
        if self._in_fd is not None:
            return self._in_fd
        return self._out_fd

    def read(self, size=-1):
        """read host bytes (blocking); b"" at EOF, -1 on error"""
        if self._in_door is not None:
            return self._door_read(size)
        if self._tty_in:
            return self._tty_read(size)
        if self.in_obj is None:
            return b""
        try:
            return self.in_obj.read(size)
        except OSError:
            return -1

    def read1(self, size=-1):
        """read whatever is available without waiting to fill ``size``"""
        if self._in_door is not None:
            return self._door_read(size)
        if self.in_obj is None:
            return b""
        read1 = getattr(self.in_obj, "read1", None)
        if read1 is None:
            return self.read(size)
        try:
            return read1(size)
        except OSError:
            return -1

    def _tty_read(self, size):
        # a buffered tty reader blocks in read() until it has ``size`` bytes;
        # read1() returns what is available, which is what the console wants
        try:
            return self.in_obj.read1(size)
        except OSError:
            return -1

    def _door_read(self, size):
        try:
            return os.read(self._in_door, size if size and size > 0 else 4096)
        except OSError:
            return -1

    def write(self, data):
        """write host bytes; return the input length, or -1 on error"""
        orig_len = len(data)
        if self.out_obj is None:
            return orig_len
        try:
            self.out_obj.write(data)
        except OSError:
            return -1
        return orig_len

    def flush(self):
        if self.out_obj is not None:
            try:
                self.out_obj.flush()
            except OSError:
                pass

    def tell(self):
        obj = self.out_obj if self.out_obj is not None else self.in_obj
        if obj is None:
            return 0
        return obj.tell()

    def seek(self, pos, whence=0):
        obj = self.out_obj if self.out_obj is not None else self.in_obj
        if obj is None:
            return 0
        return obj.seek(pos, whence)

    def set_mode(self, mode):
        """apply a console buffer mode to the host tty; False if there is none

        cooked (0): line-buffered; the host tty echoes and edits the line.
        raw (1): no echo, no line editing and no CR->NL mapping.
        medium (2): the unit puts the tty in raw mode and runs its own editor,
        so this only matters for a caller that sets the mode directly.
        """
        fd = self._mode_fd()
        if termios is None or fd is None:
            return False
        cooked = mode in (SCREEN_MODE_COOKED, SCREEN_MODE_MEDIUM)
        try:
            # [iflag, oflag, cflag, lflag, ispeed, ospeed, cc]
            state = termios.tcgetattr(fd)
        except (OSError, termios.error):
            return False

        # input modes: ICRNL maps CR to NL on input (cooked/medium only)
        flags = termios.ICRNL
        if cooked:
            state[0] |= flags
            state[0] |= termios.IXON
        else:
            state[0] &= ~flags
            # a console that owns the input must not let the host tty
            # swallow Ctrl+S/Ctrl+Q as flow control
            if self.capture_signals:
                state[0] &= ~termios.IXON

        # local modes: ECHO/ICANON/IEXTEN and (optionally) ISIG
        flags = termios.ECHO | termios.ICANON | termios.IEXTEN
        if cooked:
            # restore the full host line discipline, including the signal
            # keys (Ctrl+C/\/Z -> SIGINT/SIGQUIT/SIGTSTP)
            state[3] |= flags | termios.ISIG
        else:
            state[3] &= ~flags
            # ISIG makes the kernel turn Ctrl+C into SIGINT and swallow the
            # byte. When the console owns the break signals it must receive
            # the byte itself, so ISIG has to go.
            if self.capture_signals:
                state[3] &= ~termios.ISIG

        try:
            termios.tcsetattr(fd, termios.TCSANOW, state)
        except (OSError, termios.error):
            return False
        self.mode = mode
        return True

    def _mode_fd(self):
        # the input side owns the tty; fall back to the output side
        if self._in_fd is not None:
            return self._in_fd
        return self._out_fd

    def wait_for_char(self, timeout):
        """True/False when the input can be polled, None when it cannot

        ``timeout`` is given in microseconds (like ``WaitForChar()``) but
        :func:`select.select` expects seconds.
        """
        fd = self._in_door
        if fd is None:
            if not self._tty_in:
                return None
            fd = self._in_fd
        if select is None or fd is None:
            return None
        try:
            rx, _, _ = select.select([fd], [], [], timeout / 1_000_000)
        except (OSError, ValueError):
            return None
        return fd in rx

    def close(self):
        """restore the tty; never close the shared host stream"""
        fd = self._mode_fd()
        if termios is None or fd is None or self.tty_state is None:
            return
        try:
            termios.tcsetattr(fd, termios.TCSAFLUSH, self.tty_state)
        except (OSError, termios.error):
            pass

    # ----- byte capabilities -----

    def cursor_up(self, n=1):
        raise NotImplementedError

    def cursor_down(self, n=1):
        raise NotImplementedError

    def cursor_forward(self, n=1):
        raise NotImplementedError

    def cursor_backward(self, n=1):
        raise NotImplementedError

    def next_line(self, n=1):
        raise NotImplementedError

    def previous_line(self, n=1):
        raise NotImplementedError

    def cup(self, row=1, col=1):
        raise NotImplementedError

    def cursor_forward_tab(self, n=1):
        raise NotImplementedError

    def cursor_backward_tab(self, n=1):
        raise NotImplementedError

    def erase_display(self, mode=0):
        raise NotImplementedError

    def erase_line(self, mode=0):
        raise NotImplementedError

    def insert_lines(self, n=1):
        raise NotImplementedError

    def delete_lines(self, n=1):
        raise NotImplementedError

    def insert_chars(self, n=1):
        raise NotImplementedError

    def delete_chars(self, n=1):
        raise NotImplementedError

    def scroll_up(self, n=1):
        raise NotImplementedError

    def scroll_down(self, n=1):
        raise NotImplementedError

    def cursor_visible(self, visible):
        raise NotImplementedError

    def autowrap(self, on):
        raise NotImplementedError

    def clear(self):
        raise NotImplementedError

    def reset(self):
        raise NotImplementedError

    def index(self):
        """index: active position down one line (C1 IND, 0x84)"""
        raise NotImplementedError

    def nel(self):
        """next line: down one line to column 1 (C1 NEL, 0x85)"""
        raise NotImplementedError

    def reverse_index(self):
        """reverse index: active position up one line (C1 RI, 0x8D)"""
        raise NotImplementedError

    def set_tab(self):
        """set a tab stop at the cursor (C1 HTS, 0x88)"""
        raise NotImplementedError

    def tab_control(self, mode):
        """tabulation control (CSI W): 0 set, 2 clear one, 5 clear all"""
        raise NotImplementedError

    def set_foreground(self, color):
        """host bytes selecting a foreground colour.

        ``color`` is a host colour index (0..255) or ``None`` for the terminal
        default. The Amiga colour register is mapped through a palette before
        it reaches here.
        """
        raise NotImplementedError

    def set_background(self, color):
        """host bytes selecting a background colour (``None`` = default)"""
        raise NotImplementedError

    def sgr_attr(self, code):
        """host bytes for an SGR attribute code (bold, reverse, ...).

        A host that cannot express the attribute drops it (returns ``b""``).
        """
        raise NotImplementedError

    def key_map(self):
        """host key sequences per named key: ``{name: (host_bytes, ...)}``.

        The names are the Amiga console key names the reverse mapper knows
        (``up``, ``f1``, ``home``, ``shift_up``, ...); see
        :data:`amitools.vamos.console.esc.AMIGA_KEY_REPORTS` for the report each
        one produces. Missing keys are simply not recognised.
        """
        raise NotImplementedError

    def after_write(self):
        """called after a chunk was translated and written to the host.

        A byte-oriented backend has nothing to do here. A backend that renders
        into its own buffer (the full-screen console) repaints here, so the
        translator stays a pure byte-in/byte-out component.
        """


class AnsiBackend(HostBackend):
    """deterministic ECMA-48 (ANSI) host backend.

    Used as the fallback when terminfo is unavailable and by the tests, so the
    exact byte sequences are stable across machines.
    """

    def _csi(self, params, final):
        return b"\x1b[" + params + final

    def cursor_up(self, n=1):
        return self._csi(b"%d" % n, b"A")

    def cursor_down(self, n=1):
        return self._csi(b"%d" % n, b"B")

    def cursor_forward(self, n=1):
        return self._csi(b"%d" % n, b"C")

    def cursor_backward(self, n=1):
        return self._csi(b"%d" % n, b"D")

    def next_line(self, n=1):
        return self._csi(b"%d" % n, b"E")

    def previous_line(self, n=1):
        return self._csi(b"%d" % n, b"F")

    def cup(self, row=1, col=1):
        return self._csi(b"%d;%d" % (row, col), b"H")

    def cursor_forward_tab(self, n=1):
        return self._csi(b"%d" % n, b"I")

    def cursor_backward_tab(self, n=1):
        return self._csi(b"%d" % n, b"Z")

    def erase_display(self, mode=0):
        # Amiga only defines "to end" (0); omit the default parameter
        if mode == 0:
            return b"\x1b[J"
        return self._csi(b"%d" % mode, b"J")

    def erase_line(self, mode=0):
        if mode == 0:
            return b"\x1b[K"
        return self._csi(b"%d" % mode, b"K")

    def insert_lines(self, n=1):
        return self._csi(b"%d" % n, b"L")

    def delete_lines(self, n=1):
        return self._csi(b"%d" % n, b"M")

    def insert_chars(self, n=1):
        return self._csi(b"%d" % n, b"@")

    def delete_chars(self, n=1):
        return self._csi(b"%d" % n, b"P")

    def scroll_up(self, n=1):
        return self._csi(b"%d" % n, b"S")

    def scroll_down(self, n=1):
        return self._csi(b"%d" % n, b"T")

    def cursor_visible(self, visible):
        return b"\x1b[?25h" if visible else b"\x1b[?25l"

    def autowrap(self, on):
        return b"\x1b[?7h" if on else b"\x1b[?7l"

    def clear(self):
        # erase the whole display and home the cursor
        return b"\x1b[2J\x1b[H"

    def reset(self):
        return b"\x1bc"

    def index(self):
        return b"\x1bD"

    def nel(self):
        return b"\x1bE"

    def reverse_index(self):
        return b"\x1bM"

    def set_tab(self):
        return b"\x1bH"

    def tab_control(self, mode):
        if mode == 0:
            return self.set_tab()
        if mode == 2:
            return b"\x1b[0g"  # clear the tab stop at the cursor
        if mode == 5:
            return b"\x1b[3g"  # clear all tab stops
        return b""

    def _color(self, base, bright, ext, color):
        # base/bright are the ANSI normal/bright SGR bases (30/90 fg, 40/100 bg);
        # ``ext`` is the 256-colour introducer (38 fg, 48 bg)
        if color is None:
            return self._csi(b"%d" % (base + 9), b"m")  # 39 / 49
        if 0 <= color <= 7:
            return self._csi(b"%d" % (base + color), b"m")
        if 8 <= color <= 15:
            return self._csi(b"%d" % (bright + color - 8), b"m")
        return self._csi(b"%d;5;%d" % (ext, color), b"m")

    def set_foreground(self, color):
        return self._color(30, 90, 38, color)

    def set_background(self, color):
        return self._color(40, 100, 48, color)

    def sgr_attr(self, code):
        return self._csi(b"%d" % code, b"m")

    def key_map(self):
        # the common ANSI / xterm forms (both the CSI and the SS3 variant of
        # the arrows and Home/End)
        return {
            "up": (b"\x1b[A", b"\x1bOA"),
            "down": (b"\x1b[B", b"\x1bOB"),
            "right": (b"\x1b[C", b"\x1bOC"),
            "left": (b"\x1b[D", b"\x1bOD"),
            "shift_up": (b"\x1b[1;2A",),
            "shift_down": (b"\x1b[1;2B",),
            "shift_right": (b"\x1b[1;2C",),
            "shift_left": (b"\x1b[1;2D",),
            "home": (b"\x1b[H", b"\x1bOH", b"\x1b[1~", b"\x1b[7~"),
            "end": (b"\x1b[F", b"\x1bOF", b"\x1b[4~", b"\x1b[8~"),
            "shift_home": (b"\x1b[1;2H",),
            "shift_end": (b"\x1b[1;2F",),
            "f1": (b"\x1bOP", b"\x1b[11~"),
            "f2": (b"\x1bOQ", b"\x1b[12~"),
            "f3": (b"\x1bOR", b"\x1b[13~"),
            "f4": (b"\x1bOS", b"\x1b[14~"),
            "f5": (b"\x1b[15~",),
            "f6": (b"\x1b[17~",),
            "f7": (b"\x1b[18~",),
            "f8": (b"\x1b[19~",),
            "f9": (b"\x1b[20~",),
            "f10": (b"\x1b[21~",),
            "f11": (b"\x1b[23~",),
            "f12": (b"\x1b[24~",),
            "insert": (b"\x1b[2~",),
            "pageup": (b"\x1b[5~",),
            "pagedown": (b"\x1b[6~",),
            "delete": (b"\x1b[3~",),
            "shift_tab": (b"\x1b[Z",),
        }


class TerminfoError(Exception):
    """the terminfo database could not be set up for the requested term"""


class _Terminfo:
    """thin accessor over the ``curses`` terminfo functions.

    ``curses.setupterm`` reads terminfo *without* entering curses mode, which is
    exactly the terminal-agnostic lookup we want. Missing capabilities return
    ``None`` so the caller can fall back to plain ANSI.
    """

    def __init__(self, term=None):
        import curses

        self._curses = curses
        try:
            curses.setupterm(term)
        except (curses.error, OSError, TypeError) as e:
            raise TerminfoError("terminfo unavailable: %s" % e) from e
        self._cache = {}

    def tigetstr(self, name):
        if name not in self._cache:
            try:
                value = self._curses.tigetstr(name)
            except Exception:
                value = None
            self._cache[name] = value
        return self._cache[name]

    def tparm(self, name, *args):
        raw = self.tigetstr(name)
        if raw is None:
            return None
        try:
            return self._curses.tparm(raw, *args)
        except Exception:
            return None


class TerminfoBackend(AnsiBackend):
    """host backend looked up in the terminfo database.

    Every capability that the database lacks (or that has no terminfo form)
    falls back to the deterministic :class:`AnsiBackend` behaviour, so the class is
    safe on any Unix with or without a usable terminfo entry.
    """

    def __init__(self, term=None, ti=None, **kwargs):
        # ``ti`` lets tests inject a fake database accessor
        super().__init__(**kwargs)
        self._ti = ti if ti is not None else _Terminfo(term)

    def _count(self, count_cap, one_cap, n, fallback):
        s = self._ti.tparm(count_cap, n)
        if s is not None:
            return s
        s = self._ti.tigetstr(one_cap)
        if s is not None:
            return s * n
        return fallback()

    def cursor_up(self, n=1):
        fallback = super().cursor_up
        return self._count("cuu", "cuu1", n, lambda: fallback(n))

    def cursor_down(self, n=1):
        fallback = super().cursor_down
        return self._count("cud", "cud1", n, lambda: fallback(n))

    def cursor_forward(self, n=1):
        fallback = super().cursor_forward
        return self._count("cuf", "cuf1", n, lambda: fallback(n))

    def cursor_backward(self, n=1):
        fallback = super().cursor_backward
        return self._count("cub", "cub1", n, lambda: fallback(n))

    def cup(self, row=1, col=1):
        s = self._ti.tparm("cup", row, col)
        if s is not None:
            return s
        return super().cup(row, col)

    def cursor_forward_tab(self, n=1):
        s = self._ti.tigetstr("ht")
        if s is not None:
            return s * n
        return super().cursor_forward_tab(n)

    def cursor_backward_tab(self, n=1):
        s = self._ti.tparm("cbt", n)
        if s is not None:
            return s
        s = self._ti.tigetstr("cbt")
        if s is not None:
            return s * n
        return super().cursor_backward_tab(n)

    def erase_display(self, mode=0):
        if mode == 0:
            s = self._ti.tigetstr("ed")
            if s is not None:
                return s
        return super().erase_display(mode)

    def erase_line(self, mode=0):
        s = self._ti.tigetstr("el" if mode == 0 else "el1")
        if s is not None:
            return s
        return super().erase_line(mode)

    def insert_lines(self, n=1):
        fallback = super().insert_lines
        return self._count("il", "il1", n, lambda: fallback(n))

    def delete_lines(self, n=1):
        fallback = super().delete_lines
        return self._count("dl", "dl1", n, lambda: fallback(n))

    def insert_chars(self, n=1):
        fallback = super().insert_chars
        return self._count("ich", "ich1", n, lambda: fallback(n))

    def delete_chars(self, n=1):
        fallback = super().delete_chars
        return self._count("dch", "dch1", n, lambda: fallback(n))

    def cursor_visible(self, visible):
        s = self._ti.tigetstr("cnorm" if visible else "civis")
        if s is not None:
            return s
        return super().cursor_visible(visible)

    def autowrap(self, on):
        s = self._ti.tigetstr("smam" if on else "rmam")
        if s is not None:
            return s
        return super().autowrap(on)

    def clear(self):
        s = self._ti.tigetstr("clear")
        if s is not None:
            return s
        return super().clear()

    def reset(self):
        s = self._ti.tigetstr("reset") or self._ti.tigetstr("rs1")
        if s is not None:
            return s
        return super().reset()

    def index(self):
        s = self._ti.tigetstr("ind")
        if s is not None:
            return s
        return super().index()

    def reverse_index(self):
        s = self._ti.tigetstr("ri")
        if s is not None:
            return s
        return super().reverse_index()

    def set_tab(self):
        s = self._ti.tigetstr("hts")
        if s is not None:
            return s
        return super().set_tab()

    def tab_control(self, mode):
        if mode == 5:
            s = self._ti.tigetstr("tbc")
            if s is not None:
                return s
        return super().tab_control(mode)

    # SGR attribute code -> terminfo capability. The "off" codes (22, 24, ...)
    # have no terminfo form and fall back to the numeric ANSI sequence.
    _SGR_CAPS = {
        0: "sgr0",
        1: "bold",
        2: "dim",
        3: "sitm",
        4: "smul",
        5: "blink",
        7: "rev",
        8: "invis",
    }

    def sgr_attr(self, code):
        cap = self._SGR_CAPS.get(code)
        if cap is not None:
            s = self._ti.tigetstr(cap)
            if s is not None:
                return s
        return super().sgr_attr(code)

    def set_foreground(self, color):
        # only the 8 base colours have a portable terminfo ``setaf`` form; the
        # bright/256 forms use the deterministic ANSI sequence
        if color is not None and 0 <= color <= 7:
            s = self._ti.tparm("setaf", color)
            if s is not None:
                return s
        return super().set_foreground(color)

    def set_background(self, color):
        if color is not None and 0 <= color <= 7:
            s = self._ti.tparm("setab", color)
            if s is not None:
                return s
        return super().set_background(color)

    # terminfo key capability -> Amiga console key name
    _TERMINFO_KEYS = (
        ("kcuu1", "up"),
        ("kcud1", "down"),
        ("kcuf1", "right"),
        ("kcub1", "left"),
        ("kUP", "shift_up"),
        ("kDN", "shift_down"),
        ("kRIT", "shift_right"),
        ("kLFT", "shift_left"),
        ("khome", "home"),
        ("kend", "end"),
        ("kich1", "insert"),
        ("kpp", "pageup"),
        ("knp", "pagedown"),
        ("kdch1", "delete"),
        ("kcbt", "shift_tab"),
    )

    def key_map(self):
        # start from the ANSI forms and add/replace with the database's keys
        keys = dict(super().key_map())
        for cap, name in self._TERMINFO_KEYS:
            seq = self._ti.tigetstr(cap)
            if seq:
                keys[name] = (seq,)
        for i in range(1, 13):
            seq = self._ti.tigetstr("kf%d" % i)
            if seq:
                keys["f%d" % i] = (seq,)
        return keys


class DumbBackend(AnsiBackend):
    """a host that understands only the plain control characters.

    Used for a pipe or a ``TERM=dumb`` stream: cursor addressing, erasing,
    scrolling, tab stops, SGR and the cursor-visibility/autowrap toggles are
    dropped. ``index``/``nel`` degrade to a line feed so line-oriented output
    still advances.
    """

    def cursor_up(self, n=1):
        return b""

    def cursor_down(self, n=1):
        return b""

    def cursor_forward(self, n=1):
        return b""

    def cursor_backward(self, n=1):
        return b""

    def next_line(self, n=1):
        return b""

    def previous_line(self, n=1):
        return b""

    def cup(self, row=1, col=1):
        return b""

    def cursor_forward_tab(self, n=1):
        return b""

    def cursor_backward_tab(self, n=1):
        return b""

    def erase_display(self, mode=0):
        return b""

    def erase_line(self, mode=0):
        return b""

    def insert_lines(self, n=1):
        return b""

    def delete_lines(self, n=1):
        return b""

    def insert_chars(self, n=1):
        return b""

    def delete_chars(self, n=1):
        return b""

    def scroll_up(self, n=1):
        return b""

    def scroll_down(self, n=1):
        return b""

    def cursor_visible(self, visible):
        return b""

    def autowrap(self, on):
        return b""

    def clear(self):
        return b""

    def reset(self):
        return b""

    def index(self):
        return b"\n"

    def nel(self):
        return b"\n"

    def reverse_index(self):
        return b""

    def set_tab(self):
        return b""

    def tab_control(self, mode):
        return b""

    def set_foreground(self, color):
        return b""

    def set_background(self, color):
        return b""

    def sgr_attr(self, code):
        return b""

    def key_map(self):
        # a dumb host has no recognisable special keys
        return {}


# the console backends (``--console-backend`` / ``[console] backend``)
BACKEND_AUTO = "auto"
BACKEND_TERM = "term"
BACKEND_ANSI = "ansi"
BACKEND_DUMB = "dumb"
BACKEND_FULL = "full"
BACKEND_SDL = "sdl"
BACKENDS = (
    BACKEND_AUTO,
    BACKEND_TERM,
    BACKEND_ANSI,
    BACKEND_DUMB,
    BACKEND_FULL,
    BACKEND_SDL,
)


class BackendError(Exception):
    """a requested console backend is not available"""


def get_host_backend(
    term=None,
    backend=None,
    in_obj=None,
    out_obj=None,
    tty_state=None,
    capture_signals=False,
    raw_console=False,
    console_scale=None,
    console_aspect=None,
):
    """resolve the console backend selected by ``backend`` (default ``auto``).

    ``auto`` selects the best backend available: terminfo on Unix (or virtual
    terminal processing on Windows), then plain ANSI, then the dumb fallback.
    The other names force a backend *without* probing: ``term`` (terminfo / VT),
    ``ansi`` or ``dumb``. ``full`` is the full-screen curses console: it
    renders into an in-memory screen instead of host bytes (see
    :mod:`amitools.vamos.console.fullscreen`); ``sdl`` is the same full-screen
    console in a resizable SDL window (see
    :mod:`amitools.vamos.console.sdl`). A forced backend that cannot be
    provided raises :class:`BackendError` -- e.g. ``term`` when there is no terminfo
    entry (or no ``curses`` package) and no VT processing can be enabled,
    ``full`` when the ``curses`` module is missing, or ``sdl`` when the ``sdl2``
    module is missing.

    ``term`` is the terminfo database on Unix and VT processing on Windows; the
    name comes from "terminal", covering both. (``DumbBackend`` is also used
    directly for a non-interactive host; see :class:`DumbBackend`.)

    The remaining arguments configure the *transport* of the returned backend:
    the host stream(s) it owns (``in_obj`` / ``out_obj``), the shared
    ``tty_state``, whether raw mode captures the signal keys (``capture_signals``)
    and whether a pipe/socket door is read raw (``raw_console``). A capability-
    only call (no streams) resolves the backend for a key-map source; the
    transport is then inert. ``console_scale`` / ``console_aspect`` are the
    ``--console-scale`` / ``--console-aspect`` window presentation options of
    the ``sdl`` backend; the other backends ignore them.
    """
    if backend is None:
        backend = BACKEND_AUTO
    backend = str(backend).lower()
    kwargs = {
        "in_obj": in_obj,
        "out_obj": out_obj,
        "tty_state": tty_state,
        "capture_signals": capture_signals,
        "raw_console": raw_console,
    }
    if backend == BACKEND_AUTO:
        return _auto_backend(term, **kwargs)
    if backend == BACKEND_TERM:
        return _term_backend(term, **kwargs)
    if backend == BACKEND_ANSI:
        return AnsiBackend(**kwargs)
    if backend == BACKEND_DUMB:
        return DumbBackend(**kwargs)
    if backend == BACKEND_FULL:
        # imported lazily: ``fullscreen`` imports this module
        from .fullscreen import make_full_screen_backend

        return make_full_screen_backend(term, **kwargs)
    if backend == BACKEND_SDL:
        # imported lazily: the SDL subpackage imports this module
        from .sdl.backend import make_sdl_console_backend

        return make_sdl_console_backend(
            term, scale=console_scale, aspect=console_aspect, **kwargs
        )
    raise BackendError(
        "unknown console backend '%s' (use %s)" % (backend, ", ".join(BACKENDS))
    )


def _term_backend(term=None, **kwargs):
    """the ``term`` backend (terminfo / VT); raise :class:`BackendError` if absent"""
    if win32.IS_WINDOWS:
        if win32.enable_console():
            return AnsiBackend(**kwargs)
        raise BackendError(
            "console backend 'term' is not available: virtual terminal "
            "processing could not be enabled"
        )
    if term is None:
        term = os.environ.get("TERM")
    if not term or term == "dumb":
        raise BackendError(
            "console backend 'term' is not available: no terminfo entry for "
            "TERM=%r" % term
        )
    try:
        return TerminfoBackend(term, **kwargs)
    except (TerminfoError, ImportError) as e:
        raise BackendError("console backend 'term' is not available: %s" % e) from e


def _auto_backend(term=None, **kwargs):
    """the automatic selection: terminfo/VT, then ANSI, then dumb"""
    if win32.IS_WINDOWS:
        if win32.enable_console():
            return AnsiBackend(**kwargs)
        return DumbBackend(**kwargs)
    if term is None:
        term = os.environ.get("TERM")
    if not term or term == "dumb":
        return AnsiBackend(**kwargs)
    try:
        return TerminfoBackend(term, **kwargs)
    except (TerminfoError, ImportError):
        return AnsiBackend(**kwargs)
