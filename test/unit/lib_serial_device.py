"""Tests for the serial.device adapter (``SerialDevice``).

The adapter is exercised through the ``DeviceImpl`` entry points
(``open_dev``/``BeginIO``/``AbortIO``) with the loopback backend, so the whole
command map, the unit binding and the async completion path are covered.
"""

from types import SimpleNamespace

from amitools.vamos.dev.serial_device import (
    SUPPORTED_COMMANDS,
    SerialDevice,
)
from amitools.vamos.dev.base import (
    CMD_CLEAR,
    CMD_FLUSH,
    CMD_READ,
    CMD_RESET,
    CMD_WRITE,
    IOERR_ABORTED,
    IOERR_NOCMD,
    IOERR_OPENFAIL,
    IOF_QUICK,
)
from amitools.vamos.dev.serial import LoopbackBackend
from amitools.vamos.lib.lexec.port_manager import PortManager
from amitools.vamos.libstructs import (
    IOExtSerStruct,
    NSCMD_DEVICEQUERY,
    NSDEVTYPE_SERIAL,
    NodeType,
    SDCMD_QUERY,
    SERF_SHARED,
    SerErr_DevBusy,
)
from amitools.vamos.machine.mock import MockMemory
from amitools.vamos.mem import MemoryAlloc

IOR_ADDR = 0x1000
DATA_ADDR = 0x2000
PORT_ADDR = 0x8000


class FakeExec:
    """minimal exec.library stand-in for the async reply path"""

    def __init__(self, alloc):
        self.port_mgr = PortManager(alloc)
        self.replies = []

    def put_msg(self, port, msg, msg_type=None):
        self.replies.append((port.addr, msg.addr, msg_type))


def _make_ctx(with_exec=True):
    mem = MockMemory(size_kib=64)
    alloc = MemoryAlloc(mem)
    ctx = SimpleNamespace(mem=mem, alloc=alloc)
    if with_exec:
        ctx.exec_lib = FakeExec(alloc)
    return ctx


def _make_dev(units=(0,)):
    return SerialDevice({unit: LoopbackBackend() for unit in units})


def _open(dev, ctx, unit=0, ser_flags=0, addr=IOR_ADDR, size=None):
    io = IOExtSerStruct(ctx.mem, addr)
    io.command.val = 0
    io.message.length.val = IOExtSerStruct.get_byte_size() if size is None else size
    io.message.reply_port.aptr = PORT_ADDR
    io.ser_flags.val = ser_flags
    error = dev.open_dev(ctx, addr, unit, 0)
    return error, io


def _begin(dev, ctx, command, length=10, data=DATA_ADDR, addr=IOR_ADDR, unit=None):
    io = IOExtSerStruct(ctx.mem, addr)
    if unit is not None:
        io.unit.aptr = unit
    io.command.val = command
    io.length.val = length
    io.data.val = data
    dev.BeginIO(ctx, addr)
    return IOExtSerStruct(ctx.mem, addr)


# --- open / close ---------------------------------------------------------


def serial_device_open_unknown_unit_test():
    dev = _make_dev()
    ctx = _make_ctx()
    error, _ = _open(dev, ctx, unit=1)
    assert error == IOERR_OPENFAIL


def serial_device_open_bad_message_length_test():
    dev = _make_dev()
    ctx = _make_ctx()
    error, _ = _open(dev, ctx, size=16)
    assert error == IOERR_OPENFAIL


def serial_device_open_binds_unit_test():
    dev = _make_dev()
    ctx = _make_ctx()
    error, io = _open(dev, ctx)
    assert error == 0
    assert io.unit.aptr != 0
    assert dev.unit_of(io) is not None
    dev.close_dev(ctx, IOR_ADDR)
    assert dev.unit_of(IOExtSerStruct(ctx.mem, IOR_ADDR)) is None


def serial_device_shared_exclusivity_test():
    dev = _make_dev()
    ctx = _make_ctx()
    assert _open(dev, ctx, addr=IOR_ADDR)[0] == 0
    # a second exclusive open is refused
    assert _open(dev, ctx, addr=IOR_ADDR + 0x100)[0] == SerErr_DevBusy
    # a SERF_SHARED open is allowed
    assert _open(dev, ctx, ser_flags=SERF_SHARED, addr=IOR_ADDR + 0x200)[0] == 0
    dev.close_dev(ctx, IOR_ADDR)
    dev.close_dev(ctx, IOR_ADDR + 0x200)
    assert not dev.has_open_units()


# --- loopback round-trip --------------------------------------------------


def serial_device_write_then_read_test():
    dev = _make_dev()
    ctx = _make_ctx()
    _open(dev, ctx)
    ctx.mem.w_block(DATA_ADDR, b"hello")

    io = _begin(dev, ctx, CMD_WRITE, length=5)
    assert io.error.val == 0
    assert io.actual.val == 5

    io = _begin(dev, ctx, CMD_READ, length=10)
    assert io.error.val == 0
    assert io.actual.val == 5
    assert ctx.mem.r_block(DATA_ADDR, 5) == b"hello"


def serial_device_query_test():
    dev = _make_dev()
    ctx = _make_ctx()
    _open(dev, ctx)
    dev._engines[0].backend.write(b"abc")

    io = _begin(dev, ctx, SDCMD_QUERY)
    assert io.error.val == 0
    assert io.actual.val == 3  # the unread count
    assert io.status.val == 0  # connected lines (active low)


def serial_device_clear_test():
    dev = _make_dev()
    ctx = _make_ctx()
    _open(dev, ctx)
    dev._engines[0].backend.write(b"abc")

    io = _begin(dev, ctx, CMD_CLEAR)
    assert io.error.val == 0
    io = _begin(dev, ctx, SDCMD_QUERY)
    assert io.actual.val == 0


# --- async read -----------------------------------------------------------


def serial_device_read_pending_test():
    dev = _make_dev()
    ctx = _make_ctx()
    _open(dev, ctx)

    io = _begin(dev, ctx, CMD_READ, length=10)
    assert not (io.flags.val & IOF_QUICK)  # held for async completion
    assert dev._pending == [IOR_ADDR]


def serial_device_poll_completes_read_test():
    dev = _make_dev()
    ctx = _make_ctx()
    _open(dev, ctx)

    _begin(dev, ctx, CMD_READ, length=10)
    assert dev._pending == [IOR_ADDR]

    # host input arrives, then the idle callback runs
    dev._engines[0].backend.write(b"world")
    assert dev.poll(ctx) is True

    io = IOExtSerStruct(ctx.mem, IOR_ADDR)
    assert io.error.val == 0
    assert io.actual.val == 5
    assert io.flags.val & IOF_QUICK
    assert ctx.mem.r_block(DATA_ADDR, 5) == b"world"
    assert dev._pending == []
    assert ctx.exec_lib.replies == [(PORT_ADDR, IOR_ADDR, NodeType.NT_REPLYMSG)]


def serial_device_poll_keeps_unsatisfied_test():
    dev = _make_dev()
    ctx = _make_ctx()
    _open(dev, ctx)
    _begin(dev, ctx, CMD_READ, length=10)
    assert dev.poll(ctx) is True  # a unit is still open
    assert dev._pending == [IOR_ADDR]


def serial_device_abort_io_test():
    dev = _make_dev()
    ctx = _make_ctx()
    _open(dev, ctx)
    _begin(dev, ctx, CMD_READ, length=10)

    dev.AbortIO(ctx, IOR_ADDR)
    io = IOExtSerStruct(ctx.mem, IOR_ADDR)
    assert io.error.val == IOERR_ABORTED
    assert io.flags.val & IOF_QUICK
    assert dev._pending == []
    assert ctx.exec_lib.replies == [(PORT_ADDR, IOR_ADDR, NodeType.NT_REPLYMSG)]


# --- reset / flush aborts -------------------------------------------------


def serial_device_reset_aborts_pending_test():
    dev = _make_dev()
    ctx = _make_ctx()
    _, oio = _open(dev, ctx)
    unit = oio.unit.aptr
    _begin(dev, ctx, CMD_READ, length=10)
    _begin(dev, ctx, CMD_READ, length=10, addr=IOR_ADDR + 0x100, unit=unit)

    _begin(dev, ctx, CMD_RESET, addr=IOR_ADDR + 0x200, unit=unit)
    assert dev._pending == []
    io0 = IOExtSerStruct(ctx.mem, IOR_ADDR)
    io1 = IOExtSerStruct(ctx.mem, IOR_ADDR + 0x100)
    assert io0.error.val == IOERR_ABORTED
    assert io1.error.val == IOERR_ABORTED


def serial_device_flush_keeps_active_test():
    dev = _make_dev()
    ctx = _make_ctx()
    _, oio = _open(dev, ctx)
    unit = oio.unit.aptr
    _begin(dev, ctx, CMD_READ, length=10)
    _begin(dev, ctx, CMD_READ, length=10, addr=IOR_ADDR + 0x100, unit=unit)

    _begin(dev, ctx, CMD_FLUSH, addr=IOR_ADDR + 0x200, unit=unit)
    # the active read stays held, the queued one is aborted
    assert dev._pending == [IOR_ADDR]
    io1 = IOExtSerStruct(ctx.mem, IOR_ADDR + 0x100)
    assert io1.error.val == IOERR_ABORTED


# --- NSD device query -----------------------------------------------------


def serial_device_device_query_test():
    dev = _make_dev()
    ctx = _make_ctx()
    _open(dev, ctx)

    io = _begin(dev, ctx, NSCMD_DEVICEQUERY, length=16)
    assert io.error.val == 0
    assert io.actual.val == 16
    buf = DATA_ADDR
    assert ctx.mem.r32(buf + 0) == 0
    assert ctx.mem.r32(buf + 4) == 16
    assert ctx.mem.r16(buf + 8) == NSDEVTYPE_SERIAL
    table = ctx.mem.r32(buf + 12)
    assert table != 0
    # the command table is the supported command list (0-terminated)
    cmds = [ctx.mem.r16(table + i * 2) for i in range(len(SUPPORTED_COMMANDS))]
    assert cmds == list(SUPPORTED_COMMANDS)


def serial_device_unknown_command_test():
    dev = _make_dev()
    ctx = _make_ctx()
    _open(dev, ctx)
    io = _begin(dev, ctx, 0x1234)
    assert io.error.val == IOERR_NOCMD
