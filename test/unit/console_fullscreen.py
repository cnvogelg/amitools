"""Tests for the full-screen (curses) console backend (``console/fullscreen.py``).

The cell buffer (:class:`Screen`) and the writer that drives it are pure Python
and are checked cell by cell. The curses painter is checked with a fake
``curses`` module so the test does not need a real terminal, and the
end-to-end wiring is checked through a :class:`ConsoleStream` on a pty.
"""

import os

import pytest

from amitools.vamos.console.backend import BackendError, get_host_backend
from amitools.vamos.console.fullscreen import (
    CursesDisplay,
    FullScreenBackend,
    FullScreenWriter,
    Screen,
)
from amitools.vamos.console.geometry import ConsoleGeometry, ReplyQueue
from amitools.vamos.console.device import ConsoleUnitOptions


def _text(screen, row):
    return "".join(cell[0] for cell in screen.buf[row]).rstrip()


def _rows(screen):
    return [_text(screen, r) for r in range(screen.rows)]


# ----- Screen -----


def console_fullscreen_screen_cursor_test():
    s = Screen(5, 10)
    assert (s.row, s.col) == (0, 0)
    s.cup(3, 4)
    assert (s.row, s.col) == (2, 3)
    s.cursor_up(1)
    s.cursor_backward(1)
    assert (s.row, s.col) == (1, 2)
    s.cursor_down(2)
    s.cursor_forward(3)
    assert (s.row, s.col) == (3, 5)
    s.next_line(1)
    assert (s.row, s.col) == (4, 0)
    s.previous_line(2)
    assert (s.row, s.col) == (2, 0)
    # coordinates are clamped to the screen
    s.cup(99, 99)
    assert (s.row, s.col) == (4, 9)
    s.move(-5, -5)
    assert (s.row, s.col) == (0, 0)


def console_fullscreen_screen_put_wrap_test():
    s = Screen(3, 4)
    for b in b"abc":
        s.put_char(b)
    assert _text(s, 0) == "abc"
    assert (s.row, s.col) == (0, 3)
    # the fourth char fills the last column but the wrap is deferred
    s.put_char(ord("d"))
    assert _text(s, 0) == "abcd"
    assert s._wrap_pending is True
    # the next char wraps to the next line
    s.put_char(ord("e"))
    assert _text(s, 1) == "e"
    assert (s.row, s.col) == (1, 1)
    # with autowrap off the cursor stays on the last column
    s.autowrap = False
    s.cup(1, 1)
    for b in b"xyzw":
        s.put_char(b)
    assert _text(s, 0) == "xyzw"
    assert (s.row, s.col) == (0, 3)
    # the next char overwrites the last column instead of wrapping
    s.put_char(ord("!"))
    assert _text(s, 0) == "xyz!"
    assert (s.row, s.col) == (0, 3)


def console_fullscreen_screen_wrap_scroll_test():
    s = Screen(2, 3)
    s.cup(2, 1)
    for b in b"abcdef":
        s.put_char(b)
    # the text wrapped past the last line, scrolling the first line away
    assert _rows(s) == ["abc", "def"]
    assert s.row == 1


def console_fullscreen_screen_erase_test():
    s = Screen(3, 5)
    for r in range(3):
        s.cup(r + 1, 1)
        for b in b"abcde":
            s.put_char(b)
    s.cup(2, 3)
    s.erase_line(0)
    assert _rows(s) == ["abcde", "ab", "abcde"]
    s.cup(2, 3)
    s.erase_line(1)
    assert _rows(s) == ["abcde", "", "abcde"]
    s.cup(2, 3)
    s.erase_line(2)
    assert _rows(s) == ["abcde", "", "abcde"]

    # erase_display 0: cursor to the end of the screen
    for r in range(3):
        s.cup(r + 1, 1)
        for b in b"abcde":
            s.put_char(b)
    s.cup(2, 3)
    s.erase_display(0)
    assert _rows(s) == ["abcde", "ab", ""]

    # erase_display 1: start of the screen to the cursor
    for r in range(3):
        s.cup(r + 1, 1)
        for b in b"abcde":
            s.put_char(b)
    s.cup(2, 3)
    s.erase_display(1)
    assert _rows(s) == ["", "   de", "abcde"]

    s.erase_display(2)
    assert _rows(s) == ["", "", ""]


def console_fullscreen_screen_insert_delete_lines_test():
    s = Screen(4, 3)
    for r in range(4):
        s.cup(r + 1, 1)
        s.put_char(ord("a") + r)
    s.cup(2, 1)
    s.insert_lines(1)
    assert _rows(s) == ["a", "", "b", "c"]
    s.delete_lines(2)
    assert _rows(s) == ["a", "c", "", ""]


def console_fullscreen_screen_insert_delete_chars_test():
    s = Screen(2, 6)
    s.cup(1, 1)
    for b in b"abcdef":
        s.put_char(b)
    s.cup(1, 3)
    s.insert_chars(2)
    assert _text(s, 0) == "ab  cd"
    s.delete_chars(2)
    assert _text(s, 0) == "abcd"


def console_fullscreen_screen_scroll_test():
    s = Screen(3, 2)
    for r in range(3):
        s.cup(r + 1, 1)
        s.put_char(ord("a") + r)
    s.scroll_up(1)
    assert _rows(s) == ["b", "c", ""]
    s.scroll_down(1)
    assert _rows(s) == ["", "b", "c"]
    # index at the bottom scrolls, reverse_index at the top scrolls down
    s.cup(3, 1)
    s.index()
    assert _rows(s) == ["b", "c", ""]
    s.cup(1, 1)
    s.reverse_index()
    assert _rows(s) == ["", "b", "c"]
    s.nel()
    assert s.col == 0


def console_fullscreen_screen_tabs_test():
    s = Screen(2, 20)
    s.move(0, 0)
    s.tab()
    assert s.col == 8
    s.tab()
    assert s.col == 16
    s.tab()
    assert s.col == 19  # clamped to the last column
    s.cursor_backward_tab(1)
    assert s.col == 16
    # an explicit stop replaces the default grid
    s.move(0, 2)
    s.set_tab()
    assert s.tabs == set(range(8, 20, 8)) | {2}
    s.tab_control(5)
    assert s.tabs == set()
    s.tab()
    assert s.col == 19  # no stops: to the end


def console_fullscreen_screen_pen_test():
    s = Screen(1, 4)
    s.set_foreground(4)
    s.set_background(2)
    s.attr |= 1 << 1
    s.put_char(ord("X"))
    assert s.buf[0][0] == ("X", 4, 2, 1 << 1)
    # SGR 0 resets everything
    s.sgr_attr(0)
    assert (s.fg, s.bg, s.attr) == (None, None, 0)
    # on/off codes
    s.sgr_attr(4)
    s.sgr_attr(7)
    assert s.attr == (1 << 4) | (1 << 7)
    s.sgr_attr(24)
    assert s.attr == 1 << 7
    s.sgr_attr(27)
    assert s.attr == 0


def console_fullscreen_screen_reset_test():
    s = Screen(2, 2)
    s.set_foreground(5)
    s.set_background(6)
    s.attr = 1 << 1
    s.autowrap = False
    s.cup(2, 2)
    s.put_char(ord("Z"))
    s.reset()
    assert (s.row, s.col) == (0, 0)
    assert (s.fg, s.bg, s.attr) == (None, None, 0)
    assert s.autowrap is True
    assert _rows(s) == ["", ""]


def console_fullscreen_screen_resize_test():
    s = Screen(2, 3)
    s.put_char(ord("a"))
    s.resize(4, 6)
    assert (s.rows, s.cols) == (4, 6)
    assert len(s.buf) == 4 and len(s.buf[0]) == 6
    assert _rows(s) == ["", "", "", ""]


# ----- FullScreenBackend -----


def console_fullscreen_backend_no_bytes_test():
    backend = FullScreenBackend()
    # every capability applies to the screen and emits nothing
    calls = [
        backend.cursor_up(2),
        backend.cursor_down(2),
        backend.cursor_forward(1),
        backend.cursor_backward(1),
        backend.next_line(1),
        backend.previous_line(1),
        backend.cup(2, 2),
        backend.cursor_forward_tab(1),
        backend.cursor_backward_tab(1),
        backend.erase_display(0),
        backend.erase_line(0),
        backend.insert_lines(1),
        backend.delete_lines(1),
        backend.insert_chars(1),
        backend.delete_chars(1),
        backend.scroll_up(1),
        backend.scroll_down(1),
        backend.cursor_visible(False),
        backend.autowrap(False),
        backend.clear(),
        backend.reset(),
        backend.index(),
        backend.nel(),
        backend.reverse_index(),
        backend.set_tab(),
        backend.tab_control(5),
        backend.set_foreground(3),
        backend.set_background(4),
        backend.sgr_attr(1),
    ]
    assert calls == [b""] * len(calls)
    assert backend.full_screen is True
    # the key map is delegated to the byte backend
    assert backend.key_map()["up"]


def console_fullscreen_backend_get_host_backend_test():
    if get_host_backend(backend="ansi") is None:  # pragma: no cover
        pytest.skip("no backend")
    try:
        backend = get_host_backend(backend="full")
    except BackendError:
        pytest.skip("curses not available")
    assert isinstance(backend, FullScreenBackend)
    assert backend.full_screen is True


def console_fullscreen_make_backend_no_curses_test(monkeypatch):
    import amitools.vamos.console.fullscreen as fs

    monkeypatch.setattr(fs, "_curses", None)
    with pytest.raises(BackendError):
        get_host_backend(backend="full")


def console_fullscreen_backend_paint_test():
    painted = []

    class _Display:
        def paint(self, screen):
            painted.append(_rows(screen))

        def close(self):
            painted.append("closed")

    backend = FullScreenBackend(display=_Display())
    backend.make_writer().feed(b"Hi")
    backend.after_write()
    assert painted == [["Hi", ""] + [""] * (backend.screen.rows - 2)]
    backend.close()
    assert painted[-1] == "closed"


def console_fullscreen_backend_geometry_test():
    # the paint feeds the curses-rendered size into the shared geometry, so a
    # window status request reports what is actually drawn
    fake = _FakeCurses(rows=3, cols=8)
    g = ConsoleGeometry(rows=24, cols=80)
    backend = FullScreenBackend(
        screen=Screen(24, 80), display=CursesDisplay(curses_module=fake)
    )
    q = ReplyQueue()
    w = backend.make_writer(reply=q.push, geometry=g)
    backend.after_write()
    assert (g.rows, g.cols) == (3, 8)
    assert w.feed(b"\x9b0 q") == b""
    assert q.pop() == b"\x9b1;1;3;8 r"


# ----- FullScreenWriter -----


def _writer(rows=24, cols=80):
    backend = FullScreenBackend(screen=Screen(rows, cols))
    q = ReplyQueue()
    g = ConsoleGeometry(rows=rows, cols=cols)
    w = FullScreenWriter(backend.screen, backend, reply=q.push, geometry=g)
    return w, backend.screen, q


def console_fullscreen_writer_text_test():
    w, s, _q = _writer(4, 10)
    assert w.feed(b"\x9b1;4HHi") == b""
    assert _text(s, 0) == "   Hi"
    assert (s.row, s.col) == (0, 5)


def console_fullscreen_writer_c0_test():
    w, s, _q = _writer(4, 10)
    w.feed(b"ab\r\ncd")
    assert _text(s, 0) == "ab"
    assert _text(s, 1) == "cd"
    # BS moves left, CR to column 0
    w.feed(b"\x08\x08")
    assert s.col == 0
    # VT moves up on the Amiga (not down)
    w.feed(b"\x0b")
    assert s.row == 0
    # HT to the next multiple-of-8 stop
    w.feed(b"\t")
    assert s.col == 8
    # FF clears and homes
    w.feed(b"\x0c")
    assert _rows(s) == ["", "", "", ""]
    assert (s.row, s.col) == (0, 0)


def console_fullscreen_writer_newline_alignment_test():
    # line feed mode is SET by default (the console.device RKM default), so a
    # bare LF returns to column 0 and text after a newline is left-aligned --
    # the full-screen writer has no host tty to do the CR for it
    w, s, _q = _writer(4, 10)
    w.feed(b"ab\ncd")
    assert _text(s, 0) == "ab"
    assert _text(s, 1) == "cd"
    assert (s.row, s.col) == (1, 2)
    # CSI 20 l resets the mode: LF moves down only, keeping the column
    w.feed(b"\x9b20l")
    w.feed(b"\n")
    assert (s.row, s.col) == (2, 2)


def console_fullscreen_writer_sgr_test():
    w, s, _q = _writer(2, 10)
    # Amiga char colour 1 -> palette lookup -> foreground; cell colour -> bg
    w.feed(b"\x9b31;44mX")
    _ch, fg, bg, attr = s.buf[0][0]
    assert fg is not None and bg is not None
    assert attr == 0
    # bold + reset
    w.feed(b"\x9b1m")
    assert s.attr == 1 << 1
    w.feed(b"\x9b0m")
    assert (s.fg, s.bg, s.attr) == (None, None, 0)


def console_fullscreen_writer_reply_test():
    w, _s, q = _writer(24, 80)
    # window status request -> window bounds report
    assert w.feed(b"\x9b0 q") == b""
    assert q.pop() == b"\x9b1;1;24;80 r"
    # cursor move, then device status report -> cursor position report
    w.feed(b"\x9b5;10H")
    w.feed(b"\x9b6n")
    assert q.pop() == b"\x9b5;10R"


def console_fullscreen_writer_discards_unknown_test():
    w, s, _q = _writer(4, 10)
    # an unknown non-private final is not forwarded to the raw tty
    assert w.feed(b"\x9b5z") == b""
    # an unknown ESC sequence is dropped too
    assert w.feed(b"\x1bZ") == b""
    # the screen is untouched
    assert _rows(s) == [""] * 4


def console_fullscreen_writer_split_test():
    w, s, _q = _writer(4, 10)
    # an incomplete sequence at the chunk boundary stays pending
    assert w.feed(b"\x9b1;4") == b""
    assert w.feed(b"HHi") == b""
    assert _text(s, 0) == "   Hi"


# ----- CursesDisplay (fake curses) -----


class _FakeScr:
    def __init__(self, rows, cols):
        self.rows = rows
        self.cols = cols
        self.cells = {}
        self.refreshed = 0
        self.cursor = None
        self.curs = None

    def getmaxyx(self):
        return (self.rows, self.cols)

    def addch(self, y, x, ch, attr=0):
        if y == self.rows - 1 and x == self.cols - 1:
            raise Exception("bottom right cell")  # curses quirk
        self.cells[(y, x)] = (ch, attr)

    def move(self, y, x):
        self.cursor = (y, x)

    def curs_set(self, n):
        self.curs = n

    def clear(self):
        self.cells.clear()

    def refresh(self):
        self.refreshed += 1

    def keypad(self, on):
        self.keypad_on = on


class _FakeCurses:
    A_BOLD = 0x01
    A_DIM = 0x02
    A_ITALIC = 0x04
    A_UNDERLINE = 0x08
    A_BLINK = 0x10
    A_REVERSE = 0x20
    A_INVIS = 0x40
    A_STANDOUT = 0x80
    COLORS = 256
    COLOR_PAIRS = 8

    def __init__(self, rows=5, cols=10):
        self.scr = _FakeScr(rows, cols)
        self.pairs = []
        self.started = 0
        self.ended = 0

    def initscr(self):
        return self.scr

    def noecho(self):
        pass

    def cbreak(self):
        pass

    def has_colors(self):
        return True

    def start_color(self):
        self.started += 1

    def init_pair(self, pair, fg, bg):
        self.pairs.append((pair, fg, bg))

    def color_pair(self, pair):
        return pair << 12

    def endwin(self):
        self.ended += 1


def console_fullscreen_curses_display_paint_test():
    fake = _FakeCurses(rows=4, cols=6)
    disp = CursesDisplay(curses_module=fake)
    s = Screen(4, 6)
    s.move(0, 0)
    s.put_char(ord("A"))
    s.set_foreground(1)
    s.set_background(2)
    s.attr = 1 << 1
    s.move(1, 2)
    s.put_char(ord("B"))
    disp.paint(s)
    assert fake.started == 1
    assert fake.scr.cells[(0, 0)][0] == "A"
    assert fake.scr.cells[(1, 2)][0] == "B"
    # the bold cell got the A_BOLD attribute and a colour pair
    attr = fake.scr.cells[(1, 2)][1]
    assert attr & fake.A_BOLD
    assert attr & fake.color_pair(1)
    assert fake.pairs == [(1, 1, 2)]
    # a cell with the default colours uses no colour pair
    assert fake.scr.cells[(0, 0)][1] == 0
    # the visible cursor was moved to the screen cursor
    assert fake.scr.cursor == (1, 3)
    assert fake.scr.curs == 1
    disp.close()
    assert fake.ended == 1


def console_fullscreen_curses_display_resize_test():
    fake = _FakeCurses(rows=3, cols=4)
    disp = CursesDisplay(curses_module=fake)
    s = Screen(10, 20)
    disp.paint(s)
    # the screen was resized to the terminal
    assert (s.rows, s.cols) == (3, 4)


def console_fullscreen_curses_display_hidden_cursor_test():
    fake = _FakeCurses(rows=3, cols=4)
    disp = CursesDisplay(curses_module=fake)
    s = Screen(3, 4)
    s.cursor_visible = False
    disp.paint(s)
    assert fake.scr.curs == 0


def console_fullscreen_curses_display_color_pair_limit_test():
    fake = _FakeCurses(rows=2, cols=2)
    fake.COLOR_PAIRS = 2
    disp = CursesDisplay(curses_module=fake)
    s = Screen(2, 2)
    s.set_foreground(1)
    s.put_char(ord("A"))
    s.move(0, 1)
    s.set_foreground(2)
    s.put_char(ord("B"))
    disp.paint(s)
    # only one pair fits; the second cell falls back to the default pair
    assert len(fake.pairs) == 1
    assert fake.scr.cells[(0, 1)][1] == 0


# ----- end to end through a ConsoleStream -----


def console_fullscreen_stream_set_mode_test():
    termios = pytest.importorskip("termios")
    if not hasattr(os, "openpty"):
        pytest.skip("pty not supported on this platform")
    from amitools.vamos.handler import (
        SCREEN_MODE_COOKED,
        SCREEN_MODE_MEDIUM,
        SCREEN_MODE_RAW,
    )
    from amitools.vamos.handler.console import ConsoleStream

    master, slave = os.openpty()
    slave_f = os.fdopen(slave, "rb", buffering=0)
    try:
        backend = FullScreenBackend(screen=Screen(4, 10), in_obj=slave_f)
        # even with the break signals off, a raw full-screen tty cannot edit
        # itself, so cooked mode still engages our own editor
        stream = ConsoleStream(backend, ConsoleUnitOptions(ctrl_signals=False))
        try:
            # the full-screen console keeps the tty raw (no echo / line editing)
            flags = termios.tcgetattr(slave_f.fileno())[3]
            assert not flags & (termios.ICANON | termios.ECHO)
            assert stream.editor is not None
            # cooked keeps the editor engaged with the TAB reports off
            assert stream.set_mode(SCREEN_MODE_COOKED) is True
            assert stream.editor is not None and stream.editor.medium is False
            flags = termios.tcgetattr(slave_f.fileno())[3]
            assert not flags & (termios.ICANON | termios.ECHO)
            # raw hands the keys through with no editor
            assert stream.set_mode(SCREEN_MODE_RAW) is True
            assert stream.editor is None
            # medium mode is supported: it re-engages the editor and turns the
            # TAB reports on, so the 3.2 shell can run (SetMode(2) succeeds)
            assert stream.set_mode(SCREEN_MODE_MEDIUM) is True
            assert stream.editor is not None and stream.editor.medium is True
        finally:
            stream.close()
    finally:
        slave_f.close()
        os.close(master)


def console_fullscreen_stream_medium_input_test():
    pytest.importorskip("termios")
    if not hasattr(os, "openpty"):
        pytest.skip("pty not supported on this platform")
    from amitools.vamos.handler import SCREEN_MODE_MEDIUM
    from amitools.vamos.handler.console import ConsoleStream

    painted = []

    class _Display:
        def paint(self, screen):
            painted.append(_rows(screen))

        def close(self):
            pass

    master, slave = os.openpty()
    slave_f = os.fdopen(slave, "r+b", buffering=0)
    try:
        backend = FullScreenBackend(
            screen=Screen(4, 10), display=_Display(), in_obj=slave_f, out_obj=slave_f
        )
        stream = ConsoleStream(backend)
        try:
            # the OS 3.2 shell path: SetMode(2) must succeed and then a typed
            # line is edited by our editor and returned on Return, even though
            # the host tty is raw (no host line discipline to hang on)
            assert stream.set_mode(SCREEN_MODE_MEDIUM) is True
            os.write(master, b"hi\r")
            assert stream.read(3) == b"hi\n"
        finally:
            stream.close()
    finally:
        slave_f.close()
        os.close(master)
    assert painted


def console_fullscreen_stream_pty_test():
    termios = pytest.importorskip("termios")
    if not hasattr(os, "openpty"):
        pytest.skip("pty not supported on this platform")
    from amitools.vamos.handler.console import ConsoleStream

    painted = []

    class _Display:
        def paint(self, screen):
            painted.append(_rows(screen))

        def close(self):
            pass

    master, slave = os.openpty()
    slave_f = os.fdopen(slave, "wb", buffering=0)
    try:
        attrs = termios.tcgetattr(slave_f.fileno())
        attrs[1] &= ~termios.OPOST
        termios.tcsetattr(slave_f.fileno(), termios.TCSANOW, attrs)
        backend = FullScreenBackend(
            screen=Screen(4, 10), display=_Display(), out_obj=slave_f
        )
        stream = ConsoleStream(backend)
        try:
            # nothing is written to the tty; the screen is repainted instead
            assert stream.write(b"\x9b1;4HHi") == len(b"\x9b1;4HHi")
        finally:
            stream.close()
    finally:
        slave_f.close()
        os.close(master)
    assert painted and painted[0][0] == "   Hi"
