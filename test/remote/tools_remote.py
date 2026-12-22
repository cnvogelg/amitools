"""the ``vamosd`` / ``vamos-rcli`` tool wrappers."""

from amitools.tools import vamos_rcli, vamosd


def tools_vamosd_main_test(monkeypatch):
    calls = {}

    def fake_main(cfg_files, args=None):
        calls["cfg_files"] = cfg_files
        calls["args"] = args
        return 5

    monkeypatch.setattr(vamosd, "server_main", fake_main)
    assert vamosd.main(args=["-H", "x"]) == 5
    assert calls["args"] == ["-H", "x"]
    # the local and home .vamosrc are searched in that order
    assert calls["cfg_files"][0].endswith(".vamosrc")
    assert calls["cfg_files"][1].endswith(".vamosrc")


def tools_vamos_rcli_main_test(monkeypatch):
    calls = {}

    def fake_main(cfg_files, args=None):
        calls["cfg_files"] = cfg_files
        calls["args"] = args
        return 3

    monkeypatch.setattr(vamos_rcli, "client_main", fake_main)
    assert vamos_rcli.main(args=["--proc", "dir"]) == 3
    assert calls["args"] == ["--proc", "dir"]
    assert calls["cfg_files"][0].endswith(".vamosrc")
    assert calls["cfg_files"][1].endswith(".vamosrc")
