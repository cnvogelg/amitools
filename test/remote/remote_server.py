"""Live end-to-end tests for the vamos remote-console server.

These boot a real ``vamosd`` (:func:`serve` over a real
:class:`~amitools.vamos.runtime.VamosRuntime`) on an ephemeral port in a
background thread and drive it with real protocol clients, so the whole path is
exercised: config -> runtime -> shared scheduler -> per-session console -> wire
protocol.

The shell tests need an AmigaOS ``Shell-Seg`` under ``test/shell-seg`` (see its
README); they skip when it is missing, like the other shell-seg tests.  The
``--proc`` tests use the ``*.py`` command fixtures under ``test/command`` and
need no cross compiler.
"""

import os
import signal
import socket
import subprocess
import sys
import threading
import time

import pytest

from amitools.vamos.cmdcore.version import get_amitools_version
from amitools.vamos.cfg import VamosServerParser
from amitools.vamos.remote import protocol
from amitools.vamos.remote.channel import FrameChannel
from amitools.vamos.remote.server.main import (
    build_runtime,
    config_from_parser,
    serve,
)

# the shell fixture (test/shell-seg, see shell_seg.py); the shell tests skip
# when it is absent
SHELL_SEG_DIR = "shell-seg"
SHELL_SEG_NAME = "Shell-Seg-46.10"
SHELL_SEG_BIN = "seg:" + SHELL_SEG_NAME
# the return code the 46.10 shell reports for its own "endcli"
SHELL_SEG_RETCODE = 212
# the first shell's prompt; a later session gets its own process number, so the
# concurrency test matches the process-number-agnostic suffix instead
SHELL_PROMPT = "\x0f1.SYS:> "
SHELL_PROMPT_SUFFIX = ".SYS:> "

# the sample ``*.py`` commands (test/command/), resolved from this file so the
# tests work regardless of the pytest working directory
COMMAND_DIR = os.path.normpath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, "command")
)
# the test/ directory (where test.vamosrc lives); resolved from this file
TEST_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

TIMEOUT = 10.0


def _shell_seg_path():
    return os.path.join(SHELL_SEG_DIR, SHELL_SEG_NAME)


def _require_shell_seg():
    if not os.path.exists(_shell_seg_path()):
        pytest.skip("shell seg not found: " + _shell_seg_path())


def _recv_until(sock, predicate, timeout=TIMEOUT):
    """read a raw socket until ``predicate(data)`` or ``timeout``"""
    data = bytearray()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        sock.settimeout(max(0.05, deadline - time.monotonic()))
        try:
            chunk = sock.recv(4096)
        except (socket.timeout, TimeoutError):
            break
        if not chunk:
            break
        data += chunk
        if predicate(bytes(data)):
            break
    return bytes(data)


# ---------------------------------------------------------------------------
# a minimal framed client (the wire side of the server)
# ---------------------------------------------------------------------------


class _Client:
    """one framed session: handshake, output, input, exit code."""

    def __init__(
        self,
        port,
        kind,
        cmdline="",
        caps=0,
        name="test-client",
        auth_token="",
        tls_context=None,
    ):
        sock = socket.create_connection(("127.0.0.1", port), timeout=TIMEOUT)
        if tls_context is not None:
            sock = tls_context.wrap_socket(sock, server_hostname="localhost")
        self.sock = sock
        self.channel = FrameChannel(self.sock)
        self.out = bytearray()
        self.exit_code = None
        self.error = None
        self.closed = False
        self.channel.send_magic()
        self.channel.write_frame(
            protocol.MSG_HELLO,
            protocol.pack_hello(protocol.PROTO_VERSION, caps, name),
        )
        if auth_token:
            self.channel.write_frame(protocol.MSG_AUTH, protocol.pack_auth(auth_token))
        self.channel.write_frame(
            protocol.MSG_SESSION, protocol.pack_session(kind, cmdline)
        )

    # --- framing ---

    def _read_frame(self, timeout):
        self.sock.settimeout(timeout)
        try:
            return self.channel.read_frame()
        except (socket.timeout, TimeoutError):
            return None

    def _handle(self, frame):
        if frame.type == protocol.MSG_OUTPUT:
            self.out += frame.payload
        elif frame.type == protocol.MSG_PING:
            self.channel.write_frame(
                protocol.MSG_PONG,
                protocol.pack_pong(protocol.unpack_ping(frame.payload)),
            )
        elif frame.type == protocol.MSG_EXIT:
            self.exit_code = protocol.unpack_exit(frame.payload)
            self.closed = True
        elif frame.type == protocol.MSG_CLOSE:
            self.closed = True
        elif frame.type == protocol.MSG_ERROR:
            self.error = protocol.unpack_error(frame.payload)
            self.closed = True
        # SET_MODE / PONG are informational and ignored here

    def handshake(self):
        """read until WELCOME; return the decoded welcome tuple"""
        deadline = time.monotonic() + TIMEOUT
        while not self.closed and time.monotonic() < deadline:
            frame = self._read_frame(max(0.05, deadline - time.monotonic()))
            if frame is None:
                continue
            if frame.type == protocol.MSG_WELCOME:
                return protocol.unpack_welcome(frame.payload)
            self._handle(frame)
        raise AssertionError("no WELCOME (error=%r)" % (self.error,))

    # --- output / input ---

    def text(self):
        return bytes(self.out).decode("latin-1")

    def count_output(self, text):
        return self.text().count(text)

    def wait_output_count(self, text, count=1, timeout=TIMEOUT):
        deadline = time.monotonic() + timeout
        while self.count_output(text) < count:
            if self.closed or time.monotonic() >= deadline:
                break
            frame = self._read_frame(max(0.05, deadline - time.monotonic()))
            if frame is not None:
                self._handle(frame)
        return self.count_output(text) >= count

    def wait_output(self, text, timeout=TIMEOUT):
        return self.wait_output_count(text, 1, timeout)

    def wait_exit(self, timeout=TIMEOUT):
        deadline = time.monotonic() + timeout
        while not self.closed and time.monotonic() < deadline:
            frame = self._read_frame(max(0.05, deadline - time.monotonic()))
            if frame is not None:
                self._handle(frame)
        return self.exit_code

    def wait_closed(self, timeout=TIMEOUT):
        """read until the server closed the session (EXIT, ERROR or CLOSE)"""
        deadline = time.monotonic() + timeout
        while not self.closed and time.monotonic() < deadline:
            frame = self._read_frame(max(0.05, deadline - time.monotonic()))
            if frame is not None:
                self._handle(frame)
        return self.closed

    def send(self, data):
        self.channel.write_payload(protocol.MSG_INPUT, data)

    def close(self):
        self.channel.close()


# ---------------------------------------------------------------------------
# the live server
# ---------------------------------------------------------------------------


class _Server:
    def __init__(self, port, stop):
        self.port = port
        self._stop = stop

    def client(
        self,
        kind,
        cmdline="",
        caps=0,
        name="test-client",
        auth_token="",
        tls_context=None,
    ):
        return _Client(self.port, kind, cmdline, caps, name, auth_token, tls_context)

    def stop(self):
        self._stop()


def _boot_server(vrun, extra_args=()):
    """boot a real ``vamosd`` on an ephemeral port in a background thread.

    The runtime is built and driven on the server thread (the scheduler's
    greenlets are thread-affine); the tests only talk the wire protocol.
    """
    args = list(vrun.vamos_args)
    args += ["-Vcmd:" + COMMAND_DIR, "-Vseg:" + SHELL_SEG_DIR]
    if os.path.exists(_shell_seg_path()):
        args += ["--shell-bin", SHELL_SEG_BIN]
    args += list(extra_args)
    ready = {}
    errors = []

    def run_server():
        try:
            parser = VamosServerParser()
            if not parser.parse(None, args=args):
                errors.append("server config parse failed")
                return
            config = config_from_parser(parser)
            config.host = "127.0.0.1"
            config.port = 0
            runtime = build_runtime(parser)
            if not runtime.setup():
                errors.append("server runtime setup failed")
                return
            try:
                serve(runtime, config, on_ready=lambda sock: ready.update(sock=sock))
            finally:
                runtime.teardown()
        except Exception as exc:  # surface a server-thread crash in the test
            errors.append("server thread failed: %r" % (exc,))

    thread = threading.Thread(target=run_server, name="vamosd", daemon=True)
    thread.start()
    for _ in range(2000):
        if ready or errors:
            break
        time.sleep(0.01)
    if errors:
        pytest.fail("; ".join(errors))
    if "sock" not in ready:
        pytest.fail("vamosd did not become ready")
    sock = ready["sock"]

    def stop():
        # closing the listen socket unblocks the accept loop; the thread then
        # tears down its sessions and its runtime
        try:
            sock.close()
        except OSError:
            pass
        thread.join(timeout=10)

    return _Server(sock.getsockname()[1], stop)


@pytest.fixture(scope="module")
def remote_server(vrun):
    server = _boot_server(vrun)
    yield server
    server.stop()


# ---------------------------------------------------------------------------
# --proc sessions (no shell seg needed)
# ---------------------------------------------------------------------------


def remote_server_proc_output_test(remote_server):
    """a --proc session runs a command and streams its output"""
    client = remote_server.client(protocol.SESSION_PROC, "cmd:hello.py")
    try:
        client.handshake()
        assert client.wait_output("hello from hello")
        assert client.wait_exit() == 0
        assert client.error is None
    finally:
        client.close()


def remote_server_proc_exit_code_test(remote_server):
    """the --proc exit code is forwarded on EXIT"""
    client = remote_server.client(protocol.SESSION_PROC, "cmd:exit7.py")
    try:
        client.handshake()
        assert client.wait_exit() == 7
        assert client.error is None
    finally:
        client.close()


def remote_server_session_denied_test(remote_server):
    """an unknown session kind is refused with a clean ERROR.

    The server sends WELCOME before it builds the session's process (the engine
    emits its first SET_MODE during the build), so a denial that happens while
    building the process arrives as ERROR after WELCOME rather than instead of
    it.
    """
    client = remote_server.client(99)  # neither SESSION_SHELL nor SESSION_PROC
    try:
        client.handshake()
        assert client.wait_closed()
        assert client.error is not None
        assert client.error[0] == protocol.ERR_SESSION_DENIED
    finally:
        client.close()


# ---------------------------------------------------------------------------
# shell sessions (need the shell seg)
# ---------------------------------------------------------------------------


def remote_server_shell_run_test(remote_server):
    """a shell session runs a command and exits with the shell's code"""
    _require_shell_seg()
    client = remote_server.client(protocol.SESSION_SHELL)
    try:
        client.handshake()
        assert client.wait_output(SHELL_PROMPT)
        client.send(b"vamos version\n")
        assert client.wait_output(get_amitools_version())
        client.send(b"endcli\n")
        assert client.wait_exit() == SHELL_SEG_RETCODE
    finally:
        client.close()


def remote_server_shell_mount_test(remote_server):
    """a shell session lists the server's shared volumes (``vamos mount``)"""
    _require_shell_seg()
    client = remote_server.client(protocol.SESSION_SHELL)
    try:
        client.handshake()
        assert client.wait_output(SHELL_PROMPT)
        client.send(b"vamos mount\n")
        # the command volume the fixture mounted is part of the shared state
        assert client.wait_output("cmd:" + COMMAND_DIR)
        client.send(b"endcli\n")
        assert client.wait_exit() == SHELL_SEG_RETCODE
    finally:
        client.close()


def remote_server_concurrent_shells_test(remote_server):
    """two shells are live at once and never see each other's console.

    The second connection is accepted and served while the first sits at its
    prompt, so a shell waiting on its console does not block another session;
    each session's output and process number stay its own.
    """
    _require_shell_seg()
    version = get_amitools_version()
    a = remote_server.client(protocol.SESSION_SHELL, name="client-a")
    b = remote_server.client(protocol.SESSION_SHELL, name="client-b")
    try:
        a.handshake()
        assert a.wait_output(SHELL_PROMPT)
        # the first shell is at its prompt; the second is still served
        b.handshake()
        assert b.wait_output(SHELL_PROMPT_SUFFIX)
        assert "1.SYS:>" in a.text()
        assert "2.SYS:>" in b.text()

        # both run the same command; each sees only its own result
        a.send(b"vamos version\n")
        b.send(b"vamos version\n")
        assert a.wait_output(version)
        assert b.wait_output(version)
        assert "2.SYS:>" not in a.text()
        assert "1.SYS:>" not in b.text()

        a.send(b"endcli\n")
        b.send(b"endcli\n")
        assert a.wait_exit() == SHELL_SEG_RETCODE
        assert b.wait_exit() == SHELL_SEG_RETCODE
    finally:
        a.close()
        b.close()


def remote_server_assign_persist_test(remote_server):
    """an assign added in one session is visible in the next (shared DOS state)"""
    _require_shell_seg()
    a = remote_server.client(protocol.SESSION_SHELL)
    try:
        a.handshake()
        assert a.wait_output(SHELL_PROMPT)
        a.send(b"vamos assign shared:cmd:\n")
        assert a.wait_output_count(SHELL_PROMPT, 2)
        a.send(b"endcli\n")
        assert a.wait_exit() == SHELL_SEG_RETCODE
    finally:
        a.close()

    b = remote_server.client(protocol.SESSION_SHELL)
    try:
        b.handshake()
        assert b.wait_output(SHELL_PROMPT)
        b.send(b"vamos assign\n")
        assert b.wait_output("shared:cmd:")
        b.send(b"endcli\n")
        assert b.wait_exit() == SHELL_SEG_RETCODE
    finally:
        b.close()


# ---------------------------------------------------------------------------
# raw (telnet/nc style) connections
# ---------------------------------------------------------------------------


def remote_server_raw_fallback_test(remote_server):
    """a connection without the protocol banner runs the default session raw.

    A ``telnet``/``nc`` client sends no banner, so the server detects a raw
    connection and runs the default session (a shell) over the raw byte
    stream.  The bytes read while detecting the connection are replayed, so a
    client may send its first line immediately.
    """
    _require_shell_seg()
    version = get_amitools_version()
    prompt = SHELL_PROMPT.encode("latin-1")
    sock = socket.create_connection(("127.0.0.1", remote_server.port), timeout=TIMEOUT)
    try:
        # the raw session prints the shell prompt, then runs what we send
        assert SHELL_PROMPT in _recv_until(sock, lambda d: prompt in d).decode(
            "latin-1"
        )
        sock.sendall(b"vamos version\nendcli\n")
        text = _recv_until(
            sock, lambda d: version.encode() in d and b"ENDING" in d
        ).decode("latin-1")
        assert version in text
        assert "PROCESS 1 ENDING" in text
    finally:
        sock.close()


# ---------------------------------------------------------------------------
# shutdown
# ---------------------------------------------------------------------------


def _free_port():
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]
    finally:
        s.close()


def remote_server_sigint_shutdown_test():
    """SIGINT stops a real ``vamosd`` cleanly: exit 0, no traceback.

    The server installs a SIGINT/SIGTERM handler that closes its listen socket,
    so the loop leaves through its normal teardown instead of unwinding with a
    ``KeyboardInterrupt`` traceback.  ``--no-shell`` keeps the test free of the
    shell seg (nothing connects to a session here).
    """
    port = _free_port()
    env = dict(os.environ)
    root = os.path.dirname(TEST_DIR)
    env["PYTHONPATH"] = root + os.pathsep + env.get("PYTHONPATH", "")
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "amitools.tools.vamosd",
            "-c",
            "test.vamosrc",
            "--no-shell",
            "-p",
            str(port),
        ],
        cwd=TEST_DIR,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    try:
        # the server is up once its listen socket accepts a connection
        deadline = time.monotonic() + TIMEOUT
        while True:
            if proc.poll() is not None:
                pytest.fail(
                    "vamosd exited early: %s" % proc.stdout.read().decode("latin-1")
                )
            try:
                socket.create_connection(("127.0.0.1", port), timeout=0.5).close()
                break
            except OSError:
                if time.monotonic() >= deadline:
                    pytest.fail("vamosd did not start listening")
                time.sleep(0.05)
        proc.send_signal(signal.SIGINT)
        out, _ = proc.communicate(timeout=TIMEOUT)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.communicate()
    text = out.decode("latin-1")
    assert proc.returncode == 0, text
    assert "Traceback" not in text
