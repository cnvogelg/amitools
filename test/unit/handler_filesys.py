"""Host file system handler (``hostfs``) tests.

The shared handler contract lives in :mod:`handler_contract` and runs here
against :class:`HostFileSysHandler` via ``TestHostFsContract``. Only behavior
specific to the host file system is asserted in this module.
"""

import os
from types import SimpleNamespace

import pytest
from handler_contract import HandlerContract, expect_error, make_file, read_all

from amitools.vamos.handler import (
    MODE_NEWFILE,
    MODE_OLDFILE,
    MODE_READWRITE,
    HandlerError,
    HandlerInfoData,
    HostFileSysHandler,
)
from amitools.vamos.path.syspath import HostFileSystem


def make_handler(tmp_path, name="work", read_only=False):
    root = tmp_path / "root"
    root.mkdir()
    return HostFileSysHandler(name, str(root), read_only=read_only), root


@pytest.fixture
def env(tmp_path):
    # the volume root is a host dir named like the volume, so the root's
    # examine name matches the volume name
    root = tmp_path / "work"
    root.mkdir()
    handler = HostFileSysHandler("work", str(root))
    return SimpleNamespace(
        kind="hostfs",
        h=handler,
        root=root,
        new_handler=lambda name: HostFileSysHandler(name, str(root)),
    )


class TestHostFsContract(HandlerContract):
    pass


def handler_filesys_protect_date_test(tmp_path):
    h, root = make_handler(tmp_path)
    (root / "f").write_bytes(b"x")
    # clear all protection bits -> owner readable/writable
    h.set_protect("f", 0)
    assert os.access(root / "f", os.R_OK)
    expect_error(205, h.set_protect, "gone", 0)
    h.set_date("f", 1000000)
    assert os.path.getmtime(root / "f") == 1000000
    expect_error(205, h.set_date, "gone", 0)


def handler_filesys_comment_test(tmp_path):
    h, root = make_handler(tmp_path)
    (root / "f").write_bytes(b"x")
    os.mkdir(root / "d")
    (root / "d" / "g").write_bytes(b"y")
    # a host file system has no comment field: the handler keeps the volume's
    # comments in a sidecar store next to the volume root and reads them back
    h.set_comment("f", "hello")
    h.set_comment("d/g", "world")
    assert h.examine_object(h.locate_object("f")).comment == "hello"
    assert h.examine_object(h.locate_object("d/g")).comment == "world"
    # an empty comment clears the entry
    h.set_comment("f", "")
    assert h.examine_object(h.locate_object("f")).comment == ""
    # the sidecar store never shows up as a file of the volume
    lock = h.locate_object("")
    names = []
    key = 0
    while True:
        try:
            entry = h.examine_next(lock, key)
        except HandlerError as e:
            assert e.code == 232
            break
        names.append(entry.name)
        key = entry.key
    assert set(names) == {"f", "d"}
    # a missing object is an error (RKRM SetComment)
    expect_error(205, h.set_comment, "gone", "hello")


def handler_filesys_comment_store_corrupt_test(tmp_path):
    h, root = make_handler(tmp_path)
    (root / "f").write_bytes(b"x")
    store = root / HostFileSystem.COMMENT_STORE_NAME
    # a corrupt or non-dict store is ignored: comments simply read as empty
    store.write_text("{ not json")
    assert h.examine_object(h.locate_object("f")).comment == ""
    store.write_text("[1, 2]")
    h2 = HostFileSysHandler("work", str(root))
    assert h2.examine_object(h2.locate_object("f")).comment == ""


def handler_filesys_rename_overwrite_test(tmp_path):
    h, root = make_handler(tmp_path)
    (root / "a").write_bytes(b"A")
    (root / "b").write_bytes(b"B")
    # on the host a rename replaces the existing target
    h.rename_object("a", "b")
    assert (root / "b").read_bytes() == b"A"
    assert not (root / "a").exists()


def handler_filesys_create_dir_missing_parent_test(tmp_path):
    h, _ = make_handler(tmp_path)
    # a missing parent is reported as "object not found" (205), not as
    # "object exists" (203): callers such as "MakeDir ... ALL" rely on it
    expect_error(205, h.create_dir, "missing/sub")


def handler_filesys_soft_link_test(tmp_path):
    h, root = make_handler(tmp_path)
    (root / "target").write_bytes(b"data")
    lock = h.locate_object("")
    h.make_link(lock, "link", "target", True)
    # the link is a real host symlink
    assert os.path.islink(root / "link")
    assert os.readlink(root / "link") == "target"
    assert h.read_link(lock, "link", 32) == "target"
    # the link resolves to the target file
    assert read_all(h, "link") == b"data"
    # a hard link is a second host name for the same file
    h.make_link(lock, "hard", h.locate_object("target"), False)
    assert read_all(h, "hard") == b"data"
    assert os.stat(root / "hard").st_ino == os.stat(root / "target").st_ino
    # a directory cannot be hard-linked
    expect_error(212, h.make_link, lock, "dirlink", lock, False)
    # read_link on a plain file fails
    expect_error(212, h.read_link, lock, "target", 32)
    # make_link onto an existing object fails
    expect_error(203, h.make_link, lock, "link", "other", True)
    # a link created through a subdirectory lock keeps the given target
    os.mkdir(root / "d")
    h.make_link(h.locate_object("d"), "sub", "../target", True)
    assert h.read_link(h.locate_object("d"), "sub", 32) == "../target"


def handler_filesys_rename_disk_test(tmp_path):
    h, _ = make_handler(tmp_path)
    h.rename_disk("newvol")
    # a host directory has no stored volume name: only the handler changes
    assert h.name == "newvol"


def handler_filesys_read_only_test(tmp_path):
    # prepare a file/dir with a writable handler on the same root
    rw, root = make_handler(tmp_path)
    make_file(rw, "file.txt", b"hello")
    rw.create_dir("dir")

    h = HostFileSysHandler("work", str(root), read_only=True)
    assert h.read_only is True
    # read access works
    assert read_all(h, "file.txt") == b"hello"
    assert h.examine_object(h.locate_object("dir")).name == "dir"
    # the disk reports itself as write protected
    assert h.disk_info(None).disk_state == HandlerInfoData.DISK_STATE_WRITE_PROTECTED
    assert h.info(h.locate_object("")).disk_state == (
        HandlerInfoData.DISK_STATE_WRITE_PROTECTED
    )
    # every mutating action is refused with ERROR_WRITE_PROTECTED (223)
    expect_error(223, h.find_output, "new.txt", MODE_NEWFILE)
    expect_error(223, h.find_output, "file.txt", MODE_NEWFILE)
    expect_error(223, h.find_update, "file.txt")
    expect_error(223, h.create_dir, "newdir")
    expect_error(223, h.delete_object, "file.txt")
    expect_error(223, h.rename_object, "file.txt", "other.txt")
    expect_error(223, h.set_protect, "file.txt", 0)
    expect_error(223, h.set_date, "file.txt", 1000000)
    expect_error(223, h.set_comment, "file.txt", "note")
    lock = h.locate_object("")
    expect_error(223, h.make_link, lock, "link", "file.txt", True)
    expect_error(223, h.rename_disk, "newvol")
    # opening a handle for write via a lock is refused too
    file_lock = h.locate_object("file.txt")
    expect_error(223, h.fh_from_lock, file_lock, MODE_READWRITE)
    # but a read-only handle is fine
    fh = h.fh_from_lock(file_lock, MODE_OLDFILE)
    assert h.read(fh, -1) == b"hello"
    h.end(fh)
    # nothing was created or changed on the host
    assert not (root / "new.txt").exists()
    assert not (root / "newdir").exists()
    assert (root / "file.txt").read_bytes() == b"hello"


def handler_filesys_write_protect_toggle_test(tmp_path):
    h, root = make_handler(tmp_path)
    make_file(h, "file.txt", b"hello")
    h.write_protect(True)
    assert h.write_protected is True
    assert h.read_only is True
    expect_error(223, h.find_output, "new.txt", MODE_NEWFILE)
    expect_error(223, h.delete_object, "file.txt")
    # ACTION_WRITE_PROTECT can lift the protection again
    h.write_protect(False)
    assert h.write_protected is False
    assert h.read_only is False
    make_file(h, "new.txt", b"x")
    assert (root / "new.txt").read_bytes() == b"x"
