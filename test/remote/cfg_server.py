import argparse

from amitools.vamos.cfg import ServerParser, VamosServerParser


def cfg_server_ini_default_test():
    sp = ServerParser()
    sp.parse_config({}, "ini")
    assert sp.get_cfg_dict() == {
        "server": {
            "host": "127.0.0.1",
            "port": 6800,
            "unix": "",
            "backlog": 8,
            "session": "shell",
            "allow_shell": True,
            "allow_proc": True,
            "raw_fallback": True,
            "detect_timeout_ms": 500,
            "one_shot": False,
            "idle_timeout": 0,
            "max_clients": 0,
            "max_frame": 65536,
            "auth_token": "",
            "auth_token_file": "",
            "tls_cert": "",
            "tls_key": "",
            "tls_ca": "",
        }
    }


def cfg_server_ini_test():
    sp = ServerParser()
    ini_dict = {
        "server": {
            "host": "0.0.0.0",
            "port": 9999,
            "unix": "/tmp/vamos.sock",
            "backlog": 16,
            "session": "proc",
            "allow_shell": False,
            "allow_proc": False,
            "raw_fallback": False,
            "detect_timeout_ms": 100,
            "one_shot": True,
            "idle_timeout": 30,
            "max_clients": 4,
            "max_frame": 4096,
            "auth_token": "s3cret",
            "auth_token_file": "",
            "tls_cert": "/tmp/server.pem",
            "tls_key": "/tmp/server.key",
            "tls_ca": "/tmp/ca.pem",
        }
    }
    sp.parse_config(ini_dict, "ini")
    assert sp.get_cfg_dict() == {
        "server": {
            "host": "0.0.0.0",
            "port": 9999,
            "unix": "/tmp/vamos.sock",
            "backlog": 16,
            "session": "proc",
            "allow_shell": False,
            "allow_proc": False,
            "raw_fallback": False,
            "detect_timeout_ms": 100,
            "one_shot": True,
            "idle_timeout": 30,
            "max_clients": 4,
            "max_frame": 4096,
            "auth_token": "s3cret",
            "auth_token_file": "",
            "tls_cert": "/tmp/server.pem",
            "tls_key": "/tmp/server.key",
            "tls_ca": "/tmp/ca.pem",
        }
    }


def cfg_server_args_test():
    sp = ServerParser()
    ap = argparse.ArgumentParser()
    sp.setup_args(ap)
    args = ap.parse_args(
        [
            "-H",
            "0.0.0.0",
            "-p",
            "9999",
            "--unix",
            "/tmp/vamos.sock",
            "--backlog",
            "16",
            "--session",
            "proc",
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
            "--auth-token",
            "s3cret",
            "--tls-cert",
            "/tmp/server.pem",
            "--tls-key",
            "/tmp/server.key",
            "--tls-ca",
            "/tmp/ca.pem",
        ]
    )
    sp.parse_args(args)
    assert sp.get_cfg_dict() == {
        "server": {
            "host": "0.0.0.0",
            "port": 9999,
            "unix": "/tmp/vamos.sock",
            "backlog": 16,
            "session": "proc",
            "allow_shell": False,
            "allow_proc": False,
            "raw_fallback": False,
            "detect_timeout_ms": 100,
            "one_shot": True,
            "idle_timeout": 30,
            "max_clients": 4,
            "max_frame": 4096,
            "auth_token": "s3cret",
            "auth_token_file": "",
            "tls_cert": "/tmp/server.pem",
            "tls_key": "/tmp/server.key",
            "tls_ca": "/tmp/ca.pem",
        }
    }


def cfg_server_args_empty_test():
    # no server arg leaves the defaults in place
    sp = ServerParser()
    ap = argparse.ArgumentParser()
    sp.setup_args(ap)
    sp.parse_args(ap.parse_args([]))
    assert sp.get_cfg_dict()["server"]["host"] == "127.0.0.1"
    assert sp.get_cfg_dict()["server"]["port"] == 6800
    assert sp.get_cfg_dict()["server"]["session"] == "shell"


# ---------------------------------------------------------------------------
# the standalone vamosd parser
# ---------------------------------------------------------------------------


def cfg_vamos_server_default_test():
    vsp = VamosServerParser()
    vsp.parse(None, args=[])
    assert vsp.get_server_dict()["server"]["host"] == "127.0.0.1"
    assert vsp.get_server_dict()["server"]["port"] == 6800
    # the logging section is present too
    assert "logging" in vsp.get_log_dict()


def cfg_vamos_server_args_test():
    vsp = VamosServerParser()
    ok = vsp.parse(None, args=["-H", "1.2.3.4", "-p", "1111", "--one-shot"])
    assert ok is True
    d = vsp.get_server_dict()["server"]
    assert d.host == "1.2.3.4"
    assert d.port == 1111
    assert d.one_shot is True


def cfg_vamos_server_auth_args_test():
    # --auth-token / --auth-token-file are parsed; the mutual exclusion is
    # enforced later (in config_from_parser)
    vsp = VamosServerParser()
    ok = vsp.parse(None, args=["--auth-token", "abc"])
    assert ok is True
    opts = vsp.get_args()
    assert opts.auth_token == "abc"
    assert opts.auth_token_file is None

    vsp = VamosServerParser()
    ok = vsp.parse(None, args=["--auth-token-file", "/tmp/tok"])
    assert ok is True
    opts = vsp.get_args()
    assert opts.auth_token is None
    assert opts.auth_token_file == "/tmp/tok"


def cfg_vamos_server_tls_args_test():
    vsp = VamosServerParser()
    ok = vsp.parse(
        None,
        args=[
            "--tls-cert",
            "/tmp/server.pem",
            "--tls-key",
            "/tmp/server.key",
            "--tls-ca",
            "/tmp/ca.pem",
        ],
    )
    assert ok is True
    opts = vsp.get_args()
    assert opts.tls_cert == "/tmp/server.pem"
    assert opts.tls_key == "/tmp/server.key"
    assert opts.tls_ca == "/tmp/ca.pem"


def cfg_vamos_server_volume_assign_test():
    # the server inherits the runtime path section, so -V/-a come for free
    vsp = VamosServerParser()
    ok = vsp.parse(
        None, args=["-V", "work:/tmp/work", "-a", "c:work:", "-a", "libs:work:libs"]
    )
    assert ok is True
    opts = vsp.get_args()
    assert opts.volume == ["work:/tmp/work"]
    assert opts.assign == ["c:work:", "libs:work:libs"]
    assert vsp.get_path_dict().volumes == ["work:/tmp/work"]


def cfg_vamos_server_runtime_test():
    # the runtime options (cpu, memory, ...) are available on vamosd too
    vsp = VamosServerParser()
    ok = vsp.parse(None, args=["-C", "68020", "-m", "2048", "--shell-bin", "L:sh"])
    assert ok is True
    assert vsp.get_machine_dict().machine.cpu == "68020"
    assert vsp.get_machine_dict().machine.ram_size == 2048
    assert vsp.get_proc_dict().process.command.shell_bin == "L:sh"


def cfg_vamos_server_mode_args_absent_test():
    # the vamos run-mode arguments are not exposed on the server
    vsp = VamosServerParser()
    vsp.parse(None, args=[])
    opts = vsp.get_args()
    assert not hasattr(opts, "shell")
    assert not hasattr(opts, "shell_exit")
    assert not hasattr(opts, "mode")
    assert not hasattr(opts, "raw_arg")
    assert not hasattr(opts, "args")


def cfg_vamos_server_host_port_resolve_test():
    # -H/-p are the server's host/port; the runtime options keep their long
    # form (--hw-access, --path)
    vsp = VamosServerParser()
    ok = vsp.parse(
        None, args=["-H", "1.2.3.4", "-p", "1111", "--hw-access", "emu", "--path", "c:"]
    )
    assert ok is True
    assert vsp.get_server_dict()["server"].host == "1.2.3.4"
    assert vsp.get_server_dict()["server"].port == 1111
    assert vsp.get_machine_dict().memmap.hw_access == "emu"
    assert vsp.get_path_dict().path.command == ["c:"]


def cfg_vamos_server_logging_test():
    vsp = VamosServerParser()
    ok = vsp.parse(None, args=["-v"])
    assert ok is True
    assert vsp.get_log_dict()["logging"]["verbose"] is True


def cfg_vamos_server_ini_test():
    vsp = VamosServerParser()
    cfg = {"server": {"host": "10.0.0.1", "port": 4321}}
    ok = vsp.parse_dict_config(cfg, "ini")
    assert ok is True
    d = vsp.get_server_dict()["server"]
    assert d.host == "10.0.0.1"
    assert d.port == 4321
