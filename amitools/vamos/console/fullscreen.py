"""Full-screen (curses) console backend.

The ``term``/``ansi``/``dumb`` backends *translate* the Amiga console stream
into host bytes, one sequence at a time. That is enough for a scrolling,
line-oriented console, but it cannot reproduce a program that addresses the
screen directly (move the cursor, erase regions, scroll, colour cells): those
sequences either mean something else on the host (``CSI n t`` resizes an xterm)
or simply scroll the host log.

The ``full`` backend instead interprets the same Amiga stream into an in-memory
character-cell :class:`Screen` and repaints it with :mod:`curses` on the host's
alternate screen, exactly like the Amiga ``console.device`` keeps a character
map and repaints. :class:`FullScreenBackend` is the
:class:`~amitools.vamos.console.backend.HostBackend` that applies every sequence to
the screen (and emits no host bytes); :class:`FullScreenWriter` is the
:class:`~amitools.vamos.console.esc.AmigaToHost` that drives it. The translator
stays byte-in/byte-out: the backend returns ``b""`` for every sequence and
:meth:`HostBackend.after_write` repaints the screen through a :class:`CursesDisplay`.

Input is unchanged: the console still reads the host tty and maps the special
keys with :class:`~amitools.vamos.console.esc.HostToAmiga`, so the medium-mode
editor and the break signals keep working.
"""

try:
    import curses as _curses
except ImportError:  # pragma: no cover - exotic platform / Windows
    _curses = None

from .backend import AnsiBackend, BackendError, HostBackend, _auto_backend
from .esc import AmigaToHost

# the screen used when the host size is not known yet
DEFAULT_ROWS = 24
DEFAULT_COLS = 80


class FullScreenError(Exception):
    """the full-screen console could not be started (no terminal / curses)"""


class Screen:
    """an in-memory character-cell screen (the Amiga console's character map).

    The cursor is 0-based (``row``/``col``); the sequences arrive 1-based and
    are converted by the caller. Every cell is a ``(char, fg, bg, attr)`` tuple
    where ``fg``/``bg`` are host colour indices (or ``None`` for the default)
    and ``attr`` is a bitmask of SGR codes (bit ``code`` set = attribute on).
    """

    # SGR codes that switch an attribute off, mapped to the codes they clear
    _SGR_OFF = {
        22: (1, 2),
        23: (3,),
        24: (4,),
        25: (5,),
        26: (6,),
        27: (7,),
        28: (8,),
        29: (9,),
    }
    _SGR_ON = (1, 2, 3, 4, 5, 6, 7, 8, 9)

    def __init__(self, rows=DEFAULT_ROWS, cols=DEFAULT_COLS):
        self.rows = rows
        self.cols = cols
        self.row = 0
        self.col = 0
        self.fg = None
        self.bg = None
        self.attr = 0
        self.autowrap = True
        self.cursor_visible = True
        # None = the default tab stops every 8 columns; a set = explicit stops
        self.tabs = None
        self._wrap_pending = False
        self.buf = [[self._blank() for _ in range(cols)] for _ in range(rows)]

    # ----- cells -----

    def _blank(self):
        # erasing uses the current background, like a real terminal
        return (" ", None, self.bg, 0)

    def resize(self, rows, cols):
        """resize the screen (used when the host window size is learned)"""
        self.buf = [[self._blank() for _ in range(cols)] for _ in range(rows)]
        self.rows = rows
        self.cols = cols
        self.move(self.row, self.col)

    # ----- cursor -----

    def move(self, row, col):
        self.row = max(0, min(self.rows - 1, row))
        self.col = max(0, min(self.cols - 1, col))
        self._wrap_pending = False

    def cursor_up(self, n=1):
        self.move(self.row - n, self.col)

    def cursor_down(self, n=1):
        self.move(self.row + n, self.col)

    def cursor_forward(self, n=1):
        self.move(self.row, self.col + n)

    def cursor_backward(self, n=1):
        self.move(self.row, self.col - n)

    def next_line(self, n=1):
        self.move(self.row + n, 0)

    def previous_line(self, n=1):
        self.move(self.row - n, 0)

    def cup(self, row=1, col=1):
        self.move(row - 1, col - 1)

    # ----- tab stops -----

    def _next_tab(self):
        if self.tabs is not None:
            for c in range(self.col + 1, self.cols):
                if c in self.tabs:
                    return c
            return self.cols - 1
        return min(((self.col // 8) + 1) * 8, self.cols - 1)

    def _prev_tab(self):
        if self.col == 0:
            return 0
        if self.tabs is not None:
            for c in range(self.col - 1, -1, -1):
                if c in self.tabs:
                    return c
            return 0
        return ((self.col - 1) // 8) * 8

    def cursor_forward_tab(self, n=1):
        for _ in range(n):
            self.move(self.row, self._next_tab())

    def cursor_backward_tab(self, n=1):
        for _ in range(n):
            self.move(self.row, self._prev_tab())

    def set_tab(self):
        if self.tabs is None:
            self.tabs = set(range(8, self.cols, 8))
        self.tabs.add(self.col)

    def tab_control(self, mode):
        if mode == 0:
            self.set_tab()
        elif mode == 2:
            if self.tabs is not None:
                self.tabs.discard(self.col)
        elif mode == 5:
            self.tabs = set()

    # ----- erasing -----

    def _fill(self, row, start, end):
        row_buf = self.buf[row]
        for c in range(max(0, start), min(self.cols, end)):
            row_buf[c] = self._blank()

    def erase_display(self, mode=0):
        if mode == 0:  # cursor to end of screen
            self._fill(self.row, self.col, self.cols)
            for r in range(self.row + 1, self.rows):
                self._fill(r, 0, self.cols)
        elif mode == 1:  # start of screen to cursor
            for r in range(0, self.row):
                self._fill(r, 0, self.cols)
            self._fill(self.row, 0, self.col + 1)
        else:  # 2 (and 3): the whole screen
            for r in range(self.rows):
                self._fill(r, 0, self.cols)

    def erase_line(self, mode=0):
        if mode == 0:  # cursor to end of line
            self._fill(self.row, self.col, self.cols)
        elif mode == 1:  # start of line to cursor
            self._fill(self.row, 0, self.col + 1)
        else:  # the whole line
            self._fill(self.row, 0, self.cols)

    # ----- line / character editing -----

    def insert_lines(self, n=1):
        n = min(n, self.rows - self.row)
        for _ in range(n):
            self.buf.insert(self.row, [self._blank() for _ in range(self.cols)])
            self.buf.pop()

    def delete_lines(self, n=1):
        n = min(n, self.rows - self.row)
        for _ in range(n):
            self.buf.pop(self.row)
            self.buf.append([self._blank() for _ in range(self.cols)])

    def insert_chars(self, n=1):
        row = self.buf[self.row]
        for _ in range(min(n, self.cols - self.col)):
            row.insert(self.col, self._blank())
            row.pop()

    def delete_chars(self, n=1):
        row = self.buf[self.row]
        for _ in range(min(n, self.cols - self.col)):
            row.pop(self.col)
            row.append(self._blank())

    # ----- scrolling -----

    def scroll_up(self, n=1):
        for _ in range(min(n, self.rows)):
            self.buf.pop(0)
            self.buf.append([self._blank() for _ in range(self.cols)])
        self._wrap_pending = False

    def scroll_down(self, n=1):
        for _ in range(min(n, self.rows)):
            self.buf.pop()
            self.buf.insert(0, [self._blank() for _ in range(self.cols)])
        self._wrap_pending = False

    def index(self):
        if self.row >= self.rows - 1:
            self.scroll_up(1)
        else:
            self.row += 1
        self._wrap_pending = False

    def reverse_index(self):
        if self.row <= 0:
            self.scroll_down(1)
        else:
            self.row -= 1
        self._wrap_pending = False

    def nel(self):
        self.index()
        self.col = 0

    # ----- output -----

    def put_char(self, b):
        if self._wrap_pending:
            self.col = 0
            self.index()
        self.buf[self.row][self.col] = (chr(b), self.fg, self.bg, self.attr)
        if self.col >= self.cols - 1:
            if self.autowrap:
                self._wrap_pending = True
        else:
            self.col += 1

    def line_feed(self, newline_mode=False):
        self.index()
        if newline_mode:
            self.col = 0

    def carriage_return(self):
        self.col = 0
        self._wrap_pending = False

    def backspace(self):
        if self.col > 0:
            self.col -= 1
        self._wrap_pending = False

    def tab(self):
        self.move(self.row, self._next_tab())

    # ----- pen / modes -----

    def set_foreground(self, color):
        self.fg = color

    def set_background(self, color):
        self.bg = color

    def sgr_attr(self, code):
        if code == 0:
            self.fg = None
            self.bg = None
            self.attr = 0
        elif code in self._SGR_ON:
            self.attr |= 1 << code
        else:
            for off in self._SGR_OFF.get(code, ()):
                self.attr &= ~(1 << off)

    def clear(self):
        for r in range(self.rows):
            self._fill(r, 0, self.cols)
        self.row = 0
        self.col = 0
        self._wrap_pending = False

    def reset(self):
        self.fg = None
        self.bg = None
        self.attr = 0
        self.autowrap = True
        self.cursor_visible = True
        self.tabs = None
        self.clear()


class CursesDisplay:
    """paint a :class:`Screen` with :mod:`curses` on the alternate screen."""

    # SGR code -> curses attribute name
    _ATTRS = (
        (1, "A_BOLD"),
        (2, "A_DIM"),
        (3, "A_ITALIC"),
        (4, "A_UNDERLINE"),
        (5, "A_BLINK"),
        (6, "A_BLINK"),
        (7, "A_REVERSE"),
        (8, "A_INVIS"),
        (9, "A_STANDOUT"),
    )

    def __init__(self, curses_module=None):
        self._curses = curses_module if curses_module is not None else _curses
        self._scr = None
        self._pairs = {}
        self._next_pair = 1
        self._colors = False

    def _open(self):
        if self._scr is not None:
            return
        c = self._curses
        if c is None:
            raise FullScreenError("the curses module is not available")
        try:
            self._scr = c.initscr()
            c.noecho()
            c.cbreak()
            self._scr.keypad(False)
        except Exception as e:
            self._scr = None
            raise FullScreenError("cannot start the curses console: %s" % e) from e
        try:
            if c.has_colors():
                c.start_color()
                self._colors = True
        except Exception:
            self._colors = False
        self._scr.clear()
        self._scr.refresh()

    def size(self):
        self._open()
        return self._scr.getmaxyx()

    def _pair(self, fg, bg):
        if not self._colors or (fg is None and bg is None):
            return 0
        key = (fg, bg)
        if key in self._pairs:
            return self._pairs[key]
        c = self._curses
        if self._next_pair >= c.COLOR_PAIRS:
            return 0
        f = fg if (fg is not None and fg < c.COLORS) else -1
        b = bg if (bg is not None and bg < c.COLORS) else -1
        pair = self._next_pair
        try:
            c.init_pair(pair, f, b)
        except Exception:
            return 0
        self._next_pair += 1
        self._pairs[key] = pair
        return pair

    def _attr(self, attr, fg, bg):
        c = self._curses
        value = 0
        for code, name in self._ATTRS:
            if attr & (1 << code):
                value |= getattr(c, name, 0)
        pair = self._pair(fg, bg)
        if pair:
            value |= c.color_pair(pair)
        return value

    def paint(self, screen):
        self._open()
        scr = self._scr
        rows, cols = scr.getmaxyx()
        if (screen.rows, screen.cols) != (rows, cols):
            screen.resize(rows, cols)
        for y in range(screen.rows):
            row = screen.buf[y]
            for x in range(screen.cols):
                ch, fg, bg, attr = row[x]
                try:
                    scr.addch(y, x, ch, self._attr(attr, fg, bg))
                except Exception:
                    pass
        try:
            if screen.cursor_visible:
                scr.move(min(screen.row, rows - 1), min(screen.col, cols - 1))
                scr.curs_set(1)
            else:
                scr.curs_set(0)
        except Exception:
            pass
        scr.refresh()

    def close(self):
        if self._scr is not None:
            try:
                self._curses.endwin()
            except Exception:
                pass
            self._scr = None


class FullScreenBackend(HostBackend):
    """host backend that renders into an in-memory :class:`Screen`.

    Every sequence is applied to the screen and returns no host bytes; the
    repaint happens in :meth:`after_write`. The input key map is taken from the
    underlying byte backend (terminfo or ANSI), so the reverse mapper is
    unaffected by the full-screen output.
    """

    full_screen = True

    def __init__(self, screen=None, display=None, base=None, **kwargs):
        super().__init__(**kwargs)
        self.screen = screen if screen is not None else Screen()
        # the display is created on first paint so a screen can be driven in
        # tests (and on a pipe) without a terminal
        self.display = display
        self.base = base if base is not None else AnsiBackend()
        # the shared window geometry the writer was built with; the paint keeps
        # it in step with the rendered screen (the curses size is authoritative)
        self.geometry = None

    def make_writer(self, palette=None, reply=None, geometry=None):
        self.geometry = geometry
        return FullScreenWriter(
            self.screen, self, palette=palette, reply=reply, geometry=geometry
        )

    # ----- byte path: apply to the screen, emit nothing -----

    def cursor_up(self, n=1):
        self.screen.cursor_up(n)
        return b""

    def cursor_down(self, n=1):
        self.screen.cursor_down(n)
        return b""

    def cursor_forward(self, n=1):
        self.screen.cursor_forward(n)
        return b""

    def cursor_backward(self, n=1):
        self.screen.cursor_backward(n)
        return b""

    def next_line(self, n=1):
        self.screen.next_line(n)
        return b""

    def previous_line(self, n=1):
        self.screen.previous_line(n)
        return b""

    def cup(self, row=1, col=1):
        self.screen.cup(row, col)
        return b""

    def cursor_forward_tab(self, n=1):
        self.screen.cursor_forward_tab(n)
        return b""

    def cursor_backward_tab(self, n=1):
        self.screen.cursor_backward_tab(n)
        return b""

    def erase_display(self, mode=0):
        self.screen.erase_display(mode)
        return b""

    def erase_line(self, mode=0):
        self.screen.erase_line(mode)
        return b""

    def insert_lines(self, n=1):
        self.screen.insert_lines(n)
        return b""

    def delete_lines(self, n=1):
        self.screen.delete_lines(n)
        return b""

    def insert_chars(self, n=1):
        self.screen.insert_chars(n)
        return b""

    def delete_chars(self, n=1):
        self.screen.delete_chars(n)
        return b""

    def scroll_up(self, n=1):
        self.screen.scroll_up(n)
        return b""

    def scroll_down(self, n=1):
        self.screen.scroll_down(n)
        return b""

    def cursor_visible(self, visible):
        self.screen.cursor_visible = bool(visible)
        return b""

    def autowrap(self, on):
        self.screen.autowrap = bool(on)
        return b""

    def clear(self):
        self.screen.clear()
        return b""

    def reset(self):
        self.screen.reset()
        return b""

    def index(self):
        self.screen.index()
        return b""

    def nel(self):
        self.screen.nel()
        return b""

    def reverse_index(self):
        self.screen.reverse_index()
        return b""

    def set_tab(self):
        self.screen.set_tab()
        return b""

    def tab_control(self, mode):
        self.screen.tab_control(mode)
        return b""

    def set_foreground(self, color):
        self.screen.set_foreground(color)
        return b""

    def set_background(self, color):
        self.screen.set_background(color)
        return b""

    def sgr_attr(self, code):
        self.screen.sgr_attr(code)
        return b""

    def key_map(self):
        # the input direction is unchanged: reuse the byte backend's key map
        return self.base.key_map()

    # ----- rendering -----

    def after_write(self):
        self.paint()

    def paint(self):
        display = self.display
        if display is None:
            display = CursesDisplay()
            self.display = display
        display.paint(self.screen)
        # the renderer resized the screen to the terminal (curses getmaxyx());
        # feed that size into the shared geometry so CSI 0 q and the wrap model
        # match what is drawn
        if self.geometry is not None:
            self.geometry.set_size(self.screen.rows, self.screen.cols)

    def close(self):
        if self.display is not None:
            self.display.close()
            self.display = None
        super().close()


class FullScreenWriter(AmigaToHost):
    """drive a :class:`Screen` from the Amiga console stream.

    It reuses the streaming tokenizer of :class:`AmigaToHost` (and its small
    cursor model, so ``CSI 6 n`` keeps working) but applies every sequence to
    the screen through a :class:`FullScreenBackend` and emits no host bytes. The
    C0 controls, which the base class passes through literally, are handled
    here so they move the screen cursor instead.
    """

    def __init__(self, screen, backend, palette=None, reply=None, geometry=None):
        super().__init__(
            backend=backend, palette=palette, reply=reply, geometry=geometry
        )
        self.screen = screen

    def _emit_c0(self, b):
        backend = self.backend
        screen = self.screen
        if b == 0x0B:  # VT: up on the Amiga, down on most hosts
            self._back_line()
            return backend.cursor_up(1)
        if b == 0x0C:  # FF: clear the window and home the cursor
            self.row = 1
            self.col = 1
            return backend.clear()
        if b == 0x0A:  # LF: newline mode also returns to column 1
            self._newline(to_col1=self.newline_mode)
            screen.line_feed(self.newline_mode)
        elif b == 0x0D:  # CR: back to column 1
            self.col = 1
            screen.carriage_return()
        elif b == 0x08:  # BS: left one column
            if self.col > 1:
                self.col -= 1
            screen.backspace()
        elif b == 0x09:  # HT: forward to the next tab stop
            self._advance(8 - (self.col - 1) % 8)
            screen.tab()
        elif b >= 0x20 and b != 0x7F:
            # a printable character (Latin-1 bytes included)
            self._advance()
            screen.put_char(b)
        # BEL, SI, SO, DEL and ordinary bytes have no host equivalent here
        return b""

    def _emit_esc(self, final):
        # the backend applies the sequences we translate to the screen; the ones
        # we do not translate (and the bytes the base class would return) are
        # dropped rather than forwarded to the raw tty
        super()._emit_esc(final)
        return b""

    def _emit_csi(self, out, res):
        end, final, params, inter = res
        if final is None:
            return end
        final = bytes((final,))
        private = b""
        if params[:1] in (b">", b"?", b"<", b"="):
            private = params[:1]
            params = params[1:]
        # the backend applies the sequence to the screen; the bytes it would emit
        # (including the fallback for an unknown final) are discarded
        self._translate_csi(private, params, inter, final)
        return end


def make_full_screen_backend(term=None, **kwargs):
    """build the ``full`` backend; raise :class:`BackendError`.

    The ``full`` backend needs the :mod:`curses` module; without it the
    backend is not available. The byte backend for the input key map is
    the automatic one (terminfo/VT, ANSI or dumb).
    """
    if _curses is None:
        raise BackendError(
            "console backend 'full' is not available: the curses module is missing"
        )
    return FullScreenBackend(base=_auto_backend(term), **kwargs)
