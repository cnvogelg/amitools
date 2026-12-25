"""The ``serial.device`` implementation for vamos.

:class:`SerialDevice` is the thin :class:`~amitools.vamos.dev.base.DeviceImpl`
adapter for the serial device: it owns the per-unit backends and
:class:`~amitools.vamos.dev.serial.unit.SerialUnit` engines, maps the
``IOExtSer`` commands onto them, and enforces the open-time exclusivity
(``SERF_SHARED``).  The protocol engine itself is renderer-agnostic and lives in
:mod:`amitools.vamos.dev.serial`.

A unit is only present if the runtime configured a backend for it (one per
``--serial`` occurrence); an unknown unit fails with ``IOERR_OPENFAIL``.  A
``CMD_READ`` that finds an empty input buffer is held back via
:meth:`~amitools.vamos.dev.base.DeviceImpl.queue_io` and completed later by
:meth:`SerialDevice.poll`, which the runtime drives from a scheduler idle
callback.
"""

from amitools.vamos.libstructs import (
    IOExtSerStruct,
    NSCMD_DEVICEQUERY,
    NSDEVTYPE_SERIAL,
    SDCMD_BREAK,
    SDCMD_QUERY,
    SDCMD_SETPARAMS,
    SERF_SHARED,
    SerErr_DevBusy,
)

from .base import (
    CMD_CLEAR,
    CMD_FLUSH,
    CMD_READ,
    CMD_RESET,
    CMD_WRITE,
    IOERR_ABORTED,
    IOERR_NOCMD,
    IOERR_OPENFAIL,
    DeviceImpl,
)
from .serial import PENDING, SerialUnit


# the commands the device answers (the NSD command table, exec/io.h)
SUPPORTED_COMMANDS = (
    CMD_READ,
    CMD_WRITE,
    CMD_CLEAR,
    CMD_RESET,
    CMD_FLUSH,
    SDCMD_QUERY,
    SDCMD_BREAK,
    SDCMD_SETPARAMS,
    NSCMD_DEVICEQUERY,
    0,
)


class SerialDevice(DeviceImpl):
    """Expose the configured host backends as ``serial.device``."""

    device_name = "serial.device"
    io_struct = IOExtSerStruct
    commands = {
        CMD_READ: "read",
        CMD_WRITE: "write",
        CMD_CLEAR: "clear",
        CMD_RESET: "reset",
        CMD_FLUSH: "flush",
        SDCMD_QUERY: "query",
        SDCMD_SETPARAMS: "set_params",
        SDCMD_BREAK: "send_break",
        NSCMD_DEVICEQUERY: "device_query",
    }

    def __init__(self, backends):
        super().__init__()
        # one backend per configured unit, keyed by unit number
        self._backends = dict(backends)
        # the per-unit engines (shared by all openers of a unit)
        self._engines = {}
        # the number of openers per unit (SERF_SHARED exclusivity)
        self._openers = {}
        self._nsd_cmd_mem = None
        self._nsd_cmd_alloc = None
        self._backends_open = False
        # the device's LibCtx, captured on the first open; poll() needs it to
        # reply to a completed async read (exec_lib/mem)
        self._ctx = None
        self._open_backends()

    def get_version(self):
        return 40

    def _open_backends(self):
        if self._backends_open:
            return
        opened = []
        try:
            for backend in self._backends.values():
                backend.open()
                opened.append(backend)
        except Exception:
            for backend in reversed(opened):
                backend.close()
            raise
        self._backends_open = True

    def close_backends(self):
        """close the host backends (idempotent)"""
        if not self._backends_open:
            return
        self._backends_open = False
        for backend in self._backends.values():
            backend.close()

    # --- open / close ---

    def open_dev(self, ctx, io_request, unit, flags):
        backend = self._backends.get(unit)
        if backend is None:
            return IOERR_OPENFAIL
        io = self.io_struct(ctx.mem, io_request)
        # AROS: the request must be at least sizeof(struct IOExtSer)
        if io.message.length.val < IOExtSerStruct.get_byte_size():
            return IOERR_OPENFAIL
        self._ctx = ctx
        ser_flags = io.ser_flags.val
        openers = self._openers.get(unit, 0)
        if openers and not (ser_flags & SERF_SHARED):
            return SerErr_DevBusy
        engine = self._engines.get(unit)
        if engine is None:
            engine = SerialUnit(backend, ser_flags)
            self._engines[unit] = engine
        state = self.open_unit(ctx, unit, flags)
        state.serial = engine
        engine.openers += 1
        self._openers[unit] = openers + 1
        io.unit.aptr = state.addr
        return 0

    def close_dev(self, ctx, io_request):
        io = self.io_struct(ctx.mem, io_request)
        state = self._units.get(io.unit.aptr)
        super().close_dev(ctx, io_request)
        if state is None:
            return
        unit = state.unit
        openers = self._openers.get(unit, 1) - 1
        engine = self._engines.get(unit)
        if engine is not None:
            engine.openers = max(0, engine.openers - 1)
        if openers <= 0:
            self._openers.pop(unit, None)
            self._engines.pop(unit, None)
        else:
            self._openers[unit] = openers

    def finish_lib(self, ctx):
        if self._nsd_cmd_mem is not None:
            self._nsd_cmd_alloc.free_memory(self._nsd_cmd_mem)
            self._nsd_cmd_mem = None
            self._nsd_cmd_alloc = None
        super().finish_lib(ctx)
        self.close_backends()
        self._engines.clear()
        self._openers.clear()

    # --- unit helpers ---

    def _engine_of(self, io):
        state = self.unit_of(io)
        return state.serial if state is not None else None

    # --- the command handlers ---

    def read(self, ctx, io):
        engine = self._engine_of(io)
        if engine is None:
            return IOERR_OPENFAIL, 0
        result = engine.read(io)
        if result is PENDING:
            # hold the request: SendIO returns at once, poll() completes it
            self.queue_io(io)
            return None
        return result

    def write(self, ctx, io):
        engine = self._engine_of(io)
        if engine is None:
            return IOERR_OPENFAIL, 0
        return engine.write(io)

    def query(self, ctx, io):
        engine = self._engine_of(io)
        if engine is None:
            return IOERR_OPENFAIL, 0
        return engine.query(io)

    def set_params(self, ctx, io):
        engine = self._engine_of(io)
        if engine is None:
            return IOERR_OPENFAIL, 0
        return engine.set_params(io)

    def send_break(self, ctx, io):
        engine = self._engine_of(io)
        if engine is None:
            return IOERR_OPENFAIL, 0
        return engine.send_break(io)

    def clear(self, ctx, io):
        engine = self._engine_of(io)
        if engine is not None:
            engine.clear()
        return 0, 0

    def reset(self, ctx, io):
        state = self.unit_of(io)
        if state is not None:
            self._abort_pending(ctx, state, IOERR_ABORTED, keep_active=False)
            state.serial.reset()
        return 0, 0

    def flush(self, ctx, io):
        state = self.unit_of(io)
        if state is not None:
            self._abort_pending(ctx, state, IOERR_ABORTED, keep_active=True)
        return 0, 0

    def _abort_pending(self, ctx, state, error, keep_active):
        """abort (reply ``IOERR_ABORTED``) the held requests of one unit

        ``keep_active`` leaves the request the device is currently filling
        (``CMD_FLUSH``) and aborts only the queued ones.
        """
        addrs = [
            addr
            for addr in list(self._pending)
            if self.io_struct(ctx.mem, addr).unit.aptr == state.addr
        ]
        if keep_active:
            addrs = addrs[1:]
        for addr in addrs:
            self.complete_io(ctx, self.io_struct(ctx.mem, addr), error, 0)

    def device_query(self, ctx, io):
        buf_ptr = io.data.val
        if not buf_ptr or io.length.val < 16:
            return IOERR_NOCMD, 0
        table_addr = self._get_nsd_command_table(ctx)
        if not table_addr:
            return IOERR_NOCMD, 0
        mem = ctx.mem
        mem.w32(buf_ptr + 0, 0)
        mem.w32(buf_ptr + 4, 16)
        mem.w16(buf_ptr + 8, NSDEVTYPE_SERIAL)
        mem.w16(buf_ptr + 10, 0)
        mem.w32(buf_ptr + 12, table_addr)
        return 0, 16

    def _get_nsd_command_table(self, ctx):
        if self._nsd_cmd_mem is not None:
            return self._nsd_cmd_mem.addr
        size = len(SUPPORTED_COMMANDS) * 2
        mem_obj = ctx.alloc.alloc_memory(
            size, label="serial.device NSD commands", except_on_failure=False
        )
        if mem_obj is None:
            return 0
        self._nsd_cmd_mem = mem_obj
        self._nsd_cmd_alloc = ctx.alloc
        for pos, command in enumerate(SUPPORTED_COMMANDS):
            ctx.mem.w16(mem_obj.addr + pos * 2, command)
        return mem_obj.addr

    # --- async completion (scheduler idle callback) ---

    def poll(self, ctx=None):
        """drain the backends and complete the satisfied held reads.

        ``ctx`` defaults to the context captured on the first open.  Returns
        whether any unit is still open, i.e. whether the device is a live event
        source for the scheduler idle callback.
        """
        if ctx is None:
            ctx = self._ctx
        if ctx is None:
            return False
        for engine in self._engines.values():
            engine.poll()
        for addr in list(self._pending):
            io = self.io_struct(ctx.mem, addr)
            engine = self._engine_of(io)
            if engine is None:
                continue
            result = engine.read(io)
            if result is PENDING:
                continue
            error, actual = result
            self.complete_io(ctx, io, error, actual)
        return bool(self._engines)

    def has_open_units(self):
        return bool(self._engines)

    def backend_fds(self):
        """the host descriptors to wait on (no-fd backends are skipped)"""
        fds = []
        for engine in self._engines.values():
            fd = engine.backend.fileno()
            if fd is not None:
                fds.append(fd)
        return fds


__all__ = ["SerialDevice", "SUPPORTED_COMMANDS"]
