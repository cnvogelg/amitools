"""server side of the remote console.

The engine runs on the **server**: a session's ``CONSOLE:`` handler builds its
:class:`~amitools.vamos.console.device.ConsoleUnit` over a
:class:`RemoteBackend`, which carries the engine's bytes over the session's
socket instead of the host tty.  The client is a thin byte terminal (it only
moves ``OUTPUT``/``INPUT`` and applies ``SET_MODE`` to its own tty), so there is
exactly one line editor -- the engine's -- and no double-editing.

Two transports sit below the backend:

* :class:`RemoteConsoleStream` -- the framed protocol (``OUTPUT``/``INPUT``/
  ``EOF``/``PING``/``BREAK``/``SET_MODE``) over a
  :class:`~amitools.vamos.remote.channel.FrameChannel`;
* :class:`RawConsoleStream` -- a raw (non-framed) ``telnet``/``nc`` connection.

:class:`RemoteBackend` presents the :class:`~amitools.vamos.console.backend.
HostBackend` interface the engine drives and takes its byte capabilities and
``key_map()`` from the deterministic :class:`~amitools.vamos.console.backend.
AnsiBackend` (the client is assumed to speak ANSI/UTF-8).
"""

import select
import socket

from amitools.vamos.console.backend import AnsiBackend, DumbBackend
from amitools.vamos.console.modes import SCREEN_MODE_MEDIUM
from amitools.vamos.remote import protocol
from amitools.vamos.remote.channel import FrameChannel
from amitools.vamos.schedule import TaskState
from amitools.vamos.remote.protocol import (
    CAP_EDITOR,
    CAP_RAW_TTY,
    FLAG_OPTIONAL,
    MSG_BREAK,
    MSG_CLOSE,
    MSG_EOF,
    MSG_INPUT,
    MSG_OUTPUT,
    MSG_PING,
    MSG_PONG,
    MSG_SET_MODE,
    CLOSE_DONE,
    ERR_BAD_MESSAGE,
    ProtocolError,
    msg_name,
)

# FrameChannel moved to the shared remote.channel module; re-exported here so
# existing callers (and tests) keep importing it from the server console.
__all__ = [
    "ConsoleWaiter",
    "FrameChannel",
    "RawConsoleStream",
    "RawRemoteBackend",
    "RemoteBackend",
    "RemoteConsoleStream",
    "null_backend_factory",
]

# recv/send without blocking on a session socket (the socket itself stays
# blocking so the handshake and writes keep the simple sendall/read path)
_MSG_DONTWAIT = getattr(socket, "MSG_DONTWAIT", 0)
_POLL_SIZE = 65536
# bytes a session may queue for its client before the writing task yields
OUTPUT_LIMIT = 256 * 1024

# the client's text encoding: an interactive client is assumed to speak UTF-8,
# so the engine encodes the guest's Latin-1 as UTF-8; a raw/piped client gets
# the bytes untouched (see RemoteBackend.out_encoding/in_encoding)
CLIENT_ENCODING = "utf-8"


class ConsoleWaiter:
    """suspend the task reading a console until the server loop feeds it.

    Under concurrency a console read must not block the OS thread: the reading
    task waits on a private signal bit and the server loop wakes it when input
    (or EOF) is buffered.  The two bits live above the 32 Amiga signal bits, so
    they can never collide with a guest signal; the scheduler only compares
    masks and ``TaskBase`` masks the value it reports to the sigmask hook.

    When there is no running task (a host console, or the synchronous
    single-session path) :meth:`wait_input` returns ``False`` and the caller
    keeps its blocking read.
    """

    WAIT_BIT = 1 << 32
    WRITE_BIT = 1 << 33

    def __init__(self, scheduler):
        self.scheduler = scheduler
        # the task currently reading (or writing) this console
        self.task = None

    def wait_input(self):
        """yield the reading task until input is fed; False if not in a task"""
        task = self.scheduler.get_running_task()
        if task is None:
            return False
        self.task = task
        task.wait(self.WAIT_BIT)
        return True

    def wake_input(self):
        self._signal(self.WAIT_BIT)

    def wait_output(self):
        """yield the writing task until the output queue drains"""
        task = self.scheduler.get_running_task()
        if task is None:
            return False
        self.task = task
        task.wait(self.WRITE_BIT)
        return True

    def wake_output(self):
        self._signal(self.WRITE_BIT)

    def deliver_break(self, mask):
        """raise a console break on the task reading this console.

        The break signal is set (for the guest to pick up) *and* the read is
        woken, so a ``WaitForChar`` at a prompt can react to it.
        """
        task = self.task
        if task is None:
            return
        task.set_signal(mask, mask)
        self._signal(self.WAIT_BIT)

    def _signal(self, bit):
        task = self.task
        if task is None or task.get_state() == TaskState.TS_REMOVED:
            return
        task.set_signal(bit, bit)


# ---------------------------------------------------------------------------
# the transport streams
# ---------------------------------------------------------------------------


class RemoteConsoleStream:
    """one session's server-side console transport (framed).

    It moves the engine's bytes over a :class:`FrameChannel`: it sends
    ``OUTPUT``/``SET_MODE`` to the client and reads ``INPUT``/``EOF``/``BREAK``/
    ``PING`` from it.  A ``PING`` is answered with ``PONG``; a ``BREAK`` calls
    ``break_handler(mask)``.  The ESC/CSI translation, the editor and the
    ``ACTION_FORCE`` handling live in the engine above, not here.

    The transport is *not* a :class:`~amitools.vamos.console.backend.HostBackend`
    itself; :class:`RemoteBackend` wraps it.
    """

    def __init__(
        self,
        channel,
        *,
        caps=0,
        policy=0,
        break_handler=None,
        medium_mode=True,
        waiter=None,
        max_frame=protocol.MAX_FRAME_DEFAULT,
        out_limit=OUTPUT_LIMIT,
    ):
        self.channel = channel
        self.caps = caps
        self.policy = policy
        self.break_handler = break_handler
        self.medium_mode = bool(medium_mode)
        self.waiter = waiter
        self.out_limit = out_limit
        self._inbuf = bytearray()
        self._outq = bytearray()
        self._frames = protocol.FrameBuffer(max_frame)
        self._eof = False
        self._closed = False
        # last MODE_ACK seen (the client's confirmation of a SET_MODE)
        self.last_mode = None
        self.last_mode_ok = None

    # --- byte transport ---

    def isatty(self):
        # a framed client with a real tty reports RAW_TTY; a piped client does
        # not, so the shell stays non-interactive for it
        return bool(self.caps & CAP_RAW_TTY)

    def fileno(self):
        return self.channel.fileno()

    def write(self, data):
        if self._closed:
            return -1
        if self.waiter is None:
            # single-session path: write straight to the socket (Phase 1)
            try:
                self.channel.write_payload(MSG_OUTPUT, data)
            except (OSError, ProtocolError):
                self._closed = True
                return -1
            return len(data)
        # concurrent path: queue and let the server loop flush without
        # blocking the thread; a slow client throttles only its own session
        self._outq += protocol.encode_payload(
            MSG_OUTPUT, data, max_frame=self._frames.max_frame
        )
        while len(self._outq) > self.out_limit:
            if not self.waiter.wait_output():
                break
        return len(data)

    def flush(self):
        pass

    def read(self, size=-1):
        return self._read(size if size and size > 0 else 1)

    def read1(self, size=-1):
        return self._read(size if size and size > 0 else 1)

    def _read(self, size):
        while True:
            if self._inbuf:
                data = bytes(self._inbuf[:size])
                del self._inbuf[:size]
                return data
            if self._eof or self._closed:
                return b""
            if self.waiter is None or not self.waiter.wait_input():
                # no scheduler task to yield to: keep the blocking read
                frame = self.channel.read_frame()
                self._handle_frame(frame)
                # a frame that carried no input (e.g. a break) loops again
            # else: woken by poll(), loop and re-check the buffer

    def set_mode(self, mode):
        """send SET_MODE and report whether the mode is supported.

        The server decides ``medium_ok``: medium mode needs the server's
        ``medium_mode`` option *and* a client that can run the editor
        (``CAP_EDITOR``).  The client's ``MODE_ACK`` is recorded but the return
        value does not wait for it (the shell only needs the capability answer).
        """
        if self._closed:
            return False
        medium_ok = bool(self.medium_mode and (self.caps & CAP_EDITOR))
        try:
            self._send_frame(MSG_SET_MODE, protocol.pack_set_mode(mode, medium_ok))
        except (OSError, ProtocolError):
            self._closed = True
            return False
        if mode == SCREEN_MODE_MEDIUM:
            return medium_ok
        return True

    # --- output queue ---

    def _send_frame(self, msg_type, payload=b"", flags=0):
        """send a frame, queued behind any pending output when concurrent"""
        if self.waiter is None:
            self.channel.write_frame(msg_type, payload, flags)
            return
        self._enqueue(msg_type, payload, flags)

    def _enqueue(self, msg_type, payload=b"", flags=0):
        """append a (possibly split) frame to the output queue.

        When the queue grows past ``out_limit`` the writing task yields until
        the server loop has drained it, so a slow client only throttles its own
        session.
        """
        self._outq += protocol.encode_payload(
            msg_type, payload, flags, max_frame=self._frames.max_frame
        )
        while len(self._outq) > self.out_limit:
            if not self.waiter.wait_output():
                break

    def has_pending_output(self):
        """whether output is queued for the client (concurrent path)"""
        return bool(self._outq)

    def flush_output(self):
        """send as much of the queued output as the socket accepts (non-blocking)."""
        if not self._outq or self._closed:
            return
        sock = self.channel.sock
        total = len(self._outq)
        sent = 0
        view = memoryview(self._outq)
        try:
            while sent < total:
                try:
                    n = sock.send(view[sent:], _MSG_DONTWAIT)
                except (BlockingIOError, InterruptedError):
                    break
                except OSError:
                    self._closed = True
                    break
                if not n:
                    break
                sent += n
        finally:
            view.release()
        if sent:
            del self._outq[:sent]
        if self.waiter is not None and len(self._outq) <= self.out_limit:
            self.waiter.wake_output()

    def drain_output(self):
        """block until the queued output is sent (used at session end)."""
        if not self._outq or self._closed:
            return
        try:
            self.channel.sock.sendall(bytes(self._outq))
            self._outq.clear()
        except OSError:
            self._closed = True

    def wait_for_char(self, timeout):
        """wait for input without blocking the OS thread.

        With a scheduler waiter the task yields until the server loop feeds
        input (or a break wakes it), so a shell at a prompt does not stall the
        other sessions.  A ``timeout`` of 0 is a plain poll.  Without a waiter
        the old blocking poll is kept.
        """
        if self._inbuf:
            return True
        if self._eof or self._closed:
            return False
        if self.waiter is not None:
            if timeout and timeout > 0:
                self.waiter.wait_input()
            return bool(self._inbuf)
        seconds = timeout / 1_000_000 if timeout and timeout > 0 else 0.0
        while True:
            try:
                ready, _, _ = select.select([self.channel.fileno()], [], [], seconds)
            except (OSError, ValueError):
                return False
            if not ready:
                return bool(self._inbuf)
            try:
                frame = self.channel.read_frame()
            except (OSError, ProtocolError):
                self._closed = True
                return bool(self._inbuf)
            self._handle_frame(frame)
            if self._inbuf or self._eof:
                return bool(self._inbuf)
            # a non-input frame (break/ping): keep polling without waiting
            seconds = 0.0

    def poll(self):
        """read all currently available bytes and handle complete frames.

        Non-blocking: called by the server loop when the socket is readable.
        Returns True once input/EOF is buffered, and wakes a waiting reader.
        """
        if self._closed:
            return False
        sock = self.channel.sock
        while True:
            try:
                data = sock.recv(_POLL_SIZE, _MSG_DONTWAIT)
            except (BlockingIOError, InterruptedError):
                break
            except OSError:
                self._eof = True
                break
            if not data:
                self._eof = True
                break
            self._frames.feed(data)
        try:
            for frame in self._frames.frames():
                self._handle_frame(frame)
        except (ProtocolError, protocol.ConnectionClosed, OSError):
            self._closed = True
            self._eof = True
        ready = bool(self._inbuf) or self._eof
        if ready and self.waiter is not None:
            self.waiter.wake_input()
        return ready

    def close(self):
        if self._closed:
            return
        self._closed = True
        try:
            self.channel.write_frame(MSG_CLOSE, protocol.pack_close(CLOSE_DONE))
        except (OSError, ProtocolError):
            pass
        self.channel.close()

    # --- frame handling ---

    def _handle_frame(self, frame):
        msg_type = frame.type
        if msg_type == MSG_INPUT:
            self._inbuf += frame.payload
        elif msg_type == MSG_EOF:
            self._eof = True
        elif msg_type == MSG_BREAK:
            mask = protocol.unpack_break(frame.payload)
            self._deliver_break(mask)
        elif msg_type == MSG_PING:
            seq = protocol.unpack_ping(frame.payload)
            self.channel.write_frame(MSG_PONG, protocol.pack_pong(seq))
        elif msg_type == protocol.MSG_MODE_ACK:
            mode, ok = protocol.unpack_mode_ack(frame.payload)
            self.last_mode = mode
            self.last_mode_ok = ok
        elif frame.flags & FLAG_OPTIONAL:
            # forward-compatible: skip a message we do not understand
            pass
        else:
            raise ProtocolError(
                ERR_BAD_MESSAGE, "unexpected message %s" % msg_name(msg_type)
            )

    def _deliver_break(self, mask):
        """route a break to the task reading *this* console.

        With a waiter that is the task waiting on this session's input; without
        one (synchronous path) the runtime's break handler is used, which
        signals the running task.
        """
        if self.waiter is not None:
            self.waiter.deliver_break(mask)
        elif self.break_handler is not None:
            self.break_handler(mask)


class RawConsoleStream:
    """a raw (non-framed) session's server-side console transport.

    Bytes go straight to and from the socket, like ``--raw-console``: no
    frames, no editor, no break interception.  Any bytes read while detecting
    the connection are replayed from ``prefix`` first.
    """

    def __init__(self, channel, prefix=b"", waiter=None, out_limit=OUTPUT_LIMIT):
        self.channel = channel
        self._sock = channel.sock
        self._inbuf = bytearray(prefix)
        self._outq = bytearray()
        self._eof = False
        self._closed = False
        self.waiter = waiter
        self.out_limit = out_limit

    def isatty(self):
        return True

    def fileno(self):
        return self._sock.fileno()

    def write(self, data):
        if self._closed:
            return -1
        if self.waiter is None:
            # single-session path: write straight to the socket (Phase 1)
            try:
                self._sock.sendall(data)
            except OSError:
                self._closed = True
                return -1
            return len(data)
        # concurrent path: queue and let the server loop flush; a slow client
        # throttles only its own session
        self._outq += data
        while len(self._outq) > self.out_limit:
            if not self.waiter.wait_output():
                break
        return len(data)

    def has_pending_output(self):
        """whether output is queued for the client (concurrent path)"""
        return bool(self._outq)

    def flush_output(self):
        """send as much of the queued output as the socket accepts (non-blocking)."""
        if not self._outq or self._closed:
            return
        total = len(self._outq)
        sent = 0
        view = memoryview(self._outq)
        try:
            while sent < total:
                try:
                    n = self._sock.send(view[sent:], _MSG_DONTWAIT)
                except (BlockingIOError, InterruptedError):
                    break
                except OSError:
                    self._closed = True
                    break
                if not n:
                    break
                sent += n
        finally:
            view.release()
        if sent:
            del self._outq[:sent]
        if self.waiter is not None and len(self._outq) <= self.out_limit:
            self.waiter.wake_output()

    def drain_output(self):
        """block until the queued output is sent (used at session end)."""
        if not self._outq or self._closed:
            return
        try:
            self._sock.sendall(bytes(self._outq))
            self._outq.clear()
        except OSError:
            self._closed = True

    def flush(self):
        pass

    def read(self, size=-1):
        return self.read1(size)

    def read1(self, size=-1):
        if not size or size < 0:
            size = 1
        while True:
            if self._inbuf:
                data = bytes(self._inbuf[:size])
                del self._inbuf[:size]
                return data
            if self._eof or self._closed:
                return b""
            if self.waiter is None or not self.waiter.wait_input():
                try:
                    data = self._sock.recv(size)
                except OSError:
                    self._eof = True
                    return b""
                if not data:
                    self._eof = True
                return data
            # else: woken by poll(), loop and re-check the buffer

    def poll(self):
        """read all currently available bytes (non-blocking).

        Returns True once input/EOF is buffered, and wakes a waiting reader.
        """
        if self._closed:
            return False
        while True:
            try:
                data = self._sock.recv(_POLL_SIZE, _MSG_DONTWAIT)
            except (BlockingIOError, InterruptedError):
                break
            except OSError:
                self._eof = True
                break
            if not data:
                self._eof = True
                break
            self._inbuf += data
        ready = bool(self._inbuf) or self._eof
        if ready and self.waiter is not None:
            self.waiter.wake_input()
        return ready

    def set_mode(self, mode):
        # a raw stream has no client-side editor: cooked and raw are accepted,
        # medium is not
        return mode != SCREEN_MODE_MEDIUM

    def wait_for_char(self, timeout):
        if self._inbuf:
            return True
        if self._eof or self._closed:
            return False
        if self.waiter is not None:
            if timeout and timeout > 0:
                self.waiter.wait_input()
            return bool(self._inbuf)
        seconds = timeout / 1_000_000 if timeout and timeout > 0 else 0.0
        try:
            ready, _, _ = select.select([self._sock.fileno()], [], [], seconds)
        except (OSError, ValueError):
            return False
        return bool(ready)

    def close(self):
        if self._closed:
            return
        self._closed = True
        self.channel.close()


# ---------------------------------------------------------------------------
# the HostBackend the engine drives
# ---------------------------------------------------------------------------


class RemoteBackend(AnsiBackend):
    """the engine's :class:`HostBackend` over a session's transport.

    The engine runs on the server, so this backend answers the transport
    questions by talking the remote protocol (through a
    :class:`RemoteConsoleStream`) and the *byte capability* questions from the
    deterministic :class:`AnsiBackend` (the client is assumed to speak
    ANSI/UTF-8).  It reports itself as a tty exactly when the client has a real
    tty (``CAP_RAW_TTY``), so the engine engages its editor and the ESC/CSI
    translation for an interactive client and stays a byte passthrough for a
    piped one.  ``fileno()`` is ``None`` so the engine's key mapper reads
    through :meth:`read1` (never ``os.read`` on the socket).
    """

    def __init__(self, stream, *, caps=0, medium_mode=True, encoding=CLIENT_ENCODING):
        # capability-only super: no host streams, so no host tty is touched
        super().__init__()
        self.stream = stream
        self.caps = caps
        self.medium_mode = bool(medium_mode)
        self._encoding = encoding
        self.full_screen = False

    # --- predicates ---

    def is_tty_in(self):
        return bool(self.caps & CAP_RAW_TTY)

    def is_tty_out(self):
        return bool(self.caps & CAP_RAW_TTY)

    def is_interactive(self):
        return self.is_tty_in()

    def is_door(self):
        return False

    def fileno(self):
        return None

    def out_encoding(self):
        return self._encoding if self.is_tty_out() else None

    def in_encoding(self):
        return self._encoding if self.is_tty_in() else None

    # --- transport ---

    def read(self, size=-1):
        return self.stream.read(size)

    def read1(self, size=-1):
        return self.stream.read1(size)

    def write(self, data):
        return self.stream.write(data)

    def flush(self):
        return self.stream.flush()

    def tell(self):
        return 0

    def seek(self, pos, whence=0):
        return 0

    def set_mode(self, mode):
        # a piped client has no tty to switch; an interactive one is told
        if not self.is_interactive():
            return False
        return self.stream.set_mode(mode)

    def wait_for_char(self, timeout):
        return self.stream.wait_for_char(timeout)

    def close(self):
        self.stream.close()


class RawRemoteBackend(AnsiBackend):
    """the engine's :class:`HostBackend` over a raw (``telnet``/``nc``) session.

    A raw connection is a *door*: the engine reads single keys, does no ESC/CSI
    translation and runs no editor, so the client sees the guest's bytes as
    they are.  ``is_interactive()`` is True (it is a live socket) but
    ``is_tty_in``/``is_tty_out`` are False, which is what keeps the engine from
    engaging its editor.
    """

    def __init__(self, stream):
        super().__init__()
        self.stream = stream
        self.full_screen = False

    def is_tty_in(self):
        return False

    def is_tty_out(self):
        return False

    def is_interactive(self):
        return True

    def is_door(self):
        return True

    def fileno(self):
        return None

    def out_encoding(self):
        return None

    def in_encoding(self):
        return None

    def read(self, size=-1):
        return self.stream.read(size)

    def read1(self, size=-1):
        return self.stream.read1(size)

    def write(self, data):
        return self.stream.write(data)

    def flush(self):
        return self.stream.flush()

    def tell(self):
        return 0

    def seek(self, pos, whence=0):
        return 0

    def set_mode(self, mode):
        return mode != SCREEN_MODE_MEDIUM

    def wait_for_char(self, timeout):
        return self.stream.wait_for_char(timeout)

    def close(self):
        self.stream.close()


# ---------------------------------------------------------------------------
# the built-in default console backend
# ---------------------------------------------------------------------------


def null_backend_factory(cfg):
    """the built-in default ``CONSOLE:`` backend: a null sink.

    The server's default ``CONSOLE:`` must never touch the host tty; each
    session gets its own console instance over its remote backend (see
    ``VamosRuntime.create_console_instance``).  ``DumbBackend`` with no streams
    discards writes, reads return EOF and no tty mode is set.
    """
    return DumbBackend()
