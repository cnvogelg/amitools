"""one remote-console connection: handshake, process, lifecycle.

A connection is either **framed** (the client opened with the protocol
``MAGIC``) or **raw** (no magic; ``telnet``/``nc``).  A framed session runs the
``HELLO``/``SESSION``/``WELCOME`` handshake and then drives a
:class:`RemoteConsoleStream`; a raw session runs the server's default kind over
a :class:`RawConsoleStream`.

The console engine runs on the **server**: the session wraps its stream in a
:class:`~amitools.vamos.remote.server.console.RemoteBackend` (or
:class:`~amitools.vamos.remote.server.console.RawRemoteBackend`) and asks the
runtime for its own console instance over that backend.  A
``ShellProcess``/``BinProcess`` is then built against the shared runtime with
that console instance, so its ``pr_ConsoleTask`` and standard handles point at
the session's console.

A session is *started* (handshake, console instance, process, ``WELCOME``) but
not run: the caller adds ``sched_task`` to the shared scheduler and, once the
task has terminated, *finishes* the session (send the exit code, free the
console, close the connection).  Several sessions can be live at once on the one
shared machine.  The synchronous :func:`serve_connection` helper starts, runs
and finishes a single session.

The process is built by reusing the existing mode classes
(:class:`~amitools.vamos.mode.ShellMode` /
:class:`~amitools.vamos.mode.ProcMode`): the server only supplies a per-session
``proc_cfg`` (the client's command line) and the shared
:class:`~amitools.vamos.mode.ModeContext` pieces.
"""

import socket
import time
from types import SimpleNamespace

from amitools.vamos.log import log_main
from amitools.vamos.mode import ModeContext, ProcMode, ShellMode
from amitools.vamos.schedule import SchedulerEvent, TaskState

from amitools.vamos.remote import auth, protocol
from amitools.vamos.remote.channel import FrameChannel
from amitools.vamos.remote.protocol import (
    CLOSE_ERROR,
    CLOSE_TIMEOUT,
    ERR_AUTH_FAILED,
    ERR_AUTH_REQUIRED,
    ERR_BAD_MESSAGE,
    ERR_HANDSHAKE_TIMEOUT,
    ERR_PROTO_MISMATCH,
    ERR_SESSION_DENIED,
    ERR_TOO_MANY_CLIENTS,
    MSG_AUTH,
    MSG_CLOSE,
    MSG_ERROR,
    MSG_EXIT,
    MSG_HELLO,
    MSG_SESSION,
    MSG_WELCOME,
    POLICY_CTRL_SIGNALS,
    POLICY_MEDIUM_MODE,
    POLICY_RAW_CONSOLE,
    PROTO_VERSION,
    SESSION_PROC,
    SESSION_SHELL,
    ConnectionClosed,
    ProtocolError,
    msg_name,
)
from amitools.vamos.handler import SCREEN_MODE_COOKED

from .console import (
    ConsoleWaiter,
    RawConsoleStream,
    RawRemoteBackend,
    RemoteBackend,
    RemoteConsoleStream,
)

# what the server itself supports (advertised in WELCOME.caps)
SERVER_CAPS = 0


def console_policy(console_cfg):
    """map the console config to the WELCOME ``policy`` bits.

    ``raw_console`` serves a raw byte stream (no editor, no breaks); otherwise
    ``ctrl_signals`` and ``medium_mode`` describe the editor experience.
    """
    raw = bool(console_cfg.raw_console)
    policy = 0
    if raw:
        policy |= POLICY_RAW_CONSOLE
    if bool(console_cfg.ctrl_signals) and not raw:
        policy |= POLICY_CTRL_SIGNALS
    if bool(console_cfg.medium_mode) and not raw:
        policy |= POLICY_MEDIUM_MODE
    return policy


# ---------------------------------------------------------------------------
# handshake
# ---------------------------------------------------------------------------


def _read_timed(channel, timeout_s):
    """read one frame with a socket timeout, then clear the timeout"""
    channel.sock.settimeout(timeout_s)
    try:
        return channel.read_frame()
    finally:
        channel.sock.settimeout(None)


def read_handshake(channel, detect_timeout_ms, auth_token=""):
    """read ``HELLO`` (+ optional ``AUTH``) + ``SESSION``.

    Returns ``(proto, caps, client, kind, cmd)``.  When ``auth_token`` is set
    the client must present a matching ``AUTH`` frame before ``SESSION``: a
    missing one is ``AUTH_REQUIRED``, a mismatch ``AUTH_FAILED``.  An ``AUTH``
    frame is accepted and ignored when the server has no token, so a
    token-configured client can still talk to an auth-less server.

    Raises :class:`~amitools.vamos.remote.protocol.ProtocolError` with the
    matching wire code on a bad/absent handshake.
    """
    timeout = max(0.0, detect_timeout_ms / 1000.0)
    try:
        frame = _read_timed(channel, timeout)
    except (socket.timeout, TimeoutError) as exc:
        raise ProtocolError(ERR_HANDSHAKE_TIMEOUT, "no HELLO after MAGIC") from exc
    if frame.type != MSG_HELLO:
        raise ProtocolError(
            ERR_BAD_MESSAGE, "expected HELLO, got %s" % msg_name(frame.type)
        )
    proto, caps, client = protocol.unpack_hello(frame.payload)
    if proto != PROTO_VERSION:
        raise ProtocolError(
            ERR_PROTO_MISMATCH,
            "protocol mismatch (server %d, client %d)" % (PROTO_VERSION, proto),
        )
    # an optional AUTH frame precedes SESSION
    try:
        frame = _read_timed(channel, timeout)
    except (socket.timeout, TimeoutError) as exc:
        raise ProtocolError(
            ERR_HANDSHAKE_TIMEOUT, "no AUTH or SESSION after HELLO"
        ) from exc
    if frame.type == MSG_AUTH:
        given = protocol.unpack_auth(frame.payload)
        if auth_token and not auth.token_matches(auth_token, given):
            raise ProtocolError(ERR_AUTH_FAILED, "invalid auth token")
        try:
            frame = _read_timed(channel, timeout)
        except (socket.timeout, TimeoutError) as exc:
            raise ProtocolError(ERR_HANDSHAKE_TIMEOUT, "no SESSION after AUTH") from exc
    elif auth_token:
        raise ProtocolError(ERR_AUTH_REQUIRED, "authentication required")
    if frame.type != MSG_SESSION:
        raise ProtocolError(
            ERR_BAD_MESSAGE, "expected SESSION, got %s" % msg_name(frame.type)
        )
    kind, cmdline = protocol.unpack_session(frame.payload)
    return proto, caps, client, kind, cmdline


def _reject(channel, exc):
    """send ``ERROR`` + ``CLOSE`` for a rejected handshake/session"""
    code = getattr(exc, "code", ERR_BAD_MESSAGE)
    log_main.info("remote session rejected: %s", exc)
    try:
        channel.write_frame(MSG_ERROR, protocol.pack_error(code, str(exc)))
        channel.write_frame(MSG_CLOSE, protocol.pack_close(CLOSE_ERROR))
    except OSError:
        pass
    channel.close()


# ---------------------------------------------------------------------------
# per-session process
# ---------------------------------------------------------------------------


def make_proc_cfg(base_cfg, kind, cmdline):
    """build a per-session ``proc_cfg`` from the runtime's ``process`` config.

    The command line comes from the client (Amiga paths only): a shell gets it
    as its command line, a proc run as a single raw argument (``pure_ami_path``).
    """
    base_cmd = base_cfg.command
    cmd = SimpleNamespace(
        args=[],
        shell=base_cmd.shell,
        shell_bin=base_cmd.shell_bin,
        shell_from=base_cmd.shell_from,
        shell_exit=base_cmd.shell_exit,
        pure_ami_path=base_cmd.pure_ami_path,
        raw_arg=False,
        mode=base_cmd.mode,
    )
    if kind == SESSION_SHELL:
        cmd.shell = True
        cmd.shell_exit = False
        if cmdline:
            cmd.args = [cmdline]
            cmd.raw_arg = True
    else:
        cmd.args = [cmdline] if cmdline else []
        cmd.raw_arg = True
        cmd.pure_ami_path = True
    return SimpleNamespace(command=cmd, stack=base_cfg.stack, vars=base_cfg.vars)


def build_process(runtime, kind, cmdline, console_instance=None):
    """build the session's ``ShellProcess``/``BinProcess`` (or raise).

    ``console_instance`` is the session's own console (created by the runtime
    from the session's backend); the process's ``pr_ConsoleTask`` and standard
    handles come from it, so it never shares a console with another session.
    """
    if kind == SESSION_SHELL:
        mode = ShellMode()
    elif kind == SESSION_PROC:
        mode = ProcMode()
    else:
        raise ProtocolError(ERR_SESSION_DENIED, "unknown session kind %d" % kind)
    proc_cfg = make_proc_cfg(runtime.proc_cfg, kind, cmdline)
    base = runtime.mode_ctx
    ctx = ModeContext(
        proc_cfg,
        base.exec_ctx,
        base.dos_ctx,
        runtime.scheduler,
        runtime.default_runtime,
        runtime.proc_args,
        console_instance=console_instance,
    )
    proc = mode.create_proc(ctx)
    if proc is None:
        raise ProtocolError(ERR_SESSION_DENIED, "cannot run the requested session")
    return proc


def check_kind(kind, allow_shell, allow_proc):
    if kind == SESSION_SHELL and not allow_shell:
        raise ProtocolError(ERR_SESSION_DENIED, "shell sessions are disabled")
    if kind == SESSION_PROC and not allow_proc:
        raise ProtocolError(ERR_SESSION_DENIED, "proc sessions are disabled")


# ---------------------------------------------------------------------------
# task lifecycle
# ---------------------------------------------------------------------------


class SessionTasks:
    """the scheduler tasks belonging to one session.

    A session owns its main process task plus any children it starts (``Run``,
    ``NewCLI``).  The set is maintained from the scheduler's ``ADD_TASK``
    events: a task added while another task of the set is current is inherited
    by the set, so a child is always attributed to the session that created it.
    """

    def __init__(self, scheduler, main_task):
        self.scheduler = scheduler
        self.main_task = main_task
        self.tasks = {main_task}
        scheduler.add_event_callback(self._on_event)

    def _on_event(self, event):
        if event.type != SchedulerEvent.Type.ADD_TASK:
            return
        if event.task in self.tasks:
            return
        # the task adding it (if any) must belong to this session
        if self.scheduler.cur_task in self.tasks:
            self.tasks.add(event.task)

    def close(self):
        """stop tracking tasks (the set keeps its contents)"""
        self.scheduler.remove_event_callback(self._on_event)

    def remove_leftovers(self, include_main=False):
        """stop and remove every child task the session left behind.

        ``include_main`` also removes the session's main task; the reaping path
        uses it to tear down a session whose task is still waiting.
        """
        for task in list(self.tasks):
            if task is self.main_task and not include_main:
                continue  # the main task already terminated
            if task.get_state() == TaskState.TS_REMOVED:
                continue
            log_main.info("remote session: removing leftover task '%s'", task.name)
            try:
                self.scheduler.rem_task(task)
            except Exception as exc:  # never let cleanup mask the session result
                log_main.warning("remote session: removing task failed: %s", exc)


def run_session_tasks(runtime, proc):
    """run one session's process to completion; return its exit code.

    The synchronous helper: it adds the process task to the scheduler, blocks
    until it terminates (``runtime.run_session``), then removes any child task
    the session left behind.
    """
    scheduler = runtime.scheduler
    task_set = SessionTasks(scheduler, proc.get_sched_task())
    try:
        exit_codes = runtime.run_session([proc])
    finally:
        task_set.remove_leftovers()
        task_set.close()
    if not exit_codes:
        return 255
    return exit_codes[0]


# ---------------------------------------------------------------------------
# framed / raw sessions
# ---------------------------------------------------------------------------


def _send_exit(channel, exit_code):
    try:
        channel.write_frame(MSG_EXIT, protocol.pack_exit(exit_code))
    except OSError:
        pass


def _make_backend(stream, caps, medium, raw):
    """wrap a session stream in the engine backend the console instance drives.

    An interactive framed client (``RAW_TTY``) gets a
    :class:`~amitools.vamos.remote.server.console.RemoteBackend` that makes the
    engine translate and run its editor; a piped framed client and a raw
    connection stay a byte passthrough.
    """
    if raw:
        return RawRemoteBackend(stream)
    return RemoteBackend(stream, caps=caps, medium_mode=medium)


# ---------------------------------------------------------------------------
# session start / finish (scheduler-driven)
# ---------------------------------------------------------------------------


class Session:
    """one live remote session: its channel, console and process.

    A session is *started* (handshake, console instance, process, ``WELCOME``)
    but not run: the caller adds ``sched_task`` to the shared scheduler and,
    once the task has terminated, *finishes* the session (send the exit code,
    free the console, close the connection).  Several sessions can be live at
    once on the one shared machine.
    """

    def __init__(self, channel, framed, kind, stream, instance, proc):
        self.channel = channel
        self.framed = framed
        self.kind = kind
        self.stream = stream
        self.instance = instance
        self.proc = proc
        self.exit_code = None
        self.finished = False
        # the per-session scheduler task set (set when the session is added to
        # the scheduler; see SessionTasks)
        self.tasks = None
        # keepalive bookkeeping: the time the last frame arrived from the client
        self.last_rx = time.monotonic()
        # when set, the session is torn down with ERROR + CLOSE instead of EXIT
        # (a refused or reaped session); see finish_session
        self.close_reason = None

    @property
    def sched_task(self):
        """the session's process scheduler task (resolved lazily)"""
        return self.proc.get_sched_task()

    def __repr__(self):
        return "Session(kind=%s framed=%s)" % (
            protocol.SESSION_KIND_NAMES.get(self.kind, self.kind),
            self.framed,
        )


def _make_waiter(scheduler):
    return ConsoleWaiter(scheduler) if scheduler is not None else None


def start_session(sock, runtime, config, scheduler=None, full=False):
    """detect framed vs raw on ``sock`` and start one session (do not run it).

    Returns the new :class:`Session`, or ``None`` when the connection was
    rejected (its channel is then already closed) or the runtime cannot hand
    out a console instance.  The caller runs ``session.sched_task`` on the
    shared scheduler and then calls :func:`finish_session`.

    ``scheduler`` (when given) enables the yielding console reads: the session's
    console waiter suspends the reading task instead of blocking the thread
    (see :class:`~amitools.vamos.remote.server.console.ConsoleWaiter`).

    ``full`` refuses the connection (``ERROR`` + ``CLOSE``) because the server
    is already at ``max_clients``: a framed client still gets a clean refusal,
    a raw client is simply dropped.
    """
    if getattr(runtime, "create_console_instance", None) is None:
        # the runtime cannot hand out a console; nothing can serve this session
        log_main.error("remote session: runtime cannot create a console instance")
        FrameChannel(sock, max_frame=config.max_frame).close()
        return None
    framed, prefix = protocol.detect_magic(sock, config.detect_timeout_ms)
    channel = FrameChannel(sock, max_frame=config.max_frame)
    if framed:
        return _start_framed(channel, runtime, config, scheduler, full)
    return _start_raw(channel, prefix, runtime, config, scheduler, full)


def _start_framed(channel, runtime, config, scheduler=None, full=False):
    """handshake and build a framed session (or reject); returns Session/None."""
    try:
        proto, caps, client, kind, cmdline = read_handshake(
            channel, config.detect_timeout_ms, config.auth_token
        )
    except ProtocolError as exc:
        _reject(channel, exc)
        return None
    except ConnectionClosed:
        channel.close()
        return None

    log_main.info(
        "remote session: client=%r proto=%d caps=0x%02x kind=%s",
        client,
        proto,
        caps,
        protocol.SESSION_KIND_NAMES.get(kind, kind),
    )

    if full:
        _reject(
            channel, ProtocolError(ERR_TOO_MANY_CLIENTS, "too many concurrent clients")
        )
        return None

    console_cfg = runtime.console_config
    raw = bool(console_cfg.raw_console)
    policy = console_policy(console_cfg)
    medium = bool(console_cfg.medium_mode) and not raw

    try:
        check_kind(kind, config.allow_shell, config.allow_proc)
    except ProtocolError as exc:
        _reject(channel, exc)
        return None

    # the session's own console instance, backed by its remote stream
    stream = RemoteConsoleStream(
        channel,
        caps=caps,
        policy=policy,
        break_handler=runtime.deliver_break,
        medium_mode=medium,
        waiter=_make_waiter(scheduler),
        max_frame=config.max_frame,
    )
    backend = _make_backend(stream, caps, medium, raw)
    instance = runtime.create_console_instance(backend)
    try:
        # the engine sends its first SET_MODE while the process is built (the
        # console unit is constructed on the first open), so WELCOME must
        # precede build_process
        channel.write_frame(
            MSG_WELCOME,
            protocol.pack_welcome(
                PROTO_VERSION,
                SERVER_CAPS,
                policy,
                SCREEN_MODE_COOKED,
                config.server_name,
            ),
        )
        proc = build_process(runtime, kind, cmdline, console_instance=instance)
    except ProtocolError as exc:
        runtime.free_console_instance(instance)
        _reject(channel, exc)
        return None
    except OSError as exc:
        log_main.info("remote session: connection lost: %s", exc)
        runtime.free_console_instance(instance)
        channel.close()
        return None
    return Session(channel, True, kind, stream, instance, proc)


def _start_raw(channel, prefix, runtime, config, scheduler=None, full=False):
    """build a raw (non-framed) session (or refuse); returns Session/None."""
    if full:
        log_main.info("remote session: raw connection refused: too many clients")
        channel.close()
        return None
    if not config.raw_fallback:
        log_main.info("remote session: raw connection refused")
        channel.close()
        return None
    kind = config.session
    try:
        check_kind(kind, config.allow_shell, config.allow_proc)
    except ProtocolError as exc:
        log_main.info("remote session: raw session denied: %s", exc)
        channel.close()
        return None

    log_main.info(
        "remote session: raw, kind=%s",
        protocol.SESSION_KIND_NAMES.get(kind, kind),
    )
    stream = RawConsoleStream(channel, prefix=prefix, waiter=_make_waiter(scheduler))
    backend = _make_backend(stream, 0, False, True)
    instance = runtime.create_console_instance(backend)
    try:
        proc = build_process(runtime, kind, "", console_instance=instance)
    except ProtocolError as exc:
        log_main.info("remote session: raw session denied: %s", exc)
        runtime.free_console_instance(instance)
        channel.close()
        return None
    return Session(channel, False, kind, stream, instance, proc)


def finish_session(session, runtime):
    """send the exit code, free the console and close the connection.

    The process is freed by the caller (the synchronous path through
    ``run_session_tasks``, the server loop after reaping the task).  The exit
    code is sent *before* freeing the console: freeing it shuts the console
    handler down, which closes the session stream and with it the channel.
    """
    if session.finished:
        return
    session.finished = True
    # flush anything the session queued (concurrent path): a process can run to
    # completion in one scheduler slice, so its last output may still be queued
    # when the session ends.  Drain it for a framed session (before the closing
    # frame) and for a raw one (which has no closing frame) alike.
    _drain_stream(session.stream)
    if session.framed:
        if session.close_reason is not None:
            _send_error_close(session.channel, session.close_reason)
        else:
            _send_exit(session.channel, session.exit_code)
    try:
        runtime.free_console_instance(session.instance)
    finally:
        session.channel.close()


def _send_error_close(channel, reason):
    """send ``ERROR`` + ``CLOSE`` for a session ended outside its process

    Used when the server refuses or reaps a session (``reason`` is a
    ``(code, message)`` pair) rather than letting its process exit.
    """
    code, msg = reason
    try:
        channel.write_frame(MSG_ERROR, protocol.pack_error(code, msg))
        channel.write_frame(MSG_CLOSE, protocol.pack_close(CLOSE_TIMEOUT))
    except OSError:
        pass


def _drain_stream(stream):
    """flush a stream's queued output before the session is torn down"""
    drain = getattr(stream, "drain_output", None)
    if drain is not None:
        try:
            drain()
        except OSError:
            pass


def add_session_task(session, runtime):
    """add the session's process task to the shared scheduler"""
    runtime.scheduler.add_task(session.sched_task)


def collect_session_exit(session):
    """read the terminated task's exit code into ``session.exit_code``.

    Mirrors ``run_task_list``: a task error or a task that never set an exit
    code maps to 255.
    """
    task = session.sched_task
    code = task.get_exit_code()
    error = task.get_error()
    if error is not None:
        log_main.error("remote session: task '%s' failed with %s", task.name, error)
        code = 255
    elif code is None:
        log_main.error("remote session: task '%s' did not terminate", task.name)
        code = 255
    session.exit_code = code
    return code


def serve_connection(sock, runtime, config):
    """detect framed vs raw on ``sock`` and serve one session to completion.

    The synchronous helper (used by the tests and single-session use): it runs
    the session's task to completion on the shared scheduler.  The server loop
    instead keeps several sessions live at once (see ``main.Server``).
    """
    session = start_session(sock, runtime, config)
    if session is None:
        return None
    try:
        session.exit_code = run_session_tasks(runtime, session.proc)
    finally:
        finish_session(session, runtime)
    log_main.info("remote session: done, exit code=%r", session.exit_code)
    return session.exit_code
