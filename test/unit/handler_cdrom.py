"""CD-ROM handler (``cdrom``) tests.

The ISO9660 images are built at run time by :mod:`cdrom_iso`; nothing is
committed. The handler is always read-only, so the tests assert reads work and
every mutating action is refused with ``ERROR_WRITE_PROTECTED``.
"""

import pytest
from cdrom_iso import build_iso, iso_dir, iso_file
from handler_contract import expect_error

from amitools.vamos.handler import (
    MODE_OLDFILE,
    CdromHandler,
    HandlerFileInfo,
    open_cdrom_blkdev,
)


def make_handler(tmp_path, entries=None, rr=True, **kwargs):
    if entries is None:
        entries = [
            iso_file("Hello.txt", b"hi there", comment="a note", protect=0x1234),
            iso_dir("Sub", [iso_file("A", b"aaa"), iso_file("B", b"bbb")]),
        ]
    path = build_iso(
        str(tmp_path / "disc.iso"), entries, volume_id="TESTCD", rr=rr, **kwargs
    )
    blkdev = open_cdrom_blkdev(path)
    return CdromHandler("CD0", blkdev)


def read_all(h, path):
    fh = h.find_input(path)
    data = h.read(fh, -1)
    h.end(fh)
    return data


def handler_cdrom_read_test(tmp_path):
    h = make_handler(tmp_path)
    # the volume root is named after the volume, not the device
    root = h.locate_object("")
    assert h.examine_object(root).name == "TESTCD"
    assert h.examine_object(root).is_dir

    info = h.examine_object(h.locate_object("Hello.txt"))
    assert info.entry_type == HandlerFileInfo.FILE
    assert info.name == "Hello.txt"
    assert info.size == 8
    assert info.blocks == 1
    # the Amiga AS protection wins over the Rock Ridge PX mode
    assert info.protection == 0x1234
    assert info.comment == "a note"
    assert read_all(h, "Hello.txt") == b"hi there"

    sub = h.locate_object("Sub")
    assert h.examine_object(sub).is_dir
    assert read_all(h, "Sub/A") == b"aaa"
    assert read_all(h, "Sub/B") == b"bbb"
    h.shutdown()


def handler_cdrom_case_insensitive_test(tmp_path):
    h = make_handler(tmp_path)
    lock = h.locate_object("hello.txt")
    # the lock is found case-insensitively but names the real object
    assert h.examine_object(lock).name == "Hello.txt"
    assert read_all(h, "SUB/A") == b"aaa"
    h.shutdown()


def handler_cdrom_parent_steps_test(tmp_path):
    h = make_handler(tmp_path)
    # 'Sub/A//B' is B in the parent of A, i.e. 'Sub/B'
    lock = h.locate_object("Sub/A//B")
    assert h.same_lock(lock, h.locate_object("Sub/B"))
    # climbing above the volume root fails
    expect_error(205, h.locate_object, "//x")
    h.shutdown()


def handler_cdrom_examine_next_test(tmp_path):
    h = make_handler(tmp_path)
    lock = h.locate_object("")
    names = []
    key = 0
    while True:
        try:
            entry = h.examine_next(lock, key)
        except Exception as e:
            assert e.code == 232
            break
        names.append(entry.name)
        key += 1
    assert names == sorted(names, key=str.lower)
    assert set(names) == {"Hello.txt", "Sub"}
    h.shutdown()


def handler_cdrom_examine_fh_test(tmp_path):
    h = make_handler(tmp_path)
    fh = h.find_input("Hello.txt")
    info = h.examine_fh(fh)
    assert info.name == "Hello.txt"
    assert info.size == 8
    h.end(fh)
    h.shutdown()


def handler_cdrom_fh_from_lock_test(tmp_path):
    h = make_handler(tmp_path)
    fh = h.fh_from_lock(h.locate_object("Hello.txt"), MODE_OLDFILE)
    assert h.read(fh, 8) == b"hi there"
    h.end(fh)
    # a directory cannot be opened as a file
    expect_error(212, h.fh_from_lock, h.locate_object("Sub"))
    h.shutdown()


def handler_cdrom_seek_test(tmp_path):
    h = make_handler(tmp_path)
    fh = h.find_input("Hello.txt")
    assert h.seek(fh, 3, 0) == 3
    assert h.read(fh, 5) == b"there"
    assert h.seek(fh, 0, 2) == 8
    # seeking past the end is clamped and reports -2
    assert h.seek(fh, 100, 0) == -2
    assert h.read(fh, 4) == b""
    h.end(fh)
    h.shutdown()


def handler_cdrom_find_input_dir_test(tmp_path):
    h = make_handler(tmp_path)
    # a directory is not a file
    expect_error(205, h.find_input, "Sub")
    expect_error(205, h.find_input, "missing")
    h.shutdown()


def handler_cdrom_disk_info_test(tmp_path):
    h = make_handler(tmp_path)
    lock = h.locate_object("")
    info = h.info(lock)
    assert info.bytes_per_block == 2048
    assert info.num_blocks > 0
    assert info.num_blocks_used > 0
    # a CD-ROM reports itself as write protected
    from amitools.vamos.handler import HandlerInfoData

    assert info.disk_state == HandlerInfoData.DISK_STATE_WRITE_PROTECTED
    assert h.disk_info(lock).disk_state == info.disk_state
    h.shutdown()


def handler_cdrom_write_protected_test(tmp_path):
    h = make_handler(tmp_path)
    assert h.read_only
    expect_error(223, h.create_dir, "x")
    expect_error(223, h.delete_object, "Hello.txt")
    expect_error(223, h.find_output, "f")
    expect_error(223, h.find_update, "f")
    expect_error(223, h.rename_object, "a", "b")
    expect_error(223, h.set_protect, "Hello.txt", 0)
    expect_error(223, h.set_comment, "Hello.txt", "c")
    expect_error(223, h.set_date, "Hello.txt", 0)
    expect_error(223, h.set_owner, None, "Hello.txt", 0)
    expect_error(223, h.rename_disk, "new")
    expect_error(223, h.format, "new", 0)
    expect_error(223, h.make_link, h.locate_object(""), "l", "t", True)
    # writing through an open handle is refused too
    fh = h.find_input("Hello.txt")
    expect_error(223, h.write, fh, b"x")
    expect_error(223, h.set_file_size, fh, 0, -1)
    h.end(fh)
    # reading is still allowed
    assert h.examine_object(h.locate_object("")).is_dir
    h.shutdown()


def handler_cdrom_write_protect_toggle_test(tmp_path):
    h = make_handler(tmp_path)
    # ACTION_WRITE_PROTECT cannot clear a CD-ROM's read-only nature
    h.write_protect(False)
    assert h.read_only
    assert h.write_protected
    expect_error(223, h.create_dir, "x")
    h.shutdown()


def handler_cdrom_shutdown_test(tmp_path):
    h = make_handler(tmp_path)
    h.shutdown()
    assert h.volume is None
    assert h.blkdev is None


def handler_cdrom_registry_test(tmp_path):
    from amitools.vamos.handler import default_registry

    registry = default_registry()
    assert "cdrom" in registry.get_all_types()
    path = build_iso(str(tmp_path / "disc.iso"), [iso_file("F", b"x")])
    h = registry.create("cdrom", "CD0", path, {}, None)
    assert isinstance(h, CdromHandler)
    assert read_all(h, "F") == b"x"
    h.shutdown()


def handler_cdrom_pycdlib_backend_test(tmp_path):
    import importlib.util

    if importlib.util.find_spec("pycdlib") is None:
        pytest.skip("pycdlib is not installed")
    from amitools.vamos.handler import default_registry

    registry = default_registry()
    path = build_iso(
        str(tmp_path / "disc.iso"),
        [iso_file("Hello.txt", b"hi there", comment="a note", protect=0x1234)],
        volume_id="TESTCD",
        rr=True,
    )
    h = registry.create("cdrom", "CD0", path, {"backend": "pycdlib"}, None)
    info = h.examine_object(h.locate_object("Hello.txt"))
    assert info.name == "Hello.txt"
    assert info.protection == 0x1234
    assert info.comment == "a note"
    assert read_all(h, "Hello.txt") == b"hi there"
    h.shutdown()


def handler_cdrom_bad_image_test(tmp_path):
    path = str(tmp_path / "empty.iso")
    with open(path, "wb") as fh:
        fh.write(b"\x00" * (2048 * 40))
    from amitools.vamos.handler import HandlerError

    blkdev = open_cdrom_blkdev(path)
    with pytest.raises(HandlerError):
        CdromHandler("CD0", blkdev)
