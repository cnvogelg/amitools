"""graphics.library calls on a RastPort outside RAM are ignored (issue #216).

The Vampire's Castle BBS door calls Move() with a pointer that is no RastPort
at all (0x04300000).  On real hardware the write to unmapped memory goes
nowhere; vamos aborted the whole run with a memory error instead.
"""

from types import SimpleNamespace

import pytest

from amitools.vamos.lib.graphics_library import GraphicsLibrary
from amitools.vamos.lib.graphics import RastPortStruct
from amitools.vamos.machine import Machine
from amitools.vamos.machine.regs import REG_A0, REG_A1, REG_D0, REG_D1

BAD_RP = 0x04300000


@pytest.fixture
def gfx():
    machine = Machine()
    ctx = SimpleNamespace(mem=machine.get_mem(), cpu=machine.get_cpu())
    yield SimpleNamespace(lib=GraphicsLibrary(), ctx=ctx, cpu=ctx.cpu)
    machine.cleanup()


@pytest.mark.parametrize(
    "func", ["Move", "Draw", "RectFill", "SetAPen", "SetBPen", "SetDrMd"]
)
def graphics_register_rastport_outside_ram_test(gfx, func):
    gfx.cpu.w_reg(REG_A1, BAD_RP)
    gfx.cpu.w_reg(REG_D0, 6)
    gfx.cpu.w_reg(REG_D1, 0)
    # must not raise a memory error
    getattr(gfx.lib, func)(gfx.ctx)


def graphics_null_rastport_test(gfx):
    gfx.cpu.w_reg(REG_A1, 0)
    gfx.cpu.w_reg(REG_D0, 6)
    gfx.cpu.w_reg(REG_D1, 7)
    # cp_x/cp_y of a RastPort at NULL would overwrite the trace vector
    vector = gfx.ctx.mem.r32(0x24)
    gfx.lib.Move(gfx.ctx)
    # NULL is no RastPort: the exception vector stays untouched
    assert gfx.ctx.mem.r32(0x24) == vector


def graphics_text_rastport_outside_ram_test(gfx):
    gfx.cpu.w_reg(REG_A1, BAD_RP)
    gfx.cpu.w_reg(REG_A0, 0x1000)
    gfx.cpu.w_reg(REG_D0, 3)
    gfx.lib.Text(gfx.ctx)
    gfx.cpu.w_reg(REG_D0, 3)
    gfx.lib.TextLength(gfx.ctx)
    assert gfx.cpu.r_reg(REG_D0) == 0


def graphics_typed_rastport_outside_ram_test(gfx):
    lib, ctx = gfx.lib, gfx.ctx
    assert lib.GetAPen(ctx, BAD_RP) == 0
    assert lib.GetBPen(ctx, BAD_RP) == 0
    assert lib.GetDrMd(ctx, BAD_RP) == 0
    lib.SetABPenDrMd(ctx, BAD_RP, 1, 2, 1)
    assert lib.WritePixel(ctx, BAD_RP, 1, 1) == 0xFFFFFFFF
    lib.EraseRect(ctx, BAD_RP, 0, 0, 10, 10)


def graphics_move_rastport_in_ram_test(gfx):
    # a RastPort in RAM is still written as before
    rp_addr = 0x2000
    gfx.cpu.w_reg(REG_A1, rp_addr)
    gfx.cpu.w_reg(REG_D0, 6)
    gfx.cpu.w_reg(REG_D1, 0xFFFE)
    gfx.lib.Move(gfx.ctx)
    rp = RastPortStruct(gfx.ctx.mem, rp_addr)
    assert rp.cp_x.get() == 6
    assert rp.cp_y.get() == -2
