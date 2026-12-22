"""the non-blocking socket helpers (remote/sockio.py)."""

import socket

from amitools.vamos.remote import sockio


def remote_sockio_recv_nowait_test():
    a, b = socket.socketpair()
    try:
        # no data buffered -> None (not an error, not EOF)
        assert sockio.recv_nowait(a, 16) is None
        b.sendall(b"hi")
        assert sockio.recv_nowait(a, 16) == b"hi"
        # the peer closed -> EOF
        b.close()
        assert sockio.recv_nowait(a, 16) == b""
    finally:
        a.close()


def remote_sockio_send_nowait_test():
    a, b = socket.socketpair()
    try:
        assert sockio.send_nowait(a, b"hello") == 5
        assert b.recv(5) == b"hello"
    finally:
        a.close()
        b.close()
