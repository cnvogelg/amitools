"""server session driver: handshake, process build, task lifecycle.

The session layer is exercised directly (socketpair for the handshake and the
framed/raw session end-to-end, fakes for the runtime so no real process is
built).
"""

import socket
import threading
import time
from types import SimpleNamespace

import pytest

from amitools.vamos.handler import (
    SCREEN_MODE_COOKED,
    SCREEN_MODE_MEDIUM,
    SCREEN_MODE_RAW,
)
from amitools.vamos.console.device import ConsoleUnit, ConsoleUnitOptions
from amitools.vamos.console.geometry import ConsoleGeometry
from amitools.vamos.mode.proc import ProcMode
from amitools.vamos.mode.shell import ShellMode
from amitools.vamos.remote import protocol
from amitools.vamos.remote.channel import FrameChannel
from amitools.vamos.remote.protocol import (
    CAP_EDITOR,
    CAP_RAW_TTY,
    ERR_BAD_MESSAGE,
    ERR_HANDSHAKE_TIMEOUT,
    ERR_PROTO_MISMATCH,
    ERR_SESSION_DENIED,
    MSG_CLOSE,
    MSG_ERROR,
    MSG_EXIT,
    MSG_HELLO,
    MSG_OUTPUT,
    MSG_SESSION,
    MSG_SET_MODE,
    MSG_WELCOME,
    POLICY_CTRL_SIGNALS,
    POLICY_MEDIUM_MODE,
    POLICY_RAW_CONSOLE,
    PROTO_VERSION,
    SESSION_PROC,
    SESSION_SHELL,
    ConnectionClosed,
    ProtocolError,
)
from amitools.vamos.remote.server import session
from amitools.vamos.remote.server.console import (
    RawConsoleStream,
    RawRemoteBackend,
    RemoteBackend,
    null_backend_factory,
)
from amitools.vamos.remote.server.main import (
    ServerConfig,
    build_runtime,
    make_listen_socket,
    serve,
)
from amitools.vamos.remote.server.session import (
    build_process,
    check_kind,
    console_policy,
    make_proc_cfg,
    read_handshake,
    run_session_tasks,
    serve_connection,
)


@pytest.fixture
def pair():
    a, b = socket.socketpair()
    yield a, b
    a.close()
    b.close()


# ---------------------------------------------------------------------------
# fakes
# ---------------------------------------------------------------------------


def _dos_cfg(raw_console=False, ctrl_signals=True, medium_mode=True):
    return SimpleNamespace(
        raw_console=raw_console,
        ctrl_signals=ctrl_signals,
        medium_mode=medium_mode,
    )


def _base_cfg():
    cmd = SimpleNamespace(
        args=[],
        shell=False,
        shell_bin="L:shell-seg",
        shell_from="S:Vamos-Startup",
        shell_exit=False,
        pure_ami_path=False,
        raw_arg=False,
        mode="proc",
    )
    return SimpleNamespace(command=cmd, stack=8, vars=[])


class _FakeProcArgs:
    """stand-in for ``ProcArgs``: paths pass through, cmd lines are joined."""

    def __init__(self):
        self.calls = []

    def make_bin_path(self, cmd_cfg, path):
        self.calls.append(path)
        return path

    def make_shell_cmd_line(self, cmd_cfg):
        args = getattr(cmd_cfg, "args", [])
        if not args:
            return None
        return " ".join(args) + "\n"

    def make_cmd_args(self, cmd_cfg):
        self.calls.append(list(cmd_cfg.args))
        if not cmd_cfg.args:
            return None
        return cmd_cfg.args[0], " ".join(cmd_cfg.args[1:])


class _FakePathMgr:
    def get_cwd(self):
        return "work:"


def _fake_runtime():
    return SimpleNamespace(
        proc_cfg=_base_cfg(),
        scheduler=object(),
        default_runtime=object(),
        proc_args=_FakeProcArgs(),
        mode_ctx=SimpleNamespace(
            exec_ctx=object(),
            dos_ctx=SimpleNamespace(
                path_mgr=_FakePathMgr(), dos_lib=None, process=None
            ),
        ),
    )


class _FakeProc:
    def __init__(self, binary, arg_str, stack_size, cwd, kind):
        self.ok = True
        self.binary = binary
        self.arg_str = arg_str
        self.stack_size = stack_size
        self.cwd = cwd
        self.kind = kind


def _patch_make_process(monkeypatch, store):
    def make_process(
        self, dos_ctx, binary, arg_str, stack_size, cwd, console_instance=None
    ):
        proc = _FakeProc(binary, arg_str, stack_size, cwd, self.name)
        proc.console_instance = console_instance
        store.append(proc)
        return proc

    monkeypatch.setattr(ProcMode, "make_process", make_process)
    monkeypatch.setattr(ShellMode, "make_process", make_process)


class _FakeTask:
    def __init__(self, name):
        self.name = name


class _FakeScheduler:
    def __init__(self):
        self.ready_tasks = []
        self.waiting_tasks = []
        self.cur_task = None
        self.removed = []

    def rem_task(self, task):
        self.removed.append(task)


class _FakeSchedProc:
    """a process whose scheduler task is a known fake"""

    def __init__(self, task=None):
        self._task = task if task is not None else _FakeTask("main")

    def get_sched_task(self):
        return self._task


def _fake_proc():
    """a stand-in process for a monkeypatched ``build_process``"""
    return _FakeSchedProc()


# ---------------------------------------------------------------------------
# console policy
# ---------------------------------------------------------------------------


def remote_session_console_policy_default_test():
    policy = console_policy(_dos_cfg())
    assert policy & POLICY_CTRL_SIGNALS
    assert policy & POLICY_MEDIUM_MODE
    assert not policy & POLICY_RAW_CONSOLE


def remote_session_console_policy_raw_test():
    # raw console wins: no editor, no break interception
    policy = console_policy(_dos_cfg(raw_console=True))
    assert policy & POLICY_RAW_CONSOLE
    assert not policy & POLICY_CTRL_SIGNALS
    assert not policy & POLICY_MEDIUM_MODE


def remote_session_console_policy_no_medium_test():
    policy = console_policy(_dos_cfg(medium_mode=False))
    assert policy & POLICY_CTRL_SIGNALS
    assert not policy & POLICY_MEDIUM_MODE


def remote_session_console_policy_no_ctrl_test():
    policy = console_policy(_dos_cfg(ctrl_signals=False))
    assert not policy & POLICY_CTRL_SIGNALS
    assert policy & POLICY_MEDIUM_MODE


# ---------------------------------------------------------------------------
# per-session process config
# ---------------------------------------------------------------------------


def remote_session_make_proc_cfg_shell_test():
    cfg = make_proc_cfg(_base_cfg(), SESSION_SHELL, "")
    assert cfg.command.shell is True
    assert cfg.command.shell_exit is False
    assert cfg.command.args == []
    assert cfg.command.raw_arg is False
    assert cfg.command.shell_bin == "L:shell-seg"
    # the rest of the process config is carried over
    assert cfg.stack == 8


def remote_session_make_proc_cfg_shell_cmd_test():
    # a shell takes the client's command line as its raw first input
    cfg = make_proc_cfg(_base_cfg(), SESSION_SHELL, "dir work:")
    assert cfg.command.args == ["dir work:"]
    assert cfg.command.raw_arg is True
    assert cfg.command.shell is True


def remote_session_make_proc_cfg_proc_test():
    # a proc run gets a single raw, already-Amiga argument
    cfg = make_proc_cfg(_base_cfg(), SESSION_PROC, "C:echo hi")
    assert cfg.command.args == ["C:echo hi"]
    assert cfg.command.raw_arg is True
    assert cfg.command.pure_ami_path is True
    assert cfg.command.shell is False
    assert cfg.command.mode == "proc"


def remote_session_make_proc_cfg_proc_empty_test():
    cfg = make_proc_cfg(_base_cfg(), SESSION_PROC, "")
    assert cfg.command.args == []


# ---------------------------------------------------------------------------
# session kind gate
# ---------------------------------------------------------------------------


def remote_session_check_kind_test():
    check_kind(SESSION_SHELL, True, True)
    check_kind(SESSION_PROC, True, True)
    with pytest.raises(ProtocolError) as e:
        check_kind(SESSION_SHELL, False, True)
    assert e.value.code == ERR_SESSION_DENIED
    with pytest.raises(ProtocolError) as e:
        check_kind(SESSION_PROC, True, False)
    assert e.value.code == ERR_SESSION_DENIED


# ---------------------------------------------------------------------------
# handshake
# ---------------------------------------------------------------------------


def remote_session_read_handshake_test(pair):
    srv, cli = pair
    c = FrameChannel(srv)
    cc = FrameChannel(cli)
    cc.write_frame(MSG_HELLO, protocol.pack_hello(PROTO_VERSION, CAP_EDITOR, "cli"))
    cc.write_frame(MSG_SESSION, protocol.pack_session(SESSION_SHELL, "dir"))
    result = read_handshake(c, 500)
    assert result == (PROTO_VERSION, CAP_EDITOR, "cli", SESSION_SHELL, "dir")
    # the temporary timeout is cleared again
    assert c.sock.gettimeout() is None


def remote_session_read_handshake_bad_first_test(pair):
    srv, cli = pair
    c = FrameChannel(srv)
    FrameChannel(cli).write_frame(MSG_SESSION, protocol.pack_session(SESSION_SHELL))
    with pytest.raises(ProtocolError) as e:
        read_handshake(c, 500)
    assert e.value.code == ERR_BAD_MESSAGE


def remote_session_read_handshake_proto_mismatch_test(pair):
    srv, cli = pair
    c = FrameChannel(srv)
    FrameChannel(cli).write_frame(
        MSG_HELLO, protocol.pack_hello(PROTO_VERSION + 1, 0, "x")
    )
    with pytest.raises(ProtocolError) as e:
        read_handshake(c, 500)
    assert e.value.code == ERR_PROTO_MISMATCH


def remote_session_read_handshake_bad_session_test(pair):
    srv, cli = pair
    c = FrameChannel(srv)
    cc = FrameChannel(cli)
    cc.write_frame(MSG_HELLO, protocol.pack_hello(PROTO_VERSION, 0, "x"))
    cc.write_frame(MSG_HELLO, protocol.pack_hello(PROTO_VERSION, 0, "x"))
    with pytest.raises(ProtocolError) as e:
        read_handshake(c, 500)
    assert e.value.code == ERR_BAD_MESSAGE


def remote_session_read_handshake_timeout_test(pair):
    srv, _cli = pair
    c = FrameChannel(srv)
    with pytest.raises(ProtocolError) as e:
        read_handshake(c, 50)
    assert e.value.code == ERR_HANDSHAKE_TIMEOUT


def remote_session_read_handshake_closed_test(pair):
    srv, cli = pair
    c = FrameChannel(srv)
    cli.close()
    with pytest.raises(ConnectionClosed):
        read_handshake(c, 500)


def remote_session_reject_test(pair):
    srv, cli = pair
    c = FrameChannel(srv)
    cc = FrameChannel(cli)
    session._reject(c, ProtocolError(ERR_SESSION_DENIED, "nope"))
    frame = cc.read_frame()
    assert frame.type == MSG_ERROR
    assert protocol.unpack_error(frame.payload) == (ERR_SESSION_DENIED, "nope")
    frame = cc.read_frame()
    assert frame.type == MSG_CLOSE
    assert c.closed is True


# ---------------------------------------------------------------------------
# the session backend
# ---------------------------------------------------------------------------


def remote_session_make_backend_framed_test(pair):
    srv, _cli = pair
    stream = session.RemoteConsoleStream(
        FrameChannel(srv), caps=CAP_EDITOR | CAP_RAW_TTY
    )
    backend = session._make_backend(stream, CAP_EDITOR | CAP_RAW_TTY, True, False)
    assert isinstance(backend, RemoteBackend)
    assert backend.stream is stream
    assert backend.is_tty_in() is True


def remote_session_make_backend_raw_test(pair):
    srv, _cli = pair
    stream = RawConsoleStream(FrameChannel(srv))
    backend = session._make_backend(stream, 0, False, True)
    assert isinstance(backend, RawRemoteBackend)
    assert backend.is_door() is True


# ---------------------------------------------------------------------------
# task lifecycle (Phase 1: sequential)
# ---------------------------------------------------------------------------


def remote_session_run_tasks_test():
    sched = _FakeScheduler()
    rt = SimpleNamespace(scheduler=sched, run_session=lambda tasks: [7])
    assert run_session_tasks(rt, _FakeSchedProc()) == 7


def remote_session_run_tasks_empty_test():
    sched = _FakeScheduler()
    rt = SimpleNamespace(scheduler=sched, run_session=lambda tasks: [])
    assert run_session_tasks(rt, _FakeSchedProc()) == 255


def remote_session_run_tasks_purges_test():
    sched = _FakeScheduler()
    before = _FakeTask("before")
    sched.ready_tasks = [before]
    leftover = _FakeTask("child")

    def run_session(task_list):
        # a background task started during the session is new since before
        sched.ready_tasks.append(leftover)
        return [0]

    rt = SimpleNamespace(scheduler=sched, run_session=run_session)
    assert run_session_tasks(rt, _FakeSchedProc()) == 0
    assert sched.removed == [leftover]


# ---------------------------------------------------------------------------
# process build
# ---------------------------------------------------------------------------


def remote_session_build_process_shell_test(monkeypatch):
    store = []
    _patch_make_process(monkeypatch, store)
    proc = build_process(_fake_runtime(), SESSION_SHELL, "dir")
    assert proc.kind == "shell"
    assert proc.binary == "L:shell-seg"
    assert proc.arg_str == "dir\n"
    assert proc.cwd == "work:"
    assert proc.stack_size == 8 * 1024


def remote_session_build_process_shell_empty_test(monkeypatch):
    store = []
    _patch_make_process(monkeypatch, store)
    proc = build_process(_fake_runtime(), SESSION_SHELL, "")
    assert proc.kind == "shell"
    assert proc.arg_str == ""


def remote_session_build_process_proc_test(monkeypatch):
    store = []
    _patch_make_process(monkeypatch, store)
    proc = build_process(_fake_runtime(), SESSION_PROC, "C:echo hi")
    assert proc.kind == "proc"
    assert proc.binary == "C:echo hi"
    assert proc.cwd == "work:"


def remote_session_build_process_console_instance_test(monkeypatch):
    # the session's console instance is handed to the process
    store = []
    _patch_make_process(monkeypatch, store)
    console = object()
    build_process(_fake_runtime(), SESSION_SHELL, "", console_instance=console)
    assert store[0].console_instance is console


def remote_session_build_process_proc_empty_test(monkeypatch):
    store = []
    _patch_make_process(monkeypatch, store)
    # a proc run without a command cannot be built
    with pytest.raises(ProtocolError) as e:
        build_process(_fake_runtime(), SESSION_PROC, "")
    assert e.value.code == ERR_SESSION_DENIED


def remote_session_build_process_unknown_kind_test(monkeypatch):
    store = []
    _patch_make_process(monkeypatch, store)
    with pytest.raises(ProtocolError) as e:
        build_process(_fake_runtime(), 99, "")
    assert e.value.code == ERR_SESSION_DENIED


# ---------------------------------------------------------------------------
# framed / raw sessions end-to-end
# ---------------------------------------------------------------------------


class _FakeConsoleInstance:
    """stand-in for a per-session console ``HandlerInstance``."""

    def __init__(self, backend):
        self.backend = backend
        self.stream = backend.stream
        self.freed = False


def _session_runtime(exit_code=0, out=b""):
    sched = _FakeScheduler()
    breaks = []
    instances = []

    def create_console_instance(backend, owner=None):
        # the session's own console: backed by the session's backend
        instance = _FakeConsoleInstance(backend)
        instances.append(instance)
        return instance

    def free_console_instance(instance):
        instance.freed = True

    def run_session(task_list):
        if out:
            instances[-1].stream.write(out)
        return [exit_code]

    rt = SimpleNamespace(
        dos_cfg=_dos_cfg(),
        proc_cfg=_base_cfg(),
        scheduler=sched,
        deliver_break=breaks.append,
        run_session=run_session,
        create_console_instance=create_console_instance,
        free_console_instance=free_console_instance,
    )
    return rt, instances, breaks


def remote_session_serve_framed_test(monkeypatch, pair):
    srv, cli = pair
    rt, instances, _breaks = _session_runtime(exit_code=3, out=b"hi")
    monkeypatch.setattr(session, "build_process", lambda *a, **k: _fake_proc())
    config = ServerConfig(server_name="test-srv")

    cc = FrameChannel(cli)
    cc.send_magic()
    cc.write_frame(
        MSG_HELLO, protocol.pack_hello(PROTO_VERSION, CAP_EDITOR | CAP_RAW_TTY, "cli")
    )
    cc.write_frame(MSG_SESSION, protocol.pack_session(SESSION_SHELL, "dir"))

    assert serve_connection(srv, rt, config) == 3
    # the session had its own console, now freed
    assert len(instances) == 1
    assert instances[0].freed is True
    # an interactive client is driven by the engine's RemoteBackend
    assert isinstance(instances[0].backend, RemoteBackend)

    frame = cc.read_frame()
    assert frame.type == MSG_WELCOME
    proto, caps, policy, mode, server = protocol.unpack_welcome(frame.payload)
    assert proto == PROTO_VERSION
    assert server == "test-srv"
    assert mode == SCREEN_MODE_COOKED
    assert policy & POLICY_CTRL_SIGNALS
    assert policy & POLICY_MEDIUM_MODE

    frame = cc.read_frame()
    assert frame.type == MSG_OUTPUT
    assert frame.payload == b"hi"

    frame = cc.read_frame()
    assert frame.type == MSG_EXIT
    assert protocol.unpack_exit(frame.payload) == 3


def remote_session_serve_framed_welcome_before_set_mode_test(monkeypatch, pair):
    # the engine sends SET_MODE while the process is built; WELCOME must come
    # first so the client's handshake sees it before any console traffic
    srv, cli = pair
    rt, instances, _breaks = _session_runtime()

    def build(runtime, kind, cmdline, console_instance=None):
        # simulate the engine constructing its unit and sending SET_MODE
        console_instance.stream.set_mode(SCREEN_MODE_RAW)
        return _fake_proc()

    monkeypatch.setattr(session, "build_process", build)
    config = ServerConfig()

    cc = FrameChannel(cli)
    cc.send_magic()
    cc.write_frame(
        MSG_HELLO, protocol.pack_hello(PROTO_VERSION, CAP_EDITOR | CAP_RAW_TTY, "cli")
    )
    cc.write_frame(MSG_SESSION, protocol.pack_session(SESSION_SHELL, ""))

    assert serve_connection(srv, rt, config) == 0
    assert cc.read_frame().type == MSG_WELCOME
    assert cc.read_frame().type == MSG_SET_MODE
    assert cc.read_frame().type == MSG_EXIT


def remote_session_serve_framed_denied_test(monkeypatch, pair):
    srv, cli = pair
    rt, _instances, _breaks = _session_runtime()
    monkeypatch.setattr(session, "build_process", lambda *a, **k: _fake_proc())
    config = ServerConfig(allow_shell=False)

    cc = FrameChannel(cli)
    cc.send_magic()
    cc.write_frame(MSG_HELLO, protocol.pack_hello(PROTO_VERSION, 0, "cli"))
    cc.write_frame(MSG_SESSION, protocol.pack_session(SESSION_SHELL, ""))

    assert serve_connection(srv, rt, config) is None
    frame = cc.read_frame()
    assert frame.type == MSG_ERROR
    code, _msg = protocol.unpack_error(frame.payload)
    assert code == ERR_SESSION_DENIED
    frame = cc.read_frame()
    assert frame.type == MSG_CLOSE


def remote_session_serve_framed_raw_policy_test(monkeypatch, pair):
    srv, cli = pair
    rt, _instances, _breaks = _session_runtime()
    rt.dos_cfg = _dos_cfg(raw_console=True)
    monkeypatch.setattr(session, "build_process", lambda *a, **k: _fake_proc())
    config = ServerConfig()

    cc = FrameChannel(cli)
    cc.send_magic()
    cc.write_frame(MSG_HELLO, protocol.pack_hello(PROTO_VERSION, 0, "cli"))
    cc.write_frame(MSG_SESSION, protocol.pack_session(SESSION_SHELL, ""))

    assert serve_connection(srv, rt, config) == 0
    frame = cc.read_frame()
    assert frame.type == MSG_WELCOME
    _proto, _caps, policy, _mode, _server = protocol.unpack_welcome(frame.payload)
    assert policy & POLICY_RAW_CONSOLE
    assert not policy & POLICY_CTRL_SIGNALS
    assert not policy & POLICY_MEDIUM_MODE


def remote_session_serve_raw_test(monkeypatch, pair):
    srv, cli = pair
    seen = []
    sched = _FakeScheduler()
    instances = []

    def create_console_instance(backend, owner=None):
        instances.append(backend)
        return backend

    def run_session(task_list):
        # the bytes read while detecting the connection are replayed
        seen.append(instances[-1].read1(64))
        instances[-1].write(b"out")
        return [0]

    rt = SimpleNamespace(
        dos_cfg=_dos_cfg(),
        scheduler=sched,
        deliver_break=lambda mask: None,
        run_session=run_session,
        create_console_instance=create_console_instance,
        free_console_instance=lambda instance: None,
    )
    monkeypatch.setattr(session, "build_process", lambda *a, **k: _fake_proc())
    config = ServerConfig(detect_timeout_ms=50)

    cli.sendall(b"hellora")
    assert serve_connection(srv, rt, config) == 0
    assert seen == [b"hellora"]
    assert cli.recv(3) == b"out"


def remote_session_serve_raw_disabled_test(pair):
    srv, cli = pair
    rt, _instances, _breaks = _session_runtime()
    config = ServerConfig(detect_timeout_ms=50, raw_fallback=False)
    cli.sendall(b"nope")
    assert serve_connection(srv, rt, config) is None


def remote_session_serve_no_console_test(pair):
    srv, cli = pair
    # a runtime that cannot hand out a console cannot serve a session
    rt = SimpleNamespace()
    config = ServerConfig(detect_timeout_ms=50)
    cli.sendall(b"x")
    assert serve_connection(srv, rt, config) is None


# ---------------------------------------------------------------------------
# server config and accept loop
# ---------------------------------------------------------------------------


def remote_session_server_config_name_test():
    # the server name defaults to the host name
    assert ServerConfig().server_name
    assert ServerConfig(server_name="mine").server_name == "mine"


def remote_session_make_listen_socket_test():
    config = ServerConfig(host="127.0.0.1", port=0)
    sock = make_listen_socket(config)
    try:
        host, port = sock.getsockname()
        assert host == "127.0.0.1"
        assert port > 0
    finally:
        sock.close()


def remote_session_build_runtime_test():
    rt = build_runtime(SimpleNamespace())
    # the default console never touches the host tty
    backend = rt.console_backend_factory(None)
    assert backend.__class__.__name__ == "DumbBackend"
    assert null_backend_factory(None).__class__.__name__ == "DumbBackend"


def remote_session_serve_one_shot_test(monkeypatch):
    log = []
    rt, _instances, _breaks = _session_runtime()

    def build(runtime, kind, cmdline, console_instance=None):
        log.append("build")
        return _fake_proc()

    monkeypatch.setattr(session, "build_process", build)
    monkeypatch.setattr(session, "run_session_tasks", lambda rt, proc: 0)
    config = ServerConfig(host="127.0.0.1", port=0, one_shot=True)
    ready = {}

    def on_ready(sock):
        ready["addr"] = sock.getsockname()

    thread = threading.Thread(
        target=serve, args=(rt, config), kwargs={"on_ready": on_ready}
    )
    thread.start()
    try:
        for _ in range(500):
            if "addr" in ready:
                break
            time.sleep(0.01)
        assert "addr" in ready
        host, port = ready["addr"]
        conn = socket.create_connection((host, port))
        try:
            conn.sendall(b"x")
            thread.join(timeout=5)
        finally:
            conn.close()
        assert thread.is_alive() is False
        assert log == ["build"]
    finally:
        thread.join(timeout=5)


# ---------------------------------------------------------------------------
# the remote backend drives the engine (end to end over a socketpair)
# ---------------------------------------------------------------------------


def remote_session_backend_engine_translates_test(pair):
    # the session backend is what the engine translates through: an interactive
    # client gets host ANSI, a piped one the raw Amiga bytes
    srv, cli = pair
    stream = session.RemoteConsoleStream(
        FrameChannel(srv), caps=CAP_EDITOR | CAP_RAW_TTY
    )
    backend = session._make_backend(stream, CAP_EDITOR | CAP_RAW_TTY, True, False)
    unit = ConsoleUnit(
        backend,
        ConsoleUnitOptions(
            medium_mode=True,
            ctrl_signals=False,
            geometry=ConsoleGeometry(None),
        ),
    )
    assert unit.write(b"\x9b1;1H") == 5
    frame = FrameChannel(cli).read_frame()
    assert frame.type == MSG_OUTPUT
    assert frame.payload == b"\x1b[1;1H"


def remote_session_raw_backend_passthrough_test(pair):
    srv, cli = pair
    stream = RawConsoleStream(FrameChannel(srv))
    backend = session._make_backend(stream, 0, False, True)
    assert backend.set_mode(SCREEN_MODE_RAW) is True
    assert backend.set_mode(SCREEN_MODE_MEDIUM) is False
