"""Live end-to-end tests for the token-authenticated vamos remote server.

These boot a real ``vamosd`` that requires a shared-secret token and drive it
with real protocol clients.  They live in their own module on purpose: a
``VamosRuntime`` is not safe to instantiate twice in one process (the machine
memory is shared), so the auth server must not coexist with the plain server
from ``remote_server.py``.  Pytest finalizes the module-scoped server fixture
of ``remote_server.py`` before this module's fixture is built, so only one
runtime is ever live at a time.

The framed client/server harness is shared with ``remote_server.py``.
"""

import socket

import pytest

from amitools.vamos.remote import protocol
from remote_server import TIMEOUT, _boot_server

TOKEN = "s3cret"


@pytest.fixture(scope="module")
def remote_server_auth(vrun):
    """a ``vamosd`` that requires :data:`TOKEN` (raw fallback off)."""
    server = _boot_server(vrun, ["--auth-token", TOKEN])
    yield server
    server.stop()


def remote_server_auth_ok_test(remote_server_auth):
    """a client that presents the right token runs its session"""
    client = remote_server_auth.client(
        protocol.SESSION_PROC, "cmd:hello.py", auth_token=TOKEN
    )
    try:
        client.handshake()
        assert client.wait_output("hello from hello")
        assert client.wait_exit() == 0
        assert client.error is None
    finally:
        client.close()


def remote_server_auth_wrong_test(remote_server_auth):
    """a wrong token is refused with AUTH_FAILED"""
    client = remote_server_auth.client(
        protocol.SESSION_PROC, "cmd:hello.py", auth_token="nope"
    )
    try:
        assert client.wait_closed()
        assert client.error is not None
        assert client.error[0] == protocol.ERR_AUTH_FAILED
    finally:
        client.close()


def remote_server_auth_missing_test(remote_server_auth):
    """a client that sends no AUTH is refused with AUTH_REQUIRED"""
    client = remote_server_auth.client(protocol.SESSION_PROC, "cmd:hello.py")
    try:
        assert client.wait_closed()
        assert client.error is not None
        assert client.error[0] == protocol.ERR_AUTH_REQUIRED
    finally:
        client.close()


def remote_server_auth_raw_refused_test(remote_server_auth):
    """with a token set the raw fallback is off: a raw connection is dropped"""
    sock = socket.create_connection(
        ("127.0.0.1", remote_server_auth.port), timeout=TIMEOUT
    )
    try:
        sock.sendall(b"get / HTTP\r\n")
        # the server closes the connection instead of running a raw session;
        # unread data in the buffer can surface as a reset rather than an EOF
        sock.settimeout(TIMEOUT)
        try:
            data = sock.recv(4096)
        except (ConnectionResetError, BrokenPipeError):
            data = b""
        assert data == b""
    finally:
        sock.close()
