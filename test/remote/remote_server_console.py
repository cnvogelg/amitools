"""server-side remote console: the transport streams and the remote backend."""

import socket

import pytest

from amitools.vamos.console.device import ConsoleUnit, ConsoleUnitOptions
from amitools.vamos.console.geometry import ConsoleGeometry
from amitools.vamos.console.modes import SCREEN_MODE_MEDIUM, SCREEN_MODE_RAW
from amitools.vamos.remote import protocol
from amitools.vamos.remote.protocol import (
    CAP_EDITOR,
    CAP_RAW_TTY,
    FLAG_OPTIONAL,
    MSG_INPUT,
    MSG_MODE_ACK,
    MSG_OUTPUT,
    MSG_PING,
    MSG_PONG,
    MSG_SET_MODE,
    SIGBREAKF_CTRL_C,
    ProtocolError,
)
from amitools.vamos.remote.server.console import (
    ConsoleWaiter,
    FrameChannel,
    RawConsoleStream,
    RawRemoteBackend,
    RemoteBackend,
    RemoteConsoleStream,
)
from amitools.vamos.schedule import TaskState


@pytest.fixture
def pair():
    a, b = socket.socketpair()
    yield FrameChannel(a), FrameChannel(b)
    a.close()
    b.close()


# ---------------------------------------------------------------------------
# the framed transport stream
# ---------------------------------------------------------------------------


def remote_server_console_write_test(pair):
    srv, cli = pair
    stream = RemoteConsoleStream(srv, caps=CAP_EDITOR | CAP_RAW_TTY)
    assert stream.isatty() is True
    assert stream.write(b"hello") == 5
    frame = cli.read_frame()
    assert frame.type == MSG_OUTPUT
    assert frame.payload == b"hello"


def remote_server_console_write_split_test(pair):
    srv, cli = pair
    stream = RemoteConsoleStream(srv, caps=CAP_EDITOR)
    payload = bytes(range(256)) * 4
    assert stream.write(payload) == len(payload)
    received = b""
    while len(received) < len(payload):
        frame = cli.read_frame()
        assert frame.type == MSG_OUTPUT
        received += frame.payload
    assert received == payload


def remote_server_console_read_test(pair):
    srv, cli = pair
    stream = RemoteConsoleStream(srv)
    cli.write_frame(MSG_INPUT, b"abc")
    assert stream.read1(10) == b"abc"


def remote_server_console_read_limited_test(pair):
    srv, cli = pair
    stream = RemoteConsoleStream(srv)
    cli.write_frame(MSG_INPUT, b"abcdef")
    assert stream.read1(3) == b"abc"
    assert stream.read1(3) == b"def"


def remote_server_console_read_break_first_test(pair):
    srv, cli = pair
    breaks = []
    stream = RemoteConsoleStream(srv, break_handler=breaks.append)
    # a BREAK before the input is handled while waiting for a byte
    cli.write_frame(protocol.MSG_BREAK, protocol.pack_break(SIGBREAKF_CTRL_C))
    cli.write_frame(MSG_INPUT, b"z")
    assert stream.read1(1) == b"z"
    assert breaks == [SIGBREAKF_CTRL_C]


def remote_server_console_eof_test(pair):
    srv, cli = pair
    stream = RemoteConsoleStream(srv)
    cli.write_frame(protocol.MSG_EOF, protocol.pack_eof())
    assert stream.read1(1) == b""


def remote_server_console_set_mode_test(pair):
    srv, cli = pair
    stream = RemoteConsoleStream(srv, caps=CAP_EDITOR, medium_mode=True)
    assert stream.set_mode(SCREEN_MODE_MEDIUM) is True
    frame = cli.read_frame()
    assert frame.type == MSG_SET_MODE
    assert protocol.unpack_set_mode(frame.payload) == (SCREEN_MODE_MEDIUM, True)
    # the client confirms the mode; the server records the ack
    cli.write_frame(MSG_MODE_ACK, protocol.pack_mode_ack(SCREEN_MODE_MEDIUM, True))
    cli.write_frame(MSG_INPUT, b"q")
    assert stream.read1(1) == b"q"
    assert stream.last_mode == SCREEN_MODE_MEDIUM
    assert stream.last_mode_ok is True


def remote_server_console_set_mode_medium_unsupported_test(pair):
    srv, cli = pair
    # no editor capability: medium mode is reported unsupported
    stream = RemoteConsoleStream(srv, caps=0, medium_mode=True)
    assert stream.set_mode(SCREEN_MODE_MEDIUM) is False
    _, medium_ok = protocol.unpack_set_mode(cli.read_frame().payload)
    assert medium_ok is False
    # raw/cooked are always accepted
    assert stream.set_mode(SCREEN_MODE_RAW) is True
    _, medium_ok = protocol.unpack_set_mode(cli.read_frame().payload)
    assert medium_ok is False


def remote_server_console_set_mode_medium_disabled_test(pair):
    srv, cli = pair
    # the server's own medium_mode is off
    stream = RemoteConsoleStream(srv, caps=CAP_EDITOR, medium_mode=False)
    assert stream.set_mode(SCREEN_MODE_MEDIUM) is False
    _, medium_ok = protocol.unpack_set_mode(cli.read_frame().payload)
    assert medium_ok is False


def remote_server_console_wait_for_char_test(pair):
    srv, cli = pair
    stream = RemoteConsoleStream(srv)
    assert stream.wait_for_char(0) is False
    cli.write_frame(MSG_INPUT, b"x")
    assert stream.wait_for_char(100000) is True
    assert stream.read1(1) == b"x"


def remote_server_console_wait_for_char_break_test(pair):
    srv, cli = pair
    breaks = []
    stream = RemoteConsoleStream(srv, break_handler=breaks.append)
    # a BREAK arrives while polling; it is handled and the poll keeps waiting
    cli.write_frame(protocol.MSG_BREAK, protocol.pack_break(SIGBREAKF_CTRL_C))
    assert stream.wait_for_char(100000) is False
    assert breaks == [SIGBREAKF_CTRL_C]


def remote_server_console_ping_pong_test(pair):
    srv, cli = pair
    stream = RemoteConsoleStream(srv)
    cli.write_frame(MSG_PING, protocol.pack_ping(42))
    cli.write_frame(MSG_INPUT, b"a")
    assert stream.read1(1) == b"a"
    frame = cli.read_frame()
    assert frame.type == MSG_PONG
    assert protocol.unpack_pong(frame.payload) == 42


def remote_server_console_optional_skipped_test(pair):
    srv, cli = pair
    stream = RemoteConsoleStream(srv)
    # an unknown OPTIONAL message is skipped
    cli.write_frame(0x7E, b"junk", flags=FLAG_OPTIONAL)
    cli.write_frame(MSG_INPUT, b"ok")
    assert stream.read1(2) == b"ok"


def remote_server_console_unexpected_message_test(pair):
    srv, cli = pair
    stream = RemoteConsoleStream(srv)
    cli.write_frame(0x7E, b"")  # unknown, not optional
    with pytest.raises(ProtocolError):
        stream.read1(1)


def remote_server_console_close_test(pair):
    srv, cli = pair
    stream = RemoteConsoleStream(srv)
    stream.close()
    # a CLOSE frame is sent and the channel is closed
    frame = cli.read_frame()
    assert frame.type == protocol.MSG_CLOSE
    assert stream.channel.closed is True


# ---------------------------------------------------------------------------
# the remote backend: the engine over the transport
# ---------------------------------------------------------------------------


def _unit(backend, **opts):
    opts.setdefault("medium_mode", True)
    opts.setdefault("ctrl_signals", False)
    opts.setdefault("geometry", ConsoleGeometry(None))
    return ConsoleUnit(backend, ConsoleUnitOptions(**opts))


def remote_server_console_backend_interactive_translates_test(pair):
    srv, cli = pair
    stream = RemoteConsoleStream(srv, caps=CAP_EDITOR | CAP_RAW_TTY)
    backend = RemoteBackend(stream, caps=CAP_EDITOR | CAP_RAW_TTY)
    assert backend.is_tty_in() is True
    assert backend.is_tty_out() is True
    assert backend.is_interactive() is True
    assert backend.fileno() is None
    # an interactive client is a UTF-8 host
    assert backend.out_encoding() == "utf-8"
    assert backend.in_encoding() == "utf-8"
    unit = _unit(backend)
    # the engine turns the Amiga cursor-home into the host's ANSI form
    assert unit.write(b"\x9b1;1H") == 5
    frame = cli.read_frame()
    assert frame.type == MSG_OUTPUT
    assert frame.payload == b"\x1b[1;1H"


def remote_server_console_backend_piped_passthrough_test(pair):
    srv, cli = pair
    stream = RemoteConsoleStream(srv, caps=0)
    backend = RemoteBackend(stream, caps=0)
    # a piped client is not a tty: no translation, no charset conversion
    assert backend.is_tty_in() is False
    assert backend.is_interactive() is False
    assert backend.out_encoding() is None
    unit = _unit(backend)
    # the Amiga bytes pass through untouched
    assert unit.write(b"\x9b1;1H") == 5
    frame = cli.read_frame()
    assert frame.type == MSG_OUTPUT
    assert frame.payload == b"\x9b1;1H"


def remote_server_console_backend_reads_input_test(pair):
    srv, cli = pair
    stream = RemoteConsoleStream(srv, caps=CAP_RAW_TTY)
    backend = RemoteBackend(stream, caps=CAP_RAW_TTY)
    unit = _unit(backend)
    cli.write_frame(MSG_INPUT, b"a")
    assert unit.read1(1) == b"a"


def remote_server_console_backend_set_mode_test(pair):
    srv, cli = pair
    stream = RemoteConsoleStream(srv, caps=CAP_EDITOR | CAP_RAW_TTY, medium_mode=True)
    backend = RemoteBackend(stream, caps=CAP_EDITOR | CAP_RAW_TTY, medium_mode=True)
    # an interactive client can go raw; the engine tells it to
    assert backend.set_mode(SCREEN_MODE_RAW) is True
    frame = cli.read_frame()
    assert frame.type == MSG_SET_MODE
    assert protocol.unpack_set_mode(frame.payload) == (SCREEN_MODE_RAW, True)
    # a piped client has no tty to switch
    piped = RemoteBackend(RemoteConsoleStream(srv, caps=0), caps=0)
    assert piped.set_mode(SCREEN_MODE_RAW) is False


def remote_server_console_backend_raw_is_a_door_test(pair):
    srv, _cli = pair
    stream = RawConsoleStream(srv)
    backend = RawRemoteBackend(stream)
    # a raw connection is a door: interactive, but not a tty
    assert backend.is_interactive() is True
    assert backend.is_tty_in() is False
    assert backend.is_tty_out() is False
    assert backend.is_door() is True
    assert backend.fileno() is None
    assert backend.out_encoding() is None
    # a raw door accepts raw/cooked but not medium mode
    assert backend.set_mode(SCREEN_MODE_RAW) is True
    assert backend.set_mode(SCREEN_MODE_MEDIUM) is False


def remote_server_console_raw_door_unit_test(pair):
    srv, cli = pair
    stream = RawConsoleStream(srv)
    backend = RawRemoteBackend(stream)
    # a raw door runs no editor and passes the bytes through
    unit = _unit(backend, raw_console=True)
    assert unit.write(b"\x9b0m") == 3
    assert cli.sock.recv(3) == b"\x9b0m"
    assert unit.set_mode(SCREEN_MODE_MEDIUM) is False


# ---------------------------------------------------------------------------
# the console waiter and the yielding reads
# ---------------------------------------------------------------------------


class _WaitTask:
    def __init__(self, state=TaskState.TS_RUN):
        self.state = state
        self.waited = []
        self.signals = 0

    def wait(self, mask):
        self.waited.append(mask)
        return mask

    def set_signal(self, new_signals, sigmask):
        self.signals |= new_signals & sigmask

    def get_state(self):
        return self.state


class _WaitScheduler:
    def __init__(self, task):
        self.task = task

    def get_running_task(self):
        return self.task


class _FeedWaiter:
    """a fake waiter that feeds its stream from the socket on wait_input()"""

    def __init__(self):
        self.task = object()
        self.stream = None
        self.waits = 0

    def wait_input(self):
        self.waits += 1
        self.stream.poll()
        return True

    def wait_output(self):
        return True

    def wake_input(self):
        pass


def remote_server_console_waiter_test():
    task = _WaitTask()
    waiter = ConsoleWaiter(_WaitScheduler(task))
    assert waiter.wait_input() is True
    assert waiter.task is task
    assert task.waited == [ConsoleWaiter.WAIT_BIT]
    waiter.wake_input()
    assert task.signals & ConsoleWaiter.WAIT_BIT
    waiter.deliver_break(SIGBREAKF_CTRL_C)
    assert task.signals & SIGBREAKF_CTRL_C
    assert task.signals & ConsoleWaiter.WAIT_BIT


def remote_server_console_waiter_no_task_test():
    waiter = ConsoleWaiter(_WaitScheduler(None))
    assert waiter.wait_input() is False
    assert waiter.wait_output() is False


def remote_server_console_waiter_removed_task_test():
    # a task that already terminated is not signalled again
    task = _WaitTask(TaskState.TS_REMOVED)
    waiter = ConsoleWaiter(_WaitScheduler(task))
    waiter.task = task
    waiter.wake_input()
    assert task.signals == 0


def remote_server_console_poll_test(pair):
    srv, cli = pair
    stream = RemoteConsoleStream(srv)
    assert stream.poll() is False
    cli.write_frame(MSG_INPUT, b"xy")
    assert stream.poll() is True
    assert stream.read1(2) == b"xy"


def remote_server_console_poll_eof_test(pair):
    srv, cli = pair
    stream = RemoteConsoleStream(srv)
    cli.close()
    assert stream.poll() is True
    assert stream.read1(1) == b""


def remote_server_console_poll_wakes_test(pair):
    srv, cli = pair
    task = _WaitTask()
    waiter = ConsoleWaiter(_WaitScheduler(task))
    waiter.task = task
    stream = RemoteConsoleStream(srv, waiter=waiter)
    cli.write_frame(MSG_INPUT, b"q")
    assert stream.poll() is True
    assert task.signals & ConsoleWaiter.WAIT_BIT


def remote_server_console_poll_break_routes_test(pair):
    # a break is raised on the task reading *this* console, not the running one
    srv, cli = pair
    task = _WaitTask()
    waiter = ConsoleWaiter(_WaitScheduler(task))
    waiter.task = task
    stream = RemoteConsoleStream(srv, waiter=waiter, break_handler=lambda m: None)
    cli.write_frame(protocol.MSG_BREAK, protocol.pack_break(SIGBREAKF_CTRL_C))
    stream.poll()
    assert task.signals & SIGBREAKF_CTRL_C
    assert task.signals & ConsoleWaiter.WAIT_BIT


def remote_server_console_read_yields_test(pair):
    srv, cli = pair
    waiter = _FeedWaiter()
    stream = RemoteConsoleStream(srv, waiter=waiter)
    waiter.stream = stream
    cli.write_frame(MSG_INPUT, b"z")
    assert stream.read1(1) == b"z"
    assert waiter.waits == 1


def remote_server_console_wait_for_char_yields_test(pair):
    srv, cli = pair
    waiter = _FeedWaiter()
    stream = RemoteConsoleStream(srv, waiter=waiter)
    waiter.stream = stream
    cli.write_frame(MSG_INPUT, b"k")
    assert stream.wait_for_char(100000) is True
    assert stream.read1(1) == b"k"


def remote_server_console_wait_for_char_zero_polls_test(pair):
    srv, cli = pair
    waiter = _FeedWaiter()
    stream = RemoteConsoleStream(srv, waiter=waiter)
    waiter.stream = stream
    # a zero timeout is a plain poll: it must not yield
    assert stream.wait_for_char(0) is False
    assert waiter.waits == 0


def remote_server_console_raw_poll_test(pair):
    srv, cli = pair
    stream = RawConsoleStream(srv)
    cli.sock.sendall(b"ab")
    assert stream.poll() is True
    assert stream.read1(2) == b"ab"


def remote_server_console_raw_read_yields_test(pair):
    srv, cli = pair
    waiter = _FeedWaiter()
    stream = RawConsoleStream(srv, waiter=waiter)
    waiter.stream = stream
    cli.sock.sendall(b"z")
    assert stream.read1(1) == b"z"
    assert waiter.waits == 1


# ---------------------------------------------------------------------------
# the bounded output queue (backpressure)
# ---------------------------------------------------------------------------


class _OutWaiter:
    """a waiter whose output wait reports 'still full' so the writer yields"""

    def __init__(self):
        self.task = object()
        self.out_waits = 0
        self.woken = 0

    def wait_input(self):
        return True

    def wait_output(self):
        self.out_waits += 1
        return False  # break the throttle loop after one yield

    def wake_input(self):
        pass

    def wake_output(self):
        self.woken += 1


def remote_server_console_write_queues_test(pair):
    srv, cli = pair
    waiter = _OutWaiter()
    stream = RemoteConsoleStream(srv, waiter=waiter, out_limit=1024)
    assert stream.write(b"hello") == 5
    # queued, not yet on the wire
    assert stream.has_pending_output() is True
    stream.flush_output()
    assert stream.has_pending_output() is False
    frame = cli.read_frame()
    assert frame.type == MSG_OUTPUT
    assert frame.payload == b"hello"


def remote_server_console_backpressure_test(pair):
    srv, _cli = pair
    waiter = _OutWaiter()
    stream = RemoteConsoleStream(srv, waiter=waiter, out_limit=16)
    stream.write(b"x" * 100)
    # the queue grew past the limit and the writing task yielded
    assert waiter.out_waits >= 1
    assert stream.has_pending_output() is True


def remote_server_console_flush_wakes_writer_test(pair):
    srv, _cli = pair
    waiter = _OutWaiter()
    stream = RemoteConsoleStream(srv, waiter=waiter, out_limit=16)
    stream.write(b"x" * 100)
    stream.flush_output()
    assert stream.has_pending_output() is False
    assert waiter.woken >= 1


def remote_server_console_drain_output_test(pair):
    srv, cli = pair
    waiter = _OutWaiter()
    stream = RemoteConsoleStream(srv, waiter=waiter)
    stream.write(b"bye")
    stream.drain_output()
    assert stream.has_pending_output() is False
    frame = cli.read_frame()
    assert frame.payload == b"bye"


def remote_server_console_raw_write_queues_test(pair):
    srv, cli = pair
    waiter = _OutWaiter()
    stream = RawConsoleStream(srv, waiter=waiter, out_limit=1024)
    assert stream.write(b"raw") == 3
    assert stream.has_pending_output() is True
    stream.flush_output()
    assert stream.has_pending_output() is False
    assert cli.sock.recv(3) == b"raw"


def remote_server_console_raw_backpressure_test(pair):
    srv, _cli = pair
    waiter = _OutWaiter()
    stream = RawConsoleStream(srv, waiter=waiter, out_limit=16)
    stream.write(b"y" * 100)
    assert waiter.out_waits >= 1
    assert stream.has_pending_output() is True
