import argparse

from amitools.vamos.cfg import ClientParser, VamosClientParser


def cfg_client_ini_default_test():
    cp = ClientParser()
    cp.parse_config({}, "ini")
    assert cp.get_cfg_dict() == {
        "client": {
            "host": "127.0.0.1",
            "port": 6800,
            "unix": "",
            "proc": False,
            "auth_token": "",
            "auth_token_file": "",
            "tls": False,
            "tls_ca": "",
            "tls_verify": True,
            "tls_server_name": "",
            "tls_cert": "",
            "tls_key": "",
        }
    }


def cfg_client_ini_test():
    cp = ClientParser()
    ini_dict = {
        "client": {
            "host": "example.org",
            "port": 1234,
            "unix": "/tmp/vamos.sock",
            "proc": True,
            "auth_token": "s3cret",
            "auth_token_file": "",
            "tls": True,
            "tls_ca": "/tmp/ca.pem",
            "tls_verify": False,
            "tls_server_name": "vamos.example",
            "tls_cert": "/tmp/client.pem",
            "tls_key": "/tmp/client.key",
        }
    }
    cp.parse_config(ini_dict, "ini")
    assert cp.get_cfg_dict() == {
        "client": {
            "host": "example.org",
            "port": 1234,
            "unix": "/tmp/vamos.sock",
            "proc": True,
            "auth_token": "s3cret",
            "auth_token_file": "",
            "tls": True,
            "tls_ca": "/tmp/ca.pem",
            "tls_verify": False,
            "tls_server_name": "vamos.example",
            "tls_cert": "/tmp/client.pem",
            "tls_key": "/tmp/client.key",
        }
    }


def cfg_client_args_test():
    cp = ClientParser()
    ap = argparse.ArgumentParser()
    cp.setup_args(ap)
    args = ap.parse_args(
        [
            "-H",
            "example.org",
            "-p",
            "1234",
            "--unix",
            "/tmp/vamos.sock",
            "--proc",
            "--auth-token",
            "s3cret",
            "--tls",
            "--tls-ca",
            "/tmp/ca.pem",
            "--tls-no-verify",
            "--tls-server-name",
            "vamos.example",
            "--tls-cert",
            "/tmp/client.pem",
            "--tls-key",
            "/tmp/client.key",
        ]
    )
    cp.parse_args(args)
    assert cp.get_cfg_dict() == {
        "client": {
            "host": "example.org",
            "port": 1234,
            "unix": "/tmp/vamos.sock",
            "proc": True,
            "auth_token": "s3cret",
            "auth_token_file": "",
            "tls": True,
            "tls_ca": "/tmp/ca.pem",
            "tls_verify": False,
            "tls_server_name": "vamos.example",
            "tls_cert": "/tmp/client.pem",
            "tls_key": "/tmp/client.key",
        }
    }


def cfg_client_args_empty_test():
    cp = ClientParser()
    ap = argparse.ArgumentParser()
    cp.setup_args(ap)
    cp.parse_args(ap.parse_args([]))
    assert cp.get_cfg_dict()["client"]["host"] == "127.0.0.1"
    assert cp.get_cfg_dict()["client"]["port"] == 6800
    assert cp.get_cfg_dict()["client"]["proc"] is False


# ---------------------------------------------------------------------------
# the standalone vamos-rcli parser
# ---------------------------------------------------------------------------


def cfg_vamos_rclient_default_test():
    vcp = VamosClientParser()
    vcp.parse(None, args=[])
    assert vcp.get_client_dict()["client"]["host"] == "127.0.0.1"
    assert vcp.get_client_dict()["client"]["port"] == 6800
    assert "logging" in vcp.get_log_dict()


def cfg_vamos_rclient_args_test():
    vcp = VamosClientParser()
    ok = vcp.parse(None, args=["-H", "1.2.3.4", "-p", "1111", "--proc"])
    assert ok is True
    d = vcp.get_client_dict()["client"]
    assert d.host == "1.2.3.4"
    assert d.port == 1111
    assert d.proc is True


def cfg_vamos_rclient_auth_args_test():
    vcp = VamosClientParser()
    ok = vcp.parse(None, args=["--auth-token", "abc"])
    assert ok is True
    assert vcp.get_args().auth_token == "abc"

    vcp = VamosClientParser()
    ok = vcp.parse(None, args=["--auth-token-file", "/tmp/tok"])
    assert ok is True
    assert vcp.get_args().auth_token_file == "/tmp/tok"


def cfg_vamos_rclient_tls_args_test():
    vcp = VamosClientParser()
    ok = vcp.parse(
        None,
        args=[
            "--tls",
            "--tls-ca",
            "/tmp/ca.pem",
            "--tls-no-verify",
            "--tls-server-name",
            "vamos.example",
            "--tls-cert",
            "/tmp/client.pem",
            "--tls-key",
            "/tmp/client.key",
        ],
    )
    assert ok is True
    opts = vcp.get_args()
    assert opts.tls is True
    assert opts.tls_ca == "/tmp/ca.pem"
    assert opts.tls_no_verify is False
    assert opts.tls_server_name == "vamos.example"
    assert opts.tls_cert == "/tmp/client.pem"
    assert opts.tls_key == "/tmp/client.key"
    # the cfg key is tls_verify (the flag is --tls-no-verify)
    assert vcp.get_client_dict()["client"].tls_verify is False


def cfg_vamos_rclient_tls_default_test():
    vcp = VamosClientParser()
    vcp.parse(None, args=[])
    d = vcp.get_client_dict()["client"]
    assert d.tls is False
    assert d.tls_verify is True
    assert d.tls_server_name == ""


def cfg_vamos_rclient_cmdline_test():
    # the positional command line is collected verbatim for --proc
    vcp = VamosClientParser()
    ok = vcp.parse(None, args=["--proc", "dir", "work:"])
    assert ok is True
    assert vcp.get_args().args == ["dir", "work:"]


def cfg_vamos_rclient_cmdline_empty_test():
    vcp = VamosClientParser()
    vcp.parse(None, args=[])
    assert vcp.get_args().args == []


def cfg_vamos_rclient_ping_interval_test():
    vcp = VamosClientParser()
    vcp.parse(None, args=["--ping-interval", "5"])
    assert vcp.get_args().ping_interval == 5.0


def cfg_vamos_rclient_ini_test():
    vcp = VamosClientParser()
    cfg = {"client": {"host": "10.0.0.1", "port": 4321, "proc": True}}
    ok = vcp.parse_dict_config(cfg, "ini")
    assert ok is True
    d = vcp.get_client_dict()["client"]
    assert d.host == "10.0.0.1"
    assert d.port == 4321
    assert d.proc is True
