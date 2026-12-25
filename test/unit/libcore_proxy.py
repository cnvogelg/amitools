import pytest

from amitools.vamos.libcore import LibCtx, LibProxyGen
from amitools.vamos.libcore.util import SR_NEGATIVE, SR_ZERO, set_sr_from_d0
from amitools.vamos.lib.vamos_test_library import VamosTestLibrary
from amitools.vamos.machine.mock import MockMachine
from amitools.vamos.machine import Runtime
from amitools.vamos.mem import MemoryAlloc
from amitools.fd import read_lib_fd
from amitools.vamos.machine.regs import REG_A0, REG_D0, REG_D1
from amitools.vamos.libtypes import TagList


def _create_ctx():
    machine = MockMachine()
    runtime = Runtime(machine)
    alloc = MemoryAlloc.for_machine(machine)
    return LibCtx(machine, runtime.run, alloc)


def _create_fd():
    name = "vamostest.library"
    VamosTestLibrary()
    fd = read_lib_fd(name)
    return fd


class MyStub:
    def __init__(self, ctx):
        self.ctx = ctx
        self.hello_count = 0
        self.hello_kwargs = None
        self.string_count = 0
        self.string_kwargs = None
        self.string_reg_a0 = None
        self.tag_val = None
        self.tag_list = None
        self.tag_data = None

    def PrintHello(self, **kwargs):
        self.hello_count += 1
        self.hello_kwargs = kwargs
        self.ctx.cpu.w_reg(REG_D0, self.hello_count)
        return self.hello_count

    def PrintString(self, **kwargs):
        self.string_count += 1
        self.string_kwargs = kwargs
        self.string_reg_a0 = self.ctx.cpu.r_reg(REG_A0)
        self.string_txt = self.ctx.mem.r_cstr(self.string_reg_a0)
        self.ctx.cpu.w_reg(REG_D0, self.string_count)
        self.ctx.cpu.w_reg(REG_D1, 2 * self.string_count)
        return (self.string_count, 2 * self.string_count)

    def MyFindTagData(self, **kwwargs):
        print("HALLO")
        self.tag_val = self.ctx.cpu.r_reg(REG_D0)
        self.tag_list = self.ctx.cpu.r_reg(REG_A0)
        tag_list = TagList(mem=self.ctx.mem, addr=self.tag_list)
        result = 0
        for tag in tag_list:
            if tag.get_tag() == self.tag_val:
                result = tag.get_data()
        self.tag_data = result
        self.ctx.cpu.w_reg(REG_D0, result)
        return result


class MyRuntime:
    def __init__(self):
        self.code = None
        self.name = None
        self.regs = None

    def run(self, code, name=None):
        self.code = code
        self.name = name
        if len(code.get_regs) == 2:
            self.regs = {REG_D0: 23, REG_D1: 42}
        else:
            self.regs = {REG_D0: 11}
        return self


def libcore_proxy_gen_stub_test():
    ctx = _create_ctx()
    lib_fd = _create_fd()
    gen = LibProxyGen()
    stub = MyStub(ctx)
    # generate proxy type
    VamosTestProxy = gen.gen_proxy_for_stub("VamosTestProxy", lib_fd, stub)
    # check some functions
    type_dict = VamosTestProxy.__dict__
    assert "PrintString" in type_dict
    assert "PrintHello" in type_dict
    # create proxy instance
    proxy = VamosTestProxy(ctx)
    # call hello
    assert stub.hello_count == 0
    ret = proxy.PrintHello()
    assert ret == 1
    assert stub.hello_count == 1
    assert ctx.cpu.r_reg(REG_D0) == stub.hello_count
    # call hello with kwargs
    assert stub.hello_count == 1
    ret = proxy.PrintHello(what="why")
    assert ret == 2
    assert stub.hello_count == 2
    assert stub.hello_kwargs == {"what": "why"}
    assert ctx.cpu.r_reg(REG_D0) == stub.hello_count
    # call string
    ctx.mem.w_cstr(0x10, "hello, world!")
    assert stub.string_count == 0
    ret = proxy.PrintString(0x10, ret_d1=True)
    assert ret == (1, 2)
    assert stub.string_count == 1
    assert stub.string_reg_a0 == 0x10
    assert stub.string_txt == "hello, world!"
    assert ctx.cpu.r_reg(REG_D0) == stub.string_count
    assert ctx.cpu.r_reg(REG_D1) == stub.string_count * 2
    # call string with kwargs
    ctx.mem.w_cstr(0x20, "hi!")
    assert stub.string_count == 1
    ret = proxy.PrintString(0x20, ret_d1=True, foo="bar")
    assert ret == (2, 4)
    assert stub.string_count == 2
    assert stub.string_reg_a0 == 0x20
    assert stub.string_txt == "hi!"
    assert stub.string_kwargs == {"foo": "bar"}
    assert ctx.cpu.r_reg(REG_D0) == stub.string_count
    assert ctx.cpu.r_reg(REG_D1) == stub.string_count * 2
    # call string stub with auto allocated string
    ret = proxy.PrintString("hoho!", ret_d1=True)
    assert ret == (3, 6)
    assert stub.string_count == 3
    assert stub.string_txt == "hoho!"
    assert ctx.cpu.r_reg(REG_D0) == stub.string_count
    assert ctx.cpu.r_reg(REG_D1) == stub.string_count * 2
    # ensure that positional arguments are here
    with pytest.raises(AssertionError):
        proxy.PrintString()
    with pytest.raises(AssertionError):
        proxy.PrintString(1, 2)

    # call with in-place tag list
    ret = proxy.MyFindTagData(101, [(100, 23), (101, 42), (102, "hello")])
    assert ret == 42
    assert stub.tag_val == 101
    assert stub.tag_data == 42


def libcore_proxy_gen_stub_cc_test():
    ctx = _create_ctx()
    lib_fd = _create_fd()
    gen = LibProxyGen()
    stub = MyStub(ctx)
    VamosTestProxy = gen.gen_proxy_for_stub("VamosTestProxy", lib_fd, stub)
    proxy = VamosTestProxy(ctx)

    assert proxy.PrintHello() == 1
    assert ctx.cpu.r_sr() & SR_ZERO == 0x0000
    assert ctx.cpu.r_sr() & SR_NEGATIVE == 0x0000

    ctx.cpu.w_reg(REG_D0, 0)
    set_sr_from_d0(ctx)
    assert ctx.cpu.r_sr() & SR_ZERO == SR_ZERO
    assert ctx.cpu.r_sr() & SR_NEGATIVE == 0x0000

    ctx.cpu.w_reg(REG_D0, 0xFFFFFFFF)
    set_sr_from_d0(ctx)
    assert ctx.cpu.r_sr() & SR_ZERO == 0x0000
    assert ctx.cpu.r_sr() & SR_NEGATIVE == SR_NEGATIVE


def libcore_proxy_gen_libcall_test():
    runtime = MyRuntime()
    ctx = _create_ctx()
    ctx.runner = runtime.run
    lib_fd = _create_fd()
    gen = LibProxyGen()
    base_addr = 0x1000
    # gen prxoy
    VamosTestProxy = gen.gen_proxy_for_libcall("VamosTestProxy", lib_fd)
    # check some functions
    type_dict = VamosTestProxy.__dict__
    assert "PrintString" in type_dict
    assert "PrintHello" in type_dict
    # create proxy instance
    proxy = VamosTestProxy(ctx, base_addr)
    # call hello
    ret = proxy.PrintHello()
    assert ret == 11
    assert runtime.code.set_regs == {}
    assert runtime.code.get_regs == [REG_D0]
    # call string
    ret = proxy.PrintString(0x10, ret_d1=True)
    assert ret == (23, 42)
    assert runtime.code.set_regs == {REG_A0: 0x10}
    assert runtime.code.get_regs == [REG_D0, REG_D1]
    # ensure that positional arguments are here
    with pytest.raises(AssertionError):
        proxy.PrintString()
    with pytest.raises(AssertionError):
        proxy.PrintString(1, 2)
