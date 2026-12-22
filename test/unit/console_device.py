"""Tests for the console.device engine (console/device.py)."""

import io
import os
import sys
from types import SimpleNamespace

from amitools.vamos.console.backend import AnsiBackend
from amitools.vamos.console.device import (
    CD_ASKDEFAULTKEYMAP,
    CD_ASKKEYMAP,
    CD_SETDEFAULTKEYMAP,
    CD_SETKEYMAP,
    CMD_CLEAR,
    CMD_READ,
    CMD_WRITE,
    CONU_CHARMAP,
    CONU_LIBRARY,
    CONU_LIBRARY_ADDR,
    CONU_SNIPMAP,
    CONU_STANDARD,
    IOERR_BADLENGTH,
    IOERR_NOCMD,
    KEYMAP_SIZE,
    ConsoleDevice,
    ConsoleUnit,
    ConsoleUnitConfig,
    ConsoleUnitOptions,
)
from amitools.vamos.console.geometry import ReplyQueue
from amitools.vamos.console.medium import REPORT_TAB
from amitools.vamos.console.modes import (
    SCREEN_MODE_COOKED,
    SCREEN_MODE_MEDIUM,
    SCREEN_MODE_RAW,
)
from amitools.vamos.console.palette import parse_palette
from amitools.vamos.machine.mock import MockMemory
from amitools.vamos.mem import MemoryAlloc


class _FakeBackend(AnsiBackend):
    """an injected backend: records what the unit does through it.

    It does not call ``HostBackend.__init__`` -- it is a test double that
    overrides the whole transport -- but it inherits the deterministic ANSI
    capabilities (and the key map) so the unit can translate.
    """

    def __init__(
        self,
        tty_in=False,
        tty_out=False,
        interactive=True,
        fileno=None,
        read_data=b"",
        out_encoding=None,
        in_encoding=None,
    ):
        self._tty_in = tty_in
        self._tty_out = tty_out
        self._interactive = interactive
        self._fileno = fileno
        self._out_encoding = out_encoding
        self._in_encoding = in_encoding
        self.written = bytearray()
        self.modes = []
        self.read_data = bytearray(read_data)
        self.closed = False
        self.after_write_calls = 0

    def is_tty_in(self):
        return self._tty_in

    def is_tty_out(self):
        return self._tty_out

    def is_tty(self):
        return self._tty_in or self._tty_out

    def is_interactive(self):
        return self._interactive

    def is_door(self):
        return False

    def out_encoding(self):
        return self._out_encoding

    def in_encoding(self):
        return self._in_encoding

    def fileno(self):
        return self._fileno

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
        self.modes.append(mode)
        return True

    def wait_for_char(self, timeout):
        return bool(self.read_data)

    def after_write(self):
        self.after_write_calls += 1

    def close(self):
        self.closed = True


class _FakeGeometry:
    """a geometry double whose live size is set by ``pending`` and ``poll``."""

    def __init__(self, rows=24, cols=80):
        self.rows = rows
        self.cols = cols
        self.pending = None
        self.polled = 0

    def poll(self):
        self.polled += 1
        if self.pending is not None:
            self.rows, self.cols = self.pending
            self.pending = None
        return self.rows, self.cols

    def effective_rows(self):
        return self.rows

    def effective_cols(self):
        return self.cols


def console_device_poll_geometry_write_test():
    # a pending host resize is consumed on the next write: the cursor model is
    # clamped into the new bounds and the wrap width follows the new size
    backend = _FakeBackend(tty_out=True)
    geo = _FakeGeometry(rows=24, cols=80)
    unit = ConsoleUnit(backend, ConsoleUnitOptions(geometry=geo))
    # park the cursor at the bottom-right corner
    unit.write(b"\x9b24;80H")
    assert (unit.out_conv.row, unit.out_conv.col) == (24, 80)
    # the host window shrinks; the next write applies it
    geo.pending = (10, 40)
    unit.write(b"")
    assert geo.polled == 2
    assert (unit.out_conv.row, unit.out_conv.col) == (10, 40)
    # the wrap width follows: 45 columns now wrap at 40
    unit.write(b"\x9bH" + b"a" * 45)
    assert (unit.out_conv.row, unit.out_conv.col) == (2, 6)


def console_device_poll_geometry_read_test():
    # the read path consumes a resize too (a program that only reads)
    backend = _FakeBackend(tty_out=True)
    geo = _FakeGeometry(rows=24, cols=80)
    unit = ConsoleUnit(backend, ConsoleUnitOptions(geometry=geo))
    unit.write(b"\x9b24;80H")
    geo.pending = (5, 40)
    unit.read(1)
    assert (unit.out_conv.row, unit.out_conv.col) == (5, 40)


def console_device_poll_geometry_no_conv_test():
    # without an output translator (a door/redirected stream) there is no
    # cursor model to clamp, so the poll is a no-op
    backend = _FakeBackend()
    geo = _FakeGeometry()
    unit = ConsoleUnit(backend, ConsoleUnitOptions(geometry=geo))
    assert unit.out_conv is None
    unit.write(b"ab")
    assert geo.polled == 0


def console_device_injected_backend_test():
    # an injected backend is used as-is and the unit drives it
    backend = _FakeBackend(interactive=True, fileno=7, read_data=b"xy")
    unit = ConsoleUnit(backend)
    assert unit.backend is backend
    assert unit.isatty() is True
    assert unit.fileno() == 7
    assert unit.read(4) == b"xy"
    assert unit.wait_for_char(0) is False
    assert unit.write(b"ab") == 2
    assert bytes(backend.written) == b"ab"
    unit.close()
    assert backend.closed is True


def console_device_plain_stream_test():
    # a redirected stream is not interactive: bytes pass through, no modes
    buf = io.BytesIO(b"hello")
    backend = AnsiBackend(in_obj=buf)
    unit = ConsoleUnit(backend)
    assert backend.is_tty_in() is False
    assert unit.isatty() is False
    assert unit.read(5) == b"hello"
    assert unit.set_mode(SCREEN_MODE_COOKED) is False
    assert unit.wait_for_char(0) is None
    # close never closes the shared host stream
    unit.close()
    assert buf.closed is False


def console_device_stdout_latin1_test(monkeypatch):
    # non-tty stdout gets the Latin-1 -> UTF-8 conversion on the unit
    out = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", SimpleNamespace(buffer=out, encoding="utf-8"))
    backend = AnsiBackend(out_obj=out)
    unit = ConsoleUnit(backend)
    assert backend.out_encoding() == "utf-8"
    assert unit.latin1_out is not None
    assert unit.write("ä".encode("latin-1")) == 1
    assert out.getvalue() == b"\xc3\xa4"


def console_device_stdin_utf8_test(monkeypatch):
    # a UTF-8 host stdin is decoded into the guest's Latin-1 bytes
    inp = io.BytesIO("ä".encode("utf-8"))
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=inp, encoding="utf-8"))
    backend = AnsiBackend(in_obj=inp)
    unit = ConsoleUnit(backend)
    assert backend.in_encoding() == "utf-8"
    assert unit.latin1_in is not None
    assert unit.read(4) == "ä".encode("latin-1")


def console_device_incremental_input_test():
    # the UTF-8 decoder holds back a character split across two reads
    backend = _FakeBackend(tty_in=True, in_encoding="utf-8")
    backend.read_data = bytearray("ä".encode("utf-8")[:1])
    unit = ConsoleUnit(backend, ConsoleUnitOptions(ctrl_signals=False))
    assert unit.latin1_in is not None
    # the first (incomplete) byte yields nothing ...
    assert unit.read1(1) == b""
    # ... and the second completes the character
    backend.read_data = bytearray("ä".encode("utf-8")[1:])
    assert unit.read1(1) == "ä".encode("latin-1")


def console_device_utf8_input_passthrough_test():
    # a non-UTF-8 host keeps the bytes as they are
    backend = _FakeBackend(tty_in=True, in_encoding="latin-1")
    backend.read_data = bytearray(b"\xc3\xa4")
    unit = ConsoleUnit(backend, ConsoleUnitOptions(ctrl_signals=False))
    assert unit.latin1_in is None
    assert unit.read(2) == b"\xc3\xa4"


def console_device_door_no_charset_test():
    # a raw door reports no encoding: the bytes pass through untouched
    rfd, wfd = os.pipe()
    rd = os.fdopen(rfd, "rb")
    try:
        backend = AnsiBackend(in_obj=rd, raw_console=True)
        unit = ConsoleUnit(backend, ConsoleUnitOptions(raw_console=True))
        assert backend.in_encoding() is None
        assert unit.latin1_in is None
        assert unit.latin1_out is None
    finally:
        rd.close()
        os.close(wfd)


def console_device_door_test():
    # a raw door pipe is interactive but has no host tty
    rfd, wfd = os.pipe()
    rd = os.fdopen(rfd, "rb")
    try:
        backend = AnsiBackend(in_obj=rd, raw_console=True)
        unit = ConsoleUnit(backend, ConsoleUnitOptions(raw_console=True))
        assert backend.is_tty_in() is False
        assert unit.isatty() is True
        assert unit.set_mode(SCREEN_MODE_RAW) is True
        assert unit.set_mode(SCREEN_MODE_COOKED) is True
        assert unit.set_mode(SCREEN_MODE_MEDIUM) is False
    finally:
        rd.close()
        os.close(wfd)


def console_device_clear_test():
    # CMD_CLEAR drops the queued console reports waiting for a read
    backend = _FakeBackend()
    reply = ReplyQueue()
    reply.push(b"\x9b1;1;24;80 r")
    unit = ConsoleUnit(backend, ConsoleUnitOptions(reply_queue=reply))
    assert unit.clear() is None
    assert reply.has_data() is False


def console_device_clear_editor_test():
    # CMD_CLEAR also drops the input the medium-mode editor has queued
    backend = _FakeBackend(interactive=True, read_data=b"hi\r")
    unit = ConsoleUnit(backend)
    assert unit.set_mode(SCREEN_MODE_MEDIUM) is True
    assert unit.read(1) == b"h"  # completes the line into the read stream
    assert unit.has_input() is True
    unit.clear()
    assert unit.has_input() is False


def console_device_report_stream_test():
    # the unit owns the read stream: a TAB Report keeps its place relative to
    # the completed lines around it
    backend = _FakeBackend(interactive=True, read_data=b"ab\r\t")
    unit = ConsoleUnit(backend)
    assert unit.set_mode(SCREEN_MODE_MEDIUM) is True
    # the first read completes the line "ab\n" ...
    assert unit.read(4) == b"ab\n"
    # ... then the TAB key emits the report into the same stream
    assert unit.read(64) == b"\x9b12;0;1U"
    assert unit.has_input() is False


def console_device_report_test():
    # report() is the console.device side: it formats the CSI report
    backend = _FakeBackend()
    unit = ConsoleUnit(backend)
    unit.report(REPORT_TAB, b"echo S", 6)
    assert unit.has_input() is True
    assert unit.read(64) == b"\x9b12;6;7Uecho S"
    assert unit.has_input() is False


def console_device_engage_editor_test():
    # medium mode engages the line editor over the injected backend
    backend = _FakeBackend(interactive=True)
    unit = ConsoleUnit(backend)
    assert unit.force_chars(b"x") == -1
    assert unit.set_mode(SCREEN_MODE_MEDIUM) is True
    assert unit.full is True
    assert unit.editor is not None
    assert unit.editor.medium is True
    assert backend.modes == [SCREEN_MODE_RAW]
    # once engaged, cooked only turns off the TAB Reports
    assert unit.set_mode(SCREEN_MODE_COOKED) is True
    assert unit.editor.medium is False
    assert backend.modes[-1] == SCREEN_MODE_RAW
    assert unit.force_chars(b"hi") == 2


def console_device_tty_output_translation_test():
    # a host tty makes the engine translate the Amiga output stream
    backend = _FakeBackend(tty_out=True)
    unit = ConsoleUnit(backend)
    assert unit.write(b"\x9b1A") == 3
    assert bytes(backend.written) == b"\x1b[1A"


def console_device_tty_input_translation_test():
    # a host tty makes the engine map the host's key sequences to Amiga reports
    backend = _FakeBackend(tty_in=True, read_data=b"\x1b[A")
    unit = ConsoleUnit(backend, ConsoleUnitOptions(ctrl_signals=False))
    assert unit.read(8) == b"\x9bA"


def console_device_translation_override_test():
    # an explicit override forces the translation on a non-tty backend (a future
    # remote console that speaks the Amiga sequences) ...
    backend = _FakeBackend()
    unit = ConsoleUnit(backend, ConsoleUnitOptions(out_csi_conv=True))
    assert unit.write(b"\x9b1A") == 3
    assert bytes(backend.written) == b"\x1b[1A"
    # ... and can turn it off on a host tty
    tty = _FakeBackend(tty_out=True)
    unit = ConsoleUnit(tty, ConsoleUnitOptions(out_csi_conv=False))
    assert unit.write(b"\x9b1A") == 3
    assert bytes(tty.written) == b"\x9b1A"


def console_device_backend_lifecycle_test():
    # the engine repaints after a translated write and releases the backend on
    # close
    events = []

    class _Backend(AnsiBackend):
        def after_write(self):
            events.append("after_write")

        def close(self):
            events.append("close")

    backend = _Backend()
    unit = ConsoleUnit(backend)
    unit.write(b"x")
    unit.close()
    assert events == ["after_write", "close"]


# --- ConsoleDevice: the device protocol on top of the units ---


def _engine_ctx():
    mem = MockMemory()
    alloc = MemoryAlloc(mem, addr=0x1000, alignment=8)
    return SimpleNamespace(mem=mem, alloc=alloc)


def _make_engine(factory=None):
    """build a ConsoleDevice whose make_unit records the units it builds"""
    ctx = _engine_ctx()
    made = []

    def make_unit(number, flags):
        console = (
            factory(number, flags)
            if factory is not None
            else ConsoleUnit(_FakeBackend())
        )
        made.append((number, flags, console))
        return console

    return ctx, ConsoleDevice(make_unit), made


def console_engine_open_close_test():
    ctx, engine, made = _make_engine()
    # the library unit opens no console and reports the -1 unit
    assert engine.open_unit(ctx, CONU_LIBRARY) == CONU_LIBRARY_ADDR
    assert made == []
    # the three windowed units each build a ConsoleUnit
    addrs = [
        engine.open_unit(ctx, unit)
        for unit in (CONU_STANDARD, CONU_CHARMAP, CONU_SNIPMAP)
    ]
    assert all(a not in (0, CONU_LIBRARY_ADDR) for a in addrs)
    assert [m[0] for m in made] == [CONU_STANDARD, CONU_CHARMAP, CONU_SNIPMAP]
    # an unknown unit number fails (the caller reports IOERR_OPENFAIL)
    assert engine.open_unit(ctx, 2) is None
    for addr in addrs:
        engine.close_unit(ctx, addr)
    engine.close_unit(ctx, CONU_LIBRARY_ADDR)  # a no-op
    engine.shutdown(ctx)
    assert ctx.alloc.is_all_free()


def console_engine_write_read_test():
    ctx, engine, made = _make_engine(
        factory=lambda number, flags: ConsoleUnit(_FakeBackend(read_data=b"key"))
    )
    addr = engine.open_unit(ctx, CONU_STANDARD)
    # CMD_WRITE sends the bytes through the unit
    ctx.mem.w_block(0x200, b"hi")
    assert engine.dispatch(ctx, addr, CMD_WRITE, 2, 0x200) == (0, 2)
    assert bytes(made[0][2].backend.written) == b"hi"
    # CMD_READ fills the buffer with the pending input
    ctx.mem.w_block(0x300, b"\x00" * 4)
    assert engine.dispatch(ctx, addr, CMD_READ, 4, 0x300) == (0, 3)
    assert ctx.mem.r_block(0x300, 3) == b"key"
    engine.shutdown(ctx)


def console_engine_write_strlen_test():
    ctx, engine, made = _make_engine()
    addr = engine.open_unit(ctx, CONU_STANDARD)
    # io_Length -1: io_Data is a NUL-terminated string
    ctx.mem.w_block(0x200, b"abc\x00zzz")
    assert engine.dispatch(ctx, addr, CMD_WRITE, 0xFFFFFFFF, 0x200) == (0, 3)
    assert bytes(made[0][2].backend.written) == b"abc"
    engine.shutdown(ctx)


def console_engine_clear_test():
    reply = ReplyQueue()

    def factory(number, flags):
        return ConsoleUnit(_FakeBackend(), ConsoleUnitOptions(reply_queue=reply))

    ctx, engine, made = _make_engine(factory)
    addr = engine.open_unit(ctx, CONU_STANDARD)
    reply.push(b"\x9b1;1;24;80 r")
    assert engine.dispatch(ctx, addr, CMD_CLEAR) == (0, 0)
    assert reply.has_data() is False
    engine.shutdown(ctx)


def console_engine_unknown_command_test():
    ctx, engine, made = _make_engine()
    addr = engine.open_unit(ctx, CONU_STANDARD)
    assert engine.dispatch(ctx, addr, 42) == (IOERR_NOCMD, 0)
    # a data command on the library unit has no console to talk to
    assert engine.dispatch(ctx, CONU_LIBRARY_ADDR, CMD_WRITE, 0, 0) == (
        IOERR_NOCMD,
        0,
    )
    engine.shutdown(ctx)


def console_engine_keymap_test():
    ctx, engine, made = _make_engine()
    addr = engine.open_unit(ctx, CONU_STANDARD)
    # CD_ASKDEFAULTKEYMAP fills a struct KeyMap from the built-in default
    ctx.mem.w_block(0x400, b"\x00" * KEYMAP_SIZE)
    assert engine.dispatch(ctx, addr, CD_ASKDEFAULTKEYMAP, KEYMAP_SIZE, 0x400) == (
        0,
        0,
    )
    default = ctx.mem.r_block(0x400, KEYMAP_SIZE)
    assert default != b"\x00" * KEYMAP_SIZE
    # the unit's private keymap is a copy of that default
    ctx.mem.w_block(0x500, b"\x00" * KEYMAP_SIZE)
    assert engine.dispatch(ctx, addr, CD_ASKKEYMAP, KEYMAP_SIZE, 0x500) == (0, 0)
    assert ctx.mem.r_block(0x500, KEYMAP_SIZE) == default
    # CD_SETKEYMAP replaces the unit's private keymap
    ctx.mem.w_block(0x600, b"\x11" * KEYMAP_SIZE)
    assert engine.dispatch(ctx, addr, CD_SETKEYMAP, KEYMAP_SIZE, 0x600) == (0, 0)
    ctx.mem.w_block(0x500, b"\x00" * KEYMAP_SIZE)
    assert engine.dispatch(ctx, addr, CD_ASKKEYMAP, KEYMAP_SIZE, 0x500) == (0, 0)
    assert ctx.mem.r_block(0x500, KEYMAP_SIZE) == b"\x11" * KEYMAP_SIZE
    engine.shutdown(ctx)


def console_engine_keymap_library_test():
    ctx, engine, made = _make_engine()
    # the library unit has no private keymap: ASK returns the default, SET fails
    ctx.mem.w_block(0x400, b"\x00" * KEYMAP_SIZE)
    assert engine.dispatch(
        ctx, CONU_LIBRARY_ADDR, CD_ASKDEFAULTKEYMAP, KEYMAP_SIZE, 0x400
    ) == (0, 0)
    default = ctx.mem.r_block(0x400, KEYMAP_SIZE)
    ctx.mem.w_block(0x500, b"\x00" * KEYMAP_SIZE)
    assert engine.dispatch(
        ctx, CONU_LIBRARY_ADDR, CD_ASKKEYMAP, KEYMAP_SIZE, 0x500
    ) == (0, 0)
    assert ctx.mem.r_block(0x500, KEYMAP_SIZE) == default
    assert engine.dispatch(
        ctx, CONU_LIBRARY_ADDR, CD_SETKEYMAP, KEYMAP_SIZE, 0x500
    ) == (IOERR_NOCMD, 0)
    engine.shutdown(ctx)


def console_engine_keymap_bad_length_test():
    ctx, engine, made = _make_engine()
    addr = engine.open_unit(ctx, CONU_STANDARD)
    for command in (
        CD_ASKKEYMAP,
        CD_SETKEYMAP,
        CD_ASKDEFAULTKEYMAP,
        CD_SETDEFAULTKEYMAP,
    ):
        assert engine.dispatch(ctx, addr, command, KEYMAP_SIZE - 1, 0x400) == (
            IOERR_BADLENGTH,
            0,
        )
    engine.shutdown(ctx)


def console_engine_raw_key_convert_test():
    ctx, engine, made = _make_engine()
    # a null keyMap uses the built-in default
    ctx.mem.w8(0x104, 1)
    ctx.mem.w16(0x106, 0x20)
    ctx.mem.w_block(0x200, b"??")
    assert engine.raw_key_convert(ctx, 0x100, 0x200, 2, 0) == 1
    assert ctx.mem.r_block(0x200, 2) == b"a?"
    engine.shutdown(ctx)


def console_engine_default_keymap_roundtrip_test():
    ctx, engine, made = _make_engine()
    addr = engine.open_unit(ctx, CONU_STANDARD)
    ctx.mem.w_block(0x400, b"\x00" * KEYMAP_SIZE)
    engine.dispatch(ctx, addr, CD_ASKDEFAULTKEYMAP, KEYMAP_SIZE, 0x400)
    ctx.mem.w8(0x104, 1)
    ctx.mem.w16(0x106, 0x20)
    # the built-in default ...
    ctx.mem.w_block(0x200, b"??")
    assert engine.raw_key_convert(ctx, 0x100, 0x200, 2, 0) == 1
    builtin = ctx.mem.r_block(0x200, 1)
    # ... and the materialised struct KeyMap produce the same byte
    ctx.mem.w_block(0x200, b"??")
    assert engine.raw_key_convert(ctx, 0x100, 0x200, 2, 0x400) == 1
    assert ctx.mem.r_block(0x200, 1) == builtin == b"a"
    engine.shutdown(ctx)


def console_engine_set_default_keymap_test():
    ctx, engine, made = _make_engine()
    # install an explicit default: RawKeyConvert with a null keyMap uses it
    ctx.mem.w8(0x400 + 0x20, 0)  # lo key map types: 'a' is a plain key
    ctx.mem.w32(0x500 + 0x20 * 4, ord("Z"))
    pointers = (0x400, 0x500, 0x600, 0x610, 0x620, 0x700, 0x7E0, 0x7E8)
    for index, ptr in enumerate(pointers):
        ctx.mem.w32(0x800 + index * 4, ptr)
    assert engine.dispatch(
        ctx, CONU_LIBRARY_ADDR, CD_SETDEFAULTKEYMAP, KEYMAP_SIZE, 0x800
    ) == (0, 0)
    ctx.mem.w8(0x104, 1)
    ctx.mem.w16(0x106, 0x20)
    ctx.mem.w_block(0x200, b"??")
    assert engine.raw_key_convert(ctx, 0x100, 0x200, 2, 0) == 1
    assert ctx.mem.r_block(0x200, 2) == b"Z?"
    engine.shutdown(ctx)


def console_engine_input_handler_test():
    ctx, engine, made = _make_engine()
    # CDInputHandler accepts the event chain and returns it unchanged
    assert engine.input_handler(ctx, 0x1234) == 0x1234
    engine.shutdown(ctx)


def console_unit_config_defaults_test():
    # the shared config defaults to the auto backend and the parsed options
    cfg = ConsoleUnitConfig()
    assert cfg.backend is None
    assert cfg.medium_mode is True
    assert cfg.ctrl_signals is True
    assert cfg.raw_console is False
    assert cfg.palette == parse_palette("")


def console_unit_config_from_console_cfg_test():
    # the config is built from the parsed console options object
    console_cfg = SimpleNamespace(
        backend="ansi",
        medium_mode=False,
        ctrl_signals=False,
        raw_console=True,
        palette="1,2,3,4,5,6,7,8",
    )
    cfg = ConsoleUnitConfig.from_console_cfg(console_cfg)
    assert cfg.backend == "ansi"
    assert cfg.medium_mode is False
    assert cfg.ctrl_signals is False
    assert cfg.raw_console is True
    assert cfg.palette == parse_palette("1,2,3,4,5,6,7,8")
    # None yields the defaults
    default = ConsoleUnitConfig.from_console_cfg(None)
    assert default.backend is None
    assert default.medium_mode is True


def console_unit_options_from_config_test():
    # the per-unit options are built from the shared config plus the runtime
    # state (the break handler, the report queue, the geometry)
    cfg = ConsoleUnitConfig(
        backend="dumb",
        medium_mode=False,
        ctrl_signals=False,
        raw_console=True,
        palette="1,2,3,4,5,6,7,8",
    )
    options = ConsoleUnitOptions.from_config(
        cfg, break_handler="bh", reply_queue="rq", geometry="geo"
    )
    assert options.medium_mode is False
    assert options.ctrl_signals is False
    assert options.raw_console is True
    assert options.palette == cfg.palette
    assert options.break_handler == "bh"
    assert options.reply_queue == "rq"
    assert options.geometry == "geo"
    # None falls back to the defaults
    defaults = ConsoleUnitOptions.from_config(None)
    assert defaults.medium_mode is True
    assert defaults.raw_console is False
