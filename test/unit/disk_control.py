"""Runtime floppy control (``disk/control.py``) tests.

``DiskController`` drives the ``trackdisk.device`` units of a
:class:`~amitools.vamos.disk.DiskSession` and publishes the unit's DOS node.
These tests build a small DOS-like environment (a real ``DosList`` +
``FileManager`` + ``LockManager`` over a ``MockMemory``) so an insert/eject
exercises the real layers, including the in-use detection.
"""

from types import SimpleNamespace

import pytest

import amitools.fs.dostype as DosType
from amitools.fs.fs_string import FSString
from amitools.fs.blkdev.adf_block_device import ADFBlockDevice
from amitools.fs.blkdev.disk_geometry import DiskGeometry
from amitools.fs.blkdev.raw_block_device import RawBlockDevice
from amitools.fs.rdb.rdisk import RDisk
from amitools.vamos.disk import DiskControlError, DiskController, DiskSession
from amitools.vamos.handler import build_handler_manager
from amitools.vamos.lib.dos.dos_list import DosList
from amitools.vamos.lib.dos.file_manager import FileManager
from amitools.vamos.lib.dos.lock_manager import LockManager
from amitools.vamos.lib.lexec.port_manager import PortManager
from amitools.vamos.libstructs import FileSysStartupMsgStruct
from amitools.vamos.machine.mock import MockMemory
from amitools.vamos.mem import MemoryAlloc
from amitools.vamos.path import VamosPathManager


def _make_adf(path):
    adf = ADFBlockDevice(str(path))
    adf.create()
    adf.close()


class _StubHandler:
    """a hashable handler stand-in for instance-registry tests"""

    dispatcher = None


class _Harness:
    def __init__(self, tmp_path):
        self.mem = MockMemory(size_kib=1024)
        self.alloc = MemoryAlloc(self.mem)
        self.port_mgr = PortManager(self.alloc)
        self.path_mgr = VamosPathManager(
            vols_base_dir=str(tmp_path), auto_volumes=[], auto_assigns=[]
        )
        self.path_mgr.auto_volumes = []
        self.path_mgr.auto_assigns = []
        base = tmp_path / "base"
        base.mkdir()
        self.path_mgr.get_vol_mgr().add_volume("base:" + str(base))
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
            alloc=self.alloc,
            mem=self.mem,
            dos_list=self.dos_list,
            file_mgr=self.file_mgr,
            lock_mgr=self.lock_mgr,
            handler_mgr=self.handler_mgr,
            update_dos_list_head=lambda: None,
        )
        self.session = DiskSession()
        self.ctrl = DiskController(self.session, get_dos_impl=lambda: self.dos_impl)

    def inject_lock(self, ami_path):
        """register a minimal open lock on a path (a device node has no handler)"""
        lock = SimpleNamespace(ami_path=ami_path)
        self.lock_mgr.locks_by_baddr[id(lock)] = lock
        return lock

    def inject_file(self, ami_path):
        """register a minimal open file on a path"""
        fh = SimpleNamespace(ami_path=ami_path)
        self.file_mgr.files_by_b_addr[id(fh)] = fh
        return fh

    def cleanup(self):
        self.session.close()
        self.file_mgr.finish()
        self.dos_list.free_list()
        self.handler_mgr.shutdown()


@pytest.fixture
def env(tmp_path):
    harness = _Harness(tmp_path)
    yield harness
    harness.cleanup()


def disk_control_list_units_test(env):
    # every trackdisk unit exists and starts empty
    assert env.ctrl.list_units() == [
        (0, "DF0", None),
        (1, "DF1", None),
        (2, "DF2", None),
        (3, "DF3", None),
    ]


def disk_control_insert_eject_test(env, tmp_path):
    adf = tmp_path / "boot.adf"
    _make_adf(adf)
    assert env.ctrl.insert("df0:" + str(adf)) == 0
    assert env.ctrl.list_units()[0] == (0, "DF0", str(adf))
    assert env.session.get_change_num(0) == 1
    # the unit's DOS device node is published on insert
    entry = env.dos_list.get_device_by_name("DF0")
    assert entry is not None
    startup = FileSysStartupMsgStruct(env.mem, entry.struct.dol_Startup.val << 2)
    assert startup.fssm_Device.str == "trackdisk.device"
    assert startup.fssm_Unit.val == 0

    assert env.ctrl.eject("df0:") == []
    assert env.ctrl.list_units()[0] == (0, "DF0", None)
    assert env.session.get_change_num(0) == 2


def disk_control_insert_unit_forms_test(env, tmp_path):
    first = tmp_path / "a.adf"
    second = tmp_path / "b.adf"
    _make_adf(first)
    _make_adf(second)
    # dfN and a bare N are both accepted, with or without the colon
    assert env.ctrl.insert("1:" + str(first)) == 1
    assert env.session.has_floppy(1)
    assert env.ctrl.insert("df2:" + str(second)) == 2
    assert env.session.has_floppy(2)


def disk_control_insert_bad_spec_test(env, tmp_path):
    adf = tmp_path / "boot.adf"
    _make_adf(adf)
    with pytest.raises(DiskControlError):
        env.ctrl.insert(str(adf))  # no unit
    with pytest.raises(DiskControlError):
        env.ctrl.insert("df0:")  # no image
    with pytest.raises(DiskControlError):
        env.ctrl.insert("df9:" + str(adf))  # unit out of range
    with pytest.raises(DiskControlError):
        env.ctrl.insert("dfx:" + str(adf))  # unit not a number


def disk_control_insert_missing_image_test(env, tmp_path):
    with pytest.raises(DiskControlError):
        env.ctrl.insert("df0:" + str(tmp_path / "ghost.adf"))
    assert not env.session.has_floppy(0)


def disk_control_insert_keeps_disk_on_failure_test(env, tmp_path):
    adf = tmp_path / "boot.adf"
    _make_adf(adf)
    env.ctrl.insert("df0:" + str(adf))
    with pytest.raises(DiskControlError):
        env.ctrl.insert("df0:" + str(tmp_path / "ghost.adf"))
    # the failed insert left the current disk in the drive
    assert env.session.get_backend(0, "trackdisk.device").image == adf


def disk_control_eject_empty_test(env):
    with pytest.raises(DiskControlError):
        env.ctrl.eject("df0")
    with pytest.raises(DiskControlError):
        env.ctrl.eject("df9")


def disk_control_eject_in_use_warning_test(env, tmp_path):
    adf = tmp_path / "boot.adf"
    _make_adf(adf)
    env.ctrl.insert("df0:" + str(adf))
    # an open lock on the unit makes the eject warn (but still succeed)
    env.inject_lock("DF0:sub")
    warnings = env.ctrl.eject("df0")
    assert warnings and "in use" in warnings[0]
    assert not env.session.has_floppy(0)


def disk_control_eject_in_use_file_warning_test(env, tmp_path):
    adf = tmp_path / "boot.adf"
    _make_adf(adf)
    env.ctrl.insert("df0:" + str(adf))
    env.inject_file("DF0:data")
    warnings = env.ctrl.eject("df0")
    assert warnings and "file" in warnings[0]
    assert not env.session.has_floppy(0)


def disk_control_eject_in_use_instance_test(env, tmp_path):
    # a name with a handler instance is checked through the instance directly
    # (no path matching), like a mounted volume
    adf = tmp_path / "boot.adf"
    _make_adf(adf)
    env.ctrl.insert("df0:" + str(adf))
    env.handler_mgr.register("df0", _StubHandler(), kind="volume")
    instance = env.handler_mgr.get_default_instance("df0")
    instance.locks.add(("test", "elsewhere"), SimpleNamespace(ami_path="elsewhere:x"))
    warnings = env.ctrl.eject("df0")
    assert warnings and "in use" in warnings[0]


def disk_control_eject_force_suppresses_warning_test(env, tmp_path):
    adf = tmp_path / "boot.adf"
    _make_adf(adf)
    env.ctrl.insert("df0:" + str(adf))
    env.inject_lock("DF0:sub")
    assert env.ctrl.eject("df0", force=True) == []


def disk_control_dos_list_locks_are_not_in_use_test(env, tmp_path):
    adf = tmp_path / "boot.adf"
    _make_adf(adf)
    env.ctrl.insert("df0:" + str(adf))
    # the root lock the DOS list itself holds is never reported as "in use"
    assert env.ctrl.eject("df0") == []


def disk_control_insert_publishes_node_only_once_test(env, tmp_path):
    first = tmp_path / "a.adf"
    second = tmp_path / "b.adf"
    _make_adf(first)
    _make_adf(second)
    env.ctrl.insert("df0:" + str(first))
    env.ctrl.insert("df0:" + str(second))
    # the second insert swaps the disk but keeps the single DOS node
    assert env.ctrl.list_units()[0] == (0, "DF0", str(second))
    assert env.dos_list.get_device_by_name("DF0") is not None


def disk_control_no_dos_impl_test(tmp_path):
    adf = tmp_path / "boot.adf"
    _make_adf(adf)
    session = DiskSession()
    ctrl = DiskController(session)
    try:
        # without a live dos_impl the insert still swaps the disk, it just
        # does not publish a DOS node
        assert ctrl.insert("df0:" + str(adf)) == 0
        assert session.has_floppy(0)
        assert ctrl.eject("df0") == []
    finally:
        session.close()


def disk_control_num_floppy_drives_limits_units_test(tmp_path):
    adf = tmp_path / "boot.adf"
    _make_adf(adf)
    session = DiskSession(num_floppy_drives=2)
    ctrl = DiskController(session)
    try:
        assert ctrl.list_units() == [(0, "DF0", None), (1, "DF1", None)]
        # DF2/DF3 do not exist when only two drives are configured
        with pytest.raises(DiskControlError):
            ctrl.insert("df2:" + str(adf))
        with pytest.raises(DiskControlError):
            ctrl.eject("df3")
        # the configured drives still work
        assert ctrl.insert("df1:" + str(adf)) == 1
    finally:
        session.close()


def disk_control_num_floppy_drives_zero_test(tmp_path):
    adf = tmp_path / "boot.adf"
    _make_adf(adf)
    session = DiskSession(num_floppy_drives=0)
    ctrl = DiskController(session)
    try:
        assert ctrl.list_units() == []
        with pytest.raises(DiskControlError):
            ctrl.insert("df0:" + str(adf))
        with pytest.raises(DiskControlError):
            ctrl.eject("df0")
    finally:
        session.close()


# ----- runtime scsi attach/detach -----


def _make_rdb_named(path, name):
    raw = RawBlockDevice(str(path), read_only=False, block_bytes=512)
    raw.create(320)
    rdisk = RDisk(raw)
    rdisk.create(DiskGeometry(10, 1, 32), rdb_cyls=1)
    rdisk.add_partition(FSString(name), (1, 9), dos_type=DosType.DOS3)
    raw.flush()
    rdisk.close()
    raw.close()


def disk_control_scsi_attach_publishes_node_test(env, tmp_path):
    image = tmp_path / "disk.hdf"
    _make_rdb_named(image, "DH0")
    assert env.ctrl.attach(str(image)) == 0
    assert env.ctrl.list_scsi_units() == [(0, ("DH0",), str(image))]
    entry = env.dos_list.get_device_by_name("DH0")
    assert entry is not None
    startup = FileSysStartupMsgStruct(env.mem, entry.struct.dol_Startup.val << 2)
    assert startup.fssm_Device.str == "scsi.device"
    assert startup.fssm_Unit.val == 0


def disk_control_scsi_attach_auto_units_test(env, tmp_path):
    first = tmp_path / "a.hdf"
    second = tmp_path / "b.hdf"
    _make_rdb_named(first, "DH0")
    _make_rdb_named(second, "DH1")
    assert env.ctrl.attach(str(first)) == 0
    assert env.ctrl.attach(str(second)) == 1
    assert [unit for unit, _, _ in env.ctrl.list_scsi_units()] == [0, 1]


def disk_control_scsi_attach_pinned_unit_test(env, tmp_path):
    image = tmp_path / "disk.hdf"
    _make_rdb_named(image, "DH0")
    assert env.ctrl.attach(str(image) + "?unit=2") == 2
    assert [unit for unit, _, _ in env.ctrl.list_scsi_units()] == [2]


def disk_control_scsi_detach_by_unit_test(env, tmp_path):
    image = tmp_path / "disk.hdf"
    _make_rdb_named(image, "DH0")
    env.ctrl.attach(str(image))
    assert env.ctrl.detach("0") == []
    assert env.ctrl.list_scsi_units() == []
    assert env.dos_list.get_device_by_name("DH0") is None


def disk_control_scsi_detach_by_dos_name_test(env, tmp_path):
    image = tmp_path / "disk.hdf"
    _make_rdb_named(image, "DH0")
    env.ctrl.attach(str(image))
    # both the scsiN form and the published DOS name resolve to the unit
    assert env.ctrl.detach("DH0:") == []
    assert env.dos_list.get_device_by_name("DH0") is None


def disk_control_scsi_detach_unknown_test(env):
    with pytest.raises(DiskControlError):
        env.ctrl.detach("0")
    with pytest.raises(DiskControlError):
        env.ctrl.detach("NOPE")


def disk_control_scsi_attach_missing_image_test(env, tmp_path):
    with pytest.raises(DiskControlError):
        env.ctrl.attach(str(tmp_path / "ghost.hdf"))
    assert env.ctrl.list_scsi_units() == []


def disk_control_scsi_attach_rollback_on_duplicate_name_test(env, tmp_path):
    first = tmp_path / "a.hdf"
    second = tmp_path / "b.hdf"
    _make_rdb_named(first, "DH0")
    _make_rdb_named(second, "DH0")
    env.ctrl.attach(str(first))
    # a second unit with the same explicit partition name cannot be published
    with pytest.raises(DiskControlError):
        env.ctrl.attach(str(second))
    # the failed attach left no half-attached unit behind
    assert [unit for unit, _, _ in env.ctrl.list_scsi_units()] == [0]
    assert env.dos_list.get_device_by_name("DH0") is not None


def disk_control_scsi_detach_in_use_warning_test(env, tmp_path):
    image = tmp_path / "disk.hdf"
    _make_rdb_named(image, "DH0")
    env.ctrl.attach(str(image))
    env.inject_lock("DH0:sub")
    warnings = env.ctrl.detach("0")
    assert warnings and "in use" in warnings[0]
    assert env.ctrl.list_scsi_units() == []
    assert env.dos_list.get_device_by_name("DH0") is None


def disk_control_scsi_detach_force_suppresses_warning_test(env, tmp_path):
    image = tmp_path / "disk.hdf"
    _make_rdb_named(image, "DH0")
    env.ctrl.attach(str(image))
    env.inject_lock("DH0:sub")
    assert env.ctrl.detach("0", force=True) == []
    assert env.ctrl.list_scsi_units() == []


def disk_control_scsi_no_dos_impl_test(tmp_path):
    image = tmp_path / "disk.hdf"
    _make_rdb_named(image, "DH0")
    session = DiskSession()
    ctrl = DiskController(session)
    try:
        # without a live dos_impl the attach still registers the unit, it just
        # does not publish a DOS node
        assert ctrl.attach(str(image)) == 0
        assert session.has_scsi_unit(0)
        assert ctrl.detach("0") == []
    finally:
        session.close()


def disk_control_scsi_disabled_test(tmp_path):
    image = tmp_path / "disk.hdf"
    _make_rdb_named(image, "DH0")
    session = DiskSession(scsi_device=False)
    ctrl = DiskController(session)
    try:
        with pytest.raises(DiskControlError, match="disabled"):
            ctrl.attach(str(image))
        with pytest.raises(DiskControlError, match="disabled"):
            ctrl.detach("0")
    finally:
        session.close()
