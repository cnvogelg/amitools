"""Host file system handler (``hostfs``) tests.

The shared handler contract lives in :mod:`handler_contract` and runs here
against :class:`HostFileSysHandler` via ``TestHostFsContract``. Only behavior
specific to the host file system is asserted in this module.
"""

import os
from types import SimpleNamespace

import pytest
from handler_contract import (
    HandlerContract,
    HostFileContract,
    expect_error,
    make_file,
    read_all,
)

from amitools.vamos.handler import (
    MODE_NEWFILE,
    MODE_OLDFILE,
    MODE_READWRITE,
    DosProtection,
    HandlerError,
    HandlerInfoData,
    HostFileSysHandler,
)


def make_handler(tmp_path, name="work", read_only=False, uaem=False):
    root = tmp_path / "root"
    root.mkdir()
    return (
        HostFileSysHandler(name, str(root), read_only=read_only, uaem=uaem),
        root,
    )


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


class TestHostFsContract(HostFileContract):
    pass


class TestHostFsUaemContract(HandlerContract):
    """the same contract with the ``?uaem`` metadata sidecars enabled"""

    @pytest.fixture
    def env(self, tmp_path):
        root = tmp_path / "work"
        root.mkdir()
        handler = HostFileSysHandler("work", str(root), uaem=True)
        return SimpleNamespace(
            kind="hostfs",
            h=handler,
            root=root,
            new_handler=lambda name: HostFileSysHandler(name, str(root), uaem=True),
        )

    def set_comment_test(self, env):
        h = env.h
        make_file(h, "f", b"x")
        # with ?uaem the comment is stored in the sidecar and read back
        h.set_comment("f", "hello")
        assert h.examine_object(h.locate_object("f")).comment == "hello"

    def set_owner_test(self, env):
        h = env.h
        make_file(h, "f", b"x")
        # the uid is the high 16 bits and the gid the low 16 bits (RKRM SetOwner)
        h.set_owner(h.locate_object(""), "f", 0x12345678)
        info = h.examine_object(h.locate_object("f"))
        assert info.owner_uid == 0x1234
        assert info.owner_gid == 0x5678
        expect_error(205, h.set_owner, h.locate_object(""), "gone", 0)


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
    # a plain hostfs has no comment field: with no ``?uaem`` sidecar there is
    # nowhere to store a comment or an owner (RKRM SetComment / SetOwner)
    h, root = make_handler(tmp_path)
    (root / "f").write_bytes(b"x")
    expect_error(236, h.set_comment, "f", "hello")
    expect_error(236, h.set_owner, h.locate_object(""), "f", 0x1234)


def handler_filesys_protect_unmappable_test(tmp_path):
    h, root = make_handler(tmp_path)
    (root / "f").write_bytes(b"x")
    # the archive bit has no host counterpart and the set-user-id bit has no
    # mapping either: both are refused (RKRM SetProtect)
    expect_error(236, h.set_protect, "f", DosProtection.FIBF_ARCHIVE)
    expect_error(236, h.set_protect, "f", DosProtection.FIBF_SUID)
    # a representable mask is applied to the host mode instead
    h.set_protect("f", DosProtection.FIBF_WRITE)
    assert not os.access(root / "f", os.W_OK)


def handler_filesys_uaem_comment_test(tmp_path):
    h, root = make_handler(tmp_path, uaem=True)
    (root / "f").write_bytes(b"x")
    os.mkdir(root / "d")
    (root / "d" / "g").write_bytes(b"y")
    # with ?uaem the comment is kept in a ``<name>.uaem`` sidecar next to the
    # object and read back (RKRM SetComment)
    h.set_comment("f", "hello")
    h.set_comment("d/g", "world")
    assert h.examine_object(h.locate_object("f")).comment == "hello"
    assert h.examine_object(h.locate_object("d/g")).comment == "world"
    assert (root / "f.uaem").exists()
    assert (root / "d" / "g.uaem").exists()
    # an empty comment clears the metadata and drops the sidecar again
    h.set_comment("f", "")
    assert h.examine_object(h.locate_object("f")).comment == ""
    assert not (root / "f.uaem").exists()
    # the sidecar never shows up as a file of the volume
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


def handler_filesys_uaem_protect_test(tmp_path):
    h, root = make_handler(tmp_path, uaem=True)
    (root / "f").write_bytes(b"x")
    # the sidecar keeps the full mask, including the bits a host mode cannot
    # represent; the host mode is left untouched
    mask = DosProtection.FIBF_ARCHIVE | DosProtection.FIBF_READ
    h.set_protect("f", mask)
    assert h.examine_object(h.locate_object("f")).protection == mask
    assert (root / "f.uaem").exists()
    assert os.access(root / "f", os.W_OK)
    # a mask that only repeats the host mode needs no sidecar
    host_mask = DosProtection.from_host_mode(os.stat(root / "f").st_mode).mask
    h.set_protect("f", host_mask)
    assert not (root / "f.uaem").exists()


def handler_filesys_uaem_owner_test(tmp_path):
    h, root = make_handler(tmp_path, uaem=True)
    (root / "f").write_bytes(b"x")
    # the uid is the high 16 bits and the gid the low 16 bits (RKRM SetOwner)
    h.set_owner(h.locate_object(""), "f", 0x00010002)
    info = h.examine_object(h.locate_object("f"))
    assert info.owner_uid == 1
    assert info.owner_gid == 2
    assert (root / "f.uaem").exists()
    # clearing the owner removes the sidecar again
    h.set_owner(h.locate_object(""), "f", 0)
    info = h.examine_object(h.locate_object("f"))
    assert info.owner_uid == 0
    assert info.owner_gid == 0
    assert not (root / "f.uaem").exists()


def handler_filesys_uaem_on_demand_test(tmp_path):
    h, root = make_handler(tmp_path, uaem=True)
    (root / "f").write_bytes(b"x")
    # a fresh object has no metadata: no sidecar is created
    assert not (root / "f.uaem").exists()
    # re-applying the host's own protection stores nothing
    host_mask = DosProtection.from_host_mode(os.stat(root / "f").st_mode).mask
    h.set_protect("f", host_mask)
    assert not (root / "f.uaem").exists()
    # a comment forces a sidecar and clearing it removes it
    h.set_comment("f", "note")
    assert (root / "f.uaem").exists()
    h.set_comment("f", "")
    assert not (root / "f.uaem").exists()


def handler_filesys_uaem_lifecycle_test(tmp_path):
    h, root = make_handler(tmp_path, uaem=True)
    (root / "a").write_bytes(b"A")
    h.set_comment("a", "note")
    assert (root / "a.uaem").exists()
    # a rename moves the sidecar along with its object
    h.rename_object("a", "b")
    assert (root / "b").exists()
    assert (root / "b.uaem").exists()
    assert not (root / "a.uaem").exists()
    assert h.examine_object(h.locate_object("b")).comment == "note"
    # a delete removes the sidecar too
    h.delete_object("b")
    assert not (root / "b").exists()
    assert not (root / "b.uaem").exists()
    # a refused delete (a non-empty directory) keeps its metadata
    os.mkdir(root / "d")
    (root / "d" / "inner").write_bytes(b"x")
    h.set_comment("d", "dir note")
    expect_error(216, h.delete_object, "d")
    assert (root / "d.uaem").exists()
    assert h.examine_object(h.locate_object("d")).comment == "dir note"


def handler_filesys_uaem_volume_label_test(tmp_path):
    h, root = make_handler(tmp_path, uaem=True)
    (root / "f").write_bytes(b"x")
    # a fresh volume has no label sidecar
    assert not (tmp_path / "root.uaem").exists()
    # Relabel stores the volume name in the root's sidecar, the sibling
    # ``<root>.uaem`` (FS-UAE's uniform rule) (RKRM Relabel)
    h.rename_disk("newvol")
    assert h.name == "newvol"
    assert (tmp_path / "root.uaem").exists()
    # a fresh mount under the configured name picks the stored label up again;
    # the root is examined under the volume name, not the host dir name
    h2 = HostFileSysHandler("work", str(root), uaem=True)
    assert h2.name == "newvol"
    assert h2.examine_object(h2.locate_object("")).name == "newvol"
    # the root's other metadata shares the same sidecar
    h.set_comment("", "root note")
    h2 = HostFileSysHandler("work", str(root), uaem=True)
    assert h2.name == "newvol"
    assert h2.examine_object(h2.locate_object("")).comment == "root note"
    # the sidecar is the root's sibling, never listed inside the volume
    lock = h2.locate_object("")
    assert [e.name for e in _entries(h2, lock)] == ["f"]


def handler_filesys_uaem_volume_label_plain_test(tmp_path):
    # without ``?uaem`` a host directory keeps no volume name at all
    h, root = make_handler(tmp_path)
    h.rename_disk("newvol")
    assert h.name == "newvol"
    assert not (tmp_path / "root.uaem").exists()
    # a fresh mount keeps the configured name
    assert HostFileSysHandler("work", str(root)).name == "work"


def _entries(h, lock):
    res = []
    key = 0
    while True:
        try:
            entry = h.examine_next(lock, key)
        except HandlerError as e:
            assert e.code == 232
            break
        res.append(entry)
        key = entry.key
    return res


def handler_filesys_uaem_corrupt_test(tmp_path):
    h, root = make_handler(tmp_path, uaem=True)
    (root / "f").write_bytes(b"x")
    # a malformed sidecar is ignored: the host mode and name still describe it
    (root / "f.uaem").write_bytes(b"not a uaem record")
    info = h.examine_object(h.locate_object("f"))
    assert info.comment == ""
    assert info.owner_uid == 0
    assert info.owner_gid == 0
    # and it is still hidden from the volume listing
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
    assert names == ["f"]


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
