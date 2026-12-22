"""Tests for the client console protocol driver (remote/client/console.py).

The thin client moves bytes and applies the server's ``SET_MODE``; the line
editor, the ESC/CSI translation and the charset conversion live on the server.
The console is driven directly over a socketpair so each message and the
resulting client reaction can be checked in isolation.
"""

import socket

import pytest

from amitools.vamos.console.modes import SCREEN_MODE_RAW
from amitools.vamos.remote import protocol
from amitools.vamos.remote.channel import FrameChannel
from amitools.vamos.remote.client.console import ClientConsole, client_caps
from amitools.vamos.remote.protocol import (
    CAP_EDITOR,
    CAP_RAW_TTY,
    EOF_DETACH,
    ERR_BAD_MESSAGE,
    ERR_SESSION_DENIED,
    FLAG_OPTIONAL,
    MSG_CLOSE,
    MSG_EOF,
    MSG_ERROR,
    MSG_EXIT,
    MSG_INPUT,
    MSG_OUTPUT,
    MSG_PING,
    MSG_PONG,
    MSG_SET_MODE,
)


@pytest.fixture
def pair():
    a, b = socket.socketpair()
    yield FrameChannel(a), FrameChannel(b)
    a.close()
    b.close()


class _FakeTerminal:
    """a scripted ClientTerminal double"""

    def __init__(self, in_data=b""):
        self.in_data = bytearray(in_data)
        self.output = bytearray()
        self.modes = []
        self.closed = False

    def read_input(self, size=4096):
        if not self.in_data:
            return None
        data = bytes(self.in_data[:size])
        del self.in_data[:size]
        return data

    def write_output(self, data):
        self.output.extend(data)
        return len(data)

    def set_mode(self, mode):
        self.modes.append(mode)
        return True

    def close(self):
        self.closed = True


# ---------------------------------------------------------------------------
# capabilities
# ---------------------------------------------------------------------------


class _Tty:
    def isatty(self):
        return True


class _NotTty:
    def isatty(self):
        return False


def client_caps_test():
    tty = _Tty()
    assert client_caps(tty, tty) == CAP_RAW_TTY | CAP_EDITOR
    # a one-command passthrough is interactive but offers no editor
    assert client_caps(tty, tty, passthru=True) == 0
    # no tty at all: no capabilities
    assert client_caps(_NotTty(), _NotTty()) == 0
    # both directions must be a tty
    assert client_caps(tty, _NotTty()) == 0


# ---------------------------------------------------------------------------
# receiving
# ---------------------------------------------------------------------------


def client_console_output_test(pair):
    srv, cli = pair
    term = _FakeTerminal()
    console = ClientConsole(cli, term)
    srv.write_frame(MSG_OUTPUT, b"hi")
    console._read_frame()
    assert bytes(term.output) == b"hi"


def client_console_set_mode_test(pair):
    srv, cli = pair
    term = _FakeTerminal()
    console = ClientConsole(cli, term)
    # the server's engine decides the mode; the client only applies it
    srv.write_frame(MSG_SET_MODE, protocol.pack_set_mode(SCREEN_MODE_RAW, True))
    console._read_frame()
    assert term.modes == [SCREEN_MODE_RAW]


def client_console_ping_pong_test(pair):
    srv, cli = pair
    console = ClientConsole(cli, _FakeTerminal())
    srv.write_frame(MSG_PING, protocol.pack_ping(7))
    console._read_frame()
    frame = srv.read_frame()
    assert frame.type == MSG_PONG
    assert protocol.unpack_pong(frame.payload) == 7


def client_console_exit_test(pair):
    srv, cli = pair
    console = ClientConsole(cli, _FakeTerminal())
    srv.write_frame(MSG_EXIT, protocol.pack_exit(3))
    console._read_frame()
    assert console.closed is True
    assert console.exit_code == 3


def client_console_close_test(pair):
    srv, cli = pair
    console = ClientConsole(cli, _FakeTerminal())
    srv.write_frame(MSG_CLOSE, protocol.pack_close(0))
    console._read_frame()
    assert console.closed is True
    assert console.error is None


def client_console_error_test(pair):
    srv, cli = pair
    console = ClientConsole(cli, _FakeTerminal())
    srv.write_frame(MSG_ERROR, protocol.pack_error(ERR_SESSION_DENIED, "nope"))
    console._read_frame()
    assert console.error == (ERR_SESSION_DENIED, "nope")
    assert console.closed is True


def client_console_optional_skipped_test(pair):
    srv, cli = pair
    console = ClientConsole(cli, _FakeTerminal())
    srv.write_frame(0x7E, b"junk", flags=FLAG_OPTIONAL)
    console._read_frame()
    assert console.closed is False
    assert console.error is None


def client_console_unexpected_message_test(pair):
    srv, cli = pair
    console = ClientConsole(cli, _FakeTerminal())
    srv.write_frame(0x7E, b"")
    console._read_frame()
    assert console.error[0] == ERR_BAD_MESSAGE
    assert console.closed is True


def client_console_peer_close_test(pair):
    srv, cli = pair
    console = ClientConsole(cli, _FakeTerminal())
    srv.close()
    console._read_frame()
    assert console.closed is True


# ---------------------------------------------------------------------------
# sending
# ---------------------------------------------------------------------------


def client_console_send_frames_test(pair):
    srv, cli = pair
    console = ClientConsole(cli, _FakeTerminal())
    console.send_input(b"abc")
    frame = srv.read_frame()
    assert frame.type == MSG_INPUT
    assert frame.payload == b"abc"
    console.send_eof()
    frame = srv.read_frame()
    assert frame.type == MSG_EOF
    assert protocol.unpack_eof(frame.payload) == EOF_DETACH


def client_console_send_input_ignores_empty_test(pair):
    srv, cli = pair
    console = ClientConsole(cli, _FakeTerminal())
    console.send_input(b"")
    # nothing is sent; a following frame is the first on the wire
    console.send_input(b"z")
    frame = srv.read_frame()
    assert frame.type == MSG_INPUT
    assert frame.payload == b"z"


def client_console_ping_test(pair):
    srv, cli = pair
    console = ClientConsole(cli, _FakeTerminal())
    console._send_ping()
    frame = srv.read_frame()
    assert frame.type == MSG_PING
    assert protocol.unpack_ping(frame.payload) == 1


def client_console_local_input_test(pair):
    srv, cli = pair
    term = _FakeTerminal(in_data=b"abc")
    console = ClientConsole(cli, term)
    console._read_local()
    assert console.input_eof is False
    frame = srv.read_frame()
    assert frame.type == MSG_INPUT
    # the bytes go to the server's editor untouched
    assert frame.payload == b"abc"


def client_console_local_eof_test(pair):
    srv, cli = pair
    term = _FakeTerminal()  # read_input -> None
    console = ClientConsole(cli, term)
    console._read_local()
    assert console.input_eof is True
    frame = srv.read_frame()
    assert frame.type == MSG_EOF
    assert protocol.unpack_eof(frame.payload) == EOF_DETACH


# ---------------------------------------------------------------------------
# the select loop and shutdown
# ---------------------------------------------------------------------------


def client_console_run_test(pair):
    srv, cli = pair
    term = _FakeTerminal()
    console = ClientConsole(cli, term)
    # the server writes output and then ends the session
    srv.write_frame(MSG_OUTPUT, b"hi")
    srv.write_frame(MSG_EXIT, protocol.pack_exit(5))
    assert console.run(None) == 5
    assert bytes(term.output) == b"hi"


def client_console_close_method_test(pair):
    srv, cli = pair
    term = _FakeTerminal()
    console = ClientConsole(cli, term)
    console.close()
    assert console.closed is True
    assert term.closed is True
    assert cli.closed is True
