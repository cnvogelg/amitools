"""Host-side transports for ``serial.device``.

A :class:`SerialBackend` is the whole host side of one serial unit: it owns the
transport (an in-memory loopback, the host stdio, a Unix domain socket, a TCP
listener, or a pyserial port) and moves raw bytes.  The per-unit protocol
engine (:class:`~amitools.vamos.dev.serial.unit.SerialUnit`) drives one backend.

:func:`make_backend` is the only place that knows the transport spec grammar
(``KIND[:ARGS][?OPTS]``); it builds the matching backend.  The optional
``?unit=N`` option selects the serial unit a backend is bound to (the runtime
uses the spec's list position otherwise), and ``?reconnect=0`` stops a socket
backend from accepting a new client after a disconnect.
"""

import errno
import os
import select
import socket
import stat
import sys

from amitools.vamos.path.spec import Spec


class BackendError(Exception):
    """a serial transport spec is malformed or cannot be brought up"""


# --- interface ------------------------------------------------------------


class SerialBackend:
    """the host side of one serial unit.

    ``read`` is non-blocking: it returns the bytes that are available now
    (``b""`` when there are none) and ``None`` when the peer closed the
    transport.  ``fileno`` is the descriptor the scheduler may wait on (``None``
    for a backend with no host fd, such as the loopback).
    """

    # the serial unit this backend is bound to (set by make_backend, optional)
    unit = None

    def open(self):
        """acquire the host transport (bind/listen, open the port, ...)"""

    def close(self):
        """release the host transport"""

    def read(self, max_bytes):
        """read up to ``max_bytes`` (non-blocking); ``None`` on EOF"""
        return b""

    def write(self, data):
        """write ``data``; return the number of bytes accepted"""
        return len(data)

    def fileno(self):
        """the host descriptor to wait on, or ``None``"""
        return None

    def is_readable(self):
        """a non-blocking probe of pending input"""
        return False

    def status(self):
        """the 16-bit ``io_Status`` line/register bits"""
        return 0

    def set_params(self, params):
        """apply the serial parameters best-effort; return whether they applied"""
        return True

    def flush_input(self):
        """drop any buffered input"""

    def send_break(self, us):
        """send a break of ``us`` microseconds (best-effort)"""


# --- loopback -------------------------------------------------------------


class LoopbackBackend(SerialBackend):
    """echo what the guest writes: a self-contained unit with no host transport.

    ``write`` appends to an in-memory FIFO and ``read`` returns the oldest
    bytes, so the guest reads back what it wrote.  It has no host fd, so the
    engine satisfies a pending read as soon as a write lands.
    """

    def __init__(self):
        self._buf = bytearray()

    def open(self):
        pass

    def close(self):
        self._buf.clear()

    def read(self, max_bytes):
        if not self._buf or max_bytes <= 0:
            return b""
        n = min(max_bytes, len(self._buf))
        data = bytes(self._buf[:n])
        del self._buf[:n]
        return data

    def write(self, data):
        self._buf.extend(data)
        return len(data)

    def is_readable(self):
        return bool(self._buf)

    def flush_input(self):
        self._buf.clear()


# --- host stdio -----------------------------------------------------------


class StdioBackend(SerialBackend):
    """the vamos process' own stdin/stdout.

    Input is read non-blocking from ``in_obj``; output is written to
    ``out_obj`` and flushed.  With ``raw`` a host terminal is put into raw mode
    for the unit's lifetime (and restored on close) so single keys arrive
    without line buffering or echo.
    """

    def __init__(self, in_obj=None, out_obj=None, raw=False):
        self.in_obj = in_obj if in_obj is not None else sys.stdin.buffer
        self.out_obj = out_obj if out_obj is not None else sys.stdout.buffer
        self.raw = bool(raw)
        self._saved_termios = None

    def _in_fd(self):
        try:
            return self.in_obj.fileno()
        except (AttributeError, OSError, ValueError):
            return None

    def open(self):
        if not self.raw:
            return
        fd = self._in_fd()
        if fd is None:
            return
        try:
            import termios
            import tty
        except ImportError:  # pragma: no cover - non-Unix
            return
        try:
            if os.isatty(fd):
                self._saved_termios = termios.tcgetattr(fd)
                tty.setraw(fd)
        except (OSError, termios.error):
            self._saved_termios = None

    def close(self):
        if self._saved_termios is None:
            return
        fd = self._in_fd()
        if fd is not None:
            try:
                import termios

                termios.tcsetattr(fd, termios.TCSADRAIN, self._saved_termios)
            except (ImportError, OSError, termios.error):
                pass
        self._saved_termios = None

    def fileno(self):
        return self._in_fd()

    def is_readable(self):
        fd = self._in_fd()
        if fd is None:
            return False
        try:
            r, _, _ = select.select([fd], [], [], 0)
        except (OSError, ValueError):
            return False
        return bool(r)

    def read(self, max_bytes):
        fd = self._in_fd()
        if fd is None:
            return self._read_stream(max_bytes)
        try:
            r, _, _ = select.select([fd], [], [], 0)
        except (OSError, ValueError):
            return b""
        if not r:
            return b""
        try:
            return os.read(fd, max_bytes)
        except OSError as exc:
            if exc.errno in (errno.EAGAIN, errno.EWOULDBLOCK):
                return b""
            return None

    def _read_stream(self, max_bytes):
        """fall back to the stream when it has no descriptor (tests, StringIO)"""
        reader = getattr(self.in_obj, "read1", None)
        if reader is None:
            return b""
        try:
            return reader(max_bytes)
        except (OSError, ValueError):
            return None

    def write(self, data):
        try:
            self.out_obj.write(data)
            self.out_obj.flush()
        except (OSError, ValueError):
            return 0
        return len(data)


# --- sockets --------------------------------------------------------------


class _SocketBackend(SerialBackend):
    """a listening stream socket serving one client at a time.

    ``open`` binds and listens; a client is accepted on the first read.  When
    the client disconnects the backend drops it and, unless ``reconnect`` is
    false, keeps listening for the next one.
    """

    def __init__(self, *, reconnect=True):
        self.reconnect = bool(reconnect)
        self._listener = None
        self._conn = None

    def _create_listener(self):
        raise NotImplementedError

    def open(self):
        if self._listener is None:
            self._listener = self._create_listener()

    def close(self):
        self._drop_conn()
        if self._listener is not None:
            self._close_socket(self._listener)
            self._listener = None

    @staticmethod
    def _close_socket(sock):
        try:
            sock.close()
        except OSError:
            pass

    def _accept(self):
        if self._conn is not None or self._listener is None:
            return
        try:
            r, _, _ = select.select([self._listener], [], [], 0)
        except (OSError, ValueError):
            return
        if not r:
            return
        try:
            conn, _ = self._listener.accept()
        except OSError:
            return
        conn.setblocking(False)
        self._conn = conn

    def _drop_conn(self):
        if self._conn is not None:
            self._close_socket(self._conn)
            self._conn = None
        if not self.reconnect and self._listener is not None:
            self._close_socket(self._listener)
            self._listener = None

    def fileno(self):
        if self._conn is not None:
            return self._conn.fileno()
        if self._listener is not None:
            return self._listener.fileno()
        return None

    def is_readable(self):
        self._accept()
        sock = self._conn if self._conn is not None else self._listener
        if sock is None:
            return False
        try:
            r, _, _ = select.select([sock], [], [], 0)
        except (OSError, ValueError):
            return False
        return bool(r)

    def read(self, max_bytes):
        self._accept()
        if self._conn is None:
            return b""
        try:
            data = self._conn.recv(max_bytes)
        except BlockingIOError:
            return b""
        except OSError:
            self._drop_conn()
            return None
        if not data:
            # the peer closed the connection
            self._drop_conn()
            return None
        return data

    def write(self, data):
        self._accept()
        if self._conn is None:
            return 0
        try:
            return self._conn.send(data)
        except BlockingIOError:
            return 0
        except OSError:
            self._drop_conn()
            return 0


class UdsBackend(_SocketBackend):
    """a Unix domain socket at ``PATH``.

    ``open`` removes a stale socket file, binds and listens.  One client is
    served at a time; on disconnect the socket is closed and removed.
    """

    def __init__(self, path, *, reconnect=True):
        super().__init__(reconnect=reconnect)
        self.path = path

    def _create_listener(self):
        if os.path.exists(self.path):
            try:
                mode = os.stat(self.path).st_mode
            except OSError as exc:
                raise BackendError("cannot stat %s: %s" % (self.path, exc))
            if not stat.S_ISSOCK(mode):
                raise BackendError("%s exists and is not a socket" % self.path)
            try:
                os.unlink(self.path)
            except OSError as exc:
                raise BackendError("cannot remove stale %s: %s" % (self.path, exc))
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            sock.bind(self.path)
            sock.listen(1)
            sock.setblocking(False)
        except OSError as exc:
            sock.close()
            raise BackendError("cannot listen on %s: %s" % (self.path, exc))
        return sock

    def close(self):
        super().close()
        try:
            os.unlink(self.path)
        except OSError:
            pass


class TcpBackend(_SocketBackend):
    """a listening TCP socket; one client is served at a time."""

    def __init__(self, host, port, *, reconnect=True):
        super().__init__(reconnect=reconnect)
        self.host = host
        self.port = port

    def _create_listener(self):
        try:
            infos = socket.getaddrinfo(
                self.host,
                self.port,
                type=socket.SOCK_STREAM,
                flags=socket.AI_PASSIVE,
            )
        except socket.gaierror as exc:
            raise BackendError("cannot resolve %s:%s: %s" % (self.host, self.port, exc))
        last_error = None
        for family, socktype, proto, _, sockaddr in infos:
            sock = socket.socket(family, socktype, proto)
            try:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                sock.bind(sockaddr)
                sock.listen(1)
                sock.setblocking(False)
            except OSError as exc:
                sock.close()
                last_error = exc
                continue
            return sock
        raise BackendError(
            "cannot listen on %s:%s: %s" % (self.host, self.port, last_error)
        )


# --- spec grammar ---------------------------------------------------------


def _cfg_bool(cfg, key, default):
    """read a boolean option from a parsed ``?opts`` dict"""
    if key not in cfg:
        return default
    value = cfg[key]
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() not in ("0", "false", "off", "no", "")
    return bool(value)


def _parse_unit(value):
    if value is None:
        return None
    try:
        unit = int(value)
    except (TypeError, ValueError):
        raise BackendError("unit must be an integer, got %r" % (value,))
    if unit < 0:
        raise BackendError("unit must not be negative")
    return unit


def _parse_tcp(args):
    """parse the ``tcp:[HOST:]PORT`` argument (default host 127.0.0.1)"""
    if len(args) != 1 or not args[0]:
        raise BackendError("tcp: needs [HOST:]PORT")
    text = args[0]
    host = "127.0.0.1"
    if text.startswith("["):
        end = text.find("]")
        if end < 0:
            raise BackendError("tcp: unbalanced '[' in %r" % (text,))
        host = text[1:end]
        rest = text[end + 1 :]
        if not rest.startswith(":"):
            raise BackendError("tcp: missing port in %r" % (text,))
        port_text = rest[1:]
    elif ":" in text:
        host, port_text = text.rsplit(":", 1)
        if not host:
            host = "127.0.0.1"
    else:
        port_text = text
    try:
        port = int(port_text)
    except ValueError:
        raise BackendError("tcp: invalid port %r" % (port_text,))
    if not 0 <= port <= 65535:
        raise BackendError("tcp: port %d out of range" % port)
    return host, port


def _make_pyserial_backend(args, cfg):
    """build the optional pyserial backend for a ``serial:PORT`` spec.

    The import is deferred to here, so the ``pyserial`` dependency is only
    required when a ``serial:`` unit is actually configured.  A missing
    dependency is a startup configuration error.
    """
    from .pyserial import PyserialBackend, pyserial_available

    if not pyserial_available():
        raise BackendError(
            "the serial: backend needs the optional pyserial package "
            "(install with: pip install 'amitools[serial]')"
        )
    if len(args) != 1 or not args[0]:
        raise BackendError("serial: needs a port name (serial:PORT)")
    return PyserialBackend(args[0])


def make_backend(spec):
    """build the backend for a serial transport spec.

    Grammar: ``KIND[:ARGS][?OPTS]`` with the kinds ``loopback``, ``stdio``,
    ``uds:PATH``, ``tcp:[HOST:]PORT`` and ``serial:PORT``.  The optional
    ``?unit=N`` option is stored on the backend (``backend.unit``); the runtime
    uses the spec's position in the unit list otherwise.
    """
    try:
        parsed = Spec.parse(str(spec))
    except ValueError as exc:
        raise BackendError("invalid serial spec %r: %s" % (spec, exc))
    kind = parsed.name.lower()
    args = parsed.src_list
    cfg = parsed.cfg
    reconnect = _cfg_bool(cfg, "reconnect", True)

    if kind == "loopback":
        backend = LoopbackBackend()
    elif kind == "stdio":
        backend = StdioBackend(raw=_cfg_bool(cfg, "raw", False))
    elif kind == "uds":
        if len(args) != 1 or not args[0]:
            raise BackendError("uds: needs a socket path (uds:PATH)")
        backend = UdsBackend(args[0], reconnect=reconnect)
    elif kind == "tcp":
        host, port = _parse_tcp(args)
        backend = TcpBackend(host, port, reconnect=reconnect)
    elif kind == "serial":
        backend = _make_pyserial_backend(args, cfg)
    else:
        raise BackendError("unknown serial backend %r" % (kind,))

    backend.unit = _parse_unit(cfg.get("unit"))
    return backend


def build_backends(specs):
    """build the ``{unit: backend}`` map from a list of serial specs.

    The unit number is the spec's position in the list unless the spec
    overrides it with ``?unit=N``; a unit configured twice is an error.  The
    backends are not opened here (the device opens them when it is built).
    """
    if not specs:
        return {}
    backends = {}
    for index, spec in enumerate(specs):
        backend = make_backend(spec)
        unit = backend.unit if backend.unit is not None else index
        if unit in backends:
            raise BackendError("serial unit %d is configured twice" % unit)
        backends[unit] = backend
    return backends


__all__ = [
    "BackendError",
    "SerialBackend",
    "LoopbackBackend",
    "StdioBackend",
    "UdsBackend",
    "TcpBackend",
    "make_backend",
    "build_backends",
]
