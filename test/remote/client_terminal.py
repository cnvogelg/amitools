"""Tests for the client-side terminal (remote/client/terminal.py).

The thin client owns only its local tty mode: it goes raw while the server's
engine edits and restores the original mode on exit.  The interactive cases run
against a real pty (skipped where ``openpty`` is missing); the non-interactive
cases use pipes, which are not ttys.
"""

import os
import select
from types import SimpleNamespace

import pytest

from amitools.vamos.console.modes import (
    SCREEN_MODE_COOKED,
    SCREEN_MODE_MEDIUM,
    SCREEN_MODE_RAW,
)
from amitools.vamos.remote.client.terminal import ClientTerminal


class _PtySide:
    """a tty-like object over a pty fd: isatty/fileno/read1/write/flush"""

    def __init__(self, fd):
        self.fd = fd

    def fileno(self):
        return self.fd

    def isatty(self):
        return os.isatty(self.fd)

    def read1(self, size):
        # a short wait so a test never blocks on a silent tty
        ready, _, _ = select.select([self.fd], [], [], 0.5)
        if not ready:
            return b""
        try:
            return os.read(self.fd, size)
        except OSError:
            return b""

    def write(self, data):
        return os.write(self.fd, data)

    def flush(self):
        pass


class _NotTty:
    def isatty(self):
        return False


class _Sink:
    """a non-tty output sink that collects written bytes (never blocks)"""

    def __init__(self):
        self.data = bytearray()

    def isatty(self):
        return False

    def write(self, data):
        self.data.extend(data)
        return len(data)

    def flush(self):
        pass

    def close(self):
        pass


@pytest.fixture
def pty():
    if not hasattr(os, "openpty"):
        pytest.skip("pty not supported on this platform")
    master, slave = os.openpty()
    yield SimpleNamespace(master=master, slave=slave)
    os.close(master)
    os.close(slave)


def _interactive(pty):
    # the input is the pty; the output is a sink so a test never writes back
    # into the pty (an unread master would make the tty flush block on close)
    sink = _Sink()
    term = ClientTerminal(_PtySide(pty.slave), sink)
    return term, sink


# ---------------------------------------------------------------------------
# non-interactive (pipe) streams
# ---------------------------------------------------------------------------


def client_terminal_non_interactive_test():
    rfd, wfd = os.pipe()
    out_rfd, out_wfd = os.pipe()
    in_obj = os.fdopen(rfd, "rb")
    out_obj = os.fdopen(out_wfd, "wb")
    try:
        term = ClientTerminal(in_obj, out_obj)
        assert term.is_interactive() is False
        # a piped client has no tty mode to set
        assert term.set_mode(SCREEN_MODE_RAW) is False
        assert term.set_mode(SCREEN_MODE_MEDIUM) is False
        assert term.set_mode(SCREEN_MODE_COOKED) is False
        # output reaches the stream untouched
        assert term.write_output(b"hello") == 5
        assert os.read(out_rfd, 10) == b"hello"
        term.close()
    finally:
        in_obj.close()
        out_obj.close()
        os.close(wfd)
        os.close(out_rfd)


def client_terminal_non_interactive_read_test():
    rfd, wfd = os.pipe()
    in_obj = os.fdopen(rfd, "rb")
    out_obj = _Sink()
    try:
        term = ClientTerminal(in_obj, out_obj)
        os.write(wfd, b"abc")
        assert term.read_input() == b"abc"
        term.close()
    finally:
        in_obj.close()
        os.close(wfd)


def client_terminal_non_interactive_eof_test():
    rfd, wfd = os.pipe()
    in_obj = os.fdopen(rfd, "rb")
    out_obj = _Sink()
    try:
        term = ClientTerminal(in_obj, out_obj)
        os.close(wfd)  # no writer: the read end sees EOF
        assert term.read_input() is None
        term.close()
    finally:
        in_obj.close()
        out_obj.close()


# ---------------------------------------------------------------------------
# interactive (pty) streams
# ---------------------------------------------------------------------------


def client_terminal_interactive_test(pty):
    term, _sink = _interactive(pty)
    try:
        assert term.is_interactive() is True
        assert term.mode is None
        # the server's raw mode puts the local tty into raw mode
        assert term.set_mode(SCREEN_MODE_RAW) is True
        assert term.mode == SCREEN_MODE_RAW
        # medium is the same: the server's engine asks for a raw tty
        assert term.set_mode(SCREEN_MODE_MEDIUM) is True
        assert term.mode == SCREEN_MODE_RAW
        # cooked restores the original mode
        assert term.set_mode(SCREEN_MODE_COOKED) is True
        assert term.mode == SCREEN_MODE_COOKED
    finally:
        term.close()


def client_terminal_read_input_test(pty):
    term, _ = _interactive(pty)
    try:
        # the server's raw mode is what lets a single key arrive at once
        assert term.set_mode(SCREEN_MODE_RAW) is True
        os.write(pty.master, b"x")
        assert term.read_input() == b"x"
    finally:
        term.close()


def client_terminal_write_output_test(pty):
    term, sink = _interactive(pty)
    try:
        assert term.write_output(b"hi") == 2
        assert bytes(sink.data) == b"hi"
    finally:
        term.close()


def client_terminal_restore_without_raw_test(pty):
    term, _ = _interactive(pty)
    try:
        # cooked without a prior raw switch is a no-op, not an error
        assert term.set_mode(SCREEN_MODE_COOKED) is False
    finally:
        term.close()


def client_terminal_close_restores_test(pty):
    term, _ = _interactive(pty)
    assert term.set_mode(SCREEN_MODE_RAW) is True
    saved = term._saved
    assert saved is not None
    term.close()
    # closing restored the original tty state and forgot it
    assert term._saved is None


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def client_terminal_isatty_helper_test():
    from amitools.vamos.remote.client.terminal import _fileno, _isatty

    assert _isatty(_NotTty()) is False
    assert _isatty(object()) is False
    assert _fileno(_NotTty()) is None
    assert _fileno(object()) is None
