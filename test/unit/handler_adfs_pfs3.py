"""ADFS handler (``adfs``) tests on PFS3 volumes.

The handler opens PFS3 volumes as well as OFS/FFS ones. The shared handler
contract runs here against a PFS3 image via ``TestPfs3Contract``; only what
differs from OFS/FFS is asserted in this module.
"""

from types import SimpleNamespace

import pytest
from handler_contract import HandlerContract, expect_error, make_dir, make_file

from amitools.fs import dostype
from amitools.fs.adfs_volume import ADFSVolume
from amitools.fs.fs_string import FSString
from amitools.fs.volume_factory import create_volume, open_volume
from amitools.fs.blkdev.blkdev_factory import BlkDevFactory
from amitools.fs.blkdev.disk_geometry import DiskGeometry
from amitools.fs.blkdev.raw_block_device import RawBlockDevice
from amitools.fs.pfs3.pfs3_volume import PFS3Volume
from amitools.fs.rdb.rdisk import RDisk
from amitools.vamos.handler import AdfsHandler, open_adfs_blkdev


def make_handler(path, name="work"):
    """build a fresh PFS3 volume in a hardfile and open a handler on it"""
    blkdev = BlkDevFactory().create(str(path), options={"size": "2M"})
    create_volume(blkdev, FSString(name), dos_type=dostype.PFS3)
    return AdfsHandler(name, blkdev)


def read_file(h, path):
    fh = h.find_input(path)
    data = h.read(fh, -1)
    h.end(fh)
    return data


@pytest.fixture
def env(tmp_path):
    handler = make_handler(tmp_path / "work.hdf")
    counter = [0]

    def new_handler(name):
        counter[0] += 1
        return make_handler(tmp_path / ("other%d.hdf" % counter[0]), name)

    return SimpleNamespace(kind="adfs", h=handler, new_handler=new_handler)


class TestPfs3Contract(HandlerContract):
    def set_owner_test(self, env):
        h = env.h
        # PFS3 stores a 16-bit uid (high) and gid (low), like OFS/FFS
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

    def make_read_link_test(self, env):
        h = env.h
        make_file(h, "target", b"data")
        lock = h.locate_object("")
        h.make_link(lock, "link", "target", True)
        assert h.read_link(lock, "link", 32) == "target"
        # the soft link resolves to the target file
        assert read_file(h, "link") == b"data"
        target_lock = h.locate_object("target")
        h.make_link(lock, "hard", target_lock, False)
        # both names name the same file and read the same data
        assert read_file(h, "hard") == b"data"
        assert h.same_lock(h.locate_object("hard"), target_lock) is True
        # unlike OFS/FFS, PFS3 deletes a hard linked file: a link takes its
        # place
        h.delete_object("target")
        assert read_file(h, "hard") == b"data"
        expect_error(205, h.locate_object, "target")
        # a plain file is not a link
        make_file(h, "plain", b"x")
        expect_error(212, h.read_link, lock, "plain", 32)


def handler_pfs3_volume_test(tmp_path):
    h = make_handler(tmp_path / "work.hdf")
    assert isinstance(h.volume, PFS3Volume)
    assert h.examine_object(h.locate_object("")).name == "work"
    info = h.info(h.locate_object(""))
    assert info.bytes_per_block == h.volume.disk.B
    assert info.num_blocks == h.volume.get_total_blocks()


def handler_pfs3_lock_key_test(tmp_path):
    # PFS3 has no header blocks: a lock is keyed by the object's anode
    h = make_handler(tmp_path / "work.hdf")
    make_file(h, "a", b"1")
    make_file(h, "b", b"2")
    a1 = h.locate_object("a")
    a2 = h.locate_object("A")
    b = h.locate_object("b")
    assert a1.key == a1.node.anode
    assert h.same_lock(a1, a2)
    assert not h.same_lock(a1, b)
    assert h.same_lock(h.parent(a1), h.locate_object(""))


def handler_pfs3_persist_test(tmp_path):
    path = tmp_path / "work.hdf"
    h = make_handler(path)
    make_dir(h, "dir")
    make_file(h, "dir/f", b"data")
    h.shutdown()
    blkdev = BlkDevFactory().open(str(path))
    volume = open_volume(blkdev)
    assert volume.read_file(FSString("dir/f")) == b"data"
    volume.close()
    blkdev.close()


def handler_pfs3_soft_link_test(tmp_path):
    # PFS3Volume does not follow soft links: the handler does, as ADFSVolume
    h = make_handler(tmp_path / "work.hdf")
    make_dir(h, "dir")
    make_file(h, "dir/f", b"data")
    root = h.locate_object("")
    h.make_link(root, "lf", "dir/f", True)
    h.make_link(root, "ld", "dir", True)
    h.make_link(h.locate_object("dir"), "up", "/lf", True)
    assert read_file(h, "lf") == b"data"
    assert read_file(h, "ld/f") == b"data"
    assert read_file(h, "dir/up") == b"data"
    assert h.examine_object(h.locate_object("ld")).name == "dir"
    assert h.read_link(root, "lf", 64) == "dir/f"
    assert h.read_link(root, "ld/up", 64) == "/lf"
    # a link to a link to itself
    h.make_link(root, "loop", "loop", True)
    expect_error(217, h.locate_object, "loop")  # ERROR_TOO_MANY_LEVELS
    # deleting a link leaves its target
    h.delete_object("lf")
    assert read_file(h, "dir/f") == b"data"
    expect_error(205, h.locate_object, "lf")


def handler_pfs3_format_test(tmp_path):
    h = make_handler(tmp_path / "work.hdf")
    make_file(h, "f", b"x")
    # without a dos type the volume stays PFS3
    h.format("fresh", 0)
    assert isinstance(h.volume, PFS3Volume)
    assert h.examine_object(h.locate_object("")).name == "fresh"
    expect_error(205, h.locate_object, "f")
    # a dos type chooses the file system
    h.format("ffs", dostype.DOS3)
    assert isinstance(h.volume, ADFSVolume)
    assert h.volume.get_dos_type() == dostype.DOS3
    h.format("pfs", dostype.PFS3)
    assert isinstance(h.volume, PFS3Volume)
    make_file(h, "g", b"y")
    assert read_file(h, "g") == b"y"


def handler_pfs3_rdb_partition_test(tmp_path):
    path = tmp_path / "disk.rdb"
    raw = RawBlockDevice(str(path), read_only=False, block_bytes=512)
    raw.create(2 + 64 * 64)
    rdisk = RDisk(raw)
    rdisk.create(DiskGeometry(65, 1, 64), rdb_cyls=1)
    assert rdisk.add_partition(FSString("DH0"), (1, 64), dos_type=dostype.PFS3)
    raw.flush()
    raw.close()
    blkdev = open_adfs_blkdev(str(path), img="rdb", part="DH0")
    create_volume(blkdev, FSString("Work"), dos_type=dostype.PFS3)
    h = AdfsHandler("Work", blkdev)
    assert isinstance(h.volume, PFS3Volume)
    make_file(h, "f", b"part")
    assert read_file(h, "f") == b"part"
    h.shutdown()


def handler_pfs3_dir_hard_link_test(tmp_path):
    # PFS3 can hard link a directory: a lock on the link is the directory's
    h = make_handler(tmp_path / "work.hdf")
    make_dir(h, "d")
    make_file(h, "d/f", b"in d")
    d = h.locate_object("d")
    h.make_link(h.locate_object(""), "hd", d, False)
    hd = h.locate_object("hd")
    assert h.same_lock(hd, d)
    assert h.examine_object(hd).entry_type == h.examine_object(d).entry_type
    assert h.examine_next(hd, 0).name == "f"
    assert read_file(h, "hd/f") == b"in d"
