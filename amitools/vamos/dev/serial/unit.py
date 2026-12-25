"""The per-unit ``serial.device`` protocol engine (``SerialUnit``).

A :class:`SerialUnit` is the renderer-agnostic, ``LibImpl``-free core of one
open serial unit: it owns the input buffer and the serial parameters, moves
bytes through an injected
:class:`~amitools.vamos.dev.serial.backend.SerialBackend`, and implements the
``IOExtSer`` commands on the request struct.

The async bookkeeping (the pending-request queue and the reply) belongs to the
thin ``serial.device`` adapter: a ``CMD_READ`` that finds no input returns
:data:`PENDING`, and the adapter holds the request via ``DeviceImpl.queue_io``;
a later :meth:`SerialUnit.poll` drains the backend and the adapter retries the
held request.  That keeps this engine free of any exec/port knowledge and lets
it be tested on a fake backend.

``CMD_READ`` follows the AROS-style "first available bytes" rule: it copies up
to ``io_Length`` bytes from the input buffer and completes, so ``io_Actual`` may
be less than ``io_Length``.  In EOF mode (``SERF_EOFMODE``) the copy stops after
a terminator byte and ``io_Actual`` includes it.  A request that finds an empty
buffer stays pending until input arrives (or it is aborted).
"""

from amitools.vamos.dev.base import IOERR_BADADDRESS
from amitools.vamos.libstructs import (
    IO_STATF_OVERRUN,
    IO_STATF_READBREAK,
    IO_STATF_WROTEBREAK,
    SER_DEFAULT_BRK_TIME,
    SER_DEFAULT_CTLCHAR,
    SER_MIN_BUF_LEN,
    SERF_EOFMODE,
    SerErr_BufErr,
    SerErr_InvParam,
)


class _Pending:
    """the "leave the request pending" result of :meth:`SerialUnit.read`"""

    def __repr__(self):
        return "PENDING"


#: a ``CMD_READ`` that found no input must be held back for async completion
PENDING = _Pending()

#: the default line speed (AmigaOS takes it from Preferences)
DEFAULT_BAUD = 9600


def _strlen(mem, addr):
    """the length of a NUL-terminated guest string (``io_Length`` == -1)"""
    if not addr:
        return 0
    n = 0
    while mem.r8(addr + n) != 0:
        n += 1
    return n


class SerialUnit:
    """the per-open-unit ``IOExtSer`` protocol engine.

    One instance is created per ``OpenDevice`` and owns the input buffer and the
    serial parameters.  ``backend`` is the host transport; ``ser_flags`` are the
    flags supplied before the open (``SERF_SHARED``/``SERF_7WIRE``).
    """

    def __init__(self, backend, ser_flags=0):
        self.backend = backend
        self._in = bytearray()
        # the number of tasks that currently have the unit open (SERF_SHARED)
        self.openers = 0
        # status flags reported by SDCMD_QUERY
        self.break_received = False
        self.break_sent = False
        self.overrun = False
        self._defaults()
        self.ser_flags = ser_flags & 0xFF

    def _defaults(self):
        """restore the parameter defaults (CMD_RESET)"""
        self.ctl_char = SER_DEFAULT_CTLCHAR
        self.r_buf_len = SER_MIN_BUF_LEN
        self.ext_flags = 0
        self.baud = DEFAULT_BAUD
        self.brk_time = SER_DEFAULT_BRK_TIME
        self.term_array = bytes(8)
        self.read_len = 8
        self.write_len = 8
        self.stop_bits = 1
        # note: ser_flags carries the open-time flags, so it is not reset here

    # --- host input ---

    def poll(self):
        """drain the backend into the input buffer; True if new bytes arrived"""
        return self._drain()

    def _drain(self):
        got = False
        size = self.r_buf_len if self.r_buf_len >= 64 else 64
        while True:
            chunk = self.backend.read(size)
            if not chunk:
                break
            self._in.extend(chunk)
            got = True
            if len(chunk) < size:
                break
        if len(self._in) > self.r_buf_len:
            self.overrun = True
        return got

    def has_input(self):
        return bool(self._in)

    def _is_terminator(self, byte):
        """the EOF-mode terminator test (the array is descending, 0 = fill)"""
        for term in self.term_array:
            if term == 0:
                break
            if byte == term:
                return True
        return False

    # --- the IOExtSer commands ---

    def read(self, io):
        """``CMD_READ``: copy the available bytes, or return :data:`PENDING`"""
        length = io.length.val
        if length == 0:
            return (0, 0)
        if not io.data.val:
            return (IOERR_BADADDRESS, 0)
        self._drain()
        return self._satisfy(io)

    def _satisfy(self, io):
        """fill ``io`` from the input buffer (used by read and the retry path)"""
        if not self._in:
            return PENDING
        length = io.length.val
        if length == 0:
            return (0, 0)
        n = min(length, len(self._in))
        chunk = bytes(self._in[:n])
        actual = n
        if self.ser_flags & SERF_EOFMODE:
            for i, byte in enumerate(chunk):
                if self._is_terminator(byte):
                    actual = i + 1
                    break
        io.mem.w_block(io.data.val, chunk[:actual])
        del self._in[:actual]
        return (0, actual)

    def write(self, io):
        """``CMD_WRITE``: send ``io_Length`` bytes (or a NUL-terminated string)"""
        length = io.length.val
        data = io.data.val
        if length == 0xFFFFFFFF:  # -1: io_Data is a NUL-terminated string
            length = _strlen(io.mem, data)
        if length and not data:
            return (IOERR_BADADDRESS, 0)
        if not length:
            return (0, 0)
        chunk = io.mem.r_block(data, length)
        written = self.backend.write(chunk)
        if written is None or written < 0:
            written = 0
        return (0, written)

    def query(self, io):
        """``SDCMD_QUERY``: status in ``io_Status``, unread count in ``io_Actual``"""
        self._drain()
        io.status.val = self.status()
        actual = len(self._in)
        # reading the status clears the break condition
        self.break_received = False
        return (0, actual)

    def status(self):
        """the 16-bit ``io_Status``: backend line bits plus the engine flags"""
        status = self.backend.status() & 0xFFFF
        if self.overrun:
            status |= IO_STATF_OVERRUN
        if self.break_sent:
            status |= IO_STATF_WROTEBREAK
        if self.break_received:
            status |= IO_STATF_READBREAK
        return status

    def set_params(self, io):
        """``SDCMD_SETPARAMS``: validate then store the request's parameters"""
        read_len = io.read_len.val
        write_len = io.write_len.val
        stop_bits = io.stop_bits.val
        if read_len not in (7, 8) or write_len not in (7, 8):
            return (SerErr_InvParam, 0)
        if stop_bits not in (0, 1, 2):
            return (SerErr_InvParam, 0)
        r_buf_len = io.r_buf_len.val
        if r_buf_len and r_buf_len < SER_MIN_BUF_LEN:
            return (SerErr_BufErr, 0)

        self.ctl_char = io.ctl_char.val
        self.r_buf_len = r_buf_len or SER_MIN_BUF_LEN
        self.ext_flags = io.ext_flags.val
        self.baud = io.baud.val
        self.brk_time = io.brk_time.val
        self.term_array = bytes(io.mem.r_block(io.term_array.addr, 8))
        self.read_len = read_len
        self.write_len = write_len
        self.stop_bits = stop_bits
        self.ser_flags = io.ser_flags.val
        self.backend.set_params(self._backend_params())
        return (0, 0)

    def _backend_params(self):
        return {
            "baud": self.baud,
            "read_len": self.read_len,
            "write_len": self.write_len,
            "stop_bits": self.stop_bits,
            "ser_flags": self.ser_flags,
            "ext_flags": self.ext_flags,
            "ctl_char": self.ctl_char,
        }

    def send_break(self, io):
        """``SDCMD_BREAK``: send a break for ``io_BrkTime`` microseconds"""
        duration = io.brk_time.val or SER_DEFAULT_BRK_TIME
        self.backend.send_break(duration)
        self.break_sent = True
        return (0, 0)

    def clear(self):
        """``CMD_CLEAR``: reset the read buffer"""
        self._in.clear()
        self.overrun = False
        self.backend.flush_input()
        return (0, 0)

    def reset(self):
        """``CMD_RESET``: return the unit to its initial state

        The pending-request aborts (``IOERR_ABORTED``) are done by the adapter.
        """
        self._in.clear()
        self.overrun = False
        self.break_received = False
        self.break_sent = False
        self._defaults()
        self.backend.flush_input()
        return (0, 0)

    def flush(self):
        """``CMD_FLUSH``: the queued-request aborts are done by the adapter"""
        return (0, 0)
