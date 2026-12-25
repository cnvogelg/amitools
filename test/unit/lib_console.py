"""Tests for the ``console.device`` LibImpl adapter (dev/ConsoleDevice.py)."""

import importlib
from types import SimpleNamespace

import pytest

from amitools.vamos.console.backend import AnsiBackend
from amitools.vamos.console.device import (
    CD_ASKDEFAULTKEYMAP,
    CMD_READ,
    CMD_WRITE,
    CONU_LIBRARY_ADDR,
    KEYMAP_SIZE,
    ConsoleUnit,
    ConsoleUnitConfig,
)
from amitools.vamos.dev import IOERR_ABORTED, IOERR_OPENFAIL, IOF_QUICK
from amitools.vamos.dev.console_device import ConsoleDevice
from amitools.vamos.libstructs import IORequestStruct
from amitools.vamos.machine import Code, REG_A0, REG_A1, REG_A2, REG_A6, REG_D0, REG_D1
from amitools.vamos.machine.mock import MockMemory
from amitools.vamos.mem import MemoryAlloc


class _FakeBackend(AnsiBackend):
    """a recording backend (no tty): the unit passes the bytes through.

    It does not call ``HostBackend.__init__`` -- it overrides the whole
    transport -- but inherits the deterministic ANSI capabilities.
    """

    def __init__(self, read_data=b"", tty=False):
        self._tty = tty
        self.read_data = bytearray(read_data)
        self.written = bytearray()
        self.closed = False

    def is_tty_in(self):
        return self._tty

    def is_tty_out(self):
        return self._tty

    def is_interactive(self):
        return True

    def is_door(self):
        return False

    def out_encoding(self):
        return None

    def in_encoding(self):
        return None

    def fileno(self):
        return None

    def read(self, size=-1):
        data = bytes(self.read_data)
        self.read_data = bytearray()
        return data

    def read1(self, size=-1):
        return self.read(size)

    def write(self, data):
        self.written.extend(data)
        return len(data)

    def flush(self):
        pass

    def set_mode(self, mode):
        return True

    def wait_for_char(self, timeout):
        return bool(self.read_data)

    def after_write(self):
        pass

    def close(self):
        self.closed = True


def _make_ctx():
    mem = MockMemory()
    alloc = MemoryAlloc(mem, addr=0x1000, alignment=8)
    return SimpleNamespace(mem=mem, alloc=alloc), alloc


def _make_lib(backend):
    return ConsoleDevice(make_unit=lambda number, flags: ConsoleUnit(backend))


@pytest.mark.parametrize(
    "code,qualifier,expected",
    [
        (0x20, 0, b"a"),
        (0x20, 1, b"A"),
        (0x20, 2, b"A"),
        (0x20, 4, b"A"),
        (0x20, 5, b"A"),
        (0x20, 8, b"\x01"),
        (0x20, 0x10, b"\xe6"),  # Alt+a: the diaeresis dead-key output
        (0x01, 1, b"!"),
        (0x01, 4, b"1"),
        (0x40, 0, b" "),
        (0x41, 0, b"\b"),
        (0x42, 0, b"\t"),
        (0x44, 0, b"\r"),
        (0x45, 0, b"\x1b"),
        (0x46, 0, b"\x7f"),
        (0x50, 0, b"\x9b0~"),  # F1 is a KCF_STRING, not a single char
        (0x0F, 0, b"0"),  # keypad digits
        (0x1D, 0, b"1"),
        (0x3F, 0, b"9"),
        (0xA0, 0, b""),  # key release (0x80 prefix)
        (0x78, 0, b""),  # code past the last key
    ],
)
def console_convert_key_test(code, qualifier, expected):
    ctx = SimpleNamespace(mem=MockMemory())
    ctx.mem.w8(0x104, 1)
    ctx.mem.w16(0x106, code)
    ctx.mem.w16(0x108, qualifier)
    sentinel = b"?" * 8
    ctx.mem.w_block(0x200, sentinel)
    length = max(len(expected), 1)
    assert ConsoleDevice().RawKeyConvert(ctx, 0x100, 0x200, length, 0) == len(expected)
    assert bytes(ctx.mem.r_block(0x200, 8)) == expected + sentinel[len(expected) :]


@pytest.mark.parametrize("length", [0, 1, 2, 0xFFFFFFFF])
def console_chain_and_buffer_bounds_test(length):
    ctx = SimpleNamespace(mem=MockMemory())
    for address, code in [(0x100, 0x20), (0x120, 0x35)]:
        ctx.mem.w8(address + 4, 1)
        ctx.mem.w16(address + 6, code)
    ctx.mem.w32(0x100, 0x120)
    ctx.mem.w_block(0x200, b"????")
    result = ConsoleDevice().RawKeyConvert(ctx, 0x100, 0x201, length, 0)
    assert result == (2 if length == 2 else -1)
    assert bytes(ctx.mem.r_block(0x200, 4)) == (b"?ab?" if length == 2 else b"????")


def console_explicit_keymap_test():
    # a caller-supplied struct KeyMap is used instead of the built-in one
    ctx = SimpleNamespace(mem=MockMemory())
    # lo key map types (0x20 = 'a' key -> KC_NOQUAL) and mapping ('Z' at the
    # index keymaptype_table picks for no qualifier)
    ctx.mem.w8(0x400 + 0x20, 0)
    ctx.mem.w32(0x500 + 0x20 * 4, ord("Z"))
    pointers = (0x400, 0x500, 0x600, 0x610, 0x620, 0x700, 0x7E0, 0x7E8)
    for index, ptr in enumerate(pointers):
        ctx.mem.w32(0x800 + index * 4, ptr)
    ctx.mem.w8(0x104, 1)
    ctx.mem.w16(0x106, 0x20)
    ctx.mem.w_block(0x200, b"??")
    assert ConsoleDevice().RawKeyConvert(ctx, 0x100, 0x200, 2, 0x800) == 1
    assert bytes(ctx.mem.r_block(0x200, 2)) == b"Z?"


def console_dead_key_composition_test():
    # Alt+F selects the grave dead key; the following 'a' composes to a-acute
    ctx = SimpleNamespace(mem=MockMemory())
    ctx.mem.w8(0x104, 1)
    ctx.mem.w16(0x106, 0x23)  # f
    ctx.mem.w16(0x108, 0x10)  # LALT
    ctx.mem.w8(0x124, 1)
    ctx.mem.w16(0x126, 0x20)  # a
    ctx.mem.w16(0x128, 0)
    ctx.mem.w8(0x12A, 0x23)  # ie_Prev1DownCode = f
    ctx.mem.w8(0x12B, 0x10)  # ie_Prev1DownQual = LALT
    ctx.mem.w32(0x100, 0x120)
    ctx.mem.w_block(0x200, b"??")
    assert ConsoleDevice().RawKeyConvert(ctx, 0x100, 0x200, 2, 0) == 1
    assert bytes(ctx.mem.r_block(0x200, 2)) == b"\xe1?"


def console_unsupported_and_cyclic_events_test():
    ctx = SimpleNamespace(mem=MockMemory())
    lib = ConsoleDevice()
    assert lib.RawKeyConvert(ctx, 0, 0, 0, 0) == 0
    # a non-RAWKEY event is skipped
    ctx.mem.w8(0x104, 2)
    assert lib.RawKeyConvert(ctx, 0x100, 0, 0, 0) == 0
    # a zeroed explicit keymap maps nothing
    ctx.mem.w8(0x104, 1)
    ctx.mem.w16(0x106, 0x20)
    assert lib.RawKeyConvert(ctx, 0x100, 0, 1, 0x800) == 0
    # output with a NULL buffer overflows
    assert lib.RawKeyConvert(ctx, 0x100, 0, 1, 0) == -1
    # a cyclic event chain is refused
    ctx.mem.w32(0x100, 0x100)
    assert lib.RawKeyConvert(ctx, 0x100, 0x200, 10, 0) == -1


def console_device_adapter_open_close_test():
    ctx, alloc = _make_ctx()
    backend = _FakeBackend()
    lib = _make_lib(backend)
    request = alloc.alloc_astruct(IORequestStruct)
    try:
        # a windowed unit opens a console and binds io_Unit
        assert lib.open_dev(ctx, request.addr, 0, 0) == 0
        assert request.unit.aptr != 0
        lib.close_dev(ctx, request.addr)
        assert request.unit.aptr == 0
        assert backend.closed is True
        # the library unit opens no console and reports the -1 unit
        assert lib.open_dev(ctx, request.addr, 0xFFFFFFFF, 0) == 0
        assert request.unit.aptr == CONU_LIBRARY_ADDR
        lib.close_dev(ctx, request.addr)
        assert request.unit.aptr == 0
        # an unknown unit number fails with IOERR_OPENFAIL
        assert lib.open_dev(ctx, request.addr, 2, 0) == IOERR_OPENFAIL
        assert request.unit.aptr == 0
    finally:
        lib.finish_lib(ctx)
        request.free()
    assert alloc.is_all_free()


def console_device_adapter_write_read_test():
    ctx, alloc = _make_ctx()
    backend = _FakeBackend(read_data=b"key")
    lib = _make_lib(backend)
    request = alloc.alloc_astruct(IORequestStruct)
    try:
        lib.open_dev(ctx, request.addr, 0, 0)
        # CMD_WRITE reports io_Actual, zeroes io_Length and advances io_Data
        ctx.mem.w_block(0x200, b"hi")
        request.command.val = CMD_WRITE
        request.length.val = 2
        request.data.val = 0x200
        assert lib.BeginIO(ctx, request.addr) == 0
        assert request.error.val == 0
        assert request.actual.val == 2
        assert request.length.val == 0
        assert request.data.val == 0x202
        assert request.flags.val & IOF_QUICK
        assert bytes(backend.written) == b"hi"
        # CMD_READ fills the buffer with the pending input
        request.command.val = CMD_READ
        request.length.val = 8
        request.data.val = 0x300
        assert lib.BeginIO(ctx, request.addr) == 0
        assert request.error.val == 0
        assert request.actual.val == 3
        assert ctx.mem.r_block(0x300, 3) == b"key"
    finally:
        lib.close_dev(ctx, request.addr)
        lib.finish_lib(ctx)
        request.free()
    assert alloc.is_all_free()


def console_device_adapter_keymap_test():
    ctx, alloc = _make_ctx()
    lib = _make_lib(_FakeBackend())
    request = alloc.alloc_astruct(IORequestStruct)
    try:
        lib.open_dev(ctx, request.addr, 0, 0)
        ctx.mem.w_block(0x400, b"\x00" * KEYMAP_SIZE)
        request.command.val = CD_ASKDEFAULTKEYMAP
        request.length.val = KEYMAP_SIZE
        request.data.val = 0x400
        assert lib.BeginIO(ctx, request.addr) == 0
        assert request.error.val == 0
        assert ctx.mem.r_block(0x400, KEYMAP_SIZE) != b"\x00" * KEYMAP_SIZE
    finally:
        lib.close_dev(ctx, request.addr)
        lib.finish_lib(ctx)
        request.free()
    assert alloc.is_all_free()


def console_device_adapter_abort_io_test():
    ctx, alloc = _make_ctx()
    lib = _make_lib(_FakeBackend())
    request = alloc.alloc_astruct(IORequestStruct)
    try:
        assert lib.AbortIO(ctx, request.addr) == 0
        assert request.error.val == IOERR_ABORTED
        assert request.actual.val == 0
        assert request.flags.val & IOF_QUICK
        # a NULL request is accepted
        assert lib.AbortIO(ctx, 0) == 0
    finally:
        lib.finish_lib(ctx)
        request.free()
    assert alloc.is_all_free()


def console_device_adapter_input_handler_test():
    lib = ConsoleDevice(make_unit=lambda number, flags: None)
    ctx = SimpleNamespace(mem=MockMemory())
    # CDInputHandler accepts the event chain and returns it unchanged
    assert lib.CDInputHandler(ctx, 0x1234, 0) == 0x1234


def console_device_adapter_shared_config_test(monkeypatch):
    # console.device reads the shared ConsoleUnitConfig off the ctx and builds
    # its unit honoring it (backend selector, buffer mode, break signals)
    import amitools.vamos.dev.console_device as cd_mod

    seen = {}

    def fake_backend(**kwargs):
        seen.update(kwargs)
        return _FakeBackend()

    monkeypatch.setattr(cd_mod, "get_host_backend", fake_backend)
    ctx, alloc = _make_ctx()
    ctx.console = ConsoleUnitConfig(
        backend="ansi", medium_mode=False, ctrl_signals=False, raw_console=True
    )
    ctx.scheduler = SimpleNamespace(get_running_task=lambda: None)
    lib = ConsoleDevice()
    request = alloc.alloc_astruct(IORequestStruct)
    try:
        assert lib.open_dev(ctx, request.addr, 0, 0) == 0
        # the backend selector and the transport flags reach get_host_backend
        assert seen["backend"] == "ansi"
        assert seen["capture_signals"] is False
        assert seen["raw_console"] is True
        # the built unit carries the config's buffer mode and a break handler
        # derived from the scheduler
        (state,) = lib._engine._units.values()
        assert state.console.medium_mode is False
        assert state.console.break_handler is not None
    finally:
        lib.close_dev(ctx, request.addr)
        lib.finish_lib(ctx)
        request.free()
    assert alloc.is_all_free()


def console_device_adapter_shared_geometry_test(monkeypatch):
    # console.device reads the shared window geometry and report queue off the
    # ctx and hands them to its unit, so a window status request made through
    # the device is answered on the same read stream as the CONSOLE: handler
    import amitools.vamos.dev.console_device as cd_mod
    from amitools.vamos.console.geometry import ConsoleGeometry, ReplyQueue

    monkeypatch.setattr(
        cd_mod, "get_host_backend", lambda **kwargs: _FakeBackend(tty=True)
    )
    ctx, alloc = _make_ctx()
    geometry = ConsoleGeometry(rows=24, cols=80)
    reply = ReplyQueue()
    ctx.console = ConsoleUnitConfig(ctrl_signals=False)
    ctx.console_geometry = geometry
    ctx.console_reply = reply
    lib = ConsoleDevice()
    request = alloc.alloc_astruct(IORequestStruct)
    try:
        assert lib.open_dev(ctx, request.addr, 0, 0) == 0
        (state,) = lib._engine._units.values()
        assert state.console.geometry is geometry
        assert state.console.reply_queue is reply
        # CSI 0 q is answered into the shared reply queue
        state.console.write(b"\x9b0 q")
        assert reply.pop() == b"\x9b1;1;24;80 r"
    finally:
        lib.close_dev(ctx, request.addr)
        lib.finish_lib(ctx)
        request.free()
    assert alloc.is_all_free()


def console_device_adapter_no_config_defaults_test(monkeypatch):
    # without a shared config on the ctx the auto backend and the defaults are
    # used (the standalone/embedder path)
    import amitools.vamos.dev.console_device as cd_mod

    seen = {}

    def fake_backend(**kwargs):
        seen.update(kwargs)
        return _FakeBackend()

    monkeypatch.setattr(cd_mod, "get_host_backend", fake_backend)
    ctx, alloc = _make_ctx()
    lib = ConsoleDevice()
    request = alloc.alloc_astruct(IORequestStruct)
    try:
        assert lib.open_dev(ctx, request.addr, 0, 0) == 0
        assert seen["backend"] is None
        (state,) = lib._engine._units.values()
        assert state.console.medium_mode is True
        assert state.console.break_handler is None
    finally:
        lib.close_dev(ctx, request.addr)
        lib.finish_lib(ctx)
        request.free()
    assert alloc.is_all_free()


def console_native_vector_and_device_lifecycle_test(tmp_path):
    main = importlib.import_module("amitools.vamos.main")
    allocations = []

    def run(mode):
        ctx = mode.exec_ctx
        exec_lib = mode.dos_ctx.exec_lib
        allocations.append(ctx.alloc)
        request = ctx.alloc.alloc_astruct(IORequestStruct)
        block = ctx.alloc.alloc_memory(64)
        try:
            device = SimpleNamespace(str="console.device")
            # an unknown unit number is refused (no console is opened)
            assert exec_lib.OpenDevice(ctx, device, 2, request.addr, 0) == -1
            assert request.io_Device.aptr == 0
            assert request.io_Error.val == -1
            # the library unit opens the conversion vectors
            assert exec_lib.OpenDevice(ctx, device, 0xFFFFFFFF, request.addr, 0) == 0
            assert request.io_Error.val == 0
            # the shared console objects are published on the console.device
            # context only, not on the shared exec context
            dev_ctx = mode.dos_ctx.lib_mgr.vlib_mgr.ctx_map["console.device"]
            assert dev_ctx.console is not None
            assert dev_ctx.console_geometry is not None
            assert dev_ctx.console_reply is not None
            assert not hasattr(ctx, "console")
            # Call the real device vector through the generated FD stubs.
            ctx.mem.w_block(block.addr, bytes.fromhex("4eaeffd04e75"))
            event, dest = block.addr + 8, block.addr + 40
            ctx.mem.w8(event + 4, 1)
            ctx.mem.w16(event + 6, 0x20)
            ctx.mem.w8(dest + 1, 0x55)
            result = mode.def_runtime.run(
                Code(
                    block.addr,
                    ctx.machine.get_scratch_top(),
                    set_regs={
                        REG_A6: request.io_Device.aptr,
                        REG_A0: event,
                        REG_A1: dest,
                        REG_D1: 1,
                        REG_A2: 0,
                    },
                    get_regs=[REG_D0],
                )
            )
            assert result.mach_error is None
            assert result.regs[REG_D0] == 1
            assert bytes(ctx.mem.r_block(dest, 2)) == b"aU"
            exec_lib.CloseDevice(ctx, request.addr)
            assert request.io_Device.aptr == 0
        finally:
            if request.io_Device.aptr:
                exec_lib.CloseDevice(ctx, request.addr)
            ctx.alloc.free_memory(block)
            request.free()
        return [0]

    assert (
        main.main(
            cfg_files=[],
            args=["--vols-base-dir", str(tmp_path / "volumes")],
            mode=SimpleNamespace(run=run),
        )
        == 0
    )
    assert allocations[0].is_all_free()
