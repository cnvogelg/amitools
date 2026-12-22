"""Tests for the console geometry, the report reply queue and ``SIGWINCH``.

The geometry feeds the window bounds report (``CSI 1;1;<rows>;<cols> SP r``)
and the cursor position report (``CSI <row>;<col> R``); the reply queue is the
loopback that puts a report the output translator generated into the read
stream. The pty test drives the live size through ``TIOCSWINSZ``.
"""

import os
import signal

import pytest

from amitools.vamos.console.geometry import (
    DEFAULT_COLS,
    DEFAULT_ROWS,
    ConsoleGeometry,
    ReplyQueue,
)


def _set_winsize(fd, rows, cols):
    import fcntl
    import struct
    import termios

    winsize = struct.pack("HHHH", rows, cols, 0, 0)
    fcntl.ioctl(fd, termios.TIOCSWINSZ, winsize)


def console_reply_queue_test():
    q = ReplyQueue()
    assert q.has_data() is False
    assert q.pop() == b""
    assert q.pop(4) == b""
    q.push(b"abc")
    q.push(b"")  # an empty push is a no-op
    assert q.has_data() is True
    assert q.pop(2) == b"ab"
    assert q.pop() == b"c"
    assert q.has_data() is False
    q.push(b"xy")
    q.clear()
    assert q.has_data() is False


def console_geometry_defaults_test():
    g = ConsoleGeometry(rows=30, cols=100)
    assert (g.rows, g.cols) == (30, 100)
    assert g.effective_rows() == 30
    assert g.effective_cols() == 100
    # no fd: query keeps the pinned size
    assert g.query() == (30, 100)
    assert g.poll() == (30, 100)
    # a geometry without a size falls back to the defaults
    d = ConsoleGeometry()
    assert d.rows == DEFAULT_ROWS
    assert d.cols == DEFAULT_COLS


def console_geometry_page_line_override_test():
    g = ConsoleGeometry(rows=24, cols=80)
    # no override: the live size
    assert g.bounds_report() == b"\x9b1;1;24;80 r"
    # CSI 24 t -> page length override, CSI 40 u -> line length override
    g.set_page_len(10)
    assert g.effective_rows() == 10
    assert g.bounds_report() == b"\x9b1;1;10;80 r"
    g.set_line_len(40)
    assert g.bounds_report() == b"\x9b1;1;10;40 r"
    # an omitted or zero parameter returns to automatic
    g.set_page_len(0)
    g.set_line_len(None)
    assert g.bounds_report() == b"\x9b1;1;24;80 r"


def console_geometry_cursor_report_test():
    g = ConsoleGeometry(rows=24, cols=80)
    assert g.cursor_report(12, 40) == b"\x9b12;40R"
    assert g.cursor_report(1, 1) == b"\x9b1;1R"


def console_geometry_live_query_test():
    if not hasattr(os, "openpty"):
        pytest.skip("pty not supported on this platform")

    master, slave = os.openpty()
    try:
        _set_winsize(master, 24, 80)
        g = ConsoleGeometry(slave)
        assert (g.rows, g.cols) == (24, 80)
        # the report follows a live resize (TIOCSWINSZ on the master)
        _set_winsize(master, 40, 120)
        assert g.bounds_report() == b"\x9b1;1;40;120 r"
        assert (g.rows, g.cols) == (40, 120)
    finally:
        os.close(slave)
        os.close(master)


def console_geometry_set_size_test():
    # a rendering backend's size is authoritative: once set, query() no longer
    # re-reads the tty, so the report matches what was drawn
    if not hasattr(os, "openpty"):
        pytest.skip("pty not supported on this platform")

    master, slave = os.openpty()
    try:
        _set_winsize(master, 24, 80)
        g = ConsoleGeometry(slave)
        assert (g.rows, g.cols) == (24, 80)
        g.set_size(3, 8)
        assert (g.rows, g.cols) == (3, 8)
        # a live tty resize no longer clobbers the rendered size
        _set_winsize(master, 40, 120)
        assert g.query() == (3, 8)
        assert g.bounds_report() == b"\x9b1;1;3;8 r"
    finally:
        os.close(slave)
        os.close(master)


def console_geometry_sigwinch_test():
    if not hasattr(os, "openpty"):
        pytest.skip("pty not supported on this platform")
    if not hasattr(signal, "SIGWINCH"):
        pytest.skip("no SIGWINCH on this platform")

    master, slave = os.openpty()
    old = signal.getsignal(signal.SIGWINCH)
    g = None
    try:
        _set_winsize(master, 24, 80)
        g = ConsoleGeometry(slave)
        assert g.install() is True
        # the install is reference-counted: a second owner keeps the handler
        assert g.install() is True
        _set_winsize(master, 40, 120)
        os.kill(os.getpid(), signal.SIGWINCH)
        # the handler only marks the model dirty; poll re-reads the live size
        assert g._resized is True
        assert g.poll() == (40, 120)
        assert (g.rows, g.cols) == (40, 120)
        assert g._resized is False
        # one owner restoring keeps the handler for the others ...
        g.restore()
        assert signal.getsignal(signal.SIGWINCH) is not old
        # ... the last owner removes it; a further restore is a no-op
        g.restore()
        assert signal.getsignal(signal.SIGWINCH) is old
        g.restore()
    finally:
        if g is not None:
            g.restore()
        assert signal.getsignal(signal.SIGWINCH) is old
        os.close(slave)
        os.close(master)


def console_geometry_install_without_fd_test():
    # no fd: there is nothing to watch, so install is a no-op
    g = ConsoleGeometry(rows=24, cols=80)
    assert g.install() is False
    g.restore()  # safe to call even when not installed
