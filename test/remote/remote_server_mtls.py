"""Live end-to-end test for the mTLS remote server (client certificates).

A separate module again (one ``VamosRuntime`` at a time; see
``remote_server_auth.py``).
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
CLIENT_CERT = os.path.join(TLS_DIR, "client.pem")
CLIENT_KEY = os.path.join(TLS_DIR, "client.key")


@pytest.fixture(scope="module")
def remote_server_mtls(vrun):
    """a ``vamosd`` that requires a client certificate signed by ``ca.pem``."""
    server = _boot_server(vrun, ["--tls-cert", CERT, "--tls-key", KEY, "--tls-ca", CA])
    yield server
    server.stop()


def remote_server_mtls_ok_test(remote_server_mtls):
    """a client that presents a certificate signed by the CA is served"""
    client = remote_server_mtls.client(
        protocol.SESSION_PROC,
        "cmd:hello.py",
        tls_context=tls.client_context(CA, True, CLIENT_CERT, CLIENT_KEY),
    )
    try:
        client.handshake()
        assert client.wait_output("hello from hello")
        assert client.wait_exit() == 0
    finally:
        client.close()


def remote_server_mtls_no_client_cert_test(remote_server_mtls):
    """a client without a certificate is refused by the mTLS server"""
    with pytest.raises((OSError, AssertionError, protocol.ConnectionClosed)):
        client = remote_server_mtls.client(
            protocol.SESSION_PROC,
            "cmd:hello.py",
            tls_context=tls.client_context(CA),
        )
        try:
            client.handshake()
        finally:
            client.close()
