"""The optional ``pycdlib`` backend of the CD-ROM reader.

These tests run only when the third-party ``pycdlib`` package is installed
(``pip install amitools[cdrom]``); otherwise they are skipped. The images are
built at run time by :mod:`cdrom_iso`, so nothing is committed. The backend must
read the same images the built-in reader does, including the Amiga ``AS`` entry
that pycdlib itself rejects.
"""

import importlib.util

import pytest
from cdrom_iso import build_iso, iso_dir, iso_file, make_iso_blkdev

from amitools.fs.cdrom import CdromVolume

HAS_PYCDLIB = importlib.util.find_spec("pycdlib") is not None
requires_pycdlib = pytest.mark.skipif(
    not HAS_PYCDLIB, reason="pycdlib is not installed"
)


def _open(tmp_path, entries, **kwargs):
    path = build_iso(str(tmp_path / "disc.iso"), entries, **kwargs)
    return CdromVolume(make_iso_blkdev(path), backend="pycdlib").open()


@requires_pycdlib
def pycdlib_plain_iso_test(tmp_path):
    entries = [
        iso_file("HELLO.TXT", b"plain hello"),
        iso_dir("SUB", [iso_file("A.TXT", b"aaa")]),
    ]
    vol = _open(tmp_path, entries, volume_id="PLAIN", rr=False)
    assert vol.valid
    assert vol.get_volume_name() == "PLAIN"
    assert vol.get_file_path_name("HELLO.TXT").get_file_data() == b"plain hello"
    assert vol.get_file_path_name("SUB/A.TXT").get_file_data() == b"aaa"
    # no Rock Ridge and no AS: the default protection is reported
    assert vol.get_root_dir().get_entry("HELLO.TXT").get_protect() == 0x7717
    vol.close()
    assert not vol.valid


@requires_pycdlib
def pycdlib_rock_ridge_and_as_test(tmp_path):
    entries = [
        iso_file("Hello.txt", b"hi there", comment="a note", protect=0x1234),
        iso_dir("Sub", [iso_file("A", b"aaa"), iso_file("B", b"bbb")]),
    ]
    vol = _open(tmp_path, entries, volume_id="TESTCD", rr=True)
    root = vol.get_root_dir()
    assert root.get_name() == "TESTCD"

    info = vol.get_path_name("Hello.txt")
    assert info.get_name() == "Hello.txt"  # the Rock Ridge NM name
    assert info.get_size() == 8
    # the Amiga AS protection wins over the Rock Ridge PX mode
    assert info.get_protect() == 0x1234
    assert info.get_comment() == "a note"
    assert info.get_file_data() == b"hi there"

    # the directory gets its protection from the Rock Ridge PX mode
    sub = vol.get_dir_path_name("Sub")
    assert sub.is_dir()
    assert [e.get_name() for e in sub.get_entries_sorted_by_name()] == ["A", "B"]
    assert vol.get_file_path_name("Sub/A").get_file_data() == b"aaa"
    # lookup is case-insensitive
    assert vol.get_path_name("hello.TXT").get_name() == "Hello.txt"
    vol.close()


@requires_pycdlib
def pycdlib_as_only_record_test(tmp_path):
    # a System Use Area that starts with the Amiga AS entry and has no Rock
    # Ridge entry at all: pycdlib would otherwise not even look at it
    entries = [
        iso_file("File.txt", b"data", comment="a comment", protect=0x1234),
        iso_dir("Dir", [iso_file("X", b"x")], protect=0x0022),
    ]
    vol = _open(tmp_path, entries, volume_id="ASONLY", rr=False)
    f = vol.get_path_name("File.txt")
    assert f.get_protect() == 0x1234
    assert f.get_comment() == "a comment"
    assert f.get_file_data() == b"data"
    assert vol.get_dir_path_name("Dir").get_protect() == 0x0022
    vol.close()


@requires_pycdlib
def pycdlib_volume_info_test(tmp_path):
    entries = [iso_file("F", b"x" * 3000)]
    vol = _open(tmp_path, entries, rr=False)
    assert vol.get_dos_type() == 0x49534F00
    assert vol.get_total_blocks() > 0
    # 3000 bytes need two 2048-byte blocks
    assert vol.get_used_blocks() == 2
    vol.close()


@requires_pycdlib
def pycdlib_matches_builtin_test(tmp_path):
    # both backends must agree on names, sizes, protection and data
    from amitools.fs.cdrom import ISO9660Volume

    entries = [
        iso_file("Mixed.txt", b"hello", comment="c", protect=0x1234),
        iso_dir("Sub", [iso_file("Inner", b"inner data")]),
    ]
    path = build_iso(str(tmp_path / "disc.iso"), entries, volume_id="BOTH", rr=True)

    builtin = ISO9660Volume(make_iso_blkdev(path)).open()
    pycd = CdromVolume(make_iso_blkdev(path), backend="pycdlib").open()

    def snapshot(vol):
        out = []

        def walk(node, prefix):
            for entry in node.get_entries_sorted_by_name():
                rel = prefix + entry.get_name()
                out.append(
                    (
                        rel,
                        entry.is_dir(),
                        entry.get_size(),
                        entry.get_protect(),
                        entry.get_comment(),
                    )
                )
                if entry.is_dir():
                    walk(entry, rel + "/")

        walk(vol.get_root_dir(), "")
        return out

    assert snapshot(builtin) == snapshot(pycd)
    assert builtin.get_file_path_name("Sub/Inner").get_file_data() == (
        pycd.get_file_path_name("Sub/Inner").get_file_data()
    )
    builtin.close()
    pycd.close()


def pycdlib_missing_error_test(tmp_path):
    if HAS_PYCDLIB:
        pytest.skip("pycdlib is installed")
    path = build_iso(str(tmp_path / "disc.iso"), [iso_file("F", b"x")])
    with pytest.raises(ImportError) as exc:
        CdromVolume(make_iso_blkdev(path), backend="pycdlib").open()
    assert "pycdlib" in str(exc.value)
