"""client side of the remote console protocol.

:class:`ClientConsole` drives one framed session: it reads server frames
(``OUTPUT``/``SET_MODE``/``EXIT``/``CLOSE``/``ERROR``/``PING``) and forwards
local input as ``INPUT``/``EOF``.  One ``select`` covers the local terminal and
the socket so output can be written while input is read.

The client is a **thin byte terminal**: the line editor, the ESC/CSI
translation and the charset conversion all live in the server's console engine,
so this side only moves bytes and applies the server's ``SET_MODE`` to its own
tty.  ``FORCE``/``BREAK`` are not used (the engine owns both).
"""

import select

from amitools.vamos.remote import protocol
from amitools.vamos.remote.protocol import (
    CAP_EDITOR,
    CAP_RAW_TTY,
    EOF_DETACH,
    ERR_BAD_MESSAGE,
    FLAG_OPTIONAL,
    MSG_CLOSE,
    MSG_ERROR,
    MSG_EXIT,
    MSG_INPUT,
    MSG_OUTPUT,
    MSG_PING,
    MSG_PONG,
    MSG_SET_MODE,
    ConnectionClosed,
    ProtocolError,
    msg_name,
)
from .terminal import _isatty


def client_caps(in_obj, out_obj, *, passthru=False):
    """the capabilities a client with these streams can offer.

    A real tty is interactive (``RAW_TTY``) and its bytes can be driven by the
    server's editor (``EDITOR``).  A ``--proc`` passthrough run and a piped
    client offer nothing: the server keeps them a byte stream.
    """
    caps = 0
    if not passthru and _isatty(in_obj) and _isatty(out_obj):
        caps |= CAP_RAW_TTY | CAP_EDITOR
    return caps


class ClientConsole:
    """one client session over a framed connection."""

    def __init__(self, channel, terminal):
        self.channel = channel
        self.terminal = terminal
        self.exit_code = None
        self.error = None
        self.closed = False
        self.input_eof = False
        self._ping_seq = 0

    # --- sending ---

    def send_input(self, data):
        if self.closed or not data:
            return
        self.channel.write_payload(MSG_INPUT, data)

    def send_eof(self, reason=EOF_DETACH):
        if self.closed:
            return
        try:
            self.channel.write_frame(protocol.MSG_EOF, protocol.pack_eof(reason))
        except OSError:
            self.closed = True

    # --- main loop ---

    def run(self, in_fd, ping_interval=None):
        """serve the session until the server ends it; return the exit code.

        ``in_fd`` is the local input fd (or None).  ``ping_interval`` (seconds)
        sends a keepalive ``PING`` when the loop is otherwise idle.
        """
        while not self.closed:
            watch = []
            if not self.input_eof and in_fd is not None:
                watch.append(in_fd)
            sock_fd = self.channel.fileno()
            if sock_fd >= 0:
                watch.append(sock_fd)
            try:
                ready, _, _ = select.select(watch, [], [], ping_interval)
            except (OSError, ValueError):
                break
            if sock_fd >= 0 and sock_fd in ready:
                self._read_frame()
            if in_fd is not None and in_fd in ready:
                self._read_local()
            if ping_interval is not None and not ready:
                self._send_ping()
        return self.exit_code

    def _send_ping(self):
        self._ping_seq += 1
        try:
            self.channel.write_frame(
                protocol.MSG_PING, protocol.pack_ping(self._ping_seq)
            )
        except OSError:
            self.closed = True

    def _read_local(self):
        data = self.terminal.read_input()
        if data is None:
            # local EOF: no more input, but keep reading server output
            self.input_eof = True
            self.send_eof(EOF_DETACH)
            return
        # the bytes go to the server's editor untouched
        self.send_input(data)

    def _read_frame(self):
        try:
            frame = self.channel.read_frame()
        except ConnectionClosed:
            self.closed = True
            return
        except (OSError, ProtocolError) as exc:
            self.error = (ERR_BAD_MESSAGE, str(exc))
            self.closed = True
            return
        self._handle_frame(frame)

    def _handle_frame(self, frame):
        msg_type = frame.type
        if msg_type == MSG_OUTPUT:
            self.terminal.write_output(frame.payload)
        elif msg_type == MSG_SET_MODE:
            mode, _medium_ok = protocol.unpack_set_mode(frame.payload)
            # the server's engine decides the mode; the client only applies it
            # to its own tty (no MODE_ACK round-trip is needed)
            self.terminal.set_mode(mode)
        elif msg_type == MSG_PING:
            seq = protocol.unpack_ping(frame.payload)
            self.channel.write_frame(MSG_PONG, protocol.pack_pong(seq))
        elif msg_type == MSG_PONG:
            pass
        elif msg_type == MSG_EXIT:
            self.exit_code = protocol.unpack_exit(frame.payload)
            self.closed = True
        elif msg_type == MSG_CLOSE:
            self.closed = True
        elif msg_type == MSG_ERROR:
            code, msg = protocol.unpack_error(frame.payload)
            self.error = (code, msg)
            self.closed = True
        elif frame.flags & FLAG_OPTIONAL:
            pass
        else:
            self.error = (
                ERR_BAD_MESSAGE,
                "unexpected message %s" % msg_name(msg_type),
            )
            self.closed = True

    def close(self):
        self.closed = True
        self.terminal.close()
        self.channel.close()
