"""``vamosd`` config wiring: ServerConfig from parser, machine config, main."""

import os
import signal
import ssl
from types import SimpleNamespace

import pytest

from amitools.vamos.cfg import VamosServerParser
from amitools.vamos.lib.dos.process import SHELL_SEG_DEFAULT
from amitools.vamos.remote import protocol
from amitools.vamos.remote.server import main as server_main
from amitools.vamos.remote.server.console import null_backend_factory
from amitools.vamos.remote.server.main import (
    ServerConfig,
    build_runtime,
    check_shell_seg,
    config_from_parser,
)

# the committed test certificates (test/data/tls)
TLS_DIR = os.path.normpath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, "data", "tls")
)
TLS_CERT = os.path.join(TLS_DIR, "server.pem")
TLS_KEY = os.path.join(TLS_DIR, "server.key")
TLS_CA = os.path.join(TLS_DIR, "ca.pem")


def _parser(*args):
    sp = VamosServerParser()
    assert sp.parse(None, args=list(args))
    return sp


# ---------------------------------------------------------------------------
# ServerConfig from the parser (CLI -> env -> config default)
# ---------------------------------------------------------------------------


def remote_server_main_config_default_test():
    config = config_from_parser(_parser())
    assert config.host == "127.0.0.1"
    assert config.port == 6800
    assert config.unix is None
    assert config.session == protocol.SESSION_SHELL
    assert config.allow_shell is True
    assert config.allow_proc is True
    assert config.raw_fallback is True
    assert config.detect_timeout_ms == 500
    assert config.one_shot is False
    assert config.idle_timeout == 0
    assert config.max_clients == 0
    assert config.max_frame == 65536
    assert config.auth_token == ""
    assert config.tls_cert == ""
    assert config.tls_key == ""
    assert config.tls_ca == ""
    assert config.tls_context is None


def remote_server_main_config_cli_test():
    config = config_from_parser(
        _parser(
            "-H",
            "1.2.3.4",
            "-p",
            "1111",
            "--unix",
            "/tmp/vamos.sock",
            "--backlog",
            "16",
            "--no-shell",
            "--no-proc",
            "--no-raw-fallback",
            "--detect-timeout",
            "100",
            "--one-shot",
            "--idle-timeout",
            "30",
            "--max-clients",
            "4",
            "--max-frame",
            "4096",
        )
    )
    assert config.host == "1.2.3.4"
    assert config.port == 1111
    assert config.unix == "/tmp/vamos.sock"
    assert config.backlog == 16
    assert config.allow_shell is False
    assert config.allow_proc is False
    assert config.raw_fallback is False
    assert config.detect_timeout_ms == 100
    assert config.one_shot is True
    assert config.idle_timeout == 30
    assert config.max_clients == 4
    assert config.max_frame == 4096


def remote_server_main_config_env_test(monkeypatch):
    monkeypatch.setenv("VAMOS_HOST", "9.9.9.9")
    monkeypatch.setenv("VAMOS_PORT", "2222")
    config = config_from_parser(_parser())
    assert config.host == "9.9.9.9"
    assert config.port == 2222


def remote_server_main_config_env_cli_wins_test(monkeypatch):
    monkeypatch.setenv("VAMOS_HOST", "9.9.9.9")
    monkeypatch.setenv("VAMOS_PORT", "2222")
    config = config_from_parser(_parser("-H", "1.1.1.1", "-p", "3333"))
    assert config.host == "1.1.1.1"
    assert config.port == 3333


def remote_server_main_config_session_proc_test():
    config = config_from_parser(_parser("--session", "proc"))
    assert config.session == protocol.SESSION_PROC


def remote_server_main_config_unix_empty_test():
    # an empty unix setting means "use TCP"
    config = config_from_parser(_parser("--unix", ""))
    assert config.unix is None


def remote_server_main_config_ini_test():
    sp = VamosServerParser()
    sp.parse(None, args=[])
    sp.parse_dict_config(
        {"server": {"host": "10.0.0.1", "port": 4321, "session": "proc"}}, "ini"
    )
    config = config_from_parser(sp)
    assert config.host == "10.0.0.1"
    assert config.port == 4321
    assert config.session == protocol.SESSION_PROC


# ---------------------------------------------------------------------------
# auth token resolution and the raw-fallback guard
# ---------------------------------------------------------------------------


def remote_server_main_config_auth_token_test():
    # a token forces the raw fallback off (a raw connection cannot authenticate)
    config = config_from_parser(_parser("--auth-token", "abc"))
    assert config.auth_token == "abc"
    assert config.raw_fallback is False


def remote_server_main_config_auth_token_env_test(monkeypatch):
    monkeypatch.setenv("VAMOS_TOKEN", "from-env")
    config = config_from_parser(_parser())
    assert config.auth_token == "from-env"
    assert config.raw_fallback is False


def remote_server_main_config_auth_token_cli_beats_env_test(monkeypatch):
    monkeypatch.setenv("VAMOS_TOKEN", "from-env")
    config = config_from_parser(_parser("--auth-token", "from-cli"))
    assert config.auth_token == "from-cli"


def remote_server_main_config_auth_token_file_test(tmp_path):
    f = tmp_path / "tok"
    f.write_text("file-token\n")
    config = config_from_parser(_parser("--auth-token-file", str(f)))
    assert config.auth_token == "file-token"
    assert config.raw_fallback is False


def remote_server_main_config_auth_ini_test():
    sp = VamosServerParser()
    sp.parse(None, args=[])
    sp.parse_dict_config({"server": {"auth_token": "cfg-token"}}, "ini")
    config = config_from_parser(sp)
    assert config.auth_token == "cfg-token"


def remote_server_main_config_auth_mutually_exclusive_test(tmp_path):
    f = tmp_path / "tok"
    f.write_text("x")
    # a token and a token file at the same level is a config error
    assert (
        config_from_parser(_parser("--auth-token", "a", "--auth-token-file", str(f)))
        is None
    )


def remote_server_main_config_auth_token_file_missing_test(tmp_path):
    assert (
        config_from_parser(_parser("--auth-token-file", str(tmp_path / "nope"))) is None
    )


def remote_server_main_config_auth_no_raw_test():
    # an explicit --no-raw-fallback and a token coexist cleanly
    config = config_from_parser(_parser("--auth-token", "abc", "--no-raw-fallback"))
    assert config.auth_token == "abc"
    assert config.raw_fallback is False


# ---------------------------------------------------------------------------
# TLS context build and the raw-fallback guard
# ---------------------------------------------------------------------------


def remote_server_main_config_tls_test():
    # a cert/key pair builds a server context and forces the raw fallback off
    config = config_from_parser(_parser("--tls-cert", TLS_CERT, "--tls-key", TLS_KEY))
    assert config.tls_cert == TLS_CERT
    assert config.tls_key == TLS_KEY
    assert config.tls_context is not None
    assert config.raw_fallback is False


def remote_server_main_config_tls_mtls_test():
    # --tls-ca requires a client certificate
    config = config_from_parser(
        _parser("--tls-cert", TLS_CERT, "--tls-key", TLS_KEY, "--tls-ca", TLS_CA)
    )
    assert config.tls_context.verify_mode == ssl.CERT_REQUIRED


def remote_server_main_config_tls_needs_key_test():
    # a cert without a key (or vice versa) is a config error
    assert config_from_parser(_parser("--tls-cert", TLS_CERT)) is None
    assert config_from_parser(_parser("--tls-key", TLS_KEY)) is None


def remote_server_main_config_tls_bad_cert_test(tmp_path):
    assert (
        config_from_parser(
            _parser(
                "--tls-cert",
                str(tmp_path / "nope.pem"),
                "--tls-key",
                TLS_KEY,
            )
        )
        is None
    )


def remote_server_main_config_tls_ini_test():
    sp = VamosServerParser()
    sp.parse(None, args=[])
    sp.parse_dict_config({"server": {"tls_cert": TLS_CERT, "tls_key": TLS_KEY}}, "ini")
    config = config_from_parser(sp)
    assert config.tls_context is not None
    assert config.raw_fallback is False


# ---------------------------------------------------------------------------
# the server parser carries the runtime/machine config as well
# ---------------------------------------------------------------------------


def remote_server_main_runtime_cli_test():
    # vamosd takes the runtime options (cpu, memory, volumes, ...) directly
    sp = _parser("-C", "68020", "-m", "2048", "-V", "work:/tmp/work")
    assert sp.get_machine_dict().machine.cpu == "68020"
    assert sp.get_machine_dict().machine.ram_size == 2048
    assert sp.get_path_dict().volumes == ["work:/tmp/work"]


def remote_server_main_runtime_assign_test():
    sp = _parser("-a", "c:work:")
    assert sp.get_path_dict().assigns == ["c:work:"]


def remote_server_main_runtime_shell_bin_test():
    sp = _parser("--shell-bin", "L:my-shell")
    assert sp.get_proc_dict().process.command.shell_bin == "L:my-shell"


def remote_server_main_runtime_ini_test(tmp_path):
    rc = tmp_path / ".vamosrc"
    rc.write_text("[vamos]\ncpu=68030\n")
    sp = VamosServerParser()
    assert sp.parse((str(rc),), args=[])
    assert sp.get_machine_dict().machine.cpu == "68030"


def remote_server_main_runtime_c_file_test(tmp_path):
    # a -c file given to vamosd configures the machine as well
    rc = tmp_path / "custom.rc"
    rc.write_text("[volumes]\nwork=/tmp/work\n")
    sp = VamosServerParser()
    sp.parse(None, args=["-c", str(rc)])
    assert sp.get_path_dict().volumes == ["work:/tmp/work"]


def remote_server_main_runtime_skip_test(tmp_path):
    # -S skips the machine config files as well
    rc = tmp_path / ".vamosrc"
    rc.write_text("[volumes]\nwork=/tmp/work\n")
    sp = VamosServerParser()
    sp.parse((str(rc),), args=["-S"])
    assert sp.get_path_dict().volumes is None


# ---------------------------------------------------------------------------
# build_runtime
# ---------------------------------------------------------------------------


def remote_server_main_build_runtime_test():
    rt = build_runtime(SimpleNamespace())
    # the runtime is built with a null backend for its default console, so it
    # can hand out a console per connection without touching the host tty
    assert rt.console_backend_factory is null_backend_factory


# ---------------------------------------------------------------------------
# shell seg pre-flight
# ---------------------------------------------------------------------------


def _shell_runtime(exists=True, resolved="L:shell-seg", shell_bin="L:shell-seg"):
    cmd = SimpleNamespace(shell_bin=shell_bin, pure_ami_path=False)
    calls = {}

    def make_bin_path(cmd_cfg, path):
        calls["path"] = path
        return resolved

    def ami_path_exists(lock, path):
        calls["exists_path"] = path
        return exists

    rt = SimpleNamespace(
        proc_cfg=SimpleNamespace(command=cmd),
        proc_args=SimpleNamespace(make_bin_path=make_bin_path),
        path_mgr=SimpleNamespace(ami_path_exists=ami_path_exists),
    )
    return rt, calls


def remote_server_main_check_shell_seg_ok_test():
    rt, calls = _shell_runtime()
    assert check_shell_seg(rt, ServerConfig()) is True
    assert calls["path"] == "L:shell-seg"
    assert calls["exists_path"] == "L:shell-seg"


def remote_server_main_check_shell_seg_default_bin_test():
    # an unset shell_bin falls back to the shared default
    rt, calls = _shell_runtime(shell_bin=None)
    assert check_shell_seg(rt, ServerConfig()) is True
    assert calls["path"] == SHELL_SEG_DEFAULT


def remote_server_main_check_shell_seg_missing_test():
    rt, _calls = _shell_runtime(exists=False)
    assert check_shell_seg(rt, ServerConfig()) is False


def remote_server_main_check_shell_seg_unresolved_test():
    rt, _calls = _shell_runtime(resolved=None)
    assert check_shell_seg(rt, ServerConfig()) is False


def remote_server_main_check_shell_seg_skipped_test():
    # no shell sessions -> nothing to check
    rt, calls = _shell_runtime(exists=False)
    assert check_shell_seg(rt, ServerConfig(allow_shell=False)) is True
    assert "path" not in calls


def remote_server_main_check_shell_seg_error_test():
    rt, _calls = _shell_runtime()

    def boom(cmd_cfg, path):
        raise RuntimeError("boom")

    rt.proc_args.make_bin_path = boom
    assert check_shell_seg(rt, ServerConfig()) is False


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------


class _FakeRuntime:
    def __init__(self):
        self.calls = []

    def setup(self):
        self.calls.append("setup")
        return True

    def teardown(self):
        self.calls.append("teardown")


def remote_server_main_ok_test(monkeypatch):
    rt = _FakeRuntime()
    monkeypatch.setattr(server_main, "log_setup", lambda cfg: True)
    monkeypatch.setattr(
        server_main, "config_from_parser", lambda p: ServerConfig(host="h", port=1)
    )
    monkeypatch.setattr(server_main, "build_runtime", lambda mp: rt)
    monkeypatch.setattr(server_main, "check_shell_seg", lambda runtime, config: True)
    monkeypatch.setattr(server_main, "serve", lambda runtime, config: 7)
    assert server_main.main(None, args=[]) == 7
    assert rt.calls == ["setup", "teardown"]


def remote_server_main_shell_seg_fail_test(monkeypatch):
    rt = _FakeRuntime()
    monkeypatch.setattr(server_main, "log_setup", lambda cfg: True)
    monkeypatch.setattr(
        server_main, "config_from_parser", lambda p: ServerConfig(host="h", port=1)
    )
    monkeypatch.setattr(server_main, "build_runtime", lambda mp: rt)
    monkeypatch.setattr(server_main, "check_shell_seg", lambda runtime, config: False)
    monkeypatch.setattr(
        server_main, "serve", lambda runtime, config: pytest.fail("served")
    )
    assert server_main.main(None, args=[]) == 1000
    assert rt.calls == ["setup", "teardown"]


def remote_server_main_setup_fail_test(monkeypatch):
    class FailRuntime(_FakeRuntime):
        def setup(self):
            self.calls.append("setup")
            return False

    rt = FailRuntime()
    monkeypatch.setattr(server_main, "log_setup", lambda cfg: True)
    monkeypatch.setattr(
        server_main, "config_from_parser", lambda p: ServerConfig(host="h", port=1)
    )
    monkeypatch.setattr(server_main, "build_runtime", lambda mp: rt)
    monkeypatch.setattr(
        server_main, "check_shell_seg", lambda runtime, config: pytest.fail("checked")
    )
    monkeypatch.setattr(
        server_main, "serve", lambda runtime, config: pytest.fail("served")
    )
    assert server_main.main(None, args=[]) == 1000
    assert rt.calls == ["setup", "teardown"]


def remote_server_main_config_error_test():
    # an unknown option makes the config parse fail
    assert server_main.main(None, args=["--nope"]) == 1000


def remote_server_main_bad_runtime_config_test(monkeypatch):
    # an invalid runtime value fails the config parse before the runtime is built
    monkeypatch.setattr(server_main, "log_setup", lambda cfg: True)
    monkeypatch.setattr(server_main, "build_runtime", lambda mp: pytest.fail("built"))
    assert server_main.main(None, args=["-C", "not-a-cpu"]) == 1000


# ---------------------------------------------------------------------------
# signal handling (Ctrl-C)
# ---------------------------------------------------------------------------


def remote_server_main_stop_handlers_test(monkeypatch):
    # _install_stop_handlers routes SIGINT/SIGTERM to Server.stop and returns
    # the replaced handlers; _restore_stop_handlers puts them back
    seq = []

    def fake_signal(sig, handler):
        seq.append((sig, handler))
        return ("old", sig)

    monkeypatch.setattr(server_main.signal, "signal", fake_signal)
    calls = []
    server = SimpleNamespace(stop=lambda: calls.append("stop"))

    old = server_main._install_stop_handlers(server)
    assert [sig for sig, _ in seq] == [signal.SIGINT, signal.SIGTERM]
    assert old == {
        signal.SIGINT: ("old", signal.SIGINT),
        signal.SIGTERM: ("old", signal.SIGTERM),
    }
    # the installed handler stops the server (clean shutdown, no traceback)
    handler = seq[0][1]
    handler(signal.SIGINT, None)
    assert calls == ["stop"]

    seq.clear()
    server_main._restore_stop_handlers(old)
    assert [sig for sig, _ in seq] == [signal.SIGINT, signal.SIGTERM]
    assert seq[0][1] == ("old", signal.SIGINT)


def remote_server_main_stop_handlers_off_main_thread_test(monkeypatch):
    # signal.signal raises off the main thread: installing is a quiet no-op
    def boom(sig, handler):
        raise ValueError("signal only works in the main thread")

    monkeypatch.setattr(server_main.signal, "signal", boom)
    server = SimpleNamespace(stop=lambda: None)
    old = server_main._install_stop_handlers(server)
    assert old == {}
    server_main._restore_stop_handlers(old)  # no-op, must not raise


def remote_server_main_serve_interrupt_test(monkeypatch):
    # a KeyboardInterrupt that slips through (no handler installed, e.g. a
    # server run off the main thread) still tears down and returns 0
    class DummySock:
        def close(self):
            pass

    monkeypatch.setattr(server_main, "make_listen_socket", lambda config: DummySock())
    monkeypatch.setattr(server_main, "_install_stop_handlers", lambda server: {})
    monkeypatch.setattr(server_main, "_restore_stop_handlers", lambda old: None)

    def interrupt(self):
        raise KeyboardInterrupt

    monkeypatch.setattr(server_main.Server, "serve_forever", interrupt)
    runtime = SimpleNamespace(scheduler=SimpleNamespace(config=None))
    assert server_main.serve(runtime, ServerConfig()) == 0
