"""TLS transport for the remote server and client.

TLS sits *below* the framing: the socket is wrapped before the protocol
:data:`~amitools.vamos.remote.protocol.MAGIC` is peeked at, so the wire protocol
is unchanged.  The server presents a certificate (``tls_cert``/``tls_key``) and,
when ``tls_ca`` is given, requires a client certificate signed by that CA
(mTLS).  The client verifies the server against a given CA or the system trust
store; verification and hostname checking can be turned off for a self-signed
test server, and it can present a client certificate of its own.

The server's handshake is a blocking ``wrap_socket`` on the accept loop.  It is
bounded by :data:`HANDSHAKE_TIMEOUT` so a stalled peer cannot hold the accept
loop forever; moving the handshake off the scheduler thread is a later
refinement (see the server module).
"""

import ssl

# how long an accepted connection may take to finish the blocking TLS handshake
# before it is dropped (the handshake runs on the accept loop, so this bounds
# how long it can stall the other sessions)
HANDSHAKE_TIMEOUT = 5.0


def server_context(cert, key, ca=None):
    """build the server-side :class:`ssl.SSLContext`.

    ``ca`` (if given) enables client-certificate verification (mTLS).
    """
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(cert, key)
    if ca:
        ctx.load_verify_locations(ca)
        ctx.verify_mode = ssl.CERT_REQUIRED
    return ctx


def client_context(ca=None, verify=True, cert=None, key=None):
    """build the client-side :class:`ssl.SSLContext`.

    ``verify`` false turns off both certificate and hostname verification
    (a self-signed test server).  ``cert``/``key`` present a client
    certificate for mTLS.
    """
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    if verify:
        if ca:
            ctx.load_verify_locations(ca)
        else:
            ctx.load_default_certs()
        ctx.check_hostname = True
        ctx.verify_mode = ssl.CERT_REQUIRED
    else:
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    if cert:
        ctx.load_cert_chain(cert, key)
    return ctx


def wrap_server(sock, context, timeout=HANDSHAKE_TIMEOUT):
    """wrap an accepted socket server-side, bounding the handshake.

    On success the returned socket is blocking again (the session's framing
    reads and writes stay on the simple blocking path).
    """
    if timeout is not None:
        sock.settimeout(timeout)
    wrapped = context.wrap_socket(sock, server_side=True)
    wrapped.settimeout(None)
    return wrapped


def wrap_client(sock, context, server_hostname=None):
    """wrap a connected socket client-side."""
    return context.wrap_socket(sock, server_hostname=server_hostname)
