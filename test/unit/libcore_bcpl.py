"""BCPL trampolines and the Global Vector slot trap helper.

Covers steps 1-2 of ``vibe/OLD_DOS.md``: the native ``BCPL_jsr``/``BCPL_rts``
block, the multiply/divmod helpers, and the ``trap #tid ; jmp (a6)`` slot
patcher.  The DOS wiring itself is exercised by the end-to-end shell tests.
"""

from amitools.vamos.libcore.bcpl import (
    BCPL_FRAME_SIZE,
    BcplSlotPatcher,
    BcplTrampolines,
    CALL_IN_OFF,
    EXIT_STUB_OFF,
    RTS_OFF,
    TRAMP_SIZE,
    assemble_trampolines,
)
from amitools.vamos.machine import Code, DisAsm, Machine, Runtime
from amitools.vamos.machine.mock import MockCPU, MockMemory, MockTraps
from amitools.vamos.machine.regs import (
    REG_A1,
    REG_A3,
    REG_A4,
    REG_A5,
    REG_A6,
    REG_D0,
    REG_D1,
    REG_D2,
)
from amitools.vamos.mem import MemoryAlloc

_EXIT_ADDR = 0x00000400


def _env(size_kib=64):
    mem = MockMemory(size_kib=size_kib)
    alloc = MemoryAlloc(mem)
    cpu = MockCPU()
    traps = MockTraps()
    return mem, alloc, cpu, traps


def trampolines_layout_test():
    words = assemble_trampolines(0x001, 0x002, _EXIT_ADDR)
    assert len(words) * 2 == TRAMP_SIZE
    # BCPL_jsr body
    assert words[0] == 0x265F  # movea.l (a7)+,a3
    assert words[1:4] == [0x48F1, 0x1A00, 0x08F4]
    assert words[4] == 0xD3C0  # adda.l d0,a1
    assert words[5:7] == [0x48D1, 0x001E]
    assert words[7] == 0x4ED4  # jmp (a4)
    # the multiply/divmod branches must sit at +0x10 / +0x12
    assert words[8] == 0x6002
    assert words[9] == 0x6004
    assert words[10] == 0xA001
    assert words[11] == 0x4E75
    assert words[12] == 0xA002
    assert words[13] == 0x4E75
    # BCPL_rts at RTS_OFF
    off = RTS_OFF // 2
    assert words[off] == 0x4CE9
    assert words[off + 1] == 0x0A00
    assert words[off + 2] == 0xFFF4
    assert words[off + 3] == 0x2869
    assert words[off + 4] == 0xFFFC
    assert words[off + 5] == 0x4ED3
    # the call-in is the BCPL_jsr prologue without the return-address pop
    off = CALL_IN_OFF // 2
    assert words[off : off + 7] == [
        0x48F1,
        0x1A00,
        0x08F4,
        0xD3C0,
        0x48D1,
        0x001E,
        0x4ED4,
    ]
    # the exit stub mirrors D1 -> D0 and jumps to the run-exit trap
    off = EXIT_STUB_OFF // 2
    assert words[off] == 0x2001  # move.l d1,d0
    assert words[off + 1] == 0x4EF9  # jmp (xxx).l
    assert words[off + 2] == (_EXIT_ADDR >> 16) & 0xFFFF
    assert words[off + 3] == _EXIT_ADDR & 0xFFFF


def trampolines_block_test():
    mem, alloc, cpu, traps = _env()
    tramp = BcplTrampolines(alloc, traps, cpu, _EXIT_ADDR)
    assert tramp.jsr_addr != 0
    assert tramp.rts_addr == tramp.jsr_addr + RTS_OFF
    assert tramp.call_in_addr == tramp.jsr_addr + CALL_IN_OFF
    assert tramp.exit_stub_addr == tramp.jsr_addr + EXIT_STUB_OFF
    assert traps.get_num_traps() == 2

    data = mem.r_block(tramp.jsr_addr, TRAMP_SIZE)
    dis = DisAsm.create("68000")
    text = " | ".join(t for _, _, t in dis.disassemble_block(data))
    norm = " ".join(text.split())
    assert "movea.l (A7)+, A3" in norm
    assert "jmp (A4)" in norm
    assert "jmp (A3)" in norm
    assert "move.l D1, D0" in norm
    assert "jmp $400" in norm

    tramp.free()
    assert traps.get_num_traps() == 0
    assert alloc.is_all_free()


def trampolines_multiply_test():
    _mem, alloc, cpu, traps = _env()
    tramp = BcplTrampolines(alloc, traps, cpu, _EXIT_ADDR)
    cpu.w_reg(REG_D1, 6)
    cpu.w_reg(REG_D2, 7)
    traps.trigger(tramp.mult_tid)
    assert cpu.r_reg(REG_D1) == 42
    # AROS BCPL_jsr_mult leaves the product in D0 as well
    assert cpu.r_reg(REG_D0) == 42
    # signed operands
    cpu.w_reg(REG_D1, (-6) & 0xFFFFFFFF)
    cpu.w_reg(REG_D2, 7)
    traps.trigger(tramp.mult_tid)
    assert cpu.r_reg(REG_D1) == (-42) & 0xFFFFFFFF
    assert cpu.r_reg(REG_D0) == (-42) & 0xFFFFFFFF
    tramp.free()


def trampolines_divmod_test():
    _mem, alloc, cpu, traps = _env()
    tramp = BcplTrampolines(alloc, traps, cpu, _EXIT_ADDR)
    cpu.w_reg(REG_D1, 47)
    cpu.w_reg(REG_D2, 5)
    traps.trigger(tramp.divmod_tid)
    assert cpu.r_reg(REG_D1) == 9
    # the quotient is in D0 too (AROS __divsi3 result)
    assert cpu.r_reg(REG_D0) == 9
    assert cpu.r_reg(REG_D2) == 2
    # truncate toward zero, like C
    cpu.w_reg(REG_D1, (-47) & 0xFFFFFFFF)
    cpu.w_reg(REG_D2, 5)
    traps.trigger(tramp.divmod_tid)
    assert cpu.r_reg(REG_D1) == (-9) & 0xFFFFFFFF
    assert cpu.r_reg(REG_D0) == (-9) & 0xFFFFFFFF
    assert cpu.r_reg(REG_D2) == (-2) & 0xFFFFFFFF
    # divide by zero leaves the registers untouched
    cpu.w_reg(REG_D0, 0x1111)
    cpu.w_reg(REG_D1, 42)
    cpu.w_reg(REG_D2, 0)
    traps.trigger(tramp.divmod_tid)
    assert cpu.r_reg(REG_D0) == 0x1111
    assert cpu.r_reg(REG_D1) == 42
    assert cpu.r_reg(REG_D2) == 0
    tramp.free()


def slot_patcher_test():
    mem, alloc, cpu, traps = _env()
    gv_base = 0x1000
    patcher = BcplSlotPatcher(alloc, traps, gv_base, 8)

    def add_hundred(op, pc):
        cpu.w_reg(REG_D1, cpu.r_reg(REG_D1) + 100)

    stub = patcher.bind(3, add_hundred)
    # the GV slot points at the stub
    assert mem.r32(gv_base + 3 * 4) == stub
    # the stub is `trap #tid ; jmp (a6)`
    op = mem.r16(stub)
    assert (op & 0xF000) == 0xA000
    assert mem.r16(stub + 2) == 0x4ED6
    # a synthetic call through the slot reaches the Python handler
    cpu.w_reg(REG_D1, 1)
    traps.trigger(op & 0xFFF)
    assert cpu.r_reg(REG_D1) == 101

    # negative slots are addressed below the GV base
    stub2 = patcher.bind(-4, add_hundred)
    assert mem.r32(gv_base - 4 * 4) == stub2
    assert stub2 == stub + 4
    assert traps.get_num_traps() == 2

    patcher.free()
    assert traps.get_num_traps() == 0
    assert alloc.is_all_free()


def call_in_enter_test():
    """enter a synthetic BCPL routine through the native call-in.

    The routine returns via ``BCPL_rts`` (A6); the exit stub restores the
    frame, mirrors the BCPL result D1 to D0 and leaves the machine run.
    """
    machine = Machine()
    runtime = Runtime(machine)
    alloc = MemoryAlloc.for_machine(machine)
    mem = machine.get_mem()
    cpu = machine.get_cpu()
    tramp = BcplTrampolines(
        alloc, machine.get_traps(), cpu, machine.get_run_exit_addr()
    )

    # the BCPL START routine: D1 = 0x1234 ; jmp (a6)
    start = alloc.alloc_memory(16, label="BcplStart")
    mem.w16(start.addr, 0x223C)  # move.l #imm,d1
    mem.w32(start.addr + 2, 0x1234)
    mem.w16(start.addr + 6, 0x4ED6)  # jmp (a6)

    stack = alloc.alloc_memory(256, label="BcplStack")
    # leave room below the initial frame for the caller's A4 slot
    lower = stack.addr + 4
    mem.w32(stack.addr, 0xCAFE)  # read back as A4 on the outermost return
    sp = stack.addr + 256 - 4
    regs = {
        REG_D0: BCPL_FRAME_SIZE,
        REG_D1: 0xAB,  # startup packet
        REG_D2: 0,
        REG_A1: lower,
        REG_A3: tramp.exit_stub_addr,
        REG_A4: start.addr,
        REG_A5: tramp.jsr_addr,
        REG_A6: tramp.rts_addr,
    }
    get_regs = [REG_D0, REG_D1, REG_A1, REG_A3, REG_A4]
    rs = runtime.start(Code(tramp.call_in_addr, sp, regs, get_regs))
    assert rs.mach_error is None
    # the exit stub mirrored D1 -> D0
    assert rs.regs[REG_D0] == 0x1234
    assert rs.regs[REG_D1] == 0x1234
    # BCPL_rts restored the frame pointer, the saved A3 and the caller's A4
    assert rs.regs[REG_A1] == lower
    assert rs.regs[REG_A3] == tramp.exit_stub_addr
    assert rs.regs[REG_A4] == 0xCAFE
    # the initial frame: a1/a3/a4 saved below, D1..D4 as the arguments
    assert mem.r32(lower + 0) == lower
    assert mem.r32(lower + 4) == tramp.exit_stub_addr
    assert mem.r32(lower + 8) == start.addr
    assert mem.r32(lower + 12) == 0xAB
    assert mem.r32(lower + 16) == 0
