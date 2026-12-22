"""``--raw-console``: the console as a raw BBS door connection (issue #216).

A BBS hands a door its caller as a raw byte stream: single keys, no line
editing, no echo.  Doors such as Grotte and Battle Grounds never call
SetMode() and rely on that.  With ``raw_console`` a tty is kept raw, and a
pipe or socket is an interactive stream that WaitForChar() can poll.
"""

import os
import sys
from types import SimpleNamespace

import pytest

from amitools.vamos.console.backend import AnsiBackend
from amitools.vamos.console.device import ConsoleUnitConfig, ConsoleUnitOptions
from amitools.vamos.handler import (
    SCREEN_MODE_COOKED,
    SCREEN_MODE_MEDIUM,
    SCREEN_MODE_RAW,
)
from amitools.vamos.handler.console import ConsoleHandler, ConsoleStream

termios = pytest.importorskip("termios")


@pytest.fixture
def pipe():
    rfd, wfd = os.pipe()
    rd = os.fdopen(rfd, "rb")
    yield SimpleNamespace(rd=rd, wfd=wfd)
    rd.close()
    os.close(wfd)


def console_raw_pipe_is_interactive_test(pipe):
    backend = AnsiBackend(in_obj=pipe.rd, raw_console=True)
    stream = ConsoleStream(backend, ConsoleUnitOptions(raw_console=True))
    assert stream.isatty() is True
    # a door has no host tty: it is the raw byte stream
    assert backend.is_tty_in() is False
    assert backend.is_door() is True
    # no key yet: WaitForChar() polls the pipe (timeout in microseconds)
    assert stream.wait_for_char(1000) is False
    os.write(pipe.wfd, b"ab")
    assert stream.wait_for_char(1000) is True
    # unbuffered: the second byte stays in the pipe, so a following
    # WaitForChar() still sees it (a buffered reader would hide it)
    assert stream.read1(1) == b"a"
    assert stream.wait_for_char(1000) is True
    assert stream.read(10) == b"b"
    assert stream.wait_for_char(1000) is False


def console_raw_pipe_modes_test(pipe):
    backend = AnsiBackend(in_obj=pipe.rd, raw_console=True)
    stream = ConsoleStream(backend, ConsoleUnitOptions(raw_console=True))
    # a raw stream has no modes: raw and cooked are accepted, medium is not
    assert stream.set_mode(SCREEN_MODE_RAW) is True
    assert stream.set_mode(SCREEN_MODE_COOKED) is True
    assert stream.set_mode(SCREEN_MODE_MEDIUM) is False


def console_raw_pipe_eof_test(pipe):
    backend = AnsiBackend(in_obj=pipe.rd, raw_console=True)
    stream = ConsoleStream(backend, ConsoleUnitOptions(raw_console=True))
    os.close(pipe.wfd)
    pipe.wfd = os.open(os.devnull, os.O_WRONLY)
    assert stream.read1(10) == b""


def console_pipe_without_raw_console_test(pipe):
    # without the option a pipe stays a plain non-interactive stream
    backend = AnsiBackend(in_obj=pipe.rd)
    stream = ConsoleStream(backend)
    assert stream.isatty() is False
    assert stream.wait_for_char(1000) is None
    assert stream.set_mode(SCREEN_MODE_RAW) is False


def console_raw_pipe_output_passthrough_test(monkeypatch):
    rfd, wfd = os.pipe()
    out = os.fdopen(wfd, "wb", buffering=0)
    try:
        # pretend this pipe is the host's UTF-8 stdout
        monkeypatch.setattr(
            sys, "stdout", SimpleNamespace(buffer=out, encoding="utf-8")
        )
        # without the option Latin-1 is turned into UTF-8 ...
        ConsoleStream(AnsiBackend(out_obj=out)).write(b"\xb3")
        assert os.read(rfd, 10) == b"\xc2\xb3"
        # ... a door stream passes its bytes (CP437 art) through untouched
        backend = AnsiBackend(out_obj=out, raw_console=True)
        stream = ConsoleStream(backend, ConsoleUnitOptions(raw_console=True))
        assert stream.isatty() is True
        stream.write(b"\xb3\x9b0m")
        assert os.read(rfd, 10) == b"\xb3\x9b0m"
    finally:
        out.close()
        os.close(rfd)


def console_regular_file_not_a_door_stream_test(tmp_path):
    # a redirected file is no connection: it stays non-interactive
    path = tmp_path / "input.txt"
    path.write_bytes(b"hello\n")
    with open(path, "rb") as fobj:
        backend = AnsiBackend(in_obj=fobj, raw_console=True)
        stream = ConsoleStream(backend, ConsoleUnitOptions(raw_console=True))
        assert stream.isatty() is False
        assert backend.is_door() is False


def _lflag(fd):
    return termios.tcgetattr(fd)[3]


@pytest.fixture
def tty():
    if not hasattr(os, "openpty"):
        pytest.skip("pty not supported on this platform")
    master_fd, slave_fd = os.openpty()
    # like sys.stdin.buffer: a buffered reader on the tty
    slave = os.fdopen(slave_fd, "rb")
    yield SimpleNamespace(slave=slave, fd=slave_fd, master=master_fd)
    slave.close()
    os.close(master_fd)


def console_raw_tty_stays_raw_test(tty):
    backend = AnsiBackend(in_obj=tty.slave, raw_console=True)
    stream = ConsoleStream(
        backend, ConsoleUnitOptions(ctrl_signals=False, raw_console=True)
    )
    try:
        # raw from the start: no line editing, no echo, no line editor
        assert stream.editor is None
        assert not _lflag(tty.fd) & (termios.ICANON | termios.ECHO)
        # a cooked request does not bring line editing back
        assert stream.set_mode(SCREEN_MODE_COOKED) is True
        assert not _lflag(tty.fd) & (termios.ICANON | termios.ECHO)
        assert stream.set_mode(SCREEN_MODE_MEDIUM) is False
        # a single key is readable at once
        os.write(tty.master, b"y")
        assert stream.wait_for_char(100_000) is True
        assert stream.read1(1) == b"y"
    finally:
        stream.close()


def console_tty_without_raw_console_test(tty):
    backend = AnsiBackend(in_obj=tty.slave)
    stream = ConsoleStream(backend, ConsoleUnitOptions(ctrl_signals=False))
    try:
        # the host tty keeps the line editing until SetMode() asks for raw
        assert _lflag(tty.fd) & termios.ICANON
        assert stream.set_mode(SCREEN_MODE_RAW) is True
        assert not _lflag(tty.fd) & termios.ICANON
        assert stream.set_mode(SCREEN_MODE_COOKED) is True
        assert _lflag(tty.fd) & termios.ICANON
    finally:
        stream.close()


def console_handler_passes_raw_console_test(pipe, monkeypatch):
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=pipe.rd))
    handler = ConsoleHandler("console", ConsoleUnitConfig(raw_console=True))
    fh = handler.find_input("")
    assert fh.fobj.isatty() is True
    assert handler.set_mode(fh, SCREEN_MODE_RAW) is True
    os.write(pipe.wfd, b"k")
    assert handler.wait_for_char(fh, 1000) is True
    assert handler.read(fh, 4) == b"k"


def console_handler_backend_factory_test(pipe):
    # a backend factory owns its own transport: the handler builds its unit
    # over the injected backend, so the console never touches the host's
    # stdin/stdout (the server injects a remote backend this way)
    backend = AnsiBackend(in_obj=pipe.rd, raw_console=True)
    seen = []

    def factory(cfg):
        seen.append(cfg)
        return backend

    config = ConsoleUnitConfig(raw_console=True)
    handler = ConsoleHandler("console", config, backend_factory=factory)
    # the unit is built lazily, over the injected backend
    assert handler._console is None
    unit = handler._unit()
    assert unit.backend is backend
    assert seen == [config]
    # and it drives the injected stream, not the host tty
    fh = handler.find_input("")
    assert fh.fobj is unit
    assert handler.set_mode(fh, SCREEN_MODE_RAW) is True
    os.write(pipe.wfd, b"k")
    assert handler.wait_for_char(fh, 1000) is True
    assert handler.read(fh, 4) == b"k"
    handler.shutdown()
    assert handler._console is None
