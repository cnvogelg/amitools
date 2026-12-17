"""``vamosd``: the remote-console server.

The server builds one :class:`~amitools.vamos.runtime.VamosRuntime` with a
**null** backend for its built-in default ``CONSOLE:`` (so the default console
never touches the host tty) and then serves one session per connection,
sequentially.  Each connection is auto-detected as framed or raw and handed to
:func:`~amitools.vamos.remote.server.session.serve_connection`, which gives the
session its own console instance over the session socket.

:class:`ServerConfig` carries the ``[server]`` options; the config parser and
CLI live in the tool wrapper (``amitools.tools.vamosd``).
"""

import os
import socket
from dataclasses import dataclass, field

from amitools.vamos.lib.dos.Process import SHELL_SEG_DEFAULT
from amitools.vamos.log import log_help, log_main, log_setup
from amitools.vamos.remote import protocol
from amitools.vamos.remote.protocol import SESSION_PROC, SESSION_SHELL
from amitools.vamos.runtime import RET_CODE_CONFIG_ERROR, VamosRuntime

from .console import null_backend_factory
from .session import serve_connection

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 6800


@dataclass
class ServerConfig:
    """the ``[server]`` options with the documented defaults"""

    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT
    unix: str = None
    backlog: int = 8
    session: int = SESSION_SHELL
    allow_shell: bool = True
    allow_proc: bool = True
    raw_fallback: bool = True
    detect_timeout_ms: int = 500
    one_shot: bool = False
    idle_timeout: int = 0
    max_frame: int = protocol.MAX_FRAME_DEFAULT
    server_name: str = field(default=None)

    def __post_init__(self):
        if not self.server_name:
            self.server_name = socket.gethostname() or "vamosd"


def make_listen_socket(config):
    """create and bind the listen socket (TCP or Unix domain)"""
    if config.unix:
        if os.path.exists(config.unix):
            os.unlink(config.unix)
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.bind(config.unix)
    else:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((config.host, config.port))
    sock.listen(config.backlog)
    return sock


def build_runtime(mp):
    """build the shared runtime with a null backend for its default console.

    The default ``CONSOLE:`` is a null sink (it must never touch the host tty);
    every session gets its own console instance over its remote backend (see
    :mod:`amitools.vamos.remote.server.session`).
    """
    return VamosRuntime(mp, console_backend_factory=null_backend_factory)


def config_from_parser(parser):
    """build a :class:`ServerConfig` from a parsed ``vamosd`` parser.

    The precedence is command line -> ``VAMOS_HOST``/``VAMOS_PORT`` -> the
    ``[server]`` config default.
    """
    opts = parser.get_args()
    scfg = parser.get_server_dict()["server"]
    host = opts.host or os.environ.get("VAMOS_HOST") or scfg.host
    if opts.port is not None:
        port = opts.port
    else:
        port = int(os.environ.get("VAMOS_PORT") or scfg.port)
    unix = (opts.unix if opts.unix is not None else scfg.unix) or None
    session = SESSION_PROC if scfg.session == "proc" else SESSION_SHELL
    return ServerConfig(
        host=host,
        port=port,
        unix=unix,
        backlog=scfg.backlog,
        session=session,
        allow_shell=scfg.allow_shell,
        allow_proc=scfg.allow_proc,
        raw_fallback=scfg.raw_fallback,
        detect_timeout_ms=scfg.detect_timeout_ms,
        one_shot=scfg.one_shot,
        idle_timeout=scfg.idle_timeout,
        max_frame=scfg.max_frame,
    )


def check_shell_seg(runtime, config):
    """pre-flight check that the configured shell seg is available.

    ``vamosd`` allows shell sessions by default, but every shell connection
    loads ``command.shell_bin`` (default ``L:shell-seg``).  Resolve it once at
    startup so a missing seg is a clean config error instead of a failure on
    every client connection.
    """
    if not config.allow_shell:
        return True
    cmd_cfg = runtime.proc_cfg.command
    shell_bin = cmd_cfg.shell_bin or SHELL_SEG_DEFAULT
    try:
        binary = runtime.proc_args.make_bin_path(cmd_cfg, shell_bin)
        if binary is None:
            log_main.error("vamosd: cannot resolve the shell seg '%s'", shell_bin)
            return False
        if not runtime.path_mgr.ami_path_exists(None, binary):
            log_main.error(
                "vamosd: shell seg '%s' not found (shell sessions would fail)",
                binary,
            )
            return False
    except Exception as exc:  # a broken path/handler must not crash startup
        log_main.error("vamosd: shell seg check failed: %s", exc)
        return False
    log_main.info("vamosd: shell seg: %s", binary)
    return True


def serve(runtime, config, on_ready=None):
    """accept connections and serve one session each until stopped.

    ``on_ready`` (if given) is called with the bound listen socket once it is
    ready, before the first accept; the tests use it to learn the port.
    """
    sock = make_listen_socket(config)
    log_main.info(
        "vamosd listening on %s",
        config.unix if config.unix else "%s:%d" % (config.host, config.port),
    )
    if on_ready is not None:
        on_ready(sock)
    try:
        while True:
            conn, addr = sock.accept()
            conn.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
            log_main.info("remote connection from %r", addr)
            try:
                serve_connection(conn, runtime, config)
            except Exception as exc:
                log_main.error("remote session failed: %s", exc)
            finally:
                try:
                    conn.close()
                except OSError:
                    pass
            if config.one_shot:
                log_main.info("vamosd: one-shot session done, exiting")
                break
    finally:
        sock.close()
        if config.unix and os.path.exists(config.unix):
            try:
                os.unlink(config.unix)
            except OSError:
                pass
    return 0


def main(cfg_files=None, args=None, cfg_dict=None):
    """``vamosd`` entry point: parse the config and serve sessions.

    The parser is a :class:`~amitools.vamos.cfg.VamosServerParser`: the full
    machine/runtime configuration (minus the ``vamos`` run-mode options) plus
    the ``[server]`` section, so it is used both for the server options and to
    build the shared runtime.
    """
    from amitools.vamos.cfg import VamosServerParser

    parser = VamosServerParser()
    if not parser.parse(cfg_files, args, cfg_dict):
        return RET_CODE_CONFIG_ERROR
    log_cfg = parser.get_log_dict().logging
    if not log_setup(log_cfg):
        log_help()
        return RET_CODE_CONFIG_ERROR

    config = config_from_parser(parser)
    runtime = build_runtime(parser)
    try:
        if not runtime.setup():
            return RET_CODE_CONFIG_ERROR
        if not check_shell_seg(runtime, config):
            return RET_CODE_CONFIG_ERROR
        return serve(runtime, config)
    finally:
        runtime.teardown()
