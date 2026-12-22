"""``VamosRuntime``: the reusable core shared by ``vamos`` and ``vamosd``.

The server drives one session per connection through
:meth:`VamosRuntime.run_session` and asks the runtime for a console instance
per connection (:meth:`VamosRuntime.create_console_instance`), so every
session's process has its own console and no session shares one with another.
"""

from types import SimpleNamespace

from amitools.vamos.runtime import VamosRuntime


class _FakeFileMgr:
    def __init__(self):
        self.port_mgr = object()
        self.mem = object()
        self.closed = []

    def _make_decoder(self, handler):
        return "decoder"

    def close_console_handles(self, instance):
        self.closed.append(instance)


class _FakeHandlerMgr:
    def __init__(self):
        self.created = []
        self.bound = []
        self.freed = []

    def create_device_instance(
        self, name, cfg=None, type_name=None, owner=None, kind="device-open"
    ):
        self.created.append((name, cfg, kind, owner))
        return SimpleNamespace(name=name, handler=object(), port=0)

    def bind_instance_dispatcher(self, instance, port_mgr, mem, make_decoder):
        self.bound.append((instance, port_mgr, mem, make_decoder))

    def free_instance(self, instance):
        self.freed.append(instance)


def _runtime(handler_mgr, file_mgr):
    rt = VamosRuntime.__new__(VamosRuntime)
    rt.handler_mgr = handler_mgr
    rt.slm = SimpleNamespace(
        dos_impl=SimpleNamespace(file_mgr=file_mgr) if file_mgr else None
    )
    rt.console_config = object()
    rt.deliver_break = lambda signals: None
    rt.scheduler = object()
    return rt


def vamos_runtime_run_session_test(monkeypatch):
    rt = VamosRuntime.__new__(VamosRuntime)
    rt.scheduler = object()
    monkeypatch.setattr("amitools.vamos.runtime.run_task_list", lambda s, t: [7])
    assert rt.run_session([]) == [7]


def vamos_runtime_create_console_instance_test():
    handler_mgr = _FakeHandlerMgr()
    file_mgr = _FakeFileMgr()
    rt = _runtime(handler_mgr, file_mgr)
    backend = object()

    instance = rt.create_console_instance(backend, owner="sess")

    # the console is built over the session's backend through the factory
    name, cfg, kind, owner = handler_mgr.created[0]
    assert name == "console"
    assert kind == "device-open"
    assert owner == "sess"
    assert cfg["console_config"] is rt.console_config
    assert cfg["break_handler"] is rt.deliver_break
    assert cfg["backend_factory"](cfg) is backend
    # the instance gets its own packet port
    assert handler_mgr.bound == [
        (instance, file_mgr.port_mgr, file_mgr.mem, file_mgr._make_decoder)
    ]


def vamos_runtime_create_console_instance_no_file_mgr_test():
    # before the base libs are open there is no file manager to bind a port
    handler_mgr = _FakeHandlerMgr()
    rt = _runtime(handler_mgr, None)
    rt.create_console_instance(object())
    assert handler_mgr.created
    assert handler_mgr.bound == []


def vamos_runtime_free_console_instance_test():
    handler_mgr = _FakeHandlerMgr()
    file_mgr = _FakeFileMgr()
    rt = _runtime(handler_mgr, file_mgr)
    instance = object()

    rt.free_console_instance(instance)

    assert file_mgr.closed == [instance]
    assert handler_mgr.freed == [instance]


def vamos_runtime_default_console_factory_test():
    # the built-in default CONSOLE: gets the injected backend factory (a server
    # passes a null backend so the default console never touches the host tty)
    calls = []

    def factory(cfg):
        calls.append(cfg)
        return "backend"

    rt = VamosRuntime(None, console_backend_factory=factory)
    assert rt.console_backend_factory is factory
    assert rt.console_config is None


def vamos_runtime_parse_cdrom_spec_test():
    from amitools.vamos.runtime import _parse_cdrom_spec

    # auto names are CD0, CD1, ... by position
    assert _parse_cdrom_spec("disc.iso", 0) == ("CD0", "disc.iso", {})
    assert _parse_cdrom_spec("data.iso", 2) == ("CD2", "data.iso", {})
    # ?name= overrides the auto name; other options reach the handler
    assert _parse_cdrom_spec("disc.iso?name=DATA", 0) == ("DATA", "disc.iso", {})
    assert _parse_cdrom_spec("disc.iso?backend=pycdlib", 0) == (
        "CD0",
        "disc.iso",
        {"backend": "pycdlib"},
    )
    assert _parse_cdrom_spec("disc.iso?name=DATA,img=iso", 0) == (
        "DATA",
        "disc.iso",
        {"img": "iso"},
    )


def vamos_runtime_parse_cdrom_spec_error_test():
    import pytest

    from amitools.vamos.runtime import _parse_cdrom_spec

    # an empty image path is a config error
    with pytest.raises(ValueError):
        _parse_cdrom_spec("?name=DATA", 0)
