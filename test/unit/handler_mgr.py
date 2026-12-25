import os
from types import SimpleNamespace

import pytest

from amitools.fs.adfs_volume import ADFSVolume
from amitools.fs.fs_string import FSString
from amitools.fs.blkdev.adf_block_device import ADFBlockDevice
from amitools.vamos.handler import (
    MODE_NEWFILE,
    AdfsHandler,
    ConsoleHandler,
    Handler,
    HandlerError,
    HandlerManager,
    HandlerRegistry,
    HostFileSysHandler,
    NilHandler,
    RamHandler,
    build_handler_manager,
    default_registry,
)
from amitools.vamos.console.backend import BackendError
from amitools.vamos.console.device import ConsoleUnitConfig
from amitools.vamos.lib.lexec.port_manager import PortManager
from amitools.vamos.machine.mock import MockMemory
from amitools.vamos.mem import MemoryAlloc
from amitools.vamos.path import PathManager, VamosPathManager


def setup_mgr(tmp_path, vamos=False):
    root = tmp_path / "root"
    root.mkdir()
    work = tmp_path / "work"
    work.mkdir()
    # the link helpers use the VamosPathManager path-component API
    cls = VamosPathManager if vamos else PathManager
    pm = cls(vols_base_dir=str(tmp_path), auto_volumes=[], auto_assigns=[])
    vm = pm.get_vol_mgr()
    am = pm.get_assign_mgr()
    vm.add_volume("root:" + str(root))
    vm.add_volume("work:" + str(work))
    am.add_assign("w:work:")
    pm.get_default_env().set_cwd("work:")
    assert pm.setup()
    mgr = HandlerManager(pm)
    root_h = HostFileSysHandler("root", str(root))
    work_h = HostFileSysHandler("work", str(work))
    mgr.register("root", root_h)
    mgr.register("work", work_h)
    return pm, mgr, root, work


def expect_error(code, func, *args, **kwargs):
    with pytest.raises(HandlerError) as exc:
        func(*args, **kwargs)
    assert exc.value.code == code
    return exc.value


def handler_mgr_resolve_test(tmp_path):
    pm, mgr, root, work = setup_mgr(tmp_path)
    # volume path
    res = mgr.resolve("work:sub/file")
    assert len(res) == 1
    handler, rel = res[0]
    assert handler.name == "work"
    assert rel == "sub/file"
    # assign path
    res = mgr.resolve("w:sub")
    assert res[0][0].name == "work"
    assert res[0][1] == "sub"
    # relative path via default cwd
    res = mgr.resolve("sub")
    assert res[0][0].name == "work"
    assert res[0][1] == "sub"
    # volume root
    res = mgr.resolve("work:")
    assert res[0][1] == ""
    # unknown volume
    assert mgr.resolve("nope:file") == []


def handler_mgr_resolve_device_test(tmp_path):
    pm, mgr, root, work = setup_mgr(tmp_path)
    # a device name is a handler but neither a volume nor an assign, so the
    # path manager does not resolve it and the manager falls back to a direct
    # lookup by prefix
    dev = HostFileSysHandler("nil", str(root))
    mgr.register("nil", dev)
    assert mgr.resolve("nil:") == [(dev, "")]
    assert mgr.resolve("nil:sub/file") == [(dev, "sub/file")]
    # the device name lookup is case-insensitive too
    assert mgr.resolve("NIL:foo") == [(dev, "foo")]
    # an unregistered prefix still yields no candidates
    assert mgr.resolve("nope:file") == []


def handler_mgr_dispatch_test(tmp_path):
    pm, mgr, root, work = setup_mgr(tmp_path)
    (work / "sub").mkdir()
    (work / "sub" / "f").write_bytes(b"data")
    handler, lock = mgr.locate_object("work:sub/f")
    assert handler.name == "work"
    assert lock.key == "sub/f"
    handler, fh = mgr.find_input("work:sub/f")
    assert handler.read(fh, 10) == b"data"
    handler.end(fh)
    expect_error(205, mgr.find_input, "work:missing")


def handler_mgr_find_output_test(tmp_path):
    pm, mgr, root, work = setup_mgr(tmp_path)
    handler, fh = mgr.find_output("work:new.txt")
    handler.write(fh, b"hi")
    handler.end(fh)
    assert (work / "new.txt").read_bytes() == b"hi"
    # an unknown volume cannot be created
    expect_error(205, mgr.find_output, "nope:new.txt")


def handler_mgr_find_output_multi_assign_test(tmp_path):
    pm, mgr, root, work = setup_mgr(tmp_path)
    pm.get_assign_mgr().add_assign("m:work:+root:")
    # an existing object in a later candidate is preferred for output
    (root / "f").write_bytes(b"root")
    handler, fh = mgr.find_output("m:f", MODE_NEWFILE)
    assert handler.name == "root"
    handler.end(fh)
    # a new object is created in the first candidate
    handler, fh = mgr.find_output("m:new", MODE_NEWFILE)
    assert handler.name == "work"
    handler.end(fh)
    assert (work / "new").exists()
    assert not (root / "new").exists()


def handler_mgr_create_delete_test(tmp_path):
    pm, mgr, root, work = setup_mgr(tmp_path)
    mgr.create_dir("work:newdir")
    assert (work / "newdir").is_dir()
    expect_error(203, mgr.create_dir, "work:newdir")
    mgr.delete_object("work:newdir")
    assert not (work / "newdir").exists()


def handler_mgr_rename_test(tmp_path):
    pm, mgr, root, work = setup_mgr(tmp_path)
    (work / "a").write_bytes(b"x")
    mgr.rename_object("work:a", "work:b")
    assert (work / "b").exists()
    # rename across handlers is rejected
    (root / "r").write_bytes(b"x")
    expect_error(215, mgr.rename_object, "work:b", "root:r")


def handler_mgr_protect_date_test(tmp_path):
    pm, mgr, root, work = setup_mgr(tmp_path)
    (work / "f").write_bytes(b"x")
    mgr.set_protect("work:f", 0)
    assert os.access(work / "f", os.R_OK)
    mgr.set_date("work:f", 1000000)
    assert os.path.getmtime(work / "f") == 1000000
    # a plain hostfs has no comment field (RKRM SetComment)
    expect_error(236, mgr.set_comment, "work:f", "a note")


def handler_mgr_registry_test(tmp_path):
    pm, mgr, root, work = setup_mgr(tmp_path)
    assert mgr.get_handler("WORK") is mgr.get_handler("work")
    assert set(mgr.get_all_names()) == {"root", "work"}
    assert mgr.is_filesystem("work")
    # unknown names default to a file system
    assert mgr.is_filesystem("unknown")
    assert mgr.unregister("work") is not None
    assert mgr.get_handler("work") is None


def handler_mgr_instance_registry_test(tmp_path):
    pm, mgr, root, work = setup_mgr(tmp_path)
    # every registered name has exactly one default instance
    insts = mgr.get_all_instances()
    assert len(insts) == 2
    by_name = {i.name: i for i in insts}
    assert set(by_name) == {"root", "work"}
    work_inst = by_name["work"]
    assert work_inst.kind == "default"
    assert work_inst.owner is None
    assert work_inst.handler is mgr.get_handler("work")
    assert mgr.get_default_instance("work") is work_inst
    assert mgr.get_default_instance("WORK") is work_inst
    assert mgr.get_default_instance("nope") is None
    # a fresh instance has no dispatcher/port yet
    assert work_inst.dispatcher is None
    assert work_inst.port == 0


def handler_mgr_instance_by_handler_test(tmp_path):
    pm, mgr, root, work = setup_mgr(tmp_path)
    work_inst = mgr.get_default_instance("work")
    handler = mgr.get_handler("work")
    assert mgr.get_instance_by_handler(handler) is work_inst
    assert mgr.get_instance_by_handler(None) is None
    assert mgr.get_instance_by_handler(object()) is None


def handler_mgr_instance_by_port_test(tmp_path):
    mem = MockMemory(size_kib=64)
    alloc = MemoryAlloc(mem)
    port_mgr = PortManager(alloc)
    mgr = HandlerManager(SimpleNamespace(), registry=default_registry())
    handler = HostFileSysHandler("work", str(tmp_path))
    mgr.register("work", handler)

    class DummyDecoder:
        def decode(self, pkt):
            pass

    dispatcher = mgr.bind_dispatcher("work", port_mgr, mem, lambda h: DummyDecoder())
    inst = mgr.get_default_instance("work")
    assert inst.dispatcher is dispatcher
    assert inst.port == dispatcher.port
    # the port maps back to the instance and its handler
    assert mgr.get_instance_by_port(dispatcher.port) is inst
    assert mgr.get_handler_by_port(dispatcher.port) is handler
    assert mgr.get_instance_by_port(0xDEAD) is None
    assert mgr.get_handler_by_port(0xDEAD) is None

    # detaching drops the port mapping again
    mgr.detach_dispatcher("work")
    assert mgr.get_instance_by_port(dispatcher.port) is None
    assert mgr.get_handler_by_port(dispatcher.port) is None
    assert inst.port == 0

    mgr.shutdown()
    assert mgr.get_all_instances() == []
    assert alloc.is_all_free()


def handler_mgr_unregister_instance_test(tmp_path):
    pm, mgr, root, work = setup_mgr(tmp_path)
    assert mgr.get_default_instance("work") is not None
    mgr.unregister("work")
    # the instance goes away with the handler
    assert mgr.get_default_instance("work") is None
    assert {i.name for i in mgr.get_all_instances()} == {"root"}


def handler_mgr_create_device_instance_test(tmp_path):
    pm, mgr, root, work = setup_mgr(tmp_path)
    built = build_handler_manager(pm)
    default = built.get_handler("console")
    assert isinstance(default, ConsoleHandler)
    # a second, per-open console instance
    inst = built.create_device_instance("console", kind="device-open")
    assert inst.kind == "device-open"
    assert inst.name == "console"
    assert isinstance(inst.handler, ConsoleHandler)
    assert inst.handler is not default
    # the name map still resolves to the default console
    assert built.get_handler("console") is default
    assert inst in built.get_all_instances()
    # an unknown type is refused
    expect_error(209, built.create_device_instance, "nope", type_name="nope")
    # freeing drops the instance again
    built.free_instance(inst)
    assert inst not in built.get_all_instances()
    built.shutdown()


def handler_mgr_instance_dispatcher_test(tmp_path):
    mem = MockMemory(size_kib=64)
    alloc = MemoryAlloc(mem)
    port_mgr = PortManager(alloc)
    mgr = HandlerManager(SimpleNamespace(), registry=default_registry())
    inst = mgr.create_device_instance("console")

    class DummyDecoder:
        def decode(self, pkt):
            pass

    dispatcher = mgr.bind_instance_dispatcher(
        inst, port_mgr, mem, lambda h: DummyDecoder()
    )
    assert inst.dispatcher is dispatcher
    assert mgr.get_instance_by_port(dispatcher.port) is inst
    assert mgr.get_handler_by_port(dispatcher.port) is inst.handler

    assert mgr.detach_instance_dispatcher(inst) is True
    assert inst.dispatcher is None
    assert mgr.get_instance_by_port(dispatcher.port) is None
    mgr.free_instance(inst)
    assert mgr.get_all_instances() == []
    assert alloc.is_all_free()


def handler_registry_default_test():
    reg = default_registry()
    assert "hostfs" in reg.get_all_types()
    assert "adfs" in reg.get_all_types()
    # type names are case-insensitive
    assert reg.get("HOSTFS") is not None
    # unknown types are not registered
    assert reg.get("nope") is None
    assert reg.create("nope", "x", "/tmp", {}, None) is None


def handler_mgr_bind_volume_test(tmp_path):
    pm, mgr, root, work = setup_mgr(tmp_path)
    # a fresh manager binds the volumes via their config; default is hostfs
    mgr2 = HandlerManager(pm)
    for volume in pm.get_vol_mgr().get_all_volumes():
        mgr2.bind_volume(volume)
    # the explicitly added volumes are bound (auto volumes are present too)
    assert {"root", "work"} <= set(mgr2.get_all_names())
    handler = mgr2.get_handler("work")
    assert isinstance(handler, HostFileSysHandler)
    assert handler.name == "work"
    assert handler.root_path == str(work)


def handler_mgr_bind_volume_instance_test(tmp_path):
    pm, mgr, root, work = setup_mgr(tmp_path)
    mgr2 = HandlerManager(pm)
    vol_mgr = pm.get_vol_mgr()
    h_root = mgr2.bind_volume(vol_mgr.get_volume("root"))
    h_work = mgr2.bind_volume(vol_mgr.get_volume("work"))
    inst_root = mgr2.get_default_instance("root")
    inst_work = mgr2.get_default_instance("work")
    # one instance per mount, each its own handler
    assert inst_root is not inst_work
    assert inst_root.kind == "volume"
    assert inst_work.kind == "volume"
    assert inst_root.handler is h_root
    assert inst_work.handler is h_work
    # unregistering a mount frees just that instance
    mgr2.unregister("work")
    assert mgr2.get_default_instance("work") is None
    assert inst_work not in mgr2.get_all_instances()
    assert inst_root in mgr2.get_all_instances()


def handler_mgr_bind_volume_read_only_test(tmp_path):
    pm, mgr, root, work = setup_mgr(tmp_path)
    mgr2 = HandlerManager(pm)
    volume = pm.get_vol_mgr().get_volume("work")
    # ``?ro`` reaches the hostfs factory and marks the handler read-only
    volume.cfg["ro"] = True
    handler = mgr2.bind_volume(volume)
    assert isinstance(handler, HostFileSysHandler)
    assert handler.read_only is True
    # a mutating action is refused
    expect_error(223, handler.create_dir, "newdir")


def handler_mgr_bind_volume_uaem_test(tmp_path):
    pm, mgr, root, work = setup_mgr(tmp_path)
    mgr2 = HandlerManager(pm)
    volume = pm.get_vol_mgr().get_volume("work")
    # ``?uaem`` reaches the hostfs factory and enables the metadata sidecars
    volume.cfg["uaem"] = True
    handler = mgr2.bind_volume(volume)
    assert isinstance(handler, HostFileSysHandler)
    assert handler.uaem is True
    # a comment is stored in a sidecar next to the object
    with open(str(work / "f"), "wb") as fh:
        fh.write(b"x")
    handler.set_comment("f", "hello")
    assert (work / "f.uaem").exists()
    assert handler.examine_object(handler.locate_object("f")).comment == "hello"


def handler_mgr_bind_volume_type_test(tmp_path):
    pm, mgr, root, work = setup_mgr(tmp_path)

    class DummyHandler(Handler):
        def __init__(self, name):
            super().__init__(name, is_filesystem=False)

    def dummy_factory(name, path, cfg, file_system):
        assert cfg.get("extra") == "42"
        return DummyHandler(name)

    reg = HandlerRegistry()
    reg.add_type("dummy", dummy_factory)
    mgr2 = HandlerManager(pm, registry=reg)
    volume = pm.get_vol_mgr().get_volume("work")
    volume.cfg["handler"] = "dummy"
    volume.cfg["extra"] = "42"
    handler = mgr2.bind_volume(volume)
    assert isinstance(handler, DummyHandler)
    assert mgr2.get_handler("work") is handler
    assert not mgr2.is_filesystem("work")


def handler_mgr_bind_volume_unknown_type_test(tmp_path):
    pm, mgr, root, work = setup_mgr(tmp_path)
    mgr2 = HandlerManager(pm)
    volume = pm.get_vol_mgr().get_volume("work")
    volume.cfg["handler"] = "nope"
    # ERROR_ACTION_NOT_KNOWN
    expect_error(209, mgr2.bind_volume, volume)
    assert mgr2.get_handler("work") is None


def handler_build_manager_test(tmp_path):
    pm, mgr, root, work = setup_mgr(tmp_path)
    built = build_handler_manager(pm)
    # every configured volume is bound and shares the volume manager's fs
    assert isinstance(built.get_handler("work"), HostFileSysHandler)
    assert built.get_handler("work").root_path == str(work)
    assert built.file_system is pm.get_vol_mgr().file_system
    built.shutdown()
    assert built.get_all_names() == []


def handler_build_manager_devices_test(tmp_path):
    pm, mgr, root, work = setup_mgr(tmp_path)
    built = build_handler_manager(pm)
    # NIL: and CONSOLE: are built-in devices, not file systems
    assert isinstance(built.get_handler("nil"), NilHandler)
    assert isinstance(built.get_handler("console"), ConsoleHandler)
    assert built.is_filesystem("nil") is False
    assert built.is_filesystem("console") is False
    assert built.is_filesystem("work") is True
    built.shutdown()


def handler_build_manager_medium_mode_test(tmp_path):
    # the medium_mode flag reaches the built-in console handler
    pm, mgr, root, work = setup_mgr(tmp_path)
    built = build_handler_manager(
        pm, console_config=ConsoleUnitConfig(medium_mode=False)
    )
    assert built.get_handler("console")._config.medium_mode is False
    built.shutdown()


def handler_build_manager_ctrl_signals_test(tmp_path):
    # the ctrl_signals flag and the break handler reach the console handler
    pm, mgr, root, work = setup_mgr(tmp_path)
    calls = []

    def on_break(signals):
        calls.append(signals)

    built = build_handler_manager(
        pm, console_config=ConsoleUnitConfig(ctrl_signals=False), break_handler=on_break
    )
    console = built.get_handler("console")
    assert console._config.ctrl_signals is False
    assert console._break_handler is on_break
    built.shutdown()


def handler_build_manager_shared_geometry_test(tmp_path):
    # the shared window geometry and report queue (also published on the lib
    # ctx for console.device) reach the built-in console handler
    from amitools.vamos.console.geometry import ConsoleGeometry, ReplyQueue

    pm, mgr, root, work = setup_mgr(tmp_path)
    geometry = ConsoleGeometry(rows=24, cols=80)
    reply = ReplyQueue()
    built = build_handler_manager(pm, console_geometry=geometry, console_reply=reply)
    console = built.get_handler("console")
    assert console._geometry is geometry
    assert console._reply is reply
    built.shutdown()


def handler_build_manager_backend_test(tmp_path):
    # the backend selection reaches the built-in console handler
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    pm, mgr, root, work = setup_mgr(tmp_path / "a")
    built = build_handler_manager(pm, console_config=ConsoleUnitConfig(backend="ansi"))
    # the handler keeps the selector; the unit resolves the real backend
    assert built.get_handler("console")._config.backend == "ansi"
    built.shutdown()

    pm, mgr, root, work = setup_mgr(tmp_path / "b")
    built = build_handler_manager(pm, console_config=ConsoleUnitConfig(backend="dumb"))
    assert built.get_handler("console")._config.backend == "dumb"
    built.shutdown()

    (tmp_path / "c").mkdir()
    pm, mgr, root, work = setup_mgr(tmp_path / "c")
    try:
        built = build_handler_manager(
            pm, console_config=ConsoleUnitConfig(backend="full")
        )
    except BackendError:
        pytest.skip("curses not available")
    assert built.get_handler("console")._config.backend == "full"
    built.shutdown()


def handler_build_manager_backend_unavailable_test(tmp_path, monkeypatch):
    # a forced backend that cannot be provided fails while the handlers are
    # built, rather than silently degrading
    import amitools.vamos.console.backend as backend_mod

    def boom(term=None):
        raise backend_mod.TerminfoError("no terminfo")

    monkeypatch.setattr(backend_mod, "_Terminfo", boom)
    pm, mgr, root, work = setup_mgr(tmp_path)
    with pytest.raises(BackendError):
        build_handler_manager(pm, console_config=ConsoleUnitConfig(backend="term"))


def handler_mgr_device_open_test(tmp_path):
    pm, mgr, root, work = setup_mgr(tmp_path)
    built = build_handler_manager(pm)
    # NIL: reads EOF and discards writes
    handler, fh = built.find_input("NIL:")
    assert isinstance(handler, NilHandler)
    assert fh.is_nil is True
    handler, fh = built.find_output("NIL:", MODE_NEWFILE)
    assert isinstance(handler, NilHandler)
    assert fh.is_nil is True
    # CONSOLE: resolves to the console device
    handler, fh = built.find_output("CONSOLE:", MODE_NEWFILE)
    assert isinstance(handler, ConsoleHandler)
    assert fh.need_close is False
    built.shutdown()


def handler_mgr_nil_volume_test(tmp_path):
    # a non-host volume needs no host directory and still resolves
    pm = PathManager(vols_base_dir=str(tmp_path), auto_volumes=[], auto_assigns=[])
    assert pm.get_vol_mgr().add_volume("nil:?handler=nil")
    assert pm.setup()
    built = build_handler_manager(pm)
    assert isinstance(built.get_handler("nil"), NilHandler)
    handler, fh = built.find_input("NIL:foo")
    assert isinstance(handler, NilHandler)
    assert fh.is_nil is True
    built.shutdown()
    pm.shutdown()


def handler_mgr_ram_volume_test(tmp_path):
    # a 'ram' handler volume keeps its files in memory
    pm = PathManager(vols_base_dir=str(tmp_path), auto_volumes=[], auto_assigns=[])
    assert pm.get_vol_mgr().add_volume("ram:?handler=ram")
    assert pm.setup()
    built = build_handler_manager(pm)
    assert isinstance(built.get_handler("ram"), RamHandler)
    assert built.is_filesystem("ram") is True
    # write a file and read it back
    handler, fh = built.find_output("ram:hello.txt", MODE_NEWFILE)
    handler.write(fh, b"hi")
    handler.end(fh)
    handler, fh = built.find_input("ram:hello.txt")
    assert handler.read(fh, 10) == b"hi"
    handler.end(fh)
    # directory listing and existence checks go through the handler
    built.create_dir("ram:sub")
    assert {"hello.txt", "sub"} <= set(built.list_dir("ram:"))
    assert built.path_exists("ram:sub")
    assert not built.path_exists("ram:nope")
    assert built.list_dir("ram:nope") is None
    built.shutdown()
    pm.shutdown()


def handler_mgr_adfs_volume_test(tmp_path):
    # an image file source is bound to the adfs handler
    image = tmp_path / "disk.adf"
    blkdev = ADFBlockDevice(str(image))
    blkdev.create()
    volume = ADFSVolume(blkdev)
    volume.create(FSString("work"))
    volume.close()
    blkdev.close()
    pm = PathManager(vols_base_dir=str(tmp_path), auto_volumes=[], auto_assigns=[])
    assert pm.get_vol_mgr().add_volume("work:" + str(image))
    assert pm.setup()
    built = build_handler_manager(pm)
    assert isinstance(built.get_handler("work"), AdfsHandler)
    assert built.is_filesystem("work") is True
    # a file written through the manager lands in the image file system
    handler, fh = built.find_output("work:hello.txt", MODE_NEWFILE)
    handler.write(fh, b"hi")
    handler.end(fh)
    handler, fh = built.find_input("work:hello.txt")
    assert handler.read(fh, 10) == b"hi"
    handler.end(fh)
    built.shutdown()
    pm.shutdown()


def handler_mgr_adfs_deferred_assign_dir_test(tmp_path):
    # a ?create assign dir on an image volume is created once the handler is
    # bound (Assign.setup() cannot create it in the host file system)
    image = tmp_path / "disk.adf"
    blkdev = ADFBlockDevice(str(image))
    blkdev.create()
    volume = ADFSVolume(blkdev)
    volume.create(FSString("work"))
    volume.close()
    blkdev.close()
    pm = PathManager(vols_base_dir=str(tmp_path), auto_volumes=[], auto_assigns=[])
    assert pm.get_vol_mgr().add_volume("work:" + str(image))
    assert pm.get_assign_mgr().add_assign("c:work:c?create")
    assert pm.setup()
    built = build_handler_manager(pm)
    assert built.path_exists("work:c")
    built.shutdown()
    pm.shutdown()


def handler_mgr_deferred_assign_dirs_test(tmp_path):
    # ?create assign dirs on a non-host volume are created once the handlers
    # are bound (Assign.setup() itself cannot create them)
    pm = PathManager(vols_base_dir=str(tmp_path), auto_volumes=[], auto_assigns=[])
    assert pm.get_vol_mgr().add_volume("ram:?handler=ram")
    am = pm.get_assign_mgr()
    assert am.add_assign("c:ram:c?create")
    assert am.add_assign("deep:ram:a/b?create")
    assert pm.setup()
    built = build_handler_manager(pm)
    # the assign dirs now exist on the ram handler
    assert built.path_exists("ram:c")
    assert built.path_exists("ram:a/b")
    assert {"c", "a"} <= set(built.list_dir("ram:"))
    built.shutdown()
    pm.shutdown()


class _RecordingHostFsHandler(HostFileSysHandler):
    """host handler that tracks handler locks so probe leaks show up"""

    def __init__(self, name, root_path):
        super().__init__(name, root_path)
        self.created = 0
        self.freed = 0

    def locate_object(self, ami_path, exclusive=False):
        lock = super().locate_object(ami_path, exclusive)
        self.created += 1
        return lock

    def copy_dir(self, lock):
        new_lock = super().copy_dir(lock)
        self.created += 1
        return new_lock

    def free_lock(self, lock):
        self.freed += 1
        super().free_lock(lock)

    @property
    def balanced(self):
        return self.created == self.freed


def handler_mgr_probe_locks_are_freed_test(tmp_path):
    root = tmp_path / "work"
    root.mkdir()
    (root / "file.txt").write_bytes(b"x")
    (root / "sub").mkdir()
    pm = PathManager(vols_base_dir=str(tmp_path), auto_volumes=[], auto_assigns=[])
    assert pm.get_vol_mgr().add_volume("work:" + str(root))
    assert pm.setup()
    mgr = HandlerManager(pm)
    handler = _RecordingHostFsHandler("work", str(root))
    mgr.register("work", handler)

    # each of these probes an object with a temporary handler lock
    assert mgr.path_exists("work:file.txt")
    assert set(mgr.list_dir("work:")) == {"file.txt", "sub"}
    _, fh = mgr.find_output("work:new.txt", MODE_NEWFILE)
    handler.end(fh)
    mgr.rename_object("work:file.txt", "work:renamed.txt")

    # the probe locks must all have been released again
    assert handler.created > 0
    assert handler.balanced
    pm.shutdown()


def handler_mgr_shutdown_test(tmp_path):
    pm, mgr, root, work = setup_mgr(tmp_path)
    calls = []

    class ClosingHandler(Handler):
        def shutdown(self):
            calls.append(self.name)

    mgr.register("closing", ClosingHandler("closing"))
    mgr.shutdown()
    # a handler exposing shutdown() is released and all handlers are dropped
    assert calls == ["closing"]
    assert mgr.get_all_names() == []
    assert mgr.get_all_instances() == []


def handler_mgr_disk_info_test(tmp_path):
    pm, mgr, root, work = setup_mgr(tmp_path)
    # a lock-less volume query resolves the handler by volume name
    info = mgr.disk_info("work:")
    assert info.num_blocks > 0
    # the trailing colon is optional
    assert mgr.disk_info("work").num_blocks == info.num_blocks
    # names are case-insensitive
    assert mgr.disk_info("WORK:").num_blocks == info.num_blocks
    # an unknown volume cannot be resolved
    expect_error(205, mgr.disk_info, "nope:")
    pm.shutdown()


def handler_mgr_rename_disk_test(tmp_path):
    pm, mgr, root, work = setup_mgr(tmp_path)
    # the handler resolves by volume/device name (trailing colon optional)
    mgr.rename_disk("work:", "NewWork")
    assert mgr.get_handler("work").name == "NewWork"
    # an unknown volume cannot be resolved
    expect_error(205, mgr.rename_disk, "nope:", "x")
    pm.shutdown()


def handler_mgr_format_test(tmp_path):
    pm, mgr, root, work = setup_mgr(tmp_path)
    # a host file system cannot be formatted
    expect_error(236, mgr.format, "work:", "NewVol", 0)
    expect_error(205, mgr.format, "nope:", "NewVol", 0)
    pm.shutdown()


def handler_mgr_more_cache_test(tmp_path):
    pm, mgr, root, work = setup_mgr(tmp_path)
    # adding cache buffers is a no-op success on every handler
    assert mgr.more_cache("work:", 10) == 0
    expect_error(205, mgr.more_cache, "nope:", 10)
    pm.shutdown()


def handler_mgr_make_link_test(tmp_path):
    pm, mgr, root, work = setup_mgr(tmp_path, vamos=True)
    (work / "target").write_bytes(b"x")
    # a soft link stores the target path string
    mgr.make_link("work:link", "work:target", soft=True)
    assert (work / "link").is_symlink()
    # a hard link is a second host name for the target file; its target is a
    # lock on the file
    _, dest_lock = mgr.locate_object("work:target")
    mgr.make_link("work:hard", dest_lock, False)
    assert (work / "hard").read_bytes() == b"x"
    # a lock from another handler is a cross-device rename
    (root / "r").write_bytes(b"x")
    _, other_lock = mgr.locate_object("root:r")
    expect_error(215, mgr.make_link, "work:other", other_lock, False)
    pm.shutdown()


def handler_mgr_read_link_test(tmp_path):
    pm, mgr, root, work = setup_mgr(tmp_path, vamos=True)
    (work / "target").write_bytes(b"x")
    mgr.make_link("work:link", "work:target", soft=True)
    assert mgr.read_link("work:", "link", 64) == "work:target"
    # a plain object is not a link
    expect_error(212, mgr.read_link, "work:", "target", 64)
    pm.shutdown()


def handler_mgr_set_owner_test(tmp_path):
    pm, mgr, root, work = setup_mgr(tmp_path)
    (work / "f").write_bytes(b"x")
    # no handler stores owner information
    expect_error(236, mgr.set_owner, "work:f", 0x1234)
    expect_error(205, mgr.set_owner, "nope:f", 0x1234)
    pm.shutdown()


def handler_mgr_notify_test(tmp_path):
    pm, mgr, root, work = setup_mgr(tmp_path)
    (work / "f").write_bytes(b"x")
    # notifications are accepted as a no-op on a file system handler
    mgr.add_notify("work:f", 0x1234)
    mgr.remove_notify("work:f", 0x1234)
    # an unresolvable object raises, the DOS front end keeps the no-op
    expect_error(205, mgr.add_notify, "nope:f", 0x1234)
    pm.shutdown()
