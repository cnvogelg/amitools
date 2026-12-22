"""Live end-to-end tests for the TLS remote server.

These boot a real ``vamosd`` with TLS and drive it with real TLS clients.  They
live in their own module because a ``VamosRuntime`` is not safe to instantiate
twice in one process (see ``remote_server_auth.py``); the plain server fixture
of ``remote_server.py`` is finalized before this module's fixture is built.

The framed client/server harness is shared with ``remote_server.py``.
"""

import os

import pytest

from amitools.vamos.remote import protocol, tls
from remote_server import _boot_server

TLS_DIR = os.path.normpath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, "data", "tls")
)
CERT = os.path.join(TLS_DIR, "server.pem")
KEY = os.path.join(TLS_DIR, "server.key")
CA = os.path.join(TLS_DIR, "ca.pem")


@pytest.fixture(scope="module")
def remote_server_tls(vrun):
    """a ``vamosd`` serving over TLS (server certificate signed by ``ca.pem``)."""
    server = _boot_server(vrun, ["--tls-cert", CERT, "--tls-key", KEY])
    yield server
    server.stop()


def remote_server_tls_ok_test(remote_server_tls):
    """a TLS client that trusts the server runs its session"""
    client = remote_server_tls.client(
        protocol.SESSION_PROC, "cmd:hello.py", tls_context=tls.client_context(CA)
    )
    try:
        client.handshake()
        assert client.wait_output("hello from hello")
        assert client.wait_exit() == 0
    finally:
        client.close()


def remote_server_tls_no_verify_test(remote_server_tls):
    """a client that skips verification still connects"""
    client = remote_server_tls.client(
        protocol.SESSION_PROC,
        "cmd:hello.py",
        tls_context=tls.client_context(verify=False),
    )
    try:
        client.handshake()
        assert client.wait_output("hello from hello")
        assert client.wait_exit() == 0
    finally:
        client.close()


def remote_server_tls_untrusted_test(remote_server_tls):
    """a client that does not trust the server fails the handshake"""
    with pytest.raises(OSError):
        remote_server_tls.client(
            protocol.SESSION_PROC,
            "cmd:hello.py",
            tls_context=tls.client_context(),  # the system trust store
        )


def remote_server_tls_plain_refused_test(remote_server_tls):
    """a plain (non-TLS) client cannot talk to a TLS server.

    The server answers the plain bytes with a TLS alert record; the client
    reads those bytes as a frame and raises ``BadFrame`` (a ``ProtocolError``).
    Depending on the race with the server's close it may instead see EOF
    (``ConnectionClosed``) first, so accept either.
    """
    with pytest.raises(
        (OSError, AssertionError, protocol.ProtocolError, protocol.ConnectionClosed)
    ):
        client = remote_server_tls.client(protocol.SESSION_PROC, "cmd:hello.py")
        try:
            client.handshake()
        finally:
            client.close()
