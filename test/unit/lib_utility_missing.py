"""unit tests for the Stage 2 utility.library functions (UTILITY.md step 2).

Covers the 64-bit math, the length-limited strings, ``VSNPrintf``, the named
object API and ``GetUniqueID``.
"""

from types import SimpleNamespace

import pytest

from amitools.vamos.lib.utility_library import UtilityLibrary
from amitools.vamos.lib.util.namefunc import (
    ANO_Flags,
    ANO_NameSpace,
    ANO_Priority,
    ANO_UserSpace,
    NSF_NODUPS,
    _LN_NAME_OFF,
)
from amitools.vamos.libcore.util import SR_OVERFLOW
from amitools.vamos.libtypes import TagList
from amitools.vamos.machine.mock import MockCPU, MockMemory
from amitools.vamos.machine.regs import (
    REG_A0,
    REG_A1,
    REG_A2,
    REG_D0,
    REG_D1,
    REG_D2,
)
from amitools.vamos.mem import MemoryAlloc


class FakeExec:
    def __init__(self):
        self.replied = []

    def ReplyMsg(self, msg):
        self.replied.append(msg)


@pytest.fixture
def util_ctx():
    mem = MockMemory(size_kib=512)
    alloc = MemoryAlloc(mem)
    exec_lib = FakeExec()
    ctx = SimpleNamespace(
        mem=mem,
        cpu=MockCPU(),
        alloc=alloc,
        proxies=SimpleNamespace(get_exec_lib_proxy=lambda: exec_lib),
    )
    ctx.exec_lib = exec_lib
    lib = UtilityLibrary()
    yield ctx, lib, alloc
    assert alloc.is_all_free()


def _run_strn(lib, ctx, func, dst, src, size):
    ctx.cpu.w_reg(REG_A1, dst)
    ctx.cpu.w_reg(REG_A0, src)
    ctx.cpu.w_reg(REG_D0, size)
    return getattr(lib, func)(ctx)


# ----- GetUniqueID -----


def util_get_unique_id_test(util_ctx):
    ctx, lib, _ = util_ctx
    assert lib.GetUniqueID(ctx) == 1
    assert lib.GetUniqueID(ctx) == 2
    assert lib.GetUniqueID(ctx) == 3


# ----- 64 bit math -----


def util_umult64_test(util_ctx):
    ctx, lib, _ = util_ctx
    ctx.cpu.w_reg(REG_D0, 0xFFFFFFFF)
    ctx.cpu.w_reg(REG_D1, 0xFFFFFFFF)
    # (2^32-1)^2 = 0xFFFFFFFE_00000001
    assert lib.UMult64(ctx) == [0xFFFFFFFE, 0x00000001]


def util_smult64_test(util_ctx):
    ctx, lib, _ = util_ctx
    ctx.cpu.w_reg(REG_D0, -2 & 0xFFFFFFFF)
    ctx.cpu.w_reg(REG_D1, 3)
    # -2 * 3 = -6 = 0xFFFFFFFF_FFFFFFFA
    assert lib.SMult64(ctx) == [0xFFFFFFFF, 0xFFFFFFFA]


def util_udivmod64_test(util_ctx):
    ctx, lib, _ = util_ctx
    ctx.cpu.w_reg(REG_D1, 1)  # hi
    ctx.cpu.w_reg(REG_D0, 0)  # lo
    ctx.cpu.w_reg(REG_D2, 2)  # divisor
    # 2^32 / 2 = 2^31
    assert lib.UDivMod64(ctx) == [0x80000000, 0]


def util_udivmod64_overflow_test(util_ctx):
    ctx, lib, _ = util_ctx
    ctx.cpu.w_reg(REG_D1, 1)
    ctx.cpu.w_reg(REG_D0, 0)
    ctx.cpu.w_reg(REG_D2, 1)
    ctx.cpu.w_sr(0)
    assert lib.UDivMod64(ctx) is None
    assert ctx.cpu.r_sr() & SR_OVERFLOW
    # registers are unchanged on overflow
    assert ctx.cpu.r_reg(REG_D0) == 0
    assert ctx.cpu.r_reg(REG_D1) == 1


def util_sdivmod64_test(util_ctx):
    ctx, lib, _ = util_ctx
    dividend = -7 & 0xFFFFFFFFFFFFFFFF
    ctx.cpu.w_reg(REG_D1, (dividend >> 32) & 0xFFFFFFFF)
    ctx.cpu.w_reg(REG_D0, dividend & 0xFFFFFFFF)
    ctx.cpu.w_reg(REG_D2, 2)
    # -7 / 2 = -3 rem -1
    assert lib.SDivMod64(ctx) == [(-3) & 0xFFFFFFFF, (-1) & 0xFFFFFFFF]


def util_sdivmod64_overflow_test(util_ctx):
    ctx, lib, _ = util_ctx
    # 2^62 / 1 does not fit in 32 bits
    ctx.cpu.w_reg(REG_D1, 0x40000000)
    ctx.cpu.w_reg(REG_D0, 0)
    ctx.cpu.w_reg(REG_D2, 1)
    ctx.cpu.w_sr(0)
    assert lib.SDivMod64(ctx) is None
    assert ctx.cpu.r_sr() & SR_OVERFLOW


# ----- strings -----


def util_strncpy_test(util_ctx):
    ctx, lib, alloc = util_ctx
    dst = alloc.alloc_memory(16)
    src = alloc.alloc_cstr("hello")
    assert _run_strn(lib, ctx, "Strncpy", dst.addr, src.addr, 16) == dst.addr + 5
    assert ctx.mem.r_cstr(dst.addr) == "hello"
    alloc.free_cstr(src)
    alloc.free_memory(dst)


def util_strncpy_truncated_test(util_ctx):
    ctx, lib, alloc = util_ctx
    dst = alloc.alloc_memory(4)
    src = alloc.alloc_cstr("hello")
    assert _run_strn(lib, ctx, "Strncpy", dst.addr, src.addr, 4) == 0
    # partial copy, still NUL terminated
    assert ctx.mem.r_cstr(dst.addr) == "hel"
    alloc.free_cstr(src)
    alloc.free_memory(dst)


def util_strncpy_edge_test(util_ctx):
    ctx, lib, alloc = util_ctx
    dst = alloc.alloc_memory(8)
    # NULL dst and zero size fail immediately
    assert _run_strn(lib, ctx, "Strncpy", 0, 0, 8) == 0
    assert _run_strn(lib, ctx, "Strncpy", dst.addr, 0, 0) == 0
    # NULL src is the empty string
    assert _run_strn(lib, ctx, "Strncpy", dst.addr, 0, 8) == dst.addr
    assert ctx.mem.r_cstr(dst.addr) == ""
    alloc.free_memory(dst)


def util_strncat_test(util_ctx):
    ctx, lib, alloc = util_ctx
    dst = alloc.alloc_memory(8)
    ctx.mem.w_cstr(dst.addr, "ab")
    src = alloc.alloc_cstr("cde")
    assert _run_strn(lib, ctx, "Strncat", dst.addr, src.addr, 8) == dst.addr + 5
    assert ctx.mem.r_cstr(dst.addr) == "abcde"
    alloc.free_cstr(src)
    alloc.free_memory(dst)


def util_strncat_truncated_test(util_ctx):
    ctx, lib, alloc = util_ctx
    dst = alloc.alloc_memory(4)
    ctx.mem.w_cstr(dst.addr, "ab")
    src = alloc.alloc_cstr("cde")
    # only one byte fits before the terminating NUL
    assert _run_strn(lib, ctx, "Strncat", dst.addr, src.addr, 4) == 0
    assert ctx.mem.r_cstr(dst.addr) == "abc"
    alloc.free_cstr(src)
    alloc.free_memory(dst)


# ----- VSNPrintf -----


def _run_vsnprintf(ctx, lib, buffer, bufsize, fmt, data):
    ctx.cpu.w_reg(REG_A0, buffer)
    ctx.cpu.w_reg(REG_D0, bufsize)
    ctx.cpu.w_reg(REG_A1, fmt)
    ctx.cpu.w_reg(REG_A2, data)
    return lib.VSNPrintf(ctx)


def util_vsnprintf_test(util_ctx):
    ctx, lib, alloc = util_ctx
    fmt = alloc.alloc_cstr("hi")
    buf = alloc.alloc_memory(8)
    assert _run_vsnprintf(ctx, lib, buf.addr, 8, fmt.addr, 0) == 3
    assert ctx.mem.r_cstr(buf.addr) == "hi"
    alloc.free_cstr(fmt)
    alloc.free_memory(buf)


def util_vsnprintf_truncated_test(util_ctx):
    ctx, lib, alloc = util_ctx
    fmt = alloc.alloc_cstr("hello")
    buf = alloc.alloc_memory(2)
    assert _run_vsnprintf(ctx, lib, buf.addr, 2, fmt.addr, 0) == 6
    assert ctx.mem.r_cstr(buf.addr) == "h"
    alloc.free_cstr(fmt)
    alloc.free_memory(buf)


def util_vsnprintf_size_only_test(util_ctx):
    ctx, lib, alloc = util_ctx
    fmt = alloc.alloc_cstr("hello")
    assert _run_vsnprintf(ctx, lib, 0, 0, fmt.addr, 0) == 6
    alloc.free_cstr(fmt)


def util_vsnprintf_args_test(util_ctx):
    ctx, lib, alloc = util_ctx
    fmt = alloc.alloc_cstr("%s")
    text = alloc.alloc_cstr("world")
    args = alloc.alloc_memory(4)
    ctx.mem.w32(args.addr, text.addr)
    buf = alloc.alloc_memory(16)
    assert _run_vsnprintf(ctx, lib, buf.addr, 16, fmt.addr, args.addr) == 6
    assert ctx.mem.r_cstr(buf.addr) == "world"
    alloc.free_memory(buf)
    alloc.free_memory(args)
    alloc.free_cstr(text)
    alloc.free_cstr(fmt)


# ----- named objects -----


def util_named_object_basic_test(util_ctx):
    ctx, lib, alloc = util_ctx
    name = alloc.alloc_cstr("foo")
    obj = lib.AllocNamedObjectA(ctx, name.addr, 0)
    assert obj != 0
    # no user space requested
    assert ctx.mem.r32(obj) == 0
    name_ptr = lib.NamedObjectName(ctx, obj)
    assert name_ptr != 0
    assert ctx.mem.r_cstr(name_ptr) == "foo"
    # add to the root namespace
    assert lib.AddNamedObject(ctx, 0, obj) == 1
    # an object already in a space cannot be added again
    assert lib.AddNamedObject(ctx, 0, obj) == 0
    # find bumps the use count
    found = lib.FindNamedObject(ctx, 0, name.addr, 0)
    assert found == obj
    lib.ReleaseNamedObject(ctx, found)
    lib.ReleaseNamedObject(ctx, obj)
    lib.FreeNamedObject(ctx, obj)
    alloc.free_cstr(name)


def util_named_object_userspace_test(util_ctx):
    ctx, lib, alloc = util_ctx
    name = alloc.alloc_cstr("bar")
    tags = TagList.alloc(ctx.alloc, (ANO_UserSpace, 64), (ANO_Priority, 5))
    obj = lib.AllocNamedObjectA(ctx, name.addr, tags.get_addr())
    assert obj != 0
    assert ctx.mem.r32(obj) != 0
    lib.FreeNamedObject(ctx, obj)
    tags.free()
    alloc.free_cstr(name)


def util_named_object_nodups_test(util_ctx):
    ctx, lib, alloc = util_ctx
    ns_name = alloc.alloc_cstr("ns")
    ns_tags = TagList.alloc(ctx.alloc, (ANO_NameSpace, 1), (ANO_Flags, NSF_NODUPS))
    ns = lib.AllocNamedObjectA(ctx, ns_name.addr, ns_tags.get_addr())
    assert ns != 0
    n1 = alloc.alloc_cstr("dup")
    n2 = alloc.alloc_cstr("dup")
    o1 = lib.AllocNamedObjectA(ctx, n1.addr, 0)
    o2 = lib.AllocNamedObjectA(ctx, n2.addr, 0)
    assert lib.AddNamedObject(ctx, ns, o1) == 1
    # NODUPS rejects the duplicate name
    assert lib.AddNamedObject(ctx, ns, o2) == 0
    # search a sub namespace
    assert lib.FindNamedObject(ctx, ns, n1.addr, 0) == o1
    lib.ReleaseNamedObject(ctx, o1)
    lib.FreeNamedObject(ctx, o1)
    lib.FreeNamedObject(ctx, o2)
    lib.FreeNamedObject(ctx, ns)
    ns_tags.free()
    for mem in (ns_name, n1, n2):
        alloc.free_cstr(mem)


def util_rem_named_object_test(util_ctx):
    ctx, lib, alloc = util_ctx
    name = alloc.alloc_cstr("rem")
    obj = lib.AllocNamedObjectA(ctx, name.addr, 0)
    lib.AddNamedObject(ctx, 0, obj)
    msg = alloc.alloc_memory(20)
    # the object still has one user: the message is queued
    lib.RemNamedObject(ctx, obj, msg.addr)
    assert ctx.mem.r32(msg.addr + _LN_NAME_OFF) == obj
    assert ctx.exec_lib.replied == []
    # releasing the last user removes the object and replies the message
    lib.ReleaseNamedObject(ctx, obj)
    assert ctx.exec_lib.replied == [msg.addr]
    assert ctx.mem.r32(msg.addr + _LN_NAME_OFF) == obj
    lib.FreeNamedObject(ctx, obj)
    alloc.free_memory(msg)
    alloc.free_cstr(name)


def util_attempt_rem_named_object_test(util_ctx):
    ctx, lib, alloc = util_ctx
    name = alloc.alloc_cstr("att")
    obj = lib.AllocNamedObjectA(ctx, name.addr, 0)
    lib.AddNamedObject(ctx, 0, obj)
    found = lib.FindNamedObject(ctx, 0, name.addr, 0)  # use count 2
    assert lib.AttemptRemNamedObject(ctx, obj) == 0
    lib.ReleaseNamedObject(ctx, found)  # use count 1
    assert lib.AttemptRemNamedObject(ctx, obj) == 1
    lib.FreeNamedObject(ctx, obj)
    alloc.free_cstr(name)


def util_named_object_finish_test(util_ctx):
    ctx, lib, alloc = util_ctx
    name = alloc.alloc_cstr("fin")
    lib.AllocNamedObjectA(ctx, name.addr, 0)
    # finish_lib frees the objects the guest did not release
    lib.finish_lib(ctx)
    alloc.free_cstr(name)
