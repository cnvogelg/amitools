"""ADFS handler (``adfs``) tests.

The shared handler contract lives in :mod:`handler_contract` and runs here
against :class:`AdfsHandler` via ``TestAdfsContract``. Only behavior specific
to the ADFS handler is asserted in this module.
"""

from types import SimpleNamespace

import pytest
from handler_contract import HandlerContract, expect_error, make_file

from amitools.fs import dostype
from amitools.fs.adfs_volume import ADFSVolume
from amitools.fs.fs_string import FSString
from amitools.fs.blkdev.adf_block_device import ADFBlockDevice
from amitools.fs.blkdev.disk_geometry import DiskGeometry
from amitools.fs.blkdev.hdf_block_device import HDFBlockDevice
from amitools.fs.blkdev.part_block_device import PartBlockDevice
from amitools.fs.blkdev.raw_block_device import RawBlockDevice
from amitools.fs.rdb.rdisk import RDisk
from amitools.vamos.handler import (
    MODE_NEWFILE,
    MODE_READWRITE,
    AdfsHandler,
    open_adfs_blkdev,
)


def make_handler(path, name="work", dos_type=dostype.DOS0):
    """build a fresh ADFS volume in an image and open a handler on it"""
    blkdev = ADFBlockDevice(str(path))
    blkdev.create()
    volume = ADFSVolume(blkdev)
    volume.create(FSString(name), dos_type=dos_type)
    return AdfsHandler(name, blkdev)


def write_file(h, path, data, mode=MODE_NEWFILE):
    fh = h.find_output(path, mode)
    assert h.write(fh, data) == len(data)
    h.end(fh)


def read_file(h, path):
    fh = h.find_input(path)
    data = h.read(fh, -1)
    h.end(fh)
    return data


@pytest.fixture
def env(tmp_path):
    handler = make_handler(tmp_path / "work.adf")
    counter = [0]

    def new_handler(name):
        counter[0] += 1
        return make_handler(tmp_path / ("other%d.adf" % counter[0]), name)

    return SimpleNamespace(kind="adfs", h=handler, new_handler=new_handler)


class TestAdfsContract(HandlerContract):
    def set_owner_test(self, env):
        h = env.h
        # ADFS stores a 16-bit uid (high) and gid (low) on every entry
        make_file(h, "f", b"x")
        h.set_owner(h.locate_object(""), "f", 0x12345678)
        info = h.examine_object(h.locate_object("f"))
        assert info.owner_uid == 0x1234
        assert info.owner_gid == 0x5678
        # a fresh entry has no owner
        make_file(h, "g", b"x")
        info = h.examine_object(h.locate_object("g"))
        assert info.owner_uid == 0
        assert info.owner_gid == 0
        # a missing object fails
        expect_error(205, h.set_owner, h.locate_object(""), "gone", 0)


# ----- ADFS-specific behavior -----


def handler_adfs_protect_comment_date_test(tmp_path):
    h = make_handler(tmp_path / "work.adf")
    write_file(h, "f", b"x")
    h.set_protect("f", 0x123)
    h.set_comment("f", "hello")
    h.set_date("f", 1000000000)
    info = h.examine_object(h.locate_object("f"))
    # ADFS stores the exact protection mask, the comment and the date
    assert info.protection == 0x123
    assert info.comment == "hello"
    assert info.date == 1000000000
    # missing objects fail
    expect_error(205, h.set_protect, "gone", 0)
    expect_error(205, h.set_comment, "gone", "x")
    expect_error(205, h.set_date, "gone", 0)


def handler_adfs_owner_test(tmp_path):
    h = make_handler(tmp_path / "work.adf")
    write_file(h, "f", b"x")
    # set_owner packs uid in the high 16 bits and gid in the low 16
    h.set_owner(h.locate_object(""), "f", 0x00C8_00C9)
    info = h.examine_object(h.locate_object("f"))
    assert info.owner_uid == 0xC8
    assert info.owner_gid == 0xC9
    # examine_fh reports the same owner
    fh = h.find_input("f")
    info = h.examine_fh(fh)
    assert (info.owner_uid, info.owner_gid) == (0xC8, 0xC9)
    h.end(fh)
    # it survives a close/reopen of the volume
    path = tmp_path / "reopen.adf"
    h2 = make_handler(path)
    write_file(h2, "f", b"x")
    h2.set_owner(h2.locate_object(""), "f", 0x1234_5678)
    h2.shutdown()
    blkdev = ADFBlockDevice(str(path), read_only=True)
    blkdev.open()
    vol = ADFSVolume(blkdev)
    vol.open()
    node = vol.get_path_name(FSString("f"))
    assert node.meta_info.get_owner_uid() == 0x1234
    assert node.meta_info.get_owner_gid() == 0x5678
    vol.close()
    blkdev.close()
    # a missing object fails
    expect_error(205, h.set_owner, h.locate_object(""), "gone", 0)


def handler_adfs_rename_onto_existing_test(tmp_path):
    h = make_handler(tmp_path / "work.adf")
    write_file(h, "a", b"A")
    write_file(h, "b", b"B")
    # ADFS rejects renaming onto an existing object instead of overwriting
    expect_error(203, h.rename_object, "a", "b")


def handler_adfs_create_dir_missing_parent_test(tmp_path):
    h = make_handler(tmp_path / "work.adf")
    # the parent must exist
    expect_error(205, h.create_dir, "missing/sub")


def handler_adfs_rename_directory_with_children_test(tmp_path):
    h = make_handler(tmp_path / "work.adf")
    h.create_dir("d")
    write_file(h, "d/x", b"q")
    h.rename_object("d", "e")
    assert h.examine_object(h.locate_object("e")).is_dir
    assert read_file(h, "e/x") == b"q"
    expect_error(205, h.locate_object, "d")


def handler_adfs_disk_full_test(tmp_path):
    blkdev = HDFBlockDevice(str(tmp_path / "small.hdf"))
    blkdev.create(DiskGeometry(1, 1, 32))
    volume = ADFSVolume(blkdev)
    volume.create(FSString("work"))
    h = AdfsHandler("work", blkdev)
    fh = h.find_output("big", MODE_NEWFILE)
    h.write(fh, b"x" * 20000)
    # the write-back cannot find enough blocks
    expect_error(221, h.end, fh)


def handler_adfs_write_protected_test(tmp_path):
    path = tmp_path / "work.adf"
    blkdev = ADFBlockDevice(str(path))
    blkdev.create()
    volume = ADFSVolume(blkdev)
    volume.create(FSString("work"))
    volume.close()
    blkdev.close()
    # reopen the image read-only
    blkdev = ADFBlockDevice(str(path), read_only=True)
    blkdev.open()
    h = AdfsHandler("work", blkdev, read_only=True)
    assert h.read_only
    expect_error(223, h.create_dir, "x")
    expect_error(223, h.delete_object, "x")
    expect_error(223, h.find_output, "f")
    expect_error(223, h.rename_object, "a", "b")
    expect_error(223, h.set_protect, "f", 0)
    expect_error(223, h.set_comment, "f", "c")
    expect_error(223, h.set_date, "f", 0)
    expect_error(223, h.set_owner, None, "f", 0)
    # reading is still allowed
    info = h.examine_object(h.locate_object(""))
    assert info.is_dir


def handler_adfs_fh_from_lock_readwrite_test(tmp_path):
    h = make_handler(tmp_path / "work.adf")
    write_file(h, "f", b"abc")
    fh = h.fh_from_lock(h.locate_object("f"), MODE_READWRITE)
    assert h.read(fh, 3) == b"abc"
    h.seek(fh, 0, 0)
    h.write(fh, b"XYZ")
    h.end(fh)
    assert read_file(h, "f") == b"XYZ"


def handler_adfs_rename_disk_test(tmp_path):
    h = make_handler(tmp_path / "work.adf")
    h.rename_disk("newvol")
    assert h.name == "newvol"
    # the volume itself is relabeled
    assert h.volume.get_volume_name().get_unicode() == "newvol"
    assert h.examine_object(h.locate_object("")).name == "newvol"


def handler_adfs_format_test(tmp_path):
    h = make_handler(tmp_path / "work.adf")
    write_file(h, "f", b"x")
    h.format("fresh", 0)
    assert h.name == "fresh"
    # formatting wiped the old contents
    expect_error(205, h.locate_object, "f")
    assert h.examine_object(h.locate_object("")).name == "fresh"


def handler_adfs_link_test(tmp_path):
    from amitools.fs.block.block import Block

    h = make_handler(tmp_path / "work.adf")
    write_file(h, "target", b"data")
    lock = h.locate_object("")
    # a soft link is created and read back
    h.make_link(lock, "link", "target", True)
    assert h.read_link(lock, "link", 32) == "target"
    # a normal lookup follows the link to its target
    assert read_file(h, "link") == b"data"
    # on disk it is a file header with sec_type ST_SOFTLINK and the target
    node = h.volume.get_link_path_name(FSString("link"))
    assert node.block.sub_type == Block.ST_SOFTLINK
    assert node.block.symbolic_name.get_unicode() == "target"
    # a hard link shares the target file: its dest is a lock on the file
    target_lock = h.locate_object("target")
    h.make_link(lock, "hard", target_lock, False)
    assert read_file(h, "hard") == b"data"
    assert h.same_lock(h.locate_object("hard"), target_lock) is True
    # on disk it is a file header with sec_type ST_LINKFILE pointing at the
    # real file's header block
    link_node = h.volume.get_link_path_name(FSString("hard"))
    assert link_node.block.sub_type == Block.ST_LINKFILE
    assert link_node.block.real_entry == target_lock.node.block.blk_num
    # a plain file is not a link
    write_file(h, "plain", b"x")
    expect_error(212, h.read_link, lock, "plain", 32)
    # a missing object is not found
    expect_error(205, h.read_link, lock, "gone", 32)
    # the name must be free
    expect_error(203, h.make_link, lock, "target", "x", True)


def handler_adfs_hard_link_test(tmp_path):
    h = make_handler(tmp_path / "work.adf")
    write_file(h, "target", b"data")
    lock = h.locate_object("")
    h.make_link(lock, "hard", h.locate_object("target"), False)
    # deleting the link keeps the target and its data
    h.delete_object("hard")
    assert read_file(h, "target") == b"data"
    # the real file cannot be deleted while a hard link still names it
    h.make_link(lock, "hard2", h.locate_object("target"), False)
    expect_error(216, h.delete_object, "target")
    h.delete_object("hard2")
    h.delete_object("target")
    expect_error(205, h.locate_object, "target")
    # a hard link to a directory is refused
    h.create_dir("dir")
    expect_error(212, h.make_link, lock, "dlink", h.locate_object("dir"), False)
    # a hard link's dest must be a lock, not a path string
    expect_error(211, h.make_link, lock, "dlink", "dir", False)


def handler_adfs_link_into_dir_test(tmp_path):
    h = make_handler(tmp_path / "work.adf")
    h.create_dir("d")
    write_file(h, "d/target", b"data")
    lock = h.locate_object("d")
    # a link is created relative to the lock's directory
    h.make_link(lock, "link", "target", True)
    assert h.read_link(lock, "link", 32) == "target"
    assert read_file(h, "d/link") == b"data"
    # a link to a directory resolves to the directory
    h.make_link(h.locate_object(""), "dlink", "d", True)
    assert read_file(h, "dlink/target") == b"data"
    # a missing parent directory is not found
    expect_error(205, h.make_link, lock, "missing/x", "t", True)


def handler_adfs_write_protect_test(tmp_path):
    h = make_handler(tmp_path / "work.adf")
    h.write_protect(True)
    assert h.write_protected is True
    assert h.read_only is True
    # a write protected volume refuses writes
    expect_error(223, h.find_output, "f")
    h.write_protect(False)
    assert h.write_protected is False
    assert h.read_only is False
    write_file(h, "f", b"x")


# ----- block device construction -----


def handler_adfs_blkdev_dd_adf_test(tmp_path):
    path = tmp_path / "dd.adf"
    blkdev = ADFBlockDevice(str(path))
    blkdev.create()
    blkdev.close()
    # an explicit type and auto-detection both give a DD ADF device
    for kwargs in ({}, {"img": "adf"}, {"img": "xdf"}):
        blkdev = open_adfs_blkdev(str(path), **kwargs)
        try:
            assert isinstance(blkdev, ADFBlockDevice)
            assert not blkdev.hd
        finally:
            blkdev.close()


def handler_adfs_blkdev_hd_adf_test(tmp_path):
    path = tmp_path / "hd.adf"
    blkdev = ADFBlockDevice(str(path), hd=True)
    blkdev.create()
    blkdev.close()
    blkdev = open_adfs_blkdev(str(path), img="adf_hd")
    try:
        assert isinstance(blkdev, ADFBlockDevice)
        assert blkdev.hd
    finally:
        blkdev.close()


def handler_adfs_blkdev_hdf_test(tmp_path):
    path = tmp_path / "disk.hdf"
    blkdev = HDFBlockDevice(str(path))
    blkdev.create(DiskGeometry(16, 16, 63))
    blkdev.close()
    blkdev = open_adfs_blkdev(str(path), img="hdf")
    try:
        assert isinstance(blkdev, HDFBlockDevice)
        assert blkdev.num_blocks == 16 * 16 * 63
    finally:
        blkdev.close()


def handler_adfs_blkdev_rdb_partition_test(tmp_path):
    path = tmp_path / "disk.rdb"
    raw = RawBlockDevice(str(path), read_only=False, block_bytes=512)
    raw.create(160)
    rdisk = RDisk(raw)
    rdisk.create(DiskGeometry(10, 1, 16), rdb_cyls=1)
    assert rdisk.add_partition(FSString("DH0"), (1, 4))
    raw.flush()
    raw.close()
    # select the partition by drive name and by number
    for part in ("DH0", "0"):
        blkdev = open_adfs_blkdev(str(path), img="rdb", part=part)
        try:
            assert isinstance(blkdev, PartBlockDevice)
            # 4 cylinders of 1 head and 16 sectors
            assert blkdev.num_blocks == 4 * 16
        finally:
            blkdev.close()


def handler_adfs_blkdev_bad_image_test(tmp_path):
    path = tmp_path / "garbage.bin"
    path.write_bytes(b"\x00" * 512)
    with pytest.raises(IOError):
        open_adfs_blkdev(str(path))
