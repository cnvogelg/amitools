"""non-blocking socket helpers for the remote session loop.

A session socket stays **blocking** (the handshake and the framed writes use the
simple blocking ``recv``/``sendall`` path), but the server's scheduler polls it
opportunistically between slices and must never block there.  A plain socket
does that with the ``MSG_DONTWAIT`` flag; an :class:`ssl.SSLSocket` rejects a
non-zero flag, so it is briefly switched to non-blocking for the call instead.
"""

import socket
import ssl

_MSG_DONTWAIT = getattr(socket, "MSG_DONTWAIT", 0)

_WANT = (ssl.SSLWantReadError, ssl.SSLWantWriteError, BlockingIOError, InterruptedError)


def recv_nowait(sock, size):
    """read up to ``size`` bytes without blocking.

    Returns the bytes read, ``b""`` on EOF, or ``None`` when no data is
    currently available.
    """
    if isinstance(sock, ssl.SSLSocket):
        sock.setblocking(False)
        try:
            return sock.recv(size)
        except _WANT:
            return None
        finally:
            sock.setblocking(True)
    try:
        return sock.recv(size, _MSG_DONTWAIT)
    except (BlockingIOError, InterruptedError):
        return None


def send_nowait(sock, data):
    """send as much of ``data`` as possible without blocking; returns the count.

    Returns 0 when the socket is not writable right now.
    """
    if isinstance(sock, ssl.SSLSocket):
        sock.setblocking(False)
        try:
            return sock.send(data)
        except _WANT:
            return 0
        finally:
            sock.setblocking(True)
    try:
        return sock.send(data, _MSG_DONTWAIT)
    except (BlockingIOError, InterruptedError):
        return 0
