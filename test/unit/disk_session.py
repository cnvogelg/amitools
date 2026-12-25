from unittest.mock import MagicMock
from types import SimpleNamespace
import os

import pytest

import amitools.fs.dostype as DosType
from amitools.fs.fs_string import FSString
from amitools.fs.blkdev.adf_block_device import ADFBlockDevice
from amitools.fs.blkdev.disk_geometry import DiskGeometry
from amitools.fs.blkdev.raw_block_device import RawBlockDevice
from amitools.fs.block.rdb.rd_block import RDBlock
from amitools.fs.rdb.rdisk import RDisk
from amitools.vamos.disk import DiskImage, DiskSession, EmptyFloppy
from amitools.vamos.disk import backend as backend_module
from amitools.vamos.lib.dos.dos_list import DosList
from amitools.vamos.libstructs import FileSysStartupMsgStruct
from amitools.vamos.machine.mock import MockMemory
from amitools.vamos.mem import MemoryAlloc


def _make_adf(path, dos_type=DosType.DOS3):
    adf = ADFBlockDevice(str(path))
    adf.create()
    adf.close()


def _dos_impl():
    mem = MockMemory(size_kib=64)
    alloc = MemoryAlloc(mem)
    dos_list = DosList(None, None, mem, alloc)
    dos = SimpleNamespace(
        alloc=alloc, dos_list=dos_list, update_dos_list_head=lambda: None, mem=mem
    )
    return dos, dos_list


def _make_rdb(path, driver=None):
    raw = RawBlockDevice(str(path), read_only=False, block_bytes=512)
    raw.create(320)
    rdisk = RDisk(raw)
    rdisk.create(DiskGeometry(10, 1, 32), rdb_cyls=1)
    rdisk.add_partition(FSString("DH0"), (1, 9), dos_type=DosType.DOS3)
    if driver is not None:
        assert rdisk.add_filesystem(driver, dos_type=DosType.DOS3)
    raw.flush()
    rdisk.close()
    raw.close()


def disk_session_from_config_read_only_test():
    # every disk is read-only unless a per-disk ?rw overrides it
    session = DiskSession.from_config({"disks": []})
    assert session.default_read_only is True
    # an object-style config is accepted too
    cfg = SimpleNamespace(disks=[])
    session = DiskSession.from_config(cfg)
    assert session.default_read_only is True


def disk_image_exposes_partition_driver_test(tmp_path):
    data = bytes(range(256)) * 5
    image_path = tmp_path / "disk.hdf"
    _make_rdb(image_path, driver=data)
    image = DiskImage(image_path).open()
    part = image.partitions[0]
    # the RDB driver for the partition's DOS type round-trips ...
    assert part.driver_data == data
    # ... and its global_vec (stored as 0xFFFFFFFF) is signed
    assert part.driver_globvec == -1
    image.close()


def disk_image_partition_without_driver_test(tmp_path):
    image_path = tmp_path / "disk.hdf"
    _make_rdb(image_path)  # no filesystem stored
    image = DiskImage(image_path).open()
    part = image.partitions[0]
    assert part.driver_data is None
    assert part.driver_globvec is None
    image.close()


def disk_image_opens_whole_rdb_test(tmp_path):
    image_path = tmp_path / "disk.hdf"
    _make_rdb(image_path)

    image = DiskImage(image_path)
    image.open()

    assert image.read_only is True
    assert image.block_size == 512
    assert image.total_blocks == 320
    assert (image.cyls, image.heads, image.secs) == (10, 1, 32)
    assert image.read_blocks(0)[:4] == b"RDSK"
    assert [(part.name, part.index) for part in image.partitions] == [("DH0", 0)]
    assert image.partitions[0].dos_env.low_cyl == 1
    assert image.partitions[0].dos_env.high_cyl == 9

    image.close()
    assert image.is_open is False


def disk_image_checks_ranges_and_write_protection_test(tmp_path):
    image_path = tmp_path / "disk.hdf"
    _make_rdb(image_path)
    image = DiskImage(image_path).open()

    assert len(image.read_blocks(319)) == 512
    with pytest.raises(ValueError, match="exceeds"):
        image.read_blocks(319, 2)
    with pytest.raises(ValueError, match="negative"):
        image.read_blocks(-1)
    with pytest.raises(PermissionError, match="read-only"):
        image.write_blocks(10, b"\0" * 512)

    image.close()


def disk_image_rejects_geometry_larger_than_host_image_test(tmp_path):
    image_path = tmp_path / "disk.hdf"
    _make_rdb(image_path)
    raw = RawBlockDevice(str(image_path), read_only=False, block_bytes=512)
    raw.open()
    rdisk = RDisk(raw)
    assert rdisk.open()
    rdisk.rdb.phy_drv.cyls = 20
    rdisk.rdb.write()
    raw.flush()
    rdisk.close()
    raw.close()

    with pytest.raises(IOError, match="geometry exceeds"):
        DiskImage(image_path).open()


def disk_image_finds_rdb_in_first_sixteen_blocks_test(tmp_path):
    image_path = tmp_path / "disk.hdf"
    _make_rdb(image_path)
    raw = RawBlockDevice(str(image_path), read_only=False, block_bytes=512)
    raw.open()
    raw.write_block(15, raw.read_block(0))
    raw.write_block(0, b"\0" * 512)
    raw.flush()
    raw.close()

    image = DiskImage(image_path).open()
    assert image.rdb_block == 15
    assert [part.name for part in image.partitions] == ["DH0"]
    image.close()


@pytest.mark.parametrize("read_only", [True, False])
def disk_image_holds_exclusive_host_lock_test(tmp_path, read_only):
    image_path = tmp_path / "disk.hdf"
    _make_rdb(image_path)
    first = DiskImage(image_path, read_only=read_only).open()
    second = DiskImage(image_path, read_only=read_only)

    assert first.exclusive is True
    with pytest.raises(IOError, match="exclusively lock"):
        second.open()
    assert first.read_blocks(0)[:4] == b"RDSK"
    assert first.read_blocks(319) == b"\0" * 512
    if not read_only:
        first.write_blocks(319, b"\xa5" * 512)
        assert first.read_blocks(319) == b"\xa5" * 512

    first.close()
    assert first.exclusive is False
    second.open()
    second.close()


def disk_image_releases_lock_when_failed_backend_close_raises_test(
    tmp_path, monkeypatch
):
    image = DiskImage(tmp_path / "disk.hdf")
    image.host_lock = MagicMock()
    raw = MagicMock()
    raw.close.side_effect = IOError("close failed")
    image._open_raw = MagicMock(return_value=raw)
    monkeypatch.setattr(RDBlock, "find", MagicMock(return_value=None))

    with pytest.raises(IOError, match="no RDB"):
        image.open()

    raw.close.assert_called_once_with()
    image.host_lock.release.assert_called_once_with()


def disk_session_per_disk_read_write_test(tmp_path):
    adf = tmp_path / "floppy.adf"
    _make_adf(adf)

    # the global default is read-only ...
    session = DiskSession([adf]).open()
    try:
        assert session.get_backend(0).read_only is True
    finally:
        session.close()

    # ... ?rw overrides it for that one disk
    session = DiskSession([str(adf) + "?rw"]).open()
    try:
        assert session.get_backend(0).read_only is False
    finally:
        session.close()

    # a read-write default can be overridden back with ?ro
    session = DiskSession([str(adf) + "?ro"], read_only=False).open()
    try:
        assert session.get_backend(0).read_only is True
    finally:
        session.close()


def disk_session_raw_device_name_test(tmp_path):
    adf = tmp_path / "floppy.adf"
    _make_adf(adf)
    dos, dos_list = _dos_impl()
    session = DiskSession([str(adf) + "?name=DF0"]).open()
    try:
        session.install_dos(dos)
        device = dos_list.get_device_by_name("DF0")
        assert device is not None
        assert device.struct.dol_Task.aptr == 0
    finally:
        session.close()


def disk_session_raw_default_device_name_test(tmp_path):
    adf = tmp_path / "my floppy.adf"
    _make_adf(adf)
    dos, dos_list = _dos_impl()
    session = DiskSession([adf]).open()
    try:
        assert session.get_backend(0).dos_devices()[0].name == "my_floppy"
        session.install_dos(dos)
        assert dos_list.get_device_by_name("my_floppy") is not None
    finally:
        session.close()


def disk_session_raw_default_name_collision_test(tmp_path):
    first = tmp_path / "a" / "floppy.adf"
    second = tmp_path / "b" / "floppy.adf"
    first.parent.mkdir()
    second.parent.mkdir()
    _make_adf(first)
    _make_adf(second)
    dos, dos_list = _dos_impl()
    session = DiskSession([first, second]).open()
    try:
        session.install_dos(dos)
        assert dos_list.get_device_by_name("floppy") is not None
        assert dos_list.get_device_by_name("floppy1") is not None
    finally:
        session.close()


def disk_session_raw_explicit_name_collision_test(tmp_path):
    first = tmp_path / "a" / "floppy.adf"
    second = tmp_path / "b" / "floppy.adf"
    first.parent.mkdir()
    second.parent.mkdir()
    _make_adf(first)
    _make_adf(second)
    dos, dos_list = _dos_impl()
    session = DiskSession([str(first) + "?name=DF0", str(second) + "?name=DF0"]).open()
    try:
        with pytest.raises(ValueError, match="duplicate DOS device name"):
            session.install_dos(dos)
    finally:
        session.close()


def disk_session_dos_devices_raw_vs_rdb_test(tmp_path):
    adf = tmp_path / "floppy.adf"
    _make_adf(adf)
    rdb = tmp_path / "disk.hdf"
    _make_rdb(rdb)

    raw = DiskSession([adf]).open()
    try:
        devices = raw.get_backend(0).dos_devices()
        assert len(devices) == 1
        assert devices[0].name == "floppy"
    finally:
        raw.close()

    image = DiskSession([rdb]).open()
    try:
        devices = image.get_backend(0).dos_devices()
        assert [d.name for d in devices] == ["DH0"]
        assert devices[0].explicit_name is True
    finally:
        image.close()


def disk_session_assigns_units_and_closes_owned_backends_test():
    first = MagicMock()
    second = MagicMock()
    session = DiskSession()

    assert session.add_backend(first, owned=True) == 0
    assert session.add_backend(second, owned=True) == 1
    session.open()

    first.open.assert_called_once_with()
    second.open.assert_called_once_with()
    assert session.get_backend(0) is first
    assert session.get_backend(1) is second

    session.close()
    first.close.assert_called_once_with()
    second.close.assert_called_once_with()


def disk_session_closes_partial_open_on_failure_test():
    first = MagicMock()
    second = MagicMock()
    second.open.side_effect = IOError("broken image")
    session = DiskSession()
    session.add_backend(first, owned=True)
    session.add_backend(second, owned=True)

    with pytest.raises(IOError, match="broken image"):
        session.open()

    first.close.assert_called_once_with()
    second.close.assert_not_called()
    session.close()
    first.close.assert_called_once_with()
    second.close.assert_not_called()


@pytest.mark.parametrize("detached", [False, True])
def disk_session_releases_owned_dos_allocations_test(tmp_path, detached):
    image_path = tmp_path / "disk.hdf"
    _make_rdb(image_path)
    mem = MockMemory(size_kib=64)
    alloc = MemoryAlloc(mem)
    dos_list = DosList(None, None, mem, alloc)
    dos = SimpleNamespace(
        alloc=alloc, dos_list=dos_list, update_dos_list_head=lambda: None
    )
    session = DiskSession([image_path]).open()
    try:
        free_before = alloc.get_free_bytes()
        session.install_dos(dos)
        entry = dos_list.get_entry_by_name("DH0")
        assert entry is not None
        if detached:
            assert dos_list.remove_entry(entry)
        session.release_dos(dos)
        dos_list.free_list()
        assert alloc.get_free_bytes() == free_before
        session.release_dos(dos)
    finally:
        session.close()


def disk_session_add_floppy_assigns_df_units_test(tmp_path):
    first = tmp_path / "a.adf"
    second = tmp_path / "b.adf"
    _make_adf(first)
    _make_adf(second)
    session = DiskSession()
    try:
        assert session.add_floppy(first) == 0
        assert session.add_floppy(second) == 1
        assert session.get_units("trackdisk.device") == (0, 1)
        assert session.get_backend(0, "trackdisk.device").dos_devices()[0].name == "DF0"
        assert session.get_backend(1, "trackdisk.device").dos_devices()[0].name == "DF1"
        # scsi units stay a separate namespace
        assert session.get_units("scsi.device") == ()
        assert session.get_devices() == ("trackdisk.device",)
    finally:
        session.close()


def disk_session_floppy_smallest_free_unit_test(tmp_path):
    first = tmp_path / "a.adf"
    second = tmp_path / "b.adf"
    third = tmp_path / "c.adf"
    for path in (first, second, third):
        _make_adf(path)
    session = DiskSession()
    try:
        assert session.add_floppy(first) == 0
        assert session.add_floppy(str(second) + "?unit=2") == 2
        # the explicit unit 2 is reserved, so the next auto unit is 1
        assert session.add_floppy(third) == 1
    finally:
        session.close()


def disk_session_floppy_and_disk_share_unit_numbers_test(tmp_path):
    adf = tmp_path / "floppy.adf"
    hdf = tmp_path / "disk.hdf"
    _make_adf(adf)
    _make_rdb(hdf)
    session = DiskSession([hdf])
    try:
        session.add_floppy(adf)
        assert session.get_units("scsi.device") == (0,)
        assert session.get_units("trackdisk.device") == (0,)
        assert session.get_backend(0, "scsi.device") is not session.get_backend(
            0, "trackdisk.device"
        )
    finally:
        session.close()


def disk_session_floppy_unit_range_test(tmp_path):
    adf = tmp_path / "floppy.adf"
    _make_adf(adf)
    session = DiskSession()
    with pytest.raises(ValueError, match="out of range"):
        session.add_floppy(str(adf) + "?unit=4")


def disk_session_floppy_duplicate_unit_test(tmp_path):
    first = tmp_path / "a.adf"
    second = tmp_path / "b.adf"
    _make_adf(first)
    _make_adf(second)
    session = DiskSession()
    session.add_floppy(str(first) + "?unit=0")
    with pytest.raises(ValueError, match="already configured"):
        session.add_floppy(str(second) + "?unit=0")


def disk_session_floppy_dos_device_test(tmp_path):
    adf = tmp_path / "workbench.adf"
    _make_adf(adf)
    dos, dos_list = _dos_impl()
    session = DiskSession.from_config({"floppies": [str(adf)]}).open()
    try:
        assert session.get_backend(0, "trackdisk.device") is not None
        session.install_dos(dos)
        entry = dos_list.get_device_by_name("DF0")
        assert entry is not None
        assert entry.struct.dol_Task.aptr == 0
        startup = FileSysStartupMsgStruct(dos.mem, entry.struct.dol_Startup.val << 2)
        assert startup.fssm_Device.str == "trackdisk.device"
        assert startup.fssm_Unit.val == 0
    finally:
        session.close()


def disk_session_floppy_name_override_test(tmp_path):
    adf = tmp_path / "workbench.adf"
    _make_adf(adf)
    session = DiskSession()
    try:
        unit = session.add_floppy(str(adf) + "?name=FLOPPY")
        assert unit == 0
        assert (
            session.get_backend(0, "trackdisk.device").dos_devices()[0].name == "FLOPPY"
        )
    finally:
        session.close()


def disk_session_insert_eject_floppy_test(tmp_path):
    first = tmp_path / "a.adf"
    second = tmp_path / "b.adf"
    _make_adf(first)
    _make_adf(second)
    session = DiskSession()
    try:
        # every trackdisk unit exists, but starts empty
        assert session.floppy_units() == (0, 1, 2, 3)
        assert session.has_floppy(0) is False
        assert session.get_change_num(0) == 0

        assert session.insert_floppy(0, first) == 0
        assert session.has_floppy(0) is True
        assert session.get_change_num(0) == 1
        assert session.get_backend(0, "trackdisk.device").image == first

        # re-inserting swaps the disk and advances the change counter
        session.insert_floppy(0, second)
        assert session.get_change_num(0) == 2
        assert session.get_backend(0, "trackdisk.device").image == second

        session.eject_floppy(0)
        assert session.has_floppy(0) is False
        assert session.get_change_num(0) == 3
        assert session.get_backend(0, "trackdisk.device") is None
    finally:
        session.close()


def disk_session_insert_floppy_read_write_test(tmp_path):
    ro = tmp_path / "ro.adf"
    rw = tmp_path / "rw.adf"
    _make_adf(ro)
    _make_adf(rw)
    session = DiskSession()
    try:
        session.insert_floppy(0, ro)
        assert session.get_backend(0, "trackdisk.device").read_only is True
        session.insert_floppy(0, str(rw) + "?rw")
        assert session.get_backend(0, "trackdisk.device").read_only is False
    finally:
        session.close()


def disk_session_empty_floppy_backend_test():
    session = DiskSession()
    backend = session.get_trackdisk_backend(0)
    assert isinstance(backend, EmptyFloppy)
    assert backend.has_disk is False
    # the same empty backend is served again (stable identity)
    assert session.get_trackdisk_backend(0) is backend
    # only a unit outside 0..3 is unknown
    assert session.get_trackdisk_backend(4) is None
    assert session.get_trackdisk_backend(-1) is None


def disk_session_floppy_unit_bounds_test(tmp_path):
    adf = tmp_path / "floppy.adf"
    _make_adf(adf)
    session = DiskSession()
    try:
        with pytest.raises(ValueError, match="out of range"):
            session.insert_floppy(4, adf)
        with pytest.raises(ValueError, match="no disk"):
            session.eject_floppy(0)
    finally:
        session.close()


def disk_session_add_dos_unit_test(tmp_path):
    adf = tmp_path / "workbench.adf"
    _make_adf(adf)
    dos, dos_list = _dos_impl()
    session = DiskSession()
    try:
        session.insert_floppy(0, adf)
        assert session.add_dos_unit(dos, 0) == "DF0"
        entry = dos_list.get_device_by_name("DF0")
        assert entry is not None
        startup = FileSysStartupMsgStruct(dos.mem, entry.struct.dol_Startup.val << 2)
        assert startup.fssm_Device.str == "trackdisk.device"
        assert startup.fssm_Unit.val == 0
        # a node is only published once
        assert session.add_dos_unit(dos, 0) is None
    finally:
        session.close()


@pytest.mark.parametrize("read_only", [True, False])
def disk_image_windows_lock_does_not_overlap_data_test(
    tmp_path, monkeypatch, read_only
):
    image_path = tmp_path / "disk.hdf"
    _make_rdb(image_path)
    image_size = image_path.stat().st_size
    locks = {}

    def locking(fd, operation, length):
        offset = os.lseek(fd, 0, os.SEEK_CUR)
        if operation == 1:
            if locks:
                raise PermissionError("already locked")
            locks[fd] = (offset, length)
        else:
            assert locks.pop(fd) == (offset, length)

    monkeypatch.setattr(backend_module, "fcntl", None)
    monkeypatch.setattr(
        backend_module,
        "msvcrt",
        SimpleNamespace(LK_NBLCK=1, LK_UNLCK=2, locking=locking),
    )
    read_block = RawBlockDevice.read_block

    def read(self, block, num_blks=1):
        start = block * self.block_bytes
        end = start + num_blks * self.block_bytes
        for offset, length in locks.values():
            if start < offset + length and offset < end:
                raise PermissionError("read overlaps mandatory lock")
        return read_block(self, block, num_blks)

    monkeypatch.setattr(RawBlockDevice, "read_block", read)
    first = DiskImage(image_path, read_only=read_only).open()
    second = DiskImage(image_path, read_only=read_only)
    try:
        assert first.read_blocks(0)[:4] == b"RDSK"
        assert first.read_blocks(319) == b"\0" * 512
        assert list(locks.values()) == [(image_size, 1)]
        with pytest.raises(IOError, match="exclusively lock"):
            second.open()
    finally:
        first.close()
    assert locks == {}
    second.open()
    second.close()
    assert locks == {}
    assert image_path.stat().st_size == image_size


def disk_session_num_floppy_drives_default_test():
    session = DiskSession()
    try:
        assert session.num_floppy_drives == 4
        assert session.floppy_units() == (0, 1, 2, 3)
    finally:
        session.close()


def disk_session_num_floppy_drives_reduces_units_test(tmp_path):
    adf = tmp_path / "floppy.adf"
    _make_adf(adf)
    session = DiskSession(num_floppy_drives=2)
    try:
        assert session.floppy_units() == (0, 1)
        assert session.get_trackdisk_backend(1) is not None
        # DF2 is outside the configured drives
        assert session.get_trackdisk_backend(2) is None
        assert session.get_backend(2, "trackdisk.device") is None
        with pytest.raises(ValueError, match="out of range"):
            session.insert_floppy(2, adf)
        with pytest.raises(ValueError, match="out of range"):
            session.add_floppy(str(adf) + "?unit=2")
        # the configured units still work
        assert session.insert_floppy(1, adf) == 1
    finally:
        session.close()


def disk_session_num_floppy_drives_zero_test(tmp_path):
    adf = tmp_path / "floppy.adf"
    _make_adf(adf)
    session = DiskSession(num_floppy_drives=0)
    try:
        assert session.num_floppy_drives == 0
        assert session.floppy_units() == ()
        assert session.get_trackdisk_backend(0) is None
        with pytest.raises(ValueError, match="no floppy drives"):
            session.add_floppy(adf)
    finally:
        session.close()


@pytest.mark.parametrize("num", [-1, 5, True, "2"])
def test_disk_session_num_floppy_drives_invalid(num):
    with pytest.raises(ValueError):
        DiskSession(num_floppy_drives=num)


def test_disk_session_from_config_num_floppy_drives():
    session = DiskSession.from_config({"num_floppy_drives": 2})
    try:
        assert session.num_floppy_drives == 2
        assert session.floppy_units() == (0, 1)
    finally:
        session.close()
    # a missing key keeps the default of four drives
    session = DiskSession.from_config({"disks": [], "floppies": []})
    try:
        assert session.num_floppy_drives == 4
    finally:
        session.close()
    session = DiskSession.from_config(None)
    try:
        assert session.num_floppy_drives == 4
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


class _FakeLibMgr:
    def __init__(self):
        self.impls = {}

    def add_impl_cls(self, name, impl_cls):
        self.impls[name] = impl_cls

    def remove_impl_cls(self, name):
        self.impls.pop(name, None)


class _FakeSLM:
    def __init__(self):
        self.lib_mgr = _FakeLibMgr()


def disk_session_scsi_device_default_test():
    session = DiskSession()
    try:
        assert session.scsi_device is True
    finally:
        session.close()


def disk_session_installs_scsi_device_always_test():
    # scsi.device is installed even with no units, so attach works cold
    session = DiskSession()
    try:
        slm = _FakeSLM()
        session.install_devices(slm)
        assert "scsi.device" in slm.lib_mgr.impls
        assert "trackdisk.device" in slm.lib_mgr.impls
    finally:
        session.close()


def disk_session_no_scsi_device_removes_it_test():
    session = DiskSession(scsi_device=False)
    try:
        slm = _FakeSLM()
        session.install_devices(slm)
        assert "scsi.device" not in slm.lib_mgr.impls
        assert "trackdisk.device" in slm.lib_mgr.impls
    finally:
        session.close()


def disk_session_attach_detach_disk_test(tmp_path):
    first = tmp_path / "a.hdf"
    second = tmp_path / "b.hdf"
    _make_rdb_named(first, "DH0")
    _make_rdb_named(second, "DH1")
    session = DiskSession()
    try:
        assert session.scsi_units() == ()
        assert session.has_scsi_unit(0) is False

        assert session.attach_disk(first) == 0
        assert session.has_scsi_unit(0) is True
        assert session.get_backend(0, "scsi.device").image == first
        assert session.attach_disk(second) == 1
        assert session.scsi_units() == (0, 1)

        session.detach_disk(0)
        assert session.has_scsi_unit(0) is False
        assert session.get_backend(0, "scsi.device") is None
        assert session.scsi_units() == (1,)
    finally:
        session.close()


def disk_session_attach_pinned_unit_test(tmp_path):
    first = tmp_path / "a.hdf"
    second = tmp_path / "b.hdf"
    _make_rdb_named(first, "DH0")
    _make_rdb_named(second, "DH1")
    session = DiskSession()
    try:
        assert session.attach_disk(str(first) + "?unit=2") == 2
        # the pinned unit is reserved, so the next auto unit is 0
        assert session.attach_disk(second) == 0
        with pytest.raises(ValueError, match="already configured"):
            session.attach_disk(str(first) + "?unit=2")
    finally:
        session.close()


def disk_session_attach_disabled_test(tmp_path):
    first = tmp_path / "a.hdf"
    _make_rdb_named(first, "DH0")
    session = DiskSession(scsi_device=False)
    try:
        with pytest.raises(ValueError, match="disabled"):
            session.attach_disk(first)
    finally:
        session.close()


def disk_session_detach_unknown_unit_test():
    session = DiskSession()
    try:
        with pytest.raises(ValueError, match="no disk"):
            session.detach_disk(0)
    finally:
        session.close()


def disk_session_remove_dos_unit_test(tmp_path):
    first = tmp_path / "a.hdf"
    second = tmp_path / "b.hdf"
    _make_rdb_named(first, "DH0")
    _make_rdb_named(second, "DH1")
    dos, dos_list = _dos_impl()
    session = DiskSession()
    try:
        session.attach_disk(first)
        session.attach_disk(second)
        session.add_dos_unit(dos, 0, "scsi.device")
        session.add_dos_unit(dos, 1, "scsi.device")
        assert session.dos_unit_names(0, "scsi.device") == ("DH0",)
        assert session.dos_unit_names(1, "scsi.device") == ("DH1",)
        assert session.find_scsi_unit_by_dos_name("DH1") == 1
        assert session.find_scsi_unit_by_dos_name("dh0:") == 0
        assert session.find_scsi_unit_by_dos_name("nope") is None

        # removing one unit's node leaves the other intact
        session.remove_dos_unit(dos, 0, "scsi.device")
        assert dos_list.get_device_by_name("DH0") is None
        assert dos_list.get_device_by_name("DH1") is not None
        assert session.dos_unit_names(0, "scsi.device") == ()
        # removing an already-removed unit is a no-op
        session.remove_dos_unit(dos, 0, "scsi.device")
    finally:
        session.close()


def test_disk_session_scsi_device_invalid():
    with pytest.raises(ValueError):
        DiskSession(scsi_device="yes")


def test_disk_session_from_config_scsi_device():
    session = DiskSession.from_config({"scsi_device": False})
    try:
        assert session.scsi_device is False
    finally:
        session.close()
    session = DiskSession.from_config(None)
    try:
        assert session.scsi_device is True
    finally:
        session.close()


def test_disk_session_from_config_disks_need_scsi_device():
    with pytest.raises(ValueError, match="scsi.device"):
        DiskSession.from_config({"disks": ["a.hdf"], "scsi_device": False})
