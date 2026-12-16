"""Tests for the host backend transport (``console/backend.py``).

A backend is the whole host side of the console: it owns the host stream(s)
(a tty, a raw pipe/socket door or a redirected file) and the termios/raw-mode
handling. These tests pin the byte transport (read/write/fileno/poll) and the
raw-mode termios flags; the byte *capabilities* are covered in
``console_backend.py``.
"""

import io
import os
import sys
from types import SimpleNamespace

from amitools.vamos.console.backend import HostBackend, _stream_fd, get_host_backend
from amitools.vamos.handler import SCREEN_MODE_COOKED, SCREEN_MODE_RAW


def console_transport_base_defaults_test():
    # a capability-only backend (no streams) has an inert transport
    backend = HostBackend()
    assert backend.is_tty_in() is False
    assert backend.is_tty_out() is False
    assert backend.is_tty() is False
    assert backend.is_interactive() is False
    assert backend.is_door() is False
    assert backend.fileno() is None
    assert backend.read() == b""
    assert backend.read1() == b""
    assert backend.write(b"x") == 1
    assert backend.tell() == 0
    assert backend.seek(0) == 0
    assert backend.flush() is None
    assert backend.set_mode(0) is False
    assert backend.wait_for_char(0) is None
    assert backend.close() is None
    assert backend.out_encoding() is None
    assert backend.in_encoding() is None


def console_transport_stream_plain_test():
    # a redirected file is not interactive: bytes pass through untouched
    buf = io.BytesIO(b"hello")
    backend = HostBackend(in_obj=buf)
    assert backend.is_tty_in() is False
    assert backend.is_tty_out() is False
    assert backend.is_interactive() is False
    assert backend.wait_for_char(0) is None
    assert backend.set_mode(0) is False
    assert backend.read(3) == b"hel"
    assert backend.read1(2) == b"lo"
    # write passes through and reports the input length
    out = io.BytesIO()
    backend = HostBackend(out_obj=out)
    assert backend.write(b"abc") == 3
    assert out.getvalue() == b"abc"
    # close never closes the wrapped stream
    backend.close()
    assert out.closed is False


def console_transport_stream_door_test():
    # a pipe/socket door is a live, pollable byte stream read unbuffered
    rfd, wfd = os.pipe()
    rd = os.fdopen(rfd, "rb")
    try:
        backend = HostBackend(in_obj=rd, raw_console=True)
        assert backend.is_tty_in() is False
        assert backend.is_door() is True
        assert backend.is_interactive() is True
        assert backend.wait_for_char(1000) is False
        os.write(wfd, b"ab")
        assert backend.wait_for_char(1000) is True
        # unbuffered: the second byte stays in the pipe, so a following
        # WaitForChar() still sees it (a buffered reader would hide it)
        assert backend.read1(1) == b"a"
        assert backend.wait_for_char(1000) is True
        assert backend.read(10) == b"b"
        assert backend.wait_for_char(1000) is False
    finally:
        rd.close()
        os.close(wfd)


def console_transport_stream_door_eof_test():
    rfd, wfd = os.pipe()
    rd = os.fdopen(rfd, "rb")
    try:
        backend = HostBackend(in_obj=rd, raw_console=True)
        os.close(wfd)
        wfd = os.open(os.devnull, os.O_WRONLY)
        assert backend.read1(10) == b""
    finally:
        rd.close()
        os.close(wfd)


def console_transport_stream_fd_test(tmp_path):
    # only a pipe or socket has a door fd; a regular file and a plain buffer do
    rfd, wfd = os.pipe()
    try:
        rd = os.fdopen(rfd, "rb")
        try:
            assert _stream_fd(rd) == rfd
        finally:
            rd.close()
    finally:
        os.close(wfd)
    path = tmp_path / "f"
    path.write_bytes(b"x")
    with open(path, "rb") as fobj:
        assert _stream_fd(fobj) is None
    assert _stream_fd(io.BytesIO()) is None


def console_transport_out_encoding_test(monkeypatch):
    # the backend only reports the host output encoding; the unit translates
    out = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", SimpleNamespace(buffer=out, encoding="utf-8"))
    assert HostBackend(out_obj=out).out_encoding() == "utf-8"
    # a stream that is not the host's text output reports no encoding
    other = io.BytesIO()
    assert HostBackend(out_obj=other).out_encoding() is None
    # a raw door passes its bytes through untouched
    rfd, wfd = os.pipe()
    try:
        backend = HostBackend(out_obj=os.fdopen(wfd, "wb"), raw_console=True)
        assert backend.out_encoding() is None
    finally:
        os.close(rfd)


def console_transport_in_encoding_test(monkeypatch):
    # the backend only reports the host input encoding; the unit translates
    inp = io.BytesIO()
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=inp, encoding="utf-8"))
    assert HostBackend(in_obj=inp).in_encoding() == "utf-8"
    # a stream that is not the host's text input reports no encoding
    other = io.BytesIO()
    assert HostBackend(in_obj=other).in_encoding() is None
    # a raw door passes its bytes through untouched
    rfd, wfd = os.pipe()
    rd = os.fdopen(rfd, "rb")
    try:
        backend = HostBackend(in_obj=rd, raw_console=True)
        assert backend.in_encoding() is None
    finally:
        rd.close()
        os.close(wfd)


def console_transport_get_host_backend_streams_test():
    # the selector wires the transport into the resolved backend
    buf = io.BytesIO(b"hi")
    out = io.BytesIO()
    backend = get_host_backend(backend="ansi", in_obj=buf, out_obj=out)
    assert backend.read(2) == b"hi"
    assert backend.write(b"x") == 1
    assert out.getvalue() == b"x"


def console_transport_raw_disables_isig_test(monkeypatch):
    # raw mode must disable ISIG when the console captures the break keys, so
    # Ctrl+C/D/E/F reach the editor instead of the kernel turning Ctrl+C into
    # SIGINT and swallowing the byte
    import amitools.vamos.console.backend as backend_mod

    class _FakeTermios:
        ICRNL = 0x100
        IXON = 0x400
        ECHO = 0x8
        ICANON = 0x2
        IEXTEN = 0x8000
        ISIG = 0x1
        TCSANOW = 0
        TCSAFLUSH = 2

        def __init__(self):
            # [iflag, oflag, cflag, lflag, ispeed, ospeed, cc]
            self.state = [0xFFFFFFFF, 0, 0, 0xFFFFFFFF, 0, 0, []]

        def tcgetattr(self, fd):
            return list(self.state)

        def tcsetattr(self, fd, when, state):
            self.state = list(state)

    fake = _FakeTermios()
    monkeypatch.setattr(backend_mod, "termios", fake)

    class _Obj:
        def fileno(self):
            return 0

    # capture_signals on: raw clears ISIG (and IXON), cooked restores them
    backend = HostBackend(in_obj=_Obj(), capture_signals=True)
    assert backend.set_mode(SCREEN_MODE_RAW) is True
    iflag, lflag = fake.state[0], fake.state[3]
    assert not (lflag & fake.ISIG)
    assert not (lflag & fake.ICANON)
    assert not (lflag & fake.ECHO)
    assert not (iflag & fake.ICRNL)
    assert not (iflag & fake.IXON)
    assert backend.set_mode(SCREEN_MODE_COOKED) is True
    iflag, lflag = fake.state[0], fake.state[3]
    assert lflag & fake.ISIG
    assert lflag & fake.ICANON
    assert iflag & fake.ICRNL
    assert iflag & fake.IXON

    # capture_signals off (--no-ctrl-signals): raw keeps ISIG, so Ctrl+C keeps
    # interrupting the host process
    backend = HostBackend(in_obj=_Obj())
    assert backend.set_mode(SCREEN_MODE_RAW) is True
    assert fake.state[3] & fake.ISIG
    assert fake.state[0] & fake.IXON
