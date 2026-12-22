"""wire protocol shared by the vamos server and client.

A framed session starts with a fixed :data:`MAGIC` banner, then a stream of
length-prefixed, binary-safe frames::

    +--------+--------+----------------+------------------+
    | type:u8| flags:u8| length:u32 BE  | payload (len)    |
    +--------+--------+----------------+------------------+

All multi-byte fields are big-endian.  This module is transport-agnostic
except for :func:`detect_magic`, which peeks at a socket to tell a framed
client from a raw one; the framing itself only needs a socket-like object
with ``recv``/``sendall``.
"""

import select
import struct
import time
from collections import namedtuple

# ---------------------------------------------------------------------------
# version / banner
# ---------------------------------------------------------------------------

# "vamos" + protocol version 1
MAGIC = b"vamos\x00\x01"
PROTO_VERSION = 1

FRAME_HEADER_SIZE = 6
MAX_FRAME_DEFAULT = 65536

# ---------------------------------------------------------------------------
# frame flags
# ---------------------------------------------------------------------------

# bit0: an unknown message with this bit set is skipped instead of raising
FLAG_OPTIONAL = 0x01

# ---------------------------------------------------------------------------
# message types
# ---------------------------------------------------------------------------

# control (both directions)
MSG_HELLO = 0x01
MSG_WELCOME = 0x02
MSG_ERROR = 0x03
MSG_PING = 0x04
MSG_PONG = 0x05
MSG_CLOSE = 0x06
MSG_EXIT = 0x07

# session request (client -> server)
MSG_SESSION = 0x08

# authentication (client -> server)
MSG_AUTH = 0x09

# console (server -> client)
MSG_OUTPUT = 0x10
MSG_SET_MODE = 0x11
MSG_FORCE = 0x12

# console (client -> server)
MSG_INPUT = 0x20
MSG_BREAK = 0x21
MSG_EOF = 0x22
MSG_WINDOW = 0x23
MSG_MODE_ACK = 0x24

MSG_NAMES = {
    MSG_HELLO: "HELLO",
    MSG_WELCOME: "WELCOME",
    MSG_ERROR: "ERROR",
    MSG_PING: "PING",
    MSG_PONG: "PONG",
    MSG_CLOSE: "CLOSE",
    MSG_EXIT: "EXIT",
    MSG_SESSION: "SESSION",
    MSG_AUTH: "AUTH",
    MSG_OUTPUT: "OUTPUT",
    MSG_SET_MODE: "SET_MODE",
    MSG_FORCE: "FORCE",
    MSG_INPUT: "INPUT",
    MSG_BREAK: "BREAK",
    MSG_EOF: "EOF",
    MSG_WINDOW: "WINDOW",
    MSG_MODE_ACK: "MODE_ACK",
}


def msg_name(msg_type):
    return MSG_NAMES.get(msg_type, "0x%02x" % msg_type)


# ---------------------------------------------------------------------------
# error codes
# ---------------------------------------------------------------------------

ERR_PROTO_MISMATCH = 1
ERR_BAD_MESSAGE = 2
ERR_SESSION_DENIED = 3
ERR_HANDSHAKE_TIMEOUT = 4
ERR_TOO_MANY_CLIENTS = 5
ERR_IDLE_TIMEOUT = 6
ERR_AUTH_REQUIRED = 7
ERR_AUTH_FAILED = 8

ERROR_NAMES = {
    ERR_PROTO_MISMATCH: "PROTO_MISMATCH",
    ERR_BAD_MESSAGE: "BAD_MESSAGE",
    ERR_SESSION_DENIED: "SESSION_DENIED",
    ERR_HANDSHAKE_TIMEOUT: "HANDSHAKE_TIMEOUT",
    ERR_TOO_MANY_CLIENTS: "TOO_MANY_CLIENTS",
    ERR_IDLE_TIMEOUT: "IDLE_TIMEOUT",
    ERR_AUTH_REQUIRED: "AUTH_REQUIRED",
    ERR_AUTH_FAILED: "AUTH_FAILED",
}


# ---------------------------------------------------------------------------
# capabilities / policy / session kinds / close reasons
# ---------------------------------------------------------------------------

# client capabilities (HELLO.caps / WELCOME.caps)
CAP_EDITOR = 1 << 0
CAP_MEDIUM = 1 << 1
CAP_RAW_TTY = 1 << 2
CAP_WINDOW = 1 << 3
CAP_BREAK = 1 << 4
CAP_PASSTHRU = 1 << 5

# server console policy (WELCOME.policy)
POLICY_RAW_CONSOLE = 1 << 0
POLICY_CTRL_SIGNALS = 1 << 1
POLICY_MEDIUM_MODE = 1 << 2

# session kinds (SESSION.kind)
SESSION_SHELL = 0
SESSION_PROC = 1
SESSION_KIND_NAMES = {SESSION_SHELL: "shell", SESSION_PROC: "proc"}

# CLOSE reasons
CLOSE_DONE = 0
CLOSE_ERROR = 1
CLOSE_TIMEOUT = 2

# EOF reasons
EOF_INPUT = 0
EOF_DETACH = 1

# exec break masks (BREAK.mask)
SIGBREAKF_CTRL_C = 1 << 12
SIGBREAKF_CTRL_D = 1 << 13
SIGBREAKF_CTRL_E = 1 << 14
SIGBREAKF_CTRL_F = 1 << 15


# ---------------------------------------------------------------------------
# exceptions
# ---------------------------------------------------------------------------


class ProtocolError(Exception):
    """a framed-session error; carries a wire error ``code``"""

    def __init__(self, code, msg=""):
        super().__init__(msg or ERROR_NAMES.get(code, str(code)))
        self.code = code
        self.msg = msg


class BadFrame(ProtocolError):
    """a malformed or oversized frame"""

    def __init__(self, msg=""):
        super().__init__(ERR_BAD_MESSAGE, msg)


class ConnectionClosed(Exception):
    """the peer closed the connection (clean EOF on the framing layer)"""


# ---------------------------------------------------------------------------
# payload reader / writer
# ---------------------------------------------------------------------------


class PayloadReader:
    """decode the primitive fields of a frame payload (big-endian)"""

    def __init__(self, data):
        self.data = data
        self.pos = 0

    def _take(self, n):
        if self.pos + n > len(self.data):
            raise BadFrame("truncated payload")
        chunk = self.data[self.pos : self.pos + n]
        self.pos += n
        return chunk

    def u8(self):
        return self._take(1)[0]

    def u16(self):
        return struct.unpack(">H", self._take(2))[0]

    def u32(self):
        return struct.unpack(">I", self._take(4))[0]

    def i32(self):
        return struct.unpack(">i", self._take(4))[0]

    def string(self):
        n = self.u16()
        raw = self._take(n)
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise BadFrame("invalid utf-8 string") from exc

    def rest(self):
        chunk = self.data[self.pos :]
        self.pos = len(self.data)
        return chunk

    def at_end(self):
        return self.pos == len(self.data)


class PayloadWriter:
    """encode the primitive fields of a frame payload (big-endian)"""

    def __init__(self):
        self.buf = bytearray()

    def u8(self, value):
        self.buf += struct.pack(">B", value)
        return self

    def u16(self, value):
        self.buf += struct.pack(">H", value)
        return self

    def u32(self, value):
        self.buf += struct.pack(">I", value)
        return self

    def i32(self, value):
        self.buf += struct.pack(">i", value)
        return self

    def string(self, value):
        raw = value.encode("utf-8")
        if len(raw) > 0xFFFF:
            raise BadFrame("string too long")
        self.buf += struct.pack(">H", len(raw)) + raw
        return self

    def raw(self, value):
        self.buf += value
        return self

    def build(self):
        return bytes(self.buf)


# ---------------------------------------------------------------------------
# per-message payload codecs
# ---------------------------------------------------------------------------


def pack_hello(proto, caps, client):
    return PayloadWriter().u8(proto).u16(caps).string(client).build()


def unpack_hello(payload):
    r = PayloadReader(payload)
    proto = r.u8()
    caps = r.u16()
    client = r.string()
    return proto, caps, client


def pack_welcome(proto, caps, policy, mode, server):
    return (
        PayloadWriter().u8(proto).u16(caps).u8(policy).u8(mode).string(server).build()
    )


def unpack_welcome(payload):
    r = PayloadReader(payload)
    proto = r.u8()
    caps = r.u16()
    policy = r.u8()
    mode = r.u8()
    server = r.string()
    return proto, caps, policy, mode, server


def pack_error(code, msg=""):
    return PayloadWriter().u16(code).string(msg).build()


def unpack_error(payload):
    r = PayloadReader(payload)
    code = r.u16()
    msg = r.string()
    return code, msg


def pack_ping(seq):
    return PayloadWriter().u32(seq).build()


unpack_ping = lambda payload: PayloadReader(payload).u32()  # noqa: E731


def pack_pong(seq):
    return PayloadWriter().u32(seq).build()


unpack_pong = lambda payload: PayloadReader(payload).u32()  # noqa: E731


def pack_close(reason):
    return PayloadWriter().u8(reason).build()


unpack_close = lambda payload: PayloadReader(payload).u8()  # noqa: E731


def pack_exit(code):
    return PayloadWriter().i32(code).build()


unpack_exit = lambda payload: PayloadReader(payload).i32()  # noqa: E731


def pack_session(kind, cmdline=""):
    return PayloadWriter().u8(kind).string(cmdline).build()


def unpack_session(payload):
    r = PayloadReader(payload)
    kind = r.u8()
    cmdline = r.string()
    return kind, cmdline


def pack_auth(token):
    return PayloadWriter().string(token).build()


def unpack_auth(payload):
    return PayloadReader(payload).string()


def pack_set_mode(mode, medium_ok):
    return PayloadWriter().u8(mode).u8(1 if medium_ok else 0).build()


def unpack_set_mode(payload):
    r = PayloadReader(payload)
    mode = r.u8()
    medium_ok = bool(r.u8())
    return mode, medium_ok


def pack_break(mask):
    return PayloadWriter().u32(mask).build()


unpack_break = lambda payload: PayloadReader(payload).u32()  # noqa: E731


def pack_eof(reason=EOF_INPUT):
    return PayloadWriter().u8(reason).build()


unpack_eof = lambda payload: PayloadReader(payload).u8()  # noqa: E731


def pack_window(cols, rows):
    return PayloadWriter().u16(cols).u16(rows).build()


def unpack_window(payload):
    r = PayloadReader(payload)
    cols = r.u16()
    rows = r.u16()
    return cols, rows


def pack_mode_ack(mode, ok):
    return PayloadWriter().u8(mode).u8(1 if ok else 0).build()


def unpack_mode_ack(payload):
    r = PayloadReader(payload)
    mode = r.u8()
    ok = bool(r.u8())
    return mode, ok


# byte payloads are passed through untouched (OUTPUT / INPUT / FORCE)
def pack_bytes(data):
    return bytes(data)


def unpack_bytes(payload):
    return payload


# ---------------------------------------------------------------------------
# framing
# ---------------------------------------------------------------------------

Frame = namedtuple("Frame", ["type", "flags", "payload"])


def encode_frame(msg_type, payload=b"", flags=0):
    """return the wire bytes of a single frame"""
    if len(payload) > 0xFFFFFFFF:
        raise BadFrame("payload too large")
    return struct.pack(">BBI", msg_type, flags, len(payload)) + payload


def decode_frame_header(header):
    """decode a 6-byte frame header to ``(type, flags, length)``"""
    if len(header) != FRAME_HEADER_SIZE:
        raise BadFrame("bad frame header length")
    return struct.unpack(">BBI", header)


def read_exact(sock, size):
    """read exactly ``size`` bytes or raise :class:`ConnectionClosed`"""
    chunks = []
    remaining = size
    while remaining > 0:
        chunk = sock.recv(remaining)
        if not chunk:
            raise ConnectionClosed()
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def read_frame(sock, max_frame=MAX_FRAME_DEFAULT):
    """read one frame; raise :class:`ConnectionClosed` on EOF"""
    header = read_exact(sock, FRAME_HEADER_SIZE)
    msg_type, flags, length = decode_frame_header(header)
    if length > max_frame:
        raise BadFrame("frame too large: %d > %d" % (length, max_frame))
    payload = read_exact(sock, length) if length else b""
    return Frame(msg_type, flags, payload)


def write_frame(sock, msg_type, payload=b"", flags=0):
    """write one frame"""
    sock.sendall(encode_frame(msg_type, payload, flags))


def write_payload(sock, msg_type, payload=b"", flags=0, max_frame=MAX_FRAME_DEFAULT):
    """write a payload, splitting it into several frames of the same type.

    A payload larger than ``max_frame`` (minus the header) is split; the
    receiver concatenates the payloads of consecutive frames of the same type.
    """
    chunk_size = max(1, max_frame - FRAME_HEADER_SIZE)
    if not payload:
        write_frame(sock, msg_type, b"", flags)
        return
    view = memoryview(payload)
    for start in range(0, len(view), chunk_size):
        write_frame(sock, msg_type, view[start : start + chunk_size], flags)


def encode_payload(msg_type, payload=b"", flags=0, max_frame=MAX_FRAME_DEFAULT):
    """the wire bytes of ``payload`` as one or more frames of ``msg_type``.

    The byte-string counterpart of :func:`write_payload`: a payload larger than
    ``max_frame`` (minus the header) is split into several frames.
    """
    chunk_size = max(1, max_frame - FRAME_HEADER_SIZE)
    if not payload:
        return encode_frame(msg_type, b"", flags)
    out = bytearray()
    view = memoryview(payload)
    for start in range(0, len(view), chunk_size):
        out += encode_frame(msg_type, view[start : start + chunk_size], flags)
    return bytes(out)


class FrameBuffer:
    """incrementally decode frames from a byte stream.

    :meth:`feed` appends received bytes; :meth:`frames` yields the complete
    frames and keeps any partial frame buffered, so a caller can read a socket
    without blocking on a half-arrived frame.
    """

    def __init__(self, max_frame=MAX_FRAME_DEFAULT):
        self.buf = bytearray()
        self.max_frame = max_frame

    def feed(self, data):
        if data:
            self.buf += data

    def frames(self):
        while len(self.buf) >= FRAME_HEADER_SIZE:
            msg_type, flags, length = decode_frame_header(
                bytes(self.buf[:FRAME_HEADER_SIZE])
            )
            if length > self.max_frame:
                raise BadFrame("frame too large: %d > %d" % (length, self.max_frame))
            total = FRAME_HEADER_SIZE + length
            if len(self.buf) < total:
                break
            payload = bytes(self.buf[FRAME_HEADER_SIZE:total])
            del self.buf[:total]
            yield Frame(msg_type, flags, payload)


# ---------------------------------------------------------------------------
# connection detection
# ---------------------------------------------------------------------------


def detect_magic(sock, timeout_ms):
    """read the start of a connection to tell framed from raw.

    Returns ``(framed, prefix)``.  ``framed`` is True when the connection
    starts with :data:`MAGIC` (in which case exactly the magic was consumed).
    Otherwise ``prefix`` holds the bytes that were read; the caller prepends
    them to the raw session's input.  A timeout, a short read or a different
    prefix is not framed.
    """
    magic_len = len(MAGIC)
    deadline = time.monotonic() + (timeout_ms / 1000.0)
    data = b""
    while len(data) < magic_len:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        try:
            ready, _, _ = select.select([sock], [], [], remaining)
        except (OSError, ValueError):
            break
        if not ready:
            break
        try:
            chunk = sock.recv(magic_len - len(data))
        except (BlockingIOError, InterruptedError):
            continue
        except OSError:
            break
        if not chunk:
            break  # peer closed
        data += chunk
    return data == MAGIC, data
