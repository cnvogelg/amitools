"""``vamosd``: the remote-console server.

The server builds one :class:`~amitools.vamos.runtime.VamosRuntime` with a
**null** backend for its built-in default ``CONSOLE:`` (so the default console
never touches the host tty), and then serves sessions on the shared scheduler.
Each connection is auto-detected as framed or raw, started as a
:class:`~amitools.vamos.remote.server.session.Session`, and its process task is
added to the shared scheduler; :class:`Server` runs the scheduler in slices and
accepts new connections between them, so several sessions are live at once.

:class:`ServerConfig` carries the ``[server]`` options; the config parser and
CLI live in the tool wrapper (``amitools.tools.vamosd``).
"""

import os
import select
import signal
import socket
import ssl
import time
from dataclasses import dataclass, field

from amitools.vamos.lib.dos.process import SHELL_SEG_DEFAULT
from amitools.vamos.log import log_help, log_main, log_setup
from amitools.vamos.remote import auth, protocol, tls
from amitools.vamos.remote.protocol import SESSION_PROC, SESSION_SHELL
from amitools.vamos.runtime import RET_CODE_CONFIG_ERROR, VamosRuntime
from amitools.vamos.schedule import RunResult, TaskState

from .console import null_backend_factory
from .session import (
    SessionTasks,
    add_session_task,
    collect_session_exit,
    finish_session,
    start_session,
)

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
    max_clients: int = 0
    max_frame: int = protocol.MAX_FRAME_DEFAULT
    auth_token: str = ""
    tls_cert: str = ""
    tls_key: str = ""
    tls_ca: str = ""
    tls_context: object = None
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


def _close_socket(sock):
    try:
        sock.close()
    except OSError:
        pass


def build_runtime(mp):
    """build the shared runtime with a null backend for its default console.

    The default ``CONSOLE:`` is a null sink (it must never touch the host tty);
    every session gets its own console instance over its remote backend (see
    :mod:`amitools.vamos.remote.server.session`).
    """
    return VamosRuntime(mp, console_backend_factory=null_backend_factory)


class Server:
    """serve several remote sessions on one shared runtime.

    The runtime's scheduler drives the sessions: each accepted connection
    starts a :class:`~amitools.vamos.remote.server.session.Session` whose
    process task is added to the shared scheduler, and the loop runs the
    scheduler in slices, accepting new connections between them.  A session is
    finalized once its process task has terminated.  A session's ``Run``
    children are attributed to it through the scheduler's ``ADD_TASK`` events,
    so a session never tears down another session's tasks.
    """

    # how long the loop blocks for a connection when nothing is running
    idle_poll = 0.5
    # how long it paces itself after every task went to wait
    idle_slice = 0.05

    def __init__(self, runtime, config, listen_sock):
        self.runtime = runtime
        self.config = config
        self.listen_sock = listen_sock
        self.sessions = []
        self.running = True
        sched_cfg = getattr(runtime.scheduler, "config", None)
        self._max_cycles = getattr(sched_cfg, "slice_cycles", 1000) or 1000

    # ----- lifecycle -----

    def stop(self):
        """ask the loop to stop and unblock a pending accept"""
        self.running = False
        _close_socket(self.listen_sock)

    def serve_forever(self):
        """accept and serve sessions until stopped; returns 0."""
        self.listen_sock.setblocking(False)
        try:
            while self.running:
                self.accept_pending()
                if not self.sessions:
                    if not self._wait(self.idle_poll):
                        break
                    continue
                result = self.run_slice()
                self.reap_sessions()
                if self.config.one_shot and not self.sessions:
                    log_main.info("vamosd: one-shot session done, exiting")
                    break
                # service the sockets: no wait while a task is runnable, else
                # block up to the idle tick (the read waiter is woken by poll)
                timeout = 0.0 if result is RunResult.BUSY else self.idle_slice
                self.poll_once(timeout)
        finally:
            self.close_all()
        return 0

    def close_all(self):
        """finalize every live session (server shutdown)"""
        for session in list(self.sessions):
            if session.exit_code is None:
                collect_session_exit(session)
            self._finish(session)

    # ----- accept -----

    def accept_pending(self):
        """accept every currently pending connection (non-blocking)."""
        accepted = 0
        while True:
            try:
                conn, addr = self.listen_sock.accept()
            except (BlockingIOError, InterruptedError):
                break
            except OSError:
                # the listen socket was closed (server shutdown)
                self.running = False
                break
            accepted += 1
            self._start(conn, addr)
        return accepted

    def _start(self, conn, addr):
        conn.setblocking(True)
        conn.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        log_main.info("remote connection from %r", addr)
        if self.config.tls_context is not None:
            try:
                conn = tls.wrap_server(conn, self.config.tls_context)
            except (ssl.SSLError, OSError) as exc:
                log_main.warning("remote session: TLS handshake failed: %s", exc)
                _close_socket(conn)
                return
        try:
            session = start_session(
                conn,
                self.runtime,
                self.config,
                scheduler=self.runtime.scheduler,
                full=self._at_capacity(),
            )
        except Exception as exc:
            log_main.error("remote session failed: %s", exc)
            _close_socket(conn)
            return
        if session is None:
            return
        session.tasks = SessionTasks(self.runtime.scheduler, session.sched_task)
        add_session_task(session, self.runtime)
        self.sessions.append(session)

    def _at_capacity(self):
        """whether another session would exceed ``max_clients`` (0 = no limit)"""
        limit = self.config.max_clients
        return bool(limit) and len(self.sessions) >= limit

    # ----- run / reap -----

    def poll_once(self, timeout):
        """accept new connections and service the session sockets.

        Runs on the scheduler thread, between slices; it must only do socket
        I/O and signal tasks.  A readable session socket is drained into the
        session's stream buffer, which wakes the task waiting on that console.
        A session with queued output is flushed once its socket is writable.
        Returns whether the server should keep running.
        """
        self.accept_pending()
        if not self.running:
            return False
        listen = self.listen_sock
        socks = [listen]
        by_fd = {}
        wlist = []
        for session in self.sessions:
            fd = self._stream_fd(session)
            if fd is not None:
                socks.append(fd)
                by_fd[fd] = session
                if session.stream.has_pending_output():
                    wlist.append(fd)
        try:
            ready, writable, _ = select.select(socks, wlist, [], timeout)
        except (OSError, ValueError):
            return self.running
        for fd in ready:
            session = by_fd.get(fd)
            if session is not None:
                try:
                    if session.stream.poll():
                        session.last_rx = time.monotonic()
                except Exception as exc:
                    log_main.error("remote session: poll failed: %s", exc)
        for fd in writable:
            session = by_fd.get(fd)
            if session is not None:
                try:
                    session.stream.flush_output()
                except Exception as exc:
                    log_main.error("remote session: flush failed: %s", exc)
        if listen in ready:
            # a new connection arrived while we were waiting
            self.accept_pending()
        self.reap_idle()
        return self.running

    def reap_idle(self):
        """tear down sessions that missed their keepalive while waiting.

        A session whose task is running is never reaped by idleness; only a
        session parked in ``WAIT`` (e.g. a shell at a prompt) is, and only when
        the client stops pinging within ``idle_timeout`` seconds.
        """
        timeout = self.config.idle_timeout
        if not timeout:
            return
        now = time.monotonic()
        for session in list(self.sessions):
            if session.sched_task.get_state() != TaskState.TS_WAIT:
                continue
            if now - session.last_rx <= timeout:
                continue
            log_main.info(
                "remote session: idle for %.1fs, reaping %r", timeout, session
            )
            session.close_reason = (protocol.ERR_IDLE_TIMEOUT, "idle timeout")
            self._finish(session, include_main=True)

    @staticmethod
    def _stream_fd(session):
        try:
            fd = session.stream.fileno()
        except (OSError, ValueError):
            return None
        return fd if fd is not None and fd >= 0 else None

    def run_slice(self):
        """run the shared scheduler for one slice; returns its RunResult."""
        try:
            return self.runtime.scheduler.run_until_idle(self._max_cycles)
        except Exception as exc:
            log_main.error("remote session failed: %s", exc)
            self._fail_sessions()
            return RunResult.DONE

    def reap_sessions(self):
        """finalize every session whose process task has terminated."""
        for session in list(self.sessions):
            if session.sched_task.get_state() == TaskState.TS_REMOVED:
                collect_session_exit(session)
                self._finish(session)

    def _finish(self, session, include_main=False):
        self._remove_session_tasks(session, include_main=include_main)
        finish_session(session, self.runtime)
        try:
            session.proc.free()
        except Exception as exc:
            log_main.warning("remote session: freeing process failed: %s", exc)
        if session in self.sessions:
            self.sessions.remove(session)

    def _fail_sessions(self):
        """finalize the sessions whose task died in an exception."""
        failed = [
            s for s in self.sessions if s.sched_task.get_state() == TaskState.TS_REMOVED
        ]
        if not failed:
            failed = list(self.sessions)
        for session in failed:
            session.exit_code = 255
            self._finish(session)

    # ----- per-session task set -----

    def _remove_session_tasks(self, session, include_main=False):
        """stop and forget every task the session left behind."""
        task_set = getattr(session, "tasks", None)
        if task_set is None:
            return
        task_set.remove_leftovers(include_main=include_main)
        task_set.close()

    # ----- waiting -----

    def _wait(self, timeout):
        """block on the listen socket up to ``timeout``; False when stopping."""
        if not self.running:
            return False
        try:
            select.select([self.listen_sock], [], [], timeout)
        except (OSError, ValueError):
            return False
        return self.running


def _install_stop_handlers(server):
    """route SIGINT/SIGTERM to a clean shutdown; return the replaced handlers.

    Ctrl-C (and ``kill``) otherwise just interrupts the blocking ``select`` and
    unwinds with a ``KeyboardInterrupt`` traceback, skipping the orderly session
    teardown.  Installing a handler that calls :meth:`Server.stop` lets the loop
    leave through its normal path.  ``signal.signal`` only works on the main
    thread, so a server run on another thread (the tests) simply gets no
    handlers and is stopped by closing its socket instead.
    """

    def handler(signum, frame):
        log_main.info("vamosd: got signal %d, shutting down", signum)
        server.stop()

    old = {}
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            old[sig] = signal.signal(sig, handler)
        except (ValueError, OSError):
            pass
    return old


def _restore_stop_handlers(old):
    for sig, handler in old.items():
        try:
            signal.signal(sig, handler)
        except (ValueError, OSError):
            pass


def serve(runtime, config, on_ready=None):
    """accept connections and serve sessions until stopped.

    ``on_ready`` (if given) is called with the bound listen socket once it is
    ready, before the first accept; the tests use it to learn the port.

    SIGINT/SIGTERM stop the server cleanly (the signal handler closes the
    listen socket, the loop tears the sessions and the runtime down and returns
    0).  A ``KeyboardInterrupt`` that slips through (no handler could be
    installed, e.g. a non-main thread) is treated the same way.
    """
    sock = make_listen_socket(config)
    log_main.info(
        "vamosd listening on %s",
        config.unix if config.unix else "%s:%d" % (config.host, config.port),
    )
    if on_ready is not None:
        on_ready(sock)
    server = Server(runtime, config, sock)
    old_handlers = _install_stop_handlers(server)
    try:
        return server.serve_forever()
    except KeyboardInterrupt:
        log_main.info("vamosd: interrupted, shutting down")
        return 0
    finally:
        _restore_stop_handlers(old_handlers)
        _close_socket(sock)
        if config.unix and os.path.exists(config.unix):
            try:
                os.unlink(config.unix)
            except OSError:
                pass


def _is_loopback(host):
    """whether ``host`` is a loopback address (for the cleartext warning)"""
    return host in ("", "localhost", "::1") or host.startswith("127.")


def config_from_parser(parser):
    """build a :class:`ServerConfig` from a parsed ``vamosd`` parser.

    The precedence is command line -> ``VAMOS_HOST``/``VAMOS_PORT`` -> the
    ``[server]`` config default.  The auth token is resolved the same way
    (command line -> ``VAMOS_TOKEN`` -> config) and, when set, forces the raw
    fallback off (a raw connection carries no handshake and cannot
    authenticate).  TLS (``tls_cert``/``tls_key``) forces it off too.  Returns
    ``None`` on an invalid token or TLS configuration.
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
    try:
        auth_token = auth.resolve_token(
            opts.auth_token,
            opts.auth_token_file,
            scfg.auth_token,
            scfg.auth_token_file,
            os.environ.get(auth.TOKEN_ENV),
        )
    except (ValueError, OSError) as exc:
        log_main.error("vamosd: auth token: %s", exc)
        return None
    tls_cert = scfg.tls_cert
    tls_key = scfg.tls_key
    tls_ca = scfg.tls_ca
    tls_context = None
    if tls_cert or tls_key or tls_ca:
        if not (tls_cert and tls_key):
            log_main.error("vamosd: TLS needs both --tls-cert and --tls-key")
            return None
        try:
            tls_context = tls.server_context(tls_cert, tls_key, tls_ca or None)
        except (ssl.SSLError, OSError) as exc:
            log_main.error("vamosd: TLS: %s", exc)
            return None
    raw_fallback = scfg.raw_fallback
    if (auth_token or tls_context) and raw_fallback:
        log_main.warning(
            "vamosd: auth/TLS is set; the raw (non-framed) fallback is "
            "disabled because it cannot authenticate or encrypt"
        )
        raw_fallback = False
    if auth_token and tls_context is None and not unix and not _is_loopback(host):
        log_main.warning(
            "vamosd: binding %s with an auth token but no TLS; the token is "
            "sent in cleartext",
            host,
        )
    return ServerConfig(
        host=host,
        port=port,
        unix=unix,
        backlog=scfg.backlog,
        session=session,
        allow_shell=scfg.allow_shell,
        allow_proc=scfg.allow_proc,
        raw_fallback=raw_fallback,
        detect_timeout_ms=scfg.detect_timeout_ms,
        one_shot=scfg.one_shot,
        idle_timeout=scfg.idle_timeout,
        max_clients=scfg.max_clients,
        max_frame=scfg.max_frame,
        auth_token=auth_token,
        tls_cert=tls_cert,
        tls_key=tls_key,
        tls_ca=tls_ca,
        tls_context=tls_context,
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
    if config is None:
        return RET_CODE_CONFIG_ERROR
    runtime = build_runtime(parser)
    try:
        if not runtime.setup():
            return RET_CODE_CONFIG_ERROR
        if not check_shell_seg(runtime, config):
            return RET_CODE_CONFIG_ERROR
        return serve(runtime, config)
    finally:
        runtime.teardown()
