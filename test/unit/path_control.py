"""Runtime volume/assign control (``path/control.py``) tests.

``VolumeController`` and ``AssignController`` coordinate the path manager,
the handler manager and the DOS list. These tests build a small DOS-like
environment (a real ``DosList`` + ``FileManager`` + ``LockManager`` over a
``MockMemory``) so a runtime mount/unmount exercises the real layers.
"""

from types import SimpleNamespace

import pytest

from amitools.vamos.handler import build_handler_manager
from amitools.vamos.lib.dos.DosList import DosList
from amitools.vamos.lib.dos.FileManager import FileManager
from amitools.vamos.lib.dos.LockManager import LockManager
from amitools.vamos.lib.lexec.PortManager import PortManager
from amitools.vamos.machine.mock import MockMemory
from amitools.vamos.mem import MemoryAlloc
from amitools.vamos.path import VamosPathManager
from amitools.vamos.path.assign import Assign
from amitools.vamos.path.control import PathControlError, VolumeController

LDF_DEVICES = 1 << 2
LDF_VOLUMES = 1 << 3


class _Harness:
    def __init__(self, tmp_path):
        self.mem = MockMemory(size_kib=1024)
        self.alloc = MemoryAlloc(self.mem)
        self.port_mgr = PortManager(self.alloc)
        self.path_mgr = VamosPathManager(
            vols_base_dir=str(tmp_path), auto_volumes=[], auto_assigns=[]
        )
        base = tmp_path / "base"
        base.mkdir()
        self.base = base
        self.path_mgr.get_vol_mgr().add_volume("base:" + str(base))
        assert self.path_mgr.setup()
        self.handler_mgr = build_handler_manager(self.path_mgr)
        self.dos_list = DosList(
            self.path_mgr,
            self.path_mgr.get_assign_mgr(),
            self.mem,
            self.alloc,
            handler_mgr=self.handler_mgr,
        )
        self.dos_list.build_list(self.path_mgr)
        self.file_mgr = FileManager(
            self.handler_mgr, self.port_mgr, self.alloc, self.mem
        )
        self.dos_list.add_host_devices()
        self.lock_mgr = LockManager(
            self.path_mgr,
            self.dos_list,
            self.alloc,
            self.mem,
            handler_mgr=self.handler_mgr,
        )
        self.file_mgr.lock_mgr = self.lock_mgr
        self.dos_list.add_locks(self.lock_mgr)
        self.dos_impl = SimpleNamespace(
            dos_list=self.dos_list,
            file_mgr=self.file_mgr,
            lock_mgr=self.lock_mgr,
            update_dos_list_head=lambda: None,
        )
        self.dos_ctx = SimpleNamespace(process=None)
        self.ctrl = VolumeController(
            self.path_mgr,
            self.handler_mgr,
            get_dos_impl=lambda: self.dos_impl,
            get_dos_ctx=lambda: self.dos_ctx,
        )

    def cleanup(self):
        self.file_mgr.finish()
        self.dos_list.free_list()
        self.handler_mgr.shutdown()

    def set_cwd_lock(self, ami_path):
        lock = self.lock_mgr.create_lock(None, ami_path, False)
        self.dos_ctx.process = SimpleNamespace(
            get_current_dir=lambda: lock.mem.addr
        )
        return lock

    def inject_assign(self, name, paths, cfg=None):
        a = Assign(name, list(paths), cfg or {})
        a.is_setup = True
        am = self.path_mgr.get_assign_mgr()
        am.assigns.append(a)
        am.assigns_by_name[name.lower()] = a
        return a


@pytest.fixture
def env(tmp_path):
    harness = _Harness(tmp_path)
    yield harness
    harness.cleanup()


def _make_dir(tmp_path, name):
    d = tmp_path / name
    d.mkdir()
    return d


def path_control_mount_hostfs_test(env, tmp_path):
    work = _make_dir(tmp_path, "work")
    (work / "sub").mkdir()
    volume = env.ctrl.mount("work:" + str(work))
    assert volume.get_name() == "work"
    # the path layer and the handler layer both know the volume
    assert env.path_mgr.get_vol_mgr().is_volume("work")
    assert env.handler_mgr.get_handler("work") is not None
    assert env.handler_mgr.resolve("work:sub")[0][0] is env.handler_mgr.get_handler(
        "work"
    )
    # the DOS list has a volume entry and a paired device entry with a port
    entry = env.dos_list.get_entry_by_name("work")
    assert entry is not None
    device = env.dos_list.get_entry_by_name("work", LDF_DEVICES)
    assert device is not None
    assert device.struct.dol_Task.aptr != 0
    assert entry.struct.dol_Task.aptr == device.struct.dol_Task.aptr

    warnings = env.ctrl.unmount("work")
    assert warnings == []
    assert not env.path_mgr.get_vol_mgr().is_volume("work")
    assert env.handler_mgr.get_handler("work") is None
    assert env.handler_mgr.resolve("work:sub") == []
    assert env.dos_list.get_entry_by_name("work") is None
    assert env.dos_list.get_entry_by_name("work", LDF_DEVICES) is None


def path_control_mount_ram_test(env):
    env.ctrl.mount("scratch:?handler=ram,size=2048")
    assert env.handler_mgr.resolve("scratch:")[0][0] is env.handler_mgr.get_handler(
        "scratch"
    )
    env.ctrl.unmount("scratch")
    assert env.handler_mgr.resolve("scratch:") == []


def path_control_mount_unmount_alias_test(env, tmp_path):
    work = _make_dir(tmp_path, "work2")
    env.ctrl.mount("work2:" + str(work))
    # a trailing colon and a name are both accepted
    env.ctrl.unmount("work2:")
    assert not env.path_mgr.get_vol_mgr().is_volume("work2")


def path_control_mount_duplicate_test(env, tmp_path):
    work = _make_dir(tmp_path, "work")
    env.ctrl.mount("work:" + str(work))
    with pytest.raises(PathControlError):
        env.ctrl.mount("work:" + str(work))
    # the existing volume is untouched
    assert env.path_mgr.get_vol_mgr().is_volume("work")
    env.ctrl.unmount("work")


def path_control_mount_bad_spec_test(env):
    with pytest.raises(PathControlError):
        env.ctrl.mount("no-colon-here")
    with pytest.raises(PathControlError):
        env.ctrl.mount("bad name:foo")


def path_control_mount_unknown_handler_test(env):
    with pytest.raises(PathControlError):
        env.ctrl.mount("bogus:?handler=nope")
    # the failed mount rolled back: no volume, no handler
    assert not env.path_mgr.get_vol_mgr().is_volume("bogus")
    assert env.handler_mgr.get_handler("bogus") is None


def path_control_mount_missing_path_test(env, tmp_path):
    with pytest.raises(PathControlError):
        env.ctrl.mount("ghost:" + str(tmp_path / "does-not-exist"))
    assert not env.path_mgr.get_vol_mgr().is_volume("ghost")


def path_control_mount_transport_handler_test(env):
    with pytest.raises(PathControlError):
        env.ctrl.mount("pkt:?handler=packet")
    assert not env.path_mgr.get_vol_mgr().is_volume("pkt")
    assert env.handler_mgr.get_handler("pkt") is None


def path_control_mount_deferred_assign_dir_test(env):
    # a late assign with ?create that resolves onto a volume mounted later
    env.inject_assign("inc", ["scratch:inc"], {"create": True})
    env.ctrl.mount("scratch:?handler=ram")
    assert env.handler_mgr.path_exists("scratch:inc")
    # the assign now points into the volume: force it away for cleanup
    env.ctrl.unmount("scratch", force=True)


def path_control_unmount_unknown_test(env):
    with pytest.raises(PathControlError):
        env.ctrl.unmount("nope")


def path_control_unmount_open_lock_test(env, tmp_path):
    work = _make_dir(tmp_path, "work")
    env.ctrl.mount("work:" + str(work))
    (work / "sub").mkdir()
    lock = env.lock_mgr.create_lock(None, "work:sub", False)
    # an open lock refuses even a forced unmount
    with pytest.raises(PathControlError):
        env.ctrl.unmount("work")
    with pytest.raises(PathControlError):
        env.ctrl.unmount("work", force=True)
    assert env.path_mgr.get_vol_mgr().is_volume("work")
    env.lock_mgr.release_lock(lock)
    env.ctrl.unmount("work")


def path_control_unmount_open_file_test(env, tmp_path):
    work = _make_dir(tmp_path, "work")
    env.ctrl.mount("work:" + str(work))
    handler, hfile = env.handler_mgr.find_output("work:f")
    fh = env.file_mgr.wrap_handler_file(handler, hfile, "work:f")
    with pytest.raises(PathControlError):
        env.ctrl.unmount("work", force=True)
    env.file_mgr.close(fh)
    env.ctrl.unmount("work")


def path_control_unmount_cwd_test(env, tmp_path):
    work = _make_dir(tmp_path, "work")
    env.ctrl.mount("work:" + str(work))
    env.set_cwd_lock("work:")
    with pytest.raises(PathControlError):
        env.ctrl.unmount("work")
    # force bypasses the cwd check
    env.ctrl.unmount("work", force=True)
    assert not env.path_mgr.get_vol_mgr().is_volume("work")


def path_control_unmount_assign_test(env, tmp_path):
    work = _make_dir(tmp_path, "work")
    (work / "inc").mkdir()
    env.ctrl.mount("work:" + str(work))
    env.path_mgr.get_assign_mgr().add_assign("inc:work:inc")
    with pytest.raises(PathControlError):
        env.ctrl.unmount("work")
    # a forced unmount leaves the assign dangling and warns
    warnings = env.ctrl.unmount("work", force=True)
    assert warnings and "inc" in warnings[0]
    assert not env.path_mgr.get_vol_mgr().is_volume("work")


def path_control_mount_assign_name_test(env):
    env.path_mgr.get_assign_mgr().add_assign("inc:base:")
    with pytest.raises(PathControlError):
        env.ctrl.mount("inc:?handler=ram")
