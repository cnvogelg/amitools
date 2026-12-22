"""the TLS context builders (remote/tls.py)."""

import os
import ssl

import pytest

from amitools.vamos.remote import tls

TLS_DIR = os.path.normpath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, "data", "tls")
)
CERT = os.path.join(TLS_DIR, "server.pem")
KEY = os.path.join(TLS_DIR, "server.key")
CA = os.path.join(TLS_DIR, "ca.pem")
CLIENT_CERT = os.path.join(TLS_DIR, "client.pem")
CLIENT_KEY = os.path.join(TLS_DIR, "client.key")


def remote_tls_server_context_test():
    # without a CA the server does not ask for a client certificate
    ctx = tls.server_context(CERT, KEY)
    assert ctx.verify_mode == ssl.CERT_NONE
    # with a CA it requires one (mTLS)
    ctx = tls.server_context(CERT, KEY, CA)
    assert ctx.verify_mode == ssl.CERT_REQUIRED


def remote_tls_server_context_bad_cert_test(tmp_path):
    with pytest.raises((ssl.SSLError, OSError)):
        tls.server_context(str(tmp_path / "nope.pem"), KEY)


def remote_tls_client_context_verify_test():
    ctx = tls.client_context(CA)
    assert ctx.verify_mode == ssl.CERT_REQUIRED
    assert ctx.check_hostname is True


def remote_tls_client_context_no_verify_test():
    ctx = tls.client_context(verify=False)
    assert ctx.verify_mode == ssl.CERT_NONE
    assert ctx.check_hostname is False


def remote_tls_client_context_mtls_test():
    # a client certificate is loaded without changing verification
    ctx = tls.client_context(CA, True, CLIENT_CERT, CLIENT_KEY)
    assert ctx.verify_mode == ssl.CERT_REQUIRED
