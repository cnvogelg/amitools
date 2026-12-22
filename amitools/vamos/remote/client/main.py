"""``vamos-rcli``: connect to a vamos server and present the console.

The client builds no machine: it opens a framed connection, performs the
handshake (``HELLO`` + ``SESSION``), applies the server's initial console mode
to the local terminal and then serves the session until the server sends
``EXIT``/``CLOSE``.  The console engine runs on the server, so the client is a
thin byte terminal (see :mod:`amitools.vamos.remote.client.console`).
"""

import os
import socket
import sys

from amitools.vamos.log import log_help, log_setup
from amitools.vamos.remote import auth, protocol, tls
from amitools.vamos.remote.channel import FrameChannel
from amitools.vamos.remote.protocol import (
    MSG_AUTH,
    MSG_ERROR,
    MSG_HELLO,
    MSG_SESSION,
    MSG_WELCOME,
    PROTO_VERSION,
    SESSION_PROC,
    SESSION_SHELL,
    ConnectionClosed,
    ProtocolError,
)
from .console import ClientConsole, client_caps
from .terminal import ClientTerminal

RET_CODE_CLIENT_ERROR = 1


def _input_fd(obj):
    try:
        return obj.fileno()
    except (AttributeError, OSError, ValueError):
        return None


def _close_quietly(sock):
    try:
        sock.close()
    except OSError:
        pass


def _connect(host, port, unix):
    if unix:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.connect(unix)
    else:
        sock = socket.create_connection((host, port))
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
    return sock


def run_client(
    host,
    port,
    *,
    kind=SESSION_SHELL,
    cmdline="",
    client_name="vamos-rcli",
    unix=None,
    ping_interval=None,
    auth_token="",
    use_tls=False,
    tls_ca=None,
    tls_verify=True,
    tls_server_name=None,
    tls_cert=None,
    tls_key=None,
    in_obj=None,
    out_obj=None,
    err_obj=None,
    passthru=None,
):
    """connect, handshake and serve one session; return the exit code."""
    if in_obj is None:
        in_obj = sys.stdin.buffer
    if out_obj is None:
        out_obj = sys.stdout.buffer
    if err_obj is None:
        err_obj = sys.stderr
    if passthru is None:
        passthru = kind == SESSION_PROC

    try:
        sock = _connect(host, port, unix)
    except OSError as exc:
        err_obj.write("vamos-rcli: cannot connect: %s\n" % exc)
        return RET_CODE_CLIENT_ERROR
    if use_tls:
        try:
            context = tls.client_context(tls_ca, tls_verify, tls_cert, tls_key)
            sock = tls.wrap_client(sock, context, tls_server_name or host)
        except OSError as exc:
            err_obj.write("vamos-rcli: TLS handshake failed: %s\n" % exc)
            _close_quietly(sock)
            return RET_CODE_CLIENT_ERROR

    channel = FrameChannel(sock)
    caps = client_caps(in_obj, out_obj, passthru=passthru)
    try:
        channel.send_magic()
        channel.write_frame(
            MSG_HELLO, protocol.pack_hello(PROTO_VERSION, caps, client_name)
        )
        if auth_token:
            channel.write_frame(MSG_AUTH, protocol.pack_auth(auth_token))
        channel.write_frame(MSG_SESSION, protocol.pack_session(kind, cmdline))
        frame = channel.read_frame()
    except (OSError, ConnectionClosed, ProtocolError) as exc:
        err_obj.write("vamos-rcli: handshake failed: %s\n" % exc)
        channel.close()
        return RET_CODE_CLIENT_ERROR

    if frame.type == MSG_ERROR:
        code, msg = protocol.unpack_error(frame.payload)
        err_obj.write("vamos-rcli: server refused session: %s\n" % msg)
        channel.close()
        return RET_CODE_CLIENT_ERROR
    if frame.type != MSG_WELCOME:
        err_obj.write(
            "vamos-rcli: unexpected handshake reply %s\n"
            % protocol.msg_name(frame.type)
        )
        channel.close()
        return RET_CODE_CLIENT_ERROR

    proto, _srv_caps, _policy, mode, _server = protocol.unpack_welcome(frame.payload)
    if proto != PROTO_VERSION:
        err_obj.write(
            "vamos-rcli: protocol mismatch (server %d, client %d)\n"
            % (proto, PROTO_VERSION)
        )
        channel.close()
        return RET_CODE_CLIENT_ERROR

    terminal = ClientTerminal(in_obj, out_obj)
    # apply the server's initial console mode
    terminal.set_mode(mode)
    console = ClientConsole(channel, terminal)
    try:
        exit_code = console.run(_input_fd(in_obj), ping_interval=ping_interval)
    finally:
        console.close()

    if console.error is not None:
        _code, msg = console.error
        err_obj.write("vamos-rcli: session error: %s\n" % msg)
        return RET_CODE_CLIENT_ERROR
    if exit_code is None:
        return 0
    return exit_code & 0xFF


def main(cfg_files=None, args=None, cfg_dict=None):
    """``vamos-rcli`` entry point: parse the config and connect."""
    from amitools.vamos.cfg import VamosClientParser

    parser = VamosClientParser()
    if not parser.parse(cfg_files, args, cfg_dict):
        return RET_CODE_CLIENT_ERROR
    log_cfg = parser.get_log_dict().logging
    if not log_setup(log_cfg):
        log_help()
        return RET_CODE_CLIENT_ERROR

    opts = parser.get_args()
    ccfg = parser.get_client_dict()["client"]
    host = opts.host or os.environ.get("VAMOS_HOST") or ccfg.host
    if opts.port is not None:
        port = opts.port
    else:
        port = int(os.environ.get("VAMOS_PORT") or ccfg.port)
    unix = opts.unix if opts.unix is not None else (ccfg.unix or None)
    kind = SESSION_PROC if (opts.proc or ccfg.proc) else SESSION_SHELL
    cmdline = " ".join(opts.args or [])
    try:
        auth_token = auth.resolve_token(
            opts.auth_token,
            opts.auth_token_file,
            ccfg.auth_token,
            ccfg.auth_token_file,
            os.environ.get(auth.TOKEN_ENV),
        )
    except (ValueError, OSError) as exc:
        sys.stderr.write("vamos-rcli: auth token: %s\n" % exc)
        return RET_CODE_CLIENT_ERROR
    return run_client(
        host,
        port,
        kind=kind,
        cmdline=cmdline,
        unix=unix,
        ping_interval=opts.ping_interval,
        auth_token=auth_token,
        use_tls=ccfg.tls,
        tls_ca=ccfg.tls_ca or None,
        tls_verify=ccfg.tls_verify,
        tls_server_name=ccfg.tls_server_name or None,
        tls_cert=ccfg.tls_cert or None,
        tls_key=ccfg.tls_key or None,
    )


if __name__ == "__main__":
    sys.exit(main())
