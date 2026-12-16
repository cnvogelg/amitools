"""Console geometry: window size, DSR replies and ``SIGWINCH``.

The Amiga ``console.device`` answers a *window status request* (``CSI 0 SP q``)
with a *window bounds report* (``CSI 1;1;<rows>;<cols> SP r``) and a *device
status report* (``CSI 6 n``) with a *cursor position report*
(``CSI <row>;<col> R``). Both reports are placed in the **read** stream, so the
output translator needs a way to push bytes back into the input side; that is
the :class:`ReplyQueue`.

The size in the report is the live host tty size (``TIOCGWINSZ`` on Unix,
``GetConsoleScreenBufferInfo`` on Windows, both through ``os.get_terminal_size``),
not terminfo's static value, and it follows a host window resize: through
``SIGWINCH`` on Unix, by the live re-read on Windows (which has no such signal;
a reader that wants an event can watch ``WINDOW_BUFFER_SIZE_EVENT``, see
:mod:`amitools.vamos.console.win32`). A program may override the page/line
length with ``CSI <n> t`` / ``CSI <n> u``; sending them without a parameter
returns to the automatic (live) size.

The report formats were confirmed against the extracted ``console.device``
40.2 binary, which builds them from the literals ``\\x9b1;1;%ld;%ld r`` and
``%ld;%ldR`` (the space before ``r`` is an intermediate byte; the V53 wiki
table omits it).
"""

import os

from . import win32

try:
    import signal
except ImportError:  # pragma: no cover - exotic platform
    signal = None

# the size used when the fd is not a tty (a pipe, a redirected run, ...)
DEFAULT_ROWS = 24
DEFAULT_COLS = 80

# the CSI introducer: console.device uses the single-byte 0x9B form
CSI = b"\x9b"


class ReplyQueue:
    """a small byte queue of console reports destined for the read stream.

    The output translator pushes a report here (a window status or device
    status answer); the input side drains it before it reads the host tty, so a
    program that does ``write("CSI 0 q"); read()`` gets the report instead of
    blocking. There is no locking: the console runs the guest and its own I/O
    on one thread.
    """

    def __init__(self):
        self._data = bytearray()

    def push(self, data):
        if data:
            self._data += bytes(data)

    def has_data(self):
        return bool(self._data)

    def pop(self, size=-1):
        """remove and return up to ``size`` bytes (all when negative)"""
        if size is None or size < 0:
            size = len(self._data)
        n = min(size, len(self._data))
        data = bytes(self._data[:n])
        del self._data[:n]
        return data

    def clear(self):
        self._data.clear()


class ConsoleGeometry:
    """the console's window size and the page/line-length overrides.

    ``fd`` is the host tty to query for the live size; when it is ``None`` or
    not a tty the defaults are used. ``rows``/``cols`` pin an explicit size
    (tests, or a non-tty console).

    The Amiga console normally recomputes the page and line length from the
    window. A program that sends ``CSI <n> t`` / ``CSI <n> u`` *with* a
    parameter overrides them, and sending them *without* a parameter returns to
    the automatic (live) size. ``SIGWINCH`` marks the model dirty so a later
    :meth:`poll` re-reads it.
    """

    def __init__(self, fd=None, rows=None, cols=None):
        self.fd = fd
        self.rows = rows if rows else DEFAULT_ROWS
        self.cols = cols if cols else DEFAULT_COLS
        # explicit page/line length (CSI n t / CSI n u); None = automatic
        self.page_len = None
        self.line_len = None
        self._resized = False
        self._old_winch = None
        # reference count of the owners that installed the SIGWINCH handler
        self._installs = 0
        # set by a rendering backend (the full-screen console): its drawn size
        # is authoritative, so query() stops re-reading the tty
        self._renderer = False
        if rows is None or cols is None:
            self.query()

    # ----- live size -----

    def query(self):
        """re-read the live size; return ``(rows, cols)``.

        A rendering backend reports its own drawn size through :meth:`set_size`;
        once it has, the tty is not re-read (the renderer knows better than
        ``TIOCGWINSZ`` what it actually drew).
        """
        if not self._renderer and self.fd is not None:
            try:
                size = os.get_terminal_size(self.fd)
                self.rows = size.lines
                self.cols = size.columns
            except (OSError, ValueError):
                pass
        self._resized = False
        return self.rows, self.cols

    def poll(self):
        """re-read the size if a ``SIGWINCH`` arrived; return ``(rows, cols)``"""
        if self._resized:
            return self.query()
        return self.rows, self.cols

    def set_size(self, rows, cols):
        """set the size from the rendering backend (the full-screen console).

        ``curses`` knows its own drawn size (``getmaxyx()``); it is authoritative
        over the tty, so once set the live re-read in :meth:`query` is skipped
        and the window status report and the wrap model match what is drawn.
        """
        if rows:
            self.rows = rows
        if cols:
            self.cols = cols
        self._renderer = True

    # ----- page / line length overrides -----

    def set_page_len(self, n):
        """``CSI <n> t``: override the page length (``n`` <= 0 = automatic)"""
        self.page_len = n if n and n > 0 else None

    def set_line_len(self, n):
        """``CSI <n> u``: override the line length (``n`` <= 0 = automatic)"""
        self.line_len = n if n and n > 0 else None

    def effective_rows(self):
        return self.page_len if self.page_len is not None else self.rows

    def effective_cols(self):
        return self.line_len if self.line_len is not None else self.cols

    # ----- reports -----

    def bounds_report(self):
        """``CSI 1;1;<rows>;<cols> SP r`` (window bounds report).

        The size is re-read from the tty first so a program that resized the
        window gets the new dimensions.
        """
        self.query()
        return b"%s1;1;%d;%d r" % (CSI, self.effective_rows(), self.effective_cols())

    def cursor_report(self, row, col):
        """``CSI <row>;<col> R`` (cursor position report)"""
        return b"%s%d;%dR" % (CSI, row, col)

    # ----- SIGWINCH / resize -----

    def install(self):
        """install the ``SIGWINCH`` handler; return True when it is active.

        Only an owned interactive tty needs it. The handler is
        async-signal-safe: it only sets a flag, the size is re-read in normal
        code by :meth:`poll`.

        The install is reference-counted: the geometry is shared by the
        ``CONSOLE:`` handler and ``console.device``, so every unit that uses it
        calls :meth:`install` once and must call :meth:`restore` once; the
        handler is only removed when the last owner restores.

        Windows has no ``SIGWINCH``: there is nothing to install, and a resize
        is picked up by the live re-read in :meth:`query` (each request reads
        ``GetConsoleScreenBufferInfo`` through ``os.get_terminal_size``).
        """
        if win32.IS_WINDOWS or signal is None or self.fd is None:
            return False
        if not hasattr(signal, "SIGWINCH"):
            return False
        if self._installs:
            self._installs += 1
            return True
        try:
            self._old_winch = signal.getsignal(signal.SIGWINCH)
            signal.signal(signal.SIGWINCH, self._on_winch)
        except (ValueError, OSError, RuntimeError):
            return False
        self._installs = 1
        return True

    def _on_winch(self, signum, frame):
        # async-signal-safe: never query the tty inside a signal handler
        self._resized = True

    def restore(self):
        """release one install; remove the handler when the last owner does"""
        if not self._installs:
            return
        self._installs -= 1
        if self._installs:
            return
        if signal is not None and hasattr(signal, "SIGWINCH"):
            try:
                signal.signal(signal.SIGWINCH, self._old_winch)
            except (ValueError, OSError, RuntimeError):
                pass
