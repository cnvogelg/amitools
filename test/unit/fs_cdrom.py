"""Built-in ISO9660 / Rock Ridge / Amiga-``AS`` reader tests.

The images are built at run time by :mod:`cdrom_iso`; nothing is committed.
"""

import struct

import pytest
from cdrom_iso import build_iso, iso_dir, iso_file, make_iso_blkdev

from amitools.fs.cdrom import (
    DOS_TYPE_ISO,
    ISO9660Dir,
    ISO9660File,
    ISO9660Volume,
)
from amitools.fs.cdrom import rockridge


def _open(tmp_path, entries, **kwargs):
    path = build_iso(str(tmp_path / "disc.iso"), entries, **kwargs)
    blkdev = make_iso_blkdev(path)
    volume = ISO9660Volume(blkdev)
    volume.open()
    return volume


def plain_iso_test(tmp_path):
    entries = [
        iso_file("HELLO.TXT", b"hello from a CD\n"),
        iso_dir("SUB", [iso_file("A.TXT", b"aaa")]),
    ]
    volume = _open(tmp_path, entries, volume_id="TESTCD")
    assert volume.valid
    assert volume.get_volume_name() == "TESTCD"
    assert volume.get_dos_type() == DOS_TYPE_ISO
    assert volume.get_total_blocks() > 0

    root = volume.get_root_dir()
    assert isinstance(root, ISO9660Dir)
    assert root.get_name() == "TESTCD"
    names = {e.get_name() for e in root.get_entries()}
    assert names == {"HELLO.TXT", "SUB"}

    f = root.get_entry("HELLO.TXT")
    assert isinstance(f, ISO9660File)
    assert f.get_size() == len(b"hello from a CD\n")
    assert f.get_file_data() == b"hello from a CD\n"
    # a partial read
    assert f.read(0, 5) == b"hello"
    assert f.read(6) == b"from a CD\n"

    sub = root.get_entry("SUB")
    assert sub.is_dir()
    a = sub.get_entry("A.TXT")
    assert a.get_file_data() == b"aaa"


def lookup_case_insensitive_test(tmp_path):
    entries = [iso_file("MixedCase.TXT", b"x", iso_name="MIXEDCASE.TXT;1")]
    volume = _open(tmp_path, entries)
    assert volume.get_path_name("mixedcase.txt") is not None
    assert volume.get_file_path_name("MIXEDCASE.TXT") is not None
    assert volume.get_path_name("nope") is None


def nested_lookup_test(tmp_path):
    entries = [
        iso_dir("A", [iso_dir("B", [iso_file("C.TXT", b"deep")])]),
    ]
    volume = _open(tmp_path, entries)
    node = volume.get_path_name("A/B/C.TXT")
    assert node is not None
    assert node.get_file_data() == b"deep"
    # '..' climbs back to the root
    assert volume.get_path_name("A/B/..").get_name() == "A"
    assert volume.get_path_name("A/B/../B/C.TXT") is node


def rock_ridge_name_test(tmp_path):
    entries = [
        iso_file("Readme.txt", b"rr", iso_name="README.TXT;1"),
        iso_dir("Docs", [iso_file("Guide.txt", b"g", iso_name="GUIDE.TXT;1")]),
    ]
    volume = _open(tmp_path, entries, rr=True)
    root = volume.get_root_dir()
    # the NM alternate name wins over the ISO name
    assert root.get_entry("Readme.txt") is not None
    assert root.get_entry("README.TXT") is not None
    assert root.get_entry("Readme.txt").get_name() == "Readme.txt"
    docs = root.get_entry("Docs")
    assert docs.get_name() == "Docs"
    assert docs.get_entry("Guide.txt").get_file_data() == b"g"
    # a PX entry gives a protection mask
    assert root.get_entry("Readme.txt").get_protect() is not None


def amiga_as_protection_test(tmp_path):
    entries = [
        iso_file("Protected", b"p", protect=0x00001234),
    ]
    volume = _open(tmp_path, entries, rr=True)
    node = volume.get_root_dir().get_entry("Protected")
    # the Amiga AS protection wins over the Rock Ridge PX mode
    assert node.get_protect() == 0x00001234


def amiga_as_comment_test(tmp_path):
    entries = [
        iso_file("Commented", b"c", comment="a note from the Amiga side"),
    ]
    volume = _open(tmp_path, entries)
    node = volume.get_root_dir().get_entry("Commented")
    assert node.get_comment() == "a note from the Amiga side"


def default_protection_test(tmp_path):
    # no Rock Ridge and no AS: the reader reports the CDFS default mask
    entries = [iso_file("Plain", b"x")]
    volume = _open(tmp_path, entries)
    node = volume.get_root_dir().get_entry("Plain")
    assert node.get_protect() == rockridge.DEFAULT_PROTECT


def used_blocks_test(tmp_path):
    entries = [iso_file("F", b"x" * 3000)]
    volume = _open(tmp_path, entries)
    # 3000 bytes span two 2048-byte blocks
    assert volume.get_used_blocks() == 2


def bad_block_size_test(tmp_path):
    path = build_iso(str(tmp_path / "disc.iso"), [iso_file("F", b"x")])
    from amitools.fs.blkdev.raw_block_device import RawBlockDevice

    blkdev = RawBlockDevice(path, read_only=True, block_bytes=512)
    blkdev.open()
    volume = ISO9660Volume(blkdev)
    with pytest.raises(ValueError):
        volume.open()


def not_an_iso_test(tmp_path):
    from amitools.fs.blkdev.raw_block_device import RawBlockDevice

    path = str(tmp_path / "empty.iso")
    with open(path, "wb") as fh:
        fh.write(b"\x00" * (2048 * 40))
    blkdev = RawBlockDevice(path, read_only=True, block_bytes=2048)
    blkdev.open()
    with pytest.raises(ValueError):
        ISO9660Volume(blkdev).open()


def cdrom_volume_facade_test(tmp_path):
    from amitools.fs.cdrom import CdromVolume

    path = build_iso(str(tmp_path / "disc.iso"), [iso_file("F", b"x")])
    blkdev = make_iso_blkdev(path)
    vol = CdromVolume(blkdev).open()
    assert vol.valid
    # unknown attributes are delegated to the opened reader
    assert vol.get_volume_name() == "TESTCD"
    assert vol.get_root_dir().get_entry("F").get_file_data() == b"x"
    vol.close()
    assert not vol.valid


def _both32(value):
    return struct.pack("<I", value) + struct.pack(">I", value)


def sp_skip_layout_test():
    # the SP payload is [check1, check2, skip]: the reader reads the skip from
    # the third payload byte, not the second
    sua = b"SP\x07\x01\xbe\xef\x05"
    sig, version, payload = next(rockridge.iter_entries(sua))
    assert sig == rockridge.SP
    assert version == 1
    assert payload == b"\xbe\xef\x05"


def as_protection_layout_test():
    # user/zero/multi/protection bytes map to the top-to-bottom protection long
    payload = bytes([0x01, 0x12, 0x00, 0x34, 0x56])
    sua = b"AS" + bytes([4 + len(payload)]) + b"\x01" + payload
    info = rockridge.parse_system_use(sua)
    assert info.amiga_protect == 0x12003456


def as_comment_chunks_test():
    def chunk(text, flags=0x02):
        raw = text.encode("latin-1")
        payload = bytes([flags, len(raw)]) + raw
        return b"AS" + bytes([4 + len(payload)]) + b"\x01" + payload

    # two comment chunks append into one comment (the second continues it)
    info = rockridge.parse_system_use(chunk("Hello ") + chunk("World", 0x06))
    assert info.amiga_comment == "Hello World"


def ce_continuation_test():
    def nm(name):
        raw = name.encode("latin-1")
        return b"NM" + bytes([5 + len(raw)]) + b"\x01\x00" + raw

    cont = nm("Continued.txt")
    ce_payload = _both32(100) + _both32(7) + _both32(len(cont))
    ce = b"CE" + bytes([4 + len(ce_payload)]) + b"\x01" + ce_payload
    calls = []

    def read_area(block, offset, length):
        calls.append((block, offset, length))
        return cont

    info = rockridge.parse_system_use(ce, read_area=read_area)
    assert info.name == "Continued.txt"
    assert calls == [(100, 7, len(cont))]
