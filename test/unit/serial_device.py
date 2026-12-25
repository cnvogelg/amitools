"""Tests for the serial.device protocol engine (``SerialUnit``).

The engine is driven on a fake backend and a mock memory, with no exec or
LibImpl involved.  The async reply path (``queue_io``/``complete_io``) is the
adapter's job and is covered in ``lib_serial_device.py``.
"""

from amitools.vamos.dev.base import IOERR_BADADDRESS
from amitools.vamos.dev.serial import PENDING, SerialBackend, SerialUnit
from amitools.vamos.libstructs import (
    IO_STATF_READBREAK,
    IO_STATF_WROTEBREAK,
    IOExtSerStruct,
    SER_DEFAULT_BRK_TIME,
    SER_DEFAULT_CTLCHAR,
    SER_MIN_BUF_LEN,
    SERF_EOFMODE,
    SerErr_BufErr,
    SerErr_InvParam,
)
from amitools.vamos.machine.mock import MockMemory

IOR_ADDR = 0x1000
BUF_ADDR = 0x2000


class FakeBackend(SerialBackend):
    """a scripted in-memory backend for the engine tests"""

    def __init__(self, chunks=None, status=0):
        self.to_read = list(chunks or [])
        self.written = bytearray()
        self.status_value = status
        self.flush_count = 0
        self.breaks = []
        self.params = None

    def read(self, max_bytes):
        if not self.to_read:
            return b""
        chunk = self.to_read[0]
        if len(chunk) <= max_bytes:
            self.to_read.pop(0)
            return chunk
        self.to_read[0] = chunk[max_bytes:]
        return chunk[:max_bytes]

    def write(self, data):
        self.written.extend(data)
        return len(data)

    def is_readable(self):
        return bool(self.to_read)

    def status(self):
        return self.status_value

    def set_params(self, params):
        self.params = params
        return True

    def flush_input(self):
        self.flush_count += 1

    def send_break(self, us):
        self.breaks.append(us)


def _mem_io():
    mem = MockMemory(size_kib=64)
    return mem, IOExtSerStruct(mem, IOR_ADDR)


def _read_io(unit, length, data=BUF_ADDR):
    mem, io = _mem_io()
    io.length.val = length
    io.data.val = data
    return io, unit.read(io)


# --- read -----------------------------------------------------------------


def serial_unit_read_available_test():
    backend = FakeBackend([b"hello"])
    unit = SerialUnit(backend)
    io, result = _read_io(unit, 10)
    assert result == (0, 5)
    assert io.mem.r_block(BUF_ADDR, 5) == b"hello"
    assert not unit.has_input()


def serial_unit_read_partial_length_test():
    backend = FakeBackend([b"hello"])
    unit = SerialUnit(backend)
    io, result = _read_io(unit, 3)
    assert result == (0, 3)
    assert io.mem.r_block(BUF_ADDR, 3) == b"hel"
    # the rest stays buffered for the next read
    assert unit.has_input()
    io2, result2 = _read_io(unit, 10)
    assert result2 == (0, 2)
    assert io2.mem.r_block(BUF_ADDR, 2) == b"lo"


def serial_unit_read_pending_test():
    unit = SerialUnit(FakeBackend())
    _, result = _read_io(unit, 10)
    assert result is PENDING


def serial_unit_read_zero_length_test():
    backend = FakeBackend([b"abc"])
    unit = SerialUnit(backend)
    _, result = _read_io(unit, 0)
    assert result == (0, 0)
    # nothing was consumed from the backend
    assert backend.is_readable()


def serial_unit_read_bad_address_test():
    unit = SerialUnit(FakeBackend([b"abc"]))
    _, result = _read_io(unit, 4, data=0)
    assert result == (IOERR_BADADDRESS, 0)


# --- EOF mode -------------------------------------------------------------


def _eof_unit(chunks, terms=b"\r\x00\x00\x00\x00\x00\x00\x00"):
    mem, io = _mem_io()
    mem.w_block(io.term_array.addr, terms)
    backend = FakeBackend(chunks)
    unit = SerialUnit(backend, ser_flags=SERF_EOFMODE)
    unit.term_array = terms
    return unit


def serial_unit_read_eof_terminator_test():
    unit = _eof_unit([b"ab\rcd"])
    io, result = _read_io(unit, 10)
    assert result == (0, 3)  # the terminator is counted
    assert io.mem.r_block(BUF_ADDR, 3) == b"ab\r"
    # the bytes after the terminator stay buffered
    assert unit.has_input()


def serial_unit_read_eof_no_terminator_test():
    unit = _eof_unit([b"abc"])
    io, result = _read_io(unit, 10)
    assert result == (0, 3)
    assert io.mem.r_block(BUF_ADDR, 3) == b"abc"


def serial_unit_read_eof_zero_is_fill_test():
    # an all-zero term array has no terminator (0 is the "unused" fill)
    unit = _eof_unit([b"a\x00b"], terms=bytes(8))
    io, result = _read_io(unit, 10)
    assert result == (0, 3)
    assert io.mem.r_block(BUF_ADDR, 3) == b"a\x00b"


# --- write ----------------------------------------------------------------


def _write_io(unit, length, payload=b"", data=BUF_ADDR):
    mem, io = _mem_io()
    if payload:
        mem.w_block(BUF_ADDR, payload)
    io.length.val = length
    io.data.val = data
    return io, unit.write(io)


def serial_unit_write_test():
    backend = FakeBackend()
    unit = SerialUnit(backend)
    _, result = _write_io(unit, 5, b"world")
    assert result == (0, 5)
    assert bytes(backend.written) == b"world"


def serial_unit_write_minus_one_test():
    backend = FakeBackend()
    unit = SerialUnit(backend)
    # io_Length == -1: io_Data is a NUL-terminated string
    _, result = _write_io(unit, 0xFFFFFFFF, b"hi\x00ignored")
    assert result == (0, 2)
    assert bytes(backend.written) == b"hi"


def serial_unit_write_zero_test():
    backend = FakeBackend()
    unit = SerialUnit(backend)
    _, result = _write_io(unit, 0)
    assert result == (0, 0)
    assert backend.written == b""


def serial_unit_write_bad_address_test():
    unit = SerialUnit(FakeBackend())
    _, result = _write_io(unit, 4, data=0)
    assert result == (IOERR_BADADDRESS, 0)


# --- query ----------------------------------------------------------------


def serial_unit_query_test():
    backend = FakeBackend([b"abcd"], status=0x0000)
    unit = SerialUnit(backend)
    mem, io = _mem_io()
    result = unit.query(io)
    assert result == (0, 4)  # the unread count is in io_Actual
    assert io.status.val == 0x0000  # connected lines (active low)


def serial_unit_query_break_test():
    backend = FakeBackend(status=0x0004)
    unit = SerialUnit(backend)
    unit.break_received = True
    mem, io = _mem_io()
    result = unit.query(io)
    assert result == (0, 0)
    assert io.status.val == 0x0004 | IO_STATF_READBREAK
    # reading the status clears the break condition
    assert unit.break_received is False
    mem, io2 = _mem_io()
    unit.query(io2)
    assert io2.status.val == 0x0004


# --- setparams ------------------------------------------------------------


def _setparams_io(unit, **kwargs):
    mem, io = _mem_io()
    io.ctl_char.val = kwargs.get("ctl_char", 0x11220000)
    io.r_buf_len.val = kwargs.get("r_buf_len", 1024)
    io.ext_flags.val = kwargs.get("ext_flags", 0)
    io.baud.val = kwargs.get("baud", 19200)
    io.brk_time.val = kwargs.get("brk_time", 1000)
    mem.w_block(
        io.term_array.addr, kwargs.get("terms", b"\r\n\x00\x00\x00\x00\x00\x00")
    )
    io.read_len.val = kwargs.get("read_len", 7)
    io.write_len.val = kwargs.get("write_len", 7)
    io.stop_bits.val = kwargs.get("stop_bits", 2)
    io.ser_flags.val = kwargs.get("ser_flags", SERF_EOFMODE)
    return io, unit.set_params(io)


def serial_unit_set_params_test():
    backend = FakeBackend()
    unit = SerialUnit(backend)
    _, result = _setparams_io(unit)
    assert result == (0, 0)
    assert unit.ctl_char == 0x11220000
    assert unit.r_buf_len == 1024
    assert unit.baud == 19200
    assert unit.brk_time == 1000
    assert unit.term_array == b"\r\n\x00\x00\x00\x00\x00\x00"
    assert unit.read_len == 7
    assert unit.write_len == 7
    assert unit.stop_bits == 2
    assert unit.ser_flags == SERF_EOFMODE
    assert backend.params["baud"] == 19200
    assert backend.params["read_len"] == 7


def serial_unit_set_params_bad_read_len_test():
    unit = SerialUnit(FakeBackend())
    _, result = _setparams_io(unit, read_len=9)
    assert result == (SerErr_InvParam, 0)


def serial_unit_set_params_bad_stop_bits_test():
    unit = SerialUnit(FakeBackend())
    _, result = _setparams_io(unit, stop_bits=3)
    assert result == (SerErr_InvParam, 0)


def serial_unit_set_params_bad_buf_test():
    unit = SerialUnit(FakeBackend())
    _, result = _setparams_io(unit, r_buf_len=100)
    assert result == (SerErr_BufErr, 0)


# --- clear / reset / flush ------------------------------------------------


def serial_unit_clear_test():
    backend = FakeBackend([b"abc"])
    unit = SerialUnit(backend)
    unit.poll()
    assert unit.has_input()
    result = unit.clear()
    assert result == (0, 0)
    assert not unit.has_input()
    assert backend.flush_count == 1


def serial_unit_reset_test():
    backend = FakeBackend([b"abc"])
    unit = SerialUnit(backend, ser_flags=SERF_EOFMODE)
    unit.poll()
    unit.baud = 38400
    unit.read_len = 7
    result = unit.reset()
    assert result == (0, 0)
    assert not unit.has_input()
    assert unit.baud == SerialUnit(FakeBackend()).baud
    assert unit.r_buf_len == SER_MIN_BUF_LEN
    assert unit.ctl_char == SER_DEFAULT_CTLCHAR
    assert unit.read_len == 8
    # the open-time flags survive a reset
    assert unit.ser_flags == SERF_EOFMODE


def serial_unit_flush_test():
    unit = SerialUnit(FakeBackend())
    assert unit.flush() == (0, 0)


# --- poll -----------------------------------------------------------------


def serial_unit_poll_test():
    backend = FakeBackend()
    unit = SerialUnit(backend)
    _, result = _read_io(unit, 10)
    assert result is PENDING
    backend.to_read.append(b"xyz")
    assert unit.poll() is True
    io, result = _read_io(unit, 10)
    assert result == (0, 3)
    assert io.mem.r_block(BUF_ADDR, 3) == b"xyz"


def serial_unit_poll_empty_test():
    unit = SerialUnit(FakeBackend())
    assert unit.poll() is False


# --- break ----------------------------------------------------------------


def serial_unit_send_break_test():
    backend = FakeBackend()
    unit = SerialUnit(backend)
    mem, io = _mem_io()
    io.brk_time.val = 1000
    result = unit.send_break(io)
    assert result == (0, 0)
    assert backend.breaks == [1000]
    assert unit.break_sent is True
    assert unit.status() & IO_STATF_WROTEBREAK


def serial_unit_send_break_default_test():
    backend = FakeBackend()
    unit = SerialUnit(backend)
    mem, io = _mem_io()
    io.brk_time.val = 0
    unit.send_break(io)
    assert backend.breaks == [SER_DEFAULT_BRK_TIME]
