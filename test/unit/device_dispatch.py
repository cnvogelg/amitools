from types import SimpleNamespace

from amitools.vamos.dev import (
    CMD_CLEAR,
    CMD_FLUSH,
    CMD_INVALIDATE,
    CMD_READ,
    CMD_RESET,
    CMD_START,
    CMD_STOP,
    CMD_UPDATE,
    CMD_WRITE,
    IOERR_ABORTED,
    IOERR_NOCMD,
    IOERR_OPENFAIL,
    IOF_QUICK,
    DeviceImpl,
    device_command,
)
from amitools.vamos.lib.lexec.port_manager import PortManager
from amitools.vamos.libstructs import IORequestStruct, NodeType, TimeRequestStruct
from amitools.vamos.machine.mock import MockMemory
from amitools.vamos.mem import MemoryAlloc

IOR_ADDR = 0x1000
PORT_ADDR = 0x8000

# devices/timer.h: timer commands follow CMD_NONSTD (9)
TR_GETSYSTIME = 10


class FakeExec:
    """minimal exec.library stand-in for the async reply path"""

    def __init__(self, alloc):
        self.port_mgr = PortManager(alloc)
        self.replies = []

    def put_msg(self, port, msg, msg_type=None):
        self.replies.append((port.addr, msg.addr, msg_type))


def _make_ctx(with_exec=False):
    mem = MockMemory(size_kib=64)
    alloc = MemoryAlloc(mem)
    ctx = SimpleNamespace(mem=mem, alloc=alloc)
    if with_exec:
        ctx.exec_lib = FakeExec(alloc)
    return ctx


def _ior(ctx, addr=IOR_ADDR):
    return IORequestStruct(ctx.mem, addr)


def _begin(dev, ctx, command, addr=IOR_ADDR):
    _ior(ctx, addr).command.val = command
    dev.BeginIO(ctx, addr)
    return _ior(ctx, addr)


# --- routing + result contract -------------------------------------------


class RouteDevice(DeviceImpl):
    device_name = "route.device"

    commands = {
        CMD_READ: "read",
        CMD_WRITE: "write",
        CMD_CLEAR: "clear",
    }

    def read(self, ctx, io):
        io.actual.val = 3
        return 0

    def write(self, ctx, io):
        return IOERR_NOCMD, 0

    def clear(self, ctx, io):
        return 0, 7


def device_dispatch_routes_commands_test():
    dev = RouteDevice()
    ctx = _make_ctx()

    io = _begin(dev, ctx, CMD_READ)
    assert io.error.val == 0
    assert io.actual.val == 3  # bare int error leaves io_Actual as the handler set it
    assert io.flags.val & IOF_QUICK  # sync device leaves IOF_QUICK set

    io = _begin(dev, ctx, CMD_WRITE)
    assert io.error.val == IOERR_NOCMD
    assert io.actual.val == 0  # tuple sets both

    io = _begin(dev, ctx, CMD_CLEAR)
    assert io.error.val == 0
    assert io.actual.val == 7


def device_dispatch_unknown_command_test():
    dev = RouteDevice()
    ctx = _make_ctx()

    io = _begin(dev, ctx, 0x1234)
    assert io.error.val == IOERR_NOCMD
    assert io.actual.val == 0


def device_dispatch_acknowledge_unsupported_test():
    class AckDevice(RouteDevice):
        acknowledge_unsupported_commands = True

    dev = AckDevice()
    ctx = _make_ctx()

    io = _begin(dev, ctx, 0x1234)
    assert io.error.val == 0
    assert io.actual.val == 0


def device_dispatch_default_commands_test():
    class DefaultDevice(DeviceImpl):
        pass

    dev = DefaultDevice()
    ctx = _make_ctx()

    for command in (
        CMD_INVALIDATE,
        CMD_RESET,
        CMD_UPDATE,
        CMD_CLEAR,
        CMD_STOP,
        CMD_START,
        CMD_FLUSH,
    ):
        io = _begin(dev, ctx, command)
        assert io.error.val == 0, command
        assert io.actual.val == 0, command


def device_dispatch_subclass_overrides_default_test():
    class MyDevice(DeviceImpl):
        commands = {CMD_RESET: "reset"}

        def reset(self, ctx, io):
            return 0, 42

    dev = MyDevice()
    ctx = _make_ctx()

    io = _begin(dev, ctx, CMD_RESET)
    assert io.actual.val == 42
    # a non-overridden default still works
    io = _begin(dev, ctx, CMD_CLEAR)
    assert io.error.val == 0


# --- command map merge + decorator ---------------------------------------


class BaseDev(DeviceImpl):
    commands = {CMD_READ: "read"}

    def read(self, ctx, io):
        return 1, 0


class DecoratedDev(BaseDev):
    @device_command(CMD_WRITE)
    def write(self, ctx, io):
        return 2, 0


class OverridingDev(BaseDev):
    def read(self, ctx, io):
        return 5, 0


def device_dispatch_command_map_merge_test():
    dev = DecoratedDev()
    ctx = _make_ctx()

    io = _begin(dev, ctx, CMD_READ)
    assert io.error.val == 1  # inherited command table entry
    io = _begin(dev, ctx, CMD_WRITE)
    assert io.error.val == 2  # @device_command entry


def device_dispatch_method_override_test():
    dev = OverridingDev()
    ctx = _make_ctx()

    io = _begin(dev, ctx, CMD_READ)
    assert io.error.val == 5


# --- unit registry --------------------------------------------------------


def device_dispatch_unit_binding_test():
    class UnitDevice(DeviceImpl):
        pass

    dev = UnitDevice()
    ctx = _make_ctx()

    io = _ior(ctx)
    assert dev.open_dev(ctx, IOR_ADDR, 2, 0) == 0
    io = _ior(ctx)
    assert io.unit.aptr != 0
    state = dev.unit_of(io)
    assert state is not None
    assert state.unit == 2
    assert state.addr == io.unit.aptr

    dev.close_dev(ctx, IOR_ADDR)
    assert io.unit.aptr == 0
    assert dev.unit_of(_ior(ctx)) is None


def device_dispatch_open_fail_test():
    class NoUnitDevice(DeviceImpl):
        def open_unit(self, ctx, unit, flags):
            return None

    dev = NoUnitDevice()
    ctx = _make_ctx()

    assert dev.open_dev(ctx, IOR_ADDR, 0, 0) == IOERR_OPENFAIL


def device_dispatch_finish_lib_frees_units_test():
    dev = DeviceImpl()
    ctx = _make_ctx()

    assert dev.open_dev(ctx, IOR_ADDR, 0, 0) == 0
    state = dev.unit_of(_ior(ctx))
    dev.finish_lib(ctx)
    assert dev._units == {}
    assert state.mem is not None


# --- AbortIO --------------------------------------------------------------


def device_dispatch_abort_io_test():
    dev = RouteDevice()
    ctx = _make_ctx()

    io = _begin(dev, ctx, CMD_READ)
    dev.AbortIO(ctx, IOR_ADDR)
    io = _ior(ctx)
    assert io.error.val == IOERR_ABORTED
    assert io.actual.val == 0
    assert io.flags.val & IOF_QUICK


# --- async -----------------------------------------------------------------


class AsyncDevice(DeviceImpl):
    commands = {CMD_READ: "read"}

    def read(self, ctx, io):
        self.queue_io(io)
        return None


def device_dispatch_queue_io_test():
    dev = AsyncDevice()
    ctx = _make_ctx()

    io = _begin(dev, ctx, CMD_READ)
    assert not (io.flags.val & IOF_QUICK)  # held back for async completion
    assert dev._pending == [IOR_ADDR]


def device_dispatch_complete_io_replies_test():
    dev = AsyncDevice()
    ctx = _make_ctx(with_exec=True)

    io = _begin(dev, ctx, CMD_READ)
    io = _ior(ctx)
    io.message.reply_port.aptr = PORT_ADDR

    dev.complete_io(ctx, io, 0, 5)

    assert io.error.val == 0
    assert io.actual.val == 5
    assert io.flags.val & IOF_QUICK
    assert dev._pending == []
    assert ctx.exec_lib.port_mgr.has_port(PORT_ADDR)
    assert ctx.exec_lib.replies == [(PORT_ADDR, IOR_ADDR, NodeType.NT_REPLYMSG)]


def device_dispatch_abort_io_replies_pending_test():
    dev = AsyncDevice()
    ctx = _make_ctx(with_exec=True)

    io = _begin(dev, ctx, CMD_READ)
    io = _ior(ctx)
    io.message.reply_port.aptr = PORT_ADDR

    dev.AbortIO(ctx, IOR_ADDR)

    io = _ior(ctx)
    assert io.error.val == IOERR_ABORTED
    assert io.flags.val & IOF_QUICK
    assert dev._pending == []
    assert ctx.exec_lib.replies == [(PORT_ADDR, IOR_ADDR, NodeType.NT_REPLYMSG)]


# --- typed IO request ------------------------------------------------------


class TimerishDevice(DeviceImpl):
    io_struct = TimeRequestStruct
    commands = {TR_GETSYSTIME: "get_sys_time"}

    def get_sys_time(self, ctx, io):
        io.time.secs.val = 11
        io.time.micro.val = 22
        return 0


def device_dispatch_typed_io_request_test():
    dev = TimerishDevice()
    ctx = _make_ctx()

    req = TimeRequestStruct(ctx.mem, IOR_ADDR)
    req.node.command.val = TR_GETSYSTIME
    dev.BeginIO(ctx, IOR_ADDR)

    req = TimeRequestStruct(ctx.mem, IOR_ADDR)
    assert req.node.error.val == 0
    assert req.time.secs.val == 11
    assert req.time.micro.val == 22
    # the nested IO request is found automatically
    assert dev.get_io_request(req).addr == req.node.addr


def device_dispatch_typed_unknown_command_test():
    dev = TimerishDevice()
    ctx = _make_ctx()

    req = TimeRequestStruct(ctx.mem, IOR_ADDR)
    req.node.command.val = 0x1234
    dev.BeginIO(ctx, IOR_ADDR)

    assert TimeRequestStruct(ctx.mem, IOR_ADDR).node.error.val == IOERR_NOCMD
