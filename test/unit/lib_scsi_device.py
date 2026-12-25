from types import SimpleNamespace

import pytest

from amitools.fd import generate_fd, read_lib_fd
from amitools.vamos.dev.input_device import InputDevice
from amitools.vamos.libcore import LibCtx, LibImplScanner, LibStubGen
from amitools.vamos.machine import REG_A1, Runtime
from amitools.vamos.machine.mock import MockMachine
from amitools.vamos.lib.exec_library import ExecLibrary
from amitools.vamos.dev.scsi_device import (
    CMD_READ,
    CMD_UPDATE,
    CMD_WRITE,
    HD_SCSICMD,
    IOERR_ABORTED,
    IOERR_BADADDRESS,
    IOERR_BADLENGTH,
    IOERR_NOCMD,
    NSCMD_DEVICEQUERY,
    NSCMD_TD_FORMAT64,
    NSCMD_TD_READ64,
    NSCMD_TD_WRITE64,
    NSDEVTYPE_TRACKDISK,
    SCSICmdStruct,
    ScsiDevice,
    TD_ADDCHANGEINT,
    TD_FORMAT,
    TD_FORMAT64,
    TD_GETGEOMETRY,
    TD_READ64,
    TD_WRITE64,
    TDERR_BAD_UNIT_NUM,
    TDERR_NOT_SPECIFIED,
    TDERR_WRITE_PROT,
)
from amitools.vamos.libstructs.exec_ import IORequestStruct
from amitools.vamos.machine.mock import MockMemory
from amitools.vamos.mem import MemoryAlloc

IOR_ADDR = 0x1000
DATA_ADDR = 0x2000
SCSI_ADDR = 0x3000
CDB_ADDR = 0x4000
SENSE_ADDR = 0x5000


class Backend:
    def __init__(self, *, read_only=False, total_blocks=1000):
        self.block_size = 512
        self.total_blocks = total_blocks
        self.cyls = 10
        self.heads = 10
        self.secs = 10
        self.read_only = read_only
        self.read_calls = []
        self.write_calls = []

    def read_blocks(self, block_num, num_blocks=1):
        self.read_calls.append((block_num, num_blocks))
        return b"\x5a" * (num_blocks * self.block_size)

    def write_blocks(self, block_num, data, num_blocks=1):
        self.write_calls.append((block_num, data, num_blocks))


class BackendProvider:
    def __init__(self, backends, acknowledge_read_only_writes=False):
        self.backends = backends
        self.acknowledge_read_only_writes = acknowledge_read_only_writes

    def get_backend(self, unit):
        return self.backends.get(unit)


def _make_ctx():
    mem = MockMemory(size_kib=64)
    return SimpleNamespace(mem=mem, alloc=MemoryAlloc(mem))


def _run_io(
    dev,
    ctx,
    command,
    *,
    offset=0,
    length=512,
    data_addr=DATA_ADDR,
    high_offset=0,
):
    ior = IORequestStruct(ctx.mem, IOR_ADDR)
    ior.command.val = command
    ior.offset.val = offset
    ior.length.val = length
    ior.data.val = data_addr
    ior.actual.val = high_offset
    dev.BeginIO(ctx, IOR_ADDR)
    return IORequestStruct(ctx.mem, IOR_ADDR)


def scsi_device_routes_open_requests_by_unit_test():
    backend0 = Backend()
    backend2 = Backend()
    provider = BackendProvider({0: backend0, 2: backend2})
    dev = ScsiDevice(provider)
    ctx = _make_ctx()

    assert dev.open_dev(ctx, IOR_ADDR, 2, 0) == 0
    ior = _run_io(dev, ctx, CMD_READ)

    assert ior.error.val == 0
    assert backend0.read_calls == []
    assert backend2.read_calls == [(0, 1)]

    dev.close_dev(ctx, IOR_ADDR)
    ior = _run_io(dev, ctx, CMD_READ)
    assert ior.error.val == TDERR_BAD_UNIT_NUM


def scsi_device_exposes_provider_unit_zero_backend_test():
    backend0 = Backend()
    provider = BackendProvider({})
    dev = ScsiDevice(provider)
    ctx = _make_ctx()

    assert dev.backend is None

    provider.backends[0] = backend0
    assert dev.open_dev(ctx, IOR_ADDR, 0, 0) == 0
    assert dev.backend is backend0

    ior = _run_io(dev, ctx, CMD_READ)
    assert ior.error.val == 0
    assert backend0.read_calls == [(0, 1)]

    dev.close_dev(ctx, IOR_ADDR)
    ior = _run_io(dev, ctx, CMD_READ)
    assert ior.error.val == TDERR_BAD_UNIT_NUM


def scsi_device_rejects_unknown_unit_test():
    dev = ScsiDevice(BackendProvider({0: Backend()}))
    ctx = _make_ctx()

    assert dev.open_dev(ctx, IOR_ADDR, 3, 0) == TDERR_BAD_UNIT_NUM


def scsi_device_rejects_unaligned_and_unbounded_io_test():
    backend = Backend(total_blocks=2)
    dev = ScsiDevice(backend)
    ctx = _make_ctx()

    ior = _run_io(dev, ctx, CMD_READ, offset=1)
    assert ior.error.val == IOERR_BADLENGTH
    ior = _run_io(dev, ctx, CMD_READ, length=513)
    assert ior.error.val == IOERR_BADLENGTH
    ior = _run_io(dev, ctx, CMD_READ, offset=2 * 512, length=512)
    assert ior.error.val == IOERR_BADLENGTH
    assert backend.read_calls == []


def scsi_device_supports_td64_and_nsd_offsets_test():
    block_num = (1 << 32) // 512
    backend = Backend(total_blocks=block_num + 2)
    dev = ScsiDevice(backend)
    ctx = _make_ctx()

    for command in (TD_READ64, NSCMD_TD_READ64):
        ior = _run_io(dev, ctx, command, high_offset=1)
        assert ior.error.val == 0
        assert ior.actual.val == 512

    assert backend.read_calls == [(block_num, 1), (block_num, 1)]


def scsi_device_reports_write_protection_for_all_write_paths_test():
    backend = Backend(read_only=True)
    dev = ScsiDevice(backend)
    ctx = _make_ctx()
    ctx.mem.w_block(DATA_ADDR, b"\xa5" * 512)

    for command in (CMD_WRITE, TD_WRITE64, NSCMD_TD_WRITE64):
        ior = _run_io(dev, ctx, command)
        assert ior.error.val == TDERR_WRITE_PROT
        assert ior.actual.val == 0

    assert backend.write_calls == []


def scsi_device_allocates_nsd_command_table_test():
    dev = ScsiDevice(Backend())
    ctx = _make_ctx()

    ior = _run_io(
        dev,
        ctx,
        NSCMD_DEVICEQUERY,
        length=16,
        data_addr=DATA_ADDR,
    )
    table_addr = ctx.mem.r32(DATA_ADDR + 12)
    commands = []
    pos = 0
    while True:
        command = ctx.mem.r16(table_addr + pos * 2)
        commands.append(command)
        if command == 0:
            break
        pos += 1

    assert ior.error.val == 0
    assert table_addr != 0
    assert table_addr != 0x7FFF00
    assert ctx.mem.r16(DATA_ADDR + 8) == NSDEVTYPE_TRACKDISK
    assert TD_READ64 in commands
    assert TD_WRITE64 in commands
    assert NSCMD_TD_READ64 in commands
    assert NSCMD_TD_WRITE64 in commands
    assert TD_FORMAT in commands
    assert HD_SCSICMD in commands

    first_table_addr = table_addr
    _run_io(dev, ctx, NSCMD_DEVICEQUERY, length=16, data_addr=DATA_ADDR)
    assert ctx.mem.r32(DATA_ADDR + 12) == first_table_addr

    dev.finish_lib(ctx)
    assert ctx.alloc.is_all_free()


def scsi_device_aborts_pending_change_request_test():
    dev = ScsiDevice(Backend())
    ctx = _make_ctx()

    ior = _run_io(dev, ctx, TD_ADDCHANGEINT)
    assert ior.flags.val & 1 == 0

    assert dev.AbortIO(ctx, IOR_ADDR) == 0
    assert ior.flags.val & 1 == 1
    assert ior.error.val == IOERR_ABORTED
    assert ior.actual.val == 0


def scsi_device_format_commands_write_supplied_blocks_test():
    backend = Backend()
    dev = ScsiDevice(backend)
    ctx = _make_ctx()
    data = b"\xa5" * 512
    ctx.mem.w_block(DATA_ADDR, data)

    for command in (TD_FORMAT, TD_FORMAT64, NSCMD_TD_FORMAT64):
        ior = _run_io(dev, ctx, command)
        assert ior.error.val == 0
        assert ior.actual.val == 512

    assert backend.write_calls == [(0, data, 1)] * 3


def scsi_device_rejects_malformed_direct_scsi_requests_test():
    backend = Backend()
    dev = ScsiDevice(backend)
    ctx = _make_ctx()

    ior = _run_io(
        dev,
        ctx,
        HD_SCSICMD,
        length=SCSICmdStruct.get_byte_size(),
        data_addr=0,
    )
    assert ior.error.val == IOERR_BADADDRESS

    ior = _run_io(
        dev,
        ctx,
        HD_SCSICMD,
        length=SCSICmdStruct.get_byte_size() - 1,
        data_addr=SCSI_ADDR,
    )
    assert ior.error.val == IOERR_BADLENGTH

    scsi = SCSICmdStruct(ctx.mem, SCSI_ADDR)
    scsi.scsi_Command.val = CDB_ADDR
    scsi.scsi_CmdLength.val = 5
    scsi.scsi_SenseData.val = SENSE_ADDR
    scsi.scsi_SenseLength.val = 18
    ctx.mem.w8(CDB_ADDR, 0x12)
    ior = _run_io(
        dev,
        ctx,
        HD_SCSICMD,
        length=SCSICmdStruct.get_byte_size(),
        data_addr=SCSI_ADDR,
    )
    assert ior.error.val == 0
    assert SCSICmdStruct(ctx.mem, SCSI_ADDR).scsi_Status.val == 2

    scsi.scsi_Data.val = 0
    scsi.scsi_Length.val = 36
    scsi.scsi_CmdLength.val = 6
    ctx.mem.w8(CDB_ADDR + 4, 36)
    ior = _run_io(
        dev,
        ctx,
        HD_SCSICMD,
        length=SCSICmdStruct.get_byte_size(),
        data_addr=SCSI_ADDR,
    )
    assert ior.error.val == 0
    assert SCSICmdStruct(ctx.mem, SCSI_ADDR).scsi_Status.val == 2


def scsi_device_caps_read_capacity_last_lba_test():
    cases = (
        (1000, 999),
        (1 << 32, 0xFFFFFFFF),
        ((1 << 32) + 1000, 0xFFFFFFFF),
    )

    for total_blocks, expected_last_lba in cases:
        dev = ScsiDevice(Backend(total_blocks=total_blocks))
        ctx = _make_ctx()
        scsi = SCSICmdStruct(ctx.mem, SCSI_ADDR)
        scsi.scsi_Data.val = DATA_ADDR
        scsi.scsi_Length.val = 8
        scsi.scsi_Command.val = CDB_ADDR
        scsi.scsi_CmdLength.val = 10
        ctx.mem.w8(CDB_ADDR, 0x25)

        ior = _run_io(
            dev,
            ctx,
            HD_SCSICMD,
            length=SCSICmdStruct.get_byte_size(),
            data_addr=SCSI_ADDR,
        )

        assert ior.error.val == 0
        assert scsi.scsi_Status.val == 0
        assert scsi.scsi_Actual.val == 8
        assert ctx.mem.r32(DATA_ADDR) == expected_last_lba
        assert ctx.mem.r32(DATA_ADDR + 4) == 512


def scsi_device_rejects_unknown_commands_by_default_test():
    ctx = _make_ctx()
    ior = _run_io(ScsiDevice(Backend()), ctx, 0x1234)
    assert ior.error.val == IOERR_NOCMD

    compatible = ScsiDevice(Backend(), acknowledge_unsupported_commands=True)
    ior = _run_io(compatible, ctx, 0x1234)
    assert ior.error.val == 0


def scsi_device_update_syncs_backend_test():
    class SyncBackend(Backend):
        def __init__(self):
            super().__init__()
            self.synced = 0
            self.fail = False

        def sync(self):
            self.synced += 1
            if self.fail:
                raise OSError("boom")

    backend = SyncBackend()
    dev = ScsiDevice(backend)
    ctx = _make_ctx()

    ior = _run_io(dev, ctx, CMD_UPDATE, length=0, data_addr=0)
    assert ior.error.val == 0
    assert ior.actual.val == 0
    assert backend.synced == 1

    backend.fail = True
    ior = _run_io(dev, ctx, CMD_UPDATE, length=0, data_addr=0)
    assert ior.error.val == TDERR_NOT_SPECIFIED
    assert ior.actual.val == 0


def scsi_device_reports_geometry_test():
    backend = Backend()
    dev = ScsiDevice(backend)
    ctx = _make_ctx()

    ior = _run_io(dev, ctx, TD_GETGEOMETRY, length=32)
    assert ior.error.val == 0
    assert ctx.mem.r32(DATA_ADDR + 0) == backend.block_size
    assert ctx.mem.r32(DATA_ADDR + 4) == backend.total_blocks
    assert ctx.mem.r32(DATA_ADDR + 8) == backend.cyls
    assert ctx.mem.r32(DATA_ADDR + 12) == backend.secs * backend.heads
    assert ctx.mem.r32(DATA_ADDR + 16) == backend.heads
    assert ctx.mem.r32(DATA_ADDR + 20) == backend.secs
    assert ctx.mem.r32(DATA_ADDR + 24) == 1

    ior = _run_io(dev, ctx, TD_GETGEOMETRY, length=31)
    assert ior.error.val == IOERR_BADLENGTH


def scsi_device_reports_direct_scsi_write_protection_test():
    backend = Backend(read_only=True)
    dev = ScsiDevice(backend)
    ctx = _make_ctx()
    ior = IORequestStruct(ctx.mem, IOR_ADDR)
    ior.command.val = HD_SCSICMD
    ior.data.val = SCSI_ADDR
    ior.length.val = SCSICmdStruct.get_byte_size()

    scsi = SCSICmdStruct(ctx.mem, SCSI_ADDR)
    scsi.scsi_Data.val = DATA_ADDR
    scsi.scsi_Length.val = 512
    scsi.scsi_Command.val = CDB_ADDR
    scsi.scsi_CmdLength.val = 10
    scsi.scsi_SenseData.val = SENSE_ADDR
    scsi.scsi_SenseLength.val = 18
    ctx.mem.w8(CDB_ADDR, 0x2A)
    ctx.mem.w32(CDB_ADDR + 2, 0)
    ctx.mem.w16(CDB_ADDR + 7, 1)

    dev.BeginIO(ctx, IOR_ADDR)

    assert SCSICmdStruct(ctx.mem, SCSI_ADDR).scsi_Status.val == 2
    assert ctx.mem.r8(SENSE_ADDR + 2) == 0x07
    assert ctx.mem.r8(SENSE_ADDR + 12) == 0x27
    assert backend.write_calls == []


def scsi_device_supports_explicit_read_only_acknowledgement_test():
    backend = Backend(read_only=True)
    dev = ScsiDevice(backend, acknowledge_read_only_writes=True)
    ctx = _make_ctx()
    ctx.mem.w_block(DATA_ADDR, b"\xa5" * 512)

    ior = _run_io(dev, ctx, CMD_WRITE)

    assert ior.error.val == 0
    assert ior.actual.val == 512
    assert backend.write_calls == []


def scsi_device_honors_provider_read_only_compatibility_policy_test():
    backend = Backend(read_only=True)
    provider = BackendProvider({0: backend}, acknowledge_read_only_writes=True)
    dev = ScsiDevice(provider)
    ctx = _make_ctx()
    ctx.mem.w_block(DATA_ADDR, b"\xa5" * 512)
    assert dev.open_dev(ctx, IOR_ADDR, 0, 0) == 0

    ior = _run_io(dev, ctx, CMD_WRITE)

    assert ior.error.val == 0
    assert ior.actual.val == 512
    assert backend.write_calls == []


class HookDevice:
    def __init__(self, open_error=0):
        self.open_error = open_error
        self.calls = []

    def open_dev(self, ctx, io_request, unit, flags):
        self.calls.append(("open", io_request, unit, flags))
        return self.open_error

    def close_dev(self, ctx, io_request):
        self.calls.append(("close", io_request))

    def AbortIO(self, ctx, io_request):
        self.calls.append(("abort", io_request))
        return 0


class FakeVLib:
    def __init__(self, impl):
        self.impl = impl

    def get_impl(self):
        return self.impl


class FakeLibManager:
    def __init__(self, impl):
        self.vlib = FakeVLib(impl)
        self.closed = []

    def open_lib(self, name):
        return 0x6000

    def get_vlib_by_addr(self, addr):
        return self.vlib if addr == 0x6000 else None

    def close_lib(self, addr):
        self.closed.append(addr)


def exec_open_close_device_invokes_optional_hooks_test():
    ctx = _make_ctx()
    impl = HookDevice()
    lib_mgr = FakeLibManager(impl)
    exec_impl = ExecLibrary()
    exec_impl.lib_mgr = lib_mgr
    name = SimpleNamespace(str="scsi.device")

    assert exec_impl.OpenDevice(ctx, name, 2, IOR_ADDR, 7) == 0
    assert IORequestStruct(ctx.mem, IOR_ADDR).device.aptr == 0x6000
    exec_impl.CloseDevice(ctx, IOR_ADDR)

    assert impl.calls == [
        ("open", IOR_ADDR, 2, 7),
        ("close", IOR_ADDR),
    ]
    assert lib_mgr.closed == [0x6000]
    assert IORequestStruct(ctx.mem, IOR_ADDR).device.aptr == 0


def exec_abort_device_invokes_device_hook_test():
    ctx = _make_ctx()
    impl = HookDevice()
    lib_mgr = FakeLibManager(impl)
    exec_impl = ExecLibrary()
    exec_impl.lib_mgr = lib_mgr
    IORequestStruct(ctx.mem, IOR_ADDR).device.aptr = 0x6000

    assert exec_impl.AbortIO(ctx, IOR_ADDR) == 0
    assert impl.calls == [("abort", IOR_ADDR)]


def exec_open_device_rolls_back_failed_hook_test():
    ctx = _make_ctx()
    impl = HookDevice(open_error=TDERR_BAD_UNIT_NUM)
    lib_mgr = FakeLibManager(impl)
    exec_impl = ExecLibrary()
    exec_impl.lib_mgr = lib_mgr

    result = exec_impl.OpenDevice(
        ctx, SimpleNamespace(str="scsi.device"), 9, IOR_ADDR, 0
    )

    assert result == TDERR_BAD_UNIT_NUM
    assert lib_mgr.closed == [0x6000]
    assert IORequestStruct(ctx.mem, IOR_ADDR).device.aptr == 0


@pytest.mark.parametrize("unit", [0, 2])
def scsi_device_copied_request_keeps_open_binding_test(unit):
    ctx = _make_ctx()
    free_before = ctx.alloc.get_free_bytes()
    backends = {0: Backend(), 2: Backend()}
    dev = ScsiDevice(BackendProvider(backends))
    exec_impl = ExecLibrary()
    exec_impl.lib_mgr = FakeLibManager(dev)
    assert (
        exec_impl.OpenDevice(ctx, SimpleNamespace(str="scsi.device"), unit, IOR_ADDR, 0)
        == 0
    )
    original = IORequestStruct(ctx.mem, IOR_ADDR)
    assert original.unit.aptr != 0
    original.command.val = CMD_READ
    original.length.val = 512
    original.data.val = DATA_ADDR
    copy_addr = IOR_ADDR + 0x100
    ctx.mem.w_block(
        copy_addr, ctx.mem.r_block(IOR_ADDR, IORequestStruct.get_byte_size())
    )
    copied = IORequestStruct(ctx.mem, copy_addr)
    copied.message.reply_port.aptr = 0x7000
    for address in (IOR_ADDR, copy_addr):
        dev.BeginIO(ctx, address)
        request = IORequestStruct(ctx.mem, address)
        assert request.error.val == 0
        assert request.actual.val == 512
    assert backends[unit].read_calls == [(0, 1), (0, 1)]
    assert backends[2 if unit == 0 else 0].read_calls == []
    exec_impl.CloseDevice(ctx, IOR_ADDR)
    assert original.unit.aptr == 0
    assert ctx.alloc.get_free_bytes() == free_before
    dev.BeginIO(ctx, copy_addr)
    assert copied.error.val == TDERR_BAD_UNIT_NUM


def scsi_device_finish_releases_unclosed_bindings_test():
    ctx = _make_ctx()
    free_before = ctx.alloc.get_free_bytes()
    dev = ScsiDevice(BackendProvider({0: Backend()}))
    for address in (IOR_ADDR, IOR_ADDR + 0x100):
        assert dev.open_dev(ctx, address, 0, 0) == 0
    assert ctx.alloc.get_free_bytes() < free_before
    dev.finish_lib(ctx)
    assert ctx.alloc.get_free_bytes() == free_before
    dev.finish_lib(ctx)


@pytest.mark.parametrize("device_name", ["input.device", "scsi.device"])
def device_abort_vector_calls_implementation_test(device_name):
    machine = MockMachine()
    alloc = MemoryAlloc.for_machine(machine)
    ctx = LibCtx(machine, Runtime(machine).run, alloc)
    dev = InputDevice() if device_name == "input.device" else ScsiDevice(Backend())
    fd = read_lib_fd(device_name) or generate_fd(device_name)
    scan = LibImplScanner().scan(device_name, dev, fd)
    assert scan.get_error_func_names() == []
    assert "AbortIO" in scan.get_valid_func_names()
    calls = []
    original = dev.AbortIO

    def record(ctx, io_request):
        calls.append(io_request)
        return original(ctx, io_request)

    # Spy on the scanned method to verify vector dispatch and A1 decoding.
    scan.get_func_by_name("AbortIO").method = record
    stub = LibStubGen().gen_stub(scan, ctx)
    ctx.cpu.w_reg(REG_A1, IOR_ADDR)
    stub.get_func_tab()[5]()
    assert calls == [IOR_ADDR]
    if device_name == "scsi.device":
        assert IORequestStruct(ctx.mem, IOR_ADDR).error.val == IOERR_ABORTED


@pytest.mark.parametrize("open_error,initial_error", [(0, 20), (32, 0), (-1, 20)])
def exec_open_device_sets_error_field_test(open_error, initial_error):
    ctx = _make_ctx()
    request = IORequestStruct(ctx.mem, IOR_ADDR)
    request.error.val = initial_error
    request.unit.aptr = 0x1234
    exec_impl = ExecLibrary()
    exec_impl.lib_mgr = FakeLibManager(HookDevice(open_error=open_error))
    result = exec_impl.OpenDevice(
        ctx, SimpleNamespace(str="scsi.device"), 2, IOR_ADDR, 0
    )
    assert result == request.error.val == open_error
    assert request.unit.aptr == 0
    assert request.device.aptr == (0 if open_error else 0x6000)


def exec_open_missing_device_sets_error_field_test():
    ctx = _make_ctx()
    exec_impl = ExecLibrary()
    exec_impl.lib_mgr = FakeLibManager(HookDevice())
    exec_impl.lib_mgr.open_lib = lambda name: 0
    request = IORequestStruct(ctx.mem, IOR_ADDR)
    request.unit.aptr = 0x1234
    assert (
        exec_impl.OpenDevice(ctx, SimpleNamespace(str="missing.device"), 0, IOR_ADDR, 0)
        == -1
    )
    assert request.error.val == -1
    assert request.device.aptr == request.unit.aptr == 0


def scsi_device_descriptor_has_standard_vectors_test():
    fd = read_lib_fd("scsi.device")
    assert fd is not None
    assert fd.get_base_name() == "_ScsiBase"
    assert fd.is_device
    assert fd.get_neg_size() == 42
    assert [(func.get_name(), func.get_bias()) for func in fd.get_funcs()] == [
        ("_OpenDev", 6),
        ("_CloseDev", 12),
        ("_ExpungeDev", 18),
        ("_Empty", 24),
        ("BeginIO", 30),
        ("AbortIO", 36),
    ]
