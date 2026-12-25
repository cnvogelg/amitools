"""Runtime volume/assign control (``path/control.py``) tests.

``VolumeController`` and ``AssignController`` coordinate the path manager,
the handler manager and the DOS list. These tests build a small DOS-like
environment (a real ``DosList`` + ``FileManager`` + ``LockManager`` over a
``MockMemory``) so a runtime mount/unmount exercises the real layers.
"""

from types import SimpleNamespace

import pytest

from amitools.vamos.handler import build_handler_manager
from amitools.vamos.lib.dos.dos_list import DosList
from amitools.vamos.lib.dos.file_manager import FileManager
from amitools.vamos.lib.dos.lock_manager import LockManager
from amitools.vamos.lib.lexec.port_manager import PortManager
from amitools.vamos.machine.mock import MockMemory
from amitools.vamos.mem import MemoryAlloc
from amitools.vamos.path import VamosPathManager
from amitools.vamos.path.assign import Assign
from amitools.vamos.path.control import (
    AssignController,
    PathControlError,
    VolumeController,
)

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
        # keep the harness deterministic: no auto root:/ram volumes/assigns
        self.path_mgr.auto_volumes = []
        self.path_mgr.auto_assigns = []
        base = tmp_path / "base"
        base.mkdir()
        data = tmp_path / "data"
        data.mkdir()
        self.base = base
        self.data = data
        self.path_mgr.get_vol_mgr().add_volume("base:" + str(base))
        self.path_mgr.get_vol_mgr().add_volume("data:" + str(data))
        # point the default env at a real volume (no auto root:/ram here)
        self.path_mgr.get_default_env().set_cwd("base:")
        self.path_mgr.get_default_env().set_cmd_paths(["base:"])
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
        self.assign_ctrl = AssignController(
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
        self.dos_ctx.process = SimpleNamespace(get_current_dir=lambda: lock.mem.addr)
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


def path_control_mount_instances_test(env, tmp_path):
    # each mount gets its own handler instance with its own packet port, and
    # unmounting frees just that instance
    work = _make_dir(tmp_path, "work")
    work2 = _make_dir(tmp_path, "work2")
    env.ctrl.mount("work:" + str(work))
    env.ctrl.mount("work2:" + str(work2))

    inst_work = env.handler_mgr.get_default_instance("work")
    inst_data = env.handler_mgr.get_default_instance("work2")
    assert inst_work is not inst_data
    assert inst_work.kind == "volume"
    assert inst_data.kind == "volume"
    assert inst_work.port != 0
    assert inst_work.port != inst_data.port

    # the port published in the DOS list is the instance's own port
    device = env.dos_list.get_entry_by_name("work", LDF_DEVICES)
    port_work = inst_work.port
    assert device.struct.dol_Task.aptr == port_work
    assert env.handler_mgr.get_instance_by_port(port_work) is inst_work

    env.ctrl.unmount("work")
    assert env.handler_mgr.get_default_instance("work") is None
    assert env.handler_mgr.get_instance_by_port(port_work) is None
    assert inst_work not in env.handler_mgr.get_all_instances()
    # the other mount is untouched
    assert env.handler_mgr.get_default_instance("work2") is inst_data
    assert env.handler_mgr.get_instance_by_port(inst_data.port) is inst_data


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


def path_control_unmount_open_lock_instance_test(env, tmp_path):
    # the in-use check asks the volume's handler instance directly (the
    # instance *is* the mount), so no path matching is needed
    work = _make_dir(tmp_path, "work")
    env.ctrl.mount("work:" + str(work))
    instance = env.handler_mgr.get_default_instance("work")
    lock = SimpleNamespace(ami_path="elsewhere:thing")
    instance.locks.add(("test", "elsewhere:thing"), lock)
    with pytest.raises(PathControlError):
        env.ctrl.unmount("work", force=True)
    instance.locks.remove(("test", "elsewhere:thing"), lock)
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


# ----- AssignController -----


def path_control_assign_create_remove_test(env):
    (env.base / "inc").mkdir()
    env.assign_ctrl.assign("inc:base:inc")
    assert env.path_mgr.get_assign_mgr().is_assign("inc")
    assert env.handler_mgr.resolve("inc:")[0][1] == "inc"
    assert env.dos_list.get_entry_by_name("inc") is not None

    env.assign_ctrl.unassign("inc")
    assert not env.path_mgr.get_assign_mgr().is_assign("inc")
    assert env.dos_list.get_entry_by_name("inc") is None
    assert env.handler_mgr.resolve("inc:") == []


def path_control_assign_replace_test(env):
    (env.base / "a").mkdir()
    (env.data / "b").mkdir()
    env.assign_ctrl.assign("x:base:a")
    env.assign_ctrl.assign("x:data:b")
    assert env.path_mgr.get_assign_mgr().get_assign("x").get_assigns() == ["data:b"]
    assert env.handler_mgr.resolve("x:")[0][1] == "b"


def path_control_assign_multi_from_scratch_test(env):
    (env.base / "a").mkdir()
    (env.data / "b").mkdir()
    env.assign_ctrl.assign("both:base:a+data:b")
    assert env.path_mgr.get_assign_mgr().get_assign("both").get_assigns() == [
        "base:a",
        "data:b",
    ]
    # a path under the assign resolves to both targets
    assert env.path_mgr.volpaths("both:f") == ["base:a/f", "data:b/f"]


def path_control_assign_append_test(env):
    (env.base / "a").mkdir()
    (env.data / "b").mkdir()
    env.assign_ctrl.assign("both:base:a")
    env.assign_ctrl.assign("both:+data:b")
    assert env.path_mgr.get_assign_mgr().get_assign("both").get_assigns() == [
        "base:a",
        "data:b",
    ]
    # an append with no existing assign creates it from scratch
    env.assign_ctrl.assign("other:+base:a")
    assert env.path_mgr.get_assign_mgr().get_assign("other").get_assigns() == ["base:a"]


def path_control_assign_create_dir_test(env):
    env.assign_ctrl.assign("inc:base:newdir?create")
    assert (env.base / "newdir").is_dir()
    # the ?create config survives the DOS list round trip
    assert env.path_mgr.get_assign_mgr().get_assign("inc").get_cfg() == {"create": True}


def path_control_assign_name_conflict_test(env):
    with pytest.raises(PathControlError):
        env.assign_ctrl.assign("base:data:")
    with pytest.raises(PathControlError):
        env.assign_ctrl.assign("nil:base:")


def path_control_assign_unknown_volume_test(env):
    with pytest.raises(PathControlError):
        env.assign_ctrl.assign("inc:ghost:dir")
    assert not env.path_mgr.get_assign_mgr().is_assign("inc")


def path_control_assign_bad_spec_test(env):
    with pytest.raises(PathControlError):
        env.assign_ctrl.assign("no-colon")


def path_control_unassign_unknown_test(env):
    with pytest.raises(PathControlError):
        env.assign_ctrl.unassign("nope")


def path_control_unassign_auto_test(env):
    # sys: is a startup auto-assign: only removable with ?auto
    assert env.path_mgr.get_assign_mgr().is_assign("sys")
    with pytest.raises(PathControlError):
        env.assign_ctrl.unassign("sys")
    env.assign_ctrl.unassign("sys", allow_auto=True)
    assert not env.path_mgr.get_assign_mgr().is_assign("sys")


def path_control_unassign_cwd_test(env):
    (env.base / "inc").mkdir()
    env.assign_ctrl.assign("inc:base:inc")
    env.set_cwd_lock("inc:")
    with pytest.raises(PathControlError):
        env.assign_ctrl.unassign("inc")
    assert env.path_mgr.get_assign_mgr().is_assign("inc")


def path_control_unassign_lock_test(env):
    (env.base / "inc").mkdir()
    (env.base / "inc" / "sub").mkdir()
    env.assign_ctrl.assign("inc:base:inc")
    lock = env.lock_mgr.create_lock(None, "inc:sub", False)
    with pytest.raises(PathControlError):
        env.assign_ctrl.unassign("inc")
    env.lock_mgr.release_lock(lock)
    env.assign_ctrl.unassign("inc")
