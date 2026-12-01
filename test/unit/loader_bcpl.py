"""BCPL segment probe and Global Vector init table decode (OLD_DOS.md step 3).

A BCPL program is recognised by the GV init table stored at the end of its
hunk data (RKRM DOS §11.5.4; AROS ``BCPL_InstallSeg``).  These tests decode the
real 1.3 fixtures and check that the C/assembler binaries are rejected; a case
whose fixture is absent is skipped (the copyrighted files are extracted
locally, see ``test/bcpl/README.md``).
"""

import os

import pytest

from amitools.vamos.loader import SegList, SegmentLoader, decode_bcpl_table
from amitools.vamos.machine.mock import MockMemory
from amitools.vamos.mem import MemoryAlloc

_HERE = os.path.dirname(__file__)
_SHELL_DIR = os.path.join(_HERE, "..", "shell-seg")
_BCPL_DIR = os.path.join(_HERE, "..", "bcpl")

# 1.3 shell and the BCPL C: commands are genuine BCPL programs
_BCPL_FILES = [
    os.path.join(_SHELL_DIR, "Shell-Seg-1.3"),
    os.path.join(_BCPL_DIR, "Echo-1.3"),
    os.path.join(_BCPL_DIR, "Type-1.3"),
]

# the C/assembler shells carry a BCPL-compatible entry stub at seg+8 but their
# first longword is 0, so the binder must reject them
_C_SHELLS = [
    "Shell-Seg-37.69",
    "Shell-Seg-39.13",
    "Shell-Seg-40.2",
    "Shell-Seg-45.7",
    "Shell-Seg-46.10",
    "Shell-Seg-47.47",
    "Shell-Seg-47.48",
]


def _require(path):
    if not os.path.exists(path):
        pytest.skip("fixture not available: %s" % path)
    return path


def _load(path, size_kib=1024):
    mem = MockMemory(size_kib=size_kib)
    alloc = MemoryAlloc(mem)
    loader = SegmentLoader(alloc)
    with open(path, "rb") as f:
        baddr = loader.load_seglist(f, name=os.path.basename(path))
    return mem, alloc, loader, SegList(alloc, baddr)


# ----- the decoder on a synthetic segment -----


def _make_segment(mem, addr, size, off, gv_size, pairs, terminator=0):
    """write a minimal BCPL segment header at ``addr``"""
    mem.w32(addr, off)
    mem.w32(addr + (off - 1) * 4, gv_size)
    pos = off - 2
    for func_off, index in pairs:
        mem.w32(addr + pos * 4, func_off)
        mem.w32(addr + (pos - 1) * 4, index & 0xFFFFFFFF)
        pos -= 2
    mem.w32(addr + pos * 4, terminator)


def bcpl_decode_rejects_zero_offset_test():
    mem = MockMemory(size_kib=4)
    addr = 0x100
    mem.w32(addr, 0)  # a C shell: first longword 0
    assert decode_bcpl_table(mem, addr, 64) is None


def bcpl_decode_rejects_out_of_range_offset_test():
    mem = MockMemory(size_kib=4)
    addr = 0x100
    mem.w32(addr, 1000)  # an instruction: off * 4 > size
    assert decode_bcpl_table(mem, addr, 64) is None


def bcpl_decode_rejects_bad_func_offset_test():
    mem = MockMemory(size_kib=4)
    addr = 0x100
    size = 64
    off = size // 4  # 16
    _make_segment(mem, addr, size, off, 32, [(0x1000, 1)])  # func beyond data
    assert decode_bcpl_table(mem, addr, size) is None


def bcpl_decode_rejects_missing_terminator_test():
    mem = MockMemory(size_kib=4)
    addr = 0x100
    size = 64
    off = 8
    mem.w32(addr, off)
    mem.w32(addr + (off - 1) * 4, 32)  # gv size
    # every pair has a non-zero func offset: never terminates
    for i in range(4):
        mem.w32(addr + (off - 2 - 2 * i) * 4, 4)
        mem.w32(addr + (off - 3 - 2 * i) * 4, 1)
    assert decode_bcpl_table(mem, addr, size) is None


def bcpl_decode_synthetic_test():
    mem = MockMemory(size_kib=4)
    addr = 0x100
    size = 64
    off = 8
    _make_segment(mem, addr, size, off, 133, [(4, 1), (0x20, -1)])
    table = decode_bcpl_table(mem, addr, size)
    assert table is not None
    assert table.gv_size == 133
    assert table.entries == [(1, addr + 4), (-1, addr + 0x20)]


# ----- the real fixtures -----


@pytest.mark.parametrize("path", _BCPL_FILES)
def bcpl_decode_real_bcpl_test(path):
    _require(path)
    _mem, _alloc, _loader, seglist = _load(path)
    assert seglist.is_bcpl()
    found_start = False
    for seg in seglist:
        table = seg.get_bcpl_table()
        if table is None:
            continue
        for index, addr in table.entries:
            if index == 1:
                # the program segment installs START at prog_start + 4
                assert addr == seg.get_addr() + 4
                found_start = True
    assert found_start


def bcpl_decode_shell_seg_size_test():
    path = _require(os.path.join(_SHELL_DIR, "Shell-Seg-1.3"))
    _mem, _alloc, _loader, seglist = _load(path)
    seg = seglist.get_segment()
    assert seglist.is_bcpl()
    table = seg.get_bcpl_table()
    assert table.gv_size == 133
    assert table.entries == [(1, seg.get_addr() + 4)]
    # START is the first code longword after the segment's offset longword
    assert table.entries[0][1] == seglist.get_start_pc() + 4


def bcpl_decode_two_segment_command_test():
    path = _require(os.path.join(_BCPL_DIR, "Echo-1.3"))
    _mem, _alloc, _loader, seglist = _load(path)
    segs = seglist.get_all_segments()
    assert len(segs) == 2
    # segment 0 is the shared BCPL runtime, segment 1 is the program
    assert not segs[0].is_bcpl()
    assert segs[1].is_bcpl()
    assert seglist.is_bcpl()
    assert segs[1].get_bcpl_table().entries == [(1, segs[1].get_addr() + 4)]


@pytest.mark.parametrize("name", _C_SHELLS)
def bcpl_decode_c_shell_rejected_test(name):
    path = _require(os.path.join(_SHELL_DIR, name))
    _mem, _alloc, _loader, seglist = _load(path)
    assert not seglist.is_bcpl()
    for seg in seglist:
        assert seg.get_bcpl_table() is None
