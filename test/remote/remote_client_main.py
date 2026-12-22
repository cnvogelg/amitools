"""``vamos-rcli`` config wiring: main maps the parser onto ``run_client``."""

from amitools.vamos.remote import protocol
from amitools.vamos.remote.client import main as client_main


def _capture(monkeypatch, code=0):
    """patch log setup and run_client; return the captured call dict."""
    calls = {}

    def fake_run_client(host, port, **kwargs):
        calls["host"] = host
        calls["port"] = port
        calls.update(kwargs)
        return code

    monkeypatch.setattr(client_main, "log_setup", lambda cfg: True)
    monkeypatch.setattr(client_main, "run_client", fake_run_client)
    return calls


def remote_client_main_default_test(monkeypatch):
    calls = _capture(monkeypatch)
    assert client_main.main(None, args=[]) == 0
    assert calls["host"] == "127.0.0.1"
    assert calls["port"] == 6800
    assert calls["kind"] == protocol.SESSION_SHELL
    assert calls["cmdline"] == ""
    assert calls["unix"] is None
    assert calls["ping_interval"] is None
    assert calls["auth_token"] == ""
    assert calls["use_tls"] is False
    assert calls["tls_ca"] is None
    assert calls["tls_verify"] is True
    assert calls["tls_server_name"] is None
    assert calls["tls_cert"] is None
    assert calls["tls_key"] is None


def remote_client_main_cli_test(monkeypatch):
    calls = _capture(monkeypatch, code=3)
    assert client_main.main(None, args=["-H", "1.2.3.4", "-p", "1111"]) == 3
    assert calls["host"] == "1.2.3.4"
    assert calls["port"] == 1111


def remote_client_main_env_test(monkeypatch):
    monkeypatch.setenv("VAMOS_HOST", "9.9.9.9")
    monkeypatch.setenv("VAMOS_PORT", "2222")
    calls = _capture(monkeypatch)
    assert client_main.main(None, args=[]) == 0
    assert calls["host"] == "9.9.9.9"
    assert calls["port"] == 2222


def remote_client_main_env_cli_wins_test(monkeypatch):
    monkeypatch.setenv("VAMOS_HOST", "9.9.9.9")
    monkeypatch.setenv("VAMOS_PORT", "2222")
    calls = _capture(monkeypatch)
    client_main.main(None, args=["-H", "1.1.1.1", "-p", "3333"])
    assert calls["host"] == "1.1.1.1"
    assert calls["port"] == 3333


def remote_client_main_proc_test(monkeypatch):
    calls = _capture(monkeypatch)
    client_main.main(None, args=["--proc", "dir", "work:"])
    assert calls["kind"] == protocol.SESSION_PROC
    assert calls["cmdline"] == "dir work:"


def remote_client_main_unix_test(monkeypatch):
    calls = _capture(monkeypatch)
    client_main.main(None, args=["--unix", "/tmp/vamos.sock"])
    assert calls["unix"] == "/tmp/vamos.sock"


def remote_client_main_ping_test(monkeypatch):
    calls = _capture(monkeypatch)
    client_main.main(None, args=["--ping-interval", "2.5"])
    assert calls["ping_interval"] == 2.5


def remote_client_main_ini_proc_test(monkeypatch):
    calls = _capture(monkeypatch)
    client_main.main(None, args=[], cfg_dict={"client": {"proc": True}})
    assert calls["kind"] == protocol.SESSION_PROC


def remote_client_main_config_error_test(monkeypatch):
    monkeypatch.setattr(
        client_main, "run_client", lambda *a, **k: (_ for _ in ()).throw(AssertionError)
    )
    assert client_main.main(None, args=["--nope"]) == client_main.RET_CODE_CLIENT_ERROR


def remote_client_main_auth_token_test(monkeypatch):
    calls = _capture(monkeypatch)
    client_main.main(None, args=["--auth-token", "s3cret"])
    assert calls["auth_token"] == "s3cret"


def remote_client_main_auth_token_env_test(monkeypatch):
    monkeypatch.setenv("VAMOS_TOKEN", "from-env")
    calls = _capture(monkeypatch)
    client_main.main(None, args=[])
    assert calls["auth_token"] == "from-env"


def remote_client_main_auth_token_cli_beats_env_test(monkeypatch):
    monkeypatch.setenv("VAMOS_TOKEN", "from-env")
    calls = _capture(monkeypatch)
    client_main.main(None, args=["--auth-token", "from-cli"])
    assert calls["auth_token"] == "from-cli"


def remote_client_main_auth_token_file_test(monkeypatch, tmp_path):
    f = tmp_path / "tok"
    f.write_text("file-token\n")
    calls = _capture(monkeypatch)
    client_main.main(None, args=["--auth-token-file", str(f)])
    assert calls["auth_token"] == "file-token"


def remote_client_main_auth_mutually_exclusive_test(monkeypatch, tmp_path):
    monkeypatch.setattr(
        client_main, "run_client", lambda *a, **k: (_ for _ in ()).throw(AssertionError)
    )
    f = tmp_path / "tok"
    f.write_text("x")
    code = client_main.main(
        None, args=["--auth-token", "a", "--auth-token-file", str(f)]
    )
    assert code == client_main.RET_CODE_CLIENT_ERROR


def remote_client_main_auth_token_file_missing_test(monkeypatch, tmp_path):
    monkeypatch.setattr(
        client_main, "run_client", lambda *a, **k: (_ for _ in ()).throw(AssertionError)
    )
    code = client_main.main(None, args=["--auth-token-file", str(tmp_path / "nope")])
    assert code == client_main.RET_CODE_CLIENT_ERROR


def remote_client_main_tls_test(monkeypatch):
    calls = _capture(monkeypatch)
    client_main.main(
        None,
        args=[
            "--tls",
            "--tls-ca",
            "/tmp/ca.pem",
            "--tls-server-name",
            "vamos.example",
            "--tls-cert",
            "/tmp/client.pem",
            "--tls-key",
            "/tmp/client.key",
        ],
    )
    assert calls["use_tls"] is True
    assert calls["tls_ca"] == "/tmp/ca.pem"
    assert calls["tls_server_name"] == "vamos.example"
    assert calls["tls_cert"] == "/tmp/client.pem"
    assert calls["tls_key"] == "/tmp/client.key"


def remote_client_main_tls_no_verify_test(monkeypatch):
    calls = _capture(monkeypatch)
    client_main.main(None, args=["--tls", "--tls-no-verify"])
    assert calls["use_tls"] is True
    assert calls["tls_verify"] is False


def remote_client_main_tls_ini_test(monkeypatch):
    calls = _capture(monkeypatch)
    client_main.main(None, args=[], cfg_dict={"client": {"tls": True}})
    assert calls["use_tls"] is True
