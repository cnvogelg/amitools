"""The dos.library BCPL Global Vector (OLD_DOS.md steps 1-3).

``BcplGlobVec`` is the object that owns the system GV and the trampolines; the
integration tests drive the real ``DosLibrary.setup_lib()`` and check the
fields published in the DOS base, with the GV enabled (default) and disabled
(``--no-globvec``).  The binder tests cover ``install_segments()`` (step 3).
"""

import os

import pytest

from amitools.vamos.lib.dos.bcpl import (
    BcplGlobVec,
    GV_DOSBASE,
    GV_NEG_SIZE,
    GV_SLOTS,
    GV_START,
)
from amitools.vamos.libcore.bcpl import RTS_OFF
from amitools.vamos.libstructs import DosLibraryStruct
from amitools.vamos.loader import BcplTable, SegList, SegmentLoader
from amitools.vamos.machine import Machine, MemoryMap, Runtime
from amitools.vamos.machine.mock import MockCPU, MockMemory, MockTraps
from amitools.vamos.mem import MemoryAlloc

_HERE = os.path.dirname(__file__)
_SHELL_DIR = os.path.join(_HERE, "..", "shell-seg")
_BCPL_DIR = os.path.join(_HERE, "..", "bcpl")

_EXIT_ADDR = 0x00000400


def _require(path):
    if not os.path.exists(path):
        pytest.skip("fixture not available: %s" % path)
    return path


def _env(size_kib=64):
    mem = MockMemory(size_kib=size_kib)
    alloc = MemoryAlloc(mem)
    cpu = MockCPU()
    traps = MockTraps()
    return mem, alloc, cpu, traps


def _setup_dos(globvec=True):
    from amitools.vamos.libmgr import SetupLibManager
    from amitools.vamos.path import PathManager
    from amitools.vamos.schedule import Scheduler

    machine = Machine()
    mem_map = MemoryMap(machine)
    mem_map.setup_ram_allocator()
    runtime = Runtime(machine)
    scheduler = Scheduler(machine)
    slm = SetupLibManager(
        machine,
        mem_map,
        runtime.run,
        scheduler,
        PathManager(),
        globvec=globvec,
    )
    slm.setup()
    slm.open_base_libs()
    return machine, slm


def glob_vec_setup_test():
    mem, alloc, cpu, traps = _env()
    gv = BcplGlobVec(alloc, traps, cpu)
    dos_base = 0x20000
    base = gv.setup(dos_base, _EXIT_ADDR)
    assert base == gv.gv_base
    # GV[0] is the positive slot count
    assert mem.r32(base) == GV_SLOTS
    # DOSBase is a value slot
    assert mem.r32(base + GV_DOSBASE * 4) == dos_base
    # the block spans the negative area below the base
    assert gv.mem_obj.addr == base - GV_NEG_SIZE
    # the trampolines are published
    assert gv.jsr_addr != 0
    assert gv.rts_addr == gv.jsr_addr + RTS_OFF
    assert traps.get_num_traps() == 2

    gv.free()
    assert traps.get_num_traps() == 0
    assert alloc.is_all_free()


def dos_library_publishes_gv_test():
    machine, slm = _setup_dos(globvec=True)
    try:
        mem = machine.get_mem()
        struct = DosLibraryStruct(mem, slm.dos_addr)
        gv = struct.dl_GV.aptr
        assert gv != 0
        assert struct.dl_A5.val != 0
        assert struct.dl_A6.val == struct.dl_A5.val + RTS_OFF
        assert struct.dl_A2.val == 0
        # GV[0] holds the slot count and the DOSBase slot points at the base
        assert mem.r32(gv) == GV_SLOTS
        assert mem.r32(gv + GV_DOSBASE * 4) == slm.dos_addr
        assert slm.dos_impl.bcpl is not None
    finally:
        slm.close_base_libs()
        slm.cleanup()


class _FakeSeg:
    """a stand-in segment for the binder unit test"""

    def __init__(self, table):
        self.table = table

    def get_bcpl_table(self):
        return self.table


def glob_vec_install_segments_fake_test():
    """the binder writes in-range slots and skips out-of-range ones"""
    mem, alloc, cpu, traps = _env()
    gv = BcplGlobVec(alloc, traps, cpu)
    base = gv.setup(0x20000, _EXIT_ADDR)
    oob = GV_SLOTS + 5
    table = BcplTable(135, [(1, 0x1234), (-1, 0x9ABC), (oob, 0x5678)])
    assert gv.install_segments([_FakeSeg(table)])
    assert mem.r32(base + GV_START * 4) == 0x1234
    assert mem.r32(base - 1 * 4) == 0x9ABC
    # an index past the allocated positive slots is rejected by the slot check
    assert not gv._valid_slot(oob)
    gv.free()
    assert alloc.is_all_free()


def glob_vec_private_global_slots_test():
    """the GV has headroom for a program's private globals (e.g. C:Type 155-158)

    A 1.3 BCPL program may use slots beyond the public 150; the shared GV must
    be large enough that they do not spill into the stub block.
    """
    mem, alloc, cpu, traps = _env()
    gv = BcplGlobVec(alloc, traps, cpu)
    base = gv.setup(0x20000, _EXIT_ADDR)
    assert GV_SLOTS >= 159
    table = BcplTable(158, [(1, 0x1234), (156, 0x5678)])
    assert gv._valid_slot(156)
    assert gv.install_segments([_FakeSeg(table)])
    assert mem.r32(base + 156 * 4) == 0x5678
    gv.free()
    assert alloc.is_all_free()


def glob_vec_install_segments_no_bcpl_test():
    """a non-BCPL seglist binds nothing and does not report START"""
    mem, alloc, cpu, traps = _env()
    gv = BcplGlobVec(alloc, traps, cpu)
    base = gv.setup(0x20000, _EXIT_ADDR)
    assert not gv.install_segments([_FakeSeg(None)])
    # the START slot is still the value set by setup() (unused: zero)
    assert mem.r32(base + GV_START * 4) == 0
    gv.free()
    assert alloc.is_all_free()


def glob_vec_install_segments_real_test():
    """the binder decodes the real 1.3 shell and installs GV[1]"""
    path = _require(os.path.join(_SHELL_DIR, "Shell-Seg-1.3"))
    mem, alloc, cpu, traps = _env(size_kib=1024)
    gv = BcplGlobVec(alloc, traps, cpu)
    base = gv.setup(0x20000, _EXIT_ADDR)
    loader = SegmentLoader(alloc)
    with open(path, "rb") as f:
        baddr = loader.load_seglist(f, name="Shell-Seg-1.3")
    seglist = SegList(alloc, baddr)
    try:
        assert gv.install_segments(seglist)
        assert mem.r32(base + GV_START * 4) == seglist.get_start_pc() + 4
        # the DOSBase value slot survives the binder
        assert mem.r32(base + GV_DOSBASE * 4) == 0x20000
    finally:
        loader.unload_seglist(baddr)
        gv.free()
    assert alloc.is_all_free()


def glob_vec_install_segments_c_shell_test():
    """a C/assembler shell is rejected by the binder"""
    path = _require(os.path.join(_SHELL_DIR, "Shell-Seg-47.48"))
    mem, alloc, cpu, traps = _env(size_kib=1024)
    gv = BcplGlobVec(alloc, traps, cpu)
    base = gv.setup(0x20000, _EXIT_ADDR)
    loader = SegmentLoader(alloc)
    with open(path, "rb") as f:
        baddr = loader.load_seglist(f, name="Shell-Seg-47.48")
    seglist = SegList(alloc, baddr)
    try:
        assert not gv.install_segments(seglist)
        assert mem.r32(base + GV_START * 4) == 0
    finally:
        loader.unload_seglist(baddr)
        gv.free()
    assert alloc.is_all_free()


def glob_vec_install_segments_two_segment_test():
    """a two-segment BCPL C: command binds START from its program segment"""
    path = _require(os.path.join(_BCPL_DIR, "Echo-1.3"))
    mem, alloc, cpu, traps = _env(size_kib=1024)
    gv = BcplGlobVec(alloc, traps, cpu)
    base = gv.setup(0x20000, _EXIT_ADDR)
    loader = SegmentLoader(alloc)
    with open(path, "rb") as f:
        baddr = loader.load_seglist(f, name="Echo-1.3")
    seglist = SegList(alloc, baddr)
    try:
        segs = seglist.get_all_segments()
        assert gv.install_segments(seglist)
        assert mem.r32(base + GV_START * 4) == segs[1].get_addr() + 4
    finally:
        loader.unload_seglist(baddr)
        gv.free()
    assert alloc.is_all_free()


def dos_library_no_globvec_test():
    machine, slm = _setup_dos(globvec=False)
    try:
        mem = machine.get_mem()
        struct = DosLibraryStruct(mem, slm.dos_addr)
        # --no-globvec leaves the BCPL fields untouched
        assert struct.dl_GV.aptr == 0
        assert struct.dl_A5.val == 0
        assert struct.dl_A6.val == 0
        assert slm.dos_impl.bcpl is None
    finally:
        slm.close_base_libs()
        slm.cleanup()
