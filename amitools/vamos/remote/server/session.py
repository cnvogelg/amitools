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
the session's console, and the session's tasks are run to completion before the
instance is freed.

The process is built by reusing the existing mode classes
(:class:`~amitools.vamos.mode.ShellMode` /
:class:`~amitools.vamos.mode.ProcMode`): the server only supplies a per-session
``proc_cfg`` (the client's command line) and the shared
:class:`~amitools.vamos.mode.ModeContext` pieces.
"""

import socket
from types import SimpleNamespace

from amitools.vamos.log import log_main
from amitools.vamos.mode import ModeContext, ProcMode, ShellMode

from amitools.vamos.remote import protocol
from amitools.vamos.remote.channel import FrameChannel
from amitools.vamos.remote.protocol import (
    CLOSE_ERROR,
    ERR_BAD_MESSAGE,
    ERR_HANDSHAKE_TIMEOUT,
    ERR_PROTO_MISMATCH,
    ERR_SESSION_DENIED,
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
    RawConsoleStream,
    RawRemoteBackend,
    RemoteBackend,
    RemoteConsoleStream,
)

# what the server itself supports (advertised in WELCOME.caps)
SERVER_CAPS = 0


def console_policy(dos_cfg):
    """map the DOS console config to the WELCOME ``policy`` bits.

    ``raw_console`` serves a raw byte stream (no editor, no breaks); otherwise
    ``ctrl_signals`` and ``medium_mode`` describe the editor experience.
    """
    raw = bool(dos_cfg.raw_console)
    policy = 0
    if raw:
        policy |= POLICY_RAW_CONSOLE
    if bool(dos_cfg.ctrl_signals) and not raw:
        policy |= POLICY_CTRL_SIGNALS
    if bool(dos_cfg.medium_mode) and not raw:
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


def read_handshake(channel, detect_timeout_ms):
    """read ``HELLO`` + ``SESSION``; return ``(proto, caps, client, kind, cmd)``.

    Raises :class:`~amitools.vamos.remote.protocol.ProtocolError` with the
    matching wire code on a bad/absent handshake.
    """
    timeout = max(0.0, detect_timeout_ms / 1000.0)
    try:
        frame = _read_timed(channel, timeout)
    except (socket.timeout, TimeoutError) as exc:
        raise ProtocolError(
            ERR_HANDSHAKE_TIMEOUT, "no HELLO after MAGIC"
        ) from exc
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
    try:
        frame = _read_timed(channel, timeout)
    except (socket.timeout, TimeoutError) as exc:
        raise ProtocolError(
            ERR_HANDSHAKE_TIMEOUT, "no SESSION after HELLO"
        ) from exc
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


def _snapshot_tasks(scheduler):
    tasks = set(scheduler.ready_tasks)
    tasks.update(scheduler.waiting_tasks)
    if scheduler.cur_task is not None:
        tasks.add(scheduler.cur_task)
    return tasks


def _purge_tasks(scheduler, before):
    """stop and remove every task the session left behind (e.g. a Run child).

    ``run_task_list`` frees the session's main task; any background task it
    started stays in the scheduler.  Phase 1 is sequential, so any task that is
    new since ``before`` belongs to the finished session.
    """
    for task in _snapshot_tasks(scheduler):
        if task in before:
            continue
        log_main.info("remote session: removing leftover task '%s'", task.name)
        try:
            scheduler.rem_task(task)
        except Exception as exc:  # never let cleanup mask the session result
            log_main.warning("remote session: removing task failed: %s", exc)


def run_session_tasks(runtime, proc):
    """run one session's process to completion; return its exit code."""
    scheduler = runtime.scheduler
    before = _snapshot_tasks(scheduler)
    try:
        exit_codes = runtime.run_session([proc])
    finally:
        _purge_tasks(scheduler, before)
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


def serve_framed(channel, runtime, config):
    """serve one framed connection; return the session exit code or None."""
    try:
        proto, caps, client, kind, cmdline = read_handshake(
            channel, config.detect_timeout_ms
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

    dos_cfg = runtime.dos_cfg
    raw = bool(dos_cfg.raw_console)
    policy = console_policy(dos_cfg)
    medium = bool(dos_cfg.medium_mode) and not raw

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
    try:
        exit_code = run_session_tasks(runtime, proc)
    finally:
        # freeing the console shuts the handler down and closes the stream
        runtime.free_console_instance(instance)
    _send_exit(channel, exit_code)
    channel.close()
    log_main.info("remote session: done, exit code=%r", exit_code)
    return exit_code


def serve_raw(channel, prefix, runtime, config):
    """serve one raw connection; return the session exit code or None."""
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
    stream = RawConsoleStream(channel, prefix=prefix)
    backend = _make_backend(stream, 0, False, True)
    instance = runtime.create_console_instance(backend)
    try:
        proc = build_process(runtime, kind, "", console_instance=instance)
    except ProtocolError as exc:
        log_main.info("remote session: raw session denied: %s", exc)
        runtime.free_console_instance(instance)
        channel.close()
        return None
    try:
        exit_code = run_session_tasks(runtime, proc)
    finally:
        runtime.free_console_instance(instance)
    stream.close()
    return exit_code


def serve_connection(sock, runtime, config):
    """detect framed vs raw on ``sock`` and serve one session."""
    if getattr(runtime, "create_console_instance", None) is None:
        # the runtime cannot hand out a console; nothing can serve this session
        log_main.error("remote session: runtime cannot create a console instance")
        FrameChannel(sock, max_frame=config.max_frame).close()
        return None
    framed, prefix = protocol.detect_magic(sock, config.detect_timeout_ms)
    channel = FrameChannel(sock, max_frame=config.max_frame)
    if framed:
        return serve_framed(channel, runtime, config)
    return serve_raw(channel, prefix, runtime, config)
