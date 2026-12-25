"""The RDB may be in any of the first 16 blocks of a disk.

AmigaOS takes the first block in 0-15 with the RDSK id and a valid checksum,
so a disk can keep e.g. an MBR in block 0 and its RDB further on. These tests
cover finding it there with every amitools entry point: RDisk, the image
factory used by xdftool, rdbtool and vamos.
"""

import pytest

import amitools.fs.dostype as DosType
from amitools.fs.fs_string import FSString
from amitools.fs.blkdev.blkdev_factory import BlkDevFactory
from amitools.fs.blkdev.disk_geometry import DiskGeometry
from amitools.fs.blkdev.hdf_block_device import HDFBlockDevice
from amitools.fs.blkdev.raw_block_device import RawBlockDevice
from amitools.fs.block.rdb.rd_block import RDBlock
from amitools.fs.rdb.rdisk import RDisk, open_rdb_blkdev
from amitools.tools import rdbtool
from amitools.vamos.disk.backend import DiskImage, open_disk_backend

NUM_BLOCKS = 320
GEO_CYLS, GEO_HEADS, GEO_SECS = 10, 1, 32


def _mbr(block_bytes):
    return bytes(block_bytes - 2) + b"\x55\xaa"


def _make_rdb_at(path, rdb_blk, block_bytes=512, parts=(("DH0", (1, 9)),)):
    """an RDB image with its RDB at rdb_blk and an MBR in block 0

    The partitions are added after the RDB was moved, so they are placed by
    the RDisk allocator.
    """
    raw = RawBlockDevice(str(path), read_only=False, block_bytes=block_bytes)
    raw.create(NUM_BLOCKS)
    rdisk = RDisk(raw)
    geo = DiskGeometry(GEO_CYLS, GEO_HEADS, GEO_SECS, block_bytes=block_bytes)
    rdisk.create(geo, rdb_cyls=1)
    if rdb_blk != 0:
        rdisk.rdb.blk_num = rdb_blk
        rdisk.rdb.write()
        rdisk.used_blks = [rdb_blk]
        raw.write_block(0, _mbr(block_bytes))
    for name, cyls in parts:
        rdisk.add_partition(FSString(name), cyls, dos_type=DosType.DOS3)
    raw.flush()
    rdisk.close()
    raw.close()


def _open_raw(path, block_bytes=512, read_only=True):
    raw = RawBlockDevice(str(path), read_only=read_only, block_bytes=block_bytes)
    raw.open()
    return raw


# ----- RDBlock.find -----


@pytest.mark.parametrize("rdb_blk", [0, 1, 4, 15])
def fs_rdb_find_in_first_sixteen_blocks_test(tmp_path, rdb_blk):
    path = tmp_path / "disk.hdf"
    _make_rdb_at(path, rdb_blk)
    raw = _open_raw(path)
    rdb = RDBlock.find(raw)
    assert rdb is not None
    assert rdb.blk_num == rdb_blk
    raw.close()


def fs_rdb_find_ignores_block_sixteen_test(tmp_path):
    path = tmp_path / "disk.hdf"
    _make_rdb_at(path, 4)
    raw = _open_raw(path, read_only=False)
    raw.write_block(16, raw.read_block(4))
    raw.write_block(4, bytes(512))
    raw.flush()
    assert RDBlock.find(raw) is None
    raw.close()


def fs_rdb_find_skips_bad_checksum_test(tmp_path):
    path = tmp_path / "disk.hdf"
    _make_rdb_at(path, 4)
    raw = _open_raw(path, read_only=False)
    # a damaged RDSK block before the valid one is passed over
    bad = bytearray(raw.read_block(4))
    bad[20] ^= 0xFF
    raw.write_block(2, bytes(bad))
    raw.flush()
    assert RDBlock.find(raw).blk_num == 4
    raw.close()


def fs_rdb_find_in_data_test(tmp_path):
    path = tmp_path / "disk.hdf"
    _make_rdb_at(path, 4)
    data = path.read_bytes()[: 16 * 512]
    assert RDBlock.find_in_data(data).blk_num == 4
    assert RDBlock.find_in_data(bytes(16 * 512)) is None
    # a short image is no error
    assert RDBlock.find_in_data(b"RDSK") is None


# ----- RDisk -----


def fs_rdb_rdisk_opens_rdb_after_block_zero_test(tmp_path):
    path = tmp_path / "disk.hdf"
    _make_rdb_at(path, 4)
    raw = _open_raw(path)
    rdisk = RDisk(raw)
    assert rdisk.open()
    assert rdisk.rdb.blk_num == 4
    assert [p.get_drive_name().get_unicode() for p in rdisk.parts] == ["DH0"]
    # the partition block was placed after the RDB
    assert rdisk.parts[0].get_blk_num() == 5
    block_map = rdisk.get_block_map()
    assert block_map[:6] == ["--", "--", "--", "--", "RD", "P0"]
    assert rdisk.peek_block_size() == 512
    rdisk.close()
    raw.close()


def fs_rdb_rdisk_never_allocates_before_rdb_test(tmp_path):
    path = tmp_path / "disk.hdf"
    _make_rdb_at(path, 4, parts=())
    raw = _open_raw(path, read_only=False)
    before = raw.read_block(0, 4)
    rdisk = RDisk(raw)
    assert rdisk.open()
    free = rdisk.get_free_blocks()
    assert free[0] == 5
    assert len(free) == GEO_HEADS * GEO_SECS - 5
    rdisk.add_partition(FSString("DH0"), (1, 4), dos_type=DosType.DOS3)
    rdisk.add_partition(FSString("DH1"), (5, 9), dos_type=DosType.DOS3)
    assert [p.get_blk_num() for p in rdisk.parts] == [5, 6]
    raw.flush()
    assert raw.read_block(0, 4) == before
    assert raw.read_block(0)[-2:] == b"\x55\xaa"
    rdisk.close()
    raw.close()


def fs_rdb_rdisk_runs_out_of_blocks_after_rdb_test(tmp_path):
    path = tmp_path / "disk.hdf"
    _make_rdb_at(path, 15, parts=())
    raw = _open_raw(path, read_only=False)
    rdisk = RDisk(raw)
    assert rdisk.open()
    # blocks 16..31 are left for the RDB lists
    assert len(rdisk.get_free_blocks()) == 16
    assert rdisk._has_free_rdb_blocks(16)
    assert not rdisk._has_free_rdb_blocks(17)
    rdisk.close()
    raw.close()


def fs_rdb_rdisk_open_without_rdb_test(tmp_path):
    path = tmp_path / "blank.hdf"
    path.write_bytes(bytes(NUM_BLOCKS * 512))
    raw = _open_raw(path)
    rdisk = RDisk(raw)
    assert rdisk.peek_block_size() is None
    assert not rdisk.open()
    raw.close()


# ----- open_rdb_blkdev -----


def fs_rdb_open_blkdev_reopens_with_rdb_block_size_test(tmp_path):
    path = tmp_path / "disk.hdf"
    # block 2 of 1024 bytes is 512-byte block 4
    _make_rdb_at(path, 2, block_bytes=1024)
    opened = []

    def open_raw(bs):
        opened.append(bs)
        return _open_raw(path, bs)

    blkdev, rdb = open_rdb_blkdev(open_raw)
    assert opened == [512, 1024]
    assert blkdev.block_bytes == 1024
    assert rdb.blk_num == 2
    assert rdb.block_size == 1024
    blkdev.close()


def fs_rdb_open_blkdev_without_rdb_test(tmp_path):
    path = tmp_path / "blank.hdf"
    path.write_bytes(bytes(NUM_BLOCKS * 512))
    blkdev, rdb = open_rdb_blkdev(lambda bs: _open_raw(path, bs))
    assert rdb is None
    assert blkdev.block_bytes == 512
    blkdev.close()


@pytest.mark.parametrize("bad_size", [0, 256, 1000, 65536])
def fs_rdb_open_blkdev_rejects_invalid_block_size_test(tmp_path, bad_size):
    path = tmp_path / "disk.hdf"
    _make_rdb_at(path, 4)
    raw = _open_raw(path, read_only=False)
    rdb = RDBlock.find(raw)
    rdb.block_size = bad_size
    rdb.write()
    raw.flush()
    raw.close()

    opened = []

    def open_raw(bs):
        dev = _open_raw(path, bs)
        opened.append(dev)
        return dev

    with pytest.raises(IOError, match="invalid block size %d" % bad_size):
        open_rdb_blkdev(open_raw)
    # the device opened for the scan was closed again
    assert len(opened) == 1
    assert opened[0].img_file.fobj is None


# ----- BlkDevFactory (xdftool and friends) -----


@pytest.mark.parametrize("rdb_blk", [0, 4, 15])
def fs_rdb_factory_detects_rdb_test(tmp_path, rdb_blk):
    path = tmp_path / "disk.hdf"
    _make_rdb_at(path, rdb_blk)
    factory = BlkDevFactory()
    assert factory.detect_type(str(path), None) == BlkDevFactory.TYPE_RDB
    with open(path, "rb") as fobj:
        assert factory.detect_type(str(path), fobj) == BlkDevFactory.TYPE_RDB
        assert fobj.tell() == 0


def fs_rdb_factory_plain_hdf_stays_hdf_test(tmp_path):
    path = tmp_path / "plain.hdf"
    hdf = HDFBlockDevice(str(path))
    hdf.create(DiskGeometry(GEO_CYLS, GEO_HEADS, GEO_SECS))
    hdf.close()
    assert BlkDevFactory().detect_type(str(path), None) == BlkDevFactory.TYPE_HDF


def fs_rdb_factory_damaged_rdb_in_block_zero_test(tmp_path):
    path = tmp_path / "disk.hdf"
    _make_rdb_at(path, 0)
    with open(path, "r+b") as f:
        f.seek(20)
        f.write(b"\xff")
    factory = BlkDevFactory()
    # still an RDB image, so opening it reports the damage
    assert factory.detect_type(str(path), None) == BlkDevFactory.TYPE_RDB
    with pytest.raises(IOError, match="can't open rdisk"):
        factory.open(str(path), read_only=True)


def fs_rdb_factory_damaged_rdb_after_block_zero_test(tmp_path):
    path = tmp_path / "disk.hdf"
    _make_rdb_at(path, 4)
    with open(path, "r+b") as f:
        f.seek(4 * 512 + 20)
        f.write(b"\xff")
    # an RDSK id without a valid checksum after block 0 is not an RDB
    assert BlkDevFactory().detect_type(str(path), None) == BlkDevFactory.TYPE_HDF


@pytest.mark.parametrize("block_bytes,rdb_blk", [(512, 4), (1024, 2)])
def fs_rdb_factory_opens_partition_test(tmp_path, block_bytes, rdb_blk):
    path = tmp_path / "disk.hdf"
    _make_rdb_at(
        path,
        rdb_blk,
        block_bytes=block_bytes,
        parts=(("DH0", (1, 4)), ("DH1", (5, 9))),
    )
    blkdev = BlkDevFactory().open(str(path), read_only=True, options={"part": "DH1"})
    try:
        assert blkdev.block_bytes == block_bytes
        assert blkdev.num_blocks == 5 * GEO_HEADS * GEO_SECS
    finally:
        blkdev.close()


# ----- rdbtool -----


def fs_rdb_rdbtool_list_and_map_test(tmp_path, capsys):
    path = tmp_path / "disk.hdf"
    _make_rdb_at(path, 4)
    assert rdbtool.main([str(path), "list", "+", "map"], defaults={}) == 0
    out = capsys.readouterr().out
    assert "DH0" in out
    assert "000000: --------RDP0" in out


def fs_rdb_rdbtool_add_keeps_mbr_test(tmp_path):
    path = tmp_path / "disk.hdf"
    _make_rdb_at(path, 4, parts=())
    assert rdbtool.main([str(path), "add", "size=50%"], defaults={}) == 0
    data = path.read_bytes()
    assert data[:512] == _mbr(512)
    raw = _open_raw(path)
    rdisk = RDisk(raw)
    assert rdisk.open()
    assert [p.get_blk_num() for p in rdisk.parts] == [5]
    rdisk.close()
    raw.close()


# ----- vamos -----


@pytest.mark.parametrize("block_bytes,rdb_blk", [(512, 4), (512, 15), (1024, 2)])
def fs_rdb_vamos_disk_backend_test(tmp_path, block_bytes, rdb_blk):
    path = tmp_path / "disk.hdf"
    _make_rdb_at(path, rdb_blk, block_bytes=block_bytes)
    backend = open_disk_backend(path)
    # an .hdf image with an RDB is served as a whole RDB disk
    assert isinstance(backend, DiskImage)
    backend.open()
    try:
        assert backend.rdb_block == rdb_blk
        assert backend.block_size == block_bytes
        assert backend.total_blocks == NUM_BLOCKS
        assert [p.name for p in backend.partitions] == ["DH0"]
        # block 0 is served unchanged
        assert backend.read_blocks(0) == _mbr(block_bytes)
    finally:
        backend.close()
